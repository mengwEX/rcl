"""Study one explicit correction after a rejected form. The same choices serve two device profiles."""

from collections import Counter

from rcl import selection

from .report import require

METHODS = ("retry_copy", "retry_select")
BACK = tuple(m+"_back" for m in METHODS)
ALL = METHODS+BACK
PROBLEMS = ("ARITY", "SYNTAX", "NO_REFERENCE", "LIMIT", "NO_CHOICE")
COPY = """The previous reply was rejected. No motion occurred. Choose ONE exact line from each list
in fields, in the given order. Return only those lines, no quotes, extra text or explanations."""
INDEX = """The previous reply was rejected. No motion occurred. Choose ONE key from each object
in fields, in the given order. Return only select(...) with one bare integer per field separated by
commas. Do not copy the values or add explanations."""


def eligible(turn):
    problem = turn.get("result") or turn.get("check") or {}
    return (problem.get("status") == "rejected" and not problem.get("legs") and "receipt" not in turn
            and (problem.get("error") or {}).get("code") in PROBLEMS)


def offer(tree, prior, slots, fields, method):
    if method not in ALL or not prior or not eligible(prior[-1]):
        return None
    # At most one offer for a particular observation. Consume the original attempt budget.
    if any(t["tree"]["snapshot"] == tree["snapshot"] for t in prior[:-1]):
        return None
    last = prior[-1]
    issue = last.get("result") or last["check"]
    options = [row[::-1] for row in fields] if method in BACK else fields
    return selection.repair(tree, last["tree"], issue, options, slots=slots)


def literal(method):
    require(method in ALL, "Expected a repair condition")
    return method in (METHODS[0], BACK[0])


def present(form, method):
    return (COPY if literal(method) else INDEX), form.rows(literal=literal(method))


def _prefix(row):
    result = []
    for turn in row["turns"]:
        # No generation times, random snapshot identifiers or future observations.
        result.append((turn.get("role", turn.get("role_sha256")), turn["user_sha256"], turn["rgb"],
                       turn["generation"]["raw"]))
        if eligible(turn):
            break
    return result


def effects(base, rows, *, table):
    """Separate changes in the original proposal from outcomes after a rejected proposal."""
    require(len(base) == len(rows) > 0, "Expected matched episodes")
    out = Counter(drift=0, offered=0, repeated=0, accepted=0, repair_passed=0)
    for a, b in zip(base, rows):
        item = "task" if table else "branch"
        require(a["seed"] == b["seed"] and a[item] == b[item] and a["instruction"] == b["instruction"],
                "Unpaired correction")
        if _prefix(a) != _prefix(b):
            out["drift"] += 1
        attempts = []
        for i, t in enumerate(b["turns"]):
            change = t["result"] if table else t.get("form", {})
            if "repair_fields" in change:
                require(i > 0 and eligible(b["turns"][i-1]), "Unexpected correction")
                attempts.append((b["turns"][i-1], t))
        if attempts:
            out["offered"] += 1
            previous, answer = attempts[0]
            out["repeated"] += previous["generation"]["raw"] == answer["generation"]["raw"]
            valid = answer["result"]["status"] == "succeeded" if table else "receipt" in answer
            out["accepted"] += valid
            out["repair_passed"] += bool(valid and b["outcome"]["strict"])
    return dict(out)


def choose(scores, control, *, table):
    """Compare development totals. A failed screen still names a candidate for diagnosis."""
    whole, harm = ("all_three", "hazard") if table else ("complete_sets", "unstable")
    old = scores[control]

    def rank(name):
        v = scores[name]
        return (v["drift"], v[harm], -v[whole], -v["strict"], -v["repair_passed"], v["output_tokens"], name)

    selected = min(METHODS, key=rank)
    winner = scores[selected]
    improved = (not winner["drift"] and winner[harm] <= old[harm] and winner[whole] >= old[whole]
                and winner["strict"] >= old["strict"]+4 and winner["repair_passed"] >= 4)
    return selected, improved
