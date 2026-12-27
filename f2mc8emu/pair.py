"""Two chips side by side, with wires from the pins of one to the pins of the other.

docs/pair.md has examples. `Pair` is all there is to call.
"""

from fractions import Fraction

from . import _library as lib
from .board import Device
from .machine import Machine

_US = 10**6  # in picoseconds


class Pair:
    """Two machines that run in step.

    to_second, to_first: the wires, {pin that sends: pin of the other machine}. A wire is high
    where nothing drives it, as with a pull-up resistor.

    The first machine runs a little ahead of the second, which so gets each change at its exact
    time. The first gets the second's changes `delay_us` late, all by the same time. Only just after
    the end of a run can a change reach the second late, by less than an instruction.

    Either can be an object of your own that behaves like a machine; docs/pair.md has the methods.
    """

    def __init__(self, first, second, *, to_second=(), to_first=(), delay_us=50):
        if type(delay_us) not in (int, float, Fraction) or not 1 <= delay_us <= 100_000:
            raise ValueError(f"delay_us must be from 1 to 100,000, not {delay_us!r}")
        if first is second:
            raise ValueError("a pair needs two machines")
        self.first, self.second = first, second
        self._wires = dict(to_second), dict(to_first)
        for wires in self._wires:
            if len(set(wires.values())) < len(wires):
                raise ValueError("two wires can't end at the same pin")
        self._delay_ps = round(Fraction(delay_us) * _US)
        # The second machine stays behind the first by this, so that neither is past a change of
        # the other when it hears of it, as long as no instruction takes longer.
        self._lag_ps = self._delay_ps // 10
        self._step_ps = self._delay_ps - 2 * self._lag_ps
        sides = []
        for own, sent, got in ((first, *self._wires), (second, *reversed(self._wires))):
            names = (*sent, *got.values())
            if isinstance(own, Machine):
                sides.append(_Side(own, tuple(sent), tuple(got.values())))
                continue
            for name in names:
                if name not in own.lines:
                    raise ValueError(f"{type(own).__name__} has no line {name!r}")
            sides.append(own)
        self._sides = tuple(sides)
        self._time_ps = min(side.time_ps for side in sides)

    @property
    def machines(self) -> tuple[Machine, ...]:
        """Those of the two that are a Machine."""
        return tuple(own for own in (self.first, self.second) if isinstance(own, Machine))

    @property
    def time_ps(self) -> int:
        """The time that both have got to. Each can be further by an instruction, or by a reset."""
        return self._time_ps

    def run_for(self, ms, *, allow=()) -> None:
        """Run both for so many milliseconds."""
        if type(ms) not in (int, float, Fraction) or ms < 0:
            raise ValueError(f"a time in ms must be a number from 0 on, not {ms!r}")
        self.run_to(self._time_ps + round(Fraction(ms) * 1000 * _US), allow=allow)

    def run_to(self, time_ps, *, allow=()) -> None:
        """Run both until that time, up to one instruction more.

        They go on after the reasons in `allow`, such as "reset". Anything else that ends the run
        of one is a StopError. The pair can run on after it, if that machine can.
        """
        first, second = self._sides
        while self._time_ps < time_ps:
            until_ps = min(time_ps, (self._time_ps // self._step_ps + 1) * self._step_ps)
            self._run(first, until_ps, allow, "first")
            self._carry()
            behind_ps = until_ps if until_ps == time_ps else until_ps - self._lag_ps
            self._run(second, behind_ps, allow, "second")
            self._carry()
            self._time_ps = until_ps

    def _run(self, side, time_ps, allow, name):
        try:
            if isinstance(side, _Side):
                side.run_until(time_ps, allow)
            elif side.time_ps < time_ps:
                side.run_until(time_ps)
        except Exception as error:
            error.add_note(f"raised in the {name} machine of a pair")
            raise

    def _carry(self):
        first, second = self._sides
        to_second, to_first = self._wires
        _hand_over(first, second, to_second, 0)
        _hand_over(second, first, to_first, self._delay_ps)

    def power_cut(self, *, unknown=None) -> None:
        """Take the power from both at this very moment, and give it back to both.

        What is on its way over a wire is lost. `unknown` is for `Machine.power_cut`.
        """
        self._carry()
        for side in self._sides:
            if isinstance(side, _Side):
                side.power_off(unknown)
            else:
                side.power_off()

    def snapshot(self):
        """Keep both as they are now, to go back with `restore`, also many times.

        An object of your own needs `save` and `load` for that.
        """
        return self._time_ps, tuple(side.save() for side in self._sides)

    def restore(self, snapshot) -> None:
        """Go back to a snapshot of this pair."""
        self._time_ps, saved = snapshot
        for side, state in zip(self._sides, saved, strict=True):
            side.load(state)


def _hand_over(sender, receiver, wires, delay_ps):
    sent = sender.take_changes()
    if type(sent) is list and not sent:
        return
    changes = [(wires[line], time_ps + delay_ps, level)
               for line, time_ps, level in sent if line in wires]
    if changes:
        receiver.give_changes(changes)


class _Recorder(Device):
    """Keeps the changes of a machine's outputs until they are taken."""

    def __init__(self):
        self.changes = []

    def on_pins(self, machine, changes):
        self.changes += [(change.pin, change.time_ps, change.level) for change in changes]


class _Side:
    """A machine, with the methods that a pair needs."""

    def __init__(self, machine, outputs, inputs):
        self.machine, self.inputs = machine, inputs
        self.step = getattr(machine._library, "f2mc8_pair_step", None)
        self.start, self.stop = lib.Counts(), lib.Stop()
        self.recorder = _Recorder()
        if outputs:
            self.recorder.attach(machine, recorded=outputs)
        self.recorder.changes = [(name, machine.time_ps, machine.pin(name).output)
                                 for name in outputs]
        for name in inputs:
            machine.pin(name).drive(1)

    @property
    def time_ps(self):
        return self.machine.time_ps

    def run_until(self, time_ps, allow):
        m = self.machine
        if type(m) is Machine and "run_to" not in vars(m):
            m._pair_step(time_ps, allow, self.step, self.start, self.stop)
        else:
            m.run_to(time_ps, allow=allow)

    def take_changes(self):
        changes, self.recorder.changes = self.recorder.changes, []
        return changes

    def give_changes(self, changes):
        # A time can be over: by less than an instruction if that was a long one, or by more after
        # a reset. A chip that waits for its oscillators hears nothing, so the last level counts.
        now = self.machine.time_ps
        for name, time_ps, level in changes:
            self.machine.pin(name).drive(1 if level is None else level, at=max(time_ps, now))

    def power_off(self, unknown):
        for name in self.inputs:
            pin = self.machine.pin(name)
            pin.cancel()
            pin.drive(1)
        self.machine.power_cut(unknown=unknown)

    def save(self):
        return self.machine.snapshot()

    def load(self, state):
        self.machine.restore(state)
