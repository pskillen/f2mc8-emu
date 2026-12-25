"""The assembler and the disassembler: against the table, against the manual, and each other."""

import copy
import json
import re
import unittest
from pathlib import Path

from f2mc8emu import Machine, _opcodes
from f2mc8emu.asm import AssemblyError, assemble, decode, disassemble
from tools import gen_opcodes
from tools.gen_decoder import read_rows

ROWS = read_rows(gen_opcodes.SOURCE.read_text(encoding="utf-8"))
CODE = 0x9000

# Each kind of operand: (as written, its bytes). The instruction starts at CODE.
BYTE = [("0", "00"), ("127", "7f"), ("80H", "80"), ("0xff", "ff"), ("-1", "ff"), ("-128", "80")]
DIR = [("0", "00"), ("7FH", "7f"), ("0x80", "80"), ("255", "ff")]
OFF = [("+0", "00"), ("+7FH", "7f"), ("-1", "ff"), ("-0x80", "80")]
EXT = [("0x100", "0100"), ("8000H", "8000"), ("0xffff", "ffff"),
       ("ext(0)", "0000"), ("ext(0xff)", "00ff")]
WORD = [("0", "0000"), ("7FFFH", "7fff"), ("0xffff", "ffff"), ("-1", "ffff"), ("-32768", "8000")]
TARGET = [("0", "0000"), ("0x80", "0080"), ("0xffff", "ffff")]
REL_2 = [("0x9002", "00"), ("$", "fe"), ("0x9081", "7f"), ("0x8f82", "80")]
REL_3 = [("0x9003", "00"), ("$", "fd"), ("0x9082", "7f"), ("0x8f83", "80")]


def one(text, addr=CODE):
    """The bytes of a line."""
    program = assemble(f".org {addr}\n{text}")
    (at, data), = program.items()
    assert at == addr
    return data


def every_form(row):
    """(text, bytes) of an instruction with each edge value of each operand."""
    name, form = row["name"], row["form"]
    code = f"{row['code']:02x}"
    bit = name.replace("dir:", "{0}:") if "dir:" in name else None
    match form:
        case "d8" | "reg,d8" | "ep,d8":
            return [(name.replace("#d8", f"#{text}"), code + data) for text, data in BYTE]
        case "d16":
            return [(name.replace("#d16", f"#{text}"), code + data) for text, data in WORD]
        case "dir":
            return [(name.replace("dir", text), code + data) for text, data in DIR]
        case "ix":
            return [(name.replace("+off", text), code + data) for text, data in OFF]
        case "ext":
            return [(name.replace("ext", text), code + data) for text, data in EXT]
        case "target":
            return [(name.replace("ext", text), code + data) for text, data in TARGET]
        case "rel":
            return [(name.replace("rel", text), code + data) for text, data in REL_2]
        case "dir,d8" | "ix,d8":
            place, values = ("dir", DIR) if form == "dir,d8" else ("+off", OFF)
            return [
                (name.replace(place, first).replace("#d8", f"#{second}"), code + one + two)
                for first, one in values for second, two in BYTE
            ]
        case "dir:b":
            return [(bit.format(text), code + data) for text, data in DIR]
        case "dir:b,rel":
            return [
                (bit.format(first).replace("rel", second), code + one + two)
                for first, one in DIR for second, two in REL_3
            ]
    return [(name, code)]


def name_in(title):
    """The instruction that the title of a written case is about, as the table would name it."""
    text = title.partition(":")[0]
    for pattern, new in (
        (r"\bdir [0-9a-f]{2}\b", "dir"),
        (r"@?\bIX offset [0-9a-f]{2}\b", "@IX+off"),
        (r"@IX,", "@IX+off,"),
        (r"\bthrough EP\b", "@EP"),
        (r"^MOV to memory, ([^ ,]+)", r"MOV \1,A"),
        (r"^(MOV|CMP) (?:#d8 to memory|memory with #d8), ([^ ,]+)", r"\1 \2,#d8"),
        (r"^(\w+) bit (\d)", r"\1 dir:\2"),
        (r"^(\w+) on the lowest bit of RP", r"\1 dir:3"),  # RP is bits 7 to 3 of 0078
        (r"^(BB[CS] dir:\d)", r"\1,rel"),
        (r"^(\w+ A), ", r"\1,"),
    ):
        text = re.sub(pattern, new, text)
    return re.match(r"\w+(?: [^ ]*[^ ,])?", text)[0]


class TableTest(unittest.TestCase):
    def test_the_package_has_the_table(self):
        text = gen_opcodes.SOURCE.read_text(encoding="utf-8")
        self.assertEqual(gen_opcodes.TARGET.read_text(encoding="utf-8"),
                         gen_opcodes.generate(text), "run `make opcodes`")

    def test_a_bad_alias_is_refused(self):
        text = gen_opcodes.SOURCE.read_text(encoding="utf-8")
        for change in ('BEQ = "BX"', 'BZ = "BZ"'):
            with self.subTest(change), self.assertRaisesRegex(ValueError, "bad alias"):
                gen_opcodes.generate(text.replace('BEQ = "BZ"', change))

    def test_every_instruction_there_and_back(self):
        seen = set()
        for row in ROWS.values():
            if row["op"] == "undefined":
                continue
            for text, wanted in every_form(row):
                with self.subTest(text):
                    data = one(text)
                    self.assertEqual(data.hex(), wanted)
                    self.assertEqual(len(data), row["length"])
                    self.assertEqual(one(text.lower().replace(",", " , ")), data)
                    back = decode(data + b"\x44", CODE)
                    self.assertEqual((back.addr, back.data, back.is_data), (CODE, data, False))
                    self.assertEqual(one(back.text), data)
                    # The text has the name in the table, so it isn't just any way back.
                    self.assertEqual(back.text.split()[0], row["name"].split()[0])
                    seen.add(data[0])
        self.assertEqual(seen, set(range(256)) - {0x44})

    def test_the_names_that_the_cases_use(self):
        """The authors of tests/cases read the documents and never saw this table."""
        mnemonics = [name.split()[0] for name in _opcodes.NAMES if name]
        seen = set()
        for path in sorted((Path(__file__).parent / "cases").glob("op-?.json")):
            for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
                code, title = int(case["start"]["code"][:2], 16), case["title"]
                name = _opcodes.NAMES[code]
                if name is None:
                    self.assertEqual(code, 0x44)
                    continue
                mnemonic = re.match(r"\w+", title)[0]
                if mnemonics.count(mnemonic) == 1:  # the title may leave the operand out
                    self.assertEqual(name.split()[0], mnemonic, title)
                else:
                    self.assertEqual(name, name_in(title), title)
                seen.add(code)
        self.assertEqual(seen, set(range(256)) - {0x44})

    def test_every_operand_byte_there_and_back(self):
        """Each opcode with each value of its first operand byte, also at the end of memory."""
        for addr in (CODE, 0xFFFD):
            for code in range(256):
                for value in range(256):
                    found = decode(bytes([code, value, 0xA5]), addr)
                    if one(found.text, addr) != found.data:
                        self.fail(f"{found} gives {one(found.text, addr).hex()}")
                    if len(found.data) == 1:
                        break


class ManualTest(unittest.TestCase):
    def test_bytes_written_by_hand(self):
        """From 002-07004, by the page that has the opcode. The order of operand bytes is from
        p. 230, and the high byte first from p. 17. Branches start at 9000."""
        for page, text, wanted in (
            (170, "NOP", "00"),
            (168, "MULU A", "01"),
            (182, "RET", "20"),
            (229, "MOVW @EP, A", "d7"),
            (229, "MOVW A, @EP", "c7"),
            (154, "MOVW EP, A", "e3"),
            (142, "MOVW A, EP", "f3"),
            (158, "MOVW IX, A", "e2"),
            (144, "MOVW A, IX", "f2"),
            (166, "MOVW SP, A", "e1"),
            (150, "MOVW A, SP", "f1"),
            (206, "XCHW A, EP", "f7"),
            (208, "XCHW A, IX", "f6"),
            (108, "DECW EP", "d3"),
            (110, "DECW IX", "d2"),
            (120, "INCW EP", "c3"),
            (122, "INCW IX", "c2"),
            (202, "SWAP", "10"),
            (204, "XCH A, T", "42"),
            (178, "PUSHW IX", "41"),
            (180, "POPW A", "50"),
            (162, "MOVW PS, A", "71"),
            (148, "MOVW A, PC", "f0"),
            (212, "XCHW A, SP", "f5"),
            (112, "DECW SP", "d1"),
            (126, "JMP @A", "e0"),
            (130, "MOV @A, T", "82"),
            (229, "MOVW A, @A", "93"),
            (228, "MOV A, @EP", "07"),
            (228, "MOV R3, A", "4b"),
            (104, "DEC R2", "da"),
            (116, "INC R7", "cf"),
            (232, "CMP A, R6", "1e"),
            (230, "ADDC A, #25H", "24 25"),
            (228, "MOV A, 83H", "05 83"),
            (228, "MOV 92H, A", "45 92"),
            (229, "MOVW A, @IX+5AH", "c6 5a"),
            (231, "SUBC A, @IX-2", "36 fe"),
            (17, "MOV A, 5678H", "60 56 78"),
            (17, "MOVW A, #1234H", "e4 12 34"),
            (229, "MOVW 0ABCDH, A", "d4 ab cd"),
            (164, "MOVW SP, #6789H", "e5 67 89"),
            (156, "MOVW EP, #2345H", "e7 23 45"),
            (228, "MOV 10H, #35H", "85 10 35"),
            (228, "MOV @IX+02, #35H", "86 02 35"),
            (228, "MOV @EP, #33H", "87 33"),
            (228, "MOV R1, #9", "89 09"),
            (196, "SETB 32H : 5", "ad 32"),
            (85, "CLRB 84H : 0", "a0 84"),
            (61, "BBC 84H : 0, 8FFEH", "b0 84 fb"),  # the example on p. 62, from another place
            (63, "BBS 0FFH : 7, 9003H", "bf ff 00"),
            (73, "BNE 8FFCH", "fc fa"),
            (73, "BNZ 9002H", "fc 00"),
            (79, "BEQ 9001H", "fd ff"),
            (65, "BLO 9000H", "f9 fe"),
            (75, "BHS 9012H", "f8 10"),
            (67, "BGE 9004H", "fe 02"),
            (128, "JMP 0E654H", "21 e6 54"),
            (81, "CALL 0FC00H", "31 fc 00"),
            (83, "CALLV #2", "ea"),
        ):
            with self.subTest(text, page=page):
                self.assertEqual(one(text), bytes.fromhex(wanted))
                self.assertEqual(one(decode(bytes.fromhex(wanted), CODE).text).hex(" "), wanted)


class BranchTest(unittest.TestCase):
    def test_the_limits(self):
        for text, length in (("BNE", 2), ("BBC 5:3,", 3)):
            for distance in (-128, 127):
                target = CODE + length + distance
                self.assertEqual(one(f"{text} {target}")[-1], distance & 0xFF)
                beyond = target + (1 if distance > 0 else -1)
                with self.assertRaisesRegex(AssemblyError, "a branch reaches -128 to \\+127"):
                    one(f"{text} {beyond}")

    def test_labels_both_ways(self):
        program = assemble("""
                .org 0x9000
        back:   .org 0x907E
                BNE back        ; from 9080
                BNE on
                .org 0x9101
        on:     NOP
        """)
        self.assertEqual(program, {0x907E: b"\xfc\x80\xfc\x7f", 0x9101: b"\x00"})

    def test_past_the_end_of_memory(self):
        """An address has 16 bits, so a branch can go round (assumption 8)."""
        self.assertEqual(one("BNE 0x0005", 0xFFFE), b"\xfc\x05")
        self.assertEqual(one("BNE 0xFFFF", 0x0000), b"\xfc\xfd")
        self.assertEqual(decode(b"\xfc\x05", 0xFFFE).text, "BNZ 0x0005")
        self.assertEqual(decode(b"\xfc\xfd", 0x0000).text, "BNZ 0xffff")


class ProgramTest(unittest.TestCase):
    def test_a_program_runs(self):
        program = assemble("""
        ; Adds the bytes of a table.
        COUNT = 3
                .org 0x9000
        start:  MOVW SP, #0x0400
                CALL sum
        stop:   JMP stop
        sum:    MOVW EP, #table
                MOV R0, #COUNT
                MOV A, #0
        next:   MOV A, @EP      ; the sum goes to T
                CLRC
                ADDC A
                INCW EP
                DEC R0
                BNE next
                RET
        table:  .db 1, 2, 0x30
                .org 0xFFFD
                .db 0           ; the mode byte
                .dw start       ; the reset vector
        """)
        m = Machine(image=program)
        m.run_until(pc=program.labels["stop"])
        self.assertEqual(m.reg.a & 0xFF, 0x33)
        self.assertEqual(m.call(program.labels["sum"]).a & 0xFF, 0x33)

    def test_addresses_and_pieces(self):
        program = assemble(".org 0x9002\ntwo: .db 2\n.org 0x9000\nzero:none: .dw two\nend:")
        self.assertEqual(program, {0x9000: b"\x90\x02\x02"})
        self.assertEqual(program.labels, {"two": 0x9002, "zero": 0x9000, "none": 0x9000,
                                          "end": 0x9002})
        self.assertEqual(assemble(".org 0xffff\nNOP\nend:").labels, {"end": 0x10000})
        self.assertEqual((assemble(""), assemble("").labels), ({}, {}))
        again = copy.deepcopy(program)
        self.assertEqual((again, again.labels), (program, program.labels))

    def test_layout_of_the_text(self):
        self.assertEqual(one("  here :MOV\tA ,@ ix + 1;x: y, z\r"), b"\x06\x01")
        self.assertEqual(one("mov a,r0"), b"\x08")
        self.assertEqual(one("Low = 1\nlow=2\nMOV A,#Low\nMOV A,#low"), b"\x04\x01\x04\x02")

    def test_expressions(self):
        for text, value in (
            ("0x1F", 31), ("1fh", 31), ("0BH", 11), ("0b101", 5), ("101B", 5), ("010", 10),
            ("1+2*3", 7), ("(1+2)*3", 9), ("7-2-1", 4), ("100/7%5", 4), ("1+7%4", 4), ("-7/2", -4),
            ("1<<3|1", 9), ("6&3^1", 3), ("0xF0>>4+1", 7), ("~0&0xFF", 255), ("- -3", 3),
            ("+4", 4), ("$", CODE), ("$-org", 0), ("low(0x1234)", 0x34), ("HIGH (org+1)", 0x90),
            ("low(-2)", 0xFE), ("later-org", 2), ("0xFFFFFFFF-0xFFFFFFFF", 0),
        ):
            with self.subTest(text):
                data = one(f"org: .dw {text}\nlater:")
                self.assertEqual(int.from_bytes(data, "big"), value & 0xFFFF)
        # In data, $ is where the line starts.
        self.assertEqual(one("NOP\n.dw $, $"), b"\x00\x90\x01\x90\x01")

    def test_direct_or_extended(self):
        for text, wanted in (
            ("MOV A,0xFF", "05 ff"),
            ("MOV A,0x100", "60 01 00"),
            ("MOV A,ext(0xFF)", "60 00 ff"),
            ("MOV A,EXT ( 1 + 2 )", "60 00 03"),
            ("MOVW 5,A", "d5 05"),
            ("MOVW ext(5),A", "d4 00 05"),
            ("x = 5\nMOV A,x", "05 05"),
            ("MOV A,x\n.org 5\nx:", "60 00 05"),  # not known yet, so extended
            ("JMP 5", "21 00 05"),
            ("equ = 5\nJMP equ + 1", "21 00 06"),  # equ is a name like any other
            ("equ = 5\n.db equ + 1, equ", "06 05"),
            ("equ = 5\n.dw equ + 1", "00 06"),
            ("equ = 0x8FFF\n.org equ + 1\nx: JMP x", "21 90 00"),
            ("JMP ext(5)", "21 00 05"),
        ):
            with self.subTest(text):
                self.assertEqual(one(text).hex(" "), wanted)


class ErrorTest(unittest.TestCase):
    def test_every_error(self):
        for text, reason in (
            ("FOO", "there is no instruction FOO"),
            ("undefined", "no instruction UNDEFINED"),
            (".ascii 1", r"no directive \.ascii"),
            ("RET A", "RET doesn't take that; there is RET$"),
            ("SETB 1", "there is SETB dir:b$"),
            ("BEQ", "^line 2: BEQ: BEQ doesn't take that; there is BEQ rel$"),
            ("bne #1", "BNE doesn't take that; there is BNE rel$"),
            ("x equ 5", "there is no equ; write x = 5$"),
            ("Two\tEQU  1 + 1 ; 2", "there is no equ; write Two = 1 \\+ 1$"),
            ("CALLV", "there is CALLV #0 to #7$"),
            ("MOVW A,R0", "MOVW doesn't take that"),
            ("INC R8", "INC doesn't take that; there is INC Ri$"),
            ("MOV A,", "an operand is missing"),
            ("MOV A,@R0", "@R0 isn't an operand"),
            ("MOV A,@IX", "@IX isn't an operand; there are @A, @EP, @IX\\+5"),
            (".org", ".org takes one address"),
            (".org 1,2", ".org takes one address"),
            (".org 0x10000", r"65536 \(0x10000\) doesn't fit .org, which takes 0x0 to 0xffff"),
            (".org -1", "-1 doesn't fit .org"),
            (".org later\nlater:", "later isn't defined above this line"),
            ("x = later\nlater:", "later isn't defined above this line"),
            ("x = $\nx = 1", "x is already defined on line 2"),
            ("x:\nx:", "x is already defined on line 2"),
            ("sp: NOP", "sp is a register"),
            ("R0 = 1", "R0 is a register"),
            (".db", ".db takes at least one value"),
            (".db 256", r"256 \(0x100\) doesn't fit .db, which takes -128 to 255"),
            (".db -129", "-129 doesn't fit .db"),
            (".dw 65536", "doesn't fit .dw"),
            (".dw -32769", "doesn't fit .dw"),
            ("MOV A,#256", "doesn't fit #d8, which takes -128 to 255"),
            ("MOV A,#-129", "doesn't fit #d8"),
            ("MOVW A,#65536", "doesn't fit #d16"),
            ("MOVW A,#-32769", "doesn't fit #d16"),
            ("ADDC A,256", "doesn't fit dir"),
            ("ADDC A,-1", "doesn't fit dir"),
            ("ADDC A,ext(1)", "no form with a 16-bit address"),
            ("SETB 256:0", "doesn't fit dir"),
            ("SETB ext(1):0", "ext\\( \\) can only go around the whole"),
            ("SETB 1:8", "8 isn't one of the bits 0 to 7"),
            ("SETB 1:-1", "-1 isn't one of the bits"),
            ("BBS 1:8,$", "8 isn't one of the bits"),
            ("CALLV #8", "8 isn't one of the vectors 0 to 7"),
            ("MOV A,65536", "doesn't fit ext"),
            ("MOV A,-1", "doesn't fit ext"),
            ("JMP 65536", "doesn't fit ext"),
            ("BNE 65536", "doesn't fit an address"),
            ("MOV A,@IX+128", "doesn't fit @IX\\+off, which takes -128 to 127"),
            ("MOV A,@IX-129", "doesn't fit @IX\\+off"),
            ("MOV A,#", "a value is missing"),
            ("MOV A,#1+", "a value is missing at the end"),
            ("MOV A,#*1", "a value is missing before '\\*'"),
            ("MOV A,#(1", "a \\) is missing"),
            ("MOV A,#1)", "'\\)' doesn't belong there"),
            ("MOV A,#1 2", "'2' doesn't belong there"),
            ("MOV A,#'a'", "\"'\" doesn't belong in an expression"),
            ("MOV A,#\u0663", "doesn't belong in an expression"),
            ("MOV A,#12G", "12G isn't a number"),
            ("MOV A,#0x", "0x isn't a number"),
            ("MOV A,#1/0", "division by zero"),
            ("MOV A,#1%0", "division by zero"),
            ("MOV A,#1<<32", "a shift by 32; 0 to 31"),
            ("MOV A,#1>>-1", "a shift by -1"),
            ("MOV A,#0x100000000", "a value is too large"),
            ("MOV A,#0xFFFFFFFF*2", "a value is too large"),
            ("MOV A,#" + "9" * 5000, "a value is too large"),
            ("MOV A,#" + "(" * 5000, "too many signs or parentheses"),
            ("MOV A,#" + "-" * 5000 + "1", "too many signs or parentheses"),
            ("MOV A,#half(1)", "no function half; there are low\\( \\) and high"),
            ("MOV A,#low(65536)", "doesn't fit low\\( \\)"),
            ("CALL nowhere", "there is no label or constant nowhere$"),
            ("MOVW ABCDH,A", "no label or constant ABCDH; as a number it would be 0ABCDH"),
            (".org 0xFFFF\nNOP\nNOP", "runs past address 0xffff"),
            (".org 0xFFFF\n.dw 1", "runs past address 0xffff"),
            ("NOP\n.org $-1\nRET", "address 0x9000 is already used by line 2"),
        ):
            with self.subTest(text[:40]), self.assertRaisesRegex(AssemblyError, reason) as caught:
                one(text)
            self.assertGreater(caught.exception.line, 1)

    def test_before_the_first_org(self):
        for text, reason in (("NOP", "start with .org"), ("x:", "start with .org"),
                             (".db 1", "start with .org"), (".org $", r"\$ has no value")):
            with self.subTest(text), self.assertRaisesRegex(AssemblyError, reason):
                assemble(text)

    def test_what_isnt_the_end_of_a_line(self):
        """What comes after it would be lost if it followed a comment."""
        for odd, shown in (("\r", "'\\r'"), ("\f", "'\\x0c'"), ("\v", "'\\x0b'"), ("\0", "'\\x00'"),
                           ("\x1c", "'\\x1c'"), ("\x85", "'\\x85'"), ("\u2028", "'\\u2028'")):
            for before in ("NOP ; a", "NOP"):
                with self.subTest(shown, before=before):
                    with self.assertRaises(AssemblyError) as caught:
                        one(f"{before}{odd}RET\nNOP")
                    error = caught.exception
                    self.assertEqual(error.line, 2)
                    self.assertEqual(
                        error.reason, f"{shown} inside a line; lines end with LF or CR LF")
                    self.assertTrue(str(error).isprintable())
        self.assertEqual(assemble(".org 0\r\nNOP ; a\r\nRET\r"), {0: b"\x00\x20"})

    def test_line_and_text(self):
        """The same for an error found at once and for one that needs all names."""
        for wrong in ("MOV B,A", "MOV A,#300", "CALL gone"):
            with self.subTest(wrong), self.assertRaises(AssemblyError) as caught:
                assemble(f"; one\r\n.org 0\r\n\r\n  here: {wrong}   ; why\r\n NOP")
            error = caught.exception
            self.assertIsInstance(error, ValueError)
            self.assertEqual((error.line, error.text), (4, f"here: {wrong}"))
            self.assertEqual(str(error), f"line 4: here: {wrong}: {error.reason}")
        with self.assertRaisesRegex(TypeError, "not bytes"):
            assemble(b"NOP")


class DisassemblerTest(unittest.TestCase):
    def test_a_range(self):
        data = bytes.fromhex("04 12 44 a1 05 46 fe fc f7 60 00 05 44 31 90")
        found = disassemble(data, CODE)
        self.assertEqual([str(line) for line in found], [
            "9000  04 12     MOV A,#0x12",
            "9002  44        .db 0x44",
            "9003  a1 05     CLRB 0x05:1",
            "9005  46 fe     MOV @IX-0x02,A",
            "9007  fc f7     BNZ 0x9000",
            "9009  60 00 05  MOV A,ext(0x0005)",
            "900c  44        .db 0x44",
            "900d  31 90     .db 0x31, 0x90",  # cut short: 90 isn't shown as SETI
        ])
        self.assertEqual([line.is_data for line in found if ".db" in line.text], [True] * 3)
        text = "\n".join(line.text for line in found)
        self.assertEqual(assemble(f".org 0x9000\n{text}"), {CODE: data})
        self.assertEqual(disassemble(b"", CODE), [])

    def test_ext_is_shown_only_where_there_is_a_choice(self):
        for data, text in (("60 00 05", "MOV A,ext(0x0005)"), ("60 01 00", "MOV A,0x0100"),
                           ("21 00 05", "JMP 0x0005"), ("31 00 05", "CALL 0x0005")):
            self.assertEqual(decode(bytes.fromhex(data), CODE).text, text)

    def test_the_end_of_memory(self):
        self.assertEqual(decode(b"\x31\x90\x00", 0xFFFE).text, ".db 0x31, 0x90")
        self.assertEqual(decode(b"\x20\x20", 0xFFFF).text, "RET")

    def test_refusals(self):
        for error, data, addr in ((ValueError, b"", 0), (ValueError, b"\0", 0x10000),
                                  (ValueError, b"\0", -1), (TypeError, 5, 0)):
            with self.subTest(data=data, addr=addr), self.assertRaises(error):
                decode(data, addr)
        with self.assertRaisesRegex(ValueError, "2 bytes at 0xffff don't fit"):
            disassemble(b"\0\0", 0xFFFF)
        with self.assertRaisesRegex(ValueError, "addr must be"):
            disassemble(b"\0", -1)


if __name__ == "__main__":
    unittest.main()
