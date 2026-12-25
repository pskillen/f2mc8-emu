/* The pins: what the chip does to them. The board's side isn't modelled yet. */
#include <string.h>

#include "machine.h"

static uint32_t level_of(const f2mc8 *m, uint32_t port, uint32_t bit)
{
    return m->low[port] >> bit & 1    ? F2MC8_LOW
           : m->high[port] >> bit & 1 ? F2MC8_HIGH
                                      : F2MC8_RELEASED;
}

void f2mc8_drive(f2mc8 *m, uint32_t port, uint8_t low, uint8_t high)
{
    uint8_t moved = (uint8_t)((m->low[port] ^ low) | (m->high[port] ^ high));
    uint32_t bit;

    if (m->rehearsal)
        return;
    m->low[port] = low;
    m->high[port] = high;
    moved &= m->recorded[port];
    for (bit = 0; moved != 0; bit++, moved >>= 1)
        if (moved & 1)
            f2mc8_log(m, F2MC8_LOG_PIN, 8 * port + bit, 0, level_of(m, port, bit));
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
    *level = level_of(m, pin / 8, pin % 8);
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
