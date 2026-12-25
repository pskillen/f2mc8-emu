"""Time, events, interrupts, sleep and resets, on a chip that has a block for such tests.

Chip "test" has port 0, the interrupt levels and two test blocks, at 0010 and 0020. A block has
these registers:

    +0, +1  a delay in clock cycles, high byte first
    +2..+5  slots 0 to 3. A write with bit 7 books an event after the delay: bits 6-4 say what
            happens, bit 3 repeats it, and bits 2-0 choose the machine clock divided by 1 to 32.
            An event that isn't repeated clears bit 7. A write without it takes the slot back.
    +6      which of its two request lines are up; writing a 1 lowers one
    +7      how many events there were; reading it clears it
    +8      a command: 1 sleep, 2 reset

The lines of the first block are requests 2 and 9, those of the second 5 and 9.
"""

import ctypes
import random
import unittest
from fractions import Fraction

from f2mc8emu import Machine, PinChange, StopError
from f2mc8emu import _library as lib
from f2mc8emu.asm import assemble

CYCLE = 4_000_000  # of the machine clock after a reset, in ps: 16 at 4 MHz
AWAKE = 576_000_000  # a power-on waits so long: 32 cycles at 100 kHz, then 1,024 at 4 MHz
AWAKE_AT_3_MHZ = 320_000_000 + 1024 * 10**12 // 3_000_001  # with a main clock of 3,000,001 Hz
RESET = 7  # cycles

COUNT, RAISE, RAISE_9, TOGGLE, RESTART = 0x80, 0x90, 0xA0, 0xB0, 0xC0  # what a slot does
AGAIN = 0x08

VECTORS = """
        .org 0xffe8
        .dw on9
        .org 0xfff0
        .dw on5
        .org 0xfff6
        .dw on2
        .org 0xfffd
        .db 0
        .dw 0x9000
"""
ROUTINES = """
        .org 0xa000
on2:    RETI
on5:    RETI
on9:    RETI
"""


def chip(source, routines=ROUTINES, **more):
    """The test chip with a program at 9000."""
    text = f"        .org 0x9000\n{source}\n{routines}{VECTORS}"
    return Machine("test", assemble(text), **more)


def at(cycle):
    """The time of a cycle after a power-on."""
    return AWAKE + CYCLE * cycle


def pins(m):
    """What moved and when, in cycles since the end of the power-on's wait."""
    return [(entry.pin, Fraction(entry.time_ps - AWAKE, CYCLE)) for entry in m.log]


class TimeTest(unittest.TestCase):
    def test_a_reset_waits_for_the_oscillators(self):
        # MN702-00009 p. 24-25 and 64: 32 cycles of one, then 1,024 of the other.
        m = chip("NOP\nNOP")
        self.assertEqual(m.time_ps, 320_000_000 + 256_000_000 + 7 * CYCLE)
        m.reset("pin")
        self.assertEqual(m.time_ps, 320_000_000 + 2 * 256_000_000 + 14 * CYCLE)
        self.assertEqual(m.run(max_instructions=1).time_ps, m.time_ps)
        m = chip("NOP", main_cr_hz=8_000_000, sub_cr_hz=200_000)
        self.assertEqual(m.time_ps, 160_000_000 + 128_000_000 + 7 * CYCLE // 2)

    def test_it_is_a_sum_of_exact_cycles(self):
        # Fractions are a second way to do it, which shares nothing with the core.
        rand = random.Random(39)
        for _ in range(1000):
            main, sub = rand.randint(10**6, 10**8), rand.randint(10**4, 10**6)
            m = chip("MOVW A,0x9000\nDIVU A\nNOP\nJMP 0x9000", main_cr_hz=main, sub_cr_hz=sub,
                     time_from=rand.choice(("table", "extras")))
            wait = 1024 * 10**12 // main + 32 * 10**12 // sub
            tick = Fraction(16 * 10**12, main)
            extras = "extras" in "".join(m.report().settings)
            for _ in range(3):
                m.run(max_cycles=rand.randint(1, 3000))
                cycles = m.cycles_with_extras if extras else m.cycles
                self.assertEqual(m.time_ps, wait + tick * cycles // 1, (main, sub))

    def test_a_second_reset_starts_a_new_sum(self):
        # What was left of a picosecond before it is gone.
        main, wait = 3_000_001, 1024 * 10**12 // 3_000_001
        for cycles in range(1, 30):
            m = chip("loop: INCW A\nJMP loop", main_cr_hz=main)
            before = m.run(max_cycles=cycles).time_ps
            for _ in range(2):
                m.reset("pin")
                self.assertEqual(m.time_ps, before + wait + RESET * 16 * 10**12 // main)
                before = m.time_ps

    def test_a_long_run_loses_nothing(self):
        # Four million remainders of 1/3 ps and more.
        m = chip("loop: JMP loop", main_cr_hz=3_000_001)
        m.run(max_cycles=16_000_000)
        self.assertEqual(
            m.time_ps, AWAKE_AT_3_MHZ + 16 * 10**12 * m.cycles // 3_000_001)

    def test_the_two_counts(self):
        ends = {}
        for name in ("table", "extras"):
            m = chip("MOV 0x11,#200\nMOV 0x12,#0xb0\nloop: INCW A\nJMP loop", time_from=name)
            m.record_pins("PA0")
            m.run(max_cycles=1000)
            ends[name] = m.log[0].time_ps, m.log[0].cycles
            self.assertIn(f"time from {name}", m.report().settings)
        # The event comes at the same time after the write, but less code has run by then.
        self.assertEqual(ends["table"][0], at(RESET + 8 + 200))
        self.assertEqual(ends["extras"][0], at(RESET + 8 + 4 + 200))  # each MOV has two extras
        self.assertLess(ends["extras"][1], ends["table"][1])

    def test_running_for_a_time(self):
        m = chip("loop: DIVU A\nJMP loop")
        m.reg.a = 1
        m.note("divide-by-zero")
        before = m.time_ps
        stop = m.run_for(ms=1)
        self.assertEqual((stop.reason, stop.trouble), ("time", False))
        self.assertIn(m.time_ps - before - 10**9, range(17 * CYCLE))
        before = m.time_ps
        self.assertEqual(m.run(max_ms=0.0005).time_ps - before, 17 * CYCLE)  # one instruction
        before = m.time_ps
        self.assertEqual(m.run(max_ms=Fraction(3, 10**9), max_cycles=1).reason, "cycle-limit")
        self.assertEqual(m.run(max_ms=50, max_cycles=10).reason, "cycle-limit")
        self.assertEqual(m.run(max_ms=50, max_instructions=2).reason, "instruction-limit")
        with self.assertRaisesRegex(StopError, r"limit was reached, .* ms since.*instead of reach"):
            m._expect(m.run(max_ms=1), ("pc",), "reaching 1000")
        self.assertEqual(m.report().unusual[0].what, 6)

    def test_arguments(self):
        m = chip("NOP")
        for ms in (0, -1, "1", True, float("nan"), float("inf")):
            with self.subTest(ms), self.assertRaisesRegex(ValueError, "above 0"):
                m.run_for(ms=ms)
        with self.assertRaisesRegex(ValueError, "213 days"):
            m.run_for(ms=10**11)
        for wrong in ({}, {"cycles": 1, "ms": 1}):
            with self.assertRaisesRegex(ValueError, "either cycles or ms"):
                m.run_for(**wrong)
        for wrong in (
            {"time_from": "both"}, {"main_cr_hz": 0}, {"main_cr_hz": 4e6}, {"sub_cr_hz": 10**9},
            {"main_cr_hz": 2**64}, {"sub_cr_hz": True},
        ):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, next(iter(wrong))):
                chip("NOP", **wrong)

    def test_the_bare_processor_keeps_none(self):
        m = Machine("cpu")
        self.assertIsNone(m.time_ps)
        self.assertNotRegex(str(m.report()), r"(?m)^  time|time from")
        for use in (lambda: m.run_for(ms=1), lambda: m.at(0, print),
                    lambda: Machine("cpu", time_from="table"),
                    lambda: Machine("cpu", main_cr_hz=4_000_000)):
            with self.assertRaisesRegex(ValueError, "keeps no time"):
                use()

    def test_the_prescaler_runs_from_the_reset(self):
        # Its edges are at multiples of its period, whenever a block starts to count.
        for select in range(6):
            for wait in range(5):
                m = chip("NOP\n" * wait + f"MOV 0x11,#3\nMOV 0x12,#{TOGGLE + AGAIN + select}\n"
                         "loop: JMP loop")
                m.record_pins("PA0")
                m.run(max_cycles=400)
                period = 1 << select
                first = (RESET + wait + 8) // period * period + 3 * period
                wanted = [first + 3 * period * n for n in range(3)]
                self.assertEqual([time for _, time in pins(m)][:3], wanted, (select, wait))
                # After another reset they start again, whatever has run before.
                m.reset("pin")
                m.log.clear()
                start = m.time_ps - RESET * CYCLE
                m.run(max_cycles=400)
                self.assertEqual([(entry.time_ps - start) // CYCLE for entry in m.log][:3], wanted)


class OrderTest(unittest.TestCase):
    """What happens between two steps, in the order that include/f2mc8.h gives."""

    def test_an_event_a_write_and_an_event_at_the_same_time(self):
        m = chip(f"""
            MOV 0x01,#1             ; P00 is an output
            MOV 0x11,#10
            MOV 0x12,#{TOGGLE}      ; ends at cycle 19
            MOV 0x11,#4
            MOV 0x13,#{TOGGLE}
            MOV 0x00,#1             ; ends at cycle 31
        """)
        m.record_pins("PA0", "PA1", "P00")
        m.run(max_instructions=6)
        self.assertEqual(pins(m), [("P00", 11), ("PA0", 29), ("P00", 31), ("PA1", 31)])
        # The counts are those of the boundary, and PC tells who did it.
        self.assertEqual([entry.cycles for entry in m.log[1:]], [31, 31, 31])
        self.assertEqual([entry.pc for entry in m.log[1:]], [0x9012, 0x900F, 0x9012])

    def test_at_one_time_the_order_of_booking_doesnt_matter(self):
        m = chip(f"""
            MOV 0x21,#36
            MOV 0x23,#{TOGGLE}      ; due 36 cycles after its end
            MOV 0x21,#28
            MOV 0x22,#{TOGGLE}      ; 8 cycles later
            MOV 0x11,#20
            MOV 0x13,#{TOGGLE}
            MOV 0x11,#12
            MOV 0x12,#{TOGGLE}
            NOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP
        """)
        m.record_pins("PA0", "PA1", "PB0", "PB1")
        m.run(max_instructions=19)
        self.assertEqual(m.log, [])
        m.run(max_instructions=1)
        self.assertEqual(pins(m), [("PA0", 51), ("PA1", 51), ("PB0", 51), ("PB1", 51)])

    def test_the_earliest_goes_first(self):
        # All inside one instruction, and the first one three more times.
        m = chip(f"""
            MOVW A,#1
            MOV 0x11,#12
            MOV 0x12,#{TOGGLE}      ; ends at 18, due at 30
            MOV 0x11,#5
            MOV 0x13,#{TOGGLE + AGAIN}      ; ends at 26, due at 31, 36, 41
            DIVU A                  ; from 26 to 43
        """)
        m.record_pins("PA0", "PA1")
        m.run(max_instructions=5)
        self.assertEqual(m.log, [])
        m.run(max_instructions=1)
        self.assertEqual(pins(m), [("PA0", 30), ("PA1", 31), ("PA1", 36), ("PA1", 41)])
        self.assertEqual([entry.level for entry in m.log], [1, 1, 0, 1])
        self.assertEqual({entry.pc for entry in m.log}, {0x9010})

    def test_events_have_exact_times(self):
        # A cycle isn't a whole number of picoseconds here, and each event comes in the past.
        hertz = 3_000_001
        for select in (0, 1, 2):
            m = chip(f"MOVW A,#1\nMOV 0x11,#2\nMOV 0x12,#{TOGGLE + AGAIN + select}\n"
                     "loop: DIVU A\nJMP loop", main_cr_hz=hertz)
            m.note("divide-by-zero")
            m.record_pins("PA0")
            m.run(max_cycles=5000)
            period = 2 << select
            first = (RESET + 11 >> select << select) + period
            wait = AWAKE_AT_3_MHZ
            self.assertGreater(len(m.log), 500)
            self.assertEqual(
                [entry.time_ps for entry in m.log],
                [wait + 16 * 10**12 * (first + period * n) // hertz for n in range(len(m.log))])

    def test_reads_see_the_chip_as_it_was_before_the_step(self):
        m = chip(f"MOV 0x11,#2\nMOV 0x12,#{COUNT}\nMOV A,0x17\nMOV A,0x17")
        m.run(max_instructions=2)
        self.assertEqual(m.assumed, {})
        m.run(max_instructions=1)  # the event falls into it
        self.assertEqual((m.reg.a & 0xFF, m.assumed), (0, {16: 1}))
        m.run(max_instructions=1)
        self.assertEqual((m.reg.a & 0xFF, m.assumed), (1, {16: 1}))
        # That it falls into some other instruction is no assumption.
        m = chip(f"MOV 0x11,#2\nMOV 0x12,#{COUNT}\nMOV A,0x27\nMOV A,0x17")
        m.run(max_instructions=4)
        self.assertEqual((m.reg.a & 0xFF, m.assumed), (1, {}))

    def test_a_write_acts_at_the_end(self):
        # An event before that has happened when it comes; one at the very end is taken back.
        for delay, count, assumed in (
            (1, 1, {16: 1}), (3, 1, {16: 1}), (4, 0, {16: 1}), (5, 0, {}),
        ):
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#{COUNT}\nMOV 0x12,#0\nNOP\nNOP\nMOV A,0x17")
            m.run(max_instructions=6)
            self.assertEqual((m.reg.a & 0xFF, m.assumed), (count, assumed), delay)

    def test_a_write_to_another_register_of_the_block(self):
        # It neither reads anything nor takes the event back, but it might have come first.
        for block, assumed in ((0x11, {16: 1}), (0x21, {})):
            m = chip(f"MOV 0x11,#2\nMOV 0x12,#{COUNT}\nMOV 0x{block:02x},#9\nNOP")
            m.run(max_instructions=4)
            self.assertEqual(m.assumed, assumed)

    def test_a_flag_that_is_raised_while_it_is_cleared(self):
        # MOV takes 4 cycles: up to its end the flag goes up first, and is lost.
        for delay, lines in ((3, 0), (4, 1), (5, 1)):
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#{RAISE}\nMOV 0x16,#1\nNOP\nMOV A,0x16")
            m.run(max_instructions=5)
            self.assertEqual(m.reg.a, lines, delay)

    def test_a_watchdog_that_is_fed_too_late(self):
        for delay in (1, 3, 4):
            m = chip(f"MOV 0x01,#1\nMOV 0x11,#{delay}\nMOV 0x12,#{RESTART}\nMOV 0x12,#0\n"
                     "loop: JMP loop")
            m.log_register(0x12)
            stop = m.run(max_instructions=4)
            if delay == 4:
                self.assertEqual((stop.reason, len(m.log)), ("instruction-limit", 2))
                self.assertEqual(m.run(max_cycles=20).reason, "cycle-limit")
                continue
            self.assertEqual((stop.reason, stop.detail), ("reset", 2))
            self.assertEqual([entry.value for entry in m.log], [RESTART])  # the feeding is lost
            # The reset itself comes when the instruction has ended.
            self.assertEqual(stop.cycles, RESET + 16 + RESET)

    def test_when_the_reset_was(self):
        # Inside DIVU, 17 cycles: by a pin in the middle of a cycle, whatever comes after it.
        m = chip("MOV 0x1A,#9\nDIVU A\nMOV 0x18,#2")
        m.pin("P06").pull(0)
        m.reg.a = 1
        moment = m.time_ps + 9 * CYCLE + 777
        m.pin("P06").pull(1, at=moment)
        there = m.snapshot()
        for _ in range(2):
            m.restore(there)
            self.assertEqual(m.reset_ps, 0)
            stop = m.run(max_cycles=1000)
            self.assertEqual((stop.reason, stop.detail), ("reset", 2))
            self.assertEqual(m.reset_ps, moment)
            self.assertEqual(stop.time_ps, moment - 777 + (4 + 17 - 9 + 7) * CYCLE + 256_000_000)
        self.assertIsNone(Machine("cpu").reset_ps)
        # An instruction's write is lost if an event has reset the chip before its end.
        m = chip("MOV 0x11,#4\nMOV 0x12,#0xc0\nNOP\nMOV 0x18,#2")
        moment = m.time_ps + 12 * CYCLE
        stop = m.run(max_cycles=1000)
        self.assertEqual((stop.detail, m.reset_ps), (2, moment))

    def test_a_store_to_a_pin_that_a_reset_forestalls(self):
        for delay, moved in ((3, [None]), (4, [1, None])):
            m = chip(f"MOV 0x01,#1\nMOV 0x11,#{delay}\nMOV 0x12,#{RESTART}\nMOV 0x00,#1")
            m.run(max_instructions=1)
            m.record_pins("P00")
            m.run(max_instructions=3)
            self.assertEqual([entry.level for entry in m.log], moved)

    def test_a_bit_instruction_leaves_alone_what_an_event_changed(self):
        for delay in (1, 2, 3):
            # An event that isn't repeated clears bit 7 of its slot: SETB 0x12:5 doesn't
            # bring it back, and so there is no second event.
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#{RAISE}\nSETB 0x12:5\n" + "NOP\n" * 9
                     + "MOV A,0x12\nMOV A,0x17")
            m.run(max_instructions=13)
            self.assertEqual(m.reg.a & 0xFF, 0x30, delay)
            m.run(max_instructions=1)
            self.assertEqual((m.reg.a & 0xFF, m.assumed[16]), (1, 1), delay)
            # The same for CLRB.
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#{RAISE}\nCLRB 0x12:4\nNOP\nMOV A,0x12")
            m.run(max_instructions=5)
            self.assertEqual(m.reg.a & 0xFF, 0, delay)
            # A number that the block counts up in the meantime.
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#{COUNT}\nSETB 0x17:3\nMOV A,0x17")
            m.run(max_instructions=4)
            self.assertEqual(m.reg.a & 0xFF, 9, delay)
            # A flag that goes up while another one is cleared.
            m = chip(f"MOV 0x12,#{RAISE_9}\nMOV 0x11,#{delay}\nMOV 0x13,#{RAISE}\nSETB 0x16:1\n"
                     "MOV A,0x16")
            m.run(max_instructions=5)
            self.assertEqual(m.reg.a & 0xFF, 1, delay)
        # Without an event inside, the instruction writes what it made of the byte it read,
        # even if the read itself cleared the register.
        m = chip(f"MOV 0x11,#1\nMOV 0x12,#{COUNT}\nNOP\nSETB 0x17:3\nMOV A,0x17")
        m.run(max_instructions=5)
        self.assertEqual((m.reg.a & 0xFF, m.assumed), (9, {}))

    def test_a_step_tells_what_was_written(self):
        m = chip(f"MOV 0x11,#2\nMOV 0x12,#{RAISE}\nSETB 0x12:5")
        m.run(max_instructions=2)
        info = lib.StepInfo()
        m._library.f2mc8_step(m._handle, 0, 0, info, None)
        bus = [(access.addr, access.value) for access in info.bus[: info.bus_count]]
        self.assertEqual(bus, [(0x12, 0x90), (0x12, 0x30)])

    def test_an_event_at_the_end_of_the_very_write(self):
        m = chip(f"MOV 0x12,#{TOGGLE}")
        m.record_pins("PA0")
        m.run(max_instructions=1)
        self.assertEqual(pins(m), [("PA0", 11)])

    def test_a_limit_comes_before_everything(self):
        source = ("MOVW SP,#0x0400\nMOV 0x79,#0xcf\nMOVW A,#0x70\nMOVW PS,A\n"
                  f"MOV 0x11,#1\nMOV 0x12,#{RAISE}\nNOP\nNOP")
        routines = ".org 0xa000\non2: MOV 0x16,#1\nRETI\non5: NOP\non9: NOP\n"
        for limits, reason in (
            ({"max_instructions": 7}, "instruction-limit"),
            ({"max_cycles": 20}, "cycle-limit"),
            ({"max_ms": Fraction(20 * CYCLE, 10**9)}, "time"),
        ):
            m = chip(source, routines)
            stop = m.run(**limits, until_pc=0x9011)
            self.assertEqual((stop.reason, stop.pc), (reason, 0x9011))
            # Then the request, and only then the address.
            m = chip(source, routines)
            stop = m.run(max_cycles=100, until_pc=0x9011)
            self.assertEqual((stop.reason, m._counts().interrupts), ("pc", 1))
            self.assertEqual(stop.cycles, RESET + 20 + 9 + 4 + 8)

    def test_a_request_is_taken_right_after_the_instruction(self):
        for delay in range(1, 18):
            m = chip(f"""
                MOVW SP,#0x0400
                MOV 0x79,#0xcf
                MOVW A,#0x70
                MOVW PS,A
                MOVW A,#1
                MOV 0x11,#{delay}
                MOV 0x12,#{RAISE}
                DIVU A
                NOP
            """)
            stop = m.run(max_cycles=1000, until_pc=0xA000)
            # MN702-00009 p. 78: 26 cycles at most from the request, 17 and 9.
            self.assertEqual(stop.cycles, RESET + 3 + 4 + 3 + 1 + 3 + 4 + 4 + 17 + 9)
            self.assertEqual(m.ram[m.reg.sp + 2 : m.reg.sp + 4], b"\x90\x14")

    def test_two_runs_give_the_same_log(self):
        rand = random.Random(3)
        texts = []
        source = "\n".join(
            f"MOV 0x{block + 1:02x},#{rand.randint(1, 60)}\n"
            f"MOV 0x{block + 2 + rand.randrange(4):02x},"
            f"#{rand.choice((TOGGLE, RAISE, RAISE_9)) + AGAIN + rand.randrange(3)}"
            for block in rand.choices((0x10, 0x20), k=40)
        )
        source = ("MOVW SP,#0x0400\nMOV 0x79,#0xcf\nMOV 0x7a,#0xf3\nMOV 0x7b,#0xf7\n"
                  f"MOVW A,#0x70\nMOVW PS,A\n{source}\nMOVW A,#3\nloop: DIVU A\nJMP loop")
        routines = """
            .org 0xa000
    on2:    MOV 0x16,#1
            RETI
    on5:    MOV 0x26,#1
            RETI
    on9:    MOV 0x16,#2
            MOV 0x26,#2
            RETI
        """
        for limits in ({"max_cycles": 100_000}, {"max_cycles": 100_000}, {"max_cycles": 997}):
            m = chip(source, routines)
            m.note("divide-by-zero")
            m.log_register(0x16)
            m.log_register(0x26)
            m.record_pins(*(f"P{port}{bit}" for port in "AB" for bit in range(4)))
            while m.cycles < 100_000:
                m.run(**limits)
            times = [entry.time_ps for entry in m.log]
            self.assertEqual(times, sorted(times))
            end = [entry for entry in m.log if entry.cycles < 100_000]
            texts.append(repr(end).encode())
        self.assertGreater(len(m.log), 4000)
        self.assertGreater(m._counts().interrupts, 1000)
        self.assertEqual(texts[0], texts[1])
        self.assertEqual(texts[0], texts[2])  # it doesn't matter where a run is cut


class SeveralWritesTest(unittest.TestCase):
    """One instruction that writes to neighbouring registers: the second write is judged by what
    the first one has done. A slot can only repeat, or use a slower clock, if the delay isn't 0.
    """

    def test_a_word_that_takes_away_what_its_second_byte_needs(self):
        for value in (0x88, 0x83):
            m = chip(f"MOV 0x11,#5\nMOVW A,#0x{value:04x}\nMOVW 0x11,A")
            m.run(max_instructions=2)
            stop = m.run(max_cycles=100)
            self.assertEqual((stop.reason, stop.addr, stop.value, stop.pc),
                             ("reserved-setting", 0x12, value, 0x9006))
            # Neither byte was written.
            m.load({0x9006: assemble(".org 0\nMOV A,0x11")[0]})
            m.run(max_instructions=1)
            self.assertEqual((m.reg.a, m._counts().time_ps), (5, at(RESET + 4 + 3 + 3)))

    def test_a_word_that_brings_what_its_second_byte_needs(self):
        m = chip("MOVW A,#0x05b8\nMOVW 0x11,A\nloop: JMP loop")
        m.record_pins("PA0")
        m.run(max_cycles=40)
        end = RESET + 3 + 4
        self.assertEqual([time for _, time in pins(m)][:3], [end + 5, end + 10, end + 15])

    def test_a_push(self):
        # The low byte goes first, to the higher address: here the slot comes before the delay.
        push = "MOVW A,#0x{:04x}\nMOVW SP,#0x0013\nPUSHW A\nloop: JMP loop"
        m = chip(push.format(0x05B8))
        stop = m.run(max_cycles=100)
        self.assertEqual((stop.reason, stop.addr), ("reserved-setting", 0x12))
        self.assertEqual(m.reg.sp, 0x13)
        m = chip("MOV 0x11,#5\n" + push.format(0x00B8))
        m.record_pins("PA0")
        m.run(max_cycles=40)
        end = RESET + 4 + 3 + 3 + 4
        self.assertEqual([time for _, time in pins(m)][:2], [end + 5, end + 10])

    def refused(self, source, before):
        """A chip whose instruction after so many has one write that could be made and one that
        can't. It then goes on behind that.
        """
        m = chip(source + "\nloop: JMP loop")
        m.record_pins("PA0")
        m.run(max_instructions=before)
        self.assertEqual(m.run(max_cycles=1).reason, "reserved-setting")
        m.reg.pc = 0x9000 + len(assemble(".org 0x9000\n" + source)[0x9000])
        return m

    def test_a_refused_step_books_nothing(self):
        m = self.refused(f"MOV 0x11,#5\nMOVW A,#0x{TOGGLE:02x}07\nMOVW 0x12,A", before=2)
        m.run_for(cycles=50)
        # An event that nobody meant would find an empty slot, and be counted.
        m.load(assemble(".org 0x9100\nMOV A,0x17"))
        m.reg.pc = 0x9100
        m.run(max_instructions=1)
        self.assertEqual((m.reg.a & 0xFF, m.log), (0, []))

    def test_a_refused_step_takes_no_event_back(self):
        m = self.refused(
            f"MOV 0x11,#50\nMOV 0x12,#{TOGGLE}\nMOVW A,#0x0007\nMOVW 0x12,A", before=3)
        m.run_for(cycles=100)
        self.assertEqual(pins(m), [("PA0", RESET + 8 + 50)])

    def test_a_refused_step_lowers_no_request(self):
        # A push: 1 to LINES, which clears the flag, then to a slot what it can't take.
        m = self.refused(f"MOV 0x79,#0xcf\nMOV 0x12,#{RAISE}\nMOVW SP,#0x0017\nMOVW A,#0x8801\n"
                         "PUSHW A", before=4)
        m.reg.sp, m.reg.i, m.reg.il = 0x0400, 1, 3
        m.run(max_cycles=1)
        self.assertEqual((m._counts().interrupts, m.reg.pc), (1, 0xA000))

    def test_a_refused_step_neither_sleeps_nor_resets(self):
        # An interrupt entry pushes PC to CMD and COUNT, and then LINES can't take CCR.
        for command in (1, 2):
            m = chip(f"MOV 0x79,#0xcf\nMOV 0x12,#{RAISE}\nMOVW SP,#0x0019\nJMP 0x9100\n"
                     ".org 0x9100\nNOP\nNOP\nNOP")
            m.run(max_instructions=4 + command)
            m.reg.i, m.reg.il = 1, 3
            stop = m.run(max_cycles=50)
            self.assertEqual((stop.reason, stop.addr, stop.pc),
                             ("unbuilt-mode", 0x16, 0x9100 + command))
            asleep = ctypes.c_uint32()
            m._library.f2mc8_get_asleep(m._handle, asleep)
            self.assertEqual(asleep.value, 0, command)
            m.reg.i = 0
            m.run(max_instructions=1)
            self.assertEqual((m._counts().resets, m.reg.pc), (1, 0x9101 + command))

    def test_a_pin_moves_once_and_at_the_end(self):
        m = chip("MOVW A,#0x01ff\nMOV 0x01,#1\nMOVW 0x00,A")
        m.run(max_instructions=2)
        m.record_pins("P00")
        m.run(max_instructions=1)
        self.assertEqual(pins(m), [("P00", RESET + 3 + 4 + 4)])

    def test_an_interrupt_entry_that_can_do_only_a_part(self):
        # PC goes to slots 2 and 1, but slot 0 can't take CCR.
        m = chip(f"MOV 0x79,#0xcf\nMOV 0x12,#{RAISE}\nMOVW SP,#0x0015\nMOVW A,#0x30\nMOVW PS,A\n"
                 "JMP 0x8fff\n.org 0x8fff\nSETI")
        stop = m.run(max_cycles=100)
        self.assertEqual((stop.reason, stop.addr, stop.pc, m.reg.sp, m._counts().interrupts),
                         ("unbuilt-mode", 0x12, 0x9000, 0x15, 0))


class InterruptTest(unittest.TestCase):
    """The four ways to misread MN702-00009 p. 71-80, and some more."""

    START = "MOVW SP,#0x0400\nMOVW A,#0x{ps:04x}\nMOVW PS,A\nMOV 0x{ilr:02x},#0x{value:02x}\n"

    def taken(self, request, level, *, i=1, il=3):
        """Whether a request of that level is taken."""
        ilr, shift = 0x79 + request // 4, request % 4 * 2
        head = self.START.format(ps=i << 6 | il << 4, ilr=ilr, value=0xFF & ~(3 - level << shift))
        block, action = {2: (0x12, RAISE), 5: (0x22, RAISE), 9: (0x12, RAISE_9)}[request]
        m = chip(f"{head}MOV 0x{block:02x},#{action}\nNOP\nNOP")
        m.run(max_instructions=6)
        return m._counts().interrupts == 1

    def test_only_a_level_below_il_with_i_set(self):
        for request in (2, 5, 9):
            for level in range(4):
                for il in range(4):
                    self.assertEqual(
                        self.taken(request, level, il=il), level < il, (request, level, il))
                self.assertFalse(self.taken(request, level, i=0))

    def test_level_3_is_never(self):
        for request in (2, 5, 9):
            self.assertFalse(self.taken(request, 3))

    def program(self, routine, more=""):
        head = self.START.format(ps=0x70, ilr=0x79, value=0xCF)
        return chip(f"{head}{more}MOV 0x12,#{RAISE}\nloop: INCW IX\nJMP loop",
                    f".org 0xa000\non2: {routine}\non5: RETI\non9: RETI\n")

    def test_taking_a_request_doesnt_clear_it(self):
        # MN702-00009 p. 76: the routine has to, or it runs again after its RETI.
        m = self.program("INCW EP\nRETI")
        m.run(max_cycles=1000)
        self.assertGreater(m.reg.ep, 50)
        self.assertLessEqual(m.reg.ix, 1)
        m = self.program("INCW EP\nMOV 0x16,#1\nRETI")
        m.run(max_cycles=1000)
        self.assertEqual(m.reg.ep, 1)
        self.assertGreater(m.reg.ix, 50)

    def test_il_is_set_after_ps_was_stacked(self):
        m = self.program("NOP")
        m.run(max_cycles=1000, until_pc=0xA000)
        self.assertEqual(m.ram[m.reg.sp + 1] >> 4 & 3, 3)
        self.assertEqual((m.reg.il, m.reg.i), (0, 1))

    def test_a_lower_number_wins_at_one_level(self):
        for levels, first in (((1, 1), 2), ((2, 1), 5), ((1, 2), 2)):
            head = self.START.format(ps=0, ilr=0x79, value=0xCF | levels[0] << 4)
            m = chip(f"{head}MOV 0x7a,#0x{0xF3 | levels[1] << 2:02x}\nMOV 0x22,#{RAISE}\n"
                     f"MOV 0x12,#{RAISE}\nMOVW A,#0x70\nMOVW PS,A\nNOP\nNOP")
            m.run(max_cycles=43 - RESET + 9)
            self.assertEqual(m.reg.pc, {2: 0xA000, 5: 0xA001}[first], levels)

    def test_two_lines_hold_one_request(self):
        head = self.START.format(ps=0x70, ilr=0x7B, value=0xF3)
        m = chip(f"{head}MOV 0x12,#{RAISE_9}\nloop: JMP loop", """
            .org 0xa000
    on2:    RETI
    on5:    RETI
    on9:    MOV 0x22,#0xa0          ; the other block raises it as well
            MOV 0x16,#2
            NOP
    once:   MOV 0x26,#2
            RETI
        """)
        m.run_until(pc=0xA009)
        request = ctypes.c_uint32()
        m.reg.il = 3
        m._library.f2mc8_irq_due(m._handle, request)
        self.assertEqual(request.value, 9)  # one line is still up
        m.run(max_instructions=1)
        self.assertEqual(m._counts().interrupts, 2)
        m.reg.pc = 0xA009
        m.run(max_instructions=1)
        m.reg.il = 3
        m._library.f2mc8_irq_due(m._handle, request)
        self.assertEqual(request.value, lib.NO_REQUEST)

    def test_a_new_level_counts_at_once_and_is_marked(self):
        head = self.START.format(ps=0x70, ilr=0x7A, value=0xFF)
        m = chip(f"{head}MOV 0x11,#1\nMOV 0x12,#{RAISE}\nNOP\nMOV 0x79,#0xef\nNOP")
        m.run(max_instructions=7)
        self.assertEqual(m.assumed, {})
        m.run(max_instructions=1)
        self.assertEqual(m._counts().interrupts, 0)
        m.run(max_cycles=1)
        self.assertEqual((m._counts().interrupts, m.assumed), (1, {3: 1}))
        # One that changes nothing about the decision isn't.
        m = chip(f"{head}MOV 0x11,#1\nMOV 0x79,#0xef\nMOV 0x12,#{RAISE}\nNOP\nNOP")
        m.run(max_instructions=9)
        self.assertEqual((m._counts().interrupts, m.assumed), (1, {}))

    def test_a_new_level_is_marked_once_and_in_time(self):
        # The request comes up inside the write that lowers its level: with the old level it
        # is taken as well, so the entry relies on nothing. Nor does the step after it.
        source = (f"MOVW SP,#0x0400\nMOVW A,#0x70\nMOVW PS,A\nMOV 0x79,#0xcf\nMOV 0x11,#2\n"
                  f"MOV 0x12,#{RAISE}\nMOV 0x79,#")
        routines = ".org 0xa000\non2: NOP\nNOP\non5: NOP\non9: NOP\n"
        m = chip(source + "0xef\nNOP", routines)
        m.run(max_instructions=9)
        self.assertEqual((m._counts().interrupts, m.reg.pc, m.assumed), (1, 0xA002, {}))
        # Without a level it isn't taken, and that does rely on the choice. The next step is
        # where it shows, even if that has to be made twice.
        m = chip(source + "0xff\n.db 0x44", routines)
        for _ in range(2):
            self.assertEqual(m.run(max_instructions=20).reason, "undefined-opcode")
            self.assertEqual(m.assumed, {})
        m.note("undefined-opcode")
        m.run(max_instructions=1)
        self.assertEqual((m._counts().interrupts, m.assumed), (0, {3: 1, 7: 1}))

    def test_a_call_can_be_interrupted(self):
        m = chip(f"MOV 0x79,#0xcf\nMOV 0x11,#30\nMOV 0x12,#{RAISE}\nRET", """
            .org 0xa000
    on2:    INCW EP
            MOV 0x16,#1
            RETI
    on5:    NOP
    on9:    MOV R0,#20
    next:   DEC R0
            BNZ next
            RET
        """)
        m.call(0x9000, sp=0x0400)
        m.reg.ps = 0x70
        m.call(0xA005, sp=0x0400)
        self.assertEqual((m.reg.ep, m._counts().interrupts), (1, 1))


class DoubtfulHTest(unittest.TestCase):
    """An interrupt entry stacks H, but that is no use of it (assumptions 1 and 2)."""

    def interrupted(self, routine, after, before="INC R0"):
        """A program whose H is in doubt when a request comes, and goes on with `after`."""
        m = chip(f"""
            MOVW SP,#0x0400
            MOVW A,#0x70
            MOVW PS,A
            MOV 0x79,#0xcf
            MOVW 0x0100,A
            MOV 0x11,#2
            MOV 0x12,#{RAISE}
            {before}
            NOP
            {after}
        end:
        """, f".org 0xa000\non2: MOV 0x16,#1\n{routine}\nRETI\non5: NOP\non9: NOP\n")
        end = 0x9000 + len(assemble(f".org 0x9000\n{before}\nNOP\n{after}")[0x9000]) + 19
        m.run_until(pc=end, max_cycles=2000)
        self.assertEqual(m._counts().interrupts, 1)
        return {n: count for n, count in m.assumed.items() if n in (1, 2)}

    def test_an_entry_and_reti_use_nothing(self):
        self.assertEqual(self.interrupted("", "NOP"), {})

    def test_a_use_after_reti(self):
        # The doubt came back with H.
        self.assertEqual(self.interrupted("", "DAA"), {2: 1})
        self.assertEqual(self.interrupted("", "MOVW A,PS"), {2: 1})
        self.assertEqual(self.interrupted("CLRC\nADDC A,#1", "DAA"), {2: 1})
        self.assertEqual(self.interrupted("", "ADDC A,#1\nMOVW A,PS"), {})

    def test_a_routine_that_reads_the_stacked_ps(self):
        self.assertEqual(self.interrupted("MOVW A,0x03fc", "NOP"), {2: 1})
        self.assertEqual(self.interrupted("MOVW A,0x03fd", "NOP"), {2: 1})
        self.assertEqual(self.interrupted("MOVW A,0x03fe", "NOP"), {})
        self.assertEqual(self.interrupted("MOV A,0x03fc", "NOP"), {})

    def test_a_routine_that_writes_it(self):
        # The new H is certain when RETI takes it; the NOP after it leaves the usual doubt.
        self.assertEqual(self.interrupted("MOV A,#0x70\nMOV 0x03fd,A", "DAA"), {1: 1})
        self.assertEqual(self.interrupted("MOV A,#0x70\nMOV 0x03fc,A", "DAA"), {2: 1})

    def test_a_new_byte_next_to_it(self):
        # Poked, as a byte of its own, from both sides.
        m = self.waiting()
        self.nested(m, 1)
        for addr in (0x03FC, 0x03FE):
            m.ram[addr] = 0x11
        m.load({0xA000: assemble(".org 0\nMOV A,0x03fd")[0]})
        m.run(max_instructions=1)
        self.assertEqual(m.assumed.get(2), 1)

    def nested(self, m, times):
        """Enter interrupts one after the other, none of which ends."""
        for _ in range(times):
            m.reg.i, m.reg.il, m.reg.pc = 0, 3, 0x9100
            m.run(max_instructions=2)  # INC R0: H is in doubt again
            before = m._counts().interrupts
            m.run(max_cycles=1)
            self.assertEqual(m._counts().interrupts, before + 1)

    def waiting(self):
        m = chip(f"MOVW SP,#0x0400\nMOV 0x79,#0xcf\nMOV 0x12,#{RAISE}\n.org 0x9100\nINC R0\nSETI")
        m.ram[0x100] = 0
        m.run(max_instructions=3)
        return m

    def test_only_so_many_places(self):
        m = self.waiting()
        self.nested(m, 8)
        self.assertNotIn(2, m.assumed)
        self.nested(m, 2)
        self.assertEqual(m.assumed[2], 2)  # as if they used it, which errs on the safe side
        # Other bytes there end the doubt, and make the places free.
        m = self.waiting()
        for _ in range(5):
            self.nested(m, 8)
            m.ram[0x0300:0x0400] = bytes(0x100)
            m.reg.sp = 0x0400
        self.assertNotIn(2, m.assumed)
        # So does a reset.
        self.nested(m, 8)
        m.reset("pin")
        m.run(max_instructions=3)
        m.ram[0x100] = 0
        self.nested(m, 8)
        self.assertNotIn(2, m.assumed)

    def test_the_byte_stays_ordinary_memory(self):
        m = self.waiting()
        self.nested(m, 1)
        self.assertEqual(len(m.ram[0x03FC:0x0400]), 4)
        self.assertEqual(m.ram.peek(0x03FD)[0] & 0x70, 0x70)
        self.assertEqual(m._mem_info(0x03FD, 1), m._mem_info(0x03FC, 1))
        m.reset("power-on")
        self.assertEqual(m._mem_info(0x03FD, 1), m._mem_info(0x0300, 1))


class SleepTest(unittest.TestCase):
    def sleeper(self, *, i=1, il=3, level=1, delay=100, before="", after="INCW IX"):
        return chip(f"""
            MOVW SP,#0x0400
            MOV 0x79,#{0xCF | level << 4}
            MOVW A,#{i << 6 | il << 4}
            MOVW PS,A
            MOV 0x11,#{delay}
            MOV 0x12,#{RAISE}       ; ends at cycle 26
            {before}
            MOV 0x18,#1             ; at 30
            {after}
            NOP
            MOV 0x18,#1
        """, ".org 0xa000\non2: MOV 0x16,#1\nRETI\non5: NOP\non9: NOP\n")

    def test_a_request_wakes_it(self):
        # MN702-00009 p. 42: with I and a high enough IL the interrupt comes first, otherwise
        # the program just goes on.
        for i, il, taken in ((1, 3, 1), (1, 1, 0), (0, 3, 0), (0, 0, 0)):
            m = self.sleeper(i=i, il=il)
            m.run(max_instructions=7)
            self.assertEqual((m.reg.ix, m.cycles_asleep), (0, 0))
            m.run(max_instructions=1 + 2 * taken)
            self.assertEqual((m.reg.ix, m._counts().interrupts), (1, taken), (i, il))
            self.assertEqual(m.cycles_asleep, 126 - 30)
            self.assertEqual(m.time_ps, at(m.cycles + m.cycles_asleep))

    def test_a_stop_address_where_it_wakes(self):
        # The sleep is part of the run, so the address isn't where the run starts.
        m = self.sleeper(i=0)
        m.run(max_instructions=7)
        stop = m.run_until(pc=0x9013)
        self.assertEqual((stop.cycles, m.cycles_asleep), (30, 96))
        self.assertEqual(m.run_for(cycles=1).pc, 0x9014)

    def test_level_3_doesnt_wake_it(self):
        m = self.sleeper(level=3)
        stop = m.run(max_cycles=10_000)
        self.assertEqual((stop.reason, stop.trouble, m.reg.ix), ("asleep", False, 0))
        self.assertEqual(m.time_ps, at(126))  # the event did happen

    def test_a_waiting_request_keeps_it_awake(self):
        m = self.sleeper(i=0, delay=1, before="NOP")
        m.run(max_instructions=9)
        self.assertEqual((m.reg.ix, m.cycles_asleep), (1, 0))

    def test_nothing_to_wait_for(self):
        m = chip("MOV 0x18,#1\nNOP")
        with self.assertRaisesRegex(StopError, "asleep at PC 9003.*nothing is going to wake it"):
            m.run_for(cycles=100)
        self.assertEqual(m.run(max_instructions=5).reason, "asleep")
        self.assertEqual([item.what for item in m.report().unusual], ["ending"])
        # Time goes on all the same if somebody waits for it.
        before = m.time_ps
        self.assertEqual(m.run_for(ms=1234.5).time_ps, before + 1_234_500_000_000)
        self.assertEqual(m.cycles_asleep, 1_234_500_000_000 // CYCLE)
        # Setting a register makes it a running program again.
        m.reg.a = 1
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_a_long_sleep_ends_on_a_cycle(self):
        m = chip("MOV 0x18,#1", main_cr_hz=3_000_001)
        start = m.run(max_instructions=1).time_ps
        m.run_for(ms=100_000)
        ticks = m.cycles + m.cycles_asleep
        wait = AWAKE_AT_3_MHZ
        self.assertEqual(m.time_ps, wait + 16 * 10**12 * ticks // 3_000_001)
        self.assertGreaterEqual(m.time_ps, start + 10**14)
        self.assertLess(wait + 16 * 10**12 * (ticks - 1) // 3_000_001, start + 10**14)

    def test_cycles_asleep_count_for_the_limit(self):
        m = self.sleeper(delay=250)
        stop = m.run(max_cycles=RESET + 80)
        self.assertEqual((stop.reason, m.cycles, m.cycles_asleep), ("cycle-limit", 30, 64))
        self.assertIn("asleep for 64 more cycles", str(m.report()))

    def test_events_that_wake_nobody(self):
        source = f"MOV 0x11,#10\nMOV 0x12,#{TOGGLE + AGAIN}\nMOV 0x18,#1\nNOP"
        m = chip(source)
        m.record_pins("PA0")
        m.run_for(cycles=1000)
        self.assertEqual([time for _, time in pins(m)], [25 + 10 * n for n in range(99)])
        # A limit of instructions alone would never be reached.
        m = chip(source.replace("#10", "#255").replace(str(TOGGLE + AGAIN), str(COUNT + AGAIN + 5)))
        self.assertEqual(m.run(max_instructions=100).reason, "asleep")
        self.assertIn(m.time_ps // 10**12, (10, 11))

    def test_a_function_that_comes_again_wakes_nobody(self):
        # As a simulated device does that looks at the chip now and then.
        m = chip("MOV 0x18,#1\nNOP")
        calls = []

        def look(m):
            calls.append(m.time_ps)
            if len(calls) < 100:  # or the test wouldn't end when it should fail
                m.at(m.time_ps + 10**12, look)

        m.at(m.time_ps + 10**12, look)
        self.assertEqual(m.run(max_instructions=100).reason, "asleep")
        self.assertIn(len(calls), (10, 11))
        # Each run has its own ten seconds, and one with a limit of time needs none.
        self.assertEqual(m.run(max_instructions=100).reason, "asleep")
        self.assertIn(len(calls), (20, 21, 22))
        self.assertEqual(m.run(max_ms=15_000, max_instructions=100).reason, "time")

    def test_a_call_puts_the_sleep_back(self):
        m = self.sleeper(i=0, delay=200, after="""
            INCW IX
            MOV 0x18,#1
            .org 0x9100
            INCW EP
            RET""")
        m.run(max_instructions=7)
        m.call(0x9100)
        self.assertEqual((m.reg.ep, m.reg.ix, m.reg.pc), (1, 0, 0x9013))
        self.assertEqual(m.run(max_cycles=20).reason, "cycle-limit")
        self.assertEqual((m.reg.ix, m.cycles_asleep), (0, 20))
        # A request that comes during a call wakes the program after it.
        while m.time_ps < at(26 + 200):
            m.call(0x9100)
        m.run(max_instructions=1)
        self.assertEqual((m.reg.ix, m.cycles_asleep), (1, 20))
        # One that was awake stays so.
        m = self.sleeper(i=0, after=".org 0x9100\nRET")
        m.call(0x9100, sp=0x0400)
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_a_call_in_which_an_interrupt_is_taken(self):
        # Its routine clears the request, so that nothing else tells that the sleep is over.
        m = self.sleeper(after="INCW IX\nMOV 0x18,#1\n.org 0x9100\nNOP\nRET")
        m.run(max_instructions=7)
        m.call(0x9100)
        self.assertEqual((m._counts().interrupts, m.run(max_cycles=1).reason), (0, "cycle-limit"))
        self.assertEqual((m.reg.ix, m.cycles_asleep), (0, 1))  # not yet
        while m.time_ps < at(26 + 100 + 20):
            m.call(0x9100)
        self.assertEqual(m._counts().interrupts, 1)
        m.run(max_instructions=1)
        self.assertEqual((m.reg.ix, m.reg.pc, m.cycles_asleep), (1, 0x9014, 1))

    def test_a_call_that_stops_half_way(self):
        m = self.sleeper(after="INCW IX\n.org 0x9100\nINCW EP\nNOP\n.db 0x44\nRET")
        m.run(max_instructions=7)
        with self.assertRaisesRegex(StopError, "undefined-opcode"):
            m.call(0x9100)
        m.note("undefined-opcode")  # the machine is awake there, and can go on
        m.run_until(pc=0x0000, max_cycles=20)
        self.assertEqual((m.reg.ep, m.cycles_asleep), (1, 0))

    def test_many_short_sleeps(self):
        # Three of 8 s: the ten seconds are those of one sleep.
        m = chip(f"MOV 0x79,#0xcf\nMOV 0x10,#244\nMOV 0x12,#{RAISE + AGAIN + 5}\n"
                 "loop: MOV 0x18,#1\nMOV 0x16,#1\nINCW IX\nJMP loop")
        self.assertEqual(m.run(max_instructions=3 + 3 * 4).reason, "instruction-limit")
        self.assertEqual(m.reg.ix, 3)
        self.assertGreater(m.time_ps, 23 * 10**12)

    def test_a_reset_wakes_it(self):
        m = self.sleeper()
        m.run(max_instructions=8)
        m.reset("pin")
        self.assertEqual(m.run(max_instructions=1).pc, 0x9003)


class ResetTest(unittest.TestCase):
    def test_by_the_program_and_by_a_block(self):
        for source, detail, words in (
            ("MOVW IX,#5\nMOV 0x0200,A\nMOV 0x18,#2\nNOP", 3, "the program reset the chip"),
            (f"MOVW IX,#5\nMOV 0x0200,A\nMOV 0x12,#{RESTART}\nNOP", 2, "the watchdog reset"),
        ):
            m = chip(source)
            before = m.run(max_instructions=2)
            stop = m.run(max_cycles=1000)
            self.assertEqual((stop.reason, stop.trouble, stop.pc, stop.detail),
                             ("reset", False, 0x9000, detail))
            self.assertEqual((m.reg.ix, m.started, m.lowest_sp), (0, True, None))
            self.assertEqual(len(m.ram[0x0200:0x0201]), 1)  # RAM stays
            self.assertEqual(stop.time_ps, before.time_ps + 4 * CYCLE + 256_000_000 + 7 * CYCLE)
            self.assertIn(words, str(m.report()))
            self.assertEqual(m.run(max_instructions=1).pc, 0x9003)
            with self.assertRaisesRegex(StopError, words):
                m.run_for(cycles=1000)
            m.run_for(cycles=1000, allow="reset")

    # Each resets the chip at the end of its last instruction, 20 cycles after the start: the
    # one by itself, the other by an event. P07 is released then.
    BITTEN = (
        ("MOV 0x19,#0x81\nNOP\nNOP\nNOP\nNOP\nNOP\nNOP\nMOVW IX,#1\nMOVW IX,#1\nMOV 0x18,#2", 3),
        (f"MOV 0x19,#0x81\nMOV 0x11,#8\nMOV 0x12,#{RESTART}\nloop: JMP loop", 2),
    )

    def bitten(self, source, **more):
        m = chip(source, **more)
        m.record_pins("P07")
        return m

    def told_once(self, m, run):
        """This run tells the reset, and neither the next one nor one after a restore does."""
        stop = run()
        self.assertEqual((stop.reason, stop.pc, m._counts().resets), ("reset", 0x9000, 2))
        there = m.snapshot()
        for _ in range(2):
            m.restore(there)
            m.log.clear()
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
            self.assertEqual(m._counts().resets, 2)
        return stop

    def test_a_limit_during_its_waits(self):
        for source, detail in self.BITTEN:
            whole = self.bitten(source)
            start = whole.time_ps
            stop = self.told_once(whole, lambda: whole.run(max_cycles=1000))
            self.assertEqual(whole.reset_ps, start + 20 * CYCLE)
            self.assertEqual(stop.time_ps, whole.reset_ps + 256_000_000 + RESET * CYCLE)
            before = 10 if detail == 3 else 5  # instructions
            limits = [{"max_instructions": before}, {"max_instructions": before + 1}]
            limits += [{"max_cycles": cycles} for cycles in range(20, 20 + RESET + 1)]
            waits = stop.time_ps - whole.reset_ps
            limits += [{"max_ms": Fraction(20 * CYCLE + ps, 10**9)}
                       for ps in (0, 1, 1_000_000, 255_999_999, waits - 1, waits)]
            for limit in limits:
                for address in (None, 0x9000):
                    m = self.bitten(source)
                    with self.subTest(limit, detail=detail, address=address):
                        got = self.told_once(m, lambda: m.run(**limit, until_pc=address))
                        self.assertEqual(got, stop)
            # And a limit that comes before it: nothing has happened yet.
            for limit in ({"max_instructions": 3}, {"max_cycles": 9},
                          {"max_ms": Fraction(9 * CYCLE, 10**9)}):
                self.assertNotEqual(self.bitten(source).run(**limit).reason, "reset")

    def test_a_stop_address_after_it(self):
        for source, detail in self.BITTEN:
            m = self.bitten(source)
            with self.assertRaises(StopError) as caught:
                m.run_until(pc=0x9000)
            self.assertEqual(caught.exception.stop.detail, detail)
            m = self.bitten(source)
            self.told_once(m, lambda: m.run_until(pc=0x9000, allow="reset"))

    def test_a_full_log_during_its_waits(self):
        # The pin that the reset releases is the entry that fills it. And the C library's own
        # log gets full in the same moment.
        for source, detail in self.BITTEN:
            m = self.bitten(source, log_limit=2)
            self.assertEqual(self.told_once(m, lambda: m.run(max_cycles=20)).detail, detail)
            m = self.bitten(source, log_limit=2)
            m.run(max_cycles=1000)
            self.assertEqual([entry.level for entry in m.log], [1, None])
            self.assertEqual(m.run(max_cycles=1000).reason, "log-limit")
        for entries in range(4094, 4100):
            m = chip(f"MOVW A,#{entries - 1}\nloop: MOV 0x01,A\nDECW A\nBNE loop\nMOV 0x18,#2")
            m.log_register(0x01)
            m.log_register(0x18)
            stop = m.run(max_cycles=10**6)
            self.assertEqual((stop.reason, len(m.log)), ("reset", entries))
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_a_watched_pin_during_its_waits(self):
        class Watcher:
            def __init__(self, fails=False):
                self.told, self.fails = [], fails

            def on_pin(self, machine, change):
                self.told.append(change.level)
                if self.fails and change.level is None:
                    raise KeyError("oops")

        for source, _ in self.BITTEN:
            for limit in ({"max_cycles": 20}, {"max_cycles": 1000}):
                m = self.bitten(source)
                watcher = Watcher()
                m.attach(watcher, "P07")
                stop = m.run(**limit)
                self.assertEqual((stop.reason, watcher.told), ("reset", [1, None]))
                self.assertNotEqual(m.run(max_instructions=1).reason, "reset")
            # An error is all that comes out, so it says it too.
            m = self.bitten(source)
            m.attach(Watcher(fails=True), "P07")
            with self.assertRaises(KeyError) as caught:
                m.run(max_cycles=1000)
            self.assertIn("the chip was reset in the same run", caught.exception.__notes__)
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_functions_during_its_waits(self):
        def fail(m):
            raise KeyError("oops")

        for source, _ in self.BITTEN:
            for ps in (0, 1, 128_000_000, 256_000_000 + RESET * CYCLE):
                m = self.bitten(source)
                m.at(m.time_ps + 20 * CYCLE + ps, fail)
                self.assertEqual(m.run(max_cycles=1000).reason, "reset", ps)
                with self.assertRaises(KeyError):
                    m.run(max_cycles=1000)
                self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_during_a_call(self):
        for source, detail in self.BITTEN:
            for cycles in (20, 24, 27, 1000):
                m = self.bitten(source)
                with self.assertRaises(StopError) as caught:
                    m.call(0x9000, sp=0x0400, max_cycles=cycles)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.detail, stop.pc), ("reset", detail, 0x9000))
                self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_everything_booked_is_gone(self):
        m = chip(f"MOV 0x79,#0xcf\nMOV 0x11,#200\nMOV 0x12,#{TOGGLE}\nMOV 0x13,#{TOGGLE}\n"
                 f"MOV 0x11,#0\nMOV 0x13,#{TOGGLE}\nMOV 0x18,#2\nloop: JMP loop")
        m.record_pins("PA0", "PA1")
        m.run(max_cycles=1000)
        self.assertEqual([(entry.pin, entry.level) for entry in m.log], [("PA1", 1), ("PA1", None)])
        # The pin is released when the reset begins, not after its waits.
        self.assertEqual(pins(m)[1][1], RESET + 28)
        self.assertEqual(m.log[1].cycles, RESET + 28 + RESET)
        m.reg.pc = 0x9015
        m.run_for(cycles=1000)
        self.assertEqual(len(m.log), 2)

    def test_writes_after_it_in_the_same_step(self):
        # A push that asks for the reset with its first byte. The second is still written.
        m = chip("MOVW A,#0x0502\nMOVW SP,#0x0019\nPUSHW A")
        m.log_register(0x17)
        m.log_register(0x18)
        self.assertEqual(m.run(max_cycles=100).reason, "reset")
        self.assertEqual([(entry.addr, entry.value) for entry in m.log], [(0x18, 2), (0x17, 5)])

    def test_events_after_it_in_the_same_step(self):
        # Both events fall into DIVU, the reset 5 cycles after the last MOV. What comes after
        # it never happens, though the reset itself waits for the end of the instruction.
        for delay, levels in ((4, [1, None]), (6, [])):
            m = chip(f"MOV 0x11,#{8 + 5}\nMOV 0x12,#{RESTART}\nMOV 0x11,#{delay}\n"
                     f"MOV 0x13,#{TOGGLE}\nMOVW A,#1\nDIVU A")
            m.record_pins("PA1")
            stop = m.run(max_cycles=100)
            self.assertEqual((stop.reason, stop.cycles), ("reset", RESET + 16 + 3 + 17 + RESET))
            self.assertEqual([entry.level for entry in m.log], levels, delay)

    def test_without_a_valid_start(self):
        m = chip("MOV 0x18,#2")
        m.load({0xFFFD: b"\x01"})
        self.assertEqual(m.run(max_cycles=100).reason, "not-started")
        self.assertFalse(m.started)


class AtTest(unittest.TestCase):
    LOOP = "loop: INCW IX\nJMP loop"

    def test_when_they_are_called(self):
        m = chip(self.LOOP)
        calls = []
        start = m.time_ps
        for name, time in (("c", 20), ("a", 9), ("d", 20), ("b", 10)):
            m.at(start + time * CYCLE, lambda m, name=name: calls.append((name, m.time_ps)))
        m.run_for(ms=1)
        # INCW ends 1 cycle after each JMP, which takes 4.
        self.assertEqual(calls, [
            ("a", start + 10 * CYCLE), ("b", start + 10 * CYCLE), ("c", start + 20 * CYCLE),
            ("d", start + 20 * CYCLE)])

    def test_they_change_nothing_about_the_run(self):
        ends = []
        for step in (None, 1, 7, 1000):
            m = chip(self.LOOP)
            if step:
                for time in range(0, 3000, step):
                    m.at(m.time_ps + time * CYCLE, lambda m: None)
            stops = [m.run(max_cycles=1000), m.run(max_instructions=500), m.run(max_ms=1),
                     m.run(max_cycles=5000, until_pc=0x9001)]
            ends.append((stops, m.time_ps, m.reg.ix))
        self.assertEqual(ends.count(ends[0]), 4)

    def test_what_is_due_at_the_end_waits(self):
        m = chip(self.LOOP)
        calls = []
        m.at(m.time_ps + 10 * CYCLE, calls.append)
        m.run_for(cycles=10)
        self.assertEqual(calls, [])
        m.run_for(cycles=1)
        self.assertEqual(calls, [m])

    def test_they_can_change_the_machine(self):
        m = chip(self.LOOP)

        def work(m):
            m.reg.ix = 0x1000
            m.ram[0x100] = 7
            m.at(m.time_ps + 10**9, lambda m: setattr(m.reg, "pc", 0x9100))

        m.at(m.time_ps + 5 * CYCLE, work)
        with self.assertRaisesRegex(StopError, "fetch-unwritten at PC 9100"):
            m.run_for(ms=3)
        self.assertGreater(m.reg.ix, 0x1000)
        self.assertEqual(m.ram[0x100], 7)

    def test_a_stop_address_where_one_was_called(self):
        # The run is one run: an address counts from its second instruction on.
        m = chip(self.LOOP)
        m.at(m.time_ps, lambda m: None)
        m.at(m.time_ps + 5 * CYCLE, lambda m: None)
        stop = m.run(max_cycles=100, until_pc=0x9000)
        self.assertEqual((stop.reason, stop.cycles), ("pc", RESET + 5))

    def test_during_a_call_and_a_sleep(self):
        calls = []
        m = chip("MOV 0x18,#1\nRET")
        m.at(m.time_ps + 10**9, lambda m: (calls.append(m.time_ps), setattr(m.reg, "a", 9)))
        self.assertEqual(m.call(0x9000, sp=0x0400).a, 9)
        self.assertEqual(calls, [at(RESET) + 10**9])

    def test_an_error_in_one(self):
        m = chip(self.LOOP)
        calls = []

        def fail(m):
            raise KeyError("oops")

        m.at(m.time_ps + 10**9, fail)
        m.at(m.time_ps + 10**9, calls.append)
        with self.assertRaises(KeyError) as caught:
            m.run_for(ms=2)
        self.assertEqual(caught.exception.__notes__,
                         ["raised in the function for 1.604 ms, given to Machine.at"])
        self.assertEqual(calls, [])
        unusual = m.report().unusual
        self.assertEqual([item.what for item in unusual], ["ending"])
        self.assertIn("an error in the function for 1.604 ms: KeyError: 'oops'", str(unusual[0]))
        # The machine is whole, and the rest is still to come.
        m.run_for(ms=2)
        self.assertEqual(calls, [m])
        self.assertEqual(len(m.report().unusual), 1)

    def test_what_they_cant_do(self):
        m = chip(self.LOOP)
        for work in (lambda m: m.run(max_cycles=1), lambda m: m.run_for(ms=1), Machine.reset,
                     lambda m: m.call(0x9000, sp=0x400)):
            before = m.instructions
            m.at(m.time_ps, work)
            with self.assertRaisesRegex(RuntimeError, "can't run or reset"):
                m.run_for(cycles=5)
            self.assertEqual(m.instructions, before)
        m.at(m.time_ps, lambda m: m.at(m.time_ps, print))
        with self.assertRaisesRegex(ValueError, "is over"):
            m.run_for(cycles=5)
        m.run_for(cycles=5)

    def test_arguments(self):
        m = chip("NOP")
        for time in (m.time_ps - 1, -1, 1.5, 2**64, "1", None):
            with self.subTest(time), self.assertRaises(ValueError):
                m.at(time, print)
        with self.assertRaises(TypeError):
            m.at(m.time_ps, 3)


class ReportTest(unittest.TestCase):
    def test_time_and_clocks(self):
        report = Machine(seed=2).report()
        self.assertIn("\n  time           0.604 ms\n", str(report))
        self.assertEqual((report.time_ps, report.cycles_asleep), (604_000_000, 0))

    def test_a_pin_change_knows_its_time(self):
        m = chip("MOV 0x01,#1")
        m.record_pins("P00")
        m.run(max_instructions=1)
        self.assertEqual(m.log, [PinChange(11, 13, at(11), 0x9000, "P00", 0)])


if __name__ == "__main__":
    unittest.main()
