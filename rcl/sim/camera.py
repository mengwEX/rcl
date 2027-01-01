"""One synchronous RGB observation of the simulation. No changes to physics or clocks."""

from io import BytesIO


def capture(robot):
    import mujoco
    from PIL import Image

    model = robot.u.model
    view = mujoco.MjvCamera()
    mujoco.mjv_defaultCamera(view)
    view.lookat[:] = [0.1, 0, 0.92]
    view.elevation, view.azimuth, view.distance = -8, 215, 2.72
    if robot.task == "step":
        view.lookat[:] = [.06, 0., .65]
        view.elevation, view.azimuth, view.distance = -10, 221, 2.18
    elif robot.task == "push":
        view.lookat[:] = [0.56, 0, 1.03]
        view.elevation, view.azimuth, view.distance = -33, 231, 2.32
    elif robot.task == "reach":
        view.lookat[:] = [0.5, 0, 1.0]
        view.elevation, view.azimuth, view.distance = -22, 220, 3.5
        # Preserve the reset camera used by the paired studies. A whole-body
        # reach can travel metres, so frame the measured pelvis and working
        # hand on subsequent observations. No information from the evaluator.
        scene = robot.scene()
        if scene["tick"]:
            origin = scene["body_origin_m"]
            hand = scene["sites"]["left.hand"]["position_m"]
            view.lookat[:2] = [(a+b)/2 for a, b in zip(origin[:2], hand[:2])]
    settings = model.vis.global_
    quality = model.vis.quality
    original = settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize
    try:
        settings.offwidth = settings.offheight = 480
        quality.offsamples, quality.shadowsize = 2, 1024
        # Context creation, use and teardown stay on the same MCP worker thread.
        with mujoco.Renderer(model, width=480, height=480) as renderer:
            renderer.update_scene(robot.u.data, camera=view)
            data = BytesIO()
            Image.fromarray(renderer.render()).save(data, format="PNG")
            return data.getvalue()
    finally:
        settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize = original
