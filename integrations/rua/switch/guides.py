"""Guide variants after the operator copied a menu header and an over-budget wait."""

import io
import json

from rcl.compact import catalog

from ..contact.inference import rgb_digest
from ..report import require

METHODS = ("fields", "series", "sensed", "sensed_series")
CLOCKS = ("header", "literal", "remaining")
ALL = METHODS+CLOCKS
SENSED = ("sensed", "sensed_series")+CLOCKS
SERIES = ("series", "sensed_series")+CLOCKS
COPY = "Copy the one available timer call exactly. Start your response with wait_. No other text."


def sample(png):
    """Measure two registered 21 by 21 patches. No access to the panel generator."""
    from PIL import Image

    from .camera import CENTERS
    with Image.open(io.BytesIO(png)) as image:
        values = []
        for x, y in CENTERS:
            pixels = iter(image.crop((x-10, y-10, x+11, y+11)).tobytes())
            votes = [0, 0]
            for r, g, b in zip(pixels, pixels, pixels):
                votes[0] += r-max(g, b) >= 80
                votes[1] += b-max(r, g) >= 80
            values.append(votes)
        return dict(rgb=rgb_digest(png), votes=values)


def readings(record):
    votes = record["votes"]
    require(len(votes) == 2 and all(len(v) == 2 and all(type(i) is int and 0 <= i <= 441 for i in v)
                                   and sum(v) <= 441 for v in votes), "Invalid lamp samples")
    return ["red" if r > 220 else "blue" if b > 220 else "unknown" for r, b in votes]


BASE = """Use compact RCL to follow the user's request. Each image shows the panel above the lever.
Read the two current lights from left to right. Translate EACH color to a duration using this user's mapping.
Output the two presses for the CURRENT panel only. Do not include a wait. A new image will follow.
Only executable RCL, no title, explanation or Markdown. Write bare integer times and the unquoted ID.
Use the exact call name and argument order in the signature. Substitute actual durations for the placeholders."""
TWO = """Write TWO lines. One press per line. If both lights have the same color repeat the identical line."""
ONE = """Write ONE line. Use the two durations in one call, even for two identical colors."""


def prompt(tree, text, clock, method, history, observation):
    cap = catalog(tree)["calls"]["left.hand.press_ms"]
    role = BASE+"\n"+(ONE if method in SERIES else TWO)
    inputs = dict(request=text, elapsed_ms=clock["elapsed_ms"], previous=history)
    if method in SENSED:
        inputs.update(lights_left_to_right=readings(observation))
    args = "first,second" if method in SERIES else "hold"
    inputs.update(signature=f"left.hand.press_ms(lever,{args})", duration_options_ms=cap["holds_ms"])
    return role, json.dumps(inputs, ensure_ascii=False, separators=(",", ":"))
