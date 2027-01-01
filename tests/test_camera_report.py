"""The camera gate must not accept a successful process exit without a real marker."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from integrations.robodojo.camera_report import RGB, inspect

ROOT = Path(__file__).resolve().parents[1]


class Report(unittest.TestCase):
    def test_diagnosis(self):
        attempt = b"[Error] [gpu.foundation.plugin] No device could be created. Some known system issues:\n"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for code, raw, expected in (
                (0, RGB + b"\r\n", None),
                (0, RGB + b" extra\n", "missing_or_duplicate_frame_proof"),
                (0, b"", "missing_or_duplicate_frame_proof"),
                (0, attempt, "graphics_device_unavailable"),
                (0, attempt + RGB, None),
                (0, attempt + RGB + b"\n" + RGB, "missing_or_duplicate_frame_proof"),
                (0, b"[unrelated] No device could be created.\n", "missing_or_duplicate_frame_proof"),
                (0, b"\n".join((RGB, RGB)), "missing_or_duplicate_frame_proof"),
                (1, RGB, "worker_failed"),
                (0, b"Fatal Python error: failure\n" + RGB, "worker_failed"),
                (139, b"\xfe Failed to create any GPU devices\nFatal Python error:", "graphics_device_unavailable"),
                (0, b"RuntimeError: No nonuniform RGB image received", "no_rgb_variation"),
            ):
                with self.subTest(code=code, raw=raw):
                    (folder / "camera.log").write_bytes(raw)
                    report = inspect(folder, code)
                    self.assertEqual(report["failure"], expected)
                    self.assertIs(report["ready"], expected is None)
                    self.assertIsNone(report["score"])
                    self.assertEqual(report["scored_episodes"], 0)
            for code in (True, -1, 300, 0.0):
                with self.assertRaises(ValueError):
                    inspect(folder, code)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("python3"), "Shell launcher")
    def test_worker_and_parent_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            worker = folder / "python"
            worker.write_text('#!/bin/sh\nprintf "%s\\n" "$FRAME"\nexit "$STATUS"\n', encoding="utf8")
            worker.chmod(0o700)
            for mode, code, text, expected in (
                ("--probe", 0, RGB.decode(), 0),
                ("--run", 0, "", 3),
                ("--run", 139, "Failed to create any GPU devices", 3),
                ("--run", 1, RGB.decode(), 3),
            ):
                with self.subTest(code=code, text=text):
                    out = folder / f"probe {mode} {code}"
                    env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], CONDA_DEFAULT_ENV="probe",
                               RCL_SIM_ENV="probe", FRAME=text, STATUS=str(code), RCL_OUTPUT=str(out),
                               RCL_POLICY_ENV=str(folder / "absent"), RCL_DOJO=str(folder / "absent"))
                    result = subprocess.run(["bash", ROOT / "scripts/run-dojo.sh", mode],
                                            capture_output=True, env=env, timeout=15)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    report = json.loads((out / "camera.json").read_text())
                    self.assertEqual(report, inspect(out, code))
                    self.assertIs(report["ready"], expected == 0)
                    self.assertEqual(sorted(p.name for p in out.iterdir()), ["camera.json", "camera.log"])
