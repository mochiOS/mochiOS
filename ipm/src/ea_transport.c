#include "ea_transport.h"

#include <string.h>

enum cbor_major { CBOR_UINT, CBOR_NEGINT, CBOR_BYTES, CBOR_TEXT, CBOR_ARRAY };

struct cursor {
    const uint8_t *next;
    size_t remaining;
};

struct frame_header {
    enum ea_frame_kind kind;
    uint64_t sequence;
};

static const uint8_t *take(struct cursor *c, size_t size)
{
    if (size > c->remaining)
        return NULL;
    const uint8_t *data = c->next;
    c->next += size;
    c->remaining -= size;
    return data;
}

static uint64_t read_le(const uint8_t *bytes, unsigned width)
{
    uint64_t value = 0;
    for (unsigned i = 0; i < width; ++i)
        value |= (uint64_t)bytes[i] << (8 * i);
    return value;
}

static bool decode_frame(const uint8_t *frame, size_t size, struct frame_header *header)
{
    if (!frame || size <= EA_FRAME_HEADER_SIZE || size > EA_MAX_FRAME_SIZE ||
        memcmp(frame, "EA01", 4) != 0 || read_le(frame + 4, 2) != 1 ||
        read_le(frame + 6, 2) != 0 || read_le(frame + 10, 2) != 0 ||
        read_le(frame + 12, 4) != size - EA_FRAME_HEADER_SIZE)
        return false;

    uint64_t kind = read_le(frame + 8, 2);
    uint64_t sequence = read_le(frame + 16, 8);
    if (!sequence || kind < EA_SUBMIT || kind > EA_ACK)
        return false;
    *header = (struct frame_header){(enum ea_frame_kind)kind, sequence};
    return true;
}

static bool cbor_argument(struct cursor *c, uint8_t additional, uint64_t *value)
{
    if (additional < 24) {
        *value = additional;
        return true;
    }
    static const uint64_t minimum[] = {24, 0x100, 0x10000, UINT64_C(0x100000000)};
    if (additional > 27)
        return false;
    unsigned encoding = additional - 24;
    unsigned width = 1u << encoding;
    const uint8_t *bytes = take(c, width);
    if (!bytes)
        return false;
    *value = 0;
    for (unsigned i = 0; i < width; ++i)
        *value = (*value << 8) | bytes[i];
    return *value >= minimum[encoding];
}

static bool cbor_read(struct cursor *c, enum cbor_major major, uint64_t *value)
{
    const uint8_t *initial = take(c, 1);
    return initial && (*initial >> 5) == major && cbor_argument(c, *initial & 31, value);
}

static bool cbor_array(struct cursor *c, uint64_t expected)
{
    uint64_t size;
    return cbor_read(c, CBOR_ARRAY, &size) && size == expected;
}

static bool cbor_positive(struct cursor *c, uint64_t *value)
{
    return cbor_read(c, CBOR_UINT, value) && *value != 0;
}

static bool cbor_ref(struct cursor *c, struct ea_ref *ref)
{
    return cbor_array(c, 2) && cbor_positive(c, &ref->id) && cbor_positive(c, &ref->generation);
}

static bool cbor_key(struct cursor *c, struct ea_request_key *key)
{
    return cbor_ref(c, &key->scope) && cbor_positive(c, &key->serial);
}

static bool valid_utf8(const uint8_t *bytes, size_t size)
{
    struct cursor c = {bytes, size};
    while (c.remaining) {
        uint8_t first = *take(&c, 1);
        if (first < 0x80)
            continue;

        static const uint32_t minimum[] = {0, 0x80, 0x800, 0x10000};
        unsigned width;
        uint32_t codepoint;
        if (first >= 0xc2 && first <= 0xdf) {
            width = 1;
            codepoint = first & 0x1f;
        } else if (first >= 0xe0 && first <= 0xef) {
            width = 2;
            codepoint = first & 0x0f;
        } else if (first >= 0xf0 && first <= 0xf4) {
            width = 3;
            codepoint = first & 0x07;
        } else {
            return false;
        }

        const uint8_t *rest = take(&c, width);
        if (!rest)
            return false;
        for (unsigned i = 0; i < width; ++i) {
            if ((rest[i] & 0xc0) != 0x80)
                return false;
            codepoint = (codepoint << 6) | (rest[i] & 0x3f);
        }
        if (codepoint < minimum[width] || codepoint > 0x10ffff ||
            (codepoint >= 0xd800 && codepoint <= 0xdfff))
            return false;
    }
    return true;
}

static bool cbor_skip_value(struct cursor *c, unsigned depth)
{
    if (depth > EA_MAX_CBOR_DEPTH)
        return false;
    const uint8_t *initial = take(c, 1);
    if (!initial)
        return false;
    if (*initial == 0xf4 || *initial == 0xf5 || *initial == 0xf6)
        return true;

    uint64_t value;
    unsigned major = *initial >> 5;
    if (major > CBOR_ARRAY || !cbor_argument(c, *initial & 31, &value))
        return false;

    switch (major) {
    case CBOR_UINT:
        return true;
    case CBOR_NEGINT:
        return value <= INT64_MAX;
    case CBOR_BYTES:
    case CBOR_TEXT: {
        if (value > c->remaining)
            return false;
        const uint8_t *bytes = take(c, (size_t)value);
        return major == CBOR_BYTES || valid_utf8(bytes, (size_t)value);
    }
    case CBOR_ARRAY:
        /* Every element consumes at least one byte. */
        if (value > c->remaining)
            return false;
        while (value != 0) {
            if (!cbor_skip_value(c, depth + 1))
                return false;
            --value;
        }
        return true;
    }
    return false;
}

static bool cbor_final_value(struct cursor *c, unsigned depth, struct ea_bytes *value)
{
    if (c->remaining > EA_MAX_VALUE_SIZE)
        return false;
    *value = (struct ea_bytes){c->next, c->remaining};
    return cbor_skip_value(c, depth) && c->remaining == 0;
}

static bool is_letter(uint8_t ch)
{
    return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z');
}

static bool cbor_operation_name(struct cursor *c, struct ea_bytes *name)
{
    uint64_t size;
    if (!cbor_read(c, CBOR_TEXT, &size) || size < 3 || size > EA_MAX_NAME_SIZE)
        return false;
    const uint8_t *text = take(c, (size_t)size);
    if (!text)
        return false;
    for (size_t i = 0; i < size;) {
        if (size - i < 3 || text[i] != ':' || text[i + 1] != ':' || !is_letter(text[i + 2]))
            return false;
        i += 3;
        while (i < size && (is_letter(text[i]) || (text[i] >= '0' && text[i] <= '9') || text[i] == '_'))
            ++i;
    }
    *name = (struct ea_bytes){text, (size_t)size};
    return true;
}

static bool decode_submit(struct cursor *c, struct ea_submit *submit)
{
    uint64_t mode, version;
    if (!cbor_array(c, 10) || !cbor_key(c, &submit->key) ||
        !cbor_read(c, CBOR_UINT, &mode) || mode > EA_DELEGATED ||
        !cbor_operation_name(c, &submit->operation_name) ||
        !cbor_positive(c, &version) || version > UINT32_MAX ||
        !cbor_ref(c, &submit->claimed_principal) || !cbor_ref(c, &submit->authority))
        return false;

    submit->mode = (enum ea_request_mode)mode;
    submit->contract_version = (uint32_t)version;
    if (mode == EA_SELF) {
        const uint8_t *empty = take(c, 1);
        if (!empty || *empty != 0xf6)
            return false;
    } else if (!cbor_ref(c, &submit->delegation)) {
        return false;
    }
    return cbor_ref(c, &submit->recipient_endpoint) && cbor_final_value(c, 2, &submit->args);
}

static bool decode_status(struct cursor *c, struct ea_status *status)
{
    if (!cbor_array(c, 3) || !cbor_key(c, &status->key))
        return false;
    const uint8_t *value = take(c, 1);
    if (!value || (*value != 0xf4 && *value != 0xf5))
        return false;
    status->want_payload = *value == 0xf5;
    return true;
}

enum ea_decode_result ea_decode_request(const uint8_t *frame, size_t size,
                                        struct ea_request *out)
{
    struct frame_header header;
    if (!out || !decode_frame(frame, size, &header))
        return EA_DECODE_INVALID;

    struct ea_request request = {.kind = header.kind, .sequence = header.sequence};
    struct cursor cursor = {frame + EA_FRAME_HEADER_SIZE, size - EA_FRAME_HEADER_SIZE};
    request.envelope = (struct ea_bytes){cursor.next, cursor.remaining};

    bool valid;
    switch (request.kind) {
    case EA_SUBMIT:
        valid = decode_submit(&cursor, &request.body.submit);
        break;
    case EA_STATUS:
        valid = decode_status(&cursor, &request.body.status);
        break;
    case EA_ACK:
        valid = cbor_array(&cursor, 2) && cbor_ref(&cursor, &request.body.ack.scope) &&
                cbor_positive(&cursor, &request.body.ack.through_serial);
        break;
    case EA_CONTROL_STOP:
        valid = cbor_array(&cursor, 1) && cbor_ref(&cursor, &request.body.stop_target);
        break;
    case EA_CONTROL_STATUS:
        valid = cbor_array(&cursor, 1) && cbor_ref(&cursor, &request.body.control_id);
        break;
    case EA_REPLY:
    case EA_DELEGATE:
        return EA_DECODE_UNSUPPORTED_KIND;
    default:
        return EA_DECODE_INVALID;
    }

    if (!valid || cursor.remaining != 0)
        return EA_DECODE_INVALID;
    *out = request;
    return EA_DECODE_OK;
}

static bool same_ref(struct ea_ref a, struct ea_ref b)
{
    return a.id == b.id && a.generation == b.generation;
}

static bool phase_allows_outcome(uint64_t phase, uint64_t outcome)
{
    switch (phase) {
    case EA_NOT_ISSUED:
        return outcome == EA_OUTCOME_FAILURE;
    case EA_IN_PROGRESS:
    case EA_ISSUED_UNKNOWN:
        return outcome == EA_OUTCOME_NONE;
    case EA_COMPLETED:
        return outcome == EA_OUTCOME_SUCCESS || outcome == EA_OUTCOME_FAILURE;
    default:
        return false;
    }
}

static bool decode_operation_result(struct cursor *c, struct ea_request_key expected_key,
                                    struct ea_operation_result *result)
{
    uint64_t phase, outcome, reason;
    if (!cbor_array(c, 6) || !cbor_key(c, &result->key) ||
        !same_ref(result->key.scope, expected_key.scope) || result->key.serial != expected_key.serial ||
        !cbor_read(c, CBOR_UINT, &phase) || !cbor_read(c, CBOR_UINT, &outcome) ||
        !phase_allows_outcome(phase, outcome) || !cbor_read(c, CBOR_UINT, &reason) ||
        reason > EA_REASON_SCOPE_CLOSED || reason == EA_REASON_KEY_CONFLICT ||
        !cbor_final_value(c, 3, &result->value))
        return false;

    result->phase = (enum ea_operation_phase)phase;
    result->outcome = (enum ea_operation_outcome)outcome;
    result->reason = (enum ea_operation_reason)reason;
    return true;
}

static bool decode_control_result(struct cursor *c, struct ea_control_result *result)
{
    uint64_t phase;
    if (!cbor_array(c, 2) || !cbor_ref(c, &result->control_id) ||
        !cbor_read(c, CBOR_UINT, &phase) || phase > EA_QUARANTINED)
        return false;
    result->phase = (enum ea_control_phase)phase;
    return true;
}

enum ea_call_status ea_decode_reply(const uint8_t *frame, size_t size,
                                    const struct ea_request *expected, struct ea_reply *out)
{
    struct frame_header header;
    if (!expected || !out || !decode_frame(frame, size, &header) || header.kind != EA_REPLY ||
        header.sequence != expected->sequence)
        return EA_CALL_NO_RESULT;

    struct cursor cursor = {frame + EA_FRAME_HEADER_SIZE, size - EA_FRAME_HEADER_SIZE};
    uint64_t call_status, kind;
    if (!cbor_array(&cursor, 3) || !cbor_read(&cursor, CBOR_UINT, &call_status) ||
        call_status != EA_CALL_RESPONSE || !cbor_read(&cursor, CBOR_UINT, &kind))
        return EA_CALL_NO_RESULT;

    struct ea_reply reply = {0};
    bool valid;
    switch (expected->kind) {
    case EA_SUBMIT:
    case EA_STATUS: {
        struct ea_request_key key = expected->kind == EA_SUBMIT ? expected->body.submit.key :
                                                                  expected->body.status.key;
        valid = kind == EA_OPERATION_RESULT && decode_operation_result(&cursor, key, &reply.body.operation);
        break;
    }
    case EA_CONTROL_STOP:
    case EA_CONTROL_STATUS:
        valid = kind == EA_CONTROL_RESULT && decode_control_result(&cursor, &reply.body.control) &&
                (expected->kind == EA_CONTROL_STOP || same_ref(expected->body.control_id, reply.body.control.control_id));
        break;
    case EA_ACK: {
        uint64_t ack;
        valid = kind == EA_ACK_RESULT && cbor_read(&cursor, CBOR_UINT, &ack) && ack <= 1;
        if (valid)
            reply.body.ack_accepted = ack == 0;
        break;
    }
    default:
        return EA_CALL_NO_RESULT;
    }

    if (!valid || cursor.remaining != 0)
        return EA_CALL_NO_RESULT;
    reply.kind = (enum ea_result_kind)kind;
    *out = reply;
    return EA_CALL_RESPONSE;
}
