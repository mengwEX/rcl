"""Fixed inputs on the shared table. Test both spellings against identical physical trajectories."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product

from rcl import resume, script
from rcl.adapter import Adapter

from ..plan import execute
from ..report import read, require
from ..rsi import fingerprint
from . import shared_calibration, tasks, transfers, updates
from .calibration import ROOT
from .completion import loads
from .trials import LIMIT


def check(seeds):
    from .world import Driver, Recorder, World
    world = World()
    output = []
    for seed, task in product(seeds, updates.TASKS):
        results = []
        for method in ("tail", "resume"):
            log = Recorder(world, "shared", seed)
            driver = Driver(log.start, log.step, registration={"samples": {}}, **transfers.profile(method))
            host = Adapter(driver)
            # The desired moves are used solely for this mechanical test. There is no inference.
            route = tasks.route(task, world.spec)
            answers = [f"tool.transfer({route[0][0]},base)"]
            if task != "stop":
                args = ",".join(k for pair in route[1:] for k in pair)
                answers.append(f"tool.transfer({args})" if method == "tail" else f"tool.resume({task})")
            answers.append(script.REST)
            prior, slots = [], LIMIT
            for index, answer in enumerate(answers):
                tree = host.observe()
                if index == 1 and method == "resume":
                    calls, context = updates.window(tree, slots, method, prior)
                    view = resume.delivery_references(tree, slots, **context)
                    require(tuple(view) == calls and view[script.REST] == [], "Changed offer after release")
                    stack, = view["tool.resume(stack)"]
                    exchange = view["tool.resume(swap)"]
                    require(stack["load"] == "remaining" and stack["above"] == "delivered"
                            and [(m["load"], m["at_start_of"]) for m in exchange] ==
                            [("remaining", ["delivered"]), ("delivered", ["remaining"])],
                            "Load identities changed in the delivery view")
                gen = updates.flow(answer, tree, slots, method, index, prior)
                result = execute(gen, lambda name, args: getattr(host, name)(**args))
                require(result["status"] == "succeeded" and not host.last_fault, f"Failed {seed} {task} {answer}")
                slots -= len(result["legs"])
                prior.append(dict(tree=tree, result=result))
            trace = log.finish(driver)
            require(tasks.score(task, world.spec, trace)["strict"] and not loads(trace)[1] and
                    trace["used"] == tasks.HORIZON and prior[1]["tree"]["scene"]["tick"] == 57,
                    f"Missed checkpoint or physical requirement at {seed} {task}")
            results.append(fingerprint(trace))
        require(results[0] == results[1], "The continuation name altered the trajectory")
        output.append((seed, task, results[0]))
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, default=2)
    args = p.parse_args()
    reference = {(r["seed"], r["task"]): r["trace"] for r in read(ROOT/"shared-calibration.jsonl.gz")}
    seeds = shared_calibration.SEEDS
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        rows = [r for group in pool.map(check, [seeds[i:i+4] for i in range(0, len(seeds), 4)]) for r in group]
    require([(s, task) for s, task, _ in rows] == list(product(seeds, updates.TASKS)), "Missing trials")
    require(all(reference[s, task] == digest for s, task, digest in rows if task != "stop"),
            "Old and interrupted programs should have the same physical effects")
    print(len(rows), "paired mechanical trajectories matched", fingerprint(rows))


if __name__ == "__main__":
    main()
