# Clocks, time-base timer and watchdog

What a program can do with the clocks of the chip, what it leads to, and what the emulator needs
to be told. Pages are of MN702-00009.

## What the machine is told

| `Machine(...)` | Default | Meaning |
|---|---|---|
| `main_cr_hz` | 4,000,000 | the main CR clock with the trim that the factory gave the chip |
| `sub_cr_hz` | 100,000 | the sub-CR clock. It may be 50,000 to 150,000 on a chip (p. 100) |
| `crystal_hz` | none | a crystal on the main clock's pins |
| `factory_trim` | (0x10, 0x14, 0x10) | that trim: CRTDA, CRTH and CRTL |
| `coarse_step_hz`, `fine_step_hz` | 260,000 and 17,000 | what one step of CRTH and of CRTL takes off the main CR clock (p. 589) |

`Bench` takes them too. The report has them all.

## The machine clock

SYCC selects one of the clocks and a divider (p. 28):

| Mode | Source clock | SCS |
|---|---|---|
| main CR | the main CR clock | 110 |
| main CR PLL | that times 2, 2.5, 3 or 4, by PLLC | 111 |
| main | half the crystal's frequency | 010 |
| sub-CR | half the sub-CR clock | 100 |

After a reset it is the main CR clock divided by 16. A program for 16 MHz has to select the PLL,
times 4, and no divider.

- **The old clock runs on** until the new one is ready. SCM says which clock runs, and SCS only
  which was asked for. The PLL takes 4,096 of its own cycles, 0.256 ms at 16 MHz (p. 25).
- A ready bit goes up at the exact time at which the wait is over. The clock changes at the end of
  the instruction that was running ([assumption 17](assumptions.md)).
- The enable bits in SYCC2 and PLLC follow the mode by themselves, as on p. 29 and 35.
- Main clock mode without `crystal_hz` stops with `unbuilt-mode`.
- **A crystal needs its pins.** After a reset PF0 and PF1 are port pins, and a program has to clear
  bit 6 of SYSC to give them to the crystal (p. 606): `MOV A,#0x83`, `MOV 0x0FE8,A`. The wait
  for the main clock begins when that bit is 0 and MOSCE is 1, whichever comes last. Until then MRDY
  is 0 and the old clock runs on, for ever if need be. The report has
  [assumption 46](assumptions.md) if main clock mode or MOSCE was asked for with the bit still 1.
  While the crystal has no pins, the wait in WATR can still be changed.
- Setting that bit again while MOSCE is on stops the crystal, and MRDY goes to 0 and stays there:
  that is assumption 46 too. In main clock mode it would leave the chip without a clock, so there it
  stops with `unbuilt-mode`, from the moment at which that mode is selected.
- The subclock stops with `unbuilt-mode`. The codes of SCS that p. 28 forbids stop with
  `reserved-setting`. So does another multiplier while the PLL is on (p. 29), and another wait
  for the main clock while that is waited for (p. 31).

**Trim.** A reset copies the trim from FFBC and FFBD to CRTH and CRTL (p. 585). An image rarely has
these bytes, as they belong to the single chip. Without them the registers hold `factory_trim`, whose
usual value is about where the drawing on p. 590 has 4 MHz, and the clock has `main_cr_hz`. Another
trim moves it by its steps, whether it comes from flash ([assumption 57](assumptions.md)) or from a
program: a higher value makes it slower, a lower one faster. A trim that would leave less than
100 kHz, and a program's change of CRTDA, stop with `unbuilt-mode`. A program that has erased the
trim stops with `trim-lost` at the next reset; [flash.md](flash.md#what-a-reset-takes-from-flash) has more.

## The time-base timer

It counts cycles of the source clock, whatever the divider is. The codes for the interval aren't in
order, and the last column of the table on p. 97 is for 8 MHz: at 16 MHz each time is half of
that. The flag goes up whether or not the interrupt is enabled. Writing TCLR starts the count anew.
In sub-CR clock mode the timer stands still at its start (p. 92).

## The watchdog

A counter with one bit counts the edges of a slow clock that nothing but a clear of that clock can
move. The first edge after the program has cleared the counter sets it, the second resets the
chip. So the reset comes one to two periods after the last clear, and only the shorter time is
safe (p. 104):

| WDTC, CS and CSP | One period | Shortest to longest |
|---|---|---|
| 000 | 2^20 cycles of the source clock | 262 to 524 ms at 4 MHz, 65.5 to 131 ms at 16 MHz |
| 010 | 2^19 cycles of the source clock | half of that |
| xx1 | 2^16 cycles of the sub-CR clock | 655 ms to 1.31 s at 100 kHz; 437 ms to 2.62 s over all chips |

The times in the table are for exactly these frequencies. A chip's clock can be faster: the PLL
at 4 times goes up to 16.32 MHz from 0 to 70 °C, and up to 16.8 MHz from -40 to 85 °C (002-04627
p. 67). The shortest time is then 64.3 or 62.4 ms. **Plan by the fastest clock:** at times 4, a
program should feed the watchdog within 62 ms with 000 and within 31 ms with 010, and within 436 ms
on the sub-CR clock. Give the bench `main_cr_hz=4_200_000` or `sub_cr_hz=150_000` to try that.

- The first write of 5 to the low four bits starts it, each later one clears it. With any other
  value there, a write selects the clock as long as no watchdog runs, and does nothing once one
  does (p. 105-109). The clock in the write that starts it is the one that counts. P. 108 can also
  be read as saying that only the very first write after a reset can start it; the steps on p. 105,
  which select the clock before that, speak against it.
- Clearing the time-base timer clears a watchdog that counts from it, and the clock too, so the
  reset then comes two whole periods later (p. 98). One on the sub-CR clock isn't touched.
- While the processor sleeps it is cleared and stands still, unless the hardware started it with
  another ID than A597 (p. 103).
- 100 and 110 are for the watch prescaler, and stop with `unbuilt-mode`. Selecting another clock
  once it runs, and SETB or CLRB on WDTC, stop with `reserved-setting` (p. 107-109).

**By hardware.** The bytes at FFBE and FFBF decide at each reset (p. 588): A5 96 leaves the watchdog
to the program, anything else starts one on the sub-CR clock at once. **An image with neither
byte gets none here**, though the FF FF of erased flash would start one on a chip. Once the program
has erased these bytes itself, FF FF starts it here too. The report says which it is.

A reset by the watchdog, or by the program through STBC, ends the run with the reason `reset`
([time.md](time.md#resets)). RSRR has its cause, until it is read or written.
After a power-on, EXTS and WDTR are undefined on a chip (p. 68), and the seed sets them here. So
WDTR may be 1 then without any reset by a watchdog.

Such a reset also pulls PF2 low for a while, if SYSC has the [reset output](blocks.md#pins) on.

## Sleep

Writing SLP in STBC puts the processor to sleep; [time.md](time.md#sleep) has the rules. A reset
selects deep standby, where flash sleeps as well. Waking then takes at most 150 µs and a few cycles
more (p. 46), and the emulator takes just that ([assumption 24](assumptions.md)). With DSTBYX set in
STBC2, or in RAM, the program goes on at once. A reset out of a sleep takes no longer here than
any other, though p. 48 has it wait for flash too. A sleep during a change of the clock mode stops
with `reserved-setting` (p. 33). Stop, time-base timer and watch mode stop with `unbuilt-mode`.
