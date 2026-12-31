"""Learned orders must expand transparently or stop before an RPC."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from integrations.rua.plan import execute
from integrations.rua.tabletop import prefixes, purpose, relations, spelling
from rcl import RCLError, macro, shortcuts
from rcl.adapter import Adapter

from .test_contact import ContactArm
from .test_handling import TABLE

BOOK = dict(one=dict(order="xy", targets=["r", "on(x)"]),
            two=dict(order="xy", targets=["r", "s"]),
            three=dict(order="xyx", targets=["temp", "start_x", "start_y"]))
SWAP = "tool.apply(three,block,other,goal)"


class MacroTests(unittest.TestCase):
    def setUp(self):
        self.tree = Adapter(ContactArm()).observe()
        self.tree["scene"]["remaining_ms"] = 18000
        self.tree["nodes"][1]["handling"] = dict(TABLE)
        points = self.tree["scene"]["objects"]
        points["block"]["tags"] = ["red"]
        points["other"] = dict(role="object", position_m=[.35, -.01, .3], tags=["blue"])
        points["left"] = dict(role="target", position_m=points["block"]["position_m"])
        points["right"] = dict(role="target", position_m=points["other"]["position_m"])
        points["above"] = dict(role="target", position_m=[.25, .05, .35],
                               anchor=dict(object="block", offset_m=[0, 0, .05]))

    def reject(self, raw, code, *, slots=7, tree=None):
        def fail(*args):
            self.fail("Invalid source reached the transport")
        result = execute(macro.dispatch(raw, tree or self.tree, slots, "reject", library=BOOK), fail)
        self.assertEqual((result["status"], result["error"]["code"], result["legs"]), ("rejected", code, []))

    def test_static_and_relative_targets_and_explicit_clock(self):
        self.assertEqual(macro.pattern(BOOK["three"]).signature("tool", "three"), "tool.apply(three,x,y,temp)")
        expected = "tool.transfer(block,goal)\ntool.transfer(other,left)\ntool.transfer(block,right)"
        original = deepcopy(self.tree)
        self.assertEqual(macro.bind(SWAP, self.tree, library=BOOK), expected)
        self.assertEqual(macro.bind(SWAP+"\nwait_remaining()", self.tree, library=BOOK), expected+"\nwait_remaining()")
        self.assertEqual(macro.bind("tool.apply(three,@red,@blue,goal)", self.tree, library=BOOK, tags=True), expected)
        self.assertEqual(macro.bind("tool.apply(one,block,other,goal)", self.tree, library=BOOK),
                         "tool.transfer(block,goal)\ntool.transfer(other,above)")
        self.assertEqual(macro.bind("tool.apply(two,block,other,goal,left)", self.tree, library=BOOK),
                         "tool.transfer(block,goal)\ntool.transfer(other,left)")
        self.assertEqual(original, self.tree)

    def test_no_silent_inference_or_partial_execution(self):
        for source, code in [(SWAP+"\n"+SWAP, "SYNTAX"), (SWAP.replace("three", "unknown"), "UNSUPPORTED"),
                             (SWAP.replace("three", "two"), "ARITY"), (SWAP.replace("other", "block"), "CONFLICT"),
                             (SWAP.replace("other", "@blue"), "SYNTAX"), (SWAP.replace("other", "goal"), "ROLE"),
                             (SWAP.replace("goal", "right"), "OCCUPIED"),
                             ("tool.apply(two,block,other,goal,goal)", "CONFLICT")]:
            self.reject(source, code)
        self.reject(SWAP+"\nwait_remaining()", "BUDGET", slots=6)
        points = self.tree["scene"]["objects"]
        points["duplicate"] = points["left"].copy()
        self.reject(SWAP, "AMBIGUOUS")
        del points["duplicate"], points["left"]
        self.reject(SWAP, "NO_REFERENCE")
        self.reject("tool.apply(one,other,block,goal)", "NO_REFERENCE")

    def test_no_language_in_template_data(self):
        for order, targets in (("a", ["r"]), ("xxxy", ["r"]*4), ("xy", ["r"]), ("xy", ["r", "x"]),
                               ("x", ["on(x)"]), ("x", ["on(y)"]), ("x", ["start_bad"]),
                               ("x", ["goal)\nwait_ms(100)"]), ("x", [1])):
            with self.assertRaises(RCLError):
                macro.pattern(dict(order=order, targets=targets))
        with self.assertRaises(RCLError):
            macro.pattern(dict(BOOK["two"], after="wait_remaining()"))

    def test_destination_edits_preserve_pattern_and_measured_loads(self):
        original = "tool.apply(two,@red,@blue,goal,left)"
        library = dict(BOOK, alias=BOOK["two"])

        def changes(new, previous=original):
            return macro.destination_changes(previous, new, self.tree, library=library, tags=True)

        self.assertEqual(changes("tool.apply(two,block,other,left,goal)"), [
            dict(step=0, load="block", before="goal", after="left"),
            dict(step=1, load="other", before="left", after="goal")])
        self.assertEqual(changes("tool.apply(two,block,other,goal,left)"), [])
        self.assertEqual(changes("tool.apply(three,@red,@blue,left)", SWAP),
                         [dict(step=0, load="block", before="goal", after="left")])
        for raw in (SWAP, original.replace("two", "alias"), original.replace("@red,@blue", "@blue,@red")):
            with self.subTest(raw=raw), self.assertRaises(RCLError) as e:
                changes(raw)
            self.assertEqual(e.exception.detail["code"], "SCOPE")
        for raw in (original+"\nwait_remaining()", original.replace("goal", "missing"), "wait_remaining()",
                    original.replace("goal,", ""), original.replace("goal", "block"), original+"\n"+SWAP):
            with self.assertRaises(RCLError):
                changes(raw)
            with self.assertRaises(RCLError):
                changes(original, raw)

    def test_alias_menu_compares_roles_and_full_ordered_transfers(self):
        points = self.tree["scene"]["objects"]
        points["goal"]["tags"] = ["red"]
        points["left"]["tags"] = ["blue"]
        library = dict(BOOK, equivalent=BOOK["two"])
        listed = "tool.apply(two,@red,@blue,@red,@blue)"
        literal = "tool.apply(two,block,other,goal,left)"
        menu = macro.alias_menu(self.tree, [listed, "wait_remaining()"], slots=7, library=library)

        def resolve(source, **kwargs):
            return menu.bind(source, self.tree, **{"slots": 7, "library": library, **kwargs})

        for raw in (listed, literal, "tool.apply(two,@red,other,goal,@blue)"):
            self.assertEqual(resolve(raw), (1, listed))
        self.assertEqual(resolve("wait_remaining()"), (2, "wait_remaining()"))
        for raw in (literal.replace("two", "equivalent"), literal.replace("goal,left", "left,goal"),
                    literal.replace("block,other", "other,block"), literal.replace("goal", "block"),
                    literal.replace(",", ", "), literal+"\nwait_remaining()", "wait_ms(1000)", SWAP):
            with self.subTest(raw=raw), self.assertRaises(RCLError):
                resolve(raw)
        with self.assertRaisesRegex(RCLError, "one spelling"):
            macro.alias_menu(self.tree, [listed, literal], slots=7, library=library)
        for change in (dict(slots=6), dict(slots=True), dict(library=BOOK)):
            with self.assertRaises(RCLError) as e:
                resolve(literal, **change)
            self.assertEqual(e.exception.detail["code"], "STALE")
        points["left"]["tags"] = ["red"]
        with self.assertRaises(RCLError) as e:
            resolve(literal)
        self.assertEqual(e.exception.detail["code"], "STALE")
        with self.assertRaises(RCLError) as e:
            macro.alias_menu(self.tree, [listed], slots=7, library=library)
        self.assertEqual(e.exception.detail["code"], "AMBIGUOUS")

    def test_aliases_can_be_enabled_per_row_without_changing_exact_calls(self):
        points = self.tree["scene"]["objects"]
        points["goal"]["tags"] = ["red"]
        points["left"]["tags"] = ["blue"]
        color = "tool.apply(two,@red,@blue,@red,@blue)"
        other = "tool.apply(two,@red,@blue,@blue,@red)"
        names = [color]
        params = dict(slots=7, library=BOOK)
        offered = [other, color, "wait_remaining()"]
        menu = macro.alias_menu(self.tree, offered, aliases_for=names, **params)
        names.append(other)
        for i, call in enumerate(offered, 1):
            self.assertEqual(menu.bind(call, self.tree, **params), (i, call))
        literal = "tool.apply(two,block,other,goal,left)"
        self.assertEqual(menu.bind(literal, self.tree, **params), (2, color))
        with self.assertRaises(RCLError) as error:
            menu.bind(literal.replace("goal,left", "left,goal"), self.tree, **params)
        self.assertEqual(error.exception.detail["code"], "NO_CHOICE")
        exact = macro.alias_menu(self.tree, offered, aliases_for=(), **params)
        with self.assertRaises(RCLError):
            exact.bind(literal, self.tree, **params)
        for value in (color, False, [literal], [color, color], [None], [{}]):
            with self.subTest(value=value), self.assertRaises(RCLError):
                macro.alias_menu(self.tree, offered, aliases_for=value, **params)

    def test_alias_menu_requires_complete_bounded_calls(self):
        for calls in (None, [], [None], [SWAP]*129, [SWAP+"\nwait_remaining()"], [""]):
            with self.assertRaises(RCLError):
                macro.alias_menu(self.tree, calls, slots=7, library=BOOK)

    def test_offers_have_no_unbound_parameters_or_implicit_waits(self):
        options = macro.menu(self.tree, "tool", slots=7, library=BOOK)
        rows = options.rows()
        self.assertIn(SWAP+"\nwait_remaining()", options.calls)
        self.assertTrue(all(r["source"].endswith("\nwait_remaining()") for r in rows))
        self.assertTrue(all("temp" not in r["source"] and "transfer" in r["bound"] for r in rows))
        self.assertEqual(options.calls[::-1], macro.menu(
            self.tree, "tool", slots=7, library=BOOK, reverse=True).calls)
        self.assertNotIn(SWAP+"\nwait_remaining()", macro.menu(self.tree, "tool", slots=6, library=BOOK).calls)
        for i, row in enumerate(rows, 1):
            self.assertEqual(options.bind(f"select({i})", self.tree, slots=7), (i, row["source"]))
            self.assertEqual(row["bound"], macro.bind(row["source"], self.tree, library=BOOK))
        self.tree["scene"]["remaining_ms"] = 400
        self.assertEqual(macro.menu(self.tree, "tool", slots=1, library=BOOK).calls, ("wait_remaining()",))

    def test_never_reinterpret_an_old_menu(self):
        menu = macro.menu(self.tree, "tool", slots=7, library=BOOK)
        changed = deepcopy(self.tree)
        changed["scene"]["objects"]["block"]["tags"] = ["green"]
        def fail(*args):
            self.fail("Stale choice reached the transport")
        for tree, slots, book in ((changed, 7, BOOK), (self.tree, 6, BOOK),
                                  (self.tree, 7, dict(BOOK, one=BOOK["two"]))):
            result = execute(menu.dispatch("select(1)", tree, slots, "test", library=book), fail)
            self.assertEqual((result["error"]["code"], result["legs"]), ("STALE", []))
        with self.assertRaises(RCLError):
            menu.bind("select(129)", self.tree, slots=7)

    def test_limit_expansion_before_filtering(self):
        points = self.tree["scene"]["objects"]
        for i in range(40):
            points[f"goal{i}"] = dict(role="target", position_m=[.42, .1, .3])
        with self.assertRaises(RCLError) as raised:
            macro.menu(self.tree, "tool", slots=7, library=BOOK)
        self.assertEqual(raised.exception.detail["code"], "BUDGET")

    def test_historical_relations_require_consistent_evidence(self):
        samples = dict(one=[dict(r="x")], two=[dict(r="x", s="y"), dict(r="y", s="y")],
                       three=[dict(r=None), dict(r=None)])
        self.assertEqual(relations.learn(samples), dict(one={}, two={"s": "y"}, three={}))

    def test_roles_resolve_same_color_and_keep_both_orders(self):
        points = self.tree["scene"]["objects"]
        points.update(upper=dict(role="target", position_m=[.35, -.01, .35],
                                 anchor=dict(object="other", offset_m=[0, 0, .05])),
                      leftpad=dict(role="target", position_m=[.42, -.03, .3], tags=["blue"]),
                      rightpad=dict(role="target", position_m=[.28, -.02, .3], tags=["red"]))
        options = spelling.offers(self.tree, 18, "semantic")
        self.assertEqual(len(options), 6)
        self.assertEqual(options[::-1], spelling.offers(self.tree, 18, "opposite"))
        self.assertIn("tool.apply(transfer,@red,@blue,@red,@blue)", options)
        self.assertIn("tool.apply(swap,@blue,@red,goal)", options)
        self.assertNotIn("tool.apply(transfer,@red,@blue,@blue,@red)", options)
        self.assertEqual(len(spelling.offers(self.tree, 18, "sources")), 24)
        points["goal"]["tags"] = ["red"]
        self.assertEqual(spelling.alias(points, "rightpad"), "rightpad")
        self.assertEqual(spelling.alias(points, "block"), "@red")
        for p in points.values():
            p.pop("tags", None)
        self.assertEqual(spelling.offers(self.tree, 18, "semantic"),
                         spelling.offers(self.tree, 18, "sources"))

    def test_menu_cannot_execute_a_partial_copy(self):
        self.tree["scene"]["remaining_ms"] = 1200
        src = "wait_remaining() then move"
        def fail(*args):
            self.fail("Partial source copy reached the transport")
        data = execute(spelling.flow(src, self.tree, 1, "sources", 0), fail)
        self.assertEqual(data["error"]["code"], "NO_CHOICE")

    def test_shorthand_still_requires_the_verb_and_first_load(self):
        programs = [SWAP, "tool.apply(three,other,block,goal)", "tool.apply(one,block,other,goal)"]
        menu = shortcuts.offer(self.tree, "tool", programs, slots=7, library=BOOK)
        self.assertEqual(menu.calls, ("tool.choose(three,block)", "tool.choose(three,other)",
                                      "tool.choose(one,block)"))
        reversed_menu = shortcuts.offer(self.tree, "tool", programs[::-1], slots=7, library=BOOK)
        self.assertEqual(reversed_menu.rows(), menu.rows()[::-1])
        for call, source in zip(menu.calls, programs):
            self.assertEqual(menu.bind(call, self.tree, slots=7, library=BOOK)[1], source)
        for raw in ["tool.choose(three)", "tool.choose(three,other) + wait_remaining()", SWAP]:
            with self.assertRaises(RCLError):
                menu.bind(raw, self.tree, slots=7, library=BOOK)

    def test_shorthand_compares_resolved_references(self):
        self.tree["scene"]["objects"]["spare"] = dict(role="target", position_m=[.41, .18, .3])
        alias = "tool.apply(three,@red,@blue,goal)"
        with self.assertRaises(RCLError) as raised:
            shortcuts.offer(self.tree, "tool", [SWAP, alias], slots=7, library=BOOK, tags=True)
        self.assertEqual(raised.exception.detail["code"], "AMBIGUOUS")
        menu = shortcuts.offer(self.tree, "tool", [SWAP, alias.replace("goal", "spare")],
                               slots=7, library=BOOK, tags=True)
        self.assertEqual(menu.calls, ("tool.choose(three,block,other,goal)", "tool.choose(three,@red,@blue,spare)"))
        with self.assertRaises(RCLError):
            menu.bind("tool.choose(three,@red)", self.tree, slots=7, library=BOOK)
        with self.assertRaises(RCLError):
            shortcuts.offer(self.tree, "tool", [SWAP+"\nwait_remaining()"], slots=7, library=BOOK)

    def test_changed_choice_cannot_reach_transport(self):
        menu = shortcuts.offer(self.tree, "tool", [SWAP], slots=7, library=BOOK)
        changed = deepcopy(self.tree)
        changed["scene"]["objects"]["block"]["tags"] = ["green"]
        def fail(*args):
            self.fail("Stale shorthand reached transport")
        for tree, slots, book in ((changed, 7, BOOK), (self.tree, 6, BOOK),
                                  (self.tree, 7, dict(BOOK, three=BOOK["two"]))):
            data = execute(menu.dispatch(menu.calls[0], tree, slots, "test", library=book), fail)
            self.assertEqual((data["error"]["code"], data["legs"]), ("STALE", []))

    def test_finish_is_separate_and_verb_order_stays_fixed(self):
        self.tree["wait_remaining"] = True
        self.tree["scene"]["remaining_ms"] = 8400
        self.tree["nodes"][1]["actions"]["move"]["default_ms"] = 240
        self.tree["nodes"][2]["actions"]["curl"]["default_ms"] = 200
        points = self.tree["scene"]["objects"]
        points.update(upper=dict(role="target", position_m=[.35, -.01, .35],
                                 anchor=dict(object="other", offset_m=[0, 0, .05])),
                      pad1=dict(role="target", position_m=[.42, -.03, .3], tags=["blue"]),
                      pad2=dict(role="target", position_m=[.28, -.02, .3], tags=["red"]))
        with patch.object(prefixes, "read_json", return_value=dict(stack="stack", transfer="aaa", swap="swap")):
            _, _, short = prefixes.options(self.tree, 18, "short")
            _, calls, revised = prefixes.options(self.tree, 18, "revised")
            _, inverse, _ = prefixes.options(self.tree, 18, "revised_back")
            self.assertEqual(short.expansions, revised.expansions)
            self.assertEqual(calls, tuple(c.replace("transfer", "aaa") for c in short.calls))
            self.assertEqual(calls[-1], "wait_remaining()")
            self.assertEqual(inverse, calls[:-1][::-1]+calls[-1:])
            self.assertIn("tool.choose(aaa,@red)", calls)
            self.assertTrue(all("wait" not in s for s in revised.expansions[:-1]))
            for p in points.values():
                p.pop("tags", None)
            _, gray, _ = prefixes.options(self.tree, 18, "revised")
            self.assertEqual(len(gray), 25)
            self.assertNotIn("tool.choose(aaa,block)", gray)

    def test_word_review_can_only_change_one_label(self):
        history = dict(names=["first", "second"], history=[
            dict(pattern=v, historical_requests=["prior"]) for v in list(BOOK.values())[:2]])
        feedback = dict(verbs=dict(first=dict(unsuccessful=2), second=dict(unsuccessful=1)))
        for answer in ["reuse", "first", "second", "pick()", "third\nwait"]:
            def generate(text):
                return dict(raw=answer, input_tokens=50, output_tokens=2, seconds=.4)
            decision = purpose.derive(history, {"first": {}}, feedback, generate)
            self.assertEqual(decision["accepted"], answer == "reuse")
            word = "reuse" if decision["accepted"] else "first"
            self.assertEqual(decision["revised"], {"first": word, "second": "second"})
