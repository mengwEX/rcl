"""An explicit observed tag can move between legs. Literal route IDs cannot silently follow it."""

import unittest
from copy import deepcopy

from integrations.rua.navigation import junction, routes
from integrations.rua.plan import execute
from rcl import MockRobot, RCLError, references, visit
from rcl.adapter import Adapter
from rcl.compact import COMPACT

from .test_route import Navigator


class Tagged(Navigator):
    def __init__(self):
        super().__init__()
        self.tags = {"a": ["blue"], "b": ["red"], "c": ["green"], "crate": ["blue"]}
        self.change = None

    def describe(self):
        tree = super().describe()
        for k, value in self.tags.items():
            tree["scene"]["objects"][k]["tags"] = value[:]
        return tree

    def execute(self, group):
        result = super().execute(group)
        if self.change and self.tick == 240:
            self.change(self)
        return result


class VisitTests(unittest.TestCase):
    def setUp(self):
        self.driver = Tagged()
        self.host = Adapter(self.driver)
        self.tree = self.host.observe()
        self.src = "body.visit(@blue,@red)"

    def run_plan(self, src=None, slots=6):
        flow = visit.dispatch(src or self.src, self.tree, slots, "step")
        return execute(flow, lambda name, args: getattr(self.host, name)(**args))

    def switch(self, d):
        d.tags["b"], d.tags["c"] = d.tags["c"], d.tags["b"]

    def test_role_scoped_arguments_never_expose_ambiguous_unavailable_or_guessed_tags(self):
        self.assertEqual(references.selectors(self.tree, "object"), {"@blue": "crate"})
        self.assertEqual(visit.options(self.tree, slots=1),
                         dict(tokens=["@blue", "@green", "@red"], max_tags=1, ms_per_tag=4800))
        self.assertFalse(visit.options(self.tree, slots=0)["tokens"])
        with self.assertRaises(RCLError):
            visit.options(self.tree, slots=True)
        with self.assertRaises(ValueError):
            references.selectors(self.tree, "body")
        self.tree["scene"]["objects"]["a"]["tags"].append("red")
        self.assertEqual(visit.options(self.tree)["tokens"], ["@blue", "@green"])
        self.tree["scene"]["remaining_ms"] = 4700
        self.assertFalse(visit.options(self.tree)["tokens"])
        self.assertEqual(self.driver.tick, 0)

    def test_requested_tags_explain_ambiguity_and_absence_without_substitution(self):
        points = self.tree["scene"]["objects"]
        points["a"]["tags"].append("red")
        before = deepcopy(self.tree)
        tokens = ["@blue", "@red", "@pink", "@blue"]
        objects = references.tag_status(self.tree, "object", tokens)
        self.assertEqual(list(objects), tokens[:3])
        self.assertEqual(objects, {"@blue": {"status": "UNIQUE", "object": "crate"},
                                   "@red": {"status": "NO_REFERENCE"}, "@pink": {"status": "NO_REFERENCE"}})
        targets = references.tag_status(self.tree, "target", tuple(tokens))
        self.assertEqual(targets, {"@blue": {"status": "UNIQUE", "target": "a"},
                                   "@red": {"status": "AMBIGUOUS"}, "@pink": {"status": "NO_REFERENCE"}})
        for role, results in (("object", objects), ("target", targets)):
            for tag, record in results.items():
                if record["status"] == "UNIQUE":
                    self.assertEqual(references.resolve(tag, role, points, True), record[role])
                else:
                    with self.assertRaises(RCLError) as exc:
                        references.resolve(tag, role, points, True)
                    self.assertEqual(exc.exception.detail["code"], record["status"])
        self.assertEqual(self.tree, before)
        self.assertEqual(self.driver.tick, 0)

    def test_tag_status_is_per_observation_and_does_not_add_defaults(self):
        labels = ["@green"]
        first = references.tag_status(self.tree, "target", labels)
        self.assertEqual(first["@green"]["target"], "c")
        self.switch(self.driver)
        second = references.tag_status(self.host.observe(), "target", labels)
        self.assertEqual(second["@green"]["target"], "b")
        self.assertEqual(first["@green"]["target"], "c")
        self.assertEqual(references.tag_status(self.tree, "target", []), {})
        for value in ("blue", "@", "@Blue", "@red ", "on(@red)", "a", 1, None, []):
            with self.subTest(token=value), self.assertRaises(RCLError) as error:
                references.tag_status(self.tree, "object", ["@blue", value])
            self.assertEqual(error.exception.detail["code"], "SYNTAX")
        with self.assertRaises(ValueError):
            references.tag_status(self.tree, "target", "@blue")
        with self.assertRaises(ValueError):
            references.tag_status(self.tree, "body", labels)
        for fn in (references.selectors, lambda tree, role: references.tag_status(tree, role, labels)):
            with self.assertRaises(RCLError) as error:
                fn(MockRobot().observe(), "object")
            self.assertEqual(error.exception.detail["code"], "UNSUPPORTED")

    def test_preview_and_actual_binding(self):
        self.driver.change = self.switch
        preview = visit.prepare(self.src, self.tree).preview()
        self.assertEqual(self.driver.tick, 0)
        self.assertEqual(preview["planned_ms"], 9600)
        self.assertEqual(preview["initial_calls"], ["body.go(a)", "body.go(b)"])
        result = self.run_plan()
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["preview"], preview)
        self.assertEqual([v["source"] for v in result["legs"]], ["body.go(a)", "body.go(c)"])
        self.assertEqual([v["selector"] for v in result["legs"]], ["@blue", "@red"])
        self.assertEqual(self.driver.tick, 480)
        self.assertEqual(self.driver.pos[:2], self.driver.points["c"][:2])

    def test_static_route_stops_on_changed_tags(self):
        self.driver.change = self.switch
        flow = routes.dispatch("body.route(a,b)", self.tree, 6, True, "static")
        result = execute(flow, lambda name, args: getattr(self.host, name)(**args))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "STALE")
        self.assertEqual(self.driver.tick, 240)

    def test_rejected_before_motion(self):
        for raw, slots, code in [("body.visit(@blue,@lost)", 4, "NO_REFERENCE"),
                                 ("body.visit(@blue,b)", 4, "ARITY"), (self.src, 1, "BUDGET"),
                                 ("body.visit(@blue,@red,@blue,@green,@blue)", 6, "BUDGET"),
                                 (self.src+"\nwait_ms(100)", 6, "SYNTAX"),
                                 ("body.visit()", 6, "SYNTAX"), ("body.go(@blue)", 6, "SYNTAX")]:
            with self.subTest(source=raw):
                reply = self.run_plan(raw, slots)
                self.assertEqual(reply["status"], "rejected")
                self.assertEqual(reply["error"]["code"], code)
                self.assertFalse(reply["legs"])
        self.assertEqual(self.tree, self.host.observe())
        self.assertEqual(self.host.check(self.tree["snapshot"], self.src, syntax=COMPACT)["status"], "rejected")

    def test_ambiguous_missing_switched_active_and_moved_landmarks(self):
        def swap_active(d):
            d.tags["a"], d.tags["c"] = d.tags["c"], d.tags["a"]
        for change, code in [(lambda d: d.tags.update(c=["red"]), "AMBIGUOUS"),
                             (lambda d: d.tags.pop("b"), "NO_REFERENCE"), (swap_active, "STALE"),
                             (lambda d: d.points["b"].__setitem__(0, 1.5), "STALE")]:
            with self.subTest(code=code):
                self.setUp()
                self.driver.change = change
                reply = self.run_plan()
                self.assertEqual(reply["status"], "failed")
                self.assertEqual(reply["error"]["code"], code)
                self.assertEqual(self.driver.tick, 240)

    def test_rejects_unmatched_arrivals_and_interleaving(self):
        plan = visit.prepare(self.src, self.tree)
        call, _ = plan.current(self.tree)
        receipt = self.host.run("one", self.tree["snapshot"], call, syntax=COMPACT)
        after = self.host.observe()
        self.assertEqual(plan.advance(self.tree, receipt, after).index, 1)
        for attr, value in [("before", "mismatch"), ("elapsed_ms", 200), ("reports", []),
                            ("status", "failed")]:
            with self.assertRaises(RCLError):
                plan.advance(self.tree, dict(receipt, **{attr: value}), after)
        wrong = deepcopy(after)
        wrong["scene"]["tick"] += 1
        with self.assertRaises(RCLError):
            plan.advance(self.tree, receipt, wrong)
        with self.assertRaises(RCLError):
            plan.current(after)

    def test_missed_endpoint(self):
        self.driver.block = True
        result = self.run_plan()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.driver.tick, 240)

    def test_unrelated_request_stops_before_a_second_leg(self):
        def call(name, args):
            result = getattr(self.host, name)(**args)
            return dict(result, request_id="different") if name == "run" else result
        response = execute(visit.dispatch(self.src, self.tree, 4, "r"), call)
        self.assertEqual(response["error"]["code"], "STALE")
        self.assertEqual(len(response["legs"]), 1)
        self.assertEqual(self.driver.tick, 240)


class JunctionTests(unittest.TestCase):
    def test_three_continuations_share_an_initial_image_and_request(self):
        for seed in range(30240, 30276):
            initial = junction.lights(seed, 0, 0)
            ids = junction.signs(seed)[0]
            ref = initial[ids[junction.exit_index(seed, 0)]]
            choices = []
            for v in range(3):
                self.assertEqual(junction.lights(seed, v, 599), initial)
                changed = junction.lights(seed, v, 600)
                destination = junction.exit_index(seed, v)
                choices.append(destination)
                self.assertEqual(changed[ids[destination]], ref)
                self.assertEqual([changed[k] for k in ids[:2]], [initial[k] for k in ids[:2]])
            self.assertCountEqual(choices, [2, 3, 4])

    def test_color_support_and_abstention(self):
        red, green, neutral = [241, 40, 40], [40, 205, 80], [210, 210, 210]
        self.assertEqual(junction.observed({"a": [neutral]*8, "b": [red]*5+[green]*3,
                                            "c": [green]*6+[neutral]*2}), {"c": ["green"]})

    def test_strict_uses_all_three_deadlines_and_continuous_hold(self):
        a, b, c = junction.POINTS[:3]
        samples = [dict(tick=300*i, xy=p) for i, p in enumerate((a, b, c), 1)]
        out = dict(samples=samples, last=[c]*50, ticks=1000, terminated=False, truncated=True, wall_ticks=0)
        self.assertTrue(junction.score(out, 2)["strict"])
        self.assertFalse(junction.score(out, 3)["strict"])
        for changed in [dict(last=[a]+[c]*49), dict(wall_ticks=1), dict(terminated=True),
                        dict(ticks=999), dict(samples=samples[1:])]:
            self.assertFalse(junction.score({**out, **changed}, 2)["strict"])


class NamespaceReviewTests(unittest.TestCase):
    def test_review_gets_aggregate_counts_only(self):
        import json

        from integrations.rua.contact.evidence import ROOT
        from integrations.rua.navigation import selector_study as study
        from integrations.rua.navigation.junction_trials import prompt
        _, records = study.reference(ROOT)
        rows = records["visit"]
        self.assertEqual(study.symptoms(rows), dict(programs=36, unknown=36, id_in_tag_position=36,
                                                    repeated_rejections=18))
        note = "The selector takes a color name after the at sign."
        def respond(index, user):
            self.assertNotIn("seed", user)
            self.assertFalse(any(r["instruction"] in user for r in rows))
            return dict(raw="body.visit(@red)" if not index else note, seconds=.02, output_tokens=10, input_tokens=55)
        ledger = study.review(rows, respond)
        self.assertEqual(ledger["advice"], note)
        self.assertEqual([r["accepted"] for r in ledger["rounds"]], [False, True])
        first = rows[0]
        args = first["turns"][0]["tree"], first["instruction"], [], 6
        role, user = prompt("combined", *args, advice=note)
        self.assertTrue(role.endswith(note))
        self.assertEqual(prompt("scoped", *args)[1], user)
        data = json.loads(user)
        self.assertNotIn("ids", data)
        self.assertNotIn("observed_signs", data)
        self.assertEqual(data["visit_arguments"]["tokens"], sorted("@"+c for c in junction.COLORS))
        self.assertEqual(prompt("visit", *args)[1], prompt("advice", *args, advice=note)[1])
        self.assertTrue(set(study.TEST).isdisjoint(study.study.TEST))

    def test_disallowed_suggestions_do_not_create_arms(self):
        from integrations.rua.navigation import selector_study as study
        for bad in ("Go to the red tag.", "Use the first color.", "Compile tool.transfer(x,y)",
                    "Use an ID instead.", "Try tags\nbody.go(y)", "Color 1 is your goal."):
            self.assertFalse(study.note(bad))
        self.assertEqual(study.methods({"advice": ""}), dict(tokens="tokens", scoped="scoped"))
