# Changelog

## Unreleased

- The processor: every F2MC-8FX instruction, interrupt entry and reset, with
  listed cycles, known extra cycles and data accesses, on 64 KB of plain memory.
- The C interface in `include/f2mc8.h`. What needs a whole chip isn't there yet.
- `f2mc8emu.testing`: the processor one step at a time, and written test cases.
- 1,026 instruction test cases in `tests/cases`, written from the documents alone by
  someone who hadn't seen the emulator.
- A numbered list of assumptions, each marked by the core when a run relies on it.
- Build, test and packaging skeleton.
