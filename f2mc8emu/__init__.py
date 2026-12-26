"""Software emulator for the F2MC-8FX MB95630H series of microcontrollers."""

from ._library import LibraryError, library_path, library_version, load
from .board import Device, Pin
from .images import ImageError
from .machine import (
    CallResult,
    FlashEvent,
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
from .serial import (
    Answer,
    BadParity,
    BadStop,
    Break,
    Cut,
    Decoder,
    Expect,
    Format,
    Gap,
    Pause,
    Peer,
    Rate,
    Received,
    Send,
    Serial,
    SerialError,
)

__all__ = [
    "Answer",
    "BadParity",
    "BadStop",
    "Break",
    "CallResult",
    "Cut",
    "Decoder",
    "Device",
    "Expect",
    "FlashEvent",
    "Format",
    "Gap",
    "ImageError",
    "LibraryError",
    "Machine",
    "Memory",
    "Pause",
    "Peer",
    "Pin",
    "PinChange",
    "Rate",
    "Received",
    "RegisterWrite",
    "Registers",
    "Report",
    "Send",
    "Serial",
    "SerialError",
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
