"""A newer request may arrive while the device itself is stationary."""

import importlib.util
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from examples.arm import BenchArm
from rcl import MockRobot, RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_schema, check_tree

from .test_adapter import SOURCE


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.arm = BenchArm()
        self.robot = Adapter(self.arm)
        self.start = self.robot.observe()
        self.assertNotIn("instruction_revision", self.start)

    def test_late_plan_with_no_device_change(self):
        robot = self.robot
        token = self.start["snapshot"]
        self.assertTrue(robot.revise(1))
        self.assertEqual(robot.check(token, SOURCE)["error"]["code"], "STALE")
        first = robot.observe()
        self.assertEqual(first["instruction_revision"], 1)
        self.assertEqual(robot.check(first["snapshot"], SOURCE)["status"], "valid")
        # A -> B -> A has the same wording at both ends, but distinct revisions.
        self.assertTrue(robot.revise(2))
        self.assertTrue(robot.revise(3))
        self.assertFalse(robot.revise(3))
        self.assertFalse(robot.revise(1))
        self.assertEqual(robot.compare(first["snapshot"], SOURCE, SOURCE)["error"]["code"], "STALE")
        stale = robot.run("old", first["snapshot"], SOURCE)
        self.assertEqual((stale["status"], stale["elapsed_ms"], stale["reports"]), ("rejected", 0, []))
        self.assertEqual(stale["error"]["code"], "STALE")
        latest = robot.observe()
        self.assertEqual(latest, dict(self.start, instruction_revision=3, snapshot=stale["after"]))
        self.assertEqual(robot.catalog()["snapshot"], robot.durations()["snapshot"])
        self.assertEqual(self.arm.tick, 0)
        self.assertEqual(robot.run("old", latest["snapshot"], SOURCE)["error"]["code"], "ID_CONFLICT")
        self.assertEqual(robot.run("new", latest["snapshot"], SOURCE)["status"], "succeeded")
        self.assertEqual(robot.run("old", first["snapshot"], SOURCE), stale)
        self.assertEqual(self.arm.tick, 170)

    def test_bad_revision_and_no_driver_override(self):
        for bad in (True, False, 0, -1, "1", 2.5, 2**53, None):
            with self.subTest(bad=bad):
                with self.assertRaises(RCLError):
                    self.robot.revise(bad)
                with self.assertRaises(ValueError):
                    check_tree(dict(self.start, instruction_revision=bad))
                self.assertEqual(self.robot.observe(), self.start)
        describe = self.arm.describe
        self.arm.describe = lambda: dict(describe(), instruction_revision=1)
        with self.assertRaisesRegex(ValueError, "host owns"):
            Adapter(self.arm)

    def test_changes_during_initial_and_per_group_preflight(self):
        for at in (1, 2, 3):
            arm = BenchArm()
            robot = Adapter(arm)
            calls = []

            def preflight(program):
                calls.append(program)
                if len(calls) == at:
                    robot.revise(7)

            arm.preflight = preflight
            receipt = robot.run("queued", robot.observe()["snapshot"], SOURCE)
            self.assertEqual(receipt["status"], "interrupted" if at == 3 else "rejected")
            self.assertEqual(receipt["error"]["code"], "STALE")
            self.assertEqual(arm.tick, 40 if at == 3 else 0)
            self.assertEqual(robot.observe()["instruction_revision"], 7)

    def test_signal_from_another_thread_preserves_group_and_fences_tail(self):
        executing, proceed = Event(), Event()
        execute = self.arm.execute

        def controlled(group):
            executing.set()
            if not proceed.wait(5):
                raise RuntimeError("Missing release")
            return execute(group)

        self.arm.execute = controlled
        with ThreadPoolExecutor(1) as worker:
            run = worker.submit(self.robot.run, "first", self.start["snapshot"], SOURCE)
            try:
                self.assertTrue(executing.wait(5))
                self.assertTrue(self.robot.revise(9))
            finally:
                proceed.set()
            result = run.result(timeout=5)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual((result["error"]["step"], result["elapsed_ms"], len(result["reports"])), (1, 400, 1))
        self.assertEqual(self.robot.run("first", self.start["snapshot"], SOURCE), result)
        after = self.robot.observe()
        self.assertEqual((after["snapshot"], self.arm.tick), (result["after"], 40))
        if importlib.util.find_spec("jsonschema"):
            check_schema(after, "tree")
            check_schema(result, "receipt")
        self.assertEqual(self.robot.run("hold", after["snapshot"], "wait_ms(80)", syntax=COMPACT)["elapsed_ms"], 80)
        self.assertEqual(self.arm.tick, 48)

    def test_replacement_cannot_restore_control(self):
        robot = MockRobot()
        robot.revoke()
        robot.revise(3)
        rejected = robot.run("hold", robot.observe()["snapshot"], "wait_ms(10)", syntax=COMPACT)
        self.assertEqual(rejected["error"]["code"], "CONTROL_REVOKED")

    def test_a_completed_last_group_stays_completed(self):
        execute = self.arm.execute

        def change(group):
            self.robot.revise(2)
            return execute(group)

        self.arm.execute = change
        result = self.robot.run("last", self.start["snapshot"], "wait_ms(200)", syntax=COMPACT)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["after"], self.robot.observe()["snapshot"])
        self.assertEqual(self.robot.observe()["instruction_revision"], 2)
