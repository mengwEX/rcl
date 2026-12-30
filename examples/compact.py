"""A small MCP client that reviews, dispatches and retries the same RCL program."""

import argparse
import asyncio
import json
from pathlib import Path

from mcp import Client, StdioServerParameters

from rcl.compact import COMPACT

HERE = Path(__file__).resolve().parent


async def operate(client):
    async def call(tool, **values):
        response = await client.call_tool(tool, values)
        if response.is_error:
            raise RuntimeError(response.content)
        return response.structured_content

    tree, menu = await call("rcl_observe"), await call("rcl_catalog")
    token = tree["snapshot"]
    if menu["snapshot"] != token or menu["syntax"] != COMPACT:
        raise RuntimeError("The action catalog changed, refresh both views")
    if not {"tool.offset_mm", "tool.gripper.curl_pct"} <= menu["calls"].keys():
        raise RuntimeError("This fixture requires position and closure control")
    batch = dict(snapshot=token, source=(HERE/"arm.rclc").read_text(), syntax=COMPACT)
    checked = await call("rcl_check", **batch, preview=True)
    if checked["status"] != "valid":
        raise RuntimeError(checked["error"])
    # This fixture has an independent expectation for a fixed, stationary target.
    reference = "tool.reach_mm(405,30,315).tool.gripper.curl_pct(60)"
    comparison = await call("rcl_compare", **batch, reference=reference)
    if comparison["status"] != "match":
        raise RuntimeError(comparison)
    reply = await call("rcl_run", request_id="inspect-1", **batch)
    if reply["status"] != "succeeded":
        raise RuntimeError(reply)
    retry = await call("rcl_run", request_id="inspect-1", **batch)
    final = await call("rcl_observe")
    if reply != retry or final["snapshot"] != reply["after"] or final["scene"]["tick"] != 160:
        raise RuntimeError("A retry must never dispatch twice")
    return dict(robot=tree["robot"], preview=checked["preview"], compare=comparison,
                measured=[r["actual"] for r in reply["reports"]],
                elapsed_ms=reply["elapsed_ms"], retry_identical=reply == retry)


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", choices=("counts", "mm"), default="counts")
    args = p.parse_args()
    cfg = StdioServerParameters(command=str(HERE.parent/"scripts/rcl-mcp"), args=["arm", "--model", args.model])
    async with Client(cfg) as client:
        print(json.dumps(await operate(client), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
