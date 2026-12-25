/*
 * Settings that a reset copies from flash, MN702-00009 p. 581-592: the main CR clock's trim,
 * and the bytes that choose the watchdog, which src/blocks/wdt.c looks at itself.
 */
#include "blocks.h"

#define CRTDA_ADDRESS 0xFFBBu
#define CRTH_ADDRESS  0xFFBCu
#define CRTL_ADDRESS  0xFFBDu
#define WDTH_ADDRESS  0xFFBEu
#define WDTL_ADDRESS  0xFFBFu
#define TRIM 0x1Fu                 /* the other bits read 0, and writing them has no effect */

/*
 * For an image without these bytes. The drawing on p. 590 has 4 MHz near this coarse value, and
 * from there both steps reach its ends. It was made with this CRTDA.
 */
#define COARSE_DEFAULT      0x14u
#define FINE_DEFAULT        0x10u
#define TEMPERATURE_DEFAULT 0x10u

struct state {
    uint8_t stored[2], trim[2];    /* CRTH and CRTL */
    uint8_t temperature;           /* CRTDA */
    uint8_t id[2];                 /* WDTH and WDTL */
};

static uint8_t trim_at(const f2mc8 *m, uint16_t addr, uint8_t without)
{
    uint8_t byte;

    return f2mc8_stored(m, addr, &byte) ? byte & TRIM : without;
}

/* p. 585 has every reset load them, p. 589 a hardware reset. */
static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    struct state *s = f2mc8_state(m, u);
    const uint8_t coarse = trim_at(m, CRTH_ADDRESS, COARSE_DEFAULT);
    const uint8_t fine = trim_at(m, CRTL_ADDRESS, FINE_DEFAULT);

    if (cause == F2MC8_RESET_SOFTWARE && (s->trim[0] != coarse || s->trim[1] != fine))
        f2mc8_assume(m, ASSUME_TRIM_STEP);
    s->stored[0] = s->trim[0] = coarse;
    s->stored[1] = s->trim[1] = fine;
    s->temperature = trim_at(m, CRTDA_ADDRESS, TEMPERATURE_DEFAULT);
    (void)f2mc8_stored(m, WDTH_ADDRESS, &s->id[0]);
    (void)f2mc8_stored(m, WDTL_ADDRESS, &s->id[1]);
}

/* A higher value makes the clock slower, p. 585-586. */
static int32_t steps(const struct state *s, uint32_t reg, uint8_t trim)
{
    return (int32_t)s->stored[reg - NVR_CRTH] - trim;
}

/*
 * The manual gives CRTDA's steps no size, so a change of it is refused. So is a trim for which
 * the size of the other steps makes no sense any more.
 */
static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t trim = access->value & TRIM;
    int32_t coarse = steps(s, NVR_CRTH, s->trim[0]), fine = steps(s, NVR_CRTL, s->trim[1]);

    if (access->kind != F2MC8_WRITE)
        return true;
    if (reg == NVR_CRTDA) {
        if (trim == s->temperature)
            return true;
        w->detail = trim != 0 ? trim : TRIM;
    } else if (reg == NVR_CRTH || reg == NVR_CRTL) {
        *(reg == NVR_CRTH ? &coarse : &fine) = steps(s, reg, trim);
        if (f2mc8_trimmed(m, coarse, fine) >= LOWEST_MAIN_CR)
            return true;
        w->detail = trim;
    } else {
        return true;                   /* WDTH and WDTL are read only */
    }
    w->reason = F2MC8_STOP_UNBUILT_MODE;
    return false;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)rmw;
    switch (reg) {
    case NVR_CRTH:
    case NVR_CRTL:
        return s->trim[reg - NVR_CRTH];
    case NVR_CRTDA:
        return s->temperature;
    default:
        return s->id[reg - NVR_WDTH];
    }
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    if (reg != NVR_CRTH && reg != NVR_CRTL)
        return;
    if (s->trim[reg - NVR_CRTH] == (value & TRIM))
        return;
    s->trim[reg - NVR_CRTH] = value & TRIM;
    f2mc8_assume(m, ASSUME_TRIM_STEP);
    f2mc8_trim_main_cr(m, steps(s, NVR_CRTH, s->trim[0]), steps(s, NVR_CRTL, s->trim[1]));
}

const struct block f2mc8_nvr = {
    .name = "stored settings",
    .built = 0x1F,
    .state_size = sizeof(struct state),
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .write = write,
};
