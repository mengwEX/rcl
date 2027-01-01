"""Timing can be supplied and checked separately from the concrete device calls."""

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.arm import BenchArm
from rcl import MockRobot, RCLError, compile_rcl, timeline
from rcl.adapter import Adapter
from rcl.compact import COMPACT, expand
from rcl.preview import first_difference
from rcl.receipt import verify_success

from .test_dual import Fixture
from .test_press import Station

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

    def test_clock_rows_check_every_duration_before_binding(self):
        source = "  left.gripper=800ms + right.gripper=480ms\r\nwait_ms(320)\nright.gripper=800ms "
        expected = [{"do_ms": {"right.gripper": 480, "left.gripper": 800}},
                    {"wait_ms": 320}, {"do_ms": {"right.gripper": 800}}]
        supplied = [480, 800, 320, 800]
        self.assertEqual(timeline.read_rows(source, supplied_ms=supplied), expected)
        timeline.check_durations(timeline.read_clock(json.dumps(expected)), tuple(supplied))
        plan = timeline.bind_clock(expected, ROWS, self.tree, window_ms=160)
        timeline.check_clock(expected, compile_rcl(expand(plan, self.tree)))
        self.assertEqual(self.host.observe(), self.tree)
        self.assertEqual(supplied, [480, 800, 320, 800])

    def test_time_values_cannot_be_duplicated_omitted_or_invented(self):
        for source, supplied in [
                ("right.tool=640ms\nwait_ms(640)", [640]),
                ("right.tool=640ms + left.tool=640ms", [640]),
                ("wait_ms(640)", [640, 640]),
                ("wait_ms(640)", []),
                ("wait_ms(320)", [160, 160]),
                ("left.hand.index=40ms", [400]),
                ("?", [400])]:
            with self.subTest(source=source, supplied=supplied), self.assertRaises(RCLError) as ctx:
                timeline.read_rows(source, supplied_ms=supplied)
            self.assertEqual(ctx.exception.detail["code"], "TIMING")
        rows = timeline.read_rows("right.tool=640ms\nwait_ms(640)", supplied_ms=[640, 640])
        self.assertEqual(rows[1], {"wait_ms": 640})

    def test_clock_rows_reject_malformed_groups(self):
        for source in ("", "tool=12", "left=2ms + left=2ms", "tool=1ms+wait_ms(100)", "a=5ms\n\nb=2ms",
                       "tool..left=1ms", "tool.3=1ms", "left=1.0ms", "wait_ms(0)", "a=01ms", "a=12mm",
                       "a=3ms // ok", "a=1ms\r", "a=1ms\n?", "a=1ms + ?", "a=1ms\nwait_ms(10000)",
                       "a=10001ms", "wait_ms(1)\n"*33, "a=1ms+b=2ms+c=3ms+d=4ms+e=5ms", "a"*16385,
                       None, [], True):
            with self.subTest(source=str(source)[:45]), self.assertRaises(RCLError):
                timeline.read_rows(source)
        for supplied in (1, "1", [True], [1.0], [0], [10001], [1]*33, None, {"a": 1}):
            with self.assertRaises(RCLError):
                timeline.check_durations([{"wait_ms": 1}], supplied)

    def test_literal_values_alone_do_not_certify_targets_or_order(self):
        expected = timeline.read_rows("wait_ms(320)\nleft.gripper=800ms", supplied_ms=[320, 800])
        observed = timeline.read_rows("right.gripper=800ms\nwait_ms(320)", supplied_ms=[320, 800])
        calls = timeline.bind_clock(observed, RIGHT, self.tree)
        with self.assertRaises(RCLError):
            timeline.check_clock(expected, compile_rcl(expand(calls, self.tree)))

    def test_separate_part_groups_disallow_splits_and_wait_substitutions(self):
        first = "right.gripper=560ms + left.tool=1040ms"
        supplied = [560, 1040, 400]
        groups = [["left.tool", "right.gripper"], ["right.gripper"]]
        source = first+"\nright.gripper=400ms"
        rows = timeline.read_rows(source, supplied_ms=supplied)
        self.assertIsNone(timeline.check_groups(rows, groups))
        self.assertEqual(rows, timeline.read_rows(source))
        self.assertEqual(groups, [["left.tool", "right.gripper"], ["right.gripper"]])
        for wrong, step, actual in [
                (source.replace(" + ", "\n"), 0, ["right.gripper"]),
                (first+"\nwait_ms(400)", 1, []),
                (first+"\nleft.gripper=400ms", 1, ["left.gripper"]),
                ("right.gripper=400ms\n"+first, 0, ["right.gripper"])]:
            with self.subTest(wrong=wrong), self.assertRaises(RCLError) as ctx:
                timeline.check_groups(timeline.read_rows(wrong, supplied_ms=supplied), groups)
            error = ctx.exception.detail
            self.assertEqual((error["code"], error["step"]), ("TIMING", step))
            self.assertEqual(error["expected"], groups[step])
            self.assertEqual(error["actual"], actual)
        # Durations are a separate constraint. Their assignment still needs check_clock.
        changed = timeline.read_rows("left.tool=560ms + right.gripper=1040ms\nright.gripper=400ms",
                                     supplied_ms=supplied)
        self.assertIsNone(timeline.check_groups(changed, groups))

    def test_absent_groups_differ_from_explicit_waits(self):
        rows = timeline.read_rows("wait_ms(160)\nleft.hand.index=800ms\nwait_ms(160)")
        groups = ((), ("left.hand.index",), ())
        self.assertIsNone(timeline.check_groups(rows, groups))
        for short, long, expected, actual in [(rows[:-1], groups, [], None), (rows, groups[:-1], None, [])]:
            with self.assertRaises(RCLError) as ctx:
                timeline.check_groups(short, long)
            error = ctx.exception.detail
            self.assertEqual((error["step"], error["expected"], error["actual"]), (2, expected, actual))

    def test_invalid_part_groups_fail_before_comparing_the_clock(self):
        rows = timeline.read_rows("wait_ms(400)")
        for groups in (None, [], {}, [""], [None], [False], [{"a": 1}], [[3]], [["a", "a"]], [["a..b"]],
                       [["A"]], [["a", "b", "c", "d", "e"]], [[]]*33, [["a", "b"]]*17,
                       [["a"*8193], ["b"*8193]], [["arm"], [""]]):
            with self.subTest(groups=str(groups)[:50]), self.assertRaises(RCLError) as ctx:
                timeline.check_groups(rows, groups)
            self.assertIn(ctx.exception.detail["code"], ("INPUT", "BUDGET"))
        for rows in ([], [{"do_ms": {}}], [{"wait_ms": True}], [{"do_ms": {"a..b": 100}}]):
            with self.assertRaises(RCLError):
                timeline.check_groups(rows, [[]])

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

    def test_arrive_then_wait_is_not_a_longer_move(self):
        host = Adapter(BenchArm())
        before = host.observe()
        move = "tool.move_mm(up,28,1120ms)"
        paused = "tool.move_mm(up,28,800ms).wait_ms(320)"
        one, two = [compile_rcl(expand(s, before)) for s in (move, paused)]
        expected = [{"do_ms": {"tool": 1120}}]
        self.assertEqual(timeline.clock(one), expected)
        self.assertEqual(timeline.clock(two), [{"do_ms": {"tool": 800}}, {"wait_ms": 320}])
        for text in (move, paused):
            preview = host.check(before["snapshot"], text, syntax=COMPACT, preview=True)
            self.assertEqual(preview["planned_ms"], 1120)
        self.assertIsNone(timeline.check_clock(expected, one))
        with self.assertRaises(RCLError) as ctx:
            timeline.check_clock(expected, two)
        self.assertEqual(ctx.exception.detail["code"], "TIMING")
        self.assertEqual(ctx.exception.detail["step"], 0)
        self.assertEqual(ctx.exception.detail["expected"], expected[0])
        self.assertEqual(ctx.exception.detail["actual"], timeline.clock(two)[0])
        self.assertEqual(host.observe(), before)
        changed = compile_rcl(expand(move.replace("up", "down"), before))
        self.assertIsNone(timeline.check_clock(expected, changed))
        self.assertIsNotNone(first_difference(one, changed))

    def test_parallel_clock_preserves_each_target_and_separate_waits(self):
        a, b = "left.gripper.curl_pct(35,320ms)", "right.gripper.curl_pct(65,640ms)"
        program = compile_rcl(expand(f"parallel({a},{b}).wait_ms(320)", self.tree))
        expected = [{"do_ms": {"left.gripper": 320, "right.gripper": 640}}, {"wait_ms": 320}]
        self.assertEqual(timeline.clock(program), expected)
        self.assertIsNone(timeline.check_clock(expected, compile_rcl(expand(
            f"parallel({b},{a}).wait_ms(320)", self.tree))))
        for wrong, step in (
            ([{"do_ms": {"left.gripper": 640, "right.gripper": 320}}, expected[1]], 0),
            ([{"do_ms": {"left.gripper": 640, "right.gripper": 640}}, expected[1]], 0),
            (expected[:1], 1), (expected + [{"wait_ms": 320}], 2),
            ([expected[0], {"wait_ms": 160}, {"wait_ms": 160}], 1),
        ):
            with self.subTest(clock=wrong), self.assertRaises(RCLError) as ctx:
                timeline.check_clock(wrong, program)
            self.assertEqual(ctx.exception.detail["code"], "TIMING")
            self.assertEqual(ctx.exception.detail["step"], step)
        projected = timeline.clock(program)
        projected[0]["do_ms"].clear()
        projected[1]["wait_ms"] = 1
        self.assertEqual(timeline.clock(program), expected)
        program["steps"][0]["do"].append(program["steps"][0]["do"][0])
        with self.assertRaises(RCLError) as ctx:
            timeline.clock(program)
        self.assertEqual(ctx.exception.detail["code"], "CONFLICT")

    def test_clock_shapes_units_and_budgets(self):
        program = compile_rcl('rcl("humanoid/0.2").wait(1ms)')
        self.assertIsNone(timeline.check_clock([{"wait_ms": 1}], program))
        for malformed in (
            None, [], {"wait_ms": 1}, [None], [{}], [{"wait_ms": 1, "do_ms": {}}],
            [{"ms": 1}], [{"wait_ms": True}], [{"wait_ms": 1.0}], [{"wait_ms": -1}],
            [{"do_ms": 1}], [{"do_ms": {}}], [{"do_ms": {"body": 0}}],
            [{"do_ms": {"body": 10001}}], [{"do_ms": {"left.hand": "800"}}],
            [{"do_ms": {"body": True}}], [{"do_ms": {1: 1}}], [{"do_ms": {"a..b": 1}}],
            [{"do_ms": {"a"*16385: 1}}], [{"do_ms": {name: 1 for name in "abcde"}}],
            [{"wait_ms": 1}] * 33, [{"do_ms": {"body": 10000}}, {"wait_ms": 1}],
        ):
            with self.subTest(clock=str(malformed)[:80]), self.assertRaises(RCLError) as ctx:
                timeline.check_clock(malformed, program)
            self.assertIn(ctx.exception.detail["code"], ("INPUT", "BUDGET"))

    def test_independent_json_clock(self):
        raw = '[{"do_ms":{"left.tool":800}},{"wait_ms":320}]'
        self.assertEqual(timeline.read_clock(raw), json.loads(raw))
        for bad in (b"[]", None, "?", "CLOCK " + raw, raw+raw, " "*16384+raw, "["*3000,
                    '[{"wait_ms":1,"wait_ms":320}]', '[{"wait_ms":null}]', '[{"wait_ms":NaN}]',
                    '[{"do_ms":{"body":2,"body":1}}]', r'[{"do_ms":{"a":1,"\u0061":1}}]'):
            with self.subTest(reply=str(bad)[:48]), self.assertRaises(RCLError):
                timeline.read_clock(bad)

    def test_cli_checks_an_independent_clock_without_dispatch(self):
        with TemporaryDirectory() as folder:
            tree, source, clock = [Path(folder)/key for key in ("tree", "source", "clock")]
            tree.write_text(json.dumps(self.tree), encoding="utf-8")
            source.write_text("left.gripper.curl_pct(35,320ms).wait_ms(320)", encoding="utf-8")
            clock.write_text('[{"do_ms":{"left.gripper":320}},{"wait_ms":320}]', encoding="utf-8")

            def run(*paths):
                return subprocess.run([sys.executable, "-m", "rcl.conformance", tree, *paths, "--syntax",
                                       COMPACT, "--expect-clock", clock], capture_output=True, text=True)

            ok = run(source)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("target times and waits match", ok.stdout)
            self.assertEqual(run().returncode, 2)
            self.assertEqual(run(source, source).returncode, 2)
            source.write_text("left.gripper.curl_pct(35,640ms)", encoding="utf-8")
            wrong = run(source)
            self.assertEqual(wrong.returncode, 2)
            self.assertEqual(json.loads(wrong.stderr)["code"], "TIMING")
            clock.write_text('[{"do_ms":{"left.gripper":1,"left.gripper":640}}]', encoding="utf-8")
            self.assertEqual(json.loads(run(source).stderr)["code"], "INPUT")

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

    def test_clock_binds_by_target_and_never_dispatches(self):
        expected = [
            {"wait_ms": 160}, {"do_ms": {"left.gripper": 320, "right.gripper": 640}},
            {"wait_ms": 320}, {"do_ms": {"right.gripper": 480}},
        ]
        original = deepcopy(expected)
        for a, b in ((LEFT, RIGHT), (RIGHT, LEFT)):
            plan = timeline.bind_clock(expected, "\r\n".join((a, b, END)), self.tree, window_ms=160)
            self.assertIn("left.gripper.curl_pct(35,320ms)", plan)
            self.assertIn("right.gripper.curl_pct(65,640ms)", plan)
            self.assertTrue(plan.startswith("wait_ms(160)\nparallel(" + a[:-1]))
            self.assertTrue(plan.endswith("\nwait_ms(320)\nright.gripper.curl_pct(40,480ms)"))
            timeline.check_clock(expected, compile_rcl(expand(plan, self.tree)))
        self.assertEqual(timeline.bind_clock([{"wait_ms": 160}], "", self.tree), "wait_ms(160)")
        self.assertEqual(expected, original)
        self.assertEqual(self.host.observe(), self.tree)
        receipt = self.host.run("paired", self.tree["snapshot"], plan, syntax=COMPACT)
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(receipt["elapsed_ms"], 160+640+320+480)

    def test_clock_refuses_to_reinterpret_actions_or_times(self):
        clock = [{"do_ms": {"left.gripper": 320}}]
        for bad in (None, "", RIGHT, LEFT+"\n"+RIGHT, LEFT+".wait_ms(320)", LEFT+" // text",
                    LEFT[:-1]+",320ms)", LEFT[:-1]+",800ms)", LEFT[:-1]+",)", LEFT[:-1]+"ms)",
                    LEFT.replace("35", ""), LEFT.replace("35", "999"), "wait_ms(320)", "finish()",
                    f"parallel({LEFT},{RIGHT})", "left.gripper.curl_pct((35))"):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                timeline.bind_clock(clock, bad, self.tree)
        for rows, target in ((LEFT+"\n"+LEFT, [{"do_ms": {"left.gripper": 320, "right.gripper": 640}}]),
                             (RIGHT+"\n"+LEFT, clock+[{"do_ms": {"right.gripper": 640}}]),
                             (LEFT, [{"do_ms": {"left.gripper": 321}}])):
            with self.assertRaises(RCLError):
                timeline.bind_clock(target, rows, self.tree)
        for window in (True, 0, 1.0, -1, 10001, 120):
            with self.assertRaises(RCLError):
                timeline.bind_clock(clock, LEFT, self.tree, window_ms=window)
        for group in ({"do_ms": {"right.gripper": 240, "left.gripper": 320}}, {"wait_ms": 240}):
            with self.assertRaises(RCLError):
                timeline.bind_clock([group], LEFT+"\n"+RIGHT if "do_ms" in group else "",
                                    self.tree, window_ms=160)
        station = Adapter(Station()).observe()
        with self.assertRaises(RCLError) as ctx:
            timeline.bind_clock([{"do_ms": {"tool": 1200}}], "tool.press_ms(goal,400)", station)
        self.assertEqual(ctx.exception.detail["code"], "TIMING")
        self.assertEqual(self.host.observe(), self.tree)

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
