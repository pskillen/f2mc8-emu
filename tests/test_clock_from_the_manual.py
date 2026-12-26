"""The clocks, resets, the time-base timer and the watchdog, from the manuals alone.

These tests were written from the manuals alone, by a model of another maker than the emulator's,
without sight of the code, so a misreading is less likely to be in both. Pages are of
MN702-00009, unless 002-04627 or 002-07004 stands before them. All times are in picoseconds, and
a number of cycles times PS over a rate in Hz gives one.
"""

import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench

PS = 10**12
MAIN = 4_000_000
SUB = 100_000
CYCLE = 16 * PS // MAIN
DIVIDERS = (1, 4, 8, 16)
# Twice the multiplier keeps the 5/2 setting integral.
PLL_FACTORS = (4, 5, 6, 8)


class ClockCase(unittest.TestCase):
    def reads(self, bench, register, value, rmw=None):
        self.assertEqual(bench.read(register), value, register)
        self.assertEqual(bench.read(register, rmw=True),
                         value if rmw is None else rmw, register)

    def refused(self, bench, register, value, reason):
        before = bench.read(register)
        start = bench.time_ps
        with self.assertRaises(StopError) as caught:
            bench.write(register, value, cycles=4)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.access), (reason, "write"))
        self.assertEqual((stop.register, stop.value), (register, value))
        self.assertEqual(bench.time_ps, start)
        self.assertEqual(bench.read(register), before)

    def reset_by(self, bench, detail, action):
        with self.assertRaises(StopError) as caught:
            action()
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.detail, stop.access),
                         ("reset", detail, None))
        self.assertEqual(stop.time_ps, bench.time_ps)
        return bench.machine.reset_ps

    def software_reset(self, bench, value=0x10):
        end = bench.time_ps + 4 * CYCLE
        self.assertEqual(self.reset_by(
            bench, 3, lambda: bench.write("STBC", value, cycles=4)), end)

    def select_pll(self, bench, code, divider=3):
        bench.write("PLLC", code << 5)
        bench.write("SYCC", 0x1C | divider)
        # Even at the slowest multiplier this covers 4096 PLL periods.
        bench.idle(4096)
        self.reads(bench, "SYCC", 0xFC | divider)
        self.reads(bench, "PLLC", 0x90 | (code << 5))


class ClockControl(ClockCase):
    def test_power_on(self):
        """P. 25, 28-36, 39, 64, 96, 107, 585-588 and 002-04627 p. 24, 29."""
        bench = Bench()
        waits = 32 * PS // SUB + 1024 * PS // MAIN
        self.assertEqual(bench.time_ps, waits + 7 * CYCLE)
        self.reads(bench, "WATR", 0xFF)
        self.reads(bench, "SYCC", 0xDB)
        self.reads(bench, "SYCC2", 0x33)
        self.reads(bench, "PLLC", 0)
        self.reads(bench, "STBC", 0)
        self.reads(bench, "STBC2", 0)
        self.reads(bench, "TBTC", 0, 0x80)
        self.assertEqual(bench.read("WDTC"), 0)  # p. 108: not by a bit instruction
        # Without bytes in flash these are the emulator's choice.
        for register, value in (("CRTH", 0x14), ("CRTL", 0x10), ("CRTDA", 0x10)):
            self.reads(bench, register, value)
        for register in ("WDTH", "WDTL"):
            self.reads(bench, register, 0xFF)
        self.assertNotIn(19, bench.requests)
        self.assertEqual(bench.machine.notes, {})

    def test_oscillator_limits_and_fractional_cycles(self):
        """002-04627 p. 67, 70-71 and MN702-00009 p. 25, 28, 64. Count from the end of both waits."""
        for main in (3_800_000, 3_920_000, 4_080_000, 4_200_000):
            for sub in (50_000, 150_000):
                with self.subTest(main=main, sub=sub):
                    bench = Bench(main_cr_hz=main, sub_cr_hz=sub)
                    waits = 32 * PS // sub + 1024 * PS // main
                    self.assertEqual(bench.time_ps, waits + 7 * 16 * PS // main)
                    for n in range(8, 41):
                        bench.idle(1)
                        self.assertEqual(bench.time_ps, waits + n * 16 * PS // main)

    def test_main_dividers(self):
        """P. 20, 28, 34-35 and 002-04627 p. 70-71. SCM and ready bits are read-only."""
        bench = Bench()
        bench.write("SYCC2", 0xC2)
        self.reads(bench, "SYCC2", 0x33)
        for code, divisor in enumerate(DIVIDERS):
            with self.subTest(divisor=divisor):
                bench.write("SYCC", 0x18 | code)
                self.reads(bench, "SYCC", 0xD8 | code)
                start = bench.time_ps
                bench.idle(13)
                self.assertEqual(bench.time_ps, start + 13 * divisor * PS // MAIN)

    def test_pll_multipliers_and_dividers(self):
        """P. 20, 28-29, 35, 39 and 002-04627 p. 67, 70-71. Check each ratio."""
        for code, factor in enumerate(PLL_FACTORS):
            with self.subTest(multiplier_twice=factor):
                bench = Bench()
                bench.write("PLLC", (code << 5) | 0x1F)
                self.reads(bench, "PLLC", code << 5)
                self.select_pll(bench, code)
                bench.write("SYCC2", 2)
                self.reads(bench, "SYCC2", 0x33)
                for div, divisor in enumerate(DIVIDERS):
                    bench.write("SYCC", 0x1C | div)
                    self.reads(bench, "SYCC", 0xFC | div)
                    start = bench.time_ps
                    bench.idle(15)
                    self.assertEqual(bench.time_ps,
                                     start + 15 * divisor * 2 * PS // (MAIN * factor))
                bench.write("SYCC", 0x1B)
                self.reads(bench, "SYCC", 0xDB)
                self.reads(bench, "PLLC", code << 5)
                self.reads(bench, "SYCC2", 0x33)

    def test_pll_rate_locked_while_selected(self):
        """P. 29. A selected PLL forbids changing MPMC."""
        bench = Bench()
        self.select_pll(bench, 3)
        self.refused(bench, "PLLC", 0x80, "reserved-setting")
        self.reads(bench, "PLLC", 0xF0)
        self.reads(bench, "SYCC", 0xFF)

    def test_pll_tracks_main_cr_frequency(self):
        """P. 20, 28-29 and 002-04627 p. 67, 70-71. Use the actual oscillator rate."""
        for main in (3_920_000, 4_080_000):
            for code, factor in enumerate(PLL_FACTORS):
                with self.subTest(main=main, multiplier_twice=factor):
                    bench = Bench(main_cr_hz=main)
                    self.select_pll(bench, code, divider=0)
                    start = bench.time_ps
                    bench.idle(1000)
                    numerator = 1000 * 2 * PS
                    denominator = main * factor
                    elapsed = bench.time_ps - start
                    self.assertGreaterEqual(elapsed, numerator // denominator)
                    self.assertLessEqual(elapsed, (numerator + denominator - 1) // denominator)

    def test_pll_prestart_and_ready_selection(self):
        """P. 25, 29, 39. At 16 MHz the PLL waits 4096 periods."""
        bench = Bench()
        start = bench.time_ps
        bench.write("PLLC", 0xE0)
        self.reads(bench, "PLLC", 0xE0)
        wait = 4096 * PS // (4 * MAIN)
        bench.idle(wait // CYCLE - 1)
        self.assertEqual(bench.time_ps, start + wait - CYCLE)
        self.reads(bench, "PLLC", 0xE0)
        self.reads(bench, "SYCC", 0xDB)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + wait)
        self.reads(bench, "PLLC", 0xF0)
        bench.write("SYCC", 0x1F)
        self.assertEqual(bench.time_ps, start + wait)
        self.reads(bench, "SYCC", 0xFF)

    def test_pll_disable_then_restart(self):
        """P. 25, 29. A stopped PLL loses readiness and needs a fresh wait."""
        bench = Bench()
        bench.write("PLLC", 0xE0)
        wait = 4096 * PS // (4 * MAIN)
        bench.idle(wait // CYCLE)
        self.reads(bench, "PLLC", 0xF0)
        bench.write("PLLC", 0x60)
        self.reads(bench, "PLLC", 0x60)
        bench.write("PLLC", 0xE0)
        start = bench.time_ps
        bench.idle(wait // CYCLE - 1)
        self.assertEqual(bench.time_ps, start + wait - CYCLE)
        self.reads(bench, "PLLC", 0xE0)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + wait)
        self.reads(bench, "PLLC", 0xF0)

    def test_pll_selection_starts_wait(self):
        """P. 25, 28-29, 39, 92, 98. TCLR settles what a cold switch leaves of the time base."""
        bench = Bench()
        bench.write("PLLC", 0x60)
        bench.write("TBTC", 0x09)
        bench.idle(20)
        start = bench.time_ps
        bench.write("SYCC", 0x1F)
        ready = start + 4096 * PS // (4 * MAIN)
        if bench.time_ps < ready:
            bench.run_to(ready - CYCLE)
            self.reads(bench, "SYCC", 0xDF)
            self.reads(bench, "PLLC", 0xE0)
            bench.idle(1)
        self.assertEqual(bench.time_ps, ready)
        self.reads(bench, "SYCC", 0xFF)
        self.reads(bench, "PLLC", 0xF0)
        # P. 92 and 98 differ on whether the wait clears the counter: assumption 20.
        bench.write("TBTC", 0x09)
        interval = 512 * PS // (4 * MAIN)
        cycle = 16 * PS // (4 * MAIN)
        bench.idle(interval // cycle - 1)
        self.assertEqual(bench.time_ps, ready + interval - cycle)
        self.reads(bench, "TBTC", 8, 0x88)
        bench.idle(1)
        self.reads(bench, "TBTC", 0x88)

    def test_sub_cr_restart(self):
        """P. 25, 34-35, 39. SCRE can restart the sub-CR independently."""
        bench = Bench()
        bench.write("SYCC2", 1)
        self.reads(bench, "SYCC2", 0x11)
        start = bench.time_ps
        bench.write("SYCC2", 3)
        wait = 32 * PS // SUB
        bench.idle(wait // CYCLE - 1)
        self.assertEqual(bench.time_ps, start + wait - CYCLE)
        self.reads(bench, "SYCC2", 0x13)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + wait)
        self.reads(bench, "SYCC2", 0x33)

    def test_sub_cr_selection_restarts_stopped_clock(self):
        """P. 25, 28, 34-35, 37, 39. Selecting sub-CR forces SCRE on."""
        bench = Bench()
        bench.write("SYCC2", 1)
        start = bench.time_ps
        bench.write("SYCC", 0x13)
        ready = start + 32 * PS // SUB
        if bench.time_ps < ready:
            bench.run_to(ready - CYCLE)
            self.reads(bench, "SYCC", 0xD3)
            self.reads(bench, "SYCC2", 0x13)
            bench.idle(1)
        self.assertEqual(bench.time_ps, ready)
        self.reads(bench, "SYCC", 0x93)
        self.reads(bench, "SYCC2", 0x22)

    def test_sub_cr_mode(self):
        """P. 20, 28-29, 35, 37, 39, 92 and 002-04627 p. 67, 70-71."""
        for sub in (50_000, SUB, 150_000):
            with self.subTest(sub=sub):
                bench = Bench(sub_cr_hz=sub)
                bench.write("TBTC", 0x49)
                start = bench.time_ps
                bench.write("SYCC", 0x10)
                self.assertEqual(bench.time_ps, start)
                self.reads(bench, "SYCC", 0x90)
                self.reads(bench, "SYCC2", 0x22)
                bench.write("SYCC2", 1)
                bench.write("PLLC", 0x80)
                self.reads(bench, "SYCC2", 0x22)
                self.reads(bench, "PLLC", 0)
                for code, divisor in enumerate(DIVIDERS):
                    bench.write("SYCC", 0x10 | code)
                    start = bench.time_ps
                    bench.idle(3)
                    self.assertEqual(bench.time_ps, start + 3 * divisor * 2 * PS // sub)
                self.reads(bench, "TBTC", 0x48, 0xC8)
                self.assertNotIn(19, bench.requests)

    def test_sub_cr_to_main_and_pll(self):
        """P. 25, 35, 37, 39-40, 92. Starting from sub-CR needs a fresh main clock."""
        for select, pll_wait in ((0x1B, 0), (0x1F, 4096 * PS // (4 * MAIN))):
            with self.subTest(select=select):
                bench = Bench()
                bench.write("PLLC", 0x60)
                bench.write("SYCC", 0x10)
                start = bench.time_ps
                bench.write("SYCC", select)
                ready = start + 1024 * PS // MAIN + pll_wait
                if bench.time_ps < ready:
                    bench.run_to(ready)
                # The old clock's cycle is finished first, with the new divider: assumption 17.
                self.assertLess(bench.time_ps - ready, 16 * 2 * PS // SUB)
                self.reads(bench, "SYCC", 0xFF if pll_wait else 0xDB)
                self.reads(bench, "SYCC2", 0x33)
                self.reads(bench, "PLLC", 0xF0 if pll_wait else 0x60)

    def test_simultaneous_oscillator_starts(self):
        """P. 25-26, 29, 34-35. In main CR mode sub-CR has priority over PLL."""
        bench = Bench()
        bench.write("SYCC2", 1)
        start = bench.time_ps
        bench.write("SYCC2", 3)
        bench.write("PLLC", 0xE0)
        sub_wait = 32 * PS // SUB
        pll_wait = 4096 * PS // (4 * MAIN)
        bench.idle(sub_wait // CYCLE - 1)
        self.reads(bench, "SYCC2", 0x13)
        self.reads(bench, "PLLC", 0xE0)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + sub_wait)
        self.reads(bench, "SYCC2", 0x33)
        bench.idle(pll_wait // CYCLE - 1)
        self.reads(bench, "PLLC", 0xE0)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + sub_wait + pll_wait)
        self.reads(bench, "PLLC", 0xF0)

    def test_pll_to_sub_cr_stops_both_main_oscillators(self):
        """P. 29, 35, 37, 39. A ready sub-CR allows an immediate switch."""
        bench = Bench()
        self.select_pll(bench, 2)
        start = bench.time_ps
        bench.write("SYCC", 0x13)
        self.assertEqual(bench.time_ps, start)
        self.reads(bench, "SYCC", 0x93)
        self.reads(bench, "SYCC2", 0x22)
        self.reads(bench, "PLLC", 0x40)

    def test_external_oscillators_and_reserved_modes(self):
        """P. 28, 34-35, 39. Check selection and separate oscillator enables."""
        bench = Bench()
        for value in (0x03, 0x0B):
            with self.subTest(select=value):
                self.refused(bench, "SYCC", value, "unbuilt-mode")
                self.reads(bench, "SYCC2", 0x33)
        for value in (0x07, 0x0F, 0x17):
            with self.subTest(select=value):
                self.refused(bench, "SYCC", value, "reserved-setting")
        for value in (0x07, 0x0B):
            self.refused(bench, "SYCC2", value, "unbuilt-mode")
        self.reads(bench, "SYCC", 0xDB)

    def test_standby_registers(self):
        """P. 32-36, 42, 51, 53. Exercise TMD in both clock families."""
        bench = Bench()
        bench.write("STBC2", 0xFF)
        self.reads(bench, "STBC2", 1)
        bench.write("STBC", 0x27)
        self.reads(bench, "STBC", 0x20)
        for value in (0x80, 0x08):
            self.refused(bench, "STBC", value, "unbuilt-mode")
        self.select_pll(bench, 0)
        self.refused(bench, "STBC", 0x08, "unbuilt-mode")
        bench.write("SYCC", 0x13)
        self.refused(bench, "STBC", 0x08, "unbuilt-mode")
        self.reads(bench, "STBC", 0x20)
        bench.write("STBC", 0)
        self.reads(bench, "STBC", 0)

    def test_wait_fields_survive_warm_resets(self):
        """P. 30-31, 70. Both stopped oscillators allow changes to WATR."""
        bench = Bench()
        for value in (0, 0x12, 0x21, 0xFE, 0xFF, 0xA5):
            bench.write("WATR", value)
            self.reads(bench, "WATR", value)
        bench.reset("pin")
        self.reads(bench, "WATR", 0xA5)
        self.software_reset(bench)
        self.reads(bench, "WATR", 0xA5)
        bench.reset("power-on")
        self.reads(bench, "WATR", 0xFF)


class ResetAndTrim(ClockCase):
    def test_software_reset_and_priority(self):
        """P. 32-33, 39, 62, 67-70 and 002-07004 p. 228. SRST takes priority."""
        for value in (0x10, 0xF8):
            with self.subTest(value=value):
                bench = Bench()
                bench.read("RSRR")
                bench.write("STBC", 0x20)
                bench.write("SYCC", 0x18)
                bench.write("TBTC", 0x49)
                bench.idle(512)
                self.assertIn(19, bench.requests)
                end = bench.time_ps + 4 * PS // MAIN
                self.assertEqual(self.reset_by(
                    bench, 3, lambda: bench.write("STBC", value, cycles=4)), end)
                self.reads(bench, "STBC", 0)
                self.reads(bench, "SYCC", 0xDB)
                self.reads(bench, "TBTC", 0, 0x80)
                self.assertNotIn(19, bench.requests)
                self.assertEqual(bench.read("RSRR"), 1)
                self.assertEqual(bench.read("RSRR"), 0)

    def test_reset_output(self):
        """P. 33, 63, 65, 606-607 and 002-04627 p. 11, 29, 57. PF2 is the reset pin."""
        bench = Bench()
        pin = bench.pin("PF2")
        pin.pull(1)
        bench.machine.record_pins("PF2")
        bench.reset("pin")
        self.assertEqual(bench.machine.log, [])
        self.software_reset(bench)
        self.assertEqual([change.level for change in bench.machine.log], [0, None])
        self.assertIsNone(pin.output)
        self.assertEqual(pin.level, 1)

    def test_reset_with_sub_cr_stopped(self):
        """P. 25, 35, 39, 63-64. Both waits are needed when SCRDY is clear."""
        bench = Bench()
        bench.write("SYCC2", 1)
        self.reads(bench, "SYCC2", 0x11)
        self.software_reset(bench)
        waits = 32 * PS // SUB + 1024 * PS // MAIN
        self.assertEqual(bench.time_ps, bench.machine.reset_ps + waits + 7 * CYCLE)
        self.reads(bench, "SYCC2", 0x33)

    def test_power_on_flags(self):
        """P. 67-69. Only EXTS and WDTR are indeterminate on power-up."""
        bench = Bench()
        for rmw in (False, True):
            self.software_reset(bench)
            bench.reset("power-on")
            flags = bench.read("RSRR", rmw=rmw)
            self.assertEqual(flags & 0xE7, 0x06)
            self.assertEqual(bench.read("RSRR"), 0)

    def test_sources_accumulate_until_read(self):
        """P. 62, 67-69. A warm reset preserves earlier causes."""
        for rmw in (False, True):
            with self.subTest(rmw=rmw):
                bench = Bench()
                bench.read("RSRR")
                bench.reset("pin")
                self.assertEqual(bench.read("RSRR"), 0x12)
                self.software_reset(bench)
                bench.reset("pin")
                self.assertEqual(bench.read("RSRR", rmw=rmw), 0x13)
                self.assertEqual(bench.read("RSRR"), 0)
                bench.reset("pin")
                self.software_reset(bench)
                self.assertEqual(bench.read("RSRR"), 0x13)

    def test_source_writes_clear_both_polarities(self):
        """P. 67-69. Every bit clears on a write, including a write of one."""
        bench = Bench()
        for value in (0, 0xFF):
            bench.reset("power-on")
            bench.reset("pin")
            self.software_reset(bench)
            bench.write("RSRR", value)
            self.assertEqual(bench.read("RSRR"), 0)

    def test_trim_fields_and_flash_reload(self):
        """P. 582, 585-587, 591 and 002-04627 p. 29. Flash supplies the low five bits."""
        # From 14 and 10 hex, no value takes the clock below 0 Hz.
        bench = Bench(image={0xFFBB: bytes([0xF5, 0xB4, 0xF0])})
        self.reads(bench, "CRTDA", 0x15)
        self.reads(bench, "CRTH", 0x14)
        self.reads(bench, "CRTL", 16)
        bench.write("CRTDA", 0xF5)
        self.reads(bench, "CRTDA", 0x15)
        for register in ("CRTH", "CRTL"):
            for value in (0xE0, 1, 0x1E, 0xFF):
                bench.write(register, value)
                self.reads(bench, register, value & 31)
        bench.machine.load({0xFFBB: bytes([0x10, 0xE3, 0xBA])})
        self.reads(bench, "CRTDA", 0x15)
        self.reads(bench, "CRTH", 31)
        self.reads(bench, "CRTL", 31)
        bench.reset("pin")
        self.reads(bench, "CRTDA", 16)
        self.reads(bench, "CRTH", 3)
        self.reads(bench, "CRTL", 26)
        bench.write("CRTH", 4)
        bench.write("CRTL", 25)
        bench.reset("power-on")
        self.reads(bench, "CRTH", 3)
        self.reads(bench, "CRTL", 26)

    def test_trim_step_sizes(self):
        """P. 585-586, 589-591. Bound one step on either side of the preset."""
        for register, low, high in (("CRTH", 220_000, 300_000),
                                    ("CRTL", 14_000, 20_000)):
            for delta in (-1, 1):
                with self.subTest(register=register, delta=delta):
                    bench = Bench(image={0xFFBB: bytes([16, 19, 12])})
                    bench.write(register, bench.read(register) + delta)
                    # A longer run makes rounding at either end negligible.
                    count = 256 * 16
                    start = bench.time_ps
                    bench.idle(256)
                    elapsed = bench.time_ps - start
                    rates = (MAIN - delta * low, MAIN - delta * high)
                    self.assertGreaterEqual(elapsed, count * PS // max(rates))
                    self.assertLessEqual(elapsed, (count * PS + min(rates) - 1) // min(rates))

    def test_changed_temperature_trim(self):
        """P. 587. The field is writable on the chip but changes stop this bench."""
        bench = Bench(image={0xFFBB: bytes([0x90])})
        for value in (0, 15, 17, 31):
            self.refused(bench, "CRTDA", value, "unbuilt-mode")
        self.reads(bench, "CRTDA", 16)


class TimeBase(ClockCase):
    def test_all_intervals(self):
        """P. 88, 91-92, 96-97 and 002-04627 p. 56. Derive TBC from the exponent."""
        for n in range(9, 25):
            # For n=9..16 the low bit of n selects the upper half of the field.
            code = ((n - 9) // 2 + 4 * (n % 2)) if n <= 16 else n - 9
            with self.subTest(exponent=n, tbc=code):
                bench = Bench()
                setting = 0x40 | (code << 1)
                bench.write("TBTC", setting | 1)
                start = bench.time_ps
                interval = (1 << n) * PS // MAIN
                self.reads(bench, "TBTC", setting, setting | 0x80)
                bench.idle(interval // CYCLE - 1)
                self.assertEqual(bench.time_ps, start + interval - CYCLE)
                self.reads(bench, "TBTC", setting, setting | 0x80)
                self.assertNotIn(19, bench.requests)
                bench.idle(1)
                self.assertEqual(bench.time_ps, start + interval)
                self.reads(bench, "TBTC", setting | 0x80)
                self.assertIn(19, bench.requests)

    def test_free_run_from_reset(self):
        """P. 64, 88, 92-93, 96-97. The first seven cycles precede the bench."""
        bench = Bench()
        start = bench.time_ps - 7 * CYCLE
        interval = 1024 * PS // MAIN
        bench.idle(interval // CYCLE - 7 - 1)
        self.assertEqual(bench.time_ps, start + interval - CYCLE)
        self.reads(bench, "TBTC", 0, 0x80)
        bench.idle(1)
        self.assertEqual(bench.time_ps, start + interval)
        self.reads(bench, "TBTC", 0x80)
        self.assertNotIn(19, bench.requests)

    def test_configuration_and_interrupt_service(self):
        """P. 73, 91, 93-94, 96-98, 002-04627 p. 56 and 002-07004 p. 228, 230."""
        bench = Bench()
        bench.write("ILR4", 0xBF, cycles=4)
        bench.write("TBTC", 6, cycles=4)
        bench.write("TBTC", 0x46, cycles=4)
        bench.write("TBTC", 0x47, cycles=4)
        start = bench.time_ps
        interval = (1 << 16) * PS // MAIN
        bench.idle(interval // CYCLE - 1)
        self.assertEqual(bench.time_ps, start + interval - CYCLE)
        self.assertNotIn(19, bench.requests)
        bench.idle(1)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", bench.read("TBTC", rmw=True) & 0x7F, cycles=4)
        self.assertNotIn(19, bench.requests)
        bench.write("TBTC", bench.read("TBTC", rmw=True) | 1, cycles=4)
        self.reads(bench, "TBTC", 0x46, 0xC6)
        bench.idle(interval // CYCLE - 1)
        self.assertEqual(bench.time_ps, start + interval + 8 * CYCLE + interval - CYCLE)
        self.assertNotIn(19, bench.requests)
        bench.idle(1)
        self.assertIn(19, bench.requests)

    def test_flag_and_interrupt_gating(self):
        """P. 91, 96-97 and 002-04627 p. 56. TBIE gates an already pending flag."""
        bench = Bench()
        bench.write("TBTC", 0xA9)
        self.reads(bench, "TBTC", 8, 0x88)
        bench.idle(32)
        self.reads(bench, "TBTC", 0x88)
        self.assertNotIn(19, bench.requests)
        bench.write("TBTC", bench.read("TBTC", rmw=True) | 0x40, cycles=4)
        self.reads(bench, "TBTC", 0xC8)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", bench.read("TBTC", rmw=True) & ~0x40, cycles=4)
        self.reads(bench, "TBTC", 0x88)
        self.assertNotIn(19, bench.requests)
        bench.write("TBTC", 0x48)
        self.reads(bench, "TBTC", 0x48, 0xC8)
        self.assertNotIn(19, bench.requests)

    def test_flag_clear_keeps_free_running_phase(self):
        """P. 91-92, 96-97. Clearing TBIF alone preserves the next edge."""
        bench = Bench()
        bench.write("TBTC", 0x49)
        start = bench.time_ps
        interval = 512 * PS // MAIN
        bench.idle(32 + 7)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", 0x48)
        bench.idle(32 - 7 - 1)
        self.assertEqual(bench.time_ps, start + 2 * interval - CYCLE)
        self.assertNotIn(19, bench.requests)
        bench.idle(1)
        self.assertIn(19, bench.requests)

    def test_tclr_at_and_around_underflow(self):
        """P. 91-92, 96-97. At the same instant TCLR suppresses TBIF."""
        for offset in (-1, 0, 1):
            with self.subTest(offset=offset):
                bench = Bench()
                bench.write("TBTC", 0x49)
                start = bench.time_ps
                interval = 512 * PS // MAIN
                bench.idle(32 + offset - 1)
                bench.write("TBTC", 0xC9, cycles=1)
                cleared = start + interval + offset * CYCLE
                self.assertEqual(bench.time_ps, cleared)
                self.assertEqual(19 in bench.requests, offset > 0)
                self.assertEqual(bench.read("TBTC"), 0xC8 if offset > 0 else 0x48)
                bench.write("TBTC", 0x48)
                bench.idle(31)
                self.assertEqual(bench.time_ps, cleared + interval - CYCLE)
                self.assertNotIn(19, bench.requests)
                bench.idle(1)
                self.assertIn(19, bench.requests)

    def test_flag_clear_at_underflow(self):
        """P. 91, 96-97. A write ending at underflow precedes the new flag."""
        bench = Bench()
        bench.write("TBTC", 0x49)
        bench.idle(63)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", 0x48, cycles=1)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", 0x48)
        self.assertNotIn(19, bench.requests)

    def test_tclr_bit_preserves_raised_flag(self):
        """P. 91, 96-97 and 002-07004 p. 230. SETB TCLR leaves TBIF set."""
        bench = Bench()
        bench.write("TBTC", 0x49)
        bench.idle(32)
        bench.write("TBTC", bench.read("TBTC", rmw=True) | 1, cycles=4)
        self.reads(bench, "TBTC", 0xC8)
        self.assertIn(19, bench.requests)
        bench.write("TBTC", 0x48)
        bench.idle(31)
        self.assertNotIn(19, bench.requests)
        bench.idle(1)
        self.assertIn(19, bench.requests)

    def test_bit_write_spanning_underflow(self):
        """P. 91, 96-97 and 002-07004 p. 230. SETB TBIE preserves the arriving flag."""
        bench = Bench()
        bench.write("TBTC", 9)
        bench.idle(30)
        value = bench.read("TBTC", rmw=True)
        self.assertEqual(value, 0x88)
        bench.write("TBTC", value | 0x40, cycles=4)
        self.reads(bench, "TBTC", 0xC8)
        self.assertIn(19, bench.requests)

    def test_interval_change_without_clear(self):
        """P. 89-92, 97. Selecting another tap retains the counter."""
        bench = Bench()
        bench.write("TBTC", 0x41)
        bench.idle(20)
        bench.write("TBTC", 0x48)
        bench.idle(11)
        self.assertNotIn(19, bench.requests)
        bench.idle(1)
        self.assertIn(19, bench.requests)

    def test_clock_source_independent_of_divider(self):
        """P. 28-29, 88-90, 97. The source clocks the timer before DIV."""
        for code, factor in enumerate(PLL_FACTORS):
            with self.subTest(multiplier_twice=factor):
                bench = Bench()
                self.select_pll(bench, code, divider=1)
                bench.write("TBTC", 0x49)
                start = bench.time_ps
                interval = 512 * 2 * PS // (MAIN * factor)
                cycle = 4 * 2 * PS // (MAIN * factor)
                bench.idle(127)
                self.assertEqual(bench.time_ps, start + interval - cycle)
                self.assertNotIn(19, bench.requests)
                bench.idle(1)
                # Both times are rounded down, and so is the interval.
                self.assertIn(bench.time_ps - start - interval, (0, 1))
                self.assertIn(19, bench.requests)

    def test_fractional_timer_edges(self):
        """P. 28, 88, 92, 97 and 002-04627 p. 67. Keep the remainder across intervals."""
        for main in (3_920_000, 4_080_000):
            with self.subTest(main=main):
                bench = Bench(main_cr_hz=main)
                bench.write("TBTC", 0x49)
                waits = 32 * PS // SUB + 1024 * PS // main
                for n in range(1, 9):
                    bench.idle(31)
                    self.assertEqual(bench.time_ps, waits + (7 * 16 + n * 512 - 16) * PS // main)
                    self.assertNotIn(19, bench.requests)
                    bench.idle(1)
                    self.assertEqual(bench.time_ps, waits + (7 * 16 + n * 512) * PS // main)
                    self.assertIn(19, bench.requests)
                    bench.write("TBTC", 0x48)


class Watchdog(ClockCase):
    def sub_cr_timeout(self, bench, rate):
        # P. 101-104, 107. Two rising edges of a free-running source.
        start = bench.time_ps
        period = (1 << 16) * PS // rate
        bench.idle((period - 1) // CYCLE)
        last = ((2 << 16) * PS + rate - 1) // rate
        reset = self.reset_by(bench, 2, lambda: bench.run_to(start + last))
        self.assertGreaterEqual(reset, start + period)
        self.assertLessEqual(reset, start + last)

    def test_activation_key(self):
        """P. 100, 103, 107-109. Only 0101 starts the software watchdog."""
        for key in range(16):
            if key == 5:
                continue
            with self.subTest(key=key):
                bench = Bench()
                bench.write("WDTC", key)
                self.assertEqual(bench.read("WDTC"), 0)
                longest = 2 * (1 << 20) * PS // MAIN
                bench.idle(longest // CYCLE + 1)

    def test_software_setup_and_prohibited_bit_access(self):
        """P. 103, 105, 107-109. Select the source, start, then service."""
        bench = Bench()
        bench.write("WDTC", 0x40)
        self.assertEqual(bench.read("WDTC"), 0x40)
        bench.write("WDTC", 0x45)
        self.assertEqual(bench.read("WDTC"), 0x40)
        bench.write("WDTC", 0x45)
        self.assertEqual(bench.read("WDTC"), 0x40)
        start = bench.time_ps
        with self.assertRaises(StopError) as caught:
            bench.read("WDTC", rmw=True, cycles=4)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.access, stop.register),
                         ("reserved-setting", "read", "WDTC"))
        self.assertEqual(bench.time_ps, start)
        self.assertEqual(bench.read("WDTC"), 0x40)

    def test_watch_prescaler_stops(self):
        """P. 100, 107. Both prescaler periods require CSP clear."""
        for selection in (0x80, 0xC0):
            for key in (0, 5):
                with self.subTest(selection=selection, key=key):
                    bench = Bench()
                    self.refused(bench, "WDTC", selection | key, "unbuilt-mode")

    def test_time_base_watchdog_edges(self):
        """P. 92, 97-98, 101-104, 107. TCLR starts both counters afresh."""
        for selection, exponent in ((0, 20), (0x40, 19)):
            for offset in (-1, 1):
                with self.subTest(selection=selection, offset=offset):
                    bench = Bench()
                    bench.read("RSRR")
                    bench.write("WDTC", selection | 5)
                    bench.write("TBTC", 1)
                    start = bench.time_ps
                    period = (1 << exponent) * PS // MAIN
                    cycles = period // CYCLE
                    bench.idle(cycles + offset - 1)
                    bench.write("WDTC", selection | 5, cycles=1)
                    self.assertEqual(bench.time_ps, start + period + offset * CYCLE)
                    # A feed just before the first edge leaves that edge available.
                    deadline = start + (2 if offset < 0 else 3) * period
                    bench.run_to(deadline - CYCLE)
                    self.assertEqual(bench.time_ps, deadline - CYCLE)
                    reset = self.reset_by(bench, 2, lambda: bench.idle(1))
                    self.assertEqual(reset, deadline)
                    self.assertEqual(bench.read("RSRR"), 0x0A)
                    self.assertEqual(bench.read("WDTC"), 0)

    def test_time_base_clear_restarts_watchdog(self):
        """P. 92, 97-98, 103-104, 107. Clear after the first watchdog edge."""
        for selection, exponent in ((0, 20), (0x40, 19)):
            with self.subTest(selection=selection):
                bench = Bench()
                bench.write("WDTC", selection | 5)
                bench.write("TBTC", 1)
                period = (1 << exponent) * PS // MAIN
                bench.idle(period // CYCLE + 1)
                bench.write("TBTC", 1)
                cleared = bench.time_ps
                bench.idle(2 * period // CYCLE - 1)
                self.assertEqual(bench.time_ps, cleared + 2 * period - CYCLE)
                self.assertEqual(self.reset_by(bench, 2, lambda: bench.idle(1)),
                                 cleared + 2 * period)

    def test_watchdog_uses_existing_time_base_phase(self):
        """P. 92, 101-104, 107. Starting the watchdog leaves the time base running."""
        for selection, exponent in ((0, 20), (0x40, 19)):
            with self.subTest(selection=selection):
                bench = Bench()
                bench.write("TBTC", 1)
                start = bench.time_ps
                period = (1 << exponent) * PS // MAIN
                bench.idle(period // CYCLE - 1)
                bench.write("WDTC", selection | 5)
                bench.run_to(start + 2 * period - CYCLE)
                self.assertEqual(self.reset_by(bench, 2, lambda: bench.idle(1)),
                                 start + 2 * period)

    def test_time_base_watchdog_on_pll(self):
        """P. 29, 98, 101-104, 107. PLL output drives both watchdog taps."""
        for code, factor in enumerate(PLL_FACTORS):
            for selection, exponent in ((0, 20), (0x40, 19)):
                with self.subTest(multiplier_twice=factor, selection=selection):
                    bench = Bench()
                    self.select_pll(bench, code)
                    bench.write("WDTC", selection | 5)
                    bench.write("TBTC", 1)
                    start = bench.time_ps
                    period = (1 << exponent) * 2 * PS // (MAIN * factor)
                    cycle = 16 * 2 * PS // (MAIN * factor)
                    bench.idle(2 * (1 << exponent) // 16 - 1)
                    # All of these are rounded down, the period twice.
                    self.assertLessEqual(abs(bench.time_ps - (start + 2 * period - cycle)), 2)
                    reset = self.reset_by(bench, 2, lambda: bench.idle(1))
                    self.assertLessEqual(abs(reset - (start + 2 * period)), 2)

    def test_wrong_key_cannot_feed_or_stop(self):
        """P. 103-104, 107-109. An unrecognised key leaves the counter running."""
        bench = Bench()
        bench.write("WDTC", 0x45)
        bench.write("TBTC", 1)
        start = bench.time_ps
        period = (1 << 19) * PS // MAIN
        bench.idle(period // CYCLE + 1)
        bench.write("WDTC", 0x40)
        bench.write("WDTC", 0x4A)
        self.assertEqual(bench.read("WDTC"), 0x40)
        bench.run_to(start + 2 * period - CYCLE)
        self.assertEqual(self.reset_by(bench, 2, lambda: bench.idle(1)),
                         start + 2 * period)

    def test_software_sub_cr_selections(self):
        """P. 100-104, 107-109 and 002-04627 p. 67. CSP overrides both CS bits."""
        for selection in (0x20, 0x60, 0xA0, 0xE0):
            for rate in (50_000, SUB, 150_000):
                with self.subTest(selection=selection, rate=rate):
                    bench = Bench(sub_cr_hz=rate)
                    bench.read("RSRR")
                    bench.write("WDTC", selection | 5)
                    self.assertEqual(bench.read("WDTC"), selection)
                    self.sub_cr_timeout(bench, rate)
                    self.assertEqual(bench.read("RSRR"), 0x0A)
                    self.assertEqual(bench.read("WDTC"), 0)

    def test_sub_cr_watchdog_ignores_time_base_clear(self):
        """P. 97-98, 101-104, 107. TCLR reaches only a time-base watchdog."""
        bench = Bench()
        bench.write("WDTC", 0x25)
        start = bench.time_ps
        period = (1 << 16) * PS // SUB
        bench.idle(period // CYCLE - 1)
        bench.write("TBTC", 1)
        reset = self.reset_by(bench, 2, lambda: bench.run_to(start + 2 * period))
        self.assertGreaterEqual(reset, start + period)
        self.assertLessEqual(reset, start + 2 * period)

    def test_software_id_and_empty_flash(self):
        """P. 100, 103, 107, 588. The bench defaults to software activation.

        That half, an image without the two bytes, is this emulator's choice: the FF FF of erased
        flash would start a watchdog on a chip.
        """
        for image in (None, {0xFFBE: bytes([0xA5, 0x96])}):
            with self.subTest(image=image):
                bench = Bench(image=image)
                self.assertEqual(bench.read("WDTC"), 0)
                bench.idle(2 * (1 << 16) * PS // SUB // CYCLE + 1)
                bench.write("WDTC", 0x25)
                self.sub_cr_timeout(bench, SUB)

    def test_hardware_ids_and_automatic_restart(self):
        """P. 100-104, 107-108, 582-583, 588. Both hardware IDs run in RUN."""
        for ident in (0xA597, 0xA595, 0xA598, 0xA496, 0xA696, 0x96A5, 0xFFFF):
            with self.subTest(ident=hex(ident)):
                bench = Bench(image={0xFFBE: ident.to_bytes(2, "big")})
                bench.read("RSRR")
                self.reads(bench, "WDTH", ident >> 8)
                self.reads(bench, "WDTL", ident & 0xFF)
                self.assertEqual(bench.read("WDTC"), 0x30)
                self.sub_cr_timeout(bench, SUB)
                self.assertEqual(bench.read("RSRR"), 0x0A)
                self.assertEqual(bench.read("WDTC"), 0x30)
                self.sub_cr_timeout(bench, SUB)

    def test_hardware_feed_and_fixed_source(self):
        """P. 101-105, 107-108, 588 and 002-04627 p. 67. The first key already feeds."""
        for rate in (50_000, SUB, 150_000):
            with self.subTest(rate=rate):
                bench = Bench(image={0xFFBE: bytes([0xA5, 0x97])}, sub_cr_hz=rate)
                period = (1 << 16) * PS // rate
                bench.idle((period - 1) // CYCLE)
                bench.write("WDTC", 5)
                self.assertEqual(bench.read("WDTC"), 0x30)
                bench.idle((period - 1) // CYCLE)
                bench.write("WDTC", 0xE5)
                self.assertEqual(bench.read("WDTC"), 0x30)
                self.sub_cr_timeout(bench, rate)

    def test_watchdog_id_latched_on_reset(self):
        """P. 100, 103, 582, 588. A load takes effect on the next reset."""
        bench = Bench(image={0xFFBE: bytes([0xA5, 0x96])})
        bench.machine.load({0xFFBF: bytes([0x97])})
        self.reads(bench, "WDTL", 0x96)
        self.assertEqual(bench.read("WDTC"), 0)
        self.software_reset(bench)
        self.reads(bench, "WDTL", 0x97)
        self.assertEqual(bench.read("WDTC"), 0x30)
        bench.machine.load({0xFFBF: bytes([0x96])})
        self.reads(bench, "WDTL", 0x97)
        self.sub_cr_timeout(bench, SUB)
        self.assertEqual(bench.read("WDTC"), 0)
        self.reads(bench, "WDTL", 0x96)

    def test_watchdog_reset_preserves_other_causes(self):
        """P. 67-70, 103, 107. WDTR and HWR join EXTS and SWR."""
        bench = Bench()
        bench.read("RSRR")
        bench.reset("pin")
        self.software_reset(bench)
        bench.write("WATR", 0x12)
        bench.write("WDTC", 0x25)
        self.sub_cr_timeout(bench, SUB)
        self.assertEqual(bench.read("RSRR"), 0x1B)
        self.assertEqual(bench.read("RSRR"), 0)
        self.reads(bench, "WATR", 0x12)


if __name__ == "__main__":
    unittest.main()
