"""Change only the instruction. The same observation must allow match, stack and exchange."""

from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from rcl import macro

from ..contact import review
from ..contact.evidence import paired
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import bindings, lessons, patterns, prefixes, spelling, study, transfers
from . import transfer_study as common
from .completion import completion
from .tasks import TASKS
from .trials import LIMIT

DEVELOP = tuple(range(41600, 41632))
CONFIRM = tuple(range(41728, 41792))
METHODS = ("checked", "examples", "per_move", "routine")
PAIRS = (("checked", "examples"), ("examples", "per_move"), ("examples", "routine"))


def triple(rows):
    return [rows[i:i+3] for i in range(0, len(rows), 3)]


def summaries(rows):
    for chunk in triple(rows):
        detail = [completion(r) for r in chunk]
        yield dict(seed=chunk[0]["seed"], outcome=dict(
            all_three=all(c["strict"] for c in detail),
            all_clean=all(c["clean_wait"] for c in detail),
            at_least_two=sum(c["strict"] for c in detail) >= 2,
            hazard=any(r["outcome"]["dropped"] or c["multi_load"] for r, c in zip(chunk, detail)),
            distinct_sources=len({r["turns"][0]["generation"]["raw"] for r in chunk}) == 3))


def verify(group, arms, seeds):
    require(list(group) == list(arms), "Missing shared guide")
    for name, rows in group.items():
        require([(r["seed"], r["task"]) for r in rows] == list(product(seeds, TASKS)), "Missing shared request")
        for row in rows:
            transfers.audit(row, row["task"], row["seed"], arms[name], name != "gray", shared=True)
        for position, chunk in enumerate(triple(rows)):
            turns = [r["turns"][0] for r in chunk]
            require(len({r["instruction"] for r in chunk}) == 3 and
                    len({fingerprint(dict(t["tree"], snapshot=None)) for t in turns}) == 1
                    and len({t["rgb"] for t in turns}) == len({t["role_sha256"] for t in turns}) == 1,
                    "Incorrect instruction-only contrast")
            tree = turns[0]["tree"]
            require(lessons.support(tree) == (2, 3, 2, 2), "Missing tabletop relations")
            if arms[name] in prefixes.METHODS:
                lib = patterns.library("named")
                original = tuple(macro.bind(line, tree, library=lib, tags=True)
                                 for line in spelling.offers(tree, LIMIT, "semantic"))
                prefixes.verify(tree, LIMIT, arms[name], original)
            if arms[name] in spelling.METHODS:
                offered = spelling.offers(tree, LIMIT, arms[name])
                require(1 <= len(offered) <= 25 and offered[-1] == "wait_remaining()",
                        "Missing timer or unexpected alternatives")
                if name == "opposite" and "semantic" in group:
                    other = group["semantic"][3*position]["turns"][0]["tree"]
                    original = spelling.offers(other, LIMIT, "semantic")
                    require(offered[:-1] == original[:-1][::-1], "Order intervention changed available programs")
            if arms[name] in bindings.METHODS:
                choices = bindings.options(tree, LIMIT, arms[name])
                require(len(choices.calls) == len(set(choices.calls)) == 25,
                        "Missing or duplicate program bindings")
                if name == "backwards" and "described" in group:
                    other = group["described"][3*position]["turns"][0]["tree"]
                    require(choices.calls == bindings.options(other, LIMIT, "described").calls[::-1],
                            "Program menu order drift")
            for k, method in zip(("examples", "routine"), lessons.FILTERED):
                require(lessons.guide(transfers.LINKED, k, tree) == lessons.guide(transfers.LINKED, method, tree),
                        "Filter removed an example on the common fixture")
    common.verify_views(group)


def metrics(rows):
    result = common.monitored(rows)
    sets = list(summaries(rows))
    result.update(resets=len(sets), **{k: sum(s["outcome"][k] for s in sets) for k in sets[0]["outcome"]})
    result.update({k: sum(r["outcome"]["strict"] for r in rows if r["task"] == k) for k in TASKS})
    return result


def development(root, folder, stem, methods, dev, test):
    archive, ledger = (root/f"{stem}-{ext}" for ext in ("development.jsonl.gz", "policy.json"))
    arms = {k: k for k in methods}
    group = review.collect(read(archive)) if folder is None else study.load(folder, arms, product_list(dev))
    verify(group, arms, dev)
    scores = {k: metrics(v) for k, v in group.items()}
    def rank(k):
        v = scores[k]
        return v["hazard"], -v["all_clean"], -v["all_three"], -v["clean_wait"], -v["strict"], v["calls"], k
    best = min(scores, key=rank)
    policy = dict(scores=scores, records=review.digest(group), selected=best, test=list(test), arms=dict(arms, gray=best),
                  probes=fingerprint(read_json(root/"shared-calibration.json")))
    if folder is not None:
        save_rows(archive, review.packed(group))
        save(ledger, policy)
    require(policy == read_json(ledger), "Development drift")
    print("Development", {k: (v["strict"], v["all_three"], v["clean_wait"]) for k, v in scores.items()})
    return policy, group


def product_list(seeds, tasks=TASKS):
    return [(task, s) for s, task in product(seeds, tasks)]


def report(groups, policy, pairs):
    verify(groups, policy["arms"], policy["test"])
    scores = {k: metrics(rows) for k, rows in groups.items()}
    data = {k: list(summaries(v)) for k, v in groups.items()}
    effects = []
    for a, b in [*pairs, ("gray", policy["selected"])]:
        change = paired(data, a, b, lambda o: o["all_clean"])
        hazards = paired(data, a, b, lambda o: o["hazard"])
        tasks = {task: paired({k: [r for r in groups[k] if r["task"] == task] for k in (a, b)},
                               a, b, lambda o: o["strict"]) for task in TASKS}
        change.update(tasks=tasks, new_hazards=hazards["gained"],
                      supported=(len(change["gained"]) >= len(change["lost"])+6 and not hazards["gained"]
                                 and all(scores[b][k] >= scores[a][k] for k in TASKS)))
        effects.append(change)
    return (table([dict(method=k, **v) for k, v in scores.items()]),
            dict(policy=fingerprint(policy), records=review.digest(groups), changes=effects))


def run(stem="shared", methods=METHODS, dev=DEVELOP, test=CONFIRM, pairs=PAIRS, *,
        tasks=TASKS, prepare=development, evaluate=report):
    p = common.parser()
    p.set_defaults(folder=Path("runs")/stem)
    p.description = __doc__
    args = p.parse_args()
    def generate(arms, seeds):
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, method in arms.items():
                common.generate(agent, args.folder, name, method, product_list(seeds, tasks), shared=True)
    if args.mode == "fit":
        if not methods:
            p.error("This comparison uses a previously archived development split. Start with seal.")
        generate({k: k for k in methods}, dev)
        return
    root = args.root
    policy, previous = prepare(root, args.folder if args.mode == "seal" else None, stem, methods, dev, test)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        generate(policy["arms"], test)
    archive, ledger, sheet = (root/f"{stem}.{ext}" for ext in ("jsonl.gz", "json", "csv"))
    if args.mode in ("confirm", "pack"):
        groups = study.load(args.folder, policy["arms"], product_list(test, tasks))
        csv, data = evaluate(groups, policy, pairs)
        save_rows(archive, review.packed(groups))
        save(ledger, data)
        with sheet.open("x") as stream:
            stream.write(csv)
    else:
        groups = review.collect(read(archive))
        csv, data = evaluate(groups, policy, pairs)
    require(sheet.read_text() == csv and read_json(ledger) == data, "Changed evidence")
    print(csv)
    if args.mode == "replay":
        jobs = [(rows[i:i+12], args.pixels) for block in (previous, groups)
                for rows in block.values() for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(common.replay, jobs)), "shared tabletop episodes replayed")


if __name__ == "__main__":
    run()
