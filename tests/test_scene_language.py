"""The 0.2 grammar and capability checks also run with the standard library."""

import json
import unittest
from pathlib import Path

from rcl import MockRobot, RCLError, compile_rcl, validate
from rcl.language import budget

from .test_contract import Draft202012Validator

PRE = 'rcl("humanoid/0.2")'
HAND = ".left.hand."
VIA = "via(0m,-50mm,1m,100ms)"
END = "to(1m,0m,1m,200ms)"
PATH = f"{HAND}path(world,{VIA},{END})"
ROOT = Path(__file__).resolve().parents[1]


class SceneLanguageTests(unittest.TestCase):
    def setUp(self):
        shared = dict(frame="world", locks=["body"], low_m=[-2, -2, 0], high_m=[2, 2, 2],
                      enabled=True, min_ms=100, max_ms=10000, tolerance_m=0.05)
        actions = {
            "reach": dict(shared, modes=["track", "linear"]),
            "path": dict(shared, max_points=8, min_segment_ms=100, max_via_error_m=0.18),
        }
        self.tree = {
            "profile": "humanoid/0.2",
            "nodes": [{"path": "left.hand", "actions": actions}],
            "scene": {"objects": {"goal": {"position_m": [1, 0, 1]}}},
        }

    def test_world_targets(self):
        p = compile_rcl(PRE + HAND + "reach(400mm,-10cm,1.1m,world,linear,800ms)")
        self.assertEqual(p["steps"][0]["do"][0], {
            "op": "reach", "target": "left.hand", "position_m": [0.4, -0.1, 1.1],
            "ms": 800, "frame": "world", "mode": "linear",
        })
        self.assertEqual(validate(p, self.tree), 800)
        a = compile_rcl(PRE + HAND + "reach(goal,500ms)")["steps"][0]["do"][0]
        self.assertEqual(a["ref"], "goal")
        self.assertEqual(a["mode"], "track")
        self.assertNotIn("position_m", a)

    def test_path_ir(self):
        p = compile_rcl(PRE + PATH + ".wait(100ms)")
        a = p["steps"][0]["do"][0]
        self.assertEqual(a["points"], [
            {"position_m": [0, -0.05, 1], "ms": 100},
            {"position_m": [1, 0, 1], "ms": 200},
        ])
        self.assertEqual(a["ms"], 300)
        self.assertEqual(validate(p, self.tree), 400)
        a["ms"] += 1
        with self.assertRaisesRegex(RCLError, "segment sum"):
            validate(p, self.tree)

    def test_waypoints_consume_time_and_item_budgets(self):
        self.assertEqual(budget(compile_rcl(PRE + PATH * 16)["steps"]), 4800)
        for suffix in [PATH * 16 + ".wait(20ms)", PATH.replace("200ms", "10000ms"),
                       PATH.replace(VIA, ",".join([VIA] * 8))]:
            with self.subTest(suffix=suffix), self.assertRaises(RCLError) as caught:
                compile_rcl(PRE + suffix)
            self.assertEqual(caught.exception.detail["code"], "BUDGET")

    def test_malformed_paths_and_targets(self):
        for suffix in (PATH.replace(VIA + ",", ""), PATH.replace("," + END, ""),
                       PATH.replace(END, VIA), PATH.replace("world", "hand"),
                       PATH.replace("0m", "0", 1), PATH.replace("1m", "1deg", 1),
                       HAND + "reach(goal,world,500ms)", HAND + "reach(0m,0m,1m,body,500ms)",
                       HAND + "reach(0m,0m,1m,500ms)", HAND + 'reach("box",500ms)',
                       HAND + "reach(goal,track,500ms)", ".body.stand()"):
            with self.subTest(suffix=suffix), self.assertRaises(RCLError):
                compile_rcl(PRE + suffix)

    def test_reference_workspace_and_conflict(self):
        for suffix, code in [
            (HAND + "reach(box,100ms)", "NO_REFERENCE"),
            (HAND + "reach(3m,0m,1m,world,100ms)", "LIMIT"),
            (PATH.replace("100ms", "80ms"), "LIMIT"),
            (PATH.replace("-50mm", "-3m"), "LIMIT"),
            (f".parallel({PATH[1:]},left.hand.reach(goal,100ms))", "CONFLICT"),
        ]:
            with self.subTest(suffix=suffix), self.assertRaises(RCLError) as caught:
                validate(compile_rcl(PRE + suffix), self.tree)
            self.assertEqual(caught.exception.detail["code"], code)

    def test_versions_do_not_silently_fall_back(self):
        for suffix in [PATH, HAND + "reach(goal,100ms)", ".body.stand(1000ms)"]:
            with self.subTest(suffix=suffix), self.assertRaises(RCLError) as caught:
                compile_rcl('rcl("humanoid/0.1")' + suffix)
            self.assertEqual(caught.exception.detail["code"], "OP")
        m = MockRobot()
        self.assertEqual(m.check(m.observe()["snapshot"], PRE + PATH)["error"]["code"], "PROFILE")

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_schemas_reject_contradictory_actions(self):
        schema = Draft202012Validator(json.loads((ROOT / "schemas/program.schema.json").read_text()))
        p = compile_rcl(PRE + PATH + HAND + "reach(goal,200ms)")
        schema.validate(p)
        self.assertFalse(schema.is_valid(dict(p, profile="humanoid/0.1")))
        p["steps"][1]["do"][0]["position_m"] = [0, 0, 1]
        self.assertFalse(schema.is_valid(p))
        del p["steps"][1]
        p["steps"][0]["do"][0]["points"].pop()
        self.assertFalse(schema.is_valid(p))
