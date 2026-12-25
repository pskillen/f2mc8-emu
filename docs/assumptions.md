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
- **Choice:** at the end of the instruction that writes it, or of the wait that belongs to
  the change.
- **Why:** it is the simplest rule.
- **Marked when:** a program changes a clock. No clock register is modelled yet, so nothing
  marks it.
- **Chip test:** change the divider while a timer drives a pin, and measure the pulses.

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
  (MN702-00009 p. 63 and 64). It isn't part of `cycles`, but [time](time.md) has it. Page 44
  there says that every reset waits for both oscillators, p. 63 that one other than a
  power-on waits for the sub-CR clock only if that was off. Page 63 is used.
