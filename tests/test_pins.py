"""Pins: what the chip and the board make of them, and devices that watch them.

The registers of a test block that have to do with pins, after those in test_time.py:

    +9      bit 7 claims P07, and bits 1-0 drive it: 0 low, 1 high, 2 not at all
    +10     bit 0 listens to a pin, P06 for the first block and PA0 for the second. At each
            change bit 1 raises line 0, bit 2 books slot 3 anew without showing that there,
            bit 3 resets the chip, and bit 7 ends the listening, when the block clears both.
    +11     the level of that pin
    +12     how many changes there were
    +13     what slots with action 5 have sampled there, the last one in bit 0
    +14     pull-ups on PA0 to PA3, or on PB0 to PB2
    +15     what it was told last about that pin: 0 low, 1 high, 3 undecided

PDRA and DDRA at 0030, and PDRB and DDRB at 0032, are the port that the slots of a block can take
their pins from.

Slot n toggles PAn or PBn, high first. PB3 is an open-drain pin.
"""

import random
import unittest

from f2mc8emu import Machine, PinChange, StopError
from f2mc8emu.testing import Bench
from tests.test_time import CYCLE, RESET, at, chip

SIDE = {"-": None, "0": 0, "1": 1}
CLASH = "pin-conflict"
TOGGLE, SAMPLE = 0xB0, 0xD0

# "?" floats, "X" is a conflict. MN702-00009 p. 84: an output has the level that the port or a
# peripheral gives it. P. 85: pull-ups, which a pin that is driven low hasn't got. 002-04627
# p. 15: neither connect outputs with each other nor leave an input open. That a resistor gives
# way to an output, and that two opposite ones decide nothing, is no page's: it is what
# resistors do.
TABLE = """
board drives      -  -  -  0  0  0  1  1  1
board pulls       -  0  1  -  0  1  -  0  1
chip -            ?  0  1  0  0  0  1  1  1
chip - with up    1  ?  1  0  0  0  1  1  1
chip 0            0  0  0  0  0  0  X  X  X
chip 0 with up    0  0  0  0  0  0  X  X  X
chip 1            1  1  1  X  X  X  1  1  1
chip 1 with up    1  1  1  X  X  X  1  1  1
"""


def table():
    rows = [(line[:16].strip(), line[16:].split()) for line in TABLE.strip().splitlines()]
    (_, drives), (_, pulls), *rows = rows
    for chip_side, levels in rows:
        side = SIDE[chip_side.split()[1]], "up" in chip_side
        for drive, pull, level in zip(drives, pulls, levels, strict=True):
            yield *side, SIDE[drive], SIDE[pull], level


# On the way to its level a pin may clash with the board. Only the end counts here.


def by_port(bench, level):
    """P00, from port 0's registers: MN702-00009 p. 84."""
    bench.write("PDR0", 0x01 if level else 0x00, allow=CLASH)
    bench.write("DDR0", 0x00 if level is None else 0x01, allow=CLASH)
    return "P00"


def by_claim(bench, level):
    """P07, taken from port 0, which drives it the other way: p. 84."""
    bench.write("PDR0", 0x00 if level else 0x80, allow=CLASH)
    bench.write("DDR0", 0x80, allow=CLASH)
    bench.write("OUTA", 0x80 | {None: 2, 0: 0, 1: 1}[level], allow=CLASH)
    return "P07"


def by_event(block):
    def toggle(bench, level):
        for _ in range({None: 0, 1: 1, 0: 2}[level]):
            bench.write(f"SLOT0{block}", TOGGLE, allow=CLASH)
        return f"P{block}0"

    return toggle


class LevelTest(unittest.TestCase):
    def levels(self, bench, pin, wanted, block):
        self.assertEqual(pin.level, {"0": 0, "1": 1}.get(wanted))
        if wanted == "X":
            for _ in range(2):  # as long as it lasts
                with self.assertRaisesRegex(StopError, f"pin-conflict.*{pin.name}") as caught:
                    bench.idle(1)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.pin), ("pin-conflict", pin.name))
                self.assertIsNone(stop.addr)
            return
        bench.idle(1)
        if block:
            self.reads(bench, pin, wanted, block)

    def reads(self, bench, pin, wanted, block):
        if wanted != "?":
            self.assertEqual(bench.read(f"LEVEL{block}"), int(wanted))
            return
        with self.assertRaisesRegex(StopError, "nothing decides") as caught:
            bench.read(f"LEVEL{block}")
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.register), ("pin-floating", f"LEVEL{block}"))
        self.assertEqual((stop.pin, stop.access), (pin.name, "read"))
        self.assertEqual(bench.read(f"LEVEL{block}", rmw=True), 0)  # which asks no pin

    def test_every_combination(self):
        sources = (
            # What drives, which pull-up register, which block sees it
            (by_port, None, None),
            (by_claim, None, None),
            (by_event("A"), "PULLA", "B"),
            (by_event("B"), "PULLB", None),
        )
        tried = 0
        for level, up, drive, pull, wanted in table():
            for source, up_register, block in sources:
                if up and not up_register:
                    continue
                for board_first in (False, True):
                    with self.subTest(source=source.__name__, level=level, up=up, drive=drive,
                                      pull=pull, block=block, board_first=board_first):
                        self.one(source, level, up_register if up else None, drive, pull,
                                 wanted, block, board_first)
                        tried += 1
        self.assertEqual(tried, 27 * 2 * (4 + 2))

    def one(self, source, level, up_register, drive, pull, wanted, block, board_first):
        bench = Bench("test")
        pin = bench.pin(source(Bench("test"), None))  # its name, from another bench

        def board_side():
            pin.pull(pull)
            if drive is not None:
                pin.drive(drive)

        if board_first:
            board_side()
        if up_register:
            bench.write(up_register, 0x01)
        source(bench, level)
        if not board_first:
            board_side()
        self.assertEqual(pin.output, level)
        self.levels(bench, pin, wanted, block)

    def test_an_open_drain(self):
        # 002-04627 p. 45: with data 1 such a pin is left alone.
        bench = Bench("test")
        pin = bench.pin("PB3")
        self.assertEqual((pin.output, pin.level), (None, None))
        bench.write("SLOT3B", TOGGLE)
        self.assertEqual((pin.output, pin.level), (None, None))
        pin.pull(1)
        self.assertEqual((pin.output, pin.level), (None, 1))
        pin.drive(0)
        bench.idle(1)  # no conflict
        pin.release()
        bench.write("SLOT3B", TOGGLE)
        self.assertEqual((pin.output, pin.level), (0, 0))
        with self.assertRaisesRegex(StopError, "unbuilt-mode"):
            bench.write("PULLB", 0x08)  # 002-04627 p. 9-11: it has no pull-up

    def test_an_open_drain_of_the_real_chip(self):
        # 002-04627 p. 8-11: P12, P60 and P61.
        m = Machine()
        for name, output in (("P12", None), ("P60", None), ("P61", None), ("P13", 1), ("P62", 1)):
            port, bit = {"1": 2, "6": 0x16}[name[1]], 1 << int(name[2])
            m.ram[0x100:0x107] = bytes((0x85, port, bit, 0x85, port + 1, bit, 0x00))
            m.reg.pc = 0x100
            m.run_until(pc=0x106)
            self.assertEqual(m.pin(name).output, output, name)

    def test_a_claim_and_the_port(self):
        bench = Bench("test")
        pin = bench.pin("P07")
        bench.write("PDR0", 0x80)
        bench.write("DDR0", 0x80)
        self.assertEqual(pin.output, 1)
        bench.write("OUTA", 0x80)
        self.assertEqual(pin.output, 0)
        bench.write("PDR0", 0x00)
        bench.write("OUTA", 0x82)
        self.assertEqual(pin.output, None)
        bench.write("OUTA", 0x01)  # given back, and the port's data has changed meanwhile
        self.assertEqual(pin.output, 0)

    def test_a_read_of_a_port(self):
        # MN702-00009 p. 84: the latch for a pin that the port drives, the pin itself for an
        # input and for one that a peripheral has, and always the latch for a bit instruction.
        bench = Bench("test")
        for name, level in (("PA0", 1), ("PA1", 0), ("PA2", 0)):
            bench.pin(name).pull(level)
        bench.write("DDRA", 0x08)
        bench.write("PDRA", 0xFA)
        self.assertEqual(bench.pin("PA3").output, 1)
        self.assertEqual(bench.read("PDRA"), 0xF9)
        self.assertEqual(bench.read("PDRA", rmw=True), 0xFA)
        bench.write("SLOT3A", 0x30)  # a peripheral takes PA3 and lets it go
        bench.pin("PA3").pull(0)
        self.assertEqual(bench.read("PDRA"), 0xF1)
        bench.write("DDRA", 0x00)
        bench.write("SLOT3A", TOGGLE)
        self.assertEqual(bench.read("PDRA"), 0xF9)
        self.assertEqual(bench.read("PDRA", rmw=True), 0xFA)
        # An output that the board shorts still reads as its latch, but the pin's trouble is told.
        bench = Bench("test")
        bench.write("PDRB", 0x01)
        bench.write("DDRB", 0x07)
        with self.assertRaisesRegex(StopError, "pin-floating.*") as caught:
            bench.read("PDRB")
        self.assertEqual(caught.exception.stop.pin, "PB3")
        self.assertEqual(bench.read("PDRB", rmw=True), 0x01)
        bench.write("DDRB", 0x0F)
        self.assertEqual(bench.read("PDRB"), 0x01)  # no pin is asked, so none can float
        self.assertEqual(bench.machine.notes, {})

    def test_a_program_reads_a_port(self):
        m = chip("MOV 0x31,#2\nMOV 0x30,#6\nMOV A,0x30\nSETB 0x30:3\nMOV A,0x30")
        for name, level in (("PA0", 1), ("PA2", 0), ("PA3", 0)):
            m.pin(name).pull(level)
        m.run(max_instructions=3)
        self.assertEqual(m.reg.a & 0xFF, 0x03)
        m.run(max_instructions=1)
        m.ram[0x100:0x102] = b"\x04\x07"
        self.assertEqual((m.log, m.assumed.get(16, 0)), ([], 0))
        m.run(max_instructions=1)
        self.assertEqual(m.reg.a & 0xFF, 0x03)

    def test_two_claims(self):
        bench = Bench("test")
        bench.write("OUTA", 0x80)
        for _ in range(2):
            with self.assertRaisesRegex(StopError, "two peripherals want to drive P07") as caught:
                bench.write("OUTB", 0x80)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.trouble, stop.pin), ("reserved-setting", True, "P07"))
        self.assertEqual((stop.addr, stop.access), (None, None))
        bench.write("OUTA", 0x00)  # each may give it back
        bench.idle(1)
        bench.write("OUTB", 0x81)
        self.assertEqual(bench.pin("P07").output, 1)

    def test_what_is_left_of_two_claims(self):
        for first, second in (("A", "B"), ("B", "A")):
            for level in (0, 1, 2):
                bench = Bench("test")
                bench.write(f"OUT{first}", 0x80 | level)
                bench.write(f"OUT{second}", 0x80 | (level + 1) % 3, allow="reserved-setting")
                bench.write(f"OUT{second}", 0x00, allow="reserved-setting")
                self.assertEqual(bench.pin("P07").output, {0: 0, 1: 1, 2: None}[level])
                bench.write(f"OUT{first}", 0x00)
                bench.write(f"OUT{first}", 0x82)
                self.assertEqual(bench.pin("P07").output, None)

    def test_a_reset_ends_two_claims(self):
        bench = Bench("test")
        bench.write("OUTA", 0x80)
        bench.write("OUTB", 0x81, allow="reserved-setting")
        bench.reset("pin")
        bench.idle(1)
        bench.write("OUTA", 0x82)
        self.assertEqual(bench.pin("P07").output, None)

    def test_a_wire_counts_at_once(self):
        bench = Bench("test")
        bench.write("INA", 0x01)  # P06
        bench.pin("PB1").drive(1)
        bench.wire("P06", "PB1")
        self.assertEqual((bench.read("CHANGESA"), bench.read("HEARDA")), (1, 1))
        bench.pin("P05").drive(0)
        bench.wire("PB1", "P05")
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.idle(1)
        self.assertEqual((bench.read("CHANGESA", allow=CLASH), bench.read("HEARDA", allow=CLASH)),
                         (2, 3))

    def test_a_program_stops_after_the_second_claim(self):
        m = chip("MOV 0x19,#0x81\nMOV 0x29,#0x81\nNOP")
        with self.assertRaisesRegex(StopError, "reserved-setting") as caught:
            m.run_for(cycles=100)
        self.assertEqual((caught.exception.stop.pc, m.instructions), (0x9006, 2))
        self.assertEqual(m.run(max_cycles=100).pc, 0x9006)

    def test_a_reset_takes_the_chips_side_only(self):
        # MN702-00009 p. 62 and 85.
        bench = Bench("test")
        bench.write("PULLA", 0x0F)
        bench.write("SLOT1A", TOGGLE)
        bench.write("OUTA", 0x81)
        bench.write("INA", 0x01)
        bench.pin("P06").drive(1)
        bench.pin("PA1").pull(0)
        self.assertEqual(bench.pin("PA1").level, 1)
        bench.reset("pin")
        self.assertEqual(bench.pin("PA1").level, 0)
        self.assertEqual(bench.pin("PA2").level, None)
        self.assertEqual(bench.pin("P07").output, None)
        self.assertEqual(bench.pin("P06").level, 1)
        bench.pin("P06").drive(0)  # which nobody listens to now
        self.assertEqual(bench.read("CHANGESA"), 0)

    def test_wires(self):
        bench = Bench("test")
        for name in ("PA1", "PB1", "PB2"):
            bench.wire("PA0", name)
        bench.wire("PB2", "PA1")  # they are connected already
        names = ("PA0", "PA1", "PB1", "PB2")
        self.assertEqual([bench.pin(name).level for name in names], [None] * 4)
        bench.write("PULLB", 0x02)
        self.assertEqual([bench.pin(name).level for name in names], [1] * 4)
        bench.pin("PB2").drive(0)
        self.assertEqual([bench.pin(name).level for name in names], [0] * 4)
        self.assertEqual([bench.pin(name).output for name in names], [None] * 4)
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.write("SLOT1A", TOGGLE)
        with self.assertRaisesRegex(ValueError, "two pins"):
            bench.wire("PA0", "PA0")

    def test_arguments(self):
        m = Machine("test")
        pin = m.pin("PA0")
        for wrong in ("PA4", "", "pa0", None, 3, "PA0\0"):
            with self.assertRaisesRegex(ValueError, "no port pin"):
                m.pin(wrong)
        with self.assertRaisesRegex(ValueError, "no port pin"):
            Machine("cpu").pin("P00")
        for wrong in (None, 2, -1, "1", 0.0):
            with self.assertRaisesRegex(ValueError, "0 or 1"):
                pin.drive(wrong)
        with self.assertRaisesRegex(ValueError, "0 or 1"):
            pin.pull(2)
        for wrong in (0, m.time_ps - 1, 1e12, 2**64 - 1, True):
            with self.assertRaisesRegex(ValueError, "at must be"):
                pin.drive(1, at=wrong)
        self.assertEqual(pin.level, None)
        self.assertIn("PA0", repr(pin))


class TimedTest(unittest.TestCase):
    """What the board does at a time, and what a block hears of it."""

    def listening(self, how=0x01):
        bench = Bench("test")
        bench.write("INA", how)
        bench.pin("P06").pull(0)  # heard as well
        bench.write("CHANGESA", 0)
        return bench

    def test_at_that_very_time(self):
        bench = self.listening(0x05)
        bench.machine.record_pins("PA3")
        bench.write("DLYLA", 3)
        bench.write("SLOT3A", 0x30)  # a toggle that isn't booked yet
        start = bench.time_ps
        # From the first edge after the change on, three edges; a change at an edge is after it.
        for offset, cycles in ((5 * CYCLE + 1, 8), (10 * CYCLE, 13), (20 * CYCLE - 1, 22)):
            bench.pin("P06").drive(bench.pin("P06").level ^ 1, at=start + offset)
            bench.run_to(start + cycles * CYCLE - 1)
            self.assertEqual(bench.machine.log[-1].time_ps, start + cycles * CYCLE)
        self.assertEqual(bench.read("CHANGESA"), 3)

    def test_the_earliest_first_and_in_order(self):
        bench = self.listening()
        pin, start = bench.pin("P06"), bench.time_ps
        for time, level in ((50, 0), (20, 0), (30, 1), (20, 1), (10, 1)):
            pin.drive(level, at=start + time * CYCLE)
        seen = []
        for cycle in (5, 15, 25, 35, 55):
            bench.run_to(start + cycle * CYCLE)
            seen.append(pin.level)
        self.assertEqual(seen, [0, 1, 1, 1, 0])
        self.assertEqual(bench.read("CHANGESA"), 1 + 2 + 1)

    def test_before_a_blocks_event_at_the_same_time(self):
        bench = self.listening()
        bench.write("DLYLA", 4)
        bench.write("SLOT0A", SAMPLE | 1 << 3)
        due = bench.time_ps + 4 * CYCLE
        bench.pin("P06").drive(1, at=due)
        bench.pin("P06").drive(0, at=due + 1)
        bench.idle(4)
        self.assertEqual(bench.read("SAMPLESA"), 1)
        self.assertEqual(bench.pin("P06").level, 1)
        bench.idle(4)
        self.assertEqual((bench.read("SAMPLESA"), bench.pin("P06").level), (2, 0))

    def test_what_a_program_sees_inside_an_instruction(self):
        for early in (0, 1):
            m = chip("NOP\nNOP\nMOV A,0x1B\nNOP")
            pin = m.pin("P06")
            pin.drive(0)
            # What has happened when the instruction starts is there.
            pin.drive(1, at=at(RESET + 2) - early)
            m.run(max_instructions=3)
            self.assertEqual((m.reg.a & 1, m.assumed.get(16, 0)), (1, 0))
        # And if it changes while the read goes on, what it should show is an assumption.
        m = chip("NOP\nNOP\nMOV A,0x1B\nNOP")
        m.pin("P06").drive(0)
        m.pin("P06").drive(1, at=at(RESET + 2) + 1)
        m.run(max_instructions=3)
        self.assertEqual((m.reg.a & 1, m.assumed[16]), (0, 1))

    def test_a_queue_with_an_end(self):
        bench = self.listening()
        pin, start = bench.pin("P06"), bench.time_ps
        for n in range(1024):
            pin.drive(n + 1 & 1, at=start + (n + 1) * CYCLE)
        with self.assertRaisesRegex(ValueError, "1,024"):
            pin.drive(1, at=start + CYCLE)
        bench.idle(500)  # makes room in front
        for n in range(1024, 1524):
            pin.drive(n + 1 & 1, at=start + (n + 1) * CYCLE)
        with self.assertRaisesRegex(ValueError, "1,024"):
            pin.pull(1, at=start + 3000 * CYCLE)
        bench.idle(1024)
        self.assertEqual(bench.read("CHANGESA"), 1524 % 256)

    def test_listening_ends(self):
        bench = self.listening(0x83)
        pin = bench.pin("P06")
        pin.drive(1)
        self.assertEqual((bench.read("INA"), bench.requests), (0x02, {2}))
        pin.drive(0)
        self.assertEqual(bench.read("CHANGESA"), 0)  # it had ended at the pull, before
        bench.write("INA", 0x01)
        pin.drive(1)
        bench.write("INA", 0x00)
        pin.drive(0)
        self.assertEqual(bench.read("CHANGESA"), 1)

    def test_a_bit_instruction_meets_a_change_from_another_block(self):
        # The first block's event moves PA0 while SETB works on a register of the second one,
        # which listens there: one change ends its listening. SETB must not bring that back.
        for delay in (1, 2, 3, 4):  # at 4 the write comes first, and then the change
            m = chip(f"""
                MOV 0x2A,#0x81
                MOV 0x11,#{delay}
                MOV 0x12,#0xb0
                SETB 0x2A:1
                NOP
            """)
            m.run(max_instructions=3)
            before = m.time_ps
            m.run(max_instructions=1)
            self.assertEqual(m.time_ps - before, 4 * CYCLE)
            m.run(max_instructions=1)
            m.ram[0x100:0x102] = b"\x05\x2a"  # MOV A,0x2A
            m.reg.pc = 0x100
            m.run(max_instructions=1)
            self.assertEqual((m.reg.a & 0xFF, m.assumed[16]), (0x02, 1), delay)

    def test_a_floating_sample(self):
        bench = Bench("test")
        bench.write("DLYLA", 2)
        bench.write("SLOT0A", SAMPLE)
        bench.idle(1)
        with self.assertRaisesRegex(StopError, "pin-floating.*a peripheral read P06") as caught:
            bench.idle(5)
        self.assertEqual((caught.exception.stop.pin, caught.exception.stop.addr), ("P06", None))
        bench.idle(1)  # told once

    def test_floating_as_a_note(self):
        values = set()
        for seed in range(8):
            ends = []
            for _ in range(2):
                bench = Bench("test", seed=seed)
                bench.machine.note("pin-floating")
                bench.write("DLYLA", 1)
                bench.write("SLOT0A", SAMPLE | 0x08)
                bench.idle(8)
                level = bench.read("LEVELA")
                self.assertEqual(bench.machine.notes, {"pin-floating": 9})
                ends.append((bench.read("SAMPLESA"), level))
            self.assertEqual(ends[0], ends[1])
            values.add(ends[0][0])
        self.assertGreater(len(values), 6)
        self.assertIn("gave 0 or 1", str(bench.machine.report()))

    def test_what_a_listener_is_told(self):
        # It can't tell a conflict from a floating pin, and one into the other is no change.
        bench = self.listening()
        told = [(bench.read("CHANGESA"), bench.read("HEARDA"))]
        steps = (
            lambda pin: pin.drive(1),
            lambda pin: bench.write("PDR0", 0x00),
            lambda pin: bench.write("DDR0", 0x40, allow=CLASH),  # a conflict
            lambda pin: pin.pull(None),
            lambda pin: pin.release(),  # the port's 0 alone
            lambda pin: bench.write("DDR0", 0x00),  # it floats
            lambda pin: pin.drive(0),
        )
        for step in steps:
            step(bench.pin("P06"))
            told.append((bench.read("CHANGESA", allow=CLASH), bench.read("HEARDA", allow=CLASH)))
        self.assertEqual(told, [(0, 0), (1, 1), (1, 1), (2, 3), (2, 3), (3, 0), (4, 3), (5, 0)])
    def test_from_a_conflict_to_a_floating_pin(self):
        # Two pins of one port are one wire and driven against each other, until one write lets
        # both go. Nothing decided the level before, and nothing does now.
        bench = Bench("test")
        bench.wire("P06", "P07")
        bench.write("PDR0", 0x40)
        bench.write("INA", 0x01)
        bench.write("DDR0", 0xC0, allow=CLASH)
        bench.write("DDR0", 0x00, allow=CLASH)
        self.assertEqual(bench.pin("P06").level, None)
        self.assertEqual((bench.read("CHANGESA"), bench.read("HEARDA")), (0, 0))

    def test_a_sample_in_a_conflict(self):
        # It is a conflict, and not a floating pin besides.
        bench = Bench("test")
        bench.write("DLYLA", 1)
        bench.write("DDR0", 0x40)
        bench.pin("P06").drive(1, at=bench.time_ps + CYCLE - 1)
        bench.write("SLOT0A", SAMPLE)
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.idle(1)
        self.assertEqual(bench.read("COUNTA", allow=CLASH), 1)
        bench.pin("P06").release()
        bench.idle(1)

    def test_a_conflict_that_comes_back(self):
        # It begins again at the time at which it ends for good, but it has lasted before.
        bench = Bench("test")
        bench.write("DDR0", 0x01)
        pin, start = bench.pin("P00"), bench.time_ps
        for offset, level in ((10, 1), (20, None), (30, 1), (30, None)):
            pin.release(at=start + offset) if level is None else pin.drive(level, at=start + offset)
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.idle(1)
        bench.idle(1)

    def test_a_conflict_comes_before_a_limit(self):
        m = chip("MOV 0x01,#1\nNOP\nNOP")
        m.pin("P00").drive(1)
        self.assertEqual(m.run(max_cycles=4).reason, "pin-conflict")
        m = chip("MOV 0x01,#1\nNOP\nNOP")
        m.pin("P00").drive(1)
        self.assertEqual(m.run(max_instructions=1).reason, "pin-conflict")

    def test_an_event_moves_a_pin_that_is_read(self):
        # Assumption 16, though neither block has to do with what the other one does.
        # Nobody attends to PA0: the board leaves it alone, and the second block doesn't listen.
        source = "MOV 0x11,#{}\nMOV 0x12,#0xb0\n" + 8 * "NOP\n" + "MOV 0x12,#0xb0\nMOV A,0x2B\n"
        for delay, marks in ((1, 1), (2, 1), (3, 1), (4, 0), (5, 0)):
            m = chip(source.format(delay) + 4 * "NOP\n")
            m.run(max_instructions=11)
            self.assertEqual((m.pin("PA0").output, m.assumed.get(16, 0)), (1, 0))
            m.run(max_instructions=5)
            self.assertEqual((m.pin("PA0").output, m.reg.a & 0xFF), (0, 1))
            self.assertEqual(m.assumed.get(16, 0), marks, delay)

    def test_a_conflict_that_is_over(self):
        m = chip("MOV 0x19,#0x81\nDIVU A\nMOV 0x19,#0x80\nNOP")
        m.reg.a = 1
        start = at(RESET + 4)
        # From inside an instruction into the next one: told after the one it began in.
        m.pin("P07").drive(0, at=start + CYCLE)
        m.pin("P07").release(at=start + 2 * CYCLE)
        stop = m.run(max_cycles=1000)
        self.assertEqual((stop.reason, stop.pin, stop.pc), ("pin-conflict", "P07", 0x9004))
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
        # One that begins and ends at the same time is none.
        m.pin("P07").drive(0)
        m.pin("P07").release()
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")


class Echo:
    """Answers each change on one pin with the same level on another."""

    def __init__(self, answer="P06", delay=None):
        self.answer, self.delay, self.told = answer, delay, []

    def on_pin(self, machine, change):
        self.told.append((change, machine.time_ps, machine.reg.pc))
        when = None if self.delay is None else change.time_ps + self.delay
        if change.level is not None:
            machine.pin(self.answer).drive(change.level, at=when)


class LetsGo:
    """Lets go of a pin, or pulls it up as well, as soon as another one has moved."""

    stateless = True

    def __init__(self, pin, pull=None):
        self.pin, self.pull = pin, pull

    def on_pin(self, machine, change):
        machine.pin(self.pin).release()
        machine.pin(self.pin).pull(self.pull)


SEEDS = range(8)
LONG = 17  # cycles of the longest instruction


class ChanceTest(unittest.TestCase):
    """002-04627 p. 15: nothing says what a pin that floats or is fought over shows. A program or
    a peripheral gets 0 or 1 by the seed then, and it must never get it without a word."""

    def for_all_seeds(self, story, wanted):
        """What the story tells has to be this with every seed."""
        for seed in SEEDS:
            with self.subTest(seed=seed):
                self.assertEqual(story(Bench("test", seed=seed)), wanted)

    def stops(self, bench, act, times=4):
        """The troubles that this ends with, until it goes on."""
        told = []
        for turn in range(times):
            try:
                if turn == 0:
                    act()
                else:
                    bench.idle(1)
                break
            except StopError as error:
                told.append((error.stop.reason, error.stop.pin))
        return told

    def answered(self, bench, toggles, samples):
        """PA0 goes high against the board, and whoever holds it lets go when he is told."""
        bench.wire("PA0", "P06")
        bench.pin("P06").drive(0)
        bench.machine.attach(LetsGo("P06"), "PA0")
        bench.write("DLYLA", toggles)
        bench.write("SLOT0A", TOGGLE)
        bench.write("DLYLA", samples)
        bench.write("SLOT1A", SAMPLE)

    def test_a_sample_before_the_answer(self):
        def story(bench):
            self.answered(bench, 3, 5)
            return self.stops(bench, lambda: bench.write("HEARDA", 0, cycles=LONG))

        self.for_all_seeds(story, [(CLASH, "P06")])

    def test_a_sample_after_the_answer(self):
        def story(bench):
            self.answered(bench, 3, LONG + 1)
            told = self.stops(bench, lambda: bench.write("HEARDA", 0, cycles=LONG))
            bench.idle(1)
            return told, bench.read("SAMPLESA")

        self.for_all_seeds(story, ([], 1))

    def test_a_program_with_a_sample_before_the_answer(self):
        for seed in SEEDS:
            m = chip("MOV 0x11,#8\nMOV 0x12,#0xb0\nMOV 0x13,#0xd0\nDIVU A\nMOV A,0x1D\nNOP",
                     seed=seed)
            m.reg.a = 1
            m.wire("PA0", "P06")
            m.pin("P06").drive(0)
            m.attach(LetsGo("P06"), "PA0")
            stop = m.run(max_instructions=6)
            self.assertEqual((stop.reason, stop.pin, stop.pc), (CLASH, "P06", 0x900A), seed)
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_a_sample_in_a_conflict_of_one_moment(self):
        # Slot 0 begins it, slot 1 samples and slot 2 ends it, all at the same time.
        def story(bench, first=SAMPLE):
            for slot in (0, 2):
                for _ in range(2):
                    bench.write(f"SLOT{slot}A", TOGGLE)  # high, and low again
            bench.wire("PA0", "PA2")
            bench.wire("PA0", "P06")
            bench.write("DLYLA", 3)
            for slot, setting in ((0, TOGGLE), (1, first), (2, TOGGLE)):
                bench.write(f"SLOT{slot}A", setting)
            return self.stops(bench, lambda: bench.write("HEARDA", 0, cycles=LONG))

        self.for_all_seeds(story, [(CLASH, "P06")])
        self.for_all_seeds(lambda bench: story(bench, 0x80), [])  # slot 1 only counts

    def test_a_sample_in_the_step_that_fills_the_log_and_reaches_a_limit(self):
        # The core stops for its full log then, and the trouble still comes before the limit.
        # PA0 fills the log, an entry each cycle, and a sample falls on each cycle around the end.
        def run(when, fought, **limit):
            lines = ["MOV 0x10, #0x10"]
            if fought:  # PA1 goes high against the board, and slot 2 samples that
                lines += [f"MOV 0x11, #{when + 8}", f"MOV 0x13, #{TOGGLE}"]
            lines += [f"MOV 0x11, #{when}", f"MOV 0x14, #{SAMPLE}"]
            lines += ["MOV 0x10, #0", "MOV 0x11, #1", f"MOV 0x12, #{TOGGLE | 0x08}"]
            m = chip("\n".join([*lines, "loop: NOP", "NOP", "NOP", "NOP", "JMP loop"]))
            m.record_pins("PA0")
            if fought:
                m.wire("PA1", "P06")
                m.pin("P06").drive(0)
            m.run(max_instructions=len(lines))
            stop = m.run(**limit)
            return m, stop

        for fought in (False, True):
            for limit in ({"max_cycles": 4097}, {"max_ms": 4097 * CYCLE / 10**9}):
                ends = set()
                for when in range(40):
                    with self.subTest(fought=fought, limit=limit, when=when):
                        m, stop = run(when, fought, **limit)
                        ends.add(stop.reason)
                        if stop.reason in ("pin-floating", CLASH):
                            continue
                        now = m.time_ps
                        late = m.run(max_cycles=1)
                        self.assertFalse(
                            late.reason in ("pin-floating", CLASH) and late.time_ps == now,
                            f"{stop.reason} hid {late.reason}")
                self.assertEqual(len(ends), 2, ends)  # some samples before the end, some after

    def test_two_samples_in_one_instruction(self):
        # P06 for the first block and PA0 for the second.
        def story(bench):
            for block in "AB":
                bench.write(f"DLYL{block}", 3)
                bench.write(f"SLOT1{block}", SAMPLE)
            return self.stops(bench, lambda: bench.write("HEARDA", 0, cycles=LONG))

        self.for_all_seeds(story, [("pin-floating", "P06"), ("pin-floating", "PA0")])

        def fought(bench):
            bench.write("DDR0", 0x40)
            bench.write("DDRA", 0x01)
            for name in ("P06", "PA0"):
                bench.pin(name).drive(1, at=bench.time_ps + 2 * CYCLE)
                bench.pin(name).release(at=bench.time_ps + 9 * CYCLE)
            return story(bench)

        self.for_all_seeds(fought, [(CLASH, "P06"), (CLASH, "PA0")])

        def on_one_wire(bench):
            bench.wire("P06", "PA0")
            return story(bench)

        self.for_all_seeds(on_one_wire, [("pin-floating", "P06")])

        def fought_on_one_wire(bench):
            bench.write("DDR0", 0x40)
            bench.pin("PA0").drive(1, at=bench.time_ps + 2 * CYCLE)
            bench.pin("PA0").release(at=bench.time_ps + 9 * CYCLE)
            return on_one_wire(bench)

        self.for_all_seeds(fought_on_one_wire, [(CLASH, "P06")])

    def test_a_reset_by_the_caller_forgets_what_was_sampled(self):
        # The peripheral that got the bit has been reset too. An error in a device ends the call
        # before the trouble is told.
        class Failing:
            def on_pin(self, machine, change):
                raise KeyError("broken")

        def story(bench, level, reset):
            if level is not None:
                bench.wire("PA0", "P06")
                bench.pin("P06").drive(level)
            bench.machine.attach(Failing(), "PA0")
            bench.write("DLYLA", 3)
            bench.write("SLOT0A", TOGGLE)
            bench.write("DLYLA", 5)
            bench.write("SLOT1A", SAMPLE)
            with self.assertRaises(KeyError):
                bench.write("HEARDA", 0, cycles=LONG)
            if level is not None:
                bench.pin("P06").release()
            if reset:
                with self.assertRaises(KeyError):
                    bench.reset("pin")
            return self.stops(bench, lambda: bench.idle(1))

        self.for_all_seeds(lambda bench: story(bench, 0, False), [(CLASH, "P06")])
        self.for_all_seeds(lambda bench: story(bench, 0, True), [])
        self.for_all_seeds(lambda bench: story(bench, 1, False), [])
        floating = [("pin-floating", "P06")]
        self.for_all_seeds(lambda bench: story(bench, None, False), floating)
        self.for_all_seeds(lambda bench: story(bench, None, True), [])

    def test_the_mark_for_an_output_under_the_latch(self):
        # Assumption 25: with the direction at 1 a read gives the latch. What the pin has no
        # level to compare with is marked too, whatever the latch holds.
        for data in (0x00, 0x80):
            for level, drive in ((2, None), (0, 1), (1, 0)):
                def story(bench, data=data, level=level, drive=drive):
                    bench.write("PDR0", data)
                    bench.write("DDR0", 0xFF)
                    bench.write("OUTA", 0x80 | level)
                    if drive is not None:
                        bench.pin("P07").drive(drive)
                    value = bench.read("PDR0", allow=CLASH)
                    return value, bench.machine.assumed.get(25)

                self.for_all_seeds(story, (data, 1))

    def test_the_mark_for_an_output_with_a_closed_input(self):
        # 002-04627 p. 34-36: a closed input is low inside, whatever the pin does. So only a
        # latch of 1 differs from what the pin would have shown.
        for data, marks in ((0x00, None), (0x80, 1)):
            for level, drive in ((2, None), (0, None), (1, None), (1, 0)):
                def story(bench, data=data, level=level, drive=drive):
                    bench.write("AIDRL", 0x7F)
                    bench.write("PDR0", data)
                    bench.write("DDR0", 0xFF)
                    bench.write("OUTA", 0x80 | level)
                    if drive is not None:
                        bench.pin("P07").drive(drive)
                    value = bench.read("PDR0", allow=CLASH)
                    return value, bench.machine.assumed.get(25)

                self.for_all_seeds(story, (data, marks))

    # ---- Anything ----

    NAMES = ("P06", "P07", "PA0", "PA1", "PB0", "PB3")

    def moves(self, choose):
        """Things to do with a bench that has two test blocks: the same for every seed."""
        def delay(block):
            return lambda bench, n=choose.randrange(1, 20): bench.write(f"DLYL{block}", n)

        def slot(block):
            action = choose.choice((TOGGLE, SAMPLE, SAMPLE, 0x80))
            name, value = f"SLOT{choose.randrange(4)}{block}", action | choose.choice((0, 8))
            return lambda bench: bench.write(name, value)

        def meeting(_):
            """An output changes and is sampled, in any order, all inside one instruction."""
            events = [("A", TOGGLE), ("A", SAMPLE), ("B", SAMPLE)]
            delays = [choose.randrange(1, 5) for _ in events]
            level, held = choose.randrange(2), choose.random() < 0.7

            def act(bench):
                bench.write("OUTA", 0x80 | level)
                if held:
                    bench.pin("PA0").drive(level)
                for number, ((block, action), delay) in enumerate(zip(events, delays, strict=True)):
                    bench.write(f"DLYL{block}", delay + len(events) * 2 - number * 2)
                    bench.write(f"SLOT{number}{block}", action)
                bench.write("HEARDA", 0, cycles=LONG)
            return act

        def register(block):
            name, values = choose.choice((
                (f"PDR{block}", range(16)), (f"DDR{block}", (0, 1, 3)), ("PDR0", (0, 0x40, 0xC0)),
                ("DDR0", (0, 0x40, 0xC0)), ("OUTA", (0, 0x80, 0x81, 0x82)),
                (f"IN{block}", (0, 1, 3, 5)), (f"PULL{block}", (0, 1, 7)),
            ))
            value, cycles = choose.choice(values), choose.choice((0, 0, 4, LONG))
            return lambda bench: bench.write(name, value, cycles=cycles)

        def board(_):
            name, level = choose.choice(self.NAMES), choose.choice((0, 1, 1, None))
            pull, when = choose.random() < 0.6, choose.choice((0, 0, 1, 3, 9)) * CYCLE

            def act(bench):
                pin, at_ps = bench.pin(name), bench.time_ps + when
                if pull:
                    pin.pull(level, at=at_ps)
                elif level is None:
                    pin.release(at=at_ps)
                else:
                    pin.drive(level, at=at_ps)
            return act

        def look(block):
            name = choose.choice((f"LEVEL{block}", f"PDR{block}", "PDR0"))
            cycles = choose.choice((0, 3, LONG))
            return lambda bench: bench.read(name, cycles=cycles)

        def idle(_):
            return lambda bench, n=choose.choice((1, 5, 20)): bench.idle(n)

        kinds = (delay, slot, slot, slot, meeting, register, register, board, look, idle)
        return [choose.choice(kinds)(choose.choice("AB")) for _ in range(20)]

    def test_any_story_is_the_same_for_every_seed(self):
        # Up to the first word about it, and with that word.
        told = {}
        for number in range(self.STORIES):
            choose = random.Random(number)
            wires = [choose.sample(self.NAMES, 2) for _ in range(choose.randrange(3))]
            pulls = [(name, choose.choice((0, 1, 1, 1, None))) for name in self.NAMES]
            answers = [(LetsGo(choose.choice(self.NAMES), choose.choice((0, 1, None))), name)
                       for name in choose.sample(self.NAMES, choose.randrange(3))]
            if choose.random() < 0.7:
                answers.append((LetsGo("PA0", choose.choice((0, 1, None))), "PA0"))
            notes = choose.random() < 0.2
            moves = self.moves(choose)
            stories = []
            for seed in SEEDS:
                bench = Bench("test", seed=seed)
                for device, name in answers:
                    bench.machine.attach(LetsGo(device.pin, device.pull), name)
                for name, level in pulls:
                    bench.pin(name).pull(level)
                for pair in wires:
                    bench.wire(*pair)
                if notes:
                    bench.machine.note("pin-floating")
                bench.write("DLYLA", 2)
                bench.write("DLYLB", 3)
                stories.append(self.tell(bench, moves))
            for seed, story in zip(SEEDS, stories, strict=True):
                self.assertEqual(story, stories[0], f"story {number}, seed {seed}")
            told[stories[0][-1][0]] = told.get(stories[0][-1][0], 0) + 1
        # There was something to tell, and there were also stories without it.
        for end in ("pin-conflict", "pin-floating", "noted", "the end"):
            self.assertGreater(told.get(end, 0), self.STORIES // 50, told)

    STORIES = 120
    SHOWN = [f"{name}{block}" for name in ("SAMPLES", "HEARD") for block in "AB"]

    def tell(self, bench, moves):
        """What each move leaves behind, up to the first trouble or note."""
        machine, story = bench.machine, []
        machine.record_pins(*self.NAMES)
        for move in moves:
            try:
                value = move(bench)
                seen = [bench.read(name) for name in self.SHOWN]
            except StopError as error:
                return [*story, (error.stop.reason, error.stop.pin, error.stop.time_ps)]
            if machine.notes:
                return [*story, ("noted", machine.notes, bench.time_ps)]
            story.append((value, seen, bench.requests))
        return [*story, ("the end", machine.assumed, machine.log)]


class DeviceTest(unittest.TestCase):
    PROGRAM = """
            MOV 0x00,#1
            MOV 0x01,#1
            MOV A,0x1B
            MOV 0x00,#0
            MOV A,0x1B
            NOP
    """

    def test_the_answer_is_there_for_the_next_instruction(self):
        m, echo = chip(self.PROGRAM), Echo()
        m.attach(echo, "P00")
        m.run(max_instructions=3)
        self.assertEqual(m.reg.a & 0xFF, 1)
        m.run(max_instructions=2)
        self.assertEqual(m.reg.a & 0xFF, 0)
        ends = [at(RESET + 8), at(RESET + 8 + 3 + 4)]
        self.assertEqual([(c.level, c.time_ps, now, pc) for c, now, pc in echo.told],
                         [(1, ends[0], ends[0], 0x9006), (0, ends[1], ends[1], 0x900B)])
        self.assertEqual(m.log, [change for change, _, _ in echo.told])

    def test_a_change_inside_an_instruction(self):
        # The device is asked once the instruction is over, and knows when it was.
        m, echo = chip("MOV 0x11,#6\nMOV 0x12,#0xb0\nDIVU A\nMOV A,0x1B\nNOP"), Echo()
        m.reg.a = 1
        m.attach(echo, "PA0")
        m.run(max_instructions=4)
        change, now, pc = echo.told[0]
        self.assertEqual((change.time_ps, now, pc), (at(RESET + 14), at(RESET + 8 + 17), 0x9007))
        self.assertEqual(m.reg.a & 0xFF, 1)

    def test_recording_ends_nothing(self):
        # And both ways of running end in the same place.
        ends = []
        for watch in (False, True):
            m = chip("MOV 0x11,#3\nMOV 0x12,#0xb8\nloop: INCW A\nJMP loop")
            m.record_pins("PA0")
            if watch:
                m.attach(Echo("P05"), "PA0")
            calls = []
            run = m._library.f2mc8_run
            library = type("Counted", (), {})()
            library.__dict__.update({name: getattr(m._library, name) for name in (
                "f2mc8_poke", "f2mc8_get_counts", "f2mc8_log_take", "f2mc8_reason_name",
                "f2mc8_mem_info", "f2mc8_get_regs", "f2mc8_pin_name", "f2mc8_pin_find",
                "f2mc8_pin_drive", "f2mc8_idle")})
            library.f2mc8_run = lambda *args: (calls.append(1), run(*args))
            m._library = library
            m.run_for(cycles=1000)
            ends.append((m.cycles, m.instructions, m.reg.pc, m.reg.a, m.log))
            self.assertEqual(len(calls) > 100, watch)
            self.assertEqual(len(m.log), (m.cycles - RESET - 8) // 3)
        self.assertEqual(*ends)

    def test_several_devices(self):
        order = []

        class Noting:
            def __init__(self, name):
                self.name = name

            def on_pin(self, machine, change):
                order.append((self.name, change.pin, change.level))

        m = chip("MOV 0x01,#3\nMOV 0x00,#3\nMOV 0x01,#0\nNOP")
        m.attach(Noting("both"), "P01", "P00")
        m.attach(Noting("one"), "P01")
        m.run(max_instructions=3)
        self.assertEqual(order[:3], [("both", "P00", 0), ("both", "P01", 0), ("one", "P01", 0)])
        self.assertEqual([level for name, _, level in order if name == "one"], [0, 1, None])
        self.assertEqual(len(order), 9)

    def test_several_devices_in_order_of_time(self):
        # Two pins move in turn during one long instruction.
        order = []

        class Noting:
            def on_pin(self, machine, change):
                order.append((change.time_ps, change.pin))

        m = chip("""
            MOV 0x11,#8
            MOV 0x12,#0xb8
            MOV 0x11,#5
            MOV 0x13,#0xb8
            DIVU A
            NOP
        """)
        m.reg.a = 1
        m.attach(Noting(), "PA0")
        m.attach(Noting(), "PA1")
        m.run(max_instructions=6)
        self.assertGreater(len(order), 4)
        self.assertEqual(order, sorted(order))
        self.assertEqual({pin for _, pin in order}, {"PA0", "PA1"})
        self.assertNotEqual([pin for _, pin in order], sorted(pin for _, pin in order))

    def test_an_answer_with_a_delay(self):
        m = chip("MOV 0x1A,#1\n" + self.PROGRAM.replace("MOV A,0x1B", "MOV A,0x1C"))
        m.attach(Echo(delay=3 * CYCLE), "P00")
        m.run(max_instructions=4)
        self.assertEqual(m.reg.a & 0xFF, 0)
        m.run(max_instructions=3)
        self.assertEqual(m.reg.a & 0xFF, 1)

    def test_with_limits_and_addresses(self):
        m, echo = chip(self.PROGRAM), Echo()
        m.attach(echo, "P00")
        self.assertEqual(m.run_until(pc=0x9006).pc, 0x9006)
        self.assertEqual(len(echo.told), 1)
        # A run that ends with the change has told it, too.
        self.assertEqual(m.run_for(cycles=7).pc, 0x900B)
        self.assertEqual(len(echo.told), 2)
        m = chip("loop: MOV 0x01,#1\nMOV 0x00,#1\nMOV 0x00,#0\nJMP loop")
        m.attach(echo, "P00")
        for turn in range(3):
            self.assertEqual(m.run_until(pc=0x9006).cycles, RESET + 8 + 16 * turn)
        # A run that starts at its stop address passes it, also with a change still to tell.
        m.reset("pin")
        self.assertEqual(echo.told[-1][0].level, None)
        before = m.instructions
        m.run_until(pc=0x9000)
        self.assertEqual(m.instructions - before, 4)

    def test_a_reset_is_told_at_once(self):
        m, echo = chip(self.PROGRAM), Echo()
        m.attach(echo, "P00")
        m.run(max_instructions=2)
        m.reset("pin")
        self.assertEqual([change.level for change, _, _ in echo.told], [1, None])

    def test_an_error_in_one(self):
        class Failing:
            def on_pin(self, machine, change):
                raise KeyError("broken")

        m, echo = chip("MOV 0x01,#3\nMOV A,#5\nNOP"), Echo("P05")
        m.attach(Failing(), "P00")
        m.attach(echo, "P01")
        with self.assertRaises(KeyError) as caught:
            m.run_for(cycles=100)
        note = caught.exception.__notes__[0]
        self.assertRegex(note, r"Failing\.on_pin for P00 at 0\.6\d+ ms")
        self.assertEqual((m.reg.pc, m.instructions, echo.told), (0x9003, 1, []))
        self.assertIn("an error in Failing.on_pin for P00: KeyError", str(m.report()))
        # The rest of what had happened comes first, and what was told isn't told again.
        m.run(max_instructions=1)
        self.assertEqual([(c.pin, pc) for c, _, pc in echo.told], [("P01", 0x9003)])
        self.assertEqual(m.reg.a & 0xFF, 5)

    def test_what_one_cant_do(self):
        tried = []

        class Greedy:
            def on_pin(self, machine, change):
                for call in (lambda: machine.run(max_cycles=1), machine.reset,
                             lambda: machine.call(0x9000, sp=0x200), machine.snapshot):
                    try:
                        call()
                    except RuntimeError as error:
                        tried.append(str(error))
                machine.ram[0x100] = 7

        m = chip("MOV 0x01,#1\nNOP\nNOP")
        m.attach(Greedy(), "P00")
        self.assertEqual(m.run(max_instructions=2).reason, "instruction-limit")
        self.assertEqual((len(tried), m.ram[0x100]), (4, 7))

    def test_arguments(self):
        m, echo = chip("NOP"), Echo()
        with self.assertRaisesRegex(TypeError, "no method on_pin"):
            m.attach(object(), "P00")
        with self.assertRaisesRegex(ValueError, "no port pin"):
            m.attach(echo, "P00", "P99")
        m.attach(echo, "P00")
        with self.assertRaisesRegex(ValueError, "attached already"):
            m.attach(echo, "P01")

    def test_the_log_limit(self):
        m = chip("MOV 0x11,#1\nMOV 0x12,#0xb8\nloop: INCW A\nJMP loop", log_limit=300)
        m.attach(Echo("P05"), "PA0")
        stop = m.run(max_cycles=100_000)
        self.assertEqual(stop.reason, "log-limit")
        self.assertIn(len(m.log), range(300, 320))
        self.assertEqual(type(m.log[0]), PinChange)
        m.log.clear()
        self.assertEqual(m.run(max_cycles=100).reason, "cycle-limit")


if __name__ == "__main__":
    unittest.main()
