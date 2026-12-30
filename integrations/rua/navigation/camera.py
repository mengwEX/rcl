"""Overhead MuJoCo RGB and registered RUA waypoint tags. No task scoring in this view."""

import io
from contextlib import contextmanager

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont

COLORS = {"red": "#ee3d3c", "yellow": "#ffda25", "blue": "#398aff", "pink": "#f957d0", "green": "#25cc64"}
SHADE = "#d1d6dc"
COLORS["off"] = SHADE


def project(camera, xyz, width, height):
    direction = np.asarray(camera.forward, dtype=float)
    right = np.cross(direction, camera.up)
    rel = np.asarray(xyz)-camera.pos
    depth = np.dot(rel, direction)
    scale = camera.frustum_near*height/(camera.frustum_top-camera.frustum_bottom)/depth
    return round(width/2+scale*np.dot(rel, right)), round(height/2-scale*np.dot(rel, camera.up))


@contextmanager
def overhead(u, width=480):
    model = u.model
    v, q = model.vis.global_, model.vis.quality
    old = v.offwidth, v.offheight, q.offsamples, q.shadowsize
    try:
        v.offwidth = v.offheight = width
        q.offsamples, q.shadowsize = 2, 1024
        camera = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(camera)
        camera.lookat[:] = [3, 3, 0.6]
        camera.elevation, camera.azimuth, camera.distance = -89.9, 90, 12.5
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", round(width*0.067))
        radius = round(width*0.050)
        # The upstream task recolors its own checkpoint geoms when scoring a crossing.
        # Keep the camera independent of that state, including colors from prior resets.
        markers = {model.geom("intersection_"+k).id for k in "abcd"}
        with mujoco.Renderer(model, width, width) as renderer:
            def capture(points, palette, *, color=True, projections=None, trail=None):
                renderer.update_scene(u.data, camera=camera)
                for geom in renderer.scene.geoms[:renderer.scene.ngeom]:
                    if geom.objtype == mujoco.mjtObj.mjOBJ_GEOM and geom.objid in markers:
                        geom.rgba[:] = [0.35, 0.35, 0.35, 1.]
                rgb = Image.fromarray(renderer.render())
                draw = ImageDraw.Draw(rgb)
                view = mujoco.mjv_averageCamera(*renderer.scene.camera)
                if trail:
                    # Display-only paths. The sign sensor never passes this argument.
                    path = [project(view, [*xy, .08], width, width) for xy in trail]
                    if len(path) > 1:
                        draw.line(path, fill="#142f33", width=6)
                        draw.line(path, fill="#64ecc1", width=3)
                    x, y = path[-1]
                    draw.ellipse((x-9, y-9, x+9, y+9), outline="#64ecc1", width=3)
                for name, point in sorted(points.items()):
                    x, y = project(view, point, width, width)
                    dot = max(4, radius//4)
                    fill = COLORS[palette[name]] if color else SHADE
                    tx = x+radius if x > width*.65 else x-radius
                    ty = y+2*radius if y > width*.5 else y-2*radius
                    if min(tx, ty, width-tx, width-ty) < radius:
                        raise ValueError("Waypoint outside camera")
                    if projections is not None:
                        projections[name] = (tx, ty, radius)
                    draw.line((x, y, tx, ty), fill="#1c2631", width=5)
                    draw.line((x, y, tx, ty), fill=fill, width=2)
                    draw.ellipse((x-dot, y-dot, x+dot, y+dot), fill=fill, outline="#1c2631", width=2)
                    draw.ellipse((tx-radius, ty-radius, tx+radius, ty+radius), fill=fill, outline="#1c2631", width=3)
                    draw.text((tx, ty), name, font=font, fill="#111820", anchor="mm")
                out = io.BytesIO()
                rgb.save(out, "PNG")
                return out.getvalue()
            yield capture
    finally:
        v.offwidth, v.offheight, q.offsamples, q.shadowsize = old
