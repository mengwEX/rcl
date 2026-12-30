"""Unscored end-to-end demonstrations over MCP stdio. Verify every request, image and receipt."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from rcl.compact import COMPACT, catalog
from rcl.conformance import check_tree
from rcl.session import Session

from .. import reconsider
from ..navigation import cue, junction, junction_trials, routes
from ..navigation.deadline import UPDATES
from ..navigation.trials import LIMIT as ROUTE_SLOTS
from ..navigation.trials import registration
from ..plan import Replay, execute
from ..report import read, require
from ..rsi import fingerprint, read_json, save, save_rows
from ..switch import echo, numbered, panel
from ..switch import guides as lamps
from ..switch import trials as lever
from ..tabletop import menus, tasks, transfers, trials, updates
from . import fetch_trials, hands, push
from .evidence import ROOT
from .fetch_limits import preflight
from .inference import Inference, checkpoint, rgb_digest
from .interfaces import interface

# All demonstrations use development cases, one attempt per case. None count as additional wins.
ORIGINAL = {
    "push": ("push", 9004, {}),
    "hands": ("push", 15000, dict(both=True)),
    "maze": ("maze", 11107, dict(route_hold=True)),
    "pick": ("fetch-pick", 16002, dict(menu=True)),
    "sweep": ("fetch-push", 16033, dict(menu=True)),
    "strike": ("fetch-slide", 16065, dict(menu=True)),
    "match": ("table-match", 12800, dict(menu=True)),
    "stack": ("table-stack", 12832, dict(menu=True)),
    "swap": ("table-swap", 12864, dict(menu=True)),
}
PLANS = {
    "refresh": ("maze", 11107, dict(route_guide="refresh")),
    **{f"{method}-{task}": (f"table-{task}", 12800+32*i, dict(menu=True, transfer=method))
       for method in transfers.METHODS for i, task in enumerate(tasks.TASKS)},
}
GUIDES = {
    **{f"reviewed-{k}": (task, seed, dict(menu=True, reviewed=True))
       for k, (task, seed, _) in ORIGINAL.items() if task.startswith("fetch-")},
    **{f"{method}-{task}": (f"table-{task}", 12800+32*i, dict(menu=True, transfer=method))
       for method in transfers.SCRIPTS+transfers.REFERENCES for i, task in enumerate(tasks.TASKS)},
}
SIGNS = {f"lights-{seed}-{v}": ("junction", seed, dict(variant=v))
         for seed in (30240, 30241) for v in range(3)}
BRANCHES = {
    **{f"live-{v}": ("junction", 30240, dict(variant=v, heading=True, sign_guide="scoped")) for v in range(3)},
    **{f"{k}-{v}": ("cue", 35400, dict(variant=v, memory=k))
       for k in ("current", "journal", "remember") for v in range(3)},
}
CHOICES = {
    **{f"{k}-swap": ("table-swap", 12870, dict(menu=True, transfer=k)) for k in ("reread", "project")},
    **{f"{k}-stack": ("table-stack", 12858, dict(menu=True, transfer=k)) for k in transfers.GUARDED},
    **{f"{k}-{task}": (f"table-{task}", seed, dict(menu=True, transfer=k))
       for k in menus.METHODS for task, seed in zip(tasks.TASKS, (12825, 12832, 12870))},
}
LESSONS = {
    f"{method}-{task}": (f"table-{task}", seed, dict(menu=True, transfer=method))
    for method in ("checked", "examples", "routine") for task, seed in zip(tasks.TASKS, (12825, 12832, 12870))
}
DELAYED = {
    f"{k}-{v}": ("cue", 35400, dict(variant=v, memory=k))
    for k in ("attend", "lit", "tagged") for v in range(3)
}
PATTERNS = {
    f"shared-{k}-{task}": ("table-shared", 41600, dict(menu=True, transfer=k))
    for k in ("per_move", "titles", "anonymous", "named", "reordered") for task in tasks.TASKS
}
SWITCH = {
    f"switch-{method}-{seed}-{v}": ("switch", seed, dict(panel=method, variant=v))
    for method in lamps.CLOCKS for seed in (40448, 40462) for v in (0, 1)
}
ECHO = {
    f"echo-{method}-{v}": ("echo", 43520, dict(panel=method, variant=v))
    for method in ("channels", "copy_current", "copy_channels") for v in echo.CHOICES
}
SPELLING = {
    f"spelling-{k}-{task}": ("table-shared", 41600, dict(menu=True, transfer=k))
    for k in ("forms", "described", "sources", "consistent", "semantic", "opposite") for task in tasks.TASKS
}
COMPACT_CHOICES = {
    **{f"prefix-{k}-{task}": ("table-shared", 41600, dict(menu=True, transfer=k))
       for k in ("short", "revised", "revised_back") for task in tasks.TASKS},
    **{f"numbered-{seed}-{v}": ("echo", seed, dict(panel="slots_memory", variant=v))
       for seed in (43520, 43521) for v in echo.CHOICES},
}
RULES = {
    f"rule-{k}-{seed}-{v}": ("echo", seed, dict(panel=k, variant=v))
    for k in ("slot_map", "map_rows", "map_rows_back") for seed in (43520, 43521) for v in echo.CHOICES
}
FOLLOWUPS = {
    f"update-{k}-{seed}-{task}": ("table-shared", seed, dict(menu=True, transfer=k))
    for k in ("tail", "resume", "resume_back") for seed in (46080, 46084) for task in updates.TASKS
}
CORRECTIONS = {
    **{f"retry-echo-{k}-{v}": ("echo", 43520, dict(panel=k, variant=v))
       for k in reconsider.ALL for v in echo.CHOICES},
    **{f"retry-table-{k}-{task}": ("table-shared", 41600, dict(menu=True, transfer=k))
       for k in reconsider.ALL for task in tasks.TASKS},
}
CASES = {**ORIGINAL, **PLANS, **GUIDES, **SIGNS, **BRANCHES, **CHOICES, **LESSONS, **DELAYED,
         **PATTERNS, **SWITCH, **ECHO, **SPELLING, **COMPACT_CHOICES, **RULES, **FOLLOWUPS, **CORRECTIONS}


def request(case, scene):
    name, seed, flags = CASES[case]
    if name == "push":
        return (hands if flags.get("both") else push).instruction(seed)
    if name == "maze":
        return registration(seed)[2]
    if name == "junction":
        return junction.request(seed)
    if name == "cue":
        return cue.request(seed)
    if name == "switch":
        return panel.instruction(seed)
    if name == "echo":
        return lever.scenario(flags["panel"]).instruction(seed)
    task = name.split("-")[1]
    if task == "shared":
        prompts = updates if case in FOLLOWUPS else tasks
        return prompts.instruction(case.rsplit("-", 1)[1], tasks.layout(task, seed))
    if name.startswith("table-"):
        return tasks.instruction(task, tasks.layout(task, seed))
    points = scene["objects"]
    return fetch_trials.request(task, seed, points["block"]["position_m"], points["goal"]["position_m"])


def normalize(data):
    """Snapshots are random server nonces. Preserve the equivalence relation and all other fields."""
    stamps = {}
    def walk(v):
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            result = {}
            for k, x in v.items():
                if k in ("before", "after", "snapshot") and isinstance(x, str):
                    require(len(bytes.fromhex(x)) == 16, "Unexpected stamp")
                    result[k] = stamps.setdefault(x, f"s{len(stamps)}")
                else:
                    result[k] = walk(x)
            return result
        return v
    return walk(data)


def inspect(row):
    case = row["case"]
    task, seed, flags = CASES[case]
    require(row["operator"] == checkpoint() and row["seed"] == seed and row["flags"] == flags,
            "Different demonstration or operator")
    events, summary = row["events"], row["summary"]
    first = events[0]["result"]
    require(events[0]["event"] == "rcl_observe" and first["scene"]["tick"] == 0 and
            summary["task"] == task and summary["execute"] and summary["instruction"] == request(case, first["scene"]),
            "Unexpected initial state or request")
    current, pending, next_stamp, rgb = None, None, None, None
    generations, actions, issued, checks = [], [], set(), 0
    sent, received, planned = [], [], []
    method = flags.get("transfer")
    client_plan = task in ("maze", "junction", "cue") or method is not None
    signs = flags.get("memory", flags.get("sign_guide", "visit"))
    turn_tree, slots = None, trials.LIMIT if method else ROUTE_SLOTS
    scans, direct, prior = [], [], []
    if task in ("switch", "echo"):
        feedback, slots, stop_repeat = lever.feedback, lever.LIMIT, True
    elif not client_plan:
        role, view, feedback, slots, stop_repeat = interface(task, **flags)
    history = []
    for event in events:
        op = event["event"]
        if op == "rcl_observe":
            tree = event["result"]
            check_tree(tree)
            if next_stamp:
                require(tree["snapshot"] == next_stamp, "Wrong observation after dispatch")
            elif current is not None:
                require(tree == current, "Unrequested motion")
            current, pending, next_stamp, rgb = tree, None, None, None
        elif op == "observation":
            rgb = event["rgb_sha256"]
            require(event["snapshot"] == current["snapshot"] and len(bytes.fromhex(rgb)) == 32, "Bad image ID")
        elif op == "rcl_catalog":
            require(event["result"] == catalog(current) and rgb, "Changed catalog")
        elif op == "generation":
            reply = event["generation"]
            require(rgb and not pending and not next_stamp and
                    0 < reply["output_tokens"] <= checkpoint()["budget"] and reply["input_tokens"] > 0,
                    "Unbound operator call")
            require(turn_tree is None or not client_plan, "Missing plan decision")
            turn_tree = current
            if client_plan:
                require(slots > 0 and current["scene"]["remaining_ms"] and not push.repeated(history),
                        "Unexpected extra plan")
                text = summary["instruction"]
                if method:
                    require(not updates.done(method, prior), "Continuation after failed motion")
                    role, user = transfers.prompt(current, text, history, slots, method, prior)
                elif task in ("junction", "cue"):
                    role, user = junction_trials.prompt(signs, current, text, history, slots)
                else:
                    edits = UPDATES[flags["route_guide"]] if "route_guide" in flags else ["exact", "deadline"]
                    role = routes.current_role(current, True, edits)
                    user = routes.message(current, text, history, slots, True, edits)
            else:
                require(len(history) < slots and current["scene"]["remaining_ms"] and
                        not (stop_repeat and push.repeated(history)), "Unexpected extra action")
                if task in ("switch", "echo"):
                    sample = event["light_sample"]
                    require(not lever.stop(history) and sample["rgb"] == rgb, "Unbound switch measurement")
                    role, user = lever.request(current, summary["instruction"], history, flags["panel"], sample, scans)
                else:
                    user = view(current, catalog(current), summary["instruction"], history)
                turn = summary["turns"][len(history)]
                source, rejection, binding = numbered.bind(current, flags.get("panel"), reply["raw"],
                                                            event.get("light_sample"), scans)
                if task in ("switch", "echo"):
                    scans.append(dict(tree=current, light_sample=sample, check=turn["check"]))
                require({k: turn[k] for k in ("form", "bound") if k in turn} == binding, "Changed form")
                if rejection:
                    require(turn["check"] == rejection and "receipt" not in turn, "Dispatched an invalid form")
                else:
                    direct.append((source, turn["check"]))
                history.append(feedback(reply["raw"], turn.get("receipt", turn["check"])))
            require((event["system"], event["user"]) == (role, user), "Wrong model input")
            generations.append((event, rgb))
        elif op == "rcl_check":
            args = event["args"]
            require(generations and not next_stamp and args["snapshot"] == current["snapshot"] and
                    args["syntax"] == COMPACT and args["preview"], "Bad preflight state")
            host = Session()
            host._bind(current)
            if flags.get("menu"):
                host._preflight = lambda program, ms: preflight(current, program)
            require(host.check(**args) == event["result"], "Different preflight")
            sent.append((args["source"], event["result"]))
            checks += 1
            pending = args if event["result"]["status"] == "valid" else None
        elif op == "rcl_run":
            args, r = event["args"], event["result"]
            require(pending and all(args[k] == pending[k] for k in ("snapshot", "source", "syntax")) and
                    r["before"] == current["snapshot"] != r["after"] and
                    args["request_id"] == r["request_id"] and r["request_id"] not in issued, "Wrong dispatch")
            next_stamp, pending = r["after"], None
            issued.add(r["request_id"])
            actions.append(args["source"])
            received.append(r)
        else:
            require(client_plan and op == ("transfer_decision" if method else "route_decision"), "Unknown event")
            raw = generations[-1][0]["generation"]["raw"]
            if method:
                flow = transfers.flow(raw, turn_tree, slots, method, len(generations)-1, prior)
            elif task in ("junction", "cue"):
                flow = junction_trials.flow(signs, raw, turn_tree, slots, len(generations)-1)
            else:
                flow = routes.dispatch(raw, turn_tree, slots, True, f"rua-{len(generations)-1}",
                                       allow_hold=flags.get("route_hold", False))
            recorded = event["result"]
            exchange = Replay(turn_tree, recorded, None, preflight if method else None)
            require(execute(flow, exchange) == recorded and exchange.tree == current, "Plan protocol drift")
            prior.append(dict(tree=turn_tree, result=recorded))
            planned.append(recorded)
            if task == "cue":
                history.append(cue.feedback(signs, turn_tree, raw, recorded))
            else:
                history.append((transfers if method else routes).feedback(raw, recorded))
            slots -= max(1, len(recorded["legs"]))
            turn_tree = None
    require(not pending and not next_stamp and rgb and summary["final_scene"] == current["scene"] and
            [e["generation"] for e, _ in generations] == [t["generation"] for t in summary["turns"]],
            "Incomplete protocol log")
    if client_plan:
        require(planned == [t["result"] for t in summary["turns"]] and slots >= 0 and
                (not slots or not current["scene"]["remaining_ms"] or push.repeated(history)
                 or updates.done(method, prior)), "Plan mismatch")
        batches = [leg for r in planned for leg in r["legs"]]
        requests = [(leg["source"], leg["check"]) for leg in batches]
    else:
        batches = summary["turns"]
        require(len(history) == slots or not current["scene"]["remaining_ms"] or
                (task in ("switch", "echo") and lever.stop(history)) or
                (stop_repeat and push.repeated(history)), "Unfinished batch session")
        requests = direct
    require(requests == sent and received == [t["receipt"] for t in batches if "receipt" in t],
            "Dispatch does not match recorded model text")
    return generations, dict(case=case, turns=len(generations), checks=checks, executed=len(actions),
                             ticks=current["scene"]["tick"], programs=[t["generation"]["raw"] for t in summary["turns"]],
                             actions=actions, digest=fingerprint(row))


def load(case, root):
    path = root/case
    events = list(map(json.loads, (path/"events.jsonl").read_text(encoding="utf-8").splitlines()))
    for e in events:
        if e["event"] == "observation":
            data = (path/f'{e["index"]:02}.png').read_bytes()
            require(rgb_digest(data) == e["rgb_sha256"], "PNG differs from recorded observation")
        elif e["event"] == "generation" and CASES[case][0] in ("switch", "echo"):
            require(lamps.sample(data) == e["light_sample"], "Lamp votes differ from PNG")
    return dict(case=case, seed=CASES[case][1], flags=CASES[case][2], operator=checkpoint(),
                summary=read_json(path/"summary.json"), events=events)


async def operate(case, root, agent):
    from mcp import Client

    from examples.contact import operate as run
    from examples.contact import parameters
    task, seed, flags = CASES[case]
    with tempfile.TemporaryDirectory(dir=root) as temp:
        options = dict(flags)
        server = parameters(task, "h1hand", seed, temp, menu=flags.get("menu", False),
                            both=flags.get("both", False), references=flags.get("transfer") in transfers.REGISTERED,
                            pickup_column=flags.get("transfer") in transfers.COLUMNS,
                            heading=options.pop("heading", False),
                            variant=options.pop("variant", None))
        path = Path(temp)/case
        async with Client(server) as client:
            tree = (await client.call_tool("rcl_observe", {})).structured_content
            summary = await run(client, agent, task, request(case, tree["scene"]), execute=True, out=path, **options)
        save(path/"summary.json", summary)
        path.rename(root/case)
    row = load(case, root)
    print(inspect(row)[1], flush=True)
    return row


async def replay(row):
    expected = iter(inspect(row)[0])

    def recorded(system, user, png):
        event, rgb = next(expected)
        require((system, user, rgb_digest(png)) == (event["system"], event["user"], rgb), "Operator input drift")
        return event["generation"]

    with tempfile.TemporaryDirectory() as folder:
        latest = await operate(row["case"], Path(folder), recorded)
        require(next(expected, None) is None and normalize(row) == normalize(latest), "MCP transcript drift")


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("run", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path)
    groups = p.add_mutually_exclusive_group()
    groups.add_argument("--plans", action="store_true", help="Exercise the revised route and transfer clients")
    groups.add_argument("--guides", action="store_true", help="Exercise reviewed menus, scripts and references")
    groups.add_argument("--signs", action="store_true", help="Exercise a sign change after the second leg")
    groups.add_argument("--branches", action="store_true", help="Try all exits with changing or remembered signs")
    groups.add_argument("--choices", action="store_true", help="Exercise review, access and numbered menus")
    groups.add_argument("--lessons", action="store_true", help="Exercise learned orders and example controls")
    groups.add_argument("--delayed", action="store_true", help="Exercise delayed choices with lit commands")
    groups.add_argument("--patterns", action="store_true", help="Choose among named patterns on the same table")
    groups.add_argument("--switch", action="store_true", help="Read changing panels and a measured lever")
    groups.add_argument("--echo", action="store_true", help="Combine past and current lamps during a press sequence")
    groups.add_argument("--spelling", action="store_true", help="Compare numbered and copyable program choices")
    groups.add_argument("--compact", action="store_true", help="Use program prefixes and switch forms")
    groups.add_argument("--rules", action="store_true", help="Offer rule selectors with both option orders")
    groups.add_argument("--updates", action="store_true", help="Deliver messages after release on the shared table")
    groups.add_argument("--reconsider", action="store_true", help="Offer a new form only after a rejection")
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    stem, cases = "mcp", ORIGINAL
    for group, examples in (("plans", PLANS), ("guides", GUIDES), ("signs", SIGNS),
                            ("branches", BRANCHES), ("choices", CHOICES), ("lessons", LESSONS),
                            ("delayed", DELAYED), ("patterns", PATTERNS), ("switch", SWITCH),
                            ("echo", ECHO), ("spelling", SPELLING), ("compact", COMPACT_CHOICES), ("rules", RULES),
                            ("updates", FOLLOWUPS), ("reconsider", CORRECTIONS)):
        if getattr(args, group):
            stem, cases = "mcp-"+group, examples
    args.folder = args.folder or Path("runs")/("contact-"+stem)
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.mode == "run":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for case in cases:
                if (args.folder/case).exists():
                    inspect(load(case, args.folder))
                else:
                    await operate(case, args.folder, agent)
    archive = args.root/f"{stem}.jsonl.gz"
    if args.mode in ("run", "pack"):
        data = [load(k, args.folder) for k in cases]
        results = [inspect(r)[1] for r in data]
        save_rows(archive, data)
        save(args.root/f"{stem}.json", results)
        return
    data = list(read(archive))
    require([r["case"] for r in data] == list(cases) and
            [inspect(r)[1] for r in data] == read_json(args.root/f"{stem}.json"),
            "Missing demonstrations or transcript changes")
    if args.mode == "replay":
        for r in data:
            await replay(r)
    print(len(data), "unscored MCP demonstrations checked")


if __name__ == "__main__":
    asyncio.run(main())
