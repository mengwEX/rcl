"""Build the operator view from public snapshot fields. The evaluator supplies no hints."""

import json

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
    role = REACH+(targeting(menu) if guide == "targeting" else "")
    return [dict(role="system", content=[dict(type="text", text=role)]),
            dict(role="user", content=[dict(type="image", image=image),
                                       dict(type="text", text=json.dumps(view, ensure_ascii=False))])]
