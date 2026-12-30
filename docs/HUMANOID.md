# Humanoid · 人形规格 0.1

当前仿真使用 [通用规范 0.2](../SPEC.zh-CN.md) 和[机型适配指南](ADAPTER.zh-CN.md)。以下保留 0.1 参考机型与部位定义。

**模型看到的是一台机器可用的身体部位和动作。** 厂商把自己的连杆、末端、手势控制器和步态控制器映射到这些部位。这里规定字段的含义、每个控制点的位置和动作成功的判据。文本语法和调度见 [RCL 规范](LEGACY.zh-CN.md)。

## 1. 身体能力树

`observe()` 必须返回同一次观测的 `profile`、`robot`、`snapshot` 和 `nodes`。其中 `robot` 标识会话所绑定的设备，`snapshot` 由宿主生成。树使用扁平路径编码，节点顺序没有语义。下面是虚拟机 `dex` 的一部分。

```text
body                       body     support=both
├─ head                    head     rotate(y,z)
├─ torso                   torso    rotate(z)
├─ left                    side
│  ├─ left.arm             arm
│  ├─ left.hand            hand     move, rotate, curl
│  │  ├─ left.hand.thumb   finger   move, curl
│  │  ├─ left.hand.index   finger   move, curl
│  │  ├─ left.hand.middle  finger   move, curl
│  │  ├─ left.hand.ring    finger   move, curl
│  │  └─ left.hand.little  finger   move, curl
│  ├─ left.thigh           thigh
│  ├─ left.shin            shin     move [disabled: SUPPORT_LOCKED]
│  └─ left.foot            foot     step
└─ right                   side     …与左侧同构，能力可以不同
```

`body` 是唯一根。其余路径以最后一个点分段为父子边，没有点的节点均属于根。每个节点路径必须唯一且父节点存在。该树表达可寻址部位的包含关系。手和手臂可为同级，实际连杆拓扑由厂商管理。

下表中的 `s` 取 `left` 或 `right`，以机器人自身为准。除根外均按实际存在的部位发布。标准规格允许的动作列于最后一栏，实际可用动作取其子集。第一版不开放自定义动作名。

| 路径 | role | 控制点或语义 | 可声明动作 |
| --- | --- | --- | --- |
| `body` | body | 骨盆中心与支撑状态 | 只读 |
| `head` | head | 头部朝向，正前方为面部法向 | rotate |
| `torso` | torso | 上躯干朝向，正前方为胸部法向 | rotate |
| `s` | side | 左右分区 | 只读 |
| `s.arm` | arm | 上肢分区 | 只读 |
| `s.hand` | hand | 掌心参考点及掌部坐标系，含夹爪等效点 | move、rotate、curl |
| `s.hand.thumb/index/middle/ring/little` | finger | 各自末节指腹中心 | move、curl |
| `s.thigh` | thigh | 大腿 | 只读 |
| `s.shin` | shin | 小腿远端的踝中心 | move |
| `s.foot` | foot | 迈步前后的踝中心与接触状态 | step |

手指名分别为拇指、食指、中指、无名指、小指，每根手指一个节点。例如 `left.hand.index`。不使用厂商的手指编号。两个受耦合驱动的手指只有在单独请求能实现对应语义时才能分别声明动作。

### 节点示例

```json
{
  "path": "left.hand.index",
  "role": "finger",
  "state": {"position_m": [0.09, -0.02, 0], "fraction": 0},
  "actions": {
    "move": {
      "enabled": true, "locks": ["left.hand.index"],
      "min_ms": 150, "max_ms": 3000,
      "frame": "hand", "directions": ["forward", "back", "left", "right", "up", "down"],
      "max_m": 0.015, "tolerance_m": 0.0005
    },
    "curl": {
      "enabled": true, "locks": ["left.hand.index"],
      "min_ms": 150, "max_ms": 3000,
      "min_fraction": 0, "max_fraction": 1, "tolerance_fraction": 0.02
    }
  }
}
```

- **找不到节点** 表示该路径不可寻址，返回 `NO_TARGET`。**节点缺少动作** 表示该动作未实现，返回 `UNSUPPORTED`。**动作存在且 enabled 为 false** 表示暂时不可用，返回 `DISABLED`，必须给出 `reason`。宿主不可自行解除禁用。
- `state` 只包含本次可报告的状态。缺失值不能解释为 0。每项启用的位移能力必须提供 `position_m`，旋转提供 `orientation_xyzw`，迈步还需 `contact` 和根节点的 `support`。闭合度 `fraction` 为绝对标量，未处于可表示的手势时可为 `null`。
- 每个动作必须声明时长上下界、独占锁和验收容差。上下界均含端点且下界不得超过上界。锁至少覆盖目标路径。若驱动共享资源，必须扩大锁范围。例如一组共用传动的手指锁定整个 `left.hand`。
- 动作上限是单次请求的静态上界，不能代表当前位置的剩余工作空间。每组仍需重新检查可达性。厂商可以收紧动作范围或省略能力，禁止变更同名动作的含义。

机器可读的结构见 [Tree Schema](../schemas/tree.schema.json)。节点唯一性、父子关系、控制点和资源覆盖由适配器的一致性测试检查。

## 2. 坐标与标定

`body` 采用右手系。原点在左右髋中心的中点，+Z 与重力反向，+X 为骨盆朝向在水平面上的投影，+Y 指向机器人左侧。实体没有对应解剖点时，厂商必须给出固定的等效标定点。身体轴向和 SI 单位约定参考 [ROS REP 103](https://github.com/ros-infrastructure/rep/blob/master/rep-0103.rst)。

| 方向 | forward | back | left | right | up | down |
| --- | --- | --- | --- | --- | --- | --- |
| 单位向量 | +X | −X | +Y | −Y | +Z | −Z |

`hand` 由目标路径选定同侧的手。张开标定姿态下，以腕中心和中指根部的中点作为掌心参考点，+X 从腕朝中指根部，+Z 从掌心朝手背，+Y 由 Z × X 得到。标定后该系固连掌部，手指弯曲不会改变参考点。夹爪采用两指根部中点，+X 沿接近方向，+Z 为厂商标定的手背方向。左右手都使用右手系。

- 树中位置以米表示。指腹中心相对于同侧手系，其他点相对于身体系。姿态为部位局部系到身体系的单位四元数，顺序 `[x,y,z,w]`。头部和躯干局部 +Z 指向解剖上方。
- 每个执行组开始时冻结引用的坐标系。同一动作的起点和终点都变换到这份冻结坐标系再做差。若机器人本体发生运动，必须补偿坐标系变化。无法可靠计算时拒绝或报告反馈丢失。
- 位置和角度请求规定终点效果。路径、关节冗余解、其他未指定自由度由本地规划器处理。需要维持工具姿态、接触力或避让特定场景物体的任务，不能只靠这些终点动作声明成功。

## 3. 元动作字典

### `move(direction, distance, frame, duration)`

沿指定方向相对平移控制点。手掌和小腿仅接受 `body`，手指仅接受 `hand`。能力声明 `directions`、`frame`、`max_m` 和 `tolerance_m`。

```rcl
rcl("humanoid/0.1").left.hand.index.move(down, 5mm, hand, 250ms)
```

这表示左食指指腹中心向掌心侧平移 5 mm。不能用“食指弯曲 5 度”代替。没有可验证指尖位移的机型可以只提供 `curl`。

```rcl
rcl("humanoid/0.1").left.shin.move(forward, 2cm, body, 500ms)
```

小腿控制点是踝中心。必须锁定 `body`，确认该侧没有承重、另一侧支撑有效且本地控制器允许。双支撑、未知支撑或该侧承重时禁用。脚本不能通过写入 `support` 来抬起支撑腿。

### `rotate(axis, angle, body, duration)`

绕穿过目标参考点、平行于冻结身体系指定轴的轴线，相对旋转指定角度。右手定则为正。正 Z 在水平面内把正前方转向左侧，正 Y 把正前方转向下方。能力声明 `axes`、`frame`、`max_rad` 和 `tolerance_rad`。躯干旋转必须锁定 `body`。

```rcl
rcl("humanoid/0.1").head.rotate(z, -20deg, body, 600ms)
```

### `curl(fraction, duration)`

将手或一根手指设为**绝对闭合度**。0% 为标定张开，100% 为该机构定义的完整闭合。沿标定曲线单调插值。夹爪使用 `(最大开口 − 实测开口) / (最大开口 − 最小开口)`。多指整手操作应使用已声明的协同闭合曲线。无法给出一致闭合度时不发布整手能力。

```rcl
rcl("humanoid/0.1").right.hand.curl(40%, 400ms).right.hand.curl(40%, 400ms)
```

最终目标仍为 40%。能力声明 `min_fraction`、`max_fraction` 和 `tolerance_fraction`。闭合度达标只说明手形，不能证明抓稳物体。遇到阻挡时由本地接触策略处置，不能自动加力。

### `step(direction, distance, body, duration)`

请求指定脚完成一次换重、摆动和落地，两端均为双支撑，踝中心相对起点达到指定水平位移。方向限 `forward`、`back` 和同侧横移，锁定 `body`。能力字段与 `move` 相同。动作由本地步态控制器完整接管。若无法验证接触、支撑转换或稳定落地，应禁用或失败。

```rcl
rcl("humanoid/0.1").left.foot.step(forward, 8cm, body, 1200ms)
```

## 4. 验收规则

每个动作都用观测结果验收。报告中的 `unit` 是误差与容差的单位。向量按 XYZ 顺序，四元数按 XYZW 顺序。

| 动作 | goal 与 actual | error | unit |
| --- | --- | --- | --- |
| move、step | 目标位移向量、实测位移向量 | 两向量之差的欧氏范数 | `m` |
| rotate | 目标增量四元数、实测增量四元数 | `2 × acos(min(1, abs(dot(goal, actual))))` | `rad` |
| curl | 目标闭合度、实测闭合度 | 两标量差的绝对值 | `fraction` |

旋转增量采用左乘，`q_end = q_delta × q_start`。旋转误差公式要求四元数先归一化，正负号相反的四元数表示同一朝向。成功要求 `error ≤ tolerance`，且该动作其他完成条件全部满足。例子中 `tolerance_fraction = 0.02` 表示两个百分点。

## 5. 适配器如何落地

| 请求 | 五指机型 `dex` | 夹爪机型 `grip` |
| --- | --- | --- |
| 左手上移 8 cm | 在 15 cm 单次上限内 | 在 10 cm 单次上限内 |
| 左手上移 12 cm | 可通过预检 | `LIMIT` |
| 左手闭合 40% | 标定手势 | 标定夹爪开口 |
| 左食指下移 5 mm | 独立指尖控制 | `NO_TARGET` |
| 双支撑时左小腿向前移 | `DISABLED` | `DISABLED` |

参考实现的 [能力声明](../rcl/humanoid.py) 和 [模拟执行](../rcl/mock.py) 使用虚构参数。模拟时身体系固定，迈步只更新踝中心坐标。指尖平移后闭合度记为未知，闭合动作通过简单的示例曲线更新指尖。两种机型都没有动力学模型。CLI 的 `--support` 只设置初始测试状态。

## 真机适配边界

适配器需要独立实现授权、设备占用、控制点标定、工作空间与轨迹检查、限位、碰撞和接触监测、支撑和平衡控制、超时、失联与故障处置。动作下发前和执行中都要按设备及现场条件检查。控制器应提供独立于模型和脚本的停止手段，具体行为由设备风险评估决定。脚本无法解除保护、提高限值或复位故障。

本草案不提供安全认证或真机配置。参考 [OSHA 工业机器人系统风险评估资料](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4) 了解机器人集成风险。具体人形设备还须按使用场景和适用标准单独验证。语言测试通过只证明交互语义符合本草案。
