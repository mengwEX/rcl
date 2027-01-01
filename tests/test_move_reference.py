"""Reversing a command and reaching its start have distinct frames and goals."""

import math
import unittest
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from rcl import RCLError
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT
from rcl.move_reference import from_move, from_moves

from .test_dual import Fixture
from .test_physics import ENABLED

MOVE = "left.tool.move_mm(forward,24,800ms)"
REVERSE = MOVE.replace("forward", "back")
WAIT = "wait_ms(800)"
START = "left.tool.reach_mm(-300,0,800,800ms)"


class Tool(Fixture):
    def describe(self):
        tree = super().describe()
        tree["scene"]["body_yaw_rad"] = 0 if self.tick else math.pi/2
        for node in tree["nodes"]:
            if node["role"] != "tool":
                continue
            pose = node["actions"].pop("pose")
            pose.pop("tolerance_rad")
            node["actions"]["reach"] = dict(pose, modes=["linear"])
            node["actions"]["move"] = {"enabled": True, "locks": [node["path"]], "max_m": .1,
                                       "min_ms": 200, "max_ms": 1000, "frame": "body", "tolerance_m": .003,
                                       "directions": ["forward", "back", "up"]}
        return tree

    def execute(self, group):
        if "wait_ms" in group:
            self.tick += group["wait_ms"]//40
            return Feedback(group["wait_ms"])
        action, = group["do"]
        self.tick += action["ms"]//40
        distance = action["distance_m"]-.001
        self.state["left"]["position_m"][1] += distance
        return Feedback(action["ms"], ([distance, 0, 0],))


def execute(bot, key, source):
    before = bot.observe()
    receipt = bot.run(key, before["snapshot"], source, syntax=COMPACT)
    assert receipt["status"] == "succeeded", receipt
    return before, source, receipt, bot.observe()


class MotionTests(unittest.TestCase):
    def test_group_requires_consistent_feedback_on_every_part(self):
        class Pair(Tool):
            def execute(self, group):
                duration = max(a["ms"] for a in group["do"])
                yaw = math.pi/2 if not self.tick else 0
                measured = []
                for action in group["do"]:
                    position = self.state[action["target"].split(".")[0]]["position_m"]
                    d = action["distance_m"]-.001
                    position[0] += math.cos(yaw)*d
                    position[1] += math.sin(yaw)*d
                    measured.append([d, 0, 0])
                self.tick += duration//40
                return Feedback(duration, tuple(measured))

        peer = MOVE.replace("left", "right").replace("24", "18")
        source = f"parallel({peer},{MOVE})"
        args = execute(Adapter(Pair()), "pair", source)
        both = from_moves(*args, request_id="pair")
        self.assertEqual(len(both), 2)
        self.assertEqual([m.target for m in both], ["right.tool", "left.tool"])
        with self.assertRaises(RCLError):
            from_move(*args, request_id="pair")
        for target in ("right.tool", "left.tool"):
            changed = deepcopy(args)
            changed[-1]["scene"]["sites"][target]["position_m"][1] += .001
            with self.assertRaisesRegex(RCLError, "World endpoints"):
                from_moves(*changed, request_id="pair")
        for invalid in (source.replace("800ms", "640ms", 1), peer+"."+MOVE):
            with self.assertRaisesRegex(RCLError, "no other steps"):
                from_moves(*execute(Adapter(Pair()), "pair", invalid), request_id="pair")

    def test_intent_effects_distinguish_reversing_an_axis_from_returning_to_a_world_point(self):
        host = Adapter(Tool())
        move = from_move(*execute(host, "first", MOVE), request_id="first")
        tree = host.observe()
        menu = move.offer(tree, [REVERSE, START, MOVE, "wait_ms(640)"])
        view = menu.intents(tree, effects=True)
        full = view.pop("effects")
        self.assertEqual(view, menu.intents(tree))
        self.assertEqual(view["available"], [*full, "decline()"])
        self.assertEqual(full["intent(opposite)"],
                         dict(goal="reverse_direction", frame="body", direction="back", mm=24, ms=800))
        self.assertEqual(full["intent(start_position)"],
                         dict(goal="return_to_start", frame="world", position="start_world_m", ms=800))
        self.assertEqual(full["intent(repeat)"]["direction"], "forward")
        self.assertEqual(full["intent(wait)"], dict(goal="hold", ms=640))
        self.assertEqual(view["start_world_m"], [-0.3, 0, 0.8])
        full["intent(repeat)"]["direction"] = "down"
        self.assertEqual(menu.intents(tree, effects=True)["effects"]["intent(repeat)"]["direction"], "forward")
        self.assertEqual(menu.bind("select(repeat)", tree), MOVE)
        for bad in (1, "false", None):
            with self.assertRaises(RCLError):
                menu.intents(tree, effects=bad)
        with self.assertRaises(RCLError):
            menu.intents(dict(tree, snapshot="other"), effects=True)

    def test_repeat_blocked_at_same_height_on_both_encoders(self):
        from examples.blocked_motion import run

        for model in ("mm", "counts"):
            blocked = run(model, "intent(repeat)")
            moved = run(model, "intent(opposite)")
            stopped = run(model, "decline()")
            self.assertEqual(blocked["result"]["reason"], "UNREACHABLE")
            self.assertEqual(stopped["result"]["status"], "declined")
            for item in (blocked, stopped):
                self.assertIsNone(item["result"]["source"])
                self.assertEqual(item["height_mm"], 520)
                self.assertFalse(item["changed"])
            self.assertEqual(moved["result"]["status"], "selected")
            self.assertEqual(moved["height_mm"], 400)

    def test_filter_only_actions_the_device_refuses(self):
        from examples.arm import BenchArm

        host = Adapter(BenchArm())
        upward = "tool.move_mm(up,120,800ms)"
        downward = "tool.move_mm(down,120,800ms)"
        execute(host, "setup", "tool.reach_mm(300,0,400,800ms)")
        move = from_move(*execute(host, "move", upward), request_id="move")
        tree = host.observe()
        raw = move.offer(tree, [upward, WAIT, downward])
        menu, refused = raw.preflight(host)
        self.assertEqual(refused, {upward: "UNREACHABLE"})
        self.assertEqual(menu.describe()["available"], ["select(wait)", "select(opposite)"])
        context = menu.context(tree, refused)
        self.assertEqual(context, {**menu.describe(), "unavailable": {"repeat": "UNREACHABLE"}})
        self.assertNotIn("move_mm", str(context))
        self.assertNotIn("select(repeat)", str(context))
        context["available"].append("select(repeat)")
        for bad in (None, {upward: "STALE"}, {downward: "LIMIT"}, {"tool": "LIMIT"},
                    {WAIT: "COLLISION"}, {"wait_ms(400)": "LIMIT"}):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                menu.context(tree, bad)
        with self.assertRaises(RCLError):
            menu.context(dict(tree, snapshot="changed"), refused)
        with self.assertRaises(RCLError):
            replace(menu, choices=(("select(repeat)", downward),)).context(tree, {})
        self.assertEqual(menu.bind("select(opposite)", tree), downward)
        controls = menu.controls(tree, refused)
        view = controls.describe(tree)
        self.assertEqual(view["available"], [WAIT, "select(opposite)", "decline()"])
        self.assertEqual(view["reply_by_intent"], {"wait": WAIT, "opposite": "select(opposite)",
                                                    "repeat": "decline()"})
        self.assertNotIn(upward, str(view))
        self.assertEqual(controls.bind(WAIT, tree), WAIT)
        self.assertEqual(controls.bind("select(opposite)", tree), downward)
        self.assertIsNone(controls.bind(" decline() ", tree))
        request = raw.intents(tree)
        self.assertEqual(request["available"], ["intent(repeat)", "intent(wait)", "intent(opposite)", "decline()"])
        self.assertNotIn("unavailable", request)
        self.assertNotIn("move_mm", str(request))
        self.assertNotIn("UNREACHABLE", str(request))
        resolve = raw.resolve_intent
        denied = resolve("intent(repeat)", tree, menu, refused)
        self.assertEqual((denied.status, denied.intent, denied.reason), ("blocked", "repeat", "UNREACHABLE"))
        self.assertIsNone(denied.source)
        for key, call in (("wait", WAIT), ("opposite", downward)):
            picked = resolve(f"intent({key})", tree, menu, refused)
            self.assertEqual((picked.status, picked.intent, picked.source), ("selected", key, call))
            self.assertIsNone(picked.reason)
        voluntary = resolve("decline()", tree, menu, refused)
        self.assertEqual(voluntary.status, "declined")
        self.assertIsNone(voluntary.intent)
        self.assertIsNone(voluntary.source)
        request["available"].append("intent(start_position)")
        for bad in ("intent(start_position)", "select(opposite)", "intent(wait).", "wait_ms(800)",
                    "intent(repeat)\nintent(opposite)", upward, None):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                resolve(bad, tree, menu, refused)
        for changed, errors in ((menu, {}), (raw, refused), (None, refused), (menu, {upward: "STALE"}),
                                (menu, {downward: "LIMIT"}), (move.offer(tree, [downward, WAIT]), refused)):
            with self.subTest(errors=errors), self.assertRaises(RCLError):
                resolve("intent(opposite)", tree, changed, errors)
        for reply in ("decline()", "intent(wait)", "intent(repeat)"):
            with self.assertRaises(RCLError):
                resolve(reply, dict(tree, snapshot="changed"), menu, refused)
        with self.assertRaises(RCLError):
            replace(raw, choices=(("select(wait)", downward),)).intents(tree)
        with self.assertRaises(RCLError):
            menu.bind("intent(opposite)", tree)
        view["reply_by_intent"]["repeat"] = "select(repeat)"
        for bad in ("select(repeat)", "select(wait)", "wait_ms(801)", upward, "hold()", "decline()\n"+WAIT):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                controls.bind(bad, tree)
        with self.assertRaises(RCLError):
            menu.bind(WAIT, tree)
        with self.assertRaises(RCLError):
            controls.bind(WAIT, dict(tree, snapshot="changed"))
        with self.assertRaises(RCLError):
            replace(controls, refusals=((downward, "LIMIT"),)).bind("select(opposite)", tree)
        self.assertEqual(tree, host.observe())
        with self.assertRaises(RCLError):
            menu.bind("select(repeat)", tree)
        with self.assertRaises(RCLError):
            move.offer(tree, [upward]).preflight(host)
        for reply in (None, {"status": "valid", "planned_ms": 800, "canonical": WAIT},
                      {"status": "rejected", "error": {"code": "STALE"}}):
            with patch.object(host, "check", return_value=reply), self.assertRaises(RCLError):
                raw.preflight(host)
        with patch.object(host, "observe", side_effect=[tree, dict(tree, snapshot="changed")]), \
                self.assertRaises(RCLError):
            raw.preflight(host)

    def test_bench_arm_position_and_reverse_are_different(self):
        from examples.repeat_motion import run

        for native, opposite in [("mm", 299), ("counts", 299.2)]:
            self.assertEqual(run(native, "opposite")["end_mm"], opposite)
            self.assertEqual(run(native, "start_position")["end_mm"], 300)

    def test_same_command_opposite_direction_or_back_to_start(self):
        bot = Adapter(Tool())
        move = from_move(*execute(bot, "move", MOVE), request_id="move")
        tree = bot.observe()
        self.assertEqual(move.actual_m, (.023, 0, 0))
        self.assertEqual(move.start_m, (-.3, 0, .8))
        calls = [MOVE, REVERSE, START, WAIT]
        labels = ["select(repeat)", "select(opposite)", "select(start_position)", "select(wait)"]
        for order in (1, -1):
            menu = move.offer(tree, calls[::order])
            self.assertEqual(menu.describe()["available"], labels[::order])
            for answer, call in zip(labels, calls):
                self.assertEqual(menu.bind(answer, tree), call)
            changed = replace(menu, choices=((labels[0], REVERSE),))
            with self.assertRaises(RCLError):
                changed.bind(labels[0], tree)
        subset = move.offer(tree, [REVERSE])
        self.assertNotIn("wait_ms", subset.describe())
        self.assertEqual(move.offer(tree, ["wait_ms(400)"]).describe()["wait_ms"], 400)
        for answer in [labels[0], *labels[2:], labels[1]+WAIT, REVERSE, "select(1)"]:
            with self.assertRaises(RCLError):
                subset.bind(answer, tree)
        later = move.after_wait(*execute(bot, "delay", WAIT), request_id="delay")
        with self.assertRaises(RCLError):
            menu.bind(labels[0], bot.observe())
        self.assertEqual(later.offer(bot.observe(), [START]).bind(labels[2], bot.observe()), START)
        with self.assertRaises(RCLError):
            move.after_wait(*execute(bot, "another", WAIT), request_id="another")

    def test_allow_only_an_unambiguous_prechecked_subset(self):
        bot = Adapter(Tool())
        move = from_move(*execute(bot, "move", MOVE), request_id="move")
        tree = bot.observe()
        for calls in ([], [WAIT, "wait_ms(400)"], [MOVE, MOVE.replace("24", "24.0")],
                      [MOVE+".wait_ms(80)"], [MOVE.replace("left", "right")],
                      [MOVE.replace("24", "23")], [MOVE.replace("forward", "up")],
                      [REVERSE.replace("800", "880")], [START.replace("-300", "-300.000001")],
                      ["left.tool.reach(start)"], ["wait_ms(1)"]):
            with self.assertRaises(RCLError, msg=calls):
                move.offer(tree, calls)
        with self.assertRaises(RCLError):
            move.offer(dict(tree, instruction_revision=42), [WAIT])

    def test_bad_readings_or_extra_step_cannot_create_a_reference(self):
        case = execute(Adapter(Tool()), "move", MOVE)
        for change in (
            lambda a, r, b: a["scene"].update(body_yaw_rad=0),
            lambda a, r, b: b["scene"]["sites"]["left.tool"].update(site="new"),
            lambda a, r, b: b["scene"]["sites"]["left.tool"]["position_m"].__setitem__(1, .024),
            lambda a, r, b: b["scene"]["sites"].pop("left.tool"),
            lambda a, r, b: r.update(status="interrupted"),
            lambda a, r, b: r.update(request_id="other"),
        ):
            a, s, r, b = deepcopy(case)
            change(a, r, b)
            with self.assertRaises(RCLError):
                from_move(a, s, r, b, request_id="move")
        for source in (MOVE+".wait_ms(80)", MOVE.replace("24", "3"), WAIT):
            with self.assertRaises(RCLError):
                from_move(*execute(Adapter(Tool()), "move", source), request_id="move")


@unittest.skipUnless(ENABLED, "Run with HumanoidBench installed")
class Simulator(unittest.TestCase):
    def test_three_standing_hands(self):
        from rcl.sim.robot import Humanoid

        for robot in ("g1", "h1", "h1hand"):
            with self.subTest(robot=robot), Humanoid("stand", robot, 64200) as host:
                execute(host, "ready", "body.stand(2000ms)")
                source = "right.hand.move_mm(up,24,800ms)"
                move = from_move(*execute(host, "hand", source), request_id="hand")
                tree = host.observe()
                back = source.replace("up", "down")
                menu = move.offer(tree, [back, source, WAIT])
                self.assertEqual(menu.bind("select(opposite)", tree), back)
                with self.assertRaises(RCLError):
                    menu.bind("select(start_position)", tree)
                execute(host, "back", back)
