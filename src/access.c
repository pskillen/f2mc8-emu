/*
 * Memory that isn't simply there: registers, ports, flash, RAM that nothing has
 * written, and addresses without anything. And what leaves a trace: the log and
 * the pins.
 *
 * Accesses to written RAM and reads of flash don't come here; src/cpu.c makes
 * them itself.
 */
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

/* ---- May it happen? ---- */

static uint8_t pins_at(const f2mc8 *m, uint16_t addr)
{
    uint32_t i;

    for (i = 0; i < PORTS; i++)
        if (m->chip->ports[i].data == addr)
            return m->chip->ports[i].pins;
    return 0;
}

bool f2mc8_admit_read(const f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    const struct io_register *reg;

    w->addr = addr;
    w->access = F2MC8_READ;
    w->value = 0;
    w->detail = 0;
    if (addr == PSH_ADDRESS)
        return true;
    switch (m->info[addr] & F2MC8_MEM_KIND) {
    case F2MC8_MEM_RAM:
        return !f2mc8_stops(m, w, F2MC8_STOP_READ_UNWRITTEN);
    case F2MC8_MEM_IO:
        break;
    default:
        w->reason = F2MC8_STOP_NO_MEMORY;
        return false;
    }

    reg = &m->chip->registers[SLOT(addr)];
    switch (reg->block) {
    case PORT_DATA:
        /* A plain read gives the pins, which need the board's side. A bit
           instruction gets the stored value: MN702-00009 p. 84 and 621. */
        if (rmw)
            return true;
        w->reason = F2MC8_STOP_UNBUILT_MODE;
        w->detail = pins_at(m, addr);
        return false;
    case UNBUILT:
        if (m->reads[SLOT(addr)] != F2MC8_READS_STOP)
            return true;
        if (reg->unknown == 0 && !m->changed[SLOT(addr)])
            return !f2mc8_stops(m, w, F2MC8_STOP_UNBUILT_READ);
        w->reason = F2MC8_STOP_UNBUILT;
        return false;
    default:
        return true;
    }
}

bool f2mc8_admit_write(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct io_register *reg;

    w->addr = addr;
    w->access = F2MC8_WRITE;
    w->value = value;
    w->detail = 0;
    if (addr == PSH_ADDRESS)
        return true;
    switch (m->info[addr] & F2MC8_MEM_KIND) {
    case F2MC8_MEM_IO:
        break;
    case F2MC8_MEM_FLASH:
        w->reason = F2MC8_STOP_UNBUILT;
        return false;
    default:
        w->reason = F2MC8_STOP_NO_MEMORY;
        return false;
    }

    reg = &m->chip->registers[SLOT(addr)];
    if (reg->block != UNBUILT || m->logged[SLOT(addr)])
        return true;
    if (value == reg->reset && reg->unknown == 0 && !m->changed[SLOT(addr)])
        return true;
    w->reason = F2MC8_STOP_UNBUILT;
    return false;
}

/* ---- The log ---- */

bool f2mc8_log_is_full(const f2mc8 *m)
{
    return LOG_ROOM - LOG_MARGIN < m->log_count;
}

static void append(f2mc8 *m, struct work *w, uint32_t kind, uint32_t id, uint16_t addr,
                   uint32_t value)
{
    f2mc8_log_entry *entry = &m->log[(m->log_first + m->log_count++) % LOG_SIZE];

    memset(entry, 0, sizeof *entry);
    entry->kind = kind;
    entry->id = id;
    entry->pc = m->pc;
    entry->addr = addr;
    entry->value = value;
    w->logged++;
}

void f2mc8_stamp_log(f2mc8 *m, uint32_t entries)
{
    for (; entries > 0; entries--) {
        f2mc8_log_entry *entry = &m->log[(m->log_first + m->log_count - entries) % LOG_SIZE];

        entry->cycles = m->cycles;
        entry->cycles_with_extras = m->cycles_with_extras;
        entry->time_ps = F2MC8_NO_TIME;
    }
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
    if (reads != F2MC8_READS_STOP && m->chip->registers[SLOT(addr)].block != UNBUILT)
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

/* ---- Pins ---- */

struct drive {
    uint8_t low, high;             /* pins driven to that level; the others are released */
};

/* MN702-00009 p. 84. An open-drain pin with data 1 is left alone: 002-04627 p. 45. */
static struct drive drive_of(const f2mc8 *m, uint32_t number)
{
    const struct port *port = &m->chip->ports[number];
    uint8_t own = m->chip->own_pins(number, m->mem[m->chip->pin_select]);
    uint8_t output = m->mem[port->direction] & port->pins & own;
    struct drive drive;

    drive.low = output & (uint8_t)~m->mem[port->data];
    drive.high = output & m->mem[port->data] & (uint8_t)~port->open_drain;
    return drive;
}

static uint32_t level_of(struct drive drive, uint32_t bit)
{
    return drive.low >> bit & 1 ? F2MC8_LOW : drive.high >> bit & 1 ? F2MC8_HIGH : F2MC8_RELEASED;
}

static void look_at_pins(const f2mc8 *m, struct drive *drives)
{
    uint32_t i;

    for (i = 0; i < PORTS; i++)
        drives[i] = drive_of(m, i);
}

static void log_pins(f2mc8 *m, struct work *w, const struct drive *before)
{
    uint32_t i, bit;

    for (i = 0; i < PORTS; i++) {
        struct drive now = drive_of(m, i);
        uint8_t moved = (uint8_t)((now.low ^ before[i].low) | (now.high ^ before[i].high));

        moved &= m->recorded[i];

        for (bit = 0; moved != 0; bit++, moved >>= 1)
            if (moved & 1)
                append(m, w, F2MC8_LOG_PIN, 8 * i + bit, 0, level_of(now, bit));
    }
}

static bool is_pin(const f2mc8 *m, uint32_t pin)
{
    return pin < 8 * PORTS && (m->chip->ports[pin / 8].pins >> pin % 8 & 1);
}

int f2mc8_pin_find(const f2mc8 *m, const char *name, uint32_t *pin)
{
    uint32_t i;

    if (m == NULL || name == NULL || pin == NULL)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    if (strlen(name) != 3 || name[0] != 'P' || name[2] < '0' || name[2] > '7')
        return F2MC8_E_ARG;
    for (i = 0; i < PORTS; i++) {
        uint32_t number = 8 * i + (uint32_t)(name[2] - '0');

        if (m->chip->ports[i].letter == name[1] && is_pin(m, number)) {
            *pin = number;
            return F2MC8_OK;
        }
    }
    return F2MC8_E_ARG;
}

int f2mc8_pin_output(const f2mc8 *m, uint32_t pin, uint32_t *level)
{
    if (m == NULL || level == NULL)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    if (!is_pin(m, pin))
        return F2MC8_E_ARG;
    *level = level_of(drive_of(m, pin / 8), pin % 8);
    return F2MC8_OK;
}

int f2mc8_pin_record(f2mc8 *m, uint32_t pin, uint32_t on)
{
    uint8_t bit;

    if (m == NULL || on > 1)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    if (!is_pin(m, pin))
        return F2MC8_E_ARG;
    bit = (uint8_t)(1u << pin % 8);
    m->recorded[pin / 8] = (uint8_t)((m->recorded[pin / 8] & ~bit) | (on ? bit : 0));
    return F2MC8_OK;
}

/* ---- Making the access ---- */

uint8_t f2mc8_read_special(const f2mc8 *m, uint16_t addr)
{
    if (addr == PSH_ADDRESS)
        return m->psh;
    if ((m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_IO &&
        m->reads[SLOT(addr)] != F2MC8_READS_STOP)
        return (uint8_t)m->reads[SLOT(addr)];
    return m->mem[addr];
}

void f2mc8_write_special(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct io_register *reg;
    struct drive before[PORTS];

    if (m->chip != NULL && m->logged[SLOT(addr)])
        append(m, w, F2MC8_LOG_REGISTER, 0, addr, value);
    m->info[addr] |= F2MC8_MEM_WRITTEN;
    if (addr == PSH_ADDRESS) {
        m->psh = value;
        return;
    }
    reg = &m->chip->registers[SLOT(addr)];
    if (reg->block == UNBUILT) {
        if (value != reg->reset || reg->unknown != 0)
            m->changed[SLOT(addr)] = true;
        if (addr != m->chip->pin_select) {
            m->mem[addr] = value;
            return;
        }
    }
    look_at_pins(m, before);
    m->mem[addr] = value;
    log_pins(m, w, before);
}

void f2mc8_reset_chip(f2mc8 *m, struct work *w, bool power_on)
{
    struct drive before[PORTS];
    uint32_t slot;

    if (m->chip == NULL)
        return;
    look_at_pins(m, before);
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
    log_pins(m, w, before);
}
