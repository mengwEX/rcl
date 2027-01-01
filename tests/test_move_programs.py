"""One text reply or two independent replies before any motion."""

import json
import os
import unittest
from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.rua import move_programs as p
from integrations.rua.assets import DEFAULT, MOUNTS
from rcl import RCLError
from rcl.adapter import Adapter

from .test_height import Lifts


def answer(text):
    return dict(raw=text, input_tokens=1, output_tokens=1, seconds=.1)


class Proposals(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(Lifts()).observe()
        self.case = p.scenario("x5", p.TEST.start)

    def test_identical_user_without_observations(self):
        cases = [p.scenario("x5", seed) for seed in p.TEST]
        self.assertEqual(len({(*c["axes"], c["language"], c["threshold"]) for c in cases}), 16)
        for c in cases[:4]:
            users = {}
            for trial in p.trials(c):
                d = p.decide(self.tree, c, trial)
                self.assertEqual(d["opening"], p.groups.initial(c))
                self.assertEqual(d["rule"], p.groups.program(c, *trial[:2]))
                msg = json.loads(d["user"])
                self.assertEqual(set(msg), {"request", "opening", "response"})
                self.assertEqual(len(msg["opening"]), 4)
                self.assertEqual(len(msg["response"]), 4)
                pair = trial[:3]
                self.assertEqual(users.setdefault(pair, msg), msg)
                if trial[2]:
                    for key in ("opening", "response"):
                        self.assertEqual(msg[key], users[(*trial[:2], False)][key][::-1])
                self.assertEqual(len(d["replies"]), 2 if d["mode"] == "split" else 1)

    def test_split_cannot_supply_both_lines_from_one_call(self):
        first = p.groups.initial(self.case)
        rule = p.groups.program(self.case, "rose", "back")
        for lines in ((first+"\n"+rule, ""), (first+"\r", rule), ("", rule),
                      (first, rule+"\n\n"), (first, "skip()"), (first, first)):
            with self.subTest(lines=lines):
                d = p.decide(self.tree, self.case, ("rose", "back", False, "split"),
                             recorded=list(map(answer, lines)))
                self.assertIsNone(d["opening"])
                self.assertIsNone(d["rule"])
                self.assertFalse(p.selected([d]))
        with self.assertRaises(ValueError):
            p.decide(self.tree, self.case, ("rose", "back", False, "split"),
                     recorded=[answer(first+"\n"+rule)])
        ok = p.parse(self.tree, self.case, False, [first+"\r\n", rule+"\n"])
        self.assertEqual(ok.opening, first)
        self.assertEqual(ok.choice.source, rule)

    def test_threshold_uses_signed_measured_difference(self):
        step = {"before": self.tree, "after": deepcopy(self.tree)}
        for side, z in (("left", .026), ("right", -.025999)):
            step["before"]["scene"]["sites"][side+".tool"]["position_m"][2] = .0
            step["after"]["scene"]["sites"][side+".tool"]["position_m"][2] = z
        high = dict(self.case, threshold=26)
        self.assertEqual(p.oracle(step, high, "rose"), ("left.tool",))
        self.assertFalse(p.oracle(step, high, "fell"))
        self.assertEqual(p.oracle(step, self.case, "fell"), ("right.tool",))


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with rendering")
class ProgramBench(unittest.TestCase):
    def test_both_groups_replay_and_altered_records_fail(self):
        with p.moves.station("x5") as world, TemporaryDirectory() as tmp:
            seeds = list(p.DEV)[1:3]
            rows = [p.episode(world, p.scenario("x5", seed), None) for seed in seeds]
            path = Path(tmp)/"programs.jsonl.gz"
            p.save(path, rows)
            report = p.audit(path, "x5", seeds, True, world)
            self.assertEqual(report["physical"]["opening"], 2)
            for mode in p.MODES:
                self.assertEqual(report[mode]["both"], 8)
                self.assertEqual(report[mode]["passed"], 16)
            row = rows[0]
            key = p.groups.initial(row["case"])
            for field in ("opening", "rule", "mode", "user", "tag"):
                bad = deepcopy(row)
                bad["decisions"][0][field] = "changed"
                with self.assertRaises(ValueError):
                    p.inspect(bad, row["case"], True)
            for mutate in (lambda execution: execution["choices"].clear(),
                           lambda execution: execution["branches"].pop(p.moves.WAIT),
                           lambda execution: execution["first"]["trace"]["samples"].pop(),
                           lambda execution: execution["first"]["step"]["receipt"].update(request_id="other")):
                bad = deepcopy(row)
                mutate(bad["executions"][key])
                with self.assertRaises((ValueError, RCLError)):
                    p.inspect(bad, row["case"], True)

    def test_no_partial_dispatch_and_wrong_legal_opening_counted(self):
        class Agent:
            def review(self, role, user):
                if role != p.ROLES["together"]:
                    return answer("skip()")
                return answer(p.groups.initial(dict(case, axes=["up", "up"]))+"\n"
                              +p.groups.program(case, "rose", "forward"))

        case = p.scenario("x5", p.DEV.start+1)
        with p.moves.station("x5") as world:
            row = p.episode(world, case, Agent())
            marks, _ = p.inspect(row, case)
            self.assertEqual(len(row["executions"]), 1)
            self.assertFalse(any(r["passed"] for r in marks.values()))
            self.assertEqual(sum(r["invalid"] for r in marks.values()), 8)
            self.assertEqual(sum(r["wrong_opening"] for r in marks.values()), 8)
            bad = deepcopy(row)
            bad["decisions"][0]["replies"][0]["output_tokens"] = 0
            with self.assertRaises(ValueError):
                p.inspect(bad, case)
