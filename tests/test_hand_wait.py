"""Position and orientation are separate G1 wait objectives."""

import math
import subprocess
import sys
import unittest
from copy import deepcopy

from benchmarks import hand_wait as study
from .test_physics import ENABLED, ROOT


class HandMeasurements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev = list(study.read(ROOT / "results/motion/hand-wait/dev.jsonl.gz"))
        cls.seed = study.DEV[-1]

    def test_hand_cases_and_labels(self):
        self.assertEqual(len(self.dev), len(study.DEV))
        self.assertEqual(len({tuple(study.setup(s).values())[1:] for s in study.NEW}), 96)
        self.assertEqual(study.sources(study.setup(self.seed)), (
            "right.hand.move_mm(down,24,800ms)", "wait_ms(400).wait_ms(400)",
            "right.hand.move_mm(up,12,800ms)"))
        with self.assertRaises(ValueError):
            study.setup(65439)
        result = study.inspect(self.dev[-1], self.seed)
        self.assertFalse(result["ordinary"]["position"])
        self.assertTrue(result["position"]["position"])
        self.assertFalse(result["position"]["orientation"])
        self.assertTrue(result["pose"]["passed"])

    def test_peak_path_excess_and_jump(self):
        rows = [{"xyz": {study.SITES[0]: [0, x, 0], study.SITES[1]: [0, 0, 0]}}
                for x in (0, .004, -.002, .003)]
        values = study.motion("xyz", rows, 1000, math.dist)
        for actual, expected in zip(values, (4, 15, 12, 6), strict=True):
            self.assertAlmostEqual(actual, expected)

    def test_attitude_alone_can_fail_and_antipodes_match(self):
        row = deepcopy(self.dev[-1])
        samples = row["variants"]["pose"]["readings"]
        for sample in samples[1:]:
            sample["world_xyzw"] = {k: [-v for v in q] for k, q in samples[0]["world_xyzw"].items()}
        self.assertTrue(study.inspect(row, self.seed)["pose"]["passed"])
        x, y, z, w = samples[0]["world_xyzw"]["left.hand"]
        c, s = math.cos(.05), math.sin(.05)
        samples[7]["world_xyzw"]["left.hand"] = [c*x+s*w, c*y-s*z, c*z+s*y, c*w-s*x]
        score = study.inspect(row, self.seed)["pose"]
        self.assertAlmostEqual(score["deg"], math.degrees(.1))
        self.assertFalse(score["orientation"])
        self.assertTrue(score["position"])
        self.assertFalse(score["passed"])

    def test_invalid_evidence_and_lost_support(self):
        for changes in ({"world_xyzw": {k: [0.]*4 for k in study.SITES}},
                        {"tick": 1}, {"upright": float("nan")}, {"support": "floor"}):
            row = deepcopy(self.dev[-1])
            row["variants"]["pose"]["readings"][1].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                study.inspect(row, self.seed)
        row = deepcopy(self.dev[-1])
        row["variants"]["pose"]["readings"][1]["support"] = "left"
        score = study.inspect(row, self.seed)["pose"]
        self.assertFalse(score["support"])
        self.assertFalse(score["passed"])


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh for G1 tests")
class HandFeedback(unittest.TestCase):
    def test_frozen_reference_until_a_new_move_or_reset(self):
        from rcl.sim import Humanoid

        with Humanoid("stand", "g1", hold_hand_poses=True) as robot:
            def observe(waits):
                robot.reset(65203)
                self.assertFalse(robot.controller.held_rotations)
                self.assertFalse(robot._holding_hands)
                move, _, follow = study.sources(study.setup(65203))
                study.dispatch(robot, study.READY, "ready")
                study.dispatch(robot, move, "opening")
                first = study.sample(robot)
                series = []
                robot.on_tick = lambda bot, _: series.append(study.sample(bot))
                for i, source in enumerate(waits):
                    self.assertEqual(study.dispatch(robot, source, str(i))["receipt"]["status"], "succeeded")
                    for side in ("left", "right"):
                        self.assertEqual(robot.controller.targets[side].tolist(),
                                         first["positions_m"][side+".hand"])
                        self.assertIn(side, robot.controller.held_rotations)
                robot.on_tick = None
                self.assertEqual(len(series), 40)
                self.assertEqual(study.dispatch(robot, follow, "next")["receipt"]["status"], "succeeded")
                self.assertFalse(robot._holding_hands)
                self.assertFalse(robot.controller.held_rotations)
                study.dispatch(robot, "wait_ms(40)", "again")
                self.assertTrue(robot.controller.held_rotations)
                return series

            self.assertEqual(observe(["wait_ms(800)"]), observe(["wait_ms(400)"] * 2))
            study.inspect(study.run(robot, 65203), 65203)

    def test_unsupported_modes(self):
        from rcl.sim import Humanoid

        for name, options in (("h1", {}), ("g1", {"hold_hands": True}), ("g1", {"balance": False})):
            with self.assertRaises(ValueError):
                Humanoid("stand", name, hold_hand_poses=True, **options)
        with self.assertRaises(ValueError):
            Humanoid("stand", "g1", hold_hand_poses=1)
        for opts in ([], ["--robot", "g1", "--task", "stand", "--hold-hands"]):
            proc = subprocess.run([sys.executable, "-m", "rcl.sim", "tree", "--hold-hand-poses", *opts],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("error:", proc.stderr)
