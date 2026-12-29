import math
import unittest
from pathlib import Path

from rcl import MockRobot, RCLError, compile_rcl, validate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
HEADER = 'rcl("humanoid/0.1")'
LIFT = ".left.hand.move(up,8cm,body,700ms)"


def state(tree, path):
    return next(node["state"] for node in tree["nodes"] if node["path"] == path)


class HostTests(unittest.TestCase):
    def setUp(self):
        self.robot = MockRobot()
        self.tree = self.robot.observe()
        self.snapshot = self.tree["snapshot"]

    def test_observation_is_a_copy(self):
        state(self.tree, "body")["support"] = "right"
        self.assertEqual(state(self.robot.observe(), "body")["support"], "both")

    def test_example_matrix(self):
        for name, model, support, expected in [
            ("greet", "dex", "both", 2400), ("greet", "grip", "both", 2400),
            ("finger", "dex", "both", 1400), ("finger", "grip", "both", "NO_TARGET"),
            ("shin", "dex", "both", "DISABLED"), ("shin", "dex", "left", "DISABLED"),
            ("shin", "dex", "right", 1000), ("step", "dex", "both", 2400),
            ("step", "grip", "right", "DISABLED")
        ]:
            with self.subTest(name=name, model=model, support=support):
                robot = MockRobot(model, support)
                snap = robot.observe()["snapshot"]
                source = (EXAMPLES / f"{name}.rcl").read_text(encoding="utf-8")
                check = robot.check(snap, source)
                result = robot.run("run", snap, source)
                if isinstance(expected, int):
                    self.assertEqual(check["planned_ms"], expected)
                    self.assertEqual(result["status"], "succeeded")
                    self.assertEqual(result["elapsed_ms"], expected)
                else:
                    self.assertEqual(result["error"]["code"], expected)
                    self.assertEqual(result["reports"], [])
                    self.assertEqual(result["status"], "rejected")
                    self.assertEqual(check["error"], result["error"])

    def test_entire_batch_is_preflighted(self):
        for action, code in [
            ("left.hand.index.move(up,2mm,body,300ms)", "FRAME"),
            ("left.hand.move(up,16cm,body,700ms)", "LIMIT"),
            ("left.hand.move(up,2cm,body,149ms)", "LIMIT"),
            ("left.hand.rotate(z,61deg,body,700ms)", "LIMIT"),
            ("left.foot.step(right,2cm,body,700ms)", "DIRECTION"),
            ("head.rotate(x,3deg,body,700ms)", "AXIS"),
            ("left.arm.curl(10%,300ms)", "UNSUPPORTED"),
            ("left.hand.extra.curl(10%,300ms)", "NO_TARGET"),
            ("left.shin.move(forward,2cm,body,300ms)", "DISABLED"),
            ("parallel(left.hand.curl(50%,500ms),left.hand.index.curl(50%,500ms))", "CONFLICT"),
            ("parallel(left.foot.step(left,2cm,body,700ms),head.rotate(y,5deg,body,700ms))", "CONFLICT"),
            ("parallel(head.rotate(y,5deg,body,700ms),head.rotate(z,5deg,body,700ms))", "CONFLICT"),
        ]:
            with self.subTest(action=action):
                robot = MockRobot()
                before = robot.observe()
                result = robot.run("try", before["snapshot"], HEADER + LIFT + "." + action)
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(result["error"]["step"], 1)
                self.assertEqual(robot.observe(), before)
                self.assertEqual(result["reports"], [])

    def test_limits_on_two_models(self):
        p = compile_rcl(HEADER + ".left.hand.move(up,12cm,body,300ms)")
        self.assertEqual(validate(p, self.tree), 300)
        with self.assertRaises(RCLError) as caught:
            validate(p, MockRobot("grip").observe())
        self.assertEqual(caught.exception.detail["code"], "LIMIT")

    def test_idempotency_and_stale(self):
        source = HEADER + LIFT
        result = self.robot.run("a", self.snapshot, source)
        result["reports"].clear()
        replay = self.robot.run("a", self.snapshot, source)
        self.assertEqual(len(replay["reports"]), 1)
        self.assertEqual(replay["after"], self.robot.observe()["snapshot"])
        conflict = self.robot.run("a", self.snapshot, source + ".wait(1ms)")
        self.assertEqual(conflict["error"]["code"], "ID_CONFLICT")
        stale = self.robot.run("b", self.snapshot, source)
        self.assertEqual(stale["error"]["code"], "STALE")
        self.assertEqual(state(self.robot.observe(), "left.hand")["position_m"][2], 0.18)

    def test_invalid_id(self):
        result = self.robot.run("", self.snapshot, HEADER + LIFT)
        self.assertEqual(result["error"]["code"], "BAD_ID")
        self.assertEqual(self.tree, self.robot.observe())

    def test_parallel_failure_stops_tail_and_preserves_actual_state(self):
        robot = MockRobot(gain=0.9)
        before = robot.observe()
        source = (EXAMPLES / "greet.rcl").read_text(encoding="utf-8")
        result = robot.run("test", before["snapshot"], source)
        self.assertEqual(result["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["elapsed_ms"], 700)
        self.assertEqual([a["status"] for a in result["reports"]], ["succeeded", "failed"])
        self.assertEqual(result["reports"][1]["actual"], [0, 0, 0.072])
        after = robot.observe()
        self.assertNotEqual(after["snapshot"], before["snapshot"])
        self.assertEqual(state(after, "left.hand")["position_m"][2], 0.172)
        self.assertEqual(robot.run("test", before["snapshot"], source), result)
        correction = HEADER + ".left.hand.move(up,8mm,body,250ms)"
        second = robot.run("adjust", after["snapshot"], correction)
        self.assertEqual(second["status"], "succeeded")
        self.assertAlmostEqual(state(robot.observe(), "left.hand")["position_m"][2], 0.1792)

    def test_inclusive_tolerance(self):
        robot = MockRobot(gain=0.975)
        result = robot.run("a", robot.observe()["snapshot"], HEADER + LIFT)
        self.assertEqual(result["reports"][0]["error"], 0.002)
        self.assertEqual(result["status"], "succeeded")

    def test_curl_absolute_and_wait(self):
        source = HEADER + ".left.hand.curl(35%,200ms).wait(120ms).left.hand.curl(35%,200ms)"
        result = self.robot.run("curl", self.snapshot, source)
        self.assertEqual([a["step"] for a in result["reports"]], [0, 2])
        self.assertEqual(result["elapsed_ms"], 520)
        self.assertEqual(state(self.robot.observe(), "left.hand.index")["fraction"], 0.35)

    def test_rotations_are_applied_about_body_axes(self):
        source = HEADER + ".head.rotate(y,30deg,body,500ms).head.rotate(z,30deg,body,500ms)"
        self.robot.run("turn", self.snapshot, source)
        q = state(self.robot.observe(), "head")["orientation_xyzw"]
        s, c = math.sin(math.pi / 12), math.cos(math.pi / 12)
        for a, b in zip(q, [-s*s, c*s, c*s, c*c]):
            self.assertAlmostEqual(a, b)

    def test_shin_and_foot_share_ankle(self):
        robot = MockRobot(support="left")
        source = HEADER + ".right.shin.move(up,2cm,body,500ms)"
        result = robot.run("test", robot.observe()["snapshot"], source)
        self.assertEqual(result["status"], "succeeded")
        tree = robot.observe()
        self.assertEqual(state(tree, "right.shin")["position_m"],
                         state(tree, "right.foot")["position_m"])
        self.assertFalse(state(tree, "right.foot")["contact"])
