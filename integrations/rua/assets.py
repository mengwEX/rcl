"""Obtain only the public robot geometry, kinematics and calibration for local replay."""

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / ".external/rua"
RIG = ROOT / "integrations/robodojo/rig_assets.json"
REPO = "https://raw.githubusercontent.com/RoboDojo-Benchmark/RoboDojo/"
DATA = "https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/resolve/"
MOUNTS = "env_cfg/robot/dual_x5.yml"


def manifest():
    yield MOUNTS, ("4eefaccc75c5f83443b7bb85ef1de68ee7a3772e27af2b04a5e8d8769ab9baa1",
                   REPO+"c178b386181aba4caeed02c4b64d7df7d8401a38/"+MOUNTS)
    for name, digest in json.loads(RIG.read_text()).items():
        if name.endswith((".urdf", ".STL", "/robot_config.yml")):
            yield name, (digest, DATA+"7289160159f99f9a65d3dc56921b053e14676326/"+name)


def fetch(root):
    total = 0
    for name, (digest, url) in manifest():
        path = root / name
        if not path.exists():
            path.parent.mkdir(exist_ok=True, parents=True)
            for retry in range(5):
                try:
                    with urlopen(url, timeout=60) as stream:
                        data = stream.read()
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise ValueError(f"Unverified download: {name}")
                    break
                except (URLError, TimeoutError, ValueError):
                    if retry == 4:
                        raise
                    time.sleep(2**retry)
            with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                source = Path(temp) / "verified"
                source.write_bytes(data)
                os.link(source, path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Move the mismatched file aside before retrying: {path}")
        total += path.stat().st_size
    print(f"Verified {total:,} bytes in {root}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=DEFAULT)
    fetch(p.parse_args().root)
