/* A machine and everything about it that isn't running it. */
#include <stdlib.h>
#include <string.h>

#include "machine.h"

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

static uint64_t next_random(uint64_t *state)
{
    uint64_t x = *state += 0x9E3779B97F4A7C15u;

    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9u;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBu;
    return x ^ (x >> 31);
}

static bool is_series_member(const char *chip)
{
    static const char *const names[] = {
        "mb95f632h", "mb95f633h", "mb95f634h", "mb95f636h",
        "mb95f632k", "mb95f633k", "mb95f634k", "mb95f636k",
    };
    size_t i;

    for (i = 0; i < sizeof names / sizeof names[0]; i++)
        if (strcmp(chip, names[i]) == 0)
            return true;
    return false;
}

int f2mc8_create(const char *chip, uint64_t seed, f2mc8 **out)
{
    f2mc8 *m;
    size_t i;

    if (chip == NULL || out == NULL)
        return F2MC8_E_ARG;
    if (is_series_member(chip))
        return F2MC8_E_UNSUPPORTED;
    if (strcmp(chip, "cpu") != 0)
        return F2MC8_E_ARG;
    m = calloc(1, sizeof *m);
    if (m == NULL)
        return F2MC8_E_NOMEM;

    for (i = 0; i < sizeof m->mem; i++)
        m->mem[i] = (uint8_t)(next_random(&seed) >> 56);
    memset(m->info, F2MC8_MEM_RAM | F2MC8_MEM_WRITTEN, sizeof m->info);
    m->info[PSH_ADDRESS] = F2MC8_MEM_IO | F2MC8_MEM_WRITTEN;
    m->ccr = m->ccr_before = CCR_RESET;
    m->lowest_sp = NO_PUSH;
    memset(m->levels, 3, sizeof m->levels);
    m->policy[F2MC8_STOP_DIVIDE_BY_ZERO] = F2MC8_POLICY_NOTE;
    m->policy[F2MC8_STOP_UNBUILT_READ] = F2MC8_POLICY_NOTE;
    *out = m;
    return F2MC8_OK;
}

void f2mc8_destroy(f2mc8 *m)
{
    free(m);
}

int f2mc8_set_option(f2mc8 *m, uint32_t option, int64_t value)
{
    if (m == NULL || option != F2MC8_OPT_STACK_FLOOR || value < 0 || value > 0xFFFF)
        return F2MC8_E_ARG;
    m->stack_floor = (uint32_t)value;
    return F2MC8_OK;
}

int f2mc8_get_option(const f2mc8 *m, uint32_t option, int64_t *value)
{
    if (m == NULL || value == NULL || option != F2MC8_OPT_STACK_FLOOR)
        return F2MC8_E_ARG;
    *value = m->stack_floor;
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
    m->log_was_full = false;
    m->state = STARTED;
    return F2MC8_OK;
}

int f2mc8_forget(f2mc8 *m)
{
    if (m == NULL)
        return F2MC8_E_ARG;
    m->h_doubt = 0;
    m->ccr_before = m->ccr;
    m->psh_before = m->psh;
    m->entered = 0;
    m->log_was_full = false;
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
    c.time_ps = F2MC8_NO_TIME;
    f2mc8_give(counts, &c, sizeof c);
    return F2MC8_OK;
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

int f2mc8_load(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n)
{
    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;        /* the bare processor has no flash */
}

int f2mc8_peek(const f2mc8 *m, uint32_t addr, uint8_t *data, size_t n)
{
    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    memcpy(data, m->mem + addr, n);
    if (addr <= PSH_ADDRESS && PSH_ADDRESS < addr + n)
        data[PSH_ADDRESS - addr] = m->psh;
    return F2MC8_OK;
}

int f2mc8_poke(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n)
{
    if (m == NULL || !is_range(addr, data, n))
        return F2MC8_E_ARG;
    m->log_was_full = false;
    memcpy(m->mem + addr, data, n);
    if (addr <= PSH_ADDRESS && PSH_ADDRESS < addr + n)
        m->psh = m->psh_before = data[PSH_ADDRESS - addr];
    return F2MC8_OK;
}

int f2mc8_mem_info(const f2mc8 *m, uint32_t addr, uint8_t *info, size_t n)
{
    if (m == NULL || !is_range(addr, info, n))
        return F2MC8_E_ARG;
    memcpy(info, m->info + addr, n);
    return F2MC8_OK;
}

uint8_t *f2mc8_memory(f2mc8 *m)
{
    return m == NULL ? NULL : m->mem;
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
    };

    return reason < REASONS && names[reason] != NULL ? names[reason] : "";
}

const char *f2mc8_register_name(const f2mc8 *m, uint32_t addr)
{
    (void)m;
    (void)addr;
    return "";                         /* the bare processor has no named registers */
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

/* ---- Not offered by the bare processor ---- */

int f2mc8_log_register(f2mc8 *m, uint32_t addr, int32_t reads)
{
    if (m == NULL || addr > 0xFFFF || reads < F2MC8_READS_STOP || reads > 0xFF)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}

int f2mc8_unlog_register(f2mc8 *m, uint32_t addr)
{
    if (m == NULL || addr > 0xFFFF)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}

int f2mc8_log_take(f2mc8 *m, f2mc8_log_entry *out, size_t entry_size, size_t room, size_t *taken)
{
    if (m == NULL || out == NULL || taken == NULL || entry_size == 0 || room == 0)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}

int f2mc8_pin_find(const f2mc8 *m, const char *name, uint32_t *pin)
{
    if (m == NULL || name == NULL || pin == NULL)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}

int f2mc8_pin_output(const f2mc8 *m, uint32_t pin, uint32_t *level)
{
    (void)pin;
    if (m == NULL || level == NULL)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}

int f2mc8_pin_record(f2mc8 *m, uint32_t pin, uint32_t on)
{
    (void)pin;
    if (m == NULL || on > 1)
        return F2MC8_E_ARG;
    return F2MC8_E_UNSUPPORTED;
}
