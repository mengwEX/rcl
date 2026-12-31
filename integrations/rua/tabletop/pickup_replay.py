"""Fixed-client checks for declared pickups through the local tabletop MCP server. No model calls."""

import asyncio
import json
import tempfile

from rcl import script

from ..contact.inference import rgb_digest
from ..report import require

OPENING = "tool.transfer(@blue,base)"
STACK = "tool.resume(stack)"
SWAP = "tool.resume(swap)"


async def run(method, order, allowed, *, refused=None, error=None):
    from mcp import Client

    from examples.contact import operate, parameters

    inputs, drafts = [], []
    declaration = f"tool.expect_pickups({order})"
    if refused:
        drafts.append(refused)
    if allowed:
        drafts.append(allowed)
        if allowed != script.REST:
            drafts.append(script.REST)
    script_lines = iter([OPENING, *drafts])

    def agent(role, user, png):
        source = next(script_lines, None)
        require(source is not None, "Unexpected operator turn")
        if not inputs:
            data = json.loads(user)
            require("latest_message" not in data and OPENING in data["available_calls"], "Changed opening")
        elif user == script.REST:
            require(source == script.REST, "Unexpected timer")
        else:
            data = json.loads(user)
            require(data["available_calls"] == [allowed], "Unexpected continuation")
            for key in ("planned_placements", "planned_transfers", "transfers_per_call"):
                if key in data:
                    require(list(data[key]) == [allowed], "Presentation and offered calls disagree")
        inputs.append((role, user, rgb_digest(png)))
        return {"raw": source}

    text = "Move blue to the white base. Release and retreat.\nUse the declared pickup order."
    with tempfile.TemporaryDirectory() as temp:
        server = parameters("table-shared", "h1hand", 63104, temp, menu=True, references=True, pickup_column=True)
        async with Client(server) as client:
            out = await operate(client, agent, "table-shared", text, execute=True, menu=True, transfer=method,
                                after_pickups=declaration)
    turns = [t["result"] for t in out["turns"]]
    require(next(script_lines, None) is None and out["after_pickups"] == declaration, "Missing decision")
    require(turns[0]["status"] == "succeeded" and len(turns[0]["legs"]) == 2, "First delivery failed")
    if error:
        require(len(turns) == 1 and out["continuation_error"]["code"] == error
                and out["final_scene"]["tick"] == 57, "A failed lookup did not end at release")
    else:
        if refused:
            require(turns[1]["status"] == "rejected" and turns[1]["error"]["code"] == "NO_CHOICE"
                    and turns[1]["legs"] == [] and inputs[1][2] == inputs[2][2], "Unexpected side effect")
        decision = turns[2 if refused else 1]
        require(decision["status"] == "succeeded" and decision["offered"] == [allowed]
                and decision["pickups"] == {"": [], "@red": ["b"], "b,a": ["b", "a"]}[order],
                "Unexpected accepted plan")
        require(out["final_scene"]["remaining_ms"] == 0 and turns[-1]["status"] == "succeeded"
                and len(turns[-1]["legs"]) == 1 and turns[-1]["legs"][0]["source"].startswith("wait_ms("),
                "Missing explicit wait")
    print(method, declaration, [t["status"] for t in turns], sum(len(t["legs"]) for t in turns), flush=True)
    return inputs[0]


async def main():
    cases = [
        ("delivery", "", script.REST, {}),
        ("delivery_back", "", script.REST, {"refused": STACK}),
        ("effects", "@red", STACK, {"refused": SWAP}),
        ("counted_back", "b,a", SWAP, {}),
        ("tail", "@red", "tool.transfer(b,top_a)", {}),
        ("resume", "@green", None, {"error": "NO_REFERENCE"}),
        ("resume_back", "a,b", None, {"error": "NO_CHOICE"}),
    ]
    openings = [await run(method, order, allowed, **opts) for method, order, allowed, opts in cases]
    require(len(set(openings)) == 1, "A later constraint changed the opening prompt or image")


if __name__ == "__main__":
    asyncio.run(main())
