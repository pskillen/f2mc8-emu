/*
 * A block that no real chip has. It books events, holds requests and moves pins when a
 * program tells it to, for the tests of everything around the blocks. tests/test_time.py
 * describes its registers from the program's side.
 */
#include "blocks.h"

struct state {
    uint8_t delay[2];              /* high byte first */
    uint8_t setting[SLOTS];
    uint8_t reload[SLOTS][2];      /* the delay with which each slot was last set */
    uint8_t lines;
    uint8_t count;
    uint8_t driven, level;         /* pins, one for each slot */
};

/* A setting. The block clears BOOKED when an event was the last one. */
#define CLOCK    0x07u
#define REPEATS  0x08u
#define ACTION   0x70u
#define BOOKED   0x80u
enum { ONLY_COUNT, RAISE_0, RAISE_1, TOGGLE, RESET, ACTIONS };

enum { AWAKE, SLEEP, RESTART, COMMANDS };

static uint32_t word(const uint8_t *bytes)
{
    return (uint32_t)bytes[0] << 8 | bytes[1];
}

/* The first use of this block has the port after the program's, the next one the next. */
static uint32_t port_of(const f2mc8 *m, const struct use *u)
{
    const struct use *first = m->chip->uses;

    while (first->block != u->block)
        first++;
    return 1 + (uint32_t)(u - first);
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
    f2mc8_drive(m, port_of(m, u), 0, 0);
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;

    if (access->kind != F2MC8_WRITE)
        return true;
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
    } else if ((reg == TEST_LINES && value > 3) || (reg == TEST_COMMAND && value >= COMMANDS)) {
        w->detail = value;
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
    default:
        reg -= TEST_SLOT_0;
        s->setting[reg] = value;
        s->reload[reg][0] = s->delay[0];
        s->reload[reg][1] = s->delay[1];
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
        s->driven |= (uint8_t)(1u << slot);
        s->level ^= (uint8_t)(1u << slot);
        f2mc8_drive(m, port_of(m, u), s->driven & (uint8_t)~s->level, s->driven & s->level);
        break;
    case RESET:
        f2mc8_ask_reset(m, F2MC8_RESET_WATCHDOG);
        break;
    }
}

const struct block f2mc8_test = {
    .name = "test",
    .built = (1u << TEST_REGISTERS) - 1,
    .state_size = sizeof(struct state),
    .slots = SLOTS,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .read = read,
    .write = write,
    .event = event,
};
