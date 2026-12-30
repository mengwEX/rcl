"""Development invariants and evidence boundaries, without simulator dependencies."""

import json
import unittest
from copy import deepcopy

from integrations.rua import agreement, grouping, regression, report
from rcl import MockRobot, RCLError
from rcl.compact import expand


class EvidenceTests(unittest.TestCase):
    def test_development_regression_is_reproducible(self):
        fresh = regression.development(report.HERE)
        self.assertEqual(fresh, json.loads((report.HERE/"development.json").read_text()))
        self.assertEqual(fresh["parser"]["preserved"], 24)
        self.assertEqual(fresh["parser"]["episodes_lost"], 0)
        self.assertTrue(all("\n" in row["source"] for row in fresh["parser"]["changes"]))

    def test_compare_rejects_changed_input_or_program(self):
        row = next(report.read(report.HERE/"lines.jsonl.gz"))
        different = deepcopy(row)
        different["steps"][0]["generation"]["raw"] += " "
        with self.assertRaisesRegex(ValueError, "Changed source"):
            report.verify(different)
        different["steps"][0]["source"] += " "
        with self.assertRaisesRegex(ValueError, "First source changed"):
            regression.compare_parser([row], [different])
        altered = deepcopy(row)
        altered["steps"][0]["check"]["canonical"] += ".wait(40ms)"
        with self.assertRaisesRegex(ValueError, "meaning changed"):
            regression.compare_parser([row], [altered])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            regression.compare_parser([row, row], [row, row])

    def test_independent_transcription_is_blind(self):
        for seed in agreement.SEEDS:
            case = agreement.scenario(seed)
            view = dict(instruction=case["instruction"], draft=case["draft"], check={"status": "valid"})
            role, text = agreement.prompts(view)["independent"]
            self.assertEqual(text, case["instruction"])
            self.assertNotIn(case["draft"], text+role)
            self.assertNotIn(str(seed), text+role)
        rows = list(report.read(report.HERE/"agreement.jsonl.gz"))
        self.assertEqual(report.table(list(agreement.summary(rows))), (report.HERE/"agreement.csv").read_text())

    def test_experiment_never_changes_released_parser(self):
        tree = MockRobot().observe()
        a, b = "left.hand.move_mm(up,45)", "right.hand.move_mm(down,35)"
        with self.assertRaises(RCLError):
            expand(a+" & "+b, tree)
        expected = expand("parallel("+a+","+b+")", tree)
        self.assertEqual(grouping.Infix(a+" & "+b, tree).program(), expected)
        for separator in ["&&", "&\n", "\n&", " & & "]:
            with self.subTest(separator=separator), self.assertRaises(RCLError):
                grouping.Infix(a+separator+b, tree).program()
        rows = list(report.read(report.HERE/"grouping.jsonl.gz"))
        self.assertEqual(report.table(list(grouping.summary(rows))), (report.HERE/"grouping.csv").read_text())

    def test_agent_plan_is_unscored(self):
        data = json.loads((report.HERE.parent/"robodojo/agent-plan.json").read_text())
        self.assertEqual(set(data["dimensions"]), {"generalization", "long-horizon", "precision", "memory"})
        self.assertEqual(data["counts"]["PASS"], 0)
        self.assertEqual(len({row["task"] for row in data["cases"]}), 46)
        self.assertTrue(all(row["status"] == "DRY_RUN" for row in data["cases"]))
