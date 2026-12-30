"""Minimal RUA-side MCP client. One rule-based planner for two embodiments."""

import argparse
import asyncio
import json
import math
from pathlib import Path

from mcp import Client, StdioServerParameters

from rcl.conformance import check_tree


def plan(tree):
    """Select a capable endpoint from the tree. No vendor or body-part names."""
    check_tree(tree)
    scene = tree["scene"]
    goal = scene["objects"]["goal"]["position_m"]
    for node in tree["nodes"]:
        cap = node["actions"].get("reach")
        if not cap or not cap["enabled"] or "track" not in cap["modes"]:
            continue
        if not all(lo <= v <= hi for lo, v, hi in zip(cap["low_m"], goal, cap["high_m"])):
            continue
        ms = min(cap["max_ms"], 10000)
        if scene["remaining_ms"] is not None:
            ms = min(ms, scene["remaining_ms"])
        ms -= ms % scene["tick_ms"]
        if ms >= cap["min_ms"]:
            return f'rcl("{tree["profile"]}").{node["path"]}.reach(goal,{ms}ms)'
    raise ValueError("No enabled reach capability can address this goal")


async def operate(client):
    async def call(tool, **kwargs):
        response = await client.call_tool(tool, kwargs)
        if response.is_error:
            raise RuntimeError(response.content)
        return response.structured_content

    tree = await call("rcl_observe")
    for i in range(3):
        source = plan(tree)
        batch = dict(snapshot=tree["snapshot"], source=source)
        check = await call("rcl_check", **batch)
        if check["status"] != "valid":
            raise RuntimeError(check["error"])
        reply = await call("rcl_run", request_id=f"reach-{i}", **batch)
        tree = await call("rcl_observe")
        if reply["status"] == "rejected":
            raise RuntimeError(reply["error"])
        report = reply["reports"][0]
        episode = reply.get("episode", {})
        scene = tree["scene"]
        site = scene["sites"][report["action"]["target"]]
        error = math.dist(site["position_m"], scene["objects"]["goal"]["position_m"])
        print(json.dumps(dict(robot=tree["robot"], source=source, motion=reply["status"],
                              measured_error_m=error, episode_passed=episode.get("passed"))))
        if scene["remaining_ms"] == 0:
            return episode.get("passed") is True
        if reply["status"] == "succeeded" and not episode:
            return error <= report["tolerance"]
        if reply.get("error", {}).get("code") not in (None, "OUT_OF_TOLERANCE"):
            return False
    return False


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", action="store_true", help="Use the encoder-count fixture")
    args = parser.parse_args()
    # Only the launch configuration differs. operate() sees the same MCP tools.
    flags = (["arm", "--model", "counts"] if args.arm else
             ["--task", "reach", "--seed", "106", "--compensate"])
    launcher = Path(__file__).resolve().parents[1] / "scripts/rcl-mcp"
    async with Client(StdioServerParameters(command=str(launcher), args=flags)) as client:
        return await operate(client)


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(main()) else 1)
