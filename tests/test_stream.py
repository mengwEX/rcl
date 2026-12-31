"""Tick admission is a property of every active member of a group."""

import gzip
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from benchmarks.index_revision import ROOT, audit
from examples.arm import NATIVE, BenchArm
from examples.stream import StreamingArm
from rcl import RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.receipt import verify_revision, verify_success

from .test_physics import ENABLED

MOVE = "tool.move_mm(up,40,400ms)"
CHAIN = MOVE + ".tool.gripper.curl_pct(50)"


def send(host, code=CHAIN, key="stream"):
    return host.run(key, host.observe()["snapshot"], code, syntax=COMPACT)


class StreamTests(unittest.TestCase):
    def test_auditing_a_partial_move_never_accepts_a_full_success(self):
        arm = StreamingArm(on_tick=lambda dev: host.revise(2) if dev.tick == 23 else None)
        host = Adapter(arm)
        host.revise(1)
        before = host.observe()
        code = "wait_ms(100)." + CHAIN
        result = send(host, code)
        after = host.observe()
        options = dict(request_id="stream", syntax=COMPACT)
        checked = verify_revision(before, code, result, after, **options)
        self.assertEqual((checked["completed_groups"], checked["interrupted_ms"]), (1, 130))
        with self.assertRaises(RCLError):
            verify_success(before, code, result, after, **options)
        for mutate in (
            lambda b, r, a: b.update(instruction_revision=3),
            lambda b, r, a: a.update(instruction_revision=1),
            lambda b, r, a: a["scene"].update(tick=24),
            lambda b, r, a: b["nodes"][1]["actions"]["move"].pop("revision_tick_ms"),
            lambda b, r, a: r["error"].update(code="CONTROL_REVOKED"),
            lambda b, r, a: r["error"].update(step=0),
            lambda b, r, a: r.update(elapsed_ms=0),
            lambda b, r, a: r.update(request_id="later"),
            lambda b, r, a: r["reports"][0].update(actual=None, error=None),
            lambda b, r, a: r["reports"][0].update(status="succeeded"),
            lambda b, r, a: r["reports"][0].update(error=0),
            lambda b, r, a: r["reports"].pop(),
            lambda b, r, a: r["reports"].append(r["reports"][0]),
        ):
            b, r, a = deepcopy((before, result, after))
            mutate(b, r, a)
            with self.assertRaises(RCLError):
                verify_revision(b, code, r, a, **options)
        self.assertEqual(arm.tick, 23)
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp)/n for n in ("before", "result", "after", "program")]
            for path, data in zip(files[:3], (before, result, after), strict=True):
                path.write_text(json.dumps(data))
            files[3].write_text(code)
            cmd = [sys.executable, "-m", "rcl.conformance", files[0], files[3], "--receipt", files[1],
                   "--after", files[2], "--syntax", COMPACT, "--request-id", "stream"]
            self.assertNotEqual(subprocess.run(cmd, capture_output=True, check=False).returncode, 0)
            out = subprocess.check_output([*cmd, "--superseded"], text=True)
            self.assertIn("130 ms of a partial group", out)

    def test_zero_motion_and_finished_group(self):
        arm = StreamingArm(on_tick=lambda dev: host.revise(7) if dev.tick == 40 else None)
        host = Adapter(arm)
        before = host.observe()
        host.revise(3)
        receipt = host.run("old", before["snapshot"], CHAIN, syntax=COMPACT)
        valid = host.observe()
        stale = verify_revision(before, CHAIN, receipt, valid, request_id="old", syntax=COMPACT)
        self.assertEqual((stale["completed_groups"], stale["reports"], stale["elapsed_ms"]), (0, 0, 0))
        result = send(host)
        measured = verify_revision(valid, CHAIN, result, host.observe(), request_id="stream", syntax=COMPACT)
        self.assertEqual((measured["completed_groups"], measured["interrupted_ms"]), (1, 0))
        result["error"]["step"] = 0
        with self.assertRaises(RCLError):
            verify_revision(valid, CHAIN, result, host.observe(), request_id="stream", syntax=COMPACT)

    def test_exact_cut_preserves_actual_and_stops_tail(self):
        for name in NATIVE:
            arm = StreamingArm(name)
            host = Adapter(arm)
            arm.on_tick = lambda dev, host=host: host.revise(11) if dev.tick == 13 else None
            host.revise(10)
            before = host.observe()
            menu = host.catalog()
            check_catalog(before, menu)
            self.assertEqual(menu["calls"]["tool.move_mm"]["revision_tick_ms"], 10)
            self.assertNotIn("revision_tick_ms", menu["calls"]["tool.gripper.curl_pct"])
            self.assertEqual(host.check(before["snapshot"], CHAIN, syntax=COMPACT)["status"], "valid")
            self.assertEqual(arm.tick, 0)
            receipt = send(host)
            self.assertEqual((receipt["status"], receipt["elapsed_ms"]), ("interrupted", 130))
            self.assertEqual((receipt["error"]["code"], receipt["error"]["step"]), ("STALE", 0))
            report, = receipt["reports"]
            self.assertEqual(report["status"], "interrupted")
            self.assertAlmostEqual(report["actual"][2], .013)
            self.assertAlmostEqual(report["error"], .027)
            self.assertEqual((arm.tick, arm.closure()), (13, 0))
            self.assertEqual(host.run("stream", before["snapshot"], CHAIN, syntax=COMPACT), receipt)
            after = host.observe()
            self.assertEqual(after["instruction_revision"], 11)
            self.assertAlmostEqual(after["scene"]["sites"]["tool"]["position_m"][2], .263)
            self.assertEqual(send(host, "wait_ms(50)", "confirm")["elapsed_ms"], 50)
            self.assertEqual(arm.tick, 18)
            if importlib.util.find_spec("jsonschema"):
                check_schema(before, "tree")
                check_schema(menu, "catalog")
                check_schema(receipt, "receipt")

    def test_final_tick_keeps_the_group(self):
        for source in (MOVE, CHAIN):
            arm = StreamingArm()
            host = Adapter(arm)
            arm.on_tick = lambda dev, host=host: host.revise(19) if dev.tick == 40 else None
            before = host.observe()
            receipt = send(host, source)
            self.assertEqual(arm.tick, 40)
            self.assertEqual(receipt["reports"][0]["status"], "succeeded")
            if source == MOVE:
                verify_success(before, source, receipt, host.observe(), request_id="stream", syntax=COMPACT)
            else:
                self.assertEqual((receipt["status"], receipt["error"]["step"]), ("interrupted", 1))

    def test_signal_while_opening_never_advances(self):
        class Change(StreamingArm):
            closed = False

            @contextmanager
            def move_stream(self, group):
                with super().move_stream(group) as advance:
                    host.revise(13)
                    try:
                        yield advance
                    finally:
                        self.closed = True

        arm = Change()
        host = Adapter(arm)
        receipt = send(host)
        self.assertEqual((arm.tick, receipt["status"], receipt["reports"]), (0, "rejected", []))
        self.assertEqual(receipt["error"]["code"], "STALE")
        self.assertIsNone(host.last_fault)
        self.assertTrue(arm.closed)

    def test_driver_must_support_each_declared_tick(self):
        arm = BenchArm()
        arm.describe = StreamingArm().describe
        with self.assertRaisesRegex(ValueError, "move_stream"):
            Adapter(arm)
        for field in (None, True, 0, 11, 20, 10.0):
            tree = Adapter(StreamingArm()).observe()
            tree["nodes"][1]["actions"]["move"]["revision_tick_ms"] = field
            with self.assertRaisesRegex(ValueError, "scene clock"):
                check_tree(tree)
        tree = Adapter(StreamingArm()).observe()
        tree["nodes"][1]["actions"]["reach"]["revision_tick_ms"] = 10
        with self.assertRaisesRegex(ValueError, "scene clock"):
            check_tree(tree)

    def test_bad_intermediate_feedback_and_exit_fail_closed(self):
        class Broken(StreamingArm):
            @contextmanager
            def move_stream(self, group):
                with super().move_stream(group) as advance:
                    def bad():
                        sample = advance()
                        if self.tick != 5:
                            return sample
                        if mode == "clock":
                            return replace(sample, elapsed_ms=60)
                        if mode == "lost":
                            return replace(sample, actuals=(None,))
                        if mode == "vector":
                            return replace(sample, actuals=([0, float("nan"), 0],))
                        if mode == "suppress":
                            raise OSError("Read failed")
                        host.revise(21)
                        return sample

                    try:
                        yield bad
                    except OSError:
                        pass
                    if mode == "extra":
                        advance()
                    if mode == "close":
                        raise OSError("Lost on close")

        for mode in ("clock", "lost", "vector", "extra", "close", "suppress"):
            with self.subTest(mode=mode):
                arm = Broken()
                host = Adapter(arm)
                before = host.observe()
                result = send(host)
                self.assertEqual(result["error"]["code"], "FEEDBACK_LOST")
                self.assertEqual(arm.tick, 6 if mode == "extra" else 5)
                self.assertEqual(host.run("stream", before["snapshot"], CHAIN, syntax=COMPACT), result)
                self.assertEqual(send(host, MOVE, "another")["error"]["code"], "FEEDBACK_LOST")
                self.assertEqual(arm.closure(), 0)

    def test_a_driver_fault_wins_over_a_replacement(self):
        class Fault(StreamingArm):
            @contextmanager
            def move_stream(self, group):
                with super().move_stream(group) as advance:
                    yield lambda: replace(advance(), fault="ABORTED")

        arm = Fault(on_tick=lambda _: host.revise(14))
        host = Adapter(arm)
        receipt = send(host)
        self.assertEqual((receipt["error"]["code"], arm.tick), ("ABORTED", 1))
        self.assertEqual(receipt["reports"][0]["status"], "failed")


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh")
class PhysicsStreamTests(unittest.TestCase):
    def test_unequal_and_mixed_groups_and_new_requests(self):
        from rcl.sim import Humanoid

        with self.assertRaises(ValueError):
            Humanoid("stand", "h1hand", interrupt_pads=True)
        with Humanoid("stand", "h1hand", fingertips=True, interrupt_pads=True) as host:
            for i, extra in enumerate(("right.hand.index.move_mm(down,10,600ms)",
                                       "right.hand.index.curl_pct(40,800ms)",
                                       "right.hand.index.move_mm(down,10,800ms)")):
                host.reset(63700 + i)
                host.revise(2*i+1)
                self.assertEqual(send(host, "body.stand(2000ms)", "ready")["status"], "succeeded")
                code = f"parallel(left.hand.index.move_mm(up,10,800ms),{extra}).wait_ms(40)"
                host.on_tick = lambda h, _, revision=2*i+2: h.revise(revision)
                receipt = send(host, code)
                host.on_tick = None
                self.assertEqual(receipt["status"], "interrupted")
                self.assertEqual(receipt["elapsed_ms"], 20 if i == 2 else 800)
                self.assertEqual([r["status"] for r in receipt["reports"]],
                                 ["interrupted" if i == 2 else "succeeded"] * 2)
                self.assertEqual(send(host, "wait_ms(100)", "hold")["status"], "succeeded")
                self.assertEqual(send(host, "left.hand.index.curl_pct(40)", "next")["status"], "succeeded")


class ArchiveTests(unittest.TestCase):
    def test_hold_requires_the_same_motion_and_a_measured_follow_up(self):
        from benchmarks.index_hold import audit as hold_audit

        rows = json.loads(gzip.decompress((ROOT / "hold-development.json.gz").read_bytes()))
        stats = hold_audit(rows, "development")["overall"]
        self.assertEqual((stats["gains"], stats["losses"]), (37, 0))
        rows[-1]["curl"][0]["actual"] = 0.0
        with self.assertRaises(ValueError):
            hold_audit(rows, "development")

    def test_recompute_and_reject_mismatches(self):
        rows = json.loads(gzip.decompress((ROOT / "revision-development.json.gz").read_bytes()))
        summary = audit(rows, "development")
        self.assertEqual((summary["gains"], summary["losses"]), (26, 0))
        for change in (
            lambda data: data.pop(),
            lambda data: data[1].update(ms=20),
            lambda data: data[-2]["reports"][0].update(status="succeeded"),
            lambda data: data[-2]["frames"][1][1].__setitem__(0, 2.0),
            lambda data: data[-2]["reports"][1]["actual"].__setitem__(0, 0.5),
            lambda data: data[-1]["frames"][70].__setitem__(0, "left"),
        ):
            bad = deepcopy(rows)
            change(bad)
            with self.assertRaises(ValueError):
                audit(bad, "development")
