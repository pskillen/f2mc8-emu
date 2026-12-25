/*
 * The watchdog, MN702-00009 p. 99-110. Its counter has one bit and counts the edges of a clock
 * that runs on whatever the program does: the second edge after the counter was cleared
 * resets the chip, one to two periods later.
 */
#include "blocks.h"

#define CS    0xC0u
#define CS0   0x40u
#define CS1   0x80u
#define CSP   0x20u
#define HWWDT 0x10u
#define WTE   0x0Fu
#define FEED  0x05u

/* Two bytes of flash decide, p. 588. */
#define ID_ADDRESS 0xFFBEu
#define ID_SOFTWARE 0xA596u
#define ID_STOPS    0xA597u        /* hardware, but not while the processor sleeps */

struct state {
    uint64_t edge;                 /* the next one that it counts */
    uint8_t started;
    uint8_t hardware;              /* HWWDT, started by the reset */
    uint8_t sleeps;                /* it stands still while the processor sleeps, */
    uint8_t stopped;               /* and that is now */
    uint8_t select;                /* CS and CSP */
    uint8_t count;
};

/* p. 107. A cycle of the main clock's source is two of the crystal, as the table has it. */
static enum clock count_clock(const struct state *s)
{
    if (s->select & CSP)
        return SUB_CR(16);
    return TIMEBASE(s->select & CS0 ? 19 : 20);
}

static void book(f2mc8 *m, const struct use *u, const struct state *s)
{
    if (s->started && !s->stopped)
        f2mc8_book(m, u, 0, f2mc8_edge_time(m, count_clock(s), s->edge));
}

static void restart(f2mc8 *m, const struct use *u, struct state *s, uint64_t edge)
{
    s->count = 0;
    s->edge = edge;
    book(m, u, s);
}

static void start(f2mc8 *m, const struct use *u, struct state *s)
{
    s->started = 1;
    if (s->select & CSP)
        f2mc8_assume(m, ASSUME_COUNTERS_START);
    restart(m, u, s, f2mc8_next_edge(m, count_clock(s)));
}

/* An image that has neither byte says nothing about a watchdog, so none is started for it. */
static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state software = {.sleeps = 1};
    struct state *s = f2mc8_state(m, u);
    uint8_t high, low;
    const bool has_high = f2mc8_stored(m, ID_ADDRESS, &high);
    const bool has_low = f2mc8_stored(m, ID_ADDRESS + 1, &low);
    const uint32_t id = (uint32_t)high << 8 | low;

    (void)cause;
    *s = software;
    if ((!has_high && !has_low) || id == ID_SOFTWARE)
        return;
    s->hardware = HWWDT;
    s->sleeps = id == ID_STOPS;
    s->select = CSP;
    start(m, u, s);
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t select = access->value & (CS | CSP);

    (void)reg;
    if (access->kind != F2MC8_WRITE) {
        if (!access->rmw)
            return true;
        w->reason = F2MC8_STOP_RESERVED_SETTING;       /* p. 108: no bit instruction */
        w->detail = WTE;
        return false;
    }
    if (s->started && (s->hardware || (access->value & WTE) != FEED))
        return true;                   /* that changes no bit, p. 103 and 109 */
    if (s->started && select != s->select) {
        w->reason = F2MC8_STOP_RESERVED_SETTING;       /* p. 107 and 109 */
        w->detail = select ^ s->select;
        return false;
    }
    if ((select & (CS1 | CSP)) == CS1) {
        w->reason = F2MC8_STOP_UNBUILT_MODE;           /* the watch prescaler */
        w->detail = CS1;
        return false;
    }
    return true;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)reg;
    (void)rmw;
    return s->select | s->hardware;
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    (void)reg;
    if (s->started) {
        if ((value & WTE) == FEED)
            s->count = 0;              /* the clock that it counts runs on */
        return;
    }
    /* p. 105 selects the clock first. Any value but the key only does that. */
    s->select = value & (CS | CSP);
    if ((value & WTE) == FEED)
        start(m, u, s);
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)slot;
    (void)due_ps;
    if (s->count != 0) {
        f2mc8_ask_reset(m, F2MC8_RESET_WATCHDOG);
        return;
    }
    s->count = 1;
    s->edge++;
    book(m, u, s);
}

static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    struct state *s = f2mc8_state(m, u);

    if (!s->started)
        return;
    if ((what & CLOCK_SLEEP) && s->sleeps) {           /* p. 103 */
        s->stopped = 1;
        s->count = 0;
        f2mc8_cancel(m, u, 0);
    } else if ((what & CLOCK_AWAKE) && s->stopped) {
        s->stopped = 0;
        restart(m, u, s, f2mc8_edges(m, count_clock(s), f2mc8_now(m)) + 1);
    } else if (s->select & CSP) {
        if (what & CLOCK_SUB_CR) {
            f2mc8_assume(m, ASSUME_SUB_CR_OFF);
            restart(m, u, s, f2mc8_next_edge(m, count_clock(s)));
        }
    } else if (what & CLOCK_TIMEBASE_CLEARED) {        /* p. 98 and 103 */
        restart(m, u, s, f2mc8_next_edge(m, count_clock(s)));
    } else if (what & CLOCK_RATE) {
        book(m, u, s);
    }
}

const struct block f2mc8_wdt = {
    .name = "watchdog",
    .built = 1u << WDT_WDTC,
    .state_size = sizeof(struct state),
    .slots = 1,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .write = write,
    .event = event,
    .clock = clock_changed,
};
