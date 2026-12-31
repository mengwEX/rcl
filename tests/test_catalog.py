"""A device can validate its own compact menu offline against an observed tree."""

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from examples.arm import BenchArm
from rcl import MockRobot
from rcl.adapter import Adapter
from rcl.compact import catalog, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.usage import examples

from .test_contract import ROOT, Draft202012Validator
from .test_dual import Fixture


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.host = Adapter(BenchArm("counts"))
        self.tree, self.menu = self.host.observe(), self.host.catalog()

    def test_snapshot_examples_are_individual_checked_calls(self):
        for host in (self.host, Adapter(Fixture()), MockRobot()):
            tree = host.observe()
            view = examples(tree)
            self.assertEqual(view["snapshot"], tree["snapshot"])
            self.assertTrue(view["examples"])
            for name, source in view["examples"].items():
                self.assertIn(name, host.catalog()["calls"])
                self.assertTrue(source.startswith(name+"("))
                expand(source, tree)
            self.assertEqual(tree, host.observe())
        arm = examples(self.tree)["examples"]
        self.assertEqual(arm["tool.offset_mm"], "tool.offset_mm(goal,5,-20,15,800ms)")
        self.assertEqual(arm["tool.reach_mm"], "tool.reach_mm(300,0,250,800ms)")
        self.assertIn("right.tool.pose_mm", examples(Adapter(Fixture()).observe())["examples"])

    def test_examples_respect_missing_points_limits_and_deadline(self):
        clone = deepcopy(self.tree)
        clone["scene"]["objects"] = {}
        motor = next(n for n in clone["nodes"] if n["path"] == "tool")
        motor["actions"]["move"].update(max_m=0.003, directions=["down"], min_ms=2000)
        calls = examples(clone)["examples"]
        self.assertNotIn("tool.reach", calls)
        self.assertNotIn("tool.offset_mm", calls)
        self.assertEqual(calls["tool.move_mm"], "tool.move_mm(down,1.5,2000ms)")
        clone["scene"]["remaining_ms"] = 800
        self.assertNotIn("tool.move_mm", examples(clone)["examples"])
        clone["scene"]["remaining_ms"] = 0
        self.assertEqual(examples(clone)["examples"], {})
        clone["scene"]["objects"]["invalid.id"] = self.tree["scene"]["objects"]["goal"]
        with self.assertRaises(ValueError):
            examples(clone)

    def test_cross_fields(self):
        check_catalog(self.tree, self.menu)
        for key, bad in [("snapshot", "old"), ("profile", "other/0.2"),
                         ("syntax", "compact/0.9"), ("tick_ms", 20)]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                check_catalog(self.tree, dict(self.menu, **{key: bad}))
        for field, bad in [("args", ["y", "x", "z"]), ("signature", "reach_mm(x,y,z)"),
                           ("op", "move"), ("locks", ["body"]), ("frame", "body"), ("ms", 810)]:
            menu = deepcopy(self.menu)
            menu["calls"]["tool.reach_mm"][field] = bad
            with self.subTest(key=field), self.assertRaisesRegex(ValueError, field):
                check_catalog(self.tree, menu)
        self.assertEqual(self.tree, self.host.observe())

    def test_disabled_or_missing(self):
        node = next(n for n in self.tree["nodes"] if n["path"] == "tool")
        node["actions"]["reach"].update(enabled=False, reason="OFFLINE")
        check_tree(self.tree)
        with self.assertRaisesRegex(ValueError, "unexpected.*tool.offset_mm"):
            check_catalog(self.tree, self.menu)
        menu = catalog(self.tree)
        check_catalog(self.tree, menu)
        menu["calls"].pop("tool.move_mm")
        with self.assertRaisesRegex(ValueError, "Missing.*tool.move_mm"):
            check_catalog(self.tree, menu)

    def test_unordered_locks_and_integer_durations(self):
        node = next(n for n in self.tree["nodes"] if n["path"] == "tool")
        node["actions"]["move"]["locks"] = ["tool", "tool.gripper"]
        menu = catalog(self.tree)
        menu["calls"]["tool.move_mm"]["locks"].reverse()
        check_catalog(self.tree, menu)
        menu["calls"]["tool.move_mm"]["ms"] = 800.0
        with self.assertRaisesRegex(ValueError, "ms"):
            check_catalog(self.tree, menu)
        tree = MockRobot().observe()
        with self.assertRaisesRegex(ValueError, "tick_ms"):
            check_catalog(tree, dict(catalog(tree), tick_ms=True))

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_public_catalog_schema(self):
        schema = json.loads((ROOT/"schemas/catalog.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        for host in (self.host, Adapter(Fixture()), MockRobot()):
            check_schema(host.catalog(), "catalog")
            check_catalog(host.observe(), host.catalog())
        bad = deepcopy(self.menu)
        bad["calls"]["tool.move_mm"]["signature"] = "move_mm(direction,distance)"
        with self.assertRaisesRegex(ValueError, "signature"):
            check_schema(bad, "catalog")

    def test_point_direction_requires_an_explicit_reach_capability(self):
        cap = next(n for n in self.tree["nodes"] if n["path"] == "tool")["actions"]["reach"]
        cap["move_from_mm"] = True
        check_tree(self.tree)
        reported = catalog(self.tree)
        key = "tool.move_from_mm"
        spec = reported["calls"][key]
        self.assertEqual(spec["op"], "reach")
        self.assertEqual(spec["frame"], "world")
        self.assertEqual(spec["direction_frame"], "body")
        self.assertEqual(spec["signature"], key+"(id,direction,distance)")
        self.assertIn(key, examples(self.tree)["examples"])
        check_catalog(self.tree, reported)
        if Draft202012Validator:
            check_schema(self.tree, "tree")
            check_schema(reported, "catalog")
        del spec["direction_frame"]
        with self.assertRaises(ValueError):
            check_catalog(self.tree, reported)
        if Draft202012Validator:
            with self.assertRaises(ValueError):
                check_schema(reported, "catalog")
        for disabled in (False, 1, "true"):
            cap["move_from_mm"] = disabled
            with self.assertRaises(ValueError):
                check_tree(self.tree)
            self.assertNotIn(key, catalog(self.tree)["calls"])

    def test_offline_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, path = (Path(tmp)/f"{k}.json" for k in ("tree", "catalog"))
            tree.write_text(json.dumps(self.tree))
            cmd = [sys.executable, "-m", "rcl.conformance", str(tree), "examples/arm.rclc",
                   "--syntax", "compact/0.4"]
            for flag, code in (("--emit-catalog", 0), ("--catalog", 0), ("--emit-catalog", 2)):
                done = subprocess.run([*cmd, flag, str(path)], text=True, capture_output=True, cwd=ROOT)
                self.assertEqual(done.returncode, code, done.stderr)
            self.assertEqual(json.loads(path.read_text()), self.menu)
            sample_path = Path(tmp)/"examples.json"
            for expected in (0, 2):
                result = subprocess.run([*cmd, "--emit-examples", str(sample_path)],
                                        text=True, capture_output=True, cwd=ROOT)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(json.loads(sample_path.read_text()), examples(self.tree))
            path.write_text(json.dumps(dict(self.menu, snapshot="old")))
            done = subprocess.run([*cmd, "--catalog", str(path)], text=True, capture_output=True, cwd=ROOT)
            self.assertEqual(done.returncode, 2)
            self.assertIn("snapshot", done.stderr)
