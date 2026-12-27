"""Cutting the power at many points: what `sweep` tries, and what it does with what it finds."""

import unittest
from types import SimpleNamespace

from f2mc8emu import Expect, FlashEvent, Machine, Peer, Send, SerialError, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.machine import UNKNOWN
from f2mc8emu.sweep import _choose, sweep

MS = 10**9

# Erases SA0 and programs 100C and 100D with 3C, then sets RAM 90.
WRITER = """
        .org 0xFFBE
        .db 0xA5, 0x96
        .org 0xFFFD
        .db 0
        .dw start
        .org 0x9000
start:  MOVW SP, #0x0480
        MOV 0x72, #0x02
        MOV 0x73, #0x03
        CALL unlock
        MOV A, #0x80
        MOV 0x1AAA, A
        MOV A, #0xAA
        MOV 0x1AAA, A
        MOV A, #0x55
        MOV 0x1554, A
        MOV A, #0x30
        MOV 0x1000, A
        CALL ready
        MOVW EP, #0x100C
        CALL write
        CALL write
        MOV 0x90, #1
stop:   JMP stop
write:  CALL unlock
        MOV A, #0xA0
        MOV 0x1AAA, A
        MOV A, #0x3C
        MOV @EP, A
        INCW EP
ready:  BBC 0x72:5, ready
        MOV 0x72, #0x02
        RET
unlock: MOV A, #0xF0
        MOV 0x1000, A
        MOV A, #0xAA
        MOV 0x1AAA, A
        MOV A, #0x55
        MOV 0x1554, A
        RET
"""


def writer():
    m = Machine(image=assemble(WRITER))
    m.ram[0x90] = 0
    return m


def is_done(m):
    return m.ram[0x90] == 1


class SweepTest(unittest.TestCase):
    def test_every_write_is_cut_at_its_beginning_and_in_its_middle(self):
        m, plain = writer(), writer()
        plain.record_flash()
        plain.run_for(ms=500)
        events = [event for event in plain.log if type(event) is FlashEvent]
        self.assertEqual([event.what for event in events],
                         ["erases", "erased", "programs", "programmed", "programs", "programmed"])
        found = sweep(m, done=is_done, check=lambda m: None, points=50)
        times = {trial.time_ps for trial in found.cuts}
        self.assertEqual(len(times), 50)
        for begin, end in zip(events[::2], events[1::2], strict=True):
            self.assertIn(begin.time_ps + 1, times)
            self.assertIn((begin.time_ps + end.time_ps) // 2, times)
        self.assertEqual(min(times), m.time_ps)
        self.assertEqual(max(times), m.time_ps + found.lasted_ps)
        during = {trial.during for trial in found.cuts}
        self.assertEqual(during, {"", "erasing SA0", "3c on its way to 100c",
                                  "3c on its way to 100d"})
        for time_ps in times:
            kinds = [trial.unknown for trial in found.cuts if trial.time_ps == time_ps]
            busy = [trial.during for trial in found.cuts if trial.time_ps == time_ps][0]
            self.assertEqual(kinds, list(UNKNOWN) if busy else [UNKNOWN[0]])

    def test_few_points_and_chosen_ones(self):
        for count in (1, 2, 7):
            found = sweep(writer(), done=is_done, check=lambda m: None, points=count, unknown="old")
            self.assertEqual(len(found.cuts), count)
        found = sweep(writer(), done=is_done, check=lambda m: None, points=[2 * MS, MS, MS],
                      unknown=["old", "erased"])
        self.assertEqual([(trial.time_ps, trial.unknown) for trial in found.cuts],
                         [(MS, "old"), (MS, "erased"), (2 * MS, "old"), (2 * MS, "erased")])

    def test_what_check_raises_is_a_failure_and_can_be_seen_again(self):
        def check(m):
            self.assertEqual(m.ram.peek(0x100C)[0], 0xFF)

        m = writer()
        before = m.time_ps, m.instructions, list(m.log)
        found = sweep(m, done=is_done, check=check, points=30)
        self.assertEqual((m.time_ps, m.instructions, list(m.log)), before)
        self.assertTrue(found.failures)
        self.assertLess(len(found.failures), len(found.cuts))
        self.assertIn(f"{len(found.failures)} failed\n", str(found))
        failure = next(trial for trial in found.failures if "to 100c" in trial.during)
        self.assertIsInstance(failure.error, AssertionError)
        self.assertIn(" ms, 3c on its way to 100c, ", str(failure))
        again = sweep(m, done=is_done, check=check, points=[failure.time_ps],
                      unknown=failure.unknown)
        self.assertEqual(str(again.failures[0]), str(failure))

    def test_the_chip_is_cut_where_it_should_be(self):
        seen = []

        def cut(m, unknown):
            seen.append(m.time_ps)
            m.reset("watchdog", unknown=unknown)

        def check(m):
            self.assertEqual(m.ram[0x90], 0)  # which a watchdog reset keeps
            raise StopError(m.run(max_cycles=1))

        found = sweep(writer(), done=is_done, check=check, cut=cut, points=[3 * MS, 9 * MS],
                      unknown="old")
        self.assertEqual(len(found.failures), 2)
        for time_ps, wanted in zip(seen, (3 * MS, 9 * MS), strict=True):
            # at the end of the instruction that the point falls in, of a few us each here
            self.assertTrue(0 <= time_ps - wanted <= 10_000_000, time_ps - wanted)

    def test_an_update_that_never_ends(self):
        m = writer()
        begin = m.time_ps
        with self.assertRaisesRegex(ValueError, "isn't done after 2.5 ms"):
            sweep(m, done=lambda m: False, check=lambda m: None, limit_ms=2.5)
        self.assertEqual((m.time_ps, m.log), (begin, []))

    def test_a_sweep_with_nothing_to_cut_is_no_success(self):
        m = writer()
        with self.assertRaisesRegex(ValueError, "done says at the start"):
            sweep(m, done=lambda m: True, check=lambda m: None)
        idle = Machine(image={0x9000: b"\x21\x90\x00", 0xFFFD: b"\0\x90\0"})
        begin = idle.time_ps
        settings = dict(done=lambda m: m.time_ps > begin + 3 * MS, check=lambda m: None,
                        points=[MS])
        with self.assertRaisesRegex(ValueError, "doesn't write flash"):
            sweep(idle, **settings)
        self.assertEqual(idle.time_ps, begin)
        self.assertEqual(len(sweep(idle, **settings, flash=False).cuts), 1)

    def test_the_writes_of_two_chips_and_the_time_between_them(self):
        def writes(begin):
            return [event(what, begin + 1000 * n + after) for n in range(20)
                    for what, after in (("programs", 0), ("programmed", 300))]

        def event(what, time_ps):
            return SimpleNamespace(what=what, time_ps=time_ps)

        for begins in ((1000,), (1000, 1500), (1500, 1000)):  # one chip, or two that take turns
            times = _choose([writes(begin) for begin in begins], 0, 30_000, 200)
            busy = sorted((begin + 1000 * n, begin + 1000 * n + 300)
                          for begin in begins for n in range(20))
            idle = [(one[1], other[0]) for one, other in zip(busy, busy[1:])]
            for first, last in busy + idle:
                self.assertTrue(any(first < time_ps < last for time_ps in times), (first, last))
        # One chip writes while the other erases. A write that fails ends too.
        erases = [event("erases", 500), event("erases", 510), event("erased", 40_000)]
        times = _choose([erases, writes(1000)], 0, 50_000, 200)
        self.assertTrue({20_255, 1150, 1650, 2150} <= times)
        failed = [event("programs", 1000), event("gave up", 2000), event("programs", 9000)]
        self.assertTrue({1500, 5500} <= _choose([failed], 0, 10_000, 9))

    def test_wrong_arguments(self):
        for wrong in (dict(unknown="none"), dict(unknown=()), dict(points=0)):
            with self.subTest(wrong), self.assertRaises(ValueError):
                sweep(writer(), done=is_done, check=lambda m: None, **wrong)

    def test_a_long_list_of_failures_is_cut_short(self):
        def check(m):
            raise AssertionError("no")

        text = str(sweep(writer(), done=is_done, check=check, points=30, unknown="old"))
        self.assertEqual(len(text.splitlines()), 22)
        self.assertTrue(text.endswith("  and 10 more"))


class StoppedPeerTest(unittest.TestCase):
    def machine(self):
        m = Machine(image={0x9000: b"\x21\x90\x00", 0xFFBE: b"\xa5\x96", 0xFFFD: b"\0\x90\0"})
        m.serial("sio")
        return m

    def test_a_stopped_peer_sends_and_expects_nothing_more(self):
        m = self.machine()
        peer = Peer("sio", [Send(b"\0" * 3000), Expect(b"x", within_ms=1)], 38_400)
        peer.attach(m)
        m.run_for(ms=1.1)
        self.assertEqual(m.pin("P16").level, 0)
        peer.stop(m)
        self.assertEqual(m.pin("P16").level, 1)
        m.pin("P16").pull(1)
        m.run_for(ms=0.1)
        self.assertEqual((m.pin("P16").level, peer.done), (1, False))
        self.assertEqual(peer.waiting, "nothing, as it was stopped")
        m.run_for(ms=900)
        with self.assertRaisesRegex(SerialError, "was stopped"):
            peer.finish(m)
        again = Peer("sio", [Send(b"\0")], 38_400)
        again.attach(m)
        again.finish(m)
        self.assertTrue(again.done)

    def test_a_run_to_a_time(self):
        m = self.machine()
        self.assertEqual(m.run_to(2 * MS).reason, "time")
        self.assertLess(m.time_ps - 2 * MS, 20_000_000)
        now = m.time_ps
        self.assertIsNone(m.run_to(MS))
        self.assertEqual(m.time_ps, now)
        for wrong in (2.5 * MS, 1 << 64, None):
            with self.subTest(wrong), self.assertRaises(ValueError):
                m.run_to(wrong)
        with self.assertRaises(ValueError):
            Machine("cpu").run_to(MS)

    def test_a_pins_changes_can_be_taken_back(self):
        m = self.machine()
        for name in ("P15", "P16"):
            m.pin(name).drive(1)
            for n in range(1, 5):
                m.pin(name).drive(n % 2, at=n * MS)
        m.pin("P16").cancel()
        m.run_to(5 * MS // 2)
        self.assertEqual((m.pin("P15").level, m.pin("P16").level), (0, 1))
        m.pin("P16").drive(0, at=3 * MS)
        m.run_for(ms=1)
        self.assertEqual((m.pin("P15").level, m.pin("P16").level), (1, 0))
