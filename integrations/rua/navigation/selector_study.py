"""RUA revises the tag instructions after namespace errors at a changing junction."""

import json
import math
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.visit import CALL

from ..contact.fetch_improve import save_record
from ..contact.inference import Inference, checkpoint
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import junction
from . import junction_study as study
from . import junction_trials as live
from .calibration import ROBOTS
from .route_study import collect, pack

TEST = tuple(range(33600, 33624))
ROLE = """You write interface documentation. A robot operator keeps confusing the tag namespace with IDs.
Write one short English sentence explaining which word must follow an @ sign in an argument.
Explain the distinction using general terms. Use no examples, actual colors, code, lists or quotes.
Do not plan or select a route. Return only the documentation sentence."""
ATTEMPTS = 3


def symptoms(rows):
    observations = dict(programs=0, unknown=0, id_in_tag_position=0, repeated_rejections=0)
    for row in rows:
        history = []
        for t in row["turns"]:
            raw = t["generation"]["raw"]
            observations["programs"] += 1
            if (t["result"].get("error") or {}).get("code") == "NO_REFERENCE":
                observations["unknown"] += 1
                match = CALL.fullmatch(raw.strip())
                ids = set(t["tree"]["scene"]["objects"])
                if match and all(token.strip().startswith("@") and token.strip()[1:] in ids
                                 for token in match[1].split(",")):
                    observations["id_in_tag_position"] += 1
                if history and raw == history[-1]:
                    observations["repeated_rejections"] += 1
            history.append(raw)
    return observations


def reference(root):
    policy, data = study.development(root, read_json(root/"junction-calibration.json")["settings"])
    base = data[study.ROBOT]
    return policy, {k: base[k] for k in ("raw", "visit")}


def note(raw):
    """Permit a short English reminder without any particular ID, order, task or executable command."""
    text = raw.strip()
    if (not re.fullmatch(r"[A-Za-z][A-Za-z ,@'\-]{14,196}[.!]?", text) or
            re.search(r"\b(?:"+"|".join((*junction.COLORS, "first", "second", "third", "last",
                                         "north", "east", "west", "left", "right", "wait"))+r")\b", text, re.I)
            or not re.search(r"\b(?:color|colour|tag)s?\b", text, re.I)):
        return ""
    return text


def review(rows, respond):
    counts = symptoms(rows)
    require(counts["id_in_tag_position"] and counts["repeated_rejections"], "Expected a recurring tag confusion")
    request = dict(symptoms=counts, grammar="A tag argument begins with @ followed by a color name. "
                   "Landmark IDs are letters. A tag can move to another ID between calls.")
    rounds = []
    for i in range(ATTEMPTS):
        user = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
        answer = respond(i, user)
        require(0 < answer["output_tokens"] <= checkpoint()["budget"] and answer["input_tokens"] > 0
                and 0 <= answer["seconds"] < math.inf, "Invalid documentation response")
        advice = note(answer["raw"])
        rounds.append(dict(user=fingerprint(user), generation=answer, accepted=bool(advice)))
        if advice:
            break
        request.update(revision=i+1, rejected=answer["raw"][:230],
                       format="Use simple English letters and spaces only with one final period. "
                       "Mention tag or color. Exclude examples, actual colors, directions, order and commands.")
    return dict(symptoms=counts, advice=advice, rounds=rounds, reviewer=checkpoint(), system=fingerprint(ROLE))


def methods(ledger):
    return {k: k for k in live.REVISIONS if ledger["advice"] or k not in live.ADVISED}


def generate(agent, folder, robot, name, method, seeds, params, ledger):
    advice = ledger["advice"] if method in live.ADVISED else ""
    study.generate(agent, folder, robot, name, method, seeds, params, advice=advice)


def train(agent, folder, root):
    previous, control = reference(root)
    file = folder/"ledger.json"
    if not file.exists():
        proposal = review(control["visit"], lambda i, text: agent.review(ROLE, text))
        save_record(file, proposal)
    ledger = read_json(file)
    print("Documentation proposal", ledger, flush=True)
    for name, method in methods(ledger).items():
        generate(agent, folder, study.ROBOT, name, method, study.DEV, previous["settings"][study.ROBOT], ledger)


def development(root, folder=None):
    source, control = reference(root)
    robot = study.ROBOT
    output, archive = root/"selectors-policy.json", root/"selectors-development.jsonl.gz"
    ledger = read_json(folder/"ledger.json") if folder else read_json(output)["review"]
    require(review(control["visit"], lambda i, text: ledger["rounds"][i]["generation"]) == ledger,
            "Changed review inputs or result")
    guides = methods(ledger)
    if folder:
        data = {robot: study.load(folder, robot, guides, study.DEV)}
    else:
        data = collect(read(archive))
    require(list(data) == [robot] and list(data[robot]) == list(guides), "Unexpected selector development run")
    rows = {**control, **data[robot]}
    scores = study.examine(rows, robot, study.DEV, dict(raw="raw", visit="visit", **guides),
                           source["settings"][robot], advice=ledger["advice"])
    # Pick a candidate for fresh testing only. Promotion is a separate, paired decision.
    def rank(key):
        s = scores[key]
        return (-s["strict"], -s["all_exits"], s["falls"], s["wall_episodes"],
                s["rejected"], s["output_tokens"], s["input_tokens"], key)
    chosen = min(["visit", *guides], key=rank)
    policy = dict(review=ledger, dev=fingerprint(data), source=fingerprint(source), selected=chosen,
                  settings=source["settings"], steering=source["steering"], scores=scores,
                  methods=dict(raw="raw", visit="visit", **guides, gray=chosen), test=list(TEST))
    if folder:
        save_rows(archive, pack(data))
        save(output, policy)
    require(policy == read_json(output), "Changed selector development selection")
    print("Development", {k: (s["strict"], s["all_exits"], s["rejected"]) for k, s in scores.items()},
          "selected", chosen, flush=True)
    return policy, data


def arms(policy, robot):
    result = policy["methods"].copy()
    if policy["steering"][robot]["accept"]:
        result.update(steer=policy["selected"])
    return result


def report(data, policy):
    require(list(data) == list(ROBOTS), "Incomplete selector comparison")
    summary, changes = [], {}
    for robot, rows in data.items():
        scores = study.examine(rows, robot, TEST, arms(policy, robot), policy["settings"][robot],
                               policy["steering"][robot], advice=policy["review"]["advice"])
        for k, s in scores.items():
            subset = rows[k]
            added = symptoms(subset)
            # Strict across an entire reset and all three variants is more demanding than a single route.
            summary.append(dict(robot=robot, method=k, **s, unknown=added["unknown"],
                                ids_as_tags=added["id_in_tag_position"],
                                repeated_rejections=added["repeated_rejections"]))
        chosen = policy["selected"]
        pairs = [(a, b) for a, b in (("visit", "tokens"), ("tokens", "scoped"), ("visit", "advice"),
                                     ("scoped", "combined"), ("advice", "combined"), ("visit", chosen),
                                     ("raw", chosen), ("gray", chosen), (chosen, "steer"))
                 if a != b and a in rows and b in rows]
        changes[robot] = [study.delta(rows, a, b, scores, dev=False) for a, b in dict.fromkeys(pairs)]
    return table(summary), dict(changes=changes, records=fingerprint(data), policy=fingerprint(policy))


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/selectors"))
    args = p.parse_args()
    root, folder = args.root, args.folder
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.mode == "fit":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            train(agent, folder, root)
        return
    policy, dev = development(root, folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for name, method in arms(policy, robot).items():
                    generate(agent, folder, robot, name, method, TEST, study.profile(policy, robot, name),
                             policy["review"])
    archive = root/"selectors.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        data = {r: study.load(folder, r, arms(policy, r), TEST) for r in ROBOTS}
        csv, results = report(data, policy)
        save_rows(archive, pack(data))
        save(root/"selectors.json", results)
        with (root/"selectors.csv").open("x") as stream:
            stream.write(csv)
    data = collect(read(archive))
    csv, results = report(data, policy)
    require(results == read_json(root/"selectors.json") and csv == (root/"selectors.csv").read_text(),
            "Selector report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, study.profile(policy, robot, name), records[i:i+12], args.pixels)
                for block in (dev, data) for robot, group in block.items() for name, records in group.items()
                for i in range(0, len(records), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(study.replay, jobs)), "selector episodes replayed")


if __name__ == "__main__":
    main()
