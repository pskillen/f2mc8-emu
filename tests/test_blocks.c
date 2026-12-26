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

/* With a crystal, so that nothing is refused for want of one. */
static f2mc8 *made(const char *chip)
{
    f2mc8 *m;

    if (f2mc8_create(chip, 1, &m) != F2MC8_OK ||
        f2mc8_set_option(m, F2MC8_OPT_CRYSTAL_HZ, 4000000) != F2MC8_OK ||
        f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL)) {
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
        /* Bits that were written, or a whole field if all of it was written as 0. */
        CHECK(w->reason != F2MC8_STOP_UNBUILT_MODE || value < 0 || (w->detail & ~value) == 0 ||
              (w->detail & value) == 0, name, value);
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

/* Everything that was allowed before is so after, also what a bit instruction then makes. */
static void still_allows(const char *chip, f2mc8 *before, f2mc8 *after)
{
    uint32_t slot, i;

    for (slot = 0; slot < REGISTERS; slot++) {
        const uint16_t addr = (uint16_t)SLOT_ADDRESS(slot);
        const char *name = f2mc8_register_name(before, addr);

        if (!is_built(before, slot))
            continue;
        for (i = 0; i < 0x100 + 16; i++) {
            const uint8_t bit = (uint8_t)(1u << (i & 7));
            uint8_t old = (uint8_t)i, new = (uint8_t)i;
            struct work one, two;

            if (i >= 0x100) {
                old = f2mc8_peek_special(before, addr, true);
                new = f2mc8_peek_special(after, addr, true);
                old = i & 8 ? old | bit : (uint8_t)(old & ~bit);
                new = i & 8 ? new | bit : (uint8_t)(new & ~bit);
            }
            memset(&one, 0, sizeof one);
            memset(&two, 0, sizeof two);
            CHECK(!f2mc8_admit_write(before, &one, addr, old) ||
                  f2mc8_admit_write(after, &two, addr, new), name, old);
        }
    }
}

/* A block that hears of a pin moves none, however it would do that: src/machine.h. */
static void try_hook(const char *chip, const f2mc8 *before, uint32_t n, uint32_t pin)
{
    static f2mc8 after;
    const struct use *use = &before->chip->uses[n];
    uint32_t role = 0, level;

    while (use->pins[role] != pin)
        role++;
    for (level = F2MC8_LOW; level <= F2MC8_FLOATING; level++) {
        const struct pins *is = &after.pins, *was = &before->pins;

        if (level == F2MC8_RELEASED)
            continue;
        copy(&after, before);
        after.event_ps = after.time_ps;
        use->block->pin(&after, use, role, level, after.time_ps);
        CHECK(memcmp(is, was, offsetof(struct pins, board_low)) == 0, use->block->name, level);
        CHECK(memcmp(is->claimants, was->claimants, sizeof is->claimants) == 0,
              use->block->name, level);
    }
}

/*
 * Events, and changes of a pin that a block listens to, come between admit's yes and the
 * write. They must leave everything allowed that was.
 */
static void try_events(const char *chip, f2mc8 *m)
{
    static f2mc8 before, after;
    uint32_t random = 43, happened = 0, moved = 0, n, pin, level, use;

    for (n = 0; n < 200; n++) {
        struct work w;

        copy(&before, m);
        stir(&before, &random);
        memset(&w, 0, sizeof w);
        if (before.next_due != NEVER) {
            copy(&after, &before);
            while (after.time_ps < before.next_due)
                f2mc8_doze(&after, &w, NEVER, UINT64_MAX);
            happened++;
            still_allows(chip, &before, &after);
        }
        for (pin = 0; pin < PINS; pin++) {
            const uint32_t is = before.pins.level[pin];

            if (before.pins.listeners[pin] == 0)
                continue;
            for (use = 0; use < m->chip->use_count; use++)
                if (before.pins.listeners[pin] >> use & 1)
                    try_hook(chip, &before, use, pin);
            for (level = F2MC8_LOW; level <= F2MC8_RELEASED; level++) {
                copy(&after, &before);
                /* Inside a cycle, before whatever is due at its end. */
                f2mc8_pin_drive(&after, pin, level, after.time_ps + 1);
                f2mc8_doze(&after, &w, after.time_ps + 1, UINT64_MAX);
                if (after.pins.level[pin] == is)
                    continue;
                moved++;
                still_allows(chip, &before, &after);
            }
        }
    }
    CHECK(strcmp(chip, "test") != 0 || happened > 100, "events", happened);
    CHECK(strcmp(chip, "test") != 0 || moved > 50, "pins", moved);
}

/* Every service that changes something, asked for in a rehearsal: nothing happens. */
static void try_services(const char *chip, f2mc8 *m)
{
    static f2mc8 one, before;
    const struct use *use = m->chip->uses;
    uint32_t level;

    while (use->block != &f2mc8_test)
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
    NOTHING(f2mc8_give_crystal_pins(&one, true));
    NOTHING(f2mc8_need_crystal(&one, true));
    NOTHING(f2mc8_drive(&one, 0, 1, 2));
    NOTHING(f2mc8_pull_up(&one, 0, 1));
    NOTHING(f2mc8_close_inputs(&one, 0, 1));
    NOTHING(f2mc8_claim(&one, use, 0, true));
    NOTHING(f2mc8_claim_at(&one, use, 0, F2MC8_HIGH));
    NOTHING(f2mc8_drive_pin(&one, use, 0, F2MC8_HIGH));
    NOTHING(f2mc8_listen(&one, use, TEST_PIN_IN, true));
    NOTHING(f2mc8_sample(&one, use, TEST_PIN_IN));

    /* What a listener begins with is what it would be told, and the same in a rehearsal. */
    for (level = 0; level < 5; level++) {
        static const uint8_t wanted[] = {F2MC8_LOW, F2MC8_HIGH, F2MC8_FLOATING, F2MC8_FLOATING,
                                         F2MC8_LOW};
        const uint32_t pin = use->pins[TEST_PIN_IN], port = pin / 8;
        const uint8_t bit = (uint8_t)(1u << pin % 8);

        /* Low, high, floating, in conflict; and high with the input switched off. */
        one.pins.closed[port] = 0;
        one.pins.pull_up[port] = one.pins.board_up[port] = one.pins.board_down[port] = 0;
        one.pins.board_low[port] = level == 0 || level == 3 ? bit : 0;
        one.pins.board_high[port] = level == 1 || level >= 3 ? bit : 0;
        one.pins.low[port] = 0;
        one.pins.high[port] = level == 3 ? bit : 0;
        one.pins.wired[pin] = (uint8_t)pin;
        one.pins.on_wires[port] = 0;
        one.pins.attended[port] = 0;
        one.pins.listeners[pin] = 0;
        one.pins.closed[port] = level == 4 ? bit : 0;
        one.rehearsal = true;
        CHECK(f2mc8_listen(&one, use, TEST_PIN_IN, true) == wanted[level], "listen", level);
        one.rehearsal = false;
        CHECK(f2mc8_listen(&one, use, TEST_PIN_IN, true) == wanted[level], "listen", level + 10);
        copy(&one, &before);
    }

    /* This one only answers, and the same in a rehearsal. */
    f2mc8_claim(&one, use, TEST_PIN_0 + 1, true);
    f2mc8_claim(&one, use, TEST_PIN_OUT, true);
    copy(&before, &one);
    CHECK(f2mc8_claimed(&one, use->pins[TEST_PIN_0] / 8) == 0x02, "claimed", 0);
    CHECK(f2mc8_claimed(&one, use->pins[TEST_PIN_OUT] / 8) == 0x80, "claimed", 1);
    one.rehearsal = true;
    CHECK(f2mc8_claimed(&one, use->pins[TEST_PIN_0] / 8) == 0x02, "claimed", 2);
    one.rehearsal = false;
    CHECK(alike(&one, &before), "claimed", 3);
#undef NOTHING
}

/*
 * A write of SYSC that takes the crystal's pins away, before and after the wait for the
 * crystal is over: main clock mode can be only selected when admit is asked, and run when the
 * write is made.
 */
static void try_crystal(const char *chip, const f2mc8 *start)
{
    static f2mc8 before, after;
    const uint16_t sycc = 0x0007, sysc = 0x0FE8;
    struct work w;

    memset(&w, 0, sizeof w);
    copy(&before, start);
    f2mc8_write_special(&before, &w, sysc, 0x83);
    f2mc8_write_special(&before, &w, sycc, 0x08);
    CHECK(before.crystal_pins && before.crystal_needed, "SYCC", 8);
    copy(&after, &before);
    /* Longer than the wait: nothing else that is due then changes what is allowed. */
    while (after.time_ps < before.time_ps + 5000000000u)
        f2mc8_doze(&after, &w, before.time_ps + 5000000000u, UINT64_MAX);
    CHECK(after.clocks.source == SOURCE_MAIN, "SYCC", 8);
    still_allows(chip, &before, &after);
    CHECK(!f2mc8_admit_write(&before, &w, sysc, 0xC3), "SYSC", 0xC3);
}

/*
 * A log without room holds back the end of a reset output, as it does with any event. So this
 * is a machine whose reset pin is low, and a snapshot of it goes on as the machine does.
 */
static void try_reset_output(const char *chip, const f2mc8 *start)
{
    static f2mc8 one, two;
    static f2mc8_log_entry out[LOG_SIZE];
    static uint8_t image[sizeof(f2mc8) + 256];
    f2mc8_run_args args = {.size = sizeof args, .until_ps = 1};
    f2mc8_stop stop = {.size = sizeof stop};
    f2mc8 *const both[] = {&one, &two};
    uint32_t pf2, level = F2MC8_RELEASED, i;
    size_t taken;

    one = *start;
    two = *start;
    CHECK(f2mc8_pin_find(&one, "PF2", &pf2) == F2MC8_OK, "PF2", 0);
    f2mc8_pin_record(&one, pf2, 1);
    f2mc8_pin_pull(&one, pf2, F2MC8_HIGH, 0);
    one.log_count = LOG_SIZE - LOG_EVENT;
    CHECK(f2mc8_reset(&one, F2MC8_RESET_POWER_ON, NULL, NULL) == F2MC8_OK, "PF2", 0);
    CHECK(one.log_count == LOG_SIZE - LOG_EVENT + 1, "PF2", 1);
    f2mc8_pin_output(&one, pf2, &level);
    CHECK(level == F2MC8_LOW, "PF2", level);
    f2mc8_pin_level(&one, pf2, &level);
    CHECK(level == F2MC8_LOW, "PF2", level);

    CHECK(f2mc8_snapshot_size() <= sizeof image, "snapshot", 0);
    CHECK(f2mc8_snapshot(&one, image, sizeof image) == F2MC8_OK, "snapshot", 1);
    CHECK(f2mc8_restore(&two, image, f2mc8_snapshot_size()) == F2MC8_OK, "snapshot", 2);
    CHECK(same(&one, &two), "snapshot", 3);
    for (i = 0; i < 2; i++) {
        f2mc8 *m = both[i];

        f2mc8_log_take(m, out, sizeof out[0], LOG_SIZE, &taken);
        CHECK(out[taken - 1].id == pf2 && out[taken - 1].value == F2MC8_LOW, "PF2", 2);
        CHECK(f2mc8_idle(m, &args, &stop) == F2MC8_OK, "PF2", 3);
        f2mc8_pin_level(m, pf2, &level);
        CHECK(level == F2MC8_HIGH && m->log_count == 1, "PF2", level);
        f2mc8_log_take(m, out, sizeof out[0], LOG_SIZE, &taken);
        /* Its time is the end of the waits, 7 cycles ago. */
        CHECK(out[0].value == F2MC8_RELEASED && out[0].time_ps == m->time_ps - 7 * m->whole,
              "PF2", 4);
    }
    CHECK(same(&one, &two), "PF2", 5);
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
                CHECK((f2mc8_peek_special(m, (uint16_t)SLOT_ADDRESS(slot), false) &
                       (uint8_t)~reg->unknown) == reg->reset, reg->name, reg->reset);
            try_register(chip, m, (uint16_t)SLOT_ADDRESS(slot));
        }
    }
    try_pairs(chip, m);
    try_events(chip, m);
    if (strcmp(chip, "test") == 0) {
        try_services(chip, m);
    } else {
        try_crystal(chip, m);
        try_reset_output(chip, m);
    }
    f2mc8_destroy(m);
}

/* The tables of src/chips/mb95630h.c for pins and requests, against a list of their own. */
static void try_pin_table(void)
{
    /* 002-04627 p. 8-11. O: open drain, U: it has a pull-up. */
    static const char *const list[] = {
        "PG2 U", "PG1 U", "P67 U", "P66 U", "P65 U", "P64 U",                       /* p. 8 */
        "P63 U", "P62 U", "P61 O", "P60 O", "P00 U", "P01 U",                       /* p. 9 */
        "P02 U", "P03 U", "P04 U", "P05 U", "P06 U", "P07 U", "P10 U",              /* p. 10 */
        "P11 U", "P12 O", "P13 U", "P14 U", "P15 U", "P16 U", "P17 U", "PF2 O",     /* p. 11 */
        "PF0 -", "PF1 -",
    };
    /* Request lines: p. 56. Pins by role: p. 9 (TO1x), 10 (TO0x, SOT, SIN) and 11 (UI0, UO0). */
    static const struct {
        const char *block;
        uint8_t requests[LINES];
        const char *pins[2];
    } blocks[] = {
        {"time-base timer", {19, NO_LINE}, {NULL, NULL}},
        {"composite timer", {5, 6}, {"P05", "P06"}},        /* channel 0: lower, upper */
        {"composite timer", {22, 14}, {"P62", "P63"}},      /* channel 1 */
        {"LIN-UART", {7, 8}, {"P04", "P03"}},               /* reception, transmission */
        {"UART/SIO", {4, NO_LINE}, {"P16", "P15"}},
        {"flash", {23, NO_LINE}, {NULL, NULL}},
    };
    const char *chip = "mb95f636k";
    f2mc8 *m = made(chip);
    uint32_t found = 0, pin, n, i;

    for (i = 0; i < sizeof list / sizeof list[0]; i++) {
        char name[4] = {0};

        memcpy(name, list[i], 3);
        CHECK(f2mc8_pin_find(m, name, &pin) == F2MC8_OK, name, i);
        CHECK((m->chip->ports[pin / 8].open_drain >> pin % 8 & 1) == (list[i][4] == 'O'), name, i);
        CHECK((m->chip->ports[pin / 8].pull_up >> pin % 8 & 1) == (list[i][4] == 'U'), name, i);
    }
    for (pin = 0; pin < PINS; pin++)
        found += m->pins.names[pin][0] != 0;
    CHECK(found == i, "pins", found);

    for (n = 0, i = 0; n < m->chip->use_count; n++) {
        const struct use *use = &m->chip->uses[n];
        uint32_t role;

        if (use->requests[0] == NO_LINE && use->requests[1] == NO_LINE && use->pins == NULL)
            continue;
        if (i == sizeof blocks / sizeof blocks[0] || strcmp(use->block->name, blocks[i].block)) {
            CHECK(false, use->block->name, n);
            break;
        }
        CHECK(memcmp(use->requests, blocks[i].requests, LINES) == 0, use->block->name, n);
        CHECK(use->block->roles == (blocks[i].pins[0] == NULL ? 0 : 2), use->block->name, n);
        for (role = 0; role < use->block->roles; role++)
            CHECK(strcmp(f2mc8_pin_name(m, use->pins[role]), blocks[i].pins[role]) == 0,
                  use->block->name, role);
        i++;
    }
    CHECK(i == sizeof blocks / sizeof blocks[0], "blocks", i);
    f2mc8_destroy(m);
}

static void wait_cycles(f2mc8 *m, uint32_t cycles)
{
    f2mc8_run_args args;
    f2mc8_stop stop;

    memset(&args, 0, sizeof args);
    args.max_cycles = cycles;
    args.size = sizeof args;
    stop.size = sizeof stop;
    if (f2mc8_idle(m, &args, &stop) != F2MC8_OK || stop.reason != F2MC8_STOP_CYCLES)
        exit(1);
}

struct input {
    const char *block;
    uint32_t pin;
    uint16_t data;                     /* PDR0 and PDR1 */
    bool is_analogue;
    struct {
        uint16_t reg;
        uint8_t value;
    } setup[3];                        /* 8 bits, and 8 cycles to a bit */
    uint16_t control;                  /* SCR and SMC20 */
    uint8_t enabled, disabled;         /* RXE there */
    uint16_t status;                   /* SSR and SSR0 */
    uint8_t received;                  /* RDRF there */
    uint16_t byte;                     /* RDR and RDR0 */
};

/*
 * What a serial port makes of eight bits of one level, or -1 if no byte comes in. Its registers
 * say it all. The pin is left with that level.
 */
static int32_t received_level(f2mc8 *m, struct work *w, const struct input *in, uint32_t high,
                              bool enabled)
{
    int32_t data;
    uint32_t n;

    f2mc8_pin_drive(m, in->pin, F2MC8_HIGH, 0);
    for (n = 0; n < 3; n++)
        f2mc8_write_special(m, w, in->setup[n].reg, in->setup[n].value);
    f2mc8_write_special(m, w, in->control, enabled ? in->enabled : in->disabled);
    wait_cycles(m, 8);
    f2mc8_pin_drive(m, in->pin, F2MC8_LOW, 0);
    wait_cycles(m, 8);
    f2mc8_pin_drive(m, in->pin, high ? F2MC8_HIGH : F2MC8_LOW, 0);
    wait_cycles(m, 64);
    f2mc8_pin_drive(m, in->pin, F2MC8_HIGH, 0);
    wait_cycles(m, 8);
    data = f2mc8_read_special(m, w, in->status, false) & in->received
               ? f2mc8_read_special(m, w, in->byte, false) : -1;
    f2mc8_write_special(m, w, in->control, in->disabled);
    f2mc8_pin_drive(m, in->pin, high ? F2MC8_HIGH : F2MC8_LOW, 0);
    return data;
}

/*
 * The inputs of the two serial ports, P04 and P16, by what their blocks receive. A program can
 * read them through the port meanwhile, MN702-00009 p. 84. P04 is an analogue input as well, so
 * both need its bit of AIDRL: without it the line is low for ever, and no start bit comes. P16
 * isn't. No direction bit is needed.
 */
static void try_serial_inputs(void)
{
    static const struct input inputs[] = {
        {"LIN-UART", 4, 0x0000, true, {{0x0FBC, 0}, {0x0FBD, 7}, {0x0051, 0}},
         0x0050, 0x12, 0x10, 0x0052, 0x10, 0x0053},
        {"UART/SIO", 8 + 6, 0x0002, false, {{0x0056, 0x0C}, {0x0FBF, 2}, {0x0FBE, 0x04}},
         0x0057, 0x30, 0x20, 0x0058, 0x04, 0x005A},
    };
    const char *chip = "mb95f636k";
    uint32_t i, n, round;

    for (i = 0; i < 2; i++) {
        f2mc8 *m = made(chip);
        const uint8_t bit = (uint8_t)(1u << inputs[i].pin % 8);

        for (n = 0; n < 8; n++)
            f2mc8_pin_drive(m, inputs[i].pin / 8 * 8 + n, F2MC8_LOW, 0);
        for (round = 0; round < 8; round++) {
            const uint32_t high = round & 1, on = round >> 1 & 1, enabled = round >> 2;
            const bool open = on || !inputs[i].is_analogue;
            struct work w;

            memset(&w, 0, sizeof w);
            f2mc8_write_special(m, &w, 0x0FC3, on ? bit : 0);                /* AIDRL */
            CHECK(received_level(m, &w, &inputs[i], high, enabled) ==
                  (enabled && open ? (int32_t)high * 0xFF : -1), inputs[i].block, round);
            CHECK(f2mc8_admit_read(m, &w, inputs[i].data, false), inputs[i].block, round);
            CHECK(f2mc8_read_special(m, &w, inputs[i].data, false) == (high && open ? bit : 0),
                  inputs[i].block, round);
        }
        f2mc8_destroy(m);
    }
}

/* ---- The LIN-UART ---- */

static void put_in(f2mc8 *m, uint16_t addr, uint8_t value)
{
    struct work w;

    memset(&w, 0, sizeof w);
    if (!f2mc8_admit_write(m, &w, addr, value))
        exit(1);
    f2mc8_write_special(m, &w, addr, value);
}

static void pass_time(f2mc8 *m, uint64_t cycles)
{
    const uint64_t last = m->ticks + cycles;
    struct work w;

    memset(&w, 0, sizeof w);
    while (m->ticks < last)
        f2mc8_doze(m, &w, NEVER, last - m->ticks);
}

/*
 * All values of all its registers in every state that it can be in, alone, in pairs and with an
 * event in between: from a chip at rest none of this has anything to disturb.
 */
static void try_linuart_states(void)
{
    enum { SCR = 0x50, SMR = 0x51, SSR = 0x52, DATA = 0x53, BGR1 = 0xFBC, BGR0 = 0xFBD };
    enum { SIN = 4, BIT_TIME = 32 };
    static const struct {
        const char *what;
        uint8_t scr;
        uint8_t bytes;                 /* written to be sent, right after each other's start */
        uint8_t low;                   /* SIN goes low now, */
        uint16_t cycles;               /* so long ago */
        uint8_t ssr;                   /* what comes of it, of the flags */
    } states[] = {
        {"disabled", 0x10, 0, 0, 5, 0x08},
        {"waiting", 0x13, 0, 0, 5, 0x08},
        {"held back", 0x10, 1, 0, 5, 0x00},
        {"to be sent", 0x13, 1, 0, 5, 0x00},
        {"sending", 0x13, 1, 0, 3 * BIT_TIME, 0x08},
        {"sending two", 0xF3, 2, 0, 3 * BIT_TIME, 0x00},
        {"start bit", 0x12, 0, 1, BIT_TIME / 2, 0x08},
        {"receiving", 0x93, 1, 1, 5 * BIT_TIME, 0x08},
        {"framing error", 0x12, 0, 1, 9 * BIT_TIME + 25, 0x38},
        {"two of them", 0x32, 0, 1, 25 * BIT_TIME, 0x78},
    };
    const char *chip = "mb95f636k";
    f2mc8 *m = made(chip);
    static f2mc8 start, after;
    uint32_t i, n;

    for (i = 0; i < sizeof states / sizeof states[0]; i++) {
        struct work w;

        copy(&start, m);
        f2mc8_pin_drive(&start, SIN, F2MC8_HIGH, 0);
        put_in(&start, 0x0FC3, 1u << SIN);                 /* AIDRL */
        put_in(&start, BGR0, BIT_TIME - 1);
        put_in(&start, SMR, 0x01);
        put_in(&start, SCR, states[i].scr);
        put_in(&start, SSR, 0x03);
        if (states[i].low)
            f2mc8_pin_drive(&start, SIN, F2MC8_LOW, 0);
        for (n = 0; n < states[i].bytes; n++) {
            put_in(&start, DATA, 0x55);
            if (n + 1u < states[i].bytes)
                pass_time(&start, BIT_TIME);
        }
        pass_time(&start, states[i].cycles);
        CHECK((f2mc8_peek_special(&start, SSR, false) & 0xF8) == states[i].ssr, states[i].what,
              f2mc8_peek_special(&start, SSR, false));
        for (n = SCR; n <= SCR + 5; n++)
            try_register(chip, &start, (uint16_t)n);
        try_register(chip, &start, BGR1);
        try_register(chip, &start, BGR0);
        for (n = SCR; n < SCR + 5; n++) {
            try_pair(chip, &start, (uint16_t)n, (uint16_t)(n + 1));
            try_pair(chip, &start, (uint16_t)(n + 1), (uint16_t)n);
        }
        try_pair(chip, &start, BGR1, BGR0);
        try_pair(chip, &start, BGR0, BGR1);
        for (n = 0, copy(&after, &start); n < 30 && after.next_due != NEVER; n++) {
            memset(&w, 0, sizeof w);
            f2mc8_doze(&after, &w, NEVER, UINT64_MAX);
            still_allows(chip, &start, &after);
        }
    }
    f2mc8_destroy(m);
}

/* ---- Snapshots ---- */

static uint32_t next(uint32_t *random, uint32_t limit)
{
    *random = *random * 1664525u + 1013904223u;
    return (*random >> 12) % limit;
}

/*
 * A program of 3 bytes for each instruction that keeps both test blocks busy: events of
 * every kind, pins that they move and listen to, sleep, bit instructions. Its interrupt
 * routine lowers the requests.
 */
static void write_program(uint8_t *flash, uint32_t *random)
{
    /* Register, bits that may vary, bits that are always set */
    static const uint8_t stores[][3] = {
        {0x11, 0x3F, 0x01}, {0x21, 0x3F, 0x01},                     /* a delay above 0 */
        {0x12, 0x3D, 0x80}, {0x13, 0x3D, 0x80}, {0x14, 0x5D, 0x80}, {0x15, 0x3D, 0x80},
        {0x22, 0x3D, 0x80}, {0x23, 0x3D, 0x80}, {0x24, 0x5D, 0x80}, {0x25, 0x3D, 0x80},
        {0x19, 0x01, 0x80}, {0x1A, 0x87, 0x00}, {0x2A, 0x87, 0x01}, {0x1E, 0x0F, 0x00},
        {0x79, 0xFF, 0x00}, {0x7A, 0xFF, 0x00}, {0x7B, 0xFF, 0x00}, {0x18, 0x00, 0x01},
        {0x00, 0xFF, 0x00}, {0x01, 0x3F, 0x00}, {0x02, 0xFF, 0x00}, {0x03, 0x40, 0x0F},
        {0x30, 0xFF, 0x00}, {0x33, 0x0F, 0x00},
    };
    static const uint8_t routine[] = {0x85, 0x16, 0x03, 0x85, 0x26, 0x03, 0x30};
    uint32_t at, n;

    for (at = 0; at < 0x600; at += 3) {
        const uint8_t *s = stores[next(random, sizeof stores / sizeof stores[0])];

        switch (next(random, 4)) {
        case 0:
            flash[at] = (uint8_t)(0xA0 + next(random, 16));         /* CLRB or SETB */
            flash[at + 1] = next(random, 2) ? 0x1C : 0x2C;
            break;
        case 1:
            break;                                                  /* NOP */
        default:
            flash[at] = 0x85;                                       /* MOV dir,#d8 */
            flash[at + 1] = s[0];
            flash[at + 2] = (uint8_t)((next(random, 0x100) & s[1]) | s[2]);
        }
    }
    flash[at] = 0x21;                                               /* JMP */
    flash[at + 1] = 0x80;
    memcpy(flash + 0x700, routine, sizeof routine);
    for (n = 0; n < REQUESTS; n++)
        flash[0x7FFA - 2 * n] = 0x87;
    flash[0x7FFD] = 0;
    flash[0x7FFE] = 0x80;
}

static f2mc8 *busy(uint32_t seed)
{
    static uint8_t flash[0x8000];
    uint32_t random = seed, pin, n;
    f2mc8_regs regs = {.size = sizeof regs};
    f2mc8 *m = made("test");
    uint64_t time_ps;

    memset(flash, 0, sizeof flash);
    write_program(flash, &random);
    f2mc8_load(m, 0x8000, flash, sizeof flash);
    f2mc8_set_policy(m, F2MC8_STOP_PIN_FLOATING, F2MC8_POLICY_NOTE);
    f2mc8_reset(m, F2MC8_RESET_POWER_ON, NULL, NULL);
    f2mc8_get_regs(m, &regs);
    regs.sp = 0x0400;
    regs.i = 1;
    regs.il = 3;
    f2mc8_set_regs(m, &regs);
    for (pin = 0; pin < PINS; pin++) {
        f2mc8_pin_record(m, pin, next(&random, 2));
        f2mc8_pin_watch(m, pin, next(&random, 4) == 0);
    }
    f2mc8_log_register(m, 0x1C, F2MC8_READS_STOP);
    time_ps = m->time_ps;
    for (n = next(&random, 200); n > 0; n--) {
        time_ps += next(&random, 100000) * 1000u + 1;
        if (next(&random, 2))
            f2mc8_pin_drive(m, 6, next(&random, 3), time_ps);
        else
            f2mc8_pin_pull(m, 6, next(&random, 3), time_ps);
    }
    return m;
}

/* Runs on through whatever ends a run, in the same way for machines that are the same. */
static void go_on(f2mc8 *m, uint64_t cycles)
{
    const uint64_t last = m->cycles + m->slept + cycles;

    while (m->cycles + m->slept < last) {
        f2mc8_run_args args = {.size = sizeof args};
        f2mc8_stop stop = {.size = sizeof stop};
        f2mc8_log_entry entries[50];
        f2mc8_regs regs = {.size = sizeof regs};
        size_t taken;

        args.max_cycles = last - m->cycles - m->slept;
        f2mc8_run(m, &args, &stop);
        if (stop.reason == F2MC8_STOP_LOG_FULL)
            f2mc8_log_take(m, entries, sizeof entries[0], 50, &taken);
        if (stop.reason == F2MC8_STOP_ASLEEP)
            f2mc8_set_asleep(m, 0);
        if (stop.reason >= F2MC8_STOP_UNDEFINED_OPCODE) {
            /* A setting that isn't allowed just then: the next instruction. */
            f2mc8_get_regs(m, &regs);
            regs.pc = (uint16_t)(regs.pc + 3);
            f2mc8_set_regs(m, &regs);
        }
    }
}

static void try_snapshots(void)
{
    const char *chip = "test";
    const size_t size = f2mc8_snapshot_size();
    uint8_t *data = malloc(size), *again = malloc(size);
    uint32_t asleep = 0, booked = 0, driven = 0, logged = 0, moved = 0, random = 47, seed;

    if (data == NULL || again == NULL)
        exit(1);
    for (seed = 1; seed <= 200; seed++) {
        f2mc8 *straight = busy(seed), *other = busy(seed + 1000);

        go_on(straight, 1 + next(&random, 3000));
        go_on(other, 1 + next(&random, 1000));
        asleep += straight->asleep;
        booked += straight->next_slot != BOARD;
        driven += straight->pins.queue_count != 0;
        logged += straight->log_count != 0;
        moved += straight->pins.moved_first != NO_PIN;
        CHECK(f2mc8_snapshot(straight, data, size) == F2MC8_OK, "snapshot", seed);
        CHECK(f2mc8_restore(other, data, size) == F2MC8_OK, "restore", seed);
        CHECK(same(straight, other), "restored", seed);
        go_on(straight, 2000);
        go_on(other, 2000);
        CHECK(same(straight, other), "run on", seed);
        CHECK(f2mc8_snapshot(other, again, size) == F2MC8_OK, "snapshot", seed);
        CHECK(memcmp(data, again, size) != 0, "it ran", seed);
        f2mc8_destroy(straight);
        f2mc8_destroy(other);
    }
    CHECK(asleep >= 10, "asleep", asleep);
    CHECK(booked >= 80, "events", booked);
    CHECK(driven >= 50, "board", driven);
    CHECK(logged >= 100, "log", logged);
    CHECK(moved >= 1, "moved", moved);
    free(data);
    free(again);
}

/* Refused, and then nothing has changed. */
/* One of another version of the library, but whole: its checksum is right. */
static void try_old_snapshot(const char *chip, f2mc8 *m, uint8_t *data, size_t size)
{
    enum { VERSION = 16, CHECKSUM = 48 };      /* where src/snapshot.c has them */
    static f2mc8 before;
    uint64_t sum = 0xCBF29CE484222325u;
    size_t i;

    CHECK(strcmp((const char *)data + VERSION, f2mc8_version()) == 0, "version", 0);
    data[VERSION] ^= 1;
    memset(data + CHECKSUM, 0, sizeof sum);
    for (i = 0; i < size; i++)
        sum = (sum ^ data[i]) * 0x100000001B3u;
    memcpy(data + CHECKSUM, &sum, sizeof sum);
    before = *m;
    CHECK(f2mc8_restore(m, data, size) == F2MC8_E_UNSUPPORTED, "version", 1);
    CHECK(same(m, &before), "version", 2);
}

static void try_bad_snapshots(void)
{
    static const char *const others[] = {"mb95f636k", "cpu"};
    static f2mc8 before;
    const char *chip = "test";
    const size_t size = f2mc8_snapshot_size();
    uint8_t *data = malloc(size);
    f2mc8 *m = busy(1), *from = busy(2);
    size_t at;
    int i;

    if (data == NULL)
        exit(1);
    before = *m;
    f2mc8_snapshot(from, data, size);
    /* Every byte of the header, and one here and there in the rest. */
    for (at = 0; at < size; at += at < size - sizeof before ? 1 : 1 + size / 400) {
        const int error = (data[at] ^= 0x10, f2mc8_restore(m, data, size));

        CHECK(error == F2MC8_E_UNSUPPORTED || error == F2MC8_E_ARG, "damaged", at);
        CHECK(same(m, &before), "damaged", at);
        data[at] ^= 0x10;
    }
    CHECK(f2mc8_restore(m, data, size - 1) == F2MC8_E_ARG, "short", 0);
    CHECK(f2mc8_restore(m, data, 10) == F2MC8_E_ARG, "short", 1);
    CHECK(f2mc8_restore(m, NULL, size) == F2MC8_E_ARG, "null", 0);
    CHECK(f2mc8_restore(NULL, data, size) == F2MC8_E_ARG, "null", 1);
    CHECK(f2mc8_snapshot(NULL, data, size) == F2MC8_E_ARG, "null", 2);
    CHECK(f2mc8_snapshot(m, NULL, size) == F2MC8_E_ARG, "null", 3);
    CHECK(f2mc8_snapshot(m, data, size - 1) == F2MC8_E_ARG, "short", 2);
    CHECK(same(m, &before), "refused", 0);
    for (i = 0; i < 2; i++) {
        f2mc8 *other;

        if (f2mc8_create(others[i], 1, &other) != F2MC8_OK)
            exit(1);
        before = *other;
        CHECK(f2mc8_restore(other, data, size) == F2MC8_E_UNSUPPORTED, "another chip", i);
        CHECK(same(other, &before), "another chip", i);
        f2mc8_snapshot(other, data, size);
        CHECK(f2mc8_restore(m, data, size) == F2MC8_E_UNSUPPORTED, "another chip", i);
        CHECK(f2mc8_restore(other, data, size) == F2MC8_OK, "its own", i);
        CHECK(same(other, &before), "its own", i);
        f2mc8_destroy(other);
        f2mc8_snapshot(from, data, size);
    }
    f2mc8_snapshot(from, data, size);
    try_old_snapshot(chip, m, data, size);
    f2mc8_destroy(m);
    f2mc8_destroy(from);
    free(data);
}

int main(void)
{
    try_pin_table();
    try_serial_inputs();
    try_linuart_states();
    try_snapshots();
    try_bad_snapshots();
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
