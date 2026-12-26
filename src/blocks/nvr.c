/*
 * Settings that a reset copies from flash, MN702-00009 p. 581-592: the main CR clock's trim,
 * and the bytes that choose the watchdog, which src/blocks/wdt.c looks at itself.
 */
#include "blocks.h"

#define WDTH_ADDRESS  0xFFBEu
#define WDTL_ADDRESS  0xFFBFu

struct state {
    uint8_t trim[2];               /* CRTH and CRTL */
    uint8_t temperature;           /* CRTDA */
    uint8_t id[2];                 /* WDTH and WDTL */
};

static uint8_t trim_at(const f2mc8 *m, uint16_t addr)
{
    uint8_t byte;

    (void)f2mc8_stored(m, addr, &byte);
    return byte & TRIM;
}

/* p. 585 has every reset load them, p. 589 a hardware reset. */
static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    struct state *s = f2mc8_state(m, u);
    const uint8_t coarse = trim_at(m, CRTH_ADDRESS);
    const uint8_t fine = trim_at(m, CRTL_ADDRESS);

    if (cause == F2MC8_RESET_SOFTWARE && (s->trim[0] != coarse || s->trim[1] != fine))
        f2mc8_assume(m, ASSUME_TRIM_STEP);
    s->trim[0] = coarse;
    s->trim[1] = fine;
    s->temperature = trim_at(m, CRTDA_ADDRESS);
    (void)f2mc8_stored(m, WDTH_ADDRESS, &s->id[0]);
    (void)f2mc8_stored(m, WDTL_ADDRESS, &s->id[1]);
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
    int32_t coarse = f2mc8_trim_steps(m, 0, s->trim[0]);
    int32_t fine = f2mc8_trim_steps(m, 1, s->trim[1]);

    if (access->kind != F2MC8_WRITE)
        return true;
    if (reg == NVR_CRTDA) {
        if (trim == s->temperature)
            return true;
        w->detail = trim != 0 ? trim : TRIM;
    } else if (reg == NVR_CRTH || reg == NVR_CRTL) {
        *(reg == NVR_CRTH ? &coarse : &fine) = f2mc8_trim_steps(m, reg - NVR_CRTH, trim);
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
    f2mc8_trim_main_cr(m, f2mc8_trim_steps(m, 0, s->trim[0]),
                       f2mc8_trim_steps(m, 1, s->trim[1]));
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
