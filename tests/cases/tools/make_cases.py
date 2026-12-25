#!/usr/bin/env python3
"""Writes the case files and open-points.json.

    python3 tests/cases/tools/make_cases.py [folder]

Without a folder it writes to tests/cases. The same script always gives the same bytes.

The starting values are chosen here; the expected values come from rules.py, where each
instruction's rule stands beside the pages it was read from.
"""
import json
import random
import sys
from pathlib import Path

import points
import rules
from rules import Step, SMALL, WORD, execute

HOME = Path(__file__).resolve().parent.parent
FLAGS = ("h", "i", "n", "z", "v", "c")
CASES = {}            # file stem -> list of cases
SERIAL = {}


def rng_for(op, k):
    return random.Random(f"{op:02x}/{k}")


def distinct_bytes(rng, n, avoid):
    out = []
    while len(out) < n:
        b = rng.randrange(1, 255)
        if b not in avoid and b not in out:
            out.append(b)
    return out


def base_regs(op, k):
    """A start state in which no two registers can be mistaken for each other. Cases 0 and 1,
    2 and 3, ... of an opcode have opposite flags, and IL and its complement."""
    rng = rng_for(op, k // 2)
    f = {x: rng.randrange(2) for x in FLAGS}
    il = rng.randrange(4)
    if k % 2:
        f = {x: 1 - v for x, v in f.items()}
        il = 3 - il
    rng = rng_for(op, k + 1000)
    ah, al, th, tl = distinct_bytes(rng, 4, ())
    r = {"a": ah << 8 | al, "t": th << 8 | tl,
         "ix": rng.randrange(0x0600, 0x0A00), "ep": rng.randrange(0x0A80, 0x0E00),
         "sp": rng.randrange(0x0502, 0x05F0), "pc": rng.randrange(0x8100, 0xF000),
         "rp": rng.randrange(1, 31), "dp": rng.randrange(1, 8), "il": il}
    r.update(f)
    return r


def with_al(r, al, rng, tl=None):
    """AL (and TL) fixed; the upper halves differ from them and from each other."""
    keep = {al, r["t"] & 0xFF if tl is None else tl}
    if tl is None and al == r["t"] & 0xFF:
        tl = distinct_bytes(rng, 1, {al})[0]
        keep = {al, tl}
    ah, th = distinct_bytes(rng, 2, keep)
    r["a"] = ah << 8 | al
    r["t"] = th << 8 | (r["t"] & 0xFF if tl is None else tl)


def hx(v, digits): return f"{v:0{digits}x}"


def regs_json(r):
    return {k: hx(r[k], 4) if k in WORD else r[k] for k in WORD + SMALL}


def mem_runs(mem):
    runs = {}
    for a in sorted(mem):
        for start in runs:
            if start + len(runs[start]) == a:
                runs[start].append(mem[a])
                break
        else:
            runs[a] = [mem[a]]
    return {hx(a, 4): " ".join(hx(b, 2) for b in v) for a, v in runs.items()}


def finish(s, start, kind, title, ident, stem, do="step", request=None, irq=None):
    exp = {}
    for k in WORD + SMALL:
        if k in s.opened:
            continue
        if k in s.touched or k == "pc":
            exp[k] = hx(s.r[k], 4) if k in WORD else s.r[k]
    expect = {"kind": kind}
    if request is not None:
        expect["request"] = request
    expect["regs"] = exp
    expect["bus"] = [[k, hx(a, 4), hx(v, 2), m] for k, a, v, m in s.bus]
    expect["cycles"] = None if "cycles" in s.opened else s.cycles
    opened = []
    for item, (point, choices) in s.opened.items():
        e = {"item": item, "point": point}
        if choices:
            e["choices"] = choices
        opened.append(e)
    seen, src = set(), []
    for d, p in s.src:
        if (d, p) not in seen:
            seen.add((d, p))
            src.append({"doc": d, "page": p})
    assert len(title) < 110, title
    case = {"id": ident, "do": do, "title": title, "src": src, "start": start,
            "expect": expect, "open": opened}
    CASES.setdefault(stem, []).append(case)
    return case


def ins(code, title, r, mem=None):
    """One instruction case."""
    code = bytes(code)
    mem = dict(mem or {})
    op = code[0]
    SERIAL[op] = SERIAL.get(op, 0) + 1
    s = Step(r, {**mem, **{r["pc"] + i: b for i, b in enumerate(code)}}, code)
    execute(s)
    start = {"regs": regs_json(r), "code": code.hex(" "), "mem": mem_runs(mem)}
    return finish(s, start, "instruction", title, f"op-{op:02x}-{SERIAL[op]:03d}", f"op-{op >> 4:x}")


def nextk(op): return SERIAL.get(op, 0)


STARTS = {}


def oppose(r, code, mem, flags):
    """Two cases of three start the given result flags opposite to where they end, so that a flag
    that isn't written shows; the third starts them where they end. Flags that are inputs must not be in `flags`."""
    op = code[0]
    same = roll(("oppose", op >> 4, min(op & 15, 8)), (0, 0, 1))
    s = Step(r, {**mem, **{r["pc"] + i: b for i, b in enumerate(code)}}, bytes(code))
    execute(s)
    for f in flags:
        if f in s.touched and f not in s.opened:
            r[f] = s.r[f] if same else 1 - s.r[f]
            seen = STARTS.setdefault((op >> 4, min(op & 15, 8), f), [])
            if len(seen) >= 2 and set(seen) == {r[f]}:       # both starting values, whatever the ends are
                r[f] = 1 - r[f]
            seen.append(r[f])


def spread(op, rows, n, turn, build):
    """n of the value rows, starting at a different one for each form and preferring rows that
    bring a flag result (0 or 1) that the earlier ones don't have."""
    rows = rows[turn * 3 % len(rows):] + rows[:turn * 3 % len(rows)]
    ends = []
    for row in rows:
        s = build(row)
        e = {(f, s.r[f]) for f in "hnzvc"}
        if row[2] is not None:           # does the carry in decide V?
            q = build((row[0], row[1], 1 - row[2]))
            if q.r["v"] != s.r["v"] and row[2]: e.add(("v by carry", s.r["v"]))
        ends.append(e)
    got, picked, left = set(), [], list(range(len(rows)))
    while len(picked) < n:
        i = max(left, key=lambda j: (len(ends[j] - got), -j))
        left.remove(i); picked.append(rows[i]); got |= ends[i]
        if not left: left = list(range(len(rows)))
    return picked


# ----------------------------------------------------------------- operands
# value rows (AL, other operand, carry in)
SUMS = [(0x7F, 0x01, 0), (0x80, 0x80, 0), (0xFF, 0x00, 1), (0x0F, 0x00, 1), (0x80, 0xFF, 1),
        (0x00, 0xFF, 0), (0x01, 0x7F, 1), (0x81, 0x0F, 0), (0x10, 0x90, 0), (0x00, 0x00, 0),
        (0x09, 0x01, 1), (0x99, 0x0A, 0), (0x9A, 0xA0, 1), (0x0A, 0x10, 0), (0xA0, 0x81, 0)]
# (minuend, subtrahend, borrow in)
DIFFS = [(0x80, 0x00, 1), (0x7F, 0xFF, 1), (0x80, 0x01, 0), (0x00, 0x01, 0), (0x00, 0x00, 1), (0x7F, 0xFF, 0), (0x10, 0x0F, 1),
         (0x81, 0x81, 0), (0x0F, 0x10, 0), (0x80, 0x7F, 1), (0xFF, 0x0F, 0), (0x00, 0xFF, 1),
         (0x01, 0x80, 1), (0x90, 0x09, 0), (0x9A, 0x99, 1), (0x0A, 0xA0, 0), (0x01, 0x00, 1)]
CMPS = [(0x80, 0x01, 0), (0x81, 0x81, 1), (0x10, 0x0F, 1), (0x00, 0x01, 0), (0x7F, 0xFF, 1),
        (0xFF, 0x7F, 0), (0x0F, 0x10, 1), (0x00, 0x00, 1), (0x01, 0x80, 0), (0xFF, 0xFF, 0),
        (0x80, 0x80, 1), (0x7F, 0x00, 1)]
BITS = [(0x81, 0x0F), (0xFF, 0x80), (0x0F, 0x10), (0x7F, 0x81), (0x00, 0xFF), (0xFF, 0xFF),
        (0x80, 0x7F), (0x10, 0x01), (0x01, 0x00), (0x5A, 0x3C), (0x00, 0x00), (0xC6, 0xC6)]
LOADS = [0x00, 0x80, 0x7F, 0x01, 0xFF, 0x0F, 0x81, 0x10]
ROWS = {0: [(None, m, None) for m in LOADS], 1: CMPS, 2: SUMS, 3: DIFFS,
        5: [(x, y, None) for x, y in BITS], 6: [(x, y, None) for x, y in BITS], 7: [(x, y, None) for x, y in BITS]}

# (operand, DP): low operands with any DP, high ones so that every DP occurs
DIRS = [(0x00, 5), (0x7F, 3), (0x80, 1), (0xFF, 7), (0x90, 0), (0xC5, 2), (0x3A, 0), (0xA6, 4),
        (0x80, 6), (0xE1, 3), (0xFF, 0), (0xB4, 5), (0x7F, 7), (0x00, 2)]
OFFS = [0x00, 0x7F, 0x80, 0x2B, 0xE6, 0x01, 0xFF]
RPS = [0, 31, 5, 18, 10, 21, 12, 27]
ROLL = {}


def roll(key, seq):
    ROLL[key] = ROLL.get(key, -1) + 1
    return seq[ROLL[key] % len(seq)]


def place(form, r, op, d8=()):
    """Operand bytes and address for one memory form; may set DP or RP in r."""
    if form == "dir":
        d, dp = roll("dir", DIRS)
        r["dp"] = dp
        return [d], rules.ea_dir(Step(r, {}, b""), d), f"dir {d:02x}, DP {dp}"
    if form == "ix":
        off = roll("ix", OFFS)
        return [off], r["ix"] + rules.s8(off), f"IX offset {off:02x}"
    if form == "ep":
        return [], r["ep"], "through EP"
    turn = roll(("rp", op >> 4), range(1000))
    r["rp"] = RPS[(turn + turn // 8 * 3 + (op >> 4)) % 8]      # a register meets a new bank each turn
    return [], 0x100 + 8 * r["rp"] + (op & 7), f"R{op & 7} in bank {r['rp']}"


def al_family(hi, name):
    rows = ROWS[hi]
    word = {0: "load", 1: "against", 2: "plus", 3: "minus", 5: "xor", 6: "and", 7: "or"}[hi]

    def one(op, form, row):
        k = nextk(op)
        al, m, c = row
        r = base_regs(op, k)
        rng = rng_for(op, k + 5000)
        if al is None:
            al = r["a"] & 0xFF
            if al == m:
                al ^= 0x55
        with_al(r, al, rng)
        if c is not None:
            r["c"] = c
        if hi == 0:
            r["z"], r["n"] = int(m != 0), 1 - (m >> 7)       # so that both flags have to move
            text = f"{m:02x} replaces AL, old AL goes to TL"
        else:
            text = f"{al:02x} {word} {m:02x}" + (f", C {c}" if hi in (2, 3) else "")
        flags = {0: "", 1: "nzvc", 2: "hnzv", 3: "hnzv"}.get(hi, "nzv")
        if form == "imm":
            oppose(r, [op, m], {}, flags)
            ins([op, m], f"{name} A,#d8: {text}", r)
            return
        extra, ea, where = place(form, r, op)
        oppose(r, [op] + extra, {ea: m}, flags)
        ins([op] + extra, f"{name} A, {where}: {text}", r, {ea: m})

    def build(row):                      # flag results of a row, through the immediate form
        r = base_regs(hi << 4 | 4, 0)
        r["a"], r["c"] = row[0] or 0, row[2] or 0
        s = Step(r, {}, bytes([hi << 4 | 4, row[1]])); execute(s)
        return s

    for turn, (lo, form, n) in enumerate(((4, "imm", 8), (5, "dir", 5), (6, "ix", 5), (7, "ep", 4), (8, "ri", 16))):
        for j, row in enumerate(spread(hi << 4 | lo, rows, n, turn, build)):
            one(hi << 4 | lo | (j % 8 if form == "ri" else 0), form, row)


def set_words(r, a=None, t=None, c=None):
    if a is not None: r["a"] = a
    if t is not None: r["t"] = t
    if c is not None: r["c"] = c


def with_t_forms():
    """Operations between A and T, bytes then words."""
    for op, rows, name in ((0x22, SUMS, "ADDC A"), (0x12, CMPS, "CMP A"), (0x32, DIFFS, "SUBC A"),
                           (0x52, BITS, "XOR A"), (0x62, BITS, "AND A"), (0x72, BITS, "OR A")):
        for row in rows[:14 if op == 0x32 else 12]:
            k = nextk(op); r = base_regs(op, k); rng = rng_for(op, k + 5000)
            x, y = row[0], row[1]
            c = row[2] if len(row) > 2 and op != 0x12 else None      # CMP has no carry in
            tl, al = (x, y) if op in (0x12, 0x32) else (y, x)     # TL is the minuend
            with_al(r, al, rng, tl)
            if c is not None: r["c"] = c
            oppose(r, [op], {}, "nzvc" if op == 0x12 else "nzvh")
            ins([op], f"{name}: TL {tl:02x}, AL {al:02x}" + (f", C {c}" if c is not None else ""), r)

    wsum = [(0x7FFF, 0x0001, 0), (0x8000, 0x8000, 0), (0xFFFF, 0x0000, 1), (0x00FF, 0x0000, 1),
            (0x0001, 0x7FFF, 1), (0x8001, 0xFFFF, 0), (0x0100, 0x00FF, 0), (0x0000, 0x0000, 0),
            (0x3C5A, 0x2B71, 1), (0x0FF8, 0xF007, 0), (0x7FFF, 0x0000, 1), (0x8000, 0xFFFF, 1)]
    wdiff = [(0x8000, 0x0001, 0), (0x0000, 0x0001, 0), (0x0000, 0x0000, 1), (0x7FFF, 0xFFFF, 0),
             (0x0100, 0x00FF, 1), (0x8001, 0x8001, 0), (0x0001, 0x0100, 0), (0xFFFF, 0x7FFF, 0),
             (0xB36C, 0x47E9, 1), (0x0100, 0x0001, 0), (0x8000, 0x0000, 1), (0x7FFF, 0xFFFF, 1)]
    wcmp = [(0x8000, 0x0001, 1), (0x8001, 0x8001, 1), (0x0100, 0x00FF, 1), (0x0000, 0x0001, 0),
            (0x7FFF, 0xFFFF, 0), (0x00FF, 0x0100, 0), (0xFFFF, 0x7FFF, 1), (0xB36C, 0xB36D, 1),
            (0x01FF, 0x0100, 0), (0x0000, 0x0000, 0)]
    for op, rows, name in ((0x23, wsum, "ADDCW A"), (0x33, wdiff, "SUBCW A"), (0x13, wcmp, "CMPW A")):
        for x, y, c in rows:
            r = base_regs(op, nextk(op))
            t, a = (x, y) if op != 0x23 else (y, x)
            set_words(r, a, t, c)
            oppose(r, [op], {}, "nzv")
            ins([op], f"{name}: T {t:04x}, A {a:04x}, C {c}", r)
    wbits = [(0x8001, 0x7FFF), (0xFFFF, 0x8000), (0x00FF, 0x0100), (0x0000, 0x0000), (0x8001, 0x8001),
             (0x5AC3, 0x3C96), (0x0001, 0xFFFF), (0x7FFF, 0x0080)]
    for op, name in ((0x53, "XORW A"), (0x63, "ANDW A"), (0x73, "ORW A")):
        for a, t in wbits:
            r = base_regs(op, nextk(op)); set_words(r, a, t); oppose(r, [op], {}, "nzv")
            ins([op], f"{name}: A {a:04x}, T {t:04x}", r)


def plain(op, title, n=2, tweak=None, tail=None, mem=None):
    for j in range(n):
        r = base_regs(op, nextk(op))
        if tweak: tweak(r, j)
        ins([op] + (tail(r, j) if tail else []), title if isinstance(title, str) else title(r, j), r,
            mem(r, j) if mem else None)


def single_byte_things():
    plain(0x00, "NOP: only PC moves")
    pairs = [(0xFF, 0xFE), (0x80, 0x81), (0x00, 0xFF), (0x7F, 0x90), (0x01, 0x0F), (0x10, 0x80)]
    def mul(r, j): with_al(r, pairs[j][0], rng_for(1, j), pairs[j][1])
    plain(0x01, lambda r, j: "MULU: AL {:02x} times TL {:02x}, flags stay".format(*pairs[j]), 6, mul)
    rot = [(0x80, 0), (0x7F, 1), (0x00, 1), (0x81, 0), (0xFF, 1), (0x01, 0), (0x00, 0), (0x10, 1)]
    for op, name in ((0x02, "ROLC"), (0x03, "RORC")):
        def tw(r, j): with_al(r, rot[j][0], rng_for(op, j)); r["c"] = rot[j][1]
        plain(op, lambda r, j: f"{name}: AL {rot[j][0]:02x} with C {rot[j][1]}", 8, tw)
    plain(0x10, "SWAP: halves of A change places, T and flags stay", 3,
          lambda r, j: j == 2 and set_words(r, 0x00FF))
    div = [(0xFFFF, 0x0001), (0x8000, 0x7FFF), (0x00FF, 0x0100), (0xFFFF, 0xFFFF), (0x0000, 0x8001),
           (0xB3C5, 0x0137), (0x8001, 0x0002), (0x0100, 0x00FF)]
    def dv(r, j): set_words(r, div[j][1], div[j][0]); r["z"] = 1 - j % 2 if j < 4 else 1
    plain(0x11, lambda r, j: "DIVU: T {:04x} by A {:04x}".format(*div[j]), 8, dv)
    def dz(r, j): set_words(r, 0, (0x5B1D, 0x0000)[j]); r["z"] = 0
    plain(0x11, lambda r, j: f"DIVU with zero divisor, T {r['t']:04x}: only Z is promised", 2, dz)
    plain(0x42, "XCH A,T: lower halves only")
    plain(0x43, "XCHW A,T: whole words")
    for op, name in ((0x80, "CLRI"), (0x90, "SETI"), (0x81, "CLRC"), (0x91, "SETC")):
        flag = "i" if op in (0x80, 0x90) else "c"
        def tw(r, j): r[flag] = (j + (op >> 4 & 1)) % 2 ^ 1
        plain(op, lambda r, j: f"{name}: {flag.upper()} was {r[flag]}, other flags stay, H is open", 2, tw)
    # PS to and from A
    pss = [(0, 0, 0, 0, 0, 0, 0, 0, 0), (31, 7, 1, 1, 3, 1, 1, 1, 1), (22, 5, 0, 1, 2, 0, 1, 0, 1), (9, 2, 1, 0, 1, 1, 0, 1, 0)]
    plain(0x70, lambda r, j: f"MOVW A,PS: PS is {Step(r, {}, b'').ps():04x}, T stays", 4,
          lambda r, j: r.update(zip(SMALL, pss[j])))
    vals = [0x0000, 0xFFFF, 0xA9A6, 0x5659, 0x8001, 0x7FFE]
    def ps(r, j): set_words(r, vals[j]); w = vals[j] ^ 0xFFFF; q = Step(r, {}, b""); q.put_ps(w); r.update({k: q.r[k] for k in SMALL})
    plain(0x71, lambda r, j: f"MOVW PS,A: every field turns over, A {vals[j]:04x}", 6, ps)
    # words up and down
    ups = [0xFFFF, 0x7FFF, 0x00FF, 0x0000, 0x8000, 0xFFFE]
    downs = [0x0000, 0x8000, 0x0100, 0x0001, 0x8001, 0xFFFF]
    for op, vs, name in ((0xC0, ups, "INCW A"), (0xD0, downs, "DECW A")):
        def tw(r, j):
            set_words(r, vs[j])
            res = vs[j] + (1 if op == 0xC0 else -1) & 0xFFFF
            r["z"], r["n"] = int(res != 0), 1 - (res >> 15)
        plain(op, lambda r, j: f"{name}: from {vs[j]:04x}", 6, tw)
    for lo, k in ((1, "sp"), (2, "ix"), (3, "ep")):
        us = [0x00FF, 0x7FFF, 0x0000] + ([0xFFFF] if k != "sp" else [])
        dsn = [0x0100, 0x8000, 0x0001] + ([0x0000] if k != "sp" else [])
        for op, vs, name in ((0xC0 | lo, us, "INCW"), (0xD0 | lo, dsn, "DECW")):
            plain(op, lambda r, j: f"{name} {k.upper()}: from {vs[j]:04x}, N, Z, V and C stay", len(vs),
                  lambda r, j: r.update({k: vs[j], "z": j % 2, "n": 1 - j % 2}))
    # register moves; the loaded value would set or clear Z and N if they were touched
    word = [0x0000, 0x8001, 0x7FFF]
    for op, k in ((0xE1, "sp"), (0xE2, "ix"), (0xE3, "ep")):
        plain(op, lambda r, j: f"MOVW {k.upper()},A: {word[j]:04x}, no flag moves", 3,
              lambda r, j: r.update(a=word[j], z=0 if j == 0 else 1, n=0 if j == 1 else 1))
    for op, k in ((0xF1, "sp"), (0xF2, "ix"), (0xF3, "ep")):
        plain(op, lambda r, j: f"MOVW A,{k.upper()}: {word[j]:04x}, T and flags stay", 3,
              lambda r, j: r.update({k: word[j], "z": 0 if j == 0 else 1, "n": 0 if j == 1 else 1}))
    for op, k in ((0xF5, "sp"), (0xF6, "ix"), (0xF7, "ep")):
        plain(op, lambda r, j: f"XCHW A,{k.upper()}: both words move, T stays", 3,
              lambda r, j: j == 2 and r.update({k: 0x0000, "z": 0}))
    for op, k in ((0xE5, "sp"), (0xE6, "ix"), (0xE7, "ep")):
        imm = [0x0100, 0xFF7E, 0x80C3]
        plain(op, lambda r, j: f"MOVW {k.upper()},#d16: upper byte comes first, {imm[j]:04x}", 3, None,
              lambda r, j: [imm[j] >> 8, imm[j] & 255])
    plain(0xF0, lambda r, j: "MOVW A,PC: address behind this opcode" + (", carrying into the upper byte" if j == 2 else ""), 3,
          lambda r, j: j == 2 and r.update(pc=0x9CFF))
    plain(0xF4, lambda r, j: "XCHW A,PC: jump to A, A gets the following address" + (", with a carry" if j == 2 else ""), 3,
          lambda r, j: r.update(a=(0xD31E, 0x8A47, 0x91C0)[j], pc=(r["pc"], r["pc"], 0xB6FF)[j]))
    plain(0xE0, "JMP @A: PC becomes A, A stays", 2, lambda r, j: r.update(a=(0xC2B7, 0x1E94)[j]))


def decimal():
    daa = [(0, 0, 0x99), (0, 0, 0x0A), (0, 0, 0x7A), (0, 0, 0x8F), (0, 0, 0xA0), (0, 0, 0xF9), (0, 0, 0x9B),
           (0, 0, 0xFF), (0, 0, 0x00), (0, 1, 0x10), (0, 1, 0x93), (0, 1, 0x72), (0, 1, 0xA3), (0, 1, 0xF0),
           (1, 0, 0x00), (1, 0, 0x29), (1, 0, 0x2F), (1, 0, 0x0A), (1, 1, 0x33), (1, 1, 0x00), (1, 1, 0x12), (0, 0, 0x09), (0, 0, 0x90)]
    das = [(0, 0, 0x90), (0, 0, 0x00), (0, 1, 0x0F), (0, 1, 0x80), (0, 1, 0x09), (0, 1, 0x9A), (1, 0, 0xA0),
           (1, 0, 0xE0), (1, 0, 0x99), (1, 1, 0xFF), (1, 1, 0x9A), (1, 1, 0x66), (0, 0, 0x7F), (0, 1, 0x06), (0, 1, 0x0A)]
    for op, rows, name in ((0x84, daa, "DAA"), (0x94, das, "DAS")):
        for c, h, al in rows:
            k = nextk(op); r = base_regs(op, k); with_al(r, al, rng_for(op, k + 5000)); r["c"], r["h"] = c, h
            oppose(r, [op], {}, "nzv")
            ins([op], f"{name}: AL {al:02x}, C {c}, H {h}", r)
    for c, h, al in ((0, 1, 0x4A), (1, 0, 0x80), (1, 0, 0x9A)):
        k = nextk(0x84); r = base_regs(0x84, k); with_al(r, al, rng_for(0x84, k + 5000)); r["c"], r["h"] = c, h
        ins([0x84], f"DAA: AL {al:02x}, C {c}, H {h}, a state without a table row", r)


def stores():
    vals = [0x00, 0xFF, 0x80, 0x7F, 0x01, 0x81, 0x10, 0x0F]
    # the stored value would move Z and N if stores touched flags
    def adverse(r, v): r["z"], r["n"] = int(v != 0), 1 - (v >> 7)
    for lo, form, n in ((5, "dir", 6), (6, "ix", 5), (7, "ep", 2)) + tuple((8 | i, "ri", 2) for i in range(8)):
        for j in range(n):
            op = 0x40 | lo; k = nextk(op); r = base_regs(op, k); v = 0 if form != "ri" and j == 1 else roll("st", vals)
            with_al(r, v, rng_for(op, k + 5000)); adverse(r, v)
            extra, ea, where = place(form, r, op)
            ins([op] + extra, f"MOV to memory, {where}: AL {v:02x}, flags stay", r)
        for j in range(n):
            op = 0x80 | lo; k = nextk(op); r = base_regs(op, k); v = 0 if form != "ri" and j == 1 else roll("si", vals); adverse(r, v)
            extra, ea, where = place(form, r, op)
            ins([op] + extra + [v], f"MOV #d8 to memory, {where}: {v:02x}, flags stay", r)
    cmps = [(0x80, 0x01), (0x81, 0x81), (0x00, 0x01), (0x7F, 0xFF), (0x10, 0x0F), (0x01, 0x80), (0xFF, 0x7F),
            (0x00, 0x00), (0x0F, 0x10)]
    for lo, form, n in ((5, "dir", 6), (6, "ix", 6), (7, "ep", 4)) + tuple((8 | i, "ri", 2) for i in range(8)):
        for _ in range(n):
            op = 0x90 | lo; k = nextk(op); r = base_regs(op, k); m, d = roll(("ci", form), cmps)
            extra, ea, where = place(form, r, op)
            oppose(r, [op] + extra + [d], {ea: m}, "nzvc")
            ins([op] + extra + [d], f"CMP memory with #d8, {where}: {m:02x} against {d:02x}", r, {ea: m})
    # extended and @A
    exts = [0x0234, 0x1080, 0x00F1, 0x7FFE]
    for j, e in enumerate(exts):
        v = (0x00, 0x80, 0x7F, 0xFF)[j]
        r = base_regs(0x60, j); adverse(r, v); ins([0x60, e >> 8, e & 255], f"MOV A,ext at {e:04x}: {v:02x}", r, {e: v})
        r = base_regs(0x61, j); with_al(r, v, rng_for(0x61, j)); adverse(r, v)
        ins([0x61, e >> 8, e & 255], f"MOV ext,A at {e:04x}: AL {v:02x}", r)
        r = base_regs(0x92, j); r["a"] = e; adverse(r, v)
        ins([0x92], f"MOV A,@A at {e:04x}: {v:02x}, low half of the address goes to TL", r, {e: v})
        if j < 3:
            r = base_regs(0x82, j); r["a"] = e; ins([0x82], f"MOV @A,T at {e:04x}: only TL is stored", r)
    words = [0x0000, 0x8001, 0x7FFF, 0x00FF, 0x0100, 0xFF80]
    def ew(r, w): r["z"], r["n"] = int(w != 0), 1 - (w >> 15)
    both = lambda ea, w: {ea: w >> 8, ea + 1: w & 255}
    for j, w in enumerate(words):
        r = base_regs(0xE4, j); ew(r, w); ins([0xE4, w >> 8, w & 255], f"MOVW A,#d16: {w:04x}, old A to T", r)
    for j, w in enumerate(words[:4]):
        e = (0x02FF, 0x1A3C, 0x0F10, 0x4321)[j]
        r = base_regs(0xC4, j); ew(r, w); ins([0xC4, e >> 8, e & 255], f"MOVW A,ext at {e:04x}: {w:04x}", r, both(e, w))
        r = base_regs(0xD4, j); r["a"] = w; ew(r, w); ins([0xD4, e >> 8, e & 255], f"MOVW ext,A at {e:04x}: {w:04x}", r)
        r = base_regs(0x93, j); r["a"] = e; ew(r, w); ins([0x93], f"MOVW A,@A at {e:04x}: {w:04x}, pointer goes to T", r, both(e, w))
        r = base_regs(0x83, j); r["a"] = e; r["t"] = w ^ 0x1200; ins([0x83], f"MOVW @A,T at {e:04x}: TH first", r)
        r = base_regs(0xC7, j); ew(r, w); ins([0xC7], f"MOVW A,@EP: {w:04x}", r, both(r["ep"], w))
        r = base_regs(0xD7, j); r["a"] = w; ew(r, w); ins([0xD7], f"MOVW @EP,A: {w:04x}", r)
    for j, (d, dp) in enumerate([(0x00, 4), (0x7E, 6), (0x80, 1), (0xFE, 7), (0x90, 0), (0xCF, 2), (0xB7, 3), (0xFE, 5)]):
        w = words[j % 6]
        for op in (0xC5, 0xD5):
            r = base_regs(op, j); r["dp"] = dp; ew(r, w); ea = rules.ea_dir(Step(r, {}, b""), d)
            if op == 0xC5: ins([op, d], f"MOVW A,dir {d:02x}, DP {dp}: {w:04x}", r, both(ea, w))
            else: r["a"] = w; ins([op, d], f"MOVW dir {d:02x},A, DP {dp}: {w:04x}", r)
    for j, off in enumerate([0x00, 0x7F, 0x80, 0x34, 0xFF]):
        w = words[j]
        for op in (0xC6, 0xD6):
            r = base_regs(op, j); ew(r, w); ea = r["ix"] + rules.s8(off)
            if op == 0xC6: ins([op, off], f"MOVW A,@IX offset {off:02x}: {w:04x}", r, both(ea, w))
            else: r["a"] = w; ins([op, off], f"MOVW @IX offset {off:02x},A: {w:04x}", r)


def counts_in_registers():
    up = [0x7F, 0xFF, 0x0F, 0x80, 0x00, 0xFE, 0x10, 0x81]
    down = [0x80, 0x01, 0x10, 0x00, 0x81, 0xFF, 0x7F, 0x0F]
    for op0, vs, name in ((0xC8, up, "INC"), (0xD8, down, "DEC")):
        for turn in range(2):
            for i in range(8):
                op = op0 | i; r = base_regs(op, nextk(op)); v = vs[(i + 3 * turn) % 8]
                _, ea, where = place("ri", r, op)
                oppose(r, [op], {ea: v}, "nzv")
                ins([op], f"{name} {where}: from {v:02x}, C stays", r, {ea: v})


def bits():
    mixes = [0xA5, 0x5A, 0x96, 0x69, 0xC3, 0x3C, 0x2D, 0xD2]
    for turn in range(2):
        for op in range(0xA0, 0xB0):
            b = op & 7; r = base_regs(op, nextk(op)); d, dp = roll("bitdir", DIRS); r["dp"] = dp
            m = mixes[b] if (mixes[b] >> b & 1) == turn else mixes[b] ^ 0xFF
            ea = rules.ea_dir(Step(r, {}, b""), d)
            name = "CLRB" if op < 0xA8 else "SETB"
            ins([op, d], f"{name} bit {b}, dir {d:02x}, DP {dp}: bit was {turn}", r, {ea: m})
    rels = [0x14, 0xE9, 0x7F, 0x80, 0x42, 0xFD, 0x35]
    for turn in range(2):
        for op in range(0xB0, 0xC0):
            b = op & 7; r = base_regs(op, nextk(op)); d, dp = roll("brdir", DIRS); r["dp"] = dp
            m = mixes[b] if (mixes[b] >> b & 1) == turn else mixes[b] ^ 0xFF
            r["z"] = turn                                     # Z has to move
            ea = rules.ea_dir(Step(r, {}, b""), d)
            rel = roll(("rel", op >= 0xB8, turn), rels)
            name = "BBC" if op < 0xB8 else "BBS"
            ins([op, d, rel], f"{name} bit {b} = {turn}, dir {d:02x}, DP {dp}, displacement {rel:02x}", r, {ea: m})
    for op, name, bit in ((0xB4, "BBC", 0), (0xBC, "BBS", 1)):      # 00 once more, beside cases that show the branch
        r = base_regs(op, nextk(op)); d, dp = roll("brdir", DIRS); r["dp"] = dp; r["z"] = bit
        ins([op, d, 0x00], f"{name} bit 4 = {bit}, dir {d:02x}, DP {dp}, displacement 00", r,
            {rules.ea_dir(Step(r, {}, b""), d): 0xC9 if bit == 0 else 0x36})


def branches():
    rels = [0x26, 0xC9, 0x7F, 0x80, 0x00]
    one = {0xF8: ("BNC", "c", 0), 0xF9: ("BC", "c", 1), 0xFA: ("BP", "n", 0), 0xFB: ("BN", "n", 1),
           0xFC: ("BNZ", "z", 0), 0xFD: ("BZ", "z", 1)}
    for op, (name, flag, want) in one.items():
        for rel in rels:
            r = base_regs(op, nextk(op)); r[flag] = want
            ins([op, rel], f"{name} taken, displacement {rel:02x}", r)
        for rel in (0x26, 0xC9):
            r = base_regs(op, nextk(op))
            for k in "nzvc": r[k] = want                       # the other flags say "take it"
            r[flag] = 1 - want
            ins([op, rel], f"{name} not taken, displacement {rel:02x}", r)
        r = base_regs(op, nextk(op))
        for k in "nzvc": r[k] = 1 - want                       # the other flags say "don't"
        r[flag] = want; r["pc"] = 0xA2F5
        ins([op, 0x43], f"{name} taken over a page boundary, other flags opposite", r)
    for op, name in ((0xFE, "BGE"), (0xFF, "BLT")):
        for j, rel in enumerate(rels + [0x31, 0xB2, 0x5C]):
            v, n = (0, 0) if j % 4 == 0 else (1, 1) if j % 4 == 1 else (0, 1) if j % 4 == 2 else (1, 0)
            r = base_regs(op, nextk(op)); r["v"], r["n"] = v, n
            ins([op, rel], f"{name}: V {v}, N {n}, displacement {rel:02x}", r)
        for v, n, rel in ((0, 0, 0x7F), (0, 0, 0x80), (0, 1, 0xEE), (1, 0, 0x7F)) if op == 0xFE else \
                         ((0, 1, 0x00), (1, 0, 0x24), (1, 0, 0xD7), (1, 1, 0x7F)):
            r = base_regs(op, nextk(op)); r["v"], r["n"] = v, n
            ins([op, rel], f"{name}: V {v}, N {n}, displacement {rel:02x}, again", r)


def calls_and_stack():
    for j, e in enumerate((0xE2B4, 0x9107)):
        r = base_regs(0x21, j); ins([0x21, e >> 8, e & 255], f"JMP ext to {e:04x}", r)
    for j, e in enumerate((0xD5A8, 0x83F0, 0xC01D)):
        r = base_regs(0x31, j); r["sp"] = (0x05E2, 0x0701, 0x0500)[j]
        if j == 2: r["pc"] = 0xAEFD
        ins([0x31, e >> 8, e & 255], f"CALL {e:04x}: return address {r['pc'] + 3:04x} saved, SP {r['sp']:04x}", r)
    for i in range(8):
        for j in range(2):
            op = 0xE8 | i; r = base_regs(op, nextk(op)); r["sp"] = (0x0580 + 2 * i, 0x0733 - i)[j]
            dest = 0x9A17 + 0x0B2D * i + 0x1165 * j
            va = 0xFFC0 + 2 * i
            ins([op], f"CALLV #{i} to {dest:04x}, SP {r['sp']:04x}", r, {va: dest >> 8, va + 1: dest & 255})
    for op, name in ((0x40, "A"), (0x41, "IX")):
        for sp in (0x05C8, 0x0713):
            r = base_regs(op, nextk(op)); r["sp"] = sp
            ins([op], f"PUSHW {name} with SP {sp:04x}", r)
    for op, name in ((0x50, "A"), (0x51, "IX")):
        for sp, w in ((0x05A4, 0x0000), (0x0729, 0x9E3B), (0x05FF, 0x41C6)):
            r = base_regs(op, nextk(op)); r["sp"] = sp; r["z"], r["n"] = int(w != 0), 1 - (w >> 15)
            ins([op], f"POPW {name} takes {w:04x}, SP {sp:04x}, no flag moves", r, {sp: w >> 8, sp + 1: w & 255})
    for sp, w in ((0x05B6, 0xC7A2), (0x070B, 0x865D)):
        r = base_regs(0x20, nextk(0x20)); r["sp"] = sp
        ins([0x20], f"RET to {w:04x}, SP {sp:04x}", r, {sp: w >> 8, sp + 1: w & 255})
    for sp, ps, w in ((0x05D0, 0x0000, 0xB4E9), (0x0717, 0xFFFF, 0x8C36), (0x0544, 0xA6D9, 0xD172), (0x0745, 0x5926, 0x94AF)):
        r = base_regs(0x30, nextk(0x30)); r["sp"] = sp
        q = Step(r, {}, b""); q.put_ps(ps ^ 0xFFFF); r.update({k: q.r[k] for k in SMALL})
        ins([0x30], f"RETI: saved PS {ps:04x}, every field turns over, back to {w:04x}", r,
            {sp: ps >> 8, sp + 1: ps & 255, sp + 2: w >> 8, sp + 3: w & 255})


def mirror():
    """Accesses to 0078, where RP and DP can be reached."""
    def r_for(op, rp, dp, **kw):
        r = base_regs(op, nextk(op)); r.update(rp=rp, dp=dp, **kw); return r
    ins([0x05, 0x78], "MOV A,dir at 0078 reads RP and DP", r_for(5, 19, 6, z=1, n=0))
    ins([0x07], "MOV A,@EP at 0078 reads RP and DP, both 0", r_for(7, 0, 0, ep=0x78, z=0, n=1))
    ins([0x25, 0x78], "ADDC A,dir at 0078: RP and DP are the operand", r_for(0x25, 6, 3, c=1))
    ins([0x45, 0x78], "MOV dir,A at 0078 sets RP and DP", r_for(0x45, 2, 5, a=0x3DE1))
    ins([0x47], "MOV @EP,A at 0078 sets RP and DP", r_for(0x47, 30, 1, ep=0x78, a=0xC41E))
    ins([0x46, 0xC0], "MOV @IX,A reaches 0078 with a negative offset", r_for(0x46, 13, 6, ix=0xB8, a=0x7692))
    ins([0x61, 0x00, 0x78], "MOV ext,A at 0078 sets RP and DP", r_for(0x61, 31, 7, a=0x2F00))
    ins([0x85, 0x78, 0xB5], "MOV dir,#d8 at 0078 sets RP and DP", r_for(0x85, 9, 2))
    ins([0x95, 0x78, 0x5C], "CMP dir,#d8 at 0078: RP and DP are compared", r_for(0x95, 11, 4, z=0))
    ins([0xA2, 0x78], "CLRB bit 2 at 0078 changes DP", r_for(0xA2, 21, 7))
    ins([0xAF, 0x78], "SETB bit 7 at 0078 changes RP", r_for(0xAF, 10, 3))
    ins([0xB3, 0x78, 0x1B], "BBC on the lowest bit of RP, which is 0", r_for(0xB3, 20, 7, z=0))
    ins([0xBB, 0x78, 0xD6], "BBS on the lowest bit of RP, which is 1", r_for(0xBB, 5, 2, z=1))
    ins([0xC5, 0x78], "MOVW A,dir: 0078 is the first byte", r_for(0xC5, 25, 2, z=1, n=0), {0x79: 0x4E})
    ins([0xC4, 0x00, 0x77], "MOVW A,ext: 0078 is the second byte", r_for(0xC4, 14, 5, z=1, n=1), {0x77: 0x36})
    ins([0xD5, 0x78], "MOVW dir,A: 0078 is the first byte", r_for(0xD5, 3, 1, a=0xE64B))
    ins([0xD7], "MOVW @EP,A: 0078 is the second byte", r_for(0xD7, 28, 6, ep=0x77, a=0x5A9B))
    ins([0x83], "MOVW @A,T: 0078 is the second byte", r_for(0x83, 17, 4, a=0x77, t=0x91CD))


def undefined():
    r = base_regs(0x44, 0)
    CASES["op-4"].append({"id": "op-44-001", "do": "step", "title": "a place both instruction maps leave empty",
                          "src": [{"doc": "PM", "page": 261}, {"doc": "HM", "page": 625}],
                          "start": {"regs": regs_json(r), "code": "44", "mem": {}},
                          "expect": {"kind": "undefined"}, "open": []})


# ---------------------------------------------------------------- interrupts
IRQ_N = [0]

def irq_case(title, r, requests, levels, code=(0xC2,), mem=None):
    IRQ_N[0] += 1
    mem = dict(mem or {})
    code = bytes(code)
    taken = rules.choose(r, requests, levels)
    ident = f"interrupt-{IRQ_N[0]:03d}"
    for q in requests if taken is not None else ():
        dest = 0x8000 + (0x1D3B * (q + 1) + 0x0107 * IRQ_N[0]) % 0x7000
        if q == taken:
            mem[0xFFFA - 2 * q] = dest >> 8
            mem[0xFFFB - 2 * q] = dest & 255
    start = {"regs": regs_json(r), "code": code.hex(" "), "mem": mem_runs(mem),
             "irq": {"requests": requests, "levels": {str(q): levels[q] for q in requests}}}
    s = Step(r, {**mem, **{r["pc"] + i: b for i, b in enumerate(code)}}, code)
    if taken is None:
        s.src += [("PM", 27), ("PM", 34), ("HM", 10), ("HM", 74), ("HM", 76)]
        execute(s)
        return finish(s, start, "instruction", title, ident, "interrupt", irq=True)
    if len(requests) > 1:
        s.src += [("HM", 72)]
    rules.interrupt(s, taken, levels[taken])
    return finish(s, start, "interrupt", title, ident, "interrupt", request=taken, irq=True)


def interrupts():
    def regs(**kw):
        r = base_regs(0x100, IRQ_N[0]); r["i"] = 1; r.update(kw)
        return r
    pairs = [(0, 3), (1, 2), (2, 3), (0, 1), (1, 3), (0, 2)]
    for q in range(24):
        lv, il = pairs[q % 6]
        irq_case(f"request {q} alone, level {lv} under IL {il}", regs(il=il), [q], {q: lv}, (0xE6, 0x5B, 0x07) if q % 2 else (0xC2,))
    order = [7, 16, 2, 21, 11, 4, 19, 9]
    n = 0
    for lv in range(4):
        for il in range(4):
            q = order[n % 8]; n += 1
            word = "taken" if lv < il else "waits"
            irq_case(f"level {lv} meets IL {il} with I at 1: {word}", regs(il=il), [q], {q: lv}, (0xC3,))
    for lv, il in ((0, 3), (0, 1), (2, 3), (3, 3)):
        irq_case(f"level {lv} meets IL {il} with I at 0: waits", regs(il=il, i=0), [5], {5: lv}, (0x91,))
    irq_case("I at 0 while SETI is next: only SETI runs in this step", regs(il=3, i=0), [8], {8: 1}, (0x90,))
    irq_case("I at 1 while CLRI is next: the request comes first", regs(il=3), [8], {8: 1}, (0x80,))
    irq_case("equal levels: the lower request number wins", regs(il=3), [3, 14, 20], {3: 2, 14: 2, 20: 2})
    irq_case("equal levels, neighbours at the end of the list", regs(il=2), [22, 23], {22: 1, 23: 1})
    irq_case("different levels: the smaller level beats the smaller number", regs(il=3), [0, 13], {0: 2, 13: 1})
    irq_case("level 0 last in the list still wins", regs(il=3), [1, 6, 12, 23], {1: 1, 6: 2, 12: 1, 23: 0})
    irq_case("three levels, two requests share the best one", regs(il=2), [4, 10, 17, 18], {4: 1, 10: 0, 17: 0, 18: 1})
    irq_case("request 0 has level 3 and never counts", regs(il=3), [0, 15], {0: 3, 15: 2})
    irq_case("one request equals IL, a later one is below it", regs(il=2), [2, 9], {2: 2, 9: 1})
    irq_case("two requests, neither below IL: the instruction runs", regs(il=1), [2, 9], {2: 1, 9: 2}, (0x04, 0x6E))
    irq_case("all requests at level 3: the instruction runs", regs(il=3), [0, 11, 23], {0: 3, 11: 3, 23: 3}, (0xD1,))
    irq_case("two requests with I at 0: the instruction runs", regs(il=3, i=0), [1, 7], {1: 0, 7: 1}, (0x43,))
    irq_case("every field of PS non-zero is saved, then only IL changes",
             regs(rp=29, dp=6, h=1, i=1, il=3, n=1, z=1, v=1, c=1), [12], {12: 1})
    irq_case("PS mostly zero, IL 1, saved before IL changes",
             regs(rp=0, dp=0, h=0, i=1, il=1, n=0, z=0, v=0, c=0), [6], {6: 0})
    irq_case("saved address with a round upper byte, odd SP", regs(il=3, pc=0xB900, sp=0x072D), [20], {20: 2})
    irq_case("a three-byte instruction waits, its own address is saved", regs(il=2, pc=0x84FE, sp=0x0590), [10], {10: 1}, (0x31, 0x9B, 0x20))


def resets():
    rows = [("every register and field away from its reset value", 0xC1E6, dict(rp=27, dp=5, h=1, i=1, il=0, n=1, z=1, v=1, c=1)),
            ("another destination, IL 2", 0x8F43, dict(rp=4, dp=2, h=1, i=1, il=2, n=1, z=1, v=1, c=1)),
            ("IL 1, a third destination", 0x9DB0, dict(rp=31, dp=7, h=1, i=1, il=1, n=1, z=1, v=1, c=1))]
    for j, (title, dest, kw) in enumerate(rows):
        r = base_regs(0x101, j); r.update(kw)
        mem = {0xFFFD: 0, 0xFFFE: dest >> 8, 0xFFFF: dest & 255}
        s = Step(r, mem, b""); rules.reset(s)
        finish(s, {"regs": regs_json(r), "mem": mem_runs(mem)}, "reset", "reset: " + title, f"reset-{j + 1:03d}", "reset", do="reset")


def main(out):
    for hi in (0, 1, 2, 3, 5, 6, 7):
        al_family(hi, rules.FAMILY[hi][1])
    with_t_forms(); single_byte_things(); decimal(); stores(); counts_in_registers()
    bits(); branches(); calls_and_stack(); mirror(); undefined(); interrupts(); resets()
    for stem, cases in CASES.items():
        cases.sort(key=lambda c: c["id"])
        body = ",\n".join("    " + json.dumps(c) for c in cases)
        (out / f"{stem}.json").write_text('{\n  "format": 1,\n  "cases": [\n' + body + "\n  ]\n}\n")
    body = ",\n".join("    " + json.dumps(p) for p in points.POINTS)
    (out / "open-points.json").write_text('{\n  "format": 1,\n  "points": [\n' + body + "\n  ]\n}\n")
    print(sum(map(len, CASES.values())), "cases,", len(points.POINTS), "points")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("usage: make_cases.py [folder]")
    main(Path(sys.argv[1]) if len(sys.argv) == 2 else HOME)
