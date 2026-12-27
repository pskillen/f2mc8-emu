"""Finds and loads the C library, and declares its functions and structs."""

import ctypes
import functools
import os
from ctypes import POINTER, c_char_p, c_int, c_int64, c_size_t, c_uint8, c_uint16, c_uint32, c_uint64
from pathlib import Path

API = 1

OK = 0
E_ARG = -1
E_MEMORY = -2
E_UNSUPPORTED = -3
E_NOMEM = -4
E_FULL = -5

NO_REQUEST = 0xFFFFFFFF
NO_TIME = 2**64 - 1

STOP_NONE = 0
STOP_CYCLES = 1
STOP_INSTRUCTIONS = 2
STOP_PC = 3
STOP_LOG_FULL = 4
STOP_NOT_STARTED = 5
STOP_TIME = 6
STOP_RESET = 7
STOP_ASLEEP = 8
STOP_PIN = 9
STOP_UNDEFINED_OPCODE = 32
STOP_DIVIDE_BY_ZERO = 33
STOP_FETCH_UNWRITTEN = 34
STOP_FETCH_FORBIDDEN = 35
STOP_READ_UNWRITTEN = 36
STOP_NO_MEMORY = 37
STOP_UNBUILT = 38
STOP_UNBUILT_READ = 39
STOP_UNBUILT_MODE = 40
STOP_RESERVED_SETTING = 41
STOP_STACK_FLOOR = 42
STOP_PIN_CONFLICT = 43
STOP_PIN_FLOATING = 44
STOP_FLASH_UNKNOWN = 45
STOP_FLASH_BUSY = 46
STOP_FLASH_IGNORED = 47
STOP_FLASH_COMMAND = 48
STOP_TRIM_LOST = 49
STOP_STRICT = 50
START_MODE = 1

POLICY_STOP = 0
POLICY_NOTE = 1

OPT_STACK_FLOOR = 1
OPT_TIME_FROM = 2
TIME_TABLE = 0
TIME_EXTRAS = 1
OPT_MAIN_CR_HZ = 3
OPT_SUB_CR_HZ = 4
OPT_CRYSTAL_HZ = 5
OPT_COARSE_STEP_HZ = 6
OPT_FINE_STEP_HZ = 7
OPT_UNKNOWN_FLASH = 8
OPT_FLASH_TIME = 9
OPT_FACTORY_TRIM = 10
OPT_STRICT = 11
FAIL_NONE, FAIL_PROGRAM, FAIL_ERASE = 0, 1, 2
ANY_ADDRESS = 0x10000

RESET_POWER_ON = 0
RESET_PIN = 1
RESET_WATCHDOG = 2
RESET_SOFTWARE = 3
RESET_LOW_VOLTAGE = 4

RUN_STOP_PC = 1
RUN_STOP_SP = 2
RUN_GOES_ON = 4
RUN_PAUSES = 8
RUN_ANNOUNCES = 16

READ = 1
WRITE = 2
FETCH = 3

MEM_KIND = 0x07
MEM_NONE = 0
MEM_IO = 1
MEM_RAM = 2
MEM_FLASH = 3
MEM_WRITTEN = 0x08
MEM_RUN = 0x10
MEM_UNKNOWN = 0x20
MEM_ERASED = 0x40

LOG_REGISTER = 1
LOG_PIN = 2
LOG_FLASH = 3
FLASH_PROGRAMS = 1
FLASH_PROGRAMMED = 2
FLASH_GAVE_UP = 3
FLASH_ERASES = 4
FLASH_ERASED = 5
FLASH_CUT = 6
READS_STOP = -1

LOW = 0
HIGH = 1
RELEASED = 2
FLOATING = 3
CONFLICT = 4

STEP_STOPPED = 0
STEP_INSTRUCTION = 1
STEP_INTERRUPT = 2
STEP_RESET = 3
STEP_SLEPT = 4

DO_NEXT = 0
DO_INSTRUCTION = 1
DO_INTERRUPT = 2


class LibraryError(Exception):
    """The C library refused a call, or doesn't fit this package."""

    code = None  # what the refused call returned


class _Sized(ctypes.Structure):
    """A struct that starts with its own size."""

    def __init__(self, **values):
        super().__init__(size=ctypes.sizeof(type(self)), **values)


class Regs(_Sized):
    _fields_ = [
        ("size", c_uint32),
        *((name, c_uint16) for name in ("a", "t", "ix", "ep", "sp", "pc")),
        *((name, c_uint8) for name in ("rp", "dp", "h", "i", "il", "n", "z", "v", "c")),
        ("reserved", c_uint8 * 3),
    ]


class Counts(_Sized):
    _fields_ = [
        ("size", c_uint32),
        ("lowest_sp", c_uint32),
        ("cycles", c_uint64),
        ("cycles_with_extras", c_uint64),
        ("instructions", c_uint64),
        ("interrupts", c_uint64),
        ("resets", c_uint64),
        ("time_ps", c_uint64),
        ("cycles_asleep", c_uint64),
        ("reset_ps", c_uint64),
    ]


class RunArgs(_Sized):
    _fields_ = [
        ("size", c_uint32),
        ("flags", c_uint32),
        ("max_cycles", c_uint64),
        ("max_instructions", c_uint64),
        ("stop_pc", c_uint16),
        ("stop_sp", c_uint16),
        ("reserved", c_uint32),
        ("until_ps", c_uint64),
    ]


class Stop(_Sized):
    _fields_ = [
        ("size", c_uint32),
        ("reason", c_uint32),
        ("detail", c_uint32),
        ("pc", c_uint16),
        ("addr", c_uint16),
        ("opcode", c_uint8),
        ("access", c_uint8),
        ("value", c_uint8),
        ("reserved", c_uint8 * 5),
        ("cycles", c_uint64),
        ("cycles_with_extras", c_uint64),
        ("time_ps", c_uint64),
    ]


class Access(ctypes.Structure):
    _fields_ = [
        ("addr", c_uint16),
        ("value", c_uint8),
        ("kind", c_uint8),
        ("rmw", c_uint8),
        ("reserved", c_uint8 * 3),
    ]


class StepInfo(_Sized):
    _fields_ = [
        ("size", c_uint32),
        ("kind", c_uint32),
        ("request", c_uint32),
        ("cycles", c_uint32),
        ("extras", c_uint32),
        ("opcode", c_uint8),
        ("length", c_uint8),
        ("bus_count", c_uint8),
        ("reserved", c_uint8),
        ("bus", Access * 8),
        ("assumed", c_uint64 * 2),
    ]


class LogEntry(ctypes.Structure):
    _fields_ = [
        ("kind", c_uint32),
        ("id", c_uint32),
        ("cycles", c_uint64),
        ("cycles_with_extras", c_uint64),
        ("time_ps", c_uint64),
        ("pc", c_uint16),
        ("addr", c_uint16),
        ("value", c_uint32),
    ]


# The numbers that f2mc8_sizeof knows these structs by.
_STRUCTS = {1: Regs, 2: Counts, 3: RunArgs, 4: Stop, 5: Access, 6: StepInfo, 7: LogEntry}

_Machine = ctypes.c_void_p


def _check(result, function, _arguments):
    if result != OK:
        reason = {
            E_ARG: "bad argument",
            E_MEMORY: "no such memory",
            E_UNSUPPORTED: "not supported",
            E_NOMEM: "out of memory",
            E_FULL: "no place left",
        }.get(result, f"error {result}")
        error = LibraryError(f"{function.__name__}: {reason}")
        error.code = result
        raise error
    return result


_CHECKED = {
    "f2mc8_create": (c_char_p, c_uint64, POINTER(_Machine)),
    "f2mc8_set_option": (_Machine, c_uint32, c_int64),
    "f2mc8_get_option": (_Machine, c_uint32, POINTER(c_int64)),
    "f2mc8_get_regs": (_Machine, POINTER(Regs)),
    "f2mc8_set_regs": (_Machine, POINTER(Regs)),
    "f2mc8_get_asleep": (_Machine, POINTER(c_uint32)),
    "f2mc8_set_asleep": (_Machine, c_uint32),
    "f2mc8_forget": (_Machine,),
    "f2mc8_get_counts": (_Machine, POINTER(Counts)),
    "f2mc8_restart_lowest_sp": (_Machine,),
    "f2mc8_load": (_Machine, c_uint32, c_char_p, c_size_t),
    "f2mc8_peek": (_Machine, c_uint32, ctypes.c_void_p, c_size_t),
    "f2mc8_poke": (_Machine, c_uint32, c_char_p, c_size_t),
    "f2mc8_mem_info": (_Machine, c_uint32, ctypes.c_void_p, c_size_t),
    "f2mc8_set_policy": (_Machine, c_uint32, c_uint32),
    "f2mc8_note_count": (_Machine, c_uint32, POINTER(c_uint64)),
    "f2mc8_assumed_count": (_Machine, c_uint32, POINTER(c_uint64)),
    "f2mc8_run": (_Machine, POINTER(RunArgs), POINTER(Stop)),
    "f2mc8_step": (_Machine, c_uint32, c_uint32, POINTER(StepInfo), POINTER(Stop)),
    "f2mc8_reset": (_Machine, c_uint32, POINTER(StepInfo), POINTER(Stop)),
    "f2mc8_irq_due": (_Machine, POINTER(c_uint32)),
    "f2mc8_set_irq": (_Machine, c_uint32, c_uint8 * 24),
    "f2mc8_log_register": (_Machine, c_uint32, ctypes.c_int32),
    "f2mc8_unlog_register": (_Machine, c_uint32),
    "f2mc8_log_flash": (_Machine, c_uint32),
    "f2mc8_fail_flash": (_Machine, c_uint32, c_uint32),
    "f2mc8_log_take": (_Machine, POINTER(LogEntry), c_size_t, c_size_t, POINTER(c_size_t)),
    "f2mc8_pin_find": (_Machine, c_char_p, POINTER(c_uint32)),
    "f2mc8_pin_output": (_Machine, c_uint32, POINTER(c_uint32)),
    "f2mc8_pin_level": (_Machine, c_uint32, POINTER(c_uint32)),
    "f2mc8_pin_cancel": (_Machine, c_uint32),
    "f2mc8_pin_drive": (_Machine, c_uint32, c_uint32, c_uint64),
    "f2mc8_pin_pull": (_Machine, c_uint32, c_uint32, c_uint64),
    "f2mc8_pin_wire": (_Machine, c_uint32, c_uint32),
    "f2mc8_pin_record": (_Machine, c_uint32, c_uint32),
    "f2mc8_pin_watch": (_Machine, c_uint32, c_uint32),
    "f2mc8_bus_access": (_Machine, POINTER(Access), c_uint32, POINTER(Stop)),
    "f2mc8_idle": (_Machine, POINTER(RunArgs), POINTER(Stop)),
    "f2mc8_get_requests": (_Machine, POINTER(c_uint32)),
    "f2mc8_snapshot": (_Machine, ctypes.c_void_p, c_size_t),
    "f2mc8_restore": (_Machine, c_char_p, c_size_t),
}
_PLAIN = {
    "f2mc8_version": (c_char_p,),
    "f2mc8_api": (c_uint32,),
    "f2mc8_fault": (c_uint32,),
    "f2mc8_sizeof": (c_size_t, c_uint32),
    "f2mc8_destroy": (None, _Machine),
    "f2mc8_memory": (ctypes.c_void_p, _Machine),
    "f2mc8_reason_name": (c_char_p, c_uint32),
    "f2mc8_register_name": (c_char_p, _Machine, c_uint32),
    "f2mc8_pin_name": (c_char_p, _Machine, c_uint32),
    "f2mc8_snapshot_size": (c_size_t,),
}


def library_path() -> Path:
    """Return the library's path: F2MC8_LIBRARY if set, else the checkout's build."""
    override = os.environ.get("F2MC8_LIBRARY")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent / "build" / "libf2mc8.so"


def check_layout(library) -> None:
    """Raise LibraryError unless the library was built for this binding."""
    if library.f2mc8_api() != API:
        raise LibraryError(
            f"the library has interface {library.f2mc8_api()}, this package needs {API}"
        )
    for number, struct in _STRUCTS.items():
        theirs = library.f2mc8_sizeof(number)
        if theirs != ctypes.sizeof(struct):
            raise LibraryError(
                f"{struct.__name__} has {theirs} bytes in the library, "
                f"{ctypes.sizeof(struct)} in this package"
            )


@functools.cache
def load() -> ctypes.CDLL:
    """Load the library once, declare its functions and check that it fits."""
    path = library_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found: run make, or set F2MC8_LIBRARY to the library's path"
        )
    library = ctypes.CDLL(str(path))
    try:
        for name, arguments in _CHECKED.items():
            function = getattr(library, name)
            function.argtypes = arguments
            function.restype = c_int
            function.errcheck = _check
        for name, (result, *arguments) in _PLAIN.items():
            function = getattr(library, name)
            function.argtypes = arguments
            function.restype = result
    except AttributeError as error:
        raise LibraryError(f"{path} is another version of the library: {error}") from error
    check_layout(library)
    # Older libraries with the same interface still work without this shortcut.
    if hasattr(library, "f2mc8_pair_step"):
        library.f2mc8_pair_step.argtypes = (_Machine, c_uint64, POINTER(Counts), POINTER(Stop))
        library.f2mc8_pair_step.restype = c_int
    return library


def library_version() -> str:
    """Return the version the C library reports."""
    return load().f2mc8_version().decode("ascii")
