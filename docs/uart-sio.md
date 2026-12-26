# The UART/SIO

The smaller of the chip's two serial ports, with its input UI0 on P16, its output UO0 on P15 and
interrupt request 4. This page says what works, when things happen, and what stops. Pages are of
MN702-00009.

## What works, and what stops

Asynchronous mode works with the baud rate generator as its clock: 5 to 8 data bits in either
order, even, odd or no parity, one or two stop bits, all flags and the request.

| Not modelled | What a program would write | The run ends with |
|---|---|---|
| clocked mode | 1 in MD, SMC10 bit 0 | `unbuilt-mode` |
| the external clock on UCK0 | 1 in CKS, SMC10 bit 1. It is for clocked mode only (p. 478) | `reserved-setting`, or `unbuilt-mode` together with MD |
| the clock output on UCK0 | 1 in SCKE, SMC20 bit 7 | `unbuilt-mode` |
| a baud rate of 00 or 01 in BRSR0, which a UART can't have (p. 488) | whichever write comes last of BRSR0, BRGE in PSSR0, and RXE or TXE in SMC20 | `reserved-setting` |

`stop.detail` has the bits that caused it.

## The rate

    baud rate = machine clock / (prescaler * BRSR0 * 4)

PSS in PSSR0 selects a prescaler of 1, 2, 4 or 8. The generator gives four pulses to a bit
(p. 488). At 16 MHz:

| Rate | PSSR0 | BRSR0 | Cycles in a bit | Really |
|---|---|---|---|---|
| 9600 | 05 | D0 | 1,664 | 9,615 |
| 38400 | 04 | 68 | 416 | 38,462 |

It counts the machine clock, so another divider, another clock or another trim changes the rate at
once, also in the middle of a byte. The byte goes on with the bits that are left at the new rate.

Set BRSR0 before BRGE in PSSR0. In the order of p. 462, PSSR0 first, the generator is in a count
of 256 already when BRSR0 gets its value, and by assumption 44 that count runs off first. A byte
that comes in meanwhile can be lost without a flag. At 16 MHz the count takes 16 µs with the
prescaler at 1 and 128 µs with it at 8.

## Sending

A byte written to TDR0 moves on one machine cycle later, if nothing is being sent, and TDRE is 1
again (p. 469). The start bit begins with the next pulse. While a byte is being sent, the next one
waits in TDR0, with TDRE at 0, until the end of the last stop bit. It then follows without a gap.

- TCPL goes up at the end of the last stop bit if no byte waits (p. 468). Only a 0 written to it
  clears it.
- A write to TDR0 while TDRE is 0 is ignored (p. 484). TDR0 still shows a byte that has moved on,
  until the next one is written.
- **TXE at 0 ends the byte at once**, and the line goes high. TDRE and TCPL go up (p. 480). Without
  a byte on its way only TDRE does (p. 484).
- **A byte may wait in TDR0 for TXE**, but any write to SMC20 that leaves TXE at 0 drops it (p. 484).
- P15 belongs to the port while TXOE is 0. Sending goes on without it. P14, the pin of the clock, is
  always the port's, as SCKE can't be 1.

## Receiving

The receiver looks at the line with every pulse. A high sample and three low ones after it are a
start bit (p. 467). From there on, a bit is the majority of three samples: two on pulses, and one
halfway between these. Counted in pulses from the last high sample, those of the first bit are at
6, 6.5 and 7, and each later bit has them 4 pulses further on.

- **All flags go up with the last sample of the first stop bit**: RDRF, or the errors. The second
  stop bit isn't checked (p. 466).
- An error keeps the byte out of RDR0, and RDRF stays as it was (p. 466). **While an error flag is
  up, later bytes are lost too** (p. 473), so a program has to write 0 to RERC even if it has no use
  for the error.
- On an overrun the first byte stays in RDR0.
- Reading RDR0 clears RDRF, and no error.
- RXE at 0 drops the byte that is coming in and leaves the flags alone (p. 480).
- After RXE is set, the line must be high for one pulse before a start bit counts. After a break it
  must be high again.

**A short disturbance** does nothing if no sample falls into it, or only one of a bit's three. Then
it is marked as assumption 41, since a real receiver may look at a slightly other place. One that is
low for three pulses begins a byte.

**How far the other side may be off.** Without parity, with 8 bits and one stop bit, any rate from
4.0 % too slow to 3.9 % too fast works, wherever its edges fall between the pulses. With parity it is
3.6 and 3.5 %. The manual promises 3 % either way (p. 463). The rates in the table above are already
0.16 % too fast.

A program can read the line meanwhile, as bit 6 of PDR1 with its direction bit at 0.

## In a test

[`Machine.serial`](serial.md) sends and receives bytes at any rate, and can play a whole other side.
Without it, P16 needs a level, or the receiver ends the run with `pin-floating`. A resistor will do.
A wire sends everything back:

```python
from f2mc8emu.testing import Bench

bench = Bench()
bench.pin("P16").pull(1)
bench.wire("P15", "P16")
bench.write("SMC10", 0x0C)  # 8 bits, no parity, 1 stop bit
bench.write("BRSR0", 26)
bench.write("PSSR0", 0x04)
bench.write("SMC20", 0x78)  # TXOE, RERC, RXE, TXE
bench.idle(26)  # one pulse with the line high
bench.write("TDR0", 0x5A)
bench.idle(11 * 4 * 26)
assert bench.read("SSR0") == 0x07  # RDRF, TCPL, TDRE
assert bench.read("RDR0") == 0x5A
```

If a level changes at the very moment of a sample, the receiver still sees the old one, as a
clocked circuit does. A line that floated until then had no old one, so the new one counts. Serial
ports are the one place where the board doesn't come first ([`board.md`](board.md#times)).

## Where the manual leaves something open

Assumptions [40](assumptions.md), 41, 42 and 44 are about this block. 42 is the one to look for in a
report: the program changed SMC10, PSSR0 or BRSR0 in the middle of a byte, which the manual forbids
(p. 465, 468 and 491). A byte that comes in counts from the first low sample of its start bit.
