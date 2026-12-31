"""A new input format is visible only after a rejection in the live RUA loop."""

import csv
import json
import unittest

from integrations.rua import reconsider, records
from integrations.rua.plan import execute
from integrations.rua.switch import numbered, remap_study
from integrations.rua.tabletop import reselect_study, retarget, shared, transfers


class CorrectionTests(unittest.TestCase):
    def test_remap_does_not_encode_the_instruction(self):
        *_, r = next(records.cases("lookup", development=True))
        previous = r["turns"][:2]
        first, rejected, current = r["turns"][:3]
        tree, sample = current["tree"], current["light_sample"]
        result = "left.hand.press_ms(lever,1000,1000)"
        for m in reconsider.ALL:
            for t, prior in ((first, []), (rejected, [first])):
                args = (t["tree"], "same", [])
                kwargs = dict(sample=t["light_sample"], previous=prior)
                self.assertEqual(numbered.prompt(*args, m, **kwargs), numbered.prompt(*args, "slot_map", **kwargs))
            def menu(text):
                _, user = numbered.prompt(tree, text, [], m, sample, previous)
                return json.loads(user)["fields"]
            self.assertEqual(menu("press"), menu("an unrelated request"))
            target = ["1 first.right", "2 second.left", "red 1000", "blue 400"]
            if reconsider.literal(m):
                raw = "\n".join(target)
            else:
                ids = [next(k for k, val in row.items() if val == want)
                       for row, want in zip(menu("press"), target)]
                raw = "select("+",".join(ids)+")"
            source, issue, binding = numbered.bind(tree, m, raw, sample, previous)
            self.assertEqual((source, issue), (result, None))
            self.assertEqual(binding["form"]["repair_source"], "\n".join(target))
            self.assertEqual(binding["form"]["repair_fields"], menu("press"))
            _, issue, _ = numbered.bind(tree, m, "select(1)", sample, previous)
            self.assertEqual(issue["status"], "rejected")
            failed = dict(tree=tree, check=issue)
            self.assertIsNone(numbered.correction(tree, [*previous, failed],
                              numbered.mapping(tree, sample, previous), m))

    def test_table_repair_keeps_the_original_menu_and_cannot_dispatch_an_invalid_answer(self):
        *_, row = next(records.cases("prefixes", development=True))
        prior = [row["turns"][0]]
        self.assertEqual(prior[0]["result"]["error"]["code"], "NO_CHOICE")
        tree = prior[0]["tree"]
        original = transfers.prompt(tree, "hello", [], 16, "semantic")
        calls = json.loads(original[1])["available_calls"]
        for m in reconsider.ALL:
            self.assertEqual(transfers.prompt(tree, "hello", [], 16, m), original)
            role, prompt = transfers.prompt(tree, "hello", [], 16, m, prior)
            values, = json.loads(prompt)["fields"]
            order = values if reconsider.literal(m) else list(values.values())
            self.assertEqual(order, calls[::-1] if m in reconsider.BACK else calls)
            denied = execute(transfers.flow("select(999)", tree, 16, m, 1, prior),
                             lambda *_: self.fail("Invalid index reached a device"))
            self.assertEqual((denied["status"], denied["legs"]), ("rejected", []))
            self.assertIn("rejected", role)

    def test_unchanged_application_is_not_a_repair(self):
        *_, record = next(records.cases("lookup", development=True))
        stats = reconsider.effects([record], [record], table=False)
        self.assertEqual(stats["offered"], 0)
        self.assertEqual(stats["drift"], 0)
        first = record["turns"][0]
        replacement = dict(first, generation=dict(first["generation"], raw="different"))
        changed = dict(record, turns=[replacement]+record["turns"][1:])
        self.assertEqual(reconsider.effects([record], [changed], table=False)["drift"], 1)

    def test_destination_diagnostic_pairs_the_rejected_proposals(self):
        groups = {name: [] for name in reconsider.METHODS}
        for method, task, _, seed, row in records.cases("reselect", development=True):
            if seed == 41600 and task == "match":
                groups[method].append(row)
        _, events = retarget.inspect(groups)
        original, indexed = csv.DictReader(events.splitlines())
        self.assertEqual(original["decision"], "rejected")
        self.assertEqual((indexed["decision"], indexed["moved"], indexed["strict"]), ("SCOPE", "1", "0"))
        with self.assertRaisesRegex(ValueError, "Different rejected proposals"):
            retarget.inspect({"one order": groups["retry_copy"]})
        groups["retry_copy"][0]["turns"][0]["generation"]["raw"] = "different"
        with self.assertRaisesRegex(ValueError, "Different rejected proposals"):
            retarget.inspect(groups)

    def test_frozen_development_screen_avoids_hazards_and_reports_a_failed_screen(self):
        a = dict(strict=10, unstable=0, complete_sets=1, repair_passed=0, drift=0, output_tokens=40)
        b = dict(a, strict=30, unstable=1, repair_passed=20)
        c = dict(a, strict=14, repair_passed=4)
        choices = {"old": a, "retry_copy": b, "retry_select": c}
        self.assertEqual(reconsider.choose(choices, "old", table=False), ("retry_select", True))
        c.update(strict=13, repair_passed=3)
        self.assertEqual(reconsider.choose(choices, "old", table=False), ("retry_select", False))
        self.assertFalse(set(remap_study.TEST) & set(reselect_study.TEST))
        self.assertFalse(set(shared.DEVELOP) & set(reselect_study.TEST))
