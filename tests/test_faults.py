"""The runner of the planted faults isn't taken in by tests that fail without a fault.

No library is built here: small modules of tests in a folder of their own stand in for ours.
"""

import argparse
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import faults

LEAVES = """import sys, unittest
class Leaves(unittest.TestCase):
    def test_it(self):
        sys.left_behind = True
"""
NEEDS = """import sys, unittest
class Needs(unittest.TestCase):
    def test_it(self):
        self.assertTrue(hasattr(sys, "left_behind"))
"""
SEES = """import os, unittest
class Sees(unittest.TestCase):
    def test_it(self):
        self.assertNotIn("copy", os.environ["F2MC8_LIBRARY"])
"""


class RunnerTest(unittest.TestCase):
    def run_with(self, first, left_out=(), **modules):
        """Try one fault in "a.c". Returns what is printed, and how the run ended."""
        names = [f"tests.test_{name}" for name in modules if name not in left_out]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            for name, text in modules.items():
                (Path(folder) / "tests" / f"test_{name}.py").write_text(text, encoding="utf-8")
            fault = faults.Fault("a fault", "a.c", "old", "new")
            with (
                mock.patch.multiple(
                    faults,
                    ROOT=Path(folder),
                    METHODS={"tests": ["-m", "unittest", "-f", *names]},
                    C_TESTS={"C tests": ()},
                    FIRST={"a.c": first},
                    LEFT_OUT={},
                    FAULTS=[(fault, ("tests",))],
                    build=lambda folder, *_, **__: folder,
                ),
                mock.patch("sys.argv", ["faults"]),
                contextlib.redirect_stdout(io.StringIO()) as printed,
            ):
                try:
                    faults.main()
                except SystemExit as end:
                    return printed.getvalue(), str(end.code)
                return printed.getvalue(), None

    def test_a_module_that_needs_another_one_before_it(self):
        printed, end = self.run_with(["tests.test_b"], a=LEAVES, b=NEEDS)
        self.assertEqual(printed, "")
        self.assertIn("fails without a fault, run as -m unittest -f tests.test_b:", end)

    def test_it_does_no_harm_where_nothing_runs_it_alone(self):
        printed, end = self.run_with(["tests.test_a"], a=LEAVES, b=NEEDS)
        self.assertIn("1 a fault: SURVIVED", printed)
        self.assertEqual(end, "not caught: [1], no result: []")

    def test_a_catch_by_either_run(self):
        for first in (["tests.test_a"], ["tests.test_c"], []):
            with self.subTest(first=first):
                printed, end = self.run_with(first, a=LEAVES, b=NEEDS, c=SEES)
                self.assertIn("1 of 1 faults caught: 1 by the tests", printed)
                self.assertIsNone(end)

    def test_a_module_that_nobody_put_into_the_list(self):
        printed, end = self.run_with([], left_out=("b",), a=LEAVES, b=LEAVES)
        self.assertEqual(printed, "")
        self.assertIn("neither in METHODS nor in LEFT_OUT", end)
        self.assertTrue(end.endswith(": tests.test_b"), end)

    def test_a_choice_by_number_or_by_file(self):
        pins = faults.numbers_of("src/pins.c")
        self.assertTrue(pins)
        for number, (fault, _) in enumerate(faults.FAULTS, 1):
            self.assertEqual(number in pins, fault.file == "src/pins.c")
        self.assertEqual(faults.numbers_of("7"), [7])
        self.assertEqual(faults.numbers_of("9,3-5,4"), [3, 4, 5, 9])
        self.assertEqual(faults.numbers_of("1,src/pins.c"), sorted({1, *pins}))
        for wrong in ("", "0", "5-3", "9999", "src/none.c", "-4", "3-x"):
            with self.subTest(wrong), self.assertRaises(argparse.ArgumentTypeError):
                faults.numbers_of(wrong)

    def test_each_place_is_there_once(self):
        for fault, _ in faults.FAULTS:
            with self.subTest(fault.what):
                text = (faults.ROOT / fault.file).read_text(encoding="utf-8")
                self.assertEqual(text.count(fault.old), 1)

    def test_ours_are_all_there(self):
        faults.check_modules()
