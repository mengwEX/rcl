"""Independent headless Isaac RGB probe. Accept only a nonuniform 320×240 RGB frame."""

import traceback


def run():
    import numpy as np
    from isaacsim.core.api import World
    from isaacsim.core.api.objects import VisualCuboid
    from isaacsim.sensors.camera import Camera
    from pxr import UsdLux

    world = World(stage_units_in_meters=1.0)
    light = UsdLux.DomeLight.Define(world.stage, "/World/Sky")
    light.CreateIntensityAttr(1000)
    world.scene.add(VisualCuboid(prim_path="/World/Box", name="probe", size=0.4,
                                 position=np.zeros(3), color=np.array([0.9, 0.1, 0.05])))
    camera = Camera(prim_path="/World/TestCamera", resolution=(320, 240))
    world.reset()
    camera.initialize()
    camera.set_world_pose(position=np.array([0., 0., 1.6]), orientation=np.array([1., 0., 0., 0.]),
                          camera_axes="usd")
    for _ in range(40):
        world.step(render=True)
    pixels = np.asarray(camera.get_rgb())
    if pixels.shape != (240, 320, 3) or not np.isfinite(pixels).all() or not pixels.std(axis=(0, 1)).max() > 0:
        raise RuntimeError(f"No nonuniform RGB image received, got {pixels.shape}")
    print("RCL_ISAAC_RGB_OK", pixels.shape, flush=True)


if __name__ == "__main__":
    from isaacsim import SimulationApp
    app = SimulationApp({"headless": True, "width": 320, "height": 240, "multi_gpu": False, "hide_ui": True})
    try:
        run()
    except Exception:
        traceback.print_exc()
        raise
    finally:
        app.close(wait_for_replicator=False, skip_cleanup=True)
