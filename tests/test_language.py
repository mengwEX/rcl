import math
import unittest

from rcl import RCLError, compile_rcl
from rcl.language import budget

HEADER = 'rcl("humanoid/0.1")'


class LanguageTests(unittest.TestCase):
    def assert_error(self, source, code):
        with self.assertRaises(RCLError) as caught:
            compile_rcl(source)
        self.assertEqual(caught.exception.detail["code"], code)

    def test_comments_whitespace_and_canonical_form(self):
        program = compile_rcl("""// 机器人自身的左侧
            rcl("humanoid/0.1")
                .parallel(head.rotate(z, -90deg, body, 500ms),
                          left.hand.move(up, 8cm, body, 700ms))
                .wait(200ms) // one group has ended
                .left.hand.index.curl(35%, 250ms)""")
        self.assertEqual(program, {"profile": "humanoid/0.1", "steps": [
            {"do": [
                {"op": "rotate", "target": "head", "axis": "z",
                 "angle_rad": -math.pi / 2, "frame": "body", "ms": 500},
                {"op": "move", "target": "left.hand", "direction": "up",
                 "distance_m": 0.08, "frame": "body", "ms": 700}
            ]},
            {"wait_ms": 200},
            {"do": [{"op": "curl", "target": "left.hand.index",
                     "fraction": 0.35, "ms": 250}]}
        ]})
        self.assertEqual(budget(program["steps"]), 1150)

    def test_equivalent_lengths(self):
        programs = [compile_rcl(HEADER + f".left.hand.move(up,{v},body,300ms)")
                    for v in ("0.035m", "3.5cm", "35mm")]
        self.assertEqual(programs[0], programs[1])
        self.assertEqual(programs[1], programs[2])

    def test_angle_units(self):
        for value, expected in (("-180deg", -math.pi), ("0.4rad", 0.4)):
            action = compile_rcl(HEADER + f".head.rotate(y,{value},body,300ms)")
            self.assertEqual(action["steps"][0]["do"][0]["angle_rad"], expected)

    def test_diagnostics(self):
        with self.assertRaises(RCLError) as caught:
            compile_rcl(HEADER + "\n.wait(3)")
        self.assertEqual(caught.exception.detail["line"], 2)
        self.assertEqual(caught.exception.detail["column"], 7)

    def test_bad_units_and_ranges(self):
        for part, code in [
            ("wait(1s)", "UNIT"), ("wait(1.0ms)", "UNIT"),
            ("wait(0ms)", "RANGE"), ("wait(10001ms)", "RANGE"),
            ("left.hand.move(up, 2, body, 200ms)", "UNIT"),
            ("left.hand.move(up, 2 mm, body, 200ms)", "UNIT"),
            ("left.hand.move(up, 1e2cm, body, 200ms)", "UNIT"),
            ("left.hand.move(up, -3cm, body, 200ms)", "RANGE"),
            ("left.hand.move(up, 0m, body, 200ms)", "RANGE"),
            ("left.hand.curl(101%, 200ms)", "RANGE"),
            ("left.hand.curl(NaN, 200ms)", "SYNTAX"),
            ("left.hand.curl(3.1234567%, 200ms)", "UNIT"),
            ("head.rotate(x, 0rad, body, 500ms)", "RANGE"),
            ("head.rotate(x, 181deg, body, 500ms)", "RANGE"),
        ]:
            with self.subTest(part=part):
                self.assert_error(HEADER + "." + part, code)

    def test_rejects_other_languages_and_unknown_versions(self):
        for source in ["", HEADER, "import os", HEADER + ".wait(1ms);",
                       HEADER + ".wait(1ms) + 1", HEADER + ".wait(1ms).exit()",
                       HEADER + ".parallel(left.hand.curl(50%, 200ms))",
                       HEADER + ".parallel(wait(1ms),wait(2ms))",
                       HEADER + ".parallel(parallel(),wait(1ms))"]:
            with self.subTest(source=source):
                self.assert_error(source, "SYNTAX")
        self.assert_error('rcl("humanoid/1.0").wait(1ms)', "PROFILE")
        self.assert_error(HEADER + ".left.hand.torque(1)", "OP")

    def test_budget(self):
        compile_rcl(HEADER + ".wait(10000ms)")
        compile_rcl(HEADER + ".wait(1ms)" * 32)
        member = "left.hand.curl(30%,200ms)"
        for extra in [".wait(10000ms).wait(1ms)", ".wait(1ms)" * 33,
                      ".parallel(" + ",".join([member] * 5) + ")",
                      ".parallel(" + ",".join([member] * 4) + ")" + ".wait(1ms)" * 29,
                      ".wait(1ms)//" + "测" * 5500]:
            with self.subTest(start=extra[:40]):
                self.assert_error(HEADER + extra, "BUDGET")
