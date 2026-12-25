"""What a run rests on, and what a tester should look at before believing it."""

from dataclasses import dataclass
from typing import NamedTuple


class Assumption(NamedTuple):
    title: str
    always: bool  # which half of a report it goes in; docs/report.md has the reasons


# The points of docs/assumptions.md, by number, with the titles they have there.
ASSUMPTIONS = {
    1: Assumption("H after an instruction that isn't an addition or a subtraction", False),
    2: Assumption("H after a word operation, a comparison, or INC and DEC", False),
    3: Assumption("A request right after I or IL changed", False),
    4: Assumption("A store into the next instruction", False),
    5: Assumption("DAA where its table has no line", False),
    6: Assumption("Division by zero", False),
    7: Assumption("Opcode 44", False),
    8: Assumption("Addresses past either end of memory", False),
    9: Assumption("Stacking PS over its own mirror at 0078", False),
    10: Assumption("A direct word at the edge of a bank", False),
    11: Assumption("One or two cycles for CMPW A and XCHW A,SP", True),
    12: Assumption("A more urgent request right after an interrupt entry", False),
    13: Assumption("A mode byte other than 00", True),
    14: Assumption("How many cycles the known extras take", True),
    15: Assumption("A new RP or DP in the very next instruction", True),
}
NEVER_MARKED = 14  # every cycles_with_extras rests on it

NOTES = {
    "undefined-opcode": "an opcode that isn't an instruction, passed over",
    "divide-by-zero": "a division by zero, passed over",
    "fetch-unwritten": "code that nothing has written, run anyway",
    "read-unwritten": "a read of memory that nothing has written",
    "unbuilt-read": "a read of a register that isn't modelled, which gave its reset value",
}
_ENDINGS = ("not-started", "log-limit")  # not trouble, but no end that anyone asked for


@dataclass(frozen=True)
class Unusual:
    """Something that a run did and that a tester should know.

    `what` is the number of an assumption, the reason of a note as in `Machine.notes`, or
    "last-run" if that run ended in trouble.
    """

    what: int | str
    count: int
    text: str

    def __str__(self):
        return f"{self.text} ({_times(self.count)})" if self.what != "last-run" else self.text


@dataclass(frozen=True)
class Report:
    """The state of a machine's counts when it was asked. `str` gives all of it as text.

    `unusual` is empty after an ordinary run, so a test can end with
    `self.assertFalse(m.report().unusual)`. All counts are since the machine was made, except
    lowest_sp, which starts again at a reset.
    """

    chip: str
    settings: tuple[str, ...]
    cycles: int
    cycles_with_extras: int
    instructions: int
    lowest_sp: int | None
    assumed: dict[int, int]
    unusual: tuple[Unusual, ...]

    def __str__(self):
        lowest = "no push" if self.lowest_sp is None else f"{self.lowest_sp:04x}"
        rows = [
            ("chip", self.chip),
            *(("setting", text) for text in self.settings),
            ("cycles", f"{self.cycles} by the manual's tables, "
                       f"{self.cycles_with_extras} with extras"),
            ("instructions", self.instructions),
            ("lowest SP", lowest),
        ]
        for number, (title, always) in ASSUMPTIONS.items():
            if always:
                used = _times(self.assumed.get(number, 0))
                if number == NEVER_MARKED:
                    used = "in every count with extras"
                rows.append((f"assumption {number}", f"{title} ({used})"))
        lines = ["Always true of this emulator:"]
        lines += [f"  {name:<13}  {value}" for name, value in rows]
        if self.unusual:
            lines += ["This run did something unusual:", *(f"  {item}" for item in self.unusual)]
        else:
            lines.append("This run did nothing unusual.")
        return "\n".join(lines)


def is_bad(stop):
    """Whether a tester has to know that a run ended like this."""
    return stop.trouble or stop.reason in _ENDINGS


def find_unusual(assumed, notes, ending):
    """What belongs in the second half. `ending` is a bad Stop and its text, or None."""
    found = [
        Unusual(number, count, f"assumption {number}: {ASSUMPTIONS[number].title}")
        for number, count in assumed.items()
        if not ASSUMPTIONS[number].always
    ]
    found += [
        Unusual(reason, count, f"{reason}: {NOTES.get(reason, 'passed over')}")
        for reason, count in notes.items()
    ]
    if ending:
        found.append(Unusual("last-run", 1, f"the last run ended with {ending[1]}"))
    return tuple(found)


def _times(count):
    return {0: "never", 1: "once"}.get(count, f"{count:,} times")
