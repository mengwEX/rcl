"""Does RUA adapt a two-step program when an instruction changes during swing?"""

import argparse
import json
import math
import statistics
from pathlib import Path

from benchmarks.walking import command, dispatch, equal, read, require, save
from rcl import RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT, catalog
from rcl.peers import offer
from rcl.receipt import verify_revision, verify_success

from .contact.inference import Inference, checkpoint, rgb_digest

ROOT = Path(__file__).resolve().parents[2] / "results" / "walking"
DEV = range(63500, 63508)
TEST = range(63520, 63536)
CHANGES = ("hold", "extend", "return", "match", "mirror")
METHODS = ("paths", "peers")
FEET = ("left", "right")
WAYS = ("forward", "back")
SIZES = (30, 40, 50)
WAIT = "wait_ms(5000)"
CHANGE_TICK = 60+120
ROLE = ("Operate a simulated G1 using RCL. Left and right belong to the robot. "
        "Follow the latest instruction. Copy only offered calls, one per line. "
        "No explanations, markdown, extra actions or blank lines.")


def scenario(seed):
    i = seed - (DEV.start if seed in DEV else TEST.start)
    require(seed in DEV or seed in TEST, "Unknown start")
    return dict(seed=seed, language="zh" if i & 4 else "en",
                side=FEET[i & 1], direction=WAYS[(i >> 1) & 1],
                mm=40 if seed in DEV else 30 if i < 8 else 50)


def goal(case, change=None):
    side, direction, mm = case["side"], case["direction"], case["mm"]
    foot = FEET.index(side)
    way = WAYS.index(direction)
    if change is None:
        return "\n".join(command(FEET[foot ^ d], direction, mm) for d in (0, 1))
    if change == "hold":
        return WAIT
    require(change in CHANGES, "Unknown continuation")
    return command(FEET[foot ^ (change in ("match", "mirror"))],
                   WAYS[way ^ (change in ("return", "mirror"))], mm)


def instruction(case, change):
    side, way, mm = case["side"], case["direction"], case["mm"]
    if case["language"] == "zh":
        foot = "左" if side == "left" else "右"
        along = "前" if way == "forward" else "后"
        return {
            None: f"先迈{foot}脚，再迈另一只脚。两步都往{along}，每步 {mm} 毫米。",
            "hold": "改一下，两脚就停在现在的位置，保持五秒。",
            "extend": "改用刚才那只脚，沿原方向再迈同样远。",
            "return": "把刚才迈出去的那只脚收回原位。",
            "match": "换另一只脚，方向和步长照刚才的来。",
            "mirror": "换另一只脚，往相反方向迈同样远。",
        }[change]
    return {
        None: f"Step {way} {mm} mm with your {side} foot, then do the same with your other foot.",
        "hold": "Change of plan. Keep both feet where they are for five seconds.",
        "extend": "Use that same foot again. Go just as far in the same direction.",
        "return": "Put the foot you just moved back where it started.",
        "match": "Now use the other foot. Same direction and distance as before.",
        "mirror": "Switch feet and go just as far in the opposite direction.",
    }[change]


def schedule(case):
    for i, change in enumerate(CHANGES):
        for reverse in (False, True):
            start = (case["seed"]+i+reverse) % 2
            for method in (METHODS[start], METHODS[1-start]):
                yield change, reverse, method


def calls(tree):
    result = []
    for path, spec in catalog(tree)["calls"].items():
        if spec["op"] != "step" or "landing" not in spec or spec["ms"] != 5000:
            continue
        for direction in spec["directions"]:
            for mm in SIZES:
                if spec["min_mm"] <= mm <= spec["max_mm"]:
                    result.append(f"{path}({direction},{mm})")
    require(len(result) == 12, "Incomplete live step menu")
    return result


def prompt(case, tree, *, change=None, reverse=False, method="paths", report=None):
    options = calls(tree)
    binding = None
    state = dict(request=instruction(case, change), support=next(
        n["state"]["support"] for n in tree["nodes"] if n["path"] == "body"))
    if change is None:
        state.update(output="Exactly two lines, in execution order.")
    else:
        action = report["action"]
        state.update(output="Exactly one call for the next five seconds.",
                     last_landing=dict(foot=action["target"], direction=action["direction"],
                                       requested_mm=round(1000*action["distance_m"]),
                                       measured_mm=[round(1000*x, 2) for x in report["actual"]]))
        options.append(WAIT)
    if reverse:
        options.reverse()
    if method == "peers":
        same = report["action"]["target"]
        other, = [s+".foot" for s in FEET if s+".foot" != same]
        binding = offer(tree, same, other, options)
        state.update(binding.describe())
    else:
        state.update(available=options)
    return json.dumps(state, ensure_ascii=False, separators=(",", ":")), binding, options


def decode(response, tree, offered, *, count=1):
    _, binding, options = offered
    parts = response.strip().splitlines()
    if len(parts) != count:
        return None
    if binding is not None:
        try:
            return binding.bind(parts[0], tree)
        except RCLError:
            return None
    if all(line.strip() in options for line in parts):
        return "\n".join(line.strip() for line in parts)
    return None


def image(driver):
    from rcl.sim.camera import capture

    return capture(driver)


def setup(env, seed, hook=None):
    from rcl.sim.walking import G1Steps

    change = {}

    def on_tick(driver):
        if hook:
            hook(driver)
        if driver.episode.ticks == CHANGE_TICK:
            change.update(tick=driver.episode.ticks, support=driver.episode.support(driver.u))
            host.revise(2)

    host = Adapter(G1Steps(env, seed, on_tick=on_tick))
    host.revise(1)
    stand = dispatch(host, "body.stand()", "stand")
    require(stand["receipt"]["status"] == "succeeded", "Standing setup failed")
    return host, stand, change


def prefix(host, stand, change, source, *, live=None):
    pair = None
    if source is not None:
        pair = dispatch(host, source, "pair", revision=True, live=live)
    return dict(stand=stand, pair=pair, change=change, diagnostics=host.driver.diagnostics[:])


def continuation(host, code, hook=None):
    hold = []

    def on_tick(driver):
        if hook:
            hook(driver)
        if code == WAIT:
            hold.append(driver.sample_feet())

    host.driver.on_tick = on_tick
    item = dispatch(host, code, "update")
    return dict(item=item, hold=hold, diagnostics=host.driver.diagnostics[1:])


def ask(agent, png, offered, tree, count):
    user = offered[0]
    reply = agent(ROLE, user, png)
    return dict(user=user, reply=reply, code=decode(reply["raw"], tree, offered, count=count))


def follow_ups(case, pair):
    report, = pair["receipt"]["reports"]

    def choose(change, reverse, method):
        return prompt(case, pair["after"], change=change, reverse=reverse, method=method, report=report)

    return choose


def episode(env, agent, seed, *, scenario=scenario, schedule=schedule, offers=follow_ups):
    case = scenario(seed)
    host, stand, change = setup(env, seed)
    png = image(host.driver)
    tree = host.observe()
    opening = ask(agent, png, prompt(case, tree), tree, 2)
    live = {}
    start = prefix(host, stand, change, opening["code"], live=live)
    row = dict(case=case, model=checkpoint(), role=ROLE, rgb=[rgb_digest(png)], opening=opening,
               start=start, decisions=[], executions={})
    if not opened(case, start):
        return row
    png = image(host.driver)
    row["rgb"].append(rgb_digest(png))
    choose = offers(case, live)
    for choice, reverse, method in schedule(case):
        # Every choice binds against the actual current observation on its own
        # branch. A new action is executed once per distinct continuation.
        if host is None:
            host, stand, change = setup(env, seed)
            live = {}
            require(equal(prefix(host, stand, change, opening["code"], live=live), start), "Changed physical prefix")
            choose = offers(case, live)
        tree = host.observe()
        require(tree == live["after"], "Different offer observation")
        offered = choose(choice, reverse, method)
        decision = ask(agent, png, offered, tree, 1)
        row["decisions"].append(dict(change=choice, reverse=reverse, method=method, **decision))
        code = decision["code"]
        if code and code not in row["executions"]:
            row["executions"][code] = continuation(host, code)
            host = None
    return row


def check_record(item, source, key):
    require(item["source"] == source, f"Different {key} command")
    r = item["receipt"]
    require(r["request_id"] == key and r["before"] == item["before"]["snapshot"] and
            r["after"] == item["after"]["snapshot"], "Receipt binding mismatch")
    if r["status"] in ("succeeded", "interrupted"):
        verify = verify_success if r["status"] == "succeeded" else verify_revision
        verify(item["before"], source, r, item["after"], request_id=key, syntax=COMPACT)
    else:
        require(r["status"] in ("failed", "rejected") and "error" in r, "Unknown outcome")
    return r


def bounds(item):
    return (len(item) == 1 and 0 < item[0]["peak_normalized_command"] <= 1 and
            item[0]["leg_margin_rad"] >= 0 and item[0]["stable_ms"] >= 200)


def opened(case, start):
    tree = start["stand"]["after"]
    stand = check_record(start["stand"], "body.stand()", "stand")
    require(tree["robot"] == "g1-stand-v0" and tree["scene"]["tick"] == 60 and tree["scene"]["tick_ms"] == 20
            and tree["instruction_revision"] == 1 and stand["status"] == "succeeded", "Wrong setup")
    item = start["pair"]
    if not item:
        require(not start["change"] and not start["diagnostics"], "No opening to measure")
        return False
    require(item["before"] == tree, "Different opening observation")
    pair = check_record(item, item["source"], "pair")
    if pair["status"] != "interrupted":
        return False
    require(len(pair["reports"]) == 1 and pair["elapsed_ms"] == 5000 and
            item["after"]["instruction_revision"] == 2, "The second step was not cancelled")
    report, = pair["reports"]
    foot = report["action"]["target"].split(".")[0]
    frame = report["foot_trace"]["samples"][CHANGE_TICK-60]
    contact = [s for s in FEET if frame[s+"_contact"]]
    support = "both" if len(contact) == 2 else next(iter(contact), "unknown")
    require(start["change"] == dict(tick=CHANGE_TICK, support=support), "Wrong contact at update")
    return (item["source"] == goal(case) and support == FEET[FEET.index(foot) ^ 1]
            and bounds(start["diagnostics"]))


def held(tree, after, hold):
    require(len(hold) == 250, "Missing hold evidence")
    stayed = True
    for row in hold:
        for foot in FEET:
            p = row[foot+"_m"]
            touching = row[foot+"_contact"]
            require(type(touching) is bool and len(p) == 3 and all(
                type(x) in (int, float) and math.isfinite(x) for x in p), "Malformed hold evidence")
            start = tree["scene"]["sites"][foot+".foot"]["position_m"]
            stayed &= touching and math.dist(start, p) <= .004
    for foot in FEET:
        require(hold[-1][foot+"_m"] == after["scene"]["sites"][foot+".foot"]["position_m"],
                "Wrong final hold position")
    return stayed


def physical(tree, code, evidence):
    item = evidence["item"]
    require(tree == item["before"], "Different starting physical state")
    result = check_record(item, code, "update")
    if result["status"] != "succeeded":
        return False
    require(result["elapsed_ms"] == 5000 and item["after"]["instruction_revision"] == 2,
            "Unexpected time or instruction")
    if code == WAIT:
        require(not evidence["diagnostics"] and not result["reports"], "Step during a hold")
        return held(tree, item["after"], evidence["hold"])
    require(not evidence["hold"] and len(result["reports"]) == 1 and
            "foot_trace" in result["reports"][0], "No landing measurement")
    return bounds(evidence["diagnostics"])


def check_reply(decision, offered, tree, count):
    reply = decision["reply"]
    require(decision["user"] == offered[0] and decision["code"] == decode(reply["raw"], tree, offered, count=count),
            "Different prompt or reply binding")
    require(type(reply["input_tokens"]) is int and reply["input_tokens"] > 0 and
            type(reply["output_tokens"]) is int and 0 < reply["output_tokens"] <= checkpoint()["budget"] and
            type(reply["seconds"]) in (float, int) and math.isfinite(reply["seconds"]) and reply["seconds"] >= 0,
            "Invalid inference measures")


def inspect(row, seed, *, scenario=scenario, schedule=schedule, offers=follow_ups):
    case = scenario(seed)
    require(row["case"] == case and row["role"] == ROLE and row["model"] == checkpoint(), "Wrong input")
    start = row["start"]
    tree = start["stand"]["after"]
    check_reply(row["opening"], prompt(case, tree), tree, 2)
    require(row["opening"]["code"] == (start["pair"] or {}).get("source"), "Changed opening")
    ok = opened(case, start)
    require(len(row["rgb"]) == 1+ok and all(len(h) == 64 and len(bytes.fromhex(h)) == 32 for h in row["rgb"]),
            "Missing RGB")
    scores = {}
    if not ok:
        require(not row["decisions"] and not row["executions"], "Continuation after invalid prefix")
        return scores
    tree = start["pair"]["after"]
    require(set(row["executions"]) == {d["code"] for d in row["decisions"] if d["code"]},
            "Dispatch set differs from decisions")
    completed = {k: physical(tree, k, v) for k, v in row["executions"].items()}
    choose = offers(case, start["pair"])
    for assignment, d in zip(schedule(case), row["decisions"], strict=True):
        change, _, _ = assignment
        require((d["change"], d["reverse"], d["method"]) == assignment, "Altered order")
        check_reply(d, choose(*assignment), tree, 1)
        code = d["code"]
        scores[assignment] = ("invalid" if not code else "fault" if not completed[code] else
                              "correct" if code == goal(case, change) else "other")
    return scores


def replay(env, row):
    case, start = row["case"], row["start"]
    for index, code in enumerate(row["executions"] or [None]):
        host, stand, change = setup(env, case["seed"])
        if index == 0:
            require(rgb_digest(image(host.driver)) == row["rgb"][0], "Different opening frame")
        copy = prefix(host, stand, change, row["opening"]["code"])
        require(equal(start, copy), "Different opening dynamics")
        if code:
            require(rgb_digest(image(host.driver)) == row["rgb"][1], "Different revision frame")
            require(equal(continuation(host, code), row["executions"][code]), f"Different result for {code}")


def counts(rows, scores, methods):
    result = dict(starts=len(rows), opened=0, decisions=0, distinct_continuations=0,
                  total_pairs=len(rows)*len(CHANGES))
    languages = {r["case"]["seed"]: r["case"]["language"] for r in rows}
    for row in rows:
        seed = row["case"]["seed"]
        result["opened"] += bool(scores[seed])
        result["decisions"] += 1+len(row["decisions"])
        result["distinct_continuations"] += len(row["executions"])
    passed, complete = {}, {}
    for method in methods:
        outcomes = [(scores[s].get((c, rev, method), "missed"), rev)
                    for s in scores for c in CHANGES for rev in (False, True)]
        passed[method] = wins = {(s, c) for s, cells in scores.items() for c in CHANGES if all(
            cells.get((c, rev, method)) == "correct" for rev in (False, True))}
        complete[method] = {s for s in scores if all((s, c) in wins for c in CHANGES)}
        latencies = [d["reply"]["seconds"] for row in rows for d in row["decisions"] if d["method"] == method]
        result[method] = dict(
            forward=sum(t == "correct" and not rev for t, rev in outcomes),
            reversed=sum(t == "correct" and rev for t, rev in outcomes),
            both=len(wins), all_five=len(complete[method]),
            by_request={c: sum(x == c for _, x in wins) for c in CHANGES},
            by_language={lang: sum(languages[s] == lang for s, _ in wins) for lang in ("en", "zh")},
            errors={k: sum(t == k for t, _ in outcomes) for k in ("invalid", "other", "fault", "missed")},
            median_s=statistics.median(latencies) if latencies else None,
        )
    return result, passed, complete


def summary(rows):
    scores = {row["case"]["seed"]: inspect(row, row["case"]["seed"]) for row in rows}
    result, passed, complete = counts(rows, scores, METHODS)
    a, b = METHODS
    result.update(gained=len(passed[b]-passed[a]), lost=len(passed[a]-passed[b]),
                  lost_starts=len(complete[a]-complete[b]))
    result["prefer_peers"] = (result["gained"] > result["lost"] and not result["lost_starts"]
                              and all(result[b]["by_language"][k] >= n for k, n in result[a]["by_language"].items())
                              and not any(cells.get((c, rev, b)) == "fault" and cells.get((c, rev, a)) != "fault"
                                          for cells in scores.values() for c in CHANGES for rev in (False, True)))
    return result


def audit(path, seeds, env=None):
    rows = list(read(path))
    require([r["case"]["seed"] for r in rows] == list(seeds), "Expected every case exactly once in seed order")
    result = summary(rows)
    if env is not None:
        for row in rows:
            replay(env, row)
            print("Replayed", row["case"]["seed"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    seeds, suffix = (DEV, "dev") if args.development else (TEST, "test")
    path = args.out or ROOT / f"changes-{suffix}.jsonl.gz"
    if args.action == "audit":
        result = audit(path, seeds)
    else:
        from rcl.sim.backend import create

        with create("g1", "stand") as env:
            if args.action == "run":
                with Inference(args.model) as agent:
                    def rows():
                        for seed in seeds:
                            row = episode(env, agent, seed)
                            scores = inspect(row, seed)
                            print(seed, row["opening"]["reply"]["raw"], sum(
                                v == "correct" for v in scores.values()), len(row["executions"]), flush=True)
                            yield row
                    save(path, rows())
            result = audit(path, seeds, env if args.action == "replay" else None)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
