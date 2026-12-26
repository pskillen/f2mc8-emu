"""Serial lines: bytes as levels that change at exact times, and back.

`Format` and `Decoder` need no machine. `Machine.serial` gives the lines of one of the chip's serial
ports, and `Peer` plays the other side by a script. docs/serial.md has examples and all limits.

The formats are those of MN702-00009 p. 223-224 (LIN-UART) and p. 463-464 (UART/SIO).
"""

import bisect
import collections
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from .board import Device
from .report import in_ms

# The chip's input and output, 002-04627 p. 10 and 11
PORTS = {"lin": ("P04", "P03"), "sio": ("P16", "P15")}

_SECOND = 10**12  # in picoseconds
_ROOM = 400  # changes of one line that wait in the machine, which has 1,024 places for all


class SerialError(Exception):
    """What came over a line isn't what was asked for, or didn't come in time."""


@dataclass(frozen=True)
class BadParity:
    """A byte whose parity bit is wrong."""

    value: int


@dataclass(frozen=True)
class BadStop:
    """A byte whose first stop bit is low: a framing error. The line is high for a bit after it."""

    value: int


@dataclass(frozen=True)
class Break:
    """The line low for so many bits, longer than any frame, and then high for one."""

    bits: int | float | Fraction = 13


@dataclass(frozen=True)
class Gap:
    """The line at rest, high, for so many bits."""

    bits: int | float | Fraction


@dataclass(frozen=True)
class Cut:
    """Data that ends after so many bits, start bits and all others counted: 4.5 is in the middle of
    the fourth data bit of the first byte. The line then goes high, for one bit at least."""

    data: object
    after: int | float | Fraction


@dataclass(frozen=True)
class Received:
    """One frame from a line.

    `error` is None, or

    - "parity": the parity bit is wrong;
    - "framing": the first stop bit is low, whatever the parity is;
    - "break": so are all bits before it;
    - "stop": the second stop bit is cut short by the next frame;
    - "glitch": the line was high again in the middle of the start bit. There is no value then.

    `drift_ps` is the furthest that an edge was from its place, early if it is below 0. With an edge
    in the wrong place by a quarter of a bit or more, the rate is wrong, or the byte was cut.
    """

    time_ps: int  # the beginning of the start bit
    end_ps: int  # the end of the last stop bit, if it is as long as it should be
    value: int | None
    error: str | None = None
    drift_ps: int = 0


@dataclass(frozen=True)
class Format:
    """A rate in bits per second, and the shape of a frame.

    5 to 8 data bits with parity None, "even" or "odd"; or 9 without parity. The ninth is the
    address bit of the LIN-UART's mode 1, and comes last in either order (MN702-00009 p. 224).
    """

    baud: int | float | Fraction
    bits: int = 8
    parity: str | None = None
    stops: int = 1
    msb_first: bool = False

    def __post_init__(self):
        _positive(self.baud, "baud")
        if type(self.bits) is not int or not 5 <= self.bits <= 9:
            raise ValueError(f"bits must be 5 to 9, not {self.bits!r}")
        if self.parity not in (None, "even", "odd"):
            raise ValueError(f"parity must be None, 'even' or 'odd', not {self.parity!r}")
        if self.bits == 9 and self.parity:
            raise ValueError("a frame with 9 bits has no parity")
        if type(self.stops) is not int or self.stops not in (1, 2):
            raise ValueError(f"stops must be 1 or 2, not {self.stops!r}")
        if type(self.msb_first) is not bool:
            raise ValueError(f"msb_first must be True or False, not {self.msb_first!r}")

    @property
    def bit_ps(self) -> Fraction:
        """The exact length of a bit."""
        return _SECOND / Fraction(self.baud)

    @property
    def length(self) -> int:
        """The bits in a frame, with start, parity and stop bits."""
        return 1 + self.bits + bool(self.parity) + self.stops

    def encode(self, data, start_ps=0) -> list[tuple[int, int]]:
        """The changes of a line at rest that carry data, as (time_ps, level).

        data: bytes, a number for a single byte, one of BadParity, BadStop, Break, Gap and Cut, or a
        list of these, but no tuple: `Serial.rx` takes those for changes. Each time is worked out
        from the start and rounded down once, so nothing adds up. The first start bit begins at
        start_ps, and the line ends high.
        """
        if type(start_ps) is not int or start_ps < 0:
            raise ValueError(f"start_ps must be a whole number of picoseconds, not {start_ps!r}")
        bit_ps, at, before, changes = self.bit_ps, Fraction(0), 1, []
        for level, bits in self._pieces(data):
            if level != before:
                changes.append((start_ps + floor(at * bit_ps), level))
                before = level
            at += bits
        return changes

    def duration_ps(self, data) -> int:
        """How long that takes, stop bits included."""
        return floor(sum(bits for _, bits in self._pieces(data)) * self.bit_ps)

    def decode(self, changes, end_ps=None) -> list[Received]:
        """The frames in a recording of (time_ps, level), of a line that was high before it.

        end_ps is where the recording ends, and a frame that isn't complete by then is left out.
        Without it the last level counts as staying for good.
        """
        decoder = Decoder(self)
        found = [frame for change in changes for frame in decoder.feed(*change)]
        return found + decoder.until(end_ps)

    def _pieces(self, data):
        """The levels that make up data, as (level, length in bits). It ends high."""
        match data:
            case bool():
                raise TypeError(f"{data!r} can't be sent")
            case int():
                return [(level, 1) for level in (*self._front(data), *[1] * self.stops)]
            case bytes() | bytearray() | list():
                return [piece for item in data for piece in self._pieces(item)]
            case BadParity(value):
                if not self.parity:
                    raise ValueError("BadParity in a format without parity")
                *front, parity = self._front(value)
                return [(level, 1) for level in (*front, 1 - parity, *[1] * self.stops)]
            case BadStop(value):
                rest = max(1, self.stops - 1)
                return [(level, 1) for level in (*self._front(value), 0, *[1] * rest)]
            case Break(bits):
                return [(0, _positive(bits, "the length of a break")), (1, 1)]
            case Gap(bits):
                return [(1, _positive(bits, "the length of a gap"))]
            case Cut(inner, after):
                left, pieces = _positive(after, "the place of a cut"), []
                for level, bits in self._pieces(inner):
                    pieces.append((level, min(bits, left)))
                    left -= pieces[-1][1]
                    if not left:
                        return [*pieces, (1, 1)]
                raise ValueError(f"a cut after {after} bits is behind the end of the data")
        raise TypeError(f"{type(data).__name__} can't be sent")

    def _front(self, value):
        """The levels of a frame up to its stop bits."""
        if type(value) is not int or not 0 <= value < 1 << self.bits:
            raise ValueError(f"{value!r} doesn't fit {self.bits} bits")
        bits = [value >> place & 1 for place in self._places()]
        return [0, *bits, *([self._parity(bits)] if self.parity else [])]

    def _places(self):
        """Which bit of the byte is sent first, second, and so on."""
        places = list(range(min(self.bits, 8)))
        return (places[::-1] if self.msb_first else places) + [8] * (self.bits == 9)

    def _parity(self, bits):
        return (sum(bits) + (self.parity == "odd")) % 2


class Decoder:
    """Turns a line's changes into frames as they come.

    It looks at the middle of each bit, counted from the falling edge of the start bit. That is what
    a good receiver does, and not what those of the chip do in detail. `level` is that of the line
    before the first change. A line that is low has to go high before a frame can start.
    """

    def __init__(self, format, level=1):
        self.format = _format(format)
        self._bit_ps = self.format.bit_ps
        self._level = _level(level)
        self._now = 0
        self._start = None
        self._samples = []
        self._drift = Fraction(0)

    @property
    def now_ps(self) -> int:
        """How far the line has been read."""
        return self._now

    @property
    def start_ps(self) -> int | None:
        """When the frame that is coming in began. None: there is none."""
        return self._start

    @property
    def due_ps(self) -> int | None:
        """When the frame that is coming in will be complete. None: there is none."""
        return None if self._start is None else ceil(self._sample_ps(self.format.length - 1))

    def feed(self, time_ps, level) -> list[Received]:
        """The line has this level from time_ps on. Returns the frames that are complete by then.

        None is a line that nobody drives. It counts as high, as it is with the usual resistor.
        """
        level = _level(level)
        if type(time_ps) is not int or time_ps < self._now:
            raise ValueError(f"{time_ps!r} isn't a time from {self._now} on")
        found = self._look(lambda sample_ps: sample_ps < time_ps)
        self._now = time_ps
        if level == self._level:
            return found
        self._level = level
        if self._start is not None:
            if level == 0 and len(self._samples) == self.format.length - 1 > self._first_stop:
                found.append(self._end("stop"))
            else:
                self._see_edge(time_ps)
        if self._start is None and level == 0:
            self._start = time_ps
        return found

    def until(self, time_ps=None) -> list[Received]:
        """The frames that are complete at time_ps if nothing changes before. None: for good."""
        if time_ps is None:
            return self._look(lambda sample_ps: True)
        if type(time_ps) is not int or time_ps < self._now:
            raise ValueError(f"{time_ps!r} isn't a time from {self._now} on")
        self._now = time_ps
        return self._look(lambda sample_ps: sample_ps <= time_ps)

    @property
    def _first_stop(self):
        return self.format.length - self.format.stops

    def _sample_ps(self, number):
        return self._start + (number + Fraction(1, 2)) * self._bit_ps

    def _look(self, is_over):
        """Take the samples that are over. At most one frame can end by that."""
        while self._start is not None and is_over(self._sample_ps(len(self._samples))):
            self._samples.append(self._level)
            count = len(self._samples)
            if count == 1 and self._level:
                return [self._end("glitch")]
            if count == self._first_stop + 1 and not self._level:
                return [self._end("framing" if any(self._samples) else "break")]
            if count == self.format.length:
                return [self._end(None)]
        return []

    def _see_edge(self, time_ps):
        passed = time_ps - self._start
        off = passed - round(passed / self._bit_ps) * self._bit_ps
        self._drift = max(self._drift, off, key=abs)

    def _end(self, error):
        value = None
        if error != "glitch":
            places = self.format._places()
            bits = self._samples[1:1 + len(places)]
            value = sum(bit << place for bit, place in zip(bits, places, strict=True))
            if error in (None, "stop") and self.format.parity:
                if self._samples[1 + len(places)] != self.format._parity(bits):
                    error = "parity"
        frame = Received(
            time_ps=self._start,
            end_ps=self._start + floor(self.format.length * self._bit_ps),
            value=value,
            error=error,
            drift_ps=round(self._drift),
        )
        self._start, self._samples, self._drift = None, [], Fraction(0)
        return frame


class Line(Device):
    """What a machine keeps about one of its serial ports: `Machine.serial` attaches it."""

    def __init__(self, port):
        self.port = port
        self.level = None  # what the chip did to its output when this was attached
        self.changes = []  # of that output since then: (time_ps, level)
        self.free_ps = 0  # the end of what has been sent to the chip
        self._waiting = collections.deque()  # changes for the chip's input
        self._placed = collections.deque()  # the times of those that the machine has already
        self._refills = False  # whether a function of `at` is going to place more

    def attach(self, machine):
        chip_input, chip_output = PORTS[self.port]
        machine.attach(self, recorded=(chip_output,))
        machine.pin(chip_input).drive(1)
        machine.pin(chip_output).pull(1)
        self.level = machine.pin(chip_output).output
        self.free_ps = machine.time_ps

    def on_pins(self, machine, changes):
        self.changes += [(change.time_ps, change.level) for change in changes]

    def send(self, machine, changes, lasts_ps, start_ps):
        """Move the chip's input from start_ps on. Returns the time at which it is free again."""
        self.free_ps = start_ps + lasts_ps
        self._waiting += [(start_ps + time_ps, level) for time_ps, level in changes]
        self._place(machine)
        return self.free_ps

    def _place(self, machine):
        """Give the machine as many changes as it should hold, and come back for the rest."""
        now, pin = machine.time_ps, machine.pin(PORTS[self.port][0])
        while self._placed and self._placed[0] <= now:
            self._placed.popleft()
        while self._waiting and len(self._placed) < _ROOM:
            time_ps, level = self._waiting[0]
            if time_ps < now:
                raise SerialError(
                    f"too late for a change of {pin.name} at {in_ms(time_ps)}: the rate is too "
                    "high for the waits of a reset"
                )
            pin.drive(level, at=time_ps)
            self._placed.append(time_ps)
            self._waiting.popleft()
        if self._waiting and not self._refills:
            self._refills = True
            machine.at(max(self._placed[_ROOM // 2], now + 1), self._refill)

    def _refill(self, machine):
        self._refills = False
        self._place(machine)

    def stop(self, machine):
        """End what is being sent, wherever it is."""
        self._waiting.clear()
        self._placed.clear()
        pin = machine.pin(PORTS[self.port][0])
        pin.cancel()
        pin.drive(1)
        self.free_ps = machine.time_ps


class Serial:
    """The two lines of a serial port, from `Machine.serial`."""

    __slots__ = ("_line", "_machine")

    def __init__(self, machine, line):
        self._machine = machine
        self._line = line

    def __deepcopy__(self, memo):
        raise TypeError("a serial port belongs to its machine and can't be in a snapshot")

    def __repr__(self):
        return f"<serial port {self._line.port} of {self._machine.chip}>"

    def rx(self, data, baud=None, *, at=None, lasts_ps=None) -> int:
        """Send data to the chip. Returns the time at which the last stop bit will end.

        data is anything that `Format.encode` takes, and baud a rate or a Format. It begins now, or
        right after what is still being sent, or at the time `at`: nothing ever overlaps.

        Or data is a list of changes as `Format.encode` returns them, (time_ps, level), and there is
        no baud. Their times count from that beginning, and lasts_ps says when the line is free
        again, as the last change is the beginning of a stop bit at best.
        """
        raw = type(data) is list and data and all(type(item) is tuple for item in data)
        if raw:
            if baud is not None or lasts_ps is None:
                raise TypeError("a list of changes needs lasts_ps, and no baud")
            _check_changes(data, lasts_ps)
        elif baud is None or lasts_ps is not None:
            raise TypeError("data needs a baud, and only a list of changes has lasts_ps")
        else:
            format = _format(baud)
            data, lasts_ps = format.encode(data), format.duration_ps(data)
        now, free = self._machine.time_ps, self._line.free_ps
        start = max(now, free) if at is None else at
        if type(start) is not int or start < now:
            raise ValueError(f"at must be a time from {now} on, in whole picoseconds, not {at!r}")
        if start < free:
            raise ValueError(f"the line is busy until {in_ms(free)}")
        return self._line.send(self._machine, data, lasts_ps, start)

    def stop(self) -> None:
        """End what is being sent to the chip at this very moment. The line is at rest then."""
        self._line.stop(self._machine)

    def on_frame(self, function, baud) -> None:
        """Have function(machine, frame) called for each frame from the chip, from now on.

        That is at the end of its last stop bit, or up to one instruction later. A frame that is
        bad for another reason than its parity comes as soon as that is certain. The function may do
        all that one of `Machine.at` may, so also call `rx`. It stays for as long as the machine.
        """
        if not callable(function):
            raise TypeError(f"{function!r} can't be called")
        _Listener(self._line.port, function, _format(baud)).attach(self._machine)

    def frames(self, baud, *, since=0, until=None) -> list[Received]:
        """All that the chip has sent since the first call of `Machine.serial` for this port.

        baud is a rate or a Format. A frame on its way isn't there yet. With since the reading
        begins at that time, as if nothing had been before: the line should be at rest there. A
        frame that begins at until or later isn't in the list, and one that begins before is, even
        if it ends later.
        """
        if self._machine._in_function:
            raise RuntimeError(
                "what the chip has sent isn't complete inside a function or a device: read it "
                "between two runs, or use on_frame"
            )
        changes = self._line.changes
        first = bisect.bisect_left(changes, since, key=lambda change: change[0])
        decoder = Decoder(baud, changes[first - 1][1] if first else self._line.level)
        found = []
        for time_ps, level in changes[first:]:
            found += decoder.feed(time_ps, level)
            if until is not None and time_ps >= until and decoder.start_ps in (None, time_ps):
                break  # all that began before is complete
        else:
            found += decoder.until(max(self._machine.time_ps, decoder.now_ps))
        return [frame for frame in found if until is None or frame.time_ps < until]

    def sent(self, baud, *, since=0, until=None) -> bytes:
        """The bytes of `frames`. SerialError if one of them has an error."""
        frames = self.frames(baud, since=since, until=until)
        for frame in frames:
            if frame.error:
                raise SerialError(f"the chip sent {_text(frame)} at {in_ms(frame.time_ps)}")
        if _format(baud).bits > 8:
            raise ValueError("9 bits don't fit a byte: use frames")
        return bytes(frame.value for frame in frames)


# ---- The scripted other side ----


@dataclass(frozen=True)
class Send:
    """Send data, as for `Format.encode`, after_ms after the step before."""

    data: object
    after_ms: int | float | Fraction = 0


@dataclass(frozen=True)
class Expect:
    """Wait until the chip has sent just these bytes. Anything else in their place is an error."""

    data: object
    within_ms: int | float | Fraction | None = 1000


@dataclass(frozen=True)
class Answer:
    """Wait for so many bytes, and send what function(bytes) returns, after_ms after the last."""

    count: int
    function: object
    after_ms: int | float | Fraction = 0
    within_ms: int | float | Fraction | None = 1000


@dataclass(frozen=True)
class Pause:
    """Let time pass. What the chip sends meanwhile is kept for the next Expect or Answer."""

    ms: int | float | Fraction


@dataclass(frozen=True)
class Rate:
    """Go on at another rate, or in another Format, in both directions."""

    baud: object


class _Follower(Device):
    """A device that reads the frames from the chip as they come."""

    def _follow(self, machine, format):
        output = PORTS[self.port][1]
        machine.serial(self.port)
        machine.attach(self, output)
        self._alarms = set()  # the times for which `at` has been asked
        self._decoder = Decoder(format, machine.pin(output).output)
        self._decoder.until(machine.time_ps)

    def on_pin(self, machine, change):
        # The same instruction may have made more changes. So nothing is known about the time after
        # this one before `_alarm`, which comes when all have been told.
        self._go_on(machine, self._decoder.feed(change.time_ps, change.level))

    def load(self, state):
        if state["about"] != self.about:
            there, here = (text if len(text) < 300 else text[:300] + "..."
                           for text in (state["about"], self.about))
            raise ValueError(f"the snapshot has {there}, and here is {here}")
        vars(self).update(state)

    def _alarm(self, machine):
        now = machine.time_ps
        self._alarms = {time_ps for time_ps in self._alarms if time_ps > now}
        self._go_on(machine, self._decoder.until(now))

    def _wake(self, machine, *times):
        """Ask to be called when the next frame is complete, and at these times."""
        for time_ps in (self._decoder.due_ps, *times):
            if time_ps is not None:
                time_ps = max(time_ps, machine.time_ps + 1)
                if time_ps not in self._alarms:
                    self._alarms.add(time_ps)
                    machine.at(time_ps, self._alarm)


class _Listener(_Follower):
    """Calls a function for each frame: `Serial.on_frame` attaches it."""

    def __init__(self, port, function, format):
        self.port = port
        self.function = function
        self.format = format
        self.about = f"a function for the frames of port {port} in {format}"
        self._ready = []  # (when to tell it, frame)

    def attach(self, machine):
        self._follow(machine, self.format)
        self._wake(machine)

    def save(self):
        return {name: value for name, value in vars(self).items() if name != "function"}

    def _go_on(self, machine, frames):
        now = machine.time_ps
        self._ready += [
            (frame.end_ps if frame.error in (None, "parity") else now, frame) for frame in frames
        ]
        try:
            while self._ready and self._ready[0][0] <= now:
                self.function(machine, self._ready.pop(0)[1])
        finally:
            self._wake(machine, *(time_ps for time_ps, _ in self._ready[:1]))


class Peer(_Follower):
    """The other side of a serial port, which follows a script: a list of the steps above.

        peer = Peer("sio", [Expect(b"?"), Send(b"ok", after_ms=2)], 9600)
        peer.attach(m)
        peer.finish(m)

    The script begins when the peer is attached. Each step starts at the exact time at which the
    one before ended: for bytes from the chip the end of their last stop bit. `received` has all
    frames from the chip, `done` says whether the script is over, and `waiting` what it waits for.
    A Peer plays its script once, so each machine needs its own.
    """

    def __init__(self, port, script, baud):
        if port not in PORTS:
            raise ValueError(_no_port(port))
        self.port = port
        if type(script) not in (list, tuple):
            raise TypeError(f"a script must be a list of steps, not {type(script).__name__}")
        self.script = tuple(script)
        self.format = _format(baud)
        self.received: list[Received] = []
        self.done = False
        self.failure = ""  # why the script ended too early
        self._check()
        self._step = 0
        self._read = 0  # how many of `received` the steps have taken
        self._stopped = False
        self._clock = 0  # when the last step ended or will end
        self._since = None  # when the wait of this step began
        self._begun = False
        # What the chip has done to its output, (time_ps, level), for a Rate to begin with
        self._seen = []
        self._begin = 0  # the time from which the present format counts,
        self._reread = 0  # and how many of `received` are older
        self._last_rate = max(
            (number for number, step in enumerate(self.script) if isinstance(step, Rate)),
            default=-1)
        steps = ", ".join(map(_describe, self.script))
        self.about = f"a script for port {port} in {self.format}: [{steps}]"

    def _check(self):
        """Find a mistake in the script when it is given, not in the middle of a run."""
        format = self.format
        for number, step in enumerate(self.script, 1):
            try:
                match step:
                    case Send(data, after_ms):
                        format.duration_ps(data)
                        _ps(after_ms)
                    case Expect(data, within_ms):
                        if not _values(data, format):
                            raise ValueError("nothing to expect")
                        _ps(within_ms or 0)
                    case Answer(count, function, after_ms, within_ms):
                        if type(count) is not int or count < 1 or not callable(function):
                            raise ValueError("an Answer needs a count from 1 on and a function")
                        _ps(after_ms), _ps(within_ms or 0)
                    case Pause(ms):
                        _ps(ms)
                    case Rate(baud):
                        format = _format(baud)
                    case _:
                        raise TypeError(f"{step!r} isn't a step")
            except (TypeError, ValueError) as error:
                error.add_note(f"in step {number} of the script")
                raise

    def attach(self, machine):
        if self._begun:
            raise ValueError("this Peer has begun its script already: make a new one")
        self._follow(machine, self.format)
        self._begun = True
        self._clock = machine.time_ps
        self._begin = machine.time_ps
        self._seen.append((machine.time_ps, machine.pin(PORTS[self.port][1]).output))
        self._go_on(machine, [], settled=True)

    def on_pin(self, machine, change):
        if self._step <= self._last_rate:
            self._seen.append((change.time_ps, change.level))
        super().on_pin(machine, change)

    def _alarm(self, machine):
        now = machine.time_ps
        self._alarms = {time_ps for time_ps in self._alarms if time_ps > now}
        self._go_on(machine, [], settled=True)

    def save(self):
        # Not the script, as a copy of a function in it could act on a copy of its object.
        return {name: value for name, value in vars(self).items() if name != "script"}

    def finish(self, machine, ms=1000, *, allow=()) -> None:
        """Run the machine until the script is over and its last bit is out, a millisecond at a
        time. SerialError if that takes longer than ms, with what the script waits for.

        allow: reasons to stop after which it goes on, such as "reset". Others raise StopError.
        """
        if not any(device is self for device, _, _ in machine._attached):
            raise ValueError("this Peer isn't attached to that machine")
        end = machine.time_ps + _ps(ms)
        while not self.done:
            if self.failure or self._stopped:
                raise SerialError(self.failure or f"the script for port {self.port} was stopped")
            left = end - machine.time_ps
            if left <= 0:
                raise SerialError(f"the script isn't over after {ms} ms: {self.waiting}")
            before = machine.time_ps
            stop = machine.run_for(ms=min(1, Fraction(left, 10**9)), allow=allow)
            if machine.time_ps == before:
                raise SerialError(f"the machine doesn't go on, {stop.reason}: {self.waiting}")

    def stop(self, machine) -> None:
        """End the script here, as if the other side had been switched off.

        A byte on its way to the chip is cut, and the line is at rest. `received` gets nothing more.
        Another Peer can be attached then, to try again.
        """
        self._stopped = True
        machine.serial(self.port).stop()

    @property
    def waiting(self) -> str:
        """Which step the script is at, and what that waits for. "" if it is over."""
        if self.done:
            return ""
        if self._stopped:
            return "nothing, as it was stopped"
        if self._step == len(self.script):
            return f"the last bit goes out at {in_ms(self._clock)}"
        step = self.script[self._step]
        text = f"step {self._step + 1} of {len(self.script)} waits "
        if not isinstance(step, (Expect, Answer)):
            return text + f"for {in_ms(self._clock)}"
        got = " ".join(_text(frame) for frame in self.received[self._read:]) or "nothing"
        if isinstance(step, Expect):
            wanted = " ".join(f"{value:02x}" for value in _values(step.data, self.format))
        else:
            wanted = f"{step.count} byte{'s' * (step.count > 1)}"
        since = self._clock if self._since is None else self._since
        return text + f"for {wanted} since {in_ms(since)}, and has got {got}"

    def _go_on(self, machine, frames, settled=False):
        """Take the steps that can be taken now, and ask to be called for the next one.

        settled: all that the chip has done up to now has been told.
        """
        now = machine.time_ps
        if self._stopped:
            return
        self.received += frames
        if settled:
            self.received += self._decoder.until(now)
        while (not self.failure and self._step < len(self.script)
               and self._take(machine, now, settled)):
            self._step += 1
            self._since = None
        times = []
        if self._step == len(self.script) and not self.done:
            self.done = now >= self._clock
            if not self.done:
                times.append(self._clock)
        elif not self.done and not self.failure:
            step = self.script[self._step]
            if isinstance(step, Rate):
                times.append(self._clock)
            elif step.within_ms is not None:
                times.append(self._since + _ps(step.within_ms))
        self._wake(machine, *times)

    def _take(self, machine, now, settled):
        """Take one step. False if it has to wait."""
        match self.script[self._step]:
            case Send(data, after_ms):
                self._send(machine, now, data, after_ms)
            case Pause(ms):
                self._clock = max(self._clock, now) + _ps(ms)
            case Rate(baud):
                if now < self._clock:
                    return False
                self._read_again(_format(baud))
                if settled:
                    self.received += self._decoder.until(now)
            case Expect(data, within_ms):
                values = _values(data, self.format)
                frames = self._next(now, settled, len(values), within_ms, values)
                return frames is not None
            case Answer(count, function, after_ms, within_ms):
                frames = self._next(now, settled, count, within_ms)
                if frames is None:
                    return False
                values = [frame.value for frame in frames]
                data = function(values if self.format.bits > 8 else bytes(values))
                if data is not None:
                    self._send(machine, now, data, after_ms)
        return True

    def _send(self, machine, now, data, after_ms):
        line = machine.serial(self.port)._line
        start = max(self._clock + _ps(after_ms), now, line.free_ps)
        self._clock = line.send(
            machine, self.format.encode(data), self.format.duration_ps(data), start)

    def _read_again(self, format):
        """From now on in this format, and with it what the chip has sent since its last whole byte.

        The step's end may be over by an instruction, and a chip whose rate is a bit higher begins
        its next byte before that end. So it is from the middle of that byte's first stop bit, or
        of the start bit after a glitch: from there on another byte can begin.
        """
        old, self.format = self.format, format
        end = self._clock - old.bit_ps / 2
        while (len(self.received) > max(self._read, self._reread)
               and self.received[-1].time_ps >= end):
            self.received.pop()
        if len(self.received) > self._reread:
            last = self.received[-1]
            bits = 0 if last.error == "glitch" else old.length - old.stops
            self._begin = last.time_ps + ceil((bits + Fraction(1, 2)) * old.bit_ps)
        self._reread, begin = len(self.received), self._begin
        first = bisect.bisect_left(self._seen, begin, key=lambda change: change[0])
        self._decoder = Decoder(self.format, self._seen[max(first - 1, 0)][1])
        self._decoder.until(begin)
        for change in self._seen[first:]:
            self.received += self._decoder.feed(*change)
        del self._seen[:max(first - 1, 0)]

    def _next(self, now, settled, count, within_ms, values=None):
        """The next frames from the chip, or None if there aren't so many yet."""
        if self._since is None:
            self._since = max(self._clock, now)
        frames = self.received[self._read:self._read + count]
        for number, frame in enumerate(frames):
            if frame.error or values and frame.value != values[number]:
                self._fail(f"{self.waiting}: {_text(frame)} at {in_ms(frame.time_ps)} is wrong")
        if len(frames) == count:
            self._read += count
            self._clock = max(self._clock, frames[-1].end_ps)
            return frames
        if settled and within_ms is not None and now >= self._since + _ps(within_ms):
            self._fail(f"{self.waiting}, after {within_ms} ms")
        return None

    def _fail(self, text):
        self.failure = f"the script for port {self.port} has failed: {text}"
        raise SerialError(self.failure)


def _describe(step):
    """A step as text, which is the same for the same function in another machine's script."""
    if isinstance(step, Answer):
        name = getattr(step.function, "__qualname__", type(step.function).__name__)
        return (f"Answer({step.count}, {name}, after_ms={step.after_ms}, "
                f"within_ms={step.within_ms})")
    return repr(step)


def _no_port(name):
    return f"there is no serial port {name!r}, only {' and '.join(map(repr, PORTS))}"


def _format(baud):
    return baud if isinstance(baud, Format) else Format(baud)


def _level(level):
    if level not in (None, 0, 1):
        raise ValueError(f"a level must be 0, 1 or None, not {level!r}")
    return 1 if level is None else int(level)


def _check_changes(changes, lasts_ps):
    """Refuse changes that a line can't have, or that would run into what follows them."""
    before = -1
    for change in changes:
        if len(change) != 2 or type(change[0]) is not int or change[1] not in (0, 1):
            raise ValueError(f"{change!r} isn't a change: (time_ps, level), with 0 or 1")
        if change[0] <= before:
            raise ValueError(f"the change at {change[0]} ps doesn't come after {before} ps")
        before = change[0]
    if not changes[-1][1]:
        raise ValueError("the line must be high after the last change")
    if type(lasts_ps) is not int or lasts_ps < before:
        raise ValueError(f"lasts_ps must be a whole number from {before} on, not {lasts_ps!r}")


def _is_number(value):
    return type(value) in (int, float, Fraction) and abs(value) < 1 << 64  # no NaN either


def _positive(value, what):
    if not _is_number(value) or value <= 0:
        raise ValueError(f"{what} must be a number above 0, not {value!r}")
    return Fraction(value)


def _ps(ms):
    if not _is_number(ms) or ms < 0:
        raise ValueError(f"a time in ms must be a number from 0 on, not {ms!r}")
    return round(Fraction(ms) * 10**9)


def _values(data, format):
    """The bytes of an Expect as a list of numbers."""
    values = [data] if type(data) is int else list(data)
    for value in values:
        format._front(value)
    return values


def _text(frame):
    value = "" if frame.value is None else f"{frame.value:02x}"
    return " ".join(filter(None, (value, frame.error and f"({frame.error})")))
