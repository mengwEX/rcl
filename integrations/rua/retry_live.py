"""Exercise the fitted rule through MCP on every development trigger. Not a new test split."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path

from .operator import MODEL, REVISION, Operator
from .report import HERE, read, require
from .retry import BASE, POLICY, SECOND, TRAIN, read_codes, route
from .rsi import fingerprint, read_json, save_rows
from .targeting import prompt_id


def development():
    rows = list(read(TRAIN))
    require(fingerprint(rows) == read_json(POLICY)["development"], "Development data changed")
    codes = read_codes(POLICY)
    return [row for row in rows if route(row["runs"][BASE]["plan"], codes)]


class Observer:
    """Log the inputs delivered to the unchanged model, including a second turn if any."""
    def __init__(self, operator):
        self.operator, self.inputs = operator, []

    def generate(self, chat):
        rgb = chat[1]["content"][0]["image"]
        self.inputs.append(dict(prompt=prompt_id(chat), rgb=hashlib.sha256(rgb.tobytes()).hexdigest()))
        return self.operator.generate(chat)


async def run(folder, model, output):
    from mcp import Client

    from examples.vision import operate, params
    from integrations.rua.call_examples import case
    rows = development()
    folder.mkdir(parents=True, exist_ok=False)
    operator = Operator(model)
    out = []
    for i, row in enumerate(rows):
        seed = row["seed"]
        task = case(seed)
        sink = Observer(operator)
        log = folder/f"{seed}.jsonl"
        async with Client(params("h1hand", task["scene"], seed, compensate=True)) as client:
            result = await operate(client, sink, task["text"], reference=task["reference"], execute=True,
                                   log=log, compensate=True, checkpoint="local" if model else MODEL+"@"+REVISION,
                                   guide=BASE, retry_codes=read_codes(POLICY))
        events = list(map(json.loads, log.read_text(encoding="utf-8").splitlines()))
        out.append(dict(seed=seed, inputs=sink.inputs, events=events, status=result["status"]))
        print(i+1, seed, result["status"], flush=True)
    save_rows(output, out)


def audit(output):
    source = development()
    rows = list(read(output))
    require([r["seed"] for r in rows] == [r["seed"] for r in source], "Incomplete live replay")
    statuses = Counter()
    tokens, dispatched = 0, 0
    codes = list(read_codes(POLICY))
    for original, row in zip(source, rows):
        events = row["events"]
        tools = [x["tool"] for x in events]
        expect = original["runs"][SECOND]
        receipt = expect.get("receipt")
        order = ["rcl_observe", "camera", "rcl_catalog", "generate", "rcl_check", "generate", "rcl_check"]
        if expect["plan"]["status"] != "rejected":
            order += ["rcl_compare"]
        if receipt:
            order += ["rcl_run", "rcl_observe", "camera"]
        require(order == tools, f"Unexpected calls at {row['seed']}")
        tree = events[0]["result"]
        require(dict(tree, snapshot=original["view"]["tree"]["snapshot"]) == original["view"]["tree"],
                "Unexpected public observation")
        require(events[1]["result"]["rgb_sha256"] == original["view"]["rgb"], "Image drift")
        require(len(row["inputs"]) == 2, "Expected one retry")
        for i, guide in enumerate((BASE, SECOND)):
            expected = original["generation"]["answers"][guide]
            require(row["inputs"][i] == dict(prompt=expected["prompt"], rgb=original["view"]["rgb"]),
                    "Model input drift")
            gen, check = events[3+i*2:5+i*2]
            require(gen["args"]["guide"] == guide and gen["args"]["retry_codes"] == codes, "Wrong guide")
            require(all(gen["result"][k] == expected[k] for k in ("raw", "input_tokens", "output_tokens")),
                    "Generation drift")
            tokens += gen["result"]["output_tokens"]
            require(check["args"]["source"] == expected["raw"] and check["args"]["snapshot"] == tree["snapshot"],
                    "Checked another batch")
            plan = original["runs"][guide]["plan"]
            if plan["status"] == "rejected":
                require(check["result"]["error"] == plan["error"], "Different preflight rejection")
            else:
                require(check["result"]["status"] == "valid", "Preflight changed")
                require(events[7]["result"] == plan, "Comparison changed")
        if receipt:
            event = events[8]
            require(event["args"]["source"] == original["generation"]["answers"][SECOND]["raw"]
                    and event["args"]["snapshot"] == tree["snapshot"], "Dispatch changed")
            actual = event["result"]
            require(actual["before"] == tree["snapshot"] and actual["after"] == events[9]["result"]["snapshot"]
                    and events[10]["args"]["snapshot"] == actual["after"], "Session gap")
            require(all(actual.get(k) == receipt.get(k) for k in ("status", "elapsed_ms", "reports", "episode", "error")),
                    "Different physics")
            dispatched += 1
        require(row["status"] == (receipt or expect["plan"])["status"], "Final status changed")
        statuses[row["status"]] += 1
    print(len(rows), "development triggers,", 2*len(rows), "generations,", tokens, "output tokens,",
          dispatched, "dispatches,", dict(statuses))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "audit"))
    parser.add_argument("--folder", type=Path, default=Path("runs/retry-live"))
    parser.add_argument("--model", type=Path)
    parser.add_argument("--output", type=Path, default=HERE/"retry-live.jsonl.gz")
    args = parser.parse_args()
    if args.mode == "run":
        if args.output.exists():
            parser.error("Choose a new archive path")
        asyncio.run(run(args.folder, args.model, args.output))
    audit(args.output)
