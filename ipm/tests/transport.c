#include "ea_transport.h"

#include <assert.h>
#include <string.h>

static const uint8_t self_submit[] = {
    0x8a,                   /* ten fields */
    0x82, 1, 2,            /* scope */
    0x18, 24,              /* serial */
    0,                     /* SELF */
    0x67, ':', ':', 'e', 'a', ':', ':', 'f',
    1,                     /* contract version */
    0x82, 3, 1,            /* claimed principal */
    0x82, 4, 1,            /* authority */
    0xf6,                  /* no delegation */
    0x82, 5, 3,            /* recipient */
    0x80,                  /* empty request struct */
};

static const uint8_t delegated_submit[] = {
    0x8a, 0x82, 1, 2, 0x18, 24, 1,
    0x67, ':', ':', 'e', 'a', ':', ':', 'f', 1,
    0x82, 3, 1, 0x82, 4, 1, 0x82, 6, 3, 0x82, 5, 3, 0x80,
};

/* The shared buffers also cover the message and value size boundaries. */
static uint8_t frame[EA_MAX_FRAME_SIZE + 1];
static uint8_t submit[sizeof self_submit + EA_MAX_VALUE_SIZE];

static size_t make_frame(enum ea_frame_kind kind, const uint8_t *payload, size_t size)
{
    const uint8_t header[EA_FRAME_HEADER_SIZE] = {
        'E', 'A', '0', '1', 1, 0, 0, 0, (uint8_t)kind, 0, 0, 0,
        (uint8_t)size, (uint8_t)(size >> 8), (uint8_t)(size >> 16), (uint8_t)(size >> 24),
        8, 7, 6, 5, 4, 3, 2, 1,
    };
    assert(size <= sizeof frame - sizeof header);
    memcpy(frame, header, sizeof header);
    memcpy(frame + sizeof header, payload, size);
    return sizeof header + size;
}

static struct ea_request expect_ok(size_t size)
{
    struct ea_request request;
    assert(ea_decode_request(frame, size, &request) == EA_DECODE_OK);
    assert(request.sequence == UINT64_C(0x0102030405060708));
    assert(request.envelope.data == frame + EA_FRAME_HEADER_SIZE);
    assert(request.envelope.size == size - EA_FRAME_HEADER_SIZE);
    return request;
}

static void expect_failure(size_t size, enum ea_decode_result result)
{
    struct ea_request request;
    uint8_t before[sizeof request];
    memset(&request, 0x55, sizeof request);
    memcpy(before, &request, sizeof before);
    assert(ea_decode_request(frame, size, &request) == result);
    assert(memcmp(before, &request, sizeof before) == 0);
}

static void test_requests(void)
{
    struct ea_request request = expect_ok(make_frame(EA_SUBMIT, self_submit, sizeof self_submit));
    assert(request.kind == EA_SUBMIT);
    const struct ea_submit *body = &request.body.submit;
    assert(body->key.scope.id == 1 && body->key.scope.generation == 2 && body->key.serial == 24);
    assert(body->mode == EA_SELF && body->delegation.id == 0 && body->delegation.generation == 0);
    assert(body->operation_name.size == 7 && memcmp(body->operation_name.data, "::ea::f", 7) == 0);
    assert(body->contract_version == 1 && body->claimed_principal.id == 3 && body->authority.id == 4);
    assert(body->recipient_endpoint.id == 5 && body->recipient_endpoint.generation == 3);
    assert(body->args.size == 1 && body->args.data[0] == 0x80);

    request = expect_ok(make_frame(EA_SUBMIT, delegated_submit, sizeof delegated_submit));
    assert(request.body.submit.mode == EA_DELEGATED && request.body.submit.delegation.id == 6);

    const uint8_t status[] = {0x83, 0x82, 1, 2, 3, 0xf5};
    request = expect_ok(make_frame(EA_STATUS, status, sizeof status));
    assert(request.kind == EA_STATUS && request.body.status.key.serial == 3 && request.body.status.want_payload);

    const uint8_t control[] = {0x81, 0x82, 4, 5};
    request = expect_ok(make_frame(EA_CONTROL_STOP, control, sizeof control));
    assert(request.kind == EA_CONTROL_STOP && request.body.stop_target.id == 4);
    request = expect_ok(make_frame(EA_CONTROL_STATUS, control, sizeof control));
    assert(request.kind == EA_CONTROL_STATUS && request.body.control_id.generation == 5);

    const uint8_t ack[] = {0x82, 0x82, 1, 2, 0x1b, 255, 255, 255, 255, 255, 255, 255, 255};
    request = expect_ok(make_frame(EA_ACK, ack, sizeof ack));
    assert(request.kind == EA_ACK && request.body.ack.through_serial == UINT64_MAX);
}

static void test_bad_headers(void)
{
    const size_t fields[] = {0, 4, 6, 9, 10, 12};
    for (size_t i = 0; i < sizeof fields / sizeof fields[0]; ++i) {
        size_t size = make_frame(EA_SUBMIT, self_submit, sizeof self_submit);
        frame[fields[i]] ^= 1;
        expect_failure(size, EA_DECODE_INVALID);
    }

    size_t size = make_frame(EA_SUBMIT, self_submit, sizeof self_submit);
    for (size_t i = 0; i < size; ++i)
        expect_failure(i, EA_DECODE_INVALID);
    expect_failure(size + 1, EA_DECODE_INVALID);
    expect_failure(EA_MAX_FRAME_SIZE + 1, EA_DECODE_INVALID);
    memset(frame + 16, 0, 8);
    expect_failure(size, EA_DECODE_INVALID);

    size = make_frame(EA_SUBMIT, self_submit, sizeof self_submit);
    frame[8] = 8;
    expect_failure(size, EA_DECODE_INVALID);
    frame[8] = EA_REPLY;
    expect_failure(size, EA_DECODE_UNSUPPORTED_KIND);
    frame[8] = EA_DELEGATE;
    expect_failure(size, EA_DECODE_UNSUPPORTED_KIND);
}

static void test_bad_envelopes(void)
{
    struct change { size_t offset; uint8_t value; };
    const struct change changes[] = {
        {0, 0x89}, {0, 0x8b}, {1, 0x81}, {2, 0}, {3, 0},
        {5, 23}, {6, 2}, {7, 0x47}, {8, 'x'}, {10, 0xff},
        {14, ':'}, {15, 0}, {16, 0x80}, {22, 1},
    };
    for (size_t i = 0; i < sizeof changes / sizeof changes[0]; ++i) {
        size_t size = make_frame(EA_SUBMIT, self_submit, sizeof self_submit);
        frame[EA_FRAME_HEADER_SIZE + changes[i].offset] = changes[i].value;
        expect_failure(size, EA_DECODE_INVALID);
    }

    size_t size = make_frame(EA_SUBMIT, delegated_submit, sizeof delegated_submit);
    frame[EA_FRAME_HEADER_SIZE + 6] = 0;
    expect_failure(size, EA_DECODE_INVALID);
    size = make_frame(EA_SUBMIT, self_submit, sizeof self_submit);
    frame[EA_FRAME_HEADER_SIZE + 6] = 1;
    expect_failure(size, EA_DECODE_INVALID);

    const uint8_t bad_status[] = {0x83, 0x82, 1, 2, 3, 1};
    const uint8_t bad_ack[] = {0x82, 0x82, 1, 2, 0};
    const uint8_t bad_control[] = {0x81, 0x82, 1, 0};
    expect_failure(make_frame(EA_STATUS, bad_status, sizeof bad_status), EA_DECODE_INVALID);
    expect_failure(make_frame(EA_ACK, bad_ack, sizeof bad_ack), EA_DECODE_INVALID);
    expect_failure(make_frame(EA_CONTROL_STOP, bad_control, sizeof bad_control), EA_DECODE_INVALID);
    expect_failure(make_frame(EA_CONTROL_STATUS, bad_control, sizeof bad_control), EA_DECODE_INVALID);

    for (size_t i = 0; i < sizeof self_submit; ++i)
        expect_failure(make_frame(EA_SUBMIT, self_submit, i), EA_DECODE_INVALID);
}

static size_t with_args(const uint8_t *args, size_t size)
{
    const size_t prefix = sizeof self_submit - 1;
    memcpy(submit, self_submit, prefix);
    memcpy(submit + prefix, args, size);
    return make_frame(EA_SUBMIT, submit, prefix + size);
}

static void test_cbor(void)
{
    const uint8_t values[] = {
        0x87,
        0x40,                               /* empty byte string */
        0x63, 0xe6, 0x97, 0xa5,             /* UTF-8 text */
        0xf4, 0xf5, 0xf6,
        0x3b, 0x7f, 255, 255, 255, 255, 255, 255, 255, /* INT64_MIN */
        0x1b, 255, 255, 255, 255, 255, 255, 255, 255,  /* UINT64_MAX */
    };
    assert(expect_ok(with_args(values, sizeof values)).body.submit.args.size == sizeof values);

    const struct { const uint8_t *data; size_t size; } invalid[] = {
        {(const uint8_t[]){0x18, 23}, 2},                              /* nonminimal integer */
        {(const uint8_t[]){0x58, 1, 0}, 3},                            /* nonminimal length */
        {(const uint8_t[]){0x3b, 0x80, 0, 0, 0, 0, 0, 0, 0}, 9},        /* below INT64_MIN */
        {(const uint8_t[]){0xa0}, 1},                                  /* map */
        {(const uint8_t[]){0xc0, 0}, 2},                               /* tag */
        {(const uint8_t[]){0xf9, 0, 0}, 3},                            /* float */
        {(const uint8_t[]){0xf7}, 1},                                  /* undefined */
        {(const uint8_t[]){0x9f, 0xff}, 2},                            /* indefinite length */
        {(const uint8_t[]){0x5b, 255, 255, 255, 255, 255, 255, 255, 255}, 9}, /* huge length */
        {(const uint8_t[]){0x43, 0}, 2},                               /* truncated string */
        {(const uint8_t[]){0x82, 0}, 2},                               /* truncated array */
        {(const uint8_t[]){0x62, 0xc0, 0xaf}, 3},                      /* nonminimal UTF-8 */
        {(const uint8_t[]){0x63, 0xed, 0xa0, 0x80}, 4},                /* surrogate */
        {(const uint8_t[]){0x64, 0xf4, 0x90, 0x80, 0x80}, 5},          /* > U+10FFFF */
        {(const uint8_t[]){0x61, 0xf0}, 2},                            /* unfinished codepoint */
        {(const uint8_t[]){0x80, 0xf6}, 2},                            /* trailing value */
    };
    for (size_t i = 0; i < sizeof invalid / sizeof invalid[0]; ++i)
        expect_failure(with_args(invalid[i].data, invalid[i].size), EA_DECODE_INVALID);
}

static void test_limits(void)
{
    uint8_t nested[EA_MAX_CBOR_DEPTH];
    memset(nested, 0x81, sizeof nested);
    nested[EA_MAX_CBOR_DEPTH - 2] = 0x80;
    expect_ok(with_args(nested, sizeof nested - 1));
    nested[EA_MAX_CBOR_DEPTH - 2] = 0x81;
    nested[EA_MAX_CBOR_DEPTH - 1] = 0x80;
    expect_failure(with_args(nested, sizeof nested), EA_DECODE_INVALID);

    static uint8_t bytes[EA_MAX_VALUE_SIZE + 1] = {0x59, 0xff, 0xfd};
    expect_ok(with_args(bytes, EA_MAX_VALUE_SIZE));
    bytes[2] = 0xfe;
    expect_failure(with_args(bytes, sizeof bytes), EA_DECODE_INVALID);
}

static void expect_no_result(const struct ea_request *request, const uint8_t *data, size_t size)
{
    struct ea_reply reply;
    uint8_t before[sizeof reply];
    memset(&reply, 0x55, sizeof reply);
    memcpy(before, &reply, sizeof before);
    assert(ea_decode_reply(data, size, request, &reply) == EA_CALL_NO_RESULT);
    assert(memcmp(before, &reply, sizeof before) == 0);
}

static void test_operation_reply(void)
{
    struct ea_request request = expect_ok(make_frame(EA_SUBMIT, self_submit, sizeof self_submit));
    struct ea_reply reply;
    const uint8_t result[] = {
        0x83, EA_CALL_RESPONSE, EA_OPERATION_RESULT,
        0x86, 0x82, 1, 2, 0x18, 24, EA_COMPLETED, EA_OUTCOME_SUCCESS, EA_REASON_NONE, 0x81, 3,
    };
    size_t size = make_frame(EA_REPLY, result, sizeof result);
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
    assert(reply.kind == EA_OPERATION_RESULT && reply.body.operation.key.serial == 24);
    assert(reply.body.operation.phase == EA_COMPLETED && reply.body.operation.outcome == EA_OUTCOME_SUCCESS);
    assert(reply.body.operation.value.size == 2 && reply.body.operation.value.data[1] == 3);

    const bool allowed[][3] = {
        [EA_NOT_ISSUED] = {false, false, true},
        [EA_IN_PROGRESS] = {true, false, false},
        [EA_COMPLETED] = {false, true, true},
        [EA_ISSUED_UNKNOWN] = {true, false, false},
    };
    for (uint8_t phase = 0; phase < 4; ++phase) {
        for (uint8_t outcome = 0; outcome < 3; ++outcome) {
            size = make_frame(EA_REPLY, result, sizeof result);
            frame[EA_FRAME_HEADER_SIZE + 9] = phase;
            frame[EA_FRAME_HEADER_SIZE + 10] = outcome;
            frame[EA_FRAME_HEADER_SIZE + 11] = outcome == EA_OUTCOME_FAILURE ? EA_REASON_DENIED : EA_REASON_NONE;
            frame[EA_FRAME_HEADER_SIZE + 12] = 0xf6;
            --frame[12];
            --size;
            if (allowed[phase][outcome]) {
                assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
                assert(reply.body.operation.phase == phase && reply.body.operation.outcome == outcome);
            } else {
                expect_no_result(&request, frame, size);
            }
        }
    }

    const size_t mismatches[] = {8, 16, EA_FRAME_HEADER_SIZE + 2, EA_FRAME_HEADER_SIZE + 6,
                                 EA_FRAME_HEADER_SIZE + 8, EA_FRAME_HEADER_SIZE + 9};
    for (size_t i = 0; i < sizeof mismatches / sizeof mismatches[0]; ++i) {
        size = make_frame(EA_REPLY, result, sizeof result);
        frame[mismatches[i]] ^= 4;
        expect_no_result(&request, frame, size);
    }

    size = make_frame(EA_REPLY, result, sizeof result);
    frame[EA_FRAME_HEADER_SIZE + 11] = EA_REASON_KEY_CONFLICT;
    expect_no_result(&request, frame, size);
    size = make_frame(EA_REPLY, result, sizeof result);
    frame[EA_FRAME_HEADER_SIZE + 12] = 0xa0;
    expect_no_result(&request, frame, size);

    const uint8_t no_result[] = {0x83, EA_CALL_NO_RESULT, 0, 0xf6};
    expect_no_result(&request, frame, make_frame(EA_REPLY, no_result, sizeof no_result));
    expect_no_result(&request, NULL, 0);

    const uint8_t status[] = {0x83, 0x82, 1, 2, 0x18, 24, 0xf4};
    request = expect_ok(make_frame(EA_STATUS, status, sizeof status));
    size = make_frame(EA_REPLY, result, sizeof result);
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
}

static void test_control_and_ack_replies(void)
{
    struct ea_reply reply;
    const uint8_t control[] = {0x81, 0x82, 4, 5};
    const uint8_t result[] = {0x83, EA_CALL_RESPONSE, EA_CONTROL_RESULT, 0x82, 0x82, 4, 5, EA_DRAINING};
    struct ea_request request = expect_ok(make_frame(EA_CONTROL_STATUS, control, sizeof control));
    size_t size = make_frame(EA_REPLY, result, sizeof result);
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
    assert(reply.kind == EA_CONTROL_RESULT && reply.body.control.phase == EA_DRAINING);
    frame[size - 2] = 6;
    expect_no_result(&request, frame, size);

    request = expect_ok(make_frame(EA_CONTROL_STOP, control, sizeof control));
    size = make_frame(EA_REPLY, result, sizeof result);
    frame[size - 2] = 6; /* A stop target and its resulting ControlId are distinct. */
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
    assert(reply.body.control.control_id.generation == 6);
    frame[size - 1] = 4;
    expect_no_result(&request, frame, size);

    const uint8_t ack[] = {0x82, 0x82, 1, 2, 3};
    const uint8_t ack_result[] = {0x83, EA_CALL_RESPONSE, EA_ACK_RESULT, 0};
    request = expect_ok(make_frame(EA_ACK, ack, sizeof ack));
    size = make_frame(EA_REPLY, ack_result, sizeof ack_result);
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
    assert(reply.kind == EA_ACK_RESULT && reply.body.ack_accepted);
    frame[size - 1] = 1;
    assert(ea_decode_reply(frame, size, &request, &reply) == EA_CALL_RESPONSE);
    assert(!reply.body.ack_accepted);
    frame[size - 1] = 2;
    expect_no_result(&request, frame, size);
}

int main(void)
{
    test_requests();
    test_bad_headers();
    test_bad_envelopes();
    test_cbor();
    test_limits();
    test_operation_reply();
    test_control_and_ack_replies();
    return 0;
}
