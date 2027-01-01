"""Treat each 4 ms switch sample as evidence, including a quick release and bounce."""

import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from itertools import islice

from benchmarks.walking import read
from integrations.rua.assets import DEFAULT, MOUNTS
from integrations.rua.buttons import calibration as c
from rcl import RCLError
from rcl.compact import COMPACT


class Signals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stream = read(c.OUT)
        try:
            cls.bounce = next(stream)
            cls.stroke = next(islice(stream, 29, None))
        finally:
            stream.close()

    def test_retriggering_can_hide_behind_small_duration_error(self):
        for result, ok in ((self.bounce, False), (self.stroke, True)):
            case = result["case"]
            summary = c.inspect(result, case["source"], rails=case["offset_mm"])
            self.assertLessEqual(summary["max_error_ms"], 8)
            self.assertIs(summary["passed"], ok)
            self.assertIs(summary["retrigger"], not ok)
            self.assertEqual(summary["skew_ms"], 0 if ok else None)

    def test_changed_records_rejected_even_if_sample_hash_is_recomputed(self):
        source = self.stroke["case"]["source"]
        start = self.stroke["run"]["receipt"]["reports"][0]["active_samples"].index(True)
        for key in ("depth", "load", "inactive", "onset", "final", "mixed", "tick", "missing", "snapshot",
                    "report", "rail", "integer", "target", "robot", "corruption"):
            with self.subTest(key=key), self.assertRaises((ValueError, RCLError)):
                row = deepcopy(self.stroke)
                samples = row["samples"]
                record = row["run"]
                if key == "depth":
                    samples[start+2][0] = 0
                elif key == "load":
                    for sample in samples:
                        sample[4] = 0
                elif key == "inactive":
                    samples[start][1] = c.DEPTH_UM
                elif key == "onset":
                    samples[0][0] = c.DEPTH_UM
                elif key == "final":
                    samples[-1][0] += 1
                elif key == "mixed":
                    samples[start][0] = True
                elif key == "tick":
                    record["after"]["scene"]["tick"] -= 1
                elif key == "missing":
                    row["joints"].pop()
                elif key == "snapshot":
                    record["after"]["snapshot"] = record["receipt"]["after"] = "other"
                elif key == "report":
                    record["receipt"]["reports"][1]["active_samples"][start] = False
                elif key == "rail":
                    record["before"]["scene"]["objects"]["a"]["position_m"][1] += .002
                elif key == "integer":
                    record["receipt"]["reports"][1]["contact_verified"] = 1
                elif key == "target":
                    record["source"] = source.replace("a,", "b,")
                elif key == "robot":
                    record["after"]["robot"] = "other"
                elif key == "corruption":
                    row["joints"][2][3] += .001
                if key != "corruption":
                    row["sensor_sha256"] = c.digest(samples, row["joints"])
                c.inspect(row, source, rails=row["case"]["offset_mm"])

    def test_each_rail_sees_all_single_and_paired_targets(self):
        cases = list(c.cases())
        self.assertEqual(len(cases), 45+96)
        for rails in c.RAILS:
            rows = [r for r in cases if r["offset_mm"] == list(rails)]
            self.assertEqual(len({r["source"] for r in rows}), 24)
            self.assertEqual(sum(r["source"].startswith("parallel(") for r in rows), 12)


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with a rendering backend")
class Simulated(unittest.TestCase):
    def test_serial_parallel_and_wait(self):
        from integrations.rua.buttons.device import Station

        station = Station()
        self.addCleanup(station.close)
        rails = (10, -10)
        for source, elapsed in ((c.call("c", 320)+"\n"+c.call("a", 320), 5440),
                                (c.pair("db", 640), 3040), ("wait_ms(2880)", 2880)):
            host = station.reset(offset_mm=rails)
            self.assertEqual(host.check(host.observe()["snapshot"], source, syntax=COMPACT)["status"], "valid")
            raw = c.execute(station, host, source)
            self.assertEqual(raw["run"]["receipt"]["elapsed_ms"], elapsed)
            self.assertTrue(c.inspect(raw, source, rails=rails)["passed"])

    def test_out_of_calibration_or_wrong_side(self):
        from integrations.rua.buttons.device import Station

        station = Station()
        self.addCleanup(station.close)
        with self.assertRaises(ValueError):
            station.reset(offset_mm=(0, 17))
        host = station.reset()
        result = host.run("wrong", host.observe()["snapshot"], "right.tool.press_ms(b,480)", syntax=COMPACT)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(station.tick, 0)
