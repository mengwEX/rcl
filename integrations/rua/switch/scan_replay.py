"""Replay recorded development decisions through the switch MCP server, including intermediate reads."""

import argparse
import asyncio
import hashlib
import tempfile

from ..contact.evidence import ROOT
from ..contact.inference import rgb_digest
from ..contact.mcp_traces import normalize
from ..report import read, require
from ..rsi import fingerprint
from . import paced, panel, signature_study, study


async def replay(row):
    from mcp import Client

    from examples.contact import operate, parameters

    method, seed, branch, robot = (row[k] for k in ("method", "seed", "branch", "robot"))
    seeds = signature_study.DEV if method in paced.RULES else panel.DEV
    require(seed in seeds and method in paced.ALL and robot == study.DEV_ROBOT,
            "Expected a live H1Hand development record")
    paced.audit(row, robot, study.settings(ROOT), method, "live", seed, branch)
    expected = iter(row["turns"])

    def agent(role, user, png):
        t = next(expected, None)
        require(t is not None and fingerprint(role) == t["role"] and rgb_digest(png) == t["rgb"]
                and hashlib.sha256(user.encode()).hexdigest() == t["user_sha256"], "Different operator input")
        return t["generation"]

    with tempfile.TemporaryDirectory() as folder:
        server = parameters("switch", robot, seed, folder, variant=branch, early_press=method in paced.FAST)
        async with Client(server) as client:
            result = await operate(client, agent, "switch", row["instruction"], execute=True, panel=method)
    require(next(expected, None) is None and normalize(result["turns"]) == normalize(row["turns"])
            and result["final_scene"] == row["end"]["scene"], "MCP observation or receipt drift")
    return sum(len(t["samples"]) for t in result["turns"])


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--signatures", action="store_true", help="Replay balanced channel order instructions")
    p.add_argument("--seed", type=int)
    p.add_argument("--method", choices=paced.ALL)
    p.add_argument("--branch", type=int, choices=panel.CHOICES)
    args = p.parse_args()
    cohort, methods, name = ((signature_study.DEV, paced.RULES, "signatures") if args.signatures else
                             (panel.DEV, paced.METHODS, "paced"))
    if (args.seed is not None and args.seed not in cohort) or (args.method and args.method not in methods):
        p.error("Choose a seed and method from the same study. Use --signatures for rule_list and rule_fields.")
    seeds = [cohort[0], cohort[2]]
    if args.signatures:
        examples = {}
        for seed in cohort:
            examples.setdefault(paced.directions(seed), seed)
        seeds = list(examples.values())
    if args.seed is not None:
        seeds = [args.seed]
    methods = [args.method] if args.method else methods
    branches = [args.branch] if args.branch is not None else panel.CHOICES
    wanted = {(m, s, b) for m in methods for s in seeds for b in branches}
    n, scans = len(wanted), 0
    for entry in read(ROOT/f"{name}-development.jsonl.gz"):
        for row in entry["rows"]:
            key = row["method"], row["seed"], row["branch"]
            if key in wanted:
                scans += await replay(row)
                wanted.remove(key)
                print(*key, "verified", flush=True)
    require(not wanted, "Incomplete development records")
    print(n, "MCP replays and", scans, "registered images matched. No new model trials.")


if __name__ == "__main__":
    asyncio.run(main())
