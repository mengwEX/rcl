"""Proposed relaxations stay inside the development diagnostic until they preserve intent."""

import unittest

from integrations.rua.switch import spacing
from rcl import RCLError


class SpacingTests(unittest.TestCase):
    def test_one_change_at_a_time_and_no_other_coercion(self):
        old = "select(1,2,1,2)"
        for mode in spacing.MODES:
            self.assertEqual(spacing.spelling(old, mode), old)
            self.assertEqual(spacing.spelling("select(1, 2,1, 2)", mode) == old, mode in ("spaces", "both"))
            self.assertEqual(spacing.spelling("1,2,1,2", mode) == old, mode in ("bare", "both"))
            self.assertEqual(spacing.spelling("1 , 2, 1,2", mode) == old, mode == "both")
            for invalid in ("select(1,2,1,2) wait_remaining()", "1,2,1,2\n1,2", "01,2,1,2",
                            "select(1,\t2,1,2)", "select(1,2,0,2)", "1 2 1 2", "1,+2,1,2"):
                self.assertEqual(spacing.spelling(invalid, mode), invalid)
        with self.assertRaises(RCLError):
            spacing.spelling("1," + " "*16384 + "2", "both")

    def test_development_comparison_keeps_the_previous_valid_bindings(self):
        _, cases = spacing.attempts(spacing.ROOT)
        self.assertEqual(len(cases), 40)
        counts = [sum(bool(choices[m]["source"]) for _, choices, _ in cases) for m in spacing.MODES]
        self.assertEqual(counts, [9, 14, 30, 35])
        for row, choices, source in cases:
            self.assertEqual(choices["original"]["source"], row["turns"][2]["bound"])
            if choices["original"]["source"]:
                self.assertEqual({v["source"] for v in choices.values()}, {source})
