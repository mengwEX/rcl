"""Read colors from calibrated windows in the head image before a switch task arrives."""

from ..contact.inference import rgb_digest
from ..report import require
from .spec import KEYS

COLORS = ("red", "blue", "green", "yellow")
# Pixel centers in the fixed camera. Travel on either rail stays inside its window.
CENTERS_PX = {k: (x, 160) for k, x in zip(KEYS, (105, 169, 471, 535), strict=True)}
RADIUS = 20
AREA = (2*RADIUS+1)**2


def measure(png):
    """The only input is the 640x400 RGB image. Keep the vote counts for offline inspection."""
    from io import BytesIO

    from PIL import Image

    votes = {}
    with Image.open(BytesIO(png)) as image:
        require(image.mode == "RGB" and image.size == (640, 400), "Expected the calibrated head camera")
        for key, (x, y) in CENTERS_PX.items():
            crop = image.crop((x-RADIUS, y-RADIUS, x+RADIUS+1, y+RADIUS+1))
            counts = [0]*len(COLORS)
            pixels = iter(crop.tobytes())
            for r, g, b in zip(pixels, pixels, pixels):
                if min(r, g)-b >= 80 and abs(r-g) <= 90:
                    counts[3] += 1
                elif r-max(g, b) >= 80:
                    counts[0] += 1
                elif b-max(r, g) >= 80:
                    counts[1] += 1
                elif g-max(r, b) >= 80:
                    counts[2] += 1
            votes[key] = counts
    return dict(rgb=rgb_digest(png), votes=votes)


def labels(reading):
    """Leave uncertain switches untagged. Never fill in the last color by elimination."""
    named = {}
    require(isinstance(reading, dict) and set(reading) == {"rgb", "votes"}
            and isinstance(reading["rgb"], str) and len(reading["rgb"]) == 64
            and all(c in "0123456789abcdef" for c in reading["rgb"])
            and isinstance(reading["votes"], dict) and set(reading["votes"]) == set(KEYS),
            "Missing switch observation")
    for key in KEYS:
        row = reading["votes"][key]
        require(isinstance(row, list) and len(row) == len(COLORS)
                and all(type(v) is int and v >= 0 for v in row) and sum(row) <= AREA, "Invalid votes")
        if max(row) >= 250 and 10*max(row) >= 9*sum(row):
            named[key] = COLORS[row.index(max(row))]
    return named
