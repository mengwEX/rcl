"""Portable contract checks for implementers and the RUA-side example."""

import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from examples.arm import BenchArm
from rcl import RCLError, compile_rcl
from rcl.adapter import Adapter, Feedback
from rcl.conformance import check_tree

from .test_contract import ROOT, Draft202012Validator, blocks

SOURCE = (ROOT / "examples/arm.rcl").read_text()
PRE = 'rcl("arm/0.2")'
UP = ".tool.move(up,5cm,body,400ms)"


def submit(host, source, key="a"):
    return host.run(key, host.observe()["snapshot"], source)


class AdapterTests(unittest.TestCase):
    def test_different_native_devices_same_result(self):
        results = []
        for model, native, gap in [("mm", [-50, 400, 300], 32), ("counts", [6000, 1000, 8000], 480)]:
            arm = BenchArm(model)
            host = Adapter(arm)
            initial = host.observe()
            self.assertEqual(host.check(initial["snapshot"], SOURCE), {"status": "valid", "planned_ms": 1700})
            self.assertEqual(host.observe(), initial)
            result = host.run("test", initial["snapshot"], SOURCE)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["elapsed_ms"], 1700)
            self.assertEqual(arm.raw_position, native)
            self.assertEqual(arm.raw_gap, gap)
            self.assertEqual(host.run("test", initial["snapshot"], SOURCE), result)
            self.assertEqual(host.observe()["scene"]["tick"], 170)
            results.append(result["reports"])
        self.assertEqual(results[0], results[1])

    def test_other_profile_needs_explicit_binding(self):
        other = SOURCE.replace("arm/0.2", "gantry/0.2")
        self.assertEqual(compile_rcl(other)["profile"], "gantry/0.2")
        arm = BenchArm()
        self.assertEqual(submit(Adapter(arm), other)["error"]["code"], "PROFILE")
        self.assertEqual(arm.tick, 0)
        for source in [PRE + ".body.stand(1000ms)", PRE + ".tool.step(up,5cm,body,400ms)",
                       'rcl("arm/0.3").wait(100ms)', PRE + ".wait(1ms)\ud800"]:
            with self.assertRaises(RCLError):
                compile_rcl(source)

    def test_partial_effect_is_retained(self):
        arm = BenchArm(gain=0.8)
        result = submit(Adapter(arm), SOURCE)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(len(result["reports"]), 1)
        self.assertAlmostEqual(result["reports"][0]["error"], 0.01)
        self.assertEqual(arm.position(), [0.30, 0.0, 0.29])
        self.assertEqual(arm.closure(), 0.0)

    def test_static_checks_precede_motion(self):
        arm = BenchArm()
        host = Adapter(arm)
        for i, (s, code) in enumerate([
            (UP + ".tool.reach(missing,800ms)", "NO_REFERENCE"),
            (UP + ".tool.reach(goal,linear,800ms)", "UNSUPPORTED"),
            (UP + ".wait(75ms)", "TIME_GRID"),
            (UP + ".tool.move(down,15cm,body,400ms)" * 2, "UNREACHABLE"),
            (".parallel(tool.reach(goal,800ms),tool.gripper.curl(60%,500ms))", "CONFLICT"),
        ]):
            r = submit(host, PRE + s, str(i))
            self.assertEqual(r["error"]["code"], code)
            self.assertEqual(r["status"], "rejected")
            self.assertEqual(arm.tick, 0)

    def test_external_state_invalidates_snapshot(self):
        arm = BenchArm()
        h = Adapter(arm)
        token = h.observe()["snapshot"]
        arm.raw_position[-1] += 7
        r = h.run("first", token, SOURCE)
        self.assertEqual(r["error"]["code"], "STALE")
        self.assertNotEqual(r["after"], token)
        self.assertEqual(h.observe()["snapshot"], r["after"])
        self.assertEqual(arm.tick, 0)

    def test_feedback_failure_blocks_session_and_replay(self):
        class LinkLoss(BenchArm):
            def execute(self, group):
                super().execute(group)
                raise OSError("Simulated disconnection after execution")

        arm = LinkLoss()
        host = Adapter(arm)
        first = submit(host, SOURCE)
        self.assertEqual(first["error"]["code"], "FEEDBACK_LOST")
        self.assertIsNone(first["reports"][0]["actual"])
        self.assertIsNone(first["reports"][0]["error"])
        self.assertEqual(host.run("a", first["before"], SOURCE), first)
        self.assertEqual(submit(host, SOURCE, "b")["error"]["code"], "FEEDBACK_LOST")
        self.assertEqual(arm.tick, 40)
        self.assertFalse(host.observe()["nodes"][1]["actions"]["move"]["enabled"])

    def test_late_or_invalid_feedback_stops_tail(self):
        for actual, elapsed, code in [([0, 0, 0.05], 410, "TIMEOUT"),
                                      ([0, 0, float("nan")], 400, "FEEDBACK_LOST"),
                                      (None, 400, "FEEDBACK_LOST")]:
            with self.subTest(code=code):
                arm = BenchArm()
                arm.execute = lambda group: Feedback(elapsed, (actual,))
                result = submit(Adapter(arm), SOURCE)
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(len(result["reports"]), 1)
                json.dumps(result, allow_nan=False)

    def test_tree_integrity_checks(self):
        for edit in (
            lambda t: t["nodes"].append(t["nodes"][-1]),
            lambda t: t["nodes"].pop(1),
            lambda t: t["scene"].update(tick_ms=0),
            lambda t: t["nodes"][1]["actions"]["reach"].update(high_m=[-1, 0, 0]),
            lambda t: t["nodes"][1]["actions"]["move"].update(locks=["tool.gripper"]),
            lambda t: t["nodes"][1]["actions"]["move"].update(min_ms=9999),
            lambda t: t["scene"]["objects"]["goal"].update(position_m=[None, 0, 1]),
        ):
            tree = Adapter(BenchArm()).observe()
            check_tree(tree)
            edit(tree)
            with self.assertRaises(ValueError):
                check_tree(tree)

    def test_rotation_quaternion_sign_and_path_semantics(self):
        class Extra(BenchArm):
            def describe(self):
                t = super().describe()
                base = dict(locks=["tool"], enabled=True, min_ms=100, max_ms=1000)
                actions = t["nodes"][1]["actions"]
                actions["rotate"] = dict(base, frame="body", axes=["z"], max_rad=math.pi, tolerance_rad=0.01)
                actions["path"] = dict(base, frame="world", max_points=3, min_segment_ms=100,
                                       low_m=[0, 0, 0], high_m=[1, 1, 1], tolerance_m=0.01, max_via_error_m=0.04)
                return t

        arm = Extra()
        host = Adapter(arm)
        arm.execute = lambda g: Feedback(500, ([0, 0, -1, 0],))
        self.assertEqual(submit(host, PRE + ".tool.rotate(z,180deg,body,500ms)")["status"], "succeeded")
        path = PRE + ".tool.path(world,via(0m,0m,1m,100ms),to(1m,0m,1m,200ms))"
        arm.execute = lambda g: Feedback(100, ([dict(actual_m=[0, 0.1, 1], elapsed_ms=100)],))
        self.assertEqual(submit(host, path, "via")["error"]["code"], "PATH_DEVIATION")
        arm.execute = lambda g: Feedback(300, ([dict(actual_m=[0, 0.02, 1], elapsed_ms=100),
                                                dict(actual_m=[1, 0, 1], elapsed_ms=200)],))
        self.assertEqual(submit(host, path, "goal")["status"], "succeeded")

    def test_offline_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree.json"
            tree.write_text(json.dumps(Adapter(BenchArm()).observe()))
            command = [sys.executable, "-m", "rcl.conformance", str(tree)]
            result = subprocess.run(command + ["examples/arm.rcl"], cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("1700 ms", result.stdout)
            result = subprocess.run(command + ["examples/greet.rcl"], cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stderr)["code"], "PROFILE")

    def test_bilingual_specification(self):
        for kind in ("rcl", "json", "ebnf"):
            self.assertEqual(blocks("SPEC.md", kind), blocks("SPEC.zh-CN.md", kind))
        arm, route = blocks("SPEC.md", "rcl")
        self.assertEqual(compile_rcl(arm), json.loads(blocks("SPEC.md", "json")[0]))
        self.assertEqual(compile_rcl(arm), compile_rcl(SOURCE))
        self.assertEqual(compile_rcl(route)["steps"][0]["do"][0]["ms"], 2300)

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_arm_tree_and_program_schemas(self):
        for name in ("tree", "program"):
            schema = Draft202012Validator(json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text()))
            value = Adapter(BenchArm()).observe() if name == "tree" else compile_rcl(SOURCE)
            schema.validate(value)
        self.assertFalse(schema.is_valid(dict(compile_rcl('rcl("humanoid/0.2").body.stand(500ms)'),
                                              profile="arm/0.2")))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional dependency: mcp")
    def test_rua_selects_from_capabilities(self):
        from examples.rua import plan

        tree = Adapter(BenchArm()).observe()
        self.assertEqual(plan(tree), PRE + ".tool.reach(goal,5000ms)")
        tree["nodes"][1]["actions"]["reach"].update(enabled=False, reason="OFFLINE")
        with self.assertRaises(ValueError):
            plan(tree)
