/*
 * The processor: one instruction, one interrupt entry, one reset, and running.
 *
 * Pages without a document number are of 002-07004.
 *
 * A step first finds out everything that could stop it, then acts. Until it is
 * certain to happen it writes only to a struct work, so a step that stops has
 * left the machine as it was.
 */
#include <string.h>

#include "machine.h"

#include "decoder.h"

static void begin(struct work *w)
{
    w->info.kind = F2MC8_STEP_STOPPED;
    w->info.request = F2MC8_NO_REQUEST;
    w->info.cycles = 0;
    w->info.extras = 0;
    w->info.opcode = 0;
    w->info.length = 0;
    w->info.bus_count = 0;
    w->info.assumed[0] = w->info.assumed[1] = 0;
    w->noted = 0;
    w->touched = 0;
    w->sampled = 0;
    w->late = 0;
    w->earlier_count = 0;
    w->flash_act = 0;
    w->reason = F2MC8_STOP_NONE;
    w->detail = 0;
    w->addr = 0;
    w->access = 0;
    w->value = 0;
}

static void assume(struct work *w, uint32_t point)
{
    w->info.assumed[point / 64] |= (uint64_t)1 << (point % 64);
}

/* ---- Addresses ---- */

/* No page says what happens past either end of memory. */
static uint16_t offset(struct work *w, uint16_t base, int delta)
{
    int32_t sum = (int32_t)base + delta;

    if (sum < 0 || sum > 0xFFFF)
        assume(w, ASSUME_ADDRESS_WRAP);
    return (uint16_t)sum;
}

static int sign_extend(uint8_t byte)
{
    return byte < 0x80 ? byte : byte - 0x100;
}

/*
 * p. 14. Whether a new RP or DP already counts for the instruction right after
 * the one that wrote it isn't said.
 */
static uint16_t direct(const f2mc8 *m, struct work *w, uint8_t operand)
{
    if (operand < 0x80)
        return operand;
    if ((m->psh ^ m->psh_before) & PSH_DP)
        assume(w, ASSUME_BANK_AFTER_CHANGE);
    return (uint16_t)(operand + 0x80 * (m->psh & PSH_DP));
}

/* p. 13 */
static uint16_t general_register(const f2mc8 *m, struct work *w, uint8_t opcode)
{
    if ((m->psh ^ m->psh_before) >> PSH_RP_SHIFT)
        assume(w, ASSUME_BANK_AFTER_CHANGE);
    return (uint16_t)(0x0100 + 8 * (m->psh >> PSH_RP_SHIFT) + (opcode & 7));
}

static bool is_ram(const f2mc8 *m, uint16_t addr)
{
    return (m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_RAM;
}

static bool is_flash(const f2mc8 *m, uint16_t addr)
{
    return (m->info[addr] & F2MC8_MEM_KIND) == F2MC8_MEM_FLASH;
}

/* ---- Data accesses ---- */

static bool may_read(f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    return (m->info[addr] & MAY_READ) || f2mc8_admit_read(m, w, addr, rmw);
}

/* A byte of a vector: the status bits of a busy bank would be no address. */
static bool may_read_vector(f2mc8 *m, struct work *w, uint16_t addr)
{
    return (m->info[addr] & MAY_READ) ||
           (f2mc8_admit_read(m, w, addr, false) &&
            (!is_flash(m, addr) || f2mc8_admit_flash_read(m, w, addr, true)));
}

static bool may_write(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    return (m->info[addr] & MAY_WRITE) || f2mc8_admit_write(m, w, addr, value);
}

static void record(struct work *w, uint16_t addr, uint8_t value, uint8_t kind, bool rmw)
{
    f2mc8_access *access = &w->info.bus[w->info.bus_count++];

    access->addr = addr;
    access->value = value;
    access->kind = kind;
    access->rmw = rmw;
}

/* The slow ways are functions of their own, so that the compiler builds in the fast ones. */
static uint8_t read_slowly(f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    if (m->stacked != 0 && f2mc8_doubt_at(m, addr) != 0)
        assume(w, f2mc8_doubt_at(m, addr));
    return f2mc8_read_special(m, w, addr, rmw);
}

static uint8_t read_byte(f2mc8 *m, struct work *w, uint16_t addr, bool rmw)
{
    uint8_t value = m->info[addr] & MAY_READ ? m->mem[addr] : read_slowly(m, w, addr, rmw);

    record(w, addr, value, F2MC8_READ, rmw);
    return value;
}

/*
 * A write to a register waits for the end of the step, when time has moved on. No
 * step reads anything after its first write.
 */
static void write_slowly(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    if (is_ram(m, addr)) {
        f2mc8_drop_doubts(m, addr, 1);
        m->mem[addr] = value;
    } else {
        if (addr == PSH_ADDRESS)
            m->psh = value;
        else if (!is_flash(m, addr))
            w->touched |= 1u << m->chip->registers[SLOT(addr)].use;
        w->late++;
    }
}

static void write_byte(f2mc8 *m, struct work *w, uint16_t addr, uint8_t value)
{
    record(w, addr, value, F2MC8_WRITE, false);
    if (m->info[addr] & MAY_WRITE) {
        m->mem[addr] = value;
        m->info[addr] |= RAM_WRITTEN;
    } else {
        write_slowly(m, w, addr, value);
    }
}

/*
 * A store that the program carries on past. The bus list, p. 245-259, shows up
 * to two of the bytes after an instruction being read before it ends.
 */
static void store(f2mc8 *m, struct work *w, uint16_t next, uint16_t addr, uint8_t value)
{
    if ((uint16_t)(addr - next) < 2)
        assume(w, ASSUME_STORE_AHEAD);
    write_byte(m, w, addr, value);
}

/* Words lie high byte first, p. 17, and are accessed in that order. */
static uint16_t read_word(f2mc8 *m, struct work *w, uint16_t addr, uint16_t second)
{
    uint8_t high = read_byte(m, w, addr, false);

    return (uint16_t)(high << 8 | read_byte(m, w, second, false));
}

/* ---- The stack ---- */

/* Bytes are given in the order in which they are pushed. */
static bool may_push(f2mc8 *m, struct work *w, const uint8_t *bytes, int n)
{
    int i;

    for (i = 0; i < n; i++) {
        uint16_t addr = (uint16_t)(m->sp - 1 - i);

        if (addr < m->stack_floor) {
            w->reason = F2MC8_STOP_STACK_FLOOR;
            w->detail = m->stack_floor;
            w->addr = addr;
            w->access = F2MC8_WRITE;
            w->value = bytes[i];
            return false;
        }
        if (!may_write(m, w, addr, bytes[i]))
            return false;
    }
    return true;
}

static void push(f2mc8 *m, struct work *w, const uint8_t *bytes, int n)
{
    int i;

    for (i = 0; i < n; i++) {
        m->sp = offset(w, m->sp, -1);
        if (m->sp < m->lowest_sp)
            m->lowest_sp = m->sp;
        write_byte(m, w, m->sp, bytes[i]);
    }
}

static uint16_t pop_word(f2mc8 *m, struct work *w)
{
    uint16_t second = offset(w, m->sp, 1);
    uint16_t value = read_word(m, w, m->sp, second);

    m->sp = offset(w, second, 1);
    return value;
}

/* ---- Arithmetic ---- */

struct result {
    uint32_t value;
    uint8_t flags;                 /* N, Z, V and C, whether or not they get used */
    bool half;                     /* carry or borrow between bits 3 and 4, p. 27 */
};

/* `top` is the highest bit of the operands: 0x80 or 0x8000. */
static struct result judged(uint32_t value, uint32_t top, bool overflow, bool carry, bool half)
{
    struct result r;

    r.value = value;
    r.flags = (uint8_t)((value & top ? CCR_N : 0) | (value == 0 ? CCR_Z : 0) |
                        (overflow ? CCR_V : 0) | (carry ? CCR_C : 0));
    r.half = half;
    return r;
}

static struct result add(uint32_t left, uint32_t right, uint32_t carry, uint32_t top)
{
    uint32_t mask = 2 * top - 1;
    uint32_t sum = left + right + carry;
    uint32_t value = sum & mask;

    return judged(value, top, (~(left ^ right) & (left ^ value) & top) != 0, sum > mask,
                  (left & 15) + (right & 15) + carry > 15);
}

static struct result subtract(uint32_t left, uint32_t right, uint32_t borrow, uint32_t top)
{
    uint32_t value = (left - right - borrow) & (2 * top - 1);

    return judged(value, top, ((left ^ right) & (left ^ value) & top) != 0,
                  left < right + borrow, (left & 15) < (right & 15) + borrow);
}

static struct result logical(uint32_t value, uint32_t top)
{
    return judged(value, top, false, false, false);
}

/*
 * DAA, p. 99-100. The table there leaves out what no addition of two decimal
 * numbers can give; the same rule is carried on.
 */
static struct result adjust_after_add(struct work *w, uint8_t value, bool carry, bool half)
{
    uint8_t correction = 0;
    struct result r;

    if (half ? (value & 15) > 3 || (carry && value > 0x3F) : carry && value > 0x2F)
        assume(w, ASSUME_ADJUST_OUTSIDE_TABLE);
    if (half || (value & 15) > 9)
        correction |= 0x06;
    if (carry || value > 0x99)
        correction |= 0x60;
    r = add(value, correction, 0, 0x80);
    r.flags = (uint8_t)((r.flags & ~CCR_C) | (correction & 0x60 ? CCR_C : 0));
    return r;
}

/* DAS, p. 102-103 */
static struct result adjust_after_subtract(uint8_t value, bool carry, bool half)
{
    struct result r = subtract(value, (half ? 0x06u : 0) + (carry ? 0x60u : 0), 0, 0x80);

    r.flags = (uint8_t)((r.flags & ~CCR_C) | (carry ? CCR_C : 0));
    return r;
}

/* ---- H ---- */

/* p. 27 promises H only after an addition or a subtraction. */
static void settle_h(f2mc8 *m, enum h_rule rule, bool half)
{
    switch (rule) {
    case H_PROMISED:
    case H_COMPUTED:
        m->ccr = (uint8_t)((m->ccr & ~CCR_H) | (half ? CCR_H : 0));
        m->h_doubt = rule == H_PROMISED ? 0 : ASSUME_H_COMPUTED;
        break;
    case H_KEPT_IF_0:                  /* the examples on p. 100-101 and 103 show these */
    case H_KEPT_IF_1:
        if ((m->ccr & CCR_H) == (rule == H_KEPT_IF_1 ? CCR_H : 0))
            break;
        /* fall through */
    case H_KEPT:
        if (m->h_doubt == 0)
            m->h_doubt = ASSUME_H_KEPT;
        break;
    }
}

static void use_h(const f2mc8 *m, struct work *w)
{
    if (m->h_doubt != 0)
        assume(w, m->h_doubt);
}

/* What a read-modify-write instruction makes of the byte that it read. */
static uint8_t modified(uint8_t op, uint8_t opcode, uint8_t value)
{
    switch (op) {
    case OP_SET_BIT:
        return (uint8_t)(value | 1u << (opcode & 7));
    case OP_CLEAR_BIT:
        return (uint8_t)(value & ~(1u << (opcode & 7)));
    case OP_INCREMENT:
        return (uint8_t)(value + 1);
    default:
        return (uint8_t)(value - 1);
    }
}

/* ---- Counting ---- */

/*
 * The known extras of an instruction: p. 259 says that the instruction before it
 * may lengthen it by a cycle, and that accesses to the I/O area may take longer.
 */
static uint32_t extra_cycles(const f2mc8_step_info *info)
{
    uint32_t extras = 1;
    int i;

    for (i = 0; i < info->bus_count; i++) {
        uint16_t addr = info->bus[i].addr;

        if (addr < 0x0080 || (addr >= 0x0F80 && addr < 0x1000))
            extras++;
    }
    return extras;
}

static void add_marks(uint64_t *counts, uint64_t marks, uint32_t first)
{
    for (; marks != 0; marks >>= 1, first++)
        counts[first] += marks & 1;
}

static void count(f2mc8 *m, struct work *w, uint32_t kind, uint32_t cycles)
{
    w->info.kind = kind;
    w->info.cycles = cycles;
    m->cycles += cycles;
    m->cycles_with_extras += cycles + w->info.extras;
}

/* Once time has gone on: the events that are due by now, then the marks of it all. */
static void settle(f2mc8 *m, struct work *w)
{
    if (m->next_due <= m->time_ps)
        f2mc8_deliver(m, w, m->time_ps);
    if ((m->assuming | w->info.assumed[0] | w->noted) == 0)
        return;
    f2mc8_take_marks(m, w);
    if (w->info.assumed[0] != 0)
        add_marks(m->assumed, w->info.assumed[0], 0);
    if (w->noted != 0)
        add_marks(m->notes, w->noted, 0);
}

/*
 * An event has changed the block while the instruction ran. A bit instruction then sets
 * or clears its bit in what the register holds now: it must not bring back what the
 * event has changed.
 */
static void meet_event(f2mc8 *m, const struct work *w, f2mc8_access *access)
{
    const struct row *row = &rows[w->info.opcode];

    if (row->data == DATA_MODIFY)
        access->value = modified(row->op, w->info.opcode,
                                 f2mc8_peek_special(m, access->addr, true));
    f2mc8_check_admitted(m, access->addr, access->value);
}

/*
 * The writes to registers, at the end of the step. Events that come before that act
 * first, and if one of them resets the chip, the writes are lost.
 */
static void make_late_writes(f2mc8 *m, struct work *w)
{
    int i;

    if (m->next_due < m->time_ps)
        f2mc8_deliver(m, w, m->time_ps - 1);
    if (m->reset_asked != NO_RESET)
        w->late = 0;
    for (i = 0; w->late != 0; i++) {
        f2mc8_access *access = &w->info.bus[i];

        if (access->kind == F2MC8_WRITE && !is_ram(m, access->addr)) {
            if ((w->info.assumed[0] >> ASSUME_EVENT_INSIDE & 1) && !is_flash(m, access->addr))
                meet_event(m, w, access);
            f2mc8_write_special(m, w, access->addr, access->value);
            w->late--;
        }
    }
    if (m->overtaken)
        assume(w, ASSUME_EVENT_INSIDE);
    m->overtaken = false;
}

/* What is left to do once the processor has done its part. */
static void finish(f2mc8 *m, struct work *w, uint32_t kind, uint32_t cycles)
{
    count(m, w, kind, cycles);
    f2mc8_pass(m, cycles + (m->time_with_extras ? w->info.extras : 0));
    if (w->late != 0)
        make_late_writes(m, w);
    settle(m, w);
}

/* ---- One instruction ---- */

/* Everything but a byte of memory that something has written. */
static bool may_fetch(const f2mc8 *m, struct work *w, uint16_t addr)
{
    uint8_t kind = m->info[addr] & F2MC8_MEM_KIND;

    w->addr = addr;
    w->access = F2MC8_FETCH;
    w->value = 0;
    w->detail = 0;
    if (kind == F2MC8_MEM_FLASH && !f2mc8_admit_flash_read(m, w, addr, true))
        return false;
    if (kind == F2MC8_MEM_RAM || kind == F2MC8_MEM_FLASH)
        return (m->info[addr] & F2MC8_MEM_WRITTEN) ||
               !f2mc8_stops(m, w, F2MC8_STOP_FETCH_UNWRITTEN);
    w->reason = F2MC8_STOP_FETCH_FORBIDDEN;
    w->detail = kind;
    return false;
}

static bool fetch_slowly(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t *byte)
{
    if (!may_fetch(m, w, addr))
        return false;
    *byte = f2mc8_peek_special(m, addr, false);
    return true;
}

static inline bool fetch(const f2mc8 *m, struct work *w, uint16_t addr, uint8_t *byte)
{
    if (!(m->info[addr] & MAY_FETCH))
        return fetch_slowly(m, w, addr, byte);
    *byte = m->mem[addr];
    return true;
}

/*
 * Whether the data accesses other than pushes may happen, asked in the order in
 * which they would. `where` and `second` are the operand's bytes.
 */
static bool may_access(f2mc8 *m, struct work *w, const struct row *row, uint8_t opcode,
                       uint16_t where, uint16_t second, uint8_t constant)
{
    uint16_t value;
    int i;

    switch ((enum data)row->data) {
    case DATA_NONE:
    case DATA_PUSH:
        return true;
    case DATA_READ:
        return may_read(m, w, where, false);
    case DATA_VECTOR_PUSH:
        return may_read_vector(m, w, where) && may_read_vector(m, w, second);
    case DATA_READ_WORD:
        return may_read(m, w, where, false) && may_read(m, w, second, false);
    case DATA_MODIFY:
        if ((m->info[where] & (MAY_READ | MAY_WRITE)) == (MAY_READ | MAY_WRITE))
            return true;
        return may_read(m, w, where, true) &&
               may_write(m, w, where, modified(row->op, opcode,
                                             f2mc8_peek_special(m, where, true)));
    case DATA_WRITE:
        value = row->op == OP_STORE ? m->a : row->op == OP_STORE_T ? m->t : constant;
        return may_write(m, w, where, (uint8_t)value);
    case DATA_WRITE_WORD:
        value = row->op == OP_STORE_WORD ? m->a : m->t;
        return may_write(m, w, where, (uint8_t)(value >> 8)) &&
               may_write(m, w, second, (uint8_t)value);
    case DATA_POP:
    case DATA_POP_POP:
        for (i = 0; i < (row->data == DATA_POP ? 2 : 4); i++)
            if (!may_read(m, w, (uint16_t)(m->sp + i), false))
                return false;
        return true;
    }
    return true;
}

/* False if it doesn't happen; w then says why, and the machine is as before. */
static bool instruction(f2mc8 *m, struct work *w)
{
    const struct row *row;
    uint8_t code[3] = {0, 0, 0};
    uint8_t constant = 0;              /* #d8, or a branch distance */
    uint8_t pushed[2];
    uint16_t where = 0;                /* address of the operand in memory */
    uint16_t second = 0;               /* and of its second byte */
    uint16_t word, next, pc;
    uint16_t old_a = m->a;
    uint16_t a = m->a;                 /* the new A: only the low byte counts if AH stays */
    uint32_t left = 0, right = 0;
    uint32_t carry = m->ccr & CCR_C;
    struct result r = {0, 0, false};
    uint32_t cycles;
    bool jump = false;                 /* a conditional branch is taken */
    uint8_t doubt_back = 0;            /* of the H that RETI takes from the stack */
    bool rmw;
    int i;

    /* Fetch. */
    if (!fetch(m, w, m->pc, &code[0]))
        return false;
    row = &rows[code[0]];
    if (row->op == OP_UNDEFINED) {
        w->addr = m->pc;
        w->access = F2MC8_FETCH;
        w->value = 0;
        w->detail = 0;
        if (f2mc8_stops(m, w, F2MC8_STOP_UNDEFINED_OPCODE))
            return false;
        assume(w, ASSUME_UNDEFINED_OPCODE);
    }
    for (i = 1; i < row->length; i++)
        if (!fetch(m, w, offset(w, m->pc, i), &code[i]))
            return false;
    next = pc = offset(w, m->pc, row->length);
    word = (uint16_t)(code[1] << 8 | code[2]);
    rmw = row->data == DATA_MODIFY;

    /* Find the operand. */
    switch (row->form) {
    case FORM_D8:
    case FORM_REL:
        constant = code[1];
        break;
    case FORM_DIR:
    case FORM_DIR_B:
        where = direct(m, w, code[1]);
        break;
    case FORM_DIR_D8:
    case FORM_DIR_B_REL:
        where = direct(m, w, code[1]);
        constant = code[2];
        break;
    case FORM_IX:
        where = offset(w, m->ix, sign_extend(code[1]));
        break;
    case FORM_IX_D8:
        where = offset(w, m->ix, sign_extend(code[1]));
        constant = code[2];
        break;
    case FORM_EP:
        where = m->ep;
        break;
    case FORM_EP_D8:
        where = m->ep;
        constant = code[1];
        break;
    case FORM_REG:
        where = general_register(m, w, code[0]);
        break;
    case FORM_REG_D8:
        where = general_register(m, w, code[0]);
        constant = code[1];
        break;
    case FORM_EXT:
        where = word;
        break;
    case FORM_AT:
        where = m->a;
        break;
    case FORM_VECTOR:                  /* p. 42 */
        where = (uint16_t)(0xFFC0 + 2 * (code[0] & 7));
        break;
    default:
        break;
    }
    if (row->data == DATA_READ_WORD || row->data == DATA_WRITE_WORD ||
        row->data == DATA_VECTOR_PUSH) {
        /* p. 228-229 say dir+1, but not what becomes of the bank. */
        if (row->form == FORM_DIR &&
            (code[1] == 0xFF || (code[1] == 0x7F && (m->psh & PSH_DP) != 0)))
            assume(w, ASSUME_DIRECT_WORD_EDGE);
        second = offset(w, where, 1);
    }

    /* The last things that can stop it. */
    if (!may_access(m, w, row, code[0], where, second, constant))
        return false;
    if (row->data == DATA_PUSH || row->data == DATA_VECTOR_PUSH) {
        uint16_t value = row->op == OP_PUSH_A ? m->a : row->op == OP_PUSH_IX ? m->ix : next;

        pushed[0] = (uint8_t)value;
        pushed[1] = (uint8_t)(value >> 8);
        if (!may_push(m, w, pushed, 2))
            return false;
    }
    if (row->op == OP_DIVIDE && m->a == 0) {
        w->addr = 0;
        w->access = 0;
        w->value = 0;
        w->detail = 0;
        if (f2mc8_stops(m, w, F2MC8_STOP_DIVIDE_BY_ZERO))
            return false;
        assume(w, ASSUME_DIVIDE_BY_ZERO);
    }

    /* From here on it happens. */
    for (i = 0; i < row->length; i++)
        m->info[(uint16_t)(m->pc + i)] |= F2MC8_MEM_RUN;

    /* Read the operands, for operations that take a value from the operand. */
    switch (row->form) {
    case FORM_T:                       /* T is on the left, p. 231 */
        left = m->t;
        right = m->a;
        break;
    case FORM_DIR_D8:
    case FORM_IX_D8:
    case FORM_EP_D8:
    case FORM_REG_D8:                  /* memory is on the left, p. 233 */
        if (row->data == DATA_READ)
            left = read_byte(m, w, where, false);
        right = constant;
        break;
    default:
        left = m->a;
        if (row->data == DATA_READ || row->data == DATA_MODIFY)
            right = read_byte(m, w, where, rmw);
        else if (row->data == DATA_READ_WORD)
            right = read_word(m, w, where, second);
        else if (row->form == FORM_D8)
            right = constant;
        else
            right = word;
        break;
    }

    switch ((enum op)row->op) {        /* no default: the compiler reports a missing case */
    case OP_NOTHING:
    case OP_UNDEFINED:
        break;

    /* Bytes */
    case OP_LOAD:
        a = (uint16_t)right;
        r = logical(right, 0x80);
        break;
    case OP_ADD:
        r = add(left & 0xFF, right & 0xFF, carry, 0x80);
        a = (uint16_t)r.value;
        break;
    case OP_SUBTRACT:
        r = subtract(left & 0xFF, right & 0xFF, carry, 0x80);
        a = (uint16_t)r.value;
        break;
    case OP_COMPARE:
        r = subtract(left & 0xFF, right & 0xFF, 0, 0x80);
        break;
    case OP_AND:
        r = logical(left & right & 0xFF, 0x80);
        a = (uint16_t)r.value;
        break;
    case OP_OR:
        r = logical((left | right) & 0xFF, 0x80);
        a = (uint16_t)r.value;
        break;
    case OP_XOR:
        r = logical((left ^ right) & 0xFF, 0x80);
        a = (uint16_t)r.value;
        break;
    case OP_ROTATE_LEFT:
        r = logical((old_a << 1 & 0xFF) | carry, 0x80);
        r.flags |= old_a & 0x80 ? CCR_C : 0;
        a = (uint16_t)r.value;
        break;
    case OP_ROTATE_RIGHT:
        r = logical((old_a & 0xFF) >> 1 | carry << 7, 0x80);
        r.flags |= old_a & 0x01 ? CCR_C : 0;
        a = (uint16_t)r.value;
        break;
    case OP_ADJUST_ADD:
        use_h(m, w);
        r = adjust_after_add(w, (uint8_t)old_a, carry != 0, (m->ccr & CCR_H) != 0);
        a = (uint16_t)r.value;
        break;
    case OP_ADJUST_SUBTRACT:
        use_h(m, w);
        r = adjust_after_subtract((uint8_t)old_a, carry != 0, (m->ccr & CCR_H) != 0);
        a = (uint16_t)r.value;
        break;
    case OP_INCREMENT:
        r = add(right, 1, 0, 0x80);
        store(m, w, next, where, (uint8_t)r.value);
        break;
    case OP_DECREMENT:
        r = subtract(right, 1, 0, 0x80);
        store(m, w, next, where, (uint8_t)r.value);
        break;
    case OP_STORE:
        store(m, w, next, where, (uint8_t)old_a);
        break;
    case OP_STORE_T:
        store(m, w, next, where, (uint8_t)m->t);
        break;
    case OP_STORE_D8:
        store(m, w, next, where, constant);
        break;

    /* Words */
    case OP_LOAD_WORD:
        a = (uint16_t)right;
        r = logical(right, 0x8000);
        break;
    case OP_ADD_WORD:
        r = add(left, right, carry, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_SUBTRACT_WORD:
        r = subtract(left, right, carry, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_COMPARE_WORD:
        assume(w, ASSUME_ONE_CYCLE);
        r = subtract(left, right, 0, 0x8000);
        break;
    case OP_AND_WORD:
        r = logical(left & right, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_OR_WORD:
        r = logical(left | right, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_XOR_WORD:
        r = logical(left ^ right, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_STORE_WORD:
        store(m, w, next, where, (uint8_t)(old_a >> 8));
        store(m, w, next, second, (uint8_t)old_a);
        break;
    case OP_STORE_WORD_T:
        store(m, w, next, where, (uint8_t)(m->t >> 8));
        store(m, w, next, second, (uint8_t)m->t);
        break;
    case OP_MULTIPLY:                  /* p. 168 */
        a = (uint16_t)((old_a & 0xFF) * (m->t & 0xFF));
        break;
    case OP_DIVIDE:                    /* p. 45: T by A, both whole */
        r.flags = old_a == 0 ? CCR_Z : 0;
        if (old_a != 0) {
            a = m->t / old_a;
            m->t = m->t % old_a;
        }
        break;

    /* Registers */
    case OP_A_TO_SP:
        m->sp = old_a;
        break;
    case OP_A_TO_IX:
        m->ix = old_a;
        break;
    case OP_A_TO_EP:
        m->ep = old_a;
        break;
    case OP_A_TO_PS:
        m->psh = (uint8_t)(old_a >> 8);
        m->ccr = (uint8_t)old_a;
        r.flags = (uint8_t)(old_a & 0x0F);
        r.half = (old_a & CCR_H) != 0;
        break;
    case OP_PC_TO_A:                   /* p. 44: the next instruction's address */
        a = next;
        break;
    case OP_SP_TO_A:
        a = m->sp;
        break;
    case OP_IX_TO_A:
        a = m->ix;
        break;
    case OP_EP_TO_A:
        a = m->ep;
        break;
    case OP_PS_TO_A:
        use_h(m, w);
        a = (uint16_t)(m->psh << 8 | m->ccr);
        break;
    case OP_D16_TO_SP:
        m->sp = word;
        break;
    case OP_D16_TO_IX:
        m->ix = word;
        break;
    case OP_D16_TO_EP:
        m->ep = word;
        break;
    case OP_SWAP:
        a = old_a >> 8;
        break;
    case OP_EXCHANGE_T:
        a = m->t;
        break;
    case OP_EXCHANGE_PC:
        a = next;
        pc = old_a;
        break;
    case OP_EXCHANGE_SP:
        assume(w, ASSUME_ONE_CYCLE);
        a = m->sp;
        m->sp = old_a;
        break;
    case OP_EXCHANGE_IX:
        a = m->ix;
        m->ix = old_a;
        break;
    case OP_EXCHANGE_EP:
        a = m->ep;
        m->ep = old_a;
        break;
    case OP_INCREMENT_A:
        r = add(old_a, 1, 0, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_DECREMENT_A:
        r = subtract(old_a, 1, 0, 0x8000);
        a = (uint16_t)r.value;
        break;
    case OP_INCREMENT_SP:
        m->sp++;
        break;
    case OP_DECREMENT_SP:
        m->sp--;
        break;
    case OP_INCREMENT_IX:
        m->ix++;
        break;
    case OP_DECREMENT_IX:
        m->ix--;
        break;
    case OP_INCREMENT_EP:
        m->ep++;
        break;
    case OP_DECREMENT_EP:
        m->ep--;
        break;

    /* Bits */
    case OP_SET_BIT:
    case OP_CLEAR_BIT:
        store(m, w, next, where, modified(row->op, code[0], (uint8_t)right));
        break;
    case OP_BRANCH_BIT_CLEAR:
    case OP_BRANCH_BIT_SET: {
        bool set = right >> (code[0] & 7) & 1;

        r.flags = set ? 0 : CCR_Z;
        jump = set == (row->op == OP_BRANCH_BIT_SET);
        break;
    }
    case OP_SET_I:
        m->ccr |= CCR_I;
        break;
    case OP_CLEAR_I:
        m->ccr &= (uint8_t)~CCR_I;
        break;

    /* Branches, p. 234 */
    case OP_BRANCH_C_CLEAR:
        jump = !(m->ccr & CCR_C);
        break;
    case OP_BRANCH_C_SET:
        jump = m->ccr & CCR_C;
        break;
    case OP_BRANCH_N_CLEAR:
        jump = !(m->ccr & CCR_N);
        break;
    case OP_BRANCH_N_SET:
        jump = m->ccr & CCR_N;
        break;
    case OP_BRANCH_Z_CLEAR:
        jump = !(m->ccr & CCR_Z);
        break;
    case OP_BRANCH_Z_SET:
        jump = m->ccr & CCR_Z;
        break;
    case OP_BRANCH_NOT_LESS:
        jump = !(m->ccr & CCR_N) == !(m->ccr & CCR_V);
        break;
    case OP_BRANCH_LESS:
        jump = !(m->ccr & CCR_N) != !(m->ccr & CCR_V);
        break;
    case OP_JUMP_A:
        pc = old_a;
        break;
    case OP_JUMP:
        pc = word;
        break;

    /* The stack */
    case OP_CALL:
        push(m, w, pushed, 2);
        pc = word;
        break;
    case OP_CALL_VECTOR:               /* the vector is read first, p. 255 */
        pc = read_word(m, w, where, second);
        push(m, w, pushed, 2);
        break;
    case OP_RETURN:
        pc = pop_word(m, w);
        break;
    case OP_RETURN_INTERRUPT: {        /* PS comes first, p. 257 */
        uint16_t sp = m->sp;
        uint16_t ccr_at = (uint16_t)(sp + 1);
        uint16_t ps;

        /* H comes back with its doubt, but nothing has used it. */
        doubt_back = f2mc8_doubt_at(m, ccr_at);
        f2mc8_drop_doubts(m, ccr_at, 1);
        ps = pop_word(m, w);
        pc = pop_word(m, w);
        if ((uint16_t)(PSH_ADDRESS - 1 - sp) < 3)
            assume(w, ASSUME_STACK_OVER_PSH);
        m->psh = (uint8_t)(ps >> 8);
        m->ccr = (uint8_t)ps;
        r.flags = (uint8_t)(ps & 0x0F);
        r.half = (ps & CCR_H) != 0;
        break;
    }
    case OP_PUSH_A:
    case OP_PUSH_IX:
        if ((uint16_t)(m->sp - 1 - next) < 2 || (uint16_t)(m->sp - 2 - next) < 2)
            assume(w, ASSUME_STORE_AHEAD);
        push(m, w, pushed, 2);
        break;
    case OP_POP_A:
        a = pop_word(m, w);
        break;
    case OP_POP_IX:
        m->ix = pop_word(m, w);
        break;
    }

    /* What the row says about flags, T and A. */
    m->ccr = (uint8_t)((m->ccr & ~row->changed) | (r.flags & row->computed) | row->ones);
    settle_h(m, (enum h_rule)row->h, r.half);
    if (doubt_back != 0)
        m->h_doubt = doubt_back;
    if (row->t == T_FROM_AL)
        m->t = (uint16_t)((m->t & 0xFF00) | (old_a & 0x00FF));
    else if (row->t == T_FROM_A)
        m->t = old_a;
    if (row->ah == AH_KEPT)
        m->a = (uint16_t)((old_a & 0xFF00) | (a & 0x00FF));
    else if (row->ah == AH_FROM_AL)
        m->a = (uint16_t)(old_a << 8 | (a & 0x00FF));
    else
        m->a = a;

    cycles = row->cycles;
    if (jump) {
        pc = offset(w, next, sign_extend(constant));
        cycles = row->cycles_taken;
    }
    m->step_pc = m->pc;
    m->pc = pc;
    w->info.opcode = code[0];
    w->info.length = row->length;
    w->info.extras = extra_cycles(&w->info);
    m->instructions++;
    finish(m, w, F2MC8_STEP_INSTRUCTION, cycles);
    return true;
}

/* ---- Interrupts ---- */

static uint32_t lowest(uint32_t requests)
{
    uint32_t n = 0;

    while (!(requests >> n & 1))
        n++;
    return n;
}

/*
 * p. 27 and 33; between equal levels the lowest number wins, MN702-00009 p. 72. A
 * request of level 3 is never below IL, p. 74 there.
 */
static uint32_t request_taken(const f2mc8 *m, const uint32_t *at_level, uint8_t ccr)
{
    const uint32_t limit = (ccr & CCR_IL) >> CCR_IL_SHIFT;
    uint32_t level;

    if (!(ccr & CCR_I))
        return F2MC8_NO_REQUEST;
    for (level = 0; level < limit; level++)
        if (m->requests & at_level[level])
            return lowest(m->requests & at_level[level]);
    return F2MC8_NO_REQUEST;
}

static uint32_t next_request(const f2mc8 *m, struct work *w)
{
    uint32_t request;

    if (m->requests == 0)
        return F2MC8_NO_REQUEST;
    request = request_taken(m, m->at_level, m->ccr);
    if ((((m->ccr ^ m->ccr_before) & (CCR_I | CCR_IL)) || m->levels_moved) &&
        request_taken(m, m->levels_moved ? m->at_level_before : m->at_level, m->ccr_before) !=
            request)
        assume(w, ASSUME_ACCEPT_AFTER_CHANGE);
    if (m->entered && request != F2MC8_NO_REQUEST)
        assume(w, ASSUME_ACCEPT_AFTER_ENTRY);
    return request;
}

/* p. 259 */
static bool enter_interrupt(f2mc8 *m, struct work *w, uint32_t request)
{
    const uint16_t vector = (uint16_t)(0xFFFA - 2 * request);      /* 002-04627 p. 56 */
    const uint16_t sp = m->sp;
    const uint8_t pushed[4] = {
        (uint8_t)m->pc, (uint8_t)(m->pc >> 8), m->ccr, m->psh,
    };
    uint16_t pc;

    if (!may_read_vector(m, w, vector) || !may_read_vector(m, w, (uint16_t)(vector + 1)) ||
        !may_push(m, w, pushed, 4))
        return false;
    if ((uint16_t)(sp - 1 - PSH_ADDRESS) < 3)
        assume(w, ASSUME_STACK_OVER_PSH);
    pc = read_word(m, w, vector, (uint16_t)(vector + 1));
    push(m, w, pushed, 4);
    if (m->h_doubt != 0 && !f2mc8_stack_doubt(m, (uint16_t)(m->sp + 1), m->h_doubt))
        use_h(m, w);
    m->step_pc = m->pc;
    m->pc = pc;
    m->ccr = (uint8_t)((m->ccr & ~CCR_IL) | m->levels[request] << CCR_IL_SHIFT);
    m->ccr_before = m->ccr;
    m->psh_before = m->psh;
    m->entered = 1;
    m->levels_moved = false;
    m->interrupts++;
    w->info.request = request;
    finish(m, w, F2MC8_STEP_INTERRUPT, 9);
    return true;
}

static bool next_instruction(f2mc8 *m, struct work *w)
{
    const uint8_t ccr = m->ccr;
    const uint8_t psh = m->psh;
    const bool levels_moved = m->levels_moved;

    m->levels_moved = false;
    if (!instruction(m, w)) {
        m->levels_moved = levels_moved;
        return false;
    }
    m->ccr_before = ccr;
    /* RETI brings back the interrupted program's PS, p. 37: that must count. */
    m->psh_before = rows[w->info.opcode].op == OP_RETURN_INTERRUPT ? m->psh : psh;
    m->entered = 0;
    return true;
}

int f2mc8_irq_due(const f2mc8 *m, uint32_t *request)
{
    if (m == NULL || request == NULL)
        return F2MC8_E_ARG;
    *request = request_taken(m, m->at_level, m->ccr);
    return F2MC8_OK;
}

int f2mc8_set_irq(f2mc8 *m, uint32_t requests, const uint8_t *levels)
{
    uint32_t n;

    if (m == NULL || levels == NULL || requests >> REQUESTS != 0)
        return F2MC8_E_ARG;
    if (m->chip != NULL)
        return F2MC8_E_UNSUPPORTED;
    for (n = 0; n < REQUESTS; n++)
        if (levels[n] > 3)
            return F2MC8_E_ARG;
    m->paused = false;
    m->requests = requests;
    for (n = 0; n < REQUESTS; n++)
        f2mc8_set_level(m, n, levels[n]);
    m->levels_moved = false;
    return F2MC8_OK;
}

/* ---- Results for the caller ---- */

static void tell_stop(const f2mc8 *m, const struct work *w, uint32_t reason, f2mc8_stop *stop)
{
    const uint8_t kind = m->info[m->pc] & F2MC8_MEM_KIND;
    f2mc8_stop s;

    if (stop == NULL)
        return;
    memset(&s, 0, sizeof s);
    s.reason = reason;
    s.pc = m->pc;
    s.opcode = kind == F2MC8_MEM_RAM || kind == F2MC8_MEM_FLASH ? m->mem[m->pc] : 0;
    if (reason == F2MC8_STOP_NOT_STARTED) {
        if (m->state == NO_VALID_START) {
            s.detail = m->bad_start;
            s.value = m->mode;
        }
    } else if (reason != F2MC8_STOP_NONE && reason == w->reason) {
        s.detail = w->detail;
        s.addr = w->addr;
        s.access = w->access;
        s.value = w->value;
    }
    s.cycles = m->cycles;
    s.cycles_with_extras = m->cycles_with_extras;
    s.time_ps = m->chip == NULL ? F2MC8_NO_TIME : m->time_ps;
    f2mc8_give(stop, &s, sizeof s);
}

static void tell_step(const struct work *w, f2mc8_step_info *info)
{
    f2mc8_step_info i;

    if (info == NULL)
        return;
    memset(&i, 0, sizeof i);
    i.kind = w->info.kind;
    i.request = w->info.request;
    if (i.kind != F2MC8_STEP_STOPPED) {
        i.cycles = w->info.cycles;
        i.extras = w->info.extras;
        i.opcode = w->info.opcode;
        i.length = w->info.length;
        i.bus_count = w->info.bus_count;
        memcpy(i.bus, w->info.bus, w->info.bus_count * sizeof i.bus[0]);
        memcpy(i.assumed, w->info.assumed, sizeof i.assumed);
    }
    f2mc8_give(info, &i, sizeof i);
}

static bool can_tell(const f2mc8_step_info *info, const f2mc8_stop *stop)
{
    return (info == NULL || f2mc8_can_give(info)) && (stop == NULL || f2mc8_can_give(stop));
}

/* ---- Resets ---- */

/* What the reset reads of flash: the settings, the mode byte and the vector. */
static void note_unknown(const f2mc8 *m, struct work *w)
{
    uint32_t addr;

    for (addr = CRTDA_ADDRESS; addr <= 0xFFFF; addr++) {
        if (addr == CRTDA_ADDRESS + 5)
            addr = MODE_ADDRESS;
        if (f2mc8_is_unknown(m, addr))
            w->noted |= (uint64_t)1 << F2MC8_STOP_FLASH_UNKNOWN;
    }
}

static bool is_changing_start(const f2mc8 *m)
{
    return f2mc8_is_changing(m, MODE_ADDRESS) || f2mc8_is_changing(m, 0xFFFE) ||
           f2mc8_is_changing(m, 0xFFFF);
}

/* Registers: p. 38. Sequence: p. 258. Mode byte: MN702-00009 p. 2. */
static void reset(f2mc8 *m, struct work *w, uint32_t cause)
{
    bool has_trim = true;

    begin(w);
    if (m->chip != NULL) {
        f2mc8_cut_flash(m);
        f2mc8_drop_events(m);
        note_unknown(m, w);
        has_trim = f2mc8_load_trim(m) || !f2mc8_stops(m, w, F2MC8_STOP_TRIM_LOST);
    }
    m->mode = read_byte(m, w, MODE_ADDRESS, false);
    m->step_pc = m->pc;
    m->pc = read_word(m, w, 0xFFFE, 0xFFFF);
    m->a = m->t = m->ix = m->ep = m->sp = 0;
    m->psh = m->psh_before = 0;
    m->ccr = m->ccr_before = CCR_RESET;
    m->h_doubt = 0;
    f2mc8_drop_doubts(m, 0, sizeof m->mem);
    m->entered = 0;
    m->paused = false;
    m->asleep = false;
    m->reset_asked = m->reset_untold = NO_RESET;
    m->lowest_sp = NO_PUSH;
    m->state = STARTED;
    if (m->mode != 0 || is_changing_start(m)) {
        m->state = NO_VALID_START;
        m->bad_start = is_changing_start(m) ? F2MC8_START_CHANGING : F2MC8_START_MODE;
        w->reason = F2MC8_STOP_NOT_STARTED;
        assume(w, ASSUME_MODE_BYTE);
    } else if (!has_trim) {
        m->state = NO_TRIM;
        w->reason = F2MC8_STOP_TRIM_LOST;
        w->addr = CRTH_ADDRESS;
    }
    m->resets++;
    count(m, w, F2MC8_STEP_RESET, 7);
    if (m->chip != NULL)
        f2mc8_reset_chip(m, cause);
    f2mc8_pass(m, 7);
    settle(m, w);
}

int f2mc8_reset(f2mc8 *m, uint32_t cause, f2mc8_step_info *info, f2mc8_stop *stop)
{
    struct work w;

    if (m == NULL || cause > F2MC8_RESET_LOW_VOLTAGE || !can_tell(info, stop))
        return F2MC8_E_ARG;
    if (cause == F2MC8_RESET_LOW_VOLTAGE)              /* MN702-00009 p. 63 */
        cause = F2MC8_RESET_POWER_ON;
    memset(&w, 0, sizeof w);
    m->reset_ps = m->time_ps;
    f2mc8_forget_pin_trouble(m);
    reset(m, &w, cause);
    tell_step(&w, info);
    tell_stop(m, &w, w.reason, stop);
    return F2MC8_OK;
}

static uint32_t why_not_started(const f2mc8 *m, struct work *w)
{
    if (m->state != NO_TRIM)
        return F2MC8_STOP_NOT_STARTED;
    w->addr = CRTH_ADDRESS;
    return w->reason = F2MC8_STOP_TRIM_LOST;
}

/* The one that a block asked for in the step that has just ended. */
static void reset_if_asked(f2mc8 *m)
{
    const uint8_t cause = m->reset_asked;
    struct work w;

    if (cause == NO_RESET)
        return;
    memset(&w, 0, sizeof w);
    reset(m, &w, cause);
    m->reset_untold = cause;
}

static uint32_t tell_reset(f2mc8 *m, struct work *w)
{
    w->reason = F2MC8_STOP_RESET;
    w->detail = m->reset_untold;
    m->reset_untold = NO_RESET;
    return w->reason;
}

/* ---- Steps ---- */

/* Events that had to wait because the log was full, and what the board has set off since. */
static void catch_up(f2mc8 *m, struct work *w)
{
    begin(w);
    if (f2mc8_log_is_full(m))
        return;
    if (m->next_due <= m->time_ps)
        settle(m, w);
    reset_if_asked(m);
}

enum about_trouble { PASSED_OVER, ANNOUNCED, TOLD };

/*
 * What the last step has left to tell comes before the next one, and also before a limit. A
 * change comes before trouble with a pin: whoever watches it may end a conflict at that moment.
 */
static bool is_held_up(f2mc8 *m, struct work *w, enum about_trouble trouble)
{
    if (m->pins.trouble)
        f2mc8_let_answer(m, 0);
    if (m->reset_untold != NO_RESET) {
        tell_reset(m, w);
    } else if (f2mc8_log_is_full(m)) {
        w->reason = F2MC8_STOP_LOG_FULL;
    } else if (m->pins.moved_first != NO_PIN) {
        f2mc8_tell_moved(m, w);
    } else if (m->pins.trouble && trouble == TOLD) {
        f2mc8_tell_pin_trouble(m, w);
    } else if (m->pins.trouble && trouble == ANNOUNCED) {
        w->reason = F2MC8_STOP_PIN;
        w->detail = f2mc8_pin_in_trouble(m);
        w->value = 1;
    }
    return w->reason != F2MC8_STOP_NONE;
}

/* Whether that has anything to tell: a run asks before each step, so it has to be fast. */
static inline bool has_news(const f2mc8 *m)
{
    return m->reset_untold != NO_RESET || f2mc8_log_is_full(m) ||
           m->pins.moved_first != NO_PIN || m->pins.trouble;
}

/* Up to the next event, or as soon as something wakes it. */
static void sleep_on(f2mc8 *m, struct work *w)
{
    const uint64_t due = m->next_due < m->wake_ps ? m->next_due : m->wake_ps;

    if (due == NEVER) {
        w->reason = F2MC8_STOP_ASLEEP;
        return;
    }
    while (m->time_ps < due)
        f2mc8_doze(m, w, NEVER, UINT64_MAX);
    w->info.kind = F2MC8_STEP_SLEPT;
    settle(m, w);
}

int f2mc8_step(f2mc8 *m, uint32_t what, uint32_t request, f2mc8_step_info *info, f2mc8_stop *stop)
{
    struct work w;
    uint64_t begun;

    if (m == NULL || what > F2MC8_DO_INTERRUPT || !can_tell(info, stop))
        return F2MC8_E_ARG;
    if (what == F2MC8_DO_INTERRUPT && request >= REQUESTS)
        return F2MC8_E_ARG;

    m->paused = false;
    begun = m->time_ps;
    memset(&w, 0, sizeof w);
    catch_up(m, &w);
    begin(&w);
    if (what != F2MC8_DO_NEXT)
        f2mc8_wake(m);
    else if (m->asleep)
        f2mc8_look_for_wakers(m);
    if (m->state != STARTED) {
        w.reason = why_not_started(m, &w);
    } else if (is_held_up(m, &w, TOLD)) {
        /* That step has to wait. */
    } else if (m->asleep) {
        sleep_on(m, &w);
    } else {
        if (what == F2MC8_DO_NEXT)
            request = next_request(m, &w);
        else if (what == F2MC8_DO_INSTRUCTION)
            request = F2MC8_NO_REQUEST;
        if (request != F2MC8_NO_REQUEST)
            enter_interrupt(m, &w, request);
        else
            next_instruction(m, &w);
    }
    reset_if_asked(m);
    f2mc8_let_answer(m, begun);
    tell_step(&w, info);
    tell_stop(m, &w, w.reason, stop);
    return F2MC8_OK;
}

/* ---- Running ---- */

/* A run that no limit of cycles or time can end gives up on a sleeper after this. */
#define LONGEST_SLEEP 10000000000000u          /* 10 s */

int f2mc8_run(f2mc8 *m, const f2mc8_run_args *args, f2mc8_stop *stop)
{
    f2mc8_run_args limits;
    struct work w;
    uint64_t last_cycle = NEVER, last_instruction = NEVER;
    uint32_t reason;
    enum about_trouble trouble;
    bool gives_up;                     /* on a sleeper, after LONGEST_SLEEP */
    bool moved;                        /* false only at a boundary where stop_pc is passed */

    if (m == NULL || !f2mc8_can_give(stop) || !f2mc8_take(&limits, sizeof limits, args))
        return F2MC8_E_ARG;
    if ((limits.flags & ~(F2MC8_RUN_STOP_PC | F2MC8_RUN_STOP_SP | F2MC8_RUN_GOES_ON |
                          F2MC8_RUN_PAUSES | F2MC8_RUN_ANNOUNCES)) ||
        limits.reserved != 0)
        return F2MC8_E_ARG;
    if ((limits.flags & F2MC8_RUN_STOP_SP) && !(limits.flags & F2MC8_RUN_STOP_PC))
        return F2MC8_E_ARG;
    if (limits.max_cycles == 0 && limits.max_instructions == 0 && limits.until_ps == 0)
        return F2MC8_E_ARG;
    if (limits.until_ps != 0 && m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    if (limits.until_ps == 0)
        limits.until_ps = NEVER;
    gives_up = limits.max_cycles == 0 &&
               (limits.until_ps == NEVER || (limits.flags & F2MC8_RUN_PAUSES));
    if (!(limits.flags & F2MC8_RUN_GOES_ON))
        m->asleep_since = m->time_ps;

    trouble = limits.flags & F2MC8_RUN_ANNOUNCES ? ANNOUNCED : TOLD;

    memset(&w, 0, sizeof w);
    catch_up(m, &w);
    if (limits.max_cycles != 0 && limits.max_cycles < NEVER - m->cycles - m->slept)
        last_cycle = m->cycles + m->slept + limits.max_cycles;
    if (limits.max_instructions != 0 && limits.max_instructions < NEVER - m->instructions)
        last_instruction = m->instructions + limits.max_instructions;
    moved = m->paused || (limits.flags & F2MC8_RUN_GOES_ON);
    for (;;) {
        uint32_t request;

        begin(&w);
        if (m->state != STARTED) {
            m->reset_untold = NO_RESET;
            reason = why_not_started(m, &w);
            break;
        }
        if (has_news(m) && is_held_up(m, &w, trouble)) {
            reason = w.reason;
            break;
        }
        if (m->cycles + m->slept >= last_cycle) {
            reason = F2MC8_STOP_CYCLES;
            break;
        }
        if (m->instructions >= last_instruction) {
            reason = F2MC8_STOP_INSTRUCTIONS;
            break;
        }
        if (m->time_ps >= limits.until_ps) {
            reason = F2MC8_STOP_TIME;
            break;
        }
        if (m->asleep)
            f2mc8_look_for_wakers(m);
        if (m->asleep) {
            if ((m->next_due == NEVER && m->wake_ps == NEVER && limits.until_ps == NEVER) ||
                (gives_up && m->time_ps - m->asleep_since >= LONGEST_SLEEP)) {
                reason = F2MC8_STOP_ASLEEP;
                break;
            }
            f2mc8_doze(m, &w, limits.until_ps, last_cycle - m->cycles - m->slept);
            settle(m, &w);
            moved = true;
            reset_if_asked(m);
            continue;
        }
        request = next_request(m, &w);
        if (request != F2MC8_NO_REQUEST) {
            if (!enter_interrupt(m, &w, request)) {
                reason = w.reason;
                break;
            }
        } else {
            if (moved && (limits.flags & F2MC8_RUN_STOP_PC) && m->pc == limits.stop_pc &&
                (!(limits.flags & F2MC8_RUN_STOP_SP) || m->sp == limits.stop_sp)) {
                reason = F2MC8_STOP_PC;
                break;
            }
            if (!next_instruction(m, &w)) {
                reason = w.reason;
                break;
            }
        }
        moved = true;
        reset_if_asked(m);
    }
    m->paused = moved && (reason == F2MC8_STOP_LOG_FULL || reason == F2MC8_STOP_PIN);
    tell_stop(m, &w, reason, stop);
    return F2MC8_OK;
}

/* ---- Without a program ---- */

/* No instruction takes longer, and the log has room for the events of so short a time. */
#define LONGEST_ACCESS 32u

int f2mc8_bus_access(f2mc8 *m, f2mc8_access *access, uint32_t cycles, f2mc8_stop *stop)
{
    struct work w;
    uint64_t begun;
    bool is_read, may, was_asleep;

    if (m == NULL || access == NULL || !f2mc8_can_give(stop) || cycles > LONGEST_ACCESS)
        return F2MC8_E_ARG;
    is_read = access->kind == F2MC8_READ;
    if ((!is_read && access->kind != F2MC8_WRITE) || access->rmw > is_read ||
        (access->reserved[0] | access->reserved[1] | access->reserved[2]))
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;

    m->paused = false;
    was_asleep = m->asleep;
    begun = m->time_ps;
    memset(&w, 0, sizeof w);
    catch_up(m, &w);
    begin(&w);
    /* This very access may be the one that ends a conflict. */
    if (!is_held_up(m, &w, PASSED_OVER)) {
        may = is_read ? may_read(m, &w, access->addr, access->rmw)
                      : may_write(m, &w, access->addr, access->value);
        m->without_code = true;
        if (may && is_read)
            access->value = read_byte(m, &w, access->addr, access->rmw);
        else if (may)
            write_byte(m, &w, access->addr, access->value);
        m->without_code = false;
        if (may) {
            m->step_pc = m->pc;
            m->instant = cycles == 0;
            finish(m, &w, F2MC8_STEP_INSTRUCTION, cycles);
            m->instant = false;
        }
    }
    if (!was_asleep)
        f2mc8_wake(m);                 /* there is nobody to sleep */
    reset_if_asked(m);
    f2mc8_let_answer(m, begun);
    tell_stop(m, &w, w.reason, stop);
    return F2MC8_OK;
}

int f2mc8_idle(f2mc8 *m, const f2mc8_run_args *args, f2mc8_stop *stop)
{
    f2mc8_run_args limits;
    struct work w;
    uint64_t last_cycle = NEVER;

    if (m == NULL || !f2mc8_can_give(stop) || !f2mc8_take(&limits, sizeof limits, args))
        return F2MC8_E_ARG;
    if ((limits.flags & ~(F2MC8_RUN_GOES_ON | F2MC8_RUN_PAUSES | F2MC8_RUN_ANNOUNCES)) ||
        limits.reserved != 0 || limits.max_instructions != 0 ||
        (limits.max_cycles == 0 && limits.until_ps == 0))
        return F2MC8_E_ARG;
    if (m->chip == NULL)
        return F2MC8_E_UNSUPPORTED;
    if (limits.until_ps == 0)
        limits.until_ps = NEVER;

    m->paused = false;
    memset(&w, 0, sizeof w);
    catch_up(m, &w);
    if (limits.max_cycles != 0 && limits.max_cycles < NEVER - m->cycles - m->slept)
        last_cycle = m->cycles + m->slept + limits.max_cycles;
    for (;;) {
        begin(&w);
        if (is_held_up(m, &w, limits.flags & F2MC8_RUN_ANNOUNCES ? ANNOUNCED : TOLD))
            break;
        if (m->cycles + m->slept >= last_cycle) {
            w.reason = F2MC8_STOP_CYCLES;
            break;
        }
        if (m->time_ps >= limits.until_ps) {
            w.reason = F2MC8_STOP_TIME;
            break;
        }
        f2mc8_doze(m, &w, limits.until_ps, last_cycle - m->cycles - m->slept);
        settle(m, &w);
        reset_if_asked(m);
    }
    tell_stop(m, &w, w.reason, stop);
    return F2MC8_OK;
}

int f2mc8_get_requests(const f2mc8 *m, uint32_t *requests)
{
    if (m == NULL || requests == NULL)
        return F2MC8_E_ARG;
    *requests = m->requests;
    return F2MC8_OK;
}
