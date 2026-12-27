/*
 * The clock controller, MN702-00009 p. 15-59: which clock runs, how long each oscillator is
 * waited for, and sleep. It refuses the subclock, and stop, time-base timer and watch mode.
 */
#include "blocks.h"

/* SYCC, p. 28: SCS has these codes, and SCM the same ones three bits higher. */
enum mode { MODE_SUB = 0, MODE_MAIN = 2, MODE_SUB_CR = 4, MODE_MAIN_CR = 6, MODE_PLL = 7 };
#define SCS       0x1Cu
#define SCS_SHIFT 2
#define SCM_SHIFT 5
#define DIV       0x03u

/* PLLC, p. 29 */
#define MPEN  0x80u
#define MPMC  0x60u
#define MPRDY 0x10u

/* SYCC2, p. 34-35 */
#define MRDY  0x40u
#define SCRDY 0x20u
#define MCRDY 0x10u
#define SOSCE 0x08u
#define MOSCE 0x04u
#define SCRE  0x02u
#define MCRE  0x01u

#define MWT 0x0Fu                  /* WATR, p. 31 */

/* STBC, p. 32-33 */
#define STP  0x80u
#define SLP  0x40u
#define SPL  0x20u
#define SRST 0x10u
#define TMD  0x08u

#define DSTBYX 0x01u               /* STBC2, p. 36 */

/*
 * The oscillators in the order in which they are waited for. p. 26 has an order for each
 * mode, and this one agrees with them all, as far as they are built.
 */
enum oscillator { SUB_CR_CLOCK, MAIN_CR_CLOCK, PLL_CLOCK, MAIN_CLOCK, NOBODY };
#define BIT(oscillator) ((uint8_t)(1u << (oscillator)))

#define SECOND 1000000000000u      /* in picoseconds */

struct state {
    /*
     * The wait that is being counted. `left` is what was left of it at `from`, exactly: a
     * cycle of the oscillator is 2 * SECOND, and twice_hz of that go by in a picosecond.
     */
    uint64_t left, from, twice_hz;
    uint8_t waited;                /* enum oscillator */

    uint8_t enabled, ready;        /* a BIT for each */
    uint8_t watr;
    uint8_t divider;               /* DIV */
    uint8_t wanted, mode;          /* SCS and SCM */
    uint8_t rate;                  /* MPMC */
    uint8_t spl, normal_standby;
};

static const uint8_t dividers[] = {1, 4, 8, 16};
static const uint8_t halves[] = {4, 5, 6, 8};          /* of the main CR clock */

static uint32_t halves_of(const struct state *s)
{
    return halves[s->rate >> 5];
}

static enum oscillator oscillator_of(uint32_t mode)
{
    switch (mode) {
    case MODE_MAIN:
        return MAIN_CLOCK;
    case MODE_SUB_CR:
        return SUB_CR_CLOCK;
    case MODE_PLL:
        return PLL_CLOCK;
    default:
        return MAIN_CR_CLOCK;
    }
}

static enum source source_of(uint32_t oscillator)
{
    static const uint8_t sources[] = {SOURCE_SUB_CR, SOURCE_MAIN_CR, SOURCE_PLL, SOURCE_MAIN};

    return (enum source)sources[oscillator];
}

static bool is_mode(const struct state *s, uint32_t mode)
{
    return s->wanted == mode || s->mode == mode;
}

/* ---- Waits ---- */

/* p. 25 and 31. For the main clock it can be one more: this is the least. */
static uint64_t cycles_to_wait(const struct state *s, uint32_t oscillator)
{
    const uint32_t mwt = s->watr & MWT;

    switch (oscillator) {
    case SUB_CR_CLOCK:
        return 1u << 5;
    case MAIN_CR_CLOCK:
        return 1u << 10;
    case PLL_CLOCK:
        return 1u << 12;
    default:
        return (1u << (mwt < 2 ? 1 : mwt - 1)) - 2;
    }
}

/*
 * The PLL runs on the main CR clock, and is waited for after that: p. 25. The crystal can't
 * begin before it has its pins, p. 606: assumption 46.
 */
static uint8_t waiting(const f2mc8 *m, const struct state *s)
{
    uint8_t oscillators = s->enabled & (uint8_t)~s->ready;

    if (!m->crystal_pins)
        oscillators &= (uint8_t)~BIT(MAIN_CLOCK);
    if (!(s->ready & BIT(MAIN_CR_CLOCK)))
        oscillators &= (uint8_t)~BIT(PLL_CLOCK);
    return oscillators;
}

static void book(f2mc8 *m, const struct use *u, struct state *s)
{
    s->twice_hz = f2mc8_twice_hz(m, source_of(s->waited), halves_of(s));
    if (s->waited == MAIN_CLOCK || s->waited == SUB_CR_CLOCK)
        s->twice_hz *= 2;              /* the source clock is half the oscillator's */
    f2mc8_book(m, u, 0, s->from + s->left / s->twice_hz);
}

static void become_ready(f2mc8 *m, struct state *s, uint32_t oscillator)
{
    s->ready |= BIT(oscillator);
    if (oscillator == SUB_CR_CLOCK)
        f2mc8_run_sub_cr(m, true);
}

/* A wait that has begun is finished, and then the next in order gets the counter. */
static void wait_for_next(f2mc8 *m, const struct use *u, struct state *s)
{
    uint8_t oscillators;

    while ((oscillators = waiting(m, s)) != 0) {
        uint32_t first = 0;

        if (oscillators & (oscillators - 1))
            f2mc8_assume(m, ASSUME_WAITS_IN_TURN);
        if (s->waited != NOBODY && (oscillators & BIT(s->waited)))
            return;
        while (!(oscillators >> first & 1))
            first++;
        if (first == MAIN_CLOCK)
            f2mc8_assume(m, ASSUME_WAITS_IN_TURN);
        s->waited = (uint8_t)first;
        s->left = 2 * (uint64_t)SECOND * cycles_to_wait(s, first);
        s->from = f2mc8_now(m);
        if (s->left != 0) {
            book(m, u, s);
            return;
        }
        s->waited = NOBODY;
        become_ready(m, s, first);
    }
    if (s->waited != NOBODY)
        f2mc8_cancel(m, u, 0);
    s->waited = NOBODY;
}

/* ---- The clock mode ---- */

static void stop_disabled(f2mc8 *m, struct state *s)
{
    if (!(s->enabled & BIT(MAIN_CR_CLOCK)))
        s->ready &= (uint8_t)~BIT(PLL_CLOCK);
    if (!m->crystal_pins)
        s->ready &= (uint8_t)~BIT(MAIN_CLOCK);
    s->ready &= s->enabled;
    if (!(s->ready & BIT(SUB_CR_CLOCK)))
        f2mc8_run_sub_cr(m, false);
}

/* What stays on when the mode becomes this one, p. 29 and 35. */
static uint8_t kept_by(uint32_t mode)
{
    switch (mode) {
    case MODE_MAIN:
        return BIT(SUB_CR_CLOCK) | BIT(MAIN_CLOCK);
    case MODE_MAIN_CR:
        return BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK);
    case MODE_PLL:
        return BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK) | BIT(PLL_CLOCK);
    default:
        return BIT(SUB_CR_CLOCK);
    }
}

/* The old clock runs on until the new one is ready: p. 39. */
static void update(f2mc8 *m, const struct use *u, struct state *s)
{
    stop_disabled(m, s);
    wait_for_next(m, u, s);
    if (s->mode != s->wanted && (s->ready & BIT(oscillator_of(s->wanted)))) {
        s->mode = s->wanted;
        s->enabled &= kept_by(s->mode);
        stop_disabled(m, s);
        wait_for_next(m, u, s);
    }
    f2mc8_need_crystal(m, is_mode(s, MODE_MAIN));
    f2mc8_set_source(m, source_of(oscillator_of(s->mode)), halves_of(s), dividers[s->divider]);
}

/* A program has just asked for the main clock, or taken its pins. Without them it isn't ready. */
static void look_at_crystal_pins(f2mc8 *m, const struct state *s, bool asked)
{
    if (asked && !m->crystal_pins && (s->enabled & BIT(MAIN_CLOCK)))
        f2mc8_assume(m, ASSUME_CRYSTAL_PINS);
}

/* The oscillator's BIT if it is on once a program has asked for that, or for off. */
static uint8_t enabled_by(const struct state *s, uint32_t oscillator, bool on)
{
    const uint8_t bit = BIT(oscillator);
    bool needed = is_mode(s, MODE_SUB_CR);

    if (oscillator == SUB_CR_CLOCK)
        return on || needed ? bit : 0;
    if (on)                            /* p. 29 and 35: no effect in sub-CR clock mode, */
        return s->mode == MODE_SUB_CR ? s->enabled & bit : bit;
    if (oscillator == MAIN_CLOCK)      /* and off has none in the clock's own modes */
        needed = is_mode(s, MODE_MAIN);
    else
        needed = is_mode(s, MODE_PLL) || (oscillator == MAIN_CR_CLOCK && is_mode(s, MODE_MAIN_CR));
    return needed ? s->enabled & bit : 0;
}

static void enable(struct state *s, uint32_t oscillator, bool on)
{
    s->enabled = (uint8_t)((s->enabled & ~BIT(oscillator)) | enabled_by(s, oscillator, on));
}

static void select_mode(f2mc8 *m, struct state *s, uint8_t mode)
{
    if (mode != s->wanted && s->wanted != s->mode)
        f2mc8_assume(m, ASSUME_WAITS_IN_TURN);
    s->wanted = mode;
    s->enabled |= BIT(oscillator_of(mode));
    if (mode == MODE_PLL)
        s->enabled |= BIT(MAIN_CR_CLOCK);
}

/* ---- The block ---- */

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state start = {
        .waited = NOBODY,
        .enabled = BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK),
        .ready = BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK),
        .watr = 0xFF,
        .divider = 3,
        .wanted = MODE_MAIN_CR,
        .mode = MODE_MAIN_CR,
    };
    struct state *s = f2mc8_state(m, u);
    const uint8_t watr = s->watr;

    *s = start;
    if (cause != F2MC8_RESET_POWER_ON)
        s->watr = watr;                /* p. 70 */
    f2mc8_set_deep_standby(m, true);
}

static bool refuse(struct work *w, uint32_t reason, uint8_t bits)
{
    w->reason = reason;
    w->detail = bits;
    return false;
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;

    if (access->kind != F2MC8_WRITE)
        return true;
    switch (reg) {
    case CLOCK_WATR:                   /* p. 31: not during the wait that it sets */
        if (((value ^ s->watr) & MWT) && (waiting(m, s) & BIT(MAIN_CLOCK)))
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, (value ^ s->watr) & MWT);
        break;
    case CLOCK_PLLC:                   /* p. 29: not while the PLL is on */
        if (((value ^ s->rate) & MPMC) &&
            ((s->enabled & BIT(PLL_CLOCK)) || is_mode(s, MODE_PLL)))
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, (value ^ s->rate) & MPMC);
        /* p. 29 forbids writing the rate at all there, also the one that it has */
        if ((s->wanted == MODE_PLL || is_mode(s, MODE_PLL)) &&
            f2mc8_breaks(m, w, F2MC8_STRICT_PLLC_IN_PLL_MODE))
            return false;
        break;
    case CLOCK_SYCC:
        if (f2mc8_flash_is_busy(m) && (value & SCS) >> SCS_SHIFT != s->wanted)
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, SCS);
        switch ((value & SCS) >> SCS_SHIFT) {
        case MODE_SUB:                 /* all three bits are 0 */
            return refuse(w, F2MC8_STOP_UNBUILT_MODE, SCS);
        case MODE_MAIN:
            if (m->crystal_hz == 0)
                return refuse(w, F2MC8_STOP_UNBUILT_MODE, value & SCS);
            break;
        case MODE_SUB_CR:
        case MODE_MAIN_CR:
        case MODE_PLL:
            break;
        default:
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, value & SCS);
        }
        break;
    case CLOCK_SYCC2:
        if (value & (SOSCE | (m->crystal_hz == 0 ? MOSCE : 0)))
            return refuse(w, F2MC8_STOP_UNBUILT_MODE,
                          value & (SOSCE | (m->crystal_hz == 0 ? MOSCE : 0)));
        break;
    case CLOCK_STBC:                   /* p. 33: which bit goes first */
        if (value & SRST)
            break;
        if (value & (STP | TMD))
            return refuse(w, F2MC8_STOP_UNBUILT_MODE, value & (STP | TMD));
        if ((value & SLP) && (s->mode != s->wanted || f2mc8_flash_is_busy(m)))   /* p. 33, 42 and 560 */
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, SLP);
        break;
    }
    return true;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)rmw;
    switch (reg) {
    case CLOCK_WATR:
        return s->watr;
    case CLOCK_PLLC:
        return (uint8_t)((s->enabled & BIT(PLL_CLOCK) ? MPEN : 0) | s->rate |
                         (s->ready & BIT(PLL_CLOCK) ? MPRDY : 0));
    case CLOCK_SYCC:
        return (uint8_t)(s->mode << SCM_SHIFT | s->wanted << SCS_SHIFT | s->divider);
    case CLOCK_SYCC2:
        return (uint8_t)((s->ready & BIT(MAIN_CLOCK) ? MRDY : 0) |
                         (s->ready & BIT(SUB_CR_CLOCK) ? SCRDY : 0) |
                         (s->ready & BIT(MAIN_CR_CLOCK) ? MCRDY : 0) |
                         (s->enabled & BIT(MAIN_CLOCK) ? MOSCE : 0) |
                         (s->enabled & BIT(SUB_CR_CLOCK) ? SCRE : 0) |
                         (s->enabled & BIT(MAIN_CR_CLOCK) ? MCRE : 0));
    case CLOCK_STBC:
        return s->spl;
    default:
        return s->normal_standby;
    }
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    switch (reg) {
    case CLOCK_WATR:
        s->watr = value;
        break;
    case CLOCK_PLLC:
        s->rate = value & MPMC;
        enable(s, PLL_CLOCK, value & MPEN);
        update(m, u, s);
        break;
    case CLOCK_SYCC:
        s->divider = value & DIV;
        select_mode(m, s, (value & SCS) >> SCS_SHIFT);
        look_at_crystal_pins(m, s, s->wanted == MODE_MAIN);
        update(m, u, s);
        break;
    case CLOCK_SYCC2:
        enable(s, MAIN_CLOCK, value & MOSCE);
        look_at_crystal_pins(m, s, value & MOSCE);
        enable(s, SUB_CR_CLOCK, value & SCRE);
        enable(s, MAIN_CR_CLOCK, value & MCRE);
        update(m, u, s);
        break;
    case CLOCK_STBC:
        s->spl = value & SPL;
        if (value & SRST) {
            f2mc8_ask_reset(m, F2MC8_RESET_SOFTWARE);
        } else if (value & SLP) {
            f2mc8_assume(m, ASSUME_SLEEP_ENDS);
            f2mc8_sleep(m);
        }
        break;
    case CLOCK_STBC2:
        s->normal_standby = value & DSTBYX;
        f2mc8_set_deep_standby(m, !(value & DSTBYX));
        break;
    }
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);
    const uint32_t oscillator = s->waited;

    (void)slot;
    (void)due_ps;
    s->waited = NOBODY;
    become_ready(m, s, oscillator);
    update(m, u, s);
}

/* The crystal can have got its pins or lost them, and the oscillator that is waited for can
 * have been trimmed. */
static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    struct state *s = f2mc8_state(m, u);
    const uint64_t now = f2mc8_now(m);

    if (what & CLOCK_CRYSTAL_PINS) {
        look_at_crystal_pins(m, s, true);
        update(m, u, s);
    }
    if (!(what & CLOCK_MAIN_CR) || s->waited == NOBODY)
        return;
    s->left -= (now - s->from) * s->twice_hz;
    s->from = now;
    book(m, u, s);
}

const struct block f2mc8_clock = {
    .name = "clocks and standby",
    .built = 0x3F,
    .state_size = sizeof(struct state),
    .slots = 1,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .write = write,
    .event = event,
    .clock = clock_changed,
};
