"""Reconstruct every client decision, ordinary RCL batch, re-observation and stopping rule."""

import hashlib
import math
from contextlib import nullcontext

from rcl.adapter import Adapter
from rcl.conformance import check_tree
from rcl.session import Session

from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..report import require
from ..rsi import fingerprint
from . import routes, trials
from .calibration import strict


class Replay:
    def __init__(self, tree, result, host):
        self.tree, self.result, self.host = tree, result, host
        self.index = -1

    def __call__(self, name, args):
        if name == "check":
            self.index += 1
            local = Session()
            local._bind(self.tree)
            require(local.observe()["snapshot"] == args["snapshot"], "Stale route command")
            return local.check(**args)
        leg = self.result["legs"][self.index]
        if name == "observe":
            self.tree = leg["after"]
            check_tree(self.tree)
            if self.host:
                require(dict(self.host.observe(), snapshot=self.tree["snapshot"]) == self.tree,
                        "Route re-observation drift")
            return self.tree
        require(name == "run" and args["source"] == leg["source"], "Unknown dispatch")
        r = leg["receipt"]
        ack = leg["after"]
        now = self.tree["scene"]
        require(r["request_id"] == args["request_id"] and r["before"] == args["snapshot"] == self.tree["snapshot"]
                and r["after"] == ack["snapshot"] != r["before"] and
                r["status"] in ("succeeded", "failed", "interrupted") and
                0 < r["elapsed_ms"] <= leg["check"]["planned_ms"] and
                (ack["scene"]["tick"]-now["tick"])*20 == r["elapsed_ms"], "Invalid dispatch record")
        if self.host:
            snap = self.host.observe()["snapshot"]
            v = self.host.run(**dict(args, snapshot=snap))
            require(v["before"] == snap and v["after"] == self.host.observe()["snapshot"] and
                    dict(v, before=r["before"], after=r["after"]) == r, "Motion or status drift")
        return r


def audit(row, robot, seed, params, enabled, edits, color, *, env=None, pixels=False, frames=None):
    labels, palette, text = trials.registration(seed)
    system = routes.role(enabled, edits)
    require((row["robot"], row["seed"], row["routes"], row["color"], row["edits"], row["instruction"]) ==
            (robot, seed, enabled, color, list(edits), text), "Wrong route trial")
    require(row["operator"] == checkpoint() and row["system"] == fingerprint(system), "Changed model or guide")
    host, camera = None, nullcontext()
    if env is not None:
        from .camera import overhead
        from .maze import Driver, Recorder
        record = Recorder(env, robot, seed, frames)
        driver = Driver(record.u, robot, labels, record.apply, params)
        host = Adapter(driver)
        if pixels:
            camera = overhead(record.u)
    slots = trials.LIMIT
    history = []
    tree = row["turns"][0]["tree"]
    first = tree["scene"]
    check_tree(tree)
    require(first["remaining_ms"] == 20000 and first["tick"] == 0 and tree["robot"] == robot+"-maze-v0"
            and [first["objects"][k]["position_m"][:2] for k in labels] == [[3., 0.], [3., 6.], [6., 6.]],
            "Wrong initial conditions")
    if host:
        require(dict(host.observe(), snapshot=tree["snapshot"]) == tree, "Changed reset")
    with camera as photo:
        for i, t in enumerate(row["turns"]):
            require(tree == t["tree"] and slots > 0 and not repeated(history) and tree["scene"]["remaining_ms"] > 0,
                    "Session gap or extra turn")
            if photo:
                require(rgb_digest(photo(driver.points, palette, color=color)) == t["rgb"], "Image drift")
            user = routes.message(tree, text, history, slots, enabled, edits)
            if "refresh" in edits:
                require(t["role_sha256"] == fingerprint(routes.current_role(tree, enabled, edits)),
                        "Changed per-turn role")
            gen = t["generation"]
            require(0 < gen["output_tokens"] <= row["operator"]["budget"] and gen["input_tokens"] > 0 and
                    0 <= gen["seconds"] < math.inf and len(bytes.fromhex(t["rgb"])) == 32 and
                    hashlib.sha256(user.encode()).hexdigest() == t["user_sha256"], "Changed model input")
            replay = Replay(tree, t["result"], host)
            raw = gen["raw"]
            flow = routes.dispatch(raw, tree, slots, enabled, f"rua-{i}", allow_hold="deadline" in edits)
            result = routes.execute(flow, replay)
            require(result == t["result"], "Route expansion or preview mismatch")
            history.append(routes.feedback(raw, result))
            slots -= max(1, len(result["legs"]))
            tree = replay.tree
    require(tree == row["end"] and slots >= 0 and
            (not slots or not tree["scene"]["remaining_ms"] or repeated(history)), "Invalid final state")
    o = row["outcome"]
    done = o["terminated"] or o["truncated"]
    require(o["ticks"] == tree["scene"]["tick"] and 0 <= o["ticks"] <= 1000 and
            o["truncated"] == (o["ticks"] == 1000) and
            tree["scene"]["remaining_ms"] == (0 if done else 20000-o["ticks"]*20) and
            o["passed"] == ((o["episode_return"] >= 1200) if done else None) and
            len(o["hits"]) == o["reached"] <= 4 and o["hits"] == sorted(set(o["hits"])) and
            all(1 <= t <= o["ticks"] for t in o["hits"]) and len(bytes.fromhex(o["trace_sha256"])) == 32 and
            0 <= o["wall_ticks"] <= o["ticks"] and 0 <= o["held_ticks"] <= o["ticks"] and
            math.dist(tree["scene"]["body_origin_m"][:2], [6., 6.]) == o["final_m"], "Invalid Maze score")
    if host:
        require(host.last_fault is None and record.outcome() == o, "Route physics drift")


def calls(row):
    return [leg for t in row["turns"] for leg in t["result"]["legs"] if "receipt" in leg]


def first_id(row):
    for leg in calls(row):
        for r in leg["receipt"]["reports"]:
            if r["action"]["op"] == "go":
                return r["action"].get("ref")


def metrics(data):
    turns = [t for r in data for t in r["turns"]]
    obs = [r["outcome"] for r in data]
    return dict(episodes=len(data), strict=sum(strict(o) for o in obs), passed=sum(o["passed"] is True for o in obs),
                crossed=sum(o["reached"] == 4 for o in obs), wall_episodes=sum(o["wall_ticks"] > 0 for o in obs),
                falls=sum(o["terminated"] for o in obs), complete=sum(o["ticks"] == 1000 for o in obs),
                first_correct=sum(first_id(r) == trials.registration(r["seed"])[0][0] for r in data),
                mean_return=round(sum(o["episode_return"] for o in obs)/len(obs), 2),
                calls=len(turns), batches=sum(len(calls(r)) for r in data),
                plans=sum(t["result"].get("preview") is not None for t in turns),
                rejected=sum(t["result"]["status"] == "rejected" for t in turns),
                **{k: sum(t["generation"][k] for t in turns) for k in ("input_tokens", "output_tokens")})
