# SPDX-License-Identifier: MIT
"""F2MC-8FX reference CPU for the MB95630H series."""

from typing import NamedTuple


class Point(NamedTuple):
    id: str
    why: str
    question: str
    readings: tuple[str, ...]
    used: str | None
    src: tuple[tuple[str, int], ...]


class Open(NamedTuple):
    item: str
    point: str
    choices: tuple[int | None, ...]


class Access(NamedTuple):
    kind: str
    addr: int
    value: int
    rmw: int


class Step(NamedTuple):
    kind: str
    opcode: int | None
    length: int
    request: int | None
    cycles: int
    bus: tuple[Access, ...]
    open: tuple[Open, ...]
    wrapped: bool


class Due(NamedTuple):
    request: int | None
    open: tuple[Open, ...]


POINTS: tuple[Point, ...] = (
    Point("P001", "silent", "How does an address crossing either end of memory behave?",
          ("wrap to 16 bits",), None,
          (("PM", 10), ("PM", 13), ("PM", 17), ("PM", 20), ("PM", 29),
           ("PM", 40), ("PM", 41), ("PM", 42), ("HM", 4), ("HM", 5), ("HM", 13))),
    Point("P002", "undefined", "What quotient and remainder survive division by zero?",
          (), None, (("PM", 45), ("PM", 114), ("HM", 618))),
    Point("P003", "silent", "What correction and flags apply outside the DAA table?",
          (), None, (("PM", 99), ("PM", 100), ("PM", 101), ("PM", 242))),
    Point("P004", "undefined", "Does a logical operation or rotate preserve H?",
          ("preserved", "unspecified"), None,
          (("PM", 27), ("PM", 55), ("PM", 57), ("PM", 59), ("PM", 172),
           ("PM", 174), ("PM", 176), ("PM", 186), ("PM", 188), ("PM", 216),
           ("PM", 218), ("PM", 220), ("PM", 240), ("PM", 241), ("PM", 242), ("HM", 9))),
    Point("P005", "silent", "Do pointer increments and decrements update H?",
          ("preserve H", "record the nibble carry or borrow"), None,
          (("PM", 27), ("PM", 108), ("PM", 110), ("PM", 112), ("PM", 120),
           ("PM", 122), ("PM", 124), ("PM", 125), ("PM", 239), ("PM", 240), ("HM", 9))),
    Point("P006", "undefined", "Does a reserved mode byte allow execution after reset?",
          ("start at the vector", "fail to start"), None,
          (("HM", 2), ("HM", 64), ("PM", 38), ("PM", 258))),
    Point("P007", "silent", "Does the last-cycle interrupt test see newly written I and IL?",
          ("before the change", "after the change"), None,
          (("PM", 33), ("PM", 35), ("PM", 36), ("PM", 89), ("PM", 162),
           ("PM", 184), ("PM", 200), ("HM", 10), ("HM", 76), ("HM", 78))),
    Point("P008", "conflict", "How many cycles does CMPW A take?",
          ("1", "2"), None, (("PM", 97), ("PM", 231), ("PM", 245), ("HM", 623))),
    Point("P009", "conflict", "How many cycles does XCHW A, SP take?",
          ("1", "2"), None, (("PM", 212), ("PM", 230), ("PM", 249), ("HM", 622))),
    Point("P010", "misprint", "Does Z test the sign bit or the entire result?",
          ("sign bit", "entire result"), "entire result",
          (("PM", 27), ("PM", 28), ("PM", 49), ("PM", 53), ("PM", 132), ("HM", 9))),
    Point("P011", "misprint", "Which IL bit occupies bit 5 of PS?",
          ("IL0", "IL1"), "IL1",
          (("PM", 26), ("PM", 27), ("PM", 90), ("HM", 6), ("HM", 9), ("HM", 10))),
    Point("P013", "misprint", "Which vector bytes serve requests 6 through 9?",
          ("PM table entries", "FFEE/FFEF, FFEC/FFED, FFEA/FFEB, FFE8/FFE9"),
          "FFEE/FFEF, FFEC/FFED, FFEA/FFEB, FFE8/FFE9",
          (("PM", 15), ("PM", 16), ("PM", 258), ("DS", 56))),
    Point("P014", "misprint", "Which CALLV numbers share addresses with IRQ22 and IRQ23?",
          ("6 then 7", "7 then 6"), "7 then 6",
          (("PM", 15), ("PM", 16), ("PM", 42), ("PM", 47), ("PM", 84), ("HM", 620), ("DS", 56))),
    Point("P015", "misprint", "What byte does the BBS bit-zero example require?",
          ("B0", "B8"), "B8", (("PM", 61), ("PM", 63), ("PM", 64), ("PM", 234), ("HM", 625))),
    Point("P016", "misprint", "Which N value takes BP?",
          ("1", "0"), "0", (("PM", 77), ("PM", 78), ("PM", 234), ("HM", 624))),
    Point("P017", "misprint", "Which address contains the opcode in the BC example?",
          ("F802", "E802"), "E802", (("PM", 65), ("PM", 66))),
    Point("P018", "misprint", "What does the PUSHW A illustration store at 5677?",
          ("32", "34"), "34", (("PM", 13), ("PM", 17), ("PM", 20), ("PM", 178), ("PM", 256))),
    Point("P019", "misprint", "Does PUSHW read memory or save the register below the old SP?",
          ("load the register", "store before decrement", "store below old SP"), "store below old SP",
          (("PM", 13), ("PM", 178), ("PM", 179), ("PM", 222), ("PM", 236), ("PM", 256), ("HM", 624))),
    Point("P020", "misprint", "Where does the CALLV 3 example read the target?",
          ("1234", "FFC6 and FFC7"), "FFC6 and FFC7",
          (("PM", 15), ("PM", 47), ("HM", 619), ("HM", 620))),
    Point("P021", "misprint", "How wide is the divisor in DIVU?",
          ("AL", "A"), "A", (("PM", 45), ("PM", 114), ("PM", 231), ("HM", 618), ("HM", 623))),
    Point("P022", "misprint", "What is the width of the MOV @A, T store?",
          ("word", "byte"), "byte", (("PM", 130), ("PM", 131), ("PM", 138), ("PM", 229), ("PM", 254), ("HM", 622))),
    Point("P024", "misprint", "Which destination receives the SUBCW result?",
          ("AL", "A"), "A", (("PM", 194), ("PM", 195), ("PM", 231), ("HM", 623))),
    Point("P025", "misprint", "How wide is the INC register operation?",
          ("word", "byte"), "byte", (("PM", 116), ("PM", 231), ("PM", 255), ("HM", 623))),
    Point("P027", "misprint", "Which address does the MOVW A, PC example report?",
          ("opcode address", "next instruction"), "next instruction",
          (("PM", 44), ("PM", 148), ("PM", 149), ("PM", 222), ("HM", 617))),
    Point("P030", "misprint", "Is the call with vector index two a CALL or a CALLV?",
          ("CALL", "CALLV"), "CALLV",
          (("PM", 81), ("PM", 83), ("PM", 84), ("PM", 234), ("HM", 619), ("HM", 620))),
    Point("P031", "silent", "Does DAA keep a set H or replace it with the correction's half carry?",
          ("keep H", "recompute H"), None,
          (("PM", 27), ("PM", 99), ("PM", 100), ("PM", 101), ("PM", 103),
           ("PM", 232), ("PM", 242), ("HM", 9), ("HM", 623))),
    Point("P032", "silent", "Can a higher priority request interrupt before the first handler instruction?",
          ("accept immediately", "wait for an instruction"), None,
          (("PM", 35), ("PM", 36), ("PM", 37), ("PM", 259), ("HM", 76), ("HM", 77), ("HM", 78))),
    Point("P033", "silent", "When the interrupt frame overlaps 0078, which version of RP and DP is sampled?",
          ("pointers before the stack operation", "pointers updated during the stack operation"), None,
          (("PM", 26), ("PM", 28), ("PM", 184), ("PM", 257), ("PM", 259),
           ("HM", 5), ("HM", 6), ("HM", 76), ("HM", 79))),
    Point("P034", "misprint", "Which CALLV column on PM 84 holds the high byte of the destination?",
          ("left", "right"), "left",
          (("PM", 15), ("PM", 17), ("PM", 42), ("PM", 47), ("PM", 84), ("PM", 255),
           ("HM", 615), ("HM", 619), ("HM", 620))),
    Point("P035", "misprint", "How many cycles does CMP dir, #d8 occupy despite the missing bus row?",
          ("three listed rows", "four cycles"), "four cycles",
          (("PM", 95), ("PM", 233), ("PM", 253), ("HM", 624))),
)


def _signed(byte):
    return byte - 256 if byte & 128 else byte


def _length(op, row, col):
    # PM 228-236, HM 622-625. The two memory/immediate rows
    # use a separate address byte only for direct and indexed forms.
    if op in (0x21, 0x31, 0x60, 0x61, 0xC4, 0xD4) or 0xE4 <= op <= 0xE7:
        return 3
    if row == 11 or op in (0x85, 0x86, 0x95, 0x96):
        return 3
    if row == 10 or op >= 0xF8 or 0x87 <= op <= 0x8F or 0x97 <= op <= 0x9F:
        return 2
    if (row < 8 and col in (4, 5, 6)) or (row in (12, 13) and col in (5, 6)):
        return 2
    return 1


class Cpu:
    a: int
    t: int
    ix: int
    ep: int
    sp: int
    pc: int
    rp: int
    dp: int
    il: int
    h: int
    i: int
    n: int
    z: int
    v: int
    c: int
    mem: bytearray
    requests: int
    levels: list[int]

    def __init__(self) -> None:
        self.a = self.t = self.ix = self.ep = self.sp = self.pc = 0
        self.rp = self.dp = self.il = 0
        self.h = self.i = self.n = self.z = self.v = self.c = 0
        self.mem = bytearray(65536)
        self.requests = 0
        self.levels = [3] * 24
        self.forget()

    def forget(self) -> None:
        self._old_limit = None
        self._after_entry = False

    # PM 26-28, HM 5-10. Whether the mirror is live during the stack accesses
    # of an interrupt entry or RETI is open: P033.
    def _ps(self):
        return ((self.rp << 11) | (self.dp << 8) | (self.h << 7) |
                (self.i << 6) | (self.il << 4) | (self.n << 3) |
                (self.z << 2) | (self.v << 1) | self.c)

    def _set_ps(self, word):
        self.rp = word >> 11
        self.dp = (word >> 8) & 7
        self.h = (word >> 7) & 1
        self.i = (word >> 6) & 1
        self.il = (word >> 4) & 3
        self.n = (word >> 3) & 1
        self.z = (word >> 2) & 1
        self.v = (word >> 1) & 1
        self.c = word & 1

    def _begin(self):
        self._bus = []
        self._open = []
        self._wrapped = False

    def _address(self, value):
        if not 0 <= value <= 0xFFFF:
            self._wrapped = True
        return value & 0xFFFF

    def _read(self, addr, rmw=0):
        value = (self.rp << 3) | self.dp if addr == 0x78 else self.mem[addr]
        self._bus.append(Access("r", addr, value, rmw))
        return value

    def _write(self, addr, value):
        if addr == 0x78:
            self.rp, self.dp = divmod(value, 8)
        else:
            self.mem[addr] = value
        self._bus.append(Access("w", addr, value, 0))

    # PM 13-17, 245-259, HM 13. A push visits the low byte first.
    def _word(self, addr):
        high = self._read(addr)
        return high << 8 | self._read(self._address(addr + 1))

    def _store_word(self, addr, word):
        self._write(addr, word >> 8)
        self._write(self._address(addr + 1), word & 255)

    def _push(self, word):
        self._write(self._address(self.sp - 1), word & 255)
        self.sp = self._address(self.sp - 2)
        self._write(self.sp, word >> 8)

    def _pop(self):
        word = self._word(self.sp)
        self.sp = self._address(self.sp + 2)
        return word

    # PM 14, 27, 29-31, 40-41, HM 6-7, 613-615. DS 20-23
    # restricts physical RAM, while the model supplies every byte.
    def _direct(self, byte):
        return byte + (self.dp << 7) if byte >= 128 else byte

    def _operand_address(self, col, byte):
        if col == 5:
            return self._direct(byte)
        if col == 6:
            return self._address(self.ix + _signed(byte))
        if col == 7:
            return self.ep
        return 0x100 + (self.rp << 3) + (col & 7)

    # PM 27, 33-37, HM 10, 72-78, DS 56.
    def due(self) -> Due:
        limit = self.il if self.i else 0
        if not self.requests or (not limit and self._old_limit is None):
            return Due(None, ())
        winner = None
        best = 3
        for number, level in enumerate(self.levels):
            if level < best and self.requests & (1 << number):
                best, winner = level, number
                if not level:
                    break
        request = winner if best < limit else None
        if self._after_entry and request is not None:
            return Due(request, (Open("accept", "P032", ()),))
        if self._old_limit is not None and (best < limit) != (best < self._old_limit):
            return Due(request, (Open("accept", "P007", ()),))
        return Due(request, ())

    def step(self) -> Step:
        due = self.due()
        if due.request is None:
            result = self.step_instruction()
        else:
            result = self.enter_interrupt(due.request)
        if due.open:
            return result._replace(open=due.open + result.open)
        return result

    def enter_interrupt(self, request: int) -> Step:
        # PM 15-16, 35, 37, 259, HM 76-79, DS 56.
        self.forget()
        self._begin()
        target = self._word(0xFFFA - 2 * request)
        saved = self._ps()
        self._push(self.pc)
        # PM 259 writes PSH last. A preceding write to 0078 can
        # change the pointers before that byte is sampled.
        self._write(self._address(self.sp - 1), saved & 255)
        self.sp = self._address(self.sp - 2)
        high = saved >> 8
        if high != (self.rp << 3 | self.dp):
            self._open.append(Open(f"mem:{self.sp:04x}", "P033", ()))
            high = self.mem[self.sp]
        self._write(self.sp, high)
        self.il = self.levels[request]
        self.pc = target
        self._after_entry = True
        return Step("interrupt", None, 0, request, 9, tuple(self._bus), tuple(self._open), self._wrapped)

    def reset(self) -> Step:
        # PM 15-16, 19, 38, 258, HM 2, 4-5, 64. The initial PC
        # points to mode data. Execution starts at the vector target.
        self.forget()
        self._begin()
        self.a = self.t = self.ix = self.ep = self.sp = 0
        self._set_ps(0x30)
        if self._read(0xFFFD):
            self._open.append(Open("start", "P006", ()))
        self.pc = self._word(0xFFFE)
        return Step("reset", None, 0, None, 7, tuple(self._bus), tuple(self._open), False)

    # PM 27-28, HM 9-10.
    def _nz(self, result, sign=128):
        self.n = int(bool(result & sign))
        self.z = int(result == 0)

    def _set_low(self, result):
        self.a = (self.a & 0xFF00) | result

    def _arithmetic(self, left, right, carry, subtract, sign):
        mask = 2 * sign - 1
        if subtract:
            raw = left - right - carry
            self.h = int((left & 15) < (right & 15) + carry)
            self.c = int(raw < 0)
            overflow = (left ^ right) & (left ^ raw)
        else:
            raw = left + right + carry
            self.h = int((left & 15) + (right & 15) + carry > 15)
            self.c = int(raw > mask)
            overflow = ~(left ^ right) & (left ^ raw)
        self.v = int(bool(overflow & sign))
        result = raw & mask
        self._nz(result, sign)
        return result

    def _alu(self, row, col, byte):
        # PM 49-59, 91-98, 172-176, 190-195, 216-221, 230-233,
        # 239-242, 245-248, HM 623-624.
        word = col == 3
        sign = 0x8000 if word else 0x80
        mask = 2 * sign - 1
        left = self.a & mask
        if col <= 3:
            right = self.t & mask
            if row in (1, 3):
                left, right = right, left
            cycles = 1
        elif col == 4:
            right = byte
            cycles = 2
        else:
            right = self._read(self._operand_address(col, byte))
            cycles = 3 if col in (5, 6) else 2

        if row <= 3:
            result = self._arithmetic(left, right, self.c if row != 1 else 0, row != 2, sign)
            if row == 1:
                if word:
                    self._open.append(Open("cycles", "P008", (1, 2)))
                return cycles
        else:
            if row == 5:
                result = left ^ right
            elif row == 6:
                result = left & right
            else:
                result = left | right
            self._nz(result, sign)
            self.v = 0
            self._open.append(Open("h", "P004", ()))
        self.a = (self.a & ~mask) | result
        return cycles

    def _decimal(self, subtract):
        # PM 99-103, 232, 242, 255. Only DAS has an example with H set.
        low = self.a & 255
        high_digit, low_digit = divmod(low, 16)
        if subtract:
            correction = 0x60 * self.c + 6 * self.h
            raw = low - correction
            self.v = int(bool((low ^ correction) & (low ^ raw) & 128))
        else:
            if self.h:
                self._open.append(Open("h", "P031", ()))
            # For H=1 the low digit cannot exceed 3 in the table.
            # The upper bound with C=1 also depends on H.
            if (self.h and low_digit > 3) or (self.c and high_digit > 2 + self.h):
                for item in ("a", "n", "z", "v", "c"):
                    self._open.append(Open(item, "P003", ()))
                return
            self.c = int(self.c or low > 0x99)
            correction = 0x60 * self.c + 6 * int(self.h or low_digit > 9)
            raw = low + correction
            self.v = int(bool(~(low ^ correction) & (low ^ raw) & 128))
        self._set_low(raw & 255)
        self._nz(self.a & 255)

    def _increment(self, row, col):
        # PM 104-113, 116-125, 231, 233, 239-240, 248, 255.
        delta = 1 if row == 12 else -1
        if col >= 8:
            addr = self._operand_address(col, 0)
            old = self._read(addr, 1)
            result = (old + delta) & 255
            self._write(addr, result)
            self._nz(result)
            self.v = int(old == (0x7F if delta == 1 else 0x80))
            cycles = 3
        else:
            reg = ("a", "sp", "ix", "ep")[col]
            old = getattr(self, reg)
            result = (old + delta) & 0xFFFF
            setattr(self, reg, result)
            if col == 0:
                self._nz(result, 0x8000)
            cycles = 1
        half = int(not 0 <= (old & 15) + delta <= 15)
        if col in (1, 2, 3):
            if self.h != half:
                self._open.append(Open("h", "P005", ()))
        else:
            self.h = half
        return cycles

    def _transfer(self, op, row, col, first, second):
        # PM 21-25, 130-141, 152-153, 228-230, 237, 247-248, 251-254.
        # Only these loads copy the old accumulator into T.
        if op == 0x04:
            value, cycles = first, 2
        elif op in (0x60, 0x61, 0xC4, 0xD4):
            addr = first << 8 | second
            if op == 0x61:
                self._write(addr, self.a & 255)
                return 4
            if op == 0xD4:
                self._store_word(addr, self.a)
                return 5
            if op == 0xC4:
                self.t, self.a = self.a, self._word(addr)
                self._nz(self.a, 0x8000)
                return 5
            value, cycles = self._read(addr), 4
        elif op in (0x82, 0x83, 0x92, 0x93):
            if op == 0x82:
                self._write(self.a, self.t & 255)
                return 2
            if op == 0x83:
                self._store_word(self.a, self.t)
                return 3
            if op == 0x93:
                self.t, self.a = self.a, self._word(self.a)
                self._nz(self.a, 0x8000)
                return 3
            value, cycles = self._read(self.a), 2
        else:
            addr = self._operand_address(col, first)
            cycles = 3 if col in (5, 6) else 2
            if row == 4:
                self._write(addr, self.a & 255)
                return cycles
            if row == 13:
                self._store_word(addr, self.a)
                return cycles + 1
            if row == 12:
                self.t, self.a = self.a, self._word(addr)
                self._nz(self.a, 0x8000)
                return cycles + 1
            value = self._read(addr)
        self.t = (self.t & 0xFF00) | (self.a & 255)
        self._set_low(value)
        self._nz(value)
        return cycles

    def _execute(self, op, row, col, first, second, pc):
        # PM 49-59, 91-98, 172-176, 190-195, 216-221.
        if row in (1, 2, 3, 5, 6, 7) and col >= 2:
            return self._alu(row, col, first)

        # PM 130-141, 152-153, 228-229, 247-248, 251-254.
        if ((row in (0, 4) and col >= 4) or op in (0x60, 0x61, 0x82, 0x83, 0x92, 0x93)
                or (row in (12, 13) and 4 <= col <= 7)):
            return self._transfer(op, row, col, first, second)

        # PM 134, 95, 228, 233, 253-254. The immediate follows
        # the addressing operand, if there is one.
        if row in (8, 9) and col >= 5:
            addr = self._operand_address(col, first)
            has_address_byte = col in (5, 6)
            data = second if has_address_byte else first
            if row == 8:
                self._write(addr, data)
            else:
                self._arithmetic(self._read(addr), data, 0, True, 128)
            return 4 if has_address_byte else 3

        # PM 85, 196, 230, 250, HM 621. Only the read has RMW set.
        if row == 10:
            addr = self._direct(first)
            bit = 1 << (col & 7)
            value = self._read(addr, 1)
            self._write(addr, value | bit if col >= 8 else value & ~bit)
            return 4

        # PM 61-64, 234, 242, 250. Z describes the tested bit
        # regardless of which branch instruction is used.
        if row == 11:
            value = self._read(self._direct(first))
            self.z = int(not (value & (1 << (col & 7))))
            if self.z == (col < 8):
                self.pc = self._address(self.pc + _signed(second))
            return 5

        # PM 104-113, 116-125, 231, 233, 248, 255.
        if row in (12, 13):
            return self._increment(row, col)

        # PM 65-80, 234, 242, 256, HM 624.
        if op >= 0xF8:
            tested = (self.c, self.n, self.z, self.n ^ self.v)[(col - 8) // 2]
            if tested == (col & 1):
                self.pc = self._address(self.pc + _signed(first))
                return 4
            return 2

        # PM 15, 42, 47, 81-84, 234, 255, 257, HM 619-620.
        if 0xE8 <= op <= 0xEF:
            target = self._word(0xFFC0 + 2 * (col & 7))
            self._push(self.pc)
            self.pc = target
            return 7
        if op == 0x31:
            self._push(self.pc)
            self.pc = first << 8 | second
            return 6

        # PM 126-129, 234, 249, 257.
        if op == 0xE0:
            self.pc = self.a
            return 3
        if op == 0x21:
            self.pc = first << 8 | second
            return 4

        # PM 178-185, 235-236, 256-257, HM 79.
        if op in (0x40, 0x41):
            self._push(self.ix if col else self.a)
            return 4
        if op in (0x50, 0x51):
            if col:
                self.ix = self._pop()
            else:
                self.a = self._pop()
            return 3
        if op == 0x20:
            self.pc = self._pop()
            return 6
        if op == 0x30:
            # PM 257, HM 79. The bus reads PS first, but the point
            # at which the restored pointers reach the mirror is unclear.
            old_bank = self.rp << 3 | self.dp
            self._set_ps(self._pop())
            pc_address = self.sp
            self.pc = self._pop()
            if pc_address in (0x77, 0x78) and old_bank != (self.rp << 3 | self.dp):
                self._open.append(Open("pc", "P033", ()))
                self.pc = pc
            return 8

        # PM 142-167, 229-230, 238, 249, 254-255.
        if op == 0x70:
            self.a = self._ps()
        elif op == 0x71:
            self._set_ps(self.a)
        elif 0xE1 <= op <= 0xE3:
            setattr(self, ("sp", "ix", "ep")[col - 1], self.a)
        elif 0xE4 <= op <= 0xE7:
            value = first << 8 | second
            if op == 0xE4:
                self.t, self.a = self.a, value
                self._nz(value, 0x8000)
            else:
                setattr(self, ("sp", "ix", "ep")[col - 5], value)
            return 3
        elif op == 0xF0:
            # PM 44, 148-149, HM 617.
            self.a = self.pc
            return 2
        elif 0xF1 <= op <= 0xF3:
            self.a = getattr(self, ("sp", "ix", "ep")[col - 1])
        elif op == 0xF4:
            # PM 45-46, 210-211, 235, 250, HM 618.
            self.a, self.pc = self.pc, self.a
            return 3
        elif 0xF5 <= op <= 0xF7:
            # PM 206-209, 212-213, 230, 249, HM 622.
            reg = ("sp", "ix", "ep")[col - 5]
            old = getattr(self, reg)
            setattr(self, reg, self.a)
            self.a = old
            if op == 0xF5:
                self._open.append(Open("cycles", "P009", (1, 2)))
        elif op == 0x10:
            # PM 202-203, 230, 245.
            self.a = (self.a & 255) << 8 | self.a >> 8
        elif op == 0x42:
            # PM 204-205, 230, 245.
            low = self.a & 255
            self._set_low(self.t & 255)
            self.t = (self.t & 0xFF00) | low
        elif op == 0x43:
            # PM 214-215, 230, 245.
            self.a, self.t = self.t, self.a
        elif op == 0x01:
            # PM 45, 168-169, 231, 258, HM 617-618.
            self.a = (self.a & 255) * (self.t & 255)
            return 8
        elif op == 0x11:
            # PM 45, 114-115, 231, 240, 258, HM 618.
            self.z = int(self.a == 0)
            if self.z:
                self._open.extend((Open("a", "P002", ()), Open("t", "P002", ())))
            else:
                self.a, self.t = divmod(self.t, self.a)
            return 17
        elif op in (0x02, 0x03):
            # PM 186-189, 231-232, 242, 255.
            low = self.a & 255
            if op == 2:
                result = (low << 1 | self.c) & 255
                self.c = low >> 7
            else:
                result = (self.c << 7) | (low >> 1)
                self.c = low & 1
            self._set_low(result)
            self._nz(result)
            self._open.append(Open("h", "P004", ()))
        elif op in (0x84, 0x94):
            # PM 99-103, 232, 242, 255.
            self._decimal(op == 0x94)
        elif op in (0x80, 0x90):
            # PM 89-90, 200-201, 236, 244, 245.
            self.i = row - 8
        elif op in (0x81, 0x91):
            # PM 87-88, 198-199, 236, 243, 245.
            self.c = row - 8
        # 00 NOP, PM 170, 236, 243, 245.
        return 1

    def step_instruction(self) -> Step:
        # PM 17, 20, 225-236, HM 13, 625.
        pc = self.pc
        op = self.mem[pc]
        if op == 0x44:
            return Step("undefined", op, 1, None, 0, (), (), False)
        self._after_entry = False
        self._begin()
        row, col = divmod(op, 16)
        length = _length(op, row, col)
        first = self.mem[(pc + 1) & 0xFFFF] if length >= 2 else 0
        second = self.mem[(pc + 2) & 0xFFFF] if length == 3 else 0
        self.pc = self._address(pc + length)
        before = self.il if self.i else 0
        cycles = self._execute(op, row, col, first, second, pc)
        after = self.il if self.i else 0
        self._old_limit = before if before != after else None
        return Step("instruction", op, length, None, cycles,
                    tuple(self._bus), tuple(self._open), self._wrapped)


def _check():
    limits = dict.fromkeys(("a", "t", "ix", "ep", "pc", "sp"), 65536)
    limits.update(rp=32, dp=8, il=4, requests=1 << 24)
    limits.update(dict.fromkeys("hinzvc", 2))
    points = {point.id: point for point in POINTS}
    assert len(points) == len(POINTS)
    for point in POINTS:
        assert len(point.id) == 4 and point.id[0] == "P" and point.id[1:].isdigit()
        assert point.why in ("silent", "undefined", "conflict", "misprint")
        assert point.src and all(doc in ("PM", "HM", "DS") and page > 0 for doc, page in point.src)
        assert (point.used is not None) == (point.why == "misprint")
        assert point.used is None or point.used in point.readings

    def check_step(cpu, step, memory):
        assert isinstance(step, Step) and step.kind in ("instruction", "undefined", "reset", "interrupt")
        assert type(step.length) is int and 0 <= step.length <= 3
        assert type(step.cycles) is int and 0 <= step.cycles <= 17
        assert type(step.wrapped) is bool
        assert type(step.bus) is tuple and type(step.open) is tuple
        if step.kind in ("instruction", "undefined"):
            assert type(step.opcode) is int and 0 <= step.opcode < 256
            assert step.length > 0
        else:
            assert step.opcode is None and step.length == 0
        if step.kind == "interrupt":
            assert type(step.request) is int and 0 <= step.request < 24
        else:
            assert step.request is None
        if step.kind == "undefined":
            assert step == Step("undefined", step.opcode, 1, None, 0, (), (), False)
        else:
            assert step.cycles > 0

        for name, end in limits.items():
            value = getattr(cpu, name)
            assert type(value) is int and 0 <= value < end
        assert type(cpu.mem) is bytearray and len(cpu.mem) == 65536
        assert type(cpu.levels) is list and len(cpu.levels) == 24
        assert all(type(level) is int and 0 <= level < 4 for level in cpu.levels)

        for entry in step.bus:
            assert isinstance(entry, Access) and entry.kind in ("r", "w")
            assert type(entry.addr) is int and 0 <= entry.addr < 65536
            assert type(entry.value) is int and 0 <= entry.value < 256
            assert type(entry.rmw) is int and entry.rmw in (0, 1)
            if entry.kind == "w":
                memory[entry.addr] = entry.value
        memory[0x78] = cpu.mem[0x78]
        if not any(item.item in ("order", "bus") for item in step.open):
            assert cpu.mem == memory
        for item in step.open:
            assert isinstance(item, Open) and type(item.choices) is tuple
            point = points[item.point]
            assert point.why != "misprint"
            name = item.item
            if name == "accept":
                assert all(x is None or type(x) is int and 0 <= x < 24 for x in item.choices)
                if item.choices:
                    assert item.choices[0] == step.request
                continue
            if name in ("order", "rmw", "bus", "start"):
                assert not item.choices
                continue
            if name == "cycles":
                end = 18
                actual = step.cycles
            elif name.startswith("mem:"):
                addr = int(name[4:], 16)
                assert name == f"mem:{addr:04x}" and addr < 65536
                end = 256
                actual = cpu.mem[addr]
            else:
                assert name in limits and name != "requests"
                end = limits[name]
                actual = getattr(cpu, name)
            assert bool(item.choices) == (point.why == "conflict")
            assert all(type(x) is int and 0 <= x < end for x in item.choices)
            if item.choices:
                assert item.choices[0] == actual

    defined = set()
    undefined = set()
    for pc, a, sp, data in ((0, 0, 0, 0), (0xFFFF, 0xFFFF, 1, 255),
                            (0xFFFE, 0x0078, 0x7A, 0x80), (0x1234, 0x7F9A, 0x77, 0x35)):
        for op in range(256):
            first, second = Cpu(), Cpu()
            for cpu in (first, second):
                cpu.pc, cpu.a, cpu.sp = pc, a, sp
                cpu.t, cpu.ix, cpu.ep = 0x8123, 0xFFFF, 0xFFFF
                cpu.rp, cpu.dp, cpu.il = 31, 7, 3
                cpu.h = cpu.i = cpu.n = cpu.z = cpu.v = cpu.c = data & 1
                cpu.mem[:] = bytes([data]) * 65536
                cpu.mem[pc] = op
            memory = first.mem.copy()
            result = first.step_instruction()
            assert result == second.step_instruction() and vars(first) == vars(second)
            assert result.opcode == op
            check_step(first, result, memory)
            (defined if result.kind == "instruction" else undefined).add(op)
    assert not defined & undefined and len(defined | undefined) == 256
    for request in range(24):
        cpu = Cpu()
        cpu.sp = 0x79
        cpu.i, cpu.il = 1, 3
        cpu.levels[request] = 0
        cpu.requests = 1 << request
        assert cpu.due() == Due(request, ())
        memory = cpu.mem.copy()
        check_step(cpu, cpu.step(), memory)
        cpu.mem[0xFFFD] = request
        memory = cpu.mem.copy()
        check_step(cpu, cpu.reset(), memory)
    print(f"{len(defined)} defined opcodes, {len(undefined)} undefined, {len(POINTS)} points")


if __name__ == "__main__":
    _check()
