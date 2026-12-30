"""Inducing load orders is a client operation. Keep each final destination explicit."""

import unittest

from integrations.rua.plan import execute
from integrations.rua.tabletop import lessons, transfers
from rcl import RCLError, routine, script
from rcl.adapter import Adapter

from .test_contact import ContactArm
from .test_handling import FETCH, TABLE


class RoutineTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 18000
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        points = self.tree["scene"]["objects"]
        points["other"] = dict(role="object", position_m=[.35, -.01, .3])
        points["left"] = dict(role="target", position_m=points["block"]["position_m"])
        points["right"] = dict(role="target", position_m=points["other"]["position_m"])
        self.raw = "tool.routine(xyx,block,other,goal,left,right)\nwait_remaining()"
        self.program = "tool.transfer(block,goal)\ntool.transfer(other,left)\ntool.transfer(block,right)\nwait_remaining()"

    def test_extract_only_load_equality(self):
        self.assertEqual(routine.order(["a", "b", "a"]), routine.order(["red", "green", "red"]))
        self.assertEqual(routine.order(["b", "b", "a"]), "xxy")
        self.assertEqual(routine.order(["z", "x", "y"]), "xyz")
        self.assertEqual(routine.bind(self.raw, self.tree, allowed=["xyx"]), self.program)
        self.assertEqual(routine.extract(self.program, self.tree), dict(order="xyx", objects=["block", "other"],
                                                                       targets=["goal", "left", "right"]))
        self.assertEqual(routine.bind(self.raw.splitlines()[0], self.tree, allowed=["xyx"]),
                         self.program.rsplit("\n", 1)[0])
        with self.assertRaises(RCLError):
            routine.extract(self.program.replace("goal)", "goal)\nwait_ms(400)"), self.tree)

    def test_filter_never_picks_objects_or_removes_an_order(self):
        points = self.tree["scene"]["objects"]
        self.assertEqual(lessons.support(self.tree), (2, 1, 2, 0))
        role = lessons.guide(transfers.LINKED, "filtered_routine", self.tree)
        self.assertEqual(role.count("tool.routine("), 1)
        self.assertIn("tool.routine(xyx,x,y,temp,start_x,start_y)", role)
        self.assertIn("xy, xyx", role)
        self.assertNotIn("block", role.split("Past successful")[1])
        points["block"]["tags"] = ["red"]
        points["other"]["tags"] = ["blue"]
        points["also_left"] = points["left"].copy()
        self.assertEqual(role, lessons.guide(transfers.LINKED, "filtered_routine", self.tree))
        points["extra"] = dict(role="target", position_m=[.48, .05, .30])
        points["above"] = dict(role="target", position_m=[.25, .05, .35],
                               anchor=dict(object="block", offset_m=[0, 0, .05]))
        self.assertEqual(lessons.support(self.tree), (2, 2, 2, 1))
        for method, filtered in zip(("examples", "routine"), lessons.FILTERED):
            self.assertEqual(lessons.guide(transfers.LINKED, filtered, self.tree),
                             lessons.guide(transfers.LINKED, method))
        points["ambiguous"] = points["above"].copy()
        self.assertEqual(lessons.support(self.tree), (2, 2, 2, 0))
        del points["extra"], points["goal"]
        self.assertNotIn("Past successful", lessons.guide(transfers.LINKED, "filtered", self.tree))

    def test_invalid_programs_never_touch_transport(self):
        def fail(*args):
            self.fail("Unexpected transport call")
        for raw, allowed, slots, reason in [
                (self.raw, ("xy",), 7, "UNSUPPORTED"), (self.raw, "xyx", 7, "UNSUPPORTED"),
                (self.raw.replace("xyx", "yxy"), ["yxy"], 7, "SYNTAX"),
                (self.raw.replace("other", "block"), ["xyx"], 7, "CONFLICT"),
                (self.raw.replace("right", "other"), ["xyx"], 7, "ROLE"),
                (self.raw.replace("right", "never"), ["xyx"], 7, "NO_REFERENCE"),
                (self.raw.replace(",right", ""), ["xyx"], 7, "ARITY"),
                (self.raw+"\nwait_remaining()", ["xyx"], 7, "SYNTAX"),
                (self.raw.replace(",goal,", ",right,"), ["xyx"], 7, "OCCUPIED"),
                (self.raw.replace(",left,", ",goal,"), ["xyx"], 7, "PROJECTED_OCCUPIED"),
                (self.raw, ["xyx"], 6, "BUDGET")]:
            with self.subTest(raw=raw, reason=reason):
                out = execute(routine.dispatch(raw, self.tree, slots, "trial", allowed=allowed), fail)
                self.assertEqual((out["status"], out["error"]["code"], out["legs"]), ("rejected", reason, []))

    @unittest.skipUnless(FETCH, "Fetch environment")
    def test_actual_release_repick_wait(self):
        from integrations.rua.tabletop.trials import profile
        from integrations.rua.tabletop.world import Driver, Recorder, World
        world = World()
        log = Recorder(world, "swap", 12870)
        host = Adapter(Driver(log.start, log.step, **profile(["menu"])))
        source = "tool.routine(xyx,a,b,spare,home_a,home_b)\nwait_remaining()"
        tree = host.observe()
        flow = routine.dispatch(source, tree, 7, "trial", allowed=("xyx",))
        result = execute(flow, lambda name, args: getattr(host, name)(**args))
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["preview"], script.prepare(result["bound"], tree).preview())
        self.assertEqual(len({l["after"]["snapshot"] for l in result["legs"]}), 7)
        self.assertEqual([l["after"]["scene"]["tick"] for l in result["legs"]], [31, 57, 88, 114, 145, 171, 210])
