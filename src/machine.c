/* A machine and everything about it that isn't running it. */
#include <stdlib.h>
#include <string.h>

#include "blocks/blocks.h"

/* ---- Structs with a size ---- */

static uint32_t size_of(const void *sized)
{
    uint32_t size;

    memcpy(&size, sized, sizeof size);
    return size;
}

bool f2mc8_take(void *to, size_t to_size, const void *from)
{
    size_t size;

    if (from == NULL || size_of(from) < sizeof(uint32_t))
        return false;
    size = size_of(from);
    memset(to, 0, to_size);
    memcpy(to, from, size < to_size ? size : to_size);
    return true;
}

bool f2mc8_can_give(const void *to)
{
    return to != NULL && size_of(to) >= sizeof(uint32_t);
}

/* The caller's size field stays as the caller set it. */
void f2mc8_give(void *to, const void *from, size_t from_size)
{
    const size_t head = sizeof(uint32_t);
    size_t size = size_of(to);

    if (size > from_size)
        size = from_size;
    memcpy((uint8_t *)to + head, (const uint8_t *)from + head, size - head);
}

/* ---- Creation ---- */

uint64_t f2mc8_next_random(uint64_t *state)
{
    uint64_t x = *state += 0x9E3779B97F4A7C15u;

    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9u;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBu;
    return x ^ (x >> 31);
}

void f2mc8_scramble_ram(f2mc8 *m)
{
    uint32_t addr;

    for (addr = m->chip->ram.first; addr <= m->chip->ram.last; addr++) {
        m->mem[addr] = (uint8_t)(f2mc8_next_random(&m->random) >> 56);
        m->info[addr] = (m->info[addr] & F2MC8_MEM_RUN) | F2MC8_MEM_RAM | MAY_WRITE;
    }
}

bool f2mc8_stack_doubt(f2mc8 *m, uint16_t addr, uint8_t doubt)
{
    if (m->stacked == STACK_DOUBTS || (m->info[addr] & RAM_WRITTEN) != RAM_WRITTEN)
        return false;
    m->stack_doubt[m->stacked].addr = addr;
    m->stack_doubt[m->stacked].doubt = doubt;
    m->stacked++;
    m->info[addr] &= (uint8_t)~(MAY_READ | MAY_WRITE);
    return true;
}

uint8_t f2mc8_doubt_at(const f2mc8 *m, uint16_t addr)
{
    uint32_t i;

    for (i = 0; i < m->stacked; i++)
        if (m->stack_doubt[i].addr == addr)
            return m->stack_doubt[i].doubt;
    return 0;
}

void f2mc8_drop_doubts(f2mc8 *m, uint32_t addr, size_t n)
{
    uint32_t i = 0;

    while (i < m->stacked) {
        const uint16_t at = m->stack_doubt[i].addr;

        if (at >= addr && at - addr < n) {
            m->info[at] |= MAY_READ | MAY_WRITE;
            m->stack_doubt[i] = m->stack_doubt[--m->stacked];
        } else {
            i++;
        }
    }
}

static void build_processor(f2mc8 *m)
{
    size_t i;

    for (i = 0; i < sizeof m->mem; i++)
        m->mem[i] = (uint8_t)(f2mc8_next_random(&m->random) >> 56);
    memset(m->info, RAM_WRITTEN, sizeof m->info);
    m->policy[F2MC8_STOP_DIVIDE_BY_ZERO] = F2MC8_POLICY_NOTE;
}

/* What a chip has in flash when it leaves the factory, for an image that leaves it out. */
static void trim_in_factory(f2mc8 *m, uint32_t trim)
{
    uint32_t i;

    for (i = 0; i < 3; i++)
        if (!(m->info[CRTDA_ADDRESS + i] & F2MC8_MEM_WRITTEN))
            m->mem[CRTDA_ADDRESS + i] = (uint8_t)(trim >> (16 - 8 * i));
    memcpy(m->factory, m->mem + CRTH_ADDRESS, sizeof m->factory);
}

/*
 * The drawing on p. 590 of MN702-00009 has 4 MHz near this CRTH, and from there both steps reach
 * its ends. It was made with this CRTDA.
 */
#define FACTORY_TRIM 0x101410u

static void build_chip(f2mc8 *m)
{
    const struct chip *chip = m->chip;
    uint32_t slot, i, used = 0;

    for (i = 0; i < 2; i++) {
        size_t size = chip->flash[i].last - chip->flash[i].first + 1;

        memset(m->mem + chip->flash[i].first, 0xFF, size);
        memset(m->info + chip->flash[i].first, F2MC8_MEM_FLASH | MAY_READ, size);
    }
    f2mc8_scramble_ram(m);
    m->main_cr_hz = 4000000;       /* 002-04627 p. 67 */
    m->sub_cr_hz = 100000;         /* p. 67 */
    m->coarse_step_hz = 260000;    /* the middle of what MN702-00009 p. 589 gives */
    m->fine_step_hz = 17000;
    m->unknown_kind = F2MC8_UNKNOWN_RANDOM;
    m->flash_use = NO_USE;
    for (i = 0; i < chip->use_count; i++) {
        if (chip->uses[i].block == &f2mc8_flash)
            m->flash_use = (uint8_t)i;
        m->state_at[i] = (uint16_t)used;
        used += (chip->uses[i].block->state_size + 7u) & ~7u;
    }
    for (slot = 0; slot < REGISTERS; slot++) {
        m->reads[slot] = F2MC8_READS_STOP;
        if (chip->registers[slot].name != NULL) {
            m->mem[SLOT_ADDRESS(slot)] = chip->registers[slot].reset;
            m->info[SLOT_ADDRESS(slot)] = F2MC8_MEM_IO;
        }
    }
    if (m->flash_use != NO_USE)
        trim_in_factory(m, FACTORY_TRIM);
    f2mc8_build_pins(m);
    /* A caller can start a program without a reset, and finds the chip as after one. */
    f2mc8_start_clocks(m);
    f2mc8_reset_blocks(m, F2MC8_RESET_POWER_ON);
}

int f2mc8_create(const char *chip, uint64_t seed, f2mc8 **out)
{
    const struct chip *found;
    f2mc8 *m;

    if (chip == NULL || out == NULL)
        return F2MC8_E_ARG;
    found = f2mc8_find_chip(chip);
    if (found == NULL && strcmp(chip, "cpu") != 0)
        return F2MC8_E_ARG;
    m = calloc(1, sizeof *m);
    if (m == NULL)
        return F2MC8_E_NOMEM;

    m->chip = found;
    m->random = m->chance = seed;
    m->ccr = m->ccr_before = CCR_RESET;
    m->lowest_sp = NO_PUSH;
    memset(m->levels, 3, sizeof m->levels);
    m->at_level[3] = (1u << REQUESTS) - 1;
    m->parts = 1;
    m->event_ps = NEVER;
    m->pins.moved_first = NO_PIN;
    memset(m->due, 0xFF, sizeof m->due);
    m->next_due = NEVER;
    m->reset_asked = m->reset_untold = NO_RESET;
    m->policy[F2MC8_STOP_UNBUILT_READ] = F2MC8_POLICY_NOTE;
    m->policy[F2MC8_STOP_FLASH_UNKNOWN] = F2MC8_POLICY_NOTE;
    if (found != NULL)
        build_chip(m);
    else
        build_processor(m);
    m->info[PSH_ADDRESS] = F2MC8_MEM_IO | F2MC8_MEM_WRITTEN;
    *out = m;
    return F2MC8_OK;
}

void f2mc8_destroy(f2mc8 *m)
{
    free(m);
}

int f2mc8_set_option(f2mc8 *m, uint32_t option, int64_t value)
{
    static const struct {
        int64_t lowest, highest;
    } ranges[] = {
        [F2MC8_OPT_STACK_FLOOR] = {0, 0xFFFF},
        [F2MC8_OPT_TIME_FROM] = {F2MC8_TIME_TABLE, F2MC8_TIME_EXTRAS},
        [F2MC8_OPT_MAIN_CR_HZ] = {1000000, 100000000},
        [F2MC8_OPT_SUB_CR_HZ] = {10000, 1000000},
        [F2MC8_OPT_CRYSTAL_HZ] = {1000000, 100000000},
        [F2MC8_OPT_COARSE_STEP_HZ] = {0, 1000000},
        [F2MC8_OPT_FINE_STEP_HZ] = {0, 1000000},
        [F2MC8_OPT_UNKNOWN_FLASH] = {F2MC8_UNKNOWN_OLD, F2MC8_UNKNOWN_CHANGING},
        [F2MC8_OPT_FLASH_TIME] = {F2MC8_FLASH_TYPICAL, F2MC8_FLASH_SEEDED},
        [F2MC8_OPT_FACTORY_TRIM] = {0, 0x1F1F1F},
        [F2MC8_OPT_STRICT] = {0, (1 << F2MC8_STRICT_RULES) - 1},
    };

    bool at_any_time;

    if (m == NULL || option == 0 || option >= sizeof ranges / sizeof ranges[0] ||
        value < ranges[option].lowest || value > ranges[option].highest)
        return F2MC8_E_ARG;
    at_any_time = option == F2MC8_OPT_STACK_FLOOR || option == F2MC8_OPT_UNKNOWN_FLASH ||
                  option == F2MC8_OPT_FLASH_TIME || option == F2MC8_OPT_STRICT;
    if ((option != F2MC8_OPT_STACK_FLOOR && m->chip == NULL) || (!at_any_time && m->time_ps != 0))
        return F2MC8_E_UNSUPPORTED;
    if (option == F2MC8_OPT_FACTORY_TRIM && (m->flash_use == NO_USE || (value & ~0x1F1F1F) != 0))
        return m->flash_use == NO_USE ? F2MC8_E_UNSUPPORTED : F2MC8_E_ARG;
    switch (option) {
    case F2MC8_OPT_STACK_FLOOR:
        m->stack_floor = (uint32_t)value;
        break;
    case F2MC8_OPT_TIME_FROM:
        m->time_with_extras = value == F2MC8_TIME_EXTRAS;
        break;
    case F2MC8_OPT_MAIN_CR_HZ:
        m->main_cr_hz = (uint32_t)value;
        break;
    case F2MC8_OPT_SUB_CR_HZ:
        m->sub_cr_hz = (uint32_t)value;
        break;
    case F2MC8_OPT_CRYSTAL_HZ:
        m->crystal_hz = (uint32_t)value;
        break;
    case F2MC8_OPT_COARSE_STEP_HZ:
        m->coarse_step_hz = (uint32_t)value;
        break;
    case F2MC8_OPT_FINE_STEP_HZ:
        m->fine_step_hz = (uint32_t)value;
        break;
    case F2MC8_OPT_UNKNOWN_FLASH:
        m->unknown_kind = (uint8_t)value;
        break;
    case F2MC8_OPT_FLASH_TIME:
        m->flash_time = (uint8_t)value;
        break;
    case F2MC8_OPT_FACTORY_TRIM:
        trim_in_factory(m, (uint32_t)value);
        break;
    case F2MC8_OPT_STRICT:
        m->strict = (uint8_t)value;
        break;
    }
    if (option >= F2MC8_OPT_MAIN_CR_HZ && !at_any_time)
        f2mc8_use_options(m);
    return F2MC8_OK;
}

int f2mc8_get_option(const f2mc8 *m, uint32_t option, int64_t *value)
{
    if (m == NULL || value == NULL)
        return F2MC8_E_ARG;
    if (option == F2MC8_OPT_STACK_FLOOR) {
        *value = m->stack_floor;
        return F2MC8_OK;
    }
    if (option < F2MC8_OPT_TIME_FROM || option > F2MC8_OPT_STRICT)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    *value = option == F2MC8_OPT_TIME_FROM        ? m->time_with_extras
             : option == F2MC8_OPT_MAIN_CR_HZ     ? m->main_cr_hz
             : option == F2MC8_OPT_SUB_CR_HZ      ? m->sub_cr_hz
             : option == F2MC8_OPT_CRYSTAL_HZ     ? m->crystal_hz
             : option == F2MC8_OPT_COARSE_STEP_HZ ? m->coarse_step_hz
             : option == F2MC8_OPT_FINE_STEP_HZ   ? m->fine_step_hz
             : option == F2MC8_OPT_UNKNOWN_FLASH  ? m->unknown_kind
             : option == F2MC8_OPT_FLASH_TIME     ? m->flash_time
             : option == F2MC8_OPT_STRICT         ? m->strict
                                                  : (int64_t)m->mem[CRTDA_ADDRESS] << 16 |
                                                        m->factory[0] << 8 | m->factory[1];
    return F2MC8_OK;
}

/* ---- Registers and counts ---- */

int f2mc8_get_regs(const f2mc8 *m, f2mc8_regs *regs)
{
    f2mc8_regs r;

    if (m == NULL || !f2mc8_can_give(regs))
        return F2MC8_E_ARG;
    memset(&r, 0, sizeof r);
    r.a = m->a;
    r.t = m->t;
    r.ix = m->ix;
    r.ep = m->ep;
    r.sp = m->sp;
    r.pc = m->pc;
    r.rp = m->psh >> PSH_RP_SHIFT;
    r.dp = m->psh & PSH_DP;
    r.h = (m->ccr & CCR_H) != 0;
    r.i = (m->ccr & CCR_I) != 0;
    r.il = (m->ccr & CCR_IL) >> CCR_IL_SHIFT;
    r.n = (m->ccr & CCR_N) != 0;
    r.z = (m->ccr & CCR_Z) != 0;
    r.v = (m->ccr & CCR_V) != 0;
    r.c = (m->ccr & CCR_C) != 0;
    f2mc8_give(regs, &r, sizeof r);
    return F2MC8_OK;
}

int f2mc8_set_regs(f2mc8 *m, const f2mc8_regs *regs)
{
    f2mc8_regs r;
    uint8_t ccr;

    if (m == NULL || !f2mc8_take(&r, sizeof r, regs))
        return F2MC8_E_ARG;
    if (r.rp > 31 || r.dp > 7 || r.il > 3 || (r.h | r.i | r.n | r.z | r.v | r.c) > 1)
        return F2MC8_E_ARG;
    if (r.reserved[0] | r.reserved[1] | r.reserved[2])
        return F2MC8_E_ARG;

    ccr = (uint8_t)((r.h ? CCR_H : 0) | (r.i ? CCR_I : 0) | (r.il << CCR_IL_SHIFT) |
                    (r.n ? CCR_N : 0) | (r.z ? CCR_Z : 0) | (r.v ? CCR_V : 0) |
                    (r.c ? CCR_C : 0));
    /* An I, IL, RP or DP that the caller sets was no instruction's doing. */
    if ((ccr ^ m->ccr) & (CCR_I | CCR_IL))
        m->ccr_before = ccr;
    m->a = r.a;
    m->t = r.t;
    m->ix = r.ix;
    m->ep = r.ep;
    m->sp = r.sp;
    m->pc = r.pc;
    if (m->psh != (r.rp << PSH_RP_SHIFT | r.dp))
        m->psh = m->psh_before = (uint8_t)(r.rp << PSH_RP_SHIFT | r.dp);
    m->ccr = ccr;
    m->h_doubt = 0;
    m->paused = false;
    f2mc8_wake(m);
    m->state = STARTED;
    return F2MC8_OK;
}

int f2mc8_get_asleep(const f2mc8 *m, uint32_t *asleep)
{
    if (m == NULL || asleep == NULL)
        return F2MC8_E_ARG;
    *asleep = m->asleep;
    return F2MC8_OK;
}

int f2mc8_set_asleep(f2mc8 *m, uint32_t asleep)
{
    if (m == NULL || asleep > 1)
        return F2MC8_E_ARG;
    if (asleep && (m->chip == NULL || m->state != STARTED))
        return F2MC8_E_UNSUPPORTED;
    if (asleep)
        f2mc8_sleep(m);
    else
        f2mc8_wake(m);
    m->paused = false;
    return F2MC8_OK;
}

int f2mc8_forget(f2mc8 *m)
{
    if (m == NULL)
        return F2MC8_E_ARG;
    m->h_doubt = 0;
    f2mc8_drop_doubts(m, 0, sizeof m->mem);
    m->ccr_before = m->ccr;
    m->psh_before = m->psh;
    m->entered = 0;
    m->levels_moved = false;
    m->paused = false;
    return F2MC8_OK;
}

int f2mc8_get_counts(const f2mc8 *m, f2mc8_counts *counts)
{
    f2mc8_counts c;

    if (m == NULL || !f2mc8_can_give(counts))
        return F2MC8_E_ARG;
    memset(&c, 0, sizeof c);
    c.lowest_sp = m->lowest_sp;
    c.cycles = m->cycles;
    c.cycles_with_extras = m->cycles_with_extras;
    c.instructions = m->instructions;
    c.interrupts = m->interrupts;
    c.resets = m->resets;
    c.time_ps = m->chip == NULL ? F2MC8_NO_TIME : m->time_ps;
    c.cycles_asleep = m->slept;
    c.reset_ps = m->chip == NULL ? F2MC8_NO_TIME : m->reset_ps;
    f2mc8_give(counts, &c, sizeof c);
    return F2MC8_OK;
}

/*
 * Private to the Python binding. Do the first call of a timed run, including
 * the checks on either side, in one crossing. The binding has ruled out work
 * waiting in Python. Leave a log from an interrupted call to the normal path.
 * Return 0 for nothing to do in Python, 1 to handle the stop, 2 to start over.
 */
int f2mc8_pair_step(f2mc8 *m, uint64_t until_ps, f2mc8_counts *start, f2mc8_stop *stop)
{
    const f2mc8_run_args args = {
        .size = sizeof args, .flags = F2MC8_RUN_ANNOUNCES, .until_ps = until_ps
    };

    if (m->time_ps >= until_ps)
        return 0;
    if (m->log_count != 0)
        return 2;
    f2mc8_get_counts(m, start);
    m->paused = false;       /* the empty poke at the start of Machine._run_on */
    f2mc8_run(m, &args, stop);
    return stop->reason != F2MC8_STOP_TIME || m->log_count != 0;
}

int f2mc8_restart_lowest_sp(f2mc8 *m)
{
    if (m == NULL)
        return F2MC8_E_ARG;
    m->lowest_sp = NO_PUSH;
    return F2MC8_OK;
}

/* ---- Memory, from outside ---- */

static bool is_range(uint32_t addr, const void *data, size_t n)
{
    return data != NULL && addr <= 0xFFFF && n <= 0x10000 - addr;
}

/* The bank pointers are the only register that peek and poke reach. */
static bool is_all(const f2mc8 *m, uint32_t addr, size_t n, uint32_t kinds)
{
    for (; n > 0; addr++, n--)
        if (addr != PSH_ADDRESS && !(kinds >> (m->info[addr] & F2MC8_MEM_KIND) & 1))
            return false;
    return true;
}

int f2mc8_load(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n)
{
    size_t i;

    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;    /* the bare processor has no flash */
    if ((addr <= PSH_ADDRESS && PSH_ADDRESS < addr + n) ||
        !is_all(m, addr, n, 1u << F2MC8_MEM_FLASH))
        return F2MC8_E_MEMORY;
    if (m->flash_busy || m->swapped)
        return F2MC8_E_UNSUPPORTED;
    m->paused = false;
    memcpy(m->mem + addr, data, n);
    for (i = 0; i < n; i++) {
        f2mc8_know(m, addr + (uint32_t)i);
        m->info[addr + i] |= F2MC8_MEM_WRITTEN | MAY_READ | MAY_FETCH;
    }
    for (i = 0; i < 2; i++)
        if (addr <= CRTH_ADDRESS + i && CRTH_ADDRESS + i < addr + n)
            m->factory[i] = m->mem[CRTH_ADDRESS + i];
    return F2MC8_OK;
}

int f2mc8_peek(const f2mc8 *m, uint32_t addr, uint8_t *data, size_t n)
{
    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    if (!is_all(m, addr, n, 1u << F2MC8_MEM_RAM | 1u << F2MC8_MEM_FLASH))
        return F2MC8_E_MEMORY;
    memcpy(data, m->mem + addr, n);
    if (addr <= PSH_ADDRESS && PSH_ADDRESS < addr + n)
        data[PSH_ADDRESS - addr] = m->psh;
    return F2MC8_OK;
}

int f2mc8_poke(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n)
{
    size_t i;

    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    if (!is_all(m, addr, n, 1u << F2MC8_MEM_RAM))
        return F2MC8_E_MEMORY;
    m->paused = false;
    f2mc8_drop_doubts(m, addr, n);
    for (i = 0; i < n; i++) {
        if (addr + i == PSH_ADDRESS) {
            m->psh = m->psh_before = data[i];
        } else {
            m->mem[addr + i] = data[i];
            m->info[addr + i] |= RAM_WRITTEN;
        }
    }
    return F2MC8_OK;
}

int f2mc8_mem_info(const f2mc8 *m, uint32_t addr, uint8_t *info, size_t n)
{
    size_t i;

    if (m == NULL || !is_range(addr, info, n))
        return F2MC8_E_ARG;
    for (i = 0; i < n; i++)
        info[i] = (uint8_t)((m->info[addr + i] & INFO_PUBLIC) |
                            (f2mc8_is_unknown(m, addr + (uint32_t)i) ? F2MC8_MEM_UNKNOWN : 0) |
                            (f2mc8_is_erased(m, addr + (uint32_t)i) ? F2MC8_MEM_ERASED : 0));
    return F2MC8_OK;
}

uint8_t *f2mc8_memory(f2mc8 *m)
{
    return m == NULL || m->chip != NULL ? NULL : m->mem;
}

/* ---- Reasons, policies, assumptions ---- */

const char *f2mc8_reason_name(uint32_t reason)
{
    static const char *const names[REASONS] = {
        [F2MC8_STOP_NONE] = "none",
        [F2MC8_STOP_CYCLES] = "cycle-limit",
        [F2MC8_STOP_INSTRUCTIONS] = "instruction-limit",
        [F2MC8_STOP_PC] = "pc",
        [F2MC8_STOP_LOG_FULL] = "log-full",
        [F2MC8_STOP_NOT_STARTED] = "not-started",
        [F2MC8_STOP_TIME] = "time",
        [F2MC8_STOP_RESET] = "reset",
        [F2MC8_STOP_ASLEEP] = "asleep",
        [F2MC8_STOP_PIN] = "pin",
        [F2MC8_STOP_UNDEFINED_OPCODE] = "undefined-opcode",
        [F2MC8_STOP_DIVIDE_BY_ZERO] = "divide-by-zero",
        [F2MC8_STOP_FETCH_UNWRITTEN] = "fetch-unwritten",
        [F2MC8_STOP_FETCH_FORBIDDEN] = "fetch-forbidden",
        [F2MC8_STOP_READ_UNWRITTEN] = "read-unwritten",
        [F2MC8_STOP_NO_MEMORY] = "no-memory",
        [F2MC8_STOP_UNBUILT] = "unbuilt",
        [F2MC8_STOP_UNBUILT_READ] = "unbuilt-read",
        [F2MC8_STOP_UNBUILT_MODE] = "unbuilt-mode",
        [F2MC8_STOP_RESERVED_SETTING] = "reserved-setting",
        [F2MC8_STOP_STACK_FLOOR] = "stack-floor",
        [F2MC8_STOP_PIN_CONFLICT] = "pin-conflict",
        [F2MC8_STOP_PIN_FLOATING] = "pin-floating",
        [F2MC8_STOP_FLASH_UNKNOWN] = "flash-unknown",
        [F2MC8_STOP_FLASH_BUSY] = "flash-busy",
        [F2MC8_STOP_FLASH_IGNORED] = "flash-ignored",
        [F2MC8_STOP_FLASH_COMMAND] = "flash-command",
        [F2MC8_STOP_TRIM_LOST] = "trim-lost",
        [F2MC8_STOP_STRICT] = "strict",
    };

    return reason < REASONS && names[reason] != NULL ? names[reason] : "";
}

const char *f2mc8_register_name(const f2mc8 *m, uint32_t addr)
{
    const char *name = NULL;

    if (m != NULL && m->chip != NULL && (addr < 0x0080 || (addr >= 0x0F80 && addr < 0x1000)))
        name = m->chip->registers[SLOT(addr)].name;
    return name == NULL ? "" : name;
}

static bool is_trouble(uint32_t reason)
{
    return reason >= F2MC8_STOP_UNDEFINED_OPCODE && reason < REASONS;
}

int f2mc8_set_policy(f2mc8 *m, uint32_t reason, uint32_t policy)
{
    if (m == NULL || !is_trouble(reason) || policy > F2MC8_POLICY_NOTE)
        return F2MC8_E_ARG;
    if (policy == F2MC8_POLICY_NOTE) {
        switch (reason) {
        case F2MC8_STOP_UNDEFINED_OPCODE:
        case F2MC8_STOP_DIVIDE_BY_ZERO:
        case F2MC8_STOP_FETCH_UNWRITTEN:
        case F2MC8_STOP_READ_UNWRITTEN:
        case F2MC8_STOP_UNBUILT_READ:
        case F2MC8_STOP_PIN_FLOATING:
        case F2MC8_STOP_FLASH_UNKNOWN:
        case F2MC8_STOP_FLASH_IGNORED:
        case F2MC8_STOP_TRIM_LOST:
        case F2MC8_STOP_STRICT:
            break;
        default:
            return F2MC8_E_UNSUPPORTED;
        }
    }
    m->policy[reason] = (uint8_t)policy;
    return F2MC8_OK;
}

int f2mc8_note_count(const f2mc8 *m, uint32_t reason, uint64_t *count)
{
    if (m == NULL || count == NULL || !is_trouble(reason))
        return F2MC8_E_ARG;
    *count = m->notes[reason];
    return F2MC8_OK;
}

int f2mc8_assumed_count(const f2mc8 *m, uint32_t number, uint64_t *count)
{
    if (m == NULL || count == NULL || number == 0 || number >= ASSUMPTIONS)
        return F2MC8_E_ARG;
    *count = m->assumed[number];
    return F2MC8_OK;
}
