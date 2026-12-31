"""Run independent frozen simulations sharing one serial, stateless RUA inference process on Linux."""

import argparse
import hashlib
import json
import socket
import subprocess
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import inventory, records
from .report import require
from .rsi import fingerprint

REPO = Path(__file__).resolve().parents[2]
CLIENT = REPO/"scripts/interleave-client.py"
WORKER_FILES = ("operator.py", "contact/operator.sha256", "contact/inference.py")


@dataclass(frozen=True)
class Study:
    name: str
    checkout: Path
    folder: Path
    entry: dict

    @property
    def python(self):
        fetch = self.name in records.FETCH+records.TABLETOP
        return ".venv-fetch/bin/python" if fetch else ".venv/bin/python"

    @property
    def root(self):
        return self.checkout/"results/rua"

    def command(self, fd, model):
        flag = self.entry["flag"]
        return [self.python, str(CLIENT), str(fd), self.entry["module"], "confirm", *([flag] if flag else []),
                "--model", str(model), "--folder", str(self.folder)]

    def sidecar(self, suffix):
        return self.folder.with_name(self.folder.name+"."+suffix)

    def preflight(self):
        require(self.checkout != REPO, "Use a separate fresh export per study")
        for path in (self.python, ".venv-rua/bin/python"):
            require((self.checkout/path).is_file(), f"Missing {path} in {self.checkout}")
        for suffix in ("json", "csv", "jsonl.gz"):
            target = records.directory(self.name, self.root)/(self.name+"."+suffix)
            require(not target.exists(), f"Already packaged {target}")
        if self.name != "approach":
            for suffix in ("-policy.json", "-development.jsonl.gz"):
                expected = records.directory(self.name)/(self.name+suffix)
                actual = records.directory(self.name, self.root)/expected.name
                require(inventory.digest(expected) == inventory.digest(actual),
                        f"Missing or changed development inputs for {self.name}")
        for path in (self.folder, self.sidecar("log"), self.sidecar("status")):
            require(not path.exists(), f"Refusing to overwrite {path}")
        require(self.folder.parent.is_dir(), "Create the parent directory first")
        # Check Git blob IDs before launching anything from this trusted local export.
        rev = self.entry["commit"]
        files = subprocess.check_output(["git", "ls-tree", "-r", rev, "--", "rcl", "schemas",
                                         "integrations/rua", "results/rua/contact", "results/rua/tabletop"],
                                        cwd=REPO, text=True)
        for line in files.splitlines():
            info, path = line.split("\t")
            content = (self.checkout/path).read_bytes()
            h = hashlib.sha1(f"blob {len(content)}\0".encode(), usedforsecurity=False)
            h.update(content)
            require(h.hexdigest() == info.split()[2], f"{path} differs from {rev}")
        return tuple((self.checkout/"integrations/rua"/p).read_bytes() for p in WORKER_FILES)


def prepare(jobs):
    entries = inventory.plan()
    studies = []
    for name, checkout, folder in jobs:
        require(name in entries and name != "push", "Expected a registered study with pinned weights")
        studies.append(Study(name, Path(checkout).resolve(), Path(folder).resolve(), entries[name]))
    for field in ("name", "checkout", "folder"):
        require(len({getattr(s, field) for s in studies}) == len(studies), f"Duplicate {field}")
    paths = [p for s in studies for p in (s.folder, s.sidecar("log"), s.sidecar("status"))]
    require(len(set(paths)) == len(paths), "Overlapping output names")
    require(len({s.preflight() for s in studies}) == 1, "Use identical operator and worker sources together")
    return studies


class Relay:
    """Only one request may be in flight. A missing reply permanently closes this worker."""

    def __init__(self, proc, *, timeout=None):
        self.proc = proc
        self.lock = threading.Lock()
        self.failed = False
        self.timeout = timeout

    @contextmanager
    def deadline(self, task="complete operator reply"):
        if self.timeout is None:
            yield
            return
        expired = threading.Event()

        def stop():
            expired.set()
            self.proc.kill()

        # The worker can stall even before consuming the first image. Include
        # the write and any partial line. The timer owns only this child.
        timer = threading.Timer(self.timeout, stop)
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()  # Never leave an old deadline armed for the next caller.
            if expired.is_set():
                raise TimeoutError(f"No {task} in {self.timeout} s")

    def exchange(self, request):
        with self.lock:
            require(not self.failed, "Operator unavailable")
            self.failed = True
            with self.deadline():
                self.proc.stdin.write(request)
                self.proc.stdin.flush()
                result = self.proc.stdout.readline()
            require(result.endswith("\n"), "Operator ended before a complete response")
            response = json.loads(result)
            require(set(response) == {"raw", "input_tokens", "output_tokens", "seconds"}, "Bad operator reply")
            self.failed = False
            return result, fingerprint(response)

    def serve(self, channel):
        pairs = Counter()
        with channel.makefile("r", encoding="utf-8") as reader:
            for line in reader:
                request = json.loads(line)
                require(line.endswith("\n") and set(request) == {"role", "user", "png"}, "Expected a camera request")
                result, key = self.exchange(line)
                channel.sendall(result.encode())
                pairs[hashlib.sha256(request["user"].encode()).hexdigest(), key] += 1
        return pairs


def check_pairs(study, pairs):
    saved = Counter()
    episodes = 0
    for *_, row in records.cases(study.name, study.root):
        episodes += 1
        for turn in row["turns"]:
            saved[turn["user_sha256"], fingerprint(turn["generation"])] += 1
    require(episodes == int(study.entry["episodes"]) and pairs and pairs == saved,
            f"{study.name} did not preserve every input/reply pair exactly once")


def simulate(study, model, relay):
    status = "1"
    try:
        with study.sidecar("log").open("x", encoding="utf-8") as log:
            server, client = socket.socketpair()
            with server, client:
                fd = client.fileno()
                with subprocess.Popen(study.command(fd, model), cwd=study.checkout, pass_fds=(fd,),
                                      stdout=log, stderr=subprocess.STDOUT) as sim:
                    client.close()
                    try:
                        pairs = relay.serve(server)
                    except BaseException:
                        sim.terminate()
                        raise
                    require(sim.wait() == 0, f"{study.name} failed, see {log.name}")
            check_pairs(study, pairs)
            print(study.name, sum(pairs.values()), "requests matched the archive", flush=True)
        status = "0"
    finally:
        with study.sidecar("status").open("x", encoding="utf-8") as stream:
            print(status, file=stream)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--job", nargs=3, metavar=("STUDY", "CHECKOUT", "FOLDER"), action="append", required=True)
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--request-timeout", type=int, default=180, metavar="SECONDS",
                   help="Maximum seconds per active request, including initial model load (default 180)")
    p.add_argument("--dry-run", action="store_true", help="Check exports and paths without running simulations")
    args = p.parse_args()
    if not 1 <= args.request_timeout <= 86400:
        p.error("Choose a request timeout of 1 to 86400 seconds")
    studies = prepare(args.job)
    model = args.model.resolve(strict=True)
    for study in studies:
        print(study.name, study.entry["commit"], study.python, study.folder, flush=True)
    if args.dry_run:
        return
    cmd = [".venv-rua/bin/python", "-m", "integrations.rua.contact.inference", str(model)]
    with subprocess.Popen(cmd, cwd=studies[0].checkout, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          encoding="utf-8") as proc:
        relay = Relay(proc, timeout=args.request_timeout)
        with ThreadPoolExecutor(max_workers=len(studies)) as pool:
            jobs = [pool.submit(simulate, study, model, relay) for study in studies]
        # If several clients fail, surface the original timeout instead of an
        # incidental "unavailable" from an earlier client in the argument list.
        errors = [job.exception() for job in jobs if job.exception() is not None]
        if errors:
            proc.kill()
            raise next((e for e in errors if isinstance(e, TimeoutError)), errors[0])
        with relay.deadline("operator shutdown"):
            proc.stdin.close()
            require(proc.wait() == 0, "Inference worker failed")


if __name__ == "__main__":
    main()
