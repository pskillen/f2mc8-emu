# Documentation

| Page | Status | Covers |
|---|---|---|
| [`assumptions.md`](assumptions.md) | written, for the processor | points the documents leave open, and the choice made for each |
| `accuracy.md` | planned | how the emulator is checked, and what is simplified |
| `blocks.md` | planned | which on-chip peripherals and registers are modelled, and how far |
| `board.md` | planned | how to describe the circuit around the chip |
| `peers.md` | planned | how to connect something to the chip's serial lines |

Two sources are also reference pages:

- [`include/f2mc8.h`](../include/f2mc8.h), the C interface. Functions that need a
  whole chip return `F2MC8_E_UNSUPPORTED` for now.
- [`isa/f2mc8fx.toml`](../isa/f2mc8fx.toml), the instruction set: a row for each
  opcode, with the pages it was taken from. The C decoder is generated from it.
