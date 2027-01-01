"""Scope, unit safety, alignment and replay guarantees for compact/0.4."""

import io
import json
import math
import unittest
from copy import deepcopy

from examples.arm import BenchArm
from rcl import MockRobot, RCLError, compile_rcl
from rcl.adapter import Adapter
from rcl.compact import (
    COMPACT,
    Reply,
    catalog,
    default_duration,
    expand,
    group_plan,
    next_wait,
    read_reply,
)
from rcl.language import MAX_BYTES

from .test_contract import ROOT
from .test_dual import Fixture

CALLS = (ROOT / "examples/arm.rclc").read_text().strip()
CANONICAL = 'rcl("arm/0.2").tool.reach(405mm,30mm,315mm,world,800ms).tool.gripper.curl(60%,800ms)'


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.host = Adapter(BenchArm())
        self.tree = self.host.observe()
        self.snap = self.tree["snapshot"]

    def test_group_plan_preserves_atomic_groups_and_rejects_an_invalid_tail(self):
        robot = MockRobot()
        tree = robot.observe()
        parallel = ("parallel(\n left.hand.move_mm(up,60,700ms), // same time\n"
                    " right.hand.index.curl_pct(50))")
        groups = (parallel, "head.rotate_deg(z,-10)", "wait_ms(320)")
        source = "// start\r\n" + groups[0] + " . " + groups[1] + "// .\r\n" + groups[2] + " // end"
        plan = group_plan(source, tree)
        self.assertEqual(plan.groups, groups)
        self.assertEqual(plan.canonical, expand(source, tree))
        self.assertEqual(len(compile_rcl(plan.canonical)["steps"]), len(plan.groups))
        self.assertEqual(robot.observe(), tree)
        for extra in ("\nhead.rotate_deg(bad,5)", "\nfinish()", "\nleft.shin.move_mm(up,15)", ".wait_ms(0)"):
            with self.subTest(extra=extra), self.assertRaises(RCLError):
                group_plan(source + "\n" + extra, tree)
        self.assertEqual(robot.observe(), tree)

    def test_group_plan_retains_source_for_new_observation(self):
        source = "tool.offset_mm(goal,5,-20,15).tool.gripper.curl_pct(60)"
        plan = group_plan(source, self.tree)
        self.assertEqual(plan.groups, tuple(CALLS.splitlines()))
        self.assertEqual(plan.canonical, CANONICAL)
        later = deepcopy(self.tree)
        later["scene"]["objects"].pop("goal")
        with self.assertRaises(RCLError):
            expand(plan.groups[0], later)
        self.assertEqual(self.host.observe(), self.tree)

    def test_next_wait_only_offers_one_checked_batch_and_requires_new_observation(self):
        class TimedArm(BenchArm):
            def describe(self):
                observation = super().describe()
                observation["scene"]["remaining_ms"] = 13200 - self.tick*10
                observation["wait_remaining"] = True
                return observation
        host = Adapter(TimedArm())
        first = host.observe()
        rejected = host.check(first["snapshot"], "wait_remaining()", syntax=COMPACT)
        self.assertEqual(rejected["error"]["code"], "BUDGET")
        offered = next_wait(first)
        self.assertEqual(offered, "wait_ms(10000)")
        self.assertEqual(host.observe(), first)
        receipt = host.run("first", first["snapshot"], offered, syntax=COMPACT)
        self.assertEqual((receipt["elapsed_ms"], receipt["reports"]), (10000, []))
        self.assertEqual(host.run("stale", first["snapshot"], offered, syntax=COMPACT)["error"]["code"], "STALE")
        second = host.observe()
        self.assertEqual(next_wait(second), "wait_remaining()")
        self.assertEqual(next_wait(second, max_ms=515), "wait_ms(510)")
        self.assertEqual(host.run("end", second["snapshot"], next_wait(second), syntax=COMPACT)["elapsed_ms"], 3200)
        with self.assertRaises(RCLError) as cm:
            next_wait(host.observe())
        self.assertEqual(cm.exception.detail["code"], "EPISODE_ENDED")

    def test_next_wait_obeys_the_tick_and_never_grants_a_clock(self):
        scene = self.tree["scene"]
        with self.assertRaises(RCLError):
            next_wait(self.tree)
        scene.update(remaining_ms=3000)
        self.assertEqual(next_wait(self.tree), "wait_ms(3000)")
        self.assertNotIn("wait_remaining", self.tree)
        for cap in (True, None, 0, -1, 10001, 9, 10.5):
            with self.assertRaises(RCLError):
                next_wait(self.tree, max_ms=cap)
        for tick, remaining in [(True, 20), (0, 200), (5, 11), (10, -1), (1, True), (10, 5.0)]:
            scene.update(tick_ms=tick, remaining_ms=remaining)
            with self.assertRaises(RCLError):
                next_wait(self.tree)
        scene.update(tick_ms=70, remaining_ms=14000)
        self.assertEqual(next_wait(self.tree), "wait_ms(9940)")

    def test_transfer_and_retry(self):
        for model in ("counts", "mm"):
            host = Adapter(BenchArm(model))
            snap = host.observe()["snapshot"]
            self.assertEqual(host.check(snap, CALLS, syntax=COMPACT),
                             dict(status="valid", canonical=CANONICAL, planned_ms=1600))
            result = host.run("r1", snap, CALLS, syntax=COMPACT)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["reports"][0]["goal"], [0.405, 0.03, 0.315])
            self.assertEqual(result["reports"][1]["goal"], 0.60)
            self.assertEqual(result, host.run("r1", snap, CALLS, syntax=COMPACT))
            self.assertEqual(host.run("r1", snap, CALLS)["error"]["code"], "ID_CONFLICT")
            self.assertEqual(host.run("r2", snap, CALLS, syntax=COMPACT)["error"]["code"], "STALE")
            self.assertEqual(host.observe()["scene"]["tick"], 160)

    def test_explicit_only(self):
        self.assertEqual(self.host.check(self.snap, CALLS)["status"], "rejected")
        self.assertEqual(self.host.check(self.snap, CANONICAL, syntax=COMPACT)["status"], "rejected")
        for bad in ("compact", "compact/0.5", "", None, ["compact/0.4"]):
            check = self.host.check(self.snap, CALLS, syntax=bad)
            self.assertEqual(check["error"]["code"], "SYNTAX_VERSION")
        with self.assertRaises(RCLError):
            compile_rcl(CALLS)

    def test_finish_is_an_opt_in_reply_boundary_only(self):
        proposal = read_reply(CALLS, self.tree)
        self.assertEqual((proposal.body, proposal.canonical, proposal.finish), (CALLS, CANONICAL, False))
        hold = read_reply(" finish()\r\n", self.tree)
        self.assertEqual((hold.body,hold.canonical,hold.finish), (None,None,True))
        for line in ("\nfinish()", "\r\n  finish() \r\n"):
            reply = read_reply(CALLS+line, self.tree)
            self.assertEqual((reply.body,reply.canonical,reply.finish), (CALLS,CANONICAL,True))
            self.assertEqual(self.host.check(self.snap,CALLS+line,syntax=COMPACT)["status"], "rejected")
        self.assertFalse(read_reply(CALLS+" // finish()", self.tree).finish)
        self.assertEqual(self.host.observe(), self.tree)

    def test_grouped_reply_distinguishes_timed_wait_from_terminal_hold(self):
        robot = MockRobot()
        tree = robot.observe()
        pair = "parallel(left.hand.move_mm(up,60,700ms),right.hand.index.curl_pct(50))"
        for body, groups in ((pair, (pair,)), (pair + ".wait_ms(160)", (pair, "wait_ms(160)"))):
            ordinary = read_reply(body, tree)
            terminal = read_reply(body + "\r\nfinish()", tree)
            self.assertEqual(ordinary.groups, groups)
            self.assertEqual(terminal.groups, groups)
            self.assertFalse(ordinary.finish)
            self.assertEqual(terminal, Reply(body, ordinary.canonical, True))
            self.assertEqual(len(compile_rcl(terminal.canonical)["steps"]), len(groups))
        self.assertEqual(read_reply("finish()", tree).groups, ())
        for suffix in ("wait_ms(0)", "finish()", "left.hand.move_mm(up,99999,700ms)"):
            with self.subTest(suffix=suffix), self.assertRaises(RCLError):
                read_reply(pair + "\n" + suffix + "\nfinish()", tree)
        self.assertEqual(robot.observe(), tree)

    def test_finish_does_not_turn_a_bad_reply_into_a_valid_prefix(self):
        for source in (None, "", "finish()\n"+CALLS, CALLS+".finish()", CALLS+" finish()",
                       CALLS+"\nfinish()\nfinish()", CALLS+"\nfinish()\n"+CALLS, CALLS+"\nfinish(1)",
                       CALLS+"\nfinish() // done", "parallel(wait_ms(200),finish())", CALLS+"\n.\nfinish()",
                       "tool.gripper.curl_pct(150)\nfinish()", " "*MAX_BYTES+"finish()"):
            with self.subTest(source=str(source)[:96]),self.assertRaises(RCLError):
                read_reply(source,self.tree)
        self.assertEqual(self.host.observe(),self.tree)

    def test_client_finish_preserves_dual_group_locks_and_durations(self):
        host = Adapter(Fixture())
        tree = host.observe()
        body = ("parallel(left.gripper.curl_pct(35),right.gripper.curl_pct(62))\n"
                "parallel(left.tool.pose_mm(-300,0,830,0,0,0,1),right.tool.pose_mm(300,0,778,0,0,0,1))")
        proposal = read_reply(body+"\nfinish()",tree)
        self.assertEqual(proposal.canonical, expand(body, tree))
        self.assertEqual(len(compile_rcl(proposal.canonical)["steps"]), 2)
        self.assertEqual(host.check(tree["snapshot"],proposal.canonical)["planned_ms"],1600)
        with self.assertRaises(RCLError):
            read_reply(body.replace("right.gripper","left.gripper")+"\nfinish()",tree)
        self.assertEqual(host.observe(),tree)

    def test_snapshot_binding_vs_live_reference(self):
        tree = deepcopy(self.tree)
        before = expand("tool.offset_mm(goal,5,-20,15)", tree)
        tree["scene"]["objects"]["goal"]["position_m"][0] += 0.025
        self.assertIn("405mm", before)
        self.assertIn("430mm", expand("tool.offset_mm(goal,5,-20,15)", tree))
        self.assertIn("reach(goal,800ms)", expand("tool.reach(goal)", tree))
        node = next(n for n in tree["nodes"] if n["path"] == "tool")
        node["actions"]["reach"]["modes"] = ["linear"]
        self.assertIn("reach(goal,linear,800ms)", expand("tool.reach(goal)", tree))
        self.assertIn("world,linear,800ms", expand("tool.reach_mm(300,10,320)", tree))

    def test_named_offset_is_one_reach_and_uses_snapshot_body_yaw(self):
        tree = self.tree
        node = next(n for n in tree["nodes"] if n["path"] == "tool")
        cap = node["actions"]["reach"]
        source = "tool.move_from_mm(goal,right,25)"
        self.assertNotIn("tool.move_from_mm", catalog(tree)["calls"])
        with self.assertRaises(RCLError) as err:
            expand(source, tree)
        self.assertEqual(err.exception.detail["code"], "UNSUPPORTED")
        cap["move_from_mm"] = True
        cap["modes"] = ["linear"]
        tree["scene"]["body_yaw_rad"] = math.pi/2
        for direction, xyz in {
                "right": "25,0,0", "left": "-25,0,0", "forward": "0,25,0",
                "back": "0,-25,0", "up": "0,0,25", "down": "0,0,-25"}.items():
            self.assertEqual(expand(source.replace("right", direction), tree),
                             expand("tool.offset_mm(goal,"+xyz+")", tree))
        tree["scene"]["body_yaw_rad"] = math.pi/4
        result = expand("tool.move_from_mm(goal,forward,20,1000ms)", tree)
        self.assertIn("tool.reach(414.142136mm,64.142136mm,300mm,world,linear,1000ms)", result)
        self.assertEqual(len(compile_rcl(result)["steps"]), 1)
        tree["quoted_names"] = True
        self.assertEqual(result, expand('tool.move_from_mm("goal","forward",20,1000ms)', tree))
        tree["scene"]["objects"]["goal"]["position_m"][0] += .025
        self.assertIn("439.142136mm", expand("tool.move_from_mm(goal,forward,20,1000ms)", tree))

    def test_one_point_offset_on_two_native_axis_orders(self):
        source = (ROOT / "examples/from-point.rclc").read_text()
        for model in ("mm", "counts"):
            driver = BenchArm(model, move_from_mm=True)
            host = Adapter(driver)
            snap = host.observe()["snapshot"]
            match = host.compare(snap, source, "tool.reach_mm(400,25,300)", syntax=COMPACT)
            self.assertEqual(match, {"status": "match", "planned_ms": 800})
            self.assertEqual(host.compare(snap, source, "tool.move_mm(right,25)", syntax=COMPACT)["status"],
                             "different")
            self.assertEqual(driver.tick, 0)
            first = host.run("new", snap, source, syntax=COMPACT)
            self.assertEqual(first["status"], "succeeded")
            self.assertEqual(first, host.run("new", snap, source, syntax=COMPACT))
            self.assertEqual(host.run("stale", snap, source, syntax=COMPACT)["error"]["code"], "STALE")
            self.assertEqual(driver.tick, 80)
            self.assertEqual(driver.position(), [.4, .025, .3])

    def test_named_offset_rejects_an_unusable_point_frame_or_distance(self):
        tree = self.tree
        cap = next(n for n in tree["nodes"] if n["path"] == "tool")["actions"]["reach"]
        cap["move_from_mm"] = True
        for args, code in [
            ("missing,right,5", "NO_REFERENCE"), ("goal,inward,5", "DIRECTION"),
            ("goal,right,0", "RANGE"), ("goal,right,-5", "RANGE"), ("goal,up,999", "LIMIT"),
            ("goal,left,25mm", "UNIT"), ("goal,forward", "ARITY"),
            ("goal,right,5,60ms", "LIMIT"),
        ]:
            with self.subTest(args=args), self.assertRaises(RCLError) as err:
                expand(f"tool.move_from_mm({args})", tree)
            self.assertEqual(err.exception.detail["code"], code)
        for bad in (None, True, float("inf"), float("nan")):
            tree["scene"]["body_yaw_rad"] = bad
            with self.assertRaises(RCLError) as err:
                expand("tool.move_from_mm(goal,right,10)", tree)
            self.assertEqual(err.exception.detail["code"], "FRAME")

    def test_line_boundaries_are_sequential(self):
        first, second = CALLS.splitlines()
        for sep in (".", "\n", "\r\n", "\n .", " // description\n  ", "\n\n"):
            self.assertEqual(expand(first+sep+second, self.tree), CANONICAL)
        for sep in (" ", "", ",", ";", "..", " \t "):
            with self.assertRaises(RCLError):
                expand(first+sep+second, self.tree)
        with self.assertRaises(RCLError):
            expand("parallel("+CALLS+")", self.tree)

    def test_unit_and_grammar_errors(self):
        for bad, code in [
            ("tool.reach(goal).tool.gripper.curl_pct(0.5%)", "UNIT"),
            ("tool.gripper.curl_pct(60,400)", "ARITY"),
            ("tool.move_mm(up,1cm)", "UNIT"),
            ("tool.reach_mm(300mm,0,250)", "UNIT"),
            ("tool.reach_mm(300,0)", "ARITY"),
            ("tool.offset_mm(missing,1,0,0)", "NO_REFERENCE"),
            ("tool.offset_mm(goal,1,-1,999)", "LIMIT"),
            ("tool.offset_mm(goal,0,0,10+1)", "SYNTAX"),
            ("tool.offset_mm(goal,-1,1,1.0000001)", "UNIT"),
            ("tool.gripper.curl_pct(101)", "RANGE"),
            ("tool.rotate_deg(x,-30)", "UNSUPPORTED"),
            ("tool.curl(0)", "OP"),
            ("tool.reach(goal,805ms)", "TIME_GRID"),
            ("tool.reach(goal,60ms)", "LIMIT"),
            ("tool.reach(goal).wait_ms(9900)", "BUDGET"),
            ("parallel(tool.reach(goal),tool.gripper.curl_pct(50))", "CONFLICT"),
            ("tool.move_mm(down,150).tool.move_mm(down,150)", "UNREACHABLE"),
            ("tool.reach(goal)\ninvalid.target.call(1)", "NO_TARGET"),
            ("tool.reach(goal)\ntool.reach(", "SYNTAX"),
            ("//"+"a"*MAX_BYTES, "BUDGET"),
            ("\ud800", "INPUT"),
            (None, "INPUT"),
        ]:
            with self.subTest(source=str(bad)[:70]):
                result = self.host.check(self.snap, bad, syntax=COMPACT)
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(self.tree, self.host.observe())

    def test_catalog_limits_and_mutability(self):
        view = catalog(self.tree)
        self.assertEqual(view["snapshot"], self.snap)
        self.assertEqual(view["calls"]["tool.offset_mm"]["args"], ["id", "dx", "dy", "dz"])
        self.assertEqual(view["calls"]["tool.offset_mm"]["signature"], "tool.offset_mm(id,dx,dy,dz)")
        self.assertEqual(view["calls"]["tool.gripper.curl_pct"]["ms"], 800)
        view["calls"]["tool.offset_mm"]["locks"].clear()
        self.assertEqual(self.host.catalog()["calls"]["tool.offset_mm"]["locks"], ["tool"])
        self.assertEqual(default_duration(dict(min_ms=100, max_ms=900), 60), 840)
        self.assertEqual(default_duration(dict(min_ms=100, max_ms=800), 60), 780)
        self.assertEqual(default_duration(dict(min_ms=1100, max_ms=1500), 60), 1140)
        with self.assertRaises(RCLError):
            default_duration(dict(min_ms=1100, max_ms=1110), 60)

    def test_humanoid_and_parallel(self):
        mock = MockRobot()
        snap = mock.observe()["snapshot"]
        self.assertNotIn("left.shin.move_mm", mock.catalog()["calls"])
        self.assertEqual(mock.check(snap, "left.shin.move_mm(up,15)", syntax=COMPACT)["error"]["code"],
                         "DISABLED")
        src = "parallel(left.hand.move_mm(up,60,700ms),right.hand.index.curl_pct(50))\nhead.rotate_deg(z,-10)"
        check = mock.check(snap, src, syntax=COMPACT)
        self.assertEqual(check["planned_ms"], 1600)
        result = mock.run("move", snap, src, syntax=COMPACT)
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(math.isclose(result["reports"][-1]["action"]["angle_rad"], -math.pi/18))
        self.assertIn("hand", expand("left.hand.index.move_mm(up,5)", mock.observe()))

    def test_synchronized_pose(self):
        robot = Adapter(Fixture())
        snap = robot.observe()["snapshot"]
        src = ("parallel(left.tool.pose_mm(-200,0,830,0,0,0,1),"
               "right.tool.pose_mm(200,0,830,0,0,0,1,400ms))\nwait_ms(40)")
        value = robot.run("pose", snap, src, syntax=COMPACT)
        self.assertEqual(value["status"], "succeeded")
        self.assertEqual(value["elapsed_ms"], 840)
        self.assertEqual(value["reports"][0]["actual"]["position_m"], [-0.2, 0, 0.83])

    def test_resource_and_program_limits(self):
        for source in [".".join(["wait_ms(10)"]*33),
                       "parallel("+",".join(["tool.reach(goal)"]*5)+")"]:
            with self.assertRaises(RCLError) as ctx:
                expand(source, self.tree)
            self.assertEqual(ctx.exception.detail["code"], "BUDGET")

    def test_json_lines(self):
        try:
            from rcl.sim.__main__ import serve
        except ImportError:
            self.skipTest("Optional simulator dependencies")
        batch = dict(snapshot=self.snap, source=CALLS, syntax=COMPACT)
        messages = [dict(method="catalog"), dict(method="check", preview=True, **batch),
                    dict(method="compare", reference=CANONICAL, reference_syntax="rcl", **batch),
                    dict(method="run", request_id="pair", **batch)]
        out = io.StringIO()
        serve(self.host, io.StringIO("\n".join(map(json.dumps, messages))), out)
        described, checked, comparison, run = map(json.loads, out.getvalue().splitlines())
        self.assertEqual(described["snapshot"], self.snap)
        self.assertEqual(checked["canonical"], CANONICAL)
        self.assertEqual(checked["preview"][-1]["start_ms"], 800)
        self.assertEqual(comparison["status"], "match")
        self.assertEqual(run["status"], "succeeded")
