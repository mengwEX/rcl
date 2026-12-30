"""Check the public developer workflow, including optional wire schemas."""

import copy
import re
import unittest

from examples.arm import BenchArm
from rcl.adapter import Adapter
from rcl.conformance import check_schema

from .test_adapter import SOURCE
from .test_contract import ROOT, Draft202012Validator, blocks


class PublicTests(unittest.TestCase):
    def test_local_references(self):
        docs = list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md"))
        docs.extend((ROOT / "benchmarks").glob("*.md"))
        for page in docs:
            for ref in re.findall(r"\]\(([^\s()]+)\)", page.read_text(encoding="utf-8")):
                if ref.startswith(("https://", "http://", "#", "mailto:")):
                    continue
                path = page.parent / ref.split("#")[0]
                with self.subTest(page=page.name, href=ref):
                    self.assertTrue(path.exists(), str(path))

    def test_guide_code_in_both_languages(self):
        for kind in ("rcl", "json", "bash", "python"):
            self.assertEqual(blocks("docs/ADAPTER.md", kind), blocks("docs/ADAPTER.zh-CN.md", kind))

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
