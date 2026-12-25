"""Every opcode against its row of the instruction table."""

import random
import re
import unittest
from pathlib import Path

from f2mc8emu.testing import REGISTERS, Cpu
from tools.gen_decoder import read_rows

ROOT = Path(__file__).resolve().parent.parent
TABLE = (ROOT / "isa" / "f2mc8fx.toml").read_text(encoding="utf-8")
ROWS = read_rows(TABLE)

BUS = {
    "-": "",
    "read": "r",
    "read word": "rr",
    "write": "w",
    "write word": "ww",
    "modify": "Rw",  # R: marked read-modify-write
    "push": "ww",
    "pop": "rr",
    "pop pop": "rrrr",
    "vector push": "rrww",
}


class TableTest(unittest.TestCase):
    def test_one_opcode_is_undefined(self):
        undefined = [code for code, row in ROWS.items() if row["op"] == "undefined"]
        self.assertEqual((len(ROWS), undefined), (256, [0x44]))

    def test_a_bad_table_is_refused(self):
        row = '  [0x44, "undefined", "-", 1, 1, "-----", "-", "-", "-", "undefined"],\n'
        # Other rows still have the right name.
        misspelt = ('"and"],', '"annd"],', 1)
        one_count = ("[2, 4]", "4", 1)
        for text in (row, misspelt[0], one_count[0]):
            self.assertIn(text, TABLE)
        for name, text in {
            "missing": TABLE.replace(row, ""),
            "twice": TABLE.replace(row, row + row),
            "length": TABLE.replace(row, row.replace("1, 1", "2, 1")),
            "flags": TABLE.replace(row, row.replace("-----", "--?--")),
            "no such operation": TABLE.replace(*misspelt),
            "no cycles": TABLE.replace(row, row.replace("1, 1", "1, 0")),
            "negative cycles": TABLE.replace(row, row.replace("1, 1", "1, -1")),
            "too many cycles": TABLE.replace(row, row.replace("1, 1", "1, 300")),
            "cycles as text": TABLE.replace(row, row.replace("1, 1", '1, "1"')),
            "cycles as a boolean": TABLE.replace(row, row.replace("1, 1", "1, true")),
            "one count for a branch": TABLE.replace(*one_count),
            "no pages": re.sub(r"pages = \[261\]", "pages = []", TABLE),
        }.items():
            with self.subTest(name), self.assertRaises(ValueError):
                read_rows(text)


class OpcodeTest(unittest.TestCase):
    def test_each_opcode_does_what_its_row_says(self):
        cpu = Cpu()
        rng = random.Random(1)
        for code, row in ROWS.items():
            for _ in range(100):
                with self.subTest(f"{code:02x} {row['name']}"):
                    self.check(cpu, rng, code, row)

    def check(self, cpu, rng, code, row):
        cpu.mem[:] = rng.randbytes(0x10000)
        old = {name: rng.randrange(0x1000, 0x8000) for name in ("a", "t", "ix", "ep", "sp")}
        old |= {"pc": 0x9000, "rp": rng.randrange(32), "dp": rng.randrange(8)}
        old |= {name: rng.randrange(2) for name in "hinzvc"} | {"il": rng.randrange(4)}
        for name, value in old.items():
            setattr(cpu, name, value)
        cpu.mem[0x9000] = code
        if row["form"] in ("ext", "target"):
            cpu.mem[0x9001] = rng.randrange(0x10, 0x80)
        cpu.forget()

        step = cpu.step_instruction()

        if row["op"] == "undefined":
            self.assertEqual(step[:6], ("undefined", 0x44, 1, None, 0, ()))
            self.assertEqual({name: getattr(cpu, name) for name in old}, old)
            return
        new = {name: getattr(cpu, name) for name in REGISTERS}
        self.assertEqual((step.kind, step.opcode, step.length), ("instruction", code, row["length"]))
        cycles = row["cycles"]
        if isinstance(cycles, list):
            distance = cpu.mem[0x9001] - (cpu.mem[0x9001] & 0x80) * 2
            self.assertIn(new["pc"], (0x9002, 0x9002 + distance))
            if distance:
                cycles = cycles[new["pc"] != 0x9002]
            else:
                cycles = step.cycles
        self.assertEqual(step.cycles, cycles)
        shape = "".join("R" if entry.rmw else entry.kind for entry in step.bus)
        self.assertEqual(shape, BUS[row["data"]])
        for flag, rule in zip("nzvc", row["flags"][1:]):
            if rule == "-":
                self.assertEqual(new[flag], old[flag], flag)
            elif rule in "01":
                self.assertEqual(new[flag], int(rule), flag)
        if row["flags"][0] in "-eE":
            self.assertEqual(new["h"], old["h"])
        if row["op"] not in ("a_to_ps", "return_interrupt"):
            self.assertEqual(new["il"], old["il"])
            if row["op"] not in ("set_i", "clear_i"):
                self.assertEqual(new["i"], old["i"])
        if row["t"] == "-":
            self.assertEqual(new["t"], old["t"])
        elif row["t"] == "A":
            self.assertEqual(new["t"], old["a"])
        elif row["t"] == "AL":
            self.assertEqual(new["t"], old["t"] & 0xFF00 | old["a"] & 0xFF)
        if row["ah"] == "-":
            self.assertEqual(new["a"] & 0xFF00, old["a"] & 0xFF00)


class AssumptionsTest(unittest.TestCase):
    def test_the_core_and_the_list_have_the_same_numbers(self):
        header = (ROOT / "src" / "machine.h").read_text(encoding="utf-8")
        page = (ROOT / "docs" / "assumptions.md").read_text(encoding="utf-8")
        in_core = [int(number) for number in re.findall(r"ASSUME_\w+ = (\d+)", header)]
        on_page = [int(number) for number in re.findall(r"^### (\d+)\. ", page, re.MULTILINE)]
        self.assertEqual(in_core, sorted(on_page))
        self.assertEqual(in_core, list(range(1, len(in_core) + 1)))


if __name__ == "__main__":
    unittest.main()
