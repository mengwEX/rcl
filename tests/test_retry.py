"""The model cannot invoke the optimizer or change which preflight errors permit a retry."""

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from integrations.rua import call_examples, retry, targeting


class RetryTests(unittest.TestCase):
    def test_complete_development_decision(self):
        ledger = retry.train()
        self.assertEqual(ledger, retry.read_json(retry.POLICY))
        self.assertEqual(len({tuple(t["codes"]) for t in ledger["trials"]}), 64)
        self.assertEqual(retry.read_codes(retry.POLICY), ("SYNTAX",))
        self.assertEqual(ledger["baseline"]["motion"], 58)
        self.assertEqual(ledger["stats"]["motion"], 76)
        self.assertTrue(retry.cost(ledger["baseline"], ledger["stats"], (140, 124)))
        rows = list(retry.read(retry.TRAIN))
        self.assertEqual(retry.counts(rows, [])["calls"], 144)
        self.assertEqual(retry.counts(rows, retry.CODES)["calls"], 186)
        self.assertEqual(retry.counts(rows, ledger["selected"])["calls"], 165)
        self.assertFalse(retry.changes(rows, retry.CODES)["eligible"])
        self.assertTrue(retry.changes(rows, ledger["selected"])["eligible"])
        for r in rows:
            if r["runs"][retry.BASE]["plan"]["status"] != "rejected":
                result, second = retry.choose(r, ledger["selected"])
                self.assertFalse(second)
                self.assertIs(result, r["runs"][retry.BASE])

    def test_no_crossover_and_equal_instruction_counts(self):
        self.assertTrue(set(retry.SEEDS).isdisjoint(set(call_examples.SEEDS) | set(targeting.SEEDS)))
        tasks = [retry.case(s) for s in retry.SEEDS]
        counts = Counter((t["robot"], t["scene"], t["language"], t["kind"]) for t in tasks)
        self.assertEqual(len(counts), 48)
        self.assertEqual(set(counts.values()), {4})
        self.assertTrue(all(a["reference"] == b["reference"] for a, b in zip(tasks[::2], tasks[1::2])))
        with self.assertRaises(ValueError):
            retry.case(call_examples.SEEDS.start)

    def test_only_rejection_codes_can_be_loaded(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"policy.json"
            for item in [["STALE"], ["TIMEOUT"], ["SYNTAX", "SYNTAX"], ["LIMIT"], "SYNTAX", [1], None]:
                path.write_text(json.dumps({"selected": item}))
                with self.assertRaises(ValueError):
                    retry.read_codes(path)
            path.write_text(json.dumps({"selected": ["SYNTAX"], "source": "ignored", "prompt": "ignored"}))
            codes = retry.read_codes(path)
            self.assertEqual(codes, ("SYNTAX",))
            self.assertTrue(retry.route(dict(status="rejected", error={"code": "SYNTAX"}), codes))
            self.assertFalse(retry.route(dict(status="rejected", error={"code": "NO_TARGET"}), codes))
            self.assertFalse(retry.route(dict(status="different"), codes))
            self.assertFalse(retry.route(dict(status="rejected", side="reference", error={"code": "SYNTAX"}), codes))

    def test_cost_limits_are_inclusive_and_independent(self):
        base = dict(input_tokens=100, output_tokens=100)
        for a, b, expected in ((150, 130, True), (151, 100, False), (100, 131, False)):
            self.assertEqual(retry.cost(base, dict(input_tokens=a, output_tokens=b), (150, 130)), expected)
