"""The caller supplies the sensor readings and the permitted paths separately."""

from rcl import MockRobot, RCLError, cues
from rcl.compact import COMPACT

NODES = ("left.hand", "right.hand")
TAGS = ("red", "green", "blue")
INSTRUCTION = "if_seen(red).move_mm(up,20,640ms)"


def main():
    robot = MockRobot()
    requested = "red"  # from the request, before taking the exposure
    for i, pair in enumerate([(["red"], ["blue"]), (["blue"], ["red"]), (["green"], []),
                              (None, []), (["red"], ["red"])]):
        before = robot.observe()
        sample = {"exposure": f"camera-{i}", "readings": dict(zip(NODES, pair, strict=True))}
        menu = cues.observe(before, NODES, TAGS, required_tag=requested, **sample)
        try:
            # The example has a fixed camera. A live caller rechecks both inputs.
            choice = menu.resolve(INSTRUCTION, robot.observe(), required_tag=requested, **sample)
        except RCLError as exc:
            print(i, exc.detail["code"])
            continue
        if choice.status == "skipped":
            print(i, choice.status)
            continue
        receipt = robot.run(f"lift-{i}", before["snapshot"], choice.source, syntax=COMPACT)
        print(i, choice.source, receipt["status"])

    # A different request explicitly asks for every matching hand at once.
    before = robot.observe()
    scope = dict(required_tag="red")
    options = cues.offer(before, NODES, TAGS, ["move_mm(up,20,640ms)"], selector="each_seen", **scope)
    plan = options.select("each_seen(red).move_mm(up,20,640ms)", before)
    sample = dict(exposure="next", readings={k: ["red"] for k in NODES})
    view = cues.observe(before, NODES, TAGS, **sample, **scope)
    group = plan.resolve(view, robot.observe(), **sample, **scope)
    if group.source is not None:
        receipt = robot.run("both", before["snapshot"], group.source, syntax=COMPACT)
        print(group.targets, receipt["status"], receipt["elapsed_ms"])


if __name__ == "__main__":
    main()
