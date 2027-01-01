"""Conditional movement, scope rejection and independent wait measurements."""

import json
import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.rua import move_cues as c
from integrations.rua.assets import DEFAULT, MOUNTS


class Cues(unittest.TestCase):
    def test_crossed_requests_and_single_source_of_condition(self):
        for robot in c.moves.ROBOTS:
            cases = [c.scenario(robot, seed) for seed in c.TEST]
            factors = ("side", "axis", "language", "advance")
            self.assertEqual({tuple(t[k] for k in factors) for t in cases},
                             set(product(("left", "right"), ("up", "down"), ("en", "zh"), (18, 22))))
            for case in cases:
                self.assertEqual(set(c.trials(case)), set(product(c.TAGS, c.MODES, (False, True))))

                def tree(z):
                    sites = {p: {"position_m": [0, 0, z]} for p in c.paths(case)}
                    return {"scene": {"tick": 2, "sites": sites}}

                for dz, expected in [(.012, ["rose"]), (-.012, ["fell"]), (.011, [])]:
                    frame = {"before": tree(0), "after": tree(dz)}
                    sample = c.reading(case, frame, "dummy")
                    for labels in sample["readings"].values():
                        self.assertEqual(labels, expected)
                    if expected:
                        with self.assertRaises(ValueError):
                            c.expected(case, sample, expected[0])
                    else:
                        self.assertEqual(c.expected(case, sample, "fell"), c.SKIP)


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with a rendering backend")
class RealCues(unittest.TestCase):
    def test_replay_tracks_both_peers_and_checks_replies(self):
        seed = c.TEST.start
        case = c.scenario("x5", seed)
        wait = c.moves.WAIT
        with c.moves.station("x5") as world, TemporaryDirectory() as tmp:
            control = c.episode(world, case, None)
            path = Path(tmp)/"trace.jsonl.gz"
            c.save(path, [control])
            scores = c.audit(path, "x5", [seed], True, world)
            self.assertEqual(scores["holds"], 1)
            self.assertEqual(scores["physical_branches"], 2)
            for mode in (*c.MODES, "guarded"):
                self.assertEqual(scores[mode]["both"], 2)
            for keys, bad in [(("sample", "readings", "left.tool"), []), (("decisions", 0, "guarded"), c.SKIP),
                              (("decisions", 1, "reply", "raw"), "other"),
                              (("branches", wait, "trace", "before"), "other"),
                              (("branches", wait, "trace", "samples", 0, "tick"), 0),
                              (("branches", wait, "trace", "samples", -1, "positions_m", "right.tool"), [0]*3)]:
                with self.subTest(change=keys):
                    wrong = deepcopy(control)
                    node = wrong
                    for key in keys[:-1]:
                        node = node[key]
                    node[keys[-1]] = bad
                    with self.assertRaises(ValueError):
                        c.inspect(wrong, case, True)
            altered = deepcopy(control)
            altered["branches"][wait]["trace"]["samples"][1]["positions_m"]["right.tool"][1] += .1
            path = Path(tmp)/"changed.jsonl.gz"
            c.save(path, [altered])
            self.assertEqual(c.audit(path, "x5", [seed], True)["direct"]["skipped"], 0)
            with self.assertRaisesRegex(ValueError, "Physical replay"):
                c.audit(path, "x5", [seed], True, world)

    def test_substitute_is_blocked_without_credit(self):
        seed = c.TEST.start
        case = c.scenario("x5", seed)

        def operator(role, prompt, image):
            offered = json.loads(prompt)["available"]
            # Always select the observed rise even when asked for a fall.
            line = next(s for s in offered if s.startswith(("left.", "if_seen(rose)")))
            return {"raw": line, "seconds": 1, "input_tokens": 10, "output_tokens": 3}

        with c.moves.station("x5") as world, TemporaryDirectory() as tmp:
            row = c.episode(world, case, operator)
            path = Path(tmp)/"trace.jsonl.gz"
            c.save(path, [row])
            score = c.audit(path, "x5", [seed], False, world)
            self.assertEqual(score["conditional"]["moved_on_absence"], 2)
            self.assertEqual(score["guarded"]["moved_on_absence"], 0)
            self.assertEqual(score["guarded"]["refused"], 2)
            self.assertEqual(score["guarded"]["skipped"], 0)
            self.assertEqual(score["guarded"]["passed"], 2)
            self.assertEqual(score["guarded"]["matched"], 2)
            self.assertEqual(score["vs_direct"]["guarded"]["gains"], 0)
            self.assertEqual(score["physical_branches"], 2)
