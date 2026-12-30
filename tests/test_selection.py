"""A short selection still has a complete source, fresh observation and measured dispatches."""

import unittest
from copy import deepcopy
from dataclasses import replace

from integrations.rua.plan import execute
from rcl import RCLError, selection
from rcl.adapter import Adapter

from .test_contact import ContactArm
from .test_handling import COLUMN, TABLE


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 8400
        self.tree["nodes"][1]["handling"] = dict(TABLE, pickup_column=COLUMN)
        obj = self.tree["scene"]["objects"]
        obj["here"] = dict(role="target", position_m=obj["block"]["position_m"][:])
        obj["top"] = dict(role="target", position_m=[.25, .05, .35],
                          anchor=dict(object="block", offset_m=[0., 0., .05]))
        self.menu = selection.transfers(self.tree, "tool", slots=4)
        self.move = "tool.transfer(block,goal)"

    def test_only_new_destinations_and_legal_wait(self):
        self.assertEqual(self.menu.calls, (self.move, "wait_remaining()"))
        self.assertEqual(self.menu.rows(), [dict(id=1, source=self.move), dict(id=2, source="wait_remaining()")])
        self.assertEqual(self.menu.bind("select(1)", self.tree, slots=4), (1, self.move))
        self.assertEqual(self.menu.bind(self.move, self.tree, slots=4, literal=True), (1, self.move))
        reverse = selection.transfers(self.tree, "tool", slots=4, reverse=True)
        self.assertEqual(reverse.bind("select(1)", self.tree, slots=4), (1, "wait_remaining()"))
        self.assertEqual(reverse.bind("select(2)", self.tree, slots=4), (2, self.move))
        self.assertEqual(selection.transfers(self.tree, "tool", slots=1).calls, ("wait_remaining()",))
        self.tree["scene"]["objects"]["overhead"] = dict(role="object", position_m=[.25, .05, .35])
        self.assertNotIn(self.move, selection.transfers(self.tree, "tool", slots=4).calls)

    def test_no_partial_literal_or_invalid_index(self):
        for raw in ("select(0)", "select(-1)", "select(01)", "select(3)", "1", "select(1).select(2)",
                    "select(1)\nselect(2)", 'select("1")', "select( 1 )", self.move):
            with self.assertRaises(RCLError):
                self.menu.bind(raw, self.tree, slots=4)
        for raw in ("select(1)", "tool.transfer(block,here)", self.move+"\nwait_remaining()"):
            with self.assertRaises(RCLError):
                self.menu.bind(raw, self.tree, slots=4, literal=True)

    def test_stale_menus_and_altered_rows_cannot_dispatch(self):
        forged = replace(self.menu, calls=self.menu.calls[::-1])
        changed = deepcopy(self.tree)
        changed["scene"]["objects"]["block"]["position_m"][0] += .1
        for offer, tree, slots in [(self.menu, dict(self.tree, snapshot="new"), 4),
                                   (self.menu, self.tree, 3), (self.menu, changed, 4), (forged, self.tree, 4)]:
            result = execute(offer.dispatch("select(1)", tree, slots, "bad"), lambda *_: self.fail("Unexpected RPC"))
            self.assertEqual((result["status"], result["error"]["code"], result["legs"]), ("rejected", "STALE", []))
        name, args = next(self.menu.dispatch("select(1)", self.tree, 4, "normal"))
        self.assertEqual((name, args["source"], args["snapshot"]),
                         ("check", "tool.pick(block)", self.tree["snapshot"]))

    def test_time_and_option_limits(self):
        with self.assertRaises(RCLError):
            selection.transfers(self.tree, "tool", slots=True)
        with self.assertRaises(RCLError):
            selection.transfers(self.tree, "missing", slots=3)
        with self.assertRaises(RCLError):
            selection.transfers(self.tree, "tool()", slots=3)
        self.tree["scene"]["remaining_ms"] = 0
        self.assertEqual(selection.transfers(self.tree, "tool", slots=4).calls, ())
        self.tree["scene"]["remaining_ms"] = 8400
        points = self.tree["scene"]["objects"]
        for i in range(selection.MAX_CHOICES):
            points["test"+str(i)] = dict(points["goal"])
        with self.assertRaises(RCLError) as caught:
            selection.transfers(self.tree, "tool", slots=4)
        self.assertEqual(caught.exception.detail["code"], "BUDGET")
