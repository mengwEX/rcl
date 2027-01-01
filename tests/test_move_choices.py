"""Match every follow-up prompt and count a refusal separately from physical holds."""

import json
import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from itertools import product
from unittest.mock import patch

from benchmarks.walking import dispatch
from integrations.rua import move_choices as t
from integrations.rua.assets import DEFAULT, MOUNTS
from rcl.adapter import Adapter

from .test_move_reference import MOVE, Tool


class Choices(unittest.TestCase):
    def test_sample_matrix(self):
        for robot in t.ROBOTS:
            scenarios = [t.scenario(robot, seed) for seed in t.TEST]
            seen = {(c["language"], c["side"], c["axis"]) for c in scenarios}
            self.assertEqual(seen, set(product(t.REQUESTS, ("left", "right"), t.AXES)))
            for case in scenarios:
                prompt, binding, lines = t.opening(case)
                self.assertIsNone(binding)
                self.assertEqual(len(set(lines)), 12)
                self.assertEqual(json.loads(prompt)["available"], lines)
                self.assertIn(t.move(case, case["side"], case["axis"]), lines)

    def test_blocked_request_has_no_motion_or_wait_credit(self):
        case, bot, live = t.scenario("x5", 64300), Adapter(Tool()), {}
        first = dispatch(bot, MOVE, "first", live=live)
        check = bot.check

        def missing(token, source, **kwargs):
            if source == MOVE:
                return {"status": "rejected", "error": {"code": "LIMIT"}}
            return check(token, source, **kwargs)

        with patch.object(bot, "check", side_effect=missing):
            inventory, queries, refusals = t.continuations(case, live, host=bot)
        self.assertEqual(refusals, {MOVE: "LIMIT"})
        replay = t.continuations(case, first, refusals=refusals)[1]
        self.assertEqual(len(queries), 16)
        for key, offered in queries.items():
            intent, reverse, mode = key
            self.assertEqual(replay[key][0], offered[0])
            data = json.loads(offered[0])
            self.assertIn(t.DECLINE, data["available"])
            self.assertNotIn(MOVE, data["available"])
            self.assertNotIn("select(repeat)", data["available"])
            self.assertNotIn(MOVE, offered[2])
            other = queries[intent, reverse, "labels" if mode == "calls" else "calls"]
            self.assertEqual(other[2], offered[2])
            self.assertEqual(queries[intent, not reverse, mode][2], offered[2][::-1])
            expected = t.DECLINE if intent == "repeat" else inventory[intent]
            decision = t.respond(None, None, live["after"], offered, expected, follow=True)
            self.assertEqual(decision["code"], expected)
            t.check_answer(decision, replay[key], first["after"], expected, True, follow=True)
            if intent == "repeat":
                self.assertNotEqual(decision["code"], t.WAIT)
                bad = dict(decision, code=t.WAIT)
                with self.assertRaises(ValueError):
                    t.check_answer(bad, replay[key], first["after"], expected, True, follow=True)

    def test_no_hidden_target_in_operator_call(self):
        case = t.scenario("g1", 64327)
        request = t.opening(case)
        seen = []

        def operator(role, user, image):
            seen.append((role, user, image))
            return {"raw": request[-1][0]}

        for truth in request[-1]:
            answer = t.respond(operator, b"rgb", {}, request, truth)
            self.assertEqual(answer["code"], request[-1][0])
        self.assertEqual(len(set(seen)), 1)


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with a rendering backend")
class Measured(unittest.TestCase):
    def test_x5_limit_and_mixed_decisions(self):
        case = t.scenario("x5", 64325)
        with t.station("x5") as world:
            control = t.episode(world, None, case)
            down = control["first"]["source"]
            self.assertEqual(control["refused"], {down: "LIMIT"})
            self.assertNotIn(down, control["branches"])
            marks, checked = t.inspect(control, case, True)
            self.assertEqual(len(checked), 3)
            self.assertTrue(all(m["passed"] for m in marks))
            result = t.summarize([control], marks, [checked])
            self.assertEqual(result["labels"]["correct_decline"], 2)
            self.assertEqual(result["calls"]["both"], 4)
            self.assertFalse(result["comparison"]["favor_labels"])
            t.replay(world, control)
            for path, value in [
                    (("role",), "altered"), (("assigned",), True), (("image",), "bad"),
                    (("initial", "code"), t.WAIT), (("first", "after", "snapshot"), "unrelated"),
                    (("first", "receipt", "reports", 0, "actual", 0), .25),
                    (("decisions", 0, "reply", "raw"), t.WAIT), (("decisions", 0, "user"), "other"),
                    (("decisions", 0, "code"), t.WAIT), (("decisions", 0, "reverse"), 0),
                    (("refused",), {}), (("branches", down), {}),
                    (("branches", t.WAIT, "samples"), []),
                    (("branches", t.WAIT, "samples", -1, 0), 5)]:
                with self.subTest(path=path), self.assertRaises(ValueError):
                    changed = deepcopy(control)
                    obj = changed
                    for key in path[:-1]:
                        obj = obj[key]
                    obj[path[-1]] = value
                    t.inspect(changed, case, True)
            for key in ("image", "initial_image", "refused"):
                value = {down: "COLLISION"} if key == "refused" else "0"*64
                with self.subTest(key=key), self.assertRaises(ValueError):
                    t.replay(world, dict(control, **{key: value}))
            changed = deepcopy(control)
            changed["branches"][t.WAIT]["samples"][0][0] += .001
            with self.assertRaises(ValueError):
                t.replay(world, changed)
