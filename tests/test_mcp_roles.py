"""MCP tool availability is selected by the host at registration."""

import asyncio
import importlib.util
import unittest
from contextlib import AsyncExitStack
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install the MCP extra")
class RoleTests(unittest.TestCase):
    def test_shared_session_limits_and_wire_hints(self):
        from mcp import Client
        from examples.arm import BenchArm
        from rcl.adapter import Adapter
        from rcl.compact import COMPACT
        from rcl.mcp_server import role_servers, server_for

        async def run():
            arm = Adapter(BenchArm("counts"))
            start = arm.observe()
            for bad in ("", "Control", "read", True, None):
                with self.assertRaises(ValueError):
                    server_for(arm, access=bad)
            seen = set()
            read = {"rcl_observe", "rcl_catalog", "rcl_durations"}
            preflight = {"rcl_check", "rcl_compare"}
            expected = {"observe": read, "plan": read | preflight, "control": read | preflight | {"rcl_run"}}
            args = dict(snapshot=start["snapshot"], source="tool.move_mm(up,30,1200ms)", syntax=COMPACT)
            order = dict(request_id="one", **args)
            async with AsyncExitStack() as stack:
                for role, server in role_servers(arm).items():
                    seen.add(role)
                    client = await stack.enter_async_context(Client(server))
                    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                    self.assertEqual(set(tools), expected[role])
                    for name, tool in tools.items():
                        self.assertIs(tool.annotations.read_only_hint, name != "rcl_run")
                    if role == "control":
                        self.assertTrue(tools["rcl_run"].annotations.destructive_hint)
                        continue
                    self.assertTrue((await client.call_tool("rcl_run", order)).is_error)
                    self.assertTrue((await client.call_tool("rcl_run", dict(order, access="control"))).is_error)
                    for name in preflight:
                        params = dict(args, reference=args["source"]) if name == "rcl_compare" else args
                        answer = await client.call_tool(name, params)
                        self.assertIs(answer.is_error, role == "observe")
                    self.assertEqual(arm.observe(), start)
            self.assertEqual(seen, set(expected))

        asyncio.run(run())

    def test_one_lock_and_no_duplicate_effect_on_both_encoders(self):
        from examples.roles import trial

        for model in ("counts", "mm"):
            with patch("rcl.mcp_server.Lock") as factory:
                result = asyncio.run(trial(model))
            factory.assert_called_once_with()
            # Six observations/catalogs, two preflights and two dispatches.
            self.assertEqual(factory.return_value.__enter__.call_count, 10)
            self.assertEqual(factory.return_value.__exit__.call_count, 10)
            self.assertEqual(result["tools"], dict(observe=3, plan=5, control=6))
            self.assertEqual(result["blocked"], 2)
            self.assertEqual(result["verified"], [
                dict(source="tool.move_mm(up,30,1200ms)", elapsed_ms=1200, reports=1)])
