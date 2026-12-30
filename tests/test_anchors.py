"""A target can name the measured object it follows. IDs themselves carry no geometry."""

import unittest
from copy import deepcopy

from rcl.adapter import Adapter
from rcl.compact import expand
from rcl.conformance import check_schema, check_tree
from rcl.language import RCLError
from rcl.transfer import prepare

from .test_contact import ContactArm
from .test_contract import Draft202012Validator
from .test_handling import TABLE


class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        self.tree["scene"]["remaining_ms"] = 20000
        self.points = self.tree["scene"]["objects"]
        self.points["second"] = dict(role="object", position_m=[.25, .2, .3])
        self.top = dict(role="target", position_m=[.25, .05, .35],
                        anchor=dict(object="block", offset_m=[0., 0., .05]))
        self.points["z"] = self.top

    def test_a_later_self_target_rejects_the_whole_plan(self):
        check_tree(self.tree)
        self.assertEqual(prepare("tool.transfer(block,goal,second,z)", self.tree).preview()["planned_ms"], 9360)
        with self.assertRaises(RCLError) as err:
            prepare("tool.transfer(second,goal,block,z)", self.tree)
        self.assertEqual(err.exception.detail["code"], "SELF_REFERENCE")
        self.assertEqual(self.tree["scene"]["tick"], 0)
        self.tree["nodes"][2]["state"].update(gap_m=.049, fraction=.3875)
        self.points["block"]["position_m"] = [.3, 0, .25]
        self.top["position_m"] = [.3, 0, .30]
        check_tree(self.tree)
        with self.assertRaisesRegex(RCLError, "itself"):
            expand("tool.place(z)", self.tree)
        expand("tool.place(goal)", self.tree)

    def test_world_offset_and_role_are_verified(self):
        for anchor in (None, {}, dict(object="z", offset_m=[0., 0., 0.]),
                       dict(object="missing", offset_m=[0., 0., .05]),
                       dict(object="goal", offset_m=[-.15, 0., .05]),
                       dict(object="block", offset_m=[0., 0., .055]),
                       dict(object="block", offset_m=[0., 0., .05], other="unknown")):
            t = deepcopy(self.tree)
            t["scene"]["objects"]["z"]["anchor"] = anchor
            with self.assertRaises(ValueError):
                check_tree(t)

    @unittest.skipUnless(Draft202012Validator, "Install jsonschema")
    def test_schema_rejects_an_anchor_on_an_object(self):
        check_schema(self.tree, "tree")
        self.top["role"] = "object"
        with self.assertRaises(ValueError):
            check_schema(self.tree, "tree")
