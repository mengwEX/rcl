"""Compare a timed move and a shorter move followed by a pause over MCP."""

import argparse
import asyncio
import json
from pathlib import Path

from mcp import Client, StdioServerParameters

from rcl import RCLError, compile_rcl, timeline
from rcl.compact import COMPACT
from rcl.usage import durations

ROOT = Path(__file__).resolve().parents[1]


async def trial(model):
    if model == "h1hand":
        args = ["--robot", model, "--task", "stand", "--fingertips", "--seed", "63680"]
        name, distance = "left.hand.index.move_mm", 8
    else:
        args = ["arm", "--model", model]
        name, distance = "tool.move_mm", 30
    async with Client(StdioServerParameters(command=str(ROOT / "scripts/rcl-mcp"), args=args)) as client:
        async def call(tool, **params):
            result = await client.call_tool(tool, params)
            if result.is_error:
                raise RuntimeError(result.content)
            return result.structured_content

        tree = await call("rcl_observe")
        if model == "h1hand":
            stand = await call("rcl_run", snapshot=tree["snapshot"], request_id="stand",
                               source="body.stand(2000ms)", syntax=COMPACT)
            if stand["status"] != "succeeded" or stand["elapsed_ms"] != 2000:
                raise RuntimeError(stand)
            tree = await call("rcl_observe")
            if stand["after"] != tree["snapshot"]:
                raise RuntimeError("The standing observation changed")
        timing = await call("rcl_durations", window_ms=80)
        if timing != durations(tree, window_ms=80):
            raise RuntimeError("Changed snapshot or timing contract")
        requested = 1200
        entry = timing["calls"][name]
        if not (entry["first_ms"] <= requested <= entry["last_ms"] and requested % timing["step_ms"] == 0):
            raise RuntimeError("Requested time unavailable")
        target = name.rsplit(".", 1)[0]
        expected = [{"do_ms": {target: requested}}]
        alternative = [{"do_ms": {target: 800}}, {"wait_ms": 400}]
        action = f"{name}(up,{distance})"
        source = timeline.bind_clock(expected, action, tree, window_ms=80)
        other = timeline.bind_clock(alternative, action, tree, window_ms=80)
        settings = dict(snapshot=tree["snapshot"], syntax=COMPACT)
        for text in (source, other):
            checked = await call("rcl_check", **settings, source=text, preview=True)
            if checked.get("planned_ms") != requested or checked["status"] != "valid":
                raise RuntimeError(checked)
            program = compile_rcl(checked["canonical"])
            try:
                timeline.check_clock(expected, program)
            except RCLError as exc:
                if text == source or exc.detail["code"] != "TIMING" or exc.detail["step"] != 0:
                    raise
            else:
                if text == other:
                    raise RuntimeError("A pause cannot extend the movement")
        comparison = await call("rcl_compare", **settings, source=source, reference=other)
        if comparison["status"] != "different" or await call("rcl_observe") != tree:
            raise RuntimeError("Expected two different plans at an unchanged snapshot")
        result = await call("rcl_run", **settings, request_id="timed", source=source)
        if result["status"] != "succeeded" or result["elapsed_ms"] != requested or len(result["reports"]) != 1:
            raise RuntimeError(result)
        return dict(model=model, duration=entry, comparison=comparison, elapsed_ms=result["elapsed_ms"],
                    measured=result["reports"][0]["actual"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("counts", "mm", "h1hand"), default="counts")
    print(json.dumps(asyncio.run(trial(parser.parse_args().model)), indent=2))
