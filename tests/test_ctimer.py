"""The composite timers of the MB95630H series as interval timers.

The numbers are worked out here from the pages of MN702-00009, not taken from the emulator.
After a power-on a cycle takes 4 µs, and the prescaler has counted the 7 cycles of the reset.
`Model` is a second timer, made in another way: it counts one by one and keeps no edges.
"""

import itertools
import random
import unittest
from fractions import Fraction

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

US = 1_000_000  # in picoseconds
CYCLE = 4 * US

STA, HO, IE, IR, IF, SO, OE = 0x80, 0x40, 0x20, 0x10, 0x04, 0x02, 0x01  # T00CR1, p. 163
IFE = 0x80  # T00CR0, p. 160
ONE_SHOT, CONTINUOUS, FREE_RUN = 0, 1, 2  # p. 162
BY = {0: 1, 1: 2, 2: 4, 3: 8, 4: 16, 5: 32}  # C2 to C0: cycles of the machine clock, p. 161
TIMEBASE = 6
MOD = 0x10  # TMCR0, p. 168
TO0, TO1 = 0x40, 0x80

# SYCC: the mode and the divider. The PLL is ready where these are used.
MAIN_CR, PLL, SUB_CR = 6 << 2, 7 << 2, 4 << 2
DIVIDERS = (1, 4, 8, 16)

# By channel: the names of its registers, the requests and pins of its two timers
CHANNELS = (
    ({"CR0": ("T00CR0", "T01CR0"), "CR1": ("T00CR1", "T01CR1"), "DR": ("T00DR", "T01DR"),
      "TMCR": "TMCR0"}, (5, 6), ("P05", "P06")),
    ({"CR0": ("T10CR0", "T11CR0"), "CR1": ("T10CR1", "T11CR1"), "DR": ("T10DR", "T11DR"),
      "TMCR": "TMCR1"}, (22, 14), ("P62", "P63")),
)


def select(clock, mode, *, ife=IFE):
    return ife | clock << 4 | mode


def state(machine):
    """All of the chip, to compare."""
    return machine.snapshot().core


def pll_bench(**settings):
    """A bench at 16 MHz, where a cycle takes 62.5 ns."""
    bench = Bench(**settings)
    bench.write("PLLC", 0x60)
    bench.write("SYCC", PLL)
    bench.idle(ms=0.3)
    assert bench.read("SYCC") == 0xFC
    return bench


def edges(bench, pin="P05"):
    """When a recorded pin was driven to another level, and to which."""
    return [(c.time_ps, c.level) for c in bench.machine.log
            if c.pin == pin and c.level is not None]


class Timer:
    """One of the two timers, by p. 144-149 and 160-170."""

    def __init__(self):
        self.select = self.control = self.flag = self.data = 0
        self.count = self.latch = self.output = self.ran = 0


class Model:
    """A channel and the clocks that it counts. It passes one machine cycle at a time."""

    def __init__(self, channel=0):
        self.channel = channel
        self.lower, self.upper = self.timers = Timer(), Timer()
        self.setting = self.written = self.read = 0
        self.hz, self.pll, self.divider = Fraction(4_000_000), False, 16
        self.since, self.passed = 576 * US, 0  # a time, and cycles of the source clock since
        self.ticks = self.timebase = 0
        self.moves = ([], [])
        self.shown = [None, None]
        for _ in range(7):
            self.cycle()

    # ---- Clocks ----

    @property
    def time(self):
        return self.since + int(self.passed * 10**12 / (self.hz * (4 if self.pll else 1)))

    def change(self, **new):
        self.since, self.passed = self.time, 0
        for name, value in new.items():
            setattr(self, name, value)

    def cycle(self, act=None):
        """One cycle. act is the write of an instruction that ends with it."""
        end = self.passed + self.divider
        to_go = 64 - self.timebase % 64
        at_end = to_go == self.divider
        if to_go < self.divider:
            self.passed += to_go
            self.edge(lambda code: code == TIMEBASE)
        self.passed = end
        self.timebase += self.divider
        self.ticks += 1
        ticks = self.ticks
        if act:
            act()
        self.edge(lambda code: at_end if code == TIMEBASE else ticks % BY[code] == 0)

    # ---- Counting ----

    @property
    def wide(self):
        return bool(self.setting & MOD)

    def value(self, timer):
        return self.upper.data << 8 | self.lower.data if self.wide else timer.data

    def edge(self, has_one):
        for timer in self.timers[: 1 if self.wide else 2]:
            if timer.control & (STA | HO) != STA or not has_one(timer.select >> 4 & 7):
                continue
            timer.count = (timer.count + 1) % (0x10000 if self.wide else 0x100)
            if timer.count != timer.latch:
                continue
            timer.flag, timer.output = IF, 1 - timer.output
            timer.latch = self.value(timer)
            mode = timer.select & 15
            if mode != FREE_RUN:
                timer.count = 0
            if mode == ONE_SHOT:
                timer.control &= ~STA
                if self.wide:
                    self.upper.control &= ~STA
        self.look()

    def out(self, timer):
        return timer.output if timer.ran == timer.select & 15 else 0

    def look(self):
        for n, timer in enumerate(self.timers):
            level = self.out(timer) if timer.control & OE else None
            if level != self.shown[n]:
                self.shown[n] = level
                self.moves[n].append((self.time, level))

    # ---- Registers ----

    def refusal(self, name, n, value):
        """The reason and bits with which a write stops, or None."""
        if name == "CR0":
            bits = (0x70 if value & 0x70 == 0x70 else 0) | (value & 15 if value & 15 > 2 else 0)
            return ("unbuilt-mode", bits) if bits else None
        if name == "TMCR":
            reason = "reserved-setting" if self.channel else "unbuilt-mode"
            return (reason, 0x20) if value & 0x20 else None
        if name == "DR":
            running = self.timers[n].control & STA
            zero = running and not value and not (self.wide and (n or self.written))
            return ("reserved-setting", 0xFF) if zero else None
        starts = value & STA and not (self.wide and n)
        return ("reserved-setting", STA) if starts and not self.value(self.timers[n]) else None

    def write(self, name, n, value):
        timer = self.timers[n]
        if name == "CR0":
            if not timer.control & STA:
                timer.select = value
        elif name == "TMCR":
            free = 0
            if not (self.lower.control | self.upper.control) & STA:
                free |= MOD
            for one, bits in ((self.lower, 0x03), (self.upper, 0x0C)):
                if not one.control & STA:
                    free |= bits
            self.setting = self.setting & ~free | value & free
            if self.wide:
                self.upper.flag = 0
        elif name == "DR":
            if n:
                self.written = value
                if not self.wide:
                    timer.data = value
            else:
                timer.data = value
                if self.wide:
                    self.upper.data = self.written
        else:
            self.write_control(timer, value)
        self.look()

    def write_control(self, timer, value):
        leader = self.lower if self.wide else timer
        running = leader.control & STA
        if self.wide and timer is self.upper:
            if not running:
                value &= ~STA
        elif running and value & STA:
            value = value & ~SO | timer.control & SO
        timer.flag &= value
        timer.control = value & ~(IR | IF | 0x08)
        if self.wide:
            for one in self.timers:
                one.control = one.control & ~(STA | HO) | value & (STA | HO)
        if not value & STA:
            leader.count = 0
        elif not running:
            leader.count, leader.latch = 0, self.value(leader)
            leader.output, leader.ran = leader.control >> 1 & 1, leader.select & 15

    def reads(self):
        """What plain reads give, the upper data register before the lower one."""
        count = self.lower.count if self.lower.control & STA else 0
        found = {
            "CR0": tuple(t.select for t in self.timers),
            "CR1": tuple(t.control | t.flag for t in self.timers),
            "TMCR": self.setting | self.out(self.upper) << 7 | self.out(self.lower) << 6,
        }
        if self.wide:
            self.read = count & 0xFF
            return found | {"DR": (self.read, count >> 8)}
        return found | {"DR": (count, self.upper.count if self.upper.control & STA else 0)}

    def requests(self):
        _, numbers, _ = CHANNELS[self.channel]
        return {number for number, t in zip(numbers, self.timers)
                if t.flag and t.control & IE and t.select & IFE}


def reads_of(bench, channel=0):
    names, _, _ = CHANNELS[channel]
    upper = bench.read(names["DR"][1])
    return {
        "CR0": tuple(bench.read(name) for name in names["CR0"]),
        "CR1": tuple(bench.read(name) for name in names["CR1"]),
        "TMCR": bench.read(names["TMCR"]),
        "DR": (bench.read(names["DR"][0]), upper),
    }


class TimerCase(unittest.TestCase):
    def refused(self, bench, register, value, reason, detail):
        before = state(bench.machine)
        with self.assertRaises(StopError) as caught:
            bench.write(register, value)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.detail, stop.register), (reason, detail, register))
        self.assertTrue(state(bench.machine) == before)

    def matches(self, bench, cycles, flag="T00CR1", up=IF):
        """The flag goes up when so many cycles have passed, and not before. Clears it."""
        if cycles > 1:
            bench.idle(cycles - 1)
        self.assertEqual(bench.read(flag) & IF, 0)
        bench.idle(1)
        self.assertEqual(bench.read(flag) & IF, up)
        value = bench.read(flag)
        bench.write(flag, value & ~IF)


class IntervalTest(TimerCase):
    def test_after_a_reset(self):
        """P. 160-170: every bit is 0. P. 164 and 165: the flags read 1 to a bit instruction."""
        for channel, (names, _, _) in enumerate(CHANNELS):
            bench = Bench()
            zero = {"CR0": (0, 0), "CR1": (0, 0), "TMCR": 0, "DR": (0, 0)}
            self.assertEqual(reads_of(bench, channel), zero)
            for name in names["CR1"]:
                self.assertEqual(bench.read(name, rmw=True), IR | IF)
            self.assertEqual(bench.machine.notes, {})

    def test_continuous(self):
        """P. 147: a new value counts from the next match, and the output turns at each."""
        bench = Bench()
        bench.machine.record_pins("P05")
        bench.write("T00DR", 0xE0)
        bench.write("T00CR0", select(0, CONTINUOUS))
        bench.write("T00CR1", STA | OE)
        start = bench.time_ps
        bench.idle(100)
        bench.write("T00DR", 0xFF)
        self.matches(bench, 0xE0 - 100)
        self.assertEqual(bench.read("T00DR"), 0)
        bench.idle(100)
        bench.write("T00DR", 0x80)
        self.matches(bench, 0xFF - 100)
        for _ in range(3):
            self.matches(bench, 0x80)
        self.assertEqual(bench.read("T00CR1"), STA | OE)
        times = [start]
        for n in (0xE0, 0xFF, 0x80, 0x80, 0x80):
            times.append(times[-1] + n * CYCLE)
        self.assertEqual(edges(bench), [(time, n % 2) for n, time in enumerate(times)])

    def test_n_counts_and_not_one_more(self):
        """Assumption 30, for every value: from p. 151 and 153."""
        bench = Bench()
        for value in range(1, 0x100):
            bench.write("T00DR", value)
            bench.write("T00CR1", 0)
            bench.write("T00CR0", select(0, CONTINUOUS))
            bench.write("T00CR1", STA)
            self.matches(bench, value)
            self.matches(bench, value)

    def test_one_shot(self):
        """P. 145: the match ends it. A value that is written meanwhile is for the next start."""
        bench = Bench()
        bench.machine.record_pins("P05")
        bench.write("T00DR", 0xFF)
        start = bench.time_ps
        bench.write("T00CR1", STA | SO | OE)
        self.matches(bench, 0xFF)
        self.assertEqual((bench.read("T00CR1"), bench.read("T00DR")), (SO | OE, 0))
        bench.idle(1000)
        self.assertEqual((bench.read("T00CR1"), bench.read("T00DR")), (SO | OE, 0))
        second = bench.time_ps
        bench.write("T00CR1", STA | OE)
        bench.idle(50)
        bench.write("T00DR", 0x80)
        self.matches(bench, 0xFF - 50)
        third = bench.time_ps
        bench.write("T00CR1", STA | SO | OE)
        self.matches(bench, 0x80)
        self.assertEqual(edges(bench), [(start, 1), (start + 0xFF * CYCLE, 0),
                                        (second + 0xFF * CYCLE, 1), (third + 0x80 * CYCLE, 0)])

    def test_free_run(self):
        """P. 149: a match doesn't clear the count, and FF is followed by 00 without a flag."""
        bench = Bench()
        bench.machine.record_pins("P05")
        bench.write("T00DR", 0xE0)
        bench.write("T00CR0", select(0, FREE_RUN))
        bench.write("T00CR1", STA | OE)
        start = bench.time_ps
        self.matches(bench, 0xE0)
        self.assertEqual(bench.read("T00DR"), 0xE0)
        bench.idle(0x1F)
        self.assertEqual(bench.read("T00DR"), 0xFF)
        bench.idle(1)
        self.assertEqual((bench.read("T00DR"), bench.read("T00CR1")), (0, STA | OE))
        self.matches(bench, 0xE0)
        self.matches(bench, 0x100)
        self.assertEqual(edges(bench), [(start, 0)] + [
            (start + (0xE0 + 0x100 * n) * CYCLE, 1 - n % 2) for n in range(3)])

    def test_free_run_gets_a_new_value_at_the_match(self):
        """P. 148: so a higher one matches again in the same turn, a lower one in the next."""
        bench = Bench()
        bench.write("T00DR", 0x40)
        bench.write("T00CR0", select(0, FREE_RUN))
        bench.write("T00CR1", STA)
        bench.write("T00DR", 0xFF)
        self.matches(bench, 0x40)
        bench.write("T00DR", 0x10)
        self.matches(bench, 0xBF)
        self.matches(bench, 0x11)
        self.assertEqual(bench.read("T00DR"), 0x10)

    def test_zero_is_refused(self):
        """P. 146: while the timer counts. P. 144: and so is a start with it."""
        for mode in (ONE_SHOT, CONTINUOUS, FREE_RUN):
            for n in (0, 1):
                bench = Bench()
                bench.write(f"T0{n}CR0", mode)
                self.refused(bench, f"T0{n}CR1", STA, "reserved-setting", STA)
                bench.write(f"T0{n}DR", 9)
                bench.write(f"T0{n}DR", 0)
                self.refused(bench, f"T0{n}CR1", STA, "reserved-setting", STA)
                bench.write(f"T0{n}DR", 9)
                for control in (STA, STA | HO):
                    bench.write(f"T0{n}CR1", control)
                    self.refused(bench, f"T0{n}DR", 0, "reserved-setting", 0xFF)
                bench.write(f"T0{n}CR1", 0)
                bench.write(f"T0{n}DR", 0)
                self.refused(bench, f"T0{n}CR1", STA, "reserved-setting", STA)

    def test_count_clocks(self):
        """P. 161, in periods of the main CR clock. A cycle has 16 of them at first."""
        for code in range(7):
            count = (64 if code == TIMEBASE else 16 * BY[code]) * 250_000
            bench = Bench()
            bench.machine.record_pins("P05")
            bench.write("T00DR", 3)
            bench.write("T00CR0", select(code, CONTINUOUS))
            bench.write("T00CR1", STA | OE)
            bench.idle(1000)
            times = [time for time, _ in edges(bench)]
            # All edges are whole counts after the end of the waits, where the clocks began.
            for before, time in zip(times[1:], times[2:]):
                self.assertEqual(time - before, 3 * count)
            self.assertEqual((times[1] - 576 * US) % count, 0)
            self.assertTrue(2 * count < times[1] - times[0] <= 3 * count, code)

    def test_the_first_count_is_cut_short(self):
        """P. 59: the prescaler runs all the time, and the timer comes in somewhere."""
        for code, by in BY.items():
            for phase in range(by):
                bench = Bench()
                bench.idle(by - 7 % by + phase)
                bench.write("T00DR", 2)
                bench.write("T00CR0", select(code, CONTINUOUS))
                bench.write("T00CR1", STA)
                self.assertEqual(bench.read("T00DR"), 0)
                self.matches(bench, 2 * by - phase)
                self.matches(bench, 2 * by)

    def test_a_start_and_an_edge_at_the_same_moment(self):
        """An instruction's write comes before what is due at its end: docs/time.md."""
        for before, count in ((4, 0), (5, 1), (6, 0)):  # the edge is 9 cycles after the bench
            bench = Bench()
            bench.write("T00DR", 9)
            bench.write("T00CR0", select(4, CONTINUOUS))
            bench.idle(before)
            bench.write("T00CR1", STA, cycles=4)
            self.assertEqual(bench.read("T00DR"), count, before)

    def test_suspended(self):
        """P. 164, and the first drawing on p. 174."""
        for mode in (ONE_SHOT, CONTINUOUS, FREE_RUN):
            bench = Bench()
            bench.write("T00DR", 100)
            bench.write("T00CR0", mode)
            bench.write("T00CR1", STA)
            bench.idle(70)
            bench.write("T00CR1", STA | HO)
            for _ in range(3):
                bench.idle(500)
                self.assertEqual((bench.read("T00DR"), bench.read("T00CR1")), (70, STA | HO))
                bench.write("T00CR1", STA | HO)
            bench.write("T00CR1", STA)
            self.assertEqual(bench.read("T00DR"), 70)
            self.matches(bench, 30)

    def test_a_start_that_is_suspended(self):
        bench = Bench()
        bench.write("T00DR", 10)
        bench.write("T00CR1", STA | HO | SO)
        bench.idle(50)
        self.assertEqual((bench.read("T00DR"), bench.read("TMCR0")), (0, TO0))
        bench.write("T00CR1", STA | SO)
        self.matches(bench, 10)

    def test_stopped(self):
        """P. 163: that clears the count. P. 146: the output keeps its value until the start."""
        for mode in (ONE_SHOT, CONTINUOUS, FREE_RUN):
            bench = Bench()
            bench.write("T00DR", 50)
            bench.write("T00CR0", mode)
            bench.write("T00CR1", STA | SO)
            bench.idle(30)
            self.assertEqual((bench.read("T00DR"), bench.read("TMCR0")), (30, TO0))
            bench.write("T00CR1", 0)
            bench.idle(1000)
            self.assertEqual((bench.read("T00DR"), bench.read("TMCR0")), (0, TO0))
            self.assertEqual(bench.read("T00CR1"), 0)
            bench.write("T00CR1", STA)
            self.assertEqual(bench.read("TMCR0"), 0)
            self.matches(bench, 50)
            self.assertEqual(bench.read("TMCR0"), TO0)

    def test_a_timer_that_runs_isnt_started_again(self):
        bench = Bench()
        bench.write("T00DR", 50)
        bench.write("T00CR0", CONTINUOUS)
        bench.write("T00CR1", STA)
        bench.idle(30)
        bench.write("T00CR1", STA | IE)
        self.assertEqual(bench.read("T00DR"), 30)
        self.matches(bench, 20)

    def test_settings_stay_while_it_runs(self):
        """P. 160-162, 166 and 168. What is written then is lost, not kept for later."""
        for n, filters, other in ((0, 0x03, 0x0C), (1, 0x0C, 0x03)):
            bench = Bench()
            bench.write(f"T0{n}DR", 5)
            bench.write(f"T0{n}CR0", select(0, CONTINUOUS, ife=0))
            bench.write(f"T0{n}CR1", STA | IE)
            bench.write(f"T0{n}CR0", select(3, FREE_RUN))
            bench.write("TMCR0", 0x0F | MOD)
            bench.write(f"T0{n}CR1", STA | IE | SO)
            self.assertEqual(bench.read(f"T0{n}CR0"), select(0, CONTINUOUS, ife=0))
            self.assertEqual((bench.read("TMCR0"), bench.read(f"T0{n}CR1")), (other, STA | IE))
            bench.idle(5)
            self.assertEqual(bench.read(f"T0{n}CR1"), STA | IE | IF)
            self.assertEqual(bench.requests, set())
            bench.write(f"T0{n}CR1", 0)
            bench.write("TMCR0", filters)
            self.assertEqual(bench.read(f"T0{n}CR0"), select(0, CONTINUOUS, ife=0))
            self.assertEqual(bench.read("TMCR0") & 0x0F, filters)

    def test_the_output_bit_after_another_mode(self):
        """P. 167: 0 for a mode that hasn't run, the last value again for the one that has."""
        bench = Bench()
        pin = bench.pin("P05")
        bench.write("T00DR", 5)
        bench.write("T00CR0", CONTINUOUS)
        bench.write("T00CR1", STA | SO | OE)
        bench.write("T00CR1", OE)
        for mode, level in ((CONTINUOUS, 1), (ONE_SHOT, 0), (FREE_RUN, 0), (CONTINUOUS, 1)):
            bench.write("T00CR0", select(2, mode))
            self.assertEqual((bench.read("TMCR0"), pin.output), (level * TO0, level))

    def test_flag_and_requests(self):
        """P. 143, 160, 164 and 165; the numbers are in 002-04627 p. 56."""
        for names, requests, _ in CHANNELS:
            for n in (0, 1):
                cr0, cr1, request = names["CR0"][n], names["CR1"][n], {requests[n]}
                for ife in (0, IFE):
                    bench = Bench()
                    bench.write(names["DR"][n], 5)
                    bench.write(cr0, select(0, ONE_SHOT, ife=ife))
                    bench.write(cr1, STA)
                    bench.idle(5)
                    self.assertEqual((bench.read(cr1), bench.requests), (IF, set()))
                    bench.write(cr1, IE | IF)  # a 1 doesn't clear it
                    self.assertEqual(bench.requests, request if ife else set())
                    self.assertEqual(bench.read(cr1, rmw=True), IE | IR | IF)
                    bench.write(cr0, select(0, ONE_SHOT, ife=IFE - ife))
                    self.assertEqual(bench.requests, set() if ife else request)
                    bench.write(cr0, select(0, ONE_SHOT))
                    bench.write(cr1, IF)
                    self.assertEqual(bench.requests, set())
                    bench.write(cr1, IE | IF)
                    self.assertEqual(bench.requests, request)
                    bench.write(cr1, IE | IR | 0x08)  # p. 164 and 165: these two stay 0
                    self.assertEqual((bench.read(cr1), bench.requests), (IE, set()))

    def test_both_timers_at_once(self):
        """P. 168: in 8-bit operation each goes its own way."""
        bench = Bench()
        bench.machine.record_pins("P05", "P06")
        start = bench.time_ps
        bench.write("T00DR", 10)
        bench.write("T01DR", 7)
        bench.write("T00CR0", CONTINUOUS)
        bench.write("T01CR0", CONTINUOUS)
        bench.write("T00CR1", STA | OE)
        bench.write("T01CR1", STA | OE | SO)
        bench.idle(71)
        self.assertEqual((bench.read("T00DR"), bench.read("T01DR")), (1, 1))
        self.assertEqual(edges(bench), [(start + 10 * n * CYCLE, n % 2) for n in range(8)])
        self.assertEqual(edges(bench, "P06"),
                         [(start + 7 * n * CYCLE, 1 - n % 2) for n in range(11)])
        bench.write("T00CR1", 0)
        bench.idle(1)
        self.assertEqual((bench.read("T00DR"), bench.read("T01DR")), (0, 2))


class WideTest(TimerCase):
    """16-bit operation."""

    def start(self, value, mode=CONTINUOUS, clock=0, control=0, bench=None):
        bench = bench or Bench()
        bench.write("TMCR0", MOD)
        bench.write("T01DR", value >> 8)
        bench.write("T00DR", value & 0xFF)
        bench.write("T01CR0", mode)
        bench.write("T00CR0", select(clock, mode))
        bench.write("T00CR1", STA | control)
        return bench

    def test_the_upper_timer_is_the_high_byte(self):
        for value in (0x0001, 0x00FF, 0x0100, 0x0102, 0x1234, 0xFFFF):
            bench = self.start(value)
            self.matches(bench, value)
            self.matches(bench, value)
        for value in (0x0001, 0x1200, 0xFFFF):
            bench = self.start(value, FREE_RUN)
            self.matches(bench, value)
            self.matches(bench, 0x10000)
            bench = self.start(value, ONE_SHOT)
            self.matches(bench, value)
            self.assertEqual((bench.read("T00CR1"), bench.read("T01CR1")), (0, 0))

    def test_the_write_buffer(self):
        """P. 172: the upper byte waits for the lower one."""
        bench = self.start(0x0110)
        bench.write("T01DR", 0x02)
        self.matches(bench, 0x0110)
        self.matches(bench, 0x0110)  # still the old value
        bench.write("T00DR", 0x20)
        self.matches(bench, 0x0110)
        self.matches(bench, 0x0220)
        bench.write("T01DR", 0)
        self.refused(bench, "T00DR", 0, "reserved-setting", 0xFF)
        bench.write("T00DR", 0x05)
        self.matches(bench, 0x0220)
        self.matches(bench, 0x0005)

    def test_the_read_buffer(self):
        """P. 172: the lower byte is that of the moment at which the upper one was read."""
        bench = self.start(0x8000)
        bench.idle(0x01FF)
        for _ in range(2):
            self.assertEqual(bench.read("T00DR"), 0)  # nothing is there yet
        self.assertEqual(bench.read("T01DR"), 0x01)
        bench.idle(1)
        self.assertEqual(bench.read("T00DR"), 0xFF)
        self.assertEqual((bench.read("T01DR"), bench.read("T00DR")), (0x02, 0x00))
        bench.idle(0x7234 - 0x0200)
        self.assertEqual((bench.read("T01DR"), bench.read("T00DR")), (0x72, 0x34))

    def test_no_read_buffer_in_8_bits(self):
        """P. 172 has it for 16-bit operation, so nothing is left from before."""
        bench = Bench()
        for n in (0, 1):
            bench.write(f"T0{n}DR", 100)
            bench.write(f"T0{n}CR1", STA)
        bench.idle(20)
        self.assertEqual((bench.read("T01DR"), bench.read("T00DR")), (20, 20))
        for n in (0, 1):
            bench.write(f"T0{n}CR1", 0)
        bench.write("TMCR0", MOD)
        self.assertEqual(bench.read("T00DR"), 0)

    def test_a_word_is_one_moment(self):
        """A program's MOVW A,ext, over many carries from the lower byte."""
        source = """
        .org 0x9000
        MOV 0x0F96,A
        MOVW A,#0xFFFF
        MOVW 0x0F94,A
        MOV A,#0x01
        MOV 0x0F92,A
        MOV 0x0F93,A
        MOV A,#0x80
        MOV 0x37,A
loop:   MOVW A,0x0F94
        NOP
        JMP loop
"""
        m = Machine(image=assemble(source))
        m.reg.pc, m.reg.a = 0x9000, MOD
        m.run(max_instructions=9)
        previous = m.reg.a
        for _ in range(400):  # NOP, JMP and MOVW: 1 + 4 + 5 cycles
            m.run(max_instructions=3)
            self.assertEqual(m.reg.a - previous, 10)
            previous = m.reg.a
        self.assertGreater(previous, 0x0F00)

    def test_zero(self):
        """P. 146 and 172: only the whole word may not be 0, and only while the timer counts."""
        bench = Bench()
        bench.write("TMCR0", MOD)
        self.refused(bench, "T00CR1", STA, "reserved-setting", STA)
        bench.write("T01DR", 0)
        bench.write("T00DR", 0)
        self.refused(bench, "T00CR1", STA, "reserved-setting", STA)
        bench.write("T01DR", 1)
        self.refused(bench, "T00CR1", STA, "reserved-setting", STA)  # that isn't there yet
        bench.write("T00DR", 0)
        bench.write("T00CR0", CONTINUOUS)
        bench.write("T00CR1", STA)
        bench.write("T01DR", 0)
        self.refused(bench, "T00DR", 0, "reserved-setting", 0xFF)
        bench.write("T01DR", 2)
        bench.write("T00DR", 0)
        self.matches(bench, 0x100)
        self.matches(bench, 0x200)

    def test_the_value_before_the_width(self):
        """The low byte is 00, and nothing says yet that it is one."""
        bench = Bench()
        bench.write("T01DR", 0x9C)
        bench.write("T00DR", 0x00)
        bench.write("TMCR0", MOD)
        bench.write("T00CR0", CONTINUOUS)
        bench.write("T01CR0", CONTINUOUS)
        bench.write("T00CR1", STA)
        self.matches(bench, 0x9C00)

    def test_the_upper_timers_clock_doesnt_count(self):
        """P. 161."""
        bench = Bench()
        bench.write("T01CR0", select(5, CONTINUOUS))
        self.start(0x0105, bench=bench)
        bench.write("T00CR1", 0)
        bench.write("T01CR0", select(5, CONTINUOUS))
        bench.write("T00CR1", STA)
        self.matches(bench, 0x0105)

    def test_either_sta_stops_and_either_ho_suspends(self):
        """P. 163 and 164."""
        bench = self.start(0x0200)
        self.assertEqual(bench.read("T01CR1"), STA)
        bench.idle(0x101)
        for register, other in (("T00CR1", "T01CR1"), ("T01CR1", "T00CR1")):
            bench.write(register, STA | HO)
            bench.idle(50)
            self.assertEqual(bench.read(other), STA | HO)
            self.assertEqual((bench.read("T01DR"), bench.read("T00DR")), (1, 1))
            bench.write(other, STA)
            self.assertEqual(bench.read(register), STA)
        self.matches(bench, 0xFF)
        for register in ("T00CR1", "T01CR1"):
            bench.idle(7)
            bench.write(register, 0)
            bench.idle(0x300)
            self.assertEqual((bench.read("T00CR1"), bench.read("T01CR1")), (0, 0))
            self.assertEqual((bench.read("T01DR"), bench.read("T00DR")), (0, 0))
            bench.write("T00CR1", STA)
            self.matches(bench, 0x200)

    def test_only_the_lower_ones_bit_starts_them(self):
        """P. 163; assumption 33."""
        bench = Bench()
        bench.write("TMCR0", MOD)
        bench.write("T01DR", 1)
        bench.write("T00DR", 1)
        bench.write("T01CR1", STA)
        bench.idle(0x200)
        self.assertEqual((bench.read("T00CR1"), bench.read("T01CR1")), (0, 0))

    def test_flags_requests_and_pins_are_the_lower_ones(self):
        """P. 142, 143, 165 and 166."""
        for channel, (names, requests, pins) in enumerate(CHANNELS):
            bench = Bench()
            bench.write(names["DR"][1], 3)
            bench.write(names["CR0"][1], IFE)
            bench.write(names["CR1"][1], STA | SO | IE)
            bench.idle(3)
            self.assertEqual(bench.requests, {requests[1]})
            bench.write(names["TMCR"], MOD)  # p. 165: IF of the upper one is 0 then
            self.assertEqual((bench.read(names["CR1"][1]), bench.requests), (SO | IE, set()))
            bench.write(names["DR"][1], 1)
            bench.write(names["DR"][0], 2)
            bench.write(names["CR0"][0], IFE)
            bench.write(names["CR1"][0], STA | IE | OE)
            before = bench.read(names["TMCR"]) & TO1
            bench.write(names["CR1"][1], STA | IE)  # its SO can be written all the time
            self.assertEqual(bench.read(names["CR1"][1]), STA | IE)
            self.matches(bench, 0x101, names["CR1"][0], 0)
            bench.idle(1)
            self.assertEqual(bench.requests, {requests[0]})
            self.assertEqual(bench.read(names["TMCR"]), MOD | TO0 | before)
            self.assertEqual([bench.pin(pin).output for pin in pins], [1, None])

    def test_the_width_stays_while_it_runs(self):
        """P. 168."""
        bench = self.start(0x0300)
        bench.write("TMCR0", 0x0F)
        self.assertEqual(bench.read("TMCR0"), MOD)
        self.matches(bench, 0x0300)
        bench.write("T01CR1", 0)
        bench.write("TMCR0", 0x0F)
        self.assertEqual(bench.read("TMCR0") & 0x1F, 0x0F)


class Listener:
    def __init__(self):
        self.told = []

    def on_pin(self, machine, change):
        self.told.append(change.level)


class PinTest(TimerCase):
    def test_the_port_gives_it_up_and_gets_it_back(self):
        """P. 142 and 166: OE decides, whatever the direction register says."""
        for names, _, pins in CHANNELS:
            port = pins[0][1]
            for n, name in enumerate(pins):
                bench = Bench()
                pin = bench.pin(name)
                bench.write(names["CR1"][n], OE)
                self.assertEqual(pin.output, 0)
                bench.write(names["CR1"][n], 0)
                self.assertIsNone(pin.output)
                bench.write(f"PDR{port}", 0xFF)
                bench.write(f"DDR{port}", 0xFF)
                self.assertEqual(pin.output, 1)
                bench.write(names["CR1"][n], OE)
                self.assertEqual(pin.output, 0)
                bench.write(f"DDR{port}", 0)
                self.assertEqual(pin.output, 0)
                bench.write(f"DDR{port}", 0xFF)
                bench.write(names["CR1"][n], 0)
                self.assertEqual(pin.output, 1)

    def test_a_pin_isnt_released_on_the_way(self):
        """The port, the timer, and the port again: only changes of the level are told."""
        for port in (0, 1):
            for level in (0, 1):
                bench, device = Bench(), Listener()
                bench.machine.attach(device, "P05")
                bench.write("PDR0", port << 5)
                bench.write("DDR0", 0x20)
                bench.write("T00DR", 9)
                bench.write("T00CR1", STA | level << 1)
                bench.write("T00CR1", STA | level << 1 | OE)
                bench.write("T00CR1", STA | level << 1)
                levels = [port] if port == level else [port, level, port]
                self.assertEqual([c.level for c in bench.machine.log], levels)
                self.assertEqual(device.told, levels)

    def test_start_match_stop_and_reset(self):
        for initial in (0, SO):
            bench = Bench()
            pin, first = bench.pin("P05"), initial >> 1
            bench.write("T00DR", 10)
            bench.write("T00CR0", CONTINUOUS)
            bench.write("T00CR1", initial | OE)
            self.assertEqual(pin.output, 0)  # p. 166: only the start brings SO there
            bench.write("T00CR1", STA | initial | OE)
            self.assertEqual(pin.output, first)
            bench.idle(9)
            self.assertEqual(pin.output, first)
            bench.idle(1)
            self.assertEqual(pin.output, 1 - first)
            bench.write("T00CR1", initial | OE)
            bench.idle(100)
            self.assertEqual(pin.output, 1 - first)
            bench.write("T00CR1", STA | initial)
            self.assertIsNone(pin.output)
            bench.idle(10)
            bench.write("T00CR1", STA | initial | OE)  # it has turned in the dark
            self.assertEqual(pin.output, 1 - first)
            bench.reset("pin")
            self.assertIsNone(pin.output)
            bench.write("T00CR1", OE)
            self.assertEqual((pin.output, bench.read("TMCR0")), (0, 0))

    def test_an_edge_in_the_middle_of_a_cycle(self):
        """The time-base timer's edges don't wait for the machine clock."""
        bench = Bench()
        bench.machine.record_pins("P05")
        bench.write("SYCC", MAIN_CR)
        bench.idle(5)  # the source clock had made 112 cycles, now they are 117,
        bench.write("SYCC", MAIN_CR | 3)  # and from here on there are 16 to a machine cycle
        bench.write("T00DR", 2)
        bench.write("T00CR0", select(TIMEBASE, CONTINUOUS))
        bench.write("T00CR1", STA | OE)
        bench.idle(25)
        self.assertEqual([time for time, _ in edges(bench)][1:],
                         [576 * US + n * 250_000 for n in (192, 320, 448)])


class ClockTest(TimerCase):
    def test_clearing_the_time_base_timer(self):
        """P. 161 and 98: the count goes on, but its next edge is a whole count away."""
        bench = Bench()
        bench.write("SYCC", MAIN_CR)  # a cycle of the machine clock is one of the source clock
        bench.write("TBTC", 1)
        bench.write("T00DR", 5)
        bench.write("T00CR0", select(TIMEBASE, CONTINUOUS))
        bench.write("T00CR1", STA)
        bench.idle(3 * 64 + 40)
        self.assertEqual(bench.read("T00DR"), 3)
        bench.write("TBTC", 1)
        self.assertEqual(bench.read("T00DR"), 3)
        self.matches(bench, 2 * 64)
        self.matches(bench, 5 * 64)
        bench.write("T00CR1", 0)
        bench.write("T00CR0", select(5, CONTINUOUS))  # but the prescaler isn't touched
        bench.write("T00CR1", STA)
        bench.idle(100)
        before = bench.machine.snapshot()
        times = []
        for clears in (False, True):
            bench.machine.restore(before)
            if clears:
                bench.write("TBTC", 1)
            while not bench.read("T00CR1") & IF:
                bench.idle(1)
            times.append(bench.time_ps)
        self.assertEqual(times[0], times[1])

    def test_a_clear_that_may_be_an_edge(self):
        """P. 92 and 97: it sets the bit that the timer counts, which was 0 for half of the time.

        No edge is counted, and assumption 31 is marked.
        """
        for code, control, register, value in (
                (TIMEBASE, STA, "TBTC", 1), (TIMEBASE, STA, "SYCC", SUB_CR),
                (TIMEBASE, STA | HO, "TBTC", 1), (TIMEBASE, 0, "TBTC", 1), (5, STA, "TBTC", 1)):
            for n in (0, 1):
                for passed in (1, 31, 32, 63, 64, 95, 96):
                    bench = Bench()
                    bench.write("SYCC", MAIN_CR)
                    bench.write(f"T0{n}DR", 5)
                    bench.write(f"T0{n}CR0", select(code, CONTINUOUS))
                    bench.write(f"T0{n}CR1", control)
                    bench.write("TBTC", 1)
                    bench.idle(passed)
                    before = bench.read(f"T0{n}DR"), bench.machine.assumed.get(31, 0)
                    bench.write(register, value)
                    marked = (code, control) == (TIMEBASE, STA) and passed % 64 >= 32
                    self.assertEqual(
                        (bench.read(f"T0{n}DR"), bench.machine.assumed.get(31, 0)),
                        (before[0], before[1] + marked), (code, control, register, n, passed))

    def test_in_sub_cr_mode(self):
        """P. 37: the time-base timer stands still there, and the machine clock doesn't."""
        bench = Bench()
        for n, code in ((0, TIMEBASE), (1, 1)):
            bench.write(f"T0{n}DR", 200)
            bench.write(f"T0{n}CR0", select(code, CONTINUOUS))
            bench.write(f"T0{n}CR1", STA)
        bench.idle(41)  # 48 cycles since the waits, of 16 periods each
        self.assertEqual((bench.read("T00DR"), bench.read("T01DR")), (11, 21))
        bench.write("SYCC", SUB_CR | 3)
        bench.idle(100)
        self.assertEqual(bench.read("SYCC") >> 5, 4)
        self.assertEqual((bench.read("T00DR"), bench.read("T01DR")), (11, 71))
        bench.write("SYCC", MAIN_CR | 3)
        while bench.read("SYCC") >> 5 != 6:
            bench.idle(1)
        counted = bench.read("T00DR")
        bench.idle(4)
        self.assertEqual((counted, bench.read("T00DR")), (11, 12))

    def test_a_match_with_the_last_edge_before_sub_cr_mode(self):
        """The edge at the very end of the write that stops the clock still counts."""
        for cycles, count in ((3, 1), (4, 0), (5, 0)):  # the edge comes after 4
            bench = Bench()
            bench.write("SYCC", MAIN_CR | 1)
            bench.write("TBTC", 1)
            bench.write("T00DR", 2)
            bench.write("T00CR0", select(TIMEBASE, CONTINUOUS))
            bench.write("T00CR1", STA | IE)
            bench.idle(28)
            bench.write("SYCC", SUB_CR | 1, cycles=cycles)
            for _ in range(2):
                self.assertEqual(bench.read("T00DR"), count, cycles)
                self.assertEqual(bench.requests, set() if count else {5})
                bench.idle(1000)

    def test_from_a_crystal(self):
        """P. 161: 2^7 of its periods."""
        bench = Bench(crystal_hz=8_000_000)
        bench.machine.record_pins("P05")
        bench.write("SYSC", 0x83)  # the crystal's pins, p. 606
        bench.write("SYCC", 2 << 2)
        while bench.read("SYCC") >> 5 != 2:
            bench.idle(1000)
        bench.write("T00DR", 100)
        bench.write("T00CR0", select(TIMEBASE, CONTINUOUS))
        bench.write("T00CR1", STA | OE)
        bench.idle(20_000)
        times = [time for time, _ in edges(bench)]
        self.assertEqual(times[2] - times[1], 100 * 2**7 * 125_000)

    def test_against_the_time_base_timer(self):
        """The two count the source clock on two ways: 2^14 of its cycles are 256 of these."""
        dice = random.Random(3)
        bench = pll_bench()
        bench.write("TBTC", 0b0010 << 1 | 1)
        bench.write("TMCR0", MOD)
        bench.write("T01DR", 1)
        bench.write("T00DR", 0)
        for name in ("T00CR0", "T01CR0"):
            bench.write(name, select(TIMEBASE, CONTINUOUS))
        bench.write("T00CR1", STA)
        found = 0
        for _ in range(3000):
            kind = dice.randrange(3)
            if kind == 0:
                bench.write("SYCC", dice.choice((MAIN_CR, PLL)) | dice.randrange(4), cycles=4)
            elif kind == 1:
                bench.write("CRTL", dice.randrange(0x20), cycles=4)
            bench.idle(dice.randrange(1, 300))
            both = bench.read("TBTC") >> 7, bench.read("T00CR1") >> 2 & 1
            self.assertEqual(both[0], both[1])
            if both[0]:
                found += 1
                bench.write("TBTC", 0b0010 << 1)
                bench.write("T00CR1", STA)
        self.assertGreater(found, 50)

    def test_it_wakes_the_processor(self):
        """P. 174: the timer runs on in sleep mode."""
        program = assemble("""
        .org 0x9000
        MOV 0x0E,#1             ; STBC2: flash stays awake
        MOV A,#200
        MOV 0x0F95,A
        MOV A,#0x80
        MOV 0x0F93,A
        MOV 0x7A,#0xF3          ; ILR1: level 0 for request 5
        MOV 0x37,#0xA0
        MOV 0x08,#0x40          ; STBC: sleep
        NOP
awake:  JMP awake
""")
        m = Machine(image=program)
        m.reg.pc = 0x9000
        m.run_until(pc=program.labels["awake"])
        # The first edge is at the end of the start itself, and the write to STBC takes 4 cycles.
        self.assertEqual(m.cycles_asleep, 200 - 1 - 4)


class ProgramTest(unittest.TestCase):
    SOURCE = """
        .org 0x9000
start:  MOVW SP,#0x0480
        MOV 0x06,#0x60          ; the PLL, times 4: 16 MHz
        MOV 0x07,#0x1C
wait:   MOV A,0x07
        CMP A,#0xFC
        BNE wait
        MOV A,#0x10             ; TMCR0: 16 bits
        MOV 0x0F96,A
        MOVW A,#0x9C40          ; 40,000
        MOVW 0x0F94,A
        MOV A,#0x01             ; T01CR0
        MOV 0x0F92,A
        MOV A,#0x91             ; T00CR0: every 2 cycles, continuous
        MOV 0x0F93,A
        MOV 0x7A,#0xF3          ; ILR1: level 0 for request 5
        MOVW A,#0x0030
        MOVW PS,A
        SETI
        MOV 0x37,#0xA1          ; T00CR1: start, interrupt, output
loop:   JMP loop
        .org 0xa000
timer:  CLRB 0x37:2
        MOV 0x00,#0x01
        MOV 0x00,#0x00
        RETI
        .org 0xfff0
        .dw timer
        .org 0xfffd
        .db 0
        .dw start
"""

    def test_an_interrupt_every_5_ms(self):
        m = Machine(image=assemble(self.SOURCE))
        m.record_pins("P05")
        m.log_register(0x00)
        m.run_for(ms=52)
        times = [c.time_ps for c in m.log if getattr(c, "pin", None) == "P05"
                 and c.level is not None]
        # 16 MHz: 62,500 ps a cycle. 2 cycles a count, and 40,000 counts.
        self.assertEqual(40_000 * 2 * 62_500, 5_000_000_000)
        gaps = [after - before for before, after in zip(times[1:], times[2:])]
        self.assertEqual(gaps, [5_000_000_000] * 9)
        first = times[1] - times[0]
        self.assertTrue(5_000_000_000 - 125_000 <= first <= 5_000_000_000, first)
        # And the routine runs each time, within the 3 cycles of the JMP, the 9 of the entry, and
        # 4 + 4 of its own.
        ran = [w.time_ps for w in m.log if hasattr(w, "value") and w.value == 1]
        self.assertEqual(len(ran), 10)
        for time, match in zip(ran, times[1:]):
            self.assertTrue(0 < time - match <= 20 * 62_500, (time, match))

    def test_a_restored_machine_runs_the_same(self):
        """From each instruction on, over changes of the clock and a stop of the timer."""
        source = """
        .org 0x9000
start:  MOV 0x06,#0x60
        MOV 0x07,#0x1C          ; the PLL comes after 256 µs
        MOV A,#0x07
        MOV 0x0F95,A
        MOV 0x0F94,A
        MOV A,#0x61
        MOV 0x0F93,A            ; the lower one counts the time-base timer,
        MOV A,#0x12
        MOV 0x0F92,A            ; the upper one runs free with every second cycle
        MOV 0x37,#0x81
        MOV 0x36,#0x83
wait:   MOV A,0x0F94
        MOV A,0x07
        CMP A,#0xFC
        BNE wait
        MOV 0x07,#0x1D
        MOV 0x36,#0xC3
        MOV A,#0x12
        MOV 0x0FE4,A
        MOV 0x0A,#0x01
        MOV 0x36,#0x83
        MOV 0x37,#0x01
        MOV 0x37,#0x83
last:   MOV A,0x0F94
        JMP last
        .org 0xfffd
        .db 0
        .dw start
"""
        program = assemble(source)
        last = program.labels["last"]

        def ran(instructions):
            m = Machine(image=program)
            m.record_pins("P05", "P06")
            if instructions:
                m.run(max_instructions=instructions)
            return m

        straight = ran(700)
        steps = 0
        while ran(steps).reg.pc != last:
            steps += 1
        self.assertGreater(steps, 200)
        for instructions in (*range(20), *range(steps - 30, steps + 20)):
            m = ran(instructions)
            other = Machine(image=program, seed=9)
            other.restore(m.snapshot())
            for one in (m, other):
                one.log.clear()
                one.run(max_instructions=700 - instructions)
            self.assertTrue(state(other) == state(m), instructions)
            self.assertEqual(other.log, m.log)
            self.assertEqual(m.log, straight.log[len(straight.log) - len(m.log):])
            self.assertEqual((m.time_ps, m.assumed), (straight.time_ps, straight.assumed))
        self.assertGreater(len({c.time_ps for c in straight.log}), 12)


class RandomTest(TimerCase):
    SMALL = (1, 2, 3, 5, 0x10, 0x40)

    def value(self, dice, model, name, n):
        if name == "CR0":
            return dice.randrange(2) << 7 | dice.randrange(7) << 4 | dice.randrange(3)
        if name == "CR1":
            timer = model.timers[n]
            keep = dice.random() < 0.7  # let it run for a while
            return dice.randrange(0x80) & (0x3F if keep else 0x7F) | \
                (STA if timer.control & STA and keep or dice.random() < 0.5 else 0)
        if name == "DR":
            return dice.choice((0, 0, 0, 1, 2)) if model.wide and n else dice.choice(self.SMALL)
        return dice.choice((0, 0, MOD)) | dice.randrange(0x10)

    def test_a_model_agrees(self):
        matched = [0, 0]
        for seed in range(60):
            dice = random.Random(seed)
            channel = seed % 2
            names, _, pins = CHANNELS[channel]
            bench, model = Bench(), Model(channel)
            bench.machine.record_pins(*pins)
            coarse, fine = 0x14, 0x10
            for step in range(150):
                kind = dice.choice(("idle", "idle", "CR0", "CR1", "CR1", "DR", "DR", "TMCR",
                                    "clock", "trim", "clear"))
                length = dice.choice((0, dice.randrange(1, 18)))
                n = dice.randrange(2)
                if kind == "idle":
                    length = dice.randrange(1, 400)
                    bench.idle(length)
                    for _ in range(length):
                        model.cycle()
                    act = None
                elif kind == "clock":
                    pll, divider = dice.random() < 0.5, dice.randrange(4)
                    if pll and not model.pll:
                        # Make it ready first: then the change is immediate.
                        bench.write("PLLC", 0xE0)
                        while not bench.read("PLLC") & 0x10:
                            bench.idle(40)
                            for _ in range(40):
                                model.cycle()
                    bench.write("SYCC", (PLL if pll else MAIN_CR) | divider, cycles=length)

                    def act():
                        if (model.pll, model.divider) != (pll, DIVIDERS[divider]):
                            model.change(pll=pll, divider=DIVIDERS[divider])
                elif kind == "trim":
                    register, value = dice.choice(("CRTH", "CRTL")), dice.randrange(0x20)
                    bench.write(register, value, cycles=length)
                    if register == "CRTH":
                        coarse = value
                    else:
                        fine = value
                    hz = 4_000_000 + 260_000 * (0x14 - coarse) + 17_000 * (0x10 - fine)

                    def act():
                        if hz != model.hz:
                            model.change(hz=Fraction(hz))
                elif kind == "clear":
                    bench.write("TBTC", 1, cycles=length)

                    def act():
                        model.timebase = 0
                else:
                    value = self.value(dice, model, kind, n)
                    register = names[kind] if kind == "TMCR" else names[kind][n]
                    refusal = model.refusal(kind, n, value)
                    if refusal:
                        self.refused(bench, register, value, *refusal)
                        continue
                    bench.write(register, value, cycles=length)

                    def act():
                        model.write(kind, n, value)
                if act is not None:
                    for _ in range(length - 1):
                        model.cycle()
                    if length:
                        model.cycle(act)
                    else:
                        act()
                where = seed, step, kind
                self.assertEqual(bench.time_ps, model.time, where)
                self.assertEqual(reads_of(bench, channel), model.reads(), where)
                self.assertEqual(bench.requests, model.requests(), where)
                self.assertEqual([bench.pin(pin).output for pin in pins], model.shown, where)
            for n, pin in enumerate(pins):
                got = [(c.time_ps, c.level) for c in bench.machine.log if c.pin == pin]
                self.assertEqual(got, model.moves[n], (seed, pin))
                matched[n] += len(got)
        self.assertGreater(min(matched), 500)


class AllValuesTest(TimerCase):
    """Each value of each register: it does what the model does, or it stops."""

    RUNNING = [(width, mode, 0) for width in (0, MOD) for mode in range(3)]
    RUNNING += [(width, CONTINUOUS, HO) for width in (0, MOD)]

    def setup(self, running):
        if running is None:
            return []
        width, mode, held = running
        return [("TMCR", 0, width), ("DR", 1, 1), ("DR", 0, 9), ("CR0", 1, mode),
                ("CR0", 0, select(1, mode)), ("CR1", 1, STA | SO | held),
                ("CR1", 0, STA | OE | held)]

    def test_them(self):
        for channel, running in [(0, None), (1, None), (1, (MOD, CONTINUOUS, 0)),
                                 *((0, running) for running in self.RUNNING)]:
            names, _, pins = CHANNELS[channel]
            registers = [(kind, n, names[kind][n]) for kind in ("CR0", "CR1", "DR")
                         for n in (0, 1)] + [("TMCR", 0, names["TMCR"])]
            bench = Bench()
            for kind, n, value in self.setup(running):
                bench.write(names[kind] if kind == "TMCR" else names[kind][n], value)
            bench.idle(7)
            start = bench.machine.snapshot()
            for (kind, n, register), value in itertools.product(registers, range(0x100)):
                model = Model(channel)
                for one in self.setup(running):
                    model.write(*one)
                for _ in range(7):
                    model.cycle()
                refusal = model.refusal(kind, n, value)
                with self.subTest(register, value=f"{value:02x}", running=running):
                    if refusal:
                        with self.assertRaises(StopError) as caught:
                            bench.write(register, value)
                        stop = caught.exception.stop
                        self.assertEqual((stop.reason, stop.detail), refusal)
                        self.assertTrue(state(bench.machine) == start.core)
                        continue
                    bench.write(register, value)
                    model.write(kind, n, value)
                    for cycles in (0, 30):
                        if cycles:
                            bench.idle(cycles)
                        for _ in range(cycles):
                            model.cycle()
                        self.assertEqual(reads_of(bench, channel), model.reads())
                        self.assertEqual(bench.requests, model.requests())
                        self.assertEqual([bench.pin(pin).output for pin in pins], model.shown)
                bench.machine.restore(start)


class AssumptionTest(unittest.TestCase):
    def test_when_they_are_marked(self):
        def marks(*accesses, idle=0):
            bench = Bench()
            for register, value in accesses[:-1]:
                bench.write(register, value)
            before = bench.machine.assumed
            register, value = accesses[-1]
            if value is None:
                bench.read(register)
            else:
                bench.write(register, value)
            if idle:
                bench.idle(idle)
            return {n for n, count in bench.machine.assumed.items() if count != before.get(n, 0)}

        five, on = ("T00DR", 5), ("T00CR1", STA)
        slow = ("T00CR0", select(3, CONTINUOUS))
        wide = ("TMCR0", MOD)
        for accesses, expected in (
            ((five, on), {31}),
            ((five, ("T00CR0", select(TIMEBASE, 0)), on), {31}),
            ((five, slow, on), {19, 31}),
            ((five, ("T00CR0", select(5, CONTINUOUS)), on), {19, 31}),
            ((five, on, ("T00CR0", 0)), set()),
            ((five, on, ("T00CR0", 1)), set()),  # p. 162 is clear about these bits
            ((five, on, ("T00CR0", 0x10)), {32}),
            ((five, on, ("T00CR0", IFE)), {32}),
            ((five, ("T00CR1", STA | SO)), {31, 32}),
            ((five, ("T00CR1", SO), ("T00CR1", STA | SO)), {31}),
            ((five, ("T00CR1", SO)), set()),
            ((five, on, ("T00CR1", STA | SO)), {32}),
            ((five, on, ("T00CR1", SO)), {32}),
            ((five, on, ("T00CR1", STA | IE)), set()),
            ((five, ("T00DR", None)), {34}),
            ((five, on, ("T00DR", None)), set()),
            ((wide, ("T01DR", 1), five, on), {31}),
            ((("T00DR", 0),), {34}),
            ((("T01DR", 0),), {34}),
            ((wide, ("T01DR", 1), ("T00DR", 0)), {34}),
            ((wide, ("T01DR", 1), five, on, ("T01DR", 0)), {34}),
            ((wide, five), {34}),
            ((("T01DR", 1), wide, five), {34}),
            ((("T01DR", 1), five, wide), set()),
            ((wide, ("T01DR", 1), five), set()),
            ((wide, ("T01DR", 1), five, ("T00DR", 6)), {34}),
            ((wide, ("T01DR", 1), five, ("T01CR0", 1), on), {31, 33}),
            ((wide, ("T01CR1", STA)), {33}),
            ((wide, ("T01CR1", OE)), {33}),
            ((wide, ("T01CR1", IE | SO)), set()),
        ):
            with self.subTest(accesses):
                self.assertEqual(marks(*accesses), expected)
        for mode in (ONE_SHOT, CONTINUOUS, FREE_RUN):
            self.assertEqual(marks(five, ("T00CR0", mode), on, ("T00CR1", STA), idle=5), {30})


if __name__ == "__main__":
    unittest.main()
