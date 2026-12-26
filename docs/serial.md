# Serial lines, and a scripted other side

A test of a program with a serial port wants to talk in bytes, and the pins of the chip have levels.
`Machine.serial` translates between the two, and `Peer` is a whole other side that follows a
script. The translation can also be used alone, on any recording of a line. Pages are of
MN702-00009.

## Sending and receiving

[`examples/terminal.py`](../examples/terminal.py) has a small program for the whole chip, with a
keypad, a serial port, a tick and a watchdog. It sends back each letter with its case changed:

```python
from examples.terminal import program
from f2mc8emu import Machine

m = Machine(image=program(["sio"]))
port = m.serial("sio")
m.run_for(ms=5)                        # the program sets everything up
port.rx(b"Hello", 38_400)
m.run_for(ms=5)
print(port.sent(38_400))
```

```text
b'hELLO'
```

`m.serial("sio")` has the lines of the UART/SIO, input P16 and output P15, and `m.serial("lin")`
those of the LIN-UART, input P04 and output P03 (002-04627 p. 10 and 11).

**Call it before the program sets the port up.** The first call for a port connects the other side:
from then on the chip's input is high, as a line at rest is, and a resistor keeps the output high
until the chip drives it. An input that nobody holds stops the run with `pin-floating` as soon as a
receiver looks at it. The recording of what the chip sends begins there too.

| | |
|---|---|
| `port.rx(data, baud, *, at=None)` | sends data to the chip: now, or right after what is still going out, or at a time. Returns the time at which its last stop bit ends. It also takes [level changes](#level-changes-of-your-own) |
| `port.sent(baud, *, since=0, until=None)` | the bytes from the chip. If a frame was bad it raises `SerialError` |
| `port.frames(baud, *, since=0, until=None)` | all frames from the chip, as [below](#bad-frames), good or bad |
| `port.on_frame(function, baud)` | from now on calls `function(machine, frame)` [for each frame](#another-side-of-your-own) |

`rx` doesn't run the machine. A byte counts as sent from the middle of its last stop bit on, and
one that isn't complete is left out.

**Bytes never overlap.** What is given to `rx` while other bytes still go out follows them without
a gap, and a time `at` in the middle of them is refused. The two directions have nothing to do with each
other: the chip can send meanwhile.

**A part of the recording**, for instance if the rate changes: `port.sent(9600, until=t)` and
`port.sent(38_400, since=t)`.

- A frame belongs to the part in which its start bit begins. One that begins at `since` is in, one
  that begins at `until` is not. One that begins before `until` is read to its end.
- With `since` the reading begins at that time, as if nothing had been before. So take a time at
  which the line is at rest or a byte begins. In the middle of a byte, some later edge of it would
  pass for a start bit.

## The format

Wherever something takes `baud`, that is a rate for 8 data bits, no parity and one stop bit, or a
`Format`:

```python
from f2mc8emu import Format

format = Format(9600, bits=7, parity="even", stops=2, msb_first=False)
```

Both ports send a low start bit, the data, a parity bit if there is one, and one or two high stop
bits, with the lowest or the highest data bit first (p. 223-224 and 463-464):

| | Data bits | Parity |
|---|---|---|
| UART/SIO | 5 to 8 | none, even or odd |
| LIN-UART, mode 0 | 7 or 8 | none, even or odd |
| LIN-UART, mode 1 | 7 or 8 and the address bit after them: 8 and 9 here | none |

`bits=9` is a byte and the address bit, which comes last in both orders and is worth 0x100. `bits=8`
stands for 7 and an address bit as well, if the lowest bit is first. The emulated LIN-UART
[doesn't have mode 1 yet](lin-uart.md#what-stops), and a program that sets it is stopped.

**A rate can be any number above 0**, such as `38_400 * 1.02` for a side that is 2 % too fast, or
`Fraction(16_000_000, 1664)` for just what a baud rate generator makes. Times are exact: a float
counts as the number that it is, to its last bit. Each edge is worked out from the start of all the
data and then rounded down to a picosecond, once. So no error grows with the number of bytes.

## Trouble on the line

`data` is bytes, a number for one frame, or a list of these and of

| | The line |
|---|---|
| `BadParity(value)` | has the wrong parity bit |
| `BadStop(value)` | is low in the first stop bit, a framing error, and then high for a bit |
| `Break(bits=13)` | is low for so long, and then high for a bit. The longest frame has 12 bits |
| `Cut(data, after)` | goes high after so many bits, start and stop bits counted, and stays so for a bit. `Cut(b"ab", 14.5)` ends in the middle of the second byte |
| `Gap(bits)` | is high for so long |

Lengths can be fractions of a bit.

### Level changes of your own

For anything else, take what `Format.encode` returns, change it, and give it to `rx`:

```python
from f2mc8emu import Format

format = Format(38_400)
changes = format.encode(b"a")          # [(0, 0), (26041666, 1), (52083333, 0), ...]
changes[1] = (changes[1][0] + 2_000_000, 1)              # this edge is 2 µs late
changes[2:2] = [(35_000_000, 0), (35_300_000, 1)]        # low for 0.3 µs in the first data bit
port.rx(changes, lasts_ps=format.duration_ps(b"a"))
m.run_for(ms=1)
print(port.sent(38_400))
```

```text
b'hELLOA'
```

- The times count from the beginning of the sending. That is, as for bytes, now, or the end of what
  still goes out, or `at`.
- `lasts_ps` says when the line is free again, for what comes next. It has to be given, as the last
  change can't tell: it is where the last high bits begin, not where they end.
- `ValueError` for times that aren't whole numbers from 0 on, each later than the one before; for
  a level other than 0 and 1; for a line that is low after the last change; and for a `lasts_ps`
  before that change. As the times count from the beginning, only `at` can be over already.

### Bad frames

A `Received` has `time_ps`, the beginning of its start bit, `end_ps`, `value`, `error` and
`drift_ps`. `error` is `None` or

| | |
|---|---|
| `"parity"` | the parity bit is wrong, whether or not a second stop bit is |
| `"framing"` | the first stop bit is low |
| `"break"` | that bit is, and all before it |
| `"stop"` | the next frame began before the middle of the second stop bit |
| `"glitch"` | the line was high again in the middle of the start bit; `value` is `None` |

`drift_ps` says how far an edge was from its place at worst, below 0 if it came early. A picosecond
of it is rounding. **Look at it if you aren't sure of the rate:** with a wrong one the bytes are
often wrong without any error, but some edge is then far from its place.

The line is looked at in the middle of each bit, counted from the edge of the start bit. The
chip's own receivers take several samples, so near the edges of a bit they can come to
another result. That is for them to say: `rx` only moves the line.

## A scripted other side

```python
from examples.terminal import program
from f2mc8emu import Answer, Cut, Expect, Machine, Peer, Send

m = Machine(image=program(["sio"]))
peer = Peer("sio", [
    Send(b"abc", after_ms=5),
    Answer(3, lambda data: data[::-1], after_ms=2),
    Expect(b"cba"),
    Send(Cut(b"\x00", 4.25)),         # three data bits are low, the others high
    Expect(b"\xd8", within_ms=10),
], baud=38_400)
peer.attach(m)
peer.finish(m)
print(m.serial("sio").sent(38_400))
```

```text
b'ABCcba\xd8'
```

`Peer(port, script, baud)` is a [device](board.md#devices). `attach` begins the script, and calls
`Machine.serial` for the port. The steps follow each other:

| Step | |
|---|---|
| `Send(data, after_ms=0)` | sends |
| `Expect(data, within_ms=1000)` | waits for just these bytes. Another one in their place, or a bad frame, is an error |
| `Answer(count, function, after_ms=0, within_ms=1000)` | waits for so many bytes, calls `function` with them, and sends what it returns, if it isn't `None`. With 9 data bits it gets a list of numbers. If it raises an error, its bytes count as used |
| `Pause(ms)` | lets time pass |
| `Rate(baud)` | goes on at another rate or in another format, in both directions, also if the chip sends on without a gap. A byte from the chip that isn't complete at that time is read in the new format, from its beginning |

- **Each step begins at the exact time at which the one before ended.** For `Send` and for received
  bytes that is the end of the last stop bit. So `after_ms` counts from there, and not from when the
  program happened to run.
- What the chip sends while no step waits for it is kept for the next `Expect` or `Answer`.
- An error is a `SerialError`. It comes out of the run at the moment at which it is certain, and says
  which step it was, what that waited for and what it got:

      the script for port sio has failed: step 1 of 1 waits for 61 since 0.604 ms, and has got nothing, after 20 ms

- `within_ms=None` waits for as long as the machine runs.
- A mistake in the script itself, such as a byte that doesn't fit the format, raises an error when
  the `Peer` is made.
- **A `Peer` plays its script once.** A second `attach` is a `ValueError`, so make a new one for each
  machine.
- Have only one at a port: a second one would hear the chip's answers to the first, and take them for
  its own.

`peer.finish(m, ms=1000, *, allow=())` runs the machine until the script is over and its last bit is
out. If that takes longer it raises `SerialError`, with what the script waits for. As in
`run_for`, anything else that ends the run is a `StopError`, unless `allow` has its reason: with
`allow="reset"` a script goes on over a reset that the program makes. `peer.done` and
`peer.waiting` say the same at any time, and `peer.received` has all frames so far. With a
[`Bench`](bench.md) let time pass with `idle` instead, and look at `peer.done`.

## Another side of your own

A script has one thing to do at a time. For more, `port.on_frame` has a function called for each frame
from the chip, and [`Machine.at`](time.md#doing-something-at-a-time) one at a time. This side sends a
message every 100 ms, whatever else happens, and answers each capital E:

```python
from examples.terminal import program
from f2mc8emu import Machine

m = Machine(image=program(["sio"]))
port = m.serial("sio")

def remind(machine):
    port.rx(b"hey", 38_400)
    machine.at(machine.time_ps + 100_000_000_000, remind)

def answer(machine, frame):
    if frame.value == ord("E"):
        port.rx(b"1", 38_400)

port.on_frame(answer, 38_400)
m.at(m.time_ps + 5_000_000_000, remind)
m.run_for(ms=250)
print(port.sent(38_400))
```

```text
b'HEY\x11HEY\x11HEY\x11'
```

- The function is called at the end of the last stop bit, or up to one instruction later, as with
  `Machine.at`. For an answer at an exact time use `at=frame.end_ps + ...`, a little after that.
- A frame that is bad comes as soon as that is certain: at the middle of the stop bit that is low, for
  example. Only a wrong parity bit waits for the end like a good frame.
- It may do what a function of `Machine.at` may. `port.sent` and `port.frames` raise `RuntimeError`
  in it, as the recording isn't complete before the run ends.
- An error in it comes out of the run. That frame isn't told again, the later ones are.
- **It can't be ended:** it stays for as long as the machine. Have the function do nothing instead.
  Several can be there, also for other rates.

## Each change as it happens

`on_frame` is told of whole frames. A [device](board.md#devices) that watches the output pin hears of
each change right away, and can feed a `Decoder`. To connect the pins to those of a second chip, use
a [`Pair`](pair.md).

## Without a machine

A recording from a logic analyser, or from anything else that gives times and levels, can be read
with the same code:

```python
from f2mc8emu import Decoder, Format

format = Format(10_000)                # a bit is 100 µs, or 100,000,000 ps
changes = format.encode(b"\x0f", start_ps=0)
print(changes)
print([frame.value for frame in format.decode(changes)])

decoder = Decoder(format)              # the same piece by piece
for time_ps, level in changes:
    assert decoder.feed(time_ps, level) == []
print(decoder.until(1_000_000_000)[0].error)
```

```text
[(0, 0), (100000000, 1), (500000000, 0), (900000000, 1)]
[15]
None
```

`encode` gives changes only, and takes the line to be high before the first and after the last.
`decode(changes, end_ps=None)` takes a list of them; a frame that isn't complete at `end_ps` is
left out, and without it the last level stays for good. `Decoder(baud, level=1)` can begin with a line
that is low: it then waits for a high one. A level of `None` counts as high.

## Limits

- **`stop`** makes a side fall silent at once, as if it had lost its power: `port.stop()` for what `rx` has
  yet to send, `peer.stop(m)` for a script, which can't go on after that. To plan a stop in the middle
  of a byte, use `Cut`.
- A snapshot has the lines and the scripts in it. While data is going out or a script waits, a
  function given to [`Machine.at`](time.md#doing-something-at-a-time) may be waiting too, and such
  a snapshot goes back only on the machine that it was made on. The script itself and
  the functions, those of `Answer` and `on_frame`, aren't copied, so what they keep for themselves
  stays as it is. Another machine needs a `Peer` with the same script, and `on_frame`
  at the same rate: `restore` raises `ValueError` otherwise. As it notices that last of all, don't
  use that machine any more. Functions are compared by name only, and that of `on_frame` not at all.
- For the same reason make the first call of `m.serial` for a port, or attach its `Peer`, before
  the first snapshot, and call `on_frame` before it too.
- A script has no branches. A function in `Answer` can decide what to send.
- A line that the program holds low for good is one break, and nothing more until it is high.
- The clocked modes and the LIN mode of the LIN-UART aren't here.
