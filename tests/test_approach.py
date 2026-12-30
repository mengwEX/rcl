"""Do not let a good aggregate hide new wall contacts or unpaired decisions."""

import unittest
from copy import deepcopy

from integrations.rua.navigation import approach


def example():
    rows = {k: [] for k in approach.ARMS}
    for arm, group in rows.items():
        for i in range(21):
            clean = arm == "arrival" or i >= 15
            first = dict(tree=dict(scene=dict(tick=0)), user_sha256="u", role_sha256="r", rgb="image",
                         generation=dict(raw="body.go(a)"))
            group.append(dict(seed=i//3, variant=i%3, method="tagged", instruction="test", turns=[first],
                              score=dict(strict=clean, exit=True),
                              outcome=dict(wall_ticks=int(not clean), terminated=False)))
    return rows


def evaluate(rows):
    scores = {}
    for arm, group in rows.items():
        scores[arm] = dict(strict=sum(r["score"]["strict"] for r in group),
                           all_strict=sum(all(r["score"]["strict"] for r in group[i:i+3])
                                          for i in range(0, len(group), 3)),
                           wall_episodes=sum(bool(r["outcome"]["wall_ticks"]) for r in group),
                           exit=sum(r["score"]["exit"] for r in group))
    return approach.compare(rows, scores)


class Approach(unittest.TestCase):
    def test_matched_resets(self):
        result = evaluate(example())
        self.assertTrue(result["supported"])
        self.assertEqual(result["complete"]["gained"], [0, 1, 2, 3, 4])
        self.assertFalse(result["exits"]["gained"])

    def test_first_response_and_contact(self):
        rows = example()
        altered = deepcopy(rows)
        altered["arrival"][0]["turns"][0]["generation"]["raw"] = "body.go(b)"
        self.assertFalse(evaluate(altered)["supported"])
        rows["heading"][0]["outcome"]["wall_ticks"] = 0
        rows["arrival"][0]["outcome"]["wall_ticks"] = 1
        rows["arrival"][0]["score"]["strict"] = False
        result = evaluate(rows)
        self.assertEqual(result["complete"]["gained"], [1, 2, 3, 4])
        self.assertEqual(result["new_walls"], [[0, 0]])
        self.assertFalse(result["supported"])

    def test_different_inputs_rejected(self):
        rows = example()
        rows["arrival"][8]["turns"][0]["rgb"] = "different"
        with self.assertRaisesRegex(ValueError, "Unpaired"):
            evaluate(rows)
