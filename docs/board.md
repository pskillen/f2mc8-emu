# Pins and the board around the chip

A pin has two sides. The chip drives it or lets it go, and so does whatever is on the board.
This page says how the two make a level, how a test plays the board, and how a device in Python
answers what the chip does.

Programs read pins through their ports. Of the peripherals with pins only the
[UART/SIO](uart-sio.md), the [LIN-UART](lin-uart.md) and the outputs of the
[composite timers](composite-timer.md) are modelled yet ([`blocks.md`](blocks.md)). The chip `test`, which nobody makes, has blocks that stand in for the
others, and `tests/test_pins.py` describes them.

## The level of a pin

**The chip's side** is low, high or released. A port pin is driven to its data bit while its
direction bit is 1 (MN702-00009 p. 84). A peripheral whose output is switched on takes the pin
from the port, whose data then has no effect (p. 84). An open-drain pin is never driven high:
P12, P60, P61 and PF2 (002-04627 p. 8-11). PUL0, PUL1, PUL6 and PULG switch on pull-up
resistors; these four pins, PF0 and PF1 have none (p. 8-11). A pull-up is cut off while the pin
is driven low (MN702-00009 p. 85), which changes no level here, as a driver beats a resistor in
any case. No page says how fast one lifts a line: here it takes no time, so a program that
doesn't wait for it won't be found out.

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
  moment is none. So a device that lets go of a line when it is told that the chip now drives
  it causes no conflict. If a peripheral drives it from the middle of an instruction on, or a
  planned change of the board (`at=`) does, a device or a function of `Machine.at` can answer only
  at the instruction's end, and causes none either.
- **`pin-floating`** ends a run if a register would have shown the level, and that instruction
  hasn't happened then. If a peripheral has read the pin by itself, the run ends after that,
  once for each such pin, or once for all pins of a wire that it has read. A floating pin that
  nobody reads is no trouble. `m.note("pin-floating")` has such reads counted instead, and they
  give 0 or 1 by the machine's seed.
- **`reserved-setting`** with a pin means that two peripherals want to drive it.

An answer comes too late if a peripheral has read the pin in the conflict, as it got 0 or 1 by the
seed. So that conflict is told, even if it began and ended at the same moment.

`Stop.pin` has the pin's name, and `Stop.pins` all of them if a read of a port found several that
float. `Stop.addr` is `None` if the trouble didn't come from an access of the instruction that is
next.

## What a program reads

A plain read of a data register, such as `MOV A,PDR0`, has for each bit

| if the pin | the bit is |
|---|---|
| has its direction bit at 1 | what was last written to it, even if the board shorts the pin |
| has its direction bit at 0, whether it is an input or a peripheral drives it | the pin's level (MN702-00009 p. 84) |
| is an input that is switched off | 0, whatever the level is, and also if it floats |

So a program that wants to see the output of a peripheral, such as a timer, leaves the direction
bit at 0. With a 1 there the two documents don't agree, and a read that hides another level counts
as [assumption 25](assumptions.md).

SETB and CLRB get what was last written, for all bits (p. 84). BBC and BBS only look, so they
read like MOV.

**One read asks all inputs of the port.** So it stops with `pin-floating` if any of them is open,
also one that the program masks out afterwards. The message names all that are. Make unused pins
outputs or give them a resistor, as the datasheet asks of a real board (002-04627 p. 18), or use
`m.note("pin-floating")`.

**Inputs that are switched off:**

- P00 to P07, the pins with an analogue input (002-04627 p. 9 and 10), after every reset, until
  the program sets their bits in AIDRL (MN702-00009 p. 85);
- PF0, PF1, PG1 and PG2 while SYSC makes them the pins of the oscillators (002-04627 p. 12). The
  port doesn't drive them then either, and the pull-ups of PG1 and PG2 are off, whatever PULG says.

Such a pin is low for peripherals as well. A read that hides a high level like this counts as
[assumption 26](assumptions.md), which the [report](report.md) shows: most likely the program
has forgotten AIDRL.

PF2 isn't one of these pins: while it is the reset pin, bit 2 of PDRF still shows its level, or
what was last written if the direction bit is 1 (002-04627 p. 52).

**The input of a peripheral can be read meanwhile**, as when a program looks at the line of a
serial port (MN702-00009 p. 84). The direction bit must be 0, or the port drives the line itself.
For the LIN-UART's input on P04 the bit in AIDRL must be 1 too; that of the UART/SIO, P16, has
none.

## Times

Without `at`, a change happens at once. With it, it happens at exactly that picosecond, also in
the middle of an instruction. Changes for the same time are made in the order in which they
were given. If a peripheral does something at that time too, the board comes first; only the
receiver of a serial port still samples the level before, as [the UART/SIO](uart-sio.md#in-a-test)
and [the LIN-UART](lin-uart.md#when-things-happen) do. Up to 1,024 changes can wait.
A reset of the chip leaves the board's side and what waits alone. It can hold PF2 low itself for
that time ([reset output](blocks.md#pins)).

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
  needs no answer at once there are recorded pins.

A watched pin makes the log grow like a recorded one, also for its limit.

### Pins that are only followed

A display takes in thousands of clock pulses and never answers. For such pins `attach` has
`recorded=`, and the device a method `on_pins`, which gets many changes in a list:

```python
from f2mc8emu import Device
from f2mc8emu.asm import assemble

class ShiftRegister(Device):
    """Takes a bit from P62 at each rising edge of P63."""

    def __init__(self):
        self.data, self.bits = 0, []

    def on_pins(self, machine, changes):
        for change in changes:
            if change.pin == "P62":
                self.data = change.level
            elif change.level == 1:
                self.bits.append(self.data)

program = assemble("""
        .org 0x9000
        MOV 0x17, #0x0C         ; P62 and P63 are outputs
        SETB 0x16:2
        SETB 0x16:3
        CLRB 0x16:3
        CLRB 0x16:2
        SETB 0x16:3
        RET
""")
m = Machine(image=program)
display = ShiftRegister()
display.attach(m, recorded=("P62", "P63"))
m.call(0x9000, sp=0x0480)
print(display.bits)
```

```text
[1, 0]
```

- The changes are in order, with their exact times. How many come at once isn't fixed. The last
  ones come when the run ends, and those before a change that this device is told of with
  `on_pin` come before that.
- By then the program is further on. So an answer to a pin comes late, and other devices can have
  heard of later changes already.
- The same rules hold as above. After an error in `on_pins` none of that list is told again.
- `on_pins` may clear `machine.log`, which holds the same changes. So a long run needs no higher
  `log_limit`.

### The base class

A device can be of any class. `Device` saves some work: a snapshot keeps all attributes of the
object without more code, and `device.attach(machine, ...)` can be overridden by a device that
knows its pins. A device must not keep the machine or a `Pin` in an attribute, as neither can be
copied: keep the pin's name.

### A keypad

[`examples/keypad.py`](../examples/keypad.py) has a matrix of keys for any pins, and a program that
scans it:

```console
$ python3 -m examples.keypad
pressed 2, the program read 2
pressed 5, the program read 5
pressed 8, the program read 8
pressed 0, the program read 0
nothing pressed: ff
```

A pressed key connects its two lines, whichever side the program drives. So three pressed keys at
the corners of a rectangle look like four, as on a keypad without diodes, and two outputs that
keys short against each other are a `pin-conflict`.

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
  back. The machine makes a deep copy each way. A subclass of `Device` has both. A device that
  has nothing to keep says `stateless = True`. If one has neither, `snapshot` raises `TypeError`.
- A device that was attached to the machine after the snapshot is taken off by `restore`.
- Another machine can take a snapshot too. It has to be the same chip, with devices of the same
  classes on the same pins, attached in the same order; and no function given to `at` may be
  waiting.
- What a function given to `at` keeps for itself, such as a counter outside it, isn't in the
  snapshot, and `restore` doesn't take it back. A device with `save` and `load` is the way to
  have that.
- What doesn't fit, or was damaged, raises `ValueError` and changes nothing.
- A snapshot takes about 330 KB and the log's entries. It is for use within one session: another
  version of the library refuses it.
