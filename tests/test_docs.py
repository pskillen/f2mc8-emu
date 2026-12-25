"""What the documentation shows is what happens."""

import contextlib
import io
import re
import unittest
from pathlib import Path

from examples import call_routine

from f2mc8emu import Machine

ROOT = Path(__file__).resolve().parent.parent


class DocsTest(unittest.TestCase):
    def test_the_example_prints_what_the_readme_says(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            call_routine.main()
        self.assertIn("sent a5 in", output.getvalue())
        self.assertIn(output.getvalue(), (ROOT / "README.md").read_text())

    def test_every_register_is_in_the_list_of_blocks(self):
        table = re.findall(r"^\|.*?\|.*?\|(.*?)\|", (ROOT / "docs/blocks.md").read_text(), re.M)
        listed = [name.strip() for cell in table for name in cell.split(",")]
        m = Machine()
        names = [m._name(addr) for addr in range(0x1000) if m._name(addr)]
        self.assertEqual(len(names), 170)
        self.assertEqual([name for name in names if listed.count(name) != 1], [])


if __name__ == "__main__":
    unittest.main()
