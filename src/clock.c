/* The clocks, and the clock service: when the edges are that blocks count. */
#include <assert.h>
#include <string.h>

#include "machine.h"

#define SECOND 1000000000000u      /* in picoseconds */

/*
 * How long each oscillator is waited for: MN702-00009 p. 24 and 25. Figure 4.1-1 on p. 64
 * has a power-on wait for the sub-CR clock first, and then for the main one. After
 * another reset the sub-CR clock is waited for only if it wasn't ready, p. 63.
 */
void f2mc8_wait_for_clocks(f2mc8 *m, uint32_t cause)
{
    const uint64_t main_cr = ((uint64_t)SECOND << 10) / m->main_cr_hz;
    const uint64_t sub_cr = ((uint64_t)SECOND << 5) / m->sub_cr_hz;

    if (cause == F2MC8_RESET_POWER_ON || !m->sub_cr_on)
        m->time_ps += sub_cr;
    else
        f2mc8_assume(m, ASSUME_RESET_WAIT);
    m->time_ps += main_cr;
}

/* ---- Rates ---- */

int64_t f2mc8_trimmed(const f2mc8 *m, int32_t coarse, int32_t fine)
{
    return (int64_t)m->main_cr_hz + (int64_t)coarse * m->coarse_step_hz +
           (int64_t)fine * m->fine_step_hz;
}

uint64_t f2mc8_twice_hz(const f2mc8 *m, enum source source, uint32_t halves)
{
    const int64_t trimmed = f2mc8_trimmed(m, m->clocks.coarse, m->clocks.fine);
    /* Only an option that is set after the trim can still make it slower than this. */
    const uint64_t main_cr = trimmed < LOWEST_MAIN_CR ? LOWEST_MAIN_CR : (uint64_t)trimmed;

    switch (source) {
    case SOURCE_PLL:
        return halves * main_cr;
    case SOURCE_MAIN:                  /* these two are halved, MN702-00009 p. 16 */
        return m->crystal_hz;
    case SOURCE_SUB_CR:
        return m->sub_cr_hz;
    default:
        return 2 * main_cr;
    }
}

/* The cycles of the source and the machine clock, from m->clocks. True if they are new. */
static bool work_out_rates(f2mc8 *m)
{
    const struct clocks *c = &m->clocks;
    const uint64_t old_whole = m->whole, old_part = m->part, old_parts = m->parts;
    const uint64_t old_source = m->source_whole;
    const uint64_t twice = f2mc8_twice_hz(m, (enum source)c->source, c->halves);

    m->parts = twice;
    m->source_whole = 2 * (uint64_t)SECOND / twice;
    m->source_part = 2 * (uint64_t)SECOND % twice;
    m->whole = 2 * (uint64_t)SECOND * c->divider / twice;
    m->part = 2 * (uint64_t)SECOND * c->divider % twice;
    return m->whole != old_whole || m->part != old_part || m->parts != old_parts ||
           m->source_whole != old_source;
}

/*
 * After a reset the machine clock is the main CR clock over 16: MN702-00009 p. 28 has
 * the reset value of SYCC. The time-base counter begins only now, as in the drawing on
 * p. 93.
 */
void f2mc8_start_clocks(f2mc8 *m)
{
    memset(&m->clocks, 0, sizeof m->clocks);
    m->clocks.source = SOURCE_MAIN_CR;
    m->clocks.coarse = m->start_coarse;
    m->clocks.fine = m->start_fine;
    m->clocks.divider = 16;
    m->wanted = m->clocks;
    work_out_rates(m);
    m->rest = 0;
    m->ticks = 0;
    m->counted = m->counted_at = 0;
    memset(m->taps, 0, sizeof m->taps);
    m->sub_cr_from = m->time_ps;
    m->sub_cr_on = true;
    m->crystal_pins = m->crystal_needed = false;
    m->deep_standby = false;
}

/* ---- Changes ---- */

static void tell(f2mc8 *m, uint32_t what, bool by_event)
{
    uint32_t n;

    for (n = 0; n < m->chip->use_count; n++) {
        const struct use *use = &m->chip->uses[n];

        if (use->block->clock == NULL)
            continue;
        if (by_event)
            m->reached |= 1u << n;
        use->block->clock(m, use, what);
    }
}

/* Cycles of the source clock since the time-base counter was last cleared. */
static uint64_t source_count(const f2mc8 *m)
{
    if (m->clocks.source == SOURCE_SUB_CR)
        return 0;                      /* it stands still, MN702-00009 p. 37 */
    return m->counted + (m->ticks - m->counted_at) * m->clocks.divider;
}

static void restart_count(f2mc8 *m)
{
    const uint64_t count = source_count(m);
    uint32_t n;

    for (n = 0; n < TAPS; n++)
        m->taps[n] += count >> n;
    m->cleared = count;
    m->counted = 0;
    m->counted_at = m->ticks;
}

/*
 * The new clocks begin with a cycle of their own at the present time, the end of an
 * instruction. What the old one had left of a picosecond is dropped.
 */
static void change(f2mc8 *m, bool by_event)
{
    const struct clocks old = m->clocks;
    uint32_t what = 0;

    if (memcmp(&old, &m->wanted, sizeof old) == 0)
        return;
    /* It is cleared when its clock stops, p. 92, and otherwise goes on from where it is. */
    if (m->wanted.source == SOURCE_SUB_CR && old.source != SOURCE_SUB_CR) {
        restart_count(m);
        what |= CLOCK_TIMEBASE_CLEARED;
    } else {
        m->counted = source_count(m);
        m->counted_at = m->ticks;
        if (m->wanted.source != old.source && old.source != SOURCE_SUB_CR)
            f2mc8_assume(m, ASSUME_TIMEBASE_KEPT);
    }
    m->clocks = m->wanted;
    if (m->clocks.coarse != old.coarse || m->clocks.fine != old.fine)
        what |= CLOCK_MAIN_CR;
    if (work_out_rates(m) || m->clocks.source != old.source) {
        m->rest = 0;
        what |= CLOCK_RATE;
        f2mc8_assume(m, ASSUME_CLOCK_CHANGE);
    }
    if (what != 0)
        tell(m, what, by_event);
}

void f2mc8_change_clocks(f2mc8 *m)
{
    change(m, true);
}

static void want(f2mc8 *m, struct clocks wanted)
{
    if (m->rehearsal)
        return;
    m->wanted = wanted;
    if (m->event_ps == NEVER)
        change(m, false);
}

void f2mc8_set_source(f2mc8 *m, enum source source, uint32_t halves, uint32_t divider)
{
    struct clocks wanted = m->wanted;

    wanted.source = (uint8_t)source;
    wanted.halves = source == SOURCE_PLL ? (uint8_t)halves : 0;
    wanted.divider = (uint8_t)divider;
    want(m, wanted);
}

void f2mc8_trim_main_cr(f2mc8 *m, int32_t coarse, int32_t fine)
{
    struct clocks wanted = m->wanted;

    wanted.coarse = (int8_t)coarse;
    wanted.fine = (int8_t)fine;
    want(m, wanted);
}

void f2mc8_use_options(f2mc8 *m)
{
    work_out_rates(m);
    tell(m, CLOCK_RATE | CLOCK_MAIN_CR | CLOCK_SUB_CR, false);
}

void f2mc8_run_sub_cr(f2mc8 *m, bool on)
{
    if (m->rehearsal || on == m->sub_cr_on)
        return;
    m->sub_cr_on = on;
    m->sub_cr_from = f2mc8_now(m);
    tell(m, CLOCK_SUB_CR, m->event_ps != NEVER);
}

void f2mc8_give_crystal_pins(f2mc8 *m, bool on)
{
    if (m->rehearsal || on == m->crystal_pins)
        return;
    assert(m->event_ps == NEVER && (on || !m->crystal_needed));
    m->crystal_pins = on;
    tell(m, CLOCK_CRYSTAL_PINS, false);
}

void f2mc8_need_crystal(f2mc8 *m, bool on)
{
    if (!m->rehearsal)
        m->crystal_needed = on;
}

void f2mc8_clear_timebase(f2mc8 *m)
{
    if (m->rehearsal)
        return;
    assert(m->event_ps == NEVER);
    restart_count(m);
    tell(m, CLOCK_TIMEBASE_CLEARED, false);
}

/* ---- Sleep ---- */

void f2mc8_set_deep_standby(f2mc8 *m, bool on)
{
    if (!m->rehearsal)
        m->deep_standby = on;
}

void f2mc8_sleep(f2mc8 *m)
{
    if (m->rehearsal)
        return;
    if (m->asleep || f2mc8_wakers(m) != 0)
        return;
    m->wake_ps = NEVER;
    m->asleep = true;
    m->asleep_since = f2mc8_now(m);
    tell(m, CLOCK_SLEEP, m->event_ps != NEVER);
}

void f2mc8_wake(f2mc8 *m)
{
    if (!m->asleep)
        return;
    m->asleep = false;
    if (m->chip != NULL)
        tell(m, CLOCK_AWAKE, false);
}

/*
 * How long flash takes to be readable again, at the most: MN702-00009 p. 46 and 47. A program
 * in RAM doesn't wait for it.
 */
static uint64_t flash_wait(const f2mc8 *m)
{
    const uint64_t source = m->clocks.source == SOURCE_SUB_CR ? 2 : 10;

    if (!m->deep_standby || (m->info[m->pc] & F2MC8_MEM_KIND) == F2MC8_MEM_RAM)
        return 0;
    return 150000000u + source * m->source_whole + 6 * m->whole +
           (source * m->source_part + 6 * m->part) / m->parts;
}

void f2mc8_look_for_wakers(f2mc8 *m)
{
    if (m->wake_ps == NEVER) {
        if (f2mc8_wakers(m) == 0)
            return;
        m->wake_ps = m->time_ps + flash_wait(m);
    }
    if (m->time_ps >= m->wake_ps)
        f2mc8_wake(m);
}

/* ---- Edges ---- */

/*
 * When n more cycles of the machine clock or the source clock are over, or -n fewer were,
 * rounded down to a picosecond.
 */
static uint64_t cycles_away(const f2mc8 *m, uint64_t whole, uint64_t part, int64_t n)
{
    uint64_t back, time;

    if (n >= 0)
        return m->time_ps + (uint64_t)n * whole + (m->rest + (uint64_t)n * part) / m->parts;
    back = (uint64_t)-n;
    time = m->time_ps - back * whole;
    if (back * part > m->rest)
        time -= (back * part - m->rest + m->parts - 1) / m->parts;
    return time;
}

static uint64_t tick_time(const f2mc8 *m, uint64_t tick)
{
    return cycles_away(m, m->whole, m->part, (int64_t)(tick - m->ticks));
}

/* The time-base counter at a time in the present step. */
static uint64_t count_at(const f2mc8 *m, uint64_t time_ps)
{
    const uint64_t now = source_count(m);
    uint64_t back = 0;

    while (back < now &&
           cycles_away(m, m->source_whole, m->source_part, -(int64_t)back) > time_ps)
        back++;
    return now - back;
}

/* Edge n of the sub-CR clock is n seconds over its frequency after it began, rounded down. */
static uint64_t sub_cr_time(const f2mc8 *m, uint64_t edge)
{
    return m->sub_cr_from + edge * (SECOND / m->sub_cr_hz) +
           edge * (SECOND % m->sub_cr_hz) / m->sub_cr_hz;
}

/* The last edge that is, rounded down, not after the time. */
static uint64_t sub_cr_edges(const f2mc8 *m, uint64_t time_ps)
{
    uint64_t since;

    if (!m->sub_cr_on || time_ps < m->sub_cr_from)
        return 0;
    since = time_ps - m->sub_cr_from + 1;
    return since / SECOND * m->sub_cr_hz +
           (since % SECOND * m->sub_cr_hz + SECOND - 1) / SECOND - 1;
}

uint64_t f2mc8_edges(const f2mc8 *m, enum clock clock, uint64_t time_ps)
{
    uint64_t tick = m->ticks;

    assert(time_ps <= m->time_ps);
    if (clock >= FIRST_SUB_CR)
        return sub_cr_edges(m, time_ps) >> (clock - FIRST_SUB_CR);
    if (clock >= FIRST_TIMEBASE) {
        const uint32_t tap = clock - FIRST_TIMEBASE;

        return m->taps[tap] + (count_at(m, time_ps) >> tap);
    }
    /* A few times at most: nobody asks for a time before the present step. */
    while (tick > 0 && tick_time(m, tick) > time_ps)
        tick--;
    return tick >> clock;
}

uint64_t f2mc8_edge_time(const f2mc8 *m, enum clock clock, uint64_t edge)
{
    if (clock >= FIRST_SUB_CR)
        return m->sub_cr_on ? sub_cr_time(m, edge << (clock - FIRST_SUB_CR)) : NEVER;
    if (clock >= FIRST_TIMEBASE) {
        const uint32_t tap = clock - FIRST_TIMEBASE;

        if (m->clocks.source == SOURCE_SUB_CR)
            return NEVER;
        return cycles_away(m, m->source_whole, m->source_part,
                           (int64_t)(((edge - m->taps[tap]) << tap) - source_count(m)));
    }
    return tick_time(m, edge << clock);
}

/* The counter counts down from all ones, so a bit is 1 at first, and 0 for the second half. */
bool f2mc8_was_low(const f2mc8 *m, enum clock clock)
{
    return m->cleared >> (clock - FIRST_TIMEBASE - 1) & 1;
}

uint64_t f2mc8_next_edge(const f2mc8 *m, enum clock clock)
{
    const uint64_t now = f2mc8_now(m);

    /* Time 0 is before the first reset, when nothing has an edge. */
    if (m->event_ps != NEVER || m->instant || now == 0)
        return f2mc8_edges(m, clock, now) + 1;
    return f2mc8_edges(m, clock, now - 1) + 1;
}

/* ---- For blocks, besides time ---- */

void f2mc8_assume(f2mc8 *m, enum assumption point)
{
    if (!m->rehearsal)
        m->assuming |= (uint64_t)1 << point;
}

uint8_t f2mc8_undefined(f2mc8 *m)
{
    return (uint8_t)(f2mc8_next_random(&m->random) >> 56);
}

bool f2mc8_stored(const f2mc8 *m, uint16_t addr, uint8_t *byte)
{
    *byte = m->mem[addr];
    if (f2mc8_is_changing(m, addr))
        *byte = f2mc8_peek_flash(m, addr);
    return (m->info[addr] & F2MC8_MEM_WRITTEN) != 0 || f2mc8_is_erased(m, addr);
}

/*
 * MN702-00009 p. 585-590. An image is made for its chip, so what it has there is that chip's own
 * trim. What a program puts there later is taken as so many steps from that.
 */
bool f2mc8_load_trim(f2mc8 *m)
{
    uint8_t coarse, fine;
    bool there;

    m->start_coarse = m->start_fine = 0;
    if (m->flash_use == NO_USE)
        return true;
    (void)f2mc8_stored(m, CRTH_ADDRESS, &coarse);
    (void)f2mc8_stored(m, CRTL_ADDRESS, &fine);
    there = !f2mc8_is_erased(m, CRTH_ADDRESS) && !f2mc8_is_erased(m, CRTL_ADDRESS);
    m->start_coarse = (int8_t)f2mc8_trim_steps(m, 0, coarse);
    m->start_fine = (int8_t)f2mc8_trim_steps(m, 1, fine);
    if (m->start_coarse != 0 || m->start_fine != 0)
        f2mc8_assume(m, ASSUME_OTHER_TRIM);
    return there && f2mc8_trimmed(m, m->start_coarse, m->start_fine) >= LOWEST_MAIN_CR;
}
