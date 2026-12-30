"""Paired accounting must not pool alternatives, drop regressions or count development cases."""

import csv
import json
import unittest
from dataclasses import replace

from integrations.rua import records, scorecard


def sample(variant, passed, *, eligible=True, incident=False):
    return scorecard.Episode("Pick "+str(variant), eligible, passed, passed, incident, 1, 100, 11, 0)


class PairedAccounting(unittest.TestCase):
    def test_registered_contrasts(self):
        self.assertEqual(set(records.STUDIES), set(scorecard.CONTRASTS))
        self.assertEqual(len(records.STUDIES), len(set(records.STUDIES)))
        for study, pairs in scorecard.CONTRASTS.items():
            self.assertTrue(pairs or study == "refined")
            self.assertEqual(len(pairs), len(set(pairs)))

    def test_push_counts_match_published_data(self):
        lines, raw = scorecard.build(("push",))
        rows = list(csv.DictReader(lines.splitlines()))
        self.assertEqual(len(rows), 4)
        row = next(r for r in rows if r["context"] == "h1" and r["candidate"] == "calibrated")
        self.assertEqual([int(row[k]) for k in ("resets", "a_complete", "b_complete", "gained", "lost")],
                         [64, 19, 20, 15, 14])
        compare = json.loads(raw)["comparisons"][rows.index(row)]
        self.assertTrue(set(compare["primary"]["lost"]).isdisjoint(compare["primary"]["gained"]))

    def test_count_complete_sets_and_individual_incidents_separately(self):
        a = {(s, branch): sample(branch, s == 7 or branch != 0, incident=branch == 1)
             for s in (7, 8, 9) for branch in range(4)}
        b = {k: replace(r, strict=True, primary=True, incident=k[1] == 2) for k, r in reversed(list(a.items()))}
        line, data = scorecard.compare("echo", "h1", "", {"x": a, "y": b}, "x", "y")
        self.assertEqual([line[k] for k in ("resets", "a_complete", "b_complete", "a_strict", "b_strict")],
                         [3, 1, 3, 10, 12])
        self.assertEqual(data["primary"]["gained"], [8, 9])
        self.assertEqual(line["new_affected_resets"], 0)
        self.assertEqual(data["new_cases"], [[7, 2], [8, 2], [9, 2]])
        del a[7, 3]
        with self.assertRaises(ValueError):
            scorecard.compare("echo", "h1", "", {"x": a, "y": b}, "x", "y")
        with self.assertRaises(ValueError):
            scorecard.resets(a, 4)

    def test_eligibility_and_prompt_pairing(self):
        a = {(5, "stack"): sample(0, True), (10, "swap"): sample(1, False, eligible=False)}
        b = dict(a)
        b[10, "swap"] = sample(1, True, eligible=False)
        line, _ = scorecard.compare("table", "stack", "", {"x": a, "y": b}, "x", "y")
        self.assertEqual([line[k] for k in ("resets", "excluded", "gained", "b_calls")], [1, 1, 0, 1])
        b[5, "stack"] = sample(1, True)
        with self.assertRaises(ValueError):
            scorecard.compare("table", "stack", "", {"x": a, "y": b}, "x", "y")
