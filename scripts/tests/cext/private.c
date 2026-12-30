/* Exercise the IPM core with exactly the plan embedded by CMake. */
#include "protected.h"

static ipm_private_ledger_t ledger;
static const uint8_t plan[] = {
#include "private_plan.inc"
};

bool start(void) {
	return ipm_private_decode(&ledger, 145, 1, 100, plan, sizeof(plan));
}

unsigned accept_call(uint64_t ticket, uint32_t op, const uint8_t *bytes, size_t len) {
	return ipm_private_accept(&ledger, &ledger.plan.route, ticket * 2, ticket, op, bytes, len);
}

bool release_call(uint64_t ticket, const uint8_t *bytes, size_t len) {
	return ipm_private_release(&ledger, &ledger.plan.route, ticket * 2 + 1, ticket, bytes, len);
}

bool published(uint64_t ticket) {
	return ipm_private_published(&ledger, ticket);
}
