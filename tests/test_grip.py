"""An agent may explicitly repeat a closure setpoint over one finite tool chain."""

import unittest
from copy import deepcopy
from dataclasses import replace

from rcl import RCLError, compile_rcl, dual, grip
from rcl.compact import expand

from .test_dual import LIMITS, states


def tree(**kw):
    t = dual.observe(states(), **LIMITS, **kw)
    for n in t["nodes"]:
        if n["role"] == "tool":
            n["actions"]["move"] = dict(enabled=True, frame="body", directions=["up", "down"],
                                        max_m=0.2, min_ms=40, max_ms=4000, locks=[n["path"]],
                                        tolerance_m=0.01)
    return t


def form(side, chain="move_mm(up,60)", closure="60"):
    return f"with_curl_pct({closure},{side}.tool.{chain})"


class GripTest(unittest.TestCase):
    def test_equivalent_to_explicit_parallel_steps(self):
        for side in dual.SIDES:
            t = tree()
            g = grip.offer(t, side)
            self.assertEqual(g.public()["gripper"], side+".gripper")
            a = side+".tool.move_mm(up,60)"
            b = side+".tool.pose_mm(0,0,950,0,0,0,1,320ms)"
            c = side+".tool.move_mm(down,60,400ms)"
            src = f"with_curl_pct(61.5, {a}.\n {b}.{c})"
            expected = ".".join(f"parallel({call},{side}.gripper.curl_pct(61.5,{ms}ms))"
                                for call,ms in [(a,800), (b,320), (c,400)])
            bound = g.bind(src,t)
            self.assertEqual(bound,expected)
            steps = compile_rcl(expand(bound,t))["steps"]
            self.assertEqual([x["do"][1]["ms"] for x in steps],[800,320,400])
            self.assertEqual([x["do"][1]["fraction"] for x in steps],[0.615]*3)
            self.assertTrue(all(step["do"][1]["target"] == side+".gripper" for step in steps))
            with self.assertRaises(RCLError):
                expand(src,t)

    def test_reading_is_not_reused_as_the_target(self):
        t = tree()
        sample = dual.read_states(t)
        sample["left"]["fraction"] = 0.55
        g = grip.offer(t,"left")
        program = compile_rcl(expand(g.bind(form("left"),t),t))
        resolved = dual.cartesian_group(sample, program["steps"][0], t["scene"])
        path = list(dual.sample_group(sample, resolved, 40))
        self.assertGreater(path[0]["left"]["fraction"], 0.55)
        self.assertAlmostEqual(path[-1]["left"]["fraction"], 0.6)
        self.assertAlmostEqual(path[-1]["right"]["fraction"], 0)

    def test_locks_timing_and_observation(self):
        t = tree(remaining_ms=720)
        curl = next(n for n in t["nodes"] if n["path"] == "left.gripper")["actions"]["curl"]
        curl.update(min_ms=160,max_ms=480,max_fraction=0.7)
        g = grip.offer(t,"left")
        self.assertTrue(all(c["default_ms"] is None and c["min_ms"] == 160 and c["max_ms"] == 480
                            for c in g.public()["calls"]))
        self.assertIn("70,320ms",g.bind(form("left","move_mm(up,60,320ms)","70"),t))
        for src in (form("left"),form("left","move_mm(up,60,320ms)","71"),
                    form("left","move_mm(up,60,315ms)"),form("left","move_mm(up,60,120ms)"),
                    form("left","move_mm(up,60,400ms).left.tool.move_mm(down,60,400ms)")):
            with self.subTest(src=src),self.assertRaises(RCLError):
                g.bind(src,t)
        with self.assertRaises(RCLError):
            replace(g,side="right").bind(form("right"),t)
        changed = deepcopy(t)
        changed["nodes"][3]["state"]["fraction"] = 0.4
        for s in (changed,dict(t,snapshot="new")):
            with self.assertRaisesRegex(RCLError,"new grip"):
                g.bind(form("left","move_mm(up,60,320ms)"),s)
        curl["locks"] = ["left"]
        with self.assertRaisesRegex(RCLError,"independent"):
            grip.offer(t,"left")
        self.assertTrue(grip.offer(t,"right").public()["calls"])

    def test_undeclared_or_disabled_pairs(self):
        t = tree()
        for side in ("body","left.tool",None,0):
            with self.assertRaises(RCLError):
                grip.offer(t,side)
        t["nodes"][3]["actions"]["curl"].update(enabled=False,reason="blocked")
        with self.assertRaisesRegex(RCLError,"closure"):
            grip.offer(t,"left")
        self.assertIsNotNone(grip.offer(t,"right"))
        with self.assertRaises(RCLError):
            grip.offer(tree(remaining_ms=0),"right")

    def test_boundaries_and_injection(self):
        t = tree()
        g = grip.offer(t,"left")
        one = "left.tool.move_mm(up,1,40ms)"
        curl = "left.gripper.curl_pct(30)"
        for cut in ("",curl,one+"."+curl,one+".wait_ms(40)",one+"."+form("left"),one+"."+one.replace("left","right"),
                    "parallel("+one+","+curl+")",")",one+","+one,one+".",".".join([one]*17)):
            with self.subTest(chain=cut),self.assertRaises(RCLError):
                g.bind(f"with_curl_pct(60,{cut})",t)
        for src in (form("right"),form("left")+".wait_ms(80)",form("left",closure="60%"),
                    form("left",closure="-5"),form("left",closure="105"),form("left",closure="60.0000011"),
                    form("left","move_mm(up,222)"),form("left")+form("left"),"x"*16385):
            with self.subTest(src=src),self.assertRaises(RCLError):
                g.bind(src,t)
        self.assertEqual(len(compile_rcl(expand(g.bind("with_curl_pct(60,"+".".join([one]*16)+")",t),t))["steps"]),16)
