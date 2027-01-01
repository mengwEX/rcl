"""Optional, real MuJoCo regressions. Set up with bash scripts/setup-sim.sh."""

import asyncio
import ctypes.util
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from .test_contract import ROOT, Draft202012Validator, blocks

CHECKOUT = Path(os.environ.get("RCL_HB_PATH", ROOT / ".external/humanoid-bench"))
ENABLED = (CHECKOUT / "humanoid_bench/env.py").is_file() and all(
    importlib.util.find_spec(name) for name in ("gymnasium", "mujoco", "numpy", "torch")
)
PRE = 'rcl("humanoid/0.2")'
SCRIPTS = ROOT / "examples/sim"


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh for the MuJoCo tests")
class PhysicsTests(unittest.TestCase):
    def start(self, *args, **kwargs):
        from rcl.sim import Humanoid

        robot = Humanoid(*args, **kwargs)
        self.addCleanup(robot.close)
        return robot

    def test_timeline_on_three_humanoids(self):
        from contextlib import closing

        from rcl import RCLError, compile_rcl, timeline
        from rcl.compact import COMPACT, expand
        from rcl.receipt import verify_success
        from rcl.sim import Humanoid

        timing = "1 2 wait_ms(320) 1"
        rows = ("body.stand(2000ms)\nleft.hand.move_mm(up,100)\n"
                "right.hand.move_mm(up,100)\nleft.hand.index.curl_pct(70)")
        for robot, elapsed in (("h1", None), ("h1hand", 3920), ("g1", 5120)):
            with self.subTest(robot=robot), closing(Humanoid("stand", robot)) as h:
                tree = h.observe()
                if elapsed is None:
                    with self.assertRaises(RCLError):
                        timeline.bind(timing, rows, tree)
                    self.assertEqual(h.observe(), tree)
                    continue
                program = timeline.bind(timing, rows, tree)
                timeline.check(timing, compile_rcl(expand(program, tree)))
                self.assertEqual(h.observe(), tree)
                self.assertEqual(h.check(tree["snapshot"], program, syntax=COMPACT)["planned_ms"], elapsed)
                result = h.run("gesture", tree["snapshot"], program, syntax=COMPACT)
                self.assertEqual(result["status"], "succeeded")
                verified = verify_success(tree, program, result, h.observe(), request_id="gesture", syntax=COMPACT)
                self.assertEqual((verified["reports"], verified["elapsed_ms"]), (4, elapsed))

    def test_group_plan_observes_between_actions_on_two_humanoids(self):
        from contextlib import closing

        from rcl.compact import COMPACT, group_plan
        from rcl.receipt import verify_success
        from rcl.sim import Humanoid

        proposal = ("body.stand(2000ms).parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))\n"
                    "wait_ms(320)\nleft.hand.index.curl_pct(70)")
        for robot in ("h1hand", "g1"):
            with self.subTest(robot=robot), closing(Humanoid("stand", robot)) as h:
                first = h.observe()
                plan = group_plan(proposal, first)
                expected = h.check(first["snapshot"], plan.canonical)["planned_ms"]
                self.assertEqual(len(plan.groups), 4)
                elapsed = 0
                for i, group in enumerate(plan.groups):
                    request = f"part-{i}"
                    before = h.observe()
                    self.assertEqual(before["snapshot"] == first["snapshot"], i == 0)
                    result = h.run(request, before["snapshot"], group, syntax=COMPACT)
                    reading = verify_success(before, group, result, h.observe(), request_id=request, syntax=COMPACT)
                    elapsed += reading["elapsed_ms"]
                    self.assertEqual(reading["reports"], (1, 2, 0, 1)[i])
                self.assertEqual(elapsed, expected)

    def test_stand_and_relative_measurements(self):
        h = self.start("stand")
        source = blocks("README.md", "rcl")[0]
        obs = h.observe()
        self.assertEqual(h.check(obs["snapshot"], source), {"status": "valid", "planned_ms": 4800})
        self.assertEqual(obs, h.observe())
        receipt = h.run("batch1", obs["snapshot"], source)
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(len(receipt["reports"]), 4)
        self.assertEqual(receipt["elapsed_ms"], 4800)
        self.assertIsNone(receipt["episode"]["passed"])
        self.assertEqual(h.observe()["scene"]["tick"], 240)
        self.assertEqual(h.run("batch1", obs["snapshot"], source), receipt)
        self.assertEqual(h.run("new", obs["snapshot"], source)["error"]["code"], "STALE")
        self.assertEqual(h.check(receipt["after"], PRE + ".wait(30ms)")["error"]["code"], "TIME_GRID")
        self.assertEqual(h.episode.ticks, 240)
        self.assertEqual(h.observe()["snapshot"], receipt["after"])
        self.assertGreaterEqual(receipt["reports"][0]["actual"], 200)
        for report in receipt["reports"][1:]:
            self.assertLessEqual(report["error"], report["tolerance"])

    def test_compact_review_and_finger_timing(self):
        from rcl.compact import COMPACT
        from rcl.sim import Humanoid

        source = "body.stand(2000ms)\nleft.hand.move_mm(up,65)\nleft.hand.index.curl_pct(35)"
        for robot, time in (("h1hand", 3600), ("g1", 4800), ("h1", None)):
            with self.subTest(robot=robot), Humanoid("stand", robot, seed=1201) as h:
                tree = h.observe()
                snap = tree["snapshot"]
                result = h.compare(snap, source, source.replace("index", "middle"), syntax=COMPACT)
                check = h.check(snap, source, syntax=COMPACT, preview=True)
                self.assertEqual(tree, h.observe())
                reply = h.run("once", snap, source, syntax=COMPACT)
                if time is None:
                    for item in (result, check, reply):
                        self.assertEqual(item["error"]["code"], "NO_TARGET")
                    self.assertEqual(tree, h.observe())
                    continue
                self.assertEqual(result["difference"]["step"], 2)
                self.assertEqual(check["preview"][-1]["duration_ms"], time - 2800)
                self.assertEqual(check["planned_ms"], time)
                self.assertEqual(reply["elapsed_ms"], time)
                self.assertEqual(reply["status"], "succeeded")

    def test_transfer_programs_and_global_isolation(self):
        from rcl.sim import Humanoid

        for robot in ("h1hand", "g1", "h1"):
            with self.subTest(robot=robot), Humanoid("stand", robot, seed=500) as h:
                from humanoid_bench.envs import basic_locomotion_envs as locomotion

                self.assertEqual(locomotion._STAND_HEIGHT, 1.28 if robot == "g1" else 1.65)
                if robot == "g1":
                    with self.assertRaisesRegex(RuntimeError, "Isolate"):
                        Humanoid("stand", "h1")
                    source = (SCRIPTS / "gesture.rcl").read_text()
                    self.assertEqual(h.check(h.observe()["snapshot"], source)["error"]["code"], "LIMIT")
                for name, reports in [("portable", 11), ("fingers", 13)]:
                    h.reset(500)
                    before = h.observe()
                    source = (SCRIPTS / f"{name}.rcl").read_text()
                    result = h.run(name, before["snapshot"], source)
                    if robot == "h1" and name == "fingers":
                        self.assertEqual(result["error"]["code"], "NO_TARGET")
                        self.assertEqual(result["elapsed_ms"], 0)
                        self.assertEqual(before, h.observe())
                    else:
                        self.assertEqual(result["status"], "succeeded")
                        self.assertEqual(len(result["reports"]), reports)
                        self.assertTrue(all(r["status"] == "succeeded" for r in result["reports"]))
        self.assertEqual(locomotion._STAND_HEIGHT, 1.65)
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            Humanoid("reach", "g1")

    def test_reach_goal_and_terminal_echo(self):
        h = self.start("reach", seed=106, compensate=True)
        first = h.observe()
        source = blocks("README.md", "rcl")[1]
        a = h.run("1", first["snapshot"], source)
        self.assertEqual(a["reports"][0]["goal"], first["scene"]["objects"]["goal"]["position_m"])
        b = h.run("2", a["after"], source)
        self.assertTrue(b["episode"]["truncated"])
        self.assertTrue(b["episode"]["passed"])
        self.assertEqual(b["episode"]["ticks"], 1000)
        self.assertEqual(h.scene()["remaining_ms"], 0)
        self.assertEqual(h.run("2", a["after"], source), b)
        self.assertEqual(h.run("3", b["after"], source)["error"]["code"], "EPISODE_ENDED")
        h.reset(106)
        self.assertEqual(first["scene"], h.scene())
        self.assertNotEqual(h.observe()["snapshot"], first["snapshot"])

    def test_reference_grid_bounds_and_path_limits(self):
        h = self.start("push", seed=805)
        obs = h.observe()
        for index, (suffix, expected) in enumerate([
            (".wait(20ms).left.hand.reach(missing,200ms)", "NO_REFERENCE"),
            (".left.hand.path(world,via(0m,0m,1m,110ms),to(1m,0m,1m,110ms))", "TIME_GRID"),
            (".left.hand.path(world,via(0m,0m,1m,80ms),to(1m,0m,1m,120ms))", "LIMIT"),
            (".left.hand.reach(3m,0m,1m,world,200ms)", "LIMIT"),
            (".right.hand.reach(goal,200ms)", "UNSUPPORTED"),
            (".left.hand.move(up,1m,body,400ms)", "UNREACHABLE"),
        ]):
            with self.subTest(suffix=suffix):
                result = h.run(str(index), obs["snapshot"], PRE + suffix)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["error"]["code"], expected)
                self.assertEqual(obs, h.observe())
        a = h.run("good", obs["snapshot"], PRE + ".wait(40ms)")
        self.assertEqual(h.check(a["after"], PRE + ".wait(10000ms)")["error"]["code"], "BUDGET")
        self.assertEqual(h.episode.ticks, 2)

    def test_path_stops_without_starting_tail(self):
        h = self.start("push", seed=805)
        source = PRE + (".left.hand.path(world,via(2m,1m,1m,100ms),"
                        "to(1m,0m,1m,400ms)).wait(100ms)")
        result = h.run("far", h.observe()["snapshot"], source)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "PATH_DEVIATION")
        self.assertEqual(result["error"]["point"], 0)
        self.assertEqual(result["elapsed_ms"], 100)
        self.assertEqual(len(result["reports"][0]["measurements"]), 1)
        self.assertIsNone(result["episode"]["passed"])

    def test_recorded_operator_failure_recovery(self):
        from benchmarks.replay import from_mcp, replay

        record = from_mcp(ROOT / "results/manual/push-805.jsonl")
        self.assertEqual([b["result"]["status"] for b in record["batches"]],
                         ["succeeded", "failed", "failed", "interrupted"])
        stats = replay(record)
        self.assertEqual(stats["elapsed_ms"], 4880)
        self.assertTrue(stats["passed"])
        self.assertFalse(stats["started_in_goal"])
        self.assertGreater(stats["hand_contact_ticks"], 0)
        self.assertLess(stats["final_m"], 0.05)

    @unittest.skipUnless(importlib.util.find_spec("rosbags"), "Optional dependency: rosbags")
    def test_rosbag_and_archive(self):
        from benchmarks.replay import lookup, replay, verify_bag

        record = lookup(ROOT / "results/holdout", ("h1hand", "push", "recover", 102))
        self.assertEqual(sum(verify_bag(ROOT / "results/ros/push-102", record).values()), 1150)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "replay"
            stats = replay(record, path)
            self.assertEqual(verify_bag(path, record)["joint_states"], stats["ticks"])

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_tree_schema_and_versions(self):
        from rcl.sim import Humanoid

        schema = Draft202012Validator(json.loads((ROOT / "schemas/tree.schema.json").read_text()))
        for robot, task in (("h1hand", "stand"), ("g1", "stand"), ("h1", "push")):
            with Humanoid(task, robot) as h:
                tree = h.observe()
                schema.validate(tree)
                self.assertFalse(schema.is_valid(dict(tree, profile="humanoid/0.1")))
                del tree["scene"]
                self.assertFalse(schema.is_valid(tree))
        with Humanoid("reach", "h1", profile="humanoid/0.1") as h:
            schema.validate(h.observe())
            self.assertNotIn("scene", h.observe())
            self.assertIn("goal", h.scene()["objects"])

    def test_persistent_jsonl(self):
        from rcl.sim.__main__ import serve

        h = self.start("stand", "h1")
        obs = h.observe()
        req = dict(method="run", request_id="sample", snapshot=obs["snapshot"],
                   source=PRE + ".body.stand(1000ms)")
        data = ["{", "null", '{"method":"invalid"}', json.dumps(req), json.dumps(req),
                '{"method":"scene"}']
        out = io.StringIO()
        serve(h, io.StringIO("\n".join(data)), out)
        rows = list(map(json.loads, out.getvalue().splitlines()))
        self.assertTrue(all(row["error"]["code"] == "INPUT" for row in rows[:3]))
        self.assertEqual(rows[3], rows[4])
        self.assertEqual(rows[5]["tick"], 50)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional dependency: mcp")
    def test_mcp_stdio_roundtrip(self):
        from benchmarks.replay import from_mcp, replay

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log" / "record.jsonl"
            process = subprocess.run(
                [sys.executable, "-m", "examples.mcp_operator", "--task", "stand",
                 "--robot", "h1", "--log", str(path)], cwd=ROOT, capture_output=True,
                input=PRE + ".wait(35ms)\n" + PRE + ".body.stand(1000ms)\n",
                text=True, timeout=90,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(rows[1]["result"]["error"]["code"], "TIME_GRID")
            self.assertEqual(rows[0]["result"], rows[2]["result"])
            self.assertEqual(rows[-2]["tool"], "rcl_run")
            self.assertEqual(replay(from_mcp(path))["ticks"], 50)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional dependency: mcp")
    def test_compact_file_is_one_mcp_batch(self):
        from benchmarks.replay import from_mcp, replay

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.jsonl"
            program = Path(folder) / "gesture.rclc"
            raw = (ROOT / "examples/sim/gesture.rclc").read_text().replace("\n", "\r\n")
            program.write_bytes(raw.encode())
            process = subprocess.run(
                [sys.executable, "-m", "examples.mcp_operator", "--task", "stand",
                 "--program", str(program), "--syntax", "compact/0.4", "--preview", "--log", str(path)],
                cwd=ROOT, capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([row["tool"] for row in rows],
                             ["rcl_observe", "rcl_catalog", "rcl_check", "rcl_run", "rcl_observe"])
            self.assertEqual(rows[2]["result"]["planned_ms"], 3600)
            self.assertIn("preview", rows[2]["result"])
            record = from_mcp(path)
            self.assertEqual(record["batches"][0]["source"], raw)
            self.assertEqual(record["batches"][0]["syntax"], "compact/0.4")
            self.assertEqual(replay(record)["ticks"], 180)

    @unittest.skipUnless(importlib.util.find_spec("mcp") and ctypes.util.find_library("EGL")
                         and (ROOT / ".venv/bin/python").is_file(), "Run setup-sim.sh with EGL and MCP")
    def test_camera_freshness_and_operator_gate_over_stdio(self):
        from mcp import Client, MCPError

        from benchmarks.replay import from_mcp, replay
        from examples.vision import operate, params, read_image
        from integrations.rua.operator import Generation

        source = (SCRIPTS / "gesture.rclc").read_text()
        ref = source+"// hidden marker for the trusted reference"
        seen = []

        class Stub:
            def __init__(self, raw=source):
                self.raw = raw

            def generate(self, messages):
                content = messages[1]["content"]
                seen.append((content[0]["image"].size, str(messages)))
                return Generation(self.raw, 100, 25, 0.1)

        async def trial(path):
            async with Client(params("h1hand", "stand", 805)) as client:
                async def observe():
                    return (await client.call_tool("rcl_observe", {})).structured_content

                initial = await observe()
                dry = await operate(client, Stub(), "Test gesture", reference=ref)
                self.assertEqual(dry["status"], "valid")
                bad = await operate(client, Stub("parallel(left.hand.move_mm(up,30))"), "Test gesture",
                                    reference=ref, execute=True)
                self.assertEqual(bad["check"]["diagnostic"]["rule"], "PARALLEL_WIDTH")
                other = await operate(client, Stub(source.replace("index", "middle")), "Test gesture",
                                      reference=ref, execute=True)
                self.assertEqual(other["status"], "different")
                for blocked in (dry, bad, other):
                    self.assertFalse(blocked["dispatched"])
                self.assertEqual(initial, await observe())
                done = await operate(client, Stub(), "Test gesture", execute=True, reference=ref,
                                     frames=path.parent/"frames", log=path)
                self.assertEqual(done["status"], "succeeded")
                self.assertEqual(dry["rgb_sha256"], done["rgb_sha256"])
                self.assertNotEqual(done["rgb_sha256"], done["after_rgb_sha256"])
                with self.assertRaisesRegex(MCPError, "STALE"):
                    await read_image(client, initial["snapshot"])
                self.assertEqual((await observe())["scene"]["tick"], 180)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"operator.jsonl"
            asyncio.run(asyncio.wait_for(trial(path), timeout=90))
            self.assertEqual(len(seen), 4)
            for size, prompt in seen:
                self.assertEqual(size, (480, 480))
                self.assertIn("Test gesture", prompt)
                self.assertNotIn("hidden marker", prompt)
            self.assertEqual(replay(from_mcp(path))["ticks"], 180)

    @unittest.skipUnless(importlib.util.find_spec("mcp") and ctypes.util.find_library("EGL")
                         and (ROOT / ".venv/bin/python").is_file(), "Run setup-sim.sh with EGL and MCP")
    def test_retry_is_bounded_and_cannot_dispatch_two_programs(self):
        from unittest.mock import Mock

        from mcp import Client
        from PIL import Image

        from benchmarks.replay import from_mcp, replay
        from examples.vision import operate, params
        from integrations.rua.operator import Generation

        reference = "left.hand.reach(goal,2000ms)"
        wrong = Generation("left.hand.move_mm(up,39)", 10, 5, 0.1)
        invalid = Generation("left.hand.reach(missing,2000ms)", 11, 8, 0.1)
        valid = Generation(reference, 13, 9, 0.1)

        async def trial(path):
            async with Client(params("h1hand", "reach", 106, compensate=True)) as client:
                async def attempt(outputs, log=None):
                    model = Mock()
                    model.generate.side_effect = outputs
                    result = await operate(client, model, "Reach the target", execute=True, reference=reference,
                                           retry_examples=True, log=log, compensate=True,
                                           frames=log.parent/"reach" if log else None)
                    self.assertEqual(model.generate.call_count, len(outputs))
                    if len(outputs) == 2:
                        second = model.generate.call_args_list[1].args[0]
                        self.assertNotIn("missing", str(second))
                        self.assertNotIn(reference, str(second))
                        self.assertIn("left.hand.reach(goal,800ms)", str(second))
                    return result

                self.assertEqual((await attempt([wrong]))["status"], "different")
                self.assertEqual((await attempt([invalid, invalid]))["status"], "rejected")
                self.assertEqual((await client.call_tool("rcl_observe", {})).structured_content["scene"]["tick"], 0)
                result = await attempt([invalid, valid], path)
                self.assertEqual((result["input_tokens"], result["output_tokens"]), (24, 17))
                self.assertTrue(result["dispatched"])
                self.assertEqual(len(result["attempts"]), 2)
                self.assertEqual(result["source"], reference)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"attempts.jsonl"
            asyncio.run(asyncio.wait_for(trial(path), timeout=90))
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([r["tool"] for r in rows].count("rcl_run"), 1)
            # By tick 100 the hand has travelled nearly 3 m. The old fixed
            # camera saw only the pale floor, with the black H1 out of frame.
            with Image.open(path.parent/"reach/after.png") as rgb:
                ink = sum(rgb.convert("L").histogram()[:96])
                self.assertGreater(ink, 1000)
                self.assertLess(ink, 50000)
            record = from_mcp(path)
            self.assertEqual(len(record["batches"]), 1)
            self.assertEqual(replay(record)["ticks"], 100)
            next(r for r in rows if r["tool"] == "rcl_run")["args"]["source"] = invalid.raw
            path.write_text("".join(json.dumps(r)+"\n" for r in rows))
            with self.assertRaisesRegex(ValueError, "model output"):
                from_mcp(path)
