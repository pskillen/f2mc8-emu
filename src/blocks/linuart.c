/*
 * The LIN-UART in operating mode 0, which is an asynchronous serial port: MN702-00009
 * p. 197-262. The other modes, the external clock, the clock output and direct access to SOT
 * aren't built and stop: docs/lin-uart.md has the bits.
 *
 * Two counters divide the machine clock, one for each direction. Each counts from the reload
 * value v down to 0, so a bit takes v + 1 cycles: p. 214 and 215. (The drawing on p. 218 goes
 * from 1 to v, which neither the formula nor the table on p. 216 allows.) Nothing here ticks:
 * a counter is the cycle in which it was loaded, and what with.
 */
#include "blocks.h"

/* SCR, p. 244 */
#define PEN 0x80u
#define ODD 0x40u
#define SBL 0x20u
#define CL  0x10u
#define AD  0x08u
#define CRE 0x04u
#define RXE 0x02u
#define TXE 0x01u
#define FORMAT (PEN | ODD | SBL | CL)
/* SMR, p. 246. The bits above REST and SCKE ask for what isn't built. */
#define OTO  0x20u                 /* with EXT alone: p. 235 and 246 */
#define EXT  0x10u
#define REST 0x08u
#define UPCL 0x04u
#define SOE  0x01u
#define SMR_UNBUILT 0xF2u          /* MD1, MD0, OTO, EXT, SCKE */
/* SSR, p. 248 */
#define PE   0x80u
#define ORE  0x40u
#define FRE  0x20u
#define RDRF 0x10u
#define TDRE 0x08u
#define BDS  0x04u
#define RIE  0x02u
#define TIE  0x01u
#define ERRORS (PE | ORE | FRE)
#define SSR_FLAGS (ERRORS | RDRF | TDRE)
/* ESCR, p. 252 */
#define LBD  0x40u
#define SIOP 0x04u
#define ESCR_UNBUILT 0x08u         /* SOPE */
#define ESCR_ZERO    0x03u         /* CCO and SCES: p. 235 and 254 */
/* ECCR, p. 255: bit 7, LBR and bit 2 have to be 0 in this mode. */
#define ECCR_ZERO 0xC4u
#define RBI  0x02u
#define TBI  0x01u

#define BGR1_BITS 0x7Fu

/* The receiver takes this many samples of a bit, p. 202, if v is at least LEAST: p. 215. */
#define SAMPLES 5u
#define LEAST   4u

enum { SEND, RECEIVE, SLOTS_USED };
#define NOTHING NEVER              /* no edge is booked */

/* Loaded with `from` at that edge of the machine clock. With `from` 0 it stands still. */
struct counter {
    uint64_t loaded;
    uint64_t from;
};

struct state {
    struct counter send, receive;
    uint64_t booked[SLOTS_USED];   /* the edge of the machine clock that each slot waits for */
    uint16_t reload;               /* v */
    uint16_t frame;                /* what is still to be sent, the next bit lowest */
    uint8_t left;                  /* so many bits of it */
    uint8_t sending;
    uint8_t scr, soe, ssr, escr;
    uint8_t to_send, received;     /* TDR and RDR. The bit that goes first is the lowest. TDR
                                      has all eight: the format counts when the byte begins */
    /* The frame that is being received */
    uint8_t place;                 /* 0: none. 1 is its start bit, and so on */
    uint8_t format;                /* the bits of SCR that it began with */
    uint8_t chained;               /* its start bit came right after a framing error */
    uint8_t shifted, ones;
    uint8_t taken, highs;          /* samples of the present bit, and how many were high */
    uint8_t level;                 /* of SIN, as f2mc8_sample and pin have it */
    uint8_t fell;                  /* at the very moment of a bit's last sample */
};

/* ---- The counters ---- */

static bool stands(const struct counter *c, uint16_t reload, uint64_t edge)
{
    return c->from == 0 || (reload == 0 && edge > c->loaded + c->from);
}

static uint16_t value_of(const struct counter *c, uint16_t reload, uint64_t edge)
{
    uint64_t passed = edge - c->loaded;

    if (stands(c, reload, edge))
        return 0;
    if (passed <= c->from)
        return (uint16_t)(c->from - passed);
    return (uint16_t)(reload - (passed - c->from - 1) % (reload + 1u));
}

/* The first edge from `edge` on at which it is loaded again. */
static uint64_t next_load(const struct counter *c, uint16_t reload, uint64_t edge)
{
    const uint64_t first = c->loaded + c->from + 1;
    const uint64_t period = reload + 1u;

    if (c->from == 0 || (reload == 0 && edge > first))
        return NOTHING;
    if (edge <= first)
        return first;
    return first + (edge - first + period - 1) / period * period;
}

static void load(struct counter *c, uint16_t reload, uint64_t edge)
{
    c->loaded = edge;
    c->from = reload;
}

/*
 * A new reload value, p. 219. A counter that runs takes it when it is loaded next: p. 208 and
 * assumption 38. One that stands begins, and one that was to be loaded now or later already
 * gets the new value then: so both bytes of a MOVW count from the start.
 */
static void set_reload(struct counter *c, uint16_t old, uint16_t new, uint64_t last, uint64_t now)
{
    if (c->loaded >= now) {
        c->from = new;
    } else if (stands(c, old, last)) {
        load(c, new, now);
    } else if (last > c->loaded + c->from) {
        c->loaded = last - (old - value_of(c, old, last));
        c->from = old;
    }
}

/* ---- Edges of the machine clock ---- */

static uint64_t edge_now(const f2mc8 *m)
{
    return f2mc8_edges(m, MCLK, f2mc8_now(m));
}

static void book(f2mc8 *m, const struct use *u, struct state *s, uint32_t slot, uint64_t edge)
{
    if (s->booked[slot] == edge)
        return;
    s->booked[slot] = edge;
    if (edge == NOTHING)
        f2mc8_cancel(m, u, slot);
    else
        f2mc8_book(m, u, slot, f2mc8_edge_time(m, MCLK, edge));
}

/* ---- What both directions share ---- */

static void tell(f2mc8 *m, const struct use *u, const struct state *s)
{
    f2mc8_request(m, u, LINUART_RECEPTION, (s->ssr & RIE) && (s->ssr & (ERRORS | RDRF)));
    f2mc8_request(m, u, LINUART_TRANSMISSION, (s->ssr & TIE) && (s->ssr & TDRE));
}

static uint32_t length_of(uint32_t scr)
{
    return scr & CL ? 8 : 7;
}

/*
 * BDS swaps the ends of a byte when a program reads or writes it, p. 249. In between the bit
 * that goes first is always the lowest.
 */
static uint8_t in_order(const struct state *s, uint8_t value)
{
    const uint32_t length = length_of(s->scr);
    uint32_t swapped = 0, n;

    value &= (uint8_t)((1u << length) - 1);
    if (!(s->ssr & BDS))
        return value;
    for (n = 0; n < length; n++)
        swapped |= (value >> n & 1u) << (length - 1 - n);
    return (uint8_t)swapped;
}

/* A byte is on its way, in or out, or waits to be sent. */
static bool is_busy(const struct state *s)
{
    return s->sending || !(s->ssr & TDRE) || (s->place != 0 && !s->chained);
}

/* ---- Sending ---- */

static void plan_sending(f2mc8 *m, const struct use *u, struct state *s, uint64_t from)
{
    const bool wanted = s->sending || (!(s->ssr & TDRE) && (s->scr & TXE));

    book(m, u, s, SEND, wanted ? next_load(&s->send, s->reload, from) : NOTHING);
}

/* The last thing that a function does: SIN can be on the same wire. */
static void show(f2mc8 *m, const struct use *u, bool high)
{
    f2mc8_drive_pin(m, u, LINUART_SOT, high ? F2MC8_HIGH : F2MC8_LOW);
}

/* The bit that is out. Between two bytes that is the last one's stop bit. */
static bool sent_level(const struct state *s)
{
    return !s->sending || (s->frame & 1);
}

/* p. 223 and 224: a start bit, the data, a parity bit and one or two stop bits. */
static void begin_frame(f2mc8 *m, struct state *s)
{
    const uint32_t length = length_of(s->scr);
    const uint32_t data = s->to_send & ((1u << length) - 1);
    uint32_t ones = s->scr & ODD ? 1 : 0, n;

    s->left = (uint8_t)(1 + length);
    s->frame = (uint16_t)(data << 1);
    if (s->scr & PEN) {
        for (n = 0; n < length; n++)
            ones += data >> n & 1;
        s->frame |= (uint16_t)((ones & 1) << s->left++);
    }
    s->frame |= (uint16_t)(3u << s->left);
    s->left += s->scr & SBL ? 2 : 1;
    s->sending = 1;
    s->ssr |= TDRE;
    f2mc8_assume(m, ASSUME_START_OF_SENDING);
    if (s->reload < LEAST)             /* the page asks for more, not only to receive */
        f2mc8_assume(m, ASSUME_FIVE_SAMPLES);
}

/* The counter is loaded: a bit is over, or a byte can begin. */
static void send(f2mc8 *m, const struct use *u, struct state *s, uint64_t edge)
{
    load(&s->send, s->reload, edge);
    if (s->sending) {
        s->frame >>= 1;
        s->sending = --s->left != 0;
    }
    if (!s->sending && !(s->ssr & TDRE) && (s->scr & TXE))
        begin_frame(m, s);
    plan_sending(m, u, s, edge + 1);
    tell(m, u, s);
    if (s->soe)
        show(m, u, sent_level(s));
}

/* ---- Receiving ---- */

static uint32_t samples_of(const struct state *s)
{
    return s->receive.from >= LEAST ? SAMPLES : 1;
}

/* The middle one is taken half a bit after the bit began: assumption 35. */
static uint64_t sample_edge(const struct state *s, uint32_t n)
{
    return s->receive.loaded + (s->receive.from + 1) / 2 + n - samples_of(s) / 2;
}

/*
 * While the level is steady only the last sample of a bit is an event: pin has the changes. A
 * level that nobody decides is trouble at the moment of each sample.
 */
static void plan_receiving(f2mc8 *m, const struct use *u, struct state *s)
{
    const uint32_t last = samples_of(s) - 1;
    uint64_t edge = NOTHING;

    if (s->place != 0 && s->receive.from != 0)
        edge = sample_edge(s, s->level == F2MC8_FLOATING && s->taken < last ? s->taken : last);
    book(m, u, s, RECEIVE, edge);
}

static void begin_bit(struct state *s)
{
    s->taken = s->highs = 0;
    s->fell = 0;
}

static void await_edge(struct state *s)
{
    s->place = 0;
    s->chained = 0;
    begin_bit(s);
}

static void begin_reception(struct state *s, bool chained)
{
    s->place = 1;
    s->chained = chained;
    s->format = s->scr & FORMAT;
    s->shifted = s->ones = 0;
    begin_bit(s);
}

/* p. 209: at the first stop bit, whatever is wrong with the byte. */
static void deliver(struct state *s, bool stop)
{
    if (s->ssr & RDRF)
        s->ssr |= ORE;
    if ((s->format & PEN) && (s->ones & 1) != (s->format & ODD ? 1 : 0))
        s->ssr |= PE;
    if (!stop)
        s->ssr |= FRE;
    s->ssr |= RDRF;
    s->received = s->shifted;
}

/* A bit of the frame is known. */
static void receive(f2mc8 *m, struct state *s, bool high)
{
    const uint32_t length = length_of(s->format);
    const uint32_t stop = 2 + length + (s->format & PEN ? 1 : 0);
    const uint32_t place = s->place++;

    if (place == 1) {
        if (high) {                    /* no start bit after all: p. 260 */
            await_edge(s);
            return;
        }
        if (s->chained)
            f2mc8_assume(m, ASSUME_AFTER_THE_STOP_BIT);
        s->chained = 0;
    } else if (place < stop) {
        if (place < 2 + length)
            s->shifted |= (uint8_t)(high << (place - 2));
        s->ones += high;
    } else {
        if (place == stop)
            deliver(s, high);
        if (place > stop && !high) {
            s->ssr |= FRE;
            f2mc8_assume(m, ASSUME_AFTER_THE_STOP_BIT);
        }
        if (place == stop + (s->format & SBL ? 1 : 0)) {
            /* p. 260: a low level after a framing error is the next start bit. */
            if (high)
                await_edge(s);
            else
                begin_reception(s, true);
        }
    }
    begin_bit(s);
}

/*
 * SIN changes now. The samples until now have seen the level before, and so has one at this very
 * moment: a clocked circuit is too late for the change. So what comes from a wire, whose other
 * end may move with the same edge, doesn't hang on which of the two is asked first.
 */
static void take_samples(struct state *s, uint64_t edge)
{
    while (s->receive.from != 0 && s->taken < samples_of(s) &&
           sample_edge(s, s->taken) <= edge) {
        s->taken++;
        s->highs += s->level == F2MC8_HIGH;
    }
}

/*
 * p. 219: a falling edge loads the counter, while it waits for one. It is seen as a sample sees
 * a level, so by the first edge of the machine clock after it.
 */
static void fall(struct state *s, uint64_t edge)
{
    if (s->place == 0 || (s->place == 1 && s->chained)) {
        load(&s->receive, s->reload, edge);
        begin_reception(s, false);
    }
}

static void sample(f2mc8 *m, const struct use *u, struct state *s, uint64_t edge)
{
    const uint32_t samples = samples_of(s);
    const bool fell = s->fell;

    if (s->taken < samples) {
        const bool high = f2mc8_sample(m, u, LINUART_SIN);

        while (s->taken < samples && sample_edge(s, s->taken) <= edge) {
            s->taken++;
            s->highs += high;
        }
    }
    if (s->taken == samples) {
        const bool majority = 2 * s->highs > samples;

        if (samples < SAMPLES || (s->highs != 0 && s->highs != samples))
            f2mc8_assume(m, ASSUME_FIVE_SAMPLES);
        /* The next bit begins when the counter is loaded, which may be with a new value. */
        load(&s->receive, s->reload, s->receive.loaded + s->receive.from + 1);
        receive(m, s, majority);
        if (fell)
            fall(s, edge + 1);
        tell(m, u, s);
    }
    plan_receiving(m, u, s);
}

static void pin(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level, uint64_t time_ps)
{
    struct state *s = f2mc8_state(m, u);

    (void)role;
    (void)time_ps;
    /* A sample that found nothing on the line is trouble if that is still so. */
    if (s->place != 0 && s->level != F2MC8_FLOATING)
        take_samples(s, edge_now(m));
    s->level = (uint8_t)level;
    if (level == F2MC8_LOW) {
        if (s->place != 0 && s->taken == samples_of(s))
            s->fell = 1;               /* that sample comes first, in a moment */
        else
            fall(s, edge_now(m) + 1);
    }
    plan_receiving(m, u, s);
}

/* ---- What a program does ---- */

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    static const struct state start = {
        .ssr = TDRE, .escr = SIOP, .booked = {NOTHING, NOTHING}, .level = F2MC8_FLOATING
    };

    (void)cause;
    *(struct state *)f2mc8_state(m, u) = start;
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const uint32_t value = access->value;
    const struct state *s = f2mc8_state(m, u);
    uint32_t unbuilt = 0, forbidden = 0;

    if (access->kind == F2MC8_WRITE) {
        if (reg == LINUART_SMR) {
            unbuilt = value & (value & EXT ? SMR_UNBUILT : SMR_UNBUILT & ~OTO);
            forbidden = value & OTO;
        }
        if (reg == LINUART_ESCR) {
            unbuilt = value & ESCR_UNBUILT;
            forbidden = value & ESCR_ZERO;
        }
        if (reg == LINUART_ECCR)
            forbidden = value & ECCR_ZERO;
    } else {
        if (reg == LINUART_DATA && access->rmw)
            forbidden = 0xFF;                          /* p. 251 */
        /* SIOP is the level of SIN, p. 234 and 253, and so is RBI unless a byte is coming in. */
        if (((reg == LINUART_ESCR && !access->rmw) ||
             (reg == LINUART_ECCR && (s->place == 0 || s->chained))) &&
            !f2mc8_admit_pin(m, w, u->pins[LINUART_SIN]))
            return false;
    }
    if (unbuilt == 0 && forbidden == 0)
        return true;
    w->detail = unbuilt != 0 ? unbuilt : forbidden;
    w->reason = unbuilt != 0 ? F2MC8_STOP_UNBUILT_MODE : F2MC8_STOP_RESERVED_SETTING;
    return false;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);
    const uint16_t count = value_of(&s->send, s->reload, edge_now(m));
    const bool receives = s->place != 0 && !s->chained;

    switch (reg) {
    case LINUART_SCR:                  /* AD is that of the last byte received in mode 1: p. 259 */
        return rmw ? s->scr : s->scr & (uint8_t)~AD;
    case LINUART_SMR:
        return s->soe;
    case LINUART_SSR:
        return s->ssr;
    case LINUART_DATA:
        return in_order(s, s->received);
    case LINUART_ESCR:                 /* LBD is only ever set in mode 3: p. 252 */
        if (rmw)
            return s->escr | LBD;
        return (uint8_t)((s->escr & ~SIOP) |
                         (f2mc8_peek_pin(m, u->pins[LINUART_SIN]) ? SIOP : 0));
    case LINUART_ECCR:
        return (uint8_t)((!receives && f2mc8_peek_pin(m, u->pins[LINUART_SIN]) ? RBI : 0) |
                         (s->sending ? 0 : TBI));
    case LINUART_BGR1:
        return (uint8_t)(count >> 8);
    default:
        return (uint8_t)count;
    }
}

static void read(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    if (reg != LINUART_DATA)
        return;
    if (s->ssr & ERRORS)
        f2mc8_assume(m, ASSUME_DATA_AFTER_ERROR);
    s->ssr &= (uint8_t)~RDRF;
    tell(m, u, s);
}

static void write_scr(f2mc8 *m, const struct use *u, struct state *s, uint8_t value)
{
    const uint8_t changed = s->scr ^ value;

    if ((changed & FORMAT) && (is_busy(s) || ((changed & CL) && (s->ssr & RDRF))))
        f2mc8_assume(m, ASSUME_DISTURBED);
    if (((changed & TXE) && s->sending) || ((changed & RXE) && s->place != 0 && !s->chained))
        f2mc8_assume(m, ASSUME_DISTURBED);
    s->scr = value & (uint8_t)~CRE;
    if (value & CRE)
        s->ssr &= (uint8_t)~ERRORS;
    if (!(value & TXE))
        s->sending = 0;
    if (changed & RXE) {
        await_edge(s);
        f2mc8_listen(m, u, LINUART_SIN, value & RXE);
    }
}

static void write_smr(f2mc8 *m, struct state *s, uint8_t value)
{
    if ((value & (REST | UPCL)) && is_busy(s))
        f2mc8_assume(m, ASSUME_DISTURBED);
    if (value & UPCL) {                /* p. 247 */
        s->ssr = (uint8_t)((s->ssr & ~(ERRORS | RDRF)) | TDRE);
        s->received = 0;
        s->sending = 0;
        await_edge(s);
    }
    if (value & (REST | UPCL)) {       /* p. 219 and 220 */
        load(&s->send, s->reload, edge_now(m));
        load(&s->receive, s->reload, edge_now(m));
        begin_bit(s);
    }
    s->soe = value & SOE;
}

static void write_reload(f2mc8 *m, struct state *s, uint16_t reload)
{
    const uint64_t last = f2mc8_next_edge(m, MCLK) - 1, now = edge_now(m);

    if (reload != s->reload && is_busy(s))
        f2mc8_assume(m, ASSUME_DISTURBED);
    set_reload(&s->send, s->reload, reload, last, now);
    if (s->place != 0)
        set_reload(&s->receive, s->reload, reload, last, now);
    s->reload = reload;
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);
    const bool level = sent_level(s), had_pin = s->soe;

    (void)w;
    switch (reg) {
    case LINUART_SCR:
        write_scr(m, u, s, value);
        break;
    case LINUART_SMR:
        write_smr(m, s, value);
        break;
    case LINUART_SSR:
        if (((s->ssr ^ value) & BDS) && (s->ssr & (RDRF | TDRE)) != TDRE)
            f2mc8_assume(m, ASSUME_DISTURBED);
        s->ssr = (s->ssr & SSR_FLAGS) | (value & (uint8_t)~SSR_FLAGS);
        break;
    case LINUART_DATA:
        if (!(s->ssr & TDRE))
            f2mc8_assume(m, ASSUME_DISTURBED);
        s->to_send = in_order(s, value) | (value & (uint8_t)(0xFFu << length_of(s->scr)));
        s->ssr &= (uint8_t)~TDRE;
        break;
    case LINUART_ESCR:                 /* unused in this mode, but for LBD they are kept: p. 235 */
        s->escr = value & (uint8_t)~LBD;
        return;
    case LINUART_BGR1:
        write_reload(m, s, (uint16_t)((value & BGR1_BITS) << 8 | (s->reload & 0xFF)));
        break;
    case LINUART_BGR0:
        write_reload(m, s, (uint16_t)((s->reload & 0xFF00) | value));
        break;
    default:                           /* ECCR: MS, SCDE and SSM are fixed at 0, p. 255 and 256 */
        return;
    }
    plan_sending(m, u, s, f2mc8_next_edge(m, MCLK));
    plan_receiving(m, u, s);
    tell(m, u, s);
    if (s->soe && !had_pin)            /* with a level: the line has no gap in between */
        f2mc8_claim_at(m, u, LINUART_SOT, sent_level(s) ? F2MC8_HIGH : F2MC8_LOW);
    else if (had_pin && !s->soe)
        f2mc8_claim(m, u, LINUART_SOT, false);
    else if (s->soe && sent_level(s) != level)
        show(m, u, sent_level(s));
}

/* ---- Time ---- */

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);
    const uint64_t edge = s->booked[slot];

    (void)due_ps;
    s->booked[slot] = NOTHING;
    if (slot == SEND)
        send(m, u, s, edge);
    else
        sample(m, u, s, edge);
}

/* Both counters count cycles, so with a new clock they come to the same edges at new times. */
static void clock_changed(f2mc8 *m, const struct use *u, uint32_t what)
{
    const struct state *s = f2mc8_state(m, u);
    uint32_t slot;

    if (!(what & CLOCK_RATE))
        return;
    for (slot = 0; slot < SLOTS_USED; slot++)
        if (s->booked[slot] != NOTHING)
            f2mc8_book(m, u, slot, f2mc8_edge_time(m, MCLK, s->booked[slot]));
}

const struct block f2mc8_linuart = {
    .name = "LIN-UART",
    .built = 1u << LINUART_SCR | 1u << LINUART_SMR | 1u << LINUART_SSR | 1u << LINUART_DATA |
             1u << LINUART_ESCR | 1u << LINUART_ECCR | 1u << LINUART_BGR1 | 1u << LINUART_BGR0,
    .state_size = sizeof(struct state),
    .slots = SLOTS_USED,
    .roles = LINUART_ROLES,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .read = read,
    .write = write,
    .event = event,
    .pin = pin,
    .clock = clock_changed,
};
