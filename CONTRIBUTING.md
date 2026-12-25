# Contributing

An emulator is only useful if you can tell why it behaves as it does. Most of
these rules are about that; the rest keep the repository free of other people's
material.

## Say where behaviour comes from

Name the source for every behaviour you add or change, in the code or its test
and in the pull request. A source is one of:

- a document number and page, such as "002-07004 p. 28", using the number printed
  on the page, not the one a PDF viewer shows;
- a measurement on a real chip: name the exact part, and say what you ran and
  what you saw.

"Some firmware expects it" is not a source. Don't change behaviour to make a
particular program work: find the page or the measurement that shows what the
chip does.

## When the documents don't settle it

If a document is silent, unclear or contradicts itself, don't choose quietly. Add an
entry to [`docs/assumptions.md`](docs/assumptions.md) saying what is open, what you
chose, why, and what measurement would settle it. Give it the next number, and
have the core mark each step that relies on it (`enum assumption` in
`src/machine.h`). Add it to `ASSUMPTIONS` in `f2mc8emu/report.py`, and say in
[`docs/report.md`](docs/report.md) why it is in the half of the report where you put it.

## What must stay out

- Text, tables or figures from a manual, including lightly edited copies.
  Explain it in your own words and cite the page.
- Firmware images, or code taken from them.
- Vendor headers, sample code, tools, or output from vendor tools.
- GPL code, or tables taken from GPL projects. This project is MIT licensed.

## Tests

Every change to behaviour comes with a test. Before you open a pull request, run:

```sh
make check
make sanitize
```

After a change to `isa/f2mc8fx.toml` or to the disassembler, also compare it with
[f2mc8dasm](docs/accuracy.md#another-disassembler), a separate program. A job in CI does
the same. This downloads it, at the commit that `tests/f2mc8dasm.txt` names:

```sh
python3 -m venv build/venv
build/venv/bin/pip install -r tests/f2mc8dasm.txt
make f2mc8dasm F2MC8DASM=build/venv/bin/f2mc8dasm
```

If the two differ, find the page that says which is right. Don't look the answer up in
the other program's source, and don't change our table only to agree with it.

C code is C99 and must compile without warnings under the flags in the
`Makefile`. Python code uses only the standard library and supports Python 3.11.

Add a line to `CHANGELOG.md` for anything a user would notice.
