"""Run the same fixed rule locally and through an isolated simulator over MCP."""

import asyncio
import importlib.util
import json
import tempfile
import unittest

from integrations.rua.contact.evidence import ROOT
from integrations.rua.contact.mcp_traces import normalize
from integrations.rua.switch import paced, panel, study

from .test_physics import ENABLED

READY = ENABLED and all(importlib.util.find_spec(n) for n in ("mcp", "PIL"))


@unittest.skipUnless(READY, "Install the simulator and MCP dependencies")
class ScanClientTests(unittest.TestCase):
    def test_preview_rejection_and_execution(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.switch.camera import camera
        from rcl.sim.backend import door_environment

        seed, robot, method = 40448, "h1hand", "early_rescan"
        request = panel.instruction(seed)
        mapping = panel.assignment(seed, 0)[1]
        settings = study.settings(ROOT)

        def scripted(role, user, png):
            raw = user
            if user != "wait_remaining()":
                raw = f'scan(2,left,right,red,{mapping["red"]},blue,{mapping["blue"]})'
                self.assertIn(raw, json.loads(user)["available_calls"])
            return dict(raw=raw, output_tokens=12, input_tokens=150, seconds=.1)

        with door_environment(robot) as env, camera(env.unwrapped) as render:
            reference = paced.episode(env, render, robot, settings, scripted, method, "live", seed, 0)

        async def run():
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(ValueError):
                    parameters("echo", robot, seed, folder, early_press=True)
                server = parameters("switch", robot, seed, folder, variant=0, early_press=True)
                async with Client(server) as client:
                    start = (await client.call_tool("rcl_observe", {})).structured_content
                    preview = await operate(client, scripted, "switch", request, panel=method)
                    t, = preview["turns"]
                    self.assertIsNone(t["cost"])
                    self.assertEqual(t["result"]["status"], "previewed")
                    self.assertEqual(len(t["samples"]), 1)
                    self.assertNotIn("receipt", t["result"]["legs"][0])

                    def invalid(*args):
                        return dict(raw="wait_remaining()")

                    rejected = await operate(client, invalid, "switch", request, panel=method)
                    self.assertEqual(rejected["turns"][0]["result"]["error"]["code"], "NO_CHOICE")
                    self.assertEqual((await client.call_tool("rcl_observe", {})).structured_content, start)
                    with self.assertRaises(ValueError):
                        await operate(client, scripted, "switch", request, panel="rescan")
                    result = await operate(client, scripted, "switch", request, panel=method, execute=True)
                    self.assertEqual(normalize(reference["turns"]), normalize(result["turns"]))
                    self.assertEqual(result["final_scene"], reference["end"]["scene"])

        asyncio.run(run())
