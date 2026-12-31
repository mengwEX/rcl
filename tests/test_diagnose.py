"""Count problems once per eligible development episode and distinguish retries from task success."""

import shlex
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from integrations.rua import diagnose
from integrations.rua.switch import demonstrations


def turn(raw, **kwargs):
    return dict(generation=dict(raw=raw), tree=dict(scene=dict(tick=17, tick_ms=20)), **kwargs)


class DiagnoseTests(unittest.TestCase):
    def test_identical_answer_does_not_prove_an_identical_prompt(self):
        a = turn("x", check=dict(status="rejected", error=dict(code="LIMIT")), role="r", rgb="f", user_sha256="u")
        b = dict(a, role_sha256=a["role"])
        del b["role"]
        self.assertEqual(diagnose.repeated_input(a, b), "same_input")
        self.assertEqual(diagnose.repeated_input(a, dict(b, role_sha256="new")), "changed_input")
        del b["role_sha256"]
        self.assertEqual(diagnose.repeated_input(a, b), "unknown_input")
        self.assertEqual(diagnose.repeated_input(a, dict(b, rgb="new")), "changed_input")
        c = dict(b, user_sha256="reply")
        data = [(None, None, None, i, dict(turns=[a, t])) for i, t in enumerate([a, b, c])]
        with patch.object(diagnose.records, "STUDIES", ("lookup", "approach")), \
                patch.object(diagnose.records, "cases", return_value=data) as calls, \
                patch.object(diagnose, "assess", return_value=SimpleNamespace(eligible=True, strict=False)):
            study, total = diagnose.overview()
        calls.assert_called_once_with("lookup", diagnose.HERE, development=True)
        self.assertEqual(total["repeated"], 3)
        self.assertEqual([study[k] for k in ("changed_input", "same_input", "unknown_input")], [1, 1, 1])

    def test_lookup_is_development_only(self):
        original = diagnose.records.cases
        with patch.object(diagnose.records, "cases", wraps=original) as calls:
            report = diagnose.report("lookup")
            calls.assert_called_once_with("lookup", diagnose.HERE, development=True)
        block, = report["groups"]
        self.assertEqual(block["after_rejection"], dict(repeated=29, changed_rejected=11, changed_not_rejected=1))
        self.assertEqual(block["counts"]["strict"], 21)
        self.assertEqual(block["counts"]["advanced_and_strict"], 1)
        error = block["first"][0]
        self.assertEqual((error["code"], error["episodes"], error["example_ms"]), ("ARITY", 34, 6800))
        self.assertIn("--development", shlex.split(error["example"]))
        self.assertIn("43520/0", diagnose.render(report))

    def test_first_problem_and_first_rejection_can_differ(self):
        turns = [turn("a", receipt=dict(status="failed", error=dict(code="LIMIT"))),
                 turn("b", check=dict(status="rejected", error=dict(code="SYNTAX")))]
        self.assertEqual(diagnose.inspect(turns), (("failed", "LIMIT", 1, 340), "no_next_reply", False))
        turns.append(turn("c", result=dict(status="succeeded", legs=[dict(receipt=dict(elapsed_ms=40))])))
        self.assertEqual(diagnose.inspect(turns), (("failed", "LIMIT", 1, 340), "changed_not_rejected", True))

    def test_rule_mismatch_is_visible_even_when_physics_passes(self):
        old, = diagnose.report("rows", method="map_rows_back")["groups"]
        self.assertEqual(old["counts"]["strict"], 25)
        self.assertEqual(old["symptoms"]["passed_with_wrong_rule"], 21)
        self.assertIn("43520/0", old["examples"]["passed_with_wrong_rule"])
        result = diagnose.report("frames", method="per_frame_back")
        new, = result["groups"]
        self.assertEqual(new["counts"]["strict"], 42)
        self.assertEqual(new["symptoms"]["passed_with_wrong_rule"], 5)
        self.assertEqual(new["symptoms"]["failed_with_exact_rule"], 1)
        self.assertIn("43530/3", diagnose.render(result))
        self.assertIn("--development", shlex.split(new["examples"]["failed_with_exact_rule"]))

    def test_physical_success_alone_does_not_make_a_demonstration(self):
        row = next(r for m, _, _, key, r in diagnose.records.cases("rows", development=True)
                   if key == "43520/0" and m == "map_rows_back")
        self.assertTrue(row["outcome"]["strict"])
        self.assertEqual(demonstrations.screen("rows", [row]), {"reasons": ["rule"]})
        result, = demonstrations.derive("frames")["groups"]
        self.assertEqual(result["executions_per_start"], 8)
        self.assertEqual([v["seed"] for v in result["samples"]], [43525, 43528])
        self.assertEqual(result["covered"], 1)
        self.assertEqual(len(result["missing"]), 7)
        self.assertFalse(result["coverage_complete"])
        self.assertEqual(len(result["rejected"])+len(result["samples"]), result["starts"])

    def test_success_with_an_error_is_not_necessarily_a_recovery(self):
        blocked = turn("x", check=dict(status="rejected", error=dict(code="SYNTAX")))
        status = diagnose.inspect([blocked, blocked])
        score = SimpleNamespace(eligible=True, primary=True, strict=True, incident=False)
        row = (42, score, *status, [])
        data = [row, (43, SimpleNamespace(eligible=False), *status, ["wall"])]
        block = diagnose.group("fetch", "card", "pick", "", data)
        self.assertEqual((block["counts"]["strict_with_rejection"], block["counts"]["advanced_and_strict"]), (1, 0))
        self.assertEqual(block["after_rejection"], {"repeated": 1})
        self.assertEqual((block["excluded"], block["symptoms"]), (1, {}))

    def test_no_confirmation_fallback(self):
        with self.assertRaisesRegex(ValueError, "No live development"):
            diagnose.report("approach")
        with self.assertRaisesRegex(ValueError, "No matching"):
            diagnose.report("lookup", context="unknown")
        with self.assertRaisesRegex(ValueError, "Unclassified"):
            diagnose.inspect([turn("x", result=dict(status="unknown"))])
