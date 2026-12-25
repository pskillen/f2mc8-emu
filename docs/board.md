# Pins and the board around the chip

A pin has two sides. The chip drives it or lets it go, and so does whatever is on the board.
This page says how the two make a level, how a test plays the board, and how a device in Python
answers what the chip does.

**So far a program on a real chip can't see any of it:** a plain read of PDR0 and the other data
registers stops with `unbuilt-mode`, and no peripheral with pins is modelled
([`blocks.md`](blocks.md)). What a program drives is there for the board, and a device can
answer on other pins. The chip `test`, which nobody makes, has blocks that use the rest;
`tests/test_pins.py` describes them.

## The level of a pin

**The chip's side** is low, high or released. A port pin is driven to its data bit while its
direction bit is 1 (MN702-00009 p. 84). A peripheral whose output is switched on takes the pin
from the port, whose data then has no effect (p. 84). An open-drain pin is never driven high:
P12, P60, P61 and PF2 (002-04627 p. 8-11). A pull-up resistor is cut off while the pin is driven
low (MN702-00009 p. 85), which changes no level here, as a driver beats a resistor in any case.

**The board's side** is a driver and a resistor, set by the test:

```python
from f2mc8emu import Machine

m = Machine()
key = m.pin("P05")
key.pull(1)                                   # a resistor to the supply
key.drive(0)                                  # the key connects the pin to ground
key.release()                                 # let go: the resistor is still there
key.drive(0, at=m.time_ps + 2_000_000_000)    # and again in 2 ms
key.pull(None)                                # no resistor any more
print(key.level, key.output)                  # what a meter shows, and the chip's side alone
```

```text
None None
```

| The pin is | Level |
|---|---|
| driven low, by one side or by both | 0 |
| driven high, by one side or by both | 1 |
| driven low by one side and high by the other | none: `pin-conflict` |
| not driven, with one resistor or several in the same direction | that of the resistor |
| not driven, with no resistor or with two opposite ones | none: it floats |

`level` and `output` are 0 or 1. `level` is `None` for either kind of none, and `output` for a
released pin. `m.wire("P03", "P04")` connects two pins on the board: both then have one
level, made from the sides of both. A wire stays for good.

The datasheet advises against both outputs that work against each other and inputs that are
left open (002-04627 p. 15), and no page gives a level for them. So they are trouble:

- **`pin-conflict`** ends a run before the next instruction, as long as it lasts. A conflict that
  began and ended inside an instruction is told once. One that begins and ends at the same
  moment is none.
- **`pin-floating`** ends a run if a register would have shown the level, and that instruction
  hasn't happened then. If a peripheral has read the pin by itself, the run ends after that,
  once. A floating pin that nobody reads is no trouble. `m.note("pin-floating")` has such reads
  counted instead, and they give 0 or 1 by the machine's seed.
- **`reserved-setting`** with a pin means that two peripherals want to drive it.

`Stop.pin` has the pin's name. `Stop.addr` is `None` if the trouble didn't come from an access of
the instruction that is next.

## Times

Without `at`, a change happens at once. With it, it happens at exactly that picosecond, also in
the middle of an instruction. Changes for the same time are made in the order in which they
were given. If a peripheral does something at that time too, the board comes first. Up to 1,024
changes can wait. A reset of the chip leaves the board's side and what waits alone.

## Devices

A device is any object with a method `on_pin`. `Machine.attach` names the pins that it watches:

```python
class Inverter:
    """Drives P01 to the opposite of P00."""

    stateless = True

    def on_pin(self, machine, change):
        if change.level is not None:
            machine.pin("P01").drive(1 - change.level)

m.attach(Inverter(), "P00")
```

- It is told of each change of **the chip's side** of these pins, not of what the board or it
  does. `change` is a `PinChange` as in `log`, and `log` has it too.
- It is called between two instructions, before the one that follows the change. So a program
  that sets a column of a keypad and reads the row in its next instruction finds the answer
  there. If a peripheral moved the pin in the middle of an instruction, `change.time_ps` has
  that time and `machine.time_ps` the end of the instruction. An answer can't come earlier than
  that; it can be planned for later with `at=`.
- Changes are told in their order, and to several devices in the order in which they were
  attached. Functions of [`Machine.at`](time.md) that are due then come after them.
- When a run ends, everything up to its end has been told. `Machine.reset` tells what the reset
  has changed.
- It can read and change the machine, but not run, reset, save or restore it: that raises
  `RuntimeError`.
- An error in it comes out of `run`, `run_for` or `call` as it is, with a note that has the
  device, the pin and the time. The machine is between two instructions and can go on. That
  change isn't told again; those after it are told first thing in the next run. The
  [report](report.md) keeps the error as a bad ending.
- It costs time: each change ends a run of the C library. For a pin that moves all the time and
  needs no answer, use `record_pins`, and read `log` afterwards.

A watched pin makes the log grow like a recorded one, also for its limit.

## Snapshots

`Machine.snapshot()` keeps everything about a machine, and `Machine.restore(snapshot)` goes back
to it. The machine then runs on exactly as it did the first time: memory, registers, time, what
waits for its time, counts, settings, pins, wires, the log and the report are all as they were.

```python
m = Machine()
there = m.snapshot()
for level in (0, 1):
    m.restore(there)
    m.pin("P05").drive(level)
    # ... run on and look
```

- A device keeps its state with two methods: `save()` returns it, and `load(state)` takes it
  back. The machine makes a deep copy each way. A device that has nothing to keep says
  `stateless = True`. If one has neither, `snapshot` raises `TypeError`.
- Another machine can take a snapshot too. It has to be the same chip, with devices of the same
  classes on the same pins, attached in the same order; and no function given to `at` may be
  waiting.
- What a function given to `at` keeps for itself, such as a counter outside it, isn't in the
  snapshot, and `restore` doesn't take it back. A device with `save` and `load` is the way to
  have that.
- What doesn't fit, or was damaged, raises `ValueError` and changes nothing.
- A snapshot takes about 330 KB and the log's entries. It is for use within one session: another
  version of the library refuses it.
