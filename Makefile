CC = cc
PYTHON = python3
CFLAGS = -O2 -g

REQUIRED = -std=c99 -Wall -Wextra -Werror -pedantic -fPIC -Iinclude -Ibuild/generated
SANITIZE = -O1 -g -fno-omit-frame-pointer \
	-fsanitize=address,undefined -fno-sanitize-recover=all

SOURCES := $(sort $(shell find src -name '*.c'))
HEADERS := $(sort $(shell find include src -name '*.h'))

DECODER = build/generated/decoder.h
INPUTS = $(SOURCES) $(HEADERS) $(DECODER) Makefile $(SETTINGS)

LIBRARY = build/libf2mc8.so
SANITIZED = build/sanitize/libf2mc8.so
C_TEST = build/test_interface
SANITIZED_C_TEST = build/sanitize/test_interface
SETTINGS = build/settings
TEST = $(PYTHON) -m unittest discover -s tests -t .

.PHONY: all check sanitize opcodes clean FORCE

all: $(LIBRARY)

# Rewritten only when its text changes, so another compiler or flag, or a file
# added or deleted, rebuilds both libraries.
$(SETTINGS): export TEXT = $(CC) $(REQUIRED) $(CFLAGS) $(SANITIZE) $(LDFLAGS) $(SOURCES) $(HEADERS)
$(SETTINGS): FORCE
	@mkdir -p $(@D)
	@test "$$(cat $@ 2>/dev/null)" = "$$TEXT" || printf '%s\n' "$$TEXT" > $@

$(DECODER): isa/f2mc8fx.toml tools/gen_decoder.py
	@mkdir -p $(@D)
	$(PYTHON) tools/gen_decoder.py isa/f2mc8fx.toml $@

$(LIBRARY): $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -shared -o $@ $(SOURCES) $(LDFLAGS)

$(SANITIZED): $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(SANITIZE) -shared -o $@ $(SOURCES) $(LDFLAGS)

$(C_TEST): tests/test_interface.c $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -o $@ tests/test_interface.c $(SOURCES) $(LDFLAGS)

$(SANITIZED_C_TEST): tests/test_interface.c $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(SANITIZE) -o $@ tests/test_interface.c $(SOURCES) $(LDFLAGS)

check: $(LIBRARY) $(C_TEST)
	$(C_TEST)
	F2MC8_LIBRARY=$(LIBRARY) $(TEST)

# Python itself isn't instrumented, so the AddressSanitizer runtime has to be
# preloaded. Leak checking is off there because it would report Python's own
# memory; the C test program runs with it on.
sanitize: $(SANITIZED) $(SANITIZED_C_TEST)
	ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=print_stacktrace=1 $(SANITIZED_C_TEST)
	@runtime=$$($(CC) -print-file-name=libasan.so); \
	test -f "$$runtime" || { \
		echo "make sanitize needs GCC and its libasan" >&2; exit 1; }; \
	echo "testing $(SANITIZED) with $$runtime preloaded"; \
	LD_PRELOAD="$$runtime" ASAN_OPTIONS=detect_leaks=0 \
	UBSAN_OPTIONS=print_stacktrace=1 F2MC8_EXPECT_SANITIZERS=1 \
	F2MC8_LIBRARY=$(SANITIZED) $(TEST)

opcodes:
	$(PYTHON) -m tools.gen_opcodes

clean:
	rm -rf build
	find examples f2mc8emu tests tools -name __pycache__ -type d -prune -exec rm -rf {} +
