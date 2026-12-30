"""Record only a successful load order and the measured relations of its destinations."""

import math
from collections import Counter
from pathlib import Path

from rcl import projection, references, routine
from rcl.language import RCLError

from ..report import require
from ..rsi import read_json
from .completion import completion

METHODS = ("checked", "examples", "routine")
FILTERED = ("filtered", "filtered_routine")
ORDERS = ("routine", "filtered_routine")
LIBRARY = Path(__file__).with_name("orders.json")


def example(row, observed):
    """Anonymize the first RCL response using a second registration of the same initial view."""
    turn = row["turns"][0]
    require(turn["rgb"] == observed["rgb"] and turn["tree"]["scene"]["tick"] ==
            observed["tree"]["scene"]["tick"] == 0, "Mismatched historical view")
    measured = observed["tree"]["scene"]["objects"]
    for k, p in turn["tree"]["scene"]["objects"].items():
        require(all(measured[k][field] == p[field] for field in ("role", "position_m")),
                "Historical geometry has changed")
    items = routine.extract(turn["generation"]["raw"], turn["tree"])
    names = dict(zip(items["objects"], routine.SYMBOLS))
    labels, generic = [], {}
    radius = next(n["handling"]["capture_m"] for n in turn["tree"]["nodes"] if n["path"] == "tool")
    key = items["order"]
    for i, target in enumerate(items["targets"]):
        p = measured[target]
        anchor = references.vertical(p)
        near = [q for q in names if math.dist(measured[q]["position_m"], p["position_m"]) <= radius]
        if anchor in names:
            token = f"on({names[anchor]})"
        elif len(near) == 1:
            token = "start_"+names[near[0]]
        elif key[i] in key[i+1:]:
            token = "temp"
        else:
            token = generic.setdefault(target, "rst"[len(generic)])
        labels.append(token)
    return key, tuple(labels)


def derive(programs, scans):
    observations = {r["seed"]: r["turns"][0] for r in scans}
    counts, sources = Counter(), []
    for r in programs:
        detail = completion(r)
        if len(r["turns"]) != 1 or not detail["clean_wait"] or detail["multi_load"]:
            continue
        key, targets = example(r, observations[r["seed"]])
        counts[key, targets] += 1
        sources.append(dict(seed=r["seed"], order=key, targets=list(targets)))
    examples = [dict(order=k, targets=list(t)) for (k, t), n in sorted(counts.items()) if n >= 2]
    return examples, sources


def orders(examples):
    return sorted({v["order"] for v in examples})


def allowed():
    return orders(read_json(LIBRARY))


def format_example(v, compact):
    k, targets = v["order"], v["targets"]
    if compact:
        return "tool.routine("+",".join([k, *dict.fromkeys(k), *targets])+")"
    return "tool.transfer("+",".join(s for pair in zip(k, targets) for s in pair)+")"


def support(tree):
    """Count available relations at observation time. Discard IDs, tags and coordinates."""
    points = tree["scene"]["objects"]
    radius = next(n["handling"]["capture_m"] for n in tree["nodes"] if n["path"] == "tool")
    cubes = {k: v["position_m"] for k, v in points.items() if v["role"] == "object"}
    occupied, free, anchors = set(), set(), Counter()
    for p in points.values():
        if p["role"] != "target":
            continue
        if "anchor" in p:
            parent = references.vertical(p)
            if parent in cubes:
                anchors[parent] += 1
            continue
        pos = p["position_m"]
        near = [k for k, xyz in cubes.items() if math.dist(xyz, pos) <= radius]
        if not near:
            free.add(tuple(pos))
        elif len(near) == 1:
            occupied.add(near[0])
    return len(cubes), len(free), len(occupied), sum(n == 1 for n in anchors.values())


def compatible(sample, available):
    """A necessary count check for showing a historical example. Never assign live objects."""
    labels = set(sample["targets"])
    starts = {k for k in labels if k.startswith("start_")}
    on = {k for k in labels if k.startswith("on(")}
    need = len(set(sample["order"])), len(labels-starts-on), len(starts), len(on)
    return all(n <= a for n, a in zip(need, available))


def guide(base, method, tree=None):
    if method == "checked":
        return base
    compact = method in ORDERS
    samples = read_json(LIBRARY)
    role = base.split("Fictional example")[0]
    if method == "per_move":
        role = role.replace("Write ONE tool.transfer call with alternating cube,target pairs in order.",
                            "Write ONE tool.transfer(cube,target) call per line, in order.")
    if compact:
        role = role.replace("Write ONE tool.transfer call with alternating cube,target pairs in order.",
                            "Write ONE tool.routine call with order, distinct cubes, then targets in order.")
        role = role.replace("Each pair lifts", "Each move lifts")
        role += ("The first argument is one literal order from "+", ".join(orders(samples))+". "
                 "x is the first named cube, y the second. xyx picks the first cube again for the third move. "
                 "After the order write each cube ID once, then exactly one target per move.\n")
    if method in FILTERED:
        available = support(tree)
        samples = [s for s in samples if compatible(s, available)]
        if not samples:
            return role.rstrip()
    role += ("Past successful programs with placeholder names follow. Adapt to the current request and measured IDs. "
             "x and y stand for different cubes. r and s stand for different targets. temp is a temporary target. "
             "start_x and start_y mean targets at the initial positions of x and y.\n")
    def display(v):
        if method == "per_move":
            return "\n".join(f"tool.transfer({a},{b})" for a, b in zip(v["order"], v["targets"]))
        return format_example(v, compact)
    return role+"\n\n".join(display(v)+"\nwait_remaining()" for v in samples)


def dispatch(raw, tree, slots, request, method):
    if method in ORDERS:
        return (yield from routine.dispatch(raw, tree, slots, request, allowed=allowed()))
    try:
        bound = references.bind(raw, tree, tags=False)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from projection.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result
