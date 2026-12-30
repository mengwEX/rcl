"""The projected scene is a copy. Its only inputs are the program and observation."""

import unittest
from copy import deepcopy

from rcl import RCLError
from rcl.adapter import Adapter
from rcl.projection import project

from .test_contact import ContactArm
from .test_handling import TABLE


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 16000
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        points = self.tree["scene"]["objects"]
        points["b"] = dict(role="object", position_m=[.25, .18, .3], tags=["blue"])
        points["block"]["tags"] = ["red"]
        points["x"] = dict(role="target", position_m=[.25, .05, .3])
        points["y"] = dict(role="target", position_m=[.25, .18, .3])
        points["top"] = dict(role="target", position_m=[.25, .05, .35],
                             anchor=dict(object="block", offset_m=[0., 0., .05]))

    def test_three_legs_include_the_same_load_twice(self):
        original = deepcopy(self.tree)
        data = project("tool.transfer(block,goal,b,x,block,y)\nwait_remaining()", self.tree)
        self.assertEqual(data["projected_m"], {"b": [.25, .05, .3], "block": [.25, .18, .3]})
        self.assertEqual([m["near_before"] for m in data["moves"]], [["x"], ["y"], ["goal"]])
        self.assertEqual(data["preview"]["planned_ms"], 16000)
        data["projected_m"]["b"][0] = 9
        self.assertEqual(self.tree, original)

    def test_later_conflict_preserves_the_first_warning(self):
        data = project("tool.transfer(block,goal,b,y,b,goal)", self.tree)
        self.assertTrue(data["moves"][1]["already_near"])
        self.assertEqual(data["moves"][2]["occupied_by"], ["block"])
        self.assertIsNone(data["projected_m"])

    def test_anchor_follows_its_parent(self):
        src = "tool.transfer(@red,goal,@blue,on(@red))"
        with self.assertRaises(RCLError):
            project(src, self.tree)
        data = project(src, self.tree, tags=True)
        self.assertEqual(data["bound"], "tool.transfer(block,goal,b,top)")
        self.assertEqual(data["projected_m"]["b"], [.4, .05, .35])
        self.assertFalse(any(m["already_near"] for m in data["moves"]))

    def test_preflight_still_rejects_initial_occupancy_unknown_and_over_budget(self):
        for src, code in (("tool.transfer(b,x)", "OCCUPIED"), ("tool.transfer(b,z)", "NO_REFERENCE"),
                          ("tool.pick(b)\ntool.place(goal)", "BUDGET")):
            with self.assertRaises(RCLError) as caught:
                project(src, self.tree, slots=1 if code == "BUDGET" else 2)
            self.assertEqual(caught.exception.detail["code"], code)
