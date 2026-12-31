"""Rebuild the six comparisons specified in contact/PROTOCOL.md from individual trials."""

import argparse
from collections import Counter

from . import orders, records
from .report import HERE, require, table
from .tabletop.update_study import decision, moved_after_stop

CONTRASTS = {
    "selectors": ("visit", "scoped"),
    "delayed": ("journal", "tagged"),
    "signatures": ("rule_list", "rule_fields"),
    "frames": ("map_rows", "per_frame"),
    "prefixes": ("semantic", "revised"),
    "updates": ("tail", "resume"),
}


def compare(study, context, arms, stops):
    """Intersect menu orders within each guide before counting gains and losses."""
    a, b = CONTRASTS[study]
    reverse = dict(orders.PAIRS.get(study, ()))
    n = records.repetitions(study)
    # Across guides the request, initial observation, image and eligibility must agree too.
    common, _ = orders.evaluate(arms[a], arms[b], n)
    require(not common["excluded"], "Unexpected exclusion from a representative comparison")
    guides = []
    for name in (a, b):
        choices = (name, reverse[name]) if reverse else (name,)
        _, sets = orders.evaluate(arms[name], arms[choices[-1]], n)
        seen, moved = (sum(stops[method, kind] for method in choices) for kind in ("seen", "moved"))
        require(moved <= seen <= common["resets"]*len(choices), "Unmatched stop requests")
        guides.append((set(sets["both"]), seen, moved))
    (before, seen_a, moved_a), (after, seen_b, moved_b) = guides
    return dict(study=study, context=context, baseline=a, candidate=b, requires=orders.criterion(study),
                trials_per_guide=n*(2 if reverse else 1), resets=common["resets"],
                before=len(before), after=len(after), gained=len(after-before), lost=len(before-after),
                gained_ids=" ".join(map(str, sorted(after-before))), lost_ids=" ".join(map(str, sorted(before-after))),
                stops_seen_before=seen_a if study == "updates" else "",
                moves_after_stop_before=moved_a if study == "updates" else "",
                stops_seen_after=seen_b if study == "updates" else "",
                moves_after_stop_after=moved_b if study == "updates" else "")


def rows(study, root=HERE, *, development=False):
    guides = CONTRASTS[study]
    methods = set(guides) | {b for a, b in orders.PAIRS.get(study, ()) if a in guides}
    data, stops = {}, Counter()
    for method, context, lang, key, row in records.cases(study, root, development=development):
        if method not in methods:
            continue
        orders.register(data, study, method, context, lang, key, row)
        if study == "updates" and context == "stop":
            seen = decision(row) is not None
            moved = moved_after_stop(row)
            require(seen or not moved, "Movement counted without a stop request")
            stops[method, "seen"] += seen
            stops[method, "moved"] += moved
    contexts = ("all",) if study in records.SHARED else ("h1hand",) if development else ("h1", "h1hand")
    require(set(data) == {(c, "") for c in contexts}, "Missing context")
    for context in contexts:
        arms = data[context, ""]
        require(arms.keys() == methods, "Missing guide or menu order")
        yield compare(study, context, arms, stops)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sheet = table([row for study in CONTRASTS for row in rows(study)])
    path = HERE/"representative.csv"
    if args.write:
        with path.open("x", encoding="utf-8") as f:
            f.write(sheet)
    if args.check:
        require(path.read_text(encoding="utf-8") == sheet, "Changed representative comparisons")
    print(sheet, end="")


if __name__ == "__main__":
    main()
