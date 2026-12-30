"""Expose exactly one local Maze or Fetch episode through the standard RCL tools."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor

from integrations.rua.contact.evidence import ROOT
from integrations.rua.report import read
from rcl.adapter import Adapter
from rcl.mcp_server import server_for


def maze(robot, seed):
    from integrations.rua.navigation.calibration import select
    from integrations.rua.navigation.camera import overhead
    from integrations.rua.navigation.maze import Driver, Recorder
    from integrations.rua.navigation.trials import registration
    from rcl.sim.backend import maze_environment

    cal = select(list(read(ROOT/"maze-calibration.jsonl.gz")))["profiles"][robot]["params"]
    labels, palette, _ = registration(seed)
    with maze_environment(robot) as env:
        log = Recorder(env, robot, seed)
        driver = Driver(env.unwrapped, robot, labels, log.apply, cal)
        host = Adapter(driver)

        def image():
            with overhead(env.unwrapped) as camera:
                return camera(driver.points, palette)
        server_for(host, name="RCL Maze", camera=image, instructions=(
            "Observe, inspect the compact catalog, then check and run on the same snapshot. "
            "Read rcl://camera/{snapshot} for colored labels. body.go(id) moves toward one marker. "
            "Inspect the measured base before choosing the next destination.")).run(transport="stdio")


def fetch(task, seed):
    from integrations.rua.contact.fetch import Driver, Recorder, environment, image
    from integrations.rua.contact.fetch_calibration import choose
    cal = choose(list(read(ROOT/"fetch-calibration.jsonl.gz")))["profiles"][task]
    # Gymnasium caches its offscreen OpenGL context. Create, use and close it on one thread.
    with ThreadPoolExecutor(max_workers=1) as render:
        env = environment(task)
        try:
            log = Recorder(env, seed)
            host = Adapter(Driver(log.start, log.step, **cal))

            def camera():
                return render.submit(image, env).result()
            server_for(host, name="RCL Fetch", camera=camera, instructions=(
                "Observe, inspect the compact catalog, check and run on the same snapshot. "
                "Read rcl://camera/{snapshot} for RGB. Act only through listed capabilities. "
                "Verify the observed object position and gripper state after every batch.")).run(transport="stdio")
        finally:
            render.submit(env.close).result()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("maze", "fetch-pick", "fetch-push", "fetch-slide"))
    p.add_argument("--robot", choices=("h1", "h1hand"), default="h1hand")
    p.add_argument("--seed", type=int, required=True)
    args = p.parse_args()
    if not 0 <= args.seed < 2**32:
        p.error("Seed must be in 0..4294967295")
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.task == "maze":
        maze(args.robot, args.seed)
    else:
        fetch(args.task.split("-")[1], args.seed)
