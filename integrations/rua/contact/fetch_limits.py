"""Workspace preflight using only the exported observation, shared by CPU audits."""

from rcl.language import DIRECTIONS, RCLError


def preflight(tree, program):
    tool = next(n for n in tree["nodes"] if n["path"] == "tool")
    reach = tool["actions"]["reach"]
    scene = tree["scene"]
    pos = scene["sites"]["tool"]["position_m"]
    for group in program["steps"]:
        for a in group.get("do", []):
            if a["op"] in ("curl", "clamp"):
                continue
            if a["op"] == "move":
                pos = [x+v*a["distance_m"] for x, v in zip(pos, DIRECTIONS[a["direction"]])]
            elif a["op"] == "path":
                pos = a["points"][-1]["position_m"]
            elif "ref" in a:
                pos = scene["objects"][a["ref"]]["position_m"]
            else:
                pos = a["position_m"]
            if not all(lo <= x <= hi for lo, x, hi in zip(reach["low_m"], pos, reach["high_m"])):
                raise RCLError("LIMIT", "Target outside Fetch workspace", target=a["target"])
