"""A virtual two-light panel composited onto an unmodified Door observation."""

import io
from contextlib import contextmanager

import mujoco
from PIL import Image, ImageDraw, ImageFont

from ..navigation.camera import COLORS

CENTERS = ((158, 52), (322, 52))


@contextmanager
def camera(u, *, width=480):
    model = u.model
    v, q = model.vis.global_, model.vis.quality
    old = v.offwidth, v.offheight, q.offsamples, q.shadowsize
    try:
        v.offwidth = v.offheight = width
        q.offsamples, q.shadowsize = 2, 1024
        view = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(view)
        view.lookat[:] = [.30, .20, 1.37]
        view.elevation, view.azimuth, view.distance = -13, 65, 1.6
        scale = width/480
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", round(24*scale))
        with mujoco.Renderer(model, width, width) as renderer:
            def render(lights, *, as_image=False):
                renderer.update_scene(u.data, camera=view)
                # Omit the translucent enclosure from this camera only. No physics edits.
                for geom in renderer.scene.geoms[:renderer.scene.ngeom]:
                    if 0 < geom.rgba[3] < .5:
                        geom.rgba[3] = 0
                image = Image.fromarray(renderer.render())
                draw = ImageDraw.Draw(image)
                def box(x1, y1, x2, y2):
                    return tuple(round(v*scale) for v in (x1, y1, x2, y2))
                draw.rounded_rectangle(box(68, 10, 412, 94), radius=round(20*scale), fill="#152431")
                for i, ((x, y), color) in enumerate(zip(CENTERS, lights), 1):
                    draw.text((round((x-56)*scale), round(y*scale)), str(i), anchor="mm", font=font, fill="white")
                    draw.ellipse(box(x-30, y-30, x+30, y+30), fill=COLORS[color], outline="white", width=2)
                if as_image:
                    return image
                out = io.BytesIO()
                image.save(out, "PNG")
                return out.getvalue()
            yield render
    finally:
        v.offwidth, v.offheight, q.offsamples, q.shadowsize = old
