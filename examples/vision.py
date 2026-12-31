"""Use a local vision-language operator on current simulated humanoid observations over MCP."""

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from mcp import Client, StdioServerParameters
from PIL import Image

from integrations.rua.operator import MODEL, REVISION, Operator
from integrations.rua.retry import CODES, read_codes, route
from integrations.rua.vision import FINGER_GUIDES, messages
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

LAUNCH = Path(__file__).resolve().parents[1]/"scripts/rcl-mcp"


async def read_image(client, token):
    uri = "rcl://camera/"+token
    contents = (await client.read_resource(uri, cache_mode="bypass")).contents
    if len(contents) != 1 or contents[0].mime_type != "image/png":
        raise ValueError("Expected a single PNG for this observation")
    data = base64.b64decode(contents[0].blob, validate=True)
    with Image.open(io.BytesIO(data)) as source:
        if source.format != "PNG" or source.size != (480, 480):
            raise ValueError("Unexpected simulator camera format")
        image = source.convert("RGB")
    return image, data


async def operate(client, operator, instruction, *, execute=False, reference=None, log=None, frames=None,
                  compensate=False, checkpoint="local", batches=1, guide="plain", retry_examples=False,
                  retry_codes=None):
    if batches not in (1, 2) or batches > 1 and not execute:
        raise ValueError("A second batch requires execution")
    if retry_codes is not None and (retry_examples or guide != "targeting"):
        raise ValueError("Use a selected retry policy only with the targeting guide")
    codes = CODES if retry_examples else tuple(retry_codes or ())
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.touch(exist_ok=False)
    if frames:
        frames.mkdir(parents=True, exist_ok=False)

    def record(tool, args, result):
        if log:
            row = dict(tool=tool, args=args, result=result)
            if tool == "rcl_observe" and compensate:
                row["compensate"] = True
            if tool == "rcl_observe" and "left.hand.index" in result["scene"]["sites"]:
                row["fingertips"] = True
                if any("direction_names" in n["actions"].get("move", {}) for n in result["nodes"]):
                    row["finger_names"] = True
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, allow_nan=False, ensure_ascii=False)+"\n")

    async def call(tool, **params):
        response = await client.call_tool(tool, params)
        if response.is_error:
            raise RuntimeError(response.content)
        record(tool, params, response.structured_content)
        return response.structured_content

    async def capture(tree, name):
        rgb, png = await read_image(client, tree["snapshot"])
        digest = hashlib.sha256(rgb.tobytes()).hexdigest()
        record("camera", dict(snapshot=tree["snapshot"]), dict(frame=name, rgb_sha256=digest))
        if frames:
            with (frames/(name+".png")).open("xb") as f:
                f.write(png)
        return rgb, digest

    tree = await call("rcl_observe")
    check_tree(tree)
    if (batches > 1 or guide not in ("plain", *FINGER_GUIDES) or codes) and not tree["scene"]["objects"]:
        raise ValueError("Use one plain or finger generation for a gesture")
    if guide in FINGER_GUIDES and (tree["scene"]["objects"] or batches != 1 or codes):
        raise ValueError("Use finger guidance only for a single Stand batch")
    if retry_examples and guide == "examples":
        raise ValueError("Examples are already in the first request")
    image, digest = await capture(tree, "before")
    turns, previous = [], None
    for batch in range(1, batches+1):
        menu = await call("rcl_catalog")
        check_catalog(tree, menu)
        attempts = []
        for mode in ((guide, "examples") if codes else (guide,)):
            chat = messages(tree, menu, instruction, image, previous, mode)
            response = await asyncio.to_thread(operator.generate, chat)
            record("generate", dict(instruction=instruction, model=checkpoint, guide=mode,
                                    retry_codes=codes), asdict(response))
            request = dict(snapshot=tree["snapshot"], syntax=COMPACT, source=response.raw)
            check = await call("rcl_check", **request, preview=True)
            attempts.append(dict(guide=mode, source=response.raw, input_tokens=response.input_tokens,
                                 output_tokens=response.output_tokens, check=check))
            if not route(check, codes):
                break
        result = dict(status=check["status"], robot=tree["robot"], rgb_sha256=digest, source=response.raw,
                      input_tokens=sum(a["input_tokens"] for a in attempts),
                      output_tokens=sum(a["output_tokens"] for a in attempts), check=check, dispatched=False)
        if len(attempts) > 1:
            result["attempts"] = attempts
        turns.append(result)
        if check["status"] != "valid":
            break
        if reference is not None:
            comparison = await call("rcl_compare", **request, reference=reference)
            result["comparison"] = comparison
            if comparison["status"] != "match":
                result["status"] = comparison["status"]
                break
        if not execute:
            break
        receipt = await call("rcl_run", request_id=f"vision-{batch}", **request)
        tree = await call("rcl_observe")
        check_tree(tree)
        if tree["snapshot"] != receipt["after"]:
            raise RuntimeError("Unexpected state after execution")
        more = batch < batches and tree["scene"]["remaining_ms"] and receipt["status"] == "succeeded"
        image, digest = await capture(tree, "between" if more else "after")
        result.update(status=receipt["status"], receipt=receipt, after_rgb_sha256=digest,
                      dispatched=receipt["status"] != "rejected")
        if not more:
            break
        previous = dict(source=response.raw, status=receipt["status"], elapsed_ms=receipt["elapsed_ms"],
                        errors=[dict(target=r["action"]["target"], error=r["error"], unit=r["unit"])
                                for r in receipt["reports"]])
    return turns[0] if batches == 1 else dict(status=turns[-1]["status"], turns=turns)


def params(robot, task, seed, compensate=False, *, fingertips=False, finger_names=False):
    args = ["--camera", "--robot", robot, "--task", task, "--seed", str(seed)]
    if compensate:
        args.append("--compensate")
    if fingertips:
        args.append("--fingertips")
    if finger_names:
        if not fingertips:
            raise ValueError("Named directions require fingertips")
        args.append("--finger-names")
    env = {"MUJOCO_GL": os.getenv("MUJOCO_GL", "egl")}
    if "RCL_HB_PATH" in os.environ:
        env["RCL_HB_PATH"] = str(Path(os.environ["RCL_HB_PATH"]).resolve())
    return StdioServerParameters(command=str(LAUNCH), args=args, env=env)


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("instruction")
    p.add_argument("--task", choices=["stand", "reach", "push"], default="stand")
    p.add_argument("--robot", choices=["h1", "h1hand", "g1"], default="h1hand")
    p.add_argument("--seed", type=int, default=805)
    p.add_argument("--compensate", action="store_true")
    p.add_argument("--fingertips", action="store_true", help="Enable H1Hand Stand index-pad motion")
    p.add_argument("--device", choices=("cuda", "cpu"), default="cuda", help="Inference device")
    p.add_argument("--guide", choices=["plain", "targeting", "examples", *FINGER_GUIDES], default="plain",
                   help="Use index, axes or anatomy with --fingertips. Targeting and examples are for Reach/Push.")
    retry = p.add_mutually_exclusive_group()
    retry.add_argument("--retry-examples", action="store_true",
                       help="After a syntax or naming error, ask once more with checked examples before any motion.")
    retry.add_argument("--retry-policy", type=Path,
                       help="Use the selected rejection codes in a fitted JSON file with --guide targeting.")
    p.add_argument("--model", type=Path, help="Local Qwen3-VL checkpoint. Otherwise use the pinned upstream model.")
    p.add_argument("--reference", type=Path, help="Require an exact planning match to this compact RCL file")
    p.add_argument("--execute", action="store_true", help="Execute in MuJoCo. Default is preflight only.")
    p.add_argument("--batches", type=int, choices=(1, 2), default=1,
                   help="Allow up to two batches on Reach/Push. Check the same reference on each batch.")
    p.add_argument("--frames", type=Path, help="New directory for each observation's PNG")
    p.add_argument("--log", type=Path, help="New JSONL file with instruction, output and protocol events")
    args = p.parse_args()
    if args.robot == "g1" and args.task != "stand":
        p.error("G1 supports only Stand")
    if args.batches > 1 and (not args.execute or args.task == "stand"):
        p.error("Two batches require --execute and --task reach or push")
    if args.fingertips and (args.robot != "h1hand" or args.task != "stand" or args.compensate):
        p.error("Fingertips require H1Hand Stand without --compensate")
    if args.guide in FINGER_GUIDES and not args.fingertips:
        p.error("Finger guidance requires --fingertips")
    if (args.guide not in ("plain", *FINGER_GUIDES) or args.retry_examples) and args.task == "stand":
        p.error("Other guides require --task reach or push")
    if args.retry_examples and args.guide == "examples":
        p.error("Choose either --guide examples or --retry-examples")
    if args.retry_policy and args.guide != "targeting":
        p.error("A fitted retry policy requires --guide targeting")
    try:
        codes = read_codes(args.retry_policy) if args.retry_policy else None
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    if not args.instruction.strip() or not 0 <= args.seed < 2**32:
        p.error("Provide an instruction and a seed in 0..4294967295")
    if any(path and path.exists() for path in (args.log, args.frames)):
        p.error("Choose a fresh output path")
    reference = args.reference.read_bytes().decode() if args.reference else None
    operator = Operator(args.model, device=args.device)
    checkpoint = "local" if args.model else MODEL+"@"+REVISION
    rpc = params(args.robot, args.task, args.seed, args.compensate, fingertips=args.fingertips,
                 finger_names=args.guide in ("axes", "anatomy"))
    async with Client(rpc) as client:
        result = await operate(client, operator, args.instruction, execute=args.execute, reference=reference,
                               log=args.log, frames=args.frames, compensate=args.compensate, checkpoint=checkpoint,
                               batches=args.batches, guide=args.guide, retry_examples=args.retry_examples,
                               retry_codes=codes)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return {"rejected": 2, "failed": 3, "interrupted": 4, "different": 5}.get(result["status"], 0)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
