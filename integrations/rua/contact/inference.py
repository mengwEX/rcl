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


def worker(path):
    from PIL import Image

    from ..operator import Operator
    agent = Operator(path)
    for line in sys.stdin:
        request = json.loads(line)
        image = Image.open(io.BytesIO(base64.b64decode(request["png"], validate=True))).convert("RGB")
        chat = [{"role": "system", "content": [{"type": "text", "text": request["role"]}]},
                {"role": "user", "content": [{"type": "image", "image": image},
                                             {"type": "text", "text": request["user"]}]}]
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
        request = dict(role=role, user=user, png=base64.b64encode(png).decode("ascii"))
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
