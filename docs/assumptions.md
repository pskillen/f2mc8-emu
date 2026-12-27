# Assumptions

The documents leave some points open. This page numbers them. Each entry says
what is open, what the emulator does, why, and which test on a real chip would
settle it. No such test has been run yet.

Page numbers without a document number are of 002-07004.

The core marks every step that relies on an entry. In C, `f2mc8_step` returns
the marks in `assumed`, and `f2mc8_assumed_count` gives the number of steps per
entry. In Python, `Machine.assumed` has these counts, and `f2mc8emu.testing.Cpu`
returns the marks of a step in `Step.assumed`. A run that marks nothing rests on
the documents alone, apart from entry 14. Numbers are never reused.

[The run report](report.md) names the entries that a run relied on by the numbers
and titles below, and says which of them a test should worry about.

## Flags

### 1. H after an instruction that isn't an addition or a subtraction

- **Open:** what H holds then. Page 27 promises it only for additions and
  subtractions, and the flag lists (p. 237-244) leave it out.
- **Choice:** it keeps its value.
- **Why:** nothing describes a change, and a program that adjusts a sum after
  storing something in between can only work this way. The examples of CLRI (p. 90) and
  SETI (p. 201) support it a little: H is 0 before and after. None starts with H = 1.
- **Marked when:** such an H is used: by DAA or DAS, or when an instruction reads or
  stacks PS. An interrupt entry stacks it too, but doesn't use it, and RETI brings it
  back with its doubt; only a program that reads the stacked byte itself uses it. (The
  core follows eight such bytes at a time, and marks further entries.) Two cases are free
  of doubt, because worked examples show them: DAA with H = 0 (p. 100 and 101) and DAS
  with H = 1 (p. 103). No example starts DAA with H = 1 or DAS with H = 0, so H is marked
  after those.
- **Chip test:** set H through MOVW PS,A, run one instruction of each kind, read
  PS back. Repeat with H clear.

### 2. H after a word operation, a comparison, or INC and DEC

- **Open:** whether these count as additions and subtractions for page 27, and
  for words, which bit the carry is taken from.
- **Choice:** ADDCW, SUBCW, CMP, CMPW, INC Ri and DEC Ri set H from the carry or
  borrow between bits 3 and 4 of the low byte. INCW and DECW keep it (entry 1).
- **Why:** the definition on page 27 names those two bits and no others. INCW and DECW
  leave V and C alone, also with A (p. 106 and 118), so they look like counting and not
  like sums, whereas INC Ri does change V (p. 116).
- **Against it:** for INCW A and DECW A this is a weak choice. Pages 118 and 106 call
  them a word addition and a word subtraction, and page 27 promises H for additions and
  subtractions. The [second model](accuracy.md#the-second-model) reads it that way and
  sets H. But INCW EP is called a word addition too, and changes none of N, Z, V and C
  (p. 120). The examples (p. 107 and 119) don't show H.
- **Matters to:** a program that runs DAA or DAS, or reads PS, after INCW A or DECW A
  with nothing in between that sets H. No other instruction uses H.
- **Marked when:** such an H is used, as in entry 1. After INCW and DECW the mark is
  that of entry 1, unless H already rested on this one.
- **Chip test:** run each with operands that carry out of bit 3 only, out of
  bit 11 only, and out of neither, and read PS. The same for INCW A and DECW A,
  with H set before and with H clear.

### 5. DAA where its table has no line

- **Open:** the result for combinations of AL, C and H that the table on page 100
  doesn't list. No sum of two decimal numbers produces them.
- **Choice:** the rule behind the listed lines is carried on: 06 is added if H is
  set or the low digit is above 9, 60 if C is set or AL is above 99, and C ends
  as 1 exactly when 60 was added.
- **Why:** it agrees with every line of the table.
- **Marked when:** DAA meets such a combination.
- **Chip test:** DAA over all 1,024 combinations of AL, C and H.

## Results

### 6. Division by zero

- **Open:** what A and T hold afterwards (p. 45 and 114), and whether it takes the
  usual 17 cycles.
- **Choice:** on a chip the run stops. If the caller asks for that, it is passed
  over: both keep their values, Z is set, and it takes 17 cycles. The bare processor
  passes it over from the start.
- **Why:** any value would do. Keeping the old ones is the easiest to recognise.
- **Marked when:** it happens and the run doesn't stop.
- **Chip test:** divide several values by zero, read A and T, and time it.

### 7. Opcode 44

- **Open:** what the processor does with it. The instruction map (p. 261) has an
  empty place there.
- **Choice:** the run stops. If the caller asks for that, it is passed over as one
  byte that takes one cycle and does nothing.
- **Why:** a program that gets there is almost certainly lost.
- **Marked when:** it is passed over.
- **Chip test:** run it between instructions that show registers, flags and
  elapsed time.

## Addresses

### 8. Addresses past either end of memory

- **Open:** what happens when an instruction's bytes, an operand's address, the
  second byte of a word or the stack pointer pass FFFF or 0000. The addressing
  modes (p. 40-42) don't say.
- **Choice:** addresses are taken modulo 10000 (hex).
- **Why:** every address register has 16 bits, and page 125 shows SP counting from
  FFFF to 0000.
- **Marked when:** a step does this. INCW and DECW alone don't count: there it is
  plain arithmetic.
- **Chip test:** load through IX = FFFF with offset 1, and compare with address 0000.

### 9. Stacking PS over its own mirror at 0078

- **Open:** an interrupt entry that stacks onto 0078, or a RETI that reads from it,
  changes or reads RP and DP halfway through (p. 26, 257 and 259).
- **Choice:** the entry saves the PS from before it started. RETI reads all four
  bytes before it changes PS.
- **Why:** the saved state is meant to be that of the interrupted program.
- **Marked when:** an address other than the last one stacked, or the first one
  read, is 0078.
- **Chip test:** enter an interrupt with SP at 0079 to 007B and look at the stack.
  The I/O registers next to 0078 make this awkward.

### 10. A direct word at the edge of a bank

- **Open:** where the second byte is when the operand is 7F or FF. Pages 228 and
  229 call it dir+1, which can mean the next operand value, mapped through DP, or
  the next address.
- **Choice:** the next address.
- **Why:** the bus list (p. 251-252) puts it in the address column in the same way
  as for the other addressing modes.
- **Marked when:** MOVW A,dir or MOVW dir,A has operand FF, or 7F while DP isn't 0.
- **Chip test:** MOVW A,7F with DP = 1 and different bytes at 0080 and 0100.

## Time and order

### 3. A request right after I, IL or its level changed

- **Open:** whether the change already counts when the processor decides whether to
  take a request at the end of that instruction. Requests are sampled in an
  instruction's last cycle (MN702-00009 p. 78, also p. 35 here), and SETI, CLRI
  and MOVW PS,A have only one. The same question comes with a write to the level
  registers ILR0 to ILR5.
- **Choice:** it counts at once.
- **Why:** no delay is mentioned anywhere.
- **Marked when:** the old I, IL and levels would have led to another decision than
  the new ones.
- **Chip test:** with a request waiting, run SETI followed by several INCW A, and
  look at A in the interrupt routine. The same for CLRI after SETI.

### 15. A new RP or DP in the very next instruction

- **Open:** whether an instruction already uses an RP or DP that the one before it
  wrote, through MOVW PS,A (p. 162) or address 0078 (p. 26 and 28). MN702-00009
  p. 5 and 6 don't say either.
- **Choice:** it does.
- **Why:** no delay is mentioned anywhere.
- **Marked when:** an instruction uses R0 to R7 right after RP changed, or a direct
  address from 80 up right after DP changed. RETI doesn't count: the interrupted
  program has to go on with its own PS (p. 37). An interrupt entry in between ends
  the doubt.
- **Chip test:** give R0 different values in two banks, change RP and load R0 in
  the next instruction. The same for DP, and with a NOP in between.

### 16. An event inside an instruction that uses its block

- **Open:** in which of its cycles an instruction reads or writes a register, compared
  with something that the block does by itself in the same instruction. The bus list
  (p. 245-259) gives an order, but no page says at which point of a cycle a block
  changes its registers.
- **Choice:** the instruction reads the block as it was before the instruction began, and
  writes at its end. An event before that end comes before the write, one at the very end
  after it: if the write takes that one back, it doesn't happen. SETB and CLRB change their
  bit in what the event has left.
- **Why:** an instruction either happens as a whole or not at all, which keeps a stopped
  machine whole, so all reads come first. In the bus list most of the cycles of a storing
  instruction come up to its write: that is the second of three for MOV dir,A (p. 247), and
  the last for MOV @EP,A (p. 248). So an event inside the instruction mostly comes before
  the write there too. The difference is one instruction.
- **Marked when:** an event falls into an instruction, up to its last cycle, that read or
  wrote a register of the same block. The same goes for a pin that changes there, if the
  block was listening to it or the instruction read a register that shows it.
- **Chip test:** read a timer's flag in a loop of known length while the timer runs, and
  compare how often each pass sees it first with what the cycles allow.

### 17. When a new clock setting takes effect

- **Open:** at which moment the machine clock changes after a write to a clock or trim
  register, and what becomes of the cycle that has begun. MN702-00009 p. 28-36 and 585 name
  the registers, but no moment.
- **Choice:** at the end of the instruction that writes it. If the new clock has to be waited
  for, at the end of the instruction in which the wait ends. A new cycle begins there. A new
  divider doesn't wait for a new clock: the old one gets it at once.
- **Why:** it is the simplest rule.
- **Marked when:** the machine clock or the source clock changes.
- **Chip test:** change the divider while a timer drives a pin, and measure the pulses.

### 18. Which oscillators a reset waits for

- **Open:** whether a reset other than a power-on waits for the sub-CR clock. MN702-00009
  p. 39, 44 and 47 say that every reset does. Page 63 and the drawing on p. 64 say that it
  does only if that clock wasn't ready.
- **Choice:** only if it wasn't ready.
- **Why:** p. 63 and 64 are about just this, and give the condition.
- **Marked when:** a reset doesn't wait for it.
- **Chip test:** set a pin, reset the chip by software, set the pin again at once, and
  measure the gap: about 0.26 ms, or 0.58 ms with both.

### 19. Where the sub-CR timer and the prescaler start

- **Open:** what the two counters hold when a reset ends: the one that divides the sub-CR
  clock for the watchdog, and the prescaler that divides the machine clock by 2 to 32
  (MN702-00009 p. 57-59). For the time-base timer p. 92 and 93 say it.
- **Choice:** both start from 0 at the end of the waits, like the time-base timer.
- **Why:** nothing says that they run through a reset.
- **Marked when:** a watchdog on the sub-CR clock starts, by software or by hardware, or
  a composite timer that counts one of the prescaler's outputs, or the UART/SIO's baud rate
  generator on one of them.
- **Chip test:** let a hardware watchdog reset the chip again and again without feeding it,
  and measure from reset to reset: always two whole periods, if this is right.

### 20. The time-base counter when its clock changes

- **Open:** whether the counter is cleared when its clock changes between the main CR clock,
  the PLL and the main clock. MN702-00009 p. 92 lists what clears it, and this isn't
  there; but p. 98 can be read as saying that each wait for an oscillator does.
- **Choice:** it keeps its count, and goes on at the new speed. A change to the sub-CR clock
  clears it, as p. 92 says.
- **Why:** the old clock runs on during such a wait (p. 39), so nothing stops the counter.
- **Marked when:** the source clock changes between these three.
- **Chip test:** change to the PLL at a known point of a long interval, and measure when the
  flag goes up.

### 21. Several oscillators to wait for

- **Open:** MN702-00009 p. 26 gives an order in which they are waited for, but not whether a
  wait that has begun is broken off for a more urgent one, nor what happens if the program
  selects another mode meanwhile. The wait for the main clock can be a cycle longer than its
  number, p. 31. The PLL's wait is given for 16 MHz only, p. 25.
- **Choice:** one is waited for at a time. A wait that has begun is finished, unless its
  oscillator is switched off; then comes the next in order. A mode that is selected during a
  wait replaces the one before, whose oscillator stays on. The main clock takes the least
  number. The PLL takes 4,096 of its own cycles at every rate.
- **Why:** there is one counter for all (p. 24), and nothing speaks of starting again.
- **Marked when:** more than one oscillator is waited for, another mode is selected during a
  wait, or the main clock is waited for. A wait for the PLL alone isn't marked, at any rate.
- **Chip test:** switch two on at once, and time their ready bits.

### 22. How much a trim step changes

- **Open:** MN702-00009 p. 589 gives a step of CRTH as 220 to 300 kHz and one of CRTL as 14 to
  20 kHz. The drawing on p. 590 isn't quite a straight line. Whether a reset by software
  loads the trim again is open as well: yes on p. 585, but p. 589 speaks of a hardware reset.
- **Choice:** each step takes off 260 kHz or 17 kHz, or what the machine was given as
  `coarse_step_hz` and `fine_step_hz`. `main_cr_hz` is the frequency with the trim from flash.
  Every reset loads that.
- **Why:** they are the middle of the ranges, and reach both ends of the drawing.
- **Marked when:** a program changes the trim, or a reset by software undoes that.
- **Chip test:** measure the machine clock on a pin for all values of both registers.

### 23. A watchdog whose sub-CR clock is switched off

- **Open:** what becomes of it. A program can switch the clock off (MN702-00009 p. 35), but only
  a reset is meant to stop a watchdog (p. 109).
- **Choice:** the watchdog stands still. When the clock is ready again, its timer and the
  watchdog start from 0.
- **Why:** without a clock nothing can count.
- **Marked when:** a program does that.
- **Chip test:** start the watchdog on that clock, switch the clock off, and wait 3 s.

### 24. How soon a sleep begins and ends

- **Open:** the processor runs on for four cycles after the write (MN702-00009 p. 42). Out of
  deep standby, which a reset selects, it takes up to 10 cycles of the source clock,
  150 µs and 6 cycles of the machine clock to wake (p. 36 and 46); no page has the least or
  the usual time. Nor is it said whether the clock that a watchdog counts goes on.
- **Choice:** the sleep begins at the end of the instruction. Waking takes the longest time
  that is given, none for a program in RAM or in normal standby. What a watchdog counts
  goes on, though the watchdog itself doesn't.
- **Why:** a program that has time enough here has it on a chip.
- **Marked when:** a program goes to sleep by STBC.
- **Chip test:** wake by a timer that also drives a pin, and measure until the program sets
  another.

### 30. How many counts a period of the composite timer has

- **Open:** whether a compare value of n makes periods of n or of n + 1 counts. The drawings
  for the interval timer (MN702-00009 p. 145-149) let the count drop to 00 as it reaches n,
  but don't show how long n itself lasts.
- **Choice:** n. The match comes with the edge that would make the count n, and with the same
  edge a continuous timer is back at 00. In free-run mode the match comes with that edge too,
  and a turn has 256 counts, or 65,536 in 16-bit operation.
- **Why:** the drawings for PWM have the numbers. On p. 151 a pulse with the value 80 is half of a
  cycle of 256 counts, which only a match at the beginning of 80 gives. On p. 153 the values 40
  and 80 make exactly 50 %, so the cycle has 80 counts. And a value of 00, which would then be a
  period without length, is the one that is forbidden (p. 146).
- **Marked when:** the count of an interval timer matches.
- **Chip test:** let a timer with the value 2 drive its pin, and compare that with one of 4.

### 31. The first period of the composite timer, and one with a clear in it

- **Open:** how long it is. The timer catches a clock that is running already, so there is an
  error of up to one count (MN702-00009 p. 59). Whether the first edge that it sees makes the
  count 00 or 01, p. 144 leaves open. And whether a timer that counts the time-base timer gets an
  edge when that is cleared: all its bits go to 1 (p. 92 and 97), and the one that is counted may
  have been 0.
- **Choice:** the count is 00 from the write that starts the timer, and the first edge makes it
  01. So the first period has n counts too, but the first of them is cut short, by up to its whole
  length. An edge at the very end of the instruction counts. A clear is no edge.
- **Why:** p. 150 says about PWM that the first pulse comes out short, by one count.
  About a clear p. 98 only says that it can change the cycles of what counts this clock.
- **Marked when:** a composite timer starts, or the time-base timer is cleared, also by a change to
  sub-CR clock mode, in the second half of a count of a composite timer that runs with it.
- **Chip test:** start a timer with a slow count clock and a small value at different phases of
  the prescaler, and measure from another pin's edge to its own first one.

### 32. Settings of a composite timer that runs or is just being started

- **Open:** what becomes of a write to IFE and C2 to C0 while STA is 1. MN702-00009 p. 160 and 161
  say that it does nothing to the operation, not whether the register takes it, for a
  read or for later. For F3 to F0 p. 162 has no such gap. And whether SO works if the same
  write that starts or stops the timer changes it: p. 163 wants it set before.
- **Choice:** T00CR0 and its like keep all their bits while STA is 1. So an interrupt that is
  enabled by IFE only after the start never comes. SO counts in the write that starts the timer,
  and is stored by the one that stops it.
- **Why:** IFE and C2 to C0 have the same sentence, and a clock that changed in mid-run would
  contradict it. A write that sets SO and STA together is the natural way to start.
- **Marked when:** a write would change IFE or C2 to C0 of a timer that runs, or changes SO of
  one that runs, or together with its start.
- **Chip test:** set IFE while a timer runs, read it back, and see whether the interrupt comes.

### 33. The upper composite timer in 16-bit operation

- **Open:** what some of its own bits do, while the lower timer controls both: F3 to F0 if they
  differ from the lower timer's, a 1 in STA, and OE. MN702-00009 p. 161-166 say it for the other
  bits.
- **Choice:** F3 to F0 do nothing. STA of the upper timer follows the lower one's, and a 1 written
  there starts nothing; a 0 stops both, as p. 163 says. OE gives the upper timer its pin, which
  shows TO1, and that stands still.
- **Why:** p. 163 has the lower timer's bit for starting, and p. 142 has only its pin for the
  output.
- **Marked when:** the timers start with different modes, or a write to the upper timer has STA at
  1 while they stand still, or OE at 1.
- **Chip test:** run both as one timer with each of these set, and look at both pins.

### 34. What the data registers of a composite timer take and give

- **Open:** whether a read gives the compare value or the count then. MN702-00009 p. 170 says that
  the count can be read, not when. And in 16-bit operation, what the lower register's write
  puts into the upper one if nothing was written there before (p. 172). And whether they take 00
  while the timer stands still: p. 146 forbids it while it counts, p. 144, 148 and 170 don't say
  when. All of them speak of the register, not of the two bytes of a 16-bit value.
- **Choice:** always the count, which is 00 while STA is 0. The upper one gets the byte that was
  last written to it, in 8-bit operation too. 00 is taken while STA is 0, and as one byte of a
  16-bit value also while it is 1; a start with 00 or 0000 stops with `reserved-setting`.
- **Why:** p. 163 says that stopping clears the count, and p. 170 has no exception. 00 is also what a
  reset leaves there, and it can do harm only once the timer runs. A 16-bit timer that couldn't
  have a byte of 00 would lack every value below 100 hex.
- **Marked when:** a data register is read while the timer stands still, or 00 is written to one,
  or in 16-bit operation the lower one is written, and the upper one wasn't since MOD was set.
- **Chip test:** write a data register, read it, start the timer, stop it, and read again.

### 4. A store into the next instruction

- **Open:** whether the new bytes run. The bus list (p. 245-259) shows up to two of
  the bytes after an instruction being read before it ends.
- **Choice:** the new bytes run.
- **Why:** it is the simplest rule, and the mark shows where a program depends on
  it.
- **Marked when:** an instruction other than a call writes to one of the two bytes
  after itself. For some instructions the second of them is still unread. MOV dir,#d8
  reads both only after its store (p. 253), so there the new bytes run without a doubt.
  The mark errs on the safe side.
- **Chip test:** code in RAM that overwrites the first and the second byte after
  the store.

### 11. One or two cycles for CMPW A and XCHW A,SP

- **Open:** pages 97 and 212 say two. The operation list (p. 230 and 231), the bus
  list (p. 245 and 249) and MN702-00009 (p. 622 and 623) say one.
- **Choice:** one.
- **Why:** three lists against one page each, and the bus list shows the cycles
  themselves.
- **Marked when:** either instruction runs.
- **Chip test:** time a long row of each.

### 12. A more urgent request right after an interrupt entry

- **Open:** whether it is taken before the first instruction of the routine.
  Sampling is described for instructions only (MN702-00009 p. 78).
- **Choice:** it is.
- **Why:** page 37 has more urgent requests interrupt a routine and names no
  exception for its start.
- **Marked when:** this happens.
- **Chip test:** raise a second request during the nine cycles of the entry and
  look at the return address on the stack.

### 13. A mode byte other than 00

- **Open:** what the processor does then. MN702-00009 p. 2 reserves all other
  values.
- **Choice:** the reset sequence is finished, but the program doesn't start. The
  run ends with the reason `not-started`.
- **Why:** an image with a wrong mode byte is a mistake worth reporting.
- **Marked when:** a reset reads such a byte.
- **Chip test:** program another value into a spare chip and see whether it runs.

### 14. How many cycles the known extras take

- **Open:** page 259 says that an instruction can take a cycle more because of the
  one before it, without saying which, and that accesses to the I/O area can take
  longer, without saying how much. It speaks of instructions only, so whether an
  interrupt entry or a reset can take longer is open too.
- **Choice:** there are two counts. `cycles` holds the listed cycles alone.
  `cycles_with_extras` adds one for every instruction and one for every data access
  to 0000-007F or 0F80-0FFF. An interrupt entry and a reset add none. The true
  figure can lie outside both.
- **Why:** it shows the size of the uncertainty.
- **Marked when:** never. Every `cycles_with_extras` rests on it, so its count
  stays 0.
- **Chip test:** time rows of pairs of instructions, and of accesses to RAM and to
  I/O, with a timer.

## Ports

### 25. A pin that a peripheral drives, read while its direction bit is 1

- **Open:** what a plain read of the port's data register shows. MN702-00009 p. 84 says that
  the output of a peripheral can be read there, without a word on the direction bit. In the
  drawings of the ports (002-04627 p. 34-54) a direction bit of 1 selects the stored data bit,
  whoever drives the pin.
- **Choice:** the stored bit. With the direction bit at 0 the read shows the pin.
- **Why:** then both documents can be right, as the direction bits are 0 after a reset and a
  peripheral's output doesn't need them. With the pin's level the drawings would be wrong.
- **Marked when:** the stored bit differs from the pin's level in such a read, or the pin has no
  level.
- **Chip test:** have a timer toggle its output with the direction bit at 1 and the data bit at
  0, and read the port in a loop.

### 26. The level of an input that is switched off

- **Open:** what a program and a peripheral see of a pin whose analogue input is on, with
  its bit in AIDRL at 0, or of an oscillator pin. MN702-00009 p. 85 only calls such an input
  disabled, and 002-04627 p. 60 blocked.
- **Choice:** both see a low level, whatever the pin does, even if it floats.
- **Why:** in the drawings (002-04627 p. 12 and 34-36) the switch is an AND gate between the pin
  and everything that reads it. For an input that stop mode blocks, p. 38 says outright that it is
  held low.
- **Marked when:** a program or a peripheral reads such a pin, or a peripheral waits for its
  edges, while the pin is high.
- **Chip test:** hold a pin of port 0 high after a reset and read the port.

### 27. Port register bits without a pin

- **Open:** what the bits read that have no pin or no pull-up behind them, such as bits 3 to 7
  of PDRF. 002-04627 p. 49, 52 and 54 only have a dash there.
- **Choice:** what was last written to them.
- **Why:** so a program finds what it wrote, as with the bits next to them.
- **Marked when:** a plain read shows a 1 in such a bit. A bit instruction writes back what it
  has read and depends on nothing.
- **Chip test:** write FF to each of these registers and read it.

### 28. Data 0 for the reset pin while it can't output a reset

- **Open:** whether the port drives PF2 low while the pin is the reset input, its
  direction bit is 1 and the reset output is off. MN702-00009 p. 607 has no port function there;
  the drawing in 002-04627 p. 52 doesn't show what would keep the port away.
- **Choice:** the port has no effect on the pin.
- **Why:** the chip would hold itself in reset otherwise.
- **Marked when:** a program makes that setting.
- **Chip test:** make it, and see whether the program goes on.

### 29. The reset pin changes its function while its data bit is 0

- **Open:** what happens when a program changes bit 0 of SYSC while bit 2 of PDRF is 0.
  MN702-00009 p. 607 asks for a 1 there first, and doesn't say what comes of a 0.
- **Choice:** the new function counts at once, as with a 1.
- **Why:** the page gives an order of work, not a value that is forbidden, and the drawing in
  002-04627 p. 52 has nothing that would hold the change back.
- **Marked when:** a program makes that change.
- **Chip test:** clear bit 0 of SYSC right after a reset, and read PDRF and SYSC then. Do the
  same with the direction bit at 1, which drives the pin low.

### 45. How long a reset holds the reset pin low

- **Open:** when the reset output on PF2 ends. MN702-00009 p. 63 has it last while the chip is
  being reset, which there is up to the end of the wait for the main CR clock, and p. 104 has it
  go on during such a wait. The drawing on p. 64 ends the reset before the main CR clock's
  wait. Page 33 has a software reset make a signal of 3 machine cycles. 002-04627 has no time.
- **Choice:** from the end of the instruction in which the reset comes, when all other pins are
  released, to the end of the waits. The 7 cycles in which the processor starts come after it.
- **Why:** two pages have it in words, and one drawing is against them.
- **Marked when:** it happens while PF2 is recorded or watched, or after the board has driven,
  pulled or wired that pin, or if it does so before the output ends. A change that comes later
  marks nothing, as no page has the output last longer than here.
- **Chip test:** measure the pulse on PF2 after a software reset and after a power-on.

### 46. A crystal without its pins

- **Open:** what the main clock does while PF0 and PF1 are port pins, as after every reset.
  MN702-00009 p. 606 has bit 6 of SYSC give them to the oscillator, and MOSCE in SYCC2 switch
  that on. Pages 28 and 35, on SYCC and SYCC2, don't mention SYSC.
- **Choice:** the crystal doesn't run. MRDY stays 0 and the old clock runs on. The wait begins
  when the program has done both, in either order.
- **Why:** the drawing in 002-04627 p. 12 has one signal for both: it lets the port have the
  pins, or the oscillator. MRDY is 0 while an oscillation has stopped, p. 34.
- **Marked when:** a program selects main clock mode or sets MOSCE while bit 6 is 1, or sets bit 6
  while MOSCE is 1.
- **Chip test:** set MOSCE with a crystal connected and SYSC untouched, and look at MRDY and at
  the crystal.

### 47. The reset output of a member whose pin can't be a port pin

- **Open:** whether RSTOE in SYSC still counts there while RSTEN is 0. MN702-00009 p. 607 has the
  reset input always on for the members with `h`, and the reset output off while the reset
  input is, for which it names RSTEN at 0.
- **Choice:** it counts: the reset output is on.
- **Why:** the input itself is what the output is said to depend on, and that one is on.
- **Marked when:** such a member is reset with that setting, as in 45.
- **Chip test:** write C2 to SYSC on a member with `h`, make a software reset and look at the pin.

## Serial ports

In 35 to 39, on the LIN-UART, v is the reload value: a bit takes v + 1 cycles.

### 35. Where the LIN-UART samples a bit

- **Open:** when the receiver takes its five samples of a bit (MN702-00009 p. 202), and how long
  it needs to notice a start bit. Page 215 has only that v must be at least 4 for them, and the
  drawing on p. 209 shows the flags going up in the middle of the stop bit. The one on p. 218 has
  the serial clock fall after 417 of 833 cycles; the third sample here comes after 416.
- **Choice:** the first cycle of the machine clock that begins after the falling edge begins the
  start bit. The samples are one cycle apart, and the third comes (v + 1) / 2 cycles, rounded
  down, after the beginning of the bit. The bit is known with the fifth. Only then does the
  receiver look for the next falling edge. With v below 4 it takes the middle sample alone. A
  level that changes at the very moment of a sample is too late for it, and a falling edge at the
  very moment at which a cycle begins is seen by the next one.
- **Why:** with v = 4 five samples a cycle apart just fill the bit, which explains that limit. A
  clocked circuit sees what was there before its clock, and for the start bit that is no other
  than for the bits after it.
- **Marked when:** the samples of a bit aren't all the same, or a byte is received or sent with v
  below 4, which p. 215 doesn't allow. The time at which a flag goes up rests on it too, by some
  cycles, and isn't marked.
- **Chip test:** feed a byte whose bit time is wrong by 4 to 7 percent, both ways, and find where
  reception fails. Do it at two rates, to tell a delay in cycles from one in parts of a bit.

### 36. The LIN-UART after the first stop bit

- **Open:** two things. Whether a low second stop bit is a framing error: MN702-00009 p. 226 has
  both detected, and the sentence on p. 244 is unclear. And when the next byte begins if the line
  stays low after a framing error: by the text on p. 260 right after the stop bit, but in the
  drawing on p. 261 the next error comes 11 bits after the first and not 10.
- **Choice:** with two stop bits both are checked, and RDRF goes up at the first. The bit after a
  low last stop bit is taken as a start bit if it is low, without a falling edge. A falling edge
  before its middle counts as well, and begins the bit anew.
- **Why:** that is what the sentences say.
- **Marked when:** the second stop bit is low, or a start bit is taken without a falling edge.
- **Chip test:** hold the line low, clear the error each time, and measure from interrupt to
  interrupt. Send with one stop bit to a receiver set to two.

### 37. When the LIN-UART begins a byte, and raises TDRE

- **Open:** how long after a write to TDR the start bit comes: MN702-00009 p. 225 says in the next
  cycle of the serial clock. And when TDRE goes up: as sending starts, by p. 211, 225 and 249, but
  in the drawing on p. 211 only when the start bit is over. By p. 225 it could also be right after
  the write, if the byte goes to the shift register then. And after UPCL the count is 0 for a
  moment (p. 220), which may take a cycle of its own.
- **Choice:** the start bit comes when the transmit counter is loaded next, so up to a bit after
  the write. If that is just at the end of the instruction, it comes at once. TDRE goes up with
  the start bit. UPCL loads the counter at once, as REST does; if not, the start bits after it
  would come a cycle later.
- **Why:** the counter runs all the time (p. 219), and the pages with the text agree with each
  other.
- **Marked when:** a byte begins to be sent.
- **Chip test:** set a pin with each write to TDR, and another one in the transmit interrupt, and
  compare both with SOT.

### 38. The LIN-UART disturbed in the middle of a byte

- **Open:** what happens to a byte that is being sent or received, or waits in TDR, when the
  program changes the format or the rate, restarts the counters, resets the LIN-UART, disables
  that direction, or writes TDR again, and what RDR shows if the length changes before the read.
  MN702-00009 p. 222, 245, 250 and 257 to 259 tell a program to wait until the byte is over.
- **Choice:** a byte keeps the format that it began with. Its next bit has the new rate, as p. 208
  has it for the next start bit. After a restart by REST the level that is out lasts a whole bit
  from there, and the receiver's next sample comes half a bit from there. A byte that is cut off
  by TXE, RXE or UPCL is lost without a flag, and SOT goes high at once. A byte that waits in TDR
  stays there while TXE is 0, a second one replaces it, and UPCL drops it. It waits with all eight
  bits, in the order that BDS and the length gave it at the write, and the format counts when it
  begins to be sent. A received byte keeps the bits that it came with, and a byte of seven bits
  has 0 as bit 7: with eight bits set before the read, RDR shows 0 there and not the parity bit.
- **Why:** p. 245 has both directions halt immediately. For the rest it is the simplest rule.
- **Marked when:** a program does one of these. A change of BDS or of the length also counts while
  a received byte hasn't been read, as p. 249 calls that byte invalid.
- **Chip test:** do each of them in the fourth bit of a byte, with SOT on an oscilloscope.

### 39. The LIN-UART's received data after an error

- **Open:** what RDR holds then. MN702-00009 p. 209, 225 and 250 call it invalid. After an overrun
  it could be the old byte or the new one.
- **Choice:** the bits that came last, also after an overrun: the old byte is gone.
- **Why:** p. 209 has the next data transferred before the old one is read.
- **Marked when:** a program reads RDR while PE, ORE or FRE is 1.
- **Chip test:** send two different bytes, then read once.

### 40. When the UART/SIO begins to send

- **Open:** how long after a write to TDR0 the start bit begins. MN702-00009 p. 469 gives one
  machine cycle until the byte is in the shift register. After that its two drawings show a short
  gap without a number, much shorter than a bit. Nor does a page say whether there is a gap
  between two bytes if the second one is waiting.
- **Choice:** the start bit begins with the next pulse of the baud rate clock, of which a bit has
  four, and is as long as any other bit. A waiting byte follows the last stop bit without a gap.
- **Why:** the baud rate clock is the only one that this part has. The start bit in the drawings has
  its full length, so its beginning can't be cut short by a counter that runs freely. For a
  waiting byte, p. 468 has the register free again at the very end of the last bit.
- **Marked when:** the UART/SIO begins a start bit.
- **Chip test:** write bytes at different phases of the baud rate clock while another pin shows the
  write, and measure up to the falling edge. Then keep the register full, and measure ten bytes.

### 41. Where the UART/SIO samples a bit

- **Open:** the exact places of the three samples whose majority makes a bit. MN702-00009 p. 467
  has them in a drawing, but no numbers. The third one lies on the pulse of another clock, DSCLK,
  which the drawing puts between two pulses of the baud rate clock.
- **Choice:** as in the drawing. The low sample that completes a start bit is the third pulse after
  the last high one; the first bit is sampled at the sixth pulse, halfway to the seventh, and at the
  seventh, and each later bit four pulses after the one before. A level that changes at the very
  moment of a pulse comes too late for it. The search for the next start bit begins inside the stop
  bit: its first and its last sample count, so that a high one there and three low ones are enough.
- **Why:** the drawing on p. 466 agrees: it has the error flags a little after the middle of the stop
  bit. A search that began later would lose bytes without a gap from a side that is 3 % fast, which
  p. 463 allows.
- **Marked when:** the three samples of a bit aren't the same, so that a chip which looks somewhat
  earlier or later could see another bit.
- **Chip test:** send bytes with one short pulse of the wrong level at different places of a bit, and
  see which of them change what is received.

### 42. Settings of the UART/SIO that change in the middle of a byte

- **Open:** what becomes of a byte that is being sent or received while the program writes SMC10,
  PSSR0 or BRSR0. MN702-00009 p. 465, 468 and 478 warn of unpredictable operation after a
  write to SMC10, and p. 491 wants the UART stopped before one to BRSR0.
- **Choice:** the byte ends in the format in which it began, which a receiver takes with the third low
  sample of the start bit. A new value in BRSR0 counts from the next
  pulse of the baud rate clock on. A write to PSSR0 with BRGE at 1 starts the generator anew, and
  one with BRGE at 0 stops it: the byte then waits, and goes on where it was.
- **Why:** some rule is needed, and with this one the mark tells more than a stop would: the byte
  can begin by itself just before the write.
- **Marked when:** a program makes such a write while a byte is on its way. For SMC10 it is from
  the moment on at which the byte leaves TDR0. A byte that comes in counts from the first low sample
  of its start bit. Before that sample the UART/SIO can't know of it.
- **Chip test:** none is worth it. A program shouldn't do this.

### 44. The first pulses of the UART/SIO's baud rate generator

- **Open:** what the generator does while BRGE is 1 and BRSR0 still holds 00 or 01, which are not
  for a UART (MN702-00009 p. 488 and 491). The order of work on p. 462 leads there: it sets the
  prescaler first. Also when a new value in BRSR0 takes effect while the generator runs.
- **Choice:** it counts 256 for 00, as in clocked mode (p. 470), and 1 for 01. A new value counts from
  the next pulse on. With RXE or TXE at 1 as well, 00 and 01 stop the run with `reserved-setting`.
- **Why:** the register is said to set the length of the counter's cycle, so a cycle that has begun
  keeps its length.
- **Marked when:** the generator starts with 00 or 01, or the value changes while it runs and no byte
  is on its way.
- **Chip test:** follow the order on p. 462, send a byte at once, and measure from the write
  of BRSR0 to the start bit: up to 256 counts, if this is right.

## Flash

Page numbers are those of MN702-00009 here.

### 50. The toggle bit, read by code that runs in flash

- **Open:** what DQ6 shows then. P. 545 warns that such code reads the flash all the time, and so
  toggles the bit as well, but not how often between two reads of its own.
- **Choice:** the bit is 0 or 1 by chance, from the seed.
- **Why:** a loop that waits for DQ6 to stand still can then end too soon, as it may on a chip.
- **Marked when:** a program reads a bank's status while PC is in flash.
- **Chip test:** from a routine in the other bank, store 100 reads of DQ6 in RAM and look at them.

### 51. How long erasing takes

- **Open:** 002-04627 p. 89 gives the time for a sector without the writing of 00 to all bytes that
  the chip does first. It has a time for a sector of 2 KB and one for 32 KB; smaller chips have
  an SA2 of another size. For erasing the whole chip it has none.
- **Choice:** each byte of the sector takes the time of programming one byte, and the time in the
  table is added. SA2 takes that of 32 KB on every chip. The whole chip takes as long as its
  three sectors one after the other.
- **Why:** the datasheet's note says that writing 00 comes on top. MN702-00009 p. 553 says of an
  erase of the whole chip that it clears all bytes first. That it does so for a sector too, and at the
  speed of single bytes, is inferred: no page gives a time for it.
- **Marked when:** an erase begins.
- **Chip test:** measure each sector with a timer, once full of 00 and once blank.

### 52. What a reset leaves in flash that is being written or erased

- **Open:** nearly everything. P. 551 and 554 only say that the data can't be relied on.
- **Choice:** the byte, or every byte of the sectors, is unknown. What a read gives is a setting:
  the old byte, FF, the byte that was meant, one by chance, or another at every read. No other byte
  is harmed.
- **Why:** no single answer would be right. The five are the extremes between which a chip can be, and
  a program that is safe with all of them doesn't depend on the answer. See
  [Power cuts](flash.md#power-cuts-and-resets).
- **Against it:** bytes nearby may suffer on a chip, and a byte can be so weak that it reads well now
  and not tomorrow. Nothing here shows that.
- **Marked when:** a reset or a power cut ends a write or an erase.
- **Chip test:** cut the supply at many points of an erase, and read the sector several times.

### 53. How a chip gives up on programming a 1 over a 0

- **Open:** p. 546, 551 and 574 say that DQ5 then becomes 1 and that the job hangs until a reset
  command. They don't say when, or what is in the byte afterwards. The tables on p. 542 and 545 let
  DQ6 toggle on, the notes on p. 551 don't.
- **Choice:** after 272 us, the slowest time for a byte. The bits that could be cleared are cleared.
  DQ6 toggles on.
- **Why:** a chip can't give up on a byte that may still succeed. For DQ6, there are two tables against
  one sentence.
- **Marked when:** it gives up.
- **Chip test:** write 0F over F0, measure until DQ5 is 1, and read the byte after F0.

### 54. A command to flash after a flag was cleared

- **Open:** p. 563, 566 and 572 say that clearing the flag of a job that has ended disables further
  programming and erasing until a reset command. No page shows it happen. The sample flow on p. 578
  ends with "disable programming" in WRE: written as a byte, `MOV FSR,#0x00`, that clears RDYIRQ too;
  written with `CLRB FSR:1` it clears nothing. Nor do the pages settle whether the flag of an earlier
  job, cleared while the next one runs, counts.
- **Choice:** the next command to program or erase is ignored: `flash-ignored`. F0 ends that.
  Version 0.2.0 took the command all the same.
- **What clears:** a 0 written to a flag that is 1. A byte written to FSR with bit 5 at 0 does that to
  RDYIRQ, also while the next job runs, which counts here too. SETB and CLRB on another bit of FSR don't,
  as they write the flags back as 1 (p. 566). Send F0 before the next command, or write the flag as 1,
  which has no effect (p. 563, 566); it then stays 1, and doesn't say when the next job has ended.
- **Why:** the pages say it plainly, and F0 costs a program nothing on a chip that doesn't mind.
- **Marked when:** such a command is met.
- **Chip test:** write a byte, clear PGMEND, write the next one without F0, and read both.

### 55. Addresses in commands while two sectors are swapped

- **Open:** whether the address in a command for a byte or a sector is the one that the program sees, or
  the one without the swap.
- **Choice:** the one that the program sees. A write to 1800 changes what a read of 1800 shows.
- **Why:** p. 567 describes the swap as one of addresses, and has no exception for commands.
- **Marked when:** a program writes a byte in one of the two swapped areas, or erases a sector there.
- **Chip test:** swap, write a byte at 1800, and read 1800 and F800 before and after swapping back.

### 56. What the protection byte does to a program's own commands

- **Open:** p. 561 forbids reads and writes "from any external pin". Whether a program on the chip can
  still write isn't said.
- **Choice:** with 01 in FFFC, a byte can't be programmed and a sector not be erased: the command
  is ignored. Erasing the whole chip works. Reads work.
- **Why:** it is the choice that hurts. A program that relies on writing to a protected chip is told.
- **Against it:** the words of the page allow the opposite as well.
- **Marked when:** such a command is ignored.
- **Chip test:** protect a chip that has a program to write a byte in SA0, run it, and read the byte.

### 57. A trim of the main CR clock other than the factory's

- **Open:** 002-04627 has only a typical step for the coarse and the fine trim, and nothing about how
  even they are.
- **Choice:** the clock is at its nominal rate with the factory's trim (`factory_trim`), and moves by
  one typical step for each step of an image's trim away from it. A temperature trim other than the
  factory's changes nothing.
- **Why:** nothing better is known.
- **Marked when:** a reset loads another trim than the factory's.
- **Chip test:** measure the main CR clock with several trims, from the pin of a timer.

### 58. When the flag of a failed job comes

- **Open:** MN702-00009 p. 574-576 draw PGMTO, ERSTO and CERTO rising after HANG, and give no time.
  Their drawings of jobs that succeed draw the end flags a little late in the same way.
- **Choice:** two machine clocks after HANG. DQ5 goes up with HANG.
- **Why:** a program that reads HANG and then at once the flag may miss it here, and may on a chip.
- **Marked when:** the flag goes up.
- **Chip test:** write 0F over F0, and store reads of FSR3 and FSR2 in RAM one right after the other.

### 59. How close the writes of a command have to be

- **Open:** MN702-00009 p. 549 says to write them continuously, and no page gives a time or says
  what a chip does otherwise.
- **Choice:** more than 100 machine clocks from one write of a command to the next, or an interrupt
  in between, counts. Only the strict rule `broken-sequence` acts on it; otherwise the command works.
- **Why:** a routine that writes one command right away needs far fewer, one that waits for
  something in between far more.
- **Marked when:** the rule acts.
- **Chip test:** write a byte with a delay of 1 s before the last write of the command.

### 60. What a job that was made to fail does and leaves

- **Open:** only the programming of a 1 over a 0 fails in a way that the pages describe (assumption
  53). Nothing says when a worn or faulty chip gives up, or what it leaves.
- **Choice:** `fail_flash` makes a job give up after the slowest time that 002-04627 p. 89 allows for
  it. The byte, or all bytes of the sectors, are unknown, as after a power cut (assumption 52).
- **Why:** a loader has to read and check, or erase again, whatever it finds there.
- **Marked when:** it gives up.
- **Chip test:** none without a chip that fails.

## Slips in the documents

These differ from other pages in a way that leaves no real doubt. They aren't
numbered or marked.

| Page | It says | Used |
|---|---|---|
| 16 | wrong vector addresses for interrupts 6 to 9 | FFEE, FFEC, FFEA and FFE8, as in 002-04627 p. 56 |
| 16 | interrupt requests 22 and 23 are left to CALLV #6 and #7, in that order | FFCE is the vector of request 22 and of CALLV #7, FFCC that of request 23 and of CALLV #6, p. 15. Peripherals use both requests, 002-04627 p. 56 |
| 20 | PUSHW A with A = 1234 stores 32 as the low byte | 34, as MOVW does in the drawing on p. 17 |
| 28 | Z depends on the highest bit | Z is set when the result is 0, as for each instruction |
| 33 | IL gets the new level before the interrupted instruction has ended | PS is stacked with the old IL, then IL is set, MN702-00009 p. 76 |
| 44, 149 | the drawings for MOVW A,PC leave PC where it was, on p. 149 since a correction (p. 222) | PC moves on, and A gets the next instruction's address: the text under the drawing on p. 44 says so, and MN702-00009 p. 617 |
| 64 | the example of BBS with bit 0 has opcode B0 | B8, p. 234 and 261 |
| 66 | the example of BC is at F802 | at E802, where its PC points |
| 77 | BP gives both outcomes for N = 1 | it branches when N is 0, p. 234 |
| 84 | the high byte of a CALLV vector is at the odd address | at the even one, p. 15 and 42 |
| 91-97, 190-194 | C is set by a carry in subtractions and comparisons | by a borrow, p. 239 and 241 |
| 114 | DIVU divides by AL | by the whole of A, p. 45 and MN702-00009 p. 618 |
| 116 | INC Ri adds to a word | to a byte, p. 117 |
| 130 | MOV @A,T stores a word | one byte, TL, p. 254 |
| 178 | PUSHW copies from memory to the register | from the register to memory, in the formula below it and on p. 256 |
| 194 | SUBCW leaves its result in AL | in the whole of A, p. 231 |
| 242 | C after DAA and DAS is the carry or borrow of the correction itself | C as in the tables on p. 100 and 103, where a C that was set stays set |
| 253 | CMP dir,#d8 has three rows for its four cycles | four cycles, p. 95 and 233 |
| MN702-00009 p. 7, 002-04627 p. 23 | direct bank 0 starts at 0090, so operands 80 to 8F with DP = 0 have no address | 0080 to 008F, p. 14 and 27 and MN702-00009 p. 613. The other pages leave these out because nothing can be there on this series: 002-04627 p. 20 prohibits access |
| MN702-00009 p. 10 | C comes from bit 7 | from bit 15 for words, p. 28 |
| MN702-00009 p. 79 | an interrupt entry leaves PS as it was | IL gets the level of the request, p. 76 there and p. 37 |
| MN702-00009 p. 624 | PUSHW stores, then changes SP | SP is lowered first, p. 178 and 256 |

Two more points need a second look at the pages, but are settled there:

- **Stack bytes over a vector.** When an interrupt entry or CALLV stacks bytes over
  the vector it uses, it goes to the old address: both bytes of the vector are read
  before anything is stacked (p. 255 and 259).
- **Length of a reset.** The 7 cycles (p. 258) are those of the reset sequence. The
  waiting time for the clocks comes before it and depends on the cause of the reset
  (MN702-00009 p. 63 and 64). It isn't part of `cycles`, but [time](time.md) has it, and
  assumption 18 is about it.
