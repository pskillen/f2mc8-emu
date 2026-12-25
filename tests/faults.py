"""Plants one fault at a time in a copy of the C library and says what catches it.

    python3 -m tests.faults                 all of them
    python3 -m tests.faults --part 1/2      one of 2 equal parts, on its own
    python3 -m tests.faults --only 7        one of them, with what it was caught by

A fault in the processor must be caught by the instruction cases in tests/cases or by
the comparison with the second model (tests/compare.py). Both run on a processor
alone, a step at a time, so they can't see the chip around it or f2mc8_run: a fault
there must be caught by the other tests.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

from tests.compare import part_of

ROOT = Path(__file__).resolve().parent.parent
CPU, MACHINE, ACCESS, HEADER = "src/cpu.c", "src/machine.c", "src/access.c", "src/machine.h"
CHIP, ISA = "src/chips/mb95630h.c", "isa/f2mc8fx.toml"

METHODS = {
    "cases": ["-m", "unittest", "tests.test_instruction_cases.InstructionCasesTest.test_cases"],
    "comparison": ["-m", "tests.compare", "--steps", "200000"],
    "other tests": ["-m", "unittest", "tests.test_machine", "tests.test_running"],
}
PROCESSOR = ("cases", "comparison")
AROUND = ("other tests",)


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
    Fault("a write to 0078 loses DP", ACCESS, "        m->psh = value;\n        return;",
          "        m->psh = value & 0xF8;\n        return;"),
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
          "m->levels[n] < limit) {\n            best = n;\n            limit = m->levels[n];",
          "m->levels[n] < limit) {\n            best = n;\n            limit = m->levels[n] + 1u;"),
    Fault("a level equal to IL is taken", CPU,
          "m->levels[n] < limit) {", "m->levels[n] <= limit) {"),
    Fault("I is ignored", CPU, "m->requests == 0 || !(ccr & CCR_I)", "m->requests == 0"),
    Fault("request 23 is never seen", CPU, "for (n = 0; n < REQUESTS; n++) {",
          "for (n = 0; n < REQUESTS - 1; n++) {"),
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
          "(CCR_I | CCR_IL)) &&\n        request_taken(m, m->ccr_before) != request)",
          "(CCR_I | CCR_IL)))"),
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
          "        assume(&w, ASSUME_MODE_BYTE);\n    }",
          "    }\n    assume(&w, ASSUME_MODE_BYTE);"),
    Fault("a new DP is marked at R0 to R7", CPU, "if ((m->psh ^ m->psh_before) >> PSH_RP_SHIFT)",
          "if (m->psh != m->psh_before)"),
    Fault("the bank that RETI brings back is marked", CPU,
          "rows[w->info.opcode].op == OP_RETURN_INTERRUPT ? m->psh : psh", "psh"),
    # Reset and counts
    Fault("a reset leaves IL at 0", HEADER, "#define CCR_RESET CCR_IL", "#define CCR_RESET 0x00u"),
    Fault("a reset leaves SP alone", CPU, "m->a = m->t = m->ix = m->ep = m->sp = 0;",
          "m->a = m->t = m->ix = m->ep = 0;"),
    Fault("a reset doesn't read the mode byte first", CPU,
          "    m->mode = read_byte(m, &w, MODE_ADDRESS, false);\n"
          "    m->pc = read_word(m, &w, 0xFFFE, 0xFFFF);",
          "    m->pc = read_word(m, &w, 0xFFFE, 0xFFFF);\n"
          "    m->mode = read_byte(m, &w, MODE_ADDRESS, false);"),
    Fault("mode bytes 01 to FE start", CPU, "if (m->mode != 0) {", "if (m->mode == 0xFF) {"),
    Fault("the I/O area ends at 1000", CPU, "addr >= 0x0F80 && addr < 0x1000",
          "addr >= 0x0F80 && addr <= 0x1000"),
    Fault("the total of cycles forgets resets and entries", CPU, "    m->cycles += cycles;",
          "    m->cycles += kind == F2MC8_STEP_INSTRUCTION ? cycles : 0;"),
]

AROUND_IT = [
    Fault("a run goes one step past its cycle limit", CPU,
          "m->cycles - first_cycle >= limits.max_cycles",
          "m->cycles - first_cycle > limits.max_cycles"),
    Fault("a breakpoint ignores the stack pointer", CPU,
          "(!(limits.flags & F2MC8_RUN_STOP_SP) || m->sp == limits.stop_sp)", "true"),
    Fault("a push at the stack floor stops", CPU, "if (addr < m->stack_floor)",
          "if (addr <= m->stack_floor)"),
    Fault("the mark for H is lost", CPU, "        assume(w, m->h_doubt);", "        (void)w;"),
    Fault("PDR0 and DDR0 change places", CHIP, "0xFF, 0x00, 0x0000, 0x0001}",
          "0xFF, 0x00, 0x0001, 0x0000}"),
    Fault("ILR0 is 00 after a reset", CHIP, 'R(0x0079, "ILR0", 0xFF)', 'R(0x0079, "ILR0", 0x00)'),
    Fault("a pin reset clears WATR", CHIP, 'KEPT(0x0005, "WATR", 0xFF, 0xFF)',
          'KEPT(0x0005, "WATR", 0xFF, 0x00)'),
    Fault("the MB95F636K has 2 KB of RAM", CHIP, 'MEMBER("mb95f636k", 0x048F',
          'MEMBER("mb95f636k", 0x088F'),
    Fault("P12 is driven high", CHIP, "{'1', 0xFF, 0x04,", "{'1', 0xFF, 0x00,"),
    Fault("reading a pin gives the data bit", ACCESS, "        if (rmw)\n            return true;",
          "        if (rmw || w != NULL)\n            return true;"),
    Fault("a write to flash is lost without a word", ACCESS,
          "    case F2MC8_MEM_FLASH:\n        w->reason = F2MC8_STOP_UNBUILT;\n"
          "        return false;",
          "    case F2MC8_MEM_FLASH:\n        return true;"),
    Fault("log entries are stamped with extras in both counts", ACCESS,
          "entry->cycles = m->cycles;", "entry->cycles = m->cycles_with_extras;"),
]

FAULTS = [(fault, PROCESSOR) for fault in IN_THE_PROCESSOR]
FAULTS += [(fault, AROUND) for fault in AROUND_IT]


class Broken(Exception):
    """The fault or a check didn't work as it should."""


def build(folder, fault=None):
    """Copy the sources into `folder`, plant the fault and return the library's path."""
    for name in ("src", "include", "isa", "tools"):
        shutil.copytree(ROOT / name, folder / name)
    shutil.copy(ROOT / "Makefile", folder)
    if fault:
        path = folder / fault.file
        text = path.read_text(encoding="utf-8")
        if text.count(fault.old) != 1:
            raise Broken(f"{text.count(fault.old)} places in {fault.file} for: {fault.old}")
        path.write_text(text.replace(fault.old, fault.new), encoding="utf-8")
    command = ["make", "-s", "CFLAGS=-O1", f"PYTHON={sys.executable}", "build/libf2mc8.so"]
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if result.returncode:
        raise Broken(f"it doesn't build:\n{result.stderr}")
    return folder / "build/libf2mc8.so"


def catches(method, library):
    """What `method` says against the library, or None if it has no objection."""
    result = subprocess.run(
        [sys.executable, "-B", *METHODS[method]],
        cwd=ROOT,
        env={**os.environ, "F2MC8_LIBRARY": str(library)},
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode == 0:
        return None
    text = result.stdout + result.stderr
    # A tool that couldn't run hasn't caught anything.
    signs = ("cases differ",) if method == "comparison" else ("FAILED (",)
    if result.returncode != 1 or not any(sign in text for sign in signs):
        raise Broken(f"{method} ended with {result.returncode}:\n{text[-2000:]}")
    return text


def main():
    parser = argparse.ArgumentParser(prog="python3 -m tests.faults")
    parser.add_argument("--part", type=part_of, default=(1, 1), help="such as 1/2")
    parser.add_argument("--only", type=int, help="the number of one fault")
    options = parser.parse_args()

    part, parts = options.part
    chosen = [number for number in range(1, len(FAULTS) + 1) if number % parts == part % parts]
    if options.only is not None:
        chosen = [options.only]

    with tempfile.TemporaryDirectory(prefix="f2mc8-faults-") as folder:
        library = build(Path(folder) / "none")
        for method in METHODS:
            objection = catches(method, library)
            if objection:
                sys.exit(f"{method} fails without a fault:\n{objection}")

    survived, broken = [], []
    caught_by = dict.fromkeys(METHODS, 0)
    for number in chosen:
        fault, methods = FAULTS[number - 1]
        with tempfile.TemporaryDirectory(prefix="f2mc8-faults-") as folder:
            try:
                library = build(Path(folder) / "copy", fault)
                answers = {method: catches(method, library) for method in methods}
            except Broken as error:
                broken.append(number)
                print(f"{number:3} {fault.what}: NO RESULT, {error}", flush=True)
                continue
        caught = [method for method in methods if answers[method]]
        for method in caught:
            caught_by[method] += 1
        if not caught:
            survived.append(number)
        print(f"{number:3} {fault.what}: {' and '.join(caught) or 'SURVIVED'}", flush=True)
        if options.only is not None:
            for method in caught:
                print(f"--- {method}\n{answers[method]}")

    totals = ", ".join(f"{number} by the {method}" for method, number in caught_by.items())
    print(f"{len(chosen) - len(survived) - len(broken)} of {len(chosen)} faults caught: {totals}")
    if survived or broken:
        sys.exit(f"not caught: {survived}, no result: {broken}")


if __name__ == "__main__":
    main()
