# f2mc8-emu

A software emulator for the Fujitsu F2MC-8FX MB95630H series of 8-bit
microcontrollers, for testing firmware on a PC. Some vendors call a program like
this a simulator: it is software only and needs no hardware.

It was written to test firmware for an MB95F636K-based handset.

## Status

**Single routines and small programs can be tested; whole firmware can't yet.** Every F2MC-8FX
instruction works, with its cycle count, flags and memory accesses, and so do
interrupt entry and reset. The chip has its memory map, all its registers by name,
and its ports. You can load an image, call a routine in it, and see its result,
its cycles, the pins it moved and the registers it wrote.

Time passes with the cycles, and a test can do something [at a given time](docs/time.md).
[Devices](docs/board.md) written in Python can watch what the chip does to its pins and
answer, and a program reads the answer: [`examples/keypad.py`](examples/keypad.py) has a keypad
and a program that scans it. A machine can go back to a snapshot.
The [clocks](docs/clocks.md), the time-base timer, sleep, resets and the watchdog work,
and so do the [composite timers](docs/composite-timer.md) as interval timers, and the
[UART/SIO](docs/uart-sio.md) and the [LIN-UART](docs/lin-uart.md) in asynchronous mode. A test talks
to them [in bytes, or by a script](docs/serial.md) that plays the other side;
[`examples/terminal.py`](examples/terminal.py) is a small program with all of this, from its reset on.
A program can write its own [flash](docs/flash.md), and a test can [cut the power](docs/sweep.md) at many
points of that: [`examples/update.py`](examples/update.py) has a boot loader that survives it, and one
that doesn't. [Two chips](docs/pair.md) can be connected to each other.
There are no other timers or serial ports, and no interrupts from pins yet. A
program that sets one up is stopped with a message that names the register. One that
only reads such a register gets its reset value and runs on, and `Machine.notes`
counts it; `stop_on("unbuilt-read")` makes it stop as well.
[What is modelled](docs/blocks.md) has the list.

The core is C99 with no dependencies. The Python package that drives it uses only
the standard library.

## What it isn't

- It contains no vendor code, headers, tools or firmware. You supply your own
  firmware image.
- It is not connected with, or endorsed by, Fujitsu, Infineon (which now
  publishes the Cypress documents for these chips) or XTX (which sells the
  similar XT95F630K series). F2MC is a trademark of its owner.
- It is not a hardware debugger, and it doesn't talk to a real chip.

## What a passing test will and won't prove

A passing test shows that your code behaves as expected on this model of the
chip. That is good for catching mistakes in logic and sequence, and in the use of
the peripherals once they are modelled.

It won't prove that the firmware works on a real chip. The model is written from
published documents, which have gaps and errors, and no real chip has been
compared with it. Analogue behaviour, electrical limits and exact timing are
beyond what a test here can settle. Where the documents leave a point open, the
choice made is in the [assumptions list](docs/assumptions.md). Test on hardware
before you rely on anything.

## Build and test

You need Linux, `make`, a C99 compiler available as `cc`, and Python 3.11 or
later as `python3`. Nothing is downloaded.

```sh
make            # build/libf2mc8.so
make check      # build, then run the tests
make sanitize   # the same tests against a build with memory and undefined-behaviour checks
make clean      # remove what the build made
```

`make sanitize` needs GCC and its AddressSanitizer and
UndefinedBehaviorSanitizer libraries.

## Quick start

[`examples/call_routine.py`](examples/call_routine.py) assembles a small routine that
sends a byte over two pins, calls it, and reads the byte back from the pin changes:

```console
$ make
$ python3 -m examples.call_routine
sent a5 in 62 instructions, 23 pin changes
207 cycles by the manual's tables, 325 with extras
```

The same with your own firmware, from the top of the checkout:

```python
from f2mc8emu import Machine

m = Machine("mb95f636k", "firmware.hex")  # or "firmware.bin", base=0x8000
m.record_pins("P05")
result = m.call(0x9000, a=0x12, sp=0x0480)
print(result.a, result.cycles, result.cycles_with_extras, m.log)
```

For a test program of your own, `f2mc8emu.asm` has a small
[assembler and disassembler](docs/assembler.md).

Neither cycle count is exact. The manual leaves open when some instructions take
longer: `cycles` leaves those extras out, `cycles_with_extras` takes each at one
cycle ([assumption 14](docs/assumptions.md)).
`Machine.time_ps` follows the first one unless told otherwise; [time](docs/time.md) has more.

`print(m.report())` says what a result rests on, and whether the run did something a tester
should look at. A test can end with `assert not m.report().unusual, m.report()`; the
[page about the report](docs/report.md) says what that covers.

If a run ends for another reason than the one you asked for, it raises `StopError`,
and the text says what happened, at which instruction, and at which register. `Machine.run` returns
the reason instead. To go on past something that isn't modelled, use
`log_register`; to have one kind of trouble counted instead of stopping, use `note`.

Each logged write and pin change stays in `m.log` until you clear it. So that a long run
can't fill the computer's memory, a run ends with the reason `log-limit` once there are
about 1,000,000 entries. Call `m.log.clear()` or raise `m.log_limit`, and it goes on.

To use the package from a script anywhere else, put the checkout on Python's path. There is
nothing to install:

```sh
PYTHONPATH=/path/to/f2mc8-emu python3 my_test.py
```

The Python package finds the library in the checkout's `build/` directory, or
at the path in the `F2MC8_LIBRARY` environment variable. For now it is meant to
be used from a checkout: an installed package would not include the library.

## Layout

| Path | Holds |
|---|---|
| `include/` | the C interface |
| `isa/` | the instruction set as a table |
| `src/` | the C library |
| `f2mc8emu/` | the Python package |
| `tools/` | the generators that turn the table into C and into Python |
| `ref/` | a second model of the processor, for [comparison](docs/accuracy.md) only |
| `tests/` | the tests |
| `examples/` | small programs that use the package |
| `docs/` | documentation; [the index](docs/README.md) says what is planned |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), above all the rules on sources.
[NOTICE.md](NOTICE.md) lists the documents the project draws on.

## Licence

[MIT](LICENSE).
