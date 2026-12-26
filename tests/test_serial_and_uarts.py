"""The chip's UARTs against `f2mc8emu.serial`: two readings of the same pages.

What is expected here comes from MN702-00009 alone: p. 463-466 and 473-491 for the UART/SIO, p.
223-226 and 243-257 for the LIN-UART. A bench has a machine clock of 250 kHz, 4 µs a cycle, and
all rates are 2,500 baud, 100 cycles a bit, which both baud rate generators can make exactly.
"""

import itertools
import unittest
from fractions import Fraction

from f2mc8emu import BadParity, BadStop, Break, Cut, Expect, Format, Machine, Peer, SerialError
from f2mc8emu.asm import assemble
from f2mc8emu.testing import Bench

CYCLE = 4_000_000
BAUD = 2_500
BIT = 100 * CYCLE
VALUES = (0x00, 0xFF, 0x55, 0xAA, 0x53, 0x01, 0x80, 0x13)


class Port:
    """A bench with one UART and its line, set to a format."""

    def __init__(self, format):
        self.format = format
        self.bench = Bench()
        self.line = self.bench.machine.serial(self.name)
        self.set_up(format)
        self.bench.idle(200)  # the line at rest

    def idle(self, bits):
        self.bench.idle(int(bits * 100))

    def send(self, data):
        """To the chip, until it is over and a bit more."""
        self.line.rx(data, self.format)
        self.idle(self.format.duration_ps(data) // BIT + 1)

    def wait_for_an_edge(self):
        """After a framing error, have the receiver wait for the next falling edge."""

    def parity(self):
        return {None: 0, "even": 0b10, "odd": 0b11}[self.format.parity]


class UartSio(Port):
    name, output = "sio", "P15"
    formats = [
        Format(BAUD, *rest) for rest in itertools.product(
            (5, 6, 7, 8), (None, "even", "odd"), (1, 2), (False, True))
    ]

    def set_up(self, format):
        even_or_odd = self.parity()
        self.bench.write("SMC10", (
            format.msb_first << 7 | (even_or_odd >> 1) << 6 | (even_or_odd & 1) << 5
            | (format.stops - 1) << 4 | (format.bits - 5) << 2))
        self.bench.write("BRSR0", 25)
        self.bench.write("PSSR0", 0x04)  # 250,000 / (1 * 25 * 4) is 2,500, p. 488
        self.bench.write("SMC20", 0x78)

    def write(self, value):
        self.bench.write("TDR0", value)

    def is_empty(self):
        return self.bench.read("SSR0") & 1

    def errors(self):
        flags = self.bench.read("SSR0")
        return {name for name, bit in (("parity", 5), ("overrun", 4), ("framing", 3))
                if flags >> bit & 1}

    def clear_errors(self):
        self.bench.write("SMC20", 0x58)

    def is_full(self):
        return self.bench.read("SSR0") >> 2 & 1

    def read(self):
        return self.bench.read("RDR0") & (1 << self.format.bits) - 1


class LinUart(Port):
    name, output = "lin", "P03"
    formats = [
        Format(BAUD, *rest) for rest in itertools.product(
            (7, 8), (None, "even", "odd"), (1, 2), (False, True))
    ]  # mode 0. Mode 1, with the address bit, isn't modelled

    def set_up(self, format):
        even_or_odd = self.parity()
        self.bench.write("AIDRL", 0x10)  # P04 is an analogue pin
        self.bench.write("BGR1", 0)
        self.bench.write("BGR0", 99)  # 250,000 / (99 + 1) is 2,500
        self.bench.write("SMR", 0x05)  # mode 0, UPCL, SOE
        self.control = (even_or_odd >> 1) << 7 | (even_or_odd & 1) << 6 | (
            format.stops - 1) << 5 | (format.bits == 8) << 4 | 0x03
        self.bench.write("SCR", self.control | 0x04)
        self.bench.write("SSR", format.msb_first << 2)

    def write(self, value):
        self.bench.write("TDR", value)

    def is_empty(self):
        return self.bench.read("SSR") >> 3 & 1

    def errors(self):
        flags = self.bench.read("SSR")
        return {name for name, bit in (("parity", 7), ("overrun", 6), ("framing", 5))
                if flags >> bit & 1}

    def clear_errors(self):
        self.bench.write("SCR", self.control | 0x04)

    def wait_for_an_edge(self):
        """P. 260: without this, a line that is still low after a framing error is a start bit."""
        self.bench.write("SCR", self.control & ~0x02)
        self.bench.write("SCR", self.control)

    def is_full(self):
        return self.bench.read("SSR") >> 4 & 1

    def read(self):
        return self.bench.read("RDR") & (1 << self.format.bits) - 1


class UartTests:
    """What both have to do."""

    def ports(self):
        for format in self.port.formats:
            with self.subTest(format):
                yield self.port(format), [value & (1 << format.bits) - 1 for value in VALUES] + (
                    [0x153, 0x100] if format.bits == 9 else [])

    def test_what_the_chip_sends(self):
        """Every edge is at its place, to the picosecond, and byte follows byte without a gap."""
        for port, values in self.ports():
            port.bench.machine.record_pins(port.output)
            for value in values:
                while not port.is_empty():
                    port.bench.idle(10)
                port.write(value)
                port.bench.idle(5)
            port.idle(2 * port.format.length + 2)
            start = port.line.frames(port.format)[0].time_ps
            edges = [(change.time_ps, change.level) for change in port.bench.machine.log
                     if change.time_ps >= start]
            self.assertEqual(edges, port.format.encode(values, start))
            self.assertEqual([frame.value for frame in port.line.frames(port.format)], values)

    def test_what_the_chip_receives(self):
        for port, values in self.ports():
            for value in values:
                port.send(value)
                self.assertTrue(port.is_full())
                self.assertEqual(port.read(), value)
                self.assertEqual(port.errors(), set())
                self.assertFalse(port.is_full())

    def test_bytes_right_after_each_other(self):
        for port, values in self.ports():
            port.line.rx(values, port.format)
            found = []
            for _ in values:
                port.idle(port.format.length)
                found.append(port.read())
            self.assertEqual((found, port.errors()), (values, set()))

    def test_a_wrong_parity_bit(self):
        for port, values in self.ports():
            if port.format.parity:
                port.send(BadParity(values[4]))
                self.assertEqual(port.errors(), {"parity"})
                self.is_well_again(port)

    def test_a_low_stop_bit(self):
        for port, values in self.ports():
            port.send(BadStop(values[4]))
            self.assertEqual(port.errors(), {"framing"})
            self.is_well_again(port)

    def test_a_break(self):
        for port, _ in self.ports():
            port.send(Break(20))
            self.assertIn("framing", port.errors())
            self.is_well_again(port)

    def is_well_again(self, port):
        port.read()
        port.clear_errors()
        port.wait_for_an_edge()
        port.idle(2)
        self.assertEqual(port.errors(), set())
        port.send(0x0A)
        self.assertEqual((port.errors(), port.read()), (set(), 0x0A))

    def test_a_byte_that_nobody_has_read(self):
        port = self.port(Format(BAUD))
        port.send(0x41)
        port.send(0x42)
        self.assertEqual(port.errors(), {"overrun"})

    def test_a_cut_byte(self):
        """The line goes high after 4.25 bits: the first three data bits are low, the rest high."""
        port = self.port(Format(BAUD))
        port.send([Cut(0x00, 4.25)])
        port.idle(8)
        self.assertEqual((port.errors(), port.read()), (set(), 0xF8))

    def test_a_rate_that_is_a_bit_off(self):
        """P. 463 promises 3 % for the UART/SIO. For both, the last bit is then a quarter off."""
        for rate in (0.97, 1.03):
            port = self.port(Format(BAUD))
            for value in range(0, 256, 5):
                port.line.rx(value, Format(BAUD * rate))
                port.idle(12)
                self.assertEqual((port.errors(), port.read()), (set(), value))


class UartSioTest(UartTests, unittest.TestCase):
    port = UartSio

    def fast(self, reload):
        """A chip that sends 0x55 all the time, with a bit of 4 * reload cycles. DIVU takes 17."""
        return Machine(image=assemble(f"""
        .org 0x9000
start:  MOV 0x56, #0x0C         ; SMC10: 8 bits, no parity, 1 stop bit
        MOV A, #{reload}
        MOV 0x0FBF, A           ; BRSR0
        MOV A, #0x04
        MOV 0x0FBE, A           ; PSSR0
        MOV 0x57, #0x78         ; SMC20
loop:   MOVW A, #1000
        MOVW A, #7
        DIVU A
        BBC 0x58:0, loop        ; SSR0: until TDR0 is empty
        MOV 0x59, #0x55
        JMP loop
        .org 0xFFFD
        .db 0
        .dw start
"""))

    def test_bits_that_are_shorter_than_an_instruction(self):
        for reload in (2, 3, 4, 5):
            with self.subTest(reload):
                m = self.fast(reload)
                peer = Peer("sio", [Expect(b"\x55" * 20)], Fraction(250_000, 4 * reload))
                peer.attach(m)
                peer.finish(m, 100)

    def test_the_shortest_wait_that_is_enough(self):
        """To the middle of the last stop bit, also if all of that is in one instruction."""
        baud = Fraction(250_000, 8)
        m = self.fast(2)
        start = m.time_ps
        m.serial("sio")
        m.run_for(ms=10)
        for count, frame in enumerate(m.serial("sio").frames(baud)[:20], 1):
            over = frame.end_ps - 4 * 4_000_000 - start
            for wait, enough in ((over, True), (over - 40 * 4_000_000, False)):
                with self.subTest(count, enough=enough):
                    m = self.fast(2)
                    peer = Peer("sio", [Expect(b"\x55" * count, Fraction(wait, 10**9))], baud)
                    peer.attach(m)
                    if enough:
                        peer.finish(m)
                    else:
                        with self.assertRaisesRegex(SerialError, "waits for"):
                            peer.finish(m)


class LinUartTest(UartTests, unittest.TestCase):
    port = LinUart

    def test_a_line_that_stays_low(self):
        """P. 260 and 261: each framing error begins the next byte, until RXE has been 0."""
        for wait in (False, True):
            with self.subTest(wait=wait):
                port = self.port(Format(BAUD))
                port.line.rx(Break(45), port.format)
                port.idle(10)
                self.assertEqual((port.errors(), port.read()), ({"framing"}, 0))
                port.clear_errors()
                if wait:
                    port.wait_for_an_edge()
                for _ in range(3):
                    port.idle(10)
                    self.assertEqual(port.errors(), set() if wait else {"framing"})
                    self.assertEqual(port.is_full(), not wait)
                    port.read()
                    port.clear_errors()


if __name__ == "__main__":
    unittest.main()
