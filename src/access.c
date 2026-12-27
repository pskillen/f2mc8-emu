/*
 * Memory that isn't simply there: registers, flash, RAM that nothing has written,
 * and addresses without anything. And the log.
 *
 * Accesses to written RAM and reads of flash don't come here; src/cpu.c makes
 * them itself.
 */
#include <assert.h>
#include <string.h>

#include "machine.h"

bool f2mc8_stops(const f2mc8 *m, struct work *w, uint32_t reason)
{
    if (m->policy[reason] == F2MC8_POLICY_NOTE) {
        w->noted |= (uint64_t)1 << reason;
        return false;
    }
    w->reason = reason;
    return true;
}

bool f2mc8_breaks(const f2mc8 *m, struct work *w, uint32_t rule)
{
    if (!(m->strict >> (rule - 1) & 1) || !f2mc8_stops(m, w, F2MC8_STOP_STRICT))
        return false;
    w->detail = rule;
    return true;
}

/* ---- May it happen? ---- */

static const struct io_register *register_at(const f2mc8 *m, uint16_t addr)
{
    return &m->chip->registers[SLOT(addr)];
}

static const struct use *use_of(const f2mc8 *m, const struct io_register *reg)
{
    return &m->chip->uses[reg->use];
}

static bool has_built(const struct block *block, const struct io_register *reg)
{
    return block->built >> reg->reg & 1;
}

static bool is_built(const f2mc8 *m, uint16_t addr)
{
    const struct io_register *reg = register_at(m, addr);

    return addr == PSH_ADDRESS || has_built(use_of(m, reg)->block, reg);
}

/*
 * The state that the earlier accesses of the step will have left when this one is made:
 * they are made on it here, with everything that a block can reach beyond its state
 * switched off. The caller puts the old state back.
 */
static void rehearse(f2mc8 *m, const struct work *w, const struct use *use)
{
    struct work scratch = *w;
    uint32_t i;

    m->rehearsal = true;
    for (i = 0; i < w->earlier_count; i++) {
        const f2mc8_access *access = &w->earlier[i];
        const struct io_register *reg = register_at(m, access->addr);

        if (use_of(m, reg) != use)
            continue;
        if (access->kind == F2MC8_WRITE)
            use->block->write(m, use, &scratch, reg->reg, access->value);
        else
            use->block->read(m, use, &scratch, reg->reg);
    }
    m->rehearsal = false;
}

/*
 * With accesses before this one in the step. It is apart from admits because most accesses
 * have none, and room for a block's state on the stack costs each of them time.
 */
__attribute__((noinline)) static bool admits_after(f2mc8 *m, struct work *w,
                                                   const struct use *use, uint32_t reg,
                                                   const f2mc8_access *access)
{
    uint8_t kept[ARENA];
    bool yes;

    memcpy(kept, f2mc8_state(m, use), use->block->state_size);
    rehearse(m, w, use);
    yes = use->block->admit(m, use, w, reg, access);
    memcpy(f2mc8_state(m, use), kept, use->block->state_size);
    return yes;
}

static bool admits(f2mc8 *m, struct work *w, const struct use *use, uint32_t reg, uint16_t addr,
                   uint8_t kind, uint8_t value, bool rmw)
{
    const f2mc8_access access = {.addr = addr, .value = value, .kind = kind, .rmw = rmw};

    if (use->block->admit == NULL)
        return true;
    if (w->earlier_count != 0)
        return admits_after(m, w, use, reg, &access);
    return use->block->admit(m, use, w, reg, &access);
}

/* An access that may happen, for those after it in the same step. */
static bool remember(const struct block *block, struct work *w, uint16_t addr, uint8_t kind,
                     uint8_t value)
{
    if (kind == F2MC8_WRITE ? block->write != NULL : block->read != NULL) {
        f2mc8_access *access = &w->earlier[w->earlier_count++];

        access->addr = addr;
        access->kind = kind;
        access->value = value;
    }
    return true;
}

bool f2mc8_admit_read(f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    const struct io_register *reg;
    const struct block *block;

    w->addr = addr;
    w->access = F2MC8_READ;
    w->value = 0;
    w->detail = 0;
    if (addr == PSH_ADDRESS)
        return true;
    switch (m->info[addr] & F2MC8_MEM_KIND) {
    case F2MC8_MEM_RAM:
        return (m->info[addr] & F2MC8_MEM_WRITTEN) || !f2mc8_stops(m, w, F2MC8_STOP_READ_UNWRITTEN);
    case F2MC8_MEM_IO:
        break;
    case F2MC8_MEM_FLASH:
        return f2mc8_admit_flash_read(m, w, addr, false);
    default:
        w->reason = F2MC8_STOP_NO_MEMORY;
        return false;
    }

    reg = register_at(m, addr);
    block = use_of(m, reg)->block;
    if (has_built(block, reg))
        return admits(m, w, use_of(m, reg), reg->reg, addr, F2MC8_READ, 0, rmw) &&
               remember(block, w, addr, F2MC8_READ, 0);
    if (m->reads[SLOT(addr)] != F2MC8_READS_STOP)
        return true;
    if (reg->unknown == 0 && !m->changed[SLOT(addr)])
        return !f2mc8_stops(m, w, F2MC8_STOP_UNBUILT_READ);
    w->reason = F2MC8_STOP_UNBUILT;
    return false;
}

bool f2mc8_admit_write(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct io_register *reg;
    const struct block *block;

    w->addr = addr;
    w->access = F2MC8_WRITE;
    w->value = value;
    w->detail = 0;
    if (addr == PSH_ADDRESS)
        return true;
    switch (m->info[addr] & F2MC8_MEM_KIND) {
    case F2MC8_MEM_IO:
        break;
    case F2MC8_MEM_RAM:            /* a byte of f2mc8_stack_doubt */
        return true;
    case F2MC8_MEM_FLASH:
        return f2mc8_admit_flash_write(m, w, addr, value);
    default:
        w->reason = F2MC8_STOP_NO_MEMORY;
        return false;
    }

    reg = register_at(m, addr);
    block = use_of(m, reg)->block;
    if (has_built(block, reg))
        return admits(m, w, use_of(m, reg), reg->reg, addr, F2MC8_WRITE, value, false) &&
               remember(block, w, addr, F2MC8_WRITE, value);
    if (m->logged[SLOT(addr)])
        return remember(block, w, addr, F2MC8_WRITE, value);
    if (value == reg->reset && reg->unknown == 0 && !m->changed[SLOT(addr)])
        return remember(block, w, addr, F2MC8_WRITE, value);
    w->reason = F2MC8_STOP_UNBUILT;
    return false;
}

void f2mc8_check_admitted(f2mc8 *m, uint16_t addr, uint8_t value)
{
    struct work w;
    bool allowed;

    memset(&w, 0, sizeof w);
    allowed = f2mc8_admit_write(m, &w, addr, value);
    assert(allowed);
    (void)allowed;
}

/* ---- The log ---- */

void f2mc8_log(f2mc8 *m, uint32_t kind, uint32_t id, uint16_t addr, uint32_t value)
{
    f2mc8_log_entry *entry = &m->log[(m->log_first + m->log_count++) % LOG_SIZE];

    memset(entry, 0, sizeof *entry);
    entry->kind = kind;
    entry->id = id;
    entry->cycles = m->cycles;
    entry->cycles_with_extras = m->cycles_with_extras;
    entry->time_ps = f2mc8_now(m);
    entry->pc = m->step_pc;
    entry->addr = addr;
    entry->value = value;
}

/* True if the address has a register; otherwise *error says what to return. */
static bool finds_register(const f2mc8 *m, uint32_t addr, int *error)
{
    *error = F2MC8_E_ARG;
    if (m == NULL || addr > 0xFFFF)
        return false;
    *error = F2MC8_E_UNSUPPORTED;
    if (m->chip == NULL)
        return false;
    *error = F2MC8_E_MEMORY;
    return (m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_IO;
}

int f2mc8_log_register(f2mc8 *m, uint32_t addr, int32_t reads)
{
    int error;

    if (reads < F2MC8_READS_STOP || reads > 0xFF)
        return F2MC8_E_ARG;
    if (!finds_register(m, addr, &error))
        return error;
    if (reads != F2MC8_READS_STOP && is_built(m, (uint16_t)addr))
        return F2MC8_E_ARG;
    m->logged[SLOT(addr)] = true;
    m->reads[SLOT(addr)] = (int16_t)reads;
    return F2MC8_OK;
}

int f2mc8_unlog_register(f2mc8 *m, uint32_t addr)
{
    int error;

    if (!finds_register(m, addr, &error))
        return error;
    m->logged[SLOT(addr)] = false;
    m->reads[SLOT(addr)] = F2MC8_READS_STOP;
    return F2MC8_OK;
}

int f2mc8_log_flash(f2mc8 *m, uint32_t on)
{
    if (m == NULL || on > 1)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    m->flash_logged = on != 0;
    return F2MC8_OK;
}

int f2mc8_fail_flash(f2mc8 *m, uint32_t what, uint32_t addr)
{
    if (m == NULL || what > F2MC8_FAIL_ERASE)
        return F2MC8_E_ARG;
    if (m->chip == NULL || m->flash_use == NO_USE)
        return F2MC8_E_UNSUPPORTED;
    if (what == F2MC8_FAIL_NONE) {
        m->fail_program = m->fail_erase = 0;
        return F2MC8_OK;
    }
    if (addr != F2MC8_ANY_ADDRESS && (addr > 0xFFFF || (m->info[addr] & F2MC8_MEM_KIND) != F2MC8_MEM_FLASH))
        return F2MC8_E_MEMORY;
    *(what == F2MC8_FAIL_PROGRAM ? &m->fail_program : &m->fail_erase) = addr + 1;
    return F2MC8_OK;
}

int f2mc8_log_take(f2mc8 *m, f2mc8_log_entry *out, size_t entry_size, size_t room, size_t *taken)
{
    const size_t known = entry_size < sizeof *out ? entry_size : sizeof *out;
    size_t n;

    if (m == NULL || out == NULL || taken == NULL || entry_size == 0)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    for (n = 0; n < room && m->log_count > 0; n++) {
        uint8_t *to = (uint8_t *)out + n * entry_size;

        memcpy(to, &m->log[m->log_first], known);
        memset(to + known, 0, entry_size - known);
        m->log_first = (m->log_first + 1) % LOG_SIZE;
        m->log_count--;
    }
    *taken = n;
    return F2MC8_OK;
}

/* ---- Making the access ---- */

uint8_t f2mc8_peek_special(const f2mc8 *m, uint16_t addr, bool rmw)
{
    const struct io_register *reg;

    if (addr == PSH_ADDRESS)
        return m->psh;
    if ((m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH)
        return f2mc8_peek_flash(m, addr);
    if ((m->info[addr] & F2MC8_MEM_KIND) != F2MC8_MEM_IO)
        return m->mem[addr];
    if (m->reads[SLOT(addr)] != F2MC8_READS_STOP)
        return (uint8_t)m->reads[SLOT(addr)];
    if (!is_built(m, addr))
        return m->mem[addr];
    reg = register_at(m, addr);
    return use_of(m, reg)->block->peek(m, use_of(m, reg), reg->reg, rmw);
}

uint8_t f2mc8_read_special(f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    const struct io_register *reg;
    const struct use *use;
    uint8_t value;

    if ((m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH)
        return f2mc8_read_flash(m, w, addr);
    if (addr == PSH_ADDRESS || (m->info[addr] & F2MC8_MEM_KIND) != F2MC8_MEM_IO ||
        !is_built(m, addr))
        return f2mc8_peek_special(m, addr, rmw);
    reg = register_at(m, addr);
    use = use_of(m, reg);
    w->touched |= 1u << reg->use;
    value = use->block->peek(m, use, reg->reg, rmw);
    if (use->block->read != NULL)
        use->block->read(m, use, w, reg->reg);
    return value;
}

/* A write to 0x0078 has been made already, and only leaves its trace here. */
void f2mc8_write_special(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct io_register *reg;
    const struct use *use;

    if (m->chip == NULL)
        return;
    if ((m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH) {
        f2mc8_write_flash(m, w, addr, value);
        return;
    }
    if (m->logged[SLOT(addr)])
        f2mc8_log(m, F2MC8_LOG_REGISTER, 0, addr, value);
    if (addr == PSH_ADDRESS)
        return;
    m->info[addr] |= F2MC8_MEM_WRITTEN;
    reg = register_at(m, addr);
    use = use_of(m, reg);
    if (!has_built(use->block, reg)) {
        if (value != reg->reset || reg->unknown != 0)
            m->changed[SLOT(addr)] = true;
        m->mem[addr] = value;
    }
    if (use->block->write != NULL)
        use->block->write(m, use, w, reg->reg, value);
}

void f2mc8_reset_blocks(f2mc8 *m, uint32_t cause)
{
    uint32_t n;

    for (n = 0; n < m->chip->use_count; n++) {
        const struct use *use = &m->chip->uses[n];

        if (use->block->reset != NULL)
            use->block->reset(m, use, cause);
    }
    m->levels_moved = false;           /* no program did that */
}

void f2mc8_reset_chip(f2mc8 *m, uint32_t cause)
{
    const bool power_on = cause == F2MC8_RESET_POWER_ON;
    uint8_t low[PORTS] = {0};
    uint32_t slot, n;

    if (m->chip == NULL)
        return;
    for (slot = 0; slot < REGISTERS; slot++) {
        const struct io_register *reg = &m->chip->registers[slot];
        uint8_t kept = power_on ? 0 : reg->kept;
        uint8_t *value = &m->mem[SLOT_ADDRESS(slot)];

        *value = (uint8_t)((*value & kept) | (reg->reset & ~kept));
        if (*value == reg->reset)
            m->changed[slot] = false;
    }
    if (power_on)
        f2mc8_scramble_ram(m);
    for (n = 0; n < m->chip->use_count; n++) {
        const struct use *use = &m->chip->uses[n];

        if (use->block->begin_reset != NULL)
            use->block->begin_reset(m, use, cause, low);
    }
    f2mc8_release_pins(m, low);        /* at once; the clocks take their time */
    f2mc8_wait_for_clocks(m, cause);
    f2mc8_start_clocks(m);
    f2mc8_reset_blocks(m, cause);
}
