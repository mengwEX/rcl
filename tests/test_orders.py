"""Reordering the same programs can change which resets pass even if totals happen to agree."""

import csv
import json
import unittest

from integrations.rua import orders, records

OK = orders.Trial("opening", True, True, True, False)
FAIL = OK._replace(passed=False, strict=False)
SKIP = FAIL._replace(eligible=False)


class OrderTests(unittest.TestCase):
    def test_outcomes_are_paired_by_reset_and_part(self):
        left = {(10, 0): OK, (10, 1): OK, (11, 0): OK._replace(passed=False), (11, 1): OK}
        right = {(11, 0): OK, (11, 1): OK, (10, 0): OK, (10, 1): FAIL._replace(incident=True)}
        counts, ids = orders.evaluate(left, right, 2)
        self.assertEqual((counts["forward"], counts["reverse"], counts["both"]), (1, 1, 0))
        self.assertEqual((counts["changed_trials"], counts["alternatives"]), (2, 2))
        self.assertEqual((ids["strict_both"], ids["incident_either"]), ([11], [10]))
        self.assertEqual((ids["forward_only"], ids["reverse_only"]), ([10], [11]))

    def test_no_mixed_starts_or_mismatched_trials(self):
        left = {(1, 0): OK, (2, 0): SKIP}
        counts, ids = orders.evaluate(left, left, 1)
        self.assertEqual((counts["resets"], counts["both"], ids["excluded"]), (1, 1, [2]))
        for other in ({(1, 0): OK}, {(1, 0): OK, (2, 0): FAIL},
                      {(1, 0): OK._replace(opening="other"), (2, 0): SKIP},
                      {(1, 0): OK._replace(strict=False), (2, 0): SKIP}):
            with self.assertRaises(ValueError):
                orders.evaluate(left, other, 1)
        with self.assertRaises(ValueError):
            orders.evaluate(left, left, 2)

    def test_public_development_pair_and_fixed_controls(self):
        self.assertTrue(set(orders.PAIRS) <= set(records.STUDIES))
        sheet, ledger = orders.build(["hands"], development=True)
        data = json.loads(ledger)
        self.assertEqual(data["split"], "development")
        row, = csv.DictReader(sheet.splitlines())
        self.assertEqual([int(row[k]) for k in ("resets", "forward", "reverse", "both")], [15, 9, 2, 1])
        self.assertEqual(len(data["pairs"][0]["both"]), 1)
        with self.assertRaises(ValueError):
            orders.build(["reselect"], development=True)
