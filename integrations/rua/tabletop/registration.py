"""Derive appearance at reset from the same labeled frame. No access to palette, score or desired order."""

from ..contact.inference import rgb_digest
from ..report import require

CHANNELS = ("red", "green", "blue")
RADIUS = 10
AREA = (2*RADIUS+1)**2


def measure(png, projections):
    """Count pixels whose brightest primary exceeds both others by at least 80 levels."""
    import io

    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        data = {}
        for name, (x, y) in sorted(projections.items()):
            if not (RADIUS <= x < image.width-RADIUS and RADIUS <= y < image.height-RADIUS):
                continue
            sample = image.crop((x-RADIUS, y-RADIUS, x+RADIUS+1, y+RADIUS+1))
            counts = [0, 0, 0]
            pixels = iter(sample.tobytes())
            for a, b, c in zip(pixels, pixels, pixels):
                counts[0] += a-max(b, c) >= 80
                counts[1] += b-max(a, c) >= 80
                counts[2] += c-max(a, b) >= 80
            data[name] = dict(center_px=[x, y], votes=counts)
    return dict(rgb=rgb_digest(png), samples=data)


def labels(record):
    tags = {}
    for k, sample in record["samples"].items():
        votes, center = sample["votes"], sample["center_px"]
        require(len(votes) == len(CHANNELS) and all(type(v) is int and v >= 0 for v in votes) and
                sum(votes) <= AREA and len(center) == 2 and all(type(p) is int and RADIUS <= p < 480-RADIUS
                                                              for p in center), "Invalid color sample")
        if max(votes)*2 > AREA:
            tags[k] = [CHANNELS[votes.index(max(votes))]]
    return tags


def observe(render, color):
    projections = {}
    png = render(color=color, projections=projections)
    return measure(png, projections)


def annotate(points, tags):
    """The fixture has two persistent ID tracks and publishes world-Z top points for its cubes."""
    for name, item in points.items():
        if name in tags:
            item["tags"] = list(tags[name])
        if name in ("top_a", "top_b"):
            item["anchor"] = dict(object=name[4:], offset_m=[0, 0, .05])
    return points
