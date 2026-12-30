"""A route is a client plan. The server still accepts only one checked batch at a time."""

import unittest
from copy import deepcopy

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.language import RCLError
from rcl.route import prepare

from .test_navigation import Mobile


class Navigator(Mobile):
    def __init__(self):
        super().__init__()
        self.block = False
        self.points = {"a": [2., -1., 1.], "b": [2., 2., 1.], "c": [-2., 2., 1.]}

    def describe(self):
        tree = super().describe()
        tree["scene"]["objects"].update({name: dict(role="target", position_m=v[:])
                                         for name, v in self.points.items()})
        tree["scene"]["remaining_ms"] = 20000-self.tick*20
        return tree

    def execute(self, group):
        if self.block:
            self.actual = [-0.5, -0.5]
        else:
            self.actual = self.points[group["do"][0]["ref"]][:2]
        return super().execute(group)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.driver = Navigator()
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()
        self.plan = prepare("body.route(a,b,c)", self.tree)
        self.receipts = []

    def leg(self):
        t = self.host.observe()
        source = self.plan.next_call(t, self.receipts)
        request = f"leg-{len(self.receipts)}"
        first = self.host.check(t["snapshot"], source, syntax=COMPACT, preview=True)
        self.assertEqual(first["planned_ms"], 4800)
        result = self.host.run(request, t["snapshot"], source, syntax=COMPACT)
        self.assertEqual(result, self.host.run(request, t["snapshot"], source, syntax=COMPACT))
        self.receipts.append(result)
        return source

    def test_three_distinct_dispatches_on_fresh_snapshots(self):
        self.assertNotIn("body.route", self.host.catalog()["calls"])
        self.assertEqual(self.host.check(self.tree["snapshot"], "body.route(a,b,c)", syntax=COMPACT)["status"],
                         "rejected")
        self.assertEqual(self.plan.preview()["planned_ms"], 14400)
        self.assertEqual(self.driver.tick, 0)
        self.assertEqual([self.leg() for _ in range(3)], ["body.go(a)", "body.go(b)", "body.go(c)"])
        self.assertIsNone(self.plan.next_call(self.host.observe(), self.receipts))
        self.assertEqual(self.driver.tick, 720)
        self.assertEqual(len({r["before"] for r in self.receipts}), 3)

    def test_no_partial_on_invalid_plan(self):
        for raw, code in [("body.route(a)", "ARITY"), ("body.route(a,b,c,a,b)", "BUDGET"),
                          ("body.route(a,b,c,dock,a,b,c,a,b)", "ARITY"),
                          ("body.route(a,crate)", "ROLE"), ("body.route(a,z)", "NO_REFERENCE"),
                          ("body.route(a,b)\nwait_ms(10)", "SYNTAX"),
                          ("body.route(a,body.go(b))", "SYNTAX"),
                          ("body.route(a,b,3ms)", "ARITY")]:
            with self.subTest(raw=raw):
                with self.assertRaises(RCLError) as caught:
                    prepare(raw, self.tree)
                self.assertEqual(caught.exception.detail["code"], code)
        self.assertEqual(self.tree, self.host.observe())

    def test_stop_on_drift_or_other_activity(self):
        self.leg()
        t = self.host.observe()
        for change in ("stamp", "move", "clock", "bound"):
            altered = deepcopy(t)
            if change == "stamp":
                altered["snapshot"] = self.tree["snapshot"]
            elif change == "clock":
                altered["scene"]["tick"] += 1
            elif change == "move":
                altered["scene"]["objects"]["c"]["position_m"][1] += .05
            else:
                altered["nodes"][0]["actions"]["go"]["tolerance_m"] += .1
            with self.assertRaisesRegex(RCLError, "changed|interrupted"):
                self.plan.next_call(altered, self.receipts)
        self.driver.block = True
        self.leg()
        self.assertEqual(self.receipts[-1]["status"], "failed")
        with self.assertRaisesRegex(RCLError, "unsuccessful"):
            self.plan.next_call(self.host.observe(), self.receipts)
        self.assertEqual(self.driver.tick, 480)

    def test_unrelated_receipt_and_false_arrival(self):
        self.leg()
        for field, value in [("actual", [0., 0.]), ("tolerance", 1.0), ("goal", [0., 0.])]:
            altered = deepcopy(self.receipts)
            altered[0]["reports"][0][field] = value
            with self.assertRaisesRegex(RCLError, "arrival"):
                self.plan.next_call(self.host.observe(), altered)
        other = prepare("body.route(b,a)", self.tree)
        with self.assertRaises(RCLError):
            other.next_call(self.host.observe(), self.receipts)
