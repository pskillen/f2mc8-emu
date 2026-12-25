"""The ports of the MB95F636K, tested by the manuals alone.

These tests were written from the manuals alone, by a model of another maker than the
emulator's, without sight of the code. So where a test and the emulator disagree, look into the
pages that it names before you change either. The page numbers are the printed ones.
"""

import unittest

from f2mc8emu import StopError
from f2mc8emu.testing import Bench


# Bit positions of the bonded GPIOs, including PF2 when RSTEN is clear.
PORT_BITS = {
    "0": range(8),
    "1": range(8),
    "6": range(8),
    "F": range(3),
    "G": range(1, 3),
}
OPEN_DRAIN = {"P12", "P60", "P61", "PF2"}
PULL_BITS = {"0": 0xFF, "1": 0xFB, "6": 0xFC, "G": 0x06}


def mask(port):
    return sum(1 << bit for bit in PORT_BITS[port])


def port_pins(bench, port):
    for bit in PORT_BITS[port]:
        yield 1 << bit, bench.pin(f"P{port}{bit}")


def gpio(bench, port):
    """Select digital inputs and give every pin a known idle level."""
    for bit, pin in port_pins(bench, port):
        pin.pull(1 if port == "F" and bit == 4 else 0)
    if port == "0":
        bench.write("AIDRL", 0xFF)
    if port == "F":
        bench.write("PDRF", 4)
        bench.write("SYSC", 0xC2)
        bench.write("PDRF", 0)
        bench.pin("PF2").pull(0)


class PortTest(unittest.TestCase):
    def assert_reads(self, bench, register, expected, bits=0xFF):
        for rmw in (False, True):
            with self.subTest(register=register, rmw=rmw):
                self.assertEqual(bench.read(register, rmw=rmw) & bits, expected)

    def assert_data(self, bench, port, pins, latch):
        register = "PDR" + port
        self.assertEqual(bench.read(register) & mask(port), pins)
        self.assertEqual(bench.read(register, rmw=True) & mask(port), latch)

    def test_power_on_registers_and_released_pins(self):
        """002-04627 p. 24, 28-30, 37-38, 45-46, 49-55, 57-60. MN702-00009 p. 85, 606-607. Reset
        clears the latches and directions. External highs reach the digital inputs except port 0.
        """
        bench = Bench()
        for port in PORT_BITS:
            for bit, pin in port_pins(bench, port):
                with self.subTest(port=port, bit=bit):
                    self.assertIsNone(pin.output)
                    self.assertIsNone(pin.level)
                    pin.pull(1)
            self.assert_reads(bench, "DDR" + port, 0)
            if port != "F":
                self.assert_reads(bench, "PUL" + port, 0)
            self.assertEqual(bench.read("PDR" + port, rmw=True), 0)
            # PF2 is the reset input here. Check only PF0 and PF1.
            inputs = 3 if port == "F" else mask(port)
            expected = 0 if port == "0" else inputs
            self.assertEqual(bench.read("PDR" + port) & inputs, expected)
        self.assert_reads(bench, "AIDRL", 0)
        self.assert_reads(bench, "SYSC", 0xC3, 0xCF)
        self.assertEqual(bench.machine.notes, {})

    def test_pin_reset_clears_port_settings_and_keeps_board_connections(self):
        """MN702-00009 p. 62, 65, 85, 606-607. 002-04627 p. 24, 28-30, 37-38, 45-46, 49-55. Reset
        releases outputs.
        """
        bench = Bench()
        for port in PORT_BITS:
            gpio(bench, port)
            bench.write("PDR" + port, mask(port))
            bench.write("DDR" + port, mask(port))
            if port != "F":
                bench.write("PUL" + port, PULL_BITS[port])
        bench.pin("P10").pull(1)
        bench.write("SYSC", 0xCE)
        bench.reset("pin")
        self.assert_reads(bench, "SYSC", 0xC2, 0xCF)
        self.assert_reads(bench, "AIDRL", 0)
        for port in PORT_BITS:
            self.assert_reads(bench, "DDR" + port, 0)
            if port != "F":
                self.assert_reads(bench, "PUL" + port, 0)
            self.assert_data(bench, port, 1 if port == "1" else 0, 0)
            for bit, pin in port_pins(bench, port):
                with self.subTest(port=port, bit=bit):
                    self.assertIsNone(pin.output)
        self.assertEqual(bench.pin("P10").level, 1)

    def test_each_input_reads_its_own_pin_and_rmw_reads_the_latch(self):
        """MN702-00009 p. 84. 002-04627 p. 8-11, 30, 37, 45-46, 49-50, 52-55. A write to an input
        only preloads its latch.
        """
        for port in PORT_BITS:
            bench = Bench()
            gpio(bench, port)
            for bit, pin in port_pins(bench, port):
                with self.subTest(port=port, bit=bit):
                    pin.drive(1)
                    bench.write("PDR" + port, mask(port) ^ bit)
                    self.assert_data(bench, port, bit, mask(port) ^ bit)
                    self.assertIsNone(pin.output)
                    pin.drive(0)
                    self.assert_data(bench, port, 0, mask(port) ^ bit)
                    pin.release()

    def test_direction_and_data_select_each_output_independently(self):
        """MN702-00009 p. 84. 002-04627 p. 8-11, 37, 45, 49-50, 52-55. DDR enables the stored data
        and releases it again.
        """
        for port in PORT_BITS:
            bench = Bench()
            gpio(bench, port)
            for bit, pin in port_pins(bench, port):
                with self.subTest(port=port, bit=bit):
                    bench.write("PDR" + port, 0)
                    bench.write("DDR" + port, bit)
                    self.assert_reads(bench, "DDR" + port, bit, mask(port))
                    for other_bit, other in port_pins(bench, port):
                        self.assertEqual(other.output, 0 if other_bit == bit else None)
                    self.assert_data(bench, port, 0, 0)
                    bench.write("PDR" + port, mask(port) ^ bit)
                    self.assertEqual(pin.output, 0)
                    self.assert_data(bench, port, 0, mask(port) ^ bit)
                    bench.write("PDR" + port, bit)
                    name = f"P{port}{bit.bit_length() - 1}"
                    self.assertEqual(pin.output, None if name in OPEN_DRAIN else 1)
                    self.assert_data(bench, port, bit, bit)
                    bench.write("PDR" + port, 0)
                    self.assertEqual(pin.output, 0)
                    bench.write("DDR" + port, 0)
                    self.assertIsNone(pin.output)
                    self.assert_data(bench, port, 0, 0)

    def test_mixed_directions_and_bit_instructions_preserve_other_latches(self):
        """MN702-00009 p. 28, 84. 002-04627 p. 30, 45-46. 002-07004 p. 85, 196, 250. SETB and CLRB
        each take four cycles and use the data latch even when input pins disagree.
        """
        bench = Bench()
        gpio(bench, "1")
        bench.write("PDR1", 0xA0)
        bench.write("DDR1", 0x03)
        bench.pin("P16").drive(1)
        self.assert_data(bench, "1", 0x40, 0xA0)
        start = bench.time_ps
        cycle_ps = 16 * 10**12 // 4_000_000
        bench.write("PDR1", bench.read("PDR1", rmw=True) | 1, cycles=4)
        self.assertEqual(bench.time_ps, start + 4 * cycle_ps)
        self.assert_data(bench, "1", 0x41, 0xA1)
        self.assertEqual(bench.pin("P10").output, 1)
        bench.write("PDR1", bench.read("PDR1", rmw=True) & ~1, cycles=4)
        self.assertEqual(bench.time_ps, start + 4 * cycle_ps + 4 * cycle_ps)
        self.assert_data(bench, "1", 0x40, 0xA0)
        self.assertEqual(bench.pin("P10").output, 0)
        bench.pin("P16").release()
        bench.write("DDR1", 0xE3)
        self.assert_data(bench, "1", 0xA0, 0xA0)
        self.assertEqual(bench.pin("P15").output, 1)
        self.assertEqual(bench.pin("P17").output, 1)

    def test_analog_input_gate_and_latch_are_independent(self):
        """MN702-00009 p. 84-85, 602. 002-04627 p. 9-10, 25, 32, 34-38. With interrupts and
        comparator inputs disabled, each AIDRL bit gates its input. DDR selects the latch for
        outputs.
        """
        bench = Bench()
        for _, pin in port_pins(bench, "0"):
            pin.pull(1)
        bench.write("PDR0", 0xFF)
        self.assert_data(bench, "0", 0, 0xFF)
        for bit, pin in port_pins(bench, "0"):
            with self.subTest(bit=bit):
                bench.write("AIDRL", bit)
                self.assert_reads(bench, "AIDRL", bit)
                self.assert_data(bench, "0", bit, 0xFF)
                pin.drive(0)
                self.assert_data(bench, "0", 0, 0xFF)
                pin.release()
                bench.write("AIDRL", 0xFF ^ bit)
                self.assert_data(bench, "0", 0xFF ^ bit, 0xFF)
                bench.write("DDR0", bit)
                self.assertEqual(pin.output, 1)
                self.assert_data(bench, "0", 0xFF, 0xFF)
                bench.write("PDR0", 0)
                self.assertEqual(pin.output, 0)
                self.assert_data(bench, "0", 0xFF ^ bit, 0)
                bench.write("DDR0", 0)
                self.assertIsNone(pin.output)
                self.assert_data(bench, "0", 0xFF ^ bit, 0)
                bench.write("PDR0", 0xFF)
        bench.write("AIDRL", 0)
        self.assert_data(bench, "0", 0, 0xFF)

    def test_disabled_analog_inputs_need_no_external_level(self):
        """MN702-00009 p. 85. 002-04627 p. 32, 34-38. The disabled input gates force zero even with
        floating pins.
        """
        bench = Bench()
        bench.write("PDR0", 0x5A)
        self.assert_data(bench, "0", 0, 0x5A)
        bench.write("AIDRL", 0x10)
        with self.assertRaises(StopError) as caught:
            bench.read("PDR0")
        self.assertEqual(caught.exception.stop.reason, "pin-floating")
        self.assertEqual(caught.exception.stop.pin, "P04")
        bench.write("AIDRL", 0)
        self.assert_data(bench, "0", 0, 0x5A)

    def test_each_pull_up_and_its_interaction_with_drivers(self):
        """MN702-00009 p. 85. 002-04627 p. 8-11, 37-38, 45-46, 49-50, 54-55. A low output
        disconnects the pull-up without clearing its bit. An input can be driven low externally.
        """
        for port, available in PULL_BITS.items():
            bench = Bench()
            gpio(bench, port)
            for _, pin in port_pins(bench, port):
                pin.pull(None)
            for bit, pin in port_pins(bench, port):
                if not available & bit:
                    continue
                with self.subTest(port=port, bit=bit):
                    bench.write("PUL" + port, bit)
                    self.assert_reads(bench, "PUL" + port, bit, available)
                    for other_bit, other in port_pins(bench, port):
                        self.assertEqual(other.level, 1 if other_bit == bit else None)
                    self.assertIsNone(pin.output)
                    pin.pull(0)
                    self.assertIsNone(pin.level)
                    pin.drive(0)
                    self.assertEqual(pin.level, 0)
                    pin.release()
                    pin.pull(None)
                    self.assertEqual(pin.level, 1)
                    bench.write("DDR" + port, bit)
                    self.assertEqual((pin.output, pin.level), (0, 0))
                    self.assert_reads(bench, "PUL" + port, bit, available)
                    bench.write("DDR" + port, 0)
                    self.assertEqual((pin.output, pin.level), (None, 1))
                    bench.write("PUL" + port, 0)
                    self.assertIsNone(pin.level)

    def test_pull_ups_supply_input_bits_and_do_not_change_data(self):
        """MN702-00009 p. 84-85. 002-04627 p. 37-38, 45-46, 49-50, 54-55. Only the pins with
        pull-ups can be biased internally.
        """
        for port, available in PULL_BITS.items():
            with self.subTest(port=port):
                bench = Bench()
                gpio(bench, port)
                for bit, pin in port_pins(bench, port):
                    if available & bit:
                        pin.pull(None)
                bench.write("PUL" + port, available)
                self.assert_data(bench, port, available, 0)
                bench.write("DDR" + port, available)
                self.assert_data(bench, port, 0, 0)
                bench.write("DDR" + port, 0)
                self.assert_data(bench, port, available, 0)

    def test_p12_pull_bit_is_storage_only(self):
        """002-04627 p. 11, 41, 45. PUL1 bit 2 is accessible even though the DBG pin has no internal
        pull-up.
        """
        bench = Bench()
        pin = bench.pin("P12")
        bench.write("PUL1", 0x04)
        self.assert_reads(bench, "PUL1", 0x04)
        self.assertIsNone(pin.level)
        pin.pull(1)
        self.assertEqual(pin.level, 1)
        pin.pull(0)
        self.assertEqual(pin.level, 0)
        bench.write("PUL1", 0)
        self.assert_reads(bench, "PUL1", 0)
        pin.pull(None)
        self.assertIsNone(pin.level)

    def test_open_drain_release_and_output_readback(self):
        """MN702-00009 p. 84, 607. 002-04627 p. 9, 11, 19, 41, 45, 47, 49-50, 52. A high latch
        releases the transistor. An output read still returns the latch when the board holds it low.
        """
        for name in sorted(OPEN_DRAIN):
            with self.subTest(pin=name):
                bench = Bench()
                port = name[1]
                bit = 1 << int(name[2])
                gpio(bench, port)
                pin = bench.pin(name)
                pin.pull(None)
                bench.write("PDR" + port, bit)
                bench.write("DDR" + port, bit)
                self.assertIsNone(pin.output)
                self.assertIsNone(pin.level)
                self.assert_data(bench, port, bit, bit)
                pin.pull(1)
                self.assertEqual(pin.level, 1)
                pin.drive(0)
                self.assertEqual(pin.level, 0)
                self.assert_data(bench, port, bit, bit)
                pin.release()
                bench.write("PDR" + port, 0)
                self.assertEqual((pin.output, pin.level), (0, 0))
                self.assert_data(bench, port, 0, 0)
                bench.write("DDR" + port, 0)
                self.assertEqual((pin.output, pin.level), (None, 1))
                self.assert_data(bench, port, bit, 0)

    def test_floating_input_refuses_only_the_pin_read(self):
        """MN702-00009 p. 84. 002-04627 p. 8-11, 37, 45, 49, 52-55. A plain input read needs a
        level. RMW uses stored data.
        """
        for port in PORT_BITS:
            bench = Bench()
            gpio(bench, port)
            bench.write("PDR" + port, mask(port))
            for bit, pin in port_pins(bench, port):
                with self.subTest(port=port, bit=bit):
                    pin.pull(None)
                    self.assertEqual(bench.read("PDR" + port, rmw=True) & mask(port),
                                     mask(port))
                    start = bench.time_ps
                    with self.assertRaises(StopError) as caught:
                        bench.read("PDR" + port, cycles=3)
                    stop = caught.exception.stop
                    self.assertEqual(stop.reason, "pin-floating")
                    self.assertEqual(stop.pin, f"P{port}{bit.bit_length() - 1}")
                    self.assertEqual(stop.access, "read")
                    self.assertEqual(bench.time_ps, start)
                    pin.pull(0)
                    self.assert_data(bench, port, 0, mask(port))

    def test_opposed_drivers_and_recovery(self):
        """MN702-00009 p. 84. 002-04627 p. 8-11, 15, 37, 45, 49, 52, 54. Opposite active drivers
        conflict. Releasing the chip output restores the board level.
        """
        for port in PORT_BITS:
            for index in PORT_BITS[port]:
                name = f"P{port}{index}"
                bit = 1 << index
                for output in (0, 1):
                    if output and name in OPEN_DRAIN:
                        continue
                    with self.subTest(pin=name, output=output):
                        bench = Bench()
                        gpio(bench, port)
                        pin = bench.pin(name)
                        pin.drive(1 - output)
                        bench.write("PDR" + port, output * bit)
                        with self.assertRaises(StopError) as caught:
                            bench.write("DDR" + port, bit)
                        stop = caught.exception.stop
                        self.assertEqual((stop.reason, stop.pin), ("pin-conflict", name))
                        self.assertIsNone(stop.access)
                        self.assertEqual(pin.output, output)
                        self.assertIsNone(pin.level)
                        bench.write("DDR" + port, 0)
                        self.assertIsNone(pin.output)
                        self.assertEqual(pin.level, 1 - output)
                        self.assert_data(bench, port, (1 - output) * bit, output * bit)

    def test_wired_open_drain_and_input_share_one_level(self):
        """MN702-00009 p. 84-85. 002-04627 p. 8-9, 47, 49-50, 54-55. PG1 supplies a pull-up for a
        released P60.
        """
        bench = Bench()
        gpio(bench, "6")
        gpio(bench, "G")
        data = bench.pin("P60")
        sense = bench.pin("PG1")
        data.pull(None)
        sense.pull(None)
        bench.wire("P60", "PG1")
        bench.write("PULG", 2)
        bench.write("PDR6", 1)
        bench.write("DDR6", 1)
        self.assertEqual((data.level, sense.level), (1, 1))
        self.assert_data(bench, "G", 2, 0)
        bench.write("PDR6", 0)
        self.assertEqual((data.level, sense.level), (0, 0))
        self.assert_data(bench, "G", 0, 0)
        bench.write("DDR6", 0)
        self.assertEqual((data.level, sense.level), (1, 1))
        self.assert_data(bench, "6", 1, 0)
        bench.write("PULG", 0)
        self.assertIsNone(data.level)
        self.assertIsNone(sense.level)

    def test_clock_selectors_release_and_restore_their_own_ports(self):
        """MN702-00009 p. 34-35, 604, 606. 002-04627 p. 8, 11-12, 51-55. PFSEL and PGSEL switch the
        two clock pairs separately. Both crystal oscillators start disabled.
        """
        bench = Bench()
        bench.pin("PF2").pull(1)
        bench.write("PDRF", 0x01)
        bench.write("DDRF", 0x03)
        bench.write("PDRG", 0x04)
        bench.write("DDRG", 0x06)
        for value, main, sub in ((0x83, False, True), (0x03, False, False),
                                 (0x43, True, False), (0xC3, True, True)):
            with self.subTest(sysc=value):
                bench.write("SYSC", value)
                self.assert_reads(bench, "SYSC", value, 0xCF)
                for name, enabled, level in (("PF0", main, 1), ("PF1", main, 0),
                                             ("PG1", sub, 0), ("PG2", sub, 1)):
                    self.assertEqual(bench.pin(name).output, level if enabled else None)
                self.assert_reads(bench, "DDRF", 3, 7)
                self.assert_reads(bench, "DDRG", 6, 6)
                self.assertEqual(bench.read("PDRF", rmw=True) & 7, 1)
                self.assertEqual(bench.read("PDRG", rmw=True) & 6, 4)

    def test_ec0_and_ppg_routing_with_peripheral_outputs_disabled(self):
        """MN702-00009 p. 84, 604, 606-608. 002-04627 p. 8-11, 25, 37, 45, 49-50. Selecting a route
        alone leaves GPIO active.
        """
        bench = Bench()
        for port in ("0", "1", "6"):
            gpio(bench, port)
            bench.write("PDR" + port, 0xFF)
            bench.write("DDR" + port, 0xFF)
        for selection in (8, 4, 12, 0):
            with self.subTest(selection=selection):
                bench.write("SYSC", 0xC3 | selection)
                self.assert_reads(bench, "SYSC", 0xC3 | selection, 0xCF)
                for port in ("0", "1", "6"):
                    self.assert_data(bench, port, 0xFF, 0xFF)
                    for bit, pin in port_pins(bench, port):
                        name = f"P{port}{bit.bit_length() - 1}"
                        self.assertEqual(pin.output, None if name in OPEN_DRAIN else 1)

    def test_switching_reset_selection_with_a_high_latch(self):
        """MN702-00009 p. 62-63, 607. 002-04627 p. 11, 18, 52-53. On the K part, preload PF2 high
        before either change of RSTEN. With reset disabled, RSTOE cannot take over the pin.
        """
        for reset_output in (0, 2):
            with self.subTest(rstoe=reset_output):
                bench = Bench()
                pin = bench.pin("PF2")
                pin.pull(1)
                bench.write("SYSC", 0xC1 | reset_output)
                bench.write("PDRF", 4)
                bench.write("SYSC", 0xC0 | reset_output)
                self.assert_reads(bench, "SYSC", 0xC0 | reset_output, 0xCF)
                bench.write("DDRF", 4)
                self.assertIsNone(pin.output)
                bench.write("PDRF", 0)
                self.assertEqual(pin.output, 0)
                bench.idle(1)
                self.assertEqual(pin.level, 0)
                bench.write("PDRF", 4)
                self.assertEqual((pin.output, pin.level), (None, 1))
                bench.write("DDRF", 0)
                bench.write("SYSC", 0xC1 | reset_output)
                self.assert_reads(bench, "SYSC", 0xC1 | reset_output, 0xCF)
                self.assertIsNone(pin.output)

    def test_reset_input_owns_pf2_even_with_a_low_port_latch(self):
        """MN702-00009 p. 62-63, 607. 002-04627 p. 11, 18, 52, 57, 60. RSTEN disables the port. An
        external reset does not assert the reset output, even when RSTOE is set.
        """
        for control in (1, 3):
            with self.subTest(control=control):
                bench = Bench()
                pin = bench.pin("PF2")
                pin.pull(1)
                bench.write("SYSC", 0xC0 | control)
                bench.machine.record_pins("PF2")
                bench.write("PDRF", 0)
                bench.write("DDRF", 4)
                self.assertEqual((pin.output, pin.level), (None, 1))
                bench.reset("pin")
                self.assertEqual((pin.output, pin.level), (None, 1))
                self.assertFalse(any(change.level == 0 for change in bench.machine.log))

    def test_reset_control_bits_survive_only_non_power_resets(self):
        """MN702-00009 p. 62-63, 606-607. 002-04627 p. 11, 18, 29. RSTEN and RSTOE survive a pin
        reset. Power-on sets both and asserts the open-drain reset output during reset.
        """
        for control in range(4):
            with self.subTest(control=control):
                bench = Bench()
                bench.pin("PF2").pull(1)
                bench.write("PDRF", 4)
                bench.write("SYSC", 0xC0 | control)
                bench.reset("pin")
                self.assert_reads(bench, "SYSC", 0xC0 | control, 0xCF)
                bench.machine.record_pins("PF2")
                bench.reset("power-on")
                self.assert_reads(bench, "SYSC", 0xC3, 0xCF)
                self.assertTrue(any(change.level == 0 for change in bench.machine.log))
                self.assertIsNone(bench.pin("PF2").output)
                self.assertEqual(bench.pin("PF2").level, 1)

    def test_sysc_reserved_writes_are_refused_atomically(self):
        """MN702-00009 p. 606-607. SYSC bits 5 and 4 must be zero. A refused write cannot change the
        routing or the two reset bits.
        """
        for forbidden in (0x10, 0x20, 0x30):
            with self.subTest(forbidden=forbidden):
                bench = Bench()
                bench.pin("PF2").pull(1)
                bench.write("PDRF", 4)
                bench.write("SYSC", 0xCE)
                start = bench.time_ps
                with self.assertRaises(StopError) as caught:
                    bench.write("SYSC", 0xC1 | forbidden, cycles=4)
                stop = caught.exception.stop
                self.assertEqual((stop.reason, stop.register, stop.access),
                                 ("reserved-setting", "SYSC", "write"))
                self.assertEqual(stop.detail, forbidden)
                self.assertEqual(bench.time_ps, start)
                self.assert_reads(bench, "SYSC", 0xCE, 0xCF)

    def assert_unbuilt_write(self, bench, register, value, initial):
        start = bench.time_ps
        with self.assertRaises(StopError) as caught:
            bench.write(register, value, cycles=4)
        stop = caught.exception.stop
        self.assertIn(stop.reason, ("unbuilt", "unbuilt-mode"))
        self.assertEqual((stop.register, stop.access, stop.value),
                         (register, "write", value))
        self.assertEqual(bench.time_ps, start)
        self.assertEqual(bench.read(register), initial)

    def test_external_interrupt_setup_stops_for_each_channel(self):
        """MN702-00009 p. 85, 179, 182, 184-186. 002-04627 p. 9-10, 25, 38, 46, 50. With the pin an
        input, select an edge before enabling requests. The refused setup leaves the port usable.
        """
        for pair, register in enumerate(("EIC00", "EIC10", "EIC20", "EIC30", "EIC01")):
            for channel in range(2):
                port = "0" if pair < 4 else "6"
                index = 2 * (pair % 4) + channel
                with self.subTest(register=register, channel=channel):
                    bench = Bench()
                    gpio(bench, port)
                    pin = bench.pin(f"P{port}{index}")
                    pin.drive(1)
                    self.assert_unbuilt_write(bench, register, 2 << (4 * channel), 0)
                    self.assert_data(bench, port, 1 << index, 0)
                    self.assertEqual(bench.requests, set())

    def test_interrupt_pin_selection_stops_before_changing_the_route(self):
        """MN702-00009 p. 191, 193-195. 002-04627 p. 29, 46, 50. With INT00 disabled, try selecting
        each alternative alone and deselecting all inputs. The default selection is INT00.
        """
        for value in (1, 2, 4, 8, 0):
            with self.subTest(selection=value):
                bench = Bench()
                self.assert_unbuilt_write(bench, "WICR", value, 0x40)
                self.assertEqual(bench.requests, set())

    def test_analog_conversion_start_stops_with_inputs_still_analog(self):
        """MN702-00009 p. 85, 267, 269-270, 273-276. 002-04627 p. 9-10, 26, 37-38. AN00 is selected
        at reset. Try software start and continuous activation from the TO00 trigger.
        """
        for register, value in (("ADC1", 1), ("ADC2", 0x14)):
            with self.subTest(register=register):
                bench = Bench()
                bench.pin("P00").drive(1)
                self.assert_unbuilt_write(bench, register, value, 0)
                self.assert_reads(bench, "AIDRL", 0)
                self.assert_reads(bench, "DDR0", 0)
                self.assert_reads(bench, "PUL0", 0)
                self.assert_data(bench, "0", 0, 0)
                self.assertEqual(bench.requests, set())


if __name__ == "__main__":
    unittest.main()
