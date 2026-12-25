"""Our disassembler and f2mc8dasm, somebody else's, on the same bytes.

    python3 -m tests.f2mc8dasm --tool f2mc8dasm

f2mc8dasm is a separate program, https://github.com/mnaberez/f2mc8dasm. It is run, and nothing
is taken from it: if the two differ, the manual decides, never the other table.

It follows the code from the vectors on, and prints all else as data. So the image starts with
a list of calls, one for each test. A test is one instruction and a RET. An instruction that
doesn't go on to the next one therefore hides no other test.

Compared are the length, the instruction, and the kind and value of each operand. A label or a
symbol counts as the address that the output itself gives it. An opcode that was printed as
data or not at all is an error, and so is any line that can't be read.

The undefined opcode 44 has an image of its own: if the tool stops there, the others are
still compared.
"""

import argparse
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from f2mc8emu._opcodes import NAMES
from f2mc8emu.asm import decode

BASE = 0x8000  # the image goes from here to the top of memory
# The calls, then the tests. All else is RET, which ends any trace: f2mc8dasm also follows the
# code at EDBA, whatever the vectors say, and stops with an error if the image doesn't have it.
START = 0x9000
UNDEFINED = 0x44
VECTORS = 0xFFC0
CALL, RET, CLRC = 0x31, 0x20, 0x81

# What the operands are, in two rounds. All bytes differ. No address is in the image.
VALUES = (
    {"dir": b"\x65", "#d8": b"\x5c", "#d16": b"\x1e\x4b", "ext": b"\x2d\x7a", "@IX+off": b"\x27"},
    {"dir": b"\x9b", "#d8": b"\xa9", "#d16": b"\x52\x8c", "ext": b"\x73\x9e", "@IX+off": b"\xc4"},
)

# The same thing, written in two ways: pattern, replacement, reason. Applied to what
# f2mc8dasm prints and never to our side, so a mistake there can't pass for a spelling. Upper
# and lower case and the spaces around operands mean nothing in either.
SPELLINGS = (
    (r"^beq\b", "bz", "one opcode with two names, 002-07004 p. 234"),
    (r"^bne\b", "bnz", "one opcode with two names, 002-07004 p. 234"),
    (r"^blo\b", "bc", "one opcode with two names, 002-07004 p. 234"),
    (r"^bhs\b", "bnc", "one opcode with two names, 002-07004 p. 234"),
    (
        r"@ix\+0x([89a-f][0-9a-f])\b",
        lambda found: f"@ix-{0x100 - int(found[1], 16):#04x}",
        "a negative offset as its byte: it has a sign, 002-07004 p. 41",
    ),
)

_NAME = r"[a-z_.$][\w.$]*"
_LABEL = re.compile(rf"({_NAME}):\s*")
_SYMBOL = re.compile(rf"({_NAME})\s*=\s*(\w+)")
_ADDRESS = re.compile(r"\s*([0-9a-f]{4})\s+((?:[0-9a-f]{2}(?:\s+|$))+)")
_DATA = re.compile(r"\.(byte|word)\b")
_NOTHING = re.compile(r"\.(area|org|f2mc8\w*)\b")  # directives that put no bytes


class Unreadable(Exception):
    """A part of the output that has no meaning here."""


@dataclass(frozen=True)
class Test:
    opcode: int
    addr: int


@dataclass(frozen=True)
class Line:
    addr: int
    data: bytes
    text: str

    @property
    def is_data(self):
        return self.text.startswith(".")


# ---- The image ----


def make_images():
    """Return [(image, tests)]: one with every other opcode, one with 44."""
    return [make_image(set(range(256)) - {UNDEFINED}), make_image({UNDEFINED})]


def make_image(opcodes):
    """Return the image, which ends at FFFF, and the tests in it."""
    branches, others = [], []
    for opcode in sorted(opcodes):
        name = NAMES[opcode]
        fields = _fields(name)
        for values in VALUES if fields else VALUES[:1]:
            (branches if "rel" in fields else others).append((opcode, fields, values))
    # All that branch forwards, one RET that all branches go to, all that branch backwards.
    order = branches[::2] + [None] + branches[1::2] + others

    first = START + 3 * (len(order) - 1) + 3  # after the calls and a JMP to itself
    addr, starts = first, []
    for test in order:
        starts.append(addr)
        addr += 1 if test is None else _length(test) + 1 + (test[0] == UNDEFINED)
    end = addr
    near = starts[order.index(None)]

    code, calls, tests = bytearray(), bytearray(), []
    for start, test in zip(starts, order, strict=True):
        if test is None:
            code.append(RET)
            continue
        opcode, fields, values = test
        calls += bytes([CALL]) + start.to_bytes(2, "big")
        if opcode == UNDEFINED:  # code in front of it shows that the tool got there
            code.append(CLRC)
            start += 1
        tests.append(Test(opcode, start))
        code.append(opcode)
        for field in fields:
            if field == "rel":
                code.append(near - (start + _length(test)) & 0xFF)
            elif NAMES[opcode] in ("JMP ext", "CALL ext"):
                code += (near if values is VALUES[0] else end).to_bytes(2, "big")
            else:
                code += values[field]
        code.append(RET)
    code.append(RET)  # at `end`
    stop = START + len(calls)
    calls += b"\x21" + stop.to_bytes(2, "big")

    if first + len(code) > VECTORS:
        raise ValueError("the tests don't fit the image")
    image = bytearray([RET] * (0x10000 - BASE))
    image[START - BASE : first - BASE + len(code)] = calls + code
    vectors = near.to_bytes(2, "big") * ((0xFFFC - VECTORS) // 2)
    vectors += b"\xff\x00" + START.to_bytes(2, "big")  # reserved, mode byte, reset
    image[VECTORS - BASE :] = vectors
    return bytes(image), tests


def _fields(name):
    """The operands that take bytes, in the order in which they are written."""
    if name is None:
        return []
    operands = (operand.partition(":")[0] for operand in name.partition(" ")[2].split(","))
    return [operand for operand in operands if operand == "rel" or operand in VALUES[0]]


def _length(test):
    _, fields, values = test
    return 1 + sum(1 if field == "rel" else len(values[field]) for field in fields)


# ---- What the tool printed ----


def read_output(output):
    """Return ({address: line}, {name: address or value}, problems)."""
    lines, names, problems = {}, {}, []
    waiting = []  # labels whose address is that of the next line
    after = None

    def define(name, value):
        if names.setdefault(name, value) != value:
            raise Unreadable(f"{name} has two values")

    for number, whole in enumerate(output.lower().splitlines(), 1):
        text, _, comment = whole.partition(";")
        text = text.strip()
        try:
            if symbol := _SYMBOL.fullmatch(text):
                define(symbol[1], _number(symbol[2]))
                continue
            while label := _LABEL.match(text):
                waiting.append(label[1])
                text = text[label.end() :]
            if not text or _NOTHING.match(text):
                continue
            if text[0] == "." and not _DATA.match(text):
                raise Unreadable("an unknown directive")
            place = _ADDRESS.match(comment)
            if not place:
                raise Unreadable("no address and bytes behind it")
            line = Line(int(place[1], 16), bytes.fromhex(place[2]), text)
            before, after = after, line.addr + len(line.data)
            lines[line.addr] = line
            for name in waiting:
                define(name, line.addr)
            waiting.clear()
            if before not in (None, line.addr):
                raise Unreadable(f"the line before it ends at {before:04x}")
        except Unreadable as error:
            problems.append(f"line {number} of the output: {whole.strip()}: {error}")
    return lines, names, problems


def _number(text):
    if re.fullmatch(r"0x[0-9a-f]+|0|[1-9][0-9]*", text):
        return int(text, 0)
    raise Unreadable(f"{text} isn't a number")


def meaning(text, names=None, spellings=()):
    """What an instruction says, in a form in which two of them can be compared."""
    mnemonic, _, rest = text.lower().strip().partition(" ")
    text = f"{mnemonic} {''.join(rest.split())}"
    for pattern, replacement, _ in spellings:
        text = re.sub(pattern, replacement, text)
    mnemonic, _, rest = text.partition(" ")
    return mnemonic, *(_operand(part, names or {}) for part in rest.split(",") if rest)


def _operand(text, names):
    if not text:
        raise Unreadable("an operand is missing")
    if re.fullmatch(r"@?(a|t|ix|ep|sp|pc|ps)|r[0-7]", text):
        return text
    if indexed := re.fullmatch(r"@ix([+-])(.+)", text):
        offset = _value(indexed[2], names)
        return "@ix", -offset if indexed[1] == "-" else offset
    if text[0] == "#":
        return "#", _value(text[1:], names)
    address, colon, bit = text.partition(":")
    if colon:
        return "address", _value(address, names), "bit", _number(bit)
    return "address", _value(address, names)


def _value(text, names):
    return names[text] if text in names else _number(text)


# ---- Side by side ----


def compare(image, tests, output):
    """Return (the opcodes that were compared as instructions, problems)."""
    lines, names, problems = read_output(output)
    for line in lines.values():
        at = line.addr - BASE
        if at < 0 or image[at : at + len(line.data)] != line.data:
            problems.append(f"{line.addr:04x}: {line.data.hex(' ')} isn't what the image has")
    compared = set()
    for test in tests:
        ours = decode(image[test.addr - BASE :][:3], test.addr)
        theirs = lines.get(test.addr)
        if reason := _difference(ours, theirs, lines, names):
            problems.append(f"opcode {test.opcode:02x} at {test.addr:04x}: {reason}")
        elif not ours.is_data:
            compared.add(test.opcode)
    return compared, problems


def _difference(ours, theirs, lines, names):
    if theirs is None:
        return "not in the output"
    if ours.is_data:
        before = lines.get(ours.addr - 1)
        if before is None or before.is_data:
            return "the tool didn't get there"
        if not theirs.is_data:
            return f"undefined here, there {theirs.text}"
        if len(theirs.data) != len(ours.data):
            return f"{len(ours.data)} byte of data here, there {theirs.text}"
        return None
    if theirs.is_data:
        return f"{ours.text} here, there data: {theirs.text}"
    if len(ours.data) != len(theirs.data):
        return (
            f"{ours.text} has {len(ours.data)} bytes here, "
            f"{theirs.text} has {len(theirs.data)} there"
        )
    try:
        same = meaning(ours.text) == meaning(theirs.text, names, SPELLINGS)
    except Unreadable as error:
        return f"{ours.text} here, there {theirs.text}: {error}"
    return None if same else f"{ours.text} here, there {theirs.text}"


def run(tool, image):
    """Return (what the tool printed, how it failed or None)."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "image.bin"
        path.write_bytes(image)
        try:
            done = subprocess.run([*tool, path], capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            sys.exit(f"there is no {tool[0]}; CONTRIBUTING.md says how to install it")
        except subprocess.TimeoutExpired:
            return "", f"{tool[0]} didn't end"
    if done.returncode == 0:
        return done.stdout, None
    # Only the error: a traceback would show lines of the tool's source.
    error = (done.stderr.strip().splitlines() or ["no message"])[-1]
    return done.stdout, f"{tool[0]} ended with {done.returncode}: {error}"


def shortened(output):
    """The output without the middle of long runs of data."""
    kept, run_length = [], 0
    for line in output.splitlines():
        run_length = run_length + 1 if line.strip().startswith(".") else 0
        if run_length <= 20:
            kept.append(line)
        elif run_length == 21:
            kept.append("    [more data]")
    return "\n".join(kept)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.f2mc8dasm")
    parser.add_argument("--tool", default="f2mc8dasm", help="the command that runs f2mc8dasm")
    tool = shlex.split(parser.parse_args().tool)
    compared, wrong, places = set(), 0, 0
    for image, tests in make_images():
        output, failure = run(tool, image)
        agree, problems = (set(), [failure]) if failure else compare(image, tests, output)
        compared |= agree
        places += sum(NAMES[test.opcode] is not None for test in tests)
        wrong += len(problems)
        if problems:
            print(shortened(output))
            print(f"---- the output of {tool[0]} ends here ----")
            print("\n".join(problems))
    defined = sum(name is not None for name in NAMES)
    if wrong or len(compared) != defined:
        sys.exit(f"{wrong} problems; {len(compared)} of {defined} instructions agree")
    print(f"{defined} instructions agree, compared at {places} places; 44 is undefined in both")


if __name__ == "__main__":
    main()
