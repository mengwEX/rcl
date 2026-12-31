"""Offer copyable rows for a switch map. Reversing every row tests position preferences."""

from . import echo, echo_study, lookup_study, numbered, study

TEST = tuple(range(45696, 45712))
CONTROLS = {"slots_memory": "numbered", "slot_map": "lookup"}
FORWARD, BACK = numbered.ROWS
CONTRASTS = (("slot_map", FORWARD), ("slot_map", BACK), (FORWARD, BACK), ("slots_memory", FORWARD))


def diagnostic(rows):
    scores = lookup_study.diagnostic(rows)
    arity = reference = refused = copied = consistent = 0
    for group in echo_study.sets(rows):
        if not echo_study.eligible(group):
            continue
        for r in group:
            turn = r["turns"][1]
            code = turn["check"].get("error", {}).get("code")
            arity += code == "ARITY"
            reference += code == "NO_REFERENCE"
            refused += turn["check"]["status"] == "rejected"
            options = turn["form"].get("line_choices")
            if options:
                lines = turn["generation"]["raw"].strip().splitlines()
                copied += len(lines) == len(options) and all(a in b for a, b in zip(lines, options))
        if rows[0]["method"] in numbered.MAPS:
            detail = lookup_study.diagnostic(group)
            consistent += detail["correct_rule"] == 4 and detail["same_reply_sets"] == 1
    return dict(**scores, first_arity=arity, first_reference=reference, first_refused=refused,
                copied_rows=copied if rows[0]["method"] in numbered.ROWS+numbered.FRAMES else None,
                same_correct_sets=consistent if rows[0]["method"] in numbered.MAPS else None)


def development(root, folder, stem, methods, dev, test):
    return lookup_study.compare(root, folder, stem, methods, dev, test, controls=CONTROLS,
                                selected=FORWARD, measure=diagnostic)


def report(entries, policy):
    sheet, data = echo_study.report(entries, policy, contrasts=CONTRASTS, diagnostic=diagnostic)
    # The first two registered comparisons are both against the original free-form rule.
    data["both_orders"] = {robot: all(c["supported"] for c in changes[:2])
                           for robot, changes in data["changes"].items()}
    return sheet, data


if __name__ == "__main__":
    study.run("rows", numbered.ROWS, echo.DEV, TEST, choices=echo.CHOICES, prepare=development, evaluate=report)
