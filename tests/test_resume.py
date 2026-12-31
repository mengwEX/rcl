"""Replay measured contacts. A fresh decision can stop or choose a suffix of the observed prefix."""

import json
import unittest
from copy import deepcopy
from itertools import permutations

from integrations.rua import records
from integrations.rua.contact.fetch_limits import preflight
from integrations.rua.plan import Replay, execute
from integrations.rua.tabletop import patterns, spelling, updates
from rcl import references, resume, shortcuts


class ResumeTests(unittest.TestCase):
    def setUp(self):
        row = next(r for m, task, _, key, r in records.cases("prefixes", development=True)
                   if (m, task, key) == ("semantic", "stack", 41600))
        t = row["turns"][0]
        start = t["tree"]
        self.library = patterns.library("named")
        programs = spelling.offers(start, 18, "semantic")
        menu = shortcuts.offer(start, "tool", programs, slots=18, library=self.library, tags=True)
        self.replay = Replay(start, t["result"], None, preflight)
        opening = references.dispatch("tool.transfer(@red,base)", start, 18, "rua-0-0", tags=True)
        first = execute(opening, self.replay)
        self.tree = self.replay.tree
        self.context = dict(start=start, menu=menu, library=self.library, result=first, previous="rua-0-0")

    def test_same_measured_release_has_three_distinct_followups(self):
        self.assertEqual(self.tree["scene"]["tick"], 57)
        self.assertEqual(len(resume.starts(self.context["menu"])), 4)
        rows = resume.offer(self.tree, 16, **self.context)
        self.assertEqual(resume.transfer_counts(self.tree, 16, **self.context),
                         {"tool.resume(stack)": 1, "tool.resume(swap)": 2, "wait_remaining()": 0})
        self.assertEqual(resume.transfer_counts(self.tree, 1, **self.context), {"wait_remaining()": 0})
        self.assertEqual([(r.call, r.bound) for r in rows], [
            ("tool.resume(stack)", "tool.transfer(a,top_b)"),
            ("tool.resume(swap)", "tool.transfer(a,home_b,b,home_a)"),
            ("wait_remaining()", "wait_remaining()")])
        self.assertEqual([r.call for r in resume.offer(self.tree, 3, **self.context)],
                         ["tool.resume(stack)", "wait_remaining()"])
        self.assertEqual([r.call for r in resume.offer(self.tree, 1, **self.context)], ["wait_remaining()"])
        other = deepcopy(self.replay)
        for row, agent, literal in ((rows[0].call, self.replay, False), (rows[0].bound, other, True)):
            result = execute(resume.dispatch(row, self.tree, 16, "rua-0-1", literal=literal, **self.context), agent)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["bound"], "tool.transfer(a,top_b)")
            self.assertEqual([l["source"] for l in result["legs"]], ["tool.pick(a)", "tool.place(top_b)"])
            self.assertEqual(agent.tree["scene"]["tick"], 114)

    def test_stable_named_presentation_keeps_the_actual_release_and_bindings(self):
        calls = [row.call for row in resume.offer(self.tree, 16, **self.context)]
        original = calls.copy()
        for order in permutations(calls):
            self.assertEqual(resume.stable_calls(order), tuple(original))
        self.assertEqual(calls, original)
        self.assertEqual(resume.stable_calls(calls[:2]), tuple(original[:2]))
        self.assertEqual(resume.stable_calls([]), ())
        self.assertEqual(resume.stable_calls(["wait_remaining()"]), ("wait_remaining()",))
        first = resume.stable_calls(calls[::-1])[0]
        self.assertEqual(self.reject(first, tree=dict(self.tree, snapshot="changed")), "STALE")
        self.assertEqual(self.reject(first, slots=1), "NO_CHOICE")

    def test_stable_calls_are_not_a_sorter_for_scripts_or_positional_choices(self):
        call = "left.tool.resume(swap,@red,b,base)"
        for invalid in (call, [None], [call, call], [call, "tool.resume(swap)"], ["select(1)"],
                        ["tool.transfer(b,p)"], [call+"\nwait_remaining()"], ["tool.resume()"],
                        ["tool.resume(swap,1)"], ["wait_remaining()"]*129):
            with self.subTest(invalid=invalid), self.assertRaises(resume.RCLError):
                resume.stable_calls(invalid)
        self.assertEqual(resume.stable_calls([call]), (call,))

    def reject(self, answer, *, context=None, slots=16, tree=None, request="later", literal=False):
        def fail(*_):
            self.fail("Invalid continuation reached the driver")
        gen = resume.dispatch(answer, tree or self.tree, slots, request, literal=literal, **(context or self.context))
        out = execute(gen, fail)
        self.assertEqual((out["status"], out["legs"]), ("rejected", []))
        return out["error"]["code"]

    def test_effects_describe_remaining_moves_and_explicit_no_transfer(self):
        result = resume.transfer_effects(self.tree, 16, **self.context)
        self.assertEqual(result, {
            "tool.resume(stack)": dict(moves=[dict(load="a", to="top_b")], no_transfer_for=["b"]),
            "tool.resume(swap)": dict(moves=[dict(load="a", to="home_b"), dict(load="b", to="home_a")],
                                      no_transfer_for=[]),
            "wait_remaining()": dict(moves=[], no_transfer_for=["a", "b"]),
        })
        self.assertEqual(resume.transfer_effects(self.tree, 1, **self.context),
                         {"wait_remaining()": result["wait_remaining()"]})
        with self.assertRaises(resume.RCLError) as caught:
            resume.transfer_effects(dict(self.tree, snapshot="changed"), 16, **self.context)
        self.assertEqual(caught.exception.detail["code"], "STALE")

    def test_pickups_are_scoped_to_the_suffix_and_rechecked_on_dispatch(self):
        for order, offered in (("", ["wait_remaining()"]), ("a", ["tool.resume(stack)"]),
                               ("a,b", ["tool.resume(swap)"]), ("@blue,@red", ["tool.resume(swap)"]),
                               ("b,a", []), ("a,b,a", [])):
            with self.subTest(order=order):
                context = dict(self.context, pickups=f"tool.expect_pickups({order})")
                self.assertEqual([row.call for row in resume.offer(self.tree, 16, **context)], offered)
                self.assertEqual(list(resume.transfer_counts(self.tree, 16, **context)), offered)
                self.assertEqual(list(resume.delivery_references(self.tree, 16, **context)), offered)
                for choice in resume.offer(self.tree, 16, **self.context):
                    if choice.call not in offered:
                        self.assertEqual(self.reject(choice.call, context=context), "NO_CHOICE")
                        self.assertEqual(self.reject(choice.bound, context=context, literal=True), "NO_CHOICE")
        accepted = execute(resume.dispatch("tool.resume(stack)", self.tree, 16, "rua-0-1",
                                           pickups="tool.expect_pickups(a)", **self.context), self.replay)
        self.assertEqual((accepted["status"], accepted["pickups"]), ("succeeded", ["a"]))

    def test_empty_order_cannot_create_an_idle_action_or_hide_a_stale_context(self):
        restricted = dict(self.context, pickups="tool.expect_pickups()")
        self.assertEqual(self.reject("", context=restricted), "NO_CHOICE")
        self.assertEqual(self.reject("wait_remaining()", context=restricted,
                                     tree=dict(self.tree, snapshot="later")), "STALE")
        self.assertEqual(resume.offer(self.tree, 1, pickups="tool.expect_pickups(a)", **self.context), ())
        programs = [p for p in restricted["menu"].programs if p != "wait_remaining()"]
        restricted["menu"] = shortcuts.offer(restricted["start"], "tool", programs, slots=18,
                                             library=self.library, tags=True)
        self.assertEqual(resume.offer(self.tree, 16, **restricted), ())
        self.assertEqual(self.reject("wait_remaining()", context=restricted), "NO_CHOICE")
        for declaration, code in ((None, "INPUT"), (False, "INPUT"), ("", "SYNTAX"),
                                  ("other.expect_pickups()", "CONFLICT"), ("tool.expect_pickups(base)", "ROLE"),
                                  ("tool.expect_pickups(unknown)", "NO_REFERENCE")):
            context = dict(self.context, pickups=declaration)
            self.assertEqual(self.reject("wait_remaining()", context=context), code)

    def test_later_pickup_order_never_changes_the_opening_or_authorizes_another_call(self):
        row = next(r for m, task, _, seed, r in records.cases("updates", development=True)
                   if (m, task, seed) == ("tail", "stop", 46081))
        prior = row["turns"][:1]
        initial, tree = (t["tree"] for t in row["turns"][:2])
        text = "First message\nLatest message"
        before = updates.prompt(initial, text, [], 18, "delivery", [])
        for order in ("", "@blue", "a,b", "@missing"):
            statement = f"tool.expect_pickups({order})"
            self.assertEqual(updates.prompt(initial, text, [], 18, "delivery", [],
                                            after_pickups=statement), before)
        guarded = dict(after_pickups="tool.expect_pickups()")
        for method in ("tail", "resume_back", "effects_back", "counted", "delivery", "landmarks"):
            _, prompt = updates.prompt(tree, text, [], 16, method, prior, **guarded)
            data = json.loads(prompt)
            self.assertEqual(data["available_calls"], ["wait_remaining()"])
            for key in ("transfers_per_call", "planned_placements", "planned_transfers"):
                if key in data:
                    self.assertEqual(list(data[key]), data["available_calls"])
            reply = "tool.transfer(a,top_b)" if method == "tail" else "tool.resume(stack)"
            result = execute(updates.flow(reply, tree, 16, method, 1, prior, **guarded),
                             lambda *_: self.fail("Unexpected motion"))
            self.assertEqual((result["error"]["code"], result["legs"]), ("NO_CHOICE", []))
        for condition, code in (("@missing", "NO_REFERENCE"), ("b,a", "NO_CHOICE")):
            with self.assertRaises(resume.RCLError) as error:
                updates.window(tree, 16, "resume", prior,
                               after_pickups=f"tool.expect_pickups({condition})")
            self.assertEqual(error.exception.detail["code"], code)

    def test_placement_references_follow_the_current_offer_and_preserve_the_opening_frame(self):
        snapshot = deepcopy(self.tree)
        actual = resume.placement_references(self.tree, 16, **self.context)
        self.assertEqual(actual, {
            "tool.resume(stack)": [dict(load="a", to="top_b", above="b", dz_m=.05)],
            "tool.resume(swap)": [dict(load="a", to="home_b", at_start_of=["b"]),
                                  dict(load="b", to="home_a", at_start_of=["a"])],
            "wait_remaining()": [],
        })
        actual["tool.resume(swap)"][0]["at_start_of"].clear()
        self.assertEqual(self.tree, snapshot)
        self.assertEqual(resume.placement_references(self.tree, 3, **self.context),
                         {k: v for k, v in actual.items() if k != "tool.resume(swap)"})
        self.assertEqual(resume.placement_references(self.tree, 1, **self.context), {"wait_remaining()": []})
        with self.assertRaises(resume.RCLError) as caught:
            resume.placement_references(dict(self.tree, snapshot="changed"), 16, **self.context)
        self.assertEqual(caught.exception.detail["code"], "STALE")
        broken = deepcopy(self.context)
        broken["result"]["legs"][0]["receipt"]["request_id"] = "switched"
        with self.assertRaises(resume.RCLError):
            resume.placement_references(self.tree, 16, **broken)

    def test_delivery_names_follow_the_measured_load_in_every_role(self):
        tree, context = deepcopy(self.tree), deepcopy(self.context)
        view = resume.delivery_references(tree, 16, delivered="已送达的方块", remaining="另一块", **context)
        self.assertEqual(view, {
            "tool.resume(stack)": [dict(load="另一块", to="top_b", above="已送达的方块", dz_m=.05)],
            "tool.resume(swap)": [dict(load="另一块", to="home_b", at_start_of=["已送达的方块"]),
                                  dict(load="已送达的方块", to="home_a", at_start_of=["另一块"])],
            "wait_remaining()": [],
        })
        self.assertEqual(tree, self.tree)
        self.assertEqual(context["result"], self.context["result"])
        self.assertEqual(resume.delivery_references(tree, 1, **context), {"wait_remaining()": []})
        self.assertEqual(resume.delivery_references(tree, 3, **context)["tool.resume(stack)"],
                         [dict(load="remaining", to="top_b", above="delivered", dz_m=.05)])
        self.assertEqual(resume.offer(tree, 16, **context)[0].bound, "tool.transfer(a,top_b)")
        self.reject("tool.transfer(remaining,top_b)", literal=True)

    def test_delivery_names_require_unique_labels_and_the_exact_release(self):
        points = self.tree["scene"]["objects"]
        for scene in ({"b": points["b"]}, dict(points, third=points["b"])):
            with self.assertRaises(resume.RCLError) as ambiguous:
                resume._delivery_labels(scene, "b", "delivered", "remaining")
            self.assertEqual(ambiguous.exception.detail["code"], "AMBIGUOUS")
        for label in ("", " b", "b", "home_a", "delivered", "x\ny", "x"*97, 1, None):
            with self.subTest(label=label), self.assertRaises(resume.RCLError):
                resume.delivery_references(self.tree, 16, remaining=label, **self.context)
        context = deepcopy(self.context)
        context["result"]["legs"][1]["receipt"]["request_id"] = "wrong-2"
        with self.assertRaises(resume.RCLError) as bad:
            resume.delivery_references(self.tree, 16, **context)
        self.assertEqual(bad.exception.detail["code"], "STALE")

    def test_relative_and_fixed_placements_do_not_infer_intent_from_ids(self):
        start = {"a": dict(role="object", position_m=[1, 0, 0]),
                 "b": dict(role="object", position_m=[1, 0, 0])}
        target = dict(role="target", position_m=[1, 0, 0])
        self.assertEqual(resume._placement("a", "top_b", target, start),
                         dict(load="a", to="top_b", at_start_of=["a", "b"]))
        target["position_m"][1] = .0001
        self.assertEqual(resume._placement("a", "top_b", target, start),
                         dict(load="a", to="top_b", at_start_of=[]))
        for offset in ([.001, 0, .05], [0, 0, -.05], [0, 0, 0]):
            target["anchor"] = dict(object="b", offset_m=offset)
            step = resume._placement("a", "home_a", target, start)
            self.assertEqual(step, dict(load="a", to="home_a", anchor="b", offset_m=offset))
            self.assertIsNot(step["offset_m"], offset)

    def test_no_authorization_from_names_or_partial_success(self):
        for raw in ("tool.resume(transfer)", "tool.resume(stack)\nwait_remaining()", "tool.apply(stack,b,a,base)",
                    "tool.transfer(a,top_b)", "tool.resume(swap,b,a,base)", "tool.resume()"):
            self.assertEqual(self.reject(raw), "NO_CHOICE")
        self.assertEqual(self.reject("tool.resume(stack)", literal=True), "NO_CHOICE")
        self.assertEqual(self.reject("tool.resume(swap)", slots=17), "BUDGET")
        self.assertEqual(self.reject("tool.resume(stack)", request="rua-0-0"), "INPUT")
        self.assertEqual(self.reject("tool.resume(stack)", tree=dict(self.tree, snapshot="later")), "STALE")
        for key, val in (("status", "failed"), ("legs", []), ("bound", "tool.transfer(a,base)")):
            context = deepcopy(self.context)
            context["result"][key] = val
            self.reject("tool.resume(stack)", context=context)

    def test_reject_changed_receipt_or_landmark(self):
        for key, value in (("request_id", "other"), ("reports", []), ("before", "elsewhere"), ("elapsed_ms", 0)):
            context = deepcopy(self.context)
            context["result"]["legs"][1]["receipt"][key] = value
            self.reject("tool.resume(stack)", context=context)
        context = deepcopy(self.context)
        current = context["result"]["legs"][1]["after"]
        current["scene"]["objects"]["home_b"]["position_m"][0] += .005
        self.assertEqual(self.reject("tool.resume(swap)", context=context, tree=current), "STALE")
        context = deepcopy(self.context)
        context["library"]["swap"]["targets"][-1] = "top"
        self.reject("tool.resume(swap)", context=context)

    def test_ambiguous_names_keep_arguments(self):
        initial = self.context["start"]
        programs = ["tool.apply(transfer,b,a,base,p)", "tool.apply(transfer,b,a,base,q)"]
        menu = shortcuts.offer(initial, "tool", programs, slots=18, library=self.library)
        context = dict(self.context, menu=menu)
        rows = resume.offer(self.tree, 16, **context)
        self.assertEqual([r.call for r in rows], [s.replace(".apply(", ".resume(") for s in programs])
        self.assertEqual(resume.placement_references(self.tree, 16, **context), {
            rows[0].call: [dict(load="a", to="p", at_start_of=[])],
            rows[1].call: [dict(load="a", to="q", at_start_of=[])],
        })
        self.assertEqual(resume.stable_calls([r.call for r in reversed(rows)]), tuple(r.call for r in rows))
        self.assertEqual(self.reject("tool.resume(transfer)", context=context), "NO_CHOICE")
        self.assertEqual(self.reject("wait_remaining()", context=context), "NO_CHOICE")
