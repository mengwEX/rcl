"""Offline tests for capability-gated geometry and measured clamp feedback."""

import unittest
from copy import deepcopy

from examples.arm import BenchArm
from rcl import RCLError, compile_rcl
from rcl.adapter import Adapter, Feedback
from rcl.clamp import measure_stall
from rcl.compact import COMPACT, catalog, default_duration, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.profiles import CONTACT_PROFILE
from rcl.usage import examples

from .test_contract import Draft202012Validator

SWEEP = dict(approach_m=0.08, stop_m=0.05, lift_m=0.10, offset_m=[0, 0, 0],
             plane_tolerance_m=0.012, segments_ms=[160, 360, 160, 480])
APPROACH = dict(clearance_m=0.070, segments_ms=[400, 240])
CLAMP = dict(enabled=True, locks=["tool.gripper"], min_ms=200, max_ms=240, default_ms=200,
             min_gap_m=0.01, max_gap_m=0.07, max_drift_m=0.005, settle_ms=80)
STROKE = "tool.sweep(block,goal)"
PINCH = "tool.gripper.clamp()"
ALIGN = "tool.approach(block)"


class ContactArm(BenchArm):
    """Pure fixture. Only the clamp command and existing tutorial actions can run."""

    def __init__(self):
        super().__init__()
        self.samples = [0.08, 0.065, 0.042, 0.047, 0.048, 0.049]
        self.finish = 49

    def describe(self):
        tree = super().describe()
        tree["profile"] = CONTACT_PROFILE
        scene = tree["scene"]
        scene["tick_ms"] = 40
        scene["objects"]["block"] = dict(role="object", position_m=[0.25, 0.05, 0.30])
        tool, gripper = tree["nodes"][1:]
        cap = tool["actions"]["reach"]
        cap["default_ms"] = 560
        tool["actions"]["path"] = dict(enabled=True, locks=["tool"], min_ms=160, max_ms=2000,
                                       frame="world", max_points=8, min_segment_ms=80,
                                       low_m=cap["low_m"], high_m=cap["high_m"],
                                       max_via_error_m=0.03, tolerance_m=0.01,
                                       sweep=deepcopy(SWEEP), approach=deepcopy(APPROACH))
        gripper["actions"]["clamp"] = deepcopy(CLAMP)
        gripper["state"]["gap_m"] = self.raw_gap/1000
        return tree

    def execute(self, group):
        a, = group["do"]
        if a["op"] != "clamp":
            return super().execute(group)
        self.tick += a["ms"]//40
        self.raw_gap = self.finish
        return Feedback(a["ms"], (self.samples,))


class ContactTests(unittest.TestCase):
    def setUp(self):
        self.arm = ContactArm()
        self.host = Adapter(self.arm)
        self.tree = self.host.observe()
        self.token = self.tree["snapshot"]
        self.cap = self.tree["nodes"][1]["actions"]["path"]

    def reject(self, source, code, tree=None):
        with self.assertRaises(RCLError) as ctx:
            expand(source, tree or self.tree)
        self.assertEqual(ctx.exception.detail["code"], code, source)

    def run_clamp(self, source=PINCH):
        return self.host.run("clamp", self.token, source, syntax=COMPACT)

    def test_no_implicit_actions_on_old_arm(self):
        old = Adapter(BenchArm()).observe()
        for source in (STROKE, PINCH, ALIGN):
            self.reject(source, "UNSUPPORTED", old)
        with self.assertRaises(RCLError):
            compile_rcl('rcl("arm/0.2").tool.gripper.clamp(200ms)')
        self.assertNotIn("tool.gripper.clamp", catalog(old)["calls"])
        self.reject("tool.reach_mm(block,0,0,80,320ms)", "ARITY")
        self.reject("tool.reach(goal,320)", "ARITY")
        self.reject("tool.gripper.clamp(block)", "ARITY")

    def test_discovery_and_defaults(self):
        menu = self.host.catalog()
        calls = menu["calls"]
        self.assertEqual(calls["tool.sweep"]["batch"], "alone")
        self.assertEqual(calls["tool.approach"]["timing"], "fixed")
        self.assertNotIn("batch", calls["tool.approach"])
        self.assertEqual(calls["tool.reach"]["ms"], 560)
        self.assertEqual(calls["tool.gripper.clamp"]["ms"], 200)
        self.assertIn("reach(goal,320ms)", expand("tool.reach(goal,320ms)", self.tree))
        for call in (STROKE, ALIGN, PINCH):
            self.assertIn(call.split("(")[0], examples(self.tree)["examples"])
        check_catalog(self.tree, menu)
        del calls["tool.sweep"]["batch"]
        with self.assertRaises(ValueError):
            check_catalog(self.tree, menu)
        for ms in (True, 1, 161, 2400):
            with self.assertRaises(RCLError):
                default_duration(dict(self.cap, default_ms=ms), 40)
        self.tree["nodes"][1]["actions"]["reach"]["default_ms"] = 799
        with self.assertRaises(ValueError):
            check_tree(self.tree)

    def test_horizontal_expansion(self):
        checked = self.host.check(self.token, STROKE, syntax=COMPACT, preview=True)
        self.assertEqual(checked["planned_ms"], 1160)
        self.assertEqual(checked["preview"][0]["actions"][0]["path"], [
            dict(xyz_mm=[300, 0, 400], ms=160), dict(xyz_mm=[170, 50, 400], ms=360),
            dict(xyz_mm=[170, 50, 300], ms=160), dict(xyz_mm=[350, 50, 300], ms=480)])
        self.assertEqual(self.tree, self.host.observe())
        self.assertEqual(checked["canonical"], expand("tool.sweep(block,goal,1160ms)", self.tree))
        self.cap["sweep"]["route"] = "flank"
        self.assertIn("via(170mm,-30mm,400mm", expand(STROKE, self.tree))
        self.tree["scene"]["sites"]["tool"]["position_m"] = [0.30, 0.15, 0.45]
        self.assertIn("via(170mm,130mm,450mm", expand(STROKE, self.tree))

    def test_rotation_and_displacement(self):
        self.tree["scene"]["objects"]["goal"]["position_m"] = [0.34, 0.17, 0.30]
        self.cap["sweep"]["offset_m"] = [0.01, -0.01, 0.02]
        core = expand(STROKE, self.tree)
        self.assertIn("via(212mm,-24mm,320mm", core)
        self.assertIn("to(320mm,120mm,320mm", core)

    def test_reject_incoherent_batches(self):
        for bad, code in [
            ("tool.sweep(block,missing)", "NO_REFERENCE"), ("tool.sweep(goal,block)", "ROLE"),
            ("tool.sweep(block,goal,1000ms)", "LIMIT"), ("tool.approach(missing)", "NO_REFERENCE"),
            ("tool.approach(block,680ms)", "LIMIT"), (STROKE+"."+PINCH, "BATCH"),
            (ALIGN+"\n"+STROKE, "BATCH"), (f"parallel({STROKE},{PINCH})", "BATCH"),
            (f"parallel({ALIGN},{PINCH})", "LIMIT"),
            (f"parallel(tool.move_mm(up,10,200ms),{PINCH})", "CONFLICT"),
        ]:
            self.reject(bad, code)
        self.tree["scene"]["remaining_ms"] = 1000
        self.reject(STROKE, "BUDGET")
        self.tree["scene"]["remaining_ms"] = None
        self.cap["enabled"] = False
        self.cap["reason"] = "DISABLED_FOR_TEST"
        self.reject(STROKE, "DISABLED")
        self.assertNotIn("tool.approach", catalog(self.tree)["calls"])

    def test_infeasible_geometry(self):
        goal = self.tree["scene"]["objects"]["goal"]
        goal["position_m"][2] = 0.4
        self.reject(STROKE, "PLANE")
        goal["position_m"] = [0.25, 0.05, 0.30]
        self.reject(STROKE, "DIRECTION")
        self.cap["approach"]["clearance_m"] = 0.3
        self.reject(ALIGN, "LIMIT")
        goal["position_m"][0] = 0.4
        self.cap["sweep"]["approach_m"] = 0.20
        self.reject(STROKE, "LIMIT")

    def test_calibration_validation(self):
        for key, invalid in [
            ("sweep", dict(route="through")), ("sweep", dict(offset_m=[0, 0])),
            ("sweep", dict(segments_ms=[200]*3)), ("sweep", dict(plane_tolerance_m=-0.1)),
            ("sweep", dict(lift_m=True)), ("sweep", dict(stop_m=0.10)),
            ("sweep", dict(segments_ms=[240, 41, 240, 400])),
            ("sweep", dict(segments_ms=[640]*4)), ("sweep", dict(extra=0)),
            ("approach", dict(clearance_m=-0.02)), ("approach", dict(segments_ms=[40, 40])),
            ("approach", dict(segments_ms=[200, 201])), ("approach", dict(clearance_m=None)),
        ]:
            with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                tree = deepcopy(self.tree)
                tree["nodes"][1]["actions"]["path"][key].update(invalid)
                check_tree(tree)
        del self.tree["scene"]["sites"]["tool"]
        with self.assertRaises(ValueError):
            check_tree(self.tree)

    def test_approach_lowers_to_two_points(self):
        receipt = self.host.check(self.token, ALIGN+"\n"+PINCH, syntax=COMPACT, preview=True)
        self.assertEqual(receipt["canonical"],
                         'rcl("contact_arm/0.2").tool.path(world,via(250mm,50mm,370mm,400ms),'
                         'to(250mm,50mm,300mm,240ms)).tool.gripper.clamp(200ms)')
        self.assertEqual(receipt["preview"][1]["start_ms"], 640)
        self.assertEqual(receipt["planned_ms"], 840)
        self.assertEqual(receipt["preview"][1]["actions"][0]["effect"], "close_and_measure_gap")
        self.assertEqual(self.tree, self.host.observe())

    def test_clamp_measures_a_suffix_and_invalidates_stale_paths(self):
        r = self.run_clamp()
        report, = r["reports"]
        self.assertEqual(r["status"], "succeeded")
        self.assertEqual([report[k] for k in ("unit", "goal", "actual", "error")], ["ms", 80, 80, 0])
        self.assertEqual(report["gap_samples_m"], self.arm.samples)
        self.assertEqual(r, self.run_clamp())
        self.assertEqual(self.host.check(self.token, STROKE, syntax=COMPACT)["error"]["code"], "STALE")

    def test_air_close_stops_before_lift(self):
        self.arm.samples = [0.08, 0.064, 0.03, 0, 0.001, 0.002]
        self.arm.finish = 2
        r = self.run_clamp(PINCH+"\ntool.move_mm(up,100)")
        self.assertEqual(r["error"]["code"], "OUT_OF_TOLERANCE")
        self.assertEqual(r["elapsed_ms"], 200)
        self.assertEqual(r["reports"][0]["actual"], 0)
        self.assertIsNone(self.host.last_fault)
        self.assertEqual(self.arm.position(), [0.3, 0, 0.25])

    def test_drift_applies_to_full_window_and_boundary_samples(self):
        for samples, duration in [
            ([0.05]*6, 200), ([0.04, 0.04, 0.04, 0.044, 0.048, 0.052], 40),
            ([0.05]*5+[0.009], 0), ([0.070]*6, 200), ([0.071]*6, 0),
        ]:
            self.assertEqual(measure_stall(samples, 200, 40, CLAMP)[0], duration)

    def test_malformed_driver_samples_disable_dispatch(self):
        for samples in ([0.08]*5, [0.03]*6, [0.08]*6, [0.08, -1, 0, 0, 0, 0.049],
                        [0.08, True, 0, 0, 0, 0.049], [0.08, float("nan"), 0, 0, 0, 0.049]):
            arm = ContactArm()
            arm.samples = samples
            host = Adapter(arm)
            token = host.observe()["snapshot"]
            r = host.run("a", token, PINCH, syntax=COMPACT)
            self.assertEqual(r["error"]["code"], "FEEDBACK_LOST")
            self.assertEqual(r["reports"][0]["status"], "failed")
            self.assertIsNotNone(host.last_fault)
            self.assertEqual(r, host.run("a", token, PINCH, syntax=COMPACT))

    def test_missing_gripper_or_bad_clamp_limits(self):
        for invalid in (dict(min_gap_m=0), dict(max_gap_m=0.009), dict(max_drift_m=0.08),
                        dict(settle_ms=60), dict(settle_ms=240), dict(settle_ms=True)):
            tree = deepcopy(self.tree)
            tree["nodes"][-1]["actions"]["clamp"].update(invalid)
            with self.assertRaises(ValueError):
                check_tree(tree)
        del self.tree["nodes"][-1]["state"]["gap_m"]
        with self.assertRaises(ValueError):
            check_tree(self.tree)

    @unittest.skipUnless(Draft202012Validator, "Install the schema extra")
    def test_wire_schemas(self):
        check_schema(self.tree, "tree")
        check_schema(self.host.catalog(), "catalog")
        check_schema(self.run_clamp(), "receipt")
        program = compile_rcl(expand(ALIGN+"\n"+PINCH, self.tree))
        check_schema(program, "program")
        program["profile"] = "arm/0.2"
        self.tree["profile"] = "arm/0.2"
        for name, value in (("program", program), ("tree", self.tree)):
            with self.assertRaises(ValueError):
                check_schema(value, name)
