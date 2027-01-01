"""Relative step labels must not invent a direction, a distance or permission to move."""

import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.step_reference import from_landing

from .test_landing import SOURCE, Feet, exercise

CALLS = [SOURCE, "right.foot.step_mm(back,60)", "left.foot.step_mm(forward,30)", "wait_ms(800)"]


class BothWays(Feet):
    def describe(self):
        tree = super().describe()
        for node in tree["nodes"]:
            if node["role"] == "foot":
                node["actions"]["step"]["directions"].append("back")
        return tree


def setup(interrupt):
    host = Adapter(BothWays(lambda *_: host.revise(2)) if interrupt else BothWays())
    host.revise(1)
    tree = host.observe()
    source = SOURCE + "\n" + CALLS[1] if interrupt else SOURCE
    result = host.run("first", tree["snapshot"], source, syntax=COMPACT)
    return tree, source, result, host.observe()


class References(unittest.TestCase):
    def test_both_ways_and_a_wait_bind_before_and_after_a_revision(self):
        labels = ["@same.step_mm(same_way,60)", "@other.step_mm(opposite_way,60)",
                  "@same.step_mm(same_way,30)", "wait_ms(800)"]
        for changed in (True, False):
            before, source, receipt, tree = setup(changed)
            self.assertEqual(receipt["status"], "interrupted" if changed else "succeeded")
            landing = from_landing(before, source, receipt, tree, request_id="first")
            for sign in (1, -1):
                menu = landing.offer(tree, CALLS[::sign])
                changed = replace(menu, choices=((labels[1], menu.choices[0][1]),))
                with self.assertRaises(RCLError):
                    changed.bind(labels[1], tree)
                display = menu.describe()
                self.assertEqual(display["available"], labels[::sign])
                self.assertEqual([display["same_way"], display["opposite_way"]], ["forward", "back"])
                display["available"].clear()
                for label, call in zip(labels, CALLS, strict=True):
                    self.assertEqual(menu.bind(label, tree), call)
                restricted = landing.offer(tree, CALLS[::sign], same_distance=True)
                self.assertEqual(restricted.describe()["available"], [s for s in labels[::sign] if s != labels[2]])
                with self.assertRaises(RCLError):
                    restricted.peers.bind("@same.step_mm(forward,30)", tree)
                for answer in (labels[2], "@same.step_mm(opposite_way,60)", SOURCE,
                               labels[0]+"\n"+labels[1], "wait_ms(5000)", "select(1)"):
                    with self.assertRaises(RCLError):
                        restricted.bind(answer, tree)
                with self.assertRaises(RCLError):
                    restricted.bind(labels[1], dict(tree, instruction_revision=99))

    def test_no_changed_measurement_wrong_session_or_ambiguous_reference(self):
        before, source, receipt, tree = setup(True)
        changed = deepcopy(receipt)
        changed["reports"][0]["foot_trace"]["samples"][-1]["right_contact"] = False
        with self.assertRaises(RCLError):
            from_landing(before, source, changed, tree, request_id="first")
        with self.assertRaises(RCLError):
            from_landing(before, source, receipt, tree, request_id="other")
        for text in (SOURCE+"\n"+SOURCE, SOURCE+"\nwait_ms(100)", "wait_ms(100)"):
            _, before, receipt, tree = exercise(source=text)
            with self.assertRaises(RCLError):
                from_landing(before, text, receipt, tree, request_id="step")

    def test_remaining_budget_and_advertised_directions(self):
        _, before, receipt, tree = exercise()
        reference = from_landing(before, SOURCE, receipt, tree, request_id="step")
        for call in (CALLS[1], "wait_ms(7500)", "body.stand()", "left.foot.step_mm(forward,90)"):
            with self.assertRaises(RCLError):
                reference.offer(tree, [call])
        with self.assertRaises(RCLError):
            reference.offer(tree, [CALLS[2]], same_distance=True)
        self.assertEqual(reference.offer(tree, CALLS[2:], same_distance=True).describe()["available"], [CALLS[-1]])
