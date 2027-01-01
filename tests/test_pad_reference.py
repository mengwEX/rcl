"""Check the physical origin and exact authority of relative finger offers."""

import math
import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import RCLError
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT, expand
from rcl.pad_reference import from_move

from .test_physics import ENABLED

FIRST = "left.hand.index.move_mm(away_from_middle,8)"
OTHER = "right.hand.index"
WAIT = "wait_ms(80)"


class Pads:
    def __init__(self, distance=.00791):
        self.tick = 0
        self.distance = distance

    def describe(self):
        nodes = [dict(path="body", role="body", state={"support": "both"}, actions={})]
        scene = dict(frame="world", tick=self.tick, tick_ms=20, remaining_ms=10000-20*self.tick,
                     body_origin_m=[0, 0, 1], body_yaw_rad=math.pi/2, head_height_m=1.6, sites={}, objects={})
        for side, axis in (("left", "forward"), ("right", "back")):
            hand = side+".hand"
            nodes.append(dict(path=side, role="side", state={}, actions={}))
            # Rotation about Z plus the body's yaw sends local +X along world -X.
            q = [0, 0, 2**-.5, 2**-.5] if self.tick == 0 else [0, 0, 0, 1]
            nodes.append(dict(path=hand, role="hand", state={"orientation_xyzw": q}, actions={}))
            path = hand+".index"
            cap = dict(frame="hand", directions=[axis, "down"], locks=[hand], min_m=.004, max_m=.012,
                       min_ms=600, max_ms=1600, enabled=True, tolerance_m=.0015,
                       direction_names={"toward_palm": "down", "away_from_middle": axis})
            nodes.append(dict(path=path, role="finger", state={}, actions={"move": cap}))
            moved = self.tick > 0 and side == "left"
            scene["sites"][path] = dict(site=side+"_pad", position_m=[-self.distance if moved else 0.,
                                                                    -.0001 if moved else 0., 1.])
        return dict(robot="pads", profile="humanoid/0.2", nodes=nodes, scene=scene)

    def preflight(self, program):
        pass

    def execute(self, group):
        if "wait_ms" in group:
            self.tick += group["wait_ms"]//20
            return Feedback(group["wait_ms"])
        self.tick += 40
        return Feedback(800, ([self.distance, .0001, 0.],))


def execute(bot, key, source):
    before = bot.observe()
    result = bot.run(key, before["snapshot"], source, syntax=COMPACT)
    assert result["status"] == "succeeded", result
    return before, source, result, bot.observe()


class RelativePads(unittest.TestCase):
    def test_other_hand_after_wait(self):
        bot = Adapter(Pads())
        travel = from_move(*execute(bot, "open", FIRST), request_id="open")
        self.assertEqual(travel.requested_mm, 8)
        self.assertEqual(travel.measured_mm, 7.91)
        for i in range(10):
            key = f"delay{i}"
            travel = travel.after_wait(*execute(bot, key, WAIT), request_id=key)
        tree = bot.observe()
        calls = [FIRST, OTHER+".move_mm(away_from_middle,7.91)", OTHER+".move_mm(toward_palm,8,800ms)", WAIT]
        labels = ["@same.move_by(same_way,requested)", "@other.move_by(same_way,measured)",
                  "@other.move_by(toward_palm,requested,800ms)", WAIT]
        for order in (1, -1):
            menu = travel.offer(tree, OTHER, calls[::order])
            swapped = replace(menu, choices=((labels[1], menu.choices[0][1]),))
            with self.assertRaises(RCLError):
                swapped.bind(labels[1], tree)
            self.assertEqual(menu.describe()["available"], labels[::order])
            for answer, source in zip(labels, calls, strict=True):
                self.assertEqual(menu.bind(answer, tree), source)
            self.assertIn("back", expand(menu.bind(labels[1], tree), tree))
            subset = travel.offer(tree, OTHER, calls[::order], same_direction=True)
            self.assertEqual(subset.describe()["available"], [x for x in labels[::order] if x != labels[2]])
            for wrong in (labels[2], "@other.move_by(same_way,requested)", labels[1]+"."+WAIT, calls[1]):
                with self.assertRaises(RCLError):
                    subset.bind(wrong, tree)
        literal = travel.offer(tree, OTHER, calls, relative=False)
        self.assertEqual(literal.bind("@other.move_by(away_from_middle,measured)", tree), calls[1])
        with self.assertRaises(RCLError):
            menu.bind(labels[1], dict(tree, snapshot="new"))

    def test_no_forged_or_unpaired_readings(self):
        bot = Adapter(Pads())
        data = execute(bot, "open", FIRST)
        for mutate in (
            lambda a, b: b["scene"]["sites"]["left.hand.index"]["position_m"].__setitem__(2, 1.0001),
            lambda a, b: a["scene"].update(body_yaw_rad=0),
            lambda a, b: a["nodes"][2]["state"].pop("orientation_xyzw"),
            lambda a, b: b["scene"]["sites"]["left.hand.index"].update(site="substitute"),
        ):
            before, src, receipt, after = deepcopy(data)
            mutate(before, after)
            with self.assertRaises(RCLError):
                from_move(before, src, receipt, after, request_id="open")
        travel = from_move(*data, request_id="open")
        for proposed in (FIRST.replace(",8", ",6"), FIRST.replace("away_from_middle", "forward"),
                         "left.hand.index.curl_pct(60)"):
            with self.assertRaises(RCLError):
                travel.offer(data[-1], OTHER, [proposed])
        execute(bot, "missed", WAIT)
        with self.assertRaises(RCLError):
            travel.after_wait(*execute(bot, "later", WAIT), request_id="later")

    def test_equal_distances_preserve_both_meanings(self):
        bot = Adapter(Pads(distance=.008))
        travel = from_move(*execute(bot, "open", FIRST), request_id="open")
        menu = travel.offer(bot.observe(), OTHER, [FIRST])
        for role in ("measured", "requested"):
            self.assertEqual(menu.bind(f"@same.move_by(same_way,{role})", bot.observe()), FIRST)
        with self.assertRaises(RCLError):
            travel.offer(bot.observe(), OTHER, [FIRST, FIRST.replace(",8", ",8.0")])


@unittest.skipUnless(ENABLED, "Use the humanoid environment for H1Hand")
class Simulator(unittest.TestCase):
    def test_mirrored_pad_translation(self):
        from examples.pad_copy import run

        result = run()
        self.assertNotEqual(result["requested_mm"], result["measured_mm"])
        self.assertEqual(result["axes"], ["right", "left"])
        self.assertTrue(result["within_tolerance"])
