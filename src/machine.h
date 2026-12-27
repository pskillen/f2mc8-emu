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

/* Settings that a reset copies from flash, MN702-00009 p. 582-590. */
#define CRTDA_ADDRESS 0xFFBBu
#define CRTH_ADDRESS  0xFFBCu
#define CRTL_ADDRESS  0xFFBDu
#define TRIM 0x1Fu                 /* the other bits read 0, and writing them has no effect */

#define PSH_RP_SHIFT 3
#define PSH_DP 0x07u
#define PSH_ADDRESS 0x0078u        /* RP and DP as a byte of memory, 002-07004 p. 26 */
#define MODE_ADDRESS 0xFFFDu

#define REQUESTS 24u
#define NO_PUSH 0x10000u
#define SLOTS 4u                   /* events that a use of a block can have booked */
#define NEVER UINT64_MAX
#define REASONS 51u                /* one more than the last F2MC8_STOP_ number */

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
    ASSUME_CLOCK_CHANGE = 17,
    ASSUME_RESET_WAIT = 18,
    ASSUME_COUNTERS_START = 19,
    ASSUME_TIMEBASE_KEPT = 20,
    ASSUME_WAITS_IN_TURN = 21,
    ASSUME_TRIM_STEP = 22,
    ASSUME_SUB_CR_OFF = 23,
    ASSUME_SLEEP_ENDS = 24,
    ASSUME_LATCH_OR_PIN = 25,      /* 25 to 29: src/blocks/port.c and src/pins.c */
    ASSUME_CLOSED_INPUT = 26,
    ASSUME_BIT_WITHOUT_PIN = 27,
    ASSUME_RESET_PIN_LOW = 28,
    ASSUME_RESET_PIN_NOT_READY = 29,
    ASSUME_COUNTS_PER_PERIOD = 30, /* 30 to 34: src/blocks/ctimer.c */
    ASSUME_FIRST_PERIOD = 31,
    ASSUME_WRITE_WHILE_RUNNING = 32,
    ASSUME_UPPER_TIMER = 33,
    ASSUME_DATA_REGISTERS = 34,
    ASSUME_FIVE_SAMPLES = 35,      /* 35 to 39: src/blocks/linuart.c */
    ASSUME_AFTER_THE_STOP_BIT = 36,
    ASSUME_START_OF_SENDING = 37,
    ASSUME_DISTURBED = 38,
    ASSUME_DATA_AFTER_ERROR = 39,
    ASSUME_SEND_START = 40,        /* 40 to 44: src/blocks/uartsio.c */
    ASSUME_SAMPLES = 41,
    ASSUME_CHANGE_IN_BYTE = 42,
    ASSUME_BAUD_COUNTER = 44,
    ASSUME_RESET_OUTPUT = 45,
    ASSUME_CRYSTAL_PINS = 46,
    ASSUME_RESET_OUTPUT_H = 47,
    ASSUME_TOGGLE_AND_CODE = 50,   /* 50 to 56: src/blocks/flash.c */
    ASSUME_ERASE_TIME = 51,
    ASSUME_CUT = 52,
    ASSUME_GIVES_UP = 53,
    ASSUME_FLAGS_CLEARED = 54,
    ASSUME_SWAPPED_ADDRESS = 55,
    ASSUME_PROTECTION = 56,
    ASSUME_OTHER_TRIM = 57,
    ASSUME_HANG_FIRST = 58,        /* 58 to 60: src/blocks/flash.c */
    ASSUME_CONTINUOUS = 59,
    ASSUME_FAILED_JOB = 60,
    ASSUMPTIONS = 61
};

enum start_state { NEVER_RESET, NO_VALID_START, NO_TRIM, STARTED };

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
 *   itself clears, such as the end of a single run, has to be allowed both ways. The
 *   same goes for a change of a pin.
 *   It refuses what isn't built with unbuilt-mode and the bits at fault in
 *   w->detail, and what a manual forbids with reserved-setting. Nothing is stored
 *   and ignored.
 * - admit doesn't judge by a time that write has stored. Where the earlier accesses of a
 *   step are made on trial, f2mc8_now is still the start of the instruction, not its end.
 * - The state of a use is state_size plain bytes: no pointers, and nothing kept
 *   anywhere else. reset gets the cause and sets all of it. begin_reset only answers.
 * - A block touches only its own state and the services declared below.
 * - A block claims, gives up and pulls up pins only in write. In pin it moves none, but
 *   books an event to do so later: so no two blocks can move each other's for ever.
 *
 * Any function may be null. A null admit allows everything.
 */
#define NO_LINE 0xFFu
#define NO_RESET 0xFFu
#define LINES 2u                   /* request lines that a use can have */

struct use {
    const struct block *block;
    uint8_t requests[LINES];       /* the request number of each line, or NO_LINE */
    const uint8_t *pins;           /* the pin of each of the block's roles, or null */
};

struct work;

struct block {
    const char *name;
    uint32_t built;                /* bit n: register n is modelled */
    uint16_t state_size;
    uint8_t slots;                 /* events that it books, SLOTS at most */
    uint8_t roles;                 /* pins that it uses, each of them once */
    void (*reset)(f2mc8 *m, const struct use *u, uint32_t cause);
    /*
     * Called when a reset begins. The waits for the clocks come after it, and then reset. The
     * bits that it sets in low, by port, are pins that the chip drives low from now on, while
     * it releases all others. The block has to let go of them, with an event that reset books.
     */
    void (*begin_reset)(f2mc8 *m, const struct use *u, uint32_t cause, uint8_t *low);
    /* A read must have no effect here, and none in peek, which gives its value. */
    bool (*admit)(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access);
    uint8_t (*peek)(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw);
    /* What a read does besides giving a value. */
    void (*read)(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg);
    /*
     * Called when the instruction has ended, for each of its writes in order, after the
     * events that were due before that. Also for a register that isn't built, if the
     * program was allowed to write it. It must not sample a pin, only an event may:
     * where writes are made on trial it would get 0 or 1 by chance without a word, and a later
     * access of the step could be refused for that.
     */
    void (*write)(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value);
    /* What it booked in this slot is due. due_ps can be before the present time. */
    void (*event)(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps);
    /*
     * The level of a pin that it listens to has changed, at that time, which is also
     * f2mc8_now: F2MC8_LOW, F2MC8_HIGH, or F2MC8_FLOATING if nothing decides it now.
     */
    void (*pin)(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level, uint64_t time_ps);
    /*
     * A clock has changed, or the processor's sleep began or ended: `what` has bits of enum
     * clock_change. Whatever is booked by the number of an edge has to be booked again, for the
     * same number: an edge has another time now. It comes when all events before the change
     * have been handed out, but for CLOCK_SUB_CR, which an event can cause at its own time.
     */
    void (*clock)(f2mc8 *m, const struct use *u, uint32_t what);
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
#define PINS (8 * PORTS)
#define PIN(port, bit) (8 * (port) + (bit))
#define NO_PIN 0xFFu

struct port {
    char letter;                   /* the pins are P, letter, bit number */
    uint8_t pins;                  /* bits that have a pin */
    uint8_t open_drain;            /* pins that are never driven high */
    uint8_t pull_up;               /* pins that have a pull-up resistor */
    uint8_t pull_up_only;          /* bits of the pull-up register without a resistor behind */
    uint8_t analogue;              /* pins whose input AIDRL switches on, by the same bits */
    uint8_t reset;                 /* the reset pin: it can be read when it is no port pin */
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
    uint8_t aidrl;                 /* what a reset puts there */
};

const struct chip *f2mc8_find_chip(const char *name);
extern const struct chip f2mc8_test_chip;

/* ---- The pins of a machine, src/pins.c ---- */

#define QUEUE 1024u                /* changes of the board's side that can wait */

struct board_change {
    uint64_t due_ps;
    uint8_t pin;
    uint8_t level;                 /* F2MC8_LOW, _HIGH or _RELEASED */
    bool is_pull;                  /* by a resistor */
};

/* An array by port has a bit for each pin. */
struct pins {
    /* The chip's side: what the port wants, what blocks want, and what comes of both. */
    uint8_t port_low[PORTS], port_high[PORTS];
    uint8_t claimed[PORTS], claim_low[PORTS], claim_high[PORTS];
    uint8_t low[PORTS], high[PORTS];
    uint8_t pull_up[PORTS];
    uint8_t closed[PORTS];         /* inputs that are switched off: all of the chip sees low */
    /* The board's side. */
    uint8_t board_low[PORTS], board_high[PORTS];
    uint8_t board_up[PORTS], board_down[PORTS];
    uint8_t wired[PINS];           /* the next pin on the same wire, in a ring; itself if none */
    uint8_t on_wires[PORTS];       /* pins that have such a next one */

    uint8_t recorded[PORTS], watched[PORTS];
    uint8_t attended[PORTS];       /* pins for which somebody needs to know a new level */
    uint8_t level[PINS];           /* only of these */
    uint16_t claimants[PINS];      /* bit n: use n has claimed it */
    uint16_t lows[PINS], highs[PINS];          /* and drives it to that level */
    uint16_t listeners[PINS];

    /* What a run still has to end with. */
    bool trouble;                  /* one of the next four */
    uint64_t clashed;              /* pins with a conflict that goes on, or that was missed */
    uint64_t doubled;              /* pins that two uses have claimed */
    /* Pins that a block has sampled while they floated, or in a conflict: it got a bit by chance. */
    uint64_t floated, fought_over;
    uint8_t moved_first;           /* the first watched pin that has moved, or NO_PIN */
    uint64_t clashed_since[PINS];

    uint64_t moved;                /* by the events that are being delivered */
    bool telling;                  /* a block is being told of a change */

    uint32_t queue_first, queue_count;
    struct board_change queue[QUEUE];          /* the earliest first */
    char names[PINS][4];           /* empty: there is no such pin */
};

/* ---- The clocks of a machine, src/clock.c ---- */

enum source { SOURCE_MAIN_CR, SOURCE_PLL, SOURCE_MAIN, SOURCE_SUB_CR };

/* What decides the machine clock, MN702-00009 p. 17. */
struct clocks {
    int8_t coarse, fine;           /* steps by which the main CR clock is faster than untrimmed */
    uint8_t source;                /* enum source */
    uint8_t halves;                /* the PLL's rate, in halves of the main CR clock */
    uint8_t divider;
};

/* The slowest that the main CR clock can be trimmed to here: src/blocks/nvr.c. */
#define LOWEST_MAIN_CR 100000

#define TAPS 25u                   /* outputs of the time-base counter: one more than its bits */

/* ---- A machine ---- */

#define USES 16u
#define NO_USE 0xFFu
#define STACK_DOUBTS 8u
#define ARENA 1024u                /* bytes for the state of all blocks of a chip */
#define BOARD (USES * SLOTS)       /* in the place of a slot: a change of the board's side */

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
    uint32_t next_slot;            /* and its lowest number, or BOARD */
    uint32_t reached;              /* bit n: use n was reached by the events now delivered */
    bool overtaken;                /* the present step took an event back that was due in it */
    uint32_t main_cr_hz, sub_cr_hz, crystal_hz;        /* crystal_hz 0: there is none */
    uint32_t coarse_step_hz, fine_step_hz;             /* of the main CR clock's trim */

    struct clocks clocks;          /* as they are, */
    struct clocks wanted;          /* and as they are to be once this step's events are out */
    /* A cycle of the source clock, as whole, part and parts have one of the machine clock. */
    uint64_t source_whole, source_part;
    /* The time-base counter: how far it had come at that tick, and earlier edges by tap. */
    uint64_t counted, counted_at;
    uint64_t taps[TAPS];
    uint64_t cleared;              /* what the time-base counter had counted at its last clear */
    uint64_t sub_cr_from;          /* when the sub-CR clock began to run steadily */
    bool sub_cr_on;
    bool crystal_pins;             /* the main clock's pins are the oscillator's, not a port's */
    bool crystal_needed;           /* and have to stay so: main clock mode is selected */
    bool instant;                  /* the access being made takes no time: see f2mc8_next_edge */
    bool deep_standby;             /* flash sleeps with the processor */
    uint64_t wake_ps;              /* when it will be awake, or NEVER: nothing has woken it */
    uint64_t assuming;             /* marks for the present step from f2mc8_assume */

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
    bool paused;                   /* a full log or a watched pin ended the last run, and
                                      nothing but answers to that has happened since */
    uint8_t state;                 /* enum start_state */
    uint8_t mode;                  /* the mode byte that the last reset read */
    uint8_t bad_start;             /* with NO_VALID_START: F2MC8_START_ and why */

    bool levels_moved;             /* the present step wrote the level of a request */
    bool time_with_extras;
    bool rehearsal;                /* only admit wants to know: the services do nothing */
    bool asleep;
    uint64_t reset_ps;             /* when the last reset was asked for, or began */
    uint8_t reset_asked;           /* the cause of a reset that a block wants, or NO_RESET */
    uint8_t reset_untold;          /* of one that no run has ended with yet, or NO_RESET */

    uint8_t levels[REQUESTS];
    uint8_t policy[REASONS];

    uint8_t mem[0x10000];          /* 0x0078 isn't kept here but in psh */
    uint8_t info[0x10000];         /* F2MC8_MEM_ kind and flags, and the MAY_ bits */

    /* Flash, src/blocks/flash.c. A swap moves the bytes, their info and these bits. */
    uint8_t flash_use;             /* the use that is the flash's, or NO_USE */
    uint8_t flash_time, unknown_kind;                  /* F2MC8_FLASH_ and F2MC8_UNKNOWN_ */
    bool flash_logged;
    bool flash_busy;               /* a program or erase command runs */
    bool swapped;
    bool without_code;             /* the access is one of f2mc8_bus_access, no instruction's */
    uint8_t flash_erased;          /* bit n: a program has erased sector n */
    uint8_t strict;                /* F2MC8_OPT_STRICT */
    uint32_t fail_program, fail_erase;                 /* f2mc8_fail_flash: an address plus 1, or 0 */
    uint8_t factory[2];            /* CRTH and CRTL with which the main CR clock has its own rate */
    int8_t start_coarse, start_fine;                   /* the trim that the last reset loaded */
    uint32_t unknown;              /* how many bytes nobody can know, and which: a bit for each */
    uint64_t chance;
    uint8_t is_unknown[0x2000], is_changing[0x2000];

    bool changed[REGISTERS];       /* an unbuilt register no longer holds its reset value */
    bool logged[REGISTERS];
    int16_t reads[REGISTERS];      /* of a logged, unbuilt register, or F2MC8_READS_STOP */

    struct pins pins;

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
    uint64_t sampled;              /* pins that a register has shown it */
    uint32_t late;                 /* writes in info.bus that are still to be made */
    uint8_t flash_act, flash_next; /* what the one write to flash does */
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
/* The same for a rule of F2MC8_OPT_STRICT: false too if the rule is off. */
bool f2mc8_breaks(const f2mc8 *m, struct work *w, uint32_t rule);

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

/* ---- Flash, src/blocks/flash.c ---- */

/*
 * What access.c asks for flash without a MAY_ bit. code: the byte is fetched, or belongs to a
 * vector, so the status of a busy bank won't do. A step can write one byte of flash at most.
 */
bool f2mc8_admit_flash_read(const f2mc8 *m, struct work *w, uint16_t addr, bool code);
bool f2mc8_admit_flash_write(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);
uint8_t f2mc8_peek_flash(const f2mc8 *m, uint16_t addr);
uint8_t f2mc8_read_flash(f2mc8 *m, struct work *w, uint16_t addr);
void f2mc8_write_flash(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value);
/* What a reset does before it reads the mode byte. */
void f2mc8_cut_flash(f2mc8 *m);
/* Bytes that an interrupted command left. A changing one is another one at each reading. */
bool f2mc8_is_unknown(const f2mc8 *m, uint32_t addr);
bool f2mc8_is_changing(const f2mc8 *m, uint32_t addr);
bool f2mc8_is_erased(const f2mc8 *m, uint32_t addr);   /* by a program, and not written since */
void f2mc8_know(f2mc8 *m, uint32_t addr);

/* ---- Time, src/sched.c and src/clock.c ---- */

/*
 * The trim that a reset finds in flash. False: a program has erased it, and nothing sensible
 * is there.
 */
bool f2mc8_load_trim(f2mc8 *m);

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
/* An option has set a frequency or a step, before any time has passed. */
void f2mc8_use_options(f2mc8 *m);
/* Makes the change that events have asked for, once all of the step's events are out. */
void f2mc8_change_clocks(f2mc8 *m);

/*
 * To be called between two steps while the processor sleeps. If something wakes it, it is
 * awake as soon as the flash is.
 */
void f2mc8_look_for_wakers(f2mc8 *m);
void f2mc8_wake(f2mc8 *m);

/* What blocks have assumed, for the marks of a step. */
static inline void f2mc8_take_marks(f2mc8 *m, struct work *w)
{
    if (m->assuming != 0) {
        w->info.assumed[0] |= m->assuming;
        m->assuming = 0;
    }
}

/* Hands out everything that is due by then, the earliest first. */
void f2mc8_deliver(f2mc8 *m, struct work *w, uint64_t until_ps);
/* To be called when an event, or a change of the board's side, was added or taken away. */
void f2mc8_find_next(f2mc8 *m);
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

static inline bool f2mc8_log_is_full(const f2mc8 *m)
{
    return LOG_ROOM - LOG_MARGIN < m->log_count;
}

/*
 * ---- What blocks may use ----
 *
 * A service that changes anything does nothing during m->rehearsal, when writes are
 * tried out for admit.
 */

/* As f2mc8_assume does, in functions that get a const machine or have the step's work. */
static inline void f2mc8_rests_on(struct work *w, uint32_t point)
{
    w->info.assumed[point / 64] |= (uint64_t)1 << (point % 64);
}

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

/*
 * Clocks to count: the machine clock, and the prescaler's outputs, MN702-00009 p. 55-59.
 * TIMEBASE(n), 24 at most, has an edge whenever the time-base counter has counted 2^n
 * cycles of the source clock, p. 88-90; SUB_CR(n) after 2^n cycles of the sub-CR clock, 16
 * at most.
 */
enum clock {
    MCLK, MCLK_2, MCLK_4, MCLK_8, MCLK_16, MCLK_32,
    FIRST_TIMEBASE = 16,
    FIRST_SUB_CR = 48
};
#define TIMEBASE(n) ((enum clock)(FIRST_TIMEBASE + (n)))
#define SUB_CR(n) ((enum clock)(FIRST_SUB_CR + (n)))

/*
 * The edges at which these clocks count are numbered from the end of the last reset,
 * where all of them had number 0. f2mc8_edges gives the last one at or before a time,
 * which can't be later than f2mc8_now, nor before the present step. The next edge but k is
 * then at f2mc8_edge_time(m, clock, f2mc8_edges(m, clock, time) + 1 + k).
 *
 * A change of rate leaves the numbers alone. If the time-base counter is cleared, a tap's
 * next edge comes a whole period later, and has the next number. The sub-CR clock's edges
 * start again from 0 when it is switched on again. The time of an edge of a clock that has
 * stopped is NEVER, which f2mc8_book takes.
 */
uint64_t f2mc8_edges(const f2mc8 *m, enum clock clock, uint64_t time_ps);
uint64_t f2mc8_edge_time(const f2mc8 *m, enum clock clock, uint64_t edge);
/*
 * The first edge that the caller can still count. That is one after f2mc8_now, but for a
 * write: it acts before what is due at the very end of its instruction, so that comes next.
 */
uint64_t f2mc8_next_edge(const f2mc8 *m, enum clock clock);
/*
 * In clock, after CLOCK_TIMEBASE_CLEARED: whether the output of TIMEBASE(n), n > 0, was low. A
 * clear sets all bits of the counter to 1, MN702-00009 p. 97, so that may have been an edge.
 * It has no number here.
 */
bool f2mc8_was_low(const f2mc8 *m, enum clock clock);

/* What has happened when a block's clock is called. */
enum clock_change {
    CLOCK_RATE = 1,                /* the machine clock or the source clock is another one now */
    CLOCK_TIMEBASE_CLEARED = 2,
    CLOCK_SUB_CR = 4,              /* it was switched on or off */
    CLOCK_MAIN_CR = 8,             /* it was trimmed, whether or not it is the source */
    CLOCK_SLEEP = 16,
    CLOCK_AWAKE = 32,
    CLOCK_CRYSTAL_PINS = 64        /* the crystal got its pins, or lost them */
};

/*
 * For the blocks that control the clocks. In write a change is made at once, in event when
 * the instruction ends whose time has been worked out already. halves is only for the PLL.
 */
void f2mc8_set_source(f2mc8 *m, enum source source, uint32_t halves, uint32_t divider);
void f2mc8_trim_main_cr(f2mc8 *m, int32_t coarse, int32_t fine);       /* so many steps faster */
void f2mc8_run_sub_cr(f2mc8 *m, bool on);
void f2mc8_clear_timebase(f2mc8 *m);
/*
 * MN702-00009 p. 606: the block that has SYSC gives the crystal its pins, in write, or takes
 * them back. The clock controller says whether main clock mode is selected or in use, and
 * while it is they may not be taken. A reset takes them back, and nothing needs them then.
 */
void f2mc8_give_crystal_pins(f2mc8 *m, bool on);
void f2mc8_need_crystal(f2mc8 *m, bool on);
/* What trimming would make of the main CR clock, in Hz. It can be out of all reason. */
int64_t f2mc8_trimmed(const f2mc8 *m, int32_t coarse, int32_t fine);
/* The frequency of a source clock as it is trimmed now, doubled, as some come out halved. */
uint64_t f2mc8_twice_hz(const f2mc8 *m, enum source source, uint32_t halves);
/* Whether flash is switched off while the processor sleeps: MN702-00009 p. 36. */
void f2mc8_set_deep_standby(f2mc8 *m, bool on);

/* The step rests on that point of docs/assumptions.md. */
void f2mc8_assume(f2mc8 *m, enum assumption point);

/* Bits that the documents leave open: from the seed. */
uint8_t f2mc8_undefined(f2mc8 *m);

/*
 * By how many steps this value of CRTH (0) or CRTL (1) makes the main CR clock faster than the
 * factory's does. A higher value makes it slower, MN702-00009 p. 585-586.
 */
static inline int32_t f2mc8_trim_steps(const f2mc8 *m, uint32_t reg, uint8_t trim)
{
    return (m->factory[reg] & TRIM) - (trim & TRIM);
}

/* A command to program or erase flash runs. No clock mode or standby then: MN702-00009 p. 560. */
static inline bool f2mc8_flash_is_busy(const f2mc8 *m)
{
    return m->flash_busy;
}

/* A byte of flash as a reset copies it to a register, and whether an image or a program has
 * said what it is: erasing it counts. */
bool f2mc8_stored(const f2mc8 *m, uint16_t addr, uint8_t *byte);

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
/*
 * The processor sleeps from the end of the step until f2mc8_wakers. If there are some already,
 * it doesn't: MN702-00009 p. 42.
 */
void f2mc8_sleep(f2mc8 *m);

/*
 * Pins. A port says for all of its pins at once what it wants: these low, these high, the
 * others released. It has a pin only while no block claims it: MN702-00009 p. 84. An
 * open-drain pin is never driven high, whoever wants it.
 */
void f2mc8_drive(f2mc8 *m, uint32_t port, uint8_t low, uint8_t high);
/* The pull-up resistors of a port that are switched on. */
void f2mc8_pull_up(f2mc8 *m, uint32_t port, uint8_t pins);
/*
 * The pins of a port whose inputs are switched off, as AIDRL does. For a port read and for
 * every block they are low then, whatever level they have: 002-04627 p. 34-36. So a block
 * that samples a pin or listens to it has nothing to do about AIDRL.
 */
void f2mc8_close_inputs(f2mc8 *m, uint32_t port, uint8_t pins);

/*
 * A block names a pin by its role in struct use. One that it has claimed is released until
 * it drives it, to F2MC8_LOW, _HIGH or _RELEASED. A second claim of the same pin ends the
 * run after the step: no block has to look out for that. Until one of the two gives it up,
 * the pin has the level of whoever drove it last. f2mc8_claim_at claims it with a level, so that
 * it isn't released in between.
 */
void f2mc8_claim(f2mc8 *m, const struct use *u, uint32_t role, bool on);
void f2mc8_claim_at(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level);
void f2mc8_drive_pin(f2mc8 *m, const struct use *u, uint32_t role, uint32_t level);
/*
 * Whether pin is called for each change. A reset ends that, and all claims. It returns the level
 * from which the changes go on, as pin would be told it: F2MC8_LOW, _HIGH or _FLOATING.
 */
uint32_t f2mc8_listen(f2mc8 *m, const struct use *u, uint32_t role, bool on);

/*
 * The level that a block sees at f2mc8_now, true for high. If the pin floats, the run ends
 * after the step, or it is a note, and the bit comes from the seed. A conflict gives such a bit
 * too: it ends the run after the step, even if it is over by then.
 */
bool f2mc8_sample(f2mc8 *m, const struct use *u, uint32_t role);
/*
 * The pins of a port that some block has claimed: a bit for each, whatever that block does to
 * it. For admit and peek of a register that shows the port, where a pin that the port drives
 * gives the latch and one that a peripheral has gives its level, MN702-00009 p. 84. It
 * changes nothing. Within a step it answers for the time before the step's writes, as reads do.
 */
uint8_t f2mc8_claimed(const f2mc8 *m, uint32_t port);
/*
 * Pins of a port that somebody outside the chip follows, or has ever connected anything to. In
 * reset that includes what the board does during the waits, which is still to be made.
 */
uint8_t f2mc8_followed(const f2mc8 *m, uint32_t port);
/*
 * The same for a register that shows a pin: the first in admit, for each pin, and the
 * second in peek. They take a pin's number.
 */
bool f2mc8_admit_pin(const f2mc8 *m, struct work *w, uint32_t pin);
bool f2mc8_peek_pin(const f2mc8 *m, uint32_t pin);
/* For several pins of a port at once, a bit for each. The other bits of a peek are 0. */
bool f2mc8_admit_pins(const f2mc8 *m, struct work *w, uint32_t port, uint8_t pins);
uint8_t f2mc8_peek_pins(const f2mc8 *m, uint32_t port, uint8_t pins);
/* Whether these pins show these bits, with no chance in it: none floats or is in a conflict. */
bool f2mc8_pins_are(const f2mc8 *m, uint32_t port, uint8_t pins, uint8_t bits);

/* ---- Pins, for the core ---- */

/* No pin has another side than its own yet. */
void f2mc8_build_pins(f2mc8 *m);
/*
 * A reset takes them from everybody at once: MN702-00009 p. 62. These are low from then on, a
 * bit for each pin of a port. The board's side stays.
 */
void f2mc8_release_pins(f2mc8 *m, const uint8_t *low);
/* A caller's reset also forgets conflicts that are over. */
void f2mc8_forget_pin_trouble(f2mc8 *m);
/* When the first change that waits is due, or NEVER, and that change made. */
uint64_t f2mc8_board_due(const f2mc8 *m);
void f2mc8_change_board(f2mc8 *m);
/*
 * At the end of a step. Whoever answers what the chip has done to its pins can do so only now. So a conflict
 * that an event has begun inside the step, and that is still there, counts from now on. One that was there
 * at `begun`, when the step began, has lasted.
 */
void f2mc8_let_answer(f2mc8 *m, uint64_t begun);
/* What pins.trouble or pins.moved_first is about, for the end of a run. */
uint32_t f2mc8_tell_pin_trouble(f2mc8 *m, struct work *w);
/* The pin that it would name. */
uint32_t f2mc8_pin_in_trouble(const f2mc8 *m);
uint32_t f2mc8_tell_moved(f2mc8 *m, struct work *w);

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

uint64_t f2mc8_next_random(uint64_t *state);

/* RAM as after a power-on: seeded values that count as unwritten. */
void f2mc8_scramble_ram(f2mc8 *m);

/* Copy a caller's struct, which starts with its size, in or out. */
bool f2mc8_take(void *to, size_t to_size, const void *from);
bool f2mc8_can_give(const void *to);
void f2mc8_give(void *to, const void *from, size_t from_size);

#endif
