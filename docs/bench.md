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

    def test_a_plain_read_shows_the_pins(self):
        """P. 84. Nothing decides the level of a pin that is left open."""
        bench = Bench()
        bench.write("DDR1", 0xDF)                  # all but P15 are outputs
        bench.pin("P15").pull(1)
        self.assertEqual(bench.read("PDR1"), 0x20)
        bench.pin("P15").pull(None)
        with self.assertRaises(StopError) as caught:
            bench.read("PDR1")
        self.assertEqual(caught.exception.stop.reason, "pin-floating")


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

`Bench(chip="mb95f636k", *, image=None, seed=1, main_cr_hz=None, sub_cr_hz=None, crystal_hz=None,
coarse_step_hz=None, fine_step_hz=None, flash_times=None, unknown_flash=None,
factory_trim=None, strict=False)` gives a chip right after a power-on reset.

- `time_ps` is 604,000,000 then. The reset has waited 320 µs and 256 µs for the two oscillators
  (MN702-00009 p. 24, 25 and 64) and has taken 7 cycles.
- What divides the machine clock counts from the end of the waits. So the first edge of the
  machine clock divided by 8 comes one cycle after the bench was made, and then every 8 cycles.
- The time-base timer doesn't count during the waits either (MN702-00009 p. 93). It counts
  cycles of the source clock from their end, so the 7 cycles of the reset are 112 of them.
- `main_cr_hz` and `sub_cr_hz` set the frequencies of the two oscillators in the chip, for
  tests at the ends of their tolerance. Without them they are 4,000,000 and 100,000 Hz. They
  can't be changed later. `crystal_hz` puts a crystal on the main clock's pins; there is none
  without it, and it runs only while bit 6 of SYSC is 0 (MN702-00009 p. 606), so write 83
  there first. `coarse_step_hz` and `fine_step_hz` are what one step of CRTH and CRTL takes off
  the main CR clock: 260,000 and 17,000 Hz by default. [`clocks.md`](clocks.md) has more on all
  of them.
- `flash_times`, `unknown_flash` and `factory_trim` are about [flash](flash.md): `"typical"`, `"random"` and
  10, 14, 10 hex if you give none.
- `strict` has the bench stop at what the manual forbids, though a chip may take it: the
  [strict rules](flash.md#strict-rules).
- If a cycle isn't a whole number of picoseconds, its end is rounded down, and the remainder isn't
  lost: cycle n ends `n * 16 * 10**12 // main_cr_hz` after the waits, as long as nothing has changed
  the clock. A change drops the remainder, and counting starts anew from there. The edges of the
  divided machine clock are ends of cycles, so the same goes for them and for what a peripheral does
  at one of them.
- `image` is what is in [flash](#flash) from the start.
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

**A word access** is two calls, for the lower address first, which has the high byte. Both reads
of a program happen at the beginning of its instruction, and both writes at the end. So the
cycles go with the last read, and with the first write:

```python
high = bench.read(0x0F92)                # MOVW A,ext: 5 cycles
low = bench.read(0x0F93, cycles=5)

bench.write(0x0100, 0x12, cycles=4)      # MOVW dir,A: 4 cycles
bench.write(0x0101, 0x34)
```

Two things differ from a program:

- What is due exactly at the end comes between the two writes here, and after both of them there.
- If the second byte is refused, the first has been written here already, or read with its side
  effects, and a write's cycles have passed. There the whole instruction does nothing.

**A bit instruction** is `read(..., rmw=True)`, then `write` with the changed value. SETB and CLRB
take 4 cycles, and they go with the write:

```python
value = bench.read("DDR0", rmw=True)
bench.write("DDR0", value | 0x04, cycles=4)
```

If a peripheral changes the register during these cycles, a program's instruction changes its
bit in what that has left. For a test of just that, let `bench.idle(3)` come first and give the
write `cycles=1`: then the read comes after everything that is due before the last cycle ends.

RAM can be read and written too, by address. Reading RAM that nothing has written is trouble,
`read-unwritten`.

## Time

- **`bench.idle(cycles, *, allow=())`** lets that many cycles pass. **`bench.idle(ms=...)`**
  passes cycles until at least so many milliseconds have gone by.
- **`bench.run_to(time_ps, *, allow=())`** passes cycles until `bench.time_ps` is `time_ps`, or
  later by less than a cycle. A time that is over raises `ValueError`; the present one does
  nothing.
- **`bench.time_ps`** is the time since the first power-on, so it doesn't begin at 0.

Everything that a peripheral does by itself happens at its own exact time, in order. When the call
returns, everything has happened that was due up to and including `bench.time_ps`. So if a flag
is to go up 10 cycles after a write:

```python
bench.write(register, value)
bench.idle(9)      # the flag is still down
bench.idle(1)      # now it is up
```

**Which comes first at one moment:** what the board does to a pin at a given time, then what the
peripherals do by themselves, in an order that is always the same. Only the receiver of a serial
port doesn't see a level that changes at the very moment of its sample; its next sample does. A write
with `cycles` that
ends at that moment comes before both; one without comes after them.

The processor stands still all the time. It takes no request and never sleeps, and a write that
would put it to sleep doesn't stop the bench's clock. All that such a write does is what the
beginning and the end of a sleep do to a watchdog.

If a call ends with a [stop](#stops), the rest of its time isn't made up for. `run_to` with the
same time as before goes on to where the first one was to end, unless the waits of a reset have
already gone past that.

## Flash

The bench writes to flash as a program does, with the [commands](flash.md) that a chip
wants. To put bytes there without them, there are two ways:

```python
bench = Bench(image={0xFFBE: bytes([0xA5, 0x96])})     # before the power-on

bench.machine.load({0xFFBE: bytes([0x12, 0x34])})      # at any time
bench.reset("pin")
```

Both take a dictionary of addresses and bytes, or the path of a `.hex` file. Everything else
stays as it was, and flash that nothing was loaded into is FF. The settings that a reset takes
from there are an exception: without a byte at FFBB, FFBC or FFBD the clock's trim has a usual
value, and without a byte at FFBE or FFBF no hardware watchdog is started, though FF FF
would start one. Loading FF counts as a byte. A `load` does nothing else, and
takes no time. What a peripheral takes from flash after a reset (MN702-00009 p. 585-588) is what
is there at that reset. Every kind of reset counts for that: the power-on when the bench is
made, `bench.reset` with any cause, and one that a peripheral or a program's write makes.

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
  - `level` is that of the pin itself. A program or a peripheral can see another one: the inputs of
    P00 to P07 are switched off until their bits in AIDRL are 1, and are low until then for both.
    Set them before a test uses an input there, such as the LIN-UART's on P04.
  - A plain read of a port asks all its inputs, and one that floats is trouble. Give the others a
    level with `pull` or make them outputs. [`board.md`](board.md#what-a-program-reads) has more.
  - An open-drain pin is never driven high: with data 1 its `output` is `None`. These are P12,
    P60, P61 and PF2 (002-04627 p. 9 and 11).
  - A pull-up in the chip shows only in `level`: 1 while `output` is `None` and the board does
    nothing. If the board pulls such a pin to ground, `level` is `None`.
- **`bench.wire(name, other)`** connects two pins for good. A wire takes no time: both pins
  always have one level. If nothing drives or pulls it, as when a wired output is released
  whose pull-up in the chip is off, it floats: give it a resistor with `pull`.
- **`bench.reset(cause)`** resets the chip, by `"power-on"`, `"low-voltage"`, `"pin"`, the
  reset pin, `"watchdog"` or `"software"`. Time
  goes on, through the oscillator's wait of 256 µs, or 576 µs after a power-on or if the sub-CR
  clock was off, and 7 cycles.
  What the board does to the pins stays.
- **`bench.machine.reset_ps`** is the exact time of the last reset itself, without its waits:
  [below](#resets-by-the-chip).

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
    bench.write("WPCR", 0x01)
stop = caught.exception.stop
self.assertEqual((stop.reason, stop.register), ("unbuilt", "WPCR"))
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
  `run_to`, time has got to the end of the cycle in which it happened. After a reset it has got
  further, past the waits.
- `log-limit` is the exception: `stop.access` is always `None`. If the log was at its limit before
  the call, which `len(bench.machine.log)` tells, nothing has happened, and the call can be made
  again once the log is cleared. If the call itself has filled it, the access has been made with
  all its cycles, or an `idle` has got as far as `stop.time_ps`: don't make it again, but ask for
  the time that is left.

A register that isn't modelled can still be read as long as nothing has written it: it gives its
reset value. Those with bits that no document gives a reset value for can't, and stop with
`unbuilt`: OPDUR, OPDLR, CPCUR, CPCLR, TMBUR and TMBLR. For the others, the
dictionary `bench.machine.notes` counts that under `"unbuilt-read"`. So a test of a register's reset
value passes even without a peripheral behind it. To exclude that, assert
`bench.machine.notes == {}`.

**`allow`** names one reason, or several in a tuple, for which no error is raised:
`bench.idle(100, allow="reset")`. The call then returns where it was stopped. A refused read
returns 0.

`bench.machine.note("pin-floating")` has reads of a floating pin counted in `notes` instead.
They give 0 or 1 by the seed.

A wrong argument raises `ValueError`, which has nothing to do with the chip: a name that doesn't
exist, or a value above 255.

## Resets by the chip

A reset by a peripheral, or by a write, ends the call with the reason `reset`. By then its waits
are over:

- `bench.machine.reset_ps` is the time of the reset itself, to the picosecond, also in the middle
  of a cycle. For a reset by a write that is the end of the access. A test of when a watchdog
  bites compares this one.
- `bench.time_ps` and `stop.time_ps` are later: the end of the cycle in which the reset happened,
  and then 256 µs and 7 cycles. That is so for every reset but a power-on, whether a peripheral, a
  write or the reset pin made it.
- The chip lets go of its pins at the end of that cycle, before the waits. PF2 it can hold low from
  then to the end of the waits: that is the [reset output](blocks.md#pins). Both edges are in the
  log if PF2 is recorded, and a device gets them. When the call ends, the pin is free again.
- The cause is in `stop.detail`. With `allow="reset"` there is no error and no `stop`, but
  `reset_ps` is there all the same.

```python
def when_it_resets(bench, cycles):
    """The time from now to a reset within so many cycles, in ps."""
    start = bench.time_ps
    with self.assertRaises(StopError) as caught:
        bench.idle(cycles)
    self.assertEqual(caught.exception.stop.reason, "reset")
    return bench.machine.reset_ps - start
```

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
