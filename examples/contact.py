"""Operate a single local physics episode from an instruction using RCL over MCP."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters

from integrations.rua.contact import push
from integrations.rua.contact.inference import Inference, checkpoint, rgb_digest
from integrations.rua.contact.interfaces import interface
from integrations.rua.switch import echo, guides, numbered, paced
from rcl import RCLError, expect
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from .vision import LAUNCH, params, read_image

PANELS = {"switch": guides.CLOCKS+paced.ALL, "echo": echo.ALL+numbered.ALL}
TASKS = ("push", "maze", "junction", "cue", *PANELS, "fetch-pick", "fetch-push", "fetch-slide",
         "table-match", "table-stack", "table-swap", "table-shared")


def parameters(task, robot, seed, temp, calibrated=False, *, menu=False, both=False, references=False, variant=None,
               pickup_column=False, heading=False, early_press=False):
    variants = {"echo": echo.CHOICES, "switch": (0, 1), "junction": (0, 1, 2), "cue": (0, 1, 2)}.get(task, ())
    if variant is not None and (type(variant) is not int or variant not in variants):
        raise ValueError("Unexpected variant for this task")
    if references and not (task.startswith("table-") and menu):
        raise ValueError("Registered references require the tabletop menu")
    if pickup_column and not (task.startswith("table-") and menu):
        raise ValueError("Pickup columns require the tabletop menu")
    if heading and task != "junction":
        raise ValueError("Heading calibration requires a junction")
    if early_press and task != "switch":
        raise ValueError("Only switch offers an earlier actuator schedule")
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
    if pickup_column:
        cmd.append("--pickup-column")
    env = {"MUJOCO_GL": os.getenv("MUJOCO_GL", "egl")}
    if variant is not None:
        cmd.extend(["--variant", str(variant)])
    if heading:
        cmd.append("--heading")
    if early_press:
        cmd.append("--early-press")
    if task in ("maze", "junction", "cue", *PANELS):
        cmd.extend(["--robot", robot])
        if "RCL_HB_PATH" in os.environ:
            env["RCL_HB_PATH"] = str(Path(os.environ["RCL_HB_PATH"]).resolve())
    return StdioServerParameters(command=str(LAUNCH), args=cmd, env=env)


async def operate(client, agent, task, text, *, execute=False, learned=False, out=None, route=False,
                  route_hold=False, menu=False, both=False, route_guide=None, transfer=None, reviewed=False,
                  sign_guide=None, memory=None, panel=None, after_pickups=None):
    from integrations.rua.switch import trials as lever
    from integrations.rua.tabletop import updates
    if after_pickups is not None:
        if transfer not in updates.ALL:
            raise ValueError("Pickup constraints require a second instruction")
        expect.pickup_tokens(after_pickups, "tool")
    if panel is not None and panel not in PANELS.get(task, ()):
        raise ValueError("Select a valid switch panel guide")
    if task in PANELS and (learned or both or menu):
        raise ValueError("Switch has its own panel guide")
    if memory and task != "cue":
        raise ValueError("Tag history requires the cue task")
    if sign_guide and task != "junction":
        raise ValueError("Sign guides require a changing junction")
    if (route or route_hold or route_guide) and task != "maze":
        raise ValueError("Route plans require the Maze base driver")
    if transfer and (not task.startswith("table-") or not menu or learned):
        raise ValueError("Transfers require a tabletop menu and a dedicated guide")
    if transfer in updates.ALL and (task != "table-shared" or text.count("\n") != 1 or
                                    not all(line.strip() for line in text.split("\n"))):
        raise ValueError("A continuation needs the shared table and two messages separated by a newline")
    if reviewed and not task.startswith("fetch-"):
        raise ValueError("The reviewed menu requires Fetch")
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

    if panel in paced.ALL:
        from .scan_client import operate_scan
        return await operate_scan(agent, text, execute, call, observe, log, panel)
    if transfer:
        from .transfer_client import operate_transfer
        return await operate_transfer(agent, task, text, execute, call, observe, log, transfer,
                                      after_pickups=after_pickups)
    if route or route_hold or route_guide or task in ("junction", "cue"):
        from .route_client import operate_route
        return await operate_route(agent, text, execute, learned, call, observe, log,
                                   hold=route_hold, guide=route_guide, junction=task in ("junction", "cue"),
                                   sign_guide=sign_guide, memory=(memory or "journal") if task == "cue" else None)
    scans = []
    if task in PANELS:
        feedback, limit, stop_repeat = lever.feedback, lever.LIMIT, True
    else:
        system, view, feedback, limit, stop_repeat = interface(task, learned, menu=menu, both=both, reviewed=reviewed)
    tree, png = await observe(0)
    turns, history = [], []
    for i in range(limit):
        if not tree["scene"]["remaining_ms"] or (stop_repeat and push.repeated(history)):
            break
        if task in PANELS and lever.stop(history):
            break
        catalog = await call("rcl_catalog")
        check_catalog(tree, catalog)
        extra = {}
        if task in PANELS:
            lights = guides.sample(png)
            extra["light_sample"] = lights
            guide = panel or ("channels" if task == "echo" else "remaining")
            system, user = lever.request(tree, text, history, guide, lights, scans)
        else:
            user = view(tree, catalog, text, history)
        reply = await asyncio.to_thread(agent, system, user, png)
        log("generation", system=system, user=user, generation=reply, **extra)
        raw = reply["raw"]
        source, rejection, binding = numbered.bind(tree, panel, raw, extra.get("light_sample"), scans)
        batch = dict(snapshot=tree["snapshot"], source=source, syntax=COMPACT)
        check = rejection or await call("rcl_check", **batch, preview=True)
        if task in PANELS:
            scans.append(dict(tree=tree, light_sample=lights, check=check))
        item = dict(generation=reply, check=check, **binding)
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
    p.add_argument("--variant", type=int, choices=(0, 1, 2, 3), help="Junction or cue 0–2, switch 0–1, echo 0–3")
    p.add_argument("--panel", choices=(*PANELS["switch"], *PANELS["echo"]),
                   help="Switch timer, charged scan or echo history guide")
    p.add_argument("--memory", choices=("current", "recent", "journal", "remember", "attend", "lit", "tagged"),
                   help="Show current tags, the previous scan, past scans or operator-selected notes")
    p.add_argument("--heading", action="store_true", help="Junction controller with heading calibration")
    p.add_argument("--sign-guide", choices=("visit", "tokens", "scoped", "advice", "combined"),
                   help="Choose how the junction client presents observed tags")
    p.add_argument("--model", type=Path, help="Local pinned Qwen3-VL-4B-Instruct directory")
    p.add_argument("--out", type=Path, help="New directory for PNG frames and exact protocol events")
    p.add_argument("--learned", action="store_true", help="Use the study's selected interface changes")
    p.add_argument("--route", action="store_true", help="Offer client-side route plans in Maze")
    p.add_argument("--route-hold", action="store_true", help="Offer explicit arrival and hold plans in Maze")
    p.add_argument("--route-guide", choices=("refresh", "focus"), help="Try a revised Maze interface")
    p.add_argument("--menu", action="store_true", help="Offer preflighted arm calls in Fetch and tabletop scenes")
    p.add_argument("--reviewed", action="store_true", help="Use the Fetch menu chosen on development failures")
    from integrations.rua.tabletop import updates
    from integrations.rua.tabletop.transfers import (
        COLUMNS,
        GUARDED,
        METHODS,
        REGISTERED,
        SCRIPTS,
    )
    p.add_argument("--transfer", choices=[m for m in (*METHODS, *SCRIPTS, *REGISTERED, *GUARDED)
                                          if m not in ("silent", *updates.CONTRASTS, *updates.PAIRED)],
                   help="Offer separate handling, transfers or a checked handling script on the tabletop")
    p.add_argument("--after-release", help="Deliver this second message only after the first verified transfer")
    p.add_argument("--after-pickups", help="Constrain the continuation with tool.expect_pickups(...)")
    p.add_argument("--calibrated", action="store_true", help="Use the device-specific Push candidate")
    p.add_argument("--two-hands", action="store_true", help="Let RUA select a hand on the calibrated Push policy")
    p.add_argument("--execute", action="store_true", help="Enable simulation steps. Default is one preflight.")
    args = p.parse_args()
    if args.variant is not None and args.task not in ("junction", "cue", *PANELS):
        p.error("--variant requires --task junction, cue, switch or echo")
    if args.variant == 3 and args.task != "echo":
        p.error("Only echo has four alternatives")
    if args.task == "switch" and args.variant == 2:
        p.error("Switch has variants 0 and 1 and its own --panel guide")
    if args.task in PANELS and args.learned:
        p.error("Use the dedicated --panel guide for this task")
    if args.panel and args.panel not in PANELS.get(args.task, ()):
        p.error("--panel must match the switch or echo task")
    if args.memory and args.task != "cue":
        p.error("--memory requires --task cue")
    if (args.heading or args.sign_guide) and args.task != "junction":
        p.error("--heading and --sign-guide require --task junction")
    if args.task in ("junction", "cue") and args.learned:
        p.error("Junction already has a travel guide")
    if args.reviewed:
        if not args.task.startswith("fetch-") or args.learned:
            p.error("--reviewed has its own Fetch guide")
        args.menu = True
    if args.transfer:
        if not args.task.startswith("table-") or args.learned:
            p.error("--transfer has its own tabletop guide")
        args.menu = True
    if args.transfer in updates.METHODS+updates.COUNTED+updates.EFFECTS+updates.PLACES:
        if (args.task != "table-shared" or not (args.after_release or "").strip() or
                "\n" in args.instruction or "\n" in args.after_release or not args.instruction.strip()):
            p.error("Use --task table-shared with an initial message and a single-line --after-release")
        args.instruction += "\n"+args.after_release
    elif args.after_release is not None:
        p.error("--after-release needs tail, resume, counted, effects, landmarks or delivery, optionally with _back")
    if args.after_pickups is not None:
        if args.after_release is None:
            p.error("--after-pickups requires --after-release")
        try:
            expect.pickup_tokens(args.after_pickups, "tool")
        except RCLError as exc:
            p.error(exc.detail["message"])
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
                            both=args.two_hands, references=args.transfer in REGISTERED, variant=args.variant,
                            pickup_column=args.transfer in COLUMNS, heading=args.heading,
                            early_press=args.panel in paced.FAST)
        with Inference(args.model) as agent:
            async with Client(server) as client:
                result = await operate(client, agent, args.task, args.instruction, execute=args.execute,
                                       learned=args.learned, out=args.out, route=args.route, route_hold=args.route_hold,
                                       menu=args.menu, both=args.two_hands, transfer=args.transfer,
                                       reviewed=args.reviewed, sign_guide=args.sign_guide, memory=args.memory,
                                       panel=args.panel, after_pickups=args.after_pickups)
    result["operator"] = checkpoint()
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    if args.out:
        (args.out/"summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n",
                                             encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
