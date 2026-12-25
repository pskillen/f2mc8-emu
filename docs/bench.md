# The test bench

`Bench` is a chip without a program. The test itself reads and writes the registers, as
instructions would, and says how much time passes in between. So a test of a peripheral needs
neither code for the chip nor anything about how the emulator is made: the manuals and this page
are enough.

```python
import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench


class PortTest(unittest.TestCase):
    def test_an_output_follows_its_data(self):
        """MN702-00009 p. 84: a pin whose direction bit is 1 outputs its data bit."""
        bench = Bench()
        pin = bench.pin("P05")
        self.assertIsNone(pin.output)              # p. 85: a reset makes it an input
        bench.write("PDR0", 0x20)
        self.assertIsNone(pin.output)
        bench.write("DDR0", 0x20)
        self.assertEqual(pin.output, 1)
        bench.write("PDR0", 0x00)
        self.assertEqual(pin.output, 0)

    def test_a_bit_instruction_reads_the_data(self):
        """P. 84: whatever level the pin has."""
        bench = Bench()
        bench.write("PDR0", 0x20)
        bench.pin("P05").drive(0)
        self.assertEqual(bench.read("PDR0", rmw=True), 0x20)

    def test_what_is_not_modelled(self):
        """A plain read shows the pins, which this version can't do yet."""
        bench = Bench()
        with self.assertRaises(StopError) as caught:
            bench.read("PDR0")
        self.assertEqual(caught.exception.stop.reason, "unbuilt-mode")


if __name__ == "__main__":
    unittest.main()
```

## Running a test file

Build the library once with `make`, in the top folder of the checkout. A test file in `tests/`,
such as `tests/test_example.py`, runs from the same folder with

```sh
python3 -m unittest tests.test_example
python3 -m unittest tests.test_example.PortTest.test_an_output_follows_its_data
```

`make check` runs all files there whose names begin with `test_`. A file anywhere else runs with
the checkout on Python's path: `PYTHONPATH=/path/to/f2mc8-emu python3 test_example.py`.

## Units and names

- **Time** is in picoseconds, as a whole number. 1 µs is 1,000,000 of them.
- **Cycles** are those of the machine clock. After a reset one takes 4 µs, or 4,000,000 ps: 16
  periods of the main CR clock of 4 MHz (MN702-00009 p. 28).
- **Registers** go by the names of 002-04627 p. 24-29, or by address. Where two registers share
  an address, such as RDR and TDR, either name does.
- **Pins** go by the names of the datasheet: `"P05"`, `"PF0"`.
- **Requests** go by the numbers of 002-04627 p. 56: 0 to 23, for IRQ00 to IRQ23.
- **Levels** are 0 and 1.

## Making a bench

`Bench(chip="mb95f636k", *, seed=1, main_cr_hz=None, sub_cr_hz=None)` gives a chip right after a
power-on reset.

- `time_ps` is 604,000,000 then. The reset has waited 320 µs and 256 µs for the two oscillators
  (MN702-00009 p. 24, 25 and 64) and has taken 7 cycles.
- What divides the machine clock counts from the end of the waits. So the first edge of the
  machine clock divided by 8 comes one cycle after the bench was made, and then every 8 cycles.
- `main_cr_hz` and `sub_cr_hz` set the frequencies of the two oscillators in the chip, for
  tests at the ends of their tolerance. Without them they are 4,000,000 and 100,000 Hz. They
  can't be changed later. A time that isn't a whole number of picoseconds is rounded down, and the
  remainder isn't lost: it counts for the next cycle.
- `seed` decides everything that is undefined on a chip. The same seed gives the same
  values each time.

## Accesses

**`bench.write(register, value, *, cycles=0, allow=())`** writes one byte. **`bench.read(register,
*, rmw=False, cycles=0, allow=())`** returns one byte, and has all side effects of a read.
`rmw=True` is the read of a bit instruction, SETB or CLRB, which many registers answer
differently.

`cycles` is how long the instruction takes that makes the access, 0 to 32:

- **0, the default: the access takes no time.** It happens now, after everything that was due by
  now. What it leads to without any delay has happened when the call returns. Several calls in a
  row happen at the same moment, one after the other.
- **More: as in an instruction of that length**, which begins now. `bench.time_ps` is later by so
  many cycles when the call returns. A read gives what the register holds at the beginning,
  and its side effects come then too. A write acts at the end: after everything that was due
  before the end, and before what is due exactly at the end. A program behaves in just that way.
  For a write with `MOV dir,#d8` use 4, for a read with `MOV A,dir` 3.

A word access is two calls, for the lower address first. A bit instruction is
`read(..., rmw=True)`, then `write` with the changed value.

RAM can be read and written too, by address. Reading RAM that nothing has written is trouble,
`read-unwritten`.

## Time

- **`bench.idle(cycles, *, allow=())`** lets that many cycles pass. **`bench.idle(ms=...)`**
  passes cycles until at least so many milliseconds have gone by.
- **`bench.run_to(time_ps, *, allow=())`** passes cycles until `bench.time_ps` is `time_ps`, or
  later by less than a cycle. A time that is over raises `ValueError`; the present one does
  nothing.
- **`bench.time_ps`** is the time since the bench was made.

Everything that a peripheral does by itself happens at its own exact time, in order. When the call
returns, everything has happened that was due up to and including `bench.time_ps`. So if a flag
is to go up 10 cycles after a write:

```python
bench.write(register, value)
bench.idle(9)      # the flag is still down
bench.idle(1)      # now it is up
```

**Which comes first at one moment:** what the board does to a pin at a given time, then what the
peripherals do by themselves, in an order that is always the same. A write with `cycles` that
ends at that moment comes before both; one without comes after them.

The processor stands still all the time. It takes no request and never sleeps, and a write that
would put it to sleep doesn't stop the bench's clock.

## What there is to see

- **`bench.requests`** is the set of the numbers of all requests that are up now, whatever their
  levels, I and IL are. `set()` means none.
- **`bench.pin(name)`** gives a pin, with
  - `output`: what the chip does to it: 0, 1, or `None` if it has released it;
  - `level`: what is there to be read or measured: 0, 1, or `None` if nothing decides it or two
    sides fight over it;
  - `drive(level, *, at=None)`: the board connects it to ground (0) or to the supply (1);
  - `release(*, at=None)`: the board lets go;
  - `pull(level, *, at=None)`: the board has a resistor there, to ground (0) or to the supply (1);
    `None` takes it away. It stays when the board drives the pin or lets it go.

  A driver beats a resistor. Without `at` this happens at once; `at` is a time like
  `bench.time_ps`, not before the present, and may be in the middle of a cycle. Up to 1,024 such
  changes can wait.
- **`bench.wire(name, other)`** connects two pins for good.
- **`bench.reset(cause)`** resets the chip, by `"power-on"` or by `"pin"`, the reset pin. Time
  goes on, through the oscillator's wait of 256 µs, or 576 µs after a power-on, and 7 cycles.
  What the board does to the pins stays.

To see exactly when a pin moves, have it recorded:

```python
bench = Bench()
bench.machine.record_pins("P00")
bench.write("DDR0", 0x01)
bench.idle(5)
bench.write("PDR0", 0x01)
for change in bench.machine.log:
    print(change.time_ps, change.pin, change.level)
```

```text
604000000 P00 0
624000000 P00 1
```

`bench.machine.log` is a list, which may be cleared. An entry has the exact `time_ps` of the
change, also if it lies between two cycles, and `level` is `None` when the chip lets the pin go.
What the board does isn't in it.

## Stops

An access that isn't allowed, and anything on the chip that a program would have been stopped
for, raises `StopError`:

```python
with self.assertRaises(StopError) as caught:
    bench.write("TBTC", 0x01)
stop = caught.exception.stop
self.assertEqual((stop.reason, stop.register), ("unbuilt", "TBTC"))
```

| `stop.reason` | Meaning |
|---|---|
| `unbuilt` | the register isn't modelled at all |
| `unbuilt-mode` | the register is, but not this setting or this kind of access. `stop.detail` has the bits that ask for it, if it was a write |
| `reserved-setting` | a manual forbids this value, or says that it is reserved; `stop.detail` has the bits. Or, if `stop.pin` has a name, two peripherals want to drive that pin |
| `no-memory` | there is no register at this address |
| `pin-floating` | the level of `stop.pin` was needed, by this read or by a peripheral, and nothing decides it |
| `pin-conflict` | `stop.pin` is driven low from one side and high from the other. It goes on until one of them ends it |
| `reset` | a peripheral or this write has reset the chip. `stop.detail` is 2 for the watchdog, 3 for a reset by software. The bench goes on after the reset |
| `log-limit` | `bench.machine.log` has a million entries: clear it |

**What has happened when it is raised:**

- If `stop.access` is `"read"` or `"write"`, this very access was refused, and nothing at all has
  happened: no bit was stored, no side effect was had, and no time has passed. `stop.register`,
  `stop.addr` and, for a write, `stop.value` say what it was.
- If `stop.access` is `None`, the access was made, and this is what came of it. In an `idle` or
  `run_to`, time has got to where it happened, or to the end of that cycle.

A register that isn't modelled can still be read as long as nothing has written it: it gives its
reset value. The dictionary `bench.machine.notes` counts that under `"unbuilt-read"`. So a test
of a register's reset value passes even without a peripheral behind it. To exclude that, assert
`bench.machine.notes == {}`.

**`allow`** names one reason, or several in a tuple, for which no error is raised:
`bench.idle(100, allow="reset")`. The call then returns where it was stopped. A refused read
returns 0.

`bench.machine.note("pin-floating")` has reads of a floating pin counted in `notes` instead.
They give 0 or 1 by the seed.

A wrong argument raises `ValueError`, which has nothing to do with the chip: a name that doesn't
exist, or a value above 255.

## What to test of a peripheral

Name the document and page in every test: a difference is settled by looking there.

- the reset value of each register, and what a plain read and one with `rmw=True` give;
- each sequence that the manual describes, step by step;
- each timing diagram, in picoseconds worked out from the manual's own formula: one cycle
  before the time, nothing has happened yet, and at the time it has;
- each flag: what raises it, what clears it, and that a bit instruction on another bit of its
  register leaves it alone;
- each setting that the manual forbids, or that is listed as not modelled: that it stops, and that
  the register still holds what it held before;
- a pin: what it does while the peripheral has it, and that the port gets it back.
