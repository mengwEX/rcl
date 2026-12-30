"""The offline comparison view contains unaltered model calls and the same per-seed counts."""

import json
import unittest

from integrations.rua import inspector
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
