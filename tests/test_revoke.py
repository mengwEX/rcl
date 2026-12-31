"""An explicit control withdrawal survives later model replies and cached commands."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from examples.arm import BenchArm
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_schema

from .test_adapter import PRE, SOURCE, UP
from .test_contract import ROOT, Draft202012Validator

COMPACT_PROGRAM = (ROOT/"examples/arm.rclc").read_text()


class RevokeTests(unittest.TestCase):
    def setUp(self):
        self.arm = BenchArm()
        self.host = Adapter(self.arm)
        self.start = self.host.observe()
        self.token = self.start["snapshot"]

    def assert_revoked(self, result):
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["error"]["code"], "CONTROL_REVOKED")
        self.assertEqual(result["reports"], [])
        self.assertEqual(result["elapsed_ms"], 0)
        if Draft202012Validator:
            check_schema(result, "receipt")

    def test_withdraw_after_preview_preserves_observation_and_refuses_all_fresh_requests(self):
        host = self.host
        self.assertFalse(host.revoked)
        self.assertEqual(host.check(self.token, SOURCE, preview=True)["status"], "valid")
        host.revoke()
        host.revoke()
        self.assertTrue(host.revoked)
        self.assertEqual(host.observe(), self.start)
        self.assertEqual(host.compare(self.token, SOURCE, SOURCE)["error"]["code"], "CONTROL_REVOKED")
        self.assertEqual(host.check(self.token, SOURCE, preview=True)["error"]["code"], "CONTROL_REVOKED")
        for key, source, syntax in (("a", SOURCE, "rcl"), ("b", COMPACT_PROGRAM, COMPACT),
                                    ("c", "wait_ms(100)", COMPACT)):
            result = host.run(key, self.token, source, syntax=syntax)
            self.assert_revoked(result)
            self.assertEqual(result, host.run(key, self.token, source, syntax=syntax))
        self.assertEqual(host.observe(), self.start)
        self.assertEqual(self.arm.tick, 0)
        host._bind(self.start)
        self.assertTrue(host.revoked)
        self.assert_revoked(host.run("fresh", self.token, SOURCE))
        self.assertFalse(Adapter(BenchArm()).revoked)

    def test_no_execution_if_owner_revokes_during_preflight(self):
        self.arm.preflight = lambda program: self.host.revoke()
        self.assert_revoked(self.host.run("a", self.token, SOURCE))
        self.assertEqual(self.host.observe(), self.start)
        self.assertEqual(self.arm.tick, 0)

    def test_withdraw_between_groups_and_retry_preserves_real_measurements(self):
        executing, release = Event(), Event()
        execute = self.arm.execute

        def controlled(group):
            executing.set()
            if not release.wait(timeout=5):
                raise RuntimeError("Missing test signal")
            return execute(group)

        self.arm.execute = controlled
        with ThreadPoolExecutor(max_workers=1) as worker:
            job = worker.submit(self.host.run, "a", self.token, SOURCE)
            try:
                self.assertTrue(executing.wait(timeout=5))
                self.host.revoke()
            finally:
                release.set()
            result = job.result(timeout=5)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["error"]["code"], "CONTROL_REVOKED")
        self.assertEqual(result["error"]["step"], 1)
        self.assertEqual(result["elapsed_ms"], 400)
        self.assertEqual(len(result["reports"]), 1)
        self.assertEqual(result["reports"][0]["status"], "succeeded")
        if Draft202012Validator:
            check_schema(result, "receipt")
        self.assertEqual(self.host.run("a", self.token, SOURCE), result)
        self.assertEqual(self.host.run("a", self.token, PRE+UP)["error"]["code"], "ID_CONFLICT")
        after = self.host.observe()
        self.assertNotEqual(after["snapshot"], self.token)
        self.assert_revoked(self.host.run("b", after["snapshot"], SOURCE))
        self.assertEqual(self.arm.tick, 40)

    def test_last_admitted_group_can_complete_and_its_receipt_is_still_available(self):
        execute = self.arm.execute

        def controlled(group):
            self.host.revoke()
            return execute(group)

        self.arm.execute = controlled
        result = self.host.run("a", self.token, PRE+UP)
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(self.host.revoked)
        self.assertEqual(self.host.run("a", self.token, PRE+UP), result)
        self.assert_revoked(self.host.run("b", result["after"], PRE+UP))
        self.assertEqual(self.arm.tick, 40)
