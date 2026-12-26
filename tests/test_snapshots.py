"""Going back to a snapshot. That the core's part is whole is shown in test_blocks.c."""

import copy
import dataclasses
import unittest

from f2mc8emu import Machine
from tests.test_pins import Echo
from tests.test_time import CYCLE, chip

PROGRAM = """
        MOV 0x11,#200
        MOV 0x12,#0xb8
        MOV 0x01,#1
loop:   MOVW A,0x100
        INCW A
        MOVW 0x100,A
        MOV 0x00,A
        JMP loop
"""


class Counting:
    """A device whose whole state is a list, which it changes in place."""

    def __init__(self):
        self.levels = []

    def on_pin(self, machine, change):
        self.levels.append(change.level)

    def save(self):
        return self.levels

    def load(self, state):
        self.levels = state


class Silent(Echo):
    stateless = True


def busy():
    m = chip(PROGRAM)
    m.ram[0x100:0x102] = bytes(2)
    m.log_register(0x00)
    m.record_pins("PA0")
    return m


def everything(m):
    return (
        m.time_ps, m.cycles, m.cycles_asleep, m.cycles_with_extras, m.instructions, m.lowest_sp,
        repr(m.reg), m.ram.peek(0x90, 0x400), list(m.log), m.notes, m.assumed, str(m.report()),
        m.pin("PA0").output, m.pin("PA0").level, m.started, m.log_limit,
    )


class SnapshotTest(unittest.TestCase):
    def test_everything_goes_on_as_it_did(self):
        m, device = busy(), Counting()
        m.attach(device, "P00")
        m.run_for(cycles=1234)
        before, there = everything(m), m.snapshot()
        self.assertEqual(everything(m), before)
        told = list(device.levels)
        ends = []
        for _ in range(3):
            m.run_for(ms=20)
            ends.append((everything(m), list(device.levels)))
            m.log_limit = 5
            m.log.clear()
            m.stop_on("divide-by-zero")
            m.note("read-unwritten")
            m.log_register(0x01)
            m.reset()
            m.restore(there)
            self.assertEqual((everything(m), device.levels), (before, told))
        self.assertEqual(ends[0], ends[1])
        self.assertEqual(ends[0], ends[2])
        self.assertNotEqual(ends[0][0], before)

    def test_another_machine(self):
        first, second = busy(), Machine("test", seed=5, main_cr_hz=8_000_000)
        first.run_for(cycles=700)
        second.attach(Counting(), "P01")
        with self.assertRaisesRegex(ValueError, "other devices"):
            second.restore(first.snapshot())
        second = Machine("test", seed=5, main_cr_hz=8_000_000)
        second.restore(first.snapshot())
        first.run_for(cycles=700)
        second.run_for(cycles=700)
        self.assertEqual(everything(first), everything(second))

    def test_a_bad_ending_is_remembered(self):
        m = chip("NOP\n.db 0x44\nNOP")
        there = m.snapshot()
        m.run(max_cycles=100)
        bad, text = m.snapshot(), str(m.report())
        self.assertIn("a run ended", text)
        m.restore(there)
        self.assertNotIn("a run ended", str(m.report()))
        m.run(max_cycles=100)
        m.run(max_cycles=100)
        m.restore(bad)
        self.assertEqual(str(m.report()), text)

    def test_what_waits_for_its_time(self):
        m, calls = chip("loop: JMP loop"), []
        now = m.time_ps
        m.at(now + 100 * CYCLE, lambda machine: calls.append(machine.time_ps))
        m.pin("P06").drive(1, at=now + 200 * CYCLE)
        there = m.snapshot()
        for _ in range(2):
            m.run_for(cycles=300)
            self.assertEqual(m.pin("P06").level, 1)
            m.restore(there)
            self.assertEqual(m.pin("P06").level, None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        with self.assertRaisesRegex(ValueError, "given to `at`"):
            Machine("test").restore(there)

    def test_changes_that_a_device_hasnt_heard_of(self):
        class Failing(Counting):
            fails = True

            def on_pin(self, machine, change):
                if self.fails:
                    raise KeyError
                super().on_pin(machine, change)

        m, device = chip("MOV 0x01,#3\nNOP\nNOP"), Failing()
        m.attach(device, "P00", "P01")
        with self.assertRaises(KeyError):
            m.run(max_instructions=1)
        there, device.fails = m.snapshot(), False
        for _ in range(2):
            m.run(max_instructions=1)
            self.assertEqual(device.levels, [0])
            m.restore(there)
            self.assertEqual(device.levels, [])

    def test_devices(self):
        m = busy()
        m.attach(Silent(), "P00")
        m.restore(m.snapshot())
        m.attach(Echo("P05"), "P00")
        with self.assertRaisesRegex(TypeError, "Echo needs save and load"):
            m.snapshot()

    def test_devices_attached_since_are_taken_off(self):
        m, early, late = busy(), Counting(), Counting()
        m.attach(early, "P00")
        m.run_for(cycles=300)
        there = m.snapshot()
        m.run_for(cycles=300)
        expected = everything(m), list(early.levels)
        m.restore(there)
        m.attach(late, "P01", "P00")
        m.run_for(cycles=300)
        self.assertTrue(late.levels)
        m.restore(there)
        heard = list(late.levels)
        m.run_for(cycles=300)
        self.assertEqual((everything(m), early.levels), expected)
        self.assertEqual(late.levels, heard)
        m.attach(late, "P01")

    def test_nothing_changes_if_one_is_refused(self):
        m, device = busy(), Counting()
        m.attach(device, "P00")
        m.run_for(cycles=300)
        there = m.snapshot()
        damaged = bytearray(there.core)
        damaged[70_000] ^= 1
        m.run_for(cycles=500)
        before, levels = everything(m), copy.copy(device.levels)
        for wrong, error in (
            (dataclasses.replace(there, core=bytes(damaged)), "damaged"),
            (dataclasses.replace(there, core=there.core[:-1]), "damaged"),
            (dataclasses.replace(there, core=b""), "damaged"),
            (Machine().snapshot(), "mb95f636k, not of test"),
            (busy().snapshot(), "other devices"),
        ):
            with self.assertRaisesRegex(ValueError, error):
                m.restore(wrong)
            self.assertEqual((everything(m), device.levels), (before, levels))
        with self.assertRaisesRegex(TypeError, "needs a Snapshot"):
            m.restore(there.core)
        self.assertLess(len(repr(there)), 100)

    def test_the_processor_alone(self):
        m = Machine("cpu")
        there = m.snapshot()
        m.reg.a = 5
        m.restore(there)
        self.assertEqual(m.reg.a, 0)


if __name__ == "__main__":
    unittest.main()
