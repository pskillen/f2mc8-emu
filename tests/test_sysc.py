"""What SYSC decides beyond the ports: when a crystal can run, and whether a reset pulls PF2 low.

As in tests/test_clock.py, the times are worked out here from the pages of MN702-00009. Each rule
is tried by a program and on the bench.
"""

import unittest

from f2mc8emu import Machine, StopError
from f2mc8emu.testing import Bench
from tests.test_clock import (BY_1, BY_16, CRYSTAL, FEED, MAIN, MAIN_CR, PLL, START, SUB_CR, US,
                              crystal_bench, program)
from tests.test_devices import Follower

RUNS_PORTS = 0xC3  # SYSC after a power-on, p. 606
PINS = 46  # the assumption about a crystal without its pins
HZ = 4_000_000
UNDIVIDED = 250_000  # a cycle of the machine clock at 4 MHz
WAIT = 16382 * UNDIVIDED  # of a crystal of 4 MHz after a reset, p. 31
MRDY = 0x40  # in SYCC2, p. 34


class CrystalTest(unittest.TestCase):
    def fast(self, **settings):
        """A bench with a crystal, on the main CR clock without a divider."""
        bench = Bench(crystal_hz=HZ, **settings)
        bench.write("SYCC", MAIN_CR | BY_1)
        return bench

    def refused(self, bench, value, reason, detail):
        before = [bench.read(name) for name in ("SYSC", "SYCC", "SYCC2")]
        with self.assertRaises(StopError) as caught:
            bench.write("SYSC", value)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.register, stop.detail), (reason, "SYSC", detail))
        self.assertEqual([bench.read(name) for name in ("SYSC", "SYCC", "SYCC2")], before)

    def ready_after(self, bench, cycles):
        """MRDY goes up after so many cycles, and not before."""
        bench.idle(cycles - 1)
        self.assertEqual(bench.read("SYCC2") & MRDY, 0)
        bench.idle(1)
        self.assertEqual(bench.read("SYCC2") & MRDY, MRDY)

    def test_in_either_order_on_the_bench(self):
        # p. 34 and 606. Whichever comes last begins the wait.
        for pause in (1, 777, 40_000):
            with self.subTest(pause=pause):
                bench = self.fast()
                bench.write("SYSC", CRYSTAL)
                bench.idle(pause)
                bench.write("SYCC2", 0x07)
                self.ready_after(bench, 16382)
                self.assertNotIn(PINS, bench.machine.assumed)
                bench = self.fast()
                bench.write("SYCC2", 0x07)
                bench.idle(pause)
                self.assertEqual(bench.read("SYCC2"), 0x37)  # on, but not ready
                bench.write("SYSC", CRYSTAL)
                self.ready_after(bench, 16382)
                self.assertEqual(bench.machine.assumed[PINS], 1)

    def test_the_old_clock_runs_on(self):
        # p. 39: SCM says so, and the time that cycles take.
        for first, last in ((("SYSC", CRYSTAL), ("SYCC", MAIN | BY_1)),
                            (("SYCC", MAIN | BY_1), ("SYSC", CRYSTAL))):
            with self.subTest(first=first):
                bench = self.fast()
                bench.write(*first)
                bench.idle(50_000)
                bench.write(*last)
                now = bench.time_ps
                self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xC8, 0x37))
                bench.idle(16381)
                self.assertEqual(bench.read("SYCC"), 0xC8)
                bench.idle(1)
                self.assertEqual(bench.time_ps, now + WAIT)
                self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0x48, 0x66))
                bench.idle(10)  # now of half the crystal's frequency, p. 16
                self.assertEqual(bench.time_ps, now + WAIT + 20 * UNDIVIDED)

    def test_in_either_order_in_a_program(self):
        give, ask = "MOVW A,#0x0083\n MOV 0x0FE8,A", "MOV 0x07,#0x08"
        for first, last, marks in ((give, ask, 0), (ask, give, 1)):
            with self.subTest(last=last):
                m = Machine(crystal_hz=HZ, image=program(f"""
        MOV 0x07,#0x18
        {first}
        MOV R0,#250
pause:  DEC R0
        BNZ pause
        {last}
wait:   MOV A,0x07              ; until SCM is what SCS is
        AND A,#0xe0
        CMP A,#0x40
        BNE wait
        JMP 0x9100
"""))
                m.run_until(pc=0x9100)
                # At most the wait and a pass of the loop after the last of the two writes.
                self.assertLess(WAIT, m.time_ps - START)
                self.assertLess(m.time_ps - START, WAIT + 1000 * US)
                self.assertEqual(m.assumed.get(PINS, 0), marks)

    def test_a_program_that_forgets_sysc_hangs_and_the_report_says_why(self):
        m = Machine(crystal_hz=HZ, image=program("""
        MOV 0x07,#0x08
wait:   MOV A,0x0d
        AND A,#0x40
        BEQ wait
        MOV 0x90,#1
"""))
        self.assertEqual(m.run(max_ms=50).reason, "time")
        self.assertFalse(m.reg.pc >= 0x9009)
        self.assertEqual([item.what for item in m.report().unusual], [PINS])
        self.assertIn("assumption 46: A crystal without its pins", str(m.report()))

    def test_when_it_is_marked(self):
        def marks(*accesses):
            bench = Bench(crystal_hz=HZ)
            for access in accesses:
                bench.write(*access)
            return bench.machine.assumed.get(PINS, 0)

        self.assertEqual(marks(("SYCC2", 0x07)), 1)
        self.assertEqual(marks(("SYCC", MAIN | BY_16)), 1)
        self.assertEqual(marks(("SYCC", MAIN | BY_16), ("SYCC", MAIN | BY_1)), 2)
        self.assertEqual(marks(("SYSC", CRYSTAL), ("SYCC2", 0x07), ("SYCC", MAIN | BY_1)), 0)
        self.assertEqual(marks(("SYSC", CRYSTAL), ("SYSC", RUNS_PORTS)), 0)
        self.assertEqual(marks(("SYSC", CRYSTAL), ("SYCC2", 0x07), ("SYSC", RUNS_PORTS)), 1)
        self.assertEqual(marks(("SYCC2", 0x07), ("SYSC", RUNS_PORTS)), 1)  # no change
        self.assertEqual(marks(("SYCC2", 0x03), ("SYCC", PLL | BY_1), ("PLLC", 0x80)), 0)
        # The main clock is still on, but this write doesn't ask for it.
        self.assertEqual(marks(("SYCC2", 0x07), ("SYCC", MAIN_CR | BY_1)), 1)
        # p. 35: MOSCE has no effect in sub-CR clock mode.
        self.assertEqual(marks(("SYCC", SUB_CR | BY_1), ("SYCC2", 0x07)), 0)

    def test_the_pins_taken_back(self):
        # MOSCE stays, the crystal stops, and with its pins again it is waited for from the start.
        bench = self.fast()
        bench.write("SYSC", CRYSTAL)
        bench.write("SYCC2", 0x07)
        self.ready_after(bench, 16382)
        for pause in (1, 100, 16381):  # and in the middle of a wait
            bench.write("SYSC", RUNS_PORTS)
            self.assertEqual(bench.read("SYCC2"), 0x37)
            bench.idle(20_000)
            self.assertEqual(bench.read("SYCC2"), 0x37)
            bench.write("SYSC", CRYSTAL)
            bench.idle(pause)
            self.assertEqual(bench.read("SYCC2"), 0x37)
        bench.write("SYSC", CRYSTAL)  # no change
        bench.idle(1)
        self.assertEqual(bench.read("SYCC2"), 0x77)
        self.assertEqual(bench.machine.assumed[PINS], 3)  # once each time they were taken

    def test_a_program_that_takes_the_pins_back_hangs_and_the_report_says_why(self):
        m = Machine(crystal_hz=HZ, image=program("""
        MOV A,#0x83
        MOV 0x0fe8,A
        MOV 0x0d,#0x07
        MOV A,#0xc3
        MOV 0x0fe8,A
wait:   MOV A,0x0d
        AND A,#0x40
        BEQ wait
"""))
        self.assertEqual(m.run(max_ms=50).reason, "time")
        self.assertEqual([item.what for item in m.report().unusual], [PINS])

    def test_other_waits_go_on_without_it(self):
        # p. 26: the PLL would be before the crystal, but a wait that has begun is finished.
        bench = self.fast()
        bench.write("SYSC", CRYSTAL)
        bench.write("SYCC2", 0x07)
        bench.idle(100)
        bench.write("PLLC", 0xE0)
        bench.write("SYSC", RUNS_PORTS)
        bench.idle(1023)  # 4,096 cycles of 16 MHz
        self.assertEqual(bench.read("PLLC"), 0xE0)
        bench.idle(1)
        self.assertEqual((bench.read("PLLC"), bench.read("SYCC2")), (0xF0, 0x37))

    def test_the_pins_given_and_taken_in_pll_mode(self):
        # It keeps MOSCE as the program set it, p. 29 and 35.
        bench = self.fast()
        bench.write("PLLC", 0x60)
        bench.write("SYCC", PLL | BY_1)
        bench.idle(1024)  # 4,096 cycles of 16 MHz
        bench.write("SYCC2", 0x07)
        bench.idle(10)
        self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xFC, 0x37))
        for _ in range(2):
            now = bench.time_ps
            bench.write("SYSC", CRYSTAL)
            self.assertEqual(bench.read("SYCC2"), 0x37)
            bench.run_to(now + WAIT - 1000 * US)
            self.assertEqual(bench.read("SYCC2"), 0x37)
            bench.run_to(now + WAIT)
            self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xFC, 0x77))
            bench.write("SYSC", RUNS_PORTS)
            self.assertEqual((bench.read("SYCC"), bench.read("SYCC2")), (0xFC, 0x37))

    def test_no_wait_at_all(self):
        # p. 31: with 0000 in WATR it is 2^1 - 2 cycles, so the write of SYSC itself switches.
        bench = self.fast()
        bench.write("WATR", 0xF0)
        bench.write("SYCC", MAIN | BY_1)
        self.assertEqual(bench.read("SYCC"), 0xC8)
        bench.write("SYSC", CRYSTAL)
        self.assertEqual(bench.read("SYCC"), 0x48)
        now = bench.time_ps
        bench.idle(1)
        self.assertEqual(bench.time_ps, now + 2 * UNDIVIDED)

    def test_the_time_to_wait_can_change_before_the_wait(self):
        # p. 31 forbids it during the wait, and without the pins there is none yet.
        bench = self.fast()
        bench.write("SYCC2", 0x07)
        bench.write("WATR", 0xF8)
        bench.write("SYSC", CRYSTAL)
        with self.assertRaises(StopError) as caught:
            bench.write("WATR", 0xFF)
        self.assertEqual(caught.exception.stop.reason, "reserved-setting")
        self.ready_after(bench, 126)

    def test_a_chip_cant_lose_the_clock_it_runs_on(self):
        bench = self.fast()
        bench.write("SYCC", MAIN | BY_1)
        bench.write("SYSC", RUNS_PORTS)  # nothing is lost yet
        bench.write("SYSC", CRYSTAL)
        self.refused(bench, RUNS_PORTS, "unbuilt-mode", 0x40)  # selected
        bench.idle(16382)
        self.assertEqual(bench.read("SYCC"), 0x48)
        self.refused(bench, RUNS_PORTS, "unbuilt-mode", 0x40)  # it runs
        bench.write("SYSC", CRYSTAL & 0x3F | 0x04)  # the other bits are free
        bench.write("SYCC", MAIN_CR | BY_1)
        self.assertEqual(bench.read("SYCC"), 0x58)
        self.refused(bench, RUNS_PORTS, "unbuilt-mode", 0x40)  # it still runs
        bench.idle(512)  # 1,024 cycles of the main CR clock, at half of its frequency
        self.assertEqual(bench.read("SYCC"), 0xD8)
        bench.write("SYSC", RUNS_PORTS)

    def test_the_wait_ends_inside_the_write(self):
        # The write of SYSC takes 4 cycles. Wherever the wait ends, the answer is the same.
        for select, allowed in (("MOV 0x0d,#0x07", True), ("MOV 0x07,#0x08", False)):
            for shift in range(8):
                with self.subTest(select=select, shift=shift):
                    m = Machine(crystal_hz=HZ, image=program(f"""
        MOV 0x07,#0x18
        MOV 0x05,#0xf5          ; 14 cycles
        MOV A,#0x83
        MOV 0x0fe8,A
        MOV A,#0xc3
        {select}
""" + "        NOP\n" * (6 + shift) + """
        MOV 0x0fe8,A
done:   JMP done
"""))
                    stop = m.run(max_cycles=200)
                    if allowed:
                        self.assertEqual(stop.reason, "cycle-limit")
                    else:
                        self.assertEqual((stop.reason, stop.register, stop.detail),
                                         ("unbuilt-mode", "SYSC", 0x40))

    def test_a_reset_takes_the_pins_back(self):
        # p. 606: bit 6 is 1 after each of them. The chip starts on the main CR clock, p. 39.
        for cause in ("power-on", "pin", "software"):
            with self.subTest(cause=cause):
                bench = self.fast()
                bench.write("SYSC", CRYSTAL)
                bench.write("SYCC", MAIN | BY_1)
                bench.idle(20_000)
                self.assertEqual(bench.read("SYCC"), 0x48)
                if cause == "software":
                    bench.write("STBC", 0x10, allow="reset")
                else:
                    bench.reset(cause)
                self.assertEqual((bench.read("SYSC"), bench.read("SYCC"), bench.read("SYCC2")),
                                 (RUNS_PORTS, 0xDB, 0x33))
                bench.write("SYCC", MAIN | BY_1)
                bench.idle(50_000)
                self.assertEqual(bench.read("SYCC"), 0xC8)
                self.assertEqual(bench.machine.assumed[PINS], 1)

    def test_snapshots_while_it_waits(self):
        # Before it has its pins, after that, and at the change of the clock.
        source = """
        MOV 0x07,#0x18
        MOV 0x05,#0xf8          ; 126 cycles
        MOV 0x07,#0x08
        MOV 0x0a,#0x48
        MOV A,#0x83
        MOV 0x0fe8,A
count:  INCW A
        MOV 0x90,A
        JMP count
"""
        straight = Machine(crystal_hz=HZ, image=program(source))
        taken = []
        for _ in range(80):
            taken.append(straight.snapshot())
            straight.run(max_instructions=1)
        for number, snapshot in enumerate(taken):
            other = Machine(crystal_hz=HZ, image=program(source))
            other.restore(snapshot)
            for _ in range(80 - number):
                other.run(max_instructions=1)
            self.assertEqual((other.time_ps, other.reg.a, other.reg.pc, other.assumed),
                             (straight.time_ps, straight.reg.a, straight.reg.pc, straight.assumed))
            self.assertEqual(other.snapshot().core, straight.snapshot().core)

    def test_every_value_in_every_mode(self):
        def running(*accesses, idle=20_000):
            bench = self.fast()
            for access in accesses:
                bench.write(*access)
            bench.idle(idle)
            return bench

        give = "SYSC", CRYSTAL
        cases = {
            "main CR": (running(), 0xD8, False, False),
            "PLL": (running(("PLLC", 0x60), ("SYCC", PLL | BY_1)), 0xFC, False, False),
            "sub-CR": (running(("SYCC", SUB_CR | BY_1), idle=5), 0x90, False, False),
            "main CR, crystal ready": (running(give, ("SYCC2", 0x07)), 0xD8, True, False),
            "main CR, crystal on without pins": (running(("SYCC2", 0x07)), 0xD8, False, False),
            "main": (running(give, ("SYCC", MAIN | BY_1)), 0x48, True, True),
            "main, still waited for": (running(give, ("SYCC", MAIN | BY_1), idle=9), 0xC8, False,
                                       True),
            "main, without pins": (running(("SYCC", MAIN | BY_1)), 0xC8, False, False),
        }
        for name, (bench, sycc, ready, held) in cases.items():
            self.assertEqual(bench.read("SYCC"), sycc, name)
            start = bench.machine.snapshot()
            for value in range(0x100):
                with self.subTest(name, value=f"{value:02x}"):
                    bench.machine.restore(start)
                    wrong = ("reserved-setting", value & 0x30) if value & 0x30 else (
                        "unbuilt-mode", 0x40) if held and value & 0x40 else None
                    if wrong:
                        self.refused(bench, value, *wrong)
                        continue
                    bench.write("SYSC", value)
                    self.assertEqual((bench.read("SYSC"), bench.read("SYCC")), (value, sycc))
                    self.assertEqual(bool(bench.read("SYCC2") & MRDY),
                                     ready and not value & 0x40)

    def test_the_subclock_stops_whatever_bit_7_is(self):
        # p. 606 has the same for PG1 and PG2, but there is no subclock that could wait for them.
        for value in (0xC3, 0x43, 0x03, 0x83):
            bench = Bench(crystal_hz=HZ)
            bench.write("SYSC", value)
            for register, wanted in (("SYCC", 0x03), ("SYCC2", 0x0B)):
                with self.assertRaises(StopError) as caught:
                    bench.write(register, wanted)
                self.assertEqual(caught.exception.stop.reason, "unbuilt-mode")

    def test_the_port_at_the_crystals_pins(self):
        # 002-04627 p. 12: neither its outputs nor its inputs are connected. The latch works.
        m = Machine(image=program("""
        MOV A,#0x83
        MOV 0x0fe8,A
        MOV A,0x28              ; inputs
        MOV 0x90,A
        SETB 0x28:0
        SETB 0x28:1
        MOV A,0x28              ; still the pins
        MOV 0x91,A
        MOV 0x29,#0x03
        MOV A,0x28              ; the latch
        MOV 0x92,A
        CLRB 0x28:1
        MOV A,0x28
        MOV 0x93,A
        MOV A,#0xc3
        MOV 0x0fe8,A            ; and now it is driven
done:   JMP done
"""))
        for name, level in (("PF0", 1), ("PF1", 1), ("PF2", 0)):
            m.pin(name).pull(level)
        m.run(max_instructions=14)
        self.assertEqual((m.pin("PF0").output, m.pin("PF1").output), (None, None))
        m.run(max_instructions=5)
        self.assertEqual((m.pin("PF0").output, m.pin("PF1").output), (1, 0))
        self.assertEqual(list(m.ram[0x90:0x94]), [0, 0, 3, 1])
        bench = crystal_bench()
        bench.pin("PF0").pull(1)
        bench.pin("PF1").pull(1)
        bench.pin("PF2").pull(0)
        bench.write("PDRF", 0x03)
        self.assertEqual((bench.read("PDRF"), bench.read("PDRF", rmw=True)), (0, 3))
        bench.write("DDRF", 0x03)
        self.assertEqual((bench.read("PDRF"), bench.pin("PF0").output), (3, None))


class ResetOutputTest(unittest.TestCase):
    """PF2 is low from the reset, which acts at the end of an instruction, to the end of the waits.

    P. 63 and 607. These are 256 µs, or 576 µs after a power-on or without the sub-CR clock. The 7
    cycles of the reset itself come after them.
    """

    def moves(self, machine):
        return [(change.time_ps, change.level) for change in machine.log if change.pin == "PF2"]

    def do(self, bench, cause):
        """Makes a reset. Gives the time at which it acts."""
        if cause == "watchdog":
            bench.write("SYCC", MAIN_CR | BY_1)
            bench.write("WDTC", FEED)
            bench.idle(ms=600, allow="reset")
            return bench.machine.reset_ps
        now = bench.time_ps
        if cause == "software":
            bench.write("STBC", 0x10, cycles=4, allow="reset")
            return now + 4 * 4 * US
        bench.reset(cause)
        return now

    def test_which_resets_and_which_bits(self):
        for chip in ("mb95f636k", "mb95f636h"):
            for bits in range(4):
                for cause in ("power-on", "pin", "software", "watchdog"):
                    with self.subTest(chip=chip, bits=bits, cause=cause):
                        bench = Bench(chip)
                        bench.write("PDRF", 0x04)  # p. 607: before bit 0 changes
                        bench.write("SYSC", 0xC0 | bits)
                        bench.machine.record_pins("PF2")
                        begin = self.do(bench, cause)
                        end = begin + (576 if cause == "power-on" else 256) * US
                        self.assertEqual(bench.time_ps, end + 28 * US)
                        # Only a power-on sets the two bits, and before it pulls the pin low.
                        self.assertEqual(bench.read("SYSC"),
                                         0xC3 if cause == "power-on" else 0xC0 | bits)
                        is_reset_pin = bits & 1 or chip.endswith("h")
                        low = cause == "power-on" or cause != "pin" and bits & 2 and is_reset_pin
                        self.assertEqual(self.moves(bench.machine),
                                         [(begin, 0), (end, None)] if low else [])
                        self.assertIsNone(bench.pin("PF2").output)
                        self.assertEqual(bench.machine.assumed.get(45, 0), 1 if low else 0)
                        self.assertEqual(bench.machine.assumed.get(47, 0),
                                         1 if low and cause != "power-on" and bits == 2 else 0)

    def test_as_long_as_the_waits(self):
        # p. 25 and 63
        for main, sub, off in ((3_920_000, 100_000, False), (4_200_000, 50_000, True),
                               (4_000_000, 150_000, True)):
            bench = Bench(main_cr_hz=main, sub_cr_hz=sub)
            bench.machine.record_pins("PF2")
            if off:
                bench.write("SYCC2", 0x01)
            begin = bench.time_ps
            bench.write("STBC", 0x10, allow="reset")
            waits = 1024 * 10**12 // main + (32 * 10**12 // sub if off else 0)
            self.assertEqual(self.moves(bench.machine), [(begin, 0), (begin + waits, None)])

    def test_a_program_that_resets_itself(self):
        m = Machine(image=program("NOP\nMOV 0x08,#0x10\nNOP"))
        m.record_pins("PF2")
        for _ in range(3):  # its bits are still there, so it goes low each time
            m.log.clear()
            begin = m.time_ps + 5 * 4 * US
            self.assertEqual(m.run(max_cycles=100).reason, "reset")
            self.assertEqual(self.moves(m), [(begin, 0), (begin + 256 * US, None)])

    def test_a_watchdog_inside_an_instruction(self):
        # The pin goes low when all others are released: at the end of the instruction.
        late = set()
        for shift in range(5):
            m = Machine(image=program("MOV 0x01,#1\nMOV 0x0c,#5\n" + "NOP\n" * shift + """
loop:   MOV 0x90,#1
        JMP loop
"""))
            m.record_pins("PF2", "P00")
            stop = m.run(max_ms=600)
            self.assertEqual((stop.reason, stop.detail), ("reset", 2))
            (_, driven), (released, none) = [(change.time_ps, change.level) for change in m.log
                                             if change.pin == "P00"]
            self.assertEqual((driven, none), (0, None))
            self.assertEqual(self.moves(m), [(released, 0), (released + 256 * US, None)])
            self.assertEqual(m.time_ps, released + 284 * US)
            late.add(released - m.reset_ps)
        self.assertGreater(len(late), 1)
        self.assertTrue(all(0 <= time < 4 * 4 * US for time in late))

    def test_a_device_is_told(self):
        m = Machine(image=program("MOV 0x08,#0x10"))
        both, listed = Follower(), Follower()
        m.attach(both, "PF2")
        m.attach(listed, recorded=["PF2"])
        begin = m.time_ps + 4 * 4 * US
        self.assertEqual(m.run(max_cycles=100).reason, "reset")
        wanted = [(begin, "PF2", 0), (begin + 256 * US, "PF2", None)]
        for device in (both, listed):
            self.assertEqual([(c.time_ps, c.pin, c.level) for c in device.changes], wanted)
        m.reset()
        self.assertEqual([c.level for c in both.changes], [0, None, 0, None])

    def test_a_board_that_holds_it_high(self):
        m = Machine(image=program("MOV 0x08,#0x10"))
        m.pin("PF2").drive(1)
        self.assertEqual(m.run(max_cycles=100).reason, "reset")
        stop = m.run(max_cycles=100)
        self.assertEqual((stop.reason, stop.pin), ("pin-conflict", "PF2"))
        for cause, bad in (("power-on", True), ("pin", False)):
            bench = Bench()
            bench.pin("PF2").drive(1)
            bench.reset(cause)
            if bad:
                with self.assertRaises(StopError) as caught:
                    bench.idle(1)
                self.assertEqual(caught.exception.stop.reason, "pin-conflict")
            bench.idle(1)  # it is over, and told once

    def test_a_board_that_meets_it_in_the_middle(self):
        # A driver to the supply that comes and goes during the waits. (from, to, short)
        for on, off, short in ((0, 256, True), (10, 11, True), (255, 300, True), (256, 300, False),
                               (-50, 0, False), (-50, 1, True)):
            for by_program in (True, False):
                with self.subTest(on=on, off=off, by_program=by_program):
                    bench = Bench(image=program("NOP\n" * 20 + "MOV 0x08,#0x10"))
                    m = bench.machine
                    begin = m.time_ps + 24 * 4 * US
                    m.pin("PF2").drive(1, at=begin + on * US)
                    m.pin("PF2").release(at=begin + off * US)
                    if by_program:
                        self.assertEqual(m.run(max_cycles=100).reason, "reset")
                        self.assertEqual(m.run(max_cycles=15).reason,
                                         "pin-conflict" if short else "cycle-limit")
                        continue
                    bench.idle(20)
                    bench.write("STBC", 0x10, cycles=4, allow="reset")
                    if short:
                        with self.assertRaises(StopError) as caught:
                            bench.idle(15)
                        self.assertEqual(caught.exception.stop.pin, "PF2")
                    bench.idle(15)

    def test_a_board_that_agrees(self):
        # A resistor, or a driver to ground: no trouble, and afterwards the level is the board's.
        for how, level in (("pull", 1), ("pull", 0), ("drive", 0)):
            bench = Bench()
            getattr(bench.pin("PF2"), how)(level)
            for cause in ("power-on", "software"):
                self.do(bench, cause)
                bench.idle(1)
                self.assertEqual((bench.pin("PF2").output, bench.pin("PF2").level), (None, level))
            self.assertEqual(bench.machine.assumed[45], 2)

    def test_it_is_marked_only_if_somebody_can_see_it(self):
        def marks(prepare):
            bench = Bench()
            prepare(bench)
            bench.reset("power-on")
            return bench.machine.assumed.get(45, 0)

        self.assertEqual(marks(lambda bench: None), 0)
        self.assertEqual(marks(lambda bench: bench.machine.record_pins("PF1")), 0)
        self.assertEqual(marks(lambda bench: bench.machine.record_pins("PF2")), 1)
        self.assertEqual(marks(lambda bench: bench.machine.attach(Follower(), "PF2")), 1)
        self.assertEqual(marks(lambda bench: bench.pin("PF2").pull(1)), 1)
        self.assertEqual(marks(lambda bench: bench.wire("PF2", "P00")), 1)

    def test_a_board_that_first_touches_it_during_the_output(self):
        # Then what the board meets depends on the length, and after the end it doesn't.
        end = 256 * US
        for how, level in (("drive", 1), ("drive", 0), ("pull", 1), ("pull", 0)):
            for pin, at, marked in (("PF2", 0, 1), ("PF2", 100 * US, 1), ("PF2", end - 1, 1),
                                    ("PF2", end, 0), ("PF2", end + 1, 0), ("PF2", 300 * US, 0),
                                    ("PF1", 100 * US, 0), ("P02", 100 * US, 0)):
                with self.subTest(how=how, level=level, pin=pin, at=at):
                    m = Machine(image=program("NOP\n" * 20 + "MOV 0x08,#0x10"))
                    begin = m.time_ps + 24 * 4 * US
                    m.pin("P00").pull(1, at=begin + 50 * US)  # another change comes first
                    getattr(m.pin(pin), how)(level, at=begin + at)
                    m.pin(pin).release(at=begin + at + 20 * US)
                    self.assertEqual(m.run(max_cycles=100).reason, "reset")
                    short = marked and (how, level) == ("drive", 1)
                    self.assertEqual(m.run(max_cycles=15).reason,
                                     "pin-conflict" if short else "cycle-limit")
                    self.assertEqual(m.assumed.get(45, 0), marked)

    def test_a_board_that_touches_it_on_a_member_with_h(self):
        for at, marked in ((100, 1), (300, 0)):
            bench = Bench("mb95f636h")
            bench.write("PDRF", 0x04)
            bench.write("SYSC", 0xC2)
            bench.pin("PF2").drive(0, at=bench.time_ps + at * US)
            bench.write("STBC", 0x10, allow="reset")
            self.assertEqual((bench.machine.assumed.get(45, 0), bench.machine.assumed.get(47, 0)),
                             (marked, marked))

    def test_what_the_port_did_before(self):
        # The port drives PF2 low. A power-on makes it the reset pin, and it stays low; another
        # reset leaves it a port pin, which is released as all others.
        for cause, stays in (("power-on", True), ("software", False)):
            bench = Bench()
            bench.machine.record_pins("PF2")
            bench.write("PDRF", 0x04)
            bench.write("SYSC", 0xC2)
            bench.write("PDRF", 0x00)
            bench.write("DDRF", 0x04)
            now = bench.time_ps
            begin = self.do(bench, cause)
            self.assertEqual(self.moves(bench.machine),
                             [(now, 0), (begin + 576 * US if stays else begin, None)])
            # And during a reset the data and direction of the port don't matter, 002-04627 p. 52.
            for data, direction in ((0, 0), (0, 4), (4, 0), (4, 4)):
                bench = Bench()
                bench.write("PDRF", data)
                bench.write("DDRF", direction)
                bench.machine.record_pins("PF2")
                begin = self.do(bench, "software")
                self.assertEqual(self.moves(bench.machine), [(begin, 0), (begin + 256 * US, None)])

    def test_snapshots_around_a_reset(self):
        # With trouble that isn't told yet, and a change of the board that comes in the waits.
        image = program("""
        MOV 0x01,#0x01
        MOV R0,#3
more:   MOV 0x00,#0x01
        MOV 0x00,#0x00
        DEC R0
        BNZ more
        MOV 0x08,#0x10
""")
        def go(m):
            return m.run(max_instructions=1).reason

        straight = Machine(image=image)
        straight.record_pins("PF2", "P00")
        straight.pin("PF2").pull(1)
        for n in range(4):
            straight.pin("PF2").drive(1, at=straight.time_ps + (300 * n + 250) * US)
            straight.pin("PF2").release(at=straight.time_ps + (300 * n + 290) * US)
        taken, ways = [], []
        for _ in range(60):
            taken.append(straight.snapshot())
            ways.append(go(straight))
        self.assertIn("reset", ways)
        self.assertIn("pin-conflict", ways)
        self.assertGreater(len(self.moves(straight)), 3)
        for number, snapshot in enumerate(taken):
            other = Machine(image=image)
            other.restore(snapshot)
            self.assertEqual([go(other) for _ in ways[number:]], ways[number:])
            self.assertEqual(other.log, straight.log)
            self.assertEqual(other.snapshot().core, straight.snapshot().core)


if __name__ == "__main__":
    unittest.main()
