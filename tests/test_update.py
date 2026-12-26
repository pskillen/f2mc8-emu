"""The loader of examples/update.py: no cut may leave the chip without a program."""

import unittest
from unittest import mock

from examples import update


class UpdateTest(unittest.TestCase):
    def test_without_a_cut(self):
        machine = update.chip()
        for number, slot in enumerate((b"B", b"A", b"B"), 2):
            peer = update.sender()
            machine.reset("pin")
            peer.attach(machine)
            peer.finish(machine)
            said = bytes(frame.value for frame in peer.received)
            self.assertIn(slot + b"K" + update.NEW, said)
            self.assertEqual(machine.ram.peek(update.SLOTS[slot])[0], number)

    def test_the_old_program_runs_without_an_update(self):
        machine = update.chip()
        machine.run_for(ms=60)
        self.assertEqual(machine.serial("sio").sent(update.RATE), update.OLD)

    def test_it_survives_every_cut(self):
        for slot, sector in (b"B", "erasing SA1"), (b"A", "erasing SA0"):
            with self.subTest(slot):
                found = update.try_it(points=12, slot=slot)
                self.assertGreater(len(found.cuts), 24)
                self.assertIn(sector, {cut.during for cut in found.cuts})
                self.assertFalse(found.failures, found)

    def test_a_mistake_that_shows_only_in_the_first_slot(self):
        # It takes any CRC for right if there is one.
        lax = """
        MOVW A, @IX+2
        MOVW A, #0xFFFF
        CMPW A
        BEQ broken
        CLRC
        RET
broken: SETC
        RET
"""
        with mock.patch.object(update, "CHECK", lax):
            self.assertFalse(update.try_it(points=14).failures)
            self.assertTrue(update.try_it(points=14, slot=b"A").failures)

    def test_a_reset_does_as_little_harm(self):
        found = update.try_it(points=6, cause="watchdog")
        self.assertFalse(found.failures, found)

    def test_a_mistake_is_found(self):
        found = update.try_it(checks=False, points=12)
        self.assertTrue(found.failures)
        self.assertLess(len(found.failures), len(found.cuts))
