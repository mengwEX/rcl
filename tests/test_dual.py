"""The 0.3 pose extension must remain isolated from older profiles."""

import math
import unittest
from copy import deepcopy

from rcl import RCLError, compile_rcl, dual, validate
from rcl.adapter import Adapter, Feedback
from rcl.conformance import check_schema, check_tree
from rcl.pose import angle, slerp

from .test_contract import ROOT, Draft202012Validator, blocks

SOURCE = (ROOT / "examples/dual.rcl").read_text()
COMMAND = 'rcl("dual_arm/0.3").left.tool.pose(0m,0m,1m,xyzw(0,0,0,1),world,160ms)'
LIMITS = dict(robot="fixture", tick_ms=40, low_m=[-1, -1, 0], high_m=[1, 1, 2],
              tolerance_m=0.01, tolerance_rad=0.05, tolerance_fraction=0.05)


def states():
    return {side: dict(position_m=[x, 0, 0.8], orientation_xyzw=[0, 0, 0, 1], fraction=0.0)
            for side, x in zip(dual.SIDES, (-0.3, 0.3))}


class Fixture:
    def __init__(self):
        self.state = states()
        self.tick = 0
        self.error = 0

    def describe(self):
        return dual.describe(self.state, tick=self.tick, **LIMITS)

    def preflight(self, program):
        pass

    def execute(self, group):
        samples = list(dual.sample_group(self.state, group, 40))
        self.tick += len(samples)
        self.state = samples[-1]
        measured = []
        for action in group.get("do", []):
            side, key = action["target"].split(".")
            x = self.state[side]
            if key == "tool":
                if self.error:
                    x["orientation_xyzw"] = [0, 0, math.sin(self.error/2), math.cos(self.error/2)]
                measured.append(deepcopy(x))
            else:
                measured.append(x["fraction"])
        return Feedback(len(samples)*40, tuple(measured))


class PoseTests(unittest.TestCase):
    def setUp(self):
        self.tree = dual.observe(states(), **LIMITS)

    def test_spec_examples(self):
        for lang in ("", ".zh-CN"):
            self.assertEqual(blocks(f"docs/DUAL-ARM{lang}.md", "rcl"), [SOURCE.strip()])

    def test_timing_midpoint_and_side_convention(self):
        check_tree(self.tree)
        self.assertEqual(validate(compile_rcl(SOURCE), self.tree), 800)
        plan = dual.plan(SOURCE, self.tree)
        self.assertEqual(len(plan), 20)
        self.assertEqual(plan[9]["left"]["position_m"], [-0.25, 0, 0.9])
        self.assertAlmostEqual(plan[9]["right"]["orientation_xyzw"][2], -math.sin(math.pi/8))
        self.assertAlmostEqual(plan[9]["right"]["fraction"], 0.3)
        self.assertEqual(dual.read_states(self.tree), states())
        self.assertEqual(dual.plan(dual.program([(800, plan[-1])]), self.tree), plan)

    def test_sign_singularity_and_unit_tolerance(self):
        p = [0, 0, 0, 1]
        self.assertEqual(slerp(p, [0, 0, 0, -1], 0.5), p)
        self.assertEqual(angle(p, [0, 0, 0, -1]), 0)
        self.assertAlmostEqual(slerp(p, [0, 0, -1, 0], 0.5)[2], -math.sqrt(0.5))
        self.assertAlmostEqual(angle(p, [0, 1, 0, 0]), math.pi)
        for bad in ("0,0,0,0", "1,0,0,1", "0,0,1", "0,0,0,1rad", "0,0,0,1.0000000"):
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                compile_rcl(COMMAND.replace("0,0,0,1", bad))

    def test_group_frame_and_relative_resolution(self):
        scene = self.tree["scene"]
        scene.update(body_yaw_rad=math.pi/2, objects={"dot": {"position_m": [-0.2, 0, 0.8]}})
        node = next(n for n in self.tree["nodes"] if n["path"] == "left.tool")
        limits = dict(enabled=True, min_ms=40, max_ms=2000, locks=["left.tool"])
        node["actions"].update(
            reach=dict(limits, frame="world", low_m=[-1, -1, 0], high_m=[1, 1, 2],
                       modes=["track", "linear"], tolerance_m=0.01),
            rotate=dict(limits, frame="body", axes=["x"], max_rad=math.pi, tolerance_rad=0.05),
            move=dict(limits, frame="body", directions=["forward"], max_m=0.2, tolerance_m=0.01))
        source = ('rcl("dual_arm/0.3").left.tool.reach(dot,80ms).left.tool.move(forward,60mm,body,80ms)'
                  '.left.tool.rotate(x,90deg,body,80ms).wait(40ms)')
        before = deepcopy(self.tree)
        plan = dual.plan(source, self.tree)
        self.assertEqual(self.tree, before)
        self.assertEqual(len(plan), 7)
        self.assertEqual(plan[0]["left"]["position_m"], [-0.2, 0, 0.8])
        linear = dual.plan(source.replace("dot,80ms", "dot,linear,80ms"), self.tree)
        self.assertEqual(linear[0]["left"]["position_m"], [-0.25, 0, 0.8])
        self.assertEqual(plan[1]["left"]["position_m"], [-0.2, 0, 0.8])
        self.assertAlmostEqual(plan[-1]["left"]["position_m"][1], .06)
        self.assertAlmostEqual(plan[-1]["left"]["position_m"][0], -.2)
        self.assertAlmostEqual(plan[-1]["left"]["orientation_xyzw"][1], math.sqrt(.5))
        self.assertEqual(plan[-1]["right"], states()["right"])

    def test_version_and_capability_bounds(self):
        for profile in ("arm/0.2", "humanoid/0.2", "humanoid/0.1", "custom/0.3"):
            with self.assertRaises(RCLError):
                compile_rcl(COMMAND.replace("dual_arm/0.3", profile))
        for src, code in [(COMMAND.replace("1m,", "3m,"), "LIMIT"),
                          (COMMAND.replace("160ms", "123ms"), "TIME_GRID"),
                          (SOURCE.replace("right.tool", "left.tool"), "CONFLICT"),
                          (COMMAND.replace("left.tool", "left.gripper"), "UNSUPPORTED")]:
            with self.assertRaises(RCLError) as exc:
                dual.plan(src, self.tree)
            self.assertEqual(exc.exception.detail["code"], code)
        broken = deepcopy(self.tree)
        broken["scene"]["sites"].clear()
        with self.assertRaises(ValueError):
            check_tree(broken)

    def test_shorter_arm_holds_and_waits(self):
        src = SOURCE.replace("left.gripper.curl(60%,800ms)", "left.gripper.curl(60%,400ms)")
        plan = dual.plan(src + ".wait(80ms)", self.tree)
        self.assertEqual(len(plan), 22)
        self.assertEqual(plan[9]["left"]["fraction"], 0.6)
        self.assertEqual(plan[-1], plan[19])
        self.assertIsNot(plan[-1], plan[19])

    def test_translation_and_rotation_pass_independently(self):
        fixture = Fixture()
        device = Adapter(fixture)
        fixture.error = 0.1
        receipt = device.run("rotate", device.observe()["snapshot"], COMMAND+".wait(200ms)")
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["elapsed_ms"], 160)
        self.assertAlmostEqual(receipt["reports"][0]["error"]["m"], 0)
        self.assertAlmostEqual(receipt["reports"][0]["error"]["rad"], 0.1)
        self.assertEqual(fixture.tick, 4)
        fixture.error = 0
        receipt = device.run("both", device.observe()["snapshot"], SOURCE)
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(len(receipt["reports"]), 4)

    @unittest.skipUnless(Draft202012Validator, "Optional dependency: jsonschema")
    def test_schemas(self):
        host = Adapter(Fixture())
        program = compile_rcl(SOURCE)
        receipt = host.run("a", host.observe()["snapshot"], SOURCE)
        check_schema(receipt, "receipt")
        for name, value in (("tree", self.tree), ("program", program)):
            check_schema(value, name)
            with self.assertRaises(ValueError):
                check_schema(dict(value, profile="arm/0.2"), name)
        receipt["reports"][0]["error"] = 0
        with self.assertRaises(ValueError):
            check_schema(receipt, "receipt")
