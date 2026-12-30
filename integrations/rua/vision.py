"""Build the operator view from public snapshot fields. The evaluator supplies no hints."""

import json

from rcl.usage import examples

from .rsi import BASE, model_messages

REACH = """Operate a simulated humanoid. Return only one compact RCL program. No Markdown.
Use only the supplied call signatures. Preserve the exact side, target and instruction.
Positions in the scene are world millimetres. An unquoted object ID refers to a point.
reach(id) targets a named point. offset_mm(id,dx,dy,dz) adds a world displacement in millimetres.
move_mm(direction,distance) uses positive millimetres in the body frame.
A final optional duration in ms belongs inside a call. Convert seconds into integer milliseconds.
Put each successive call on its own line. The entire batch must fit the remaining time and 10000 ms.
Never claim contact or task success. Return only the calls."""


def targeting(menu):
    """Use only advertised paths. Fictional IDs illustrate distinct reference semantics."""
    paths = {name.rsplit(".", 1)[0] for name in menu["calls"] if name.endswith(".reach")}
    examples = []
    for path in sorted(paths):
        examples.append(f"{path}.reach(p,2400ms)")
        if path+".offset_mm" in menu["calls"]:
            examples.append(f"{path}.offset_mm(q,10,-5,0,1600ms)")
    if not examples:
        return ""
    return """
One named point, even for a long duration or tracking: use one reach call for this batch.
Use offset_mm only for a requested displacement from a point. Never invent movements.
Examples use fictional IDs and times. Substitute the requested values, or omit unspecified times.
"""+"\n".join(examples)


def usage(tree):
    calls = examples(tree)["examples"]
    return """
Each line below illustrates ONE call on this device. They are separate examples.
Replace the example arguments with the requested values. Omit an unspecified time.
Use reach for a named point, reach_mm for absolute XYZ, offset_mm for a requested offset,
and move_mm for a direction. A sustained target takes one call with a duration.
"""+"\n".join(calls.values())


def messages(tree, menu, instruction, image, previous=None, guide="plain"):
    """Only pass the public observation. The comparison reference stays outside the model call."""
    if "body.stand" in menu["calls"]:
        view = dict(instruction=instruction, available={k: v["ms"] for k, v in menu["calls"].items()})
        return model_messages(BASE, view, image)

    def mm(items):
        return {k: [round(1000*x, 2) for x in v["position_m"]] for k, v in items.items()}

    scene = tree["scene"]
    view = dict(instruction=instruction, calls={v["signature"]: v["ms"] for v in menu["calls"].values()},
                tick_ms=menu["tick_ms"], remaining_ms=scene["remaining_ms"],
                sites_mm=mm(scene["sites"]), objects_mm=mm(scene["objects"]))
    if previous:
        view["previous"] = previous
    if guide not in ("plain", "targeting", "examples"):
        raise ValueError("Unknown operator guide")
    role = REACH
    if guide == "targeting":
        role += targeting(menu)
    elif guide == "examples":
        role += usage(tree)
    return [dict(role="system", content=[dict(type="text", text=role)]),
            dict(role="user", content=[dict(type="image", image=image),
                                       dict(type="text", text=json.dumps(view, ensure_ascii=False))])]


def retry_with_examples(check):
    """One fresh generation may be requested after a malformed or unbound call."""
    return (check["status"] == "rejected" and check.get("side", "source") == "source" and
            check["error"]["code"] in ("SYNTAX", "ARITY", "UNIT", "OP", "NO_REFERENCE", "NO_TARGET"))
