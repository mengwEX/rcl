"""Join pinned public LeRobot v3.0 EE tables to corresponding RGB preview streams."""

import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import NamedTemporaryFile

import av
import cv2
import numpy as np
import pyarrow.parquet as pq
import requests

from .features import (
    FIELDS,
    HORIZON,
    IMAGE_WH,
    SIDES,
    TICK_MS,
    difference,
    image_features,
    proprioception,
    text_features,
)

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "data_manifest.json"
DATA = json.loads(MANIFEST.read_text(encoding="utf-8"))
INPUT = "data/RoboDojo_ee_lerobot_v30_video"
DEMOS = 100
CACHE_VERSION = "rgb96-ee8-v1"


def split(episode):
    number = episode % DEMOS
    return "train" if number < 80 else "validation" if number < 90 else "test"


def video_path(index):
    task, demo = divmod(index, DEMOS)
    return f"data/RoboDojo/{DATA['tasks'][task]}/arx_x5/preview_video/episode_{demo:07d}_cam_head.mp4"


def checksum(file):
    h = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def obtain(raw, path, digest, download):
    target = raw / path
    if not target.exists() and download:
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/datasets/{DATA['repo']}/resolve/{DATA['revision']}/{path}"
        for attempt in range(5):
            tmp = None
            try:
                with requests.get(url, stream=True, timeout=(15, 90)) as response:
                    response.raise_for_status()
                    with NamedTemporaryFile(dir=target.parent, delete=False) as out:
                        tmp = Path(out.name)
                        for chunk in response.iter_content(1 << 18):
                            out.write(chunk)
                if checksum(tmp) != digest:
                    raise ValueError(f"Checksum mismatch for download {path}")
                os.replace(tmp, target)
                return target
            except (requests.RequestException, ValueError):
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)
            finally:
                if tmp:
                    tmp.unlink(missing_ok=True)
    if not target.is_file() or checksum(target) != digest:
        raise ValueError(f"Missing or mismatched file {target}. Move a bad copy aside and use --download.")
    return target


def load_tables(raw, download):
    for path, digest in DATA["tables"].items():
        obtain(raw, path, digest, download)
    meta = raw / INPUT / "meta"
    info = json.loads((meta / "info.json").read_text(encoding="utf-8"))
    fields = [s[0]+"_"+f for s in SIDES for f in FIELDS]
    if (info["codebase_version"] != "v3.0" or info["fps"] * TICK_MS != 1000 or
            any(info["features"][key]["names"] != [fields] for key in ("observation.state", "action"))):
        raise ValueError("Unexpected public table layout")
    labels = pq.read_table(meta / "tasks.parquet").to_pylist()
    text = {r["task_index"]: r["__index_level_0__"] for r in labels}
    rows = [raw / p for p in DATA["tables"] if "/data/chunk-" in p]
    table = pq.read_table(rows, columns=["index", "episode_index", "frame_index",
                                         "task_index", "observation.state", "action"])

    def array(key):
        return table[key].to_numpy()

    episodes = array("episode_index")
    edges = np.concatenate(([0], np.flatnonzero(np.diff(episodes)) + 1, [len(episodes)]))
    if (len(edges) != info["total_episodes"]+1 or len(text) != len(DATA["tasks"]) or
            len(episodes) != info["total_frames"] or
            not np.array_equal(episodes[edges[:-1]], np.arange(len(DATA["videos"]))) or
            not np.array_equal(episodes // DEMOS, array("task_index")) or
            not np.array_equal(array("index"), np.arange(len(episodes))) or
            not np.array_equal(array("frame_index"), np.arange(len(episodes)) - edges[episodes])):
        raise ValueError("Discontinuous frame IDs or inconsistent demonstration order")

    def matrix(key):
        x = table[key].combine_chunks().values.to_numpy().reshape(-1, len(SIDES), len(FIELDS))
        if not np.isfinite(x).all() or np.max(abs(np.linalg.norm(x[..., 3:7], axis=-1)-1)) > 1e-4:
            raise ValueError(f"Invalid poses in {key}")
        return x

    return edges, matrix("observation.state"), matrix("action"), text


def video_frames(path, total):
    # These are H.264 video streams, not XPolicyLab image-bit buffers.
    frames = np.empty((total // HORIZON, *IMAGE_WH[::-1], 3), np.uint8)
    count = 0
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.thread_count = 1
        if stream.average_rate * TICK_MS != 1000 or stream.frames != total:
            raise ValueError(f"Frame-count or rate mismatch in {path}")
        for i, frame in enumerate(video.decode(stream)):
            if abs(float(frame.pts * stream.time_base) - i*TICK_MS/1000) > 0.001:
                raise ValueError(f"Unexpected timestamp in {path} frame {i}")
            if i % HORIZON == 0 and i // HORIZON < len(frames):
                frames[i // HORIZON] = image_features(frame.to_ndarray(format="rgb24"))
            count += 1
    if count != total:
        raise ValueError(f"Incomplete video {path}")
    return frames


def make_cache(raw, output, limit, jobs, download, skip_missing=False):
    cv2.setNumThreads(1)
    edges, states, actions, texts = load_tables(raw, download)
    output.mkdir(parents=True, exist_ok=True)
    key = CACHE_VERSION + "-" + checksum(MANIFEST)[:12]
    episodes = [i for i in range(len(edges)-1) if i % DEMOS < limit]
    if skip_missing:
        episodes = [i for i in episodes if (raw / video_path(i)).is_file()]

    def prepare(index):
        dst = output / f"{index:04d}.npz"
        if dst.exists():
            with np.load(dst, allow_pickle=False) as cache:
                if str(cache["key"]) == key and int(cache["episode"]) == index:
                    return
            raise ValueError(f"Stale cache {dst}. Use another output folder.")
        video = obtain(raw, video_path(index), DATA["videos"][index], download)
        section = slice(*edges[index:index+2])
        x, a = states[section], actions[section]
        t = np.arange(0, len(a) - HORIZON + 1, HORIZON)
        now = x[t]
        target = a[t[:, None] + np.arange(HORIZON)]
        record = dict(key=key, episode=index, text=texts[index//DEMOS],
                      language=text_features(texts[index//DEMOS]), start=now, target=target,
                      previous=x[np.maximum(t-1, 0)], state=proprioception(x, t),
                      delta=difference(target, now[:, None]), rgb=video_frames(video, len(x)))
        tmp = dst.with_suffix(f".{os.getpid()}.tmp")
        try:
            with tmp.open("wb") as handle:
                np.savez(handle, **record)
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)

    with ThreadPoolExecutor(jobs) as pool:
        futures = [pool.submit(prepare, i) for i in episodes]
        try:
            for completed, future in enumerate(as_completed(futures), start=1):
                future.result()
                if completed % 100 == 0:
                    print(f"Prepared {completed}/{len(episodes)} episodes", flush=True)
        except Exception:
            for future in futures:
                future.cancel()
            raise
    summary = {"version": key, "episodes": len(episodes), "tasks": DATA["tasks"],
               "revision": DATA["revision"], "windows": {}, "frames": {}}
    for name in ("train", "validation", "test"):
        lengths = [int(edges[i+1]-edges[i]) for i in episodes if split(i) == name]
        summary["windows"][name] = sum(n // HORIZON for n in lengths)
        summary["frames"][name] = sum(lengths)
    (output / "index.json").write_text(json.dumps(summary, indent=2)+"\n")
    print(summary["episodes"], summary["windows"], flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--raw", type=Path, required=True, help="Folder containing data/RoboDojo*")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--per-task", type=int, default=DEMOS)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--download", action="store_true", help="Fetch only missing public files")
    args = p.parse_args()
    if not 1 <= args.per_task <= DEMOS or args.workers < 1:
        p.error("Choose 1–100 demos per task and at least one worker")
    make_cache(args.raw, args.out, args.per_task, args.workers, args.download)


if __name__ == "__main__":
    main()
