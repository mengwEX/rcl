"""Fixed RCL controls on separate device seeds. Query no model and report no agent scores."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..report import HERE, read, require
from ..rsi import fingerprint, save_rows
from .tasks import TASKS, layout, route, score

ROOT = HERE/"tabletop"
SEEDS = range(12000, 12032)
VARIANTS = ("direct", "short", "clear")
DEVICE = {}


def sources(task, spec, variant):
    approach = "reach" if variant == "direct" else "approach"
    height = 50 if variant == "short" else 100
    for k, destination in route(task, spec):
        yield (f"tool.gripper.curl_pct(0)\ntool.{approach}({k})\ntool.gripper.clamp()\n"
               f"tool.move_mm(up,{height})")
        yield (f"tool.{approach}({destination})\ntool.gripper.curl_pct(0)\ntool.move_mm(up,{height})")


def evaluate(args):
    from .world import PROFILE, Driver, Recorder, World
    task, seed, variant = args
    if not DEVICE:
        DEVICE[0] = World()
    world = DEVICE[0]
    record = Recorder(world, task, seed)
    driver = Driver(record.start, record.step, **PROFILE)
    host, calls = Adapter(driver), []
    for i, src in enumerate(sources(task, world.spec, variant)):
        reply = host.run(f"cal-{i}", host.observe()["snapshot"], src, syntax=COMPACT)
        require(host.last_fault is None, "Device fault")
        calls.append(dict(source=src, status=reply["status"], error=reply.get("error")))
    trace = record.finish(driver)
    return dict(task=task, seed=seed, variant=variant, calls=calls, trace=fingerprint(trace),
                outcome=score(task, world.spec, trace))


def grid():
    return [(task, seed, variant) for task in TASKS for seed in SEEDS for variant in VARIANTS]


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(evaluate, grid(), chunksize=4))


def sequence(reference):
    """Re-run exactly the mechanical program via the optional paired shorthands."""
    from .trials import profile
    from .world import Driver, Recorder, World
    if not DEVICE:
        DEVICE[0] = World()
    world = DEVICE[0]
    task, seed = reference["task"], reference["seed"]
    record = Recorder(world, task, seed)
    driver = Driver(record.start, record.step, **profile(["sequence"]))
    host = Adapter(driver)
    for i, (item, target) in enumerate(route(task, world.spec)):
        for j, src in enumerate([f"tool.pick({item})", f"tool.place({target})"]):
            tree = host.observe()
            manual = reference["calls"][i*2+j]["source"]
            a = host.check(tree["snapshot"], src, syntax=COMPACT, preview=True)
            b = host.check(tree["snapshot"], manual, syntax=COMPACT, preview=True)
            require(a["status"] == b["status"] == "valid" and a["canonical"] == b["canonical"],
                    "Shorthand differs from the expected mechanical source")
            receipt = host.run(f"probe-{i}-{j}", tree["snapshot"], src, syntax=COMPACT)
            require(receipt["status"] == "succeeded" and host.last_fault is None, "Motion failure")
    trace = record.finish(driver)
    require(fingerprint(trace) == reference["trace"] and score(task, world.spec, trace) == reference["outcome"],
            "Different controls, observations or task score")
    return 1


def transfer(reference, *, guard=False, reuse=False):
    """The known plan must generate the same unmodified controls as the long form."""
    from rcl import projection, routine
    from rcl.transfer import dispatch

    from ..plan import execute
    from .transfers import profile as transfer_profile
    from .trials import profile
    from .world import Driver, Recorder, World
    if not DEVICE:
        DEVICE[0] = World()
    world = DEVICE[0]
    task, seed = reference["task"], reference["seed"]
    record = Recorder(world, task, seed)
    params = transfer_profile("column") if guard else profile(["sequence"])
    driver = Driver(record.start, record.step, **params)
    host = Adapter(driver)
    ids = ",".join(name for pair in route(task, world.spec) for name in pair)
    tree = host.observe()
    source = f"tool.transfer({ids})"
    if reuse:
        from .lessons import allowed
        template = routine.extract(source, tree)
        args = [template["order"], *template["objects"], *template["targets"]]
        flow = routine.dispatch("tool.routine("+",".join(args)+")", tree, 6, "probe", allowed=allowed())
    else:
        send = projection.dispatch if guard else dispatch
        flow = send(source, tree, 6, "probe")
    reply = execute(flow, lambda name, args: getattr(host, name)(**args))
    require(reply["status"] == "succeeded" and host.last_fault is None,
            f"Transfer failed for {task} {seed} {reply.get('error')}")
    require(len(reply["legs"]) == len(reference["calls"]), "Wrong number of handling calls")
    trace = record.finish(driver)
    require(fingerprint(trace) == reference["trace"] and score(task, world.spec, trace) == reference["outcome"],
            "Different controls, observations or task score")
    return 1


def guarded(reference):
    return transfer(reference, guard=True)


def routine(reference):
    return transfer(reference, guard=True, reuse=True)


def selection(reference):
    """Try both row orders at each state, then alternate the actual order used to select the known control."""
    from rcl.selection import transfers

    from ..plan import execute
    from .transfers import profile
    from .world import Driver, Recorder, World
    if not DEVICE:
        DEVICE[0] = World()
    world = DEVICE[0]
    task, seed = reference["task"], reference["seed"]
    log = Recorder(world, task, seed)
    driver = Driver(log.start, log.step, **profile("indexed"))
    host = Adapter(driver)
    for i, (item, dest) in enumerate(route(task, world.spec)):
        slots = 6-2*i
        src = f"tool.transfer({item},{dest})"
        tree = host.observe()
        menus = [transfers(tree, "tool", slots=slots, reverse=flag) for flag in (False, True)]
        require(menus[0].calls == menus[1].calls[::-1] and src in menus[0].calls, "Missing mechanical transfer")
        offered = menus[(i+seed)%2]
        raw = f"select({1+offered.calls.index(src)})"
        result = execute(offered.dispatch(raw, tree, slots, f"probe-{i}"),
                         lambda name, args: getattr(host, name)(**args))
        require(result["status"] == "succeeded" and result["bound"] == src and len(result["legs"]) == 2,
                "Selection did not execute its two measured stages")
    trace = log.finish(driver)
    require(fingerprint(trace) == reference["trace"] and score(task, world.spec, trace) == reference["outcome"],
            "Different controls, observations or task score")
    return 1


def report(rows):
    require([(r["task"], r["seed"], r["variant"]) for r in rows] == grid(), "Probe grid drift")
    for r in rows:
        task, variant = r["task"], r["variant"]
        calls = sources(task, layout(task, r["seed"]), variant)
        require([t["source"] for t in r["calls"]] == list(calls), "Changed fixed probes")
    result = {}
    for task in TASKS:
        result[task] = {}
        for v in VARIANTS:
            data = [r for r in rows if r["task"] == task and r["variant"] == v]
            result[task][v] = dict(n=len(data), strict=sum(r["outcome"]["strict"] for r in data),
                                   stable_pair=sum(r["outcome"]["stable"] == 2 for r in data),
                                   clear=sum(r["outcome"]["clear"] for r in data),
                                   dropped=sum(r["outcome"]["dropped"] for r in data),
                                   reached=sum(all(c["status"] == "succeeded" for c in r["calls"]) for r in data))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    actions = dict(sequence=sequence, transfer=transfer, guarded=guarded, selection=selection, routine=routine)
    p.add_argument("command", choices=("fit", "audit", "replay", *actions))
    p.add_argument("--archive", type=Path, default=ROOT/"probes.jsonl.gz")
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    if args.command == "fit":
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        data = compute(args.workers)
        report(data)
        save_rows(args.archive, data)
    data = list(read(args.archive))
    if args.command == "replay":
        require(data == compute(args.workers), "Mechanical probes drifted")
    if args.command in actions:
        probe = actions[args.command]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            count = sum(pool.map(probe, (r for r in data if r["variant"] == "clear"), chunksize=4))
        print(count, "mechanical trials matched the long form exactly")
    print(report(data))


if __name__ == "__main__":
    main()
