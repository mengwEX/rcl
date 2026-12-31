"""One trace must identify the intended branch, controller, task and language."""

import unittest
from unittest.mock import patch

from integrations.rua import case


class CaseTests(unittest.TestCase):
    def test_ambiguous_query_offers_exact_choices(self):
        rows = [("x", "h1", "", f"5/{k}", dict(seed=5)) for k in range(3)]
        with patch.object(case.records, "cases", return_value=rows):
            with self.assertRaisesRegex(ValueError, "5/2 --method x --context h1"):
                case.select("cue", "5")
            with self.assertRaisesRegex(ValueError, "No match"):
                case.select("cue", "5/2", context="h1hand")
            self.assertEqual(case.select("cue", "5/1"), rows[1])
            rows.append(rows[1])
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                case.select("cue", "5/1")

    def test_inspect_a_rejected_program_without_a_simulator(self):
        selected = case.select("recall", "43520/0", method="channels", development=True)
        detail = case.details("recall", selected)
        self.assertIn("Target holds (ms) [400, 1000, 1000, 1000]", detail)
        self.assertEqual(detail.count("rejected  SYNTAX"), 2)
        self.assertIn(r"1 400\n2 1000", detail)
        self.assertNotIn("executed", detail)
        with self.assertRaisesRegex(ValueError, "No live development"):
            case.select("approach", "1", development=True)

    def test_singleton_batch_has_no_other_language_or_generation(self):
        selected = case.select("refined", "23100", method="menu", language="zh")
        verify, job = case.job("refined", selected[0], selected[-1], False)
        self.assertEqual(verify.__name__, "replay")
        self.assertEqual((job[0], job[1], job[3:]), ("pick", [selected[-1]], ("menu", [], True)))
        self.assertEqual(selected[-1]["language"], "zh")

    def test_next_instruction_only_shown_after_measured_release(self):
        selected = case.select("updates", "46087", method="resume", context="stop", development=True)
        row = selected[-1]
        detail = case.details("updates", selected)
        first, second = row["instruction"].split("\n")
        self.assertIn(first, detail)
        self.assertIn("[Update at 2280 ms] "+second, detail)
        self.assertLess(detail.index("executed 'tool.place(base)'"), detail.index(second))
        self.assertIn("tool.resume(stack) | tool.resume(swap) | wait_remaining()", detail)
        self.assertIn("Movement after stop request  yes", detail)
        withheld = dict(row, turns=row["turns"][:1])
        preview = case.details("updates", (*selected[:-1], withheld))
        self.assertNotIn(second, preview)
        self.assertIn("never reached", preview)
        row["turns"][1]["user_sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "Changed follow-up"):
            case.details("updates", selected)

    def test_wording_check_is_separate_from_registered_splits(self):
        self.assertIn("followup", case.records.CASE_STUDIES)
        self.assertNotIn("followup", case.records.STUDIES)
        with self.assertRaisesRegex(ValueError, "No live development"):
            case.select("followup", "51200", development=True)

    def test_cli_request_cannot_choose_an_arbitrary_file(self):
        with self.assertRaisesRegex(ValueError, "Unknown comparison"):
            case.select("../elsewhere", "1")
        with self.assertRaisesRegex(ValueError, "numeric"):
            case.select("push", "1/2/3")
