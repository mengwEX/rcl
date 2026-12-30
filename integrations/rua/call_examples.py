"""Compare a programmatically generated usage guide with two fixed operator guides."""

import random

from .report import require, table
from .targeting import KINDS, Study, audit_row, completed, main, matched

SEEDS = range(7600, 7744)
GUIDES = ("plain", "targeting", "examples")


def case(seed):
    """Six timing variants of each request type. Both languages share the same formal task."""
    require(seed in SEEDS, "Unknown example case")
    i = seed-SEEDS.start
    scene = "reach" if i < 72 else "push"
    kind, zh, version = KINDS[(i//12) % 6], i % 2, (i//2) % 6
    rng = random.Random(seed-zh)
    obj = "box" if scene == "push" and version in (0, 2, 5) else "goal"
    duration = (0, 1400, 2200, 3600, 6000, 9000)[version]
    if kind == "track":
        duration = (2000, 3200, 4200, 5400, 7400, 9800)[version]
    if kind == "pair":
        duration = (0, 1200, 2000, 2800, 3600, 4800)[version]
    ms = f",{duration}ms" if duration else ""
    dx, dy, dz = [n*rng.choice((-1, 1)) for n in rng.sample([9, 14, 19, 24, 29, 34], 3)]
    delta = f"{dx},{dy},{dz}"
    named = f"left.hand.reach({obj}{ms})"
    shifted = f"left.hand.offset_mm({obj},{delta}{ms})"
    if kind == "track":
        en, cn, source = (f"Track the target {obj} continuously with the left hand",
                          f"让左手始终对准目标点 {obj}，持续跟踪", named)
    elif kind == "reach":
        en, cn, source = (f"Put the left hand exactly on point {obj}",
                          f"请把左手准确地移到 {obj} 这个点上", named)
    elif kind == "move":
        direction, name = (("right", "右"), ("back", "后"), ("left", "左"),
                           ("up", "上"), ("down", "下"), ("forward", "前"))[version]
        en = f"Translate the left hand {abs(dx)} mm {direction} relative to the body"
        cn = f"请让左手相对于身体向{name}移动 {abs(dx)} 毫米"
        source = f"left.hand.move_mm({direction},{abs(dx)}{ms})"
    elif kind == "xyz":
        xyz = f"{460+dx},{180+dy},{970+dz}"
        en = f"The left hand should end at world coordinates ({xyz}) mm"
        cn = f"左手的终点是世界坐标系里的 ({xyz}) 毫米"
        source = f"left.hand.reach_mm({xyz}{ms})"
    else:
        en = f"Move the left hand to an XYZ offset of ({delta}) mm from point {obj}, measured in world axes"
        cn = f"将左手移至以 {obj} 为起点、按世界 XYZ 轴偏移 ({delta}) 毫米得到的位置"
        source = shifted
        if kind == "pair":
            en = f"First reach point {obj} with the left hand. After that, "+en[0].lower()+en[1:]
            cn = f"先把左手移到 {obj}。完成后，"+cn
            source = named+"\n"+shifted
    if duration:
        seconds = f"{duration/1000:g}"
        en_time, cn_time = ((seconds+" s", seconds+" 秒") if version % 2 else
                            (f"{duration} milliseconds", f"{duration} 毫秒"))
        en += (". Duration per action is " if kind == "pair" else ". Duration is ")+en_time
        cn += ("。每步用时 " if kind == "pair" else "。时长 ")+cn_time
    return dict(scene=scene, kind=kind, language="zh" if zh else "en",
                text=cn+"。" if zh else en+".", reference=source)


STUDY = Study("call-examples", SEEDS, GUIDES, case)


def choose(row, variant):
    """Replay a fixed routing rule. No reference or score participates in routing."""
    from .vision import retry_with_examples
    guide, _, retry = variant.partition("+")
    run = row["runs"][guide]
    used = [row["generation"]["answers"][guide]]
    if retry and retry_with_examples(run["plan"]):
        run = row["runs"][retry]
        used.append(row["generation"]["answers"][retry])
    return run, used


def summarize(rows, study=STUDY):
    require([r["seed"] for r in rows] == list(study.seeds), "Incomplete examples study")
    for row in rows:
        audit_row(row, study)
    result = []
    totals = {}
    variants = (*GUIDES, "plain+examples", "targeting+examples")
    for group in ("all", "zh", "en", "reach_scene", "push_scene", *KINDS):
        selected = []
        for row in rows:
            task = case(row["seed"])
            if group in ("all", task["language"], task["scene"]+"_scene", task["kind"]):
                selected.append(row)
        for variant in variants:
            runs, used = zip(*(choose(r, variant) for r in selected))
            answers = [a for calls in used for a in calls]
            line = dict(group=group, guide=variant, n=len(selected), calls=len(answers),
                        valid=sum(r["plan"]["status"] != "rejected" for r in runs),
                        match=sum(map(matched, runs)), motion=sum(map(completed, runs)),
                        input_tokens=sum(a["input_tokens"] for a in answers),
                        output_tokens=sum(a["output_tokens"] for a in answers))
            if group == "all":
                totals[variant] = line
            result.append(line)

    def diff(first, second):
        delta = {}
        for key, metric in (("plans", matched), ("motions", completed)):
            left = {r["seed"] for r in rows if metric(choose(r, first)[0])}
            right = {r["seed"] for r in rows if metric(choose(r, second)[0])}
            delta[key] = dict(gained=sorted(right-left), lost=sorted(left-right))
        a, b = totals[first], totals[second]
        if "+" in second:
            cost = (b["input_tokens"]*100 <= a["input_tokens"]*150
                    and b["output_tokens"]*100 <= a["output_tokens"]*130)
        else:
            cost = (b["input_tokens"] <= a["input_tokens"]+192*len(rows)
                    and b["output_tokens"]*100 <= a["output_tokens"]*105)
        delta.update(cost_ok=cost, eligible=bool(cost and len(delta["plans"]["gained"]) >= 4
                     and delta["motions"]["gained"] and not delta["plans"]["lost"]
                     and not delta["motions"]["lost"]))
        return delta

    single = {g: diff(g, "examples") for g in GUIDES[:2]}
    retry = {g: diff(g, g+"+examples") for g in GUIDES[:2]}
    return table(result), dict(single=single, retry=retry,
                               recommend_default=all(change["eligible"] for change in single.values()))


if __name__ == "__main__":
    main(STUDY, summarize)
