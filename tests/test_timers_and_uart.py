"""The UART/SIO and the composite timers at work together, each with its interrupt and its pin.

The times are worked out here from the pages of MN702-00009, as in the tests of each block alone. A
bit takes 40 machine cycles and a timer's period 150, so that they meet in a different
way each time.
"""

import unittest

from f2mc8emu import Device, Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench
from tests.test_clock import state
from tests.test_ctimer import CONTINUOUS, CYCLE, IE, IF, IFE, OE, SO, STA
from tests.test_devices import Follower
from tests.test_uartsio import BITS, BRGE, RDRF, RERC, RIE, RXE, TCIE, TDRE, TEIE, TXE, TXOE, frame

PERIOD = 150
BIT = 40  # BRSR0 is 10
DATA = b"Hi \x00\xff\x55"
INBOX, TICKS = 0x0200, 0x90

SOURCE = f"""
        .org 0x9000
start:  MOVW SP,#0x0480
        MOVW IX,#data           ; the next byte to send
        MOVW EP,#{INBOX}        ; where the next one that comes in goes
        MOVW A,#0
        MOVW {TICKS},A
        MOV 0x7A,#0xF4          ; ILR1: request 4 may interrupt request 5
        MOV A,#{PERIOD}
        MOV 0x0F95,A            ; T00DR
        MOV A,#{IFE | CONTINUOUS}
        MOV 0x0F93,A            ; T00CR0
        MOV A,#10
        MOV 0x0FBF,A            ; BRSR0
        MOV A,#{BRGE}
        MOV 0x0FBE,A            ; PSSR0
        MOV 0x56,#{BITS[8]}
        MOVW A,#0x0030
        MOVW PS,A
        SETI
        MOV 0x37,#{STA | IE | OE}
        MOV 0x57,#{TXOE | RERC | RXE | TXE | RIE | TEIE}
loop:   MOVW A,#1
        DIVU A
        JMP loop

timer:  PUSHW A
        CLRB 0x37:2             ; IF
        MOVW A,{TICKS}
        INCW A
        MOVW {TICKS},A
        POPW A
        RETI

serial: PUSHW A
        BBC 0x58:2,send         ; RDRF
        MOV A,0x5A
        MOV @EP,A
        INCW EP
send:   BBC 0x57:0,done         ; TEIE
        BBC 0x58:0,done         ; TDRE
        MOV A,@IX+0
        MOV 0x59,A
        INCW IX
        MOVW A,IX
        MOVW A,#end
        CMPW A
        BNE done
        CLRB 0x57:0             ; that was the last one
done:   POPW A
        RETI

data:   .db {", ".join(map(str, DATA))}
end:
        .org 0xfff0
        .dw timer, serial
        .org 0xfffd
        .db 0
        .dw start
"""


def levels(log, pin):
    """The changes of an output's level."""
    return [(change.time_ps, change.level) for change in log if change.pin == pin]


def turns(began):
    """What P15 does, by p. 464, if the first start bit begins at that time."""
    line = [level for byte in DATA for level in frame(byte)]
    return [(began + n * BIT * CYCLE, level) for n, level in enumerate(line)
            if n == 0 or level != line[n - 1]]


class Holder(Device):
    """Holds P15, or another pin, low as long as the chip does, and lets it go when it hears of a high level."""

    def __init__(self, lets_go=True, pin="P15"):
        self.lets_go, self.pin = lets_go, pin
        self.late = set()

    def on_pin(self, machine, change):
        self.late.add((machine.time_ps - change.time_ps) // CYCLE)
        if change.level == 0:
            machine.pin(self.pin).drive(0)
        elif self.lets_go:
            machine.pin(self.pin).release()


class ProgramTest(unittest.TestCase):
    LONG = (len(DATA) + 1) * 10 * BIT  # in cycles

    def machine(self, **settings):
        m = Machine(image=assemble(SOURCE), **settings)
        m.wire("P15", "P16")
        m.pin("P16").pull(1)
        return m

    def check(self, m):
        """Every edge of both pins, all that came in, and an interrupt for each match."""
        sent, timer = levels(m.log, "P15"), levels(m.log, "P05")
        self.assertEqual(sent[0][1], 1)  # TXOE, without a release before it
        self.assertEqual(sent[1:], turns(sent[1][0]))
        self.assertEqual(bytes(m.ram[INBOX:m.reg.ep]), DATA)
        # The write that starts the timer ends with an edge, which is the first count.
        self.assertEqual(timer, [(timer[0][0], 0)] + [
            (timer[0][0] + (n * PERIOD - 1) * CYCLE, n % 2) for n in range(1, len(timer))])
        self.assertGreater(len(timer), 15)
        ticks = m.ram[TICKS] << 8 | m.ram[TICKS + 1]
        self.assertIn(len(timer) - 1 - ticks, (0, 1))  # the last one may still wait
        self.assertEqual(m.report().unusual, ())

    def test_two_interrupts_and_two_pins(self):
        m = self.machine()
        m.record_pins("P05", "P15")
        m.run(max_cycles=self.LONG)
        self.check(m)

    def test_a_device_that_answers(self):
        """The line turns inside a DIVU, and what is on it hears of that at the end."""
        m, holder = self.machine(), Holder()
        m.attach(holder, "P15")
        m.record_pins("P05")
        m.run(max_cycles=self.LONG)
        self.check(m)
        self.assertGreater(len(holder.late), 5)
        m = self.machine()
        m.attach(Holder(lets_go=False), "P15")
        stop = m.run(max_cycles=self.LONG)
        self.assertEqual((stop.reason, stop.pin), ("pin-conflict", "P15"))

    def test_a_restored_machine_runs_the_same(self):
        """From many places, inside bytes, periods and both routines."""
        straight = self.machine()
        straight.record_pins("P05", "P15")
        places = []
        for _ in range(60):
            straight.run(max_instructions=7)
            places.append((straight.snapshot(), len(straight.log)))
        for n, (place, before) in enumerate(places[:-4]):
            with self.subTest(n=n):
                other = self.machine(seed=n)
                other.record_pins("P05", "P15")
                other.restore(place)
                had = len(other.log)
                for later, after in places[n + 1:n + 5]:
                    other.run(max_instructions=7)
                    self.assertEqual(state(other), later.core)
                self.assertEqual(other.log[had:], straight.log[before:after])
                if n % 10 == 0:
                    other.run(max_cycles=self.LONG)
                    self.check(other)


class FastTest(unittest.TestCase):
    """P. 488: pulses of two cycles, so the UART samples a line more than once in an instruction."""

    def byte(self, seed, cycles):
        """0x55 out of P15 and into P16, during accesses of so many cycles."""
        bench = Bench(seed=seed)
        bench.wire("P15", "P16")
        bench.pin("P16").pull(1)
        bench.machine.attach(Holder(), "P15")
        for name, value in (("SMC10", BITS[8]), ("BRSR0", 2), ("PSSR0", BRGE),
                            ("SMC20", TXOE | RERC | RXE | TXE), ("TDR0", 0x55)):
            bench.write(name, value)
        end_ps = bench.time_ps + 11 * 8 * CYCLE
        try:
            while bench.time_ps < end_ps:
                bench.write("PDR0", 0, cycles=cycles)
        except StopError as error:
            return error.stop.reason, error.stop.pin
        return bench.read("SSR0") & RDRF, bench.read("RDR0")

    def test_an_answer_that_comes_after_a_sample(self):
        # The board holds the line low until the end of the access in which the UART lets it rise.
        for seed in range(8):
            with self.subTest(seed=seed):
                self.assertEqual(self.byte(seed, 1), (RDRF, 0x55))
                self.assertEqual(self.byte(seed, 7), ("pin-conflict", "P16"))


class SameTest(unittest.TestCase):
    """The same accesses at the same times, by a program and by the bench, and by hand."""

    # A name and an address, and what is written: None for a read. A number alone: so many cycles.
    # P15 is high before TXOE too.
    STEPS = (("DDR1", 0x0003, 0x20), ("PDR1", 0x0002, 0x20), ("T00DR", 0x0F95, PERIOD),
             ("T00CR0", 0x0F93, IFE | CONTINUOUS), ("SMC10", 0x0056, BITS[8]),
             ("BRSR0", 0x0FBF, 10), ("PSSR0", 0x0FBE, BRGE),
             ("SMC20", 0x0057, TXOE | RERC | RXE | TXE | RIE | TCIE),
             ("T00CR1", 0x0037, STA | IE | OE), 11, ("TDR0", 0x0059, 0x35), 7,
             ("SSR0", 0x0058, None), 160, ("T00CR1", 0x0037, None),
             ("T00CR1", 0x0037, STA | IE | OE), 90, ("SSR0", 0x0058, None),
             ("TDR0", 0x0059, 0xC3), 140, ("RDR0", 0x005A, None), ("T00CR1", 0x0037, None),
             ("SSR0", 0x0058, None), 200, ("T00CR1", 0x0037, SO),
             ("T00CR1", 0x0037, STA | IE | OE | SO), 260, ("SMC20", 0x0057, None),
             ("RDR0", 0x005A, None), ("SSR0", 0x0058, 0), ("SSR0", 0x0058, None),
             ("SMC20", 0x0057, RERC), ("T00CR1", 0x0037, None), 20)

    def image(self):
        lines = []
        for step in self.STEPS:
            if isinstance(step, int):
                lines += ["NOP"] * step
            else:
                name, addr, value = step
                lines += [f"MOV A,0x{addr:04x}"] if value is None else [
                    f"MOV A,#{value}", f"MOV 0x{addr:04x},A"]
        code = "\n".join("        " + line for line in lines)
        return assemble(f"        .org 0x9000\n{code}\n        .org 0xfffd\n"
                        "        .db 0\n        .dw 0x9000\n")

    def setup(self, machine):
        follower = Follower()
        machine.attach(follower, "P05", "P15")
        machine.wire("P15", "P16")
        machine.pin("P16").pull(1)
        return follower

    def run_both(self, moment=None):
        """The reads, and what the devices were told. At a moment both go on in other machines."""
        m, bench = Machine(image=self.image()), Bench()
        followers = [self.setup(m), self.setup(bench.machine)]
        reads = []
        for n, step in enumerate(self.STEPS):
            if n == moment:
                kept = m.snapshot(), bench.machine.snapshot()
                m, bench = Machine(seed=5), Bench(seed=6)
                followers = [self.setup(m), self.setup(bench.machine)]
                m.restore(kept[0])
                bench.machine.restore(kept[1])
            if isinstance(step, int):
                m.run(max_instructions=step)
                bench.idle(step)
                self.assertEqual(bench.time_ps, m.time_ps)
                continue
            name, _, value = step
            if value is not None:
                m.run(max_instructions=1)
                bench.run_to(m.time_ps)
            before = m.time_ps
            m.run(max_instructions=1)
            cycles = (m.time_ps - before) // CYCLE
            if value is None:
                reads.append((name, m.reg.a & 0xFF))
                self.assertEqual(bench.read(name, cycles=cycles), reads[-1][1], (n, name))
            else:
                bench.write(name, value, cycles=cycles)
            self.assertEqual(bench.time_ps, m.time_ps)
            for pin in ("P05", "P15", "P16"):
                self.assertEqual(bench.pin(pin).level, m.pin(pin).level, (n, pin))
        told = [[(c.time_ps, c.pin, c.level) for c in one.changes] for one in followers]
        self.assertEqual(*told)
        return reads, told[0]

    def test_a_program_and_the_bench(self):
        reads, told = self.run_both()
        self.assertEqual([value for name, value in reads if name == "RDR0"], [0x35, 0xC3])
        self.assertGreater(len(told), 15)
        self.assertNotIn(None, [level for _, pin, level in told if pin == "P15"][:-1])
        self.assertEqual({level for _, pin, level in told if pin == "P05"}, {0, 1, None})

    def test_with_a_snapshot_in_the_middle(self):
        wanted = self.run_both()
        for moment in range(1, len(self.STEPS)):
            with self.subTest(moment=moment):
                self.assertEqual(self.run_both(moment), wanted)

    def test_the_requests(self):
        """Both at once, and each goes with its own flag."""
        bench = Bench()
        bench.wire("P15", "P16")
        bench.pin("P16").pull(1)
        for name, value in (("T00DR", PERIOD), ("T00CR0", IFE | CONTINUOUS), ("SMC10", BITS[8]),
                            ("BRSR0", 10), ("PSSR0", BRGE),
                            ("SMC20", TXOE | RERC | RXE | TXE | RIE)):
            bench.write(name, value)
        bench.idle(20)
        bench.write("T00CR1", STA | IE | OE)
        bench.write("TDR0", 0xA5)
        bench.idle(PERIOD - 1)
        self.assertEqual(bench.requests, set())
        bench.idle(1)
        self.assertEqual(bench.requests, {5})
        bench.idle(11 * BIT - PERIOD)
        self.assertEqual(bench.requests, {4, 5})
        self.assertEqual(bench.read("SSR0") & (RDRF | TDRE), RDRF | TDRE)
        bench.write("T00CR1", STA | IE | OE)
        self.assertEqual(bench.requests, {4})
        self.assertEqual(bench.read("T00CR1") & IF, 0)
        self.assertEqual(bench.read("RDR0"), 0xA5)
        self.assertEqual(bench.requests, set())

    def test_a_device_on_the_bench(self):
        for cycles in (1, 7, 17):
            bench, holder = Bench(), Holder()
            bench.machine.attach(holder, "P15")
            for name, value in (("BRSR0", 10), ("PSSR0", BRGE), ("SMC10", BITS[8]),
                                ("SMC20", TXOE | RERC | TXE), ("TDR0", 0x55)):
                bench.write(name, value)
            for _ in range(11 * BIT // cycles):
                bench.write("PDR0", 0, cycles=cycles)
            self.assertLess(max(holder.late), cycles)
        bench = Bench()
        bench.machine.attach(Holder(lets_go=False), "P15")
        for name, value in (("BRSR0", 10), ("PSSR0", BRGE), ("SMC10", BITS[8]),
                            ("SMC20", TXOE | RERC | TXE), ("TDR0", 0x55)):
            bench.write(name, value)
        with self.assertRaisesRegex(StopError, "pin-conflict.*P15"):
            bench.idle(3 * BIT)


if __name__ == "__main__":
    unittest.main()
