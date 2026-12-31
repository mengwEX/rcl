"""A different name for a point may never alter a transport action."""

import importlib.util
import unittest
from copy import deepcopy

from integrations.rua import records
from integrations.rua.plan import execute
from integrations.rua.tabletop import (
    alias_audit,
    equivalent,
    shared,
    spelling,
    transfers,
)
from integrations.rua.tabletop.trials import LIMIT

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco", "PIL"))
RAW = "tool.apply(transfer,@red,@blue,p,q)"
LISTED = "tool.apply(transfer,@red,@blue,@red,@blue)"


class EquivalentTests(unittest.TestCase):
    def test_a_wider_menu_can_match_a_real_but_unwanted_destination(self):
        examples = {}
        for method, task, _, key, row in records.cases("spelling", development=True):
            if method == "all_tags" and task == "match" and key in (41605, 41626):
                examples[key] = row
                if len(examples) == 2:
                    break
        self.assertEqual(alias_audit.match(examples[41605]),
                         ("tool.apply(transfer,@blue,@red,@blue,@red)", True))
        wrong = examples[41626]
        self.assertEqual(alias_audit.match(wrong), ("tool.apply(transfer,@blue,@red,@blue,base)", False))
        wrong["turns"][0]["user_sha256"] = ""
        with self.assertRaisesRegex(ValueError, "Different offer"):
            alias_audit.match(wrong)

    def test_receiver_never_selects_the_nearest_row(self):
        *_, r = next(records.cases("reselect", development=True))
        tree = r["turns"][0]["tree"]

        def refused(raw, method):
            def fail(*_):
                self.fail("Unlisted transfer reached transport")
            return execute(transfers.flow(raw, tree, LIMIT, method, 0), fail)

        self.assertEqual(r["seed"], 41600)
        for a, b in equivalent.PAIRS:
            fields = tree, r["instruction"], [], LIMIT
            self.assertEqual(transfers.prompt(*fields, a), transfers.prompt(*fields, b))
            self.assertIn(LISTED, spelling.offers(tree, LIMIT, a))
            self.assertEqual(refused(RAW, a)["error"]["code"], "NO_CHOICE")
            for bad in (RAW.replace("p,q", "q,p"), RAW.replace("p,q", "p,p"), RAW.replace("red", "green"),
                        RAW.replace("p,q", "p"), RAW+"\nwait_remaining()", "wait_ms(1)"):
                self.assertEqual(refused(bad, a), refused(bad, b))

    @unittest.skipUnless(FETCH, "Install the Fetch simulator")
    def test_twelve_episodes_with_one_known_alias_per_order(self):
        from integrations.rua.tabletop.camera import camera
        from integrations.rua.tabletop.world import World

        groups = {k: [] for k in equivalent.ARMS}
        world = World()
        with camera(world) as render:
            for method, group in groups.items():
                for task in shared.TASKS:
                    source = RAW if task == "match" else f"tool.apply({task},@red,@blue,base)"
                    expected = [source, source if task == "match" and method not in spelling.BY_ID
                                else "wait_remaining()"]

                    def act(role, text, png):
                        return dict(raw=expected.pop(0), input_tokens=1, output_tokens=1, seconds=0.1)

                    group.append(transfers.episode(world, render, act, task, 41600, method, True, shared=True))
                    self.assertFalse(expected)
        policy = dict(test=[41600], arms={k: k for k in groups}, minimum_new=2)
        _, ledger = equivalent.report(groups, policy, equivalent.PAIRS)
        self.assertEqual(ledger["gate"]["gained"], [41600])
        self.assertFalse(ledger["gate"]["supported"])
        for a, b in equivalent.PAIRS:
            part = ledger["effects"][b]
            self.assertTrue(part["passed"])
            action, = part["actions"]
            edit, = action["edits"]
            self.assertEqual((edit["raw"], edit["listed"]), (RAW, LISTED))
            self.assertEqual(edit["bound"], "tool.transfer(b,p)\ntool.transfer(a,q)")
            changed = deepcopy(groups[b])
            changed[0]["turns"][0]["generation"]["raw"] = RAW.replace("p,q", "q,p")
            with self.assertRaisesRegex(ValueError, "Changed resolved"):
                equivalent.compare(groups[a], changed)
            changed = deepcopy(groups[b])
            changed[0]["turns"][0]["user_sha256"] = "a"*64
            self.assertEqual(equivalent.compare(groups[a], changed)["drift"], [[41600, "match"]])
