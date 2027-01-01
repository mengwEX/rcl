"""A client may compose verified transfers. No client plan changes the device grammar."""

import importlib.util
import unittest
from copy import deepcopy

from integrations.rua.plan import execute
from rcl import selection
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.language import RCLError
from rcl.transfer import dispatch, prepare

from .test_contact import ContactArm
from .test_handling import TABLE

FETCH = all(importlib.util.find_spec(m) for m in ("gymnasium_robotics", "numpy", "mujoco"))


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 20000
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        self.raw = "tool.transfer(block,goal)"

    def test_short_answer_needs_an_explicit_new_selection(self):
        choices = ["tool.transfer(block,goal,block,here)", "wait_remaining()",
                   "tool.transfer(block,goal,block,here,block,goal)"]
        points = self.tree["scene"]["objects"]
        points["here"] = {"role": "target", "position_m": points["block"]["position_m"][:]}
        rejection = {"status": "rejected", "error": {"code": "NO_CHOICE"}, "legs": []}
        before = deepcopy(self.tree)
        for menu in [choices, choices[::-1]]:
            offer = selection.repair(self.tree, before, rejection, [menu], slots=6)
            self.assertEqual(offer.transfer_gap(self.raw, self.tree, slots=6), {
                "code": "INCOMPLETE_TRANSFER", "supplied_pairs": 1, "next_pair": 2, "offered_pair_counts": [2, 3]})
            self.assertIsNone(offer.transfer_gap("tool.transfer(block, goal, block,here)", self.tree, slots=6))
            with self.assertRaises(RCLError):
                offer.bind(self.raw, self.tree, slots=6, literal=True)
            self.assertEqual(offer.bind(choices[0], self.tree, slots=6, literal=True), choices[0])
            for raw in ("wait_remaining()", "tool.transfer(block)", "tool.transfer(goal,block)",
                        "right.tool.transfer(block,goal)", "tool.transfer(@red,goal)", self.raw+"\n"+self.raw):
                self.assertIsNone(offer.transfer_gap(raw, self.tree, slots=6))
            for tree, slots in ((dict(self.tree, snapshot="new"), 6), (self.tree, 5), (self.tree, True)):
                with self.assertRaisesRegex(RCLError, "original"):
                    offer.transfer_gap(self.raw, tree, slots=slots)
        self.assertEqual(before, self.tree)
        for fields in ([choices, choices], [[choices[0], self.raw]], [["tool.transfer(block,goal,no,such)"]]):
            offer = selection.repair(self.tree, before, rejection, fields, slots=6)
            self.assertIsNone(offer.transfer_gap(self.raw, self.tree, slots=6))
        offer = selection.repair(self.tree, before, rejection, [choices], slots=3)
        self.assertIsNone(offer.transfer_gap(self.raw, self.tree, slots=3))
        offer = selection.repair(self.tree, before, rejection, [[choices[-1]]], slots=6)
        self.assertEqual(offer.transfer_gap(choices[0], self.tree, slots=6), {
            "code": "INCOMPLETE_TRANSFER", "supplied_pairs": 2, "next_pair": 3, "offered_pair_counts": [3]})

    def test_named_transfer_decision_does_not_follow_row_numbers(self):
        points = self.tree["scene"]["objects"]
        points["here"] = {"role": "target", "position_m": points["block"]["position_m"][:]}
        rejection = {"status": "rejected", "error": {"code": "NO_CHOICE"}, "legs": []}
        source, wait = "tool.transfer(block,goal,block,here)", "wait_remaining()"

        def offer(fields, slots=5):
            return selection.repair(self.tree, self.tree, rejection, fields, slots=slots)

        for options in ([source, wait], [wait, source]):
            form = offer([options])
            names = form.transfer_choices(self.tree, slots=5)
            self.assertEqual(list(names.values()), options)
            self.assertEqual(names, {"transfer": source, "wait": wait})
            names["wait"] = source
            self.assertEqual(form.bind_transfer("select(wait)", self.tree, slots=5), wait)
            self.assertEqual(form.bind_transfer("select(transfer)", self.tree, slots=5), source)
            with self.assertRaises(RCLError):
                form.bind("select(transfer)", self.tree, slots=5)
            for raw in ("select(1)", "select(2)", "select(stop)", "select(wait,transfer)", wait,
                        self.raw, source, "select(wait)\nselect(transfer)", ""):
                with self.assertRaises(RCLError):
                    form.bind_transfer(raw, self.tree, slots=5)
            moved = deepcopy(self.tree)
            moved["scene"]["objects"]["block"]["position_m"][0] += .001
            for tree, slots in ((moved, 5), (self.tree, 4), (self.tree, True)):
                with self.assertRaisesRegex(RCLError, "original"):
                    form.bind_transfer("select(transfer)", tree, slots=slots)
        for fields in ([[source]], [[self.raw, source]], [[source, self.raw, wait]],
                       [[source, wait], [wait]], [[wait, "other()"]], [[wait, "tool.transfer(no,such)"]]):
            with self.assertRaises(RCLError):
                offer(fields).transfer_choices(self.tree, slots=5)
        with self.assertRaises(RCLError) as caught:
            offer([[source, wait]], slots=3).transfer_choices(self.tree, slots=3)
        self.assertEqual(caught.exception.detail["code"], "BUDGET")

    def test_budget_and_full_preflight(self):
        t = self.tree
        plan = prepare(self.raw, t)
        self.assertEqual(plan.preview()["planned_ms"], 4680)
        self.assertEqual(plan.preview()["legs"], ["tool.pick(block)", "tool.place(goal)"])
        self.assertEqual(plan.next_call(t), "tool.pick(block)")
        mixed = 'tool.transfer("block",goal)'
        with self.assertRaises(RCLError):
            prepare(mixed, t)
        self.assertEqual(prepare(mixed, dict(t, quoted_names=True)).preview(), plan.preview())
        for src, code in [
            ("tool.transfer(block,goal,block)", "ARITY"),
            ("tool.transfer(block,goal,block,block)", "ROLE"),
            ("tool.transfer(block,goal,z,goal)", "NO_REFERENCE"),
            ("tool.transfer(block,goal,block,goal,block,goal,block,goal)", "ARITY"),
            ("tool.transfer(goal,block)", "ROLE"),
            ("tool.transfer(block,goal)\nwait_ms(80)", "SYNTAX"),
            ("tool.transfer(block,goal,5ms,goal)", "ARITY"),
            ("body.transfer(block,goal)", "UNSUPPORTED")
        ]:
            def never(*args):
                self.fail("No command may be issued on an invalid plan")
            result = execute(dispatch(src, t, 8, "test"), never)
            self.assertEqual(result["error"]["code"], code)
            self.assertEqual(result["legs"], [])
        with self.assertRaisesRegex(RCLError, "slots"):
            prepare(self.raw, t, slots=1)
        with self.assertRaises(RCLError):
            prepare("tool.transfer(block,goal,block,goal)", t, max_pairs=1)
        for time in (None, 4640):
            t["scene"]["remaining_ms"] = time
            with self.assertRaisesRegex(RCLError, "finite"):
                prepare(self.raw, t)

    def test_check_all_current_geometry_and_occupancy(self):
        points = self.tree["scene"]["objects"]
        points["other"] = {"role": "target", "position_m": [1, 1, 1]}
        with self.assertRaises(RCLError):
            prepare("tool.transfer(block,goal,block,other)", self.tree)
        points["other"] = dict(points["goal"], role="object")
        with self.assertRaisesRegex(RCLError, "already near"):
            prepare(self.raw, self.tree)


@unittest.skipUnless(FETCH, "Run bash scripts/setup-contact.sh")
class PhysicalTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from integrations.rua.tabletop.world import World
        cls.world = World()

    def setUp(self):
        from integrations.rua.tabletop.trials import profile
        from integrations.rua.tabletop.world import Driver, Recorder
        self.log = Recorder(self.world, "swap", 12864)
        self.driver = Driver(self.log.start, self.log.step, **profile(["menu"]))
        self.host = Adapter(self.driver)
        self.t = self.host.observe()
        self.source = "tool.transfer(a,spare,b,home_a,a,home_b)"

    def invoke(self, transform=None):
        def call(method, args):
            result = getattr(self.host, method)(**args)
            if transform:
                transform(method, result)
            return result
        return execute(dispatch(self.source, self.t, 6, "test"), call)

    def test_six_distinct_requests(self):
        self.assertNotIn("tool.transfer", self.host.catalog()["calls"])
        self.assertEqual(self.host.check(self.t["snapshot"], self.source, syntax=COMPACT)["status"], "rejected")
        result = self.invoke()
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(result["legs"]), 6)
        self.assertEqual(result["preview"]["planned_ms"], 6840)
        self.assertEqual(len({leg["receipt"]["before"] for leg in result["legs"]}), 6)
        self.assertEqual(self.host.observe()["scene"]["tick"], 171)
        self.assertIsNone(self.host.last_fault)

    def test_cannot_continue_with_another_receipt(self):
        def wrong_id(method, value):
            if method == "run":
                value["request_id"] = "other"
        result = self.invoke(wrong_id)
        self.assertEqual(result["error"]["code"], "STALE")
        self.assertEqual(len(result["legs"]), 1)
        self.assertEqual(self.host.observe()["scene"]["tick"], 31)

    def test_transport_abort_does_not_replay(self):
        def timeout(method, value):
            if method == "run":
                raise TimeoutError
        with self.assertRaises(TimeoutError):
            self.invoke(timeout)
        self.assertEqual(self.host.observe()["scene"]["tick"], 31)

    def test_audit_every_leg_even_when_the_operator_does_not_see_it(self):
        from integrations.rua.tabletop import transfers
        from integrations.rua.tabletop.camera import camera
        answers = iter(["tool.transfer(a,no_such_target)", self.source, "wait_ms(1560)"])

        def script(role, text, png):
            for field in ("palette", "seed", "strict", "stages", "order_correct", "touch"):
                self.assertNotIn(field, text)
            return {"raw": next(answers), "input_tokens": 9, "output_tokens": 5, "seconds": .01}

        args = "swap", 12864, "plan", True
        with camera(self.world) as render:
            r = transfers.episode(self.world, render, script, *args)
            transfers.audit(r, *args, world=self.world, render=render)
        self.assertEqual(transfers.metrics([r])["recovered"], 1)
        self.assertEqual(transfers.metrics([r])["batches"], 7)
        modified = deepcopy(r)
        modified["turns"][1]["result"]["legs"][1]["after"]["scene"]["objects"]["b"]["position_m"][1] += .01
        with self.assertRaises(ValueError):
            transfers.audit(modified, *args)
        r["turns"][0]["generation"]["raw"] = self.source
        with self.assertRaisesRegex(ValueError, "plan step"):
            transfers.audit(r, *args)

    def test_advance_is_bound_to_observations_and_measurements(self):
        plan = prepare(self.source, self.t)
        pick = self.host.run("one", self.t["snapshot"], plan.next_call(self.t), syntax=COMPACT)
        after = self.host.observe()
        place = plan.advance(self.t, pick, after)
        for change in ("stall", "via", "clock", "snapshot", "other_load", "no_lift", "destination", "device"):
            with self.subTest(change=change):
                new = deepcopy(after)
                reply = deepcopy(pick)
                points = new["scene"]["objects"]
                if change == "stall":
                    reply["reports"][2]["gap_samples_m"][-1] = .001
                elif change == "via":
                    reply["reports"][1]["measurements"][0]["actual_m"][0] -= .2
                elif change == "clock":
                    new["scene"]["tick"] += 1
                elif change == "snapshot":
                    reply["after"] = reply["before"]
                elif change == "other_load":
                    points["b"] = deepcopy(points["a"])
                elif change == "no_lift":
                    points["a"]["position_m"][2] -= .1
                elif change == "destination":
                    points["spare"]["position_m"][0] -= .1
                else:
                    new["nodes"][1]["handling"]["lift_mm"] = 105
                with self.assertRaises(RCLError):
                    plan.advance(self.t, reply, new)
        with self.assertRaisesRegex(RCLError, "observation"):
            place.next_call(self.t)
        delivery = self.host.run("two", after["snapshot"], place.next_call(after), syntax=COMPACT)
        end = self.host.observe()
        later = place.advance(after, delivery, end)
        self.assertEqual(later.next_call(end), "tool.pick(b)")
        end["scene"]["objects"]["a"]["position_m"][1] -= .08
        with self.assertRaisesRegex(RCLError, "open jaws"):
            place.advance(after, delivery, end)

    def test_draft_has_no_motion_until_the_operator_rewrites_it(self):
        import json

        from integrations.rua.tabletop import transfers
        from integrations.rua.tabletop.camera import camera
        original = "tool.transfer(a,spare,b,home_b)\nwait_remaining()"
        changed = self.source+"\nwait_remaining()"
        with camera(self.world) as render:
            for mode in ("project", "reread"):
                prompts = []
                def agent(role, user, png, prompts=prompts):
                    prompts.append((role, json.loads(user), png))
                    return {"raw": original if len(prompts) == 1 else changed,
                            "input_tokens": 120, "output_tokens": 33, "seconds": .01}
                args = "swap", 12864, mode, True
                r = transfers.episode(self.world, render, agent, *args)
                transfers.audit(r, *args, world=self.world, render=render)
                self.assertEqual(len(prompts), 2)
                self.assertEqual(prompts[0][-1], prompts[1][-1])
                a, b = r["turns"]
                self.assertEqual(a["tree"], b["tree"])
                self.assertEqual(a["result"]["legs"], [])
                self.assertEqual(b["result"]["status"], "succeeded")
                self.assertEqual(len(b["result"]["legs"]), 7)
                self.assertEqual(transfers.metrics([r])["revised"], 1)
                self.assertEqual(transfers.metrics([r])["recovered"], 0)
                note = prompts[1][1]
                self.assertEqual(note["slots_left"], 17)
                self.assertEqual(note["unexecuted_draft"], original)
                if mode == "project":
                    self.assertTrue(note["draft_projection"]["moves"][1]["already_there"])
                    a["result"]["effect"]["moves"][1]["already_there"] = False
                    with self.assertRaises(ValueError):
                        transfers.audit(r, *args)
                else:
                    self.assertNotIn("draft_projection", note)
