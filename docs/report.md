# The run report

A test can pass for a reason that wouldn't hold on a chip. `Machine.report()` says what a
result rests on:

```python
from f2mc8emu import Machine
from f2mc8emu.asm import assemble

program = assemble("""
        .org 0x9000
        CLRC
        MOV A,#0x5D             ; not a decimal number
        ADDC A,#0x37
        DAA
        RET
""")
m = Machine(image=program)
m.call(0x9000, sp=0x0480)
print(m.report())
```

```text
Always true of this emulator:
  chip           mb95f636k
  setting        seed 1
  setting        no stack floor
  setting        log limit 1,000,000 entries
  setting        time from table
  setting        main CR clock 4,000,000 Hz
  setting        sub-CR clock 100,000 Hz
  setting        no crystal
  setting        trim steps 260,000 Hz and 17,000 Hz
  setting        no hardware watchdog, as the image has no bytes at ffbe and ffbf
  setting        typical times for flash
  setting        flash cut while it is written: random
  setting        main CR trim filled in, as the image has no bytes at ffbc and ffbd
  cycles         19 by the manual's tables, 24 with extras
  time           0.652 ms
  instructions   5
  lowest SP      047e
  assumption 3   A request right after I, IL or its level changed (not relied on)
  assumption 11  One or two cycles for CMPW A and XCHW A,SP (not relied on)
  assumption 12  A more urgent request right after an interrupt entry (not relied on)
  assumption 13  A mode byte other than 00 (relied on once)
  assumption 14  How many cycles the known extras take (in every count with extras)
  assumption 15  A new RP or DP in the very next instruction (not relied on)
  assumption 16  An event inside an instruction that uses its block (not relied on)
  assumption 17  When a new clock setting takes effect (not relied on)
  assumption 18  Which oscillators a reset waits for (not relied on)
  assumption 19  Where the sub-CR timer and the prescaler start (not relied on)
  assumption 20  The time-base counter when its clock changes (not relied on)
  assumption 21  Several oscillators to wait for (not relied on)
  assumption 24  How soon a sleep begins and ends (not relied on)
  assumption 30  How many counts a period of the composite timer has (not relied on)
  assumption 31  The first period of the composite timer, and one with a clear in it (not relied on)
  assumption 37  When the LIN-UART begins a byte, and raises TDRE (not relied on)
  assumption 40  When the UART/SIO begins to send (not relied on)
  assumption 44  The first pulses of the UART/SIO's baud rate generator (not relied on)
  assumption 45  How long a reset holds the reset pin low (not relied on)
This run did something unusual:
  assumption 5: DAA where its table has no line (once)
```

The counts are those since the machine was made, except the lowest SP, which starts again
at a reset. The numbers are those of the [assumptions](assumptions.md). What a chip has and
this emulator lacks is in [`blocks.md`](blocks.md).

## In a test

The second half is `unusual`, a tuple that is empty if there was nothing of the kind. End a
test with

```python
self.assertFalse(m.report().unusual)
```

or, without `unittest`,

```python
assert not m.report().unusual, m.report()
```

If that fails, the text says what is in it. Python says nothing about a bare `assert`, so
that form needs the report after the comma. A test that expects something there names it,
and so still fails for anything else:

```python
self.assertEqual([item.what for item in m.report().unusual], [5])
```

**What that line leaves out.** It says nothing about the first half, and some assumptions there
can change a result. If the code under test changes RP or DP, add

```python
self.assertNotIn(15, m.assumed)
```

If it must not depend on when exactly an interrupt comes, do the same for 3, 12 and 16.

It also says nothing about an image without a mode byte (13), which wouldn't start on a chip.

**Code that reads PS**, to save it or to change a bank, relies on 1 or 2 nearly each time. It
doesn't when H comes straight from ADDC, SUBC (not ADDCW or SUBCW) or MOVW PS,A, or when the
read is the first instruction of a call. A test of such code expects the assumption, with
`[1]` or `[2]` in the place of `[5]` above. It then no longer notices a DAA or DAS that relies
on the same one, so test decimal sums on a machine of their own.

`what` is one of these:

- the number of an assumption. `Machine.assumed` has the counts of all of them, of both
  halves;
- the reason of a note, such as `"unbuilt-read"`: trouble that was counted instead of
  stopping the run, as in `Machine.notes`. A division by zero or an opcode 44 that is
  passed over comes twice, as a note and as assumption 6 or 7;
- `"ending"`: a run ended in trouble, for want of a valid start, with a reset by the
  program or a watchdog, in a sleep that nothing ends, or at the limit of the log; or a
  function given to [`Machine.at`](time.md) or a [device](board.md#devices) raised an
  error. `Machine.run` returns the
  former without raising an error, so they are easily missed, and the report keeps them
  for good. The same ending at the same place is one line with a count. An ending that
  `allow` lets through is kept as well. One that was raised as a `StopError` is here only
  until the next run or call. So is the limit of the log, however it was met: nothing goes
  on before the log is cleared or the limit raised.

A run that reaches its limit of cycles, instructions or time is not here, even if it was
meant to get somewhere else. `run_until` and `call` raise an error then, but `run` with
`until_pc` only returns the reason `cycle-limit`, `instruction-limit` or `time`: use
`run_until`, or check that the reason is `pc`.

## Which assumption goes where

A warning that comes with nearly every program is soon read by nobody, but one that is
missing can let a wrong result pass. So an assumption is in the second half if it can change
what a program computes or does, also when sound programs rely on it at times, as with 1
and 2. The first half has those that change only the count of cycles (11 and 14), an image
that was never meant to start by itself (13), the new bank pointers (15), and those about
the moment of an event or an interrupt (3, 12, 16 to 21, 24, 30, 31, 37, 40, 44 and 45).

| Assumption | Half | Why |
|---|---|---|
| 1 H after an instruction that isn't an addition or a subtraction | second | it can change the result of DAA or DAS, or a saved PS |
| 2 H after a word operation, a comparison, or INC and DEC | second | as 1, and one of its choices is weak |
| 3 A request right after I, IL or its level changed | first | an interrupt could come one instruction earlier or later; every section that holds interrupts back meets it sooner or later |
| 4 A store into the next instruction | second | other code could run; few programs do it |
| 5 DAA where its table has no line | second | the sum can be wrong, and the operands most likely are |
| 6 Division by zero | second | A and T are made up |
| 7 Opcode 44 | second | the program is almost certainly lost |
| 8 Addresses past either end of memory | second | another byte could be meant, and it is mostly a mistake |
| 9 Stacking PS over its own mirror at 0078 | second | registers could come back wrong; no sound program has its stack there |
| 10 A direct word at the edge of a bank | second | half of the word could be somewhere else |
| 11 One or two cycles for CMPW A and XCHW A,SP | first | ordinary programs compare words, and it changes only the cycles, by at most one each time |
| 12 A more urgent request right after an interrupt entry | first | two interrupt routines could run in the other order; it takes a request within nine cycles, so a long test meets it by accident |
| 13 A mode byte other than 00 | first if no byte was loaded there, second if the image has a wrong one | an image of a single routine has no mode byte, and needs none; but a whole program with a wrong one wouldn't start on a chip |
| 14 How many cycles the known extras take | first | every count with extras rests on it, so it is never marked |
| 15 A new RP or DP in the very next instruction | first | most programs that change a register bank use it at once |
| 16 An event inside an instruction that uses its block | first | the program sees the event one instruction later, or a write undoes it; a loop that waits for a flag meets it all the time |
| 17 When a new clock setting takes effect | first | what follows moves by less than one instruction |
| 18 Which oscillators a reset waits for | first | only the time between a reset and the program's start depends on it |
| 19 Where the sub-CR timer and the prescaler start | first | the first period can be shorter; all later ones are the same |
| 20 The time-base counter when its clock changes | first | one interval of the timer or the watchdog can be longer or shorter; most programs change the clock once, at their start |
| 21 Several oscillators to wait for | first | a clock is ready earlier or later, which a program has to wait for in any case |
| 22 How much a trim step changes | second | everything after it runs at a speed that a chip hardly has exactly, serial ports too |
| 23 A watchdog whose sub-CR clock is switched off | second | whether a watchdog still works at all; no sound program does this |
| 24 How soon a sleep begins and ends | first | the program goes on earlier or later by a part of a millisecond |
| 25 A pin that a peripheral drives, read while its direction bit is 1 | second | the program sees another level |
| 26 The level of an input that is switched off | second | the program or a peripheral sees another level, and most likely AIDRL was forgotten |
| 27 Port register bits without a pin | second | the program sees bits that may not be there |
| 28 Data 0 for the reset pin while it can't output a reset | second | the chip might never start |
| 29 The reset pin changes its function while its data bit is 0 | second | the chip could reset itself, or not take the new function |
| 30 How many counts a period of the composite timer has | first | every use of the timer rests on it, and a long period is hardly another one |
| 31 The first period of the composite timer, and one with a clear in it | first | only these periods are shorter or longer, by one count |
| 32 Settings of a composite timer that runs or is just being started | second | an interrupt could come that stays away here, or a pin start at the other level |
| 33 The upper composite timer in 16-bit operation | second | the timer could run in another mode, or a pin move that stands still here |
| 34 What the data registers of a composite timer take and give | second | the program reads another number, or a period has another length |
| 35 Where the LIN-UART samples a bit | second | a bit could be read the other way: the two rates are too far apart, or the line is noisy |
| 36 The LIN-UART after the first stop bit | second | an error could be missing, or bytes be cut out of the line at other places |
| 37 When the LIN-UART begins a byte, and raises TDRE | first | each byte sent rests on it, and only its time does |
| 38 The LIN-UART disturbed in the middle of a byte | second | a byte could be lost or garbled, and the manual warns of it |
| 39 The LIN-UART's received data after an error | second | the byte could be another one |
| 40 When the UART/SIO begins to send | first | a byte leaves earlier or later by a part of a bit; every program that sends rests on it |
| 41 Where the UART/SIO samples a bit | second | another byte could be received; only a disturbed line or a wrong rate leads there |
| 42 Settings of the UART/SIO that change in the middle of a byte | second | the byte could be lost or become another one, and the manual forbids it |
| 44 The first pulses of the UART/SIO's baud rate generator | first | what is sent right after the setup can move, by less than 256 counts, and a byte that comes in then can be lost |
| 45 How long a reset holds the reset pin low | first | what the board sees ends earlier or later; the program starts at the same time |
| 46 A crystal without its pins | second | a program that waits for the main clock hangs, and most likely SYSC was forgotten |
| 47 The reset output of a member whose pin can't be a port pin | second | the rest of the board could be reset with the chip, or not |
| 50 The toggle bit, read by code that runs in flash | second | the program could take a write for finished that isn't |
| 51 How long erasing takes | second | the program waits longer or shorter, by seconds with a full sector |
| 52 What a reset leaves in flash that is being written or erased | second | the program finds other bytes there; the test has cut it on purpose, and expects this |
| 53 How a chip gives up on programming a 1 over a 0 | second | a sound program erases first, so it never comes here |
| 54 A command to flash after a flag was cleared | second | the command is ignored here, and a chip might take it; F0 before it makes both do the same |
| 55 Addresses in commands while two sectors are swapped | second | another byte or sector could be written |
| 56 What the protection byte does to a program's own commands | second | whether the byte is written at all |
| 57 A trim of the main CR clock other than the factory's | second | as 22: everything runs at a speed that a chip hardly has exactly |
| 58 When the flag of a failed job comes | second | a loader that reads HANG and at once the flag could miss it |
| 59 How close the writes of a command have to be | second | only the strict rule marks it: a command could be refused, or not |
| 60 What a job that was made to fail does and leaves | second | the test made it fail, and expects other bytes |

Some of these were close:

- **30** matters for a short period: with a compare value of 1 a chip could take twice as long.
  With 100 it is one percent, about what the oscillator is off anyway. But the mark can't be avoided
  by any program that uses the timer. If a test rests on a short period, look at its count.
- **13** keeps a program from starting, but only until the test calls a routine or sets a
  register. From then on `run` runs the program as if it had started. So a wrong byte in an
  image must be seen: the report shows it as soon as the image is loaded, and goes on when
  another is loaded on top. Its count is that of the resets that read such a byte; while
  there are none, the line says "no reset has read one yet". A `.bin` file that is filled up
  with FF has a wrong one too, even if it holds a single routine: leave the filling out.
- **15 can change a result**: on a chip with a delay, the instruction would use the old
  bank. But a warning in most real programs would teach people to ignore the second half.
  So the report always shows how often it was relied on, and a test that must not depend
  on it says `self.assertNotIn(15, m.assumed)`. A NOP after the change removes the doubt.
- **1 and 2** also come from sound code that only saves PS and puts it back, where H rarely
  matters. The emulator can't tell that from code that uses H, and a wrong decimal sum must
  not pass unseen, so they stay in the second half.
- **1 and 2 with interrupts.** An interrupt entry stacks the whole PS nearly every time with
  such an H, without harm, and so isn't marked. The doubt stays with the stacked byte and
  comes back with RETI: a DAA after it is marked, and so is a routine that reads the
  stacked PS.
- **41 is marked by sound lines too**: when the other side's rate is a few percent off, or with a
  small value in BRSR0, an edge falls between the samples of a bit at times. The bit is right then,
  but a receiver that looks a little earlier or later might not have it.
- **3, 12 and 16 can change a result** as well, but only through the moment at which an
  interrupt or an event comes. A sound program has to stand that in any case, since on a chip it
  can come one instruction earlier or later for many reasons. In the second half they would
  make a long test fail by an accident of timing. The counts are always shown.
