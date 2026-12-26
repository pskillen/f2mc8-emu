# Cutting the power at many points

An update of flash has to survive a power cut at any moment. `sweep` tries many: it runs the update
once to see when it writes flash, then goes through it again and cuts the power at each point, with
each kind of [unknown byte](flash.md#power-cuts-and-resets). After each cut your `check` looks what
has become of the chip.

[`examples/update.py`](../examples/update.py) has a small boot loader that takes a program over a
serial port into one of two slots, and `python3 -m examples.update` tries both slots, in about a
minute. Then it does the same with a loader that has a mistake: it takes a program for whole before all of
it has come.

```python
from examples.update import chip, sender, starts_a_program
from f2mc8emu.sweep import sweep

m = chip()
peer = sender()                        # the other side, played by a script
peer.attach(m)

def cut(m, unknown):
    peer.stop(m)                       # the other side stops as well
    m.power_cut(unknown=unknown)

found = sweep(m, done=lambda m: peer.done, check=starts_a_program, cut=cut, points=10)
assert not found.failures, found
```

- **`subject`** is a `Machine` or a [`Pair`](pair.md), at a point from which the update runs by itself.
- **`done(subject)`** says whether the update is over. It is asked at the start and then each millisecond.
  A yes at the start raises `ValueError`, and so does none within `limit_ms`.
- **`check(subject)`** runs the chip on after a cut, and raises an error if something is wrong: an
  `AssertionError`, or the `StopError` that `run_for` raises by itself. A good check starts the chip, looks
  whether it runs the old program or the new one, and then does the whole update once more.
- **`cut(subject, unknown)`** is `power_cut` if you give none. Another reset is as easy:
  `m.reset("watchdog", unknown=unknown)`.
- **`points`** is how many points to try, 100 if you don't say, or a list of times.
- **`unknown`** is one kind of unknown byte or more, all five by default.
- **`allow`** has reasons to stop that belong to the update, such as `"reset"`.
- **`flash=False`** is for an update that may do without writing flash. Otherwise one that writes none raises
  `ValueError`: nothing was put to the test, most likely because it never began.

The result has `failures`, all `cuts`, and `lasted_ps`, the length of the update. As text it is short:

```text
148 cuts at 40 points in 390.0021875 ms, none failed
```

To look at one failure, give its time and kind again: `points=[trial.time_ps]`,
`unknown=trial.unknown`. With a [`Pair`](pair.md#how-exact-it-is) an edge can then reach the second chip up to
an instruction earlier or later than in the sweep, as that had stopped at other points.

## Which points

The points are shared out between the beginnings and ends of jobs, where most mistakes are, and the time
in between. Bytes are written one after another in the same way, so with few points not every one of them
gets its own. While flash is idle all five kinds are the same, and only one is tried; so 100 points are up to
500 cuts. How long that takes depends mostly on what `check` does.

A point is a time. The cut comes after the first instruction that ends then or later. One that falls
between two instructions of your program depends on the program, so a small change moves them all.

## What to keep in mind

- **A sweep covers one update, from one state of the chip.** A loader with two slots takes other ways when it
  writes the other slot, and a mistake there shows only in a sweep of its own. `examples/update.py` has
  `try_it(slot=b"A")` for that.
- **Only what is in a [snapshot](board.md#snapshots) goes back** after each cut: the machine and the devices
  attached to it. A list that `done` or `check` fills in doesn't.
- `check` may attach something new to the machine, such as another `Peer`. It is taken off again.
- In the end `subject` is where it was in the beginning.
- That no cut has failed doesn't prove that none can. Try more points when it counts, and the
  three `flash_times`.
