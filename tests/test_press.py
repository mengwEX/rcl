"""RCL press timing, measurement and capability checks on a deterministic instrument."""

import unittest
from copy import deepcopy

from rcl import RCLError, compile_rcl, holds
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.usage import examples

from .test_contact import ContactArm
from .test_contract import Draft202012Validator

SHORT = "tool.press_ms(goal,400)"
LONG = "tool.press_ms(goal,1200)"
CAP = dict(enabled=True, locks=["body"], min_ms=1200, max_ms=2000, default_ms=1200, refs=["goal"],
           holds_ms=[400, 1200], approach_ms=160, overhead_ms=800, settle_ms=200, tolerance_ms=80)


class Station(ContactArm):
    def __init__(self):
        super().__init__()
        self.active = False
        self.samples = None
        self.contact_window = None
        self.series = None
        self.calls = 0

    def describe(self):
        tree = super().describe()
        tool = tree["nodes"][1]
        tool["actions"]["press"] = deepcopy(CAP)
        if self.contact_window is not None:
            tool["actions"]["press"]["contact_window_ms"] = self.contact_window
        if self.series is not None:
            tool["actions"]["press"]["max_presses"] = self.series
        tool["state"]["switches"] = {"goal": self.active}
        return tree

    def execute(self, group):
        self.calls += 1
        a, = group["do"]
        n = a["hold_ms"]//40
        rows = [False]*6+[True]*n+[False]*15 if self.samples is None else self.samples
        self.tick += a["ms"]//40
        return Feedback(a["ms"], (rows,))


class PressTests(unittest.TestCase):
    def setUp(self):
        self.driver = Station()
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()

    def send(self, source=SHORT, *, key="try"):
        return self.host.run(key, self.tree["snapshot"], source, syntax=COMPACT)

    def test_numbered_fields_only_in_the_scoped_form(self):
        with self.assertRaises(RCLError):
            holds.offer(self.tree, "tool.press_ms", "goal", 2)
        self.driver.series = 2
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()
        form = holds.offer(self.tree, "tool.press_ms", "goal", 2)
        self.assertEqual(form.public(), dict(call="tool.press_ms", switch="goal", positions=[1, 2],
                                            durations_ms=[400, 1200]))
        for valid in ("1 400\n2 1200", "1 400 2 1200", "1 400\r\n2\t1200"):
            self.assertEqual(form.bind(valid, self.tree), "tool.press_ms(goal,400,1200)")
        for bad in ("", "1 400", "1 400 1 400", "2 400 1 1200", "1 400ms 2 400", "1 0400 2 1200",
                    "1 401 2 1200", "1 400 2 1200\nwait_remaining()", "1 400\u200b 2 400"):
            with self.assertRaises(RCLError):
                form.bind(bad, self.tree)
        self.assertEqual(self.send("1 400 2 1200")["status"], "rejected")
        self.assertEqual(self.driver.calls, 0)
        self.assertEqual(self.send(form.bind("1 400 2 1200", self.tree), key="press")["status"], "succeeded")
        with self.assertRaises(RCLError) as blocked:
            form.bind("1 400 2 1200", self.host.observe())
        self.assertEqual(blocked.exception.detail["code"], "STALE")

    def test_form_checks_target_switch_state_and_clock(self):
        changed = deepcopy(self.tree)
        changed["scene"]["remaining_ms"] = 1400
        form = holds.offer(changed, "tool.press_ms", "goal", 1)
        with self.assertRaises(RCLError):
            form.bind("1 1200", changed)
        for path, point, count in [("tool.move_mm", "goal", 1), ("tool.press_ms", "block", 1),
                                   ("tool.press_ms", "goal", True)]:
            with self.assertRaises(RCLError):
                holds.offer(self.tree, path, point, count)
        changed["nodes"][1]["state"]["switches"]["goal"] = True
        with self.assertRaises(RCLError):
            holds.offer(changed, "tool.press_ms", "goal", 1)

    def test_compact_translation_and_reobserved_holds(self):
        menu = self.host.catalog()
        check_catalog(self.tree, menu)
        self.assertEqual(menu["calls"]["tool.press_ms"]["holds_ms"], [400, 1200])
        self.assertEqual(examples(self.tree)["examples"]["tool.press_ms"], SHORT)
        source = SHORT+"\n"+LONG
        p = compile_rcl(expand(source, self.tree))
        self.assertEqual([s["do"][0]["hold_ms"] for s in p["steps"]], [400, 1200])
        self.assertEqual([s["do"][0]["ms"] for s in p["steps"]], [1200, 2000])
        r = self.send(source)
        self.assertEqual((r["status"], r["elapsed_ms"]), ("succeeded", 3200))
        self.assertEqual([s["actual"] for s in r["reports"]], [400, 1200])
        self.assertEqual(r, self.send(source))
        self.assertEqual(self.driver.calls, 2)
        if Draft202012Validator:
            for data, key in ((self.tree, "tree"), (menu, "catalog"), (p, "program"), (r, "receipt")):
                check_schema(data, key)

    def test_bad_arguments_reject_the_whole_batch(self):
        for n, raw in enumerate(("tool.press_ms(block,400)", "tool.press_ms(goal,800)", "tool.press_ms(goal,400ms)",
                                 "tool.press_ms(goal,400.1)", "tool.press_ms(goal,400,1200ms)",
                                 "parallel("+SHORT+","+LONG+")")):
            self.assertEqual(self.send(SHORT+"\n"+raw, key=f"bad{n}")["status"], "rejected")
        r = self.host.run("explicit", self.tree["snapshot"], 'rcl("contact_arm/0.2").tool.press(goal,400ms,2000ms)')
        self.assertEqual(r["status"], "rejected")
        self.assertEqual(self.driver.calls, 0)

    def test_series_is_opt_in_and_all_holds_are_checked_before_motion(self):
        pair = "tool.press_ms(goal,1200,400)"
        self.assertEqual(self.send(pair)["status"], "rejected")
        self.driver.series = 2
        self.tree = self.host.observe()
        menu = self.host.catalog()
        self.assertEqual(menu["calls"]["tool.press_ms"]["max_presses"], 2)
        check_catalog(self.tree, menu)
        if Draft202012Validator:
            check_schema(self.tree, "tree")
            check_schema(menu, "catalog")
        self.assertEqual(expand(pair, self.tree), expand(LONG+"\n"+SHORT, self.tree))
        for i, src in enumerate((pair.replace("400", "401"), pair.replace("400", "400ms"),
                                 pair.replace("400", "400,400"), "parallel("+pair+","+SHORT+")",
                                 "\n".join([pair]*4))):
            self.assertEqual(self.send(src, key=f"bad{i}")["status"], "rejected")
        self.assertFalse(self.driver.calls)
        r = self.send(pair, key="ok")
        self.assertEqual([v["actual"] for v in r["reports"]], [1200, 400])
        self.assertEqual(r["elapsed_ms"], 3200)
        self.assertEqual(self.driver.calls, 2)
        self.driver.samples = [False]*31
        self.tree = self.host.observe()
        failed = self.send("tool.press_ms(goal,400,400)", key="missing")
        self.assertEqual((failed["status"], failed["elapsed_ms"], self.driver.calls), ("failed", 1200, 3))

    def test_explicit_wait_uses_only_the_current_finite_clock(self):
        from rcl import RCLError
        from rcl.compact import catalog
        t = self.tree
        rest = "wait_remaining()"
        with self.assertRaises(RCLError):
            expand(rest, t)
        t["wait_remaining"] = True
        t["scene"]["remaining_ms"] = 5000
        menu = catalog(t)
        check_tree(t)
        check_catalog(t, menu)
        self.assertTrue(menu["wait_remaining"])
        if Draft202012Validator:
            check_schema(t, "tree")
            check_schema(menu, "catalog")
        self.assertEqual(expand(rest, t), expand("wait_ms(5000)", t))
        self.assertEqual(expand(LONG+"\n"+SHORT+"\n"+rest, t), expand(LONG+"."+SHORT+".wait_ms(1800)", t))
        for src in (rest+"\n"+rest, "wait_remaining(123)", "parallel("+SHORT+","+rest+")",
                    "wait_ms(5000)\n"+rest, "wait_ms(5600)\n"+rest):
            with self.assertRaises(RCLError):
                expand(src, t)
        for ms in (0, 10040, None):
            t["scene"]["remaining_ms"] = ms
            with self.assertRaises(RCLError):
                expand(rest, t)
        with self.assertRaises(ValueError):
            check_tree(t)

    def test_one_activation_and_release_before_next_press(self):
        for a, length, second, expected in [(4, 10, 0, True), (6, 8, 0, True), (6, 12, 0, True),
                                           (6, 13, 0, False), (6, 0, 0, False), (3, 10, 0, False),
                                           (6, 10, 1, False), (16, 10, 0, False)]:
            with self.subTest(a=a, length=length, second=second):
                driver = Station()
                samples = [False]*31
                samples[a:a+length] = [True]*length
                if second:
                    samples[18] = True
                driver.samples = samples
                host = Adapter(driver)
                result = host.run("r", host.observe()["snapshot"], SHORT+"\n"+SHORT, syntax=COMPACT)
                self.assertEqual(result["status"], "succeeded" if expected else "failed")
                self.assertEqual(driver.calls, 2 if expected else 1)
                self.assertEqual(result["reports"][0]["active_samples"], samples)
                self.assertIsNone(host.last_fault)

    def test_invalid_feedback_disables_host(self):
        for samples in ([False]*30, [0]*31, [True]+[False]*30, [False]*30+[True]):
            driver = Station()
            driver.samples = samples
            host = Adapter(driver)
            result = host.run("r", host.observe()["snapshot"], SHORT, syntax=COMPACT)
            self.assertEqual(result["error"]["code"], "FEEDBACK_LOST")
            self.assertIsNotNone(host.last_fault)
            self.assertFalse(host.catalog()["calls"])

    def test_contact_must_be_measured_near_first_activation(self):
        for i in (0, 3, 4, 5, 6, 7, 8, 16, None):
            with self.subTest(contact=i):
                d = Station()
                d.contact_window = [80, 40]
                touches = [j == i for j in range(31)]
                d.samples = dict(active_samples=[False]*6+[True]*10+[False]*15, contact_samples=touches)
                h = Adapter(d)
                tree = h.observe()
                menu = h.catalog()
                check_catalog(tree, menu)
                self.assertEqual(menu["calls"]["tool.press_ms"]["contact_window_ms"], [80, 40])
                r = h.run("p", tree["snapshot"], SHORT+"\n"+SHORT, syntax=COMPACT)
                ok = i in (4, 5, 6, 7)
                self.assertEqual(r["status"], "succeeded" if ok else "failed")
                self.assertEqual(d.calls, 2 if ok else 1)
                self.assertIsNone(h.last_fault)
                self.assertEqual(r["reports"][0]["contact_verified"], ok)
                self.assertEqual(r["reports"][0]["contact_samples"], touches)
                if Draft202012Validator and i in (4, None):
                    for data, key in ((tree, "tree"), (menu, "catalog"), (r, "receipt")):
                        check_schema(data, key)

    def test_missing_or_misaligned_contact_is_feedback_loss(self):
        for contact in (None, [False]*30, [1]*31, [False]*32):
            driver = Station()
            driver.contact_window = [80, 40]
            if contact is not None:
                driver.samples = dict(active_samples=[False]*31, contact_samples=contact)
            host = Adapter(driver)
            r = host.run("r", host.observe()["snapshot"], SHORT, syntax=COMPACT)
            self.assertEqual(r["error"]["code"], "FEEDBACK_LOST")
            self.assertFalse(host.catalog()["calls"])

    def test_ambiguous_windows_and_non_switch_target(self):
        for edit in (dict(holds_ms=[400, 520, 1200]), dict(holds_ms=[400, 1200, 400]), dict(approach_ms=760),
                     dict(tolerance_ms=400), dict(holds_ms=[400, 791, 1200]), dict(refs=["block"]),
                     dict(default_ms=1800), dict(overhead_ms=840), dict(refs=[]),
                     *(dict(max_presses=n) for n in (0, -1, 9, 2.0, True, None)),
                     *(dict(contact_window_ms=w) for w in (None, [0], [False, 0], [-40, 40], [200, 0],
                                                           [0, 320], [80, 17], [0, 40, 80]))):
            tree = deepcopy(self.tree)
            tree["nodes"][1]["actions"]["press"].update(edit)
            with self.assertRaises(ValueError):
                check_tree(tree)
        self.driver.active = True
        self.tree = self.host.observe()
        self.assertEqual(self.send()["error"]["code"], "DISABLED")
        self.assertEqual(self.driver.calls, 0)
