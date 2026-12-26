"""The lines of a serial port, and the scripted other side, without any of the chip's UARTs.

Here the test itself or a small program moves the pins, so nothing rests on how a UART works. The
machine clock is the one after a reset, 4 µs a cycle, and a bit is 100 cycles at 2,500 baud.
"""

import unittest
from fractions import Fraction

from f2mc8emu import (
    Answer,
    BadParity,
    BadStop,
    Break,
    Cut,
    Expect,
    Format,
    Gap,
    Machine,
    Pause,
    Peer,
    Rate,
    Send,
    SerialError,
    StopError,
)
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

CYCLE = 4_000_000
BAUD = 2_500
BIT = 100 * CYCLE
MS = 10**9

# P15 follows P16, within 25 cycles: a chip that echoes everything at once
ECHO = assemble("""
PDR1 = 0x02
DDR1 = 0x03
        .org 0x9000
start:  MOV PDR1, #0x20
        MOV DDR1, #0xBF         ; all of port 1 but P16 are outputs
loop:   MOV A, PDR1
        AND A, #0x40
        CLRC
        RORC A
        MOV PDR1, A
        JMP loop
        .org 0xFFFD
        .db 0
        .dw start
""")
LATE = 25 * CYCLE


def echo():
    m = Machine(image=ECHO)
    m.serial("sio")
    return m


def chip_sends(bench, *pieces, format=None):
    """Move P15 as a UART would, from now on."""
    start = bench.time_ps
    for time_ps, level in (format or Format(BAUD)).encode(list(pieces), start):
        bench.run_to(time_ps)
        bench.write("PDR1", level << 5)
    bench.run_to(start + (format or Format(BAUD)).duration_ps(list(pieces)))


def quiet_bench():
    bench = Bench()
    bench.write("PDR1", 0x20)
    bench.write("DDR1", 0x20)
    return bench


class PortTest(unittest.TestCase):
    def test_the_lines_are_high_from_the_start(self):
        for name, chip_input, chip_output in (("sio", "P16", "P15"), ("lin", "P04", "P03")):
            m = Machine()
            self.assertIsNone(m.pin(chip_input).level)
            port = m.serial(name)
            self.assertEqual(m.pin(chip_input).level, 1)
            self.assertEqual(m.pin(chip_output).level, 1)
            self.assertEqual(port.sent(9600), b"")

    def test_no_such_port(self):
        with self.assertRaisesRegex(ValueError, "'lin' and 'sio'"):
            Machine().serial("uart")
        with self.assertRaisesRegex(ValueError, "'lin' and 'sio'"):
            Machine().serial(["sio"])
        with self.assertRaisesRegex(ValueError, "'lin' and 'sio'"):
            Peer("uart", [], 9600)

    def test_what_is_sent_to_the_chip_moves_the_pin_at_its_times(self):
        bench = Bench()
        start = bench.time_ps
        end = bench.machine.serial("sio").rx(b"\x53", BAUD)
        self.assertEqual(end, start + 10 * BIT)
        levels = []
        for number in range(1, 11):
            bench.run_to(start + number * BIT - CYCLE)
            levels.append(bench.pin("P16").level)
            bench.run_to(start + number * BIT)
            levels.append(bench.pin("P16").level)
        # The end of each bit, and the beginning of the next one: 0 11001010 1
        self.assertEqual(levels, [0, 1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1])

    def test_one_after_the_other(self):
        bench = Bench()
        port, start = bench.machine.serial("sio"), bench.time_ps
        self.assertEqual(port.rx(b"a", BAUD), start + 10 * BIT)
        self.assertEqual(port.rx(b"b", BAUD), start + 20 * BIT)
        with self.assertRaisesRegex(ValueError, "busy until"):
            port.rx(b"c", BAUD, at=start + 20 * BIT - 1)
        self.assertEqual(port.rx(b"c", BAUD, at=start + 21 * BIT), start + 31 * BIT)
        with self.assertRaisesRegex(ValueError, "at must be"):
            port.rx(b"c", BAUD, at=start - 1)

    def test_more_than_the_machine_has_places_for(self):
        # 3,000 changes, and only 1,024 can wait
        bench = Bench()
        port, start = bench.machine.serial("sio"), bench.time_ps
        port.rx(b"\x55" * 300, BAUD)
        wrong = []
        for number in range(3000):
            bench.run_to(start + number * BIT + BIT // 2)
            if bench.pin("P16").level != number % 2:
                wrong.append(number)
        self.assertEqual(wrong, [])

    def test_it_leaves_places_for_the_test(self):
        bench = Bench()
        bench.machine.serial("sio").rx(b"\x55" * 300, BAUD)
        for number in range(600):
            bench.pin("P62").drive(number % 2, at=bench.time_ps + (number + 1) * CYCLE)

    def test_what_the_chip_sends(self):
        bench = quiet_bench()
        port, start = bench.machine.serial("sio"), bench.time_ps
        chip_sends(bench, b"ok")
        self.assertEqual(port.sent(BAUD), b"ok")
        self.assertEqual([frame.time_ps for frame in port.frames(BAUD)], [start, start + 10 * BIT])
        self.assertEqual({frame.drift_ps for frame in port.frames(BAUD)}, {0})
        self.assertEqual(port.sent(BAUD, since=start + 10 * BIT), b"k")

    def test_a_part_of_what_the_chip_sends(self):
        bench = quiet_bench()
        port, start = bench.machine.serial("sio"), bench.time_ps
        chip_sends(bench, b"abc")
        second, third = start + 10 * BIT, start + 20 * BIT
        # A frame belongs to the part in which it begins, the first moment of the part included.
        self.assertEqual(port.sent(BAUD, until=start), b"")
        self.assertEqual(port.sent(BAUD, until=start + 1), b"a")
        self.assertEqual(port.sent(BAUD, until=second), b"a")
        self.assertEqual(port.sent(BAUD, since=second, until=third), b"b")
        self.assertEqual(port.sent(BAUD, since=second, until=third + 1), b"bc")
        self.assertEqual(port.sent(BAUD, since=third + 10 * BIT), b"")

    def test_a_recording_that_changes_its_rate(self):
        bench, slow, fast = quiet_bench(), Format(1_250, parity="odd"), Format(BAUD)
        port, start = bench.machine.serial("sio"), bench.time_ps
        chip_sends(bench, b"slow\x00", format=slow)
        change = bench.time_ps
        chip_sends(bench, b"fast", format=fast)
        again = bench.time_ps
        chip_sends(bench, b"slow", format=slow)
        self.assertEqual(port.sent(slow, until=change), b"slow\x00")
        self.assertEqual(port.sent(fast, since=change, until=again), b"fast")
        self.assertEqual(port.sent(slow, since=again), b"slow")
        self.assertEqual(port.sent(slow, since=start, until=change), b"slow\x00")
        with self.assertRaises(SerialError):
            port.sent(slow)

    def test_a_byte_on_its_way_isnt_there_yet(self):
        bench = quiet_bench()
        port = bench.machine.serial("sio")
        chip_sends(bench, Cut(b"a", 5))
        self.assertEqual(port.sent(BAUD), b"")

    def test_a_bad_frame_doesnt_pass(self):
        bench = quiet_bench()
        port = bench.machine.serial("sio")
        chip_sends(bench, b"a", BadStop(0x62))
        self.assertEqual([frame.error for frame in port.frames(BAUD)], [None, "framing"])
        with self.assertRaisesRegex(SerialError, r"the chip sent 62 \(framing\) at 4\.604 ms"):
            port.sent(BAUD)

    def levels(self, bench, start, times):
        found = []
        for time_ps in times:
            bench.run_to(start + time_ps)
            found.append(bench.pin("P16").level)
        return found

    def test_changes_that_a_test_has_edited(self):
        bench, format = Bench(), Format(BAUD)
        port = bench.machine.serial("sio")
        changes = format.encode(0x0F)  # low, high from 1 to 5, low to 9, high
        self.assertEqual(changes, [(0, 0), (BIT, 1), (5 * BIT, 0), (9 * BIT, 1)])
        changes[1] = (BIT + 2 * CYCLE, 1)  # an edge that is late
        changes[2:2] = [(3 * BIT, 0), (3 * BIT + CYCLE, 1)]  # a glitch of one cycle
        bench.idle(7)
        port.rx(b"a", BAUD)
        start = port.rx(changes, lasts_ps=10 * BIT) - 10 * BIT  # after the byte before it
        self.assertEqual(start, 604_000_000 + 7 * CYCLE + 10 * BIT)
        end = port.rx(b"b", BAUD)  # and the next byte after it
        self.assertEqual(end, start + 20 * BIT)
        times = [0, BIT + CYCLE, BIT + 2 * CYCLE, 3 * BIT - CYCLE, 3 * BIT, 3 * BIT + CYCLE,
                 5 * BIT, 9 * BIT, 10 * BIT - CYCLE, 10 * BIT]
        self.assertEqual(self.levels(bench, start, times), [0, 0, 1, 1, 0, 1, 0, 1, 1, 0])

    def test_changes_at_a_time(self):
        bench = Bench()
        port, start = bench.machine.serial("sio"), bench.time_ps + 50 * CYCLE
        changes = [(CYCLE, 0), (3 * CYCLE, 1)]
        self.assertEqual(port.rx(changes, lasts_ps=3 * CYCLE, at=start), start + 3 * CYCLE)
        self.assertEqual(self.levels(bench, start, [0, CYCLE, 2 * CYCLE, 3 * CYCLE]), [1, 0, 0, 1])
        with self.assertRaisesRegex(ValueError, "at must be"):
            port.rx(changes, lasts_ps=3 * CYCLE, at=start)

    def test_changes_that_are_refused(self):
        port = Bench().machine.serial("sio")
        for changes, lasts_ps, why in (
            ([(5, 0), (4, 1)], 9, "doesn't come after"),
            ([(5, 0), (5, 1)], 9, "doesn't come after"),
            ([(-1, 0), (5, 1)], 9, "doesn't come after"),
            ([(5, 0)], 9, "must be high"),
            ([(5, 0), (6, 1)], 5, "lasts_ps must be"),
            ([(5, 0), (6, 1)], 9.0, "lasts_ps must be"),
            ([(5, None), (6, 1)], 9, "isn't a change"),
            ([(0.5, 0), (6, 1)], 9, "isn't a change"),
            ([(1, 0, 1)], 9, "isn't a change"),
        ):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, why):
                port.rx(changes, lasts_ps=lasts_ps)
        good = [(0, 0), (5, 1)]
        for arguments, settings in (((good,), {}), ((good, BAUD), {"lasts_ps": 9}),
                                    ((b"a",), {}), ((b"a", BAUD), {"lasts_ps": 9})):
            with self.assertRaises(TypeError):
                port.rx(*arguments, **settings)

    def test_nine_bits(self):
        bench, format = quiet_bench(), Format(BAUD, bits=9)
        port = bench.machine.serial("sio")
        chip_sends(bench, 0x153, format=format)
        self.assertEqual([frame.value for frame in port.frames(format)], [0x153])
        with self.assertRaisesRegex(ValueError, "use frames"):
            port.sent(format)

    def test_it_is_one_port_however_often_it_is_asked_for(self):
        m = echo()
        m.serial("sio").rx(b"x", BAUD)
        m.run_for(ms=5)
        self.assertEqual(m.serial("sio").sent(BAUD), b"x")

    def test_a_snapshot_has_both_directions(self):
        m = echo()
        m.serial("sio").rx(b"\x55" * 150, BAUD)
        m.run_for(ms=100)
        there, before = m.snapshot(), m.serial("sio").sent(BAUD)
        for _ in range(2):
            m.run_for(ms=510)
            self.assertEqual(m.serial("sio").sent(BAUD), b"\x55" * 150)
            m.restore(there)
            self.assertEqual(m.serial("sio").sent(BAUD), before)


class OnFrameTest(unittest.TestCase):
    def test_each_frame_at_its_end(self):
        bench = quiet_bench()
        start, heard = bench.time_ps, []
        port = bench.machine.serial("sio")
        port.on_frame(lambda m, frame: heard.append((m.time_ps - start, frame.value, frame.error)),
                      Format(BAUD, parity="even"))
        chip_sends(bench, 0x41, BadParity(0x42), BadStop(0x43), 0x44,
                   format=Format(BAUD, parity="even"))
        bench.idle(1)
        # A frame has 11 bits. The low stop bit is certain in its middle, 10.5 bits after the start.
        self.assertEqual(heard, [
            (11 * BIT, 0x41, None), (22 * BIT, 0x42, "parity"),
            (32 * BIT + BIT // 2, 0x43, "framing"), (45 * BIT, 0x44, None),
        ])

    def test_an_answer_and_something_that_repeats(self):
        """Both directions at once, and what is asked for meanwhile waits its turn."""
        m = echo()
        port, heard = m.serial("sio"), []

        def repeat(m):
            port.rx(b"tick", BAUD)
            m.at(m.time_ps + 100 * MS, repeat)

        def answer(m, frame):
            heard.append(frame.value)
            if frame.value == ord("t"):
                port.rx(b"!", BAUD)

        port.on_frame(answer, BAUD)
        m.at(m.time_ps + 1, repeat)
        m.run_for(ms=250)
        self.assertEqual(bytes(heard), b"tick!" * 3)
        self.assertEqual(port.sent(BAUD), b"tick!" * 3)

    def test_an_error_in_the_function_loses_no_other_frame(self):
        m = echo()
        port, heard = m.serial("sio"), []

        def listen(m, frame):
            heard.append(frame.value)
            if len(heard) == 1:
                raise KeyError("mine")

        port.on_frame(listen, BAUD)
        port.rx(b"abc", BAUD)
        with self.assertRaisesRegex(KeyError, "mine"):
            m.run_for(ms=20)
        m.run_for(ms=20)
        self.assertEqual(bytes(heard), b"abc")

    def test_a_snapshot_with_a_method_of_the_test(self):
        m, self.heard = echo(), []
        m.serial("sio").on_frame(self.hear, BAUD)
        m.serial("sio").rx(b"ab", BAUD)
        m.run_for(ms=6)
        there = m.snapshot()
        for _ in range(2):
            m.run_for(ms=10)
            m.restore(there)
        self.assertEqual(bytes(self.heard), b"abb")

    def hear(self, m, frame):
        self.heard.append(frame.value)

    def test_the_recording_cant_be_read_in_it(self):
        m = echo()
        port = m.serial("sio")
        port.on_frame(lambda m, frame: port.sent(BAUD), BAUD)
        port.rx(b"a", BAUD)
        with self.assertRaisesRegex(RuntimeError, "use on_frame"):
            m.run_for(ms=10)

    def test_it_needs_a_function(self):
        with self.assertRaises(TypeError):
            Machine().serial("sio").on_frame(None, BAUD)


class PeerTest(unittest.TestCase):
    def play(self, script, ms=1000, format=BAUD, m=None):
        m = m or echo()
        peer = Peer("sio", script, format)
        peer.attach(m)
        peer.finish(m, ms)
        return m, peer

    def test_a_conversation(self):
        asked = []

        def answer(data):
            asked.append(data)
            return data[::-1]

        m, peer = self.play([Send(b"abc"), Answer(3, answer), Expect(b"cba")])
        self.assertEqual(asked, [b"abc"])
        self.assertEqual(m.serial("sio").sent(BAUD), b"abccba")
        self.assertEqual(bytes(frame.value for frame in peer.received), b"abccba")
        self.assertTrue(peer.done)
        self.assertEqual(peer.waiting, "")
        self.assertFalse(m.report().unusual, m.report())

    def test_when_things_happen(self):
        # Each start bit is echoed within 25 cycles.
        m, peer = self.play([
            Send(b"a", after_ms=1), Expect(b"a"), Send(b"b", after_ms=2.5), Pause(3), Send(b"c"),
            Expect(b"bc"),
        ])
        start = 604_000_000
        a, b, c = (frame.time_ps for frame in peer.received)
        self.assertLessEqual(0, a - start - MS)
        self.assertLessEqual(a - start - MS, LATE)
        self.assertLessEqual(0, b - (a + 10 * BIT + 2_500_000_000))
        self.assertLessEqual(b - (a + 10 * BIT + 2_500_000_000), LATE)
        self.assertAlmostEqual(c, b + 10 * BIT + 3 * MS, delta=LATE)

    def test_an_answer_that_says_nothing(self):
        m, _ = self.play([Send(b"a"), Answer(1, lambda data: None), Send(b"b"), Expect(b"b")])
        self.assertEqual(m.serial("sio").sent(BAUD), b"ab")

    def test_another_rate(self):
        fast = Format(1_250, parity="even")
        m, peer = self.play([
            Send(b"a"), Expect(b"a"), Rate(fast), Send(b"b"), Expect(b"b"), Rate(BAUD),
            Send(b"c"), Expect(b"c"),
        ])
        self.assertEqual([frame.value for frame in peer.received], list(b"abc"))
        b = peer.received[1]
        self.assertEqual(b.end_ps - b.time_ps, 11 * 2 * BIT)

    def test_another_rate_without_a_gap(self):
        # 0.98: the chip's next byte begins before the end of the last one is due.
        for chip in (0.98, 1, 1.02):
            with self.subTest(chip):
                bench, fast = quiet_bench(), Format(5_000, bits=7, parity="odd")
                peer = Peer("sio", [
                    Expect(b"ab"), Rate(fast), Expect(b"c"), Rate(BAUD), Expect(b"d"),
                ], BAUD)
                peer.attach(bench.machine)
                slow = Format(BAUD / chip)
                chip_sends(bench, b"ab", format=slow)
                chip_sends(bench, b"c", format=fast)
                chip_sends(bench, b"d", format=slow)
                bench.idle(200)
                self.assertTrue(peer.done, peer.waiting)
                self.assertEqual(bytes(frame.value for frame in peer.received), b"abcd")

    def test_a_byte_from_before_the_rate_changed_is_kept(self):
        bench, fast = quiet_bench(), Format(5_000)
        peer = Peer("sio", [Pause(6), Rate(fast), Expect(b"ab")], BAUD)
        peer.attach(bench.machine)
        chip_sends(bench, b"a", Gap(10))
        chip_sends(bench, b"b", format=fast)
        bench.idle(20)
        self.assertTrue(peer.done, peer.waiting)

    def test_another_rate_after_a_frame_that_was_over_early(self):
        for pieces, stops, error in (
            ([Cut(0xFF, 0.3)], 1, "glitch"),
            ([BadStop(0x55)], 2, "framing"),
            ([Break(9.8)], 2, "break"),
        ):
            for bits in (10, 60, 300, 700, 1100):  # in hundredths, from the end of the frame's lows
                with self.subTest(error, bits=bits):
                    bench, format = quiet_bench(), Format(BAUD, stops=stops)
                    late = Format(BAUD).duration_ps(pieces) + bits * CYCLE
                    peer = Peer("sio", [Pause(Fraction(late, MS)), Rate(format)], format)
                    peer.attach(bench.machine)
                    chip_sends(bench, *pieces)
                    bench.idle(80)
                    chip_sends(bench, b"b", format=format)
                    bench.idle(2_000)
                    self.assertTrue(peer.done, peer.waiting)
                    self.assertEqual([frame.error for frame in peer.received], [error, None])
                    self.assertEqual(peer.received[1].value, ord("b"))

    def test_two_rates_in_a_row(self):
        bench = quiet_bench()
        peer = Peer("sio", [
            Expect(b"a"), Rate(1_250), Rate(Format(5_000, bits=5)), Rate(BAUD), Expect(b"b"),
        ], BAUD)
        peer.attach(bench.machine)
        chip_sends(bench, b"ab")
        bench.idle(200)
        self.assertTrue(peer.done, peer.waiting)

    def test_a_byte_from_before_two_rates_is_kept(self):
        bench, fast = quiet_bench(), Format(10_000)
        peer = Peer("sio", [Pause(1.2), Rate(400), Rate(fast), Expect(b"a")], fast)
        peer.attach(bench.machine)
        chip_sends(bench, b"a", format=fast)
        bench.idle(200)
        self.assertTrue(peer.done, peer.waiting)

    def test_a_byte_at_the_new_rate_that_begins_half_an_old_bit_early(self):
        """To the old rate its start bit is a glitch, which is over before the step is taken."""
        bench, fast = quiet_bench(), Format(10_000)
        pause = 750 * CYCLE - 3_000_000  # the step is taken at the next cycle
        peer = Peer("sio", [Pause(Fraction(pause, MS)), Rate(fast), Expect(b"c")], BAUD)
        peer.attach(bench.machine)
        bench.idle(700)
        chip_sends(bench, b"c", format=fast)
        bench.idle(200)
        self.assertTrue(peer.done, peer.waiting)

    def test_an_answer_takes_its_time(self):
        m, peer = self.play([Send(b"a"), Answer(1, bytes.upper, after_ms=2), Expect(b"A")])
        a, answer = peer.received
        self.assertAlmostEqual(answer.time_ps, a.end_ps + 2 * MS, delta=LATE)
        self.assertGreaterEqual(answer.time_ps, a.end_ps + 2 * MS)

    def test_a_script_waits_for_what_the_test_still_sends(self):
        self.play([Send(b"c"), Expect(b"abc")], m=self.with_a_byte(b"ab"))

    def test_a_second_stop_bit_that_is_missing_ends_the_run(self):
        bench = quiet_bench()
        peer = Peer("sio", [Expect(b"a")], Format(BAUD, stops=2))
        peer.attach(bench.machine)
        with self.assertRaisesRegex(SerialError, r"got 61 \(stop\)"):
            chip_sends(bench, b"ab")  # with one stop bit

    def test_it_plays_only_once(self):
        m, peer = self.play([Send(b"a"), Expect(b"a")])
        for machine in (echo(), m):
            with self.assertRaisesRegex(ValueError, "has begun its script already"):
                peer.attach(machine)
        with self.assertRaisesRegex(ValueError, "isn't attached to that machine"):
            peer.finish(echo())

    def test_over_a_reset(self):
        m = echo()
        peer = Peer("sio", [Send(b"a"), Expect(b"a"), Pause(5), Send(b"b"), Expect(b"b")], BAUD)
        peer.attach(m)
        m.run_for(ms=6)
        # At the next turn of the loop: STBC, bit 4, is the software reset.
        m.load({m.reg.pc: bytes((0x85, 0x08, 0x10))})
        with self.assertRaises(StopError):
            peer.finish(m)
        m.load(ECHO)
        peer.finish(m, allow="reset")
        self.assertEqual(m.serial("sio").sent(BAUD), b"ab")

    def test_trouble_that_the_script_makes(self):
        m, peer = echo(), Peer("sio", [Send([BadStop(0x41), Break(), Gap(5), 0x42])], BAUD)
        peer.attach(m)
        peer.finish(m)
        m.run_for(ms=1)
        self.assertEqual([frame.error for frame in peer.received], ["framing", "break", None])

    def test_a_wrong_byte_ends_the_run(self):
        m = echo()
        peer = Peer("sio", [Send(b"ab"), Expect(b"ax")], BAUD)
        peer.attach(m)
        with self.assertRaisesRegex(SerialError, "step 2 of 2 waits for 61 78 .* got 61 62: 62 at"):
            m.run_for(ms=20)
        self.assertFalse(peer.done)
        with self.assertRaisesRegex(SerialError, "61 78"):  # and it stays so
            peer.finish(m)
        m.run_for(ms=5)

    def test_a_bad_frame_ends_the_run(self):
        with self.assertRaisesRegex(SerialError, r"got 41 \(framing\)"):
            self.play([Send(BadStop(0x41)), Expect(b"A")])

    def test_a_wait_that_is_too_long(self):
        with self.assertRaisesRegex(
            SerialError, r"step 2 of 2 waits for 61 62 since 4\.604 ms, and has got 61, after 20 ms"
        ):
            self.play([Send(b"a"), Expect(b"ab", within_ms=20)])
        with self.assertRaisesRegex(SerialError, "waits for 2 bytes since .* got nothing, after 1"):
            self.play([Answer(2, bytes, within_ms=1)])

    def test_a_wait_that_is_just_long_enough(self):
        # The echo is complete with the middle of its stop bit, at 9.5 bits and at most 25 cycles.
        self.play([Expect(b"a", within_ms=3.9)], m=self.with_a_byte())
        with self.assertRaises(SerialError):
            self.play([Expect(b"a", within_ms=3.8)], m=self.with_a_byte())

    def with_a_byte(self, data=b"a"):
        m = echo()
        m.serial("sio").rx(data, BAUD)
        return m

    def test_a_wait_without_an_end(self):
        m = echo()
        peer = Peer("sio", [Expect(b"a", within_ms=None)], BAUD)
        peer.attach(m)
        m.run_for(ms=1500)
        with self.assertRaisesRegex(
            SerialError, "isn't over after 30 ms: step 1 of 1 waits for 61 since 0.604 ms"
        ):
            peer.finish(m, ms=30)
        m.serial("sio").rx(b"a", BAUD)
        peer.finish(m)

    def test_the_text_of_the_other_waits(self):
        m = echo()
        peer = Peer("sio", [Pause(5), Rate(9600)], BAUD)
        peer.attach(m)
        self.assertEqual(peer.waiting, "step 2 of 2 waits for 5.604 ms")
        peer.finish(m)
        peer = Peer("sio", [Send(b"a")], BAUD)
        peer.attach(m)
        self.assertRegex(peer.waiting, r"^the last bit goes out at \d+\.\d+ ms$")

    def test_an_empty_script(self):
        _, peer = self.play([])
        self.assertTrue(peer.done)

    def test_a_snapshot_in_the_middle(self):
        m = echo()
        peer = Peer("sio", [Send(b"ab"), Answer(2, bytes.upper), Expect(b"AB")], BAUD)
        peer.attach(m)
        m.run_for(ms=6)
        there, times = m.snapshot(), []
        for _ in range(2):
            peer.finish(m)
            times.append((m.time_ps, peer.received))
            m.restore(there)
            self.assertFalse(peer.done)
        self.assertEqual(times[0], times[1])

    def test_another_machine_takes_a_snapshot_between_two_waits(self):
        machines = []
        for _ in range(2):
            m = echo()
            peer = Peer("sio", [Expect(b"a", within_ms=None), Send(b"b"), Expect(b"b")], BAUD)
            peer.attach(m)
            machines.append((m, peer))
        (one, _), (other, peer) = machines
        one.run_for(ms=3)
        other.restore(one.snapshot())
        other.serial("sio").rx(b"a", BAUD)
        peer.finish(other)
        self.assertEqual(other.serial("sio").sent(BAUD), b"ab")

    def test_a_snapshot_with_another_script(self):
        def machine(script, baud=BAUD):
            m = echo()
            Peer("sio", script, baud).attach(m)
            return m

        script = [Expect(b"a", within_ms=None), Answer(1, bytes.upper)]
        snapshot = machine(script).snapshot()
        machine(script).restore(snapshot)
        for m in (
            machine([]),
            machine([script[0], Answer(1, bytes.lower)]),
            machine([Expect(b"b", within_ms=None), script[1]]),
            machine(script, 9600),
        ):
            with self.assertRaisesRegex(ValueError, "the snapshot has a script for port sio"):
                m.restore(snapshot)

    def test_a_snapshot_with_functions_at_another_rate(self):
        one, other = echo(), echo()
        one.serial("sio").on_frame(print, BAUD)
        other.serial("sio").on_frame(print, 9600)
        with self.assertRaisesRegex(ValueError, "the snapshot has a function for the frames"):
            other.restore(one.snapshot())

    def test_with_a_bench(self):
        bench = quiet_bench()
        peer = Peer("sio", [Expect(b"?"), Send(b"\x55")], BAUD)
        peer.attach(bench.machine)
        chip_sends(bench, b"?")
        self.assertEqual(bench.pin("P16").level, 0)  # the answer begins with the stop bit's end
        bench.idle(1001)  # what is due at the very end of a run is left to the next one
        self.assertTrue(peer.done)

    def test_a_mistake_in_a_script_is_found_at_once(self):
        for script in ([Send("a")], [Send(256)], [Expect(b"")], [Expect([300])], [Pause(-1)],
                       [Answer(0, bytes)], [Answer(1, None)], [Rate(0)], [b"a"],
                       [Send(b"a", after_ms=-1)], [Expect(b"a", within_ms=-1)],
                       [Rate(Format(9600, bits=7)), Send(b"\x80")]):
            with self.subTest(script), self.assertRaises((TypeError, ValueError)) as caught:
                Peer("sio", script, 9600)
            self.assertRegex(caught.exception.__notes__[0], r"in step \d of the script")

    def test_a_script_is_a_list(self):
        for script in ((step for step in [Pause(1)]), {Pause(1)}, Pause(1)):
            with self.assertRaisesRegex(TypeError, "a script must be a list of steps"):
                Peer("sio", script, 9600)

    def test_a_line_that_floats_stops_the_program(self):
        # What the port is for: without it nobody holds P16.
        with self.assertRaises(StopError) as caught:
            Machine(image=ECHO).run_for(ms=1)
        self.assertEqual(caught.exception.stop.reason, "pin-floating")


if __name__ == "__main__":
    unittest.main()
