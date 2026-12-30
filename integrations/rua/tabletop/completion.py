"""Distinguish physical passes from deadlines actively met by the operator."""

import argparse
from collections import defaultdict
from pathlib import Path

from ..records import TABLETOP, tabletop_tasks
from ..report import read, require, table
from ..rsi import fingerprint, read_json
from .calibration import ROOT
from .tasks import CUBES, HORIZON, TICK, Z


def loads(trace):
    """Compress changes in simultaneous bilateral lifts for display, leaving the task score untouched."""
    events, previous, multiple = [], (), 0
    for t in trace["ticks"]:
        raised = tuple(k for k in CUBES if all(t["touch"][k]) and t["objects"][k][2] > Z+.040)
        if raised and raised != previous:
            events.append("+".join(raised))
        previous = raised
        multiple += len(raised) > 1
    return events, multiple


def completion(row):
    results = [t["result"] if "result" in t else t.get("receipt", t.get("check")) for t in row["turns"]]
    last = results[-1]
    if "legs" in last:
        leg = last["legs"][-1] if last["legs"] else {}
        receipt = leg.get("receipt")
        wait = leg.get("source", "").startswith("wait_ms(")
    else:
        receipt = last
        wait = row["turns"][-1]["generation"]["raw"].strip().startswith("wait_ms(")
    o = row["outcome"]
    elapsed = HORIZON-o["used"]
    require(0 <= elapsed <= HORIZON and row["end"]["scene"]["remaining_ms"] == elapsed*TICK,
            "Inconsistent episode tail")
    explicit = bool(wait and not elapsed and receipt and receipt.get("reports") == [] and
                    last["status"] == "succeeded" and receipt["status"] == "succeeded" and
                    receipt["elapsed_ms"] >= 400)
    clean = all(r["status"] in ("succeeded", "previewed") for r in results)
    _, multiple = loads(row["trace"])
    return dict(strict=int(o["strict"]), active_wait=int(explicit), strict_wait=int(o["strict"] and explicit),
                clean_wait=int(o["strict"] and explicit and clean),
                multi_load=int(bool(multiple)), multi_load_ticks=multiple,
                strict_with_remaining_time=int(o["strict"] and bool(elapsed)),
                strict_after_rejection=int(o["strict"] and any(r["status"] == "rejected" for r in results)))


def summary(root, studies, dev):
    result = []
    for study in studies:
        base = study+("-development" if dev else "")
        data = defaultdict(list)
        hashes = {}
        for entry in read(root/f"{base}.jsonl.gz"):
            row, method = entry["row"], entry["method"]
            data[method].append((row["task"], completion(row)))
            hashes.setdefault(method, []).append(fingerprint(row))
        if not dev:
            report = read_json(root/f"{study}.json")
            if study == "workbench":
                report = report["results"]["table"]
            require(fingerprint(list(hashes.items())) == report["records"], "Changed confirmation traces")
        for method, records in data.items():
            for task in (*tabletop_tasks(study), "all"):
                part = [v for k, v in records if k == task or task == "all"]
                result.append(dict(study=study, method=method, task=task, n=len(part),
                                   **{k: sum(v[k] for v in part) for k in part[0]}))
    return table(result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--studies", nargs="+", choices=TABLETOP, default=TABLETOP)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--dev", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    if args.dev and (args.write or args.check):
        p.error("The saved table covers confirmation only")
    if (args.write or args.check) and tuple(args.studies) != TABLETOP:
        p.error("The saved table covers every tabletop comparison")
    csv = summary(args.root, args.studies, args.dev)
    target = args.root/"completion.csv"
    if args.write:
        with target.open("x") as stream:
            stream.write(csv)
    if args.check:
        require(csv == target.read_text(), "Completion table drift")
    print(csv)


if __name__ == "__main__":
    main()
