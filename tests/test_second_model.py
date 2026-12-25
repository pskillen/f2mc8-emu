"""A short run of the comparison with the second model, and that it can see."""

import subprocess
import sys
import unittest
from pathlib import Path

from f2mc8emu.testing import Cpu
from tests import compare

ROOT = Path(__file__).resolve().parent.parent


class LyingCpu(Cpu):
    """The core, but MULU sets V."""

    def step(self):
        step = super().step()
        if step.opcode == 0x01:
            self.v = 1
        return step


class SecondModelTest(unittest.TestCase):
    def test_the_models_check_of_itself(self):
        result = subprocess.run(
            [sys.executable, "-I", "-B", ROOT / "ref/refcpu.py"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "255 defined opcodes, 1 undefined, 30 points\n")

    def test_random_steps(self):
        tally = compare.Tally()
        self.assertEqual(compare.compare(0, 6000, tally), [])
        self.assertEqual(tally.steps, 6000 * compare.STEPS)
        self.assertEqual((tally.unused(), len(tally.opcodes)), ([], 255))

    def test_a_difference_is_reported_and_can_be_repeated_alone(self):
        pair = compare.Pair()
        pair.core.__class__ = LyingCpu
        failures = compare.compare(0, 6000, compare.Tally(), pair)
        self.assertEqual(len(failures), compare.MOST_FAILURES)
        number = int(failures[-1].split()[-1])
        self.assertIn(f"case {number}, step ", failures[-1])
        self.assertIn("v: core 1, model 0", failures[-1])
        alone = compare.Pair()
        alone.core.__class__ = LyingCpu
        self.assertEqual(compare.compare(number, 1, compare.Tally(), alone), [failures[-1]])

    def test_a_point_without_a_rule_is_a_difference(self):
        rule = compare.RULES.pop("P008 cycles")
        self.addCleanup(compare.RULES.__setitem__, "P008 cycles", rule)
        failures = compare.compare(0, 1000, compare.Tally())
        self.assertIn("no rule for 'P008 cycles'", failures[0])


if __name__ == "__main__":
    unittest.main()
