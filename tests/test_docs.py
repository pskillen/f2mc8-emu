"""What the documentation shows is what happens."""

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from examples import call_routine
from examples.terminal import program

from f2mc8emu import Expect, Machine, Peer, SerialError, library_path
from f2mc8emu.asm import AssemblyError, assemble

ROOT = Path(__file__).resolve().parent.parent


class DocsTest(unittest.TestCase):
    def test_the_example_prints_what_the_readme_says(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            call_routine.main()
        self.assertIn("sent a5 in", output.getvalue())
        self.assertIn(output.getvalue(), (ROOT / "README.md").read_text())

    def test_a_script_outside_the_checkout(self):
        self.assertIn("PYTHONPATH=/path/to/f2mc8-emu python3 my_test.py",
                      (ROOT / "README.md").read_text())
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "my_test.py"
            script.write_text("import f2mc8emu; print(f2mc8emu.Machine().chip)")
            paths = {"PYTHONPATH": str(ROOT), "F2MC8_LIBRARY": str(library_path())}
            done = subprocess.run([sys.executable, script.name], cwd=folder, text=True,
                                  env=os.environ | paths, stdout=subprocess.PIPE, check=True)
        self.assertEqual(done.stdout, "mb95f636k\n")

    def test_the_page_about_the_assembler(self):
        text = (ROOT / "docs/assembler.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
        output, names = io.StringIO(), {}
        with contextlib.redirect_stdout(output):
            for kind, code in blocks:
                if kind == "python":
                    exec(code, names)
        self.assertEqual(output.getvalue(), "42\n" + blocks[-1][1])

        # The two examples about DP, which the text gives in passing.
        direct, = re.findall(r"DP = (\d), `(MOV A,.*?)` reads address `(.*?)`", text)
        extended, = re.findall(r"`(MOV A,ext.*?)` reads address `(.*?)` whatever DP is", text)
        for dp, line, addr in (direct, *((dp, *extended) for dp in range(8))):
            with self.subTest(line, dp=dp):
                m = Machine(image=assemble(f".org 0x9000\n{line}\nRET"))
                m.reg.dp = int(dp)
                m.ram[int(addr, 16)] = 0x5A
                self.assertEqual(m.call(0x9000, sp=0x0480).a, 0x5A)

        whole, = (code for kind, code in blocks if kind == "asm")
        program = assemble(whole)
        m = Machine(image=program)
        m.run_until(pc=program.labels["stop"])
        self.assertEqual(m.reg.a, 0x33)

        with self.assertRaises(AssemblyError) as caught:
            assemble("\n.org 0\nMOV A,#300")
        self.assertIn(("text", f"{caught.exception}\n"), blocks)

    def test_the_page_about_the_report(self):
        text = (ROOT / "docs/report.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
        output = io.StringIO()
        names = {"self": self}
        with contextlib.redirect_stdout(output):
            exec(blocks[0][1], names)
        self.assertEqual(("text", output.getvalue()), blocks[1])
        # It shows a run that isn't ordinary, so the check for that must fail.
        *ordinary, (_, expected), (_, about_banks) = blocks[2:]
        in_readme, = re.findall(r"`(assert .*?)`", (ROOT / "README.md").read_text())
        self.assertEqual(len(ordinary), 2)
        for code in (*(code for _, code in ordinary), in_readme):
            with self.subTest(code), self.assertRaises(AssertionError) as caught:
                exec(code, names)
            self.assertIn("assumption 5: DAA", str(caught.exception))
        exec(expected, names)
        exec(about_banks, names)

    def test_the_page_about_the_board(self):
        text = (ROOT / "docs/board.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
        output, names = io.StringIO(), {}
        with contextlib.redirect_stdout(output):
            for kind, code in blocks:
                if kind == "python":
                    exec(code, names)
                    if "class Inverter" in code:
                        inverted = names["m"]
        self.assertEqual(output.getvalue(), "".join(b[1] for b in blocks if b[0] == "text"))
        inverted.ram[0x100:0x106] = bytes((0x85, 0x01, 0x01, 0x85, 0x00, 0x01))
        inverted.reg.pc = 0x100
        for output in (1, 0):
            inverted.run_for(cycles=1)
            self.assertEqual(inverted.pin("P01").level, output)
        self.assertEqual(names["m"].pin("P05").level, 1)

    def test_the_page_about_serial_lines(self):
        text = (ROOT / "docs/serial.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
        output, names = io.StringIO(), {}
        with contextlib.redirect_stdout(output):
            for kind, code in blocks:
                if kind == "python":
                    exec(code, names)
        self.assertEqual(output.getvalue(), "".join(b[1] for b in blocks if b[0] == "text"))
        shown, = re.findall(r"^      (the script .*)", text, re.M)
        m = Machine(image=program(["sio"]))
        peer = Peer("sio", [Expect(b"a", within_ms=20)], 38_400)
        peer.attach(m)
        with self.assertRaises(SerialError) as caught:
            peer.finish(m)
        self.assertEqual(str(caught.exception), shown)

    def test_the_pages_about_flash_sweeps_and_pairs(self):
        for page in ("flash", "sweep", "pair"):
            with self.subTest(page):
                text = (ROOT / f"docs/{page}.md").read_text(encoding="utf-8")
                blocks = re.findall(r"^```(\w+)\n(.*?)^```", text, re.M | re.S)
                output, names = io.StringIO(), {}
                with contextlib.redirect_stdout(output):
                    for kind, code in blocks:
                        if kind == "python":
                            exec(code, names)
                    if page == "sweep":
                        print(re.sub(r"\d+ cuts at \d+ points",
                                     "148 cuts at 40 points", str(names["found"])))
                self.assertEqual(output.getvalue(), "".join(b for k, b in blocks if k == "text"))

    def test_every_link_goes_somewhere(self):
        def anchor(title):
            return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")

        pages = [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")]
        for page in pages:
            text = page.read_text(encoding="utf-8")
            for target in re.findall(r"\]\((?!https?:)([^)\s]+)\)", text):
                path, _, part = target.partition("#")
                there = (page.parent / path) if path else page
                with self.subTest(page=page.name, target=target):
                    self.assertTrue(there.exists())
                    if part and there.suffix == ".md":
                        titles = re.findall(r"^#+ (.*)", there.read_text(encoding="utf-8"), re.M)
                        self.assertIn(part, map(anchor, titles))

    def test_every_register_is_in_the_list_of_blocks(self):
        table = re.findall(r"^\|.*?\|.*?\|(.*?)\|", (ROOT / "docs/blocks.md").read_text(), re.M)
        listed = [name.strip() for cell in table for name in cell.split(",")]
        m = Machine()
        names = [m._name(addr) for addr in range(0x1000) if m._name(addr)]
        self.assertEqual(len(names), 170)
        self.assertEqual([name for name in names if listed.count(name) != 1], [])


if __name__ == "__main__":
    unittest.main()
