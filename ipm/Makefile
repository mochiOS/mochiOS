CC ?= cc
AR ?= ar
BUILD_DIR ?= ../out/ipm
CFLAGS ?= -O2
CHECK_FLAGS := -std=c11 -Wall -Wextra -Wpedantic -Werror

.PHONY: all test
all: $(BUILD_DIR)/libea_transport.a

$(BUILD_DIR):
	mkdir -p "$@"

$(BUILD_DIR)/ea_transport.o: src/ea_transport.c include/ea_transport.h | $(BUILD_DIR)
	$(CC) $(CPPFLAGS) -Iinclude $(CFLAGS) $(CHECK_FLAGS) -c "$<" -o "$@"

$(BUILD_DIR)/libea_transport.a: $(BUILD_DIR)/ea_transport.o
	$(AR) rcs "$@" "$<"

$(BUILD_DIR)/test-ea-transport: tests/transport.c $(BUILD_DIR)/libea_transport.a include/ea_transport.h
	$(CC) $(CPPFLAGS) -Iinclude $(CFLAGS) $(CHECK_FLAGS) $(LDFLAGS) "$<" $(BUILD_DIR)/libea_transport.a -o "$@"

test: $(BUILD_DIR)/test-ea-transport
	"$(BUILD_DIR)/test-ea-transport"
