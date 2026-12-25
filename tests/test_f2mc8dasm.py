"""The comparison with f2mc8dasm notices a wrong table and output it can't use.

This needs no f2mc8dasm. `listing` stands in for it: it follows the code as that does and
prints from our table as it is, while a test changes the table that the comparison sees.
"""

import contextlib
import re
import sys
import unittest
from unittest import mock

from f2mc8emu import asm
from f2mc8emu._opcodes import NAMES
from f2mc8emu.asm import decode
from tests import f2mc8dasm as comparison

ENDS = ("JMP", "RET", "RETI", "XCHW A,PC")
OTHER_NAMES = {"BZ": "beq", "BNZ": "bne", "BC": "blo", "BNC": "bhs"}


def listing(image):
    """What such a tool could print."""
    base = 0x10000 - len(image)
    found, labels, symbols = {}, set(), set()
    end = len(image)
    todo = [
        int.from_bytes(image[at : at + 2], "big") for at in (*range(end - 64, end - 4, 2), end - 2)
    ]
    while todo:
        addr = todo.pop()
        if addr in found or addr < base:
            continue
        line = decode(image[addr - base :][:3], addr)
        if line.is_data:
            continue
        found[addr] = line
        mnemonic = line.text.split()[0]
        if mnemonic not in ENDS and line.text not in ENDS:
            todo.append(addr + len(line.data))
        if mnemonic[0] == "B" or re.match(r"(JMP|CALL) 0x", line.text):
            labels.add(int(line.text[-6:], 16))
            todo.append(int(line.text[-6:], 16))
        else:
            symbols.update(re.findall(r"[ ,](0x\w+)", line.text))

    text = ["    .area CODE1 (ABS)", "    .org 0x8000", ""]
    text += [f"    mem_{name[2:]} = {name}" for name in sorted(symbols)]
    addr = base
    while addr < 0x10000:
        if addr in labels:
            text += ["", f"lab_{addr:04x}:"]
        line = found.get(addr)
        data = line.data if line else image[addr - base :][:1]
        words = _spelled(line.text, labels) if line else f".byte 0x{data.hex()}"
        text.append(f"    {words:<28};{addr:04x}  {data.hex(' ')}")
        addr += len(data)
    return "\n".join(text)


def _spelled(text, labels):
    mnemonic, _, rest = text.partition(" ")
    rest = re.sub(r"@IX-(0x\w+)", lambda m: f"@IX+{0x100 - int(m[1], 16):#x}", rest)
    parts = []
    for part in rest.split(","):
        if part.startswith("0x"):
            is_label = ":" not in part and int(part, 16) in labels
            part = ("lab_" if is_label else "mem_") + part[2:]
        parts.append(part)
    return f"{OTHER_NAMES.get(mnemonic, mnemonic).lower()} {', '.join(parts).lower()}".strip()


@contextlib.contextmanager
def table(names):
    """The comparison and our disassembler with other names for some opcodes."""
    changed = tuple(names.get(opcode, name) for opcode, name in enumerate(NAMES))
    with mock.patch.object(asm, "NAMES", changed):
        by_opcode, _ = asm._read_table()
    with (
        mock.patch.object(asm, "_BY_OPCODE", by_opcode),
        mock.patch.object(comparison, "NAMES", changed),
    ):
        yield


def compared_with(names):
    with table(names):
        images = comparison.make_images()
    compared, problems = set(), []
    for image, tests in images:
        output = listing(image)
        with table(names):
            agree, wrong = comparison.compare(image, tests, output)
        compared |= agree
        problems += wrong
    return compared, problems


def opcodes(problems):
    return {int(found[1], 16) for text in problems if (found := re.match(r"opcode (\w\w)", text))}


class ComparisonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.image, cls.tests), cls.undefined = comparison.make_images()
        cls.output = listing(cls.image)

    def problems(self, output):
        return comparison.compare(self.image, self.tests, output)[1]

    def test_the_undefined_opcode(self):
        image, tests = self.undefined
        self.assertEqual([test.opcode for test in tests], [0x44])
        output = listing(image)
        self.assertEqual(comparison.compare(image, tests, output), (set(), []))
        for old, new, problem in (
            (".byte 0x44", "nop", "undefined here, there nop"),
            ("clrc", ".byte 0x81", "didn't get there"),
            (".byte 0x44", ".word 0x4420", "1 byte of data here"),
        ):
            self.assertEqual(output.count(old), 1)
            changed = output.replace(old, new)
            if ".word" in new:  # it takes the RET behind it as well
                changed, count = re.subn(r"(;\w{4}  44)\n.*;\w{4}  20\n", r"\1 20\n", changed)
                self.assertEqual(count, 1)
            _, problems = comparison.compare(image, tests, changed)
            self.assertIn(problem, *problems)

    def test_all_opcodes_are_compared(self):
        compared, problems = comparison.compare(self.image, self.tests, self.output)
        self.assertEqual(problems, [])
        self.assertEqual(compared, set(range(256)) - {0x44})

    def test_operands_tell_fields_apart(self):
        forwards, backwards = [], []
        for test in self.tests:
            data = decode(self.image[test.addr - comparison.BASE :][:3], test.addr).data
            self.assertEqual(len(set(data[1:])), len(data[1:]), data.hex())
            if (NAMES[test.opcode] or "").endswith("rel"):
                (backwards if data[-1] & 0x80 else forwards).append(test.opcode)
        self.assertEqual(len(forwards), 24)
        self.assertEqual(backwards, forwards)

    def test_a_changed_row_is_noticed(self):
        for what, names in {
            "shorter": {0x60: "MOV A,dir"},
            "longer": {0x05: "MOV A,ext"},
            "mnemonic": {0x22: "SUBC A"},
            "opposite branch": {0xFC: "BZ rel"},
            "operands the other way round": {0x45: "MOV A,dir"},
            "order of the bytes": {0x85: "MOV #d8,dir"},
            "constant or address": {0x04: "MOV A,dir"},
            "IX and EP exchanged": {0xF2: "MOVW A,EP", 0xF3: "MOVW A,IX"},
            "indirect or not": {0x92: "MOV A,T"},
            "register": {0x0B: "MOV A,R4"},
            "bit": {0xA3: "CLRB dir:4"},
            "vector": {0xEE: "CALLV #7"},
            "missing": {0x10: None},
            "not undefined": {0x44: "NOP"},
        }.items():
            with self.subTest(what):
                compared, problems = compared_with(names)
                self.assertEqual(opcodes(problems), set(names))
                self.assertFalse(compared & set(names))

    def test_every_row_counts(self):
        names = {code: "X" + name for code, name in enumerate(NAMES) if name}
        compared, problems = compared_with(names)
        self.assertEqual(opcodes(problems), set(names))
        self.assertEqual(compared, set())

    def test_an_opcode_that_was_not_reached(self):
        line, = re.findall(r"^ +swap .*\n", self.output, re.M)
        as_data = line.replace("swap     ", ".byte 0x10")
        self.assertIn("there data", *self.problems(self.output.replace(line, as_data)))
        problems = self.problems(self.output.replace(line, ""))
        self.assertIn("opcode 10", problems[-1])
        self.assertIn("not in the output", problems[-1])
        self.assertIn("the line before it ends at", problems[0])

    def test_output_that_cannot_be_read(self):
        for what, old, new in (
            ("an unknown directive", ".area", ".macro"),
            ("no address and bytes", ";9000 ", ";"),
            ("isn't what the image has", ";9000  31", ";9000  32"),
            ("mem_65 isn't a number", "mem_65 = 0x65", ""),
            ("has two values", "mem_65 = 0x65", "mem_65 = 0x65\nmem_65 = 0x66"),
            ("isn't a number", "mem_65 = 0x65", "mem_65 = 065"),
        ):
            with self.subTest(what):
                self.assertIn(old, self.output)
                problems = self.problems(self.output.replace(old, new, 1))
                self.assertTrue(any(what in text for text in problems), problems)

    def test_how_the_tool_failed(self):
        code = "import sys; print('some output'); sys.exit('first\\nthe error')"
        output, failure = comparison.run([sys.executable, "-c", code], b"")
        self.assertEqual(output, "some output\n")
        self.assertTrue(failure.endswith("ended with 1: the error"), failure)

    def test_a_lost_sign_on_our_side(self):
        written = asm._written

        def without_sign(field, value, *rest):
            return f"@IX+{value:#04x}" if field == "@IX+off" else written(field, value, *rest)

        with mock.patch.object(asm, "_written", without_sign):
            problems = self.problems(self.output)
        indexed = {code for code, name in enumerate(NAMES) if "@IX+off" in (name or "")}
        self.assertEqual(opcodes(problems), indexed)

    def test_an_empty_operand(self):
        for old, new in (
            ("swap ", "swap , "),
            ("mov a, r0", "mov a,, r0"),
            ("inc r0", "inc r0,"),
        ):
            with self.subTest(new):
                self.assertEqual(self.output.count(old), 1)
                problems = self.problems(self.output.replace(old, new))
                self.assertIn("an operand is missing", *problems)

    def test_a_symbol_or_a_label_with_a_wrong_address(self):
        problems = self.problems(self.output.replace("mem_65 = 0x65", "mem_65 = 0x66"))
        self.assertIn(0x05, opcodes(problems))
        name = re.search(r" bbc .*(lab_\w+)", self.output)[1]
        moved = self.output.replace(f"{name}:\n", "") + f"\n    {name} = 0xf000\n"
        self.assertIn(0xB0, opcodes(self.problems(moved)))


if __name__ == "__main__":
    unittest.main()
