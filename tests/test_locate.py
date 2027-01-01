"""A relative landmark request cannot turn a missing observation into an extra move."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch

from rcl import RCLError, compile_rcl, locate
from rcl.adapter import Adapter
from rcl.compact import COMPACT, expand

from .test_move_reference import Tool
from .test_physics import ENABLED

DIRECT = "left.tool.above_or_wait_mm(red_ring,220,800ms)"
LOOK = DIRECT + ".look_once(back,60,640ms)"
MOVE = "left.tool.move_mm(back,60,640ms)"
ABOVE = "left.tool.offset_mm(red_ring,0,0,220,800ms)"
WAIT = "wait_ms(800)"
FIRST = {"calibrated": True, "exposure": "camera:1"}
SECOND = {"calibrated": True, "exposure": "camera:2"}


def mark(tree):
    tree["scene"]["objects"]["red_ring"] = {"role": "target", "position_m": [-.3, -.1, .6]}
    return tree


class Ring(Tool):
    def describe(self):
        tree = super().describe()
        return mark(tree) if self.tick else tree


def request(tree, choices=(DIRECT, LOOK), **kw):
    return locate.Request(tree, choices, request_id="a", **{**FIRST, **kw})


def tracked():
    tree = Adapter(Tool()).observe()
    after = mark(deepcopy(tree))
    after["scene"]["sites"]["left.tool"]["position_m"][1] -= .06
    after["snapshot"] += "b"
    after["scene"]["tick"] += 16
    windows = [{"request_id": "a", "before": tree["snapshot"], "source": MOVE,
                "start_ms": i*160, "ms": 160, "result": "tracked"} for i in range(4)]
    task = request(tree)
    step = task.select(LOOK, tree, **FIRST)
    assert step == locate.Step("look", MOVE)
    return task, step, after, windows


class Locate(unittest.TestCase):
    def test_length_suffixes_are_an_explicit_host_option(self):
        tree = Adapter(Tool()).observe()
        for line in (DIRECT, LOOK):
            q = request(tree, [line])
            for height in ("220", "220mm"):
                for distance in ("60", "60mm"):
                    raw = line.replace("220,", height + ",").replace("60,", distance + ",")
                    self.assertEqual(q.match_mm(" " + raw + "\n"), line)
                    if raw != line:
                        with self.assertRaisesRegex(RCLError, "authorized"):
                            q.select(raw, tree, **FIRST)
            with self.assertRaises(RCLError):
                q.select(line, tree, **SECOND)
            step = q.select(q.match_mm(raw), tree, **FIRST)
            self.assertEqual(step.source, MOVE if line == LOOK else WAIT)
            with self.assertRaises(RCLError):
                q.select(q.match_mm(raw), tree, **FIRST)

    def test_length_suffix_cannot_change_the_offer(self):
        tree = Adapter(Tool()).observe()
        q = request(tree, [DIRECT])
        for field in ("0.22m", "220 mm", "0220mm", "+220mm", "220MM", "220ms", "220mmmm", "221mm"):
            with self.subTest(field=field), self.assertRaises(RCLError):
                q.match_mm(DIRECT.replace("220", field))
        explicit = DIRECT.replace("220", "220mm")
        for proposal in (explicit + LOOK[len(DIRECT):], explicit.replace("800ms", "800"),
                         explicit.replace("red", "blue"), explicit + "\n" + MOVE,
                         explicit.replace("left", "right"), WAIT, 220, None):
            with self.subTest(proposal=proposal), self.assertRaises(RCLError):
                q.match_mm(proposal)
        self.assertEqual(q.choices, (DIRECT,))
        self.assertEqual(q.select(DIRECT, tree, **FIRST).source, WAIT)

    def test_resolution_distinguishes_an_unavailable_reading_from_a_failed_action(self):
        tree = Adapter(Tool()).observe()
        for calibrated, opening, line, condition, branch, call in (
            (False, mark(deepcopy(tree)), LOOK, "uncalibrated", "wait", WAIT),
            (True, tree, DIRECT, "unlocated", "wait", WAIT),
            (True, mark(deepcopy(tree)), LOOK, "located", "above", ABOVE),
            (True, tree, LOOK, "unlocated", "look", MOVE),
        ):
            task = request(opening, calibrated=calibrated)
            step = task.select(line, opening, exposure="camera:1", calibrated=calibrated)
            record = task.explain(step)
            self.assertEqual(record, {"target": "red_ring", "observation": condition, "after_look": False,
                                      "branch": branch, "command": call})
            record["branch"] = "other"
            self.assertEqual(task.explain(step)["branch"], branch)
            with self.assertRaises(RCLError):
                task.explain(locate.Step(branch, call))

    def test_new_resolution_replaces_the_look_reason(self):
        for ready, expected in ((True, "located"), (False, "uncalibrated")):
            task, first, seen, windows = tracked()
            self.assertEqual(task.explain(first)["branch"], "look")
            result = task.after_tracking(seen, windows=windows, exposure="camera:2", calibrated=ready)
            self.assertTrue(task.explain(result)["after_look"])
            self.assertEqual(task.explain(result)["observation"], expected)
            with self.assertRaises(RCLError):
                task.explain(first)

    def test_discovery_covers_exactly_the_authorized_combinations(self):
        tree = Adapter(Tool()).observe()
        offers = [call.replace("red_ring", name).replace("220", str(height)).replace("800ms", f"{time}ms")
                  for call in (LOOK, DIRECT) for name in ("red_ring", "blue_patch")
                  for height in (220, 180) for time in (800, 1120)]
        task = request(tree, offers)
        view = task.describe()
        self.assertEqual(view, request(tree, offers[::-1], calibrated=False).describe())
        self.assertEqual(view["TIME"], ["800ms", "1120ms"])
        self.assertEqual(view["HEIGHT_MM"], [180, 220])
        self.assertEqual(view["TARGET"], ["blue_patch", "red_ring"])
        self.assertEqual(len(view["templates"]), 2)
        rendered = [
            template.replace("TARGET", target).replace("HEIGHT_MM", str(height)).replace("TIME", time)
            for template in view["templates"] for target in view["TARGET"]
            for height in view["HEIGHT_MM"] for time in view["TIME"]
        ]
        self.assertCountEqual(rendered, offers)
        view["templates"].clear()
        self.assertEqual(len(task.describe()["templates"]), 2)
        self.assertEqual(task.select(LOOK, tree, **FIRST), locate.Step("look", MOVE))

    def test_sparse_grant_cannot_suggest_an_extra_look(self):
        tree = Adapter(Tool()).observe()
        other = DIRECT.replace("red_ring", "blue_patch")
        task = request(tree, [LOOK, other])
        view = task.describe()
        self.assertEqual(view, {"calls": sorted([LOOK, other])})
        view["calls"].append(DIRECT)
        self.assertNotIn(DIRECT, task.describe()["calls"])
        with self.assertRaises(RCLError) as caught:
            task.select(DIRECT, tree, **FIRST)
        self.assertEqual(caught.exception.detail["code"], "SCOPE")
        self.assertEqual(task.select(other, tree, **FIRST), locate.Step("wait", WAIT))

    def test_repeated_forms_share_checks_only_inside_one_offer(self):
        tree = Adapter(Tool()).observe()
        choices = [LOOK.replace("red_ring", f"mark{i}") for i in range(200)]
        with patch.object(locate, "expand", wraps=expand) as checked:
            request(tree, choices)
            self.assertEqual(checked.call_count, 2)
        move = next(n for n in tree["nodes"] if n["path"] == "left.tool")["actions"]["move"]
        move["max_m"] = .03
        with self.assertRaises(RCLError):
            request(tree, choices)

    def test_above_is_world_z_and_missing_registration_never_moves(self):
        for measured in (True, False):
            for calibrated in (True, False):
                for source in (LOOK, DIRECT):
                    tree = Adapter(Tool()).observe()
                    if measured:
                        mark(tree)
                    meta = {**FIRST, "calibrated": calibrated}
                    q = request(tree, **meta)
                    result = q.select(source, tree, **meta)
                    if calibrated and measured:
                        self.assertEqual(result, locate.Step("above", ABOVE))
                        action = compile_rcl(expand(result.source, tree))["steps"][0]["do"][0]
                        self.assertEqual(action["position_m"], [-.3, -.1, .82])
                    elif calibrated and source == LOOK:
                        self.assertEqual(result, locate.Step("look", MOVE))
                    else:
                        self.assertEqual(result, locate.Step("wait", WAIT))
                    with self.assertRaises(RCLError):
                        q.select(source, tree, **meta)

    def test_only_a_host_offer_can_grant_a_look(self):
        tree = Adapter(Tool()).observe()
        q = request(tree, [DIRECT])
        self.assertEqual(q.choices, (DIRECT,))
        for source in (LOOK, WAIT, MOVE, ABOVE, DIRECT.replace("left", "right"), DIRECT+"\n"+DIRECT):
            with self.subTest(source=source), self.assertRaises(RCLError):
                q.select(source, tree, **FIRST)
        self.assertEqual(q.select(DIRECT, tree, **FIRST).source, WAIT)

    def test_invalid_latent_action_and_empty_offers_are_rejected(self):
        tree = Adapter(Tool()).observe()
        for choices in ([], [DIRECT]*2, [LOOK.replace("60,", "0,")], [LOOK.replace("60,", "2,")],
                        [LOOK.replace("60,", "110,")], [LOOK.replace("back", "unknown")],
                        [LOOK.replace("220", "-1")], [LOOK.replace("800", "802")],
                        [LOOK.replace("800", "18000")], [LOOK+".look_once(back,60,640ms)"],
                        [LOOK.replace("tool", "gripper")], [False]):
            with self.subTest(choices=choices), self.assertRaises(RCLError):
                request(tree, choices, calibrated=False)
        for bad in (None, 1, "false"):
            with self.assertRaises(RCLError):
                request(tree, calibrated=bad)

    def test_stale_clock_role_or_geometry(self):
        tree = Adapter(Tool()).observe()
        q = request(tree)
        for view in (SECOND, {**FIRST, "calibrated": False}):
            with self.assertRaises(RCLError):
                q.select(LOOK, tree, **view)
        tree["scene"]["remaining_ms"] = 1000
        with self.assertRaises(RCLError):
            q.select(LOOK, tree, **FIRST)
        with self.assertRaisesRegex(RCLError, "No time"):
            request(tree).select(LOOK, tree, **FIRST)
        target = mark(tree)["scene"]["objects"]["red_ring"]
        target["role"] = "object"
        with self.assertRaises(RCLError):
            request(tree).select(LOOK, tree, **FIRST)
        target.update(role="target", position_m=[0, 0, 1.99])
        with self.assertRaises(RCLError):
            request(tree).select(LOOK, tree, **FIRST)

    def test_standard_driver_reobserves_after_one_verified_look(self):
        bot = Adapter(Ring())
        before = bot.observe()
        line = LOOK.replace("back", "forward")
        q = request(before, [line])
        move = q.select(line, before, **FIRST)
        receipt = bot.run("a", before["snapshot"], move.source, syntax=COMPACT)
        after = bot.observe()
        for bad in ({**receipt, "request_id": "b"}, {**receipt, "status": "failed"}):
            with self.assertRaises(RCLError):
                q.after_look(after, receipt=bad, **SECOND)
        self.assertEqual(q.after_look(after, receipt=receipt, **SECOND).source, ABOVE)
        with self.assertRaises(RCLError):
            q.after_look(after, receipt=receipt, **SECOND)

    def test_stream_needs_new_exposure_complete_tracking_and_the_right_endpoint(self):
        q, _, after, windows = tracked()
        with self.assertRaises(RCLError):
            q.after_tracking(after, windows=windows, **FIRST)
        for field, value in (("source", WAIT), ("request_id", "b"), ("before", "stale"),
                             ("ms", False), ("start_ms", 1), ("result", "missed")):
            bad = deepcopy(windows)
            bad[1][field] = value
            with self.subTest(field=field), self.assertRaises(RCLError):
                q.after_tracking(after, windows=bad, **SECOND)
        for bad in ([], windows[:-1], [*windows, windows[-1]], list(reversed(windows))):
            with self.assertRaises(RCLError):
                q.after_tracking(after, windows=bad, **SECOND)
        for change in ("instruction", "robot", "clock", "position", "snapshot"):
            other = deepcopy(after)
            if change == "instruction":
                other["instruction_revision"] = 5
            elif change == "robot":
                other["robot"] = "another"
            elif change == "clock":
                other["scene"]["tick"] += 1
            elif change == "position":
                other["scene"]["sites"]["left.tool"]["position_m"][1] += .06
            else:
                other["snapshot"] = windows[0]["before"]
            with self.subTest(change=change), self.assertRaises(RCLError):
                q.after_tracking(other, windows=windows, **SECOND)
        self.assertEqual(q.after_tracking(after, windows=windows, **SECOND).source, ABOVE)
        with self.assertRaises(RCLError):
            q.after_tracking(after, windows=windows, **SECOND)

    def test_second_miss_or_lost_registration_waits(self):
        for calibrated in (True, False):
            q, _, after, windows = tracked()
            if calibrated:
                after["scene"]["objects"].clear()
            result = q.after_tracking(after, exposure="other", calibrated=calibrated, windows=windows)
            self.assertEqual(result, locate.Step("wait", WAIT))

    def test_concurrent_selection_cannot_reserve_two_looks(self):
        tree = Adapter(Tool()).observe()
        q = request(tree)

        def attempt(_):
            try:
                return q.select(LOOK, tree, **FIRST).kind
            except RCLError as error:
                return error.detail["code"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(pool.map(attempt, range(8)), ["look"] + ["STALE"]*7)


@unittest.skipUnless(ENABLED, "Run with HumanoidBench installed")
class SimulatedHands(unittest.TestCase):
    def test_measured_target_and_wait_without_registration(self):
        from rcl.receipt import verify_success
        from rcl.sim import Humanoid

        code = "left.hand.above_or_wait_mm(goal,60,9800ms)"
        for robot in ("h1", "h1hand"):
            for calibrated in (True, False):
                with self.subTest(robot=robot, calibrated=calibrated), Humanoid(
                        "reach", robot, seed=106, compensate=True) as host:
                    before = host.observe()
                    task = request(before, [code], calibrated=calibrated)
                    step = task.select(code, before, exposure=FIRST["exposure"], calibrated=calibrated)
                    expected = "left.hand.offset_mm(goal,0,0,60,9800ms)" if calibrated else "wait_ms(9800)"
                    self.assertEqual(step.source, expected)
                    receipt = host.run("a", before["snapshot"], step.source, syntax=COMPACT)
                    verify_success(before, step.source, receipt, host.observe(), request_id="a", syntax=COMPACT)
                    self.assertEqual(len(receipt["reports"]), int(calibrated))


if __name__ == "__main__":
    unittest.main()
