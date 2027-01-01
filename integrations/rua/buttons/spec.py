"""Clock and sensor contract shared by the X5 driver and the offline auditor."""

TICK = 4
WINDOW = 40
KEYS = "abcd"
BUTTONS = {"left": "ab", "right": "cd"}
CENTERS = (-.352, -.248, .248, .352)
HOLDS = (320, 480, 640)
OVERHEAD = 2400
DEPTH_UM = 5000
CONTACT_MN = 100
SKEW = 16
TOLERANCE = 40
DRIVES = ("step", "ramp", "calibrated")


def capability(side):
    return {"enabled": True, "locks": [side], "refs": list(BUTTONS[side]),
            "min_ms": OVERHEAD+HOLDS[0], "max_ms": OVERHEAD+HOLDS[-1], "default_ms": OVERHEAD+HOLDS[1],
            "holds_ms": list(HOLDS), "overhead_ms": OVERHEAD, "approach_ms": 1080,
            "tolerance_ms": TOLERANCE, "settle_ms": 1000, "contact_window_ms": [40, 12],
            "pair_skew_ms": SKEW}
