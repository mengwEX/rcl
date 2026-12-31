"""Screen development replies before reusing them as examples. This does not train or deploy a policy."""

import argparse
import io
from collections import defaultdict
from contextlib import redirect_stdout
from itertools import product
from pathlib import Path

from .. import diagnose
from ..contact.evidence import ROOT
from ..report import require
from ..rsi import read_json, save
from . import (
    echo,
    frame_study,
    numbered,
    paced,
    paced_study,
    panel,
    row_study,
    signature_study,
)

STUDIES = {
    "rows": (row_study, numbered.ROWS, echo.DEV, echo.CHOICES, (numbered.ROWS,)),
    "frames": (frame_study, numbered.FRAMES, echo.DEV, echo.CHOICES, (numbered.FRAMES,)),
    "paced": (paced_study, paced.METHODS, panel.DEV, panel.CHOICES,
              (("rescan", "rescan_back"), ("early_rescan", "early_rescan_back"))),
    "signatures": (signature_study, paced.RULES, signature_study.DEV, panel.CHOICES, signature_study.PAIRS[2:4]),
}


def rule(study, seed):
    """A coverage label, used offline only. The output source must come from a verified reply."""
    if study in ("frames", "rows"):
        _, _, a, b, mapping, _ = echo.assignment(seed, 0)
        sides = ["first."+echo.SIDES[a], "second."+echo.SIDES[b]]
    else:
        _, mapping, _ = panel.assignment(seed, 0)
        sides = paced.directions(seed) if study == "signatures" else ("left", "right")
    return [*sides, mapping["red"], mapping["blue"]]


def screen(study, rows):
    """Reasons can overlap. Preserve every failure even if the final measured holds were right."""
    reasons = []
    if any(not r["outcome"]["strict"] for r in rows):
        reasons.append("physics")
    if any(diagnose.decision(t)["status"] in diagnose.PROBLEMS for r in rows for t in r["turns"]):
        reasons.append("error")
    if any(diagnose.rule_agreement(study, r) != (True, True) for r in rows):
        reasons.append("rule")
    index = int(study in ("frames", "rows"))
    replies = {r["turns"][index]["generation"]["raw"] for r in rows if len(r["turns"]) > index}
    if len(replies) != 1 or any(len(r["turns"]) <= index for r in rows):
        reasons.append("inconsistent")
    return dict(reasons=reasons) if reasons else dict(source=replies.pop())


def derive(study, root=ROOT):
    module, methods, seeds, branches, pairs = STUDIES[study]
    # Run the original development audit, including policy digest and complete paired observations.
    with redirect_stdout(io.StringIO()):
        policy, entries = module.development(root, None, study, methods, seeds, module.TEST)
    groups = {e["name"]: e["rows"] for e in entries}
    reports = []
    for a, b in pairs:
        grouped = defaultdict(list)
        for method in (a, b):
            rows = groups[method]
            require([(r["seed"], r["branch"]) for r in rows] == list(product(seeds, branches)),
                    "Missing or unpaired development branch")
            for row in rows:
                grouped[row["seed"]].append(row)
        samples, rejected, classes = [], [], set()
        for seed, rows in grouped.items():
            instructions = {r["instruction"] for r in rows}
            require(len(instructions) == 1, "Mismatched development requests")
            label = rule(study, seed)
            classes.add(tuple(label))
            decision = screen(study, rows)
            if "source" in decision:
                samples.append(dict(seed=seed, instruction=instructions.pop(), rule=label, **decision))
            else:
                rejected.append(dict(seed=seed, **decision))
        covered = {tuple(s["rule"]) for s in samples}
        missing = sorted(classes-covered)
        reports.append(dict(methods=[a, b], executions_per_start=2*len(branches), starts=len(grouped),
                            distinct_rules=len(classes), covered=len(covered),
                            missing=[list(k) for k in missing], samples=samples, rejected=rejected,
                            coverage_complete=not missing))
    return dict(study=study, development=policy["records"], groups=reports)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study", choices=STUDIES)
    p.add_argument("--root", type=Path, default=ROOT)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true")
    modes.add_argument("--check", action="store_true")
    args = p.parse_args()
    if args.study and (args.write or args.check):
        p.error("The saved report covers every development comparison")
    data = [derive(k, args.root) for k in ([args.study] if args.study else STUDIES)]
    target = args.root/"demonstrations.json"
    if args.write:
        save(target, data)
    if args.check:
        require(read_json(target) == data, "Changed example eligibility")
    for trial in data:
        for g in trial["groups"]:
            print(trial["study"], *g["methods"], len(g["samples"]), "of", g["starts"], "starts eligible,",
                  g["covered"], "of", g["distinct_rules"], "rules covered")


if __name__ == "__main__":
    main()
