"""The strict rules of Machine(strict=...), and the jobs that fail_flash makes fail."""

import unittest

from f2mc8emu import Machine, StopError
from f2mc8emu.asm import assemble
from f2mc8emu.machine import STRICT_RULES
from f2mc8emu.pair import Pair
from f2mc8emu.sweep import sweep
from f2mc8emu.testing import Bench
from tests.test_flash import (
    FLASH, IRQEN, MS, RDY, RDYIRQ, SSEN, START, US, WRE, FlashBench,
)

PLL = 0x1C  # SYCC: the main CR PLL clock

# Writes 1100 with PEIEN, then 1101 with a place for the interrupt after the first write.
INTERRUPTED = """
        .org 0xFFBE
        .db 0xA5, 0x96
        .org 0xFFFA - 2 * 23        ; the request of flash
        .dw handler
        .org 0xFFFD
        .db 0
        .dw start
        .org 0x9000
start:  MOVW SP, #0x0480
        MOV 0x7E, #0x3F             ; request 23 at level 0
        MOV 0x72, #0x02
        MOV 0x73, #0x07
        MOV 0x71, #0x80             ; PEIEN
        CALL unlock
        MOV A, #0xA0
        MOV 0x1AAA, A
        MOV A, #0
        MOV 0x1100, A
wait:   BBC 0x72:5, wait
        MOV A, #0xAA
        MOV 0x1AAA, A
        {enable}
        NOP
        NOP
        CLRI
        MOV A, #0x55
        MOV 0x1554, A
        MOV A, #0xA0
        MOV 0x1AAA, A
        MOV A, #0
        MOV 0x1101, A
stop:   JMP stop
unlock: MOV A, #0xAA
        MOV 0x1AAA, A
        MOV A, #0x55
        MOV 0x1554, A
        RET
handler:
        MOV 0x71, #0x40             ; PEIEN off, PGMEND stays
        RETI
"""


class StrictTest(unittest.TestCase):
    def breaks(self, rule, write, *args, **more):
        """The write stops for the rule, and can be counted and made instead."""
        with self.assertRaises(StopError) as caught:
            write(*args, **more)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, list(STRICT_RULES)[stop.detail - 1]), ("strict", rule))
        self.assertIn(f'the strict rule "{rule}"', str(caught.exception))
        self.assertIn(f"{stop.addr:04x}", str(caught.exception))

    def test_it_is_off_unless_asked_for(self):
        bench = FlashBench(wre=False)
        self.assertEqual(bench.m.strict, frozenset())
        bench.write("SWRE0", 7)
        bench.write("FSR", WRE)
        bench.program(0x9000, 0)
        bench.write("SWRE0", 0)
        bench.wait()
        self.assertEqual((bench.peek(0x9000), bench.m.notes), (b"\x00", {}))

    def test_choosing_rules(self):
        m = Machine(strict=True)
        self.assertEqual(m.strict, frozenset(STRICT_RULES))
        m.strict = ["broken-sequence", "swre0-while-busy"]
        self.assertEqual(m.strict, {"broken-sequence", "swre0-while-busy"})
        self.assertIn("strict: swre0-while-busy, broken-sequence", m.report().settings)
        m.strict = False
        self.assertEqual(m.strict, frozenset())
        m.strict = "broken-sequence"
        self.assertEqual(m.strict, {"broken-sequence"})
        with self.assertRaisesRegex(ValueError, "no strict rule 'x'"):
            Machine(strict=["x"])
        self.assertEqual(Machine("cpu").strict, frozenset())
        with self.assertRaises(ValueError):
            Machine("cpu", strict=True)

    def test_swre0_before_wre(self):
        bench = FlashBench(wre=False, strict=True)
        bench.write("SWRE0", 0)  # opens nothing
        bench.m.reset()
        self.breaks("swre0-before-wre", bench.write, "SWRE0", 1)
        self.assertEqual(bench.read("SWRE0"), 0)
        bench.m.note("strict")
        bench.write("SWRE0", 3)
        self.assertEqual((bench.read("SWRE0"), bench.m.notes["strict"]), (3, 1))

    def test_a_rule_that_is_off_says_nothing(self):
        """Each rule is broken with all the others on."""
        def pllc(bench):
            bench.write("PLLC", 0x60)
            bench.write("PLLC", 0xE0)
            bench.idle(ms=1)
            bench.write("SYCC", PLL)
            bench.write("PLLC", 0xE0)

        def busy(bench):
            bench.program(0x9000, 0)
            bench.write("SWRE0", 0)

        def sequence(bench):
            bench.write(0x8AAA, 0xAA)
            bench.idle(110)
            bench.write(0x8554, 0x55)

        cases = {
            "swre0-before-wre": ({"wre": False}, lambda bench: bench.write("SWRE0", 1)),
            "reset-not-enabled": ({"enable": 0}, lambda bench: bench.write(0x8000, 0xF0)),
            "swre0-while-busy": ({}, busy),
            "broken-sequence": ({}, sequence),
            "swap-with-interrupts": (
                {}, lambda bench: bench.give(("FSR2", 0x80), ("FSR", WRE | SSEN))),
            "pllc-in-pll-mode": ({}, pllc),
        }
        self.assertEqual(set(cases), set(STRICT_RULES))
        for rule, (settings, breaking) in cases.items():
            with self.subTest(rule):
                others = [name for name in STRICT_RULES if name != rule]
                breaking(FlashBench(strict=others, **settings))
                with self.assertRaisesRegex(StopError, rule):
                    breaking(FlashBench(strict=True, **settings))


    def test_reset_command_to_a_bank_that_isnt_enabled(self):
        for enable, addr, fine in ((0, 0x8000, False), (4, 0x8000, True), (4, 0x1000, False),
                                   (1, 0x1000, False), (3, 0x1000, True)):
            with self.subTest(enable=enable, addr=hex(addr)):
                bench = FlashBench(enable=enable, strict=True)
                if fine:
                    bench.write(addr, 0xF0)
                else:
                    self.breaks("reset-not-enabled", bench.write, addr, 0xF0)

    def test_reset_command_to_a_job_that_hangs(self):
        bench = FlashBench(strict=["reset-not-enabled"])
        bench.m.fail_flash("program")
        bench.program(0x9000, 0)
        bench.idle(ms=1)
        bench.write("SWRE0", 3)
        self.breaks("reset-not-enabled", bench.write, 0x8000, 0xF0)

    def test_swre0_while_busy(self):
        bench = FlashBench(strict=True)
        bench.program(0x9000, 0)
        bench.write("SWRE0", 7)  # closes nothing
        for value in (3, 0):
            self.breaks("swre0-while-busy", bench.write, "SWRE0", value)
        bench.wait()
        bench.write("SWRE0", 0)

    def test_swre0_may_be_closed_on_a_job_that_hangs(self):
        bench = FlashBench(strict=True)
        bench.m.fail_flash("program")
        bench.program(0x9000, 0)
        bench.idle(ms=1)
        bench.write("SWRE0", 0)

    def test_a_broken_sequence(self):
        """At 4 MHz, 100 machine clocks are 25 us."""
        for pause, fine in ((90, True), (110, False)):
            for steps in (1, 3):
                with self.subTest(pause=pause, after=steps):
                    bench = FlashBench(strict=True)
                    writes = [(0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0xA0), (0x9000, 0)]
                    bench.give(*writes[:steps])
                    bench.idle(pause)
                    if fine:
                        bench.give(*writes[steps:])
                        bench.wait()
                        self.assertEqual(bench.peek(0x9000), b"\x00")
                    else:
                        self.breaks("broken-sequence", bench.write, *writes[steps])
                        self.assertNotIn(59, bench.m.assumed)  # the step didn't happen
                        bench.m.note("strict")
                        bench.give(*writes[steps:])
                        bench.wait()
                        self.assertEqual(bench.peek(0x9000), b"\x00")
                        self.assertEqual(bench.m.assumed[59], 1)

    def test_between_commands_and_in_the_bypass_there_is_no_hurry(self):
        bench = FlashBench(strict=True)
        bench.idle(ms=1)
        bench.give((0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0x20))
        bench.idle(ms=1)
        bench.give((0x8000, 0xA0), (0x9000, 0))
        bench.wait()

    def test_an_interrupt_breaks_a_sequence(self):
        """The request of a byte that has been written waits until SETI, between two writes."""
        for enable, stops in (("SETI", True), ("NOP", False)):
            with self.subTest(enable):
                m = Machine(image=assemble(INTERRUPTED.format(enable=enable)), strict=True)
                stop = m.run(max_ms=1)
                if stops:
                    self.assertEqual((stop.reason, stop.detail), ("strict", 4))
                    m.note("strict")
                    m.run_for(ms=1)
                self.assertEqual(m.ram.peek(0x1100, 2), b"\x00\x00")


    def test_a_change_of_the_swap_with_a_flash_interrupt(self):
        for name, value in (("FSR", WRE | IRQEN), ("FSR2", 0x80), ("FSR2", 0x02), ("FSR4", 0x20)):
            with self.subTest(name=name, value=value):
                bench = FlashBench(strict=True)
                bench.write(name, value)
                fsr = bench.read("FSR") & IRQEN
                self.breaks("swap-with-interrupts", bench.write, "FSR", WRE | SSEN | fsr)
                bench.write(name, WRE if name == "FSR" else 0)
                bench.write("FSR", WRE | SSEN)
        bench = FlashBench(strict=True)
        bench.write("FSR", WRE | IRQEN)  # without a change of SSEN
        self.breaks("swap-with-interrupts", bench.write, "FSR", WRE | SSEN)  # off in the same write

    def test_pllc_in_pll_mode(self):
        bench = Bench(image=START, strict=True)
        bench.write("PLLC", 0x60)
        bench.write("PLLC", 0xE0)
        bench.idle(ms=1)
        bench.write("PLLC", 0xE0)  # the PLL runs, and isn't the clock yet
        bench.write("SYCC", PLL)
        self.breaks("pllc-in-pll-mode", bench.write, "PLLC", 0xE0)
        bench.idle(ms=1)
        self.breaks("pllc-in-pll-mode", bench.write, "PLLC", 0xE0)

    def test_a_snapshot_keeps_the_rules(self):
        bench = FlashBench(wre=False, strict="swre0-before-wre")
        snapshot = bench.m.snapshot()
        bench.m.strict = False
        bench.m.restore(snapshot)
        self.assertEqual(bench.m.strict, {"swre0-before-wre"})
        self.breaks("swre0-before-wre", bench.write, "SWRE0", 1)


class AroundTest(unittest.TestCase):
    def test_a_sweep_and_a_pair_stop_at_a_rule_too(self):
        broken = assemble(INTERRUPTED.format(enable="SETI"))
        with self.assertRaisesRegex(StopError, "broken-sequence"):
            sweep(Machine(image=broken, strict=True), done=lambda m: False,
                  check=lambda m: None, limit_ms=10)
        pair = Pair(Machine(image=broken, strict=True), Machine(image=broken))
        with self.assertRaisesRegex(StopError, "broken-sequence"):
            pair.run_for(1)


class FailTest(unittest.TestCase):
    def test_a_program_that_fails(self):
        """p. 546 and 574: DQ5 and HANG after the slowest time, then PGMTO."""
        bench = FlashBench(unknown_flash="intended")
        bench.m.record_flash()
        bench.write("FSR2", 0x20)  # PTIEN
        bench.m.fail_flash("program")
        bench.program(0x9000, 0x3C)
        bench.run_to(bench.time_ps + 272 * US - 500_000)
        self.assertEqual(bench.read("FSR3"), 0x02)
        bench.idle(2)
        self.assertEqual((bench.read("FSR3"), bench.read("FSR2")), (0x03, 0x20))
        self.assertTrue(bench.read(0x9000) & 0x20)
        bench.idle(2)
        self.assertEqual((bench.read("FSR2"), bench.requests), (0x30, {FLASH}))
        self.assertFalse(bench.read("FSR") & (RDY | RDYIRQ))
        bench.write(0x8000, 0xF0)
        self.assertEqual((bench.read("FSR"), bench.read("FSR3")), (RDY | WRE, 0))
        self.assertEqual(bench.read(0x9000), 0x3C)
        self.assertIn("flash-unknown", bench.m.notes)
        self.assertEqual([e.what for e in bench.m.log], ["programs", "gave up"])
        self.assertLessEqual({58, 60}, set(bench.m.assumed))
        bench.program(0x9001, 0)  # once only
        bench.wait()
        self.assertEqual(bench.peek(0x9001), b"\x00")

    def test_an_erase_that_fails(self):
        for addr, chip, hangs, flags in (
            (None, False, 0x04 | 0x01, ("FSR2", 0x01)),
            (0x17FF, False, 0x04 | 0x01, ("FSR2", 0x01)),
            (None, True, 0x10 | 0x01, ("FSR4", 0x10)),
        ):
            with self.subTest(addr=addr, chip=chip):
                bench = FlashBench(image={**START, 0x1000: b"\0"}, unknown_flash="old")
                bench.give(("FSR2", 0x02), ("FSR4", 0x20))  # ETIEN, CTIEN

                def erase(sector):
                    if chip:
                        bench.unlock_erase(0x8000)
                        bench.write(0x8AAA, 0x10)
                    else:
                        bench.erase(sector)

                erase(0x8000)  # once with success, which leaves ERSEND or CEREND up
                bench.wait()
                ended = ("FSR4", 0x40) if chip else ("FSR2", 0x04)
                self.assertTrue(bench.read(ended[0]) & ended[1])
                bench.m.record_flash()
                bench.m.fail_flash("erase", addr)
                erase(0x1000)
                bench.idle(ms=30_000)
                self.assertEqual(bench.read("FSR3"), hangs)
                self.assertEqual(bench.read(flags[0]) & 0x11 & flags[1], flags[1])
                self.assertEqual(bench.requests, {FLASH})
                self.assertEqual(bench.read(ended[0]) & ended[1], 0)  # ERSEND or CEREND
                bench.write(0x8000, 0xF0)
                # "old": what was there, which the first erase of the chip has made FF
                self.assertEqual(bench.read(0x1000), 0xFF if chip else 0)
                self.assertIn("flash-unknown", bench.m.notes)
                self.assertEqual(bench.m.log[-1].what, "gave up")
                self.assertIn("SA0", bench.m.log[-1].sectors)

    def test_it_takes_as_long_as_the_slowest(self):
        bench = FlashBench()
        bench.m.fail_flash("erase")
        bench.erase(0x1000)
        end = bench.time_ps + 35 * US + 2048 * 272 * US + 1600 * MS
        bench.run_to(end - 2 * US)
        self.assertEqual(bench.read("FSR3"), 0x04)
        bench.run_to(end + 2 * US)
        self.assertEqual(bench.read("FSR3"), 0x05)

    def test_an_address_picks_the_job(self):
        bench = FlashBench()
        bench.m.fail_flash("program", 0x9001)
        bench.m.fail_flash("erase", 0x8000)
        bench.program(0x9000, 0)
        bench.wait()
        bench.clear()
        bench.erase(0x1000)
        bench.wait()
        self.assertEqual(bench.read("FSR3"), 0)
        bench.clear()
        bench.program(0x9001, 0)
        bench.idle(ms=1)
        self.assertEqual(bench.read("FSR3"), 0x03)  # PGMS and HANG, p. 574

    def test_taking_it_back(self):
        bench = FlashBench()
        bench.m.fail_flash("program")
        bench.m.fail_flash("erase")
        bench.m.fail_flash(None)
        bench.program(0x9000, 0)
        bench.wait()
        bench.clear()
        bench.erase(0x8000)
        bench.wait()

    def test_it_waits_across_a_reset_and_is_in_a_snapshot(self):
        bench = FlashBench()
        bench.m.fail_flash("program")
        snapshot = bench.m.snapshot()
        for again in (False, True):
            if again:
                bench.m.restore(snapshot)
            else:
                bench.m.power_cut()
                bench.idle(ms=30)
                bench.write("SYCC", 0xF8)
                bench.idle(10)
                bench.give(("FSR", WRE), ("SWRE0", 7))
            bench.program(0x9000, 0)
            bench.idle(ms=1)
            self.assertEqual(bench.read("FSR3"), 0x03)

    def test_a_cut_while_it_hangs(self):
        bench = FlashBench()
        bench.m.fail_flash("program")
        bench.program(0x9000, 0)
        bench.idle(ms=1)
        bench.m.power_cut(unknown="erased")
        self.assertEqual(bench.peek(0x9000), b"\xff")

    def test_wrong_arguments(self):
        m = Machine()
        for what, addr, words in (("read", None, "'program', 'erase' or None"),
                                  ("erase", 0x0100, "isn't flash"),
                                  (None, 0x9000, "takes back both"),
                                  ("erase", 0x10000, "0 to 0xffff")):
            with self.subTest(what=what, addr=addr), self.assertRaisesRegex(ValueError, words):
                m.fail_flash(what, addr)
        with self.assertRaises(ValueError):
            Machine("cpu").fail_flash("program")


if __name__ == "__main__":
    unittest.main()
