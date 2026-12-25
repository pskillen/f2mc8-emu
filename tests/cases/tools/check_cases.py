#!/usr/bin/env python3
"""Format checker for the case files.

    python3 tests/cases/tools/check_cases.py [folder]

Without a folder it checks tests/cases. The rules are in docs/test-cases.md.
Prints one line per problem (file: case id: rule number: message), then the number of cases
and points. Exit status 0 means no problems. It judges form only: it knows nothing about
what an instruction does, how long it is or how many cycles it takes.
"""
import json
import re
import sys
from pathlib import Path

HEX = "0123456789abcdef"
OP_FILES = [f"op-{d}.json" for d in HEX]
CASE_FILES = OP_FILES + ["interrupt.json", "reset.json"]
POINTS_FILE = "open-points.json"
WORDS = ("a", "t", "ix", "ep", "sp", "pc")
LIMITS = {"rp": 31, "dp": 7, "il": 3, "h": 1, "i": 1, "n": 1, "z": 1, "v": 1, "c": 1}
REGS = WORDS + tuple(LIMITS)
KINDS = ("instruction", "interrupt", "reset", "undefined")
WHYS = ("silent", "undefined", "conflict", "misprint")
MIRROR = 0x0078

H4 = re.compile(r"[0-9a-f]{4}\Z")
H2 = re.compile(r"[0-9a-f]{2}\Z")
BYTES = re.compile(r"[0-9a-f]{2}( [0-9a-f]{2})*\Z")
CASE_ID = re.compile(r"(?:op-([0-9a-f]{2})|interrupt|reset)-[0-9]{3}\Z")
POINT_ID = re.compile(r"P[0-9]{3}\Z")
MEM_ITEM = re.compile(r"mem:([0-9a-f]{4})\Z")


class Repeated(ValueError):
    pass


def is_int(v): return type(v) is int            # bool is not an integer here
def is_text(v): return isinstance(v, str) and bool(v.strip())
def is_hex(v, pattern): return isinstance(v, str) and bool(pattern.match(v))


def reg_ok(name, v):
    return is_hex(v, H4) if name in WORDS else is_int(v) and 0 <= v <= LIMITS[name]


def no_repeats(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Repeated(f"key {k!r} is repeated in an object")
        out[k] = v
    return out


class Checker:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.problems = 0
        self.ids = set()
        self.points = {}
        self.n_points = self.n_cases = 0
        self.kinds_of = {f"{k:02x}": set() for k in range(256)}

    def say(self, file, ident, rule, message):
        self.problems += 1
        print(f"{file}: {ident}: {rule}: {message}")

    # ------------------------------------------------------------- loading
    def load(self, rel, list_key):
        path = self.folder / rel
        if not path.is_file():
            return None                          # reported under rule 1
        try:
            doc = json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=no_repeats)
        except Repeated as e:
            self.say(rel, "-", 2, str(e)); return None
        except (ValueError, RecursionError) as e:
            self.say(rel, "-", 2, f"not readable as UTF-8 JSON: {e}"); return None
        if not isinstance(doc, dict) or set(doc) != {"format", list_key} \
                or not is_int(doc["format"]) or doc["format"] != 1 or not isinstance(doc[list_key], list):
            self.say(rel, "-", 2, f'must be {{"format": 1, "{list_key}": [...]}}'); return None
        return doc[list_key]

    def run(self):
        for rel in CASE_FILES + [POINTS_FILE]:
            if not (self.folder / rel).is_file():
                self.say(rel, "-", 1, "file is missing")
        for p in sorted(self.folder.glob("*.json")):
            if p.name not in CASE_FILES + [POINTS_FILE]:
                self.say(p.name, "-", 1, "not one of the listed files")
        self.check_points(self.load(POINTS_FILE, "points"))
        for name in CASE_FILES:
            for i, case in enumerate(self.load(name, "cases") or []):
                self.n_cases += 1
                One(self, name, i, case).check()
        for op, kinds in self.kinds_of.items():
            where = f"op-{op[0]}.json"
            if not kinds:
                self.say(where, "-", 18, f"opcode {op} has no case")
            elif len(kinds) > 1:
                self.say(where, "-", 18, f"opcode {op} is both defined and undefined")
        print(f"{self.n_cases} cases, {self.n_points} points")
        return 1 if self.problems else 0

    # -------------------------------------------------------------- points
    def check_src(self, src, say):
        if not isinstance(src, list) or not src:
            return "empty"
        for s in src:
            if not isinstance(s, dict) or set(s) != {"doc", "page"}:
                say(3, "a src entry needs exactly doc and page")
                continue
            if s["doc"] not in ("PM", "HM", "DS"):
                say(16, f"unknown document {s['doc']!r}")
            if not is_int(s["page"]) or s["page"] < 1:
                say(16, f"page {s['page']!r} is not a whole number above 0")
        return None

    def check_points(self, points):
        file = POINTS_FILE
        for i, p in enumerate(points or []):
            self.n_points += 1
            ident = p.get("id") if isinstance(p, dict) else None
            label = ident if isinstance(ident, str) else f"#{i + 1}"
            say = lambda rule, msg: self.say(file, label, rule, msg)
            if not isinstance(p, dict):
                say(3, "a point must be an object"); continue
            names = {"id", "why", "question", "readings", "used", "src"}
            for k in sorted(names - set(p)): say(3, f"{k} is missing")
            for k in sorted(set(p) - names): say(3, f"unknown field {k!r}")
            if not is_hex(ident, POINT_ID):
                say(15, "id must be P and three digits")
            elif ident in self.points:
                say(15, "id is used twice")
            else:
                self.points[ident] = p.get("why")
            if "question" in p and not is_text(p["question"]):
                say(3, "question must be text")
            if "src" in p and self.check_src(p["src"], say):
                say(15, "at least one src entry is needed")
            why, readings, used = p.get("why"), p.get("readings"), p.get("used")
            if why not in WHYS:
                say(15, f"unknown why {why!r}"); continue
            if not isinstance(readings, list) or not all(is_text(r) for r in readings):
                say(15, "readings must be a list of texts"); continue
            if why == "undefined" and readings:
                say(15, "an undefined point has no readings")
            if why in ("conflict", "misprint") and len(set(readings)) < 2:
                say(15, f"a {why} point needs two or more different readings")
            if why == "misprint" and used not in readings:
                say(15, "used must be one of the readings")
            if why != "misprint" and used is not None:
                say(15, "used must be null here")


class One:
    """The rules for one case."""

    def __init__(self, checker, file, index, case):
        self.k, self.file, self.case = checker, file, case
        ident = case.get("id") if isinstance(case, dict) else None
        self.label = ident if isinstance(ident, str) else f"#{index + 1}"

    def say(self, rule, message):
        self.k.say(self.file, self.label, rule, message)

    def fields(self, obj, where, required, optional=()):
        """Rule 3 for one object; True if all required names are there."""
        if not isinstance(obj, dict):
            self.say(3, f"{where} must be an object"); return False
        for n in required:
            if n not in obj: self.say(3, f"{where}: {n} is missing")
        for n in obj:
            if n not in required and n not in optional: self.say(3, f"{where}: unknown field {n!r}")
        return all(n in obj for n in required)

    def check(self):
        c = self.case
        if not self.fields(c, "case", ("id", "do", "title", "src", "start", "expect", "open")):
            return
        if not is_text(c["title"]): self.say(3, "title must be text")
        if self.k.check_src(c["src"], self.say): self.say(3, "src needs at least one entry")
        do, start, expect = c["do"], c["start"], c["expect"]
        if do not in ("step", "reset"):
            self.say(3, f"do is {do!r}"); return
        if not isinstance(start, dict) or not isinstance(expect, dict):
            self.say(3, "start and expect must be objects"); return
        kind = expect.get("kind")
        if kind not in KINDS:
            self.say(3, f"expect.kind is {kind!r}"); return
        if do == "step":
            self.fields(start, "start", ("regs", "code", "mem"), ("irq",))
        else:
            self.fields(start, "start", ("regs", "mem"))

        self.start_regs(start.get("regs"))
        code_at, code = self.code(start, kind)
        mem = self.memory(start.get("mem"), code_at, code)
        requests = self.irq(start["irq"]) if "irq" in start else None
        self.identity(c["id"], do, code, "irq" in start)
        if (kind == "reset") != (do == "reset"):
            self.say(8, f"kind {kind!r} doesn't go with do {do!r}")
        if kind == "interrupt" and "irq" not in start:
            self.say(8, "kind interrupt without irq")
        if kind == "undefined" and "irq" in start:
            self.say(3, "a case with irq needs a defined instruction in code")
        if self.file in OP_FILES and code and kind in ("instruction", "undefined"):
            self.k.kinds_of[f"{code[0]:02x}"].add(kind)

        if kind == "undefined":
            if set(expect) != {"kind"}: self.say(17, "expect must hold kind alone")
            if c["open"] != []: self.say(17, "open must be []")
            return
        names = ("kind", "regs", "bus", "cycles") + (("request",) if kind == "interrupt" else ())
        whole = self.fields(expect, "expect", names)
        if kind == "interrupt" and "request" in expect:
            if not is_int(expect["request"]) or requests is not None and expect["request"] not in requests:
                self.say(8, "request is not one of irq.requests")
        opened = self.opened(c["open"])
        if whole and opened is not None:
            self.expected_regs(expect["regs"], opened)
            self.cycles(expect["cycles"], opened)
            self.bus(expect["bus"], opened, mem, code_at, code)

    # --------------------------------------------------------------- start
    def start_regs(self, regs):
        self.pc = None
        if not isinstance(regs, dict):
            self.say(5, "start.regs must be an object"); return
        if set(regs) != set(REGS):
            self.say(5, f"start.regs: missing or unknown {sorted(set(regs) ^ set(REGS))}")
        for n, v in regs.items():
            if n in REGS and not reg_ok(n, v): self.say(5, f"start.regs.{n} is {v!r}")
        if is_hex(regs.get("pc"), H4): self.pc = int(regs["pc"], 16)

    def code(self, start, kind):
        text = start.get("code")
        if text is None and "code" not in start: return None, []
        if not is_hex(text, BYTES):
            self.say(3, "code must be bytes as two hex digits each"); return None, []
        code = [int(b, 16) for b in text.split()]
        if len(code) > 3: self.say(6, "code is longer than 3 bytes")
        if kind == "undefined" and len(code) != 1: self.say(6, "code must be 1 byte in an undefined case")
        if self.pc is not None and self.pc + len(code) > 0x10000: self.say(6, "code passes ffff")
        return self.pc, code

    def memory(self, runs, code_at, code):
        mem = {}
        if code_at is not None:
            mem = {code_at + i: b for i, b in enumerate(code)}
        if not isinstance(runs, dict):
            if runs is not None: self.say(3, "start.mem must be an object")
            return mem
        for at, text in runs.items():
            if not is_hex(at, H4) or not is_hex(text, BYTES):
                self.say(3, f"start.mem run {at!r} is not address and bytes"); continue
            for i, b in enumerate(int(x, 16) for x in text.split()):
                a = int(at, 16) + i
                if a > 0xFFFF:
                    self.say(7, f"run {at} passes ffff"); break
                if a == MIRROR: self.say(7, f"run {at} includes 0078")
                if a in mem: self.say(7, f"run {at} overlaps at {a:04x}")
                mem[a] = b
        return mem

    def irq(self, irq):
        if not self.fields(irq, "irq", ("requests", "levels")): return None
        req, levels = irq["requests"], irq["levels"]
        if not isinstance(req, list) or not req or not all(is_int(q) and 0 <= q <= 23 for q in req):
            self.say(9, "requests must be a list of numbers 0 to 23, at least one"); return None
        if any(x >= y for x, y in zip(req, req[1:])):
            self.say(9, "requests must ascend without repeats")
        if not isinstance(levels, dict) or set(levels) != {str(q) for q in req}:
            self.say(9, "levels must have exactly the requests as keys")
        elif not all(is_int(v) and 0 <= v <= 3 for v in levels.values()):
            self.say(9, "a level must be 0 to 3")
        return req

    def identity(self, ident, do, code, has_irq):
        m = CASE_ID.match(ident) if isinstance(ident, str) else None
        if not m:
            self.say(4, "id has the wrong form")
        elif ident in self.k.ids:
            self.say(4, "id is used twice")
        else:
            self.k.ids.add(ident)
        stem = self.file[:-5]
        if m and m.group(1):
            if stem != "op-" + m.group(1)[0]: self.say(4, "id doesn't fit the file")
            if code and f"{code[0]:02x}" != m.group(1): self.say(4, "opcode in id is not the first byte of code")
        elif m and not ident.startswith(stem + "-"):
            self.say(4, "id doesn't fit the file")
        if has_irq != (stem == "interrupt"): self.say(4, "interrupt.json holds exactly the cases with irq")
        if (do == "reset") != (stem == "reset"): self.say(4, "reset.json holds exactly the cases that do a reset")

    # -------------------------------------------------------------- expect
    def opened(self, entries):
        """{item: entry}, or None if the list can't be used."""
        if not isinstance(entries, list):
            self.say(3, "open must be a list"); return None
        out = {}
        for e in entries:
            if not self.fields(e, "open entry", ("item", "point"), ("choices",)): continue
            item, point = e["item"], e["point"]
            m = MEM_ITEM.match(item) if isinstance(item, str) else None
            if not m and item not in REGS + ("cycles", "order", "rmw", "bus"):
                self.say(3, f"unknown open item {item!r}"); continue
            if item in out: self.say(10, f"{item} is twice in open")
            out[item] = e
            why = self.k.points.get(point) if isinstance(point, str) else None
            if why is None:
                self.say(14, f"{item}: no point {point!r}"); continue
            if why == "misprint": self.say(14, f"{item}: {point} is a misprint and can't be used here")
            wanted = why == "conflict" and item not in ("bus", "order", "rmw")
            if wanted != ("choices" in e):
                self.say(14, f"{item}: choices {'are missing' if wanted else 'don' + chr(39) + 't belong here'}")
            if "choices" in e:
                ok = (lambda v: is_hex(v, H2)) if m else \
                     (lambda v: is_int(v) and v > 0) if item == "cycles" else \
                     (lambda v: reg_ok(item, v)) if item in REGS else (lambda v: True)
                ch = e["choices"]
                if not isinstance(ch, list) or not all(ok(v) for v in ch) or len(set(map(repr, ch))) < 2:
                    self.say(14, f"{item}: choices need two or more different values of the item's type")
        return out

    def expected_regs(self, regs, opened):
        if not isinstance(regs, dict):
            self.say(3, "expect.regs must be an object"); return
        for n, v in regs.items():
            if n not in REGS: self.say(3, f"expect.regs: unknown {n!r}")
            elif not reg_ok(n, v): self.say(3, f"expect.regs.{n} is {v!r}")
            if n in opened: self.say(10, f"{n} is both in expect.regs and in open")
        if "pc" not in regs and "pc" not in opened: self.say(10, "pc is neither given nor open")

    def cycles(self, v, opened):
        if v is None:
            if "cycles" not in opened: self.say(13, "cycles is null but not open")
        elif "cycles" in opened: self.say(13, "cycles is open, so it must be null")
        elif not is_int(v) or v < 1: self.say(13, f"cycles is {v!r}")

    def bus(self, bus, opened, mem, code_at, code):
        if not isinstance(bus, list):
            self.say(3, "bus must be a list"); return
        replay = "bus" not in opened and "order" not in opened
        guarded = range(code_at, code_at + len(code) + 3) if code_at is not None and code else ()
        now, nulls = dict(mem), set()
        for i, e in enumerate(bus, 1):
            if not isinstance(e, list) or len(e) != 4 or e[0] not in ("r", "w") or not is_hex(e[1], H4) \
                    or not (is_hex(e[2], H2) or e[2] is None and e[0] == "w") or not is_int(e[3]) or e[3] not in (0, 1):
                self.say(3, f"bus entry {i} has the wrong form"); continue
            kind, a, value, rmw = e[0], int(e[1], 16), e[2], e[3]
            if "rmw" in opened and rmw: self.say(3, f"bus entry {i}: rmw is open, so 0 must be written")
            if kind == "w":
                if a in guarded: self.say(12, f"bus entry {i} writes to code or the three bytes after it")
                if value is None: nulls.add(e[1])
                now[a] = None if value is None else int(value, 16)
            elif replay and a != MIRROR:
                if a not in now: self.say(11, f"bus entry {i} reads {e[1]}, which the case doesn't give")
                elif now[a] != int(value, 16): self.say(11, f"bus entry {i} reads {value} at {e[1]}, but something else is there")
        listed = {k[4:] for k in opened if k.startswith("mem:")}
        for a in sorted(nulls - listed): self.say(12, f"null written at {a}, but mem:{a} is not open")
        for a in sorted(listed - nulls): self.say(12, f"mem:{a} is open, but no null is written there")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("usage: check_cases.py [folder]")
    sys.exit(Checker(sys.argv[1] if len(sys.argv) == 2 else Path(__file__).resolve().parent.parent).run())
