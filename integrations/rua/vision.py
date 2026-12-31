"""Build the operator view from public snapshot fields. The evaluator supplies no hints."""

import json

from rcl.usage import examples

from .rsi import BASE, model_messages

FINGER_GUIDES = ("index", "axes", "anatomy")
PAD = """Write one compact robot program for this photograph and instruction, with no explanation.
Use the full paths in available. Values in available are default durations in milliseconds.
body.stand(1500ms) stands for 1.5 s. Replace the time with the requested one.
A finger movement is one move_mm(direction,distance). Copy the word for the selected finger and
meaning from pad_directions. Use positive millimetres. For a requested duration add the time as a
third argument ending in ms. Otherwise omit it. Use curl_pct(percent) for closure.
Put successive actions on separate lines. While, at the same time, 同时 and 一边 require one line:
parallel(left.hand.middle.curl_pct(40),right.hand.middle.curl_pct(50))
The example shows syntax. Use only the requested actions, sides, quantities and timing."""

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


def index_guide(tree, menu):
    """Hand axes for H1Hand Stand. Derive the offered directions from this observation only."""
    if tree["profile"] != "humanoid/0.2" or not tree["robot"].startswith("h1hand-stand"):
        raise ValueError("Index guidance requires H1Hand Stand")
    lines = ["For a finger PAD displacement, move the named index. Reserve hand.move_mm for the whole hand. "
             "Use curl_pct only for a requested closure percentage.",
             "In the hand frame up means toward the back of the hand, down means toward its palm. "
             "Use the side-specific transverse direction to move an index away from its middle finger."]
    for side, outward in (("left", "right"), ("right", "left")):
        path = side + ".hand.index.move_mm"
        call = menu["calls"].get(path)
        if (not call or call.get("frame") != "hand" or set(call.get("directions", [])) != {"up", "down", outward}):
            raise ValueError("Enable --fingertips to expose the two calibrated index pads")
        lines.append(f"{path}(direction,distance)  up=back of hand  down=palm  {outward}=away from middle. "
                     f"Range {call['min_mm']:g} to {call['max_mm']:g} mm. Default {call['ms']} ms.")
    return "\n".join(lines)


def pad_directions(tree, menu, *, named):
    """Show only device-calibrated finger mappings. The goal is never an input."""
    labels = {
        "toward_palm": "toward palm / 朝掌心",
        "toward_back": "toward back of hand / 朝手背",
        "away_from_middle": "away from middle finger / 远离中指",
    }
    result = {}
    for node in tree["nodes"]:
        if node["role"] != "finger":
            continue
        key = node["path"] + ".move_mm"
        entry = menu["calls"].get(key)
        if not entry or not entry.get("direction_names"):
            continue
        directions = entry["direction_names"]
        result[key] = {
            "direction": {labels[k]: k if named else directions[k] for k in labels if k in directions},
            "distance_mm": [entry["min_mm"], entry["max_mm"]],
        }
    if not result:
        raise ValueError("Finger direction guides require a catalog with direction_names")
    return result


def _json_messages(role, view, image):
    return [dict(role="system", content=[dict(type="text", text=role)]),
            dict(role="user", content=[dict(type="image", image=image),
                                       dict(type="text", text=json.dumps(view, ensure_ascii=False))])]


def messages(tree, menu, instruction, image, previous=None, guide="plain"):
    """Only pass the public observation. The comparison reference stays outside the model call."""
    if "body.stand" in menu["calls"]:
        view = dict(instruction=instruction, available={k: v["ms"] for k, v in menu["calls"].items()})
        if guide in ("anatomy", "axes"):
            view["pad_directions"] = pad_directions(tree, menu, named=guide == "anatomy")
            return _json_messages(PAD, view, image)
        role = BASE + "\n" + index_guide(tree, menu) if guide == "index" else BASE
        return model_messages(role, view, image)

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
    return _json_messages(role, view, image)


def retry_with_examples(check):
    """One fresh generation may be requested after a malformed or unbound call."""
    return (check["status"] == "rejected" and check.get("side", "source") == "source" and
            check["error"]["code"] in ("SYNTAX", "ARITY", "UNIT", "OP", "NO_REFERENCE", "NO_TARGET"))
