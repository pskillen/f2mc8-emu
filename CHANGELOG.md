# Changelog

## Unreleased

- Faster short runs in Python, especially with `Pair`. The timing of both machines and the
  handover of pin changes stay the same.

## 0.3.0 (2026-12-27)

From the first real use of the model: a loader that had written SWRE0 before it set WRE passed every
test.

**A program that ran under 0.2.0 can now stop, or see a flag later:**

- **A command after a job's flag was cleared is ignored** (`flash-ignored`), as MN702-00009 p. 563,
  566 and 572 say, unless the reset command F0 came in between. 0.2.0 took the command. Send F0 after
  you clear RDYIRQ, PGMEND, ERSEND or CEREND. A byte written to FSR with bit 5 at 0, such as
  `MOV FSR,#0x02` after a job, clears RDYIRQ; `SETB` and `CLRB` on WRE don't.
  [Assumption 54](docs/assumptions.md) says so now.
- A write that gives up sets PGMTO two machine clocks after HANG and DQ5, not with them (p. 574).

New:

- **[Strict rules](docs/flash.md#strict-rules)**, off by default: `Machine(strict=True)` stops a run at
  what the manual forbids or leaves doubtful, with the new reason `strict`.
- **`Machine.fail_flash`** makes the next write or erase fail, so that a loader's error path can be
  tried. An erase that hangs shows SERS or CERS with HANG in FSR3, and ERSTO or CERTO follow two
  machine clocks later.
- The assumptions 58 to 60.

In C: the option `F2MC8_OPT_STRICT`, the reason `F2MC8_STOP_STRICT`, the detail
`F2MC8_FLASH_FLAG_CLEARED`, and `f2mc8_fail_flash`.

## 0.2.0 (2026-12-26)

Version 0.1.0 could test single routines. This one runs small whole programs, from their reset on. The chip
keeps time, and has its clocks, watchdog, time-base timer, interval timers, two serial ports, inputs, and
flash that a program can write. A test plays the board around it: levels on pins, devices in Python, and the
other side of a serial line. It can go back to a snapshot, cut the power at many points of an update, and
connect two chips. Whole firmware still can't run if it needs one of the
[blocks that are missing](docs/blocks.md), such as the A/D converter, I2C, PPG or interrupts from pins.

Tests written for 0.1.0 can need changes: these come first, and then what is new. No real chip has been compared
with it. The [assumptions](docs/assumptions.md) have grown from 15 to 54, and `Machine.assumed` still says
which of them a run rests on.

What changes for users of 0.1.0:

- Writing to flash no longer stops with `unbuilt`. It does what the chip does,
  or stops with `flash-ignored` or `flash-command`; [`docs/flash.md`](docs/flash.md) lists all five new reasons.
- FSR, FSR2, FSR3, FSR4 and SWRE0, the registers of flash, work: no `unbuilt`, no `unbuilt-read`, and no
  `reads` for them in `log_register`. A test that answered for RDY in FSR has to take that out, as it
  raises `ValueError`.
- `Machine.restore` takes off devices that were attached to the machine after the snapshot.
- `time_ps` in a `Stop`, a `RegisterWrite` and a `PinChange` is a number, where it was `None`.
  On the chip `cpu` it stays `None`.
- Writing ILR0 to ILR5 no longer stops a run, reading one is no longer counted as
  `unbuilt-read`, and `log_register` takes no `reads` for them.
- A run can end with the new reasons `time`, `reset` and `asleep`.
- WATR, PLLC, SYCC, STBC, SYCC2, STBC2, RSRR, TBTC, WDTC, CRTH, CRTL, CRTDA, WDTH and WDTL work.
  Writing them no longer stops a run with `unbuilt`, reading them is no longer counted as
  `unbuilt-read`, and `log_register` takes no `reads` for them. A program that waits for a bit in
  SYCC needs no help any more: take `log_register(0x07, reads=...)` out, it raises `ValueError`.
  A write that changes CRTDA ends a run with `unbuilt-mode`.
- The 14 registers of the composite timers, T00CR0 to TMCR1, work too, with the same consequences:
  no `unbuilt`, no `unbuilt-read`, and no `reads` for them in `log_register`. A program that sets up
  PWM, PWC, input capture or an external clock ends with `unbuilt-mode`.
- SMC10, SMC20, SSR0, TDR0, RDR0, PSSR0 and BRSR0 work as well: no `unbuilt`, no `unbuilt-read`, and
  no `reads` for them in `log_register`. A program that reads RDR0 clears RDRF, and one that sets RXE
  needs a level at P16. Clocked mode and the clock output end a run with `unbuilt-mode`.
- **A program that uses the main clock needs `Machine(crystal_hz=...)`, and has to clear bit 6 of
  SYSC**, for example with `MOV A,#0x83` and `MOV 0x0FE8,A`, as on a chip (MN702-00009 p. 606).
  Without `crystal_hz`, asking for that clock stops with `unbuilt-mode`. Without the write to SYSC,
  MRDY stays 0, and a loop that waits for it never ends. Setting bit 6 again stops with
  `unbuilt-mode` too while main clock mode is selected or in use.
- SCR, SMR, SSR, RDR/TDR, ESCR, ECCR, BGR1 and BGR0 work. `log_register` takes no `reads` for them.
- An image that has bytes at FFBE and FFBF other than A5 96, such as a full image padded with FF,
  gets a hardware watchdog, as on a chip. A program that never feeds it ends with `reset`, after
  1.31 s with the usual sub-CR clock. An image without these bytes gets none.
- The same `seed` gives other contents of RAM than before.
- `pin-conflict` and `pin-floating` are new kinds of trouble. A plain read of a port, which
  stopped with `unbuilt-mode`, now shows the pins, and stops with `pin-floating` if an input
  is open; give it a level with `Machine.pin`. `reserved-setting` can also be about a pin.
- PDR0 reads 0 for its inputs until the program sets their bits in AIDRL, as on the chip.
- Writing PUL0, PUL1, PUL6, PULG, AIDRL or SYSC no longer stops a run, reading one is no longer
  counted as `unbuilt-read`, and `log_register` takes no `reads` for them. Take any
  `log_register(..., reads=...)` for them out: it raises `ValueError`. SYSC still stops for a 1 in
  one of its reserved bits 5 and 4.
- `Stop` has two new last fields, `pin` and `pins`, which are `None` and `()` for all that 0.1.0
  knew.
- In C, a run can end with `F2MC8_STOP_PIN` if a pin is watched. After a log that was full at the
  very start of a run, the next run passes its stop address if it begins there, as any other
  run does.
- Assumption 3 now covers ILR0 to ILR5 too, and has a new title. It and 12 moved to the first
  half of the report, so they are no longer in `unusual`. Look at `Machine.assumed` for them.
- An interrupt entry no longer counts as a use of H, so it doesn't mark assumptions 1 and 2.
  A DAA, DAS or read of PS after the RETI does, where 0.1.0 had forgotten the doubt.
- Assumptions 16 and 17 are new. Both are in the first half.
- The report's text has more lines, and `Report.settings` more entries.

What is new:

- `Machine.time_ps`, `run_for(ms=...)`, `run(max_ms=...)`, and `Machine.at(time_ps, function)`,
  which calls a function at a time. [`docs/time.md`](docs/time.md) has the rules, also for what
  comes first when a block does something while an instruction runs.
- `Machine(time_from=..., main_cr_hz=..., sub_cr_hz=...)`: which count of cycles drives time,
  and how fast the chip's oscillators are.
- `Machine.pin(name)`: what the chip does to a pin, its level, and `drive`, `release` and `pull`
  for what the board does, at once or at a given time. `Machine.wire` connects two pins.
- `Machine.attach(device, *pins)`: a device in Python is told of each change that the chip makes
  to these pins, and its answer is there for the next instruction.
  [`docs/board.md`](docs/board.md) is about both.
- Programs can read pins, and the registers of the ports are complete: pull-ups, AIDRL, and SYSC
  for the pins of ports F and G. Assumptions 25 to 29 are about what the manuals leave open
  there, all in the second half of the report.
- `attach(..., recorded=pins)` hands changes to the device's `on_pins` in lists, without
  interrupting the run. `f2mc8emu.Device` is a base class whose attributes are in snapshots.
- [`examples/keypad.py`](examples/keypad.py): a matrix keypad and a program that scans it.
- `Machine.snapshot()` and `Machine.restore(snapshot)`, devices included.
- `f2mc8emu.testing.Bench`: a chip whose registers a test reads and writes without a program, for
  tests of single peripherals. [`docs/bench.md`](docs/bench.md) has all of it.
- The interrupt level registers ILR0 to ILR5 work.
- `Machine.reset_ps`, the exact time of the last reset, and `reset_ps` in the counts in C.
- `Machine.cycles_asleep`, and in the report the time and the new settings.
- In C: `until_ps` in the arguments of a run, `cycles_asleep` in the counts, three options,
  `F2MC8_RUN_GOES_ON`, `F2MC8_RUN_PAUSES`, `F2MC8_RUN_ANNOUNCES`, `F2MC8_STEP_SLEPT`,
  `f2mc8_get_asleep` and `f2mc8_set_asleep`; `f2mc8_pin_name`, `_level`, `_drive`, `_pull`,
  `_wire` and `_watch`; `f2mc8_bus_access`, `f2mc8_idle` and `f2mc8_get_requests`; `f2mc8_snapshot`,
  `f2mc8_snapshot_size` and `f2mc8_restore`; `F2MC8_E_FULL`. The version of the interface is
  still 1.
- `make speed` measures how fast the emulator is.
- The clocks work: main CR clock, its PLL, a crystal, the sub-CR clock, all dividers, the waits
  for each oscillator, and the trim registers. So do sleep, reset by software, the reset source
  register, the time-base timer, and the watchdog, started by software or by hardware.
  [`docs/clocks.md`](docs/clocks.md) has all of it. `Machine(crystal_hz=..., coarse_step_hz=...,
  fine_step_hz=...)` belong to it, with three more options in C, and the report names them and the
  watchdog that flash selects. There are seven new [assumptions](docs/assumptions.md), 18 to 24.
- The 8/16-bit composite timers work as interval timers, with their interrupts and output pins.
  [`docs/composite-timer.md`](docs/composite-timer.md) has the rules, and what stops. Assumptions 30
  to 34 are new.
- The UART/SIO sends and receives in asynchronous mode, with its baud rate generator, interrupt and
  pins. [`docs/uart-sio.md`](docs/uart-sio.md) has the rules, and what stops. Assumptions 40, 41, 42
  and 44 are new.
- `Machine.serial(name)` sends bytes to a serial port and reads what it has sent, at any rate and in
  all formats that the ports have, with errors, breaks, cut bytes and level changes of your own.
  `Peer` plays the other side by a script, and `on_frame` calls a function for each frame. `Format`
  and `Decoder` turn bytes into timed levels and back without a machine.
  [`docs/serial.md`](docs/serial.md) has all of it.
- [`examples/terminal.py`](examples/terminal.py): a whole small program at 16 MHz, with a tick, a
  keypad, a serial port and a watchdog.
- A reset holds PF2 low until its waits are over, if SYSC has the reset output on, as after a
  power-on. A crystal runs only once SYSC has given it PF0 and PF1. Assumptions 45 to 47 belong to
  these two. In C, a block can have the new function `begin_reset`.
- The LIN-UART works as an asynchronous serial port, operating mode 0, with both its interrupts.
  [`docs/lin-uart.md`](docs/lin-uart.md) has what it does and which bits still stop. Its five
  [assumptions](docs/assumptions.md) are 35 to 39.
- A program can program and erase flash, in both banks: commands with their status bits, times and
  request, the swap of two sectors, and protection. `Machine(flash_times=...)` selects typical or slowest
  times, and `Machine.record_flash()` logs what becomes of each command, as a `FlashEvent`.
  [`docs/flash.md`](docs/flash.md) has all of it. Assumptions 50 to 57 are new. Pausing an erase stops
  with `unbuilt`.
- `Machine.power_cut()`, and `Machine.reset(cause)` with five causes, at any time. A byte or a sector
  that was being written is unknown then: `Machine(unknown_flash=...)`, or `unknown=` for one reset, says
  what a read finds there. `Machine.started` is False if the chip can't start with it.
- [`sweep`](docs/sweep.md) cuts the power at many points of an update and says after which of them something is
  wrong. [`examples/update.py`](examples/update.py) is a boot loader that takes a program over a serial
  port and survives all the cuts that were tried, into either of its slots, and one with a mistake.
  A sweep that had nothing to cut raises an error.
- [`Pair`](docs/pair.md) runs two chips in step, or a chip and an object of your own, with wires between
  their pins.
- Every reset takes the trim of the main CR clock and the hardware watchdog from flash as it is then,
  also after a program has written there. `Machine(factory_trim=...)` is for an image without a trim.
- `Machine.run_to(time_ps)`. `Pin.cancel()`, `Serial.stop()` and `Peer.stop(machine)` take back what waits.
- In C: `f2mc8_log_flash`, `f2mc8_pin_cancel`, three options, `F2MC8_RESET_LOW_VOLTAGE`, two bits of
  memory information and five stop reasons.
- `make speed` also has a program with a serial port at work, and two chips together. A run of the planted
  faults can take those of one file: `make -j2 ONLY=src/pins.c faults`.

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
