"""Plants one fault at a time in a copy of the C library and says what catches it.

    python3 -m tests.faults                 all of them
    python3 -m tests.faults --part 1/2      one of 2 equal parts, on its own
    python3 -m tests.faults --only 7        one of them, with what it was caught by
    python3 -m tests.faults --only 7,20-31,src/pins.c   some, by number or by file

With make: make -j2 ONLY=src/pins.c faults. Only the tests that the chosen faults need are run.

A fault in the processor must be caught by the instruction cases in tests/cases or by
the comparison with the second model (tests/compare.py). Both run on a processor
alone, a step at a time, so they can't see the chip around it or f2mc8_run: a fault
there must be caught by the other tests. The rules for blocks and the pin table are the
matter of tests/test_blocks.c, which sees the inside of the library and is built with it.
"""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

from tests.compare import part_of

ROOT = Path(__file__).resolve().parent.parent
CPU, MACHINE, ACCESS, HEADER = "src/cpu.c", "src/machine.c", "src/access.c", "src/machine.h"
CHIP, ISA = "src/chips/mb95630h.c", "isa/f2mc8fx.toml"
TEST_BLOCK = "src/blocks/test.c"
CLOCK, SCHED, PORT = "src/clock.c", "src/sched.c", "src/blocks/port.c"
LEVELS = "src/blocks/interrupts.c"
PINS, SNAPSHOT = "src/pins.c", "src/snapshot.c"
CLOCKS, RESETS, NVR = "src/blocks/clock.c", "src/blocks/reset.c", "src/blocks/nvr.c"
TBT, WDT = "src/blocks/tbt.c", "src/blocks/wdt.c"
CTIMER = "src/blocks/ctimer.c"
UARTSIO = "src/blocks/uartsio.c"
FLASH = "src/blocks/flash.c"

METHODS = {
    "pair tests": ["-m", "unittest", "-f", "tests.test_pair"],
    "cases": ["-m", "unittest", "tests.test_instruction_cases.InstructionCasesTest.test_cases"],
    "comparison": ["-m", "tests.compare", "--steps", "200000"],
    "other tests": ["-m", "unittest", "-f", "tests.test_machine", "tests.test_running",
                    "tests.test_time", "tests.test_pins", "tests.test_snapshots",
                    "tests.test_bench", "tests.test_ports", "tests.test_devices",
                    "tests.test_ports_from_the_manual",
                    "tests.test_keypad", "tests.test_clock", "tests.test_clock_from_the_manual",
                    "tests.test_clocks_and_pins", "tests.test_sysc"],
    "timer tests": ["-m", "unittest", "-f", "tests.test_ctimer",
                    "tests.test_ctimer_from_the_manual", "tests.test_timers_and_pins"],
    "LIN-UART tests": ["-m", "unittest", "-f", "tests.test_linuart",
                       "tests.test_linuart_from_the_manual", "tests.test_two_uarts",
                       "tests.test_serial_and_uarts", "tests.test_terminal"],
    "UART tests": ["-m", "unittest", "-f", "tests.test_uartsio",
                   "tests.test_uartsio_from_the_manual", "tests.test_timers_and_uart",
                   "tests.test_serial_and_uarts", "tests.test_terminal"],
    "flash tests": ["-m", "unittest", "-f", "tests.test_flash", "tests.test_sweep",
                    "tests.test_flash_from_the_manual", "tests.test_strict"],
}
C_TESTS = {"C tests": ("test_blocks", "test_interface")}
PROCESSOR = ("cases", "comparison")
AROUND = ("other tests",)
INSIDE = ("C tests",)
TIMERS = ("timer tests",)
UART = ("UART tests",)
IN_FLASH = ("flash tests",)
LIN_UART = ("LIN-UART tests",)

# The tests most likely to catch a fault in a file, or the quickest of them. Each runs alone
# before the method as a whole does. This only saves time: a file or a test that isn't here
# loses nothing.
CLOCK_TESTS = ("tests.test_clock_from_the_manual", "tests.test_clock")
FIRST = {
    CPU: ("tests.test_running", "tests.test_time", "tests.test_pins", "tests.test_bench",
          "tests.test_devices"),
    MACHINE: ("tests.test_running", "tests.test_time"),
    HEADER: ("tests.test_time",),
    ACCESS: ("tests.test_time",),
    CLOCK: ("tests.test_time", *CLOCK_TESTS),
    SCHED: ("tests.test_time", "tests.test_pins"),
    LEVELS: ("tests.test_time",),
    TEST_BLOCK: ("tests.test_pins",),
    PORT: ("tests.test_ports_from_the_manual", "tests.test_ports"),
    PINS: ("tests.test_pins", "tests.test_ports"),
    SNAPSHOT: ("tests.test_snapshots",),
    CLOCKS: CLOCK_TESTS,
    RESETS: CLOCK_TESTS,
    NVR: CLOCK_TESTS,
    TBT: CLOCK_TESTS,
    WDT: CLOCK_TESTS,
}

# Every other module of tests is in METHODS: one that is in neither stops the run.
LEFT_OUT = {
    "tests.test_arithmetic": "the processor, which has methods of its own",
    "tests.test_asm": "the assembler, which is in Python",
    "tests.test_case_format": "the format of the cases",
    "tests.test_cases": "the processor",
    "tests.test_docs": "the documentation",
    "tests.test_f2mc8dasm": "the comparison with another disassembler",
    "tests.test_faults": "this file",
    "tests.test_images": "the reading of images, which is in Python",
    "tests.test_instructions": "the processor, against the table in which faults are planted",
    "tests.test_library": "the version and which library is loaded",
    "tests.test_peer": "the scripted other side, which is in Python",
    "tests.test_report": "the report, which is in Python",
    "tests.test_second_model": "the comparison, which is a method itself",
    "tests.test_serial": "bytes as levels, which is in Python",
    "tests.test_update": "an example, and the search for cuts, which is in Python",
}


class Fault(NamedTuple):
    what: str
    file: str
    old: str  # occurs once in the file
    new: str


IN_THE_PROCESSOR = [
    # The table
    Fault("ADDC A,dir takes 4 cycles", ISA,
          '"ADDC A,dir",     "dir", 2, 3,', '"ADDC A,dir",     "dir", 2, 4,'),
    Fault("BC takes 3 cycles when it branches", ISA,
          '"BC rel",  "rel", 2, [2, 4]', '"BC rel",  "rel", 2, [2, 3]'),
    Fault("MOVW A,#d16 leaves TH alone", ISA,
          '"d16", 3, 3, "-NZ--", "A", "word"', '"d16", 3, 3, "-NZ--", "AL", "word"'),
    Fault("AND A leaves V alone", ISA, '"AND A",         "t",   1, 1, "-NZ0-"',
          '"AND A",         "t",   1, 1, "-NZ--"'),
    Fault("INC R0 changes C", ISA, '"INC R0",  "reg", 1, 3, "hNZV-"',
          '"INC R0",  "reg", 1, 3, "hNZVC"'),
    Fault("CMP A,#d8 leaves H alone", ISA, '"CMP A,#d8",     "d8",  2, 2, "hNZVC"',
          '"CMP A,#d8",     "d8",  2, 2, "-NZVC"'),
    Fault("ADDC A writes AH", ISA, '"ADDC A",         "t",   1, 1, "HNZVC", "-", "-"',
          '"ADDC A",         "t",   1, 1, "HNZVC", "-", "word"'),
    Fault("SETC clears C", ISA, '"SETC", "-", 1, 1, "----1"', '"SETC", "-", 1, 1, "----0"'),
    Fault("INCW A sets H", ISA, '"INCW A",  "-",   1, 1, "-NZ--"',
          '"INCW A",  "-",   1, 1, "hNZ--"'),
    Fault("opcode 44 is a NOP", ISA, '"-", "-", "-", "undefined"]', '"-", "-", "-", "nothing"]'),
    # Addresses and accesses
    Fault("direct banks are 256 bytes apart", CPU, "operand + 0x80 * (m->psh",
          "operand + 0x100 * (m->psh"),
    Fault("only 16 register banks", CPU, "8 * (m->psh >> PSH_RP_SHIFT)",
          "8 * (m->psh >> PSH_RP_SHIFT & 15)"),
    Fault("offset 80 counts forward", CPU, "return byte < 0x80 ?", "return byte <= 0x80 ?"),
    Fault("the read of a bit instruction isn't marked", CPU,
          "right = read_byte(m, w, where, rmw);",
          "right = read_byte(m, w, where, rmw && row->form == FORM_REG);"),
    Fault("the second byte of a direct word stays in the bank", CPU,
          "        second = offset(w, where, 1);",
          "        second = row->form != FORM_DIR ? offset(w, where, 1)\n"
          "                 : (uint16_t)((where & 0xFF80) | ((where + 1) & 0x7F));"),
    Fault("words are read low byte first in memory", CPU,
          "return (uint16_t)(high << 8 | read_byte(m, w, second, false));",
          "return (uint16_t)(high | read_byte(m, w, second, false) << 8);"),
    Fault("MOVW @A,T stores the low byte twice", CPU,
          "store(m, w, next, where, (uint8_t)(m->t >> 8));",
          "store(m, w, next, where, (uint8_t)m->t);"),
    Fault("a write to 0078 loses DP", CPU, "            m->psh = value;",
          "            m->psh = value & 0xF8;"),
    Fault("a read of 0078 gives the byte behind it", ACCESS,
          "    if (addr == PSH_ADDRESS)\n        return m->psh;",
          "    if (addr == PSH_ADDRESS)\n        return m->mem[addr];"),
    Fault("an address wrap isn't marked at FFFF", CPU, "sum < 0 || sum > 0xFFFF",
          "sum < 0 || sum > 0x10000"),
    # Arithmetic and flags
    Fault("Z looks at the low byte only", CPU, "(value == 0 ? CCR_Z : 0)",
          "((value & 0xFF) == 0 ? CCR_Z : 0)"),
    Fault("an addition forgets the carry in H", CPU, "(left & 15) + (right & 15) + carry > 15",
          "(left & 15) + (right & 15) > 15"),
    Fault("V of an addition is for operands that differ", CPU,
          "(~(left ^ right) & (left ^ value) & top)", "((left ^ right) & (left ^ value) & top)"),
    Fault("a subtraction of equals borrows", CPU, "left < right + borrow, (left",
          "left <= right + borrow, (left"),
    Fault("a subtraction forgets the borrow in H", CPU, "(left & 15) < (right & 15) + borrow",
          "(left & 15) < (right & 15)"),
    Fault("V of a subtraction compares with the right operand", CPU,
          "((left ^ right) & (left ^ value) & top)", "((left ^ right) & (right ^ value) & top)"),
    Fault("ADDCW forgets the carry", CPU, "r = add(left, right, carry, 0x8000);",
          "r = add(left, right, 0, 0x8000);"),
    Fault("DAA takes digit A as decimal", CPU, "(value & 15) > 9)", "(value & 15) > 10)"),
    Fault("DAA adds 60 to 99", CPU, "if (carry || value > 0x99)", "if (carry || value >= 0x99)"),
    Fault("DAA loses a carry", CPU, "(correction & 0x60 ? CCR_C : 0)", "(r.flags & CCR_C)"),
    Fault("DAS ignores H", CPU, "(half ? 0x06u : 0) + (carry", "(half ? 0x00u : 0) + (carry"),
    Fault("ROLC loses the carry in", CPU,
          "(old_a << 1 & 0xFF) | carry, 0x80", "old_a << 1 & 0xFF, 0x80"),
    Fault("RORC takes C from bit 1", CPU, "old_a & 0x01 ? CCR_C", "old_a & 0x02 ? CCR_C"),
    Fault("MULU multiplies by the whole of T", CPU, "(old_a & 0xFF) * (m->t & 0xFF)",
          "(old_a & 0xFF) * m->t"),
    Fault("DIVU by zero clears Z", CPU, "r.flags = old_a == 0 ? CCR_Z : 0;", "r.flags = 0;"),
    Fault("DIVU leaves the quotient's low byte as remainder", CPU, "m->t = m->t % old_a;",
          "m->t = a & 0xFF;"),
    Fault("H stays after an 8-bit addition", CPU, "    case H_PROMISED:\n    case H_COMPUTED:\n",
          "    case H_PROMISED:\n        break;\n    case H_COMPUTED:\n"),
    # Registers, bits and branches
    Fault("T takes AH as well as AL", CPU, "(m->t & 0xFF00) | (old_a & 0x00FF)",
          "(old_a & 0xFF00) | (old_a & 0x00FF)"),
    Fault("MOVW PS,A leaves RP and DP alone", CPU,
          "        m->psh = (uint8_t)(old_a >> 8);\n", ""),
    Fault("MOVW A,PS gives CCR twice", CPU, "(m->psh << 8 | m->ccr)", "(m->ccr << 8 | m->ccr)"),
    Fault("XCHW A,PC gives its own address", CPU, "        a = next;\n        pc = old_a;",
          "        a = m->pc;\n        pc = old_a;"),
    Fault("DECW EP counts up", CPU, "m->ep--;", "m->ep++;"),
    Fault("SETB reaches bits 0 to 3 only", CPU, "value | 1u << (opcode & 7)",
          "value | 1u << (opcode & 3)"),
    Fault("BBC and BBS give Z as the bit", CPU, "r.flags = set ? 0 : CCR_Z;",
          "r.flags = set ? CCR_Z : 0;"),
    Fault("BGE looks at N only", CPU, "jump = !(m->ccr & CCR_N) == !(m->ccr & CCR_V);",
          "jump = !(m->ccr & CCR_N);"),
    Fault("a branch counts from its own address", CPU,
          "pc = offset(w, next, sign_extend(constant));",
          "pc = offset(w, m->pc, sign_extend(constant));"),
    # The stack
    Fault("CALLV pushes before it reads the vector", CPU,
          "        pc = read_word(m, w, where, second);\n        push(m, w, pushed, 2);",
          "        push(m, w, pushed, 2);\n        pc = read_word(m, w, where, second);"),
    Fault("PUSHW pushes the high byte first", CPU, "        pushed[0] = (uint8_t)value;\n"
          "        pushed[1] = (uint8_t)(value >> 8);",
          "        pushed[1] = (uint8_t)value;\n        pushed[0] = (uint8_t)(value >> 8);"),
    Fault("a pop leaves SP one too low", CPU, "m->sp = offset(w, second, 1);", "m->sp = second;"),
    Fault("RETI leaves RP and DP alone", CPU, "        m->psh = (uint8_t)(ps >> 8);\n", ""),
    Fault("RETI writes RP and DP before it reads PC", CPU,
          "        pc = pop_word(m, w);\n        if ((uint16_t)(PSH_ADDRESS",
          "        m->psh = (uint8_t)(ps >> 8);\n"
          "        pc = pop_word(m, w);\n        if ((uint16_t)(PSH_ADDRESS"),
    Fault("an entry saves the RP and DP that it has just overwritten", CPU,
          "write_byte(m, w, m->sp, bytes[i]);",
          "write_byte(m, w, m->sp, i == 3 ? m->psh : bytes[i]);"),
    Fault("the lowest SP is the highest", CPU, "m->sp < m->lowest_sp", "m->sp > m->lowest_sp"),
    # Interrupts
    Fault("every vector is one word too low", CPU,
          "(0xFFFA - 2 * request)", "(0xFFF8 - 2 * request)"),
    Fault("of equal levels the highest number wins", CPU,
          "n = 0;\n\n    while (!(requests >> n & 1))\n        n++;",
          "n = REQUESTS - 1;\n\n    while (!(requests >> n & 1))\n        n--;"),
    Fault("a level equal to IL is taken", CPU,
          "level < limit; level++", "level <= limit; level++"),
    Fault("I is ignored", CPU, "if (!(ccr & CCR_I))", "if (false)"),
    Fault("the level of request 23 is never seen", CPU,
          "for (n = 0; n < REQUESTS; n++)\n        f2mc8_set_level",
          "for (n = 0; n < REQUESTS - 1; n++)\n        f2mc8_set_level"),
    Fault("an entry leaves IL alone", CPU,
          "m->ccr = (uint8_t)((m->ccr & ~CCR_IL) | m->levels[request] << CCR_IL_SHIFT);", ""),
    Fault("an entry clears I", CPU, "(m->ccr & ~CCR_IL) | m->levels",
          "(m->ccr & ~(CCR_IL | CCR_I)) | m->levels"),
    Fault("an entry stacks PS before PC", CPU,
          "(uint8_t)m->pc, (uint8_t)(m->pc >> 8), m->ccr, m->psh,",
          "m->ccr, m->psh, (uint8_t)m->pc, (uint8_t)(m->pc >> 8),"),
    Fault("an entry takes 8 cycles", CPU, "F2MC8_STEP_INTERRUPT, 9", "F2MC8_STEP_INTERRUPT, 8"),
    Fault("a request right after SETI isn't marked", CPU,
          "        assume(w, ASSUME_ACCEPT_AFTER_CHANGE);", "        (void)w;"),
    Fault("a PUSHW with only its second byte in the code just ahead isn't marked", CPU,
          "(uint16_t)(m->sp - 1 - next) < 2 || (uint16_t)(m->sp - 2 - next) < 2",
          "(uint16_t)(m->sp - 1 - next) < 2"),
    # Marks: a false one for each assumption whose marks are compared
    Fault("a request that I or IL let through before is marked", CPU,
          "|| m->levels_moved) &&\n        request_taken(m, m->levels_moved ? m->at_level_before "
          ": m->at_level, m->ccr_before) !=\n            request)",
          "|| m->levels_moved))"),
    Fault("a store three bytes ahead is marked", CPU, "(uint16_t)(addr - next) < 2",
          "(uint16_t)(addr - next) < 3"),
    Fault("DAA marks a line of its table", CPU,
          "half ? (value & 15) > 3", "half ? (value & 15) > 2"),
    Fault("a division by 0100 is marked", CPU, "    /* From here on it happens. */",
          "    if (row->op == OP_DIVIDE && (m->a & 0xFF) == 0)\n"
          "        assume(w, ASSUME_DIVIDE_BY_ZERO);"),
    Fault("the address FFFF is marked as a wrap", CPU, "sum < 0 || sum > 0xFFFF",
          "sum < 0 || sum > 0xFFFE"),
    Fault("an entry whose last byte goes to 0078 is marked", CPU,
          "(uint16_t)(sp - 1 - PSH_ADDRESS) < 3", "(uint16_t)(sp - 1 - PSH_ADDRESS) < 4"),
    Fault("a RETI whose first byte is at 0078 is marked", CPU,
          "(uint16_t)(PSH_ADDRESS - 1 - sp) < 3", "(uint16_t)(PSH_ADDRESS - sp) < 4"),
    Fault("a direct word at 7F is marked with DP = 0 too", CPU,
          "(code[1] == 0x7F && (m->psh & PSH_DP) != 0)", "code[1] == 0x7F"),
    Fault("the cycles of a byte CMP are marked", CPU, "    case OP_COMPARE:\n",
          "    case OP_COMPARE:\n        assume(w, ASSUME_ONE_CYCLE);\n"),
    Fault("the doubt after an entry never ends", CPU,
          "    m->entered = 0;\n    return true;", "    return true;"),
    Fault("a mode byte of 00 is marked", CPU,
          "        assume(w, ASSUME_MODE_BYTE);\n    }",
          "    }\n    assume(w, ASSUME_MODE_BYTE);"),
    Fault("a new DP is marked at R0 to R7", CPU, "if ((m->psh ^ m->psh_before) >> PSH_RP_SHIFT)",
          "if (m->psh != m->psh_before)"),
    Fault("the bank that RETI brings back is marked", CPU,
          "rows[w->info.opcode].op == OP_RETURN_INTERRUPT ? m->psh : psh", "psh"),
    # Reset and counts
    Fault("a reset leaves IL at 0", HEADER, "#define CCR_RESET CCR_IL", "#define CCR_RESET 0x00u"),
    Fault("a reset leaves SP alone", CPU, "m->a = m->t = m->ix = m->ep = m->sp = 0;",
          "m->a = m->t = m->ix = m->ep = 0;"),
    Fault("a reset doesn't read the mode byte first", CPU,
          "    m->mode = read_byte(m, w, MODE_ADDRESS, false);\n    m->step_pc = m->pc;\n"
          "    m->pc = read_word(m, w, 0xFFFE, 0xFFFF);",
          "    m->step_pc = m->pc;\n    m->pc = read_word(m, w, 0xFFFE, 0xFFFF);\n"
          "    m->mode = read_byte(m, w, MODE_ADDRESS, false);"),
    Fault("mode bytes 01 to FE start", CPU, "if (m->mode != 0 || is_ch", "if (m->mode == 0xFF || is_ch"),
    Fault("the I/O area ends at 1000", CPU, "addr >= 0x0F80 && addr < 0x1000",
          "addr >= 0x0F80 && addr <= 0x1000"),
    Fault("the total of cycles forgets resets and entries", CPU, "    m->cycles += cycles;",
          "    m->cycles += kind == F2MC8_STEP_INSTRUCTION ? cycles : 0;"),
]

AROUND_IT = [
    Fault("a run goes one cycle past its limit", CPU,
          "m->slept + limits.max_cycles;\n    if (limits.max_instructions",
          "m->slept + limits.max_cycles + 1;\n    if (limits.max_instructions"),
    Fault("a breakpoint ignores the stack pointer", CPU,
          "(!(limits.flags & F2MC8_RUN_STOP_SP) || m->sp == limits.stop_sp)", "true"),
    Fault("a push at the stack floor stops", CPU, "if (addr < m->stack_floor)",
          "if (addr <= m->stack_floor)"),
    Fault("the mark for H is lost", CPU, "        assume(w, m->h_doubt);", "        (void)w;"),
    Fault("PDR0 and DDR0 change places", CHIP,
          'PORT_DATA + 2 * n), \\\n    B(addr + 1, "DDR" name, 0x00, PORT, PORT_DIRECTION +',
          'PORT_DIRECTION + 2 * n), \\\n    B(addr + 1, "DDR" name, 0x00, PORT, PORT_DATA +'),
    Fault("WICR is 00 after a reset", CHIP, 'R(0x0FEF, "WICR", 0x40)', 'R(0x0FEF, "WICR", 0x00)'),
    Fault("a pin reset clears WATR", CLOCKS, "    if (cause != F2MC8_RESET_POWER_ON)\n",
          "    if (cause == F2MC8_RESET_POWER_ON)\n"),
    Fault("the MB95F636K has 2 KB of RAM", CHIP, 'MEMBER("mb95f636k", 0x048F',
          'MEMBER("mb95f636k", 0x088F'),
    Fault("P12 is driven high", CHIP, "{'1', 0xFF, 0x04, 0xFB,", "{'1', 0xFF, 0x00, 0xFB,"),
    Fault("reading a pin gives the data bit", PORT, "    if (rmw)  ", "    if (rmw || s != NULL)  "),
    Fault("a program can write flash like RAM", MACHINE, "F2MC8_MEM_FLASH | MAY_READ, size",
          "F2MC8_MEM_FLASH | MAY_READ | MAY_WRITE, size"),
    Fault("log entries are stamped with extras in both counts", ACCESS,
          "entry->cycles = m->cycles;", "entry->cycles = m->cycles_with_extras;"),
    # Time
    Fault("the remainder of the time is dropped", HEADER, "m->rest %= m->parts;", "m->rest = 0;"),
    Fault("the time of a past cycle is rounded up", CLOCK,
          "(back * part - m->rest + m->parts - 1) / m->parts",
          "(back * part - m->rest) / m->parts"),
    Fault("extras never drive time", CPU, "m->time_with_extras ? w->info.extras : 0", "0"),
    Fault("a power-on waits for the main oscillator only", CLOCK,
          "F2MC8_RESET_POWER_ON || !m->sub_cr_on", "F2MC8_RESET_PIN || !m->sub_cr_on"),
    Fault("the prescaler is a cycle early", CLOCK, "return tick >> clock;",
          "return (tick + 1) >> clock;"),
    Fault("a second reset keeps what was left of a picosecond", CLOCK,
          "    m->rest = 0;\n    m->ticks", "    m->ticks"),
    Fault("a second reset doesn't start the prescaler again", CLOCK, "    m->ticks = 0;\n", ""),
    # Events
    Fault("at one time the last slot goes first", SCHED, "m->due[n] < m->next_due",
          "m->due[n] <= m->next_due && m->due[n] != NEVER"),
    Fault("an event acts at the end of the instruction", HEADER,
          "return m->event_ps != NEVER ? m->event_ps : m->time_ps;", "return m->time_ps;"),
    Fault("an instruction's writes come before the events inside it", CPU,
          "        f2mc8_deliver(m, w, m->time_ps - 1);", "        (void)w;"),
    Fault("a reset inside an instruction doesn't forestall its writes", CPU,
          "    if (m->reset_asked != NO_RESET)\n        w->late = 0;\n", ""),
    Fault("events after a reset in the same step still happen", SCHED,
          "m->next_due <= until_ps && m->reset_asked == NO_RESET &&",
          "m->next_due <= until_ps &&"),
    Fault("a bit instruction brings back what an event has changed", CPU,
          "    if (row->data == DATA_MODIFY)\n        access->value",
          "    if (row == NULL)\n        access->value"),
    Fault("the second write of a word is judged without the first, unless that is 0", ACCESS,
          "if (use_of(m, reg) != use)", "if (use_of(m, reg) != use || access->value != 0)"),
    Fault("a write on trial books an event", SCHED,
          "    if (m->rehearsal)\n        return;\n    take_back(m, n);", "    take_back(m, n);"),
    Fault("a write on trial takes an event back", SCHED,
          "    if (m->rehearsal)\n        return;\n    take_back(m, SLOTS",
          "    take_back(m, SLOTS"),
    Fault("a write on trial lowers a request", SCHED, "if (m->rehearsal || up ==", "if (up =="),
    Fault("a write on trial asks for a reset", SCHED,
          "    if (m->rehearsal)\n        return;\n    m->reset_asked", "    m->reset_asked"),
    Fault("a write on trial puts the processor to sleep", CLOCK,
          "    if (m->rehearsal)\n        return;\n    if (m->asleep ||", "    if (m->asleep ||"),
    Fault("a write on trial moves a pin", PINS,
          "    if (m->rehearsal)\n        return;\n    m->pins.port_low[port] = low;",
          "    m->pins.port_low[port] = low;"),
    Fault("a reset asked for by a write forestalls the next one of the step", CPU,
          "for (i = 0; w->late != 0; i++)",
          "for (i = 0; w->late != 0 && m->reset_asked == NO_RESET; i++)"),
    Fault("an event in an instruction that only writes to its block isn't marked", CPU,
          "            w->touched |= 1u << m->chip->registers[SLOT(addr)].use;",
          "            (void)w;"),
    Fault("an event in an instruction that uses its block isn't marked", SCHED,
          "(m->reached & w->touched) != 0", "false"),
    Fault("taking an event back when it is due isn't marked", SCHED, "m->overtaken = true;",
          "m->overtaken = false;"),
    # Pins
    Fault("a resistor beats a driver", PINS, "if (low || high)",
          "if ((low || high) && up == down)"),
    Fault("a pin driven both ways is low", PINS, "low && high ? F2MC8_CONFLICT",
          "low && high ? 0u"),
    Fault("a floating pin is high", PINS, "return !up == !down ? F2MC8_FLOATING",
          "return !up == !down ? F2MC8_HIGH"),
    Fault("two opposite resistors give a high level", PINS, "return !up == !down ?",
          "return !up && !down ?"),
    Fault("the chip's own pull-up has no effect", PINS, "up |= (p->pull_up[port] |", "up |= ("),
    Fault("a resistor on the board has no effect downwards", PINS,
          "down |= p->board_down[port] & bit;", ""),
    Fault("only the first pin of a wire counts", PINS,
          "        at = p->wired[at];\n    } while (at != pin);\n    if (low",
          "        at = pin;\n    } while (at != pin);\n    if (low"),
    Fault("an open drain drives high when a block has the pin", PINS,
          "                                   ~m->chip->ports[n].open_drain);",
          "                                   ~(m->chip->ports[n].open_drain & ~claimed));"),
    Fault("the port drives a pin that a block has claimed", PINS,
          "(uint8_t)((p->port_low[n] & ~claimed)", "(uint8_t)((p->port_low[n])"),
    Fault("two claims go unnoticed", PINS, "        p->doubled |= MARK(pin);", "        (void)p;"),
    Fault("a claim that is given back still counts", PINS,
          "(uint16_t)(on ? others | bit : others);\n    p->lows",
          "(uint16_t)(others | bit);\n    p->lows"),
    Fault("a reset leaves the pull-ups on", PINS, "        f2mc8_pull_up(m, n, 0);\n", ""),
    Fault("a reset leaves the listeners", PINS,
          "    memset(p->listeners, 0, sizeof p->listeners);\n", ""),
    Fault("a conflict inside an instruction goes unnoticed", PINS,
          "    } else if (p->clashed_since[pin] == f2mc8_now(m)) {",
          "    } else if (level != F2MC8_CONFLICT) {"),
    Fault("a conflict that is over is told for ever", PINS,
          "            p->clashed &= ~MARK(pin);\n", "            (void)p;\n"),
    Fault("a conflict is told once, however long it lasts", PINS,
          "if (p->level[pin] == F2MC8_CONFLICT)\n", "if (p->level[pin] > F2MC8_CONFLICT)\n"),
    Fault("a block that samples a floating pin isn't stopped", PINS,
          "m->pins.floated |= MARK(pin);", "m->pins.floated |= 0;"),
    Fault("a floating pin that a register shows isn't noticed", PINS,
          "if ((undecided & pins) == 0 ||", "if (w != NULL ||"),
    Fault("a floating pin always reads the same", PINS, "f2mc8_next_random(&x) >> 63",
          "f2mc8_next_random(&x) >> 63 >> 1"),
    Fault("a block hears of a change by the instruction's end", PINS,
          "use->block->pin(m, use, role, level, f2mc8_now(m));",
          "{ uint64_t t = m->event_ps; m->event_ps = NEVER;"
          " use->block->pin(m, use, role, level, m->time_ps); m->event_ps = t; }"),
    Fault("a block that a pin has reached isn't marked", PINS, "            m->reached |= 1u << n;",
          "            m->reached |= 0;"),
    Fault("a pin that moves while a register shows it isn't marked", SCHED,
          "(m->pins.moved & w->sampled) != 0", "false"),
    Fault("the board's changes for one time are made in reverse", PINS,
          "place[-1].due_ps > change->due_ps", "place[-1].due_ps >= change->due_ps"),
    Fault("at one time a block's event comes before the board", SCHED,
          "        if (m->due[n] < m->next_due) {",
          "        if (m->due[n] < m->next_due ||"
          " (m->next_slot == BOARD && m->due[n] == m->next_due && m->due[n] != NEVER)) {"),
    Fault("the board's queue loses a change when it is moved up", PINS, "        p->queue_first = 0;",
          "        p->queue_first = 0;\n        p->queue_count--;"),
    Fault("a watched pin doesn't end a run", PINS, "p->moved_first = (uint8_t)pin;",
          "p->moved_first = NO_PIN;"),
    Fault("a recorded pin ends a run as well", PINS,
          "if (is_set(p->watched, pin) && p->moved_first == NO_PIN)",
          "if (p->moved_first == NO_PIN)"),
    # Snapshots
    Fault("a damaged snapshot is taken", SNAPSHOT,
          "header.checksum != checksum_of(header, machine)", "false"),
    Fault("a restored machine keeps what its blocks have in them", SNAPSHOT,
          "memcpy(m, machine, sizeof *m);", "memcpy(m, machine, offsetof(f2mc8, arena));"),
    Fault("a restored machine forgets what the board is going to do", SNAPSHOT,
          "    m->chip = chip;", "    m->chip = chip;\n    m->pins.queue_first += 8;"),
    # The bench
    Fault("an access on the bench takes no time", CPU,
          "finish(m, &w, F2MC8_STEP_INSTRUCTION, cycles);\n            m->instant",
          "finish(m, &w, F2MC8_STEP_INSTRUCTION, 0);\n            m->instant"),
    Fault("an access on the bench isn't judged", CPU,
          "                      : may_write(m, &w, access->addr, access->value);",
          "                      : true;"),
    Fault("a bench reads like an ordinary instruction only", CPU,
          "access->value = read_byte(m, &w, access->addr, access->rmw);",
          "access->value = read_byte(m, &w, access->addr, false);"),
    Fault("a conflict keeps the access away that would end it", CPU,
          "if (!is_held_up(m, &w, PASSED_OVER))", "if (!is_held_up(m, &w, TOLD))"),
    Fault("idling passes a cycle too many", CPU,
          "last_cycle - m->cycles - m->slept);\n        settle(m, &w);\n        reset_if",
          "last_cycle - m->cycles - m->slept + 1);\n        settle(m, &w);\n        reset_if"),
    # Requests
    Fault("taking a request clears it", CPU, "    m->interrupts++;",
          "    m->interrupts++;\n    m->requests &= ~(1u << request);"),
    Fault("one line lowers a request that two hold", SCHED, "if (m->holding[request] != 0)",
          "if (up)"),
    Fault("requests are urgent after a reset", LEVELS, "f2mc8_state(m, u), reg, 0xFF)",
          "f2mc8_state(m, u), reg, 0x00)"),
    Fault("the levels in a register are in reverse", LEVELS, "value >> 2 * i & 3",
          "value >> (6 - 2 * i) & 3"),
    Fault("a request that a new level lets through isn't marked", CPU,
          "(CCR_I | CCR_IL)) || m->levels_moved) &&", "(CCR_I | CCR_IL))) &&"),
    Fault("a request of level 3 ends a sleep", HEADER, "m->requests & ~m->at_level[3]",
          "m->requests"),
    Fault("the old levels still count after an interrupt entry", CPU,
          "    m->levels_moved = false;\n    m->interrupts++;", "    m->interrupts++;"),
    Fault("a step that stops forgets that a level is new", CPU,
          "        m->levels_moved = levels_moved;",
          "        m->levels_moved = levels_moved && w == NULL;"),
    # Sleep
    Fault("all sleeps of a run count as one", CLOCK, "    m->asleep_since = f2mc8_now(m);\n", ""),
    Fault("functions of at let a program sleep for ever", CPU,
          "(limits.until_ps == NEVER || (limits.flags & F2MC8_RUN_PAUSES))",
          "limits.until_ps == NEVER"),
    # The doubt about H that goes through an interrupt
    Fault("an entry is taken for a use of H", CPU,
          "m->h_doubt != 0 && !f2mc8_stack_doubt(m, (uint16_t)(m->sp + 1), m->h_doubt)",
          "m->h_doubt != 0"),
    Fault("RETI forgets the doubt about H", CPU, "m->h_doubt = doubt_back;", "m->h_doubt = 0;"),
    Fault("a routine that reads the stacked H isn't marked", CPU,
          "        assume(w, f2mc8_doubt_at(m, addr));", "        (void)w;"),
    Fault("a new byte over the stacked H keeps the doubt", MACHINE,
          "if (at >= addr && at - addr < n)", "if (at >= addr && at - addr < n && n > 1)"),
    Fault("a new byte next to the stacked H ends the doubt", MACHINE,
          "if (at >= addr && at - addr < n)", "if (at >= addr && at - addr <= n)"),

    # More of pins
    Fault("a conflict that comes back begins anew", PINS,
          "        if (!(p->clashed & MARK(pin)))\n            p->clashed_since",
          "            p->clashed_since"),
    Fault("a conflict that becomes a floating pin is told as a change", PINS,
          "if (heard(level, closed) != heard(before, closed))", "if (level != before)"),
    Fault("a listener is told of a conflict", PINS,
          "tell_blocks(m, at, heard(level, closed));", "tell_blocks(m, at, level);"),
    Fault("a sample in a conflict counts as one of a floating pin", PINS,
          "} else if (level_of(m, pin) == F2MC8_FLOATING) {",
          "} else if (heard(level_of(m, pin), false) == F2MC8_FLOATING) {"),
    Fault("whoever ends a conflict hides that a block has sampled in it", PINS,
          "m->pins.fought_over |= MARK(pin); ", "m->pins.fought_over |= 0; "),
    Fault("of two conflicts that blocks have sampled only one is told", PINS,
          "p->fought_over &= ~wire_of(p, w->detail);", "p->fought_over = 0;"),
    Fault("of two floating pins that blocks have sampled only one is told", PINS,
          "p->floated &= ~wire_of(p, w->detail);", "p->floated = 0;"),
    Fault("one floating wire is told once for each pin", PINS,
          "p->floated &= ~wire_of(p, w->detail);", "p->floated &= ~MARK(w->detail);"),
    Fault("a conflict on one wire is told once for each pin that was sampled", PINS,
          "p->fought_over &= ~wire_of(p, w->detail);", "p->fought_over &= ~MARK(w->detail);"),
    Fault("a reset leaves the news of a floating pin that a block has sampled", PINS,
          "    m->pins.floated = m->pins.fought_over = 0;\n", "    m->pins.fought_over = 0;\n"),
    Fault("a reset leaves the news of a conflict that a block has sampled", PINS,
          "    m->pins.floated = m->pins.fought_over = 0;\n", "    m->pins.floated = 0;\n"),
    Fault("a limit hides a conflict", CPU,
          "        if (has_news(m) && is_held_up(m, &w, trouble)) {",
          "        if ((m->cycles + m->slept < last_cycle || !m->pins.trouble) &&\n"
          "            is_held_up(m, &w, trouble)) {"),
    Fault("a limit hides a reset", CPU,
          "        if (has_news(m) && is_held_up(m, &w, trouble)) {",
          "        if ((m->cycles + m->slept < last_cycle || m->reset_untold == NO_RESET) &&\n"
          "            is_held_up(m, &w, trouble)) {"),
    Fault("time that has come hides a reset", CPU,
          "        if (has_news(m) && is_held_up(m, &w, trouble)) {",
          "        if ((m->time_ps < limits.until_ps || m->reset_untold == NO_RESET) &&\n"
          "            is_held_up(m, &w, trouble)) {"),
    Fault("a run doesn't announce trouble with a pin", CPU,
          "    trouble = limits.flags & F2MC8_RUN_ANNOUNCES ? ANNOUNCED : TOLD;", "    trouble = TOLD;"),
    Fault("a reset is told twice", CPU,
          "    w->detail = m->reset_untold;\n    m->reset_untold = NO_RESET;\n",
          "    w->detail = m->reset_untold;\n"),
    Fault("two claims outlast a reset", PINS, "    p->doubled = 0;\n", ""),
    Fault("a wire counts only from the next change on", PINS,
          "    put(m->pins.on_wires, other, true);\n    look(m, pin);\n",
          "    put(m->pins.on_wires, other, true);\n"),
    Fault("a read of a pin that an event moves isn't marked", PINS,
          "        p->moved |= (uint64_t)moved << 8 * n;", "        p->moved |= 0;"),
    Fault("a pin once read stays read", CPU, "    w->sampled = 0;\n", ""),
    Fault("after two claims the pin keeps the level of the one that is gone", PINS,
          "        put(p->claim_low, pin, p->lows[pin] != 0);\n"
          "        put(p->claim_high, pin, p->highs[pin] != 0);\n",
          "        if (others == 0) {\n            put(p->claim_low, pin, false);\n"
          "            put(p->claim_high, pin, false);\n        }\n"),
    Fault("a port read gives the latch while a peripheral has the pin", TEST_BLOCK,
          "((uint8_t)~s->direction | f2mc8_claimed(m, port))", "(uint8_t)~s->direction"),
    Fault("no pin is claimed", PINS, "    return m->pins.claimed[port];", "    return 0 * port * !m;"),

    # When a reset was
    Fault("a reset has the time of the end of its cycle", SCHED,
          "    m->reset_ps = f2mc8_now(m);", "    m->reset_ps = m->time_ps;"),
    Fault("a reset from outside has no time", CPU, "    m->reset_ps = m->time_ps;\n", ""),
]

IN_THE_PORTS = [
    Fault("a plain read gives the pin while a peripheral has it, whatever the direction", PORT,
          "    return m->chip->ports[n].pins & (uint8_t)~s->direction[n];",
          "    return m->chip->ports[n].pins & ((uint8_t)~s->direction[n] | f2mc8_claimed(m, n));"),
    Fault("a plain read gives the pin also for an output of the port", PORT,
          "    return m->chip->ports[n].pins & (uint8_t)~s->direction[n];",
          "    return m->chip->ports[n].pins & ((uint8_t)~s->direction[n] | 0xFF);"),
    Fault("a bit instruction reads the pins", PORT, "    if (rmw)  ", "    if (rmw && n > PORTS)  "),
    Fault("a bit instruction stops at a floating pin", PORT, "return access->rmw || admit_read",
          "return admit_read"),
    Fault("bits without a pin read 0", PORT, "    return (s->data[n] & (uint8_t)~pins) |",
          "    return (s->data[n] & (uint8_t)~pins & m->chip->ports[n].pins) |"),
    Fault("a reset leaves the pull-up registers", PORT, " = s->pull_up[n] = 0;", " = 0;"),
    Fault("a reset leaves AIDRL", PORT, "    s->aidrl = m->chip->aidrl;\n",
          "    s->aidrl |= m->chip->aidrl;\n"),
    Fault("a reset pin resets all of SYSC", PORT,
          "kept = cause == F2MC8_RESET_POWER_ON ? 0 : SYSC_KEPT;", "kept = 0 * cause;"),
    Fault("AIDRL switches the inputs off with a 1", PORT, "(port->analogue & (uint8_t)~s->aidrl)",
          "(port->analogue & s->aidrl)"),
    Fault("AIDRL has no effect until something else is set", PORT,
          "            if (m->chip->ports[n].analogue)\n", "            if (value == 0 && n > 9)\n"),
    Fault("AIDRL concerns port 1 as well", CHIP, "0xFB, .pull_up_only",
          "0xFB, .analogue = 0xFF, .pull_up_only"),
    Fault("the oscillator pins can be read", PORT, "(uint8_t)~s->aidrl) | given_away",
          "(uint8_t)~s->aidrl) | (given_away & port->analogue)"),
    Fault("the oscillator pins keep their pull-ups", PORT, "s->pull_up[n] & s->own[n])",
          "s->pull_up[n])"),
    Fault("the reset pin can't be read", PORT, "(uint8_t)~(s->own[n] | port->reset)",
          "(uint8_t)~s->own[n]"),
    Fault("SYSC takes a 1 in its reserved bits", PORT, "    if (value & SYSC_RESERVED) {",
          "    if (value & SYSC_RESERVED & 0x0F) {"),
    Fault("the reset pin changes hands with data 0 and isn't marked", PORT,
          "            f2mc8_rests_on(w, ASSUME_RESET_PIN_NOT_READY);", "            (void)w;"),
    Fault("the rule for the reset pin holds for its data 1", PORT,
          "ports[n].reset & (uint8_t)~s->data[n])\n", "ports[n].reset & s->data[n])\n"),
    Fault("SYSC moves the pins only with the next write to the port", PORT,
          "            drive(m, s, n);\n            pull(", "            pull("),
    Fault("PFSEL and PGSEL change places", CHIP, "sysc & 0x40 ? 0x03", "sysc & 0x80 ? 0x03"),
    Fault("the reset pin with a reset output counts as an assumption", PORT,
          "s->sysc & SYSC_RSTOE ? 0 :", "s->sysc & SYSC_RSTOE ? port->reset :"),
    Fault("PUL1 bit 2 counts as a bit without a function", CHIP, ".pull_up_only = 0x04",
          ".pull_up_only = 0x00"),
    Fault("a read of the latch instead of the pin isn't marked", PORT,
          "            f2mc8_rests_on(w, ASSUME_LATCH_OR_PIN);", "            (void)w;"),
    Fault("a read of the latch over a pin without a level is marked by chance", PINS,
          "((((high & open) ^ bits) | (undecided & open)) & pins) == 0",
          "(((f2mc8_peek_pins(m, port, pins) | (high & open & 0)) ^ bits) & pins) == 0"),
    Fault("a read of the latch is compared with the high level behind a closed input", PINS,
          "((high & open) ^ bits)", "(high ^ bits)"),
    Fault("a read of the latch is compared with no level behind a closed input", PINS,
          "(undecided & open)", "undecided"),
    Fault("a high level behind a closed input isn't marked", PINS,
          "        f2mc8_rests_on(w, ASSUME_CLOSED_INPUT);", "        (void)w;"),
    Fault("a peripheral at a high pin that it can't see isn't marked", PINS,
          "        m->assumed[ASSUME_CLOSED_INPUT]++;", "        (void)pin;"),
    Fault("a peripheral hears a pin whose input is switched off", PINS,
          "return closed ? F2MC8_LOW :", "return closed && level > 9 ? F2MC8_LOW :"),
    Fault("switching an input off is no edge for a peripheral", PINS,
          "            tell_blocks(m, pin, heard(level, closed));", "            (void)level;"),
    Fault("a sample of an input that is switched off floats", PINS,
          "    if (is_set(m->pins.closed, pin)) {\n",
          "    if (is_set(m->pins.closed, pin) && level_of(m, pin) != F2MC8_FLOATING) {\n"),
    Fault("a read of a port forgets the wires", PINS, "uint32_t wired = p->on_wires[port], pin;",
          "uint32_t wired = 0 * p->on_wires[port], pin;"),
    Fault("a read of a port takes a driver for a floating pin", PINS,
          "(high & low) | (~(high | low) & ~(up ^ down))", "(high & low) | ~(up ^ down)"),
    Fault("a read in a conflict shows a level", PINS, "uint32_t is_neither = (high & low) | ",
          "uint32_t is_neither = "),
    Fault("a wired pull-up isn't heard", PINS, "    p->pull_up[port] = pins;\n",
          "    p->pull_up[port] = pins;\n    if (p->on_wires[port])\n        return;\n"),
    Fault("SYSC alone doesn't mark a low reset pin", PORT,
          "            pull(m, s, n);\n            look_at_reset_pin(w, s, n);\n",
          "            pull(m, s, n);\n            (void)w;\n"),
    Fault("only the way out of the reset pin is marked", PORT,
          "if (moved & m->chip->ports[n].reset &",
          "if (moved & m->chip->own_pins(n, value) & m->chip->ports[n].reset &"),
    Fault("only the first floating pin of a port is told", PINS, "w->value = undecided & pins;",
          "w->value = (uint8_t)BIT(lowest(undecided & pins));"),
    Fault("a floating bit is told as the port's first pin", PINS,
          "w->detail = 8 * port + lowest(w->value);", "w->detail = 8 * port;"),
]

SEEN_FROM_C = [
    Fault("whoever makes single steps can't answer an event inside one", CPU,
          "    f2mc8_let_answer(m, begun);\n    tell_step(",
          "    (void)begun;\n    tell_step("),
    Fault("a run that was held up at its start stops at its stop address", CPU,
          "m->paused = moved && (reason", "m->paused = (reason"),
    Fault("trouble with a pin comes before the change that a device waits for", CPU,
          "    } else if (m->pins.moved_first != NO_PIN) {\n",
          "    } else if (m->pins.trouble && trouble == TOLD) {\n"
          "        f2mc8_tell_pin_trouble(m, w);\n"
          "    } else if (m->pins.moved_first != NO_PIN) {\n"),
    Fault("a full log hides a reset", CPU, "    if (m->reset_untold != NO_RESET) {",
          "    if (m->reset_untold != NO_RESET && !f2mc8_log_is_full(m)) {"),
    Fault("a listener begins with a conflict, or with the level behind a closed input", PINS,
          "    return heard(m->pins.level[pin], is_set(m->pins.closed, pin));",
          "    return m->pins.level[pin];"),
    Fault("a pin's change makes a value refused that was allowed", TEST_BLOCK,
          "    if (s->in & ANSWERS) {\n",
          "    if (s->in & ANSWERS) {\n        s->setting[SLOTS - 1] |= BOOKED;\n"),
    Fault("a block drives its port when it is told of a pin", TEST_BLOCK,
          "    s->changes++;\n", "    s->changes++;\n    f2mc8_drive(m, port_of(u), 1, 0);\n"),
    Fault("two pins of a UART are swapped", CHIP,
          "{PIN(PORT_1, 6), PIN(PORT_1, 5)}", "{PIN(PORT_1, 5), PIN(PORT_1, 6)}"),
    Fault("port G has no pull-ups", CHIP, "{'G', 0x06, 0x00, 0x06}", "{'G', 0x06, 0x00, 0x00}"),
    Fault("PF2 is driven high", CHIP, "{'F', 0x07, 0x04, 0x00,", "{'F', 0x07, 0x00, 0x00,"),
    Fault("the requests of the second timer are swapped", CHIP,
          "[CTIMER_LOWER] = 22, [CTIMER_UPPER] = 14", "[CTIMER_LOWER] = 14, [CTIMER_UPPER] = 22"),
    Fault("a snapshot doesn't say which version made it", SNAPSHOT,
          "    strncpy(header.version, f2mc8_version(), sizeof header.version - 1);\n", ""),
    Fault("a stop has the last of several watched pins", PINS,
          "is_set(p->watched, pin) && p->moved_first == NO_PIN", "is_set(p->watched, pin)"),
]

IN_THE_CLOCKS = [
    Fault("the machine clock isn't divided after a reset", CLOCK,
          "    m->clocks.divider = 16;",
          "    m->clocks.divider = 1;"),
    Fault("the time-base counter runs with the machine clock", CLOCK,
          "(m->ticks - m->counted_at) * m->clocks.divider;",
          "(m->ticks - m->counted_at);"),
    Fault("the time-base counter begins with the reset's wait", CLOCK,
          "    m->counted = m->counted_at = 0;\n    memset",
          "    m->counted = 1024;\n    m->counted_at = 0;\n    memset"),
    Fault("a new clock begins with what the old one had left", CLOCK,
          "        m->rest = 0;\n        what |= CLOCK_RATE;",
          "        what |= CLOCK_RATE;"),
    Fault("the time-base counter is cleared by every change of clock", CLOCK,
          "        m->counted = source_count(m);\n        m->counted_at",
          "        m->counted = 0;\n        m->counted_at"),
    Fault("blocks aren't told of a new clock", CLOCK,
          "    if (what != 0)\n        tell(m, what, by_event);",
          "    (void)by_event;"),
    Fault("flash is always ready at once", CLOCK,
          "    if (!m->deep_standby || ",
          "    if (m->deep_standby || "),
    Fault("a program in RAM waits for flash", CLOCK,
          "(m->info[m->pc] & F2MC8_MEM_KIND) == F2MC8_MEM_RAM",
          "false"),
    Fault("SCS takes effect before its clock is ready", CLOCKS,
          "(s->ready & BIT(oscillator_of(s->wanted)))",
          "(s->enabled & BIT(oscillator_of(s->wanted)))"),
    Fault("SYCC shows the selected mode as the present one", CLOCKS,
          "(s->mode << SCM_SHIFT |",
          "(s->wanted << SCM_SHIFT |"),
    Fault("the PLL is waited for like the main CR clock", CLOCKS,
          "        return 1u << 12;",
          "        return 1u << 10;"),
    Fault("MPMC 01 multiplies by 3", CLOCKS,
          "{4, 5, 6, 8}",
          "{4, 6, 6, 8}"),
    Fault("the wait of the main clock is twice as long", CLOCKS,
          "(1u << (mwt < 2 ? 1 : mwt - 1)) - 2",
          "(1u << (mwt < 2 ? 1 : mwt)) - 2"),
    Fault("the PLL doesn't wait for its main CR clock", CLOCKS,
          "    if (!(s->ready & BIT(MAIN_CR_CLOCK)))\n        oscillators",
          "    if (false)\n        oscillators"),
    Fault("a trim doesn't change a wait under way", CLOCKS,
          "    if (!(what & CLOCK_MAIN_CR) || s->waited == NOBODY)",
          "    if (what || s->waited == NOBODY)"),
    Fault("the PLL stays on in main CR clock mode", CLOCKS,
          "        return BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK);\n    case MODE_PLL",
          "        return BIT(SUB_CR_CLOCK) | BIT(MAIN_CR_CLOCK) | BIT(PLL_CLOCK);\n"
          "    case MODE_PLL"),
    Fault("a higher trim makes the clock faster", HEADER,
          "return (m->factory[reg] & TRIM) - (trim & TRIM);",
          "return (trim & TRIM) - (int32_t)(m->factory[reg] & TRIM);"),
    Fault("a software reset leaves the trim alone", NVR,
          "    s->trim[0] = coarse;",
          "    if (cause != F2MC8_RESET_SOFTWARE)\n"
          "        s->trim[0] = coarse;"),
    Fault("the codes of the time-base timer are in order", TBT,
          "{10, 12, 14, 16, 9, 11, 13, 15,",
          "{9, 10, 11, 12, 13, 14, 15, 16,"),
    Fault("writing 1 clears the time-base timer's flag", TBT,
          "    s->flag &= value; ",
          "    s->flag &= (uint8_t)~value; "),
    Fault("a bit instruction reads the time-base timer's flag as it is", TBT,
          "(rmw ? TBIF : s->flag)",
          "((void)rmw, s->flag)"),
    Fault("the time-base timer asks without TBIE", TBT,
          "s->flag && s->enabled",
          "s->flag"),
    Fault("an edge of the time-base timer is lost with a new clock", TBT,
          "    else if (what & CLOCK_RATE)\n        book(m, u, s);",
          "    else if (what & CLOCK_RATE)\n        f2mc8_cancel(m, u, 0);"),
    Fault("the watchdog resets at the first edge", WDT,
          "    if (s->count != 0) {",
          "    if (s->count == 0) {"),
    Fault("feeding the watchdog restarts its clock", WDT,
          "        if ((value & WTE) == FEED)\n"
          "            s->count = 0;              /* the clock that it counts runs on */\n",
          "        if ((value & WTE) != FEED)\n            return;\n        s->count = 1;\n"
          "        f2mc8_book(m, u, 0, f2mc8_now(m) + 2 * (f2mc8_edge_time(m, "
          "count_clock(s), s->edge + 1) -\n"
          "                                               f2mc8_edge_time(m, "
          "count_clock(s), s->edge)));\n"),
    Fault("any value feeds the watchdog", WDT,
          "        if ((value & WTE) == FEED)\n            s->count = 0; ",
          "            s->count = 0; "),
    Fault("a clock selected before the watchdog starts is dropped", WDT,
          "    s->select = value & (CS | CSP);\n    if",
          "    if ((value & WTE) == FEED)\n        s->select = value & (CS | CSP);\n    if"),
    Fault("a wrong key feeds a watchdog started by hardware", WDT,
          "        if ((value & WTE) == FEED)\n            s->count = 0; ",
          "        if ((value & WTE) == FEED || s->hardware)\n            s->count = 0; "),
    Fault("the first 0101 doesn't start the watchdog", WDT,
          "    s->started = 1;",
          "    s->started = s->hardware != 0;"),
    Fault("the watchdog's two time-base taps are swapped", WDT,
          "s->select & CS0 ? 19 : 20",
          "s->select & CS0 ? 20 : 19"),
    Fault("clearing the time-base timer doesn't clear the watchdog", WDT,
          "    } else if (what & CLOCK_TIMEBASE_CLEARED) {        /* p. 98 and 103 */\n"
          "        restart(m, u, s, f2mc8_next_edge(m, count_clock(s)));",
          "    } else if (what & CLOCK_TIMEBASE_CLEARED) {\n"
          "        s->edge = f2mc8_next_edge(m, count_clock(s));\n"
          "        book(m, u, s);"),
    Fault("an image without the watchdog's bytes starts one", WDT,
          "    if ((!has_high && !has_low) || id == ID_SOFTWARE)",
          "    (void)has_high;\n    (void)has_low;\n    if (id == ID_SOFTWARE)"),
    Fault("a hardware watchdog always stops in sleep", WDT,
          "    s->sleeps = id == ID_STOPS;",
          "    s->sleeps = 1;"),
    Fault("a watchdog reset isn't in RSRR", RESETS,
          "        s->causes |= WDTR | HWR;",
          "        s->causes |= HWR;"),
    Fault("reading RSRR leaves its flags", RESETS,
          "    (void)reg;\n    s->causes = 0;\n",
          "    (void)reg;\n    (void)s;\n"),
    Fault("one of the watchdog's two bytes isn't enough", WDT,
          "(!has_high && !has_low)", "(!has_high || !has_low)"),
    Fault("writing TCLR clears the time-base timer's flag as well", TBT,
          "    if (value & TCLR)\n",
          "    if (value & TCLR)\n        s->flag = 0;\n    if (value & TCLR)\n"),
    Fault("the sub-CR clock can be switched off in its own mode", CLOCKS,
          "        return on || needed ? bit : 0;",
          "        return on || (needed && s->mode != s->wanted) ? bit : 0;"),
    Fault("the PLL stays on in sub-CR clock mode", CLOCKS,
          "    default:\n        return BIT(SUB_CR_CLOCK);",
          "    default:\n        return BIT(SUB_CR_CLOCK) | BIT(PLL_CLOCK);"),
    Fault("a reset by the program or the watchdog clears WATR", CLOCKS,
          "    if (cause != F2MC8_RESET_POWER_ON)", "    if (cause == F2MC8_RESET_PIN)"),
    Fault("the PLL stays ready without its main CR clock", CLOCKS,
          "    if (!(s->enabled & BIT(MAIN_CR_CLOCK)))\n", "    if (false)\n"),
    Fault("a new clock doesn't count as an event for a block that it reaches", CLOCK,
          "        if (by_event)\n            m->reached |= 1u << n;", "        (void)by_event;"),
    Fault("a new clock books the time-base timer while its flag is up", TBT,
          "    if (!s->flag)\n", "    if (!s->flag || s->enabled)\n"),
    Fault("waking clears a watchdog that ran through the sleep", WDT,
          "(what & CLOCK_AWAKE) && s->stopped", "what & CLOCK_AWAKE"),
    Fault("sub-CR mode doesn't clear a watchdog on the time-base timer", WDT,
          "    } else if (what & CLOCK_TIMEBASE_CLEARED) {",
          "    } else if (what == CLOCK_TIMEBASE_CLEARED) {"),
]

# The composite timers, whose tests aren't run for any other fault.
# An event moves a pin inside an instruction, and a device answers at its end.
WITH_A_DEVICE = [
    Fault("a device's answer to an event comes too late in a program", CPU,
          "        f2mc8_let_answer(m, 0);\n", "        (void)0;\n"),
    Fault("a device's answer to an event comes too late on the bench", CPU,
          "    f2mc8_let_answer(m, begun);\n    tell_stop(",
          "    (void)begun;\n    tell_stop("),
    Fault("a conflict from before an access is forgotten in it", PINS,
          "p->clashed_since[pin] > begun ? m->time_ps : LASTED", "m->time_ps + 0 * begun"),
    Fault("a conflict that was over is forgotten if another follows at once", PINS,
          "        p->clashed_since[pin] = LASTED; ", "        (void)LASTED; "),
]

IN_THE_TIMERS = [
    Fault("a period has n + 1 counts", CTIMER,
          "        t->match += t->latch;",
          "        t->match += t->latch + 1u;"),
    Fault("the first period of a timer has a whole count more", CTIMER,
          "    t->from = last - t->held;\n"
          "    t->match = last + distance",
          "    t->from = last + 1 - t->held;\n"
          "    t->match = last + 1 + distance"),
    Fault("a start waits for the edge after the one at its end", CTIMER,
          "    const uint64_t last = f2mc8_next_edge(m, clock_of(t)) - 1;",
          "    const uint64_t last = f2mc8_edges(m, clock_of(t), f2mc8_now(m));"),
    Fault("the prescaler starts with the timer", CTIMER,
          "    t->from = last - t->held;",
          "    if (clock_of(t) <= MCLK_32) {\n"
          "        t->from = t->held = 0;\n"
          "        f2mc8_book(m, u, n, f2mc8_now(m) + ((uint64_t)t->latch << clock_of(t))"
          " * m->whole);\n"
          "        return;\n"
          "    }\n"
          "    t->from = last - t->held;"),
    Fault("the time-base timer gives twice the clock", CTIMER,
          "TIMEBASE(6) : (enum",
          "TIMEBASE(5) : (enum"),
    Fault("the time-base timer gives the prescaler's other tap", CTIMER,
          "TIMEBASE(6) : (enum",
          "TIMEBASE(7) : (enum"),
    Fault("the codes of the count clock begin with the slowest", CTIMER,
          "TIMEBASE(6) : (enum clock)code;",
          "TIMEBASE(6) : (enum clock)(5 - code);"),
    Fault("a free-running timer starts again at its match", CTIMER,
          "    default:\n"
          "        t->match += distance(s, t->latch, latch);",
          "    default:\n"
          "        t->from = t->match;\n"
          "        t->match += distance(s, t->latch, latch);"),
    Fault("a free-running timer keeps its first compare value", CTIMER,
          "    t->latch = (uint16_t)compare_value(s, slot);\n"
          "    switch",
          "    if ((t->select & F) != FREE_RUN)\n"
          "        t->latch = (uint16_t)compare_value(s, slot);\n"
          "    switch"),
    Fault("a new compare value waits for one more period", CTIMER,
          "    case CONTINUOUS:\n"
          "        t->from = t->match;\n"
          "        t->match += t->latch;",
          "    case CONTINUOUS:\n"
          "        t->from = t->match;\n"
          "        t->match += latch;"),
    Fault("a single run goes on", CTIMER,
          "        t->control &= (uint8_t)~STA;\n"
          "        if (is_wide(s))",
          "        t->control &= (uint8_t)~HO;\n"
          "        if (is_wide(s))"),
    Fault("a single 16-bit run leaves the upper STA at 1", CTIMER,
          "            s->timers[CTIMER_UPPER].control &= (uint8_t)~STA;",
          "            s->timers[CTIMER_UPPER].control &= (uint8_t)~HO;"),
    Fault("SO never gets to the output", CTIMER,
          "    t->output = (t->control & SO) != 0;\n",
          ""),
    Fault("a match sets the output instead of turning it", CTIMER,
          "    t->output ^= 1;",
          "    t->output = 1;"),
    Fault("the output bit stays when another mode is selected", CTIMER,
          "t->output && t->ran == (t->select & F)",
          "t->output"),
    Fault("a stop clears the output", CTIMER,
          "            f2mc8_cancel(m, u, leader);\n",
          "            f2mc8_cancel(m, u, leader), lead->output = 0;\n"),
    Fault("a new clock doesn't move a timer's match", CTIMER,
          "    if (!(what & (CLOCK_RATE | CLOCK_TIMEBASE_CLEARED)))",
          "    if (!(what & CLOCK_TIMEBASE_CLEARED))"),
    Fault("clearing the time-base timer doesn't move a match", CTIMER,
          "    if (!(what & (CLOCK_RATE | CLOCK_TIMEBASE_CLEARED)))",
          "    if (!(what & CLOCK_RATE))"),
    Fault("a new clock starts the period again", CTIMER,
          "        book(m, u, s, n);\n    }\n",
          "        go_on(m, u, f2mc8_state(m, u), n);\n    }\n"),
    Fault("a new clock books the upper timer in 16 bits too", CTIMER,
          "(is_wide(s) ? CTIMER_LOWER : CTIMER_UPPER); n++",
          "CTIMER_UPPER; n++"),
    Fault("a timer goes on from 00 after it was suspended", CTIMER,
          "    f2mc8_cancel(m, u, n);\n"
          "}",
          "    t->held = 0;\n"
          "    f2mc8_cancel(m, u, n);\n"
          "}"),
    Fault("a suspended timer still has its match", CTIMER,
          "    f2mc8_cancel(m, u, n);\n"
          "}",
          "    (void)u, (void)n;\n}"),
    Fault("a second STA = 1 starts the timer anew", CTIMER,
          "    } else if (!(was & STA)) {\n"
          "        start",
          "    } else if (!((value ^ was) & HO)) {\n"
          "        start"),
    Fault("C2 to C0 change while the timer runs", CTIMER,
          "        if (!(t->control & STA))\n"
          "            t->select = value;",
          "        if (!(t->control & STA))\n"
          "            t->select = value;\n"
          "        else if (((t->select ^ value) & ~C) == 0)\n"
          "            t->select = value;"),
    Fault("IFE changes while the timer runs", CTIMER,
          "        else if ((t->select ^ value) & (IFE | C))\n"
          "            f2mc8_assume(m, ASSUME_WRITE_WHILE_RUNNING);",
          "        else\n"
          "            t->select = (uint8_t)((t->select & ~IFE) | (value & IFE));"),
    Fault("SO changes while the timer runs", CTIMER,
          "            value ^= SO;",
          "            value ^= 0;"),
    Fault("MOD changes while the timer runs", CTIMER,
          "& STA ? MOD : 0)",
          "& STA ? 0 : 0)"),
    Fault("the filter bits change while the timer runs", CTIMER,
          "(lower->control & STA ? FE0 : 0)",
          "(lower->control & STA ? 0 : 0)"),
    Fault("00 is taken as a compare value", CTIMER,
          "        return refuse(w, F2MC8_STOP_RESERVED_SETTING, 0xFF);",
          "        return true;"),
    Fault("a timer starts without a compare value", CTIMER,
          "        return compare_value(s, reg - CTIMER_T00CR1) != 0 ||",
          "        return compare_value(s, reg - CTIMER_T00CR1) != 0x100 ||"),
    Fault("PWM is taken for free-run mode", CTIMER,
          "(value & F) >= MODES",
          "(value & F) > MODES"),
    Fault("the external clock is taken for another", CTIMER,
          "(value & C) >> C_SHIFT == EXTERNAL",
          "(value & C) >> C_SHIFT > EXTERNAL"),
    Fault("both channels have the LIN-UART's signal", CTIMER,
          "u == m->chip->uses || u[-1].block != u->block",
          "u != m->chip->uses"),
    Fault("a bit instruction reads IF as it is", CTIMER,
          "(rmw ? IR | IF : t->flag)",
          "(rmw ? IR | t->flag : t->flag)"),
    Fault("a 1 clears IF", CTIMER,
          "    t->flag &= value;  ",
          "    t->flag &= (uint8_t)~value;  "),
    Fault("an interrupt needs no IFE", CTIMER,
          "t->flag && (t->control & IE) && (t->select & IFE)",
          "t->flag && (t->control & IE)"),
    Fault("the halves of a 16-bit value are in reverse", CTIMER,
          "(uint32_t)s->timers[CTIMER_UPPER].data << 8 | s->timers[CTIMER_LOWER].data",
          "(uint32_t)s->timers[CTIMER_LOWER].data << 8 | s->timers[CTIMER_UPPER].data"),
    Fault("the lower count is read as it is now in 16 bits", CTIMER,
          "(count_of(m, s, CTIMER_LOWER) >> 8) : s->read;",
          "(count_of(m, s, CTIMER_LOWER) >> 8)\n"
          "                                   : (uint8_t)count_of(m, s, CTIMER_LOWER);"),
    Fault("the upper compare value doesn't wait for the lower one", CTIMER,
          "        if (is_wide(s))\n"
          "            return;\n"
          "    } else",
          "        if (false)\n"
          "            return;\n"
          "    } else"),
    Fault("the upper timer's STA starts both", CTIMER,
          "            value &= (uint8_t)~STA;    /* only",
          "            value |= STA;              /* only"),
    Fault("the upper timer's 0 in STA doesn't stop the lower one", CTIMER,
          "    if (is_helper) {\n"
          "        if ((value & STA) && !(was & STA)) {",
          "    if (is_helper) {\n"
          "        value = (uint8_t)((value & ~STA) | (was & STA));\n"
          "        if (false) {"),
    Fault("HO holds for one of the two only", CTIMER,
          "(other->control & ~(STA | HO)) | (value & (STA | HO)))",
          "(other->control & ~STA) | (value & STA))"),
    Fault("the upper flag outlives the change to 16 bits", CTIMER,
          "            upper->flag = 0;           /* p. 165 */",
          "            upper->flag &= IF;"),
    Fault("a timer's pin stays claimed", CTIMER,
          "        f2mc8_claim(m, u, n, false);", "        (void)claimed;"),
    Fault("a 16-bit count is read without its top four bits", CTIMER,
          "        return t->held;\n    return (uint16_t)(",
          "        return t->held;\n    return (uint16_t)(0x0FFF & "),
    Fault("a read of the lower count fills the read buffer", CTIMER,
          "    if (reg == CTIMER_T01DR && is_wide(s))\n        s->read",
          "    if (is_wide(s))\n        s->read"),
    Fault("an 8-bit read of the upper count fills the read buffer", CTIMER,
          "    if (reg == CTIMER_T01DR && is_wide(s))\n        s->read",
          "    if (reg == CTIMER_T01DR)\n        s->read"),
    Fault("a match in free-run mode doesn't mark assumption 30", CTIMER,
          "    f2mc8_assume(m, ASSUME_COUNTS_PER_PERIOD);",
          "    if ((t->select & F) != FREE_RUN)\n"
          "        f2mc8_assume(m, ASSUME_COUNTS_PER_PERIOD);"),
    Fault("the slowest clock of the prescaler doesn't mark assumption 19", CTIMER,
          "clock > MCLK && clock <= MCLK_32", "clock > MCLK && clock < MCLK_32"),
    Fault("a stop that changes SO doesn't mark assumption 32", CTIMER,
          "((value | was) & STA)", "(value & STA)"),
    Fault("a match with the last edge before sub-CR mode is lost", CTIMER,
          ">= t->match ? now :", ">= t->match && false ? now :"),
    Fault("a clear marks assumption 31 in the first half of a count", CLOCK,
          "return m->cleared >> (clock - FIRST_TIMEBASE - 1) & 1;",
          "return !(m->cleared >> (clock - FIRST_TIMEBASE - 1) & 1);"),
    Fault("a byte from 8-bit operation counts as written for 16 bits", CTIMER,
          "        s->waiting = is_wide(s);", "        s->waiting = true;"),
    Fault("a timer that stands still refuses 00", CTIMER,
          "        if (value != 0 || !(s->timers[reg - CTIMER_T00DR].control & STA) ||",
          "        if (value != 0 ||"),
    Fault("00 is taken without a mark", CTIMER,
          "    if (value == 0)\n        f2mc8_assume(m, ASSUME_DATA_REGISTERS);\n", ""),
    Fault("a timer's pin is released before it is driven", CTIMER,
          "f2mc8_claim_at(m, u, n, level_of(t));", "f2mc8_claim(m, u, n, true);"),
    Fault("the output pin waits for the start", CTIMER,
          "    return output_of(t) ? F2MC8_HIGH : F2MC8_LOW;",
          "    return output_of(t)          ? F2MC8_HIGH\n"
          "           : t->control & STA ? F2MC8_LOW\n"
          "                              : F2MC8_RELEASED;"),
]

IN_SYSC = [
    Fault("a reset by the pin itself makes a reset output", PORT,
          "    if (cause == F2MC8_RESET_PIN || !(sysc", "    if (!(sysc"),
    Fault("a power-on makes no reset output", PORT,
          "    if (cause == F2MC8_RESET_PIN || !(sysc",
          "    if (cause == F2MC8_RESET_PIN || cause == F2MC8_RESET_POWER_ON || !(sysc"),
    Fault("the reset output is on without RSTOE", PORT,
          "    if (cause == F2MC8_RESET_PIN || !(sysc & SYSC_RSTOE))",
          "    if (cause == F2MC8_RESET_PIN)"),
    Fault("a reset pulls a port pin low", PORT,
          "    return m->chip->ports[n].reset & (uint8_t)~m->chip->own_pins(n, sysc);",
          "    return m->chip->ports[n].reset;"),
    Fault("without RSTEN there is no reset output on any member", PORT,
          "!(sysc & SYSC_RSTOE))", "(sysc & 3) != 3)"),
    Fault("a power-on's reset output goes by the old SYSC", PORT,
          "    const uint8_t sysc = sysc_after(s, cause);\n\n    if",
          "    const uint8_t sysc = s->sysc;\n\n    if"),
    Fault("a software or watchdog reset sets all of SYSC", PORT,
          "kept = cause == F2MC8_RESET_POWER_ON ? 0 :", "kept = cause != F2MC8_RESET_PIN ? 0 :"),
    Fault("a watchdog reset sets all of SYSC", PORT,
          "kept = cause == F2MC8_RESET_POWER_ON ? 0 :",
          "kept = cause == F2MC8_RESET_POWER_ON || cause == F2MC8_RESET_WATCHDOG ? 0 :"),
    Fault("the reset output lasts for the 7 cycles as well", PORT,
          "        f2mc8_book(m, u, 0, f2mc8_now(m));",
          "        f2mc8_book(m, u, 0, f2mc8_now(m) + 7 * m->whole);"),
    Fault("the reset output isn't marked", PORT,
          "            f2mc8_assume(m, ASSUME_RESET_OUTPUT);", "            (void)u;"),
    Fault("the reset output is marked though nobody sees it", PORT,
          "        if (low & f2mc8_followed(m, n)) {", "        if (low) {"),
    Fault("the reset output of a member with h isn't marked", PORT,
          "                f2mc8_assume(m, ASSUME_RESET_OUTPUT_H);", "                (void)u;"),
    Fault("a board that only connects something to a pin doesn't follow it", PINS,
          " | p->watched[port] | p->attended[port];", " | p->watched[port];"),
    Fault("what the board does during a reset output isn't marked", PINS,
          "    for (; change < end && change->due_ps < f2mc8_now(m); change++)",
          "    for (; change < end && change->due_ps < m->reset_ps; change++)"),
    Fault("whatever the board has planned for the reset pin marks the output", PINS,
          "change < end && change->due_ps < f2mc8_now(m); change++", "change < end; change++"),
    Fault("a change of the board at the end of the reset output is marked", PINS,
          "change->due_ps < f2mc8_now(m); change++", "change->due_ps <= f2mc8_now(m); change++"),
    Fault("what the board does to any pin during a reset output is marked", PINS,
          "            pins |= (uint8_t)BIT(change->pin);", "            pins |= 0xFF;"),
    Fault("a crystal runs without its pins", CLOCKS,
          "    if (!m->crystal_pins)\n        oscillators &=",
          "    if (!m && !m->crystal_pins)\n        oscillators &="),
    Fault("the crystal stays ready without its pins", CLOCKS,
          "    if (!m->crystal_pins)\n        s->ready &=",
          "    if (!m && !m->crystal_pins)\n        s->ready &="),
    Fault("a write of SYSC doesn't start the crystal", CLOCKS,
          "    if (what & CLOCK_CRYSTAL_PINS) {\n",
          "    if (what & CLOCK_CRYSTAL_PINS & 1) {\n"),
    Fault("the crystal's pins go by PGSEL", PORT,
          "f2mc8_give_crystal_pins(m, !(value & SYSC_PFSEL));",
          "f2mc8_give_crystal_pins(m, !(value & 0x80));"),
    Fault("a reset leaves the crystal its pins", CLOCK,
          "    m->crystal_pins = m->crystal_needed = false;", "    m->crystal_needed = false;"),
    Fault("the main clock's pins can be taken as soon as it isn't running yet", CLOCKS,
          "    f2mc8_need_crystal(m, is_mode(s, MODE_MAIN));",
          "    f2mc8_need_crystal(m, s->mode == MODE_MAIN);"),
    Fault("MOSCE alone keeps SYSC from taking the pins back", CLOCKS,
          "    f2mc8_need_crystal(m, is_mode(s, MODE_MAIN));",
          "    f2mc8_need_crystal(m, (s->enabled & BIT(MAIN_CLOCK)) != 0);"),
    Fault("main clock mode without the pins isn't marked", CLOCKS,
          "        look_at_crystal_pins(m, s, s->wanted == MODE_MAIN);", "        (void)value;"),
    Fault("MOSCE without the pins isn't marked", CLOCKS,
          "        look_at_crystal_pins(m, s, value & MOSCE);", "        (void)value;"),
    Fault("any write of SYCC while the crystal is on without its pins is marked", CLOCKS,
          "look_at_crystal_pins(m, s, s->wanted == MODE_MAIN);",
          "look_at_crystal_pins(m, s, true);"),
    Fault("the crystal's pins have no effect in PLL mode", CLOCKS,
          "    if (what & CLOCK_CRYSTAL_PINS) {",
          "    if ((what & CLOCK_CRYSTAL_PINS) && s->wanted != MODE_PLL) {"),
    Fault("taking the pins back while MOSCE is on isn't marked", CLOCKS,
          "        look_at_crystal_pins(m, s, true);\n", ""),
]

# The UART/SIO, whose tests are run for these only.
IN_THE_UART_SIO = [
    # The baud rate generator
    Fault("a bit has 8 pulses", UARTSIO, "#define PULSES 4u ", "#define PULSES 8u "),
    Fault("the prescaler divides by 1, 2, 3 and 4", UARTSIO, "s->period = counts << shift;",
          "s->period = counts * (shift + 1);"),
    Fault("00 in BRSR0 counts nothing", UARTSIO, "s->brs == 0 ? 0x100 : s->brs;",
          "s->brs == 0 ? 1 : s->brs;"),
    Fault("BRGE starts the prescaler as well", UARTSIO,
          "s->next = (f2mc8_next_edge(m, (enum clock)(MCLK + shift)) + counts - 1) << shift;",
          "s->next = f2mc8_next_edge(m, MCLK) - 1 + (counts << shift);"),
    Fault("a new BRSR0 loads the counter at once", UARTSIO,
          "    s->next = pulse_from(s, f2mc8_next_edge(m, MCLK));\n",
          "    s->next = f2mc8_next_edge(m, MCLK) + value;\n"),
    Fault("BRGE at 0 doesn't stop the pulses", UARTSIO,
          "        if (waits_for_pulse(s, side))\n            f2mc8_cancel(m, u, side);",
          "        if (waits_for_pulse(s, side) && side == RECEIVER)\n"
          "            f2mc8_cancel(m, u, side);"),
    Fault("a new clock leaves the pulses where they were", UARTSIO,
          "    if (!(what & CLOCK_RATE))", "    if (what & CLOCK_RATE)"),
    Fault("01 in BRSR0 is taken for a UART that runs", UARTSIO, "#define LEAST_BRS 2u",
          "#define LEAST_BRS 1u"),
    Fault("BRGE isn't looked at when RXE comes last", UARTSIO,
          "too_fast(value, s->prescaler, s->brs)", "too_fast(value, 0, s->brs)"),
    # Receiving
    Fault("two low samples make a start bit", UARTSIO, "HIGH_LOW, HIGH_LOW_LOW, START_BIT }",
          "HIGH_LOW, START_BIT, HIGH_LOW_LOW }"),
    Fault("a start bit needs no high sample before it", UARTSIO,
          "s->searched == NO_HIGH ? NO_HIGH : s->searched + 1", "s->searched + 1"),
    Fault("the last sample alone makes a bit", UARTSIO,
          "votes == 7 || votes == 6 || votes == 5 || votes == 3", "(votes & 1)"),
    Fault("one high sample of three is enough", UARTSIO,
          "votes == 7 || votes == 6 || votes == 5 || votes == 3", "votes != 0"),
    Fault("the second sample comes with the third", UARTSIO,
          "s->due[side] = 2 * pulse - (what == MIDDLE ? s->period : 0);",
          "s->due[side] = 2 * pulse;"),
    Fault("the first bit is sampled a pulse late", UARTSIO,
          "        wait_for_pulse(m, u, s, RECEIVER, FIRST,\n"
          "                       s->pulse[RECEIVER] + (PULSES - 1) * (uint64_t)s->period);\n"
          "        return;\n    }\n    s->votes",
          "        wait_for_pulse(m, u, s, RECEIVER, FIRST,\n"
          "                       s->pulse[RECEIVER] + PULSES * (uint64_t)s->period);\n"
          "        return;\n    }\n    s->votes"),
    Fault("the search begins after the stop bit's samples", UARTSIO,
          "votes & 1 ? HIGH : votes & 4 ? HIGH_LOW : NO_HIGH;", "NO_HIGH;"),
    Fault("a level that changes with a pulse is seen by it", UARTSIO,
          "s->changed_ps == f2mc8_now(m) && s->before != F2MC8_FLOATING",
          "s->changed_ps == NEVER && s->before != F2MC8_FLOATING"),
    Fault("the line isn't watched after a byte", UARTSIO,
          "    if (s->waits[RECEIVER] == STILL)\n", "    if (s->changed_ps == NEVER)\n"),
    Fault("RDRF comes in the second stop bit", UARTSIO,
          "if (s->received <= data_bits(s->format) + !!(s->format & PEN))",
          "if (s->received <= data_bits(s->format) + !!(s->format & PEN) + !!(s->format & SBL))"),
    Fault("odd parity is taken for even", UARTSIO, "((s->bits >> count & 1) ^ !!(s->format & TDP))",
          "(s->bits >> count & 1)"),
    Fault("a byte with an error gets into RDR0", UARTSIO, "if ((errors | already) == 0) {",
          "if (already == 0) {"),
    Fault("a byte after an error gets into RDR0", UARTSIO, "if ((errors | already) == 0) {",
          "if (errors == 0 || already == 0xFF) {"),
    Fault("a full RDR0 isn't an overrun", UARTSIO, "errors |= OVE;", "errors |= 0;"),
    Fault("received bits aren't reversed", UARTSIO,
          "s->format & BDS ? reversed(data, count) : data", "data"),
    Fault("a new SMC10 counts for the byte that comes in", UARTSIO,
          "const uint32_t count = data_bits(s->format);", "const uint32_t count = data_bits(s->mode);"),
    Fault("reading RDR0 leaves RDRF up", UARTSIO, "        s->flags &= (uint8_t)~RDRF;\n", ""),
    Fault("the errors don't make a request", UARTSIO, "s->control & RIE ? ERRORS | RDRF : 0",
          "s->control & RIE ? RDRF : 0"),
    Fault("1 in RERC clears the errors as well", UARTSIO, "    if (!(value & RERC))\n        s->flags",
          "    if (value != 0)\n        s->flags"),
    # Sending
    Fault("a frame has one stop bit less", UARTSIO, "(s->mode & SBL ? 2 : 1) + 1)",
          "(s->mode & SBL ? 2 : 1))"),
    Fault("always one stop bit", UARTSIO, "(s->mode & SBL ? 2 : 1) + 1)", "2)"),
    Fault("the parity is the other one", UARTSIO,
          "frame |= (is_odd(data) ^ !!(s->mode & TDP))", "frame |= (is_odd(data) ^ !(s->mode & TDP))"),
    Fault("the byte moves on a cycle late", UARTSIO,
          "s->due[SENDER] = 2 * (f2mc8_edges(m, MCLK, f2mc8_now(m)) + 1);",
          "s->due[SENDER] = 2 * (f2mc8_edges(m, MCLK, f2mc8_now(m)) + 2);"),
    Fault("TCPL goes up although a byte waits", UARTSIO, "        load(s);\n        tell(m, u, s);\n    }",
          "        load(s);\n        s->flags |= TCPL;\n        tell(m, u, s);\n    }"),
    Fault("TXE at 0 sets TCPL without a byte on its way", UARTSIO,
          "    if (s->waits[SENDER] == SEND)\n        s->flags |= TCPL;",
          "    s->flags |= TCPL;"),
    Fault("TXE at 0 leaves the output low", UARTSIO, "        s->out = F2MC8_HIGH;\n    }", "    }"),
    Fault("a full TDR0 takes another byte", UARTSIO, "        if (!(s->flags & TDRE))\n            return;",
          "        if (value == s->tdr)\n            return;"),
    Fault("a 1 clears TCPL", UARTSIO, "s->flags &= value | (uint8_t)~TCPL;",
          "s->flags &= (uint8_t)~(value & TCPL);"),
    Fault("the output is released before it is driven", UARTSIO,
          "f2mc8_claim_at(m, u, UARTSIO_UO, s->out);", "f2mc8_claim(m, u, UARTSIO_UO, true);"),
    Fault("a sender that is switched off leaves its last level on the pin", UARTSIO,
          "    put_out(m, u, s, s->out);\n", "    ;\n"),
    # Clocks and settings that change
    Fault("a new clock leaves the loading where it was", UARTSIO,
          "if (s->waits[side] == LOAD || (waits", "if ((waits"),
    Fault("a new BRSR0 moves the half pulse", UARTSIO,
          "if (waits_for_pulse(s, side) && s->waits[side] != MIDDLE)",
          "if (waits_for_pulse(s, side))"),
    Fault("the same BRSR0 again counts as a change", UARTSIO,
          "    if (value == s->brs)\n        return;\n", ""),
    Fault("BRGE at 1 again doesn't load the counter", UARTSIO,
          "    if (in_a_byte(s) && ((s->prescaler | value) & BRGE))",
          "    if (value == s->prescaler)\n        return;\n"
          "    if (in_a_byte(s) && ((s->prescaler | value) & BRGE))"),
    Fault("a start bit isn't part of a byte until its third low sample", UARTSIO,
          "s->searched >= HIGH_LOW : ", "s->searched >= START_BIT : "),
    # Moments
    Fault("the level between two changes at one moment counts", UARTSIO,
          "    if (s->changed_ps != time_ps) {\n        s->changed_ps = time_ps;\n"
          "        s->before = s->level;\n    }",
          "    s->changed_ps = time_ps;\n    s->before = s->level;"),
    Fault("half pulses only at whole cycles", UARTSIO,
          "    if (s->due[side] % 2)\n"
          "        time += (f2mc8_edge_time(m, MCLK, edge + 1) - time) / 2;\n", ""),
    Fault("a line that floated a moment ago is low", UARTSIO,
          "s->changed_ps == f2mc8_now(m) && s->before != F2MC8_FLOATING",
          "s->changed_ps == f2mc8_now(m)"),
    Fault("a line that floats when RXE is set gets a level by chance", UARTSIO,
          "    s->level = (uint8_t)level;\n    wait_from",
          "    (void)level;\n"
          "    s->level = f2mc8_peek_pin(m, u->pins[UARTSIO_UI]) ? F2MC8_HIGH : F2MC8_LOW;\n"
          "    wait_from"),
]

LINUART = "src/blocks/linuart.c"
IN_THE_LIN_UART = [
    Fault("the rate is the clock divided by v", LINUART,
          "const uint64_t period = reload + 1u;",
          "const uint64_t period = reload + 0u + (reload == 0);"),
    Fault("a counter shows a round of v cycles", LINUART,
          "(passed - c->from - 1) % (reload + 1u)",
          "(passed - c->from - 1) % (reload + (reload == 0))"),
    Fault("with v = 0 the counters go on", LINUART,
          "    if (c->from == 0 || (reload == 0 && edge > first))\n"
          "        return NOTHING;",
          "    if (c->from == 0)\n"
          "        return NOTHING;"),
    Fault("a new reload value restarts a running counter", LINUART,
          "        c->loaded = last - (old - value_of(c, old, last));\n"
          "        c->from = old;",
          "        c->loaded = now;\n"
          "        c->from = new;"),
    Fault("the second byte of a MOVW comes too late for the first round", LINUART,
          "if (c->loaded >= now) {",
          "if (c->loaded > now) {"),
    Fault("a byte is sent at the write, not at the next bit", LINUART,
          "wanted ? next_load(&s->send, s->reload, from) : NOTHING",
          "!wanted ? NOTHING : s->sending ? next_load(&s->send, s->reload, from) : from"),
    Fault("TDRE goes up when the byte is over", LINUART,
          "    s->sending = 1;\n"
          "    s->ssr |= TDRE;",
          "    s->sending = 1;"),
    Fault("TDRE is 0 after a reset", LINUART,
          ".ssr = TDRE, .escr = SIOP",
          ".ssr = 0, .escr = SIOP"),
    Fault("RDRF waits for the second stop bit", LINUART,
          "if (place == stop)\n"
          "            deliver",
          "if (place == stop + (s->format & SBL ? 1 : 0))\n"
          "            deliver"),
    Fault("a falling edge doesn't restart the receive counter", LINUART,
          "        load(&s->receive, s->reload, edge);\n        begin_reception",
          "        if (s->receive.from == 0)\n"
          "            load(&s->receive, s->reload, edge);\n        begin_reception"),
    Fault("reading RDR clears the errors too", LINUART,
          "    s->ssr &= (uint8_t)~RDRF;\n"
          "    tell",
          "    s->ssr &= (uint8_t)~(RDRF | ERRORS);\n"
          "    tell"),
    Fault("reading RDR leaves RDRF", LINUART,
          "    s->ssr &= (uint8_t)~RDRF;\n"
          "    tell",
          "    tell"),
    Fault("TDR and RDR are one register", LINUART,
          "s->to_send = in_order(s, value)",
          "s->to_send = s->received = in_order(s, value)"),
    Fault("CRE clears RDRF as well", LINUART,
          "    if (value & CRE)\n"
          "        s->ssr &= (uint8_t)~ERRORS;",
          "    if (value & CRE)\n"
          "        s->ssr &= (uint8_t)~(ERRORS | RDRF);"),
    Fault("one sample decides", LINUART,
          "const bool majority = 2 * s->highs > samples;",
          "const bool majority = s->highs != 0;"),
    Fault("the samples come a cycle late", LINUART,
          "(s->receive.from + 1) / 2 + n - samples_of(s) / 2;",
          "(s->receive.from + 2) / 2 + n - samples_of(s) / 2;"),
    Fault("an edge inside a cycle counts from its beginning", LINUART,
          "fall(s, edge_now(m) + 1);", "fall(s, edge_now(m));"),
    Fault("a short low level is a start bit", LINUART,
          "        if (high) {                    /* no start bit after all: p. 260 */",
          "        if (high && s->chained) {"),
    Fault("parity counts the data alone", LINUART,
          "        s->ones += high;",
          "        s->ones += high && place < 2 + length;"),
    Fault("odd parity is even when sending", LINUART,
          "uint32_t ones = s->scr & ODD ? 1 : 0, n;",
          "uint32_t ones = 0, n;"),
    Fault("odd parity is even when receiving", LINUART,
          "(s->format & ODD ? 1 : 0)",
          "0"),
    Fault("two stop bits are sent as one", LINUART,
          "    s->left += s->scr & SBL ? 2 : 1;",
          "    s->left += 1;"),
    Fault("bytes always have eight bits", LINUART,
          "    return scr & CL ? 8 : 7;",
          "    return scr & CL ? 8 : 8;"),
    Fault("no overrun", LINUART,
          "    if (s->ssr & RDRF)\n"
          "        s->ssr |= ORE;",
          "    if (s->ssr & RDRF)\n"
          "        s->ssr |= 0;"),
    Fault("the old byte survives an overrun", LINUART,
          "    s->received = s->shifted;",
          "    if (!(s->ssr & ORE))\n"
          "        s->received = s->shifted;"),
    Fault("a low stop bit is no error", LINUART,
          "    if (!stop)\n"
          "        s->ssr |= FRE;",
          "    if (!stop)\n"
          "        s->ssr |= 0;"),
    Fault("a low second stop bit is no error", LINUART,
          "        if (place > stop && !high) {\n"
          "            s->ssr |= FRE;",
          "        if (place > stop && !high) {"),
    Fault("after a framing error an edge is needed", LINUART,
          "                begin_reception(s, true);",
          "                await_edge(s);"),
    Fault("errors raise no request", LINUART,
          "(s->ssr & (ERRORS | RDRF))",
          "(s->ssr & RDRF)"),
    Fault("the two requests are swapped", LINUART,
          "f2mc8_request(m, u, LINUART_TRANSMISSION,",
          "f2mc8_request(m, u, LINUART_RECEPTION,"),
    Fault("BDS is ignored", LINUART,
          "    if (!(s->ssr & BDS))\n"
          "        return value;",
          "    if ((s->ssr & BDS) <= BDS)\n"
          "        return value;"),
    Fault("bytes that follow each other have a gap", LINUART,
          "--s->left != 0;\n    }\n    if (!s->sending", "--s->left != 0;\n    } else if (!s->sending"),
    Fault("a byte that is cut off goes on", LINUART,
          "    if (!(value & TXE))\n"
          "        s->sending = 0;",
          ""),
    Fault("a byte in TDR is lost with TXE at 0", LINUART,
          "    if (!(value & TXE))\n"
          "        s->sending = 0;",
          "    if (!(value & TXE)) {\n"
          "        s->sending = 0;\n"
          "        s->ssr |= TDRE;\n"
          "    }"),
    Fault("a software reset leaves the flags", LINUART,
          "s->ssr & ~(ERRORS | RDRF)) | TDRE",
          "s->ssr & ~RDRF) | TDRE"),
    Fault("a restart leaves the receive counter", LINUART,
          "        load(&s->receive, s->reload, edge_now(m));\n"
          "        begin_bit(s);\n"
          "    }\n"
          "    s->soe",
          "    }\n"
          "    s->soe"),
    Fault("SOT keeps the pin without SOE", LINUART,
          "f2mc8_claim(m, u, LINUART_SOT, false);",
          "(void)0;"),
    Fault("SOT is released before it gets its level", LINUART,
          "        f2mc8_claim_at(m, u, LINUART_SOT, sent_level(s) ? F2MC8_HIGH : F2MC8_LOW);\n"
          "    else",
          "    {\n"
          "        f2mc8_claim(m, u, LINUART_SOT, true);\n"
          "        show(m, u, sent_level(s));\n"
          "    } else"),
    Fault("RBI is 1 while a byte comes in", LINUART,
          "const bool receives = s->place != 0 && !s->chained;",
          "const bool receives = s->place != 0 && s->chained;"),
    Fault("TBI is always 1", LINUART,
          "(s->sending ? 0 : TBI)",
          "TBI"),
    Fault("a new clock leaves the bit under way as it was", LINUART,
          "        if (s->booked[slot] != NOTHING)\n"
          "            f2mc8_book",
          "        if (s->booked[slot] == 0)\n"
          "            f2mc8_book"),
    Fault("a byte takes the new format in the middle", LINUART,
          "    const uint32_t length = length_of(s->format);\n"
          "    const uint32_t stop",
          "    s->format = s->scr & FORMAT;\n"
          "    const uint32_t length = length_of(s->format);\n"
          "    const uint32_t stop"),
    Fault("mode 2 is taken for mode 0", LINUART,
          "#define SMR_UNBUILT 0xF2u",
          "#define SMR_UNBUILT 0x72u"),
    Fault("a program can send a LIN break", LINUART,
          "#define ECCR_ZERO 0xC4u",
          "#define ECCR_ZERO 0x84u"),
    Fault("a disturbed byte isn't marked", LINUART,
          "    if ((value & (REST | UPCL)) && is_busy(s))",
          "    if ((value & (REST | UPCL)) && is_busy(s) && m == NULL)"),
    Fault("a software reset leaves a byte in TDR", LINUART,
          "~(ERRORS | RDRF)) | TDRE);",
          "~(ERRORS | RDRF)));"),
    Fault("a software reset lets reception go on", LINUART,
          "        s->sending = 0;\n"
          "        await_edge(s);",
          "        s->sending = 0;"),
    Fault("RXE at 0 doesn't end the byte", LINUART,
          "    if (changed & RXE) {\n"
          "        await_edge(s);",
          "    if (changed & RXE) {\n"
          "        if (value & RXE)\n"
          "            await_edge(s);"),
    Fault("a good byte clears FRE", LINUART,
          "    if (!stop)\n"
          "        s->ssr |= FRE;",
          "    s->ssr = (uint8_t)(stop ? s->ssr & ~FRE : s->ssr | FRE);"),
    Fault("a good byte clears PE", LINUART,
          "        s->ssr |= PE;\n",
          "        s->ssr |= PE;\n"
          "    else\n"
          "        s->ssr &= (uint8_t)~PE;\n"),
    Fault("a good byte clears ORE", LINUART,
          "        s->ssr |= ORE;\n",
          "        s->ssr |= ORE;\n"
          "    else\n"
          "        s->ssr &= (uint8_t)~ORE;\n"),
    Fault("the parity bit shows in RDR", LINUART,
          "if (place < 2 + length)\n",
          "if (place <= 2 + length && place < 10)\n"),
    Fault("a new clock moves only the sender", LINUART,
          "    for (slot = 0; slot < SLOTS_USED; slot++)",
          "    for (slot = 0; slot < RECEIVE; slot++)"),
    Fault("a longer reload value restarts the count", LINUART,
          "    if (c->loaded >= now) {",
          "    if (c->loaded >= now || new > old) {\n"
          "        c->loaded = now;"),
    Fault("a new rate isn't marked while receiving", LINUART,
          "    if (reload != s->reload && is_busy(s))",
          "    if (reload != s->reload && s->sending)"),
    Fault("a new length isn't marked before RDR was read", LINUART,
          " || ((changed & CL) && (s->ssr & RDRF))",
          ""),
    Fault("a byte that waits doesn't count as disturbed", LINUART,
          "return s->sending || !(s->ssr & TDRE) ||",
          "return s->sending ||"),
    Fault("a sample sees what changes at its moment", LINUART,
          "sample_edge(s, s->taken) <= edge) {\n"
          "        s->taken++;\n"
          "        s->highs += s->level",
          "sample_edge(s, s->taken) < edge) {\n"
          "        s->taken++;\n"
          "        s->highs += s->level"),
    Fault("a start bit at the moment of the last sample is lost", LINUART,
          "            s->fell = 1; ",
          "            s->fell = 0; "),
    Fault("a start bit is seen by a cycle that begins with it", LINUART,
          "fall(s, edge_now(m) + 1);",
          "fall(s, f2mc8_edges(m, MCLK, time_ps - 1) + 1);"),
    Fault("a byte loses bit 7 when it is written", LINUART,
          " | (value & (uint8_t)(0xFFu << length_of(s->scr)));",
          ";"),
    Fault("bit 7 gets into the parity bit", LINUART,
          "s->to_send & ((1u << length) - 1);",
          "s->to_send;"),
    Fault("sending with a v below 4 isn't marked", LINUART,
          "    if (s->reload < LEAST) ",
          "    if (s->reload == 0) "),
    Fault("SIOP is what was written", LINUART,
          "        return (uint8_t)((s->escr & ~SIOP) |",
          "        return (uint8_t)(s->escr |"),
    Fault("a line that floats until a sample is low for it", LINUART,
          "    if (s->place != 0 && s->level != F2MC8_FLOATING)\n",
          "    if (s->place != 0)\n"),
    Fault("an edge at the last sample of a data bit is a start bit later", LINUART,
          "    s->fell = 0;\n",
          ""),
    Fault("REST keeps the samples that a bit already has", LINUART,
          "        load(&s->receive, s->reload, edge_now(m));\n        begin_bit(s);\n",
          "        load(&s->receive, s->reload, edge_now(m));\n"),
    Fault("the receiver hears a byte with RXE at 0", LINUART,
          "f2mc8_listen(m, u, LINUART_SIN, value & RXE);", "f2mc8_listen(m, u, LINUART_SIN, true);"),
]

FOR_FLASH = [
    # Jobs
    Fault("a byte replaces the old one", FLASH, "m->mem[addr] &= s->value;",
          "m->mem[addr] = s->value;"),
    Fault("a byte is programmed at once", FLASH, "possible && !fails ? program_time(m) : LONGEST_PROGRAM);",
          "possible && !fails ? 1 : LONGEST_PROGRAM);"),
    Fault("a 1 over a 0 ends like any other", FLASH, "if (!possible) {  ",
          "if (!possible && false) {  "),
    Fault("a byte that is given up sets PGMEND", FLASH, "~(job == A_PROGRAM ? PGMEND :",
          "~(job == A_PROGRAM ? 0u :"),
    Fault("sectors take the time of one", FLASH, "time += (area.last", "time = (area.last"),
    Fault("the bytes before an erase take no time", FLASH,
          "time += (area.last - area.first + 1) * program_time(m);",
          "time += 0 * (area.last - area.first + 1) * program_time(m);"),
    Fault("the big sector takes as long as a small one", FLASH, "time += n == 2 ?", "time += n == 3 ?"),
    Fault("seeded times are the slowest", FLASH, "m->flash_time == F2MC8_FLASH_SLOWEST",
          "m->flash_time != F2MC8_FLASH_TYPICAL"),
    Fault("RDY is late by an edge", FLASH, "f2mc8_now(m)) + 2));", "f2mc8_now(m)) + 3));"),
    Fault("no time to name more sectors", FLASH, "(35u * US)", "(1u * US)"),
    Fault("another sector doesn't begin the time again", FLASH,
          "if (s->job == A_WINDOW)\n            s->ends = f2mc8_now(m) + WINDOW;",
          "if (s->job == A_WINDOW)\n            ;"),
    Fault("an erased sector counts as written", FLASH,
          "m->info[at] &= (uint8_t)~F2MC8_MEM_WRITTEN;", ""),
    Fault("an erased sector stays unknown", FLASH,
          "f2mc8_know(m, at);", ""),
    Fault("erasing all sets ERSEND", FLASH, "if (job == A_CHIP_ERASE)\n            s->fsr4 |= CEREND;",
          "if (false)\n            s->fsr4 |= CEREND;"),
    Fault("the end of a job isn't RDYIRQ", FLASH, "s->fsr |= RDYIRQ;", ""),
    Fault("the end of a job asks for nothing", FLASH,
          "leave_job(m, s);\n    look_at_requests(m, u, s);", "leave_job(m, s);"),
    Fault("the bank goes on showing its status", FLASH,
          "    m->flash_busy = false;\n    open_banks(m, s->shows, true);\n    s->shows = 0;",
          "    open_banks(m, s->shows, true);"),
    # Commands
    Fault("any address will do for the first byte", FLASH,
          "if (at_aaa && value == 0xAA)\n            return does(w, GO_ON, UNLOCKING);",
          "if (value == 0xAA)\n            return does(w, GO_ON, UNLOCKING);"),
    Fault("a sequence can change the bank", FLASH, "step != BYPASS && side != s->side", "false"),
    Fault("no lock of the sectors", FLASH, "s->enabled & ~s->locked & needed", "s->enabled & needed"),
    Fault("SA0 needs no SA1", FLASH, "needed |= SA(0) | SA(1);", "needed |= 0;"),
    Fault("a swap needs only its own sector", FLASH, "    if (m->swapped)\n        needed = SECTORS;",
          "    if (m->swapped && false)\n        needed = SECTORS;"),
    Fault("no protection", FLASH, "== PROTECTED;", "== PROTECTED && false;"),
    Fault("protection stops the chip erase", FLASH, "if (act != ERASE_CHIP && is_protected(m))",
          "if (is_protected(m))"),
    Fault("WRE is ignored", FLASH, "if (!(s->fsr & WRE))", "if (false)"),
    Fault("two bytes at once are taken", FLASH, "if (w->flash_act != NOTHING)", "if (false)"),
    Fault("a reset command ends any job", FLASH, "if (s->hung && value == 0xF0)",
          "if (value == 0xF0)"),
    Fault("a reset command leaves the bypass", FLASH,
          "        s->step = s->bypass ? BYPASS : READY;\n        s->cleared",
          "        s->step = READY;\n        s->cleared"),
    Fault("suspending is ignored", FLASH, "return refuse(w, F2MC8_STOP_UNBUILT, 0);\n    return ignore",
          "return ignore(m, w, F2MC8_FLASH_IS_BUSY, s->step);\n    return ignore"),
    # What a cleared flag, a failing job and the strict rules add
    Fault("a cleared flag disables nothing", FLASH, "act != ADD_SECTOR && s->cleared",
          "act != ADD_SECTOR && s->cleared && false"),
    Fault("a rule that is off stops too", ACCESS, "!(m->strict >> (rule - 1) & 1) || ", ""),
    Fault("SWRE0 before WRE is no rule", FLASH, "value && !(s->fsr & WRE) &&", "false &&"),
    Fault("a reset command needs no sector", FLASH,
          "f2mc8_breaks(m, w, F2MC8_STRICT_RESET_NOT_ENABLED))",
          "false && f2mc8_breaks(m, w, F2MC8_STRICT_RESET_NOT_ENABLED))"),
    Fault("SWRE0 may close on a running job", FLASH, "(s->enabled & ~value) &&",
          "(s->enabled & ~value) && false &&"),
    Fault("a command may wait for ever", FLASH, "#define CONTINUOUS 100u", "#define CONTINUOUS 1000000u"),
    Fault("an interrupt doesn't break a command", FLASH, "(m->interrupts != s->interrupts ||",
          "(false ||"),
    Fault("the swap may change with PGMEND's request on", FLASH,
          "(s->fsr2 & (PEIEN | PTIEN | EEIEN | ETIEN))", "(s->fsr2 & (PTIEN | EEIEN | ETIEN))"),
    Fault("PLLC may be written in PLL mode", CLOCKS,
          "f2mc8_breaks(m, w, F2MC8_STRICT_PLLC_IN_PLL_MODE))",
          "false && f2mc8_breaks(m, w, F2MC8_STRICT_PLLC_IN_PLL_MODE))"),
    Fault("a failure is for any byte", FLASH, "|| m->fail_program == addr + 1u;",
          "|| m->fail_program != 0;"),
    Fault("a program fails again and again", FLASH, "m->fail_program = 0;", ""),
    Fault("an erase that fails is as quick as usual", FLASH, "m->flash_time = F2MC8_FLASH_SLOWEST;", ""),
    Fault("the flag of a failure comes with HANG", FLASH, "due_ps) + 2));", "due_ps) + 0));"),
    Fault("a hung erase doesn't show what it erases", FLASH, "SERS) | (s->hung ? HANG : 0);",
          "SERS);"),
    Fault("a failed erase leaves ERSEND up", FLASH, "job == AN_ERASE ? ERSEND : 0",
          "job == AN_ERASE ? 0 : 0"),
    Fault("a failed chip erase leaves CEREND up", FLASH, "s->fsr4 &= (uint8_t)~CEREND;",
          "s->fsr4 &= 0xFFu;"),
    Fault("a job that fails spoils nothing", FLASH,
          "spoil(m, s, job);\n        f2mc8_assume(m, ASSUME_FAILED_JOB);",
          "f2mc8_assume(m, ASSUME_FAILED_JOB);"),
    # Status
    Fault("DQ7 isn't inverted", FLASH, "~s->value & DQ7", "s->value & DQ7"),
    Fault("DQ6 stands still", FLASH, "s->toggles ^= DQ6 | DQ2;", "s->toggles ^= DQ2;"),
    Fault("DQ2 toggles in every sector", FLASH, "erases_it ? s->toggles : m->mem[addr]",
          "erases_it ? s->toggles : s->toggles"),
    Fault("DQ5 is never 1", FLASH, "value |= DQ5;", "value |= 0;"),
    Fault("DQ3 is 1 in the window", FLASH, "if (s->job == AN_ERASE || s->job == A_CHIP_ERASE)",
          "if (s->job != A_PROGRAM)"),
    Fault("code in the busy bank runs", FLASH, "return !code || refuse(w, F2MC8_STOP_FLASH_BUSY, 0);",
          "return !code || w != NULL;"),
    # The swap
    Fault("a swap leaves the marks behind", FLASH,
          "exchange(m->info, SWAPPED_FIRST, TOP_FIRST, SWAPPED_SIZE);", ""),
    Fault("a swap leaves the unknown bytes behind", FLASH,
          "exchange(m->is_unknown, SWAPPED_FIRST / 8, TOP_FIRST / 8, SWAPPED_SIZE / 8);", ""),
    Fault("a reset leaves the swap", FLASH, "        f2mc8_assume(m, ASSUME_CUT);\n    }\n    swap(m, false);",
          "        f2mc8_assume(m, ASSUME_CUT);\n    }"),
    # Cuts
    Fault("a cut leaves the byte as it was meant", FLASH,
          "    const uint32_t kind = m->unknown_kind;", "    const uint32_t kind = F2MC8_UNKNOWN_INTENDED;"),
    Fault("a cut leaves an erased byte written", FLASH,
          "        m->mem[addr] = 0xFF;\n        written = 0;", "        m->mem[addr] = 0xFF;"),
    Fault("a cut reaches all sectors", FLASH, "(s->sectors & SA(n)) && addr <= area.last;",
          "addr <= area.last;"),
    Fault("a changing byte stays the same", FLASH,
          "return f2mc8_is_changing(m, addr) ? by_chance(m, addr) : m->mem[addr];",
          "return m->mem[addr];"),
    Fault("nobody asks about an unknown byte", FLASH,
          "return !f2mc8_is_unknown(m, addr) || !f2mc8_stops(m, w, F2MC8_STOP_FLASH_UNKNOWN);",
          "return true;"),
    Fault("a cut isn't recorded", FLASH, "tell_log(m, F2MC8_FLASH_CUT, job",
          "if (false) tell_log(m, F2MC8_FLASH_CUT, job"),
    # Registers
    Fault("flags can be set", FLASH, "(old & value & flags)", "((old | 0xFF) & value & flags)"),
    Fault("a read-modify-write clears the flags of FSR2", FLASH, "s->fsr2 | (rmw ? FSR2_FLAGS : 0)",
          "s->fsr2"),
    Fault("a 0 in SWRE0 holds nothing", FLASH, "s->locked |= (uint8_t)(~value & SECTORS);", ""),
    Fault("PGMS is 1 with a slow machine clock", FLASH, "m->whole > US ? 0 : PGMS", "PGMS"),
    Fault("CERS and SERS are swapped", FLASH, "? CERS : SERS", "? SERS : CERS"),
    # Around it
    Fault("a changing start is started", CPU,
          "    if (m->mode != 0 || is_changing_start(m)) {", "    if (m->mode != 0) {"),
    Fault("a lost trim starts", CPU, "    } else if (!has_trim) {", "    } else if (!has_trim && false) {"),
    Fault("a vector may be a status", CPU, "(!is_flash(m, addr) || f2mc8_admit_flash_read(m, w, addr, true))",
          "true"),
    Fault("cancel takes the changes of all pins", PINS, "if (p->queue[p->queue_first + i].pin != pin)",
          "if (false)"),
    Fault("cancel forgets nothing", PINS, "    p->queue_count = kept;\n", ""),
]

FAULTS = [(fault, PROCESSOR) for fault in IN_THE_PROCESSOR]
FAULTS += [(fault, AROUND) for fault in AROUND_IT]
FAULTS += [(fault, AROUND) for fault in IN_THE_PORTS]
FAULTS += [(fault, INSIDE) for fault in SEEN_FROM_C]
FAULTS += [(fault, AROUND) for fault in IN_THE_CLOCKS]
FAULTS += [(fault, TIMERS) for fault in IN_THE_TIMERS + WITH_A_DEVICE]
FAULTS += [(fault, AROUND) for fault in IN_SYSC]
FAULTS += [(fault, UART) for fault in IN_THE_UART_SIO]
FAULTS += [(fault, LIN_UART) for fault in IN_THE_LIN_UART]
FAULTS += [(fault, IN_FLASH) for fault in FOR_FLASH]
FAULTS += [(fault, ("pair tests",)) for fault in [
    Fault("a pair runs a little too far", MACHINE,
          ".until_ps = until_ps", ".until_ps = until_ps + 100000000u"),
    Fault("a pair doesn't take the log at the end of a step", MACHINE,
          "F2MC8_STOP_TIME || m->log_count != 0", "F2MC8_STOP_TIME"),
    Fault("a pair runs past a log left in the core", MACHINE,
          "if (m->log_count != 0)\n        return 2;", ""),
    Fault("a pair misses a stop without a log", MACHINE,
          "stop->reason != F2MC8_STOP_TIME || m->log_count != 0", "m->log_count != 0"),
]]


class Broken(Exception):
    """The fault or a check didn't work as it should."""


def build(folder, fault=None, c_tests=(), sound=None):
    """Copy the sources into `folder`, plant the fault and return the library's path.

    c_tests: build these as well.
    sound: a folder that build has made without a fault. The copy is made from it, so that
    only what the fault changes is compiled.
    """
    if sound:
        shutil.copytree(sound, folder)  # with the times of the files, which make goes by
    else:
        for name in ("src", "include", "isa", "tools", "tests"):
            shutil.copytree(ROOT / name, folder / name)
        shutil.copy(ROOT / "Makefile", folder)
    if fault:
        path = folder / fault.file
        text = path.read_text(encoding="utf-8")
        if text.count(fault.old) != 1:
            raise Broken(f"{text.count(fault.old)} places in {fault.file} for: {fault.old}")
        path.write_text(text.replace(fault.old, fault.new), encoding="utf-8")
    command = ["make", "-s", "CFLAGS=-O1", f"PYTHON={sys.executable}", "build/planted/libf2mc8.so"]
    command += [f"build/planted/{name}" for name in c_tests]
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if result.returncode:
        raise Broken(f"it doesn't build:\n{result.stderr}")
    return folder / "build/planted/libf2mc8.so"


def fails_an_assertion(result):
    """An assertion in the library is a catch as well."""
    return result.returncode == -signal.SIGABRT and "Assertion" in result.stderr


def c_tests_catch(names, library):
    """The same for test programs, which build put next to the library."""
    for name in names:
        try:
            result = subprocess.run([library.parent / name], capture_output=True, text=True,
                                    timeout=300)
        except subprocess.TimeoutExpired:
            raise Broken(f"{name} didn't end: plant a fault that doesn't hang") from None
        if result.returncode == 0:
            continue
        if not fails_an_assertion(result) and (result.returncode != 1 or not result.stderr):
            raise Broken(f"{name} ended with {result.returncode}:\n{result.stderr[-2000:]}")
        return result.stderr
    return None


def runs(method, file=None):
    """The arguments of each run of Python that a fault in the file goes through, in order.

    The tests that FIRST has for the file run one module at a time, then the whole method.
    """
    whole = METHODS[method]
    options = [name for name in whole if not name.startswith("tests.")]
    return [[*options, name] for name in FIRST.get(file, ()) if name in whole] + [whole]


def objection(method, arguments, library):
    """What one run of `method` says against the library, or None."""
    try:
        result = subprocess.run(
            [sys.executable, "-B", *arguments],
            cwd=ROOT,
            env={**os.environ, "F2MC8_LIBRARY": str(library)},
            capture_output=True,
            text=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        raise Broken(f"{method} didn't end: plant a fault that doesn't hang") from None
    if result.returncode == 0:
        return None
    text = result.stdout + result.stderr
    if fails_an_assertion(result):
        return text
    # A tool that couldn't run hasn't caught anything.
    signs = ("cases differ",) if method == "comparison" else ("FAILED (",)
    if result.returncode != 1 or not any(sign in text for sign in signs):
        raise Broken(f"{method} ended with {result.returncode}:\n{text[-2000:]}")
    return text


def catches(method, library, file):
    """What `method` says against the library with a fault in the file, or None."""
    if method in C_TESTS:
        return c_tests_catch(C_TESTS[method], library)
    for arguments in runs(method, file):
        said = objection(method, arguments, library)
        if said:
            return said
    return None


def check_modules():
    """Stop if a module of tests is neither in METHODS nor in LEFT_OUT."""
    used = [".".join(name.split(".")[:2]) for arguments in METHODS.values() for name in arguments]
    forgotten = [f"tests.{path.stem}" for path in sorted((ROOT / "tests").glob("test_*.py"))
                 if f"tests.{path.stem}" not in (*used, *LEFT_OUT)]
    if forgotten:
        sys.exit(f"neither in METHODS nor in LEFT_OUT of tests/faults.py: {', '.join(forgotten)}")


def check_without_a_fault(chosen, library):
    """Stop unless every run that these faults go through passes against a sound library.

    A run that fails anyway, such as that of a module which needs another one before it,
    would seem to catch each fault.
    """
    needed = []
    for number in chosen:
        fault, methods = FAULTS[number - 1]
        for method in methods:
            if method in METHODS:
                needed.append((method, METHODS[method]))
                needed += [(method, arguments) for arguments in runs(method, fault.file)]
    for n, (method, arguments) in enumerate(needed):
        if (method, arguments) in needed[:n]:
            continue
        said = objection(method, arguments, library)
        if said:
            sys.exit(f"{method} fails without a fault, run as {' '.join(arguments)}:\n{said}")
    for method, names in C_TESTS.items():
        said = c_tests_catch(names, library)
        if said:
            sys.exit(f"{method} fails without a fault:\n{said}")


def numbers_of(text):
    """The faults that text such as "7,20-31,src/pins.c" names, for the option --only."""
    found = set()
    for name in text.split(","):
        first, _, last = name.partition("-")
        if first.isdecimal() and (last or first).isdecimal():
            found.update(range(int(first), int(last or first) + 1))
        else:
            in_it = [n for n, (fault, _) in enumerate(FAULTS, 1) if fault.file == name]
            if not in_it:
                raise argparse.ArgumentTypeError(f"no fault is planted in {name!r}")
            found.update(in_it)
    if not found or min(found) < 1 or max(found) > len(FAULTS):
        raise argparse.ArgumentTypeError(f"the faults have the numbers 1 to {len(FAULTS)}")
    return sorted(found)


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.faults")
    parser.add_argument("--part", type=part_of, default=(1, 1), help="such as 1/2")
    parser.add_argument("--only", type=numbers_of, help="such as 7, 20-31 or src/pins.c, or several")
    options = parser.parse_args()

    part, parts = options.part
    wanted = options.only or range(1, len(FAULTS) + 1)
    chosen = [number for number in wanted if number % parts == part % parts]

    check_modules()
    with tempfile.TemporaryDirectory(prefix="f2mc8-faults-") as folder:
        try_all(chosen, Path(folder), len(wanted) == 1)


def try_all(chosen, folder, in_full):
    """Try the faults with these numbers, in folders inside `folder`, and print the results.

    in_full: also print what each method says.
    """
    sound = folder / "none"
    library = build(sound, c_tests=C_TESTS["C tests"])
    check_without_a_fault(chosen, library)

    survived, broken = [], []
    caught_by = dict.fromkeys((*METHODS, *C_TESTS), 0)
    for number in chosen:
        fault, methods = FAULTS[number - 1]
        copy = folder / "copy"
        try:
            c_tests = [name for method in methods for name in C_TESTS.get(method, ())]
            library = build(copy, fault, c_tests, sound)
            answers = {method: catches(method, library, fault.file) for method in methods}
        except Broken as error:
            broken.append(number)
            print(f"{number:3} {fault.what}: NO RESULT, {error}", flush=True)
            continue
        finally:
            shutil.rmtree(copy, ignore_errors=True)
        caught = [method for method in methods if answers[method]]
        for method in caught:
            caught_by[method] += 1
        if not caught:
            survived.append(number)
        print(f"{number:3} {fault.what}: {' and '.join(caught) or 'SURVIVED'}", flush=True)
        if in_full:
            for method in caught:
                print(f"--- {method}\n{answers[method]}")

    totals = ", ".join(f"{number} by the {method}" for method, number in caught_by.items())
    print(f"{len(chosen) - len(survived) - len(broken)} of {len(chosen)} faults caught: {totals}")
    if survived or broken:
        sys.exit(f"not caught: {survived}, no result: {broken}")


if __name__ == "__main__":
    main()
