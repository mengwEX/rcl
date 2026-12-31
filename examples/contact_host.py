"""Expose a local navigation, switch, Fetch or two-cube episode through RCL tools."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor

from integrations.rua.contact.evidence import ROOT
from integrations.rua.report import read
from rcl.adapter import Adapter
from rcl.mcp_server import ACCESS, server_for


def maze(robot, seed, *, access="control"):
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
        server_for(host, access=access, name="RCL Maze", camera=image, instructions=(
            "Observe, inspect the compact catalog, then check and run on the same snapshot. "
            "Read rcl://camera/{snapshot} for colored labels. body.go(id) moves toward one marker. "
            "Inspect the measured base before choosing the next destination.")).run(transport="stdio")


def junction(robot, seed, variant, *, heading=False, cue=False, access="control"):
    from integrations.rua.navigation.camera import overhead
    if cue:
        from integrations.rua.navigation.cue import lights
    else:
        from integrations.rua.navigation.junction import lights
    from integrations.rua.navigation.junction_sim import Recorder, Signs
    from integrations.rua.navigation.junction_trials import device
    from integrations.rua.rsi import read_json
    from rcl.sim.backend import maze_environment

    settings = "heading-calibration.json" if heading else "junction-calibration.json"
    params = read_json(ROOT/settings)["settings"][robot]
    if heading and not params["accept"]:
        raise ValueError("No accepted heading calibration for this robot")
    with maze_environment(robot) as env:
        record = Recorder(env, seed)

        def frame(points, palette, **opts):
            # Create and close the GL context on the calling thread. Cache each tick in Signs.
            with overhead(record.u) as camera:
                return camera(points, palette, **opts)

        sensor = Signs(frame, lambda tick: lights(seed, variant, tick))
        host = Adapter(device(record, robot, seed, params, "visit", sensor))
        server_for(host, access=access, name="RCL Junction", camera=lambda: sensor.png, instructions=(
            "Observe before each body.go(id). Tags in scene.objects come from the current camera. "
            "Use rcl_check, rcl_run and a new rcl_observe for every leg. A visit plan runs on the client."
        )).run(transport="stdio")


def switch(robot, seed, variant, *, history=False, early=False, access="control"):
    from integrations.rua.switch import echo, panel, signals
    from integrations.rua.switch.camera import camera
    from integrations.rua.switch.device import Station
    from integrations.rua.switch.study import settings
    from rcl.sim.backend import door_environment

    task = echo if history else panel
    if variant not in task.CHOICES:
        raise ValueError("Unexpected panel continuation")
    with door_environment(robot) as env:
        config = settings(ROOT)[robot]
        station = Station(env, robot, seed, config["pose"], lead=config["lead"], monitored=True,
                          series=True, clock=True, approach_ms=signals.EARLIER if early else signals.APPROACH)
        host = Adapter(station)

        def image():
            with camera(env.unwrapped) as render:
                return render(task.lights(seed, variant, station.ticks, "live"))
        server_for(host, access=access, name="RCL Spring Lever", camera=image, instructions=(
            "Read rcl://camera/{snapshot} for the current two lights. Inspect the switch and clock. "
            "Use rcl_check and rcl_run on the same snapshot. Press and release with left.hand.press_ms. "
            "Read fresh measurements before proceeding. Stop after any failed motion.")).run(transport="stdio")


def fetch(task, seed, menu=False, *, access="control"):
    from integrations.rua.contact.fetch import Driver, Recorder, environment, image
    from integrations.rua.contact.fetch_calibration import choose
    from integrations.rua.contact.fetch_improve import settings
    fit = choose(list(read(ROOT/"fetch-calibration.jsonl.gz")))
    cal = settings(task, "menu" if menu else "contact", fit, [])
    # Gymnasium caches its offscreen OpenGL context. Create, use and close it on one thread.
    with ThreadPoolExecutor(max_workers=1) as render:
        env = environment(task)
        try:
            log = Recorder(env, seed)
            host = Adapter(Driver(log.start, log.step, **cal))

            def camera():
                return render.submit(image, env).result()
            server_for(host, access=access, name="RCL Fetch", camera=camera, instructions=(
                "Observe, inspect the compact catalog, check and run on the same snapshot. "
                "Read rcl://camera/{snapshot} for RGB. Act only through listed capabilities. "
                "Verify the observed object position and gripper state after every batch.")).run(transport="stdio")
        finally:
            render.submit(env.close).result()


def tabletop(task, seed, menu=False, references=False, pickup_column=False, *, access="control"):
    from integrations.rua.tabletop import registration
    from integrations.rua.tabletop.camera import camera
    from integrations.rua.tabletop.transfers import profile as transfer_profile
    from integrations.rua.tabletop.trials import profile
    from integrations.rua.tabletop.world import Driver, Recorder, World

    world = World()
    log = Recorder(world, task, seed)
    with ThreadPoolExecutor(max_workers=1) as render:
        session = camera(world)
        capture = render.submit(session.__enter__).result()
        try:
            initial = render.submit(registration.observe, capture, True).result() if references else None
            settings = transfer_profile("column") if pickup_column else profile(["menu"] if menu else [])
            host = Adapter(Driver(log.start, log.step, registration=initial, **settings))
            def image():
                return render.submit(capture).result()
            server_for(host, access=access, name="RCL Tabletop", camera=image, instructions=(
                "Read rcl://camera/{snapshot} for cube and pad colors. Observe each load before release. "
                "Check and run ordinary compact batches on the same snapshot.")).run(transport="stdio")
        finally:
            render.submit(session.__exit__, None, None, None).result()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=("maze", "junction", "cue", "switch", "echo", "fetch-pick", "fetch-push", "fetch-slide",
                                    "table-match", "table-stack", "table-swap", "table-shared"))
    p.add_argument("--access", choices=ACCESS, default="control", help="Limit the registered MCP tools")
    p.add_argument("--menu", action="store_true", help="Enable quoted IDs and available handling sequences")
    p.add_argument("--references", action="store_true", help="Register initial color samples and target anchors")
    p.add_argument("--pickup-column", action="store_true", help="Check objects above each tabletop pickup")
    p.add_argument("--robot", choices=("h1", "h1hand"), default="h1hand")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--variant", type=int, choices=(0, 1, 2, 3), help="Choose a junction or switch light change")
    p.add_argument("--heading", action="store_true", help="Enable junction heading calibration")
    p.add_argument("--early-press", action="store_true", help="Advance the switch controller by 300 ms")
    args = p.parse_args()
    if args.references and not (args.menu and args.task.startswith("table-")):
        p.error("--references requires the tabletop menu")
    if args.pickup_column and not (args.menu and args.task.startswith("table-")):
        p.error("--pickup-column requires the tabletop menu")
    if not 0 <= args.seed < 2**32:
        p.error("Seed must be in 0..4294967295")
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.variant is not None and args.task not in ("junction", "cue", "switch", "echo"):
        p.error("--variant requires a changing junction or switch")
    if args.variant == 3 and args.task != "echo":
        p.error("Only echo has four alternatives")
    if args.heading and args.task != "junction":
        p.error("--heading requires a changing junction")
    if args.early_press and args.task != "switch":
        p.error("--early-press requires switch")
    if args.task in ("maze", "junction", "cue", "switch", "echo"):
        if args.menu:
            p.error("--menu requires a Fetch or tabletop task")
        if args.task in ("switch", "echo"):
            if args.task == "switch" and args.variant == 2:
                p.error("Switch variants are 0 and 1")
            switch(args.robot, args.seed, args.variant or 0, history=args.task == "echo", early=args.early_press,
                   access=args.access)
        elif args.task in ("junction", "cue"):
            junction(args.robot, args.seed, 1 if args.variant is None else args.variant,
                     heading=args.heading or args.task == "cue", cue=args.task == "cue", access=args.access)
        else:
            maze(args.robot, args.seed, access=args.access)
    elif args.task.startswith("table-"):
        tabletop(args.task.split("-")[1], args.seed, args.menu, args.references, args.pickup_column,
                 access=args.access)
    else:
        fetch(args.task.split("-")[1], args.seed, args.menu, access=args.access)
