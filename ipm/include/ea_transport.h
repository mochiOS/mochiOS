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

/* Decode an already captured frame from IPM-owned immutable memory. Slices in
 * out borrow that frame. Failure leaves out untouched. The channel must supply
 * a separately authenticated sender before this request can be used. */
enum ea_decode_result ea_decode_request(const uint8_t *frame, size_t size,
                                        struct ea_request *out);

#endif
