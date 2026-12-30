"""Observation boundaries, literal waits and unambiguous data flow in client scripts."""

import unittest

from integrations.rua.plan import execute
from rcl import RCLError, script
from rcl.adapter import Adapter

from .test_contact import ContactArm
from .test_handling import FETCH, TABLE


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 10000
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        self.pair = "tool.pick(block)\ntool.place(goal)"

    def test_static_preview_lists_every_ordinary_command(self):
        text = self.pair+"\nwait_ms(200)\ntool.transfer(block,goal)\nwait_remaining()"
        full = script.prepare(text, self.tree, slots=6).preview()
        expected = self.pair.splitlines()
        self.assertEqual(full["legs"], expected+["wait_ms(200)"]+expected+["wait_ms(440)"])
        self.assertEqual(full["planned_ms"], 10000)
        named = self.pair.replace("place(goal)", 'place("block","goal")')
        self.assertEqual(script.prepare(named, dict(self.tree, quoted_names=True)).preview()["legs"], expected)
        self.assertEqual(script.prepare("wait_remaining()", self.tree).preview()["legs"], ["wait_ms(10000)"])

    def test_nothing_dispatched_on_later_mistakes(self):
        def never(*args):
            self.fail("Partial motion before checking the program")
        for raw, code in [
                (self.pair+"\nwait_ms(10000)", "BUDGET"),
                (self.pair+"\nwait_ms(423)", "TIME_GRID"),
                (self.pair+"\nwait_ms(0)", "BUDGET"),
                (self.pair+"\nwait_remaining()\n"+self.pair, "BATCH"),
                (self.pair+"\nwait_ms(40)\nwait_ms(40)", "BATCH"),
                (self.pair+"\ntool.pick(block)", "BATCH"),
                (self.pair+"\ntool.release()", "SYNTAX"),
                (self.pair+"\n"+self.pair+"\n"+self.pair, "BUDGET"),
                (self.pair+"\nother.pick(block)\nother.place(goal)", "CONFLICT"),
                (self.pair+"\ntool.transfer(block,unknown)", "NO_REFERENCE"),
                ("tool.pick(block)\ntool.place(other,goal)", "LOAD"),
                ("tool.pick(block)\nwait_ms(80)\ntool.place(goal)", "BATCH")]:
            with self.subTest(raw=raw):
                result = execute(script.dispatch(raw, self.tree, 8, "trial"), never)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(result["legs"], [])
        with self.assertRaisesRegex(RCLError, "slots"):
            script.prepare(self.pair+"\nwait_ms(120)", self.tree, slots=2)
        with self.assertRaisesRegex(RCLError, "bounded wait"):
            self.tree["scene"]["remaining_ms"] = 11000
            script.prepare("wait_remaining()", self.tree)

    @unittest.skipUnless(FETCH, "Install the Fetch environment")
    def test_reobserve_after_each_release_and_each_wait(self):
        from integrations.rua.tabletop.trials import profile
        from integrations.rua.tabletop.world import Driver, Recorder, World
        world = World()
        log = Recorder(world, "stack", 12832)
        host = Adapter(Driver(log.start, log.step, **profile(["menu"])))
        src = ("tool.pick(a)\ntool.place(a,base)\nwait_ms(400)\n"
               "tool.pick(b)\ntool.place(top_a)\nwait_remaining()")
        def call(name, args):
            return getattr(host, name)(**args)
        r = execute(script.dispatch(src, host.observe(), 6, "script"), call)
        self.assertEqual(r["status"], "succeeded")
        self.assertEqual(r["preview"]["planned_ms"], 8400)
        self.assertEqual(len(r["legs"]), 6)
        self.assertEqual([l["source"] for l in r["legs"]], r["preview"]["legs"])
        self.assertEqual(len({l["receipt"]["before"] for l in r["legs"]}), 6)
        self.assertEqual(len({l["receipt"]["request_id"] for l in r["legs"]}), 6)
        self.assertEqual([l["after"]["scene"]["tick"] for l in r["legs"]], [31, 57, 67, 98, 124, 210])
        self.assertEqual(host.observe()["scene"]["remaining_ms"], 0)
