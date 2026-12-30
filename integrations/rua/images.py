"""Verify or build the release bundle of model input images, named by raw RGB SHA-256."""

import argparse
import hashlib
import io
import json
import tarfile
from collections import defaultdict
from pathlib import Path

from PIL import Image

from .assets import DEFAULT, ROOT
from .report import HERE, REVISIONS, read, require

OBSERVATIONS = ("targeting", "call-examples", "retry")
NOTICES = {"LICENSE", "NOTICE", "HumanoidBench-LICENSE", "README.txt"}


def referenced():
    for stage in REVISIONS:
        for row in read(HERE/(stage+".jsonl.gz")):
            yield from (s["rgb_sha256"] for s in row["steps"])
    for r in read(HERE/"transfer.jsonl.gz"):
        for name in ("original", "point_only"):
            yield from (s["rgb_sha256"] for s in r[name]["steps"])
    for r in read(HERE/"gestures.jsonl.gz"):
        yield r["rgb"]
    for r in read(HERE/"grouping.jsonl.gz"):
        yield r["view"]["rgb"]
    for study in ("round-1", "round-2", "wording", "confirmation"):
        for row in read(HERE/"rsi"/(study+".jsonl.gz")):
            yield row["view"]["rgb"]
    for r in read(HERE/"addressing.jsonl.gz"):
        yield r["runs"]["qualified"]["frames"][0]
    for name in OBSERVATIONS:
        for r in read(HERE/(name+".jsonl.gz")):
            yield r["view"]["rgb"]
    for path in sorted((HERE.parent/"manual/vision").glob("*.jsonl")):
        for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
            if row["tool"] == "camera":
                yield row["result"]["rgb_sha256"]


def digest(payload):
    with Image.open(io.BytesIO(payload)) as im:
        require(im.format == "PNG" and im.mode == "RGB" and im.size in ((480, 480), (640, 400)),
                "Unexpected RGB file")
        return hashlib.sha256(im.tobytes()).hexdigest()


def build(path, folders, humanoid_license):
    import os

    from .workcell import Bench
    os.environ.setdefault("MUJOCO_GL", "egl")
    needed = set(referenced())
    photos = {}
    for folder in folders:
        for image in folder.rglob("*.png"):
            data = image.read_bytes()
            key = digest(data)
            if key in needed:
                photos[key] = data
    bench = Bench(DEFAULT, DEFAULT)
    try:
        bench.reset({}, {})
        buf = io.BytesIO()
        bench.rgb().save(buf, format="PNG")
        photos[digest(buf.getvalue())] = buf.getvalue()
    finally:
        bench.close()
    require(set(photos) == needed, f"Missing images: {len(needed - photos.keys())}")
    content = {f"rgb/{k}.png": photos[k] for k in sorted(photos)}
    content["LICENSE"] = (ROOT/"LICENSE").read_bytes()
    content["NOTICE"] = (ROOT/"integrations/robodojo/NOTICE").read_bytes()
    content["HumanoidBench-LICENSE"] = humanoid_license.read_bytes()
    content["README.txt"] = ("RCL simulation inputs. The filenames are SHA-256 over RGB pixels in row-major order.\n"
                             "See integrations/rua/images.py for references in the RUA results.\n").encode()
    with tarfile.open(path, "x:gz") as archive:
        for name, data in content.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def verify(path, restore=None):
    expected = list(referenced())
    found, notices = set(), set()
    views, photos = defaultdict(list), {}
    if restore is not None:
        for name in OBSERVATIONS:
            for row in read(HERE/(name+".jsonl.gz")):
                view = row["view"]
                require(type(row["seed"]) is int and view.keys() == {"tree", "instruction", "rgb"},
                        "Unexpected operator observation")
                views[view["rgb"]].append((name, row["seed"], view))
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            require(member.isfile() and 0 < member.size < 2_000_000, "Invalid member")
            if member.name in NOTICES:
                require(member.name not in notices, "Repeated notice")
                notices.add(member.name)
                continue
            data = archive.extractfile(member).read()
            key = digest(data)
            require(member.name == f"rgb/{key}.png" and key not in found, "Unexpected or duplicate image")
            found.add(key)
            if key in views:
                photos[key] = data
    require(notices == NOTICES, "Missing bundle notices")
    require(found == set(expected), "Different RGB set")
    for name in ("bridge", "bridge-v1", "bridge-qualified"):
        for item in json.loads((ROOT/f"results/robodojo/{name}.json").read_text())["cases"]:
            require(item["frames"][0] in found, "Missing bridge input")
    print(f"Verified {len(found)} distinct RGB images, including {len(expected)} study references.")
    if restore is not None:
        restore.mkdir(parents=True, exist_ok=False)
        for name in OBSERVATIONS:
            (restore/name).mkdir()
        for key, records in views.items():
            for name, seed, view in records:
                with (restore/name/f"{seed}.png").open("xb") as f:
                    f.write(photos[key])
                with (restore/name/f"{seed}.json").open("x", encoding="utf-8") as f:
                    json.dump(view, f, indent=2, ensure_ascii=False, allow_nan=False)
                    f.write("\n")
        print("Restored", sum(map(len, views.values())), "observations without answers or references")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--build", type=Path, nargs="+", help="Folders with the original RGB inputs")
    p.add_argument("--restore", type=Path, help="New folder for targeting, call-examples and retry model inputs")
    p.add_argument("--humanoid-license", type=Path, default=ROOT/".external/humanoid-bench/LICENSE")
    args = p.parse_args()
    if args.build:
        build(args.archive, args.build, args.humanoid_license)
    verify(args.archive, args.restore)
