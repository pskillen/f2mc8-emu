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

One, for a test only: [f2mc8dasm](https://github.com/mnaberez/f2mc8dasm), a
disassembler for F2MC-8 chips by Mike Naberezny, under the BSD 3-Clause licence.
Thank you: it is a second opinion on every opcode. `make f2mc8dasm` runs it as a
separate program and compares what it prints with this project's disassembler. None
of its code or tables is included or was read to write this project, and nothing
here needs it to build, run or pass `make check`.

## Trademarks

F2MC is a trademark of its owner. Company and product names are used only to say
which chips and documents are meant.
