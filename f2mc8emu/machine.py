"""One emulated chip: load an image, run it, call a routine, look at the result."""

import bisect
import collections
import copy
import ctypes
import dataclasses
import itertools
import weakref
from dataclasses import dataclass
from fractions import Fraction

from . import _library as lib
from .asm import decode
from .board import Pin
from .images import IN_PIECES, ImageError, read_image
from .report import ASSUMPTIONS, Report, find_unusual, in_ms, is_bad
from .serial import PORTS, Line, Serial, _no_port

_WORDS = ("a", "t", "ix", "ep", "sp", "pc")
_FIELD_BITS = {"rp": 5, "dp": 3, "h": 1, "i": 1, "il": 2, "n": 1, "z": 1, "v": 1, "c": 1}
_ACCESS = {lib.READ: "read", lib.WRITE: "write", lib.FETCH: "fetch"}
_CAUSES = {lib.RESET_WATCHDOG: "the watchdog", lib.RESET_SOFTWARE: "the program"}
_TIME_FROM = {"table": lib.TIME_TABLE, "extras": lib.TIME_EXTRAS}
_RESETS = {
    "power-on": lib.RESET_POWER_ON,
    "pin": lib.RESET_PIN,
    "watchdog": lib.RESET_WATCHDOG,
    "software": lib.RESET_SOFTWARE,
    "low-voltage": lib.RESET_LOW_VOLTAGE,
}
UNKNOWN = ("old", "erased", "intended", "random", "changing")  # as the C library numbers them
_FLASH_TIMES = ("typical", "slowest", "seeded")
_FLASH_EVENTS = {
    lib.FLASH_PROGRAMS: "programs",
    lib.FLASH_PROGRAMMED: "programmed",
    lib.FLASH_GAVE_UP: "gave up",
    lib.FLASH_ERASES: "erases",
    lib.FLASH_ERASED: "erased",
    lib.FLASH_CUT: "cut",
}
# The rules of Machine(strict=...), in the order of F2MC8_STRICT_ in f2mc8.h: what each forbids.
STRICT_RULES = {
    "swre0-before-wre": "SWRE0 is written with a 1 while FSR:WRE is 0",
    "reset-not-enabled": "the reset command to a bank that SWRE0 doesn't enable",
    "swre0-while-busy": "SWRE0 closes a sector while flash is busy",
    "broken-sequence": "the writes of a command aren't continuous",
    "swap-with-interrupts": "FSR:SSEN changes while a flash interrupt is enabled",
    "pllc-in-pll-mode": "PLLC is written in the main CR PLL clock mode",
}
_FAILS = {"program": lib.FAIL_PROGRAM, "erase": lib.FAIL_ERASE}
_TRIM = 0xFFBB  # CRTDA, CRTH and CRTL
_SECTORS = ("SA0", "SA1", "SA2")
_PROTECTION = 0xFFFC
_BANK_POINTERS = 0x0078
_MODE_BYTE = 0xFFFD
_WATCHDOG_ID = 0xFFBE
_LOG_ROOM = 512  # entries taken in one go
_TESTED = ("mb95f636k", "xt95f636k", "cpu")  # the others differ from these in memory and pins
# Trouble with a pin that has come about before the step that would be next
_ALSO_AFTER = (lib.STOP_RESERVED_SETTING, lib.STOP_PIN_CONFLICT, lib.STOP_PIN_FLOATING)
_LOG_LIMIT = "log-limit"  # the one reason to stop that the C library doesn't know


@dataclass(frozen=True)
class Stop:
    """Why a run ended. Fields that a reason has no use for are None."""

    reason: str
    trouble: bool
    pc: int
    opcode: int | None
    addr: int | None
    register: str | None
    access: str | None
    value: int | None
    detail: int
    cycles: int
    cycles_with_extras: int
    time_ps: int | None
    pin: str | None = None
    pins: tuple[str, ...] = ()  # all that float, if a program's read has found them


class StopError(Exception):
    """A run ended for another reason than the one asked for. `stop` has the details.

    `what` says what happened, if there is more to say than `stop` knows. `instruction` is the
    one at PC, as text, or "" if there is none.
    """

    def __init__(self, stop: Stop, instead_of: str = "", what: str = "", instruction: str = ""):
        super().__init__(stop, instead_of, what, instruction)
        self.stop = stop
        self.instead_of = instead_of
        self.what = what
        self.instruction = instruction

    def __str__(self):
        where = f"{self.stop.pc:04x}" + (f" ({self.instruction})" if self.instruction else "")
        text = f"{self.stop.reason} at PC {where}: {self.what or _explain(self.stop)}"
        return f"{text} (instead of {self.instead_of})" if self.instead_of else text


class UnwrittenError(Exception):
    """A byte was read that nothing has written. `addr` is its address."""

    def __init__(self, addr: int):
        super().__init__(addr)
        self.addr = addr

    def __str__(self):
        return f"nothing has written {self.addr:04x}; ram.peek gives its value anyway"


@dataclass(frozen=True)
class CallResult:
    """The registers, and what the routine took, its return instruction included."""

    a: int
    t: int
    ix: int
    ep: int
    ps: int
    cycles: int
    cycles_with_extras: int
    instructions: int
    lowest_sp: int | None  # by the routine's own pushes, not its return address; None: no push


@dataclass(frozen=True)
class RegisterWrite:
    """A write to a register given to log_register, at the end of the instruction."""

    cycles: int
    cycles_with_extras: int
    time_ps: int | None
    pc: int
    addr: int
    register: str | None
    value: int


@dataclass(frozen=True)
class PinChange:
    """A change of what the chip does to a pin given to record_pins or attach.

    level None: it has released the pin. What the board does isn't here.

    pc is the instruction that did it. For a reset, or a block of the chip that did it by
    itself, it is the one that would have been next; time_ps is then the exact time, and the
    counts are those at the end of the instruction before.
    """

    cycles: int
    cycles_with_extras: int
    time_ps: int | None
    pc: int
    pin: str
    level: int | None


@dataclass(frozen=True)
class FlashEvent:
    """What became of a command to program or erase flash, for a machine with record_flash.

    what: "programs" or "erases" when it begins, "programmed" or "erased" when it is done,
    "gave up" for a 1 over a 0, and "cut" for a reset in the middle. addr is the byte's address
    without a swap of sectors, and value the byte; for an erase `sectors` has the names, and
    "erases" comes again for each that is added.
    """

    cycles: int
    cycles_with_extras: int
    time_ps: int | None
    pc: int
    what: str
    addr: int | None
    value: int | None
    sectors: tuple[str, ...]


@dataclass(frozen=True)
class Snapshot:
    """What `Machine.snapshot` gives and `Machine.restore` takes. It never changes."""

    chip: str
    core: bytes = dataclasses.field(repr=False)
    attached: tuple = dataclasses.field(repr=False)  # (kind of device, its pins)
    saved: tuple = dataclasses.field(repr=False)  # what each device's save gave
    log: tuple = dataclasses.field(repr=False)
    state: dict = dataclasses.field(repr=False)  # attributes of the machine


def _listed(names):
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def _explain(stop):
    """What happened and what to do about it, for one line of text."""
    where = "" if stop.addr is None else f"{stop.addr:04x}"
    if stop.register:
        where = f"{stop.register} ({where})"
    did = {
        "read": f"read of {where}",
        "write": f"write of {stop.value or 0:02x} to {where}",
        "fetch": f"code at {where}",
        None: where,
    }[stop.access]
    is_flash = stop.addr is not None and stop.addr >= 0x1000
    match stop.reason:
        case "time":
            return f"the limit was reached, {in_ms(stop.time_ps)} since the machine was made"
        case "reset":
            cause = _CAUSES.get(stop.detail, f"cause {stop.detail}")
            return f"{cause} reset the chip; go on to run it from its start"
        case "asleep":
            return "the program sleeps, and nothing is going to wake it"
        case "cycle-limit" | "instruction-limit":
            return f"the limit was reached, {stop.cycles} cycles since the machine was made"
        case "log-limit":
            return (
                f"m.log has reached its limit of {stop.detail} entries; "
                "go on after m.log.clear() or with a higher m.log_limit"
            )
        case "not-started" if stop.detail > lib.START_MODE:
            return (
                "it would not start: the mode byte or the reset vector was being written or erased "
                "when a reset came, and is another one at each reading"
            )
        case "trim-lost":
            return (
                "the program has erased the main CR clock's trim at ffbc and ffbd, and nothing "
                'sensible is there; count it with m.note("trim-lost")'
            )
        case "flash-unknown":
            return f"{did}, which a reset has interrupted while it was being written or erased"
        case "flash-busy":
            return f"{did}, in a bank of flash that is being programmed or erased"
        case "flash-ignored":
            why = {
                1: "FSR:WRE is 0",
                2: "SWRE0 doesn't enable that sector, or has been written 0 there since the reset",
                3: "the last command isn't done",
                4: "01 at fffc protects the chip",
                5: "a job's flag has been cleared and no reset command, F0, has come since",
            }[stop.detail]
            return f'{did}, which the chip ignores as {why}; m.note("flash-ignored") counts those'
        case "strict":
            rule = list(STRICT_RULES)[stop.detail - 1]
            return (
                f'{did}, against the strict rule "{rule}": {STRICT_RULES[rule]}; '
                'm.note("strict") counts these, and m.strict chooses the rules'
            )
        case "flash-command":
            why = {
                1: "is no command to flash, or no part of the one that has begun",
                2: "is in another bank of flash than the writes before it",
                3: "is the second byte of flash that this instruction writes",
            }[stop.detail]
            return f"{did}, which {why}"
        case "not-started" if stop.detail == lib.START_MODE:
            return f"the mode byte at fffd is {stop.value:02x}, and must be 00"
        case "not-started":
            return "there was no reset yet"
        case "undefined-opcode":
            return f"{stop.opcode:02x} isn't an instruction"
        case "divide-by-zero":
            return "DIVU A with A = 0"
        case "fetch-unwritten":
            return f"{did}, which nothing has written; is the image complete, and PC right?"
        case "fetch-forbidden":
            return f"{did}, where there is no RAM or flash"
        case "read-unwritten":
            return (
                f"{did}, which nothing has written since power-on; set m.ram[{stop.addr:#06x}] "
                'first, or count such reads with m.note("read-unwritten")'
            )
        case "no-memory":
            return f"{did}, where this chip has nothing; are SP and the pointers right?"
        case "unbuilt" if is_flash:
            return f"{did}, which is flash; suspending an erase isn't modelled"
        case "unbuilt" if stop.access == "read":
            return f"{did}, which isn't modelled; log_register({stop.addr:#06x}, reads=...) decides"
        case "unbuilt":
            return f"{did}, which isn't modelled; log_register({stop.addr:#06x}) allows writes"
        case "unbuilt-read":
            return f"{did}, which isn't modelled; it still has its reset value"
        case "pin-conflict":
            return f"{stop.pin} is driven low from one side and high from another"
        case "pin-floating":
            who = f"{did}, which shows" if stop.access else "a peripheral read"
            pins = stop.pins or (stop.pin,)
            every = "a read asks all inputs of a port, also those that the program masks out; "
            level, them = ("that pin's level", "it") if len(pins) == 1 else ("their levels", "them")
            calls = _listed([f'm.pin("{pin}")' for pin in pins])
            return (
                f"{who} {_listed(pins)}, and nothing decides {level}; "
                f"{every if stop.access else ''}drive or pull {them} with {calls}, "
                'or count such reads with m.note("pin-floating")'
            )
        case "reserved-setting" if stop.pin:
            return f"two peripherals want to drive {stop.pin}"
        case "stack-floor":
            return f"push to {where}, below the floor {stop.detail:04x}"
    return did


# The attributes that a snapshot keeps as they are
_OWN_STATE = (
    "_log_limit",
    "_planned",
    "_plans",
    "_seed",
    "_wrong_mode",
    "_policies",
    "_logged",
    "_ending",
    "_lowest_sp",
    "_started",
    "_filled_trim",
)


def _number(name, word, words):
    if type(word) is not str or word not in words:
        raise ValueError(f"{name} must be one of {', '.join(words)}, not {word!r}")
    return words.index(word)


def _strict_mask(value):
    if value is True or value is False:
        return (1 << len(STRICT_RULES)) - 1 if value else 0
    names = [value] if isinstance(value, str) else list(value)
    for name in names:
        if name not in STRICT_RULES:
            raise ValueError(f"there is no strict rule {name!r}; they are {', '.join(STRICT_RULES)}")
    return sum(1 << n for n, rule in enumerate(STRICT_RULES) if rule in names)


def _is_stateless(device):
    return getattr(device, "stateless", False) is True


def _is_count(value):
    return type(value) is int and 1 <= value < 1 << 64


def _address(value, what="address"):
    if type(value) is not int or not 0 <= value <= 0xFFFF:
        raise ValueError(f"{what} must be 0 to 0xffff, not {value!r}")
    return value


class Registers:
    """The processor's registers, read and written directly."""

    __slots__ = ("_machine",)

    def __init__(self, machine):
        self._machine = machine

    @property
    def ccr(self) -> int:
        """H, I, IL, N, Z, V and C as one byte."""
        return _ccr(self._machine._get_regs())

    @ccr.setter
    def ccr(self, value):
        if type(value) is not int or not 0 <= value <= 0xFF:
            raise ValueError(f"ccr must be 0 to 255, not {value!r}")
        regs = self._machine._get_regs()
        _put_ccr(regs, value)
        self._machine._set_regs(regs)

    @property
    def ps(self) -> int:
        """RP, DP and CCR as one word."""
        return _ps(self._machine._get_regs())

    @ps.setter
    def ps(self, value):
        _address(value, "ps")
        regs = self._machine._get_regs()
        regs.rp, regs.dp = value >> 11, value >> 8 & 7
        _put_ccr(regs, value & 0xFF)
        self._machine._set_regs(regs)

    def __repr__(self):
        regs = self._machine._get_regs()
        words = " ".join(f"{name}={getattr(regs, name):04x}" for name in _WORDS)
        return f"<{words} ps={_ps(regs):04x}>"


def _register(name, bits):
    limit = 1 << bits

    def read(self):
        return getattr(self._machine._get_regs(), name)

    def write(self, value):
        if type(value) is not int or not 0 <= value < limit:
            raise ValueError(f"{name} must be 0 to {limit - 1}, not {value!r}")
        regs = self._machine._get_regs()
        setattr(regs, name, value)
        self._machine._set_regs(regs)

    return property(read, write)


for _name in _WORDS:
    setattr(Registers, _name, _register(_name, 16))
for _name, _bits in _FIELD_BITS.items():
    setattr(Registers, _name, _register(_name, _bits))


def _ccr(regs):
    return (
        regs.h << 7 | regs.i << 6 | regs.il << 4 | regs.n << 3 | regs.z << 2 | regs.v << 1 | regs.c
    )


def _put_ccr(regs, value):
    regs.h, regs.i, regs.il = value >> 7, value >> 6 & 1, value >> 4 & 3
    regs.n, regs.z, regs.v, regs.c = (value >> bit & 1 for bit in (3, 2, 1, 0))


def _ps(regs):
    return regs.rp << 11 | regs.dp << 8 | _ccr(regs)


class Memory:
    """Memory by chip address: ram[0x100], ram[0x100:0x110].

    RAM, flash and 0x0078 can be read, RAM and 0x0078 written.
    """

    __slots__ = ("_machine",)
    __iter__ = None  # it has holes

    def __init__(self, machine):
        self._machine = machine

    def __getitem__(self, key):
        start, count = _span(key)
        data = self.peek(start, count)
        for addr, info in enumerate(self._machine._mem_info(start, count), start):
            if not info & (lib.MEM_WRITTEN | lib.MEM_ERASED):
                raise UnwrittenError(addr)
        return data if isinstance(key, slice) else data[0]

    def __setitem__(self, key, value):
        start, count = _span(key)
        if isinstance(key, slice):
            if not isinstance(value, (bytes, bytearray, memoryview, list, tuple)):
                raise TypeError(f"a range takes bytes, not {type(value).__name__}")
            data = bytes(value)
            if len(data) != count:
                raise ValueError(f"{count} addresses take {count} bytes, not {len(data)}")
        else:
            if type(value) is not int or not 0 <= value <= 0xFF:
                raise ValueError(f"a byte must be 0 to 255, not {value!r}")
            data = bytes([value])
        self._machine._check_kinds(start, count, (lib.MEM_RAM,), "written")
        self._machine._library.f2mc8_poke(self._machine._handle, start, data, count)

    def peek(self, addr: int, n: int = 1) -> bytes:
        """Return n bytes, whether or not anything has written them."""
        _address(addr)
        if type(n) is not int or not 0 <= n <= 0x10000 - addr:
            raise ValueError(f"{n!r} bytes from {addr:04x} don't fit the address space")
        self._machine._check_kinds(addr, n, (lib.MEM_RAM, lib.MEM_FLASH), "read")
        data = ctypes.create_string_buffer(n)
        self._machine._library.f2mc8_peek(self._machine._handle, addr, data, n)
        return data.raw


def _span(key):
    if not isinstance(key, slice):
        return _address(key), 1
    if key.step is not None or type(key.start) is not int or type(key.stop) is not int:
        raise ValueError("a range needs a first and a last address and no step")
    if not 0 <= key.start <= key.stop <= 0x10000 or key.start == 0x10000:
        raise ValueError(f"no such range: {key.start:#x} to {key.stop:#x}")
    return key.start, key.stop - key.start


class Machine:
    """One chip. It starts with the image loaded, if there is one, and a power-on reset.

    `log` is a plain list of what log_register and record_pins asked for, in order. It may be
    cleared at any time. After a run that was interrupted from the keyboard, its last entries
    come with the next run or reset.

    docs/time.md is about time_from, "table" or "extras", and docs/clocks.md about the settings
    in Hz: the two oscillators in the chip, a crystal, and the steps by which a program trims the
    main CR clock. Chip "cpu" keeps no time and takes none of them.

    docs/flash.md has the others: flash_times is "typical", "slowest" or "seeded"; unknown_flash
    says what a reset leaves where flash is being written or erased, "old", "erased", "intended",
    "random" or "changing"; factory_trim has CRTDA, CRTH and CRTL for an image without them.

    strict, True or names from docs/flash.md, stops the run at what the manual forbids or leaves
    doubtful, though a chip may well take it.
    """

    def __init__(
        self,
        chip="mb95f636k",
        image=None,
        *,
        base=None,
        seed=1,
        log_limit=1_000_000,
        time_from=None,
        main_cr_hz=None,
        sub_cr_hz=None,
        crystal_hz=None,
        coarse_step_hz=None,
        fine_step_hz=None,
        flash_times=None,
        unknown_flash=None,
        factory_trim=None,
        strict=False,
    ):
        if type(seed) is not int or not 0 <= seed < 1 << 64:
            raise ValueError(f"seed must be 0 to 2**64 - 1, not {seed!r}")
        if image is None and base is not None:
            raise ImageError("base without an image")
        self.log_limit = log_limit
        self._library = lib.load()
        self._handle = ctypes.c_void_p()
        strict = _strict_mask(strict)
        try:
            self._library.f2mc8_create(_c_name(chip), seed, ctypes.byref(self._handle))
        except lib.LibraryError as error:
            if error.code != lib.E_ARG:
                raise
            raise ValueError(f"there is no chip {chip!r}; one example is 'mb95f636k'") from None
        weakref.finalize(self, self._library.f2mc8_destroy, self._handle)
        self.chip = chip
        self._keeps_time = _time(self._counts().time_ps) is not None
        if time_from is not None and time_from not in _TIME_FROM:
            raise ValueError(f"time_from must be 'table' or 'extras', not {time_from!r}")
        self._set_clock("time_from", lib.OPT_TIME_FROM, _TIME_FROM.get(time_from))
        self._set_clock("main_cr_hz", lib.OPT_MAIN_CR_HZ, main_cr_hz)
        self._set_clock("sub_cr_hz", lib.OPT_SUB_CR_HZ, sub_cr_hz)
        self._set_clock("crystal_hz", lib.OPT_CRYSTAL_HZ, crystal_hz)
        self._set_clock("coarse_step_hz", lib.OPT_COARSE_STEP_HZ, coarse_step_hz)
        self._set_clock("fine_step_hz", lib.OPT_FINE_STEP_HZ, fine_step_hz)
        if flash_times is not None:
            number = _number("flash_times", flash_times, _FLASH_TIMES)
            self._set_clock("flash_times", lib.OPT_FLASH_TIME, number)
        if unknown_flash is not None:
            number = _number("unknown_flash", unknown_flash, UNKNOWN)
            self._set_clock("unknown_flash", lib.OPT_UNKNOWN_FLASH, number)
        if strict:
            self._needs_time()
            self._library.f2mc8_set_option(self._handle, lib.OPT_STRICT, strict)
        if factory_trim is not None:
            values = tuple(factory_trim)
            if len(values) != 3 or any(type(n) is not int or not 0 <= n < 32 for n in values):
                raise ValueError(f"factory_trim must be three numbers below 32, not {values}")
            number = int.from_bytes(bytes(values))
            self._set_clock("factory_trim", lib.OPT_FACTORY_TRIM, number)
        self._filled_trim = False  # whether the first image left the trim out
        self._planned = []  # (time, order, function) of `at`, the earliest first
        self._plans = 0  # how many there have been
        self._attached = []  # (device, names of its pins, names of its recorded pins)
        self._untold = collections.deque()  # (device, PinChange) that a device has yet to be told
        self._in_function = False  # whether a function of `at` or a device is running
        self._seed = seed
        self._wrong_mode = False  # whether an image ever had another mode byte than 00
        self._policies = {}  # reason: "counted" or "stops", where the caller chose
        self._logged = {}  # address: what reads give, or None
        self._ending = None  # the last run's Stop and its text, if it ended badly
        self._endings = {}  # place: [text, count], of the bad ones that no error was raised for
        self.log: list[RegisterWrite | PinChange | FlashEvent] = []
        self._entries = (lib.LogEntry * _LOG_ROOM)()  # the last ones that the core handed over
        self._taken = ctypes.c_size_t()  # how many of them aren't in self.log yet
        self._records = None  # the same as records, once they are made: two iterators
        self._names = {}  # address: register name, as found so far
        self._pin_names = {}  # the core's number: name
        self._lowest_sp = None  # before the core's own count was last restarted
        self._started = False
        self._reasons = {}
        for number in range(64):
            name = self._library.f2mc8_reason_name(number).decode("ascii")
            if name:
                self._reasons[name] = number
        self._reasons[_LOG_LIMIT] = lib.STOP_NONE
        if image is not None:
            self.load(image, base=base)
        if self._keeps_time and chip != "test":
            self._filled_trim = not any(
                info & lib.MEM_WRITTEN for info in self._mem_info(_TRIM + 1, 2)
            )
        self.reset()

    def __deepcopy__(self, memo):
        raise TypeError(
            "a machine can't be copied, nor be in a snapshot as part of a device: use the one "
            "that each call gives the device"
        )

    # These refer to the machine, so it doesn't hold them: a machine without a reference cycle is
    # freed when it is dropped, and not by the garbage collector in the middle of something else.

    @property
    def reg(self) -> Registers:
        """The processor's registers."""
        return Registers(self)

    @property
    def ram(self) -> Memory:
        """Memory by chip address."""
        return Memory(self)

    # ---- Loading and resetting ----

    def load(self, image, *, base=None) -> None:
        """Put an image into flash, like a programmer. Nothing is loaded if any of it won't fit.

        image: the path of a .hex or .bin file, bytes, or {address: bytes}. A .bin file and
        bytes need base, the address of the first byte.
        """
        pieces = read_image(image, base)
        hint = "" if base is None else IN_PIECES
        for address, data in pieces.items():
            for addr, info in enumerate(self._mem_info(address, len(data)), address):
                if info & lib.MEM_KIND != lib.MEM_FLASH:
                    raise ImageError(
                        f"{addr:#06x} is in the image, but isn't flash on {self.chip}{hint}"
                    )
        for address, data in pieces.items():
            try:
                self._library.f2mc8_load(self._handle, address, data, len(data))
            except lib.LibraryError as error:
                if error.code != lib.E_UNSUPPORTED:
                    raise
                raise ImageError(
                    "the program is writing or erasing flash, or has swapped its sectors; "
                    "reset the machine first"
                ) from None
            if address <= _MODE_BYTE < address + len(data) and data[_MODE_BYTE - address]:
                self._wrong_mode = True

    def reset(self, cause="power-on", *, unknown=None) -> None:
        """Reset the chip, at this very moment. Counts and the log go on.

        cause: "power-on" and "low-voltage" lose RAM, "pin", "watchdog" and "software" keep it.

        unknown: what this reset leaves in the byte or the sectors of flash that are being
        written or erased, one of the words for `Machine(unknown_flash=...)`. If the chip can't
        start with that, `started` is False, and a run ends with "not-started" or "trim-lost".
        """
        if cause not in _RESETS:
            raise ValueError(f"cause must be one of {', '.join(_RESETS)}, not {cause!r}")
        if unknown is not None:
            self._needs_time()
            unknown = _number("unknown", unknown, UNKNOWN)
        self._refuse_in_function()
        usual = None if unknown is None else self._option(lib.OPT_UNKNOWN_FLASH)
        if unknown is not None:
            self._library.f2mc8_set_option(self._handle, lib.OPT_UNKNOWN_FLASH, unknown)
        stop = lib.Stop()
        self._library.f2mc8_reset(self._handle, _RESETS[cause], None, stop)
        if unknown is not None:
            self._library.f2mc8_set_option(self._handle, lib.OPT_UNKNOWN_FLASH, usual)
        self._started = stop.reason == lib.STOP_NONE
        self._lowest_sp = None
        self._take_log()
        self._tell_devices()

    def power_cut(self, *, unknown=None) -> None:
        """Take the power away at this very moment, and give it back: a power-on reset.

        RAM is lost, and what flash holds where it was being written or erased is unknown; see
        `reset`. How long the power is off makes no difference.
        """
        self.reset("power-on", unknown=unknown)

    @property
    def started(self) -> bool:
        """False if the last reset found no valid start, and no register was set since."""
        return self._started

    # ---- Running ----

    def run(self, *, max_cycles=None, max_instructions=None, max_ms=None, until_pc=None) -> Stop:
        """Run until a limit, until PC gets to until_pc, or until something else ends it.

        That is returned, whatever it is. If it was trouble, `report` goes on saying so.
        Cycles in which the program sleeps count for max_cycles.
        """
        return self._keep(self._run_checked(max_cycles, max_instructions, until_pc, max_ms))

    def _run_checked(self, max_cycles=None, max_instructions=None, until_pc=None, max_ms=None):
        for name, limit in (("max_cycles", max_cycles), ("max_instructions", max_instructions)):
            if limit is not None and not _is_count(limit):
                raise ValueError(f"{name} must be at least 1, not {limit!r}")
        if max_cycles is None and max_instructions is None and max_ms is None:
            raise ValueError("run needs max_cycles or max_instructions or max_ms")
        if until_pc is not None:
            _address(until_pc, "until_pc")
        until_ps = None if max_ms is None else self._time_after(max_ms)
        return self._run(max_cycles, max_instructions, until_pc, None, until_ps)

    def _time_after(self, ms):
        self._needs_time()
        if type(ms) not in (int, float, Fraction) or not 0 < ms < 1 << 64:
            raise ValueError(f"a time in ms must be a number above 0, not {ms!r}")
        until_ps = self.time_ps + max(1, round(Fraction(ms) * 10**9))
        if until_ps >= lib.NO_TIME:
            raise ValueError(f"{ms} ms are too long: a machine's time ends after 213 days")
        return until_ps

    def run_for(self, *, cycles=None, ms=None, allow=()) -> Stop:
        """Run for that many cycles or milliseconds. Raise StopError if it ends otherwise.

        The run ends with the first instruction that ends at that time or later. Cycles in
        which the program sleeps count too.
        """
        if (cycles is None) == (ms is None):
            raise ValueError("run_for needs either cycles or ms")
        allow = self._allowed(allow)
        if ms is None:
            stop = self._run_checked(cycles)
            return self._expect(stop, ("cycle-limit", *allow), f"running {cycles} cycles")
        stop = self._run_checked(max_ms=ms)
        return self._expect(stop, ("time", *allow), f"running {ms} ms")

    def run_to(self, time_ps, *, allow=()) -> Stop | None:
        """Run until that time. None if it is over already.

        As with `run_for`, the run ends with the first instruction that ends then or later. It goes
        on after the reasons in `allow`, such as "reset"; others raise StopError.
        """
        self._needs_time()
        if type(time_ps) is not int or time_ps >= lib.NO_TIME:
            raise ValueError(f"time_ps must be a whole number of picoseconds, not {time_ps!r}")
        return self._run_to(time_ps, self._allowed(allow), self._counts())

    def _run_to(self, time_ps, allow, before, first=None):
        stop = None
        while before.time_ps < time_ps:
            stop = self._run(None, None, None, None, time_ps, first=first)
            first = None
            if stop.reason != "time":
                self._expect(stop, ("time", *allow), f"running to {in_ms(time_ps)}")
            else:
                self._keep(stop)
            now = self._counts()
            if now.time_ps == before.time_ps and now.instructions == before.instructions:
                raise StopError(stop, f"running to {in_ms(time_ps)}")
            before = now
        return stop

    def _pair_step(self, time_ps, allow, step, start, stop):
        """As run_to, but the pair needs no Stop for an ordinary end on time.

        Only cross into C once in that case. Don't pass anything that needs
        attention before the next instruction, even after a KeyboardInterrupt.
        """
        if step is None or not self._keeps_time or type(time_ps) is not int or not 0 < time_ps < lib.NO_TIME:
            self.run_to(time_ps, allow=allow)
            return
        allowed = self._allowed(allow)
        if (not self._started or self._in_function
                or self._planned or self._untold or self._taken.value or self._records
                or self._ending or self._log_is_at_its_limit()):
            self._run_to(time_ps, allowed, self._counts())
            return
        result = step(self._handle, time_ps, start, stop)
        if result == 2:  # a log still in the core
            self._run_to(time_ps, allowed, self._counts())
        elif result:
            if stop.reason == lib.STOP_TIME:
                self._take_in(stop)
            else:
                self._run_to(time_ps, allowed, start, (start, stop))

    def at(self, time_ps, function) -> None:
        """Have `function` called with the machine once its time is time_ps or a little later.

        That is between two instructions of a run, the first ones that have it so late, or
        while the program sleeps. A run that ends at that point leaves it to the next run.
        Functions for the same time are called in the order in which they were given. They can
        do anything with the machine but run or reset it. docs/time.md has more.
        """
        self._needs_time()
        now = self.time_ps
        if type(time_ps) is not int or not 0 <= time_ps < lib.NO_TIME:
            raise ValueError(f"time_ps must be a whole number of picoseconds, not {time_ps!r}")
        if time_ps < now or self._in_function and time_ps == now:
            raise ValueError(f"{in_ms(time_ps)} is over: the machine is at {in_ms(now)}")
        if not callable(function):
            raise TypeError(f"{function!r} can't be called")
        self._plans += 1
        bisect.insort(self._planned, (time_ps, self._plans, function))  # no two are equal

    def _call_planned(self):
        """Call the functions that are due."""
        while self._planned and self._planned[0][0] <= self.time_ps:
            time_ps, _, function = self._planned.pop(0)
            where = f"in the function for {in_ms(time_ps)}"
            self._call(("at", time_ps, None), where, ", given to Machine.at", function, self)

    def _tell_devices(self):
        """Hand over the changes that the devices wait for, the earliest first.

        A change is off the list before its device hears of it, so an error doesn't bring it back.
        """
        while self._untold:
            device, change = self._untold[0]
            name = type(device).__name__
            when = f" at {in_ms(change.time_ps)}"
            if self._is_recorded(device, change):
                changes = self._take_batch(device)
                where = f"in {name}.on_pins"
                if len(changes) > 1:
                    when = f" for {len(changes)} changes, the first{when}"
                self._call((name, "on_pins", None), where, when, device.on_pins, self, changes)
            else:
                self._untold.popleft()
                where = f"in {name}.on_pin for {change.pin}"
                self._call((name, change.pin, None), where, when, device.on_pin, self, change)

    def _is_recorded(self, device, change):
        return any(change.pin in recorded for other, _, recorded in self._attached
                   if other is device)

    def _take_batch(self, device):
        """The changes of its recorded pins, up to the next one that it hears of by itself."""
        batch, rest = [], collections.deque()
        for n, (other, change) in enumerate(self._untold):
            if other is not device:
                rest.append((other, change))
            elif self._is_recorded(device, change):
                batch.append(change)
            else:
                rest.extend(itertools.islice(self._untold, n, None))
                break
        self._untold = rest
        return batch

    def _call(self, place, where, more, function, *arguments):
        """Call something of the user's. An error in it leaves the machine as it is."""
        self._in_function = True
        try:
            function(*arguments)
        except Exception as error:
            error.add_note(f"raised {where}{more}")
            text = f"an error {where}: {type(error).__name__}: {error}"
            self._endings.setdefault(place, [text, 0])[1] += 1
            raise
        finally:
            self._in_function = False

    def _needs_time(self):
        if not self._keeps_time:
            raise ValueError(f"chip {self.chip!r} keeps no time")

    def _refuse_in_function(self):
        if self._in_function:
            raise RuntimeError(
                "a device, or a function given to `at`, can't run or reset the machine, "
                "nor take or restore a snapshot of it"
            )

    def run_until(self, *, pc, max_cycles=10_000_000, allow=()) -> Stop:
        """Run until the instruction at pc is next. Raise StopError if it ends otherwise.

        If PC is there already, run on until it comes back.
        """
        allow = self._allowed(allow)
        stop = self._run_checked(max_cycles, None, pc)
        return self._expect(stop, ("pc", *allow), f"reaching {pc:04x}")

    def call(
        self, addr, *, a=None, t=None, ix=None, ep=None, sp=None, max_cycles=10_000_000
    ) -> CallResult:
        """Call the routine at addr and run until it returns.

        Registers that aren't given keep their values. Afterwards PC is what it was, and a
        program that was asleep there sleeps on, unless an interrupt was taken during the call.
        If the routine doesn't return, StopError is raised and the machine stays there.
        An interrupt from the keyboard also leaves PC and SP as they are in the routine, with
        the return address 0000 on the stack. Set both before you use the machine again, or
        finish the routine with run_until(pc=0x0000).
        """
        if _address(addr) == 0x0000:
            raise ValueError("there is no routine at 0000: it is the address that call returns to")
        if not _is_count(max_cycles):
            raise ValueError(f"max_cycles must be at least 1, not {max_cycles!r}")
        self._refuse_in_function()
        regs = self._get_regs()
        for name, value in (("a", a), ("t", t), ("ix", ix), ("ep", ep), ("sp", sp)):
            if value is not None:
                setattr(regs, name, _address(value, name))
        if sp is None and regs.sp == 0:
            raise ValueError("SP is 0, so there is no stack yet: give call an sp")
        back_to, caller_sp = regs.pc, regs.sp
        asleep = ctypes.c_uint32()
        self._library.f2mc8_get_asleep(self._handle, asleep)
        asleep = asleep.value
        stack = regs.sp - 2
        if stack < 0 or any(
            info & lib.MEM_KIND != lib.MEM_RAM for info in self._mem_info(stack, 2)
        ):
            raise ValueError(f"no RAM below SP {caller_sp:04x} for the return address")
        if stack < (self.stack_floor or 0):
            raise ValueError(f"SP {caller_sp:04x} leaves no room above the stack floor")
        self._take_log()
        if self._log_is_at_its_limit():
            stop = self._end(self._stop_here(_LOG_LIMIT, self.log_limit))
            self._expect(stop, (), f"calling {addr:04x}")

        self._library.f2mc8_poke(self._handle, stack, bytes(2), 2)
        regs.sp, regs.pc = stack, addr
        self._set_regs(regs)
        self._library.f2mc8_forget(self._handle)
        # The processor's own CALL would have pushed it, so the machine's count has it.
        self._lowest_sp = min(stack, 0xFFFF if self.lowest_sp is None else self.lowest_sp)
        self._library.f2mc8_restart_lowest_sp(self._handle)
        before = self._counts()
        stop = self._run(max_cycles, None, 0x0000, caller_sp)
        what = ""
        if stop.reason == "fetch-forbidden" and stop.pc == 0x0000:
            what = (
                f"PC got there with SP {self.reg.sp:04x} and not {caller_sp:04x}; look for a jump "
                "or call to 0000, code that runs past ffff, or an unbalanced stack"
            )
        self._expect(stop, ("pc",), f"returning from {addr:04x}", what)
        after, regs = self._counts(), self._get_regs()
        result = CallResult(
            a=regs.a,
            t=regs.t,
            ix=regs.ix,
            ep=regs.ep,
            ps=_ps(regs),
            cycles=after.cycles - before.cycles,
            cycles_with_extras=after.cycles_with_extras - before.cycles_with_extras,
            instructions=after.instructions - before.instructions,
            lowest_sp=_push(after.lowest_sp),
        )
        regs.pc = back_to
        self._set_regs(regs)
        # An interrupt has woken the program, even if its routine has left no request behind.
        if asleep and after.interrupts == before.interrupts:
            self._library.f2mc8_set_asleep(self._handle, 1)
        return result

    def _run(self, *limits, held=False, first=None):
        self._refuse_in_function()
        self._ending = None  # it stays that way if the run is interrupted
        return self._end(self._run_on(*limits, held=held, first=first))

    def _access(self, access, cycles):
        """Make one access to the bus as an instruction would. None, or the Stop if it can't be."""
        self._refuse_in_function()
        self._ending = None
        self._take_log()
        if self._log_is_at_its_limit():
            return self._end(self._stop_here(_LOG_LIMIT, self.log_limit))
        stop = lib.Stop()
        self._tell_devices()
        resets = self._counts().resets
        while True:
            self._call_planned()
            self._library.f2mc8_bus_access(self._handle, access, cycles, stop)
            if stop.reason == lib.STOP_NONE and self._counts().resets != resets:
                # It is told at once, before anything else can end the call.
                self._library.f2mc8_idle(self._handle, lib.RunArgs(until_ps=self.time_ps), stop)
            self._take_in(stop)
            if stop.reason == lib.STOP_NONE:
                return None
            if stop.reason not in (lib.STOP_LOG_FULL, lib.STOP_PIN):
                return self._end(self._stop(stop))

    def _end(self, stop):
        """Remember a bad ending, with the instruction that is there now."""
        if is_bad(stop):
            self._ending = stop, str(StopError(stop, instruction=self._instruction_at(stop)))
        return stop

    def _keep(self, stop):
        """A run's ending is given back without an error, so only a report can remind of it.

        A full log needs no reminder: nothing runs on until the caller has done something.
        """
        if self._ending and stop.reason != _LOG_LIMIT:
            text = self._ending[1]
            self._endings.setdefault((stop.reason, stop.pc, stop.addr), [text, 0])[1] += 1
            self._ending = None
        return stop

    def _run_on(self, cycles, instructions, pc=None, sp=None, until_ps=None, held=False,
                first=None):
        """Run on through a full log, watched pins and the functions of `at`. If several things
        end the run, a reset comes first, then trouble with a pin, a limit, the address, and the
        limit of the log.

        held: only let time pass, without the processor.
        """
        go = self._library.f2mc8_idle if held else self._library.f2mc8_run
        goes = held or self._started
        flags = (
            (lib.RUN_STOP_PC if pc is not None else 0)
            | (lib.RUN_STOP_SP if sp is not None else 0)
            | (lib.RUN_PAUSES if until_ps is None else 0)
            | lib.RUN_ANNOUNCES
        )
        args = lib.RunArgs(
            flags=flags,
            max_cycles=cycles or 0,
            max_instructions=instructions or 0,
            stop_pc=pc or 0,
            stop_sp=sp or 0,
        )
        if first:
            # The pair has already made exactly the first call of go().
            start, stop = first
        else:
            start, stop = self._begin_run(goes), lib.Stop()
            if start is None:
                return self._stop_here(_LOG_LIMIT, self.log_limit)
        while True:
            if first:
                first = None
            else:
                if goes:
                    self._call_planned()
                nearest = self._planned[0][0] if self._planned else None
                args.until_ps = min((t for t in (nearest, until_ps) if t is not None), default=0)
                go(self._handle, args, stop)
            self._take_in(stop)
            # A full log can hide the trouble of the same step.
            if stop.reason in (lib.STOP_LOG_FULL, lib.STOP_PIN) and self._is_in_trouble(stop):
                return self._stop(stop)
            now = self._counts()
            if stop.reason == lib.STOP_TIME:
                if until_ps is not None and now.time_ps >= until_ps:
                    return self._stop(stop)
            elif stop.reason not in (lib.STOP_LOG_FULL, lib.STOP_PIN):
                return self._stop(stop)
            # These two come before a limit, and 0 would mean no limit.
            moved = now.cycles + now.cycles_asleep - start.cycles - start.cycles_asleep
            if moved:
                args.flags |= lib.RUN_GOES_ON
            if cycles:
                if moved >= cycles:
                    stop.reason = lib.STOP_CYCLES
                    return self._stop(stop)
                args.max_cycles = cycles - moved
            if instructions:
                if now.instructions - start.instructions >= instructions:
                    stop.reason = lib.STOP_INSTRUCTIONS
                    return self._stop(stop)
                args.max_instructions = instructions - (now.instructions - start.instructions)
            if until_ps is not None and now.time_ps >= until_ps:
                stop.reason = lib.STOP_TIME
                return self._stop(stop)
            if self._log_is_at_its_limit():
                regs = self._get_regs()
                if regs.pc == pc and sp in (None, regs.sp):
                    return self._stop_here("pc")
                return self._stop_here(_LOG_LIMIT, self.log_limit)

    def _begin_run(self, goes):
        # If the last run was interrupted, its log may still be in the core. And if the log got
        # full just as that run ended, the core would take this one for its continuation, and
        # stop at a breakpoint at PC instead of passing it. A poke ends that, even one of no
        # bytes.
        self._take_log()
        self._library.f2mc8_poke(self._handle, 0, b"", 0)
        if goes and self._log_is_at_its_limit():
            return None
        start = self._counts()
        self._tell_devices()  # what an error has left undone
        return start

    def _is_in_trouble(self, stop):
        """Whether there is trouble with a pin now that the devices know of the last changes.

        A conflict isn't told before everybody has had a say at this moment, which includes the
        functions of `at` that are due. `stop` becomes what it is.
        """
        args = lib.RunArgs(until_ps=self.time_ps)
        while stop.reason in (lib.STOP_LOG_FULL, lib.STOP_PIN):
            args.flags = lib.RUN_ANNOUNCES
            if stop.reason == lib.STOP_PIN and stop.value:
                try:
                    self._call_planned()
                except Exception as error:
                    # Another function or a device may have ended a conflict just before.
                    pin = self._pin_name(stop.detail)
                    error.add_note(
                        f"there was trouble with {pin} too: if it isn't over, the next run tells"
                    )
                    raise
                args.flags = 0
            self._library.f2mc8_idle(self._handle, args, stop)
            self._take_in(stop)
        return stop.reason != lib.STOP_TIME

    def _take_in(self, stop):
        """What the C library has done, up to this stop: the log, a reset, news for devices."""
        self._take_log()
        if stop.reason in (lib.STOP_RESET, lib.STOP_NOT_STARTED, lib.STOP_TRIM_LOST):
            self._lowest_sp = None
            self._started = stop.reason == lib.STOP_RESET
        try:
            self._tell_devices()
        except Exception as error:
            if stop.reason == lib.STOP_RESET:
                error.add_note("the chip was reset in the same run")
            elif stop.reason == lib.STOP_PIN and stop.value:
                pin = self._pin_name(stop.detail)
                error.add_note(f"there is trouble with {pin} too, which the next run tells")
            raise

    def _log_is_at_its_limit(self):
        return self._log_limit is not None and len(self.log) >= self._log_limit

    def _stop_here(self, reason, detail=0):
        """The Stop for something that the C library didn't see, between two instructions."""
        pc, counts = self._get_regs().pc, self._counts()
        stop = lib.Stop(
            reason=self._reason(reason),
            detail=detail,
            pc=pc,
            cycles=counts.cycles,
            cycles_with_extras=counts.cycles_with_extras,
            time_ps=counts.time_ps,
        )
        if self._mem_info(pc, 1)[0] & lib.MEM_KIND in (lib.MEM_RAM, lib.MEM_FLASH):
            stop.opcode = self.ram.peek(pc)[0]
        return dataclasses.replace(self._stop(stop), reason=reason)

    def _allowed(self, allow):
        allow = (allow,) if isinstance(allow, str) else tuple(allow)
        for reason in allow:
            self._reason(reason)
        return allow

    def _expect(self, stop, reasons, wanted, what=""):
        if stop.reason not in reasons:
            raise StopError(stop, wanted, what, self._instruction_at(stop))
        return self._keep(stop)

    def _instruction_at(self, stop):
        """The instruction that a run stopped at, as text, or "" if it isn't all there."""
        if stop.opcode is None:
            return ""
        data = b""
        for addr, info in enumerate(self._mem_info(stop.pc, min(3, 0x10000 - stop.pc)), stop.pc):
            is_memory = info & lib.MEM_KIND in (lib.MEM_RAM, lib.MEM_FLASH)
            if not is_memory or not info & lib.MEM_WRITTEN:
                break
            data += self.ram.peek(addr)
        found = decode(data, stop.pc) if data else None
        return found.text if found and not found.is_data else ""

    def _stop(self, stop):
        reason = self._library.f2mc8_reason_name(stop.reason).decode("ascii")
        trouble = stop.reason >= lib.STOP_UNDEFINED_OPCODE
        kind = self._mem_info(stop.pc, 1)[0] & lib.MEM_KIND
        after = trouble and not stop.access and stop.reason in _ALSO_AFTER
        has_addr = trouble and stop.reason != lib.STOP_DIVIDE_BY_ZERO and not after
        has_value = stop.access == lib.WRITE or (
            stop.reason == lib.STOP_NOT_STARTED and stop.detail == lib.START_MODE
        )
        return Stop(
            reason=reason or f"reason-{stop.reason}",
            trouble=trouble,
            pc=stop.pc,
            opcode=stop.opcode if kind in (lib.MEM_RAM, lib.MEM_FLASH) else None,
            addr=stop.addr if has_addr else None,
            register=self._name(stop.addr) if has_addr else None,
            access=_ACCESS.get(stop.access),
            value=stop.value if has_value else None,
            detail=stop.detail,
            cycles=stop.cycles,
            cycles_with_extras=stop.cycles_with_extras,
            time_ps=_time(stop.time_ps),
            pin=self._pin_name(stop.detail)
            if after or stop.reason in (lib.STOP_PIN, lib.STOP_PIN_FLOATING)
            else None,
            pins=tuple(
                self._pin_name(stop.detail // 8 * 8 + bit)
                for bit in range(8)
                if stop.reason == lib.STOP_PIN_FLOATING and stop.access and stop.value >> bit & 1
            ),
        )

    # ---- Counts and settings ----

    @property
    def cycles(self) -> int:
        """Cycles by the manual's tables since the machine was made, resets included."""
        return self._counts().cycles

    @property
    def cycles_with_extras(self) -> int:
        """The same with every known extra at one cycle."""
        return self._counts().cycles_with_extras

    @property
    def cycles_asleep(self) -> int:
        """Cycles in which the program slept. The other two counts leave them out."""
        return self._counts().cycles_asleep

    @property
    def time_ps(self) -> int | None:
        """Picoseconds since the machine was made, the waits of resets included.

        None on chip "cpu", which keeps no time.
        """
        return _time(self._counts().time_ps)

    @property
    def reset_ps(self) -> int | None:
        """The exact time of the last reset itself, without the waits that follow it.

        It can be inside a cycle, if a peripheral has reset the chip. time_ps has only got past
        the waits when a run ends with "reset".
        """
        return _time(self._counts().reset_ps)

    @property
    def instructions(self) -> int:
        return self._counts().instructions

    @property
    def lowest_sp(self) -> int | None:
        """The lowest address pushed to since the last reset, or None.

        The return address that `call` puts on the stack is included.
        """
        found = [n for n in (self._lowest_sp, _push(self._counts().lowest_sp)) if n is not None]
        return min(found, default=None)

    @property
    def stack_floor(self) -> int | None:
        """A push below this address is trouble. None: no floor."""
        return self._option(lib.OPT_STACK_FLOOR) or None

    @stack_floor.setter
    def stack_floor(self, value):
        value = 0 if value is None else _address(value, "stack_floor")
        self._library.f2mc8_set_option(self._handle, lib.OPT_STACK_FLOOR, value)

    @property
    def strict(self) -> frozenset[str]:
        """The strict rules in force: docs/flash.md has them. Empty, the usual, on chip "cpu".

        Set it to True for all, False for none, or to some names, at any time.
        """
        if not self._keeps_time:
            return frozenset()
        mask = self._option(lib.OPT_STRICT)
        return frozenset(rule for n, rule in enumerate(STRICT_RULES) if mask >> n & 1)

    @strict.setter
    def strict(self, value):
        mask = _strict_mask(value)
        self._needs_time()
        self._library.f2mc8_set_option(self._handle, lib.OPT_STRICT, mask)

    def fail_flash(self, what, addr=None) -> None:
        """Make the next "program" or "erase" command fail, or with None no command after all.

        It gives up after the slowest time that it can take, sets the flags of a failure and
        waits for the reset command; the byte or the sectors are unknown, as after a power cut.
        addr: only a program of that byte, or an erase of the sector that has it. One of each
        kind can wait, also across resets, and it is part of a snapshot.
        """
        self._needs_time()
        if what is not None and what not in _FAILS:
            raise ValueError(f"what must be 'program', 'erase' or None, not {what!r}")
        if addr is not None:
            if what is None:
                raise ValueError("None takes back both, and needs no address")
            _address(addr)
        number = lib.FAIL_NONE if what is None else _FAILS[what]
        try:
            self._library.f2mc8_fail_flash(
                self._handle, number, lib.ANY_ADDRESS if addr is None else addr
            )
        except lib.LibraryError as error:
            if error.code != lib.E_MEMORY:
                raise ValueError(f"{self.chip} has no flash that a program writes") from None
            raise ValueError(f"{addr:04x} isn't flash on {self.chip}") from None

    def note(self, reason) -> None:
        """Count this kind of trouble from now on instead of stopping."""
        try:
            self._library.f2mc8_set_policy(self._handle, self._reason(reason), lib.POLICY_NOTE)
        except lib.LibraryError:
            raise ValueError(f"{reason} can't be passed over") from None
        self._policies[reason] = "counted"

    def stop_on(self, reason) -> None:
        """Stop at this kind of trouble from now on.

        By default all but "unbuilt-read" and "flash-unknown" do.
        """
        number = self._reason(reason)
        if number < lib.STOP_UNDEFINED_OPCODE:
            raise ValueError(f"{reason} isn't trouble, so it can't be set")
        self._library.f2mc8_set_policy(self._handle, number, lib.POLICY_STOP)
        self._policies[reason] = "stops"

    @property
    def notes(self) -> dict[str, int]:
        """How often each kind of trouble was counted and passed over."""
        counts = {}
        for name, number in self._reasons.items():
            if number >= lib.STOP_UNDEFINED_OPCODE:
                count = ctypes.c_uint64()
                self._library.f2mc8_note_count(self._handle, number, count)
                if count.value:
                    counts[name] = count.value
        return counts

    @property
    def assumed(self) -> dict[int, int]:
        """How often each point of docs/assumptions.md was relied on since the machine was made.

        The keys are their numbers. Points that weren't are left out. So is 14, which nothing
        counts: every cycles_with_extras rests on it.

        An instruction counts once for a point, however often it relies on it. Only 26 counts each
        edge or sample that a closed input hides.
        """
        counts = {}
        for number in ASSUMPTIONS:
            count = ctypes.c_uint64()
            self._library.f2mc8_assumed_count(self._handle, number, count)
            if count.value:
                counts[number] = count.value
        return counts

    def report(self) -> Report:
        """What everything so far rests on, and whether something unusual happened."""
        assumed, counts = self.assumed, self._counts()
        endings = {place: tuple(ending) for place, ending in self._endings.items()}
        if self._ending:
            stop, text = self._ending
            place = stop.reason, stop.pc, stop.addr
            text, count = endings.get(place, (text, 0))
            endings[place] = text, count + 1
        return Report(
            chip=self.chip,
            settings=self._settings(),
            cycles=counts.cycles,
            cycles_with_extras=counts.cycles_with_extras,
            instructions=counts.instructions,
            cycles_asleep=counts.cycles_asleep,
            time_ps=_time(counts.time_ps),
            lowest_sp=self.lowest_sp,
            assumed=assumed,
            unusual=find_unusual(assumed, self.notes, endings.values(), self._wrong_mode),
        )

    def _settings(self):
        floor, limit = self.stack_floor, self.log_limit
        found = [
            f"seed {self._seed}",
            "no stack floor" if floor is None else f"stack floor {floor:04x}",
            "no log limit" if limit is None else f"log limit {limit:,} entries",
        ]
        if self._keeps_time:
            count = "extras" if self._option(lib.OPT_TIME_FROM) else "table"
            found += [
                f"time from {count}",
                f"main CR clock {self._option(lib.OPT_MAIN_CR_HZ):,} Hz",
                f"sub-CR clock {self._option(lib.OPT_SUB_CR_HZ):,} Hz",
            ]
            if self.chip != "test":
                crystal = self._option(lib.OPT_CRYSTAL_HZ)
                found += [
                    f"crystal {crystal:,} Hz" if crystal else "no crystal",
                    f"trim steps {self._option(lib.OPT_COARSE_STEP_HZ):,} Hz "
                    f"and {self._option(lib.OPT_FINE_STEP_HZ):,} Hz",
                    self._watchdog(),
                    f"{_FLASH_TIMES[self._option(lib.OPT_FLASH_TIME)]} times for flash",
                    f"flash cut while it is written: {self._unknown_flash()}",
                ]
                if self.strict:
                    rules = [rule for rule in STRICT_RULES if rule in self.strict]
                    found.append(f"strict: {', '.join(rules)}")
                if self._filled_trim:
                    found.append(
                        "main CR trim filled in, as the image has no bytes at ffbc and ffbd"
                    )
                if self.ram.peek(_PROTECTION) == b"\x01":
                    found.append("flash protected by 01 at fffc")
        found += [f"{reason} {policy}" for reason, policy in self._policies.items()]
        for addr, reads in self._logged.items():
            gives = "" if reads is None else f", reads give {reads:02x}"
            found.append(f"writes to {self._name(addr) or f'{addr:04x}'} logged{gives}")
        if self.chip not in _TESTED:
            found.append("this member of the series is untested")
        return tuple(found)

    def _unknown_flash(self):
        return UNKNOWN[self._option(lib.OPT_UNKNOWN_FLASH)]

    def _watchdog(self):
        """Which watchdog the two bytes in flash choose, MN702-00009 p. 588."""
        known = lib.MEM_WRITTEN | lib.MEM_ERASED
        if not any(info & known for info in self._mem_info(_WATCHDOG_ID, 2)):
            return "no hardware watchdog, as the image has no bytes at ffbe and ffbf"
        chosen = self.ram.peek(_WATCHDOG_ID, 2)
        if chosen == b"\xa5\x96":
            return "watchdog started by software (a596 at ffbe)"
        sleeps = ", not in sleep" if chosen == b"\xa5\x97" else ""
        return f"watchdog started by hardware{sleeps} ({chosen.hex()} at ffbe)"

    # ---- The log ----

    @property
    def log_limit(self) -> int | None:
        """A run ends with "log-limit" once `log` has this many entries. None: no limit.

        That keeps a long run from filling the computer's memory: an entry takes about 225
        bytes. Nothing is dropped. The limit is looked at when the C library's own log of 4,096
        entries is full, so `log` can get longer than this by about as much. Until it is cleared
        or the limit is raised, further runs end at once; then the program goes on from there.
        """
        return self._log_limit

    @log_limit.setter
    def log_limit(self, value):
        if value is not None and not _is_count(value):
            raise ValueError(f"log_limit must be at least 1, or None, not {value!r}")
        self._log_limit = value

    def log_register(self, addr, *, reads=None) -> None:
        """Log every write to the register at addr.

        If this version doesn't model the register, writes are then allowed, and reads give
        `reads`. Without `reads`, reading it is treated as before.
        """
        _address(addr)
        if reads is not None and (type(reads) is not int or not 0 <= reads <= 0xFF):
            raise ValueError(f"reads must be 0 to 255, not {reads!r}")
        value = lib.READS_STOP if reads is None else reads
        try:
            self._library.f2mc8_log_register(self._handle, addr, value)
        except lib.LibraryError as error:
            if error.code == lib.E_MEMORY:
                raise ValueError(f"{self.chip} has no register at {addr:04x}") from None
            if error.code == lib.E_ARG:
                name = self._name(addr) or f"{addr:04x}"
                raise ValueError(f"{name} is modelled, so reads can't be given") from None
            raise
        self._logged[addr] = reads

    def record_flash(self) -> None:
        """Log what becomes of each command to program or erase flash, as a FlashEvent."""
        self._needs_time()
        self._library.f2mc8_log_flash(self._handle, 1)

    # ---- Pins ----

    def pin(self, name) -> Pin:
        """One pin of the chip, such as "P05", to connect something to it or to look at it."""
        return Pin(self, self._pin_number(name), name)

    def wire(self, name, other) -> None:
        """Connect two pins on the board. From then on they have one level."""
        first, second = self._pin_number(name), self._pin_number(other)
        if first == second:
            raise ValueError(f"a wire needs two pins, not {name} twice")
        self._library.f2mc8_pin_wire(self._handle, first, second)

    def record_pins(self, *names) -> None:
        """Log every change in what the chip drives on these pins, such as "P05"."""
        for number in [self._pin_number(name) for name in names]:
            self._library.f2mc8_pin_record(self._handle, number, 1)

    def attach(self, device, *names, recorded=()) -> None:
        """Tell a device of every change in what the chip drives on these pins.

        `device.on_pin(machine, change)` gets a PinChange, before the instruction after the one
        in which it came about. It can do anything with the machine but run or reset it, and
        what it does to a pin is there for that next instruction. Several devices are told in
        the order in which they were attached. The changes are in `log` too.

        Changes of the pins in `recorded` don't interrupt the run. `device.on_pins(machine,
        changes)` gets lists of them, the last one when the run ends.

        docs/board.md has more, also on what a device needs for `snapshot`; `Device` is a base
        class that has it.
        """
        kind = type(device).__name__
        if isinstance(recorded, str):
            raise TypeError(f"recorded takes several names, such as ({recorded!r},)")
        recorded = tuple(recorded)
        if (names or not recorded) and not callable(getattr(device, "on_pin", None)):
            raise TypeError(f"{kind} has no method on_pin")
        if recorded and not callable(getattr(device, "on_pins", None)):
            raise TypeError(f"{kind} has no method on_pins, which recorded pins need")
        if any(device is other for other, _, _ in self._attached):
            raise ValueError(f"this {kind} is attached already")
        numbers = [self._pin_number(name) for name in (*names, *recorded)]
        for name in names:
            if name in recorded:
                raise ValueError(f"{name} can't be both watched and recorded by one device")
        for number in numbers[: len(names)]:
            self._library.f2mc8_pin_watch(self._handle, number, 1)
        for number in numbers[len(names) :]:
            self._library.f2mc8_pin_record(self._handle, number, 1)
        self._attached.append((device, tuple(names), recorded))

    def serial(self, name) -> Serial:
        """One of the chip's serial ports, "lin" or "sio", with bytes instead of levels.

        The first call for a port connects the other side: it holds the chip's input high, as a
        line at rest is, and begins to record the output. So make it before the program sets the
        port up, and before the first snapshot. docs/serial.md has more.
        """
        if type(name) is not str or name not in PORTS:
            raise ValueError(_no_port(name))
        for device, _, _ in self._attached:
            if isinstance(device, Line) and device.port == name:
                return Serial(self, device)
        line = Line(name)
        line.attach(self)
        return Serial(self, line)

    def _pin_number(self, name):
        number = ctypes.c_uint32()
        if type(name) is str and self._keeps_time:
            try:
                self._library.f2mc8_pin_find(self._handle, _c_name(name), number)
                return number.value
            except lib.LibraryError as error:
                if error.code != lib.E_ARG:
                    raise
        raise ValueError(f"{self.chip} has no port pin {name!r}")

    def _pin_name(self, number):
        if number not in self._pin_names:
            name = self._library.f2mc8_pin_name(self._handle, number).decode("ascii")
            self._pin_names[number] = name
        return self._pin_names[number]

    # ---- Snapshots ----

    def snapshot(self) -> Snapshot:
        """Keep everything about this machine as it is now, to go back to it with `restore`.

        That includes the log, all counts and settings, and what waits for its time. Each
        attached device adds what its `save()` returns, of which a deep copy is made. One that
        has nothing to keep says so with an attribute `stateless = True`.
        """
        self._refuse_in_function()
        for device, _, _ in self._attached:
            if not _is_stateless(device) and not (
                callable(getattr(device, "save", None)) and callable(getattr(device, "load", None))
            ):
                name = type(device).__name__
                raise TypeError(f"{name} needs save and load, or stateless = True, for a snapshot")
        self._take_log()
        core = ctypes.create_string_buffer(self._library.f2mc8_snapshot_size())
        self._library.f2mc8_snapshot(self._handle, core, len(core))
        return Snapshot(
            chip=self.chip,
            core=core.raw,
            attached=self._attachments(),
            saved=tuple(
                None if _is_stateless(device) else copy.deepcopy(device.save())
                for device, _, _ in self._attached
            ),
            log=tuple(self.log),
            state=self._own_state(),
        )

    def restore(self, snapshot) -> None:
        """Go back to a snapshot of this machine, or make this one the same as another was.

        The same chip and devices of the same classes, on the same pins and in the same order,
        have to be there; those attached to this machine since its snapshot are taken off. Another
        machine can't take over functions given to `at`. ValueError says what doesn't fit, and
        nothing has changed then. Each device gets what it saved with `load(state)`, at the very
        end; if one raises an error, it and those after it are as they were before.
        """
        self._refuse_in_function()
        if not isinstance(snapshot, Snapshot):
            raise TypeError(f"restore needs a Snapshot, not {type(snapshot).__name__}")
        if snapshot.chip != self.chip:
            raise ValueError(f"the snapshot is of {snapshot.chip}, not of {self.chip}")
        state, attached = snapshot.state, self._attachments()
        is_own = state["_maker"]() is self
        if snapshot.attached != (attached[: len(snapshot.attached)] if is_own else attached):
            raise ValueError("other devices were attached when the snapshot was made")
        if state["_planned"] and not is_own:
            raise ValueError("functions given to `at` wait in the snapshot, for another machine")
        try:
            self._library.f2mc8_restore(self._handle, snapshot.core, len(snapshot.core))
        except lib.LibraryError as error:
            raise ValueError(f"the snapshot is damaged, or of another library: {error}") from None
        # What the core has handed over but not everyone has got belongs to the time before.
        self._taken.value = 0
        self._records = None
        del self._attached[len(snapshot.attached):]
        self.log[:] = snapshot.log
        devices = [device for device, _, _ in self._attached]
        for name in _OWN_STATE:
            setattr(self, name, copy.copy(state[name]))
        self._endings = {place: list(ending) for place, ending in state["_endings"].items()}
        self._untold = collections.deque((devices[n], change) for n, change in state["_untold"])
        for device, saved in zip(devices, snapshot.saved, strict=True):
            if not _is_stateless(device):
                device.load(copy.deepcopy(saved))

    def _attachments(self):
        return tuple((type(device), *names) for device, *names in self._attached)

    def _own_state(self):
        places = {id(device): n for n, (device, _, _) in enumerate(self._attached)}
        return {
            **{name: copy.copy(getattr(self, name)) for name in _OWN_STATE},
            "_endings": {place: tuple(ending) for place, ending in self._endings.items()},
            "_untold": tuple((places[id(device)], change) for device, change in self._untold),
            "_maker": weakref.ref(self),
        }

    # ---- Taking the log ----

    def _take_log(self):
        """Move the core's log to the end of self.log.

        A KeyboardInterrupt may come between any two steps here. Whatever was left undone is
        done by the next call, before anything else: nothing is lost, and nothing comes twice.
        """
        if self.chip == "cpu":
            return
        while True:
            if self._records is None:
                if self._taken.value == 0:
                    size = ctypes.sizeof(lib.LogEntry)
                    self._library.f2mc8_log_take(
                        self._handle, self._entries, size, _LOG_ROOM, self._taken
                    )
                if self._taken.value == 0:
                    return
                records = [self._record(e) for e in self._entries[: self._taken.value]]
                self._records = iter(records), iter(self._news(records))
            # Two steps in C: each leaves its iterator either untouched or used up.
            self.log.extend(self._records[0])
            self._untold.extend(self._records[1])
            self._taken.value = 0
            self._records = None

    def _news(self, records):
        """What devices have to be told of these records."""
        return [
            (device, record)
            for record in records
            if type(record) is PinChange
            for device, names, recorded in self._attached
            if record.pin in names or record.pin in recorded
        ]

    def _record(self, entry):
        stamps = (entry.cycles, entry.cycles_with_extras, _time(entry.time_ps), entry.pc)
        if entry.kind == lib.LOG_PIN:
            level = None if entry.value == lib.RELEASED else entry.value
            return PinChange(*stamps, self._pin_name(entry.id), level)
        if entry.kind == lib.LOG_FLASH:
            what = _FLASH_EVENTS[entry.id]
            if entry.addr:
                return FlashEvent(*stamps, what, entry.addr, entry.value, ())
            sectors = tuple(name for n, name in enumerate(_SECTORS) if entry.value >> n & 1)
            return FlashEvent(*stamps, what, None, None, sectors)
        return RegisterWrite(*stamps, entry.addr, self._name(entry.addr), entry.value)

    # ---- Below ----

    def _option(self, number):
        value = ctypes.c_int64()
        self._library.f2mc8_get_option(self._handle, number, value)
        return value.value

    def _set_clock(self, name, number, value):
        """Set an option that has to be set before the first reset. None: leave it."""
        if value is None:
            return
        self._needs_time()
        if type(value) is not int:
            raise ValueError(f"{name} must be a whole number, not {value!r}")
        try:
            self._library.f2mc8_set_option(self._handle, number, value)
        except (lib.LibraryError, ctypes.ArgumentError):
            raise ValueError(f"{name} can't be {value!r}") from None

    def _get_regs(self):
        regs = lib.Regs()
        self._library.f2mc8_get_regs(self._handle, regs)
        return regs

    def _set_regs(self, regs):
        self._library.f2mc8_set_regs(self._handle, regs)
        self._started = True

    def _counts(self):
        counts = lib.Counts()
        self._library.f2mc8_get_counts(self._handle, counts)
        return counts

    def _mem_info(self, addr, n):
        info = ctypes.create_string_buffer(n)
        self._library.f2mc8_mem_info(self._handle, addr, info, n)
        return info.raw

    def _check_kinds(self, start, count, kinds, done):
        for addr, info in enumerate(self._mem_info(start, count), start):
            kind = info & lib.MEM_KIND
            if kind in kinds or addr == _BANK_POINTERS:
                continue
            if kind == lib.MEM_IO:
                raise ValueError(
                    f"{self._name(addr)} ({addr:04x}) is a register: log_register shows its writes"
                )
            what = "flash: use load" if kind == lib.MEM_FLASH else f"nothing on {self.chip}"
            raise ValueError(f"{addr:04x} can't be {done}: it is {what}")

    def _name(self, addr):
        if addr not in self._names:
            name = self._library.f2mc8_register_name(self._handle, addr).decode("ascii")
            self._names[addr] = name or None
        return self._names[addr]

    def _reason(self, name):
        if name not in self._reasons:
            raise ValueError(f"there is no stop reason {name!r}")
        return self._reasons[name]


def _c_name(name):
    """The name for C, where a null byte would cut it short. No name is empty, so "" fits none."""
    return b"" if "\0" in str(name) else str(name).encode()


def _push(lowest_sp):
    return None if lowest_sp > 0xFFFF else lowest_sp


def _time(time_ps):
    return None if time_ps == lib.NO_TIME else time_ps
