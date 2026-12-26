/*
 * The UART/SIO and its baud rate generator, MN702-00009 p. 455-492, in clock asynchronous mode.
 * Clocked mode, the external clock and the clock output stop.
 *
 * The generator gives a pulse, BRCLK, every so many edges of the machine clock, and a bit takes
 * four pulses. All that is still to come is kept by the number of an edge, never by its time: so
 * a change of the clock moves the edges, and no pulse is lost or gained.
 */
#include "blocks.h"

/* SMC10, p. 477 */
#define BDS 0x80u
#define PEN 0x40u
#define TDP 0x20u
#define SBL 0x10u
#define CBL 0x0Cu
#define CBL_SHIFT 2
#define CKS 0x02u
#define MD  0x01u
/* SMC20, p. 479 */
#define SCKE 0x80u
#define TXOE 0x40u
#define RERC 0x20u
#define RXE  0x10u
#define TXE  0x08u
#define RIE  0x04u
#define TCIE 0x02u
#define TEIE 0x01u
/* SSR0, p. 481 */
#define PER  0x20u
#define OVE  0x10u
#define FER  0x08u
#define RDRF 0x04u
#define TCPL 0x02u
#define TDRE 0x01u
#define ERRORS (PER | OVE | FER)
/* PSSR0, p. 490 */
#define BRGE 0x04u
#define PSS  0x03u

#define LEAST_BRS 2u               /* p. 488 */
#define PULSES 4u                  /* in a bit */

/* Its two slots, and what each of them can wait for. */
enum { RECEIVER, SENDER, SIDES };
enum {
    STILL,                         /* nothing: off, or the line would have to change first */
    SEARCH,                        /* a pulse, to look for a start bit */
    FIRST, MIDDLE, LAST,           /* the three samples of a bit, p. 467 */
    LOAD,                          /* the machine cycle in which TDR0 is taken, p. 469 */
    SEND                           /* the pulse with which the next bit begins */
};

/* The samples of the search, as far as they matter: a high one, then so many low ones. */
enum { NO_HIGH, HIGH, HIGH_LOW, HIGH_LOW_LOW, START_BIT };

struct state {
    uint64_t pulse[SIDES];         /* the edge of the pulse that a side waits for */
    uint64_t due[SIDES];           /* when it acts, in halves of a machine cycle */
    uint64_t next;                 /* the edge of some pulse; later ones follow by period */
    uint64_t changed_ps;           /* when the line last changed, or NEVER */
    uint32_t period;               /* of the pulses, in machine cycles */
    uint16_t frame;                /* the bits still to be sent, the next one lowest */
    uint8_t waits[SIDES];          /* for what */
    uint8_t left[SIDES];           /* while the generator is off: pulses still to come */
    uint8_t mode, control;         /* SMC10, SMC20 without RERC */
    uint8_t flags;                 /* SSR0 */
    uint8_t tdr, rdr;
    uint8_t prescaler, brs;        /* PSSR0, BRSR0 */
    uint8_t to_send;               /* how many bits frame has */
    uint8_t began;                 /* the start bit of this frame is out */
    uint8_t out;                   /* the level of the output */
    uint8_t searched;              /* enum above, from NO_HIGH */
    uint8_t format;                /* SMC10 when the byte being received began */
    uint8_t votes;                 /* the samples of this bit, the last one lowest */
    uint8_t received;              /* how many bits */
    uint16_t bits;                 /* and which, the first one lowest */
    uint8_t level, before;         /* of the line, and before changed_ps */
};

static uint32_t data_bits(uint8_t mode)
{
    return 5u + ((mode & CBL) >> CBL_SHIFT);
}

static uint32_t is_odd(uint32_t bits)
{
    uint32_t odd = 0;

    for (; bits != 0; bits >>= 1)
        odd ^= bits & 1;
    return odd;
}

static uint32_t reversed(uint32_t bits, uint32_t count)
{
    uint32_t result = 0;

    for (; count > 0; count--, bits >>= 1)
        result = result << 1 | (bits & 1);
    return result;
}

static void tell(f2mc8 *m, const struct use *u, const struct state *s)
{
    const uint8_t enabled = (uint8_t)((s->control & RIE ? ERRORS | RDRF : 0) |
                                      (s->control & TCIE ? TCPL : 0) |
                                      (s->control & TEIE ? TDRE : 0));

    f2mc8_request(m, u, 0, s->flags & enabled);
}

/* ---- Pulses ---- */

static bool has_pulses(const struct state *s)
{
    return s->prescaler & BRGE;
}

/* The first pulse at or after that edge. */
static uint64_t pulse_from(const struct state *s, uint64_t edge)
{
    if (edge <= s->next)
        return s->next;
    return s->next + (edge - s->next + s->period - 1) / s->period * s->period;
}

static void book(f2mc8 *m, const struct use *u, const struct state *s, uint32_t side)
{
    const uint64_t edge = s->due[side] / 2;
    uint64_t time = f2mc8_edge_time(m, MCLK, edge);

    if (s->due[side] % 2)
        time += (f2mc8_edge_time(m, MCLK, edge + 1) - time) / 2;
    f2mc8_book(m, u, side, time);
}

/* The second of the three samples lies halfway to the pulse of the third, p. 467. */
static void wait_for_pulse(f2mc8 *m, const struct use *u, struct state *s, uint32_t side,
                           uint32_t what, uint64_t pulse)
{
    s->waits[side] = (uint8_t)what;
    s->pulse[side] = pulse;
    s->due[side] = 2 * pulse - (what == MIDDLE ? s->period : 0);
    book(m, u, s, side);
}

/* The first pulse from an edge on, or the first one of all once there are some. */
static void wait_from(f2mc8 *m, const struct use *u, struct state *s, uint32_t side,
                      uint32_t what, uint64_t edge)
{
    if (has_pulses(s)) {
        wait_for_pulse(m, u, s, side, what, pulse_from(s, edge));
    } else {
        s->waits[side] = (uint8_t)what;
        s->left[side] = 1;
    }
}

static void stay_still(f2mc8 *m, const struct use *u, struct state *s, uint32_t side)
{
    s->waits[side] = STILL;
    f2mc8_cancel(m, u, side);
}

static bool waits_for_pulse(const struct state *s, uint32_t side)
{
    return s->waits[side] != STILL && s->waits[side] != LOAD;
}

/* The generator stops, or its pulses are about to get other times. */
static void count_left(f2mc8 *m, const struct state *s, uint8_t left[SIDES])
{
    const uint64_t next = pulse_from(s, f2mc8_next_edge(m, MCLK));
    uint32_t side;

    for (side = 0; side < SIDES; side++)
        if (waits_for_pulse(s, side))
            left[side] = (uint8_t)((s->pulse[side] - next) / s->period + 1);
}

/* p. 490 and 491: the counter is loaded, and counts edges of the prescaler, which runs freely. */
static void start_generator(f2mc8 *m, const struct use *u, struct state *s)
{
    const uint32_t shift = s->prescaler & PSS;
    const uint32_t counts = s->brs == 0 ? 0x100 : s->brs;
    uint32_t side;

    if (shift != 0)
        f2mc8_assume(m, ASSUME_COUNTERS_START);
    if (s->brs < LEAST_BRS)
        f2mc8_assume(m, ASSUME_BAUD_COUNTER);
    s->period = counts << shift;
    s->next = (f2mc8_next_edge(m, (enum clock)(MCLK + shift)) + counts - 1) << shift;
    for (side = 0; side < SIDES; side++)
        if (waits_for_pulse(s, side))
            wait_for_pulse(m, u, s, side, s->waits[side],
                           s->next + (uint64_t)(s->left[side] - 1u) * s->period);
}

/* From the first low sample of a start bit on. Whether it is one, only the third will tell. */
static bool in_a_byte(const struct state *s)
{
    return (s->waits[RECEIVER] == SEARCH ? s->searched >= HIGH_LOW : s->waits[RECEIVER] != STILL) ||
           (s->waits[SENDER] == SEND && s->began);
}

static void set_prescaler(f2mc8 *m, const struct use *u, struct state *s, uint8_t value)
{
    uint32_t side;

    if (in_a_byte(s) && ((s->prescaler | value) & BRGE))
        f2mc8_assume(m, ASSUME_CHANGE_IN_BYTE);
    if (has_pulses(s))
        count_left(m, s, s->left);
    s->prescaler = value & (BRGE | PSS);
    if (has_pulses(s)) {
        start_generator(m, u, s);
        return;
    }
    for (side = 0; side < SIDES; side++)
        if (waits_for_pulse(s, side))
            f2mc8_cancel(m, u, side);
}

/* The count that has begun goes on to its pulse. The next one has the new length. */
static void set_brs(f2mc8 *m, const struct use *u, struct state *s, uint8_t value)
{
    uint8_t left[SIDES] = {0, 0};
    uint32_t side;

    if (value == s->brs)
        return;
    s->brs = value;
    if (!has_pulses(s))
        return;
    f2mc8_assume(m, in_a_byte(s) ? ASSUME_CHANGE_IN_BYTE : ASSUME_BAUD_COUNTER);
    count_left(m, s, left);
    s->next = pulse_from(s, f2mc8_next_edge(m, MCLK));
    s->period = (value == 0 ? 0x100u : value) << (s->prescaler & PSS);
    for (side = 0; side < SIDES; side++)
        if (waits_for_pulse(s, side) && s->waits[side] != MIDDLE)
            wait_for_pulse(m, u, s, side, s->waits[side],
                           s->next + (uint64_t)(left[side] - 1u) * s->period);
}

/* ---- Receiving ---- */

/*
 * The line just before this moment. A level that changes together with the pulse comes too late
 * for it, as in any clocked circuit: otherwise what the receiver sees of a sender with the same
 * pulses would hang on which of the two is asked first. A line that floated until now had no
 * level before, so there the new one counts.
 */
static bool look(f2mc8 *m, const struct use *u, const struct state *s)
{
    if (s->changed_ps == f2mc8_now(m) && s->before != F2MC8_FLOATING)
        return s->before == F2MC8_HIGH;
    return f2mc8_sample(m, u, UARTSIO_UI);
}

/*
 * After a sample of the search. As long as the line keeps its level, more samples would tell
 * nothing new after a high one, or after low ones that no high one came before.
 */
static void search_on(f2mc8 *m, const struct use *u, struct state *s, uint32_t sample)
{
    if (s->searched <= HIGH && s->level == (sample ? F2MC8_HIGH : F2MC8_LOW))
        stay_still(m, u, s, RECEIVER);
    else
        wait_for_pulse(m, u, s, RECEIVER, SEARCH, s->pulse[RECEIVER] + s->period);
}

/* The first stop bit is in, and all flags go up here: p. 466 and 477. */
static void finish_byte(struct state *s)
{
    const uint32_t count = data_bits(s->format);
    const uint32_t data = s->bits & ((1u << count) - 1);
    const bool has_parity = s->format & PEN;
    const uint8_t already = s->flags & ERRORS;
    uint8_t errors = 0;

    if (!(s->bits >> (count + has_parity) & 1))
        errors |= FER;
    if (has_parity && is_odd(data) != ((s->bits >> count & 1) ^ !!(s->format & TDP)))
        errors |= PER;
    if (s->flags & RDRF)
        errors |= OVE;
    s->flags |= errors;
    /* An error flag keeps later bytes out as well, until it is cleared: p. 466 and 473. */
    if ((errors | already) == 0) {
        s->rdr = (uint8_t)(s->format & BDS ? reversed(data, count) : data);
        s->flags |= RDRF;
    }
}

static void take_bit(f2mc8 *m, const struct use *u, struct state *s)
{
    const uint8_t votes = s->votes;
    const uint32_t bit = votes == 7 || votes == 6 || votes == 5 || votes == 3;

    if (votes != 0 && votes != 7)
        f2mc8_assume(m, ASSUME_SAMPLES);
    s->bits |= (uint16_t)(bit << s->received++);
    if (s->received <= data_bits(s->format) + !!(s->format & PEN)) {
        wait_for_pulse(m, u, s, RECEIVER, FIRST,
                       s->pulse[RECEIVER] + (PULSES - 1) * (uint64_t)s->period);
        return;
    }
    finish_byte(s);
    tell(m, u, s);
    /* The pulses of the stop bit count for the next start bit. */
    s->searched = votes & 1 ? HIGH : votes & 4 ? HIGH_LOW : NO_HIGH;
    search_on(m, u, s, votes & 1);
}

static void receive(f2mc8 *m, const struct use *u, struct state *s)
{
    const uint32_t sample = look(m, u, s);

    if (s->waits[RECEIVER] == SEARCH) {
        s->searched = sample ? HIGH : s->searched == NO_HIGH ? NO_HIGH : s->searched + 1;
        if (s->searched != START_BIT) {
            search_on(m, u, s, sample);
            return;
        }
        /* The third low one. Two pulses into the next bit it is sampled, p. 467. */
        s->format = s->mode;
        s->received = 0;
        s->bits = 0;
        s->votes = 0;
        wait_for_pulse(m, u, s, RECEIVER, FIRST,
                       s->pulse[RECEIVER] + (PULSES - 1) * (uint64_t)s->period);
        return;
    }
    s->votes = (uint8_t)((s->votes << 1 | sample) & 7);
    if (s->waits[RECEIVER] == FIRST)
        wait_for_pulse(m, u, s, RECEIVER, MIDDLE, s->pulse[RECEIVER] + s->period);
    else if (s->waits[RECEIVER] == MIDDLE)
        wait_for_pulse(m, u, s, RECEIVER, LAST, s->pulse[RECEIVER]);
    else
        take_bit(m, u, s);
}

static void enable_receiver(f2mc8 *m, const struct use *u, struct state *s, bool on)
{
    const uint32_t level = f2mc8_listen(m, u, UARTSIO_UI, on);

    if (!on) {
        stay_still(m, u, s, RECEIVER);
        return;
    }
    s->searched = NO_HIGH;
    s->changed_ps = NEVER;
    s->level = (uint8_t)level;
    wait_from(m, u, s, RECEIVER, SEARCH, f2mc8_next_edge(m, MCLK));
}

static void pin(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level, uint64_t time_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)role;
    if (s->changed_ps != time_ps) {
        s->changed_ps = time_ps;
        s->before = s->level;
    }
    s->level = (uint8_t)level;
    if (s->waits[RECEIVER] == STILL)
        wait_from(m, u, s, RECEIVER, SEARCH, f2mc8_edges(m, MCLK, time_ps) + 1);
}

/* ---- Sending ---- */

static void put_out(f2mc8 *m, const struct use *u, struct state *s, uint8_t level)
{
    s->out = level;
    if (s->control & TXOE)
        f2mc8_drive_pin(m, u, UARTSIO_UO, level);
}

/* From TDR0 to the shift register: start bit, data, parity, stop bits, p. 464. */
static void load(struct state *s)
{
    const uint32_t count = data_bits(s->mode);
    const uint32_t data = s->tdr & ((1u << count) - 1);
    uint32_t frame = s->mode & BDS ? reversed(data, count) : data;

    s->to_send = (uint8_t)count;
    if (s->mode & PEN)
        frame |= (is_odd(data) ^ !!(s->mode & TDP)) << s->to_send++;
    frame |= 3u << s->to_send;
    s->to_send = (uint8_t)(s->to_send + (s->mode & SBL ? 2 : 1) + 1);
    s->frame = (uint16_t)(frame << 1);
    s->began = 0;
    s->flags |= TDRE;
}

static void send(f2mc8 *m, const struct use *u, struct state *s)
{
    if (s->waits[SENDER] == LOAD) {
        load(s);
        wait_from(m, u, s, SENDER, SEND, s->due[SENDER] / 2 + 1);
        tell(m, u, s);
        return;
    }
    if (s->to_send == 0) {             /* the last stop bit is over: p. 468 */
        if (s->flags & TDRE) {
            s->flags |= TCPL;
            stay_still(m, u, s, SENDER);
            tell(m, u, s);
            return;
        }
        load(s);
        tell(m, u, s);
    }
    if (!s->began)
        f2mc8_assume(m, ASSUME_SEND_START);
    s->began = 1;
    put_out(m, u, s, s->frame & 1);
    s->frame >>= 1;
    s->to_send--;
    wait_for_pulse(m, u, s, SENDER, SEND, s->pulse[SENDER] + PULSES * (uint64_t)s->period);
}

/* If there is something to send, and the shift register is free. */
static void start_sender(f2mc8 *m, const struct use *u, struct state *s)
{
    if (!(s->control & TXE) || (s->flags & TDRE) || s->waits[SENDER] != STILL)
        return;
    s->waits[SENDER] = LOAD;
    s->due[SENDER] = 2 * (f2mc8_edges(m, MCLK, f2mc8_now(m)) + 1);
    book(m, u, s, SENDER);
}

/* p. 480 and 484: TDRE goes up in any case, TCPL only if a byte was on its way. */
static void stop_sender(f2mc8 *m, const struct use *u, struct state *s)
{
    if (s->waits[SENDER] == SEND)
        s->flags |= TCPL;
    s->flags |= TDRE;
    stay_still(m, u, s, SENDER);
}

/* ---- Registers ---- */

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state start = {.changed_ps = NEVER, .flags = TDRE, .out = F2MC8_HIGH};

    (void)cause;
    *(struct state *)f2mc8_state(m, u) = start;
}

/* p. 488 and 491: a UART that runs needs pulses of 2 counts at least. */
static bool too_fast(uint8_t control, uint8_t prescaler, uint8_t brs)
{
    return (control & (RXE | TXE)) && (prescaler & BRGE) && brs < LEAST_BRS;
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;

    if (access->kind != F2MC8_WRITE)
        return true;
    switch (reg) {
    case UARTSIO_SMC1:
        w->detail = value & (CKS | MD);
        if (w->detail == 0)
            return true;
        /* The external clock is only for clocked mode: p. 478. */
        w->reason = value & MD ? F2MC8_STOP_UNBUILT_MODE : F2MC8_STOP_RESERVED_SETTING;
        return false;
    case UARTSIO_SMC2:
        if (value & SCKE) {
            w->reason = F2MC8_STOP_UNBUILT_MODE;
            w->detail = SCKE;
            return false;
        }
        w->detail = too_fast(value, s->prescaler, s->brs) ? value & (RXE | TXE) : 0;
        break;
    case UARTSIO_PSSR:
        w->detail = too_fast(s->control, value, s->brs) ? BRGE : 0;
        break;
    case UARTSIO_BRSR:
        w->detail = too_fast(s->control, s->prescaler, value) ? 0xFE : 0;
        break;
    default:
        return true;
    }
    if (w->detail != 0)
        w->reason = F2MC8_STOP_RESERVED_SETTING;
    return w->detail == 0;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)rmw;                         /* no page has another value for bit instructions */
    switch (reg) {
    case UARTSIO_SMC1:
        return s->mode;
    case UARTSIO_SMC2:
        return s->control | RERC;
    case UARTSIO_SSR:
        return s->flags;
    case UARTSIO_TDR:
        return s->tdr;
    case UARTSIO_RDR:
        return s->rdr;
    case UARTSIO_PSSR:
        return s->prescaler;
    default:
        return s->brs;
    }
}

static void read(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    if (reg == UARTSIO_RDR) {
        s->flags &= (uint8_t)~RDRF;
        tell(m, u, s);
    }
}

/* The output gets its new level only when it is clear who has the pin. */
static void set_control(f2mc8 *m, const struct use *u, struct state *s, uint8_t value)
{
    const uint8_t moved = s->control ^ value;

    s->control = value & (uint8_t)~RERC;
    if (!(value & RERC))
        s->flags &= (uint8_t)~ERRORS;
    if (!(value & TXE)) {
        stop_sender(m, u, s);
        s->out = F2MC8_HIGH;
    }
    if (moved & value & TXOE)
        f2mc8_claim_at(m, u, UARTSIO_UO, s->out);
    else if (moved & TXOE)
        f2mc8_claim(m, u, UARTSIO_UO, false);
    put_out(m, u, s, s->out);
    start_sender(m, u, s);
    if (moved & RXE)
        enable_receiver(m, u, s, value & RXE);
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    switch (reg) {
    case UARTSIO_SMC1:
        /* A frame that is loaded has its format already, p. 468. */
        if (value != s->mode && (in_a_byte(s) || s->waits[SENDER] == SEND))
            f2mc8_assume(m, ASSUME_CHANGE_IN_BYTE);
        s->mode = value;
        break;
    case UARTSIO_SMC2:
        set_control(m, u, s, value);
        break;
    case UARTSIO_SSR:                  /* a 1 has no effect, and the other flags aren't written */
        s->flags &= value | (uint8_t)~TCPL;
        break;
    case UARTSIO_TDR:
        if (!(s->flags & TDRE))
            return;                    /* p. 484 */
        s->tdr = value;
        s->flags &= (uint8_t)~TDRE;
        start_sender(m, u, s);
        break;
    case UARTSIO_PSSR:
        set_prescaler(m, u, s, value);
        break;
    case UARTSIO_BRSR:
        set_brs(m, u, s, value);
        break;
    default:                           /* RDR0 can only be read */
        break;
    }
    tell(m, u, s);
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)due_ps;
    if (slot == RECEIVER)
        receive(m, u, s);
    else
        send(m, u, s);
}

static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    const struct state *s = f2mc8_state(m, u);
    uint32_t side;

    if (!(what & CLOCK_RATE))
        return;
    for (side = 0; side < SIDES; side++)
        if (s->waits[side] == LOAD || (waits_for_pulse(s, side) && has_pulses(s)))
            book(m, u, s, side);
}

const struct block f2mc8_uartsio = {
    .name = "UART/SIO",
    .built = (1u << UARTSIO_REGISTERS) - 1,
    .state_size = sizeof(struct state),
    .slots = SIDES,
    .roles = UARTSIO_ROLES,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .read = read,
    .write = write,
    .event = event,
    .pin = pin,
    .clock = clock_changed,
};
