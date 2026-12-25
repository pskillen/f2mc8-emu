"""The open points. Order fixes the ids P001, P002, ...; P001 to P006 and P040 are used by rules.py."""

def pm(*p): return [{"doc": "PM", "page": k} for k in p]
def hm(*p): return [{"doc": "HM", "page": k} for k in p]
def ds(*p): return [{"doc": "DS", "page": k} for k in p]

S, U, C, M = "silent", "undefined", "conflict", "misprint"

RAW = [
 # --- used by cases ---
 (U, "What is H after an instruction that sets other flags but is neither an addition nor a subtraction "
     "(byte and word loads to A, AND/OR/XOR, rotates, DAA, DAS, the bit-test branches)? H is said to be unreliable "
     "outside adding and subtracting, and the flag lists of these instructions don't name it. (Drawings for DAA and DAS show "
     "it staying as it was, in one example each.)",
     [], None, pm(27, 100, 103, 132, 242) + hm(9)),
 (S, "Do CMP, CMPW, ADDCW, SUBCW, INC, DEC, INCW and DECW change H? The general text on H speaks of any operation; "
     "the pages of these instructions list N, Z, V and C only, also where all four stay (INCW and DECW of SP, IX, EP). Only for byte ADDC and SUBC is an H result shown.",
     ["H is the carry or borrow between bits 3 and 4", "H is unchanged"], None,
     pm(27, 53, 91, 93, 95, 97, 100, 103, 104, 106, 108, 110, 112, 116, 118, 120, 122, 124, 194, 231, 233, 239, 240) + hm(9)),
 (C, "How many cycles does CMPW A take?", ["1", "2"], None, pm(97, 231, 245) + hm(623)),
 (C, "How many cycles does XCHW A,SP take?", ["1", "2"], None, pm(212, 230, 249) + hm(622)),
 (S, "What does DAA give for a state of C, H and AL that its adjustment table doesn't list (H = 1 with a lower digit "
     "above 3; C = 1 with an upper digit above 2, or above 3 when H = 1)?", [], None, pm(99, 100)),
 (U, "What do A and T hold after DIVU with A = 0000? Only Z = 1 is promised.", [], None, pm(45, 114)),
 # --- no single-step case possible, or avoided ---
 (S, "Is a waiting request taken directly after the instruction that enables it (SETI, or MOVW PS,A, RETI raising I or "
     "IL), or only after one more instruction?", ["directly after it", "one instruction later"], None,
     pm(35, 162, 184, 200) + hm(76, 78)),
 (S, "Is a request still taken directly after CLRI, or after MOVW PS,A that clears I or lowers IL, when it was already "
     "waiting while that instruction ran?", ["no", "yes, the sample may precede the change"], None,
     pm(35, 36, 89, 162) + hm(78)),
 (S, "After an interrupt entry, can a second request of better level be taken before the first instruction of the "
     "routine has run? Sampling is described for the last cycle of instructions only.", ["yes", "no"], None,
     pm(35, 37) + hm(77, 78)),
 (S, "Which preceding instructions lengthen the next one by a cycle?", [], None, pm(227, 259) + hm(612)),
 (S, "How many cycles does an access to the I/O area add, and to which addresses does that apply?", [], None,
     pm(227, 259) + hm(612)),
 (C, "What does direct addressing with operand 80 to 8f reach while DP is 0? One document maps it to 0080 to 008f; the "
     "others start this bank at 0090 and call the gap prohibited. No case uses it.",
     ["0080 to 008f, like any other bank", "not part of the direct area"], None,
     pm(14, 27, 31, 40) + hm(7, 613) + ds(20, 21, 22, 23)),
 (S, "Where is the second byte of a word access with direct operand 7f while DP is not 0?",
     ["0080, one above the first byte", "start of the bank that DP selects"], None, pm(14, 140, 152, 251, 252) + hm(7, 622)),
 (S, "Where is the second byte of a word access with direct operand ff?",
     ["one above the first byte, outside the bank", "0000, the operand having wrapped"], None,
     pm(14, 140, 152, 251, 252) + hm(7, 622)),
 (S, "Does an address calculation, the second byte of a word, the program counter or a stack access continue at the other "
     "end of memory when it passes ffff or 0000? Wrapping is shown only for the register value in INCW SP.",
     ["it wraps, modulo 64 K"], None, pm(41, 42, 125) + hm(5, 614, 616)),
 (S, "What runs if an instruction stores into itself or into the bytes that follow it, which the bus list shows being read "
     "before or after the store?", ["the old bytes if already read", "the new bytes"], None, pm(245, 247, 251, 253)),
 (S, "What happens when stack bytes coincide with bytes the same step reads for something else, such as a vector?",
     ["the order of the bus rows decides"], None, pm(255, 257, 259)),
 (S, "What is saved or restored when a stack access falls on 0078, the address of RP and DP?", [], None,
     pm(28, 257, 259) + hm(5, 6)),
 (S, "Does a new RP or DP, written through 0078 or by MOVW PS,A, already apply to the very next instruction?",
     ["yes", "after a delay"], None, pm(26, 28, 162) + hm(5, 6)),
 (S, "What does the processor do with opcode 44? Both instruction maps leave it empty.", [], None, pm(261) + hm(625)),
 (U, "What follows a reset if the mode data at fffd is not 00? Such values are reserved.", [], None, hm(2)),
 (S, "Is the reset sequence always 7 cycles, seen from the reset source? Waiting times for the clocks are described "
     "but belong to no table row.", [], None, pm(258) + hm(63, 64)),
 (C, "How many instructions are there? The counts printed differ; no case depends on it.", ["136", "140"], None,
     pm(225) + hm(610) + ds(3)),
 # --- slips that other pages settle ---
 (M, "Does MOVW A,PC load the address of the next instruction or its own? One drawing shows PC unmoved and equal to A.",
     ["address of the next instruction", "address of MOVW A,PC itself"], "address of the next instruction",
     pm(44, 148, 149) + hm(617)),
 (M, "Is C after DAA and DAS taken from the adjustment tables, or from a carry or borrow of the correction itself? The flag "
     "summary read literally contradicts printed table rows with C = 1.",
     ["from the adjustment tables", "from the correction's own carry or borrow"], "from the adjustment tables",
     pm(99, 100, 102, 103, 242)),
 (M, "Which addresses hold the vectors of interrupts 6 to 9? One table repeats digits of its first rows there.",
     ["ffee/ffef, ffec/ffed, ffea/ffeb, ffe8/ffe9", "fffe/ffff, ffec/fffd, ffea/fffb, ffe8/fff9"],
     "ffee/ffef, ffec/ffed, ffea/ffeb, ffe8/ffe9", pm(16) + ds(56)),
 (M, "Which byte of a CALLV vector is at the even address? One table has its two column heads exchanged.",
     ["upper byte", "lower byte"], "upper byte", pm(15, 42, 47, 84, 255) + hm(615, 620)),
 (M, "Does PUSHW store before or after SP goes down by 2?", ["SP - 2 first, then store", "store at SP, then SP - 2"],
     "SP - 2 first, then store", pm(13, 20, 178, 222, 236, 256) + hm(624)),
 (M, "Which way does PUSHW move the data? A sentence says from memory to the register.",
     ["register to memory", "memory to register"], "register to memory", pm(20, 178, 179, 256)),
 (M, "When does BP branch? Both lines of its operation field name N = 1.", ["N = 0", "N = 1"], "N = 0", pm(77, 234) + hm(624)),
 (M, "How much does MOV @A,T store? Its operation field says word.", ["one byte, TL", "a word, T"], "one byte, TL",
     pm(130, 131, 254)),
 (M, "Is INC Ri a byte or a word operation? Its operation field says word addition.", ["byte", "word"], "byte",
     pm(116, 117, 255)),
 (M, "Where does SUBCW put its result? Its operation field names AL.", ["A, 16 bits", "AL, 8 bits"], "A, 16 bits",
     pm(194, 195, 231) + hm(623)),
 (M, "Does DIVU divide by A or by AL only?", ["A, 16 bits", "AL, 8 bits"], "A, 16 bits", pm(45, 114, 231) + hm(618, 623)),
 (M, "When is Z set? The general text speaks of the most significant bit being 0.",
     ["the whole result is 0", "the top bit of the result is 0"], "the whole result is 0", pm(28, 49, 239) + hm(9)),
 (M, "Does C stand for a carry or for a borrow after CMP and SUBC? The instruction pages say carry.",
     ["borrow", "carry"], "borrow", pm(28, 91, 94, 192, 193, 239, 241)),
 (M, "What is the opcode of BBS with bit 0? The drawing of its example shows b0.", ["b8", "b0"], "b8",
     pm(63, 64, 234, 250) + hm(624, 625)),
 (M, "How many cycles does CMP dir,#d8 take? The bus list prints 4 but has three rows.", ["4", "3"], "4",
     pm(95, 233, 253) + hm(624)),
 (M, "Is IL replaced on interrupt entry? A stack drawing shows the same PS before and after, with IL at 3.",
     ["IL becomes the level of the request", "IL stays"], "IL becomes the level of the request", pm(33, 37) + hm(75, 76, 79)),
 # --- added later, at the end so that the ids above stay ---
 (S, "Is H unchanged after CLRI, SETI, CLRC and SETC? Their pages name N, Z, V, C, and I for the first two, but never H. "
     "(Drawings for CLRI and SETI show H at 0 before and after, in one example each.)", ["H is unchanged"], None,
     pm(27, 87, 89, 90, 198, 200, 201, 243, 244) + hm(9)),
 (M, "Can interrupt requests 22 and 23 come from a peripheral? One document keeps their two vectors for CALLV #7 and #6; the "
     "others give both numbers a source or level bits.",
     ["yes, like any other request", "no, their vectors belong to CALLV alone"], "yes, like any other request",
     pm(15, 16) + hm(10, 73) + ds(56)),
]

POINTS = [{"id": f"P{i:03d}", "why": w, "question": q, "readings": r, "used": u, "src": src}
          for i, (w, q, r, u, src) in enumerate(RAW, 1)]
