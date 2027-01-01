"""An observed tag renames an existing choice without adding a motion."""

import json
import os
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from importlib.util import find_spec
from itertools import product

from benchmarks.walking import read
from integrations.rua.assets import DEFAULT, MOUNTS
from integrations.rua.buttons import calibration as c
from integrations.rua.buttons import names, registration
from integrations.rua.buttons import requests as q
from rcl import RCLError, press_pair


class Names(unittest.TestCase):
    def setUp(self):
        stream = read(c.OUT)
        try:
            self.tree = next(stream)["run"]["before"]
        finally:
            stream.close()
        self.tags = dict(zip(q.KEYS, q.COLORS, strict=True))
        for k, name in self.tags.items():
            self.tree["scene"]["objects"][k]["tags"] = [name]
        self.menu = q.choices(self.tree, names.TEST.start)

    def test_ambiguity_or_unseen_tags_stop_the_whole_selection(self):
        invalid = [[], ["@red"], ["red", *names.TAGS[1:]], ["@orange", *names.TAGS[1:]],
                   ["@blue", *names.TAGS[1:]], [*names.TAGS, "@hot"], "@all", [None]]
        for bad in invalid:
            with self.subTest(tags=bad), self.assertRaises(RCLError):
                self.menu.tagged(self.tree, bad)
        changed = deepcopy(self.tree)
        changed["scene"]["objects"]["b"]["tags"].append("red")
        with self.assertRaises(RCLError):
            q.choices(changed, names.TEST.start).tagged(changed, names.TAGS)
        self.tree["scene"]["objects"]["a"]["tags"].append("hot")
        with self.assertRaises(RCLError):
            q.choices(self.tree, names.TEST.start).tagged(self.tree, (*names.TAGS, "@hot"))

    def test_round_trip_and_member_order(self):
        tagged = self.menu.tagged(self.tree, names.TAGS)
        self.assertEqual(len(tagged.choices), 37)
        for label, original in tagged.choices:
            self.assertEqual(tagged.bind(label, self.tree), original)
            if label == q.WAIT:
                continue
            with self.assertRaises(RCLError):
                tagged.bind(original, self.tree)
            with self.assertRaises(RCLError):
                self.menu.bind(label, self.tree)
            kind, args = label[:-1].split("(")
            a, b, ms = args.split(",")
            flipped = tagged.bind(f"{kind}({b},{a},{ms})", self.tree)
            if kind == "together":
                self.assertEqual(flipped, original)
            else:
                self.assertNotEqual(flipped, original)
        pair = c.pair("ac", 480)
        self.assertEqual(tagged.bind("together(@red,@green,480)", self.tree), pair)
        for answer in ("then(@red,@blue,480)", "then(@red,@green,481)", "together(@red,c,480)",
                       "then(a,c,480)", q.WAIT+"\n"+q.WAIT, "together(@red,@unknown,480)"):
            with self.assertRaises(RCLError):
                tagged.bind(answer, self.tree)
        with self.assertRaises(RCLError):
            replace(tagged, choices=((q.WAIT, pair),)).bind(q.WAIT, self.tree)
        with self.assertRaises(RCLError):
            tagged.bind(q.WAIT, dict(self.tree, snapshot="changed"))
        moved = deepcopy(self.tree)
        moved["scene"]["objects"]["c"]["tags"] = ["red"]
        with self.assertRaises(RCLError):
            tagged.bind("together(@red,@green,480)", moved)

    def test_templates_preserve_sparse_pairs_each_order_and_hold(self):
        sources = [q.WAIT, "wait_ms(320)", c.pair("ac", 480), c.pair("ac", 320), c.pair("bd", 480),
                   q.sequence("ac", 640, "right_first"), q.sequence("ad", 640, "left_first")]
        sparse = press_pair.offer(self.tree, sources)
        for menu in (sparse, self.menu):
            for view in (menu, menu.tagged(self.tree, names.TAGS)):
                answers = []
                for reverse in (False, True):
                    rows = view.templates(self.tree, reverse=reverse)
                    self.assertEqual(len(rows), 5 if menu is sparse else 3)
                    values = []
                    for row in rows:
                        for fields in product(*row["fields"].values()):
                            answer = row["template"].format_map(dict(zip(row["fields"], fields, strict=True)))
                            values.append((answer, view.bind(answer, self.tree)))
                    self.assertCountEqual(values, view.choices)
                    answers.append(values)
                self.assertEqual(answers[0], answers[1][::-1])
                for invalid in (0, None, "false"):
                    with self.assertRaises(RCLError):
                        view.templates(self.tree, reverse=invalid)
                with self.assertRaises(RCLError):
                    view.templates(dict(self.tree, snapshot="stale"))
                with self.assertRaises(RCLError):
                    replace(view, choices=((view.choices[0][0], view.choices[1][1]),)).templates(self.tree)

    def test_weak_votes_do_not_trigger_guessing(self):
        votes = {k: [0 if x != tag else 400 for x in q.COLORS] for k, tag in self.tags.items()}
        record = {"rgb": "a"*64, "votes": votes}
        self.assertEqual(registration.labels(record), self.tags)
        for row in ([0]*4, [249, 0, 0, 0], [400, 160, 0, 0]):
            votes["a"] = row
            self.assertNotIn("a", registration.labels(record))
        for row in ([True, 0, 0, 0], [0, 0, 0], [-1, 0, 0, 0], [registration.AREA, 1, 0, 0]):
            votes["a"] = row
            with self.assertRaises(ValueError):
                registration.labels(record)

    def test_same_image_and_inventory_different_display(self):
        for reverse in (False, True):
            offered = []
            for mode in names.MODES:
                message, choices = names.display(self.tree, self.menu, self.tags, "Try this.", reverse, mode)
                user = json.loads(message)
                self.assertEqual(user["request"], "Try this.")
                self.assertEqual("observed" in user, mode != "ids")
                self.assertEqual(len(user["available"]), len(self.menu.choices))
                offered.append([choices.bind(x, self.tree) for x in user["available"]])
            self.assertEqual(offered[0], offered[1])
            self.assertEqual(offered[0], offered[2])

    def test_balance_without_reuse_of_a_color_layout_and_question(self):
        cases = [names.scenario(s) for s in names.TEST]
        earlier = {tuple(c["colors"]): c for c in (q.scenario(i) for i in q.TEST)}
        self.assertEqual(len({tuple(c["rails"]) for c in cases}), len(cases))
        self.assertEqual(len({tuple(c["colors"]) for c in cases}), len(cases))
        for case in cases:
            old = earlier[tuple(case["colors"])]
            for field in ("keys", "hold", "rails"):
                self.assertNotEqual(case[field], old[field])
            self.assertEqual(len(set(names.schedule(case["seed"]))), 48)
        colors = Counter(tuple(c["colors"][q.KEYS.index(k)] for k in c["keys"]) for c in cases)
        self.assertEqual((len(colors), set(colors.values())), (12, {2}))
        holds = Counter((c["keys"], c["hold"]) for c in cases)
        self.assertEqual((len(holds), set(holds.values())), (12, {2}))


@unittest.skipUnless((DEFAULT / MOUNTS).is_file() and os.environ.get("MUJOCO_GL")
                     and all(find_spec(m) for m in ("mujoco", "numpy", "yaml", "scipy", "PIL")),
                     "Use the RUA simulator with a rendering backend")
class Camera(unittest.TestCase):
    @unittest.skipUnless(find_spec("imageio_ffmpeg"), "Install the video dependencies")
    def test_comparison_preserves_the_operator_errors_and_order(self):
        from integrations.rua.buttons.comparison import trials

        row = list(read(q.ROOT / "names-dev.jsonl.gz"))[-1]
        self.assertEqual(row["case"]["seed"], 64603)
        requests = list(product(("right_first", "together"), (False, True)))
        recorded = list(trials(row, requests))
        self.assertEqual([[mark for _, mark in group] for group in recorded],
                         [["keys", "keys", "correct"], ["order", "duration", "correct"],
                          ["keys", "correct", "order"], ["correct", "correct", "correct"]])
        for (intent, reverse), group in zip(requests, recorded, strict=True):
            for (answer, _), mode in zip(group, names.MODES, strict=True):
                self.assertEqual((answer["mode"], answer["language"], answer["intent"], answer["reverse"]),
                                 (mode, "en", intent, reverse))
                self.assertIn(answer, row["answers"])
        # A valid sequence cannot stand in for the rejected or incorrect choice of another view.
        recorded[1][0][0]["code"] = recorded[1][2][0]["code"]
        with self.assertRaises(ValueError):
            list(trials(row, requests))

    def test_one_measurement_for_all_actions_and_orders(self):
        from integrations.rua.buttons.device import Station

        station = Station(register=True)
        self.addCleanup(station.close)
        seed = names.TEST.start
        row = names.episode(station, None, seed)
        marks, _ = names.inspect(row, seed, control=True)
        self.assertEqual(len(marks), 48)
        self.assertEqual(set(marks.values()), {"correct"})
        self.assertEqual(len(row["branches"]), 4)
        q.replay(station, row)
        self.assertEqual(station.registration, row["reading"])
        tags = registration.labels(row["reading"])
        self.assertEqual(tags, dict(zip(q.KEYS, names.scenario(seed)["colors"])))
        for path, value in [(("before", "scene", "objects", "c", "tags"), ["wrong"]),
                            (("reading", "votes", "a"), [120, 121, 120, 120]),
                            (("reading", "rgb"), "b"*64),
                            (("answers", 1, "reverse"), 0),
                            (("answers", 2, "user"), "next"),
                            (("answers", 8, "code"), None)]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                changed = deepcopy(row)
                node = changed
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                names.inspect(changed, seed, control=True)
