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
#define SLOTS 4u                   /* events that a use of a block can have booked */
#define NEVER UINT64_MAX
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
 * after it can move all pins once more. LOG_SLACK, beyond LOG_ROOM, takes these and
 * the pins moved by the events inside one step. Should that not be enough, the rest of
 * the events is handed out after the log was taken, which no block comes near to:
 * LOG_EVENT is for one event and a reset after it.
 */
#define LOG_MARGIN 16u
#define LOG_ROOM   (4096u + LOG_MARGIN)
#define LOG_SLACK  256u
#define LOG_EVENT  64u             /* events wait if there is less room than this */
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
    ASSUME_EVENT_INSIDE = 16,
    ASSUME_CLOCK_CHANGE = 17,      /* nothing changes a clock yet, so never marked */
    ASSUMPTIONS = 18
};

enum start_state { NEVER_RESET, NO_VALID_START, STARTED };

/* ---- What a block is ---- */

/*
 * An on-chip block is a table of functions, and a chip lists the uses that it
 * makes of blocks: two composite timers are two uses of one block. `reg` numbers
 * the registers of a use, src/blocks/blocks.h has the numbers.
 *
 * The rules, which tests/test_blocks.c checks for every block:
 * - admit is complete and changes nothing. After its yes, read and write can't fail.
 *   It judges the state that the access will meet: where one instruction makes several
 *   accesses, that is the state after those before it, which src/access.c sees to by
 *   making them on trial. So admit may look at any other register of its use.
 * - admit judges by the value, and by state that only a program changes. Events come
 *   between its yes and the write, and a bit instruction puts its bit into what they have
 *   left: an event must never make refused what was allowed. So a bit that the block
 *   itself clears, such as the end of a single run, has to be allowed both ways.
 *   It refuses what isn't built with unbuilt-mode and the bits at fault in
 *   w->detail, and what a manual forbids with reserved-setting. Nothing is stored
 *   and ignored.
 * - The state of a use is state_size plain bytes: no pointers, and nothing kept
 *   anywhere else. reset gets the cause and sets all of it.
 * - A block touches only its own state and the services declared below.
 *
 * Any function may be null. A null admit allows everything.
 */
#define NO_LINE 0xFFu
#define NO_RESET 0xFFu
#define LINES 2u                   /* request lines that a use can have */

struct use {
    const struct block *block;
    uint8_t requests[LINES];       /* the request number of each line, or NO_LINE */
};

struct work;

struct block {
    const char *name;
    uint32_t built;                /* bit n: register n is modelled */
    uint16_t state_size;
    uint8_t slots;                 /* events that it books, SLOTS at most */
    void (*reset)(f2mc8 *m, const struct use *u, uint32_t cause);
    /* A read must have no effect here, and none in peek, which gives its value. */
    bool (*admit)(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access);
    uint8_t (*peek)(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw);
    /* What a read does besides giving a value. */
    void (*read)(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg);
    /*
     * Called when the instruction has ended, for each of its writes in order, after the
     * events that were due before that. Also for a register that isn't built, if the
     * program was allowed to write it.
     */
    void (*write)(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value);
    /* What it booked in this slot is due. due_ps can be before the present time. */
    void (*event)(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps);
    /*
     * The next two aren't called yet: no pin has a board's side, and no clock changes.
     * Whoever calls them for an event of another block has to mark this use as reached
     * by an event too, as f2mc8_deliver marks the use whose event it is: assumption 16,
     * and the value that a bit instruction writes, depend on it.
     */
    void (*pin)(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level, uint64_t time_ps);
    void (*clock)(f2mc8 *m, const struct use *u);
};

/* ---- What a chip is ---- */

/* The two I/O areas, 0x0000-0x007F and 0x0F80-0x0FFF, in one table. */
#define REGISTERS 0x100u
#define SLOT(addr) ((addr) < 0x0080u ? (addr) : (addr) - 0x0F80u + 0x0080u)
#define SLOT_ADDRESS(slot) ((slot) < 0x0080u ? (slot) : (slot) - 0x0080u + 0x0F80u)

struct io_register {
    const char *name;              /* null: there is no register at this address */
    uint8_t reset;                 /* the value after a reset */
    uint8_t unknown;               /* its bits that the documents leave open */
    uint8_t kept;                  /* its bits that only a power-on resets */
    uint8_t use;                   /* which of the chip's uses it belongs to */
    uint8_t reg;                   /* and its number there */
};

#define PORTS 5u
#define NO_PIN UINT32_MAX

struct port {
    char letter;                   /* the pins are P, letter, bit number */
    uint8_t pins;                  /* bits that have a pin */
    uint8_t open_drain;            /* pins that are never driven high */
};

struct area {
    uint32_t first, last;
};

struct chip {
    const char *name;
    struct area ram;
    struct area flash[2];
    const struct io_register *registers;       /* REGISTERS of them, by SLOT */
    const struct use *uses;        /* the first is for registers of no built block */
    uint32_t use_count;
    const struct port *ports;                  /* PORTS of them */
    /* The pins that are port pins while SYSC holds this value. */
    uint8_t (*own_pins)(uint32_t port, uint8_t sysc);
};

const struct chip *f2mc8_find_chip(const char *name);
extern const struct chip f2mc8_test_chip;

/* ---- A machine ---- */

#define USES 16u
#define STACK_DOUBTS 8u
#define ARENA 1024u                /* bytes for the state of all blocks of a chip */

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
    uint32_t at_level[4];          /* bit n: request n has that level */
    uint32_t at_level_before[4];   /* the same before the present step, if levels_moved */
    uint8_t raised[USES];          /* bit n: line n of the use is up */
    uint8_t holding[REQUESTS];     /* how many lines hold the request up */

    /*
     * Time. A cycle of the machine clock takes whole + part/parts picoseconds; rest
     * is what time_ps leaves out, in the same parts. The bare processor keeps none.
     */
    uint64_t time_ps;
    uint64_t whole, part, parts, rest;
    uint64_t ticks;                /* of the machine clock since the last reset ended */
    uint64_t slept;                /* those of all time in which the processor slept */
    uint64_t asleep_since;         /* when that began, or a later run that found it asleep */
    uint64_t event_ps;             /* when the event is due that is being delivered, or NEVER */
    uint64_t due[USES * SLOTS];    /* or NEVER */
    uint64_t next_due;             /* the earliest of these */
    uint32_t next_slot;            /* and its lowest number */
    bool overtaken;                /* the present step took an event back that was due in it */
    uint32_t main_cr_hz, sub_cr_hz;

    uint16_t a, t, ix, ep, sp, pc;
    uint16_t step_pc;              /* PC before the present step, for the log */
    uint8_t psh;                   /* RP and DP */
    uint8_t ccr;

    uint8_t h_doubt;               /* the assumption that H now rests on, or 0 */
    uint8_t stacked;               /* how many of these there are */
    struct {
        uint16_t addr;
        uint8_t doubt;
    } stack_doubt[STACK_DOUBTS];   /* where interrupt entries stacked an H with a doubt */
    uint8_t ccr_before;            /* I and IL before the previous instruction */
    uint8_t psh_before;            /* RP and DP before the previous instruction */
    uint8_t entered;               /* the previous step was an interrupt entry */
    bool log_was_full;             /* that ended the last run, and nothing has happened since */
    uint8_t state;                 /* enum start_state */
    uint8_t mode;                  /* the mode byte that the last reset read */

    bool levels_moved;             /* the present step wrote the level of a request */
    bool time_with_extras;
    bool rehearsal;                /* only admit wants to know: the services do nothing */
    bool asleep;
    uint8_t reset_asked;           /* the cause of a reset that a block wants, or NO_RESET */
    uint8_t reset_untold;          /* of one that no run has ended with yet, or NO_RESET */

    uint8_t levels[REQUESTS];
    uint8_t policy[REASONS];

    uint8_t mem[0x10000];          /* 0x0078 isn't kept here but in psh */
    uint8_t info[0x10000];         /* F2MC8_MEM_ kind and flags, and the MAY_ bits */

    bool changed[REGISTERS];       /* an unbuilt register no longer holds its reset value */
    bool logged[REGISTERS];
    int16_t reads[REGISTERS];      /* of a logged, unbuilt register, or F2MC8_READS_STOP */
    uint8_t recorded[PORTS];       /* pins, by port */
    uint8_t low[PORTS], high[PORTS];           /* pins that the chip drives to that level */

    uint16_t state_at[USES];       /* where in the arena each use has its state */
    uint64_t arena[ARENA / 8];

    uint32_t log_first, log_count;
    f2mc8_log_entry log[LOG_SIZE];
};

/* ---- A step ---- */

struct work {
    f2mc8_step_info info;
    uint64_t noted;                /* bit n: trouble n was met and passed over */
    uint32_t touched;              /* bit n: use n of the chip had a register read or written */
    uint32_t late;                 /* writes in info.bus that are still to be made */
    /* Accesses to registers that may happen, and that later ones of the step come after: */
    uint32_t earlier_count;
    f2mc8_access earlier[F2MC8_BUS_MAX];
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
 * w says why. Nothing changes. All accesses of a step are to be asked about with the
 * same w and in their order, as an earlier one can decide about a later one.
 */
bool f2mc8_admit_read(f2mc8 *m, struct work *w, uint16_t addr, bool rmw);
bool f2mc8_admit_write(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);
/* That a write is still allowed now that an event has come between. */
void f2mc8_check_admitted(f2mc8 *m, uint16_t addr, uint8_t value);

/* What a read gives. */
uint8_t f2mc8_peek_special(const f2mc8 *m, uint16_t addr, bool rmw);
/* The same accesses, made. */
uint8_t f2mc8_read_special(f2mc8 *m, struct work *w, uint16_t addr, bool rmw);
void f2mc8_write_special(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);

/* What a reset does outside the processor, and the blocks' part of that. */
void f2mc8_reset_chip(f2mc8 *m, uint32_t cause);
void f2mc8_reset_blocks(f2mc8 *m, uint32_t cause);

/* ---- Time, src/sched.c and src/clock.c ---- */

/* The machine clock goes on by so many cycles. */
static inline void f2mc8_pass(f2mc8 *m, uint64_t cycles)
{
    m->ticks += cycles;
    m->time_ps += cycles * m->whole;
    m->rest += cycles * m->part;
    if (m->rest >= m->parts) {
        m->time_ps += m->rest / m->parts;
        m->rest %= m->parts;
    }
}

/* Time goes on until the oscillators run steadily after a reset. */
void f2mc8_wait_for_clocks(f2mc8 *m, uint32_t cause);
/* The clocks as a reset leaves them. */
void f2mc8_start_clocks(f2mc8 *m);
/* Hands out everything that is due by then, the earliest first. */
void f2mc8_deliver(f2mc8 *m, struct work *w, uint64_t until_ps);
/* Forgets all events and requests. */
void f2mc8_drop_events(f2mc8 *m);
/*
 * Lets time pass for a sleeping processor, by most_cycles or up to the first machine
 * cycle that ends at or after the next event or until_ps. A long time takes several
 * calls.
 */
void f2mc8_doze(f2mc8 *m, struct work *w, uint64_t until_ps, uint64_t most_cycles);

/* Requests that end a sleep, MN702-00009 p. 42: whatever I and IL are. */
static inline uint32_t f2mc8_wakers(const f2mc8 *m)
{
    return m->requests & ~m->at_level[3];
}

/* ---- The log ---- */

void f2mc8_log(f2mc8 *m, uint32_t kind, uint32_t id, uint16_t addr, uint32_t value);
bool f2mc8_log_is_full(const f2mc8 *m);

/*
 * ---- What blocks may use ----
 *
 * A service that changes anything does nothing during m->rehearsal, when writes are
 * tried out for admit.
 */

/* The state of a use. */
static inline void *f2mc8_state(const f2mc8 *m, const struct use *u)
{
    return (uint8_t *)(uintptr_t)m->arena + m->state_at[u - m->chip->uses];
}

/*
 * The time at which the caller acts: the end of the instruction in write, the due
 * time in event, the end of the reset in reset.
 */
static inline uint64_t f2mc8_now(const f2mc8 *m)
{
    return m->event_ps != NEVER ? m->event_ps : m->time_ps;
}

/* Clocks to count: the machine clock, and the prescaler's outputs, MN702-00009 p. 55-59. */
enum clock { MCLK, MCLK_2, MCLK_4, MCLK_8, MCLK_16, MCLK_32 };

/*
 * The edges at which these clocks count are numbered from the end of the last reset,
 * where all of them had number 0. f2mc8_edges gives the last one at or before a time,
 * which can't be later than f2mc8_now. The next edge but k is then at
 * f2mc8_edge_time(m, clock, f2mc8_edges(m, clock, time) + 1 + k).
 */
uint64_t f2mc8_edges(const f2mc8 *m, enum clock clock, uint64_t time_ps);
uint64_t f2mc8_edge_time(const f2mc8 *m, enum clock clock, uint64_t edge);

/*
 * Has event called at that time, instead of what was booked in the slot. In event it
 * must be later than f2mc8_now, elsewhere no earlier. At one time the slot with the
 * lowest number goes first, and a use that the chip lists earlier.
 */
void f2mc8_book(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps);
void f2mc8_cancel(f2mc8 *m, const struct use *u, uint32_t slot);

/*
 * Raises or lowers a request line. Lines can share a request, which is present while
 * one of them is up. Taking an interrupt lowers nothing: MN702-00009 p. 76.
 */
void f2mc8_request(f2mc8 *m, const struct use *u, uint32_t line, bool up);
void f2mc8_set_level(f2mc8 *m, uint32_t request, uint8_t level);

/* The chip is reset at the end of the step, and the run ends. */
void f2mc8_ask_reset(f2mc8 *m, uint32_t cause);
/* The processor sleeps from the end of the step until f2mc8_wakers. */
void f2mc8_sleep(f2mc8 *m);

/* From now on the chip drives these pins of a port, and has released the others. */
void f2mc8_drive(f2mc8 *m, uint32_t port, uint8_t low, uint8_t high);

/* ---- The rest ---- */

/*
 * An interrupt entry stacks H without using it. If H has a doubt, that stays with the
 * byte, which then loses its MAY_ bits: RETI brings the doubt back, another read is a
 * use of H, and a write ends it. False: there is no place left.
 */
bool f2mc8_stack_doubt(f2mc8 *m, uint16_t addr, uint8_t doubt);
/* The assumption that the byte rests on, or 0. */
uint8_t f2mc8_doubt_at(const f2mc8 *m, uint16_t addr);
/* These bytes, and any others, have no doubt any more. */
void f2mc8_drop_doubts(f2mc8 *m, uint32_t addr, size_t n);

/* RAM as after a power-on: seeded values that count as unwritten. */
void f2mc8_scramble_ram(f2mc8 *m);

/* Copy a caller's struct, which starts with its size, in or out. */
bool f2mc8_take(void *to, size_t to_size, const void *from);
bool f2mc8_can_give(const void *to);
void f2mc8_give(void *to, const void *from, size_t from_size);

#endif
