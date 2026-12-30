"""Evaluate one observation-format proposal at a time on twelve development scenes."""

from collections import Counter

from rcl.language import compile_rcl

from ..contact.evidence import usage
from ..contact.inference import checkpoint
from ..report import require
from ..rsi import fingerprint
from .calibration import strict
from .trials import registration, role

DEV = tuple(range(11100, 11112))
ROBOT = "h1hand"


def first_named(row):
    """Look only at checked, issued first movement commands."""
    for turn in row["turns"]:
        if "receipt" in turn:
            for step in compile_rcl(turn["check"]["canonical"])["steps"]:
                if "do" in step:
                    return step["do"][0].get("ref")


def stats(rows):
    return dict(wins=[r["seed"] for r in rows if strict(r["outcome"])],
                wall=[r["seed"] for r in rows if r["outcome"]["wall_ticks"]],
                falls=[r["seed"] for r in rows if r["outcome"]["terminated"]], **usage(rows))


def nominate(rows, tried):
    faults = Counter()
    for row in rows:
        o = row["outcome"]
        if strict(o):
            continue
        expected = registration(row["seed"])[0]
        if first_named(row) not in (None, expected[0]):
            faults["legend"] += 1
        if o["reached"] == 4 and o["ticks"] < 1000:
            faults["clock"] += 1
        if 1 < o["reached"] < 4:
            faults["memory"] += 1
        for t in row["turns"]:
            code = t["check"].get("error", {}).get("code")
            if code == "BUDGET":
                faults["single"] += 1
            elif code:
                faults["points"] += 1
            if "left.hand" in t["generation"]["raw"]:
                faults["base"] += 1
    options = sorted(n for n, count in faults.items() if count >= 2 and n not in tried)
    return (max(options, key=faults.get) if options else None), dict(sorted(faults.items()))


def select(rows, query):
    def check(data, chosen):
        require([r["seed"] for r in data] == list(DEV), "Use only the Maze discovery split")
        require(all(r["robot"] == ROBOT and r["operator"] == checkpoint()
                    and r["system"] == fingerprint(role(chosen)) for r in data), "Different operator or role")
    edits, tried, log = [], [], []
    check(rows, edits)
    initial = stats(rows)
    for index in range(1, 5):
        name, counts = nominate(rows, tried)
        if name is None:
            break
        tried.append(name)
        proposed = edits+[name]
        trial = query(index, proposed)
        check(trial, proposed)
        for a, b in zip(rows, trial):
            require(a["instruction"] == b["instruction"] and a["turns"][0]["rgb"] == b["turns"][0]["rgb"]
                    and a["turns"][0]["tree"]["scene"] == b["turns"][0]["tree"]["scene"],
                    "Changed initial observations")
        a, b = stats(rows), stats(trial)
        gains = sorted(set(b["wins"])-set(a["wins"]))
        losses = sorted(set(a["wins"])-set(b["wins"]))
        bad = any(set(b[k])-set(a[k]) for k in ("wall", "falls"))
        cost = all(b[k] <= (2.0 if gains else 1.1)*a[k] for k in ("input_tokens", "output_tokens"))
        accept = not bad and not losses and cost and bool(gains or b["output_tokens"]*100 <= a["output_tokens"]*95)
        log.append(dict(edits=proposed, counts=counts, stats=b, accept=accept,
                        gained=gains, lost=losses, new_incidents=bad, cost_pass=cost))
        if accept:
            edits, rows = proposed, trial
    return dict(initial=initial, rounds=log, selected=edits, final=stats(rows))
