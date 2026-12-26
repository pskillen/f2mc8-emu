/*
 * The 8/16-bit composite timer, MN702-00009 p. 135-174, as an interval timer. Timer n0 is the
 * lower one here and timer n1 the upper one: in 16-bit operation the lower one does all the work.
 * PWM, PWC, input capture and what comes from outside stop.
 *
 * A timer keeps numbers of edges of its count clock, never times. So a change of a clock moves
 * the edges, and not the count.
 */
#include "blocks.h"

/* T00CR0 and T01CR0 */
#define IFE     0x80u
#define C       0x70u
#define C_SHIFT 4
#define F       0x0Fu
enum { ONE_SHOT, CONTINUOUS, FREE_RUN, MODES };
enum { FROM_TIMEBASE = 6, EXTERNAL = 7 };
/* T00CR1 and T01CR1 */
#define STA 0x80u
#define HO  0x40u
#define IE  0x20u
#define IR  0x10u
#define IF  0x04u
#define SO  0x02u
#define OE  0x01u
/* TMCR0 */
#define TO0 0x40u
#define TIS 0x20u
#define MOD 0x10u
#define FE1 0x0Cu
#define FE0 0x03u

struct timer {
    uint64_t from;                 /* while it counts: the edge at which the count was 0, */
    uint64_t match;                /* and the one at which it will be that of the latch */
    uint16_t held;                 /* the count while HO is 1 */
    uint16_t latch;                /* what the count is compared with, p. 139 */
    uint8_t data;                  /* T00DR or T01DR as the comparator will get it */
    uint8_t select;                /* T00CR0 or T01CR0 */
    uint8_t control;               /* STA, HO, IE, SO and OE, in their places */
    uint8_t flag;                  /* IF, in its place */
    uint8_t output;                /* of the last run, */
    uint8_t ran;                   /* and the mode that it had, as in F */
};

struct state {
    struct timer timers[2];
    uint8_t setting;               /* TMCR0 without TO1 and TO0 */
    uint8_t written, read;         /* the two buffers of p. 172 */
    bool waiting;                  /* what is in the first hasn't been taken yet */
};

static bool is_wide(const struct state *s)
{
    return s->setting & MOD;
}

static bool counts(const struct timer *t)
{
    return (t->control & (STA | HO)) == STA;
}

/* For n = CTIMER_LOWER this is a word in 16-bit operation. */
static uint32_t compare_value(const struct state *s, uint32_t n)
{
    return is_wide(s) ? (uint32_t)s->timers[CTIMER_UPPER].data << 8 | s->timers[CTIMER_LOWER].data
                      : s->timers[n].data;
}

static uint32_t highest(const struct state *s)
{
    return is_wide(s) ? 0xFFFF : 0xFF;
}

/*
 * P. 161. The time-base timer gives 2^7 periods of the crystal, which are 2^6 of the source
 * clock, and 2^6 of the other two.
 */
static enum clock clock_of(const struct timer *t)
{
    const uint32_t code = (t->select & C) >> C_SHIFT;

    return code == FROM_TIMEBASE ? TIMEBASE(6) : (enum clock)code;
}

/* Of the lower one in 16-bit operation. */
static uint16_t count_of(const f2mc8 *m, const struct state *s, uint32_t n)
{
    const struct timer *t = &s->timers[n];

    if (!(t->control & STA))
        return 0;                      /* p. 163 */
    if (t->control & HO)
        return t->held;
    return (uint16_t)((f2mc8_edges(m, clock_of(t), f2mc8_now(m)) - t->from) & highest(s));
}

/* TO0 and TO1. After another mode was selected, it is 0 until the timer starts: p. 167. */
static bool output_of(const struct timer *t)
{
    return t->output && t->ran == (t->select & F);
}

static uint32_t level_of(const struct timer *t)
{
    return output_of(t) ? F2MC8_HIGH : F2MC8_LOW;
}

/* What the timer's output and its flag mean for the rest of the chip. */
static void show(f2mc8 *m, const struct use *u, const struct state *s, uint32_t n)
{
    const struct timer *t = &s->timers[n];

    if (t->control & OE)
        f2mc8_drive_pin(m, u, n, level_of(t));
    f2mc8_request(m, u, n, t->flag && (t->control & IE) && (t->select & IFE));
}

/* ---- Counting ---- */

static void book(f2mc8 *m, const struct use *u, const struct state *s, uint32_t n)
{
    const struct timer *t = &s->timers[n];
    const enum clock clock = clock_of(t);
    const uint64_t now = f2mc8_now(m);

    /* An edge at the end of the write that stops its clock has been, but has no time any more. */
    f2mc8_book(m, u, n,
               f2mc8_edges(m, clock, now) >= t->match ? now : f2mc8_edge_time(m, clock, t->match));
}

/* Edges until a count gets to the latch's value. If it is there, that is a whole turn away. */
static uint64_t distance(const struct state *s, uint32_t latch, uint32_t count)
{
    const uint32_t edges = (latch - count) & highest(s);

    return edges != 0 ? edges : highest(s) + 1u;
}

/* The timer goes on from the count that it holds. The next edge makes that one more. */
static void go_on(f2mc8 *m, const struct use *u, struct state *s, uint32_t n)
{
    struct timer *t = &s->timers[n];
    const uint64_t last = f2mc8_next_edge(m, clock_of(t)) - 1;

    t->from = last - t->held;
    t->match = last + distance(s, t->latch, t->held);
    book(m, u, s, n);
}

static void start(f2mc8 *m, const struct use *u, struct state *s, uint32_t n)
{
    struct timer *t = &s->timers[n];
    const enum clock clock = clock_of(t);

    t->latch = (uint16_t)compare_value(s, n);
    t->held = 0;
    t->output = (t->control & SO) != 0;
    t->ran = t->select & F;
    f2mc8_assume(m, ASSUME_FIRST_PERIOD);
    if (clock > MCLK && clock <= MCLK_32)
        f2mc8_assume(m, ASSUME_COUNTERS_START);
    if (is_wide(s) && ((s->timers[CTIMER_UPPER].select ^ t->select) & F) != 0)
        f2mc8_assume(m, ASSUME_UPPER_TIMER);
    if (!(t->control & HO))
        go_on(m, u, s, n);
}

static void suspend(f2mc8 *m, const struct use *u, const struct state *s, struct timer *t,
                    uint32_t n)
{
    t->held = (uint16_t)((f2mc8_next_edge(m, clock_of(t)) - 1 - t->from) & highest(s));
    f2mc8_cancel(m, u, n);
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);
    struct timer *t = &s->timers[slot];
    const uint32_t latch = t->latch;

    (void)due_ps;
    f2mc8_assume(m, ASSUME_COUNTS_PER_PERIOD);
    t->flag = IF;
    t->output ^= 1;
    t->latch = (uint16_t)compare_value(s, slot);
    switch (t->select & F) {
    case ONE_SHOT:
        t->control &= (uint8_t)~STA;
        if (is_wide(s))
            s->timers[CTIMER_UPPER].control &= (uint8_t)~STA;
        break;
    case CONTINUOUS:
        t->from = t->match;
        t->match += t->latch;
        book(m, u, s, slot);
        break;
    default:
        t->match += distance(s, t->latch, latch);
        book(m, u, s, slot);
        break;
    }
    show(m, u, s, slot);
}

static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    const struct state *s = f2mc8_state(m, u);
    uint32_t n;

    if (!(what & (CLOCK_RATE | CLOCK_TIMEBASE_CLEARED)))
        return;
    for (n = CTIMER_LOWER; n <= (is_wide(s) ? CTIMER_LOWER : CTIMER_UPPER); n++) {
        const enum clock clock = clock_of(&s->timers[n]);

        if (!counts(&s->timers[n]))
            continue;
        if ((what & CLOCK_TIMEBASE_CLEARED) && clock >= FIRST_TIMEBASE && f2mc8_was_low(m, clock))
            f2mc8_assume(m, ASSUME_FIRST_PERIOD);
        book(m, u, s, n);
    }
}

/* ---- Registers ---- */

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state at_start;

    (void)cause;
    *(struct state *)f2mc8_state(m, u) = at_start;
}

/* Only the first of a chip can get a signal from the LIN-UART: p. 140 and 168. */
static bool is_channel_0(const f2mc8 *m, const struct use *u)
{
    return u == m->chip->uses || u[-1].block != u->block;
}

static bool refuse(struct work *w, uint32_t reason, uint32_t bits)
{
    w->reason = reason;
    w->detail = bits;
    return false;
}

/*
 * What T00CR0 and TMCR0 can't have is refused whether or not the timer runs, though a write to a
 * running one would change nothing: a single run can end between this and the write. The end of a
 * run only ever allows more.
 */
static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;
    uint32_t bits = 0;

    if (access->kind != F2MC8_WRITE)
        return true;
    switch (reg) {
    case CTIMER_T00CR0:
    case CTIMER_T01CR0:
        if ((value & C) >> C_SHIFT == EXTERNAL)
            bits |= C;
        if ((value & F) >= MODES)
            bits |= value & F;
        return bits == 0 || refuse(w, F2MC8_STOP_UNBUILT_MODE, bits);
    case CTIMER_TMCR0:
        if (!(value & TIS))
            return true;
        return refuse(w, is_channel_0(m, u) ? F2MC8_STOP_UNBUILT_MODE : F2MC8_STOP_RESERVED_SETTING,
                      TIS);
    case CTIMER_T01DR:
    case CTIMER_T00DR:
        /*
         * P. 146: not while it counts. In 16-bit operation only the whole word counts, and
         * nothing comes of its upper half before the lower one is written.
         */
        if (value != 0 || !(s->timers[reg - CTIMER_T00DR].control & STA) ||
            (is_wide(s) && (reg == CTIMER_T01DR || s->written != 0)))
            return true;
        return refuse(w, F2MC8_STOP_RESERVED_SETTING, 0xFF);
    default:
        /* A timer that runs has something to compare with, so the end of a run changes nothing. */
        if (!(value & STA) || (reg == CTIMER_T01CR1 && is_wide(s)))
            return true;
        return compare_value(s, reg - CTIMER_T00CR1) != 0 ||
               refuse(w, F2MC8_STOP_RESERVED_SETTING, STA);
    }
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);
    const struct timer *t;

    switch (reg) {
    case CTIMER_T00CR0:
    case CTIMER_T01CR0:
        return s->timers[reg - CTIMER_T00CR0].select;
    case CTIMER_T00CR1:
    case CTIMER_T01CR1:
        t = &s->timers[reg - CTIMER_T00CR1];
        return t->control | (rmw ? IR | IF : t->flag);
    case CTIMER_TMCR0:
        return (uint8_t)(output_of(&s->timers[CTIMER_UPPER]) * 2 * TO0 +
                         output_of(&s->timers[CTIMER_LOWER]) * TO0) | s->setting;
    default:
        /*
         * No bit instruction gets to these addresses. But one must never make something of a
         * count that is refused by the time of its write.
         */
        if (rmw)
            return s->timers[reg - CTIMER_T00DR].data;
        if (!is_wide(s))
            return (uint8_t)count_of(m, s, reg - CTIMER_T00DR);
        return reg == CTIMER_T01DR ? (uint8_t)(count_of(m, s, CTIMER_LOWER) >> 8) : s->read;
    }
}

static void read(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    if (reg != CTIMER_T00DR && reg != CTIMER_T01DR)
        return;
    if (!(s->timers[reg - CTIMER_T00DR].control & STA))
        f2mc8_assume(m, ASSUME_DATA_REGISTERS);
    if (reg == CTIMER_T01DR && is_wide(s))
        s->read = (uint8_t)count_of(m, s, CTIMER_LOWER);
}

static void write_data(f2mc8 *m, struct state *s, uint32_t n, uint8_t value)
{
    if (value == 0)
        f2mc8_assume(m, ASSUME_DATA_REGISTERS);
    if (n == CTIMER_UPPER) {
        s->written = value;
        s->waiting = is_wide(s);
        if (is_wide(s))
            return;
    } else if (is_wide(s)) {
        if (!s->waiting)
            f2mc8_assume(m, ASSUME_DATA_REGISTERS);
        s->timers[CTIMER_UPPER].data = s->written;
        s->waiting = false;
    }
    s->timers[n].data = value;
}

/* P. 163-166 */
static void write_control(f2mc8 *m, const struct use *u, struct state *s, uint32_t n,
                          uint8_t value)
{
    const bool is_helper = is_wide(s) && n == CTIMER_UPPER;
    const uint32_t leader = is_helper ? CTIMER_LOWER : n;
    struct timer *t = &s->timers[n], *lead = &s->timers[leader];
    const uint8_t was = lead->control;
    const bool claimed = t->control & OE;

    if (is_helper) {
        if ((value & STA) && !(was & STA)) {
            value &= (uint8_t)~STA;    /* only the lower one's bit starts them */
            f2mc8_assume(m, ASSUME_UPPER_TIMER);
        }
        if (value & OE)
            f2mc8_assume(m, ASSUME_UPPER_TIMER);
    } else if (((value ^ was) & SO) && ((value | was) & STA)) {
        f2mc8_assume(m, ASSUME_WRITE_WHILE_RUNNING);
        if (value & was & STA)
            value ^= SO;
    }

    t->flag &= value;                  /* a 1 has no effect */
    t->control = value & (STA | HO | IE | SO | OE);
    if (is_wide(s)) {
        struct timer *other = &s->timers[CTIMER_UPPER - n];

        other->control = (uint8_t)((other->control & ~(STA | HO)) | (value & (STA | HO)));
    }

    if (!(value & STA)) {
        if (was & STA)
            f2mc8_cancel(m, u, leader);
    } else if (!(was & STA)) {
        start(m, u, s, leader);
    } else if ((value ^ was) & HO) {
        if (value & HO)
            suspend(m, u, s, lead, leader);
        else
            go_on(m, u, s, leader);
    }

    if (!(value & OE))
        f2mc8_claim(m, u, n, false);
    else if (!claimed)
        f2mc8_claim_at(m, u, n, level_of(t));
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);
    struct timer *lower = &s->timers[CTIMER_LOWER], *upper = &s->timers[CTIMER_UPPER];
    struct timer *t;
    uint8_t fixed;

    (void)w;
    switch (reg) {
    case CTIMER_T00CR0:
    case CTIMER_T01CR0:
        t = &s->timers[reg - CTIMER_T00CR0];
        if (!(t->control & STA))
            t->select = value;
        else if ((t->select ^ value) & (IFE | C))
            f2mc8_assume(m, ASSUME_WRITE_WHILE_RUNNING);
        break;
    case CTIMER_T00CR1:
    case CTIMER_T01CR1:
        write_control(m, u, s, reg - CTIMER_T00CR1, value);
        break;
    case CTIMER_TMCR0:
        fixed = (uint8_t)(((lower->control | upper->control) & STA ? MOD : 0) |
                          (lower->control & STA ? FE0 : 0) | (upper->control & STA ? FE1 : 0));
        s->setting = (uint8_t)((s->setting & fixed) | (value & (MOD | FE1 | FE0) & ~fixed));
        if (is_wide(s))
            upper->flag = 0;           /* p. 165 */
        break;
    default:
        write_data(m, s, reg - CTIMER_T00DR, value);
        return;
    }
    show(m, u, s, CTIMER_LOWER);
    show(m, u, s, CTIMER_UPPER);
}

const struct block f2mc8_ctimer = {
    .name = "composite timer",
    .built = 1u << CTIMER_T00CR0 | 1u << CTIMER_T01CR0 | 1u << CTIMER_T00CR1 |
             1u << CTIMER_T01CR1 | 1u << CTIMER_T00DR | 1u << CTIMER_T01DR | 1u << CTIMER_TMCR0,
    .state_size = sizeof(struct state),
    .slots = 2,
    .roles = CTIMER_ROLES,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .read = read,
    .write = write,
    .event = event,
    .clock = clock_changed,
};
