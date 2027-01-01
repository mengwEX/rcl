"""Paired switch readings, menu symmetry, and per-order error accounting."""

import json
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from itertools import product

from benchmarks.walking import read
from integrations.rua.buttons import calibration as c
from integrations.rua.buttons import requests as t
from rcl import RCLError


class Requests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stream = read(c.OUT)
        try:
            cls.tree = next(stream)["run"]["before"]
        finally:
            stream.close()
        cls.seed = t.TEST.start
        cls.case = t.scenario(cls.seed)
        cls.menu = t.choices(cls.tree, cls.seed)

    def test_full_matrix_without_color_leakage(self):
        cases = [t.scenario(seed) for seed in t.TEST]
        self.assertEqual(len({tuple(r["colors"]) for r in cases}), 24)
        self.assertEqual(len({tuple(r["rails"]) for r in cases}), 24)
        colors = Counter(tuple(r["colors"][t.KEYS.index(key)] for key in r["keys"]) for r in cases)
        self.assertEqual((len(colors), set(colors.values())), (12, {2}))
        pairs = Counter((r["keys"], r["hold"]) for r in cases)
        self.assertEqual((len(pairs), set(pairs.values())), (12, {2}))
        self.assertEqual(len(self.menu.choices), 37)
        self.assertEqual(len(set(t.schedule(self.seed))), 32)
        for language, intent, _, mode in t.schedule(self.seed):
            def options(reversed_):
                state = json.loads(t.prompt(self.case, self.menu, language, intent, reversed_, mode))
                self.assertEqual(set(state), {"request", "available", "left_to_right"})
                self.assertEqual(state["left_to_right"], list(t.KEYS))
                return state["available"]
            self.assertEqual(options(True), options(False)[::-1])
        for label, literal in self.menu.choices:
            self.assertEqual(t.bind(self.menu, label, self.tree, "short"), literal)
            self.assertEqual(t.bind(self.menu, literal, self.tree, "calls"), literal)
        self.assertIsNone(t.bind(self.menu, "then(b,d,320)", self.tree, "calls"))
        self.assertIsNone(t.bind(self.menu, "finish()", self.tree, "short"))

    def test_deceptive_press_and_unverified_wait(self):
        stats = dict(passed=True, skew_ms=0)
        case = dict(self.case, keys="ad", hold=320)
        a, d = ("a", 1000, 1320, 320), ("d", 1000, 1320, 320)
        self.assertEqual(t.classify(case, "wait", (stats, [])), "correct")
        self.assertEqual(t.classify(case, "wait", (stats, [a, d])), "unwanted_press")
        self.assertEqual(t.classify(case, "wait", None), "invalid")
        self.assertEqual(t.classify(case, "together", (stats, [])), "unwanted_wait")
        self.assertEqual(t.classify(case, "left_first", (stats, [a, d])), "order")
        self.assertEqual(t.classify(case, "together", (stats, [a, d])), "correct")
        self.assertEqual(t.classify(case, "together", (dict(stats, passed=False), [a, d])), "fault")
        self.assertEqual(t.classify(case, "together", (stats, [a])), "keys")
        self.assertEqual(t.classify(dict(case, hold=480), "together", (stats, [a, d])), "duration")
        later = ("d", 2800, 3120, 320)
        self.assertEqual(t.classify(case, "left_first", (dict(stats, skew_ms=None), [a, later])), "correct")
        self.assertEqual(t.classify(case, "right_first", (dict(stats, skew_ms=None), [a, later])), "order")

    def test_valid_averages_do_not_erase_new_press_on_wait(self):
        scores = {q: "correct" for q in t.schedule(self.seed)}
        reply = dict(seconds=.4, input_tokens=20, output_tokens=4)
        rows = [dict(case=self.case, rgb_sha256="a"*64, branches=[t.WAIT],
                     answers=[dict(mode=mode, reply=reply) for mode in t.MODES])]
        for language, intent in product(t.LANGUAGES, t.INTENTS[:2]):
            scores[language, intent, True, "calls"] = "invalid"
        strong = t.summarize(rows, [(scores, {})])
        self.assertEqual(strong["generations"], 32)
        self.assertTrue(strong["comparison"]["eligible"])
        scores["zh", "wait", False, "short"] = "unwanted_press"
        weak = t.summarize(rows, [(scores, {})])
        self.assertEqual(weak["short"]["both"], 7)
        self.assertEqual(weak["comparison"]["new_presses_after_wait"], 1)
        self.assertFalse(weak["comparison"]["eligible"])

    def test_tampered_labels_do_not_bind(self):
        choices = list(self.menu.choices)
        choices[0] = ("injected()", choices[0][1])
        with self.assertRaises(RCLError):
            replace(self.menu, choices=tuple(choices)).bind("injected()", self.tree)
        alternative = deepcopy(self.tree)
        alternative["scene"]["objects"]["a"]["position_m"][0] += .001
        with self.assertRaises(RCLError):
            self.menu.bind(t.WAIT, alternative)
