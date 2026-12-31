"""The offline comparison view contains unaltered model calls and the same per-seed counts."""

import json
import unittest

from integrations.rua import inspector, orders, records
from integrations.rua.contact.evidence import ROOT
from integrations.rua.report import read


class InspectorTests(unittest.TestCase):
    def test_every_push_turn_maps_back_to_source(self):
        data = inspector.dataset(("push",))
        self.assertEqual(data["episodes"], 640)
        groups = {g["context"]: g for g in data["groups"]}
        self.assertEqual(set(groups), {"h1hand", "h1"})
        for item in read(ROOT/"push.jsonl.gz"):
            row = item["record"]
            seed = row["seed"]
            block = groups[row["robot"]]
            self.assertEqual(data["text"][block["seeds"][seed]], row["instruction"])
            score, calls = block["arms"][item["method"]][seed]
            self.assertEqual(score[0], int(not row["outcome"]["started_in_goal"]))
            self.assertEqual([data["text"][c[0]] for c in calls], [t["generation"]["raw"] for t in row["turns"]])

    def test_untrusted_text_stays_in_the_evidence_field(self):
        value = dict(text=['</script><script>bad()</script> & "中文"'])
        page = inspector.render(value)
        body = page.split('id="evidence">')[1].split("</script>")[0]
        self.assertNotIn("<", body)
        self.assertEqual(json.loads(body), value)
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("fetch(", page)

    def test_lights_are_bound_to_the_measured_frame(self):
        example = next(iter(read(ROOT/"timers-development.jsonl.gz")))["rows"][0]
        score, calls = inspector.summarize("timers", example, str)
        self.assertEqual(score[2:4], [[400, 400, 400, 1000], [420, 400, 400, 1000]])
        self.assertEqual(calls[0][6:], [None, ["blue", "blue"]])
        example["turns"][0]["light_sample"]["rgb"] = "another frame"
        with self.assertRaisesRegex(ValueError, "image disagree"):
            inspector.summarize("timers", example, str)

    def test_whole_resets_require_every_alternative(self):
        for study, size, label in (("timers", 2, "both"), ("recall", 4, "complete_sets")):
            rows = {f"{s}/{v}": ([1, int(s == 0 or v == 1), [], [], [], 1, 1, 1, 1, 0, 1, []], [])
                    for s in range(2) for v in range(size)}
            facts = inspector.stats(study, rows)
            self.assertEqual((facts["resets"], facts[label], facts["strict"]), (2, 1, size+1))
            del rows["0/0"]
            with self.assertRaisesRegex(ValueError, "Incomplete alternative set"):
                inspector.stats(study, rows)

    def test_three_requests_must_succeed_on_the_same_reset(self):
        blocks = {}
        for i, task in enumerate(("match", "stack", "swap")):
            rows = {s: ([1, 1]+[0]*7+[int(s != i), 0, 1], []) for s in range(4)}
            blocks[task, ""] = dict(seeds=dict.fromkeys(rows), arms=dict(one=rows))
        summary = dict(method="one", episodes=12, strict=12, clean_wait=9, resets=4, all_three=4, all_clean=1)
        inspector.shared_totals("spelling", blocks, [summary])
        self.assertEqual(blocks["swap", ""]["joint"], {"one": 1})
        with self.assertRaisesRegex(ValueError, "CSV mismatch"):
            inspector.shared_totals("spelling", blocks, [dict(summary, all_clean=3)])

    def test_stop_dispatches_are_checked_separately(self):
        blocks = {}
        for task in ("stop", "stack", "swap"):
            rows = {s: ([1, 0]+[0]*10+[int(task == "stop" and s == 2)], []) for s in range(4)}
            blocks[task, ""] = dict(seeds=dict.fromkeys(rows), arms=dict(one=rows))
        summary = dict(method="one", episodes=12, resets=4, stop=0, after_stop=1)
        inspector.shared_totals("updates", blocks, [summary])
        with self.assertRaisesRegex(ValueError, "CSV mismatch"):
            inspector.shared_totals("updates", blocks, [dict(summary, after_stop=0)])

    def test_both_orders_share_a_reset_across_three_requests(self):
        keys = {(context, ""): {} for context in records.tabletop_tasks("updates")}
        data = orders.collect("updates", inspector.HERE, True, orders.PAIRS["updates"])
        inspector.paired_orders("updates", data, keys)
        for block in keys.values():
            pairs = block["orders"]
            self.assertEqual(pairs["tail"]["other"], "tail_back")
            self.assertEqual(pairs["tail"]["requires"], "clean_wait")
            self.assertEqual(len(pairs["tail"]["both"]), 1)
            self.assertEqual(len(pairs["resume"]["both"]), 16)
            self.assertEqual(pairs["resume"]["both"], pairs["resume_back"]["both"])
        del data["all", ""]["tail_back"]
        with self.assertRaisesRegex(ValueError, "Unpaired order"):
            inspector.paired_orders("updates", data, keys)
