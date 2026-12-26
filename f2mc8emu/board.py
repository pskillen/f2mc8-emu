"""The board around the chip: what is connected to its pins."""

import ctypes

from . import _library as lib

_LEVELS = {None: lib.RELEASED, 0: lib.LOW, 1: lib.HIGH}


class Pin:
    """One pin, from `Machine.pin`. docs/board.md says how the two sides of a pin make its level.

    Levels are 0 and 1. `at` is a time as in `Machine.time_ps`, at which something happens
    exactly then, even inside an instruction; without it, it happens at once.
    """

    __slots__ = ("_machine", "_number", "name")

    def __init__(self, machine, number, name):
        self._machine = machine
        self._number = number
        self.name = name

    def __deepcopy__(self, memo):
        raise TypeError(
            f"{self!r} belongs to its machine and can't be in a snapshot: keep the pin's name, "
            "and ask the machine for the pin"
        )

    def __repr__(self):
        return f"<pin {self.name} of {self._machine.chip}>"

    @property
    def output(self) -> int | None:
        """What the chip drives, None if it has released the pin."""
        return self._ask(self._machine._library.f2mc8_pin_output)

    @property
    def level(self) -> int | None:
        """What a meter on the pin would show. None: it floats, or both sides fight over it."""
        return self._ask(self._machine._library.f2mc8_pin_level)

    def drive(self, level, *, at=None) -> None:
        """Connect the board's side to ground, 0, or to the supply, 1."""
        if level is None:
            raise ValueError("a level must be 0 or 1, not None: use release")
        self._change(self._machine._library.f2mc8_pin_drive, level, at)

    def release(self, *, at=None) -> None:
        """End what `drive` began. A resistor of `pull` stays."""
        self._change(self._machine._library.f2mc8_pin_drive, None, at)

    def pull(self, level, *, at=None) -> None:
        """Put a resistor on the pin, down with 0 or up with 1, or take it away with None."""
        self._change(self._machine._library.f2mc8_pin_pull, level, at)

    def cancel(self) -> None:
        """Take back all of the board's changes to this pin that still wait for their time."""
        self._machine._library.f2mc8_pin_cancel(self._machine._handle, self._number)

    def _ask(self, function):
        level = ctypes.c_uint32()
        function(self._machine._handle, self._number, level)
        return level.value if level.value in (lib.LOW, lib.HIGH) else None

    def _change(self, function, level, at):
        if type(level) not in (int, bool, type(None)) or level not in _LEVELS:
            raise ValueError(f"a level must be 0 or 1, not {level!r}")
        now = self._machine.time_ps
        if at is not None and (type(at) is not int or not now <= at < lib.NO_TIME):
            raise ValueError(f"at must be a time from {now} on, in whole picoseconds, not {at!r}")
        try:
            function(self._machine._handle, self._number, _LEVELS[level], at or 0)
        except lib.LibraryError as error:
            if error.code != lib.E_FULL:
                raise
            raise ValueError("1,024 changes are waiting for their time, and no more can") from None


class Device:
    """Something on the board that answers the chip. docs/board.md has an example.

    A subclass writes one of these methods, or both, for the pins that it is attached to:

    - `on_pin(machine, change)` is called for each change of a pin before the next instruction,
      so that the program finds the answer there;
    - `on_pins(machine, changes)` gets the changes of the pins in `recorded` later and many at a
      time, in a list. That is for pins that only have to be followed: it costs far less.

    A snapshot of the machine keeps all attributes of the device. A subclass with attributes that
    can't be copied, such as an open file, has its own `save` and `load`.
    """

    def attach(self, machine, *names, recorded=()) -> None:
        """The same as machine.attach(self, ...). A subclass that knows its pins can say so here."""
        machine.attach(self, *names, recorded=recorded)

    def save(self):
        """What a snapshot keeps of this device. The machine copies it."""
        return vars(self)

    def load(self, state) -> None:
        """Take back what `save` gave. `state` is a copy that nobody else has."""
        vars(self).clear()
        vars(self).update(state)
