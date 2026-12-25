# Outside sources

This project includes no third-party code. These are the outside sources it
draws on, and how each is used.

## Documents

The emulator's behaviour is written from three published documents:

| Number | Title | Used for |
|---|---|---|
| 002-07004 Rev. \*B | F2MC-8FX Programming Specifications | the processor: registers, instructions, flags and cycle counts |
| MN702-00009-2v0-E | New 8FX MB95630H Series Hardware Manual | the on-chip peripherals, clocks, resets and interrupts |
| 002-04627 Rev. \*D | MB95630H Series, New 8FX 8-bit Microcontrollers (datasheet) | memory sizes, pins and electrical figures |

They belong to their publishers. They are cited by document number and page, and
are not copied, quoted or distributed here. Page numbers refer to the revisions
above, and are the numbers printed on the pages, not the ones a PDF viewer shows.

## Tools

Two. Each was run as a separate program, and nothing here needs either to build, run or
pass `make check`.

[f2mc8dasm](https://github.com/mnaberez/f2mc8dasm), a disassembler for F2MC-8 chips by
Mike Naberezny, under the BSD 3-Clause licence. Thank you: it is a second opinion on
every opcode. `make f2mc8dasm` runs it and compares what it prints with this project's
disassembler. None of its code or tables is included or was read to write this project.

[ASxxxx](https://shop-pdp.net/ashtml/) V06.10, a collection of assemblers by Alan R.
Baldwin, under the GPL: its F2MC-8 assembler `asf2mc8` and its linker `aslink`. They were
run by hand to compare their bytes with those of this project's assembler, and to find
where the two read the same source differently, which
[`docs/assembler.md`](docs/assembler.md#if-you-know-asxxxx) lists. No test runs them,
their source wasn't read, and nothing of them is included.

## Trademarks

F2MC is a trademark of its owner. Company and product names are used only to say
which chips and documents are meant.
