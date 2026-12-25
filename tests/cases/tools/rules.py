"""What each instruction does, as read from the three documents.

Every rule was written from its own page. The comment at each rule gives the
printed page(s): PM = programming specifications, HM = hardware manual,
DS = data sheet. This file only turns those readings into numbers for the case
files; it is not a general emulator (no wrap-around, no peripherals, no timing
beyond the printed counts).
"""

WORD = ("a", "t", "ix", "ep", "sp", "pc")
SMALL = ("rp", "dp", "h", "i", "il", "n", "z", "v", "c")

# ids of open points used by rules (texts are in points.py)
P_H_NOT_ARITH = "P001"
P_H_OTHER_SUM = "P002"
P_CMPW_CYCLES = "P003"
P_XCHW_SP_CYCLES = "P004"
P_DAA_ROWS = "P005"
P_DIV_ZERO = "P006"
P_H_FLAG_OPS = "P040"


class Step:
    """One step: registers, memory given by the case, and the log of data accesses."""

    def __init__(self, regs, mem, code):
        self.r = dict(regs)
        self.mem = dict(mem)
        self.code = code
        self.bus = []
        self.touched = {}
        self.opened = {}
        self.cycles = None
        self.src = []

    # registers -------------------------------------------------------------
    def put(self, **kw):
        for k, v in kw.items():
            self.r[k] = v
            self.touched[k] = True

    def leave_open(self, item, point, choices=None):
        self.opened[item] = (point, choices)

    @property
    def al(self): return self.r["a"] & 0xFF
    @property
    def ah(self): return self.r["a"] >> 8
    @property
    def tl(self): return self.r["t"] & 0xFF
    @property
    def th(self): return self.r["t"] >> 8

    def put_al(self, v): self.put(a=(self.ah << 8) | v)      # AH stays: PM 24
    def put_tl(self, v): self.put(t=(self.th << 8) | v)      # TH stays: PM 24

    # PS layout: PM 26, HM 6-9
    def ps(self):
        r = self.r
        return (r["rp"] << 11 | r["dp"] << 8 | r["h"] << 7 | r["i"] << 6 | r["il"] << 4
                | r["n"] << 3 | r["z"] << 2 | r["v"] << 1 | r["c"])

    def put_ps(self, w):
        self.put_psh(w >> 8)
        self.put(h=w >> 7 & 1, i=w >> 6 & 1, il=w >> 4 & 3,
                 n=w >> 3 & 1, z=w >> 2 & 1, v=w >> 1 & 1, c=w & 1)

    def put_psh(self, b): self.put(rp=b >> 3, dp=b & 7)

    # memory; address 0078 is the upper byte of PS: PM 26, PM 28, HM 5-6 ------
    def rd(self, addr, rmw=0):
        assert 0 <= addr <= 0xFFFF, hex(addr)
        if addr == 0x78:
            self.src += [("PM", 28), ("HM", 5)]
            v = self.ps() >> 8
        else:
            v = self.mem[addr]
        self.bus.append(["r", addr, v, rmw])
        return v

    def wr(self, addr, v):       # every write row of PM appendix B has RMW 0
        assert 0 <= addr <= 0xFFFF, hex(addr)
        self.bus.append(["w", addr, v, 0])
        if addr == 0x78:
            self.src += [("PM", 28), ("HM", 5)]
            self.put_psh(v)
        else:
            self.mem[addr] = v

    # 16-bit data: upper byte at the lower address, PM 17, HM 13
    def rd16(self, addr):
        hi = self.rd(addr)
        return hi << 8 | self.rd(addr + 1)

    def wr16(self, addr, w):
        self.wr(addr, w >> 8)
        self.wr(addr + 1, w & 0xFF)


def s8(b): return b - 256 if b & 0x80 else b


# effective addresses ---------------------------------------------------------
def ea_dir(s, d):                        # PM 14 table 2-1, PM 40; HM 7
    if d < 0x80:
        return d
    return 0x80 + 0x80 * s.r["dp"] + (d & 0x7F)

def ea_ix(s, off): return s.r["ix"] + s8(off)              # PM 41, HM 614
def ea_ri(s, i): return 0x100 + 8 * s.r["rp"] + i          # PM 13, PM 41, HM 6


# flags -----------------------------------------------------------------------
def nz8(s, v): s.put(n=v >> 7, z=int(v == 0))
def nz16(s, v): s.put(n=v >> 15, z=int(v == 0))

def add(s, x, y, c, bits):               # flag meanings: PM 27-28, HM 9-10
    top, mask = 1 << (bits - 1), (1 << bits) - 1
    full = x + y + c
    res = full & mask
    signed = lambda k: k - (1 << bits) if k & top else k
    exact = signed(x) + signed(y) + c
    s.put(n=int(bool(res & top)), z=int(res == 0),
          v=int(not -top <= exact < top), c=int(full > mask))
    return res, int((x & 15) + (y & 15) + c > 15)

def sub(s, x, y, c, bits):               # x - y - c; C is the borrow: PM 28, PM 239-242
    top, mask = 1 << (bits - 1), (1 << bits) - 1
    full = x - y - c
    res = full & mask
    signed = lambda k: k - (1 << bits) if k & top else k
    exact = signed(x) - signed(y) - c
    s.put(n=int(bool(res & top)), z=int(res == 0),
          v=int(not -top <= exact < top), c=int(full < 0))
    return res, int((x & 15) - (y & 15) - c < 0)


# byte operations on AL -------------------------------------------------------
def op_mov(s, m):       # AL to TL, data to AL, N Z from the data: PM 132, HM 622
    s.put_tl(s.al); s.put_al(m); nz8(s, m)
    s.leave_open("h", P_H_NOT_ARITH)

def op_addc(s, m):      # AL + data + C; H: PM 27, HM 9 and the sequence on PM 100
    res, h = add(s, s.al, m, s.r["c"], 8)
    s.put_al(res); s.put(h=h)

def op_subc(s, m):      # AL - data - C; H: PM 27, HM 9 and the sequence on PM 103
    res, h = sub(s, s.al, m, s.r["c"], 8)
    s.put_al(res); s.put(h=h)

def op_cmp(s, m):       # AL - data, nothing stored: PM 93
    sub(s, s.al, m, 0, 8)
    s.leave_open("h", P_H_OTHER_SUM)

def logic(f):           # N Z from the result, V to 0, C stays
    def g(s, m):
        v = f(s.al, m)
        s.put_al(v); nz8(s, v); s.put(v=0)
        s.leave_open("h", P_H_NOT_ARITH)
    return g

op_and = logic(lambda x, y: x & y)       # PM 57
op_or = logic(lambda x, y: x | y)        # PM 174
op_xor = logic(lambda x, y: x ^ y)       # PM 218

FAMILY = {   # high digit: (operation, name, PM page, PM list page for each form)
    0: (op_mov, "MOV", 132), 1: (op_cmp, "CMP", 93), 2: (op_addc, "ADDC", 51),
    3: (op_subc, "SUBC", 192), 5: (op_xor, "XOR", 218), 6: (op_and, "AND", 57),
    7: (op_or, "OR", 174),
}
LIST = {0: 228, 1: 232, 2: 230, 3: 231, 5: 232, 6: 232, 7: 232}
LIST_LATE = {(3, 4): 230, (3, 8): 230, (7, 5): 233, (7, 6): 233, (7, 7): 233, (7, 8): 233}
HMLIST = {0: 622, 1: 623, 2: 623, 3: 623, 5: 623, 6: 624, 7: 624}


def byte_forms(s, op):
    """A with #d8, dir, @IX+off, @EP, Ri. Counts: PM 51, 57, 93, 132, 174, 192, 218."""
    hi, lo = op >> 4, op & 15
    fn, name, page = FAMILY[hi]
    s.src += [("PM", page), ("PM", LIST_LATE.get((hi, min(lo, 8)), LIST[hi])), ("HM", HMLIST[hi])]
    if lo == 4:
        s.cycles = 2; s.src += [("PM", 246)]; m = s.code[1]
    elif lo == 5:
        s.cycles = 3; s.src += [("PM", 14), ("PM", 247)]; m = s.rd(ea_dir(s, s.code[1]))
    elif lo == 6:
        s.cycles = 3; s.src += [("PM", 41), ("PM", 247)]; m = s.rd(ea_ix(s, s.code[1]))
    elif lo == 7:
        s.cycles = 2; s.src += [("PM", 41), ("PM", 248)]; m = s.rd(s.r["ep"])
    else:
        s.cycles = 2; s.src += [("PM", 41), ("PM", 248)]; m = s.rd(ea_ri(s, op & 7))
    fn(s, m)


def execute(s):
    """Carry out the one instruction in s.code. PC first goes to the next instruction."""
    op = s.code[0]
    hi, lo = op >> 4, op & 15
    r = s.r
    n = len(s.code)
    b1 = s.code[1] if n > 1 else None
    b2 = s.code[2] if n > 2 else None
    nxt = r["pc"] + n
    s.put(pc=nxt)
    cite = lambda *p: s.src.extend(p)
    PM = lambda *p: s.src.extend(("PM", k) for k in p)
    HM = lambda *p: s.src.extend(("HM", k) for k in p)

    if hi in FAMILY and lo >= 4:
        byte_forms(s, op)

    # --- column 0, one or two byte specials ---------------------------------
    elif op == 0x00:  # NOP
        PM(170, 236, 245); s.cycles = 1
    elif op == 0x01:  # MULU: AL times TL to A, T and flags stay
        PM(45, 168, 231, 258); HM(617); s.cycles = 8
        s.put(a=s.al * s.tl)
    elif op == 0x02:  # ROLC: bit 7 to C, C to bit 0; V stays
        PM(186, 232, 255); HM(10); s.cycles = 1
        x = s.al; v = (x << 1 & 0xFF) | r["c"]
        s.put_al(v); nz8(s, v); s.put(c=x >> 7); s.leave_open("h", P_H_NOT_ARITH)
    elif op == 0x03:  # RORC: bit 0 to C, C to bit 7; V stays
        PM(188, 231, 255); HM(10); s.cycles = 1
        x = s.al; v = x >> 1 | r["c"] << 7
        s.put_al(v); nz8(s, v); s.put(c=x & 1); s.leave_open("h", P_H_NOT_ARITH)
    elif op == 0x10:  # SWAP: AH and AL change places
        PM(202, 230, 245); HM(622); s.cycles = 1
        s.put(a=s.al << 8 | s.ah)
    elif op == 0x11:  # DIVU: T / A, quotient to A, rest to T, only Z changes
        PM(45, 114, 231, 258); HM(618); s.cycles = 17
        d = r["a"]
        if d == 0:
            s.put(z=1); s.leave_open("a", P_DIV_ZERO); s.leave_open("t", P_DIV_ZERO)
        else:
            t = r["t"]; s.put(a=t // d, t=t % d, z=0)
    elif op == 0x12:  # CMP A: TL - AL
        PM(91, 231, 245); HM(623); s.cycles = 1
        sub(s, s.tl, s.al, 0, 8); s.leave_open("h", P_H_OTHER_SUM)
    elif op == 0x13:  # CMPW A: T - A; the count is printed as 2 on PM 97, as 1 elsewhere
        PM(97, 231, 245); HM(623)
        s.leave_open("cycles", P_CMPW_CYCLES, [1, 2])
        sub(s, r["t"], r["a"], 0, 16); s.leave_open("h", P_H_OTHER_SUM)
    elif op == 0x20:  # RET: PC from the stack, SP + 2
        PM(182, 235, 256); s.cycles = 6
        s.put(pc=s.rd16(r["sp"])); s.put(sp=r["sp"] + 2)
    elif op == 0x21:  # JMP ext
        PM(128, 234, 257); s.cycles = 4
        s.put(pc=b1 << 8 | b2)
    elif op == 0x22:  # ADDC A: AL + TL + C
        PM(27, 49, 230, 245); HM(9, 623); s.cycles = 1; op_addc(s, s.tl)
    elif op == 0x23:  # ADDCW A: A + T + C
        PM(53, 230, 245); HM(623); s.cycles = 1
        res, _ = add(s, r["a"], r["t"], r["c"], 16); s.put(a=res)
        s.leave_open("h", P_H_OTHER_SUM)
    elif op == 0x30:  # RETI: PS then PC from the stack, SP + 4
        PM(184, 235, 257); HM(79); s.cycles = 8
        sp = r["sp"]
        ps = s.rd16(sp); pc = s.rd16(sp + 2)
        s.put_ps(ps); s.put(pc=pc, sp=sp + 4)
    elif op == 0x31:  # CALL ext: return address on the stack
        PM(81, 82, 234, 257); s.cycles = 6
        push(s, nxt); s.put(pc=b1 << 8 | b2)
    elif op == 0x32:  # SUBC A: TL - AL - C
        PM(27, 190, 231, 245); HM(9, 623); s.cycles = 1
        res, h = sub(s, s.tl, s.al, r["c"], 8); s.put_al(res); s.put(h=h)
    elif op == 0x33:  # SUBCW A: T - A - C
        PM(194, 231, 245); HM(623); s.cycles = 1
        res, _ = sub(s, r["t"], r["a"], r["c"], 16); s.put(a=res)
        s.leave_open("h", P_H_OTHER_SUM)
    elif op in (0x40, 0x41):  # PUSHW A / IX
        PM(20, 178, 236, 256); s.cycles = 4
        push(s, r["a"] if op == 0x40 else r["ix"])
    elif op in (0x50, 0x51):  # POPW A / IX: T stays (columns TL TH on PM 236)
        PM(180, 236, 256); HM(624); s.cycles = 3
        w = s.rd16(r["sp"]); s.put(sp=r["sp"] + 2)
        s.put(**{"a" if op == 0x50 else "ix": w})
    elif op == 0x42:  # XCH A,T: AL and TL change places
        PM(204, 230, 245); HM(622); s.cycles = 1
        x, y = s.al, s.tl; s.put_al(y); s.put_tl(x)
    elif op == 0x43:  # XCHW A,T
        PM(214, 230, 245); HM(622); s.cycles = 1
        s.put(a=r["t"], t=r["a"])
    elif op in (0x45, 0x46, 0x47) or hi == 4 and lo >= 8:  # MOV EA,A
        PM(136, 228); HM(622)
        if op == 0x45: PM(14, 247); ea = ea_dir(s, b1); s.cycles = 3
        elif op == 0x46: PM(41, 247); ea = ea_ix(s, b1); s.cycles = 3
        elif op == 0x47: PM(248); ea = r["ep"]; s.cycles = 2
        else: PM(41, 248); ea = ea_ri(s, op & 7); s.cycles = 2
        s.wr(ea, s.al)
    elif op in (0x52, 0x62, 0x72):  # XOR / AND / OR A with T
        page, f, hl = {0x52: (216, op_xor, 623), 0x62: (55, op_and, 623), 0x72: (172, op_or, 624)}[op]
        PM(page, 232, 245); HM(hl); s.cycles = 1; f(s, s.tl)
    elif op in (0x53, 0x63, 0x73):  # word forms
        page, f = {0x53: (220, lambda x, y: x ^ y), 0x63: (59, lambda x, y: x & y),
                   0x73: (176, lambda x, y: x | y)}[op]
        PM(page, 231, 245); HM(623); s.cycles = 1
        w = f(r["a"], r["t"]); s.put(a=w); nz16(s, w); s.put(v=0)
        s.leave_open("h", P_H_NOT_ARITH)
    elif op == 0x60:  # MOV A,ext
        PM(132, 228, 251); HM(622); s.cycles = 4
        op_mov(s, s.rd(b1 << 8 | b2))
    elif op == 0x61:  # MOV ext,A
        PM(136, 228, 251); HM(622); s.cycles = 4
        s.wr(b1 << 8 | b2, s.al)
    elif op == 0x70:  # MOVW A,PS: T stays
        PM(26, 146, 229, 255); HM(9); s.cycles = 1
        s.put(a=s.ps())
    elif op == 0x71:  # MOVW PS,A
        PM(26, 162, 229, 255); HM(9); s.cycles = 1
        s.put_ps(r["a"])

    # --- columns 8 and 9 ------------------------------------------------------
    elif op in (0x80, 0x81, 0x90, 0x91):  # CLRI, CLRC, SETI, SETC; H isn't named
        PM({0x80: 89, 0x81: 87, 0x90: 200, 0x91: 198}[op], 236, 245); s.cycles = 1
        if op & 1: s.put(c=op >> 4 & 1)
        else: HM(10); s.put(i=op >> 4 & 1)
        s.leave_open("h", P_H_FLAG_OPS)
    elif op == 0x82:  # MOV @A,T: one byte, TL
        PM(130, 229, 254); HM(622); s.cycles = 2; s.wr(r["a"], s.tl)
    elif op == 0x92:  # MOV A,@A
        PM(132, 228, 254); HM(622); s.cycles = 2; op_mov(s, s.rd(r["a"]))
    elif op == 0x83:  # MOVW @A,T
        PM(138, 229, 254); HM(622); s.cycles = 3; s.wr16(r["a"], r["t"])
    elif op == 0x84:  # DAA, table on PM 100
        PM(99, 100, 232, 255); s.cycles = 1; daa(s)
    elif op == 0x94:  # DAS, table on PM 103
        PM(102, 103, 232, 255); s.cycles = 1
        c = r["c"]                       # C ends as it was
        res, _ = sub(s, s.al, 6 * r["h"] + 0x60 * c, 0, 8); s.put_al(res); s.put(c=c)
        s.leave_open("h", P_H_NOT_ARITH)
    elif op in (0x85, 0x86, 0x87) or hi == 8 and lo >= 8:  # MOV EA,#d8
        PM(134, 228); HM(622)
        if op == 0x85: PM(14, 253); s.wr(ea_dir(s, b1), b2); s.cycles = 4
        elif op == 0x86: PM(41, 253); s.wr(ea_ix(s, b1), b2); s.cycles = 4
        elif op == 0x87: PM(253); s.wr(r["ep"], b1); s.cycles = 3
        else: PM(41, 254); s.wr(ea_ri(s, op & 7), b1); s.cycles = 3
    elif op in (0x95, 0x96, 0x97) or hi == 9 and lo >= 8:  # CMP EA,#d8: memory - d8
        PM(95, 233); HM(624)
        if op == 0x95: PM(14, 253); x, y = s.rd(ea_dir(s, b1)), b2; s.cycles = 4
        elif op == 0x96: PM(41, 253); x, y = s.rd(ea_ix(s, b1)), b2; s.cycles = 4
        elif op == 0x97: PM(253); x, y = s.rd(r["ep"]), b1; s.cycles = 3
        else: PM(41, 254); x, y = s.rd(ea_ri(s, op & 7)), b1; s.cycles = 3
        sub(s, x, y, 0, 8); s.leave_open("h", P_H_OTHER_SUM)

    # --- bits -----------------------------------------------------------------
    elif hi == 0xA:  # CLRB (A0-A7), SETB (A8-AF): read, then write the whole byte
        PM(85 if lo < 8 else 196, 14, 230, 250); HM(621); s.cycles = 4
        ea = ea_dir(s, b1); bit = 1 << (op & 7)
        x = s.rd(ea, 1)
        s.wr(ea, x & ~bit & 0xFF if lo < 8 else x | bit)
    elif hi == 0xB:  # BBC (B0-B7), BBS (B8-BF): Z is the inverse of the bit
        PM(61 if lo < 8 else 63, 14, 234, 250); HM(624); s.cycles = 5
        bit = s.rd(ea_dir(s, b1)) >> (op & 7) & 1
        s.put(z=1 - bit); s.leave_open("h", P_H_NOT_ARITH)
        if bit == (0 if lo < 8 else 1):
            s.put(pc=nxt + s8(b2))

    # --- word loads, stores, counts --------------------------------------------
    elif op in (0xC4, 0xC5, 0xC6, 0xC7, 0x93, 0xE4):  # MOVW A,EA: old A to T
        PM(140, 229); HM(622)
        if op == 0xC4: PM(251); w = s.rd16(b1 << 8 | b2); s.cycles = 5
        elif op == 0xC5: PM(14, 251); w = s.rd16(ea_dir(s, b1)); s.cycles = 4
        elif op == 0xC6: PM(41, 252); w = s.rd16(ea_ix(s, b1)); s.cycles = 4
        elif op == 0xC7: PM(252); w = s.rd16(r["ep"]); s.cycles = 3
        elif op == 0x93: PM(254); w = s.rd16(r["a"]); s.cycles = 3
        else: PM(254); w = b1 << 8 | b2; s.cycles = 3
        s.put(t=r["a"]); s.put(a=w); nz16(s, w); s.leave_open("h", P_H_NOT_ARITH)
    elif op in (0xD4, 0xD5, 0xD6, 0xD7):  # MOVW EA,A
        PM(152, 228 if op in (0xD5, 0xD6) else 229); HM(622)
        if op == 0xD4: PM(251); s.wr16(b1 << 8 | b2, r["a"]); s.cycles = 5
        elif op == 0xD5: PM(14, 252); s.wr16(ea_dir(s, b1), r["a"]); s.cycles = 4
        elif op == 0xD6: PM(41, 252); s.wr16(ea_ix(s, b1), r["a"]); s.cycles = 4
        else: PM(252); s.wr16(r["ep"], r["a"]); s.cycles = 3
    elif op in (0xC0, 0xD0):  # INCW A / DECW A: N Z only
        PM(118 if op == 0xC0 else 106, 231, 248); HM(623); s.cycles = 1
        w = r["a"] + (1 if op == 0xC0 else -1) & 0xFFFF
        s.put(a=w); nz16(s, w); s.leave_open("h", P_H_OTHER_SUM)
    elif hi in (0xC, 0xD) and lo in (1, 2, 3):  # INCW / DECW SP IX EP: N Z V C stay, H isn't named
        page = {0xC1: 124, 0xC2: 122, 0xC3: 120, 0xD1: 112, 0xD2: 110, 0xD3: 108}[op]
        PM(page, 233 if lo == 1 else 231, 248); HM(624 if lo == 1 else 623); s.cycles = 1
        k = ("", "sp", "ix", "ep")[lo]
        s.put(**{k: r[k] + (1 if hi == 0xC else -1) & 0xFFFF}); s.leave_open("h", P_H_OTHER_SUM)
    elif hi in (0xC, 0xD):  # INC Ri / DEC Ri: N Z V, C stays
        PM(116 if hi == 0xC else 104, 13, 231, 255); HM(623); s.cycles = 3
        ea = ea_ri(s, op & 7); x = s.rd(ea, 1); keep = r["c"]
        res, _ = (add if hi == 0xC else sub)(s, x, 1, 0, 8)
        s.put(c=keep); s.wr(ea, res); s.leave_open("h", P_H_OTHER_SUM)

    # --- columns E and F ---------------------------------------------------------
    elif op == 0xE0:  # JMP @A
        PM(44, 126, 234, 249); s.cycles = 3; s.put(pc=r["a"])
    elif op in (0xE1, 0xE2, 0xE3):  # MOVW SP/IX/EP,A
        PM({0xE1: 166, 0xE2: 158, 0xE3: 154}[op], 229, 249); HM(622); s.cycles = 1
        s.put(**{("", "sp", "ix", "ep")[lo]: r["a"]})
    elif op in (0xE5, 0xE6, 0xE7):  # MOVW SP/IX/EP,#d16
        PM({0xE5: 164, 0xE6: 160, 0xE7: 156}[op], 230 if op == 0xE5 else 229, 254)
        HM(622); s.cycles = 3
        s.put(**{{0xE5: "sp", 0xE6: "ix", 0xE7: "ep"}[op]: b1 << 8 | b2})
    elif hi == 0xE:  # CALLV #k: vector first, then the return address is saved
        PM(15, 47, 83, 234, 255); HM(619, 620); s.cycles = 7
        dest = s.rd16(0xFFC0 + 2 * (op & 7))
        push(s, nxt); s.put(pc=dest)
    elif op == 0xF0:  # MOVW A,PC: address of the next instruction
        PM(44, 148, 230, 249); HM(617); s.cycles = 2; s.put(a=nxt)
    elif op in (0xF1, 0xF2, 0xF3):  # MOVW A,SP/IX/EP: T stays, no flags
        PM({0xF1: 150, 0xF2: 144, 0xF3: 142}[op], 229, 249); HM(622); s.cycles = 1
        s.put(a=r[("", "sp", "ix", "ep")[lo]])
    elif op == 0xF4:  # XCHW A,PC
        PM(45, 210, 235, 250); HM(618); s.cycles = 3
        s.put(pc=r["a"]); s.put(a=nxt)
    elif op in (0xF5, 0xF6, 0xF7):  # XCHW A,SP/IX/EP
        PM({0xF5: 212, 0xF6: 208, 0xF7: 206}[op], 230, 249); HM(622); s.cycles = 1
        k = {0xF5: "sp", 0xF6: "ix", 0xF7: "ep"}[op]
        x = r["a"]; s.put(a=r[k]); s.put(**{k: x})
        if op == 0xF5:  # printed as 2 on PM 212, as 1 elsewhere
            s.cycles = None; s.leave_open("cycles", P_XCHW_SP_CYCLES, [1, 2])
    elif hi == 0xF:  # conditional branches
        page, cond = {
            0xF8: (75, r["c"] == 0), 0xF9: (65, r["c"] == 1),
            0xFA: (77, r["n"] == 0), 0xFB: (71, r["n"] == 1),
            0xFC: (73, r["z"] == 0), 0xFD: (79, r["z"] == 1),
            0xFE: (67, r["v"] ^ r["n"] == 0), 0xFF: (69, r["v"] ^ r["n"] == 1)}[op]
        PM(page, 234, 256); HM(624)
        s.cycles = 4 if cond else 2
        if cond:
            s.put(pc=nxt + s8(b1))
    else:
        raise AssertionError(f"no rule for {op:02x}")
    assert 0 <= s.r["pc"] <= 0xFFFF


def push(s, w):     # SP - 2; lower byte is written first: PM 13, PM 255-257
    sp = s.r["sp"]
    s.wr(sp - 1, w & 0xFF)
    s.wr(sp - 2, w >> 8)
    s.put(sp=sp - 2)


def daa(s):         # the adjustment table of PM 100, stated as a rule
    x, c, h = s.al, s.r["c"], s.r["h"]
    low, high = x & 15, x >> 4
    s.leave_open("h", P_H_NOT_ARITH)
    # Two valid decimal digits and a carry can't add up to more than 9 + 9 + 1. So what a carry
    # leaves behind in a digit is small, and the table stops there.
    listed = not (h and low > 3) and not (c and high > (3 if h else 2))
    if not listed:
        for k in "anzvc":                # result not given
            s.leave_open(k, P_DAA_ROWS)
        return
    fix_low = h or low > 9
    fix_high = c or x > 0x99             # the upper digit is too large, or becomes so from the lower
    res, _ = add(s, x, (6 if fix_low else 0) + (0x60 if fix_high else 0), 0, 8)
    s.put_al(res); s.put(c=int(fix_high))


def interrupt(s, number, level):
    """Entry: PM 259 (rows), PM 33 and HM 76 (steps), DS 56 (vector addresses), HM 78 (9)."""
    s.src += [("PM", 33), ("PM", 259), ("HM", 76), ("HM", 79), ("DS", 56)]
    dest = s.rd16(0xFFFA - 2 * number)
    sp, pc, ps = s.r["sp"], s.r["pc"], s.ps()
    s.wr(sp - 1, pc & 0xFF); s.wr(sp - 2, pc >> 8)
    s.wr(sp - 3, ps & 0xFF); s.wr(sp - 4, ps >> 8)
    s.put(sp=sp - 4, pc=dest, il=level)
    s.cycles = 9


def choose(regs, requests, levels):
    """Which request is taken now, or None. Level 3 never: HM 74, HM 77. Lower level number
    first, then lower request number: HM 72, HM 76, DS 56. Then level < IL and I = 1:
    PM 27, PM 33-34, HM 10, HM 76."""
    best = min(requests, key=lambda q: (levels[q], q))
    if levels[best] < 3 and levels[best] < regs["il"] and regs["i"] == 1:
        return best
    return None


def reset(s):       # PM 38 (registers), PM 258 (rows, 7), HM 2 (mode data), HM 4
    s.src += [("PM", 38), ("PM", 258), ("HM", 2), ("HM", 4), ("HM", 9)]
    s.rd(0xFFFD)
    dest = s.rd16(0xFFFE)
    s.put(a=0, t=0, ix=0, ep=0, sp=0, rp=0, dp=0, h=0, i=0, il=3, n=0, z=0, v=0, c=0, pc=dest)
    s.cycles = 7
