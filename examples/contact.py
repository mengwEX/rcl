"""Operate a single local physics episode from an instruction using RCL over MCP."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

from integrations.rua.contact import fetch_trials, push
from integrations.rua.contact.evidence import ROOT
from integrations.rua.contact.inference import Inference, checkpoint, rgb_digest
from integrations.rua.navigation import trials
from integrations.rua.rsi import read_json
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from .vision import LAUNCH, params, read_image

TASKS = ("push", "maze", "fetch-pick", "fetch-push", "fetch-slide", "table-match", "table-stack", "table-swap")


def parameters(task, robot, seed, temp, calibrated=False, *, menu=False, both=False, references=False):
    if references and not (task.startswith("table-") and menu):
        raise ValueError("Registered references require the tabletop menu")
    if menu and not task.startswith(("table-", "fetch-")):
        raise ValueError("The arm menu requires a Fetch or tabletop task")
    if both and (task != "push" or calibrated):
        raise ValueError("The two-hand policy requires Push and its own calibration")
    if task == "push":
        server = params(robot, task, seed)
        if both:
            file = LAUNCH.parents[1]/"examples/sim"/f"hands-{robot}.json"
            server.args.extend(["--two-hands", str(file)])
            return server
        file = LAUNCH.parents[1]/"examples/sim"/f"sweep-{robot}.json"
        if not calibrated:
            file = Path(temp).resolve()/"sweep.json"
            file.write_text(json.dumps(dict(robot=robot, sweep=push.NOMINAL)), encoding="utf-8")
        server.args.extend(["--sweep-calibration", str(file)])
        return server
    cmd = [task, "--seed", str(seed)]
    if menu:
        cmd.append("--menu")
    if references:
        cmd.append("--references")
    env = {"MUJOCO_GL": os.getenv("MUJOCO_GL", "egl")}
    if task == "maze":
        cmd.extend(["--robot", robot])
        if "RCL_HB_PATH" in os.environ:
            env["RCL_HB_PATH"] = str(Path(os.environ["RCL_HB_PATH"]).resolve())
    return StdioServerParameters(command=str(LAUNCH), args=cmd, env=env)


def interface(task, learned=False, *, menu=False, both=False):
    if both:
        from integrations.rua.contact import hands
        if task != "push" or learned or menu:
            raise ValueError("The two-hand guide is specific to Push")
        return hands.role(False), hands.message, push.feedback, push.LIMIT, True
    if task.startswith("table-"):
        from integrations.rua.tabletop import trials as tabletop
        from integrations.rua.tabletop.calibration import ROOT as TABLE_ROOT
        if learned and not menu:
            raise ValueError("Tabletop review changes require --menu")
        edits = ["menu"] if menu else []
        if learned:
            edits.extend(read_json(TABLE_ROOT/"table-policy.json")["rules"]["selected"])
        return (tabletop.role(edits), lambda *items: tabletop.message(*items, edits=edits),
                fetch_trials.feedback, tabletop.LIMIT, True)
    if menu:
        if not task.startswith("fetch-"):
            raise ValueError("The arm menu requires a Fetch or tabletop task")
        edits = read_json(ROOT/"interaction-policy.json")["rules"]["selected"] if learned else []
        return (fetch_trials.role("menu", edits), lambda *items: fetch_trials.message("menu", *items, edits=edits),
                fetch_trials.feedback, fetch_trials.LIMIT, True)
    study = "fetch" if task.startswith("fetch-") else task
    edits = read_json(ROOT/f"{study}-policy.json")["rules"]["selected"] if learned else []
    if task == "push":
        return (push.STROKE, lambda *items: push.view(*items, edits=edits), push.feedback, push.LIMIT,
                "repeat" in edits)
    if task == "maze":
        return (trials.role(edits), lambda *items: trials.view(*items, edits=edits),
                lambda raw, reply: trials.feedback(raw, reply, edits), trials.LIMIT, True)
    return (fetch_trials.role("contact", edits),
            lambda *items: fetch_trials.message("contact", *items, edits=edits),
            fetch_trials.feedback, fetch_trials.LIMIT, True)


async def operate(client, agent, task, text, *, execute=False, learned=False, out=None, route=False,
                  route_hold=False, menu=False, both=False, route_guide=None, transfer=None):
    if (route or route_hold or route_guide) and task != "maze":
        raise ValueError("Route plans require the Maze base driver")
    if transfer and (not task.startswith("table-") or not menu or learned):
        raise ValueError("Transfers require a tabletop menu and a dedicated guide")
    if out:
        out.mkdir(exist_ok=False, parents=True)
        (out/"instruction.txt").write_text(text+"\n", encoding="utf-8")

    def log(event, **data):
        if out:
            with (out/"events.jsonl").open("a", encoding="utf-8") as stream:
                print(json.dumps(dict(event=event, **data), ensure_ascii=False, allow_nan=False), file=stream)

    async def call(name, **args):
        result = await client.call_tool(name, args)
        if result.is_error:
            raise ValueError(result.content)
        log(name, args=args, result=result.structured_content)
        return result.structured_content

    async def observe(index):
        tree = await call("rcl_observe")
        check_tree(tree)
        _, png = await read_image(client, tree["snapshot"])
        log("observation", index=index, rgb_sha256=rgb_digest(png), snapshot=tree["snapshot"])
        if out:
            (out/f"{index:02}.png").write_bytes(png)
        return tree, png

    if transfer:
        from .transfer_client import operate_transfer
        return await operate_transfer(agent, task, text, execute, call, observe, log, transfer)
    if route or route_hold or route_guide:
        from .route_client import operate_route
        return await operate_route(agent, text, execute, learned, call, observe, log,
                                   hold=route_hold, guide=route_guide)
    system, view, feedback, limit, stop_repeat = interface(task, learned, menu=menu, both=both)
    tree, png = await observe(0)
    turns, history = [], []
    for i in range(limit):
        if not tree["scene"]["remaining_ms"] or (stop_repeat and push.repeated(history)):
            break
        catalog = await call("rcl_catalog")
        check_catalog(tree, catalog)
        user = view(tree, catalog, text, history)
        reply = await asyncio.to_thread(agent, system, user, png)
        log("generation", system=system, user=user, generation=reply)
        raw = reply["raw"]
        batch = dict(snapshot=tree["snapshot"], source=raw, syntax=COMPACT)
        check = await call("rcl_check", **batch, preview=True)
        item = dict(generation=reply, check=check)
        turns.append(item)
        if not execute:
            break
        if check["status"] == "valid":
            r = await call("rcl_run", request_id=f"rua-{i}", **batch)
            item["receipt"] = r
            if r["before"] != tree["snapshot"]:
                raise RuntimeError("Receipt does not match the requested state")
        history.append(feedback(raw, item.get("receipt", check)))
        before = tree
        tree, png = await observe(i+1)
        if "receipt" in item:
            if tree["snapshot"] != item["receipt"]["after"]:
                raise RuntimeError("Unexpected observation after execution")
        elif before != tree:
            raise RuntimeError("State changed after rejection")
    return dict(task=task, instruction=text, execute=execute, turns=turns, final_scene=tree["scene"])


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("instruction")
    p.add_argument("--task", choices=TASKS, required=True)
    p.add_argument("--robot", choices=("h1", "h1hand"))
    p.add_argument("--seed", type=int, default=9004)
    p.add_argument("--model", type=Path, help="Local pinned Qwen3-VL-4B-Instruct directory")
    p.add_argument("--out", type=Path, help="New directory for PNG frames and exact protocol events")
    p.add_argument("--learned", action="store_true", help="Use the study's selected interface changes")
    p.add_argument("--route", action="store_true", help="Offer client-side route plans in Maze")
    p.add_argument("--route-hold", action="store_true", help="Offer explicit arrival and hold plans in Maze")
    p.add_argument("--route-guide", choices=("refresh", "focus"), help="Try a revised Maze interface")
    p.add_argument("--menu", action="store_true", help="Offer preflighted arm calls in Fetch and tabletop scenes")
    from integrations.rua.tabletop.transfers import METHODS, REFERENCES, SCRIPTS
    p.add_argument("--transfer", choices=(*METHODS, *SCRIPTS, *REFERENCES),
                   help="Offer separate handling, transfers or a checked handling script on the tabletop")
    p.add_argument("--calibrated", action="store_true", help="Use the device-specific Push candidate")
    p.add_argument("--two-hands", action="store_true", help="Let RUA select a hand on the calibrated Push policy")
    p.add_argument("--execute", action="store_true", help="Enable simulation steps. Default is one preflight.")
    args = p.parse_args()
    if args.transfer:
        if not args.task.startswith("table-") or args.learned:
            p.error("--transfer has its own tabletop guide")
        args.menu = True
    if not 0 <= args.seed < 2**32 or not args.instruction.strip():
        p.error("Supply an instruction and a seed in 0..4294967295")
    if args.robot and args.task.startswith(("fetch-", "table-")):
        p.error("--robot selects a humanoid")
    if args.menu and not args.task.startswith(("fetch-", "table-")):
        p.error("--menu requires a Fetch or tabletop task")
    if args.learned and args.task.startswith("table-") and not args.menu:
        p.error("Tabletop review changes require --menu")
    if args.calibrated and args.task != "push":
        p.error("--calibrated is for humanoid Push")
    if args.two_hands and (args.task != "push" or args.learned or args.calibrated):
        p.error("--two-hands is for Push and has its own calibration and guide")
    if (args.route or args.route_hold or args.route_guide) and args.task != "maze":
        p.error("--route is for Maze")
    if args.route_guide and (args.route or args.route_hold or args.learned):
        p.error("--route-guide already specifies a complete interface")
    if args.route_hold and (args.learned or args.route):
        p.error("--route-hold has its own guide and includes ordinary routes")
    if args.out and args.out.exists():
        p.error("--out must be a new directory")
    with tempfile.TemporaryDirectory() as temp:
        server = parameters(args.task, args.robot or "h1hand", args.seed, temp, args.calibrated, menu=args.menu,
                            both=args.two_hands, references=args.transfer in REFERENCES)
        with Inference(args.model) as agent:
            async with Client(server) as client:
                result = await operate(client, agent, args.task, args.instruction, execute=args.execute,
                                       learned=args.learned, out=args.out, route=args.route, route_hold=args.route_hold,
                                       menu=args.menu, both=args.two_hands, transfer=args.transfer)
    result["operator"] = checkpoint()
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    if args.out:
        (args.out/"summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n",
                                             encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
