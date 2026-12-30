"""Two free boxes, camera isolation, scored contacts and exact simulator replay."""

import importlib.util
import json
import unittest
from collections import Counter
from copy import deepcopy

from integrations.rua.tabletop import calibration, evidence, tasks, trials

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco", "PIL"))


class LayoutTests(unittest.TestCase):
    def test_balanced_and_disjoint(self):
        from integrations.rua.contact.refinement import TABLE
        from integrations.rua.tabletop import (
            access_study,
            draft_study,
            filter_study,
            lesson_study,
            pattern_study,
            reference_study,
            script_study,
            selection_study,
            shared,
            shared_calibration,
            transfer_study,
        )
        splits = [trials.DEVELOP, trials.CONFIRM, TABLE, transfer_study.CONFIRM,
                  script_study.CONFIRM, reference_study.CONFIRM, draft_study.CONFIRM, access_study.CONFIRM,
                  selection_study.CONFIRM, lesson_study.CONFIRM, filter_study.CONFIRM]
        extra = [shared_calibration.SEEDS, shared.DEVELOP, shared.CONFIRM, pattern_study.TEST]
        sets = [set(calibration.SEEDS), *map(set, extra), *({s for _, s in split} for split in splits)]
        self.assertEqual(len(set.union(*sets)), sum(map(len, sets)))
        for split in splits:
            for name in tasks.TASKS:
                data = [tasks.layout(name, seed) for task, seed in split if task == name]
                counts = Counter((r["color"], r["palette"]["a"], r["zh"], r["initial"]["a"][0] > 1.3,
                                  r["palette"].get("p")) for r in data)
                self.assertEqual(len(counts), 32 if name == "match" else 16)
                self.assertEqual(len(set(counts.values())), 1)

    def test_all_three_tasks_share_one_reset(self):
        from integrations.rua.tabletop.shared import DEVELOP
        for seed in DEVELOP:
            spec = tasks.layout("shared", seed)
            args = [(k, spec) for k in tasks.TASKS]
            self.assertEqual(len({tasks.instruction(*a) for a in args}), 3)
            routes = [tasks.route(*a) for a in args]
            self.assertEqual([len(r) for r in routes], [2, 2, 3])
            self.assertEqual(len({r[0][0] for r in routes}), 1)
            self.assertEqual(routes[1][0], routes[2][0])
            targets = [tasks.targets(*a, spec["initial"]) for a in args]
            self.assertEqual(targets[0], targets[1])
            self.assertEqual(targets[1], targets[2])
            self.assertEqual(set(targets[0]), {"base", "p", "q", "home_a", "home_b", "top_a", "top_b"})

    def test_calibration_is_not_an_agent_run(self):
        rows = list(calibration.read(calibration.ROOT/"probes.jsonl.gz"))
        for variants in calibration.report(rows).values():
            self.assertEqual(variants["clear"]["strict"], 32)
            self.assertEqual(variants["short"]["stable_pair"], 32)
            self.assertEqual(variants["short"]["clear"], 0)
        self.assertFalse(any("operator" in r for r in rows))


@unittest.skipUnless(FETCH, "Run bash scripts/setup-contact.sh")
class SimulationTests(unittest.TestCase):
    def setUp(self):
        from integrations.rua.tabletop.camera import camera
        from integrations.rua.tabletop.world import World
        self.world = World()
        self.render = self.enterContext(camera(self.world))

    def play(self, name, seed=12000, bad=False):
        plan = iter(calibration.sources(name, tasks.layout(name, seed), "clear"))
        def choose(system, user, png):
            data = json.loads(user)
            self.assertNotIn("palette", data)
            self.assertNotIn("seed", data)
            self.assertNotIn("score", data)
            self.assertEqual(data["instruction"], tasks.instruction(name, tasks.layout(name, seed)))
            raw = "tool.approach(unknown)" if bad else next(plan, f'wait_ms({data["remaining_ms"]})')
            return dict(raw=raw, input_tokens=1, output_tokens=1, seconds=1.)
        return trials.episode(self.world, self.render, choose, name, seed)

    def test_neutral_control_removes_both_assignments(self):
        w = self.world
        w.reset("match", 12000)
        for k in "pq":
            self.assertEqual(w.data.site(k).xpos[:2].tolist(), w.spec["targets"][k][:2])
        color, gray = self.render(), self.render(color=False)
        for a, b in [(w.model.site("p"), w.model.site("q")), (w.model.geom("object0"), w.model.geom("object1"))]:
            a.rgba[:], b.rgba[:] = b.rgba.copy(), a.rgba.copy()
            self.assertNotEqual(self.render(), color)
            self.assertEqual(self.render(color=False), gray)
            color = self.render()
        self.assertNotEqual(color, gray)

    def test_replay_recorded_lower_cube_request_with_measured_and_projected_guards(self):
        from integrations.rua.plan import execute
        from integrations.rua.tabletop import transfers
        from integrations.rua.tabletop.completion import loads
        from integrations.rua.tabletop.world import Driver, Recorder
        from rcl.adapter import Adapter
        from rcl.compact import COMPACT
        archived = next(item["row"] for item in calibration.read(calibration.ROOT/"script-development.jsonl.gz")
                        if item["method"] == "stages" and item["row"]["seed"] == 12858)
        initial = archived["turns"][0]
        self.assertEqual(loads(archived["trace"])[1], 126)
        raw = initial["generation"]["raw"]
        for method, count, code in (("stages", 3, "STALE"), ("column", 2, "BLOCKED"),
                                    ("preflight", 0, "PROJECTED_BLOCKED")):
            log = Recorder(self.world, "stack", 12858)
            driver = Driver(log.start, log.step, **transfers.profile(method))
            host = Adapter(driver)
            flow = transfers.flow(raw, host.observe(), trials.LIMIT, method, 0)
            reply = execute(flow, lambda name, args: getattr(host, name)(**args))
            self.assertEqual(len(reply["legs"]), count)
            self.assertEqual(reply["error"]["code"], code)
            if method == "column":
                token = host.observe()["snapshot"]
                receipt = host.run("blocked", token, "tool.pick(a)", syntax=COMPACT)
                self.assertEqual(receipt["error"]["blocked_by"], ["b"])
                self.assertEqual(receipt["elapsed_ms"], 0)
                self.assertEqual(host.observe()["snapshot"], token)
            trace = log.finish(driver)
            self.assertEqual(loads(trace)[1], 126 if method == "stages" else 0)

    def test_tags_come_from_visible_pixels(self):
        from integrations.rua.tabletop import registration
        w = self.world
        w.reset("match", 12802)
        tags = registration.labels(registration.observe(self.render, True))
        self.assertEqual(tags, dict(a=["blue"], b=["red"], p=["blue"], q=["red"]))
        self.assertEqual(registration.labels(registration.observe(self.render, False)), {})
        # Change the pixels without changing any task label.
        left, right = w.model.geom("object0"), w.model.geom("object1")
        left.rgba[:], right.rgba[:] = right.rgba.copy(), left.rgba.copy()
        actual = registration.labels(registration.observe(self.render, True))
        self.assertEqual(actual, dict(tags, a=["red"], b=["blue"]))
        self.assertEqual(w.spec["palette"]["a"], "blue")

    def test_only_the_attribute_guide_exposes_measured_tags(self):
        from integrations.rua.tabletop import transfer_study, transfers
        rows = {}
        for method in ("plan", *transfers.REFERENCES):
            actions = iter(["tool.transfer(a,base,b,top_a)", "wait_ms(3840)"])
            def choose(role, user, png):
                self.assertEqual("observed_tags" in user, method in ("attributes", "aliases"))
                self.assertNotIn("palette", user)
                src = next(actions)
                if method == "aliases":
                    src = "tool.transfer(@red,base,@blue,on(@red))\nwait_remaining()"
                elif method != "plan":
                    src = "tool.transfer(a,base,b,on(a))\nwait_remaining()"
                return dict(raw=src, input_tokens=9, output_tokens=5, seconds=.01)
            args = "stack", 12832, method, True
            r = transfers.episode(self.world, self.render, choose, *args)
            transfers.audit(r, *args, world=self.world, render=self.render)
            self.assertTrue(r["outcome"]["strict"])
            rows[method] = [r]
        transfer_study.verify_views(rows)
        r["registration"]["samples"]["a"]["votes"][0] -= 1
        with self.assertRaisesRegex(ValueError, "registration drift"):
            transfers.audit(r, *args, world=self.world, render=self.render)
        with self.assertRaisesRegex(ValueError, "Different measured"):
            transfer_study.verify_views(rows)

    def test_exact_repeat_full_physics_and_scores(self):
        for name in tasks.TASKS:
            row = self.play(name)
            self.assertTrue(row["outcome"]["strict"])
            self.assertEqual(row["outcome"]["stages"], 6 if name == "swap" else 4)
            evidence.audit(row, name, 12000, [], True, world=self.world, render=self.render)
            spec = tasks.layout(name, 12000)
            for what in ("contact", "speed", "clear", "table"):
                trace = deepcopy(row["trace"])
                for t in trace["ticks"]:
                    if what == "contact":
                        t["touch"]["a"][0] = False
                    elif what == "speed":
                        t["speed"]["b"] = 1
                    elif what == "clear":
                        t["gap"] = 0.01
                    else:
                        t["table"] = dict(a=False, b=False)
                self.assertFalse(tasks.score(name, spec, trace)["strict"])

    def test_no_dispatch_on_repeated_invalid_source(self):
        row = self.play("swap", bad=True)
        self.assertEqual(len(row["turns"]), 2)
        self.assertEqual(row["outcome"]["used"], 0)
        self.assertFalse(row["outcome"]["strict"])
        evidence.audit(row, "swap", 12000, [], True, world=self.world, render=self.render)
        row["trace"]["ticks"][-1]["action"][3] += .2
        with self.assertRaisesRegex(ValueError, "Unrequested action"):
            evidence.audit(row, "swap", 12000, [], True)

    def test_spare_pad_and_order_are_required(self):
        row = self.play("swap")
        spec = tasks.layout("swap", 12000)
        alt = deepcopy(spec)
        alt["targets"]["spare"][0] += .1
        for changed in (alt, dict(spec, color="red" if spec["color"] == "blue" else "blue")):
            score = tasks.score("swap", changed, row["trace"])
            self.assertEqual(score["stable"], 2)
            self.assertFalse(score["strict"])

    def test_tampered_source_result_and_pixels(self):
        good = self.play("match")
        for kind in ("source", "result", "pixel", "state", "grip"):
            with self.subTest(kind=kind):
                row = deepcopy(good)
                if kind == "source":
                    row["turns"][0]["generation"]["raw"] = "wait_ms(4000)"
                elif kind == "result":
                    row["outcome"]["strict"] = False
                elif kind == "pixel":
                    row["turns"][0]["rgb"] = "00"*32
                elif kind == "state":
                    row["turns"][0]["tree"]["scene"]["objects"]["a"]["position_m"][0] += .02
                else:
                    row["trace"]["ticks"][30]["gap"] = 0.1
                with self.assertRaises(ValueError):
                    evidence.audit(row, "match", 12000, [], True, world=self.world, render=self.render)
