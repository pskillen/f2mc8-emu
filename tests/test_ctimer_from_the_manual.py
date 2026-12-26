"""The composite timers as interval timers, from the manuals alone.

These tests were written from the manuals alone, by a model of another maker than the emulator's,
without sight of the code, so a misreading is less likely to be in both. Pages are of
MN702-00009, unless 002-04627 or 002-07004 stands before them. All times are in picoseconds.
"""

import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench


# 002-04627 p. 9-10, 56. Timer name, request, port pin, port data bit.
TIMERS = (
    ("T00", 5, "P05", 0x20),
    ("T01", 6, "P06", 0x40),
    ("T10", 22, "P62", 0x04),
    ("T11", 14, "P63", 0x08),
)
PS_PER_SECOND = 10**12
# P. 28 and 002-04627 p. 70. Reset selects FCRH/16 with FCRH = 4 MHz.
MCLK = 16 * PS_PER_SECOND // 4_000_000
# Bench starts after both waits and seven machine cycles.
RESET = 320_000_000 + 256_000_000 + 7 * MCLK


def write_word(bench, channel, value):
    """P. 170, 172. The lower byte commits the buffered upper byte."""
    bench.write(f"T{channel}1DR", value >> 8)
    bench.write(f"T{channel}0DR", value & 0xFF)


def read_word(bench, channel):
    """P. 170, 172. The upper byte read saves the lower byte."""
    high = bench.read(f"T{channel}1DR")
    low = bench.read(f"T{channel}0DR")
    return (high << 8) | low


class CompositeTimerTest(unittest.TestCase):
    def at(self, bench, time_ps):
        bench.run_to(time_ps)
        self.assertEqual(bench.time_ps, time_ps)

    def match(self, bench, timer, irq, time_ps, cycle=MCLK):
        """Check a fresh IF and request on opposite sides of the match."""
        self.at(bench, time_ps - cycle)
        self.assertEqual(bench.read(timer + "CR1") & 4, 0)
        self.assertNotIn(irq, bench.requests)
        self.at(bench, time_ps)
        self.assertEqual(bench.read(timer + "CR1") & 4, 4)
        self.assertIn(irq, bench.requests)

    def refused(self, bench, register, value, reason):
        before = bench.read(register)
        with self.assertRaises(StopError) as caught:
            bench.write(register, value)
        self.assertEqual(caught.exception.stop.reason, reason)
        self.assertEqual(bench.read(register), before)

    def test_reset_and_register_addresses(self):
        """P. 24-25, 28, 64, 160, 163-167, 170 and 002-04627 p. 24-25, 27.

        RMW sets IF and IR on read.
        """
        bench = Bench()
        self.assertEqual(bench.time_ps, RESET)
        self.assertEqual(bench.requests, set())
        for channel in range(2):
            base = 0x0F92 + 5 * channel
            for half in range(2):
                timer = f"T{channel}{half}"
                for suffix, address, rmw in (
                    ("CR0", base + 1 - half, 0),
                    ("DR", base + 3 - half, 0),
                    ("CR1", 0x37 + 2 * channel - half, 0x14),
                ):
                    with self.subTest(timer=timer, register=suffix):
                        self.assertEqual(bench.read(timer + suffix), 0)
                        self.assertEqual(bench.read(address, rmw=True), rmw)
            self.assertEqual(bench.read(f"TMCR{channel}"), 0)
            self.assertEqual(bench.read(base + 4, rmw=True), 0)
        self.assertEqual(bench.machine.notes, {})

    def test_one_shot_restarts_and_deferred_write(self):
        """P. 142-145, 163, 165-167, 170 and 002-04627 p. 9-10, 56. Figure 11.6-2."""
        for timer, irq, pin, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                control = timer + "CR1"
                mode = "TMCR" + timer[1]
                output = 0x40 << int(timer[2])
                bench.write(timer + "CR0", 0x80)
                bench.write(timer + "DR", 0xFF)
                bench.write(control, 0x23)
                bench.write(control, 0xA3)
                self.assertEqual(bench.pin(pin).output, 1)
                self.assertEqual(bench.read(mode), output)
                first = RESET + 0xFF * MCLK
                self.at(bench, first - MCLK)
                self.assertEqual(bench.pin(pin).output, 1)
                self.assertEqual(bench.read(control), 0xA3)
                self.match(bench, timer, irq, first)
                self.assertEqual(bench.read(control), 0x27)
                self.assertEqual(bench.pin(pin).output, 0)
                self.at(bench, first + 2 * MCLK)
                self.assertEqual(bench.read(control), 0x27)
                self.assertEqual(bench.read(mode), 0)

                bench.write(control, 0x21)
                self.assertNotIn(irq, bench.requests)
                bench.write(control, 0xA1)
                self.assertEqual(bench.pin(pin).output, 0)
                self.at(bench, first + (2 + 0x40) * MCLK)
                bench.write(timer + "DR", 0x80)
                self.assertEqual(bench.read(timer + "DR"), 0x40)
                second = first + (2 + 0xFF) * MCLK
                self.match(bench, timer, irq, second)
                self.assertEqual(bench.read(control), 0x25)
                self.assertEqual(bench.pin(pin).output, 1)

                bench.write(control, 0x21)
                bench.write(control, 0xA1)
                self.assertEqual(bench.pin(pin).output, 0)
                self.match(bench, timer, irq, second + 0x80 * MCLK)
                self.assertEqual(bench.read(control), 0x25)
                self.assertEqual(bench.pin(pin).output, 1)

    def test_continuous_reload_and_output(self):
        """P. 143, 146-147, 165-167, 170 and 002-04627 p. 9-10, 56. Figure 11.7-2."""
        for timer, irq, pin, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                control = timer + "CR1"
                data = timer + "DR"
                bench.write(timer + "CR0", 0x81)
                bench.write(data, 0xE0)
                bench.write(control, 0xA1)
                start = RESET
                for index, count in enumerate((0xE0, 0xFF, 0x80, 0x80, 0x80, 0x80)):
                    with self.subTest(interval=index):
                        self.at(bench, start + 0x40 * MCLK)
                        if index < 2:
                            bench.write(data, (0xFF, 0x80)[index])
                        self.assertEqual(bench.read(data), 0x40)
                        end = start + count * MCLK
                        self.at(bench, end - MCLK)
                        self.assertEqual(bench.read(data), count - 1)
                        self.assertEqual(bench.pin(pin).output, index % 2)
                        self.match(bench, timer, irq, end)
                        self.assertEqual(bench.read(data), 0)
                        self.assertEqual(bench.read(control), 0xA5)
                        self.assertEqual(bench.pin(pin).output, (index + 1) % 2)
                        bench.write(control, 0xA1)
                        self.assertNotIn(irq, bench.requests)
                        start = end

    def test_free_run_first_match(self):
        """P. 136, 143, 148-149, 166-167, 170 and 002-04627 p. 9-10, 56. Figure 11.8-2."""
        for timer, irq, pin, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                bench.write(timer + "CR0", 0x82)
                bench.write(timer + "DR", 0xE0)
                bench.write(timer + "CR1", 0xA1)
                end = RESET + 0xE0 * MCLK
                self.at(bench, end - MCLK)
                self.assertEqual(bench.read(timer + "DR"), 0xDF)
                self.assertEqual(bench.pin(pin).output, 0)
                self.match(bench, timer, irq, end)
                self.assertEqual(bench.read(timer + "CR1"), 0xA5)
                self.assertEqual(bench.pin(pin).output, 1)
                bench.write(timer + "CR1", 0xA1)
                self.assertNotIn(irq, bench.requests)
                self.assertEqual(bench.pin(pin).output, 1)

    def test_free_run_match_at_top_of_byte(self):
        """P. 136, 143, 148-149, 170 and 002-04627 p. 56. The maximum compare value is usable."""
        for timer, irq, _, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                bench.write(timer + "CR0", 0x82)
                bench.write(timer + "DR", 0xFF)
                bench.write(timer + "CR1", 0xA0)
                self.at(bench, RESET + 0xFE * MCLK)
                self.assertEqual(bench.read(timer + "DR"), 0xFE)
                self.match(bench, timer, irq, RESET + 0xFF * MCLK)
                self.assertEqual(bench.read(timer + "CR1"), 0xA4)

    def test_four_independent_timers(self):
        """P. 136, 142-145, 163-168 and 002-04627 p. 9-10, 56. Each half has its own IRQ."""
        bench = Bench()
        for count, (timer, _, _, _) in enumerate(TIMERS, start=1):
            bench.write(timer + "CR0", 0x80)
            bench.write(timer + "DR", count)
            bench.write(timer + "CR1", 0xA1)
        pending = set()
        for count, (timer, irq, pin, _) in enumerate(TIMERS, start=1):
            self.assertEqual(bench.requests, pending)
            self.assertEqual(bench.pin(pin).output, 0)
            self.at(bench, RESET + count * MCLK)
            pending.add(irq)
            self.assertEqual(bench.requests, pending)
            self.assertEqual(bench.pin(pin).output, 1)
            self.assertEqual(bench.read(timer + "CR1"), 0x25)
        for channel in range(2):
            self.assertEqual(bench.read(f"TMCR{channel}"), 0xC0)
        for timer, irq, _, _ in TIMERS:
            bench.write(timer + "CR1", 1)
            pending.remove(irq)
            self.assertEqual(bench.requests, pending)

    def test_if_enable_gates_and_bit_instructions(self):
        """P. 143, 146, 160, 164-166, 002-04627 p. 56 and 002-07004 p. 85, 196.

        IE and IFE gate IF.
        """
        for timer, irq, _, _ in TIMERS:
            for ife in (0, 0x80):
                for ie in (0, 0x20):
                    with self.subTest(timer=timer, ife=ife, ie=ie):
                        bench = Bench()
                        control = timer + "CR1"
                        bench.write(timer + "CR0", ife | 1)
                        bench.write(timer + "DR", 9)
                        bench.write(control, 0x80 | ie)
                        self.at(bench, RESET + 8 * MCLK)
                        self.assertEqual(bench.read(control), 0x80 | ie)
                        self.assertEqual(bench.read(control, rmw=True), 0x94 | ie)
                        self.assertEqual(bench.requests, set())
                        self.at(bench, RESET + 9 * MCLK)
                        self.assertEqual(bench.read(control), 0x84 | ie)
                        self.assertEqual(bench.requests, {irq} if ie and ife else set())
                        # SETB OE preserves IF. IR and BF cannot be set here.
                        bench.write(control, bench.read(control, rmw=True) | 1, cycles=4)
                        self.assertEqual(bench.read(control), 0x85 | ie)
                        bench.write(control, bench.read(control, rmw=True) | 8)
                        self.assertEqual(bench.read(control), 0x85 | ie)
                        bench.write(control, bench.read(control, rmw=True) & ~0x20)
                        self.assertEqual(bench.requests, set())
                        self.assertEqual(bench.read(control), 0x85)
                        bench.write(control, bench.read(control, rmw=True) | 0x20)
                        self.assertEqual(bench.requests, {irq} if ife else set())
                        bench.write(control, bench.read(control, rmw=True) & ~4)
                        self.assertEqual(bench.read(control), 0xA1)
                        self.assertEqual(bench.requests, set())

    def test_clear_one_cycle_before_next_match(self):
        """P. 143, 146-147, 164-165, 002-04627 p. 56 and 002-07004 p. 85.

        CLRB before a second match.
        """
        for timer, irq, _, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                control = timer + "CR1"
                bench.write(timer + "CR0", 0x81)
                bench.write(timer + "DR", 5)
                bench.write(control, 0xA0)
                self.match(bench, timer, irq, RESET + 5 * MCLK)
                bench.write(control, bench.read(control, rmw=True) & ~4, cycles=4)
                self.assertEqual(bench.time_ps, RESET + 9 * MCLK)
                self.assertEqual(bench.read(control), 0xA0)
                self.assertEqual(bench.requests, set())
                self.match(bench, timer, irq, RESET + 10 * MCLK)
                bench.write(control, 0xA0)
                self.assertEqual(bench.requests, set())
                self.match(bench, timer, irq, RESET + 15 * MCLK)

    def test_pause_resume_and_manual_stop(self):
        """P. 146, 163-164, 167, 170, 174 and 002-04627 p. 56. Pause in Figure 11.15-1."""
        for timer, irq, _, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                control = timer + "CR1"
                data = timer + "DR"
                mode = "TMCR" + timer[1]
                output = 0x40 << int(timer[2])
                bench.write(timer + "CR0", 0x81)
                bench.write(data, 0xFF)
                bench.write(control, 0xA0)
                self.at(bench, RESET + 0x80 * MCLK)
                bench.write(control, 0xE0)
                self.assertEqual(bench.read(data), 0x80)
                self.at(bench, RESET + (0x80 + 0x100) * MCLK)
                self.assertEqual(bench.read(data), 0x80)
                self.assertEqual(bench.read(control), 0xE0)
                self.assertEqual(bench.read(mode), 0)
                self.assertEqual(bench.requests, set())
                bench.write(control, 0xA0)
                end = RESET + (0x80 + 0x100 + 0x7F) * MCLK
                self.match(bench, timer, irq, end)
                self.assertEqual(bench.read(mode), output)
                bench.write(control, 0xA0)
                self.at(bench, end + 0x80 * MCLK)
                bench.write(control, 0x20)
                self.assertEqual(bench.read(data), 0)
                self.at(bench, end + (0x80 + 0xFF) * MCLK)
                self.assertEqual(bench.read(mode), output)
                self.assertEqual(bench.requests, set())
                bench.write(control, 0xA0)
                self.assertEqual(bench.read(mode), 0)
                self.match(bench, timer, irq, end + (0x80 + 0xFF + 0xFF) * MCLK)

    def test_running_control_writes_and_mode_change(self):
        """P. 143, 146, 160-163, 166-169, 173 and 002-04627 p. 56. Protect settings during STA."""
        for timer, irq, _, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                mode = "TMCR" + timer[1]
                control = timer + "CR1"
                output = 0x40 << int(timer[2])
                bench.write(timer + "CR0", 0x81)
                bench.write(timer + "DR", 4)
                bench.write(control, 0xA0)
                self.at(bench, RESET + MCLK)
                bench.write(timer + "CR0", 0x52)
                bench.write(control, 0xA2)
                bench.write(mode, 0xD0)
                self.assertEqual(bench.read(timer + "CR0"), 0x81)
                self.assertEqual(bench.read(control), 0xA0)
                self.assertEqual(bench.read(mode), 0)
                self.match(bench, timer, irq, RESET + 4 * MCLK)
                bench.write(control, 0)
                bench.write(timer + "CR0", 1)
                self.assertEqual(bench.read(mode, rmw=True), output)
                bench.write(mode, 0)
                self.assertEqual(bench.read(mode), output)
                bench.write(timer + "CR0", 2)
                self.assertEqual(bench.read(mode), 0)
                self.assertEqual(bench.read(timer + "CR0", rmw=True), 2)

    def test_pin_override_and_return_to_port(self):
        """P. 142, 146, 166-167 and 002-04627 p. 9-10, 24, 33-37, 47-50. OE overrides DDR."""
        for timer, _, pin, bit in TIMERS:
            for direction in (0, bit):
                with self.subTest(timer=timer, direction=direction):
                    bench = Bench()
                    port = pin[1]
                    control = timer + "CR1"
                    pad = bench.pin(pin)
                    bench.write("PDR" + port, bit)
                    bench.write("DDR" + port, direction)
                    self.assertEqual(pad.output, 1 if direction else None)
                    bench.write(timer + "CR0", 1)
                    bench.write(timer + "DR", 2)
                    bench.write(control, 0x80)
                    self.assertEqual(pad.output, 1 if direction else None)
                    bench.write(control, 0x81)
                    self.assertEqual(pad.output, 0)
                    self.at(bench, RESET + 2 * MCLK)
                    self.assertEqual(pad.output, 1)
                    bench.write("PDR" + port, 0)
                    self.assertEqual(pad.output, 1)
                    bench.write(control, 0x80)
                    self.assertEqual(pad.output, 0 if direction else None)
                    self.at(bench, RESET + 4 * MCLK)
                    self.assertEqual(pad.output, 0 if direction else None)
                    bench.write(control, 0x81)
                    self.assertEqual(pad.output, 0)
                    bench.write(control, 0)
                    self.assertEqual(pad.output, 0 if direction else None)
                    bench.write("PDR" + port, bit)
                    self.assertEqual(pad.output, 1 if direction else None)

    def test_prescaler_phase_and_dividers(self):
        """P. 28, 56-59, 143-147, 161, 170 and 002-04627 p. 56. Figure 3.10-1."""
        for timer, irq, _, _ in TIMERS:
            for select in range(6):
                divider = 1 << select
                for elapsed in (0, 1, divider):
                    with self.subTest(timer=timer, divider=divider, elapsed=elapsed):
                        bench = Bench()
                        bench.write(timer + "CR0", 0x81 | (select << 4))
                        bench.write(timer + "DR", 3)
                        self.at(bench, RESET + elapsed * MCLK)
                        bench.write(timer + "CR1", 0xA0)
                        # Seven cycles at reset. Use the next strictly later edge.
                        wait = divider - (7 + elapsed) % divider
                        first = RESET + (elapsed + wait) * MCLK
                        self.at(bench, first - MCLK)
                        self.assertEqual(bench.read(timer + "DR"), 0)
                        self.at(bench, first)
                        self.assertEqual(bench.read(timer + "DR"), 1)
                        end = first + 2 * divider * MCLK
                        self.match(bench, timer, irq, end)
                        bench.write(timer + "CR1", 0xA0)
                        self.match(bench, timer, irq, end + 3 * divider * MCLK)

    def test_machine_clock_division(self):
        """P. 20, 28, 57-59, 143-145, 161 and 002-04627 p. 56. MCLK follows DIV."""
        for div, ratio in enumerate((1, 4, 8, 16)):
            with self.subTest(div=div):
                bench = Bench()
                bench.write("SYCC", 0x18 | div)
                cycle = ratio * PS_PER_SECOND // 4_000_000
                bench.write("T00CR0", 0x80)
                bench.write("T00DR", 3)
                bench.write("T00CR1", 0xA0)
                self.match(bench, "T00", 5, RESET + 3 * cycle, cycle)

    def test_sub_cr_machine_clock(self):
        """P. 16-17, 20, 28, 36-37, 39, 143-145, 161 and 002-04627 p. 56, 70."""
        bench = Bench()
        bench.write("SYCC", 0x10)
        self.assertEqual(bench.read("SYCC") >> 5, 4)
        cycle = 2 * PS_PER_SECOND // 100_000
        bench.write("T10CR0", 0x80)
        bench.write("T10DR", 3)
        bench.write("T10CR1", 0xA0)
        self.match(bench, "T10", 22, RESET + 3 * cycle, cycle)

    def test_time_base_phase_after_reset(self):
        """P. 57, 59, 88-93, 143-147, 161 and 002-04627 p. 56. FCRH/64 runs before STA."""
        for timer, irq, _, _ in TIMERS:
            with self.subTest(timer=timer):
                bench = Bench()
                bench.write(timer + "CR0", 0xE1)
                bench.write(timer + "DR", 3)
                bench.write(timer + "CR1", 0xA0)
                # Seven cycles have consumed 112 FCRH periods. The next
                # rising edge is at 128, then two more groups of 64.
                source = PS_PER_SECOND // 4_000_000
                first = RESET + (128 - 7 * 16) * source
                self.at(bench, first - MCLK)
                self.assertEqual(bench.read(timer + "DR"), 0)
                self.at(bench, first)
                self.assertEqual(bench.read(timer + "DR"), 1)
                end = first + 2 * 64 * source
                self.match(bench, timer, irq, end)
                bench.write(timer + "CR1", 0xA0)
                self.match(bench, timer, irq, end + 3 * 64 * source)

    def test_time_base_clear_shifts_next_edge(self):
        """P. 57, 88-92, 96-98, 143, 146, 161, 170 and 002-04627 p. 24, 56.

        TCLR resets the divider.
        """
        bench = Bench()
        bench.write("TBTC", 1)
        bench.write("T00CR0", 0xE1)
        bench.write("T00DR", 3)
        bench.write("T00CR1", 0xA0)
        period = 64 * PS_PER_SECOND // 4_000_000
        self.at(bench, RESET + period - MCLK)
        self.assertEqual(bench.read("T00DR"), 0)
        self.at(bench, RESET + period)
        self.assertEqual(bench.read("T00DR"), 1)
        # Clear while the selected downcounter bit is still high.
        clear = RESET + period + MCLK
        self.at(bench, clear)
        bench.write("TBTC", 1)
        self.assertEqual(bench.read("T00DR"), 1)
        self.at(bench, clear + period - MCLK)
        self.assertEqual(bench.read("T00DR"), 1)
        self.at(bench, clear + period)
        self.assertEqual(bench.read("T00DR"), 2)
        self.match(bench, "T00", 5, clear + 2 * period)

    def test_time_base_from_main_and_pll(self):
        """P. 16-17, 20, 25, 28-31, 34-39, 57-58, 88-90, 97, 143-145, 161
        and 002-04627 p. 24, 56, 70-71.
        """
        pll_frequencies = (8_000_000, 10_000_000, 12_000_000, 16_000_000)
        for frequency in (4_000_000, *pll_frequencies):
            with self.subTest(source_hz=frequency):
                if frequency == 4_000_000:
                    bench = Bench(crystal_hz=frequency)
                    # P. 606: the crystal's pins are port pins after a reset. Added later.
                    bench.write("SYSC", 0x83)
                    bench.write("SYCC2", 7)
                    # WATR reset allows up to (2**14 - 1) crystal periods.
                    wait = 2**14 * MCLK
                    self.at(bench, RESET + wait)
                    self.assertEqual(bench.read("SYCC2") & 0x40, 0x40)
                    select = 2
                    source_divider = 2
                else:
                    bench = Bench()
                    multiplier = pll_frequencies.index(frequency)
                    bench.write("PLLC", multiplier << 5)
                    bench.write("PLLC", 0x80 | (multiplier << 5))
                    # Allow both the CR and PLL stabilization intervals.
                    wait = (2**10 + 2**12) * MCLK
                    self.at(bench, RESET + wait)
                    self.assertEqual(bench.read("PLLC") & 0x10, 0x10)
                    select = 7
                    source_divider = 1
                bench.write("SYCC", (select << 2) | 1)
                self.assertEqual(bench.read("SYCC") >> 5, select)
                start = RESET + wait
                bench.write("TBTC", 1)
                bench.write("T11CR0", 0xE0)
                bench.write("T11DR", 3)
                bench.write("T11CR1", 0xA0)
                # Round the whole elapsed time once, including at 12 MHz.
                scale = source_divider * PS_PER_SECOND
                self.at(bench, start + (64 - 4) * scale // frequency)
                self.assertEqual(bench.read("T11DR"), 0)
                self.at(bench, start + 64 * scale // frequency)
                self.assertEqual(bench.read("T11DR"), 1)
                end = start + 3 * 64 * scale // frequency
                before = start + (3 * 64 - 4) * scale // frequency
                self.match(bench, "T11", 14, end, end - before)
                self.assertEqual(bench.read("T11CR1"), 0x24)

    def test_cascade_modes_and_limits(self):
        """P. 136, 139, 142-149, 161, 163-168, 170-172 and 002-04627 p. 9-10, 56."""
        for channel, irq, pin in ((0, 5, "P05"), (1, 22, "P62")):
            low = f"T{channel}0"
            high = f"T{channel}1"
            for mode in range(3):
                for count in (0x0101, 0xFFFF):
                    with self.subTest(channel=channel, mode=mode, count=count):
                        bench = Bench()
                        bench.write(f"TMCR{channel}", 0x10)
                        bench.write(high + "CR0", 0xD0 | mode)
                        bench.write(low + "CR0", 0x80 | mode)
                        write_word(bench, channel, count)
                        bench.write(high + "CR1", 0x20)
                        bench.write(low + "CR1", 0x23)
                        bench.write(low + "CR1", 0xA3)
                        self.assertEqual(bench.pin(pin).output, 1)
                        self.assertEqual(read_word(bench, channel), 0)
                        self.at(bench, RESET + 0xFF * MCLK)
                        self.assertEqual(read_word(bench, channel), 0xFF)
                        self.assertEqual(bench.requests, set())
                        self.at(bench, RESET + 0x100 * MCLK)
                        self.assertEqual(read_word(bench, channel), 0x100)
                        self.assertEqual(bench.read(high + "CR1") & 0x1C, 0)
                        self.assertEqual(bench.requests, set())
                        end = RESET + count * MCLK
                        self.at(bench, end - MCLK)
                        self.assertEqual(read_word(bench, channel), count - 1)
                        self.assertEqual(bench.pin(pin).output, 1)
                        self.match(bench, low, irq, end)
                        self.assertEqual(bench.requests, {irq})
                        self.assertEqual(bench.read(high + "CR1") & 0x1C, 0)
                        self.assertEqual(bench.read(high + "CR1", rmw=True) & 0x1C, 0x14)
                        self.assertEqual(bench.pin(pin).output, 0)
                        self.assertEqual(bench.read(f"TMCR{channel}") & 0x50, 0x10)
                        self.assertEqual(bench.read(low + "CR1"), 0x27 if mode == 0 else 0xA7)
                        if mode == 1:
                            self.assertEqual(read_word(bench, channel), 0)
                            bench.write(low + "CR1", 0xA3)
                            self.match(bench, low, irq, end + count * MCLK)
                            self.assertEqual(bench.pin(pin).output, 1)

    def test_cascade_uses_lower_clock_and_initial_output(self):
        """P. 57, 88-90, 97, 142-147, 161, 166, 168, 170-172 and 002-04627 p. 9-10, 56."""
        for channel, irq, pin in ((0, 5, "P05"), (1, 22, "P62")):
            with self.subTest(channel=channel):
                bench = Bench()
                low = f"T{channel}0"
                high = f"T{channel}1"
                bench.write(f"TMCR{channel}", 0x10)
                bench.write(high + "CR0", 1)
                bench.write(low + "CR0", 0xE1)
                bench.write(high + "CR1", 2)
                write_word(bench, channel, 0x0101)
                bench.write("TBTC", 1)
                bench.write(low + "CR1", 0xA1)
                self.assertEqual(bench.pin(pin).output, 0)
                tick = 64 * PS_PER_SECOND // 4_000_000
                self.at(bench, RESET + 0x100 * tick)
                self.assertEqual(read_word(bench, channel), 0x100)
                self.match(bench, low, irq, RESET + 0x0101 * tick)
                self.assertEqual(bench.pin(pin).output, 1)
                self.assertEqual(bench.requests, {irq})

    def test_cascade_buffers_across_carry_and_reload(self):
        """P. 143, 146-147, 161, 166, 170-172 and 002-04627 p. 56. Figure 11.14-1."""
        for channel, irq in ((0, 5), (1, 22)):
            with self.subTest(channel=channel):
                bench = Bench()
                low = f"T{channel}0"
                high = f"T{channel}1"
                bench.write(f"TMCR{channel}", 0x10)
                bench.write(high + "CR0", 1)
                bench.write(low + "CR0", 0x81)
                write_word(bench, channel, 0x0102)
                bench.write(low + "CR1", 0xA0)
                self.at(bench, RESET + 0xFF * MCLK)
                self.assertEqual(bench.read(high + "DR"), 0)
                bench.write(high + "DR", 2)
                self.at(bench, RESET + 0x100 * MCLK)
                self.assertEqual(bench.read(low + "DR"), 0xFF)
                self.assertEqual(read_word(bench, channel), 0x100)
                first = RESET + 0x0102 * MCLK
                self.match(bench, low, irq, first)
                bench.write(low + "CR1", 0xA0)
                self.at(bench, first + MCLK)
                bench.write(low + "DR", 3)
                self.assertEqual(read_word(bench, channel), 1)
                # The first reload saw 0x0102. Only the next sees 0x0203.
                second = first + 0x0102 * MCLK
                self.match(bench, low, irq, second)
                bench.write(low + "CR1", 0xA0)
                self.match(bench, low, irq, second + 0x0203 * MCLK)

    def test_cascade_hold_and_stop(self):
        """P. 143, 146, 163-166, 170-172, 174 and 002-04627 p. 56.

        Lower HO controls both halves.
        """
        for channel, irq in ((0, 5), (1, 22)):
            with self.subTest(channel=channel):
                bench = Bench()
                low = f"T{channel}0"
                high = f"T{channel}1"
                bench.write(f"TMCR{channel}", 0x10)
                bench.write(high + "CR0", 1)
                bench.write(low + "CR0", 0x81)
                write_word(bench, channel, 0x0102)
                bench.write(low + "CR1", 0xA0)
                self.at(bench, RESET + 0xFF * MCLK)
                bench.write(low + "CR1", 0xE0)
                self.assertEqual(bench.read(high + "CR1") & 0x40, 0x40)
                self.at(bench, RESET + (0xFF + 5) * MCLK)
                self.assertEqual(read_word(bench, channel), 0xFF)
                self.assertEqual(bench.requests, set())
                bench.write(low + "CR1", 0xA0)
                self.assertEqual(bench.read(high + "CR1") & 0x40, 0)
                self.at(bench, RESET + (0xFF + 5 + 1) * MCLK)
                self.assertEqual(read_word(bench, channel), 0x100)
                end = RESET + (0xFF + 5 + 3) * MCLK
                self.match(bench, low, irq, end)
                bench.write(low + "CR1", 0xA0)
                self.at(bench, end + 0x100 * MCLK)
                bench.write(low + "CR1", 0)
                self.assertEqual(bench.read(high + "CR1") & 0x80, 0)
                self.assertEqual(read_word(bench, channel), 0)

    def test_unsupported_functions_and_external_clock(self):
        """P. 142, 150-157, 161-162. All PWM, PWC, capture and EC selections."""
        for timer, _, _, _ in TIMERS:
            for function in range(3, 16):
                with self.subTest(timer=timer, function=function):
                    bench = Bench()
                    bench.write(timer + "CR0", 0x21)
                    self.refused(bench, timer + "CR0", 0x20 | function, "unbuilt-mode")
            for mode in range(3):
                with self.subTest(timer=timer, external=mode):
                    bench = Bench()
                    bench.write(timer + "CR0", 0x10 | mode)
                    self.refused(bench, timer + "CR0", 0x70 | mode, "unbuilt-mode")

    def test_filter_and_internal_signal_selections(self):
        """P. 140, 158, 167-169. Both filter fields and the channel-specific TIS."""
        for channel in range(2):
            register = f"TMCR{channel}"
            for shift in (0, 2):
                for setting in (1, 2, 3):
                    with self.subTest(channel=channel, shift=shift, setting=setting):
                        bench = Bench()
                        bench.write(register, 0x10)
                        # Pp. 168-169: with the interval timer they are kept and do nothing.
                        bench.write(register, 0x10 | (setting << shift))
                        self.assertEqual(bench.read(register), 0x10 | (setting << shift))
        bench = Bench()
        bench.write("TMCR0", 0x10)
        self.refused(bench, "TMCR0", 0x30, "unbuilt-mode")
        bench.write("TMCR1", 0x10)
        self.refused(bench, "TMCR1", 0x30, "reserved-setting")

    def test_zero_interval_rejected(self):
        """P. 144, 146, 148, 170. An eight-bit interval cannot be zero."""
        for timer, _, _, _ in TIMERS:
            for mode in range(3):
                with self.subTest(timer=timer, mode=mode):
                    bench = Bench()
                    bench.write(timer + "CR0", mode)
                    bench.write(timer + "DR", 1)
                    bench.write(timer + "CR1", 0x80)
                    self.refused(bench, timer + "DR", 0, "reserved-setting")
                    self.at(bench, RESET + MCLK)
                    self.assertEqual(bench.read(timer + "CR1") & 4, 4)


if __name__ == "__main__":
    unittest.main()
