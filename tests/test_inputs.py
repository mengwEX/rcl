"""A fresh seed, opening observation, complete input history and model reply are different claims."""

import unittest
from unittest.mock import patch

from integrations.rua import inputs


def episode(*user_ids, role="a", prompt="Lift", text="go"):
    turns = [dict(user_sha256=c*64, rgb="0"*64, generation=dict(raw=text)) for c in user_ids]
    if role:
        for turn in turns:
            turn["role_sha256"] = role*64
    return dict(operator=inputs.checkpoint(), instruction=prompt, turns=turns)


class InputTests(unittest.TestCase):
    def test_same_user_and_camera_without_a_role_cannot_establish_an_identical_call(self):
        known = inputs.trace(episode("1"))
        old = inputs.trace(episode("1", role=None))
        other = inputs.trace(episode("1", role="b"))
        info = inputs.summary("test", [known, old, other], inputs.Development([known]))
        self.assertEqual((info["episodes"], info["view_seen"], info["opening_seen"]), (3, 3, 1))
        self.assertEqual((info["known_paths"], info["path_seen"], info["distinct_paths"]), (2, 1, 2))
        info = inputs.summary("test", [known], inputs.Development([old]))
        self.assertEqual(info["view_seen"], 1)
        self.assertEqual(info["opening_seen"], 0)

    def test_same_opening_can_have_distinct_continuations(self):
        base = inputs.trace(episode("1", "2"))
        rows = [base, inputs.trace(episode("1", "3")), inputs.trace(episode("1")),
                inputs.trace(episode("1", "2", text="stay"))]
        result = inputs.summary("two panels", rows, inputs.Development([base]))
        self.assertEqual((result["distinct_openings"], result["opening_seen"]), (1, 4))
        self.assertEqual((result["distinct_paths"], result["path_seen"]), (3, 2))
        self.assertEqual((result["calls"], result["distinct_calls"], result["inconsistent_replies"]), (7, 3, 2))
        self.assertEqual(inputs.summary("all", rows)["path_seen"], "")

    def test_only_live_development_archives_enter_the_index(self):
        choices = [("method", "h1", "", 1, episode("1"))]
        with patch.object(inputs.records, "cases", return_value=choices) as reader:
            result = inputs.build((), development=True)
        self.assertEqual({c.args[0] for c in reader.call_args_list}, set(inputs.DEV))
        self.assertTrue(all(c.kwargs["development"] for c in reader.call_args_list))
        self.assertNotIn("approach", inputs.DEV)
        self.assertEqual(result[-1]["episodes"], len(inputs.DEV))
        self.assertEqual(result[-1]["distinct_openings"], 1)

    def test_invalid_archives_fail(self):
        with self.assertRaisesRegex(ValueError, "Invalid input"):
            inputs.trace(episode("g"))
        with self.assertRaisesRegex(ValueError, "empty history"):
            inputs.trace(episode())
        with self.assertRaisesRegex(ValueError, "Unexpected operator"):
            inputs.trace(dict(episode("3"), operator="other"))
        with patch.object(inputs.records, "cases", return_value=[("m", "h1", "", 1, episode("2"))]*2):
            with self.assertRaisesRegex(ValueError, "Duplicate episode"):
                inputs.scan(("push",), inputs.HERE, False)
