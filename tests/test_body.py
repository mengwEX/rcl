import unittest
from copy import deepcopy

from rcl.body import SYNTAX, compile_body, preview_angles
from rcl.language import RCLError

from .test_contract import blocks
from .test_physics import ENABLED, SCRIPTS


class BodySyntax(unittest.TestCase):
    def setUp(self):
        self.view = {
            "syntax": SYNTAX,
            "snapshot": "s",
            "min_ms": 100,
            "tick_ms": 20,
            "remaining_ms": 12000,
            "sites": {
                "pad": {"curl_pct": {"min": 0, "max": 100, "min_ms": 100, "max_ms": 900, "locks": ["a"]}}
            },
            "contacts": {"foot": True},
            "joints": {
                "axis": {
                    "writable": True,
                    "deg": 10,
                    "min_deg": -20,
                    "max_deg": 20,
                    "rate_deg_s": 30,
                    "locks": ["a"],
                    "flexion_sign": -1,
                },
                "tendon": {"writable": False, "reason": "coupled", "deg": 0},
            },
        }

    def test_expansion(self):
        source = """start = angle_deg(axis)
for _ in range(2):
    pose(500, flex_deg(axis, +5))
    require_deg(axis, start - 5, 1)
    require_contact(foot)
    pose(500, to_deg(axis, start))"""
        original = deepcopy(self.view)
        plan = compile_body(source, self.view)
        preview_angles(plan, self.view)
        self.assertEqual(self.view, original)
        self.assertEqual(plan["planned_ms"], 2000)
        self.assertEqual(len(plan["groups"]), 8)
        self.assertEqual(plan["groups"][0]["targets"][0]["value"], -5)

    def test_diagnostics(self):
        with self.assertRaises(RCLError) as caught:
            compile_body("pose(200, to_deg(axis, 12), curl_pct(pad,40))", self.view)
        detail = caught.exception.detail
        self.assertEqual(detail["target"]["path"], "pad")
        self.assertEqual(detail["conflicts"][0]["owner"]["path"], "axis")
        with self.assertRaises(RCLError) as caught:
            compile_body("hold(250)", self.view)
        self.assertEqual(caught.exception.detail["next_grid_ms"], 260)

    def test_examples_match_translations(self):
        scripts = [(SCRIPTS / name).read_text().strip() for name in ("paired.body", "flex.body")]
        for suffix in ("", ".zh-CN"):
            self.assertEqual(blocks("docs/BODY" + suffix + ".md", "body"), scripts)
            self.assertEqual(blocks("README" + suffix + ".md", "body"), scripts[:1])

    def test_rejections(self):
        for source in [
            "exec('hold(200)')",
            "import os",
            "while True: hold(200)",
            "hold(ms=100)",
            "hold(100.0)",
            "hold(True)",
            "pose(200, by_deg(axis, 1e999))",
            "pose(200, by_deg(axis, " + "-" * 100 + "1))",
            "pose(200, by_deg(axis, 1*1))",
            "pose(200, to_deg(axis, 12), curl_pct(pad,40))",
            "pose(200, by_deg(tendon,1))",
            "x=angle_deg(axis)\npose(200,curl_pct(pad,x))",
            "hold(101)",
            "hold(10100)",
            "for _ in range(9): hold(200)",
            "for _ in range(8):\n    for _ in range(8): hold(100)",
            "pose(200, to_deg(axis, -20))",
            "pose(500,by_deg(axis,6))\npose(500,by_deg(axis,6))",
            "hold(200)\nx=angle_deg(axis)",
            "pose(100, to_deg(missing, 1))",
        ]:
            with self.subTest(source=source), self.assertRaises(RCLError):
                preview_angles(compile_body(source, self.view), self.view)


@unittest.skipUnless(ENABLED, "Install HumanoidBench using scripts/setup-sim.sh")
class BodySimulation(unittest.TestCase):
    def device(self, robot):
        from rcl.sim.body import Body

        dev = Body(robot, seed=4)
        self.addCleanup(dev.close)
        return dev

    def test_hand_and_resource_conflicts(self):
        dev = self.device("h1hand")
        view = dev.observe()
        s = view["snapshot"]
        self.assertEqual(view["joints"]["left.hand.index.j2"]["reason"], "coupled")
        self.assertEqual(view["joints"]["left.knee.pitch"]["reason"], "balance")
        for src in [
            "pose(800, shift_mm(left.hand, up, 40), by_deg(left.elbow.pitch, 4))",
            "pose(800, shift_mm(left.hand.index,toward_palm,8),curl_pct(left.hand.index,40))",
        ]:
            self.assertEqual(dev.check(s, src)["error"]["code"], "CONFLICT")
        self.assertEqual(dev.observe(), view)
        program = (SCRIPTS / "paired.body").read_text()
        result = dev.run("pair", s, program)
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(len(result["reports"]), 3)
        self.assertEqual(dev.run("pair", s, program), result)
        self.assertEqual(dev.run("pair", s, "hold(500)")["error"]["code"], "ID_CONFLICT")
        self.assertEqual(dev.run("stale", s, program)["error"]["code"], "STALE")
        self.assertEqual(dev.observe()["time_ms"] - view["time_ms"], 1000)

    def test_gap_jacobian_matches_isolated_geometry(self):
        import math

        import mujoco

        dev = self.device("h1hand")
        view = dev.observe()
        key = "right.hand.thumb_index"
        m = dev.sim.u.model
        clone = mujoco.MjData(m)
        # Sample above the mesh distance solver's micrometre-scale noise.
        step_deg = 0.1
        for path in ("right.hand.thumb.j2", "right.hand.index.j4"):
            values = []
            for delta in (-step_deg, step_deg):
                clone.qpos[:] = dev.sim.u.data.qpos
                clone.qpos[m.jnt_qposadr[dev._ids[path]]] += math.radians(delta)
                mujoco.mj_forward(m, clone)
                values.append(1000 * mujoco.mj_geomDistance(m, clone, *dev._gap_pairs[key], 1.0, None))
            self.assertAlmostEqual(
                view["gap_slopes_mm_per_deg"][key][path], (values[1] - values[0]) / (2 * step_deg), delta=0.03
            )
        self.assertEqual(dev.observe(), view)

    def test_measured_gap_and_direction(self):
        dev = self.device("h1hand")
        view = dev.observe()
        key = "right.hand.thumb_index"
        start = view["gaps_mm"][key]
        src = """require_gap_mm(right.hand.thumb_index, 50, 120)
pose(800,shift_mm(right.hand.index,away_from_middle,8))
hold(300)
require_gap_mm(right.hand.thumb_index, 0, 1)
hold(300)"""
        result = dev.run("gap", view["snapshot"], src)
        self.assertEqual(result["error"]["code"], "GUARD")
        self.assertEqual(result["elapsed_ms"], 1100)
        movement, hold = result["measurements"]
        self.assertEqual(hold["gaps_mm"][key], result["error"]["actual_mm"])
        self.assertLess(movement["gaps_mm"][key], start - 1)
        self.assertGreaterEqual(movement["gap_ranges_mm"][key][1], start)
        action = result["reports"][0]["action"]
        self.assertEqual(action["direction"], "left")
        self.assertEqual(action["requested_direction"], "away_from_middle")

    def test_knees_and_mirrored_digits(self):
        dev = self.device("g1")
        view = dev.observe()
        self.assertEqual(view["sites"]["left.shin"]["joint"], "left.knee.pitch")
        result = dev.run("bend", view["snapshot"], (SCRIPTS / "flex.body").read_text())
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(result["elapsed_ms"], 3800)
        result = dev.run(
            "digits",
            result["after"],
            "pose(1000, flex_deg(left.hand.index.j1,15), flex_deg(right.hand.index.j1,15))",
        )
        self.assertEqual(result["status"], "succeeded", result)
        l, r = result["reports"]
        self.assertLess(l["actual"], -12)
        self.assertGreater(r["actual"], 12)

    def test_guard_cancels_remaining_groups(self):
        dev = self.device("h1")
        s = dev.observe()["snapshot"]
        unsupported = dev.check(s, "require_gap_mm(right.hand.thumb_index, 0, 20)\nhold(100)")
        self.assertEqual(unsupported["error"]["code"], "NO_TARGET")
        self.assertEqual(
            dev.check(s, "pose(800, flex_deg(left.elbow.pitch,5))")["error"]["code"], "UNSUPPORTED"
        )
        result = dev.run("guard", s, "hold(200)\nrequire_deg(left.elbow.pitch, 120, 0.1)\nhold(800)")
        self.assertEqual(result["error"]["code"], "GUARD")
        self.assertEqual(result["elapsed_ms"], 200)
        self.assertEqual(dev.observe()["snapshot"], result["after"])
