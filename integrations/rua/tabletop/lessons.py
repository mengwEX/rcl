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


def guide(base, method):
    if method == "checked":
        return base
    compact = method == "routine"
    samples = read_json(LIBRARY)
    role = base.split("Fictional example")[0]
    if compact:
        role = role.replace("Write ONE tool.transfer call with alternating cube,target pairs in order.",
                            "Write ONE tool.routine call with order, distinct cubes, then targets in order.")
        role = role.replace("Each pair lifts", "Each move lifts")
        role += ("The first argument is one literal order from "+", ".join(orders(samples))+". "
                 "x is the first named cube, y the second. xyx picks the first cube again for the third move. "
                 "After the order write each cube ID once, then exactly one target per move.\n")
    role += ("Past successful programs with placeholder names follow. Adapt to the current request and measured IDs. "
             "x and y stand for different cubes. r and s stand for different targets. temp is a temporary target. "
             "start_x and start_y mean targets at the initial positions of x and y.\n")
    return role+"\n\n".join(format_example(v, compact)+"\nwait_remaining()" for v in samples)


def dispatch(raw, tree, slots, request, method):
    if method == "routine":
        return (yield from routine.dispatch(raw, tree, slots, request, allowed=allowed()))
    try:
        bound = references.bind(raw, tree, tags=False)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from projection.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result
