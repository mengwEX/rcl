"""Learn bounded interface settings from closed-loop development failures."""

import argparse
from collections import Counter
from pathlib import Path

from ..report import require
from ..rsi import fingerprint, read_json, save
from .calibration import strict
from .inference import Inference
from .push import GUIDES, NOMINAL, episode

DISCOVERY = tuple(range(9000, 9016))


def turns(rows):
    return [t for row in rows for t in row["turns"]]


def nominate(rows, tried):
    """Prioritize ineffective duplicate drafts, then missing contract information."""
    events = turns(rows)
    errors = Counter(t["check"].get("error", {}).get("code") for t in events)
    repeat = sum(1 for row in rows for a, b in zip(row["turns"], row["turns"][1:])
                 if a["check"]["status"] == "rejected" and a["generation"]["raw"] == b["generation"]["raw"])
    issues = dict(single=errors["BATCH"], clock=errors["BUDGET"], repeat=repeat)
    pool = [k for k, count in issues.items() if count >= 2 and k not in tried]
    return (max(pool, key=issues.get) if pool else None), issues


def stats(rows):
    events = turns(rows)
    return dict(wins=[r["seed"] for r in rows if strict(r["outcome"])],
                drops=[r["seed"] for r in rows if r["outcome"]["dropped"]],
                calls=len(events), rejected=sum("receipt" not in t for t in events),
                **{k: sum(t["generation"][k] for t in events) for k in ("input_tokens", "output_tokens")})


def decision(a, b):
    old, new = stats(a), stats(b)
    require([r["turns"][0]["rgb"] for r in a] == [r["turns"][0]["rgb"] for r in b], "Initial RGB differs")
    gains = sorted(set(new["wins"])-set(old["wins"]))
    losses = sorted(set(old["wins"])-set(new["wins"]))
    drops = sorted(set(new["drops"])-set(old["drops"]))
    saved = new["output_tokens"]*100 <= 95*old["output_tokens"] and new["rejected"] < old["rejected"]
    budget = all(new[k]*100 <= 110*old[k] for k in ("input_tokens", "output_tokens"))
    keep = not losses and not drops and budget and bool(gains or saved)
    return dict(stats=new, gained=gains, lost=losses, new_drops=drops, budget=budget, accept=keep)


def search(rows, candidate):
    def inspect(data):
        require([r["seed"] for r in data] == list(DISCOVERY), "Development only")
        for r in data:
            require(r["system"] == fingerprint(GUIDES["stroke"]) and r["robot"] == "h1hand",
                    "Expected original sweep guide on H1Hand")
            hand = next(node for node in r["turns"][0]["tree"]["nodes"] if node["path"] == "left.hand")
            require(hand["actions"]["path"]["sweep"] == NOMINAL, "Calibration changed")
    inspect(rows)
    edits, tried, log = [], [], []
    initial = stats(rows)
    for i in range(3):
        name, evidence = nominate(rows, tried)
        if name is None:
            break
        tried.append(name)
        proposed = edits+[name]
        print("Trial", i+1, proposed, evidence, flush=True)
        data = candidate(i+1, proposed)
        inspect(data)
        result = decision(rows, data)
        log.append(dict(edits=proposed, evidence=evidence, **result))
        print(result, flush=True)
        if result["accept"]:
            edits, rows = proposed, data
    return dict(initial=initial, rounds=log, selected=edits, final=stats(rows))


def fit(args):
    from rcl.sim import Humanoid
    rows = [read_json(args.source/f"{seed}.json") for seed in DISCOVERY]
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    images = args.folder/"images"
    images.mkdir(exist_ok=args.resume)
    with Inference(args.model) as agent, Humanoid("push", "h1hand", DISCOVERY[0], sweep=NOMINAL) as sim:
        def candidate(i, edits):
            folder = args.folder/str(i)
            folder.mkdir(exist_ok=args.resume)
            config = folder/"edits.json"
            if config.exists():
                require(read_json(config) == edits, "Attempted a different candidate")
            else:
                save(config, edits)
            data = []
            for seed in DISCOVERY:
                path = folder/f"{seed}.json"
                if not path.exists():
                    save(path, episode(sim, agent, seed, images, "stroke", edits))
                data.append(read_json(path))
                print(i, seed, strict(data[-1]["outcome"]), flush=True)
            return data

        save(args.folder/"learned.json", search(rows, candidate))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--resume", action="store_true")
    fit(p.parse_args())
