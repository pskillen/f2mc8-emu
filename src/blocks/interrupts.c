/* The interrupt level registers, MN702-00009 p. 73-74: four levels in each. */
#include "blocks.h"

#define COUNT 6u

struct levels {
    uint8_t registers[COUNT];
};

static void put(f2mc8 *m, struct levels *s, uint32_t reg, uint8_t value)
{
    uint32_t i;

    s->registers[reg] = value;
    for (i = 0; i < 4; i++)
        f2mc8_set_level(m, 4 * reg + i, value >> 2 * i & 3);
}

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    uint32_t reg;

    (void)cause;
    for (reg = 0; reg < COUNT; reg++)
        put(m, f2mc8_state(m, u), reg, 0xFF);
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct levels *s = f2mc8_state(m, u);

    (void)rmw;
    return s->registers[reg];
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    (void)w;
    put(m, f2mc8_state(m, u), reg, value);
}

const struct block f2mc8_interrupts = {
    .name = "interrupt levels",
    .built = (1u << COUNT) - 1,
    .state_size = sizeof(struct levels),
    .reset = reset,
    .peek = peek,
    .write = write,
};
