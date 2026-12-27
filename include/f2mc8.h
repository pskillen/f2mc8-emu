#ifndef F2MC8_H
#define F2MC8_H

/* libf2mc8: a software emulator of the F2MC-8FX processor and the MB95630H series. */

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- The library ------------------------------------------------------------------------------------------------ */

/* Raised when a caller built against an older header would break. Additions don't raise it. */
#define F2MC8_API 1

const char *f2mc8_version(void);
uint32_t f2mc8_api(void);
uint32_t f2mc8_fault(void);                /* 0; in a build with a deliberate fault, that fault's number */

/* sizeof of a struct below as the library sees it, for bindings to check their layout; 0 if the number is unknown. */
#define F2MC8_SIZEOF_REGS     1u
#define F2MC8_SIZEOF_COUNTS   2u
#define F2MC8_SIZEOF_RUN      3u
#define F2MC8_SIZEOF_STOP     4u
#define F2MC8_SIZEOF_ACCESS   5u
#define F2MC8_SIZEOF_STEP     6u
#define F2MC8_SIZEOF_LOG      7u
size_t f2mc8_sizeof(uint32_t which);

/* Every function that returns int returns one of these. On an error nothing has changed. */
#define F2MC8_OK               0
#define F2MC8_E_ARG          (-1)          /* a null pointer, a number outside its range, an unknown name */
#define F2MC8_E_MEMORY       (-2)          /* an address where this chip has no memory of the kind needed */
#define F2MC8_E_UNSUPPORTED  (-3)          /* a valid request that this version, or this chip, doesn't offer */
#define F2MC8_E_NOMEM        (-4)
#define F2MC8_E_FULL         (-5)          /* there is no place left in a list of fixed length */

#define F2MC8_NO_TIME        UINT64_MAX    /* time_ps on chip "cpu", which keeps no time */
#define F2MC8_NO_REQUEST     UINT32_MAX

/*
 * Structs that a caller passes start with `size`, set by the caller to its own sizeof. The library reads and writes no
 * more than that; fields it doesn't get are taken as 0. New fields go at the end. All reserved fields are 0.
 */

/* ---- A machine -------------------------------------------------------------------------------------------------- */

typedef struct f2mc8 f2mc8;

/*
 * chip: "mb95f636k" and its siblings, or "cpu": the bare processor with 64 KB of plain memory, for tests.
 * The new machine has had no reset: flash is blank, RAM and undefined values come from the seed. Registers and clocks
 * are as after one.
 */
int f2mc8_create(const char *chip, uint64_t seed, f2mc8 **out);
void f2mc8_destroy(f2mc8 *m);              /* null is allowed */

#define F2MC8_OPT_STACK_FLOOR 1u           /* a push below this address is trouble; 0, the default: no floor */
/* Chips only, and only before the first reset or run: after that they give F2MC8_E_UNSUPPORTED. */
#define F2MC8_OPT_TIME_FROM   2u           /* the count that drives time: one of these two */
#define F2MC8_TIME_TABLE      0            /* cycles, the default */
#define F2MC8_TIME_EXTRAS     1            /* cycles_with_extras */
#define F2MC8_OPT_MAIN_CR_HZ  3u           /* 1,000,000 to 100,000,000; 4,000,000 by default */
#define F2MC8_OPT_SUB_CR_HZ   4u           /* 10,000 to 1,000,000; 100,000 by default */
#define F2MC8_OPT_CRYSTAL_HZ  5u           /* 1,000,000 to 100,000,000, on the main clock's pins; 0, the default, can only
                                              be read: there is none */
/* What one step of CRTH and of CRTL takes off the main CR clock: 0 to 1,000,000. */
#define F2MC8_OPT_COARSE_STEP_HZ  6u       /* 260,000 by default */
#define F2MC8_OPT_FINE_STEP_HZ    7u       /* 17,000 by default */
/* From here on they can be set at any time. */
#define F2MC8_OPT_UNKNOWN_FLASH   8u       /* what a reset leaves where it interrupts a program or erase command: */
#define F2MC8_UNKNOWN_OLD       0          /* the byte that was there, */
#define F2MC8_UNKNOWN_ERASED    1          /* 0xFF, */
#define F2MC8_UNKNOWN_INTENDED  2          /* what the command was to leave, */
#define F2MC8_UNKNOWN_RANDOM    3          /* a value from the seed: the default, */
#define F2MC8_UNKNOWN_CHANGING  4          /* or another such value at each reading */
#define F2MC8_OPT_FLASH_TIME      9u       /* how long commands take, 002-04627 p. 89: */
#define F2MC8_FLASH_TYPICAL     0          /* the default */
#define F2MC8_FLASH_SLOWEST     1
#define F2MC8_FLASH_SEEDED      2          /* anything between the two */
/* Stops the run at what the manual forbids, or leaves doubtful, though the chip may well take it: F2MC8_STOP_STRICT.
   A mask with bit n - 1 for rule n below; 0, the default: none. At any time. */
#define F2MC8_OPT_STRICT          11u
#define F2MC8_STRICT_SWRE0_BEFORE_WRE  1u  /* SWRE0 opens a sector while FSR:WRE is 0, MN702-00009 p. 579 */
#define F2MC8_STRICT_RESET_NOT_ENABLED 2u  /* the reset command to a bank that SWRE0 doesn't enable, p. 540 */
#define F2MC8_STRICT_SWRE0_WHILE_BUSY  3u  /* SWRE0 closes a sector while a program or erase command runs */
#define F2MC8_STRICT_BROKEN_SEQUENCE   4u  /* the writes of a command aren't continuous, p. 549 */
#define F2MC8_STRICT_SWAP_WITH_IRQ     5u  /* FSR:SSEN changes while a flash interrupt is enabled, p. 559 */
#define F2MC8_STRICT_PLLC_IN_PLL_MODE  6u  /* a write to PLLC in the main CR PLL clock mode, p. 29 */
#define F2MC8_STRICT_RULES             6u
/* This one only before the first reset or run, and before an image is loaded: CRTDA, CRTH and CRTL, 8 bits each from the
   top, of a chip for which the image has none. 0x101410 by default. */
#define F2MC8_OPT_FACTORY_TRIM   10u
int f2mc8_set_option(f2mc8 *m, uint32_t option, int64_t value);
int f2mc8_get_option(const f2mc8 *m, uint32_t option, int64_t *value);

/* ---- Registers and counts --------------------------------------------------------------------------------------- */

typedef struct f2mc8_regs {
    uint32_t size;
    uint16_t a, t, ix, ep, sp, pc;
    uint8_t rp, dp, h, i, il, n, z, v, c;  /* il 0 to 3, rp 0 to 31, dp 0 to 7, the others 0 or 1 */
    uint8_t reserved[3];
} f2mc8_regs;

int f2mc8_get_regs(const f2mc8 *m, f2mc8_regs *regs);
/* Also makes a machine runnable that hasn't started, and wakes one that sleeps. Keeps what is known about the previous
   instruction. */
int f2mc8_set_regs(f2mc8 *m, const f2mc8_regs *regs);
/* Whether the processor sleeps, 0 or 1. To set 1 puts it back to sleep, for a caller that has set its registers in
   between. A request that is there still wakes it; one that has come and gone in between doesn't, so look whether
   `interrupts` has moved. Setting 1 gives F2MC8_E_UNSUPPORTED on chip "cpu" and before a start. */
int f2mc8_get_asleep(const f2mc8 *m, uint32_t *asleep);
int f2mc8_set_asleep(f2mc8 *m, uint32_t asleep);
/* Forgets the previous instruction, as if the present state had been there for long. */
int f2mc8_forget(f2mc8 *m);

typedef struct f2mc8_counts {
    uint32_t size;
    uint32_t lowest_sp;                    /* lowest address pushed to since the last reset, or since
                                              f2mc8_restart_lowest_sp; 0x10000: none */
    uint64_t cycles;                       /* table count since creation, resets and interrupt entries included */
    uint64_t cycles_with_extras;           /* the same with every known extra at one cycle */
    uint64_t instructions;
    uint64_t interrupts;
    uint64_t resets;
    uint64_t time_ps;                      /* picoseconds since creation, the waits of resets included; after
                                              213 days it starts again at 0 */
    uint64_t cycles_asleep;                /* of the machine clock, while the processor slept; not in cycles */
    uint64_t reset_ps;                     /* the exact time_ps of the last reset itself, before its waits: when a
                                              block did it, the write that did it ended, or f2mc8_reset was called */
} f2mc8_counts;

int f2mc8_get_counts(const f2mc8 *m, f2mc8_counts *counts);
int f2mc8_restart_lowest_sp(f2mc8 *m);

/* ---- Memory, from outside --------------------------------------------------------------------------------------- */

/* The chip's address space. A range must not pass 0xFFFF. */
int f2mc8_load(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n);        /* an image: flash only. Not while a
                                                                                  program erases or writes it, or has
                                                                                  swapped sectors: E_UNSUPPORTED */
int f2mc8_peek(const f2mc8 *m, uint32_t addr, uint8_t *data, size_t n);        /* RAM, flash and 0x0078 */
int f2mc8_poke(f2mc8 *m, uint32_t addr, const uint8_t *data, size_t n);        /* RAM and 0x0078 */

#define F2MC8_MEM_KIND     0x07u           /* mask for the four kinds */
#define F2MC8_MEM_NONE     0x00u
#define F2MC8_MEM_IO       0x01u
#define F2MC8_MEM_RAM      0x02u
#define F2MC8_MEM_FLASH    0x03u
#define F2MC8_MEM_WRITTEN  0x08u           /* loaded, poked, or written by the program */
#define F2MC8_MEM_RUN      0x10u           /* has been executed, as opcode or operand */
#define F2MC8_MEM_UNKNOWN  0x20u           /* flash where a reset has interrupted a program or erase command */
#define F2MC8_MEM_ERASED   0x40u           /* flash that a program has erased, and nothing has written since */
int f2mc8_mem_info(const f2mc8 *m, uint32_t addr, uint8_t *info, size_t n);

/* Chip "cpu" only: its 65,536 bytes, to read and write directly between calls; null for other chips.
   The byte at 0x0078 is unused here: use f2mc8_peek and f2mc8_poke, or rp and dp. A write here goes past what is known
   about a stacked H, so assumption 1 or 2 can be marked for a byte that was replaced; f2mc8_forget ends that. */
uint8_t *f2mc8_memory(f2mc8 *m);

/* ---- Reasons to stop ------------------------------------------------------------------------------------------- */

/* Below 32: what the caller asked for, or a plain result. */
#define F2MC8_STOP_NONE              0u
#define F2MC8_STOP_CYCLES            1u    /* max_cycles reached */
#define F2MC8_STOP_INSTRUCTIONS      2u    /* max_instructions reached */
#define F2MC8_STOP_PC                3u    /* the instruction at stop_pc is about to run */
#define F2MC8_STOP_LOG_FULL          4u    /* take the log, then run on */
#define F2MC8_STOP_NOT_STARTED       5u    /* no reset yet, or the last one found no valid start */
#define F2MC8_STOP_TIME              6u    /* until_ps reached */
#define F2MC8_STOP_RESET             7u    /* the program or a watchdog reset the chip: detail has the cause. The
                                              reset has happened, and the next run starts from the vector */
#define F2MC8_STOP_ASLEEP            8u    /* the processor sleeps, and nothing will wake it */
#define F2MC8_STOP_PIN               9u    /* a watched pin has changed: detail is the first one. Run on after it. See
                                              F2MC8_RUN_ANNOUNCES too */

/* From 32: trouble. */
#define F2MC8_STOP_UNDEFINED_OPCODE 32u
#define F2MC8_STOP_DIVIDE_BY_ZERO   33u
#define F2MC8_STOP_FETCH_UNWRITTEN  34u    /* code from flash or RAM that nothing wrote */
#define F2MC8_STOP_FETCH_FORBIDDEN  35u    /* code from I/O or from where there is no memory */
#define F2MC8_STOP_READ_UNWRITTEN   36u    /* RAM read before anything wrote it */
#define F2MC8_STOP_NO_MEMORY        37u    /* data access where there is no memory */
#define F2MC8_STOP_UNBUILT          38u    /* a register or block that this version lacks */
#define F2MC8_STOP_UNBUILT_READ     39u    /* such a register read, never written, reset value known */
#define F2MC8_STOP_UNBUILT_MODE     40u    /* a mode that a block lacks */
#define F2MC8_STOP_RESERVED_SETTING 41u    /* a register value that the manual reserves or forbids */
#define F2MC8_STOP_STACK_FLOOR      42u
#define F2MC8_STOP_PIN_CONFLICT     43u    /* a pin, the detail, is driven low and high at once */
#define F2MC8_STOP_PIN_FLOATING     44u    /* the level of a pin, the detail, was needed, and nothing decides it */
#define F2MC8_STOP_FLASH_UNKNOWN    45u    /* a byte with F2MC8_MEM_UNKNOWN was read or run; noted by default */
#define F2MC8_STOP_FLASH_BUSY       46u    /* code or a vector in a bank that is being programmed or erased */
#define F2MC8_STOP_FLASH_IGNORED    47u    /* a write to flash that the chip ignores: detail says why. If noted, it does */
#define F2MC8_STOP_FLASH_COMMAND    48u    /* a write to flash that is no command, or no part of the one begun */
#define F2MC8_STOP_TRIM_LOST        49u    /* a reset found the trim of the main CR clock erased by a program */
#define F2MC8_STOP_STRICT           50u    /* a rule of F2MC8_OPT_STRICT, which is the detail */

/* Details of FLASH_IGNORED */
#define F2MC8_FLASH_NO_WRE       1u        /* FSR:WRE is 0 */
#define F2MC8_FLASH_NOT_ENABLED  2u        /* by SWRE0, or not any more */
#define F2MC8_FLASH_IS_BUSY      3u
#define F2MC8_FLASH_PROTECTED    4u        /* 0x01 at 0xFFFC: only a chip erase is left */
#define F2MC8_FLASH_FLAG_CLEARED 5u        /* a job's flag was cleared, and no reset command came since */
/* and of FLASH_COMMAND */
#define F2MC8_FLASH_NO_COMMAND   1u
#define F2MC8_FLASH_OTHER_BANK   2u        /* than the writes before it */
#define F2MC8_FLASH_TWO_BYTES    3u        /* by one instruction */
/* and of NOT_STARTED after a reset. 0: there was none */
#define F2MC8_START_MODE         1u        /* value is the mode byte, which isn't 0 */
#define F2MC8_START_CHANGING     2u        /* the mode byte or the reset vector is another one at each reading */

/*
 * Trouble normally means that a step didn't happen, and `access` says which access was at fault. If that is 0, the
 * trouble came from what has happened already, and `detail` is a pin:
 * - PIN_CONFLICT, told before every step as long as it lasts, and once if it is over;
 * - RESERVED_SETTING: two peripherals want to drive that pin, told as long as they do;
 * - PIN_FLOATING: a peripheral has read that pin by itself, told once.
 */

typedef struct f2mc8_stop {
    uint32_t size;
    uint32_t reason;
    uint32_t detail;                       /* depends on the reason; 0 if it has none */
    uint16_t pc;                           /* of the step that didn't happen */
    uint16_t addr;                         /* the address in question */
    uint8_t opcode;                        /* the byte at pc, if that is memory */
    uint8_t access;                        /* F2MC8_READ, _WRITE or _FETCH; 0 if none */
    uint8_t value;                         /* what was to be written; of a read of floating pins: their bits in the port */
    uint8_t reserved[5];
    uint64_t cycles;
    uint64_t cycles_with_extras;
    uint64_t time_ps;
} f2mc8_stop;

#define F2MC8_READ   1u
#define F2MC8_WRITE  2u
#define F2MC8_FETCH  3u

const char *f2mc8_reason_name(uint32_t reason);                                /* "divide-by-zero"; "" if unknown */
const char *f2mc8_register_name(const f2mc8 *m, uint32_t addr);                /* "PDR0"; "" if it has no name */

/* A trouble reason either stops the run or is counted and passed over. */
#define F2MC8_POLICY_STOP  0u
#define F2MC8_POLICY_NOTE  1u
int f2mc8_set_policy(f2mc8 *m, uint32_t reason, uint32_t policy);              /* E_UNSUPPORTED: can't be passed over */
int f2mc8_note_count(const f2mc8 *m, uint32_t reason, uint64_t *count);
/* How often the run relied on point `number` of the list of assumptions. */
int f2mc8_assumed_count(const f2mc8 *m, uint32_t number, uint64_t *count);

/* ---- Running ---------------------------------------------------------------------------------------------------- */

#define F2MC8_RESET_POWER_ON  0u
#define F2MC8_RESET_PIN       1u
#define F2MC8_RESET_WATCHDOG  2u           /* these two are also the detail of F2MC8_STOP_RESET */
#define F2MC8_RESET_SOFTWARE  3u
#define F2MC8_RESET_LOW_VOLTAGE 4u         /* as POWER_ON */

typedef struct f2mc8_run_args {
    uint32_t size;
    uint32_t flags;
    uint64_t max_cycles;                   /* table count, from this call on; cycles asleep count too; 0: no limit */
    uint64_t max_instructions;             /* 0: no limit */
    uint16_t stop_pc;                      /* used with F2MC8_RUN_STOP_PC */
    uint16_t stop_sp;                      /* used with F2MC8_RUN_STOP_SP: stop_pc counts only with this SP */
    uint32_t reserved;
    uint64_t until_ps;                     /* stop at the first boundary at or after this time_ps; 0: no limit */
} f2mc8_run_args;

#define F2MC8_RUN_STOP_PC  1u
#define F2MC8_RUN_STOP_SP  2u
#define F2MC8_RUN_GOES_ON  4u              /* goes on with an earlier run: stop_pc also counts where it starts, and a
                                              sleep as long as it has been */
#define F2MC8_RUN_PAUSES   8u              /* until_ps is only a pause, after which the caller goes on: it is no limit
                                              that lets a processor sleep for more than 10 seconds */
#define F2MC8_RUN_ANNOUNCES 16u            /* trouble with a pin isn't told, but ends the run with F2MC8_STOP_PIN and 1 in
                                              value; detail is the pin. The caller can move pins at that moment, and the
                                              next run without this flag tells what is left */

/*
 * What happens between two steps, in this order:
 * 1. A run ends if it has to: not started, a reset by a block, log full, a watched pin that has changed, trouble with
 *    a pin, max_cycles, max_instructions, until_ps. So the run in which a block reset the chip says so, whatever else
 *    it meets, and no other run does. A conflict that the caller ends before the next run, at the moment at which it
 *    began, is none. One that an event of the last step has begun counts from the end of that step.
 * 2. One step: an interrupt entry if one is due, otherwise the end of the run at stop_pc, otherwise one instruction.
 *    While the processor sleeps, time goes on to the next event instead. Reads see the chip as it was when the step
 *    began, and what a read does besides, such as clearing a flag, is done with it.
 * 3. All events of the blocks, and changes of the board's side of a pin, that are due before the step ends, the
 *    earliest first. Each acts at its own time. At one time the board comes first.
 * 4. The step's writes to registers. A bit instruction sets or clears its bit in what the register holds by now. If an
 *    event of 3 has reset the chip, these writes are lost.
 * 5. The events that are due when the step ends.
 *
 * After F2MC8_STOP_LOG_FULL and F2MC8_STOP_PIN the next run goes on where the last one was: stop_pc also counts where
 * it starts, unless registers or memory were set in between.
 */

/* One of max_cycles, max_instructions and until_ps must be given; until_ps is refused with F2MC8_E_UNSUPPORTED on chip
   "cpu". A processor that sleeps for 10 seconds of a run under max_instructions alone counts as F2MC8_STOP_ASLEEP.
   F2MC8_OK whenever the machine ran, whatever the reason in `stop`. */
int f2mc8_run(f2mc8 *m, const f2mc8_run_args *args, f2mc8_stop *stop);

typedef struct f2mc8_access {
    uint16_t addr;
    uint8_t value;                         /* of a write that a reset forestalls: what would have been written */
    uint8_t kind;                          /* F2MC8_READ or F2MC8_WRITE */
    uint8_t rmw;                           /* 0 or 1, from the bus list's row */
    uint8_t reserved[3];
} f2mc8_access;

#define F2MC8_STEP_STOPPED      0u         /* nothing happened */
#define F2MC8_STEP_INSTRUCTION  1u
#define F2MC8_STEP_INTERRUPT    2u
#define F2MC8_STEP_RESET        3u
#define F2MC8_STEP_SLEPT        4u         /* time went on to the next event */

#define F2MC8_BUS_MAX 8u

typedef struct f2mc8_step_info {
    uint32_t size;
    uint32_t kind;
    uint32_t request;                      /* F2MC8_NO_REQUEST unless kind is INTERRUPT */
    uint32_t cycles;                       /* table count of this step */
    uint32_t extras;                       /* known extras of this step */
    uint8_t opcode;
    uint8_t length;                        /* 0 unless kind is INSTRUCTION */
    uint8_t bus_count;
    uint8_t reserved;
    f2mc8_access bus[F2MC8_BUS_MAX];
    uint64_t assumed[2];                   /* bit n of the 128: relied on point n of the list of assumptions */
} f2mc8_step_info;

#define F2MC8_DO_NEXT         0u           /* take a due request, otherwise run one instruction, or sleep on */
#define F2MC8_DO_INSTRUCTION  1u           /* run one instruction, whatever is due; this and the next wake it */
#define F2MC8_DO_INTERRUPT    2u           /* enter the interrupt `request`, whatever is due */

/* info and stop may be null. */
/* A step that meets trouble doesn't happen: kind is STOPPED, and stop says why. Nor does one while the log is full,
   while a pin is in conflict, or the first one after a reset that a block caused or a change of a watched pin. The
   reasons are those of f2mc8_run. */
int f2mc8_step(f2mc8 *m, uint32_t what, uint32_t request, f2mc8_step_info *info, f2mc8_stop *stop);
/* With no valid mode byte the reset still happens; stop then has reason NOT_STARTED, otherwise NONE. Resets log changes
 * of pins too, and don't tell of a full log: take the log now and then if you reset many times without a run. */
int f2mc8_reset(f2mc8 *m, uint32_t cause, f2mc8_step_info *info, f2mc8_stop *stop);

/* The request that would be taken before the next instruction, or F2MC8_NO_REQUEST. Changes nothing. */
int f2mc8_irq_due(const f2mc8 *m, uint32_t *request);
/* Chip "cpu" only: bit n of requests is request n; levels has 24 entries of 0 to 3. They stay until changed. */
int f2mc8_set_irq(f2mc8 *m, uint32_t requests, const uint8_t *levels);

/* ---- The log ---------------------------------------------------------------------------------------------------- */

#define F2MC8_LOG_REGISTER  1u             /* a write to a logged register: addr, value */
#define F2MC8_LOG_PIN       2u             /* a recorded or watched pin changed: id is the pin, value the chip's side */

typedef struct f2mc8_log_entry {
    uint32_t kind;
    uint32_t id;
    uint64_t cycles;                       /* both counts: at the end of the instruction */
    uint64_t cycles_with_extras;
    uint64_t time_ps;                      /* the same, but for what a block did by itself: when it did it. Pins that
                                              a reset releases: when it began */
    uint16_t pc;                           /* the instruction that did it; for a block or a reset, the next one */
    uint16_t addr;
    uint32_t value;
} f2mc8_log_entry;

/* A command to flash that a program has given: see f2mc8_log_flash. id is one of these, addr as without a swap. */
#define F2MC8_LOG_FLASH     3u
#define F2MC8_FLASH_PROGRAMS   1u          /* it began: addr, and the byte in value */
#define F2MC8_FLASH_PROGRAMMED 2u          /* it is over */
#define F2MC8_FLASH_GAVE_UP    3u          /* the byte had 0 where 1 was wanted, or it was made to fail: addr and the
                                              byte, or for an erase addr 0 and the sectors */
#define F2MC8_FLASH_ERASES     4u          /* value: bit n for SAn; again when a sector is added */
#define F2MC8_FLASH_ERASED     5u
#define F2MC8_FLASH_CUT        6u          /* a reset came in between: addr and the byte, or addr 0 and the sectors */
int f2mc8_log_flash(f2mc8 *m, uint32_t on);

/*
 * Makes the next command of a kind fail, as a worn or faulty chip's may: it gives up after the slowest time that it
 * can take, DQ5 and FSR3:HANG go up, then PGMTO, ERSTO or CERTO, and it waits for the reset command. addr: the byte of
 * a program command, or any address of a sector that an erase takes; F2MC8_ANY_ADDRESS: the next one. One can wait of
 * each kind. It waits across resets, and is part of a snapshot.
 */
#define F2MC8_FAIL_NONE     0u             /* takes both back; addr is ignored */
#define F2MC8_FAIL_PROGRAM  1u
#define F2MC8_FAIL_ERASE    2u             /* of sectors, or of the chip */
#define F2MC8_ANY_ADDRESS   0x10000u
int f2mc8_fail_flash(f2mc8 *m, uint32_t what, uint32_t addr);

#define F2MC8_READS_STOP  (-1)

/*
 * Log every write to one register, by address. If the register isn't built, writes are then allowed, and reads give
 * `reads` (0 to 255). With F2MC8_READS_STOP reads stay as they are without logging: F2MC8_STOP_UNBUILT_READ, by default
 * noted and giving the reset value, while the register still has a known one; F2MC8_STOP_UNBUILT after that. A register
 * that is built works as usual as well, and `reads` must be F2MC8_READS_STOP.
 */
int f2mc8_log_register(f2mc8 *m, uint32_t addr, int32_t reads);
int f2mc8_unlog_register(f2mc8 *m, uint32_t addr);

/* Moves up to `room` entries, oldest first, into `out`. entry_size is the caller's sizeof(f2mc8_log_entry). */
int f2mc8_log_take(f2mc8 *m, f2mc8_log_entry *out, size_t entry_size, size_t room, size_t *taken);

/* ---- Pins ------------------------------------------------------------------------------------------------------- */

/*
 * A pin has two sides. The chip drives it low or high or releases it, and may have a pull-up resistor on it. The board
 * does the same from outside, with a resistor in either direction. The level comes from both: driving beats a resistor.
 */
#define F2MC8_LOW       0u
#define F2MC8_HIGH      1u
#define F2MC8_RELEASED  2u                 /* of one side: it doesn't drive the pin, as with open drain and data 1 */
#define F2MC8_FLOATING  3u                 /* of the level: nothing drives the pin, and no resistor or two opposite ones */
#define F2MC8_CONFLICT  4u                 /* of the level: one side drives it low, the other high */

int f2mc8_pin_find(const f2mc8 *m, const char *name, uint32_t *pin);           /* datasheet names: "P05" */
const char *f2mc8_pin_name(const f2mc8 *m, uint32_t pin);                      /* "" if there is no such pin */
int f2mc8_pin_output(const f2mc8 *m, uint32_t pin, uint32_t *level);           /* the chip's side only */
int f2mc8_pin_level(const f2mc8 *m, uint32_t pin, uint32_t *level);

/*
 * The board drives the pin LOW or HIGH, or lets it go with RELEASED. Its resistor pulls LOW or HIGH, or is taken away
 * with RELEASED; it stays when the pin is driven. at_ps is the time_ps at which that happens, exactly; 0 or the present
 * time: at once. Up to 1,024 changes can wait, then F2MC8_E_FULL. A reset leaves the board's side alone.
 */
int f2mc8_pin_drive(f2mc8 *m, uint32_t pin, uint32_t level, uint64_t at_ps);
int f2mc8_pin_cancel(f2mc8 *m, uint32_t pin);                                  /* all of this pin that still wait */
int f2mc8_pin_pull(f2mc8 *m, uint32_t pin, uint32_t level, uint64_t at_ps);
/* A wire on the board between two pins: from now on both have one level, made from all sides of both. */
int f2mc8_pin_wire(f2mc8 *m, uint32_t pin, uint32_t other);

/* Both log each change of the chip's side with its time. A watched one also ends the run, after the step it was in. */
int f2mc8_pin_record(f2mc8 *m, uint32_t pin, uint32_t on);
int f2mc8_pin_watch(f2mc8 *m, uint32_t pin, uint32_t on);

/* ---- Without a program ---- */

/*
 * One access to the bus as an instruction of that many cycles makes it, 32 at most, with the processor held: all that
 * f2mc8_run says about one step holds, but nothing is fetched and no register of the processor changes. access has
 * kind READ or WRITE, addr, rmw for the read of a bit instruction, and the value to write; a read puts its own there.
 * The reason is F2MC8_STOP_NONE if it was made. Otherwise nothing has happened: it is trouble, or F2MC8_STOP_LOG_FULL,
 * _PIN or _RESET, which something before it has left to tell; then ask again. Trouble with a pin that came before
 * doesn't hold it up, as this access may end it: f2mc8_idle tells of what is left.
 */
int f2mc8_bus_access(f2mc8 *m, f2mc8_access *access, uint32_t cycles, f2mc8_stop *stop);

/*
 * Lets time pass, with the processor held and events coming as in f2mc8_run. Of args only max_cycles and until_ps
 * count, and flags that say something about an instruction are refused. Whether the machine has started, sleeps, or
 * has a request to take doesn't matter. These cycles are cycles_asleep.
 */
int f2mc8_idle(f2mc8 *m, const f2mc8_run_args *args, f2mc8_stop *stop);

/* Bit n: something holds request n now. */
int f2mc8_get_requests(const f2mc8 *m, uint32_t *requests);

/* ---- Snapshots ---- */

/*
 * The whole machine as bytes: memory, blocks, pins and what waits for them, counts, settings, and the log. data has
 * room for f2mc8_snapshot_size() bytes, and size says so.
 *
 * f2mc8_restore takes them back, into any machine of the same chip. One of another chip or another build of the
 * library is F2MC8_E_UNSUPPORTED; one that was damaged, F2MC8_E_ARG. Then nothing has changed.
 */
size_t f2mc8_snapshot_size(void);
int f2mc8_snapshot(const f2mc8 *m, void *data, size_t size);
int f2mc8_restore(f2mc8 *m, const void *data, size_t size);

#ifdef __cplusplus
}
#endif

#endif
