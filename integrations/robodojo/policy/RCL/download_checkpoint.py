"""Fetch the two hash-checked control checkpoints without displacing local training."""

import argparse
import hashlib
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen

from XPolicyLab.utils.checkpoint_resolver import build_run_dir_name

RELEASE = "https://github.com/mengwEX/rcl/releases/download/v0.2.1-alpha.1/"
DIGESTS = {
    "rcl1": ("579baa12036b115356deee1d1e40a4edaa1c924a138b2a42ed15b96ee5fab4c2",
             "2f085fe393c1ab3548b5cd0948c3df5dedad8e76e6e8f1aa0a53b1d1a2605f79"),
    "dense": ("37289e7e5fe522a100f068269770a702fc79488e9b7f6ffd84680f7f644f2942",
              "08c94df1b478e325c436a00c172e04a8c5e91f7f382faabec8392f4d29dd651b"),
}


def verify(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Digest mismatch for {path}")


def fetch(name, folder, local=None):
    run = build_run_dir_name(dict(bench_name="RoboDojo", ckpt_name=name, env_cfg_type="arx_x5",
                                   action_type="ee", seed="0"))
    root = folder / run
    root.mkdir(parents=True, exist_ok=True)
    for suffix, target, digest in zip((".json", ".safetensors"), ("config.json", "weights.safetensors"),
                                      DIGESTS[name]):
        dst = root / target
        if dst.exists():
            verify(dst, digest)
            continue
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            path = Path(tmp) / target
            asset = name + suffix
            if local is None:
                with urlopen(RELEASE + asset, timeout=120) as stream, path.open("wb") as out:
                    shutil.copyfileobj(stream, out)
            else:
                shutil.copyfile(local / asset, path)
            verify(path, digest)
            dst.hardlink_to(path)
    print(root)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "checkpoints")
    p.add_argument("--local", type=Path, help="Use local release assets instead of downloading")
    p.add_argument("--with-dense", action="store_true", help="Also get the offline comparison model")
    args = p.parse_args()
    fetch("rcl1", args.out, args.local)
    if args.with_dense:
        fetch("dense", args.out, args.local)
