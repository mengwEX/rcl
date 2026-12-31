"""A finite series must use a new image and a complete receipt after each release."""

import unittest
from copy import deepcopy
from itertools import product

from integrations.rua import records
from integrations.rua.switch.guides import readings
from rcl import RCLError, memory, scan

RULE = "scan(2,left,right,red,1000,blue,400)"


def channels(turn):
    return memory.channels(turn["tree"], dict(zip(("left", "right"), readings(turn["light_sample"]))),
                           rgb=turn["rgb"])


class ScanTests(unittest.TestCase):
    def setUp(self):
        _, _, _, _, row = next(x for x in records.cases("timers", development=True) if x[0] == "remaining")
        self.a, self.b, self.c = row["turns"]
        self.tree = self.a["tree"]
        self.next = self.b["tree"]
        self.offer = scan.offer(self.tree, "left.hand.press_ms", "lever", 2, ("left", "right"), ("red", "blue"), 2)
        self.plan = self.offer.prepare(RULE, self.tree)

    def advance(self, receipt, after=None):
        return self.plan.advance(self.tree, channels(self.a), "rua-0", receipt, after or self.next)

    def test_rule_uses_new_measurements_after_each_release(self):
        self.assertEqual(len(self.offer.choices()), 32)
        for source in self.offer.choices():
            self.offer.prepare(source, self.tree)
        self.assertEqual(self.plan.bind(self.tree, channels(self.a)), "left.hand.press_ms(lever,400,400)")
        plan = self.advance(self.a["receipt"])
        self.assertEqual(plan.remaining, 1)
        self.assertEqual(plan.bind(self.next, channels(self.b)), "left.hand.press_ms(lever,400,1000)")
        with self.assertRaises(RCLError):
            plan.bind(self.next, channels(self.a))
        with self.assertRaises(RCLError):
            plan.advance(self.next, channels(self.b), "rua-0", dict(self.b["receipt"], request_id="rua-0"),
                         self.c["tree"])
        end = plan.advance(self.next, channels(self.b), "rua-1", self.b["receipt"], self.c["tree"])
        self.assertEqual(end.remaining, 0)
        with self.assertRaises(RCLError):
            end.bind(self.c["tree"], channels(self.c))

    def test_reject_a_missing_or_unknown_reading(self):
        for value in (None, "lime"):
            sample = memory.channels(self.tree, dict(left=value, right="red"), rgb=self.a["rgb"])
            with self.assertRaises(RCLError):
                self.plan.bind(self.tree, sample)
        with self.assertRaises(RCLError):
            self.plan.bind(self.tree, memory.channels(self.tree, dict(left="red"), rgb=self.a["rgb"]))

    def test_reject_changed_clock_failed_report_or_missing_contact(self):
        original = self.a["receipt"]
        wrong = deepcopy(original)
        samples = wrong["reports"][0]["contact_samples"]
        samples[:] = [False]*len(samples)
        for receipt in (wrong, dict(original, status="failed"), dict(original, elapsed_ms=1),
                        dict(original, reports=original["reports"][:1]), dict(original, request_id="other")):
            with self.assertRaises(RCLError):
                self.advance(receipt)
        after = deepcopy(self.next)
        after["scene"]["tick"] += 1
        with self.assertRaises(RCLError):
            self.advance(original, after)
        after = deepcopy(self.next)
        after["nodes"][-1]["state"]["switches"]["lever"] = True
        with self.assertRaises(RCLError):
            self.advance(original, after)
        for key in ("snapshot", "scene", "nodes"):
            with self.assertRaises(RCLError):
                self.advance(original, {k: v for k, v in self.next.items() if k != key})

    def test_every_future_duration_must_fit_before_starting(self):
        for bad in ("scan(1,left,right,red,400,blue,40)", RULE.replace("2,", "02,"),
                    RULE.replace("2,", "3,"), RULE.replace("left", "north"), RULE.replace("blue", "red"),
                    RULE+",", RULE+"\nwait_remaining()", RULE.replace("right,", "")):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                self.offer.prepare(bad, self.tree)
        with self.assertRaises(RCLError):
            self.offer.prepare(RULE, self.next)
        short = scan.offer(self.next, "left.hand.press_ms", "lever", 2, ["left", "right"], ["red", "blue"], 2)
        self.assertNotIn(RULE, short.choices())
        with self.assertRaises(RCLError):
            short.prepare(RULE, self.next)
        short.prepare(RULE.replace("2,", "1,"), self.next)

    def test_can_accept_a_program_without_materializing_a_large_menu(self):
        offer = scan.offer(self.tree, "left.hand.press_ms", "lever", 2,
                           tuple("abcdefghi")+("left", "right"), ["red", "blue"], 2)
        with self.assertRaises(RCLError):
            offer.choices()
        self.assertEqual(offer.signature(2)["fields"]["channel1"], list(offer.channels))
        offer.prepare(RULE, self.tree)

    def test_field_signature_preserves_the_exact_programs_and_clock(self):
        for tree in (self.tree, self.next):
            offer = scan.offer(tree, "left.hand.press_ms", "lever", 2, ["left", "right"], ["red", "blue"], 2)
            for n, reverse in product((1, 2), (False, True)):
                rows = [s for s in offer.choices() if s.startswith(f"scan({n},")]
                if not rows:
                    with self.assertRaises(RCLError):
                        offer.signature(n)
                    continue
                signature = offer.signature(n, reverse=reverse)
                fields = signature["fields"]
                expanded = [signature["template"].format(**dict(zip(fields, values)))
                            for values in product(*fields.values())]
                self.assertEqual(expanded, rows[::-1] if reverse else rows)
                fields["channel1"].clear()
                self.assertTrue(fields["channel2"])
                self.assertTrue(offer.signature(n)["fields"]["channel1"])
        for n in (0, True, 3, 2.0):
            with self.assertRaises(RCLError):
                self.offer.signature(n)
        with self.assertRaises(RCLError):
            self.offer.signature(2, reverse=1)
