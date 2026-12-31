"""Make an offline bilingual viewer from paired live confirmations and check its numbers against CSVs."""

import argparse
import csv
import json
from pathlib import Path

from . import orders
from .contact.calibration import strict as push_pass
from .navigation.calibration import strict as maze_pass
from .navigation.junction import exit_index
from .records import (
    LEVER,
    MEMORY,
    SHARED,
    SIGNS,
    STUDIES,
    TABLETOP,
    cases,
    directory,
    repetitions,
    tabletop_tasks,
)
from .report import HERE, require
from .switch import echo, guides, numbered, paced, panel, signature_study
from .tabletop.completion import completion, loads
from .tabletop.update_study import moved_after_stop

DEFAULT = HERE/"inspector.html"


def result(study, row):
    o = row["outcome"]
    if study in ("push", "hands", "layout"):
        return [int(not o["started_in_goal"]), int(push_pass(o)), o["hand_contact_ticks"],
                round(o["best_m"]*1000), int(o["dropped"]), o.get("left_contact_ticks"),
                o.get("right_contact_ticks")]
    if study in ("maze", "route", "hold", "finish"):
        return [1, int(maze_pass(o)), max(0, o["reached"]-1), o["ticks"], o["wall_ticks"],
                o["held_ticks"]*20, round(o["episode_return"], 2), int(o["terminated"])]
    if study in SIGNS:
        s = row["score"]
        result = [1, int(s["strict"]), exit_index(row["seed"], row["variant"]), s["stations"][2],
                  int(s["prefix"]), int(s["held"]), o["wall_ticks"], o["ticks"], int(o["terminated"])]
        if study in ("cue", "delayed") or (study == "approach" and row["method"] == "tagged"):
            initial = row["turns"][0]["tree"]["scene"]["objects"]
            result.append([k+" → @"+tag for k, v in initial.items() for tag in v.get("tags", [])])
        return result
    if study in LEVER:
        if study in MEMORY:
            task = numbered if row["method"] in numbered.ALL else echo
            goals = task.goals(row["seed"], row["branch"])
        else:
            channels = paced.directions(row["seed"]) if study == "signatures" else None
            goals = panel.goals(row["seed"], row["branch"], channels=channels)
        facts = [1, int(o["strict"]), goals, o["measured_ms"], o["touched"], int(o["timing"]),
                 int(o["stable"]), int(o["released"]), int(o["rest"]), row["trace"]["ticks"],
                 int(o["in_window"]), o["starts_ms"]]
        if study == "signatures":
            data = signature_study.decision(row)
            facts.extend([int(data["sides"]), int(data["durations"])])
        return facts
    if study in TABLETOP:
        detail = completion(row)
        facts = [1, int(o["strict"]), o["stages"], o["required"], o["stable"], int(o["clear"]),
                 int(o["dropped"]), loads(row["trace"])[0], detail["active_wait"], detail["clean_wait"],
                 detail["multi_load_ticks"], detail["strict_wait"]]
        if study == "updates":
            facts.append(int(moved_after_stop(row)))
        return facts
    if study in ("fetch", "interaction", "refined"):
        return [int(o["initial_m"] >= .05), int(o["strict"]), round(o["final_m"]*1000), int(o["touched"]),
                int(o["lifted"]), int(o["held"]), int(o["released"]), int(o["dropped"]), int(o["success"])]
    raise ValueError(study)


def summarize(study, row, code):
    turns = []
    for t in row["turns"]:
        gen = t["generation"]
        decision = t.get("result") or t.get("receipt") or t["check"]
        error = (decision.get("error") or {}).get("code")
        details = [leg["source"] for leg in decision.get("legs", []) if "receipt" in leg]
        clock = t["tree"]["scene"]
        entry = [code(gen["raw"]), decision["status"], error, clock["tick"]*clock["tick_ms"],
                 gen["output_tokens"], [code(v) for v in details]]
        bound = decision.get("bound") or t.get("bound")
        if bound and bound != gen["raw"].strip():
            entry.append(code(bound))
        if decision["status"] == "remembered":
            point, = decision["note"]["points"]
            entry.append(code(point["id"]+" → "+", ".join("@"+tag for tag in point["tags"])))
        if "light_sample" in t:
            require(t["light_sample"]["rgb"] == t["rgb"], "Panel measurement and image disagree")
            entry += [None]*(7-len(entry))
            entry.append(guides.readings(t["light_sample"]))
        form = t.get("form", decision)
        if "repair_fields" in form:
            entry += [None]*(8-len(entry))
            entry.append(code(form["repair_source"]) if "repair_source" in form else None)
        if study in ("paced", "signatures"):
            samples = t["samples"]
            require(1 <= len(samples) <= 2 and samples[0] == t["light_sample"], "Unexpected scan boundary")
            elapsed = [t["cost"]["receipt"]["elapsed_ms"]]
            if len(samples) == 2:
                after = decision["legs"][0]["after"]["scene"]
                elapsed += [after["tick"]*after["tick_ms"], guides.readings(samples[1])]
            entry += [None]*(9-len(entry))
            entry.append(elapsed)
        turns.append(entry)
    return [result(study, row), turns]


def stats(study, records):
    facts = dict(strict=sum(x[0][1] for x in records.values()),
                 eligible=sum(x[0][0] for x in records.values()), calls=sum(len(x[1]) for x in records.values()),
                 output_tokens=sum(t[4] for x in records.values() for t in x[1]))
    if study in SIGNS+LEVER:
        outcomes = {}
        for key, (o, _) in records.items():
            outcomes.setdefault(key.split("/")[0], []).append(o)
        require(all(len(rr) == repetitions(study) for rr in outcomes.values()), "Incomplete alternative set")
        whole = sum(all(item[1] for item in rr) for rr in outcomes.values())
        facts["resets"] = len(outcomes)
        if study in SIGNS:
            facts.update(exit=sum(x[0][2] == x[0][3] for x in records.values()), all_strict=whole,
                         notes=sum(t[1] == "remembered" for x in records.values() for t in x[1]))
        else:
            facts["complete_sets" if study in MEMORY else "both"] = whole
            facts.update(timing=sum(x[0][5] for x in records.values()),
                         unstable=sum(not x[0][6] for x in records.values()),
                         in_window=sum(x[0][10] for x in records.values()))
    if study in TABLETOP:
        facts.update(clean_wait=sum(x[0][9] for x in records.values()),
                     multi_load=sum(bool(x[0][10]) for x in records.values()),
                     multi_load_ticks=sum(x[0][10] for x in records.values()),
                     strict_wait=sum(x[0][11] for x in records.values()))
    if study == "updates":
        facts.update(after_stop=sum(x[0][12] for x in records.values()))
    if study in ("remap", "reselect"):
        facts.update(offered=sum(any(len(t) >= 9 for t in x[1]) for x in records.values()))
    if study == "signatures":
        facts.update(exact_rule=sum(x[0][12] and x[0][13] for x in records.values()),
                     accurate=sum(all(v[1] and v[12] and v[13] for v in rr) for rr in outcomes.values()))
    if study in ("paced", "signatures"):
        charges = [t[9] for x in records.values() for t in x[1]]
        facts.update(charged_ms=sum(v[0] for v in charges), samples=len(charges)+sum(len(v) == 3 for v in charges))
    return facts


def validate(summary, count, facts):
    require(int(summary.get("n", summary.get("episodes"))) == count and
            all(int(summary[k]) == v for k, v in facts.items() if k in summary), "CSV mismatch")


def shared_totals(study, by_key, rows):
    contexts = tabletop_tasks(study)
    require(set(by_key) == {(k, "") for k in contexts}, "Missing shared task")
    groups = [by_key[k, ""] for k in contexts]
    require(len(rows) == len(groups[0]["arms"]) and all(
            g["arms"].keys() == groups[0]["arms"].keys() and g["seeds"].keys() == groups[0]["seeds"].keys()
            for g in groups), "Missing shared comparisons")
    for method in groups[0]["arms"]:
        summary, = (v for v in rows if v["method"] == method)
        seeds = list(groups[0]["seeds"])
        records = {(k, s): g["arms"][method][s] for g, k in zip(groups, contexts) for s in seeds}
        facts = stats(study, records)
        for k in contexts:
            facts[k] = sum(records[k, s][0][1] for s in seeds)
        facts.update(resets=len(seeds), all_three=sum(all(records[k, s][0][1] for k in contexts) for s in seeds),
                     all_clean=sum(all(records[k, s][0][9] for k in contexts) for s in seeds))
        if study == "reselect":
            facts.update(all_wait=sum(all(records[k, s][0][11] for k in contexts) for s in seeds))
        validate(summary, len(records), facts)
        for g in groups:
            g.setdefault("joint", {})[method] = facts["all_clean"]
            if study == "reselect":
                g.setdefault("wait", {})[method] = facts["all_wait"]


def paired_orders(study, observed, by_key):
    """Attach whole-reset intersections to each applicable condition, including shared-table tasks."""
    if study not in orders.PAIRS:
        return
    require(observed, "Missing display order comparisons")
    for (name, language), methods in observed.items():
        totals = {}
        for a, b in orders.PAIRS[study]:
            require(a in methods and b in methods, "Unpaired order in viewer")
            counts, sets = orders.evaluate(methods[a], methods[b], repetitions(study))
            for method, other in ((a, b), (b, a)):
                require(method not in totals, "Ambiguous counterpart")
                totals[method] = dict(other=other, both=sets["both"], resets=counts["resets"],
                                      requires=orders.criterion(study))
        contexts = tabletop_tasks(study) if name == "all" else [name]
        for context in contexts:
            by_key[context, language]["orders"] = totals
    require(all("orders" in block for block in by_key.values()), "Incomplete order evidence")


def dataset(studies=STUDIES, root=HERE):
    ids, groups, n = {}, {}, 0

    def code(value):
        return ids.setdefault(value, len(ids))

    for study in studies:
        prefix = directory(study, root)
        by_key, observed = {}, {}
        paired = {m for pair in orders.PAIRS.get(study, ()) for m in pair}
        for method, name, lang, seed, r in cases(study, root):
            key = (name, lang)
            block = by_key.setdefault(key, dict(study=study, context=name, language=lang, arms={}, seeds={}))
            if study in ("remap", "reselect"):
                guide = r.get("guide", r.get("method"))
                require(guide and block.setdefault("formats", {}).setdefault(method, guide) == guide,
                        "Changed answer format")
            available = block["arms"].setdefault(method, {})
            require(seed not in available, "Duplicate episode")
            utterance = block["seeds"].setdefault(seed, code(r["instruction"]))
            require(utterance == code(r["instruction"]), "Unpaired request")
            available[seed] = summarize(study, r, code)
            if method in paired:
                orders.register(observed, study, method, name, lang, seed, r)
            n += 1

        paired_orders(study, observed, by_key)
        with (prefix/(study+".csv")).open(encoding="utf-8", newline="") as stream:
            rows = [v for v in csv.DictReader(stream) if v.get("task") != "all"]
        if study in SHARED:
            shared_totals(study, by_key, rows)
        else:
            require(len(rows) == sum(len(d["arms"]) for d in by_key.values()), "Wrong CSV shape")
        for (name, lang), block in by_key.items():
            samples = list(block["seeds"])
            controls = next(iter(block["arms"].values()))
            for method, records in block["arms"].items():
                require(list(records) == samples and all(records[s][0][0] == controls[s][0][0] for s in samples),
                        "Missing or misaligned reset")
                if study in SHARED:
                    continue
                context, condition = name, method
                if study == "approach":
                    context, guide = name.split("_", 1)
                    condition = f"{guide}_{method}"
                summary, = (v for v in rows if v.get("robot", v.get("task")) == context and
                            v.get("language", "") == lang and v["method"] == condition)
                facts = stats(study, records)
                validate(summary, len(samples), facts)
                if study in SIGNS+LEVER:
                    block.setdefault("joint", {})[method] = next(facts[k] for k in
                                                               ("both", "complete_sets", "all_strict") if k in facts)
                    block["resets"] = facts["resets"]
            groups[(study, name, lang)] = block
    return dict(groups=list(groups.values()), text=list(ids), episodes=n)


def render(data):
    source = Path(__file__).with_name("inspector.template.html").read_text(encoding="utf-8")
    require(source.count("<!--EVIDENCE-->") == 1, "Missing evidence slot")
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return source.replace("<!--EVIDENCE-->", text.replace("<", "\\u003c"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--studies", nargs="+", choices=STUDIES, default=STUDIES)
    p.add_argument("--output", type=Path, default=DEFAULT)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    require(len(set(args.studies)) == len(args.studies), "Choose each study once")
    data = dataset(args.studies)
    html = render(data)
    if args.check:
        require(args.output.read_text(encoding="utf-8") == html, "Viewer does not match the evidence")
    else:
        args.output.write_text(html, encoding="utf-8")
    print(len(data["groups"]), "paired comparisons from", data["episodes"], "live episodes")


if __name__ == "__main__":
    main()
