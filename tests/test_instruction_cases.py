"""The cases in tests/cases on the core, and the tools beside them."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from f2mc8emu.testing import Cpu, run_case

FOLDER = Path(__file__).parent / "cases"
TOOLS = FOLDER / "tools"


def run_tool(name, folder):
    # -B: leave no compiled files in the checkout.
    return subprocess.run(
        [sys.executable, "-B", TOOLS / name, folder], capture_output=True, text=True
    )


def show_source(case):
    return ", ".join(f"{entry['doc']} p. {entry['page']}" for entry in case["src"])


class InstructionCasesTest(unittest.TestCase):
    def test_format(self):
        result = run_tool("check_cases.py", FOLDER)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_generator_gives_these_files(self):
        with tempfile.TemporaryDirectory() as folder:
            result = run_tool("make_cases.py", folder)
            self.assertEqual(result.returncode, 0, result.stderr)
            made = {path.name: path.read_bytes() for path in Path(folder).iterdir()}
        present = {path.name: path.read_bytes() for path in FOLDER.glob("*.json")}
        self.assertEqual(sorted(made), sorted(present))
        for name, data in made.items():
            with self.subTest(name):
                self.assertTrue(data == present[name], "run tests/cases/tools/make_cases.py")

    def test_cases(self):
        cpu = Cpu()
        for path in sorted(FOLDER.glob("*.json")):
            for case in json.loads(path.read_text()).get("cases", []):
                with self.subTest(case["id"]):
                    differences = run_case(cpu, case)
                    if differences:
                        lines = [f"{case['title']} ({show_source(case)})", *differences]
                        self.fail("\n  ".join(lines))


if __name__ == "__main__":
    unittest.main()
