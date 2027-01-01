"""Landing evidence can be tested without importing MuJoCo."""

import math
import unittest
from copy import deepcopy

from rcl import RCLError
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.receipt import measured, verify_success

from .test_contract import Draft202012Validator

SOURCE = "left.foot.step_mm(forward,60)"


class Feet:
    def __init__(self, modify=None):
        self.tick = 0
        self.modify = modify
        self.feet = dict(left_m=[0., 0., 0.04], right_m=[0.2, 0., 0.04],
                         left_contact=True, right_contact=True)

    def describe(self):
        nodes = [dict(path="body", role="body", state={"support": "both"}, actions={})]
        scene = dict(frame="world", tick=self.tick, tick_ms=100, remaining_ms=8000-self.tick*100,
                     body_yaw_rad=math.pi/2, body_origin_m=[0, 0, 1], head_height_m=1.6, sites={}, objects={})
        for side in ("left", "right"):
            cap = dict(frame="body", directions=["forward"], locks=["body"], min_ms=800, max_ms=800,
                       min_m=0.02, max_m=0.08, tolerance_m=0.005, enabled=True,
                       landing=dict(settle_ms=200, min_swing_ms=300, min_lift_m=0.02, max_drift_m=0.003))
            path = side+".foot"
            nodes.append(dict(path=side, role="side", state={}, actions={}))
            nodes.append(dict(path=path, role="foot", state={"contact": self.feet[side+"_contact"]},
                              actions={"step": cap}))
            scene["sites"][path] = dict(site=side+"_ankle", position_m=self.feet[side+"_m"])
        return dict(robot="two_feet", profile="humanoid/0.2", nodes=nodes, scene=scene)

    def preflight(self, program):
        pass

    def execute(self, group):
        rows = []
        for i in range(9):
            row = deepcopy(self.feet)
            row["left_m"][1] += min(0.06, max(0., 0.02*(i-2)))
            if 2 <= i <= 5:
                row["left_m"][2] += 0.025
                row["left_contact"] = False
            rows.append(row)
        self.tick += 8
        self.feet = deepcopy(rows[-1])
        trace = dict(yaw_rad=math.pi/2, samples=rows)
        if self.modify:
            self.modify(trace, rows)
        return Feedback(800, (trace,))


def exercise(change=None, source=SOURCE):
    host = Adapter(Feet(change))
    tree = host.observe()
    result = host.run("step", tree["snapshot"], source, syntax=COMPACT)
    return host, tree, result, host.observe()


class Landings(unittest.TestCase):
    def test_two_steps_use_each_local_start_and_deduplicate(self):
        source = SOURCE + "\n" + SOURCE
        host, tree, result, after = exercise(source=source)
        self.assertEqual(result["status"], "succeeded", result.get("error"))
        self.assertEqual(after["scene"]["tick"], 16)
        self.assertEqual(host.run("step", tree["snapshot"], source, syntax=COMPACT), result)
        self.assertEqual(host.observe(), after)
        check = verify_success(tree, source, result, after, request_id="step", syntax=COMPACT)
        self.assertEqual(check["reports"], 2)
        for row in result["reports"]:
            self.assertAlmostEqual(row["actual"][0], 0.06)
            self.assertAlmostEqual(row["actual"][1], 0.)
            self.assertEqual(row["landing"]["settle_ms"], 200)
            self.assertEqual(row["landing"]["swings"][0]["swing_ms"], 300)
        # An internally consistent shift of one trace cannot break the link.
        for row in result["reports"][0]["foot_trace"]["samples"]:
            row["right_m"][0] += 1
        tree["scene"]["sites"]["right.foot"]["position_m"][0] += 1
        with self.assertRaises(RCLError):
            verify_success(tree, source, result, after, request_id="step", syntax=COMPACT)

    def test_endpoint_alone_cannot_establish_a_step(self):
        for change in (
            lambda r: [q.update(left_contact=True) for q in r],
            lambda r: r[4].update(right_contact=False),
            lambda r: r[3].update(right_m=[0.21, 0., 0.04]),
            lambda r: r[3].update(left_contact=True),
            lambda r: r[6].update(left_contact=False),
            lambda r: [q["left_m"].__setitem__(2, 0.05) for q in r[2:6]],
            lambda r: [q["left_m"].__setitem__(1, 0.06) for q in r[2:6]],
            lambda r: r[7].update(left_m=[0, 0., 0.04]),
        ):
            host, _, result, _ = exercise(lambda _, rows, change=change: change(rows))
            self.assertIsNone(host.last_fault)
            self.assertEqual(result["status"], "failed")
            self.assertLess(result["reports"][0]["error"], 0.005)

    def test_malformed_evidence_disables_the_driver_and_cannot_be_retried(self):
        for change in (
            lambda t, r: t.update(yaw_rad=0.),
            lambda t, r: r[0].update(right_m=[9, 0., 0.04]),
            lambda t, r: r[-1].update(left_m=[0, 0.059, 0.04]),
            lambda t, r: r[3].update(left_contact=0),
            lambda t, r: r[3].update(left_m=[0., math.inf, 0.]),
            lambda t, r: r.pop(3),
        ):
            host, tree, result, _ = exercise(change)
            self.assertEqual(result["error"]["code"], "FEEDBACK_LOST")
            self.assertEqual(host.run("step", tree["snapshot"], SOURCE, syntax=COMPACT), result)
            self.assertEqual(host.driver.tick, 8)

    def test_offline_checks_the_entire_swing_and_both_boundaries(self):
        for change in (
            lambda r: r["landing"].update(settle_ms=800),
            lambda r: r["foot_trace"]["samples"][4].update(right_contact=False),
            lambda r: r["foot_trace"]["samples"][0].update(left_contact=False),
            lambda r: r["foot_trace"].update(yaw_rad=0.),
        ):
            _, tree, result, after = exercise()
            change(result["reports"][0])
            with self.assertRaises(RCLError):
                verify_success(tree, SOURCE, result, after, request_id="step", syntax=COMPACT)
        for field in ("left.foot", "right.foot"):
            _, tree, result, after = exercise()
            after["scene"]["sites"][field]["position_m"][1] += 0.03
            with self.assertRaises(RCLError):
                verify_success(tree, SOURCE, result, after, request_id="step", syntax=COMPACT)

    def test_unusable_thresholds(self):
        for change in (dict(min_swing_ms=500), dict(settle_ms=101), dict(min_lift_m=False),
                       dict(max_drift_m=0), dict(extra=1)):
            tree = Adapter(Feet()).observe()
            tree["nodes"][2]["actions"]["step"]["landing"].update(change)
            with self.assertRaises(ValueError):
                check_tree(tree)

    def test_only_measured_feet_from_double_support(self):
        for change in (
            lambda nodes: nodes[0]["state"].update(support="left"),
            lambda nodes: nodes[4]["state"].update(contact=False),
            lambda nodes: nodes[2]["actions"]["step"].update(locks=["left.foot"]),
            lambda nodes: nodes[2]["actions"]["step"].update(directions=["up"]),
            lambda nodes: nodes[2]["actions"]["step"].update(min_m=0.01),
            lambda nodes: nodes[4].update(role="arm"),
            lambda nodes: nodes[1]["actions"].update(step=nodes[2]["actions"]["step"]),
        ):
            tree = Adapter(Feet()).observe()
            change(tree["nodes"])
            with self.assertRaises(ValueError):
                check_tree(tree)

    def test_catalog_measurements_and_local_origin(self):
        host, tree, result, _ = exercise()
        report = result["reports"][0]
        self.assertTrue(measured(tree, 0, report["action"], report))
        tree["scene"]["body_yaw_rad"] = 0.
        self.assertFalse(measured(tree, 0, report["action"], report))
        tree = host.observe()
        menu = host.catalog()
        check_catalog(tree, menu)
        cap = menu["calls"]["left.foot.step_mm"]["landing"]
        self.assertEqual(cap, dict(min_swing_ms=300, settle_ms=200, min_lift_mm=20., max_drift_mm=3.))
        cap.update(min_lift_mm=0.02)
        with self.assertRaises(ValueError):
            check_catalog(tree, menu)

    def test_evidence_is_detached_from_the_driver(self):
        retained = []
        host, tree, result, _ = exercise(lambda trace, rows: retained.append(rows))
        retained[0][4].clear()
        self.assertTrue(result["reports"][0]["foot_trace"]["samples"][4])
        self.assertEqual(host.run("step", tree["snapshot"], SOURCE, syntax=COMPACT), result)

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_schemas(self):
        host, tree, result, _ = exercise()
        check_schema(tree, "tree")
        check_schema(host.catalog(), "catalog")
        legacy = dict(tree, profile="humanoid/0.1")
        del legacy["scene"]
        with self.assertRaises(ValueError):
            check_schema(legacy, "tree")
        check_schema(result, "receipt")
        del result["reports"][0]["foot_trace"]
        with self.assertRaises(ValueError):
            check_schema(result, "receipt")
