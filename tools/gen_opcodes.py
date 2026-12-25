"""Write the instruction names of isa/f2mc8fx.toml into f2mc8emu/_opcodes.py.

The package needs them where there is no checkout, so the result is committed. Usage, from the
top of the checkout: python3 -m tools.gen_opcodes
"""

import tomllib
from pathlib import Path

from tools.gen_decoder import read_rows

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "isa" / "f2mc8fx.toml"
TARGET = ROOT / "f2mc8emu" / "_opcodes.py"


def read_aliases(text, rows):
    mnemonics = {row["name"].split()[0] for row in rows.values()}
    aliases = {}
    for group in tomllib.loads(text).get("alias", []):
        for name, same_as in group["names"].items():
            if name in mnemonics or name in aliases or same_as not in mnemonics:
                raise ValueError(f"bad alias {name} for {same_as}")
            aliases[name] = same_as
    return aliases


def generate(text):
    rows = read_rows(text)
    names = [None if rows[code]["op"] == "undefined" else rows[code]["name"] for code in range(256)]
    lines = [
        '"""Made by tools/gen_opcodes.py from isa/f2mc8fx.toml. Don\'t edit."""',
        "",
        "# The instruction of each opcode, None if there is none.",
        "NAMES = (",
        *(f"    {_quoted(name)},  # {code:02X}" for code, name in enumerate(names)),
        ")",
        "",
        "# Other names of a mnemonic.",
        "ALIASES = {",
        *(f'    "{name}": "{same_as}",' for name, same_as in read_aliases(text, rows).items()),
        "}",
    ]
    return "\n".join(lines) + "\n"


def _quoted(name):
    return "None" if name is None else f'"{name}"'


def main():
    TARGET.write_text(generate(SOURCE.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
