"""A completed wait alone is no evidence of physical stillness."""

import json
import math
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from rcl import RCLError
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_schema
from rcl.receipt import verify_wait

from .test_contract import Draft202012Validator
from .test_move_reference import MOVE, Tool, execute
from .test_physics import ENABLED


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.host = Adapter(Tool())
        execute(self.host, "init", "wait_ms(40)")
        self.step = execute(self.host, "wait", "wait_ms(80).wait_ms(80)")
        before, _, result, after = self.step
        sites = before["scene"]["sites"]
        xyz = {k: v["position_m"] for k, v in sites.items()}
        self.trace = {k: result[k] for k in ("before", "after", "request_id")}
        self.trace["samples"] = [{"tick": t, "positions_m": deepcopy(xyz)}
                                 for t in range(before["scene"]["tick"]+1, after["scene"]["tick"]+1)]
        self.args = {"paths": list(sites), "trace": self.trace, "max_drift_m": .015,
                     "request_id": "wait", "syntax": COMPACT}

    def test_intermediate_excursion_in_peer_recovered_before_end(self):
        result = verify_wait(*self.step, **self.args)
        self.assertTrue(result["within_limit"])
        self.assertEqual(result["elapsed_ms"], 160)
        self.assertEqual(result["peak_tick"], {"left.tool": 1, "right.tool": 1})
        self.trace["samples"][1]["positions_m"]["right.tool"][1] = .032
        result = verify_wait(*self.step, **self.args)
        self.assertFalse(result["within_limit"])
        self.assertEqual(result["peak_tick"], {"left.tool": 1, "right.tool": 3})
        self.assertEqual(result["peak_m"]["right.tool"], .032)
        self.args["max_drift_m"] = .032
        self.assertTrue(verify_wait(*self.step, **self.args)["within_limit"])

    def test_incomplete_or_misbound_trace(self):
        for field, values in (("max_drift_m", [True, -1, math.inf, "1", math.nan]), ("trace", [{}, []]),
                              ("paths", [[], "left.tool", ["other"], ["right.tool"]*2, ["left.tool"]]),
                              ("request_id", ["other"])):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(RCLError):
                    verify_wait(*self.step, **{**self.args, field: value})
        for key in ("request_id", "before", "after"):
            with self.subTest(key=key), self.assertRaises(RCLError):
                verify_wait(*self.step, **{**self.args, "trace": {**self.trace, key: "other"}})
        samples = self.trace["samples"]
        for broken in [samples[:3], samples[::-1], [samples[0]]*4, samples+[samples[3]]]:
            with self.assertRaises(RCLError):
                verify_wait(*self.step, **{**self.args, "trace": {**self.trace, "samples": broken}})
        for path, bad in [((0, "tick"), 2.0), ((1, "tick"), 2), ((1, "positions_m"), {}),
                          ((0, "positions_m", "left.tool"), [True, 0, 0]),
                          ((0, "positions_m", "right.tool"), [math.nan, 0, 1]),
                          ((-1, "positions_m", "right.tool"), [.29, 0, .8])]:
            with self.subTest(path=path), self.assertRaises(RCLError):
                args = deepcopy(self.args)
                node = args["trace"]["samples"]
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = bad
                verify_wait(*self.step, **args)

    def test_changed_site_or_moving_program(self):
        step = deepcopy(self.step)
        step[-1]["scene"]["sites"]["left.tool"]["site"] = "other"
        with self.assertRaises(RCLError):
            verify_wait(*step, **self.args)
        moving = execute(Adapter(Tool()), "wait", MOVE)
        with self.assertRaisesRegex(RCLError, "only waits"):
            verify_wait(*moving, **self.args)

    @unittest.skipUnless(Draft202012Validator, "Install the schema extra")
    def test_offline_schema(self):
        check_schema(self.trace, "wait-trace")
        self.trace["samples"][0]["positions_m"]["left.tool"].pop()
        with self.assertRaises(ValueError):
            check_schema(self.trace, "wait-trace")

    def test_cli_requires_independent_paths_and_drift_bound(self):
        with TemporaryDirectory() as tmp:
            before, code, result, after, log = [Path(tmp)/n for n in ("before", "code", "result", "after", "log")]
            for dest, data in zip((before, code, result, after, log), (*self.step, self.trace), strict=True):
                dest.write_text(data if dest == code else json.dumps(data))
            base = [sys.executable, "-m", "rcl.conformance", before, code, "--syntax", COMPACT, "--receipt", result,
                    "--after", after, "--request-id", "wait", "--wait-trace", log, "--wait-path", "left.tool",
                    "--wait-path", "right.tool"]
            valid = [*base, "--max-drift-m", "0"]
            ok = subprocess.run(valid, capture_output=True, text=True, check=True)
            self.assertIn('"within_limit": true', ok.stdout)
            for wrong in [base, [*base, "--max-drift-m", "nan"], [*valid, "--superseded"]]:
                self.assertEqual(subprocess.run(wrong, capture_output=True).returncode, 2)
            log.write_text(log.read_text().replace('"tick": 2', '"tick": 3,"tick": 2'))
            self.assertEqual(subprocess.run(valid, capture_output=True).returncode, 2)
            self.trace["samples"][1]["positions_m"]["right.tool"][0] = .27
            log.write_text(json.dumps(self.trace))
            fail = subprocess.run(valid, capture_output=True, text=True)
            self.assertEqual(fail.returncode, 2)
            self.assertIn("OUT_OF_TOLERANCE", fail.stderr)
            self.assertIn('"within_limit": false', fail.stdout)


@unittest.skipUnless(ENABLED, "Run bash scripts/setup-sim.sh for G1 tests")
class WaitPhysicsTest(unittest.TestCase):
    def test_hand_feedback_and_next_command(self):
        from rcl.sim import Humanoid

        with Humanoid("stand", "g1") as robot:
            def measure(hold_hands, split):
                readings = []
                robot.hold_hands = hold_hands
                robot.reset(65203)
                self.assertFalse(robot._holding_hands)
                execute(robot, "ready", "body.stand(2000ms)")
                execute(robot, "first", "right.hand.move_mm(down,24,800ms)")
                sites = robot.observe()["scene"]["sites"]
                robot.on_tick = lambda bot, _: readings.append([
                    math.dist(bot.u.data.site(s+"_hand").xpos, sites[s+".hand"]["position_m"])
                    for s in ("left", "right")])
                execute(robot, "pause", "wait_ms(400).wait_ms(400)" if split else "wait_ms(800)")
                robot.on_tick = None
                self.assertEqual(len(readings), 40)
                self.assertIs(robot._holding_hands, hold_hands)
                if hold_hands:
                    execute(robot, "next", "right.hand.move_mm(forward,20,800ms)")
                    self.assertFalse(robot._holding_hands)
                return readings
            baseline = measure(False, False)
            corrected = measure(True, False)
            self.assertEqual(corrected, measure(True, True))
            self.assertGreater(max(x[0] for x in baseline), .015)
            self.assertLess(max(map(max, corrected)), .005)

    def test_wrong_adapter_or_control_mode_rejected(self):
        from rcl.sim import Humanoid

        for robot, balance, option in (("g1", False, True), ("h1", True, True), ("g1", True, 1)):
            with self.assertRaises(ValueError):
                Humanoid("stand", robot, balance=balance, hold_hands=option)
