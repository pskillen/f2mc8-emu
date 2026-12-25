"""Where the clocks meet the ports: pins across a change of clock, resets and snapshots.

As in tests/test_clock.py, the times are worked out here from the pages of MN702-00009. Each case
is done by a program and by the bench.
"""

import unittest

from examples.keypad import COLUMNS, LABELS, ROWS, Keypad
from f2mc8emu import Machine, StopError
from f2mc8emu.testing import Bench
from tests.test_clock import AWAKE, BY_1, FEED, PLL, START, US, program, state
from tests.test_devices import Follower

# A cycle at 4 MHz over 16, at 4 MHz, and at 4 times that
SLOW, UNDIVIDED, FAST = 4 * US, 250_000, 62_500


class ChangeOfClockTest(unittest.TestCase):
    """P00 is watched and P01 recorded, and one write moves both."""

    LOOPS = 120

    def expected(self, shift, pause):
        """The changes, (time, level).

        The divider changes at once, and the source clock when the PLL is ready, p. 25: here that is
        at the end of the instruction in which it happens, assumption 17. `pause` has the cycles
        between two pairs of writes, in instructions.
        """
        now = START + 4 * SLOW
        changes = [(now, 0)]
        now += 8 * SLOW
        ready, cycle = now + 256 * US, UNDIVIDED
        lengths = [(1, None)] * shift + [(4, 1), (4, 0), *pause] * self.LOOPS
        for cycles, level in lengths:
            now += cycles * cycle
            if level is not None:
                changes.append((now, level))
            if now >= ready:
                cycle = FAST
        self.assertEqual(cycle, FAST)
        return changes

    def check(self, machine, device, expected):
        for pin, way in (("P00", device.told), ("P01", device.batched)):
            changes = [(change.time_ps, change.level) for change in way if change.pin == pin]
            self.assertEqual(changes, expected)
        self.assertEqual(sorted(device.changes, key=lambda change: (change.time_ps, change.pin)),
                         machine.log)

    def attached(self, machine):
        class Watcher(Follower):
            def on_pin(self, m, change):
                assert m.time_ps == change.time_ps  # before anything else happens
                super().on_pin(m, change)

            told = property(lambda self: [c for c in self.calls if not isinstance(c, list)])
            batched = property(lambda self: [c for b in self.calls if isinstance(b, list)
                                             for c in b])

        device = Watcher()
        machine.attach(device, "P00", recorded=["P01"])
        return device

    def test_in_a_program(self):
        # Shifted by a cycle at a time, the change comes in each instruction of the loop.
        for shift in range(12):
            with self.subTest(shift=shift):
                m = Machine(image=program("""
        MOV 0x01,#0x03          ; 4 cycles, as each of these
        MOV 0x06,#0x60          ; PLL times 4
        MOV 0x07,#0x1c          ; selected, and no divider
""" + "        NOP\n" * shift + """
loop:   MOV 0x00,#0x03
        MOV 0x00,#0x00
        JMP loop
"""))
                device = self.attached(m)
                m.run(max_instructions=3 + shift + 3 * self.LOOPS)
                self.check(m, device, self.expected(shift, [(4, None)]))

    def test_on_the_bench(self):
        for shift in range(12):
            with self.subTest(shift=shift):
                bench = Bench()
                device = self.attached(bench.machine)
                bench.write("DDR0", 0x03, cycles=4)
                bench.write("PLLC", 0x60, cycles=4)
                bench.write("SYCC", PLL | BY_1, cycles=4)
                for _ in range(shift):
                    bench.idle(1)
                for _ in range(self.LOOPS):
                    bench.write("PDR0", 0x03, cycles=4)
                    bench.write("PDR0", 0x00, cycles=4)
                    bench.idle(4)
                # Time that passes on the bench has no instructions, so each cycle is one.
                self.check(bench.machine, device, self.expected(shift, [(1, None)] * 4))


SCANNER = """
AIDRL = 0x0FC3
        MOV A,#0xff
        MOV 0x2c,A              ; PUL0
        MOV AIDRL,A
{delay}
        MOV 0x0c,#0x05          ; the watchdog starts, and nothing feeds it
scan:   MOV R1,#0x10            ; the column
        MOV R0,#0
next:   MOV A,R1
        MOV 0x01,A              ; DDR0
        MOV A,0x00
        AND A,#0x0f
        CMP A,#0x0f
        BNE found
        INC R0
        MOV A,R1
        CLRC
        ROLC A
        MOV R1,A
        BNC next
        MOV 0x01,#0
        JMP scan
found:  MOV A,R0
        MOV 0x0180,A            ; the column's number
        MOV 0x01,#0
        JMP scan
"""


class WatchdogInAScanTest(unittest.TestCase):
    """The key 0 is held: its column is P05, which stays an output while the program looks."""

    # P. 104: the first edge of 2^20 cycles after the start sets the watchdog, the second resets.
    # The time-base timer has counted since the waits' end, p. 93.
    MOMENT = AWAKE + 2 * 2**20 * 250_000

    def held(self, machine):
        pad = Keypad(LABELS, COLUMNS, ROWS)
        pad.attach(machine)
        machine.record_pins(*COLUMNS)
        pad.press(machine, "0")
        return pad

    def released(self, machine):
        """What a reset leaves, p. 62 and 85: no output, no pull-up, and no input on port 0."""
        for name in COLUMNS + ROWS:
            pin = machine.pin(name)
            self.assertEqual((pin.output, pin.level), (None, None), name)

    def test_in_a_program(self):
        cut = set()
        for delay in (0, 16, 28):
            with self.subTest(delay=delay):
                m = Machine(image=program(SCANNER.format(delay="        NOP\n" * delay)))
                self.held(m)
                m.run(max_cycles=1000)
                self.assertEqual(m.ram[0x0180], 1)
                del m.log[:]
                stop = m.run(max_cycles=200_000)
                self.assertEqual((stop.reason, stop.detail), ("reset", 2))
                self.assertEqual(m.reset_ps, self.MOMENT)
                self.released(m)
                last = m.log[-1]
                self.assertIsNone(last.level)
                if last.time_ps >= self.MOMENT:
                    # In the middle of a column. The pad has been told, or the row would be low.
                    self.assertEqual((m.log[-2].pin, m.log[-2].level), (last.pin, 0))
                    self.assertLess(last.time_ps - self.MOMENT, 10 * SLOW)
                    cut.add(last.pin)
                # The program starts again, from its beginning, and finds the key as before.
                m.ram[0x0180] = 0xEE
                m.run(max_cycles=1000)
                self.assertEqual(m.ram[0x0180], 1)
                self.assertEqual(m.run(max_cycles=200_000).reason, "reset")
        self.assertEqual(cut, {"P04", "P05"})

    def test_on_the_bench(self):
        bench = Bench()
        pad = self.held(bench.machine)
        for again in range(2):
            begin = bench.time_ps - 7 * SLOW
            bench.write("PUL0", 0xFF)
            bench.write("AIDRL", 0xFF)
            bench.write("WDTC", FEED)
            for column, row in ((0x10, 0x0F), (0x20, 0x07)):
                bench.write("DDR0", column)
                self.assertEqual(bench.read("PDR0") & 0x0F, row)
            self.assertEqual(bench.pin("P03").level, 0)
            with self.assertRaises(StopError) as caught:
                bench.idle(ms=530)
            stop = caught.exception.stop
            self.assertEqual((stop.reason, stop.detail), ("reset", 2))
            self.assertEqual(bench.machine.reset_ps, begin + self.MOMENT - AWAKE)
            self.released(bench.machine)
            last = bench.machine.log[-1]
            self.assertEqual((last.pin, last.level), ("P05", None))
            self.assertEqual(last.time_ps, bench.machine.reset_ps)
            self.assertEqual([bench.read(name) for name in ("DDR0", "PUL0", "AIDRL")], [0, 0, 0])
            self.assertEqual(pad.pressed, {"0"}, again)


class SnapshotTest(unittest.TestCase):
    """A keypad, a trim, and an interrupt that the time-base timer has booked."""

    # 7 cycles of the reset are 112 of the main CR clock, and each cycle after them 16 more. With
    # one coarse step off it has 4 - 0.26 MHz, p. 589. The flag is due at the 2^13th, p. 97.
    LEFT = 2**13 - 112

    def due(self, cycles):
        """When, if the trim changes so many cycles after the start."""
        return START + cycles * SLOW + (self.LEFT - 16 * cycles) * 10**12 // 3_740_000

    def keypad(self, machine):
        pad = Keypad(LABELS, COLUMNS, ROWS)
        pad.attach(machine)
        machine.record_pins("P10")
        return pad

    def test_in_a_program(self):
        image = program("""
        MOVW A,#0x0480          ; 3 cycles
        MOVW SP,A               ; 1
        MOV A,#0xff             ; 2
        MOV 0x2c,A              ; 3: PUL0
        MOV 0x0fc3,A            ; 4: AIDRL
        MOV 0x01,#0x20          ; 4: the second column
        MOV 0x03,#0x01          ; 4: P10 is an output
        MOV 0x7d,#0x3f          ; 4: request 19 has level 0
        MOV 0x0a,#0x4c          ; 4: an interrupt every 2^13 cycles
        SETI                    ; 1
        MOV A,#0x15             ; 2
        MOV 0x0fe4,A            ; 4: one step slower
loop:   JMP loop                ; 4
""", at_19="""MOV 0x02,#0x01          ; 4
        MOV A,0x00              ; the rows
        MOV 0x0180,A
        MOV 0x0a,#0x4c
        MOV 0x02,#0x00
        RETI""")
        trimmed = 3 + 1 + 2 + 3 + 4 + 4 * 4 + 1 + 2 + 4
        # The flag goes up in a pass of the loop, whose end is waited for. The entry takes 9.
        self.assertEqual((self.LEFT - 16 * trimmed) % 64, 16)
        entry = START + trimmed * SLOW + (
            self.LEFT - 16 * trimmed + 48 + 16 * 9) * 10**12 // 3_740_000

        def ends(machine, pad):
            """The interrupt with key 5 and, after a change of the keys, the next one with 8."""
            machine.run_until(pc=0xA000)
            self.assertEqual(machine.time_ps, entry)
            machine.run(max_cycles=60)
            self.assertEqual(machine.ram[0x0180] & 0x0F, 0b1101)
            pad.release(machine, "5")
            pad.press(machine, "8")
            machine.run_until(pc=0xA000)
            machine.run(max_cycles=60)
            self.assertEqual(machine.ram[0x0180] & 0x0F, 0b1011)
            return state(machine), machine.log[:], machine.time_ps, dict(machine.assumed)

        for cycles in (30, trimmed, trimmed + 1, trimmed + 300, trimmed + 460):
            with self.subTest(cycles=cycles):
                m = Machine(image=image)
                pad = self.keypad(m)
                pad.press(m, "5")
                m.run(max_cycles=cycles)
                there = m.snapshot()
                first = ends(m, pad)
                m.restore(there)
                self.assertEqual(pad.pressed, {"5"})
                self.assertTrue(state(m) == there.core)
                self.assertTrue(ends(m, pad) == first)
                other = Machine(image=image, seed=9)
                pad = self.keypad(other)
                other.restore(there)
                self.assertTrue(ends(other, pad) == first)

    def test_on_the_bench(self):
        bench = Bench()
        pad = self.keypad(bench.machine)
        pad.press(bench.machine, "5")
        bench.write("PUL0", 0xFF)
        bench.write("AIDRL", 0xFF)
        bench.write("DDR0", 0x20)
        bench.write("TBTC", 0x4C)
        before = bench.machine.snapshot()
        bench.idle(100)
        bench.write("CRTH", 0x15)
        after = bench.machine.snapshot()

        def ends(bench, due, rows):
            # The last cycle before the flag, and then one more. Accesses take no time.
            bench.run_to(due - 5 * US)
            self.assertLess(bench.time_ps, due)
            self.assertEqual(bench.requests, set())
            self.assertEqual(bench.read("PDR0") & 0x0F, rows)
            bench.run_to(due)
            self.assertEqual((bench.time_ps, bench.requests), (due, {19}))

        for _ in range(2):
            ends(bench, self.due(100), 0b1101)
            pad.release(bench.machine, "5")
            pad.press(bench.machine, "8")
            self.assertEqual(bench.read("PDR0") & 0x0F, 0b1011)
            bench.machine.restore(after)
            # Without the trim it is due as after a reset, and with a later trim in between.
            bench.machine.restore(before)
            self.assertEqual(pad.pressed, {"5"})
            ends(bench, START + self.LEFT * 250_000, 0b1101)
            bench.machine.restore(before)
            bench.idle(200)
            bench.write("CRTH", 0x15)
            ends(bench, self.due(200), 0b1101)
            bench.machine.restore(after)


if __name__ == "__main__":
    unittest.main()
