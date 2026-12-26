# The LIN-UART

What the asynchronous serial port on P04 (SIN) and P03 (SOT) does here. Pages are of MN702-00009.
v is the reload value in BGR1 and BGR0, and a cycle is one of the machine clock.

## What works

Operating mode 0 (p. 223 to 226): 7 or 8 bits, none, even or odd parity, one or two stop bits, the
lowest or the highest bit first, sending and receiving at the same time. All flags work, and both
requests: 7 for reception and 8 for transmission (002-04627 p. 56).

A program for 9600 baud at 16 MHz, that sends with SOT and SIN joined by a wire:

```python
from f2mc8emu import Machine
from f2mc8emu.asm import assemble

m = Machine(image=assemble("""
        .org 0x9000
start:  MOV 0x06,#0x60          ; PLLC: four times the main CR clock
        MOV 0x07,#0x1C          ; SYCC: change to the PLL
ready:  MOV A,0x07
        AND A,#0xE0
        CMP A,#0xE0
        BNE ready               ; until the clock has 16 MHz
        MOV A,#0x10
        MOV 0x0FC3,A            ; AIDRL: P04 is a digital input
        MOVW A,#1666
        MOVW 0x0FBC,A           ; BGR1 and BGR0: 16,000,000 / 9600, less 1
        MOV 0x51,#0x01          ; SMR: SOT is an output
        MOV 0x50,#0x13          ; SCR: 8 bits, both directions
        MOV 0x53,#0x5A          ; TDR
wait:   BBC 0x52:4,wait         ; SSR: until RDRF
        MOV A,0x53              ; RDR
done:   JMP done
        .org 0xFFFD
        .db 0
        .dw start
"""))
m.wire("P03", "P04")
m.run_for(ms=3)
print(f"{m.reg.a & 0xFF:02x}")
```

```text
5a
```

**The input needs AIDRL.** P04 can be analogue, so bit 4 of AIDRL has to be 1, or the receiver
sees a low line for ever ([board.md](board.md#what-a-program-reads)). Its direction bit has to be
0. A program can read the line through PDR0 at any time meanwhile.

## The rate

A bit takes v + 1 cycles (p. 215), so v = 0x0682 gives 9598.08 baud at 16 MHz, and v = 0x01A0
gives 38369.30. With v = 0 the counters stand still, and nothing is sent. Reading BGR1 and BGR0
gives what the transmit counter holds, not v (p. 219). n cycles after a restart by REST or UPCL, up
to v, that is v - n.

v has to be at least 4 (p. 215). With 1 to 3 bytes still come and go here, and each counts as
[assumption 35](assumptions.md).

The counters count cycles. So if the machine clock changes, by SYCC or by the trim, a byte on its
way goes on with bits of another length, in both directions.

## When things happen

**Sending** ([assumption 37](assumptions.md)). The transmit counter runs from the moment that v is
written, whether or not there is anything to send. A write to TDR clears TDRE. When the counter is
loaded next, up to a bit later, the start bit begins and TDRE goes up again. A byte that is in TDR
when the last stop bit ends follows without a gap. TBI is 1 while no byte is on the line, so it is
1 between the write and the start bit too.

After a reset TDRE is 1: a program that sets TIE gets the interrupt at once (p. 207).

**Receiving** ([assumption 35](assumptions.md)). A falling edge restarts the receive counter. Each
bit is the majority of five samples, a cycle apart, around the middle of the bit. A start bit that
is high there was none. At the first stop bit, also if there are two, the byte goes to RDR, RDRF
goes up, and with it whichever of these is due:

| Flag | Cause | What RDR then holds ([assumption 39](assumptions.md)) |
|---|---|---|
| ORE | RDRF was still 1 | the new byte |
| PE | the number of ones doesn't fit the parity | the byte as it came |
| FRE | the stop bit was low | the byte as it came |

Reading RDR clears RDRF, and nothing else does but UPCL and a reset. The three errors stay, and
with them the request, until the program writes a 1 to CRE in SCR. Reception goes on in spite of
them.

After a framing error a line that is still low counts as the next start bit, without a falling
edge ([assumption 36](assumptions.md)). A line that is held low so gives a zero with FRE every 10
bits. The way out of p. 260 works: with RXE at 0 and then 1, the receiver waits for an edge.

If SIN changes at the very moment of a sample, the sample still has the old level, as in any clocked
circuit. The falling edge of a start bit follows the same rule: the first cycle that begins after
it begins the bit. So it makes no difference whether a test queues a change for that moment, makes
it when the time has come, or has it come over a wire.

**A floating SIN** is trouble, `pin-floating`, when a sample is taken or RBI or SIOP is read, but
not while the receiver waits for a start bit. Give the pin a level or a pull-up. If the line
floats until the very moment of a sample, that sample has the new level, as there was none before.
Queue such a change: a run up to that moment has already stopped.

**Reading ESCR** gives the level of SIN in SIOP, whatever was written there (p. 234 and 253). A bit
instruction gets what was written (p. 253). RBI in ECCR is that level too while no byte comes in.

## How far the two rates may differ

With 8 bits, no parity and one stop bit, L = v + 1, and c = L / 2 rounded down, all in cycles. The
start bit's falling edge is seen up to a cycle late, by the first cycle that begins after it. These
limits hold wherever in a cycle it comes:

- **The other side is slower:** its stop bit must have begun by the third sample of ours, 9 L + c
  after the edge was seen. So its bits may last (9 L + c) / 9 cycles.
- **The other side is faster:** its next start bit must not come before the last sample of our stop
  bit, 9 L + c + 2 after the edge was seen. So its bits have to last (9 L + c + 3) / 10 cycles.

| v | L | Shortest | Longest |
|---|---|---|---|
| 1666 (9600 baud) | 1667 | 1583.9 cycles, 5.0 % less | 1759.5 cycles, 5.5 % more |
| 416 (38400 baud) | 417 | 396.4 cycles, 4.9 % less | 440.1 cycles, 5.5 % more |

These are the emulator's limits. A chip's own rest on where it takes its samples, and are not
known. Real edges need time and real clocks waver, so stay well inside.

## What stops

| Register | Bits | Meaning | Reason |
|---|---|---|---|
| SMR | 7 and 6, MD1 and MD0 | operating modes 1 (multiprocessor), 2 (synchronous) and 3 (LIN) | `unbuilt-mode` |
| SMR | 4, EXT, with or without 5, OTO | external clock | `unbuilt-mode` |
| SMR | 5, OTO, without EXT | has to be 0 in mode 0 (p. 235) | `reserved-setting` |
| SMR | 1, SCKE | clock output | `unbuilt-mode` |
| ESCR | 3, SOPE | direct access to SOT | `unbuilt-mode` |
| ESCR | 1 and 0, CCO and SCES | continuous clock output and clock edge: have to be 0 in mode 0 (p. 235 and 254) | `reserved-setting` |
| ECCR | 7 and 2 | always to be 0 (p. 255 and 256) | `reserved-setting` |
| ECCR | 6, LBR | send a LIN break: has to be 0 in mode 0 (p. 255) | `reserved-setting` |
| RDR/TDR | all | a bit instruction, such as SETB (p. 251) | `reserved-setting` |

A break, a line that is low for longer than a byte, is received as a framing error with a zero.

These have no effect in mode 0, as on a chip:

- MS, SCDE and SSM in ECCR are fixed at 0 (p. 255 and 256).
- LBIE, LBL1 and LBL0 in ESCR, and AD in SCR, are kept. AD reads as 0, but as it was written in a bit
  instruction (p. 259). LBD reads as 1 in a bit instruction (p. 252).

What a program shouldn't do in the middle of a byte, such as changing the rate, does something
plain here and counts as [assumption 38](assumptions.md).
