"""Devices with recorded pins, what the base class does, and errors in a device."""

import unittest

from f2mc8emu import Device, Machine
from tests.test_time import CYCLE, chip

# P00 to P07 count up as fast as they can.
COUNTER = """
        MOV 0x01,#0xFF
loop:   MOV 0x00,A
        INCW A
        JMP loop
"""


class Follower(Device):
    """Keeps what it is told, in the order of the calls."""

    def __init__(self):
        self.calls = []

    def on_pin(self, machine, change):
        self.calls.append(change)

    def on_pins(self, machine, changes):
        self.calls.append(list(changes))

    @property
    def changes(self):
        """All changes, whichever way they came."""
        flat = []
        for call in self.calls:
            flat.extend(call if isinstance(call, list) else [call])
        return flat


class RecordedTest(unittest.TestCase):
    def test_all_changes_come_in_order_by_the_end_of_a_run(self):
        m, device = chip(COUNTER), Follower()
        device.attach(m, recorded=["P00", "P03"])
        m.run_for(cycles=20_000)
        self.assertEqual(device.changes, m.log)
        self.assertGreater(len(m.log), 1000)
        self.assertLess(len(device.calls), 5)  # many at a time
        before = len(device.calls)
        m.run_for(cycles=2000)
        self.assertEqual(len(device.calls), before + 1)
        self.assertEqual(device.changes, m.log)

    def test_the_run_isnt_interrupted(self):
        ends = []
        for recorded in ((), ("P00",)):
            m, calls = chip(COUNTER), []
            m.record_pins("P00")
            if recorded:
                m.attach(Follower(), recorded=recorded)
            run = m._library.f2mc8_run

            class Counted:
                def __init__(self, library):
                    self.library = library

                def __getattr__(self, name):
                    if name == "f2mc8_run":
                        calls.append(1)
                        return run
                    return getattr(self.library, name)

            m._library = Counted(m._library)
            m.run_for(cycles=10_000)
            ends.append((len(calls), m.log, m.cycles, m.reg.pc))
        self.assertEqual(*ends)

    def test_both_kinds_of_pins_on_one_device(self):
        # What it records comes before a later change that it is told of by itself.
        m, device = chip(COUNTER), Follower()
        m.attach(device, "P02", recorded=("P00", "P01"))
        m.run_for(cycles=2000)
        self.assertEqual(device.changes, m.log)
        kinds = {change.pin: isinstance(call, list) for call in device.calls
                 for change in (call if isinstance(call, list) else [call])}
        self.assertEqual(kinds, {"P00": True, "P01": True, "P02": False})

    def test_each_device_has_its_own_batches(self):
        m, one, two, three = chip(COUNTER), Follower(), Follower(), Follower()
        m.attach(one, recorded=("P00",))
        m.attach(two, "P01", recorded=("P00", "P02"))
        m.attach(three, "P00")
        m.run_for(cycles=2000)
        for device, pins in ((one, {"P00"}), (two, {"P00", "P01", "P02"}), (three, {"P00"})):
            self.assertEqual(device.changes, [c for c in m.log if c.pin in pins])

    def test_with_the_log_cleared_in_between(self):
        class Tidy(Follower):
            def on_pins(self, machine, changes):
                super().on_pins(machine, changes)
                machine.log.clear()

        m, device = chip(COUNTER, log_limit=300), Tidy()
        m.attach(device, recorded=("P00",))
        m.run_for(cycles=100_000)
        self.assertEqual(m.log, [])
        times = [change.time_ps for change in device.changes]
        self.assertGreater(len(times), 5000)
        self.assertEqual(times, sorted(set(times)))

    def test_a_reset_and_the_bench_tell_them_too(self):
        m, device = chip("MOV 0x01,#1\nNOP"), Follower()
        m.attach(device, recorded=("P00",))
        m.run(max_instructions=1)
        m.reset("pin")
        self.assertEqual([[c.level for c in call] for call in device.calls], [[0], [None]])

    def test_an_answer_to_a_batch(self):
        class Late(Device):
            def on_pins(self, machine, changes):
                machine.pin("P06").drive(changes[-1].level)

        m = chip("MOV 0x01,#1\nNOP\nMOV A,0x1B\nNOP")
        m.attach(Late(), recorded=("P00",))
        m.run(max_instructions=2)
        self.assertEqual(m.pin("P06").level, 0)

    def test_arguments(self):
        class OnlyOne(Device):
            def on_pin(self, machine, change):
                pass

        class OnlyMany(Device):
            def on_pins(self, machine, changes):
                pass

        m = chip("NOP")
        for device, names, recorded, error, text in (
            (OnlyOne(), (), ("P00",), TypeError, "OnlyOne has no method on_pins"),
            (OnlyMany(), ("P00",), (), TypeError, "OnlyMany has no method on_pin$"),
            (OnlyMany(), ("P00",), ("P01",), TypeError, "OnlyMany has no method on_pin$"),
            (Device(), (), (), TypeError, "Device has no method on_pin$"),
            (Follower(), ("P00",), ("P01", "P00"), ValueError, "P00 can't be both"),
            (Follower(), (), ("P99",), ValueError, "no port pin 'P99'"),
            (Follower(), (), "P00", TypeError, "several names"),
        ):
            with self.subTest(text), self.assertRaisesRegex(error, text):
                m.attach(device, *names, recorded=recorded)
        self.assertEqual(m._attached, [])
        m.attach(OnlyMany(), recorded=("P00",))
        m.attach(OnlyOne(), "P00")


class ErrorTest(unittest.TestCase):
    """An error in a device leaves a machine that is whole: it can be saved and runs on."""

    class Faulty(Follower):
        def __init__(self, fails_at):
            super().__init__()
            self.fails_at, self.turn = fails_at, 0

        def fail(self):
            self.turn += 1
            if self.turn == self.fails_at:
                raise KeyError("broken")

        def on_pin(self, machine, change):
            self.fail()
            super().on_pin(machine, change)

        def on_pins(self, machine, changes):
            self.fail()
            super().on_pins(machine, changes)

    def state(self, m):
        return m.cycles, m.instructions, repr(m.reg), m.log, m.pin("P00").output, m.time_ps

    def test_the_machine_is_the_same_as_without_the_error(self):
        # The program doesn't look at what the device does, so it must end just as without one.
        for watched, recorded in ((("P00", "P01"), ()), ((), ("P00", "P01")), (("P01",), ("P00",))):
            for fails_at in (1, 2, 5):
                with self.subTest(watched=watched, fails_at=fails_at):
                    plain = chip(COUNTER)
                    plain.record_pins("P00", "P01")
                    m, device = chip(COUNTER), self.Faulty(fails_at)
                    m.attach(device, *watched, recorded=recorded)
                    raised, target = 0, plain.time_ps + 5000 * CYCLE
                    while m.time_ps < target:
                        try:
                            # Short runs, so that the batches are many as well.
                            m.run(max_cycles=max(1, min(400, (target - m.time_ps) // CYCLE)))
                        except KeyError:
                            raised += 1
                            m.restore(m.snapshot())
                    plain.run(max_instructions=m.instructions - plain.instructions)
                    self.assertEqual(raised, 1)
                    self.assertEqual(self.state(m), self.state(plain))
                    # Only what the failing call had got is missing, and nothing came twice.
                    missing = len(m.log) - len(device.changes)
                    self.assertGreater(missing, 0)
                    self.assertEqual(len(set(device.changes)), len(device.changes))
                    self.assertEqual([c for c in m.log if c in device.changes], device.changes)

    def test_what_a_batch_says_about_it(self):
        m, device = chip(COUNTER), self.Faulty(1)
        m.attach(device, recorded=("P00",))
        with self.assertRaises(KeyError) as caught:
            m.run_for(cycles=100)
        self.assertRegex(caught.exception.__notes__[0],
                         r"^raised in Faulty\.on_pins for \d+ changes, the first at 0\.6\d+ ms$")
        self.assertIn("an error in Faulty.on_pins: KeyError", str(m.report()))
        m.run_for(cycles=100)
        self.assertEqual(len(device.calls), 1)

    def test_a_snapshot_between_the_error_and_the_next_run(self):
        m, bad, good = chip("MOV 0x01,#3\nNOP\nNOP"), self.Faulty(1), Follower()
        m.attach(bad, "P00")
        m.attach(good, recorded=("P00", "P01"))
        with self.assertRaises(KeyError):
            m.run(max_instructions=1)
        there = m.snapshot()
        for _ in range(2):
            self.assertEqual(good.calls, [])
            m.run(max_instructions=1)
            self.assertEqual([[c.pin for c in call] for call in good.calls], [["P00", "P01"]])
            m.restore(there)

    def test_the_answers_before_an_error_stay(self):
        class Half(Device):
            def on_pin(self, machine, change):
                machine.pin("P06").drive(1)
                raise ValueError("after it")

        m = chip("MOV 0x01,#1\nMOV A,0x1B\nNOP")
        m.attach(Half(), "P00")
        with self.assertRaisesRegex(ValueError, "after it"):
            m.run_for(cycles=100)
        m.run(max_instructions=1)
        self.assertEqual(m.reg.a & 0xFF, 1)


class BaseClassTest(unittest.TestCase):
    def test_its_attributes_are_its_state(self):
        class Sum(Device):
            def __init__(self):
                self.levels, self.count = [], 0

            def on_pin(self, machine, change):
                self.levels.append(change.level)
                self.count += 1
                self.last = change

        m, device = chip(COUNTER), Sum()
        device.attach(m, "P00")
        there = m.snapshot()
        m.run_for(cycles=100)
        later, end = m.snapshot(), (list(device.levels), device.count, device.last)
        m.restore(there)
        self.assertEqual(vars(device), {"levels": [], "count": 0})
        m.run_for(cycles=100)
        self.assertEqual((device.levels, device.count, device.last), end)
        m.run_for(cycles=100)
        for _ in range(2):
            m.restore(later)
            self.assertEqual((device.levels, device.count, device.last), end)
            device.levels.append(5)  # not in the snapshot, which has a copy

    def test_recorded_pins_have_to_fit_a_snapshot(self):
        machines = []
        for names, recorded in (
            (("P00",), ("P01",)), (("P00",), ()), (("P00", "P01"), ()), ((), ("P01", "P00")),
        ):
            m = Machine("test")
            m.attach(Follower(), *names, recorded=recorded)
            machines.append(m)
        for m in machines:
            for other in machines:
                if m is other:
                    m.restore(other.snapshot())
                    continue
                with self.assertRaisesRegex(ValueError, "other devices"):
                    m.restore(other.snapshot())

    def test_what_cant_be_kept_is_named(self):
        for attribute, text in ((lambda m: m, "a machine can't be copied"),
                                (lambda m: m.pin("P05"), "<pin P05 of test> belongs to")):
            m, device = chip("NOP"), Follower()
            m.attach(device, "P00")
            device.kept = attribute(m)
            with self.assertRaisesRegex(TypeError, text):
                m.snapshot()


if __name__ == "__main__":
    unittest.main()
