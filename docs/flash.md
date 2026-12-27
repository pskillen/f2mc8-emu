# Flash that a program writes

A program can program and erase its own flash, as a boot loader does or one that keeps settings.
This page is about what it may do, how long that takes, what stops a run, and what a reset or a
power cut leaves behind. Pages are of MN702-00009 unless another document is named. To cut the
power at many points by itself, see [`sweep.md`](sweep.md).

```python
from f2mc8emu.testing import Bench

def unlock():
    bench.write(0x1AAA, 0xAA)
    bench.write(0x1554, 0x55)

bench = Bench()
bench.machine.record_flash()
bench.write("FSR", 0x02)               # WRE: flash can be written,
bench.write("SWRE0", 0x03)             # and of its sectors SA0 and SA1

unlock()
bench.write(0x1AAA, 0xA0)
bench.write(0x1234, 0x5A)
bench.idle(ms=1)
print(f"{bench.read(0x1234):02x}")

unlock()
bench.write(0x1AAA, 0x80)
unlock()
bench.write(0x1000, 0x30)
bench.idle(ms=100)
bench.machine.power_cut(unknown="erased")
for event in bench.machine.log:
    print(event.what, *event.sectors or [f"{event.addr:04x}"])
```

```text
5a
programs 1234
programmed 1234
erases SA0
cut SA0
```

A program does the same with `MOV`. Its code has to be in RAM or in the other bank meanwhile.
[`examples/update.py`](../examples/update.py) has routines for it in assembly, and runs with the
[strict rules](#strict-rules) on.

## Sectors and banks

| Sector | Addresses | Bank | Bit of SWRE0 |
|---|---|---|---|
| SA0 | 1000-17FF | lower | 0 |
| SA1 | 1800-1FFF | lower | 1 |
| SA2 | from the beginning of the big area to FFFF, 8000 on an MB95F636K | upper | 2 |

- Only a whole sector can be erased. A command for the lower bank needs both of its bits in SWRE0
  (p. 570), and with the swap on, any command needs all three.
- A 0 written to a bit of SWRE0 keeps that sector closed until the next reset (p. 569).
- **The swap.** SSEN in FSR exchanges SA1 with the last 2 KB, F800-FFFF, so that a program can write
  new vectors before it erases the old ones (p. 567). Commands use the addresses that the program
  sees then ([assumption 55](assumptions.md)). A reset ends the swap before the vector is read.

## Commands

A command is a sequence of writes to flash (p. 539). The addresses AAA and 554 are in the bank that
the command is for.

| Command | |
|---|---|
| reset, F0 | works. It ends a sequence, and a write that hangs. During any other write or erase, the 35 µs below included, it is ignored: `flash-ignored` |
| program a byte | works, also by the bypass, which is shorter |
| erase sectors | works, for one or more, each named within 35 µs of the one before |
| erase the chip | works |
| pause an erase, and go on | stops with `unbuilt` |

**Enable first:** WRE in FSR, then the sector in SWRE0 (p. 579), then the command.

**After a job's flag is cleared, send F0 before the next command.** RDYIRQ, PGMEND, ERSEND and CEREND
say that a job has ended. Once a program writes 0 to one that was set, further programming and
erasing is disabled until a reset command (p. 563, 566, 572), so the next command is ignored:
`flash-ignored` ([assumption 54](assumptions.md)). A flag that was 0 already doesn't count.

**A byte written to FSR with bit 5 at 0 clears RDYIRQ:** `MOV FSR,#0x02` after a job does, and so does
`MOV FSR,#0x00`. `SETB FSR:1` and `CLRB FSR:1` change WRE and leave the flag alone. After such a `MOV`,
send F0. Or use `MOV FSR,#0x22` in place of `MOV FSR,#0x02`: a 1 written to bit 5 has no effect on the
flag (p. 566). The flag then stays 1 and can't say when the next job has ended, so wait for that with
DQ7, or with RDY, which goes to 0 only two machine clocks after the command (p. 566).

A byte can only lose ones. **Writing a 1 over a 0** never succeeds: after 272 µs the bits that could be
cleared are cleared, DQ5 goes up, and flash is busy until the program sends F0
([assumption 53](assumptions.md)).

When a job gives up, HANG in FSR3 and DQ5 go up, and two machine clocks later PGMTO, or ERSTO or
CERTO after an erase ([assumption 58](assumptions.md)), with their requests. Read the flag after you
have seen HANG, not in the same breath. F0 ends the job; it needs WRE, as every write to flash does.

## A write or an erase that fails

A loader needs a path for a chip that fails, and no good chip takes it. Ask for a failure:

```python
from f2mc8emu.testing import Bench

bench = Bench()
bench.write("FSR", 0x02)
bench.write("SWRE0", 0x07)
bench.machine.fail_flash("erase", 0x1000)    # the next erase that takes in the sector of 1000
for addr, value in (0x1AAA, 0xAA), (0x1554, 0x55), (0x1AAA, 0x80), (0x1AAA, 0xAA), (0x1554, 0x55):
    bench.write(addr, value)
bench.write(0x1000, 0x30)
bench.idle(ms=3000)
print(f"FSR3 {bench.read('FSR3'):02x}, FSR2 {bench.read('FSR2'):02x}")
bench.write(0x1000, 0xF0)
print(f"FSR3 {bench.read('FSR3'):02x}")
```

```text
FSR3 05, FSR2 01
FSR3 00
```

`fail_flash("program")` or `fail_flash("erase")` makes the next such command fail; an address picks
the byte, or a sector. It gives up after the slowest time, and the byte or all bytes of the sectors are
unknown then, as [after a power cut](#power-cuts-and-resets) ([assumption 60](assumptions.md)). One of
each kind can wait. It waits across resets, is part of a snapshot, and `fail_flash(None)` takes it back.

## While flash is busy

RDY in FSR goes to 0 two machine clocks after the command, and RDYIRQ goes up at the end. FSR2 to
FSR4 have the rest, and request 23 can tell the program.

A read of the bank that is busy gives status bits instead of its bytes (p. 541): DQ7 is the opposite of
the byte's until the end, and DQ6 changes with every read. The other bank reads as ever.

- **Code can't run from the busy bank.** An instruction, a vector or an operand from there stops the
  run with `flash-busy`. On a chip it would be some status bits.
- A program in the other bank can't trust DQ6, as its own instructions are reads of flash too
  (p. 545). It is 0 or 1 by chance then ([assumption 50](assumptions.md)). RDYIRQ is safe.
- A change of the clock mode and sleep are forbidden (p. 560), and stop with `reserved-setting`. So does a
  change of SSEN (p. 559).
- Clearing WRE stops with `unbuilt-mode`, as no page says what becomes of the job.

`Machine(flash_times=...)` selects the times, all from 002-04627 p. 89:

| | `"typical"` | `"slowest"` |
|---|---|---|
| a byte | 17 µs | 272 µs |
| a sector of 2 KB, already 00 | 0.3 s | 1.6 s |
| SA2, already 00 | 0.6 s | 3.1 s |

Before it erases a sector the chip writes 00 to each byte. That is taken to last as long as programming
as many bytes ([assumption 51](assumptions.md)): 35 ms or 557 ms more for 2 KB. `"seeded"` gives each job a time
between the two. Test with `"slowest"` too: a program that receives a byte every 521 µs and writes
each may work with one and lose bytes with the other.

## What stops a run

| Reason | When | Can be counted with `note` |
|---|---|---|
| `flash-command` | a write that is no command, one that goes on in the other bank, or one of two bytes at once | no |
| `flash-ignored` | a write that the chip ignores: WRE is 0, the sector isn't enabled, flash is busy, 01 at FFFC protects it, or a flag was cleared and no F0 came | yes |
| `flash-busy` | code from the busy bank | no |
| `flash-unknown` | a read of a byte that a reset has spoilt, or code there | it is, unless you call `stop_on("flash-unknown")` |
| `strict` | a [strict rule](#strict-rules), only if you ask for them | yes |

An erased byte is FF for a read. Code there stops with `fetch-unwritten`, as in an image without these
bytes. If an update leaves out bytes that are FF anyway, and the program runs one of them as part of an
instruction, say that it belongs to the program: check it with `ram.peek`, then
`machine.load({addr: b"\xff"})`. On a chip it is FF either way.

`Machine.record_flash()` puts a `FlashEvent` in the log for each beginning and end of a job. Its `what`
is `programs`, `programmed`, `gave up`, `erases`, `erased` or `cut`.

## Strict rules

A chip may refuse more than it surely does. `Machine(strict=True)`, or `Bench(strict=True)`, stops a
run at what the manual forbids or leaves doubtful, though the model would go on: the reason is
`strict`, and the text names the rule and the address. Turn it on in the tests of a loader.

| Rule | Stops | Page |
|---|---|---|
| `swre0-before-wre` | a write to SWRE0 with a 1 in it while WRE is 0 | 579 |
| `reset-not-enabled` | F0 to a bank whose sectors SWRE0 doesn't enable | 540 |
| `swre0-while-busy` | a write to SWRE0 that closes a sector while a job runs | none: no page says what becomes of the job |
| `broken-sequence` | more than 100 machine clocks, or an interrupt, between two writes of one command ([assumption 59](assumptions.md)) | 549 |
| `swap-with-interrupts` | a change of SSEN while a flash interrupt is enabled | 559 |
| `pllc-in-pll-mode` | a write to PLLC in the main CR PLL clock mode, also of the value that it has | 29 |

`strict` also takes names, `Machine(strict=["broken-sequence"])`, and `m.strict` can be set at any time,
so a test can switch a rule off around the one place that breaks it on purpose.
`m.note("strict")` counts in `m.notes` and goes on, for all rules. A snapshot holds the rules.

Not among them: WRE left at 1. P. 567 advises to clear it when there is nothing to write, against
accidents, but there is no moment at which a program is wrong to keep it. A test can look at the end:
`assert not bench.read("FSR") & 0x02`.

## Power cuts and resets

`Machine.power_cut()` takes the power away and gives it back, in an instant. `Machine.reset(cause)`
does it with any cause: `"power-on"`, `"low-voltage"`, `"pin"`, `"watchdog"` or `"software"`. The first
two lose the RAM. Both work at any time, also in the middle of an erase, and `run_to(time_ps)` gets
you there.

Each of them ends the job that flash was doing. The byte, or all bytes of the sectors, then hold
something that no document describes ([assumption 52](assumptions.md)). So choose what a read finds
there, with `Machine(unknown_flash=...)`, or for one reset with `unknown=`:

| | A read gives |
|---|---|
| `"old"` | what was there before |
| `"erased"` | FF |
| `"intended"` | what was to be written; FF after an erase |
| `"random"`, the usual one | something by chance, the same each time |
| `"changing"` | something else each time |

**A program is safe if it is with all five.** `"old"` and `"intended"` look right, so a loader that looks
only at the bytes may take a sector that was half erased for good. `"changing"` finds a checksum that
was right once and wouldn't be again. On a chip a byte can also be so weak that it reads well today
and not next month. No test here shows that, so erase a sector again after a cut, whatever it reads.

Erasing the sector makes its bytes known again. Programming such a byte doesn't.

## What a reset takes from flash

Every reset reads these bytes again (p. 585-588), and so an update can spoil them:

| Bytes | For | If the program has erased them |
|---|---|---|
| FFBB to FFBD | the trim of the main CR clock | the run stops with `trim-lost`, as nobody knows how fast the chip then is. `note("trim-lost")` runs on with the slowest trim |
| FFBE, FFBF | the watchdog | FF FF starts it, as anything but A5 96 does |
| FFFD | the mode | the run stops with `not-started` |
| FFFE, FFFF | the start of the program | it starts at FFFF, and stops there |

`Machine.started` is False if the last reset didn't get to a program.

An image that never had the trim or the watchdog bytes is another matter: these belong to the single
chip, and are rarely in a file. Such a chip gets `factory_trim`, 10, 14 and 10 hex for CRTDA, CRTH and
CRTL unless told otherwise, and no hardware watchdog. A program that erases SA2 has to keep the trim
and write it back: once it has erased SA2, the bytes are gone here as on a chip.

## What it can't show

- Whether a chip's flash is worn out, or how long it keeps its data.
- How the supply falls. A cut is instant here, while a real one passes through voltages at which the
  processor still runs and flash no longer writes well.
- When a chip's erase or write fails. `fail_flash` makes one fail when you say so.
- That a chip stays off for a while. `run_to` on whatever else is there does that.
