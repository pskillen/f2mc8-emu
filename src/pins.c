/*
 * The pins: a chip's side and a board's side, and the level that comes of both.
 *
 * MN702-00009 p. 84 and 85 have the chip's side. What happens on the wire isn't in any
 * page but as advice: neither connect outputs with each other nor leave an input open,
 * 002-04627 p. 15. So a level that both sides fight over, or that nobody decides, is
 * trouble and not a guess.
 */
#include <assert.h>
#include <string.h>

#include "machine.h"

#define BIT(pin) (1u << (pin) % 8)
#define MARK(pin) ((uint64_t)1 << (pin))

/* ---- Levels ---- */

static bool is_set(const uint8_t *side, uint32_t pin)
{
    return side[pin / 8] >> pin % 8 & 1;
}

static void put(uint8_t *side, uint32_t pin, bool on)
{
    side[pin / 8] = (uint8_t)((side[pin / 8] & ~BIT(pin)) | (on ? BIT(pin) : 0));
}

/*
 * From both sides of every pin on the wire. MN702-00009 p. 85 cuts the pull-up off while
 * the pin is driven low, which no level can show: driving beats a resistor anyway.
 */
static uint32_t level_of(const f2mc8 *m, uint32_t pin)
{
    const struct pins *p = &m->pins;
    uint32_t low = 0, high = 0, down = 0, up = 0;
    uint32_t at = pin;

    do {
        const uint32_t port = at / 8, bit = BIT(at);

        low |= (p->low[port] | p->board_low[port]) & bit;
        high |= (p->high[port] | p->board_high[port]) & bit;
        down |= p->board_down[port] & bit;
        up |= (p->pull_up[port] | p->board_up[port]) & bit;
        at = p->wired[at];
    } while (at != pin);
    if (low || high)
        return low && high ? F2MC8_CONFLICT : high ? F2MC8_HIGH : F2MC8_LOW;
    return !up == !down ? F2MC8_FLOATING : up ? F2MC8_HIGH : F2MC8_LOW;
}

/*
 * The same for all pins of a port at once: the high ones, and those that nothing decides,
 * conflicts included.
 */
static uint8_t high_pins(const f2mc8 *m, uint32_t port, uint8_t *undecided)
{
    const struct pins *p = &m->pins;
    const uint32_t low = p->low[port] | p->board_low[port];
    const uint32_t high = p->high[port] | p->board_high[port];
    const uint32_t up = p->pull_up[port] | p->board_up[port], down = p->board_down[port];
    uint32_t is_high = (high & ~low) | (up & ~down & ~low);
    uint32_t is_neither = (high & low) | (~(high | low) & ~(up ^ down));
    uint32_t wired = p->on_wires[port], pin;

    for (pin = 8 * port; wired != 0; pin++, wired >>= 1) {
        if (wired & 1) {
            const uint32_t level = level_of(m, pin);

            is_high = (is_high & ~BIT(pin)) | (level == F2MC8_HIGH ? BIT(pin) : 0);
            is_neither = (is_neither & ~BIT(pin)) |
                         (level == F2MC8_HIGH || level == F2MC8_LOW ? 0 : BIT(pin));
        }
    }
    *undecided = (uint8_t)is_neither;
    return (uint8_t)is_high;
}

static uint32_t output_of(const f2mc8 *m, uint32_t pin)
{
    return is_set(m->pins.low, pin)    ? F2MC8_LOW
           : is_set(m->pins.high, pin) ? F2MC8_HIGH
                                       : F2MC8_RELEASED;
}

/* ---- Trouble ---- */

#define LASTED 0u                      /* in clashed_since: nobody can undo it any more */

static void review(struct pins *p)
{
    p->trouble = (p->clashed | p->fought_over | p->doubled | p->floated) != 0;
}

/* It has begun or is over. It counts if it lasts, not if it begins and ends at one moment. */
static void follow_conflict(f2mc8 *m, uint32_t pin, uint32_t level)
{
    struct pins *p = &m->pins;

    if (level == F2MC8_CONFLICT) {
        if (!(p->clashed & MARK(pin)))
            p->clashed_since[pin] = f2mc8_now(m);
        p->clashed |= MARK(pin);
    } else if (p->clashed_since[pin] == f2mc8_now(m)) {
        p->clashed &= ~MARK(pin);
    } else {
        p->clashed_since[pin] = LASTED; /* also if it comes back at once */
    }
    review(p);
}

/* Those that are over are forgotten, and the others begin anew. */
static void renew_conflicts(f2mc8 *m)
{
    struct pins *p = &m->pins;
    uint32_t pin;

    for (pin = 0; pin < PINS; pin++) {
        if (!(p->clashed & MARK(pin)))
            continue;
        if (p->level[pin] == F2MC8_CONFLICT)
            p->clashed_since[pin] = m->time_ps;
        else
            p->clashed &= ~MARK(pin);
    }
    review(p);
}

void f2mc8_forget_pin_trouble(f2mc8 *m)
{
    m->pins.floated = m->pins.fought_over = 0;
    renew_conflicts(m);
}

void f2mc8_let_answer(f2mc8 *m, uint64_t begun)
{
    struct pins *p = &m->pins;
    uint64_t left;

    for (left = p->clashed; left != 0; left &= left - 1) {
        const uint32_t pin = (uint32_t)__builtin_ctzll(left);

        if (p->level[pin] != F2MC8_CONFLICT || p->clashed_since[pin] == m->time_ps)
            continue;
        p->clashed_since[pin] = p->clashed_since[pin] > begun ? m->time_ps : LASTED;
    }
}

static uint32_t lowest(uint64_t pins)
{
    uint32_t pin = 0;

    while (!(pins >> pin & 1))
        pin++;
    return pin;
}

uint32_t f2mc8_pin_in_trouble(const f2mc8 *m)
{
    const struct pins *p = &m->pins;

    return p->clashed | p->fought_over ? lowest(p->clashed | p->fought_over)
           : p->doubled                ? lowest(p->doubled)
                                       : lowest(p->floated);
}

/* The other pins of a wire have the same trouble. */
static uint64_t wire_of(const struct pins *p, uint32_t pin)
{
    uint64_t wire = MARK(pin);
    uint32_t at;

    for (at = p->wired[pin]; at != pin; at = p->wired[at])
        wire |= MARK(at);
    return wire;
}

uint32_t f2mc8_tell_pin_trouble(f2mc8 *m, struct work *w)
{
    struct pins *p = &m->pins;

    w->detail = f2mc8_pin_in_trouble(m);
    if ((p->clashed | p->fought_over) != 0) {
        w->reason = F2MC8_STOP_PIN_CONFLICT;
        p->fought_over &= ~wire_of(p, w->detail);
        renew_conflicts(m);
    } else if (p->doubled != 0) {
        w->reason = F2MC8_STOP_RESERVED_SETTING;
    } else {
        w->reason = F2MC8_STOP_PIN_FLOATING;
        p->floated &= ~wire_of(p, w->detail);
        review(p);
    }
    return w->reason;
}

uint32_t f2mc8_tell_moved(f2mc8 *m, struct work *w)
{
    w->reason = F2MC8_STOP_PIN;
    w->detail = m->pins.moved_first;
    w->value = 0;
    m->pins.moved_first = NO_PIN;
    return w->reason;
}

/* ---- Changes ---- */

/*
 * What a block is told: it can't tell a conflict from a floating pin, and hears nothing but
 * a low one while the input is switched off.
 */
static uint32_t heard(uint32_t level, bool closed)
{
    return closed ? F2MC8_LOW : level == F2MC8_CONFLICT ? F2MC8_FLOATING : level;
}

static void tell_blocks(f2mc8 *m, uint32_t pin, uint32_t level)
{
    uint32_t uses = m->pins.listeners[pin];
    uint32_t n;

    m->pins.telling = true;
    for (n = 0; uses != 0; n++, uses >>= 1) {
        const struct use *use = &m->chip->uses[n];
        uint32_t role = 0;

        if (!(uses & 1))
            continue;
        while (use->pins[role] != pin)
            role++;
        if (m->event_ps != NEVER)
            m->reached |= 1u << n;
        use->block->pin(m, use, role, level, f2mc8_now(m));
    }
    m->pins.telling = false;
}

/* A peripheral waits for edges of a pin that is high, and can't see that: assumption 26. */
static void note_closed(f2mc8 *m, uint32_t pin)
{
    if (is_set(m->pins.closed, pin) && m->pins.listeners[pin] != 0 &&
        m->pins.level[pin] == F2MC8_HIGH)
        m->assumed[ASSUME_CLOSED_INPUT]++;
}

/* Something about this pin has changed, and with it perhaps the level of its wire. */
static void look(f2mc8 *m, uint32_t pin)
{
    struct pins *p = &m->pins;
    const uint32_t level = level_of(m, pin);
    uint32_t at = pin;

    do {
        const uint32_t before = p->level[at];

        if (level != before) {
            p->level[at] = (uint8_t)level;
            if (m->event_ps != NEVER)
                p->moved |= MARK(at);
            if (level == F2MC8_CONFLICT || before == F2MC8_CONFLICT)
                follow_conflict(m, at, level);
            if (p->listeners[at] != 0) {
                const bool closed = is_set(p->closed, at);

                if (heard(level, closed) != heard(before, closed))
                    tell_blocks(m, at, heard(level, closed));
                note_closed(m, at);
            }
        }
        at = p->wired[at];
    } while (at != pin);
}

/* From now on each change of the level is looked at. */
static void attend(f2mc8 *m, uint32_t pin)
{
    if (!is_set(m->pins.attended, pin))
        m->pins.level[pin] = (uint8_t)level_of(m, pin);
    put(m->pins.attended, pin, true);
}

/*
 * The chip's side of these pins of a port has changed, and somebody wants to know. It is
 * kept out of settle_port, which every write to a port goes through, for the speed of that.
 */
__attribute__((noinline)) static void follow(f2mc8 *m, uint32_t n, uint32_t moved)
{
    struct pins *p = &m->pins;
    uint32_t pin;

    assert(!p->telling);
    for (; moved != 0; moved &= moved - 1) {
        pin = 8 * n + (uint32_t)__builtin_ctz(moved);
        if (is_set(p->recorded, pin) || is_set(p->watched, pin))
            f2mc8_log(m, F2MC8_LOG_PIN, pin, 0, output_of(m, pin));
        if (is_set(p->watched, pin) && p->moved_first == NO_PIN)
            p->moved_first = (uint8_t)pin;
        if (is_set(p->attended, pin))
            look(m, pin);
    }
}

/* What comes of the port and the claims, now that one of them has changed. */
static void settle_port(f2mc8 *m, uint32_t n)
{
    struct pins *p = &m->pins;
    const uint8_t claimed = p->claimed[n];
    const uint8_t low = (uint8_t)((p->port_low[n] & ~claimed) | (p->claim_low[n] & claimed));
    const uint8_t high = (uint8_t)(((p->port_high[n] & ~claimed) | (p->claim_high[n] & claimed)) &
                                   ~m->chip->ports[n].open_drain);
    const uint32_t moved = (uint32_t)((p->low[n] ^ low) | (p->high[n] ^ high));
    const uint32_t followed = moved & (p->recorded[n] | p->watched[n] | p->attended[n]);

    p->low[n] = low;
    p->high[n] = high;
    if (m->event_ps != NEVER)
        p->moved |= (uint64_t)moved << 8 * n;
    if (followed != 0)
        follow(m, n, followed);
}

/* ---- What blocks may use ---- */

void f2mc8_drive(f2mc8 *m, uint32_t port, uint8_t low, uint8_t high)
{
    if (m->rehearsal)
        return;
    m->pins.port_low[port] = low;
    m->pins.port_high[port] = high;
    settle_port(m, port);
}

void f2mc8_pull_up(f2mc8 *m, uint32_t port, uint8_t pins)
{
    struct pins *p = &m->pins;
    uint32_t moved, pin;

    if (m->rehearsal)
        return;
    assert(!p->telling && m->event_ps == NEVER);
    pins &= m->chip->ports[port].pull_up;
    moved = (uint32_t)((p->pull_up[port] ^ pins) & p->attended[port]);
    p->pull_up[port] = pins;
    for (pin = 8 * port; moved != 0; pin++, moved >>= 1)
        if (moved & 1)
            look(m, pin);
}

void f2mc8_close_inputs(f2mc8 *m, uint32_t port, uint8_t pins)
{
    struct pins *p = &m->pins;
    uint32_t moved = p->closed[port] ^ pins, pin;

    if (m->rehearsal)
        return;
    assert(!p->telling && m->event_ps == NEVER);
    p->closed[port] = pins;
    for (pin = 8 * port; moved != 0; pin++, moved >>= 1) {
        const bool closed = is_set(p->closed, pin);
        const uint32_t level = p->level[pin];

        /* Without a listener the level may be an old one. */
        if (!(moved & 1) || p->listeners[pin] == 0)
            continue;
        note_closed(m, pin);
        if (heard(level, closed) != heard(level, !closed))
            tell_blocks(m, pin, heard(level, closed));
    }
}

static void claim(f2mc8 *m, const struct use *u, uint32_t role, bool on, uint32_t level)
{
    struct pins *p = &m->pins;
    const uint32_t pin = u->pins[role];
    const uint32_t bit = 1u << (u - m->chip->uses);
    const uint32_t others = p->claimants[pin] & ~bit;

    if (m->rehearsal || on == ((p->claimants[pin] & bit) != 0))
        return;
    assert(role < u->block->roles && !p->telling && m->event_ps == NEVER);
    p->claimants[pin] = (uint16_t)(on ? others | bit : others);
    p->lows[pin] = (uint16_t)((p->lows[pin] & others) | (level == F2MC8_LOW ? bit : 0));
    p->highs[pin] = (uint16_t)((p->highs[pin] & others) | (level == F2MC8_HIGH ? bit : 0));
    put(p->claimed, pin, p->claimants[pin] != 0);
    if (p->claimants[pin] & (p->claimants[pin] - 1u)) {
        p->doubled |= MARK(pin);
    } else {
        /* A single one, or the one that is left, has the pin to itself. */
        p->doubled &= ~MARK(pin);
        put(p->claim_low, pin, p->lows[pin] != 0);
        put(p->claim_high, pin, p->highs[pin] != 0);
    }
    review(p);
    settle_port(m, pin / 8);
}

void f2mc8_claim(f2mc8 *m, const struct use *u, uint32_t role, bool on)
{
    claim(m, u, role, on, F2MC8_RELEASED);
}

void f2mc8_claim_at(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level)
{
    claim(m, u, role, true, level);
}

void f2mc8_drive_pin(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level)
{
    struct pins *p = &m->pins;
    const uint32_t pin = u->pins[role];
    const uint32_t bit = 1u << (u - m->chip->uses);

    if (m->rehearsal)
        return;
    assert(role < u->block->roles && !p->telling);
    assert(p->claimants[pin] & bit);
    p->lows[pin] = (uint16_t)((p->lows[pin] & ~bit) | (level == F2MC8_LOW ? bit : 0));
    p->highs[pin] = (uint16_t)((p->highs[pin] & ~bit) | (level == F2MC8_HIGH ? bit : 0));
    put(p->claim_low, pin, level == F2MC8_LOW);
    put(p->claim_high, pin, level == F2MC8_HIGH);
    settle_port(m, pin / 8);
}

uint8_t f2mc8_claimed(const f2mc8 *m, uint32_t port)
{
    return m->pins.claimed[port];
}

uint8_t f2mc8_followed(const f2mc8 *m, uint32_t port)
{
    const struct pins *p = &m->pins;
    const struct board_change *change = &p->queue[p->queue_first];
    const struct board_change *end = change + p->queue_count;
    uint8_t pins = p->recorded[port] | p->watched[port] | p->attended[port];

    for (; change < end && change->due_ps < f2mc8_now(m); change++)
        if (change->pin / 8 == port)
            pins |= (uint8_t)BIT(change->pin);
    return pins;
}

uint32_t f2mc8_listen(f2mc8 *m, const struct use *u, uint32_t role, bool on)
{
    const uint32_t pin = u->pins[role];
    const uint32_t bit = 1u << (u - m->chip->uses);
    const uint32_t others = m->pins.listeners[pin] & ~bit;

    if (m->rehearsal)
        return heard(level_of(m, pin), is_set(m->pins.closed, pin));
    assert(role < u->block->roles && u->block->pin != NULL);
    attend(m, pin);
    m->pins.listeners[pin] = (uint16_t)(on ? others | bit : others);
    if (on)
        note_closed(m, pin);
    return heard(m->pins.level[pin], is_set(m->pins.closed, pin));
}

/* The same for the same pin at the same time, however often somebody looks. */
static bool any_bit(const f2mc8 *m, uint32_t pin)
{
    uint64_t x = m->random ^ f2mc8_now(m) ^ (uint64_t)pin << 56;

    return f2mc8_next_random(&x) >> 63;
}

uint8_t f2mc8_peek_pins(const f2mc8 *m, uint32_t port, uint8_t pins)
{
    uint8_t undecided;
    uint8_t value = high_pins(m, port, &undecided);
    uint32_t pin;

    pins &= (uint8_t)~m->pins.closed[port];
    undecided &= pins;
    for (pin = 8 * port; undecided != 0; pin++, undecided >>= 1)
        if ((undecided & 1) && any_bit(m, pin))
            value |= (uint8_t)BIT(pin);
    return value & pins;
}

bool f2mc8_pins_are(const f2mc8 *m, uint32_t port, uint8_t pins, uint8_t bits)
{
    const uint8_t open = (uint8_t)~m->pins.closed[port];
    uint8_t undecided;
    const uint8_t high = high_pins(m, port, &undecided);

    return ((((high & open) ^ bits) | (undecided & open)) & pins) == 0;
}

bool f2mc8_admit_pins(const f2mc8 *m, struct work *w, uint32_t port, uint8_t pins)
{
    const uint8_t closed = m->pins.closed[port];
    uint8_t undecided;
    const uint8_t high = high_pins(m, port, &undecided);

    if (high & closed & pins)
        f2mc8_rests_on(w, ASSUME_CLOSED_INPUT);
    pins &= (uint8_t)~closed;
    w->sampled |= (uint64_t)pins << 8 * port;
    if ((undecided & pins) == 0 || !f2mc8_stops(m, w, F2MC8_STOP_PIN_FLOATING))
        return true;
    w->value = undecided & pins;
    w->detail = 8 * port + lowest(w->value);
    return false;
}

bool f2mc8_peek_pin(const f2mc8 *m, uint32_t pin)
{
    return f2mc8_peek_pins(m, pin / 8, (uint8_t)BIT(pin)) != 0;
}

bool f2mc8_admit_pin(const f2mc8 *m, struct work *w, uint32_t pin)
{
    return f2mc8_admit_pins(m, w, pin / 8, (uint8_t)BIT(pin));
}

bool f2mc8_sample(f2mc8 *m, const struct use *u, uint32_t role)
{
    const uint32_t pin = u->pins[role];

    assert(role < u->block->roles);
    if (m->rehearsal)
        return f2mc8_peek_pin(m, pin);
    if (is_set(m->pins.closed, pin)) {
        m->assumed[ASSUME_CLOSED_INPUT] += level_of(m, pin) == F2MC8_HIGH;
    } else if (level_of(m, pin) == F2MC8_FLOATING) {
        if (m->policy[F2MC8_STOP_PIN_FLOATING] == F2MC8_POLICY_NOTE)
            m->notes[F2MC8_STOP_PIN_FLOATING]++;
        else
            m->pins.floated |= MARK(pin);
        review(&m->pins);
    } else if (level_of(m, pin) == F2MC8_CONFLICT) {
        m->pins.fought_over |= MARK(pin);      /* whoever ends it now comes too late for this */
        review(&m->pins);
    }
    return f2mc8_peek_pin(m, pin);
}

/* ---- For the core ---- */

void f2mc8_build_pins(f2mc8 *m)
{
    struct pins *p = &m->pins;
    uint32_t pin;

    for (pin = 0; pin < PINS; pin++) {
        const struct port *port = &m->chip->ports[pin / 8];

        p->wired[pin] = (uint8_t)pin;
        if (port->pins & BIT(pin)) {
            p->names[pin][0] = 'P';
            p->names[pin][1] = port->letter;
            p->names[pin][2] = (char)('0' + pin % 8);
        }
    }
}

void f2mc8_release_pins(f2mc8 *m, const uint8_t *low)
{
    struct pins *p = &m->pins;
    uint32_t n;

    memset(p->listeners, 0, sizeof p->listeners);
    memset(p->claimants, 0, sizeof p->claimants);
    memset(p->claimed, 0, sizeof p->claimed);
    memset(p->lows, 0, sizeof p->lows);
    memset(p->highs, 0, sizeof p->highs);
    p->doubled = 0;
    review(p);
    for (n = 0; n < PORTS; n++) {
        f2mc8_drive(m, n, low[n], 0);
        f2mc8_pull_up(m, n, 0);
    }
}

/* ---- The board's side ---- */

uint64_t f2mc8_board_due(const f2mc8 *m)
{
    return m->pins.queue_count == 0 ? NEVER : m->pins.queue[m->pins.queue_first].due_ps;
}

static void make(f2mc8 *m, const struct board_change *change)
{
    struct pins *p = &m->pins;

    attend(m, change->pin);
    put(change->is_pull ? p->board_down : p->board_low, change->pin, change->level == F2MC8_LOW);
    put(change->is_pull ? p->board_up : p->board_high, change->pin, change->level == F2MC8_HIGH);
    look(m, change->pin);
}

void f2mc8_change_board(f2mc8 *m)
{
    const struct board_change change = m->pins.queue[m->pins.queue_first];

    m->pins.queue_first++;
    m->pins.queue_count--;
    f2mc8_find_next(m);
    make(m, &change);
}

/* Behind all that are due by then. */
static void wait_for(f2mc8 *m, const struct board_change *change)
{
    struct pins *p = &m->pins;
    struct board_change *place;

    if (p->queue_first + p->queue_count == QUEUE) {
        memmove(p->queue, p->queue + p->queue_first, p->queue_count * sizeof p->queue[0]);
        p->queue_first = 0;
    }
    place = &p->queue[p->queue_first + p->queue_count++];
    for (; place > &p->queue[p->queue_first] && place[-1].due_ps > change->due_ps; place--)
        *place = place[-1];
    *place = *change;
    f2mc8_find_next(m);
}

/* ---- The interface ---- */

/* F2MC8_OK if the machine has that pin. */
static int check_pin(const f2mc8 *m, uint32_t pin)
{
    if (m == NULL)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    return pin < PINS && m->pins.names[pin][0] != '\0' ? F2MC8_OK : F2MC8_E_ARG;
}

int f2mc8_pin_find(const f2mc8 *m, const char *name, uint32_t *pin)
{
    uint32_t i;

    if (m == NULL || name == NULL || pin == NULL)
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    for (i = 0; i < PINS; i++) {
        if (name[0] != '\0' && strcmp(name, m->pins.names[i]) == 0) {
            *pin = i;
            return F2MC8_OK;
        }
    }
    return F2MC8_E_ARG;
}

const char *f2mc8_pin_name(const f2mc8 *m, uint32_t pin)
{
    return check_pin(m, pin) == F2MC8_OK ? m->pins.names[pin] : "";
}

int f2mc8_pin_output(const f2mc8 *m, uint32_t pin, uint32_t *level)
{
    const int error = level == NULL ? F2MC8_E_ARG : check_pin(m, pin);

    if (error == F2MC8_OK)
        *level = output_of(m, pin);
    return error;
}

int f2mc8_pin_level(const f2mc8 *m, uint32_t pin, uint32_t *level)
{
    const int error = level == NULL ? F2MC8_E_ARG : check_pin(m, pin);

    if (error == F2MC8_OK)
        *level = level_of(m, pin);
    return error;
}

static int change_side(f2mc8 *m, uint32_t pin, uint32_t level, uint64_t at_ps, bool is_pull)
{
    const int error = level > F2MC8_RELEASED ? F2MC8_E_ARG : check_pin(m, pin);
    struct board_change change;

    if (error != F2MC8_OK)
        return error;
    if ((at_ps != 0 && at_ps < m->time_ps) || at_ps == NEVER)
        return F2MC8_E_ARG;
    memset(&change, 0, sizeof change);
    change.due_ps = at_ps == 0 ? m->time_ps : at_ps;
    change.pin = (uint8_t)pin;
    change.level = (uint8_t)level;
    change.is_pull = is_pull;
    /* Where a full log has kept events back, this waits behind them. */
    if (change.due_ps == m->time_ps && m->next_due > m->time_ps) {
        make(m, &change);
        return F2MC8_OK;
    }
    if (m->pins.queue_count == QUEUE)
        return F2MC8_E_FULL;
    wait_for(m, &change);
    return F2MC8_OK;
}

int f2mc8_pin_drive(f2mc8 *m, uint32_t pin, uint32_t level, uint64_t at_ps)
{
    return change_side(m, pin, level, at_ps, false);
}

int f2mc8_pin_pull(f2mc8 *m, uint32_t pin, uint32_t level, uint64_t at_ps)
{
    return change_side(m, pin, level, at_ps, true);
}

int f2mc8_pin_cancel(f2mc8 *m, uint32_t pin)
{
    const int error = check_pin(m, pin);
    struct pins *p;
    uint32_t i, kept = 0;

    if (error != F2MC8_OK)
        return error;
    p = &m->pins;
    for (i = 0; i < p->queue_count; i++)
        if (p->queue[p->queue_first + i].pin != pin)
            p->queue[p->queue_first + kept++] = p->queue[p->queue_first + i];
    p->queue_count = kept;
    f2mc8_find_next(m);
    return F2MC8_OK;
}

int f2mc8_pin_wire(f2mc8 *m, uint32_t pin, uint32_t other)
{
    int error = check_pin(m, pin);
    uint32_t at;
    uint8_t next;

    if (error == F2MC8_OK)
        error = check_pin(m, other);
    if (error != F2MC8_OK)
        return error;
    for (at = m->pins.wired[pin]; at != pin; at = m->pins.wired[at])
        if (at == other)
            return F2MC8_OK;
    if (pin == other)
        return F2MC8_E_ARG;
    attend(m, pin);
    attend(m, other);
    next = m->pins.wired[pin];
    m->pins.wired[pin] = m->pins.wired[other];
    m->pins.wired[other] = next;
    put(m->pins.on_wires, pin, true);
    put(m->pins.on_wires, other, true);
    look(m, pin);
    return F2MC8_OK;
}

static int choose(f2mc8 *m, uint32_t pin, uint32_t on, bool watch)
{
    const int error = on > 1 ? F2MC8_E_ARG : check_pin(m, pin);

    if (error == F2MC8_OK)
        put(watch ? m->pins.watched : m->pins.recorded, pin, on);
    return error;
}

int f2mc8_pin_record(f2mc8 *m, uint32_t pin, uint32_t on)
{
    return choose(m, pin, on, false);
}

int f2mc8_pin_watch(f2mc8 *m, uint32_t pin, uint32_t on)
{
    return choose(m, pin, on, true);
}
