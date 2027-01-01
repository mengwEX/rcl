"""A selected height response may cross only its own measured opening."""

import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import RCLError, cues
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT
from rcl.move_reference import HeightPlan

from .test_move_reference import Tool

PARTS = ("left.tool", "right.tool")
METHOD = "move_mm(forward,24,800ms)"
UP = "left.tool.move_mm(up,20,800ms)"
OTHER = UP.replace("left", "right")
BOTH = f"parallel({UP},{OTHER})"
MIXED = BOTH.replace("right.tool.move_mm(up", "right.tool.move_mm(down")


class Lifts(Tool):
    def describe(self):
        tree = super().describe()
        for node in tree["nodes"]:
            if node["path"] in PARTS:
                node["actions"]["move"]["directions"].append("down")
        return tree

    def execute(self, group):
        actual = []
        for action in group["do"]:
            height = 0.019 if action["direction"] == "up" else -0.019
            p = self.state[action["target"].split(".")[0]]["position_m"]
            p[2] = round(p[2]+height, 3)
            actual.append([0., 0., height])
        self.tick += 20
        return Feedback(800, tuple(actual))


class HeightTest(unittest.TestCase):
    def setUp(self):
        self.bot = Adapter(Lifts())
        self.start = self.bot.observe()

    def plan(self, opening=BOTH, tag="rose", *, selector="each_seen", lock=None, threshold=19):
        menu = cues.offer(self.start, PARTS, ("rose", "fell"), [METHOD], selector=selector, required_tag=lock)
        choice = menu.select(f"{selector}({tag}).{METHOD}", self.start)
        return HeightPlan(choice, opening, "first", threshold)

    def run_first(self, opening=BOTH):
        receipt = self.bot.run("first", self.start["snapshot"], opening, syntax=COMPACT)
        self.assertEqual(receipt["status"], "succeeded")
        return receipt, self.bot.observe()

    def test_read_two_lines_without_moving(self):
        expected = self.plan(MIXED, "fell", lock="fell")
        choice = expected.choice
        source = f"{MIXED}\r\n{choice.source}\r\n"
        args = dict(menu=choice.menu, openings=[BOTH, MIXED], request_id="first", threshold_mm=19)
        selected = HeightPlan.read(source, self.start, **args)
        self.assertEqual(selected, expected)
        self.assertEqual(self.bot.observe(), self.start)
        receipt, tree = self.run_first(selected.opening)
        self.assertEqual(selected.resolve(receipt, tree, required_tag="fell").targets, PARTS[1:])
        with self.assertRaises(RCLError):
            HeightPlan.read(source, tree, **args)

    def test_neither_partial_program_nor_unoffered_action_is_accepted(self):
        choice = self.plan(lock="rose").choice
        source = f"{BOTH}\n{choice.source}"
        args = dict(menu=choice.menu, openings=[BOTH], request_id="first", threshold_mm=19)
        for text in (None, BOTH, choice.source, "\n"+source, source+"\n\n", source+"\n"+UP,
                     source.replace("\n", "\r"), source.replace("\n", "\u2028"),
                     source.replace("rose", "fell"), source.replace("24", "25"),
                     source.replace(BOTH, MIXED), source.replace(BOTH, UP), source.replace("\n", "\n\n")):
            with self.subTest(text=text), self.assertRaises(RCLError):
                HeightPlan.read(text, self.start, **args)
        for changes in (dict(menu=None), dict(openings=BOTH), dict(openings=[]), dict(openings=[BOTH, BOTH]),
                        dict(openings=[BOTH, None]), dict(openings=[BOTH, source]), dict(openings=[BOTH]*65)):
            with self.subTest(changes=changes), self.assertRaises(RCLError):
                HeightPlan.read(source, self.start, **{**args, **changes})
        with self.assertRaises(RCLError):
            HeightPlan.read(source.replace(BOTH, UP), self.start, **{**args, "openings": [UP]})
        self.assertEqual(self.bot.observe(), self.start)

    def test_displacement_is_measured_and_inclusive(self):
        plan, larger, single = self.plan(), self.plan(threshold=20), self.plan(selector="if_seen")
        receipt, tree = self.run_first()
        result = plan.resolve(receipt, tree)
        self.assertEqual(result.targets, PARTS)
        self.assertEqual(result.source, f"parallel(left.tool.{METHOD},right.tool.{METHOD})")
        self.assertIsNone(larger.resolve(receipt, tree).source)
        with self.assertRaises(RCLError):
            single.resolve(receipt, tree)
        # The ordinary selector still rejects this new observation.
        with self.assertRaises(RCLError):
            plan.choice.menu.select(plan.choice.source, tree)
        self.assertEqual(self.bot.observe(), tree)

    def test_direction_and_request_constraint_survive(self):
        rise = self.plan(MIXED, selector="if_seen")
        fall = self.plan(MIXED, "fell", lock="fell")
        receipt, tree = self.run_first(MIXED)
        self.assertEqual(rise.resolve(receipt, tree).target, PARTS[0])
        self.assertEqual(fall.resolve(receipt, tree, required_tag="fell").targets, (PARTS[1],))
        for tag in (None, "rose"):
            with self.assertRaises(RCLError):
                fall.resolve(receipt, tree, required_tag=tag)

    def test_error_bound_on_measured_change_can_make_a_whole_group_unknown(self):
        exact = self.plan(MIXED)
        receipt, tree = self.run_first(MIXED)
        self.assertEqual(exact.resolve(receipt, tree).targets, (PARTS[0],))
        for change in (.001, 1e-100, 5, 40):
            with self.subTest(change=change), self.assertRaises(RCLError) as error:
                replace(exact, delta_error_mm=change).resolve(receipt, tree)
            self.assertEqual(error.exception.detail["code"], "UNOBSERVED")
        for tag, part in (("rose", PARTS[0]), ("fell", PARTS[1])):
            plan = self.plan(MIXED, tag, threshold=18)
            # Both ends are inclusive at the outer edge of the central band.
            self.assertEqual(replace(plan, delta_error_mm=1).resolve(receipt, tree).targets, (part,))
            near = replace(plan, threshold_mm=20, delta_error_mm=.999)
            self.assertIsNone(near.resolve(receipt, tree).source)
            with self.assertRaises(RCLError):
                replace(near, delta_error_mm=1).resolve(receipt, tree)
        self.assertEqual(self.bot.observe(), tree)

    def test_bound_comes_from_the_caller_before_execution(self):
        choice = self.plan().choice
        kwargs = dict(menu=choice.menu, openings=[BOTH], request_id="first", threshold_mm=19)
        text = f"{BOTH}\n{choice.source}"
        plan = HeightPlan.read(text, self.start, **kwargs, delta_error_mm=.5)
        self.assertEqual(plan.delta_error_mm, .5)
        for bad in (-1, -.25, True, None, "1", float("inf"), float("nan")):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                HeightPlan.read(text, self.start, **kwargs, delta_error_mm=bad)
        with self.assertRaises(RCLError):
            HeightPlan.read(text+"\ndelta_error_mm=0", self.start, **kwargs, delta_error_mm=.5)

    def test_one_uncertain_peer_blocks_a_confirmed_match(self):
        class Uneven(Lifts):
            def execute(self, group):
                feedback = super().execute(group)
                self.state["left"]["position_m"][2] = round(self.state["left"]["position_m"][2]+.001, 3)
                return Feedback(800, ([0., 0., .020], [0., 0., .019]))

        self.bot = Adapter(Uneven())
        self.start = self.bot.observe()
        plan = replace(self.plan(), delta_error_mm=.5)
        receipt, tree = self.run_first()
        self.assertEqual(replace(plan, delta_error_mm=0).resolve(receipt, tree).targets, PARTS)
        with self.assertRaises(RCLError) as error:
            plan.resolve(receipt, tree)
        self.assertEqual(error.exception.detail["code"], "UNOBSERVED")
        self.assertEqual(self.bot.observe(), tree)

    def test_match_exact_opening_and_instruction(self):
        plan = self.plan()
        receipt, tree = self.run_first()
        for change in ({"request_id": "other"}, {"after": "another"}, {"status": "failed"}):
            with self.assertRaises(RCLError):
                plan.resolve({**receipt, **change}, tree)
        with self.assertRaises(RCLError):
            self.plan(MIXED).resolve(receipt, tree)
        moved = deepcopy(tree)
        moved["scene"]["sites"][PARTS[1]]["position_m"][2] += .001
        for stale in (self.start, moved, dict(tree, instruction_revision=1), dict(tree, snapshot="later")):
            with self.assertRaises(RCLError):
                plan.resolve(receipt, stale)

    def test_reject_incomplete_or_unmeasurable_openings(self):
        for source in (UP, "wait_ms(800)", BOTH.replace("20,800", "2,800"),
                       BOTH.replace("up,20,800", "up,20,640", 1)):
            with self.assertRaises(RCLError):
                self.plan(source)
        for delta in (True, 1.0, None, 0, -1):
            with self.assertRaises(RCLError):
                self.plan(threshold=delta)
        for bad in (None, "", "no line\nbreak"):
            with self.assertRaises(RCLError):
                replace(self.plan(), request_id=bad)
