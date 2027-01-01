"""A simultaneous command must move exactly the observed subset together."""

import json
import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.rua import move_groups as g
from integrations.rua.assets import DEFAULT, MOUNTS
from rcl import MockRobot, cues


class Conditions(unittest.TestCase):
    def test_same_menu_no_matter_which_part_was_measured(self):
        cases = [g.scenario("g1", seed) for seed in g.TEST]
        self.assertEqual(len({(*c["axes"], c["language"], c["distance"]) for c in cases}), len(cases))
        tree = MockRobot().observe()
        case = cases[0]
        menu = g.menu_for(tree, case)
        self.assertEqual(sorted(g.trials(case)),
                         sorted(product(g.probe.TAGS, g.plans.DIRECTIONS, (False, True), g.MODES)))
        for tag, way in product(g.probe.TAGS, g.plans.DIRECTIONS):
            text, _, choices = g.offer(case, menu, tag, way, False, "request")
            self.assertEqual(set(json.loads(text)), {"request", "available"})
            self.assertEqual(len(choices), 5)
            for a, b in product(g.probe.TAGS, repeat=2):
                readings = dict(zip(menu.paths, ([a], [b])))
                sample = dict(readings=readings, exposure="current")
                view = cues.observe(tree, menu.paths, menu.vocabulary, **sample)
                self.assertEqual(g.offer(case, menu, tag, way, True, "observed", view)[2], choices[::-1])
                self.assertEqual(len(g.offer(case, menu, tag, way, True, "direct", view)[2]), 7)
                with self.assertRaises(ValueError):
                    g.offer(case, menu, tag, way, True, "request", view)
                record, _ = g.select(tree, sample, menu, case, (tag, way, False, "request"))
                self.assertEqual(record["user"], text)
                self.assertEqual(record["selected"], g.expected(case, sample, tag, way)[0])

    def test_no_partial_program_from_a_bad_answer(self):
        case = g.scenario("h1", g.TEST.start)
        tree = MockRobot().observe()
        menu = g.menu_for(tree, case)
        sample = dict(readings={k: ["fell"] for k in menu.paths}, exposure="response")
        for answer in ("if_seen(rose).move_mm(forward,18,800ms)",
                       "each_seen(rose).move_mm(forward,18,800ms)\nskip()", "right.hand.move_mm(back,18,800ms)"):
            record, _ = g.select(tree, sample, menu, case, ("rose", "forward", False, "request"),
                                 recorded={"raw": answer})
            self.assertIsNone(record["code"])
            self.assertIsNone(record["selected"])


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with rendering")
class GroupBench(unittest.TestCase):
    def test_replay_and_reject_mid_move_lag_and_idle_drift(self):
        seeds = list(g.DEV)[:2]
        with g.moves.station("x5") as world, TemporaryDirectory() as tmp:
            rows = [g.episode(world, g.scenario("x5", seed), None) for seed in seeds]
            path = Path(tmp)/"groups.jsonl.gz"
            g.save(path, rows)
            report = g.audit(path, "x5", seeds, True, world)
            for mode in g.MODES:
                self.assertEqual(report[mode]["passed"], 16)
                self.assertEqual(report[mode]["both"], 8)
                self.assertEqual(report[mode]["together"], 4)
                self.assertEqual(report[mode]["none"], 4)
                self.assertEqual(report[mode]["single"], 8)
            for i, row in enumerate(rows):
                code = next(c for c in row["branches"] if c.startswith("parallel(" if not i else "left."))
                branch = deepcopy(row["branches"][code])
                case, first = row["case"], row["first"]
                outcome = g.tracking(first, code, branch, case)
                self.assertTrue(outcome["passed"])
                points = branch["trace"]["samples"]
                if i:
                    points[2]["positions_m"]["right.tool"][0] += .020
                    changed = g.tracking(first, code, branch, case)
                    self.assertGreater(changed["peak_idle_mm"], 15)
                else:
                    for frame in points[:-1]:
                        frame["positions_m"]["right.tool"] = g.moves.point(first["after"], "right.tool")
                    changed = g.tracking(first, code, branch, case)
                    self.assertGreater(changed["lag_ms"], 160)
                self.assertFalse(changed["passed"])
                points[-1]["positions_m"]["right.tool"][0] += .005
                with self.assertRaises(ValueError):
                    g.tracking(first, code, branch, case)
            row = rows[0]
            for key, value in (("mode", "other"), ("way", "other"), ("selected", "other"), ("user", "changed")):
                bad = deepcopy(row)
                bad["decisions"][0][key] = value
                with self.assertRaises(ValueError):
                    g.inspect(bad, row["case"], True)
            bad = deepcopy(row)
            bad["sample"]["readings"]["left.tool"] = []
            with self.assertRaises(ValueError):
                g.inspect(bad, row["case"], True)
