"""Round-trip checks for switch timing, including a partial menu and a moving device."""

import json
import os
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from importlib.util import find_spec

from benchmarks.walking import read
from integrations.rua.assets import DEFAULT, MOUNTS
from integrations.rua.buttons import calibration as c
from integrations.rua.buttons import names, timing
from integrations.rua.buttons import requests as q
from rcl import RCLError, press_pair


class Timing(unittest.TestCase):
    def setUp(self):
        rows = read(c.OUT)
        try:
            self.tree = next(rows)["run"]["before"]
        finally:
            rows.close()
        self.tags = dict(zip(q.KEYS, q.COLORS, strict=True))
        for key, color in self.tags.items():
            self.tree["scene"]["objects"][key]["tags"] = [color]
        self.menu = q.choices(self.tree, timing.TEST.start)
        self.tagged = self.menu.tagged(self.tree, names.TAGS)

    def test_sparse_menu_and_reversed_presentation(self):
        sources = [q.WAIT, c.pair("ac", 480), c.pair("ac", 320), c.pair("bd", 480), "wait_ms(320)",
                   q.sequence("ac", 640, "right_first"), q.sequence("ad", 640, "left_first")]
        sparse = press_pair.offer(self.tree, sources)
        for view in (sparse, sparse.tagged(self.tree, names.TAGS), self.menu, self.tagged):
            split = view.timing(self.tree)
            times = split.durations(self.tree)
            self.assertEqual(split.durations(self.tree, reverse=True), times[::-1])
            if view in (sparse, sparse.tagged(self.tree, names.TAGS)):
                self.assertEqual(times, [q.WAIT, "hold_ms(480)", "hold_ms(320)", "wait_ms(320)", "hold_ms(640)"])
            programs = []
            for duration in times:
                options = split.pairs(duration, self.tree)
                self.assertEqual(options, split.pairs(duration, self.tree, reverse=True)[::-1])
                for pair in options or [None]:
                    program = split.bind(duration, pair, self.tree)
                    programs.append(program)
                    if pair is None:
                        self.assertEqual(program, duration)
                    elif pair.startswith("together"):
                        a, b = pair[9:-1].split(",")
                        self.assertEqual(split.bind(duration, f"together({b},{a})", self.tree), program)
            self.assertCountEqual(programs, [source for _, source in view.choices])

    def test_reject_wrong_timing_pair_or_snapshot(self):
        sparse = press_pair.offer(self.tree, [q.WAIT, c.pair("ac", 480), q.sequence("ac", 640, "right_first")])
        split = sparse.tagged(self.tree, ("@red", "@green")).timing(self.tree)
        h = "hold_ms(480)"
        pair = "together(@red,@green)"
        self.assertEqual(split.bind(h, pair, self.tree), c.pair("ac", 480))
        for when, choice in [(h, None), (q.WAIT, pair), ("wait_ms(480)", None), ("hold_ms(2880)", None),
                             ("hold_ms(640)", pair), (h, "then(@red,@green)"), (h, "together(a,c)"),
                             ("hold_ms(640)", "then(@red,@green)"), (h, "together(@red,@yellow)"),
                             (h, "together(@red,@green,480)"), (h, pair+"\n"+q.WAIT), (h, 0),
                             ("hold_ms(0480)", pair), ("hold_ms(480)"+q.WAIT, pair), (False, pair)]:
            with self.subTest(when=when, pair=choice), self.assertRaises(RCLError):
                split.bind(when, choice, self.tree)
        for rev in (0, None, "true"):
            with self.assertRaises(RCLError):
                split.durations(self.tree, reverse=rev)
            with self.assertRaises(RCLError):
                split.pairs(q.WAIT, self.tree, reverse=rev)
        changed = deepcopy(self.tree)
        changed["scene"]["objects"]["c"]["tags"] = ["lost"]
        for tree in (changed, dict(self.tree, snapshot="other")):
            with self.assertRaises(RCLError):
                split.durations(tree)
            with self.assertRaises(RCLError):
                split.pairs(h, tree)
            with self.assertRaises(RCLError):
                split.bind(h, pair, tree)
        wrong = replace(split.menu, choices=tuple(reversed(split.menu.choices)))
        with self.assertRaises(RCLError):
            replace(split, menu=wrong).bind(q.WAIT, None, self.tree)

    def test_do_not_infer_a_second_choice_or_act_on_changed_observations(self):
        def one(answers, snapshots, expected):
            calls = []

            def ask(role, prompt):
                self.assertEqual(json.loads(prompt)["request"], "Do this")
                calls.append(role)
                return next(answers)

            result = timing.choose(self.tagged, self.tree, lambda: next(snapshots), self.tags, "Do this",
                                   False, "timing", ask)
            self.assertEqual(calls, expected)
            return result

        for text, result in [(q.WAIT, q.WAIT), ("hold_ms(481)", None), ("", None), ("wait_ms(480)", None)]:
            self.assertEqual(one(iter([text]), iter([self.tree]*2), ["timing"]), result)
        answers = ["hold_ms(480)", "then(@green,@red)"]
        self.assertEqual(one(iter(answers), iter([self.tree]*2), ["timing", "pair"]),
                         q.sequence("ac", 480, "right_first"))
        stale = dict(self.tree, snapshot="changed")
        for snapshots in [[stale], [self.tree, stale]]:
            with self.assertRaises(RCLError) as failure:
                one(iter(answers), iter(snapshots), [])
            self.assertEqual(failure.exception.detail["code"], "STALE")

    def test_same_catalog_and_balanced_starts(self):
        cases = [timing.scenario(i) for i in timing.TEST]
        self.assertEqual(len(set(tuple(x["rails"]) for x in cases)), 24)
        self.assertEqual(len(set(tuple(x["colors"]) for x in cases)), 24)
        for module in (q, names, timing):
            old = {tuple(c["colors"]): c for c in map(module.scenario, module.DEV if module == timing else module.TEST)}
            for case in cases:
                other = old.get(tuple(case["colors"]))
                if other:
                    self.assertNotEqual(case["keys"], other["keys"])
                    self.assertNotEqual(case["rails"], other["rails"])
        colors = Counter(tuple(c["colors"][q.KEYS.index(k)] for k in c["keys"]) for c in cases)
        holds = Counter((c["keys"], c["hold"]) for c in cases)
        for counts in (colors, holds):
            self.assertEqual((len(counts), set(counts.values())), (12, {2}))
        self.assertEqual(len(set(names.schedule(64916, timing.MODES))), 48)
        for reverse in (False, True):
            message, _ = names.display(self.tree, self.menu, self.tags, "Do this", reverse, "tagged")
            seen = []
            self.assertIsNone(timing.choose(self.tagged, self.tree, lambda: self.tree, self.tags, "Do this",
                                            reverse, "tagged", lambda _, prompt: seen.append(prompt) or ""))
            self.assertEqual(seen, [message])
            self.assertEqual(timing.ROLES["tagged"], names.ROLE)


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with a rendering backend")
class Evidence(unittest.TestCase):
    def test_replay_both_calls_and_one_device_branch(self):
        from integrations.rua.buttons.device import Station

        station = Station(register=True)
        self.addCleanup(station.close)
        seed = timing.DEV.start
        row = timing.episode(station, None, seed)
        marks, _ = timing.inspect(row, seed, control=True)
        self.assertEqual(Counter(marks.values()), {"correct": 48})
        self.assertEqual(sum(len(x["turns"]) for x in row["answers"]), 60)
        self.assertEqual(len(row["branches"]), 4)
        q.replay(station, row)
        press = next(i for i, a in enumerate(row["answers"]) if len(a["turns"]) == 2)
        wait = next(i for i, a in enumerate(row["answers"]) if a["mode"] == "timing" and a["intent"] == "wait")
        for path, value in [((press, "turns", 0, "reply", "raw"), q.WAIT), ((press, "code"), None),
                            ((press, "turns", 1, "user"), "different"), ((press, "reverse"), 0),
                            ((press, "turns"), []), ((wait, "turns"), row["answers"][wait]["turns"]*2)]:
            copy = deepcopy(row)
            node = copy["answers"]
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                timing.inspect(copy, seed, control=True)
