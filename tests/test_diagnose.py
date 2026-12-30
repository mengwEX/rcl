"""Count problems once per eligible development episode and distinguish retries from task success."""

import shlex
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from integrations.rua import diagnose


def turn(raw, **kwargs):
    return dict(generation=dict(raw=raw), tree=dict(scene=dict(tick=17, tick_ms=20)), **kwargs)


class DiagnoseTests(unittest.TestCase):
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
