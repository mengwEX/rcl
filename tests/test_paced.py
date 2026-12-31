"""Changing signals must be measured on the clock, including at a client-side rescan."""

import ctypes.util
import importlib.util
import json
import unittest
from copy import deepcopy

from integrations.rua import case, inspector
from integrations.rua.contact.evidence import ROOT
from integrations.rua.switch import paced, paced_study, panel, study

from .test_physics import ENABLED


class TimingTests(unittest.TestCase):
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
