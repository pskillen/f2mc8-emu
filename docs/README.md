# Documentation

| Page | Status | Covers |
|---|---|---|
| [`assumptions.md`](assumptions.md) | written | points the documents leave open, and the choice made for each |
| [`report.md`](report.md) | written | what a test result rests on: `Machine.report()`, and what in it is unusual |
| [`time.md`](time.md) | written | time, events, the order of things between two instructions, interrupts, sleep |
| [`clocks.md`](clocks.md) | written | the machine clock, its waits and trim, the time-base timer, the watchdog, sleep |
| [`lin-uart.md`](lin-uart.md) | written | the LIN-UART: what works, when things happen, how far the two rates may differ, what stops |
| [`composite-timer.md`](composite-timer.md) | written | the composite timers as interval timers, and what of them stops |
| [`uart-sio.md`](uart-sio.md) | written | the UART/SIO: rates, flags, what the receiver tolerates, what stops |
| [`assembler.md`](assembler.md) | written | the assembler for test programs, and the disassembler |
| [`test-cases.md`](test-cases.md) | written | the format of the instruction test cases, and how to run them |
| [`accuracy.md`](accuracy.md) | written, for the processor | how the emulator is checked, and what that can't show |
| [`blocks.md`](blocks.md) | written | which on-chip peripherals and registers are modelled, and how far |
| [`board.md`](board.md) | written | the two sides of a pin, what a program reads, devices that answer the chip, a keypad, snapshots |
| [`bench.md`](bench.md) | written | testing a peripheral without a program: all calls, times and stops |
| [`serial.md`](serial.md) | written | bytes to and from the chip's serial ports, trouble on the line, a scripted other side, recordings |
| [`flash.md`](flash.md) | written | flash that a program writes: commands, times, what stops, and what a power cut leaves |
| [`sweep.md`](sweep.md) | written | cutting the power at many points of an update |
| [`pair.md`](pair.md) | written | two chips connected to each other, or one and a model of your own |

Two sources are also reference pages:

- [`include/f2mc8.h`](../include/f2mc8.h), the C interface. On the bare
  processor, `"cpu"`, functions that need a whole chip return `F2MC8_E_UNSUPPORTED`.
- [`isa/f2mc8fx.toml`](../isa/f2mc8fx.toml), the instruction set: a row for each
  opcode, with the pages it was taken from. The C decoder is generated from it.
