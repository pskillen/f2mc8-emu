/* The reset source register, MN702-00009 p. 67-69. */
#include "blocks.h"

#define EXTS 0x10u
#define WDTR 0x08u
#define PONR 0x04u
#define HWR  0x02u
#define SWR  0x01u

struct state {
    uint8_t causes;
};

/* p. 69. All but a power-on leave the other flags alone. */
static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    struct state *s = f2mc8_state(m, u);

    switch (cause) {
    case F2MC8_RESET_POWER_ON:
        s->causes = PONR | HWR | (f2mc8_undefined(m) & (EXTS | WDTR));
        break;
    case F2MC8_RESET_PIN:
        s->causes |= EXTS | HWR;
        break;
    case F2MC8_RESET_WATCHDOG:
        s->causes |= WDTR | HWR;
        break;
    default:
        s->causes |= SWR;
        break;
    }
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    (void)reg;
    (void)rmw;
    return s->causes;
}

/* Any access clears all flags. */
static void read(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg)
{
    struct state *s = f2mc8_state(m, u);

    (void)w;
    (void)reg;
    s->causes = 0;
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    (void)value;
    read(m, u, w, reg);
}

const struct block f2mc8_reset_source = {
    .name = "reset source",
    .built = 1u << RESET_RSRR,
    .state_size = sizeof(struct state),
    .reset = reset,
    .peek = peek,
    .read = read,
    .write = write,
};
