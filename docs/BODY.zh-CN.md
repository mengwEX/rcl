# Body RCL · body/draft

[English](BODY.md) · [其他规格](../SPEC.zh-CN.md)

这套实验语法允许 RUA 在一个定时姿态中同时指定关节角、部位位移和手指闭合度。独立的 MuJoCo 站立仿真适配器支持 H1、H1Hand 和 G1。程序绑定到一次身体实测快照。控制器运行物理闭环，调用者自行决定尝试什么动作以及何时再次观察。

## 运行一个姿态

完整克隆仓库后，先运行一次 `bash scripts/setup-sim.sh`。每条命令都会启动新的仿真，含两秒站立稳定时间。

```bash
.venv/bin/python -m rcl.sim.body --robot h1hand tree
.venv/bin/python -m rcl.sim.body --robot h1hand check examples/sim/paired.body
.venv/bin/python -m rcl.sim.body --robot h1hand run examples/sim/paired.body
.venv/bin/python -m rcl.sim.body --robot g1 run examples/sim/flex.body
```

[第一个例子](../examples/sim/paired.body)同时下达三个目标。抬手需要手臂关节，中指仍可单独控制。

```body
pose(1000, shift_mm(left.hand, up, 40), curl_pct(left.hand.middle, 45), by_deg(right.elbow.pitch, 10))
```

[第二个例子](../examples/sim/flex.body)通过膝关节带动小腿。G1 双膝屈曲时俯仰角都增加，左右食指屈曲时对应关节角的变化方向相反。

```body
l = angle_deg(left.knee.pitch)
r = angle_deg(right.knee.pitch)
for _ in range(2):
    pose(800, flex_deg(left.knee.pitch, 5), flex_deg(right.knee.pitch, 5))
    require_deg(left.knee.pitch, l + 5, 2)
    require_contact(right.foot)
    hold(300)
    pose(800, to_deg(left.knee.pitch, l), to_deg(right.knee.pitch, r))
```

## 程序语义

| 写法 | 含义 |
| --- | --- |
| `x = angle_deg(joint)` | 在所有动作组之前保存程序开始时的实测角度，变量只读。 |
| `pose(ms, target, ...)` | 所有目标从同一组起始快照同时开始，共用一个时长。 |
| `to_deg(joint, a)` / `by_deg(joint, d)` | 设置设备绝对角度，或从本组实测起点增减指定角度。 |
| `flex_deg(joint, d)` | 增加 `flexion_sign * d` 度。正值屈曲，负值伸展，仅在方向已标定时可用。 |
| `shift_mm(site, direction, distance)` | 在部位声明的坐标系中沿可用方向移动，距离为正数，单位毫米。 |
| `curl_pct(finger, percent)` | 设定标定行程的绝对闭合百分比，允许联动多个关节。 |
| `hold(ms)` | 控制器维持已有设定，物理时间继续推进。 |
| `require_deg(joint, a, tolerance)` / `require_contact(foot)` | 在当前边界检查实测角度或足部接触。失败时取消后续动作。 |
| `require_gap_mm(sensor, lo, hi)` | 要求当前实测表面间距落在闭区间内。仅已公布间距传感器可用。 |
| `for _ in range(n):` | 缩进块重复 1–8 次，最多嵌套两层。 |

路径和方向直接写名称。数值表达式支持字面量、正负号和加减运算。保存的角度只可用于角度表达式。时长和循环次数须为整数字面量。解析器只读取有限的 Python 记法，不执行 Python 代码，不支持任意属性访问、递归和无限循环。单个程序最多 8,192 个 ASCII 字符、1,024 个语法节点、64 层深度、展开后 32 组（含检查），每组至多 32 个目标，总时长不超过 10 秒及会话剩余时间。站立仿真以 20 毫秒为一拍，最短 100 毫秒。部位还可声明更严格的限制。

H1Hand 在 `gaps_mm` 中提供 `right.hand.thumb_index` 和 `left.hand.thumb_index`。测量值是拇指与食指末节碰撞几何体的最小有符号距离，负值表示重叠。回执的 `measurements` 包含每组结束时的间距及从起点开始每 20 毫秒采样得到的 `gap_ranges_mm`。间距无法证明夹持力或抓取成功。位移回执同时保留 `requested_direction` 和解析后的 `direction`。资源冲突时 `conflicts` 列明资源和占用者，时长不合规时 `next_grid_ms` 只给出下一个网格值，仍需检查其他限制。

可选的 `gap_slopes_mm_per_deg` 说明在当前姿态附近，设备关节角增加一度时，间距预计变化多少毫米。适配器将两个最近点的平移雅可比之差投影到间距方向，仅列可写关节中绝对值至少 0.001 的项。接触附近省略估计。该局部几何量随姿态和最近点变化，不包含负载或肌腱动力学。

## 适配机器人

1. 参考 [Body.observe](../rcl/sim/body.py) 提供快照，包含语法、机型、控制周期、时长限制、剩余时间、接触和连杆位姿。`links_world` 的世界坐标以毫米计，单位四元数按 XYZW 排列。每个关节声明原生标识、父子连杆、局部转轴、实测角度和角速度、允许范围、平均运动速率、容差、写权限及原因。逐机型验证后再声明屈曲符号。不同机械手的指节编号可能不同。
2. 为部位关联测量值和可用操作。每项操作声明行程、时间、适用的坐标系与方向映射、容差和独占资源 `locks`。手掌位移采用动作组开始时的水平身体坐标系，指腹采用动作组开始时的手部坐标系。H1Hand 的 `toward_palm` 指向手部局部负 Z。手掌可同时暴露世界坐标 `world_mm` 和相对身体的 `state.position_m`。小腿暴露连杆及膝关节，位置随运动链变化。
3. 用 [compile_body 和 preview_angles](../rcl/body.py) 做静态校验。检查快照和共享执行器，资源冲突时整段拒绝。预检只传播理想角度。可达性、支撑、接触和跟踪仍需现场判断。
4. 各组开始时用 `resolve_angles` 根据实测值复核。首拍前完成本组全部目标的规划。统一时钟，监测支撑，失败即中断。插值、逆运动学、执行器限幅和本地保护由设备负责。平均速率按请求角度变化除以时长计算，瞬时速度可能不同。
5. 回执带请求 ID、前后快照、状态、耗时、程序行号和测量值。关节报告起始角、实际角和变化量。部位报告保留米或闭合比例并声明单位。任务是否完成需对照原始目标单独判断。在同一个单写者会话内，对相同请求 ID 和内容返回缓存回执，拒绝用同一 ID 提交不同内容。中断或结果未知时先核对已发生的动作。

持续会话使用上下文管理器 `Body(robot, seed)`。只读观测用 `observe()`，可选预检用 `check(snapshot, source)`，每次 `run(request_id, snapshot, source)` 都重新校验。拒绝时物理时间不推进。受理后即使现场检查失败也会更新快照，保留已经执行的部分，调用者可读取新状态再决定下一步。

**适用范围。** 仿真要求双足支撑。H1 和 H1Hand 的双腿由平衡控制器接管。G1 允许在物理限位和 ±12° 的交集内控制髋、膝、踝俯仰。联动关节仍可读。世界姿态可观测，通用六轴位姿求解、碰撞规划和真机安全认证均不在此实验规格内。原有简写和核心协议独立保留。
