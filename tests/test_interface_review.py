"""Make the development-only reviewer reproducible without an inference engine."""

import json
import unittest
from copy import deepcopy

from integrations.rua.contact import choices, interaction, review
from integrations.rua.tabletop import study
from rcl.adapter import Adapter
from rcl.compact import COMPACT, catalog
from rcl.session import Session

from .test_contact import ContactArm


def generation(raw, cost=10):
    return dict(raw=raw, input_tokens=100, output_tokens=cost, seconds=.001)


def case(seed, *, passed=False, dropped=False, cost=10):
    turn = dict(tree=dict(scene=dict(tick=0)), rgb=str(seed)*64,
                generation=generation("tool.reach(a)", cost),
                check=dict(status="rejected", error=dict(code="ROLE")))
    return dict(task="match", seed=seed, instruction="Start with the red cube", turns=[turn],
                outcome=dict(strict=passed, dropped=dropped, first=passed, clear=passed))


class ReviewerTests(unittest.TestCase):
    def test_both_languages_are_paired_and_holdout_is_isolated(self):
        earlier = {seed for _, seed in interaction.fetch_study.TEST}
        for split, size in [(interaction.DEVELOP, 48), (interaction.CONFIRM, 192)]:
            self.assertEqual(len(split), size)
            self.assertEqual(len(set(split)), size)
            self.assertEqual([(t, s) for t, s, lang in split if lang == "en"],
                             [(t, s) for t, s, lang in split if lang == "zh"])
            self.assertTrue(earlier.isdisjoint({s for _, s, _ in split}))
            earlier.update(s for _, s, _ in split)
        with self.assertRaisesRegex(ValueError, "Wrong language split"):
            interaction.check([dict(task=t, seed=s, language=lang) for t, s, lang in interaction.CONFIRM],
                              "menu", [], interaction.DEVELOP, {})

    def test_reject_loss_drop_or_overspend(self):
        a = [case(1, passed=True), case(2)]
        for b in ([case(1), case(2, passed=True)], [case(1, passed=True), case(2, passed=True, dropped=True)],
                  [case(1, passed=True, cost=32), case(2, passed=True)], a):
            self.assertFalse(review.compare(a, b)["accept"])
        b = [case(1, passed=True), case(2, cost=9)]
        self.assertTrue(review.compare(a, b)["accept"])
        b[1]["instruction"] = "Start with the blue cube"
        with self.assertRaisesRegex(ValueError, "paired"):
            review.compare(a, b)

    def test_choice_is_never_dispatched(self):
        options = ["loading", "single", "names"]
        groups = dict(menu=[case(1), case(2)], trial2=[case(1, passed=True), case(2)],
                      trial4=[case(1, passed=True), case(2, passed=True)])
        def reviewer(index, text, rgb):
            data = json.loads(text)
            self.assertNotIn("seed", data["example"])
            self.assertEqual(rgb, ("1" if index < 2 else "2")*64)
            return generation(["tool.pick(a)", "single", "single", "names"][index])

        def check(rows, edits):
            self.assertEqual([r["seed"] for r in rows], [1, 2])
        log = review.select(groups["menu"], options, reviewer, lambda method, edits: groups[method], check)
        self.assertEqual(log["selected"], ["single", "names"])
        self.assertEqual(review.methods(log), ["trial2", "trial4"])
        self.assertEqual([r["accept"] for r in log["rounds"]], [False, True, False, True])
        review.verify(groups, log, options, check)
        for field, value in [("user_sha256", "0"*64), ("accept", True), ("rgb", "0"*64)]:
            invalid = deepcopy(log)
            invalid["rounds"][0][field] = value
            with self.assertRaisesRegex(ValueError, "Changed reviewer"):
                review.verify(groups, invalid, options, check)

    def test_exclude_initially_satisfied_and_holdout(self):
        row = case(1)
        row["outcome"]["initial_m"] = .04
        def never(*args):
            raise AssertionError("There should be no proposals")
        rules = review.select([row], ["single"], never, never, lambda rows, edits: None)
        self.assertEqual(rules["rounds"], [])
        with self.assertRaisesRegex(ValueError, "Wrong tabletop split"):
            study.reviewer_check([dict(task=t, seed=s) for t, s in study.CONFIRM], [])

    def test_neutral_pairs_must_differ_visually_and_match_physically(self):
        a, b = case(1), case(1)
        with self.assertRaisesRegex(ValueError, "initial conditions"):
            review.verify_views(dict(menu=[a], gray=[b]))
        b["turns"][0]["rgb"] = "0"*64
        review.verify_views(dict(menu=[a], gray=[b]))
        b["turns"][0]["tree"]["scene"]["tick"] = 1
        with self.assertRaisesRegex(ValueError, "initial conditions"):
            review.verify_views(dict(menu=[a], gray=[b]))


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["nodes"][1]["handling"] = dict(choices.TABLE)
        self.tree["scene"]["remaining_ms"] = 8000

    def menu(self):
        t = self.tree
        group = choices.options(t, catalog(t), [])
        host = Session()
        host._bind(t)
        for entry in group:
            for call in entry["calls"]:
                status = host.check(t["snapshot"], call, syntax=COMPACT)
                self.assertEqual(status["status"], "valid")
                self.assertEqual(status["planned_ms"], entry["ms"])
        return [call for entry in group for call in entry["calls"]]

    def test_legal_roles_time_and_observed_load(self):
        calls = self.menu()
        self.assertIn("tool.pick(block)", calls)
        self.assertNotIn("tool.pick(goal)", calls)
        self.assertNotIn("tool.place(goal)", calls)
        self.tree["nodes"][2]["state"].update(gap_m=.049, fraction=.3875)
        scene = self.tree["scene"]
        scene["objects"]["block"]["position_m"] = list(scene["sites"]["tool"]["position_m"])
        calls = self.menu()
        self.assertIn("tool.place(goal)", calls)
        self.assertNotIn("tool.pick(block)", calls)
        scene["remaining_ms"] = 40
        self.assertEqual(self.menu(), ["wait_ms(40)"])
