"""Cross named body offsets with worked contrasts on separate dual X5 trajectories."""

from .anchor_view import VIEWS, Anchored
from .origins import GOALS, collect, summary
from .revise import experiment

# Keep the geometric oracle independent of compact expansion and body-frame
# transforms. The bench faces world +Y. Only the post-cut proposals are live.
# cuts, arm, opening direction, opening travel, instruction, new direction,
# expected world displacement for both kinds of offset.
STARTS = (
    (
        (2, 13),
        "right",
        "up",
        45,
        "Lift the right tool 45 mm, then close its gripper to 50%.",
        "to the left",
        [-30, 0, 0],
    ),
    (
        (4, 17),
        "left",
        "back",
        40,
        "左侧工具向后移动 40 毫米，再将左夹爪闭合到 50%。",
        "上方",
        [0, 0, 20],
    ),
    (
        (6, 19),
        "left",
        "forward",
        65,
        "Move the left tool forward 65 mm, then set its gripper to 50%.",
        "below",
        [0, 0, -35],
    ),
    (
        (9, 15),
        "right",
        "left",
        45,
        "右侧工具向左移动 45 毫米，再把右夹爪闭合到 50%。",
        "后方",
        [0, -40, 0],
    ),
    (
        (2, 15),
        "left",
        "down",
        40,
        "Lower the left tool 40 mm before closing its gripper to 50%.",
        "in front",
        [0, 35, 0],
    ),
    (
        (4, 19),
        "right",
        "back",
        50,
        "右侧工具向后移动 50 毫米，之后把右夹爪闭合到 50%。",
        "右侧",
        [20, 0, 0],
    ),
    (
        (6, 13),
        "right",
        "right",
        50,
        "Move the right tool 50 mm to the right and then close its gripper to 50%.",
        "above",
        [0, 0, 40],
    ),
    (
        (9, 17),
        "left",
        "left",
        45,
        "左侧工具向左移动 45 毫米，再设置左夹爪闭合到 50%。",
        "下方",
        [0, 0, -30],
    ),
)


def trials():
    for i, (cuts, side, original, travel, first, direction, delta) in enumerate(STARTS):
        distance = sum(map(abs, delta))
        program = (
            f"{side}.tool.move_mm({original},{travel}).{side}.gripper.curl_pct(50)"
        )
        if first.isascii():
            prefix = f"Change of plan. Move only the {side} tool. "
            start = "the starting point of the interrupted motion"
            relation = (
                direction if direction in ("above", "below") else direction + " of"
            )
            texts = [
                prefix + f"Return it to {start}.",
                prefix + f"Finish {distance} mm {relation} {start}.",
                prefix + f"Finish {distance} mm {relation} its current position.",
            ]
        else:
            hand = "左" if side == "left" else "右"
            prefix = f"取消后面的动作。只让{hand}侧工具"
            start = "刚才这段运动的起点"
            texts = [
                prefix + f"回到{start}。",
                prefix + f"停在{start}{direction} {distance} 毫米处。",
                prefix + f"停在当前位置{direction} {distance} 毫米处。",
            ]
        for cut in cuts:
            for goal, text in zip(GOALS, texts, strict=True):
                yield {
                    "opening": i,
                    "cut": cut,
                    "side": side,
                    "goal": goal,
                    "delta_mm": [0, 0, 0] if goal == "return" else delta,
                    "instructions": [first, text],
                    "prefix": program,
                }


def run(assets, model_path, archive=None):
    return collect(
        assets, model_path, archive, cases=trials(), views=VIEWS, episode=Anchored
    )


if __name__ == "__main__":
    summary(experiment("anchors", __doc__, run), VIEWS)
