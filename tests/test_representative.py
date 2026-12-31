"""The headline comparison uses whole resets, even when each order has the same total."""

import unittest
from collections import Counter

from integrations.rua import orders, representative


class RepresentativeTests(unittest.TestCase):
    def test_order_intersection_and_unchanged_input(self):
        ok = orders.Trial("same view", True, True, True, False)
        arms = {k: {(seed, part): ok for seed in (11, 12, 13) for part in range(4)}
                for pair in orders.PAIRS["frames"] for k in pair}
        miss = ok._replace(passed=False, strict=False)
        arms["map_rows"][11, 1] = arms["map_rows_back"][12, 1] = miss
        arms["per_frame"][12, 3] = arms["per_frame_back"][13, 0] = miss
        row = representative.compare("frames", "h1", arms, Counter())
        self.assertEqual((row["before"], row["after"], row["trials_per_guide"]), (1, 1, 8))
        self.assertEqual((row["gained_ids"], row["lost_ids"]), ("11", "13"))

        for method in ("per_frame", "per_frame_back"):
            # Mismatched across guides or within one guide.
            arms[method][11, 3] = ok._replace(opening="another view")
        with self.assertRaises(ValueError):
            representative.compare("frames", "h1", arms, Counter())
        arms["per_frame"][11, 3] = ok
        with self.assertRaises(ValueError):
            representative.compare("frames", "h1", arms, Counter())

    def test_exact_rule_and_unreversed_alternatives(self):
        row, = representative.rows("signatures", development=True)
        self.assertEqual(row["requires"], "strict_exact_rule")
        self.assertEqual((row["before"], row["after"], row["gained"], row["lost"]), (3, 7, 6, 2))
        row, = representative.rows("delayed", development=True)
        self.assertEqual((row["trials_per_guide"], row["resets"], row["before"], row["after"]), (3, 6, 0, 4))
        self.assertEqual(row["stops_seen_before"], "")

    def test_stop_denominator_is_messages_across_both_orders(self):
        row, = representative.rows("updates", development=True)
        self.assertEqual((row["resets"], row["before"], row["after"], row["lost_ids"]), (32, 1, 16, "46108"))
        self.assertEqual((row["stops_seen_before"], row["moves_after_stop_before"]), (64, 23))
        self.assertEqual((row["stops_seen_after"], row["moves_after_stop_after"]), (64, 5))
