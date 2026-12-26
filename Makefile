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
C_TESTS = build/test_interface build/test_blocks
SANITIZED_C_TESTS = $(C_TESTS:build/%=build/sanitize/%)
SETTINGS = build/settings
TEST = $(PYTHON) -m unittest discover -s tests -t .

# The long comparison with the second model, in parts that can run side by side:
# make -j2 compare. Each part repeats alone: make compare-3.
COMPARE_STEPS = 10000000
COMPARE_PARTS = 1 2 3 4 5 6 7 8
COMPARE = $(COMPARE_PARTS:%=compare-%)
# In how many parts the planted faults go: make -j4 FAULT_PARTS=4 faults. Each part uses one
# processor and first runs all its tests without a fault, so more parts than that gain nothing.
# With ONLY=src/pins.c, or numbers of faults, only those are planted.
FAULT_PARTS = 2
ONLY =
FAULTS := $(addprefix faults-,$(shell seq "$(FAULT_PARTS)" 2>/dev/null))

# The command that runs f2mc8dasm, which isn't part of this project.
F2MC8DASM = f2mc8dasm

.PHONY: all check compare $(COMPARE) faults $(FAULTS) speed f2mc8dasm sanitize opcodes clean FORCE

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

$(C_TESTS): build/%: tests/%.c $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -o $@ $< $(SOURCES) $(LDFLAGS)

$(SANITIZED_C_TESTS): build/sanitize/%: tests/%.c $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(SANITIZE) -o $@ $< $(SOURCES) $(LDFLAGS)

# The same once more from one object for each source, for tests/faults.py: a fault in a
# source then compiles that source alone. A header or the table compiles everything.
PLANTED = build/planted
PLANTED_OBJECTS = $(SOURCES:%.c=$(PLANTED)/%.o)
PLANTED_C_TESTS = $(C_TESTS:build/%=$(PLANTED)/%)

$(PLANTED_OBJECTS): $(PLANTED)/%.o: %.c $(HEADERS) $(DECODER) Makefile $(SETTINGS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -c -o $@ $<

$(PLANTED_C_TESTS:=.o): $(PLANTED)/%.o: tests/%.c $(INPUTS)
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -c -o $@ $<

$(PLANTED)/libf2mc8.so: $(PLANTED_OBJECTS)
	$(CC) $(REQUIRED) $(CFLAGS) -shared -o $@ $^ $(LDFLAGS)

$(PLANTED_C_TESTS): %: %.o $(PLANTED_OBJECTS)
	$(CC) $(REQUIRED) $(CFLAGS) -o $@ $^ $(LDFLAGS)

check: $(LIBRARY) $(C_TESTS)
	build/test_interface
	build/test_blocks
	F2MC8_LIBRARY=$(LIBRARY) $(TEST)

compare: $(COMPARE)

$(COMPARE): compare-%: $(LIBRARY)
	F2MC8_LIBRARY=$(LIBRARY) $(PYTHON) -m tests.compare \
		--steps $(COMPARE_STEPS) --part $*/$(words $(COMPARE_PARTS))

# Plants faults in copies of the library, which it builds itself. The package it
# uses needs the library as well.
faults: $(FAULTS)
	@test -n "$(FAULTS)" || { echo "FAULT_PARTS must be a number, such as 4" >&2; exit 1; }

$(FAULTS): faults-%: $(LIBRARY)
	$(PYTHON) -m tests.faults --part $*/$(words $(FAULTS)) $(if $(ONLY),--only $(ONLY))

# Emulated seconds per second at 16 MHz. The limit is low because CI's computers vary.
speed: $(LIBRARY)
	F2MC8_LIBRARY=$(LIBRARY) $(PYTHON) -m tests.speed --at-least 1

# Not part of check, which needs nothing from outside. CONTRIBUTING.md says how to install it.
f2mc8dasm: $(LIBRARY)
	F2MC8_LIBRARY=$(LIBRARY) $(PYTHON) -m tests.f2mc8dasm --tool "$(F2MC8DASM)"

# Python itself isn't instrumented, so the AddressSanitizer runtime has to be
# preloaded. Leak checking is off there because it would report Python's own
# memory; the C test program runs with it on.
sanitize: $(SANITIZED) $(SANITIZED_C_TESTS)
	for test in $(SANITIZED_C_TESTS); do \
		ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=print_stacktrace=1 $$test || exit 1; \
	done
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
	find examples f2mc8emu ref tests tools -name __pycache__ -type d -prune -exec rm -rf {} +
