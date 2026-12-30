"""The correct two durations require independent past and current sensor evidence."""

import json
import unittest
from itertools import product
from unittest.mock import patch

from integrations.rua.report import read
from integrations.rua.switch import echo, lookup_study, numbered, numbered_study, panel
from integrations.rua.switch.study import ROOT
from rcl.adapter import Adapter

from .test_visit import Tagged


def image(tree, values):
    votes = {"red": [441, 0], "blue": [0, 441], "off": [0, 0]}
    return dict(tree=tree, light_sample=dict(rgb="0"*64, votes=[votes[c] for c in values]))


class PanelHistory(unittest.TestCase):
    def test_one_map_resolves_four_continuations_from_the_observed_images(self):
        rows, = [e["rows"] for e in read(ROOT/"numbered-development.jsonl.gz") if e["name"] == "slots_memory"]
        controls = lookup_study.diagnostic(rows)
        self.assertEqual([controls[k] for k in ("same_reply_sets", "four_bound_sets", "repeated_start")],
                         [16, 0, 56])
        self.assertFalse(set(lookup_study.TEST) & set(numbered.TEST+echo.DEV+echo.TEST))
        commands = set()
        raw = "1 first.right 2 second.left red 1000 blue 400"
        for r in rows[:4]:
            t = r["turns"][1]
            tree, sample = t["tree"], t["light_sample"]
            # The client must not read the requested mapping from the evaluator.
            with patch.object(echo, "assignment", side_effect=AssertionError("read answer key")):
                _, message = numbered.prompt(tree, r["instruction"], [], "slot_map", sample, r["turns"][:1])
                source, rejection, bound = numbered.bind(tree, "slot_map", raw, sample, r["turns"][:1])
            form = json.loads(message)["switch_form"]
            self.assertEqual(list(form["selectors"]), ["first.left", "first.right", "second.left", "second.right"])
            self.assertNotIn("sources", form)
            self.assertIsNone(rejection)
            self.assertEqual(bound["form"]["sources"]["first"]["rgb"], r["turns"][0]["rgb"])
            self.assertEqual(bound["form"]["sources"]["second"]["rgb"], t["rgb"])
            self.assertEqual(bound["bound"], source)
            goals = numbered.goals(r["seed"], r["branch"])
            self.assertEqual(source, f"left.hand.press_ms(lever,{goals[2]},{goals[3]})")
            commands.add(source)
        self.assertEqual(len(commands), 4)

    def test_changed_prefix_is_balanced_and_evaluated(self):
        for split in (echo.DEV, numbered.TEST):
            counts = {}
            for seed in split:
                first = numbered.prefix(seed)
                counts[first] = counts.get(first, 0)+1
                self.assertEqual(numbered.instruction(seed), echo.instruction(seed, prefix=first))
                for i in echo.CHOICES:
                    self.assertEqual(numbered.goals(seed, i), [*first, *echo.goals(seed, i)[2:]])
            self.assertEqual(counts, {(400, 1000): 8, (1000, 400): 8})
        self.assertFalse(set(numbered.TEST) & set(echo.TEST+echo.DEV))

    def test_numbered_reinterpretation_has_no_live_score(self):
        self.assertEqual(numbered_study.previous(ROOT), {"valid": 62, "ARITY": 2})

    def test_balanced_crosses_and_timing(self):
        self.assertTrue(set(echo.DEV).isdisjoint(echo.TEST))
        for split in (echo.DEV, echo.TEST):
            factors = []
            for seed in split:
                _, _, a, b, mapping, zh = echo.assignment(seed, 0)
                factors.append((a, b, int(mapping["red"] == 1000), zh))
                paths = [echo.goals(seed, i) for i in echo.CHOICES]
                self.assertEqual({tuple(x[2:]) for x in paths}, set(product((400, 1000), repeat=2)))
                for i, goals in enumerate(paths):
                    first, second = [echo.lights(seed, i, t, "live") for t in (299, 300)]
                    self.assertEqual(goals, [400, 1000, mapping[first[a]], mapping[second[b]]])
                    self.assertEqual(echo.lights(seed, i, 599, "live"), second)
                    self.assertEqual(echo.lights(seed, i, 600, "live"), panel.DARK)
                    self.assertEqual(echo.lights(seed, i, 0, "hide_past"), panel.DARK)
                    self.assertEqual(echo.lights(seed, i, 340, "hide_present"), panel.DARK)
                    self.assertEqual(echo.lights(seed, i, 0, "hide_present"), first)
                    self.assertEqual(echo.lights(seed, i, 340, "hide_past"), second)
            self.assertEqual(set(factors), set(product((0, 1), repeat=4)))

    def test_cartesian_menu_has_both_orders_and_equal_holds(self):
        cap = dict(refs=["lever"], holds_ms=[400, 1000], max_presses=2)
        programs = echo.choices(cap)
        self.assertEqual(programs, ["left.hand.press_ms(lever,400,400)", "left.hand.press_ms(lever,400,1000)",
                                    "left.hand.press_ms(lever,1000,400)", "left.hand.press_ms(lever,1000,1000)"])
        self.assertEqual(echo.choices(cap, True), programs[::-1])
        with self.assertRaises(ValueError):
            echo.choices(dict(cap, max_presses=1))

    @patch.object(echo, "catalog", return_value={"calls": {"left.hand.press_ms": {
        "holds_ms": [400, 1000], "max_presses": 2, "refs": ["lever"]}}})
    def test_no_task_information_enters_recalled_readings(self, _):
        tree = Adapter(Tagged()).observe()
        step = tree["scene"]["tick_ms"]
        later = dict(tree, snapshot="next", scene=dict(tree["scene"], tick=6800//step))
        for method in echo.ALL:
            memory = echo.COPIES.get(method, method)
            for vision in echo.VISIONS:
                seed = echo.DEV[0]
                prompts, prior = [], []
                for i in echo.CHOICES:
                    start = image(tree, echo.lights(seed, i, 0, vision))
                    end = image(later, echo.lights(seed, i, 340, vision))
                    text = echo.instruction(seed)
                    prior.append(echo.prompt(tree, text, [], method, start["light_sample"], []))
                    _, user = echo.prompt(later, text, [], method, end["light_sample"], [start])
                    fields = json.loads(user)
                    self.assertNotIn("seed", fields)
                    self.assertNotIn("branch", fields)
                    self.assertNotIn("snapshot", user)
                    self.assertEqual("past_panels" in fields, memory != "forget")
                    if method in echo.COPIES:
                        self.assertEqual(len(fields["available_calls"]), 4)
                        self.assertEqual(fields["available_calls"], json.loads(prior[-1][1])["available_calls"])
                    if memory == "channels":
                        self.assertEqual(fields["past_panels"][0]["age_ms"], 6800)
                        if vision == "hide_past":
                            self.assertIsNone(fields["past_panels"][0]["left"])
                    prompts.append(user)
                self.assertEqual(len(set(prior)), 1 if vision == "hide_past" else 2)
                expected = (1 if memory == "forget" or vision == "hide_past" else 2)
                self.assertEqual(len(set(prompts)), expected*(1 if vision == "hide_present" else 2))
