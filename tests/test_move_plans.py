"""Separate request-only planning from reading and executing a condition."""

import json
import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.rua import move_plans as p
from integrations.rua.assets import DEFAULT, MOUNTS
from rcl import MockRobot, cues


class Plans(unittest.TestCase):
    def test_direct_role_control_changes_only_the_instructions(self):
        self.assertEqual(p.PLAIN.splitlines(), [s for s in p.ROLE.splitlines() if "if_seen" not in s])
        self.assertTrue(p.WORDING["guided"].startswith(p.PLAIN))
        for role in p.WORDING.values():
            self.assertNotIn("if_seen", role)
        for seed in p.TEST:
            case = p.scenario("h1", seed)
            trials = list(p.trials(case, wording=True))
            self.assertEqual(sorted(trials), sorted(product(p.probe.TAGS, p.DIRECTIONS, (False, True), p.WORDING)))
            self.assertEqual(sum(role == "plain" for *_, role in trials[::2]), 4)

    def test_cross_product_and_equal_evidence(self):
        for robot in p.moves.ROBOTS:
            cases = [p.scenario(robot, seed) for seed in p.TEST]
            fields = ("side", "axis", "language", "distance")
            self.assertEqual(len({tuple(c[k] for k in fields) for c in cases}), 16)
            for case in cases:
                self.assertEqual(list(sorted(p.trials(case))),
                                 sorted(product(p.probe.TAGS, p.DIRECTIONS, (False, True), p.MODES)))
                self.assertIs(case["pose_wait"], robot == "g1")
        tree = MockRobot().observe()
        case = p.scenario("g1", p.DEV.start)
        menu = p.menu_for(case, tree)
        with self.assertRaises(ValueError):
            p.offer(case, menu, "rose", "forward", False, "direct")
        raw, _, choices = p.offer(case, menu, "rose", "forward", False, "request")
        self.assertEqual(set(json.loads(raw)), {"request", "available"})
        self.assertEqual(choices, menu.choices()+["skip()"])
        self.assertEqual(raw, p.offer(case, menu, "rose", "forward", False, "camera")[0])
        source = p.program(case, "rose", "forward")
        code, plan = p.select(menu, tree, (raw, None, choices), {"raw": source}, "request")
        for match in [None, *menu.paths]:
            sample = dict(exposure="current", readings={k: ["rose"] if k == match else [] for k in menu.paths})
            view = cues.observe(tree, menu.paths, menu.vocabulary, **sample)
            with self.assertRaises(ValueError):
                p.offer(case, menu, "rose", "forward", False, "request", view)
            self.assertEqual(p.target(case, sample, "rose", "forward"), p.resolve(code, plan, tree, sample))
            self.assertEqual(choices, p.offer(case, menu, "rose", "forward", False, "observed", view)[2])
            self.assertEqual(choices[::-1], p.offer(case, menu, "fell", "back", True, "request")[2])


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with rendering")
class PhysicalPlans(unittest.TestCase):
    def test_pair_wording_against_same_physics_and_camera(self):
        seed = p.DEV.start
        case = p.scenario("x5", seed)
        with p.moves.station("x5") as world, TemporaryDirectory() as tmp:
            baseline, path = Path(tmp)/"base.gz", Path(tmp)/"new.gz"
            original = p.episode(world, case, None)
            row = p.episode(world, case, None, wording=True)
            p.save(baseline, [original])
            p.save(path, [row])
            report = p.audit(path, "x5", [seed], control=True, world=world, baseline=baseline)
            self.assertEqual(report["physical_branches"], 3)
            for label in p.WORDING:
                self.assertEqual(report[label]["passed"], 8)
                self.assertEqual(report[label]["both"], 4)
            self.assertEqual(len(report["comparisons"]), 5)
            self.assertFalse(any(sum(d.values()) for d in report["comparisons"].values()))
            for key, value in (("user", "x"), ("camera", False), ("mode", "direct"), ("code", None)):
                copy = deepcopy(row)
                copy["decisions"][0][key] = value
                with self.assertRaises(ValueError):
                    p.inspect(copy, case, True, wording=True)
            copy = deepcopy(row)
            copy["role"]["plain"] = p.ROLE
            with self.assertRaises(ValueError):
                p.inspect(copy, case, True, wording=True)
            for field in ("image", "sample", "first"):
                with self.assertRaisesRegex(ValueError, "Changed input"):
                    p.pair_baseline({**row, field: None}, original, case, True)
            copy = deepcopy(row)
            copy["branches"][p.moves.WAIT]["trace"]["samples"][0]["tick"] += 1
            with self.assertRaisesRegex(ValueError, "Changed common"):
                p.pair_baseline(copy, original, case, True)

    def test_replay_control_and_reject_changed_input_access(self):
        seed = p.DEV.start
        case = p.scenario("x5", seed)
        with p.moves.station("x5") as world, TemporaryDirectory() as tmp:
            row = p.episode(world, case, None)
            path = Path(tmp)/"trace.jsonl.gz"
            p.save(path, [row])
            report = p.audit(path, "x5", [seed], control=True, world=world)
            self.assertEqual(report["physical_branches"], 3)
            for mode in p.MODES:
                self.assertEqual(report[mode]["passed"], 8)
                self.assertEqual(report[mode]["complete"], 1)
                self.assertEqual(report[mode]["both"], 4)
            i = next(i for i, d in enumerate(row["decisions"]) if d["mode"] == "request")
            for key, value in (("user", "other"), ("mode", "camera"), ("camera", True),
                               ("selected", "other"), ("code", p.SKIP), ("direction", "invalid")):
                other = deepcopy(row)
                other["decisions"][i][key] = value
                with self.assertRaises(ValueError):
                    p.inspect(other, case, control=True)

    def test_wrong_method_on_missing_tag_is_not_a_successful_skip(self):
        case = p.scenario("x5", p.DEV.start)

        class Wrong:
            def review(self, role, user):
                message = json.loads(user)
                if "observation" in message:
                    raise AssertionError("tags leaked into the request")
                return dict(raw=p.program(case, "fell", "forward"), input_tokens=1, output_tokens=2, seconds=.1)

            def __call__(self, role, user, image):
                if not image:
                    raise AssertionError("no camera")
                return dict(raw=p.SKIP, input_tokens=1, output_tokens=2, seconds=.1)

        with p.moves.station("x5") as world:
            row = p.episode(world, case, Wrong())
            scores, _ = p.inspect(row, case)
            self.assertTrue(scores["request", "fell", "forward", True]["skipped"])
            self.assertFalse(scores["request", "fell", "back", True]["skipped"])
            self.assertTrue(scores["request", "fell", "back", True]["wrong_direction"])
            self.assertFalse(scores["request", "rose", "forward", True]["passed"])
            self.assertTrue(scores["request", "rose", "forward", True]["wrong_tag"])
