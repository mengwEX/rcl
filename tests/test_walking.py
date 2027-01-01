"""The operator can choose only current calls, independently of the scoring rule."""

import itertools
import json
import unittest
from copy import deepcopy

from integrations.rua import walking as study
from rcl.adapter import Adapter

from .test_landing import Feet


def stable():
    tree = Adapter(Feet()).observe()
    tree["scene"].update(tick_ms=20, remaining_ms=13800)
    for node in tree["nodes"]:
        if node["role"] != "foot":
            continue
        node["actions"]["step"].update(min_ms=5000, max_ms=5000, directions=["forward", "back"])
    return tree


class Walking(unittest.TestCase):
    def test_each_direction_and_peer_before_and_after_reversal(self):
        tree = stable()
        for seed in itertools.chain(study.DEV, study.TEST):
            case = study.scenario(seed)
            pair = study.prompt(case, tree)
            request = study.goal(case)
            self.assertEqual(study.decode(request, tree, pair, count=2), request)
            self.assertIsNone(study.decode(request, tree, pair))
            first = dict(actual=[.03, 0., 0.], action=dict(
                target=case["side"]+".foot", direction=case["direction"], distance_m=case["mm"]/1000))
            variants = set()
            for change, reverse, method in study.schedule(case):
                prompt = study.prompt(case, tree, change=change, reverse=reverse, method=method, report=first)
                goal = study.goal(case, change)
                menu = json.loads(prompt[0])["available"]
                self.assertEqual(len(menu), 13)
                self.assertEqual(menu[0 if reverse else -1], study.WAIT)
                self.assertEqual(study.decode(menu[prompt[2].index(goal)], tree, prompt), goal)
                variants.add((goal, reverse, method))
            self.assertEqual(len(variants), 20)

    def test_no_forged_foot_or_stale_binding(self):
        tree = stable()
        case = study.scenario(study.DEV.start)
        first = dict(actual=[.04, 0., 0.], action=dict(target="left.foot", direction="forward", distance_m=.04))
        menu = study.prompt(case, tree, method="peers", change="return", report=first)
        for answer in ("left.foot.step_mm(back,40)", "@same.step_mm(back,60)", study.WAIT+"\n"+study.WAIT,
                       "```\n"+study.WAIT+"\n```", "hold"):
            self.assertIsNone(study.decode(answer, tree, menu))
        changed = dict(tree, snapshot="new")
        self.assertIsNone(study.decode("@same.step_mm(back,40)", changed, menu))

    def test_wait_checks_all_contacts_and_all_positions(self):
        tree = stable()
        sample = Feet().feet
        trace = [deepcopy(sample) for _ in range(250)]
        self.assertTrue(study.held(tree, tree, trace))
        trace[12]["left_contact"] = False
        self.assertFalse(study.held(tree, tree, trace))
        trace[12]["left_contact"] = True
        trace[123]["right_m"][1] += .005
        self.assertFalse(study.held(tree, tree, trace))
        with self.assertRaises(ValueError):
            study.held(tree, tree, trace[:-1])
