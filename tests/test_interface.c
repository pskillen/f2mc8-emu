/*
 * The C interface, used from C alone. `make sanitize` runs this with leak
 * checking on, which the Python tests can't do.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "f2mc8.h"

#define CHECK(condition)                                                                    \
    do {                                                                                    \
        if (!(condition)) {                                                                 \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #condition);         \
            exit(1);                                                                        \
        }                                                                                   \
    } while (0)

#define SNAPSHOT (sizeof(f2mc8_regs) + sizeof(f2mc8_counts) + 2 * 0x10000)

static f2mc8 *create(uint64_t seed)
{
    f2mc8 *m = NULL;

    CHECK(f2mc8_create("cpu", seed, &m) == F2MC8_OK);
    CHECK(m != NULL);
    return m;
}

static f2mc8_regs get_regs(const f2mc8 *m)
{
    f2mc8_regs regs;

    memset(&regs, 0, sizeof regs);
    regs.size = sizeof regs;
    CHECK(f2mc8_get_regs(m, &regs) == F2MC8_OK);
    return regs;
}

static f2mc8_counts get_counts(const f2mc8 *m)
{
    f2mc8_counts counts;

    memset(&counts, 0, sizeof counts);
    counts.size = sizeof counts;
    CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK);
    return counts;
}

/* Everything that the interface shows of a machine. */
static void snapshot(const f2mc8 *m, uint8_t *to)
{
    f2mc8_regs regs = get_regs(m);
    f2mc8_counts counts = get_counts(m);

    memcpy(to, &regs, sizeof regs);
    to += sizeof regs;
    memcpy(to, &counts, sizeof counts);
    to += sizeof counts;
    CHECK(f2mc8_peek(m, 0, to, 0x10000) == F2MC8_OK);
    CHECK(f2mc8_mem_info(m, 0, to + 0x10000, 0x10000) == F2MC8_OK);
}

static void start_at(f2mc8 *m, uint16_t pc, uint16_t sp, const uint8_t *code, size_t n)
{
    f2mc8_regs regs = get_regs(m);

    regs.pc = pc;
    regs.sp = sp;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    CHECK(f2mc8_poke(m, pc, code, n) == F2MC8_OK);
}

static uint32_t run(f2mc8 *m, uint64_t cycles, uint64_t instructions)
{
    f2mc8_run_args args;
    f2mc8_stop stop;

    memset(&args, 0, sizeof args);
    args.size = sizeof args;
    args.max_cycles = cycles;
    args.max_instructions = instructions;
    stop.size = sizeof stop;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK);
    return stop.reason;
}

static void test_library(void)
{
    uint32_t which;

    CHECK(f2mc8_api() == F2MC8_API);
    CHECK(f2mc8_fault() == 0);
    CHECK(f2mc8_sizeof(0) == 0);
    for (which = F2MC8_SIZEOF_REGS; which <= F2MC8_SIZEOF_LOG; which++)
        CHECK(f2mc8_sizeof(which) > 0);
    CHECK(f2mc8_sizeof(F2MC8_SIZEOF_LOG + 1) == 0);
    CHECK(strcmp(f2mc8_reason_name(F2MC8_STOP_DIVIDE_BY_ZERO), "divide-by-zero") == 0);
    CHECK(strcmp(f2mc8_reason_name(F2MC8_STOP_STACK_FLOOR), "stack-floor") == 0);
    CHECK(strcmp(f2mc8_reason_name(20), "") == 0);
    CHECK(strcmp(f2mc8_reason_name(1000), "") == 0);
}

static void test_errors(void)
{
    f2mc8 *m = NULL;
    f2mc8_regs regs;
    f2mc8_run_args args;
    f2mc8_stop stop;
    uint8_t byte = 0, levels[24] = {0};
    uint64_t count;
    uint32_t number;
    int64_t value;

    CHECK(f2mc8_create(NULL, 1, &m) == F2MC8_E_ARG);
    CHECK(f2mc8_create("cpu", 1, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_create("z80", 1, &m) == F2MC8_E_ARG);
    CHECK(f2mc8_create("mb95f636k", 1, &m) == F2MC8_E_UNSUPPORTED);
    CHECK(m == NULL);
    f2mc8_destroy(NULL);

    m = create(1);
    regs = get_regs(m);
    regs.rp = 32;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_E_ARG);
    regs.rp = 0;
    regs.size = 3;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_E_ARG);
    CHECK(f2mc8_get_regs(m, &regs) == F2MC8_E_ARG);
    CHECK(run(m, 0, 1) == F2MC8_STOP_NOT_STARTED);

    CHECK(f2mc8_peek(m, 0xFFFF, &byte, 1) == F2MC8_OK);
    CHECK(f2mc8_peek(m, 0xFFFF, &byte, 2) == F2MC8_E_ARG);
    CHECK(f2mc8_poke(m, 0x10000, &byte, 0) == F2MC8_E_ARG);
    CHECK(f2mc8_poke(m, 1, &byte, SIZE_MAX) == F2MC8_E_ARG);
    CHECK(f2mc8_load(m, 0x8000, &byte, 1) == F2MC8_E_UNSUPPORTED);

    levels[3] = 4;
    CHECK(f2mc8_set_irq(m, 1, levels) == F2MC8_E_ARG);
    levels[3] = 0;
    CHECK(f2mc8_set_irq(m, 1u << 24, levels) == F2MC8_E_ARG);
    CHECK(f2mc8_step(m, 3, 0, NULL, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_step(m, F2MC8_DO_INTERRUPT, 24, NULL, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_reset(m, 2, NULL, NULL) == F2MC8_E_ARG);

    CHECK(f2mc8_set_option(m, F2MC8_OPT_STACK_FLOOR, -1) == F2MC8_E_ARG);
    CHECK(f2mc8_set_option(m, 99, 0) == F2MC8_E_ARG);
    CHECK(f2mc8_set_option(m, F2MC8_OPT_STACK_FLOOR, 0x200) == F2MC8_OK);
    CHECK(f2mc8_get_option(m, F2MC8_OPT_STACK_FLOOR, &value) == F2MC8_OK && value == 0x200);

    CHECK(f2mc8_set_policy(m, F2MC8_STOP_PC, F2MC8_POLICY_NOTE) == F2MC8_E_ARG);
    CHECK(f2mc8_set_policy(m, F2MC8_STOP_NO_MEMORY, F2MC8_POLICY_NOTE) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_set_policy(m, F2MC8_STOP_NO_MEMORY, F2MC8_POLICY_STOP) == F2MC8_OK);
    CHECK(f2mc8_note_count(m, F2MC8_STOP_CYCLES, &count) == F2MC8_E_ARG);
    CHECK(f2mc8_assumed_count(m, 0, &count) == F2MC8_E_ARG);
    CHECK(f2mc8_assumed_count(m, 1000, &count) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_find(m, "P05", &number) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_log_register(m, 0, F2MC8_READS_STOP) == F2MC8_E_UNSUPPORTED);

    /* A run without a limit, or with flags that mean nothing, is refused. */
    memset(&args, 0, sizeof args);
    args.size = sizeof args;
    stop.size = sizeof stop;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_E_ARG);
    args.max_cycles = 1;
    args.flags = F2MC8_RUN_STOP_SP;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_E_ARG);
    args.flags = 4;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_E_ARG);
    f2mc8_destroy(m);
}

/* A caller built against a shorter struct gets no more than it has room for. */
static void test_struct_sizes(void)
{
    f2mc8 *m = create(1);
    f2mc8_regs regs = get_regs(m);
    const uint32_t size = 6;           /* ends after A */

    regs.a = 0x1234;
    regs.t = 0x5678;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    regs.size = size;
    regs.a = regs.t = 0;
    CHECK(f2mc8_get_regs(m, &regs) == F2MC8_OK);
    CHECK(regs.size == size && regs.a == 0x1234 && regs.t == 0);
    f2mc8_destroy(m);
}

static void test_seed_decides_memory(void)
{
    f2mc8 *one = create(7), *same = create(7), *other = create(8);

    CHECK(memcmp(f2mc8_memory(one), f2mc8_memory(same), 0x10000) == 0);
    CHECK(memcmp(f2mc8_memory(one), f2mc8_memory(other), 0x10000) != 0);
    f2mc8_destroy(one);
    f2mc8_destroy(same);
    f2mc8_destroy(other);
}

/* Any bytes run, in the same way each time, and never outside the machine. */
static void test_random_code_repeats(void)
{
    uint64_t seed;

    for (seed = 0; seed < 40; seed++) {
        f2mc8 *m[2];
        uint8_t *shot[2];
        int i;

        for (i = 0; i < 2; i++) {
            static const uint8_t start[] = {0x00, 0x90, 0x00};
            uint8_t levels[24];
            int n;

            for (n = 0; n < 24; n++)
                levels[n] = (uint8_t)(n % 4);
            m[i] = create(seed);
            CHECK(f2mc8_poke(m[i], 0xFFFD, start, sizeof start) == F2MC8_OK);
            CHECK(f2mc8_reset(m[i], F2MC8_RESET_PIN, NULL, NULL) == F2MC8_OK);
            CHECK(f2mc8_set_irq(m[i], 0x00A5A5, levels) == F2MC8_OK);
            CHECK(f2mc8_set_policy(m[i], F2MC8_STOP_UNDEFINED_OPCODE, F2MC8_POLICY_NOTE) ==
                  F2MC8_OK);
            run(m[i], 200000, 0);
            shot[i] = malloc(SNAPSHOT);
            CHECK(shot[i] != NULL);
            snapshot(m[i], shot[i]);
        }
        CHECK(memcmp(shot[0], shot[1], SNAPSHOT) == 0);
        for (i = 0; i < 2; i++) {
            free(shot[i]);
            f2mc8_destroy(m[i]);
        }
    }
}

static void check_stops_unchanged(f2mc8 *m, uint32_t reason)
{
    uint8_t *before = malloc(SNAPSHOT), *after = malloc(SNAPSHOT);

    CHECK(before != NULL && after != NULL);
    snapshot(m, before);
    CHECK(run(m, 100, 0) == reason);
    snapshot(m, after);
    CHECK(memcmp(before, after, SNAPSHOT) == 0);
    CHECK(run(m, 100, 0) == reason);
    snapshot(m, after);
    CHECK(memcmp(before, after, SNAPSHOT) == 0);
    free(before);
    free(after);
}

static void test_trouble_changes_nothing(void)
{
    static const uint8_t undefined[] = {0x44}, divide[] = {0x11}, call[] = {0x31, 0xA0, 0x00};
    f2mc8 *m = create(3);
    f2mc8_regs regs;

    start_at(m, 0x9000, 0x0400, undefined, sizeof undefined);
    check_stops_unchanged(m, F2MC8_STOP_UNDEFINED_OPCODE);

    CHECK(f2mc8_set_policy(m, F2MC8_STOP_DIVIDE_BY_ZERO, F2MC8_POLICY_STOP) == F2MC8_OK);
    start_at(m, 0x9000, 0x0400, divide, sizeof divide);
    regs = get_regs(m);
    regs.a = 0;
    regs.t = 0x1234;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    check_stops_unchanged(m, F2MC8_STOP_DIVIDE_BY_ZERO);

    /* The first byte would be allowed, the second not. */
    CHECK(f2mc8_set_option(m, F2MC8_OPT_STACK_FLOOR, 0x03FF) == F2MC8_OK);
    start_at(m, 0x9000, 0x0400, call, sizeof call);
    check_stops_unchanged(m, F2MC8_STOP_STACK_FLOOR);

    /* The opcode is in memory, its operand isn't. */
    start_at(m, 0x0077, 0x0400, call, 1);
    check_stops_unchanged(m, F2MC8_STOP_FETCH_FORBIDDEN);
    f2mc8_destroy(m);
}

int main(void)
{
    test_library();
    test_errors();
    test_struct_sizes();
    test_seed_decides_memory();
    test_random_code_repeats();
    test_trouble_changes_nothing();
    puts("test_interface: ok");
    return 0;
}
