# Instruction test cases

What the published documents say the processor does, one step per case. The format,
and how to run them, is in [`docs/test-cases.md`](../../docs/test-cases.md). `PM`,
`HM` and `DS` below are the short names of the documents, explained there.

The JSON files are written by a script:

```sh
python3 tests/cases/tools/make_cases.py    # writes the files again
python3 tests/cases/tools/check_cases.py   # checks their format
```

## Where the values come from

The author, an AI model, worked from the three documents only and hadn't seen this
emulator. Each rule in `tools/rules.py` was read from its own pages, which are named
beside it. A second AI model then checked the cases against the documents. Both are of the
same family as the one that wrote the emulator, so all three could misread a page in the
same way.

The rules are written once per instruction, so a misread page would be repeated in all
cases of that instruction.

## Least certain readings

- **H.** No instruction page mentions it. It is checked after byte ADDC and SUBC,
  where the documents show it. It is open after the other instructions that calculate
  or set flags (P001, P002, P040). After everything else it is claimed to be
  unchanged. For MULU and DIVU the documents say so: MULU changes no flag (PM p. 45,
  HM p. 617) and DIVU none but Z (HM p. 618). For the others, such as stores, stack
  instructions, jumps, CLRB and SETB, no page covers H. The emulator makes the same
  choice, as entry 1 of its [assumptions](../../docs/assumptions.md).
- **I on interrupt entry** is claimed to be unchanged. The described sequence replaces
  IL only (PM p. 33, HM p. 76).
- **V after DAA and DAS** is taken as the signed overflow of adding or subtracting the
  correction. C comes from the tables (P025).
- **Division by zero** is claimed to keep N, V and C and to take the listed 17 cycles.
  A and T are open (P006).
- **CMPW A and XCHW A,SP** take 1 cycle by some pages and 2 by others. Both are
  accepted (P003, P004).
- **Requests 22 and 23** share their vectors with CALLV #7 and #6. They are treated as
  ordinary requests (P041).

## Not covered

These have no case, because the documents don't settle them:

- direct operands 80 to 8f with DP 0 (P012), and direct words at operand ff, or 7f
  with DP not 0 (P013, P014);
- anything that depends on the previous instruction (P007 to P010, P019);
- addresses that pass ffff or 0000 (P015), a store into the running instruction or
  just behind it (P016), and a stack that overlaps other bytes of the step (P017,
  P018).

INCW SP from ffff has no case either: the documents answer it only in a worked example
(PM p. 125), and worked examples aren't reused here.
