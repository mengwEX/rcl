"""Native two-hand policy integration. Shared root lock and side-specific measurements."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from integrations.rua.contact import hands, hands_study
from integrations.rua.contact.hands_calibration import ROOT, read, verify
from integrations.rua.contact.parking import select
from rcl.compact import COMPACT
from rcl.sim.calibration import push_settings

from .test_physics import ENABLED

DEMOS = Path(__file__).resolve().parents[1]/"examples/sim"


def settings(robot, filename=None):
    return SimpleNamespace(robot=robot, two_hands=DEMOS/(filename or f"hands-{robot}.json"),
                           task="push", sweep_calibration=None, compensate=False)


class CalibrationTests(unittest.TestCase):
    def test_uncommanded_contact_does_not_earn_chosen_hand_credit(self):
        outcome = dict(passed=True, started_in_goal=False, hand_contact_ticks=8, dropped=False,
                       left_contact_ticks=0, right_contact_ticks=8)
        report = dict(action=dict(target="left.hand"))
        row = dict(outcome=outcome, turns=[dict(receipt=dict(episode=outcome, reports=[report]))])
        self.assertFalse(hands.selection(row)["matched_win"])
        report["action"]["target"] = "right.hand"
        self.assertTrue(hands.selection(row)["matched_win"])
        outcome["dropped"] = True
        self.assertFalse(hands.selection(row)["matched_win"])

    def test_first_call_and_no_answer_in_menu(self):
        row = next(iter(read(ROOT/"push-development.jsonl.gz")))["record"]
        tree = row["turns"][0]["tree"]
        menu = dict(calls={k+".hand.sweep": dict(ms=3300) for k in ("left", "right")})
        text = hands.instruction(15000)
        a = json.loads(hands.message(tree, menu, text, []))
        b = json.loads(hands.message(tree, menu, text, [], reverse=True))
        self.assertEqual(a["calls"][:2], b["calls"][:2][::-1])
        self.assertNotIn("goal_minus_box_in_body_mm", a)
        self.assertNotIn("seed", a)
        self.assertEqual(set(a["hands_mm"]), {"left.hand", "right.hand"})
        self.assertEqual(len(a["calls"]), 3)
        tree["scene"]["remaining_ms"] = 1000
        self.assertEqual(json.loads(hands.message(tree, menu, text, []))["calls"],
                         [{"call": "wait_ms(1000)", "ms": 1000}])
        self.assertTrue(set(hands_study.DEVELOP).isdisjoint(hands_study.TEST))

    def test_literal_choices_and_path_estimates_remain_in_the_requested_order(self):
        from rcl.compact import catalog
        record = next(x["row"] for x in read(ROOT/"hands-development.jsonl.gz") if x["method"] == "parked")
        tree = record["turns"][0]["tree"]
        menu = catalog(tree)
        for method in ("lines", "paths"):
            decisions = []
            for suffix in ("", "_reverse"):
                text, _, build = hands.interface(record["seed"], method+suffix)
                state, calls = build(tree, menu, text, []).split("\nRCL\n")
                decisions.append(calls.splitlines())
                info = json.loads(state)
                self.assertNotIn("calls", info)
                if method == "paths":
                    self.assertEqual(set(info["previews"]), {"left", "right"})
                    for key, v in info["previews"].items():
                        self.assertEqual(set(v), {"approach_mm"})
                        self.assertEqual(v, hands.estimate(f"{key}.hand.sweep(box,goal)", tree))
                else:
                    self.assertNotIn("previews", info)
            self.assertEqual(decisions[0][:2], decisions[1][:2][::-1])
            self.assertEqual(decisions[0][-1], "wait_ms(10000)")

    def test_calibration_is_bound_to_policy(self):
        profiles = verify(list(read(ROOT/"hands-calibration.jsonl.gz")))["profiles"]
        selected = select(list(read(ROOT/"parking.jsonl.gz")), profiles)
        for name in ("h1", "h1hand"):
            args = settings(name)
            self.assertEqual(selected["profiles"][name], json.loads(args.two_hands.read_text()))
            self.assertTrue(push_settings(args)["two_hands"])
            self.assertEqual(push_settings(args)["sweep"], profiles[name])
            for wrong in ("sweep-"+name+".json", "hands-h1hand.json" if name == "h1" else "hands-h1.json"):
                with self.assertRaises(ValueError):
                    push_settings(settings(name, wrong))
            for key, value in [("task", "stand"), ("compensate", True), ("sweep_calibration", "both")]:
                invalid = settings(name)
                setattr(invalid, key, value)
                with self.assertRaises(ValueError):
                    push_settings(invalid)


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh")
class HandTests(unittest.TestCase):
    def test_measured_side_and_body_lock(self):
        from rcl.sim import Humanoid
        for robot in ("h1", "h1hand"):
            args = settings(robot)
            with Humanoid("push", robot, 9000, **push_settings(args)) as sim:
                t = sim.observe()["snapshot"]
                self.assertIn("right.hand.sweep", sim.catalog()["calls"])
                pair = "parallel(left.hand.move_mm(up,10),right.hand.move_mm(up,10))"
                self.assertEqual(sim.check(t, pair, syntax=COMPACT)["status"], "rejected")
                self.assertEqual(sim.episode.ticks, 0)
                raw = (DEMOS/"right-sweep.rclc").read_text()
                r = sim.run("stroke", t, raw, syntax=COMPACT)
                self.assertGreater(r["elapsed_ms"], 0)
                last = r["reports"][0]["measurements"][-1]["actual_m"]
                self.assertEqual(last, sim.observe()["scene"]["sites"]["right.hand"]["position_m"])
                self.assertNotEqual(last, sim.observe()["scene"]["sites"]["left.hand"]["position_m"])
                e = r["episode"]
                self.assertLessEqual(e["hand_contact_ticks"], e["left_contact_ticks"]+e["right_contact_ticks"])
                self.assertGreaterEqual(e["hand_contact_ticks"], max(e["left_contact_ticks"], e["right_contact_ticks"]))
                self.assertEqual(sim.run("stroke", t, raw, syntax=COMPACT), r)
            with Humanoid("push", robot, 9000) as sim:
                self.assertNotIn("right.hand.reach", sim.catalog()["calls"])
                self.assertNotIn("right_contact_ticks", sim.episode.summary())
