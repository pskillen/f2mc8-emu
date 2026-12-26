"""Bytes as timed levels and back, without a machine.

The shapes of the frames were worked out by hand from MN702-00009 p. 223-224 (LIN-UART) and
p. 463-464 (UART/SIO): a low start bit, the data, the parity bit if there is one, and one or two
high stop bits.
"""

import itertools
import random
import unittest
from fractions import Fraction

from f2mc8emu import BadParity, BadStop, Break, Cut, Decoder, Format, Gap

BIT = 100_000_000  # at 10,000 baud, in ps

# 53 is 0101 0011, with an even number of ones; 13 is 1 0011, with an odd one.
FRAMES = [
    (dict(), 0x53, "0 11001010 1"),
    (dict(msb_first=True), 0x53, "0 01010011 1"),
    (dict(stops=2), 0x53, "0 11001010 11"),
    (dict(parity="even"), 0x53, "0 11001010 0 1"),
    (dict(parity="odd"), 0x53, "0 11001010 1 1"),
    (dict(parity="odd", stops=2, msb_first=True), 0x53, "0 01010011 1 11"),
    (dict(bits=7), 0x53, "0 1100101 1"),
    (dict(bits=7, parity="even"), 0x53, "0 1100101 0 1"),
    (dict(bits=6, parity="odd"), 0x13, "0 110010 0 1"),
    (dict(bits=5), 0x13, "0 11001 1"),
    (dict(bits=5, parity="even", msb_first=True), 0x13, "0 10011 1 1"),
    # The address bit comes after the data in either order, p. 224
    (dict(bits=9), 0x153, "0 11001010 1 1"),
    (dict(bits=9), 0x053, "0 11001010 0 1"),
    (dict(bits=9, msb_first=True, stops=2), 0x153, "0 01010011 1 11"),
]


def edges(levels, bit=BIT):
    """The changes of a line at rest that has these levels, one bit each."""
    levels = [int(level) for level in levels if level != " "]
    return [
        (number * bit, level)
        for number, (before, level) in enumerate(itertools.pairwise([1, *levels]))
        if level != before
    ]


def found(format, changes, end_ps=None):
    return [(frame.value, frame.error) for frame in format.decode(changes, end_ps)]


class FrameTest(unittest.TestCase):
    def test_the_shapes_of_the_pages(self):
        for settings, value, levels in FRAMES:
            with self.subTest(settings, value=value):
                format = Format(10_000, **settings)
                length = len(levels.replace(" ", ""))
                self.assertEqual(format.length, length)
                self.assertEqual(format.encode(value), edges(levels))
                self.assertEqual(format.duration_ps(value), length * BIT)
                frame, = format.decode(edges(levels))
                self.assertEqual((frame.value, frame.error, frame.drift_ps), (value, None, 0))
                self.assertEqual((frame.time_ps, frame.end_ps), (0, length * BIT))

    def test_there_and_back(self):
        rng = random.Random(4)
        for bits, stops, msb_first in itertools.product(range(5, 10), (1, 2), (False, True)):
            for parity in (None, "even", "odd") if bits < 9 else (None,):
                format = Format(rng.choice((9600, 38400, 31250, 62500.5)), bits, parity, stops,
                                msb_first)
                values = [rng.randrange(1 << bits) for _ in range(20)]
                self.assertEqual(found(format, format.encode(values, 12345)),
                                 [(value, None) for value in values], format)

    def test_times_dont_add_up_errors(self):
        # A bit of 9600 baud is 104,166,666 2/3 ps. All bytes are 55: an edge at each bit.
        for start in (0, 77):
            changes = Format(9600).encode(b"\x55" * 10_000, start)
            self.assertEqual(len(changes), 100_000)
            for number in (0, 1, 2, 3, 10, 99_998, 99_999):
                self.assertEqual(changes[number][0], start + number * 10**12 // 9600)
        self.assertEqual(Format(9600).duration_ps(bytes(96)), 10**11)

    def test_a_rate_that_is_a_bit_off_is_exact_too(self):
        # 38,400 * 1.02 as a float isn't quite 39,168: what counts is the number that it is.
        for baud in (38_400 * 1.02, Fraction(16_000_000, 1664), 1e5 / 3):
            exact = 10**12 / Fraction(baud)
            changes = Format(baud).encode(b"\x55" * 10_000)
            for number in (1, 2, 3, 50_001, 99_999):
                self.assertEqual(changes[number][0], int(number * exact))
            frames = Format(baud).decode(changes)
            self.assertEqual({(frame.value, frame.error) for frame in frames}, {(0x55, None)})
            self.assertLessEqual(max(abs(frame.drift_ps) for frame in frames), 1)

    def test_a_rate_is_exact(self):
        self.assertEqual(Format(Fraction(10**6, 104)).bit_ps, 104 * 10**6)
        self.assertEqual(Format(0.5).bit_ps, 2 * 10**12)

    def test_bytes_follow_without_a_gap(self):
        self.assertEqual(Format(10_000).encode(b"\x53\x00"), edges("0110010101 0000000001"))
        self.assertEqual(Format(10_000).encode([0x53, b"\x00"]), edges("0110010101 0000000001"))

    def test_nothing(self):
        self.assertEqual(Format(10_000).encode(b""), [])
        self.assertEqual(Format(10_000).duration_ps(b""), 0)
        self.assertEqual(Format(10_000).decode([]), [])


class TroubleTest(unittest.TestCase):
    def setUp(self):
        self.format = Format(10_000)

    def test_a_low_stop_bit(self):
        changes = self.format.encode([BadStop(0x53), 0x01])
        self.assertEqual(changes, edges("0110010100 1 0100000001"))
        self.assertEqual(found(self.format, changes), [(0x53, "framing"), (0x01, None)])

    def test_with_two_stop_bits_the_first_is_low(self):
        format = Format(10_000, stops=2)
        changes = format.encode(BadStop(0x53))
        self.assertEqual(changes, edges("0 11001010 01"))
        self.assertEqual(found(format, changes), [(0x53, "framing")])

    def test_a_wrong_parity_bit(self):
        for parity, bit in (("even", "1"), ("odd", "0")):
            format = Format(10_000, parity=parity)
            changes = format.encode(BadParity(0x53))
            self.assertEqual(changes, edges(f"0 11001010 {bit} 1"))
            self.assertEqual(found(format, changes), [(0x53, "parity")])
        with self.assertRaisesRegex(ValueError, "without parity"):
            self.format.encode(BadParity(0x53))

    def test_a_break(self):
        changes = self.format.encode([Break(), 0x41])
        self.assertEqual(changes[:3], [(0, 0), (13 * BIT, 1), (14 * BIT, 0)])
        self.assertEqual(found(self.format, changes), [(0, "break"), (0x41, None)])
        self.assertEqual(self.format.encode(Break(10.5)), [(0, 0), (21 * BIT // 2, 1)])

    def test_a_line_that_stays_low_is_one_break(self):
        self.assertEqual(found(self.format, [(0, 0)]), [(0, "break")])

    def test_a_gap(self):
        changes = self.format.encode([Gap(2.5), 0xFF, Gap(1), 0xFF])
        self.assertEqual([time for time, _ in changes],
                         [BIT * 5 // 2, BIT * 7 // 2, BIT * 27 // 2, BIT * 29 // 2])

    def test_a_cut(self):
        # In the middle of the third data bit, which is 0
        changes = self.format.encode([Cut(0x53, 3.5), 0x53])
        self.assertEqual(changes, [
            (0, 0), (BIT, 1), (3 * BIT, 0), (7 * BIT // 2, 1),
            *((time + 9 * BIT // 2, level) for time, level in edges("0110010101"))])
        # In the second byte, in its start bit
        self.assertEqual(self.format.encode(Cut(b"\xff\xff", 10.25)),
                         [(0, 0), (BIT, 1), (10 * BIT, 0), (41 * BIT // 4, 1)])
        for after in (10.5, 0):
            with self.assertRaises(ValueError):
                self.format.encode(Cut(0x53, after))
        self.assertEqual(self.format.encode(Cut(0x53, 10)), self.format.encode(0x53))

    def test_a_cut_shows_in_the_drift(self):
        # The third data bit is low for three quarters, so for its middle too. The rest is high.
        frame, = self.format.decode(self.format.encode(Cut(0x53, 3.75)))
        self.assertEqual((frame.value, frame.drift_ps), (0xFB, -BIT // 4))

    def test_a_short_low_is_no_byte(self):
        self.assertEqual(found(self.format, [(0, 0), (BIT // 4, 1)]), [(None, "glitch")])
        # With a real byte right after it
        changes = [(0, 0), (BIT // 4, 1), *self.format.encode(0x53, BIT)]
        self.assertEqual(found(self.format, changes), [(None, "glitch"), (0x53, None)])

    def test_a_missing_second_stop_bit(self):
        changes = Format(10_000).encode(b"\x53\x53")
        self.assertEqual(found(Format(10_000, stops=2), changes), [(0x53, "stop"), (0x53, None)])

    def test_the_drift_is_that_of_the_rate(self):
        # The last edge of 00 is 9 bits after the first: 2 % too long, 18 % of a bit.
        for baud, drift in ((9_800, 9 * 10**12 / 9_800 - 9 * BIT), (10_200, -17_647_059)):
            frame, = self.format.decode(Format(baud).encode(0))
            self.assertEqual((frame.value, frame.error), (0, None))
            self.assertAlmostEqual(frame.drift_ps, drift, delta=1)


class DecoderTest(unittest.TestCase):
    def test_the_drift_is_the_worst_one(self):
        changes = Format(10_000).encode(0x55)
        changes[3] = (changes[3][0] + BIT // 4, changes[3][1])
        frame, = Format(10_000).decode(changes)
        self.assertEqual((frame.value, frame.drift_ps), (0x55, BIT // 4))

    def test_a_change_at_the_time_of_a_sample_counts(self):
        frame, = Format(10_000).decode([(0, 0), (BIT * 3 // 2, 1)])
        self.assertEqual(frame.value, 0xFF)

    def test_the_end_of_a_recording(self):
        format = Format(10_000)
        changes = edges("0110010101")
        middle = 19 * BIT // 2  # of the stop bit
        self.assertEqual(found(format, changes, middle - 1), [])
        self.assertEqual(found(format, changes, middle), [(0x53, None)])
        self.assertEqual(found(format, changes), [(0x53, None)])

    def test_piece_by_piece(self):
        decoder = Decoder(10_000)
        self.assertIsNone(decoder.due_ps)
        for change in edges("0110010101"):
            self.assertEqual(decoder.feed(*change), [])
            self.assertEqual(decoder.due_ps, 19 * BIT // 2)
        self.assertEqual(decoder.until(9 * BIT), [])
        self.assertEqual([frame.value for frame in decoder.until(decoder.due_ps)], [0x53])
        self.assertIsNone(decoder.due_ps)

    def test_a_line_that_is_low_at_first(self):
        # Without a falling edge there is no start bit.
        decoder = Decoder(10_000, level=0)
        self.assertEqual(decoder.feed(50 * BIT, 1), [])
        self.assertEqual(decoder.until(), [])
        self.assertEqual(decoder.feed(60 * BIT, 0), [])
        self.assertEqual([frame.error for frame in decoder.until()], ["break"])

    def test_a_released_line_is_high(self):
        self.assertEqual(found(Format(10_000), [(0, 0), (9 * BIT, None)]), [(0x00, None)])

    def test_time_doesnt_go_back(self):
        decoder = Decoder(10_000)
        decoder.feed(10, 0)
        for wrong in (9, 10.5):
            with self.assertRaises(ValueError):
                decoder.feed(wrong, 1)
            with self.assertRaises(ValueError):
                decoder.until(wrong)


class ArgumentTest(unittest.TestCase):
    def test_formats_that_dont_exist(self):
        for settings in (dict(bits=4), dict(bits=10), dict(bits=8.0), dict(parity="mark"),
                         dict(bits=9, parity="even"), dict(stops=0), dict(stops=1.5),
                         dict(msb_first=1), dict(baud=0), dict(baud=-1), dict(baud="9600"),
                         dict(baud=float("nan")), dict(baud=float("inf")), dict(baud=True)):
            with self.subTest(settings), self.assertRaises(ValueError):
                Format(**{"baud": 9600, **settings})

    def test_data_that_cant_be_sent(self):
        for data in (256, -1, [1, 256], BadStop(256), Break(0), Gap(-1)):
            with self.subTest(data), self.assertRaises(ValueError):
                Format(9600).encode(data)
        for data in ("text", None, True, 1.5, (1, 2), [(0, 1)]):
            with self.subTest(data), self.assertRaises(TypeError):
                Format(9600).encode(data)
        with self.assertRaisesRegex(ValueError, "7 bits"):
            Format(9600, bits=7).encode(0x80)
        for start in (-1, 0.5):
            with self.assertRaises(ValueError):
                Format(9600).encode(0, start)


if __name__ == "__main__":
    unittest.main()
