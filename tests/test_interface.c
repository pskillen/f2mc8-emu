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

#define CHIP_SNAPSHOT (SNAPSHOT + 64 + 64 * 2 * sizeof(uint64_t))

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
    CHECK(f2mc8_create("MB95F636K", 1, &m) == F2MC8_E_ARG);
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
    CHECK(f2mc8_reset(m, 5, NULL, NULL) == F2MC8_E_ARG);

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
    args.flags = 32;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_E_ARG);
    args.flags = 0;
    args.until_ps = 1;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_set_option(m, F2MC8_OPT_MAIN_CR_HZ, 4000000) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_get_option(m, F2MC8_OPT_TIME_FROM, &value) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_set_asleep(m, 1) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_set_asleep(m, 0) == F2MC8_OK);
    CHECK(get_counts(m).time_ps == F2MC8_NO_TIME);
    f2mc8_destroy(m);
}

/* ---- The chip ---- */

static f2mc8 *create_chip(uint64_t seed)
{
    f2mc8 *m = NULL;

    CHECK(f2mc8_create("mb95f636k", seed, &m) == F2MC8_OK);
    return m;
}

static void test_chip_errors(void)
{
    f2mc8 *m = create_chip(1);
    f2mc8_log_entry entry;
    uint8_t bytes[2] = {0x12, 0x34}, levels[24] = {0};
    uint32_t number;
    size_t taken;

    CHECK(f2mc8_memory(m) == NULL);
    CHECK(f2mc8_set_irq(m, 0, levels) == F2MC8_E_UNSUPPORTED);

    /* A range that is only partly right changes nothing. */
    CHECK(f2mc8_load(m, 0x1FFF, bytes, 2) == F2MC8_E_MEMORY);
    CHECK(f2mc8_peek(m, 0x1FFF, bytes, 1) == F2MC8_OK && bytes[0] == 0xFF);
    CHECK(f2mc8_load(m, 0x0100, bytes, 1) == F2MC8_E_MEMORY);
    CHECK(f2mc8_load(m, 0x0078, bytes, 1) == F2MC8_E_MEMORY);
    CHECK(f2mc8_load(m, 0xFFFF, bytes, 2) == F2MC8_E_ARG);
    CHECK(f2mc8_load(m, 0x1000, bytes, 2) == F2MC8_OK);
    CHECK(f2mc8_poke(m, 0x048F, bytes, 2) == F2MC8_E_MEMORY);
    CHECK(f2mc8_poke(m, 0x0077, bytes, 2) == F2MC8_E_MEMORY);
    CHECK(f2mc8_poke(m, 0x1000, bytes, 1) == F2MC8_E_MEMORY);
    CHECK(f2mc8_poke(m, 0x0078, bytes, 1) == F2MC8_OK);
    CHECK(f2mc8_poke(m, 0x048E, bytes, 2) == F2MC8_OK);
    CHECK(f2mc8_peek(m, 0x0000, bytes, 1) == F2MC8_E_MEMORY);
    CHECK(f2mc8_peek(m, 0x008F, bytes, 2) == F2MC8_E_MEMORY);

    CHECK(f2mc8_log_register(m, 0x0004, F2MC8_READS_STOP) == F2MC8_E_MEMORY);
    CHECK(f2mc8_log_register(m, 0x0100, 0) == F2MC8_E_MEMORY);
    CHECK(f2mc8_log_register(m, 0x0060, 256) == F2MC8_E_ARG);
    CHECK(f2mc8_log_register(m, 0x0060, -2) == F2MC8_E_ARG);
    CHECK(f2mc8_log_register(m, 0x0000, 0) == F2MC8_E_ARG);
    CHECK(f2mc8_log_register(m, 0x0000, F2MC8_READS_STOP) == F2MC8_OK);
    CHECK(f2mc8_unlog_register(m, 0x0100) == F2MC8_E_MEMORY);
    CHECK(f2mc8_unlog_register(m, 0x0000) == F2MC8_OK);
    CHECK(f2mc8_log_take(m, &entry, 0, 1, &taken) == F2MC8_E_ARG);
    CHECK(f2mc8_log_take(m, &entry, sizeof entry, 1, &taken) == F2MC8_OK && taken == 0);

    CHECK(f2mc8_pin_find(m, "P08", &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_find(m, "PG0", &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_find(m, "PF2", &number) == F2MC8_OK);
    CHECK(f2mc8_pin_find(m, "P055", &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_find(m, "", &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_output(m, UINT32_MAX, &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_output(m, 27, &number) == F2MC8_E_ARG);         /* there is no PF3 */
    CHECK(f2mc8_pin_record(m, 27, 1) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_record(m, 0, 2) == F2MC8_E_ARG);
    f2mc8_destroy(m);
}

static void test_clock_options(void)
{
    static const struct {
        uint32_t option;
        int64_t lowest, highest, usual;
    } options[] = {
        {F2MC8_OPT_TIME_FROM, F2MC8_TIME_TABLE, F2MC8_TIME_EXTRAS, F2MC8_TIME_TABLE},
        {F2MC8_OPT_MAIN_CR_HZ, 1000000, 100000000, 4000000},
        {F2MC8_OPT_SUB_CR_HZ, 10000, 1000000, 100000},
        {F2MC8_OPT_CRYSTAL_HZ, 1000000, 100000000, 0},
        {F2MC8_OPT_COARSE_STEP_HZ, 0, 1000000, 260000},
        {F2MC8_OPT_FINE_STEP_HZ, 0, 1000000, 17000},
    };
    const size_t count = sizeof options / sizeof options[0];
    f2mc8 *m = create_chip(1);
    int64_t value;
    size_t i;

    for (i = 0; i < count; i++) {
        const uint32_t option = options[i].option;

        CHECK(f2mc8_get_option(m, option, &value) == F2MC8_OK && value == options[i].usual);
        CHECK(f2mc8_set_option(m, option, options[i].lowest - 1) == F2MC8_E_ARG);
        CHECK(f2mc8_set_option(m, option, options[i].highest + 1) == F2MC8_E_ARG);
        CHECK(f2mc8_set_option(m, option, options[i].highest) == F2MC8_OK);
        CHECK(f2mc8_set_option(m, option, options[i].lowest) == F2MC8_OK);
        CHECK(f2mc8_get_option(m, option, &value) == F2MC8_OK && value == options[i].lowest);
    }
    CHECK(f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK);
    for (i = 0; i < count; i++)
        CHECK(f2mc8_set_option(m, options[i].option, options[i].lowest) == F2MC8_E_UNSUPPORTED);
    f2mc8_destroy(m);
}

/* A caller that was built before runs had a time limit. */
static void test_shorter_run_args(void)
{
    /* NOP ; JMP 9000 */
    static const uint8_t code[] = {0x00, 0x21, 0x90, 0x00};
    f2mc8 *m = create_chip(1);
    f2mc8_regs regs = get_regs(m);
    f2mc8_run_args args;
    f2mc8_stop stop;

    CHECK(f2mc8_load(m, 0x9000, code, sizeof code) == F2MC8_OK);
    regs.pc = 0x9000;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    memset(&args, 0xFF, sizeof args);
    args.size = offsetof(f2mc8_run_args, until_ps);
    args.flags = args.reserved = 0;
    args.max_cycles = 100;
    args.max_instructions = 0;
    stop.size = sizeof stop;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_CYCLES);
    args.size = sizeof args;
    args.until_ps = 1;
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_TIME);
    f2mc8_destroy(m);
}

/* A program that is started without a reset finds the registers and the clock all the same. */
static void test_no_reset(void)
{
    static const uint8_t code[] = {
        0x05, 0x79,                /* MOV A,ILR0 */
        0x85, 0x29, 0xFF,          /* MOV DDRF,#FF */
        0x85, 0x2B, 0xFF,          /* MOV DDRG,#FF */
    };
    static const struct {
        const char *pin;
        uint32_t level;
    } pins[] = {{"PF0", F2MC8_LOW}, {"PG1", F2MC8_LOW}, {"P00", F2MC8_RELEASED}};
    f2mc8 *m = create_chip(1);
    f2mc8_regs regs = get_regs(m);
    uint32_t pin, level;
    size_t i;

    CHECK(f2mc8_load(m, 0x9000, code, sizeof code) == F2MC8_OK);
    CHECK(f2mc8_set_option(m, F2MC8_OPT_MAIN_CR_HZ, 8000000) == F2MC8_OK);
    regs.pc = 0x9000;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    CHECK(run(m, 0, 3) == F2MC8_STOP_INSTRUCTIONS);
    CHECK(get_regs(m).a == 0x00FF);
    CHECK(get_counts(m).resets == 0 && get_counts(m).cycles == 11);
    CHECK(get_counts(m).time_ps == 11 * 2000000);
    CHECK(f2mc8_set_option(m, F2MC8_OPT_MAIN_CR_HZ, 4000000) == F2MC8_E_UNSUPPORTED);
    for (i = 0; i < sizeof pins / sizeof pins[0]; i++) {
        CHECK(f2mc8_pin_find(m, pins[i].pin, &pin) == F2MC8_OK);
        CHECK(f2mc8_pin_output(m, pin, &level) == F2MC8_OK && level == pins[i].level);
    }
    f2mc8_destroy(m);
}

/* Steps through a program that sleeps, is woken, sleeps for good and resets the chip. */
static void test_steps_of_a_sleeper(void)
{
    static const uint8_t code[] = {
        0x85, 0x11, 0x64,          /* MOV DLYLA,#100 */
        0x85, 0x12, 0x90,          /* MOV SLOT0A,#0x90: raise request 2 once */
        0x85, 0x79, 0xEF,          /* MOV ILR0,#0xEF: at level 2 */
        0x85, 0x18, 0x01,          /* MOV CMDA,#1: sleep */
        0x85, 0x16, 0x03,          /* MOV LINESA,#3 */
        0x85, 0x18, 0x01, 0x00,    /* MOV CMDA,#1 ; NOP */
        0x85, 0x18, 0x02,          /* MOV CMDA,#2: reset */
    };
    static const uint8_t start[] = {0x00, 0x90, 0x00};
    static const uint32_t kinds[] = {
        F2MC8_STEP_INSTRUCTION, F2MC8_STEP_INSTRUCTION, F2MC8_STEP_INSTRUCTION,
        F2MC8_STEP_INSTRUCTION, F2MC8_STEP_SLEPT, F2MC8_STEP_INSTRUCTION, F2MC8_STEP_INSTRUCTION,
        F2MC8_STEP_STOPPED,
    };
    f2mc8 *m = NULL;
    f2mc8_step_info info;
    f2mc8_stop stop;
    f2mc8_regs regs;
    uint32_t asleep;
    size_t i;

    CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
    CHECK(f2mc8_load(m, 0x9000, code, sizeof code) == F2MC8_OK);
    CHECK(f2mc8_load(m, 0xFFFD, start, sizeof start) == F2MC8_OK);
    CHECK(f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK);
    info.size = sizeof info;
    stop.size = sizeof stop;
    for (i = 0; i < sizeof kinds / sizeof kinds[0]; i++) {
        CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, &info, &stop) == F2MC8_OK);
        CHECK(info.kind == kinds[i]);
    }
    CHECK(stop.reason == F2MC8_STOP_ASLEEP);
    CHECK(get_counts(m).cycles_asleep == 100 - 4 - 4);     /* since the end of the second MOV */
    CHECK(run(m, 0, 1000) == F2MC8_STOP_ASLEEP);

    /* So do registers that are set, but the sleep can be put back. */
    regs = get_regs(m);
    CHECK(f2mc8_get_asleep(m, &asleep) == F2MC8_OK && asleep == 1);
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    CHECK(f2mc8_get_asleep(m, &asleep) == F2MC8_OK && asleep == 0);
    CHECK(f2mc8_set_asleep(m, 2) == F2MC8_E_ARG);
    CHECK(f2mc8_set_asleep(m, 1) == F2MC8_OK);
    CHECK(run(m, 0, 1000) == F2MC8_STOP_ASLEEP);

    /* Asked for by name, an instruction wakes it. */
    CHECK(f2mc8_step(m, F2MC8_DO_INSTRUCTION, 0, &info, &stop) == F2MC8_OK);
    CHECK(info.kind == F2MC8_STEP_INSTRUCTION);
    CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, &info, &stop) == F2MC8_OK);
    CHECK(info.kind == F2MC8_STEP_INSTRUCTION && get_counts(m).resets == 2);
    CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, &info, &stop) == F2MC8_OK);
    CHECK(info.kind == F2MC8_STEP_STOPPED && stop.reason == F2MC8_STOP_RESET);
    CHECK(stop.detail == F2MC8_RESET_SOFTWARE && stop.pc == 0x9000);
    CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, &info, &stop) == F2MC8_OK);
    CHECK(info.kind == F2MC8_STEP_INSTRUCTION);
    f2mc8_destroy(m);
}

/* Logs every register there is, and records every pin. */
static void log_everything(f2mc8 *m, int32_t reads)
{
    uint32_t n;

    for (n = 0; n < 0x1000; n++)
        if (f2mc8_log_register(m, n, reads) != F2MC8_OK)
            f2mc8_log_register(m, n, F2MC8_READS_STOP);
    for (n = 0; n < 64; n++)
        f2mc8_pin_record(m, n, 1);
}

/* Takes the whole log, which must be in order. */
static size_t take_log(f2mc8 *m)
{
    static f2mc8_log_entry entries[5000];
    size_t taken, i;

    CHECK(f2mc8_log_take(m, entries, sizeof entries[0], 5000, &taken) == F2MC8_OK);
    for (i = 1; i < taken; i++)
        CHECK(entries[i - 1].cycles <= entries[i].cycles &&
              entries[i - 1].time_ps <= entries[i].time_ps);
    CHECK(taken == 0 || entries[taken - 1].cycles <= get_counts(m).cycles);
    return taken;
}

/*
 * The most that can go into the log without room being asked for: a step that
 * stacks PC and PS over two ports and moves all their pins twice, then a reset.
 */
static void test_full_log(void)
{
    /* MOV 03,#FF, MOV 03,#0, and again */
    static const uint8_t fill[] = {0x85, 0x03, 0xFF, 0x85, 0x03, 0x00, 0xFE, 0xF8};
    f2mc8 *m = create_chip(1);
    f2mc8_regs regs;
    f2mc8_step_info info;
    f2mc8_stop stop;
    f2mc8_log_entry entry;
    const uint8_t psh = 0xAA;
    size_t taken;
    int i;

    log_everything(m, F2MC8_READS_STOP);
    CHECK(f2mc8_load(m, 0x9000, fill, sizeof fill) == F2MC8_OK);
    regs = get_regs(m);
    regs.pc = 0x9000;
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    CHECK(run(m, 1000000, 0) == F2MC8_STOP_LOG_FULL);

    /* A single step is refused as well. */
    info.size = sizeof info;
    stop.size = sizeof stop;
    CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, &info, &stop) == F2MC8_OK);
    CHECK(info.kind == F2MC8_STEP_STOPPED && stop.reason == F2MC8_STOP_LOG_FULL);

    CHECK(f2mc8_poke(m, 0x0078, &psh, 1) == F2MC8_OK);
    regs = get_regs(m);
    regs.pc = 0x55FF;
    regs.sp = 0x0004;
    regs.h = regs.i = regs.n = regs.z = regs.v = regs.c = 1;       /* CCR FF: DDR0 */
    CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
    /* Take entries until there is just enough room by the rule. */
    while (f2mc8_step(m, F2MC8_DO_INTERRUPT, 0, &info, &stop) == F2MC8_OK &&
           info.kind == F2MC8_STEP_STOPPED) {
        CHECK(stop.reason == F2MC8_STOP_LOG_FULL);
        CHECK(f2mc8_log_take(m, &entry, sizeof entry, 1, &taken) == F2MC8_OK && taken == 1);
    }
    for (i = 0; i < 3; i++)
        CHECK(f2mc8_reset(m, F2MC8_RESET_PIN, NULL, NULL) == F2MC8_OK);
    /* Four registers, at least 16 changes at two ports, 15 pins released (P12 was). */
    CHECK(take_log(m) >= 4096 + 4 + 16 + 15);
    CHECK(take_log(m) == 0);
    f2mc8_destroy(m);
}

/* A caller whose entries are shorter or longer than the library's. */
/* The write that resets the chip is the entry that fills the log. The reset is told first, and once. */
static void test_a_reset_with_a_full_log(void)
{
    static const uint8_t code[] = {0x85, 0x18, 0x02};      /* MOV 18,#2 */
    static const uint8_t start[] = {0, 0x90, 0x00};
    uint32_t way;

    for (way = 0; way < 3; way++) {
        f2mc8 *m = NULL;
        f2mc8_run_args limits;
        f2mc8_access access;
        f2mc8_stop stop;
        uint32_t i;

        memset(&limits, 0, sizeof limits);
        limits.size = sizeof limits;
        limits.max_cycles = 4;
        memset(&access, 0, sizeof access);
        access.kind = F2MC8_WRITE;
        access.addr = 0x11;
        stop.size = sizeof stop;
        CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
        CHECK(f2mc8_load(m, 0x9000, code, sizeof code) == F2MC8_OK);
        CHECK(f2mc8_load(m, 0xFFFD, start, sizeof start) == F2MC8_OK);
        CHECK(f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK);
        CHECK(f2mc8_log_register(m, 0x11, F2MC8_READS_STOP) == F2MC8_OK);
        CHECK(f2mc8_log_register(m, 0x18, F2MC8_READS_STOP) == F2MC8_OK);
        for (i = 0; i < 4096; i++)
            CHECK(f2mc8_bus_access(m, &access, 0, &stop) == F2MC8_OK && stop.reason == 0);
        if (way == 0) {
            CHECK(f2mc8_run(m, &limits, &stop) == F2MC8_OK);
        } else {
            access.addr = 0x18;
            access.value = 2;
            CHECK(f2mc8_bus_access(m, &access, 4, &stop) == F2MC8_OK && stop.reason == 0);
            if (way == 1)
                CHECK(f2mc8_idle(m, &limits, &stop) == F2MC8_OK);
            else
                CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK);
        }
        CHECK(stop.reason == F2MC8_STOP_RESET && stop.detail == F2MC8_RESET_SOFTWARE);
        CHECK(get_counts(m).resets == 2);
        CHECK(run(m, 4, 0) == F2MC8_STOP_LOG_FULL);
        CHECK(take_log(m) == 4097);
        CHECK(f2mc8_idle(m, &limits, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_CYCLES);
        f2mc8_destroy(m);
    }
}

static void test_log_entry_sizes(void)
{
    /* MOV 03,#FF ; MOV 01,#0F */
    static const uint8_t code[] = {0x85, 0x03, 0xFF, 0x85, 0x01, 0x0F};
    const size_t own = sizeof(f2mc8_log_entry), sizes[] = {offsetof(f2mc8_log_entry, time_ps),
                                                           sizeof(f2mc8_log_entry) + 8};
    size_t s, i, taken;

    for (s = 0; s < 2; s++) {
        const size_t size = sizes[s], known = size < own ? size : own;
        f2mc8_log_entry wanted[2];
        uint8_t *out = malloc(2 * size);       /* no byte more, for the sanitizer to see */
        int from;

        CHECK(out != NULL);
        for (from = 0; from < 2; from++) {
            f2mc8 *m = create_chip(1);
            f2mc8_regs regs = get_regs(m);

            CHECK(f2mc8_log_register(m, 0x0001, F2MC8_READS_STOP) == F2MC8_OK);
            CHECK(f2mc8_log_register(m, 0x0003, F2MC8_READS_STOP) == F2MC8_OK);
            CHECK(f2mc8_load(m, 0x9000, code, sizeof code) == F2MC8_OK);
            regs.pc = 0x9000;
            CHECK(f2mc8_set_regs(m, &regs) == F2MC8_OK);
            CHECK(run(m, 0, 2) == F2MC8_STOP_INSTRUCTIONS);
            if (from == 0) {
                CHECK(f2mc8_log_take(m, wanted, own, 2, &taken) == F2MC8_OK && taken == 2);
            } else {
                memset(out, 0xEE, 2 * size);
                CHECK(f2mc8_log_take(m, (f2mc8_log_entry *)(void *)out, size, 2, &taken) ==
                      F2MC8_OK && taken == 2);
            }
            f2mc8_destroy(m);
        }
        CHECK(wanted[0].addr == 0x0003 && wanted[1].addr == 0x0001);
        for (i = 0; i < 2; i++) {
            CHECK(memcmp(out + i * size, &wanted[i], known) == 0);
            for (taken = known; taken < size; taken++)
                CHECK(out[i * size + taken] == 0);
        }
        free(out);
    }
}

/* What the interface shows of a chip, one byte at a time. */
static void chip_snapshot(const f2mc8 *m, uint8_t *to)
{
    f2mc8_regs regs = get_regs(m);
    f2mc8_counts counts = get_counts(m);
    uint32_t addr, n, level;
    uint64_t count;

    memset(to, 0, CHIP_SNAPSHOT);
    memcpy(to, &regs, sizeof regs);
    to += sizeof regs;
    memcpy(to, &counts, sizeof counts);
    to += sizeof counts;
    CHECK(f2mc8_mem_info(m, 0, to, 0x10000) == F2MC8_OK);
    to += 0x10000;
    for (addr = 0; addr < 0x10000; addr++)
        f2mc8_peek(m, addr, to++, 1);
    for (n = 0; n < 64; n++) {
        level = 9;
        f2mc8_pin_output(m, n, &level);
        *to++ = (uint8_t)level;
    }
    for (n = 0; n < 64; n++, to += 2 * sizeof count) {
        count = 0;
        f2mc8_note_count(m, n, &count);
        memcpy(to, &count, sizeof count);
        count = 0;
        f2mc8_assumed_count(m, n, &count);
        memcpy(to + sizeof count, &count, sizeof count);
    }
}

/* ---- Pins and the bench ---- */

static uint32_t pin_named(const f2mc8 *m, const char *name)
{
    uint32_t pin = UINT32_MAX;

    CHECK(f2mc8_pin_find(m, name, &pin) == F2MC8_OK);
    CHECK(strcmp(f2mc8_pin_name(m, pin), name) == 0);
    return pin;
}

/* A watched pin ends the run after the instruction that moved it, a recorded one doesn't. */
static void test_watched_pins(void)
{
    /* MOV 0x01,#1; MOV 0x00,#1; NOP; NOP */
    static const uint8_t code[] = {0x85, 0x01, 0x01, 0x85, 0x00, 0x01, 0x00, 0x00};
    int watch;

    for (watch = 0; watch < 2; watch++) {
        f2mc8_run_args args = {.size = sizeof args, .max_instructions = 3};
        f2mc8_stop stop = {.size = sizeof stop};
        f2mc8 *m = NULL;
        uint32_t pin, level, turn;

        CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
        pin = pin_named(m, "P00");
        start_at(m, 0x100, 0x400, code, sizeof code);
        CHECK((watch ? f2mc8_pin_watch : f2mc8_pin_record)(m, pin, 1) == F2MC8_OK);
        for (turn = 0; watch && turn < 2; turn++) {
            f2mc8_counts counts = {.size = sizeof counts};

            CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK);
            CHECK(stop.reason == F2MC8_STOP_PIN && stop.detail == pin);
            CHECK(stop.pc == 0x103 + 3 * turn);
            CHECK(f2mc8_pin_output(m, pin, &level) == F2MC8_OK && level == turn);
            CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK && counts.instructions == turn + 1);
            args.max_instructions = 2 - turn;
        }
        CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK);
        CHECK(stop.reason == F2MC8_STOP_INSTRUCTIONS && stop.pc == 0x107);
        CHECK(take_log(m) == 2);

        /* By single steps: a change is told in place of the next one. */
        CHECK(f2mc8_pin_watch(m, pin, 1) == F2MC8_OK);
        start_at(m, 0x100, 0x400, (const uint8_t[]){0x85, 0x00, 0x00, 0x00}, 4);
        CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK && stop.pc == 0x103);
        CHECK(stop.reason == F2MC8_STOP_NONE);
        CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK && stop.pc == 0x103);
        CHECK(stop.reason == F2MC8_STOP_PIN);
        CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK && stop.pc == 0x104);
        CHECK(f2mc8_pin_watch(m, pin, 0) == F2MC8_OK && f2mc8_pin_record(m, pin, 0) == F2MC8_OK);
        f2mc8_destroy(m);
    }
}

/* Of several watched pins that have moved the stop has the first. */
static void test_two_watched_pins(void)
{
    static const uint8_t code[] = {0x85, 0x01, 0x03, 0x00};    /* MOV 0x01,#3; NOP */
    f2mc8_run_args args = {.size = sizeof args, .max_instructions = 2};
    f2mc8_stop stop = {.size = sizeof stop};
    f2mc8 *m = NULL;

    CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
    start_at(m, 0x100, 0x400, code, sizeof code);
    f2mc8_pin_watch(m, pin_named(m, "P01"), 1);
    f2mc8_pin_watch(m, pin_named(m, "P00"), 1);
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_PIN);
    CHECK(stop.detail == pin_named(m, "P00"));
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason != F2MC8_STOP_PIN);
    f2mc8_destroy(m);
}

/* Trouble with a pin comes after a change and before a limit, and can be announced first. */
static void test_announced_trouble(void)
{
    static const uint8_t code[] = {0x85, 0x01, 0x01, 0x00, 0x00};    /* MOV 0x01,#1; NOP; NOP */
    int turns;

    for (turns = 0; turns < 4; turns++) {
        const uint32_t lets_go = turns & 1, announces = turns >> 1;
        f2mc8_run_args args = {.size = sizeof args, .max_instructions = 1,
                               .flags = announces ? F2MC8_RUN_ANNOUNCES : 0};
        f2mc8_stop stop = {.size = sizeof stop};
        f2mc8_counts counts = {.size = sizeof counts};
        f2mc8 *m = NULL;
        uint32_t pin, turn;

        CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
        start_at(m, 0x100, 0x400, code, sizeof code);
        pin = pin_named(m, "P00");
        CHECK(f2mc8_pin_watch(m, pin, 1) == F2MC8_OK);
        CHECK(f2mc8_pin_drive(m, pin, F2MC8_HIGH, 0) == F2MC8_OK);
        CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK);
        CHECK(stop.reason == F2MC8_STOP_PIN && stop.detail == pin && stop.value == 0);
        /* The trouble is still there, and no step is made. */
        for (turn = 0; announces && turn < 2; turn++) {
            CHECK((turn ? f2mc8_run : f2mc8_idle)(
                      m, &(f2mc8_run_args){.size = sizeof args, .max_cycles = 1,
                                           .flags = F2MC8_RUN_ANNOUNCES}, &stop) == F2MC8_OK);
            CHECK(stop.reason == F2MC8_STOP_PIN && stop.detail == pin && stop.value == 1);
        }
        CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK && counts.instructions == 1);
        if (lets_go)
            CHECK(f2mc8_pin_drive(m, pin, F2MC8_RELEASED, 0) == F2MC8_OK);
        args.flags = 0;
        CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK);
        CHECK(stop.reason == (lets_go ? F2MC8_STOP_INSTRUCTIONS : F2MC8_STOP_PIN_CONFLICT));
        CHECK(stop.pc == 0x103 + lets_go);
        f2mc8_destroy(m);
    }
}

/*
 * An event inside an instruction drives a pin against the board. The caller hears of it at the end of
 * the instruction and can let go at that moment, before the next call.
 */
static void test_a_conflict_from_inside_a_step(void)
{
    /* MOV 0x11,#2; MOV 0x12,#0xB0; MOV 0x00,#0; NOP: PA0 turns after 2 cycles. */
    static const uint8_t code[] = {0x85, 0x11, 0x02, 0x85, 0x12, 0xB0, 0x85, 0x00, 0x00, 0x00};
    uint32_t lets_go;

    for (lets_go = 0; lets_go < 2; lets_go++) {
        f2mc8_stop stop = {.size = sizeof stop};
        f2mc8 *m = NULL;
        uint32_t pin, level, step;

        CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
        pin = pin_named(m, "PA0");
        start_at(m, 0x100, 0x400, code, sizeof code);
        CHECK(f2mc8_pin_drive(m, pin, F2MC8_LOW, 0) == F2MC8_OK);
        for (step = 0; step < 3; step++) {
            CHECK(f2mc8_pin_output(m, pin, &level) == F2MC8_OK && level != F2MC8_HIGH);
            CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK);
            CHECK(stop.reason == F2MC8_STOP_NONE);
        }
        CHECK(f2mc8_pin_output(m, pin, &level) == F2MC8_OK && level == F2MC8_HIGH);
        if (lets_go)
            CHECK(f2mc8_pin_drive(m, pin, F2MC8_RELEASED, 0) == F2MC8_OK);
        CHECK(f2mc8_step(m, F2MC8_DO_NEXT, 0, NULL, &stop) == F2MC8_OK);
        CHECK(stop.reason == (lets_go ? F2MC8_STOP_NONE : F2MC8_STOP_PIN_CONFLICT));
        f2mc8_destroy(m);
    }
}

/* A run goes on after a stop for a pin, and counts its stop address where it starts. */
static void test_a_stop_address_after_a_pin(void)
{
    /* MOV 0x01,#1; JMP 0x0100 */
    static const uint8_t code[] = {0x85, 0x01, 0x01, 0x21, 0x01, 0x00};
    f2mc8_run_args args = {.size = sizeof args, .max_instructions = 9, .stop_pc = 0x103,
                           .flags = F2MC8_RUN_STOP_PC};
    f2mc8_stop stop = {.size = sizeof stop};
    f2mc8 *m = NULL;
    f2mc8_counts counts = {.size = sizeof counts};

    CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
    start_at(m, 0x100, 0x400, code, sizeof code);
    f2mc8_pin_watch(m, pin_named(m, "P00"), 1);
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_PIN);
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_PC);
    CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK && counts.instructions == 1);
    /* But a run that has got nowhere before the change was told hasn't begun. */
    f2mc8_reset(m, F2MC8_RESET_PIN, NULL, NULL);
    start_at(m, 0x103, 0x400, code + 3, 3);
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_PIN);
    CHECK(f2mc8_run(m, &args, &stop) == F2MC8_OK && stop.pc == 0x103);
    CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK && counts.instructions > 1);
    f2mc8_destroy(m);
}

static void test_pin_and_bench_arguments(void)
{
    f2mc8 *m = NULL, *cpu = create(1);
    f2mc8_run_args args = {.size = sizeof args, .max_cycles = 1};
    f2mc8_stop stop = {.size = sizeof stop};
    f2mc8_access access = {.addr = 0x0100, .kind = F2MC8_WRITE, .value = 5};
    f2mc8_counts counts = {.size = sizeof counts};
    uint32_t pin, number;

    CHECK(f2mc8_create("test", 1, &m) == F2MC8_OK);
    pin = pin_named(m, "PA0");
    CHECK(f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK);
    CHECK(f2mc8_pin_name(m, UINT32_MAX)[0] == 0 && f2mc8_pin_name(m, 12)[0] == 0);
    CHECK(f2mc8_pin_name(NULL, 0)[0] == 0 && f2mc8_pin_name(cpu, 0)[0] == 0);
    CHECK(f2mc8_pin_level(m, pin, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_level(NULL, pin, &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_level(cpu, pin, &number) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_pin_level(m, 12, &number) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_level(m, pin, &number) == F2MC8_OK && number == F2MC8_FLOATING);
    CHECK(f2mc8_pin_drive(m, pin, F2MC8_FLOATING, 0) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_drive(m, 40, F2MC8_LOW, 0) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_drive(m, pin, F2MC8_LOW, 1) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_drive(m, pin, F2MC8_LOW, UINT64_MAX) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_cancel(NULL, pin) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_cancel(cpu, pin) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_pin_cancel(m, 12) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_cancel(m, pin) == F2MC8_OK);
    CHECK(f2mc8_pin_pull(cpu, pin, F2MC8_LOW, 0) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_pin_wire(m, pin, pin) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_wire(m, pin, 12) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_watch(m, pin, 2) == F2MC8_E_ARG);
    CHECK(f2mc8_pin_watch(m, 12, 1) == F2MC8_E_ARG);

    CHECK(f2mc8_get_requests(m, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_get_requests(NULL, &number) == F2MC8_E_ARG);
    CHECK(f2mc8_bus_access(NULL, &access, 0, &stop) == F2MC8_E_ARG);
    CHECK(f2mc8_bus_access(m, NULL, 0, &stop) == F2MC8_E_ARG);
    CHECK(f2mc8_bus_access(m, &access, 0, NULL) == F2MC8_E_ARG);
    CHECK(f2mc8_bus_access(m, &access, 33, &stop) == F2MC8_E_ARG);
    CHECK(f2mc8_bus_access(cpu, &access, 0, &stop) == F2MC8_E_UNSUPPORTED);
    access.rmw = 1;
    CHECK(f2mc8_bus_access(m, &access, 0, &stop) == F2MC8_E_ARG);
    access.rmw = 0;
    access.reserved[2] = 1;
    CHECK(f2mc8_bus_access(m, &access, 0, &stop) == F2MC8_E_ARG);
    access.reserved[2] = 0;
    access.kind = F2MC8_FETCH;
    CHECK(f2mc8_bus_access(m, &access, 0, &stop) == F2MC8_E_ARG);
    access.kind = F2MC8_WRITE;
    CHECK(f2mc8_bus_access(m, &access, 32, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_NONE);
    access.kind = F2MC8_READ;
    access.value = 0;
    CHECK(f2mc8_bus_access(m, &access, 0, &stop) == F2MC8_OK && access.value == 5);

    CHECK(f2mc8_idle(cpu, &args, &stop) == F2MC8_E_UNSUPPORTED);
    CHECK(f2mc8_idle(NULL, &args, &stop) == F2MC8_E_ARG);
    CHECK(f2mc8_idle(m, NULL, &stop) == F2MC8_E_ARG);
    CHECK(f2mc8_idle(m, &args, NULL) == F2MC8_E_ARG);
    args.flags = F2MC8_RUN_STOP_PC;
    CHECK(f2mc8_idle(m, &args, &stop) == F2MC8_E_ARG);
    args.flags = 0;
    args.max_instructions = 1;
    CHECK(f2mc8_idle(m, &args, &stop) == F2MC8_E_ARG);
    args.max_instructions = 0;
    CHECK(f2mc8_idle(m, &args, &stop) == F2MC8_OK && stop.reason == F2MC8_STOP_CYCLES);
    CHECK(f2mc8_get_counts(m, &counts) == F2MC8_OK);
    CHECK(counts.cycles == 7 + 32 && counts.cycles_asleep == 1 && counts.instructions == 0);
    args.max_cycles = 0;
    CHECK(f2mc8_idle(m, &args, &stop) == F2MC8_E_ARG);
    f2mc8_destroy(m);
    f2mc8_destroy(cpu);
}

/*
 * Random code on the chip: it repeats exactly, stays inside the machine, and
 * whatever trouble it meets has changed nothing.
 */
static void test_random_code_on(const char *chip, uint32_t wanted)
{
    static uint8_t shots[3][CHIP_SNAPSHOT];
    static uint8_t image[0x8000];
    uint32_t met = 0;
    uint32_t seed;

    for (seed = 1; seed <= 300; seed++) {
        size_t entries[2];
        uint32_t reasons[2];
        uint32_t state = seed;
        size_t n;
        int i;

        for (n = 0; n < sizeof image; n++) {
            state = state * 1664525u + 1013904223u;
            image[n] = (uint8_t)(state >> 24);
        }
        image[0x7FFD] = 0;
        image[0x7FFE] |= 0x80;
        for (i = 0; i < 2; i++) {
            f2mc8 *m = NULL;
            uint32_t reason, runs = 0;

            CHECK(f2mc8_create(chip, seed, &m) == F2MC8_OK);
            CHECK(f2mc8_load(m, 0x8000, image, sizeof image) == F2MC8_OK);
            if (seed % 4 != 0)
                log_everything(m, seed % 4 == 1 ? 0x5A : F2MC8_READS_STOP);
            if (seed % 3 != 0)
                for (reason = 32; reason < 45; reason++)
                    f2mc8_set_policy(m, reason, F2MC8_POLICY_NOTE);
            CHECK(f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK);
            entries[i] = 0;
            do {
                reason = run(m, 20000, 0);
                entries[i] += take_log(m);
            } while (reason == F2MC8_STOP_LOG_FULL || (reason == F2MC8_STOP_RESET && ++runs < 9));
            reasons[i] = reason;
            chip_snapshot(m, shots[i]);
            if (reason >= 32) {
                CHECK(run(m, 20000, 0) == reason);
                CHECK(take_log(m) == 0);
                chip_snapshot(m, shots[2]);
                CHECK(memcmp(shots[i], shots[2], CHIP_SNAPSHOT) == 0);
                met |= 1u << (reason - 32);
            }
            f2mc8_destroy(m);
        }
        CHECK(reasons[0] == reasons[1] && entries[0] == entries[1]);
        CHECK(memcmp(shots[0], shots[1], CHIP_SNAPSHOT) == 0);
    }
    /* The test is worth little unless it met most kinds of trouble. */
    CHECK((met & wanted) == wanted);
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
    test_chip_errors();
    test_clock_options();
    test_shorter_run_args();
    test_no_reset();
    test_steps_of_a_sleeper();
    test_full_log();
    test_a_reset_with_a_full_log();
    test_watched_pins();
    test_two_watched_pins();
    test_announced_trouble();
    test_a_conflict_from_inside_a_step();
    test_a_stop_address_after_a_pin();
    test_pin_and_bench_arguments();
    test_log_entry_sizes();
    test_random_code_on("mb95f636k", 0x107D);  /* no block has a mode that this version lacks */
    test_random_code_on("test", 0x13D);
    test_struct_sizes();
    test_seed_decides_memory();
    test_random_code_repeats();
    test_trouble_changes_nothing();
    puts("test_interface: ok");
    return 0;
}
