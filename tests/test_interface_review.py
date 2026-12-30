"""Make the development-only reviewer reproducible without an inference engine."""

import json
import unittest
from copy import deepcopy

from integrations.rua.contact import choices, interaction, refine, refinement, review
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

    def test_select_from_counts_only_and_reaudit_prior_decisions(self):
        def trial(seed, passed):
            row = case(seed, passed=passed)
            row["outcome"].update(lifts=["a"] if passed else [], lifted=int(passed),
                                  stages=2 if passed else 0, required=2)
            return row
        base = [trial(17001, False), trial(17002, False)]
        data = dict(trial2=[trial(17001, True), trial(17002, False)],
                    trial4=[trial(17001, True), trial(17002, True)])

        def propose(i, text):
            for forbidden in ("17001", "17002", "Start with", "tool.reach", "rgb", "seed", "scene"):
                self.assertNotIn(forbidden, text)
            measurement = json.loads(text.splitlines()[0])
            self.assertEqual(len(measurement["earlier_decisions"]), i)
            self.assertEqual(measurement["measurements"]["failed"], 2 if i < 2 else 1)
            return generation(["tool.pick(a)", "A", "A", "C"][i])

        def validate(rows, edits):
            self.assertEqual([r["seed"] for r in rows], [17001, 17002])

        rules = refine.select(base, propose, lambda name, edits: data[name], validate)
        self.assertEqual(rules["selected"], ["effects", "shortlist"])
        self.assertEqual([r["accept"] for r in rules["rounds"]], [False, True, False, True])
        refine.verify(base, data, rules, validate)
        for key in ("choice", "accept", "prompt", "user_sha256"):
            changed = deepcopy(rules)
            changed["rounds"][1][key] = "X"
            with self.assertRaisesRegex(ValueError, "Changed review"):
                refine.verify(base, data, changed, validate)

    def test_review_blocks_cannot_use_their_test_set(self):
        for key in ("table", *refinement.TASKS):
            block = refinement.Block(key, [], None)
            earlier = study.CONFIRM if block.table else interaction.CONFIRM
            self.assertEqual(len(block.test), 96 if block.table else 48)
            self.assertFalse({s[1] for s in block.test} & {s[1] for s in (*block.dev, *earlier)})
            rows = [dict(task=s[0], seed=s[1], language=s[-1]) for s in block.test]
            with self.assertRaisesRegex(ValueError, "split"):
                block.check(rows, [])
        controls, name = refinement.arms(["shortlist"], True)
        self.assertEqual(name, "shortlist")
        self.assertEqual(list(controls), ["menu", "shortlist", "gray"])
        self.assertEqual(controls[name], controls["gray"])
        self.assertEqual(refinement.arms([], False)[1], "menu")
        self.assertEqual(refinement.arms(["effects"], False)[1], "reviewed")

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

    def test_shorter_offer_preserves_carry_and_underlying_controls(self):
        def offered(*edits):
            groups = choices.options(self.tree, catalog(self.tree), edits)
            return [s for g in groups for s in g["calls"]]
        self.assertIn("tool.approach(block)", offered())
        self.assertEqual(offered("shortlist"), ["tool.pick(block)", "tool.sweep(block,goal)", "wait_ms(8000)"])
        self.assertEqual(offered("priority")[0], "tool.pick(block)")
        self.assertCountEqual(offered("priority"), offered())
        self.tree["nodes"][2]["state"].update(gap_m=.049, fraction=.3875)
        scene = self.tree["scene"]
        scene["objects"]["block"]["position_m"] = list(scene["sites"]["tool"]["position_m"])
        self.assertEqual(offered("shortlist"), ["tool.place(goal)", "tool.reach(goal)", "wait_ms(8000)"])
        view = choices.view(self.tree, catalog(self.tree), "load", [], 4, ["shortlist", "source", "progress"])
        data, lines = view.split("\nRCL\n")
        self.assertEqual(lines.splitlines(), offered("shortlist"))
        self.assertIn("goal", json.loads(data)["object_to_target_mm"]["block"])
