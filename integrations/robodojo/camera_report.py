"""Classify one independent Isaac RGB probe, including a crash of the worker."""

import argparse
import hashlib
import json
from pathlib import Path

RGB = b"RCL_ISAAC_RGB_OK (240, 320, 3)"


def inspect(folder, exit_code):
    """No simulator import, task selection, model call or network access."""
    if type(exit_code) is not int or not 0 <= exit_code <= 255:
        raise ValueError("Expected shell exit status")
    raw = (folder / "camera.log").read_bytes()
    frames = raw.splitlines().count(RGB)
    # Kit can log an unsuccessful first attempt and then recover in compatibility mode.
    creation_failed = b"[gpu.foundation.plugin] No device could be created." in raw
    if b"Failed to create any GPU devices" in raw or (creation_failed and frames == 0):
        reason = "graphics_device_unavailable"
    elif b"RuntimeError: No nonuniform RGB image received" in raw:
        reason = "no_rgb_variation"
    elif exit_code or b"Fatal Python error:" in raw:
        reason = "worker_failed"
    elif frames != 1:
        reason = "missing_or_duplicate_frame_proof"
    else:
        reason = None
    return dict(phase="camera", exit_code=exit_code, ready=reason is None, failure=reason,
                frame_markers=frames, log_sha256=hashlib.sha256(raw).hexdigest(),
                scored_episodes=0, score=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("exit_code", type=int)
    args = parser.parse_args()
    report = inspect(args.folder, args.exit_code)
    with (args.folder / "camera.json").open("x", encoding="utf8") as out:
        json.dump(report, out, indent=2, sort_keys=True)
        out.write("\n")
    print("Camera:", report["failure"] or "ready", "| Probe only, zero scored episodes.")
    return 0 if report["ready"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
