"""The ports of the real chips: every pin, every register, every value.

What is right comes from a model of its own here, written from the pages that it names, and
not from the tables of the library.
"""

import itertools
import re
import unittest

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench
from tests.test_time import chip

# 002-04627 p. 8-11. O: open drain, U: it has a pull-up, A: an analogue input as well.
PINS = """
P00UA P01UA P02UA P03UA P04UA P05UA P06UA P07UA
P10U P11U P12O P13U P14U P15U P16U P17U
P60O P61O P62U P63U P64U P65U P66U P67U
PF0 PF1 PF2O PG1U PG2U
""".split()
PORTS = "016FG"
PULLED = "016G"  # port F has no PULF: p. 52
# The board's side: what it drives, what it pulls.
BOARD = ((None, None), (None, 0), (None, 1), (0, None), (1, None), (0, 1), (1, 0))
CLASH = "pin-conflict"
LATCH_OR_PIN, CLOSED, NO_PIN, RESET_PIN, NOT_READY = 25, 26, 27, 28, 29


def has_port_function(name, sysc, chip):
    """MN702-00009 p. 606 and 607; on the members with H the reset pin is always one."""
    if name in ("PF0", "PF1"):
        return bool(sysc & 0x40)
    if name in ("PG1", "PG2"):
        return bool(sysc & 0x80)
    return name != "PF2" or not sysc & 0x01 and not chip.endswith("h")


def model(name, kind, chip, data, direction, pull_up, aidrl, sysc, drives, pulls):
    """The pin's output, its level ("?" floats, "X" is a conflict), and what a read shows."""
    is_port = has_port_function(name, sysc, chip)
    output = data if direction and is_port else None  # MN702-00009 p. 84
    if "O" in kind and output == 1:
        output = None  # 002-04627 p. 45
    sides = {output, drives} - {None}
    if sides:
        level = "X" if len(sides) == 2 else sides.pop()
    else:
        up = pull_up and "U" in kind and is_port
        resistors = {pulls, 1 if up else None} - {None}
        level = resistors.pop() if len(resistors) == 1 else "?"
    if direction:
        return output, level, data  # MN702-00009 p. 84
    if "A" in kind and not aidrl:
        return output, level, 0  # p. 85, and the gate in 002-04627 p. 34-36
    if name != "PF2" and not is_port:
        return output, level, 0  # the gates in 002-04627 p. 12, types B and C
    return output, level, level


class EveryPinTest(unittest.TestCase):
    """All combinations of DDR, PDR, PUL, AIDRL, SYSC and the board, for one pin after another.

    The other bits of its port are outputs with data 1, so a read shows whether they stay out
    of it.
    """

    def one_pin(self, bench, name, kind, syscs):
        letter, bit = name[1], 1 << int(name[2])
        pin, m = bench.pin(name), bench.machine
        rest, tried = 0xFF & ~bit, 0
        for sysc, aidrl, pull_up, (drives, pulls) in itertools.product(
            syscs, (0, 1), (0, 1), BOARD
        ):
            pin.release()
            bench.write("PDRF", 0xFF, allow=CLASH)
            bench.write("SYSC", sysc, allow=CLASH)
            bench.write("AIDRL", bit if aidrl else rest, allow=CLASH)
            if letter in PULLED:
                bench.write(f"PUL{letter}", bit if pull_up else rest, allow=CLASH)
            pin.pull(pulls)
            if drives is not None:
                pin.drive(drives)
            for data, direction in itertools.product((0, 1), repeat=2):
                state = data, direction, pull_up, aidrl, sysc, drives, pulls
                bench.write(f"PDR{letter}", rest | bit * data, allow=CLASH)
                bench.write(f"DDR{letter}", rest | bit * direction, allow=CLASH)
                output, level, shown = model(name, kind, m.chip, *state)
                self.assertEqual(pin.output, output, (name, state))
                self.assertEqual(pin.level, {"?": None, "X": None}.get(level, level), (name, state))
                self.assertEqual(bench.read(f"PDR{letter}", rmw=True, allow=CLASH),
                                 rest | bit * data, (name, state))
                before = m.assumed.get(CLOSED, 0)
                try:
                    value = bench.read(f"PDR{letter}", allow=CLASH)
                except StopError as error:
                    self.assertEqual((error.stop.reason, error.stop.pin, shown),
                                     ("pin-floating", name, "?"), (name, state))
                else:
                    self.assertEqual(value, rest | bit * shown, (name, state))
                    marked = m.assumed.get(CLOSED, 0) - before
                    self.assertEqual(marked, not direction and (shown, level) == (0, 1),
                                     (name, state))
                tried += 1
        return tried

    def test_the_tested_member(self):
        self.assertEqual(len(PINS), 29)
        tried = 0
        for entry in PINS:
            name, kind = entry[:3], entry[3:]
            with self.subTest(name):
                # The other pins of ports F and G are outputs, and SYSC decides about those too.
                syscs = (0xC3, 0xC2, 0x83, 0x43, 0x02, 0x03) if name[1] in "FG" else (0xC3, 0x02)
                tried += self.one_pin(Bench(), name, kind, syscs)
        self.assertEqual(tried, (24 * 2 + 5 * 6) * 4 * 7 * 4)

    def test_a_member_whose_reset_pin_stays_one(self):
        for name, kind in (("PF2", "O"), ("PF1", ""), ("PG2", "U"), ("P04", "UA")):
            with self.subTest(name):
                self.one_pin(Bench("mb95f636h"), name, kind, (0xC3, 0xC2, 0x00))


class EveryValueTest(unittest.TestCase):
    """All 256 values of each register are kept, or refused by name."""

    def test_what_a_reset_leaves(self):
        # 002-04627 p. 24-26 and 29
        bench = Bench()
        for letter in PORTS:
            self.assertEqual(bench.read(f"PDR{letter}", rmw=True), 0)
            self.assertEqual(bench.read(f"DDR{letter}"), 0)
        for letter in PULLED:
            self.assertEqual(bench.read(f"PUL{letter}"), 0)
        self.assertEqual((bench.read("AIDRL"), bench.read("SYSC")), (0x00, 0xC3))
        self.assertEqual(bench.machine.notes, {})

    def test_a_reset_clears_them_again(self):
        bench = Bench()
        names = [f"{kind}{p}" for kind in ("PDR", "DDR") for p in PORTS]
        names += [f"PUL{p}" for p in PULLED] + ["AIDRL"]
        for cause in ("pin", "power-on"):
            for name in names:
                bench.write(name, 0xFF)
            bench.reset(cause)
            self.assertEqual({name: bench.read(name, rmw=True) for name in names},
                             dict.fromkeys(names, 0))
            self.assertEqual({bench.pin(entry[:3]).level for entry in PINS}, {None})

    def test_what_is_kept(self):
        bench = Bench()
        names = [f"DDR{p}" for p in PORTS] + [f"PUL{p}" for p in PULLED] + ["AIDRL"]
        for name in names:
            for value in range(0x100):
                bench.write(name, value)
                self.assertEqual((bench.read(name), bench.read(name, rmw=True)), (value, value))
            bench.write(name, 0)
        for letter in PORTS:
            bench.write(f"DDR{letter}", 0xFF)
            for value in range(0x100):
                bench.write(f"PDR{letter}", value)
                self.assertEqual(bench.read(f"PDR{letter}"), value)
                self.assertEqual(bench.read(f"PDR{letter}", rmw=True), value)
        self.assertEqual(bench.machine.notes, {})

    def test_sysc(self):
        # MN702-00009 p. 606: bits 5 and 4 are to be 0. P. 607: before the reset pin becomes a
        # port pin, or the other way round, its data bit is to be 1, or assumption 29 is marked.
        for member in ("mb95f636k", "mb95f636h"):
            for ready in (False, True):
                bench = Bench(member)
                if ready:
                    bench.write("PDRF", 0x04)
                held, marks = 0xC3, 0
                for value in range(0x100):
                    wrong = value & 0x30
                    if wrong:
                        with self.assertRaises(StopError) as caught:
                            bench.write("SYSC", value)
                        stop = caught.exception.stop
                        self.assertEqual((stop.reason, stop.register, stop.detail, stop.value),
                                         ("reserved-setting", "SYSC", wrong, value))
                    else:
                        bench.write("SYSC", value)
                        marks += member.endswith("k") and not ready and (value ^ held) & 0x01
                        held = value
                    self.assertEqual(bench.read("SYSC"), held)
                    self.assertEqual(bench.machine.assumed.get(NOT_READY, 0), marks)

    def test_the_reset_pin_changes_its_function_both_ways_with_data_0(self):
        # Assumption 29: the pin is the port's at once, and driven if the direction says so.
        bench = Bench()
        pin = bench.pin("PF2")
        pin.pull(1)
        bench.write("DDRF", 0x04)
        self.assertEqual(pin.output, None)
        for value, output, marks in ((0xC2, 0, 1), (0xC3, None, 2), (0xC2, 0, 3)):
            bench.write("SYSC", value)
            self.assertEqual((pin.output, bench.machine.assumed[NOT_READY]), (output, marks))

    def test_bits_without_a_pin(self):
        # Assumption 27. PULF is no register at all, and bit 2 of PUL1 is one that p. 45 of
        # 002-04627 has as writable.
        for name, without in (("DDRF", 0xF8), ("DDRG", 0xF9), ("PULG", 0xF9), ("PUL6", 0x03),
                              ("PUL1", 0x00), ("PDRF", 0xF8), ("PDRG", 0xF9), ("DDR1", 0x00)):
            bench = Bench()
            m = bench.machine
            if name.startswith("PDR"):
                bench.write(name.replace("PDR", "DDR"), 0x07)
            for bit in range(8):
                before = m.assumed.get(NO_PIN, 0)
                bench.write(name, 1 << bit)
                bench.read(name, rmw=True)
                self.assertEqual(m.assumed.get(NO_PIN, 0), before)
                bench.read(name)
                self.assertEqual(m.assumed.get(NO_PIN, 0) - before, without >> bit & 1,
                                 (name, bit))


class MisreadingTest(unittest.TestCase):
    """What is easily got wrong, one test each."""

    def test_a_read_depends_on_the_direction_and_a_bit_instruction_doesnt(self):
        # MN702-00009 p. 84, 002-04627 p. 34: the pin of an input, the latch of an output. A bit
        # instruction gets the latch each time.
        bench = Bench("test")
        bench.write("PDR0", 0x80)
        bench.write("DDR0", 0x7F)
        bench.pin("P07").drive(0)
        self.assertEqual((bench.read("PDR0"), bench.read("PDR0", rmw=True)), (0x00, 0x80))
        bench.pin("P07").release()
        bench.write("DDR0", 0xFF)
        self.assertEqual((bench.read("PDR0"), bench.read("PDR0", rmw=True)), (0x80, 0x80))
        self.assertEqual(bench.machine.assumed.get(LATCH_OR_PIN, 0), 0)

    def test_the_output_of_a_peripheral_is_read_with_the_direction_bit_at_0(self):
        # With a 1 there, a read of the latch that differs from the pin is assumption 25.
        bench = Bench("test")
        marks = 0
        for latch, output, direction in itertools.product((0, 1), repeat=3):
            with self.subTest(latch=latch, output=output, direction=direction):
                bench.write("PDR0", latch << 7)
                bench.write("DDR0", 0x7F | direction << 7)
                bench.write("OUTA", 0x80 | output)
                self.assertEqual(bench.pin("P07").level, output)
                self.assertEqual(bench.read("PDR0") >> 7, latch if direction else output)
                self.assertEqual(bench.read("PDR0", rmw=True) >> 7, latch)
                marks += direction and latch != output
                self.assertEqual(bench.machine.assumed.get(LATCH_OR_PIN, 0), marks)

    def test_a_pull_up_ends_at_a_low_output_and_not_every_pin_has_one(self):
        # MN702-00009 p. 85; 002-04627 p. 9-11 and 45.
        bench = Bench()
        for letter in PULLED:
            bench.write(f"PUL{letter}", 0xFF)
        levels = {entry[:3]: bench.pin(entry[:3]).level for entry in PINS}
        self.assertEqual({name for name, level in levels.items() if level is None},
                         {"P12", "P60", "P61", "PF0", "PF1", "PF2"})
        pin = bench.pin("P00")
        bench.write("DDR0", 0x01)
        self.assertEqual((pin.output, pin.level), (0, 0))
        bench.write("DDR0", 0x00)
        self.assertEqual((pin.output, pin.level), (None, 1))

    def test_a_reset_leaves_the_analogue_pins_switched_off(self):
        # MN702-00009 p. 85, 002-04627 p. 9, 10 and 38: only port 0 has any.
        bench = Bench()
        for letter in "01":
            for bit in range(8):
                bench.pin(f"P{letter}{bit}").drive(1)
        self.assertEqual((bench.read("PDR0"), bench.read("PDR1")), (0x00, 0xFF))
        self.assertEqual(bench.machine.assumed[CLOSED], 1)
        bench.write("AIDRL", 0xF0)
        self.assertEqual(bench.read("PDR0"), 0xF0)
        bench.reset("pin")
        self.assertEqual((bench.read("AIDRL"), bench.read("PDR0")), (0x00, 0x00))

    def test_sysc_decides_about_five_pins_and_a_reset_releases_all(self):
        # MN702-00009 p. 606 and 607; p. 62: the reset doesn't wait for a clock to do it.
        five = {"PF0", "PF1", "PF2", "PG1", "PG2"}
        bench = Bench()
        bench.write("PDRF", 0x04)
        bench.write("SYSC", 0xC2)
        bench.write("PDRF", 0x00)
        for letter in PORTS:
            bench.write(f"DDR{letter}", 0xFF)
        driven = {entry[:3] for entry in PINS if bench.pin(entry[:3]).output == 0}
        self.assertEqual(len(driven), 29)
        bench.write("PDRF", 0x04)
        bench.write("SYSC", 0x03)
        released = {entry[:3] for entry in PINS if bench.pin(entry[:3]).output is None}
        self.assertEqual(released, five)
        m = bench.machine
        m.record_pins("P00", "P64")
        m.log.clear()
        before = m.time_ps
        bench.reset("pin")
        self.assertEqual({entry[:3] for entry in PINS if bench.pin(entry[:3]).output is None},
                         {entry[:3] for entry in PINS})
        self.assertEqual([(c.pin, c.level, c.time_ps) for c in m.log],
                         [("P00", None, before), ("P64", None, before)])
        self.assertEqual(bench.read("SYSC"), 0xC3)


class SystemTest(unittest.TestCase):
    def test_what_only_a_power_on_resets(self):
        # MN702-00009 p. 607: bits 1 and 0.
        for low in range(4):
            bench = Bench()
            bench.write("PDRF", 0x04)
            bench.write("SYSC", 0x0C | low)
            bench.reset("pin")
            self.assertEqual(bench.read("SYSC"), 0xC0 | low)
            bench.reset("power-on")
            self.assertEqual(bench.read("SYSC"), 0xC3)

    def test_the_reset_pin_as_an_output_without_a_reset_output(self):
        # Assumption 28: the chip would hold its own reset down.
        for sysc, marks in ((0xC3, 0), (0xC1, 1), (0xC2, 0), (0xC0, 0)):
            bench = Bench()
            bench.write("PDRF", 0x04)
            bench.write("SYSC", sysc)
            bench.write("DDRF", 0x04)
            self.assertEqual(bench.machine.assumed.get(RESET_PIN, 0), 0)
            bench.write("PDRF", 0x00)
            self.assertEqual(bench.machine.assumed.get(RESET_PIN, 0), marks)
            self.assertEqual(bench.pin("PF2").output, None if sysc & 1 else 0)

    def test_sysc_alone_can_make_that_setting(self):
        # The direction is 1 and the data 0 already when the reset output is switched off.
        bench = Bench()
        bench.write("DDRF", 0x04)
        self.assertNotIn(RESET_PIN, bench.machine.assumed)
        bench.write("SYSC", 0xC1)
        self.assertEqual(bench.machine.assumed[RESET_PIN], 1)
        bench.write("SYSC", 0xC3)
        self.assertEqual(bench.machine.assumed[RESET_PIN], 1)

    def test_the_reset_pin_can_be_read(self):
        # 002-04627 p. 52: nothing switches its input off.
        bench = Bench()
        bench.write("DDRF", 0x03)
        with self.assertRaises(StopError) as caught:
            bench.read("PDRF")
        self.assertEqual(caught.exception.stop.pin, "PF2")
        for level in (1, 0):
            bench.pin("PF2").drive(level)
            self.assertEqual(bench.read("PDRF"), level << 2)

    def test_a_word_across_two_registers(self):
        # PDR0 and DDR0 in one instruction.
        m = Machine(image=assemble(".org 0x9000\nMOVW A,#0xFFFF\nMOVW 0x00,A\nNOP"))
        m.reg.pc = 0x9000
        m.run(max_instructions=2)
        self.assertEqual([m.pin(f"P0{bit}").output for bit in range(8)], [1] * 8)


class InputOfAPeripheralTest(unittest.TestCase):
    """A pin that a peripheral uses as its input, such as a serial port's, on the chip `test`.

    Its block A listens to P06 and samples it. MN702-00009 p. 84: the port register shows the
    pin meanwhile. AIDRL has to be 1 for that and for the peripheral (p. 84, 002-04627 p. 34-36);
    the direction only says whether the port drives the pin itself.
    """

    def test_a_program_reads_the_pin_that_a_peripheral_listens_to(self):
        m = chip("""
            MOV 0x1A,#1         ; block A listens
            MOV 0x01,#0xBF      ; the other pins are outputs
            MOV A,0x00
            MOV A,0x00
        """)
        pin = m.pin("P06")
        pin.drive(0)
        m.run(max_instructions=3)
        self.assertEqual(m.reg.a & 0xFF, 0x00)
        pin.drive(1)
        m.run(max_instructions=1)
        self.assertEqual(m.reg.a & 0xFF, 0x40)
        self.assertEqual(m.assumed, {})

    def test_an_input_that_is_switched_off_is_low_for_both(self):
        bench = Bench("test")
        pin = bench.pin("P06")
        pin.drive(1)
        bench.write("INA", 0x01)
        bench.write("DDR0", 0xBF)
        seen = []

        def look():
            seen.append((bench.read("PDR0") >> 6, bench.read("LEVELA"),
                         bench.read("CHANGESA"), bench.read("HEARDA")))

        look()
        bench.write("AIDRL", 0xBF)  # which the peripheral hears as an edge
        look()
        pin.drive(0)
        pin.drive(1)
        pin.release()  # not floating either: nobody asks the pin
        look()
        bench.idle(1)
        pin.drive(1)
        bench.write("AIDRL", 0xFF)
        look()
        self.assertEqual(seen, [(1, 1, 0, 0), (0, 0, 1, 0), (0, 0, 1, 0), (1, 1, 2, 1)])
        self.assertGreater(bench.machine.assumed[CLOSED], 0)

    def test_a_peripheral_that_cant_see_a_high_pin_is_marked(self):
        def marks(bench):
            return bench.machine.assumed.get(CLOSED, 0)

        bench = Bench("test")
        bench.write("AIDRL", 0x00)
        pin = bench.pin("P06")
        pin.drive(1)
        self.assertEqual(marks(bench), 0)  # nobody cares
        bench.write("INA", 0x01)
        self.assertEqual(marks(bench), 1)
        pin.drive(0)
        self.assertEqual(marks(bench), 1)
        pin.drive(1)
        self.assertEqual(marks(bench), 2)
        bench.write("AIDRL", 0x40)
        self.assertEqual(marks(bench), 2)
        bench.write("AIDRL", 0x00)
        self.assertEqual(marks(bench), 3)

    def test_a_low_pin_makes_no_edge_when_its_input_is_switched(self):
        bench = Bench("test")
        bench.pin("P06").drive(0)
        bench.write("INA", 0x01)
        for value in (0x00, 0xFF, 0xBF, 0x40):
            bench.write("AIDRL", value)
        self.assertEqual(bench.read("CHANGESA"), 0)
        self.assertNotIn(CLOSED, bench.machine.assumed)
        # One that floats is another matter: it was undecided, and is low then.
        bench.pin("P06").release()
        bench.write("AIDRL", 0x00)
        self.assertEqual((bench.read("CHANGESA"), bench.read("HEARDA")), (2, 0))

    def test_a_sample_of_an_input_that_is_switched_off(self):
        bench = Bench("test")
        bench.write("AIDRL", 0x00)
        bench.write("DLYLA", 1)
        for level, marks in ((None, 0), (0, 0), (1, 1)):
            if level is not None:
                bench.pin("P06").drive(level)
            bench.write("SLOT0A", 0xD0)
            bench.idle(1)
            self.assertEqual(bench.read("SAMPLESA"), 0)
            self.assertEqual(bench.machine.assumed.get(CLOSED, 0), marks)

    def test_the_direction_only_drives(self):
        # The peripheral goes on hearing the pin, which has the port's level now.
        bench = Bench("test")
        bench.write("INA", 0x01)
        bench.write("PDR0", 0x40)
        bench.write("DDR0", 0x40)
        self.assertEqual((bench.read("LEVELA"), bench.read("HEARDA")), (1, 1))

    def test_a_pull_up_is_heard(self):
        bench = Bench("test")
        bench.write("INA", 0x01)
        bench.write("PUL0", 0x40)
        self.assertEqual((bench.read("LEVELA"), bench.read("HEARDA")), (1, 1))

    def test_a_pull_up_is_heard_along_a_wire(self):
        bench = Bench("test")
        bench.wire("P05", "P06")
        bench.write("INA", 0x01)
        bench.write("PUL0", 0x20)
        self.assertEqual((bench.read("LEVELA"), bench.read("HEARDA")), (1, 1))
        bench.write("PUL0", 0x00)
        self.assertEqual(bench.read("CHANGESA"), 2)

    def test_a_reset_opens_and_closes_them_again(self):
        bench = Bench("test")
        bench.pin("P06").drive(1)
        bench.write("AIDRL", 0x00)
        bench.reset("pin")
        self.assertEqual((bench.read("AIDRL"), bench.read("LEVELA")), (0xFF, 1))


class ConflictTest(unittest.TestCase):
    def test_a_read_during_a_conflict(self):
        # Only on the bench: a program doesn't get so far. No level is right, high no more than low.
        for output in (0, 1):
            bench = Bench("test")
            bench.write("DDR0", 0x7F)
            bench.pin("P07").drive(1 - output)
            bench.write("OUTA", 0x80 | output, allow=CLASH)  # a peripheral drives against it
            with self.assertRaises(StopError) as caught:
                bench.read("PDR0", allow=CLASH)
            stop = caught.exception.stop
            self.assertEqual((stop.reason, stop.pins), ("pin-floating", ("P07",)))
            bench.pin("P07").release()
            self.assertEqual(bench.read("PDR0"), output << 7)


class WiredTest(unittest.TestCase):
    def test_a_read_goes_along_a_wire(self):
        bench = Bench()
        bench.wire("P62", "P10")
        bench.wire("P10", "PG1")
        bench.write("DDR6", 0xFF)
        bench.write("DDR1", 0xFE)
        for level in (1, 0):
            bench.write("PDR6", 0x04 * level)
            self.assertEqual(bench.read("PDR1"), level)
        bench.write("DDR6", 0xFB)
        with self.assertRaisesRegex(StopError, "pin-floating.*P10"):
            bench.read("PDR1")
        bench.write("PULG", 0x02)
        self.assertEqual(bench.read("PDR1"), 1)


class ProgramTest(unittest.TestCase):
    def test_what_the_stop_says(self):
        m = Machine(image=assemble(".org 0x9000\nMOV A,0x02"))
        m.reg.pc = 0x9000
        with self.assertRaises(StopError) as caught:
            m.run_for(cycles=10)
        self.assertRegex(str(caught.exception), re.escape("read of PDR1 (0002), which shows P10"))
        self.assertEqual(m.instructions, 0)

    def test_the_stop_names_every_open_input(self):
        # Outputs, inputs with a level and those that are switched off don't count.
        m = Machine(image=assemble(".org 0x9000\nMOV A,0x02\nAND A,#0x01"))
        m.reg.pc = 0x9000
        m.pin("P10").pull(1)
        for name, value in (("P14", 0), ("P15", 1)):
            m.pin(name).drive(value)
        stop = m.run(max_instructions=1)
        self.assertEqual((stop.reason, stop.pin), ("pin-floating", "P11"))
        self.assertEqual(stop.pins, ("P11", "P12", "P13", "P16", "P17"))
        self.assertIsNone(stop.value)
        text = str(StopError(stop))
        self.assertIn("shows P11, P12, P13, P16 and P17, and nothing decides their levels", text)
        self.assertIn("also those that the program masks out", text)
        self.assertIn('with m.pin("P11"), m.pin("P12"), m.pin("P13"), m.pin("P16") and m.', text)
        for name in stop.pins:
            m.pin(name).pull(0)
        self.assertEqual(m.run(max_instructions=1).pins, ())

        bench = Bench()
        bench.write("AIDRL", 0x0F)
        bench.write("DDR0", 0x02)
        with self.assertRaises(StopError) as caught:
            bench.read("PDR0")
        self.assertEqual(caught.exception.stop.pins, ("P00", "P02", "P03"))

    def test_a_pin_that_moves_while_it_is_read(self):
        # Assumption 16, for the board's side.
        m = Machine(image=assemble(".org 0x9000\nMOV A,0x02\nNOP"))
        for bit in range(8):
            m.pin(f"P1{bit}").drive(0)
        m.reg.pc = 0x9000
        m.pin("P13").drive(1, at=m.time_ps + 1_000_000)
        m.run(max_instructions=1)
        self.assertEqual((m.reg.a & 0xFF, m.assumed[16]), (0, 1))


if __name__ == "__main__":
    unittest.main()
