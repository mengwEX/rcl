"""Timing can be supplied and checked separately from the concrete device calls."""

import unittest
from copy import deepcopy

from examples.arm import BenchArm
from rcl import MockRobot, RCLError, compile_rcl, timeline
from rcl.adapter import Adapter
from rcl.compact import COMPACT, expand
from rcl.preview import first_difference
from rcl.receipt import verify_success

from .test_dual import Fixture

LEFT = "left.gripper.curl_pct(35)"
RIGHT = "right.gripper.curl_pct(65)"
END = "right.gripper.curl_pct(40)"
ROWS = "\n".join((LEFT, RIGHT, END))
PATTERN = "2 wait_ms(320) 1"
WANT = f"parallel({LEFT},{RIGHT})\nwait_ms(320)\n{END}"


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.host = Adapter(Fixture())
        self.tree = self.host.observe()

    def test_bound_program_runs_once_through_compact_on_a_dual_arm(self):
        original = deepcopy(self.tree)
        source = timeline.bind(PATTERN, ROWS, self.tree)
        self.assertEqual(source, WANT)
        self.assertEqual(self.tree, original)
        self.assertEqual(self.host.observe(), original)
        ir = compile_rcl(expand(source, self.tree))
        self.assertEqual(timeline.pattern(ir), PATTERN)
        self.assertEqual(timeline.parse(" 2\twait_ms(320)  1 "), (2, "wait_ms(320)", 1))
        self.assertIsNone(timeline.check(PATTERN, ir))
        receipt = self.host.run("client", self.tree["snapshot"], source, syntax=COMPACT)
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual([r["step"] for r in receipt["reports"]], [0, 0, 2])
        final = self.host.observe()
        self.assertEqual(verify_success(original, source, receipt, final,
                                        request_id="client", syntax=COMPACT)["reports"], 3)
        self.assertEqual(self.host.run("fresh", self.tree["snapshot"], source, syntax=COMPACT)["error"]["code"],
                         "STALE")

    def test_width_and_pause_are_independent_of_final_pose_or_call_values(self):
        desired = compile_rcl(expand(WANT, self.tree))
        for plan, pos in (("1 1 wait_ms(320) 1", 0), ("2 1", 1), ("2 wait_ms(160) 1", 1),
                          ("2 wait_ms(320)", 2), (PATTERN+" 1", 3)):
            with self.subTest(plan=plan), self.assertRaises(RCLError) as ctx:
                timeline.check(plan, desired)
            self.assertEqual(ctx.exception.detail["step"], pos)
        changed = compile_rcl(expand(WANT.replace("(40)", "(60)"), self.tree))
        self.assertIsNone(timeline.check(PATTERN, changed))
        self.assertIsNotNone(first_difference(changed, desired))

    def test_reject_hidden_groups_missing_and_surplus_calls(self):
        for row in ("", "\n", "wait_ms(160)", "wait_remaining()", "finish()", "unknown()",
                    LEFT + "." + RIGHT, LEFT + "," + RIGHT, f"parallel({LEFT},{RIGHT})",
                    RIGHT + " // note", LEFT + "\r" + RIGHT, END + "\n\n" + RIGHT, "```", None):
            with self.subTest(row=row), self.assertRaises(RCLError):
                timeline.bind("1", row, self.tree)
        for rows in (LEFT, ROWS + "\n" + END, LEFT + "\n\n" + RIGHT + "\n" + END, END + "\n" + ROWS):
            with self.assertRaises(RCLError):
                timeline.bind(PATTERN, rows, self.tree)
        self.assertEqual(self.host.observe(), self.tree)

    def test_bounded_literal_plan(self):
        for malformed in (None, 1, "", "1\n2", "12", "1,2", "1+2", "-1", "0", "5", "２",
                          "wait_ms(0)", "wait_ms(-1)", "wait_ms(0160)", "wait_ms(160ms)", "finish()",
                          "1 wait_remaining()", "wait_ms(10001)", "wait_ms(8000) wait_ms(2001)",
                          "4 " * 8 + "1", "4 " * 8 + "wait_ms(1)", "1 " * 10000):
            with self.subTest(malformed=malformed), self.assertRaises(RCLError):
                timeline.parse(malformed)
        self.assertEqual(timeline.parse("4 " * 8), (4,) * 8)
        self.assertEqual(timeline.bind("wait_ms(10000)", "", self.tree), "wait_ms(10000)")

    def test_full_preflight_checks_combined_locks_clock_and_device(self):
        for plan, rows in (("2", LEFT + "\n" + LEFT), ("1 wait_ms(33)", RIGHT),
                           ("1 wait_ms(10000)", LEFT), ("1", LEFT.replace("35", "121"))):
            with self.subTest(plan=plan), self.assertRaises(RCLError):
                timeline.bind(plan, rows, self.tree)
        arm = Adapter(BenchArm()).observe()
        self.assertEqual(timeline.bind("1", "tool.gripper.curl_pct(60)", arm), "tool.gripper.curl_pct(60)")
        with self.assertRaises(RCLError):
            timeline.bind(PATTERN, ROWS, arm)
        human = MockRobot().observe()
        rows = "left.hand.move_mm(up,20)\r\nright.hand.move_mm(up,20)\r\n"
        self.assertEqual(timeline.bind("2", rows, human),
                         "parallel(left.hand.move_mm(up,20),right.hand.move_mm(up,20))")
