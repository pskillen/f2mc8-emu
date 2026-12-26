"""The UART/SIO of the MB95630H series and its baud rate generator, in asynchronous mode.

The numbers are worked out here from the pages of MN702-00009, not taken from the emulator. A
pulse is one of the baud rate clock, and a bit takes four. `Model` is a second UART, made in
another way, for random bytes, formats, rates and gaps.
"""

import random
import re
import unittest
from fractions import Fraction
from math import ceil
from pathlib import Path

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

US = 1_000_000  # in picoseconds
CYCLE = 4 * US  # after a power-on

BDS, PEN, TDP, SBL, CKS, MD = 0x80, 0x40, 0x20, 0x10, 0x02, 0x01  # SMC10, p. 477
BITS = {5: 0x00, 6: 0x04, 7: 0x08, 8: 0x0C}  # CBL
SCKE, TXOE, RERC, RXE, TXE, RIE, TCIE, TEIE = (0x80 >> n for n in range(8))  # SMC20, p. 479
PER, OVE, FER, RDRF, TCPL, TDRE = 0x20, 0x10, 0x08, 0x04, 0x02, 0x01  # SSR0, p. 481
ERRORS = PER | OVE | FER
BRGE = 0x04  # PSSR0, p. 490
REQUEST = 4  # 002-04627 p. 56
REGISTERS = ("SMC10", "SMC20", "SSR0", "TDR0", "RDR0", "PSSR0", "BRSR0")

MAIN_CR, PLL = 6 << 2, 7 << 2  # SYCC, p. 28


def uart(bench=None, *, mode=BITS[8], control=TXOE | RXE | TXE, brs=10, pss=0):
    """A bench whose UART runs, with P15 recorded and a resistor that keeps P16 high.

    The receiver has seen that already: without a high sample there is no start bit, p. 467.
    """
    bench = bench or Bench()
    bench.pin("P16").pull(1)
    bench.machine.record_pins("P15")
    bench.write("SMC10", mode)
    bench.write("BRSR0", brs)
    bench.write("PSSR0", BRGE | pss)
    bench.write("SMC20", control | RERC)
    if control & RXE:
        bench.idle((brs << pss) + 8)
    return bench


def pll_bench():
    """A bench at 16 MHz, where a cycle takes 62,500 ps."""
    bench = Bench()
    bench.write("PLLC", 0x60)
    bench.write("SYCC", PLL)
    bench.idle(ms=0.3)
    assert bench.read("SYCC") == 0xFC
    return bench


def status(bench):
    return bench.read("SSR0")


def edges(bench):
    """When the output was driven to another level, and to which."""
    found = []
    for change in bench.machine.log:
        if change.pin == "P15" and change.level is not None:
            if not found or found[-1][1] != change.level:
                found.append((change.time_ps, change.level))
    return found


def frame(byte, *, bits=8, parity=None, stops=1, msb_first=False):
    """The levels of a frame, by p. 464."""
    order = [byte >> n & 1 for n in range(bits)]
    if msb_first:
        order.reverse()
    if parity is not None:  # 0: even, 1: odd
        order.append((sum(order) + parity) % 2)
    return [0, *order, *[1] * stops]


def next_pulse(bench, *, brs=10):
    """A pulse that is still to come, by sending a byte: its start bit begins with one."""
    bench.machine.log.clear()
    bench.write("TDR0", 0xFF)
    bench.idle(brs + 2)
    began = edges(bench)[-1][0]
    bench.idle(45 * brs)
    assert status(bench) & TCPL
    bench.write("SSR0", 0)
    bench.machine.log.clear()
    period = brs * CYCLE
    return began + (bench.time_ps - began + period) // period * period


def drive(bench, levels, start, bit):
    """The board's side of P16: levels that take so many picoseconds each, from start on."""
    for n, level in enumerate(levels):
        bench.pin("P16").drive(level, at=start + round(n * bit))


def state(machine):
    """All of the chip, to compare."""
    return machine.snapshot().core


# ---- The registers ----


class RegisterTest(unittest.TestCase):
    def test_reset_values(self):
        """P. 477-484, 490 and 491."""
        bench = Bench()
        for register, value in zip(REGISTERS, (0x00, 0x20, 0x01, 0, 0, 0, 0)):
            self.assertEqual(bench.read(register), value, register)
            self.assertEqual(bench.read(register, rmw=True), value, register)
        self.assertEqual(bench.machine.notes, {})

    def test_a_reset_ends_everything(self):
        bench = uart(control=TXOE | RXE | TXE | RIE | TCIE | TEIE)
        bench.write("TDR0", 0)
        drive(bench, [0], bench.time_ps, 1)
        bench.idle(100)
        self.assertEqual((bench.requests, bench.pin("P15").output), ({REQUEST}, 0))
        bench.reset("pin")
        self.assertEqual((bench.requests, bench.pin("P15").output), (set(), None))
        self.assertEqual([bench.read(r) for r in REGISTERS], [0x00, 0x20, 0x01, 0, 0, 0, 0])
        bench.idle(2000)
        self.assertEqual(status(bench), TDRE)

    def test_what_stops(self):
        """Clocked mode, the external clock and the clock output, by their bits."""
        for register, value, reason, bits in (
            ("SMC10", MD, "unbuilt-mode", MD),
            ("SMC10", MD | CKS | BITS[8], "unbuilt-mode", MD | CKS),
            ("SMC10", CKS | BITS[8], "reserved-setting", CKS),  # p. 478: not in this mode
            ("SMC20", SCKE | RERC, "unbuilt-mode", SCKE),
        ):
            with self.subTest(register, value=value):
                bench = uart()
                before = bench.read(register)
                with self.assertRaises(StopError) as caught:
                    bench.write(register, value)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.detail), (reason, bits))
                self.assertEqual(bench.read(register), before)

    def test_00_and_01_as_baud_rate(self):
        """P. 488 and 491: not for a UART that runs. The order on p. 462 may pass them."""
        for value in (0, 1):
            for control in (RXE, TXE):
                with self.subTest(value, control=control):
                    bench = Bench()
                    bench.pin("P16").pull(1)
                    bench.write("BRSR0", value)
                    bench.write("SMC20", control | RERC)
                    self.refused(bench, "PSSR0", BRGE, BRGE)
                    bench.write("SMC20", RERC)
                    bench.write("PSSR0", BRGE)
                    self.assertEqual(bench.machine.assumed.get(44), 1)
                    self.refused(bench, "SMC20", control | RERC, control)
                    bench.write("BRSR0", 2)
                    bench.write("SMC20", control | RERC)
                    self.refused(bench, "BRSR0", value, 0xFE)
                    self.assertEqual(bench.read("BRSR0"), 2)

    def refused(self, bench, register, value, bits):
        with self.assertRaises(StopError) as caught:
            bench.write(register, value)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.detail), ("reserved-setting", bits))

    def test_the_order_of_page_462(self):
        """PSSR0 with BRGE, then BRSR0: 256 counts run off first, assumption 44."""
        bench = Bench()
        bench.machine.record_pins("P15")
        start = bench.time_ps
        bench.write("PSSR0", BRGE)
        bench.write("BRSR0", 10)
        bench.write("SMC10", BITS[8])
        bench.write("SMC20", TXOE | TXE | RERC)
        bench.write("TDR0", 0xFF)
        bench.idle(400)
        self.assertEqual(edges(bench)[1:], [(start + 256 * CYCLE, 0), (start + 296 * CYCLE, 1)])
        self.assertEqual(bench.machine.assumed.get(44), 2)

    def test_rerc_reads_1(self):
        """P. 479, also after a 0 was written."""
        bench = Bench()
        bench.write("SMC20", 0x00)
        self.assertEqual(bench.read("SMC20"), RERC)

    def test_bits_without_a_function(self):
        """P. 481 and 490: they read 0. RDR0 can only be read, p. 483."""
        bench = Bench()
        for register, value in (("SSR0", 0xFF), ("PSSR0", 0xF8), ("RDR0", 0xFF)):
            before = bench.read(register)
            bench.write(register, value)
            self.assertEqual(bench.read(register), before, register)


class AllValuesTest(unittest.TestCase):
    """Every value of every register, in each state that the UART can be in."""

    @staticmethod
    def off(bench):
        pass

    @staticmethod
    def without_pulses(bench):
        uart(bench)
        bench.write("PSSR0", 0)
        bench.write("TDR0", 0x55)
        bench.idle(5)

    @staticmethod
    def idle(bench):
        uart(bench)
        bench.idle(50)

    @staticmethod
    def sending(bench):
        uart(bench)
        bench.write("TDR0", 0x55)
        bench.idle(100)

    @staticmethod
    def sending_with_another(bench):
        AllValuesTest.sending(bench)
        bench.write("TDR0", 0xAA)

    @staticmethod
    def waiting_for_txe(bench):
        uart(bench, control=0)
        bench.write("TDR0", 0x55)

    @staticmethod
    def receiving(bench):
        uart(bench)
        drive(bench, frame(0x5A), bench.time_ps, 40 * CYCLE)
        bench.idle(200)

    @staticmethod
    def with_errors(bench):
        uart(bench, mode=BITS[8] | PEN)
        drive(bench, [*frame(0x5A, parity=0), *frame(0x5A, parity=1)[:-1], 0],
              bench.time_ps, 40 * CYCLE)
        bench.idle(900)
        assert status(bench) == ERRORS | RDRF | TDRE

    def expected(self, register, value, now):
        """What the register reads after the write, or the reason and bits of a refusal."""
        running = now["SMC20"] & (RXE | TXE)
        if register == "SMC10":
            if value & MD:
                return "unbuilt-mode", value & (MD | CKS)
            return ("reserved-setting", CKS) if value & CKS else value
        if register == "SMC20":
            if value & SCKE:
                return "unbuilt-mode", SCKE
            wants = value & (RXE | TXE)
            if wants and now["PSSR0"] & BRGE and now["BRSR0"] < 2:
                return "reserved-setting", wants
            return value | RERC
        if register == "SSR0":
            return now["SSR0"] & (value | ~TCPL)
        if register == "TDR0":
            return value if now["SSR0"] & TDRE else now["TDR0"]
        if register == "RDR0":
            return now["RDR0"]
        if register == "PSSR0":
            if running and value & BRGE and now["BRSR0"] < 2:
                return "reserved-setting", BRGE
            return value & 7
        if running and now["PSSR0"] & BRGE and value < 2:
            return "reserved-setting", 0xFE
        return value

    def test_all(self):
        states = (self.off, self.without_pulses, self.idle, self.sending,
                  self.sending_with_another, self.waiting_for_txe, self.receiving,
                  self.with_errors)
        for prepare in states:
            bench = Bench()
            prepare(bench)
            there = bench.machine.snapshot()
            now = {r: bench.read(r, rmw=True) for r in REGISTERS if r != "RDR0"}
            now["RDR0"] = bench.read("RDR0")
            for register in REGISTERS:
                for value in range(256):
                    bench.machine.restore(there)
                    wanted = self.expected(register, value, now)
                    with self.subTest(prepare.__name__, register=register, value=value):
                        try:
                            bench.write(register, value)
                        except StopError as error:
                            got = error.stop.reason, error.stop.detail
                            self.assertEqual(state(bench.machine), there.core)
                        else:
                            got = bench.read(register)
                        self.assertEqual(got, wanted)
                        bench.idle(150)  # and nothing in it comes apart


# ---- Sending ----


class SendTest(unittest.TestCase):
    def test_the_rate(self):
        """P. 488: the machine clock over prescaler, BRSR0 and 4. The first misreading."""
        for pss, by in enumerate((1, 2, 4, 8)):
            for brs in (2, 3, 20, 130, 255):
                with self.subTest(by, brs=brs):
                    bench = uart(brs=brs, pss=pss, control=TXOE | TXE)
                    bench.write("TDR0", 0x55)
                    bench.idle(11 * 4 * by * brs + 20)
                    found = edges(bench)[1:]
                    self.assertEqual(len(found), 10)
                    self.assertEqual([time - found[0][0] for time, _ in found],
                                     [n * 4 * by * brs * CYCLE for n in range(10)])

    def test_the_rates_of_the_table(self):
        """P. 488, for a machine clock of 16 MHz."""
        for pss, brs, rate in ((0, 20, 200000), (0, 22, 181818), (0, 44, 90909), (0, 87, 45977),
                               (0, 130, 30769), (1, 130, 15385), (2, 130, 7692), (3, 130, 3846)):
            with self.subTest(rate):
                bench = uart(pll_bench(), brs=brs, pss=pss, control=TXOE | TXE)
                bench.write("TDR0", 0x55)
                bench.idle(ms=11_000 / rate)
                times = [time for time, _ in edges(bench)[1:]]
                self.assertEqual(round(9 * 10**12 / (times[9] - times[0])), rate)

    def test_when_it_begins(self):
        """P. 469: after one cycle the byte has moved on and TDRE is back. Assumption 40."""
        for wait in range(1, 11):
            bench = Bench()
            bench.machine.record_pins("P15")
            bench.write("SMC10", BITS[8])
            bench.write("BRSR0", 10)
            start = bench.time_ps
            bench.write("PSSR0", BRGE)  # pulses after 10, 20, ... cycles
            bench.write("SMC20", TXOE | TXE | TEIE | RERC)
            bench.idle(wait)
            with self.subTest(wait):
                self.assertEqual(bench.requests, {REQUEST})
                bench.write("TDR0", 0xFE)
                self.assertEqual((status(bench), bench.requests), (0, set()))
                bench.idle(1)
                self.assertEqual((status(bench), bench.requests), (TDRE, {REQUEST}))
                bench.idle(30)
                # The pulse at 10 comes together with the byte that was written after 9.
                begin = start + (10 if wait < 9 else 20) * CYCLE
                self.assertEqual(edges(bench)[1], (begin, 0))
                self.assertEqual(bench.machine.assumed.get(40), 1)

    def test_the_prescaler_runs_freely(self):
        """P. 59: the first pulse is early by up to one count. 7 cycles went by in the reset."""
        for wait in range(1, 9):
            bench = Bench()
            bench.machine.record_pins("P15")
            bench.write("BRSR0", 5)
            bench.write("SMC20", TXOE | TXE | RERC)
            start = bench.time_ps
            bench.write("TDR0", 0xFF)
            bench.idle(wait)
            bench.write("PSSR0", BRGE | 3)
            bench.idle(60)
            first_count = (7 + wait) // 8 * 8 + 8 - 7
            with self.subTest(wait):
                self.assertEqual(edges(bench)[1], (start + (first_count + 4 * 8) * CYCLE, 0))
                self.assertEqual(bench.machine.assumed.get(19), 1)

    def test_a_write_with_cycles_can_count_the_edge_at_its_end(self):
        bench = Bench()
        bench.machine.record_pins("P15")
        bench.write("BRSR0", 10)
        bench.write("SMC20", TXOE | TXE | RERC)
        bench.write("TDR0", 0xFF)
        bench.idle(2)
        bench.write("PSSR0", BRGE, cycles=4)
        start = bench.time_ps
        bench.idle(60)
        self.assertEqual(edges(bench)[1], (start + 9 * CYCLE, 0))

    def test_formats(self):
        """P. 464 and 477, all of them, for some bytes."""
        for bits, cbl in BITS.items():
            for parity in (None, 0, 1):
                for stops in (1, 2):
                    for msb_first in (False, True):
                        mode = (cbl | (0 if parity is None else PEN | parity * TDP) |
                                (stops - 1) * SBL | msb_first * BDS)
                        for byte in (0x00, 0x01, 0x13, 0xC6, 0xFF):
                            with self.subTest(f"{mode:02x}", byte=byte):
                                self.one_frame(mode, byte, frame(
                                    byte, bits=bits, parity=parity, stops=stops,
                                    msb_first=msb_first))

    def one_frame(self, mode, byte, wanted):
        bench = uart(mode=mode, brs=2, control=TXOE | TXE)
        bench.write("TDR0", byte)
        bench.idle(1)
        while bench.pin("P15").output:
            bench.idle(1)
        sent = []
        for _ in wanted:
            self.assertEqual(status(bench), TDRE)
            sent.append(bench.pin("P15").output)
            bench.idle(8)
        self.assertEqual(sent, wanted)
        self.assertEqual(status(bench), TDRE | TCPL)

    def test_two_flags_at_places_that_depend_on_the_stop_bits(self):
        """P. 461, 468 and 482: TDRE when TDR0 is free, TCPL at the end. The third misreading."""
        for stops in (1, 2):
            with self.subTest(stops):
                bench = uart(mode=BITS[8] | (stops - 1) * SBL, control=TXOE | TXE | TCIE)
                bench.write("TDR0", 0x55)
                bench.idle(20)
                bench.write("TDR0", 0x0F)
                began = edges(bench)[1][0]
                second = began + (9 + stops) * 40 * CYCLE
                bench.run_to(second - CYCLE)
                self.assertEqual(status(bench), 0)
                bench.run_to(second)
                self.assertEqual(status(bench), TDRE)  # no TCPL, as a byte was waiting
                self.assertEqual(bench.requests, set())
                last = second + (9 + stops) * 40 * CYCLE
                bench.run_to(last - CYCLE)
                self.assertEqual((status(bench), bench.requests), (TDRE, set()))
                bench.run_to(last)
                self.assertEqual((status(bench), bench.requests), (TDRE | TCPL, {REQUEST}))

    def test_a_waiting_byte_follows_without_a_gap(self):
        """P. 468. TDRE is 0 until the very end of the stop bit."""
        bench = uart(control=TXOE | TXE)
        bench.write("TDR0", 0x55)
        bench.idle(20)
        bench.write("TDR0", 0x55)
        began = edges(bench)[1][0]
        bench.run_to(began + 399 * CYCLE)
        self.assertEqual(status(bench), 0)
        bench.run_to(began + 400 * CYCLE)
        self.assertEqual(status(bench), TDRE)
        bench.idle(400)
        self.assertEqual([time - began for time, _ in edges(bench)[1:]],
                         [n * 40 * CYCLE for n in range(20)])

    def test_a_full_register_ignores_writes(self):
        """P. 484."""
        bench = uart(control=TXOE)
        bench.write("TDR0", 0x55)
        bench.write("TDR0", 0xFF)
        self.assertEqual((bench.read("TDR0"), status(bench)), (0x55, 0))

    def test_either_order(self):
        """P. 468 and 469: the byte first, and then TXE."""
        bench = uart(control=TXOE)
        bench.write("TDR0", 0x55)
        bench.idle(200)
        self.assertEqual((status(bench), bench.pin("P15").output), (0, 1))
        bench.write("SMC20", TXOE | TXE | RERC)
        self.assertEqual(status(bench), 0)
        bench.idle(1)
        self.assertEqual(status(bench), TDRE)
        bench.idle(420)
        self.assertEqual((status(bench), len(edges(bench))), (TDRE | TCPL, 11))

    def test_txe_off_in_the_middle(self):
        """P. 480: the byte ends at once, and both flags go up."""
        bench = uart(control=TXOE | TXE)
        bench.write("TDR0", 0x00)
        bench.idle(100)
        bench.write("TDR0", 0x55)
        self.assertEqual((status(bench), bench.pin("P15").output), (0, 0))
        bench.write("SMC20", TXOE | RERC)
        self.assertEqual((status(bench), bench.pin("P15").output), (TDRE | TCPL, 1))
        bench.write("SMC20", TXOE | TXE | RERC)
        bench.idle(500)
        self.assertEqual((status(bench), bench.pin("P15").output), (TDRE | TCPL, 1))
        self.assertEqual(len(edges(bench)), 3)

    def test_txe_off_before_the_beginning(self):
        """P. 484: TDRE goes up and TCPL doesn't, also if TXE was 0 already."""
        bench = uart(control=TXOE)
        bench.write("TDR0", 0x55)
        bench.write("SMC20", TXOE | RXE | RERC)
        self.assertEqual(status(bench), TDRE)
        bench.write("SMC20", TXOE | TXE | RERC)
        bench.write("TDR0", 0x55)  # which hasn't had its cycle
        bench.write("SMC20", TXOE | RERC)
        self.assertEqual(status(bench), TDRE)
        bench.idle(500)
        self.assertEqual((status(bench), len(edges(bench))), (TDRE, 1))

    def test_tcpl(self):
        """P. 482: a 0 clears it, a 1 and a new byte don't."""
        bench = uart(control=TXOE | TXE | TCIE)
        bench.write("TDR0", 0x55)
        bench.idle(450)
        self.assertEqual((status(bench), bench.requests), (TDRE | TCPL, {REQUEST}))
        bench.write("SSR0", 0xFF)
        bench.write("TDR0", 0x55)
        bench.idle(100)
        self.assertEqual(status(bench), TDRE | TCPL)
        bench.write("SSR0", 0xFF & ~TCPL)
        self.assertEqual((status(bench), bench.requests), (TDRE, set()))

    def test_setting_tcpl_comes_before_clearing_it(self):
        """P. 482, if both fall together."""
        bench = uart(control=TXOE | TXE)
        bench.write("TDR0", 0x55)
        bench.idle(20)
        bench.run_to(edges(bench)[1][0] + 396 * CYCLE)
        bench.write("SSR0", 0, cycles=4)
        self.assertEqual(status(bench), TDRE | TCPL)

    def test_the_output_belongs_to_the_port_without_txoe(self):
        """P. 479. Sending goes on meanwhile."""
        bench = uart(control=TXE)
        bench.write("DDR1", 0x20)
        bench.write("TDR0", 0x00)
        bench.idle(100)
        self.assertEqual((bench.pin("P15").output, len(edges(bench))), (0, 1))
        bench.write("PDR1", 0x20)
        self.assertEqual(bench.pin("P15").output, 1)
        bench.write("SMC20", TXOE | TXE | RERC)
        self.assertEqual(bench.pin("P15").output, 0)
        bench.write("SMC20", TXE | RERC)
        self.assertEqual(bench.pin("P15").output, 1)
        bench.idle(350)
        self.assertEqual(status(bench), TDRE | TCPL)

    def test_the_direction_bit_doesnt_matter(self):
        """P. 460."""
        for direction in (0x00, 0x20):
            bench = uart(control=TXOE)
            bench.write("DDR1", direction)
            self.assertEqual(bench.pin("P15").output, 1)


# ---- Receiving ----


class ReceiveTest(unittest.TestCase):
    PULSE = 10 * CYCLE
    BIT = 40 * CYCLE

    def receiver(self, mode=BITS[8], control=RXE | TXE | TXOE):
        """A bench and the time of a pulse."""
        bench = uart(mode=mode, control=control)
        return bench, next_pulse(bench)

    def test_formats(self):
        for bits, cbl in BITS.items():
            for parity in (None, 0, 1):
                for stops in (1, 2):
                    for msb_first in (False, True):
                        mode = (cbl | (0 if parity is None else PEN | parity * TDP) |
                                (stops - 1) * SBL | msb_first * BDS)
                        bench = uart(mode=mode)
                        for byte in (0x00, 0x01, 0x13, 0xC6, 0xFF):
                            with self.subTest(f"{mode:02x}", byte=byte):
                                drive(bench, frame(byte, bits=bits, parity=parity, stops=stops,
                                                   msb_first=msb_first), bench.time_ps, self.BIT)
                                bench.idle(500)
                                self.assertEqual(status(bench), RDRF | TDRE)
                                # P. 483: the bits above are 0
                                self.assertEqual(bench.read("RDR0"), byte & ((1 << bits) - 1))
                                self.assertEqual(status(bench), TDRE)

    def test_when_the_flag_goes_up(self):
        """P. 466 and 467: the seventh pulse after the last high one is the first bit's last.

        So for eight bits it is the 39th, in the first stop bit even if there are two (p. 477).
        That is the second misreading, and the fourth.
        """
        for stops in (1, 2):
            for late in (0, 1, self.PULSE - 1):
                with self.subTest(stops, late=late):
                    bench, pulse = self.receiver(BITS[8] | (stops - 1) * SBL,
                                                 RXE | TXE | TXOE | RIE)
                    drive(bench, frame(0xA5, stops=stops), pulse + late, self.BIT)
                    bench.run_to(pulse + 39 * self.PULSE - CYCLE)
                    self.assertEqual((status(bench), bench.requests), (TDRE, set()))
                    bench.run_to(pulse + 39 * self.PULSE)
                    self.assertEqual((status(bench), bench.requests), (RDRF | TDRE, {REQUEST}))

    def test_the_second_stop_bit_isnt_checked(self):
        """P. 466. A start bit can be there instead."""
        bench, pulse = self.receiver(BITS[8] | SBL)
        drive(bench, [*frame(0x3C), *frame(0xC3)], pulse, self.BIT)
        bench.run_to(pulse + 10 * self.BIT)
        self.assertEqual((status(bench), bench.read("RDR0")), (RDRF | TDRE, 0x3C))
        bench.run_to(pulse + 20 * self.BIT)
        self.assertEqual((status(bench), bench.read("RDR0")), (RDRF | TDRE, 0xC3))

    def test_a_start_bit_takes_three_low_samples(self):
        """P. 467. Two aren't enough, whatever the line does between the pulses."""
        for low, received in ((2, False), (3, True)):
            for late in (0, 1, self.PULSE - 1):
                with self.subTest(low, late=late):
                    bench, pulse = self.receiver()
                    bench.pin("P16").drive(0, at=pulse + late)
                    # Up again right after the last low sample
                    bench.pin("P16").drive(1, at=pulse + low * self.PULSE)
                    bench.idle(600)
                    self.assertEqual(status(bench), TDRE | RDRF * received)
                    if received:
                        self.assertEqual(bench.read("RDR0"), 0xFF)

    def test_no_start_bit_without_a_high_sample(self):
        """P. 467: high, low, low, low. Neither a low line nor a short high pulse has that."""
        bench = Bench()
        bench.pin("P16").pull(0)
        bench.machine.record_pins("P15")
        bench.write("BRSR0", 10)
        bench.write("PSSR0", BRGE)
        bench.write("SMC20", TXOE | RXE | TXE | RERC)
        pulse = next_pulse(bench)
        bench.pin("P16").drive(1, at=pulse + 1)
        bench.pin("P16").drive(0, at=pulse + self.PULSE - 1)
        bench.idle(600)
        self.assertEqual(status(bench), TDRE)
        pulse += 100 * self.PULSE
        bench.pin("P16").drive(1, at=pulse + self.PULSE - 1)
        bench.pin("P16").drive(0, at=pulse + self.PULSE)  # one sample is high
        bench.run_to(pulse + 40 * self.PULSE)
        self.assertEqual(status(bench), FER | TDRE)

    def test_a_majority_of_three(self):
        """P. 467: samples at pulses 6, 6.5 and 7, and so on for each bit."""
        samples = (Fraction(6), Fraction(13, 2), Fraction(7))
        for wrong in range(8):
            for bit, right in ((0, 0), (3, 1), (7, 0)):
                with self.subTest(f"{wrong:03b}", bit=bit):
                    bench, pulse = self.receiver()
                    byte = 0b01101010
                    self.assertEqual(byte >> bit & 1, right)
                    drive(bench, frame(byte), pulse + 1, self.BIT)
                    for n, place in enumerate(samples):
                        if wrong >> n & 1:
                            at = pulse + int((place + 4 * bit) * self.PULSE)
                            bench.pin("P16").drive(1 - right, at=at - CYCLE)
                            bench.pin("P16").drive(right, at=at + 1)
                    before = bench.machine.assumed.get(41, 0)
                    bench.run_to(pulse + 10 * self.BIT)
                    flips = wrong.bit_count() >= 2
                    self.assertEqual(status(bench), TDRE | RDRF)
                    self.assertEqual(bench.read("RDR0"), byte ^ flips << bit)
                    marks = bench.machine.assumed.get(41, 0) - before
                    self.assertEqual(marks, wrong not in (0, 7))

    def test_a_half_pulse_in_the_middle_of_a_cycle(self):
        """P. 467, with an odd number of cycles to a pulse: 6.5 pulses of 5 are 32.5 cycles."""
        bench = uart(brs=5)
        pulse = next_pulse(bench, brs=5)
        drive(bench, [0, 1], pulse + 1, 20 * CYCLE)
        # High at 30 cycles, low at 32.5 and 35, but high at 32 and 33.
        for place, level in ((Fraction(129, 4), 0), (Fraction(131, 4), 1), (34, 0), (36, 1)):
            bench.pin("P16").drive(level, at=pulse + int(place * CYCLE))
        bench.idle(300)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xFE))

    def test_two_changes_at_the_moment_of_a_sample(self):
        """The level before both of them counts, not the one in between."""
        bench, pulse = self.receiver()
        drive(bench, [0, 1], pulse + 1, self.BIT)
        for place in (6, 7):
            for level in (0, 1):
                bench.pin("P16").drive(level, at=pulse + place * self.PULSE)
        bench.run_to(pulse + 10 * self.BIT)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xFF))
        self.assertNotIn(41, bench.machine.assumed)

    def test_a_line_that_stops_floating_at_the_moment_of_a_sample(self):
        """No level was there before, so the new one counts: the last high one of the search."""
        bench, pulse = self.receiver()
        bench.pin("P16").pull(None, at=pulse - 5 * CYCLE)
        bench.pin("P16").drive(1, at=pulse)
        bench.pin("P16").drive(0, at=pulse + 1)
        bench.pin("P16").drive(1, at=pulse + self.BIT)
        bench.run_to(pulse + 39 * self.PULSE - CYCLE)
        self.assertEqual(status(bench), TDRE)
        bench.idle(1)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xFF))

    def test_a_line_that_floats_until_the_first_pulse(self):
        """The same before the first sample of all, whatever the seed.

        A high one there lets the start bit right after it count, and a low one doesn't begin one.
        """
        for seed in range(8):
            for level, wanted in ((1, (TDRE | RDRF, 0x3A)), (0, (TDRE, 0))):
                with self.subTest(seed=seed, level=level):
                    bench = Bench(seed=seed)
                    bench.write("SMC10", BITS[8])
                    bench.write("BRSR0", 10)
                    bench.write("PSSR0", BRGE)
                    pulse = bench.time_ps + 10 * CYCLE
                    bench.write("SMC20", RXE | RERC)
                    bench.pin("P16").drive(level, at=pulse)
                    if level:
                        drive(bench, frame(0x3A), pulse + 1, self.BIT)
                    bench.run_to(pulse + 11 * self.BIT)
                    self.assertEqual((status(bench), bench.read("RDR0")), wanted)
                    self.assertEqual(bench.machine.notes, {})

    def test_disturbances_between_the_samples(self):
        """What no pulse sees does nothing: pulses 4 and 5 of a bit aren't samples."""
        bench, pulse = self.receiver()
        drive(bench, frame(0x55), pulse + 1, self.BIT)
        for n in range(8):
            level = 0x55 >> n & 1
            at = pulse + 1 + (n + 1) * self.BIT
            bench.pin("P16").drive(1 - level, at=at + 2)
            bench.pin("P16").drive(level, at=at + self.PULSE)
        bench.run_to(pulse + 10 * self.BIT)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0x55))
        self.assertNotIn(41, bench.machine.assumed)

    def test_a_program_can_read_the_line_meanwhile(self):
        """P. 84, at every half bit. P16 has no bit in AIDRL."""
        byte = 0b10110010
        bench, pulse = self.receiver()
        for n in range(8):
            bench.pin(f"P1{n}").pull(1) if n not in (5, 6) else None
        drive(bench, frame(byte), pulse, self.BIT)
        seen = []
        for n in range(20):
            bench.run_to(pulse + n * self.BIT // 2 + self.BIT // 4)
            seen.append(bench.read("PDR1") >> 6 & 1)
        self.assertEqual(seen, [level for level in frame(byte) for _ in range(2)])
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, byte))

    def test_errors(self):
        """P. 466: which flag, and that the data stays out. Flags go up where RDRF would."""
        good, bad = frame(0x5A, parity=0), frame(0x5A, parity=1)
        for name, levels, wanted in (
            ("parity", bad, PER),
            ("framing", [*good[:-1], 0], FER),
            ("both", [*bad[:-1], 0], PER | FER),
        ):
            with self.subTest(name):
                bench, pulse = self.receiver(BITS[8] | PEN, RXE | TXE | TXOE | RIE)
                drive(bench, [*levels, 1], pulse, self.BIT)
                bench.run_to(pulse + 43 * self.PULSE - CYCLE)
                self.assertEqual((status(bench), bench.requests), (TDRE, set()))
                bench.run_to(pulse + 43 * self.PULSE)
                self.assertEqual((status(bench), bench.requests), (TDRE | wanted, {REQUEST}))
                self.assertEqual(bench.read("RDR0"), 0)
                self.assertEqual(status(bench), TDRE | wanted)  # reading clears no error
                bench.write("SMC20", RXE | TXE | TXOE | RIE)  # a 0 in RERC does
                self.assertEqual((status(bench), bench.requests), (TDRE, set()))

    def test_overrun(self):
        """P. 466 and 473: the first byte stays, and later ones are lost until OVE is cleared."""
        bench, pulse = self.receiver()
        frames = [*frame(0x11), *frame(0x22), *frame(0x33), *frame(0x44)]
        drive(bench, frames, pulse, self.BIT)
        bench.run_to(pulse + 20 * self.BIT)
        self.assertEqual(status(bench), TDRE | RDRF | OVE)
        self.assertEqual(bench.read("RDR0"), 0x11)
        self.assertEqual(status(bench), TDRE | OVE)
        bench.run_to(pulse + 30 * self.BIT)
        self.assertEqual(status(bench), TDRE | OVE)
        self.assertEqual(bench.read("RDR0"), 0x11)
        bench.write("SMC20", RXE | TXE | TXOE)
        bench.run_to(pulse + 40 * self.BIT)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0x44))

    def test_any_error_keeps_the_next_byte_out(self):
        """P. 466."""
        for levels in (frame(0x5A, parity=1), [*frame(0x5A, parity=0)[:-1], 0]):
            bench, pulse = self.receiver(BITS[8] | PEN)
            drive(bench, [*levels, 1, *frame(0x77, parity=0)], pulse, self.BIT)
            bench.run_to(pulse + 24 * self.BIT)
            self.assertEqual((status(bench) & RDRF, bench.read("RDR0")), (0, 0))

    def test_setting_an_error_comes_before_clearing_it(self):
        """P. 481, if both fall together."""
        bench, pulse = self.receiver()
        drive(bench, [0], pulse, self.BIT)
        bench.run_to(pulse + 39 * self.PULSE - 4 * CYCLE)
        bench.write("SMC20", RXE | TXE | TXOE, cycles=4)
        self.assertEqual(status(bench), TDRE | FER)

    def test_a_break(self):
        """One framing error, and nothing more until the line has been high."""
        bench, pulse = self.receiver()
        drive(bench, [0], pulse, self.BIT)
        bench.idle(500)
        self.assertEqual(status(bench), TDRE | FER)
        bench.write("SMC20", RXE | TXE | TXOE)
        bench.idle(2000)
        self.assertEqual(status(bench), TDRE)
        drive(bench, [1, *frame(0x66)], bench.time_ps, self.BIT)
        bench.idle(500)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0x66))

    def test_a_read_that_isnt_plain_clears_rdrf_as_well(self):
        bench, pulse = self.receiver()
        drive(bench, frame(0x66), pulse, self.BIT)
        bench.idle(500)
        bench.read("SSR0")
        self.assertEqual(status(bench), TDRE | RDRF)
        self.assertEqual(bench.read("RDR0", rmw=True), 0x66)
        self.assertEqual(status(bench), TDRE)

    def test_rxe_off_in_the_middle(self):
        """P. 465 and 480: the byte is lost, the flags stay, and the next start bit counts."""
        bench, pulse = self.receiver()
        drive(bench, frame(0x11), pulse, self.BIT)
        bench.idle(450)
        self.assertEqual(status(bench), TDRE | RDRF)
        bench.write("SMC10", BITS[8])
        pulse = next_pulse(bench)
        drive(bench, frame(0xF0), pulse, self.BIT)
        bench.run_to(pulse + 2 * self.BIT)
        bench.write("SMC20", TXE | TXOE | RERC)
        bench.write("SMC20", RXE | TXE | TXOE | RERC)
        self.assertEqual(status(bench), TDRE | RDRF)
        self.assertEqual(bench.read("RDR0"), 0x11)
        bench.run_to(pulse + 12 * self.BIT)
        self.assertEqual(status(bench), TDRE)  # the line was low then, and rose
        drive(bench, frame(0xF0), bench.time_ps, self.BIT)
        bench.idle(450)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xF0))

    def test_nothing_is_received_without_rxe(self):
        bench = uart(control=TXE | TXOE)
        drive(bench, frame(0x55), bench.time_ps, self.BIT)
        bench.idle(500)
        self.assertEqual(status(bench), TDRE)

    def test_a_floating_input(self):
        """Nothing decides what comes in: the run ends, and says which pin."""
        bench = Bench()
        bench.write("BRSR0", 10)
        bench.write("PSSR0", BRGE)
        bench.write("SMC20", RXE | RERC)
        with self.assertRaises(StopError) as caught:
            bench.idle(100)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.pin), ("pin-floating", "P16"))

    def test_a_byte_out_while_one_comes_in(self):
        """P. 469: neither disturbs the other, at any distance."""
        for apart in range(-300, 301, 37):
            with self.subTest(apart):
                bench, pulse = self.receiver()
                drive(bench, frame(0x9C), pulse + 400 * CYCLE + 1, self.BIT)
                bench.run_to(pulse + (400 + apart) * CYCLE)
                bench.write("TDR0", 0x35)
                bench.idle(1000)
                self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF | TCPL, 0x9C))
                began = edges(bench)[0][0]
                levels = frame(0x35)
                wanted = [(began + n * self.BIT, level) for n, level in enumerate(levels)
                          if n == 0 or level != levels[n - 1]]
                self.assertEqual(edges(bench), wanted)


class RateTest(unittest.TestCase):
    """How far the other side's rate may be off.

    In pulses after the last high one: the falling edge is at e, from 0 to just below 1, and a bit
    of the other side has b. Eight bits and no parity: the stop bit begins at e + 9b and ends at
    e + 10b, and is sampled at 38, 38.5 and 39. Two of these must lie in it, so 38.5 decides:
    e + 9b < 38.5 <= e + 10b. With parity it is e + 10b < 42.5 <= e + 11b.
    """

    # At 16 MHz: PSS, BRSR0 and a pulse in picoseconds
    RATES = {9600: (1, 208, 26 * US), 38400: (0, 104, 6_500_000)}

    def first_flags(self, rate, late, bit, *, parity=None):
        """The flags after the first of three bytes."""
        pss, brs, pulse = self.RATES[rate]
        mode = BITS[8] | (0 if parity is None else PEN)
        bench = uart(pll_bench(), pss=pss, brs=brs, mode=mode)
        bench.write("TDR0", 0xFF)
        bench.idle(brs * 45 << pss)
        start = edges(bench)[1][0] + 60 * pulse + late
        # The bit before the stop bit is low, and so is the one behind it.
        levels = frame(0x2A if parity is None else 0x33, parity=parity)
        self.assertEqual(levels[-2:], [0, 1])
        drive(bench, [*levels, 0], start, bit)
        bench.run_to(start - late + (43 if parity is not None else 39) * pulse)
        return status(bench) & (ERRORS | RDRF)

    def test_the_two_rates(self):
        """9615 and 38462 baud, which is 0.16 % too fast for either name."""
        for rate, (pss, brs, pulse) in self.RATES.items():
            self.assertEqual(4 * (brs << pss) * 62_500, 4 * pulse)
            self.assertAlmostEqual(10**12 / (4 * pulse) / rate, 1.0016, places=4)

    def test_the_limits(self):
        for rate, (_, _, pulse) in self.RATES.items():
            for parity, half, whole in ((None, Fraction(77, 2), 9), (0, Fraction(85, 2), 10)):
                for late in (0, pulse // 2, pulse - 1):
                    # Slow: the stop bit begins before 38.5, by a picosecond at least.
                    slowest = Fraction(half * pulse - late - 1, whole)
                    fastest = Fraction(half * pulse - late, whole + 1)
                    with self.subTest(rate, parity=parity, late=late):
                        def flags(bit):
                            return self.first_flags(rate, late, bit, parity=parity)

                        self.assertEqual(flags(slowest), RDRF)
                        self.assertEqual(flags(slowest + Fraction(2, whole)), FER)
                        self.assertEqual(flags(fastest), RDRF)
                        self.assertEqual(flags(fastest - Fraction(2, whole + 1)), FER)

    def test_in_percent(self):
        """P. 463 promises 3 % either way. Over all phases it is -4.0 to +3.9 %, or a bit less
        with parity."""
        for half, whole, slow, fast in ((38.5, 9, -4.0, 3.9), (42.5, 10, -3.6, 3.5)):
            self.assertAlmostEqual(100 * (4 / ((half - 1) / whole) - 1), slow, places=1)
            self.assertAlmostEqual(100 * (4 / (half / (whole + 1)) - 1), fast, places=1)

    def test_bytes_without_a_gap(self):
        """At 3 % off, for the names of the rates as well, no byte of many is lost."""
        for rate, (_, _, pulse) in self.RATES.items():
            for parity in (None, 0):
                for percent in (-3, 0, 3):
                    with self.subTest(rate, parity=parity, percent=percent):
                        self.stream(rate, parity, Fraction(4 * pulse * 100, 100 + percent))
            self.stream(rate, None, Fraction(10**12, rate))

    def stream(self, rate, parity, bit):
        pss, brs, pulse = self.RATES[rate]
        mode = BITS[8] | (0 if parity is None else PEN)
        bench = uart(pll_bench(), pss=pss, brs=brs, mode=mode, control=RXE)
        data = random.Random(rate).randbytes(40)
        levels = [level for byte in data for level in frame(byte, parity=parity)]
        length = len(levels) // len(data)
        start = bench.time_ps + pulse // 3
        drive(bench, levels, start, bit)
        got = []
        for n in range(len(data)):
            bench.run_to(start + round((n + 1) * length * bit) + pulse)
            self.assertEqual(status(bench), RDRF | TDRE)
            got.append(bench.read("RDR0"))
        self.assertEqual(bytes(got), data)


# ---- Settings and clocks that change ----


class ChangeTest(unittest.TestCase):
    def sending(self):
        """A 55 that begins at the returned time, one bit every 40 cycles."""
        bench = uart(control=TXOE | TXE | RXE)
        bench.write("TDR0", 0x55)
        bench.idle(20)
        return bench, edges(bench)[1][0]

    def test_a_new_divider_while_sending(self):
        """P. 56 and 486: the generator counts the machine clock, however fast that is."""
        bench, began = self.sending()
        bench.run_to(began + 100 * CYCLE)  # in the middle of the third bit
        bench.write("SYCC", MAIN_CR | 2)  # by 8 instead of by 16: 2 µs
        bench.idle(500)
        change = began + 100 * CYCLE
        self.assertEqual([time for time, _ in edges(bench)[1:]],
                         [began, began + 40 * CYCLE, began + 80 * CYCLE,
                          *(change + (20 + 40 * n) * CYCLE // 2 for n in range(7))])
        self.assertEqual(bench.machine.assumed.get(17), 1)
        self.assertNotIn(42, bench.machine.assumed)

    def test_a_trim_while_sending(self):
        """P. 585 and 589: a step of CRTL takes 17 kHz off 4 MHz here."""
        bench, began = self.sending()
        bench.run_to(began + 100 * CYCLE)
        bench.write("CRTL", bench.read("CRTL") + 3)
        bench.idle(500)
        change = began + 100 * CYCLE
        cycle = Fraction(16 * 10**12, 4_000_000 - 3 * 17_000)
        self.assertEqual([time for time, _ in edges(bench)[4:]],
                         [change + int((20 + 40 * n) * cycle) for n in range(7)])

    def test_a_new_divider_while_receiving(self):
        """The samples come twice as fast from there on: bits of half the length are right."""
        bench = uart()
        pulse = next_pulse(bench)
        levels = frame(0xB4)
        for n, level in enumerate(levels):
            at = 160 * n if n < 4 else 640 + 80 * (n - 4)
            bench.pin("P16").drive(level, at=pulse + at * US)
        bench.run_to(pulse + 640 * US)
        bench.write("SYCC", MAIN_CR | 2)
        done = pulse + 640 * US + 23 * 20 * US  # 16 pulses were over, and it takes 39
        bench.run_to(done - 2 * US)
        self.assertEqual(status(bench), TDRE)
        bench.run_to(done)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xB4))

    def test_a_trim_while_receiving(self):
        """8 % slower from the middle on: the last bits are read too late."""
        for steps, wanted in ((0, RDRF), (3, RDRF), (15, FER)):
            bench = uart()
            pulse = next_pulse(bench)
            drive(bench, [*frame(0x2A), 0], pulse, 40 * CYCLE)
            bench.run_to(pulse + 40 * CYCLE)
            bench.write("CRTL", bench.read("CRTL") + steps)
            bench.idle(400)
            # 34.5 pulses after the change, in the stop bit from 32 to 36
            late = Fraction(69, 2) * Fraction(4_000_000, 4_000_000 - steps * 17_000)
            self.assertEqual(late <= 36, wanted == RDRF)
            self.assertEqual(status(bench) & (FER | RDRF), wanted)

    def test_the_format_changes_in_the_middle(self):
        """Assumption 42: the byte ends as it began, the next one has the new format."""
        bench, began = self.sending()
        bench.write("SMC10", BITS[5])
        self.assertEqual(bench.machine.assumed.get(42), 1)
        bench.write("TDR0", 0x55)
        bench.run_to(began + 400 * CYCLE)
        self.assertEqual([time - began for time, _ in edges(bench)[1:]],
                         [n * 40 * CYCLE for n in range(11)])
        bench.run_to(began + 679 * CYCLE)
        self.assertEqual(status(bench), TDRE)
        bench.run_to(began + 680 * CYCLE)  # 7 bits later
        self.assertEqual(status(bench), TDRE | TCPL)

    def test_the_format_changes_just_before_the_start_bit(self):
        """The byte has left TDR0, and has its format."""
        bench = uart(control=TXOE | TXE, brs=100)
        bench.write("TDR0", 0x55)
        bench.idle(1)
        self.assertEqual((status(bench), len(edges(bench))), (TDRE, 1))
        bench.write("SMC10", BITS[5])
        self.assertEqual(bench.machine.assumed.get(42), 1)
        bench.idle(4000)
        self.assertEqual(len(edges(bench)), 11)

    def test_the_format_of_a_byte_that_comes_in(self):
        bench = uart()
        pulse = next_pulse(bench)
        drive(bench, frame(0xB4), pulse, 40 * CYCLE)
        bench.run_to(pulse + 100 * CYCLE)
        bench.write("SMC10", BITS[8])  # the same again changes nothing
        self.assertNotIn(42, bench.machine.assumed)
        bench.write("SMC10", BITS[5] | PEN | BDS)
        self.assertEqual(bench.machine.assumed.get(42), 1)
        bench.run_to(pulse + 390 * CYCLE)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xB4))

    def test_settings_that_change_within_the_start_bit(self):
        """Assumption 42: a byte is on its way from the first low sample on, at 10 cycles here."""
        for register, value, end in (
            # The format is taken with the third low sample, and the stop bit is a wrong parity.
            ("SMC10", BITS[8] | PEN, PER),
            ("PSSR0", BRGE, None),
            ("PSSR0", BRGE | 1, None),
            ("BRSR0", 11, None),
        ):
            for place, marks in ((5, 0), (15, 1), (25, 1), (35, 1)):
                with self.subTest(register, value=value, place=place):
                    bench = uart()
                    pulse = next_pulse(bench)
                    drive(bench, frame(0x3A), pulse + 1, 40 * CYCLE)
                    bench.run_to(pulse + place * CYCLE)
                    bench.write(register, value)
                    self.assertEqual(bench.machine.assumed.get(42, 0), marks)
                    if end is not None:
                        bench.idle(500)
                        self.assertEqual(status(bench), TDRE | (RDRF if place > 30 else end))

    def test_a_short_low_pulse_isnt_a_byte_any_more(self):
        """Assumption 42 ends with the next high sample."""
        bench = uart()
        pulse = next_pulse(bench)
        drive(bench, [0, 1], pulse + 1, 25 * CYCLE)
        bench.run_to(pulse + 35 * CYCLE)
        bench.write("SMC10", BITS[7])
        self.assertNotIn(42, bench.machine.assumed)

    def test_the_same_rate_again_changes_nothing(self):
        """Only another value in BRSR0 is a change."""
        bench, began = self.sending()
        bench.run_to(began + 53 * CYCLE)
        marks = dict(bench.machine.assumed)
        bench.write("BRSR0", 10)
        self.assertEqual(dict(bench.machine.assumed), marks)
        bench.idle(500)
        marks = dict(bench.machine.assumed)
        bench.write("BRSR0", 10)
        self.assertEqual(dict(bench.machine.assumed), marks)
        self.assertEqual([(time - began) // CYCLE for time, _ in edges(bench)[1:]],
                         list(range(0, 400, 40)))

    def test_brge_at_1_again_loads_the_counter(self):
        """P. 490: pulses come 10, 20, ... cycles after the last such write."""
        for wait in range(1, 11):
            with self.subTest(wait):
                bench = uart(control=TXOE | TXE)
                bench.idle(wait)
                start = bench.time_ps
                bench.write("PSSR0", BRGE)
                bench.write("TDR0", 0xFF)
                bench.idle(20)
                self.assertEqual(edges(bench)[1], (start + 10 * CYCLE, 0))

    def test_a_new_rate_leaves_the_half_pulse(self):
        """Its pulse was counted by the old value, so 6.5 lies halfway to that one."""
        bench = uart()
        pulse = next_pulse(bench)
        drive(bench, [0, 1], pulse + 1, 40 * CYCLE)
        # High at 60 cycles, low at 65 and 70, but high at 66.
        for place, level in ((62, 0), (Fraction(131, 2), 1), (68, 0), (71, 1)):
            bench.pin("P16").drive(level, at=pulse + int(place * CYCLE))
        bench.run_to(pulse + 61 * CYCLE)
        bench.write("BRSR0", 8)
        bench.idle(400)
        self.assertEqual((status(bench), bench.read("RDR0")), (TDRE | RDRF, 0xFE))

    def test_a_new_divider_right_after_a_write_to_tdr0(self):
        """P. 469: the byte moves on after one cycle of the machine clock, now 2 µs."""
        bench = uart(control=TXOE | TXE)
        start = bench.time_ps
        bench.write("TDR0", 0x55)
        bench.write("SYCC", MAIN_CR | 2)
        self.assertEqual(status(bench), 0)
        bench.idle(1)
        self.assertEqual((bench.time_ps, status(bench)), (start + 2 * US, TDRE))

    def test_a_new_rate_in_the_middle(self):
        """Assumption 42: from the next pulse on."""
        bench, began = self.sending()
        bench.run_to(began + 53 * CYCLE)  # 7 cycles before a pulse; 2 more until the next bit
        bench.write("BRSR0", 20)
        bench.idle(1000)
        self.assertEqual([(time - began) // CYCLE for time, _ in edges(bench)[1:]],
                         [0, 40, *range(60 + 2 * 20, 100 + 8 * 80, 80)])
        self.assertEqual(bench.machine.assumed.get(42), 1)

    def test_the_generator_stops_in_the_middle(self):
        """Assumption 42: the byte waits. 1 in BRGE loads the counter anew, p. 490."""
        bench, began = self.sending()
        bench.run_to(began + 53 * CYCLE)  # pulses at 60, 70 and 80 are left of this bit
        bench.write("PSSR0", 0)
        bench.idle(1000)
        self.assertEqual(len(edges(bench)), 3)
        start = bench.time_ps
        bench.write("PSSR0", BRGE)
        bench.idle(400)
        self.assertEqual([(time - start) // CYCLE for time, _ in edges(bench)[3:]],
                         [30 + 40 * n for n in range(8)])
        self.assertEqual(bench.machine.assumed.get(42), 2)

    def test_a_receiver_without_pulses_waits_as_well(self):
        bench = uart()
        pulse = next_pulse(bench)
        for place in (20, 62, 67):  # in the search, before the half pulse, and after it
            with self.subTest(place):
                there = bench.machine.snapshot()
                bench.pin("P16").drive(0, at=pulse)
                bench.run_to(pulse + place * CYCLE)
                bench.write("PSSR0", 0)
                bench.idle(5000)
                self.assertEqual(status(bench), TDRE)
                start = bench.time_ps
                bench.write("PSSR0", BRGE)
                left = 39 - place // 10
                bench.run_to(start + (10 * left - 1) * CYCLE)
                self.assertEqual(status(bench), TDRE)
                bench.idle(1)
                self.assertEqual(status(bench), TDRE | FER)
                bench.machine.restore(there)

    def test_the_line_moves_while_there_are_no_pulses(self):
        bench = uart()
        bench.idle(50)
        bench.write("PSSR0", 0)
        bench.pin("P16").drive(0)
        bench.idle(500)
        start = bench.time_ps
        bench.write("PSSR0", BRGE)  # the first three pulses are low, after the high one before
        bench.run_to(start + 380 * CYCLE - CYCLE)
        self.assertEqual(status(bench), TDRE)
        bench.idle(11)
        self.assertEqual(status(bench), TDRE | FER)


# ---- A program ----


class ProgramTest(unittest.TestCase):
    INBOX = 0x0200

    def loopback(self, pss, brs, data, **settings):
        """Sends data and receives it by interrupt, over a wire from P15 to P16."""
        code = assemble(f"""
        .org 0x9000
start:  MOVW SP,#0x0480
        MOVW IX,#data           ; the next byte to send
        MOVW EP,#{self.INBOX}   ; where the next one that comes in goes
        MOV 0x06,#0x60          ; PLLC: 16 MHz
        MOV 0x07,#{PLL}         ; SYCC
wait:   MOV A,0x07
        CMP A,#0xFC
        BNE wait
        MOV 0x7A,#0xFC          ; ILR1: level 0 for request 4
        MOV A,#{BRGE | pss}
        MOV 0x0FBE,A            ; PSSR0
        MOV A,#{brs}
        MOV 0x0FBF,A            ; BRSR0
        MOV 0x56,#{BITS[8] | PEN}
        MOVW A,#0x0030
        MOVW PS,A
        SETI
        MOV 0x57,#{TXOE | RERC | RXE | TXE | RIE | TEIE}
loop:   JMP loop

serial: PUSHW A
        BBC 0x58:2,send         ; RDRF
        MOV A,0x5A
        MOV @EP,A
        INCW EP
send:   BBC 0x57:0,done         ; TEIE
        BBC 0x58:0,done         ; TDRE
        MOV A,@IX+0
        MOV 0x59,A
        INCW IX
        MOVW A,IX
        MOVW A,#end
        CMPW A
        BNE done
        CLRB 0x57:0             ; that was the last one
done:   POPW A
        RETI

data:   .db {", ".join(map(str, data))}
end:
        .org 0xfff2
        .dw serial
        .org 0xfffd
        .db 0
        .dw start
""")
        m = Machine(image=code, **settings)
        m.wire("P15", "P16")
        m.pin("P16").pull(1)
        m.record_pins("P15")
        return m

    def test_loopback_by_interrupt(self):
        """Every edge, by hand: a bit is 1,664 or 416 cycles of 62,500 ps, eleven to a byte."""
        data = b"Hi \x00\xff\x55\xaa~"
        for pss, brs, bit in ((1, 208, 104 * US), (0, 104, 26 * US)):
            for time_from in ("table", "extras"):
                with self.subTest(bit, time_from=time_from):
                    m = self.loopback(pss, brs, data, time_from=time_from)
                    m.run_for(ms=1 + (len(data) + 1) * 11 * bit / 10**9)
                    self.assertEqual(m.reg.ep, self.INBOX + len(data))
                    self.assertEqual(bytes(m.ram[self.INBOX:m.reg.ep]), data)
                    found = [(change.time_ps, change.level) for change in m.log]
                    self.assertEqual(found[0][1], 1)
                    began = found[1][0]
                    levels = [level for byte in data for level in frame(byte, parity=0)]
                    self.assertEqual(found[1:], [
                        (began + n * bit, level) for n, level in enumerate(levels)
                        if n == 0 or level != levels[n - 1]])
                    self.assertEqual(m.report().unusual, ())

    def test_a_restored_machine_runs_the_same(self):
        """From many places, most of them inside a byte that goes out and comes in."""
        data = b"Hi \x00"
        straight = self.loopback(0, 104, data)
        places = []
        for _ in range(40):
            straight.run(max_instructions=199)
            places.append(straight.snapshot())
        self.assertEqual(bytes(straight.ram[self.INBOX:self.INBOX + 4]), data)
        for n, place in enumerate(places[:-1]):
            other = self.loopback(0, 104, data)
            other.restore(place)
            for later in places[n + 1:n + 6]:
                other.run(max_instructions=199)
                self.assertEqual(state(other), later.core)


# ---- Against a second UART ----


class Model:
    """The same UART, made in another way. Its time is counted in cycles, as fractions.

    It looks at the line at every pulse and halfway between them, writes down what it saw, and
    finds start bits and data in that. A frame to send is a list with a level for each pulse.
    """

    def __init__(self, mode, first, period):
        self.mode, self.first, self.period = mode, Fraction(first), period
        self.half = 0  # how many half pulses are done, the first of them being a whole one
        self.line = [(Fraction(-1), 1)]
        self.seen, self.search_from, self.third_low = {}, None, None
        self.bits = []
        self.tdr = self.rdr = 0
        self.flags = TDRE
        self.txe = False
        self.load_at, self.levels = None, None
        self.out, self.edges = 1, []

    def bits_in_frame(self):
        return 5 + (self.mode >> 2 & 3)

    def level_before(self, time):
        return next(level for when, level in reversed(self.line) if when < time)

    def advance(self, until):
        while True:
            time = self.first + Fraction(self.half * self.period, 2)
            if self.load_at is not None and self.load_at <= until and self.load_at < time:
                self.load_at = None
                self.load()
            elif time <= until:
                self.seen[self.half] = self.level_before(time)
                if self.half % 2 == 0:
                    self.receive(self.half)
                    self.send(time)
                self.half += 1
            else:
                return

    def receive(self, now):
        if self.search_from is None:
            return
        if self.third_low is None:
            last = [self.seen.get(now - 2 * n) for n in (3, 2, 1, 0)]
            if now - 6 >= self.search_from and last == [1, 0, 0, 0]:
                self.third_low, self.bits = now, []
        elif (now - self.third_low) % 8 == 0:
            self.bits.append(sum(self.seen[now - n] for n in (0, 1, 2)) >= 2)
            if len(self.bits) == self.bits_in_frame() + bool(self.mode & PEN) + 1:
                self.byte_is_in()
                self.third_low, self.search_from = None, now - 2

    def byte_is_in(self):
        *bits, stop = self.bits
        errors = 0 if stop else FER
        if self.mode & PEN:
            errors |= 0 if sum(bits) % 2 == bool(self.mode & TDP) else PER
            bits.pop()
        errors |= OVE if self.flags & RDRF else 0
        if not errors and not self.flags & ERRORS:
            if self.mode & BDS:
                bits.reverse()
            self.rdr = sum(bit << n for n, bit in enumerate(bits))
            self.flags |= RDRF
        self.flags |= errors

    def load(self):
        levels = frame(self.tdr, bits=self.bits_in_frame(), stops=2 if self.mode & SBL else 1,
                       parity=bool(self.mode & TDP) if self.mode & PEN else None,
                       msb_first=bool(self.mode & BDS))
        self.levels = [level for level in levels for _ in range(4)]
        self.flags |= TDRE

    def send(self, time):
        if self.levels is None:
            return
        if not self.levels:
            if self.flags & TDRE:
                self.flags |= TCPL
                self.levels = None
                return
            self.load()
        self.put_out(self.levels.pop(0), time)

    def put_out(self, level, time):
        if level != self.out:
            self.edges.append((time, level))
        self.out = level

    def write_tdr(self, now, value):
        if self.flags & TDRE:
            self.tdr = value
            self.flags &= ~TDRE
            self.begin(now)

    def begin(self, now):
        if self.txe and self.load_at is None and self.levels is None and not self.flags & TDRE:
            self.load_at = now + 1

    def control(self, now, value):
        if not value & RERC:
            self.flags &= ~ERRORS
        self.txe = bool(value & TXE)
        if self.txe:
            self.begin(now)
        else:
            self.flags |= TDRE | (TCPL if self.levels is not None else 0)
            self.load_at = self.levels = None
            self.put_out(1, now)
        if not value & RXE:
            self.search_from = self.third_low = None
        elif self.search_from is None:
            self.search_from = self.half + self.half % 2


class PageTest(unittest.TestCase):
    def test_the_example_on_the_page(self):
        page = Path(__file__).resolve().parent.parent / "docs/uart-sio.md"
        (example,) = re.findall(r"```python\n(.*?)```", page.read_text(encoding="utf-8"), re.S)
        self.assertIn("assert ", example)
        exec(example, {})


class RandomTest(unittest.TestCase):
    """Random formats, rates, bytes and gaps, against the model."""

    def test_against_the_model(self):
        seen = 0
        for seed in range(120):
            with self.subTest(seed):
                seen |= self.compare(random.Random(seed), looped=seed % 3 == 0)
        self.assertEqual(seen, 0x3F)  # each of the flags came up

    def compare(self, dice, looped):
        hz = dice.choice((4_000_000, 3_930_001, 4_071_113))
        cycle = Fraction(16 * 10**12, hz)
        bench = Bench(main_cr_hz=hz)
        start = bench.time_ps
        bench.machine.record_pins("P15")
        bench.pin("P16").pull(1)
        pss, brs = dice.randrange(4), dice.randrange(2, 30)
        mode = dice.randrange(64) << 2
        bench.write("SMC10", mode)
        bench.write("BRSR0", brs)
        now = dice.randrange(1, 20)
        bench.idle(now)
        bench.write("PSSR0", BRGE | pss)
        # The prescaler had counted 7 cycles at the start.
        by = 1 << pss
        first = ((7 + now) // by + brs) * by - 7
        model = Model(mode, first, brs * by)
        if looped:
            bench.wire("P15", "P16")
            model.line = model.edges
            model.edges.append((Fraction(-1), 1))
        control = TXOE | RXE | TXE | RERC
        bench.write("SMC20", control)
        model.control(now, control)
        bit = 4 * brs * by
        ends_at = Fraction(now)
        seen = 0
        for _ in range(150):
            if not looped and ends_at < now + bit:
                ends_at = self.board_sends(dice, bench, model, start, cycle,
                                           max(now, ceil(ends_at)), bit)
            steps = dice.choice((1, dice.randrange(1, 3 * brs * by), dice.randrange(1, 4 * bit)))
            bench.idle(steps)
            now += steps
            model.advance(now)
            what = dice.randrange(12)
            if what < 4:
                value = dice.randrange(256)
                bench.write("TDR0", value)
                model.write_tdr(now, value)
            elif what < 8:
                self.assertEqual(bench.read("RDR0"), model.rdr)
                model.flags &= ~RDRF
            elif what == 8:
                bench.write("SSR0", 0)
                model.flags &= ~TCPL
            elif what < 11:
                value = control & ~RERC
                bench.write("SMC20", value)
                model.control(now, value)
            elif dice.randrange(3) == 0:
                control ^= dice.choice((RXE, TXE))
                bench.write("SMC20", control)
                model.control(now, control)
            self.assertEqual((status(bench), bench.pin("P15").output), (model.flags, model.out))
            seen |= model.flags
        wanted = [(time, level) for time, level in model.edges if time >= 0]
        got = edges(bench)[1:]
        self.assertEqual([level for _, level in got], [level for _, level in wanted])
        for (time, _), (cycles, _) in zip(got, wanted):
            self.assertLessEqual(abs(time - start - cycles * cycle), 1)
        return seen

    def board_sends(self, dice, bench, model, start, cycle, first, bit):
        """A frame that is mostly right, at a rate that is mostly right. Returns its end."""
        levels = frame(dice.randrange(256), bits=model.bits_in_frame(),
                       parity=dice.random() < 0.8 and bool(model.mode & TDP)
                       if model.mode & PEN else None,
                       stops=dice.choice((1, 1, 2)), msb_first=bool(model.mode & BDS))
        if dice.random() < 0.1:
            levels[-1] = 0
        levels.append(1)
        length = bit * (1 + Fraction(dice.choice((0, 0, dice.randrange(-800, 801))), 10_000))
        # A seventh of a cycle keeps them off the pulses.
        at = first + dice.choice((0, dice.randrange(3 * bit))) + Fraction(1, 7)
        places = [(at + n * length, level) for n, level in enumerate(levels)]
        if dice.random() < 0.3:  # and a short disturbance
            place = at + dice.randrange(1, 9 * bit) + Fraction(1, 11)
            level = next(level for time, level in reversed(places) if time < place)
            width = Fraction(dice.randrange(1, bit // 2), 1) + Fraction(1, 13)
            inside = [(time, level) for time, level in places if not
                      place <= time <= place + width]
            after = next(level for time, level in reversed(places) if time < place + width)
            places = sorted([*inside, (place, 1 - level), (place + width, after)])
        for time, level in places:
            bench.pin("P16").drive(level, at=start + round(time * cycle))
            model.line.append((time, level))
        return places[-1][0]


if __name__ == "__main__":
    unittest.main()
