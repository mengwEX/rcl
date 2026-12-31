"""A selector and label map can resolve different presses from identical RUA programs."""

from ..report import read, require
from ..rsi import fingerprint, read_json, save, save_rows
from . import echo, echo_study, numbered, study

CONTROL = "slots_memory"
CANDIDATE = "slot_map"
TEST = tuple(range(45312, 45328))


def compare_rule(row, turn):
    """Score an already bound four-line response against the instruction, before looking at motion."""
    require(turn.get("bound") and row["method"] in numbered.MAPS, "Expected a bound channel map")
    _, _, a, b, mapping, _ = echo.assignment(row["seed"], row["branch"])
    parts = turn["generation"]["raw"].split()
    addressed = (parts[1], parts[3]) == ("first."+echo.SIDES[a], "second."+echo.SIDES[b])
    mapped = {k: int(v) for k, v in zip(parts[4::2], parts[5::2])} == mapping
    return addressed, mapped


def diagnostic(rows):
    """Score first responses at 6.8 s separately from subsequent attempts and physical results."""
    same = bound = blocked = sources = times = exact = repeat = four = 0
    for group in echo_study.sets(rows):
        if not echo_study.eligible(group):
            continue
        decisions = [r["turns"][1] for r in group]
        calls = [t.get("bound") for t in decisions]
        same += len({t["generation"]["raw"] for t in decisions}) == 1
        four += all(calls) and len(set(calls)) == 4
        for r, turn in zip(group, decisions):
            raw = turn["generation"]["raw"]
            repeat += raw == r["turns"][0]["generation"]["raw"]
            blocked += turn["check"].get("error", {}).get("code") == "NO_READING"
            if not turn.get("bound"):
                continue
            bound += 1
            if r["method"] not in numbered.MAPS:
                continue
            addressed, mapped = compare_rule(r, turn)
            sources += addressed
            times += mapped
            exact += addressed and mapped
    linked = rows[0]["method"] in numbered.MAPS
    return dict(same_reply_sets=same, four_bound_sets=four, repeated_start=repeat, bound=bound,
                unavailable=blocked, correct_sources=sources if linked else None,
                correct_map=times if linked else None, correct_rule=exact if linked else None)


def compare(root, folder, stem, methods, dev, test, *, controls, selected, measure):
    active, robots = study.settings(root), [study.DEV_ROBOT]
    live = {k: [k, "live"] for k in (*controls, *methods)}
    require(selected in methods and len(live) == len(controls)+len(methods), "Unexpected comparison")
    source, ledger = (root/f"{stem}-{ext}" for ext in ("development.jsonl.gz", "policy.json"))
    entries = []
    for name, original in controls.items():
        entry, = [e for e in read(root/f"{original}-development.jsonl.gz") if e["name"] == name]
        entries.append(entry)
    new = (list(read(source)) if folder is None else
           study.collect(folder, robots, {k: live[k] for k in methods}, dev, echo.CHOICES))
    entries.extend(new)
    scores = echo_study.examine(entries, robots, live, dev, active)[study.DEV_ROBOT]
    for e in entries:
        scores[e["name"]].update(measure(e["rows"]))
    arms = dict(live, hide_past=[selected, "hide_past"], hide_present=[selected, "hide_present"])
    policy = dict(active=active, records=fingerprint(entries), scores=scores, selected=selected,
                  test=list(test), arms=arms)
    if folder is not None:
        save_rows(source, new)
        save(ledger, policy)
    require(policy == read_json(ledger), "Changed measurement lookup policy or development evidence")
    print("Development", {k: (v["strict"], v["complete_sets"], v["four_bound_sets"]) for k, v in scores.items()})
    return policy, new  # Each reused control is replayed by its original study.


def development(root, folder, stem, methods, dev, test):
    return compare(root, folder, stem, methods, dev, test, controls={CONTROL: "numbered"},
                   selected=CANDIDATE, measure=diagnostic)


def report(entries, policy):
    return echo_study.report(entries, policy, contrasts=[(CONTROL, CANDIDATE)], diagnostic=diagnostic)


if __name__ == "__main__":
    study.run("lookup", (CANDIDATE,), echo.DEV, TEST, choices=echo.CHOICES,
              prepare=development, evaluate=report)
