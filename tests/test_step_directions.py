"""A relative menu changes the spelling of the offer. Its motion set stays explicit."""

import unittest
from itertools import product

from benchmarks.walking import dispatch
from integrations.rua import step_directions as t
from integrations.rua import walking as w
from rcl import RCLError, peers
from rcl.adapter import Adapter
from rcl.step_reference import Landing, from_landing

from .test_landing import SOURCE
from .test_step_reference import BothWays
from .test_walking import stable


class Directions(unittest.TestCase):
    def test_no_snapshot_reuse_across_replay_or_another_branch(self):
        live = {}
        host = Adapter(BothWays())
        archived = dispatch(host, SOURCE, "pair", live=live)
        self.assertEqual(live["after"], host.observe())
        self.assertNotEqual(live["after"]["snapshot"], archived["after"]["snapshot"])
        for pair in (live, archived):
            point = from_landing(pair["before"], SOURCE, pair["receipt"], pair["after"], request_id="pair")
            self.assertEqual(point.foot, "left.foot")
            point.offer(pair["after"], [SOURCE])
        with self.assertRaises(RCLError):
            point.offer(host.observe(), [SOURCE])

    def test_all_five_conditions_pair_the_same_foot_and_direction(self):
        tree = stable()
        cells = set()
        for seed in t.TEST:
            case = t.scenario(seed)
            cells.add(tuple(case[k] for k in ("side", "direction", "language", "wording", "mm")))
            plan = list(t.schedule(case))
            self.assertEqual(len(plan), 50)
            self.assertEqual(set(plan), set(product(w.CHANGES, (False, True), t.METHODS)))
            # A synthetic reference isolates the display test from the landing tests.
            landing = Landing(case["side"]+".foot", case["direction"], case["mm"]/1000, peers._encode(tree))
            menus = t.menus(tree, landing)
            for reverse in (False, True):
                for suffix, size in (("", 13), ("_fixed", 5)):
                    names, codes = menus[reverse, "peers"+suffix]
                    roles, same = menus[reverse, "relative"+suffix]
                    self.assertEqual(codes, same)
                    self.assertEqual(codes, menus[not reverse, "peers"+suffix][1][::-1])
                    self.assertEqual(len(codes), size)
                    self.assertEqual(codes[0 if reverse else -1], w.WAIT)
                    for change in w.CHANGES:
                        goal = w.goal(case, change)
                        i = codes.index(goal)
                        for menu in (names, roles):
                            self.assertEqual(menu.bind(menu.describe()["available"][i], tree), goal)
        self.assertEqual(len(cells), 32)
        self.assertTrue(set(t.DEV).isdisjoint(t.TEST))

    def test_a_larger_total_cannot_erase_a_new_step_in_a_hold(self):
        seed = t.TEST.start
        row = dict(case=t.scenario(seed), decisions=[], executions={})
        scores = {seed: {k: "invalid" for k in t.schedule(row["case"])}}
        for rev in (False, True):
            for c in ("match", "mirror"):
                scores[seed][c, rev, "relative"] = "correct"

        def delta():
            return t.summarize([row], scores)["comparisons"]["paths_to_relative"]

        self.assertTrue(delta()["eligible"])
        row["decisions"].append(dict(method="relative", change="hold", reverse=True,
                                     code=w.goal(row["case"], "match"), reply={"seconds": .02}))
        scores[seed]["hold", True, "relative"] = "other"
        self.assertEqual(delta()["new_steps_after_hold_request"], 1)
        self.assertFalse(delta()["eligible"])
        row["decisions"].clear()
        scores[seed]["hold", True, "relative"] = "invalid"
        for rev in (False, True):
            scores[seed]["hold", rev, "paths"] = "correct"
        self.assertEqual(delta()["lost_holds"], 1)
        self.assertFalse(delta()["eligible"])
