/*
 * Flash as a program sees it, MN702-00009 p. 537-580: the commands, the job that runs and its
 * status bits, the swap of two sectors, and the five registers. Times: 002-04627 p. 89.
 *
 * Reads of flash that has nothing to say but its bytes don't come here. A bank that shows its
 * status, and a byte that nobody can know, have no MAY_READ and no MAY_FETCH.
 *
 * Erase suspend is refused.
 */
#include <string.h>

#include "blocks.h"

/* FSR2, p. 563 */
#define PEIEN  0x80u
#define PGMEND 0x40u
#define PTIEN  0x20u
#define PGMTO  0x10u
#define EEIEN  0x08u
#define ERSEND 0x04u
#define ETIEN  0x02u
#define ERSTO  0x01u
#define FSR2_FLAGS (PGMEND | PGMTO | ERSEND | ERSTO)

/* FSR, p. 566 */
#define RDYIRQ   0x20u
#define RDY      0x10u
#define RESERVED 0x08u
#define IRQEN    0x04u
#define WRE      0x02u
#define SSEN     0x01u

/* FSR3, p. 571 */
#define CERS 0x10u
#define SERS 0x04u
#define PGMS 0x02u
#define HANG 0x01u

/* FSR4, p. 572 */
#define CEREND 0x40u
#define CTIEN  0x20u
#define CERTO  0x10u
#define FSR4_FLAGS (CEREND | CERTO)

/* The status bits in the place of data, p. 541 */
#define DQ7 0x80u
#define DQ6 0x40u
#define DQ5 0x20u
#define DQ3 0x08u
#define DQ2 0x04u
#define DQ_OPEN 0x13u              /* that no page describes */

#define SECTORS 0x07u              /* bits of SWRE0 */
#define SA(n) (1u << (n))
#define LOWER 1u                   /* the banks */
#define UPPER 2u

/* What a swap exchanges, p. 568. The same place is at the other address with these bits. */
#define SWAPPED_FIRST 0x1800u
#define SWAPPED_SIZE  0x0800u
#define SWAPPED_BITS  0xE000u
#define TOP_FIRST     (SWAPPED_FIRST ^ SWAPPED_BITS)

#define PROTECTION 0xFFFCu         /* p. 561 */
#define PROTECTED  0x01u

#define US 1000000u                /* in picoseconds */
#define MS 1000000000u
#define WINDOW (35u * US)          /* in which more sectors can be named, p. 554 */
#define LONGEST_PROGRAM (272u * US)
#define CONTINUOUS 100u            /* machine cycles between two writes of a command, assumption 59 */

/* How far a sequence of commands has come. */
enum step {
    READY, UNLOCKING, UNLOCKED, PROGRAMMING,           /* and what comes after AA, 55 and A0 */
    AGAIN, UNLOCKING_AGAIN, UNLOCKED_AGAIN,            /* after 80 */
    BYPASS, BYPASS_PROGRAMMING, BYPASS_LEAVING
};

/* What a write to flash does. */
enum act { NOTHING, GO_ON, RESET_COMMAND, PROGRAM, ERASE, ADD_SECTOR, ERASE_CHIP };

enum job { NO_JOB, A_PROGRAM, A_WINDOW, AN_ERASE, A_CHIP_ERASE };

enum { SLOT_BEGIN, SLOT_END, SLOTS_USED };

struct state {
    uint64_t ends;                 /* the job */
    uint16_t address;              /* of the byte being programmed, as without a swap */
    uint8_t value;
    uint8_t job, sectors;          /* those being erased */
    uint8_t shows;                 /* the banks that show their status */
    uint8_t hung;                  /* the job never ends, and has said so */
    uint8_t low;                   /* RDY */
    uint8_t toggles;               /* DQ6 and DQ2, as the next read gives them */
    uint8_t step, bypass;
    uint8_t side;                  /* the bank that the sequence is for */
    uint8_t fsr2, fsr, fsr4;       /* fsr without RDY */
    uint8_t enabled, locked;       /* SWRE0, and its bits that were written 0 */
    uint8_t cleared;               /* a flag was cleared after a job, and no reset command came since */
    uint8_t fails;                 /* the job was made to fail */
    uint64_t wrote;                /* the machine cycle of the last write of a command, */
    uint64_t interrupts;           /* and how many interrupts had been taken by then */
};

static const struct use *use_of(const f2mc8 *m)
{
    return &m->chip->uses[m->flash_use];
}

static bool has_flash(const f2mc8 *m)
{
    return m->chip != NULL && m->flash_use != NO_USE;
}

/* ---- Places ---- */

/* From the address that a program uses to the one that the same byte has without a swap, and back. */
static uint16_t place(const f2mc8 *m, uint32_t addr)
{
    const uint32_t first = addr & ~(SWAPPED_SIZE - 1);

    if (m->swapped && (first == SWAPPED_FIRST || first == TOP_FIRST))
        addr ^= SWAPPED_BITS;
    return (uint16_t)addr;
}

/* p. 538, for an address without a swap. */
static uint32_t sector_of(const f2mc8 *m, uint32_t addr)
{
    if (addr >= m->chip->flash[1].first)
        return SA(2);
    return addr < SWAPPED_FIRST ? SA(0) : SA(1);
}

static uint32_t banks_of(uint32_t sectors)
{
    return (sectors & (SA(0) | SA(1)) ? LOWER : 0) | (sectors & SA(2) ? UPPER : 0);
}

static struct area area_of(const f2mc8 *m, uint32_t sector)
{
    struct area area = m->chip->flash[sector == SA(2)];

    if (sector == SA(0))
        area.last = SWAPPED_FIRST - 1;
    else if (sector == SA(1))
        area.first = SWAPPED_FIRST;
    return area;
}

/* ---- Bytes that nobody can know ---- */

static bool has_bit(const uint8_t *bits, uint32_t addr)
{
    return bits[addr / 8] >> (addr % 8) & 1;
}

static void set_bit(uint8_t *bits, uint32_t addr, bool on)
{
    bits[addr / 8] = (uint8_t)((bits[addr / 8] & ~(1u << (addr % 8))) | on << (addr % 8));
}

bool f2mc8_is_unknown(const f2mc8 *m, uint32_t addr)
{
    return m->unknown != 0 && has_bit(m->is_unknown, addr);
}

bool f2mc8_is_changing(const f2mc8 *m, uint32_t addr)
{
    return m->unknown != 0 && has_bit(m->is_changing, addr);
}

bool f2mc8_is_erased(const f2mc8 *m, uint32_t addr)
{
    return m->flash_erased != 0 && !(m->info[addr] & F2MC8_MEM_WRITTEN) &&
           (m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH &&
           (m->flash_erased & sector_of(m, place(m, addr))) != 0;
}

/* The byte is what it is, and is read without a question from now on. */
void f2mc8_know(f2mc8 *m, uint32_t addr)
{
    if (!f2mc8_is_unknown(m, addr))
        return;
    set_bit(m->is_unknown, addr, false);
    set_bit(m->is_changing, addr, false);
    m->unknown--;
}

/* What an interrupted job has left there: f2mc8.h has the kinds. */
static void forget(f2mc8 *m, uint32_t addr, uint32_t kind, uint8_t intended, bool programs)
{
    uint8_t written = F2MC8_MEM_WRITTEN;

    switch (kind) {
    case F2MC8_UNKNOWN_OLD:
        written = m->info[addr] & F2MC8_MEM_WRITTEN;
        break;
    case F2MC8_UNKNOWN_ERASED:
        m->mem[addr] = 0xFF;
        written = 0;
        break;
    case F2MC8_UNKNOWN_INTENDED:
        m->mem[addr] = intended;
        written = programs ? F2MC8_MEM_WRITTEN : 0;
        break;
    default:
        m->mem[addr] = f2mc8_undefined(m);
        break;
    }
    m->info[addr] = (uint8_t)((m->info[addr] & ~(F2MC8_MEM_WRITTEN | MAY_READ | MAY_FETCH)) | written);
    if (!f2mc8_is_unknown(m, addr))
        m->unknown++;
    set_bit(m->is_unknown, addr, true);
    set_bit(m->is_changing, addr, kind == F2MC8_UNKNOWN_CHANGING);
}

/* Without a hand on the generator, as a look must change nothing. */
static uint8_t by_chance(const f2mc8 *m, uint16_t addr)
{
    uint64_t state = m->chance ^ m->time_ps * 0x10001u ^ addr;

    return (uint8_t)(f2mc8_next_random(&state) >> 56);
}

/* ---- What may be read at once ---- */

static void open_range(f2mc8 *m, struct area area, bool open)
{
    uint32_t addr;

    if (!open) {
        for (addr = area.first; addr <= area.last; addr++)
            m->info[addr] &= (uint8_t)~(MAY_READ | MAY_FETCH);
        return;
    }
    for (addr = area.first; addr <= area.last; addr++)
        m->info[addr] |= (uint8_t)(MAY_READ | (m->info[addr] & F2MC8_MEM_WRITTEN) * (MAY_FETCH / F2MC8_MEM_WRITTEN));
    for (addr = area.first; m->unknown != 0 && addr <= area.last; addr++)
        if (has_bit(m->is_unknown, addr))
            m->info[addr] &= (uint8_t)~(MAY_READ | MAY_FETCH);
}

static void open_banks(f2mc8 *m, uint32_t banks, bool open)
{
    struct area top = area_of(m, SA(2)), rest = top;

    if (banks & LOWER) {
        const uint32_t first = place(m, SWAPPED_FIRST);

        open_range(m, area_of(m, SA(0)), open);
        open_range(m, (struct area){first, first + SWAPPED_SIZE - 1}, open);
    }
    if (banks & UPPER) {
        rest.last = TOP_FIRST - 1;
        top.first = place(m, TOP_FIRST);
        top.last = top.first + SWAPPED_SIZE - 1;
        open_range(m, rest, open);
        open_range(m, top, open);
    }
}

/* ---- Swap ---- */

static void exchange(uint8_t *bytes, uint32_t first, uint32_t second, uint32_t n)
{
    uint8_t kept[SWAPPED_SIZE];

    memcpy(kept, bytes + first, n);
    memcpy(bytes + first, bytes + second, n);
    memcpy(bytes + second, kept, n);
}

/* The bytes change places, with all that is known about them. */
static void swap(f2mc8 *m, bool on)
{
    if (m->rehearsal || m->swapped == on)
        return;
    m->swapped = on;
    exchange(m->mem, SWAPPED_FIRST, TOP_FIRST, SWAPPED_SIZE);
    exchange(m->info, SWAPPED_FIRST, TOP_FIRST, SWAPPED_SIZE);
    exchange(m->is_unknown, SWAPPED_FIRST / 8, TOP_FIRST / 8, SWAPPED_SIZE / 8);
    exchange(m->is_changing, SWAPPED_FIRST / 8, TOP_FIRST / 8, SWAPPED_SIZE / 8);
}

/* ---- Jobs ---- */

static void tell_log(f2mc8 *m, uint32_t what, uint16_t addr, uint32_t value)
{
    if (m->flash_logged)
        f2mc8_log(m, F2MC8_LOG_FLASH, what, addr, value);
}

static void look_at_requests(f2mc8 *m, const struct use *u, const struct state *s)
{
    f2mc8_request(m, u, 0, ((s->fsr & IRQEN) && (s->fsr & RDYIRQ)) ||
                               (s->fsr2 >> 1 & s->fsr2 & (PGMEND | PGMTO | ERSEND | ERSTO)) != 0 ||
                               (s->fsr4 >> 1 & s->fsr4 & CERTO) != 0);
}

static uint64_t time_between(f2mc8 *m, uint64_t typical, uint64_t slowest)
{
    if (m->flash_time == F2MC8_FLASH_TYPICAL)
        return typical;
    if (m->flash_time == F2MC8_FLASH_SLOWEST)
        return slowest;
    return typical + f2mc8_next_random(&m->random) % (slowest - typical + 1);
}

static uint64_t program_time(f2mc8 *m)
{
    return time_between(m, 17u * US, LONGEST_PROGRAM);
}

/* All bytes are set to 0 first, which the times of 002-04627 p. 89 leave out. */
static uint64_t erase_time(f2mc8 *m, uint32_t sectors)
{
    uint64_t time = 0;
    uint32_t n;

    for (n = 0; n < 3; n++) {
        const struct area area = area_of(m, SA(n));

        if (!(sectors & SA(n)))
            continue;
        time += (area.last - area.first + 1) * program_time(m);
        time += n == 2 ? time_between(m, 600u * (uint64_t)MS, 3100u * (uint64_t)MS)
                       : time_between(m, 300u * (uint64_t)MS, 1600u * (uint64_t)MS);
    }
    f2mc8_assume(m, ASSUME_ERASE_TIME);
    return time;
}

/* The time of an erase that is about to start, of the sectors in s: the longest if it was made to fail. */
static uint64_t start_erase(f2mc8 *m, struct state *s)
{
    const uint32_t want = m->fail_erase;
    const uint8_t usual = m->flash_time;
    uint64_t time;

    s->fails = want == F2MC8_ANY_ADDRESS + 1 ||
               (want != 0 && (s->sectors & sector_of(m, place(m, want - 1))) != 0);
    if (s->fails) {
        m->fail_erase = 0;
        m->flash_time = F2MC8_FLASH_SLOWEST;
    }
    time = erase_time(m, s->sectors);
    m->flash_time = usual;
    return time;
}

static void begin_job(f2mc8 *m, const struct use *u, struct state *s, enum job job, uint32_t banks,
                      uint64_t time)
{
    s->job = (uint8_t)job;
    s->hung = 0;
    s->toggles = f2mc8_undefined(m) & (DQ6 | DQ2);
    s->shows = (uint8_t)banks;
    s->ends = f2mc8_now(m) + time;
    s->step = s->bypass ? BYPASS : READY;
    s->fails = 0;
    m->flash_busy = true;
    open_banks(m, banks, false);
    f2mc8_book(m, u, SLOT_BEGIN, f2mc8_edge_time(m, MCLK, f2mc8_edges(m, MCLK, f2mc8_now(m)) + 2));
    f2mc8_book(m, u, SLOT_END, s->ends);
}

/* The banks show their bytes again. */
static void leave_job(f2mc8 *m, struct state *s)
{
    s->job = NO_JOB;
    s->hung = 0;
    s->low = 0;
    m->flash_busy = false;
    open_banks(m, s->shows, true);
    s->shows = 0;
}

static void begin_program(f2mc8 *m, const struct use *u, struct state *s, uint16_t addr, uint8_t value)
{
    const bool possible = (value & ~m->mem[addr]) == 0;
    bool fails;

    s->address = place(m, addr);
    if (s->address != addr)
        f2mc8_assume(m, ASSUME_SWAPPED_ADDRESS);
    s->value = value;
    s->sectors = 0;
    fails = m->fail_program == F2MC8_ANY_ADDRESS + 1 || m->fail_program == addr + 1u;
    begin_job(m, u, s, A_PROGRAM, banks_of(sector_of(m, s->address)),
              possible && !fails ? program_time(m) : LONGEST_PROGRAM);
    if (fails) {
        s->fails = 1;
        m->fail_program = 0;
    }
    tell_log(m, F2MC8_FLASH_PROGRAMS, s->address, value);
}

/* Cells can only go from 1 to 0, p. 551. */
static void store_byte(f2mc8 *m, const struct state *s)
{
    const uint16_t addr = place(m, s->address);

    m->mem[addr] &= s->value;
    m->info[addr] |= F2MC8_MEM_WRITTEN;
}

static void erase_sectors(f2mc8 *m, const struct state *s)
{
    uint32_t n, addr;

    for (n = 0; n < 3; n++) {
        const struct area area = area_of(m, SA(n));

        if (!(s->sectors & SA(n)))
            continue;
        for (addr = area.first; addr <= area.last; addr++) {
            const uint16_t at = place(m, addr);

            m->mem[at] = 0xFF;
            m->info[at] &= (uint8_t)~F2MC8_MEM_WRITTEN;
            f2mc8_know(m, at);
        }
    }
    m->flash_erased |= s->sectors;
}

/* What a job that didn't get to its end leaves: nobody knows, assumptions 52 and 60. */
static void spoil(f2mc8 *m, const struct state *s, uint32_t job)
{
    const uint32_t kind = m->unknown_kind;
    uint32_t n, addr;

    m->chance = f2mc8_next_random(&m->random);
    if (job == A_PROGRAM) {
        const uint16_t at = place(m, s->address);

        forget(m, at, kind, m->mem[at] & s->value, true);
        return;
    }
    for (n = 0; n < 3; n++) {
        const struct area area = area_of(m, SA(n));

        for (addr = area.first; (s->sectors & SA(n)) && addr <= area.last; addr++)
            forget(m, place(m, addr), kind, 0xFF, false);
    }
    if (kind != F2MC8_UNKNOWN_OLD)
        m->flash_erased |= s->sectors;
}

/*
 * The job hangs until a reset command. HANG goes up now, and the flag of the failure a little
 * later, as the drawings on p. 574-576 have it: assumption 58.
 */
static void give_up(f2mc8 *m, const struct use *u, struct state *s, uint64_t due_ps)
{
    const uint32_t job = s->job;

    s->hung = 1;
    s->low = 1;                    /* a very slow machine clock can be behind */
    s->fsr2 &= (uint8_t)~(job == A_PROGRAM ? PGMEND : job == AN_ERASE ? ERSEND : 0);
    if (job == A_CHIP_ERASE)
        s->fsr4 &= (uint8_t)~CEREND;
    look_at_requests(m, u, s);
    f2mc8_book(m, u, SLOT_BEGIN, f2mc8_edge_time(m, MCLK, f2mc8_edges(m, MCLK, due_ps) + 2));
    tell_log(m, F2MC8_FLASH_GAVE_UP, job == A_PROGRAM ? s->address : 0,
             job == A_PROGRAM ? s->value : s->sectors);
}

static void event(f2mc8 *m, const struct use *u, uint32_t slot, uint64_t due_ps)
{
    struct state *s = f2mc8_state(m, u);
    const uint32_t job = s->job;

    if (slot == SLOT_BEGIN) {
        if (!s->hung) {
            s->low = 1;
            return;
        }
        if (job == A_PROGRAM)
            s->fsr2 |= PGMTO;
        else if (job == A_CHIP_ERASE)
            s->fsr4 |= CERTO;
        else
            s->fsr2 |= ERSTO;
        f2mc8_assume(m, ASSUME_HANG_FIRST);
        look_at_requests(m, u, s);
        return;
    }
    if (job == A_WINDOW) {
        s->job = AN_ERASE;
        s->ends = due_ps + start_erase(m, s);
        f2mc8_book(m, u, SLOT_END, s->ends);
        return;
    }
    if (s->fails) {
        spoil(m, s, job);
        f2mc8_assume(m, ASSUME_FAILED_JOB);
        give_up(m, u, s, due_ps);
        return;
    }
    if (job == A_PROGRAM) {
        const bool possible = (s->value & ~m->mem[place(m, s->address)]) == 0;

        store_byte(m, s);
        if (!possible) {               /* p. 546, and the drawing on p. 574 */
            f2mc8_assume(m, ASSUME_GIVES_UP);
            give_up(m, u, s, due_ps);
            return;
        }
        s->fsr2 |= PGMEND;
        tell_log(m, F2MC8_FLASH_PROGRAMMED, s->address, s->value);
    } else {
        erase_sectors(m, s);
        if (job == A_CHIP_ERASE)
            s->fsr4 |= CEREND;
        else
            s->fsr2 |= ERSEND;
        tell_log(m, F2MC8_FLASH_ERASED, 0, s->sectors);
    }
    s->fsr |= RDYIRQ;
    f2mc8_cancel(m, u, SLOT_BEGIN);    /* a very slow machine clock can be behind */
    leave_job(m, s);
    look_at_requests(m, u, s);
}

/*
 * A reset ends everything, p. 551 and 554. What was being written is anybody's guess then, and
 * the swap is undone before the reset looks at the vectors.
 */
void f2mc8_cut_flash(f2mc8 *m)
{
    struct state *s;

    if (!has_flash(m))
        return;
    s = f2mc8_state(m, use_of(m));
    if (s->job != NO_JOB) {
        const uint32_t job = s->job;

        tell_log(m, F2MC8_FLASH_CUT, job == A_PROGRAM ? s->address : 0,
                 job == A_PROGRAM ? s->value : s->sectors);
        leave_job(m, s);
        swap(m, false);
        spoil(m, s, job);
        f2mc8_assume(m, ASSUME_CUT);
    }
    swap(m, false);
}

/* ---- Commands ---- */

static bool refuse(struct work *w, uint32_t reason, uint32_t detail)
{
    w->reason = reason;
    w->detail = detail;
    return false;
}

static bool does(struct work *w, enum act act, enum step next)
{
    w->flash_act = (uint8_t)act;
    w->flash_next = (uint8_t)next;
    return true;
}

/* The chip does nothing then. */
static bool ignore(const f2mc8 *m, struct work *w, uint32_t why, uint32_t next)
{
    w->detail = why;
    return !f2mc8_stops(m, w, F2MC8_STOP_FLASH_IGNORED) && does(w, GO_ON, (enum step)next);
}

/* p. 570. Which sectors belong together is said for SA0 and SA1, and for a swap. */
static bool may_change(const f2mc8 *m, const struct state *s, uint32_t sectors)
{
    uint32_t needed = sectors;

    if (m->swapped)
        needed = SECTORS;
    else if (sectors & (SA(0) | SA(1)))
        needed |= SA(0) | SA(1);
    return (s->enabled & ~s->locked & needed) == needed;
}

/* p. 561. A look at the byte itself, wherever the swap has put it. */
static bool is_protected(const f2mc8 *m)
{
    return m->mem[place(m, PROTECTION)] == PROTECTED;
}

static bool changes(const f2mc8 *m, const struct state *s, struct work *w, enum act act,
                    uint32_t sectors)
{
    if (!may_change(m, s, sectors))
        return ignore(m, w, F2MC8_FLASH_NOT_ENABLED, s->bypass ? BYPASS : READY);
    if (act != ERASE_CHIP && is_protected(m)) {
        f2mc8_rests_on(w, ASSUME_PROTECTION);
        return ignore(m, w, F2MC8_FLASH_PROTECTED, s->bypass ? BYPASS : READY);
    }
    if (act != ADD_SECTOR && s->cleared) {             /* p. 563, 566 and 572 */
        f2mc8_rests_on(w, ASSUME_FLAGS_CLEARED);
        return ignore(m, w, F2MC8_FLASH_FLAG_CLEARED, s->bypass ? BYPASS : READY);
    }
    return does(w, act, READY);
}

/* p. 539. The banks that SWRE0 has to open for a command, p. 540 and 570. */
static uint32_t side_of(const f2mc8 *m, uint16_t addr)
{
    return addr >= m->chip->flash[1].first ? UPPER : LOWER;
}

static bool admit_reset_command(const f2mc8 *m, const struct state *s, struct work *w, uint16_t addr)
{
    if (!may_change(m, s, side_of(m, addr) == UPPER ? SA(2) : SA(0)) &&
        f2mc8_breaks(m, w, F2MC8_STRICT_RESET_NOT_ENABLED))
        return false;
    return does(w, RESET_COMMAND, READY);
}

/* A write while a job runs, p. 547, 551 and 566. */
static bool admit_while_busy(const f2mc8 *m, const struct state *s, struct work *w, uint16_t addr,
                             uint8_t value)
{
    if (s->hung && value == 0xF0)
        return admit_reset_command(m, s, w, addr);
    if (s->job == A_WINDOW && value == 0x30)
        return changes(m, s, w, ADD_SECTOR, sector_of(m, place(m, addr)));
    if ((s->job == A_WINDOW || s->job == AN_ERASE) && value == 0xB0)
        return refuse(w, F2MC8_STOP_UNBUILT, 0);
    return ignore(m, w, F2MC8_FLASH_IS_BUSY, s->step);
}

/* p. 549: "continuously", which no page puts a number to. */
static bool is_broken_off(const f2mc8 *m, const struct state *s)
{
    return s->step != READY && s->step != BYPASS &&
           (m->interrupts != s->interrupts || f2mc8_edges(m, MCLK, f2mc8_now(m)) - s->wrote > CONTINUOUS);
}

static bool admit_command(const f2mc8 *m, const struct state *s, struct work *w, uint16_t addr,
                          uint8_t value)
{
    const uint32_t side = side_of(m, addr);
    const bool at_aaa = (addr & 0x0FFF) == 0x0AAA, at_554 = (addr & 0x0FFF) == 0x0554;
    const uint32_t step = s->step;

    if (step != PROGRAMMING && step != BYPASS_PROGRAMMING && step != BYPASS_LEAVING && value == 0xF0)
        return admit_reset_command(m, s, w, addr);
    if (!may_change(m, s, side == UPPER ? SA(2) : SA(0)))
        return ignore(m, w, F2MC8_FLASH_NOT_ENABLED, step);
    if ((m->strict >> (F2MC8_STRICT_BROKEN_SEQUENCE - 1) & 1) && is_broken_off(m, s)) {
        f2mc8_rests_on(w, ASSUME_CONTINUOUS);
        if (f2mc8_breaks(m, w, F2MC8_STRICT_BROKEN_SEQUENCE))
            return false;
    }
    if (step != READY && step != BYPASS && side != s->side)
        return refuse(w, F2MC8_STOP_FLASH_COMMAND, F2MC8_FLASH_OTHER_BANK);
    switch ((enum step)step) {
    case READY:
        if (at_aaa && value == 0xAA)
            return does(w, GO_ON, UNLOCKING);
        break;
    case UNLOCKING:
        if (at_554 && value == 0x55)
            return does(w, GO_ON, UNLOCKED);
        break;
    case UNLOCKED:
        if (at_aaa && (value == 0xA0 || value == 0x80 || value == 0x20))
            return does(w, GO_ON, value == 0xA0 ? PROGRAMMING : value == 0x80 ? AGAIN : BYPASS);
        break;
    case AGAIN:
        if (at_aaa && value == 0xAA)
            return does(w, GO_ON, UNLOCKING_AGAIN);
        break;
    case UNLOCKING_AGAIN:
        if (at_554 && value == 0x55)
            return does(w, GO_ON, UNLOCKED_AGAIN);
        break;
    case UNLOCKED_AGAIN:
        if (value == 0x30)
            return changes(m, s, w, ERASE, sector_of(m, place(m, addr)));
        if (at_aaa && value == 0x10)   /* p. 540: ignored unless all are enabled */
            return changes(m, s, w, ERASE_CHIP, SECTORS);
        break;
    case PROGRAMMING:
    case BYPASS_PROGRAMMING:
        return changes(m, s, w, PROGRAM, sector_of(m, place(m, addr)));
    case BYPASS:
        if (value == 0xA0 || value == 0x90)
            return does(w, GO_ON, value == 0xA0 ? BYPASS_PROGRAMMING : BYPASS_LEAVING);
        break;
    case BYPASS_LEAVING:
        return does(w, GO_ON, READY);
    }
    return refuse(w, F2MC8_STOP_FLASH_COMMAND, F2MC8_FLASH_NO_COMMAND);
}

/*
 * An event between this and the write can only be the end of a job, or of the time in which sectors
 * can be added, which is "at least" 35 us. So the answer given here stands: it is kept in w.
 */
bool f2mc8_admit_flash_write(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct state *s;

    if (!has_flash(m))
        return refuse(w, F2MC8_STOP_UNBUILT, 0);
    s = f2mc8_state(m, use_of(m));
    if (w->flash_act != NOTHING)       /* p. 551: by the byte */
        return refuse(w, F2MC8_STOP_FLASH_COMMAND, F2MC8_FLASH_TWO_BYTES);
    if (!(s->fsr & WRE))
        return ignore(m, w, F2MC8_FLASH_NO_WRE, s->step);
    if (s->job != NO_JOB)
        return admit_while_busy(m, s, w, addr, value);
    return admit_command(m, s, w, addr, value);
}

void f2mc8_write_flash(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    const struct use *u = use_of(m);
    struct state *s = f2mc8_state(m, u);
    const uint32_t sector = sector_of(m, place(m, addr));

    switch ((enum act)w->flash_act) {
    case NOTHING:
        break;
    case GO_ON:
        if (s->job != NO_JOB || s->step == w->flash_next)
            break;
        s->side = (uint8_t)side_of(m, addr);
        s->bypass = w->flash_next >= BYPASS;
        s->step = w->flash_next;
        s->wrote = f2mc8_edges(m, MCLK, f2mc8_now(m));
        s->interrupts = m->interrupts;
        break;
    case RESET_COMMAND:
        if (s->job != NO_JOB) {
            f2mc8_cancel(m, u, SLOT_BEGIN);
            leave_job(m, s);
        }
        s->step = s->bypass ? BYPASS : READY;
        s->cleared = 0;
        break;
    case PROGRAM:
        begin_program(m, u, s, addr, value);
        break;
    case ERASE:
    case ERASE_CHIP:
        s->sectors = w->flash_act == ERASE ? (uint8_t)sector : SECTORS;
        if (w->flash_act == ERASE && place(m, addr) != addr)
            f2mc8_assume(m, ASSUME_SWAPPED_ADDRESS);
        if (w->flash_act == ERASE)
            begin_job(m, u, s, A_WINDOW, banks_of(sector), WINDOW);
        else
        {
            const uint64_t time = start_erase(m, s);
            const uint8_t fails = s->fails;

            begin_job(m, u, s, A_CHIP_ERASE, LOWER | UPPER, time);
            s->fails = fails;
        }
        tell_log(m, F2MC8_FLASH_ERASES, 0, s->sectors);
        break;
    case ADD_SECTOR:
        if (s->job == NO_JOB)
            break;
        open_banks(m, banks_of(sector), false);
        s->shows |= (uint8_t)banks_of(sector);
        if (s->job == A_WINDOW)
            s->ends = f2mc8_now(m) + WINDOW;
        else if (!(s->sectors & sector))
            s->ends += erase_time(m, sector);
        s->sectors |= (uint8_t)sector;
        f2mc8_book(m, u, SLOT_END, s->ends);
        tell_log(m, F2MC8_FLASH_ERASES, 0, s->sectors);
        break;
    }
}

/* ---- Reads ---- */

static bool shows_status(const f2mc8 *m, uint16_t addr)
{
    const struct state *s;

    if (!has_flash(m) || !m->flash_busy)
        return false;
    s = f2mc8_state(m, use_of(m));
    return (s->shows & banks_of(sector_of(m, place(m, addr)))) != 0;
}

bool f2mc8_admit_flash_read(const f2mc8 *m, struct work *w, uint16_t addr, bool code)
{
    if (shows_status(m, addr))
        return !code || refuse(w, F2MC8_STOP_FLASH_BUSY, 0);
    return !f2mc8_is_unknown(m, addr) || !f2mc8_stops(m, w, F2MC8_STOP_FLASH_UNKNOWN);
}

static bool runs_from_flash(const f2mc8 *m)
{
    return !m->without_code && (m->info[m->pc] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH;
}

/* p. 542-548 */
static uint8_t status(const f2mc8 *m, const struct state *s, uint16_t addr)
{
    const uint8_t chance = by_chance(m, addr);
    const bool erases_it = (s->sectors & sector_of(m, place(m, addr))) != 0;
    uint8_t value = chance & DQ_OPEN;

    if (s->job == A_PROGRAM)
        value |= ~s->value & DQ7;
    if (s->job == AN_ERASE || s->job == A_CHIP_ERASE)
        value |= DQ3;
    if (s->hung)
        value |= DQ5;
    value |= s->toggles & DQ6;
    if (s->job == A_WINDOW || s->job == AN_ERASE || s->job == A_CHIP_ERASE)
        value |= (erases_it ? s->toggles : m->mem[addr]) & DQ2;
    /* p. 545: the reads of the code itself toggle it as well. */
    if (runs_from_flash(m))
        value = (uint8_t)((value & ~DQ6) | (chance >> 1 & DQ6));
    return value;
}

uint8_t f2mc8_peek_flash(const f2mc8 *m, uint16_t addr)
{
    if (shows_status(m, addr))
        return status(m, f2mc8_state(m, use_of(m)), addr);
    return f2mc8_is_changing(m, addr) ? by_chance(m, addr) : m->mem[addr];
}

uint8_t f2mc8_read_flash(f2mc8 *m, struct work *w, uint16_t addr)
{
    const uint8_t value = f2mc8_peek_flash(m, addr);
    struct state *s;

    if (!shows_status(m, addr))
        return value;
    s = f2mc8_state(m, use_of(m));
    w->touched |= 1u << m->flash_use;
    s->toggles ^= DQ6 | DQ2;
    if (runs_from_flash(m))
        f2mc8_rests_on(w, ASSUME_TOGGLE_AND_CODE);
    return value;
}

/* ---- The registers ---- */

static void reset(f2mc8 *m, const struct use *u, uint32_t cause)
{
    (void)cause;
    memset(f2mc8_state(m, u), 0, sizeof(struct state));
}

static bool admit(const f2mc8 *m, const struct use *u, struct work *w, uint32_t reg,
                  const f2mc8_access *access)
{
    const struct state *s = f2mc8_state(m, u);
    const uint8_t value = access->value;

    if (access->kind != F2MC8_WRITE) {
        if (reg == FLASH_SWRE0 && access->rmw)         /* p. 569 */
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, SECTORS);
        return true;
    }
    switch (reg) {
    case FLASH_FSR:
        if (value & RESERVED)
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, RESERVED);
        if (s->job == NO_JOB) {
            /* p. 559: disable the flash interrupts around a change of SSEN */
            const bool enabled = ((value | s->fsr) & IRQEN) || (s->fsr2 & (PEIEN | PTIEN | EEIEN | ETIEN)) ||
                                 (s->fsr4 & CTIEN);

            if (((value ^ s->fsr) & SSEN) && enabled && f2mc8_breaks(m, w, F2MC8_STRICT_SWAP_WITH_IRQ))
                return false;
            break;
        }
        if ((value ^ s->fsr) & SSEN)   /* p. 559 */
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, SSEN);
        if (!(value & WRE))            /* nothing says what becomes of the job */
            return refuse(w, F2MC8_STOP_UNBUILT_MODE, WRE);
        break;
    case FLASH_SWRE0:
        if (value & ~SECTORS)
            return refuse(w, F2MC8_STOP_RESERVED_SETTING, value & ~SECTORS);
        if (value && !(s->fsr & WRE) && f2mc8_breaks(m, w, F2MC8_STRICT_SWRE0_BEFORE_WRE))
            return false;
        if (s->job != NO_JOB && !s->hung && (s->enabled & ~value) &&
            f2mc8_breaks(m, w, F2MC8_STRICT_SWRE0_WHILE_BUSY))
            return false;
        break;
    }
    return true;
}

static uint8_t peek(const f2mc8 *m, const struct use *u, uint32_t reg, bool rmw)
{
    const struct state *s = f2mc8_state(m, u);

    switch (reg) {
    case FLASH_FSR2:
        return s->fsr2 | (rmw ? FSR2_FLAGS : 0);
    case FLASH_FSR:
        return s->fsr | (rmw ? RDYIRQ : 0) | (s->low ? 0 : RDY);
    case FLASH_SWRE0:
        return s->enabled;
    case FLASH_FSR3:
        if (!s->low)
            return s->hung ? HANG : 0;
        if (s->job == A_PROGRAM)       /* p. 571 has a limit for this one alone */
            return (m->whole > US ? 0 : PGMS) | (s->hung ? HANG : 0);
        return (s->job == A_CHIP_ERASE ? CERS : SERS) | (s->hung ? HANG : 0);
    default:
        return s->fsr4 | (rmw ? FSR4_FLAGS : 0);
    }
}

/* A flag can only be cleared, by a 0. */
static uint8_t with_flags(uint8_t old, uint8_t value, uint8_t flags, uint8_t others)
{
    return (uint8_t)((value & others) | (old & value & flags));
}

static void write(f2mc8 *m, const struct use *u, struct work *w, uint32_t reg, uint8_t value)
{
    struct state *s = f2mc8_state(m, u);
    const uint32_t ended = (s->fsr2 & (PGMEND | ERSEND)) | (s->fsr & RDYIRQ) << 8 | (s->fsr4 & CEREND) << 16;

    (void)w;
    switch (reg) {
    case FLASH_FSR2:
        s->fsr2 = with_flags(s->fsr2, value, FSR2_FLAGS, (uint8_t)~FSR2_FLAGS);
        break;
    case FLASH_FSR:
        s->fsr = with_flags(s->fsr, value, RDYIRQ, IRQEN | WRE | SSEN);
        swap(m, s->fsr & SSEN);
        break;
    case FLASH_SWRE0:
        s->locked |= (uint8_t)(~value & SECTORS);
        s->enabled = value;
        break;
    case FLASH_FSR4:
        s->fsr4 = with_flags(s->fsr4, value, FSR4_FLAGS, CTIEN);
        break;
    }
    if (ended != ((s->fsr2 & (PGMEND | ERSEND)) | (s->fsr & RDYIRQ) << 8 | (s->fsr4 & CEREND) << 16))
        s->cleared = 1;
    look_at_requests(m, u, s);
}

const struct block f2mc8_flash = {
    .name = "flash",
    .built = 0x1F,
    .state_size = sizeof(struct state),
    .slots = SLOTS_USED,
    .reset = reset,
    .admit = admit,
    .peek = peek,
    .write = write,
    .event = event,
};
