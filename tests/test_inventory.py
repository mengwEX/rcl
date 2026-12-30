"""An operator replay is reproducible evidence for a trial, never an extra scored attempt."""

import unittest
from unittest.mock import patch

from integrations.rua import inventory
from integrations.rua.contact.inference import checkpoint
from integrations.rua.records import STUDIES


class InventoryTests(unittest.TestCase):
    def test_declared_sources_and_numeric_ranges(self):
        proposals = inventory.plan()
        self.assertEqual(tuple(proposals), STUDIES)
        self.assertEqual(inventory.ranges({5, 8, 9, 17, 2, 4}), "2 4-5 8-9 17")
        self.assertEqual(inventory.ranges(inventory.reserved("refined")), "23100-23123 23140-23163 23180-23203")
        self.assertEqual(inventory.ranges(inventory.reserved("push")), "9200-9263")

    def test_confirmation_cases_cannot_be_reintroduced(self):
        train = {"guide-a": {1, 2}, "guide-b": {1, 2, 3}}
        self.assertEqual(inventory.disjoint({"guide-a": {4, 5}, "guide-b": {6}}, train), {4, 5, 6})
        for groups in ({"a": {5}, "b": {5, 6}}, {"a": {2}}, {"a": set()}):
            with self.assertRaises(ValueError):
                inventory.disjoint(groups, train)

    def test_confirmed_decisions_are_counted_once(self):
        row = dict(seed=23, operator=checkpoint(), turns=[dict(generation=dict(input_tokens=3, output_tokens=7))])
        entry = dict(episodes=2, commit="0"*40)
        a, b = ("old", "h1", "", 23, row), ("new", "h1", "", 23, row)
        with patch.object(inventory.records, "cases", return_value=[a, b]), patch.object(inventory, "digest"):
            summary = inventory.summary("push", entry, {23})
            self.assertEqual([summary[k] for k in ("episodes", "calls", "input_tokens", "output_tokens")],
                             [2, 2, 6, 14])
            with self.assertRaises(ValueError):
                inventory.summary("push", entry, {20})
        with patch.object(inventory.records, "cases", return_value=[a, a]), self.assertRaises(ValueError):
            inventory.summary("push", entry, {23})
