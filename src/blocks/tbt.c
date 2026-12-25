/*
 * The time-base timer, MN702-00009 p. 87-98. Its counter is one of the machine's clocks,
 * src/clock.c, as others count it too: here is what the interval timer makes of it.
 */
#include "blocks.h"

#define TBIF 0x80u
#define TBIE 0x40u
#define TBC  0x1Eu
#define TBC_SHIFT 1
#define TCLR 0x01u

struct state {
    uint64_t edge;                 /* the one that will set the flag */
    uint8_t flag;                  /* TBIF. While it is set nothing is booked: no edge matters */
    uint8_t enabled;               /* TBIE */
    uint8_t interval;              /* TBC, in its place */
};

/* 2^n cycles of the source clock, p. 97: the codes aren't in order. */
static enum clock tap(const struct state *s)
{
    static const uint8_t taps[] = {10, 12, 14, 16, 9, 11, 13, 15, 17, 18, 19, 20, 21, 22, 23, 24};

    return TIMEBASE(taps[s->interval >> TBC_SHIFT]);
}

static void book(f2mc8 *m, const struct use *u, const struct state *s)
{
    if (!s->flag)
        f2mc8_book(m, u, 0, f2mc8_edge_time(m, tap(s), s->edge));
}

static void book_next(f2mc8 *m, const struct use *u, struct state *s)
{
    s->edge = f2mc8_next_edge(m, tap(s));
    book(m, u, s);
}

static void tell(f2mc8 *m, const struct use *u, const struct state *s)
{
    f2mc8_request(m, u, 0, s->flag && s->enabled);
}

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state start;
    struct state *s = f2mc8_state(m, u);

    (void)cause;
    *s = start;
    book_next(m, u, s);
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)reg;
    return (uint8_t)((rmw ? TBIF : s->flag) | s->enabled | s->interval);
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);
    const uint8_t flag = s->flag, interval = s->interval;

    (void)w;
    (void)reg;
    s->flag &= value;                  /* a 1 has no effect */
    s->enabled = value & TBIE;
    s->interval = value & TBC;
    if (s->flag != flag || s->interval != interval)
        book_next(m, u, s);
    if (value & TCLR)
        f2mc8_clear_timebase(m);       /* which comes back to clock_changed */
    tell(m, u, s);
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)slot;
    (void)due_ps;
    s->flag = TBIF;
    tell(m, u, s);
}

static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    struct state *s = f2mc8_state(m, u);

    if (what & CLOCK_TIMEBASE_CLEARED)
        book_next(m, u, s);
    else if (what & CLOCK_RATE)
        book(m, u, s);
}

const struct block f2mc8_tbt = {
    .name = "time-base timer",
    .built = 1u << TBT_TBTC,
    .state_size = sizeof(struct state),
    .slots = 1,
    .reset = reset,
    .peek = peek,
    .write = write,
    .event = event,
    .clock = clock_changed,
};
