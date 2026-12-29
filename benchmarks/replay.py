"""Replay the exact RCL text of one archived episode, with optional ROS 2 output."""

import argparse
import gzip
import json
from contextlib import nullcontext
from pathlib import Path

import numpy as np

from rcl.sim import Humanoid

from .agent import config
from .render import case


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


def replay(record, bag=None):
    s = record["stats"]
    with Humanoid(s["task"], record["robot"], s["seed"], **config(s["task"], record["variant"])) as sim:
        with (Rosbag(bag, sim) if bag else nullcontext()) as sink:
            if sink:
                sim.on_tick = sink.tick
            for batch in record["batches"]:
                source, archived = batch["source"], batch["result"]
                if sink:
                    sink.text("source", source, sim)
                reply = sim.run(archived["request_id"], sim.observe()["snapshot"], source)
                if sink:
                    sink.text("receipt", json.dumps(reply, allow_nan=False), sim)
                # Snapshot tokens are intentionally unique to the new session.
                for field in ("status", "elapsed_ms", "reports", "error", "episode"):
                    if reply.get(field) != archived.get(field):
                        raise ValueError(f"Replay diverged at {archived['request_id']} / {field}")
    if bag:
        print(json.dumps(verify_bag(bag, record), indent=2))
    return s


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episode", type=case, help="robot/task/variant/seed")
    parser.add_argument("--from-dir", type=Path, default=Path("results/holdout"))
    parser.add_argument("--bag", type=Path, help="New directory for a verified rosbag2 recording")
    args = parser.parse_args()
    print(json.dumps(replay(lookup(args.from_dir, args.episode), args.bag), indent=2))
