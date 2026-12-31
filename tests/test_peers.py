"""Literal same and other selections on humanoid and dual-arm trees."""

import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import MockRobot, RCLError, peers
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from tests.test_dual import Fixture

LEFT = "left.hand.index.move_mm(up,7.992)"
RIGHT = "right.hand.index.move_mm(up,7.992)"
HOLD = "wait_ms(800)"


class PeersTest(unittest.TestCase):
    def setUp(self):
        self.robot = MockRobot()
        self.tree = self.robot.observe()
        self.offer = peers.offer(self.tree, "left", "right", [RIGHT, LEFT, HOLD])

    def test_literal_choice_and_dispatch_keep_the_ordinary_receipt(self):
        shown = self.offer.describe()
        self.assertEqual(shown, {"@same": "left", "@other": "right",
                                 "available": ["@other.hand.index.move_mm(up,7.992)",
                                               "@same.hand.index.move_mm(up,7.992)", HOLD]})
        alias = shown["available"].pop(0)
        raw = self.offer.bind(alias, deepcopy(self.tree))
        self.assertEqual(self.robot.observe(), self.tree)
        self.assertEqual(raw, RIGHT)
        self.assertEqual(self.offer.bind(HOLD, self.tree), HOLD)
        token = self.tree["snapshot"]
        self.assertEqual(self.robot.check(token, alias, syntax=COMPACT)["status"], "rejected")
        reply = self.robot.run("move", token, raw, syntax=COMPACT)
        self.assertEqual(reply["status"], "succeeded")
        self.assertEqual(reply["reports"][0]["action"]["target"], "right.hand.index")
        with self.assertRaises(RCLError) as caught:
            self.offer.bind(alias, self.robot.observe())
        self.assertEqual(caught.exception.detail["code"], "STALE")

    def test_root_can_be_a_leaf_or_a_subtree(self):
        for first, other, calls, key in (
                ("right", "left", [LEFT, RIGHT], "@other.hand.index.move_mm(up,7.992)"),
                ("right.hand", "left.hand", [RIGHT, LEFT], "@other.index.move_mm(up,7.992)"),
                ("right.hand.index", "left.hand.index", [LEFT], "@other.move_mm(up,7.992)")):
            offer = peers.offer(self.tree, first, other, calls)
            self.assertEqual(offer.bind(key, self.tree), LEFT)
        tree = Adapter(Fixture()).observe()
        req = "left.gripper.curl_pct(35)"
        offer = peers.offer(tree, "right", "left", [req])
        self.assertEqual(offer.bind("@other.gripper.curl_pct(35)", tree), req)

    def test_only_offered_exact_commands(self):
        for source in (RIGHT, HOLD+"."+LEFT, "@other.hand.index.move_mm(up,8)",
                       "@other.hand.index.move_mm(up,7.992)\n"+HOLD, "@other", None):
            with self.subTest(source=source), self.assertRaises(RCLError):
                self.offer.bind(source, self.tree)
        for invalid in ([LEFT, LEFT], [LEFT+"."+RIGHT], ["head.rotate_deg(z,5)"], [LEFT+" // adjust"],
                        ["right.hand.index.move_mm(up,99)"], [f"parallel({LEFT},{RIGHT})"],
                        ["@other.hand.index.move_mm(up,7.992)"], [], [LEFT]*129, None):
            with self.subTest(calls=invalid), self.assertRaises(RCLError):
                peers.offer(self.tree, "left", "right", invalid)
        self.assertEqual(self.robot.observe(), self.tree)

    def test_reject_missing_ambiguous_or_unlike_peers(self):
        for first, other in (("left", "left"), ("left", "left.hand"),
                             ("left.hand", "right.arm"), ("left", "unknown"), ("left", ["right"])):
            with self.subTest(other=other), self.assertRaises(RCLError):
                peers.offer(self.tree, first, other, [LEFT])
        with self.assertRaises(RCLError):
            peers.offer(MockRobot("grip").observe(), "left", "right", [RIGHT])

    def test_changed_tree_or_table_with_the_same_token(self):
        selected = self.offer.describe()["available"][0]
        for key in ("robot", "instruction_revision"):
            altered = deepcopy(self.tree)
            altered[key] = "other" if key == "robot" else 2
            with self.assertRaises(RCLError):
                self.offer.bind(selected, altered)
        swapped = replace(self.offer, same="right", other="left")
        redirected = replace(self.offer, choices=((selected, LEFT),))
        for changed in (swapped, redirected):
            with self.assertRaises(RCLError):
                changed.bind(selected, self.tree)
