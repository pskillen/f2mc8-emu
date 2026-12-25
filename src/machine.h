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

struct f2mc8 {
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
    uint8_t info[0x10000];         /* F2MC8_MEM_ kind and flags */
};

/* Copy a caller's struct, which starts with its size, in or out. */
bool f2mc8_take(void *to, size_t to_size, const void *from);
bool f2mc8_can_give(const void *to);
void f2mc8_give(void *to, const void *from, size_t from_size);

#endif
