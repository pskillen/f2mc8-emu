"""Devices with recorded pins, what the base class does, and errors in a device."""

import unittest

from f2mc8emu import Device, Machine, StopError
from f2mc8emu.testing import Bench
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


class Reader(Device):
    """Holds P01 low as long as P00 is low, as a chip does on a data line in both directions."""

    def __init__(self, lets_go=True):
        self.lets_go = lets_go

    def on_pin(self, machine, change):
        if change.level == 0:
            machine.pin("P01").drive(0)
        elif self.lets_go:
            machine.pin("P01").release()

    def on_pins(self, machine, changes):
        self.on_pin(machine, changes[-1])


class TurnTest(unittest.TestCase):
    """The program turns a line round, and the device lets go because of the same change."""

    PROGRAM = """
        MOV 0x01,#1
        MOVW A,#0x0303
        MOVW 0x00,A
        NOP
        NOP
    """

    def attach(self, machine, way, lets_go=True):
        device = Reader(lets_go)
        if way == "watched":
            machine.attach(device, "P00")
        elif way == "recorded":
            machine.attach(device, recorded=("P00",))
        else:
            # Without a device: functions for the moments after the first and third instruction.
            now, pin = machine.time_ps, machine.pin("P01")
            machine.at(now + 4 * CYCLE, lambda m: pin.drive(0))
            if lets_go:
                machine.at(now + way * CYCLE, lambda m: pin.release())

    def bench(self, way, lets_go=True):
        bench = Bench("test")
        self.attach(bench.machine, way, lets_go)
        bench.write("DDR0", 1, cycles=4)
        bench.write("PDR0", 3, cycles=3)
        bench.write("DDR0", 3, cycles=4)
        return bench.machine

    def program(self, way, lets_go=True, **limits):
        m = chip(self.PROGRAM)
        self.attach(m, way, lets_go)
        if way == "recorded":
            m.run(max_instructions=1)  # its answers come at the end of a run
            limits = {name: n - 1 for name, n in limits.items()}
        return m, m.run(**limits)

    def test_no_conflict_if_it_lets_go_at_that_moment(self):
        for way in ("watched", "recorded", 11):
            for count in (3, 4):  # the third is the last step of the run, or not
                with self.subTest(way=way, count=count):
                    m, stop = self.program(way, max_instructions=count)
                    self.assertEqual((stop.reason, m.instructions), ("instruction-limit", count))
                    self.assertEqual((m.pin("P00").level, m.pin("P01").level), (1, 1))
            with self.subTest(way=way, bench=True):
                m = self.bench(way)
                self.assertEqual((m.pin("P00").level, m.pin("P01").level), (1, 1))

    def test_a_limit_doesnt_hide_the_conflict_that_is_left(self):
        for way in ("watched", "recorded", 11):
            with self.subTest(way=way):
                m, stop = self.program(way, False, max_instructions=3)
                self.assertEqual((stop.reason, stop.pin, m.instructions),
                                 ("pin-conflict", "P01", 3))
                with self.assertRaisesRegex(StopError, "pin-conflict.*P01"):
                    self.bench(way, False)

    def test_limits_of_cycles_and_time(self):
        # The run ends with the instruction that makes the conflict, and it is told all the same.
        for limits in ({"max_cycles": 11}, {"max_ms": 11 * CYCLE / 10**9}):
            for lets_go, reason in ((True, None), (False, "pin-conflict")):
                with self.subTest(limits, lets_go=lets_go):
                    m, stop = self.program("watched", lets_go, **limits)
                    self.assertEqual(m.instructions, 3)
                    self.assertIn(stop.reason, (reason,) if reason else ("cycle-limit", "time"))

    def test_a_function_a_moment_later_is_too_late(self):
        _, stop = self.program(12, max_instructions=4)
        self.assertEqual((stop.reason, stop.pin), ("pin-conflict", "P01"))

    def test_the_same_by_single_steps(self):
        for way in ("watched", 11):
            m = chip(self.PROGRAM)
            self.attach(m, way)
            reasons = [m.run(max_instructions=1).reason for _ in range(5)]
            self.assertEqual(reasons, ["instruction-limit"] * 5)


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

    def test_trouble_with_a_pin_in_the_same_run_isnt_lost(self):
        # Slot 0 of the first block reads P06, which is open, in the middle of the first NOP.
        program = "MOV 0x01,#1\nMOV 0x11,#1\nMOV 0x12,#0xD0\nNOP\nNOP"
        m = chip(program)
        m.attach(self.Faulty(1), recorded=("P00",))
        with self.assertRaises(KeyError) as caught:
            m.run(max_instructions=5)
        self.assertEqual(caught.exception.__notes__[1:],
                         ["there is trouble with P06 too, which the next run tells"])
        stop = m.run(max_instructions=5)
        self.assertEqual((stop.reason, stop.pin), ("pin-floating", "P06"))
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
        self.assertIn("pin-floating", str(m.report().unusual))

    def test_trouble_with_a_pin_and_an_error_in_a_function(self):
        def fail(machine):
            raise KeyError("lost")

        for over in (False, True):
            m = chip(TurnTest.PROGRAM)
            pin, now = m.pin("P01"), m.time_ps
            pin.drive(0)
            if over:
                m.at(now + 11 * CYCLE, lambda m: pin.release())
            m.at(now + 11 * CYCLE, fail)
            with self.assertRaises(KeyError) as caught:
                m.run(max_instructions=5)
            self.assertEqual(
                caught.exception.__notes__[1:],
                ["there was trouble with P01 too: if it isn't over, the next run tells"])
            stop = m.run(max_instructions=2)
            self.assertEqual(stop.reason, "instruction-limit" if over else "pin-conflict")
        # Without trouble there is nothing to add.
        m = chip(TurnTest.PROGRAM)
        m.at(m.time_ps + 11 * CYCLE, fail)
        with self.assertRaises(KeyError) as caught:
            m.run(max_instructions=5)
        self.assertEqual(len(caught.exception.__notes__), 1)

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
