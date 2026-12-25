# Changelog

## Unreleased

- The processor: every F2MC-8FX instruction, interrupt entry and reset, with
  listed cycles, known extra cycles and data accesses, on 64 KB of plain memory.
- The chip `mb95f636k`, also as `xt95f636k`, and its untested siblings: memory map, all
  registers by name with their reset values, port outputs. Peripherals aren't modelled:
  using one stops the run and names the register.
- `Machine` in Python: load a `.hex` or `.bin` image, run, call one routine, log register
  writes and pin changes. A run ends when the log reaches `log_limit` entries.
- `Machine.report()`: what a run rests on, as text and for tests, with all that was unusual
  in one tuple. `Machine.assumed` counts the assumptions that a run relied on.
- `f2mc8emu.asm`: a small assembler for test programs, and a disassembler. The text of a
  `StopError` shows the instruction it stopped at.
- An example, `examples/call_routine.py`.
- The C interface in `include/f2mc8.h`.
- `f2mc8emu.testing`: the processor one step at a time, and written test cases.
- 1,026 instruction test cases in `tests/cases`, written from the documents alone by
  someone who hadn't seen the emulator.
- A second model of the processor, `ref/refcpu.py`, written by an AI model of another vendor
  from the documents without sight of the core. `make check` compares some random steps,
  `make compare` 10 million. `make faults` plants faults to see that the checks notice.
- `make f2mc8dasm` compares the disassembler with f2mc8dasm, a separate program, on every
  opcode.
- A numbered list of assumptions, each marked by the core when a run relies on it.
- Build, test and packaging skeleton.
