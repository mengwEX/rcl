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
