"""Running, stopping and counting, and the points the core marks as assumed."""

import ctypes
import types
import unittest

from f2mc8emu import _library as lib
from f2mc8emu.testing import Cpu, CpuStopped, run_code

NOP, SETI, CLRI, RETI, INCW_A, DIVU, UNDEFINED = 0x00, 0x90, 0x80, 0x30, 0xC0, 0x11, 0x44
DAA, DAS, PUSHW_A, CMPW, MOVW_A_PS, MOVW_PS_A = 0x84, 0x94, 0x40, 0x13, 0x70, 0x71


class Machine:
    """The C functions on one bare processor."""

    def __init__(self, code=b"", pc=0x9000, **regs):
        self.library = lib.load()
        self.handle = ctypes.c_void_p()
        self.library.f2mc8_create(b"cpu", 1, ctypes.byref(self.handle))
        self.poke(pc, bytes(code))
        self.set(**{"pc": pc, "sp": 0x400, "il": 3, **regs})

    def close(self):
        self.library.f2mc8_destroy(self.handle)

    def poke(self, addr, data):
        self.library.f2mc8_poke(self.handle, addr, data, len(data))

    def peek(self, addr, size=1):
        data = ctypes.create_string_buffer(size)
        self.library.f2mc8_peek(self.handle, addr, data, size)
        return data.raw

    def info(self, addr, size=1):
        data = ctypes.create_string_buffer(size)
        self.library.f2mc8_mem_info(self.handle, addr, data, size)
        return data.raw

    @property
    def regs(self):
        regs = lib.Regs()
        self.library.f2mc8_get_regs(self.handle, regs)
        return regs

    @property
    def counts(self):
        counts = lib.Counts()
        self.library.f2mc8_get_counts(self.handle, counts)
        return counts

    def set(self, **values):
        regs = self.regs
        for name, value in values.items():
            setattr(regs, name, value)
        self.library.f2mc8_set_regs(self.handle, regs)

    def irq(self, **levels):
        """irq(r4=1): request 4 is present, at level 1."""
        numbers = {int(name[1:]): level for name, level in levels.items()}
        table = (ctypes.c_uint8 * 24)(*(numbers.get(n, 3) for n in range(24)))
        self.library.f2mc8_set_irq(self.handle, sum(1 << n for n in numbers), table)

    def run(self, *, cycles=0, instructions=0, pc=None, sp=None):
        flags = (lib.RUN_STOP_PC if pc is not None else 0) | (
            lib.RUN_STOP_SP if sp is not None else 0
        )
        args = lib.RunArgs(
            flags=flags,
            max_cycles=cycles,
            max_instructions=instructions,
            stop_pc=pc or 0,
            stop_sp=sp or 0,
        )
        stop = lib.Stop()
        self.library.f2mc8_run(self.handle, args, stop)
        return stop

    def step(self):
        info, stop = lib.StepInfo(), lib.Stop()
        self.library.f2mc8_step(self.handle, lib.DO_NEXT, 0, info, stop)
        return info, stop

    def policy(self, reason, policy):
        self.library.f2mc8_set_policy(self.handle, reason, policy)

    def count_of(self, function, number):
        count = ctypes.c_uint64()
        function(self.handle, number, count)
        return count.value

    def notes(self, reason):
        return self.count_of(self.library.f2mc8_note_count, reason)

    def assumed(self, number):
        return self.count_of(self.library.f2mc8_assumed_count, number)


class MachineTest(unittest.TestCase):
    def machine(self, *args, **regs):
        machine = Machine(*args, **regs)
        self.addCleanup(machine.close)
        return machine


class RunTest(MachineTest):
    def test_limits_count_from_the_call(self):
        m = self.machine([DIVU] * 10, a=1)
        for _ in range(2):
            before = m.counts.cycles
            stop = m.run(cycles=18)
            self.assertEqual(stop.reason, lib.STOP_CYCLES)
            # Reached is equal or above; the step under way is finished.
            self.assertEqual(stop.cycles - before, 34)
        stop = m.run(instructions=3)
        self.assertEqual((stop.reason, stop.pc), (lib.STOP_INSTRUCTIONS, 0x9007))
        self.assertEqual(m.counts.instructions, 7)

    def test_the_cycle_limit_comes_first(self):
        m = self.machine([NOP] * 4)
        self.assertEqual(m.run(cycles=2, instructions=2).reason, lib.STOP_CYCLES)

    def test_a_limit_comes_before_trouble_and_before_pc(self):
        m = self.machine([NOP, UNDEFINED])
        self.assertEqual(m.run(instructions=1, pc=0x9001).reason, lib.STOP_INSTRUCTIONS)
        self.assertEqual(m.run(instructions=1).reason, lib.STOP_UNDEFINED_OPCODE)

    def test_running_on_from_a_breakpoint(self):
        m = self.machine([0xFE, 0xFE])  # BGE to itself
        self.assertEqual(m.run(cycles=100, pc=0x9000).reason, lib.STOP_PC)
        self.assertEqual(m.counts.instructions, 1)
        self.assertEqual(m.run(cycles=100, pc=0x9000).reason, lib.STOP_PC)
        self.assertEqual(m.counts.instructions, 2)

    def test_a_breakpoint_with_a_stack_pointer(self):
        m = self.machine([PUSHW_A, 0xFE, 0xFD])  # push for ever
        stop = m.run(cycles=1000, pc=0x9000, sp=0x3F8)
        self.assertEqual((stop.reason, m.regs.sp), (lib.STOP_PC, 0x3F8))

    def test_an_interrupt_is_entered_before_a_breakpoint_stops(self):
        m = self.machine([SETI, NOP])
        m.poke(0xFFFA, b"\xa0\x00")
        m.irq(r0=2)
        stop = m.run(instructions=2, pc=0x9001)
        self.assertEqual((stop.reason, m.counts.interrupts), (lib.STOP_INSTRUCTIONS, 1))
        self.assertEqual(m.peek(0x3FE, 2), b"\x90\x01")

    def test_a_breakpoint_is_passed_only_where_the_run_starts(self):
        m = self.machine([NOP, NOP])
        self.assertEqual(m.run(instructions=1, pc=0x9000).reason, lib.STOP_INSTRUCTIONS)
        # An interrupt entry is a step like any other: its routine starts at a breakpoint.
        m.poke(0xFFFA, b"\xa0\x00")
        m.set(i=1)
        m.irq(r0=2)
        stop = m.run(cycles=100, pc=0xA000)
        self.assertEqual((stop.reason, stop.pc), (lib.STOP_PC, 0xA000))
        counts = m.counts
        self.assertEqual((counts.instructions, counts.interrupts), (1, 1))

    def test_interrupt_entries_count_as_cycles_but_not_as_instructions(self):
        m = self.machine([NOP], i=1)
        m.poke(0xFFFA, b"\xa0\x00")
        m.irq(r0=0)
        stop = m.run(cycles=9)
        self.assertEqual((stop.reason, stop.pc), (lib.STOP_CYCLES, 0xA000))
        counts = m.counts
        self.assertEqual((counts.cycles, counts.instructions, counts.interrupts), (9, 0, 1))
        self.assertEqual((counts.cycles_with_extras, counts.lowest_sp), (9, 0x3FC))

    def test_extras(self):
        m = self.machine([NOP, 0x05, 0x7F, 0x05, 0x80, 0x60, 0x0F, 0x80, 0xA0, 0x10])
        extras = [m.step()[0].extras for _ in range(5)]
        self.assertEqual(extras, [1, 2, 1, 2, 3])
        counts = m.counts
        self.assertEqual(counts.cycles_with_extras - counts.cycles, sum(extras))

    def test_extras_at_the_edges_of_the_io_areas(self):
        inside, outside = (0x0000, 0x007F, 0x0F80, 0x0FFF), (0x0080, 0x0F7F, 0x1000)
        for addr in inside + outside:
            with self.subTest(f"{addr:04x}"):
                m = self.machine([0x60, addr >> 8, addr & 0xFF])
                self.assertEqual(m.step()[0].extras, 2 if addr in inside else 1)

    def test_no_time_is_kept(self):
        self.assertEqual(self.machine().counts.time_ps, 2**64 - 1)

    def test_what_ran_is_known(self):
        m = self.machine([0x04, 0x12, NOP])
        m.run(instructions=1)
        ram, written, ran = 2, 8, 16
        self.assertEqual(m.info(0x9000, 3), bytes([ram | written | ran] * 2 + [ram | written]))
        self.assertEqual(m.info(0x0078)[0] & 7, 1)


class TroubleTest(MachineTest):
    def test_undefined_opcode(self):
        m = self.machine([NOP, UNDEFINED, NOP])
        stop = m.run(cycles=100)
        self.assertEqual(
            (stop.reason, stop.pc, stop.addr, stop.opcode),
            (lib.STOP_UNDEFINED_OPCODE, 0x9001, 0x9001, 0x44),
        )
        m.policy(lib.STOP_UNDEFINED_OPCODE, lib.POLICY_NOTE)
        info, _ = m.step()
        self.assertEqual((info.kind, info.cycles, info.length), (lib.STEP_INSTRUCTION, 1, 1))
        self.assertEqual((m.regs.pc, m.notes(lib.STOP_UNDEFINED_OPCODE)), (0x9002, 1))
        self.assertEqual(m.assumed(7), 1)

    def test_divide_by_zero_is_noted_or_stops(self):
        m = self.machine([DIVU, DIVU], a=0, t=0x1234)
        info, stop = m.step()
        self.assertEqual((info.kind, info.cycles, stop.reason), (lib.STEP_INSTRUCTION, 17, 0))
        regs = m.regs
        self.assertEqual((regs.a, regs.t, regs.z), (0, 0x1234, 1))
        self.assertEqual((m.notes(lib.STOP_DIVIDE_BY_ZERO), m.assumed(6)), (1, 1))
        m.policy(lib.STOP_DIVIDE_BY_ZERO, lib.POLICY_STOP)
        for _ in range(2):
            info, stop = m.step()
            self.assertEqual((info.kind, stop.reason), (lib.STEP_STOPPED, lib.STOP_DIVIDE_BY_ZERO))
        self.assertEqual((m.notes(lib.STOP_DIVIDE_BY_ZERO), m.regs.pc), (1, 0x9001))

    def test_stack_floor(self):
        m = self.machine([PUSHW_A] * 3, a=0x1234, i=0)
        m.library.f2mc8_set_option(m.handle, lib.OPT_STACK_FLOOR, 0x3FD)
        stop = m.run(cycles=100)
        self.assertEqual((stop.reason, stop.pc, stop.addr), (lib.STOP_STACK_FLOOR, 0x9001, 0x3FC))
        self.assertEqual((stop.detail, stop.access, stop.value), (0x3FD, lib.WRITE, 0x12))
        self.assertEqual((m.regs.sp, m.counts.lowest_sp), (0x3FE, 0x3FE))
        # An interrupt entry is stopped too, and nothing of it has happened.
        m.set(i=1)
        m.irq(r3=1)
        stop = m.run(cycles=100)
        self.assertEqual((stop.reason, stop.pc, stop.addr), (lib.STOP_STACK_FLOOR, 0x9001, 0x3FC))
        self.assertEqual((m.counts.interrupts, m.regs.il), (0, 3))

    def test_code_at_0078_is_refused(self):
        m = self.machine([0x04], pc=0x0077)
        stop = m.run(cycles=100)
        self.assertEqual((stop.reason, stop.pc, stop.addr), (lib.STOP_FETCH_FORBIDDEN, 0x77, 0x78))
        self.assertEqual(stop.detail, 1)

    def test_lowest_sp_counts_pushes_only(self):
        m = self.machine([PUSHW_A, 0x50, 0xE5, 0x01, 0x00])  # push, pop, SP = 0x0100
        self.assertEqual(m.counts.lowest_sp, 0x10000)
        m.run(instructions=3)
        self.assertEqual((m.regs.sp, m.counts.lowest_sp), (0x100, 0x3FE))
        m.library.f2mc8_restart_lowest_sp(m.handle)
        self.assertEqual(m.counts.lowest_sp, 0x10000)


class ResetTest(MachineTest):
    def reset(self, m, mode):
        m.poke(0xFFFD, bytes([mode, 0xB0, 0x00]))
        info, stop = lib.StepInfo(), lib.Stop()
        m.library.f2mc8_reset(m.handle, lib.RESET_PIN, info, stop)
        return info, stop

    def test_counts_go_on(self):
        m = self.machine([PUSHW_A])
        m.run(instructions=1)
        info, stop = self.reset(m, 0)
        self.assertEqual((info.kind, info.cycles, stop.reason), (lib.STEP_RESET, 7, 0))
        counts = m.counts
        self.assertEqual((counts.cycles, counts.resets, counts.lowest_sp), (11, 1, 0x10000))
        self.assertEqual((info.extras, counts.cycles_with_extras), (0, 12))
        self.assertEqual(m.regs.pc, 0xB000)

    def test_a_wrong_mode_byte_starts_nothing(self):
        m = self.machine()
        info, stop = self.reset(m, 0x5A)
        self.assertEqual((info.kind, m.regs.pc), (lib.STEP_RESET, 0xB000))
        for stop in (stop, m.run(cycles=10), m.step()[1]):
            self.assertEqual(stop.reason, lib.STOP_NOT_STARTED)
            self.assertEqual((stop.detail, stop.value), (1, 0x5A))
        self.assertEqual(m.assumed(13), 1)
        m.set()
        self.assertEqual(m.run(cycles=10).reason, lib.STOP_CYCLES)


class InterruptTest(unittest.TestCase):
    def setUp(self):
        self.cpu = Cpu()
        self.cpu.pc, self.cpu.sp = 0x9000, 0x400

    def test_who_wins(self):
        cpu = self.cpu
        for i in (0, 1):
            for il in range(4):
                for first in range(4):
                    for second in range(4):
                        cpu.i, cpu.il = i, il
                        cpu.requests = 1 << 5 | 1 << 20
                        cpu.levels[5], cpu.levels[20] = first, second
                        eligible = [(l, n) for l, n in ((first, 5), (second, 20)) if l < il and i]
                        wanted = min(eligible)[1] if eligible else None
                        self.assertEqual(cpu.due().request, wanted, (i, il, first, second))

    def test_every_vector(self):
        cpu = self.cpu
        for request in range(24):
            address = 0xFFFA - 2 * request
            cpu.mem[address : address + 2] = bytes([0xA0, request])
            step = cpu.enter_interrupt(request)
            self.assertEqual((step.request, cpu.pc), (request, 0xA000 | request))

    def test_there_and_back(self):
        cpu = self.cpu
        cpu.mem[0xFFF8:0xFFFA] = b"\xa0\x00"
        cpu.mem[0xA000] = RETI
        start = dict(rp=21, dp=5, h=1, i=1, il=2, n=1, z=0, v=1, c=1, pc=0x9234, sp=0x300)
        for name, value in start.items():
            setattr(cpu, name, value)
        cpu.requests, cpu.levels[1] = 1 << 1, 0
        self.assertEqual(cpu.step().kind, "interrupt")
        self.assertEqual((cpu.il, cpu.i, cpu.sp), (0, 1, 0x2FC))
        cpu.requests = 0
        cpu.step()
        self.assertEqual({name: getattr(cpu, name) for name in start}, start)


class AssumedTest(unittest.TestCase):
    """The core marks a point when it relies on it, and only then."""

    def setUp(self):
        self.cpu = Cpu()
        self.cpu.sp = 0x400
        self.cpu.pc = 0x9000

    def last(self, *code, **regs):
        """Run the code and return what its last instruction assumed."""
        cpu = self.cpu
        cpu.forget()
        cpu.mem[0x9000 : 0x9000 + len(code)] = bytes(code)
        for name, value in {"pc": 0x9000, **regs}.items():
            setattr(cpu, name, value)
        cpu.forget()
        while cpu.pc != 0x9000 + len(code):
            step = cpu.step_instruction()
        return step.assumed

    def test_h(self):
        add, word_add, load, adjust = (0x24, 0x11), 0x23, (0x04, 0x11), DAA
        self.assertEqual(self.last(*add, adjust), ())
        # Adjusting keeps H, which the documents show for DAA with H = 0 and DAS with H = 1.
        for code, shown in ((DAA, 0), (DAS, 1)):
            for h in (0, 1):
                assumed = self.last(code, MOVW_A_PS, h=h, a=0x22, c=0)
                self.assertEqual(assumed, () if h == shown else (1,), (code, h))
                self.assertEqual(self.cpu.h, h)
        self.assertEqual(self.last(*add, *load, adjust), (1,))
        self.assertEqual(self.last(*add, NOP, MOVW_A_PS), (1,))
        self.assertEqual(self.last(word_add, MOVW_A_PS), (2,))
        self.assertEqual(self.last(MOVW_A_PS), ())

    def test_store_ahead(self):
        store = 0x47  # MOV @EP,A
        for distance, wanted in ((-1, ()), (0, ()), (1, (4,)), (2, (4,)), (3, ())):
            self.assertEqual(self.last(store, ep=0x9000 + distance), wanted, distance)
        self.assertEqual(self.last(PUSHW_A, sp=0x9004), (4,))
        self.assertEqual(self.last(PUSHW_A, sp=0x9005), ())

    def test_adjust_outside_the_table(self):
        self.assertEqual(self.last(DAA, a=0x93, h=1, c=0), ())
        self.assertEqual(self.last(DAA, a=0x94, h=1, c=0), (5,))
        self.assertEqual(self.last(DAA, a=0x2F, h=0, c=1), ())
        self.assertEqual(self.last(DAA, a=0x30, h=0, c=1), (5,))
        self.assertEqual(self.last(DAA, a=0x33, h=1, c=1), ())
        self.assertEqual(self.last(DAA, a=0x40, h=1, c=1), (5,))

    def test_address_wrap(self):
        load = (0x06, 0x01)  # MOV A,@IX+1
        self.assertEqual(self.last(*load, ix=0xFFFE), ())
        self.assertEqual(self.last(*load, ix=0xFFFF), (8,))
        self.assertEqual(self.last(0x06, 0xFF, ix=0x0000), (8,))
        self.assertEqual(self.last(0xC7, ep=0xFFFF), (8,))
        self.assertEqual(self.last(PUSHW_A, sp=0x0001), (8,))

    def test_stack_over_0078(self):
        cpu = self.cpu
        for sp, wanted in ((0x78, ()), (0x79, (9,)), (0x7B, (9,)), (0x7C, ())):
            cpu.forget()
            cpu.sp, cpu.rp, cpu.dp, cpu.pc = sp, 9, 3, 0x9ABC
            cpu.forget()
            step = cpu.enter_interrupt(0)
            self.assertEqual(step.assumed, wanted, sp)
            self.assertEqual(step.bus[-1].value, 9 << 3 | 3)

    def test_word_at_the_edge_of_a_direct_bank(self):
        self.assertEqual(self.last(0xC5, 0x7F, dp=0), ())
        self.assertEqual(self.last(0xC5, 0x7F, dp=1), (10,))
        self.assertEqual(self.last(0xD5, 0xFF, dp=0), (10,))
        self.assertEqual(self.last(0xC5, 0xFE, dp=7), ())

    def test_a_new_bank_in_the_next_instruction(self):
        read_r0, read_80, read_7f, to_psh = 0x08, (0x05, 0x80), (0x05, 0x7F), (0x45, 0x78)
        for change in ((MOVW_PS_A,), to_psh):
            # In A both the byte for 0078 and the high byte of PS ask for RP = 1 or DP = 1.
            with self.subTest(change=change):
                self.assertEqual(self.last(*change, read_r0, a=0x0808, rp=0, dp=0), (15,))
                self.assertEqual(self.last(*change, *read_80, a=0x0808, rp=0, dp=0), ())
                self.assertEqual(self.last(*change, read_r0, a=0x0101, rp=0, dp=0), ())
                self.assertEqual(self.last(*change, *read_80, a=0x0101, rp=0, dp=0), (15,))
                self.assertEqual(self.last(*change, *read_7f, a=0x0101, rp=0, dp=0), ())
                self.assertEqual(self.last(*change, NOP, read_r0, a=0x0808, rp=0, dp=0), ())
                self.assertEqual(self.last(*change, read_r0, a=0x0808, rp=1, dp=0), ())
                # An interrupt entry in between ends the doubt.
                for next_code, a in (((read_r0,), 0x0808), (read_80, 0x0101)):
                    self.last(*change, a=a, rp=0, dp=0)
                    self.cpu.mem[0xFFFA:0xFFFC] = b"\xa0\x00"
                    self.cpu.mem[0xA000 : 0xA000 + len(next_code)] = bytes(next_code)
                    self.cpu.enter_interrupt(0)
                    self.assertEqual(self.cpu.step_instruction().assumed, ())
        # Going on after an interrupt is what the saved PS is for.
        cpu = self.cpu
        cpu.mem[0x300:0x304] = b"\x09\x30\x90\x00"
        cpu.mem[0x9000], cpu.mem[0x9100] = read_r0, RETI
        cpu.pc, cpu.sp, cpu.rp, cpu.dp = 0x9100, 0x300, 0, 0
        cpu.step()
        self.assertEqual((cpu.step().assumed, cpu.rp, cpu.dp), ((), 1, 1))

    def test_a_vector_is_read_before_the_stack_is_written(self):
        cpu = self.cpu
        cpu.mem[0xFFFA:0xFFFC] = b"\xa0\x12"
        cpu.sp = 0xFFFC
        cpu.enter_interrupt(0)
        self.assertEqual((cpu.pc, bytes(cpu.mem[0xFFFA:0xFFFC])), (0xA012, b"\x90\x00"))
        cpu.mem[0xFFC0:0xFFC2] = b"\xa0\x12"
        self.last(NOP)
        cpu.mem[0x9000], cpu.pc, cpu.sp = 0xE8, 0x9000, 0xFFC2
        cpu.step()
        self.assertEqual((cpu.pc, bytes(cpu.mem[0xFFC0:0xFFC2])), (0xA012, b"\x90\x01"))

    def test_cycles_in_dispute(self):
        self.assertEqual(self.last(CMPW), (11,))
        self.assertEqual(self.last(0xF5), (11,))

    def test_acceptance_after_a_change(self):
        cpu = self.cpu
        cpu.mem[0x9000:0x9003] = bytes([SETI, CLRI, NOP])
        cpu.il, cpu.requests, cpu.levels[0] = 3, 1, 1
        cpu.forget()
        self.assertEqual(cpu.step().assumed, ())
        step = cpu.step()
        self.assertEqual((step.kind, step.assumed), ("interrupt", (3,)))
        # Half steps don't decide, so they don't assume either.
        cpu.pc, cpu.i, cpu.il = 0x9000, 0, 3
        cpu.forget()
        cpu.step_instruction()
        self.assertNotIn(3, cpu.step_instruction().assumed)
        self.assertEqual(cpu.step().assumed, (3,))

    def test_an_entry_and_reti_carry_the_doubt_about_h(self):
        cpu = self.cpu
        cpu.i, cpu.il, cpu.levels[0] = 1, 3, 1
        cpu.forget()
        cpu.mem[0x9000:0x9002] = bytes([0xC8, DAA])  # INC R0
        self.assertEqual(cpu.step_instruction().assumed, ())
        cpu.requests = 1
        cpu.mem[0xFFFA:0xFFFC] = b"\xA0\x00"
        cpu.mem[0xA000] = RETI
        self.assertEqual((cpu.step().kind, cpu.pc), ("interrupt", 0xA000))
        cpu.requests = 0
        self.assertEqual(cpu.step().assumed, ())
        self.assertEqual((cpu.pc, cpu.step().assumed), (0x9001, (2,)))

    def test_acceptance_right_after_an_entry(self):
        cpu = self.cpu
        cpu.i, cpu.il, cpu.requests = 1, 3, 1
        cpu.levels[0], cpu.levels[1] = 2, 1
        self.assertEqual(cpu.step().assumed, ())
        cpu.requests = 2
        step = cpu.step()
        self.assertEqual((step.request, step.assumed), (1, (12,)))


class CpuTest(unittest.TestCase):
    def test_two_do_not_affect_each_other(self):
        one, two = Cpu(), Cpu()
        run_code(one, bytes([INCW_A, PUSHW_A]), a=5, sp=0x200)
        self.assertEqual((two.a, two.pc, bytes(two.mem)), (0, 0, bytes(0x10000)))

    def test_memory_outlives_the_object(self):
        cpu = Cpu()
        memory = cpu.mem
        del cpu
        memory[5] = 7
        self.assertEqual(memory[5], 7)

    def test_values_out_of_range_are_refused(self):
        cpu = Cpu()
        for name, value in (("a", 0x10000), ("rp", 32), ("c", 2), ("pc", -1)):
            with self.subTest(name), self.assertRaises(ValueError):
                setattr(cpu, name, value)

    def test_requests_and_levels_out_of_range_are_refused(self):
        cpu = Cpu()
        for requests in (1 << 24, 1 << 32, -1):
            cpu.requests = requests
            with self.subTest(requests=requests), self.assertRaises(ValueError):
                cpu.due()
        cpu.requests = 0
        for levels in ([4] + [3] * 23, [256] + [3] * 23, [-1] + [3] * 23, [3] * 23, [3] * 25):
            cpu.levels = levels
            with self.subTest(levels=levels), self.assertRaises(ValueError):
                cpu.step()
        cpu.levels = [3] * 24
        for request in (24, 1 << 32, -1):
            with self.subTest(request=request), self.assertRaises(ValueError):
                cpu.enter_interrupt(request)
        self.assertEqual(cpu.step().kind, "instruction")

    def test_run_code_ends(self):
        with self.assertRaisesRegex(CpuStopped, "undefined opcode at PC 9001"):
            run_code(Cpu(), bytes([NOP, UNDEFINED, NOP]))
        with self.assertRaisesRegex(CpuStopped, "hasn't got to its end"):
            run_code(Cpu(), bytes([0x21, 0x90, 0x00]))  # JMP to itself

    def test_a_stop_without_a_step_raises(self):
        cpu = Cpu()
        cpu.pc = 0x0078
        with self.assertRaisesRegex(CpuStopped, "fetch-forbidden at PC 0078"):
            cpu.step()

    def test_it_runs_after_a_reset_without_a_valid_mode(self):
        cpu = Cpu()
        cpu.mem[0xFFFD:0x10000] = b"\x01\x90\x00"
        self.assertEqual(cpu.reset().kind, "reset")
        self.assertEqual(cpu.step().kind, "instruction")


class BindingTest(unittest.TestCase):
    def test_another_layout_is_refused(self):
        real = lib.load()
        fake = types.SimpleNamespace(f2mc8_api=lambda: lib.API, f2mc8_sizeof=real.f2mc8_sizeof)
        lib.check_layout(fake)
        fake.f2mc8_api = lambda: lib.API + 1
        with self.assertRaisesRegex(lib.LibraryError, "interface 2"):
            lib.check_layout(fake)
        fake.f2mc8_api = lambda: lib.API
        fake.f2mc8_sizeof = lambda which: real.f2mc8_sizeof(which) + 8 * (which == 4)
        with self.assertRaisesRegex(lib.LibraryError, "Stop"):
            lib.check_layout(fake)

    def test_a_refused_call_raises(self):
        with self.assertRaisesRegex(lib.LibraryError, "f2mc8_create: bad argument"):
            lib.load().f2mc8_create(b"z80", 0, ctypes.byref(ctypes.c_void_p()))


if __name__ == "__main__":
    unittest.main()
