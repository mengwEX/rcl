"""Opt-in displays and structural comparisons have no dispatch authority."""

import unittest

from examples.arm import BenchArm
from rcl import MockRobot
from rcl.adapter import Adapter
from rcl.compact import COMPACT

from .test_compact import CALLS, CANONICAL
from .test_dual import Fixture


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.session = Adapter(BenchArm())
        self.before = self.session.observe()
        self.token = self.before["snapshot"]

    def test_snapshot_and_binding_time(self):
        check = self.session.check(self.token, "tool.reach(goal).wait_ms(50)."+CALLS,
                                   syntax=COMPACT, preview=True)
        self.assertEqual(check["status"], "valid")
        view = check["preview"]
        self.assertEqual([g["start_ms"] for g in view], [0, 800, 850, 1650])
        self.assertEqual(view[0]["actions"][0]["at_group_start"], "goal")
        self.assertNotIn("xyz_mm", view[0]["actions"][0])
        self.assertEqual(view[1]["actions"][0], dict(action="wait", ms=50))
        self.assertEqual(view[2]["actions"][0]["xyz_mm"], [405, 30, 315])
        self.assertEqual(view[3]["actions"][0]["closed_pct"], 60)
        self.assertEqual(self.before, self.session.observe())
        self.assertNotIn("preview", self.session.check(self.token, CANONICAL))
        self.assertEqual(self.session.check(self.token, CANONICAL, preview=1)["error"]["code"], "INPUT")
        self.assertNotIn("preview", self.session.check(self.token, CALLS, preview=True))

    def test_effects_and_parallel_shorter_member(self):
        robot = MockRobot()
        snap = robot.observe()["snapshot"]
        src = ("parallel(left.hand.move_mm(right,45,700ms),right.hand.index.curl_pct(20))\n"
               "head.rotate_deg(z,-10)")
        groups = robot.check(snap, src, syntax=COMPACT, preview=True)["preview"]
        self.assertEqual(groups[0]["duration_ms"], 800)
        a, b = groups[0]["actions"]
        self.assertEqual((a["part"], a["frame"], a["ms"]), ("left.hand", "body", 700))
        self.assertEqual(a["delta_mm"], [0, -45, 0])
        self.assertEqual(b["closed_pct"], 20)
        self.assertEqual(groups[1]["actions"][0]["degrees"], -10)

    def test_singleton_rejection_explains_both_intents_without_rewriting(self):
        for sep in ("\n", "\r\n", "\r"):
            for syntax, prefix, call in (("rcl", 'rcl("arm/0.2").', "tool.reach(goal,800ms)"),
                                         (COMPACT, "", "tool.reach(goal)")):
                tail = f"parallel({call})"
                source = prefix+"// comment"+sep+tail
                plain = self.session.check(self.token, source, syntax=syntax)
                check = self.session.check(self.token, source, syntax=syntax, preview=True)
                self.assertEqual(plain, dict(status="rejected",
                                 error=dict(code="SYNTAX", line=2, column=len(tail), message="Expected ',', got ')'")))
                self.assertEqual(check["error"], plain["error"])
                self.assertNotIn("preview", check)
                self.assertNotIn("canonical", check)
                self.assertEqual(check["diagnostic"]["rule"], "PARALLEL_WIDTH")
                self.assertEqual(check["diagnostic"]["actual"], 1)
                result = self.session.run(f"bad-{len(sep)}-{len(syntax)}-{ord(sep[0])}",
                                          self.token, source, syntax=syntax)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["elapsed_ms"], 0)
                self.assertNotIn("diagnostic", result)
                self.assertEqual(self.session.observe(), self.before)
        for other in ("parallel()", "parallel(tool.reach(goal),)", "tool.reach_mm(20)"):
            rejected = self.session.check(self.token, other, syntax=COMPACT, preview=True)
            self.assertEqual(rejected["status"], "rejected")
            self.assertNotIn("diagnostic", rejected)

    def test_compare_expansions_and_time(self):
        def compare(other, **kw):
            return self.session.compare(self.token, CALLS, other, syntax=COMPACT, **kw)

        self.assertEqual(compare(CANONICAL, reference_syntax="rcl"), dict(status="match", planned_ms=1600))
        self.assertEqual(compare("tool.reach_mm(405,30,315,800ms).tool.gripper.curl_pct(60.00)")["status"], "match")
        self.assertEqual(compare(CALLS.replace("(60)", "(61)"))["difference"]["fields"], ["fraction"])
        self.assertEqual(compare(CALLS.replace("(60)", "(60,900ms)"))["difference"]["fields"], ["ms"])
        self.assertEqual(compare(CALLS+".wait_ms(80)")["difference"], dict(step=2, fields=["group_count"]))
        self.assertEqual(compare("wait_ms(1600)")["difference"]["fields"], ["wait_ms"])
        self.assertEqual(compare("tool.reach(goal)")["status"], "different")
        self.assertEqual(compare("missing.curl_pct(60)")["side"], "reference")
        self.assertEqual(compare(CANONICAL)["error"]["code"], "SYNTAX")
        self.assertEqual(self.before, self.session.observe())
        self.session.run("first", self.token, CANONICAL)
        self.assertEqual(compare(CALLS)["error"]["code"], "STALE")

    def test_order_within_and_between_groups(self):
        robot = Adapter(Fixture())
        snap = robot.observe()["snapshot"]
        a, b = "left.gripper.curl_pct(30)", "right.gripper.curl_pct(10)"
        q = "left.tool.pose_mm(-100,0,800,0,0,0,1)"
        both = f"parallel({a},{b})"

        def compare(left, right):
            return robot.compare(snap, left, right, syntax=COMPACT)

        self.assertEqual(compare(both, f"parallel({b},{a})")["status"], "match")
        self.assertEqual(compare(both, f"{a}.{b}")["difference"]["fields"], ["group_width"])
        self.assertEqual(compare(a+"."+b, b+"."+a)["difference"]["step"], 0)
        self.assertEqual(compare(both, f"parallel({q},{b})")["status"], "different")
        self.assertEqual(compare(f"parallel({a},{a})", both)["error"]["code"], "CONFLICT")
        pose = robot.check(snap, q, syntax=COMPACT, preview=True)["preview"][0]["actions"][0]
        self.assertEqual(pose["xyzw"], [0, 0, 0, 1])
        self.assertEqual(pose["xyz_mm"], [-100, 0, 800])

    def test_finger_mismatch_is_not_repaired(self):
        robot = MockRobot()
        before = robot.observe()
        v = robot.compare(before["snapshot"], "left.hand.index.curl_pct(50)",
                          "right.hand.index.curl_pct(50)", syntax=COMPACT)
        self.assertEqual(v["difference"], dict(step=0, fields=["target"], target="left.hand.index",
                                               reference_target="right.hand.index"))
        self.assertEqual(before, robot.observe())
