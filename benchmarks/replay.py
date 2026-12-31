"""Replay the exact RCL text of one archived episode, with optional ROS 2 output."""

import argparse
import gzip
import json
from contextlib import ExitStack
from pathlib import Path

import numpy as np

from rcl.sim import Humanoid

from .agent import case, config


def lookup(folder, selection):
    with gzip.open(folder / "episodes.jsonl.gz", "rt", encoding="utf-8") as src:
        for line in src:
            row = json.loads(line)
            key = row["robot"], row["stats"]["task"], row["variant"], row["stats"]["seed"]
            if key == selection:
                return row
    raise ValueError(f"No such episode: {selection}")


class Rosbag:
    """Time-aligned telemetry only. Never connects to a ROS graph."""

    def __init__(self, folder, sim):
        from rosbags.rosbag2 import Writer
        from rosbags.typesys import Stores, get_typestore

        self.writer = Writer(folder, version=9)
        self.store = get_typestore(Stores.ROS2_JAZZY)
        self.types = self.store.types
        self.connections = {}
        model = sim.u.model
        # Robot hinge joints only. Pelvis and free objects have separate messages.
        ids = [i for i in range(model.njnt) if model.jnt_qposadr[i] >= 7
               and model.jnt_qposadr[i] < sim.u.robot.dof]
        self.names = [model.joint(i).name for i in ids]
        self.pos_ids, self.vel_ids = model.jnt_qposadr[ids], model.jnt_dofadr[ids]

    def __enter__(self):
        self.writer.open()
        return self

    def __exit__(self, *args):
        self.writer.close()

    def emit(self, topic, msg, ticks):
        if topic not in self.connections:
            self.connections[topic] = self.writer.add_connection(
                "/rcl_sim/" + topic, msg.__msgtype__, typestore=self.store)
        data = self.store.serialize_cdr(msg, msg.__msgtype__)
        self.writer.write(self.connections[topic], ticks * 20_000_000, data)

    def text(self, topic, text, sim):
        self.emit(topic, self.types["std_msgs/msg/String"](text), sim.episode.ticks)

    def tick(self, sim, _plans):
        t = self.types
        u, ep = sim.u, sim.episode
        tick = ep.ticks
        stamp = t["builtin_interfaces/msg/Time"](*divmod(tick * 20_000_000, 10**9))
        header = t["std_msgs/msg/Header"](stamp, "world")
        point = t["geometry_msgs/msg/Point"]
        self.emit("joint_states", t["sensor_msgs/msg/JointState"](
            header, self.names, u.data.qpos[self.pos_ids], u.data.qvel[self.vel_ids],
            np.empty(0, dtype=np.float64)), tick)
        w, x, y, z = u.data.qpos[3:7]
        quat = t["geometry_msgs/msg/Quaternion"](x, y, z, w)
        pose = t["geometry_msgs/msg/Pose"](point(*u.data.qpos[:3]), quat)
        self.emit("pelvis", t["geometry_msgs/msg/PoseStamped"](header, pose), tick)
        for name, pos in (("left_hand", u.robot.left_hand_position()),
                          ("right_hand", u.robot.right_hand_position()),
                          ("box", ep.box), ("goal", ep.goal)):
            if pos is not None:
                self.emit(name, t["geometry_msgs/msg/PointStamped"](header, point(*pos)), tick)


def verify_bag(path, record):
    from collections import Counter

    from rosbags.rosbag2 import Reader
    from rosbags.typesys import Stores, get_typestore

    store = get_typestore(Stores.ROS2_JAZZY)
    counts = Counter()
    with Reader(path) as reader:
        for connection, ns, payload in reader.messages():
            msg = store.deserialize_cdr(payload, connection.msgtype)
            key = connection.topic.split("/")[-1]
            if key == "source":
                if msg.data != record["batches"][counts[key]]["source"]:
                    raise ValueError("Archived source mismatch")
            elif key == "receipt":
                if json.loads(msg.data)["status"] != record["batches"][counts[key]]["result"]["status"]:
                    raise ValueError("Receipt mismatch")
            else:
                stamp = msg.header.stamp
                if ns != stamp.sec * 10**9 + stamp.nanosec or ns != (counts[key]+1)*20_000_000:
                    raise ValueError(f"Invalid timestamp on {key}")
                if key == "joint_states" and len(msg.name) != len(msg.position):
                    raise ValueError("Invalid JointState length")
            counts[key] += 1
    ticks = record["stats"]["ticks"]
    expected = dict.fromkeys(["joint_states", "pelvis", "left_hand", "right_hand"], ticks)
    if record["stats"]["task"] != "stand":
        expected["goal"] = ticks
    if record["stats"]["task"] == "push":
        expected["box"] = ticks
    expected.update(source=len(record["batches"]), receipt=len(record["batches"]))
    if counts != expected:
        raise ValueError(f"Unexpected message counts: {counts}")
    return dict(counts)


def from_mcp(path):
    """Read one human or visual operator log. Preserve unsuccessful motions."""
    with path.open(encoding="utf-8") as src:
        rows = [json.loads(line) for line in src]
    if not rows or rows[0]["tool"] != "rcl_observe":
        raise ValueError("Expected a fresh operator log beginning with rcl_observe")
    first = rows[0]["result"]
    if first["scene"]["tick"]:
        raise ValueError("Replay requires the original reset")
    batches = []
    generated = any(row["tool"] == "generate" for row in rows)
    pending = None
    snapshot = first["snapshot"]
    for row in rows:
        if row["tool"] == "generate":
            pending = row["result"]["raw"]
        if row["tool"] != "rcl_run":
            continue
        args, reply = row["args"], row["result"]
        if generated and pending != args["source"]:
            raise ValueError("The executed source differs from the last model output")
        pending = None
        if not (args["snapshot"] == reply["before"] == snapshot and
                args["request_id"] == reply["request_id"]):
            raise ValueError("MCP log contains a session gap")
        batches.append(dict(source=args["source"], syntax=args.get("syntax", "rcl"), result=reply))
        snapshot = reply["after"]
    if not batches:
        raise ValueError("No rcl_run in log")
    return dict(robot=first["robot"].split("-")[0], variant="manual", profile=first["profile"], generated=generated,
                initial=first["scene"], batches=batches, stats=batches[-1]["result"]["episode"],
                compensate=rows[0].get("compensate", False), fingertips=rows[0].get("fingertips", False),
                finger_names=rows[0].get("finger_names", False))


def compare(sim, record, sink=None):
    """Verify every accepted batch, including any failure and interruption."""
    if sim.scene() != record["initial"]:
        raise ValueError("Initial scene differs from the recording")
    for batch in record["batches"]:
        source, archived = batch["source"], batch["result"]
        if sink:
            sink.text("source", source, sim)
        reply = sim.run(archived["request_id"], sim.observe()["snapshot"], source,
                        syntax=batch.get("syntax", "rcl"))
        if sink:
            sink.text("receipt", json.dumps(reply, allow_nan=False), sim)
        # Snapshot tokens are intentionally unique to the new session.
        for field in ("status", "elapsed_ms", "reports", "error", "episode"):
            if reply.get(field) != archived.get(field):
                raise ValueError(f"Replay diverged at {archived['request_id']} / {field}")
    if sim.episode.summary() != record["stats"]:
        raise ValueError("Final score differs from the recording")


def replay(record, bag=None, video=None):
    s = record["stats"]
    variant = record["variant"]
    options = (dict(profile=record["profile"], compensate=record["compensate"],
                    fingertips=record.get("fingertips", False), finger_names=record.get("finger_names", False))
               if variant == "manual" else config(s["task"], variant))
    if video:
        from .render import FPS, Recorder, video_writer

    with Humanoid(s["task"], record["robot"], s["seed"], **options) as sim:
        with ExitStack() as stack:
            sink = stack.enter_context(Rosbag(bag, sim)) if bag else None
            if video:
                output = video_writer(video)
                stack.callback(output.close)
                recorder = Recorder(sim, "rua via mcp" if record.get("generated") else variant, output, 20)
                stack.callback(recorder.close)

            def on_tick(robot, plans):
                if sink:
                    sink.tick(robot, plans)
                if video:
                    recorder(robot, plans)

            sim.on_tick = on_tick if bag or video else None
            compare(sim, record, sink)
            if video and recorder.last:
                for _ in range(FPS // 2):
                    output.send(recorder.last.tobytes())
    if bag:
        print(json.dumps(verify_bag(bag, record), indent=2))
    return s


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("episode", nargs="?", type=case, help="robot/task/variant/seed")
    choice.add_argument("--manual", type=Path, help="Replay an MCP operator JSONL log")
    parser.add_argument("--video", type=Path, help="Render to an MP4 file using EGL")
    parser.add_argument("--from-dir", type=Path, default=Path("results/holdout"))
    parser.add_argument("--bag", type=Path, help="New directory for a verified rosbag2 recording")
    args = parser.parse_args()
    recording = from_mcp(args.manual) if args.manual else lookup(args.from_dir, args.episode)
    print(json.dumps(replay(recording, args.bag, args.video), indent=2))
