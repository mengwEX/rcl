"""Remembered tags are bounded, immutable evidence local to the observer's episode."""

import json
import unittest
from dataclasses import replace

from integrations.rua.navigation import cue, cue_study, junction
from integrations.rua.plan import execute
from rcl import RCLError, memory
from rcl.adapter import Adapter

from .test_visit import Tagged


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.driver = Tagged()
        self.tree = Adapter(self.driver).observe()
        self.one = memory.scan(self.tree, source="remember(a)")

    def test_snapshot_copy_remains_historical_and_keeps_roles(self):
        self.tree["scene"]["objects"]["a"]["tags"] = ["yellow"]
        info = self.one.public()
        self.assertEqual(info["points"], [dict(id="a", role="target", tags=["blue"])])
        info["points"][0]["tags"].clear()
        current = memory.scan(self.tree)
        self.assertEqual(self.one.public()["points"][0]["tags"], ["blue"])
        self.assertEqual(current.public()["points"][0]["tags"], ["yellow"])
        entries = memory.recall([self.one, current], self.tree, window=1)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["points"][-1]["role"], "object")
        self.assertFalse(memory.recall([self.one], self.tree, window=0))

    def test_channel_measurements_do_not_create_action_targets(self):
        rgb = "a"*64
        values = {"left": "red", "right": None}
        light = memory.channels(self.tree, values, rgb=rgb)
        values["right"] = "blue"
        later = dict(self.tree, snapshot="new", scene=dict(self.tree["scene"], tick=50))
        entry = memory.recall([self.one, light], later)[1]
        self.assertEqual(entry["channels"], {"left": "red", "right": None})
        self.assertNotIn("points", entry)
        self.assertNotIn("left", self.tree["scene"]["objects"])
        self.assertEqual(entry["rgb"], rgb)
        entry["channels"].clear()
        self.assertEqual(light.public()["channels"]["left"], "red")
        for invalid in ({}, {"left": 0}, {"left": []}, {"left": "red()"}, {".bad": None},
                        {f"id{n}": "red" for n in range(33)}):
            with self.assertRaises(RCLError):
                memory.channels(self.tree, invalid, rgb=rgb)
        with self.assertRaises(RCLError):
            memory.channels(self.tree, values, rgb="missing")
        with self.assertRaises(RCLError):
            memory.recall([memory.channels(later, values, rgb=rgb)], self.tree)

    def test_clock_and_device_changes(self):
        scene = self.tree["scene"]
        later = dict(self.tree, snapshot="later", scene=dict(scene, tick=scene["tick"]+10))
        self.assertEqual(memory.recall([self.one], later)[0]["age_ms"], 10*scene["tick_ms"])
        for records in ([memory.scan(later)], [replace(self.one, context=())]):
            with self.assertRaises(RCLError):
                memory.recall(records, self.tree)
        with self.assertRaises(RCLError):
            memory.recall([memory.scan(later), self.one], later)
        for n in (True, 9, -1):
            with self.assertRaises(RCLError):
                memory.recall([], self.tree, window=n)

    def test_remember_never_issues_a_device_request(self):
        del self.tree["scene"]["objects"]["b"]["tags"]
        def reply(src):
            return execute(cue.flow("remember", src, self.tree, 4, 0), lambda *_: self.fail("Unexpected RPC"))
        result = reply("remember(a)")
        self.assertEqual(result["status"], "remembered")
        self.assertEqual(result["note"], self.one.public())
        self.assertEqual(result["legs"], [])
        for src, code in [("remember(nope)", "NO_REFERENCE"), ("remember(b)", "NO_TAG"),
                          ("remember(@blue)", "SYNTAX"), ("remember(a)\nbody.go(a)", "SYNTAX")]:
            rejection = reply(src)
            self.assertEqual(rejection["status"], "rejected")
            self.assertEqual(rejection["error"]["code"], code)
        self.assertEqual(self.driver.tick, 0)

    def test_cue_visible_only_at_the_start_and_matched_by_color(self):
        self.assertTrue(set(cue_study.DEV).isdisjoint(cue_study.TEST))
        self.assertTrue(set(cue_study.DEV+cue_study.TEST).isdisjoint(cue_study.FRESH))
        for seed in cue_study.DEV+cue_study.TEST+cue_study.FRESH:
            labels = junction.signs(seed)[0]
            initial = [cue.lights(seed, i, 0) for i in range(3)]
            self.assertEqual(len({d[labels[0]] for d in initial}), 3)
            for i, first in enumerate(initial):
                self.assertEqual(set(cue.lights(seed, i, 0, hidden=True).values()), {"off"})
                self.assertEqual(set(cue.lights(seed, i, 1).values()), {"off"})
                self.assertEqual(set(cue.lights(seed, i, 599).values()), {"off"})
                end = cue.lights(seed, i, 600)
                self.assertEqual(end, cue.lights(seed, 0, 600, hidden=True))
                self.assertEqual(first[labels[0]], end[labels[junction.exit_index(seed, i)]])

    def test_history_window_changes_only_the_earlier_measurements(self):
        result = dict(status="succeeded", legs=[])
        args = "body.go(a)", result
        first = cue.feedback("journal", self.tree, *args)
        for item in self.tree["scene"]["objects"].values():
            item.pop("tags", None)
        second = cue.feedback("journal", self.tree, *args)
        def prompt(method):
            return json.loads(cue.prompt(method, self.tree, "Walk to a", [first, second], 3)[1])
        a, b, c = map(prompt, ("current", "recent", "journal"))
        self.assertEqual(a.pop("earlier_measurements"), [])
        self.assertEqual(b.pop("earlier_measurements")[0]["points"], [])
        self.assertEqual(len(c.pop("earlier_measurements")), 2)
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_earlier_measurements_never_choose_the_current_command(self):
        self.assertEqual(cue.options("tagged", self.tree, 4), [])
        result = dict(status="succeeded", legs=[])
        record = cue.feedback("journal", self.tree, "body.go(a)", result)
        record["reading"] = self.one
        tree = self.driver
        tree.tags.update(a=["red"], b=["blue"])
        tree.tick = 240
        current = Adapter(tree).observe()
        def view(method, logs):
            return json.loads(cue.prompt(method, current, "Match the lamp", logs, 4)[1])
        observed = view("tagged", [record])
        self.assertEqual(observed["options"], view("tagged", [])["options"])
        self.assertEqual(observed["past"][0]["color"], "blue")
        rows = observed["options"][:-1]
        self.assertEqual([v["command"] for v in rows],
                         ["body.visit(@red)", "body.visit(@blue)", "body.visit(@green)"])
        self.assertEqual([v["command"] for v in view("lit", [record])["options"][:-1]],
                         ["body.go(a)", "body.go(b)", "body.go(c)"])
        def fail(*args):
            self.fail("An unavailable command must not be dispatched")
        for raw in ("body.go(a)", "body.visit(@yellow)", "body.visit(@red,@blue)"):
            r = execute(cue.flow("tagged", raw, current, 4, 1), fail)
            self.assertEqual((r["status"], r["legs"]), ("rejected", []))
        current["scene"]["objects"]["a"]["tags"] = ["blue"]
        self.assertEqual([v["color"] for v in cue.options("tagged", current, 4)], ["green"])
