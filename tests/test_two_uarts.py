"""The LIN-UART and the UART/SIO at work together, each with the other at the end of its line.

The times are worked out here from the pages of MN702-00009, as in the tests of each block alone. A
bit of the LIN-UART takes v + 1 cycles of the machine clock (p. 215), one of the UART/SIO 4 * BRSR0
* the prescaler (p. 488). All of this is at 16 MHz.
"""

import unittest

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from tests.test_linuart import CYCLE, FRE, RDRF, SAMPLES, SOE, TBI, TDRE, US, fast, levels_of
from tests.test_timers_and_uart import Holder
from tests.test_uartsio import BITS, BRGE, FER, RERC, RXE, TXE, TXOE
from tests.test_uartsio import RDRF as RDRF0
from tests.test_uartsio import TDRE as TDRE0

# v, BRSR0 and PSS in PSSR0, and the cycles that a bit takes in each
RATES = {9600: (1666, 208, 1, 1667, 1664), 38400: (416, 104, 0, 417, 416)}


def wired(rate, bit=None):
    """A bench with both UARTs on at this rate, or the LIN-UART with bits of so many cycles."""
    v, brs, pss, *_ = RATES[rate]
    bench = fast(v if bit is None else bit - 1)
    bench.wire("P03", "P16")
    bench.wire("P15", "P04")
    for n in range(8):
        bench.pin(f"P1{n}").pull(1)
    for name, value in (("SMC10", BITS[8]), ("BRSR0", brs), ("PSSR0", BRGE | pss),
                        ("SMC20", TXOE | RERC | RXE | TXE)):
        bench.write(name, value)
    bench.idle(2 * (brs << pss))  # p. 467: the UART/SIO has to see the line high first
    return bench


PROGRAM = """
        .org 0x9000
start:  MOVW SP,#0x0480
        MOV 0x06,#0x60          ; PLLC: four times the main CR clock
        MOV 0x07,#0x1C          ; SYCC: change to the PLL
ready:  MOV A,0x07
        AND A,#0xE0
        CMP A,#0xE0
        BNE ready
        MOV A,#0x10
        MOV 0x0FC3,A            ; AIDRL: P04 is a digital input
        MOVW A,#{v}
        MOVW 0x0FBC,A           ; BGR1 and BGR0
        MOV 0x51,#0x01          ; SMR: SOT is an output
        MOV A,#{brs}
        MOV 0x0FBF,A            ; BRSR0
        MOV A,#{pssr}
        MOV 0x0FBE,A            ; PSSR0
        MOV 0x56,#0x0C          ; SMC10: 8 bits
        MOV 0x57,#0x78          ; SMC20: TXOE, RERC, RXE, TXE
        MOVW IX,#data
        MOVW EP,#0x0100
        MOVW A,#1000
pause:  DECW A                  ; until both have seen the lines high
        BNE pause
        MOV 0x50,#0x13          ; SCR: 8 bits, both directions
loop:   BBC 0x52:3,take         ; TDRE
        MOVW A,IX
        MOVW A,#end
        CMPW A
        BEQ take
        MOV A,@IX+0
        MOV 0x53,A
        INCW IX
take:   BBC 0x52:4,echo         ; RDRF
        MOV A,0x53
        MOV @EP,A
        INCW EP
echo:   BBC 0x58:2,loop         ; RDRF of the UART/SIO, which sends each byte back, plus 1
        MOV A,0x5A
        INCW A
        MOV 0x59,A
        JMP loop
data:   .db {data}
end:
        .org 0xFFFD
        .db 0
        .dw start
"""


class BothTest(unittest.TestCase):
    def test_a_program_that_answers_itself(self):
        """Bytes without a gap go one way while others come back."""
        data = bytes((0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80, 0x37, 0xC2))
        for rate, (v, brs, pss, bit, bit0) in RATES.items():
            with self.subTest(rate=rate):
                m = Machine(image=assemble(PROGRAM.format(
                    v=v, brs=brs, pssr=BRGE | pss, data=", ".join(map(str, data)))))
                m.wire("P03", "P16")
                m.wire("P15", "P04")
                m.record_pins("P03", "P15")
                m.run_for(ms=1 + (len(data) + 2) * 10_000 / rate)
                self.assertEqual(bytes(m.ram[0x100:m.reg.ep]),
                                 bytes((byte + 1) & 0xFF for byte in data))
                for pin, length, sent in (("P03", bit, data),
                                          ("P15", bit0, [(byte + 1) & 0xFF for byte in data])):
                    moves = [(c.time_ps, c.level) for c in m.log if c.pin == pin]
                    self.assertEqual(moves.pop(0)[1], 1)  # the output is switched on
                    times = [time for time, level in moves]
                    if pin == "P03":  # one row of bits
                        row = [level for byte in sent for level in levels_of(byte)]
                        self.assertEqual(moves, [
                            (times[0] + n * length * CYCLE, level) for n, level in enumerate(row)
                            if n == 0 or level != row[n - 1]])
                    self.assertEqual(len(times) % 2, 0)
                self.assertFalse(set(m.assumed) & {35, 36, 38, 39, 41, 42})
                self.assertEqual(m.notes, {})

    def exchange(self, bench, there, back, bit):
        """Both send their bytes without a gap, while a program looks a few times in each bit.

        Gives what came from the LIN-UART, what came to it, and the error flags of both.
        """
        there, back, came, returned = list(there), list(back), [], []
        errors = errors0 = 0
        for _ in range(4 * 11 * (len(there) + 1)):
            status, status0 = bench.read("SSR"), bench.read("SSR0")
            errors |= status & 0xE0
            errors0 |= status0 & 0x38
            if status & RDRF:
                returned.append(bench.read("RDR"))
            if status0 & RDRF0:
                came.append(bench.read("RDR0"))
            if status & TDRE and there:
                bench.write("TDR", there.pop(0))
            if status0 & TDRE0 and back:
                bench.write("TDR0", back.pop(0))
            bench.idle(bit // 4)
        return came, returned, errors, errors0

    def test_rates_that_do_not_match(self):
        """3.4 % apart both get all; some 8 % apart both find a stop bit that is low.

        That is a framing error: p. 209 and 248 for the LIN-UART, p. 466 and 481 for the UART/SIO.
        All bytes end with a 0, and follow each other without a gap. The slower receiver takes the
        next start bit for the stop bit then, and the faster one the last bit of the data:

        | a bit of the LIN-UART | its sample, 9.5 bits | the UART/SIO's stop bit |
        |---|---|---|
        | 450 | 4275 | 3744 to 4160 |
        | 380 | 3610 | 3744 to 4160 |

        | a bit of the UART/SIO | its samples, 37 to 39 pulses | the LIN-UART's stop bit |
        |---|---|---|
        | 416 | 3848 to 4056, two of three before 4050 | 4050 to 4500, and 3420 to 3800 |
        """
        there, back = bytes((0x55, 0x2A, 0x00)), bytes((0x31, 0x4E, 0x7F))
        for rate, scale in ((38400, 1), (9600, 4)):
            for bit, good in ((430, True), (402, True), (450, False), (380, False)):
                with self.subTest(rate=rate, bit=bit * scale):
                    bench = wired(rate, bit * scale)
                    came, returned, errors, errors0 = self.exchange(bench, there, back, bit * scale)
                    if good:
                        self.assertEqual((bytes(came), bytes(returned)), (there, back))
                        self.assertEqual((errors, errors0), (0, 0))
                    else:
                        self.assertEqual((errors & FRE, errors0 & FER), (FRE, FER))

    def test_the_lines_through_the_ports(self):
        """P. 84: a program reads both inputs while the UARTs receive from them, and send."""
        for rate, (_, _, _, bit, bit0) in RATES.items():
            for there, back in ((0x5A, 0xC5), (0x00, 0xFF), (0x81, 0x7E)):
                with self.subTest(rate=rate, there=there):
                    bench = wired(rate)
                    bench.machine.record_pins("P03", "P15")
                    begun = bench.time_ps
                    bench.write("TDR", there)
                    bench.write("TDR0", back)
                    looks = []
                    while bench.time_ps < begun + 12 * bit * CYCLE:
                        looks.append((bench.time_ps, bench.read("PDR1", cycles=1) >> 6 & 1,
                                      bench.read("PDR0", cycles=1) >> 4 & 1))
                        bench.idle(37)
                    lines = []
                    for pin, byte, length in (("P03", there, bit), ("P15", back, bit0)):
                        start = min(c.time_ps for c in bench.machine.log if c.pin == pin)
                        self.assertLessEqual(start, begun + length * CYCLE)
                        frame = levels_of(byte)
                        lines.append([(start + n * length * CYCLE, level)
                                      for n, level in enumerate(frame)])
                    for time, *seen in looks:
                        for level, line in zip(seen, lines, strict=True):
                            # Not within a cycle of a change, where the read itself takes one.
                            if any(abs(time - at) <= 2 * CYCLE for at, _ in line):
                                continue
                            before = [new for at, new in line if at < time]
                            self.assertEqual(level, before[-1] if before else 1)
                    self.assertEqual((bench.read("RDR0"), bench.read("RDR")), (there, back))

    def test_a_reset_while_both_send(self):
        """P. 62 and 63: both lines are let go at once, and PF2 is low until the waits are over."""
        for cycles in (1, 4):
            bench = wired(38400)
            bench.pin("P04").pull(1)
            bench.pin("PF2").pull(1)
            bench.write("TDR", 0x00)
            bench.write("TDR0", 0x00)
            bench.idle(3 * 417)
            self.assertEqual((bench.pin("P03").output, bench.pin("P15").output), (0, 0))
            bench.machine.record_pins("P03", "P15", "PF2")
            begun = bench.time_ps + cycles * CYCLE
            bench.write("STBC", 0x10, cycles=cycles, allow="reset")
            moves = [(c.time_ps, c.pin, c.level) for c in bench.machine.log]
            self.assertEqual(sorted(moves[:3]), [
                (begun, "P03", None), (begun, "P15", None), (begun, "PF2", 0)])
            self.assertEqual(moves[3:], [(begun + 256 * US, "PF2", None)])
            self.assertEqual((bench.read("SMR"), bench.read("SSR"), bench.read("SMC20")),
                             (0, TDRE, RERC))  # which always reads as 1
            self.assertEqual(bench.read("ECCR") & TBI, TBI)
            bench.idle(1000)  # in which neither goes on
            self.assertEqual(len(bench.machine.log), 4)


class FastTest(unittest.TestCase):
    """At its highest rates the LIN-UART samples a line more than once in an instruction."""

    def byte(self, v, seed, cycles):
        """0x55 out of P03 and into P04, during accesses of so many cycles."""
        bench = fast(v, seed=seed)
        bench.wire("P03", "P04")
        bench.machine.attach(Holder(pin="P03"), "P03")
        bench.write("SMR", SOE)
        bench.write("TDR", 0x55)
        end_ps = bench.time_ps + 12 * (v + 1) * CYCLE
        try:
            while bench.time_ps < end_ps:
                bench.write("PDR0", 0, cycles=cycles)
        except StopError as error:
            return error.stop.reason, error.stop.pin
        return bench.read("SSR") & RDRF, bench.read("RDR"), SAMPLES in bench.machine.assumed

    def test_an_answer_that_comes_after_a_sample(self):
        """The board holds the line low until the end of the access in which SOT rises.

        P. 215: v is at least 4, so a bit has 5 cycles or more, and is sampled in each of them. With
        less there is one sample, by assumption 35. If SOT falls again before the end, the board
        has had no moment to answer, and the conflict is that of both pins: P03 is the first.
        """
        for v, cycles, wanted in ((4, 1, (RDRF, 0x55, False)), (4, 7, ("pin-conflict", "P04")),
                                  (2, 1, (RDRF, 0x55, True)), (2, 4, ("pin-conflict", "P04")),
                                  (1, 1, (RDRF, 0x55, True)), (1, 3, ("pin-conflict", "P03"))):
            for seed in range(8):
                with self.subTest(v=v, cycles=cycles, seed=seed):
                    self.assertEqual(self.byte(v, seed, cycles), wanted)


if __name__ == "__main__":
    unittest.main()
