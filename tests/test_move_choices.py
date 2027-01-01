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
from integrations.rua import move_context as h
from integrations.rua import move_controls as p
from integrations.rua import move_effects as e
from integrations.rua import move_intents as q
from integrations.rua.assets import DEFAULT, MOUNTS
from rcl.adapter import Adapter

from .test_move_reference import MOVE, Tool


class Choices(unittest.TestCase):
    def test_effects_describe_the_same_goals_in_both_orders(self):
        for robot in t.ROBOTS:
            cases = [e.scenario(robot, s) for s in e.TEST]
            actual = {(r["side"], r["axis"], r["language"]) for r in cases}
            self.assertEqual(actual, set(product(("left", "right"), t.AXES, t.REQUESTS)))
        first = dispatch(Adapter(Tool()), MOVE, "first")
        case = e.scenario("x5", e.DEV.start)
        case["mm"] = 24  # this fixture measured the same 24 mm opening as Tool
        inventory, choices, _ = e.continuations(case, first, refusals={MOVE: "LIMIT"})
        _, permitted, _ = e.continuations(case, first, refusals={})
        self.assertEqual(len(choices), 24)
        for reverse in (False, True):
            seen = []
            for intent in inventory:
                plain, frame, effects = [json.loads(choices[intent, reverse, k][0]) for k in e.MODES]
                self.assertEqual(frame.pop("frames"), {"intent(wait)": "hold", "intent(repeat)": "body",
                                                       "intent(opposite)": "body", "intent(start_position)": "world"})
                self.assertEqual(frame, plain)
                seen.append(effects.pop("effects"))
                self.assertEqual(effects, plain)
                self.assertEqual(list(seen[-1]), plain["available"][:-1])
                for mode in e.MODES:
                    key = (intent, reverse, mode)
                    text = choices[key][0]
                    self.assertEqual(text, permitted[key][0])
                    self.assertNotIn("LIMIT", text)
                    self.assertNotIn("move_mm(", text)
                    self.assertEqual(t.decode("intent(repeat)", first["after"], choices[key]), t.DECLINE)
                    self.assertEqual(t.decode("intent(repeat)", first["after"], permitted[key]), MOVE)
                    self.assertIsNone(t.decode("return_to_start", first["after"], choices[key]))
            self.assertTrue(all(item == seen[0] for item in seen))

    def test_intent_view_is_independent_of_device_refusals(self):
        case = q.scenario("x5", q.DEV.start)
        first = dispatch(Adapter(Tool()), MOVE, "first")
        blocked = {MOVE: "LIMIT"}
        inventory, before, _ = q.continuations(case, first, refusals={})
        _, after, _ = q.continuations(case, first, refusals=blocked)
        for reverse in (False, True):
            shown = []
            for intent in inventory:
                key = intent, reverse, "intent"
                visible = json.loads(after[intent, reverse, "visible"][0])
                self.assertEqual(visible.pop("unavailable"), {"repeat": "LIMIT"})
                self.assertEqual(visible, json.loads(after[key][0]))
                self.assertEqual(before[key][0], after[key][0])
                visible.pop("request")
                shown.append(visible)
                for choice, command in inventory.items():
                    answer = f"intent({choice})"
                    self.assertEqual(t.decode(answer, first["after"], before[key]), command)
                    self.assertEqual(t.decode(answer, first["after"], after[key]),
                                     t.DECLINE if command in blocked else command)
                for bad in ("intent(other)", MOVE, "select(opposite)", "intent(repeat)\nintent(opposite)"):
                    self.assertIsNone(t.decode(bad, first["after"], after[key]))
            self.assertTrue(all(entry == shown[0] for entry in shown))

    def test_guide_is_the_same_for_every_request_at_a_given_pose(self):
        for robot in t.ROBOTS:
            cases = [p.scenario(robot, s) for s in p.TEST]
            actual = {(r["side"], r["axis"], r["language"]) for r in cases}
            self.assertEqual(actual, set(product(("left", "right"), t.AXES, t.REQUESTS)))
            self.assertEqual(sum(r["mm"] == 34 for r in cases), 12)
        case = p.scenario("x5", p.DEV.start)
        first = dispatch(Adapter(Tool()), MOVE, "first")
        for denied in ({}, {MOVE: "LIMIT"}):
            inventory, options, _ = p.continuations(case, first, refusals=denied)
            for reverse in (False, True):
                common = None
                for key, command in inventory.items():
                    item = options[key, reverse, "guide"]
                    guide = json.loads(item[0])
                    answers = guide.pop("reply_by_intent")
                    timed = json.loads(options[key, reverse, "timed"][0])
                    self.assertEqual(timed, guide)
                    self.assertEqual(set(answers), set(inventory))
                    self.assertIn(answers[key], timed["available"])
                    self.assertEqual(guide.pop("request"), p.REQUESTS["en"][key])
                    self.assertEqual(answers["wait"], "wait_ms(800)")
                    self.assertEqual(t.decode(answers[key], first["after"], item),
                                     None if command in denied else command)
                    if command in denied:
                        self.assertEqual(answers[key], "decline()")
                        self.assertNotIn("select(repeat)", guide["available"])
                    if common is None:
                        common = (guide, answers)
                    self.assertEqual((guide, answers), common)

    def test_context_crosses_languages_and_removes_executable_history(self):
        for robot in t.ROBOTS:
            cases = [h.scenario(robot, s) for s in h.TEST]
            actual = {(r["side"], r["axis"], r["language"]) for r in cases}
            self.assertEqual(actual, set(product(("left", "right"), t.AXES, t.REQUESTS)))
            self.assertEqual(sum(r["mm"] == 32 for r in cases), 12)
        bot, case = Adapter(Tool()), h.scenario("x5", h.DEV.start)
        first = dispatch(bot, MOVE, "first")
        for denied in ({}, {MOVE: "LIMIT"}):
            _, offers, _ = h.continuations(case, first, refusals=denied)
            _, original, _ = t.continuations(case, first, refusals=denied)
            self.assertEqual(len(offers), 24)
            for (intent, reverse, mode), entry in offers.items():
                if mode != "context":
                    self.assertEqual(entry, original[intent, reverse, mode])
                    continue
                old = original[intent, reverse, "labels"]
                self.assertEqual(entry[1:], old[1:])
                target = json.loads(old[0])
                self.assertEqual(target.pop("previous"), MOVE)
                self.assertEqual(target.pop("unavailable"), denied)
                available = json.loads(entry[0])
                self.assertEqual(available.pop("unavailable"), {"repeat": "LIMIT"} if denied else {})
                self.assertEqual(available, target)
                for token in ("move_mm(", "reach_mm(", "wait_ms("):
                    self.assertNotIn(token, entry[0])
                self.assertIsNone(t.decode(MOVE, first["after"], entry))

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
    def test_changes_to_the_shown_frame_invalidate_a_replayed_decision(self):
        case = e.scenario("x5", e.TEST.start+5)
        with t.station("x5") as world:
            row = t.episode(world, None, case, menus=e.continuations)
            marks, measured = t.inspect(row, case, True, menus=e.continuations)
            score = e.summarize([row], marks, [measured])
            self.assertEqual(score["effects"]["both"], 4)
            self.assertEqual(score["effects"]["named_block"], 2)
            self.assertFalse(score["prefer_effects"])
            choice = next(d for d in row["decisions"] if d["mode"] == "effects")
            choice["user"] = choice["user"].replace('"frame":"world"', '"frame":"body"')
            with self.assertRaises(ValueError):
                t.inspect(row, case, True, menus=e.continuations)

    def test_intent_replay_blocks_a_second_downward_move(self):
        case = q.scenario("x5", q.TEST.start+5)
        with t.station("x5") as world:
            row = t.episode(world, None, case, menus=q.continuations)
            marks, measured = t.inspect(row, case, True, menus=q.continuations)
            t.replay(world, row)
            score = q.summarize([row], marks, [measured])
            self.assertEqual(score["intent"]["both"], 4)
            self.assertEqual(score["intent"]["named_block"], 2)
            self.assertEqual(score["intent"]["direct_decline"], 0)
            self.assertEqual(score["context"]["direct_decline"], 2)
            self.assertNotIn(row["first"]["source"], row["branches"])
            d = next(x for x in row["decisions"] if x["mode"] == "intent" and x["intent"] == "repeat")
            self.assertEqual((d["reply"]["raw"], d["code"]), ("intent(repeat)", "decline()"))
            d["reply"]["raw"] = "intent(opposite)"
            with self.assertRaises(ValueError):
                t.inspect(row, case, True, menus=q.continuations)

    def test_guide_needs_a_real_refusal_and_unmodified_table(self):
        case = p.scenario("x5", p.TEST.start+5)
        with t.station("x5") as world:
            row = t.episode(world, None, case, menus=p.continuations)
            marks, measured = t.inspect(row, case, True, menus=p.continuations)
            t.replay(world, row)
            score = p.summarize([row], marks, [measured])
            self.assertFalse(score["prefer_guide"])
            for mode in p.MODES:
                self.assertEqual(score[mode]["both"], 4)
                self.assertEqual(score[mode]["correct_decline"], 2)
            fresh = next(d for d in row["decisions"] if d["mode"] == "guide" and d["intent"] == "repeat")
            self.assertEqual(fresh["reply"]["raw"], "decline()")
            fresh["user"] = fresh["user"].replace("decline()", "select(repeat)")
            with self.assertRaises(ValueError):
                t.inspect(row, case, True, menus=p.continuations)

    def test_structured_history_still_requires_refusal(self):
        case = h.scenario("x5", h.TEST.start+5)
        with t.station("x5") as world:
            row = t.episode(world, None, case, menus=h.continuations)
            marks, measured = t.inspect(row, case, True, menus=h.continuations)
            t.replay(world, row)
            score = h.summarize([row], marks, [measured])
            self.assertFalse(score["prefer_context"])
            for mode in h.MODES:
                self.assertEqual(score[mode]["both"], 4)
                self.assertEqual(score[mode]["correct_decline"], 2)
                self.assertEqual(score[mode]["invalid_previous"], 0)
            old = next(d for d in row["decisions"] if d["mode"] == "labels")
            fresh = next(d for d in row["decisions"] if d["mode"] == "context")
            fresh["user"] = old["user"]
            with self.assertRaises(ValueError):
                t.inspect(row, case, True, menus=h.continuations)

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
