"""Choose the hold or wait separately from the switch pair on a registered RGB observation."""

import json
from collections import Counter

from benchmarks.walking import equal, read, require
from rcl import RCLError

from . import names
from . import requests as q
from .spec import KEYS

DEV = range(64900, 64904)
TEST = range(64916, 64940)
# With a fixed palette, each pair uses a different key assignment from both earlier studies.
# Each ordered pair of colors and each combination of physical keys and hold occurs twice.
ASSIGNMENTS = "bc3 bd4 ad2 ac3 ad2 ad3 bc4 ac4 bd2 bd3 ac2 bc3 ac4 ad4 ad4 bc4 bc2 bc2 ac3 bd4 ad3 bd3 ac2 bd2".split()
MODES = ("tagged", "templates", "timing")
INTRO = """Operate four spring switches in a simulator. The camera maps switch IDs to @color tags.
Every press includes release. wait_ms leaves every switch alone. then means release before the next press.
together means simultaneous. Output one line. No commentary or Markdown."""
ROLES = dict(
    tagged=names.ROLE,
    templates=INTRO + """
Use one available template. Replace {pair} by a whole listed pair and {hold_ms} by a listed hold time.
A hold is the time for each switch. Return the filled line. Leave a wait unchanged.""",
    timing=INTRO + """
Choose only the timing from available. hold_ms sets the hold time of each switch.
Use wait_ms for no presses. Do not choose switches yet.""",
    pair=INTRO + """
Timing has already been selected. Choose one exact line from available for the two switches.
Keep their order for then. Do not include a duration.""",
)


def scenario(seed):
    require(type(seed) is int and (seed in DEV or seed in TEST), "Unknown switch timing arrangement")
    if seed in DEV:
        i = seed-DEV.start
        index = (0, 10, 7, 16)[i]
        assignment = ("ac2", "ad3", "bc4", "bd2")[i]
        rails = [[-8, 12], [9, -13], [4, 7], [-11, -3]][i]
    else:
        index = seed-TEST.start
        assignment = ASSIGNMENTS[index]
        rails = [-16+(23*index+21) % 33, -16+(13*index+24) % 33]
    return dict(seed=seed, colors=list(q.LAYOUTS[index]), keys=assignment[:2],
                hold=int(assignment[2])*160, rails=rails)


def prompt(labels, request, available, duration=None):
    data = dict(request=request, left_to_right=list(KEYS), observed={k: "@"+labels[k] for k in KEYS})
    if duration is not None:
        data["selected"] = duration
    data["available"] = available
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def choose(tagged, start, snapshot, labels, request, reverse, mode, ask):
    """A stateless operator sees only the image, requested sentence and current choices."""
    if mode == "tagged":
        options = [label for label, _ in tagged.choices][::-1 if reverse else 1]
    elif mode == "templates":
        options = tagged.templates(start, reverse=reverse)
    else:
        require(mode == "timing", "Unknown choice format")
        split = tagged.timing(start)
        options = split.durations(start, reverse=reverse)
    first = ask(mode, prompt(labels, request, options))
    if mode != "timing":
        return names.bind(tagged, first, snapshot())
    try:
        pairs = split.pairs(first, snapshot(), reverse=reverse)
        second = ask("pair", prompt(labels, request, pairs, first.strip())) if pairs else None
        return split.bind(first, second, snapshot())
    except RCLError as exc:
        if exc.detail["code"] != "NO_CHOICE":
            raise
        return None


def scripted(tagged, code):
    label, = (answer for answer, source in tagged.choices if source == code)
    if label == q.WAIT:
        return dict.fromkeys(MODES, label)
    pair, ms = label[:-1].rsplit(",", 1)
    return dict(tagged=label, templates=label, timing=f"hold_ms({ms})", pair=pair+")")


def episode(station, operator, seed):
    case = scenario(seed)
    host, png, reading, tree, labels, menu = names.capture(station, case)
    tagged = menu.tagged(tree, names.TAGS)
    answers = []
    for lang, intent, reverse, mode in names.schedule(seed, MODES):
        turns = []
        if operator is None:
            control = scripted(tagged, q.sequence(case["keys"], case["hold"], intent))

        def ask(role, user):
            reply = {"raw": control[role]} if operator is None else operator(ROLES[role], user, png)
            turns.append(dict(role=role, user=user, reply=reply))
            return reply["raw"]

        source = choose(tagged, tree, host.observe, labels, q.task(case, lang, intent), reverse, mode, ask)
        answers.append(dict(language=lang, intent=intent, reverse=reverse, mode=mode, turns=turns, code=source))
    return names.execute(station, host, case, tree, operator, reading, ROLES, answers)


def inspect(row, seed, *, control=False):
    case = scenario(seed)
    tree, labels, menu, samples = names.evidence(row, case, ROLES, control)
    tagged = menu.tagged(tree, names.TAGS)
    scores = {}
    for key, answer in zip(names.schedule(seed, MODES), row["answers"], strict=True):
        lang, intent, reverse, mode = key
        require(equal([answer[k] for k in ("language", "intent", "reverse", "mode")], list(key)),
                "Incorrect decision order")
        turns = iter(answer["turns"])

        def ask(role, user):
            turn = next(turns, None)
            require(isinstance(turn, dict) and turn["role"] == role and turn["user"] == user,
                    "Missing or changed prompt")
            reply = turn["reply"]
            metrics = {"seconds", "input_tokens", "output_tokens"}
            require(set(reply) == ({"raw"} if control else {"raw"} | metrics) and isinstance(reply["raw"], str),
                    "Unexpected generation fields")
            if not control:
                q.check_generation(reply)
            return reply["raw"]

        code = choose(tagged, tree, lambda: tree, labels, q.task(case, lang, intent), reverse, mode, ask)
        require(not list(turns) and code == answer["code"], "Unexpected call or different binding")
        scores[key] = q.classify(case, intent, samples.get(code))
        if control or scores[key] == "correct":
            require(scores[key] == "correct" and code == q.sequence(case["keys"], case["hold"], intent),
                    "Wrong reference program")
    return scores, samples


def audit(path, seeds, *, control=False, station=None):
    rows, records = [], []
    counts, hits, both, total = Counter(), Counter(), Counter(), 0
    for seed, row in zip(seeds, read(path), strict=True):
        records.append(inspect(row, seed, control=control))
        if station is not None:
            q.replay(station, row)
            require(station.registration == row["reading"], "Pixel votes changed")
        case = row["case"]
        tags = names.registered(row["before"], row["reading"])
        total += sum(tags[k] == color for k, color in zip(KEYS, case["colors"], strict=True))
        decisions, clocks = [], Counter()
        for answer in row["answers"]:
            mode = answer["mode"]
            turns = answer["turns"]
            counts[mode] += len(turns)
            if answer["intent"] != "wait":
                raw = turns[0]["reply"]["raw"].strip()
                timed = (raw == f'hold_ms({case["hold"]})' if mode == "timing" else
                         answer["code"] is not None and raw.endswith(f',{case["hold"]})'))
                if timed:
                    hits[mode] += 1
                    clocks[mode, answer["language"], answer["intent"]] += 1
            costs = {} if control else {k: sum(t["reply"][k] for t in turns)
                                       for k in ("input_tokens", "output_tokens", "seconds")}
            decisions.append(dict(mode=mode, reply=costs))
        for (mode, _, _), n in clocks.items():
            both[mode] += n == 2
        rows.append(dict(case=case, branches=list(row["branches"]), rgb_sha256=row["rgb_sha256"], answers=decisions))
    result = q.summarize(rows, records, control=control, modes=("tagged", "timing"))
    result["decisions"] = sum(len(row["answers"]) for row in rows)
    result["generations"] = 0 if control else sum(counts.values())
    result["tags_correct"] = total
    result["tags_total"] = len(KEYS)*len(rows)
    result["vs_tagged"] = result.pop("comparison")
    for first, second, key in (("templates", "timing", "vs_templates"), ("tagged", "templates", "templates_vs_tagged")):
        other = q.summarize(rows, records, control=control, modes=(first, second))
        result["templates"] = other["templates"]
        result[key] = other["comparison"]
    for mode in MODES:
        result[mode].update(calls=0 if control else counts[mode], correct_hold=hits[mode], both_holds=both[mode])
    result["prefer_timing"] = all(result["vs_"+m]["eligible"] and both["timing"] > both[m] for m in MODES[:2])
    return result


def main():
    names.command(__doc__, "timing", DEV, TEST, episode, inspect, audit)


if __name__ == "__main__":
    main()
