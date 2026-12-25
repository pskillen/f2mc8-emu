"""Written cases on the core, and the check of `run_case` itself."""

import copy
import json
import unittest
from pathlib import Path

from f2mc8emu.testing import Cpu, run_case

CASES = json.loads((Path(__file__).parent / "core_cases.json").read_text())["cases"]


class CoreCasesTest(unittest.TestCase):
    def test_cases(self):
        cpu = Cpu()
        for case in CASES:
            with self.subTest(case["id"], title=case["title"]):
                self.assertEqual(run_case(cpu, case), [])


class RunCaseTest(unittest.TestCase):
    """A comparison that overlooks something would hide faults in the core."""

    def setUp(self):
        self.cpu = Cpu()

    def differences(self, case_id, change):
        case = copy.deepcopy(next(case for case in CASES if case["id"] == case_id))
        change(case)
        return [text.split(":")[0] for text in run_case(self.cpu, case)]

    def test_each_wrong_expectation_is_reported(self):
        def set_expect(key, value):
            return lambda case: case["expect"].__setitem__(key, value)

        def set_reg(name, value):
            return lambda case: case["expect"]["regs"].__setitem__(name, value)

        changes = [
            ("op-05-001", set_expect("kind", "interrupt"), ["kind"]),
            ("op-05-001", set_expect("cycles", 4), ["cycles"]),
            ("op-05-001", set_expect("bus", []), ["bus"]),
            ("op-05-001", set_expect("bus", [["r", "0311", "80", 1]]), ["bus"]),
            ("op-05-001", set_reg("ix", "0000"), ["ix"]),
            ("op-05-001", set_reg("dp", 0), ["dp"]),
            ("op-05-001", lambda case: case["expect"]["regs"].pop("n"), ["n"]),
            ("interrupt-001", set_expect("request", 9), ["request"]),
        ]
        for case_id, change, wanted in changes:
            with self.subTest(case_id, wanted=wanted):
                self.assertEqual(self.differences(case_id, change), wanted)

    def test_memory_is_compared_whole(self):
        def forget_a_store(case):
            case["expect"]["bus"].pop()
            case["open"].append({"item": "bus", "point": "P009"})

        # 0x0400 keeps its random byte in what is then expected.
        self.assertEqual(self.differences("op-d4-001", forget_a_store), ["mem"])

    def test_open_items(self):
        def open_item(item, *choices):
            def change(case):
                entry = {"item": item, "point": "P009"}
                if choices:
                    entry["choices"] = list(choices)
                case["open"].append(entry)

            return change

        def reverse_bus(case):
            case["expect"]["bus"].reverse()
            open_item("order")(case)

        def unknown_store(*choices):
            def change(case):
                case["expect"]["bus"][0][2] = None
                open_item("mem:03ff", *choices)(case)

            return change

        def unmarked(case):
            case["expect"]["bus"][0][3] = 0
            open_item("rmw")(case)

        self.assertEqual(self.differences("op-05-001", open_item("cycles", 2, 3)), [])
        self.assertEqual(self.differences("op-05-001", open_item("cycles", 1, 2)), ["cycles"])
        self.assertEqual(self.differences("op-05-001", open_item("a", "a180", "0000")), [])
        self.assertEqual(self.differences("op-05-001", open_item("a", "0001", "0000")), ["a"])
        self.assertEqual(self.differences("op-d4-001", reverse_bus), [])
        self.assertEqual(self.differences("op-d4-001", unknown_store()), [])
        self.assertEqual(self.differences("op-d4-001", unknown_store("a1", "00")), [])
        self.assertEqual(self.differences("op-d4-001", unknown_store("a2", "00")), ["mem"])
        self.assertEqual(self.differences("op-ca-001", unmarked), [])


if __name__ == "__main__":
    unittest.main()
