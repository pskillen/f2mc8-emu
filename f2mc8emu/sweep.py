"""Cut the power at many points of an update, and look what comes of each cut.

docs/sweep.md has an example. `sweep` is all there is to call.
"""

import bisect
from dataclasses import dataclass
from fractions import Fraction

from .machine import UNKNOWN, FlashEvent
from .report import in_ms

_MS = 10**9  # in picoseconds


@dataclass(frozen=True)
class Trial:
    """One cut, and what came of it.

    `during` says what flash was doing, or is "" if it was idle. Then all kinds of unknown bytes
    are the same, and only one was tried. `error` is what `check` has raised, or None.
    """

    time_ps: int
    unknown: str
    during: str
    error: Exception | None = None

    def __str__(self):
        text = f"{in_ms(self.time_ps)}, {self.during or 'no write to flash'}"
        text += f", {self.unknown}" if self.during else ""
        return f"{text}: {type(self.error).__name__}: {self.error}" if self.error else text


@dataclass(frozen=True)
class Sweep:
    """All cuts of a `sweep`. `failures` has those after which `check` has raised an error."""

    cuts: tuple[Trial, ...]
    lasted_ps: int  # the time from the beginning until `done`

    @property
    def failures(self) -> tuple[Trial, ...]:
        return tuple(cut for cut in self.cuts if cut.error)

    def __str__(self):
        points = len({cut.time_ps for cut in self.cuts})
        failures = self.failures
        text = (f"{len(self.cuts)} cuts at {points} points in {in_ms(self.lasted_ps)}, "
                f"{len(failures) or 'none'} failed")
        lines = [f"  {failure}" for failure in failures[:20]]
        if len(failures) > 20:
            lines.append(f"  and {len(failures) - 20} more")
        return "\n".join([text, *lines])


def sweep(subject, *, done, check, cut=None, unknown=UNKNOWN, points=100, limit_ms=60_000,
          allow=(), flash=True) -> Sweep:
    """Run an update to its end, then once more, and cut the power at many points on the way.

    subject: a Machine or a Pair, set up so that the update begins if it runs on.
    done(subject): whether the update is over. It is asked each millisecond.
    check(subject): called after each cut. It runs the chip on, and raises an error if something is
    wrong; an AssertionError or any other, such as the StopError of a run that ends early.
    cut(subject, unknown): what happens at each point, usually subject.power_cut(unknown=unknown). A
    reset does as well.
    unknown: the kinds of unknown bytes to try at a point at which flash is being written.
    points: how many, or a list of times in picoseconds, as in `Trial.time_ps`.
    allow: reasons to stop, such as "reset", that are part of the update.
    flash: False if the update may do without writing flash, for example if it is about RAM.

    ValueError if there was nothing to cut: `done` holds at the start, or flash isn't written.
    After each cut `subject` goes back to the moment before it, and in the end to where it was in
    the beginning. Only what is in its snapshots goes back: not a list that `done` or `check` fills.
    """
    kinds = (unknown,) if isinstance(unknown, str) else tuple(unknown)
    if not kinds or not set(kinds) <= set(UNKNOWN):
        raise ValueError(f"unknown must be some of {', '.join(UNKNOWN)}, not {unknown!r}")
    if type(points) is int and points < 1:
        raise ValueError(f"points must be at least 1, not {points}")
    if cut is None:
        def cut(subject, unknown):
            subject.power_cut(unknown=unknown)
    if done(subject):
        raise ValueError("nothing to cut: done says at the start that the update is over")
    machines = getattr(subject, "machines", (subject,))
    beginning, begin_ps = subject.snapshot(), subject.time_ps
    try:
        for machine in machines:
            machine.record_flash()
        logged = [len(machine.log) for machine in machines]
        end_ps = begin_ps + round(Fraction(limit_ms) * _MS)
        while not done(subject):
            if subject.time_ps >= end_ps:
                raise ValueError(f"the update isn't done after {limit_ms} ms")
            subject.run_to(min(subject.time_ps + _MS, end_ps), allow=allow)
        end_ps = subject.time_ps
        logs = [[entry for entry in machine.log[first:] if type(entry) is FlashEvent]
                for machine, first in zip(machines, logged, strict=True)]
        if flash and not any(logs):
            raise ValueError("nothing to cut: the update doesn't write flash. If that is right, "
                             "say flash=False")
        if type(points) is int:
            points = _choose(logs, begin_ps, end_ps, points)
        subject.restore(beginning)
        for machine in machines:
            machine.record_flash()
        cuts = []
        for time_ps in sorted(set(points)):
            subject.run_to(time_ps, allow=allow)
            cuts += _cut_here(subject, machines, time_ps, kinds, cut, check)
    finally:
        subject.restore(beginning)
    return Sweep(tuple(cuts), end_ps - begin_ps)


def _cut_here(subject, machines, time_ps, kinds, cut, check):
    before, found = subject.snapshot(), []
    logged = [len(machine.log) for machine in machines]
    for kind in kinds:
        during, error = "", None
        try:
            try:
                cut(subject, kind)
            finally:
                during = " and ".join(
                    _describe(entry) for machine, first in zip(machines, logged, strict=True)
                    for entry in machine.log[first:]
                    if type(entry) is FlashEvent and entry.what == "cut")
            check(subject)
        except Exception as caught:
            error = caught.with_traceback(None)
        found.append(Trial(time_ps, kind, during, error))
        subject.restore(before)
        if not during:
            break  # nothing is unknown, so another kind would be the same again
    return found


def _describe(event):
    if event.addr is not None:
        return f"{event.value:02x} on its way to {event.addr:04x}"
    return f"erasing {', '.join(event.sectors)}"


def _jobs(events, end_ps):
    """(begin, end, whether it erases) of all that one chip does to its flash."""
    jobs, running = [], []
    for event in events:
        if event.what in ("programs", "erases"):
            running.append((event.time_ps, event.what == "erases"))
        else:
            jobs += [(first, event.time_ps, erases) for first, erases in running]
            running = []
    return jobs + [(first, end_ps, erases) for first, erases in running]


def _choose(logs, begin_ps, end_ps, count):
    """Times at which a cut may matter: in each write, and between it and the next of any chip.

    `logs` has the events of each chip. If there are too many times, all of the first and last write
    and of each erase stay, and of the others as many as there is room for, at even distances. If
    there are too few, the rest is spread over the whole time.
    """
    jobs = sorted(job for events in logs for job in _jobs(events, end_ps))
    begins = [first for first, _, _ in jobs]
    vital, others = {begin_ps, end_ps}, set()
    for number, (first, last, erases) in enumerate(jobs):
        times = {first + 1, (first + last) // 2}
        following = bisect.bisect_right(begins, last)
        after = begins[following] if following < len(begins) else end_ps
        if after > last:
            times.add((last + after) // 2)
        if erases:
            times |= {first + (last - first) * n // 4 for n in (1, 3)}
        if erases or number in (0, len(jobs) - 1):
            vital |= times
        else:
            others |= times
    vital = _spread(sorted(vital), count)
    chosen = set(vital) | set(_spread(sorted(others - set(vital)), count - len(vital)))
    missing = count - len(chosen)
    length_ps = end_ps - begin_ps
    return chosen | {begin_ps + length_ps * (2 * n + 1) // (2 * missing) for n in range(missing)}


def _spread(times, count):
    """So many of them, at even distances."""
    if len(times) <= count:
        return times
    return [times[(2 * n + 1) * len(times) // (2 * count)] for n in range(count)]
