"""Tick admission is a property of every active member of a group."""

import gzip
import importlib.util
import json
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace

from benchmarks.index_revision import ROOT, audit
from examples.arm import BenchArm, NATIVE
from examples.stream import StreamingArm
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree, check_schema
from rcl.receipt import verify_success

from .test_physics import ENABLED

MOVE = "tool.move_mm(up,40,400ms)"
CHAIN = MOVE + ".tool.gripper.curl_pct(50)"


def send(host, code=CHAIN, key="stream"):
    return host.run(key, host.observe()["snapshot"], code, syntax=COMPACT)


class StreamTests(unittest.TestCase):
    def test_exact_cut_preserves_actual_and_stops_tail(self):
        for name in NATIVE:
            arm = StreamingArm(name, lambda dev: host.revise(11) if dev.tick == 13 else None)
            host = Adapter(arm)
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
            arm = StreamingArm(on_tick=lambda dev: host.revise(19) if dev.tick == 40 else None)
            host = Adapter(arm)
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
                host.on_tick = lambda h, _: h.revise(2*i+2)
                receipt = send(host, code)
                host.on_tick = None
                self.assertEqual(receipt["status"], "interrupted")
                self.assertEqual(receipt["elapsed_ms"], 20 if i == 2 else 800)
                self.assertEqual([r["status"] for r in receipt["reports"]],
                                 ["interrupted" if i == 2 else "succeeded"] * 2)
                self.assertEqual(send(host, "wait_ms(100)", "hold")["status"], "succeeded")
                self.assertEqual(send(host, "left.hand.index.curl_pct(40)", "next")["status"], "succeeded")


class ArchiveTests(unittest.TestCase):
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
