"""Learn a small retry rule on a closed experiment and confirm on two humanoids."""

import argparse
import itertools
import random
import sys
from pathlib import Path

from . import call_examples
from .report import HERE, read, require, table
from .rsi import fingerprint, read_json, save
from .targeting import KINDS, Study, audit_row, completed, main, matched
from .vision import retry_with_examples

CODES = ("ARITY", "NO_REFERENCE", "NO_TARGET", "OP", "SYNTAX", "UNIT")
SEEDS = range(8400, 8592)
BASE, SECOND = "targeting", "examples"
TRAIN = HERE/"call-examples.jsonl.gz"
POLICY = HERE/"retry-policy.json"


def case(seed):
    """A new set of bilingual requests. Each group of eight shares a robot and task type."""
    require(seed in SEEDS, "Outside confirmation split")
    i = seed-SEEDS.start
    robot = "h1hand" if i < 96 else "h1"
    scene = "reach" if i % 96 < 48 else "push"
    kind, zh, n = KINDS[i//8 % 6], i % 2, i//2 % 4
    rng = random.Random(seed-zh)
    obj = "box" if scene == "push" and n in (0, 3) else "goal"
    duration = (0, 2600, 4600, 7800)[n]
    if kind == "track":
        duration = (2800, 4400, 6400, 9600)[n]
    if kind == "pair":
        duration = (0, 1600, 3200, 4400)[n]
    suffix = f",{duration}ms" if duration else ""
    dx, dy, dz = [n*rng.choice((-1, 1)) for n in rng.sample([11, 16, 21, 26, 31, 36], 3)]
    delta = f"{dx}, {dy}, {dz}"
    named = f"left.hand.reach({obj}{suffix})"
    offset = f"left.hand.offset_mm({obj},{dx},{dy},{dz}{suffix})"
    if kind == "track":
        en = f"Keep the left hand tracking the named location {obj} over the whole action"
        cn = f"在整个动作期间，用左手持续跟随名为 {obj} 的位置"
        source = named
    elif kind == "reach":
        en = f"Use the left hand to reach the location labeled {obj}"
        cn = f"将左手送到标记为 {obj} 的位置"
        source = named
    elif kind == "move":
        index = (i//48+n) % 6
        d, word = (("up", "上"), ("forward", "前"), ("right", "右"),
                   ("back", "后"), ("down", "下"), ("left", "左"))[index]
        en = f"In the robot body frame, shift the left hand {d} by {abs(dy)} millimetres"
        cn = f"以机器人身体为参照系，让左手往{word}平移 {abs(dy)} 毫米"
        source = f"left.hand.move_mm({d},{abs(dy)}{suffix})"
    elif kind == "xyz":
        xyz = (490+dx, 130+dy, 1030+dz)
        en = f"Bring the left hand to XYZ {xyz} in the world frame, given in millimetres"
        cn = f"请让左手抵达世界坐标系下的 XYZ 点 {xyz}，三个数值都用毫米表示"
        source = f"left.hand.reach_mm({xyz[0]},{xyz[1]},{xyz[2]}{suffix})"
    else:
        en = f"Set the left hand target to point {obj} plus ({delta}) mm along the world X, Y and Z axes"
        cn = f"把点 {obj} 加上世界坐标系中 ({delta}) 毫米的 XYZ 偏移作为左手目标，移动到该处"
        source = offset
        if kind == "pair":
            en = f"Start by reaching point {obj} with the left hand. Once there, "+en[0].lower()+en[1:]
            cn = f"第一步左手先到 {obj} 点。完成后再做第二步，"+cn
            source = named+"\n"+offset
    if duration:
        t = f"{duration/1000:g}"
        a, b = ((t+" seconds", t+" 秒") if n in (0, 2) else (f"{duration} ms", f"{duration} 毫秒"))
        en += f". Give each step {a}" if kind == "pair" else f". Allocate {a} to the action"
        cn += f"。两步各花 {b}" if kind == "pair" else f"。整个动作花 {b}"
    return dict(robot=robot, scene=scene, kind=kind, language="zh" if zh else "en",
                text=cn+"。" if zh else en+".", reference=source)


STUDY = Study("retry", SEEDS, (BASE, SECOND), case)


def route(check, codes):
    return retry_with_examples(check) and check["error"]["code"] in codes


def read_codes(path):
    """Only a list of known rejection codes can cross into the operator."""
    policy = read_json(path)
    codes = policy.get("selected") if isinstance(policy, dict) else None
    require(isinstance(codes, list) and len(codes) <= len(CODES)
            and all(code in CODES for code in codes) and len(set(codes)) == len(codes),
            "Expected distinct, supported preflight codes in selected")
    return tuple(codes)


def choose(row, codes):
    first = row["runs"][BASE]
    use = route(first["plan"], codes)
    return row["runs"][SECOND] if use else first, use


def counts(rows, codes):
    selected = [choose(r, codes) for r in rows]
    answers = []
    for row, (_, use) in zip(rows, selected):
        answers.append(row["generation"]["answers"][BASE])
        if use:
            answers.append(row["generation"]["answers"][SECOND])
    return dict(n=len(rows), calls=len(answers), valid=sum(r["plan"]["status"] != "rejected" for r, _ in selected),
                match=sum(matched(r) for r, _ in selected), motion=sum(completed(r) for r, _ in selected),
                input_tokens=sum(a["input_tokens"] for a in answers), output_tokens=sum(a["output_tokens"] for a in answers))


def cost(a, b, limits):
    return all(b[k]*100 <= a[k]*limit for k, limit in zip(("input_tokens", "output_tokens"), limits))


def train():
    """Exhaust the six public preflight error types on the closed 144-item split."""
    rows = list(read(TRAIN))
    call_examples.summarize(rows)
    base = counts(rows, [])
    evidence, supported = {}, []
    for code in CODES:
        results = counts(rows, [code])
        d = {k: results[k]-base[k] for k in results if k != "n"}
        evidence[code] = d
        if d["calls"] >= 3 and d["match"] >= 2 and d["motion"] >= 1 and d["valid"]-d["match"] < d["match"]:
            supported.append(code)
    trials = []
    for n in range(len(CODES)+1):
        for codes in itertools.combinations(CODES, n):
            result = counts(rows, codes)
            trials.append(dict(codes=list(codes), stats=result, supported=set(codes) <= set(supported),
                               budget=cost(base, result, (140, 124))))
    choices = [trial for trial in trials if trial["supported"] and trial["budget"]]

    def rank(item):
        x = item["stats"]
        return -x["motion"], -x["match"], x["output_tokens"], x["input_tokens"], item["codes"]

    best = min(choices, key=rank)
    return dict(development=fingerprint(rows), evidence=evidence, trials=trials, selected=best["codes"],
                stats=best["stats"], baseline=base)


def changes(rows, codes):
    a, b = counts(rows, []), counts(rows, codes)
    out = {}
    for name, metric in (("plans", matched), ("motions", completed)):
        first = {r["seed"] for r in rows if metric(r["runs"][BASE])}
        last = {r["seed"] for r in rows if metric(choose(r, codes)[0])}
        out[name] = dict(gained=sorted(last-first), lost=sorted(first-last))
    new_misses = b["valid"]-a["valid"]-(b["match"]-a["match"])
    ok = cost(a, b, (150, 130))
    out.update(cost_ok=ok, added_valid_mismatch=new_misses,
               eligible=bool(ok and len(out["plans"]["gained"]) >= 4 and out["motions"]["gained"]
                             and new_misses < len(out["plans"]["gained"]) and not out["plans"]["lost"]
                             and not out["motions"]["lost"]))
    return out


def summarize(rows, study=STUDY):
    trained = train()
    require(trained == read_json(POLICY), "Frozen error policy differs from training evidence")
    codes = trained["selected"]
    require([r["seed"] for r in rows] == list(SEEDS), "Incomplete confirmation")
    for row in rows:
        audit_row(row, study)
    results, ledger = [], {}
    for group in ("all", "h1hand", "h1", "reach_scene", "push_scene", "zh", "en", *KINDS):
        def included(r):
            t = case(r["seed"])
            return group in ("all", t["robot"], t["scene"]+"_scene", t["kind"], t["language"])
        items = list(filter(included, rows))
        for name, selected in (("targeting", []), ("all_errors", CODES), ("selected", codes)):
            results.append(dict(group=group, rule=name, **counts(items, selected)))
        if group in ("all", "h1hand", "h1"):
            ledger[group] = changes(items, codes)
    return table(results), dict(codes=codes, changes=ledger, recommend=all(d["eligible"] for d in ledger.values()))


if __name__ == "__main__":
    if sys.argv[1:2] == ["fit"]:
        parser = argparse.ArgumentParser(description="Fit the preflight rule on the 144 development cases.")
        parser.add_argument("--out", type=Path, required=True)
        args = parser.parse_args(sys.argv[2:])
        ledger = train()
        save(args.out, ledger)
        print(ledger["selected"], ledger["stats"])
    else:
        main(STUDY, summarize)
