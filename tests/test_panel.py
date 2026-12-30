"""The light schedule must actually force a second observation."""

import unittest
from collections import Counter

from integrations.rua.switch import panel
from integrations.rua.switch.calibration import CODES
from integrations.rua.switch.signals import TICK, score, windows


class PanelTests(unittest.TestCase):
    def test_no_initial_branch_information_and_balanced_durations(self):
        for seeds in (panel.DEV, panel.TEST):
            counts = Counter()
            for seed in seeds:
                for frame in ("live", "stale", "gray"):
                    for tick in (0, 299, 300, 599, 600, 999):
                        a, b = (panel.lights(seed, v, tick, frame) for v in (0, 1))
                        if frame == "live" and 300 <= tick < 600:
                            self.assertTrue(all(u != v for u, v in zip(a, b)))
                        else:
                            self.assertEqual(a, b)
                for branch in (0, 1):
                    colors, mapping, _ = panel.assignment(seed, branch)
                    counts[tuple(mapping[c] for c in colors)] += 1
            self.assertEqual(counts, {k: len(seeds)//8 for k in CODES})

    def test_required_contact_and_release_are_independent_of_duration(self):
        t = dict(ticks=1000, head_min_m=1.58, door_max_rad=.01, terminated=False, truncated=True,
                 hand_contact=[False]*1001, lever_rad=[0.]*1001)
        t["lever_rad"][95:115] = [.8]+[.5]*19
        self.assertEqual(windows(t["lever_rad"]), [(95, 115)])
        self.assertFalse(score(t, [20*TICK])["strict"])
        t["hand_contact"][95] = True
        self.assertTrue(score(t, [400])["strict"])
        t["lever_rad"][124] = .36
        self.assertFalse(score(t, [400])["strict"])
        t["lever_rad"][124] = 0
        t["head_min_m"] = 1.54
        self.assertFalse(score(t, [400])["strict"])
