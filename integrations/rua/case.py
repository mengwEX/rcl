"""Inspect one RUA decision trace or replay its physics and camera checks without a model."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict

from . import records
from .inspector import summarize
from .report import HERE, require
from .rsi import fingerprint, read_json
from .scorecard import assess


def select(study, key, *, method=None, context=None, language=None, development=False, root=HERE):
    """A plain seed also finds all its alternatives. Never silently take the first match."""
    require(re.fullmatch(r"[0-9]+(?:/[0-9]+)?", key), "Use a numeric seed or seed/variant")
    matches = []
    for arm, name, lang, item, row in records.cases(study, root, development=development):
        if key not in (str(item), str(row["seed"])):
            continue
        if ((method is None or method == arm) and (context is None or context == name)
                and (language is None or language == lang)):
            matches.append((arm, name, lang, item, row))
    require(matches, "No match in this split. Check the seed or remove filters")
    if len(matches) != 1:
        choices = [f"{k} --method {m} --context {c}"+(f" --language {l}" if l else "")
                   for m, c, l, k, _ in matches]
        require(len(set(choices)) == len(choices), "Duplicate episode")
        raise ValueError("Choose one of the following\n  "+"\n  ".join(choices))
    return matches[0]


def conversation(row):
    """Recover when the second request appeared and exactly which calls RUA could choose."""
    from .tabletop import transfers, trials
    history, slots = [], trials.LIMIT
    for i, t in enumerate(row["turns"]):
        role, user = transfers.prompt(t["tree"], row["instruction"], history, slots,
                                      row["guide"], row["turns"][:i])
        require(fingerprint(role) == t["role_sha256"] and hashlib.sha256(user.encode()).hexdigest() ==
                t["user_sha256"], "Changed follow-up input")
        # After the last transfer only an explicit wait is available.
        yield json.loads(user) if user.startswith("{") else {"available_calls": [user]}
        history.append(transfers.feedback(t["generation"]["raw"], t["result"]))
        slots -= max(1, len(t["result"]["legs"]))


def details(study, selected):
    method, context, language, key, row = selected
    output = ["  ".join(str(k) for k in (study, key, context, language, method) if k != "")]
    study = records.ADDITIONAL.get(study, study)
    messages = list(conversation(row)) if study == "updates" else []
    output.append(messages[0]["instruction"] if messages else row["instruction"])
    announced = False
    score, calls = summarize(study, row, str)
    if study in records.LEVER:
        output.append(f"Target holds (ms) {score[2]}  measured {score[3]}")
    if study in records.SIGNS:
        output.append(f"Target exit {score[2]}  observed {score[3]}")
    for i, (raw, status, error, ms, tokens, legs, *extra) in enumerate(calls, 1):
        if messages:
            data = messages[i-1]
            if "latest_message" in data and not announced:
                output.append(f"\n[Update at {ms} ms] "+(data["latest_message"] or "(withheld)"))
                announced = True
            counts = data.get("transfers_per_call", {})
            options = [k+(f" [{counts[k]}]" if k in counts else "") for k in data["available_calls"]]
            output.append("\n  offered"+(" [transfers]" if counts else "")+"  "+" | ".join(options))
            for call, plan in data.get("planned_transfers", {}).items():
                moves = ", ".join(f"{v['load']} → {v['to']}" for v in plan["moves"])
                omitted = ", ".join(plan["no_transfer_for"])
                output.append(f"    {call}  moves {moves or 'none'}  no transfer for {omitted or 'none'}")
            for call, steps in data.get("planned_placements", {}).items():
                output.append(f"    {call}  "+json.dumps(steps, ensure_ascii=False))
        output.append(("" if messages else "\n")+f"[{i} at {ms} ms, {tokens} tokens] {raw!r}")
        if len(extra) > 1 and extra[1]:
            output.append(f"  panel {extra[1]}")
        if len(extra) == 3:
            output.append(f"  correction {extra[2]!r}")
        if len(extra) == 4:
            cost, *observed = extra[3]
            output.append(f"  simulated decision delay {cost} ms")
            if observed:
                output.append(f"  new panel at {observed[0]} ms {observed[1]}")
        matched = (row["turns"][i-1].get("result") or {}).get("matched_call")
        if matched:
            output.append(f"  matched menu call {matched!r}")
        if extra and extra[0]:
            output.append(f"  resolved {extra[0]!r}")
        output.append("  "+status+("  "+error if error else ""))
        for leg in legs:
            output.append(f"  executed {leg!r}")
    if messages:
        if not announced:
            output.append("\n[Second instruction never reached]")
        elif context == "stop" and method != "silent":
            from .tabletop.update_study import moved_after_stop
            output.append("\nMovement after stop request  "+("yes" if moved_after_stop(row) else "no"))
    stats = asdict(assess(study, row))
    del stats["instruction"]
    output.append("\n"+json.dumps(stats, ensure_ascii=False))
    summary = {k: v for k, v in row["outcome"].items() if k not in ("samples", "trace_sha256")}
    output.append(json.dumps(summary, ensure_ascii=False))
    return "\n".join(output)


def job(study, method, row, development, root=HERE):
    """Pass a singleton batch through the study's own verifier, with RGB checking enabled."""
    folder = records.directory(study, root)
    batch = [row]
    if study in records.TABLETOP or study in records.ADDITIONAL:
        from .tabletop import study as bench
        from .tabletop import transfer_study
        runner = bench if study in ("table", "workbench") else transfer_study
        return runner.replay, (batch, True)

    if study == "approach":
        from .navigation import approach, junction_study
        return junction_study.replay, (row["robot"], approach.settings(folder)[method], batch, True)

    policy = read_json(folder/(study+"-policy.json"))
    if study in records.FETCH:
        from .contact import fetch_study, interaction
        task = row["task"]
        if study == "fetch":
            return fetch_study.replay_chunk, (task, method, policy["calibration"],
                                              fetch_study.selected(policy, method), batch, True)
        if study == "refined":
            fit = read_json(folder/"interaction-policy.json")["calibration"]
            policy = policy[task]
        else:
            fit = policy["calibration"]
        if development:
            edits = {r["method"]: r["edits"] for r in policy["rules"]["rounds"] if "method" in r}
            args = "menu", ([] if method == "menu" else edits[method])
        elif study == "refined":
            args = "menu", policy["arms"][method]
        else:
            args = policy["arms"][method]
        return interaction.replay, (task, batch, fit, *args, True)

    robot = row["robot"]
    if study in records.PUSH:
        from .contact import hands_study, push_study
        if study == "push":
            return push_study.replay, (robot, method, policy, batch, True)
        return hands_study.replay, (robot, method, batch, policy["settings"][robot], True)
    if study in records.MAZE:
        from .navigation import deadline, route_study
        from .navigation import study as maze
        if study == "maze":
            params = maze.profile(policy["calibration"], method, robot)
            return maze.replay, (robot, method, params, maze.settings(policy["rules"], method), batch, True)
        if study == "route":
            return route_study.replay, (robot, method, batch, policy["params"][robot], policy["rules"], True)
        options = deadline.options(method, policy["methods"])
        return deadline.replay, (robot, options, batch, policy["params"][robot], True)
    if study in records.SIGNS:
        from .navigation import junction_study
        return junction_study.replay, (robot, junction_study.profile(policy, robot, method), batch, True)
    if study in records.LEVER:
        from .switch import study as lever
        return lever.replay, (robot, policy["active"], batch, True)
    raise ValueError(study)


def replay(study, selected, development):
    os.environ.setdefault("MUJOCO_GL", "egl")
    with contextlib.redirect_stdout(sys.stderr):
        run, args = job(study, selected[0], selected[-1], development)
        require(run(args) == 1, "Expected one replay")
    print("Verified one archived episode with physics and camera checks", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", choices=records.CASE_STUDIES)
    p.add_argument("key", help="Seed or seed/variant as shown in the viewer")
    p.add_argument("--method")
    p.add_argument("--context", help="Device, task or approach guide")
    p.add_argument("--language", choices=("en", "zh"))
    p.add_argument("--development", action="store_true", help="Read that study's discovery archive")
    p.add_argument("--json", action="store_true", help="Emit the full original row as JSON")
    p.add_argument("--replay", action="store_true", help="Run that study's simulation verifier for this row")
    args = p.parse_args()
    try:
        selected = select(args.study, args.key, method=args.method, context=args.context,
                          language=args.language, development=args.development)
    except (ValueError, FileNotFoundError) as exc:
        p.error(str(exc))
    if args.replay:
        replay(args.study, selected, args.development)
    print(json.dumps(selected[-1], ensure_ascii=False) if args.json else details(args.study, selected))


if __name__ == "__main__":
    main()
