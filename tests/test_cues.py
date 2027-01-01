"""A conditional selector consumes a verified observation, never an instruction as evidence."""

import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import MockRobot, RCLError, cues
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from tests.test_dual import Fixture

HANDS = ("left.hand", "right.hand")
WORDS = ("warm", "cold", "bright")
MOVE = "if_seen(warm).move_mm(up,20,640ms)"


class CueTest(unittest.TestCase):
    def setUp(self):
        self.robot = MockRobot()
        self.tree = self.robot.observe()
        self.frame = {"exposure": "frame.1", "readings": dict(zip(HANDS, [["cold"], ["bright", "warm"]]))}
        self.view = cues.observe(self.tree, HANDS, WORDS, **self.frame)

    def check(self, code, function, *args, **kwargs):
        with self.assertRaises(RCLError) as exc:
            function(*args, **kwargs)
        self.assertEqual(exc.exception.detail["code"], code)

    def test_matched_is_one_compact_action_checked_by_device(self):
        before = self.tree
        result = self.view.resolve(MOVE, before, **self.frame)
        self.assertEqual(result, cues.Resolution("matched", "warm", "right.hand", "right.hand.move_mm(up,20,640ms)"))
        self.assertEqual(before, self.robot.observe())
        self.assertEqual(self.robot.check(before["snapshot"], MOVE, syntax=COMPACT)["status"], "rejected")
        ack = self.robot.run("lift", before["snapshot"], result.source, syntax=COMPACT)
        self.assertEqual(ack["status"], "succeeded")
        self.assertEqual(ack["reports"][0]["action"]["target"], "right.hand")
        self.check("STALE", self.view.resolve, MOVE, self.robot.observe(), **self.frame)

    def test_plan_before_reading_cam_and_resolve_only_the_original_method(self):
        methods = ["move_mm(up,20,640ms)", "move_mm(down,8,640ms)"]
        menu = cues.offer(self.tree, HANDS, WORDS, methods)
        self.assertEqual(menu.choices(reverse=True), menu.choices()[::-1])
        self.assertEqual(len(menu.choices()), 6)
        methods.clear()
        menu.choices().clear()
        plan = menu.select("  "+MOVE+"\n", self.tree)
        for index, tags in enumerate([(["warm"], []), ([], ["warm"]), ([], [])]):
            frame = dict(exposure=str(index), readings=dict(zip(HANDS, tags)))
            view = cues.observe(self.tree, list(reversed(HANDS)), WORDS, **frame)
            resolution = plan.resolve(view, self.tree, **frame)
            expected = HANDS[index]+".move_mm(up,20,640ms)" if index < 2 else None
            self.assertEqual(resolution.source, expected)
        self.assertEqual(self.robot.observe(), self.tree)
        self.assertEqual(len(menu.choices()), 6)
        for source in ("skip()", MOVE+".$", MOVE+"\n"+MOVE, MOVE.replace("20", "10"), "left.hand.move_mm(up,20)"):
            self.check("SCOPE", menu.select, source, self.tree)

    def test_each_seen_is_explicit_and_dispatches_one_joint_group(self):
        action = "move_mm(up,20,640ms)"
        single = cues.offer(self.tree, HANDS, WORDS, [action])
        multiple = cues.offer(self.tree, HANDS[::-1], WORDS, [action], selector="each_seen")
        code = MOVE.replace("if_seen", "each_seen")
        self.assertEqual(multiple.choices(), [s.replace("if_seen", "each_seen") for s in single.choices()])
        self.check("SCOPE", multiple.select, MOVE, self.tree)
        self.check("SCOPE", single.select, code, self.tree)
        self.check("SYNTAX", self.view.resolve, code, self.tree, **self.frame)
        plan = multiple.select(code, self.tree)
        for bits in range(4):
            targets = tuple(part for i, part in enumerate(HANDS) if bits & (1 << i))
            sample = dict(exposure=f"pair-{bits}", readings={k: ["warm"] if k in targets else [] for k in HANDS})
            view = cues.observe(self.tree, HANDS, WORDS, **sample)
            value = plan.resolve(view, self.tree, **sample)
            self.assertEqual(value.targets, targets)
            self.assertEqual(value.tag, "warm")
            self.assertEqual(value.status, "matched" if targets else "skipped")
            if not targets:
                self.assertIsNone(value.source)
            elif len(targets) == 1:
                self.assertEqual(value.source, targets[0]+"."+action)
            else:
                self.check("AMBIGUOUS", single.select(MOVE, self.tree).resolve, view, self.tree, **sample)
                self.assertEqual(value.source, "parallel("+",".join(t+"."+action for t in HANDS)+")")
        self.assertEqual(self.robot.observe(), self.tree)
        result = self.robot.run("two-hands", self.tree["snapshot"], value.source, syntax=COMPACT)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["elapsed_ms"], 640)
        self.assertEqual([r["action"]["target"] for r in result["reports"]], list(HANDS))
        self.check("STALE", plan.resolve, view, self.robot.observe(), **sample)

    def test_each_seen_rechecks_the_entire_observation_and_tag(self):
        method = "move_mm(up,20,640ms)"
        menu = cues.offer(self.tree, HANDS, WORDS, [method], selector="each_seen", required_tag="warm")
        call = "each_seen(warm)."+method
        self.check("SCOPE", menu.select, call.replace("warm", "cold"), self.tree)
        plan = menu.select(call, self.tree)
        frame = dict(self.frame, required_tag="warm")
        view = cues.observe(self.tree, HANDS, WORDS, **frame)
        self.check("STALE", plan.resolve, view, self.tree, **self.frame)
        self.check("STALE", plan.resolve, view, self.tree, **dict(frame, exposure="later"))
        frame["readings"][HANDS[0]] = ["warm"]
        self.check("STALE", plan.resolve, view, self.tree, **frame)
        frame["readings"][HANDS[0]] = None
        unknown = cues.observe(self.tree, HANDS, WORDS, **frame)
        self.check("UNOBSERVED", plan.resolve, unknown, self.tree, **frame)
        self.check("SCOPE", replace(plan, source=call+"."+method).resolve, unknown, self.tree, **frame)
        self.assertEqual(self.robot.observe(), self.tree)

    def test_joint_offer_checks_width_and_combined_locks_before_selection(self):
        feet = ("left.foot", "right.foot")
        steps = ["step_mm(forward,50,1200ms)"]
        self.assertTrue(cues.offer(self.tree, feet, WORDS, steps).choices())
        self.check("CONFLICT", cues.offer, self.tree, feet, WORDS, steps, selector="each_seen")
        fingers = ["left.hand."+part for part in ("thumb", "index", "middle", "ring", "little")]
        method = "curl_pct(40,800ms)"
        self.check("BUDGET", cues.offer, self.tree, fingers, WORDS, [method], selector="each_seen")
        for selector in (None, "all", [], False):
            self.check("SCOPE", cues.offer, self.tree, HANDS, WORDS, [method], selector=selector)
        four = cues.offer(self.tree, fingers[:4], WORDS, [method], selector="each_seen")
        plan = four.select("each_seen(cold)."+method, self.tree)
        for bits in range(16):
            tags = {part: ["cold"] if bits & (1 << i) else [] for i, part in enumerate(fingers[:4])}
            frame = dict(exposure="surface", readings=tags)
            view = cues.observe(self.tree, fingers[:4], WORDS, **frame)
            value = plan.resolve(view, self.tree, **frame)
            self.assertEqual(value.targets, tuple(sorted(k for k, v in tags.items() if v)))
            if value.source:
                checked = self.robot.check(self.tree["snapshot"], value.source, syntax=COMPACT)
                self.assertEqual((checked["status"], checked["planned_ms"]), ("valid", 800))
            else:
                self.assertEqual(bits, 0)

    def test_planning_limits_are_independent_of_readings(self):
        method = "move_mm(up,20,640ms)"
        menu = cues.offer(self.tree, HANDS, WORDS, [method], required_tag="warm")
        self.assertEqual(menu.choices(), cues.offer(self.tree, HANDS, WORDS, [method]).choices())
        self.check("SCOPE", menu.select, MOVE.replace("warm", "cold"), self.tree)
        self.check("INPUT", menu.choices, reverse=1)
        chosen = menu.select(MOVE, self.tree)
        scoped = dict(self.frame, required_tag="warm")
        view = cues.observe(self.tree, HANDS, WORDS, **scoped)
        self.assertEqual(chosen.resolve(view, self.tree, **scoped).target, HANDS[1])
        self.check("STALE", chosen.resolve, self.view, self.tree, **self.frame)
        self.check("STALE", chosen.resolve, view, self.tree, **self.frame)
        self.check("INPUT", chosen.resolve, None, self.tree, **scoped)
        self.check("STALE", chosen.resolve, view, self.tree, **dict(scoped, exposure="later"))
        self.check("SCOPE", replace(chosen, source=MOVE.replace("20", "8")).resolve, view, self.tree, **scoped)
        self.check("STALE", replace(chosen, menu=replace(menu, paths=HANDS[:1])).resolve, view, self.tree, **scoped)
        updated = self.robot.run("pause", self.tree["snapshot"], "wait_ms(100)", syntax=COMPACT)
        self.assertEqual(updated["status"], "succeeded")
        self.check("STALE", menu.select, MOVE, self.robot.observe())
        self.check("STALE", chosen.resolve, view, self.robot.observe(), **scoped)

    def test_no_condition_can_repair_uncertainty_or_ambiguity(self):
        menu = cues.offer(self.tree, HANDS, WORDS, ["move_mm(up,20,640ms)"])
        plan = menu.select(MOVE, self.tree)
        for tags, code in [((["warm"], ["warm"]), "AMBIGUOUS"), ((None, []), "UNOBSERVED")]:
            frame = {"exposure": "sample", "readings": dict(zip(HANDS, tags))}
            view = cues.observe(self.tree, HANDS, WORDS, **frame)
            self.check(code, plan.resolve, view, self.tree, **frame)

    def test_a_menu_checks_all_peers_and_bounds_its_cross_product(self):
        step = "move_mm(up,8,640ms)"
        for methods, code in [([], "BUDGET"), ([step] * 22, "BUDGET"), ([step, step], "AMBIGUOUS"),
                              (["move_mm(up,8).wait_ms(40)"], "SYNTAX"), ([{}], "INPUT")]:
            self.check(code, cues.offer, self.tree, HANDS, WORDS, methods)
        for method in ("move_mm(up,9999)", "if_seen(warm)", "wait_ms(10)", "finish()", "garbage("):
            with self.assertRaises(RCLError):
                cues.offer(self.tree, HANDS, WORDS, [method])
        other = deepcopy(self.tree)
        node = next(n for n in other["nodes"] if n["path"] == "right.hand")
        node["actions"]["move"]["max_m"] = .005
        with self.assertRaises(RCLError):
            cues.offer(other, HANDS, WORDS, [step])

    def test_the_same_call_tracks_a_tag_on_either_gripper(self):
        paths = ("left.gripper", "right.gripper")
        robot = Adapter(Fixture())
        source = "if_seen(cold).curl_pct(30,320ms)"
        for i, target in enumerate(paths):
            tree = robot.observe()
            frame = {"exposure": str(i), "readings": {p: ["cold"] if p == target else [] for p in paths}}
            view = cues.observe(tree, paths, WORDS, **frame)
            command = view.resolve(source, tree, **frame)
            self.assertEqual(command.target, target)
            result = robot.run("grip"+str(i), tree["snapshot"], command.source, syntax=COMPACT)
            self.assertEqual(result["status"], "succeeded")

    def test_only_explicit_absence_permits_skipping(self):
        for tags, code in [
                ((["warm"], ["warm"]), "AMBIGUOUS"), ((None, []), "UNOBSERVED"),
                ((None, ["warm"]), "UNOBSERVED"), (([], []), None), ((["cold"], []), None)]:
            frame = {"exposure": "e", "readings": dict(zip(HANDS, tags))}
            obj = cues.observe(self.tree, HANDS, WORDS, **frame)
            if code:
                self.check(code, obj.resolve, MOVE, self.tree, **frame)
            else:
                self.assertEqual(obj.resolve(MOVE, self.tree, **frame), cues.Resolution("skipped", "warm"))
                with self.assertRaises(RCLError):
                    obj.resolve(MOVE.replace("20", "9999"), self.tree, **frame)
        self.assertEqual(self.robot.observe(), self.tree)

    def test_binding_rejects_changes_and_does_not_depend_on_order(self):
        marked = self.view.describe()
        marked["tags"][HANDS[1]][0] = "cold"
        marked["vocabulary"].clear()
        self.assertEqual(self.view.describe(), {"vocabulary": ["bright", "cold", "warm"],
                                               "tags": {HANDS[0]: ["cold"], HANDS[1]: ["bright", "warm"]}})
        self.frame["readings"][HANDS[1]].reverse()
        self.assertEqual(self.view.resolve(MOVE, self.tree, **self.frame).target, HANDS[1])
        self.check("STALE", self.view.resolve, MOVE, self.tree, **dict(self.frame, exposure="e2"))
        self.check("STALE", replace(self.view, readings=()).resolve, MOVE, self.tree, **self.frame)
        changed = deepcopy(self.tree)
        changed["robot"] = "replacement"
        self.check("STALE", self.view.resolve, MOVE, changed, **self.frame)
        self.frame["readings"][HANDS[0]].append("warm")
        self.check("STALE", self.view.resolve, MOVE, self.tree, **self.frame)

    def test_an_operator_cannot_substitute_a_visible_tag_for_a_missing_one(self):
        request = "warm"
        for present in (False, True):
            sample = {"exposure": "camera", "readings": {HANDS[0]: ["cold"], HANDS[1]: ["warm"] if present else []}}
            scoped = dict(sample, required_tag=request)
            view = cues.observe(self.tree, HANDS, WORDS, **scoped)
            display = view.describe()
            self.assertEqual(display["required_tag"], request)
            display["required_tag"] = "cold"
            for tag in ("cold", "bright"):
                self.check("SCOPE", view.resolve, MOVE.replace(request, tag), self.tree, **scoped)
            original = view.resolve(MOVE, self.tree, **scoped)
            self.assertEqual(original.status, "matched" if present else "skipped")
            self.assertEqual(original.target, HANDS[1] if present else None)
            self.check("STALE", view.resolve, MOVE, self.tree, **sample)
            self.check("STALE", view.resolve, MOVE, self.tree, required_tag="cold", **sample)
            self.check("SYNTAX", view.resolve, "left.hand.move_mm(up,20,640ms)", self.tree, **scoped)
        self.assertEqual(self.robot.observe(), self.tree)

    def test_scope_is_a_separate_fixed_input(self):
        self.check("STALE", self.view.resolve, MOVE, self.tree, required_tag="warm", **self.frame)
        for bad in (False, [], 1, "", "Warm", "unknown", " warm", "warm,cold", "warm\n"):
            self.check("NO_REFERENCE", cues.observe, self.tree, HANDS, WORDS, required_tag=bad, **self.frame)
        for pair, error in [((None, ["warm"]), "UNOBSERVED"), ((["warm"], ["warm"]), "AMBIGUOUS")]:
            frame = {"exposure": "sensor-3", "readings": dict(zip(HANDS, pair, strict=True)), "required_tag": "warm"}
            scoped = cues.observe(self.tree, HANDS, WORDS, **frame)
            self.check(error, scoped.resolve, MOVE, self.tree, **frame)

    def test_unknown_or_unsupported_cue_cannot_dispatch_a_substitute(self):
        self.check("NO_REFERENCE", self.view.resolve, MOVE.replace("warm", "hot"), self.tree, **self.frame)
        for raw in [None, "", "finish()", "warm", MOVE+"."+MOVE, MOVE+"\n"+MOVE, MOVE+"// fine",
                    MOVE.replace("warm", "Warm"), MOVE.replace("warm", "warm,bright"),
                    "if_seen(cold).index.curl_pct(90)", "if_seen(cold).wait_ms(20)",
                    "if_seen(cold).move_mm()"]:
            with self.subTest(raw=raw), self.assertRaises(RCLError):
                self.view.resolve(raw, self.tree, **self.frame)
        tree = deepcopy(self.tree)
        blocked = next(n for n in tree["nodes"] if n["path"] == HANDS[1])["actions"]["move"]
        blocked.update(enabled=False, reason="limit")
        disabled = cues.observe(tree, HANDS, WORDS, **self.frame)
        with self.assertRaises(RCLError):
            disabled.resolve(MOVE, tree, **self.frame)
        self.assertEqual(disabled.resolve(MOVE.replace("warm", "cold"), tree, **self.frame).target, HANDS[0])

    def test_invalid_vocabulary_slots_and_sensor_data(self):
        for paths, vocabulary, frame in [
                ([], WORDS, self.frame), (HANDS*2, WORDS, self.frame),
                ((HANDS[1], "left.hand.index"), WORDS, self.frame), (("not_found",), WORDS, self.frame),
                (HANDS, [], self.frame), (HANDS, WORDS*2, self.frame), (HANDS, ["hot)"], self.frame),
                (HANDS, WORDS, dict(self.frame, exposure="")), (HANDS, WORDS, dict(self.frame, exposure=1))]:
            with self.assertRaises(RCLError):
                cues.observe(self.tree, paths, vocabulary, **frame)
        for readings in [[], {}, {HANDS[0]: []}, dict(self.frame["readings"], other=[]),
                         *({HANDS[0]: [], HANDS[1]: t} for t in ("hot", ["hot"], [3], ["cold", "cold"]))]:
            with self.assertRaises(RCLError):
                cues.observe(self.tree, HANDS, WORDS, exposure="rgb", readings=readings)
