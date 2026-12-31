"""Separate desired placement, proposed commands and measured outcome."""

import unittest
from copy import deepcopy

from integrations.rua.plan import execute
from rcl import RCLError, expect, references
from rcl.adapter import Adapter

from .test_contact import ContactArm
from .test_handling import FETCH, TABLE


class Placements(unittest.TestCase):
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
        self.want = "tool.expect(block,y,b,x)"
        self.full = "tool.transfer(block,goal,b,x,block,y)\nwait_remaining()"

    def refuse(self, goal, source, code):
        result = execute(expect.dispatch(goal, source, self.tree, 8, "plan"), lambda *_: self.fail("unexpected call"))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["error"]["code"], code)
        self.assertEqual(result["legs"], [])
        return result["error"]

    def test_temporary_destination_is_not_final(self):
        before = deepcopy(self.tree)
        error = self.refuse(self.want, "tool.transfer(block,goal,b,x)\nwait_remaining()", "PROJECTED_GOAL")
        self.assertEqual((error["object"], error["target"]), ("block", "y"))
        good = expect.preview(self.want, self.full, self.tree)
        self.assertEqual(good["expected"]["distance_m"], [0, 0])
        self.assertEqual(good["bound"], self.full)
        self.assertEqual(self.tree, before)
        self.assertEqual(len(good["preview"]["legs"]), 7)
        with self.assertRaises(RCLError) as error:
            expect.preview(self.want, self.full, self.tree, slots=6)
        self.assertEqual(error.exception.detail["code"], "BUDGET")

    def test_wait_is_not_a_move(self):
        self.tree["scene"]["remaining_ms"] = 8000
        wait = "wait_remaining()"
        self.refuse(self.want, wait, "PROJECTED_GOAL")
        same = expect.preview("tool.expect(block,x,b,y)", wait, self.tree)
        self.assertEqual(same["preview"]["legs"], ["wait_ms(8000)"])

    def test_exact_pickups_include_temporary_moves_and_repeated_loads(self):
        order = "tool.expect_pickups(block, b, block)"
        for declaration in (order, self.want+"\n"+order, "tool.expect_pickups(@red, @blue, @red)"):
            effect = expect.preview(declaration, self.full, self.tree, tags=True)
            self.assertEqual(effect["pickups"], ["block", "b", "block"])
            self.assertEqual(effect["bound"], self.full)
        for items in ("", "block,b", "block,block,b", "b,block,b"):
            error = self.refuse(f"tool.expect_pickups({items})", self.full, "PICKUP_ORDER")
            self.assertEqual(error["actual"], ["block", "b", "block"])
            self.assertEqual(error["expected"], items.split(",") if items else [])
        self.refuse("tool.expect(block,x,b,y)\n"+order, self.full, "PROJECTED_GOAL")

    def test_empty_pickup_order_still_needs_an_explicit_call(self):
        self.tree["scene"]["remaining_ms"] = 8000
        statement = "tool.expect_pickups( )"
        effect = expect.preview(statement, "wait_remaining()", self.tree)
        self.assertEqual(effect["pickups"], [])
        self.assertEqual(effect["preview"]["legs"], ["wait_ms(8000)"])
        self.assertEqual(effect["expected"]["pairs"], [])
        self.refuse("tool.expect_pickups(b)", "wait_remaining()", "PICKUP_ORDER")
        self.refuse(statement, "tool.transfer(b,goal)", "PICKUP_ORDER")
        self.refuse(statement, "", "SYNTAX")

    def test_invalid_pickup_orders_never_call_the_backend(self):
        for args, code in [("b,b,b,b", "ARITY"), ("x", "ROLE"), ("c", "NO_REFERENCE"),
                           (",", "SYNTAX"), ("b,", "SYNTAX"), ("@blue", "SYNTAX"),
                           ("b,\nb", "SYNTAX"), ("b)\ntool.expect_pickups(b", "SYNTAX")]:
            with self.subTest(args=args):
                self.refuse(f"tool.expect_pickups({args})", self.full, code)
        self.refuse(self.want+"\nother.expect_pickups()", self.full, "CONFLICT")
        self.refuse(self.want+"\ntool.expect_first(b)\ntool.expect_pickups(b)", self.full, "SYNTAX")
        self.refuse("other.expect_pickups()", self.full, "UNSUPPORTED")
        self.tree["scene"]["objects"]["b"]["tags"] = ["red"]
        with self.assertRaises(RCLError) as error:
            expect.preview("tool.expect_pickups(@red)", self.full, self.tree, tags=True)
        self.assertEqual(error.exception.detail["code"], "AMBIGUOUS")

    def test_anchors_use_the_projected_load(self):
        goal = "tool.expect(@red,goal,@blue,on(@red))"
        raw = "tool.transfer(@red,goal,@blue,on(@red))"
        self.refuse(goal, raw, "SYNTAX")
        self.assertEqual(expect.preview(goal, raw, self.tree, tags=True)["expected"]["pairs"],
                         [["block", "goal"], ["b", "top"]])
        self.refuse("tool.expect(b,top)", "tool.transfer(b,top,block,goal)", "PROJECTED_GOAL")

    def test_missing_or_ambiguous_first_color_never_substitutes_a_load_or_a_wait(self):
        labels = ["@red", "@blue"]
        points = self.tree["scene"]["objects"]
        points["goal"]["tags"] = ["red"]
        want = self.want + "\ntool.expect_first(@red)"
        for state in ("NO_REFERENCE", "AMBIGUOUS", "UNIQUE"):
            if state == "NO_REFERENCE":
                del points["block"]["tags"]
            elif state == "AMBIGUOUS":
                points["block"]["tags"] = ["red"]
                points["b"]["tags"].append("red")
            else:
                points["b"]["tags"].remove("red")
            matches = references.tag_status(self.tree, "object", labels)
            self.assertEqual(matches["@blue"], {"status": "UNIQUE", "object": "b"})
            self.assertEqual(matches["@red"]["status"], state)
            if state == "UNIQUE":
                verified = expect.preview(want, self.full, self.tree, tags=True)
                self.assertEqual(verified["first_pick"], matches["@red"]["object"])
            else:
                plan = expect.dispatch(want, self.full, self.tree, 8, "goal", tags=True)
                result = execute(plan, lambda *_: self.fail("unexpected dispatch"))
                self.assertEqual(result["error"]["code"], state)
                self.assertEqual(result["legs"], [])

    def test_pickup_order_is_independent_of_declaration_order(self):
        other = "tool.transfer(b,goal,block,y,b,x)\nwait_remaining()"
        first = self.want + "\ntool.expect_first(b)"
        self.assertEqual(expect.preview(first, other, self.tree)["first_pick"], "b")
        self.assertEqual(expect.preview(self.want, self.full, self.tree)["projected_m"],
                         expect.preview(self.want, other, self.tree)["projected_m"])
        problem = self.refuse(first, self.full, "FIRST_PICK")
        self.assertEqual((problem["expected"], problem["actual"]), ("b", "block"))
        self.assertEqual(expect.preview(self.want+"\ntool.expect_first(@red)", self.full,
                                        self.tree, tags=True)["first_pick"], "block")
        for declaration, code in (("tool.expect_first(@red)", "SYNTAX"), ("tool.expect_first(x)", "ROLE"),
                                  ("tool.expect_first(c)", "NO_REFERENCE"), ("arm.expect_first(b)", "CONFLICT"),
                                  ("tool.expect_first(block,b)", "SYNTAX"), ("tool.expect_first()", "SYNTAX"),
                                  ("tool.expect_first(b)\ntool.expect_first(b)", "SYNTAX")):
            self.refuse(self.want+"\n"+declaration, self.full, code)
        self.tree["scene"]["remaining_ms"] = 8000
        problem = self.refuse("tool.expect(block,x,b,y)\ntool.expect_first(b)", "wait_remaining()", "FIRST_PICK")
        self.assertIsNone(problem["actual"])

    def test_invalid_expectations_and_invalid_scripts(self):
        for args, code in [("b,x,block", "ARITY"), ("x,b", "ROLE"), ("unknown,y", "NO_REFERENCE"),
                           ("block,top", "SELF_REFERENCE"), ("block,x,b,x", "CONFLICT"),
                           ("block,y,block,x", "CONFLICT")]:
            self.refuse(f"tool.expect({args})", self.full, code)
        self.refuse(self.want+"\nwait_remaining()", self.full, "SYNTAX")
        self.refuse(self.want, "tool.transfer(block,goal,b,goal)", "PROJECTED_OCCUPIED")
        self.refuse(self.want, "tool.pick(block)", "BATCH")
        self.refuse("missing.expect(block,x)", self.full, "UNSUPPORTED")


@unittest.skipUnless(FETCH, "Install the Fetch environment")
class PhysicalPlacements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from integrations.rua.tabletop.world import World
        cls.world = World()

    def run_exchange(self, *, shift=None, stop=False, first=None, pickups=None):
        from integrations.rua.tabletop.trials import profile
        from integrations.rua.tabletop.world import Driver, Recorder
        log = Recorder(self.world, "swap", 12864)
        host = Adapter(Driver(log.start, log.step, **profile(["menu"])))
        source = "tool.transfer(a,spare,b,home_a,a,home_b)\nwait_remaining()"
        goal = "tool.expect(a,home_b,b,home_a)"
        if first is not None:
            goal += f"\ntool.expect_first({first})"
        if pickups is not None:
            goal += f"\ntool.expect_pickups({pickups})"
        runs = []

        def call(name, args):
            item = getattr(host, name)(**args)
            if name == "run":
                runs.append(item["request_id"])
                if stop:
                    item["request_id"] = "unrelated"
            if shift and name == "observe" and item["scene"]["remaining_ms"] == 0:
                item = deepcopy(item)
                item["scene"]["objects"][shift]["position_m"][1] -= .10
            return item

        result = execute(expect.dispatch(goal, source, host.observe(), 7, "swap"), call)
        self.assertEqual(len(runs), len(set(runs)))
        self.assertEqual(len(runs), len(result["legs"]))
        return result

    def test_measured_after_wait(self):
        result = self.run_exchange()
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(result["legs"]), 7)
        self.assertEqual(result["measured"]["snapshot"], result["legs"][-1]["after"]["snapshot"])
        self.assertEqual(result["measured"]["pairs"], [["a", "home_b"], ["b", "home_a"]])

    def test_declared_first_load_gates_the_entire_exchange(self):
        result = self.run_exchange(first="b")
        self.assertEqual((result["status"], result["error"]["code"], result["legs"]),
                         ("rejected", "FIRST_PICK", []))
        passed = self.run_exchange(first="a")
        self.assertEqual(passed["status"], "succeeded")
        self.assertEqual(len(passed["legs"]), 7)

    def test_repeated_pickup_is_required_before_the_first_motion(self):
        for declaration in ("", "a,b", "a,a,b", "a"):
            wrong = self.run_exchange(pickups=declaration)
            self.assertEqual((wrong["status"], wrong["error"]["code"], wrong["legs"]),
                             ("rejected", "PICKUP_ORDER", []))
        good = self.run_exchange(pickups="a,b,a")
        self.assertEqual((good["status"], len(good["legs"])), ("succeeded", 7))
        self.assertEqual(good["pickups"], ["a", "b", "a"])
        self.assertEqual(good["measured"]["pairs"], [["a", "home_b"], ["b", "home_a"]])

    def test_explicit_wait_after_declaring_no_pickups(self):
        from integrations.rua.tabletop.trials import profile
        from integrations.rua.tabletop.world import Driver, Recorder
        log = Recorder(self.world, "swap", 12864)
        host = Adapter(Driver(log.start, log.step, **profile(["menu"])))
        tree = host.observe()
        wait = expect.dispatch("tool.expect_pickups()", "wait_remaining()", tree, 1, "idle")
        result = execute(wait, lambda name, args: getattr(host, name)(**args))
        self.assertEqual((result["status"], result["pickups"]), ("succeeded", []))
        self.assertEqual([leg["source"] for leg in result["legs"]],
                         [f'wait_ms({tree["scene"]["remaining_ms"]})'])
        self.assertEqual(host.observe()["scene"]["remaining_ms"], 0)

    def test_last_measurement_can_overrule_preview(self):
        for shift, code in [("a", "GOAL"), ("home_a", "STALE")]:
            with self.subTest(shift=shift):
                result = self.run_exchange(shift=shift)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(len(result["legs"]), 7)
                self.assertNotIn("measured", result)

    def test_stop_on_first_mismatched_receipt(self):
        result = self.run_exchange(stop=True)
        self.assertEqual(result["error"]["code"], "STALE")
        self.assertEqual(len(result["legs"]), 1)
        self.assertNotIn("measured", result)
