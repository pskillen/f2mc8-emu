# f2mc8-emu

A software emulator for the Fujitsu F2MC-8FX MB95630H series of 8-bit
microcontrollers, for testing firmware on a PC. Fujitsu's own papers would call
a program like this a simulator: it is software only and needs no hardware.

It was written to test firmware for an MB95F636K-based handset.

## Status

**Nothing runs yet.** The repository holds a build, a test and a
library that can only report its version. There is no processor, no memory and no
peripheral model, so it can't load or run firmware.

The plan is a core in C99 with no dependencies, driven from a Python package
that uses only the standard library.

## What it isn't

- It contains no vendor code, headers, tools or firmware. You supply your own
  firmware image.
- It is not connected with, or endorsed by, Fujitsu, Infineon (which now
  publishes the Cypress documents for these chips) or XTX (which sells the
  similar XT95F630K series). F2MC is a trademark of its owner.
- It is not a hardware debugger, and it doesn't talk to a real chip.

## What a passing test will and won't prove

Once there is something to run, a passing test will show that your firmware
behaves as expected on this model of the chip. That is good for catching
mistakes in logic, sequence and use of the peripherals.

It won't prove that the firmware works on a real chip. The model is written from
published documents, which have gaps and errors, and no real chip has been
compared with it. Analogue behaviour, electrical limits and exact timing are
beyond what a test here can settle. Where the documents leave a point open, the
choice made will be written down in the project's assumptions list. Test on
hardware before you rely on anything.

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

To try the library from the top of the checkout:

```sh
python3 -c 'import f2mc8emu; print(f2mc8emu.library_version())'
```

The Python package finds the library in the checkout's `build/` directory, or
at the path in the `F2MC8_LIBRARY` environment variable. For now it is meant to
be used from a checkout: an installed package would not include the library.

## Layout

| Path | Holds |
|---|---|
| `include/` | the C interface |
| `src/` | the C library |
| `f2mc8emu/` | the Python package |
| `tests/` | the tests |
| `docs/` | documentation; [the index](docs/README.md) says what is planned |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), above all the rules on sources.
[NOTICE.md](NOTICE.md) lists the documents the project draws on.

## Licence

[MIT](LICENSE).
