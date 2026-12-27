"""Flash as a program sees it: commands, status bits, times, the swap, and what a reset leaves.

Pages are of MN702-00009 unless another document is named. Most tests give the commands
themselves, on a bench. "Program" is a chip that runs code from RAM or flash.
"""

import unittest

from f2mc8emu import FlashEvent, ImageError, Machine, StopError, UnwrittenError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

US, MS = 10**6, 10**9
UPPER, LOWER = 0x8000, 0x1000
RDYIRQ, RDY, IRQEN, WRE, SSEN = 0x20, 0x10, 0x04, 0x02, 0x01
FLASH = 23  # the request, 002-04627 p. 56
START = {0xFFBC: b"\x14\x10\xa5\x96", 0xFFFD: b"\x00\x80\x00"}
CYCLE = 250_000  # ps, of the 4 MHz machine clock that the benches here have


def erased(start, count):
    return dict.fromkeys(range(start, start + count), 0xFF)


class FlashBench(Bench):
    def __init__(self, chip="mb95f636k", *, enable=7, wre=True, image=None, **settings):
        super().__init__(chip, image=image or START, **settings)
        self.write("SYCC", 0xF8)  # main CR, not divided
        self.idle(10)
        if wre:
            self.write("FSR", WRE)
            self.write("SWRE0", enable)
        self.m = self.machine

    def give(self, *writes, **more):
        for addr, value in writes:
            self.write(addr, value, **more)

    def clear(self):
        """Clear RDYIRQ, and send the reset command without which no command follows that."""
        self.write("FSR", WRE)
        self.write(0x8000, 0xF0)

    def program(self, addr, value, bank=None, **more):
        bank = addr & 0xF000 if bank is None else bank
        self.give((bank | 0xAAA, 0xAA), (bank | 0x554, 0x55), (bank | 0xAAA, 0xA0),
                  (addr, value), **more)

    def unlock_erase(self, bank):
        self.give((bank | 0xAAA, 0xAA), (bank | 0x554, 0x55), (bank | 0xAAA, 0x80),
                  (bank | 0xAAA, 0xAA), (bank | 0x554, 0x55))

    def erase(self, *addrs):
        self.unlock_erase(addrs[0] & 0xF000)
        self.give(*((addr, 0x30) for addr in addrs))

    def wait(self, limit_ms=20_000):
        """Until RDYIRQ says that the command is done. Returns the time."""
        end = self.time_ps + limit_ms * MS
        while not self.read("FSR") & RDYIRQ:
            if self.time_ps >= end:
                raise AssertionError("the command never ended")
            self.idle(ms=(end - self.time_ps) / MS / 2000)
        return self.time_ps

    def peek(self, addr, n=1):
        return self.m.ram.peek(addr, n)


class ProgrammingTest(unittest.TestCase):
    def test_a_byte_is_there_after_its_time(self):
        """17 us and 272 us, 002-04627 p. 89."""
        for times, us in (("typical", 17), ("slowest", 272)):
            for addr in (0x9234, 0x1234, 0x1C00):
                with self.subTest(times=times, addr=hex(addr)):
                    bench = FlashBench(flash_times=times)
                    bench.program(addr, 0x5A)
                    begun = bench.time_ps
                    self.assertEqual(bench.peek(addr), b"\xff")
                    bench.run_to(begun + us * US - CYCLE)
                    self.assertFalse(bench.read("FSR") & RDYIRQ)
                    bench.idle(1)
                    self.assertEqual(bench.read("FSR"), RDYIRQ | RDY | WRE)
                    self.assertEqual(bench.read("FSR2"), 0x40)  # PGMEND
                    self.assertEqual(bench.read(addr), 0x5A)
                    self.assertEqual(bench.m.ram[addr], 0x5A)

    def test_seeded_times_lie_between_the_two(self):
        found = set()
        for seed in range(12):
            bench = FlashBench(flash_times="seeded", seed=seed)
            bench.m.record_flash()
            bench.program(0x9000, 0)
            bench.idle(ms=1)
            begin, end = bench.m.log
            found.add(end.time_ps - begin.time_ps)
        self.assertEqual(len(found), 12)
        self.assertGreaterEqual(min(found), 17 * US)
        self.assertLessEqual(max(found), 272 * US)
        self.assertGreater(max(found) - min(found), 100 * US)

    def test_ready_goes_low_two_machine_clocks_after_the_command(self):
        """p. 566"""
        bench = FlashBench()
        bench.program(0x9000, 0x12)
        self.assertEqual((bench.read("FSR") & RDY, bench.read("FSR3")), (RDY, 0))
        bench.idle(1)
        self.assertEqual((bench.read("FSR") & RDY, bench.read("FSR3")), (RDY, 0))
        bench.idle(1)
        self.assertEqual((bench.read("FSR") & RDY, bench.read("FSR3")), (0, 0x02))  # PGMS

    def test_pgms_stays_0_with_a_slow_machine_clock(self):
        """p. 571: with a cycle longer than 1 us."""
        for divider, pgms in ((0xF8, 0x02), (0xF9, 0x02), (0xFA, 0x00)):
            with self.subTest(divider=divider):
                bench = FlashBench()
                bench.write("SYCC", divider)
                bench.idle(20)
                bench.program(0x9000, 0x12)
                bench.idle(3)
                self.assertEqual((bench.read("FSR") & RDY, bench.read("FSR3")), (0, pgms))

    def test_status_while_a_byte_is_programmed(self):
        """p. 542: DQ7 is the data's, inverted, and DQ6 changes with each read. DQ5 is 0."""
        for value in (0x80, 0x7F):
            with self.subTest(value=value):
                bench = FlashBench()
                bench.program(0x9000, value)
                seen = [bench.read(0x9000) for _ in range(6)]
                self.assertEqual({v & 0x80 for v in seen}, {~value & 0x80})
                self.assertEqual({a ^ b for a, b in zip(seen, seen[1:])} & {0, 0x04}, set())
                self.assertTrue(all((a ^ b) & 0x40 for a, b in zip(seen, seen[1:])))
                self.assertFalse(any(v & 0x2C for v in seen))
                bench.wait()
                self.assertEqual({bench.read(0x9000) for _ in range(4)}, {value})

    def test_the_other_bank_shows_its_bytes_meanwhile(self):
        bench = FlashBench(image={**START, 0x1000: b"\x11", 0x9000: b"\xff\x22"})
        bench.program(0x9000, 0)
        self.assertEqual(bench.read(0x1000), 0x11)
        self.assertNotEqual(bench.read(0x9001), bench.read(0x9001))
        bench.wait()
        bench.program(0x1001, 0)
        self.assertEqual(bench.read(0x9001), 0x22)
        self.assertNotEqual(bench.read(0x1000), bench.read(0x1000))

    def test_bits_only_go_from_1_to_0(self):
        bench = FlashBench()
        bench.program(0x9000, 0xF5)
        bench.wait()
        bench.clear()
        bench.program(0x9000, 0x35)
        bench.wait()
        self.assertEqual(bench.read(0x9000), 0x35)

    def test_a_1_over_a_0_never_ends(self):
        """p. 546, and the drawing on p. 574: DQ5 and HANG, until a reset command."""
        bench = FlashBench()
        bench.program(0x9000, 0xF0)
        bench.wait()
        bench.give(("FSR2", 0x20))  # PTIEN
        bench.clear()
        bench.program(0x9000, 0x3F)
        bench.idle(ms=0.271)
        self.assertEqual((bench.read(0x9000) & 0x20, bench.read("FSR3")), (0, 0x02))
        self.assertEqual(bench.requests, set())
        bench.idle(ms=0.002)
        self.assertEqual((bench.read(0x9000) & 0x20, bench.read("FSR3")), (0x20, 0x03))
        self.assertEqual((bench.read("FSR"), bench.read("FSR2")), (WRE, 0x30))  # PGMTO
        self.assertEqual(bench.requests, {FLASH})
        self.assertNotEqual(bench.read(0x9000), bench.read(0x9000))
        bench.idle(ms=500)
        self.assertEqual(bench.read("FSR3"), 0x03)
        self.assertIn(53, bench.m.assumed)
        bench.write(0x8000, 0xF0)
        self.assertEqual((bench.read("FSR"), bench.read("FSR3")), (RDY | WRE, 0))
        self.assertEqual(bench.read(0x9000), 0x30)
        bench.write("FSR2", 0)
        self.assertEqual(bench.requests, set())
        bench.program(0x9001, 0x77)
        bench.wait()
        self.assertEqual(bench.read(0x9001), 0x77)

    def test_the_bypass(self):
        """p. 558: two writes for a byte, until the command that leaves it."""
        bench = FlashBench()
        bench.give((0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0x20))
        for n in range(3):
            bench.give((0x8000, 0xA0), (0x9000 + n, n))
            bench.wait()
            bench.clear()
        self.assertEqual(bench.peek(0x9000, 3), b"\x00\x01\x02")
        with self.assertRaisesRegex(StopError, "flash-command"):
            bench.write(0x8AAA, 0xAA)
        bench.give((0x8000, 0xF0), (0x8000, 0xA0), (0x9002, 0))  # F0 doesn't leave it
        bench.wait()
        bench.clear()
        self.assertEqual(bench.peek(0x9002), b"\x00")
        bench.give((0x8000, 0x90), (0x8000, 0x00))
        with self.assertRaisesRegex(StopError, "flash-command"):
            bench.write(0x8000, 0xA0)
        bench.program(0x9003, 3)
        bench.wait()
        self.assertEqual(bench.peek(0x9003), b"\x03")


class ErasingTest(unittest.TestCase):
    def test_a_sector(self):
        """p. 553. 2 KB: 0.3 s after setting all to 0, 2,048 bytes at 17 us, 002-04627 p. 89."""
        image = {**START, 0x1000: bytes(0x1000), 0x8000: b"\x01"}
        for addr, first, count in ((0x1000, 0x1000, 0x800), (0x1FFF, 0x1800, 0x800)):
            with self.subTest(addr=hex(addr)):
                bench = FlashBench(image=image)
                bench.erase(addr)
                begun = bench.time_ps
                takes = 35 * US + 2048 * 17 * US + 300 * MS
                bench.run_to(begun + takes - CYCLE)
                self.assertFalse(bench.read("FSR") & RDYIRQ)
                self.assertEqual(bench.peek(first), b"\0")
                bench.idle(1)
                self.assertEqual(bench.read("FSR"), RDYIRQ | RDY | WRE)
                self.assertEqual(bench.read("FSR2"), 0x04)  # ERSEND
                expected = bytearray(0x1000)
                expected[first - 0x1000 : first - 0x1000 + count] = b"\xff" * count
                self.assertEqual(bench.peek(0x1000, 0x1000), bytes(expected))
                self.assertEqual(bench.read(0x8000), 0x01)
                self.assertEqual(bench.m.ram[first : first + 4], b"\xff" * 4)
                self.assertIn(51, bench.m.assumed)

    def test_the_big_sector(self):
        for times, takes in (("typical", 32768 * 17 * US + 600 * MS),
                             ("slowest", 32768 * 272 * US + 3100 * MS)):
            with self.subTest(times=times):
                bench = FlashBench(flash_times=times)
                bench.erase(0x8000)
                begun = bench.time_ps + 35 * US
                bench.run_to(begun + takes - CYCLE)
                self.assertFalse(bench.read("FSR") & RDYIRQ)
                bench.idle(1)
                self.assertTrue(bench.read("FSR") & RDYIRQ)
                self.assertEqual(bench.peek(0x8000, 0x8000), b"\xff" * 0x8000)

    def test_status_while_a_sector_is_erased(self):
        """p. 542 and 547-548: DQ7 0, DQ3 1 after the window; DQ2 changes in that sector only."""
        bench = FlashBench(image={**START, 0x1000: b"\x00", 0x1800: b"\x04"})
        bench.erase(0x1000)
        seen = [bench.read(0x1000) for _ in range(4)]
        self.assertFalse(any(v & 0xA8 for v in seen))
        bench.idle(ms=0.036)
        seen = [bench.read(0x1000) for _ in range(4)]
        self.assertEqual({v & 0xA8 for v in seen}, {0x08})
        self.assertEqual({(a ^ b) & 0x44 for a, b in zip(seen, seen[1:])}, {0x44})
        seen = [bench.read(0x1800) for _ in range(4)]
        self.assertEqual({(a ^ b) & 0x44 for a, b in zip(seen, seen[1:])}, {0x40})
        self.assertEqual({v & 0x04 for v in seen}, {0x04})
        self.assertEqual(bench.read("FSR3"), 0x04)  # SERS

    def test_more_sectors_within_the_window(self):
        """p. 553: each write begins the 35 us again."""
        bench = FlashBench(image={**START, 0x1000: bytes(0x1000)})
        bench.erase(0x1000)
        bench.idle(ms=0.030)
        bench.write(0x1800, 0x30)
        begun = bench.time_ps
        bench.idle(ms=0.030)
        self.assertFalse(bench.read(0x1000) & 0x08)
        bench.idle(ms=0.006)
        self.assertTrue(bench.read(0x1000) & 0x08)
        bench.run_to(begun + 35 * US + 2 * (2048 * 17 * US + 300 * MS) - CYCLE)
        self.assertFalse(bench.read("FSR") & RDYIRQ)
        bench.idle(1)
        self.assertTrue(bench.read("FSR") & RDYIRQ)
        self.assertEqual(bench.peek(0x1000, 0x1000), b"\xff" * 0x1000)

    def test_a_sector_after_the_window_is_ignored(self):
        bench = FlashBench()
        bench.erase(0x1000)
        bench.idle(ms=0.036)
        with self.assertRaises(StopError) as caught:
            bench.write(0x1800, 0x30)
        self.assertEqual((caught.exception.stop.reason, caught.exception.stop.detail),
                         ("flash-ignored", 3))

    def test_sectors_of_both_banks(self):
        bench = FlashBench(image={**START, 0x1000: b"\0", 0x8000: b"\0"})
        bench.erase(0x1000, 0x8000)
        self.assertNotEqual(bench.read(0x9000), bench.read(0x9000))
        bench.wait()
        self.assertEqual(bench.peek(0x1000) + bench.peek(0x8000), b"\xff\xff")

    def test_the_whole_chip(self):
        bench = FlashBench(image={**START, 0x1000: b"\0", 0x1800: b"\0"})
        bench.give(("FSR4", 0x20))
        bench.unlock_erase(UPPER)
        bench.write(0x8AAA, 0x10)
        bench.idle(2)
        self.assertEqual(bench.read("FSR3"), 0x10)  # CERS
        bench.wait()
        self.assertEqual(bench.read("FSR4"), 0x60)  # CEREND
        self.assertEqual(bench.peek(0x1000, 0x1000), b"\xff" * 0x1000)
        self.assertEqual(bench.peek(0x8000, 0x8000), b"\xff" * 0x8000)

    def test_suspending_isnt_modelled(self):
        for wait in (0.01, 1):
            bench = FlashBench()
            bench.erase(0x1000)
            bench.idle(ms=wait)
            with self.assertRaisesRegex(StopError, "suspending an erase isn't modelled"):
                bench.write(0x1000, 0xB0)

    def test_code_cant_run_where_a_program_has_erased(self):
        bench = FlashBench(image={**START, 0x1000: b"\0\0"})
        bench.erase(0x1000)
        bench.wait()
        bench.m.reg.pc = 0x1000
        self.assertEqual(bench.m.run(max_instructions=1).reason, "fetch-unwritten")


class CommandsTest(unittest.TestCase):
    def check(self, bench, reason, detail, addr, value):
        with self.assertRaises(StopError) as caught:
            bench.write(addr, value)
        stop = caught.exception.stop
        self.assertEqual((stop.reason, stop.detail, stop.addr, stop.value),
                         (reason, detail, addr, value), str(caught.exception))

    def test_what_is_no_command(self):
        cases = [
            [(0x8AAA, 0x55)], [(0x8554, 0xAA)], [(0x8AAA, 0xAA), (0x8AAA, 0x55)],
            [(0x8AAA, 0xAA), (0x8554, 0xAA)], [(0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0x30)],
            [(0x8AAA, 0xAA), (0x8554, 0x55), (0x8000, 0xA0)],
            [(0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0x80), (0x8AAA, 0x55)],
        ]
        for *before, last in cases:
            with self.subTest(before=before, last=last):
                bench = FlashBench()
                bench.give(*before)
                self.check(bench, "flash-command", 1, *last)
                self.assertRaises(ValueError, bench.m.note, "flash-command")

    def test_upper_address_bits_count_only_for_the_bank(self):
        """p. 540: eleven bits and the bank."""
        bench = FlashBench()
        bench.give((0xCAAA, 0xAA), (0x9554, 0x55), (0xFAAA, 0xA0), (0x9000, 1))
        bench.wait()
        self.assertEqual(bench.peek(0x9000), b"\x01")

    def test_one_command_is_for_one_bank(self):
        for *before, last in ([(0x8AAA, 0xAA), (0x1554, 0x55)],
                              [(0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0xA0), (0x1000, 1)]):
            with self.subTest(last=last):
                bench = FlashBench()
                bench.give(*before)
                self.check(bench, "flash-command", 2, *last)

    def test_the_reset_command_ends_a_sequence(self):
        for steps in (0, 1, 2):
            bench = FlashBench()
            bench.give(*[(0x8AAA, 0xAA), (0x8554, 0x55)][:steps], (0x8000, 0xF0))
            bench.program(0x9000, 0xF0)  # which is data here
            bench.wait()
            self.assertEqual(bench.peek(0x9000), b"\xf0")

    def test_without_wre(self):
        """p. 566: writes to flash have no effect."""
        bench = FlashBench(wre=False)
        self.check(bench, "flash-ignored", 1, 0x8AAA, 0xAA)
        bench.m.note("flash-ignored")
        bench.program(0x9000, 0)
        bench.idle(ms=1)
        self.assertEqual(bench.peek(0x9000), b"\xff")
        self.assertEqual(bench.m.notes, {"flash-ignored": 4})
        self.assertIn("flash-ignored", {item.what for item in bench.m.report().unusual})

    def test_a_write_while_busy(self):
        """p. 551"""
        bench = FlashBench()
        bench.program(0x9000, 0x12)
        self.check(bench, "flash-ignored", 3, 0x8AAA, 0xAA)
        self.check(bench, "flash-ignored", 3, 0x8AAA, 0xF0)
        bench.m.note("flash-ignored")
        bench.program(0x9001, 0x34)
        bench.wait()
        self.assertEqual(bench.peek(0x9000, 2), b"\x12\xff")

    def test_which_sectors_are_enabled(self):
        """p. 570: SA0 and SA1 only together, and all three with the swap."""
        for ssen, sectors, needed in ((0, (0x1000, 0x1800), 3), (0, (0x9000, 0xFF00), 4),
                                      (1, (0x1000, 0x1800, 0x9000, 0xF800), 7)):
            for enable in range(8):
                for addr in sectors:
                    with self.subTest(ssen=ssen, enable=enable, addr=hex(addr)):
                        bench = FlashBench(enable=enable)
                        bench.write("FSR", WRE | ssen)
                        if enable & needed == needed:
                            bench.program(addr, 0)
                            bench.wait()
                            self.assertEqual(bench.peek(addr), b"\0")
                        else:
                            self.check(bench, "flash-ignored", 2, addr & 0xF000 | 0xAAA, 0xAA)

    def test_a_0_in_swre0_holds_until_a_reset(self):
        """p. 569"""
        for cause in ("power-on", "pin", "watchdog", "software", "low-voltage"):
            with self.subTest(cause=cause):
                bench = FlashBench(enable=3)
                bench.write("SWRE0", 7)
                self.assertEqual(bench.read("SWRE0"), 7)
                self.check(bench, "flash-ignored", 2, 0x8AAA, 0xAA)
                bench.program(0x1000, 0)
                bench.wait()
                bench.reset(cause)
                self.assertEqual(bench.read("SWRE0"), 0)
                bench.give(("FSR", WRE), ("SWRE0", 4))
                bench.program(0x9000, 0)
                bench.wait()

    def test_protection(self):
        """p. 561: 01 at fffc, from the next command on; only a chip erase is left."""
        bench = FlashBench(image={**START, 0x9000: b"\0"})
        bench.program(0xFFFC, 0x01)
        bench.wait()
        bench.clear()
        bench.give((0x8AAA, 0xAA), (0x8554, 0x55), (0x8AAA, 0xA0))
        self.check(bench, "flash-ignored", 4, 0x9001, 0x00)
        self.assertIn("flash protected by 01 at fffc", bench.m.report().settings)
        bench.m.note("flash-ignored")
        bench.write(0x9001, 0)
        bench.erase(0x1000)
        self.assertEqual(bench.read("FSR"), RDY | WRE)
        self.assertIn(56, bench.m.assumed)
        bench.unlock_erase(UPPER)
        bench.write(0x8AAA, 0x10)
        bench.wait()
        self.assertEqual(bench.peek(0xFFFC) + bench.peek(0x9000), b"\xff\xff")
        self.assertNotIn("flash protected by 01 at fffc", bench.m.report().settings)


class RegistersTest(unittest.TestCase):
    def test_after_a_reset(self):
        """p. 563-573"""
        bench = FlashBench(wre=False)
        names = ("FSR2", "FSR", "SWRE0", "FSR3", "FSR4")
        self.assertEqual([bench.read(name) for name in names], [0, RDY, 0, 0, 0])
        self.assertEqual([bench.read(name, rmw=True) for name in ("FSR2", "FSR", "FSR4")],
                         [0x55, RDY | RDYIRQ, 0x50])

    def test_flags_are_cleared_by_a_0_only(self):
        bench = FlashBench()
        bench.program(0x9000, 0)
        bench.wait()
        bench.give(("FSR2", 0xFF), ("FSR", WRE | RDYIRQ), ("FSR3", 0xFF), ("FSR4", 0xFF))
        self.assertEqual([bench.read(name) for name in ("FSR2", "FSR", "FSR3", "FSR4")],
                         [0xEA, RDYIRQ | RDY | WRE, 0, 0x20])
        bench.give(("FSR2", 0xBF), ("FSR", WRE))
        self.assertEqual((bench.read("FSR2"), bench.read("FSR")), (0xAA, RDY | WRE))

    def test_the_request(self):
        for name, value, erase in (("FSR", WRE | IRQEN, False), ("FSR2", 0x80, False),
                                   ("FSR2", 0x08, True)):
            with self.subTest(name=name, erase=erase):
                bench = FlashBench()
                bench.write(name, value)
                bench.erase(0x1000) if erase else bench.program(0x9000, 0)
                bench.idle(ms=0.01)
                self.assertEqual(bench.requests, set())
                bench.wait()
                self.assertEqual(bench.requests, {FLASH})
                bench.write(name, value)
                self.assertEqual(bench.requests, set())

    def test_what_must_not_be_written(self):
        bench = FlashBench()
        for name, value, reason in (("FSR", 0x0A, "reserved-setting"),
                                    ("SWRE0", 0x0F, "reserved-setting")):
            with self.assertRaisesRegex(StopError, reason):
                bench.write(name, value)
        with self.assertRaisesRegex(StopError, "reserved-setting"):
            bench.read("SWRE0", rmw=True)
        bench.program(0x9000, 0)
        for name, value, reason in (("FSR", WRE | SSEN, "reserved-setting"),
                                    ("FSR", 0, "unbuilt-mode"),
                                    ("SYCC", 0x10, "reserved-setting"),  # sub-CR
                                    ("STBC", 0x40, "reserved-setting")):  # sleep
            with self.subTest(name=name, value=value), self.assertRaisesRegex(StopError, reason):
                bench.write(name, value)
        bench.wait()
        bench.write("FSR", SSEN)

    def test_a_software_reset_is_allowed_meanwhile(self):
        bench = FlashBench()
        bench.program(0x9000, 0)
        bench.write("STBC", 0x10, allow="reset")
        self.assertEqual(bench.read("FSR"), RDY)
        self.assertEqual(bench.m.assumed[52], 1)

    def test_a_command_after_a_cleared_flag_is_ignored(self):
        """p. 563, 566, 572: any of the four flags, until a reset command."""
        for name, value, chip in (("FSR", WRE, False), ("FSR2", 0, False), ("FSR2", 0, True),
                                  ("FSR4", 0, "all")):
            with self.subTest(name=name, erase=chip):
                bench = FlashBench()
                if chip == "all":
                    bench.unlock_erase(UPPER)
                    bench.write(0x8AAA, 0x10)
                elif chip:
                    bench.erase(0x1000)
                else:
                    bench.program(0x9000, 0)
                bench.wait()
                self.assertNotIn(54, bench.m.assumed)
                bench.write(name, value)
                with self.assertRaises(StopError) as caught:
                    bench.program(0x9001, 0)
                self.assertEqual((caught.exception.stop.reason, caught.exception.stop.detail),
                                 ("flash-ignored", 5))
                self.assertRegex(str(caught.exception), "no reset command, F0")
                bench.m.note("flash-ignored")  # to end the command, which the stop left open
                bench.write(0x9001, 0)
                bench.clear()
                bench.program(0x9001, 0)
                bench.wait()
                self.assertEqual(bench.peek(0x9001), b"\x00")

    def test_a_noted_command_after_a_cleared_flag_does_nothing(self):
        bench = FlashBench()
        bench.program(0x9000, 0)
        bench.wait()
        bench.write("FSR", WRE)
        bench.m.note("flash-ignored")
        bench.program(0x9001, 0)
        bench.idle(ms=1)
        self.assertEqual((bench.peek(0x9001), bench.read("FSR")), (b"\xff", RDY | WRE))
        self.assertEqual(bench.m.assumed[54], 1)

    def test_a_flag_that_is_already_0_is_not_cleared(self):
        bench = FlashBench()
        bench.give(("FSR2", 0), ("FSR", WRE), ("FSR4", 0))
        bench.program(0x9000, 0)
        bench.wait()
        self.assertEqual(bench.peek(0x9000), b"\x00")


class SwapTest(unittest.TestCase):
    def image(self):
        return {**START, 0x1800: b"\x11\x12", 0x1FFE: b"\x90\x00", 0xF800: b"\x22"}

    def test_two_kilobytes_change_places(self):
        """p. 559 and 568"""
        bench = FlashBench(image=self.image())
        before = bench.peek(0x1800, 0x800), bench.peek(0xF800, 0x800)
        rest = bench.peek(0x1000, 0x800) + bench.peek(0x8000, 0x7800)
        bench.write("FSR", WRE | SSEN)
        self.assertEqual((bench.peek(0xF800, 0x800), bench.peek(0x1800, 0x800)), before)
        self.assertEqual(bench.peek(0x1000, 0x800) + bench.peek(0x8000, 0x7800), rest)
        self.assertEqual((bench.m.ram[0xF800], bench.m.ram[0x1800]), (0x11, 0x22))
        self.assertEqual(bench.m.ram[0xF801], 0x12)
        self.assertRaises(UnwrittenError, lambda: bench.m.ram[0x1801])
        with self.assertRaisesRegex(ImageError, "swapped"):
            bench.m.load({0x9000: b"\0"})
        bench.write("FSR", WRE)
        self.assertEqual((bench.peek(0x1800, 0x800), bench.peek(0xF800, 0x800)), before)

    def test_a_reset_undoes_it_before_the_vector_is_read(self):
        bench = FlashBench(image=self.image())
        bench.write("FSR", WRE | SSEN)
        bench.reset("pin")
        self.assertEqual((bench.m.reg.pc, bench.read(0x1800)), (0x8000, 0x11))
        self.assertTrue(bench.m.started)

    def test_the_bytes_go_to_their_own_sector(self):
        bench = FlashBench(image=self.image())
        bench.write("FSR", WRE | SSEN)
        bench.program(0xF900, 0x5A)
        self.assertEqual(bench.read(0x8000), 0xFF)  # the other bank has nothing to do
        self.assertNotEqual(bench.read(0xF800), bench.read(0xF800))
        self.assertNotEqual(bench.read(0x1000), bench.read(0x1000))
        bench.wait()
        self.assertEqual(bench.peek(0xF900), b"\x5a")
        self.assertIn(55, bench.m.assumed)
        bench.write("FSR", WRE)
        self.assertEqual(bench.peek(0x1900) + bench.peek(0xF900), b"\x5a\xff")
        bench.write("FSR", WRE | SSEN)
        bench.write(0x8000, 0xF0)
        bench.program(0x9000, 0)
        self.assertNotEqual(bench.read(0x1800), bench.read(0x1800))
        self.assertEqual(bench.read(0xF800), 0x11)

    def test_erasing_the_big_sector_leaves_the_vectors(self):
        bench = FlashBench(image=self.image())
        bench.write("FSR", WRE | SSEN)
        bench.erase(0x9000)
        bench.wait()
        self.assertEqual(bench.peek(0xFFFE, 2), b"\x90\x00")
        self.assertEqual(bench.peek(0x1800, 0x800), b"\xff" * 0x800)
        self.assertEqual(bench.peek(0x8000, 0x7800), b"\xff" * 0x7800)


class UnknownTest(unittest.TestCase):
    KINDS = ("old", "erased", "intended", "random", "changing")

    def cut_program(self, kind, cause="power-on", seed=1, before=0xF7, value=0x57):
        bench = FlashBench(image={**START, 0x9000: bytes([before, 0x99])}, seed=seed)
        bench.program(0x9000, value)
        bench.idle(ms=0.005)
        bench.m.reset(cause, unknown=kind)
        return bench

    def test_what_a_cut_leaves_in_a_byte(self):
        for kind, left in (("old", {0xF7}), ("erased", {0xFF}), ("intended", {0x57})):
            for cause in ("power-on", "pin", "watchdog", "software", "low-voltage"):
                with self.subTest(kind=kind, cause=cause):
                    bench = self.cut_program(kind, cause)
                    self.assertEqual({bench.read(0x9000) for _ in range(3)}, left)
                    self.assertEqual(bench.read(0x9001), 0x99)
                    self.assertEqual(bench.m.notes, {"flash-unknown": 3})
                    self.assertEqual(bench.m.assumed[52], 1)
                    self.assertEqual(bench.read("FSR"), RDY)
                    self.assertTrue(bench.m.started)
                    if kind == "erased":
                        self.assertRaises(UnwrittenError, lambda: bench.m.ram[0x9000])
                    else:
                        self.assertEqual({bench.m.ram[0x9000]}, left)

    def test_a_random_byte_stays_the_same_and_a_changing_one_doesnt(self):
        found = set()
        for seed in range(20):
            bench = self.cut_program("random", seed=seed)
            values = {bench.read(0x9000, cycles=1) for _ in range(20)}
            self.assertEqual(len(values), 1)
            found |= values
            bench = self.cut_program("changing", seed=seed)
            self.assertGreater(len({bench.read(0x9000, cycles=1) for _ in range(20)}), 10)
        self.assertGreater(len(found), 15)

    def test_the_default_is_random_and_can_be_chosen(self):
        bench = self.cut_program(None)
        self.assertIn("flash cut while it is written: random", bench.m.report().settings)
        bench = FlashBench(unknown_flash="erased", image={**START, 0x9000: b"\xf0"})
        bench.program(0x9000, 0x50)
        bench.m.power_cut()
        self.assertEqual(bench.read(0x9000), 0xFF)
        bench.give(("FSR", WRE), ("SWRE0", 7))
        bench.program(0x9000, 0x50)
        bench.m.power_cut(unknown="intended")
        self.assertEqual(bench.peek(0x9000), b"\x50")
        self.assertIn("flash cut while it is written: erased", bench.m.report().settings)
        for wrong in ("new", 3, None):
            with self.assertRaises(ValueError):
                Machine(unknown_flash=wrong or 0)
            with self.assertRaises(ValueError):
                bench.m.reset(unknown=wrong or 0)

    def test_erasing_a_sector_makes_it_known_again(self):
        bench = self.cut_program("changing")
        bench.give(("FSR", WRE), ("SWRE0", 7))
        bench.erase(0x9000)
        bench.wait()
        self.assertEqual({bench.read(0x9000) for _ in range(5)}, {0xFF})
        self.assertEqual(bench.m.notes, {})

    def test_programming_it_again_doesnt(self):
        bench = self.cut_program("random")
        bench.m.note("flash-ignored")
        bench.give(("FSR", WRE), ("SWRE0", 7))
        bench.program(0x9000, 0)
        bench.wait()
        bench.read(0x9000)
        self.assertEqual(bench.m.notes, {"flash-unknown": 1})

    def test_loading_does(self):
        bench = self.cut_program("changing")
        bench.m.load({0x9000: b"\x12"})
        self.assertEqual({bench.read(0x9000) for _ in range(5)}, {0x12})
        self.assertEqual(bench.m.notes, {})

    def test_what_a_cut_leaves_in_a_sector(self):
        image = {**START, 0x1000: bytes(range(256)) * 8, 0x1800: b"\x55" * 0x800}
        for wait in (0.01, 100):  # in the window, and later
            for kind in self.KINDS:
                with self.subTest(kind=kind, wait=wait):
                    bench = FlashBench(image=image)
                    bench.erase(0x1000)
                    bench.idle(ms=wait)
                    bench.m.power_cut(unknown=kind)
                    data = bench.peek(0x1000, 0x800)
                    if kind == "old":
                        self.assertEqual(data, image[0x1000])
                    elif kind in ("erased", "intended"):
                        self.assertEqual(data, b"\xff" * 0x800)
                    else:
                        self.assertGreater(len(set(data)), 200)
                    self.assertEqual(bench.peek(0x1800, 0x800), image[0x1800])
                    self.assertEqual(bench.read(0x1800), 0x55)
                    self.assertEqual(bench.m.notes, {})
                    bench.read(0x1234)
                    self.assertEqual(bench.m.notes, {"flash-unknown": 1})

    def test_it_can_stop_a_run(self):
        bench = self.cut_program("random")
        bench.m.stop_on("flash-unknown")
        with self.assertRaisesRegex(StopError, "flash-unknown.*a reset has interrupted"):
            bench.read(0x9000)

    def test_a_cut_after_the_end_leaves_everything(self):
        bench = FlashBench()
        bench.program(0x9000, 0x57)
        bench.wait()
        bench.m.power_cut(unknown="changing")
        self.assertEqual(bench.read(0x9000), 0x57)
        self.assertEqual(bench.m.notes, {})
        self.assertNotIn(52, bench.m.assumed)

    def test_a_cut_while_it_hangs(self):
        bench = FlashBench(image={**START, 0x9000: b"\x0f"})
        bench.program(0x9000, 0xFF)
        bench.idle(ms=1)
        bench.m.power_cut(unknown="erased")
        self.assertEqual(bench.read(0x9000), 0xFF)

    def test_a_cut_with_the_swap(self):
        """The byte is in the sector where it was, and that is at its own address again."""
        bench = FlashBench()
        bench.write("FSR", WRE | SSEN)
        bench.program(0xF900, 0x12)
        bench.m.power_cut(unknown="intended")
        self.assertEqual(bench.peek(0x1900) + bench.peek(0xF900), b"\x12\xff")

    def test_an_unknown_byte_moves_with_the_swap(self):
        bench = FlashBench()
        bench.program(0x1900, 0x12)
        bench.m.power_cut(unknown="intended")
        bench.give(("FSR", WRE | SSEN))
        self.assertEqual((bench.read(0x1900), bench.m.notes), (0xFF, {}))
        self.assertEqual((bench.read(0xF900), bench.m.notes), (0x12, {"flash-unknown": 1}))

    def test_a_snapshot_in_the_middle(self):
        bench = FlashBench(image={**START, 0x9000: b"\xff\x77"}, flash_times="seeded")
        bench.m.record_flash()
        bench.program(0x9000, 0x57)
        snapshot = bench.m.snapshot()

        def rest(bench):
            seen = [bench.read(0x9001) for _ in range(3)]
            return seen, bench.wait(), bench.peek(0x9000), bench.m.log[:]

        first = rest(bench)
        bench.m.restore(snapshot)
        self.assertEqual(rest(bench), first)
        other = FlashBench()
        other.m.restore(snapshot)
        self.assertEqual(rest(other), first)
        bench.m.restore(snapshot)
        bench.m.power_cut(unknown="intended")
        cut = bench.m.snapshot()
        bench.m.restore(snapshot)
        self.assertEqual(rest(bench), first)
        bench.m.restore(cut)
        self.assertEqual((bench.read(0x9000), bench.m.notes), (0x57, {"flash-unknown": 1}))


class StartTest(unittest.TestCase):
    """A chip that has been cut while the bytes that a reset reads were written."""

    def cut_vectors(self, kind, **settings):
        bench = FlashBench(**settings)
        bench.erase(0x8000)
        bench.idle(ms=1)
        bench.m.power_cut(unknown=kind)
        return bench.m

    def test_would_not_start(self):
        for kind, text in (("changing", "would not start: the mode byte or the reset vector"),
                           ("erased", "the mode byte at fffd is ff")):
            with self.subTest(kind=kind):
                m = self.cut_vectors(kind)
                self.assertFalse(m.started)
                stop = m.run(max_cycles=100)
                self.assertEqual((stop.reason, stop.trouble), ("not-started", False))
                self.assertIn(text, str(m.report()))
                self.assertGreaterEqual(m.notes["flash-unknown"], 1)

    def test_a_vector_that_changes(self):
        for addr in (0xFFFD, 0xFFFE, 0xFFFF):
            bench = FlashBench(image={0xFFFD: b"\x00\xf0\xf0"})
            bench.program(addr, 0)
            bench.m.power_cut(unknown="changing")
            self.assertFalse(bench.m.started)
            bench.m.power_cut()
            self.assertFalse(bench.m.started)

    def test_the_old_bytes_start(self):
        m = self.cut_vectors("old", image={**START, 0x8000: b"\0\0\0"})
        self.assertTrue(m.started)
        self.assertEqual(m.run(max_instructions=2).reason, "instruction-limit")

    def test_erased_trims(self):
        """The mode byte and the vector are there again, the trims aren't."""
        bench = FlashBench()
        bench.erase(0x8000)
        bench.wait()
        bench.clear()
        for addr, value in ((0xFFFD, 0), (0xFFFE, 0x80), (0xFFFF, 0), (0xFFBE, 0xA5),
                            (0xFFBF, 0x96), (0x8000, 0)):
            bench.program(addr, value)
            bench.wait()
            bench.clear()
        whole = bench.m.snapshot()
        bench.m.power_cut()
        self.assertFalse(bench.m.started)
        stop = bench.m.run(max_cycles=100)
        self.assertEqual((stop.reason, stop.addr, stop.trouble), ("trim-lost", 0xFFBC, True))
        bench.m.note("trim-lost")
        bench.m.power_cut()
        self.assertTrue(bench.m.started)
        self.assertEqual(bench.m.run(max_instructions=1).reason, "instruction-limit")
        bench.m.restore(whole)
        for addr, value in ((0xFFBC, 0x14), (0xFFBD, 0x10)):
            bench.program(addr, value)
            bench.wait()
            bench.clear()
        bench.m.power_cut()
        self.assertTrue(bench.m.started)
        self.assertNotIn(57, bench.m.assumed)

    def test_another_trim(self):
        """A step makes the clock slower, p. 585; how much is an option's."""
        bench = FlashBench(coarse_step_hz=100_000, fine_step_hz=10_000)
        bench.erase(0x8000)
        bench.wait()
        bench.clear()
        for addr, value in ((0xFFBC, 0x15), (0xFFBD, 0x0E), (0xFFBE, 0xA5), (0xFFBF, 0x96),
                            (0xFFFD, 0), (0xFFFE, 0x80), (0xFFFF, 0)):
            bench.program(addr, value)
            bench.wait()
            bench.clear()
        bench.m.power_cut()
        self.assertEqual((bench.read("CRTH"), bench.read("CRTL")), (0x15, 0x0E))
        begun = bench.time_ps
        bench.idle(3920)  # 16 cycles of 4,000,000 - 100,000 + 20,000 Hz each
        self.assertAlmostEqual(bench.time_ps - begun, 16 * MS, delta=2)
        self.assertIn(57, bench.m.assumed)

    def test_an_erased_watchdog_choice_starts_it(self):
        """p. 588: ff ff are bytes like others, not an image that says nothing."""
        bench = FlashBench()
        bench.erase(0x8000)
        bench.wait()
        bench.clear()
        for addr, value in ((0xFFBC, 0x14), (0xFFBD, 0x10), (0xFFFD, 0), (0xFFFE, 0x80),
                            (0xFFFF, 0)):
            bench.program(addr, value)
            bench.wait()
            bench.clear()
        bench.m.power_cut()
        self.assertIn("watchdog started by hardware (ffff at ffbe)", bench.m.report().settings)
        with self.assertRaisesRegex(StopError, "the watchdog reset the chip"):
            bench.idle(ms=2000)

    def test_the_factory_trim(self):
        bench = Bench(factory_trim=(1, 2, 3), image={0xFFFD: b"\x00\x80\x00"})
        self.assertEqual([bench.read(n) for n in ("CRTDA", "CRTH", "CRTL")], [1, 2, 3])
        self.assertIn("filled in", str(bench.machine.report()))
        bench = Bench(factory_trim=(1, 2, 3), image={0xFFBC: b"\x07"})
        self.assertEqual([bench.read(n) for n in ("CRTDA", "CRTH", "CRTL")], [1, 7, 3])
        for wrong in ((1, 2), (1, 2, 32), (1, 2, "3")):
            self.assertRaises(ValueError, Machine, factory_trim=wrong)


class LogTest(unittest.TestCase):
    def test_what_is_recorded(self):
        bench = FlashBench(image={**START, 0x9001: b"\x00"})
        bench.m.record_flash()
        bench.program(0x9000, 0x12)
        begun = bench.time_ps
        bench.wait()
        bench.clear()
        bench.program(0x9001, 0x34)
        bench.idle(ms=1)
        bench.write(0x9000, 0xF0)
        bench.erase(0x1000, 0x1800)
        bench.idle(ms=1)
        bench.m.power_cut()
        found = [(e.what, e.addr, e.value, e.sectors) for e in bench.m.log]
        self.assertEqual(found, [
            ("programs", 0x9000, 0x12, ()), ("programmed", 0x9000, 0x12, ()),
            ("programs", 0x9001, 0x34, ()), ("gave up", 0x9001, 0x34, ()),
            ("erases", None, None, ("SA0",)), ("erases", None, None, ("SA0", "SA1")),
            ("cut", None, None, ("SA0", "SA1")),
        ])
        self.assertIsInstance(bench.m.log[0], FlashEvent)
        self.assertEqual(bench.m.log[1].time_ps, begun + 17 * US)


class ProgramTest(unittest.TestCase):
    """Code that runs in flash or RAM while a bank is busy."""

    COMMAND = """
        MOVW A, #{u:#x}aaa
        MOVW EP, A
        MOVW A, #0xaa
        MOV @EP, A
        MOVW A, #{u:#x}554
        MOVW EP, A
        MOVW A, #0x55
        MOV @EP, A
        MOVW A, #{u:#x}aaa
        MOVW EP, A
        MOVW A, #0xa0
        MOV @EP, A
        MOVW A, #{addr:#x}
        MOVW EP, A
        MOVW A, #{value:#x}
        MOV @EP, A
"""

    def machine(self, body, *, at=0x100, vectors="", **settings):
        code = f"""
        .org 0x8000
        MOVW A, #0x0480
        MOVW SP, A
        MOV 0x07, #0xf8
        MOV 0x72, #0x02
        MOV 0x73, #0x07
        JMP {at:#x}
        .org 0xffbc
        .db 0x14, 0x10, 0xa5, 0x96
        .org 0xfffd
        .db 0
        .dw 0x8000
        {vectors}
"""
        m = Machine(image=assemble(code), **settings)
        for addr, data in assemble(f"        .org {at:#x}\n{body}").items():
            if at < 0x1000:
                m.ram[addr : addr + len(data)] = data
            else:
                m.load({addr: data})
        return m

    def command(self, u, addr, value):
        return self.COMMAND.format(u=u, addr=addr, value=value)

    def test_from_ram(self):
        m = self.machine(self.command(8, 0x9000, 0x5A) + "wait: MOV A, 0x72\n AND A, #0x20\n"
                         " BZ wait\ndone: JMP done\n")
        m.run_for(ms=1)
        self.assertEqual(m.ram[0x9000], 0x5A)
        self.assertEqual(m.report().unusual, ())

    def test_two_bytes_at_once(self):
        """p. 551: a command goes byte by byte."""
        m = self.machine("MOVW A, #0x8aaa\n MOVW EP, A\n MOVW A, #0xaa55\n MOVW @EP, A\n")
        stop = m.run(max_ms=1)
        self.assertEqual((stop.reason, stop.detail), ("flash-command", 3))

    def test_code_in_the_busy_bank(self):
        m = self.machine(self.command(8, 0x9000, 0x5A) + "        NOP\n", at=0x8100)
        stop = m.run(max_ms=1)
        self.assertEqual((stop.reason, stop.trouble), ("flash-busy", True))
        self.assertEqual(stop.addr, stop.pc)

    def test_code_in_the_other_bank(self):
        """p. 545: its own reads disturb DQ6, so that bit is no good there."""
        body = self.command(8, 0x9000, 0x5A) + "loop: MOV A, @EP\n JMP loop\n"
        found = set()
        for seed in range(6):
            m = self.machine(body, at=0x1000, seed=seed)
            m.run_for(cycles=60)
            bits = []
            while not m.ram.peek(0x9000) == b"\x5a":
                m.run(max_instructions=2)
                bits.append(m.reg.a & 0x40)
            self.assertEqual(m.ram[0x9000], 0x5A)
            self.assertIn(50, m.assumed)
            found.add(tuple(bits[:10]))
        self.assertGreater(len(found), 4)
        self.assertTrue(any(a == b for bits in found for a, b in zip(bits, bits[1:])))

    def test_vectors_in_the_busy_bank(self):
        """p. 559: an interrupt needs the swap then."""
        vectors = """
        .org 0x1700
        MOVW A, #0
        MOV 0x73, A         ; no register that matters
        MOVW A, #0x20
        MOV 0x71, A
        MOVW A, #0x77
        MOV 0x90, A
        RETI
        .org {:#x}
        .dw 0x1700
"""
        body = """
        MOV 0x72, #{fsr:#x}
        MOV 0x71, #0x20     ; a request when the chip gives up
        MOV 0x7e, #0x3f
        SETI
{command}
loop:   JMP loop
"""
        # 1 over 0 at 9000, so that the bank is still busy when the request comes
        command = self.command(8, 0x9000, 0xFF)
        for swap, vector in ((0, 0xFFCC), (1, 0x1FCC)):
            with self.subTest(swap=swap):
                m = self.machine(body.format(fsr=WRE | swap, command=command),
                                 vectors=vectors.format(vector) + " .org 0x9000\n .db 0\n")
                stop = m.run(max_ms=1)
                if swap:
                    self.assertEqual((stop.reason, m.ram.peek(0x90)), ("time", b"\x77"))
                else:
                    self.assertEqual((stop.reason, stop.addr), ("flash-busy", 0xFFCC))


if __name__ == "__main__":
    unittest.main()
