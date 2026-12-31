"""Optional physical fingertip translation and shared compact capability checks."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rcl import MockRobot, RCLError
from rcl.compact import COMPACT, catalog, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.receipt import verify_success
from rcl.sim.calibration import push_settings
from rcl.usage import examples

from .test_contract import ROOT, Draft202012Validator
from .test_physics import ENABLED, PRE, SCRIPTS


def node(tree, path):
    return next(item for item in tree["nodes"] if item["path"] == path)


class MinimumTranslationTests(unittest.TestCase):
    def test_minimum_and_catalog_match_in_both_units(self):
        tree = MockRobot().observe()
        path = "left.hand.index"
        key = path + ".move_mm"
        cap = node(tree, path)["actions"]["move"]
        self.assertNotIn("min_mm", catalog(tree)["calls"][key])
        cap.update(min_m=0.012, directions=["down"])
        check_tree(tree)
        menu = catalog(tree)
        entry = menu["calls"][key]
        self.assertEqual((entry["min_mm"], entry["max_mm"], entry["tolerance_mm"]), (12, 15, .5))
        entry["min_mm"] = 12
        check_catalog(tree, menu)
        self.assertIn("(down,12,", examples(tree)["examples"][key])
        if Draft202012Validator:
            check_schema(tree, "tree")
            check_schema(menu, "catalog")
        for n in ("12", "15"):
            expand(f"{key}(down,{n})", tree)
        for n in ("11.999", "15.001"):
            with self.assertRaises(RCLError) as caught:
                expand(f"{key}(down,{n})", tree)
            self.assertEqual(caught.exception.detail["code"], "LIMIT")
        entry.pop("tolerance_mm")
        with self.assertRaises(ValueError):
            check_catalog(tree, menu)
        if Draft202012Validator:
            with self.assertRaises(ValueError):
                check_schema(menu, "catalog")
        for bad in (False, 0, -1, None, .016, float("nan"), float("inf")):
            cap["min_m"] = bad
            with self.assertRaises(ValueError):
                check_tree(tree)

    def test_calibration_requires_explicit_compatible_driver(self):
        args = dict(task="stand", robot="h1hand", fingertips=True, two_hands=None,
                    sweep_calibration=None, compensate=False)
        self.assertEqual(push_settings(SimpleNamespace(**args)), {"fingertips": True})
        for changes in (dict(task="reach"), dict(robot="g1"), dict(robot="h1"), dict(compensate=True),
                        dict(profile="humanoid/0.1"), dict(two_hands="push"), dict(sweep_calibration="s")):
            with self.assertRaises(ValueError):
                push_settings(SimpleNamespace(**{**args, **changes}))


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh for MuJoCo")
class IndexPadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from rcl.sim import Humanoid
        cls.hand = Humanoid("stand", "h1hand", 0, fingertips=True)
        cls.addClassCleanup(cls.hand.close)

    def setUp(self):
        self.hand.reset(0)

    def submit(self, name, code):
        return self.hand.run(name, self.hand.observe()["snapshot"], code, syntax=COMPACT)

    def test_driver_scope(self):
        from rcl.sim import Humanoid
        for kwargs in (dict(task="reach"), dict(robot="h1"), dict(balance=False), dict(two_hands=True)):
            with self.assertRaises(ValueError):
                Humanoid(**{**dict(task="stand"), **kwargs}, fingertips=True)
        with Humanoid("stand") as plain:
            self.assertNotIn("left.hand.index.move_mm", plain.catalog()["calls"])
            self.assertNotIn("left.hand.index", plain.scene()["sites"])

    def test_group_start_frame_and_distal_motion(self):
        import mujoco
        import numpy as np
        self.assertEqual(self.submit("ready", "body.stand(2000ms)")["status"], "succeeded")
        h = self.hand
        before = h.observe()
        check_tree(before)
        check_catalog(before, h.catalog())
        if Draft202012Validator:
            check_schema(before, "tree")
            check_schema(h.catalog(), "catalog")
        program = "parallel(left.hand.index.move_mm(up,10),right.hand.index.move_mm(down,10))"
        result = self.submit("pads", program)
        after = h.observe()
        verified = verify_success(before, program, result, after, request_id="pads", syntax=COMPACT)
        self.assertEqual((verified["reports"], verified["elapsed_ms"]), (2, 800))
        self.assertEqual(h.run("pads", before["snapshot"], program, syntax=COMPACT), result)
        self.assertEqual(after, h.observe())
        self.assertEqual(node(after, "body")["state"]["support"], "both")
        yaw = before["scene"]["body_yaw_rad"]
        c, s = np.cos(yaw), np.sin(yaw)
        body = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        for side, report in zip(("left", "right"), result["reports"]):
            hand, index = side + ".hand", side + ".hand.index"
            q = node(before, hand)["state"]["orientation_xyzw"]
            r = np.empty(9)
            mujoco.mju_quat2Mat(r, np.array([q[3], *q[:3]]))
            axes = body @ r.reshape(3, 3)

            def site(t, path):
                return np.array(t["scene"]["sites"][path]["position_m"])

            def local(t):
                return np.array(node(t, index)["state"]["position_m"])

            np.testing.assert_allclose(site(before, index), site(before, hand) + axes @ local(before), atol=1e-9)
            actual = axes.T @ (site(after, index) - site(before, index))
            np.testing.assert_allclose(actual, report["actual"], atol=1e-9)
            self.assertLess(np.linalg.norm(actual - report["goal"]), .0015)
            self.assertLess(np.linalg.norm(site(after, hand) - site(before, hand)), .001)
            self.assertLess(np.linalg.norm(local(after) - local(before) - report["goal"]), .002)

    def test_rejected_without_ticking(self):
        h = self.hand
        start = h.observe()
        move = "left.hand.index.move_mm"
        cases = [("UNREACHABLE", move + "(up,10)"), ("DIRECTION", move + "(left,10)"),
                 ("UNSUPPORTED", "left.hand.middle.move_mm(up,8)"),
                 ("LIMIT", move + "(up,3)"), ("LIMIT", move + "(down,13)"),
                 ("LIMIT", move + "(up,8,580ms)"), ("LIMIT", move + "(up,8,1620ms)"),
                 ("CONFLICT", "parallel(" + move + "(up,8),left.hand.move_mm(up,50))"),
                 ("CONFLICT", "parallel(" + move + "(up,8),left.hand.middle.curl_pct(40))")]
        for i, (reason, code) in enumerate(cases):
            result = self.submit(f"bad{i}", code)
            self.assertEqual((result["status"], result["error"]["code"], result["elapsed_ms"]),
                             ("rejected", reason, 0))
        wrong = PRE + ".left.hand.index.move(up,8mm,body,800ms)"
        self.assertEqual(h.check(start["snapshot"], wrong)["error"]["code"], "FRAME")
        self.assertEqual(h.observe(), start)
        result = self.submit("flex", "body.stand(2000ms)\nleft.hand.index.curl_pct(70)\n" + move + "(up,6)")
        self.assertEqual((result["status"], result["error"]["step"], result["elapsed_ms"]), ("failed", 2, 2800))
        before = h.observe()
        self.assertEqual(self.submit("retry", move + "(up,6)")["error"]["code"], "UNREACHABLE")
        self.assertEqual(h.observe(), before)

    def test_side_and_lock_reset(self):
        h = self.hand
        self.assertEqual(self.submit("ready", "body.stand(2000ms)")["status"], "succeeded")
        before = h.observe()
        name = "left.hand.index"
        result = self.submit("one", name + ".move_mm(right,8)")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(result["reports"]), 1)
        self.assertLess(result["reports"][0]["actual"][1], -.0065)
        self.assertFalse(h.controller.palm_guides)
        self.assertNotIn("right", h.controller.targets)
        self.assertNotEqual(node(before, name)["state"], node(h.observe(), name)["state"])
        self.assertEqual(self.submit("curl", "left.hand.index.curl_pct(60)")["status"], "succeeded")
        self.assertFalse(h.controller.palm_guides)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional dependency: mcp")
    def test_example_over_stdio_and_replay(self):
        from benchmarks.replay import from_mcp, replay

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.jsonl"
            args = [sys.executable, "-m", "examples.mcp_operator", "--task", "stand", "--seed", "0",
                    "--fingertips", "--program", str(SCRIPTS / "index.rclc"), "--syntax", COMPACT,
                    "--log", str(path)]
            process = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=90)
            self.assertEqual(process.returncode, 0, process.stderr)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows[1]["result"]["calls"]["right.hand.index.move_mm"]["min_mm"], 4)
            record = from_mcp(path)
            self.assertTrue(record["fingertips"])
            self.assertEqual(replay(record)["ticks"], 220)
