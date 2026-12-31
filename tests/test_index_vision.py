"""Bilingual requests, disjoint inputs and real MCP camera gates for index-pad motion."""

import asyncio
import ctypes.util
import importlib.util
import json
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from integrations.rua import fingertips as trial
from integrations.rua.operator import Generation
from integrations.rua.vision import index_guide
from rcl.compact import COMPACT

from .test_contract import ROOT
from .test_physics import ENABLED


class IndexStudyTests(unittest.TestCase):
    def test_crossed_holdout_and_inputs(self):
        self.assertFalse(set(trial.DEV) & set(trial.TEST))
        tasks = list(map(trial.task, trial.TEST))
        combinations = Counter((t["kind"], t["language"], t["side"]) for t in tasks)
        self.assertEqual(set(combinations.values()), {1})
        self.assertEqual(len(combinations), 4*len(trial.KINDS))
        order = list(trial.schedule(trial.TEST))
        self.assertEqual(Counter(g for _, g in order[::2]), {"plain": 16, "index": 16})
        for req in tasks:
            self.assertNotIn("move_mm", req["instruction"])
        with self.assertRaises(ValueError):
            index_guide(dict(profile="humanoid/0.2", robot="h1hand-stand-v0"), {"calls": {}})
        with self.assertRaises(ValueError):
            index_guide(dict(profile="humanoid/0.2", robot="g1-stand-v0"), {"calls": {}})

    @unittest.skipUnless(ENABLED, "Install the MuJoCo adapter")
    def test_all_reference_programs(self):
        from rcl.sim import Humanoid
        with Humanoid("stand", "h1hand", 0, fingertips=True) as robot:
            robot.reset(62859)
            example = (ROOT / "examples/sim/pads.rclc").read_text()
            receipt = robot.run("pads", robot.observe()["snapshot"], example, syntax=COMPACT)
            self.assertEqual(receipt["status"], "succeeded")
            for seed in (*trial.DEV, *trial.TEST):
                robot.reset(seed)
                obs = robot.observe()
                request = trial.task(seed)
                result = robot.run("check", obs["snapshot"], request["reference"], syntax=COMPACT)
                self.assertEqual(result["status"], "succeeded", seed)
                trial.verify_success(obs, request["reference"], result, robot.observe(), request_id="check", syntax=COMPACT)

    @unittest.skipUnless(ENABLED and importlib.util.find_spec("mcp") and ctypes.util.find_library("EGL")
                         and (ROOT / ".venv/bin/python").is_file(), "Requires setup-sim, MCP and EGL")
    def test_real_mcp_different_rejected_matched(self):
        from mcp import Client

        from benchmarks.replay import from_mcp, replay
        from examples.vision import operate, params
        from rcl.sim import Humanoid

        task = trial.task(trial.DEV.start)
        ref = task["reference"]
        seen = []

        class Stub:
            def __init__(self, source):
                self.source = source

            def generate(self, chat):
                seen.append(chat[0]["content"][0]["text"])
                return Generation(self.source, 300, 33, .1)

        async def run(root):
            cases = [
                ("plain", ref.replace("down", "up"), "different"),
                ("index", ref.splitlines()[1], "rejected"),
                ("index", ref.replace("down", "forward"), "rejected"),
                ("index", ref, "succeeded"),
            ]
            rows = []
            async with Client(params("h1hand", "stand", task["seed"], fingertips=True)) as client:
                for i, (guide, src, status) in enumerate(cases):
                    path = root/(str(i)+".jsonl")
                    sink = trial.Observer(Stub(src))
                    result = await operate(client, sink, task["instruction"], execute=True, guide=guide,
                                           reference=ref, log=path, checkpoint=trial.MODEL+"@"+trial.REVISION)
                    self.assertEqual(result["status"], status)
                    events = list(map(json.loads, path.read_text().splitlines()))
                    self.assertEqual(sum(e["tool"] == "rcl_run" for e in events), int(status == "succeeded"))
                    rows.append(dict(guide=guide, task=task, device="cpu", model=trial.checkpoint(), status=status,
                                     events=events, inputs=sink.inputs))
            return rows

        with tempfile.TemporaryDirectory() as tmp:
            rows = asyncio.run(run(Path(tmp)))
            self.assertEqual(replay(from_mcp(Path(tmp)/"3.jsonl"))["ticks"], 140)
        self.assertNotIn("toward the back", seen[0])
        self.assertIn("toward the back", seen[1])
        self.assertEqual(seen[1], seen[2])
        self.assertEqual(seen[2], seen[3])
        with Humanoid("stand", "h1hand", 0, fingertips=True) as sim:
            ids = {trial.audit_row(row, sim) for row in rows}
            self.assertEqual({trial.audit_row(row) for row in rows}, ids)
            self.assertEqual(len(ids), 1)
        for keys, value in (
            (("events", 1, "args", "snapshot"), "wrong"),
            (("events", 3, "result", "input_tokens"), True),
            (("events", 3, "result", "seconds"), float("inf")),
            (("events", 3, "result", "raw"), "body.stand(400ms)"),
            (("events", 4, "args", "preview"), False),
            (("events", 5, "args", "reference"), "body.stand(2000ms)"),
            (("events", 6, "args", "source"), "body.stand(2000ms)"),
            (("events", 6, "result", "reports", 1, "error"), .008),
            (("events", 8, "result", "rgb_sha256"), "z"*64),
            (("inputs", 0, "prompt"), "different"),
            (("status",), "failed"),
        ):
            edited = deepcopy(rows[-1])
            target = edited
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
            with self.assertRaises(ValueError, msg=str(keys)):
                trial.audit_row(edited)
