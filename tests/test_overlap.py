"""A complete replacement run never draws missing trials from the interrupted one."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.rua.overlap import compare


def episode(index, start, end, seconds=0.5):
    return dict(seed=index, turns=[dict(rgb="frame", tree={"snapshot": start}, result={"before": start, "after": end},
                                        generation=dict(raw="hold()", seconds=seconds))], end={"snapshot": end})


class Overlap(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old, self.new = (Path(tmp.name)/name for name in ("first", "second"))
        self.row = episode(3, "a"*32, "b"*32)
        self.fresh = episode(3, "c"*32, "d"*32, 2)
        self.extra = episode(4, "e"*32, "f"*32)
        for folder, code, record in ((self.old, "1", self.row), (self.new, "0", self.fresh)):
            folder.with_suffix(".status").write_text(code)
            (folder/"images").mkdir(parents=True)
            (folder/"images"/"frame.png").write_bytes(b"pixels")
            (folder/"3.json").write_text(json.dumps(record))
        (self.new/"4.json").write_text(json.dumps(self.extra))

    def check(self, *archive):
        return compare(self.old, self.new, 2, archive or [self.extra, self.fresh])

    def test_independent_clocks_and_consistent_snapshot_renaming(self):
        initial = json.dumps(self.row, sort_keys=True)
        (self.old/"3.json").write_text(initial)
        self.assertEqual(self.check(), dict(matched=1, matched_calls=1, matched_images=1, repeated=2))
        self.assertEqual((self.old/"3.json").read_text(), initial)
        self.assertEqual(json.loads((self.new/"3.json").read_text()), self.fresh)

    def test_classify_a_changed_decision_or_contact(self):
        text = json.dumps(self.row)
        for changed in [text.replace("hold()", "release()"), text.replace("a"*32, "b"*32, 1),
                        text.replace("0.5", "-1"), text.replace("0.5", "true"),
                        text.replace('"seed": 3', '"seed": 3.0'), text.replace('3,', '0,"seed":3,', 1)]:
            (self.old/"3.json").write_text(changed)
            with self.assertRaises(ValueError):
                self.check()

    def test_whole_archive_must_match_and_include_duplicates(self):
        for wrong in [[self.fresh], [self.extra, self.extra], [self.extra, self.row]]:
            with self.assertRaisesRegex(ValueError, "packed"):
                self.check(*wrong)
        (self.new/"4.json").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete repeat"):
            self.check()

    def test_no_silent_loss_of_an_image_or_an_earlier_answer(self):
        (self.old/"images"/"frame.png").unlink()
        with self.assertRaisesRegex(ValueError, "Missing image referenced"):
            self.check()
        (self.old/"3.json").rename(self.old/"5.json")
        with self.assertRaisesRegex(ValueError, "missing episode"):
            self.check()

    def test_a_repeat_must_have_finished_and_preserved_every_image(self):
        state = self.new.with_suffix(".status")
        state.write_text("1")
        with self.assertRaisesRegex(ValueError, "exit state"):
            self.check()
        state.write_text("0")
        with self.assertRaisesRegex(ValueError, "separate"):
            compare(self.new, self.new, 2, [])
        image = self.new/"images"/"frame.png"
        image.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "Changed image"):
            self.check()
        image.unlink()
        with self.assertRaisesRegex(ValueError, "Missing image"):
            self.check()
