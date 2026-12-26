# What is modelled of the chip

Machines are made by name: `mb95f636k`, also known here as `xt95f636k`, and its
siblings `mb95f632h`, `mb95f633h`, `mb95f634h`, `mb95f636h`, `mb95f632k`,
`mb95f633k` and `mb95f634k`. **The siblings are untested**: they are the same model
with other memory sizes, and the ones ending in `h` have a reset pin instead of PF2.

**Built** registers behave as documented. At one that **stops**:

- reading gives its reset value and is counted as `unbuilt-read`, as long as the
  documents define the whole value and the program hasn't changed the register;
- writing its reset value is allowed under the same conditions;
- anything else ends the run with the reason `unbuilt`.

`Machine.log_register` allows all writes to such a register and records them, and
can say what reads give. The register still does nothing.

Names, addresses and reset values are from 002-04627 p. 24-29. The page in the table
is where MN702-00009 starts to describe the registers.

| Block | State | Registers | Page |
|---|---|---|---|
| Ports, data | **built** | PDR0, PDR1, PDR6, PDRF, PDRG | 84 |
| Ports, direction | **built** | DDR0, DDR1, DDR6, DDRF, DDRG | 84 |
| Ports, pull-ups and analogue inputs | **built**: AIDRL switches the digital inputs; the A/D converter isn't modelled | PUL0, PUL1, PUL6, PULG, AIDRL | 82 |
| Bank pointers at 0078 | **built** | no name | 6 |
| System configuration | **built** for the pins of ports F and G and the reset output (see [Pins](#pins)); bits 3 and 2 choose pins for functions that aren't modelled | SYSC | 606 |
| Clocks and standby | **built**, but for the subclock and for stop, time-base timer and watch mode, which stop with `unbuilt-mode`; [clocks.md](clocks.md) | WATR, PLLC, SYCC, STBC, SYCC2, STBC2 | 28 |
| Reset source | **built** | RSRR | 67 |
| Interrupt levels | **built** | ILR0, ILR1, ILR2, ILR3, ILR4, ILR5 | 73 |
| Time-base timer | **built** | TBTC | 96 |
| Watchdog | **built**, by software and by hardware; the watch prescaler as its clock stops with `unbuilt-mode` | WDTC | 107 |
| Watch prescaler | stops | WPCR | 120 |
| Wild registers | stops | WREN, WROR, WRARH0, WRARL0, WRDR0, WRARH1, WRARL1, WRDR1, WRARH2, WRARL2, WRDR2 | 129 |
| 8/16-bit composite timers | **built** as interval timers; PWM, PWC, input capture, the external clock and the LIN-UART's signal stop with `unbuilt-mode`; [composite-timer.md](composite-timer.md) | T01CR1, T00CR1, T11CR1, T10CR1, T01CR0, T00CR0, T01DR, T00DR, TMCR0, T11CR0, T10CR0, T11DR, T10DR, TMCR1 | 160 |
| External interrupts | stops | EIC00, EIC10, EIC20, EIC30, EIC01 | 184 |
| Interrupt pin selection | stops | WICR | 193 |
| LIN-UART | **built** for operating mode 0; the other modes, the external clock, the clock output and direct access to SOT stop with `unbuilt-mode`: [lin-uart.md](lin-uart.md) | SCR, SMR, SSR, RDR/TDR, ESCR, ECCR, BGR1, BGR0 | 244 |
| A/D converter | stops | ADC1, ADC2, ADDH, ADDL | 273 |
| Low-voltage detection | stops | LVDR | 287 |
| Clock supervisor | stops | CMCR, CMDR | 299 |
| 8/16-bit PPG | stops | PC01, PC00, PC11, PC10, PC21, PC20, PPS01, PPS00, PDS01, PDS00, PPS11, PPS10, PDS11, PDS10, PPGS, REVC, PPS21, PPS20, PDS21, PDS20 | 321 |
| 16-bit PPG | stops | PCNTH1, PCNTL1, PDCRH1, PDCRL1, PCSRH1, PCSRL1, PDUTH1, PDUTL1 | 345 |
| 16-bit reload timer | stops | TMCSRH1, TMCSRL1, TMRH1/TMRLRH1, TMRL1/TMRLRL1 | 370 |
| Multi-pulse generator | stops | OPCUR, OPCLR, IPCUR, IPCLR, NCCR, TCSR, OPDBRH0, OPDBRL0, OPDBRH1, OPDBRL1, OPDBRH2, OPDBRL2, OPDBRH3, OPDBRL3, OPDBRH4, OPDBRL4, OPDBRH5, OPDBRL5, OPDBRH6, OPDBRL6, OPDBRH7, OPDBRL7, OPDBRH8, OPDBRL8, OPDBRH9, OPDBRL9, OPDBRHA, OPDBRLA, OPDBRHB, OPDBRLB, OPDUR, OPDLR, CPCUR, CPCLR, TMBUR, TMBLR | 427 |
| UART/SIO | **built** in asynchronous mode; clocked mode (MD) and the clock output (SCKE) stop with `unbuilt-mode`, the external clock (CKS) with `reserved-setting`; [uart-sio.md](uart-sio.md) | SMC10, SMC20, SSR0, TDR0, RDR0 | 477 |
| UART/SIO baud rate | **built** | PSSR0, BRSR0 | 490 |
| I2C | stops | IBCR00, IBCR10, IBSR0, IDDR0, IAAR0, ICCR0 | 514 |
| Flash control | **built**, but for a pause in an erase, which stops with `unbuilt`; [flash.md](flash.md) | FSR2, FSR, SWRE0, FSR3, FSR4 | 563 |
| Stored settings | **built**, but for a change of CRTDA by the program, which stops with `unbuilt-mode` | CRTH, CRTL, CRTDA, WDTH, WDTL | 585 |
| Comparator | stops | CMR0C | 601 |

Also missing:

- **interrupts from peripherals**: only the time-base timer, the composite timers, the LIN-UART,
  the UART/SIO and the flash raise requests yet;
- **the reset pin**: the board can drive PF2, but that doesn't reset the chip. Use
  `Machine.reset("pin")`;
- **stop and watch mode**, and with them what pins do in these.

An address in the I/O areas without a register stops with `no-memory`, whether it is
read or written: 002-04627 p. 30 forbids writing it and leaves the value read open.

## Pins

A port pin is driven to its data bit while its direction bit is 1, and released otherwise. P12,
P60, P61 and PF2 are open drain (002-04627 p. 9-11): with data 1 they are released as well. A
reset releases all pins and switches their pull-ups off (MN702-00009 p. 62 and 85), except that it
can hold PF2 low for a while: see below. [`board.md`](board.md) has the rest: what the board does,
the level that comes of both, and what a program reads.

SYSC decides about five pins (p. 606 and 607). PF0 and PF1 are port pins while its bit 6 is 1,
as after a reset, and PG1 and PG2 while bit 7 is. PF2 is the reset pin until a program clears
bit 0, and on the members with `h` always. The manual wants bit 2 of PDRF at 1 before that change.
Without it the change is made too, and counts as [assumption 29](assumptions.md). A write of SYSC
with a 1 in bit 5 or 4 stops with `reserved-setting`.

**PF0 and PF1 are where a crystal is connected.** So a program that uses `crystal_hz` has to clear
bit 6 as well as set MOSCE or select main clock mode; [clocks.md](clocks.md#the-machine-clock) has what happens
if it doesn't. While bit 6 is 0, PDRF and DDRF take what is written and keep it, and it reaches the
pins once they belong to the port again. A plain read of their two bits in PDRF gives the pin while
the direction is 0, and as the oscillator has switched that input off (002-04627 p. 12) it gives 0
([assumption 26](assumptions.md)). It is the same with PG1, PG2 and bit 7. A crystal there isn't
modelled, as the subclock isn't: whatever bit 7 is, asking for it stops with `unbuilt-mode`.

**The reset output.** While bit 1 of SYSC is 1 and PF2 is the reset pin, the chip holds PF2 low
during each reset but one that comes from this pin (p. 63 and 607). A power-on sets the bits for
that and pulls the pin low as well. The other resets leave these bits as the program had them.

- It begins when the reset releases the other pins, at the end of the instruction. It ends with the
  waits for the clocks, 256 µs later, or 576 µs after a power-on or if the sub-CR clock was off,
  and then the chip lets go of the pin. How long it lasts isn't clear in the manual: that is
  [assumption 45](assumptions.md).
- It is a change like others: `output` and `level` have it, recorded pins, watched ones and devices
  get both edges. After a run that ended with `reset` it is over.
- A board that drives PF2 high meanwhile is a short, and the next run or access ends with
  `pin-conflict`. A resistor to the supply is what belongs there.
- The new machine that `Machine(...)` gives has its power-on behind it, before anything could be
  connected.

Port register bits that have no pin keep what is written to them
([assumption 27](assumptions.md)).
