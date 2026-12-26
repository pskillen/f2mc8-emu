/*
 * The ports, MN702-00009 p. 81-86, and SYSC, p. 604-608, which says whether some pins are
 * port pins. The drawings of 002-04627 p. 34-54 show how the registers of a port work
 * together, and p. 12 what the choice in SYSC does to the oscillator pins.
 *
 * A pin outside stop and watch mode is
 * - driven to its data bit while its direction bit is 1;
 * - pulled up while its pull-up bit is 1, and it isn't driven low;
 * - an input all the time, whatever the direction, unless AIDRL or SYSC switches that off.
 * A peripheral that drives the pin comes before the port, and one that only reads the pin
 * takes nothing from it: src/pins.c.
 */
#include "blocks.h"

#define SYSC_RESET    0xC3u
#define SYSC_KEPT     0x03u        /* only a power-on resets these, p. 607 */
#define SYSC_RESERVED 0x30u        /* always to be 0, p. 606 */
#define SYSC_PFSEL    0x40u        /* 0: PF0 and PF1 are the crystal's */
#define SYSC_RSTOE    0x02u
#define SYSC_RSTEN    0x01u

struct ports {
    uint8_t data[PORTS], direction[PORTS], pull_up[PORTS];
    uint8_t aidrl, sysc;
    /* What SYSC makes of the pins: those that are port pins, and the reset pin as an input. */
    uint8_t own[PORTS], holds_reset[PORTS];
};

/* The bits of a register that have a pin behind them. */
static uint8_t bits_of(const f2mc8 *m, uint32_t reg)
{
    const struct port *port = &m->chip->ports[reg < PORT_PULL_UP ? reg / 2 : reg - PORT_PULL_UP];

    if (reg >= PORT_AIDRL)
        return 0xFF;
    return reg < PORT_PULL_UP ? port->pins : port->pull_up | port->pull_up_only;
}

/* p. 84. src/pins.c leaves an open-drain pin with data 1 alone: 002-04627 p. 45. */
static void drive(f2mc8 *m, const struct ports *s, uint32_t n)
{
    const uint8_t output = s->direction[n] & s->own[n];

    f2mc8_drive(m, n, output & (uint8_t)~s->data[n], output & s->data[n]);
}

/*
 * p. 607 has no port function on the reset pin. By 002-04627 p. 52 only the reset output
 * keeps the port away from it: without that one the chip would reset itself.
 */
static void look_at_reset_pin(struct work *w, const struct ports *s, uint32_t n)
{
    if (s->direction[n] & (uint8_t)~s->data[n] & s->holds_reset[n])
        f2mc8_rests_on(w, ASSUME_RESET_PIN_LOW);
}

/*
 * The other two things that a pin has. Without the port function it has no pull-up and no
 * input, 002-04627 p. 12; but the reset pin goes on being read, p. 52.
 */
static void pull(f2mc8 *m, const struct ports *s, uint32_t n)
{
    f2mc8_pull_up(m, n, s->pull_up[n] & s->own[n]);
}

static void open_inputs(f2mc8 *m, const struct ports *s, uint32_t n)
{
    const struct port *port = &m->chip->ports[n];
    const uint8_t given_away = port->pins & (uint8_t)~(s->own[n] | port->reset);

    f2mc8_close_inputs(m, n, (port->analogue & (uint8_t)~s->aidrl) | given_away);
}

static void choose_pins(f2mc8 *m, struct ports *s)
{
    uint32_t n;

    for (n = 0; n < PORTS; n++) {
        const struct port *port = &m->chip->ports[n];

        s->own[n] = port->pins & m->chip->own_pins(n, s->sysc);
        s->holds_reset[n] = s->sysc & SYSC_RSTOE ? 0 : port->reset & (uint8_t)~s->own[n];
        open_inputs(m, s, n);
    }
}

static uint8_t sysc_after(const struct ports *s, uint32_t cause)
{
    const uint8_t kept = cause == F2MC8_RESET_POWER_ON ? 0 : SYSC_KEPT;

    return (uint8_t)((s->sysc & kept) | (SYSC_RESET & ~kept));
}

/*
 * The reset output, p. 63 and 607: the reset pin of a port is low during each reset that
 * doesn't come from there, if it is the reset pin and its output is switched on.
 */
static uint8_t reset_output(const f2mc8 *m, const struct ports *s, uint32_t cause, uint32_t n)
{
    const uint8_t sysc = sysc_after(s, cause);

    if (cause == F2MC8_RESET_PIN || !(sysc & SYSC_RSTOE))
        return 0;
    return m->chip->ports[n].reset & (uint8_t)~m->chip->own_pins(n, sysc);
}

static void begin_reset(f2mc8 *m, const struct use *u, uint32_t cause, uint8_t *low)
{
    const struct ports *s = f2mc8_state(m, u);
    uint32_t n;

    for (n = 0; n < PORTS; n++)
        low[n] |= reset_output(m, s, cause, n);
}

/* The core has released all pins already, pull-ups included, before the wait for a clock: p. 62. */
static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    struct ports *s = f2mc8_state(m, u);
    uint32_t n;

    /* What the board does during the waits is still to come: the pin is let go after that. */
    for (n = 0; n < PORTS; n++) {
        const uint8_t low = reset_output(m, s, cause, n);

        if (low == 0)
            continue;
        f2mc8_book(m, u, 0, f2mc8_now(m));
        if (low & f2mc8_followed(m, n)) {
            f2mc8_assume(m, ASSUME_RESET_OUTPUT);
            if (!(sysc_after(s, cause) & SYSC_RSTEN))
                f2mc8_assume(m, ASSUME_RESET_OUTPUT_H);
        }
    }
    s->sysc = sysc_after(s, cause);

    for (n = 0; n < PORTS; n++)
        s->data[n] = s->direction[n] = s->pull_up[n] = 0;
    s->aidrl = m->chip->aidrl;
    choose_pins(m, s);
}

/* The end of a reset output. No program has run since the reset. */
static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    const struct ports *s = f2mc8_state(m, u);
    uint32_t n;

    (void)slot;
    (void)due_ps;
    for (n = 0; n < PORTS; n++)
        if (m->chip->ports[n].reset)
            drive(m, s, n);
}

/*
 * The pins that a plain read of the data shows: the inputs, p. 84. The other bits come from the
 * latch, also under the output of a peripheral. The drawings, 002-04627 p. 34-54, have the
 * direction alone decide: assumption 25.
 */
static uint8_t shown(const f2mc8 *m, const struct ports *s, uint32_t n)
{
    return m->chip->ports[n].pins & (uint8_t)~s->direction[n];
}

/* Where that reads otherwise than the level of a pin that a peripheral drives. */
static bool hides_an_output(const f2mc8 *m, const struct ports *s, uint32_t n)
{
    const uint8_t both = s->direction[n] & f2mc8_claimed(m, n);

    return both != 0 && ((f2mc8_peek_pins(m, n, both) ^ s->data[n]) & both);
}

__attribute__((noinline)) static uint8_t peek_data(const f2mc8 *m, const struct ports *s,
                                                   uint32_t n)
{
    const uint8_t pins = shown(m, s, n);

    return (s->data[n] & (uint8_t)~pins) | f2mc8_peek_pins(m, n, pins);
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct ports *s = f2mc8_state(m, u);
    const uint32_t n = reg / 2;

    if (reg >= PORT_PULL_UP)
        return reg == PORT_AIDRL ? s->aidrl : reg == PORT_SYSC ? s->sysc
                                                               : s->pull_up[reg - PORT_PULL_UP];
    if (reg % 2 == PORT_DIRECTION)
        return s->direction[n];
    if (rmw)                           /* a bit instruction gets the latch: p. 84 and 621 */
        return s->data[n];
    return peek_data(m, s, n);
}

__attribute__((noinline)) static bool admit_read(const f2mc8 *m, const struct use *u,
                                                 struct work *w, uint32_t reg)
{
    const struct ports *s = f2mc8_state(m, u);
    const uint32_t n = reg / 2;
    uint8_t written;

    if (reg < PORT_PULL_UP && reg % 2 == PORT_DATA) {
        written = s->data[n];
        if (!f2mc8_admit_pins(m, w, n, shown(m, s, n)))
            return false;
        if (hides_an_output(m, s, n))
            f2mc8_rests_on(w, ASSUME_LATCH_OR_PIN);
    } else {
        written = peek(m, u, reg, false);
    }
    if (written & (uint8_t)~bits_of(m, reg))
        f2mc8_rests_on(w, ASSUME_BIT_WITHOUT_PIN);
    return true;
}

__attribute__((noinline)) static bool admit_sysc(const f2mc8 *m, const struct ports *s,
                                                 struct work *w, uint8_t value)
{
    uint32_t n;

    if (value & SYSC_RESERVED) {
        w->detail = value & SYSC_RESERVED;
        w->reason = F2MC8_STOP_RESERVED_SETTING;
        return false;
    }
    /*
     * No page says what becomes of a chip that loses its clock. It is refused from the time
     * when main clock mode is selected, as the wait for the crystal can end before the write.
     */
    if ((value & SYSC_PFSEL) && m->crystal_pins && m->crystal_needed) {
        w->detail = SYSC_PFSEL;
        w->reason = F2MC8_STOP_UNBUILT_MODE;
        return false;
    }
    /* By p. 607 the reset pin's data bit is 1 before the pin changes hands. */
    for (n = 0; n < PORTS; n++) {
        const uint8_t moved = m->chip->own_pins(n, value) ^ m->chip->own_pins(n, s->sysc);

        if (moved & m->chip->ports[n].reset & (uint8_t)~s->data[n])
            f2mc8_rests_on(w, ASSUME_RESET_PIN_NOT_READY);
    }
    return true;
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    if (access->kind == F2MC8_WRITE)
        return reg != PORT_SYSC || admit_sysc(m, f2mc8_state(m, u), w, access->value);
    return access->rmw || admit_read(m, u, w, reg);
}

/*
 * A register that sets the pins up. It is apart from write for the speed of data and
 * direction, which programs write all the time.
 *
 * SYSC's bits 3 and 2 choose pins for a timer's clock input and for the PPG. Neither is
 * modelled and each stops by itself, so the choice changes nothing yet.
 */
__attribute__((noinline)) static void set_up(f2mc8 *m, struct ports *s, struct work *w,
                                             uint32_t reg, uint8_t value)
{
    uint32_t n;

    if (reg < PORT_AIDRL) {
        s->pull_up[reg - PORT_PULL_UP] = value;
        pull(m, s, reg - PORT_PULL_UP);
    } else if (reg == PORT_AIDRL) {
        s->aidrl = value;
        for (n = 0; n < PORTS; n++)
            if (m->chip->ports[n].analogue)
                open_inputs(m, s, n);
    } else {
        s->sysc = value;
        choose_pins(m, s);
        for (n = 0; n < PORTS; n++) {
            drive(m, s, n);
            pull(m, s, n);
            look_at_reset_pin(w, s, n);
        }
        f2mc8_give_crystal_pins(m, !(value & SYSC_PFSEL));
    }
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct ports *s = f2mc8_state(m, u);

    if (reg >= PORT_PULL_UP) {
        set_up(m, s, w, reg, value);
        return;
    }
    *(reg % 2 == PORT_DIRECTION ? &s->direction[reg / 2] : &s->data[reg / 2]) = value;
    drive(m, s, reg / 2);
    look_at_reset_pin(w, s, reg / 2);
}

const struct block f2mc8_port = {
    .name = "ports",
    .built = (1u << (PORT_SYSC + 1)) - 1,
    .state_size = sizeof(struct ports),
    .slots = 1,
    .reset = reset,
    .begin_reset = begin_reset,
    .admit = admit,
    .peek = peek,
    .write = write,
    .event = event,
};
