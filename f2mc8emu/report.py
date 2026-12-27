"""What a run rests on, and what a tester should look at before believing it."""

from dataclasses import dataclass
from typing import NamedTuple


class Assumption(NamedTuple):
    title: str
    always: bool  # whether it goes in a report's first half; docs/report.md has the reasons


# The points of docs/assumptions.md, by number, with the titles they have there.
ASSUMPTIONS = {
    1: Assumption("H after an instruction that isn't an addition or a subtraction", False),
    2: Assumption("H after a word operation, a comparison, or INC and DEC", False),
    3: Assumption("A request right after I, IL or its level changed", True),
    4: Assumption("A store into the next instruction", False),
    5: Assumption("DAA where its table has no line", False),
    6: Assumption("Division by zero", False),
    7: Assumption("Opcode 44", False),
    8: Assumption("Addresses past either end of memory", False),
    9: Assumption("Stacking PS over its own mirror at 0078", False),
    10: Assumption("A direct word at the edge of a bank", False),
    11: Assumption("One or two cycles for CMPW A and XCHW A,SP", True),
    12: Assumption("A more urgent request right after an interrupt entry", True),
    13: Assumption("A mode byte other than 00", True),
    14: Assumption("How many cycles the known extras take", True),
    15: Assumption("A new RP or DP in the very next instruction", True),
    16: Assumption("An event inside an instruction that uses its block", True),
    17: Assumption("When a new clock setting takes effect", True),
    18: Assumption("Which oscillators a reset waits for", True),
    19: Assumption("Where the sub-CR timer and the prescaler start", True),
    20: Assumption("The time-base counter when its clock changes", True),
    21: Assumption("Several oscillators to wait for", True),
    22: Assumption("How much a trim step changes", False),
    23: Assumption("A watchdog whose sub-CR clock is switched off", False),
    24: Assumption("How soon a sleep begins and ends", True),
    25: Assumption("A pin that a peripheral drives, read while its direction bit is 1", False),
    26: Assumption("The level of an input that is switched off", False),
    27: Assumption("Port register bits without a pin", False),
    28: Assumption("Data 0 for the reset pin while it can't output a reset", False),
    29: Assumption("The reset pin changes its function while its data bit is 0", False),
    30: Assumption("How many counts a period of the composite timer has", True),
    31: Assumption("The first period of the composite timer, and one with a clear in it", True),
    32: Assumption("Settings of a composite timer that runs or is just being started", False),
    33: Assumption("The upper composite timer in 16-bit operation", False),
    34: Assumption("What the data registers of a composite timer take and give", False),
    35: Assumption("Where the LIN-UART samples a bit", False),
    36: Assumption("The LIN-UART after the first stop bit", False),
    37: Assumption("When the LIN-UART begins a byte, and raises TDRE", True),
    38: Assumption("The LIN-UART disturbed in the middle of a byte", False),
    39: Assumption("The LIN-UART's received data after an error", False),
    40: Assumption("When the UART/SIO begins to send", True),
    41: Assumption("Where the UART/SIO samples a bit", False),
    42: Assumption("Settings of the UART/SIO that change in the middle of a byte", False),
    44: Assumption("The first pulses of the UART/SIO's baud rate generator", True),
    45: Assumption("How long a reset holds the reset pin low", True),
    46: Assumption("A crystal without its pins", False),
    47: Assumption("The reset output of a member whose pin can't be a port pin", False),
    50: Assumption("The toggle bit, read by code that runs in flash", False),
    51: Assumption("How long erasing takes", False),
    52: Assumption("What a reset leaves in flash that is being written or erased", False),
    53: Assumption("How a chip gives up on programming a 1 over a 0", False),
    54: Assumption("A command to flash after a flag was cleared", False),
    55: Assumption("Addresses in commands while two sectors are swapped", False),
    56: Assumption("What the protection byte does to a program's own commands", False),
    57: Assumption("A trim of the main CR clock other than the factory's", False),
    58: Assumption("When the flag of a failed job comes", False),
    59: Assumption("How close the writes of a command have to be", False),
    60: Assumption("What a job that was made to fail does and leaves", False),
}
MODE_BYTE = 13  # in the second half after all if the byte is in the image
NEVER_MARKED = 14  # every cycles_with_extras rests on it

NOTES = {
    "undefined-opcode": "an opcode that isn't an instruction, passed over",
    "divide-by-zero": "a division by zero, passed over",
    "fetch-unwritten": "code that nothing has written, run anyway",
    "read-unwritten": "a read of memory that nothing has written",
    "pin-floating": "a read of a pin whose level nothing decided, which gave 0 or 1 by the seed",
    "flash-unknown": "a read of flash that a reset had interrupted, or code there",
    "flash-ignored": "a write to flash that the chip ignores",
    "strict": "something that a strict rule forbids, done all the same",
    "trim-lost": "a reset without a trim for the main CR clock, which the program has erased",
    "unbuilt-read": "a read of a register that isn't modelled, which gave its reset value",
}
# Not trouble, but no end that anyone asked for
_ENDINGS = ("not-started", "log-limit", "reset", "asleep")


@dataclass(frozen=True)
class Unusual:
    """Something that a run did and that a tester should know.

    `what` is the number of an assumption, the reason of a note as in `Machine.notes`, or
    "ending" for a run that ended badly.
    """

    what: int | str
    count: int
    text: str

    def __str__(self):
        return f"{self.text} ({_times(self.count)})"


@dataclass(frozen=True)
class Report:
    """The state of a machine's counts when it was asked. `str` gives all of it as text.

    A test can end with `self.assertFalse(m.report().unusual)`; docs/report.md says what that
    covers. Code that reads PS leaves assumption 1 or 2 there most of the time.

    All counts are since the machine was made, except lowest_sp, which starts again at a reset.
    """

    chip: str
    settings: tuple[str, ...]
    cycles: int
    cycles_with_extras: int
    instructions: int
    lowest_sp: int | None
    assumed: dict[int, int]
    unusual: tuple[Unusual, ...]
    cycles_asleep: int = 0
    time_ps: int | None = None  # None: this chip keeps no time

    def __str__(self):
        lowest = "no push" if self.lowest_sp is None else f"{self.lowest_sp:04x}"
        rows = [
            ("chip", self.chip),
            *(("setting", text) for text in self.settings),
            ("cycles", f"{self.cycles} by the manual's tables, "
                       f"{self.cycles_with_extras} with extras"),
            *([] if self.time_ps is None else [("time", self._time())]),
            ("instructions", self.instructions),
            ("lowest SP", lowest),
        ]
        unusual = {item.what for item in self.unusual}
        for number, (title, always) in ASSUMPTIONS.items():
            if always and number not in unusual:
                count = self.assumed.get(number, 0)
                used = f"relied on {_times(count)}" if count else "not relied on"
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

    def _time(self):
        slept = f", asleep for {self.cycles_asleep} more cycles" if self.cycles_asleep else ""
        return in_ms(self.time_ps) + slept


def in_ms(time_ps):
    """A time as text, exactly."""
    whole, rest = divmod(time_ps, 10**9)
    return f"{whole}.{rest:09}".rstrip("0").rstrip(".") + " ms"


def is_bad(stop):
    """Whether a tester has to know that a run ended like this."""
    return stop.trouble or stop.reason in _ENDINGS


def find_unusual(assumed, notes, endings, wrong_mode):
    """What belongs in the second half. `endings` has the text and count of bad ones.

    `wrong_mode` says that an image had another mode byte than 00. That is listed even before
    a reset has read the byte.
    """
    if wrong_mode:
        assumed = {**assumed, MODE_BYTE: assumed.get(MODE_BYTE, 0)}
    found = [
        Unusual(number, count, f"assumption {number}: {ASSUMPTIONS[number].title}")
        for number, count in assumed.items()
        if not ASSUMPTIONS[number].always or number == MODE_BYTE and wrong_mode
    ]
    found += [
        Unusual(reason, count, f"{reason}: {NOTES.get(reason, 'passed over')}")
        for reason, count in notes.items()
    ]
    found += [Unusual("ending", count, f"a run ended with {text}") for text, count in endings]
    return tuple(found)


def _times(count):
    return {0: "no reset has read one yet", 1: "once"}.get(count, f"{count:,} times")
