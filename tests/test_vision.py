"""Check public MCP traces and the inputs to the independent operator experiment."""

import hashlib
import importlib.util
import json
import unittest
from collections import Counter

from integrations.rua import call_examples, targeting
from integrations.rua.vision import messages, retry_with_examples
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree
from rcl.session import Session

from .test_contract import ROOT, blocks

LOGS = ROOT/"results/manual/vision"


def events(name):
    return [json.loads(line) for line in (LOGS/(name+".jsonl")).read_text(encoding="utf-8").splitlines()]


class VisionTests(unittest.TestCase):
    def test_same_source_on_a_hand_without_fingers_stops_before_execution(self):
        rows = events("h1")
        self.assertEqual([r["tool"] for r in rows], ["rcl_observe", "rcl_catalog", "rcl_check"])
        tree = rows[0]["result"]
        check_tree(tree)
        check_catalog(tree, rows[1]["result"])
        source = (ROOT/"examples/sim/gesture.rclc").read_text()
        self.assertEqual(rows[2]["args"]["source"], source)
        for robot in ("h1hand", "g1"):
            answer = next(r["result"]["raw"] for r in events(robot) if r["tool"] == "generate")
            self.assertEqual(answer, source.rstrip())
        host = Session()
        host._bind(tree)
        self.assertEqual(host.check(**rows[2]["args"]), rows[2]["result"])
        self.assertEqual(rows[2]["result"]["error"]["code"], "NO_TARGET")
        self.assertEqual(host.observe()["scene"]["tick"], 0)

    def test_live_operations_use_only_checked_sources_and_current_images(self):
        for name, count in (("h1hand", 1), ("g1", 1), ("plain", 0), ("targeting", 2), ("follow", 2)):
            host = Session()
            source = check = match = after = camera = menu = None
            dispatched = 0
            for row in events(name):
                tool, args, reply = (row[key] for key in ("tool", "args", "result"))
                if tool == "rcl_observe":
                    check_tree(reply)
                    if after:
                        self.assertEqual(reply["snapshot"], after)
                    host._bind(reply)
                    source = check = match = camera = menu = None
                elif tool == "rcl_catalog":
                    check_catalog(host.observe(), reply)
                    menu = reply
                elif tool == "camera":
                    self.assertEqual(args["snapshot"], host.observe()["snapshot"])
                    camera = reply["rgb_sha256"]
                elif tool == "generate":
                    self.assertIsNotNone(camera)
                    self.assertIsNotNone(menu)
                    self.assertIsNone(source)
                    self.assertTrue(args["instruction"])
                    source = reply["raw"]
                elif tool == "rcl_check":
                    self.assertEqual(args["source"], source)
                    self.assertEqual(args["syntax"], COMPACT)
                    self.assertEqual(reply, host.check(**args))
                    check = reply["status"]
                elif tool == "rcl_compare":
                    self.assertEqual(args["source"], source)
                    self.assertEqual(check, "valid")
                    self.assertEqual(reply, host.compare(**args))
                    match = reply["status"]
                elif tool == "rcl_run":
                    self.assertEqual(match, "match")
                    self.assertEqual(args["source"], source)
                    self.assertEqual(args["snapshot"], host.observe()["snapshot"])
                    self.assertEqual(args["request_id"], f"vision-{dispatched+1}")
                    self.assertEqual(reply["before"], args["snapshot"])
                    self.assertEqual(reply["status"], "succeeded")
                    after = reply["after"]
                    dispatched += 1
                else:
                    self.fail(tool)
            self.assertEqual(dispatched, count)
            self.assertIsNotNone(camera)
            if count == 0:
                self.assertEqual(match, "different")
                self.assertEqual(host.observe()["scene"]["tick"], 0)
            else:
                self.assertEqual(host.observe()["snapshot"], after)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Optional PNG verification")
    def test_committed_pixels(self):
        from PIL import Image
        for name in ("h1hand", "g1", "plain", "targeting", "follow"):
            for row in events(name):
                if row["tool"] != "camera":
                    continue
                result = row["result"]
                folder = "targeting" if name == "plain" else name
                with Image.open(LOGS/folder/(result["frame"]+".png")) as image:
                    self.assertEqual(image.size, (480, 480))
                    digest = hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()
                    self.assertEqual(digest, result["rgb_sha256"])

    def test_follow_camera_preserves_reset_observation_and_motion(self):
        fixed, follow = events("targeting"), events("follow")
        def frames(log):
            return [r["result"]["rgb_sha256"] for r in log if r["tool"] == "camera"]
        def runs(log):
            return [(r["args"]["source"], r["result"]["reports"], r["result"]["episode"])
                    for r in log if r["tool"] == "rcl_run"]
        self.assertEqual(frames(fixed)[0], frames(follow)[0])
        self.assertEqual(frames(fixed)[1], frames(fixed)[2])
        self.assertEqual(len(set(frames(follow))), 3)
        self.assertEqual(runs(fixed), runs(follow))

    def test_holdout_balance_and_separation(self):
        counts = Counter()
        for seed in targeting.SEEDS:
            case = targeting.case(seed)
            counts[case["kind"], case["language"], case["scene"]] += 1
            if seed % 2 == 0:
                self.assertEqual(case["reference"], targeting.case(seed+1)["reference"])
        self.assertEqual(len(counts), 24)
        self.assertEqual(set(counts.values()), {4})
        base, improved = events("plain"), events("targeting")
        for key in ("scene", "robot", "nodes"):
            self.assertEqual(base[0]["result"][key], improved[0]["result"][key])
        self.assertEqual(base[1]["result"], improved[1]["result"])
        tree, menu = base[0]["result"], base[2]["result"]
        chats = [messages(tree, menu, "independent request", None, guide=g) for g in targeting.GUIDES]
        self.assertEqual(chats[0][1], chats[1][1])
        self.assertNotEqual(chats[0][0], chats[1][0])
        for chat in chats:
            view = json.loads(chat[1]["content"][1]["text"])
            self.assertEqual(set(view), {"instruction", "calls", "tick_ms", "remaining_ms",
                                         "sites_mm", "objects_mm"})
            self.assertNotIn(tree["snapshot"], str(chat))
            self.assertNotIn("10000ms)", str(chat))

    def test_bilingual_commands(self):
        for kind in ("bash", "rclc"):
            self.assertEqual(blocks("docs/VISION.md", kind), blocks("docs/VISION.zh-CN.md", kind))

    def test_examples_are_blind_and_retries_depend_only_on_source_errors(self):
        sample = events("plain")
        tree, menu = sample[0]["result"], sample[2]["result"]
        prompt = messages(tree, menu, "move somewhere", None, guide="examples")
        role = prompt[0]["content"][0]["text"]
        self.assertIn("left.hand.reach(goal,800ms)", role)
        self.assertNotIn("right.hand.", role)
        self.assertEqual(role, messages(tree, menu, "unrelated", None, guide="examples")[0]["content"][0]["text"])
        self.assertFalse(retry_with_examples({"status": "valid"}))
        self.assertFalse(retry_with_examples({"status": "different"}))
        for code in ("STALE", "BUDGET", "EPISODE_ENDED", "CONFLICT", "LIMIT", "TIME_GRID", "UNREACHABLE"):
            self.assertFalse(retry_with_examples(dict(status="rejected", error={"code": code})))
        for code in ("UNIT", "ARITY", "NO_REFERENCE", "SYNTAX", "OP", "NO_TARGET"):
            error = dict(status="rejected", error={"code": code})
            self.assertTrue(retry_with_examples(error))
            self.assertFalse(retry_with_examples(dict(error, side="reference")))
        self.assertTrue(set(targeting.SEEDS).isdisjoint(call_examples.SEEDS))
        tasks = [call_examples.case(s) for s in call_examples.SEEDS]
        counts = Counter((t["kind"], t["language"], t["scene"]) for t in tasks)
        self.assertEqual(len(counts), 24)
        self.assertEqual(set(counts.values()), {6})
        self.assertTrue(all(a["reference"] == b["reference"] for a, b in zip(tasks[::2], tasks[1::2])))
