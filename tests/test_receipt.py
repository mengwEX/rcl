"""A client can keep a reported effect without accepting a false completion."""

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from examples.arm import BenchArm
from integrations.rua.plan import execute
from rcl import MockRobot, RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.transfer import dispatch

from .test_adapter import SOURCE


class ReceiptTests(unittest.TestCase):
    def record(self, source=SOURCE, syntax="rcl", model="mm"):
        arm = Adapter(BenchArm(model))
        before = arm.observe()
        receipt = arm.run("issued-1", before["snapshot"], source, syntax=syntax)
        self.assertEqual(receipt["status"], "succeeded")
        return before, receipt, arm.observe()

    def test_single_call_checks_link_clock_and_measurements_without_another_movement(self):
        for fault in ("id", "before", "after", "token", "elapsed", "tick", "robot", "missing",
                      "value", "tolerance", "error", "extra", "malformed", None):
            with self.subTest(fault=fault):
                host = Adapter(BenchArm())
                first = host.observe()
                operations = []

                def transport(name, args):
                    operations.append(name)
                    value = getattr(host, name)(**args)
                    if name == "run":
                        report = value["reports"][0]
                        if fault == "id":
                            value["request_id"] = "other"
                        if fault in ("before", "after"):
                            value[fault] = "mismatch"
                        if fault == "elapsed":
                            value["elapsed_ms"] += 10
                        if fault == "missing":
                            value["reports"].clear()
                        if fault == "malformed":
                            return None
                        if fault == "value":
                            report["actual"] = 0
                        if fault == "tolerance":
                            report["tolerance"] += .1
                        if fault == "error":
                            report["error"] = True
                        if fault == "extra":
                            value["reports"].append(report)
                    if name == "observe":
                        if fault == "tick":
                            value["scene"]["tick"] += 1
                        if fault == "token":
                            value["snapshot"] = "unrelated"
                        if fault == "robot":
                            value["robot"] = "different"
                    return value

                result = execute(dispatch("tool.gripper.curl_pct(60)", first, 1, "issued"), transport)
                self.assertEqual(operations, ["check", "run", "observe"])
                self.assertEqual(result["status"], "failed" if fault else "succeeded")
                self.assertIn("receipt", result["legs"][0])
                self.assertIn("after", result["legs"][0])
                if fault:
                    self.assertIn(result["error"]["code"], ("STALE", "RECEIPT"))

    def test_portable_success_and_wrong_request_or_source(self):
        from rcl.receipt import verify_success
        for model in ("mm", "counts"):
            a, r, b = self.record(model=model)
            original = deepcopy([a, r, b])
            v = verify_success(a, SOURCE, r, b, request_id="issued-1")
            self.assertEqual((v["elapsed_ms"], v["reports"]), (1700, 3))
            self.assertEqual(v["later_references"], [{"step": 1, "ref": "goal"}])
            self.assertEqual(original, [a, r, b])
            with self.assertRaises(RCLError):
                verify_success(a, SOURCE, r, b, request_id="other")
            with self.assertRaises(RCLError):
                verify_success(a, SOURCE.replace("60%", "55%"), r, b, request_id="issued-1")
            for status in ("failed", "interrupted", "rejected"):
                with self.assertRaises(RCLError):
                    verify_success(a, SOURCE, dict(r, status=status), b, request_id="issued-1")

    def test_missing_or_excess_wait_time_and_zero_reports(self):
        from rcl.receipt import verify_success
        source = "wait_ms(200)"
        a, r, b = self.record(source, COMPACT)
        self.assertEqual(verify_success(a, source, r, b, request_id="issued-1", syntax=COMPACT)["reports"], 0)
        for elapsed in (0, 199, 201, True, 200.0):
            with self.assertRaises(RCLError):
                verify_success(a, source, dict(r, elapsed_ms=elapsed), b, request_id="issued-1", syntax=COMPACT)
        with self.assertRaises(RCLError):
            verify_success(a, source, r, b, request_id="issued-1", syntax="unregistered")

    def test_parallel_reports_are_all_required_in_source_order(self):
        from rcl.receipt import verify_success
        host = MockRobot()
        before = host.observe()
        source = ('rcl("humanoid/0.1").parallel(left.hand.move(up,1cm,body,400ms),'
                  'right.hand.move(up,2cm,body,400ms))')
        r = host.run("both", before["snapshot"], source)
        self.assertEqual(r["status"], "succeeded")
        after = host.observe()
        self.assertEqual(verify_success(before, source, r, after, request_id="both")["reports"], 2)
        for reports in (r["reports"][:1], r["reports"][::-1], r["reports"][:1]*2):
            with self.assertRaises(RCLError):
                verify_success(before, source, dict(r, reports=reports), after, request_id="both")

    def test_later_ref_is_bound_at_that_group_but_first_ref_uses_the_initial_sample(self):
        from rcl.receipt import verify_success
        for source in (SOURCE, 'rcl("arm/0.2").tool.reach(goal,800ms)'):
            a, r, b = self.record(source)
            target = next(t for t in r["reports"] if t["action"]["op"] == "reach")
            for name in ("actual", "goal"):
                target[name] = [0.39, 0.11, 0.29]
            target["error"] = 0
            if source == SOURCE:
                self.assertTrue(verify_success(a, source, r, b, request_id="issued-1")["later_references"])
            else:
                with self.assertRaises(RCLError):
                    verify_success(a, source, r, b, request_id="issued-1")

    def test_offline_command_needs_all_inputs_and_never_runs_a_driver(self):
        a, r, b = self.record()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, obj in zip(("start", "receipt", "end"), (a, r, b)):
                (root/name).write_text(json.dumps(obj))
            (root/"arm").write_text(SOURCE)
            cmd = [sys.executable, "-m", "rcl.conformance", root/"start", root/"arm",
                   "--receipt", root/"receipt", "--after", root/"end", "--request-id", "issued-1"]
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("3 reports", out.stdout)
            for bad in (cmd[:-2], cmd+["examples/arm.rcl"], cmd[:-1]+["wrong"]):
                self.assertEqual(subprocess.run(bad, capture_output=True).returncode, 2)
            r["reports"].pop()
            (root/"receipt").write_text(json.dumps(r))
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 2)
            self.assertIn("RECEIPT", out.stderr)

    def test_example_keeps_all_three_observations_in_one_session(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)/"recording"
            path = Path(__file__).resolve().parents[1] / "examples" / "arm.rclc"
            cmd = [sys.executable, "-m", "examples.arm", "run", path,
                   "--model", "counts", "--syntax", COMPACT, "--record", target]
            out = subprocess.run(cmd, capture_output=True, text=True, check=True)
            saved = target/"receipt.json"
            self.assertEqual(json.loads(saved.read_text()), json.loads(out.stdout))
            self.assertEqual({p.name for p in target.iterdir()}, {"before.json", "after.json", "receipt.json"})
            review = [sys.executable, "-m", "rcl.conformance", target/"before.json", path,
                      "--syntax", COMPACT, "--receipt", saved, "--after", target/"after.json",
                      "--request-id", "example"]
            subprocess.run(review, capture_output=True, check=True)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(json.loads(saved.read_text()), json.loads(out.stdout))
