# Composite timers

The chip has two channels, 0 and 1, each with two 8-bit timers that can also work as one of 16
bits. Here they are **interval timers**: they count a clock up to a value, raise a flag, ask for an
interrupt and turn a pin. Everything else that they can do on a chip stops the run with
`unbuilt-mode`. Pages are of MN702-00009.

| | Channel 0, lower | Channel 0, upper | Channel 1, lower | Channel 1, upper |
|---|---|---|---|---|
| Mode and clock | T00CR0 | T01CR0 | T10CR0 | T11CR0 |
| Start, interrupt, output | T00CR1 | T01CR1 | T10CR1 | T11CR1 |
| Compare value, count | T00DR | T01DR | T10DR | T11DR |
| Both timers | TMCR0 | TMCR0 | TMCR1 | TMCR1 |
| Interrupt request | 5 | 6 | 22 | 14 |
| Output pin | P05 | P06 | P62 | P63 |

The rest of this page writes the names of channel 0.

## What stops

| Register, bits | Value | What it would be | Reason |
|---|---|---|---|
| T00CR0, F3 to F0 (0F) | 3, 4 | PWM with a fixed or a variable cycle | `unbuilt-mode` |
| | 5 to 9 | PWC, the measuring of pulses | `unbuilt-mode` |
| | A to F | input capture | `unbuilt-mode` |
| T00CR0, C2 to C0 (70) | 7 | the external clock, EC0 or EC1 | `unbuilt-mode` |
| TMCR0, TIS (20) | 1 | the LIN-UART's signal as the input of timer 00 | `unbuilt-mode` |
| TMCR1, TIS (20) | 1 | forbidden, as channel 1 has no such signal (p. 168) | `reserved-setting` |
| T00DR | 00 | forbidden while STA is 1 (p. 146) | `reserved-setting` |
| T00CR1, STA (80) | 1 | a start with the compare value 00, which it also has after a reset | `reserved-setting` |

`stop.detail` has the bits at fault. The writes to T00CR0 and TMCR0 stop whether or not the timer
runs, even where a running one would ignore them. So does the external clock in T01CR0 in 16-bit
operation, where that field does nothing (p. 161).

**00 as a compare value.** A timer that stands still takes it, so a program can clear the register,
or write a 16-bit value with a low byte of 00 before it sets MOD. In 16-bit operation only the whole
value may not be 0000. The manual isn't clear on either, so each 00 that is taken marks
[assumption 34](assumptions.md).

FE00 to FE11 in TMCR0, the noise filter for the inputs, are stored and do nothing, as no input
works.

## The count

The count is 00 when the timer starts, and each edge of its clock adds one. A compare value of
**n makes periods of n counts** ([assumption 30](assumptions.md)). At the match IF goes up, the
output turns, and the compare value for the next one is taken from T00DR.

| F3 to F0 | At the match |
|---|---|
| 0, one-shot | the timer stops: STA goes to 0 |
| 1, continuous | the count starts again at 00 |
| 2, free-run | the count goes on, through FF to 00. The next match with the same value is 256 counts later, or 65,536 in 16 bits. The overflow raises no flag (p. 149) |

A value that is written to T00DR while the timer runs counts **from the next match**, or from the
next start, whichever comes first.

| C2 to C0 | One count |
|---|---|
| 0 to 5 | 1, 2, 4, 8, 16 or 32 cycles of the machine clock, from the prescaler |
| 6 | 64 cycles of the source clock, before the divider, from the time-base timer. With a crystal these are 128 of its periods |

With a PLL at 16 MHz, no divider, C2 to C0 = 1 and 9C40 hex, a period is
40,000 × 2 × 62.5 ns = 5 ms, exactly.

**The first period is shorter.** The prescaler and the time-base timer run all the time and don't
wait for the timer, so its first count is cut short, by up to its whole length
([assumption 31](assumptions.md)). All later periods have their full length.

**A change of the clock**, its divider or its trim keeps the count, and the rest of the period
passes at the new speed. A clear of the time-base timer keeps it as well, and the next count then
takes 64 whole cycles. Whether a clear counts as an edge on a chip is open, and part of
[assumption 31](assumptions.md). In sub-CR clock mode the time-base timer stands still, and with it
a timer that counts it.

HO suspends the count, and the timer goes on from the same number. STA = 0 clears it. The timers
run on in sleep mode.

## Reading the count

T00DR gives the count, not the value that was written to it. While STA is 0 it gives 00
([assumption 34](assumptions.md)). `Bench.read(..., rmw=True)`, the read of a bit instruction, gives
the value that was written. No program sees that, as no bit instruction reaches this address.

## 16 bits

With MOD in TMCR0 the lower timer counts to a word, whose high byte is in T01DR. Its clock, mode,
flag, interrupt and pin are those of both.

- **Write T01DR first.** It goes into a buffer, and the write to T00DR takes both bytes over. `MOVW
  0x0F94,A` does it in this order.
- **Read T01DR first.** That keeps the low byte of the same moment for the read of T00DR. `MOVW
  A,0x0F94` does it too.
- STA of T00CR1 starts both. A 0 in STA of either stops both, and HO of either suspends both.
- C2 to C0 in T01CR0 do nothing (p. 161), and its IF stays 0 (p. 165).
- What the manual leaves open about the upper timer is [assumption 33](assumptions.md).

## Settings while the timer runs

Set the mode and the clock before the start. While STA is 1:

- writes to T00CR0 are lost, IFE included ([assumption 32](assumptions.md)). MOD can't change while
  one of the two timers runs, nor can the filter bits of one that does;
- SO doesn't change. It is the level that the output gets at the start.

## Flags and interrupts

An interrupt needs both IE in T00CR1 and IFE in T00CR0. IF goes up without them too. Writing 0
clears it, and 1 does nothing. SETB, CLRB and the like read IF as 1, so they clear it only if it is
their own bit (p. 165).

## The output pin

OE takes the pin from its port, whatever the direction register says, and gives it back when it goes
to 0. The pin then shows TO0, which can be read in TMCR0:

- it gets the level of SO when the timer starts, not when SO is written;
- it turns at each match, at the exact time of the match;
- it keeps its level when the timer stops, until the next start;
- it is 0 after another mode was selected, until the timer starts in that mode (p. 167);
- a reset clears it and releases the pin.

A program can read the pin through its port, with the direction bit at 0 and, for P05 and P06, the
bit in AIDRL at 1 ([board.md](board.md#what-a-program-reads)). A device hears of a match that falls
into an instruction at that instruction's end, with the exact time.
