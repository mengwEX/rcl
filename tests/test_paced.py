"""Changing signals must be measured on the clock, including at a client-side rescan."""

import ctypes.util
import importlib.util
import json
import unittest
from collections import Counter
from copy import deepcopy
from itertools import product

from integrations.rua import case, inspector, records
from integrations.rua.contact.evidence import ROOT
from integrations.rua.switch import paced, paced_study, panel, signature_study, study

from .test_physics import ENABLED


class TimingTests(unittest.TestCase):
    def test_order_map_language_balance_and_goal_construction(self):
        names = ("left", "right")
        planned = set(product(product(names, repeat=2), (400, 1000), (0, 1)))
        self.assertTrue(set(signature_study.DEV).isdisjoint(signature_study.TEST))
        for cohort in (signature_study.DEV, signature_study.TEST):
            observed = Counter()
            for seed in cohort:
                order = paced.directions(seed)
                for branch in panel.CHOICES:
                    colors, mapping, zh = panel.assignment(seed, branch)
                    observed[order, mapping["red"], zh] += 1
                    first, second = [dict(zip(names, colors[i:i+2])) for i in (0, 2)]
                    expected = [mapping[lamp[side]] for lamp in (first, second) for side in order]
                    self.assertEqual(panel.goals(seed, branch, channels=order), expected)
            self.assertEqual(observed, dict.fromkeys(planned, 2))

    def test_correct_rule_and_incidental_pass_are_separate(self):
        seed = signature_study.DEV[0]
        _, _, _, _, stored = next(x for x in records.cases("timers", development=True) if x[0] == "remaining")
        first = stored["turns"][0]
        _, times, _ = panel.assignment(seed, 0)
        for method in paced.RULES:
            for a, b in product(("left", "right"), repeat=2):
                response = f'scan(2,{a},{b},red,{times["red"]},blue,{times["blue"]})'
                row = dict(seed=seed, method=method, outcome=dict(strict=True),
                           turns=[dict(first, generation=dict(raw=response))])
                data = signature_study.decision(row)
                self.assertTrue(data["durations"])
                self.assertEqual(data["exact_rule"], (a, b) == paced.directions(seed))
                self.assertNotEqual(data["mismatch_passed"], data["exact_rule"])

    def test_identical_first_instruction_and_opposite_second_signal(self):
        self.assertTrue(set(paced_study.TEST).isdisjoint(panel.DEV))
        for seed in (*panel.DEV, *paced_study.TEST):
            values, other = (panel.assignment(seed, b) for b in panel.CHOICES)
            self.assertEqual(values[1:], other[1:])
            self.assertEqual(values[0][:2], other[0][:2])
            self.assertTrue(all(x != y for x, y in zip(values[0][2:], other[0][2:])))
        self.assertEqual(len(paced_study.SCHEDULE), 4)
        self.assertEqual(len(paced_study.RULE), 4)
        for a, b in paced_study.RULE:
            self.assertNotIn(a, paced.TWO)
            self.assertIn(b, paced.TWO)
            self.assertEqual(a.endswith("_back"), b.endswith("_back"))
            self.assertEqual(a in paced.EARLY, b in paced.EARLY)

    @unittest.skipUnless(ENABLED and ctypes.util.find_library("EGL") and importlib.util.find_spec("PIL"),
                         "Install the HumanoidBench camera stack")
    def test_second_image_is_required_and_the_final_wait_has_a_cost(self):
        from integrations.rua.switch.camera import camera
        from rcl.sim.backend import door_environment

        seed, robot = panel.DEV[0], study.DEV_ROBOT
        active = study.settings(ROOT)
        mapping = panel.assignment(seed, 0)[1]

        def scripted(role, user, png):
            raw = user
            if raw != "wait_remaining()":
                raw = f'scan(2,left,right,red,{mapping["red"]},blue,{mapping["blue"]})'
                self.assertIn(raw, json.loads(user)["available_calls"])
            return dict(raw=raw, output_tokens=12, input_tokens=150, seconds=.1)

        with door_environment(robot) as env, camera(env.unwrapped) as render:
            rows = [paced.episode(env, render, robot, active, scripted, "early_rescan", "live", seed, b)
                    for b in panel.CHOICES]
            for b, row in enumerate(rows):
                paced.audit(row, robot, active, "early_rescan", "live", seed, b, env=env, render=render)
                self.assertEqual([len(t["samples"]) for t in row["turns"]], [2, 1])
                self.assertEqual([t["cost"]["receipt"]["elapsed_ms"] for t in row["turns"]], [600, 600])
                self.assertEqual(row["end"]["scene"]["remaining_ms"], 0)
            blank = paced.episode(env, render, robot, active, scripted, "early_rescan", "gray", seed, 0)
            self.assertEqual(blank["turns"][0]["result"]["error"]["code"], "NO_READING")
            self.assertEqual(blank["turns"][0]["result"]["legs"], [])

        metrics = paced_study.measures(rows)
        self.assertEqual(metrics["rerouted_passes"], 1)
        self.assertEqual(metrics["calls"], 4)
        self.assertEqual(metrics["charged_ms"], 2400)
        summaries = {f"{seed}/{i}": inspector.summarize("paced", row, str) for i, row in enumerate(rows)}
        inspector.validate(metrics, 2, inspector.stats("paced", summaries))
        self.assertNotEqual(summaries[f"{seed}/0"][1][0][9][-1], summaries[f"{seed}/1"][1][0][9][-1])
        output = case.details("paced", ("early_rescan", robot, "", f"{seed}/0", rows[0]))
        self.assertIn("new panel at ", output)
        self.assertNotIn("correction", output)
        for change in ("samples", "cost", "receipt"):
            fake = deepcopy(rows[0])
            t = fake["turns"][0]
            if change == "samples":
                t["samples"][1] = deepcopy(rows[1]["turns"][0]["samples"][1])
            elif change == "cost":
                t["cost"]["receipt"]["elapsed_ms"] = 0
            else:
                t["result"]["legs"][1]["receipt"]["reports"][0]["contact_samples"][10] ^= True
            with self.subTest(change=change), self.assertRaises(ValueError):
                paced.audit(fake, robot, active, "early_rescan", "live", seed, 0)
