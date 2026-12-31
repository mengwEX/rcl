"""Optional physical fingertip translation and shared compact capability checks."""

import importlib.util
import io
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
    def test_per_device_finger_directions(self):
        tree = MockRobot().observe()
        key = "left.hand.index.move_mm"
        cap = node(tree, "left.hand.index")["actions"]["move"]
        named = key+"(toward_palm,8,900ms)"
        with self.assertRaises(RCLError):
            expand(named, tree)
        # Deliberately unlike H1Hand. No default or mirroring can pass this test.
        names = {"toward_palm": "forward", "toward_back": "back", "away_from_middle": "up"}
        cap.update(min_m=.004, direction_names=names)
        check_tree(tree)
        menu = catalog(tree)
        check_catalog(tree, menu)
        if Draft202012Validator:
            check_schema(tree, "tree")
            check_schema(menu, "catalog")
        self.assertEqual(expand(named, tree), expand(named.replace("toward_palm", "forward"), tree))
        self.assertEqual(expand(key+"(away_from_middle,7)", tree), expand(key+"(up,7)", tree))
        with self.assertRaises(RCLError):
            expand(named.replace("left.", "right."), tree)
        menu["calls"][key]["direction_names"]["toward_palm"] = "back"
        self.assertEqual(cap["direction_names"]["toward_palm"], "forward")
        with self.assertRaises(ValueError):
            check_catalog(tree, menu)
        cap["direction_names"] = {"toward_back": "back"}
        check_tree(tree)
        with self.assertRaises(RCLError):
            expand(named, tree)
        cap["directions"] = ["forward", "back", "up"]
        for bad in ({}, 1, None, [], {"toward_palm": ["up"]}, {"toward_palm": "left"},
                    {"inward": "up"}, {"toward_palm": "forward", "toward_back": "up"},
                    {"toward_back": "back", "away_from_middle": "forward"}):
            cap["direction_names"] = bad
            with self.assertRaises(ValueError):
                check_tree(tree)
            with self.assertRaises(RCLError):
                expand(named, tree)
        cap["direction_names"] = names
        del cap["min_m"]
        with self.assertRaises(ValueError):
            check_tree(tree)
        if Draft202012Validator:
            with self.assertRaises(ValueError):
                check_schema(tree, "tree")
        del cap["direction_names"]
        node(tree, "left.hand")["actions"]["move"].update(min_m=.005, direction_names=names)
        with self.assertRaises(ValueError):
            check_tree(tree)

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
        self.assertEqual(push_settings(SimpleNamespace(**args, finger_names=True)),
                         {"fingertips": True, "finger_names": True})
        with self.assertRaises(ValueError):
            push_settings(SimpleNamespace(**{**args, "fingertips": False, "finger_names": True}))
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

    def test_persistent_durations_keep_current_index_state(self):
        from rcl.conformance import check_durations
        from rcl.sim.__main__ import serve

        before = self.hand.observe()
        ask = dict(method="durations", window_ms=160)
        messages = [ask, dict(ask, window_ms=True), dict(ask, windows_ms=40),
                    dict(method="observe"), dict(method="run", request_id="stand",
                    snapshot=before["snapshot"], syntax=COMPACT, source="body.stand(2000ms)"),
                    ask, dict(method="observe")]
        out = io.StringIO()
        serve(self.hand, io.StringIO("\n".join(map(json.dumps, messages))), out)
        initial, bad, unknown, observed, done, current, final = map(json.loads, out.getvalue().splitlines())
        self.assertEqual(observed, before)
        self.assertEqual(bad["error"]["code"], "TIME_GRID")
        self.assertEqual(unknown["error"]["code"], "INPUT")
        self.assertEqual(done["status"], "succeeded")
        self.assertEqual(done["after"], final["snapshot"])
        self.assertNotEqual(initial["snapshot"], current["snapshot"])
        check_durations(before, initial, window_ms=160)
        check_durations(final, current, window_ms=160)
        self.assertIn("left.hand.index.move_mm", current["calls"])
        with self.assertRaises(ValueError):
            check_durations(final, initial, window_ms=160)

    def test_driver_scope(self):
        from rcl.sim import Humanoid
        with self.assertRaises(ValueError):
            Humanoid("stand", finger_names=True)
        for kwargs in (dict(task="reach"), dict(robot="h1"), dict(balance=False), dict(two_hands=True)):
            with self.assertRaises(ValueError):
                Humanoid(**{**dict(task="stand"), **kwargs}, fingertips=True)
        with Humanoid("stand") as plain:
            self.assertNotIn("left.hand.index.move_mm", plain.catalog()["calls"])
            self.assertNotIn("left.hand.index", plain.scene()["sites"])

    def test_equal_source_opposite_axes_and_stale_map(self):
        from rcl.sim import Humanoid
        source = (SCRIPTS/"finger-names.rclc").read_text()
        raw = source.replace("away_from_middle", "right", 1).replace("away_from_middle", "left")
        self.assertEqual(self.submit("no-names", source)["status"], "rejected")
        with Humanoid("stand", "h1hand", 63400, fingertips=True, finger_names=True) as h:
            start = h.observe()
            token = start["snapshot"]
            check_tree(start)
            check_catalog(start, h.catalog())
            self.assertEqual(h.compare(token, source, raw, syntax=COMPACT)["status"], "match")
            self.assertEqual(expand(source, start), expand(raw, start))
            for bad in (source.replace("away_from_middle", "inward"), source.replace(",6", ",3"),
                        source.replace("right.hand.index", "left.hand.middle")):
                self.assertEqual(h.check(token, bad, syntax=COMPACT)["status"], "rejected")
            self.assertEqual(h.observe(), start)
            receipt = h.run("both", token, source, syntax=COMPACT)
            end = h.observe()
            verify_success(start, source, receipt, end, request_id="both", syntax=COMPACT)
            self.assertEqual([r["goal"][1] for r in receipt["reports"][1:]], [-.006, .006])
            self.assertEqual(h.run("again", token, source, syntax=COMPACT)["error"]["code"], "STALE")
            self.assertEqual(h.observe(), end)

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
            args[args.index(str(SCRIPTS / "index.rclc"))] = str(SCRIPTS / "finger-names.rclc")
            path = Path(folder) / "named.jsonl"
            args[-1] = str(path)
            process = subprocess.run([*args, "--finger-names"], cwd=ROOT, capture_output=True, text=True, timeout=90)
            self.assertEqual(process.returncode, 0, process.stderr)
            record = from_mcp(path)
            self.assertTrue(record["finger_names"])
            self.assertEqual(replay(record)["ticks"], 140)
