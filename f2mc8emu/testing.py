"""The bare processor, one step at a time, for tests of the processor itself.

`Cpu` is the emulator's core with 64 KB of plain memory and no peripherals.
`run_case` checks it against a written case, `run_code` runs a few instructions.
Both also work with any other object that has the same attributes and methods.
"""

import ctypes
import random
import weakref
from typing import NamedTuple

from . import _library

WORDS = ("a", "t", "ix", "ep", "sp", "pc")
FIELDS = ("rp", "dp", "h", "i", "il", "n", "z", "v", "c")
REGISTERS = WORDS + FIELDS

_REQUESTS = 24
_MOST_STEPS = 100_000  # in run_code
_PSH = 0x0078  # RP and DP as a byte of memory; mem[0x0078] itself means nothing


class Open(NamedTuple):
    """One item of a step that the documents don't settle."""

    item: str
    point: str
    choices: tuple


class Access(NamedTuple):
    """One data access."""

    kind: str  # "r" or "w"
    addr: int
    value: int
    rmw: int


class Step(NamedTuple):
    """What one step did."""

    kind: str  # "instruction", "interrupt", "reset" or "undefined"
    opcode: int | None
    length: int
    request: int | None
    cycles: int
    bus: tuple[Access, ...]
    open: tuple[Open, ...]
    wrapped: bool
    assumed: tuple[int, ...]  # numbers in docs/assumptions.md


class Due(NamedTuple):
    request: int | None
    open: tuple[Open, ...]


class CpuStopped(Exception):
    """The core refused a step, or a run of steps can't go on."""


_KINDS = {
    _library.STEP_INSTRUCTION: "instruction",
    _library.STEP_INTERRUPT: "interrupt",
    _library.STEP_RESET: "reset",
}


def _register(name, bits):
    limit = 1 << bits

    def read(self):
        return getattr(self._regs, name)

    def write(self, value):
        if not 0 <= value < limit:
            raise ValueError(f"{name} must be 0 to {limit - 1}, not {value}")
        setattr(self._regs, name, value)
        self._regs_changed = True

    return property(read, write)


class Cpu:
    """The core as a processor alone. Every register and byte starts at 0."""

    a, t, ix, ep, sp, pc = (_register(name, 16) for name in WORDS)
    rp, dp, il = _register("rp", 5), _register("dp", 3), _register("il", 2)
    h, i, n, z, v, c = (_register(name, 1) for name in "hinzvc")

    def __init__(self):
        self._library = _library.load()
        handle = ctypes.c_void_p()
        self._library.f2mc8_create(b"cpu", 0, ctypes.byref(handle))
        self._handle = handle
        # The machine must outlive every view of its memory, not only this object.
        block = (ctypes.c_uint8 * 0x10000).from_address(self._library.f2mc8_memory(handle))
        weakref.finalize(block, self._library.f2mc8_destroy, handle)
        self.mem = memoryview(block).cast("B")
        self.mem[:] = bytes(0x10000)
        self._regs = _library.Regs()
        self._regs_changed = True
        self.requests = 0
        self.levels = [3] * _REQUESTS
        self._irq = None
        self._info = _library.StepInfo()
        self._stop = _library.Stop()

    def _write_state(self):
        if self._regs_changed:
            self._library.f2mc8_set_regs(self._handle, self._regs)
            self._regs_changed = False
        irq = (self.requests, *self.levels)
        if irq != self._irq:
            # ctypes would cut these to size without a word.
            if not 0 <= self.requests < 1 << _REQUESTS:
                raise ValueError(f"requests must fit {_REQUESTS} bits, not {self.requests:#x}")
            if len(self.levels) != _REQUESTS or not all(0 <= n <= 3 for n in self.levels):
                raise ValueError(f"levels must be {_REQUESTS} numbers from 0 to 3")
            levels = (ctypes.c_uint8 * _REQUESTS)(*self.levels)
            self._library.f2mc8_set_irq(self._handle, self.requests, levels)
            self._irq = irq

    def _result(self):
        """Read the registers back and turn the core's result into a Step."""
        info, stop = self._info, self._stop
        if info.kind == _library.STEP_STOPPED:
            if stop.reason == _library.STOP_UNDEFINED_OPCODE:
                return Step("undefined", stop.opcode, 1, None, 0, (), (), False, ())
            reason = self._library.f2mc8_reason_name(stop.reason).decode("ascii")
            raise CpuStopped(f"{reason} at PC {stop.pc:04x}, address {stop.addr:04x}")
        self._library.f2mc8_get_regs(self._handle, self._regs)
        is_instruction = info.kind == _library.STEP_INSTRUCTION
        bus = tuple(
            Access("r" if a.kind == _library.READ else "w", a.addr, a.value, a.rmw)
            for a in info.bus[: info.bus_count]
        )
        low, high = info.assumed
        marks = low | high << 64
        assumed = tuple(n for n in range(marks.bit_length()) if marks >> n & 1)
        return Step(
            _KINDS[info.kind],
            info.opcode if is_instruction else None,
            info.length,
            None if info.request == _library.NO_REQUEST else info.request,
            info.cycles,
            bus,
            (),
            False,
            assumed,
        )

    def _step(self, what, request=0):
        self._write_state()
        self._library.f2mc8_step(self._handle, what, request, self._info, self._stop)
        return self._result()

    def due(self) -> Due:
        """Return the request that would be taken before the next instruction."""
        self._write_state()
        request = ctypes.c_uint32()
        self._library.f2mc8_irq_due(self._handle, request)
        return Due(None if request.value == _library.NO_REQUEST else request.value, ())

    def step(self) -> Step:
        """Take a due request, otherwise run one instruction."""
        return self._step(_library.DO_NEXT)

    def step_instruction(self) -> Step:
        """Run one instruction, whatever is due."""
        return self._step(_library.DO_INSTRUCTION)

    def enter_interrupt(self, request: int) -> Step:
        """Enter the interrupt for `request`, whatever is due."""
        if not 0 <= request < _REQUESTS:
            raise ValueError(f"request must be 0 to {_REQUESTS - 1}, not {request}")
        return self._step(_library.DO_INTERRUPT, request)

    def reset(self) -> Step:
        """Reset the processor. Memory stays."""
        self._write_state()
        self._library.f2mc8_reset(self._handle, _library.RESET_PIN, self._info, self._stop)
        # After a mode byte that isn't valid the core won't run until it is told to.
        self._regs_changed = True
        return self._result()

    def forget(self) -> None:
        """Behave as if the present state had been there for long."""
        self._write_state()
        self._library.f2mc8_forget(self._handle)


# ---- Written cases ----


def _value(written):
    """A value of a case as a number. Words and bytes are written in hex."""
    if written is None or isinstance(written, int):
        return written
    return int(written, 16)


def _show(item, value):
    if value is None:
        return "none"
    if item in WORDS:
        return f"{value:04x}"
    return f"{value:02x}" if item.startswith("mem:") else str(value)


def _show_bus(bus):
    return "[" + ", ".join(f"{k} {a:04x} {v:02x} {m}" for k, a, v, m in bus) + "]"


def run_case(cpu, case) -> list[str]:
    """Run one case on `cpu` and return the differences, [] if there are none."""
    start, expect = case["start"], case["expect"]
    unsettled = {entry["item"]: entry.get("choices") for entry in case["open"]}
    regs = {name: _value(start["regs"][name]) for name in REGISTERS}
    irq = start.get("irq", {"requests": [], "levels": {}})

    cpu.forget()
    before = bytearray(random.Random(case["id"]).randbytes(0x10000))
    runs = {int(addr, 16): bytes.fromhex(data) for addr, data in start["mem"].items()}
    if "code" in start:
        runs[regs["pc"]] = bytes.fromhex(start["code"])
    for addr, data in runs.items():
        before[addr : addr + len(data)] = data
    cpu.mem[:] = before
    cpu.requests = sum(1 << number for number in irq["requests"])
    cpu.levels[:] = [irq["levels"].get(str(number), 3) for number in range(_REQUESTS)]
    for name, value in regs.items():
        setattr(cpu, name, value)
    # What was assigned is the state from long ago as well.
    cpu.forget()

    step = cpu.reset() if case["do"] == "reset" else cpu.step()

    differences = []

    def compare(item, wanted, got):
        if item in unsettled:
            choices = unsettled[item]
            if choices is None or got in [_value(choice) for choice in choices]:
                return
            wanted_text = " or ".join(_show(item, _value(c)) for c in choices)
        elif wanted == got:
            return
        else:
            wanted_text = _show(item, wanted)
        differences.append(f"{item}: expected {wanted_text}, got {_show(item, got)}")

    if step.kind != expect["kind"]:
        return [f"kind: expected {expect['kind']}, got {step.kind}"]
    if step.kind == "undefined":
        return []
    compare("request", expect.get("request"), step.request)
    for name in REGISTERS:
        compare(name, _value(expect["regs"].get(name, regs[name])), getattr(cpu, name))
    compare("cycles", expect["cycles"], step.cycles)

    after = bytes(cpu.mem)
    wanted_bus = []
    for kind, addr_text, value_text, rmw in expect["bus"]:
        addr = int(addr_text, 16)
        item = f"mem:{addr_text}"
        if value_text is None:
            # A byte at 0078 is seen on the bus only.
            stored = [entry[2] for entry in step.bus if tuple(entry[:2]) == ("w", addr)]
            value = stored[-1] if stored else after[addr]
            compare(item, None, value)
        else:
            value = int(value_text, 16)
        if kind == "w":
            before[addr] = value
        wanted_bus.append((kind, addr, value, rmw))
    if after != before:
        for addr in range(0x10000):
            if addr != _PSH and after[addr] != before[addr]:
                compare(f"mem:{addr:04x}", before[addr], after[addr])

    if "bus" not in unsettled:
        got_bus = [tuple(entry) for entry in step.bus]
        if "rmw" in unsettled:
            wanted_bus = [(*entry[:3], 0) for entry in wanted_bus]
            got_bus = [(*entry[:3], 0) for entry in got_bus]
        same = (
            sorted(got_bus) == sorted(wanted_bus)
            if "order" in unsettled
            else got_bus == wanted_bus
        )
        if not same:
            differences.append(
                f"bus: expected {_show_bus(wanted_bus)}, got {_show_bus(got_bus)}"
            )
    return differences


# ---- A few instructions ----


def run_code(cpu, code, **regs) -> None:
    """Run whole instructions, straight through, from 0x9000.

    Raises CpuStopped if they don't get to their end.
    """
    cpu.forget()
    cpu.pc = 0x9000
    cpu.mem[0x9000 : 0x9000 + len(code)] = code
    for name, value in regs.items():
        setattr(cpu, name, value)
    for _ in range(_MOST_STEPS):
        if cpu.pc == 0x9000 + len(code):
            return
        if cpu.step_instruction().kind == "undefined":
            raise CpuStopped(f"undefined opcode at PC {cpu.pc:04x}")
    raise CpuStopped(f"the code hasn't got to its end after {_MOST_STEPS} instructions")
