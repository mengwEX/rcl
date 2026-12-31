"""Restrict each position to its declared measurement frame, preserving the operator's choice of side."""

from collections import Counter

from . import echo, echo_study, lookup_study, numbered, row_study, study

TEST = tuple(range(47104, 47120))
CONTROLS = {m: "rows" for m in numbered.ROWS}
FORWARD, BACK = numbered.FRAMES
CONTRASTS = (*zip(numbered.ROWS, numbered.FRAMES), numbered.ROWS, numbered.FRAMES)


def diagnostic(rows):
    counts = Counter()
    for group in echo_study.sets(rows):
        if not echo_study.eligible(group):
            continue
        for row in group:
            t = row["turns"][1]
            fields = t["generation"]["raw"].split()
            if len(fields) == 8 and fields[0] == "1" and fields[2] == "2":
                counts[fields[1].partition(".")[0], fields[3].partition(".")[0]] += 1
            if t["check"].get("error", {}).get("code") == "WRONG_FRAME":
                counts["wrong_frame"] += 1
    return dict(**row_study.diagnostic(rows), first_twice=counts["first", "first"],
                second_twice=counts["second", "second"], in_order=counts["first", "second"],
                out_of_order=counts["second", "first"], wrong_frame=counts["wrong_frame"])


def development(root, folder, stem, methods, dev, test):
    return lookup_study.compare(root, folder, stem, methods, dev, test, controls=CONTROLS,
                                selected=FORWARD, measure=diagnostic)


def report(entries, policy):
    sheet, data = echo_study.report(entries, policy, contrasts=CONTRASTS, diagnostic=diagnostic)
    data["both_orders"] = {robot: all(c["supported"] for c in changes[:2])
                           for robot, changes in data["changes"].items()}
    return sheet, data


if __name__ == "__main__":
    study.run("frames", numbered.FRAMES, echo.DEV, TEST, choices=echo.CHOICES, prepare=development, evaluate=report)
