"""Later targets have their own world measurements, independent of reported goals."""

import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from examples.arm import BenchArm
from examples.stream import StreamingArm
from rcl import MockRobot, RCLError
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT
from rcl.conformance import check_schema
from rcl.receipt import verify_revision, verify_success

from .test_adapter import PRE, SOURCE
from .test_contract import ROOT, Draft202012Validator
from .test_navigation import Mobile
from .test_physics import ENABLED


class MovingPoint(BenchArm):
    descriptions = 0

    def describe(self):
        self.descriptions += 1
        tree = super().describe()
        tree["scene"]["objects"]["goal"]["position_m"] = self.point()
        return tree

    def point(self):
        return [0.4, self.tick / 1000, 0.3]

    def _target(self, action, position):
        if "ref" in action:
            return self.point()
        return super()._target(action, position)


class Parallel(BenchArm):
    def describe(self):
        tree = super().describe()
        reach = dict(tree["nodes"][1]["actions"]["reach"], locks=["other"])
        tree["nodes"].append(dict(path="other", role="tool", actions=dict(reach=reach), state={}))
        tree["scene"]["objects"]["second"] = dict(role="target", position_m=[0.42, 0.13, 0.37])
        return tree

    def execute(self, group):
        if "wait_ms" in group:
            return super().execute(group)
        objects = self.describe()["scene"]["objects"]
        ms = max(a["ms"] for a in group["do"])
        self.tick += ms // 10
        return Feedback(ms, tuple(objects[a["ref"]]["position_m"] for a in group["do"]))


class ReferenceLogTests(unittest.TestCase):
    def record(self, driver, source, syntax="rcl"):
        host = Adapter(driver)
        host.enable_reference_log()
        before = host.observe()
        r = host.run("first", before["snapshot"], source, syntax=syntax)
        self.assertEqual(r["status"], "succeeded", r.get("error"))
        after = host.observe()
        log = host.reference_log("first")

        def verify(record, receipt=r):
            return verify_success(before, source, receipt, after, request_id="first",
                                  syntax=syntax, reference_log=record)
        self.assertEqual(verify(log)["later_references"], [])
        if Draft202012Validator:
            check_schema(log, "reference-log")
        return host, before, r, after, log, verify

    def test_moving_point_and_exact_retry(self):
        for model in ("mm", "counts"):
            driver = MovingPoint(model)
            host, a, r, b, log, verify = self.record(driver, SOURCE)
            self.assertEqual(log["groups"], [dict(step=1, tick=40, positions_m={"goal": [0.4, 0.04, 0.3]})])
            expected = [{"step": 1, "ref": "goal"}]
            self.assertEqual(verify(log)["sampled_references"], expected)
            self.assertEqual(verify(None)["later_references"], expected)
            changed = deepcopy(r)
            changed["reports"][1].update(actual=[0.4, 0.05, 0.3], goal=[0.4, 0.05, 0.3], error=0.)
            self.assertEqual(verify(None, changed)["later_references"], expected)
            with self.assertRaises(RCLError):
                verify(log, changed)
            for tree in (a, b):
                stale = deepcopy(log)
                stale["groups"][0]["positions_m"]["goal"] = tree["scene"]["objects"]["goal"]["position_m"]
                with self.assertRaises(RCLError):
                    verify(stale)
            plain = MovingPoint(model)
            other = Adapter(plain)
            plain_r = other.run("first", other.observe()["snapshot"], SOURCE)
            other.observe()
            self.assertEqual(plain_r["reports"], r["reports"])
            self.assertEqual(driver.descriptions, plain.descriptions)
            host.enable_reference_log()
            self.assertEqual(host.run("first", a["snapshot"], SOURCE), r)
            host.run("first", b["snapshot"], SOURCE)
            self.assertEqual(driver.tick, 170)
            pristine = deepcopy(log)
            log["groups"].clear()
            self.assertEqual(host.reference_log("first"), pristine)
            other.enable_reference_log()
            with self.assertRaises(RCLError):
                other.reference_log("first")

    def test_no_clock_or_no_later_use(self):
        with self.assertRaises(RCLError):
            MockRobot().enable_reference_log()
        for program in (PRE+".tool.reach(goal,800ms)", PRE+".wait(100ms)"):
            host, _, _, _, log, verify = self.record(BenchArm(), program)
            self.assertEqual(log["groups"], [])
            self.assertEqual(verify(log)["sampled_references"], [])
            with self.assertRaises(RCLError):
                verify(dict(log, groups=[dict(step=0, tick=0, positions_m={})]))
            with self.assertRaises(RCLError):
                host.reference_log("absent")

    def test_missing_duplicate_mismatched_and_nonfinite_samples(self):
        _, _, receipt, _, log, verify = self.record(BenchArm(), SOURCE)
        row, = log["groups"]
        for field in ("before", "after", "profile", "robot", "request_id", "tick_ms", "unknown"):
            with self.subTest(field=field), self.assertRaises(RCLError):
                verify(dict(log, **{field: "different"}))
        for rows in ([], [row, row], [dict(row, tick=41)], [dict(row, tick=40.)], [dict(row, step=True)],
                     [dict(row, extra=0)], [dict(row, positions_m={})], [None]):
            with self.subTest(rows=rows), self.assertRaises(RCLError):
                verify(dict(log, groups=rows))
        for point in ([0.4, 0.05], [True, 0.05, 0.3], [float("nan")]*3, [float("inf")]*3, None):
            with self.assertRaises(RCLError):
                verify(dict(log, groups=[dict(row, positions_m=dict(goal=point))]))
        outside = [8., 8., 8.]
        row["positions_m"]["goal"] = outside
        receipt["reports"][1].update(actual=outside, goal=outside, error=0.)
        with self.assertRaises(RCLError) as caught:
            verify(log, receipt)
        self.assertEqual(caught.exception.detail["code"], "LIMIT")

    def test_parallel_members_share_a_tick_and_wait_uses_the_longer_duration(self):
        program = PRE+".wait(200ms).parallel(tool.reach(goal,400ms),other.reach(second,800ms))" \
                      ".wait(100ms).tool.reach(goal,500ms)"
        _, _, _, _, log, verify = self.record(Parallel(), program)
        left, right = log["groups"]
        self.assertEqual([(r["step"], r["tick"]) for r in (left, right)], [(1, 20), (3, 110)])
        self.assertEqual(len(verify(log)["sampled_references"]), 3)
        for rows in ([right, left], [left], [dict(left, positions_m=right["positions_m"]), right],
                     [left, dict(right, positions_m=left["positions_m"])]):
            with self.assertRaises(RCLError):
                verify(dict(log, groups=rows))

    def test_mobile_goal_uses_xy_from_the_three_dimensional_observation(self):
        driver = Mobile()
        driver.tick = 4
        _, _, _, _, log, verify = self.record(driver, "body.go(dock,200ms).body.go(dock,300ms)", COMPACT)
        row, = log["groups"]
        self.assertEqual(row, dict(step=1, tick=14, positions_m=dict(dock=[2., -1., 2.4])))
        row["positions_m"]["dock"][2] += 0.5
        self.assertEqual(len(verify(log)["sampled_references"]), 1)
        row["positions_m"]["dock"][1] += 0.1
        with self.assertRaises(RCLError):
            verify(log)

    def test_only_consumed_references_survive_supersession(self):
        host = Adapter(StreamingArm(on_tick=lambda dev: host.revise(2) if dev.tick == 51 else None))
        host.revise(1)
        host.enable_reference_log()
        before = host.observe()
        source = "wait_ms(100).tool.reach(goal,300ms).tool.move_mm(up,40,400ms).tool.reach(goal,200ms)"
        r = host.run("cut", before["snapshot"], source, syntax=COMPACT)
        after, log = host.observe(), host.reference_log("cut")
        args = dict(syntax=COMPACT, request_id="cut", reference_log=log)
        checked = verify_revision(before, source, r, after, **args)
        self.assertEqual((checked["completed_groups"], checked["interrupted_ms"]), (2, 110))
        self.assertEqual(checked["sampled_references"], [dict(step=1, ref="goal")])
        log["groups"].append(dict(log["groups"][0], step=3, tick=80))
        with self.assertRaises(RCLError):
            verify_revision(before, source, r, after, **args)

    def test_no_sample_if_the_second_group_is_stopped_at_admission(self):
        class ChangeDuringPreflight(MovingPoint):
            def preflight(self, program):
                super().preflight(program)
                if self.tick and len(program["steps"]) == 1:
                    host.revise(2)

        host = Adapter(ChangeDuringPreflight())
        host.enable_reference_log()
        host.revise(1)
        a = host.observe()
        receipt = host.run("boundary", a["snapshot"], SOURCE)
        log = host.reference_log("boundary")
        self.assertEqual(log["groups"], [])
        status = verify_revision(a, SOURCE, receipt, host.observe(), request_id="boundary", reference_log=log)
        self.assertEqual((status["completed_groups"], status["interrupted_ms"]), (1, 0))
        self.assertEqual(status["sampled_references"], [])

    def test_offline_cli_checks_recorded_points(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)/"record"
            source = ROOT/"examples/arm.rcl"
            subprocess.run([sys.executable, "-m", "examples.arm", "run", source, "--with-references",
                            "--record", target], capture_output=True, check=True)
            file = target/"references.json"
            cmd = [sys.executable, "-m", "rcl.conformance", target/"before.json", source,
                   "--receipt", target/"receipt.json", "--after", target/"after.json",
                   "--request-id", "example", "--reference-log", file]
            result = subprocess.run(cmd, capture_output=True, check=True, text=True)
            self.assertIn("checked 1 later reference", result.stdout)
            data = file.read_text()
            for raw in ["null", "[]", data.replace('"tick": 40', '"tick": 39'),
                        data.replace('"step": 1', '"step": 2,"step": 1')]:
                file.write_text(raw)
                self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)

    @unittest.skipUnless(ENABLED, "Requires the optional HumanoidBench setup")
    def test_humanoid_measured_goal_and_reset(self):
        from rcl.sim import Humanoid

        for robot in ("h1hand", "h1"):
            with Humanoid("reach", robot, seed=106, compensate=True) as host:
                host.enable_reference_log()
                before = host.observe()
                code = "wait_ms(200).left.hand.reach(goal,9800ms)"
                receipt = host.run("arm", before["snapshot"], code, syntax=COMPACT)
                log = host.reference_log("arm")
                self.assertEqual(log["groups"][0]["tick"], 10)
                check = verify_success(before, code, receipt, host.observe(), request_id="arm",
                                       syntax=COMPACT, reference_log=log)
                self.assertEqual(check["sampled_references"], [dict(step=1, ref="goal")])
                host.reset(106)
                with self.assertRaises(RCLError):
                    host.reference_log("arm")
