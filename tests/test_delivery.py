"""Check the optional release display against recorded observations and live physics."""

import importlib.util
import json
import unittest
from copy import deepcopy

from integrations.rua import case, records
from integrations.rua.tabletop import delivery, tasks, transfers, update_study, updates
from integrations.rua.tabletop.trials import LIMIT

FETCH = all(importlib.util.find_spec(k) for k in ("gymnasium_robotics", "numpy", "mujoco", "PIL"))


class DeliveryTests(unittest.TestCase):
    def test_only_the_display_changes(self):
        self.assertEqual(len(delivery.design(delivery.TEST)), 64)
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            delivery.design(delivery.TEST[1:])
        *_, row = next(records.cases("updates", development=True))
        first = row["turns"][0]
        start, tree = first["tree"], update_study.decision(row)["tree"]
        spec = tasks.layout("shared", row["seed"])
        feedback = [transfers.feedback(first["generation"]["raw"], first["result"])]
        openings, requests, seen = set(), set(), set()
        for method in delivery.ARMS:
            guide = updates.guide(method)
            for task in updates.TASKS:
                message = updates.instruction(task, spec, method)
                openings.add(updates.prompt(start, message, [], LIMIT, method, []))
                role, text = updates.prompt(tree, message, feedback, LIMIT-2, method, [first])
                self.assertEqual((role, text), updates.prompt(tree, message, feedback, LIMIT-2, guide, [first]))
                msg = json.loads(text)
                requests.add(msg.pop("latest_message"))
                calls = msg["available_calls"]
                moves = msg.pop("planned_placements", None)
                if guide in updates.PLACES:
                    self.assertEqual(list(moves), calls)
                    self.assertEqual(moves["wait_remaining()"], [])
                    stack, = moves["tool.resume(stack)"]
                    swap = moves["tool.resume(swap)"]
                    self.assertEqual(swap[0]["at_start_of"], [stack["above"]])
                    self.assertEqual(swap[1]["at_start_of"], [stack["load"]])
                    if guide.startswith("delivery"):
                        self.assertEqual((stack["load"], stack["above"]),
                                         ("the remaining block", "the delivered block"))
                    else:
                        self.assertEqual({stack["load"], stack["above"]}, {"a", "b"})
                else:
                    self.assertIsNone(moves)
                if guide in updates.BACK:
                    calls.reverse()
                seen.add(json.dumps(msg))
        self.assertEqual((len(openings), len(requests), len(seen)), (1, 6, 1))
        self.assertNotIn("planned_placements", openings.pop()[1])
        self.assertEqual(len(delivery.ARMS), 12)

    def test_a_stop_violation_vetoes_an_otherwise_passing_comparison(self):
        policy = dict(test=list(range(8)), additional_clean=4, input_allowance={"landmarks": 64, "resume": 160})
        scores = {method: dict(n=24, seen=8, stop=8, stack=8, swap=8, drops=0, multi_load=0,
                                after_stop=0, input_tokens=100) for method in delivery.ARMS}
        full = {"landmarks": set(range(4)), "delivery": set(range(8)), "resume": set(range(8))}
        self.assertTrue(delivery.screen(scores, [], {}, full, policy)["supported"])
        for field, value in (("after_stop", 1), ("drops", 1), ("multi_load", 1), ("seen", 7),
                             ("stack", 7), ("input_tokens", 100+64*24+1)):
            altered = deepcopy(scores)
            altered["scene_delivery_back"][field] = value
            with self.subTest(field=field):
                self.assertFalse(delivery.screen(altered, [], {}, full, policy)["supported"])
        self.assertFalse(delivery.screen(scores, [3], {}, full, policy)["supported"])
        full["resume"].add(8)
        self.assertFalse(delivery.screen(scores, [], {}, full, policy)["supported"])

    @unittest.skipUnless(FETCH, "Install the Fetch simulator")
    def test_all_36_paths_on_a_known_layout(self):
        from integrations.rua.tabletop.camera import camera
        from integrations.rua.tabletop.world import World

        groups = {m: [] for m in delivery.ARMS}
        world = World()
        with camera(world) as render:
            for method, group in groups.items():
                for task in updates.TASKS:
                    replies = ["tool.transfer(@blue,base)"]
                    if task != "stop":
                        replies.append(f"tool.resume({task})")
                    replies.append("wait_remaining()")

                    def act(role, user, png):
                        return dict(raw=replies.pop(0), input_tokens=2, output_tokens=1, seconds=0.1)

                    group.append(transfers.episode(world, render, act, task, 46080, method, True, shared=True))
                    self.assertEqual(replies, [])
        policy = dict(test=[46080], arms=dict(zip(groups, groups)), additional_clean=4,
                      input_allowance={"landmarks": 64, "resume": 160})
        csv, ledger = delivery.report(groups, policy, ())
        self.assertEqual(len(csv.splitlines()), 13)
        self.assertEqual(ledger["gate"]["all_twelve"], {view: [46080] for view in updates.VIEWS})
        self.assertFalse(ledger["gate"]["supported"])
        row = groups["scene_delivery"][0]
        output = case.details("delivery", ("scene_delivery", "stop", "", 46080, row))
        self.assertIn("the delivered block", output)
        self.assertIn("Movement after stop request  no", output)
        row["turns"][1]["user_sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "Changed operator"):
            delivery.report(groups, policy, ())
