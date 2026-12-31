"""Generate individual compact call examples from public capabilities, offline."""

import math

from .compact import catalog, expand
from .conformance import check_tree
from .language import RCLError


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _values(verb, node, cap, scene):
    if verb in ("stand", "clamp"):
        yield []
    elif verb == "press_ms":
        for k in sorted(cap["refs"]):
            if not node["state"]["switches"][k]:
                yield [k, str(cap["default_ms"]-cap["overhead_ms"])]
    elif verb in ("move_mm", "step_mm"):
        directions = cap["directions"]
        direction = "up" if "up" in directions else directions[0]
        yield [direction, _number(max(cap.get("min_m", 0)*1000, min(40, cap["max_m"]*500)))]
    elif verb == "rotate_deg":
        yield [cap["axes"][0], _number(min(10, math.degrees(cap["max_rad"])/2))]
    elif verb == "curl_pct":
        yield [_number(50*(cap["min_fraction"]+cap["max_fraction"]))]
    elif verb == "sweep":
        objects = scene["objects"]
        targets = sorted(k for k in objects if objects[k]["role"] == "target")
        for name in sorted(k for k in objects if objects[k]["role"] == "object"):
            for dest in targets:
                yield [name, dest]
    elif verb == "go_mm":
        yield [_number(500*(lo+hi)) for lo, hi in zip(cap["low_xy_m"], cap["high_xy_m"])]
    elif verb == "move_from_mm":
        for key in sorted(scene.get("objects", {})):
            for direction in ("up", "down"):
                yield [key, direction, "20"]
    elif verb in ("go", "reach", "approach", "offset_mm", "pick", "place"):
        for key in sorted(scene.get("objects", {})):
            if verb != "offset_mm":
                yield [key]
            else:
                yield [key, "5", "-20", "15"]
                yield [key, "-5", "20", "-15"]
    elif verb in ("reach_mm", "pose_mm"):
        # Use a world site where available. The workspace midpoint is a fallback.
        site = scene.get("sites", {}).get(node["path"])
        points = [site["position_m"]] if site else []
        points.append([a/2+b/2 for a, b in zip(cap["low_m"], cap["high_m"])])
        q = ([_number(x) for x in node["state"]["orientation_xyzw"]] if verb == "pose_mm" else [])
        for point in points:
            if all(abs(v) < 1000 for v in point):
                yield [str(round(v*1000)) for v in point]+q


def examples(tree):
    """Return up to one illustrative single call per enabled compact form.

    A sample passes public checks at this snapshot. It has no user intent, driver
    preflight or motion authorization. Never combine or dispatch samples as a plan.
    """
    check_tree(tree)
    menu = catalog(tree)
    scene = tree.get("scene", {})
    nodes = {node["path"]: node for node in tree["nodes"]}
    calls = {}
    for name, entry in sorted(menu["calls"].items()):
        path, verb = name.rsplit(".", 1)
        node = nodes[path]
        cap = node["handling"] if entry["op"] == "sequence" else node["actions"][entry["op"]]
        for values in _values(verb, node, cap, scene):
            args = ",".join(values if verb == "press_ms" else [*values, f"{entry['ms']}ms"])
            source = f"{name}({args})"
            try:
                expand(source, tree)
            except RCLError:
                continue
            calls[name] = source
            break
    return dict(syntax=menu["syntax"], profile=menu["profile"], snapshot=menu["snapshot"], examples=calls)
