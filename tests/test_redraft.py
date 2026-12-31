"""An offline draft budget must never turn an abandoned action into an improvement."""

import unittest
from unittest.mock import patch

from integrations.rua import redraft


def turn(status="rejected", **kwargs):
    values = dict(tree=dict(profile="contact_arm/0.2", snapshot="a"), rgb="same",
                  generation=dict(input_tokens=10, output_tokens=3))
    if not kwargs.keys() & {"result", "receipt"}:
        values["check"] = dict(status=status, error={"code": "BATCH"})
    return dict(values, **kwargs)


def sample(seed=1, tail=None):
    return redraft.extract(dict(seed=seed, turns=[turn(), *(tail or [turn()])]), False, ("test", str(seed)))


class RedraftTests(unittest.TestCase):
    def test_support_is_per_seed_even_when_the_camera_or_language_changes(self):
        rows = [sample(i) for i in range(redraft.SUPPORT)]
        self.assertEqual(redraft.learn(rows[:-1]*3, 1), [])
        rule, = redraft.learn(rows*3, 1)
        self.assertEqual(rule, dict(key=["BATCH"], seeds=12, episodes=36))
        rows.append(sample(1, [turn("remembered")]))
        self.assertEqual(redraft.learn(rows, 1), [])
        self.assertEqual(redraft.learn(rows, 4), [])

    def test_lookup_knows_only_the_prefix_and_cannot_rewrite_a_run(self):
        self.assertEqual(redraft.key([turn()]), ("BATCH", "contact_arm/0.2", "check", "opening"))
        rejected = dict(status="rejected", error=dict(code="SYNTAX"), legs=[])
        self.assertEqual(redraft.key([turn("succeeded"), turn(result=rejected)]),
                         ("SYNTAX", "contact_arm/0.2", "result", "later"))
        for t in [turn("failed"), turn("interrupted"), turn(result=dict(rejected, legs=[{}])),
                  turn(result=dict(rejected, elapsed_ms=0)), turn(receipt=rejected),
                  turn(result=dict(rejected, error=dict(code="STALE"))), turn(cost={"receipt": {}})]:
            self.assertIsNone(redraft.key([t]))
            self.assertIsNone(redraft.key([t, turn()]))
        self.assertIsNone(redraft.key([turn(), turn()]))

    def test_discarded_work_is_a_veto_even_without_a_pass(self):
        rows = [sample(i) for i in range(12)]
        policy = dict(code=redraft.learn(rows, 1), scoped=redraft.learn(rows, 4))
        cases = [sample(15, [turn(), turn()]), sample(16, [dict(turn(), rgb="other")]),
                 sample(17, [turn("remembered")]),
                 sample(18, [turn(result=dict(status="failed", legs=[{"receipt": {"elapsed_ms": 20}}]))]),
                 sample(19, [turn(receipt=dict(status="succeeded", elapsed_ms=40))]),
                 sample(20, [turn(cost=dict(receipt=dict(elapsed_ms=600)))])]
        self.assertTrue(redraft.screen(redraft.compare(cases[:1], policy)[0]["scoped"]))
        counts, contrary = redraft.compare(cases, policy)
        self.assertEqual(len(contrary), 5)
        for result in counts.values():
            self.assertEqual(result["followups"], 7)
            self.assertEqual(result["contrary"], 5)
            self.assertEqual(result["advanced"], 3)
            self.assertEqual(result["avoidable_calls"], 2)
            self.assertEqual(result["avoidable_input"], 20)
            self.assertEqual(result["avoidable_output"], 6)
            self.assertFalse(redraft.screen(result))
        self.assertFalse(redraft.screen(dict(contrary=0, avoidable_calls=0, followups=0)))
        self.assertTrue(redraft.screen(dict(contrary=0, avoidable_calls=1, followups=10)))
        self.assertFalse(redraft.screen(dict(contrary=0, avoidable_calls=1, followups=11)))

    def test_fit_does_not_open_comparison_trials(self):
        with patch.object(redraft, "collect", return_value=([], {})) as collect, patch.object(redraft.inventory, "digest"):
            policy = redraft.fit()
        self.assertEqual(43, len(collect.call_args_list))
        self.assertTrue(all(call.args[2] is True for call in collect.call_args_list))
        self.assertEqual(len(policy["test"]), 36)
        self.assertFalse(redraft.EXCLUDE.intersection(policy["test"]))
        self.assertIn("approach", policy["test"])
        self.assertNotIn("approach", policy["sources"])

    def test_policy_cannot_select_a_more_specific_but_unseen_context(self):
        policy = dict(code=[dict(key=["BATCH"])], scoped=[dict(key=list(redraft.key([turn()])))])
        self.assertFalse(redraft.suggested(None, policy))
        self.assertEqual(redraft.suggested(redraft.key([turn()]), policy), list(redraft.METHODS))
        self.assertEqual(redraft.suggested(redraft.key([turn("succeeded"), turn()]), policy), ["all", "code"])
