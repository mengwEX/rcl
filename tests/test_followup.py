"""One verified release, six follow-ups. No wording or count is visible in the opening prompt."""

import importlib.util
import json
import unittest
from copy import deepcopy

from integrations.rua import case, records
from integrations.rua.tabletop import (
    effects,
    followup,
    tasks,
    transfers,
    update_study,
    updates,
)
from integrations.rua.tabletop.trials import LIMIT

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco", "PIL"))


class FollowupTests(unittest.TestCase):
    def test_wording_changes_after_release_and_only_in_the_latest_message(self):
        forms = {updates.instruction(t, tasks.layout("shared", s)) for s in update_study.DEV for t in updates.TASKS}
        self.assertEqual(len(forms), 12)
        self.assertEqual(len(followup.design(followup.TEST, forms)), 64)
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            followup.design(followup.TEST[1:], forms)
        *_, row = next(records.cases("updates", development=True))
        start = row["turns"][0]
        tree = start["tree"]
        before = update_study.decision(row)["tree"]
        history = [transfers.feedback(start["generation"]["raw"], start["result"])]
        spec = tasks.layout("shared", row["seed"])
        openings, requests, counts = set(), set(), set()
        for method in dict.fromkeys(followup.ARMS+effects.ARMS):
            for task in updates.TASKS:
                text = updates.instruction(task, spec, method)
                openings.add(updates.prompt(tree, text, [], LIMIT, method, []))
                role, content = updates.prompt(before, text, history, LIMIT-2, method, [start])
                msg = json.loads(content)
                self.assertEqual(role, updates.NEXT+updates.NAMED)
                requests.add(msg.pop("latest_message"))
                expected = {"tool.resume(stack)": 1, "tool.resume(swap)": 2, "wait_remaining()": 0}
                options = list(expected)
                if method in updates.BACK:
                    options.reverse()
                self.assertEqual(msg["available_calls"], options)
                if "counted" in method:
                    data = msg.pop("transfers_per_call")
                    self.assertEqual(data, expected)
                    self.assertEqual(list(data), options)
                if "effects" in method:
                    plans = msg.pop("planned_transfers")
                    self.assertEqual(list(plans), options)
                    self.assertEqual({k: len(v["moves"]) for k, v in plans.items()}, expected)
                    for plan in plans.values():
                        active = {v["load"] for v in plan["moves"]}
                        self.assertEqual(sorted({"a", "b"}-active), plan["no_transfer_for"])
                msg["available_calls"].sort()
                counts.add(json.dumps(msg))
        self.assertEqual((len(openings), len(requests), len(counts)), (1, 6, 1))
        opening = openings.pop()[1]
        self.assertNotIn("transfers_per_call", opening)
        self.assertNotIn("planned_transfers", opening)

    @unittest.skipUnless(FETCH, "Install the Fetch simulator")
    def test_all_24_paths_per_study_on_one_development_layout(self):
        from integrations.rua.tabletop.camera import camera
        from integrations.rua.tabletop.world import World

        archive = {k: [] for k in followup.ARMS+effects.ARMS}
        world = World()
        with camera(world) as render:
            for method, group in archive.items():
                for task in updates.TASKS:
                    pending = ["tool.transfer(@blue,base)"]
                    if task != "stop":
                        pending.append(f"tool.resume({task})")
                    pending.append("wait_remaining()")

                    def act(role, text, png):
                        return dict(raw=pending.pop(0), input_tokens=1, output_tokens=1, seconds=0.1)

                    group.append(transfers.episode(world, render, act, task, 46080, method, True, shared=True))
                    self.assertEqual(pending, [])
        sample = dict(test=[46080], input_allowance=64, additional_clean=4)
        newer = {name: archive[name] for name in effects.ARMS}
        _, verified = effects.report(newer, sample, ())
        self.assertEqual(verified["gate"]["all_twelve"], {"resume": [46080], "effects": [46080]})
        self.assertEqual(verified["gate"]["effects_after_stop"], 0)
        sample_case = ("effects", "stop", "", 46080, newer["effects"][0])
        message = case.details("effects", sample_case)
        self.assertIn("wait_remaining()  moves none  no transfer for a, b", message)
        groups = {name: archive[name] for name in followup.ARMS}
        csv, result = followup.report(groups, sample, ())
        self.assertEqual(len(csv.splitlines()), 9)
        self.assertEqual(result["gate"]["all_twelve"], {"resume": [46080], "counted": [46080]})
        self.assertEqual(result["gate"]["unmatched"], [])
        self.assertFalse(result["gate"]["supported"])
        selected = ("contrast_counted_back", "stop", "", 46080, groups["contrast_counted_back"][0])
        transcript = case.details("followup", selected)
        self.assertIn("wait_remaining() [0] | tool.resume(swap) [2] | tool.resume(stack) [1]", transcript)
        self.assertIn("Movement after stop request  no", transcript)
        verify, job = case.job("followup", selected[0], selected[-1], False)
        self.assertEqual(verify.__name__, "replay")
        self.assertEqual(job, ([selected[-1]], True))
        changed = deepcopy(groups)
        changed["contrast_counted"][0]["turns"][1]["user_sha256"] = "a"*64
        with self.assertRaisesRegex(ValueError, "Changed operator"):
            followup.report(changed, sample, ())
