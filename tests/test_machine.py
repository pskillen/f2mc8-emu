"""The whole chip: memory areas, registers, stops, the log, pins and calls."""

import copy
import ctypes
import dataclasses
import gc
import sys
import unittest
import unittest.mock
import weakref

from f2mc8emu import Machine, PinChange, RegisterWrite, StopError, UnwrittenError
from f2mc8emu import _library as lib

CODE = 0x9000
START = {0xFFFD: b"\x00\x90\x00"}  # mode byte 00, reset vector 9000

# A few instructions, as functions of their operands.
NOP, RET, PUSHW_A, DIVU, SETI = b"\x00", b"\x20", b"\x40", b"\x11", b"\x90"


def load(addr):  # MOV A,ext
    return bytes([0x60, addr >> 8, addr & 0xFF])


def store(addr, value):  # MOV A,#d8 ; MOV ext,A
    return bytes([0x04, value, 0x61, addr >> 8, addr & 0xFF])


def store_dir(addr, value):  # MOV dir,#d8
    return bytes([0x85, addr, value])


def set_bit(addr, bit):  # SETB dir:bit
    return bytes([0xA8 + bit, addr])


def jump(addr):  # JMP ext
    return bytes([0x21, addr >> 8, addr & 0xFF])


SP_0400 = b"\xe5\x04\x00"  # MOVW SP,#0400


def machine(*code, chip="mb95f636k", **more):
    return Machine(chip, {CODE: b"".join(code), **START}, **more)


def everything(m):
    """All that can be seen of a machine."""
    counts = m._counts()
    levels = []
    for pin in range(40):
        level = ctypes.c_uint32(9)
        try:
            m._library.f2mc8_pin_output(m._handle, pin, level)
        except lib.LibraryError:
            pass
        levels.append(level.value)
    info = m._mem_info(0, 0x10000)
    return (
        repr(m.reg),
        [getattr(counts, name) for name, _ in counts._fields_],
        info,
        m.ram.peek(0x1000, 0x1000) + m.ram.peek(0x8000, 0x8000) + m.ram.peek(0x0090, 0x0400),
        levels,
        m.notes,
        list(m.log),
    )


class StopTest(unittest.TestCase):
    """Each kind of trouble: its data, its text, and that nothing has happened."""

    def check(self, m, reason, text, **wanted):
        while m.reg.pc != wanted["pc"]:  # up to the instruction in question
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
        before = everything(m)
        stop = m.run(max_cycles=1000)
        self.assertEqual((stop.reason, stop.trouble), (reason, True))
        unused = {"register": None, "access": None, "value": None, "addr": None, "detail": 0}
        wanted = unused | wanted
        self.assertEqual({name: getattr(stop, name) for name in wanted}, wanted)
        self.assertEqual(everything(m), before)
        self.assertEqual(m.run(max_cycles=1000), stop)
        self.assertEqual(everything(m), before)
        with self.assertRaises(StopError) as caught:
            m.run_for(cycles=1000)
        self.assertEqual(caught.exception.stop, stop)
        message = str(caught.exception)
        self.assertTrue(message.startswith(f"{reason} at PC {stop.pc:04x}"), message)
        self.assertIn(f": {text}", message)
        self.assertNotIn("\n", message)

    def test_the_text_shows_the_instruction(self):
        for code, start in (
            (load(0x0004), "no-memory at PC 9000 (MOV A,ext(0x0004)): read of 0004"),
            (store_dir(0x60, 1), "unbuilt at PC 9000 (MOV 0x60,#0x01): write of 01 to IBCR00"),
            (b"\xfc\xfe", "cycle-limit at PC 9000 (BNZ 0x9000): the limit"),
            (b"\x44", "undefined-opcode at PC 9000: 44 isn't"),
            (b"\x60\x00", "fetch-unwritten at PC 9000: code at 9002"),  # cut short
            (jump(0x0200), "fetch-unwritten at PC 0200: code at 0200"),
            (jump(0x0000), "fetch-forbidden at PC 0000: code at PDR0"),
        ):
            with self.subTest(start), self.assertRaises(StopError) as caught:
                machine(code).run_until(pc=0xFFF0, max_cycles=100)
            self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        # At the end of memory, and without a start.
        m = Machine(image={0xFFFF: b"\x11"})
        with self.assertRaisesRegex(StopError, "^not-started at PC [0-9a-f]{4}: "):
            m.run_for(cycles=100)
        m.reg.pc = 0xFFFF
        with self.assertRaisesRegex(StopError, r"^divide-by-zero at PC ffff \(DIVU A\): "):
            m.run_for(cycles=100)
        again = copy.copy(StopError(m.run(max_cycles=1), "x", "y", "NOP"))
        self.assertEqual(str(again), "divide-by-zero at PC ffff (NOP): y (instead of x)")

    def test_undefined_opcode(self):
        self.check(machine(b"\x44"), "undefined-opcode", "44 isn't an instruction",
                   pc=CODE, addr=CODE, opcode=0x44, access="fetch")

    def test_divide_by_zero(self):
        self.check(machine(DIVU), "divide-by-zero", "DIVU A with A = 0", pc=CODE, opcode=0x11)

    def test_fetch_unwritten_flash(self):
        self.check(machine(b"\x04"), "fetch-unwritten", "code at 9001, which nothing has written",
                   pc=CODE, addr=CODE + 1, opcode=0x04, access="fetch")

    def test_fetch_unwritten_ram(self):
        m = machine(jump(0x0200))
        opcode = m.ram.peek(0x0200)[0]
        self.check(m, "fetch-unwritten", "code at 0200", pc=0x200, addr=0x200, opcode=opcode,
                   access="fetch")

    def test_fetch_forbidden(self):
        for addr, kind, register in (
            (0x0000, 1, "PDR0"), (0x0004, 0, None), (0x0080, 0, None), (0x0490, 0, None),
            (0x0FEF, 1, "WICR"), (0x2000, 0, None), (0x7FFF, 0, None),
        ):
            with self.subTest(f"{addr:04x}"):
                self.check(machine(jump(addr)), "fetch-forbidden", "code at", pc=addr, addr=addr,
                           register=register, detail=kind, opcode=None, access="fetch")

    def test_read_unwritten(self):
        self.check(machine(load(0x0123)), "read-unwritten", "read of 0123, which nothing",
                   pc=CODE, addr=0x123, access="read")
        # The second byte of a word, and of what RET takes from the stack.
        m = machine(b"\xc4\x01\x23")
        m.ram[0x123] = 1
        self.check(m, "read-unwritten", "read of 0124", pc=CODE, addr=0x124, access="read")
        m = machine(b"\xe5\x01\x23", RET)
        m.ram[0x123] = 1
        self.check(m, "read-unwritten", "read of 0124", pc=CODE + 3, addr=0x124, access="read")

        # RETI takes four bytes.
        m = machine(b"\xe5\x01\x23", b"\x30")
        m.ram[0x123:0x126] = bytes(3)
        self.check(m, "read-unwritten", "read of 0126", pc=CODE + 3, addr=0x126, access="read")

    def test_what_to_do_about_an_unwritten_byte(self):
        def set_it(m):
            m.ram[0x0123] = 1

        for cure in (set_it, lambda m: m.note("read-unwritten")):
            m = machine(load(0x0123))
            self.check(m, "read-unwritten", "read of 0123, which nothing has written since "
                       "power-on; set m.ram[0x0123] first, or count such reads with "
                       'm.note("read-unwritten")', pc=CODE, addr=0x123, access="read")
            cure(m)
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_no_memory(self):
        for addr in (
            0x0004, 0x007F, 0x0080, 0x008F, 0x0490, 0x0F7F, 0x0F89, 0x0FFF, 0x2000, 0x7FFF,
        ):
            with self.subTest(f"{addr:04x}"):
                self.check(machine(load(addr)), "no-memory", f"read of {addr:04x}, where this chip",
                           pc=CODE, addr=addr, access="read")
                self.check(machine(store(addr, 0)), "no-memory", f"write of 00 to {addr:04x}",
                           pc=CODE + 2, addr=addr, access="write", value=0)

    def test_the_second_byte_of_a_word_stops_the_first(self):
        # MOVW A,#1234 ; MOVW 048F,A : 048F is RAM, 0490 is nothing
        self.check(machine(b"\xe4\x12\x34\xd4\x04\x8f"), "no-memory", "write of 34 to 0490",
                   pc=CODE + 3, addr=0x490, access="write", value=0x34)

    def test_unbuilt_write(self):
        self.check(machine(store(0x0060, 0x12)), "unbuilt",
                   "write of 12 to IBCR00 (0060), which isn't modelled; log_register(0x0060)",
                   pc=CODE + 2, addr=0x60, register="IBCR00", access="write", value=0x12)

    def test_unbuilt_bit_instruction(self):
        # The read alone would pass, with a note. The write is what stops it.
        self.check(machine(set_bit(0x60, 3)), "unbuilt", "write of 08 to IBCR00",
                   pc=CODE, addr=0x60, register="IBCR00", access="write", value=0x08)

    def test_unbuilt_with_unknown_reset_bits(self):
        self.check(machine(load(0x0FDC)), "unbuilt", "read of OPDUR (0fdc)",
                   pc=CODE, addr=0xFDC, register="OPDUR", access="read")
        self.check(machine(store(0x0FDC, 0x00)), "unbuilt", "write of 00 to OPDUR",
                   pc=CODE + 2, addr=0xFDC, register="OPDUR", access="write", value=0x00)

    def test_flash_write(self):
        self.check(machine(store(0xA000, 0xFF)), "flash-ignored",
                   "write of ff to a000, which the chip ignores as FSR:WRE is 0",
                   pc=CODE + 2, addr=0xA000, access="write", value=0xFF, detail=1)
        # What a push does while SP is still 0.
        self.check(machine(PUSHW_A), "flash-ignored", "write of 00 to ffff", pc=CODE, addr=0xFFFF,
                   access="write", value=0, detail=1)

    def test_unbuilt_read_can_be_made_to_stop(self):
        m = machine(load(0x0FEF))
        m.stop_on("unbuilt-read")
        self.check(m, "unbuilt-read", "read of WICR (0fef), which isn't modelled; it still has",
                   pc=CODE, addr=0xFEF, register="WICR", access="read")

    def test_reading_pins(self):
        for addr, name, pin, number in (
            (0x02, "PDR1", "P10", 8), (0x28, "PDRF", "PF0", 24), (0x2A, "PDRG", "PG1", 33),
        ):
            with self.subTest(name):
                m = machine(load(addr))
                self.check(m, "pin-floating", f"read of {name}", pc=CODE, addr=addr,
                           register=name, access="read", pin=pin, detail=number)
        # BBS only tests the bit, so it isn't a read-modify-write.
        self.check(machine(b"\xb8\x02\x00"), "pin-floating", "read of PDR1", pc=CODE, addr=2,
                   register="PDR1", access="read", pin="P10", detail=8)

    def test_stack_floor(self):
        m = machine(SP_0400, PUSHW_A, PUSHW_A)
        m.stack_floor = 0x3FD
        self.check(m, "stack-floor", "push to 03fc, below the floor 03fd", pc=CODE + 4, addr=0x3FC,
                   access="write", value=0, detail=0x3FD)
        # Moving the floor is the way on.
        m.stack_floor = None
        self.assertIsNone(m.stack_floor)
        m.run(max_instructions=1)
        self.assertEqual(m.lowest_sp, 0x3FC)

    def test_a_refused_interrupt_entry_changes_nothing(self):
        for sp, reason, addr in ((0x0091, "no-memory", 0x8F), (0x0082, "no-memory", 0x81),
                                 (0x1002, "flash-ignored", 0x1001), (0x0003, "flash-ignored", 0xFFFF)):
            m = machine(NOP)
            m.reg.sp = sp
            before = everything(m)
            info, stop = lib.StepInfo(), lib.Stop()
            m._library.f2mc8_step(m._handle, lib.DO_INTERRUPT, 0, info, stop)
            name = m._library.f2mc8_reason_name(stop.reason).decode()
            self.assertEqual((info.kind, name, stop.addr), (lib.STEP_STOPPED, reason, addr))
            self.assertEqual(everything(m), before)


class NoteTest(unittest.TestCase):
    def test_what_happens_instead(self):
        m = machine(b"\x44", DIVU, load(0x0123), jump(0x8000))
        self.assertEqual(m.notes, {})
        for reason in ("undefined-opcode", "divide-by-zero", "read-unwritten"):
            self.assertEqual(m.run(max_cycles=1000).reason, reason)
            m.note(reason)
            m.run(max_instructions=1)
            self.assertEqual(m.notes[reason], 1)
        self.assertEqual(m.reg.a & 0xFF, m.ram.peek(0x0123)[0])
        # Blank flash reads FF, which is BLT rel; its operand is FF as well.
        m.reg.n = m.reg.v = 0
        self.assertEqual(m.run(max_cycles=1000).reason, "fetch-unwritten")
        m.note("fetch-unwritten")
        m.run(max_instructions=1)
        self.assertEqual((m.reg.pc, m.notes["fetch-unwritten"]), (0x8002, 1))

    def test_noted_values_are_seeded(self):
        one, same, other = (Machine(seed=seed).ram.peek(0x90, 0x400) for seed in (5, 5, 6))
        self.assertEqual(one, same)
        self.assertNotEqual(one, other)

    def test_reading_isnt_writing(self):
        m = machine(load(0x0123))
        m.note("read-unwritten")
        m.run(max_instructions=1)
        with self.assertRaises(UnwrittenError):
            m.ram[0x123]

    def test_stop_on_ends_a_note(self):
        m = machine(DIVU, DIVU, load(0x0FEF), load(0x0FEF), load(0x0FEF))
        m.note("divide-by-zero")
        m.run(max_instructions=1)
        m.stop_on("divide-by-zero")
        self.assertEqual(m.run(max_instructions=1).reason, "divide-by-zero")
        m.reg.pc += 1
        m.run(max_instructions=1)
        m.stop_on("unbuilt-read")
        self.assertEqual(m.run(max_instructions=1).reason, "unbuilt-read")
        self.assertEqual(m.notes, {"divide-by-zero": 1, "unbuilt-read": 1})
        m.note("unbuilt-read")
        m.run(max_instructions=1)
        self.assertEqual(m.notes["unbuilt-read"], 2)
        for reason in ("cycle-limit", "pc", "not-started", "unbuild"):
            with self.subTest(reason), self.assertRaises(ValueError):
                m.stop_on(reason)

    def test_what_cant_be_passed_over(self):
        m = Machine()
        for reason in (
            "fetch-forbidden", "no-memory", "unbuilt", "unbuilt-mode", "reserved-setting",
            "stack-floor", "cycle-limit", "not-started",
        ):
            with self.subTest(reason), self.assertRaisesRegex(ValueError, "can't be passed over"):
                m.note(reason)
        with self.assertRaisesRegex(ValueError, "no stop reason"):
            m.note("unbuild")


class RegisterTest(unittest.TestCase):
    def test_reset_values_can_be_read_with_a_note(self):
        m = machine(load(0x0FEF), load(0x0F9C), load(0x0042))
        for value in (0x40, 0xFF, 0x05):
            m.run(max_instructions=1)
            self.assertEqual(m.reg.a & 0xFF, value)
        self.assertEqual(m.notes, {"unbuilt-read": 3})

    def test_writing_the_reset_value_is_allowed_without_a_note(self):
        m = machine(store(0x0FEF, 0x40), store(0x0060, 0), load(0x0FEF))
        self.assertEqual(m.run(max_instructions=4).reason, "instruction-limit")
        self.assertEqual(m.notes, {})
        m.run(max_instructions=1)
        self.assertEqual((m.reg.a & 0xFF, m.notes), (0x40, {"unbuilt-read": 1}))

    def test_a_register_that_was_changed_through_the_log_isnt_known_any_more(self):
        m = machine(store(0x60, 1), store(0x60, 0), load(0x60), store(0x60, 0))
        m.log_register(0x60)
        m.run(max_instructions=4)
        self.assertEqual(m.run(max_instructions=1).reason, "unbuilt")
        m._library.f2mc8_unlog_register(m._handle, 0x60)
        self.assertEqual(m.run(max_instructions=1).reason, "unbuilt")
        m.reg.pc += 3
        self.assertEqual(m.run(max_instructions=2).reason, "unbuilt")
        # A reset brings back its reset value.
        m.reset("pin")
        m.reg.pc = CODE + 10
        self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")

    def test_what_only_a_power_on_resets(self):
        # WATR keeps everything: MN702-00009 p. 70. tests/test_ports.py has SYSC.
        m = machine(store(0x05, 0x12), load(0x05))
        m.run(max_instructions=2)
        for cause, watr in (("pin", 0x12), ("power-on", 0xFF)):
            m.reset(cause)
            m.reg.pc = CODE + 5
            self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
            self.assertEqual(m.reg.a & 0xFF, watr, cause)

    def test_bank_pointers(self):
        m = machine(store(0x0078, 0x1A), load(0x0078))
        m.log_register(0x78)
        m.run(max_instructions=3)
        self.assertEqual((m.reg.rp, m.reg.dp, m.reg.a & 0xFF), (3, 2, 0x1A))
        self.assertEqual((m.ram[0x78], m.log[0].value, m.log[0].register), (0x1A, 0x1A, None))
        m.ram[0x78] = 0xFF
        self.assertEqual((m.reg.rp, m.reg.dp), (31, 7))

    def test_direction_registers_read_back(self):
        m = machine(store(0x01, 0xA5), load(0x01), set_bit(0x01, 1), load(0x01))
        m.run(max_instructions=3)
        self.assertEqual(m.reg.a & 0xFF, 0xA5)
        m.run(max_instructions=2)
        self.assertEqual((m.reg.a & 0xFF, m.notes), (0xA7, {}))


class ChipTest(unittest.TestCase):
    AREAS = {  # 002-04627 p. 20
        "2": (0x018F, 0xF000), "3": (0x028F, 0xE000), "4": (0x048F, 0xC000), "6": (0x048F, 0x8000),
    }

    def test_memory_areas_of_every_member(self):
        names = [f"mb95f63{size}{kind}" for size in self.AREAS for kind in "hk"] + ["xt95f636k"]
        for name in names:
            ram_last, flash_first = self.AREAS[name[7]]
            info = Machine(name)._mem_info(0, 0x10000)
            kinds = bytes(byte & lib.MEM_KIND for byte in info)
            with self.subTest(name):
                self.assertEqual(kinds[0x0080:0x0090], bytes(16))
                self.assertEqual(kinds[0x0090:0x0F80].rstrip(b"\0"), bytes([2]) * (ram_last - 0x8F))
                self.assertEqual(kinds[0x1000:0x2000], bytes([3]) * 0x1000)
                self.assertEqual(kinds[0x2000:].lstrip(b"\0"), bytes([3]) * (0x10000 - flash_first))
                self.assertEqual(kinds.count(1), 171)

    def test_unknown_chips(self):
        for name in ("mb95f637k", "", "MB95F636K", "mb95f636k\0", "mb95f636k\0h", None):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "there is no chip"):
                Machine(name)
        with self.assertRaisesRegex(ValueError, "seed"):
            Machine(seed=-1)

    def test_seeds_and_resets(self):
        m = machine(SP_0400, PUSHW_A)
        m.run(max_instructions=2)
        m.ram[0x90:0x92] = b"\1\2"
        cycles = m.cycles
        m.reset("pin")
        self.assertEqual((m.ram[0x90:0x92], m.lowest_sp, m.cycles), (b"\1\2", None, cycles + 7))
        self.assertEqual((m.reg.pc, m.reg.sp, m.started), (CODE, 0, True))
        before = m.ram.peek(0x90, 64)
        m.reset()
        self.assertNotEqual(m.ram.peek(0x90, 64), before)
        with self.assertRaises(UnwrittenError) as caught:
            m.ram[0x90]
        self.assertEqual((caught.exception.addr, str(caught.exception)[:27]),
                         (0x90, "nothing has written 0090; r"))
        with self.assertRaisesRegex(ValueError, "cause"):
            m.reset("supervisor")

    def test_no_valid_start(self):
        for image, mode in (({CODE: NOP}, 0xFF), ({CODE: NOP, 0xFFFD: b"\x01\x90\x00"}, 1)):
            m = Machine(image=image)
            self.assertFalse(m.started)
            stop = m.run(max_cycles=10)
            self.assertEqual((stop.reason, stop.trouble, stop.detail, stop.value, stop.addr),
                             ("not-started", False, 1, mode, None))
            self.assertEqual(m.run_for(cycles=10, allow=("not-started",)), stop)
            with self.assertRaisesRegex(StopError, f"mode byte at fffd is {mode:02x}"):
                m.run_for(cycles=10)
            m.reg.pc = CODE
            self.assertTrue(m.started)

    def test_code_in_ram(self):
        m = machine(jump(0x100))
        m.ram[0x100:0x103] = store_dir(0x90, 7)
        m.run(max_instructions=2)
        self.assertEqual(m.ram[0x90], 7)
        self.assertEqual([info >> 3 for info in m._mem_info(0x100, 4)], [3, 3, 3, 0])


class MemoryTest(unittest.TestCase):
    def test_reading_and_writing(self):
        m = Machine(image=b"\x12", base=0x1000)
        m.ram[0x48E:0x490] = b"\1\2"
        m.ram[0x100] = 0xFF
        self.assertEqual((m.ram[0x48F], m.ram[0x48E:0x490], m.ram[0x1000]), (2, b"\1\2", 0x12))
        self.assertEqual(m.ram[0x100:0x100], b"")

    def test_refusals(self):
        m = Machine()
        for name, work, error, message in (
            ("register", lambda: m.ram[0x0060], ValueError, r"IBCR00 \(0060\) is a register"),
            ("nothing", lambda: m.ram[0x0080], ValueError, "it is nothing on mb95f636k"),
            ("peek", lambda: m.ram.peek(0x048F, 2), ValueError, "0490 can't be read"),
            ("flash", lambda: m.ram.__setitem__(0x9000, 1), ValueError, "it is flash: use load"),
            ("byte", lambda: m.ram.__setitem__(0x100, 256), ValueError, "0 to 255"),
            ("size", lambda: m.ram.__setitem__(slice(0x100, 0x102), b"\1"), ValueError, "2 bytes"),
            ("type", lambda: m.ram.__setitem__(slice(0x100, 0x102), 2), TypeError, "takes bytes"),
            ("address", lambda: m.ram[0x10000], ValueError, "0 to 0xffff"),
            ("negative", lambda: m.ram[-1], ValueError, "0 to 0xffff"),
            ("step", lambda: m.ram[0x100:0x110:2], ValueError, "no step"),
            ("open", lambda: m.ram[0x100:], ValueError, "a first and a last"),
            ("backwards", lambda: m.ram[0x110:0x100], ValueError, "no such range"),
            ("iteration", lambda: list(m.ram), TypeError, "not iterable"),
        ):
            with self.subTest(name), self.assertRaisesRegex(error, message):
                work()

    def test_registers(self):
        m = Machine()
        m.reg.ps = 0xABCD
        reg = m.reg
        self.assertEqual((reg.rp, reg.dp, reg.ccr, reg.ps), (21, 3, 0xCD, 0xABCD))
        self.assertEqual((reg.h, reg.i, reg.il, reg.n, reg.z, reg.v, reg.c), (1, 1, 0, 1, 1, 0, 1))
        reg.ccr = 0x32
        self.assertEqual((reg.il, reg.v, reg.ps), (3, 1, 0xAB32))
        for name, value in (("a", 0x10000), ("il", 4), ("ps", -1), ("ccr", 256), ("a", 1.0)):
            with self.subTest(name), self.assertRaises(ValueError):
                setattr(reg, name, value)
        with self.assertRaises(AttributeError):
            reg.x = 1


class RunTest(unittest.TestCase):
    def test_limits(self):
        m = machine(b"\x01" * 10)  # MULU A, 8 cycles
        self.assertEqual(m.cycles, 7)
        stop = m.run(max_cycles=9)
        self.assertEqual((stop.reason, stop.trouble, stop.cycles, stop.time_ps),
                         ("cycle-limit", False, 23, 668_000_000))
        self.assertEqual(m.run(max_instructions=3).reason, "instruction-limit")
        self.assertEqual(m.instructions, 5)
        self.assertEqual(m.run_for(cycles=8).pc, CODE + 6)
        self.assertEqual(m.run_until(pc=CODE + 8).reason, "pc")
        with self.assertRaisesRegex(StopError, r"cycle-limit .* \(instead of reaching 8000\)"):
            m.run_until(pc=0x8000, max_cycles=8)
        self.assertEqual(m.run_until(pc=0x8000, max_cycles=8, allow="cycle-limit").pc, CODE + 10)

    def test_arguments(self):
        m = machine(NOP)
        for name, work, message in (
            ("no limit", lambda: m.run(), "needs max_cycles or"),
            ("zero", lambda: m.run(max_cycles=0), "at least 1"),
            ("too big", lambda: m.run(max_instructions=1 << 64), "at least 1"),
            ("pc", lambda: m.run(max_cycles=1, until_pc=0x10000), "until_pc"),
            ("allow", lambda: m.run_for(cycles=1, allow=("notstarted",)), "no stop reason"),
            ("call at", lambda: m.call(-1), "address"),
            ("call with", lambda: m.call(CODE, a=0x10000), "a must be"),
            ("call for", lambda: m.call(CODE, max_cycles=0), "at least 1"),
        ):
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                work()


class CallTest(unittest.TestCase):
    ROUTINE = 0xA000

    def machine(self, *code):
        return Machine(image={CODE: NOP, self.ROUTINE: b"".join(code), **START})

    def test_result(self):
        # PUSHW A ; MULU A ; MOVW IX,A ; MOVW A,#0021 ; POPW A ; RET
        m = self.machine(PUSHW_A, b"\x01", b"\xe2", b"\xe4\x00\x21", b"\x50", RET)
        m.reg.ep = 0x1234
        before = m.cycles
        result = m.call(self.ROUTINE, a=0x0C, t=0x0B, sp=0x400)
        self.assertEqual((result.a, result.t, result.ix, result.ep), (0x0C, 0x84, 0x84, 0x1234))
        self.assertEqual((result.cycles, result.instructions), (4 + 8 + 1 + 3 + 3 + 6, 6))
        self.assertEqual(result.cycles_with_extras, result.cycles + 6)
        self.assertEqual((result.lowest_sp, result.ps), (0x3FC, m.reg.ps))
        self.assertEqual((m.reg.pc, m.reg.sp, m.cycles - before), (CODE, 0x400, result.cycles))

    def test_lowest_sp_is_the_routines_own(self):
        m = self.machine(PUSHW_A, b"\x50", RET, RET)
        self.assertEqual(m.call(self.ROUTINE, sp=0x300).lowest_sp, 0x2FC)
        self.assertEqual(m.call(self.ROUTINE, sp=0x400).lowest_sp, 0x3FC)
        self.assertIsNone(m.call(self.ROUTINE + 3).lowest_sp)
        self.assertEqual(m.lowest_sp, 0x2FC)
        m.reset("pin")
        self.assertIsNone(m.lowest_sp)

    def test_the_machines_lowest_sp_has_the_return_address(self):
        m = self.machine(RET, PUSHW_A, b"\x50", RET)
        self.assertIsNone(m.lowest_sp)
        self.assertIsNone(m.call(self.ROUTINE, sp=0x480).lowest_sp)
        self.assertEqual(m.lowest_sp, 0x47E)
        self.assertEqual(m.call(self.ROUTINE + 1, sp=0x480).lowest_sp, 0x47C)
        self.assertEqual(m.lowest_sp, 0x47C)
        m.call(self.ROUTINE, sp=0x480)
        self.assertEqual(m.lowest_sp, 0x47C)
        m.call(self.ROUTINE, sp=0x300)
        self.assertEqual(m.lowest_sp, 0x2FE)

    def test_an_image_without_a_start(self):
        m = Machine(image=RET, base=self.ROUTINE)
        self.assertFalse(m.started)
        self.assertEqual(m.call(self.ROUTINE, sp=0x400).cycles, 6)

    def test_nested_calls_return_to_the_right_place(self):
        # CALL A004 ; RET ; at A004: RET
        m = self.machine(b"\x31\xa0\x04", RET, RET)
        self.assertEqual(m.call(self.ROUTINE, sp=0x400).instructions, 3)

    def test_no_stack(self):
        m = self.machine(RET)
        with self.assertRaisesRegex(ValueError, "SP is 0"):
            m.call(self.ROUTINE)
        for sp in (0x0091, 0x0001, 0x0492, 0x9000):
            with self.subTest(f"{sp:04x}"), self.assertRaisesRegex(ValueError, "no RAM below SP"):
                m.call(self.ROUTINE, sp=sp)
        m.stack_floor = 0x3FF
        with self.assertRaisesRegex(ValueError, "no room above the stack floor"):
            m.call(self.ROUTINE, sp=0x400)
        m.stack_floor = 0x3FE
        m.call(self.ROUTINE, sp=0x400)

    def test_other_ways_to_0000(self):
        null_vector = {0xFFC0: bytes(2)}  # of CALLV #0
        for name, addr, code, more, sp in (
            ("CALL 0000", self.ROUTINE, b"\x31\x00\x00", {}, 0x3FC),
            ("CALLV #0", self.ROUTINE, b"\xe8", null_vector, 0x3FC),
            ("JMP 0000", self.ROUTINE, jump(0x0000), {}, 0x3FE),
            ("JMP @A", self.ROUTINE, b"\xe0", {}, 0x3FE),
            ("past the end", 0xFFFF, NOP, {}, 0x3FE),
        ):
            with self.subTest(name):
                m = Machine(image={addr: code} | more)
                with self.assertRaises(StopError) as caught:
                    m.call(addr, a=0, sp=0x400)
                self.assertEqual(
                    str(caught.exception),
                    f"fetch-forbidden at PC 0000: PC got there with SP {sp:04x} and not 0400; "
                    "look for a jump or call to 0000, code that runs past ffff, or an unbalanced "
                    f"stack (instead of returning from {addr:04x})",
                )
                # A limit met on arrival is a limit.
                m = Machine(image={addr: code} | more)
                with self.assertRaisesRegex(StopError, "^cycle-limit at PC 0000: the limit was"):
                    m.call(addr, a=0, sp=0x400, max_cycles=1)
        m = self.machine(RET)
        before = everything(m)
        with self.assertRaisesRegex(ValueError, "no routine at 0000"):
            m.call(0x0000, sp=0x400)
        self.assertEqual(everything(m), before)

    def test_an_interrupted_call_stays_in_the_routine(self):
        m = self.machine(PUSHW_A, NOP * 200, b"\x50", RET)
        before, take = m.instructions, m._take_log

        def interrupted():
            take()
            if m.instructions > before:
                raise KeyboardInterrupt

        with unittest.mock.patch.object(m, "_take_log", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                m.call(self.ROUTINE, a=0x1234, sp=0x400, max_cycles=100)
        self.assertGreater(m.reg.pc, self.ROUTINE)
        self.assertEqual((m.reg.sp, m.ram[0x3FC:0x400]), (0x3FC, b"\x12\x34\0\0"))
        m.run_until(pc=0x0000)
        self.assertEqual((m.reg.a, m.reg.sp), (0x1234, 0x400))

    def test_a_routine_that_doesnt_return(self):
        m = self.machine(PUSHW_A, jump(self.ROUTINE + 1))
        with self.assertRaisesRegex(StopError, "cycle-limit.*instead of returning from a000"):
            m.call(self.ROUTINE, sp=0x400, max_cycles=100)
        self.assertEqual((m.reg.pc, m.reg.sp), (self.ROUTINE + 1, 0x3FC))
        # Returning with a stack that is off by a word isn't returning.
        m = self.machine(b"\xe4\x00\x00", PUSHW_A, RET)
        with self.assertRaisesRegex(StopError, "with SP 03fe and not 0400"):
            m.call(self.ROUTINE, sp=0x400)
        # One POP too many, and the word above the return address is 0 as well.
        m = self.machine(b"\x50", RET)
        m.ram[0x3F0:0x3F2] = bytes(2)
        with self.assertRaisesRegex(StopError, "with SP 03f2 and not 03f0"):
            m.call(self.ROUTINE, sp=0x3F0)
        # Going there from a call with the right SP is a return, not trouble.
        m = self.machine(b"\x50", b"\xe0")  # POPW A ; JMP @A
        self.assertEqual(m.call(self.ROUTINE, sp=0x400).a, 0)


class LogTest(unittest.TestCase):
    def test_register_writes(self):
        m = machine(NOP, store_dir(0x60, 0x21), b"\xe4\x12\x34", b"\xd5\x60", load(0x60))
        m.log_register(0x60, reads=0x99)
        m.log_register(0x61)
        m.run(max_instructions=5)
        self.assertEqual(m.log, [
            RegisterWrite(12, 15, 624_000_000, CODE + 1, 0x60, "IBCR00", 0x21),
            RegisterWrite(19, 26, 652_000_000, CODE + 7, 0x60, "IBCR00", 0x12),
            RegisterWrite(19, 26, 652_000_000, CODE + 7, 0x61, "IBCR10", 0x34),
        ])
        self.assertEqual((m.reg.a & 0xFF, m.notes), (0x99, {}))

    def test_a_bit_instruction_starts_from_reads(self):
        m = machine(set_bit(0x60, 0))
        m.log_register(0x60, reads=0x80)
        m.run(max_instructions=1)
        self.assertEqual([entry.value for entry in m.log], [0x81])

    def test_a_built_register_works_as_usual(self):
        m = machine(store_dir(0x01, 0x0F))
        with self.assertRaisesRegex(ValueError, "DDR0 is modelled"):
            m.log_register(0x01, reads=0)
        m.log_register(0x01)
        m.run(max_instructions=1)
        self.assertEqual((m.log[0].register, m.log[0].value), ("DDR0", 0x0F))

    def test_refusals(self):
        m = Machine()
        for addr in (0x04, 0x7F, 0x80, 0x100, 0x9000):
            with self.subTest(addr), self.assertRaisesRegex(ValueError, "has no register at"):
                m.log_register(addr)
        for reads in (-1, 256, "1"):
            with self.subTest(reads), self.assertRaisesRegex(ValueError, "0 to 255"):
                m.log_register(0x60, reads=reads)

    def test_a_long_log_and_exact_limits(self):
        # Two writes and a jump, 4 + 4 + 4 cycles.
        code = store_dir(0x60, 1), store_dir(0x61, 2), jump(CODE)
        whole, parts = machine(*code), machine(*code)
        for m in (whole, parts):
            m.log_register(0x60)
            m.log_register(0x61)
        stop = whole.run(max_instructions=30_000)
        self.assertEqual((stop.reason, len(whole.log)), ("instruction-limit", 20_000))
        for _ in range(300):
            parts.run(max_instructions=100)
        self.assertEqual(parts.log, whole.log)
        self.assertEqual(whole.run(max_cycles=120_000).cycles, 7 + 240_000)
        self.assertEqual(len(whole.log), 40_000)

    def test_a_limit_reached_when_the_log_is_full(self):
        # The 4,097th write fills the log; it is instruction 8,193 and ends at cycle 32,772.
        code = store_dir(0x60, 1), jump(CODE)
        for limit in ({"max_instructions": 8193}, {"max_cycles": 32772}):
            for more in (0, 1):
                m = machine(*code)
                m.log_register(0x60)
                limits = {name: value + more for name, value in limit.items()}
                stop = m.run(**limits)
                self.assertIn(stop.reason, ("instruction-limit", "cycle-limit"))
                self.assertEqual((m.instructions, len(m.log)), (8193 + more, 4097))

    def raw_run(self, m, pc):
        args = lib.RunArgs(flags=lib.RUN_STOP_PC, max_cycles=10**6, stop_pc=pc)
        stop = lib.Stop()
        m._library.f2mc8_run(m._handle, args, stop)
        return stop

    def full_at_a_breakpoint(self):
        """The log gets full just as the program reaches the jump."""
        m = machine(store_dir(0x60, 1), jump(CODE))
        m.log_register(0x60)
        breakpoint = CODE + 3
        for _ in range(4096):
            self.assertEqual(self.raw_run(m, breakpoint).reason, lib.STOP_PC)
        stop = self.raw_run(m, breakpoint)
        self.assertEqual((stop.reason, stop.pc), (lib.STOP_LOG_FULL, breakpoint))
        self.assertEqual(self.raw_run(m, breakpoint).reason, lib.STOP_LOG_FULL)
        return m, breakpoint

    def test_a_full_log_never_hides_a_breakpoint(self):
        m, breakpoint = self.full_at_a_breakpoint()
        m._take_log()
        before = m.instructions
        stop = self.raw_run(m, breakpoint)
        self.assertEqual((stop.reason, m.instructions), (lib.STOP_PC, before))
        # That was the breakpoint. Now it is passed as usual.
        stop = self.raw_run(m, breakpoint)
        self.assertEqual((stop.reason, m.instructions), (lib.STOP_PC, before + 2))

    def test_the_caller_going_elsewhere_ends_that(self):
        m, breakpoint = self.full_at_a_breakpoint()
        m._take_log()
        m.reg.pc = breakpoint
        before = m.instructions
        self.assertEqual(self.raw_run(m, breakpoint).reason, lib.STOP_PC)
        self.assertEqual(m.instructions, before + 2)
        # So does a single step: the jump, back to the start.
        m, breakpoint = self.full_at_a_breakpoint()
        m._take_log()
        m._library.f2mc8_step(m._handle, lib.DO_NEXT, 0, None, None)
        self.assertEqual(self.raw_run(m, CODE).reason, lib.STOP_PC)
        self.assertEqual(m.instructions, before + 1 + 2)

    PORT_0 = [f"P0{bit}" for bit in range(8)]

    def pin_loop(self):
        """A machine at the start of a loop that raises and lowers all pins of port 0."""
        m = machine(store_dir(0x01, 0xFF), store_dir(0x00, 0xFF), store_dir(0x00, 0x00),
                    jump(CODE + 3))
        m.run(max_instructions=1)
        return m

    def at_the_boundary(self, ending, recorded):
        """A machine that reached a limit just where the log gets full, if there is one."""
        m = self.pin_loop()
        if recorded:
            m.record_pins(*self.PORT_0)
        ending(m)
        self.assertEqual(len(m.log), self.FULL if recorded else 0)
        return m

    # In a loop of three instructions, two move eight pins each. The first of loop 257 is the
    # one that brings the log over its 4,096 entries. All of them take 4 cycles.
    FULL = 4096 + 8
    STEPS = 256 * 3 + 1

    def test_a_limit_at_a_full_log_is_like_any_other(self):
        def by_instructions(m):
            self.assertEqual(m.run(max_instructions=self.STEPS).reason, "instruction-limit")

        def by_cycles(m):
            self.assertEqual(m.run(max_cycles=self.STEPS * 4).reason, "cycle-limit")

        def by_run_until(m):
            with self.assertRaisesRegex(StopError, "cycle-limit"):
                m.run_until(pc=0xA000, max_cycles=self.STEPS * 4)

        def by_call(m):
            with self.assertRaisesRegex(StopError, "cycle-limit"):
                m.call(CODE + 3, sp=0x400, max_cycles=self.STEPS * 4)

        for ending in (by_instructions, by_cycles, by_run_until, by_call):
            for recorded in (False, True):
                with self.subTest(ending.__name__, recorded=recorded):
                    m = self.at_the_boundary(ending, recorded)
                    before, pc = m.instructions, m.reg.pc
                    self.assertEqual(m.run_until(pc=pc).pc, pc)
                    self.assertEqual(m.instructions, before + 3)

    def test_a_run_interrupted_at_a_full_log(self):
        def interrupted_before(_):
            raise KeyboardInterrupt

        def interrupted_after(m):
            take_log(m)
            raise KeyboardInterrupt

        take_log = Machine._take_log
        for interrupted in (interrupted_before, interrupted_after):
            with self.subTest(interrupted.__name__):
                m = self.pin_loop()
                m.record_pins(*self.PORT_0)
                with unittest.mock.patch.object(Machine, "_take_log", interrupted):
                    # Straight to the core: a run would take the log before it starts.
                    with self.assertRaises(KeyboardInterrupt):
                        self.assertEqual(self.raw_run(m, 0xA000).reason, lib.STOP_LOG_FULL)
                        m._take_log()
                self.assertEqual(m.instructions, 1 + self.STEPS)
                before, pc = m.instructions, m.reg.pc
                self.assertEqual(m.run_until(pc=pc).pc, pc)
                self.assertEqual(m.instructions, before + 3)
                self.assertEqual(len(m.log), self.FULL + 16)

    def test_the_log_has_a_limit(self):
        """However a run is parted by the limit, it gives what one without a limit does."""
        steps = 5 * self.STEPS  # about five full logs
        whole = self.pin_loop()
        whole.record_pins(*self.PORT_0)
        whole.log_limit = None
        self.assertEqual(whole.run(max_instructions=steps).reason, "instruction-limit")

        def run(m, left):
            return m.run(max_instructions=left)

        def run_for(m, left):
            return m.run_for(cycles=4 * left)

        def run_until(m, left):
            return m.run_until(pc=0xA000, max_cycles=4 * left)

        def clear(m, log):
            log += m.log
            m.log.clear()

        def raise_the_limit(m, _):
            m.log_limit = len(m.log) + 1

        for go in (run, run_for, run_until):
            for make_room in (clear, raise_the_limit):
                with self.subTest(go.__name__, make_room=make_room.__name__):
                    m = self.pin_loop()
                    m.record_pins(*self.PORT_0)
                    m.log_limit = 100
                    log, limits = [], 0
                    while m.instructions < whole.instructions:
                        left = whole.instructions - m.instructions
                        try:
                            stop, error = go(m, left), None
                        except StopError as caught:
                            stop, error = caught.stop, caught
                        if stop.reason != "log-limit":
                            break
                        limits += 1
                        self.assertEqual(error is None, go is run)
                        self.assertEqual((stop.trouble, stop.pc, stop.detail, stop.cycles),
                                         (False, m.reg.pc, m.log_limit, m.cycles))
                        self.assertEqual(stop.opcode, m.ram[stop.pc])
                        self.assertEqual((stop.addr, stop.access, stop.value), (None,) * 3)
                        self.assertLessEqual(len(m.log), 100 + self.FULL * (limits + 1))
                        # The next run ends at once.
                        before = m.instructions
                        self.assertEqual(m.run(max_cycles=1000), stop)
                        self.assertEqual(m.instructions, before)
                        make_room(m, log)
                    self.assertGreaterEqual(limits, 4)
                    self.assertEqual(log + m.log, whole.log)
                    self.assertEqual((m.cycles, m.cycles_with_extras, m.instructions, repr(m.reg)),
                                     (whole.cycles, whole.cycles_with_extras, whole.instructions,
                                      repr(whole.reg)))

    def test_a_call_that_reaches_the_limit_of_the_log(self):
        # 5,000 times MOV PDR0,#d8, and RET
        code = store_dir(0x00, 1) * 5000, RET
        whole, parts = machine(*code), machine(*code, log_limit=1)
        for m in (whole, parts):
            m.log_register(0x00)
        whole.call(CODE, sp=0x400)
        with self.assertRaises(StopError) as caught:
            parts.call(CODE, sp=0x400)
        self.assertRegex(
            str(caught.exception),
            r"^log-limit at PC \w{4} \(MOV 0x00,#0x01\): m.log has reached its limit of 1 "
            r"entries; go on after m.log.clear\(\) or with a higher m.log_limit \(instead of returning from 9000\)$",
        )
        self.assertEqual(parts.reg.sp, 0x3FE)
        parts.log_limit = None
        self.assertEqual(parts.run_until(pc=0x0000).pc, 0x0000)
        self.assertEqual((parts.reg.sp, parts.log), (0x400, whole.log))
        self.assertEqual((parts.cycles, parts.instructions), (whole.cycles, whole.instructions))

    def test_a_call_with_the_log_at_its_limit_changes_nothing(self):
        m = machine(store_dir(0x00, 1), RET, log_limit=1)
        m.log_register(0x00)
        m.call(CODE, a=1, sp=0x400)
        before = everything(m)
        for _ in range(2):
            with self.assertRaisesRegex(StopError, r"^log-limit at PC 9000 .*calling 9000\)$"):
                m.call(CODE, a=2, sp=0x300)
            self.assertEqual(everything(m), before)
        m.log.clear()
        self.assertEqual(m.call(CODE, a=2).a, 2)

    def test_a_call_counts_what_an_interrupted_run_left_in_the_core(self):
        m = machine(store_dir(0x00, 1), RET, log_limit=1)
        m.log_register(0x00)
        take = m._take_log

        def interrupted():
            if m.instructions:
                raise KeyboardInterrupt
            take()

        with unittest.mock.patch.object(m, "_take_log", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                m.run(max_instructions=1)
        self.assertEqual((m.log, m.instructions), ([], 1))
        before = everything(m)[:-1]  # all but the log
        with self.assertRaisesRegex(StopError, "^log-limit .*calling 9000"):
            m.call(CODE, sp=0x400)
        self.assertEqual(everything(m)[:-1], before)
        self.assertEqual([entry.value for entry in m.log], [1])

    def test_what_is_met_together_with_the_limit_of_the_log(self):
        def loop():
            m = self.pin_loop()
            m.record_pins(*self.PORT_0)
            m.log_limit = self.FULL
            return m

        m = loop()
        self.assertEqual(m.run(max_instructions=10**6).reason, "log-limit")
        self.assertEqual((m.instructions, len(m.log)), (1 + self.STEPS, self.FULL))
        for limits in ({"max_instructions": self.STEPS}, {"max_cycles": 4 * self.STEPS}):
            with self.subTest(limits):
                stop = loop().run(**limits)
                self.assertIn(stop.reason, ("instruction-limit", "cycle-limit"))
        # The address: the log gets full by a write in front of it, once each way.
        for write, wanted in ((4097, "pc"), (4098, "log-limit")):
            with self.subTest(wanted):
                code = store_dir(0x60, 1) * write
                m = machine(code, NOP, log_limit=1)
                m.log_register(0x60)
                stop = m.run(max_cycles=10**6, until_pc=CODE + 3 * write)
                self.assertEqual((stop.reason, stop.trouble, stop.detail == 0, stop.pc),
                                 (wanted, False, wanted == "pc", CODE + 3 * 4097))
                self.assertEqual(stop.opcode, m.ram[stop.pc])
        # An address that counts only with some SP, which is how a call ends.
        for sp, wanted in ((0x0400, "pc"), (0x03FE, "log-limit")):
            m = machine(SP_0400, store_dir(0x60, 1) * 4097, NOP, log_limit=1)
            m.log_register(0x60)
            self.assertEqual(m._run(10**6, None, CODE + 3 + 3 * 4097, sp).reason, wanted)
        # Without a start there is nothing for a limit to end.
        m.reset()
        m.load({0xFFFD: b"\x01"})
        m.reset()
        self.assertGreater(len(m.log), 1)
        self.assertEqual(m.run(max_cycles=100).reason, "not-started")
        # What the core stops for is reported as well, and the limit by the next run.
        m = machine(store_dir(0x60, 1), b"\x44", log_limit=1)
        m.log_register(0x60)
        self.assertEqual(m.run(max_cycles=100).reason, "undefined-opcode")
        self.assertEqual(m.run(max_cycles=100).reason, "log-limit")
        self.assertEqual(m.run_for(cycles=100, allow="log-limit").reason, "log-limit")

    def test_settings_of_the_limit(self):
        self.assertEqual(Machine().log_limit, 1_000_000)
        self.assertIsNone(Machine(log_limit=None).log_limit)
        m = Machine(log_limit=7)
        for value in (0, -1, 1.5, "7", True):
            with self.subTest(value):
                with self.assertRaisesRegex(ValueError, "log_limit must be at least 1"):
                    m.log_limit = value
                with self.assertRaisesRegex(ValueError, "log_limit must be at least 1"):
                    Machine(log_limit=value)
        self.assertEqual(m.log_limit, 7)
        # It isn't trouble, so it can't be set to pass or to stop.
        for work in (m.note, m.stop_on):
            with self.assertRaises(ValueError):
                work("log-limit")

    def interrupt_the_taking(self, m, point):
        """Run on, with an exception at one point while the log is taken. False: not reached.

        A point is a bytecode instruction, the finest step at which Python can be interrupted.
        """
        points = 0
        taking = Machine._take_log.__code__

        def is_taking(frame):
            while frame is not None and frame.f_code is not taking:
                frame = frame.f_back
            return frame is not None

        def trace(frame, event, _):
            nonlocal points
            if event == "call":
                if not is_taking(frame):
                    return None
                frame.f_trace_opcodes = True
            elif event == "opcode":
                points += 1
                if points == point:
                    raise KeyboardInterrupt
            return trace

        before = sys.gettrace()
        sys.settrace(trace)
        try:
            m.run(max_instructions=7)
        except KeyboardInterrupt:
            return True
        finally:
            sys.settrace(before)
        return False

    def test_an_interrupt_loses_and_doubles_nothing(self):
        def started():
            m = machine(store_dir(0x01, 0x03), store_dir(0x00, 0x03), store_dir(0x00, 0x00),
                        jump(CODE + 3))
            m.record_pins("P00", "P01")
            m.log_register(0x00)
            return m

        # Few at a time, so that the taking goes round more than once.
        with unittest.mock.patch("f2mc8emu.machine._LOG_ROOM", 4):
            whole = started()
            whole.run(max_instructions=7)
            whole.run(max_instructions=3)
            self.assertEqual(len(whole.log), 2 + 6 * 3)
            for finish in ("run", "reset"):
                point, reached = 0, True
                while reached:
                    point += 1
                    m = started()
                    reached = self.interrupt_the_taking(m, point)
                    self.assertEqual(m.log, whole.log[: len(m.log)], point)
                    if finish == "run":
                        # An interrupt before the run starts leaves all of it to do.
                        m.run(max_instructions=10 - m.instructions)
                        self.assertEqual(m.log, whole.log, point)
                    elif m.instructions == 7:
                        m.reset()
                        self.assertEqual(m.log[:14], whole.log[:14], point)
                        self.assertEqual([entry.level for entry in m.log[14:]], [None, None])
                self.assertGreater(point, 500)

    def test_run_until_isnt_disturbed_by_a_full_log(self):
        # Fill the log on the very way to the breakpoint: 4,097 writes in a row, then it.
        count = 4097
        m = machine(store_dir(0x60, 1) * count, NOP)
        m.log_register(0x60)
        stop = m.run_until(pc=CODE + 3 * count)
        self.assertEqual((stop.pc, m.instructions, len(m.log)), (CODE + 3 * count, count, count))


class PinTest(unittest.TestCase):
    def levels(self, m):
        return [(entry.pin, entry.level) for entry in m.log]

    def test_changes(self):
        m = machine(
            store_dir(0x00, 0x01),  # PDR0: nothing is an output yet
            store_dir(0x01, 0x03),  # DDR0: P00 high, P01 low
            set_bit(0x00, 1),  # P01 high
            store_dir(0x00, 0x02),  # P00 low, P01 stays
            store_dir(0x01, 0x02),  # P00 released
        )
        m.record_pins("P00", "P01")
        m.run(max_instructions=1)
        self.assertEqual(m.log, [])
        m.run(max_instructions=4)
        self.assertEqual(
            self.levels(m), [("P00", 1), ("P01", 0), ("P01", 1), ("P00", 0), ("P00", None)]
        )
        self.assertEqual(m.log[0], PinChange(15, 19, 636_000_000, CODE + 3, "P00", 1))
        # A bit instruction works on the stored data, not on the pins.
        self.assertEqual(m.notes, {})

    def test_only_recorded_pins(self):
        m = machine(store_dir(0x01, 0xFF))
        m.record_pins("P03")
        m.run(max_instructions=1)
        self.assertEqual(self.levels(m), [("P03", 0)])

    def test_open_drain_pins_are_never_high(self):
        # 002-04627 p. 45: with data 1 the pin is left alone.
        for data, direction, pins in (
            (0x02, 0x03, ("P11", "P12")),
            (0x16, 0x17, ("P60", "P61", "P62")),
        ):
            m = machine(store_dir(direction, 0xFF), store_dir(data, 0xFF))
            m.record_pins(*pins)
            m.run(max_instructions=2)
            ends = dict(self.levels(m))
            self.assertEqual(ends, {pin: 1 if pin in ("P11", "P62") else None for pin in pins})
            self.assertEqual([level for _, level in self.levels(m)[: len(pins)]], [0] * len(pins))

    def test_a_reset_releases_pins(self):
        m = machine(store_dir(0x01, 0x01))
        m.record_pins("P00")
        m.log_register(0x01)
        m.run(max_instructions=1)
        m.reset("pin")
        # It happens as the reset begins, before the wait for the clocks.
        self.assertEqual(m.log[-1], PinChange(18, 20, 620_000_000, CODE + 3, "P00", None))
        self.assertEqual(len(m.log), 3)  # no program wrote DDR0 back

    def test_pins_that_sysc_gives_away(self):
        # Ports F and G are outputs, and PF2 has data 1 while it changes: MN702-00009 p. 607.
        drive = store_dir(0x29, 0x07) + store_dir(0x2B, 0x06) + store_dir(0x28, 0x04)
        pins = ("PF0", "PF1", "PF2", "PG1", "PG2")
        for chip, pf2 in (("mb95f636k", 0), ("mb95f636h", None)):
            m = machine(drive, store(0x0FE8, 0x02), store_dir(0x28, 0x00), chip=chip)
            m.record_pins(*pins)
            m.run(max_instructions=2)
            self.assertEqual(self.levels(m), [("PF0", 0), ("PF1", 0), ("PG1", 0), ("PG2", 0)])
            m.log.clear()
            m.run(max_instructions=4)
            wanted = {pin: None for pin in pins if pin != "PF2"} | ({"PF2": 0} if pf2 == 0 else {})
            self.assertEqual({e.pin: e.level for e in m.log if isinstance(e, PinChange)}, wanted)

    def test_refusals(self):
        m = Machine()
        for name in ("P08", "PG0", "PF3", "p00", "", "INT00", "P00\0", "P00\0junk", 5):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "no port pin"):
                m.record_pins("P00", name)
        m.record_pins(*(f"P{port}{bit}" for port in "016" for bit in range(8)))


class RecordTest(unittest.TestCase):
    def test_results_cant_be_changed(self):
        stop = machine(NOP).run(max_instructions=1)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            stop.pc = 0

    def test_a_dropped_machine_is_freed_at_once(self):
        gc.collect()
        gc.disable()
        self.addCleanup(gc.enable)

        def used():
            m = machine(SP_0400, store_dir(0x01, 0xFF), b"\x44")
            m.record_pins("P00")
            m.ram[0x100] = m.reg.sp & 0xFF
            with self.assertRaises(StopError):
                m.run_for(cycles=100)
            with self.assertRaises(StopError):
                m.call(CODE, sp=0x400)
            with self.assertRaises(UnwrittenError):
                m.ram[0x200]
            self.assertEqual(len(m.log), 1)
            return m

        for make in (Machine, used):
            with self.subTest(make.__name__), unittest.mock.patch.object(
                lib.load(), "f2mc8_destroy", wraps=lib.load().f2mc8_destroy
            ) as destroy:
                m = make()
                gone = weakref.ref(m)
                destroy.assert_not_called()
                del m
                self.assertIsNone(gone())
                destroy.assert_called_once()

    def test_two_machines_do_not_affect_each_other(self):
        one, two = machine(store_dir(0x90, 1)), machine(store_dir(0x90, 1))
        before = everything(two)
        one.log_register(0x60)
        one.run(max_instructions=1)
        self.assertEqual(everything(two), before)


if __name__ == "__main__":
    unittest.main()
