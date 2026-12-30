"""MuJoCo camera with neutral registered IDs. Neutral rendering removes all color assignments."""

import io
from contextlib import contextmanager

import mujoco as mj
from PIL import Image, ImageDraw, ImageFont

from ..navigation.camera import project


@contextmanager
def camera(world, width=480, *, angle=180, elevation=-48, distance=0.85):
    m = world.model
    v, q = m.vis.global_, m.vis.quality
    old = v.offwidth, v.offheight, q.offsamples, q.shadowsize
    try:
        v.offwidth = v.offheight = width
        q.offsamples, q.shadowsize = 2, 1024
        view = mj.MjvCamera()
        mj.mjv_defaultCamera(view)
        view.lookat[:] = [1.305, 0.750, 0.420]
        view.elevation, view.azimuth, view.distance = elevation, angle, distance
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", round(width*0.056))
        cube_ids = set(world.cubes.values())
        pad_ids = {m.site(k).id for k in ("p", "q")}
        with mj.Renderer(m, width, width) as renderer:
            def capture(*, color=True, labels=True, projections=None):
                shared = world.spec.get("shared")
                view.elevation = -31 if shared and (angle, elevation) == (180, -48) else elevation
                renderer.update_scene(world.data, camera=view)
                if shared:
                    for geom in renderer.scene.geoms[:renderer.scene.ngeom]:
                        if geom.objtype == mj.mjtObj.mjOBJ_GEOM and geom.objid == world.table:
                            geom.rgba[:3] = [.53, .54, .56]
                if not color:
                    for geom in renderer.scene.geoms[:renderer.scene.ngeom]:
                        if (geom.objtype == mj.mjtObj.mjOBJ_GEOM and geom.objid in cube_ids
                                or geom.objtype == mj.mjtObj.mjOBJ_SITE and geom.objid in pad_ids):
                            geom.rgba[:] = [0.52, 0.52, 0.52, 1.]
                image = Image.fromarray(renderer.render())
                if not labels:
                    return image
                draw = ImageDraw.Draw(image)
                eye = mj.mjv_averageCamera(*renderer.scene.camera)
                points = {k: v for k, v in world.spec["targets"].items() if k in ("p", "q", "base", "spare")}
                items = {k: [*p[:2], 0.400] for k, p in points.items()}
                items.update({k: [*p[:2], p[2]+0.025] for k, p in world.read()["objects"].items()})
                taken = []
                for k, p in items.items():
                    x, y = project(eye, p, width, width)
                    # Project the ID onto the camera and place its neutral caption nearby.
                    if not (0 <= x < width and 0 <= y < width):
                        continue
                    if projections is not None:
                        projections[k] = [x, y]
                    pad = round(width*0.041)
                    half = max(pad, round(font.getlength(k)/2)+10)
                    sx, sy = (1 if x >= width/2 else -1), (1 if y >= width/2 else -1)
                    dist = round(width*0.143)
                    offsets = ((0, sy), (sx, 0), (-sx, 0), (0, -sy), (sx, sy), (-sx, -sy))
                    if shared and k != "base":
                        offsets = ((sx, sy), (sx, 0), (0, sy))
                    for dx, dy in offsets:
                        tx = min(width-half-3, max(half+3, x+dx*dist))
                        ty = min(width-pad-3, max(pad+3, y+dy*dist))
                        if all(abs(tx-a) > half+b+2 or abs(ty-c) > 2*pad+2 for a, c, b in taken):
                            break
                    taken.append((tx, ty, half))
                    draw.line((x, y, tx, ty), fill="#ffffff", width=5)
                    draw.line((x, y, tx, ty), fill="#161d29", width=2)
                    draw.rounded_rectangle((tx-half, ty-pad, tx+half, ty+pad), radius=pad//2,
                                           fill="#f5f6f8", outline="#161d29", width=2)
                    draw.text((tx, ty-1), k, font=font, fill="#161d29", anchor="mm")
                out = io.BytesIO()
                image.save(out, "PNG")
                return out.getvalue()
            yield capture
    finally:
        v.offwidth, v.offheight, q.offsamples, q.shadowsize = old
