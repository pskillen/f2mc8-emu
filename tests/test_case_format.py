"""The format checker reports each kind of mistake under the rule it breaks."""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.cases.tools.check_cases import Checker

FOLDER = Path(__file__).parent / "cases"
OPS, IRQ, RESET, POINTS = "op-2.json", "interrupt.json", "reset.json", "open-points.json"


def always(entry):
    return True


def first(entries, test=always):
    return next(entry for entry in entries if test(entry))


def has_access(kind):
    def test(case):
        return any(a[0] == kind and a[1] != "0078" for a in case["expect"].get("bus", []))

    return test


def is_undefined(case):
    return case["expect"]["kind"] == "undefined"


def has_open_cycles(case):
    return case["expect"].get("cycles", 0) is None


def why(name):
    return lambda point: point["why"] == name


def put(path, value, test=always):
    """An edit that sets one field of the first entry that passes `test`."""

    def edit(entries):
        place = first(entries, test)
        for key in path[:-1]:
            place = place[key]
        place[path[-1]] = value

    return edit


def drop(*path):
    def edit(entries):
        place = entries[0]
        for key in path[:-1]:
            place = place[key]
        del place[path[-1]]

    return edit


def open_item(item, point, times=1, **more):
    def edit(entries):
        entries[0]["open"] += [{"item": item, "point": point, **more}] * times

    return edit


def requests(*numbers, **levels):
    levels = {name[1:]: level for name, level in levels.items()}
    return put(["start", "irq"], {"requests": list(numbers), "levels": levels})


def add_memory(**runs):
    runs = {name[1:]: data for name, data in runs.items()}
    return lambda cases: cases[0]["start"]["mem"].update(runs)


def memory_over_code(cases):
    start = cases[0]["start"]
    start["mem"][start["regs"]["pc"]] = "00"


def spoil_access(kind, index, field, value):
    return lambda cases: first(cases, has_access(kind))["expect"]["bus"][index].__setitem__(
        field, value
    )


def write_near_code(offset):
    def edit(cases):
        case = first(cases, has_access("w"))
        addr = int(case["start"]["regs"]["pc"], 16) + offset
        case["expect"]["bus"][-1][1] = f"{addr:04x}"

    return edit


def open_a_known_store(cases):
    case = first(cases, has_access("w"))
    item = "mem:" + case["expect"]["bus"][-1][1]
    case["open"].append({"item": item, "point": "P002"})


def remove_choices(cases):
    for entry in first(cases, has_open_cycles)["open"]:
        entry.pop("choices", None)


def remove_an_opcode(cases):
    cases[:] = [case for case in cases if not case["id"].startswith("op-2b")]


# (rule, what is wrong, file, edit of its list of cases or points)
MISTAKES = [
    (3, "unknown field", OPS, put(["note"], "x")),
    (3, "missing title", OPS, drop("title")),
    (3, "missing code", OPS, drop("start", "code")),
    (3, "code in a reset case", RESET, put(["start", "code"], "00")),
    (3, "address in upper case", OPS, put(["expect", "regs", "pc"], "9A00")),
    (3, "register as a number", OPS, put(["expect", "regs", "pc"], 36864)),
    (3, "flag as true", OPS, put(["expect", "regs", "z"], True)),
    (3, "null in a read", OPS, spoil_access("r", 0, 2, None)),
    (3, "request in an instruction case", OPS, put(["expect", "request"], 3)),
    (3, "bytes run together", OPS, put(["start", "code"], "2412")),
    (4, "id used twice", OPS, lambda cases: cases[1].update(id=cases[0]["id"])),
    (4, "opcode differs from id", OPS, put(["id"], "op-2f-999")),
    (4, "id of another file", OPS, put(["id"], "op-31-999")),
    (4, "id with two digits", OPS, put(["id"], "op-20-01")),
    (4, "irq in an op file", OPS, requests(1, _1=3)),
    (4, "no irq in interrupt.json", IRQ, drop("start", "irq")),
    (5, "register missing", OPS, drop("start", "regs", "ep")),
    (5, "unknown register", OPS, put(["start", "regs", "ps"], "0000")),
    (5, "rp 32", OPS, put(["start", "regs", "rp"], 32)),
    (5, "dp 8", OPS, put(["start", "regs", "dp"], 8)),
    (5, "il 4", OPS, put(["start", "regs", "il"], 4)),
    (5, "h 2", OPS, put(["start", "regs", "h"], 2)),
    (6, "four bytes", OPS, put(["start", "code"], "20 00 00 00")),
    (6, "code passes ffff", "op-3.json", put(
        ["start", "regs", "pc"], "fffe", lambda case: case["id"].startswith("op-31"))),
    (6, "two bytes in an undefined case", "op-4.json", put(
        ["start", "code"], "44 00", is_undefined)),
    (7, "run overlaps code", OPS, memory_over_code),
    (7, "runs overlap", OPS, add_memory(_0200="01 02", _0201="02")),
    (7, "run passes ffff", OPS, add_memory(_ffff="01 02")),
    (7, "run includes 0078", OPS, add_memory(_0077="01 02")),
    (8, "reset kind with step", OPS, put(["expect", "kind"], "reset")),
    (8, "step kind with reset", RESET, put(["expect", "kind"], "instruction")),
    (8, "interrupt without irq", OPS, lambda cases: cases[0]["expect"].update(
        kind="interrupt", request=1)),
    (8, "request not present", IRQ, put(["expect", "request"], 23)),
    (9, "request 24", IRQ, requests(24, _24=1)),
    (9, "requests descending", IRQ, requests(1, 0, _1=1, _0=1)),
    (9, "request repeated", IRQ, requests(0, 0, _0=1)),
    (9, "no request", IRQ, requests()),
    (9, "level for another request", IRQ, requests(0, _0=1, _9=1)),
    (9, "level 4", IRQ, requests(0, _0=4)),
    (10, "no pc", OPS, drop("expect", "regs", "pc")),
    (10, "item in regs and open", OPS, open_item("pc", "P002")),
    (10, "item twice in open", OPS, open_item("ix", "P002", times=2)),
    (11, "wrong value read", OPS, spoil_access("r", 0, 2, "a7")),
    (11, "read of a byte not given", OPS, lambda cases: first(
        cases, has_access("r"))["start"].update(mem={})),
    (12, "null without open item", "op-d.json", spoil_access("w", -1, 2, None)),
    (12, "open item without null", "op-d.json", open_a_known_store),
    (12, "write to code", "op-d.json", write_near_code(0)),
    (12, "write to the third byte after code", "op-8.json", write_near_code(3)),
    (13, "cycles 0", OPS, put(["expect", "cycles"], 0)),
    (13, "cycles 1.5", OPS, put(["expect", "cycles"], 1.5)),
    (13, "null but not open", OPS, put(["expect", "cycles"], None)),
    (13, "open but given", "op-1.json", put(["expect", "cycles"], 1, has_open_cycles)),
    (14, "unknown point", OPS, open_item("ix", "P999")),
    (14, "misprint used", OPS, open_item("ix", "P024")),
    (14, "choices missing", "op-1.json", remove_choices),
    (14, "choices on a silent point", OPS, open_item(
        "ix", "P002", choices=["0000", "0001"])),
    (14, "one choice", OPS, open_item("ix", "P003", choices=["0000", "0000"])),
    (14, "choices of the wrong type", OPS, open_item("ix", "P003", choices=[0, 1])),
    (15, "wrong point id", POINTS, put(["id"], "Q001")),
    (15, "point id twice", POINTS, lambda points: points[1].update(id="P001")),
    (15, "unknown why", POINTS, put(["why"], "unclear")),
    (15, "one reading in a conflict", POINTS, put(["readings"], ["1"], why("conflict"))),
    (15, "readings on an undefined point", POINTS, put(
        ["readings"], ["1"], why("undefined"))),
    (15, "used isn't a reading", POINTS, put(["used"], "nothing", why("misprint"))),
    (15, "used on a silent point", POINTS, put(["used"], "x", why("silent"))),
    (15, "no page", POINTS, put(["src"], [])),
    (16, "page 0", OPS, put(["src", 0, "page"], 0)),
    (16, "page as text", POINTS, put(["src", 0, "page"], "27")),
    (16, "unknown document", OPS, put(["src", 0, "doc"], "XX")),
    (17, "regs in an undefined case", "op-4.json", put(
        ["expect", "regs"], {}, is_undefined)),
    (17, "open in an undefined case", "op-4.json", put(
        ["open"], [{"item": "a", "point": "P002"}], is_undefined)),
    (18, "opcode without a case", OPS, remove_an_opcode),
    (18, "opcode of both kinds", OPS, lambda cases: cases[0].update(
        expect={"kind": "undefined"}, open=[])),
]


class CheckerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for path in FOLDER.glob("*.json"):
            shutil.copy(path, self.folder)

    def rules_broken(self):
        """The rules named in the checker's output."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = Checker(self.folder).run()
        problems = output.getvalue().splitlines()[:-1]
        self.assertEqual(status, 1 if problems else 0)
        return {int(line.split(": ")[2]) for line in problems}

    def test_the_files_are_right(self):
        self.assertEqual(self.rules_broken(), set())

    def test_mistakes_in_an_entry(self):
        for rule, name, file, edit in MISTAKES:
            with self.subTest(name):
                path = self.folder / file
                original = path.read_text()
                document = json.loads(original)
                edit(document["points" if file == POINTS else "cases"])
                path.write_text(json.dumps(document))
                broken = self.rules_broken()
                path.write_text(original)
                self.assertIn(rule, broken)

    def test_mistakes_in_the_text(self):
        for name, file, old, new in [
            ("wrong format number", OPS, '"format": 1', '"format": 2'),
            ("repeated key", OPS, '"do": "step"', '"do": "step", "do": "step"'),
            ("broken JSON", RESET, '"cases": [', '"cases": '),
            ("another key at the top", POINTS, '"format": 1', '"format": 1, "more": 0'),
        ]:
            with self.subTest(name):
                path = self.folder / file
                original = path.read_text()
                self.assertIn(old, original)
                path.write_text(original.replace(old, new, 1))
                broken = self.rules_broken()
                path.write_text(original)
                self.assertIn(2, broken)

    def test_mistakes_in_the_list_of_files(self):
        extra = self.folder / "extra.json"
        extra.write_text("{}")
        self.assertIn(1, self.rules_broken())
        extra.unlink()
        for file in ("op-7.json", POINTS):
            with self.subTest(missing=file):
                (self.folder / file).rename(self.folder / "aside")
                self.assertIn(1, self.rules_broken())
                (self.folder / "aside").rename(self.folder / file)


if __name__ == "__main__":
    unittest.main()
