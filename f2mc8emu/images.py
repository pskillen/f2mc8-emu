"""Reads firmware images: Intel HEX, plain binary, bytes, or bytes by address."""

import os
import re
from pathlib import Path

_UPPER_SHIFTS = {2: 4, 4: 16}  # record type: how far its value is shifted
IN_PIECES = (
    "; an image for flash with a gap in it has to be loaded in pieces, {address: bytes}, "
    "or from a .hex file"
)
_RECORD = re.compile(rb":(?:[0-9A-Fa-f]{2}){5,}")


class ImageError(ValueError):
    """An image that can't be used, and why."""


def read_image(image, base=None) -> dict[int, bytes]:
    """Return the image as {address: bytes}, without overlaps."""
    if isinstance(image, dict):
        if base is not None:
            raise ImageError("base is only for a .bin file or bytes: a dict has its own addresses")
        for address, data in image.items():
            if type(address) is not int or not isinstance(data, (bytes, bytearray, memoryview)):
                raise ImageError("a dict image must be {address: bytes}")
        return _checked({address: bytes(data) for address, data in image.items()})
    if isinstance(image, (bytes, bytearray, memoryview)):
        return _checked({_base(base, "an image of bytes"): bytes(image)}, hint=IN_PIECES)
    if isinstance(image, (str, os.PathLike)):
        path = Path(image)
        kind = path.suffix.lower()
        if kind == ".hex":
            if base is not None:
                raise ImageError(f"{path}: base is only for a .bin file: a .hex file has addresses")
            return _checked(parse_hex(path.read_bytes(), str(path)), f"{path}: ")
        if kind == ".bin":
            pieces = {_base(base, f"{path}: a .bin file"): path.read_bytes()}
            return _checked(pieces, f"{path}: ", IN_PIECES)
        raise ImageError(f"{path}: an image file must end in .hex or .bin")
    raise ImageError(f"an image is a path, bytes or a dict, not {type(image).__name__}")


def _base(base, what):
    if base is None:
        raise ImageError(f"{what} needs base=, the address of its first byte")
    if type(base) is not int:
        raise ImageError(f"base must be a whole number, not {base!r}")
    return base


def _checked(pieces, where="", hint=""):
    pieces = {address: data for address, data in sorted(pieces.items()) if data}
    if not pieces:
        raise ImageError(f"{where}the image is empty")
    end = 0
    for address, data in pieces.items():
        if address < 0 or address + len(data) > 0x10000:
            raise ImageError(
                f"{where}{len(data)} bytes at {address:#06x} don't fit the 64 KB address space"
                f"{hint}"
            )
        if address < end:
            raise ImageError(f"{where}address {address:#06x} is given twice")
        end = address + len(data)
    return pieces


def parse_hex(text: bytes, name: str = "Intel HEX") -> dict[int, bytes]:
    """Parse Intel HEX.

    Data (type 00) and the end record (01) count. An upper address (02, 04) of 0 and a start
    address (03, 05) are accepted and change nothing: the memory has 64 KB, and the chip starts
    at its reset vector. An upper address other than 0 is refused.
    """
    memory = {}
    ended = False
    for number, line in enumerate(text.rstrip().splitlines(), 1):
        where = f"{name} line {number}"
        line = line.rstrip()
        if ended:
            raise ImageError(f"{where}: there is more after the end record")
        if not _RECORD.fullmatch(line):
            raise ImageError(f"{where}: not an Intel HEX record")
        record = bytes.fromhex(line[1:].decode("ascii"))
        length, address, kind, data = record[0], record[1] << 8 | record[2], record[3], record[4:-1]
        if length != len(data):
            raise ImageError(f"{where}: says {length} data bytes, has {len(data)}")
        if sum(record) & 0xFF:
            wanted = -sum(record[:-1]) & 0xFF
            raise ImageError(f"{where}: checksum is {record[-1]:02x}, should be {wanted:02x}")
        if kind > 5:
            raise ImageError(f"{where}: there is no record type {kind:02x}")
        if kind > 1:
            _check_extra_record(where, address, kind, data)
            continue
        if kind == 1:
            if data:
                raise ImageError(f"{where}: an end record with data")
            ended = True
        for at, byte in enumerate(data, address):
            if at > 0xFFFF:
                raise ImageError(f"{where}: runs past address 0xffff")
            if at in memory:
                raise ImageError(f"{where}: address {at:#06x} is given twice")
            memory[at] = byte
    if not ended:
        raise ImageError(f"{name}: no end record, so the file may be cut short")
    return joined(memory)


def _check_extra_record(where, address, kind, data):
    """Raise unless a record of type 02 to 05 is well formed and changes nothing."""
    wanted = 2 if kind in _UPPER_SHIFTS else 4
    if len(data) != wanted:
        raise ImageError(f"{where}: type {kind:02x} has {wanted} data bytes, not {len(data)}")
    if address:
        raise ImageError(f"{where}: type {kind:02x} has address 0000, not {address:04x}")
    if kind in _UPPER_SHIFTS and any(data):
        upper = int.from_bytes(data, "big") << _UPPER_SHIFTS[kind]
        raise ImageError(
            f"{where}: moves what follows up by {upper:#x}; only addresses below 0x10000 "
            "without an upper part are supported"
        )


def joined(memory):
    pieces = {}
    previous = None
    for address in sorted(memory):
        if previous is None or address != previous + 1:
            piece = pieces[address] = bytearray()
        piece.append(memory[address])
        previous = address
    return {address: bytes(data) for address, data in pieces.items()}
