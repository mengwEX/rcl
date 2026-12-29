"""Run with python3 -m examples.feedback. This policy is for the mock only."""

from rcl import MockRobot


def height(tree):
    hand = next(n for n in tree["nodes"] if n["path"] == "left.hand")
    return hand["state"]["position_m"][2]


def main():
    robot = MockRobot(gain=0.9)
    before = robot.observe()
    target = height(before) + 0.08
    source = ('rcl("humanoid/0.1").left.hand.move(up, 8cm, body, 700ms)'
              '.left.hand.curl(30%, 300ms)')
    first = robot.run("lift", before["snapshot"], source)
    if first.get("error", {}).get("code") != "OUT_OF_TOLERANCE":
        raise RuntimeError(first)
    latest = robot.observe()
    gap_mm = (target - height(latest)) * 1000
    print(f'第一批 {first["status"]}，抬高 {80-gap_mm:.1f} mm，后续闭手已取消。')
    # Stop on unexpected displacement. Never resend the original relative move.
    if not 2 < gap_mm <= 10:
        raise RuntimeError("偏差超出演示允许的补偿范围")
    correction = f'rcl("humanoid/0.1").left.hand.move(up, {gap_mm:.3f}mm, body, 250ms)'
    print("新批次", correction)
    second = robot.run("adjust", latest["snapshot"], correction)
    remaining = (target - height(robot.observe())) * 1000
    print(f'第二批 {second["status"]}，距初始目标还差 {remaining:.1f} mm。')
    if second["status"] != "succeeded" or abs(remaining) > 2:
        raise RuntimeError("停止补偿，重新规划")


if __name__ == "__main__":
    main()
