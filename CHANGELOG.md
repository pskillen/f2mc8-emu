# Changelog

## Unreleased

## 0.1.0 (2026-12-25)

The first version. It is good for testing single routines of F2MC-8FX firmware on a PC: their
results, their cycles, the pins they move and the registers they write. It can't run whole
firmware, because no peripheral but the port outputs is modelled, and it has never been
compared with a real chip.

What is emulated:

- The processor: every F2MC-8FX instruction, interrupt entry and reset, with listed cycles,
  known extra cycles and data accesses. The chip `cpu` is the processor alone, on 64 KB of
  plain memory.
- The chip `mb95f636k`, also as `xt95f636k`, and its untested siblings: memory map, all
  registers by name with their reset values, port outputs. Using a peripheral that isn't
  modelled stops the run and names the register; only reading one is counted and goes on.

Using it:

- `Machine` in Python: load a `.hex` or `.bin` image, run, call one routine, log register
  writes and pin changes. A run ends when the log reaches `log_limit` entries.
- `Machine.report()`: what a run rests on, as text and for tests, with all that was unusual
  in one tuple.
- `f2mc8emu.asm`: a small assembler for test programs, and a disassembler. The text of a
  `StopError` shows the instruction it stopped at.
- An example, `examples/call_routine.py`.
- The C interface in `include/f2mc8.h`.
- `f2mc8emu.testing`: the processor one step at a time, and written test cases.

How far to trust it:

- A numbered list of assumptions, for what the documents leave open. The core marks each one
  that a run relies on, and `Machine.assumed` counts them.
- 1,026 instruction test cases in `tests/cases`, written from the documents alone by an AI
  model that hadn't seen the emulator, but is of the same family as the one that wrote it.
- A second model of the processor, `ref/refcpu.py`, written by an AI model of another vendor
  from the documents without sight of the core. `make check` compares some random steps,
  `make compare` 10 million. `make faults` plants faults to see that the checks notice.
- `make f2mc8dasm` compares the disassembler with f2mc8dasm, a separate program, on every
  opcode.
