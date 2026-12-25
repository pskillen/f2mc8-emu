"""Where the composite timers meet the ports, the board and devices.

As in tests/test_ctimer.py, the times are worked out here from the pages of MN702-00009. Each case
is done by a program and by the bench. The timers count every machine cycle, so nothing depends on
where the prescaler stands when they start. A program's write ends together with a cycle, and that
edge is the first count: assumption 31. A write of the bench that takes no time comes after it.
"""

import unittest

from f2mc8emu import Device, Machine, StopError
from f2mc8emu.testing import Bench
from tests.test_clock import program, state
from tests.test_ctimer import CONTINUOUS, CYCLE, IFE, OE, SO, STA
from tests.test_devices import Follower

PERIOD = 40  # the compare value, so that many cycles: assumption 30
DIVIDE = "MOVW A,#1\n        DIVU A"  # which takes 17 cycles
RUN = STA | OE  # T00CR1 and T01CR1, p. 163: the output begins with 0

# The registers of timers 00 and 01 before they start, and then both started by one instruction.
SETUP = (("T00DR", 0x0F95, PERIOD), ("T01DR", 0x0F94, PERIOD),
         ("T00CR0", 0x0F93, IFE | CONTINUOUS), ("T01CR0", 0x0F92, IFE | CONTINUOUS))


def started(attach, body, *, control=RUN, shift=0, first=""):
    """A machine whose program has just started both timers. `body` comes next, for ever.

    With it comes the time from which the matches are whole periods away.
    """
    lines = [f"        MOV A,#{value}\n        MOV {addr},A\n" for _, addr, value in SETUP]
    image = program(first + "".join(lines) + f"""
        MOVW A,#{control << 8 | control}
        MOVW 0x36,A             ; T01CR1 and T00CR1
        MOVW A,#1
from:
""" + "        NOP\n" * shift + f"""
loop:   {body}
        JMP loop
""")
    m = Machine(image=image)
    attach(m)
    m.run_until(pc=image.labels["from"])
    return m, m.time_ps - (3 + 1) * CYCLE  # 3 for the MOVW after the start, and that first count


def on_the_bench(attach, *, control=RUN):
    bench = Bench()
    attach(bench.machine)
    for name, _, value in SETUP:
        bench.write(name, value)
    bench.write("T01CR1", control)
    bench.write("T00CR1", control)
    return bench, bench.time_ps


class Partner(Device):
    """Holds P06 low while P05 is low, and lets it go when it hears that P05 is high."""

    def __init__(self, lets_go=True, after=None):
        self.lets_go, self.after = lets_go, after
        self.late = set()

    def on_pin(self, machine, change):
        self.late.add((machine.time_ps - change.time_ps) // CYCLE)
        pin = machine.pin("P06")
        if change.level == 0:
            pin.drive(0)
        elif not self.lets_go:
            pass
        elif self.after:
            pin.release(at=machine.time_ps + self.after)
        else:
            pin.release()


class TurnTest(unittest.TestCase):
    """Both outputs turn at one match, in the middle of an instruction. P06 meets a device there.

    002-04627 p. 15 forbids outputs that work against each other. The device hears of the match at
    the instruction's end and answers at once, so this isn't one.
    """

    def program(self, shift, *partner):
        device = Partner(*partner)
        m, start = started(lambda m: device.attach(m, "P05"), DIVIDE, shift=shift)
        return m, start, device

    def bench(self, shift, cycles, *partner):
        """Accesses of so many cycles each, over four matches."""
        device = Partner(*partner)
        bench, _ = on_the_bench(lambda m: device.attach(m, "P05"))
        if shift:
            bench.idle(shift)
        for _ in range(4 * PERIOD // cycles):
            bench.write("PDR1", 0, cycles=cycles)
        return bench.machine, device

    def test_the_device_lets_go(self):
        late = set()
        for shift in range(20):
            with self.subTest(shift=shift):
                m, start, device = self.program(shift)
                self.assertEqual(m.run(max_cycles=6 * PERIOD).reason, "cycle-limit")
                self.assertEqual([c.time_ps for c in m.log[1:]],
                                 [start + n * PERIOD * CYCLE for n in range(1, len(m.log))])
                self.assertGreater(len(m.log), 5)
                late |= device.late
        self.assertEqual(late, set(range(17)))
        for cycles in (4, 17):
            late = set()
            for shift in range(cycles):
                m, device = self.bench(shift, cycles)
                self.assertGreaterEqual(len(m.log), 4)
                late |= device.late
            self.assertEqual(late, set(range(cycles)))

    def test_one_instruction_at_a_time(self):
        for shift in range(8):
            m, _, _ = self.program(shift)
            stops = {m.run(max_instructions=1).reason for _ in range(60)}
            self.assertEqual(stops, {"instruction-limit"})

    def test_a_function_lets_go(self):
        """One given to Machine.at has the same chance, as it is called at the same moment."""
        for shift in range(8):
            m, start = started(lambda m: m.pin("P06").drive(0), DIVIDE, shift=shift)
            m.at(start + PERIOD * CYCLE, lambda m: m.pin("P06").release())
            self.assertEqual(m.run(max_cycles=2 * PERIOD).reason, "cycle-limit")

    def test_a_real_short_is_told(self):
        for shift in range(20):
            for partner in ((False,), (True, CYCLE)):  # it holds on, or for a cycle more
                with self.subTest(shift=shift, partner=partner):
                    m, start, device = self.program(shift, *partner)
                    stop = m.run(max_cycles=2 * PERIOD)
                    self.assertEqual((stop.reason, stop.pin), ("pin-conflict", "P06"))
                    self.assertTrue(0 <= stop.time_ps - start - PERIOD * CYCLE < 17 * CYCLE)
        for partner in ((False,), (True, CYCLE)):
            with self.assertRaisesRegex(StopError, "pin-conflict.*P06"):
                self.bench(1, 17, *partner)

    def test_a_short_that_was_over_before_the_answer(self):
        """P06 turns every 5 cycles: 17 cycles have one whole short, and the second goes on."""
        def attach(machine):
            device.attach(machine, "P06")
            machine.pin("P06").drive(0)

        class LetsGo(Device):
            def on_pin(self, machine, change):
                if change.level == 1:
                    machine.pin("P06").release()

        device = LetsGo()
        for moment in ("access", "program"):
            with self.subTest(moment):
                if moment == "access":
                    bench, _ = on_the_bench(attach)
                    bench.write("T01CR1", 0)
                    bench.write("T01DR", 5)
                    bench.write("T01CR1", RUN)
                    with self.assertRaisesRegex(StopError, "pin-conflict.*P06"):
                        bench.write("PDR1", 0, cycles=17)
                    m = bench.machine
                else:
                    m = Machine(image=program("""
        MOV A,#5
        MOV 0x0F94,A
        MOV A,#0x81
        MOV 0x0F92,A
        MOV 0x36,#0x81
        DIVU A
        NOP
"""))
                    attach(m)
                    stop = m.run(max_instructions=7)
                    self.assertEqual((stop.reason, stop.pin, m.instructions),
                                     ("pin-conflict", "P06", 6))
                self.assertEqual((m.pin("P06").output, m.pin("P06").level), (1, 1))

    def test_a_short_from_before_the_access(self):
        """It was allowed when it began. The access that ends it can't make it unseen."""
        for cycles, reason in ((0, None), (4, "pin-conflict")):
            bench, device = Bench(), Partner()
            bench.write("T00DR", PERIOD)
            device.attach(bench.machine, "P05")
            bench.pin("P06").drive(0)
            bench.write("PDR0", 0x40)
            bench.write("DDR0", 0x40, allow="pin-conflict")
            if reason:
                with self.assertRaisesRegex(StopError, "pin-conflict.*P06"):
                    bench.write("T00CR1", RUN | SO, cycles=cycles)
            else:  # it ends at the moment at which it began
                bench.write("T00CR1", RUN | SO, cycles=cycles)
            self.assertEqual(bench.pin("P06").level, 1)
            bench.idle(1)


class WatchedTest(unittest.TestCase):
    """P05 is watched and P06 recorded."""

    MATCHES = 30

    def check(self, machine, device, start):
        times = [start + n * PERIOD * CYCLE for n in range(1, self.MATCHES)]
        for pin in ("P05", "P06"):
            changes = [(c.time_ps, c.level) for c in device.changes if c.pin == pin]
            self.assertEqual(changes[0][1], 0)
            self.assertEqual(changes[1:], [(time, n % 2) for n, time in enumerate(times, 1)])
        watched = [call for call in device.calls if not isinstance(call, list)]
        self.assertEqual({change.pin for change in watched}, {"P05"})
        self.assertEqual(sorted(device.changes, key=lambda c: (c.time_ps, c.pin)),
                         sorted(machine.log, key=lambda c: (c.time_ps, c.pin)))

    def test_both_ways(self):
        cycles = (self.MATCHES - 1) * PERIOD + PERIOD // 2
        for shift in range(6):
            device = Follower()
            m, start = started(lambda m: m.attach(device, "P05", recorded=["P06"]), "MULU A",
                               shift=shift)
            m.run(max_cycles=cycles)
            self.check(m, device, start)
        for step in (1, 7, cycles):
            device = Follower()
            bench, start = on_the_bench(lambda m: m.attach(device, "P05", recorded=["P06"]))
            for _ in range(cycles // step):
                bench.idle(step)
            self.check(bench.machine, device, start)


class ReadTest(unittest.TestCase):
    """The port's registers while a timer has the pin, p. 84 and assumption 25."""

    # The lower timer of each channel: its pin's bit, the port, and the timer's control register
    PINS = ((0x20, "0", "T00"), (0x04, "6", "T10"))

    def test_on_the_bench(self):
        for bit, port, timer in self.PINS:
            for output in (0, 1):
                for direction in (0, bit):
                    for data in (0, bit):
                        with self.subTest(timer, output=output, direction=direction, data=data):
                            bench = Bench()
                            if port == "0":
                                bench.write("AIDRL", 0xFF)
                            for n in range(8):
                                name = f"P{port}{n}"
                                if 1 << n != bit:
                                    bench.pin(name).pull(0)
                            bench.write(f"PDR{port}", data)
                            bench.write(f"DDR{port}", direction)
                            bench.write(f"{timer}DR", PERIOD)
                            bench.write(f"{timer}CR1", RUN | output * SO)
                            level = output * bit
                            self.assertEqual(bench.read(f"PDR{port}"),
                                             data if direction else level)
                            differs = bool(direction) and data != level
                            self.assertEqual(bench.machine.assumed.get(25, 0), differs)
                            self.assertEqual(bench.read(f"PDR{port}", rmw=True), data)
                            self.assertEqual(bench.read(f"DDR{port}"), direction)
                            self.assertEqual(bench.pin(f"P{port}{bit.bit_length() - 1}").output,
                                             output)

    def test_a_program_sees_it_turn(self):
        """P. 85: P05 and P06 are analogue inputs too, so AIDRL decides whether a read sees them.

        An instruction reads what is there when it begins.
        """
        def attach(machine):
            for n in (0, 1, 2, 3, 4, 7):
                machine.pin(f"P0{n}").pull(0)

        for aidrl, direction, high, assumed in ((0xFF, 0x00, 0x60, None),
                                                (0xFF, 0x20, 0x40, 25),
                                                (0x00, 0x00, 0x00, 26)):
            with self.subTest(aidrl=aidrl, direction=direction):
                m, start = started(attach, "MOV A,0x00", first=f"""
        MOV A,#{aidrl}
        MOV 0x0FC3,A
        MOV 0x01,#{direction}
""")
                turned = []
                while len(turned) < 200:
                    turned.append((m.time_ps - start) // (PERIOD * CYCLE) % 2)
                    m.run(max_instructions=1)
                    self.assertEqual(m.reg.a & 0xFF, high * turned[-1])
                    m.run(max_instructions=1)
                self.assertTrue(80 < sum(turned) < 120)
                for number in (25, 26):
                    count = sum(turned) if number == assumed else 0
                    self.assertEqual(m.assumed.get(number, 0), count, number)


class OnePinTest(unittest.TestCase):
    """The timer takes P05 from the port and gives it back. P. 85: the pull-up is the port's."""

    def attach(self, machine):
        class Holder(Device):
            """Pulls the line down whenever the chip leaves it alone."""

            def __init__(self):
                self.told = []

            def on_pin(self, machine, change):
                self.told.append(change.level)
                pin = machine.pin("P05")
                pin.drive(0) if change.level is None else pin.release()

        holder = Holder()
        machine.attach(holder, "P05")
        return holder

    # Writes to a register, and then P05's output and its level without the device and with it.
    # With 2 as the compare value the first match comes one cycle after the start.
    STEPS = (("PUL0", 0x2C, 0x20, None, 1, 1),  # nothing has been told yet
             ("T00DR", 0x0F95, 2, None, 1, 1),
             ("T00CR1", 0x37, OE, 0, 0, 0),
             ("T00CR1", 0x37, 0, None, 1, 0),
             ("T00CR1", 0x37, RUN | SO, 1, 1, 1),  # one-shot, and the match turns it
             ("PDR1", 0x02, 0, 0, 0, 0),
             ("T00CR1", 0x37, 0, None, 1, 0),
             ("DDR0", 0x01, 0x20, 0, 0, 0),  # the port's turn, with its data bit at 0
             ("T00CR1", 0x37, OE | STA | SO, 1, 1, 1),
             ("PDR1", 0x02, 0, 0, 0, 0),
             ("DDR0", 0x01, 0x00, 0, 0, 0),  # which the timer doesn't notice
             ("T00CR1", 0x37, 0, None, 1, 0),
             ("PUL0", 0x2C, 0x00, None, None, 0))

    def check(self, make):
        for held in (False, True):
            m, step = make()
            holder = self.attach(m) if held else None
            for n, (name, addr, value, output, level, with_holder) in enumerate(self.STEPS):
                with self.subTest(held=held, n=n):
                    step(name, addr, value)
                    pin = m.pin("P05")
                    self.assertEqual((pin.output, pin.level),
                                     (output, with_holder if held else level))
            if held:
                self.assertEqual(holder.told, [0, None, 1, 0, None, 0, 1, 0, None])

    def test_on_the_bench(self):
        def make():
            bench = Bench()

            def step(name, addr, value):
                bench.write(name, value, cycles=4)
            return bench.machine, step
        self.check(make)

    def test_in_a_program(self):
        def make():
            lines = "".join(f"        MOV A,#{value}\n        MOV 0x{addr:04x},A\n"
                            for _, addr, value, *_ in self.STEPS)
            m = Machine(image=program(lines))
            return m, lambda *_: m.run(max_instructions=2)
        self.check(make)


class SnapshotTest(unittest.TestCase):
    """A device answers one timer, another only follows, and a snapshot falls anywhere."""

    def attach(self, machine):
        partner, follower = Partner(), Follower()
        partner.attach(machine, "P05")
        follower.attach(machine, "P06", recorded=["P05"])
        return partner, follower

    def rest(self, machine, devices, run):
        """What happens in 5 periods, in one piece."""
        before = len(machine.log)
        told = len(devices[1].changes)
        run(5 * PERIOD)
        return (state(machine), machine.log[before:], devices[1].changes[told:], machine.assumed,
                [machine.pin(name).level for name in ("P05", "P06")])

    def test_in_a_program(self):
        for moment in range(40):
            with self.subTest(moment=moment):
                devices = []
                m, _ = started(lambda m: devices.append(self.attach(m)), DIVIDE)
                m.run(max_instructions=moment + 1)
                other = Machine(seed=3)
                others = self.attach(other)
                kept = m.snapshot()
                first = self.rest(m, devices[0], lambda n: m.run(max_cycles=n))
                m.restore(kept)
                self.assertEqual(self.rest(m, devices[0], lambda n: m.run(max_cycles=n)), first)
                other.restore(kept)
                self.assertEqual(self.rest(other, others, lambda n: other.run(max_cycles=n)), first)
                self.assertGreater(len(first[1]), 8)

    def test_on_the_bench(self):
        for moment in range(1, 2 * PERIOD, 7):
            with self.subTest(moment=moment):
                devices = []
                bench, _ = on_the_bench(lambda m: devices.append(self.attach(m)))
                bench.idle(moment)
                other = Bench(seed=3)
                others = self.attach(other.machine)
                kept = bench.machine.snapshot()

                def access(bench):
                    return lambda n: [bench.write("PDR1", 0, cycles=5) for _ in range(n // 5)]

                first = self.rest(bench.machine, devices[0], access(bench))
                other.machine.restore(kept)
                self.assertEqual(self.rest(other.machine, others, access(other)), first)
                self.assertGreaterEqual(len(first[1]), 8)


class SameTest(unittest.TestCase):
    def test_a_program_and_the_bench(self):
        """The same accesses at the same times: all that is told and all levels are the same."""
        writes = [("T00DR", 0x0F95, 7), ("T01DR", 0x0F94, 3), ("T00CR0", 0x0F93, 0x81),
                  ("T01CR0", 0x0F92, 0x82), ("PUL0", 0x002C, 0x60), ("T00CR1", 0x0037, RUN | SO),
                  ("T01CR1", 0x0036, RUN), ("PDR0", 0x0000, 0x20), ("DDR0", 0x0001, 0x60),
                  ("T01CR1", 0x0036, STA), ("T00CR1", 0x0037, STA), ("T01CR1", 0x0036, RUN),
                  ("DDR0", 0x0001, 0x00), ("T00CR1", 0x0037, OE), ("T01CR1", 0x0036, 0)]
        source = "".join(f"        MOV A,#{value}\n        MOV 0x{addr:04x},A\n"
                         for _, addr, value in writes)
        m, bench = Machine(image=program(source)), Bench()
        followers = Follower(), Follower()
        for machine, follower in zip((m, bench.machine), followers):
            machine.attach(follower, "P05", "P06")
        for name, _, value in writes:
            m.run(max_instructions=1)
            bench.run_to(m.time_ps)
            before = m.time_ps
            m.run(max_instructions=1)
            bench.write(name, value, cycles=(m.time_ps - before) // CYCLE)
            self.assertEqual(bench.time_ps, m.time_ps)
            for pin in ("P05", "P06"):
                self.assertEqual((bench.pin(pin).output, bench.pin(pin).level),
                                 (m.pin(pin).output, m.pin(pin).level))
        told = [[(c.time_ps, c.pin, c.level) for c in one.changes] for one in followers]
        self.assertEqual(*told)
        self.assertGreater(len(told[0]), 10)


if __name__ == "__main__":
    unittest.main()
