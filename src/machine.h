/* What the library's own files share. Not part of the interface. */
#ifndef F2MC8_MACHINE_H
#define F2MC8_MACHINE_H

#include <stdbool.h>

#include "f2mc8.h"

/* Bits of the condition code register, 002-07004 p. 26. */
#define CCR_H  0x80u
#define CCR_I  0x40u
#define CCR_IL 0x30u
#define CCR_IL_SHIFT 4
#define CCR_N  0x08u
#define CCR_Z  0x04u
#define CCR_V  0x02u
#define CCR_C  0x01u
#define CCR_RESET CCR_IL

#define PSH_RP_SHIFT 3
#define PSH_DP 0x07u
#define PSH_ADDRESS 0x0078u        /* RP and DP as a byte of memory, 002-07004 p. 26 */
#define MODE_ADDRESS 0xFFFDu

#define REQUESTS 24u
#define NO_PUSH 0x10000u
#define REASONS 43u                /* one more than the last F2MC8_STOP_ number */

/*
 * f2mc8.info also holds what an access needs no further question for. These bits
 * keep to the library: f2mc8_mem_info gives only INFO_PUBLIC.
 */
#define INFO_PUBLIC 0x1Fu
#define MAY_READ    0x20u
#define MAY_WRITE   0x40u
#define MAY_FETCH   0x80u
#define RAM_WRITTEN (F2MC8_MEM_RAM | F2MC8_MEM_WRITTEN | MAY_READ | MAY_WRITE | MAY_FETCH)

/*
 * The run ends with LOG_FULL when fewer than LOG_MARGIN of LOG_ROOM entries are
 * free, so 4,096 always fit. One step can make more than the margin: stacking PC
 * and PS over two ports makes 4 register entries and moves 16 pins twice. A reset
 * after it can move all pins once more. LOG_SLACK, beyond LOG_ROOM, takes these.
 */
#define LOG_MARGIN 16u
#define LOG_ROOM   (4096u + LOG_MARGIN)
#define LOG_SLACK  64u
#define LOG_SIZE   (LOG_ROOM + LOG_SLACK)

/* The points of docs/assumptions.md. Never renumber them. */
enum assumption {
    ASSUME_H_KEPT = 1,
    ASSUME_H_COMPUTED = 2,
    ASSUME_ACCEPT_AFTER_CHANGE = 3,
    ASSUME_STORE_AHEAD = 4,
    ASSUME_ADJUST_OUTSIDE_TABLE = 5,
    ASSUME_DIVIDE_BY_ZERO = 6,
    ASSUME_UNDEFINED_OPCODE = 7,
    ASSUME_ADDRESS_WRAP = 8,
    ASSUME_STACK_OVER_PSH = 9,
    ASSUME_DIRECT_WORD_EDGE = 10,
    ASSUME_ONE_CYCLE = 11,
    ASSUME_ACCEPT_AFTER_ENTRY = 12,
    ASSUME_MODE_BYTE = 13,
    ASSUME_EXTRA_CYCLES = 14,      /* behind every cycles_with_extras, so never marked */
    ASSUME_BANK_AFTER_CHANGE = 15,
    ASSUMPTIONS = 16
};

enum start_state { NEVER_RESET, NO_VALID_START, STARTED };

/* ---- What a chip is ---- */

/* The two I/O areas, 0x0000-0x007F and 0x0F80-0x0FFF, in one table. */
#define REGISTERS 0x100u
#define SLOT(addr) ((addr) < 0x0080u ? (addr) : (addr) - 0x0F80u + 0x0080u)
#define SLOT_ADDRESS(slot) ((slot) < 0x0080u ? (slot) : (slot) - 0x0080u + 0x0F80u)

enum block { UNBUILT, BANK_POINTERS, PORT_DATA, PORT_DIRECTION };

struct io_register {
    const char *name;              /* null: there is no register at this address */
    uint8_t reset;                 /* the value after a reset */
    uint8_t unknown;               /* its bits that the documents leave open */
    uint8_t kept;                  /* its bits that only a power-on resets */
    uint8_t block;                 /* enum block */
};

#define PORTS 5u
#define NO_PIN UINT32_MAX

struct port {
    char letter;                   /* the pins are P, letter, bit number */
    uint8_t pins;                  /* bits that have a pin */
    uint8_t open_drain;            /* pins that are never driven high */
    uint16_t data, direction;      /* register addresses */
};

struct area {
    uint32_t first, last;
};

struct chip {
    const char *name;
    struct area ram;
    struct area flash[2];
    const struct io_register *registers;       /* REGISTERS of them, by SLOT */
    const struct port *ports;                  /* PORTS of them */
    uint16_t pin_select;           /* the register that shares pins out */
    /* The pins of a port that it has for itself while that register holds `select`. */
    uint8_t (*own_pins)(uint32_t port, uint8_t select);
};

const struct chip *f2mc8_find_chip(const char *name);

/* ---- A machine ---- */

struct f2mc8 {
    const struct chip *chip;       /* null for the bare processor */
    uint64_t random;               /* state of the generator behind undefined values */
    uint64_t cycles;
    uint64_t cycles_with_extras;
    uint64_t instructions;
    uint64_t interrupts;
    uint64_t resets;
    uint64_t notes[REASONS];
    uint64_t assumed[ASSUMPTIONS];
    uint32_t lowest_sp;
    uint32_t stack_floor;
    uint32_t requests;             /* bit n: request n is present */

    uint16_t a, t, ix, ep, sp, pc;
    uint8_t psh;                   /* RP and DP */
    uint8_t ccr;

    uint8_t h_doubt;               /* the assumption that H now rests on, or 0 */
    uint8_t ccr_before;            /* I and IL before the previous instruction */
    uint8_t psh_before;            /* RP and DP before the previous instruction */
    uint8_t entered;               /* the previous step was an interrupt entry */
    bool log_was_full;             /* that ended the last run, and nothing has happened since */
    uint8_t state;                 /* enum start_state */
    uint8_t mode;                  /* the mode byte that the last reset read */

    uint8_t levels[REQUESTS];
    uint8_t policy[REASONS];

    uint8_t mem[0x10000];          /* 0x0078 isn't kept here but in psh */
    uint8_t info[0x10000];         /* F2MC8_MEM_ kind and flags, and the MAY_ bits */

    bool changed[REGISTERS];       /* an unbuilt register no longer holds its reset value */
    bool logged[REGISTERS];
    int16_t reads[REGISTERS];      /* what a logged, unbuilt register reads as, or F2MC8_READS_STOP */
    uint8_t recorded[PORTS];       /* pins, by port */

    uint32_t log_first, log_count;
    f2mc8_log_entry log[LOG_SIZE];
};

/* ---- A step ---- */

struct work {
    f2mc8_step_info info;
    uint64_t noted;                /* bit n: trouble n was met and passed over */
    uint32_t logged;               /* log entries made, whose stamps are still to come */
    /* Why the step doesn't happen: */
    uint32_t reason;
    uint32_t detail;
    uint16_t addr;
    uint8_t access;
    uint8_t value;
};

/* True if the step must stop, false if the caller asked for a count instead. */
bool f2mc8_stops(const f2mc8 *m, struct work *w, uint32_t reason);

/*
 * For an access without its MAY_ bit: true if it may happen all the same. If not,
 * w says why. Nothing changes.
 */
bool f2mc8_admit_read(const f2mc8 *m, struct work *w, uint16_t addr, bool rmw);
bool f2mc8_admit_write(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);

/* The same accesses, made. */
uint8_t f2mc8_read_special(const f2mc8 *m, uint16_t addr);
void f2mc8_write_special(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);

/* What a reset does outside the processor. */
void f2mc8_reset_chip(f2mc8 *m, struct work *w, bool power_on);
/* Gives the step's log entries the time at which it ended. */
void f2mc8_stamp_log(f2mc8 *m, uint32_t entries);
bool f2mc8_log_is_full(const f2mc8 *m);

/* Fills memory of one kind with seeded values, as if nothing had written it. */
void f2mc8_scramble_ram(f2mc8 *m);

/* Copy a caller's struct, which starts with its size, in or out. */
bool f2mc8_take(void *to, size_t to_size, const void *from);
bool f2mc8_can_give(const void *to);
void f2mc8_give(void *to, const void *from, size_t from_size);

#endif
