"""One worker, separate simulation clients and one recorded user/response pair per call."""

import hashlib
import io
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from integrations.rua import interleave as run


def answer(role, user):
    return dict(raw=role+" "+user, input_tokens=20, output_tokens=3, seconds=0.5)


class Echo:
    def __init__(self):
        self.stdin = self.stdout = self
        self.pending = None
        self.log = []

    def write(self, line):
        if self.pending is not None:
            raise AssertionError("Overlapping requests")
        self.pending = json.loads(line)
        self.log.append(self.pending["role"])

    def flush(self):
        pass

    def readline(self):
        reply = answer(self.pending["role"], self.pending["user"])
        self.pending = None
        return json.dumps(reply)+"\n"


def archived(study, root):
    turns = []
    for i in range(5):
        user = f"第 {i} 次\n"
        turns.append(dict(generation=answer(study, user), user_sha256=hashlib.sha256(user.encode()).hexdigest()))
    yield None, None, "", 1, dict(turns=turns)


class InterleaveTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "The launcher uses Linux inherited sockets")
    def test_isolated_study_imports_and_multiline_inputs(self):
        with TemporaryDirectory() as location:
            base = Path(location)
            worker = Echo()
            relay = run.Relay(worker, timeout=5)
            studies = []
            for name in ("pressure", "panels"):
                folder = base/name
                folder.mkdir()
                for package in ("integrations", "rcl"):
                    (folder/package).symlink_to(run.REPO/package, target_is_directory=True)
                (folder/"fixture.py").write_text(f"""
from integrations.rua.contact.inference import Inference
with Inference() as agent:
    for i in range(5):
        row = agent("{name}", f"第 {{i}} 次\\n", b"png")
        assert row["raw"] == f"{name} 第 {{i}} 次\\n", row
""")
                studies.append(run.Study(name, folder, folder/"trial", dict(module="fixture", flag="", episodes=1)))
            with (patch.object(run.Study, "python", sys.executable), patch.object(run.records, "cases", archived),
                  ThreadPoolExecutor(max_workers=2) as pool):
                jobs = [pool.submit(run.simulate, s, base, relay) for s in studies]
                for job in jobs:
                    job.result(timeout=20)
            self.assertCountEqual(worker.log, ["pressure", "panels"]*5)
            for study in studies:
                self.assertEqual(study.sidecar("status").read_text(), "0\n")
                with self.assertRaises(ValueError), patch.object(run.records, "cases", archived):
                    run.check_pairs(study, {})

    def test_truncated_response_stops_further_access(self):
        proc = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO('{"raw":'))
        relay = run.Relay(proc)
        for request in ("first\n", "second\n"):
            with self.assertRaises(ValueError):
                relay.exchange(request)
        self.assertEqual(proc.stdin.getvalue(), "first\n")

    def test_deadline_ends_one_wedged_worker_and_rejects_all_waiters(self):
        for prelude, size in [("", 1024*1024), ("input(); print('partial', end='', flush=True)", 1)]:
            with self.subTest(size=size), subprocess.Popen(
                [sys.executable, "-I", "-c", f"import time\n{prelude}\ntime.sleep(8)"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8"
            ) as proc:
                relay = run.Relay(proc, timeout=0.25)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    calls = [pool.submit(relay.exchange, "x"*size+"\n") for _ in range(2)]
                    errors = [f.exception(timeout=4) for f in calls]
                self.assertCountEqual([type(err) for err in errors], [TimeoutError, ValueError])
                self.assertTrue(relay.failed)
                self.assertNotEqual(proc.wait(timeout=2), 0)

    def test_a_completed_call_disarms_its_timer(self):
        proc = Echo()
        relay = run.Relay(proc, timeout=5)
        for _ in range(10):
            raw, _ = relay.exchange('{"role":"reader","user":"current"}\n')
            self.assertEqual(json.loads(raw), answer("reader", "current"))
        self.assertFalse(relay.failed)

    def test_worker_exit_is_also_bounded(self):
        with subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(8)"]) as proc:
            relay = run.Relay(proc, timeout=0.25)
            with self.assertRaisesRegex(TimeoutError, "operator shutdown"):
                with relay.deadline("operator shutdown"):
                    proc.wait()
            self.assertIsNotNone(proc.returncode)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux operator launch")
    def test_later_client_timeout_is_the_reported_failure(self):
        # This minimal operator sleeps before reading stdin. The first job
        # deliberately waits for its peer to lose the pipe.
        with TemporaryDirectory() as location:
            base = Path(location)
            binary = base/".venv-rua/bin"
            binary.mkdir(parents=True)
            (binary/"python").symlink_to(sys.executable)
            package = base/"integrations/rua/contact"
            package.mkdir(parents=True)
            for parent in (package, package.parent, package.parent.parent):
                (parent/"__init__.py").touch()
            (package/"inference.py").write_text("import time\ntime.sleep(8)\n")
            studies = [SimpleNamespace(name=name, entry={"commit": "local"}, python=sys.executable,
                                       checkout=base, folder=base/name) for name in ("one", "two")]

            def client(study, model, relay):
                if study.name == "one":
                    relay.proc.wait(timeout=5)
                relay.exchange("{}\n")

            argv = ["interleave", "--model", location, "--job", "one", "a", "b", "--request-timeout", "1"]
            with (patch.object(run, "prepare", return_value=studies), patch.object(run, "simulate", client),
                  patch.object(sys, "argv", argv), self.assertRaisesRegex(TimeoutError, "complete operator reply")):
                run.main()

    def test_separate_folders_and_matching_inference_programs(self):
        a = ("pressure", "one", "out1")
        b = ("panels", "two", "out2")
        with patch.object(run.Study, "preflight", side_effect=["old", "different"]):
            with self.assertRaisesRegex(ValueError, "identical"):
                run.prepare([a, b])
        for job in ((a[0], *b[1:]), (b[0], a[1], b[2]), (*b[:2], a[2])):
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                run.prepare([a, job])
        self.assertEqual(run.Study("table", None, None, {}).python, ".venv-fetch/bin/python")
