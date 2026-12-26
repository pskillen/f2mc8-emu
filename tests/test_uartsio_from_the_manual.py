"""The UART/SIO of the MB95F636K, tested by the manuals alone.

These tests were written from the manuals alone, by a model of another maker than the
emulator's, without sight of the code. So where a test and the emulator disagree, look into the
pages that it names before you change either. The page numbers are the printed ones. HM is
MN702-00009, DS is 002-04627.

Later the numbers of docs/assumptions.md were added, the pages on the baud rate generator were
put right, and three tests were fitted to what the pages leave open.
"""

import unittest
from itertools import product

from f2mc8emu import StopError
from f2mc8emu.testing import Bench


# HM pp. 25, 28 and bench.md. Main CR at 4 MHz, DIV = 11 after reset.
MCLK = 16 * 10**12 // 4_000_000
# HM pp. 463, 486, 488, 491. PSS selects the divisor of MCLK.
DIVISORS = (1, 2, 4, 8)
PER, OVE, FER, RDRF, TCPL, TDRE = 32, 16, 8, 4, 2, 1
TXOE, RERC, RXE, TXE, RIE, TCIE, TEIE = 64, 32, 16, 8, 4, 2, 1
IRQ = 4  # DS p. 56


def bit_time(pss, brs, cycle=MCLK):
    # Four BRCLK periods per asynchronous bit.
    return 4 * brs * DIVISORS[pss] * cycle


def formats():
    # HM pp. 464, 477-478. With PEN off, exercise both TDP values too.
    for width, msb, pen, odd, stops in product(range(5, 9), range(2),
                                               range(2), range(2), (1, 2)):
        mode = (msb << 7) | (pen << 6) | (odd << 5) | ((stops - 1) << 4)
        mode |= (width - 5) << 2
        yield mode, width, msb, pen, odd, stops


def frame(data, width=8, msb=0, pen=0, odd=0, stops=1):
    # HM pp. 464, 477, 483-484. Count only the selected data bits.
    digits = format(data & ((1 << width) - 1), f"0{width}b")
    bits = list(map(int, digits if msb else digits[::-1]))
    parity = [(sum(bits) + odd) % 2] if pen else []
    return [0] + bits + parity + [1] * stops


def drive(bench, start, period, bits):
    pin = bench.pin("P16")
    for index, level in enumerate(bits):
        pin.drive(level, at=start + index * period)
    if not bits[-1]:
        pin.drive(1, at=start + len(bits) * period)


def configured(mode=0x0C, pss=0, brs=4, bench=None):
    # HM p. 462, with BRGE enabled only after loading BRS (pp. 490-491).
    if bench is None:
        bench = Bench()
    bench.pin("P16").drive(1)
    bench.write("DDR1", 0)
    bench.write("ILR1", 0xFE)  # L04 = 1, HM pp. 73-74, DS p. 56
    bench.write("PSSR0", pss)
    bench.write("BRSR0", brs)
    bench.write("SMC10", mode)
    bench.write("SMC20", RERC)
    bench.write("PSSR0", 4 | pss)
    return bench


def change_bit(bench, register, mask, on):
    value = bench.read(register, rmw=True)
    bench.write(register, value | mask if on else value & ~mask)


class UARTTest(unittest.TestCase):
    def status(self, bench, value, irq=False):
        self.assertEqual(bench.read("SSR0"), value)
        self.assertEqual(bench.read("SSR0", rmw=True), value)
        self.assertEqual(bench.requests, {IRQ} if irq else set())

    def refused(self, bench, register, value, reason):
        before = bench.read(register)
        with self.assertRaises(StopError) as caught:
            bench.write(register, value)
        self.assertEqual(caught.exception.stop.reason, reason)
        self.assertEqual(bench.read(register), before)
        self.assertEqual(bench.read(register, rmw=True), before)

    def test_reset_and_register_reads(self):
        """DS pp. 25-26, 28, HM pp. 65, 84, 477-484, 490-491. Both reset causes."""
        bench = Bench()
        for cause in ("power-on", "pin"):
            with self.subTest(cause=cause):
                if cause == "pin":
                    configured(0xFC, 3, 255, bench)
                    bench.write("SMC20", RERC | TXOE | TEIE)
                    bench.write("TDR0", 0xA5)
                    bench.reset("pin")
                for register, initial in (("SMC10", 0), ("SMC20", 0x20),
                                          ("SSR0", 1), ("TDR0", 0), ("RDR0", 0),
                                          ("PSSR0", 0), ("BRSR0", 0)):
                    for rmw in (False, True):
                        self.assertEqual(bench.read(register, rmw=rmw), initial,
                                         (register, rmw))
                self.assertIsNone(bench.pin("P15").output)
                self.assertIsNone(bench.pin("P16").output)
                self.assertEqual(bench.requests, set())
                self.assertEqual(bench.machine.notes, {})

    def test_control_readback_and_unused_bits(self):
        """HM pp. 461, 477-482, 490-491, DS p. 56. RERC reads high, unused bits low."""
        bench = Bench()
        for mode in range(0, 256, 4):
            bench.write("SMC10", mode)
            self.assertEqual(bench.read("SMC10"), mode)
            self.assertEqual(bench.read("SMC10", rmw=True), mode)
        for pss in range(4):
            bench.write("PSSR0", 0xF8 | pss)
            self.assertEqual(bench.read("PSSR0"), pss)
            self.assertEqual(bench.read("PSSR0", rmw=True), pss)
        for count in (2, 3, 128, 254, 255):
            bench.write("BRSR0", count)
            self.assertEqual(bench.read("BRSR0"), count)
            self.assertEqual(bench.read("BRSR0", rmw=True), count)
        bench.write("PSSR0", 0xFF)
        self.assertEqual(bench.read("PSSR0"), 7)
        self.assertEqual(bench.read("PSSR0", rmw=True), 7)
        bench.write("SSR0", 0xFF)
        self.status(bench, TDRE)
        bench.write("SMC20", TXOE | TEIE)
        self.assertEqual(bench.read("SMC20"), TXOE | RERC | TEIE)
        self.assertEqual(bench.read("SMC20", rmw=True), TXOE | RERC | TEIE)
        self.status(bench, TDRE, True)

    def test_unsupported_modes_and_clock_output(self):
        """HM pp. 460, 470, 478-479, DS p. 11. SIO, its external clock and clock output."""
        bench = configured(0xAC)
        for mode in (0x0D, 0x0F):
            with self.subTest(mode=mode):
                self.refused(bench, "SMC10", mode, "unbuilt-mode")
        self.refused(bench, "SMC20", 0xE0, "unbuilt-mode")
        self.assertIsNone(bench.pin("P15").output)

    def test_external_clock_forbidden_in_uart(self):
        """HM pp. 463, 478. CKS alone is prohibited with MD clear."""
        bench = configured()
        self.refused(bench, "SMC10", 0x0E, "reserved-setting")

    def test_forbidden_baud_counts(self):
        """HM pp. 463, 488, 491. Both counts below two are forbidden in UART.

        While the UART is off they are taken: p. 462 sets PSSR0 before BRSR0 (assumption 44).
        """
        for pss in range(4):
            for count in (0, 1):
                with self.subTest(pss=pss, count=count):
                    bench = Bench()
                    bench.write("PSSR0", pss)
                    bench.write("BRSR0", 2)
                    bench.write("PSSR0", 4 | pss)
                    bench.write("SMC20", RERC | TXE)
                    self.refused(bench, "BRSR0", count, "reserved-setting")

    def test_protected_settings_during_a_frame(self):
        """HM pp. 463-465, 468, 478, 488, 491, DS p. 11. Keep mode and baud fixed.

        No page says that the chip refuses such a write: assumption 42.
        """
        for sending in (False, True):
            with self.subTest(sending=sending):
                bench = configured()
                period = bit_time(0, 4)
                if sending:
                    bench.write("SMC20", RERC | TXOE | TXE)
                    bench.write("TDR0", 0x55)
                else:
                    bench.write("SMC20", RERC | RXE)
                    drive(bench, bench.time_ps + period, period, frame(0x55))
                bench.run_to(bench.time_ps + 4 * period)
                self.assertNotIn(42, bench.machine.assumed)
                bench.write("SMC10", 0x8C)
                self.assertEqual(bench.machine.assumed[42], 1)
                bench.write("BRSR0", 5)
                self.assertEqual(bench.machine.assumed[42], 2)

    def test_port_ownership_and_latches(self):
        """DS pp. 11, 24, HM pp. 83-84, 460, 463-464, 479, 488. TXOE overrides DDR1.

        What a plain read shows of P15 while its direction bit is 1 is assumption 25.
        """
        for direction in (0, 0x20):
            with self.subTest(direction=direction):
                bench = configured()
                tx, rx = bench.pin("P15"), bench.pin("P16")
                bench.write("PDR1", 0)
                bench.write("DDR1", 0x9F | direction)
                self.assertEqual(tx.output, 0 if direction else None)
                self.assertIsNone(rx.output)
                bench.write("SMC20", RERC | TXOE | TXE | RXE)
                self.assertEqual(tx.output, 1)
                seen = 0x40 if direction else 0x60
                self.assertEqual(bench.read("PDR1") & seen, seen)
                self.assertEqual(bench.read("PDR1", rmw=True), 0)
                bench.write("TDR0", 0)
                bench.run_to(bench.time_ps + 2 * bit_time(0, 4))
                self.assertEqual(tx.output, 0)
                bench.write("PDR1", 0x20)
                self.assertEqual(bench.read("PDR1") & seen, 0x40)
                self.assertEqual(bench.read("PDR1", rmw=True), 0x20)
                change_bit(bench, "SMC20", TXOE, False)
                self.assertEqual(tx.output, 1 if direction else None)
                change_bit(bench, "SMC20", RXE, False)
                rx.release()
                bench.write("DDR1", 0xFF)
                bench.write("PDR1", 0x40)
                self.assertEqual((rx.output, tx.output), (1, 0))

    def test_first_transfer_after_txe(self):
        """HM pp. 461, 468-469 Fig. 22.6-7, 480, 482, 484, DS p. 56."""
        bench = configured()
        bench.write("SMC20", RERC | TXOE | TXE | TEIE)
        self.status(bench, TDRE, True)
        written = bench.time_ps
        bench.write("TDR0", 0xA5)
        self.status(bench, 0)
        change_bit(bench, "SSR0", 0x40, True)
        self.status(bench, 0)
        self.assertEqual(bench.read("TDR0"), 0xA5)
        self.assertEqual(bench.read("TDR0", rmw=True), 0xA5)
        bench.write("TDR0", 0x5A)
        self.assertEqual(bench.read("TDR0"), 0xA5)
        self.status(bench, 0)
        bench.run_to(written + MCLK)
        self.status(bench, TDRE, True)
        bench.write("TDR0", 0x5A)
        self.status(bench, 0)
        self.assertEqual(bench.read("TDR0"), 0x5A)

    def test_preload_then_enable(self):
        """HM pp. 463, 468-469 Fig. 22.6-8, 482, 484, 488, DS pp. 11, 56."""
        bench = configured()
        bench.write("SMC20", RERC | TXOE | TEIE)
        bench.machine.record_pins("P15")
        bench.write("TDR0", 0x55)
        bench.run_to(bench.time_ps + 10 * bit_time(0, 4))
        self.status(bench, 0)
        self.assertEqual(bench.machine.log, [])
        change_bit(bench, "SMC20", TXE, True)
        bench.run_to(bench.time_ps + bit_time(0, 4))
        self.status(bench, TDRE, True)
        self.assertEqual(bench.machine.log[0].level, 0)
        self.assertEqual(bench.pin("P15").output, 0)

    def test_replace_preload_while_disabled(self):
        """HM pp. 480, 482, 484, DS p. 56. A zero written to TXE frees TDR without TCPL."""
        bench = configured()
        bench.write("SMC20", RERC | TXOE | TCIE)
        bench.write("TDR0", 0x81)
        bench.write("TDR0", 0x7E)
        self.assertEqual(bench.read("TDR0"), 0x81)
        self.status(bench, 0)
        change_bit(bench, "SMC20", TXE, False)
        self.status(bench, TDRE)
        bench.write("TDR0", 0x7E)
        self.assertEqual(bench.read("TDR0"), 0x7E)
        self.status(bench, 0)

    def start_tx(self, bench, data, period, enables=TCIE, cycle=MCLK):
        bench.write("SMC20", RERC | TXOE | TXE | enables)
        self.assertEqual(bench.pin("P15").output, 1)
        bench.machine.record_pins("P15")
        written = bench.time_ps
        bench.write("TDR0", data)
        self.status(bench, 0)
        bench.run_to(written + cycle)
        self.status(bench, TDRE, bool(enables & TEIE))
        # Use the falling edge only as the time origin for the bit intervals.
        for _ in range(2 * period // cycle):
            if bench.machine.log:
                break
            bench.idle(1)
        self.assertTrue(bench.machine.log, "no start bit")
        first = bench.machine.log[0]
        self.assertEqual((first.pin, first.level), ("P15", 0))
        return first.time_ps

    def check_edges(self, bench, start, period, bits, cycle=MCLK):
        # HM pp. 464, 468. Edge i is start + i * (4 * BRS * divisor * MCLK).
        expected = []
        previous = 1
        for index, level in enumerate(bits):
            if level != previous:
                when = start + index * period
                if index:
                    bench.run_to(when - cycle)
                    self.assertEqual(bench.pin("P15").output, previous)
                    self.assertEqual(len(bench.machine.log), len(expected))
                    bench.run_to(when)
                    self.assertEqual(bench.pin("P15").output, level)
                expected.append((when, "P15", level))
                previous = level
        end = start + len(bits) * period
        bench.run_to(end - cycle)
        self.status(bench, TDRE)
        bench.run_to(end)
        self.status(bench, TDRE | TCPL, True)
        self.assertEqual(bench.pin("P15").output, 1)
        self.assertEqual([(e.time_ps, e.pin, e.level) for e in bench.machine.log],
                         expected)

    def test_transmit_formats_and_completion(self):
        """HM pp. 463-464, 468-469, 477-478, 482, 484, 488, 491, DS pp. 11, 56."""
        period = bit_time(0, 4)
        for mode, *fields in formats():
            for data in (0xD6, 0x69):
                with self.subTest(mode=mode, data=data):
                    bench = configured(mode)
                    start = self.start_tx(bench, data, period)
                    self.check_edges(bench, start, period, frame(data, *fields))

    def test_all_divisors_and_baud_boundaries(self):
        """HM pp. 25, 28, 57-59, 463-464, 468-469, 486, 488-491, DS pp. 11, 56."""
        for pss, count in product(range(4), (2, 3, 20, 130, 254, 255)):
            with self.subTest(pss=pss, count=count):
                bench = configured(0x0C, pss, count)
                period = bit_time(pss, count)
                start = self.start_tx(bench, 0x55, period)
                self.check_edges(bench, start, period, frame(0x55))

    def test_machine_clock_division(self):
        """HM pp. 25, 28, 464, 468-469, 488, 491, DS pp. 11, 24, 56. DIV changes MCLK."""
        for setting, divisor in enumerate((1, 4, 8, 16)):
            with self.subTest(divisor=divisor):
                bench = Bench()
                bench.write("SYCC", 0x18 | setting)
                cycle = divisor * 10**12 // 4_000_000
                bench.idle(8)
                configured(0x0C, 2, 5, bench)
                period = bit_time(2, 5, cycle)
                start = self.start_tx(bench, 0x55, period, cycle=cycle)
                self.check_edges(bench, start, period, frame(0x55), cycle)

    def test_queued_frames_and_interrupt_selection(self):
        """HM pp. 461, 463-464, 468-469, 477-478, 480, 482, 484, 488, DS pp. 11, 56."""
        for stops, enable in product((1, 2), (TEIE, TCIE, TEIE | TCIE)):
            with self.subTest(stops=stops, enable=enable):
                bench = configured(0x6C | ((stops - 1) << 4))
                period = bit_time(0, 4)
                start = self.start_tx(bench, 0x55, period, enable)
                first = frame(0x55, pen=1, odd=1, stops=stops)
                second = frame(0xA6, pen=1, odd=1, stops=stops)
                bench.write("TDR0", 0xA6)
                self.status(bench, 0)
                bench.write("TDR0", 0xFF)
                self.assertEqual(bench.read("TDR0"), 0xA6)
                boundary = start + (1 + 8 + 1 + stops) * period
                bench.run_to(boundary - MCLK)
                self.status(bench, 0)
                self.assertEqual(bench.pin("P15").output, 1)
                bench.run_to(boundary)
                self.status(bench, TDRE, bool(enable & TEIE))
                self.assertEqual(bench.pin("P15").output, 0)
                change_bit(bench, "SMC20", TEIE, False)
                change_bit(bench, "SMC20", TCIE, True)
                self.status(bench, TDRE)
                end = boundary + (1 + 8 + 1 + stops) * period
                bench.run_to(end - MCLK)
                self.status(bench, TDRE)
                bench.run_to(end)
                self.status(bench, TDRE | TCPL, True)
                levels = [1] + first + second
                expected = [(start + i * period, bit)
                            for i, bit in enumerate(levels[1:]) if bit != levels[i]]
                self.assertEqual([(e.time_ps, e.level) for e in bench.machine.log],
                                 expected)

    def test_transmit_interrupt_enables_are_independent(self):
        """HM pp. 461, 463-464, 468-469, 480, 482, 488, DS pp. 11, 56. Mask each source."""
        bench = configured()
        period = bit_time(0, 4)
        start = self.start_tx(bench, 0x55, period, enables=0)
        change_bit(bench, "SMC20", TEIE, True)
        self.status(bench, TDRE, True)
        change_bit(bench, "SMC20", TEIE, False)
        self.status(bench, TDRE)
        bench.run_to(start + (1 + 8 + 1) * period)
        self.status(bench, TDRE | TCPL)
        change_bit(bench, "SMC20", TCIE, True)
        self.status(bench, TDRE | TCPL, True)
        change_bit(bench, "SMC20", TEIE, True)
        change_bit(bench, "SMC20", TCIE, False)
        self.status(bench, TDRE | TCPL, True)
        change_bit(bench, "SMC20", TEIE, False)
        self.status(bench, TDRE | TCPL)

    def test_txe_aborts_and_empties_both_stages(self):
        """HM pp. 463-464, 468-469, 480, 482, 484, 488, DS pp. 11, 56. Abort with queued data."""
        bench = configured()
        period = bit_time(0, 4)
        start = self.start_tx(bench, 0, period, TEIE | TCIE)
        bench.write("TDR0", 0xFF)
        bench.run_to(start + 3 * period)
        self.status(bench, 0)
        change_bit(bench, "SMC20", TXE, False)
        self.status(bench, TDRE | TCPL, True)
        self.assertEqual(bench.pin("P15").output, 1)
        change_bit(bench, "SSR0", TCPL, False)
        self.status(bench, TDRE, True)
        change_bit(bench, "SMC20", TEIE, False)
        self.status(bench, TDRE)
        bench.run_to(start + 20 * period)
        self.status(bench, TDRE)
        self.assertEqual(bench.pin("P15").output, 1)

    def test_completion_clear_priority(self):
        """HM pp. 463-464, 468-469, 478, 480, 482, 488, DS pp. 11, 56. Completion wins."""
        period = bit_time(0, 4)
        for offset in (-1, 0, 1):
            with self.subTest(offset=offset):
                bench = configured(0x1C)
                start = self.start_tx(bench, 0x55, period)
                end = start + (1 + 8 + 2) * period
                bench.run_to(end + (offset - 1) * MCLK)
                self.status(bench, TDRE if offset <= 0 else TDRE | TCPL, offset > 0)
                bench.write("SSR0", 0, cycles=1)
                if offset < 0:
                    self.status(bench, TDRE)
                    bench.idle(1)
                self.status(bench, TDRE if offset > 0 else TDRE | TCPL, offset <= 0)
                bench.write("SSR0", TCPL)
                self.status(bench, TDRE if offset > 0 else TDRE | TCPL, offset <= 0)
                change_bit(bench, "SSR0", 0x80, True)
                self.status(bench, TDRE if offset > 0 else TDRE | TCPL, offset <= 0)
                change_bit(bench, "SSR0", TCPL, False)
                self.status(bench, TDRE)

    def test_brg_disable_and_restart(self):
        """HM pp. 464-465, 480, 486, 488, 490-491, DS pp. 11, 56. BRGE gates BRCLK."""
        bench = configured()
        period = bit_time(0, 4)
        change_bit(bench, "PSSR0", 4, False)
        bench.write("SMC20", RERC | RXE | RIE)
        start = bench.time_ps + period
        drive(bench, start, period, frame(0xA5))
        bench.run_to(start + 11 * period)
        self.status(bench, TDRE)
        bench.write("SMC20", RERC)
        bench.write("BRSR0", 7)
        bench.write("PSSR0", 5)
        period = bit_time(1, 7)
        start = self.start_tx(bench, 0x55, period)
        bench.run_to(start + 2 * period)
        self.assertEqual(bench.pin("P15").output, 0)
        change_bit(bench, "PSSR0", 4, False)
        bench.run_to(start + 12 * period)
        self.status(bench, TDRE)
        self.assertEqual(bench.pin("P15").output, 0)
        self.assertEqual(len(bench.machine.log), 3)

    def test_brg_reload_by_writing_one_again(self):
        """HM pp. 464, 468-469, 488, 490-491, DS pp. 11, 56. BRGE loads current BRS."""
        bench = configured(0x0C, 1, 3)
        bench.write("BRSR0", 9)
        bench.write("PSSR0", 5)
        period = bit_time(1, 9)
        start = self.start_tx(bench, 0x55, period)
        self.check_edges(bench, start, period, frame(0x55))

    def receive(self, mode=0x0C, pss=0, brs=4, interrupts=True):
        bench = configured(mode, pss, brs)
        bench.write("SMC20", RERC | RXE)
        if interrupts:
            change_bit(bench, "SMC20", RIE, True)
        self.status(bench, TDRE)
        # Allow idle high samples, then put the falling edge between MCLK edges.
        period = bit_time(pss, brs)
        start = bench.time_ps + 2 * period + MCLK // 2
        return bench, start, period

    def first_stop(self, bench, start, period, before_stop, flags):
        # HM pp. 461, 465-467, 478. The first stop bit contains the decision.
        # The first low sample can lag the edge by up to one BRCLK period.
        stop = start + before_stop * period
        bench.run_to(stop - MCLK)
        self.status(bench, TDRE)
        while bench.time_ps + MCLK < stop + period:
            bench.idle(1)
            if bench.read("SSR0") != TDRE:
                self.status(bench, TDRE | flags, True)
                return bench.time_ps
            self.assertEqual(bench.requests, set())
        self.fail("no receive decision in the first stop bit")

    def test_receive_formats_and_read_to_clear(self):
        """HM pp. 461-467, 477-478, 480-483, DS pp. 11, 24-26, 56."""
        for mode, width, msb, pen, odd, stops in formats():
            with self.subTest(mode=mode):
                bench, start, period = self.receive(mode)
                data = 0xD6
                drive(bench, start, period, frame(data, width, msb, pen, odd, stops))
                self.first_stop(bench, start, period, 1 + width + pen, RDRF)
                change_bit(bench, "SSR0", 0x80, True)
                self.status(bench, TDRE | RDRF, True)
                change_bit(bench, "SMC20", RXE, False)
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), data & ((1 << width) - 1))
                self.status(bench, TDRE)

    def test_receive_at_baud_limits(self):
        """HM pp. 463-467, 483, 486, 488-491, DS pp. 11, 56. Both endpoints per PSS."""
        for pss, count in product(range(4), (2, 255)):
            with self.subTest(pss=pss, count=count):
                bench, start, period = self.receive(0x0C, pss, count)
                drive(bench, start, period, frame(0x96))
                bench.run_to(start + 9 * period - MCLK)
                self.status(bench, TDRE)
                bench.run_to(start + 10 * period)
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), 0x96)
                self.status(bench, TDRE)

    def test_read_modify_write_read_of_rdr(self):
        """HM pp. 463-465, 482-483, 488, DS pp. 11, 26, 56. A read consumes RDRF."""
        bench, start, period = self.receive()
        drive(bench, start, period, frame(0x5C))
        bench.run_to(start + (1 + 8 + 1) * period)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0", rmw=True), 0x5C)
        self.status(bench, TDRE)

    def test_receive_rate_tolerance(self):
        """HM pp. 463-467, 478, 483, 488, DS pp. 11, 56. Peer baud at ±3 percent."""
        # 1/baud_peer = 100 * 4 * BRS * divisor * MCLK / (100 + percent).
        for percent in (-3, 3):
            with self.subTest(percent=percent):
                bench, start, period = self.receive(0, 0, 100 + percent)
                peer = 100 * period // (100 + percent)
                drive(bench, start, peer, frame(0x15, width=5))
                bench.run_to(start + 8 * max(peer, period))
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), 0x15)

    def test_start_requires_three_low_samples(self):
        """HM pp. 463, 465, 467 Fig. 22.6-5, 482-483, 488, DS pp. 11, 56."""
        for low_ticks in (1, 2, 3, 4):
            with self.subTest(low_ticks=low_ticks):
                bench, start, period = self.receive()
                # A whole number of BRCLK intervals, with neither end on MCLK.
                pin = bench.pin("P16")
                pin.drive(0, at=start)
                pin.drive(1, at=start + low_ticks * (period // 4))
                bench.run_to(start + 11 * period)
                if low_ticks < 3:
                    self.status(bench, TDRE)
                else:
                    self.status(bench, TDRE | RDRF, True)
                    self.assertEqual(bench.read("RDR0"), 0xFF)

    def test_majority_sampling(self):
        """HM pp. 463, 465, 467 Fig. 22.6-5, 483, 488, DS pp. 11, 56. D0 samples."""
        # Sweep the narrow pulse across all possible sample positions.
        for begin, length in [(i, 1) for i in range(12, 18)] + [(12, 6)]:
            with self.subTest(begin=begin, length=length):
                bench, start, period = self.receive(brs=8)
                half = period // 8
                pin = bench.pin("P16")
                pin.drive(0, at=start)
                # D0 at 6, 6.5 and 7 BRCLK periods after the first low sample.
                # The first low sample is within one BRCLK of the falling edge.
                # A half-tick pulse covers at most one sample. The long pulse
                # covers the first two for every phase, ending before D1.
                pin.drive(1, at=start + begin * half)
                pin.drive(0, at=start + (begin + length) * half)
                pin.drive(1, at=start + 9 * period)
                bench.run_to(start + 10 * period)
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), int(length == 6))

    def test_receiver_disabled_and_aborted(self):
        """HM pp. 463-465, 480, 482-483, 488, DS pp. 11, 56. RXE cancels partial data."""
        bench, start, period = self.receive()
        change_bit(bench, "SMC20", RXE, False)
        drive(bench, start, period, frame(0xAA))
        bench.run_to(start + 11 * period)
        self.status(bench, TDRE)
        change_bit(bench, "SMC20", RXE, True)
        start += 12 * period
        drive(bench, start, period, frame(0x5A))
        bench.run_to(start + 5 * period)
        change_bit(bench, "SMC20", RXE, False)
        bench.run_to(start + 11 * period)
        self.status(bench, TDRE)
        self.assertEqual(bench.read("RDR0"), 0)
        change_bit(bench, "SMC20", RXE, True)
        start += 12 * period
        drive(bench, start, period, frame(0x9B))
        bench.run_to(start + 10 * period)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0"), 0x9B)

    def test_back_to_back_reception_and_late_read(self):
        """HM pp. 463-467 Fig. 22.6-3, 478, 482-483, 488, DS pp. 11, 56."""
        for stops in (1, 2):
            with self.subTest(stops=stops):
                bench, start, period = self.receive(0x0C | ((stops - 1) << 4))
                second = start + (1 + 8 + stops) * period
                drive(bench, start, period, frame(0x55, stops=stops))
                drive(bench, second, period, frame(0xA1))
                first = self.first_stop(bench, start, period, 9, RDRF)
                bench.run_to(second + 2 * period)
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), 0x55)
                self.status(bench, TDRE)
                # Same phase and character width. The stop decisions are one
                # complete first frame apart, including both stops if selected.
                done = first + (1 + 8 + stops) * period
                bench.run_to(done - MCLK)
                self.status(bench, TDRE)
                bench.run_to(done)
                self.status(bench, TDRE | RDRF, True)
                self.assertEqual(bench.read("RDR0"), 0xA1)
                self.status(bench, TDRE)

    def test_read_one_cycle_before_or_after_overrun(self):
        """HM pp. 463-467, 480-483, 488, DS pp. 11, 56. The older byte has priority."""
        for offset in (-1, 0, 1):
            with self.subTest(offset=offset):
                bench, start, period = self.receive()
                spacing = (1 + 8 + 1) * period
                drive(bench, start, period, frame(0xC2))
                drive(bench, start + spacing, period, frame(0x39))
                done = self.first_stop(bench, start, period, 9, RDRF) + spacing
                bench.run_to(done - MCLK)
                self.status(bench, TDRE | RDRF, True)
                if offset == -1:
                    self.assertEqual(bench.read("RDR0"), 0xC2)
                    self.status(bench, TDRE)
                    bench.run_to(done)
                    self.status(bench, TDRE | RDRF, True)
                    self.assertEqual(bench.read("RDR0"), 0x39)
                    self.status(bench, TDRE)
                else:
                    bench.run_to(done)
                    self.status(bench, TDRE | RDRF | OVE, True)
                    bench.run_to(done + offset * MCLK)
                    self.assertEqual(bench.read("RDR0"), 0xC2)
                    self.status(bench, TDRE | OVE, True)
                    change_bit(bench, "SMC20", RERC, False)
                    self.status(bench, TDRE)

    def test_overrun_clear_preserves_unread_byte(self):
        """HM pp. 463-466, 479-483, 488, DS pp. 11, 56. RERC and RDR clear different flags."""
        bench, start, period = self.receive()
        spacing = (1 + 8 + 1) * period
        drive(bench, start, period, frame(0x97))
        drive(bench, start + spacing, period, frame(0xB1))
        bench.run_to(start + 2 * spacing)
        self.status(bench, TDRE | RDRF | OVE, True)
        change_bit(bench, "SMC20", RXE, False)
        self.status(bench, TDRE | RDRF | OVE, True)
        change_bit(bench, "SSR0", 0x40, True)
        self.status(bench, TDRE | RDRF | OVE, True)
        change_bit(bench, "SMC20", RERC, False)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0"), 0x97)
        self.status(bench, TDRE)

    def test_parity_errors_for_each_width_and_order(self):
        """HM pp. 463-467, 477-483, 488, DS pp. 11, 56. Invert parity only."""
        for mode, width, msb, pen, odd, stops in formats():
            if not pen:
                continue
            with self.subTest(mode=mode):
                bench, start, period = self.receive(mode)
                bits = frame(0xD6, width, msb, pen, odd, stops)
                bits[1 + width] ^= 1
                drive(bench, start, period, bits)
                self.first_stop(bench, start, period, 1 + width + 1, PER)
                self.assertEqual(bench.read("RDR0"), 0)
                self.status(bench, TDRE | PER, True)
                change_bit(bench, "SMC20", RXE, False)
                self.status(bench, TDRE | PER, True)
                change_bit(bench, "SSR0", 0x80, True)
                self.status(bench, TDRE | PER, True)
                change_bit(bench, "SMC20", RERC, False)
                self.status(bench, TDRE)
                self.assertEqual(bench.read("SMC20"), RERC | RIE)
                self.assertEqual(bench.read("SMC20", rmw=True), RERC | RIE)

    def test_first_stop_only(self):
        """HM pp. 463-467, 477-483, 488, DS pp. 11, 56. Only stop one is checked."""
        for mode, width, msb, pen, odd, stops in formats():
            with self.subTest(mode=mode):
                bench, start, period = self.receive(mode)
                bits = frame(0xA5, width, msb, pen, odd, stops)
                bits[1 + width + pen] = 0
                drive(bench, start, period, bits)
                self.first_stop(bench, start, period, 1 + width + pen, FER)
                bench.run_to(start + len(bits) * period)
                self.status(bench, TDRE | FER, True)
                self.assertEqual(bench.read("RDR0"), 0)
                change_bit(bench, "SMC20", RXE, False)
                self.status(bench, TDRE | FER, True)
                change_bit(bench, "SSR0", 0x40, True)
                self.status(bench, TDRE | FER, True)
                change_bit(bench, "SMC20", RERC, False)
                self.status(bench, TDRE)

    def test_next_start_in_second_stop_position(self):
        """HM pp. 463-467, 478, 482-483, 488, DS pp. 11, 56. SBL affects transmission only."""
        bench, start, period = self.receive(0x1C)
        spacing = (1 + 8 + 1) * period
        drive(bench, start, period, frame(0xD1))
        drive(bench, start + spacing, period, frame(0x8E))
        decision = self.first_stop(bench, start, period, 9, RDRF)
        self.assertEqual(bench.read("RDR0"), 0xD1)
        bench.run_to(decision + spacing - MCLK)
        self.status(bench, TDRE)
        bench.run_to(decision + spacing)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0"), 0x8E)

    def test_error_latches_and_recovery(self):
        """HM pp. 463-466, 477, 479-483, 488, DS pp. 11, 56. Pending errors block delivery."""
        bench, start, period = self.receive(0x4C)
        spacing = (1 + 8 + 1 + 1 + 1) * period
        bad = frame(0x73, pen=1)
        bad[-2] ^= 1
        drive(bench, start, period, bad)
        drive(bench, start + spacing, period, frame(0x12, pen=1))
        bad_stop = frame(0x48, pen=1)
        bad_stop[-1] = 0
        drive(bench, start + 2 * spacing, period, bad_stop)
        drive(bench, start + 3 * spacing, period, frame(0xAB, pen=1))
        bench.run_to(start + spacing)
        self.status(bench, TDRE | PER, True)
        bench.run_to(start + 2 * spacing)
        self.status(bench, TDRE | PER, True)
        self.assertEqual(bench.read("RDR0"), 0)
        bench.run_to(start + 3 * spacing)
        self.status(bench, TDRE | PER | FER, True)
        change_bit(bench, "SMC20", RERC, False)
        self.status(bench, TDRE)
        bench.run_to(start + 4 * spacing)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0"), 0xAB)
        self.status(bench, TDRE)

    def test_simultaneous_parity_and_framing_errors(self):
        """HM pp. 463-467, 477, 479-483, 488, DS pp. 11, 56. Both checks fail."""
        bench, start, period = self.receive(0x6C)
        bits = frame(0x51, pen=1, odd=1)
        bits[-2] ^= 1
        bits[-1] = 0
        drive(bench, start, period, bits)
        self.first_stop(bench, start, period, 1 + 8 + 1, PER | FER)
        self.assertEqual(bench.read("RDR0"), 0)
        self.status(bench, TDRE | PER | FER, True)
        change_bit(bench, "SMC20", RERC, False)
        self.status(bench, TDRE)

    def test_error_clear_priority(self):
        """HM pp. 463-467, 477, 479-482, 488, DS pp. 11, 56. New errors win on the clear cycle."""
        for error, offset in product((PER, FER, OVE), (-1, 0, 1)):
            with self.subTest(error=error, offset=offset):
                bench, start, period = self.receive(0x4C)
                spacing = (1 + 8 + 1 + 1 + 1) * period
                bits = frame(0xC3, pen=1)
                if error == PER:
                    bits[-2] ^= 1
                elif error == FER:
                    bits[-1] = 0
                drive(bench, start, period, bits)
                drive(bench, start + spacing, period, bits)
                # Identical BRCLK phase and frame length. For overrun, leave
                # the first valid word unread. For PER and FER, clear the
                # first occurrence so the second transition can be seen.
                pending = RDRF if error == OVE else 0
                first = self.first_stop(bench, start, period, 10, pending or error)
                if not pending:
                    change_bit(bench, "SMC20", RERC, False)
                done = first + spacing
                bench.run_to(done + (offset - 1) * MCLK)
                before = pending | (error if offset > 0 else 0)
                self.status(bench, TDRE | before, bool(before))
                bench.write("SMC20", RXE | RIE, cycles=1)
                if offset < 0:
                    self.status(bench, TDRE | pending, bool(pending))
                    bench.idle(1)
                after = pending | (error if offset <= 0 else 0)
                self.status(bench, TDRE | after, bool(after))
                self.assertEqual(bench.read("SMC20"), RERC | RXE | RIE)

    def test_interrupt_gates_for_pending_sources(self):
        """HM pp. 461, 463-466, 477, 479-483, 488, DS pp. 11, 56. Enable and mask each source."""
        for error in (0, PER, FER, OVE):
            with self.subTest(error=error):
                bench, start, period = self.receive(0x4C, interrupts=False)
                bits = frame(0xA5, pen=1)
                if error == PER:
                    bits[-2] ^= 1
                elif error == FER:
                    bits[-1] = 0
                drive(bench, start, period, bits)
                spacing = (1 + 8 + 1 + 1) * period
                if error == OVE:
                    drive(bench, start + spacing, period, bits)
                bench.run_to(start + 2 * spacing)
                if error == OVE:
                    self.status(bench, TDRE | RDRF | OVE)
                    self.assertEqual(bench.read("RDR0"), 0xA5)
                flags = TDRE | (error or RDRF)
                self.status(bench, flags)
                change_bit(bench, "SMC20", RIE, True)
                self.status(bench, flags, True)
                change_bit(bench, "SMC20", RIE, False)
                self.status(bench, flags)

    def test_shifted_full_duplex_and_shared_irq(self):
        """HM pp. 456, 461, 463-465, 468-469, 480-483, 488, DS pp. 11, 56. Independent directions."""
        bench = configured()
        period = bit_time(0, 4)
        bench.write("SMC20", RERC | RXE | RIE)
        bench.idle(8)
        start = self.start_tx(bench, 0x55, period, TCIE | RIE | RXE)
        incoming = start + 3 * period + MCLK // 2
        drive(bench, incoming, period, frame(0xC6))
        end = start + (1 + 8 + 1) * period
        bench.run_to(end - MCLK)
        self.status(bench, TDRE)
        bench.run_to(end)
        self.status(bench, TDRE | TCPL, True)
        bench.run_to(incoming + (1 + 8 + 1) * period)
        self.status(bench, TDRE | TCPL | RDRF, True)
        self.assertEqual([(e.time_ps, e.level) for e in bench.machine.log],
                         [(start + i * period, i % 2) for i in range(10)])
        change_bit(bench, "SSR0", TCPL, False)
        self.status(bench, TDRE | RDRF, True)
        self.assertEqual(bench.read("RDR0"), 0xC6)
        self.status(bench, TDRE)


if __name__ == "__main__":
    unittest.main()
