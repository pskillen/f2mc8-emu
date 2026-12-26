"""Mode 0 on the MB95F636K. HM = MN702-00009-2v0-E, DS = 002-04627 Rev. D."""

from itertools import product
import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench


# HM p. 28, 215. The reset clock is 4 MHz divided by 16.
CYCLE = 16 * 10**12 // 4_000_000
RELOAD = 31
BIT = (RELOAD + 1) * CYCLE
RX, TX = 7, 8  # DS p. 56
PE, ORE, FRE, FULL, EMPTY = 0x80, 0x40, 0x20, 0x10, 0x08
MSB, RIE, TIE = 4, 2, 1
CRE, RXE, TXE = 4, 2, 1
REST, UPCL, SOE = 8, 4, 1


def set_reload(bench, value):
    """HM p. 257, DS p. 28. The high byte has the lower address."""
    if value > 0xFF:
        bench.write("BGR1", value >> 8)
    bench.write("BGR0", value & 0xFF)


def count(bench, rmw=False):
    high = bench.read("BGR1", rmw=rmw)
    low = bench.read("BGR0", rmw=rmw)
    return high * 256 + low


def configure(fmt=0x10, order=0, enable=RXE, reload=RELOAD, output=False):
    """HM p. 84, 205, 222, 258-259. Set format with both directions off."""
    bench = Bench()
    bench.pin("P04").drive(1)
    bench.write("DDR0", 0)
    bench.write("AIDRL", 0x18)
    bench.write("SCR", fmt)
    bench.write("SSR", order)
    bench.write("SMR", SOE if output else 0)
    set_reload(bench, reload)
    bench.write("SMR", bench.read("SMR") | UPCL)
    bench.write("SCR", fmt | enable)
    bench.idle(1)
    return bench


def change_bit(bench, register, mask, on):
    value = bench.read(register, rmw=True)
    bench.write(register, value | mask if on else value & ~mask)


def drive_frame(bench, start, levels, bit=BIT):
    """Schedule SIN from a high idle line. Return the end of the frame."""
    sin = bench.pin("P04")
    for index, level in enumerate(levels):
        sin.drive(level, at=start + index * bit)
    sin.drive(1, at=start + len(levels) * bit)
    return start + len(levels) * bit


def formats():
    """HM p. 223-226, 244-245, 249-250. D7 is outside a seven-bit word."""
    for width, parity, stops, order in product((7, 8), (None, 0, 1), (1, 2), (0, MSB)):
        fmt = (width - 7) * 0x10 + (stops - 1) * 0x20
        if parity is not None:
            fmt |= 0x80 | (parity << 6)
        yield width, parity, stops, order, fmt


def frame(value, width, parity, stops, order):
    """HM p. 223-224. Length = 1 + d + p + s."""
    data = [(value >> i) & 1 for i in range(width)]
    if order == MSB:
        data.reverse()
    check = [] if parity is None else [(sum(data) + parity) % 2]
    return [0] + data + check + [1] * stops


class LinUartTest(unittest.TestCase):
    def assert_status(self, bench, expected, *requests):
        self.assertEqual(bench.read("SSR"), expected)
        self.assertEqual(bench.read("SSR", rmw=True), expected)
        self.assertEqual(bench.requests, set(requests))

    def assert_edges(self, bench, first, levels, bit):
        expected = []
        previous = 1
        for index, level in enumerate(levels):
            if previous != level:
                expected.append((first + index * bit, "P03", level))
            previous = level
        actual = [(e.time_ps, e.pin, e.level) for e in bench.machine.log]
        self.assertEqual(actual, expected)

    def test_reset_registers(self):
        """DS p. 25, 28, HM p. 84-85, 244-257. Mask the two undefined idle flags."""
        bench = Bench()
        bench.pin("P04").drive(1)
        for rmw in (False, True):
            for name, expected in (("SCR", 0), ("SMR", 0), ("SSR", EMPTY),
                                   ("BGR1", 0), ("BGR0", 0)):
                with self.subTest(register=name, rmw=rmw):
                    self.assertEqual(bench.read(name, rmw=rmw), expected)
            self.assertEqual(bench.read("ECCR", rmw=rmw) & 0xFC, 0)
            # LBD reads as one on bit instructions. SIOP reads the latch then.
            self.assertEqual(bench.read("ESCR", rmw=rmw), 0x44 if rmw else 0)
        self.assertEqual(bench.read("RDR"), 0)
        self.assertEqual(bench.requests, set())
        self.assertEqual(bench.machine.notes, {})

    def test_escr_latch_and_break_flag_reads(self):
        """HM p. 234, 252-253, DS p. 10. SOPE off, SIOP retains a write."""
        bench = configure(enable=0)
        bench.write("ESCR", 0x30)
        self.assertEqual(bench.read("ESCR"), 0x34)
        self.assertEqual(bench.read("ESCR", rmw=True), 0x70)
        change_bit(bench, "ESCR", 0x80, True)
        self.assertEqual(bench.read("ESCR"), 0xB4)
        self.assertEqual(bench.read("ESCR", rmw=True), 0xF0)
        self.assertEqual(bench.requests, set())
        self.assertIsNone(bench.pin("P03").output)

    def test_sot_overrides_and_returns_to_port(self):
        """HM p. 84, 205, 247, DS p. 10, 28. SOE overrides even an output."""
        bench = Bench()
        sot = bench.pin("P03")
        bench.write("AIDRL", 8)
        bench.write("PDR0", 0)
        bench.write("DDR0", 8)
        self.assertEqual(sot.output, 0)
        bench.write("SMR", SOE)
        self.assertEqual(sot.output, 1)
        self.assertEqual(bench.read("PDR0"), 8)
        self.assertEqual(bench.read("PDR0", rmw=True), 0)
        bench.write("DDR0", 0)
        self.assertEqual(sot.output, 1)
        bench.write("SMR", 0)
        self.assertIsNone(sot.output)
        bench.write("DDR0", 8)
        self.assertEqual(sot.output, 0)

    def test_sin_input_gate_and_port_readback(self):
        """HM p. 84-85, 205, DS p. 10, 28. P04 needs AIDRL bit 4."""
        bench = Bench()
        sin = bench.pin("P04")
        sin.drive(1)
        self.assertEqual(bench.read("PDR0"), 0)
        bench.write("AIDRL", 0x10)
        bench.write("SCR", RXE)
        self.assertIsNone(sin.output)
        self.assertEqual(bench.read("PDR0"), 0x10)
        self.assertEqual(bench.read("PDR0", rmw=True), 0)
        bench.write("SCR", 0)
        sin.drive(0)
        self.assertEqual(bench.read("PDR0"), 0)
        bench.write("PDR0", 0x10)
        sin.release()
        bench.write("DDR0", 0x10)
        self.assertEqual(sin.output, 1)

    def test_initial_setting_sequence(self):
        """HM p. 73-74, 84, 205, 222, 225, 257, DS p. 10, 26, 28, 56."""
        bench = Bench()
        bench.pin("P04").drive(1)
        bench.write("DDR0", 0)
        bench.write("AIDRL", 0x10)
        bench.write("ILR1", 0x3F)  # L07 = 0
        bench.write("ILR2", 0xFD)  # L08 = 1
        bench.write("SCR", 0x10 | RXE | TXE)
        bench.write("SMR", SOE)
        bench.write("BGR1", 1)
        bench.write("BGR0", 0x20)
        bit = (0x120 + 1) * CYCLE
        bench.write("SSR", RIE)
        start = bench.time_ps + bit
        end = drive_frame(bench, start, frame(0x2C, 8, None, 1, 0), bit)
        bench.run_to(end + bit)
        self.assert_status(bench, EMPTY | FULL | RIE, RX)
        self.assertEqual(bench.read("RDR"), 0x2C)
        bench.write("TDR", 0x52)
        bench.write("SSR", RIE | TIE)
        bench.run_to(bench.time_ps + 2 * bit)
        self.assert_status(bench, EMPTY | RIE | TIE, TX)
        bench.run_to(bench.time_ps + (1 + 8 + 0 + 1) * bit)
        bench.write("SCR", 0x10)
        self.assertEqual(bench.read("SCR"), 0x10)

    def test_disabled_receiver_ignores_frame(self):
        """HM p. 222, 225, 245, 249. RXE gates reception independently of RIE."""
        bench = configure(enable=0)
        bench.write("SSR", RIE)
        end = drive_frame(bench, bench.time_ps + BIT, frame(0x63, 8, None, 1, 0))
        bench.run_to(end + BIT)
        self.assert_status(bench, EMPTY | RIE)
        self.assertEqual(bench.read("RDR"), 0)

    def test_analog_gate_blocks_sin_until_enabled(self):
        """HM p. 84-85, 205, 222, 225, DS p. 10, 28. P04 starts with input blocked."""
        bench = Bench()
        bench.pin("P04").drive(1)
        bench.write("SCR", 0x10)
        bench.write("BGR0", RELOAD)
        bench.write("SMR", UPCL)
        bench.write("SCR", 0x10 | RXE)
        levels = frame(0x4B, 8, None, 1, 0)
        end = drive_frame(bench, bench.time_ps + BIT, levels)
        bench.run_to(end + BIT)
        self.assert_status(bench, EMPTY)
        bench.write("SCR", 0x10)
        bench.write("AIDRL", 0x10)
        bench.write("SCR", 0x10 | RXE)
        end = drive_frame(bench, bench.time_ps + BIT, levels)
        bench.run_to(end + BIT)
        self.assert_status(bench, EMPTY | FULL)
        self.assertEqual(bench.read("RDR"), 0x4B)

    def test_empty_interrupt_and_queued_data_with_txe_off(self):
        """HM p. 207, 212, 225, 248-250, 258, DS p. 56. TIE gates TDRE."""
        bench = configure(enable=0, output=True)
        change_bit(bench, "SSR", TIE, True)
        self.assert_status(bench, EMPTY | TIE, TX)
        change_bit(bench, "SSR", RIE, True)
        self.assert_status(bench, EMPTY | RIE | TIE, TX)
        bench.write("TDR", 0xA6)
        self.assert_status(bench, RIE | TIE)
        bench.write("SSR", EMPTY | TIE)
        bench.idle(2 * (RELOAD + 1))
        self.assert_status(bench, TIE)
        self.assertEqual(bench.pin("P03").output, 1)
        bench.write("SCR", 0x10 | TXE)
        bench.idle(2 * (RELOAD + 1))
        self.assert_status(bench, EMPTY | TIE, TX)
        change_bit(bench, "SSR", TIE, False)
        self.assert_status(bench, EMPTY)

    def test_rest_simple_timer(self):
        """HM p. 219-220, 246, 257. Figure 14.5-3, cyc = v - c + 1."""
        bench = Bench()
        set_reload(bench, 100)
        bench.write("SMR", REST)
        bench.idle(1)
        self.assertEqual(count(bench), 100)
        bench.idle(65)
        self.assertEqual(count(bench), 35)
        start = bench.time_ps
        bench.write("SMR", REST)
        self.assertEqual(bench.read("SMR"), 0)
        self.assertEqual(bench.read("SMR", rmw=True), 0)
        self.assertEqual(count(bench), 35)
        bench.run_to(start + CYCLE)
        self.assertEqual(count(bench), 100)
        target = start + (100 - 90 + 1) * CYCLE
        bench.run_to(target - CYCLE)
        self.assertEqual(count(bench), 91)
        bench.run_to(target)
        self.assertEqual(count(bench), 90)
        self.assertEqual(count(bench, rmw=True), 90)

    def test_counter_width_and_borrow(self):
        """HM p. 219-220, 257, DS p. 28. BGR1 bit 7 is ignored."""
        bench = Bench()
        set_reload(bench, 0xFFFF)
        bench.write("SMR", REST)
        start = bench.time_ps
        bench.run_to(start + CYCLE)
        self.assertEqual(count(bench), 0x7FFF)
        self.assertEqual(count(bench, rmw=True), 0x7FFF)
        bench.run_to(start + (0x7FFF - 0x100 + 1) * CYCLE)
        self.assertEqual(count(bench), 0x100)
        bench.idle(1)
        self.assertEqual(count(bench), 0xFF)
        bench.reset("pin")
        bench.idle(3)
        self.assertEqual(count(bench), 0)

    def test_counter_832_at_half_period(self):
        """HM p. 215, 218-220. Figure 14.5-2 counts down through 417, 416, 415."""
        bench = Bench()
        set_reload(bench, 832)
        bench.write("SMR", REST)
        start = bench.time_ps
        target = start + (832 - 416 + 1) * CYCLE
        bench.run_to(target - CYCLE)
        self.assertEqual(count(bench), 417)
        bench.run_to(target)
        self.assertEqual(count(bench), 416)
        bench.idle(1)
        self.assertEqual(count(bench), 415)

    def test_bgr_write_starts_counting(self):
        """HM p. 219, 257. A low-byte write starts the timer without REST."""
        bench = Bench()
        bench.write("BGR0", 100)
        bench.idle(3)
        before = count(bench)
        bench.idle(1)
        self.assertEqual(count(bench), before - 1)
        self.assertGreater(before, 1)

    def test_software_reset_keeps_settings_and_restarts(self):
        """HM p. 207, 219-220, 246, 258-259, DS p. 56. UPCL with IRQs off."""
        bench = configure(0xF0, MSB, RXE, output=True)
        end = drive_frame(bench, bench.time_ps + BIT, frame(0xD3, 8, 1, 2, MSB))
        bench.run_to(end + BIT)
        self.assert_status(bench, FULL | EMPTY | MSB)
        bench.write("SCR", 0xF0)
        bench.write("TDR", 0x34)
        self.assert_status(bench, FULL | MSB)
        bench.write("SMR", SOE | UPCL)
        self.assertEqual(bench.read("SMR"), SOE)
        self.assertEqual(bench.read("SMR", rmw=True), SOE)
        self.assertEqual(bench.read("SCR"), 0xF0)
        self.assert_status(bench, EMPTY | MSB)
        self.assertEqual(bench.read("RDR"), 0)
        bench.idle(1)
        self.assertEqual(count(bench), RELOAD)
        bench.write("SSR", MSB | TIE)
        self.assert_status(bench, EMPTY | MSB | TIE, TX)

    def test_all_transmit_formats(self):
        """HM p. 28, 215, 223-226, 244-245, 249-250, DS p. 10. NRZ on SOT."""
        for width, parity, stops, order, fmt in formats():
            with self.subTest(width=width, parity=parity, stops=stops, order=order):
                bench = configure(fmt, order, TXE, output=True)
                bench.machine.record_pins("P03")
                bench.machine.log.clear()
                # 0x8D sends 1,0,1,1,0,0,0,1 LSB first. D7 must drop out at 7 bits.
                levels = frame(0x8D, width, parity, stops, order)
                length = 1 + width + int(parity is not None) + stops
                self.assertEqual(len(levels), length)
                bench.write("TDR", 0x8D)
                bench.run_to(bench.time_ps + 2 * BIT)
                first = bench.machine.log[0].time_ps
                self.assertEqual(bench.read("ECCR") & 1, 0)
                # Queue a second frame so that even the last high bit has an end edge.
                bench.write("TDR", 0x36)
                second = first + length * BIT
                bench.run_to(second - CYCLE)
                self.assert_edges(bench, first, levels, BIT)
                self.assertEqual(bench.pin("P03").output, 1)
                bench.run_to(second)
                self.assert_edges(bench, first, levels + [0], BIT)
                self.assertEqual(bench.pin("P03").output, 0)
                bench.run_to(second + (length + 1) * BIT)
                self.assert_edges(bench, first, levels + frame(0x36, width, parity, stops, order), BIT)
                self.assertEqual(bench.read("ECCR") & 1, 1)
                self.assert_status(bench, order | EMPTY)

    def test_baud_period_at_limits_and_across_bytes(self):
        """HM p. 28, 215, 218, 223-225, 257. Bit time = (v + 1) * MCLK period."""
        for value in (4, 5, 0xFF, 0x100, 520, 832, 0x7FFF):
            with self.subTest(reload=value):
                bench = configure(enable=TXE, reload=value, output=True)
                bit = (value + 1) * CYCLE
                bench.machine.record_pins("P03")
                bench.machine.log.clear()
                bench.write("TDR", 0x55)
                bench.run_to(bench.time_ps + bit)
                first = bench.machine.log[0].time_ps
                # Every boundary changes level, including the first stop bit.
                levels = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1]
                for index in range(1, 1 + 8 + 0 + 1):
                    at = first + index * bit
                    if at - CYCLE < bench.time_ps:
                        continue
                    bench.run_to(at - CYCLE)
                    self.assertEqual(bench.pin("P03").output, levels[index - 1])
                    bench.run_to(at)
                    self.assertEqual(bench.pin("P03").output, levels[index])
                self.assert_edges(bench, first, levels, bit)

    def test_machine_clock_dividers(self):
        """HM p. 28, 215, 219-220, DS p. 24. SYCC keeps main CR as source."""
        for select, divisor in enumerate((1, 4, 8, 16)):
            with self.subTest(divisor=divisor):
                bench = Bench()
                bench.write("SYCC", 0x18 | select)
                bench.idle(1)
                cycle = divisor * 10**12 // 4_000_000
                bench.write("BGR0", 100)
                bench.write("SMR", REST)
                target = bench.time_ps + (100 - 90 + 1) * cycle
                bench.run_to(target - cycle)
                self.assertEqual(count(bench), 91)
                bench.run_to(target)
                self.assertEqual(count(bench), 90)

    def test_transmit_interrupt_for_each_buffer_transfer(self):
        """HM p. 211-212, 225, 249-250, DS p. 56. Figure 14.4-4, two writes."""
        bench = configure(0x90, enable=TXE, output=True)
        bench.machine.record_pins("P03")
        bench.machine.log.clear()
        bench.write("TDR", 0x0D)
        bench.write("SSR", TIE)
        bench.run_to(bench.time_ps + 3 * BIT)
        first = bench.machine.log[0].time_ps
        self.assert_status(bench, EMPTY | TIE, TX)
        bench.write("TDR", 0x0D)
        self.assert_status(bench, TIE)
        second = first + (1 + 8 + 1 + 1) * BIT
        bench.run_to(second - CYCLE)
        self.assert_status(bench, TIE)
        bench.run_to(second)
        self.assertEqual(bench.pin("P03").output, 0)
        bench.run_to(second + BIT)
        self.assert_status(bench, EMPTY | TIE, TX)
        bench.run_to(second + (1 + 8 + 1 + 1) * BIT)
        self.assert_edges(bench, first, frame(0x0D, 8, 0, 1, 0) * 2, BIT)

    def test_serial_data_with_sot_released(self):
        """HM p. 205, 225, 247, 249, DS p. 10, 56. SOE controls the pin."""
        bench = configure(enable=TXE)
        sot = bench.pin("P03")
        bench.machine.record_pins("P03")
        bench.machine.log.clear()
        bench.write("TDR", 0x55)
        bench.write("SSR", TIE)
        bench.run_to(bench.time_ps + 2 * BIT)
        self.assert_status(bench, EMPTY | TIE, TX)
        self.assertIsNone(sot.output)
        bench.run_to(bench.time_ps + (1 + 8 + 0 + 1) * BIT)
        self.assertEqual(bench.machine.log, [])
        self.assertIsNone(sot.output)

    def test_parity_example_on_both_pins(self):
        """HM p. 226, 244, 248, DS p. 56. Figure 14.6-2 sends 0x0D."""
        for odd in (0, 1):
            with self.subTest(odd=odd):
                bench = configure(0x90 | (odd << 6), enable=TXE | RXE, output=True)
                bench.write("SSR", RIE)
                bench.machine.record_pins("P03")
                bench.machine.log.clear()
                bench.write("TDR", 0x0D)
                start = bench.time_ps + BIT
                data = [0, 1, 0, 1, 1, 0, 0, 0, 0]
                end = drive_frame(bench, start, data + [0, 1])
                bench.run_to(end + BIT)
                first = bench.machine.log[0].time_ps
                self.assert_edges(bench, first, data + [1 - odd, 1], BIT)
                self.assertIn(RX, bench.requests)
                self.assertEqual(bench.read("SSR") & (PE | FRE | ORE), 0 if odd else PE)
                if odd:
                    self.assertEqual(bench.read("RDR"), 0x0D)

    def test_all_receive_formats_at_first_stop(self):
        """HM p. 209, 215, 223-226, 244-245, 249-250, DS p. 56. First stop fills RDR."""
        for width, parity, stops, order, fmt in formats():
            with self.subTest(width=width, parity=parity, stops=stops, order=order):
                bench = configure(fmt, order)
                bench.write("SSR", order | RIE)
                start = bench.time_ps + BIT + 3 * CYCLE
                levels = frame(0xD3, width, parity, stops, order)
                end = drive_frame(bench, start, levels)
                stop = start + (1 + width + int(parity is not None)) * BIT
                bench.run_to(stop - CYCLE)
                self.assert_status(bench, order | RIE | EMPTY)
                self.assertEqual(bench.read("ECCR") & 2, 0)
                bench.run_to(stop + BIT)
                self.assert_status(bench, order | RIE | EMPTY | FULL, RX)
                change_bit(bench, "SSR", TIE, True)
                self.assert_status(bench, order | RIE | TIE | EMPTY | FULL, RX, TX)
                self.assertEqual(bench.read("RDR"), 0xD3 & ((1 << width) - 1))
                self.assert_status(bench, order | RIE | TIE | EMPTY, TX)
                bench.run_to(end + BIT)
                self.assertEqual(bench.read("ECCR") & 3, 3)
                self.assert_status(bench, order | RIE | TIE | EMPTY, TX)

    def test_receive_clock_restarts_independently(self):
        """HM p. 214, 219-220, 222, 257. Only the receive counter follows SIN."""
        for phase in (1, 15, 29):
            with self.subTest(phase=phase):
                bench = configure(enable=RXE)
                bench.write("SMR", REST)
                origin = bench.time_ps
                start = origin + (1 + phase) * CYCLE
                end = drive_frame(bench, start, frame(0x59, 8, None, 1, 0))
                bench.run_to(start - CYCLE)
                self.assertEqual(count(bench), RELOAD - phase + 1)
                bench.run_to(start + CYCLE)
                self.assertEqual(count(bench), RELOAD - phase - 1)
                bench.run_to(end + BIT)
                self.assert_status(bench, EMPTY | FULL)
                self.assertEqual(bench.read("RDR"), 0x59)

    def test_minimum_reload_receives_both_orders(self):
        """HM p. 198, 215, 224, 249-250. Five samples fit at v = 4."""
        for order in (0, MSB):
            with self.subTest(order=order):
                bench = configure(0x90, order, reload=4)
                bit = (4 + 1) * CYCLE
                end = drive_frame(bench, bench.time_ps + bit, frame(0x92, 8, 0, 1, order), bit)
                bench.run_to(end + bit)
                self.assert_status(bench, order | EMPTY | FULL)
                self.assertEqual(bench.read("RDR"), 0x92)

    def test_back_to_back_read_before_second_stop(self):
        """HM p. 206-207, 209-210, 249-250, DS p. 56. Reading in time prevents ORE."""
        bench = configure()
        bench.write("SSR", RIE)
        start = bench.time_ps + BIT
        first = frame(0xA6, 8, None, 1, 0)
        second = frame(0x31, 8, None, 1, 0)
        end = drive_frame(bench, start, first + second)
        next_stop = start + ((1 + 8 + 0 + 1) + (1 + 8 + 0)) * BIT
        bench.run_to(next_stop - CYCLE)
        self.assert_status(bench, EMPTY | FULL | RIE, RX)
        self.assertEqual(bench.read("RDR", cycles=3), 0xA6)
        bench.run_to(end)
        self.assert_status(bench, EMPTY | FULL | RIE, RX)
        self.assertEqual(bench.read("RDR"), 0x31)
        self.assert_status(bench, EMPTY | RIE)

    def test_overrun_and_independent_clears(self):
        """HM p. 206-207, 209-210, 245, 248-250, DS p. 56. Figure 14.4-3."""
        for read_first in (True, False):
            with self.subTest(read_first=read_first):
                bench = configure()
                bench.write("SSR", RIE)
                start = bench.time_ps + BIT
                end = drive_frame(bench, start, frame(0xA6, 8, None, 1, 0)
                                  + frame(0x31, 8, None, 1, 0))
                bench.run_to(start + (1 + 8 + 0 + 1) * BIT)
                self.assert_status(bench, EMPTY | FULL | RIE, RX)
                bench.run_to(end - BIT - CYCLE)
                self.assert_status(bench, EMPTY | FULL | RIE, RX)
                bench.run_to(end)
                self.assert_status(bench, EMPTY | FULL | ORE | RIE, RX)
                change_bit(bench, "SSR", TIE, True)
                self.assert_status(bench, EMPTY | FULL | ORE | RIE | TIE, RX, TX)
                if read_first:
                    bench.read("RDR")  # The data are invalid, only the side effect matters.
                    self.assert_status(bench, EMPTY | ORE | RIE | TIE, RX, TX)
                    change_bit(bench, "SCR", CRE, True)
                else:
                    change_bit(bench, "SCR", CRE, True)
                    self.assert_status(bench, EMPTY | FULL | RIE | TIE, RX, TX)
                    bench.read("RDR")
                self.assert_status(bench, EMPTY | RIE | TIE, TX)
                self.assertEqual(bench.read("SCR"), 0x10 | RXE)

    def test_errors_and_receive_irq_gating(self):
        """HM p. 206-207, 209, 226, 245, 248-249, DS p. 56. CRE clears all errors."""
        for error in (PE, FRE, PE | FRE):
            with self.subTest(error=error):
                bench = configure(0x90)
                levels = frame(0x0D, 8, 0, 1, 0)
                if error & PE:
                    levels[-2] ^= 1
                if error & FRE:
                    levels[-1] = 0
                start = bench.time_ps + BIT
                end = drive_frame(bench, start, levels)
                bench.run_to(end - BIT - CYCLE)
                self.assertEqual(bench.read("SSR") & 0xE0, 0)
                bench.run_to(end)
                self.assertEqual(bench.read("SSR") & 0xE0, error)
                self.assertEqual(bench.requests, set())
                change_bit(bench, "SSR", RIE, True)
                self.assertEqual(bench.requests, {RX})
                change_bit(bench, "SSR", TIE, True)
                self.assertEqual(bench.read("SSR", rmw=True) & 0xE0, error)
                self.assertEqual(bench.requests, {RX, TX})
                bench.write("SCR", 0x90 | RXE)
                self.assertEqual(bench.read("SSR") & 0xE0, error)
                bench.read("RDR")
                self.assertEqual(bench.requests, {RX, TX})
                change_bit(bench, "SCR", CRE, True)
                self.assertEqual(bench.read("SCR", rmw=True), 0x90 | RXE)
                self.assert_status(bench, EMPTY | RIE | TIE, TX)

    def test_clear_parity_error_before_next_stop(self):
        """HM p. 209, 225-226, 245, 248-250, DS p. 56. Consecutive bad parity."""
        bench = configure(0x90)
        bench.write("SSR", RIE)
        bad = frame(0x0D, 8, 1, 1, 0)
        start = bench.time_ps + BIT
        end = drive_frame(bench, start, bad + bad)
        bench.run_to(start + (1 + 8 + 1 + 1) * BIT)
        self.assertEqual(bench.read("SSR") & PE, PE)
        bench.read("RDR")
        bench.run_to(end - BIT - CYCLE)
        change_bit(bench, "SCR", CRE, True)
        self.assert_status(bench, EMPTY | RIE)
        bench.run_to(end)
        self.assertEqual(bench.read("SSR") & 0xE0, PE)
        self.assertEqual(bench.requests, {RX})

    def test_dominant_bus_and_receiver_restart(self):
        """HM p. 245, 248, 260-261, DS p. 56. Figure 14.8-1, both RXE sequences."""
        for disable in (False, True):
            with self.subTest(disable=disable):
                bench = configure()
                bench.write("SSR", RIE)
                sin = bench.pin("P04")
                start = bench.time_ps + BIT
                sin.drive(0, at=start)
                duration = (1 + 8 + 0 + 1) * BIT
                bench.run_to(start + duration)
                self.assertEqual(bench.read("SSR") & FRE, FRE)
                self.assertEqual(bench.requests, {RX})
                bench.read("RDR")
                change_bit(bench, "SCR", CRE, True)
                self.assert_status(bench, EMPTY | RIE)
                if disable:
                    change_bit(bench, "SCR", RXE, False)
                    bench.idle(1)
                    change_bit(bench, "SCR", RXE, True)
                bench.run_to(start + 2 * duration)
                self.assertEqual(bench.read("SSR") & FRE, 0 if disable else FRE)
                self.assertEqual(bench.requests, set() if disable else {RX})
                if not disable:
                    bench.read("RDR")
                change_bit(bench, "SCR", CRE, True)
                sin.drive(1)
                bench.idle(2 * (RELOAD + 1))
                end = drive_frame(bench, bench.time_ps + BIT, frame(0x53, 8, None, 1, 0))
                bench.run_to(end + BIT)
                self.assert_status(bench, EMPTY | FULL | RIE, RX)
                self.assertEqual(bench.read("RDR"), 0x53)

    def test_idle_flags_for_simultaneous_traffic(self):
        """HM p. 203, 222, 225-226, 247, 256, DS p. 10, 56. Independent idle bits."""
        bench = configure(enable=RXE | TXE, output=True)
        bench.write("SSR", RIE | TIE)
        bench.idle(RELOAD + 1)
        self.assertEqual(bench.read("ECCR") & 3, 3)
        start = bench.time_ps + BIT
        end = drive_frame(bench, start, frame(0x39, 8, None, 1, 0))
        bench.run_to(start + 2 * BIT)
        self.assertEqual(bench.read("ECCR") & 3, 1)
        bench.write("TDR", 0x5A)
        bench.run_to(start + 5 * BIT)
        self.assertEqual(bench.read("ECCR") & 3, 0)
        self.assertEqual(bench.read("ECCR", rmw=True) & 3, 0)
        bench.run_to(end + BIT)
        self.assertEqual(bench.read("ECCR") & 3, 2)
        self.assert_status(bench, EMPTY | FULL | RIE | TIE, RX, TX)
        self.assertEqual(bench.read("RDR"), 0x39)
        self.assert_status(bench, EMPTY | RIE | TIE, TX)
        bench.run_to(end + 5 * BIT)
        self.assertEqual(bench.read("ECCR") & 3, 3)
        bench.write("SCR", 0x10)
        bench.write("SMR", 0)
        self.assertIsNone(bench.pin("P03").output)

    def test_software_reset_clears_errors(self):
        """HM p. 207, 245, 247, 258-259. Disable both directions before UPCL."""
        bench = configure(0x90)
        levels = frame(0x0D, 8, 1, 1, 0)
        levels[-1] = 0
        end = drive_frame(bench, bench.time_ps + BIT, levels)
        bench.run_to(end + BIT)
        self.assertEqual(bench.read("SSR") & (PE | FRE), PE | FRE)
        bench.write("SCR", 0x90)
        bench.write("SMR", UPCL)
        self.assert_status(bench, EMPTY)
        self.assertEqual(bench.read("SCR"), 0x90)
        self.assertEqual(bench.read("RDR"), 0)

    def test_mode_zero_has_no_lin_break_interrupt(self):
        """HM p. 206-207, 232-233, 252, 260. LBD belongs to mode 3."""
        bench = configure(enable=0)
        bench.write("ESCR", 0x84)
        start = bench.time_ps + BIT
        sin = bench.pin("P04")
        sin.drive(0, at=start)
        sin.drive(1, at=start + 16 * BIT)
        for length in (10, 11, 12, 13, 16, 17):
            bench.run_to(start + length * BIT)
            self.assertEqual(bench.read("ESCR") & 0x40, 0)
            self.assertEqual(bench.requests, set())
        self.assert_status(bench, EMPTY)

    def test_receive_irq_can_be_enabled_after_arrival(self):
        """HM p. 207, 248-250, DS p. 56. A full register requests while RIE is set."""
        bench = configure()
        end = drive_frame(bench, bench.time_ps + BIT, frame(0x23, 8, None, 1, 0))
        bench.run_to(end + BIT)
        self.assert_status(bench, FULL | EMPTY)
        change_bit(bench, "SSR", RIE, True)
        self.assert_status(bench, FULL | EMPTY | RIE, RX)
        change_bit(bench, "SSR", RIE, False)
        self.assert_status(bench, FULL | EMPTY)
        bench.write("SSR", RIE | TIE)
        self.assert_status(bench, FULL | EMPTY | RIE | TIE, RX, TX)
        self.assertEqual(bench.read("RDR"), 0x23)
        self.assert_status(bench, EMPTY | RIE | TIE, TX)

    def assert_refused(self, bench, register, value, reason):
        before = bench.read(register)
        start = bench.time_ps
        with self.assertRaises(StopError) as caught:
            bench.write(register, value, cycles=4)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.access), (reason, "write"))
        self.assertEqual(bench.time_ps, start)
        self.assertEqual(bench.read(register), before)

    def test_unsupported_modes(self):
        """HM p. 221, 246. MD selects modes 1, 2 and 3."""
        for mode in (1, 2, 3):
            with self.subTest(mode=mode):
                bench = configure(enable=0, output=True)
                self.assert_refused(bench, "SMR", (mode << 6) | SOE, "unbuilt-mode")

    def test_external_clock_and_clock_output(self):
        """HM p. 205, 213, 246-247, DS p. 10. EXT, direct SCK and SCKE."""
        for setting in (0x10, 0x30, 0x02):
            with self.subTest(setting=setting):
                bench = configure(enable=0, output=True)
                self.assert_refused(bench, "SMR", setting | SOE, "unbuilt-mode")
                self.assertIsNone(bench.pin("P02").output)

    def test_direct_output_access(self):
        """HM p. 234, 253. SOPE enables direct access with either SIOP level."""
        for value in (0x08, 0x0C):
            with self.subTest(value=value):
                bench = configure(enable=0, output=True)
                self.assert_refused(bench, "ESCR", value, "unbuilt-mode")
                self.assertEqual(bench.pin("P03").output, 1)

    def test_fixed_and_reserved_bits(self):
        """HM p. 246, 254-256. OTO without EXT, SCES and fixed or reserved ECCR bits."""
        for register, mask in (("SMR", 0x20), ("ESCR", 1), ("ECCR", 0x80),
                               ("ECCR", 0x40), ("ECCR", 0x20), ("ECCR", 0x10),
                               ("ECCR", 0x08), ("ECCR", 0x04)):
            with self.subTest(register=register, mask=mask):
                bench = configure(enable=0)
                self.assert_refused(bench, register, mask, "reserved-setting")

    def test_reload_below_async_minimum(self):
        """HM p. 215, 257. Zero stops counting and mode 0 requires at least four."""
        for value in (0, 1, 2, 3):
            with self.subTest(value=value):
                bench = configure(enable=0)
                self.assert_refused(bench, "BGR0", value, "reserved-setting")
                bench.write("SMR", REST)
                bench.idle(1)
                self.assertEqual(count(bench), RELOAD)

    def test_data_register_forbids_bit_instruction(self):
        """HM p. 250-251. RMW cannot use the shared receive/transmit address."""
        bench = configure()
        end = drive_frame(bench, bench.time_ps + BIT, frame(0xA7, 8, None, 1, 0))
        bench.run_to(end + BIT)
        with self.assertRaises(StopError) as caught:
            bench.read("RDR", rmw=True)
        self.assertEqual(caught.exception.stop.reason, "reserved-setting")
        self.assert_status(bench, FULL | EMPTY)
        self.assertEqual(bench.read("RDR"), 0xA7)

    def test_reload_write_during_transfer(self):
        """HM p. 225, 257. Both BGR bytes require the UART to have stopped."""
        for direction in (RXE, TXE):
            with self.subTest(direction=direction):
                bench = configure(enable=direction, output=True)
                if direction == RXE:
                    drive_frame(bench, bench.time_ps + BIT, frame(0x69, 8, None, 1, 0))
                else:
                    bench.write("TDR", 0x69)
                bench.run_to(bench.time_ps + 3 * BIT)
                self.assert_refused(bench, "BGR1", 1, "reserved-setting")
                self.assert_refused(bench, "BGR0", 63, "reserved-setting")


if __name__ == "__main__":
    unittest.main()

