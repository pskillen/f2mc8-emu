# Instruction test cases

[`tests/cases/`](../tests/cases/README.md) holds about a thousand cases that say
what the documents say the processor does in one step. They are data, and any
F2MC-8FX emulator can use them.

The cases and the emulator were written separately from the same documents, without
sight of each other, by AI models of the same family. That makes it less likely that
both misread a page in the same way, but it is still possible.

This page defines the format. It doesn't say what an instruction does.

| Short name | Document |
|---|---|
| `PM` | 002-07004 Rev. \*B, F2MC-8FX Programming Specifications |
| `HM` | MN702-00009-2v0-E, MB95630H Series Hardware Manual |
| `DS` | 002-04627 Rev. \*D, MB95630H Series datasheet |

Page numbers are the ones printed on the pages, not the ones a PDF viewer shows.

## Files

| File in `tests/cases/` | Holds |
|---|---|
| `op-0.json` to `op-f.json` | instruction cases, by the first hex digit of the opcode |
| `interrupt.json` | steps with interrupt requests present |
| `reset.json` | resets |
| `open-points.json` | what the documents leave open, contradict or misprint |
| `tools/rules.py` | a rule for each instruction, with the pages it was read from |
| `tools/points.py` | the text of the open points |
| `tools/make_cases.py` | chooses starting values and writes all the JSON files |
| `tools/check_cases.py` | checks the format, by the rules at the end of this page |

The JSON files are generated: change the tools, not the files.

## Running them

`make check` checks the format, checks that the generator still gives exactly these
files, and runs every case on the emulator. A failure names the case, the item, and
the expected and actual values. To run one case:

```sh
python3 - <<'EOF'
import json
from f2mc8emu.testing import Cpu, run_case

cases = json.load(open("tests/cases/op-2.json"))["cases"]
case = next(case for case in cases if case["id"] == "op-24-001")
print(run_case(Cpu(), case))  # [] means no difference
EOF
```

If the emulator and a case differ, the pages in the case's `src` decide. If the
emulator is wrong, fix the emulator. If the case is wrong, fix its rule in
`tools/rules.py` and name the page. If the pages don't settle it, add an open point.
A case is never changed just because the emulator disagrees with it.

## Numbers

| What | Written as | Example |
|---|---|---|
| a 16-bit register or an address | string, 4 lower-case hex digits | `"0a3f"` |
| one byte | string, 2 lower-case hex digits | `"7e"` |
| several bytes | one string, single spaces between, lowest address first | `"7e 01 ff"` |
| RP, DP, IL, flags, cycles, request numbers, levels, pages | JSON integer | `12` |

`null` means "no claim" and is allowed only where this page says so. There are no
fractions and no booleans.

## One case is one step

| `kind` | The step was |
|---|---|
| `"instruction"` | one whole instruction, the one at PC |
| `"interrupt"` | one whole interrupt entry, up to the point where the routine's first instruction is about to run. No instruction runs in this step |
| `"reset"` | one whole reset sequence, up to the point where the first instruction is about to run |
| `"undefined"` | none: the documents define no instruction for the opcode at PC |

**Before the step.** Each case stands alone. Its starting state is taken to have
been there since well before the previous instruction. An answer that depends on the
previous instruction can't be a case; it is listed as an open point.

**Memory.** There are no peripherals: all 64 KB are plain bytes. The exception is
0078, where RP and DP appear as a byte. `start.mem` never lists it, because its
content follows from `rp` and `dp`. An access to it appears in `bus` like any other,
and what it does to RP and DP is stated in `expect.regs`.

Interrupt levels come from `irq` only, never from memory.

## A case

The instruction in this example is invented (`zz` is no opcode) and its results are
nonsense. It shows the form only.

```json
{
  "id": "op-zz-001",
  "do": "step",
  "title": "placeholder instruction, both halves of A different",
  "src": [{"doc": "PM", "page": 1}],
  "start": {
    "regs": {"a": "12c4", "t": "8f31", "ix": "0300", "ep": "0310", "sp": "0400", "pc": "9000",
             "rp": 3, "dp": 5, "h": 1, "i": 0, "il": 2, "n": 1, "z": 0, "v": 1, "c": 0},
    "code": "zz 5a",
    "mem": {"0320": "6d", "0330": "91 92"}
  },
  "expect": {
    "kind": "instruction",
    "regs": {"pc": "9777", "ep": "c412", "v": 0},
    "bus": [["r", "0320", "6d", 1], ["w", "0331", "4b", 0]],
    "cycles": 99
  },
  "open": []
}
```

| Field | Meaning |
|---|---|
| `id` | unique: `op-<opcode>-<nnn>`, `interrupt-<nnn>` or `reset-<nnn>` |
| `do` | `"step"`: the processor does its next step. `"reset"`: a reset is applied |
| `title` | what the case shows |
| `src` | the pages it rests on, at least one |
| `start.regs` | all fifteen registers and fields. PS is given only through its fields |
| `start.code` | the bytes at PC: one whole instruction, or one byte in an `undefined` case. Absent for a reset |
| `start.mem` | other bytes, `{address: bytes}`. Runs don't overlap each other or `code` |
| `start.irq` | the interrupt requests, see below. Absent if there are none |
| `expect.kind` | from the table above |
| `expect.request` | the request that was taken, only when `kind` is `"interrupt"` |
| `expect.regs` | registers and fields after the step |
| `expect.bus` | the data accesses |
| `expect.cycles` | the cycle count |
| `open` | what isn't checked, and why. `[]` if everything is |

In an `undefined` case, `expect` holds `kind` alone, and nothing else is compared:
not the registers, not memory.

### Registers and flags

`expect.regs` always gives `pc`, unless that is open. For the others, **leaving one
out is a claim that it ends as it started**, and that is checked too. An item that
the documents don't settle is in `open` instead, never in both places.

### Data accesses

`expect.bus` lists every data access in order, one entry per byte:
`[kind, address, value, rmw]`.

- `kind` is `"r"` or `"w"`.
- `value` is the byte. It is `null` only in a `"w"` whose value is open.
- `rmw` is the read-modify-write mark of that access's own row in the bus operation
  list (PM appendix B), 0 or 1. It belongs to the row, not to the whole instruction.

Cycles without a valid access and reads of code are left out. That includes the bytes
of following instructions and of a branch destination. Vectors, saved registers and
the mode byte count as data.

Memory afterwards is the starting memory with the writes applied in order. **No other
byte may change**, and all 64 KB are compared except the byte at 0078, which is
checked through `bus`, `rp` and `dp`. Bytes that a case doesn't mention are
filled with values that differ from case to case, so a case mentions every byte that
its step reads.

### Cycles

`expect.cycles` is the number listed for the instruction, interrupt entry or reset,
for the outcome in this case. Possible extensions are never included.

### Interrupts

`irq` looks like this:

```json
"irq": {"requests": [3, 14], "levels": {"3": 2, "14": 1}}
```

- Requests have the numbers 0 to 23, from IRQ00 to IRQ23 (DS p. 56). The list is
  ascending. They stay present during the step.
- `levels` gives the level, 0 to 3, of each request in the list and of no other.
- `code` still holds a whole, defined instruction. If no request is taken, `kind` is
  `"instruction"`, and the rest describes that instruction.

### Resets

A reset case has neither `code` nor `irq`. It isn't a power-on: memory holds what
`start` says.

## Open points

An entry of `open-points.json`:

```json
{"id": "P003", "why": "conflict", "question": "How many cycles does CMPW A take?",
 "readings": ["1", "2"], "used": null, "src": [{"doc": "PM", "page": 97}, {"doc": "PM", "page": 231}]}
```

| `why` | Meaning | `readings` | `used` |
|---|---|---|---|
| `"silent"` | the documents don't say, or not enough | `[]`, or the possible readings | `null` |
| `"undefined"` | a document says that the result can't be relied on | `[]` | `null` |
| `"conflict"` | two places differ and nothing shows which is right | two or more | `null` |
| `"misprint"` | two places differ and other pages show which one is a slip | two or more | the reading used |

These numbers are separate from those in [`assumptions.md`](assumptions.md), which
says what the emulator does about the points it meets.

A case names its open items like this:

```json
"open": [{"item": "h", "point": "P002"}, {"item": "cycles", "point": "P003", "choices": [1, 2]}]
```

| `item` | Not checked | In `expect` |
|---|---|---|
| a register or field | its value | left out of `regs` |
| `mem:<address>` | the value stored there | its `bus` entry has `null` |
| `cycles` | the count | `null` |
| `order` | the order of the accesses, though not which ones happen | the likeliest order |
| `rmw` | the marks of all accesses | all 0 |
| `bus` | the accesses. Memory afterwards is still checked | the likeliest list |

`choices` goes with a `conflict`: the result must be one of them. A `misprint` isn't
used in `open`, because the case states the reading used and is checked. Points that
no single step can show have no case.

## Rules of the checker

`python3 tests/cases/tools/check_cases.py [folder]` prints a line for each problem,
`file: case id: rule number: message`, then the number of cases and points. It exits
with 0 if there are no problems and with 1 otherwise. It checks form only and knows
nothing about instructions.

1. All the listed JSON files are there, and no other JSON files.
2. Each is `{"format": 1, "cases": [...]}`, or `"points"` for the open points. No
   object repeats a key.
3. Every field is one that this page names. Required ones are present, and types and
   digit counts are right.
4. An `id` is unique and fits its file, and its opcode is the first byte of `code`.
   `interrupt.json` holds exactly the cases with `irq`, `reset.json` exactly those
   with `do` `"reset"`.
5. `start.regs` has exactly the fifteen names, each within its range.
6. `code` is 1 to 3 bytes, 1 if `kind` is `"undefined"`, and doesn't pass ffff.
7. Runs in `mem` don't overlap each other or `code`, don't pass ffff and don't
   include 0078.
8. `kind` is `"reset"` exactly when `do` is, and `"interrupt"` only with `irq`.
   `request` is one of `requests`.
9. `requests` has at least one number, all from 0 to 23, ascending. `levels` has
   exactly those keys.
10. `expect.regs` has `pc` unless it is open. No item is both there and in `open`, or
    twice in `open`.
11. Replaying `bus` over the starting memory, each `"r"` finds its value at an address
    that the case gives or has written. 0078 is exempt, and so is a case whose `bus`
    or `order` is open.
12. A `"w"` with `null` has its `mem:` item in `open`, and the reverse. No `"w"` hits
    `code` or the three bytes after it.
13. `cycles` is a whole number above 0, or `null` exactly when it is open.
14. Each entry in `open` names a point that exists and isn't a misprint. `choices` is
    there exactly when the point is a conflict and the item isn't `bus`, `order` or
    `rmw`. It has two or more different values of the right type.
15. A point's `id` is `P` and three digits, unique. `why`, `readings` and `used` fit
    the table above. It names at least one page.
16. Pages are whole numbers above 0, and `doc` is `PM`, `HM` or `DS`.
17. An `undefined` case has `kind` alone in `expect` and `[]` in `open`.
18. Each of the 256 opcodes has a case in the `op-` files, and none is both defined
    and undefined.
