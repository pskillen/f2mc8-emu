"""Random steps on the core and on the second model, ref/refcpu.py, side by side.

    python3 -m tests.compare --steps 100000     compare that many steps
    python3 -m tests.compare --part 3/8         one of 8 equal parts, on its own
    python3 -m tests.compare --case 1234        repeat one case

A case is a number. It seeds the start state and everything that happens in the 16
steps after it, so the number alone repeats it.

Both sides must agree on everything: kind, length, cycles, data accesses, registers,
memory, the request that is due, the totals. Where the documents leave a point open,
RULES says which entry of docs/assumptions.md settles it, and the model's result is
changed to what that entry says before the two are compared. So a rule never hides a
difference: it says which value the core must have. A point without a rule fails. The
core must mark the entries of the rules that a step uses, and no others.
"""

import argparse
import ctypes
import random
import sys
import time
from operator import attrgetter

from f2mc8emu import _library as lib
from f2mc8emu.testing import REGISTERS, WORDS, Cpu
from ref import refcpu

STEPS = 16  # in a case
ENOUGH = 1_000_000  # steps after which every rule must have been used
MOST_FAILURES = 5

PSH = 0x0078  # RP and DP as a byte of memory
RETI = 0x30
CALLS = {0x31, *range(0xE8, 0xF0)}  # CALL, CALLV
PUSHES = CALLS | {0x40, 0x41}  # and PUSHW
POPS = {0x20, 0x50, 0x51}  # RET, POPW
INCW_DECW_A = (0xC0, 0xD0)
MOVW_DIR = (0xC5, 0xD5)
USE_DIRECT = {*range(0x05, 0xA0, 0x10), *MOVW_DIR, *range(0xA0, 0xC0)}
USE_R0_TO_R7 = {opcode for opcode in range(0xE0) if opcode & 8 and not 0xA0 <= opcode < 0xC0}

state_of = attrgetter(*REGISTERS)
_memcmp = ctypes.CDLL(None).memcmp
_memcmp.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t)

# ---- What the assumptions say ----


def keep_h(model, step, before):
    """Entry 1, and entry 2 for INCW A and DECW A: H stays."""
    model.h = before["h"]
    return step


def as_the_model(model, step, before):
    """The model already gives what the entry says."""
    return step


def one_cycle(model, step, before):
    """Entry 11."""
    return step._replace(cycles=1)


def adjust_outside_the_table(model, step, before):
    """Entry 5: the rule behind the table's lines is carried on."""
    low = before["a"] & 0xFF
    six = before["h"] or low & 15 > 9
    sixty = before["c"] or low > 0x99
    correction = (0x06 if six else 0) + (0x60 if sixty else 0)
    result = (low + correction) & 0xFF
    model.a = before["a"] & 0xFF00 | result
    model.n = result >> 7
    model.z = int(result == 0)
    model.v = (~(low ^ correction) & (low ^ result)) >> 7 & 1
    model.c = int(bool(sixty))
    return step


def entry_over_psh(model, step, before):
    """Entry 9: an interrupt entry saves the PS from before it."""
    old = before["rp"] << 3 | before["dp"]
    last = step.bus[-1]._replace(value=old)
    model.mem[last.addr] = old
    return step._replace(bus=(*step.bus[:-1], last))


def reti_over_psh(model, step, before):
    """Entry 9: RETI reads its four bytes before it changes PS."""
    old = before["rp"] << 3 | before["dp"]
    bus = tuple(access._replace(value=old) if access.addr == PSH else access
                for access in step.bus)
    model.pc = bus[2].value << 8 | bus[3].value
    return step._replace(bus=bus)


class Rule:
    """Settles one open point as an entry of docs/assumptions.md says.

    Where the second model names no doubt, _unnamed finds the steps from the entry.
    """

    def __init__(self, entry, title, settle, marked=True):
        self.entry = entry
        self.title = title
        self.settle = settle
        self.marked = marked  # the core marks the entry in the same step


# H is marked when it is used, which can be many steps later: not compared.
H_ENTRIES = {1, 2}
RULES = {
    "P004 h": Rule(1, "H after AND, OR, XOR, ROLC, RORC", keep_h, marked=False),
    "P005 h": Rule(1, "H after INCW and DECW of SP, IX, EP", keep_h, marked=False),
    "P031 h": Rule(1, "H after DAA with H = 1", keep_h, marked=False),
    "incw a": Rule(2, "H after INCW A and DECW A", keep_h, marked=False),
    "P007 accept": Rule(3, "a request right after I or IL changed", as_the_model),
    "P003 a": Rule(5, "DAA outside its table", adjust_outside_the_table),
    "P002 a": Rule(6, "A and T after a division by zero", as_the_model),
    "wrap": Rule(8, "an address past either end of memory", as_the_model),
    "ahead": Rule(4, "a store into the next two bytes of code", as_the_model),
    "P033 mem": Rule(9, "an interrupt entry that stacks over 0078", entry_over_psh),
    "P033 pc": Rule(9, "RETI that reads PC over 0078", reti_over_psh),
    "same bank": Rule(9, "the same, but RP and DP don't change", as_the_model),
    "reti 0077": Rule(9, "RETI with SP = 0077", as_the_model),
    "dir edge": Rule(10, "a direct word at the edge of a bank", as_the_model),
    "P008 cycles": Rule(11, "the cycles of CMPW A", one_cycle),
    "P009 cycles": Rule(11, "the cycles of XCHW A,SP", one_cycle),
    "P032 accept": Rule(12, "a request right after an interrupt entry", as_the_model),
    "P006 start": Rule(13, "a mode byte other than 00", as_the_model),
    "bank": Rule(15, "a new RP or DP in the very next instruction", as_the_model),
}
# Open together with the item that the rule is listed under.
WITH = {
    **{f"P003 {item}": "P003 a" for item in "nzvc"},
    "P002 t": "P002 a",
}
STACK = {
    "entry": "interrupt entries",
    "reti": "RETI",
    "other": "other stack instructions",
}


def _unnamed(step, before, code, moved):
    """The rules for what the second model does without naming a doubt.

    `code` is the instruction, `moved` says whether the one before it changed RP and DP.
    """
    if step.kind == "interrupt":
        if any(access.addr == PSH for access in step.bus[2:-1]):
            yield "same bank"
        return
    if step.kind != "instruction":
        return
    opcode, operand = step.opcode, code[1]
    if opcode in INCW_DECW_A:
        yield "incw a"
    if opcode == RETI and any(access.addr == PSH for access in step.bus[1:]):
        yield "reti 0077" if before["sp"] == 0x0077 else "same bank"
    if opcode in MOVW_DIR and (operand == 0xFF or operand == 0x7F and before["dp"]):
        yield "dir edge"
    if opcode not in CALLS:
        after = before["pc"] + step.length
        if any(access.kind == "w" and (access.addr - after) & 0xFFFF < 2 for access in step.bus):
            yield "ahead"
    if (moved[0] and opcode in USE_R0_TO_R7
            or moved[1] and opcode in USE_DIRECT and operand >= 0x80):
        yield "bank"


def rules_for(step, before, code, moved):
    """The rules that apply to a step of the model. KeyError if a point has none."""
    found = []
    for entry in step.open:
        key = f"{entry.point} {entry.item.partition(':')[0]}"
        key = WITH.get(key, key)
        if key not in RULES:
            raise KeyError(key)
        if key not in found:
            found.append(key)
    for key in _unnamed(step, before, code, moved):
        # The model names the doubt over 0078 only where it changes something.
        if key != "same bank" or not {"P033 mem", "P033 pc"} & set(found):
            found.append(key)
    if step.wrapped:
        found.append("wrap")
    return found


class Tally:
    """How often each rule was used, and how often it changed the model's result."""

    def __init__(self):
        self.steps = 0
        self.kinds = dict.fromkeys(("instruction", "interrupt", "reset", "undefined"), 0)
        self.opcodes = set()
        self.used = dict.fromkeys(RULES, 0)
        self.changed = dict.fromkeys(RULES, 0)
        self.stack = dict.fromkeys(STACK, 0)

    def show(self):
        kinds = ", ".join(f"{number:,} {kind}" for kind, number in self.kinds.items())
        lines = [
            f"{self.steps:,} steps: {kinds}; {len(self.opcodes)} opcodes",
            "      used  model changed  assumption",
        ]
        for key, rule in RULES.items():
            lines.append(f"{self.used[key]:10,} {self.changed[key]:14,}  "
                         f"{rule.entry:2}  {rule.title}")
        lines.append("Steps with the stack over 0078, all of them compared:")
        lines += [f"{self.stack[key]:10,}  {title}" for key, title in STACK.items()]
        return "\n".join(lines)

    def unused(self):
        return [RULES[key].title for key, number in self.used.items() if number == 0]


# ---- States that lean to edges ----

EDGE_BYTES = bytes.fromhex(
    "00 01 02 09 0a 0f 10 39 3f 66 77 78 79 7e 7f 80 81 8f 99 9a a0 f0 fe ff"
)
EDGE_WORDS = (
    0x0000, 0x0001, 0x000F, 0x0010, 0x0077, 0x0078, 0x0079, 0x007F, 0x0080, 0x00FF,
    0x0100, 0x01FF, 0x047F, 0x0480, 0x0F7F, 0x0F80, 0x0FFF, 0x1000, 0x7FFF, 0x8000,
    0x8001, 0xFF00, 0xFF7F, 0xFF80, 0xFFC0, 0xFFFD, 0xFFFE, 0xFFFF,
)
# Both ends of memory, both sides of 0078, both ends of 1 KB of RAM from 0090.
EDGE_STACKS = (
    *range(0x0000, 0x0006), *range(0xFFFA, 0x10000), *range(0x0074, 0x0080),
    *range(0x0090, 0x0096), *range(0x048C, 0x0492),
)
# Those whose rules are narrow, or that change what the next step does.
FOCUS = bytes.fromhex("84 94 30 71 90 80 11 44 c5 d5 c4 d4 f5 13 82 83")


def _template(number):
    """64 KB of bytes. In every second one, half of them are edges."""
    data = random.Random(number).randbytes(0x10000)
    if number % 2 == 0:
        return data
    count = len(EDGE_BYTES)
    return bytes(EDGE_BYTES[byte % count] if byte & 0x80 else byte * 2 | index & 1
                 for index, byte in enumerate(data))


class Generator:
    """The random choices of one case."""

    def __init__(self, seed):
        self.bits = random.Random(seed).getrandbits

    def pick(self, values):
        return values[self.bits(16) % len(values)]

    def byte(self):
        return self.bits(8) if self.bits(1) else self.pick(EDGE_BYTES)

    def word(self):
        kind = self.bits(2)
        if kind < 2:
            return self.bits(16)
        if kind == 2:
            return self.pick(EDGE_WORDS)
        return self.byte() << 8 | self.byte()

    def stack(self):
        kind = self.bits(2)
        if kind == 0:
            return self.pick(EDGE_STACKS)
        if kind == 1:
            return 0xFFC0 + self.bits(6)  # among the vectors
        return self.word()

    def requests(self):
        kind = self.bits(2)
        if kind == 0:
            return 0
        if kind == 1:
            return 1 << self.bits(8) % 24
        return self.bits(24) & self.bits(24)

    def opcode(self):
        return self.bits(8) if self.bits(2) else self.pick(FOCUS)


class Pair:
    """The core and the model in the same state."""

    def __init__(self):
        self.core = Cpu()
        self.model = refcpu.Cpu()
        self.templates = [_template(number) for number in range(16)]
        model_block = (ctypes.c_uint8 * 0x10000).from_buffer(self.model.mem)
        self.core_memory = self.core._library.f2mc8_memory(self.core._handle)
        self.model_memory = ctypes.addressof(model_block)
        self.block = model_block  # keeps the address valid
        self.moved = (False, False)  # RP and DP, by the instruction before

    def set(self, name, value):
        setattr(self.core, name, value)
        setattr(self.model, name, value)

    def forget(self):
        self.core.forget()
        self.model.forget()
        self.moved = (False, False)

    def poke(self, addr, value):
        self.core.mem[addr] = value
        self.model.mem[addr] = value

    def memory_differs(self):
        return _memcmp(self.core_memory, self.model_memory, 0x10000) != 0

    def begin(self, g):
        memory = self.templates[g.bits(4)]
        self.core.mem[:] = memory
        self.model.mem[:] = memory
        for name in WORDS:
            self.set(name, g.stack() if name == "sp" else g.word())
        for name, bits in (("rp", 5), ("dp", 3), ("il", 2)):
            self.set(name, g.bits(bits))
        for name in "hinzvc":
            self.set(name, g.bits(1))
        self.interrupts(g)
        if g.bits(1):
            self.poke(0xFFFD, 0)
        self.forget()

    def interrupts(self, g):
        requests = g.requests()
        levels = [g.bits(2) for _ in range(24)]
        for cpu in (self.core, self.model):
            cpu.requests = requests
            cpu.levels[:] = levels

    def disturb(self, g):
        """Move something to an edge before the next step."""
        kind = g.bits(4)
        if kind < 6:  # the next instruction
            pc = self.model.pc
            for offset, value in enumerate((g.opcode(), g.byte(), g.byte())):
                addr = (pc + offset) & 0xFFFF
                if addr != PSH:
                    self.poke(addr, value)
        elif kind == 6:
            a = g.word()
            self.set("a", a)
            # Near A for comparisons, near -A for sums of 0.
            near = (a, a ^ 0xFF00, a ^ 0x8000, a + 1, a - 1, -a, -a, -a - 1)[g.bits(3)]
            self.set("t", near & 0xFFFF if g.bits(1) else g.word())
        elif kind == 7:
            self.set("sp", g.stack())
        elif kind == 8:
            self.set("ix", g.word())
            self.set("ep", g.word())
        elif kind == 9:
            self.set("pc", g.word())
        elif kind == 10:
            old = self.model.rp, self.model.dp
            bank = self.model.pc >> 8 * g.bits(1) & 0xFF if g.bits(1) else g.bits(8)
            self.set("rp", bank >> 3)
            self.set("dp", bank & 7)
            if old != (self.model.rp, self.model.dp):
                self.moved = (False, False)  # new ones are no instruction's doing
        elif kind == 11:
            for name in "hnzvc":
                self.set(name, g.bits(1))
        elif kind == 12:
            self.set("i", 1)
            self.set("il", g.bits(2))
            self.interrupts(g)
            self.forget()  # new I and IL are no instruction's doing
        elif kind == 13:
            self.interrupts(g)
        elif kind == 14:  # in the code that comes next, or just past it for PUSHW
            self.set(g.pick(("a", "ix", "ep", "sp")),
                     (self.model.pc + g.pick(range(5))) & 0xFFFF)
        else:
            self.forget()


# ---- One step on both ----


class Difference(Exception):
    pass


def _values(step):
    return (step.kind, step.opcode, step.length, step.request, step.cycles)


def _show_step(step):
    kind, opcode, length, request, cycles = _values(step)
    what = f"{kind} {opcode:02x}" if opcode is not None else kind
    if request is not None:
        what += f" {request}"
    bus = " ".join(f"{a.kind}{a.addr:04x}={a.value:02x}{'m' if a.rmw else ''}" for a in step.bus)
    return f"{what}, length {length}, cycles {cycles}, bus [{bus}]"


def _show_state(values):
    return " ".join(
        f"{name}={value:04x}" if name in WORDS else f"{name}={value}"
        for name, value in zip(REGISTERS, values)
    )


def _in_io_area(addr):
    return addr < 0x0080 or 0x0F80 <= addr < 0x1000


def take_step(pair, g, tally, totals, code):
    """Take one step on both and compare it. Raises Difference."""
    core, model = pair.core, pair.model
    values = state_of(model)
    before = dict(zip(REGISTERS, values))

    if core.due().request != model.due().request:
        raise Difference(f"due: core {core.due().request}, model {model.due().request}")

    how = g.bits(6)
    if how == 0:
        got, wanted = core.reset(), model.reset()
    elif how <= 2:
        request = g.bits(8) % 24
        got, wanted = core.enter_interrupt(request), model.enter_interrupt(request)
    elif how <= 4:
        got, wanted = core.step_instruction(), model.step_instruction()
    else:
        got, wanted = core.step(), model.step()
    stopped = core._stop.reason
    extras = core._info.extras
    model_said = wanted

    marks = set()
    for key in rules_for(wanted, before, code, pair.moved):
        rule = RULES[key]
        if rule.marked:
            marks.add(rule.entry)
        old = state_of(model), wanted
        wanted = rule.settle(model, wanted, before)
        tally.used[key] += 1
        tally.changed[key] += old != (state_of(model), wanted)
    if got.kind == "undefined":
        marks.clear()  # the core didn't take the step, so it marks nothing
    if set(got.assumed) - H_ENTRIES != marks:
        raise Difference(f"assumptions: the core marks {sorted(set(got.assumed) - H_ENTRIES)}, "
                         f"by the rules {sorted(marks)}\n    model: {_show_step(model_said)}")

    if _values(got) != _values(wanted) or got.bus != wanted.bus:
        raise Difference(f"core:  {_show_step(got)}\n    model: {_show_step(wanted)}")
    if state_of(core) != state_of(model):
        lines = [f"{name}: core {a:x}, model {b:x}"
                 for name, a, b in zip(REGISTERS, state_of(core), state_of(model)) if a != b]
        raise Difference("; ".join(lines) + f"\n    after {_show_step(got)}")
    if pair.memory_differs():
        addr = next(n for n in range(0x10000) if core.mem[n] != model.mem[n])
        raise Difference(f"memory at {addr:04x}: core {core.mem[addr]:02x}, "
                         f"model {model.mem[addr]:02x}\n    after {_show_step(got)}")

    # RETI brings back the interrupted program's own RP and DP.
    pair.moved = (False, False)
    if got.kind == "instruction" and got.opcode != RETI:
        pair.moved = (model.rp != before["rp"], model.dp != before["dp"])

    kind = got.kind
    tally.steps += 1
    tally.kinds[kind] += 1
    if kind == "undefined":
        return
    # Entry 14: one for the instruction and one for each data access to an I/O area.
    wanted_extras = 0
    if kind == "instruction":
        tally.opcodes.add(got.opcode)
        wanted_extras = 1 + sum(_in_io_area(access.addr) for access in wanted.bus)
    if extras != wanted_extras:
        raise Difference(f"extras: core {extras}, by the accesses {wanted_extras}\n"
                         f"    after {_show_step(got)}")
    if kind == "reset":
        starts = not any(entry.item == "start" for entry in model_said.open)
        if stopped != (lib.STOP_NONE if starts else lib.STOP_NOT_STARTED):
            raise Difference(f"start after a reset: core gives reason {stopped}, model {starts}")
        totals["lowest_sp"] = 0x10000
    elif kind == "interrupt" or got.opcode in PUSHES:
        totals["lowest_sp"] = min(totals["lowest_sp"],
                                  *(access.addr for access in wanted.bus if access.kind == "w"))
    totals["cycles"] += wanted.cycles
    totals["cycles_with_extras"] += wanted.cycles + wanted_extras
    totals[kind + "s"] += 1

    if any(access.addr == PSH for access in got.bus):
        if kind == "interrupt":
            tally.stack["entry"] += 1
        elif got.opcode == RETI:
            tally.stack["reti"] += 1
        elif got.opcode in PUSHES | POPS:
            tally.stack["other"] += 1


TOTALS = ("cycles", "cycles_with_extras", "instructions", "interrupts", "resets")


def run_case(pair, number, tally):
    """Run one case. Returns None, or a text about the first difference."""
    g = Generator(number)
    pair.begin(g)
    core = pair.core
    counts = lib.Counts()
    core._library.f2mc8_restart_lowest_sp(core._handle)
    core._library.f2mc8_get_counts(core._handle, counts)
    first = {name: getattr(counts, name) for name in TOTALS}
    totals = {**dict.fromkeys(TOTALS, 0), "lowest_sp": 0x10000}

    index = 0
    values, code = state_of(pair.model), b""
    try:
        for index in range(STEPS):
            if g.bits(1):
                pair.disturb(g)
            if PSH - 2 <= pair.model.pc <= PSH:  # no code at 0078
                pair.set("pc", 0x9000 + g.bits(8))
            values, pc = state_of(pair.model), pair.model.pc
            code = bytes(pair.model.mem[(pc + n) & 0xFFFF] for n in range(3))
            take_step(pair, g, tally, totals, code)
            if code[0] == 0x44 and pair.model.pc == pc:
                pair.set("pc", (pc + 1) & 0xFFFF)
                pair.forget()
        core._library.f2mc8_get_counts(core._handle, counts)
        got = {name: getattr(counts, name) - first[name] for name in TOTALS}
        got["lowest_sp"] = counts.lowest_sp
        if got != totals:
            raise Difference(f"totals of the case: core {got}, model {totals}")
    except (Difference, KeyError) as error:
        what = f"no rule for {error}" if isinstance(error, KeyError) else error
        return (
            f"case {number}, step {index}: {what}\n"
            f"    before: {_show_state(values)}\n"
            f"    code: {code.hex(' ')}\n"
            f"    repeat: python3 -m tests.compare --case {number}"
        )
    return None


def compare(first, count, tally, pair=None):
    """Run `count` cases from `first` on. Returns the failures, MOST_FAILURES at most."""
    pair = pair or Pair()
    failures = []
    for number in range(first, first + count):
        failure = run_case(pair, number, tally)
        if failure:
            failures.append(failure)
            if len(failures) == MOST_FAILURES:
                break
    return failures


def part_of(text):
    part, _, parts = text.partition("/")
    if not 1 <= int(part) <= int(parts):
        raise ValueError(text)
    return int(part), int(parts)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.compare")
    parser.add_argument("--steps", type=int, default=10_000_000, help="of all parts together")
    parser.add_argument("--part", type=part_of, default=(1, 1), help="such as 3/8")
    parser.add_argument("--first", type=int, default=0,
                        help="the first case of part 1; another one gives other steps")
    parser.add_argument("--case", type=int, help="run this case alone")
    options = parser.parse_args()

    tally = Tally()
    if options.case is not None:
        failures = compare(options.case, 1, tally)
    else:
        part, parts = options.part
        count = -(-options.steps // (STEPS * parts))
        first = options.first + (part - 1) * count
        started = time.monotonic()
        failures = compare(first, count, tally)
        print(f"part {part} of {parts}, cases {first} to {first + count - 1}, "
              f"{time.monotonic() - started:.0f} s")
    print(tally.show())
    if failures:
        print("\n".join(failures))
        sys.exit(f"{len(failures)} cases differ"
                 + (", and the rest weren't run" if len(failures) == MOST_FAILURES else ""))
    if tally.steps >= ENOUGH and tally.unused():
        sys.exit("never used: " + "; ".join(tally.unused()))
    print("no unexplained difference")


if __name__ == "__main__":
    main()
