"""A shared dispatch time alone cannot verify a simultaneous switch press."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from rcl import RCLError, compile_rcl, press, press_pair
from rcl.adapter import Adapter, Feedback
from rcl.checker import validate
from rcl.compact import COMPACT, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.receipt import verify_success

from .test_contract import Draft202012Validator
from .test_dual import Fixture
from .test_press import CAP

A = "left.tool.press_ms(a,400)"
B = "right.tool.press_ms(b,400)"
PAIR = f"parallel({A},{B})"


def channel(start=6, stop=16):
    return {"active_samples": [start <= i < stop for i in range(31)],
            "contact_samples": [start-1 <= i < stop for i in range(31)]}


def caps(tree):
    return [n["actions"]["press"] for n in tree["nodes"] if "press" in n["actions"]]


class Pair(Fixture):
    def __init__(self):
        super().__init__()
        self.edges = [(6, 16), (7, 17)]
        self.limits = [40, 80]
        self.calls = 0
        self.lost_tick = 0

    def describe(self):
        tree = super().describe()
        tools = [n for n in tree["nodes"] if n["role"] == "tool"]
        for ref, tool, limit in zip("ab", tools, self.limits, strict=True):
            tree["scene"]["objects"][ref] = {"position_m": tool["state"]["position_m"], "role": "target"}
            cap = dict(CAP, refs=["a", "b"], locks=[tool["path"]], contact_window_ms=[40, 0])
            if limit is not None:
                cap["pair_skew_ms"] = limit
            tool["actions"]["press"] = cap
            tool["state"]["switches"] = {"a": False, "b": False}
        return tree

    def execute(self, group):
        self.calls += 1
        actions = group["do"]
        self.tick += 30-self.lost_tick
        return Feedback(1200, tuple(channel(*self.edges["ab".index(a["ref"])]) for a in actions))


class PairedPress(unittest.TestCase):
    def setUp(self):
        self.driver = Pair()
        self.host = Adapter(self.driver)

    def run_batch(self, source=PAIR):
        before = self.host.observe()
        receipt = self.host.run("both", before["snapshot"], source, syntax=COMPACT)
        return before, receipt, self.host.observe()

    def test_measure_both_edges_and_the_common_clock(self):
        before, receipt, after = self.run_batch()
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(receipt["elapsed_ms"], 1200)
        self.assertEqual(press.skew_ms(*receipt["reports"], 40), 40)
        verify_success(before, PAIR, receipt, after, request_id="both", syntax=COMPACT)
        cat = self.host.catalog()
        self.assertEqual(cat["calls"]["left.tool.press_ms"]["pair_skew_ms"], 40)
        check_catalog(after, cat)
        if Draft202012Validator:
            for key, data in (("tree", before), ("catalog", cat), ("receipt", receipt)):
                check_schema(data, key)
        self.assertEqual(self.host.run("both", before["snapshot"], PAIR, syntax=COMPACT), receipt)
        self.assertEqual(self.driver.calls, 1)

    def test_single_and_serial_use_on_an_unpaired_switch(self):
        self.driver.limits[1] = None
        before = self.host.observe()
        failed = self.host.check(before["snapshot"], PAIR, syntax=COMPACT)
        self.assertEqual(failed["error"]["code"], "CONFLICT")
        source = A+"\n"+B
        before, r, after = self.run_batch(source)
        self.assertEqual(r["elapsed_ms"], 2400)
        verify_success(before, source, r, after, request_id="both", syntax=COMPACT)

    def test_zero_is_an_exact_limit_and_unpaired_fields_are_not_inferred(self):
        self.driver.limits = [0, 40]
        tree, r, _ = self.run_batch()
        self.assertEqual(r["error"]["code"], "OUT_OF_TOLERANCE")
        self.driver.edges[1] = self.driver.edges[0]
        next_request = self.host.run("exact", self.host.observe()["snapshot"], PAIR, syntax=COMPACT)
        self.assertEqual(next_request["status"], "succeeded")
        for side in range(2):
            for key in ("pair_skew_ms", "contact_window_ms"):
                bad = deepcopy(tree)
                del caps(bad)[side][key]
                with self.assertRaises(RCLError):
                    validate(compile_rcl(expand(PAIR, tree)), bad)

    def test_execution_is_fenced_on_lost_contact(self):
        self.driver.edges[0] = (5, 5)
        tree, receipt, _ = self.run_batch(PAIR+"\n"+B)
        self.assertEqual(receipt["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(receipt["reports"][0]["status"], "failed")
        self.assertEqual(receipt["reports"][1]["status"], "succeeded")
        self.assertEqual(self.driver.calls, 1)
        self.assertFalse(receipt["reports"][0]["contact_verified"])

    def test_pair_advertisement_and_independent_locks(self):
        tree, cat = self.host.observe(), self.host.catalog()
        for field in ("contact_window_ms", "holds_ms"):
            malformed = deepcopy(cat)
            values = malformed["calls"]["right.tool.press_ms"][field]
            values[-1] = float(values[-1])
            with self.assertRaises(ValueError):
                check_catalog(tree, malformed)
        for item, schema, cap in ((tree, "tree", caps(tree)[0]),
                                  (cat, "catalog", cat["calls"]["left.tool.press_ms"])):
            del cap["contact_window_ms"]
            if Draft202012Validator:
                with self.assertRaises(ValueError):
                    check_schema(item, schema)
        tree = self.host.observe()
        first, second = caps(tree)
        second["locks"] = list(first["locks"])
        with self.assertRaises(RCLError):
            validate(compile_rcl(expand(PAIR, tree)), tree)
        second["locks"] = ["right.tool"]
        second["max_presses"] = 2
        with self.assertRaises(RCLError):
            expand(PAIR.replace("b,400", "b,400,400"), tree)

    def test_mixed_groups_and_unequal_clocks_fail_before_motion(self):
        for i, source in enumerate([PAIR.replace("b,", "a,"), PAIR.replace("b,400", "b,1200"),
                                    PAIR.replace(B, "right.gripper.curl_pct(40,1200ms)"),
                                    PAIR.replace(B, A), PAIR[:-1]+",right.gripper.curl_pct(20,1200ms))"]):
            with self.subTest(source=source):
                token = self.host.observe()["snapshot"]
                r = self.host.run(str(i), token, A+"\n"+source, syntax=COMPACT)
                self.assertEqual(r["error"]["code"], "CONFLICT")
                self.assertEqual(self.driver.calls, 0)

    def test_individually_valid_shifts_abort_the_tail(self):
        for edges in ((8, 18), (8, 17), (7, 18)):
            with self.subTest(edges=edges):
                driver = Pair()
                driver.edges[1] = edges
                host = Adapter(driver)
                receipt = host.run("together", host.observe()["snapshot"], f"parallel({B},{A})\n{A}", syntax=COMPACT)
                self.assertEqual(receipt["error"]["code"], "OUT_OF_TOLERANCE")
                self.assertEqual([r["status"] for r in receipt["reports"]], ["failed", "failed"])
                self.assertEqual(driver.calls, 1)

    def test_missing_ticks_and_malformed_advertisements(self):
        for skew in (-40, 1, 320, True, 40.0):
            with self.subTest(skew=skew), self.assertRaises(ValueError):
                tree = self.host.observe()
                caps(tree)[0]["pair_skew_ms"] = skew
                check_tree(tree)
        tree = self.host.observe()
        del caps(tree)[0]["contact_window_ms"]
        with self.assertRaises(ValueError):
            check_tree(tree)
        self.driver.lost_tick = 1
        self.assertEqual(self.run_batch()[1]["error"]["code"], "FEEDBACK_LOST")

    def test_altered_success_is_rechecked(self):
        before, receipt, after = self.run_batch()
        for edges in ((8, 18), (6, 18), (8, 16)):
            with self.subTest(edges=edges), self.assertRaises(RCLError):
                report = deepcopy(receipt)
                actual = (edges[1]-edges[0])*40
                report["reports"][1].update(channel(*edges), actual=actual, error=abs(actual-400))
                verify_success(before, PAIR, report, after, request_id="both", syntax=COMPACT)
        tool = next(n for n in after["nodes"] if n["path"] == "right.tool")
        tool["state"]["switches"]["b"] = True
        with self.assertRaises(RCLError):
            verify_success(before, PAIR, receipt, after, request_id="both", syntax=COMPACT)


class SwitchMenu(unittest.TestCase):
    def setUp(self):
        self.driver = Pair()
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()
        self.calls = (PAIR, A+"."+B, B+"."+A, "wait_ms(1200)")
        self.menu = press_pair.offer(self.tree, self.calls)

    def test_serial_order_is_significant_and_shared_start_is_symmetric(self):
        expected = ("together(a,b,400)", "then(a,b,400)", "then(b,a,400)", "wait_ms(1200)")
        self.assertEqual(self.menu.choices, tuple(zip(expected, self.calls)))
        self.menu.preflight(self.host)
        for label, call in self.menu.choices:
            self.assertEqual(self.menu.bind(label, self.tree), call)
            self.assertEqual(self.menu.bind(call, self.tree, literal=True), call)
        self.assertEqual(self.menu.bind("together(b,a,400)", self.tree), PAIR)
        self.assertEqual(self.menu.bind(f"parallel({B},{A})", self.tree, literal=True), PAIR)
        self.assertEqual(self.driver.calls, 0)

    def test_no_default_no_cross_parsing_or_stale_answer(self):
        for reply in ("", PAIR, "then(b,a,1200)", "then(a,b,0400)", "then(a,a,400)", "together(a,b,400)\nfinish()",
                      "then(a,b,400)\nwait_ms(1200)", "wait_ms(40)", "then(a,b,400) # now"):
            with self.subTest(reply=reply), self.assertRaises(RCLError):
                self.menu.bind(reply, self.tree)
        with self.assertRaises(RCLError):
            self.menu.bind("together(a,b,400)", self.tree, literal=True)
        only_first = press_pair.offer(self.tree, [self.calls[1]])
        with self.assertRaises(RCLError):
            only_first.bind("then(b,a,400)", self.tree)
        for stale in ("clock", "button", "snapshot"):
            changed = deepcopy(self.tree)
            if stale == "clock":
                changed["scene"]["tick"] += 1
            elif stale == "button":
                caps(changed)[0]["refs"].reverse()
            else:
                changed["snapshot"] = "different"
            with self.assertRaises(RCLError) as err:
                self.menu.bind("together(a,b,400)", changed)
            self.assertEqual(err.exception.detail["code"], "STALE")

    def test_no_unverified_actions_ambiguous_tools_or_arity(self):
        alias = "left.tool.press_ms(b,400).right.tool.press_ms(a,400)"
        for sources in ([A], [PAIR, f"parallel({B},{A})"], [A+"."+B, alias], [A+"."+A], [A+"\n"+B],
                        [A+"."+B.replace("400", "1200")], ["wait_ms(0)"], [PAIR+".wait_ms(1200)"],
                        [PAIR.replace("400", "0400")], ["right.gripper.curl_pct(50,1200ms)."+A],
                        [], [PAIR]*129):
            with self.subTest(sources=sources[:2]), self.assertRaises(RCLError):
                press_pair.offer(self.tree, sources)
        for reply in (None, {"status": "rejected"}, {"status": "valid", "planned_ms": 1200},
                      {"status": "valid", "canonical": expand(PAIR, self.tree), "planned_ms": 1200.0}):
            with patch.object(self.host, "check", return_value=reply), self.assertRaises(RCLError):
                self.menu.preflight(self.host)
        with patch.object(self.host, "observe", side_effect=[self.tree, dict(self.tree, snapshot="new")]):
            with self.assertRaises(RCLError):
                self.menu.preflight(self.host)
        self.assertEqual(self.driver.calls, 0)
