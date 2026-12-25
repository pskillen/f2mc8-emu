"""The clocks, the time-base timer, the watchdog, sleep and resets of the MB95630H series.

The numbers are worked out here from the pages of MN702-00009, not taken from the emulator. After
a power-on the waits end at 576 µs, where all counters start, and the 7 cycles of the reset
follow. The main CR clock has 4 MHz and the sub-CR clock 100 kHz, unless a test says otherwise.
"""

import random
import unittest
from fractions import Fraction

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

US = 1_000_000  # in picoseconds
MS = 1000 * US
SECOND = 1000 * MS
AWAKE = 576 * US  # 32 cycles at 100 kHz and 1,024 at 4 MHz: p. 25
START = AWAKE + 7 * 4 * US  # 604 µs: a cycle is 16 periods of 4 MHz at first, p. 28

# SYCC, p. 28: the mode to select, and the divider
MAIN, SUB_CR, MAIN_CR, PLL = 2 << 2, 4 << 2, 6 << 2, 7 << 2
BY_1, BY_4, BY_8, BY_16 = range(4)
FEED = 0x05  # WDTC, p. 108
CSP = 0x20
CRTH, CRTL = "CRTH", "CRTL"
CRYSTAL = 0x83  # SYSC, p. 606: PF0 and PF1 are the crystal's, and the rest is as after a reset

# TBTC bits 4-1, p. 97: the interval is 2 to this power of source cycles
INTERVALS = {
    0b0100: 9, 0b0000: 10, 0b0101: 11, 0b0001: 12, 0b0110: 13, 0b0010: 14, 0b0111: 15, 0b0011: 16,
    0b1000: 17, 0b1001: 18, 0b1010: 19, 0b1011: 20, 0b1100: 21, 0b1101: 22, 0b1110: 23, 0b1111: 24,
}


def program(source, *, at_19="RETI", flash=""):
    """An image with a program at 9000 and a routine for request 19, the time-base timer's."""
    return assemble(f"""
        .org 0x9000
{source}
        .org 0xa000
on19:   {at_19}
{flash}
        .org 0xffd4
        .dw on19
        .org 0xfffd
        .db 0
        .dw 0x9000
""")


def crystal_bench(crystal_hz=4_000_000):
    """A bench with a crystal that has its pins."""
    bench = Bench(crystal_hz=crystal_hz)
    bench.write("SYSC", CRYSTAL)
    return bench


def pll_bench(**settings):
    """A bench at 16 MHz, 256 µs after the program asked for it."""
    bench = Bench(**settings)
    bench.write("PLLC", 0x60)
    bench.write("SYCC", PLL | BY_1)
    bench.idle(ms=0.257)
    assert bench.read("SYCC") == 0xFC
    return bench


def state(machine):
    """All of the chip, to compare."""
    return machine.snapshot().core


def idle(bench, cycles):
    if cycles:
        bench.idle(cycles)


class ClockCase(unittest.TestCase):
    def refused(self, bench, register, value, reason, detail):
        before = state(bench.machine)
        with self.assertRaises(StopError) as caught:
            bench.write(register, value)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.detail, stop.register), (reason, detail, register))
        self.assertTrue(state(bench.machine) == before)

    def goes_up(self, bench, cycles):
        """TBIF goes up when so many cycles have passed, and not before."""
        self.assertEqual(bench.read("TBTC") & 0x80, 0)
        idle(bench, cycles - 1)
        self.assertEqual(bench.read("TBTC") & 0x80, 0)
        bench.idle(1)
        self.assertEqual(bench.read("TBTC") & 0x80, 0x80)


class ModeTest(ClockCase):
    def test_after_a_reset(self):
        # p. 28: the selected clock is the main CR clock, over 16. A cycle is 4 µs, not 250 ns.
        bench = Bench()
        self.assertEqual(bench.time_ps, START)
        values = {"SYCC": 0xDB, "SYCC2": 0x33, "PLLC": 0, "WATR": 0xFF, "STBC": 0, "STBC2": 0}
        self.assertEqual({name: bench.read(name) for name in values}, values)
        bench.idle(1000)
        self.assertEqual(bench.time_ps, START + 1000 * 4 * US)
        self.assertEqual(bench.machine.notes, {})

    def test_dividers(self):
        for divider, by in ((BY_1, 1), (BY_4, 4), (BY_8, 8), (BY_16, 16)):
            bench = Bench()
            bench.write("SYCC", MAIN_CR | divider, cycles=4)  # these four are still the old ones
            bench.idle(10)
            self.assertEqual(bench.time_ps, START + 4 * 4 * US + 10 * by * 250_000)

    def test_the_old_clock_runs_on_until_the_pll_is_ready(self):
        # 2^12 cycles of the PLL, p. 25. The main CR clock has been running, so nothing else.
        for bits, twice in ((0x00, 4), (0x20, 5), (0x40, 6), (0x60, 8)):
            bench = Bench()
            bench.write("PLLC", bits)
            bench.write("SYCC", PLL | BY_1)
            wait = Fraction(4096 * 10**12 * 2, twice * 4_000_000)
            cycles = -(-wait // 250_000)  # of the main CR clock, which is the machine clock now
            self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xDC, 0x80 | bits))
            bench.idle(int(cycles) - 1)
            self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xDC, 0x80 | bits))
            bench.idle(1)
            self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xFC, 0x90 | bits))
            ready = START + int(cycles) * 250_000
            self.assertEqual(bench.time_ps, ready)
            bench.idle(1001)
            self.assertEqual(bench.time_ps, ready + 1001 * 2 * 10**12 // (twice * 4_000_000))

    def test_a_pll_that_is_ready_takes_over_at_once(self):
        bench = Bench()
        bench.write("PLLC", 0xE0)
        bench.idle(ms=0.3)
        self.assertEqual((bench.read("PLLC"), bench.read("SYCC")), (0xF0, 0xDB))
        bench.write("SYCC", PLL | BY_4)
        self.assertEqual(bench.read("SYCC"), 0xFD)
        now = bench.time_ps
        bench.idle(3)
        self.assertEqual(bench.time_ps, now + 3 * 250_000)
        # p. 29: no effect while it is in use, and off by itself when the mode changes.
        bench.write("PLLC", 0x60)
        self.assertEqual(bench.read("PLLC"), 0xF0)
        bench.write("SYCC", MAIN_CR | BY_16)
        self.assertEqual((bench.read("PLLC"), bench.read("SYCC")), (0x60, 0xDB))

    def test_main_clock(self):
        self.refused(Bench(), "SYCC", MAIN, "unbuilt-mode", MAIN)
        self.refused(Bench(), "SYCC2", 0x07, "unbuilt-mode", 0x04)
        # p. 31, with 10 MHz: 2^14 - 2 cycles of the crystal, and half of its frequency.
        bench = crystal_bench(10_000_000)
        bench.write("SYCC", MAIN | BY_1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xC8, 0x37))
        bench.idle(16382 * 100_000 // 250_000)  # 6,552.8 cycles of the main CR clock
        self.assertEqual(bench.read("SYCC"), 0xC8)
        bench.idle(1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0x48, 0x66))
        now = bench.time_ps
        self.assertEqual(now, START + 6553 * 250_000)
        bench.idle(5)
        self.assertEqual(bench.time_ps, now + 5 * 200_000)
        # Back again: the main CR clock is off, so it is waited for, 2^10 cycles.
        bench.write("SYCC", MAIN_CR | BY_1)
        bench.idle(256 * 5 - 1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0x58, 0x67))
        bench.idle(1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xD8, 0x33))

    def test_main_clock_waits(self):
        # p. 31, last to first line. The crystal has the frequency of the machine clock here.
        for bits in range(16):
            bench = crystal_bench()
            bench.write("SYCC", MAIN_CR | BY_1)
            bench.write("WATR", 0xF0 | bits)
            bench.write("SYCC2", 0x07)
            cycles = 2 ** max(bits - 1, 1) - 2
            if cycles:
                bench.idle(cycles - 1)
                self.assertEqual(bench.read("SYCC2"), 0x37, bits)
                bench.idle(1)
            self.assertEqual(bench.read("SYCC2"), 0x77, bits)

    def test_the_wait_of_the_main_clock_cant_change_meanwhile(self):
        bench = crystal_bench()
        bench.write("SYCC2", 0x07)
        self.refused(bench, "WATR", 0xF3, "reserved-setting", 0x0C)
        bench.write("WATR", 0x0F)  # the subclock's half
        bench.idle(ms=5)
        bench.write("WATR", 0xF3)
        self.assertEqual(bench.read("WATR"), 0xF3)

    def test_sub_cr_mode(self):
        # Half of 100 kHz. The time-base timer is cleared and stands still, p. 37 and 92.
        bench = Bench()
        bench.write("TBTC", 0b0100 << 1)
        bench.write("SYCC", SUB_CR | BY_1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0x90, 0x22))
        bench.idle(500)
        self.assertEqual(bench.time_ps, START + 500 * 20 * US)
        self.assertEqual(bench.read("TBTC"), 0b0100 << 1)
        bench.write("SYCC2", 0x03)  # p. 35: no effect in this mode
        self.assertEqual(bench.read("SYCC2"), 0x22)
        bench.write("PLLC", 0x80)
        self.assertEqual(bench.read("PLLC"), 0x00)
        # The PLL needs the main CR clock first: 256 µs, and 512 µs for twice 4 MHz.
        bench.write("SYCC", PLL | BY_1)
        self.assertEqual((bench.read("SYCC2"), bench.read("PLLC")), (0x23, 0x80))
        bench.idle(12)
        self.assertEqual(bench.read("SYCC2"), 0x23)
        bench.idle(1)
        self.assertEqual((bench.read("SYCC2"), bench.read("PLLC")), (0x33, 0x80))
        bench.idle(25)
        self.assertEqual(bench.read("SYCC"), 0x9C)
        bench.idle(1)  # 780 µs
        self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xFC, 0x90))
        self.goes_up(bench, 512)  # from 0

    def test_the_sub_cr_clock_on_and_off(self):
        bench = Bench()
        bench.write("SYCC2", 0x01)
        self.assertEqual(bench.read("SYCC2"), 0x11)
        bench.write("SYCC", SUB_CR | BY_16)  # which switches it on again: 320 µs, 80 cycles
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xD3, 0x13))
        bench.idle(79)
        self.assertEqual(bench.read("SYCC"), 0xD3)
        bench.idle(1)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0x93, 0x22))

    def test_a_reset_waits_for_the_sub_cr_clock_if_it_was_off(self):
        # p. 63 and 64
        for off, wait in ((False, 256 * US), (True, 576 * US)):
            bench = Bench()
            if off:
                bench.write("SYCC2", 0x01)
            bench.reset("pin")
            self.assertEqual(bench.time_ps, START + wait + 28 * US)
            self.assertEqual(bench.machine.assumed.get(18, 0), 0 if off else 1)
            self.assertEqual(bench.read("SYCC2"), 0x33)

    def test_several_waits_come_in_turn(self):
        # p. 26, main CR clock mode: sub-CR clock, then PLL, then main clock
        bench = crystal_bench()
        bench.write("SYCC2", 0x01)
        bench.write("PLLC", 0xE0)  # begins at once: 256 µs, or 64 cycles
        bench.write("SYCC2", 0x07)  # the two others: 320 µs, and 4,095.5 µs
        ready = []
        for _ in range(1300):
            state = bench.read("SYCC2") >> 4, bench.read("PLLC") >> 4 & 1
            if not ready or ready[-1][1] != state:
                ready.append((bench.time_ps - START, state))
            bench.idle(1)
        self.assertEqual(ready, [
            (0, (0b0001, 0)),
            (256 * US, (0b0001, 1)),
            (576 * US, (0b0011, 1)),
            (4672 * US, (0b0111, 1)),  # 576 + 4,095.5 is in the cycle before
        ])
        self.assertIn(21, bench.machine.assumed)

    def test_the_pll_needs_the_main_cr_clock(self):
        # Off in main clock mode, p. 35. The PLL gets ready only once it has run: 256 + 512 µs.
        bench = crystal_bench()
        bench.write("SYCC", MAIN | BY_1)
        bench.idle(ms=5)
        self.assertEqual(bench.read("SYCC2"), 0x66)
        bench.write("PLLC", 0x80)
        bench.idle(ms=5)
        self.assertEqual(bench.read("PLLC"), 0x80)
        bench.write("SYCC2", 0x07)
        bench.idle(768 * 2 - 1)
        self.assertEqual(bench.read("PLLC"), 0x80)
        bench.idle(1)
        self.assertEqual((bench.read("PLLC"), bench.read("SYCC2")), (0x90, 0x77))

    def test_the_pll_stops_with_the_main_cr_clock(self):
        bench = crystal_bench()
        bench.write("SYCC", MAIN | BY_1)
        bench.idle(ms=5)
        bench.write("SYCC2", 0x07)
        bench.write("PLLC", 0x80)
        bench.idle(ms=1)
        self.assertEqual(bench.read("PLLC"), 0x90)
        bench.write("SYCC2", 0x06)
        self.assertEqual((bench.read("PLLC"), bench.read("SYCC2")), (0x80, 0x66))

    def test_another_mode_during_a_wait(self):
        bench = Bench()
        bench.write("SYCC", PLL | BY_1)
        bench.idle(100)
        bench.write("SYCC", MAIN_CR | BY_1)
        self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xD8, 0x80))
        bench.idle(5000)
        self.assertEqual((bench.read("SYCC"), bench.read("PLLC")), (0xD8, 0x90))
        self.assertIn(21, bench.machine.assumed)

    def test_the_pll_factor_cant_change_while_it_is_on(self):
        bench = Bench()
        bench.write("PLLC", 0x80)
        self.refused(bench, "PLLC", 0xE0, "reserved-setting", 0x60)
        bench.write("PLLC", 0x00)
        bench.write("PLLC", 0xE0)  # p. 29 forbids it only while the PLL is on
        self.refused(pll_bench(), "PLLC", 0xC0, "reserved-setting", 0x20)


class TrimTest(ClockCase):
    def test_values_from_flash(self):
        bench = Bench()
        self.assertEqual([bench.read(name) for name in (CRTH, CRTL, "CRTDA", "WDTH", "WDTL")],
                         [0x14, 0x10, 0x10, 0xFF, 0xFF])
        stored = {0xFFBB: bytes([0xE7, 0xEA, 0x03, 0xA5, 0x96])}
        bench = Bench(image=stored, main_cr_hz=3_950_000)
        self.assertEqual([bench.read(name) for name in (CRTH, CRTL, "CRTDA", "WDTH", "WDTL")],
                         [0x0A, 0x03, 0x07, 0xA5, 0x96])
        # The option is the frequency with that trim.
        now = bench.time_ps
        self.assertEqual(now, 320 * US + 1024 * 10**12 // 3_950_000 + 7 * 16 * 10**12 // 3_950_000)
        bench.write(CRTH, 0x0B)
        bench.idle(100)
        self.assertEqual(bench.time_ps, now + 1600 * 10**12 // 3_690_000)
        bench.write(CRTL, 0x01)
        now = bench.time_ps
        bench.idle(100)
        self.assertEqual(bench.time_ps, now + 1600 * 10**12 // 3_724_000)

    def test_every_reset_loads_them_again(self):
        for cause in ("power-on", "pin", "software"):
            bench = Bench()
            bench.write(CRTH, 0x10)
            before = dict(bench.machine.assumed)
            if cause == "software":
                bench.write("STBC", 0x10, allow="reset")
            else:
                bench.reset(cause)
            self.assertEqual(bench.read(CRTH), 0x14)
            now = bench.time_ps
            bench.idle(1)
            self.assertEqual(bench.time_ps, now + 4 * US)
            self.assertEqual(bench.machine.assumed[22] - before[22], cause == "software")

    def test_step_by_step_both_ways(self):
        # Time is the sum of what each clock did, and no event is lost on the way: the flag of the
        # time-base timer comes with the source cycle it was due at.
        bench = pll_bench()
        bench.write("TBTC", 0b0011 << 1 | 1)  # 2^16 cycles
        now, counted = bench.time_ps, 0
        for coarse, fine in [(c, f) for c in range(0x14, 0x0F, -1) for f in range(0x1F, -1, -1)] + [
                (c, f) for c in range(0x10, 0x1A) for f in range(0x20)]:
            bench.write(CRTH, coarse)
            bench.write(CRTL, fine)
            cycles = 1 + (coarse * fine) % 200
            bench.idle(cycles)
            hz = 4 * (4_000_000 - 260_000 * (coarse - 0x14) - 17_000 * (fine - 0x10))
            now += cycles * 10**12 // hz
            counted += cycles
            self.assertEqual(bench.time_ps, now)
            self.assertEqual(bench.read("TBTC") >> 7, counted >= 65536, counted)
        self.assertLess(20000, counted)
        if counted < 65536:
            self.goes_up(bench, 65536 - counted)

    def test_a_trim_during_the_wait_for_the_pll(self):
        # 1,000 of the 4,096 cycles go by at 16 MHz, the rest at 4 times 3.74 MHz.
        bench = Bench()
        bench.write("SYCC", MAIN_CR | BY_1)
        bench.write("PLLC", 0xE0)
        bench.idle(250)
        bench.write(CRTH, 0x15)
        bench.idle(3096 // 4 - 1)
        self.assertEqual(bench.read("PLLC"), 0xE0)
        bench.idle(1)
        self.assertEqual(bench.read("PLLC"), 0xF0)
        self.assertEqual(bench.time_ps, START + 62_500_000 + 774 * 10**12 // 3_740_000)

    def test_what_is_refused(self):
        bench = Bench()
        bench.write("CRTDA", 0xF0)
        self.refused(bench, "CRTDA", 0x11, "unbuilt-mode", 0x11)
        self.refused(bench, "CRTDA", 0x00, "unbuilt-mode", 0x1F)
        # The slowest is 4,000 - 11 * 260 - 15 * 17 = 885 kHz, so all is allowed as it is...
        for register in (CRTH, CRTL):
            for value in range(0x100):
                bench.write(register, value)
                self.assertEqual(bench.read(register), value & 0x1F)
        # ...but not with another start: 4,000 - 16 * 260 is below 0, 4,000 - 15 * 260 is 100.
        bench = Bench(image={0xFFBC: b"\x00\x00"})
        bench.write(CRTH, 0x0F)
        self.refused(bench, CRTH, 0x10, "unbuilt-mode", 0x10)
        self.refused(bench, CRTL, 0x01, "unbuilt-mode", 0x01)

    def test_other_steps(self):
        bench = Bench(coarse_step_hz=220_000, fine_step_hz=20_000)
        bench.write(CRTH, 0x15)
        bench.write(CRTL, 0x0F)
        bench.idle(1)
        self.assertEqual(bench.time_ps, START + 16 * 10**12 // 3_800_000)
        for bad in ({"crystal_hz": 0}, {"crystal_hz": 999_999}, {"coarse_step_hz": -1}):
            with self.assertRaises(ValueError):
                Machine(**bad)


class TimeBaseTest(ClockCase):
    def test_intervals(self):
        # p. 97: the codes aren't in order, and count cycles of the source clock.
        for code, power in INTERVALS.items():
            for divider, by in ((BY_1, 1), (BY_16, 16)):
                bench = Bench()
                bench.write("SYCC", MAIN_CR | divider)
                bench.idle(5)
                bench.write("TBTC", code << 1 | 1)
                self.assertEqual(bench.read("TBTC"), code << 1)
                self.goes_up(bench, 2**power // by)
                bench.write("TBTC", code << 1)
                self.goes_up(bench, 2**power // by)

    def test_with_the_pll_and_the_crystal(self):
        # At 16 MHz an interval is half of the last column's, which is for 8 MHz.
        bench = pll_bench()
        bench.write("TBTC", 0b0001 << 1 | 1)
        now = bench.time_ps
        self.goes_up(bench, 4096)
        self.assertEqual(bench.time_ps - now, 256 * US)
        # And with 4 MHz on the pins it is 2.048 ms: the first column.
        bench = crystal_bench()
        bench.write("SYCC", MAIN | BY_1)
        bench.idle(ms=5)
        bench.write("TBTC", 0b0001 << 1 | 1)
        now = bench.time_ps
        self.goes_up(bench, 4096)
        self.assertEqual(bench.time_ps - now, 2_048 * US)

    def test_it_starts_when_the_waits_are_over(self):
        # p. 93: it doesn't count during them. 512 source cycles are 32 of the machine clock, and
        # the reset itself took 7 of them.
        for cause in ("power-on", "pin"):
            bench = Bench()
            bench.idle(1234)
            bench.reset(cause)
            bench.write("TBTC", 0b0100 << 1)
            self.goes_up(bench, 32 - 7)

    def test_flag_and_request(self):
        # p. 91 and 96
        bench = Bench()
        bench.write("SYCC", MAIN_CR | BY_1)
        bench.write("TBTC", 0b0100 << 1 | 1)
        self.goes_up(bench, 512)
        self.assertEqual((bench.read("TBTC", rmw=True), bench.requests), (0x88, set()))
        bench.write("TBTC", 0xE8)  # a 1 leaves the flag alone, and bit 5 isn't there
        self.assertEqual((bench.read("TBTC"), bench.requests), (0xC8, {19}))
        bench.write("TBTC", 0x88)
        self.assertEqual(bench.requests, set())
        bench.write("TBTC", 0x48)
        self.assertEqual((bench.read("TBTC"), bench.read("TBTC", rmw=True), bench.requests),
                         (0x48, 0xC8, set()))
        self.goes_up(bench, 512)
        self.assertEqual(bench.requests, {19})

    def test_clearing_it_at_the_same_moment(self):
        # p. 91: then the flag stays down. A write of 0 to the flag alone comes before the edge.
        for value, flag in ((0x09, 0), (0x08, 0x80)):
            bench = Bench()
            bench.write("SYCC", MAIN_CR | BY_1)
            bench.write("TBTC", 0x09)
            bench.idle(508)
            bench.write("TBTC", value, cycles=4)
            self.assertEqual(bench.read("TBTC"), 0x08 | flag)

    def test_another_clock_while_the_flag_is_up(self):
        # The edge that has raised it is over. The next one is 512 source cycles after that.
        bench = Bench()
        bench.write("SYCC", MAIN_CR | BY_1)
        bench.write("TBTC", 0x49)
        bench.idle(612)
        bench.write("SYCC", MAIN_CR | BY_4)
        self.assertEqual((bench.read("TBTC"), bench.requests), (0xC8, {19}))
        bench.write("TBTC", 0x48)
        self.goes_up(bench, 412 // 4)

    def test_a_read_in_which_the_clock_changes(self):
        # Assumption 16: the timer gets its new clock while an instruction reads its register.
        for ahead, marked in ((5, 1), (4, 1), (6, 0)):
            bench = Bench()
            bench.write("SYCC", MAIN_CR | BY_1)
            bench.write("PLLC", 0x60)
            bench.write("SYCC", PLL | BY_1)
            bench.idle(1024 - ahead)
            before = bench.machine.assumed.get(16, 0)
            bench.read("TBTC", cycles=5)
            self.assertEqual(bench.machine.assumed.get(16, 0) - before, marked, ahead)

    def test_another_interval_while_it_counts(self):
        # The edges of the new one, counted from the last clear: 300 + 212, then 512 + 512.
        bench = Bench()
        bench.write("SYCC", MAIN_CR | BY_1)
        bench.write("TBTC", 0b0001 << 1 | 1)
        bench.idle(300)
        bench.write("TBTC", 0b0100 << 1)
        self.goes_up(bench, 212)
        bench.write("TBTC", 0b0000 << 1)
        self.goes_up(bench, 512)

    def test_an_edge_inside_the_instruction_that_changes_the_clock(self):
        # Edge 1 of 2^9 is at cycle 32 of the first clock. The write ends at cycle `end`.
        for length in (1, 4, 7):
            for end in range(7 + length, 40):
                bench = Bench()
                bench.write("TBTC", 0b0100 << 1)
                idle(bench, end - 7 - length)
                bench.write("SYCC", MAIN_CR | BY_4, cycles=length)
                self.assertEqual(bench.time_ps, AWAKE + end * 4 * US)
                self.assertEqual(bench.read("TBTC") >> 7, end >= 32, (length, end))
                if end < 32:
                    self.goes_up(bench, (512 - 16 * end) // 4)
                else:
                    bench.write("TBTC", 0b0100 << 1)
                    self.goes_up(bench, (1024 - 16 * end) // 4)

    def test_an_edge_around_the_end_of_a_wait(self):
        # The PLL is ready after 1,024 cycles of the main CR clock, in a write of 5 cycles that
        # ends up to 4 of them later: the new clock begins at its end. The edge comes `ahead`
        # source cycles after the PLL was asked for.
        for late in range(5):
            for ahead in range(1020, 1034):
                bench = Bench()
                bench.write("PLLC", 0x60)
                bench.write("SYCC", MAIN_CR | BY_1)
                bench.write("TBTC", 0b0001 << 1 | 1)
                bench.idle(4096 - ahead)
                bench.write("SYCC", PLL | BY_1)
                now = bench.time_ps
                bench.idle(1024 + late - 5)
                bench.write("ILR0", 0xFF, cycles=5)
                end = 1024 + late
                self.assertEqual(bench.time_ps, now + end * 250_000)
                self.assertEqual(bench.read("TBTC") >> 7, ahead <= end, (late, ahead))
                if ahead > end:
                    self.goes_up(bench, ahead - end)
                    self.assertEqual(bench.time_ps, now + end * 250_000 + (ahead - end) * 62_500)


class WholeProgramTest(unittest.TestCase):
    SOURCE = """
        MOVW A,#0x0480          ; 3 cycles
        MOVW SP,A               ; 1
        SETI                    ; 1
        MOV 0x06,#0x60          ; 4: PLL times 4
        MOV 0x07,#0x1c          ; 4: selected, and no divider
wait:   BBC 0x06:4,wait         ; 5
        MOV A,#0x13             ; 2
        MOV 0x0fe4,A            ; 4: one step faster
        MOV 0x0a,#0x42          ; 4: interrupt every 2^12 source cycles
        MOV 0x7d,#0x3f          ; 4: request 19 has level 0
        MOV 0x0e,#0x01          ; 4: normal standby
        MOV 0x08,#0x40          ; 4: sleep
        NOP
"""

    def test_the_time_of_an_interrupt(self):
        # 604 µs     the reset is over. The time-base timer has counted 7 * 16 = 112.
        # + 52 µs    13 cycles of 4 µs: SYCC is written at 656 µs. 112 + 208 = 320.
        # + 256 µs   the PLL's wait. The loop takes 5 cycles of 250 ns, so 1.25 µs: pass 205 goes
        #            from 255 to 256.25 µs and has the end of the wait in it: 912.25 µs. 1,025
        #            source cycles have passed, 1,345 in all.
        # + 11       cycles of 62.5 ns: the loop's last pass, and the write to CRTH.
        #            912.9375 µs, 1,356.
        # From there on 4 * 4.26 = 17.04 MHz. The flag is due at 4,096, 2,740 cycles later:
        # 160,798,122.07 ps. That ends a cycle, so the program wakes, and the entry takes 9.
        changed = 912_937_500
        self.assertEqual(2740 * 10**12 // 17_040_000, 160_798_122)
        m = Machine(image=program(self.SOURCE))
        m.run_until(pc=0xA000)
        self.assertEqual(m.time_ps, changed + 2749 * 10**12 // 17_040_000)
        self.assertEqual(m.cycles_asleep, 2740 - 16)
        self.assertEqual(m.cycles, 7 + 13 + 205 * 5 + 11 + 16 + 9)
        # The same without a sleep, and with an entry in the log at the flag's own time.
        bench = Bench(image=program(self.SOURCE))
        bench.machine.run_until(pc=0x9000 + 19)
        bench.write("TBTC", 0x42)
        self.assertEqual(bench.time_ps, changed)
        bench.run_to(changed + 160_798_122 - 1)
        self.assertEqual((bench.time_ps, bench.requests), (changed + 160_798_122, {19}))

    def test_a_restored_machine_runs_the_same(self):
        straight = Machine(image=program(self.SOURCE))
        for instructions in range(0, 218):
            m = Machine(image=program(self.SOURCE))
            if instructions:
                m.run(max_instructions=instructions)
            other = Machine(image=program(self.SOURCE), seed=9)
            other.restore(m.snapshot())
            m.run_until(pc=0xA000)
            other.run_until(pc=0xA000)
            self.assertTrue(state(other) == state(m))
            if not instructions:
                straight.run_until(pc=0xA000)
            self.assertEqual((m.time_ps, m.cycles, m.assumed),
                             (straight.time_ps, straight.cycles, straight.assumed))


class Model:
    """Time over changes of the main CR clock, its PLL, trim and divider, with fractions."""

    def __init__(self):
        self.now = START  # whole picoseconds, where the present clock began
        self.cycles = 0  # since then
        self.counted = 112  # by the time-base timer
        self.divider, self.pll, self.hz = 16, False, 4_000_000
        self.left = None  # PLL cycles still to wait for

    @property
    def source(self):
        return self.hz * (4 if self.pll else 1)

    @property
    def time(self):
        return self.now + self.cycles * self.divider * 10**12 // self.source

    def passes(self, cycles):
        """Lets cycles pass, as one instruction, and returns the time-base timer's counts."""
        before, start = self.counted, self.time
        self.cycles += cycles
        self.counted += cycles * self.divider
        if self.left is not None:
            self.left -= Fraction((self.time - start) * 4 * self.hz, 10**12)
            # Ready at a time that is rounded down to a picosecond
            if self.left * 10**12 < 4 * self.hz:
                self.left = None
                self.change(pll=True)
        return before, self.counted

    def change(self, **new):
        now = self.time
        for name, value in new.items():
            setattr(self, name, value)
        self.now, self.cycles = now, 0


class RandomTest(unittest.TestCase):
    def test_time_is_the_sum_of_its_parts(self):
        for seed in range(60):
            dice = random.Random(seed)
            bench, model = Bench(), Model()
            coarse, fine, wanted = 0x14, 0x10, MAIN_CR
            bench.write("PLLC", 0x60)
            bench.write("TBTC", 0b0100 << 1)
            flag = False
            for step in range(120):
                length = dice.randrange(1, 18)
                kind = dice.choice(("idle", "trim", "trim", "divider", "mode", "flag"))
                if kind == "idle":
                    length = dice.randrange(1, 400)
                    bench.idle(length)
                elif kind == "trim":
                    register = dice.choice((CRTH, CRTL))
                    value = dice.randrange(0x20)
                    bench.write(register, value, cycles=length)
                elif kind == "flag":
                    bench.write("TBTC", 0b0100 << 1, cycles=length)
                else:
                    divider = dice.randrange(4)
                    if kind == "mode" and model.left is None:
                        wanted = dice.choice((MAIN_CR, PLL))
                    bench.write("SYCC", wanted | divider, cycles=length)

                before, after = model.passes(length) if kind != "idle" else (0, 0)
                if kind == "idle":
                    before = model.counted
                    for _ in range(length):  # a bench has a step for each event at most
                        after = model.passes(1)[1]
                if kind == "flag":
                    flag = after % 512 == 0  # one at the very end comes after the write
                else:
                    flag |= after // 512 != before // 512
                if kind == "trim":
                    if register == CRTH:
                        coarse = value
                    else:
                        fine = value
                    hz = 4_000_000 + 260_000 * (0x14 - coarse) + 17_000 * (0x10 - fine)
                    if hz != model.hz:
                        model.change(hz=hz)
                elif kind in ("divider", "mode"):
                    if model.divider != (1, 4, 8, 16)[divider]:
                        model.change(divider=(1, 4, 8, 16)[divider])
                    if wanted == PLL and not model.pll and model.left is None:
                        model.left = Fraction(4096)
                    elif wanted == MAIN_CR and model.pll:
                        model.change(pll=False)
                where = seed, step, kind
                self.assertEqual(bench.time_ps, model.time, where)
                self.assertEqual(bench.read("SYCC") >> 5, 7 if model.pll else 6, where)
                self.assertEqual(bench.read("TBTC") >> 7, flag, where)

    def test_the_sub_cr_clock_isnt_moved_by_any_of_it(self):
        for seed in range(20):
            dice = random.Random(seed)
            bench = Bench()
            bench.write("WDTC", CSP | FEED)
            while bench.machine.reset_ps == 0:
                bench.write(dice.choice((CRTH, CRTL)), dice.randrange(0x20), cycles=4)
                bench.write("SYCC", dice.choice((PLL, MAIN_CR)) | dice.randrange(4), cycles=4)
                bench.idle(dice.randrange(1, 40000), allow="reset")
            self.assertEqual(bench.machine.reset_ps, AWAKE + 2 * 655_360 * US)


class WatchdogTest(ClockCase):
    def reset_of(self, bench, until):
        """When the watchdog resets the chip, by the time given."""
        with self.assertRaises(StopError) as caught:
            bench.run_to(until)
        self.assertEqual((caught.exception.stop.reason, caught.exception.stop.detail), ("reset", 2))
        return bench.machine.reset_ps

    def test_between_one_period_and_two(self):
        # p. 100-104. The clock that it counts runs free, from the end of the waits. If the last
        # clear came just before an edge, that one counts; just after it, the next.
        cases = [({"sub_cr_hz": hz}, CSP, Fraction(65536 * SECOND, hz))
                 for hz in (50_000, 100_000, 150_000)]
        cases += [({}, 0x00, Fraction(2**20 * SECOND, 4_000_000)),
                  ({}, 0x40, Fraction(2**19 * SECOND, 4_000_000)),
                  ({"main_cr_hz": 3_920_000}, 0x00, Fraction(2**20 * SECOND, 3_920_000))]
        for settings, select, period in cases:
            bench = Bench(**settings)
            waited = bench.time_ps - 112 * SECOND // settings.get("main_cr_hz", 4_000_000)
            bench.write("WDTC", select | FEED)
            self.assertEqual(bench.read("WDTC"), select)
            start = bench.machine.snapshot()

            def edge(n):
                return waited + n * period.numerator // period.denominator

            # Never cleared: the second edge.
            self.assertEqual(self.reset_of(bench, edge(3)), edge(2))
            for when, second in ((edge(1) - 8 * US, 2), (edge(1) + 8 * US, 3)):
                bench.machine.restore(start)
                bench.run_to(when)
                fed = bench.time_ps
                bench.write("WDTC", FEED | select)
                at = self.reset_of(bench, edge(4))
                self.assertEqual(at, edge(second))
                self.assertLess(abs(at - fed - period * (second - 1)), 16 * US)
        # The ends of the table on p. 100: 437 ms and 2.62 s.
        self.assertEqual(65536 * SECOND // 150_000 // MS, 436)
        self.assertEqual(2 * 65536 * SECOND // 50_000 // MS, 2621)

    def test_a_write_and_an_edge_at_the_same_moment(self):
        # The write comes first, so the edge counts: cleared at edge 1, reset at edge 2. A
        # clear that ends a cycle later has to wait for edge 3.
        for late, second in ((0, 2), (1, 3)):
            bench = Bench()
            bench.write("WDTC", FEED)
            bench.idle(65536 - 7 - 4 + late)
            bench.write("WDTC", FEED, cycles=4)
            self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + second * 262_144 * US)
            # The same at edge 2: too late by one cycle, though the feeding instruction had begun.
            bench = Bench()
            bench.write("WDTC", FEED)
            bench.idle(2 * 65536 - 7 - 4 + late)
            bench.write("WDTC", FEED, cycles=4, allow="reset")
            self.assertEqual(bench.machine.reset_ps, late * (AWAKE + 2 * 262_144 * US))

    def test_only_0101_starts_or_feeds_it(self):
        # p. 105-109. Before that a write selects the clock, and afterwards it changes nothing.
        bench = Bench()
        for value in range(0x100):
            if value & 0x0F != FEED and value & 0xA0 != 0x80:
                bench.write("WDTC", value)
                self.assertEqual(bench.read("WDTC"), value & 0xE0)
        bench.idle(ms=2000)
        self.assertEqual(bench.machine.reset_ps, 0)
        bench.write("WDTC", 0x40 | FEED)
        bench.idle(ms=100)
        for value in range(0x100):
            if value & 0x0F != FEED:
                bench.write("WDTC", value)
        self.assertEqual(bench.read("WDTC"), 0x40)
        reset = self.reset_of(bench, bench.time_ps + 200 * MS)
        # 2,000 ms after 604 µs is between edges 15 and 16 of 131.072 ms.
        self.assertEqual(reset, AWAKE + 17 * 131_072 * US)

    def test_the_clock_selected_first(self):
        # p. 105 has it as a step of its own, and p. 107 has all bits written together: the
        # write that starts the watchdog counts.
        for first, second, period in ((0x40, 0x40, 131_072), (0x40, 0x00, 262_144),
                                      (0xE0, 0x40, 131_072), (0x00, CSP, 655_360)):
            bench = Bench()
            bench.write("WDTC", first)
            self.assertEqual(bench.read("WDTC"), first)
            bench.write("WDTC", second | FEED)
            self.assertEqual(bench.read("WDTC"), second)
            self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + 2 * period * US)

    def test_what_is_refused(self):
        bench = Bench()
        for select in (0x80, 0xC0):
            for key in range(0x10):
                self.refused(bench, "WDTC", select | key, "unbuilt-mode", 0x80)
        with self.assertRaises(StopError) as caught:
            bench.read("WDTC", rmw=True)
        self.assertEqual(caught.exception.stop.reason, "reserved-setting")
        bench.write("WDTC", 0xA0 | FEED)
        self.assertEqual(bench.read("WDTC"), 0xA0)
        self.refused(bench, "WDTC", 0x20 | FEED, "reserved-setting", 0x80)
        self.refused(bench, "WDTC", FEED, "reserved-setting", 0xA0)
        bench.write("WDTC", 0xA0 | FEED)

    def test_clearing_the_time_base_timer(self):
        # p. 98 and 103: that clears the watchdog and its clock, so there are two whole periods
        # from there, although edge 1 was behind it.
        bench = Bench()
        bench.write("WDTC", FEED)
        bench.idle(ms=300)
        bench.write("TBTC", 0x01)
        cleared = bench.time_ps
        self.assertEqual(self.reset_of(bench, 2 * SECOND), cleared + 2 * 262_144 * US)
        # On the sub-CR clock nothing changes.
        bench = Bench()
        bench.write("WDTC", CSP | FEED)
        bench.idle(ms=700)
        bench.write("TBTC", 0x01)
        self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + 2 * 655_360 * US)

    def test_on_a_faster_clock(self):
        # Half of the first period at 4 MHz, everything else at 16.
        bench = Bench()
        bench.write("PLLC", 0xE0)
        bench.write("WDTC", FEED)
        bench.idle(32768 - 7)
        bench.write("SYCC", PLL | BY_1)
        self.assertEqual(self.reset_of(bench, SECOND),
                         AWAKE + 131_072 * US + 3 * 2**19 * 62_500)

    def test_in_sub_cr_mode(self):
        # p. 109: one on the time-base timer stands still there, and one on the sub-CR doesn't.
        for select in (0, CSP):
            bench = Bench()
            bench.write("WDTC", select | FEED)
            bench.idle(ms=300)  # the first edge of the time-base timer is behind it
            bench.write("SYCC", SUB_CR | BY_1)
            if select:
                self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + 2 * 655_360 * US)
            else:
                bench.idle(ms=5000)
                bench.write("SYCC", MAIN_CR | BY_1)
                bench.idle(20)  # 256 µs are 12.8 cycles of 20 µs; the others are short ones
                ready = bench.time_ps - 7 * 250_000
                self.assertEqual(self.reset_of(bench, 6 * SECOND), ready + 2 * 262_144 * US)

    def test_the_sub_cr_clock_is_switched_off(self):
        bench = Bench()
        bench.write("WDTC", CSP | FEED)
        bench.idle(ms=700)
        bench.write("SYCC2", 0x01)
        bench.idle(ms=5000)
        bench.write("SYCC2", 0x03)
        ready = bench.time_ps + 320 * US
        self.assertEqual(self.reset_of(bench, ready + 2 * SECOND), ready + 2 * 655_360 * US)
        self.assertIn(23, bench.machine.assumed)

    def test_by_hardware(self):
        # p. 103 and 588. FF FF starts one too, if the image has these bytes.
        for id_, started in ((b"\xa5\x96", False), (b"\xa5\x97", True), (b"\xff\xff", True),
                             (b"\x12\x96", True), (b"\xa5\x12", True)):
            bench = Bench(image={0xFFBE: id_})
            self.assertEqual(bench.read("WDTC"), 0x30 if started else 0)
            self.assertEqual((bench.read("WDTH"), bench.read("WDTL")), tuple(id_))
            if started:
                bench.write("WDTC", 0xC0 | FEED)  # its clock is fixed
                bench.write("WDTC", 0x8F)
                self.assertEqual(bench.read("WDTC"), 0x30)
                self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + 2 * 655_360 * US)
                # It starts again by itself. After its first edge only the right key feeds it.
                again = bench.time_ps - 28 * US
                bench.idle(ms=700)
                start = bench.machine.snapshot()
                for value in range(0x100):
                    if value & 0x0F != FEED:
                        bench.write("WDTC", value)
                self.assertEqual(bench.read("WDTC"), 0x30)
                self.assertEqual(self.reset_of(bench, again + 2 * SECOND),
                                 again + 2 * 655_360 * US)
                bench.machine.restore(start)
                bench.write("WDTC", FEED)
                self.assertEqual(self.reset_of(bench, again + 2 * SECOND),
                                 again + 3 * 655_360 * US)
            else:
                bench.idle(ms=3000)

    def test_an_image_with_one_of_the_two_bytes(self):
        # The other is FF, as in erased flash, so the two aren't A5 96.
        for image, found in (({0xFFBE: b"\xa5"}, (0xA5, 0xFF)), ({0xFFBF: b"\x96"}, (0xFF, 0x96))):
            bench = Bench(image=image)
            self.assertEqual((bench.read("WDTH"), bench.read("WDTL")), found)
            self.assertEqual(bench.read("WDTC"), 0x30)
            self.assertEqual(self.reset_of(bench, 2 * SECOND), AWAKE + 2 * 655_360 * US)

    def test_an_image_without_the_two_bytes(self):
        bench = Bench()
        bench.idle(ms=3000)
        self.assertEqual((bench.read("WDTC"), bench.read("WDTH")), (0, 0xFF))
        self.assertIn("no hardware watchdog, as the image has no bytes at ffbe and ffbf",
                      bench.machine.report().settings)
        for id_, line in ((b"\xa5\x96", "watchdog started by software (a596 at ffbe)"),
                          (b"\xa5\x97",
                           "watchdog started by hardware, not in sleep (a597 at ffbe)"),
                          (b"\xff\xff", "watchdog started by hardware (ffff at ffbe)")):
            bench.machine.load({0xFFBE: id_})
            self.assertIn(line, bench.machine.report().settings)
        bench.reset("pin")
        self.assertEqual(bench.read("WDTC"), 0x30)


class SleepTest(unittest.TestCase):
    def test_how_long_it_takes_to_wake(self):
        # p. 36 and 46: 10 cycles of the source clock, 150 µs and 6 of the machine clock, unless
        # the flash stays awake or the program is in RAM.
        for standby, where, extra in ((0, "flash", 150_000_000 + 16 * 250_000), (1, "flash", 0),
                                      (0, "ram", 0)):
            code = 0x9100 if where == "flash" else 0x0100
            m = Machine(image=program(f"""
        MOV 0x07,#0x18          ; no divider
        MOV 0x7d,#0x3f
        MOV 0x0e,#{standby}
        MOV 0x0a,#0x43          ; the count starts at the end of this
        JMP {code}
        .org 0x9100
        MOV 0x08,#0x40
        NOP
"""))
            if where == "ram":
                m.ram[0x0100:0x0104] = m.ram.peek(0x9100, 4)
            m.run(max_instructions=4)
            cleared = m.time_ps
            m.run(max_instructions=3)
            self.assertEqual(m.time_ps, cleared + 1024 * US + extra + 250_000, (standby, where))
            self.assertEqual((m.reg.pc, m.assumed[24]), (code + 4, 1))

    def test_a_request_keeps_it_awake(self):
        # p. 42, whatever I is; and a request of level 3 doesn't.
        for level, asleep in ((0x3F, 0), (0xFF, 1)):
            m = Machine(image=program(f"""
        MOV 0x7d,#{level}
        MOV 0x0a,#0x48          ; 2^9 cycles from the reset on: 32 machine cycles
        MOV 0x90,#0             ; 7 + 4 * 7 is after that
        MOV 0x90,#0
        MOV 0x90,#0
        MOV 0x90,#0
        MOV 0x90,#0
        MOV 0x08,#0x40
        NOP
"""))
            m.run(max_instructions=8)
            stop = m.run(max_instructions=1, max_ms=1)
            self.assertEqual(stop.reason, "time" if asleep else "instruction-limit")
            self.assertEqual(m.cycles_asleep > 0, asleep)

    def test_a_refused_step_doesnt_sleep(self):
        # A push writes the byte at the higher address first: SLP to STBC, and then the subclock
        # to SYCC, which is refused.
        m = Machine(image=program("MOVW SP,#0x0009\nMOVW A,#0x0040\nPUSHW A\nNOP"))
        for _ in range(2):  # asleep, it would do nothing the second time
            stop = m.run(max_instructions=3, max_ms=1)
            self.assertEqual((stop.reason, stop.register, stop.pc),
                             ("unbuilt-mode", "SYCC", 0x9006))
        self.assertEqual(m.cycles_asleep, 0)

    def test_a_watchdog_and_a_sleep(self):
        # p. 103. The program sleeps for 2^23 cycles, 2.1 s, longer than any watchdog waits.
        source = """
        MOV 0x07,#0x18
        MOV 0x7d,#0x3f
        MOV 0x0e,#1
        MOV 0x0c,#{watchdog}
        MOV 0x0a,#0x5d
        MOV 0x08,#0x40
awake:  JMP awake
"""
        for watchdog, id_, period, survives in (
                (0x05, None, 262_144 * US, True),
                (0x25, b"\xa5\x96", 655_360 * US, True),
                (0x05, b"\xa5\x97", 655_360 * US, True),
                (0x05, b"\xff\xff", 655_360 * US, False)):
            m = Machine(image=program(source.format(watchdog=watchdog)))
            if id_:
                m.load({0xFFBE: id_})
                m.reset()
            ready = m.time_ps - 28 * US
            m.run(max_instructions=5)
            cleared = m.time_ps
            stop = m.run(max_ms=5000)
            self.assertEqual((stop.reason, stop.detail), ("reset", 2))
            if not survives:
                self.assertEqual(m.reset_ps, ready + 2 * period)
                continue
            woke = cleared + 2**23 * 250_000
            # It counts from 0 when the program wakes; its clock has run on.
            if period == 262_144 * US:
                self.assertEqual(m.reset_ps, woke + 2 * period)
            else:
                edges = (woke - ready) // period
                self.assertEqual(m.reset_ps, ready + (edges + 2) * period)

    def test_a_watchdog_that_runs_through_a_sleep(self):
        # Its first edge comes in the sleep of 2^22 cycles, 1.05 s, and the second after it, p. 103.
        m = Machine(image=program("""
        MOV 0x07,#0x18
        MOV 0x7d,#0x3f
        MOV 0x0e,#1
        MOV 0x0a,#0x5b
        MOV 0x08,#0x40
awake:  JMP awake
"""))
        m.load({0xFFBE: b"\xff\xff"})
        m.reset()
        ready = m.time_ps - 28 * US
        m.run(max_instructions=6)
        self.assertLess(2**22 * 250_000, m.time_ps - ready)
        self.assertEqual(m.run(max_ms=5000).reason, "reset")
        self.assertEqual(m.reset_ps, ready + 2 * 655_360 * US)

    def test_stbc(self):
        # p. 32-33: SRST goes before STP, TMD and SLP. Only SPL can be read.
        for value in range(0x100):
            bench = Bench()
            if value & 0x10:
                with self.assertRaises(StopError) as caught:
                    bench.write("STBC", value)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.detail, bench.read("STBC")), ("reset", 3, 0))
            elif value & 0x88:
                with self.assertRaises(StopError) as caught:
                    bench.write("STBC", value)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.detail), ("unbuilt-mode", value & 0x88))
            else:
                bench.write("STBC", value)
                self.assertEqual(bench.read("STBC"), value & 0x20)
        bench = Bench()
        bench.write("SYCC", PLL | BY_1)
        with self.assertRaises(StopError) as caught:
            bench.write("STBC", 0x40)
        self.assertEqual(caught.exception.stop.reason, "reserved-setting")
        bench.write("STBC2", 0xFF)
        self.assertEqual(bench.read("STBC2"), 1)


class ResetSourceTest(unittest.TestCase):
    def test_each_cause(self):
        # p. 69. Two bits are left open after a power-on.
        found = {Bench(seed=seed).read("RSRR") for seed in range(40)}
        self.assertEqual(found, {0x06, 0x0E, 0x16, 0x1E})

        bench = Bench()
        bench.read("RSRR")
        self.assertEqual(bench.read("RSRR"), 0)  # reading clears it
        bench.reset("pin")
        self.assertEqual(bench.read("RSRR"), 0x12)
        bench.write("STBC", 0x10, allow="reset")
        self.assertEqual(bench.read("RSRR"), 0x01)
        bench.write("WDTC", FEED)
        bench.idle(ms=600, allow="reset")
        self.assertEqual(bench.read("RSRR"), 0x0A)
        # They add up until somebody looks, and a power-on clears only SWR.
        bench.reset("pin")
        bench.write("STBC", 0x10, allow="reset")
        self.assertEqual(bench.read("RSRR"), 0x13)
        bench.write("STBC", 0x10, allow="reset")
        bench.reset("power-on")
        self.assertEqual(bench.read("RSRR") & 0x07, 0x06)
        # Any write clears it too.
        bench.reset("pin")
        bench.write("RSRR", 0xFF)
        self.assertEqual(bench.read("RSRR"), 0)

    def test_a_program_that_resets_itself(self):
        m = Machine(image=program("MOV 0x08,#0x10\nNOP"))
        stop = m.run(max_cycles=100)
        self.assertEqual((stop.reason, stop.detail, m.reg.pc), ("reset", 3, 0x9000))
        self.assertEqual(m.reset_ps, START + 16 * US)
        self.assertEqual(m.time_ps, START + (16 + 256 + 28) * US)


class AssumptionTest(unittest.TestCase):
    def test_when_they_are_marked(self):
        def marks(*accesses, **settings):
            bench = Bench(**settings)
            before = bench.machine.assumed
            for register, value in accesses:
                if register:
                    bench.write(register, value)
                else:
                    bench.idle(ms=value)
            return {number for number, count in bench.machine.assumed.items()
                    if 17 <= number and count != before.get(number, 0)}

        self.assertEqual(marks(("SYCC", MAIN_CR | BY_16), ("PLLC", 0x80), ("TBTC", 0xFF),
                               ("WDTC", FEED), (CRTH, 0x14), ("STBC2", 1)), set())
        self.assertEqual(marks(("SYCC", MAIN_CR | BY_1)), {17})
        self.assertEqual(marks(("WDTC", CSP | FEED)), {19})
        self.assertEqual(marks(("SYCC", PLL | BY_16), (None, 1)), {17, 20})
        self.assertEqual(marks(("SYCC", SUB_CR | BY_16)), {17})
        self.assertEqual(marks(("SYSC", CRYSTAL), ("SYCC2", 0x07), crystal_hz=4_000_000), {21})
        self.assertEqual(marks((CRTL, 0x11)), {17, 22})
        self.assertEqual(marks(("SYCC2", 0x01)), set())
        self.assertEqual(marks(("WDTC", CSP | FEED), ("SYCC2", 0x01)), {19, 23})
        self.assertEqual(marks(("STBC", 0x40)), {24})
        hardware = Machine(image={0xFFBE: b"\xa5\x97"})
        self.assertEqual(hardware.assumed.get(19), 1)


class AllValuesTest(ClockCase):
    """What each value of each register does right after a reset: it is there, or it stops."""

    def expected(self, name, value, crystal):
        """What a read gives after the write, or the reason and the bits of a refusal."""
        if name == "SYCC":
            mode = value >> 2 & 7
            if mode == 0:
                return "unbuilt-mode", 0x1C
            if mode in (1, 3, 5):
                return "reserved-setting", value & 0x1C
            if mode == 2 and not crystal:
                return "unbuilt-mode", 0x08
            return (4 if mode == 4 else 6) << 5 | value & 0x1F  # only that one is ready
        if name == "SYCC2":
            stops = value & (0x08 if crystal else 0x0C)
            if stops:
                return "unbuilt-mode", stops
            return 0x11 | value & 0x04 | (0x22 if value & 2 else 0)
        if name == "WDTC":
            return ("unbuilt-mode", 0x80) if value & 0xA0 == 0x80 else value & 0xE0
        if name == "CRTDA":
            changed = value & 0x1F
            return 0x10 if changed == 0x10 else ("unbuilt-mode", changed or 0x1F)
        return {
            "WATR": value, "PLLC": value & 0xE0, "STBC2": value & 1, "RSRR": 0,
            "TBTC": value & 0x5E, "CRTH": value & 0x1F, "CRTL": value & 0x1F,
            "WDTH": 0xFF, "WDTL": 0xFF,
        }[name]

    def test_them(self):
        names = ("SYCC", "SYCC2", "WDTC", "CRTDA", "WATR", "PLLC", "STBC2", "RSRR", "TBTC",
                 "CRTH", "CRTL", "WDTH", "WDTL")  # STBC has a test of its own
        for crystal in (None, 8_000_000):
            bench = Bench(crystal_hz=crystal)
            start = bench.machine.snapshot()
            for name in names:
                for value in range(0x100):
                    bench.machine.restore(start)
                    expected = self.expected(name, value, crystal)
                    with self.subTest(name, value=f"{value:02x}", crystal=crystal):
                        if isinstance(expected, tuple):
                            self.refused(bench, name, value, *expected)
                        else:
                            bench.write(name, value)
                            self.assertEqual(bench.read(name), expected)


if __name__ == "__main__":
    unittest.main()
