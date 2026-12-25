# Assembler and disassembler

`f2mc8emu.asm` turns short test programs into bytes, and bytes back into text. It has no
macros, no include files and no linker, and makes no listings: for firmware, use a full
toolchain.

```python
from f2mc8emu import Machine
from f2mc8emu.asm import assemble

program = assemble("""
        .org 0x9000
double: CLRC
        ROLC A          ; A = 2 * A, the low byte only
        RET
""")
m = Machine(image=program)
print(m.call(program.labels["double"], a=21, sp=0x0480).a)  # 42
```

The result is a `Program`: a dict of `{address: bytes}`, which `Machine` and `Machine.load`
take as it is. `labels` has the address of each label. `load` adds to what is there, so a test
program can go beside a firmware image; bytes at the same address are replaced.

## A whole program

`Machine.call` needs no more than the routine. To start at reset, a program also needs the
mode byte and the reset vector:

```asm
COUNT = 3                       ; a constant

        .org 0x9000
start:  MOVW SP, #0x0400
        MOVW EP, #table
        MOV R0, #COUNT
        MOV A, #0
next:   MOV A, @EP              ; the sum moves to T
        CLRC
        ADDC A
        INCW EP
        DEC R0
        BNE next
stop:   JMP stop

table:  .db 1, 2, 0x30

        .org 0xFFFD
        .db 0                   ; mode byte
        .dw start               ; reset vector
```

`m.run_until(pc=program.labels["stop"])` runs it to its end.

## Lines

Each line has any number of labels, then one instruction, directive or constant, or nothing. A
comment starts with `;`. Lines end with LF or CR LF; any other control character but a tab is
an error.

| Written | Does |
|---|---|
| `name:` | gives the address of what follows a name |
| `name = value` | names a value. Everything in it must be defined further up |
| `.org address` | goes on at that address. The first one has to come before any label or code |
| `.db value, ...` | puts bytes, -128 to 255 |
| `.dw value, ...` | puts 16-bit words, -32768 to 65535, high byte first |

A name has letters, digits and `_`, doesn't start with a digit, and is defined once. Upper and
lower case differ in names, and in nothing else. A register's name can't be used. Two lines
can't fill the same address, and nothing can run past `0xFFFF`.

## Instructions

Mnemonics and operands are those of the programming manual (002-07004 p. 40-42 and 228-236).
`BEQ`, `BNE`, `BLO` and `BHS` mean the same as `BZ`, `BNZ`, `BC` and `BNC`.

| In the manual | Write | Range |
|---|---|---|
| `#d8`, `#d16` | `#5`, `#-1`, `#table` | -128 to 255, -32768 to 65535 |
| `dir` | `0x56` | 0 to `0xFF` |
| `ext` | `0x0123`, `table` | 0 to `0xFFFF` |
| `dir:b` | `0x56:3` | bits 0 to 7 |
| `@IX+off` | `@IX+5`, `@IX-5`, `@IX+0` | -128 to +127 |
| `rel` | the address to go to | -128 to +127 bytes from the next instruction |
| `#vct` | `CALLV #3` | 0 to 7 |

A number that doesn't fit is an error. It is never cut.

Three things to know:

- **Branches take an address,** as `JMP` does, where the manual's examples show the distance
  itself. `BNE $` branches to itself.
- **`dir` is the operand, not the address it stands for.** From `0x80` up the processor adds
  the bank in DP: with DP = 1, `MOV A,0x92` reads address `0x0112`.
- **`MOV` and `MOVW` have both `dir` and `ext`.** A value up to `0xFF` that is defined further
  up, or is a plain number, becomes `dir`. Anything else becomes `ext`, also a label further
  down that turns out to be small. `ext(...)` around the operand asks for `ext`:
  `MOV A,ext(0x92)` reads address `0x0092` whatever DP is.

## Values

Numbers are written `18`, `0x12`, `12H`, `0b10010` or `10010B`. One that ends in `H` starts with
a digit: `0FFH`. `$` is the address of the line's instruction or data.

`low(x)` and `high(x)` give the two bytes of a 16-bit value. The operators are, from the first
to be worked out to the last:

| Operators | |
|---|---|
| `-x`, `+x`, `~x` | sign, all bits inverted |
| `*`, `/`, `%` | `/` rounds down |
| `+`, `-` | |
| `<<`, `>>` | |
| `&` | |
| `^` | |
| `\|` | |

## If you know ASxxxx

The F2MC-8 assembler of ASxxxx takes much the same source, and most of what differs is an
error in one of the two. Four things are not: both accept them, and read them differently.
This was found by running version V06.10, not by reading its source.

| Source | Here | ASxxxx |
|---|---|---|
| `MOV A,x` or `MOVW A,x`, with `x = 5` further **down** | `ext`, 3 bytes | `dir`, 2 bytes |
| the same with a **label** `x:` further up, at an address up to `0xFF` | `dir`, 2 bytes | `ext`, 3 bytes |
| `6 & 3 ^ 1` | `&` first: 3 | `^` first: 2 |
| `.dw -7/2`, also with `%` and `>>` | with the sign, rounded down: `0xFFFC` | as 16 bits without a sign: `0x7FFC` |

The first two change the length and the cycles, and from `0x80` up also the address if DP
isn't 0. Storing with `MOV x,A` or `MOVW x,A` is the same. A plain number, and a constant
defined further up, are `dir` in both. Parentheses settle the third.

ASxxxx wants a negative offset as `@IX+-5`. That works here too, so write it for source that
goes through both. ASxxxx also cuts a number that is too big without a word, where this
assembler gives an error.

## Errors

`assemble` raises `AssemblyError` at the first mistake it finds. Its `line`, `text` and `reason`
are also in the message:

```text
line 3: MOV A,#300: 300 (0x12c) doesn't fit #d8, which takes -128 to 255
```

It goes through the program twice, first for the addresses and then for the values, so the first
mistake it finds isn't always the one nearest the top.

## Disassembler

`decode(data, addr)` gives the one instruction at the start of `data`, `disassemble(data, addr)`
a list of all in it. `addr` is the address of the first byte.

```python
from f2mc8emu.asm import disassemble

for line in disassemble(m.ram[0x9000:0x9003], 0x9000):
    print(line)
```

```text
9000  81        CLRC
9001  02        ROLC A
9002  20        RET
```

Each has `addr`, `data`, `text` and `is_data`. The text, assembled at the same address, gives
the same bytes. Two things are shown as `.db`, with `is_data` true: the undefined opcode `44`,
as one byte, and an instruction whose end is missing, with all bytes that are left. Data in
between code can't be told from instructions, so start at the address of one.

The text of a `StopError` has the instruction at PC, from the same function.

## Where the encodings come from

The assembler, the disassembler and the processor all use
[`isa/f2mc8fx.toml`](../isa/f2mc8fx.toml), so an error there would be in all three, and going
from one to another wouldn't show it. `tests/test_asm.py` therefore also has bytes written by
hand from the manual, and `make f2mc8dasm` compares the disassembler with [another
one](accuracy.md#another-disassembler). The package has a copy of the names in
`f2mc8emu/_opcodes.py`; run `make opcodes` after a change to the table.
