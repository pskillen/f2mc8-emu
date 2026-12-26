"""The LIN-UART in operating mode 0.

The numbers are worked out here from the pages of MN702-00009, not taken from the emulator. A bit
takes v + 1 cycles of the machine clock, v being the reload value (p. 215). Where the manual leaves
something open, a test names the entry of docs/assumptions.md that settles it.
"""

import itertools
import random
import re
import unittest
from fractions import Fraction
from pathlib import Path

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

US = 1_000_000  # in picoseconds
CYCLE = 62_500  # at 16 MHz
SECOND = 10**12

PEN, ODD, TWO_STOPS, EIGHT, AD, CRE, RXE, TXE = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01
REST, UPCL, SOE = 0x08, 0x04, 0x01
PE, ORE, FRE, RDRF, TDRE, MSB_FIRST, RIE, TIE = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01
RBI, TBI = 0x02, 0x01
RECEPTION, TRANSMISSION = 7, 8  # requests, 002-04627 p. 56
SAMPLES, AFTER_STOP, START, DISTURBED, AFTER_ERROR = range(35, 40)  # assumptions


def fast(v=None, scr=EIGHT | RXE | TXE, **settings):
    """A bench at 16 MHz with SIN high, SOT on, and both counters loaded with v just now."""
    bench = Bench(**settings)
    bench.write("PLLC", 0x60)
    bench.write("SYCC", 0x1C)  # p. 28: the PLL, not divided
    bench.idle(ms=0.257)
    bench.write("AIDRL", 0x10)
    bench.pin("P04").pull(1)
    if v is not None:
        bench.write("BGR1", v >> 8)
        bench.write("BGR0", v & 0xFF)
    bench.write("SMR", SOE)
    bench.write("SCR", scr)
    return bench


def levels_of(byte, *, bits=8, parity=None, stops=1, msb_first=False, stop_level=1):
    """The bits of a frame in the order in which they go over the line: p. 223 and 224."""
    data = [byte >> n & 1 for n in range(bits)]
    if msb_first:
        data.reverse()
    check = [] if parity is None else [(sum(data) + (parity == "odd")) % 2]
    return [0, *data, *check, *[stop_level] * stops]


def edges_of(levels, start, bit):
    """[(time, level)] of the changes that a row of bits makes on a line that was high."""
    changes, level = [], 1
    for n, new in enumerate(levels):
        if new != level:
            changes.append((int(start + n * bit), new))
        level = new
    return changes


def put(bench, levels, start, bit):
    """The board sends these bits to SIN."""
    for time_ps, level in edges_of(levels, start, bit):
        bench.pin("P04").drive(level, at=time_ps)


def log_of(machine):
    return [(change.time_ps, change.level) for change in machine.log if hasattr(change, "pin")]


class RegisterTest(unittest.TestCase):
    def assertStops(self, access, reason, detail=None):
        with self.assertRaises(StopError) as caught:
            access()
        self.assertEqual(caught.exception.stop.reason, reason)
        if detail is not None:
            self.assertEqual(caught.exception.stop.detail, detail)

    def test_reset_values(self):
        """P. 244 to 257. AIDRL keeps SIN low, so RBI is 0."""
        bench = Bench()
        values = {"SCR": 0, "SMR": 0, "SSR": TDRE, "RDR": 0, "ECCR": TBI, "BGR1": 0, "BGR0": 0}
        for name, value in values.items():
            with self.subTest(name):
                self.assertEqual(bench.read(name), value)
        self.assertEqual(bench.read("ESCR", rmw=True), 0x44)  # SIOP, and LBD by p. 252
        self.assertEqual(bench.requests, set())
        self.assertIsNone(bench.pin("P03").output)
        self.assertEqual(bench.machine.notes, {})

    def test_every_value(self):
        """What is kept, what reads as 0 or 1, and what stops and changes nothing."""
        kept = {"SCR": 0xFB, "SMR": 0x01, "SSR": 0x07, "ESCR": 0xB4, "ECCR": 0}
        always = {"SSR": TDRE, "ESCR": 0x40, "ECCR": TBI}
        # OTO is a bit for the external clock, and has to be 0 without it: p. 235 and 246.
        unbuilt = {"SMR": 0xD2, "ESCR": 0x08}
        forbidden = {"SMR": 0x20, "ESCR": 0x03, "ECCR": 0xC4}
        for name in kept:
            bench = Bench()
            for value in range(0x100):
                with self.subTest(name, value=value):
                    before = bench.read(name, rmw=True)
                    if value & unbuilt.get(name, 0):
                        mask = 0xF2 if name == "SMR" and value & 0x10 else unbuilt[name]
                        self.assertStops(lambda: bench.write(name, value), "unbuilt-mode",
                                         value & mask)
                    elif value & forbidden.get(name, 0):
                        self.assertStops(lambda: bench.write(name, value), "reserved-setting",
                                         value & forbidden[name])
                    else:
                        bench.write(name, value)
                        before = value & kept[name] | always.get(name, 0)
                    self.assertEqual(bench.read(name, rmw=True), before)

    def test_a_plain_read_of_escr_shows_the_line(self):
        """P. 234 and 253: SIOP is the level of SIN, whatever was written, and nothing changes."""
        bench = fast(99)
        for held in (0x00, 0x04, 0xB0):
            bench.write("ESCR", held)
            for level in (0, 1):
                bench.pin("P04").drive(level)
                self.assertEqual(bench.read("ESCR"), held & 0xB0 | level << 2)
                self.assertEqual(bench.read("ESCR", rmw=True), held | 0x40)
        bench.pin("P04").release()
        bench.pin("P04").pull(None)
        self.assertStops(lambda: bench.read("ESCR"), "pin-floating")
        self.assertEqual(bench.read("ESCR", rmw=True), 0xF0)
        bench.write("AIDRL", 0)  # switched off, it is low whatever is on the pin
        self.assertEqual(bench.read("ESCR"), 0xB0)

    def test_reads_that_stop(self):
        bench = Bench()
        for name in ("RDR", "TDR"):  # p. 251
            self.assertStops(lambda: bench.read(name, rmw=True), "reserved-setting", 0xFF)

    def test_the_address_bit(self):
        """P. 259: a plain read gives that of the last byte received in mode 1, of which there is
        none; a bit instruction gives the one that was written."""
        bench = Bench()
        bench.write("SCR", 0xFF)
        self.assertEqual(bench.read("SCR"), 0xFF & ~AD & ~CRE)
        self.assertEqual(bench.read("SCR", rmw=True), 0xFF & ~CRE)

    def test_the_flags_are_read_only(self):
        """P. 248 and 249."""
        bench = fast(99)
        bench.write("SSR", 0xF0)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.write("TDR", 0)
        bench.write("SSR", 0xFF)
        self.assertEqual(bench.read("SSR"), MSB_FIRST | RIE | TIE)

    def test_one_address_for_two_registers(self):
        """P. 250: what is written to TDR isn't what RDR gives."""
        bench = fast(99)
        bench.write("TDR", 0x77)
        self.assertEqual(bench.read("RDR"), 0)
        self.assertFalse(bench.read("SSR") & TDRE)  # reading doesn't touch the byte in TDR


class CounterTest(unittest.TestCase):
    def count(self, bench):
        return bench.read("BGR1") << 8 | bench.read("BGR0")

    def test_it_counts_from_v_to_0(self):
        """P. 215: v + 1 cycles. The circuit on p. 214 loads the counter at 0."""
        bench = fast(100)
        for cycle in range(350):
            self.assertEqual(self.count(bench), 100 - cycle % 101)
            bench.idle(1)

    def test_restart(self):
        """The drawing on p. 220: 100 in the first cycle after the write, 90 in the eleventh."""
        bench = fast(100)
        bench.idle(66)
        self.assertEqual(self.count(bench), 34)
        bench.write("SMR", REST | SOE, cycles=1)
        self.assertEqual(self.count(bench), 100)
        bench.idle(10)
        self.assertEqual(self.count(bench), 90)
        self.assertEqual(bench.read("SMR"), SOE)
        bench.write("SMR", UPCL | SOE)
        self.assertEqual(self.count(bench), 100)
        self.assertEqual(bench.machine.assumed.get(DISTURBED, 0), 0)

    def test_no_reload_value(self):
        """P. 215: with 0 the counter stops, here at the end of its round."""
        bench = fast(100)
        bench.idle(50)
        bench.write("BGR0", 0)
        self.assertEqual(self.count(bench), 50)
        bench.idle(50)
        self.assertEqual(self.count(bench), 0)
        bench.idle(1000)
        self.assertEqual(self.count(bench), 0)
        bench.write("TDR", 0x00)
        bench.idle(1000)
        self.assertEqual((bench.read("SSR"), bench.pin("P03").output), (0, 1))
        bench.write("SMR", UPCL | SOE)
        bench.write("BGR0", 30)
        self.assertEqual(self.count(bench), 30)
        bench.idle(31)
        self.assertEqual(self.count(bench), 30)

    def test_a_new_value_waits_for_the_end_of_the_round(self):
        """P. 219 has no restart by a write, and p. 208 a new rate from the next start on."""
        bench = fast(100)
        bench.idle(40)
        bench.write("BGR0", 200)
        self.assertEqual(self.count(bench), 60)
        bench.idle(61)
        self.assertEqual(self.count(bench), 200)

        bench = fast(100)
        bench.idle(101 * 3 + 40)
        bench.write("BGR0", 9)
        for cycle in range(61):
            self.assertEqual(self.count(bench), 60 - cycle)
            bench.idle(1)
        for cycle in range(35):
            self.assertEqual(self.count(bench), 9 - cycle % 10)
            bench.idle(1)

    def test_both_bytes_of_a_word(self):
        """P. 257 allows MOVW, which begins with the high byte."""
        for time in (0, 4):
            bench = fast()
            bench.idle(17)
            bench.write("BGR1", 0x86, cycles=time)  # bit 7 isn't there
            bench.write("BGR0", 0x82)
            self.assertEqual(self.count(bench), 1666)
            bench.idle(1666)
            self.assertEqual(self.count(bench), 0)
            bench.idle(1)
            self.assertEqual(self.count(bench), 1666)


class SendingTest(unittest.TestCase):
    def test_a_byte_to_the_picosecond(self):
        """The counter was loaded just now, so the start bit comes a whole bit later."""
        for v in (1666, 416):
            with self.subTest(v=v):
                bench = fast(v)
                bench.machine.record_pins("P03")
                began = bench.time_ps
                bit = (v + 1) * CYCLE
                bench.idle(700)  # less than a bit at 9600 baud, more at 38400
                bench.write("TDR", 0xA5)
                bench.idle(12 * (v + 1))
                start = began + (1 if v == 1666 else 2) * bit
                self.assertEqual(log_of(bench.machine),
                                 [(start + n * bit, level) for n, level in
                                  ((0, 0), (1, 1), (2, 0), (3, 1), (4, 0), (6, 1), (7, 0), (8, 1))])

    def test_the_drawing_with_parity(self):
        """P. 226: 1011000 and even parity 1, odd parity 0. All seven data bits and the check."""
        for parity, scr, check in (("even", PEN, 1), ("odd", PEN | ODD, 0)):
            bench = fast(99, scr | TXE)
            bench.machine.record_pins("P03")
            bench.write("TDR", 0b0001101)
            bench.idle(100)
            seen = []
            for _ in range(11):
                bench.idle(50)
                seen.append(bench.pin("P03").output)
                bench.idle(50)
            self.assertEqual(seen, [0, 1, 0, 1, 1, 0, 0, 0, check, 1, 1])
            self.assertEqual(seen[:10], levels_of(0b0001101, bits=7, parity=parity))

    def test_every_format(self):
        """P. 223 and 224. TBI is 0 for as long as the frame, p. 256."""
        for bits, parity, stops, msb_first in (
            (bits, parity, stops, msb_first) for bits in (7, 8) for parity in (None, "even", "odd")
            for stops in (1, 2) for msb_first in (False, True)
        ):
            with self.subTest(bits=bits, parity=parity, stops=stops, msb_first=msb_first):
                bench = fast(9, TXE | scr_of(bits, parity, stops))
                bench.machine.record_pins("P03")
                bench.write("SSR", MSB_FIRST if msb_first else 0)
                start = bench.time_ps + 10 * CYCLE
                first, second = (levels_of(byte, bits=bits, parity=parity, stops=stops,
                                           msb_first=msb_first) for byte in (0x9C, 0x35))
                length = 10 * len(first)
                self.assertEqual(length, 10 * (1 + bits + (parity is not None) + stops))
                bench.write("TDR", 0x9C)
                bench.idle(10)
                bench.write("TDR", 0x35)
                for _ in range(2):  # the second byte follows the first one at once
                    bench.idle(length - 1)
                    self.assertEqual(bench.read("ECCR") & TBI, 0)
                    bench.idle(1)
                self.assertEqual(bench.read("ECCR") & TBI, TBI)
                levels = first + second
                self.assertEqual(log_of(bench.machine), edges_of(levels, start, 10 * CYCLE))

    def test_when_tdre_goes_up(self):
        """P. 211: as sending starts. By the drawing there it could be a bit later: entry 37."""
        bench = fast(99)
        self.assertEqual(bench.requests, set())
        bench.write("SSR", TIE)
        self.assertEqual(bench.requests, {TRANSMISSION})  # p. 207: at once, as TDRE is 1
        bench.idle(20)
        bench.write("TDR", 0x55)
        self.assertEqual((bench.read("SSR"), bench.requests), (TIE, set()))
        self.assertEqual(bench.read("ECCR") & TBI, TBI)
        bench.idle(79)
        self.assertEqual((bench.read("SSR"), bench.requests), (TIE, set()))
        self.assertEqual(bench.pin("P03").output, 1)
        bench.idle(1)
        self.assertEqual((bench.read("SSR"), bench.requests), (TIE | TDRE, {TRANSMISSION}))
        self.assertEqual((bench.pin("P03").output, bench.read("ECCR") & TBI), (0, 0))
        self.assertEqual(bench.machine.assumed[START], 1)
        bench.write("SSR", 0)
        self.assertEqual(bench.requests, set())

    def test_a_write_that_ends_as_the_counter_is_loaded(self):
        """The write comes first, so its byte starts right there; a cycle later it waits."""
        for before, wait in ((96, 0), (97, 99), (95, 1)):
            bench = fast(99)
            bench.machine.record_pins("P03")
            bench.idle(before)
            bench.write("TDR", 0, cycles=4)
            written = bench.time_ps
            bench.idle(100)
            self.assertEqual(log_of(bench.machine)[0], (written + wait * CYCLE, 0))

    def test_bytes_without_a_gap(self):
        """P. 211: the second start bit follows the stop bit. Up to its end is soon enough."""
        for early, gap in ((900, 0), (1, 0), (-1, 100)):
            bench = fast(99)
            bench.machine.record_pins("P03")
            bench.write("TDR", 0xFF)
            bench.idle(100)
            start = bench.time_ps
            bench.idle(1000 - early)
            bench.write("TDR", 0xFF)
            bench.idle(1200)
            second = 1000 + gap
            self.assertEqual(log_of(bench.machine), [
                (start + n * CYCLE, level)
                for n, level in ((0, 0), (100, 1), (second, 0), (second + 100, 1))])

    def test_it_waits_for_txe(self):
        """P. 225: a byte is sent if sending is enabled."""
        bench = fast(99, EIGHT)
        bench.machine.record_pins("P03")
        bench.write("TDR", 0x00)
        bench.idle(1050)
        self.assertEqual((log_of(bench.machine), bench.read("SSR")), ([], 0))
        bench.write("SCR", EIGHT | TXE)
        now = bench.time_ps
        bench.idle(1000)
        self.assertEqual(log_of(bench.machine),
                         [(now + 50 * CYCLE, 0), (now + 950 * CYCLE, 1)])

    def test_the_pin(self):
        """P. 247: with SOE it is SOT whatever the port says, without it a port pin."""
        bench = fast(99)
        self.assertEqual(bench.pin("P03").output, 1)
        bench.write("DDR0", 0x08)
        self.assertEqual(bench.pin("P03").output, 1)
        bench.write("SMR", 0)
        self.assertEqual(bench.pin("P03").output, 0)
        bench.write("TDR", 0x00)
        bench.idle(150)
        bench.write("PDR0", 0x08)
        self.assertEqual(bench.pin("P03").output, 1)
        bench.write("SMR", SOE)  # in the middle of the start bit
        self.assertEqual(bench.pin("P03").output, 0)
        bench.idle(900)
        self.assertEqual(bench.pin("P03").output, 1)

    def test_it_takes_the_pin_with_a_level(self):
        """The port has the line high before, so nothing on the board sees SOE being set."""
        bench = fast(99)
        bench.write("SMR", 0)
        bench.write("PDR0", 0x08)
        bench.write("DDR0", 0x08)
        bench.machine.record_pins("P03")
        bench.write("SMR", SOE)
        bench.idle(10)
        self.assertEqual(bench.machine.log, [])
        start = bench.time_ps
        for name, value in (("SMR", 0), ("PDR0", 0), ("SMR", SOE)):
            bench.write(name, value, cycles=1)
        self.assertEqual(log_of(bench.machine), [(start + 2 * CYCLE, 0), (start + 3 * CYCLE, 1)])

    def test_a_standing_counter_sends_nothing(self):
        bench = fast()
        bench.write("TDR", 0x00)
        bench.idle(5000)
        self.assertEqual((bench.read("SSR"), bench.pin("P03").output), (0, 1))
        bench.write("BGR0", 9)
        bench.idle(9)
        self.assertEqual(bench.pin("P03").output, 1)
        bench.idle(1)
        self.assertEqual(bench.pin("P03").output, 0)


def scr_of(bits, parity, stops):
    return ((EIGHT if bits == 8 else 0) | (TWO_STOPS if stops == 2 else 0) |
            {None: 0, "even": PEN, "odd": PEN | ODD}[parity])


class ReceivingTest(unittest.TestCase):
    def test_when_rdrf_goes_up(self):
        """P. 209 and 226: at the first stop bit, with two as well. The counter begins with the
        falling edge, p. 219, wherever it was. That is seen by the next cycle's edge; then it is the
        middle of the bit and two cycles: entry 35."""
        for v, stops in ((1666, 1), (1666, 2), (416, 1), (99, 2), (4, 1)):
            with self.subTest(v=v, stops=stops):
                bench = fast(v, scr_of(8, None, stops) | RXE)
                bench.write("SSR", RIE)
                bench.idle(v // 3)
                put(bench, levels_of(0x5A), bench.time_ps, (v + 1) * CYCLE)
                bench.idle(1 + 9 * (v + 1) + (v + 1) // 2 + 1)
                self.assertEqual((bench.read("SSR"), bench.requests), (TDRE | RIE, set()))
                bench.idle(1)
                self.assertEqual((bench.read("SSR"), bench.requests),
                                 (TDRE | RIE | RDRF, {RECEPTION}))
                self.assertEqual(bench.read("RDR"), 0x5A)
                self.assertEqual((bench.read("SSR"), bench.requests), (TDRE | RIE, set()))
                self.assertEqual(bench.read("RDR"), 0x5A)
                self.assertEqual(bench.machine.assumed.get(SAMPLES, 0), 0)

    def test_an_edge_inside_a_cycle(self):
        """The bit begins with the first cycle that begins after the edge. One that begins at the
        same moment is too early to see it, as for any other sample: entry 35."""
        for late, first in ((-1, 0), (0, 1), (1, 1), (CYCLE - 1, 1), (CYCLE, 2)):
            bench = fast(99)
            put(bench, levels_of(0xFF), bench.time_ps + 10 * CYCLE + late, 100 * CYCLE)
            bench.idle(10 + first + 951)
            self.assertFalse(bench.read("SSR") & RDRF)
            bench.idle(1)
            self.assertTrue(bench.read("SSR") & RDRF)

    def test_five_samples(self):
        """P. 202: the majority of five. The falling edge is seen at 1, so bit 0 begins at 101,
        and they are at 149 to 153. A level that changes at such a moment is too late for it."""
        for high_from in range(145, 157):
            for high_to in (high_from + 1, high_from + 2, high_from + 3, 400):
                bench = fast(99)
                start = bench.time_ps
                for cycle, level in ((0, 0), (high_from, 1), (high_to, 0), (900, 1)):
                    bench.pin("P04").drive(level, at=start + cycle * CYCLE)
                bench.idle(1000)
                highs = sum(high_from < at <= high_to for at in range(149, 154))
                with self.subTest(high_from=high_from, high_to=high_to):
                    self.assertEqual(bench.read("RDR") & 1, highs >= 3)
                    self.assertEqual(bench.machine.assumed.get(SAMPLES, 0),
                                     int(0 < highs < 5))

    def test_no_start_bit(self):
        """P. 260: a start bit is one if the line is low when it is sampled. RBI is 1 then."""
        for length, begun in ((50, False), (51, True)):  # the third sample is at 51
            bench = fast(99)
            start = bench.time_ps
            put(bench, [0], start, CYCLE)
            bench.pin("P04").drive(1, at=start + length * CYCLE)
            self.assertEqual(bench.read("ECCR"), RBI | TBI if bench.pin("P04").level else TBI)
            bench.idle(1)
            self.assertEqual(bench.read("ECCR"), TBI)
            bench.idle(52)
            self.assertEqual(bench.read("ECCR"), TBI if begun else TBI | RBI)
            bench.idle(1000)
            self.assertEqual(bench.read("SSR"), TDRE | (RDRF if begun else 0))
            self.assertEqual(bench.read("ECCR"), RBI | TBI)

    def test_every_format_and_wrong_parity(self):
        """P. 223 to 226, and p. 250: bit 7 of a byte of seven bits is 0."""
        for bits, parity, stops, msb_first in (
            (bits, parity, stops, msb_first) for bits in (7, 8) for parity in (None, "even", "odd")
            for stops in (1, 2) for msb_first in (False, True)
        ):
            for byte, spoilt in ((0x9C, False), (0x35, True)):
                if spoilt and parity is None:
                    continue
                bench = fast(20, RXE | scr_of(bits, parity, stops))
                bench.write("SSR", MSB_FIRST if msb_first else 0)
                levels = levels_of(byte, bits=bits, parity=parity, stops=stops,
                                   msb_first=msb_first)
                levels[1 + bits] ^= spoilt
                put(bench, levels, bench.time_ps, 21 * CYCLE)
                bench.idle(21 * 13)
                with self.subTest(bits=bits, parity=parity, stops=stops, msb_first=msb_first):
                    self.assertEqual(bench.read("SSR") & ~MSB_FIRST,
                                     TDRE | RDRF | (PE if spoilt else 0))
                    self.assertEqual(bench.read("RDR"), byte & (0x7F if bits == 7 else 0xFF))

    def test_overrun(self):
        """P. 206 and the drawing on p. 210. That RDR has the second byte is entry 39."""
        bench = fast(99)
        bench.write("SSR", RIE)
        put(bench, levels_of(0x11) + levels_of(0x22), bench.time_ps, 100 * CYCLE)
        bench.idle(1952)
        self.assertEqual(bench.read("SSR"), TDRE | RIE | RDRF)
        bench.idle(1)
        self.assertEqual(bench.read("SSR"), TDRE | RIE | RDRF | ORE)
        self.assertEqual(bench.read("RDR"), 0x22)
        self.assertEqual(bench.machine.assumed[AFTER_ERROR], 1)
        # P. 207: reading RDR clears RDRF alone, so the request stays until CRE is written.
        self.assertEqual((bench.read("SSR"), bench.requests), (TDRE | RIE | ORE, {RECEPTION}))
        bench.write("SCR", EIGHT | RXE | TXE)
        self.assertEqual(bench.read("SSR"), TDRE | RIE | ORE)
        bench.write("SCR", EIGHT | RXE | TXE | CRE)
        self.assertEqual((bench.read("SSR"), bench.requests), (TDRE | RIE, set()))

    def test_bytes_that_are_read_in_time(self):
        """Two without a gap. The first can be read until the second is there."""
        bench = fast(99)
        put(bench, levels_of(0x11) + levels_of(0x22), bench.time_ps, 100 * CYCLE)
        bench.idle(1952)
        self.assertEqual(bench.read("RDR"), 0x11)
        bench.idle(1)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x22))
        self.assertEqual(bench.machine.assumed.get(AFTER_ERROR, 0), 0)

    def test_errors_outlive_a_good_byte(self):
        """P. 245 and 250: only CRE takes them away, not a byte that has none."""
        good = levels_of(0x01, parity="even")
        for flag, first in ((ORE, good + good), (PE, levels_of(0x01, parity="odd")),
                            (FRE, [*good[:-1], 0, 1])):
            bench = fast(99, EIGHT | PEN | RXE)
            put(bench, first + [1] + good, bench.time_ps, 100 * CYCLE)
            bench.idle(100 * len(first))
            with self.subTest(flag=flag):
                self.assertEqual(bench.read("SSR"), TDRE | RDRF | flag)
                bench.read("RDR")
                bench.idle(100 * (1 + len(good)))
                self.assertEqual(bench.read("SSR"), TDRE | RDRF | flag)
                bench.read("RDR")
                bench.write("SCR", EIGHT | PEN | RXE | CRE)
                self.assertEqual(bench.read("SSR"), TDRE)

    def test_the_parity_bit_is_not_in_rdr(self):
        """P. 250: with seven bits, bit 7 is 0, also when the parity bit is 1."""
        bench = fast(99, PEN | RXE)
        put(bench, levels_of(0x01, bits=7, parity="even"), bench.time_ps, 100 * CYCLE)
        bench.idle(1000)
        self.assertEqual(bench.read("SSR"), TDRE | RDRF)
        # P. 250 has bit 7 as 0 with seven bits. That it stays 0 with eight is assumption 38.
        bench.write("SCR", PEN | EIGHT | RXE)
        self.assertEqual(bench.read("RDR"), 0x01)
        self.assertEqual(bench.machine.assumed.get(DISTURBED), 1)

    def test_framing_error(self):
        """P. 206: the byte comes all the same, and so does the next one."""
        bench = fast(99)
        bench.write("SSR", RIE)
        put(bench, [*levels_of(0x47, stop_level=0), 1, *levels_of(0x48)], bench.time_ps,
            100 * CYCLE)
        bench.idle(953)
        self.assertEqual((bench.read("SSR"), bench.requests),
                         (TDRE | RIE | RDRF | FRE, {RECEPTION}))
        bench.write("SCR", EIGHT | RXE | CRE)  # p. 245: of the flags, only the three errors
        self.assertEqual((bench.read("SSR"), bench.requests), (TDRE | RIE | RDRF, {RECEPTION}))
        self.assertEqual(bench.read("RDR"), 0x47)
        bench.idle(1100)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RIE | RDRF, 0x48))
        self.assertNotIn(AFTER_STOP, bench.machine.assumed)

    def test_a_line_that_stays_low(self):
        """P. 260: the next start bit follows without an edge, so there is an error every 10 bits.
        The drawing on p. 261 has 11: entry 36."""
        bench = fast(99)
        start = bench.time_ps
        bench.pin("P04").drive(0)
        times = []
        for _ in range(3500):
            bench.idle(1)
            if bench.read("SSR") & FRE:
                times.append((bench.time_ps - start) // CYCLE)
                self.assertEqual(bench.read("RDR"), 0)
                bench.write("SCR", EIGHT | RXE | TXE | CRE)
        self.assertEqual(times, [953, 1953, 2953])
        self.assertEqual(bench.machine.assumed[AFTER_STOP], 3)
        # Up again: what had begun ends, and then the line is idle. An edge begins the next byte.
        bench.pin("P04").drive(1)
        bench.idle(1000)
        bench.read("RDR")
        self.assertEqual(bench.read("ECCR"), RBI | TBI)
        put(bench, levels_of(0x99), bench.time_ps, 100 * CYCLE)
        bench.idle(953)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x99))

    def test_the_way_out_of_a_low_line(self):
        """P. 260 and 261: with RXE at 0 and then 1, the receiver waits for a falling edge."""
        bench = fast(99)
        start = bench.time_ps
        bench.pin("P04").drive(0)
        bench.idle(970)
        bench.write("SCR", EIGHT | CRE)
        bench.write("SCR", EIGHT | RXE)
        bench.read("RDR")
        bench.idle(5000)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.pin("P04").drive(1)
        put(bench, levels_of(0x3C), bench.time_ps + 100 * CYCLE, 100 * CYCLE)
        bench.idle(1053)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x3C))
        self.assertGreater(bench.time_ps, start)
        self.assertNotIn(DISTURBED, bench.machine.assumed)

    def test_an_early_edge_after_a_framing_error(self):
        """The line goes up and falls again before the next bit's middle: that edge counts."""
        bench = fast(99)
        start = bench.time_ps
        for cycle, level in ((0, 0), (960, 1), (1030, 0)):
            bench.pin("P04").drive(level, at=start + cycle * CYCLE)
        bench.pin("P04").drive(1, at=start + 1130 * CYCLE)
        bench.idle(953)
        bench.read("RDR")
        bench.write("SCR", EIGHT | RXE | CRE)
        bench.idle(1030 + 952 - 953)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(1)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0xFF))

    def test_the_second_stop_bit(self):
        """P. 226 has both detected: entry 36. RDRF doesn't wait for it."""
        for first, second in ((1, 1), (1, 0), (0, 1), (0, 0)):
            bench = fast(99, scr_of(8, None, 2) | RXE)
            put(bench, [*levels_of(0xC3)[:-1], first, second, 1], bench.time_ps, 100 * CYCLE)
            bench.idle(953)
            with self.subTest(first=first, second=second):
                self.assertEqual(bench.read("SSR"), TDRE | RDRF | (0 if first else FRE))
                self.assertEqual(bench.read("ECCR") & RBI, 0)
                bench.idle(100)
                self.assertEqual(bench.read("SSR"), TDRE | RDRF | (0 if first and second else FRE))
                self.assertEqual(bench.machine.assumed.get(AFTER_STOP, 0), 1 - second)
                bench.idle(200)
                self.assertEqual(bench.read("ECCR"), RBI | TBI)
                self.assertEqual(bench.read("RDR"), 0xC3)

    def test_a_program_can_read_the_line_meanwhile(self):
        """P. 84, at both ends of every half bit of a byte. Nothing is disturbed."""
        bench = fast(99)
        for n in (0, 1, 2, 5, 6, 7):
            bench.pin(f"P0{n}").pull(0)
        start = bench.time_ps
        levels = levels_of(0x6A)
        put(bench, levels, start, 100 * CYCLE)
        for half in range(20):
            bench.run_to(start + half * 50 * CYCLE)
            self.assertEqual(bench.read("PDR0") >> 4 & 1, levels[half // 2])
            self.assertEqual(bench.read("PDR0", rmw=True), 0)
            bench.run_to(start + (half + 1) * 50 * CYCLE - 1 * CYCLE)
            self.assertEqual(bench.read("PDR0") >> 4 & 1, levels[half // 2])
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x6A))

    def test_the_port_can_drive_the_line_itself(self):
        """With the direction bit at 1, P04 has the level of the latch, for the program as well as
        for the receiver."""
        bench = fast(99)
        bench.pin("P04").pull(None)
        bench.write("PDR0", 0x10)
        bench.write("DDR0", 0x10)
        for n in (0, 1, 2, 5, 6, 7):
            bench.pin(f"P0{n}").pull(0)
        for level in levels_of(0x6A):
            bench.write("PDR0", level << 4)
            for _ in range(2):
                self.assertEqual(bench.read("PDR0") >> 4 & 1, level)
                bench.idle(50)
                self.assertEqual(bench.read("PDR0") >> 4 & 1, level)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x6A))

    def test_aidrl(self):
        """P. 85: until its bit is 1, the pin is low for the receiver: assumption 26."""
        bench = fast(99)
        bench.write("AIDRL", 0)  # to the receiver, that is a falling edge
        bench.idle(953)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF | FRE, 0))
        self.assertGreater(bench.machine.assumed[26], 0)
        bench = fast(99)
        bench.write("AIDRL", 0)
        bench.write("SCR", EIGHT)
        bench.write("SCR", EIGHT | RXE)
        put(bench, levels_of(0x6A), bench.time_ps, 100 * CYCLE)
        bench.idle(3000)
        self.assertEqual(bench.read("SSR"), TDRE)

    def test_a_floating_line(self):
        """It is trouble at each sample, and not while the receiver waits."""
        bench = fast(99)
        pin = bench.pin("P04")
        pin.pull(None)
        bench.idle(500)
        with self.assertRaises(StopError) as caught:
            bench.read("ECCR")  # RBI needs the level
        self.assertEqual((caught.exception.stop.reason, caught.exception.stop.pin),
                         ("pin-floating", "P04"))
        start = bench.time_ps
        pin.drive(0)
        for cycle, level in ((100, 1), (148, None), (150, 1), (200, None), (247, 0), (251, None)):
            if level is None:
                pin.release(at=start + cycle * CYCLE)
            else:
                pin.drive(level, at=start + cycle * CYCLE)
        stops = []
        for _ in range(400):
            try:
                bench.idle(1)
            except StopError as error:
                self.assertEqual(error.stop.pin, "P04")
                stops.append((bench.time_ps - start) // CYCLE)
        # Bit 0 is sampled at 149 to 153, bit 1 at 249 to 253, bit 2 at 349 to 353. The sample at
        # 251 still sees the low level, as the pin is let go at that very moment.
        self.assertEqual(stops, [149, 252, 253, 349, 350, 351, 352, 353])

    def test_a_v_below_4(self):
        """P. 215 asks for at least 4. A single sample does then: entry 35."""
        for v in (1, 2, 3):
            bench = fast(v)
            put(bench, levels_of(0xA6), bench.time_ps, (v + 1) * CYCLE)
            bench.idle(10 * (v + 1))
            self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0xA6))
            self.assertEqual(bench.machine.assumed[SAMPLES], 10)

    def test_sending_with_a_v_below_4_is_marked(self):
        """The page asks for it in both directions."""
        for v, marked in ((1, 1), (2, 1), (3, 1), (4, 0)):
            bench = fast(v, EIGHT | TXE)
            bench.write("TDR", 0x55)
            bench.idle(12 * (v + 1))
            self.assertEqual(bench.machine.assumed.get(SAMPLES, 0), marked)

    def test_a_level_that_changes_at_the_moment_of_a_sample(self):
        """Entry 35: such a sample sees the level before, whether the change was queued for that
        time or is made when the bench has got there. 1 ps earlier it sees the new one."""
        # The falling edge is seen at 1. Bit 0 is sampled at 149 to 153, and is 1 until the change.
        for early, there, bit in ((1, False, 0), (0, False, 1), (0, True, 1), (-1, False, 1)):
            bench = fast(99)
            start = bench.time_ps
            pin = bench.pin("P04")
            pin.drive(0, at=start)
            pin.drive(1, at=start + 100 * CYCLE)
            change = start + 151 * CYCLE - early
            if there:
                bench.run_to(change)
                pin.drive(0)
            else:
                pin.drive(0, at=change)
            pin.drive(1, at=start + 900 * CYCLE)
            bench.idle(960 - (bench.time_ps - start) // CYCLE)
            with self.subTest(early=early, there=there):
                self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, bit))
                self.assertEqual(bench.machine.assumed[SAMPLES], 1)

    def test_a_line_that_floats_until_the_moment_of_a_sample(self):
        """No level was there before, so that sample has the new one, whatever the seed. The five
        samples of bit 0 are at 149 to 153, those of the stop bit at 949 to 953."""
        for cycle, level, seed in itertools.product((149, 151, 153, 949, 951, 953), (0, 1),
                                                    range(1, 7)):
            bench = fast(99, seed=seed)
            start = bench.time_ps
            pin = bench.pin("P04")
            pin.pull(None)
            pin.drive(0, at=start)
            pin.drive(1, at=start + 100 * CYCLE)
            pin.release(at=start + cycle * CYCLE - CYCLE // 2)
            pin.drive(level, at=start + cycle * CYCLE)
            pin.drive(1, at=start + (cycle // 100 + 1) * 100 * CYCLE)
            bench.idle(1200)
            low = 54 - cycle % 100 if level == 0 else 0  # so many of the five
            place = cycle // 100
            flags = TDRE | RDRF | (FRE if low > 2 and place == 9 else 0)
            with self.subTest(cycle=cycle, level=level, seed=seed):
                self.assertEqual(bench.read("SSR"), flags)
                self.assertEqual(bench.read("RDR"), 0xFE if low > 2 and place == 1 else 0xFF)
                self.assertEqual(SAMPLES in bench.machine.assumed, 0 < low < 5)
                self.assertEqual(bench.machine.notes, {})

    def test_a_receiver_that_begins_on_a_floating_line(self):
        """After RXE, after RXE again and after UPCL it waits for an edge and samples nothing. So
        it takes the first level that comes, at whatever moment, and no seed has a part in it."""
        def again(bench):
            bench.pin("P04").drive(1)
            bench.write("SCR", EIGHT | RXE)
            bench.write("SCR", EIGHT)
            bench.pin("P04").release()
            bench.write("SCR", EIGHT | RXE)

        def cleared(bench):
            bench.write("SCR", EIGHT | RXE)
            bench.write("SMR", UPCL | SOE)

        ways = {"RXE": lambda bench: bench.write("SCR", EIGHT | RXE), "again": again,
                "UPCL": cleared}
        for (name, begin), later, level, seed in itertools.product(
                ways.items(), (0, 1, 2, 50), (0, 1), range(1, 5)):
            bench = fast(99, EIGHT, seed=seed)
            bench.pin("P04").pull(None)
            begin(bench)
            # A low level begins the start bit, and after a high one it comes a cycle later.
            at = bench.time_ps + later * CYCLE
            bench.pin("P04").drive(level, at=at)
            at += level * CYCLE
            put(bench, levels_of(0x5A), at, 100 * CYCLE)
            bench.run_to(at + 954 * CYCLE)
            with self.subTest(name, later=later, level=level, seed=seed):
                self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x5A))
                self.assertNotIn(SAMPLES, bench.machine.assumed)
                self.assertEqual(bench.machine.notes, {})

    def test_a_start_bit_at_the_moment_of_the_last_sample(self):
        """The next byte may begin when the stop bit is sampled for the last time, at 953: that
        sample is still high. 1 ps earlier it isn't, and the edge is lost."""
        for early, there, comes in ((1, False, False), (0, False, True), (0, True, True),
                                    (-1, False, True)):
            bench = fast(99)
            start = bench.time_ps
            put(bench, levels_of(0x11), start, 100 * CYCLE)
            second = edges_of(levels_of(0xFF), start + 953 * CYCLE - early, 100 * CYCLE)
            if there:
                bench.run_to(second[0][0])
                bench.pin("P04").drive(0)
                del second[0]
            for time_ps, level in second:
                bench.pin("P04").drive(level, at=time_ps)
            bench.run_to(start + 1905 * CYCLE)
            with self.subTest(early=early, there=there):
                self.assertEqual(bench.read("RDR"), 0x11)
                self.assertEqual(bench.read("SSR"), TDRE)
                bench.idle(2)
                self.assertEqual(bench.read("SSR"), TDRE | (RDRF if comes else 0))

    def test_an_edge_at_the_last_sample_of_a_data_bit(self):
        """It is the beginning of the next bit, and no start bit. So when the byte is over nothing
        comes in: p. 256 has RBI as 1 then, and TBI, as nothing is sent."""
        bench = fast(99)
        start = bench.time_ps
        # Bit 0 is high for its samples at 149 to 153, and the other seven are low: p. 224.
        for cycle, level in ((0, 0), (100, 1), (153, 0), (900, 1)):
            bench.pin("P04").drive(level, at=start + cycle * CYCLE)
        bench.run_to(start + 1000 * CYCLE)
        self.assertEqual(bench.read("ECCR"), RBI | TBI)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x01))

    def test_a_wire_between_two_bits(self):
        """With v = 4 the five samples fill the bit, and the last one comes at the very moment at
        which SOT begins the next bit. It is too early to see that: no sample is odd."""
        for byte in range(256):
            bench = fast(4)
            bench.wire("P03", "P04")
            bench.write("TDR", byte)
            bench.idle(70)
            self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, byte))
            self.assertNotIn(SAMPLES, bench.machine.assumed)

    def test_how_far_the_rates_may_differ(self):
        """docs/lin-uart.md, "How far the two rates may differ". Our bits have L cycles; c is
        L // 2. Two bytes follow each other, and the first ends with a 0 before its stop bit.

        The start edge is seen d cycles later, more than 0 and at most 1. Slower: the third sample
        of our stop bit, 9 L + c + d, comes after the other side's has begun, 9 of its bits after
        the start. So 9 bits may take 9 L + c, whatever d is; for L = 1667 a bit has 1759.555...
        Faster: the second start bit, after 10 of its bits, may not come before our last sample, at
        9 L + c + 2 + d. So 10 bits need 9 L + c + 3; for L = 1667 a bit has 1583.9 cycles.
        """
        for v in (1666, 416):
            length = v + 1
            middle = length // 2
            longest = Fraction(9 * length + middle, 9)
            shortest = Fraction(9 * length + middle + 3, 10)
            little = Fraction(1, 1000)
            for bit, late, good in (
                *((bit, late, True) for bit in (longest, shortest)
                  for late in (0, 1, CYCLE // 2, CYCLE - 1)),
                (longest + little, CYCLE - 1, False), (shortest - little, 0, False),
            ):
                bench = fast(v)
                start = bench.time_ps
                put(bench, levels_of(0x35) + levels_of(0x2A), start + late, bit * CYCLE)
                bench.run_to(start + (1 + 9 * length + middle + 2) * CYCLE)
                flags = bench.read("SSR")
                first = bench.read("RDR"), flags
                bench.idle(11 * length)
                second = bench.read("RDR"), bench.read("SSR")
                with self.subTest(v=v, bit=float(bit), late=late):
                    self.assertEqual((first, second) == ((0x35, TDRE | RDRF), (0x2A, TDRE)), good)
            # In percent, as the page has them
            self.assertEqual([round(float(100 * (bit / length - 1)), 1)
                              for bit in (shortest, longest)],
                             [-5.0, 5.6] if v == 1666 else [-4.9, 5.5])

    def test_the_page(self):
        text = (Path(__file__).parent.parent / "docs/lin-uart.md").read_text(encoding="utf-8")
        for v in (1666, 416):
            length = v + 1
            row, = re.findall(rf"^\| {v} .*", text, re.M)
            self.assertIn(f"| {length} | {(9 * length + length // 2 + 3) / 10:.1f} cycles", row)
            tenths = (9 * length + length // 2) * 10 // 9
            self.assertIn(f"| {tenths / 10} cycles", row)


class DisturbedTest(unittest.TestCase):
    """What a program does in the middle of a byte: entry 38 where the manual has no answer."""

    def sending(self, scr=EIGHT | TXE, byte=0x55):
        """At 16 MHz, 330 cycles after the beginning of a byte's start bit."""
        bench = fast(99, scr)
        bench.machine.record_pins("P03")
        bench.write("TDR", byte)
        bench.idle(100)
        start = bench.time_ps
        bench.idle(330)
        return bench, start

    def cycles(self, bench, start):
        return [((time - start) / CYCLE, level) for time, level in log_of(bench.machine)]

    def test_sending_is_switched_off(self):
        """P. 245: it halts at once."""
        bench, start = self.sending(byte=0xF0)
        self.assertEqual(bench.pin("P03").output, 0)
        bench.write("SCR", EIGHT)
        self.assertEqual((bench.pin("P03").output, bench.read("ECCR") & TBI), (1, TBI))
        bench.idle(500)
        bench.write("SCR", EIGHT | TXE)
        bench.idle(3000)
        self.assertEqual(self.cycles(bench, start), [(0, 0), (330, 1)])
        self.assertEqual(bench.read("SSR"), TDRE)
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

    def test_a_byte_in_tdr_stays_there(self):
        bench, start = self.sending(byte=0)
        bench.write("TDR", 0xFF)
        bench.write("SCR", EIGHT)
        bench.idle(1000)
        self.assertEqual(bench.read("SSR"), 0)
        bench.write("SCR", EIGHT | TXE)
        bench.idle(300)
        self.assertEqual(self.cycles(bench, start), [(0, 0), (330, 1), (1400, 0), (1500, 1)])

    def test_tdr_is_written_twice(self):
        bench = fast(99)
        bench.machine.record_pins("P03")
        start = bench.time_ps + 100 * CYCLE
        bench.write("TDR", 0x00)
        self.assertNotIn(DISTURBED, bench.machine.assumed)
        bench.write("TDR", 0xFF)
        bench.idle(1500)
        self.assertEqual(self.cycles(bench, start), [(0, 0), (100, 1)])
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

    def test_receiving_is_switched_off(self):
        """P. 245: the byte is gone, and the rest of it isn't taken for another one's start."""
        bench = fast(99)
        put(bench, levels_of(0x00), bench.time_ps, 100 * CYCLE)
        bench.idle(430)
        bench.write("SCR", EIGHT)
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        bench.idle(100)
        bench.write("SCR", EIGHT | RXE)
        bench.idle(3000)
        self.assertEqual((bench.read("SSR"), bench.read("ECCR")), (TDRE, RBI | TBI))

    def test_software_reset(self):
        """P. 247: flags and RDR are cleared, both directions stop, the settings stay."""
        bench = fast(99)
        bench.write("SSR", RIE | TIE)
        put(bench, levels_of(0x11) + levels_of(0x22, stop_level=0) + [1], bench.time_ps,
            100 * CYCLE)
        bench.write("TDR", 0x00)
        bench.idle(1960)
        bench.write("TDR", 0x00)
        self.assertEqual(bench.read("SSR"), RDRF | ORE | FRE | RIE | TIE)
        bench.idle(200)
        self.assertEqual(bench.pin("P03").output, 0)
        bench.write("SMR", SOE | UPCL)
        self.assertEqual(bench.read("SSR"), TDRE | RIE | TIE)
        self.assertEqual(bench.requests, {TRANSMISSION})  # p. 207: TDRE is 1 after this as well
        self.assertEqual((bench.read("RDR"), bench.read("SCR")), (0, EIGHT | RXE | TXE))
        self.assertEqual((bench.read("SMR"), bench.read("BGR0")), (SOE, 99))
        self.assertEqual((bench.pin("P03").output, bench.read("ECCR")), (1, RBI | TBI))
        bench.idle(3000)
        self.assertEqual((bench.pin("P03").output, bench.read("SSR")), (1, TDRE | RIE | TIE))

    def test_software_reset_drops_a_byte_that_waits(self):
        """P. 247: TDRE is 1, so there is nothing to be sent."""
        bench = fast(99)
        bench.machine.record_pins("P03")
        bench.idle(20)
        bench.write("TDR", 0x00)
        bench.write("SMR", SOE | UPCL)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(2000)
        self.assertEqual(log_of(bench.machine), [])

    def test_a_byte_after_rxe_went_to_0(self):
        """P. 245: with RXE at 0 nothing is received, also when the byte begins only then."""
        bench = fast(99)
        bench.write("SCR", EIGHT)
        put(bench, levels_of(0x55), bench.time_ps, 100 * CYCLE)
        bench.idle(1930)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE, 0))

    def test_the_byte_coming_in_is_gone(self):
        """P. 245 and 247: with RXE at 0, or after UPCL, nothing more comes of it."""
        for register, value in (("SCR", EIGHT), ("SMR", SOE | UPCL)):
            bench = fast(99)
            put(bench, levels_of(0xFF), bench.time_ps, 100 * CYCLE)
            bench.idle(430)
            self.assertEqual(bench.read("ECCR"), TBI)
            bench.write(register, value)
            with self.subTest(register):
                self.assertEqual(bench.read("ECCR"), RBI | TBI)
                bench.idle(2000)
                self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE, 0))

    def test_every_disturbance_is_marked(self):
        """The three that the tests above don't look at."""
        bench = fast(99)
        put(bench, levels_of(0x55), bench.time_ps, 100 * CYCLE)
        bench.idle(350)
        bench.write("BGR0", 80)  # while only receiving
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        bench = fast(99)
        put(bench, levels_of(0x55), bench.time_ps, 100 * CYCLE)
        bench.idle(1000)
        bench.write("SCR", RXE | TXE)  # another length, before RDR was read
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        bench = fast(99)
        bench.write("TDR", 0x55)
        bench.write("SMR", SOE | REST)  # while a byte waits
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

    def test_a_restart_in_the_middle_of_the_samples(self):
        """Assumption 38: after REST the samples of the bit come half a bit from there, all five.
        Those that were taken before, which were high here, don't count."""
        bench = fast(99)
        start = bench.time_ps
        # Bit 0 has its first samples at 149 to 151. After REST the stop bit comes near 1000.
        for cycle, level in ((0, 0), (100, 1), (151, 0), (950, 1)):
            bench.pin("P04").drive(level, at=start + cycle * CYCLE)
        bench.run_to(start + 151 * CYCLE)
        bench.write("SMR", SOE | REST)
        bench.run_to(start + 1010 * CYCLE)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x00))
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        self.assertNotIn(SAMPLES, bench.machine.assumed)

    def test_a_byte_waits_with_all_its_bits(self):
        """P. 224 and 251: with seven bits, bit 7 isn't used, and no more than that. So it isn't in
        the parity either, and it is there if the length has changed before the byte begins."""
        for order in (0, MSB_FIRST):
            for before, after, bits, parity in (
                (EIGHT, PEN, 7, "even"), (EIGHT, PEN | ODD, 7, "odd"), (0, EIGHT, 8, None),
                (0, EIGHT | PEN, 8, "even"),
            ):
                for byte in (0x83, 0xA5):
                    bench = fast(99, before | TXE)
                    bench.write("SSR", order)
                    bench.machine.record_pins("P03")
                    bench.write("TDR", byte)
                    bench.write("SCR", after | TXE)
                    start = bench.time_ps + 100 * CYCLE
                    bench.idle(1300)
                    # BDS swaps the bits of the length at the write: p. 249. Bit 7 is the last then.
                    data = [byte >> n & 1 for n in range(8)]
                    if order:
                        data = data[::-1] if before else [*data[6::-1], data[7]]
                    sent = levels_of(sum(one << n for n, one in enumerate(data)), bits=bits,
                                     parity=parity)
                    with self.subTest(order=order, before=before, after=after, byte=byte):
                        self.assertEqual(log_of(bench.machine),
                                         edges_of(sent, start, 100 * CYCLE))
                        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

    def test_another_format(self):
        """A byte keeps the format that it began with."""
        bench, start = self.sending(byte=0xF0)
        bench.write("SCR", PEN | ODD | TWO_STOPS | TXE)
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        bench.write("TDR", 0x00)
        bench.idle(2000)
        self.assertEqual(self.cycles(bench, start), [
            (0, 0), (500, 1), (1000, 0), (1800, 1)])  # seven bits, and the parity bit is 1

        bench = fast(99)
        put(bench, levels_of(0xF0), bench.time_ps, 100 * CYCLE)
        bench.idle(300)
        bench.write("SCR", EIGHT | PEN | TWO_STOPS | RXE)
        bench.idle(653)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0xF0))
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

    def test_the_ends_are_swapped_at_the_register(self):
        """P. 249: BDS works when a program reads or writes, not on the line."""
        bench = fast(99)
        put(bench, levels_of(0x13), bench.time_ps, 100 * CYCLE)
        bench.idle(1000)
        bench.write("SSR", MSB_FIRST)
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)
        self.assertEqual(bench.read("RDR"), 0xC8)
        bench.write("TDR", 0x01)
        bench.write("SSR", 0)
        self.assertEqual(bench.machine.assumed[DISTURBED], 2)
        bench.machine.record_pins("P03")
        bench.idle(1000)
        self.assertEqual([level for _, level in log_of(bench.machine)], [0, 1])
        self.assertEqual(bench.pin("P03").output, 1)  # the last data bit, by now

    def test_another_rate(self):
        """P. 208: a new rate holds from the next time that the counter is loaded."""
        bench, start = self.sending()
        bench.write("BGR0", 49)
        bench.idle(1000)
        self.assertEqual(self.cycles(bench, start), [
            (0, 0), (100, 1), (200, 0), (300, 1), (400, 0), (450, 1), (500, 0), (550, 1),
            (600, 0), (650, 1)])
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

        bench = fast(99)
        start = bench.time_ps
        levels = levels_of(0x35)
        for time, level in edges_of(levels[:4], start, 100 * CYCLE):
            bench.pin("P04").drive(level, at=time)
        level = levels[3]
        for n, new in enumerate(levels[4:]):
            if new != level:
                bench.pin("P04").drive(new, at=start + (400 + 50 * n) * CYCLE)
            level = new
        bench.idle(330)
        bench.write("BGR0", 49)
        bench.idle(400 + 5 * 50 + 25 + 3 - 330 - 1)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(1)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x35))

    def test_restart_in_mid_byte(self):
        """P. 219: both counters are loaded. The bit that is out lasts 100 cycles from there."""
        bench, start = self.sending()
        bench.write("SMR", SOE | REST)
        bench.idle(1000)
        self.assertEqual(self.cycles(bench, start), [
            (0, 0), (100, 1), (200, 0), (300, 1), *((430 + 100 * n, n % 2) for n in range(6))])
        self.assertEqual(bench.machine.assumed[DISTURBED], 1)

        # Here the samples of the bit under way begin again, so all later ones are 30 cycles late.
        bench = fast(99)
        put(bench, levels_of(0x96), bench.time_ps, 100 * CYCLE)
        bench.idle(330)
        bench.write("SMR", SOE | REST)
        bench.idle(981 - 330)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(1)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x96))


class ClockTest(unittest.TestCase):
    """The counters count cycles of the machine clock (p. 204, 215), however long these are."""

    def test_another_divider_while_sending(self):
        """330 cycles into the byte a cycle grows from 62.5 to 250 ns."""
        bench = fast(99)
        bench.machine.record_pins("P03")
        bench.write("TDR", 0x55)
        bench.idle(100)
        start = bench.time_ps
        bench.idle(330)
        bench.write("SYCC", 0x1D)
        bench.idle(1000)
        self.assertEqual(log_of(bench.machine), [
            (start + (n * 100 if n < 4 else 330 + 4 * (n * 100 - 330)) * CYCLE, n % 2)
            for n in range(10)])
        self.assertNotIn(DISTURBED, bench.machine.assumed)

    def test_another_divider_while_receiving(self):
        """The sender changes its rate as well, so that the byte is right."""
        bench = fast(99)
        start = bench.time_ps

        def at(cycle):
            return start + (cycle if cycle < 330 else 330 + 4 * (cycle - 330)) * CYCLE

        for time, level in edges_of(levels_of(0x35), 0, 100):
            bench.pin("P04").drive(level, at=at(time))
        bench.idle(330)
        bench.write("SYCC", 0x1D)
        bench.idle(622)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(1)
        self.assertEqual(bench.time_ps, at(953))
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x35))

    def test_another_divider_in_the_stop_bit(self):
        """The time of the last sample moves with the clock: 53 cycles are four times as long."""
        bench = fast(99)
        start = bench.time_ps
        put(bench, levels_of(0x35), start, 100 * CYCLE)
        bench.idle(900)
        bench.write("SYCC", 0x1D)
        bench.idle(52)
        self.assertEqual(bench.read("SSR"), TDRE)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + (900 + 4 * 53) * CYCLE)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x35))

    def test_the_trim_in_the_middle_of_a_byte(self):
        """One step of CRTL takes 17 kHz off 4 MHz: the PLL then gives 15.932 MHz."""
        cycle = Fraction(SECOND, 15_932_000)
        bench = fast(416)
        bench.machine.record_pins("P03")
        bench.wire("P03", "P04")
        trim = bench.read("CRTL")
        bench.write("TDR", 0x55)
        bench.idle(417)
        start = bench.time_ps
        bench.idle(1500)
        bench.write("CRTL", trim + 1)
        changed = bench.time_ps
        rdrf = int(changed + (9 * 417 + 208 + 3 - 1500) * cycle)
        bench.run_to(rdrf - 1)
        while bench.time_ps < rdrf:
            self.assertFalse(bench.read("SSR") & RDRF)
            bench.idle(1)
        self.assertEqual(bench.time_ps, rdrf)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0x55))
        self.assertEqual(log_of(bench.machine), [
            (start + 417 * n * CYCLE if n < 4 else int(changed + (417 * n - 1500) * cycle), n % 2)
            for n in range(10)])

    def test_sleep(self):
        """A byte comes in while the processor sleeps, and wakes it."""
        m = Machine(image=assemble("""
        .org 0x9000
start:  MOV A,#0x10
        MOV 0x0FC3,A
        MOV A,#24
        MOV 0x0FBD,A
        MOV 0x7A,#0x3F          ; ILR1: level 0 for request 7
        MOV 0x52,#0x02
        MOV 0x50,#0x12
        MOV 0x08,#0x40          ; STBC: sleep
        NOP
        MOV A,0x53
done:   JMP done
        .org 0xFFFD
        .db 0
        .dw start
"""))
        m.pin("P04").drive(1)
        m.run_for(ms=1)
        self.assertGreater(m.cycles_asleep, 0)
        bit = 25 * 4 * US  # a cycle takes 4 µs after a reset
        for time, level in edges_of(levels_of(0xB7), m.time_ps, bit):
            m.pin("P04").drive(level, at=time)
        m.run_for(ms=2)
        self.assertEqual(m.reg.a & 0xFF, 0xB7)


INTERRUPTS = """
        .org 0x9000
start:  MOVW SP,#0x0480
        MOV 0x06,#0x60          ; PLLC: times 4
        MOV 0x07,#0x1C          ; SYCC: the PLL, not divided
ready:  MOV A,0x07
        AND A,#0xE0
        CMP A,#0xE0
        BNE ready
        MOV A,#0x10
        MOV 0x0FC3,A            ; AIDRL
        MOVW EP,#0x0100         ; where received bytes go
        MOVW IX,#0xA000         ; what is to be sent
        MOVW A,#{v}
        MOVW 0x0FBC,A
        MOV 0x7A,#0x7F          ; ILR1: level 1 for reception, 7,
        MOV 0x7B,#0xFE          ; ILR2: and 2 for transmission, 8
        MOV 0x51,#0x01
        MOV 0x50,#{scr}
        MOVW A,PS
        MOVW A,#0x0070
        MOVW PS,A               ; I and level 3
        MOV 0x52,#0x03          ; RIE and TIE: the first interrupt comes at once
wait:   JMP wait

on7:    PUSHW A
        BBS 0x52:7,wrong
        BBS 0x52:6,wrong
        BBS 0x52:5,wrong
        MOV A,0x53
        MOV @EP,A
        INCW EP
        POPW A
        RETI
wrong:  JMP wrong
on8:    PUSHW A
        MOV A,@IX+0
        MOV 0x53,A
        INCW IX
        MOVW A,IX
        MOVW A,#0xA000+{count}
        CMPW A
        BNE more
        CLRB 0x52:0             ; that was the last
more:   POPW A
        RETI
        .org 0xFFEA
        .dw on8, on7
        .org 0xFFFD
        .db 0
        .dw start
"""


class ProgramTest(unittest.TestCase):
    def test_by_interrupt_and_a_wire(self):
        """All edges are whole bits after BGR was written, at 9600 and at 38400 baud."""
        data = bytes((0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0x37, 0xC2))
        for v, scr, levels in (
            (1666, 0x13, {}), (416, 0x13, {}), (416, 0xF3, {"parity": "odd", "stops": 2}),
        ):
            with self.subTest(v=v, scr=scr):
                m = Machine(image=assemble(INTERRUPTS.format(v=v, scr=scr, count=len(data))))
                m.load({0xA000: data})
                m.wire("P03", "P04")
                m.log_register(0x0FBC)
                m.record_pins("P03")
                m.run_for(ms=12)
                self.assertEqual(bytes(m.ram[0x100:0x100 + len(data)]), data)
                written, = (entry.time_ps for entry in m.log if getattr(entry, "addr", 0) == 0xFBC)
                (_, high), *edges = log_of(m)
                self.assertEqual(high, 1)  # when SOE was set
                bit = (v + 1) * CYCLE
                start = edges[0][0]
                self.assertEqual((start - written) % bit, 0)
                self.assertLessEqual(start - written, 2 * bit)
                bits = [level for byte in data for level in levels_of(byte, **levels)]
                self.assertEqual(edges, edges_of(bits, start, bit))
                self.assertEqual(m.assumed[START], len(data))
                self.assertFalse(set(m.assumed) & {SAMPLES, AFTER_STOP, DISTURBED, AFTER_ERROR})

    def test_both_directions_at_once(self):
        """Another byte comes in, at another rate, while one goes out."""
        bench = fast(416)
        bench.machine.record_pins("P03")
        start = bench.time_ps
        put(bench, levels_of(0xC5), start + 12_345, 430 * CYCLE)
        bench.write("TDR", 0x3A)
        bench.idle(12 * 417)
        self.assertEqual((bench.read("SSR"), bench.read("RDR")), (TDRE | RDRF, 0xC5))
        self.assertEqual(log_of(bench.machine), edges_of(levels_of(0x3A), start + 417 * CYCLE,
                                                         417 * CYCLE))

    def test_a_snapshot_in_the_middle_of_a_byte(self):
        """Restored at any point, in the same or another machine, it goes on as the first did."""
        image = assemble(INTERRUPTS.format(v=416, scr=0xD3, count=6))

        def machine():
            m = Machine(image=image)
            m.load({0xA000: b"\x00\xFFUa\x80\x07"})
            m.wire("P03", "P04")
            m.record_pins("P03")
            return m

        def state(m):
            return m.time_ps, m.cycles, log_of(m), bytes(m.ram[0x100:0x106]), m.assumed, m.reg.pc

        first = machine()
        first.run_for(ms=4)
        wanted = state(first)
        self.assertEqual(wanted[3], b"\x00\xFFUa\x80\x07")
        other = machine()
        for at in range(17):
            m = machine()
            m.run_for(cycles=7_000 + 997 * at)
            kept = m.snapshot()
            m.run_for(cycles=5_000)
            for again in (m, other):
                again.restore(kept)
                again.run_for(cycles=1)
                again.run(max_cycles=first.cycles - again.cycles)
                self.assertEqual(state(again), wanted)


# ---- A model of its own ----


class Line:
    """What a UART of the p. 197-262 kind makes of a line and of writes to TDR.

    Times are fractions of picoseconds: cycle n of the machine clock begins at n * cycle.
    """

    def __init__(self, cycle, v, bits, parity, stops, msb_first):
        self.cycle, self.length = cycle, v + 1
        self.bits, self.parity, self.stops, self.msb_first = bits, parity, stops, msb_first

    def sent(self, writes):
        """[(cycle, level)] for [(cycle of the write, byte)], the counter having begun at 0. Each
        write comes when the byte before it has started."""
        changes, free = [], 0
        for cycle, byte in writes:
            start = max(free, -(-Fraction(cycle, self.length) // 1) * self.length)
            levels = levels_of(byte, bits=self.bits, parity=self.parity, stops=self.stops,
                               msb_first=self.msb_first)
            changes += [(start + n * self.length, level)
                        for n, level in edges_of(levels, 0, 1)]
            free = start + len(levels) * self.length
        return changes

    def received(self, edges, until):
        """[(cycle, byte, flags)] for the changes [(time, level)] of a line that was high, if every
        byte is read before the next is there. until: the last cycle that counts."""
        # A change at the very moment at which a cycle begins comes too late for it.
        def seen_at(time):
            cycle = int(time / self.cycle)
            return next(n for n in (cycle, cycle + 1, cycle + 2) if int(n * self.cycle) > time)

        def level(cycle):
            seen = [new for time, new in edges if time < int(cycle * self.cycle)]
            return seen[-1] if seen else 1

        def bit(start):
            return sum(level(start + self.length // 2 + n) for n in range(-2, 3)) >= 3

        falls = [time for (time, new) in edges if new == 0]
        found, ready, chained = [], Fraction(-1), None
        while True:
            later = [time for time in falls if time >= int(ready * self.cycle)]
            fall = seen_at(later[0]) if later else None
            if chained is not None and not (
                later and later[0] < int((chained + self.length // 2 + 2) * self.cycle)
            ):
                start = chained
            elif fall is None:
                return [entry for entry in found if entry[0] <= until]
            else:
                start = fall
            chained = None
            ready = start + self.length // 2 + 2
            if bit(start):
                continue
            count = self.bits + (self.parity is not None)
            data = [bit(start + n * self.length) for n in range(1, count + 1)]
            flags = 0
            if self.parity and sum(data) % 2 != (self.parity == "odd"):
                flags |= PE
            stops = [bit(start + (count + n) * self.length) for n in range(1, self.stops + 1)]
            value = data[:self.bits]
            if self.msb_first:
                value.reverse()
            done = start + (count + 1) * self.length + self.length // 2 + 2
            found.append((done, sum(one << n for n, one in enumerate(value)),
                          flags | (0 if stops[0] else FRE)))
            ready = done + (self.stops - 1) * self.length
            if self.stops == 2 and not stops[1]:
                found.append((ready, None, FRE))
            if not stops[-1]:
                chained = start + (count + 1 + self.stops) * self.length
            if ready > until:
                return [entry for entry in found if entry[0] <= until]


class ModelTest(unittest.TestCase):
    def one(self, seed):
        dice = random.Random(seed)
        hertz = dice.randrange(3_920_000, 4_080_001)
        bench = Bench(main_cr_hz=hertz)
        bench.write("AIDRL", 0x10)
        bench.pin("P04").drive(1)
        bench.write("SYCC", 0x18)  # the main CR clock, not divided: cycles count from here
        origin, cycle = bench.time_ps, Fraction(SECOND, hertz)
        v = 416 if seed % 30 == 0 else dice.choice((4, 5, 6, 9, 25, 26, 103))
        shape = dice.choice((7, 8)), dice.choice((None, "even", "odd")), dice.choice((1, 2)), \
            dice.random() < 0.5
        line = Line(cycle, v, *shape)
        bench.write("BGR1", v >> 8)
        bench.write("BGR0", v & 0xFF)
        bench.write("SSR", MSB_FIRST if shape[3] else 0)
        bench.write("SMR", SOE)
        bench.write("SCR", scr_of(*shape[:3]) | RXE | TXE)
        bench.machine.record_pins("P03")
        bench.machine.log.clear()

        # What comes in: bytes at a rate somewhat off, with gaps, wrong bits and noise.
        edges, at, level = [], Fraction(dice.randrange(1, 40)) * cycle, 1
        length = (v + 1) * cycle * Fraction(dice.randrange(930, 1071), 1000)
        for _ in range(12):
            levels = levels_of(dice.randrange(256), bits=shape[0], parity=shape[1],
                               stops=shape[2], msb_first=shape[3])
            if dice.random() < 0.3:
                levels[dice.randrange(len(levels))] ^= 1
            if dice.random() < 0.1:
                levels += [0] * dice.randrange(1, 25)
            levels += [1] * dice.choice((0, 0, 0, 1, 2, 7))
            for new in levels:
                if new != level:
                    edges.append((int(at), new))
                    if dice.random() < 0.03 and v > 25:
                        width = int(dice.randrange(1, 5) * cycle)
                        edges += [(int(at) + width, level), (int(at) + 2 * width, new)]
                level = new
                at += length
            at += dice.choice((0, 0, dice.random() * float(length)))
            at = Fraction(at)
        for time, new in edges:
            bench.pin("P04").drive(new, at=origin + time)
        until = int(at / cycle) + 14 * (v + 1)

        now, writes, got, free = 0, [], [], 0
        pending = dice.randrange(0, 300)
        while now < until:
            flags = bench.read("SSR")
            if flags & (RDRF | FRE | PE):
                got.append((now, bench.read("RDR") if flags & RDRF else None,
                            flags & (PE | ORE | FRE)))
                bench.write("SCR", scr_of(*shape[:3]) | RXE | TXE | CRE)
            if flags & TDRE and now >= pending:
                byte = dice.randrange(256)
                bench.write("TDR", byte)
                # A write without a length comes after what happens in its cycle.
                writes.append((now + 1, byte))
                pending = now + dice.choice((1, 1, dice.randrange(1, 15 * (v + 1))))
            bench.idle(1)
            now += 1
        wanted = [(int(origin + cycles * cycle), level) for cycles, level in line.sent(writes)
                  if cycles <= now]
        self.assertEqual(log_of(bench.machine), wanted)
        self.assertEqual(got, [(int(done), byte, flags) for done, byte, flags in
                               line.received(edges, until - 1)])
        return len(got), len(writes), sum(flags != 0 for *_, flags in got)

    def test_random_traffic(self):
        totals = [sum(column) for column in zip(*(self.one(seed) for seed in range(60)))]
        self.assertGreater(min(totals), 100, totals)


if __name__ == "__main__":
    unittest.main()
