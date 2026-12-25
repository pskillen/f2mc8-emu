"""Software emulator for the F2MC-8FX MB95630H series of microcontrollers."""

from ._library import LibraryError, library_path, library_version, load
from .board import Device, Pin
from .images import ImageError
from .machine import (
    CallResult,
    Machine,
    Memory,
    PinChange,
    Registers,
    RegisterWrite,
    Snapshot,
    Stop,
    StopError,
    UnwrittenError,
)
from .report import Report, Unusual

__all__ = [
    "CallResult",
    "Device",
    "ImageError",
    "LibraryError",
    "Machine",
    "Memory",
    "Pin",
    "PinChange",
    "RegisterWrite",
    "Registers",
    "Report",
    "Snapshot",
    "Stop",
    "StopError",
    "Unusual",
    "UnwrittenError",
    "library_path",
    "library_version",
]

# A library that is missing or doesn't fit is reported here, not at the first call.
load()
