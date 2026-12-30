"""The feedback cycle can alter guidance only on a complete development split."""

import unittest
from collections import Counter
from copy import deepcopy

from integrations.rua import rsi, rsi_confirm
from rcl import MockRobot, compile_rcl
from rcl.compact import expand


class ImprovementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = rsi.baseline()

    def test_reference_calls_only(self):
        trial = deepcopy(self.base)
        expected = rsi.propose(trial, set())
        for row in trial:
            row["result"]["generation"]["raw"] = "left.hand.move_mm(down,99999)"
        self.assertEqual(rsi.propose(trial, set()), expected)
        self.assertEqual(expected["shape"], "curl_pct+curl_pct")
        self.assertIn("parallel(left.hand.index.curl_pct(70),right.hand.middle.curl_pct(80))", expected["example"])
        self.assertNotIn("99999", expected["example"])
        next_case = rsi.propose(trial, {expected["shape"]})
        self.assertNotEqual(next_case["shape"], expected["shape"])
        with self.assertRaisesRegex(ValueError, "Development"):
            rsi.propose(trial[:-1], set())
        trial[0]["view"]["seed"] = rsi_confirm.SEEDS.start
        with self.assertRaisesRegex(ValueError, "Development"):
            rsi.propose(trial, set())

    def test_no_automatic_promotion_by_average(self):
        base = self.base
        revised = deepcopy(base)
        for r in revised:
            if not r["result"]["passed"]:
                r["result"]["passed"] = True
        self.assertTrue(rsi.evaluate(base, revised, base)["accept"])
        self.assertFalse(rsi.evaluate(base, base, base)["accept"])
        lost = deepcopy(revised)
        lost[0]["result"].update(passed=False, difference=dict(fields=["target"]))
        comparison = rsi.evaluate(base, lost, base)
        self.assertGreater(len(comparison["gained"]), len(comparison["lost"]))
        self.assertEqual(comparison["lost"], [rsi.DEV.start])
        self.assertFalse(comparison["accept"])
        for key, increase in (("input_tokens", 129), ("output_tokens", 4)):
            expensive = deepcopy(revised)
            for r in expensive:
                r["result"]["generation"][key] += increase
            self.assertFalse(rsi.evaluate(base, expensive, base)["accept"])
        revised[-1]["view"]["instruction"] = "A different request"
        with self.assertRaisesRegex(ValueError, "Views"):
            rsi.evaluate(base, revised, base)

    def test_only_timing_can_nominate_calls(self):
        trial = deepcopy(self.base)
        for r in trial:
            if rsi.issue(r["result"]) == "plan.group_width":
                r["result"]["difference"]["fields"] = ["ms"]
        self.assertIsNone(rsi.propose(trial, set()))

    def test_confirmation_design(self):
        seeds, task = rsi_confirm.SEEDS, rsi_confirm.task
        self.assertFalse(set(seeds).intersection(rsi.DEV))
        grid = Counter((task(i)["kind"], task(i)["timing"], task(i)["language"]) for i in seeds)
        self.assertEqual((len(grid), set(grid.values())), (32, {6}))
        # The dependency-free 0.1 fixture covers every hand and finger here.
        tree = MockRobot().observe()

        def calls(seed):
            source = task(seed)["source"]
            self.assertTrue(source.startswith("body.stand(2000ms)."))
            program = compile_rcl(expand(source.removeprefix("body.stand(2000ms)."), tree))
            return [a for g in program["steps"] for a in g["do"]]

        for i in seeds[::2]:
            self.assertNotIn("parallel(", task(i)["source"])
            self.assertIn("parallel(", task(i+1)["source"])
            self.assertEqual(calls(i), calls(i+1))
