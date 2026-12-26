# Time, events and interrupts

A machine keeps the time that has passed on the chip, in picoseconds. Blocks of the chip
use it to do things by themselves, between two instructions or in the middle of one. This
page says what time is made of, in which order things happen, and what a test can do with it.

The [clocks](clocks.md), the time-base timer, the watchdog, the
[composite timers](composite-timer.md), the [UART/SIO](uart-sio.md) and the
[LIN-UART](lin-uart.md) use all of this; [`blocks.md`](blocks.md) says what else is modelled. The
chip `test`, which nobody makes, has a block that books events and raises requests; this project's
own tests use it, and `tests/test_time.py` describes it.

## What time is

`Machine.time_ps` counts from the creation of the machine. So does the `time_ps` of a `Stop`
and of the entries of `log`. The bare processor, chip `cpu`, keeps no time, and has `None`
there.

After a reset the machine clock is the main CR oscillator divided by 16 (MN702-00009 p. 28),
so a cycle takes 4 µs, until the program [selects another clock](clocks.md). The remainder of a
division is kept, so the time after any number of cycles is exact, rounded down to a picosecond.
Only what is left of a picosecond when a clock changes is dropped.

A reset first waits for the oscillators (MN702-00009 p. 24, 25 and 64): after a power-on 32 cycles
of the sub-CR clock, and then, as after any other reset, 1,024 cycles of the main CR clock. Another
reset waits for the sub-CR clock too if a program has switched it off. With the usual frequencies
that is 0.576 ms after a power-on and 0.256 ms otherwise. The 7 cycles of the reset itself follow.

`Machine.reset_ps` is the time of the last reset itself, before all that. If a block of the chip
made it, that can be in the middle of an instruction, whose end the waits begin at. A run that
ends with the reason `reset` has got past them, so its `Stop.time_ps` is later.

`Machine(main_cr_hz=..., sub_cr_hz=...)` sets other frequencies than 4 MHz and 100 kHz, as
real oscillators are never exact. They are fixed when the machine is made, and in the report.

## Which count drives it

The manuals leave open how long some instructions take, so there are two counts of cycles
([assumption 14](assumptions.md)). Time follows one of them:

```python
Machine(image=program, time_from="table")   # Machine.cycles, the default
Machine(image=program, time_from="extras")  # Machine.cycles_with_extras
```

- What a block does by itself is exact in either case: an event that is 1 ms away comes after
  1 ms.
- What differs is how much of the program runs until then: less with `extras`. Code that
  uses the I/O area a lot shows the difference most.
- A test of what a program computes needs one of the two. A test of a deadline, such as work
  that must be done before the next tick, should pass with both. If a result depends on the
  setting, the program has a race.
- Neither is a limit. A chip can be slower or faster than both.

`table` is the default because it is the only figure that a document gives.

## Running for a time

```python
m.run_for(ms=5)              # StopError if something else ends it
m.run(max_ms=5, until_pc=0x9040)
```

A run ends at the first point between two instructions at which the time has come, so up to
one instruction late.

## Doing something at a time

```python
def press(m):
    m.ram[0x0090] = 1

m.at(m.time_ps + 3_000_000_000, press)   # in 3 ms
m.run_for(ms=10)
```

`Machine.at` has a function called at the first point between two instructions at or after
its time, or while the program sleeps. Functions that are due together are called in the
order of their times, and at the same time in the order in which they were given.

- A run that ends at that very point leaves the function to the next run. Only trouble with a
  pin waits for it, as it may be the function that ends a conflict.
- The function may read and change the machine, and give more functions to `at` for later. It
  can't run or reset the machine: that raises `RuntimeError`.
- An error in the function comes out of `run`, `run_for` or `call`, with a note that has the
  time. The machine is then between two instructions and can go on. The report keeps the
  error as a bad ending, in case the test catches it.
- A function changes nothing about the limits of the run it interrupts.

## The order of things

Between two instructions, in this order:

1. [Devices](board.md#devices) are told what the chip has done to their pins. Then the run ends
   if it has to: a reset that the program or a block of the chip has caused, trouble with a pin
   that is still there, a limit of cycles, instructions or time, or, after the address of step 2,
   a full log.
2. One step: an interrupt entry if a request is due, otherwise the end of the run if PC is at
   its address, otherwise one instruction.
3. Every event of a block that was due before the end of that step, and every change that the
   board makes to a pin [at a given time](board.md#times), the earliest first. At one time the
   board comes before the blocks, and their events have a fixed order, which doesn't depend on
   which was booked first. The receiver of a serial port keeps to that order too, but a level that
   changes at the very moment of its sample is seen by the next sample only, unless the line
   floated until then.
4. The writes of that step to registers.
5. The events that are due exactly at its end.

So an instruction reads registers as they were when it began. If the read does something
besides, such as clearing a flag, that is done at once, and an event inside the instruction
can set the flag again. Its writes to registers act at its end, after such an event.

An event acts at its own time: a pin moves then and is logged with that time, and the next
event is counted from it. The entry's `cycles` are those at the end of the instruction all the
same, and its `pc` is the next instruction.

What that means for a program:

- **A flag that goes up while an instruction clears it is lost**, unless it goes up at the
  very end.
- **A watchdog that is fed too late resets the chip**, even if it is late by one cycle and the
  feeding instruction had begun in time. The instruction's writes to registers are then lost;
  those to RAM are not.
- **A bit instruction can't bring back what an event has changed.** SETB and CLRB read a
  register and write it back. If its block has done something in between, they change their bit
  in what the register holds by then. On a chip the write comes one cycle after the read
  (002-07004 p. 250), so it could go wrong there, but rarely.
- **A read can miss** what the block did while the instruction ran.

On a chip all this depends on the cycle in which the instruction reads or writes. The step is
then marked as [assumption 16](assumptions.md).

The same program with the same settings always gives the same log.

## Interrupts

- The level of a request is in ILR0 to ILR5. It is taken if I is set and the level is below
  IL; so level 3 is never taken (MN702-00009 p. 73-76).
- Among requests of one level, the lowest number is first.
- Taking a request doesn't clear it. The routine has to clear the flag that raised it, or it
  runs again right after its RETI (p. 76).
- An event inside an instruction can interrupt right after it. A request waits up to 26
  cycles: 17 for the longest instruction, and 9 for the entry (p. 78).

`call` sets no registers but those it is given. If I is set, a request can interrupt the
routine, and the cycles in the result include that.

## Sleep

A sleeping program needs no computing: time goes straight on to the next event. Any request
with a level below 3 ends the sleep, whatever I and IL are; if it can't be taken, the program
just goes on. If such a request is there already, the sleep doesn't begin (MN702-00009 p. 42).

`Machine.cycles` stands still meanwhile. `Machine.cycles_asleep` has the cycles that went by,
and they count for `max_cycles`.

If nothing is booked that could wake the program, the run ends with the reason `asleep`. It
goes on to its end only if it has a limit of time. A run that is limited by instructions alone
also ends so, after ten seconds in which nothing woke it, neither an event nor a function
given to `at`.

Setting a register from the test, as in `m.reg.pc = 0x9000`, also ends a sleep. `call` puts it
back, and the program sleeps on after the routine, with two exceptions:

- an interrupt was taken during the call: that has woken the program;
- a request has come that wasn't taken, because I is 0 or IL too low, and is still there after
  the call: it wakes the program then.

If the called routine itself clears such a request, nothing is left to wake the program, and
it sleeps on. After a call that didn't return, the machine is awake, in the routine.

## Resets

`Machine.reset(cause)` resets the chip from the test, by `"power-on"`, `"low-voltage"`, `"pin"`,
`"watchdog"` or `"software"`, and `Machine.power_cut()` is a power-on. [Flash](flash.md#power-cuts-and-resets)
says what either does to a byte that is being written.

If the program or a block resets the chip, the run ends with the reason `reset`, after the
reset. `Stop.detail` is 2 for the watchdog and 3 for the program. The next run starts the
program again. Where a reset is expected, use `run_for(..., allow="reset")`.

The run in which the chip was reset says so, whatever else would have ended it there: a limit
that is reached during the waits, a stop address, a full log. No later run does. There is one
exception: if the reset finds no valid mode byte, the run ends with `not-started` instead, and no
run says `reset`. The same goes for `trim-lost`. Functions of `Machine.at` that are due during the waits are left to the next run.
Only an error that a device raises comes out instead, with a note about the reset.
