"""The exact same timed scan programs offered as complete calls or independent fields."""

from itertools import product

from ..contact.evidence import paired
from ..report import require, table
from ..rsi import fingerprint
from . import paced, paced_study, panel, study
from .calibration import POSES

DEV = tuple(range(47488, 47504))
TEST = tuple(range(47872, 47888))
PAIRS = (("rule_list", "rule_fields"), ("rule_list_back", "rule_fields_back"),
         ("rule_list", "rule_list_back"), ("rule_fields", "rule_fields_back"),
         ("gray", "rule_fields"), ("stale", "rule_fields"))


def decision(row):
    """Check all four choices even if the lamps on one or both panels happen to agree."""
    first = row["turns"][0]
    form, offered = paced.menu(first["tree"], row["method"])
    schema = form.signature(2, reverse=row["method"].endswith("_back"))
    fields = schema["fields"]
    expanded = [schema["template"].format(**dict(zip(fields, choice))) for choice in product(*fields.values())]
    require(expanded == offered and len(set(offered)) == 16, "Changed rule or ordering")
    raw = first["generation"]["raw"].strip()
    valid = raw in offered
    args = raw.split(",") if valid else []
    seed = row["seed"]
    _, mapping, zh = panel.assignment(seed, 0)
    order = paced.directions(seed)
    sides = valid and tuple(args[1:3]) == order
    times = valid and raw.endswith(f',red,{mapping["red"]},blue,{mapping["blue"]})')
    passed = row["outcome"]["strict"]
    return dict(valid_rule=valid, sides=sides, durations=times, exact_rule=sides and times,
                mismatch_passed=passed and not (sides and times), repeated_passed=passed and order[0] == order[1],
                different_passed=passed and order[0] != order[1], en_passed=passed and not zh, zh_passed=passed and zh)


def groups(rows):
    sets = study.group(rows)
    for item, a, b in zip(sets, rows[::2], rows[1::2]):
        item["outcome"]["accurate"] = (item["outcome"]["both"] and decision(a)["exact_rule"]
                                       and decision(b)["exact_rule"])
    return sets


def diagnostic(rows):
    details = [decision(r) for r in rows]
    return dict(accurate=sum(s["outcome"]["accurate"] for s in groups(rows)),
                **{k: sum(d[k] for d in details) for k in details[0]})


def development(*args):
    return paced_study.development(*args, reference="rule_fields", diagnostics=diagnostic)


def report(entries, policy):
    scores = paced_study.evaluate(entries, POSES, policy["arms"], policy["test"], policy["active"])
    changes, supported = {}, {}
    for robot, methods in scores.items():
        rows = {e["name"]: e["rows"] for e in entries if e["robot"] == robot}
        sets = {k: groups(rr) for k, rr in rows.items()}
        for name, data in rows.items():
            methods[name].update(diagnostic(data))
        effects = []
        for a, b in PAIRS:
            old, new = methods[a], methods[b]
            result = paired(sets, a, b, lambda o: o["accurate"])
            result.update(both=paired(sets, a, b, lambda o: o["both"]),
                          new_unstable=paired(sets, a, b, lambda o: o["unstable"])["gained"])
            if (a, b) in PAIRS[:2]:
                result["supported"] = (not old["first_drift"] and not new["first_drift"] and
                                       new["accurate"] >= old["accurate"]+4 and not result["lost"] and
                                       new["strict"] >= old["strict"]+8 and not result["new_unstable"] and
                                       all(new[k] >= old[k] for k in ("repeated_passed", "different_passed",
                                                                       "en_passed", "zh_passed")) and
                                       new["input_tokens"] <= old["input_tokens"])
            effects.append(result)
        changes[robot] = effects
        supported[robot] = all(e["supported"] for e in effects[:2])
    csv = table([dict(robot=r, method=k, **s) for r, methods in scores.items() for k, s in methods.items()])
    return csv, dict(policy=fingerprint(policy), records=fingerprint(entries), changes=changes, both_orders=supported)


if __name__ == "__main__":
    study.run("signatures", paced.RULES, DEV, TEST, prepare=development, evaluate=report)
