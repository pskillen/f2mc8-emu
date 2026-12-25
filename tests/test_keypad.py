"""The keypad of examples/keypad.py: what a program reads from it, and what it is electrically."""

import contextlib
import io
import itertools
import random
import unittest
from pathlib import Path

from examples import keypad
from examples.keypad import COLUMNS, LABELS, PROGRAM, ROWS, Keypad
from f2mc8emu import Machine, StopError
from f2mc8emu.testing import Bench

KEYS = "".join(LABELS)
SCAN = PROGRAM.labels["scan"]


def ready():
    m = Machine(image=PROGRAM)
    pad = Keypad(LABELS, COLUMNS, ROWS)
    pad.attach(m)
    m.call(PROGRAM.labels["set_up"], sp=0x0480)
    return m, pad


class ProgramTest(unittest.TestCase):
    def test_every_key(self):
        m, pad = ready()
        for number, label in enumerate(KEYS):
            self.assertEqual(m.call(SCAN).a & 0xFF, 0xFF)
            pad.press(m, label)
            self.assertEqual(KEYS[m.call(SCAN).a & 0xFF], label)
            self.assertEqual(m.call(SCAN).a & 0xFF, number)
            pad.release(m, label)
        self.assertFalse(m.report().unusual, m.report())

    def test_two_keys(self):
        # The program finds the first column, and there the first row.
        for one, other in itertools.combinations(range(16), 2):
            m, pad = ready()
            pad.press(m, KEYS[one])
            pad.press(m, KEYS[other])
            found = m.call(SCAN).a & 0xFF
            self.assertEqual(found, min(one, other, key=lambda n: (n % 4, n // 4)), (one, other))

    def test_a_key_that_is_released_in_the_middle_of_a_scan(self):
        m, pad = ready()
        pad.press(m, "8")  # the second column
        m.at(m.time_ps + 20 * 4_000_000, lambda machine: pad.release(machine, "8"))
        first = m.call(SCAN).a & 0xFF
        self.assertEqual((first, m.call(SCAN).a & 0xFF), (0xFF, 0xFF))

    def test_the_example_prints_what_it_should(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            keypad.main()
        self.assertEqual(output.getvalue(), "".join(
            f"pressed {label}, the program read {label}\n" for label in "2580"
        ) + "nothing pressed: ff\n")
        page = Path(__file__).resolve().parent.parent / "docs/board.md"
        self.assertIn(output.getvalue(), page.read_text(encoding="utf-8"))

    def test_snapshots(self):
        m, pad = ready()
        pad.press(m, "5")
        there = m.snapshot()
        for _ in range(2):
            pad.release(m, "5")
            pad.press(m, "9")
            self.assertEqual(KEYS[m.call(SCAN).a & 0xFF], "9")
            m.restore(there)
            self.assertEqual((pad.pressed, KEYS[m.call(SCAN).a & 0xFF]), ({"5"}, "5"))
            m.restore(there)


class LinesTest(unittest.TestCase):
    def bench(self, *pressed):
        bench = Bench()
        pad = Keypad(LABELS, COLUMNS, ROWS)
        pad.attach(bench.machine)
        bench.write("PUL0", 0xFF)
        bench.write("AIDRL", 0xFF)
        for label in pressed:
            pad.press(bench.machine, label)
        return bench, pad

    def test_three_corners_make_the_fourth(self):
        bench, _ = self.bench("1", "2", "4")  # and 5 seems to be pressed
        bench.write("DDR0", 0x20)  # the second column is low
        self.assertEqual(bench.read("PDR0") & 0x0F, 0b1100)
        self.assertEqual(bench.pin("P04").level, 0)

    def test_either_side_can_be_driven(self):
        bench, _ = self.bench("6")
        bench.write("DDR0", 0x02)
        self.assertEqual(bench.read("PDR0"), 0b10111101)

    def test_a_short_of_two_outputs(self):
        bench, pad = self.bench("1", "2")
        bench.write("PDR0", 0x10)
        with self.assertRaises(StopError) as caught:
            bench.write("DDR0", 0x30)
        self.assertEqual((caught.exception.stop.reason, caught.exception.stop.pin),
                         ("pin-conflict", "P04"))
        pad.release(bench.machine, "1")
        bench.idle(1, allow="pin-conflict")
        bench.idle(1)
        self.assertEqual([bench.pin(name).level for name in ("P04", "P05", "P00")], [1, 0, 0])

    def test_a_line_without_a_pull_up_floats(self):
        bench, _ = self.bench()
        bench.write("PUL0", 0xF7)
        with self.assertRaisesRegex(StopError, "pin-floating.*P03"):
            bench.read("PDR0")

    def test_any_outputs_and_keys(self):
        # Against a second way to find what is connected: keep joining sets.
        rand = random.Random(48)
        lines = (*ROWS, *COLUMNS)
        for _ in range(300):
            pressed = rand.sample(KEYS, rand.randint(0, 6))
            bench, pad = self.bench(*pressed)
            directions, data = rand.randrange(0x100), rand.choice((0x00, 0xFF))
            bench.write("PDR0", data)
            bench.write("DDR0", directions)
            for label in rand.sample(pressed, len(pressed) // 3):
                pad.release(bench.machine, label)
            for number, name in enumerate(lines):
                joined = {name}
                for _ in range(8):
                    for label in pad.pressed:
                        if joined & set(pad.crossings[label]):
                            joined |= set(pad.crossings[label])
                driven = any(directions >> n & 1 for n in range(8) if lines[n] in joined)
                level = data >> number & 1 if driven else 1
                self.assertEqual(bench.pin(name).level, level, (name, pressed, directions, data))

    def test_arguments(self):
        with self.assertRaisesRegex(ValueError, "the same label"):
            Keypad(("11", "23"), COLUMNS[:2], ROWS[:2])
        for labels in (("12",), ("12", "3"), ("12", "345")):
            with self.assertRaises(ValueError):
                Keypad(labels, COLUMNS[:2], ROWS[:2])
        m, pad = ready()
        for call in (lambda: pad.press(m, "Z"), lambda: pad.release(m, "1")):
            with self.assertRaises(KeyError):
                call()


if __name__ == "__main__":
    unittest.main()
