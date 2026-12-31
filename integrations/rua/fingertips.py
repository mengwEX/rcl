"""One image and one generated compact program per hand-frame instruction."""

import argparse
import asyncio
import json
import math
import re
from collections import Counter
from pathlib import Path

from rcl import RCLError
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree
from rcl.receipt import verify_success

from .contact.inference import checkpoint, rgb_digest, verify_files
from .operator import BUDGET, MODEL, REVISION, Operator
from .report import HERE, read, require
from .retry_live import Observer
from .rsi import fingerprint, save_rows
from .targeting import prompt_id
from .vision import FINGER_GUIDES, messages

DEV = range(62860, 62868)
TEST = range(62900, 62932)
GUIDES = ("plain", "index")
NAME_DEV = range(63420, 63428)
NAME_TEST = range(63440, 63472)
KINDS = ("palm", "back", "spread", "both", "opposite", "reverse", "sequence", "mixed")
DEST = HERE/"index"


def named_trial(seed):
    return seed in NAME_DEV or seed in NAME_TEST


def task(seed):
    """Cross each type with both languages and both leading hands on new seeds."""
    named = named_trial(seed)
    dev, test = (NAME_DEV, NAME_TEST) if named else (DEV, TEST)
    development = seed in dev
    require(development or seed in test, "Unknown finger trial")
    i = seed - (dev.start if development else test.start)
    kind = KINDS[i % len(KINDS)]
    zh = bool((i if development else i // len(KINDS)) % 2)
    swap = bool((i//2 if development else i//(2 * len(KINDS))) % 2)
    side, other = ("right", "left") if swap else ("left", "right")
    first, second = ("右", "左") if swap else ("左", "右")
    mm = (6, 8, 10, 12)[i % 4] if development else (5, 7, 9, 11)[(i+int(swap)) % 4]
    n = 14-mm if mm <= 10 else 4
    if named:
        mm = (5, 7, 9, 11)[i % 4] if development else (6, 8, 10, 12)[(i+i//8+1) % 4]
        n = 14-mm if mm < 12 else 4
    a = f"{side}.hand.index.move_mm"
    b = f"{other}.hand.index.move_mm"
    spread = f"{a}({other},{mm})"
    palm, back = f"{a}(down,{mm})", f"{a}(up,{mm})"
    if kind == "palm":
        en = f"Move the {side} index pad {mm} mm toward its palm."
        cn = f"把{first}手食指指腹向掌心方向移动 {mm} 毫米。"
        program = palm
    elif kind == "back":
        en = f"Move the {side} index pad {mm} mm toward the back of that hand in 1.2 seconds."
        cn = f"用 1.2 秒让{first}手食指指腹朝手背方向移动 {mm} 毫米。"
        program = f"{a}(up,{mm},1200ms)"
    elif kind == "spread":
        en = f"Move the {side} index fingertip {mm} mm sideways away from its middle finger."
        cn = f"把{first}手食指指尖朝远离同手中指的一侧平移 {mm} 毫米。"
        program = spread
    elif kind == "both":
        en = f"At the same time move each index pad {mm} mm away from its own middle finger."
        cn = f"同时让双手的食指指腹各向远离各自中指的一侧平移 {mm} 毫米。"
        program = f"parallel({spread},{b}({side},{mm}))"
    elif kind == "opposite":
        en = (f"Simultaneously move the {side} index pad {mm} mm toward its palm "
              f"and the {other} index pad {n} mm toward the back of its hand.")
        cn = f"让{first}手食指指腹朝掌心移动 {mm} 毫米，同时让{second}手食指指腹朝手背移动 {n} 毫米。"
        program = f"parallel({palm},{b}(up,{n}))"
    elif kind == "reverse":
        en = (f"Move the {side} index fingertip {mm} mm toward the back of the hand, "
              f"then {mm} mm toward its palm.")
        cn = f"把{first}手食指指尖先向手背方向移动 {mm} 毫米，完成后再向掌心方向移动 {mm} 毫米。"
        program = back+"\n"+palm
    elif kind == "sequence":
        en = (f"Move the {side} index pad {mm} mm away from its middle finger. "
              f"After that move the {other} index pad {n} mm toward its palm.")
        cn = f"让{first}手食指指腹向远离中指的一侧平移 {mm} 毫米。完成后，{second}手食指指腹朝掌心移动 {n} 毫米。"
        program = spread+f"\n{b}(down,{n})"
    else:
        en = f"Curl the {other} middle finger to 60% while moving the {side} index pad {mm} mm toward its palm."
        cn = f"把{second}手中指弯曲到 60%，同时让{first}手食指指腹朝掌心方向移动 {mm} 毫米。"
        program = f"parallel({other}.hand.middle.curl_pct(60),{palm})"
    if named:
        en, cn = en.replace("1.2 seconds", "1.3 seconds"), cn.replace("1.2 秒", "1.3 秒")
        program = program.replace("1200ms", "1300ms")
        text = ("先保持站立 2 秒。"+cn) if zh else ("Keep standing for 2 seconds. "+en)
    else:
        text = ("先站稳 2 秒。"+cn) if zh else ("Stand still for 2 seconds. "+en)
    return dict(seed=seed, language="zh" if zh else "en", kind=kind, side=side,
                instruction=text, reference="body.stand(2000ms)\n"+program)


def schedule(seeds):
    for i, seed in enumerate(seeds):
        if named_trial(seed):
            # Six permutations in cycles. Each guide leads 10 or 11 times on confirmation.
            order = FINGER_GUIDES if (i//3) % 2 == 0 else FINGER_GUIDES[::-1]
            for guide in order[i % 3:] + order[:i % 3]:
                yield seed, guide
            continue
        # Counterbalance order within every four-variant confirmation group.
        for guide in (GUIDES if (i+i//8) % 2 == 0 else GUIDES[::-1]):
            yield seed, guide


async def run(seeds, folder, model, device, output):
    from mcp import Client

    from examples.vision import operate, params
    require(not output.exists(), "Pick an unused archive")
    folder.mkdir(parents=True, exist_ok=False)
    verify_files(model)
    operator = Operator(model, device=device)
    rows = []
    for seed, guide in schedule(seeds):
        request = task(seed)
        path = folder / f"{seed}-{guide}.jsonl"
        sink = Observer(operator)
        async with Client(params("h1hand", "stand", seed, fingertips=True, finger_names=named_trial(seed))) as client:
            result = await operate(client, sink, request["instruction"], execute=True, guide=guide,
                                   reference=request["reference"], log=path, checkpoint=MODEL+"@"+REVISION)
        events = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        row = dict(task=request, guide=guide, device=device, model=checkpoint(),
                   inputs=sink.inputs, events=events, status=result["status"])
        rows.append(row)
        print(seed, guide, request["kind"], result["status"], result["source"].replace("\n", " "), flush=True)
    print(json.dumps(score(rows), indent=2))
    save_rows(output, rows)


def score(rows):
    outcomes = {}
    summary = {}
    named = named_trial(rows[0]["task"]["seed"])
    for guide in FINGER_GUIDES if named else GUIDES:
        records = [r for r in rows if r["guide"] == guide]
        stats = Counter()
        success = set()
        for row in records:
            state = row["status"]
            stats[state] += 1
            stats["matches"] += int(any(e["tool"] == "rcl_run" for e in row["events"]))
            if state == "succeeded":
                success.add(row["task"]["seed"])
            generation = row["events"][3]["result"]
            if named:
                used = bool(re.search(r"\b(toward_palm|toward_back|away_from_middle)\b", generation["raw"]))
                stats["used_name"] += int(used)
                stats["success_with_name"] += int(used and state == "succeeded")
            for key in ("input_tokens", "output_tokens"):
                stats[key] += generation[key]
            stats["seconds"] += generation["seconds"]
        summary[guide] = dict(stats)
        outcomes[guide] = success
    def compare(before, after):
        a, b = outcomes[before], outcomes[after]
        return dict(gained=sorted(b-a), lost=sorted(a-b), both=len(a & b))

    if named:
        for before, after in (("index", "axes"), ("index", "anatomy"), ("axes", "anatomy")):
            summary[before+"_to_"+after] = compare(before, after)
    else:
        summary.update(compare(*GUIDES))
    return summary


def same(left, right):
    return fingerprint(left) == fingerprint(right)


def audit_row(row, robot=None):
    """Rebuild the exact prompt and every gate. Only a full program match can dispatch."""
    if robot is not None:
        from rcl.sim.camera import capture
    request = row["task"]
    guide = row["guide"]
    seed = request["seed"]
    tag = f"{seed}/{guide}"
    named = named_trial(seed)
    require(same(request, task(seed)) and row["model"] == checkpoint() and guide in (FINGER_GUIDES if named else GUIDES),
            "Task or model changed on "+tag)
    events = row["events"]
    names = [e["tool"] for e in events]
    start = ["rcl_observe", "camera", "rcl_catalog", "generate", "rcl_check"]
    require(names[:5] == start, "Missing operator log on "+tag)
    tree, menu = events[0]["result"], events[2]["result"]
    check_tree(tree)
    check_catalog(tree, menu)
    for event in events:
        if event["tool"] != "rcl_observe":
            continue
        actual = {n["path"]: n["actions"]["move"]["direction_names"] for n in event["result"]["nodes"]
                  if "direction_names" in n["actions"].get("move", {})}
        expected = {side+".hand.index": dict(toward_palm="down", toward_back="up", away_from_middle=axis)
                    for side, axis in (("left", "right"), ("right", "left"))} if named else {}
        require(event.get("finger_names", False) is named and same(actual, expected), "Wrong finger map on "+tag)
    token = tree["snapshot"]
    require(tree["scene"]["tick"] == 0 and tree["robot"].startswith("h1hand-stand") and
            events[0].get("fingertips") is True and
            events[0]["args"] == events[2]["args"] == {}, "Expected initial H1Hand Stand reset")
    if guide == "plain":
        # A plain request still needs the same calibrated menu.
        from .vision import index_guide
        index_guide(tree, menu)
    if robot is not None:
        robot.reset(seed)
        require(same(tree, dict(robot.observe(), snapshot=token)), "Opening observation drift on "+tag)
    rgb = events[1]["result"]["rgb_sha256"]
    require(events[1]["args"] == {"snapshot": token} and events[1]["result"]["frame"] == "before"
            and re.fullmatch("[a-f0-9]{64}", rgb), "Wrong initial camera on "+tag)
    if robot is not None:
        require(rgb_digest(capture(robot)) == rgb, "Opening image drift on "+tag)
    args, reply = events[3]["args"], events[3]["result"]
    chat = messages(tree, menu, request["instruction"], None, guide=guide)
    require(row["inputs"] == [dict(prompt=prompt_id(chat), rgb=rgb)] and
            args == dict(instruction=request["instruction"], model=MODEL+"@"+REVISION, guide=guide, retry_codes=[])
            and all(type(reply[k]) is int and reply[k] > 0 for k in ("input_tokens", "output_tokens"))
            and reply["output_tokens"] <= BUDGET and type(reply["seconds"]) in (int, float)
            and math.isfinite(reply["seconds"]) and reply["seconds"] > 0, "Wrong generation on "+tag)
    if robot is None:
        from rcl.session import Session

        class Opening(Session):
            def _preflight(self, program, planned_ms):
                # Every operator starts at tick zero. A pad in the first group
                # must be rejected even if its units and range are valid.
                for action in program["steps"][0].get("do", []):
                    if action["op"] == "move" and action["target"].endswith(".index"):
                        raise RCLError("UNREACHABLE", "Settle for 2000ms and stand in double support first",
                                       step=0, target=action["target"])

        host = Opening()
        host._bind(tree)
    else:
        host = robot
    original = dict(source=reply["raw"], snapshot=token, syntax=COMPACT)
    params = dict(original, snapshot=host.observe()["snapshot"])
    check = host.check(**params, preview=True)
    require(same(events[4]["args"], dict(original, preview=True)) and same(check, events[4]["result"]),
            "Source or preflight changed on "+tag)
    state = check["status"]
    if state == "valid":
        start += ["rcl_compare"]
        reference = request["reference"]
        comparison = host.compare(**params, reference=reference)
        require(events[5]["args"] == dict(original, reference=reference) and
                same(events[5]["result"], comparison) and comparison["status"] in ("match", "different"),
                "Reference comparison changed on "+tag)
        state = comparison["status"]
    if state == "match":
        start += ["rcl_run", "rcl_observe", "camera"]
        require(names == start, "Expected a measured motion on "+tag)
        receipt, after = events[6]["result"], events[7]["result"]
        state = receipt["status"]
        check_tree(after)
        require(state in ("succeeded", "failed", "interrupted")
                and events[6]["args"] == dict(original, request_id="vision-1") and
                events[7]["args"] == {} and events[7].get("fingertips") is True and
                receipt["request_id"] == "vision-1" and receipt["before"] == token and
                receipt["after"] == after["snapshot"] != token and receipt["episode"]["seed"] == seed and
                events[8]["args"] == {"snapshot": after["snapshot"]} and events[8]["result"]["frame"] == "after"
                and re.fullmatch("[a-f0-9]{64}", events[8]["result"]["rgb_sha256"]),
                "Broken dispatch chain on "+tag)
        if state == "succeeded":
            verify_success(tree, reply["raw"], receipt, after, request_id="vision-1", syntax=COMPACT)
        if robot is not None:
            actual = robot.run("vision-1", **params)
            require(same(receipt, dict(actual, before=token, after=after["snapshot"])) and
                    same(after, dict(robot.observe(), snapshot=after["snapshot"])), "Motion drift on "+tag)
            require(rgb_digest(capture(robot)) == events[8]["result"]["rgb_sha256"], "Final image drift on "+tag)
    require(names == start and state == row["status"], "Unexpected tool or outcome on "+tag)
    return fingerprint([dict(tree, snapshot=None), rgb, request])


def audit(seeds, output, physics):
    from contextlib import nullcontext
    rows = list(read(output))
    require([(r["task"]["seed"], r["guide"]) for r in rows] == list(schedule(seeds)), "Partial comparison")
    devices = {r["device"] for r in rows}
    require(devices in ({"cpu"}, {"cuda"}), "One device per comparison")
    named = named_trial(seeds[0])
    width = len(FINGER_GUIDES) if named else len(GUIDES)
    if physics:
        from rcl.sim import Humanoid
        host = Humanoid("stand", "h1hand", seeds[0], fingertips=True, finger_names=named)
    else:
        host = nullcontext()
    with host as robot:
        for i in range(0, len(rows), width):
            openings = {audit_row(r, robot) for r in rows[i:i+width]}
            require(len(openings) == 1, "Unmatched opening or instruction")
    print(json.dumps(score(rows), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "audit", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--directions", action="store_true", help="Compare index, axes and anatomy on new trials")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    dev, test = (NAME_DEV, NAME_TEST) if args.directions else (DEV, TEST)
    seeds = dev if args.development else test
    folder = HERE/"directions" if args.directions else DEST
    output = args.out or folder/("development.jsonl.gz" if args.development else "test.jsonl.gz")
    if args.command == "run":
        if not args.model or not args.logs or not args.out:
            parser.error("Choose a local --model, new --logs directory and --out archive")
        asyncio.run(run(seeds, args.logs, args.model, args.device, output))
    else:
        audit(seeds, output, args.command == "replay")


if __name__ == "__main__":
    main()
