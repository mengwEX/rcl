"""Check the public developer workflow, including optional wire schemas."""

import copy
import re
import unittest

from examples import recovery
from examples.arm import NATIVE, BenchArm
from rcl.adapter import Adapter
from rcl.conformance import check_schema

from .test_adapter import SOURCE
from .test_contract import ROOT, Draft202012Validator, blocks


class PublicTests(unittest.TestCase):
    def test_local_references(self):
        docs = list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md"))
        docs.extend((ROOT / "benchmarks").glob("*.md"))
        docs.extend((ROOT / "integrations").rglob("*.md"))
        for page in docs:
            for ref in re.findall(r"\]\(([^\s()]+)\)", page.read_text(encoding="utf-8")):
                if ref.startswith(("https://", "http://", "#", "mailto:")):
                    continue
                path = page.parent / ref.split("#")[0]
                with self.subTest(page=page.name, href=ref):
                    self.assertTrue(path.exists(), str(path))

    def test_guide_code_in_both_languages(self):
        for kind in ("rcl", "rclc", "bash", "python"):
            self.assertEqual(blocks("docs/AGENT.md", kind), blocks("docs/AGENT.zh-CN.md", kind))
        self.assertEqual(blocks("docs/AGENT.md", "rclc"), [recovery.REVISED])
        for kind in ("rcl", "json", "bash", "python"):
            self.assertEqual(blocks("docs/ADAPTER.md", kind), blocks("docs/ADAPTER.zh-CN.md", kind))
        for kind in ("rclc", "ebnf", "bash", "python"):
            self.assertEqual(blocks("docs/COMPACT.md", kind), blocks("docs/COMPACT.zh-CN.md", kind))
        for kind in ("rclc", "bash"):
            self.assertEqual(blocks("docs/RSI.md", kind), blocks("docs/RSI.zh-CN.md", kind))
        self.assertEqual(blocks("docs/COMPACT.md", "rclc"),
                         [(ROOT/name).read_text().strip() for name in ("examples/sim/gesture.rclc", "examples/arm.rclc")])
        self.assertEqual(blocks("README.md", "rclc"), blocks("README.zh-CN.md", "rclc"))
        self.assertEqual(blocks("README.md", "rclc"),
                         [(ROOT/"examples/sim"/name).read_text().strip() for name in ("gesture.rclc", "walk.rclc")])
        for kind in ("rcl", "rclc", "bash", "json", "python"):
            self.assertEqual(blocks("docs/CONTACT.md", kind), blocks("docs/CONTACT.zh-CN.md", kind))
        for site in ("rua", "rua/contact", "robodojo"):
            prefix = f"integrations/{site}/README"
            for kind in ("rcl", "rclc", "bash", "python"):
                with self.subTest(guide=site, kind=kind):
                    self.assertEqual(blocks(prefix+".md", kind), blocks(prefix+".zh-CN.md", kind))

    def test_redraft_and_lost_reply(self):
        for model in NATIVE:
            for gain, rise, grip, ticks, status in ((1, 40, 50, 160, "succeeded"), (.8, 32, 0, 80, "failed")):
                row = recovery.exercise(model, gain)
                self.assertEqual((row["first_error"], row["status"], row["extra_ticks"]), ("ARITY", status, 0))
                self.assertEqual((row["rise_mm"], row["gripper_pct"], row["ticks"]), (rise, grip, ticks))
                self.assertEqual(row["elapsed_ms"], ticks*10)
            for answer, reason in ((recovery.DRAFT, "ARITY"), (recovery.REVISED.replace("up", "down"), "different")):
                row = recovery.exercise(model, 1, answer)
                self.assertEqual((row["ticks"], row["blocked"]), (0, reason))

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_receipt_envelope(self):
        device = Adapter(BenchArm())
        snap = device.observe()["snapshot"]
        receipt = device.run("one", snap, SOURCE)
        check_schema(receipt, "receipt")
        rejected = device.run("two", snap, SOURCE)
        check_schema(rejected, "receipt")
        rejected["elapsed_ms"] = 10
        bad = copy.deepcopy(receipt)
        bad["reports"][0]["actual"] = None
        for item in (rejected, bad, dict(receipt, error={"code": "ERROR", "message": "impossible"})):
            with self.assertRaises(ValueError):
                check_schema(item, "receipt")

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_strict_structure(self):
        tree = Adapter(BenchArm()).observe()
        check_schema(tree, "tree")
        tree["surprise"] = True
        with self.assertRaises(ValueError):
            check_schema(tree, "tree")
