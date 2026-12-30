"""Action menus are independent of the follow-up. No future request enters the opening decision."""

import importlib.util
import json
import unittest
from collections import Counter
from copy import deepcopy

from integrations.rua import records
from integrations.rua.tabletop import tasks, transfers, update_study, updates

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco", "PIL"))


class UpdateTests(unittest.TestCase):
    def test_balanced_independent_resets(self):
        self.assertTrue(set(update_study.DEV).isdisjoint(update_study.TEST))
        for seeds in (update_study.DEV, update_study.TEST):
            cases = Counter()
            for seed in seeds:
                spec = tasks.layout("shared", seed)
                cases[(spec["color"], spec["palette"]["a"], spec["palette"]["p"],
                       spec["zh"], spec["initial"]["a"][0] > 1.3)] += 1
                requests = [updates.instruction(task, spec).split("\n") for task in updates.TASKS]
                self.assertEqual(len({r[0] for r in requests}), 1)
                self.assertEqual(len({r[1] for r in requests}), 3)
                routes = [tasks.route(t, spec) for t in updates.TASKS]
                self.assertEqual(len({route[0] for route in routes}), 1)
                self.assertEqual([len(route) for route in routes], [1, 2, 3])
            self.assertEqual(len(cases), 32)
            self.assertEqual(len(set(cases.values())), 1)

    def test_rejections_cannot_deliver_future_instructions(self):
        *_, row = next(records.cases("prefixes", development=True))
        tree = row["turns"][0]["tree"]
        prior = [dict(result=dict(status="rejected", legs=[]), tree=tree)]
        answers = set()
        for method in updates.ALL:
            for task in updates.TASKS:
                role, data = updates.prompt(tree, "Do the first move\nUNSEEN "+task, [], 17, method, prior)
                self.assertNotIn("UNSEEN", role+data)
                calls = json.loads(data)["available_calls"]
                self.assertIn("tool.transfer(@red,base)", calls)
                self.assertIn("tool.transfer(@blue,base)", calls)
                self.assertFalse(any("resume" in c for c in calls))
                answers.add((role, data))
        self.assertEqual(len(answers), 1)

    @unittest.skipUnless(FETCH, "Install the Fetch simulator")
    def test_three_followups_share_every_opening_tick_and_pixel(self):
        from integrations.rua.tabletop.camera import camera
        from integrations.rua.tabletop.world import World

        rows = []
        world = World()
        with camera(world) as render:
            for task in updates.TASKS:
                choices = ["tool.transfer(@blue,base)"]
                if task != "stop":
                    choices.append(f"tool.resume({task})")
                choices.append("wait_remaining()")
                prompts = []
                def act(role, user, png):
                    prompts.append(user)
                    return dict(raw=choices.pop(0), input_tokens=100, output_tokens=10, seconds=0.1)

                row = transfers.episode(world, render, act, task, 46080, "resume", True, shared=True)
                self.assertTrue(row["outcome"]["strict"])
                self.assertEqual(row["outcome"]["used"], tasks.HORIZON)
                self.assertNotIn("latest_message", prompts[0])
                self.assertEqual(json.loads(prompts[1])["latest_message"], row["instruction"].splitlines()[1])
                self.assertEqual(json.loads(prompts[1])["available_calls"],
                                 ["tool.resume(stack)", "tool.resume(swap)", "wait_remaining()"])
                transfers.audit(row, task, 46080, "resume", True, shared=True)
                rows.append(row)
        self.assertTrue(update_study.comparable(rows))
        stop, stack, _ = rows
        self.assertFalse(update_study.moved_after_stop(stop))
        self.assertTrue(update_study.moved_after_stop(dict(stack, task="stop")))
        corrupted = deepcopy(stop["trace"])
        corrupted["ticks"][72]["hand"][0] += .10
        self.assertFalse(tasks.score("stop", tasks.layout("shared", 46080), corrupted)["strict"])
        stop["turns"][0]["user_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "leaked"):
            update_study.comparable(rows)
