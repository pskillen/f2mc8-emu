# Two chips side by side

`Pair` runs two machines in step, with wires from the pins of one to the pins of the other. So two programs
can talk to each other, each on its own chip with its own clock. Here two chips with
[`examples/terminal.py`](../examples/terminal.py) send one letter to and fro:

```python
from examples.terminal import program
from f2mc8emu import Machine
from f2mc8emu.pair import Pair

first, second = (Machine(image=program(["sio"])) for _ in range(2))
for m in (first, second):
    m.serial("sio")                    # to read later what it has sent
pair = Pair(first, second, to_second={"P15": "P16"}, to_first={"P15": "P16"})

pair.run_for(ms=5)
first.serial("sio").rx(b"a", 38_400)
pair.run_for(ms=3)
print(first.serial("sio").sent(38_400), second.serial("sio").sent(38_400))
```

```text
b'AAAAA' b'aaaa'
```

- **`to_second` and `to_first`** are the wires: the pin that sends, and the pin of the other machine that
  hears it. A wire is high where nothing drives it, as with a pull-up resistor.
- **`pair.run_for(ms)`** and **`pair.run_to(time_ps)`** run both. Each stops at the end of the
  instruction in which the time is up. `allow="reset"` lets both go on after a reset of their own. Anything
  else that ends a run raises `StopError`, with a note that says which of the two it was.
- **`pair.power_cut()`** takes the power from both at this moment. What was on a wire is lost.
- **`pair.snapshot()`** and **`pair.restore(snapshot)`** are for both, and [`sweep`](sweep.md) takes a pair.
- `pair.time_ps` is the time that both have got to. All else is done with the two machines as usual.

Let only the pair run them. A machine that you run by yourself gets ahead of the other, and then
hears of its changes too late.

## How exact it is

The first machine runs a little ahead. The second hears each change **at its exact time**, but for the one
exception below. The first hears the
second's changes **50 µs late**, all by the same time. So no bit gets longer or shorter, and only an answer
takes 50 µs longer than on a real wire. `delay_us` changes that: less makes it more exact and slower. If one
side has to answer faster than 50 µs, choose less than the time that you can spare.

- **Where a run ends,** at the end of `run_for` or `run_to`, both stop at the same time, each at the end of an
  instruction. If the first then changes a pin at a time that the second has already passed, the second hears
  of it late, by less than the instruction in which it had stopped: 1.1 µs at most at 16 MHz, 4.3 µs at 4 MHz.
  So it can depend on where a test stops whether a program sees an edge one instruction earlier or later. One
  long run has no such edges.
- A reset takes a chip past the moment at which the other one is, as it waits for its clocks. It hears nothing
  in that time, and then finds the wires as the last change has left them.
- An instruction should last no longer than a tenth of `delay_us`, 5 µs unless told otherwise. That is so for
  all with a machine clock of 4 MHz or more, which take 17 cycles at most. After a longer one, an edge can
  come late by the difference.
- At most 1,024 changes can be on their way to each machine.
- The two can have clocks of different speeds: `Machine(main_cr_hz=...)`, as with two real chips.

## Something else than a chip

One side can be an object of your own: a model of another device, or another emulator. It needs these:

| | |
|---|---|
| `time_ps` | how far it is |
| `lines` | the names of its lines |
| `run_until(time_ps)` | run to that time, or a little further |
| `take_changes()` | a list of `(line, time_ps, level)` with what it has done since the last call, in order |
| `give_changes(changes)` | the same kind of list, with what the other side does to its lines |
| `power_off()` | lose the power now, and have it again |
| `save()`, `load(state)` | only for snapshots |

The times in `give_changes` are never before the end of the last `run_until`, unless the side has run further
than it was asked to. If only the bytes count, a [`Peer`](serial.md#a-scripted-other-side) with a script is
less work.
