#ifndef MOCHIOS_EA_TRANSPORT_H
#define MOCHIOS_EA_TRANSPORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define EA_FRAME_HEADER_SIZE 24u
#define EA_MAX_FRAME_SIZE (1024u * 1024u)
#define EA_MAX_VALUE_SIZE 65536u
#define EA_MAX_CBOR_DEPTH 32u
#define EA_MAX_NAME_SIZE 255u

enum ea_frame_kind {
    EA_SUBMIT = 1,
    EA_STATUS = 2,
    EA_CONTROL_STOP = 3,
    EA_CONTROL_STATUS = 4,
    EA_REPLY = 5,
    EA_DELEGATE = 6,
    EA_ACK = 7,
};

enum ea_decode_result {
    EA_DECODE_OK,
    EA_DECODE_INVALID,
    EA_DECODE_UNSUPPORTED_KIND,
};

enum ea_request_mode { EA_SELF = 0, EA_DELEGATED = 1 };

struct ea_bytes {
    const uint8_t *data;
    size_t size;
};

/* Wire references are claims. Neither resolving a reference nor proving the
 * sender's identity is part of decoding. */
struct ea_ref {
    uint64_t id;
    uint64_t generation;
};

struct ea_request_key {
    struct ea_ref scope;
    uint64_t serial;
};

struct ea_submit {
    struct ea_request_key key;
    enum ea_request_mode mode;
    struct ea_bytes operation_name;
    uint32_t contract_version;
    struct ea_ref claimed_principal;
    struct ea_ref authority;
    struct ea_ref delegation; /* Zero only for SELF. */
    struct ea_ref recipient_endpoint;
    struct ea_bytes args; /* EA-CBOR, subject to the operation's IDL schema. */
};

struct ea_status {
    struct ea_request_key key;
    bool want_payload;
};

struct ea_ack {
    struct ea_ref scope;
    uint64_t through_serial;
};

struct ea_request {
    enum ea_frame_kind kind;
    uint64_t sequence;
    struct ea_bytes envelope;
    union {
        struct ea_submit submit;
        struct ea_status status;
        struct ea_ack ack;
        struct ea_ref stop_target;
        struct ea_ref control_id;
    } body;
};

enum ea_call_status { EA_CALL_RESPONSE = 0, EA_CALL_NO_RESULT = 1 };

enum ea_result_kind { EA_OPERATION_RESULT = 1, EA_CONTROL_RESULT = 2, EA_ACK_RESULT = 3 };

enum ea_operation_phase {
    EA_NOT_ISSUED = 0,
    EA_IN_PROGRESS = 1,
    EA_COMPLETED = 2,
    EA_ISSUED_UNKNOWN = 3,
};

enum ea_operation_outcome { EA_OUTCOME_NONE = 0, EA_OUTCOME_SUCCESS = 1, EA_OUTCOME_FAILURE = 2 };

enum ea_operation_reason {
    EA_REASON_NONE = 0,
    EA_REASON_DENIED = 1,
    EA_REASON_INVALID = 2,
    EA_REASON_CONFLICT = 3,
    EA_REASON_EVALUATION_ERROR = 4,
    EA_REASON_EVALUATION_LIMIT = 5,
    EA_REASON_DEVICE_FAILURE = 6,
    EA_REASON_RESULT_UNAVAILABLE = 7,
    EA_REASON_RESOURCE_LIMIT = 8,
    EA_REASON_EXPIRED = 9,
    EA_REASON_UNSUPPORTED = 10,
    EA_REASON_KEY_CONFLICT = 11,
    EA_REASON_SCOPE_CLOSED = 12,
};

enum ea_control_phase { EA_BLOCKED = 0, EA_DRAINING = 1, EA_STOPPED = 2, EA_QUARANTINED = 3 };

struct ea_operation_result {
    struct ea_request_key key;
    enum ea_operation_phase phase;
    enum ea_operation_outcome outcome;
    enum ea_operation_reason reason;
    struct ea_bytes value; /* EA-CBOR, including the encoded null. */
};

struct ea_control_result {
    struct ea_ref control_id;
    enum ea_control_phase phase;
};

struct ea_reply {
    enum ea_result_kind kind;
    union {
        struct ea_operation_result operation;
        struct ea_control_result control;
        bool ack_accepted;
    } body;
};

/* Decode an already captured frame from IPM-owned immutable memory. Slices in
 * out borrow that frame. Failure leaves out untouched. The channel must supply
 * a separately authenticated sender before this request can be used. */
enum ea_decode_result ea_decode_request(const uint8_t *frame, size_t size,
                                        struct ea_request *out);

/* Decode a captured reply against the request on the same authenticated
 * channel. A missing or invalid reply leaves out untouched and gives no
 * evidence about whether the operation ran. Slices borrow the reply frame. */
enum ea_call_status ea_decode_reply(const uint8_t *frame, size_t size,
                                    const struct ea_request *expected, struct ea_reply *out);

#endif
