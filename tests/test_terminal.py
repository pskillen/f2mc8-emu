"""The whole program of examples/terminal.py, with a keypad and a script at each serial port."""

import contextlib
import io
import unittest

from examples import terminal
from examples.keypad import Keypad
from examples.terminal import COLUMNS, LABELS, RATES, ROWS, program
from f2mc8emu import Answer, Break, Cut, Expect, Machine, Pause, Peer, Rate, Send, StopError

MS = 10**9


class Terminal:
    def __init__(self, ports, script, time_from="table", **settings):
        self.m = Machine(image=program(ports), time_from=time_from, **settings)
        self.keypad = Keypad(LABELS, COLUMNS, ROWS)
        self.keypad.attach(self.m)
        self.peers = {port: Peer(port, script, RATES[port]) for port in ports}
        for peer in self.peers.values():
            peer.attach(self.m)

    def press(self, keys):
        """Press one key after the other: down for 10 ms, up for 10 ms."""
        for number, key in enumerate(keys):
            start = self.m.time_ps + (5 + 20 * number) * MS
            self.m.at(start, lambda m, key=key: self.keypad.press(m, key))
            self.m.at(start + 10 * MS, lambda m, key=key: self.keypad.release(m, key))


class TerminalTest(unittest.TestCase):
    def check_a_session(self, *ports):
        """All keys, then text in both directions, and in the end a while for the watchdog."""
        text = b"The quick brown fox".replace(b" ", b"_")
        keys = "".join(LABELS)
        for time_from in ("table", "extras"):
            with self.subTest(time_from=time_from):
                asked = []

                def answer(data):
                    asked.append(data)
                    return data.lower()

                terminal = Terminal(ports, [
                    Expect(keys.encode()),
                    Send(text), Expect(text.swapcase().replace(b"_", b"\x7F")),
                    Send(b"ab", after_ms=3), Answer(2, answer), Expect(b"AB"),
                    Pause(600),  # more than the watchdog allows without being fed
                    Send(b"z"), Expect(b"Z"),
                ], time_from)
                terminal.press(keys)
                m = terminal.m
                for peer in terminal.peers.values():
                    peer.finish(m, 2000)
                self.assertEqual(asked, [b"AB"] * len(ports))
                sent = keys.encode() + text.swapcase().replace(b"_", b"\x7F") + b"ABABZ"
                for port in ports:
                    self.assertEqual(m.serial(port).sent(RATES[port]), sent)
                counter = "cycles" if time_from == "table" else "cycles_with_extras"
                cycles, time_ps = getattr(m, counter), m.time_ps
                m.run_for(ms=1)
                cycles = getattr(m, counter) - cycles
                self.assertEqual((m.time_ps - time_ps) / cycles, 62_500)  # 16 MHz
                self.assertFalse(m.report().unusual, m.report())
                self.assertEqual(m.notes, {})

    def test_the_uart_sio(self):
        self.check_a_session("sio")

    def test_the_lin_uart(self):
        self.check_a_session("lin")

    def test_both_uarts_at_once(self):
        self.check_a_session("sio", "lin")

    def check_trouble(self, port):
        """A cut byte and a break don't keep the program from the next byte."""
        # The cut one has a high line from its fifth data bit on: f0, sent back as d0.
        terminal = Terminal([port], [
            Pause(5), Send(Cut(0x00, 5)), Expect(0xD0), Send([Break(), b"x"]), Expect(b"X"),
        ])
        terminal.peers[port].finish(terminal.m)
        self.assertFalse(terminal.m.report().unusual, terminal.m.report())

    def test_trouble_on_the_line_of_the_uart_sio(self):
        self.check_trouble("sio")

    def test_trouble_on_the_line_of_the_lin_uart(self):
        self.check_trouble("lin")

    def test_a_snapshot_in_the_middle_of_a_byte(self):
        terminal = Terminal(["sio"], [Expect(b"7"), Send(b"abc"), Expect(b"ABC")])
        terminal.press("7")
        terminal.m.run_for(ms=8.5)
        there, found = terminal.m.snapshot(), []
        for _ in range(2):
            terminal.peers["sio"].finish(terminal.m)
            found.append((terminal.m.time_ps, terminal.m.cycles, terminal.peers["sio"].received))
            terminal.m.restore(there)
        self.assertEqual(found[0], found[1])

    def test_a_byte_at_any_time_around_a_tick(self):
        """A tick is 65,536 cycles of 62.5 ns. What it does must leave the ring alone."""
        m = Machine(image=program(["sio"]))
        port = m.serial("sio")
        m.run_for(ms=12)
        there, wrong = m.snapshot(), []
        for number in range(512):
            port.rx(b"he", RATES["sio"], at=m.time_ps + number * 8_000_000)
            m.run_for(ms=number / 125 + 0.9)
            if port.sent(RATES["sio"]) != b"HE":
                wrong.append(number)
            m.restore(there)
        self.assertEqual(wrong, [])

    def test_the_same_rate_again_without_a_gap(self):
        rate = RATES["sio"]
        for number in range(60):
            m = Machine(image=program(["sio"]))
            peer = Peer("sio", [
                Send(b"abcd", after_ms=5 + number * 0.0137), Expect(b"A"), Rate(rate),
                Expect(b"BCD"),
            ], rate)
            peer.attach(m)
            peer.finish(m)

    def test_the_watchdog_waits_for_its_food(self):
        """MN702-00009 p. 104 and 107: 2^16 to 2^17 cycles of 100 kHz, 655 to 1,311 ms."""
        m = Terminal(["sio"], []).m
        feeding = program(["sio"]).labels["main"] + 6
        self.assertEqual(m.ram.peek(feeding, 3), bytes((0x85, 0x0C, 0x25)))
        m.run_for(ms=1400)
        m.load({feeding: bytes(3)})  # NOP three times
        start = m.time_ps
        with self.assertRaises(StopError) as caught:
            m.run_for(ms=1400)
        self.assertEqual(caught.exception.stop.reason, "reset")
        self.assertTrue(650 * MS < m.reset_ps - start < 1311 * MS)

    def test_the_example_prints_what_it_should(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            terminal.main()
        self.assertEqual(output.getvalue(), "the chip sent 5hELLO\n")


if __name__ == "__main__":
    unittest.main()
