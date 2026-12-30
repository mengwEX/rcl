"""Make an offline bilingual viewer from paired live confirmations and check its numbers against CSVs."""

import argparse
import csv
import json
from pathlib import Path

from .contact.calibration import strict as push_pass
from .navigation.calibration import strict as maze_pass
from .navigation.junction import exit_index
from .report import HERE, read, require
from .tabletop.completion import completion, loads

TABLETOP = ("table", "workbench", "transfer", "script", "references", "drafts", "access", "selection")
SIGNS = ("junction", "selectors", "cue")
STUDIES = ("push", "hands", "layout", "maze", "route", "hold", "finish", *SIGNS,
           "fetch", "interaction", "refined", *TABLETOP)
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
        if study == "cue":
            initial = row["turns"][0]["tree"]["scene"]["objects"]
            result.append([k+" → @"+tag for k, v in initial.items() for tag in v.get("tags", [])])
        return result
    if study in TABLETOP:
        detail = completion(row)
        return [1, int(o["strict"]), o["stages"], o["required"], o["stable"], int(o["clear"]),
                int(o["dropped"]), loads(row["trace"])[0], detail["active_wait"], detail["clean_wait"],
                detail["multi_load_ticks"], detail["strict_wait"]]
    if study in ("fetch", "interaction", "refined"):
        return [int(o["initial_m"] >= .05), int(o["strict"]), round(o["final_m"]*1000), int(o["touched"]),
                int(o["lifted"]), int(o["held"]), int(o["released"]), int(o["dropped"]), int(o["success"])]
    raise ValueError(study)


def summarize(study, row, code):
    turns = []
    for t in row["turns"]:
        gen = t["generation"]
        decision = t["result"] if "result" in t else t.get("receipt", t["check"])
        error = (decision.get("error") or {}).get("code")
        details = [leg["source"] for leg in decision.get("legs", []) if "receipt" in leg]
        clock = t["tree"]["scene"]
        entry = [code(gen["raw"]), decision["status"], error, clock["tick"]*clock["tick_ms"],
                 gen["output_tokens"], [code(v) for v in details]]
        if decision.get("bound") and decision["bound"] != gen["raw"].strip():
            entry.append(code(decision["bound"]))
        if decision["status"] == "remembered":
            point, = decision["note"]["points"]
            entry.append(code(point["id"]+" → "+", ".join("@"+tag for tag in point["tags"])))
        turns.append(entry)
    return [result(study, row), turns]


def dataset(studies=STUDIES, root=HERE):
    ids, groups, n = {}, {}, 0

    def code(value):
        return ids.setdefault(value, len(ids))

    for study in studies:
        prefix = root/("tabletop" if study in TABLETOP else "contact")
        source = prefix/(study+".jsonl.gz")
        by_key = {}
        for entry in read(source):
            r = entry.get("row", entry.get("record", entry))
            method = entry.get("condition", entry.get("method", r.get("guide")))
            name = r.get("robot", r.get("task"))
            lang = r.get("language", "")
            require(method and name, "Unknown operator trace")
            key = (name, lang)
            block = by_key.setdefault(key, dict(study=study, context=name, language=lang, arms={}, seeds={}))
            seed = f'{r["seed"]}/{r["variant"]}' if study in SIGNS else r["seed"]
            available = block["arms"].setdefault(method, {})
            require(seed not in available, "Duplicate episode")
            utterance = block["seeds"].setdefault(seed, code(r["instruction"]))
            require(utterance == code(r["instruction"]), "Unpaired request")
            available[seed] = summarize(study, r, code)
            n += 1

        with (prefix/(study+".csv")).open(encoding="utf-8", newline="") as stream:
            rows = [v for v in csv.DictReader(stream) if v.get("task") != "all"]
        require(len(rows) == sum(len(d["arms"]) for d in by_key.values()), "Wrong CSV shape")
        for (name, lang), block in by_key.items():
            samples = list(block["seeds"])
            controls = next(iter(block["arms"].values()))
            for method, records in block["arms"].items():
                require(list(records) == samples and all(records[s][0][0] == controls[s][0][0] for s in samples),
                        "Missing or misaligned reset")
                summary, = (v for v in rows if v.get("robot", v.get("task")) == name and
                            v.get("language", "") == lang and v["method"] == method)
                facts = dict(strict=sum(x[0][1] for x in records.values()),
                             eligible=sum(x[0][0] for x in records.values()), calls=sum(len(x[1]) for x in records.values()),
                             output_tokens=sum(t[4] for x in records.values() for t in x[1]))
                if study in SIGNS:
                    facts["exit"] = sum(x[0][2] == x[0][3] for x in records.values())
                    facts["resets"] = len({k.split("/")[0] for k in records})
                    facts["notes"] = sum(t[1] == "remembered" for x in records.values() for t in x[1])
                if study in TABLETOP:
                    facts.update(clean_wait=sum(x[0][9] for x in records.values()),
                                 multi_load=sum(bool(x[0][10]) for x in records.values()),
                                 multi_load_ticks=sum(x[0][10] for x in records.values()),
                                 strict_wait=sum(x[0][11] for x in records.values()))
                require(int(summary.get("n", summary.get("episodes"))) == len(samples) and
                        all(int(summary[k]) == v for k, v in facts.items() if k in summary), "CSV mismatch")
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
