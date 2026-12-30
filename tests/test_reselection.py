"""One explicit resubmission after a non-moving rejection. Every offered field is required."""

import unittest
from copy import deepcopy

from rcl import RCLError, selection
from rcl.adapter import Adapter

from .test_contact import ContactArm


class ReselectionTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.bad = dict(status="rejected", error=dict(code="ARITY"))
        self.rows = [["1 past.left", "1 past.right"], ["2 now.left", "2 now.right"], ["red 400", "red 1000"]]
        self.form = selection.repair(self.tree, self.tree, self.bad, self.rows, slots=3)

    def test_round_trip_one_or_many_fields(self):
        lines = "1 past.right\n2 now.left\nred 1000"
        self.assertEqual(self.form.bind("select(2,1,2)", self.tree, slots=3), lines)
        self.assertEqual(self.form.bind(lines, self.tree, literal=True, slots=3), lines)
        self.assertEqual(self.form.rows()[0], {"1": "1 past.left", "2": "1 past.right"})
        self.assertEqual(self.form.rows(literal=True), self.rows)
        one = selection.repair(self.tree, self.tree, self.bad, [["move()", "wait_remaining()"]], slots=1)
        self.assertEqual(one.bind("select(2)", self.tree, slots=1), "wait_remaining()")
        self.rows[0].reverse()
        self.form.rows()[0]["1"] = "changed"
        self.assertEqual(self.form.bind("select(2,1,2)", self.tree, slots=3), lines)

    def test_no_inference_or_fallback(self):
        for raw in ("select(0,1,2)", "select(1,01,2)", "select(2, 1,1)", "select(3,1,2)", "select(1,2)",
                    "select(1,2,1,2)", "1 past.left\n2 now.right\nred 400", "select(1,1,1)\nwait_remaining()"):
            with self.subTest(raw=raw), self.assertRaises(RCLError):
                self.form.bind(raw, self.tree, slots=3)
        for raw in ("1 past.left\nred 400\n2 now.right", "select(2,1,2)", "1 past.left\n2 now.left"):
            with self.assertRaises(RCLError):
                self.form.bind(raw, self.tree, slots=3, literal=True)

    def test_must_still_be_at_the_rejected_observation(self):
        moved = deepcopy(self.tree)
        moved["scene"]["tick"] += 1
        for tree in (moved, dict(self.tree, snapshot="other")):
            with self.assertRaises(RCLError):
                selection.repair(self.tree, tree, self.bad, self.rows, slots=3)
            with self.assertRaises(RCLError):
                self.form.bind("select(1,2,1)", tree, slots=3)
        for slots in (True, 0, 2):
            with self.assertRaises(RCLError):
                self.form.bind("select(1,2,1)", self.tree, slots=slots)
        for issue in (None, dict(status="rejected"), dict(self.bad, status="failed"),
                      dict(self.bad, legs=[dict(receipt={})]), dict(self.bad, elapsed_ms=0)):
            with self.assertRaises(RCLError):
                selection.repair(self.tree, self.tree, issue, self.rows, slots=3)

    def test_malformed_or_overlong_choices(self):
        for rows in ([], [[]], [["a", "a"]], [["b\na"]], [[" a"]], [[True]], [["x"]]*17,
                     [["x"*8800], ["y"*8800]], [[str(n) for n in range(129)]], [[""]]):
            with self.assertRaises(RCLError):
                selection.repair(self.tree, self.tree, self.bad, rows, slots=1)
