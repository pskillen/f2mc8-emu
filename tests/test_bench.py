"""The bench: accesses to registers without a program."""

import contextlib
import io
import random
import re
import unittest
from pathlib import Path

from f2mc8emu import StopError
from f2mc8emu.testing import Bench
from tests.test_pins import Echo
from tests.test_time import CYCLE, chip

# Registers of the test blocks with values that they take, and one of port 0's.
STORES = (
    [(base + 1, value) for base in (0x10, 0x20) for value in (1, 2, 3, 7, 40)]
    + [(base + 2 + slot, 0x80 | action << 4 | more) for base in (0x10, 0x20) for slot in range(4)
       for action in (0, 1, 2, 3, 5) for more in (0, 1, 8, 9)]
    + [(0x19, 0x80), (0x19, 0x81), (0x19, 0x02), (0x1A, 1), (0x1A, 7), (0x2A, 3), (0x2A, 0x83)]
    + [(0x1E, 5), (0x2E, 3), (0x16, 3), (0x26, 1), (0x00, 0x41), (0x01, 0x03), (0x7A, 0x9C)]
)
READS = [base + n for base in (0x10, 0x20) for n in range(15)] + [0x01, 0x7A]
STATE = [addr for addr in READS if addr not in (0x17, 0x27)]  # reading those changes them


class SameAsAProgramTest(unittest.TestCase):
    def one(self, seed):
        """Random stores, loads and NOPs, by a program and on the bench."""
        rand = random.Random(seed)
        source, steps = ["MOV 0x11,#3", "MOV 0x21,#2"], [("w", 0x11, 3), ("w", 0x21, 2)]
        for _ in range(60):
            match rand.randrange(4):
                case 0:
                    addr = rand.choice(READS)
                    source.append(f"MOV A,{addr:#x}")
                    steps.append(("r", addr, None))
                case 1:
                    source += ["NOP"] * (cycles := rand.randint(1, 9))
                    steps.append(("idle", cycles, None))
                case _:
                    addr, value = rand.choice(STORES)
                    source.append(f"MOV {addr:#x},#{value}")
                    steps.append(("w", addr, value))
        m, bench = chip("\n".join(source + ["NOP"] * 3), seed=seed), Bench("test", seed=seed)
        for machine in (m, bench.machine):
            machine.note("pin-floating")
            machine.record_pins("PA0", "PA3", "PB0", "PB3", "P07", "P00")
            machine.attach(Echo("P06"), "PA1")
            machine.log_register(0x1A)
            start = machine.time_ps
            for n in range(20):
                machine.pin("PB2").pull(n & 1, at=start + n * 11 * CYCLE + n)
        counts = [0, 0]
        for step, first, value in steps:
            if step == "idle":
                m.run(max_instructions=first)
                bench.idle(first)
            elif step == "r":
                self.assertEqual(m.run(max_instructions=1).reason, "instruction-limit")
                self.assertEqual(bench.read(first, cycles=3), m.reg.a & 0xFF, f"{first:x}")
            else:
                stop = m.run(max_instructions=1)
                if stop.trouble:
                    # Refused by both, and time stands still.
                    with self.assertRaises(StopError) as caught:
                        bench.write(first, value, cycles=4)
                    theirs = caught.exception.stop
                    self.assertEqual((theirs.reason, theirs.detail), (stop.reason, stop.detail))
                    m.reg.pc += 3
                    counts[0] += 1
                else:
                    bench.write(first, value, cycles=4)
                    counts[1] += 1
            self.assertEqual(m.time_ps, bench.time_ps)
        states = [
            ([(e.time_ps, *(getattr(e, n, None) for n in ("pin", "level", "addr", "value")))
              for e in b.machine.log],
             [b.read(addr) for addr in STATE], b.read("COUNTA"), b.read("COUNTB"), b.requests,
             [b.pin(n).level for n in ("PA0", "PA1", "PA2", "PB1", "PB2", "PB3", "P07", "P06")])
            for b in (self.as_bench(m), bench)
        ]
        self.assertEqual(*states)
        return counts[1], len(states[0][0])

    def as_bench(self, m):
        bench = Bench("test")
        bench.machine = m
        return bench

    def test_the_same_state(self):
        made, logged = 0, 0
        for seed in range(150):
            with self.subTest(seed=seed):
                writes, entries = self.one(seed)
                made += writes
                logged += entries
        self.assertGreater(made, 2000)
        self.assertGreater(logged, 2000)


class BenchTest(unittest.TestCase):
    def test_when_things_happen(self):
        bench = Bench("test")
        start = bench.time_ps
        bench.write("DLYLA", 4)
        bench.write("SLOT0A", 0xA0)
        self.assertEqual((bench.time_ps, bench.read("SLOT0A")), (start, 0xA0))
        bench.idle(3)
        self.assertEqual((bench.requests, bench.time_ps), (set(), start + 3 * CYCLE))
        bench.idle(1)
        self.assertEqual((bench.requests, bench.read("SLOT0A")), ({9}, 0x20))
        self.assertEqual(bench.read("COUNTA"), 1)
        self.assertEqual(bench.read("COUNTA"), 0)

    def test_an_access_that_takes_time(self):
        # The event at the end of the write comes after it, as with a program: docs/time.md.
        for cycles, count in ((3, 5), (4, 6), (5, 5)):
            bench = Bench("test")
            bench.write("DLYLA", 4)
            bench.write("SLOT0A", 0x80)
            bench.write("COUNTA", 5, cycles=cycles)
            self.assertEqual(bench.read("COUNTA"), count, cycles)
        # A read shows what was there when it began.
        bench = Bench("test")
        bench.write("DLYLA", 4)
        bench.write("SLOT0A", 0x80)
        self.assertEqual(bench.read("COUNTA", cycles=5), 0)
        self.assertEqual(bench.read("COUNTA"), 1)

    def test_running_to_a_time(self):
        bench = Bench("test")
        start = bench.time_ps
        bench.run_to(start)
        self.assertEqual(bench.time_ps, start)
        bench.run_to(start + 1)
        self.assertEqual(bench.time_ps, start + CYCLE)
        bench.run_to(start + 10 * CYCLE)
        self.assertEqual(bench.time_ps, start + 10 * CYCLE)
        bench.idle(ms=1)
        self.assertEqual(bench.time_ps, start + 260 * CYCLE)
        with self.assertRaisesRegex(ValueError, "time_ps must be"):
            bench.run_to(start)

    def test_a_refused_access_changes_nothing(self):
        bench = Bench("test")
        for register, value, reason in (
            ("SLOT0A", 0x81, "reserved-setting"), ("LINESA", 0x07, "unbuilt-mode"),
            (0x0050, 0x00, "no-memory"), (0x9000, 0x00, "unbuilt"),
        ):
            with self.assertRaises(StopError) as caught:
                bench.write(register, value, cycles=7)
            stop = caught.exception.stop
            self.assertEqual((stop.reason, stop.access, stop.value), (reason, "write", value))
            self.assertRegex(str(caught.exception), "instead of writing")
        with self.assertRaisesRegex(StopError, "instead of reading PDR0"):
            bench.read("PDR0")
        self.assertEqual(bench.read("PDR0", rmw=True), 0)
        self.assertEqual(bench.machine.cycles, 7)  # of the reset
        self.assertEqual(bench.read("SLOT0A"), 0)
        bench.write("LINESA", 0x07, allow="unbuilt-mode")
        self.assertEqual(bench.read("LINESA"), 0)

    def test_a_refused_read_of_a_bit_instruction(self):
        bench = Bench()
        for register, reason in (("FSR", "unbuilt"), (0x0100, "read-unwritten")):
            with self.assertRaises(StopError) as caught:
                bench.read(register, rmw=True)
            stop = caught.exception.stop
            self.assertEqual((stop.reason, stop.access), (reason, "read"))
        # And what such a read leads to, or finds: a conflict that goes on.
        bench = Bench("test")
        bench.write("DDR0", 0x01)
        bench.pin("P00").drive(1)
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.read("DDR0", rmw=True)

    def test_when_a_reset_was(self):
        # By an event, by the board in the middle of a cycle, and by a write.
        for main_cr_hz in (None, 3_999_999):
            bench = Bench("test", main_cr_hz=main_cr_hz)
            self.assertEqual(bench.machine.reset_ps, 0)  # the power-on
            start, wait = bench.time_ps, bench.time_ps - 320_000_000
            bench.write("DLYLA", 10)
            bench.write("SLOT0A", 0xC0)
            bench.idle(20, allow="reset")
            moment = start + 10 * 16 * 10**12 // (main_cr_hz or 4_000_000)
            self.assertEqual(bench.machine.reset_ps, moment)
            self.assertEqual(bench.time_ps, moment + wait)  # it was at the end of a cycle

            bench.write("INA", 0x09)
            start = bench.time_ps
            bench.pin("P06").drive(1, at=start + 2 * CYCLE + 1234)
            with self.assertRaisesRegex(StopError, "reset") as caught:
                bench.idle(20)
            self.assertEqual(bench.machine.reset_ps, start + 2 * CYCLE + 1234)
            stop = caught.exception.stop
            self.assertEqual(stop.time_ps, bench.time_ps)
            self.assertIn(bench.time_ps - start - 3 * CYCLE - wait, range(6))

            before = bench.time_ps
            bench.write("CMDA", 2, cycles=4, allow="reset")
            self.assertIn(bench.machine.reset_ps - before - 4 * CYCLE, range(6))
            before = bench.time_ps
            bench.reset("pin")
            self.assertEqual(bench.machine.reset_ps, before)

    def test_a_reset_is_told_by_its_own_call(self):
        def fail(m):
            raise KeyError("oops")

        waits = 256_000_000 + 7 * CYCLE
        by_a_write = [lambda bench, n=n: bench.write("CMDA", 2, cycles=n) for n in (0, 4)]
        # 10 cycles after the start, by an event.
        by_an_event = [lambda bench, n=n: bench.idle(n) for n in (10, 11, 17, 1000)]
        by_an_event += [
            lambda bench, ps=ps: bench.run_to(bench.time_ps + 10 * CYCLE + ps)
            for ps in (0, 1, waits - 1, waits)
        ]
        by_an_event += [lambda bench: bench.idle(ms=0.05), lambda bench: bench.idle(ms=0.3)]
        by_an_event += [lambda bench: bench.read("DLYLA", cycles=10)]
        for call in by_a_write + by_an_event:
            for what in (None, "log", "at", "device"):
                bench = Bench("test")
                m = bench.machine
                m.record_pins("P07")
                bench.write("OUTA", 0x81)
                bench.write("DLYLA", 10)
                if call in by_an_event:
                    bench.write("SLOT0A", 0xC0)
                if what == "log":
                    m.log_limit = 2  # the pin's release fills it
                elif what == "at":
                    m.at(bench.time_ps + 4 * CYCLE if call is by_a_write[1]
                         else bench.time_ps + 10 * CYCLE * (call in by_an_event) + 1, fail)
                elif what == "device":
                    echo = Echo()
                    echo.stateless = True
                    m.attach(echo, "P07")
                with self.assertRaises(StopError) as caught:
                    call(bench)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.access), ("reset", None))
                self.assertEqual((stop.time_ps, m.reset_ps), (bench.time_ps, stop.time_ps - waits))
                self.assertEqual([entry.level for entry in m.log], [1, None])
                there = m.snapshot()
                for _ in range(2):  # and no other call does
                    m.restore(there)
                    if what == "at":
                        with self.assertRaises(KeyError):
                            bench.idle(1)
                    m.log.clear()
                    bench.idle(1)
                    self.assertEqual(bench.read("DLYLA"), 0)

    def test_what_an_access_leads_to(self):
        bench = Bench("test")
        bench.write("DLYLA", 1)
        with self.assertRaisesRegex(StopError, "reset.*instead of writing 02 to CMDA") as caught:
            bench.write("CMDA", 2)
        self.assertEqual(caught.exception.stop.reason, "reset")
        self.assertEqual(bench.read("DLYLA"), 0)
        bench.write("CMDA", 2, allow="reset")
        bench.write("DLYLA", 5)
        bench.write("SLOT0A", 0xC0)  # a reset by an event
        with self.assertRaisesRegex(StopError, "watchdog"):
            bench.idle(20)
        bench.write("CMDA", 1)  # sleep is the processor's, which does nothing here
        bench.idle(1)

    def test_a_conflict_that_an_access_ends(self):
        bench = Bench("test")
        bench.pin("P07").drive(0)
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.write("OUTA", 0x81)
        self.assertEqual(bench.read("OUTA", allow="pin-conflict"), 0x81)  # it was made
        with self.assertRaisesRegex(StopError, "pin-conflict"):
            bench.idle(1)
        bench.write("OUTA", 0x80)
        bench.idle(1)

    def test_functions_and_devices(self):
        bench, echo, times = Bench("test"), Echo(), []
        bench.machine.attach(echo, "PA0")
        start = bench.time_ps
        bench.machine.at(start + 5 * CYCLE, lambda m: times.append(m.time_ps))
        bench.write("DLYLA", 3)
        bench.write("SLOT0A", 0xB0)
        bench.idle(3)
        self.assertEqual((len(echo.told), bench.pin("P06").level), (1, 1))
        bench.idle(3)
        self.assertEqual(times, [start + 5 * CYCLE])
        bench.machine.at(bench.time_ps, lambda m: bench.write("DLYLA", 1))
        with self.assertRaisesRegex(RuntimeError, "can't run"):
            bench.idle(1)

    def test_a_long_time_with_a_log(self):
        bench = Bench("test")
        bench.machine.record_pins("PA0")
        bench.write("DLYLA", 1)
        bench.write("SLOT0A", 0xB8)
        bench.idle(20_000)
        self.assertEqual(len(bench.machine.log), 20_000)
        bench.machine.log_limit = 20_000
        for call in (lambda: bench.idle(1), lambda: bench.read("DLYLA")):
            with self.assertRaisesRegex(StopError, "log-limit"):
                call()

    def test_real_chip(self):
        bench = Bench()
        bench.write("DDR0", 0x01)
        self.assertEqual((bench.pin("P00").output, bench.requests), (0, set()))
        bench.write(0x0100, 7)
        self.assertEqual(bench.read(0x0100), 7)
        bench.reset("pin")
        self.assertEqual(bench.pin("P00").output, None)

    def test_arguments(self):
        bench = Bench("test")
        for call, text in (
            (lambda: bench.write("NONE", 0), "no register 'NONE'"),
            (lambda: bench.write(-1, 0), "no register -1"),
            (lambda: bench.write("DLYLA", 256), "0 to 255"),
            (lambda: bench.read("DLYLA", cycles=33), "0 to 32"),
            (lambda: bench.read("DLYLA", allow="nonsense"), "no stop reason"),
            (lambda: bench.idle(), "either"),
            (lambda: bench.idle(1, ms=1), "either"),
            (lambda: bench.idle(0), "at least 1"),
            (lambda: bench.idle(ms=-1), "above 0"),
        ):
            with self.assertRaisesRegex(ValueError, text):
                call()
        with self.assertRaisesRegex(ValueError, "keeps no time"):
            Bench("cpu")

    def test_two_registers_at_one_address(self):
        bench = Bench()
        self.assertEqual(bench.read("RDR"), bench.read("TDR"))


class PageTest(unittest.TestCase):
    """docs/bench.md, from which tests are written by people who have seen nothing else."""

    def test_its_examples(self):
        text = (Path(__file__).resolve().parent.parent / "docs/bench.md").read_text("utf-8")
        blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
        output = io.StringIO()
        names = {"__name__": "example", "self": self, "register": "DDR0", "value": 1}
        with contextlib.redirect_stdout(output):
            for kind, code in blocks:
                if kind == "python":
                    names.setdefault("bench", Bench())
                    exec(code, names)
        self.assertEqual([("text", output.getvalue())], [b for b in blocks if b[0] == "text"])
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(names["PortTest"])
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual((result.testsRun, result.failures, result.errors), (3, [], []))
        for name in re.findall(r"tests\.test_example\.PortTest\.(\w+)", text):
            self.assertTrue(hasattr(names["PortTest"], name))

    def test_its_numbers(self):
        bench = Bench("test")
        self.assertEqual(bench.time_ps, 604_000_000)  # since the power-on, and not since now
        # "The first edge of the machine clock divided by 8 comes one cycle after": slot 0 with
        # the clock over 8 and a delay of 1.
        bench.write("DLYLA", 1)
        bench.write("SLOT0A", 0x80 | 3 | 1 << 3)
        for cycles, count in ((1, 1), (7, 0), (1, 1)):
            bench.idle(cycles)
            self.assertEqual(bench.read("COUNTA"), count)
        self.assertEqual(bench.read("SLOT0A", allow="reset"), 0x8B)
        before = bench.time_ps
        bench.reset("pin")
        self.assertEqual(bench.time_ps - before, 256_000_000 + 7 * CYCLE)
        bench.reset("power-on")
        self.assertEqual(bench.time_ps - before, (256 + 576) * 10**6 + 14 * CYCLE)
        self.assertEqual(bench.read("PDR0", allow="pin-floating"), 0)

    def test_a_register_that_isnt_modelled(self):
        bench = Bench()
        self.assertEqual(bench.read("WPCR"), 0)
        self.assertEqual(bench.machine.notes, {"unbuilt-read": 1})
        # Which of them stop, by the page.
        listed = self.section("can't, and stop with\n`unbuilt`: ", ". For the others")
        stopped = set()
        for name in bench._addresses:
            try:
                bench.read(name, allow="pin-floating")
            except StopError as error:
                if name == "ESCR":  # modelled, but for the bit that shows a pin
                    self.assertEqual(error.stop.reason, "unbuilt-mode")
                    continue
                self.assertEqual(error.stop.reason, "unbuilt")
                stopped.add(name)
        self.assertEqual(set(re.findall(r"[A-Z]+\d?", listed)), stopped)

    def section(self, start, end):
        text = (Path(__file__).resolve().parent.parent / "docs/bench.md").read_text("utf-8")
        return text.split(start)[1].split(end)[0]

    def test_open_drain_pins(self):
        listed = self.section("These are P12,", "(002").replace("and", ",")
        bench = Bench(image={0xFFBE: b"\x12\x34"})
        self.assertEqual((bench.read(0xFFBE), bench.read(0xFFBD)), (0x12, 0xFF))
        for port, letter in enumerate("016"):
            bench.write(f"PDR{letter}", 0xFF)
            bench.write(f"DDR{letter}", 0xFF)
            released = [n for n in range(8) if bench.pin(f"P{letter}{n}").output is None]
            self.assertEqual(released, [[], [2], [0, 1]][port])
        self.assertEqual(re.findall(r"P\w\d", listed), ["P60", "P61", "PF2"])

    def test_two_writes_of_a_word(self):
        # What is due at the end of both comes between them on the bench, and else after them.
        m = chip("MOVW A,#0x0007\nMOV 0x11,#4\nMOV 0x12,#0x80\nMOVW 0x16,A\nNOP")
        m.run(max_instructions=4)
        by_program = Bench("test")
        by_program.machine = m
        bench = Bench("test")
        bench.write("DLYLA", 4)
        bench.write("SLOT0A", 0x80)
        bench.write("LINESA", 0, cycles=4)
        bench.write("COUNTA", 7)
        self.assertEqual((by_program.read("COUNTA"), bench.read("COUNTA")), (8, 7))

    def test_a_word_whose_second_byte_is_refused(self):
        # Slot 0 takes a 1, but slot 1 no 7 with the clock divided by more than 32.
        m = chip("MOVW A,#0x0107\nMOVW 0x12,A")
        m.run(max_instructions=1)
        by_program, bench = Bench("test"), Bench("test")
        by_program.machine = m
        before = m.time_ps
        self.assertEqual(m.run(max_instructions=1).reason, "reserved-setting")
        self.assertEqual((by_program.read("SLOT0A"), m.time_ps - before), (0, 0))
        before = bench.time_ps
        bench.write("SLOT0A", 0x01, cycles=4)
        with self.assertRaises(StopError) as caught:
            bench.write("SLOT1A", 0x07)
        self.assertEqual(caught.exception.stop.access, "write")
        self.assertEqual((bench.read("SLOT0A"), bench.time_ps - before), (1, 4 * CYCLE))

    def test_a_wired_output_that_is_released(self):
        # It floats, unless its pull-up in the chip is on.
        bench = Bench("test")
        bench.wire("P07", "PA0")
        bench.write("OUTA", 0x80)
        self.assertEqual(bench.pin("PA0").level, 0)
        bench.write("OUTA", 0x82)
        self.assertEqual(bench.pin("PA0").level, None)
        bench.write("PULLA", 0x01)
        self.assertEqual((bench.pin("P07").output, bench.pin("P07").level), (None, 1))

    def test_a_bit_instruction_with_an_event_inside(self):
        # The page's way, against a program: one repeat of slot 0 ends inside SETB.
        for delay in (1, 2, 3, 4):
            m = chip(f"MOV 0x11,#{delay}\nMOV 0x12,#0x80\nSETB 0x12:4\nNOP")
            m.run(max_instructions=3)
            by_program = Bench("test")
            by_program.machine = m
            bench = Bench("test")
            bench.write("DLYLA", delay)
            bench.write("SLOT0A", 0x80)
            bench.idle(3)
            value = bench.read("SLOT0A", rmw=True)
            bench.write("SLOT0A", value | 0x10, cycles=1)
            for register in ("SLOT0A", "COUNTA"):
                self.assertEqual(by_program.read(register), bench.read(register), delay)


if __name__ == "__main__":
    unittest.main()
