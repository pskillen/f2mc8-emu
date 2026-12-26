"""Flash as MN702-00009 p. 535-592 and 002-04627 p. 89 describe it, for a bench without a program.

Written from these pages before the emulator's code and its own tests were read.
"""

import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench

US = 1_000_000  # ps
RDYIRQ, RDY, WRE, SSEN = 0x20, 0x10, 0x02, 0x01
PGMEND, PGMTO, ERSEND, ERSTO = 0x40, 0x10, 0x04, 0x01
CERS, ESPS, SERS, PGMS, HANG = 0x10, 0x08, 0x04, 0x02, 0x01
# Enough of a chip that a reset finds a mode byte and a start, and code to stay in: BRA to itself.
START = {0xFFFD: bytes([0x00, 0x90, 0x00]), 0x9000: bytes([0x60, 0xFE])}


def bench_with(image=None, **settings):
    whole = dict(START)
    whole.update(image or {})
    return Bench(image=whole, **settings)


class Case(unittest.TestCase):
    def open(self, bench, enable=0x07, swap=0):
        bench.write("FSR", WRE | swap)
        bench.write("SWRE0", enable)

    def unlock(self, b, u):
        b.write(u << 12 | 0x0AAA, 0xAA)
        b.write(u << 12 | 0x0554, 0x55)

    def program(self, b, u, addr, value):
        self.unlock(b, u)
        b.write(u << 12 | 0x0AAA, 0xA0)
        b.write(addr, value)

    def erase(self, b, u, *sectors):
        self.unlock(b, u)
        b.write(u << 12 | 0x0AAA, 0x80)
        self.unlock(b, u)
        for sector in sectors:
            b.write(sector, 0x30)

    def erase_chip(self, b, u=8):
        self.unlock(b, u)
        b.write(u << 12 | 0x0AAA, 0x80)
        self.unlock(b, u)
        b.write(u << 12 | 0x0AAA, 0x10)

    def finish(self, b, ms=10_000):
        b.idle(cycles=2)                               # p. 566: RDY isn't 0 before
        limit = b.time_ps + ms * 1_000_000_000
        while not b.read("FSR") & RDY:
            self.assertLess(b.time_ps, limit)
            b.idle(ms=1)


class Commands(Case):
    def test_each_nibble_of_a_bank_carries_its_commands(self):
        """P. 539: U is a sector's upper four bits: 1 in the lower bank, 8 to F in the upper."""
        for u, addr in [(1, 0x1000), (1, 0x1FFF), *((u, 0x8123) for u in range(8, 16))]:
            with self.subTest(u=u, addr=hex(addr)):
                b = bench_with()
                self.open(b)
                self.program(b, u, addr, 0x3C)
                b.idle(ms=1)
                self.assertEqual(b.read(addr), 0x3C)

    def test_a_program_command_writes_one_byte_and_ends(self):
        """P. 551: one byte only; p. 550: then the read/reset state."""
        b = bench_with()
        self.open(b)
        self.program(b, 1, 0x1200, 0x00)
        b.idle(ms=1)
        with self.assertRaises(StopError):
            b.write(0x1201, 0x00)

    def test_the_bypass(self):
        """P. 539, 558: 20 enters, A0 with a byte programs, 90 and anything leaves."""
        b = bench_with()
        self.open(b)
        self.unlock(b, 1)
        b.write(0x1AAA, 0x20)
        for n in range(3):
            b.write(0x1000, 0xA0)
            b.write(0x1300 + n, 0x40 + n)
            b.idle(ms=1)
        b.write(0x1000, 0x90)
        b.write(0x1000, 0x00)
        self.assertEqual([b.read(0x1300 + n) for n in range(3)], [0x40, 0x41, 0x42])
        self.program(b, 1, 0x1303, 0x43)
        b.idle(ms=1)
        self.assertEqual(b.read(0x1303), 0x43)

    def test_a_reset_command_begins_anew(self):
        """P. 539, 550."""
        b = bench_with()
        self.open(b)
        self.unlock(b, 1)
        b.write(0x1000, 0xF0)
        self.program(b, 1, 0x1200, 0x5A)
        b.idle(ms=1)
        self.assertEqual(b.read(0x1200), 0x5A)

    def test_only_zeros_can_be_programmed_so_two_writes_and(self):
        """P. 551: bits go from 1 to 0 only."""
        b = bench_with()
        self.open(b)
        self.program(b, 1, 0x1200, 0xF5)
        b.idle(ms=1)
        self.program(b, 1, 0x1200, 0x35)
        b.idle(ms=1)
        self.assertEqual(b.read(0x1200), 0x35)

    def test_nothing_is_written_without_wre_or_with_a_closed_sector(self):
        """P. 567, 569, 570."""
        for fsr, swre, u, addr in [(0, 7, 1, 0x1200), (WRE, 4, 1, 0x1200), (WRE, 3, 8, 0x8200),
                                   (WRE, 1, 1, 0x1200), (WRE, 2, 1, 0x1900)]:
            with self.subTest(fsr=fsr, swre=swre):
                b = bench_with()
                b.machine.note("flash-ignored")
                b.write("FSR", fsr)
                b.write("SWRE0", swre)
                self.program(b, u, addr, 0x00)
                b.idle(ms=1)
                self.assertTrue(b.read("FSR") & RDY)
                self.assertNotEqual(b.machine.notes.get("flash-ignored", 0), 0)
                b2 = b.machine
                self.assertFalse(b2.assumed.get(53, 0))


class SectorLocks(Case):
    def test_a_zero_closes_a_sector_until_a_reset(self):
        """P. 569, 570, figure 26.8-2: also one that was never open (SA1E there)."""
        b = bench_with()
        b.machine.note("flash-ignored")
        b.write("FSR", WRE)
        b.write("SWRE0", 0x03)              # closes SA2 without having opened it
        b.write("SWRE0", 0x07)
        self.program(b, 8, 0x8200, 0x00)
        b.idle(ms=1)
        self.assertEqual(b.machine.notes.get("flash-ignored", 0) > 0, True)
        b.reset("pin")
        b.write("FSR", WRE)
        b.write("SWRE0", 0x07)
        self.program(b, 8, 0x8200, 0x00)
        b.idle(ms=1)
        self.assertEqual(b.read(0x8200), 0x00)

    def test_a_reset_clears_the_register(self):
        """P. 569."""
        for cause in ("power-on", "low-voltage", "pin", "watchdog", "software"):
            with self.subTest(cause):
                b = bench_with()
                self.open(b)
                b.reset(cause)
                self.assertEqual(b.read("SWRE0") & 7, 0)
                self.assertEqual(b.read("FSR"), RDY)
                self.assertEqual(b.read("FSR2"), 0)
                self.assertEqual(b.read("FSR3"), 0)
                self.assertEqual(b.read("FSR4"), 0)


class Status(Case):
    def test_rdy_falls_two_cycles_after_the_command(self):
        """P. 566."""
        for command in ("program", "erase"):
            with self.subTest(command):
                b = bench_with()
                self.open(b)
                if command == "program":
                    self.program(b, 1, 0x1200, 0x00)
                else:
                    self.erase(b, 1, 0x1000)
                self.assertTrue(b.read("FSR") & RDY)
                b.idle(cycles=1)
                self.assertTrue(b.read("FSR") & RDY)
                b.idle(cycles=1)
                self.assertFalse(b.read("FSR") & RDY)

    def test_flags_of_a_program(self):
        """P. 542-548, 574, figure 26.8-3."""
        b = bench_with()
        b.write("SYCC", 0x18)                         # p. 571: PGMS wants a cycle of 1 us or less
        self.open(b)
        self.program(b, 1, 0x1200, 0x7F)
        b.idle(cycles=2)
        self.assertEqual(b.read("FSR3"), PGMS)
        first, second, third = (b.read(0x1200) for _ in range(3))
        self.assertEqual(first & 0x80, 0x80)          # the opposite of the 0 to be written
        self.assertEqual((first ^ second) & 0x40, 0x40)
        self.assertEqual((second ^ third) & 0x40, 0x40)
        self.assertEqual(first & 0x2C, 0)             # DQ5, DQ3 and DQ2
        self.assertEqual(b.read("FSR2"), 0)
        self.finish(b)
        self.assertEqual(b.read(0x1200), 0x7F)
        self.assertEqual(b.read("FSR") & 0x30, 0x30)
        self.assertEqual(b.read("FSR2"), PGMEND)
        self.assertEqual(b.read("FSR3"), 0)

    def test_flags_of_an_erase(self):
        """P. 542-548, 574, figure 26.8-5."""
        b = bench_with({0x1000: bytes(0x800), 0x1800: bytes([0xFF, 0xFB, 0x04, 0x00])})
        self.open(b)
        self.erase(b, 1, 0x1000)
        b.idle(cycles=2)
        self.assertEqual(b.read("FSR3"), SERS)
        reads = [b.read(0x1000) for _ in range(4)]
        for one, next_one in zip(reads, reads[1:]):
            self.assertEqual((one ^ next_one) & 0x44, 0x44)
        self.assertEqual([r & 0xA8 for r in reads], [0] * 4)      # DQ7, DQ5 and DQ3: still waiting
        b.idle(cycles=20)                                         # 88 us in all
        self.assertEqual(b.read(0x1000) & 0xA8, 0x08)
        for n, byte in enumerate([0xFF, 0xFB, 0x04, 0x00]):  # p. 548: DQ2 elsewhere is the data's
            self.assertEqual(b.read(0x1800 + n) & 0x04, byte & 0x04)
            self.assertEqual(b.read(0x1800 + n) & 0x04, byte & 0x04)
        self.assertEqual(b.read(0x8200 - 0x200 + 0x1000), 0x60)   # the other bank reads as ever
        self.finish(b)
        self.assertEqual({b.read(0x1000 + n) for n in range(0x800)}, {0xFF})
        self.assertEqual(b.read("FSR2"), ERSEND)
        self.assertEqual(b.read("FSR3"), 0)

    def test_flags_are_cleared_by_zero_only(self):
        """P. 563-566: a 1 does nothing, and a bit instruction reads 1."""
        b = bench_with()
        self.open(b)
        self.assertEqual(b.read("FSR2", rmw=True), 0x55)
        self.assertEqual(b.read("FSR", rmw=True) & RDYIRQ, RDYIRQ)
        self.assertEqual(b.read("FSR4", rmw=True), 0x50)
        b.write("FSR2", 0x55)
        b.write("FSR", WRE | RDYIRQ)
        self.assertEqual(b.read("FSR2"), 0)
        self.assertEqual(b.read("FSR") & RDYIRQ, 0)
        self.program(b, 1, 0x1200, 0x00)
        b.idle(ms=1)
        b.write("FSR2", 0xFF)
        self.assertEqual(b.read("FSR2"), 0xFF & ~(PGMTO | ERSEND | ERSTO))
        b.write("FSR2", 0xAA & ~PGMEND)
        self.assertEqual(b.read("FSR2"), 0xAA)

    def test_the_request(self):
        """P. 563-566 and 002-04627 p. 56: request 23 while a flag and its enable are 1."""
        for register, enable in (("FSR", 0x04), ("FSR2", 0x80)):
            with self.subTest(register):
                b = bench_with()
                self.open(b)
                b.write(register, enable | (WRE if register == "FSR" else 0))
                self.program(b, 1, 0x1200, 0x00)
                b.idle(cycles=3)
                self.assertNotIn(23, b.requests)
                b.idle(ms=1)
                self.assertIn(23, b.requests)
                b.write(register, WRE if register == "FSR" else 0)
                self.assertNotIn(23, b.requests)

    def test_a_one_over_a_zero(self):
        """P. 546, 551, 563, 564, 571 and figure 26.8-4."""
        b = bench_with()
        b.write("SYCC", 0x18)                         # p. 571
        self.open(b)
        self.program(b, 1, 0x1200, 0x0F)
        b.idle(ms=1)
        self.program(b, 1, 0x1200, 0xF1)
        b.idle(ms=1)
        first, second = b.read(0x1200), b.read(0x1200)
        self.assertEqual(first & 0xA0, 0x20)          # DQ7 still the opposite of a 1, DQ5
        self.assertEqual((first ^ second) & 0x40, 0x40)
        self.assertEqual(b.read("FSR") & RDY, 0)
        self.assertEqual(b.read("FSR3"), PGMS | HANG)
        self.assertEqual(b.read("FSR2"), PGMTO)       # and PGMEND has gone, p. 563
        b.write(0x1000, 0xF0)
        self.assertEqual(b.read("FSR") & RDY, RDY)
        self.assertEqual(b.read("FSR3"), 0)
        self.assertEqual(b.read("FSR2"), PGMTO)
        self.assertEqual(b.read(0x1200) & 0xF0, 0)    # p. 551: a 0 stays 0
        self.program(b, 1, 0x1201, 0x12)
        b.idle(ms=1)
        self.assertEqual(b.read(0x1201), 0x12)

    def test_a_chip_erase(self):
        """P. 540, 553, 571 and figure 26.8-12."""
        b = bench_with({0x1000: b"\0" * 16, 0xFFBC: bytes([0x14, 0x10])})
        self.open(b)
        self.erase_chip(b)
        b.idle(cycles=2)
        self.assertEqual(b.read("FSR3"), CERS)
        self.finish(b, ms=100_000)
        self.assertEqual(b.read("FSR4"), 0x40)
        self.assertEqual({b.read(a) for a in (0x1000, 0x17FF, 0x1FFF, 0x8000, 0x9000, 0xFFFF)},
                         {0xFF})

    def test_a_chip_erase_wants_every_sector_open(self):
        """P. 540, 553."""
        for enable in (0x03, 0x05, 0x06):
            with self.subTest(enable):
                b = bench_with()
                b.machine.note("flash-ignored")
                self.open(b, enable)
                self.erase_chip(b, 1 if enable == 3 else 8)
                b.idle(cycles=3)
                self.assertEqual(b.read("FSR") & RDY, RDY)
                self.assertEqual(b.read(0x9000), 0x60)


class Times(Case):
    def measure(self, b, start):
        begun = b.time_ps
        start(b)
        b.idle(cycles=3)
        while not b.read("FSR") & RDY:
            b.idle(cycles=1)
        return (b.time_ps - begun) / US

    def test_a_byte(self):
        """002-04627 p. 89. RDY can be read only at the end of a cycle of 4 us."""
        for times, us in (("typical", 17), ("slowest", 272)):
            with self.subTest(times):
                b = bench_with(flash_times=times)
                self.open(b)
                took = self.measure(b, lambda b: self.program(b, 1, 0x1200, 0x00))
                self.assertGreaterEqual(took, us)
                self.assertLessEqual(took, us + 4)

    def test_sectors_that_hold_00_and_whether_they_add_up(self):
        """002-04627 p. 89: 0.3 s and 1.6 s for 2 KB, 0.6 s and 3.1 s for 32 KB; 35 us (p. 554)."""
        for times, sector, byte in (("typical", 0.3e6, 17), ("slowest", 1.6e6, 272)):
            with self.subTest(times):
                b = bench_with({0x1000: bytes(0x1000)}, flash_times=times)
                self.open(b)
                self.erase(b, 1, 0x1000, 0x1800)
                begun = b.time_ps
                b.idle(ms=1)
                while not b.read("FSR") & RDY:
                    b.idle(ms=1)
                took = (b.time_ps - begun) / US
                self.assertGreaterEqual(took, 2 * sector + 35)
                # The bytes are written to 00 first (assumption 51), and this looks each ms.
                self.assertLessEqual(took, 2 * (sector + 2048 * byte) + 35 + 1100)

    def test_the_wait_for_more_sectors(self):
        """P. 554: 35 us after the last code, not the first; later ones are ignored."""
        b = bench_with({0x1000: bytes(0x1000)})
        b.machine.note("flash-ignored")
        self.open(b)
        self.erase(b, 1, 0x1000)
        b.idle(cycles=8)                       # 32 us
        self.assertEqual(b.read(0x1000) & 0x08, 0)
        b.write(0x1000, 0x30)                  # begins the wait again
        b.idle(cycles=8)
        self.assertEqual(b.read(0x1000) & 0x08, 0)
        b.write(0x1800, 0x30)
        b.idle(cycles=8)
        self.assertEqual(b.read(0x1000) & 0x08, 0)
        b.idle(cycles=2)
        self.assertEqual(b.read(0x1000) & 0x08, 0x08)
        self.finish(b)
        self.assertEqual((b.read(0x1000), b.read(0x1800)), (0xFF, 0xFF))

        b = bench_with({0x1000: bytes(0x1000)})
        b.machine.note("flash-ignored")
        self.open(b)
        self.erase(b, 1, 0x1000)
        b.idle(cycles=10)
        b.write(0x1800, 0x30)                  # too late
        self.assertGreater(b.machine.notes.get("flash-ignored", 0), 0)
        self.finish(b)
        self.assertEqual((b.read(0x1000), b.read(0x1800)), (0xFF, 0x00))


class Swap(Case):
    def test_the_last_2_kb_and_sa1_change_places(self):
        """P. 567 and figure 26.8-1. The bank goes with the bytes: SA1 is the lower one."""
        b = bench_with({0x1800: b"\x11", 0x1FFE: b"\x90\x10", 0xF800: b"\x22"})
        self.assertEqual((b.read(0x1800), b.read(0xF800)), (0x11, 0x22))
        b.write("FSR", SSEN)
        self.assertEqual((b.read(0x1800), b.read(0xF800)), (0x22, 0x11))
        self.assertEqual((b.read(0xFFFE), b.read(0xFFFF)), (0x90, 0x10))
        self.assertEqual((b.read(0x1000), b.read(0xF7FF)), (0xFF, 0xFF))
        b.write("FSR", 0)
        self.assertEqual((b.read(0x1800), b.read(0xF800)), (0x11, 0x22))

    def test_an_erase_of_sa2_with_the_swap_leaves_sa1(self):
        """P. 559, 567: that is what the swap is for, vectors in SA1 stay readable meanwhile."""
        b = bench_with({0x1800: bytes(range(256)), 0x1FFE: b"\x90\x10", 0xF800: b"\x22" * 16})
        self.open(b, swap=SSEN)
        self.erase(b, 8, 0x8000)
        b.idle(ms=1)
        self.assertFalse(b.read("FSR") & RDY)
        self.assertEqual((b.read(0xFFFE), b.read(0xFFFF), b.read(0xF805)), (0x90, 0x10, 0x05))
        self.finish(b)
        self.assertEqual(b.read(0x1800), 0xFF)         # SA2's part, seen there
        self.assertEqual(b.read(0x9000), 0xFF)
        b.write("FSR", 0)
        self.assertEqual((b.read(0x1805), b.read(0xF800)), (0x05, 0xFF))

    def test_the_swap_needs_every_sector_open(self):
        """P. 570."""
        for enable in (0x03, 0x04, 0x05, 0x06):
            with self.subTest(enable):
                b = bench_with()
                b.machine.note("flash-ignored")
                self.open(b, enable, SSEN)
                self.program(b, 8, 0x8200, 0x00)
                b.idle(cycles=3)
                self.assertTrue(b.read("FSR") & RDY)

    def test_a_reset_takes_the_vector_from_sa2(self):
        """P. 566: SSEN is 0 after a reset; p. 62: then the vector is read."""
        for cause in ("power-on", "low-voltage", "pin", "watchdog", "software"):
            with self.subTest(cause):
                b = bench_with({0x1FFE: b"\x10\x10"})
                b.write("FSR", SSEN)
                self.assertEqual(b.read(0xFFFE), 0x10)
                b.reset(cause)
                self.assertEqual(b.machine.reg.pc, 0x9000)
                self.assertEqual(b.read("FSR") & SSEN, 0)


class Resets(Case):
    CAUSES = ("power-on", "low-voltage", "pin", "watchdog", "software")

    def test_in_a_program(self):
        """P. 551: only the byte at the address is in doubt."""
        for cause in self.CAUSES:
            for kind, value in (("old", 0xF3), ("erased", 0xFF), ("intended", 0x31)):
                with self.subTest(cause=cause, kind=kind):
                    b = bench_with({0x1200: b"\xA5\xF3\x5A"})
                    self.open(b)
                    self.program(b, 1, 0x1201, 0x31)
                    b.idle(cycles=2)
                    b.reset(cause, unknown=kind)
                    self.assertEqual(b.read("FSR") & (RDY | RDYIRQ), RDY)
                    self.assertEqual([b.read(0x1200 + n) for n in range(3)], [0xA5, value, 0x5A])

    def test_in_an_erase(self):
        """P. 554: the sectors that were named, and no other."""
        for cause in self.CAUSES:
            for kind, value in (("old", 0x33), ("erased", 0xFF), ("intended", 0xFF)):
                for wait in (2, 5_000):
                    with self.subTest(cause=cause, kind=kind, wait=wait):
                        b = bench_with({0x1000: b"\x33" * 0x800, 0x1800: b"\x44" * 0x800})
                        self.open(b)
                        self.erase(b, 1, 0x1000)
                        b.idle(cycles=wait)
                        b.reset(cause, unknown=kind)
                        self.assertEqual((b.read(0x1000), b.read(0x17FF)), (value, value))
                        self.assertEqual((b.read(0x1800), b.read(0x1FFF)), (0x44, 0x44))
                        # P. 554: erase it again, and it is well.
                        self.open(b)
                        self.erase(b, 1, 0x1000)
                        self.finish(b)
                        self.program(b, 1, 0x1000, 0x12)
                        b.idle(ms=1)
                        self.assertEqual((b.read(0x1000), b.read(0x1001)), (0x12, 0xFF))

    def test_a_hang_and_a_sequence_and_the_bypass_end(self):
        """P. 550, 558."""
        b = bench_with({0x1200: b"\x00"})
        self.open(b)
        self.program(b, 1, 0x1200, 0xFF)
        b.idle(ms=1)
        self.assertEqual(b.read("FSR3") & HANG, HANG)
        b.reset("pin")
        self.assertEqual((b.read("FSR"), b.read("FSR2"), b.read("FSR3")), (RDY, 0, 0))
        self.open(b)
        self.unlock(b, 1)
        b.write(0x1AAA, 0x20)
        b.reset("software")
        self.open(b)
        self.program(b, 1, 0x1300, 0x77)
        b.idle(ms=1)
        self.assertEqual(b.read(0x1300), 0x77)
        self.unlock(b, 1)
        b.reset("pin")
        self.open(b)
        with self.assertRaises(StopError):
            b.write(0x1AAA, 0xA0)

    def test_a_reset_after_the_end_harms_nothing(self):
        b = bench_with({0x1200: b"\xF3"})
        self.open(b)
        self.program(b, 1, 0x1200, 0x31)
        b.idle(ms=1)
        b.reset("power-on", unknown="old")
        self.assertEqual(b.read(0x1200), 0x31)


class Stored(Case):
    TRIM = {0xFFBB: bytes([0xF0, 0xF4, 0xF0]), 0xFFBE: b"\xA5\x97"}     # bits 7 to 5 mean nothing

    def test_every_reset_loads_the_registers(self):
        """P. 582-588."""
        b = bench_with(self.TRIM)
        for cause in (None, "pin", "software", "watchdog", "low-voltage", "power-on"):
            with self.subTest(cause):
                if cause:
                    b.write("CRTL", 0x11)
                    b.reset(cause)
                got = [b.read(name) for name in ("CRTDA", "CRTH", "CRTL", "WDTH", "WDTL")]
                self.assertEqual(got, [0x10, 0x14, 0x10, 0xA5, 0x97])

    def test_what_the_program_has_written_counts_after_the_next_reset(self):
        """P. 582, 591."""
        b = bench_with({0xFFBB: bytes([0x1F, 0x1F, 0x1F, 0xFF, 0xFF])},
                       factory_trim=(0x1F, 0x1F, 0x1F))
        self.open(b)
        for n, value in enumerate((0x10, 0x14, 0x12, 0xA5, 0x96)):
            self.program(b, 0xF, 0xFFBB + n, value)
            b.idle(ms=1)
        self.assertEqual(b.read("WDTL"), 0xFF)
        self.assertEqual(b.read("CRTH"), 0x1F)
        b.reset("pin")
        got = [b.read(name) for name in ("CRTDA", "CRTH", "CRTL", "WDTH", "WDTL")]
        self.assertEqual(got, [0x10, 0x14, 0x12, 0xA5, 0x96])

    def test_an_erased_id_starts_the_hardware_watchdog(self):
        """P. 588, 591: anything but A596 and A597 does, and erasing SA2 takes the ID with it."""
        b = bench_with({**self.TRIM, 0xFFBE: b"\xA5\x96"})
        self.open(b, swap=0)
        self.erase(b, 8, 0x8000)
        self.finish(b)
        for n, value in ((0xFFBB, 0x10), (0xFFBC, 0x14), (0xFFBD, 0x10), (0xFFFD, 0),
                         (0xFFFE, 0x90), (0xFFFF, 0)):
            self.program(b, 0xF, n, value)
            b.idle(ms=1)
        b.reset("pin")
        self.assertEqual((b.read("WDTH"), b.read("WDTL")), (0xFF, 0xFF))
        with self.assertRaises(StopError) as caught:
            b.idle(ms=2_000)
        self.assertEqual(caught.exception.stop.reason, "reset")


class Program(unittest.TestCase):
    """With real code: a word store, and a snapshot in the middle."""

    def test_a_snapshot_in_mid_erase_goes_on_the_same(self):
        b = bench_with({0x1000: bytes(0x800)}, unknown_flash="changing")
        m = b.machine
        case = Case()
        case.open(b)
        case.erase(b, 1, 0x1000)
        b.idle(ms=100)
        shot = m.snapshot()
        b.idle(ms=250)
        end = (b.read(0x1000), b.read("FSR"), b.read("FSR2"), b.time_ps)
        m.restore(shot)
        self.assertFalse(b.read("FSR") & RDY)
        b.idle(ms=250)
        self.assertEqual((b.read(0x1000), b.read("FSR"), b.read("FSR2"), b.time_ps), end)
        self.assertEqual(end[0], 0xFF)


if __name__ == "__main__":
    unittest.main()
