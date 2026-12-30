"""Run the frozen operator in an isolated Python environment over a private pipe."""

import base64
import hashlib
import io
import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from ..operator import BUDGET, MODEL, REVISION


def rgb_digest(png):
    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        if image.mode != "RGB" or image.format != "PNG":
            raise ValueError("Expected RGB PNG")
        return hashlib.sha256(image.tobytes()).hexdigest()


def verify_files(path):
    """Prevent local weights or tokenizers silently receiving the pinned operator label."""
    root = Path(path)
    expected = {name: digest for digest, name in
                (line.split() for line in Path(__file__).with_name("operator.sha256").read_text().splitlines())}
    if {p.name for p in root.iterdir() if p.suffix in (".json", ".safetensors", ".txt")} != set(expected):
        raise ValueError(f"Expected the pinned files from {MODEL} at {REVISION}")
    for name, digest in expected.items():
        h = hashlib.sha256()
        with (root/name).open("rb") as stream:
            for piece in iter(lambda: stream.read(4*1024**2), b""):
                h.update(piece)
        if h.hexdigest() != digest:
            raise ValueError(f"Local model file differs from {REVISION}: {name}")


def worker(path):
    from PIL import Image

    from ..operator import Operator
    if path:
        verify_files(path)
    agent = Operator(path)
    for line in sys.stdin:
        request = json.loads(line)
        parts = []
        if "png" in request:
            image = Image.open(io.BytesIO(base64.b64decode(request["png"], validate=True))).convert("RGB")
            parts.append({"type": "image", "image": image})
        parts.append({"type": "text", "text": request["user"]})
        chat = [{"role": "system", "content": [{"type": "text", "text": request["role"]}]},
                {"role": "user", "content": parts}]
        print(json.dumps(asdict(agent.generate(chat)), allow_nan=False), flush=True)


class Inference:
    """One stateless call per observation. Keep weights resident between calls."""

    def __init__(self, model=None, python=Path(".venv-rua/bin/python")):
        self.cmd = [str(python), "-m", "integrations.rua.contact.inference"]
        if model:
            self.cmd.append(str(model))

    def __enter__(self):
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, encoding="utf-8")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.proc.stdin.close()
        self.proc.stdout.close()
        if self.proc.wait() and exc is None:
            raise RuntimeError("Operator exited early")

    def __call__(self, role, user, png):
        return self._send(dict(role=role, user=user, png=base64.b64encode(png).decode("ascii")))

    def review(self, role, user):
        """Classify aggregate development symptoms without presenting a scene to act on."""
        return self._send(dict(role=role, user=user))

    def _send(self, request):
        print(json.dumps(request, allow_nan=False), file=self.proc.stdin, flush=True)
        result = self.proc.stdout.readline()
        if not result:
            raise RuntimeError("No operator reply")
        reply = json.loads(result)
        if not (0 < reply["output_tokens"] <= BUDGET and reply["input_tokens"] > 0):
            raise ValueError("Unexpected generation length")
        return reply


def checkpoint():
    return dict(model=MODEL, revision=REVISION, budget=BUDGET, sample=False)


if __name__ == "__main__":
    worker(sys.argv[1] if len(sys.argv) == 2 else None)
