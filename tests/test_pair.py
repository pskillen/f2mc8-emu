"""Two chips connected to each other. They run at 16 MHz, and the UART/SIO at 38,400 baud."""

import unittest
from unittest.mock import patch

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.pair import Pair
from f2mc8emu.sweep import sweep
from tests.test_devices import COUNTER, Follower
from tests.test_time import CYCLE, chip as test_chip

US = 10**6
MS = 10**9
BIT = 26 * US  # 104 pulses of 62.5 ns, times four
SERIAL = {"to_second": {"P15": "P16"}, "to_first": {"P15": "P16"}}

SET_UP = """
        .org 0xFFBE
        .db 0xA5, 0x96
        .org 0xFFFD
        .db 0
        .dw start
        .org 0x9000
start:  MOVW SP, #0x0480
        MOV 0x06, #0x60
        MOV 0x07, #0x1C
clock:  MOV A, 0x07
        AND A, #0xE0
        CMP A, #0xE0
        BNE clock
        MOV 0x56, #0x0C
        MOV A, #{rate}
        MOV 0x0FBF, A
        MOV A, #{prescaler}
        MOV 0x0FBE, A
        MOV 0x57, #0x78
        MOV 0x00, #0
        MOV 0x01, #0xFF
"""

# Each byte that comes goes to RAM from 0100 on, after the status with it, and P00 rises.
LISTEN = """
        MOVW IX, #0x0100
listen: MOV A, 0x58
        AND A, #0x3C
        BEQ listen
        MOV 0x00, #1
        MOV @IX+0, A
        MOV A, 0x5A
        MOV @IX+1, A
        MOV 0x57, #0x58
        MOV 0x57, #0x78
        INCW IX
        INCW IX
        JMP listen
"""

# Sends a byte once, about 1 ms later, and rests, also after a reset that keeps RAM.
SEND = """
        MOV A, 0x0100
        CMP A, #0xA5
        BEQ stop
        MOV A, #0xA5
        MOV 0x0100, A
        MOVW A, #0
wait:   INCW A
        MOVW IX, A
        MOVW A, #0x0800
        CMPW A
        MOVW A, IX
        BLO wait
        MOV 0x59, #{byte}
{then}
stop:   JMP stop
"""


def chip(body, *, rate=104, prescaler=4, **settings):
    m = Machine(image=assemble(SET_UP.format(rate=rate, prescaler=prescaler) + body), **settings)
    m.ram[0x0100:0x0110] = bytes(16)
    m.record_pins("P00", "P15")
    return m


def sender(byte, then="", **rate):
    return chip(SEND.format(byte=byte, then=then), **rate)


def rises(m, pin):
    return [change.time_ps for change in m.log if change.pin == pin and change.level == 1]


def falls(m, pin):
    return [change.time_ps for change in m.log if change.pin == pin and change.level == 0]


def heard(m):
    """The bytes that a listening chip has got, with their status."""
    data = m.ram.peek(0x0100, 16)
    return [(status, value) for status, value in zip(data[::2], data[1::2]) if status]


def start_of_byte(pair, m):
    while not (found := [t for t in falls(m, "P15") if t > MS]):
        pair.run_for(0.05)
    return found[0]


class CableTest(unittest.TestCase):
    """What two real chips on a cable would do, with either of them as the sender."""

    def pairs(self, byte, then="", **rate):
        for number in (0, 1):
            chips = [sender(byte, then, **rate), chip(LISTEN)]
            pair = Pair(*(chips if number == 0 else reversed(chips)), **SERIAL)
            with self.subTest("the first sends" if number == 0 else "the second sends"):
                # What the first hears comes 50 us late.
                yield pair, *chips, (0 if number == 0 else 50 * US)

    def test_a_byte_has_come_in_the_middle_of_its_stop_bit(self):
        for pair, sends, listens, delay in self.pairs(0x5A):
            begin = start_of_byte(pair, sends)
            pair.run_for(1)
            self.assertEqual(heard(listens), [(0x04, 0x5A)])
            took = rises(listens, "P00")[0] - delay - begin
            # 9.5 bits, a pulse until the receiver sees the start bit, and the program's loop
            self.assertGreater(took, 9.5 * BIT - 0.1 * US)
            self.assertLess(took, 9.75 * BIT + 3 * US)

    def test_clocks_that_differ(self):
        for sends_at, listens_at in ((3_920_000, 4_080_000), (4_080_000, 3_920_000)):
            for order in (1, -1):
                with self.subTest(sends_at=sends_at, order=order):
                    chips = (sender(0x5A, main_cr_hz=sends_at),
                             chip(LISTEN, main_cr_hz=listens_at))
                    pair = Pair(*chips[::order], **SERIAL)
                    begin = start_of_byte(pair, chips[0])
                    pair.run_for(1)
                    self.assertEqual(heard(chips[1]), [(0x04, 0x5A)])
                    # The first rise is the start bit and D0, by the sender's clock.
                    end = next(t for t in rises(chips[0], "P15") if t > begin)
                    self.assertLess(abs(end - begin - 2 * BIT * 4_000_000 / sends_at), 10)

    def test_a_reset_in_the_middle_of_a_byte_cuts_it(self):
        for pair, sends, listens, _ in self.pairs(0x00):
            begin = start_of_byte(pair, sends)
            pair.run_to(begin + 4 * BIT)
            sends.reset("pin")
            pair.run_for(60)
            # The start bit and three bits were low; the line is high from there on.
            self.assertEqual(heard(listens), [(0x04, 0xF8)])

    def test_a_new_rate_before_the_last_byte_has_left_spoils_it(self):
        slower = "        MOV A, #208\n        MOV 0x0FBF, A"
        for pair, sends, listens, _ in self.pairs(0x5A, slower):
            start_of_byte(pair, sends)
            pair.run_for(1)
            self.assertNotIn((0x04, 0x5A), heard(listens))
            self.assertTrue(heard(listens))

    def test_a_slow_byte_is_misread_at_the_receivers_own_time(self):
        # 9,615 baud: a bit is as long as four of the receiver's
        for pair, sends, listens, delay in self.pairs(0x00, prescaler=6):
            begin = start_of_byte(pair, sends)
            pair.run_to(begin + delay + 10 * BIT)
            self.assertEqual(heard(listens), [(0x08, 0x00)])  # no stop bit, long before the end
            took = rises(listens, "P00")[0] - delay - begin
            self.assertLess(abs(took - 9.6 * BIT), 6 * US)
            pair.run_for(2)
            self.assertNotIn(0x04, [status for status, value in heard(listens) if value == 0])


class Scripted:
    """The other machine as an object of one's own: it changes a line at given times."""

    lines = ("out", "in")

    def __init__(self, changes=()):
        self.time_ps, self.to_come, self.got, self.ran, self.cuts = 0, list(changes), [], [], 0

    def run_until(self, time_ps):
        self.time_ps = time_ps
        self.ran.append(time_ps)

    def take_changes(self):
        taken = [change for change in self.to_come if change[1] <= self.time_ps]
        self.to_come = self.to_come[len(taken):]
        return taken

    def give_changes(self, changes):
        self.got += [(self.time_ps, *change) for change in changes]

    def power_off(self):
        self.cuts += 1

    def save(self):
        return self.time_ps, list(self.to_come), list(self.got)

    def load(self, state):
        self.time_ps, to_come, got = state
        self.to_come, self.got = list(to_come), list(got)


BOTH_WAYS = {"to_second": {"out": "in"}, "to_first": {"out": "in"}}


class PairStepTest(unittest.TestCase):
    """The same steps as Machine.run_to, including what interrupts one."""

    def test_end_of_each_step(self):
        m, other = test_chip(COUNTER), test_chip(COUNTER)
        for machine in (m, other):
            machine.record_pins("P00")
        pair = Pair(m, Scripted())
        pair.run_to(m.time_ps)
        # Within one instruction, across several changes, then a quiet step.
        for delta in (1, 1, 70 * CYCLE, 1):
            end = pair.time_ps + delta
            other.run_to(end)
            pair.run_to(end)
            self.assertEqual((m.time_ps, m.instructions, m.log),
                             (other.time_ps, other.instructions, other.log))
        self.assertTrue(m.log)

    def test_a_log_left_in_the_core_must_count_before_running(self):
        m = test_chip(COUNTER)
        m.record_pins("P00")
        m.log_limit = 1
        pair = Pair(m, Scripted(), delay_us=1000)
        end = m.time_ps + 100 * CYCLE
        with patch.object(m, "_take_in", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                pair.run_to(end)
        before = m.instructions
        with self.assertRaisesRegex(StopError, "log-limit"):
            pair.run_to(end + MS)
        self.assertEqual(m.instructions, before)
        self.assertTrue(m.log)

    def test_a_watched_pin_and_a_planned_call(self):
        m, device = test_chip(COUNTER), Follower()
        device.attach(m, "P00")
        pair = Pair(m, Scripted(), delay_us=1000)
        pair.run_to(m.time_ps)
        pair.run_for(0.5)
        self.assertTrue(device.calls)
        calls = []
        m.at(m.time_ps, lambda chip: calls.append(chip.instructions))
        before = m.instructions
        pair.run_for(0.5)
        self.assertEqual(calls, [before])
        self.assertEqual(m.log, device.calls)

    def test_a_full_core_log_in_one_step(self):
        m = test_chip(COUNTER)
        m.record_pins("P00")
        pair = Pair(m, Scripted(), delay_us=100_000)
        pair.run_for(400)
        self.assertGreater(len(m.log), 4096)
        self.assertGreaterEqual(m.time_ps, pair.time_ps)

    def test_no_progress_on_an_allowed_stop(self):
        m = test_chip(".db 0x44")
        pair = Pair(m, Scripted())
        with self.assertRaises(StopError) as caught:
            pair.run_for(1, allow="undefined-opcode")
        self.assertEqual(caught.exception.stop.pc, 0x9000)


class PairTest(unittest.TestCase):
    def test_all_changes_keep_their_distances_and_come_in_time(self):
        edges = [("out", 7 * US * n + 3, n % 2) for n in range(100)]
        first, second = Scripted(edges), Scripted(edges)
        pair = Pair(first, second, **BOTH_WAYS)
        pair.run_for(1)
        self.assertEqual([entry[1:] for entry in second.got], [("in", t, v) for _, t, v in edges])
        self.assertEqual([entry[1:] for entry in first.got],
                         [("in", t + 50 * US, v) for _, t, v in edges])
        for m, ahead in (first, 5 * US), (second, 0):
            for now, _, time_ps, _ in m.got:
                self.assertGreaterEqual(time_ps - now, ahead)
        self.assertEqual((first.time_ps, second.time_ps, pair.time_ps), (MS, MS, MS))

    def test_a_longer_delay(self):
        edges = [("out", 7 * US * n + 3, n % 2) for n in range(100)]
        first, second = Scripted(edges), Scripted(edges)
        Pair(first, second, **BOTH_WAYS, delay_us=200).run_for(2)
        self.assertEqual([entry[2] for entry in first.got], [t + 200 * US for _, t, _ in edges])
        for m, ahead in (first, 20 * US), (second, 0):
            for now, _, time_ps, _ in m.got:
                self.assertGreaterEqual(time_ps - now, ahead)
        self.assertLess(len(first.ran), 15)

    def test_only_wired_lines_are_carried(self):
        first, second = Scripted([("out", 5, 0), ("in", 6, 0)]), Scripted([("out", 5, 0)])
        Pair(first, second, to_second={"out": "in"}).run_for(1)
        self.assertEqual((len(first.got), len(second.got)), (0, 1))

    def test_a_machine_with_an_object_of_ones_own(self):
        byte = [("out", 3 * MS, 0), ("out", 3 * MS + 9 * BIT, 1)]
        other = Scripted(byte)
        m = chip(LISTEN)
        pair = Pair(other, m, to_second={"out": "P16"}, to_first={"P15": "in"})
        self.assertEqual(pair.machines, (m,))
        there = pair.snapshot()
        for _ in range(2):
            pair.run_for(4)
            self.assertEqual(heard(m), [(0x04, 0x00)])
            self.assertEqual([entry[3] for entry in other.got][-1], 1)
            pair.restore(there)
            self.assertEqual((pair.time_ps, heard(m), other.got), (0, [], []))
        pair.power_cut()
        self.assertEqual(other.cuts, 1)

    def test_stopping_on_the_way_makes_no_difference(self):
        # Both programs wait in short loops; the next test has a long instruction.
        results = []
        for step in (5, 0.013):
            chips = sender(0x5A), chip(LISTEN)
            pair = Pair(*chips, **SERIAL)
            while pair.time_ps < 5 * MS:
                pair.run_for(step)
            results.append((heard(chips[1]), falls(chips[0], "P15"), rises(chips[1], "P00")))
        self.assertEqual(results[0], results[1])

    def test_how_late_an_edge_can_be_after_a_stop(self):
        """docs/pair.md: less than the instruction in which the second machine had stopped."""
        late = []

        divide = "loop:   MOVW A, #0x1234\n        MOVW A, #3\n        DIVU A\n        JMP loop"
        chips = sender(0x5A), chip(divide)
        pair = Pair(*chips, **SERIAL)
        pair.run_for(4)
        edges = [t for t in falls(chips[0], "P15") + rises(chips[0], "P15") if t > MS]
        chips = sender(0x5A), chip(divide)
        pair = Pair(*chips, **SERIAL)
        pair.run_to(min(edges) - 100 * US)
        there = pair.snapshot()
        side = pair._sides[1]
        give = side.give_changes

        def watched(changes):
            late.extend(side.time_ps - time_ps for _, time_ps, _ in changes)
            give(changes)

        side.give_changes = watched
        for edge in edges:
            for before in range(0, 1_250_000, 62_500):
                pair.restore(there)
                pair.run_to(edge - before)
                pair.run_to(edge + 100 * US)
        self.assertGreater(max(late), 0)
        self.assertLess(max(late), 17 * 62_500)

    def test_both_lose_their_power_at_the_same_time(self):
        for order in (1, -1):
            sends, listens = sender(0x00), chip(LISTEN)
            pair = Pair(*(sends, listens)[::order], **SERIAL)
            begin = start_of_byte(pair, sends)
            pair.run_to(begin + 2 * BIT)
            pair.power_cut(unknown="old")
            for m in (sends, listens):
                self.assertEqual(m.log[-1].pin if m is sends else "P15", "P15")
                self.assertLess(m.reset_ps - pair.time_ps, 2 * US)
            # Nothing of the byte comes in afterwards, not even its end.
            listens.ram[0x0100:0x0110] = bytes(16)
            sends.ram[0x0100] = 0xA5
            pair.run_for(80)
            self.assertEqual(heard(listens), [])

    def test_a_line_that_nothing_drives_is_high(self):
        m, other = chip(LISTEN), Scripted()
        Pair(other, m, to_second={"out": "P16"})
        self.assertEqual(m.pin("P16").level, 1)
        m = chip(LISTEN)
        Pair(m, chip("stop:   JMP stop"), **SERIAL).run_for(1)
        self.assertEqual(m.pin("P16").level, 1)

    def test_a_level_from_before_is_there(self):
        first = chip("        MOV 0x00, #0\nstop:   JMP stop")
        first.pin("P16").pull(1)
        first.run_for(ms=1)
        pair = Pair(first, chip(LISTEN), to_second={"P00": "P16"})
        pair.run_for(1)
        self.assertEqual(pair.second.pin("P16").level, 0)

    def test_who_was_in_trouble(self):
        broken = Machine(image={0x9000: b"\xff", 0xFFFD: b"\0\x90\0", 0xFFBE: b"\xa5\x96"})
        pair = Pair(chip(LISTEN), broken, **SERIAL)
        with self.assertRaises(StopError) as caught:
            pair.run_for(1)
        self.assertIn("raised in the second machine of a pair", caught.exception.__notes__)

    def test_a_reset_by_the_program_has_to_be_allowed(self):
        def resetting():
            return chip("        MOV 0x08, #0x10\nstop:   JMP stop")
        with self.assertRaisesRegex(StopError, "reset"):
            Pair(resetting(), chip(LISTEN), **SERIAL).run_for(50)
        pair = Pair(resetting(), chip(LISTEN), **SERIAL)
        pair.run_for(50, allow="reset")
        self.assertGreaterEqual(pair.first.time_ps, 50 * MS)

    def test_what_cant_be_a_pair(self):
        m, other = Machine(), Machine()
        for wrong in (dict(delay_us=0), dict(delay_us="50"), dict(to_second={"P15": "PX"}),
                      dict(to_first={"PX": "P16"}), dict(to_first={"P15": "P16", "P14": "P16"})):
            with self.subTest(wrong), self.assertRaises(ValueError):
                Pair(m, other, **wrong)
        with self.assertRaises(ValueError):
            Pair(m, m)
        with self.assertRaisesRegex(ValueError, "Scripted has no line 'P15'"):
            Pair(Scripted(), m, to_second={"P15": "P16"})
        with self.assertRaises(ValueError):
            Pair(m, other).run_for(-1)

    def test_a_sweep_of_a_pair(self):
        chips = sender(0x5A), chip(LISTEN)
        pair = Pair(*chips, **SERIAL)

        def check(pair):
            pair.run_for(80)
            self.assertEqual(heard(chips[1])[-1], (0x04, 0x5A))

        def cut(pair, unknown):
            pair.power_cut(unknown=unknown)
            for m in chips:
                m.ram[0x0100:0x0110] = bytes(16)

        begin = pair.time_ps
        found = sweep(pair, done=lambda pair: heard(chips[1]), check=check, cut=cut, points=5,
                      flash=False)
        self.assertEqual(len(found.cuts), 5)
        self.assertFalse(found.failures, found)
        self.assertEqual(pair.time_ps, begin)
