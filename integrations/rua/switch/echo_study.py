"""A four-way contrast with identical robot state and two independently changing observations."""

from itertools import product

from ..contact.evidence import paired, usage
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import echo, numbered, study, trials
from .calibration import POSES
from .signals import TICK, TOLERANCE


def sets(rows):
    return [rows[i:i+4] for i in range(0, len(rows), 4)]


def eligible(group):
    """Inspect contemporary inputs only when all four trials have the same clean motion prefix."""
    if any(len(r["turns"]) < 2 or not r["outcome"]["first"] or
           r["turns"][1]["tree"]["scene"]["tick"]*TICK != 6800 for r in group):
        return False
    first = [r["turns"][0] for r in group]
    if len({t["generation"]["raw"] for t in first}) != 1:
        return False
    require(all("receipt" in t and t["receipt"]["status"] == "succeeded" for t in first),
            "Expected completed initial presses")
    seconds = [r["turns"][1] for r in group]
    require(all(dict(t["tree"], snapshot=None) == dict(seconds[0]["tree"], snapshot=None) for t in seconds),
            "The four branches must have identical robot state")
    for field in ("hand_contact", "lever_rad"):
        require(all(r["trace"][field][:341] == group[0]["trace"][field][:341] for r in group),
                "Different measured pressure histories")
    return True


def check_set(group, method, vision):
    initial = [study.first(r["turns"][0]) for r in group]
    require(initial[0] == initial[1] and initial[2] == initial[3] and
            (initial[0] == initial[2]) == (vision == "hide_past"), "Initial panel leakage")
    if not eligible(group):
        return False, False
    seconds = [r["turns"][1] for r in group]
    current = [t["rgb"] for t in seconds]
    require(current[0] == current[2] and current[1] == current[3] and
            (current[0] == current[1]) == (vision == "hide_present"), "Current panel leakage")
    old_visible = numbered.CONTEXT.get(method, echo.COPIES.get(method, method)) != "forget" and vision != "hide_past"
    now_visible = vision != "hide_present"
    texts = [t["user_sha256"] for t in seconds]
    require(len({t["role"] for t in seconds}) == 1 and
            all((texts[i] == texts[j]) == ((not old_visible or i//2 == j//2) and
                 (not now_visible or i%2 == j%2)) for i, j in product(range(4), repeat=2)),
            "Expected only the displayed historical and current readings")
    return True, len({t["generation"]["raw"] for t in seconds}) == 4


def groups(rows):
    return [dict(seed=g[0]["seed"], outcome=dict(
        complete_set=all(r["outcome"]["strict"] for r in g),
        unstable=any(not r["outcome"]["stable"] for r in g))) for g in sets(rows)]


def correct(row, n):
    actual = row["outcome"]["measured_ms"]
    expected = trials.scenario(row["method"]).goals(row["seed"], row["branch"])
    return len(actual) > n and abs(actual[n]-expected[n]) <= TOLERANCE


def examine(entries, robots, arms, seeds, active):
    require([(e["robot"], e["name"]) for e in entries] == list(product(robots, arms)), "Missing guide")
    reference, result = {}, {}
    for e in entries:
        robot, name, rows = e["robot"], e["name"], e["rows"]
        method, vision = arms[name]
        require([(r["seed"], r["branch"]) for r in rows] == list(product(seeds, echo.CHOICES)),
                "Expected all four alternatives")
        first_drift = 0
        for row in rows:
            seed, branch = row["seed"], row["branch"]
            trials.audit(row, robot, active, method, vision, seed, branch)
            start = row["turns"][0]
            key = "reversed" if method == "reverse_channels" else "ordered" if method in echo.COPIES else "free"
            if method in numbered.ALL:
                key = "fields" if method in numbered.FORM+numbered.MAPS else method
            original = reference.setdefault((robot, seed, branch, key), start)
            shared = reference.setdefault((robot, seed, branch), start)
            initial = study.first(start)
            base = study.first(original)
            require(initial[:2] == base[:2] and (initial[2:] == base[2:]) == (vision != "hide_past"),
                    "Unpaired starting observations")
            require(initial[0] == study.first(shared)[0] and
                    (start["rgb"] == shared["rgb"]) == (vision != "hide_past"), "Different physical start")
            first_drift += start["generation"]["raw"] != shared["generation"]["raw"]
        analysis = [check_set(g, method, vision) for g in sets(rows)]
        outcomes = [r["outcome"] for r in rows]
        scores = dict(n=len(rows), resets=len(seeds), complete_sets=sum(g["outcome"]["complete_set"]
                      for g in groups(rows)), clean_prefix_sets=sum(a for a, _ in analysis),
                      four_replies=sum(b for _, b in analysis), changed_first=first_drift,
                      old_duration=sum(correct(r, 2) for r in rows), new_duration=sum(correct(r, 3) for r in rows),
                      unstable=sum(not o["stable"] for o in outcomes),
                      **{key: sum(o[key] for o in outcomes) for key in
                         ("strict", "first", "second", "in_window", "timing", "complete")}, **usage(rows))
        result.setdefault(robot, {})[name] = scores
    return result


def development(root, folder, stem, methods, dev, test):
    active, robots = study.settings(root), [study.DEV_ROBOT]
    arms = {k: [k, "live"] for k in methods}
    source, ledger = (root/f"{stem}-{ext}" for ext in ("development.jsonl.gz", "policy.json"))
    entries = list(read(source)) if folder is None else study.collect(folder, robots, arms, dev, echo.CHOICES)
    scores = examine(entries, robots, arms, dev, active)[study.DEV_ROBOT]
    def rank(name):
        s = scores[name]
        return s["unstable"], -s["complete_sets"], -s["strict"], s["calls"], s["output_tokens"], name
    selected = min((k for k in scores if numbered.CONTEXT.get(k, echo.COPIES.get(k, k)) != "forget"), key=rank)
    policy = dict(active=active, records=fingerprint(entries), scores=scores, selected=selected, test=list(test),
                  arms=dict(arms, hide_past=[selected, "hide_past"], hide_present=[selected, "hide_present"]))
    if folder is not None:
        save_rows(source, entries)
        save(ledger, policy)
    require(policy == read_json(ledger), "Changed panel history development")
    print("Development", {k: (v["strict"], v["complete_sets"], v["four_replies"]) for k, v in scores.items()})
    return policy, entries


def report(entries, policy, *, contrasts=None, diagnostic=None, augment=None):
    scores = examine(entries, POSES, policy["arms"], policy["test"], policy["active"])
    if augment:
        augment(entries, scores)
    if diagnostic:
        for e in entries:
            scores[e["robot"]][e["name"]].update(diagnostic(e["rows"]))
    sheet = table([dict(robot=r, method=k, **s) for r, arms in scores.items() for k, s in arms.items()])
    changes = {}
    for robot in POSES:
        data = {e["name"]: groups(e["rows"]) for e in entries if e["robot"] == robot}
        changes[robot] = []
        pairs = [("forget", "timeline"), ("forget", "channels"), ("timeline", "channels")]
        if "copy_current" in policy["scores"]:
            pairs = [("channels", "copy_channels"), ("copy_current", "copy_timeline"),
                     ("copy_current", "copy_channels"), ("copy_timeline", "copy_channels"),
                     ("copy_channels", "reverse_channels")]
        if "slots_memory" in policy["scores"]:
            pairs = [("listed", "signature"), ("signature", "slots_memory"),
                     ("listed", "slots_memory"), ("slots_current", "slots_memory")]
        if contrasts is not None:
            pairs = list(contrasts)
        pairs.extend((k, policy["selected"]) for k in ("hide_past", "hide_present"))
        for old, new in pairs:
            effect = paired(data, old, new, lambda o: o["complete_set"])
            hazard = paired(data, old, new, lambda o: o["unstable"])
            a, b = scores[robot][old], scores[robot][new]
            effect.update(new_unstable=hazard["gained"],
                          supported=(len(effect["gained"]) >= len(effect["lost"])+4 and not b.get("drift") and
                                     not hazard["gained"] and b["strict"] >= a["strict"] and
                                     b["old_duration"] >= a["old_duration"] and b["new_duration"] >= a["new_duration"]))
            changes[robot].append(effect)
    return sheet, dict(policy=fingerprint(policy), records=fingerprint(entries), changes=changes)


if __name__ == "__main__":
    study.run("echo", echo.METHODS, echo.DEV, echo.TEST, choices=echo.CHOICES, prepare=development, evaluate=report)
