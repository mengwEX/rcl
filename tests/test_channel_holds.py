"""An absent, invalid or stale measurement cannot be interpreted as a device command."""

import unittest
from copy import deepcopy
from dataclasses import replace
from itertools import product

from rcl import RCLError, channel_holds, memory
from rcl.adapter import Adapter
from rcl.compact import COMPACT

from .test_press import Station

FIELDS = "1 first.right\n2 second.left\nred 1200\nblue 400"


class ChannelHoldsTests(unittest.TestCase):
    def setUp(self):
        self.driver = Station()
        self.driver.series = 2
        self.host = Adapter(self.driver)
        first = self.host.observe()
        self.past = memory.channels(first, dict(left="blue", right="red"), rgb="0"*64)
        self.host.run("move", first["snapshot"], "tool.press_ms(goal,400)", syntax=COMPACT)
        self.tree = self.host.observe()
        self.now = memory.channels(self.tree, dict(left="blue", right="red"), rgb="1"*64)
        self.frames = dict(first=self.past, second=self.now)

    def scope(self, frames=None, labels=("red", "blue"), tree=None):
        return channel_holds.offer(tree or self.tree, "tool.press_ms", "goal", 2,
                                   self.frames if frames is None else frames, labels)

    def test_positional_call_preserves_every_choice_in_both_orders(self):
        for schedule in (None, ["first", "second"], ["first", "first"]):
            form = channel_holds.offer(self.tree, "tool.press_ms", "goal", 2, self.frames,
                                       ["red", "blue"], frames_by_position=schedule)
            regular = form.signature()
            self.assertEqual(regular["template"], "tool.press_by(goal,{selector1},{selector2},red,{red_ms},blue,{blue_ms})")
            self.assertEqual(form.signature(reverse=True)["fields"],
                             {k: v[::-1] for k, v in regular["fields"].items()})
            for reverse in (False, True):
                spec = form.signature(reverse=reverse)
                for vals in product(*spec["fields"].values()):
                    params = dict(zip(spec["fields"], vals))
                    call = spec["template"].format(**params)
                    rows = "1 {}\n2 {}\nred {}\nblue {}".format(*vals)
                    self.assertEqual(form.bind_call(call, self.tree), self.scope().bind(rows, self.tree))
            regular["fields"]["selector1"].clear()
            self.assertTrue(form.signature()["fields"]["selector1"])
        self.assertEqual(self.driver.calls, 1)

    def test_positional_call_rejects_stale_input_missing_values_and_unused_bad_labels(self):
        tree = self.tree
        masked = memory.channels(tree, dict(left=None, right="red"), rgb="2"*64)
        form = channel_holds.offer(tree, "tool.press_ms", "goal", 2, dict(self.frames, second=masked),
                                   ("red", "blue"), frames_by_position=("first", "second"))
        good = "tool.press_by(goal,first.right,second.right,red,1200,blue,400)"
        self.assertEqual(form.bind_call(good+"\n", tree), "tool.press_ms(goal,1200,1200)")
        self.assertIn("second.left", form.signature()["fields"]["selector2"])
        self.assertRaises(RCLError, form.signature, reverse=1)
        for value, code in (("first.right", "WRONG_FRAME"), ("second.left", "NO_READING"),
                            ("second.other", "NO_REFERENCE")):
            with self.assertRaises(RCLError) as fault:
                form.bind_call(good.replace("second.right", value), tree)
            self.assertEqual(fault.exception.detail["code"], code)
        for invalid in [good.replace("1200,blue,400", "1200,blue,401"), good.replace("blue", "red"),
                        good.replace("red,1200,blue,400", "blue,400,red,1200"), good.replace("goal", "other"),
                        good.replace("tool.", "arm."), good.replace("first.right", ""), good.replace(",blue,400", ""),
                        good.replace(",", ", "), good.replace("second.right", "first.left\n2 second.right"),
                        good.replace("400", "0400"), good+"\n"+good, form.signature()["template"], FIELDS, None]:
            with self.subTest(invalid=invalid), self.assertRaises(RCLError):
                form.bind_call(invalid, tree)
        changed = deepcopy(tree)
        changed["snapshot"] += "x"
        self.assertRaises(RCLError, form.bind_call, good, changed)
        self.assertEqual(self.driver.calls, 1)

    def test_optional_frame_for_each_position_preserves_unknowns_and_rejects_crossovers(self):
        def at(order, frames=None):
            return channel_holds.offer(self.tree, "tool.press_ms", "goal", 2, frames or self.frames,
                                       ("red", "blue"), frames_by_position=order)

        order = ["first", "second"]
        form = at(order)
        order.reverse()
        self.assertEqual(form.public()["frames_by_position"], ["first", "second"])
        self.assertEqual(form.line_choices()[:2], [["1 first.left", "1 first.right"],
                                                   ["2 second.left", "2 second.right"]])
        self.assertEqual(form.bind(FIELDS, self.tree), self.scope().bind(FIELDS, self.tree))
        for ref in (FIELDS.replace("second.", "first."), FIELDS.replace("first.", "second.")):
            self.scope().bind(ref, self.tree)
            with self.assertRaises(RCLError) as fault:
                form.bind(ref, self.tree)
            self.assertEqual(fault.exception.detail["code"], "WRONG_FRAME")
        at(["first"]*2).bind(FIELDS.replace("second.", "first."), self.tree)
        at(order).bind(FIELDS.replace("first.right", "second.right").replace("second.left", "first.left"), self.tree)
        masked = memory.channels(self.tree, dict(left=None, right="red"), rgb="2"*64)
        blocked = at(["first", "second"], dict(first=self.past, second=masked))
        self.assertEqual(form.line_choices(), blocked.line_choices())
        with self.assertRaises(RCLError) as fault:
            blocked.bind(FIELDS, self.tree)
        self.assertEqual(fault.exception.detail["code"], "NO_READING")
        for invalid in ([], ["first"], ["first", "unknown"], ["first", 1], "first", [["first"], "second"]):
            with self.assertRaises(RCLError):
                at(invalid)

    def test_user_map_and_both_selected_sources_determine_the_command(self):
        form = self.scope()
        self.assertEqual(form.public()["selectors"]["first.right"], "red")
        self.assertEqual(form.sources()["second"]["rgb"], "1"*64)
        self.assertEqual(form.bind(FIELDS, self.tree), "tool.press_ms(goal,1200,400)")
        for answer in ("1 first.left 2 second.right red 1200 blue 400",
                       "1 first.right 2 second.left blue 1200 red 400"):
            self.assertEqual(form.bind(answer, self.tree), "tool.press_ms(goal,400,1200)")
        # Names, labels and frames are scoped to the client, not a new device grammar.
        invalid = self.host.check(self.tree["snapshot"], FIELDS, syntax=COMPACT)
        self.assertEqual(invalid["status"], "rejected")
        self.assertEqual(self.driver.calls, 1)
        receipt = self.host.run("pair", self.tree["snapshot"], form.bind(FIELDS, self.tree), syntax=COMPACT)
        self.assertEqual([r["actual"] for r in receipt["reports"]], [1200, 400])
        with self.assertRaises(RCLError):
            form.bind(FIELDS, self.host.observe())

    def test_every_row_checked_before_binding(self):
        for bad in (FIELDS+" wait_remaining()", FIELDS.replace("first.", "last."), FIELDS.replace("1 ", "3 "),
                    FIELDS.replace("red", "blue"), FIELDS.replace("400", "800"), FIELDS.replace("400", "0400"),
                    "1 first.left 2 first.left blue 400 red 123", "1 first.left 2 second.left blue 400",
                    "1 1200 2 400 red 400 blue 1200"):
            with self.subTest(bad), self.assertRaises(RCLError):
                self.scope().bind(bad, self.tree)
        self.assertEqual(self.driver.calls, 1)

    def test_copyable_choices_are_independent_of_readings(self):
        form = self.scope()
        options = form.line_choices()
        self.assertEqual(options[:2], [[f"{i} {ref}" for ref in
                         ("first.left", "first.right", "second.left", "second.right")] for i in (1, 2)])
        self.assertEqual(options[2:], [["red 400", "red 1200"], ["blue 400", "blue 1200"]])
        for answer in product(*options):
            first, second, red, blue = (field.split()[1] for field in answer)
            times = {"left": blue, "right": red}
            expected = [times[ref.split(".")[1]] for ref in (first, second)]
            self.assertEqual(form.bind("\n".join(answer), self.tree),
                             "tool.press_ms(goal,"+",".join(expected)+")")
        now = memory.channels(self.tree, dict(left="red", right=None), rgb="4"*64)
        dark = self.scope(dict(first=self.past, second=now))
        self.assertEqual(dark.line_choices(), options)
        with self.assertRaises(RCLError) as blocked:
            dark.bind("1 first.right 2 second.right red 1200 blue 400", self.tree)
        self.assertEqual(blocked.exception.detail["code"], "NO_READING")
        options[0].clear()
        self.assertEqual(len(form.line_choices()[0]), 4)
        self.assertEqual(self.driver.calls, 1)

    def test_unknown_only_blocks_the_selected_channel(self):
        current = memory.channels(self.tree, dict(left=None, right="red"), rgb="2"*64)
        form = self.scope(dict(self.frames, second=current))
        with self.assertRaises(RCLError) as error:
            form.bind(FIELDS, self.tree)
        self.assertEqual(error.exception.detail["code"], "NO_READING")
        self.assertEqual(form.bind(FIELDS.replace("second.left", "second.right"), self.tree),
                         "tool.press_ms(goal,1200,1200)")
        self.assertEqual(self.driver.calls, 1)

    def test_uses_distinct_bound_frames_and_a_complete_alphabet(self):
        for frames in ({}, {"bad.name": self.now}, {"a": self.past}, {"a": self.past, "b": self.past},
                       {"a": self.now, "b": self.past}, {"a": self.now, "b": self.now},
                       {"a": replace(self.now, snapshot="another")}, {"a": replace(self.now, rgb="x")},
                       {"a": replace(self.now, observations=self.now.observations*2)},
                       {"a": replace(self.past, context=()), "b": self.now}, {"a": self.now.public()}):
            with self.subTest(frames), self.assertRaises(RCLError):
                self.scope(frames)
        for bad in ([], ["not valid"], ["red"], ["red", "blue", "blue"], [False], ["red", []]):
            with self.assertRaises(RCLError):
                self.scope(labels=bad)
        changed = deepcopy(self.tree)
        changed["scene"]["remaining_ms"] = 2400
        with self.assertRaises(RCLError):
            self.scope(tree=changed).bind(FIELDS, changed)
        self.assertEqual(self.driver.calls, 1)
