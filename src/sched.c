/* Events: who booked what for when, and handing it out in order. Requests, too. */
#include <assert.h>
#include <string.h>

#include "machine.h"

static uint32_t number_of(const f2mc8 *m, const struct use *u)
{
    return (uint32_t)(u - m->chip->uses);
}

/* ---- Slots ---- */

static void find_next(f2mc8 *m)
{
    uint32_t n;

    m->next_due = NEVER;
    for (n = 0; n < m->chip->use_count * SLOTS; n++) {
        if (m->due[n] < m->next_due) {
            m->next_due = m->due[n];
            m->next_slot = n;
        }
    }
}

/*
 * A write acts before the events that fell into its instruction are handed out. If it
 * takes one of these back, nothing else would show that the order was a choice.
 */
static void take_back(f2mc8 *m, uint32_t n)
{
    if (m->due[n] <= m->time_ps && m->event_ps == NEVER)
        m->overtaken = true;
    m->due[n] = NEVER;
}

void f2mc8_book(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    const uint32_t n = SLOTS * number_of(m, u) + slot;

    assert(slot < u->block->slots);
    assert(due_ps > f2mc8_now(m) || (m->event_ps == NEVER && due_ps == m->time_ps));
    if (m->rehearsal)
        return;
    take_back(m, n);
    m->due[n] = due_ps;
    if (due_ps <= m->next_due || n == m->next_slot)
        find_next(m);
}

void f2mc8_cancel(f2mc8 *m, const struct use *u, uint32_t slot)
{
    if (m->rehearsal)
        return;
    take_back(m, SLOTS * number_of(m, u) + slot);
    find_next(m);
}

/* ---- Requests ---- */

void f2mc8_request(f2mc8 *m, const struct use *u, uint32_t line, bool up)
{
    uint8_t *raised = &m->raised[number_of(m, u)];
    const uint8_t bit = (uint8_t)(1u << line);
    const uint32_t request = u->requests[line];

    assert(request < REQUESTS);
    if (m->rehearsal || up == ((*raised & bit) != 0))
        return;
    *raised ^= bit;
    m->holding[request] = (uint8_t)(m->holding[request] + (up ? 1 : -1));
    if (m->holding[request] != 0)
        m->requests |= 1u << request;
    else
        m->requests &= ~(1u << request);
}

void f2mc8_set_level(f2mc8 *m, uint32_t request, uint8_t level)
{
    const uint32_t bit = 1u << request;

    if (m->rehearsal)
        return;
    if (!m->levels_moved) {
        memcpy(m->at_level_before, m->at_level, sizeof m->at_level);
        m->levels_moved = true;
    }
    m->at_level[m->levels[request]] &= ~bit;
    m->at_level[level] |= bit;
    m->levels[request] = level;
}

void f2mc8_drop_events(f2mc8 *m)
{
    memset(m->due, 0xFF, sizeof m->due);
    m->next_due = NEVER;
    m->overtaken = false;
    memset(m->raised, 0, sizeof m->raised);
    memset(m->holding, 0, sizeof m->holding);
    m->requests = 0;
}

void f2mc8_ask_reset(f2mc8 *m, uint32_t cause)
{
    if (!m->rehearsal)
        m->reset_asked = (uint8_t)cause;
}

void f2mc8_sleep(f2mc8 *m)
{
    if (!m->rehearsal)
        m->asleep = true;
}

/* ---- Handing out ---- */

/* Stable, and short: what one step and the events inside it left in the log. */
static void sort_log(f2mc8 *m, uint32_t from)
{
    uint32_t i, k;

    for (i = from + 1; i < m->log_count; i++) {
        const f2mc8_log_entry entry = m->log[(m->log_first + i) % LOG_SIZE];

        for (k = i; k > from; k--) {
            const f2mc8_log_entry *before = &m->log[(m->log_first + k - 1) % LOG_SIZE];

            if (before->time_ps <= entry.time_ps)
                break;
            m->log[(m->log_first + k) % LOG_SIZE] = *before;
        }
        m->log[(m->log_first + k) % LOG_SIZE] = entry;
    }
}

/*
 * A block that booked an event may have been read or written by an instruction that
 * the event falls into: then what the instruction saw is an assumption.
 */
void f2mc8_deliver(f2mc8 *m, struct work *w)
{
    const uint32_t own = m->log_count;

    m->step_pc = m->pc;
    while (m->next_due <= m->time_ps && m->reset_asked == NO_RESET &&
           m->log_count <= LOG_SIZE - LOG_EVENT) {
        const uint32_t n = m->next_slot;
        const struct use *u = &m->chip->uses[n / SLOTS];

        if (w->touched >> (n / SLOTS) & 1)
            w->info.assumed[0] |= (uint64_t)1 << ASSUME_EVENT_INSIDE;
        m->event_ps = m->due[n];
        m->due[n] = NEVER;
        find_next(m);
        u->block->event(m, u, n % SLOTS, m->event_ps);
    }
    m->event_ps = NEVER;
    if (m->log_count > own && own > w->log_start)
        sort_log(m, w->log_start);
}

void f2mc8_doze(f2mc8 *m, struct work *w, uint64_t until_ps, uint64_t most_cycles)
{
    const uint64_t cycle = m->whole * m->parts + m->part;
    const uint64_t longest = ((uint64_t)1 << 63) / m->parts;   /* keeps the product in range */
    uint64_t target = m->next_due < until_ps ? m->next_due : until_ps;
    uint64_t left = target > m->time_ps ? target - m->time_ps : 0;
    uint64_t cycles = 0;

    if (left > longest)
        left = longest;
    if (left > 0)
        cycles = (left * m->parts - m->rest + cycle - 1) / cycle;
    if (cycles > most_cycles)
        cycles = most_cycles;
    f2mc8_pass(m, cycles);
    m->slept += cycles;
    w->log_start = m->log_count;
    if (m->next_due <= m->time_ps)
        f2mc8_deliver(m, w);
}
