"""Results that hold whatever any manual says, checked against Python's integers."""

import random
import unittest

from f2mc8emu.testing import Cpu, run_code

ROLC, RORC = 0x02, 0x03
MULU, DIVU = 0x01, 0x11
CMP_D8, ADDC_D8, SUBC_D8 = 0x14, 0x24, 0x34
CMP_A, ADDC_A, SUBC_A = 0x12, 0x22, 0x32
CMPW, ADDCW, SUBCW = 0x13, 0x23, 0x33
DAA, DAS = 0x84, 0x94


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def flags(cpu):
    return {name: getattr(cpu, name) for name in "hnzvc"}


def expected_flags(op, left, right, carry, bits):
    """Flags of left + right + carry, or of left - right - carry."""
    sign = 1 if op == "+" else -1
    result = left + sign * (right + carry)
    whole = signed(left, bits) + sign * (signed(right, bits) + carry)
    low = left % 16 + sign * (right % 16 + carry)
    value = result % (1 << bits)
    return value, {
        "h": int(not 0 <= low < 16),
        "n": int(signed(value, bits) < 0),
        "z": int(value == 0),
        "v": int(not -(1 << (bits - 1)) <= whole < 1 << (bits - 1)),
        "c": int(not 0 <= result < 1 << bits),
    }


def bcd(number):
    return number // 10 * 16 + number % 10


class ArithmeticTest(unittest.TestCase):
    def setUp(self):
        self.cpu = Cpu()

    def test_multiply_all_pairs(self):
        code = bytes([MULU])
        for left in range(256):
            for right in range(256):
                run_code(self.cpu, code, a=0x5A00 | left, t=0xA500 | right)
                self.assertEqual(self.cpu.a, left * right, (left, right))
                self.assertEqual(self.cpu.t, 0xA500 | right)

    def test_quotient_times_divisor_plus_remainder(self):
        rng = random.Random(2)
        edges = [0, 1, 2, 3, 0xFF, 0x100, 0x101, 0x7FFF, 0x8000, 0x8001, 0xFFFE, 0xFFFF]
        pairs = [(t, a) for t in edges for a in edges if a]
        pairs += [(rng.randrange(0x10000), rng.randrange(1, 0x10000)) for _ in range(20000)]
        pairs += [(rng.randrange(0x10000), rng.randrange(1, 0x200)) for _ in range(20000)]
        for dividend, divisor in pairs:
            run_code(self.cpu, bytes([DIVU]), t=dividend, a=divisor, z=1)
            quotient, remainder = self.cpu.a, self.cpu.t
            self.assertEqual(quotient * divisor + remainder, dividend, (dividend, divisor))
            self.assertLess(remainder, divisor)
            self.assertEqual(self.cpu.z, 0)

    def test_byte_add_then_subtract(self):
        """All 131,072 sums, with their flags, and back again."""
        cpu = self.cpu
        for carry in (0, 1):
            for left in range(256):
                for right in range(256):
                    where = (left, right, carry)
                    value, wanted = expected_flags("+", left, right, carry, 8)
                    run_code(cpu, bytes([ADDC_D8, right]), a=0x7700 | left, c=carry)
                    self.assertEqual((cpu.a, flags(cpu)), (0x7700 | value, wanted), where)
                    carry_out = cpu.c
                    cpu.c = carry
                    run_code(cpu, bytes([SUBC_D8, right]))
                    # What was added comes off again, and borrows if it carried.
                    self.assertEqual((cpu.a, cpu.c), (0x7700 | left, carry_out), where)

    def test_byte_subtract(self):
        cpu = self.cpu
        for carry in (0, 1):
            for left in range(256):
                for right in range(256):
                    value, wanted = expected_flags("-", left, right, carry, 8)
                    run_code(cpu, bytes([SUBC_D8, right]), a=left, c=carry)
                    self.assertEqual((cpu.a, flags(cpu)), (value, wanted), (left, right, carry))

    def test_bytes_of_t_and_a(self):
        rng = random.Random(3)
        for _ in range(10000):
            a, t, carry = rng.randrange(0x10000), rng.randrange(0x10000), rng.randrange(2)
            for code, op in ((ADDC_A, "+"), (SUBC_A, "-")):
                value, wanted = expected_flags(op, t & 0xFF, a & 0xFF, carry, 8)
                run_code(self.cpu, bytes([code]), a=a, t=t, c=carry)
                self.assertEqual((self.cpu.a, self.cpu.t), (a & 0xFF00 | value, t))
                self.assertEqual(flags(self.cpu), wanted, (code, a, t, carry))

    def test_word_add_then_subtract(self):
        rng = random.Random(4)
        edges = [0, 1, 0x0F, 0x10, 0xFF, 0x100, 0x7FFF, 0x8000, 0x8001, 0xFFFF]
        pairs = [(t, a) for t in edges for a in edges]
        pairs += [(rng.randrange(0x10000), rng.randrange(0x10000)) for _ in range(20000)]
        cpu = self.cpu
        for t, a in pairs:
            for carry in (0, 1):
                where = (t, a, carry)
                value, wanted = expected_flags("+", t, a, carry, 16)
                run_code(cpu, bytes([ADDCW]), a=a, t=t, c=carry)
                self.assertEqual((cpu.a, cpu.t, flags(cpu)), (value, t, wanted), where)
                carry_out = cpu.c
                # sum - a - carry gives t back.
                run_code(cpu, bytes([SUBCW]), t=cpu.a, a=a, c=carry)
                self.assertEqual((cpu.a, cpu.c), (t, carry_out), where)
                value, wanted = expected_flags("-", t, a, carry, 16)
                run_code(cpu, bytes([SUBCW]), a=a, t=t, c=carry)
                self.assertEqual((cpu.a, flags(cpu)), (value, wanted), where)

    def test_compare_is_subtract_without_a_result(self):
        cpu = self.cpu
        for left in range(256):
            for right in range(256):
                run_code(cpu, bytes([SUBC_D8, right]), a=left, c=0)
                wanted = flags(cpu)
                # The carry before it must not matter.
                run_code(cpu, bytes([CMP_D8, right]), a=left, c=right & 1)
                self.assertEqual((cpu.a, flags(cpu)), (left, wanted), (left, right))
        rng = random.Random(5)
        for _ in range(20000):
            a, t = rng.randrange(0x10000), rng.randrange(0x10000)
            for compare, subtract in ((CMP_A, SUBC_A), (CMPW, SUBCW)):
                run_code(cpu, bytes([subtract]), a=a, t=t, c=0)
                wanted = flags(cpu)
                run_code(cpu, bytes([compare]), a=a, t=t, c=rng.randrange(2))
                self.assertEqual((cpu.a, cpu.t, flags(cpu)), (a, t, wanted), (compare, a, t))

    def test_decimal_add_and_subtract(self):
        cpu = self.cpu
        for left in range(100):
            for right in range(100):
                for carry in (0, 1):
                    where = (left, right, carry)
                    total = left + right + carry
                    run_code(cpu, bytes([ADDC_D8, bcd(right), DAA]), a=bcd(left), c=carry)
                    self.assertEqual((cpu.a, cpu.c), (bcd(total % 100), total // 100), where)
                    self.assertEqual((cpu.n, cpu.z), (cpu.a >> 7, int(cpu.a == 0)), where)
                    total = left - right - carry
                    run_code(cpu, bytes([SUBC_D8, bcd(right), DAS]), a=bcd(left), c=carry)
                    self.assertEqual((cpu.a, cpu.c), (bcd(total % 100), int(total < 0)), where)
                    self.assertEqual((cpu.n, cpu.z), (cpu.a >> 7, int(cpu.a == 0)), where)

    def test_nine_rotations_come_back(self):
        cpu = self.cpu
        for value in range(256):
            for carry in (0, 1):
                for code, left in ((ROLC, True), (RORC, False)):
                    bits = carry << 8 | value
                    cpu.a, cpu.c = 0x3C00 | value, carry
                    for turn in range(9):
                        # The nine bits C and AL as one ring.
                        if left:
                            bits = (bits << 1 | bits >> 8) & 0x1FF
                        else:
                            bits = bits >> 1 | (bits & 1) << 8
                        run_code(cpu, bytes([code]))
                        self.assertEqual((cpu.c << 8 | cpu.a & 0xFF), bits, (value, turn))
                        self.assertEqual((cpu.n, cpu.z), (cpu.a >> 7 & 1, int(cpu.a & 0xFF == 0)))
                    self.assertEqual((cpu.a, cpu.c), (0x3C00 | value, carry))


if __name__ == "__main__":
    unittest.main()
