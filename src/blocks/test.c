/*
 * A block that no real chip has. It books events, holds requests and moves pins when a
 * program tells it to, for the tests of everything around the blocks. tests/test_time.py
 * describes its registers from the program's side, and tests/test_pins.py those for pins.
 */
#include "blocks.h"

struct state {
    uint8_t delay[2];              /* high byte first */
    uint8_t setting[SLOTS];
    uint8_t reload[SLOTS][2];      /* the delay with which each slot was last set */
    uint8_t lines;
    uint8_t count;
    uint8_t level;                 /* what the slots do to their pins, a bit for each */
    uint8_t out, in, changes, samples, pull, heard;
    uint8_t data, direction;       /* of its port, where the slots can claim their pins */
};

/* A setting. The block clears BOOKED when an event was the last one. */
#define CLOCK    0x07u
#define REPEATS  0x08u
#define ACTION   0x70u
#define BOOKED   0x80u
enum { ONLY_COUNT, RAISE_0, RAISE_1, TOGGLE, RESET, SAMPLE, ACTIONS };

/* TEST_OUT: the pin is claimed, and driven to one of three levels. */
#define CLAIMS   0x80u
#define LEVEL    0x03u

/*
 * TEST_IN. The block clears LISTENS and ONCE when that one change has come.
 *
 * What an event or a pin does to a register must leave everything allowed there that was:
 * admit has said yes to a write that comes after them, and a bit instruction makes its value
 * from what they have left. So an answer doesn't show in slot 3's BOOKED: with that bit set,
 * a value can be refused that was allowed without it. Clearing it can't do that.
 */
#define LISTENS  0x01u
#define RAISES   0x02u             /* line 0, at each change */
#define ANSWERS  0x04u             /* and books slot 3, whose register doesn't show it */
#define RESETS   0x08u             /* the chip, at that very time */
#define ONCE     0x80u

enum { AWAKE, SLEEP, RESTART, COMMANDS };

static uint32_t word(const uint8_t *bytes)
{
    return (uint32_t)bytes[0] << 8 | bytes[1];
}

/* Its slots have the lowest pins of a port of its own. */
static uint32_t port_of(const struct use *u)
{
    return u->pins[TEST_PIN_0] / 8;
}

static void book(f2mc8 *m, const struct use *u, const struct state *s, uint32_t slot)
{
    const enum clock clock = (enum clock)(s->setting[slot] & CLOCK);
    const uint64_t edge = f2mc8_edges(m, clock, f2mc8_now(m)) + word(s->reload[slot]);

    f2mc8_book(m, u, slot, f2mc8_edge_time(m, clock, edge));
}

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state start;

    (void)cause;
    *(struct state *)f2mc8_state(m, u) = start;
}

/*
 * The pins that a plain read of the data shows: an input, or one that a peripheral has, whatever
 * the direction, so that a test sees what became of it. The ports of a real chip give the latch
 * there: assumption 25. The other bits come from the latch, and for a bit instruction all do.
 */
static uint8_t shown(const f2mc8 *m, const struct use *u, const struct state *s)
{
    const uint32_t port = port_of(u);

    return m->chip->ports[port].pins & ((uint8_t)~s->direction | f2mc8_claimed(m, port));
}

static bool admit_pins(const f2mc8 *m, const struct use *u, struct work *w, uint8_t pins)
{
    uint32_t pin;

    for (pin = 8 * port_of(u); pins != 0; pin++, pins >>= 1)
        if ((pins & 1) && !f2mc8_admit_pin(m, w, pin))
            return false;
    return true;
}

static uint8_t peek_data(const f2mc8 *m, const struct use *u, const struct state *s)
{
    const uint8_t pins = shown(m, u, s);
    uint8_t value = s->data & (uint8_t)~pins;
    uint32_t bit;

    for (bit = 0; bit < 8; bit++)
        if (pins >> bit & 1)
            value |= (uint8_t)(f2mc8_peek_pin(m, 8 * port_of(u) + bit) << bit);
    return value;
}

/* The bits that a program may set in the registers that aren't slots. */
static uint8_t usable(const f2mc8 *m, const struct use *u, uint32_t reg)
{
    switch (reg) {
    case TEST_LINES:
        return 3;
    case TEST_COMMAND:
        return SLEEP | RESTART;
    case TEST_OUT:
        return CLAIMS | LEVEL;
    case TEST_IN:
        return LISTENS | RAISES | ANSWERS | RESETS | ONCE;
    case TEST_LEVEL:
        return 0;
    case TEST_PULL:
        return m->chip->ports[port_of(u)].pull_up;
    default:
        return 0xFF;
    }
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;

    if (access->kind != F2MC8_WRITE) {
        if (access->rmw)
            return true;
        if (reg == TEST_DATA)
            return admit_pins(m, u, w, shown(m, u, s));
        return reg != TEST_LEVEL || f2mc8_admit_pin(m, w, u->pins[TEST_PIN_IN]);
    }
    if (reg >= TEST_SLOT_0 && reg < TEST_LINES) {
        w->reason = F2MC8_STOP_RESERVED_SETTING;
        if ((value & CLOCK) > MCLK_32) {
            w->detail = value & CLOCK;
            return false;
        }
        /* Without a delay only the end of this very instruction is left. */
        if ((value & BOOKED) && word(s->delay) == 0 && (value & (CLOCK | REPEATS))) {
            w->detail = value & (CLOCK | REPEATS);
            return false;
        }
        w->reason = F2MC8_STOP_NONE;
        if ((value & ACTION) >> 4 >= ACTIONS)
            w->detail = value & ACTION;
    } else if (reg == TEST_OUT && (value & LEVEL) > F2MC8_RELEASED) {
        w->reason = F2MC8_STOP_RESERVED_SETTING;
        w->detail = value & LEVEL;
        return false;
    } else {
        w->detail = value & (uint8_t)~usable(m, u, reg);
    }
    if (w->detail != 0)
        w->reason = F2MC8_STOP_UNBUILT_MODE;
    return w->reason == F2MC8_STOP_NONE;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    switch (reg) {
    case TEST_DELAY_HIGH:
    case TEST_DELAY_LOW:
        return s->delay[reg - TEST_DELAY_HIGH];
    case TEST_LINES:
        return rmw ? 0 : s->lines;     /* a flag register, which bit instructions leave alone */
    case TEST_COUNT:
        return s->count;
    case TEST_COMMAND:
        return AWAKE;
    case TEST_OUT:
        return s->out;
    case TEST_IN:
        return s->in;
    case TEST_LEVEL:
        return rmw ? 0 : f2mc8_peek_pin(m, u->pins[TEST_PIN_IN]);
    case TEST_CHANGES:
        return s->changes;
    case TEST_SAMPLES:
        return s->samples;
    case TEST_PULL:
        return s->pull;
    case TEST_HEARD:
        return s->heard;
    case TEST_DATA:
        return rmw ? s->data : peek_data(m, u, s);
    case TEST_DIRECTION:
        return s->direction;
    default:
        return s->setting[reg - TEST_SLOT_0];
    }
}

static void read(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    if (reg == TEST_COUNT)
        s->count = 0;
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);
    uint32_t line;

    (void)w;
    switch (reg) {
    case TEST_DELAY_HIGH:
    case TEST_DELAY_LOW:
        s->delay[reg - TEST_DELAY_HIGH] = value;
        break;
    case TEST_LINES:                   /* a 1 clears */
        s->lines &= (uint8_t)~value;
        for (line = 0; line < LINES; line++)
            f2mc8_request(m, u, line, s->lines >> line & 1);
        break;
    case TEST_COUNT:
        s->count = value;
        break;
    case TEST_COMMAND:
        if (value == SLEEP)
            f2mc8_sleep(m);
        else if (value == RESTART)
            f2mc8_ask_reset(m, F2MC8_RESET_SOFTWARE);
        break;
    case TEST_OUT:
        s->out = value;
        f2mc8_claim(m, u, TEST_PIN_OUT, value & CLAIMS);
        if (value & CLAIMS)
            f2mc8_drive_pin(m, u, TEST_PIN_OUT, value & LEVEL);
        break;
    case TEST_IN:
        s->in = value;
        f2mc8_listen(m, u, TEST_PIN_IN, value & LISTENS);
        break;
    case TEST_LEVEL:
        break;
    case TEST_CHANGES:
        s->changes = value;
        break;
    case TEST_SAMPLES:
        s->samples = value;
        break;
    case TEST_PULL:
        s->pull = value;
        f2mc8_pull_up(m, port_of(u), value);
        break;
    case TEST_HEARD:
        s->heard = value;
        break;
    case TEST_DATA:
    case TEST_DIRECTION:
        *(reg == TEST_DATA ? &s->data : &s->direction) = value;
        f2mc8_drive(m, port_of(u), s->direction & (uint8_t)~s->data, s->direction & s->data);
        break;
    default:
        reg -= TEST_SLOT_0;
        s->setting[reg] = value;
        s->reload[reg][0] = s->delay[0];
        s->reload[reg][1] = s->delay[1];
        if ((value & ACTION) >> 4 == TOGGLE)
            f2mc8_claim(m, u, TEST_PIN_0 + reg, true);
        if (value & BOOKED)
            book(m, u, s, reg);
        else
            f2mc8_cancel(m, u, reg);
        break;
    }
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);
    const uint32_t action = (s->setting[slot] & ACTION) >> 4;

    (void)due_ps;                      /* f2mc8_now gives the same here */
    s->count++;
    if (s->setting[slot] & REPEATS)
        book(m, u, s, slot);
    else
        s->setting[slot] &= (uint8_t)~BOOKED;
    switch (action) {
    case RAISE_0:
    case RAISE_1:
        s->lines |= (uint8_t)(1u << (action - RAISE_0));
        f2mc8_request(m, u, action - RAISE_0, true);
        break;
    case TOGGLE:
        s->level ^= (uint8_t)(1u << slot);
        f2mc8_drive_pin(m, u, TEST_PIN_0 + slot, s->level >> slot & 1);
        break;
    case RESET:
        f2mc8_ask_reset(m, F2MC8_RESET_WATCHDOG);
        break;
    case SAMPLE:
        s->samples = (uint8_t)(s->samples << 1 | f2mc8_sample(m, u, TEST_PIN_IN));
        break;
    }
}

static void pin(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level, uint64_t time_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)role;                        /* it listens to one only, and counts every change */
    (void)time_ps;
    s->changes++;
    s->heard = (uint8_t)level;
    if (s->in & RAISES) {
        s->lines |= 1;
        f2mc8_request(m, u, 0, true);
    }
    if (s->in & ANSWERS) {
        s->reload[SLOTS - 1][0] = s->delay[0];
        s->reload[SLOTS - 1][1] = s->delay[1];
        if (word(s->delay) == 0)       /* the next edge is the first that is still to come */
            s->reload[SLOTS - 1][1] = 1;
        book(m, u, s, SLOTS - 1);
    }
    if (s->in & RESETS)
        f2mc8_ask_reset(m, F2MC8_RESET_WATCHDOG);
    if (s->in & ONCE) {
        s->in &= (uint8_t)~(ONCE | LISTENS);
        f2mc8_listen(m, u, TEST_PIN_IN, false);
    }
}

const struct block f2mc8_test = {
    .name = "test",
    .built = (1u << TEST_REGISTERS) - 1,
    .state_size = sizeof(struct state),
    .slots = SLOTS,
    .roles = TEST_ROLES,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .read = read,
    .write = write,
    .event = event,
    .pin = pin,
};
