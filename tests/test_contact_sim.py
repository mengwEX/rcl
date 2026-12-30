"""Optional end-to-end manipulation tests in the two isolated simulator environments."""

import importlib.util
import json
import math
import unittest

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from .test_contract import ROOT
from .test_physics import ENABLED

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco"))
SCRIPTS = ROOT/"examples/sim"


@unittest.skipUnless(ENABLED, "Install the HumanoidBench stack")
class HumanoidContactTests(unittest.TestCase):
    def test_calibration_is_bound_to_robot_and_opt_in(self):
        from rcl.sim import Humanoid
        from rcl.sim.calibration import load_sweep
        frozen = json.loads((ROOT/"results/rua/contact/push-policy.json").read_text())
        source = (SCRIPTS/"sweep.rclc").read_text()
        for name in ("h1hand", "h1"):
            path = SCRIPTS/f"sweep-{name}.json"
            spec = load_sweep(path, name, "push")
            self.assertEqual(spec, frozen["profiles"][name])
            for robot, task in (("g1", "push"), (name, "reach")):
                with self.assertRaises(ValueError):
                    load_sweep(path, robot, task)
            with Humanoid("push", name, 9004, sweep=spec) as sim:
                tree = sim.observe()
                check_tree(tree)
                check_catalog(tree, sim.catalog())
                token = tree["snapshot"]
                check = sim.check(token, source, syntax=COMPACT, preview=True)
                self.assertEqual(check["status"], "valid")
                self.assertEqual(check["planned_ms"], sum(spec["segments_ms"]))
                self.assertEqual(sim.observe(), tree)
                r = sim.run("stroke", token, source, syntax=COMPACT)
                self.assertGreater(r["elapsed_ms"], 0)
                self.assertGreater(len(r["reports"][0]["measurements"]), 0)
                self.assertEqual(sim.check(token, source, syntax=COMPACT)["error"]["code"], "STALE")
                self.assertEqual(r, sim.run("stroke", token, source, syntax=COMPACT))
        with Humanoid("push", "h1hand", 9004) as sim:
            self.assertNotIn("left.hand.sweep", sim.catalog()["calls"])


@unittest.skipUnless(FETCH, "Run bash scripts/setup-contact.sh")
class FetchContactTests(unittest.TestCase):
    def start(self, seed):
        from integrations.rua.contact.fetch import Driver, Recorder, environment
        env = environment("pick")
        self.addCleanup(env.close)
        self.record = Recorder(env, seed)
        self.driver = Driver(self.record.start, self.record.step, clamp=True,
                             approach=dict(clearance_m=0.07, segments_ms=[400, 240]),
                             defaults=dict(move=240, reach=560, curl=120))
        self.host = Adapter(self.driver)
        self.requests = 0
        check_tree(self.host.observe())
        check_catalog(self.host.observe(), self.host.catalog())

    def send(self, source):
        token = self.host.observe()["snapshot"]
        self.requests += 1
        r = self.host.run(f"trial-{self.requests}", token, source, syntax=COMPACT)
        self.assertIsNone(self.host.last_fault)
        return r

    def test_rejected_batch_has_no_partial_effect(self):
        self.start(9701)
        for bad, code in [
            ("tool.gripper.curl_pct(0)\ntool.move_mm(down,390)", "LIMIT"),
            ("tool.gripper.curl_pct(0)\ntool.reach(goal,161ms)", "TIME_GRID"),
            ("tool.approach(block)\nwait_ms(1640)", "BUDGET"),
            ("tool.gripper.clamp(160ms)", "LIMIT"),
        ]:
            self.assertEqual(self.send(bad)["error"]["code"], code)
            self.assertEqual(len(self.record.log), 0)

    def test_open_empty_gripper_then_clamp_stops_at_endpoint(self):
        self.start(9701)
        r = self.send("tool.gripper.curl_pct(0)\ntool.gripper.clamp()\ntool.move_mm(up,100)")
        self.assertEqual(r["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(r["reports"][-1]["actual"], 0)
        self.assertEqual(self.driver.tick, 8)
        self.assertFalse(any(any(t["contact"]) for t in self.record.log))

    def test_do_not_reinterpret_old_closure_error(self):
        self.start(9701)
        r = self.send("tool.gripper.curl_pct(0)\ntool.approach(block)\ntool.gripper.curl_pct(100)")
        self.assertEqual(r["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(r["reports"][-1]["unit"], "fraction")
        self.assertTrue(all(self.record.log[-1]["contact"]))

    def test_strict_pick_needs_physical_lift_and_correct_release(self):
        from integrations.rua.contact.fetch_trials import outcome
        for release in (False, True):
            self.start(9701)
            source = ("tool.gripper.curl_pct(0)\ntool.approach(block)\ntool.gripper.clamp()\n"
                      "tool.move_mm(up,100)\ntool.reach(goal)")
            if release:
                source += "\ntool.gripper.curl_pct(0)"
            r = self.send(source)
            self.assertEqual(r["status"], "succeeded")
            trace = self.record.finish(self.driver)
            self.assertEqual(len(trace["ticks"]), 50)
            self.assertEqual(trace["used"], r["elapsed_ms"]//40)
            o = outcome("pick", trace)
            self.assertTrue(o["success"] and o["lifted"] and o["grasped"])
            self.assertFalse(o["high"])
            self.assertEqual(o["strict"], release)
            self.assertLess(o["final_m"], 0.01)
            self.assertTrue(all(t["action"][:3] == [0., 0., 0.] for t in trace["ticks"][trace["used"]:]))

    def test_full_clock_and_no_free_success(self):
        from integrations.rua.contact.fetch_trials import outcome
        self.start(9601)
        trace = self.record.finish(self.driver)
        o = outcome("pick", trace)
        self.assertTrue(o["success"])
        self.assertFalse(o["strict"])
        self.assertEqual(o["used"], 0)
        self.assertTrue(math.isclose(o["initial_m"], math.dist(trace["start"], trace["goal"])))
        self.assertEqual(len(trace["ticks"]), 50)
        self.assertTrue(all(not any(t["contact"]) for t in trace["ticks"]))
