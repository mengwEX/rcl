"""Single-checkpoint imitation learning. Only training and validation episodes are read."""

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import save_file
from torch import nn

from .features import HORIZON
from .network import Policy, coefficients
from .prepare import CACHE_VERSION, DATA, DEMOS, MANIFEST, checksum, split


def load_split(folder, name, device, smoke=False):
    episodes = [i for i in range(len(DATA["videos"])) if split(i) == name]
    if smoke:
        episodes = [i for i in episodes if i % DEMOS < 2]
    paths = [folder / f"{i:04d}.npz" for i in episodes]
    key = CACHE_VERSION + "-" + checksum(MANIFEST)[:12]
    count = 0
    for file in paths:
        with np.load(file, allow_pickle=False) as cache:
            count += len(cache["state"])
    tensors, offset = {}, 0
    for index, path in zip(episodes, paths):
        with np.load(path, allow_pickle=False) as cache:
            if str(cache["key"]) != key or int(cache["episode"]) != index:
                raise ValueError(f"Mismatched data {path}")
            row = {k: cache[k] for k in ("rgb", "state", "delta")}
            n = len(row["state"])
            row["language"] = np.repeat(cache["language"][None], n, axis=0)
            row["knots"] = coefficients(row["delta"])
            for k, value in row.items():
                source = torch.as_tensor(value)
                if not offset:
                    tensors[k] = torch.empty((count, *source.shape[1:]), device=device, dtype=source.dtype)
                tensors[k][offset:offset+n].copy_(source)
            offset += n
    if not count or offset != count:
        raise ValueError(f"Empty or incomplete {name} partition")
    print(f"{name}: {len(episodes)} episodes, {count} windows", flush=True)
    return tensors


@torch.no_grad()
def validate(model, data, batch):
    model.eval()
    n = len(data["state"])
    total = torch.zeros(3, device=data["state"].device)
    for start in range(0, n, batch):
        s = slice(start, start+batch)
        pred, _ = model(data["rgb"][s], data["state"][s], data["language"][s])
        delta = pred - data["delta"][s]
        errors = [torch.linalg.vector_norm(delta[..., :3], dim=-1).mean()*1000,
                  torch.linalg.vector_norm(delta[..., 3:6], dim=-1).mean()*180/math.pi,
                  delta[..., 6].abs().mean()*100]
        total += torch.stack(errors) * len(delta)
    p, r, g = (total/n).tolist()
    # Proxy for selecting epochs only. Final reporting uses exact SO(3) angles and bounded grippers.
    return dict(validation_mm=p, validation_rotvec_deg=r, validation_open_pp=g, objective=p+4*r+2*g)


def train(args):
    if (args.out / "weights.safetensors").exists():
        raise FileExistsError("Choose a fresh run directory to preserve the previous checkpoint")
    device = torch.device(args.device)
    torch.set_num_threads(min(6, torch.get_num_threads()))
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    if device.type == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    model = Policy(args.dense_ablation).to(device=device, memory_format=torch.channels_last)
    param_count = sum(p.numel() for p in model.parameters())
    print("Parameters", param_count, "device", device, flush=True)
    data = load_split(args.data, "train", device, args.smoke)
    dev = None if args.smoke else load_split(args.data, "validation", device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01, fused=device.type == "cuda")
    n = len(data["state"])
    steps = math.ceil(n / args.batch)
    schedule = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=args.epochs*steps,
                                                   pct_start=0.08, cycle_momentum=False)
    config = {"architecture": "dense-ablation" if args.dense_ablation else "dyadic",
              "epochs": args.epochs, "batch": args.batch, "max_lr": args.lr, "seed": args.seed,
              "horizon": HORIZON, "data_version": CACHE_VERSION, "revision": DATA["revision"],
              "manifest_sha256": checksum(MANIFEST), "parameters": param_count,
              "torch": torch.__version__, "device": str(device), "smoke": args.smoke,
              "training_windows": n, "validation_windows": 0 if dev is None else len(dev["state"])}
    if device.type == "cuda":
        config["gpu"] = torch.cuda.get_device_name(device)
    best = float("inf")
    args.out.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with (args.out / "history.jsonl").open("x", encoding="utf-8") as log:
        for epoch in range(1, args.epochs+1):
            model.train()
            meter = torch.zeros((), device=device)
            for idx in torch.randperm(n, device=device).split(args.batch):
                rgb, state, text = [data[k][idx] for k in ("rgb", "state", "language")]
                # Language dropout and small color changes are shared across tasks.
                text = nn.functional.dropout(text, p=0.15)
                b = len(idx)
                rgb = (rgb.float() + torch.randn((b, 1, 1, 3), device=device)*3).clamp_(0, 255)
                opt.zero_grad(set_to_none=True)
                with torch.autocast(device_type=device.type, dtype=torch.bfloat16,
                                    enabled=device.type == "cuda" and torch.cuda.is_bf16_supported()):
                    pred = model(rgb, state, text)
                loss = model.loss(pred, data["delta"][idx], data["knots"][idx])
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
                schedule.step()
                meter += loss.detach() * b
            row = dict(epoch=epoch, train_loss=float(meter / n))
            if not math.isfinite(row["train_loss"]):
                raise FloatingPointError("Training diverged")
            if dev is not None:
                row.update(validate(model, dev, args.batch))
            score = row.get("objective", row["train_loss"])
            if score < best:
                best = score
                state = {k: v.detach().contiguous().cpu() for k, v in model.state_dict().items()}
                save_file(state, args.out / "weights.safetensors")
                config.update(best_epoch=epoch, weights_sha256=checksum(args.out / "weights.safetensors"))
                (args.out / "config.json").write_text(json.dumps(config, indent=2)+"\n")
            row.update(selected_so_far=config["best_epoch"], elapsed_s=round(time.monotonic()-start, 2))
            line = json.dumps(row, allow_nan=False)
            print(line, flush=True)
            print(line, file=log, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--epochs", type=int, default=40)
    p.add_argument("--batch", type=int, default=512)
    p.add_argument("--lr", type=float, default=0.0015)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--smoke", action="store_true", help="Two training demos per task, no validation")
    p.add_argument("--dense-ablation", action="store_true", help="Training-only direct regression control")
    args = p.parse_args()
    if min(args.epochs, args.batch, args.lr) <= 0:
        p.error("Training length, batch and learning rate must be positive")
    train(args)


if __name__ == "__main__":
    main()
