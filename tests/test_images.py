"""Loading images, and every reason to refuse one."""

import tempfile
import unittest
from pathlib import Path

from f2mc8emu import ImageError, Machine
from f2mc8emu.images import parse_hex


def record(address, data=b"", kind=0):
    body = bytes([len(data), address >> 8, address & 0xFF, kind]) + data
    return b":" + (body + bytes([-sum(body) & 0xFF])).hex().upper().encode()


END = b":00000001FF"
NOP_9000 = record(0x9000, b"\x00")


def hex_file(*records, end=(END,)):
    return b"\r\n".join((*records, *end)) + b"\r\n"


class HexTest(unittest.TestCase):
    def test_a_known_file(self):
        # Worked out by hand: 02 + 90 + 00 + 00 + 12 + 34 = d8, and 100 - d8 = 28.
        self.assertEqual(parse_hex(b":02900000123428\n" + END), {0x9000: b"\x12\x34"})

    def test_pieces_are_joined_in_any_order(self):
        text = hex_file(
            record(0x9002, b"\x03"), record(0x9000, b"\x01\x02"), record(0x1000, b"\x05")
        )
        self.assertEqual(parse_hex(text), {0x1000: b"\x05", 0x9000: b"\x01\x02\x03"})
        self.assertEqual(parse_hex(text.lower()), parse_hex(text))

    def test_records_that_change_nothing(self):
        text = hex_file(
            record(0, bytes(2), 4),
            record(0x9000, b"\x01"),
            record(0, bytes(2), 2),
            record(0x9001, b"\x02"),
            record(0, b"\x12\x34\x56\x78", 3),
            record(0, b"\xff\xff\xff\xff", 5),
        )
        self.assertEqual(parse_hex(text), {0x9000: b"\x01\x02"})

    def test_the_last_address(self):
        self.assertEqual(parse_hex(hex_file(record(0xFFFF, b"\x07"))), {0xFFFF: b"\x07"})

    def test_refusals(self):
        good = record(0x9000, b"\x01\x02")
        for name, text, message in (
            ("checksum", hex_file(good[:-1] + b"0"), "line 1: checksum is"),
            ("upper, 04", hex_file(good, record(0, b"\0\1", 4), good), "line 2: .* by 0x10000;"),
            ("upper, 02", hex_file(record(0, b"\x09\0", 2), good), "line 1: .* by 0x9000;"),
            ("upper, at the end", hex_file(good, record(0, b"\x80\0", 4)), "by 0x80000000;"),
            ("02 too long", hex_file(record(0, bytes(4), 2)), "02 has 2 data bytes, not 4"),
            ("04 too short", hex_file(record(0, b"\0", 4)), "04 has 2 data bytes, not 1"),
            ("03 empty", hex_file(record(0, b"", 3)), "03 has 4 data bytes, not 0"),
            ("05 too short", hex_file(record(0, bytes(2), 5)), "05 has 4 data bytes, not 2"),
            ("04 at an address", hex_file(record(16, bytes(2), 4)), "address 0000, not 0010"),
            ("04 checksum", hex_file(b":020000040000FB"), "checksum is fb, should be fa"),
            ("type 06", hex_file(record(0, b"\0\0", 6)), "no record type 06"),
            ("only extras", hex_file(record(0, bytes(4), 5), end=()), "no end record"),
            ("twice", hex_file(good, record(0x9001, b"\2")), "line 2: address 0x9001 is given"),
            ("past the end", hex_file(record(0xFFFF, b"\1\2")), "runs past address 0xffff"),
            ("no end", hex_file(good, end=()), "no end record"),
            ("after the end", hex_file(good, END, good, end=()), "line 3: there is more"),
            ("end with data", hex_file(record(0, b"\1", 1), end=()), "end record with data"),
            ("short", hex_file(b":0390000001026A"), "says 3 data bytes, has 2"),
            ("odd digits", hex_file(good + b"0"), "not an Intel HEX record"),
            ("a space", hex_file(good.replace(b":02", b":0 2")), "not an Intel HEX record"),
            ("no colon", hex_file(good[1:]), "not an Intel HEX record"),
            ("blank line", hex_file(good, b"", good), "line 2: not an"),
            ("not text", b"\xff\x00", "not an Intel HEX record"),
            ("nothing", b"", "no end record"),
        ):
            with self.subTest(name), self.assertRaisesRegex(ImageError, message):
                parse_hex(text)


class LoadTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return path

    def test_every_form_loads_the_same(self):
        data = b"\x12\x34\x56"
        for image, base in (
            (data, 0x9000),
            (bytearray(data), 0x9000),
            ({0x9000: data[:1], 0x9001: data[1:]}, None),
            (self.file("a.bin", data), 0x9000),
            (str(self.file("b.HEX", hex_file(record(0x9000, data)))), None),
        ):
            with self.subTest(image=image):
                m = Machine(image=image, base=base)
                self.assertEqual(m.ram[0x9000:0x9003], data)
                self.assertEqual(m.ram.peek(0x9003), b"\xff")

    def test_refusals(self):
        m = Machine()
        for name, image, base, message in (
            ("no base", b"\1", None, "needs base="),
            ("no base, file", self.file("a.bin", b"\1"), None, "needs base="),
            ("base is text", b"\1", "9000", "whole number"),
            ("base for hex", self.file("a.hex", hex_file(NOP_9000)), 0, "has addresses"),
            ("base for dict", {0x9000: b"\1"}, 0, "its own addresses"),
            ("another suffix", self.file("a.s19", b"\1"), None, "end in .hex or .bin"),
            ("empty", b"", 0x9000, "empty"),
            ("empty file", self.file("e.bin", b""), 0x9000, "empty"),
            ("only an end", self.file("e.hex", END), None, "empty"),
            ("overlap", {0x9000: b"\1\2", 0x9001: b"\3"}, None, "0x9001 is given twice"),
            ("too long", bytes(0x8001), 0x8000, "don't fit"),
            ("negative", b"\1", -1, "don't fit"),
            ("dict of text", {0x9000: "ab"}, None, "address: bytes"),
            ("a number", 5, None, "not int"),
            ("RAM", b"\1", 0x0100, "0x0100 is in the image, but isn't flash"),
            ("half in flash", {0x9000: b"\1", 0x1FFF: b"\1\2"}, None, "0x2000 is in the image"),
        ):
            with self.subTest(name), self.assertRaisesRegex(ImageError, message):
                m.load(image, base=base)
        # A refused image has left nothing behind.
        self.assertEqual(m.ram.peek(0x9000) + m.ram.peek(0x1FFF), b"\xff\xff")
        with self.assertRaises(FileNotFoundError):
            m.load(self.folder / "none.bin", base=0x9000)
        with self.assertRaisesRegex(ImageError, "base without an image"):
            Machine(base=0x9000)

    def test_a_plain_image_that_doesnt_fit(self):
        """The text says how to load it, and that works."""
        m = Machine()
        data = bytes(0x1000) + b"\x20" * 0x8000  # flash 1000-1FFF and 8000-FFFF, without the gap
        for image in (data, self.file("a.bin", data)):
            for base, message in ((0x1000, "0x2000 is in the image"), (0x8000, "don't fit")):
                with self.subTest(base=base), self.assertRaisesRegex(
                    ImageError, message + r".* in pieces, \{address: bytes\}, or from a \.hex file$"
                ):
                    m.load(image, base=base)
        m.load({0x1000: data[:0x1000], 0x8000: data[0x1000:]})
        self.assertEqual((m.ram[0x1FFF], m.ram[0x8000]), (0, 0x20))
        # A dict is in pieces already.
        with self.assertRaisesRegex(ImageError, "isn't flash on mb95f636k$"):
            m.load({0x2000: b"\0"})
        with self.assertRaisesRegex(ImageError, "don't fit the 64 KB address space$"):
            m.load({0xFFFF: b"\0\0"})

    def test_only_bytes_in_the_file_count_as_written(self):
        m = Machine(image={0x9000: b"\0", 0x9002: b"\0"})
        self.assertEqual(m.run(max_cycles=9).reason, "not-started")
        m.reg.pc = 0x9000
        stop = m.run(max_cycles=9)
        self.assertEqual((stop.reason, stop.addr), ("fetch-unwritten", 0x9001))


if __name__ == "__main__":
    unittest.main()
