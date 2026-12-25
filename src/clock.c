/* The clock service: when the edges of the clocks are that blocks count. */
#include <assert.h>

#include "machine.h"

#define SECOND 1000000000000u      /* in picoseconds */

/*
 * How long each oscillator is waited for: MN702-00009 p. 24 and 25. Figure 4.1-1 on p. 64
 * has a power-on wait for the sub-CR clock first, and then for the main one. After
 * another reset the sub-CR clock is running already, since nothing here can stop it.
 */
void f2mc8_wait_for_clocks(f2mc8 *m, uint32_t cause)
{
    const uint64_t main_cr = ((uint64_t)SECOND << 10) / m->main_cr_hz;
    const uint64_t sub_cr = ((uint64_t)SECOND << 5) / m->sub_cr_hz;

    m->time_ps += (cause == F2MC8_RESET_POWER_ON ? sub_cr : 0) + main_cr;
}

/*
 * After a reset the machine clock is the main CR clock over 16: MN702-00009 p. 28 has
 * the reset value of SYCC.
 */
void f2mc8_start_clocks(f2mc8 *m)
{
    m->whole = 16 * (uint64_t)SECOND / m->main_cr_hz;
    m->part = 16 * (uint64_t)SECOND % m->main_cr_hz;
    m->parts = m->main_cr_hz;
    m->rest = 0;
    m->ticks = 0;
}

/* The end of a cycle of the machine clock, before or after the present one. */
static uint64_t tick_time(const f2mc8 *m, uint64_t tick)
{
    uint64_t n, time;

    if (tick >= m->ticks) {
        n = tick - m->ticks;
        return m->time_ps + n * m->whole + (m->rest + n * m->part) / m->parts;
    }
    n = m->ticks - tick;
    time = m->time_ps - n * m->whole;
    if (n * m->part > m->rest)
        time -= (n * m->part - m->rest + m->parts - 1) / m->parts;
    return time;
}

uint64_t f2mc8_edges(const f2mc8 *m, enum clock clock, uint64_t time_ps)
{
    uint64_t tick = m->ticks;

    assert(time_ps <= m->time_ps);
    /* A few times at most: nobody asks for a time before the present step. */
    while (tick > 0 && tick_time(m, tick) > time_ps)
        tick--;
    return tick >> clock;
}

uint64_t f2mc8_edge_time(const f2mc8 *m, enum clock clock, uint64_t edge)
{
    return tick_time(m, edge << clock);
}
