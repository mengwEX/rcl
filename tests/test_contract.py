import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

from rcl import MockRobot, compile_rcl
from rcl.humanoid import MODELS, SUPPORTS

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

ROOT = Path(__file__).resolve().parents[1]


def blocks(path, language):
    text = (ROOT / path).read_text(encoding="utf-8")
    return re.findall(r"```" + language + r"\n(.*?)\n```", text, re.DOTALL)


class ContractTests(unittest.TestCase):
    def test_tree_integrity(self):
        for model in MODELS:
            for support in SUPPORTS:
                nodes = MockRobot(model, support).observe()["nodes"]
                paths = {n["path"] for n in nodes}
                self.assertEqual(len(paths), len(nodes))
                for n in nodes:
                    path = n["path"]
                    parent = path.rpartition(".")[0] or "body"
                    self.assertIn(parent, paths)
                    for op, cap in n["actions"].items():
                        self.assertLessEqual(cap["min_ms"], cap["max_ms"])
                        self.assertTrue(any(lock == "body" or
                                            (path + ".").startswith(lock + ".")
                                            for lock in cap["locks"]))
                        if op in ("move", "step"):
                            self.assertIn("position_m", n["state"])
                            self.assertEqual(cap["frame"], "hand" if n["role"] == "finger" else "body")
                        if op == "rotate":
                            self.assertIn("orientation_xyzw", n["state"])
                        if op == "step":
                            self.assertIn("contact", n["state"])
                        if op == "curl":
                            self.assertLessEqual(cap["min_fraction"], cap["max_fraction"])
                        if op == "step" or n["role"] in ("shin", "torso"):
                            self.assertEqual(cap["locks"], ["body"])

    def test_bilingual_examples(self):
        for language in ("rcl", "bash"):
            self.assertEqual(blocks("README.md", language), blocks("README.zh-CN.md", language))

    def test_documented_scripts(self):
        for name in ("README.md", "docs/LEGACY.zh-CN.md", "docs/HUMANOID.md", "docs/AGENT.md", "docs/MOCK.md"):
            sources = blocks(name, "rcl")
            self.assertTrue(sources)
            for source in sources:
                with self.subTest(source=source):
                    if compile_rcl(source)["profile"] == "humanoid/0.2":
                        continue  # Exercised in the optional physics tests.
                    robot = MockRobot(support="right" if ".shin." in source else "both")
                    result = robot.run("test", robot.observe()["snapshot"], source)
                    self.assertEqual(result["status"], "succeeded")
                    if name == "docs/MOCK.md":
                        self.assertEqual(result["elapsed_ms"], 950)

    def test_documented_json(self):
        program, failure = [json.loads(block) for block in blocks("docs/LEGACY.zh-CN.md", "json")]
        self.assertEqual(program, compile_rcl(blocks("docs/LEGACY.zh-CN.md", "rcl")[0]))
        robot = MockRobot(gain=0.9)
        result = robot.run("lift", robot.observe()["snapshot"],
                           'rcl("humanoid/0.1").left.hand.move(up,8cm,body,700ms)')
        self.assertEqual(result, {**failure, "before": result["before"], "after": result["after"]})
        node = json.loads(blocks("docs/HUMANOID.md", "json")[0])
        self.assertIn(node, robot.observe()["nodes"])

    def test_compact_tree(self):
        command = [sys.executable, "-m", "rcl", "tree"]
        text = subprocess.check_output(command, cwd=ROOT, text=True)
        self.assertEqual(text.count("frame=hand"), 1)
        self.assertIn("left.shin (shin) move[disabled:SUPPORT_LOCKED]", text)
        self.assertIn("locks=body", text)
        for label in re.findall(r"[a-z]+#([0-9]+)", text):
            self.assertIn(f"\n#{label} ", text)
        raw = subprocess.check_output([*command, "--json"], cwd=ROOT)
        self.assertEqual(json.loads(raw)["profile"], "humanoid/0.1")

    def test_cli(self):
        for cmd, status, code in [
            (["check", "examples/greet.rcl"], "valid", 0),
            (["run", "examples/finger.rcl", "--model", "grip"], "rejected", 2),
            (["run", "examples/greet.rcl", "--gain", "0.9"], "failed", 3),
        ]:
            process = subprocess.run([sys.executable, "-m", "rcl", *cmd], cwd=ROOT,
                                     text=True, capture_output=True)
            self.assertEqual(process.returncode, code, process.stderr)
            self.assertEqual(json.loads(process.stdout)["status"], status)


@unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema 4.10+")
class SchemaTests(unittest.TestCase):
    def validator(self, name):
        schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema)

    def test_tree_schema(self):
        validator = self.validator("tree")
        for model in MODELS:
            for support in SUPPORTS:
                tree = MockRobot(model, support).observe()
                validator.validate(tree)
        tree["nodes"][1]["actions"]["rotate"]["enabled"] = False
        self.assertFalse(validator.is_valid(tree))  # Missing disable reason.

    def test_program_schema(self):
        validator = self.validator("program")
        for path in (ROOT / "examples").rglob("*.rcl"):
            program = compile_rcl(path.read_text(encoding="utf-8"))
            validator.validate(program)
            program["steps"][0]["do"][0]["torque"] = 42
            self.assertFalse(validator.is_valid(program))
