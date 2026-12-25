"""Reads firmware images: Intel HEX, plain binary, bytes, or bytes by address."""

import os
import re
from pathlib import Path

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
        return _checked({_base(base, "an image of bytes"): bytes(image)})
    if isinstance(image, (str, os.PathLike)):
        path = Path(image)
        kind = path.suffix.lower()
        if kind == ".hex":
            if base is not None:
                raise ImageError(f"{path}: base is only for a .bin file: a .hex file has addresses")
            return _checked(parse_hex(path.read_bytes(), str(path)), f"{path}: ")
        if kind == ".bin":
            return _checked({_base(base, f"{path}: a .bin file"): path.read_bytes()}, f"{path}: ")
        raise ImageError(f"{path}: an image file must end in .hex or .bin")
    raise ImageError(f"an image is a path, bytes or a dict, not {type(image).__name__}")


def _base(base, what):
    if base is None:
        raise ImageError(f"{what} needs base=, the address of its first byte")
    if type(base) is not int:
        raise ImageError(f"base must be a whole number, not {base!r}")
    return base


def _checked(pieces, where=""):
    pieces = {address: data for address, data in sorted(pieces.items()) if data}
    if not pieces:
        raise ImageError(f"{where}the image is empty")
    end = 0
    for address, data in pieces.items():
        if address < 0 or address + len(data) > 0x10000:
            raise ImageError(
                f"{where}{len(data)} bytes at {address:#06x} don't fit the 64 KB address space"
            )
        if address < end:
            raise ImageError(f"{where}address {address:#06x} is given twice")
        end = address + len(data)
    return pieces


def parse_hex(text: bytes, name: str = "Intel HEX") -> dict[int, bytes]:
    """Parse Intel HEX with record types 00 (data) and 01 (end) only."""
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
        if kind not in (0, 1):
            raise ImageError(f"{where}: record type {kind:02x} isn't supported, only 00 and 01")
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
    return _joined(memory)


def _joined(memory):
    pieces = {}
    previous = None
    for address in sorted(memory):
        if previous is None or address != previous + 1:
            piece = pieces[address] = bytearray()
        piece.append(memory[address])
        previous = address
    return {address: bytes(data) for address, data in pieces.items()}
