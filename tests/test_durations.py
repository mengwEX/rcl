"""The device tick, consumer window and action duration have distinct meanings."""

import asyncio
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from examples.arm import BenchArm
from rcl import MockRobot, RCLError, compile_rcl
from rcl.adapter import Adapter
from rcl.compact import catalog, expand
from rcl.conformance import check_durations, check_schema
from rcl.usage import durations

from .test_dual import Fixture
from .test_handling import SHORT
from .test_press import Station


class DurationTests(unittest.TestCase):
    def test_check_complete_view_and_exact_types(self):
        robot = MockRobot()
        tree = robot.observe()
        view = robot.durations()
        check_durations(tree, view)
        key = next(iter(view["calls"]))
        for path, value in (
            (("syntax",), "compact/other"), (("profile",), "arm/0.2"), (("snapshot",), "other"),
            (("tick_ms",), True), (("step_ms",), 1.0), (("calls",), {}), (("wait",), None),
            (("wait", "first_ms"), 2), (("wait", "signature"), "wait_ms(Nms)"),
            (("calls", key, "signature"), "other.move_mm(Nms)"),
            (("calls", key, "default_fits"), 1), (("calls", key, "last_ms"), -1),
            (("omitted", key), "fixed"), (("extra",), True),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                changed = deepcopy(view)
                dest = changed
                for k in path[:-1]:
                    dest = dest[k]
                dest[path[-1]] = value
                check_durations(tree, changed)
        with self.assertRaises(ValueError):
            check_durations(tree, view, window_ms=160)
        self.assertEqual(robot.observe(), tree)

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Install the schema extra")
    def test_structural_validation_and_oversize_intersection(self):
        for robot in (Adapter(Station()), Adapter(Fixture()), MockRobot()):
            for window in (None, 160, 9999):
                view = robot.durations(window_ms=window)
                check_schema(view, "durations")
                check_durations(robot.observe(), view, window_ms=window)
        for value in ("wait_ms(10ms)", "wait_ms(Nms)"):
            view["wait"]["signature"] = value
            with self.assertRaises(ValueError):
                check_schema(view, "durations")

    def test_cli_and_independent_capture(self):
        def run(module, *args, code=0):
            res = subprocess.run([sys.executable, "-m", module, *args], capture_output=True, text=True)
            self.assertEqual(res.returncode, code, res.stderr)
            return res.stdout

        flags = ["--window-ms", "160"]
        self.assertEqual(json.loads(run("rcl", "durations", *flags))["step_ms"], 160)
        bad = run("rcl", "durations", "--window-ms", "0", code=2)
        self.assertEqual(json.loads(bad)["error"]["code"], "TIME_GRID")
        run("rcl", "catalog", *flags, code=2)
        run("rcl", "durations", "ignored.rcl", code=2)
        with tempfile.TemporaryDirectory() as tmp:
            tree, output = Path(tmp) / "tree", Path(tmp) / "view"
            tree.write_text(run("rcl", "tree", "--json"), encoding="utf-8")
            cmd = ["rcl.conformance", tree]
            if importlib.util.find_spec("jsonschema"):
                cmd.append("--schema")
            run(*cmd, "--emit-durations", output, *flags)
            run(*cmd, "--durations", output, *flags)
            run(*cmd, "--durations", output, code=2)
            run(*cmd, "--emit-durations", output, code=2)
            run(*cmd, *flags, code=2)

    def test_unequal_clocks_and_unusable_default(self):
        tree = Adapter(Fixture()).observe()
        cap = next(n for n in tree["nodes"] if n["path"] == "left.gripper")["actions"]["curl"]
        cap.update(min_ms=131, max_ms=561, default_ms=400)
        baseline = deepcopy(tree)
        view = durations(tree, window_ms=60)
        self.assertEqual(tree, baseline)
        self.assertEqual((view["tick_ms"], view["step_ms"]), (40, 120))
        self.assertEqual(view["calls"]["left.gripper.curl_pct"], dict(
            signature="left.gripper.curl_pct(percent,Nms)", first_ms=240, last_ms=480,
            default_ms=400, default_fits=False))
        self.assertEqual(view["wait"], dict(signature="wait_ms(N)", first_ms=120, last_ms=9960))
        self.assertEqual(catalog(tree)["calls"]["left.gripper.curl_pct"]["ms"], 400)
        self.assertTrue(durations(tree)["calls"]["left.gripper.curl_pct"]["default_fits"])

    def test_duration_inside_the_call_and_a_separate_wait(self):
        tree = Adapter(BenchArm("counts")).observe()
        sig = durations(tree, window_ms=160)["calls"]["tool.move_mm"]["signature"]
        self.assertEqual(sig, "tool.move_mm(direction,distance,Nms)")
        motion = sig.replace("direction", "up").replace("distance", "30").replace("Nms", "640ms")
        program = compile_rcl(expand(motion + ".wait_ms(320)", tree))
        self.assertEqual(program["steps"][0]["do"][0]["ms"], 640)
        self.assertEqual(program["steps"][1], {"wait_ms": 320})
        with self.assertRaises(RCLError):
            expand(motion.replace("640ms", "640"), tree)

    def test_finite_horizon_and_legacy_device(self):
        tree = Adapter(Fixture()).observe()
        tree["scene"]["remaining_ms"] = 200
        view = durations(tree, window_ms=160)
        for entry in view["calls"].values():
            self.assertLessEqual(entry["last_ms"], 160)
        for remaining in (120, 0):
            tree["scene"]["remaining_ms"] = remaining
            view = durations(tree, window_ms=160)
            self.assertFalse(view["calls"])
            self.assertEqual(set(view["omitted"].values()), {"no_window"})
            self.assertIsNone(view["wait"])
        old = durations(MockRobot().observe())
        self.assertEqual(old["step_ms"], 1)
        self.assertTrue(old["calls"])

    def test_device_sequences_and_holds_keep_their_own_time(self):
        tree = Adapter(Station()).observe()
        tree["nodes"][1]["handling"] = dict(SHORT)
        menu = catalog(tree)
        view = durations(tree)
        self.assertEqual(set(view["calls"]) | set(view["omitted"]), set(menu["calls"]))
        self.assertFalse(view["calls"].keys() & view["omitted"].keys())
        for key in ("tool.approach", "tool.sweep", "tool.pick"):
            self.assertEqual(view["omitted"][key], "fixed")
        self.assertEqual(view["omitted"]["tool.press_ms"], "by_hold")
        self.assertEqual(view["calls"]["tool.gripper.clamp"]["signature"], "tool.gripper.clamp(Nms)")

    def test_reject_invalid_windows_and_exclude_unavailable_calls(self):
        tree = Adapter(Fixture()).observe()
        cap = next(n for n in tree["nodes"] if n["path"] == "right.tool")["actions"]["pose"]
        cap.update(enabled=False, reason="offline")
        for value in (True, False, 0, -1, 2.5, "40", 10001):
            with self.assertRaises(RCLError):
                durations(tree, window_ms=value)
        view = durations(tree, window_ms=9999)
        self.assertFalse(view["calls"])
        self.assertNotIn("right.tool.pose_mm", view["omitted"])
        self.assertIsNone(view["wait"])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Install MCP in the test environment")
    def test_mcp_time_view_is_read_only(self):
        from mcp import Client

        from rcl.mcp_server import server_for

        async def run():
            robot = Adapter(BenchArm("counts"))
            before = robot.observe()
            async with Client(server_for(robot)) as client:
                for args in ({}, {"window_ms": 160}):
                    result = await client.call_tool("rcl_durations", args)
                    self.assertFalse(result.is_error)
                    self.assertEqual(result.structured_content, durations(before, **args))
                for bad in (0, True, 2.5, 10001):
                    self.assertTrue((await client.call_tool("rcl_durations", {"window_ms": bad})).is_error)
                self.assertEqual(robot.observe(), before)
        asyncio.run(run())
