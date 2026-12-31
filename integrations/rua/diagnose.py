"""Locate RUA's first recorded difficulty in development. Never open a confirmation archive."""

import argparse
import json
import shlex
from collections import Counter, defaultdict

from . import records
from .report import HERE, require, table
from .scorecard import assess

PROBLEMS = {"rejected", "failed", "interrupted"}
OTHER = {"previewed", "remembered", "succeeded", "valid"}


def decision(turn):
    event = turn.get("result") or turn.get("receipt") or turn["check"]
    require(event["status"] in PROBLEMS | OTHER, "Unclassified result")
    return event


def inspect(turns):
    """Measure the immediate reply after the first rejection, independently of final success."""
    require(turns, "Empty operator trace")
    events = [decision(t) for t in turns]
    first = next((i for i, v in enumerate(events) if v["status"] in PROBLEMS), None)
    blocked = next((i for i, v in enumerate(events) if v["status"] == "rejected"), None)
    retry = None
    if blocked is not None:
        retry = "no_next_reply"
        if blocked+1 < len(turns):
            at, following = turns[blocked:blocked+2]
            if at["generation"]["raw"] == following["generation"]["raw"]:
                retry = "repeated"
            elif events[blocked+1]["status"] == "rejected":
                retry = "changed_rejected"
            else:
                retry = "changed_not_rejected"
    progressed = blocked is not None and any(
        (turn.get("receipt") or {}).get("elapsed_ms", 0) > 0 or
        any((leg.get("receipt") or {}).get("elapsed_ms", 0) > 0
            for leg in (turn.get("result") or {}).get("legs", []))
        for turn in turns[blocked+1:])
    if first is None:
        return None, retry, progressed
    event = events[first]
    scene = turns[first]["tree"]["scene"]
    return (event["status"], (event.get("error") or {}).get("code"), first+1,
            scene["tick"]*scene["tick_ms"]), retry, progressed


def rule_agreement(study, row):
    """Where one rule covers the remaining presses, check the rule even on physical passes."""
    from .switch import lookup_study, paced, panel, signature_study

    turns = row["turns"]
    if study in ("lookup", "rows", "frames") and len(turns) > 1:
        turn = turns[1]
        scene = turn["tree"]["scene"]
        if turn.get("bound") and scene["tick"]*scene["tick_ms"] == 6800:
            return lookup_study.compare_rule(row, turn)
    if study == "signatures":
        detail = signature_study.decision(row)
        if detail["valid_rule"]:
            return detail["sides"], detail["durations"]
    if study == "paced" and row["method"] in paced.TWO:
        first = turns[0]
        raw = first["generation"]["raw"].strip()
        if raw in paced.menu(first["tree"], row["method"])[1]:
            _, mapping, _ = panel.assignment(row["seed"], 0)
            return (raw.split(",")[1:3] == ["left", "right"],
                    raw.endswith(f',red,{mapping["red"]},blue,{mapping["blue"]})'))


def sample(study, context, row, score):
    """Keep measured task symptoms distinct from parser or execution errors."""
    o = row["outcome"]
    signals = {}
    if study in records.PUSH:
        signals.update(no_contact=not o["hand_contact_ticks"], dropped=o["dropped"])
    elif study in records.MAZE+records.SIGNS:
        signals.update(wall=o["wall_ticks"] > 0, fall=o["terminated"])
        if study in records.MAZE:
            signals.update(short_route=o["reached"] < 4, short_hold=o["held_ticks"] < 50)
        else:
            signals.update(missed_prefix=not row["score"]["prefix"], short_hold=not row["score"]["held"])
    elif study in records.LEVER:
        signals.update(missed_first_pair=not o["first"], missed_second_pair=not o["second"], unstable=not o["stable"],
                       unfinished=not o["complete"], outside_window=not o["in_window"])
        rule = rule_agreement(study, row)
        if rule is not None:
            signals.update(wrong_source=not rule[0], wrong_map=not rule[1],
                           passed_with_wrong_rule=score.strict and not all(rule),
                           failed_with_exact_rule=not score.strict and all(rule))
    elif study in records.FETCH:
        signals.update(no_contact=not o["touched"], no_lift=context == "pick" and not o["lifted"],
                       missed_goal=not o["success"], dropped=o["dropped"])
    elif study in records.TABLETOP:
        signals.update(missed_first=not o["first"], incomplete=o["stages"] < o["required"],
                       not_clear=not o["clear"], dropped=o["dropped"], strict_only=score.strict and not score.primary)
        if study == "updates":
            from .tabletop.update_study import moved_after_stop
            signals["after_stop"] = moved_after_stop(row)
    return [name for name, value in signals.items() if value]


def group(study, method, context, language, data):
    counters = Counter(eligible=0, strict=0, primary=0, incidents=0, rejected=0, strict_with_rejection=0,
                       advanced_after_rejection=0, advanced_and_strict=0, passed_without_error=0,
                       missed_without_error=0)
    retries, symptoms = Counter(), Counter()
    issues, examples = {}, {}
    for key, score, first, retry, progressed, signals in data:
        if not score.eligible:
            continue
        counters.update(eligible=1, strict=int(score.strict), primary=int(score.primary),
                        incidents=int(score.incident), rejected=int(retry is not None),
                        strict_with_rejection=int(retry is not None and score.strict),
                        advanced_after_rejection=int(progressed),
                        advanced_and_strict=int(progressed and score.strict),
                        passed_without_error=int(not first and score.primary),
                        missed_without_error=int(not first and not score.primary))
        if retry:
            retries[retry] += 1
        symptoms.update(signals)
        new = [name for name in signals if name not in examples]
        if first or not score.primary or new:
            args = [study, str(key), "--development", "--method", method, "--context", context]
            if language:
                args += ["--language", language]
            command = shlex.join(["python3", "-m", "integrations.rua.case", *args])
            examples.update(dict.fromkeys(new, command))
        if first or not score.primary:
            state, code, turn, ms = first or ("missed_without_error", None, None, None)
            if (state, code) not in issues:
                issues[state, code] = dict(status=state, code=code, episodes=0, strict=0, example_turn=turn,
                                           example_ms=ms, example=command)
            bucket = issues[state, code]
            bucket["episodes"] += 1
            bucket["strict"] += int(score.strict)
    firsts = sorted(issues.values(), key=lambda v: -v["episodes"])
    require(sum(b["episodes"] for b in firsts)+counters["passed_without_error"] == counters["eligible"],
            "First problem counts do not add up")
    require(sum(retries.values()) == counters["rejected"], "Missing second replies")
    return dict(method=method, context=context, language=language, episodes=len(data),
                excluded=len(data)-counters["eligible"], counts=dict(counters), after_rejection=dict(retries),
                symptoms=dict(symptoms), examples=examples, first=firsts)


def report(study, method=None, context=None, language=None, *, root=HERE):
    groups = defaultdict(dict)
    for m, c, lang, key, row in records.cases(study, root, development=True):
        if ((method and m != method) or (context and c != context) or (language and lang != language)):
            continue
        score = assess(study, row)
        part = groups[m, c, lang]
        require(key not in part, "Duplicate development case")
        part[key] = (key, score, *inspect(row["turns"]), sample(study, c, row, score))
    require(groups, "No matching development cases")
    return dict(study=study, split="development",
                groups=[group(study, *ids, list(items.values())) for ids, items in groups.items()])


def render(summary):
    lines = [summary["study"]+" · development · symptoms may overlap"]
    for block in summary["groups"]:
        n = Counter(block["counts"])
        title = " ".join(v for v in (block["method"], block["context"], block["language"]) if v)
        lines.append(f"\n{title}    strict {n['strict']}/{n['eligible']}   primary {n['primary']}/{n['eligible']}"
                     f"   excluded {block['excluded']}   incidents {n['incidents']}")
        lines.append(f"  Rejection in {n['rejected']} episodes, {n['strict_with_rejection']} strict passes")
        lines.append(f"  {n['advanced_after_rejection']} advanced the clock again after rejection,"
                     f" {n['advanced_and_strict']} of these passed strictly")
        for k in ("after_rejection", "symptoms"):
            if block[k]:
                lines.append("  "+k+"  "+"  ".join(f"{a}={b}" for a, b in block[k].items()))
        for name in ("passed_with_wrong_rule", "failed_with_exact_rule"):
            if name in block["examples"]:
                lines.append(f"  {name}    "+block["examples"][name])
        for b in block["first"]:
            problem = " ".join(x for x in (b["status"], b["code"]) if x)
            where = f" (turn {b['example_turn']}, {b['example_ms']} ms)" if b["example_turn"] else ""
            lines.append(f"  {b['episodes']} × {problem}, {b['strict']} strict passes. Example{where}")
            lines.append("    "+b["example"])
    return "\n".join(lines)


def repeated_input(a, b):
    """Compare recorded model inputs. Some early archives did not record a role digest."""
    def digests(t):
        return t.get("role", t.get("role_sha256")), t.get("user_sha256"), t.get("rgb")

    pairs = list(zip(digests(a), digests(b)))
    if any(x and y and x != y for x, y in pairs):
        return "changed_input"
    if all(x and y for x, y in pairs):
        return "same_input"
    return "unknown_input"


def overview(root=HERE):
    """Count recorded decisions, never average scores or treat repeated fixtures as independent."""
    rows, totals = [], Counter()
    for study in records.STUDIES:
        if study == "approach":
            continue
        n = Counter(episodes=0, eligible=0, rejected=0, repeated=0, changed_input=0, same_input=0,
                    unknown_input=0, changed_rejected=0, changed_not_rejected=0, no_next_reply=0,
                    advanced_after_rejection=0, advanced_and_strict=0)
        for *_, row in records.cases(study, root, development=True):
            n["episodes"] += 1
            score = assess(study, row)
            if not score.eligible:
                continue
            n["eligible"] += 1
            turns = row["turns"]
            _, retry, progressed = inspect(turns)
            if retry is None:
                continue
            n["rejected"] += 1
            n[retry] += 1
            if retry == "repeated":
                i = next(i for i, t in enumerate(turns) if decision(t)["status"] == "rejected")
                n[repeated_input(turns[i], turns[i+1])] += 1
            n["advanced_after_rejection"] += int(progressed)
            n["advanced_and_strict"] += int(progressed and score.strict)
        require(n["changed_input"]+n["same_input"]+n["unknown_input"] == n["repeated"],
                "Missing input comparison")
        require(n["repeated"]+n["changed_rejected"]+n["changed_not_rejected"]+n["no_next_reply"] == n["rejected"],
                "Unclassified reply")
        totals.update(n)
        rows.append(dict(study=study, **n))
    return rows+[dict(study="total", **totals)]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", choices=records.STUDIES+("overview",))
    p.add_argument("--method")
    p.add_argument("--context", help="Robot or task")
    p.add_argument("--language", choices=("en", "zh"), help="Only for separately tagged language cohorts")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    try:
        if args.study == "overview":
            if args.method or args.context or args.language:
                p.error("Choose an individual study to filter conditions")
            rows = overview()
            print(json.dumps(rows, indent=2) if args.json else table(rows).rstrip())
            return
        result = report(args.study, args.method, args.context, args.language)
    except (ValueError, FileNotFoundError) as exc:
        p.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))


if __name__ == "__main__":
    main()
