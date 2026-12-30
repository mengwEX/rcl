"""Compare fixed policies offline on complete demonstration episodes. No evaluator access."""

import argparse
import csv
import gzip
import io
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file

from .policy.RCL.features import HORIZON, apply_delta, difference
from .policy.RCL.motion import (
    BUDGET,
    align,
    blend,
    compress,
    errors,
    execute_plan,
    source_for,
    trajectory,
)
from .policy.RCL.network import Policy
from .policy.RCL.prepare import CACHE_VERSION, DATA, DEMOS, MANIFEST, checksum, split

UNITS = np.array([1000, 180/math.pi, 100])
METRICS = ("mm", "deg", "pp")


def load(root, dense, device):
    cfg = json.loads((root / "config.json").read_text())
    if (cfg["smoke"] or cfg["architecture"] != ("dense-ablation" if dense else "dyadic")
            or cfg["horizon"] != HORIZON or cfg["data_version"] != CACHE_VERSION
            or cfg["manifest_sha256"] != checksum(MANIFEST)
            or checksum(root / "weights.safetensors") != cfg["weights_sha256"]):
        raise ValueError(f"Unrecognized checkpoint {root}")
    model = Policy(dense)
    model.load_state_dict(load_file(str(root / "weights.safetensors")), strict=True)
    return model.eval().to(device), cfg


def rows(path, data):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=data[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def metrics(err):
    return {k: round(float(v), 6) for k, v in zip(METRICS, err.reshape(-1, 3).mean(axis=0))}


def group_summary(method, err, motion):
    flat = err.reshape(-1, 3)
    result = dict(method=method, windows=len(err), **metrics(flat))
    for name, part in (("moving", err[motion]), ("final", err[:, -1])):
        result.update({name+"_"+k: v for k, v in metrics(part).items()})
    result.update({"p95_"+k: round(float(v), 6) for k, v in
                   zip(METRICS, np.percentile(flat, 95, axis=0))})
    return result


def cache_batch(folder, indices):
    columns = defaultdict(list)
    lengths = []
    for i in indices:
        with np.load(folder / f"{i:04d}.npz", allow_pickle=False) as episode:
            if (str(episode["key"]) != CACHE_VERSION+"-"+checksum(MANIFEST)[:12] or
                    int(episode["episode"]) != i):
                raise ValueError(f"Unexpected episode {i}")
            n = len(episode["start"])
            lengths.append(n)
            for key in ("rgb", "state", "start", "previous", "target"):
                columns[key].append(episode[key])
            columns["language"].append(np.repeat(episode["language"][None], n, axis=0))
    return {k: np.concatenate(group) for k, group in columns.items()}, np.cumsum([0]+lengths)


@torch.inference_mode()
def forecast(data, model, dense, device):
    # No target, frame number, task index or seed reaches the model.
    rgb, state, language = [torch.as_tensor(data[k], device=device) for k in ("rgb", "state", "language")]
    now = align(data["start"])
    change = difference(now, align(data["previous"]))
    t = np.arange(1, HORIZON+1)[None, :, None, None]
    pred = {
        "hold": np.repeat(now[:, None], HORIZON, axis=1),
        "velocity": apply_delta(now[:, None], change[:, None] * t),
    }
    for name, policy, image, words in [
        ("dense_head", dense, rgb, language),
        ("no_rgb", model, torch.full_like(rgb, 127), language),
        ("no_text", model, rgb, torch.zeros_like(language)),
        ("prediction", model, rgb, language),
    ]:
        delta = policy(image, state, words)[0].cpu().numpy()
        pred[name] = trajectory(now, delta)[:, 1:]
    return pred


def programs(start, target, *, measure_bytes):
    paths = np.concatenate([start[:, None], target], axis=1)
    knots = compress(paths)
    stream, sizes, sources = [], [], []
    for path, indices in zip(paths, knots):
        source, actions = execute_plan(path, indices)
        stream.append(actions)
        sources.append(source)
        if measure_bytes:
            sizes.append((len(source.encode()), len(source_for(path, range(1, HORIZON+1)).encode())))
    actual = np.array(stream, np.float64)
    straight = blend(paths[:, :1], paths[:, -1:], np.arange(1, HORIZON+1)[None, :, None, None]/HORIZON)
    return actual, straight, sources, np.asarray(list(map(len, knots))), np.asarray(sizes)


def evaluate(args):
    torch.set_num_threads(3)
    device = torch.device(args.device)
    model, cfg = load(args.model, False, device)
    dense, ref = load(args.baseline, True, device)
    for k in ("manifest_sha256", "seed", "training_windows", "validation_windows", "parameters",
              "epochs", "batch", "max_lr"):
        if cfg[k] != ref[k]:
            raise ValueError(f"Unpaired configurations differ in {k}")
    folder = args.out
    folder.mkdir(parents=True, exist_ok=False)
    log = dict(split=args.split, weights=cfg["weights_sha256"], dense_weights=ref["weights_sha256"],
               best_epoch=cfg["best_epoch"], dense_epoch=ref["best_epoch"],
               manifest=cfg["manifest_sha256"], revision=cfg["revision"])
    print(json.dumps(log), flush=True)
    episodes = [i for i in range(len(DATA["videos"])) if split(i) == args.split]
    first, total, masks = defaultdict(list), defaultdict(list), []
    per_ep, by_task, compact, singles = [], [], [], []
    bytes_used, counts, approximations = [], [], defaultdict(list)
    for j in range(0, len(episodes), 10):
        indices = episodes[j:j+10]
        data, bounds = cache_batch(args.data, indices)
        start = align(data["start"])
        pred = forecast(data, model, dense, device)
        target = data["target"].astype(np.float64)
        adaptive, line, sources, groups, sizes = programs(start, pred["prediction"], measure_bytes=True)
        pred.update(one_segment=line, rcl=adaptive)
        for name in ("one_segment", "rcl"):
            approximations[name].append(errors(pred[name], pred["prediction"])*UNITS)
        if np.max(errors(adaptive, pred["prediction"])/BUDGET) > 1.00001:
            raise ValueError(f"Compression contract failed at group {j}")
        counts.append(groups)
        bytes_used.append(sizes)
        # Keep all time samples of a moving arm if its demonstrated displacement
        # exceeds 10 mm at any point in the chunk. The selector is for metrics only.
        moving = errors(target, start[:, None])[..., 0].max(axis=1) > 0.01
        masks.append(np.repeat(moving[:, None, :], HORIZON, axis=1))
        task = DATA["tasks"][indices[0]//DEMOS]
        for method, x in pred.items():
            err = errors(x, target)*UNITS
            total[method].append(err)
            first[method].append(err[bounds[:-1]])
            by_task.append(dict(task=task, method=method, windows=len(err), **metrics(err)))
            for i, lo, hi in zip(indices, bounds, bounds[1:]):
                per_ep.append(dict(task=task, episode=i, method=method,
                                   windows=hi-lo, **metrics(err[lo:hi])))
        for i, lo, hi in zip(indices, bounds, bounds[1:]):
            mid = lo+(hi-lo)//2
            compact.append(dict(task=task, episode=i, frame=int(mid-lo)*HORIZON,
                                source=sources[mid], groups=int(groups[mid])))
        print(task, int(bounds[-1]), "windows", flush=True)

    motion = np.concatenate(masks)
    summaries = []
    for method in total:
        summaries.append(group_summary(method, np.concatenate(total[method]), motion))
        singles.append(dict(method=method, episodes=len(episodes), **metrics(np.concatenate(first[method]))))
    sizes, groups = np.concatenate(bytes_used), np.concatenate(counts)
    log.update(episodes=len(episodes), windows=len(groups), arm_ticks=int(motion.size),
               moving_arm_ticks=int(motion.sum()), groups_histogram=np.bincount(groups, minlength=9).tolist(),
               limits=(BUDGET*UNITS).tolist(), mean_groups=float(groups.mean()),
               group_reduction=1-float(groups.mean())/HORIZON,
               mean_bytes=float(sizes[:, 0].mean()), dense_mean_bytes=float(sizes[:, 1].mean()),
               byte_reduction=1-float(sizes[:, 0].sum())/float(sizes[:, 1].sum()))
    for method, parts in approximations.items():
        err = np.concatenate(parts).reshape(-1, 3)
        log[method] = dict(mean=metrics(err), maximum=metrics(err.max(axis=0)),
                           violations=int(np.count_nonzero((err>BUDGET*UNITS).any(axis=1))))
    rows(folder / "summary.csv", summaries)
    rows(folder / "first-window.csv", singles)
    rows(folder / "tasks.csv", by_task)
    rows(folder / "episodes.csv", per_ep)
    with gzip.GzipFile(filename=str(folder / "midpoints.jsonl.gz"), mode="xb", mtime=0) as fp:
        with io.TextIOWrapper(fp, encoding="utf-8") as text:
            for record in compact:
                print(json.dumps(record, separators=(",", ":")), file=text)
    (folder / "manifest.json").write_text(json.dumps(log, indent=2, allow_nan=False)+"\n")
    print(json.dumps(log), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("data", "model", "baseline", "out"):
        p.add_argument("--"+key, type=Path, required=True)
    p.add_argument("--split", choices=["validation", "test"], default="validation")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    evaluate(p.parse_args())
