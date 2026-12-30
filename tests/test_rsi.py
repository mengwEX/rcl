"""The feedback cycle can alter guidance only on a complete development split."""

import json
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from integrations.rua import repair, report, rsi, rsi_confirm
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

    def test_resume_checks_frozen_inputs_and_a_complete_prefix(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            roles = {"original": "one", "selected": "two"}
            views = [dict(seed=s, instruction="a") for s in range(3)]
            for name, values in [("roles.json", roles), ("views.json", views)]:
                rsi.save(path/name, values)
            data = {name: dict(raw="x", input_tokens=10, output_tokens=2, seconds=1) for name in roles}
            self.assertEqual(rsi.completed(path, roles, views), 0)
            rsi.save(path/"0.json", data)
            self.assertEqual(rsi.completed(path, roles, views), 1)
            with self.assertRaisesRegex(ValueError, "different"):
                rsi.completed(path, dict(roles, selected="new"), views)
            with self.assertRaisesRegex(ValueError, "different"):
                rsi.completed(path, roles, views[::-1])
            rsi.save(path/"2.json", data)
            with self.assertRaisesRegex(ValueError, "Gap"):
                rsi.completed(path, roles, views)
            rsi.save(path/"1.json", {"original": data["original"]})
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                rsi.completed(path, roles, views)
            with self.assertRaises(FileExistsError):
                rsi.save(path/"0.json", data)

    def test_public_development_decisions(self):
        from argparse import Namespace
        args = Namespace(root=rsi.ROOT)
        ledger = rsi.dev_rounds(args)
        self.assertEqual(ledger["selected"], rsi.BASE)
        self.assertEqual([r["stats"]["passed"] for r in ledger["rounds"]], [109, 119])
        self.assertEqual(ledger["rounds"][1]["lost"], [2298])
        proposal = rsi.wording(args)
        self.assertTrue(proposal["accept"])
        self.assertEqual(proposal["lost"], [])
        self.assertEqual(proposal["stats"]["outcomes"], {"pass": 117, "reject.SYNTAX": 3})

    def test_repair_prompt_never_contains_a_reference(self):
        for seed in repair.SEEDS[::2]:
            a, b = repair.case(seed), repair.case(seed+1)
            self.assertEqual(a["draft"], b["draft"])
            self.assertNotEqual(a["instruction"], b["instruction"])
            self.assertEqual(a["reference"], a["flat"])
            self.assertNotEqual(b["reference"], b["flat"])
            view = dict(b, signatures=["body.stand()"], plain={"status": "rejected"},
                        diagnostic={"status": "rejected", "diagnostic": {"rule": "PARALLEL_WIDTH"}})
            first, second = [json.loads(repair.messages(view, k)[1]["content"][0]["text"])
                             for k in repair.CARDS]
            self.assertEqual(set(first), {"instruction", "draft", "signatures", "check"})
            self.assertEqual(second["check"].pop("diagnostic"), {"rule": "PARALLEL_WIDTH"})
            self.assertEqual(first, second)

    def test_held_out_sources_and_mistakes_are_preserved(self):
        rows = list(rsi.read(rsi.ROOT/"confirmation.jsonl.gz"))
        note = rsi.read_json(rsi.ROOT/"wording.json")
        confirmation, csv = rsi_confirm.summarize(rows, note["card_sha256"])
        self.assertFalse(confirmation["recommend"])
        self.assertEqual(csv, (rsi.ROOT/"confirmation.csv").read_text())
        self.assertEqual(len(confirmation["h1hand"]["losses"]), 7)
        self.assertEqual(confirmation["g1"]["gains"], [4876])
        rows[-1]["runs"]["g1"]["selected"]["generation"]["raw"] += " "
        with self.assertRaisesRegex(ValueError, "exact original"):
            rsi_confirm.summarize(rows, note["card_sha256"])

    def test_repair_draft_in_guide_matches_recording(self):
        from .test_contract import blocks
        self.assertEqual(blocks("docs/RSI.md", "rclc"), [repair.case(repair.SEEDS.start)["draft"]])
        cases = list(rsi.read(rsi.HERE/"repair.jsonl.gz"))
        self.assertEqual(report.table(list(repair.summary(cases))), (rsi.HERE/"repair.csv").read_text())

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
