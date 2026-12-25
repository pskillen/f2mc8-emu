CC = cc
PYTHON = python3
CFLAGS = -O2 -g

REQUIRED = -std=c99 -Wall -Wextra -Werror -pedantic -fPIC -Iinclude
SANITIZE = -O1 -g -fno-omit-frame-pointer \
	-fsanitize=address,undefined -fno-sanitize-recover=all

SOURCES := $(sort $(shell find src -name '*.c'))
HEADERS := $(sort $(shell find include src -name '*.h'))

LIBRARY = build/libf2mc8.so
SANITIZED = build/sanitize/libf2mc8.so
TEST = $(PYTHON) -m unittest discover -s tests -t .

.PHONY: all check sanitize clean

all: $(LIBRARY)

$(LIBRARY): $(SOURCES) $(HEADERS) Makefile
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(CFLAGS) -shared -o $@ $(SOURCES) $(LDFLAGS)

$(SANITIZED): $(SOURCES) $(HEADERS) Makefile
	@mkdir -p $(@D)
	$(CC) $(REQUIRED) $(SANITIZE) -shared -o $@ $(SOURCES) $(LDFLAGS)

check: $(LIBRARY)
	F2MC8_LIBRARY=$(LIBRARY) $(TEST)

# Python itself isn't instrumented, so the AddressSanitizer runtime has to be
# preloaded. Leak checking is off because it would report Python's own memory.
sanitize: $(SANITIZED)
	@runtime=$$($(CC) -print-file-name=libasan.so); \
	test -f "$$runtime" || { \
		echo "make sanitize needs GCC and its libasan" >&2; exit 1; }; \
	echo "testing $(SANITIZED) with $$runtime preloaded"; \
	LD_PRELOAD="$$runtime" ASAN_OPTIONS=detect_leaks=0 \
	UBSAN_OPTIONS=print_stacktrace=1 F2MC8_EXPECT_SANITIZERS=1 \
	F2MC8_LIBRARY=$(SANITIZED) $(TEST)

clean:
	rm -rf build
	find f2mc8emu tests -name __pycache__ -type d -prune -exec rm -rf {} +
