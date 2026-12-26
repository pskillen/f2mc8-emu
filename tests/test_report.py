"""The report on a run: what is in which half, and that it agrees with the documentation."""

import dataclasses
import re
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from f2mc8emu import Machine, StopError
from f2mc8emu import _library as lib
from f2mc8emu.asm import assemble
from f2mc8emu.report import ASSUMPTIONS, NOTES

ROOT = Path(__file__).resolve().parent.parent
CODE = 0x9000
CLOCKS = ("time from table", "main CR clock 4,000,000 Hz", "sub-CR clock 100,000 Hz")
MORE_CLOCKS = ("no crystal", "trim steps 260,000 Hz and 17,000 Hz",
               "no hardware watchdog, as the image has no bytes at ffbe and ffbf",
               "typical times for flash", "flash cut while it is written: random",
               "main CR trim filled in, as the image has no bytes at ffbc and ffbd")
START = "\n.org 0xFFFD\n.db 0\n.dw 0x9000"


def called(code, *notes, **registers):
    """A machine after a call of the code."""
    m = Machine(image=assemble(f".org {CODE}\n{code}\nRET{START}"))
    for reason in notes:
        m.note(reason)
    m.call(CODE, **{"sp": 0x0480, **registers})
    return m


def whats(m):
    return [item.what for item in m.report().unusual]


class HalvesTest(unittest.TestCase):
    def test_an_ordinary_run(self):
        m = called("MOV A,#5\nMOV 0x90,A\nCMP A,#6\nCALL x\nx: NOP")
        report = m.report()
        self.assertEqual(report.unusual, ())
        self.assertFalse(report.unusual)
        self.assertEqual(report.assumed, {})
        self.assertTrue(str(report).endswith("\nThis run did nothing unusual."))
        self.assertEqual(
            (report.cycles, report.cycles_with_extras, report.instructions, report.lowest_sp),
            (m.cycles, m.cycles_with_extras, m.instructions, m.lowest_sp),
        )

    def test_assumptions_of_the_first_half(self):
        bank = "MOVW A,#0x0800\nMOVW PS,A\nMOV R0,#1"
        for code, number in (("CMPW A", 11), ("MOVW A,SP\nXCHW A,SP", 11), (bank, 15)):
            with self.subTest(code):
                m = called(code)
                self.assertEqual((m.assumed, whats(m)), ({number: 1}, []))
                self.assertRegex(str(m.report()),
                                 rf"\n  assumption {number}  .* \(relied on once\)\n")
        self.assertRegex(str(m.report()), r"\n  assumption 11  .* \(not relied on\)\n")
        self.assertIn("assumption 14  How many cycles the known extras take (in every count",
                      str(m.report()))

    def test_code_that_reads_ps(self):
        save = "MOVW A,PS\nPUSHW A\nCLRI\nPOPW A\nMOVW PS,A"
        for before, wanted in (("MOV A,#1", [1]), ("CMP A,#1", [2]), ("ADDCW A", [2]),
                               ("CLRC\nADDC A,#1", []), ("CLRC\nSUBC A,#1", []),
                               ("MOVW PS,A", []),
                               ("CLRC\nMOV A,#0x11\nADDC A,#0x11\nDAA", []),  # H = 0
                               ("CLRC\nMOV A,#0x20\nSUBC A,#1\nDAS", []),  # H = 1
                               ("MOVW A,#back\nPUSHW A\nMOVW A,#0x30\nPUSHW A\nRETI\nback:", [])):
            with self.subTest(before):
                self.assertEqual(whats(called(f"{before}\n{save}")), wanted)

    def test_an_image_without_a_start(self):
        m = Machine(image=assemble(f".org {CODE}\nRET"))
        m.call(CODE, sp=0x0480)
        self.assertEqual((m.assumed, whats(m)), ({13: 1}, []))

    def test_an_image_with_a_wrong_mode_byte(self):
        image = assemble(f".org {CODE}\nNOP\nNOP\nRET{START.replace('.db 0', '.db 1')}")
        loaded_later = Machine()
        loaded_later.load(image)
        for m in (Machine(image=image), loaded_later):
            self.assertFalse(m.started)
            m.call(CODE, sp=0x0480)
            self.assertTrue(m.started)  # so from now on the program itself would run
            self.assertEqual((m.assumed, whats(m)), ({13: 1}, [13]))
            self.assertEqual(str(m.report()).count("assumption 13"), 1)

    def test_the_mode_byte_in_images_of_every_shape(self):
        good = bytes(0x7FFD) + b"\x00\x90\x00"  # 8000 to FFFF; only NOPs before the mode byte
        with tempfile.TemporaryDirectory() as folder:
            binary, padded, hexed = (Path(folder) / name for name in ("a.bin", "b.bin", "c.hex"))
            for mode, wanted in ((0x00, []), (0x01, [13]), (0xFF, [13])):
                whole = good[:0x7FFD] + bytes([mode]) + good[0x7FFE:]
                binary.write_bytes(whole)
                record = bytes([4, 0xFF, 0xFC, 0, 0, mode, 0x90, 0])
                hexed.write_text(f":{record.hex()}{-sum(record) & 0xFF:02x}\n:00000001FF\n")
                for image, base in (
                    (binary, 0x8000),
                    (whole, 0x8000),
                    (hexed, None),
                    ({0x8000: whole}, None),
                    ({0xFFF0: whole[-16:]}, None),
                    ({0xFFF0: whole[-16:-2]}, None),  # its last byte is the mode byte
                    ({0xFFFD: whole[-3:]}, None),
                ):
                    with self.subTest(mode=mode, image=str(image)[:30]):
                        self.assertEqual(whats(Machine(image=image, base=base)), wanted)
                        m = Machine()
                        m.load(image, base=base)
                        self.assertEqual((m.assumed, whats(m)), ({13: 1}, wanted))
            # A routine alone, filled up with FF to the size of the flash.
            padded.write_bytes(b"\x20".ljust(0x8000, b"\xff"))
            self.assertEqual(whats(Machine(image=padded, base=0x8000)), [13])
        # Next to the mode byte, on both sides of it.
        self.assertEqual(whats(Machine(image={0xFFFC: b"\x01", 0xFFFE: b"\x90\x01"})), [])

    def test_a_second_image_with_or_without_a_wrong_mode_byte(self):
        good, wrong = {0xFFFD: b"\x00\x90\x00"}, {0xFFFD: b"\x01\x90\x00"}
        m = Machine(image=good)
        m.load(wrong)
        self.assertEqual((m.assumed, whats(m)), ({}, [13]))
        self.assertIn("other than 00 (no reset has read one yet)", str(m.report()))
        m.load(good)  # now none will
        m.reset()
        self.assertEqual((m.assumed, whats(m)), ({}, [13]))
        self.assertIn("other than 00 (no reset has read one yet)", str(m.report()))
        m.load(wrong)
        m.reset()
        self.assertEqual([(item.what, item.count) for item in m.report().unusual], [(13, 1)])
        m = Machine(image=wrong)
        m.load(good)
        m.reset()
        self.assertEqual((m.assumed, whats(m)), ({13: 1}, [13]))

    def test_assumptions_of_the_second_half(self):
        for code, registers, wanted in (
            ("MOV A,#0x11\nADDC A,#0x11\nMOV A,#0x11\nDAA", {}, {1: 1}),
            ("ADDCW A\nMOVW A,PS\nCMP A,#1\nMOVW A,PS", {}, {2: 2}),
            ("CLRC\nMOV A,#0x5D\nADDC A,#0x37\nDAA", {}, {5: 1}),
            ("MOV A,@IX-1", {"ix": 0}, {8: 1}),
            ("MOVW 0xFF,A", {}, {10: 1}),
        ):
            with self.subTest(code):
                m = called(code, **registers)
                self.assertEqual(m.assumed, wanted)
                self.assertEqual({i.what: i.count for i in m.report().unusual}, wanted)

    def test_a_store_ahead(self):
        m = Machine()
        m.ram[0x0100:0x0108] = assemble(
            ".org 0x100\nMOV A,#1\nMOV 0x106,A\nNOP\nNOP\nRET")[0x0100]
        m.call(0x0100, sp=0x0480)
        self.assertEqual((m.assumed, whats(m)), ({4: 1, 13: 1}, [4]))

    def test_notes(self):
        m = called("MOV A,0x100\nMOV A,0x60\nMOV A,0x60", "read-unwritten")
        self.assertEqual(whats(m), ["read-unwritten", "unbuilt-read"])
        self.assertEqual([item.count for item in m.report().unusual], [1, 2])
        m = called("DIVU A\n.db 0x44", "divide-by-zero", "undefined-opcode", a=0, t=1)
        self.assertEqual(whats(m), [6, 7, "undefined-opcode", "divide-by-zero"])

    def test_every_note_is_explained(self):
        m = Machine()
        possible = set()
        for reason, number in m._reasons.items():
            if number >= lib.STOP_UNDEFINED_OPCODE:
                try:
                    m.note(reason)
                    possible.add(reason)
                except ValueError:
                    pass
        self.assertEqual(set(NOTES), possible)


class EndingTest(unittest.TestCase):
    def test_a_run_that_ended_quietly_is_remembered(self):
        m = Machine(image=assemble(
            f".org {CODE}\nNOP\nMOV 0x60,#1\nRET\n.org 0x9100\nRET{START}"))
        m.run(max_instructions=1)
        self.assertEqual(whats(m), [])
        self.assertEqual(m.run(max_cycles=100).reason, "unbuilt")
        m.call(0x9100, sp=0x0480)
        item, = m.report().unusual
        self.assertEqual((item.what, item.count), ("ending", 1))
        self.assertTrue(str(item).startswith(
            "a run ended with unbuilt at PC 9001 (MOV 0x60,#0x01): write of 01 to IBCR00"))
        # The same again is the same line, also while it is an error that was raised.
        m.run(max_cycles=100)
        self.assertEqual([item.count for item in m.report().unusual], [2])
        self.assertRaises(StopError, m.run_for, cycles=100)
        self.assertEqual([item.count for item in m.report().unusual], [3])
        # Neither a reset nor going on afterwards takes it back.
        m.log_register(0x60)
        m.reset()
        m.run_for(cycles=3)
        self.assertEqual([item.count for item in m.report().unusual], [2])

    def test_other_places_are_other_lines(self):
        m = Machine(image=assemble(f".org {CODE}\nMOV 0x60,#1\nMOV 0x61,#1\nRET{START}"))
        m.run(max_cycles=100)
        m.log_register(0x60)
        m.run(max_cycles=100)
        self.assertEqual([(item.what, item.count) for item in m.report().unusual],
                         [("ending", 1)] * 2)

    def test_an_ending_that_was_raised_goes_with_the_next_run(self):
        m = Machine(image=assemble(f".org {CODE}\nMOV 0x60,#1\nRET{START}"))
        self.assertRaises(StopError, m.run_for, cycles=100)
        self.assertRaises(StopError, m.run_until, pc=0x9003)
        self.assertEqual(whats(m), ["ending"])
        m.log_register(0x60)
        m.run_for(cycles=4)
        self.assertEqual(whats(m), [])

    def test_an_ending_that_was_allowed_is_remembered(self):
        m = Machine(image=assemble(f".org {CODE}\nMOV 0x60,#1\nRET{START}"))
        m.run_for(cycles=100, allow="unbuilt")
        m.run_until(pc=0x9003, allow="unbuilt")
        self.assertEqual([item.count for item in m.report().unusual], [2])

    def test_a_call_that_fails(self):
        m = Machine(image=assemble(f".org {CODE}\n.db 0x44{START}"))
        with self.assertRaises(StopError):
            m.call(CODE, sp=0x0480)
        self.assertEqual(whats(m), ["ending"])

    def test_the_text_is_that_of_the_moment(self):
        m = Machine()
        m.ram[0x0100:0x0103] = b"\x85\x60\x01"  # MOV 0x60,#1
        m.reg.pc = 0x0100
        m.run(max_cycles=100)
        m.ram[0x0100:0x0103] = bytes(3)
        self.assertIn("PC 0100 (MOV 0x60,#0x01): write of 01", str(m.report()))

    def test_an_interrupted_run_has_no_ending(self):
        m = Machine(image=assemble(f".org {CODE}\n.db 0x44{START}"))
        self.assertRaises(StopError, m.run_for, cycles=10)
        self.assertEqual(whats(m), ["ending"])
        with unittest.mock.patch.object(m, "_run_on", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, m.run, max_cycles=10)
        self.assertEqual(whats(m), [])

    def test_a_call_that_is_refused(self):
        m = Machine(image=assemble(f".org {CODE}\nMOV 0x60,A\nRET{START}"), log_limit=1)
        m.log_register(0x60)
        m.call(CODE, sp=0x0480)
        self.assertEqual(whats(m), [])
        with self.assertRaisesRegex(StopError, "^log-limit"):
            m.call(CODE, sp=0x0480)
        self.assertIn("ended with log-limit", m.report().unusual[0].text)
        m.log.clear()
        m.call(CODE, sp=0x0480)
        self.assertEqual(whats(m), [])

    def test_a_limit_that_was_asked_for_is_no_bad_ending(self):
        m = Machine(image=assemble(f".org {CODE}\nx: JMP x{START}"))
        self.assertEqual(m.run(max_cycles=100, until_pc=0x9100).reason, "cycle-limit")
        self.assertRaises(StopError, m.run_until, pc=0x9100, max_cycles=100)
        self.assertRaises(StopError, m.call, CODE, sp=0x0480, max_cycles=100)
        self.assertEqual(whats(m), [])

    def test_no_start_and_a_full_log(self):
        m = Machine()
        self.assertEqual(whats(m), [])
        m.run(max_cycles=1)
        self.assertIn("ended with not-started", m.report().unusual[0].text)
        m = Machine(image=assemble(f".org {CODE}\nx: XOR A\nMOV 0x60,A\nJMP x{START}"),
                    log_limit=1)
        m.log_register(0x60)
        self.assertEqual(m.run(max_cycles=1_000_000).reason, "log-limit")
        self.assertIn("ended with log-limit", m.report().unusual[0].text)
        # Whoever goes on has seen it, and nothing is lost.
        m.log.clear()
        m.run(max_cycles=100)
        self.assertEqual(whats(m), [])


class TextTest(unittest.TestCase):
    def test_a_failed_test_says_what_is_in_it(self):
        m = called("CLRC\nMOV A,#0x5D\nADDC A,#0x37\nDAA\nMOV A,0x100", "read-unwritten")
        for check in (self.assertFalse, lambda items: self.assertEqual(items, ())):
            with self.assertRaises(AssertionError) as caught:
                check(m.report().unusual)
            self.assertIn("assumption 5: DAA where its table has no line", str(caught.exception))
            self.assertIn("read-unwritten", str(caught.exception))

    def test_a_reset_by_the_program_and_a_sleep_for_good(self):
        for command, reason in ((1, "asleep"), (2, "reset")):
            m = Machine("test", assemble(f".org {CODE}\nMOV 0x18,#{command}\nNOP{START}"))
            self.assertEqual(m.run(max_cycles=100).reason, reason)
            self.assertEqual(whats(m), ["ending"])
            self.assertIn(f"a run ended with {reason}", str(m.report()))

    def test_settings(self):
        m = Machine("mb95f632h", seed=7, log_limit=None)
        self.assertEqual(m.report().settings, (
            "seed 7", "no stack floor", "no log limit", *CLOCKS, *MORE_CLOCKS,
            "this member of the series is untested"))
        m = Machine(seed=7)
        m.stack_floor = 0x0200
        m.note("read-unwritten")
        m.stop_on("read-unwritten")
        m.stop_on("unbuilt-read")
        m.log_register(0x0002)
        m.log_register(0x0060, reads=0x40)
        self.assertEqual(m.report().settings, (
            "seed 7", "stack floor 0200", "log limit 1,000,000 entries", *CLOCKS, *MORE_CLOCKS,
            "read-unwritten stops",
            "unbuilt-read stops", "writes to PDR1 logged",
            "writes to IBCR00 logged, reads give 40"))
        # A setting that was refused isn't one.
        before = m.report()
        for refused in (lambda: m.note("unbuilt"), lambda: m.log_register(0x0002, reads=1),
                        lambda: m.stop_on("pc")):
            self.assertRaises(ValueError, refused)
        self.assertEqual(m.report(), before)

    def test_a_report_stays_as_it_was(self):
        m = called("CMPW A")
        report = m.report()
        text = str(report)
        m.call(CODE, sp=0x0480)
        self.assertEqual((str(report), report.assumed), (text, {11: 1}))
        self.assertEqual(m.report().assumed, {11: 2})
        with self.assertRaises(dataclasses.FrozenInstanceError):
            report.cycles = 0

    def test_the_bare_processor(self):
        report = Machine("cpu").report()
        self.assertEqual((report.chip, report.lowest_sp), ("cpu", None))
        self.assertIn("lowest SP      no push", str(report))


class DocumentationTest(unittest.TestCase):
    def test_titles_and_halves(self):
        page = (ROOT / "docs/assumptions.md").read_text(encoding="utf-8")
        headings = re.findall(r"^### (\d+)\. (.*)$", page, re.M)
        self.assertEqual(sorted((int(number), title) for number, title in headings),
                         [(number, entry.title) for number, entry in ASSUMPTIONS.items()])
        page = (ROOT / "docs/report.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| (\d+) (.*?) \| (first|second)\b[^|]* \| .+ \|$", page, re.M)
        self.assertEqual(rows, [
            (str(number), entry.title, "first" if entry.always else "second")
            for number, entry in ASSUMPTIONS.items()])

    def test_the_core_has_the_same_numbers(self):
        header = (ROOT / "src/machine.h").read_text(encoding="utf-8")
        numbers = [int(number) for number in re.findall(r"^    ASSUME_\w+ = (\d+),", header, re.M)]
        self.assertEqual(numbers, list(ASSUMPTIONS))


if __name__ == "__main__":
    unittest.main()
