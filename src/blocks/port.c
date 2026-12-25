/*
 * The ports, MN702-00009 p. 81-86, as far as the chip's side of the pins goes. SYSC,
 * p. 606-607, isn't built, but if a program is allowed to write it, the pins follow.
 */
#include "blocks.h"

#define SYSC_RESET 0xC3u
#define SYSC_KEPT  0x03u           /* only a power-on resets these, p. 607 */

struct ports {
    uint8_t data[PORTS], direction[PORTS];
    uint8_t sysc;
};

/* p. 84. An open-drain pin with data 1 is left alone: 002-04627 p. 45. */
static void drive(f2mc8 *m, const struct ports *s, uint32_t n)
{
    const struct port *port = &m->chip->ports[n];
    uint8_t output = s->direction[n] & port->pins & m->chip->own_pins(n, s->sysc);

    f2mc8_drive(m, n, output & (uint8_t)~s->data[n],
                output & s->data[n] & (uint8_t)~port->open_drain);
}

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    struct ports *s = f2mc8_state(m, u);
    uint8_t kept = cause == F2MC8_RESET_POWER_ON ? 0 : SYSC_KEPT;
    uint32_t n;

    s->sysc = (uint8_t)((s->sysc & kept) | (SYSC_RESET & ~kept));
    for (n = 0; n < PORTS; n++) {
        s->data[n] = s->direction[n] = 0;
        drive(m, s, n);
    }
}

/*
 * A plain read of the data gives the pins, which need the board's side. A bit
 * instruction gets the stored value: p. 84 and 621.
 */
static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    (void)u;
    if (access->kind == F2MC8_WRITE || reg % 2 == PORT_DIRECTION || access->rmw)
        return true;
    w->reason = F2MC8_STOP_UNBUILT_MODE;
    w->detail = m->chip->ports[reg / 2].pins;
    return false;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct ports *s = f2mc8_state(m, u);

    (void)rmw;
    return reg % 2 == PORT_DIRECTION ? s->direction[reg / 2] : s->data[reg / 2];
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct ports *s = f2mc8_state(m, u);
    uint32_t n;

    (void)w;
    if (reg < PORT_PULL_UP) {
        *(reg % 2 == PORT_DIRECTION ? &s->direction[reg / 2] : &s->data[reg / 2]) = value;
        drive(m, s, reg / 2);
    } else if (reg == PORT_SYSC) {
        s->sysc = value;
        for (n = 0; n < PORTS; n++)
            drive(m, s, n);
    }
}

const struct block f2mc8_port = {
    .name = "ports",
    .built = (1u << PORT_PULL_UP) - 1,         /* data and direction */
    .state_size = sizeof(struct ports),
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .write = write,
};
