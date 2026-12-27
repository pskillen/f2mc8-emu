# How the emulator is checked

There is no real chip behind any of this yet, and no other emulator or simulator is used
for comparison. So the processor is checked in several ways that fail for different
reasons, and this page says what each can and can't show. What is simplified in the chip
around the processor is in [`blocks.md`](blocks.md).

## The processor

| Check | Run by | Finds | Can't find |
|---|---|---|---|
| [Instruction cases](test-cases.md): 1,026 single steps with their expected results, written from the documents without sight of the emulator | `make check` | slips in the emulator | a misreading that the emulator and the cases share, which is likelier because AI models of the same family wrote both; whatever no case touches |
| Comparison with a second model: random steps on both | `make check`, some seconds; `make compare`, 10 million steps | slips and misreadings that only one of the two has, in combinations nobody thought of | what both read wrongly in the same way, and errors in the documents |
| [Another disassembler](#another-disassembler), f2mc8dasm, on every opcode | `make f2mc8dasm`, which needs that program | a wrong name, operand or length in the instruction table | what an instruction does, its flags and its cycles |
| Arithmetic: all products, quotients multiplied back, sums taken back, decimal sums | `make check` | wrong results and carries, whatever a document says | which register or flag a result belongs in |
| Planted faults: 83 faults in the processor, one at a time | `make faults` | checks that can't see | kinds of fault that aren't on the list |

The first two rest on the same three documents ([NOTICE](../NOTICE.md)). If a document
is wrong about a cycle count or an interrupt, everything above passes. Only
measurements on a chip can settle that.

## The second model

[`ref/refcpu.py`](../ref/refcpu.py) is a slow, plain model of the processor that shares
no code or table with the emulator. The emulator's core was written by one AI model,
and the second model by one of another vendor. It had the published documents and a
description of the interface, and never saw the core. It was revised once by the same
model, after a check against the documents that sent back questions with page numbers.
Two small things in it were changed later, not by its author: an undefined opcode right
after an interrupt entry no longer ends the doubt about the next request (assumption 12),
and a comment about 0078 no longer takes a side on a point that is open.

Where the documents don't settle something, the second model says so in its result in
most cases, instead of choosing quietly. It names no doubt about H after CMP, CMPW,
ADDCW, SUBCW, INC Ri, DEC Ri, INCW A and DECW A (assumption 2), about a direct word at
the edge of a bank (10), a store into the next instruction (4), or new bank pointers
(15), nor about RETI with SP = 0077 (9).

It numbers its open points P001 and on. These numbers are its own. The instruction cases
have a list as well, [`open-points.json`](../tests/cases/open-points.json): P007 is the same
question in both lists, the other numbers differ.

[`tests/compare.py`](../tests/compare.py) puts both in the same random state, takes the
same step on both, and wants everything to be equal:

- the kind of step, the length, the table cycles, and the extra cycles that its data
  accesses call for;
- every data access in order, with its read-modify-write mark;
- all registers and flags, and all 64 KB of memory;
- which interrupt request is due, whether a reset starts the program, and the totals.

The states lean to where mistakes are likely: carries, page ends, bank pointers, words
over FFFF, stacks at the ends of RAM and over 0078, code that overwrites itself.

**Open points aren't skipped.** For each, a rule in the script names the entry of the
[assumptions](assumptions.md) that settles it, and works out from its text what the core
must do. The core must do exactly that. It must also mark the entries of the rules that
the step uses, and no others; only the marks for the flag H are left out. The run prints
how often each rule was used and how often it changed the second model's result. A point
without a rule fails, and so does a long run in which a rule was never used. The rules
that change a result are these:

| Rule | Assumption |
|---|---|
| H after INCW A and DECW A. The second model reads the documents the other way, and sets H from the lowest four bits | 2 |
| DAA outside its table | 5 |
| An interrupt entry or a RETI with the stack over 0078 | 9 |

In the last two rows the second model gives no result of its own. The value that the
core must have comes from the text of the assumption alone, so agreement there shows
only that the core does what this project wrote down, not that a second reading agrees.

```sh
make -j2 compare                            # 10 million steps in 8 parts, two at a time
make compare-3                              # one part
python3 -m tests.compare --case 1234        # one case, as a failure prints it
python3 -m tests.compare --first 5000000    # other steps than those of `make compare`
```

A run needs about 30 MB of memory for each part.

Not compared: the marks for H (entries 1 and 2), which are given where H is used and rest
on whichever earlier instruction left it, not on the step itself; code at 0078, which
the core refuses; and `f2mc8_run`, which runs many steps in one call. `make check` has
tests of its own for these.

Where the second model names no doubt, the script works out from the entry's text when
the core must mark it: a store into the next instruction (4), a direct word at the edge
of a bank (10), new bank pointers (15), a RETI with SP = 0077, and a stack over 0078
that leaves RP and DP as they were (both 9).

## Planted faults

A check that can't fail proves nothing. [`tests/faults.py`](../tests/faults.py) changes
one thing in a copy of the C sources, builds it, and runs the checks against it. The
instruction cases or the comparison must catch each fault in the processor. Another
223 faults are in the parts that those two can't see: the run loop, stops, registers,
memory areas, ports, the log, time, events, requests, sleep, pins, snapshots, the bench, and
the clocks and the watchdog, which have 45, and SYSC, which has 29. The other tests must
catch these.
Another 61 are in the composite timers and in how a device answers them, and only the tests of the
timers run against them.
Another 48 are in the UART/SIO, and only its own tests run against them.
Another 68 are in the LIN-UART, and only its own tests run against them.
Another 71 are in flash that a program writes and in the strict rules, and only the tests of those
and of the sweep run against them.
Another 13 are about the order of stops in C, a rule for blocks or a table of the chip, which only
the C tests see.
Four more check that a pair ends each step at the right time and handles logs and stops,
including a log left over from an interrupted call.

The tests most likely to catch a fault run first, so most faults are caught in a second or
two. A fault counts as missed only after all the tests for its kind have passed. Before the
first fault, each run of tests that the faults will go through must pass without one.

```sh
make -j2 faults                             # all, in two halves
make -j4 FAULT_PARTS=4 faults               # in as many parts as there are processors to use
make -j2 ONLY=src/pins.c faults             # those in one file; or numbers, such as 7,20-31
python3 -m tests.faults --only 7            # one, with what it was caught by
```

## Another disassembler

The processor, the assembler and the disassembler here share one instruction table, so they
would all agree on a wrong row. [f2mc8dasm](https://github.com/mnaberez/f2mc8dasm) was
written by somebody else, for real firmware. It was made for the older F2MC-8L family and
labels its output so, though its author lists the F2MC-8FX as well.
[`tests/f2mc8dasm.py`](../tests/f2mc8dasm.py) gives both the same bytes: each of the 256
opcodes, and a second time, with other values, the 99 that have operand bytes behind them.
All branches are tried forwards and backwards. These must agree for each:

- the length;
- the instruction;
- the kind and value of each operand, with labels and symbols resolved to addresses.

For the undefined opcode 44, both must show one byte of data.

It shows that two programs read the same bytes as the same instructions. It shows nothing
about what an instruction does, its flags or its cycles. Both tables may rest on the same
manual, so a mistake in it could be in both. And f2mc8dasm prints an offset from IX as a
plain byte: that it has a sign is taken from the manual (002-07004 p. 41).

An opcode that f2mc8dasm didn't reach, or printed as data, is an error, and so is a line of
its output that the script can't read. The few differences in spelling that are allowed are
in one list at the top of the script, each with its reason. `make check` runs the comparison
against made-up output, with wrong rows in the table, to see that it notices them.
[CONTRIBUTING](../CONTRIBUTING.md#tests) says how to install f2mc8dasm and run it.

## Time, events and requests

The rules are tested with a block of their own, on a chip that nobody makes. It
books events, raises requests, moves pins, sleeps and resets when a test program tells it to.
`tests/test_time.py` goes through the order of [`time.md`](time.md) case by case with it, and
compares the time of 1,000 runs, with random frequencies of both oscillators, with sums made
of Python's fractions. `tests/test_blocks.c` tries every value in every register of every
block, for the rules that all blocks have to keep: a refusal changes nothing and names the bits
at fault, and a block keeps its whole state in the machine. It also takes snapshots of 200
machines, each at a random place of a random program, and wants the restored one to be the same
as the first, byte for byte, both at once and after another 2,000 cycles.

`tests/test_pins.py` has a table of all combinations of what the chip and the board can do to a
pin. It also plays 120 random stories of blocks, board and devices with eight seeds each: up to the
first stop or note about a pin without a level they must be the same.

`tests/test_bench.py` lets 150 random programs run, makes the same accesses at the same times on the
[bench](bench.md), and compares registers, pins, requests and logs.

`tests/test_clock.py` has the [clocks](clocks.md), the time-base timer, the watchdog, sleep and
resets, with times that are worked out by hand from the manual's pages, to the picosecond. It
moves an event through an instruction that changes the clock, one cycle at a time, and compares
60 random programs that change clock, divider and trim with a small model of its own that uses
Python's fractions. `tests/test_sysc.py` has what SYSC decides for the clocks and for resets: all
256 values in each clock mode, and the pulse on PF2 for each cause and setting.

`tests/test_clock_from_the_manual.py` has 54 more tests of the same. An AI model from
another company wrote them from the manuals alone, without sight of the code. They found one mistake
in the emulator, which is corrected. They were changed since, in three ways that comments there
explain. Where a page leaves a point open, or a time is rounded, some expected values are wider.
What CRTH, CRTL and CRTDA hold without bytes in flash is now this emulator's own choice, so it
isn't checked against anything. One test has another image, whose trim leaves the clock above 0 Hz.

`tests/test_ctimer.py` has the [composite timers](composite-timer.md), with times from the manual's
pages. A small model in Python that counts one by one runs beside them through 60 random sequences
of settings, starts, stops and changes of the clock, and through all 256 values of each register in
nine states of the timers.

`tests/test_ctimer_from_the_manual.py` has 24 more, written in the same way as those for the clocks.
They found no mistake in the count or the times. Three were changed to run here: two read the count
in a way that no program can, and one had the noise filter stop, which p. 168 and 169 of the manual
don't ask for. A fourth has one more step before it starts, the write to SYSC that gives a crystal
its pins. What it expects is as it was.

`tests/test_timers_and_pins.py` has the timers' outputs on a board: devices that answer them, a port
that is read while a timer has its pin, pull-ups, and snapshots.

`tests/test_uartsio.py` has the [UART/SIO](uart-sio.md): each edge and flag by hand from the pages,
the limits of the other side's rate from both sides, and all 256 values of each register in eight
states. A second UART in Python, made in another way, agrees with it over 120 random sequences of
bytes, formats, rates, gaps, disturbances and wrong frames.

`tests/test_uartsio_from_the_manual.py` has 37 more, written from the manuals alone by an AI model
from another company, without sight of the code. They found no mistake in the emulator. Three were
changed since, where they expected something that no page says: that 00 or 01 in BRSR0 is refused
while the UART is off, that a new setting in the middle of a frame is refused, and what a plain read
shows of an output.

`tests/test_timers_and_uart.py` has the UART and a timer at work together: their interrupts, one
inside the other, their pins, a device that answers, and snapshots in the middle. A program and the
bench do the same there.

`tests/test_linuart.py` has the [LIN-UART](lin-uart.md): edges, flags and requests at times that are
worked out by hand, how far the two rates may differ, from both sides of each limit, and a program
that sends to itself by interrupt over a wire. It compares 60 runs of random formats, rates, gaps,
wrong bits and noise with a small model of its own, written from the same pages by the same author:
that finds slips, not misreadings. `tests/test_blocks.c` tries all values of its registers in ten
states, such as in the middle of a byte.

`tests/test_linuart_from_the_manual.py` has 36 more, written from the manuals alone by an AI model
from another company, without sight of the code. They found two mistakes in the emulator, which are
corrected: a plain read of ESCR stopped, and OTO without EXT stopped for the wrong reason. The tests
were changed since. A write lasts a cycle here, which counts, and an output reads as its latch. MS,
SCDE and SSM are fixed at 0, not refused. When the count goes on after a software reset is open by a
cycle. And two tests are gone, which wanted a refusal of reload values below 4 and of a new one
during a transfer: [assumptions](assumptions.md) 35 and 38 mark these instead.

`tests/test_two_uarts.py` has both serial ports, each at the other end of the other's line: bytes in
both directions at once at 9600 and 38400 baud, rates that don't match, their lines read through the
ports, and a reset in the middle of it.

`tests/test_flash.py` has [flash that a program writes](flash.md): commands and status bits from the
manual's pages, times to the cycle, the swap, and what each kind of reset leaves of a byte and of a
sector, for all five kinds of unknown byte. `tests/test_sweep.py` wants the
[sweep](sweep.md) to cut each write of a small program at its beginning and in its middle, and to refuse an
update with nothing to cut. `tests/test_update.py` sweeps the loader in `examples/update.py` into each of
its slots, and wants two loaders with a mistake to be found. All of these were written by the author of the
code.

`tests/test_flash_from_the_manual.py` has 31 more about flash. They were written from the manual's pages by
an AI model that hadn't seen the code, but is of the same family as the one that wrote it. All passed.

`tests/test_pair.py` has [two chips side by side](pair.md): edges that must come at their exact distances,
clocks 2 % too slow and too fast, how late an edge can be after a stop, resets and
power cuts of both, and an object that isn't a chip.

`make speed` measures how fast four programs run, one with a serial port at work, and two chips
together. It fails if one of the programs runs slower than a chip at 16 MHz would.

## The chip around the processor

`tests/test_ports.py` puts each of the 29 pins through all combinations of its direction, data
and pull-up bits, AIDRL, settings of SYSC and seven things that the board can do, and
compares output, level and both kinds of reads with a small model written from the pages. It
also writes all 256 values to every port register. `tests/test_ports_from_the_manual.py` was
written from the manuals by an AI model from another company, which hadn't seen the code.
`tests/test_clocks_and_pins.py` has what the ports and the clocks do together: pins that move while
the clock changes, a watchdog reset in the middle of a keypad scan, and snapshots of both.

The registers, ports and memory areas have one source, the manuals, and no other second
model. Tests in `tests/test_machine.py` follow the pages, so a page that was misread
once can be wrong in both the emulator and its test.
