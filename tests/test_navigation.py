"""Measured planar travel, independent from hand motion or inferred task progress."""

import math
import unittest
from copy import deepcopy

from integrations.rua.navigation import calibration, improve, trials
from rcl import RCLError, compile_rcl
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT, catalog, expand
from rcl.conformance import check_schema, check_tree
from rcl.profiles import MOBILE_PROFILE
from rcl.usage import examples

from .test_contract import Draft202012Validator
from .test_physics import ENABLED


class Mobile:
    def __init__(self):
        self.tick = 0
        self.pos = [0., 0., 0.8]
        self.actual = [1.96, -0.97]
        self.move = True

    def describe(self):
        cap = dict(enabled=True, min_ms=80, max_ms=10000, default_ms=4800, locks=["body"],
                   frame="world", low_xy_m=[-3, -3], high_xy_m=[3, 3], tolerance_m=0.1)
        scene = dict(frame="world", tick_ms=20, tick=self.tick, remaining_ms=10000-self.tick*20,
                     body_origin_m=self.pos[:], body_yaw_rad=0.,
                     sites={"body": dict(site="base", position_m=self.pos[:])},
                     objects=dict(dock=dict(role="target", position_m=[2., -1., 2.4]),
                                  crate=dict(role="object", position_m=[1., 0., 0.2])))
        return dict(profile=MOBILE_PROFILE, robot="test-mobile",
                    nodes=[dict(path="body", role="body", state={}, actions=dict(go=cap))], scene=scene)

    def preflight(self, program):
        pass

    def execute(self, group):
        a, = group["do"]
        self.tick += a["ms"]//20
        if self.move:
            self.pos = self.actual[:2]+[0.9]
        return Feedback(a["ms"], (self.actual,))


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mobile()
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()
        self.snap = self.tree["snapshot"]

    def test_resolves_xy_and_measures_body(self):
        r = self.host.check(self.snap, "body.go(dock)", syntax=COMPACT, preview=True)
        self.assertEqual(r["canonical"], 'rcl("mobile/0.2").body.go(dock,4800ms)')
        self.assertEqual(r["preview"][0]["actions"][0]["xy_at_group_start"], "dock")
        self.assertEqual(self.tree, self.host.observe())
        result = self.host.run("a", self.snap, "body.go(dock)", syntax=COMPACT)
        self.assertEqual(result["status"], "succeeded")
        report = result["reports"][0]
        self.assertEqual(report["goal"], [2., -1.])
        self.assertEqual(report["actual"], self.driver.actual)
        self.assertAlmostEqual(report["error"], .05)
        self.assertEqual(self.host.run("a", self.snap, "body.go(dock)", syntax=COMPACT), result)
        self.assertEqual(self.host.check(self.snap, "body.go(dock)", syntax=COMPACT)["error"]["code"], "STALE")
        self.assertEqual(self.driver.tick, 240)

    def test_explicit_target_with_units(self):
        s = "body.go_mm(2000,-1000,3600ms)"
        r = self.host.check(self.snap, s, syntax=COMPACT, preview=True)
        self.assertEqual(r["canonical"], 'rcl("mobile/0.2").body.go(2000mm,-1000mm,world,3600ms)')
        self.assertEqual(r["preview"][0]["actions"][0]["xy_mm"], [2000, -1000])
        self.assertEqual(catalog(self.tree)["calls"]["body.go_mm"]["args"], ["x", "y"])
        self.assertEqual(set(examples(self.tree)["examples"]), {"body.go", "body.go_mm"})
        self.assertEqual(compile_rcl(r["canonical"])["steps"][0]["do"][0]["xy_m"], [2., -1.])

    def test_failures_do_not_start(self):
        for bad, code in [("body.go(crate)", "ROLE"), ("body.go(unknown)", "NO_REFERENCE"),
                          ("body.go(dock,221ms)", "TIME_GRID"), ("body.go_mm(200,-3001)", "LIMIT"),
                          ("body.go_mm(2m,3m)", "UNIT"), ("body.go_mm(0,0,0)", "ARITY"),
                          ("body.go(dock)\nbody.go(dock)\nbody.go(dock)", "BUDGET"),
                          ("parallel(body.go(dock),body.go_mm(1,1))", "CONFLICT")]:
            reply = self.host.check(self.snap, bad, syntax=COMPACT)
            self.assertEqual(reply["error"]["code"], code, bad)
        self.assertEqual(self.host.observe(), self.tree)
        for profile in ("humanoid/0.1", "humanoid/0.2", "arm/0.2", "contact_arm/0.2", "dual_arm/0.3"):
            with self.assertRaises(RCLError):
                compile_rcl(f'rcl("{profile}").body.go(dock,4800ms)')

    def test_tree_needs_measured_base_and_planar_bounds(self):
        for override in (dict(frame="body"), dict(high_xy_m=[1, 2, 3]), dict(low_xy_m=[4, 2]),
                         dict(low_xy_m=[True, False]), dict(tolerance_m=0)):
            bad = deepcopy(self.tree)
            bad["nodes"][0]["actions"]["go"].update(override)
            with self.assertRaises(ValueError):
                check_tree(bad)
        self.tree["scene"]["sites"]["body"]["position_m"][1] = .1
        with self.assertRaises(ValueError):
            check_tree(self.tree)

    def test_no_success_from_an_unrelated_sensor(self):
        for move, actual in ((False, [2., -1.]), (True, [2., -1., 0.8])):
            driver = Mobile()
            driver.move, driver.actual = move, actual
            host = Adapter(driver)
            r = host.run("a", host.observe()["snapshot"], "body.go(dock)", syntax=COMPACT)
            self.assertEqual(r["error"]["code"], "FEEDBACK_LOST")
            self.assertEqual(r["reports"][0]["status"], "failed")

    def test_missed_goal_stops_a_chain(self):
        self.driver.actual = [0.3, 0.]
        r = self.host.run("a", self.snap, "body.go(dock)\nbody.go_mm(1,2)", syntax=COMPACT)
        self.assertEqual(r["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(r["elapsed_ms"], 4800)
        self.assertEqual(len(r["reports"]), 1)

    @unittest.skipUnless(Draft202012Validator, "Install the schema extra")
    def test_schemas(self):
        check_schema(self.tree, "tree")
        check_schema(catalog(self.tree), "catalog")
        program = compile_rcl(expand("body.go_mm(2000,-1000)", self.tree))
        check_schema(program, "program")
        r = self.host.run("a", self.snap, "body.go(dock)", syntax=COMPACT)
        check_schema(r, "receipt")
        self.tree["profile"] = program["profile"] = "arm/0.2"
        r["reports"][0]["actual"].append(0)
        for name, value in (("program", program), ("tree", self.tree), ("receipt", r)):
            with self.assertRaises(ValueError):
                check_schema(value, name)


class NavigationExperimentTests(unittest.TestCase):
    def test_balanced_permutations_and_held_out_seeds(self):
        from integrations.rua.navigation.study import TEST
        self.assertFalse(set(TEST).intersection(calibration.SEEDS+improve.DEV))
        for parity in (0, 1):
            pairs = [trials.registration(s) for s in TEST if s % 2 == parity]
            self.assertEqual(len(pairs), 36)
            self.assertEqual(len({(ids, tuple(palette.values())) for ids, palette, _ in pairs}), 36)
            for ids, palette, request in pairs:
                self.assertFalse(any(letter+"(" in request for letter in ids))
                self.assertEqual(set(ids), set(palette))

    def test_body_contact_is_a_failure_despite_environment_pass(self):
        o = dict(ticks=1000, passed=True, truncated=True, terminated=False,
                 reached=4, wall_ticks=0, held_ticks=50)
        self.assertTrue(calibration.strict(o))
        for update in (dict(held_ticks=49), dict(wall_ticks=1), dict(ticks=900),
                       dict(terminated=True), dict(reached=3), dict(passed=None)):
            self.assertFalse(calibration.strict(dict(o, **update)))

    @unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh")
    def test_stock_maze_servo_uses_only_one_destination(self):
        from integrations.rua.contact.evidence import ROOT as ARCHIVES
        from integrations.rua.navigation.maze import Driver, Recorder
        from integrations.rua.report import read
        from rcl.sim.backend import maze_environment
        cal = calibration.select(list(read(ARCHIVES/"maze-calibration.jsonl.gz")))
        params = cal["profiles"]["h1hand"]["params"]
        with maze_environment("h1hand") as env:
            recorder = Recorder(env, "h1hand", calibration.SEEDS[0])
            host = Adapter(Driver(recorder.u, "h1hand", "jkr", recorder.apply, params))
            check_tree(host.observe())
            for command in calibration.ROUTE:
                token = host.observe()["snapshot"]
                result = host.run(token, token, command, syntax=COMPACT)
                self.assertEqual(result["status"], "succeeded")
                self.assertIsNone(host.last_fault)
            o = recorder.outcome()
            self.assertTrue(calibration.strict(o))
            self.assertTrue(math.isclose(o["final_m"], math.dist([6., 6.], host.observe()["scene"]["body_origin_m"][:2])))
            self.assertEqual(host.observe()["scene"]["remaining_ms"], 0)
