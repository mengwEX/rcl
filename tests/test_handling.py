"""Compact handling sequences remain fully previewable and require explicit device support."""

import importlib.util
import unittest
from copy import deepcopy

from rcl import RCLError, compile_rcl
from rcl.adapter import Adapter
from rcl.compact import COMPACT, catalog, expand
from rcl.conformance import check_catalog, check_schema, check_tree
from rcl.handling import pickup_access
from rcl.usage import examples

from .test_contact import ContactArm
from .test_contract import Draft202012Validator

SHORT = dict(gripper="tool.gripper", lift_mm=100, delivery="reach", retreat_mm=0, capture_m=.022)
TABLE = dict(SHORT, delivery="approach", retreat_mm=100)
COLUMN = dict(radius_m=.04, height_m=.125)
PICK = "tool.pick(block)"
PLACE = "tool.place(goal)"
FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco"))


class HandlingTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["nodes"][1]["handling"] = dict(SHORT)
        self.grip = self.tree["nodes"][2]
        self.points = self.tree["scene"]["objects"]

    def occupied(self):
        self.grip["state"].update(gap_m=.049, fraction=.3875)
        self.points["block"]["position_m"] = list(self.tree["scene"]["sites"]["tool"]["position_m"])

    def test_only_the_advertised_role_and_stage(self):
        check_tree(self.tree)
        c = catalog(self.tree)
        self.assertEqual(c["calls"]["tool.pick"]["locks"], ["tool", "tool.gripper"])
        self.assertNotIn("tool.place", c["calls"])
        self.assertIn("tool.pick", examples(self.tree)["examples"])
        chain = compile_rcl(expand(PICK, self.tree))["steps"]
        self.assertEqual([s["do"][0]["op"] for s in chain], ["curl", "path", "clamp", "move"])
        self.occupied()
        self.assertEqual([s["do"][0]["op"] for s in compile_rcl(expand(PLACE, self.tree))["steps"]],
                         ["reach", "curl"])
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        self.assertEqual([s["do"][0]["op"] for s in compile_rcl(expand(PLACE, self.tree))["steps"]],
                         ["path", "curl", "move"])
        with self.assertRaises(ValueError):
            check_catalog(self.tree, c)
        with self.assertRaisesRegex(RCLError, "Reobserve"):
            expand(PICK, self.tree)

    def test_role_and_batch_guards(self):
        for source, code in [(PLACE, "PRECONDITION"), ("tool.pick(goal)", "ROLE"),
                             ("tool.pick(unknown)", "NO_REFERENCE"), ("tool.pick(block,800ms)", "LIMIT"),
                             ("tool.pick(block,goal)", "ARITY"), (PICK+"\nwait_ms(200)", "BATCH"),
                             (f"parallel({PICK},tool.gripper.curl_pct(0))", "BATCH"),
                             ("wait_ms(200)."+PICK, "BATCH")]:
            with self.assertRaises(RCLError) as err:
                expand(source, self.tree)
            self.assertEqual(err.exception.detail["code"], code)
        self.occupied()
        with self.assertRaisesRegex(RCLError, "target"):
            expand("tool.place(block)", self.tree)

    def test_ambiguous_aperture_does_not_offer_sequences(self):
        self.grip["state"]["gap_m"] = .05
        for i in range(2):
            if i:
                self.occupied()
                self.points["other"] = deepcopy(self.points["block"])
            menu = catalog(self.tree)["calls"]
            self.assertNotIn("tool.pick", menu)
            self.assertNotIn("tool.place", menu)
            self.assertIn("tool.gripper.curl_pct", menu)

    def test_conformance(self):
        for field, value in [("gripper", "body"), ("lift_mm", 0), ("lift_mm", True),
                             ("retreat_mm", 999), ("capture_m", .12), ("delivery", "throw")]:
            t = deepcopy(self.tree)
            t["nodes"][1]["handling"][field] = value
            with self.assertRaises(ValueError):
                check_tree(t)
        self.grip["actions"]["clamp"].update(enabled=False, reason="offline")
        with self.assertRaises(ValueError):
            check_tree(self.tree)

    def test_pickup_column_uses_only_registered_objects_in_the_measured_column(self):
        tool = self.tree["nodes"][1]
        self.assertIsNone(pickup_access(self.tree, tool))
        x, y, z = self.points["block"]["position_m"]
        self.points.update(top=dict(role="object", position_m=[x, y, z+.05]),
                           tall=dict(role="object", position_m=[x, y, z+.15]),
                           pad=dict(role="target", position_m=[x, y, z+.02]),
                           side=dict(role="object", position_m=[x+.041, y, z+.01]))
        prior = expand(PICK, self.tree)
        tool["handling"]["pickup_column"] = dict(COLUMN)
        check_tree(self.tree)
        check_catalog(self.tree, catalog(self.tree))
        self.assertEqual(pickup_access(self.tree, tool)["block"], ["top"])
        with self.assertRaises(RCLError) as caught:
            expand(PICK, self.tree)
        self.assertEqual(caught.exception.detail["code"], "BLOCKED")
        self.assertEqual(caught.exception.detail["target"], "block")
        self.assertEqual(caught.exception.detail["blocked_by"], ["top"])
        self.points["top"]["position_m"][2] = z-.01
        self.assertEqual(pickup_access(self.tree, tool)["block"], [])
        self.assertEqual(expand(PICK, self.tree), prior)

    def test_pickup_column_validation(self):
        for col in (None, [], {}, dict(COLUMN, extra=True), dict(COLUMN, radius_m=True),
                    dict(COLUMN, radius_m=0), dict(COLUMN, height_m=-1),
                    dict(COLUMN, height_m=float("inf")), dict(COLUMN, radius_m=float("nan"))):
            self.tree["nodes"][1]["handling"]["pickup_column"] = col
            with self.assertRaises(ValueError):
                check_tree(self.tree)

    def test_quoting_is_an_opt_in_for_identifiers_only(self):
        quoted = 'tool.sweep("block","goal")'
        with self.assertRaises(RCLError):
            expand(quoted, self.tree)
        tree = dict(self.tree, quoted_names=True)
        self.assertIs(catalog(tree)["quoted_names"], True)
        for q, bare in [(quoted, "tool.sweep(block,goal)"), ('tool.pick("block")', PICK),
                        ('tool.move_mm("up",10)', "tool.move_mm(up,10)"),
                        ('tool.offset_mm("block",0,0,5)', "tool.offset_mm(block,0,0,5)")]:
            self.assertEqual(expand(q, tree), expand(bare, tree))
        for bad in ['tool.reach("block/goal")', 'tool.reach("block.goal")', "tool.reach('block')",
                    'tool.move_mm("UP",10)', 'tool.reach_mm("10",0,0)', 'tool.pick("block,goal")']:
            with self.assertRaises(RCLError):
                expand(bad, tree)
        with self.assertRaises(ValueError):
            check_catalog(tree, catalog(self.tree))
        with self.assertRaises(ValueError):
            check_tree(dict(tree, quoted_names=1))

    @unittest.skipUnless(Draft202012Validator, "Install jsonschema")
    def test_published_schemas(self):
        tree = dict(self.tree, quoted_names=True)
        check_schema(tree, "tree")
        tree["nodes"][1]["handling"]["pickup_column"] = dict(COLUMN)
        check_schema(tree, "tree")
        check_schema(catalog(tree), "catalog")
        self.occupied()
        check_schema(catalog(tree), "catalog")


@unittest.skipUnless(FETCH, "Run bash scripts/setup-contact.sh")
class PhysicalHandlingTests(unittest.TestCase):
    def test_all_fetch_device_probes_preserve_measurements(self):
        from integrations.rua.contact.fetch import Driver, Recorder, environment
        from integrations.rua.contact.fetch_calibration import ROOT, SEEDS, choose, read
        from integrations.rua.contact.fetch_trials import outcome
        fit = choose(list(read(ROOT/"fetch-calibration.jsonl.gz")))
        profile = fit["profiles"]["pick"]
        calibration = next(d for d in read(ROOT/"fetch-calibration.jsonl.gz")
                           if d["task"] == "pick" and d["spec"] == profile["approach"])
        from integrations.rua.rsi import fingerprint
        with environment("pick") as env:
            for seed, expected in zip(SEEDS, calibration["rows"]):
                record = Recorder(env, seed)
                driver = Driver(record.start, record.step, **profile, handling=SHORT)
                host = Adapter(driver)
                token = host.observe()["snapshot"]
                check = host.check(token, PICK, syntax=COMPACT, preview=True)
                self.assertEqual(check["planned_ms"], 1240)
                self.assertEqual(driver.tick, 0)
                self.assertEqual(host.run("up", token, PICK, syntax=COMPACT)["status"], "succeeded")
                self.assertNotIn("tool.pick", host.catalog()["calls"])
                self.assertIn("tool.place", host.catalog()["calls"])
                self.assertEqual(host.check(token, PLACE, syntax=COMPACT)["error"]["code"], "STALE")
                target = "tool.reach(goal)" if expected["outcome"]["high"] else PLACE
                host.run("delivery", host.observe()["snapshot"], target, syntax=COMPACT)
                trace = record.finish(driver)
                self.assertEqual(fingerprint(trace), expected["trace"])
                self.assertEqual(outcome("pick", trace), expected["outcome"])

    def test_lost_load_prevents_release(self):
        from integrations.rua.tabletop.world import PROFILE, Driver, Recorder, World
        log = Recorder(World(), "match", 12000)
        driver = Driver(log.start, log.step, **PROFILE, handling=TABLE)
        host = Adapter(driver)
        host.run("take", host.observe()["snapshot"], "tool.pick(b)", syntax=COMPACT)
        t = host.observe()
        self.assertIn("tool.place", catalog(t)["calls"])
        t["scene"]["objects"]["b"]["position_m"][0] += .1
        self.assertNotIn("tool.place", catalog(t)["calls"])
