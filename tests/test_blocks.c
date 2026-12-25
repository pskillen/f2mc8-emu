/*
 * The rules of src/machine.h for blocks, tried on every register of every chip that a
 * block has built, with every value. This test sees the inside of the library.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/blocks/blocks.h"

static uint32_t failures;

#define CHECK(ok, reg, value) \
    do { \
        if (!(ok) && failures++ < 20) \
            fprintf(stderr, "%s:%d: %s, %s, value %02x: %s\n", __FILE__, __LINE__, chip, \
                    (reg), (unsigned)(value), #ok); \
    } while (0)

static f2mc8 *made(const char *chip)
{
    f2mc8 *m;

    if (f2mc8_create(chip, 1, &m) != F2MC8_OK || f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL)) {
        fprintf(stderr, "no machine for %s\n", chip);
        exit(1);
    }
    return m;
}

static bool same(const f2mc8 *a, const f2mc8 *b)
{
    return memcmp(a, b, sizeof *a) == 0;
}

/* A refusal says what is wrong, and an answer of either kind leaves the machine alone. */
static bool admits(const char *chip, f2mc8 *m, struct work *w, uint16_t addr, int value)
{
    static f2mc8 before;
    const char *name = f2mc8_register_name(m, addr);
    bool yes;

    memset(w, 0, sizeof *w);
    before = *m;
    yes = value < 0 ? f2mc8_admit_read(m, w, addr, false)
                    : f2mc8_admit_write(m, w, addr, (uint8_t)value);
    CHECK(same(&before, m), name, value);
    if (yes) {
        CHECK(w->reason == F2MC8_STOP_NONE, name, value);
    } else if (w->reason == F2MC8_STOP_PIN_FLOATING) {
        CHECK(value < 0 && f2mc8_pin_name(m, w->detail)[0] == 'P', name, value);
    } else {
        CHECK(w->reason == F2MC8_STOP_UNBUILT_MODE || w->reason == F2MC8_STOP_RESERVED_SETTING,
              name, value);
        CHECK(w->detail != 0, name, value);
        CHECK(w->reason != F2MC8_STOP_UNBUILT_MODE || value < 0 || (w->detail & ~value) == 0,
              name, value);
    }
    return yes;
}

/*
 * Whatever a block keeps is in the machine and has no addresses in it: the same access to
 * a copy leaves another copy of the same.
 */
static void try_register(const char *chip, const f2mc8 *start, uint16_t addr)
{
    static f2mc8 one, two;
    const char *name = f2mc8_register_name(start, addr);
    struct work w;
    int value;

    for (value = 0; value <= 0xFF; value++) {
        one = two = *start;
        if (!admits(chip, &one, &w, addr, value))
            continue;
        f2mc8_write_special(&one, &w, addr, (uint8_t)value);
        f2mc8_write_special(&two, &w, addr, (uint8_t)value);
        CHECK(same(&one, &two), name, value);

        two = one;
        (void)f2mc8_peek_special(&one, addr, false);
        (void)f2mc8_peek_special(&one, addr, true);
        CHECK(same(&one, &two), name, value);
        if (admits(chip, &one, &w, addr, -1)) {
            CHECK(f2mc8_read_special(&one, &w, addr, false) ==
                  f2mc8_read_special(&two, &w, addr, false), name, value);
            CHECK(same(&one, &two), name, value);
        }
    }
}

/* ---- Several accesses in one step ---- */

/* Values that switch something on or off in many registers, and some small numbers. */
static const uint8_t values[] = {
    0x00, 0x01, 0x02, 0x05, 0x10, 0x40, 0x80, 0x83, 0x88, 0x90, 0xC3, 0xFF,
};
#define VALUES (sizeof values)

/* All of a machine but its log, which log_count speaks for. */
static void copy(f2mc8 *to, const f2mc8 *from)
{
    memcpy(to, from, offsetof(f2mc8, log));
}

static bool alike(const f2mc8 *a, const f2mc8 *b)
{
    return memcmp(a, b, offsetof(f2mc8, log)) == 0;
}

static bool is_built(const f2mc8 *m, uint32_t slot)
{
    const struct io_register *reg = &m->chip->registers[slot];

    return reg->name != NULL && m->chip->uses[reg->use].block->admit != NULL &&
           (m->chip->uses[reg->use].block->built >> reg->reg & 1);
}

/* Some state that a program could have left, with what its events have done since. */
static void stir(f2mc8 *m, uint32_t *random)
{
    int i;

    for (i = 0; i < 400; i++) {
        const uint32_t r = *random = *random * 1664525u + 1013904223u;
        const uint32_t slot = r >> 8 & 0xFF;
        /* Any byte in half of the cases, as no short list has every mode of a block. */
        const uint8_t value = r >> 31 ? (uint8_t)(r >> 16) : values[(r >> 16) % VALUES];
        struct work w;

        memset(&w, 0, sizeof w);
        if (is_built(m, slot) &&
            f2mc8_admit_write(m, &w, (uint16_t)SLOT_ADDRESS(slot), value))
            f2mc8_write_special(m, &w, (uint16_t)SLOT_ADDRESS(slot), value);
        if (i < 200 && i % 8 == 0 && m->next_due != NEVER)
            f2mc8_doze(m, &w, NEVER, UINT64_MAX);      /* to the next one */
        m->reset_asked = NO_RESET;     /* it would keep all later events back */
    }
}

/*
 * Two writes in one step, as a word store or a push makes them. The second is judged as
 * if the first had been made, and neither of them has been until both are allowed.
 */
static void try_pair(const char *chip, const f2mc8 *start, uint16_t first, uint16_t second)
{
    static f2mc8 one, two;
    const char *name = f2mc8_register_name(start, second);
    size_t i, k;

    copy(&one, start);
    for (i = 0; i < VALUES; i++) {
        struct work w;
        bool may;

        memset(&w, 0, sizeof w);
        if (!f2mc8_admit_write(&one, &w, first, values[i]))
            continue;
        copy(&two, start);
        f2mc8_write_special(&two, &w, first, values[i]);
        for (k = 0; k < VALUES; k++) {
            struct work alone, both;

            memset(&alone, 0, sizeof alone);
            memset(&both, 0, sizeof both);
            may = f2mc8_admit_write(&two, &alone, second, values[k]);
            CHECK(f2mc8_admit_write(&one, &both, first, values[i]), name, values[i]);
            CHECK(f2mc8_admit_write(&one, &both, second, values[k]) == may, name, values[k]);
            CHECK(both.reason == alone.reason && both.detail == alone.detail, name, values[k]);
            if (may) {
                static f2mc8 three;

                copy(&three, &two);
                f2mc8_write_special(&three, &alone, second, values[k]);
            }
        }
        CHECK(alike(&one, start), name, values[i]);
    }
}

static void try_pairs(const char *chip, f2mc8 *m)
{
    static f2mc8 start;
    uint32_t random = 41, requested = 0, slot, n;

    for (n = 0; n < 6; n++) {
        copy(&start, m);
        if (n > 0)
            stir(&start, &random);
        requested += start.requests != 0;
        for (slot = 0; slot + 1 < REGISTERS; slot++) {
            const uint16_t addr = (uint16_t)SLOT_ADDRESS(slot);

            if (SLOT(addr + 1u) != slot + 1 || !is_built(m, slot) || !is_built(m, slot + 1))
                continue;
            try_pair(chip, &start, addr, (uint16_t)(addr + 1));
            try_pair(chip, &start, (uint16_t)(addr + 1), addr);
        }
    }
    /* A flag that is up is what a write can clear too early. */
    CHECK(strcmp(chip, "test") != 0 || requested > 1, "requests", requested);
}

/*
 * Events come between admit's yes and the write. They must leave everything allowed that
 * was, also what a bit instruction then makes of the register's new content.
 */
static void try_events(const char *chip, f2mc8 *m)
{
    static f2mc8 before, after;
    uint32_t random = 43, happened = 0, n;

    for (n = 0; n < 200; n++) {
        struct work w;
        uint32_t slot, i;

        copy(&before, m);
        stir(&before, &random);
        if (before.next_due == NEVER)
            continue;
        copy(&after, &before);
        memset(&w, 0, sizeof w);
        while (after.time_ps < before.next_due)
            f2mc8_doze(&after, &w, NEVER, UINT64_MAX);
        happened++;
        for (slot = 0; slot < REGISTERS; slot++) {
            const uint16_t addr = (uint16_t)SLOT_ADDRESS(slot);
            const char *name = f2mc8_register_name(m, addr);

            if (!is_built(m, slot))
                continue;
            for (i = 0; i < 0x100 + 16; i++) {
                const uint8_t bit = (uint8_t)(1u << (i & 7));
                uint8_t old = (uint8_t)i, new = (uint8_t)i;
                struct work one, two;

                if (i >= 0x100) {
                    old = f2mc8_peek_special(&before, addr, true);
                    new = f2mc8_peek_special(&after, addr, true);
                    old = i & 8 ? old | bit : (uint8_t)(old & ~bit);
                    new = i & 8 ? new | bit : (uint8_t)(new & ~bit);
                }
                memset(&one, 0, sizeof one);
                memset(&two, 0, sizeof two);
                CHECK(!f2mc8_admit_write(&before, &one, addr, old) ||
                      f2mc8_admit_write(&after, &two, addr, new), name, old);
            }
        }
    }
    CHECK(strcmp(chip, "test") != 0 || happened > 100, "events", happened);
}

/* Every service that changes something, asked for in a rehearsal: nothing happens. */
static void try_services(const char *chip, f2mc8 *m)
{
    static f2mc8 one, before;
    const struct use *use = m->chip->uses;

    while (use->block->slots == 0)
        use++;
    copy(&one, m);
    f2mc8_book(&one, use, 0, one.time_ps + 1000000);
    copy(&before, &one);
#define NOTHING(call) \
    do { \
        one.rehearsal = true; \
        call; \
        one.rehearsal = false; \
        CHECK(alike(&one, &before), #call, 0); \
        copy(&one, &before); \
    } while (0)
    NOTHING(f2mc8_book(&one, use, 1, one.time_ps + 10));
    NOTHING(f2mc8_cancel(&one, use, 0));
    NOTHING(f2mc8_request(&one, use, 0, true));
    NOTHING(f2mc8_set_level(&one, 2, 1));
    NOTHING(f2mc8_ask_reset(&one, F2MC8_RESET_WATCHDOG));
    NOTHING(f2mc8_sleep(&one));
    NOTHING(f2mc8_drive(&one, 0, 1, 2));
    NOTHING(f2mc8_pull_up(&one, 0, 1));
    NOTHING(f2mc8_claim(&one, use, 0, true));
    NOTHING(f2mc8_drive_pin(&one, use, 0, F2MC8_HIGH));
    NOTHING(f2mc8_listen(&one, use, TEST_PIN_IN, true));
    NOTHING(f2mc8_sample(&one, use, TEST_PIN_IN));
#undef NOTHING
}

/* ---- A chip ---- */

/* A power-on sets every byte of the state, whatever was there. */
static void try_reset(const char *chip, const f2mc8 *start, const struct use *use)
{
    static f2mc8 one, two;

    one = two = *start;
    memset(f2mc8_state(&one, use), 0xAA, use->block->state_size);
    memset(f2mc8_state(&two, use), 0x55, use->block->state_size);
    use->block->reset(&one, use, F2MC8_RESET_POWER_ON);
    use->block->reset(&two, use, F2MC8_RESET_POWER_ON);
    CHECK(same(&one, &two), use->block->name, 0);
}

static void try_chip(const char *chip)
{
    f2mc8 *m = made(chip);
    uint32_t used = 0, slot, n;

    for (n = 0; n < m->chip->use_count; n++) {
        const struct use *use = &m->chip->uses[n];
        const struct block *block = use->block;
        uint32_t role, other;

        CHECK(m->state_at[n] % 8 == 0 && m->state_at[n] >= used, block->name, n);
        used = m->state_at[n] + block->state_size;
        CHECK(block->slots <= SLOTS && (block->slots == 0 || block->event != NULL), block->name, n);
        CHECK(block->roles == 0 || use->pins != NULL, block->name, n);
        for (role = 0; use->pins != NULL && role < block->roles; role++) {
            CHECK(f2mc8_pin_name(m, use->pins[role])[0] == 'P', block->name, role);
            for (other = 0; other < role; other++)
                CHECK(use->pins[role] != use->pins[other], block->name, role);
        }
        CHECK(block->built == 0 || block->peek != NULL, block->name, n);
        CHECK(block->state_size == 0 || block->reset != NULL, block->name, n);
        if (block->reset != NULL)
            try_reset(chip, m, use);
    }
    CHECK(used <= sizeof m->arena && m->chip->use_count <= USES, "all blocks", 0);

    for (slot = 0; slot < REGISTERS; slot++) {
        const struct io_register *reg = &m->chip->registers[slot];

        if (reg->name == NULL)
            continue;
        CHECK(reg->use < m->chip->use_count, reg->name, 0);
        if (m->chip->uses[reg->use].block->built >> reg->reg & 1) {
            struct work w;

            /* Where a block may be read at all, a reset gives the value in the table. */
            if (admits(chip, m, &w, (uint16_t)SLOT_ADDRESS(slot), -1))
                CHECK(f2mc8_peek_special(m, (uint16_t)SLOT_ADDRESS(slot), false) == reg->reset,
                      reg->name, reg->reset);
            try_register(chip, m, (uint16_t)SLOT_ADDRESS(slot));
        }
    }
    try_pairs(chip, m);
    try_events(chip, m);
    if (strcmp(chip, "test") == 0)
        try_services(chip, m);
    f2mc8_destroy(m);
}

int main(void)
{
    try_chip("mb95f636k");
    try_chip("mb95f632h");
    try_chip("test");
    if (failures != 0) {
        fprintf(stderr, "test_blocks: %u failures\n", (unsigned)failures);
        return 1;
    }
    puts("test_blocks: ok");
    return 0;
}
