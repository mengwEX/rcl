# 为不同机器人实现 RCL 动作

[English](ADAPTER.md) · **简体中文** · [通用规范](../SPEC.zh-CN.md) · [可运行驱动示例](../examples/arm.py)

接入时先回答两个问题。这台设备能移动哪些控制点？动作执行后用什么数据验收？只声明能够测量的能力。几何参数、控制增益和高频反馈环都留在本地控制器。

接触操作、夹爪开口反馈和移动底盘的适配步骤见[接触与移动](CONTACT.zh-CN.md)。

## 1. 选择形态规格

### humanoid/0.2

根节点为 `body`，参考原点在骨盆，朝向在水平面上的投影为 +X。左右以机器人自身为准。下表的 `s` 代表 `left` 或 `right`。子节点存在时必须提供相应的父节点。手、手臂和脚可以分别寻址，耦合约束通过锁表达。

| RCL 路径 | 控制点与动作 | 对应的本机实现与验收 |
| --- | --- | --- |
| `body.stand` | 稳定在双脚支撑姿态 | 调用平衡控制器，持续测量头高、躯干竖直投影和双脚接触。末段连续满足稳定窗口才通过。 |
| `head.rotate` | 绕头部参考中心旋转头部坐标系 | 有颈部机构时调用颈部控制器，使用相对姿态验收。省略无法独立控制的轴。 |
| `s.hand.move` | 平移标定掌心或等效末端 | 将冻结坐标系下的位移转换成目标，求解关节运动。用正运动学或外部定位测量实际位移。 |
| `s.hand.reach` 和 `s.hand.path` | 到达一个世界坐标，或按时间经过多个点 | 使用逆运动学、笛卡尔伺服或全身学习策略。耦合步态和平衡时独占 `body`。用世界坐标验收。 |
| `s.hand.curl` | 整手绝对闭合度 | 标定夹爪开口或整手协同曲线。只有单指闭合标定时省略整手能力。 |
| `s.hand.index.curl` | 独立控制食指闭合度 | 把比例映射到对应肌腱或关节，再用同一标定曲线逆向换算实测值。中指、无名指、小指与拇指各有独立路径。 |
| `s.hand.index.move` | 在手局部系中移动食指指腹 | 必须有指腹位置反馈。单独一个关节角度不足以验收指尖位移。 |
| `s.shin.move` | 移动非承重腿的踝中心 | 检查对侧支撑和本地腿控许可，独占 `body`。 |
| `s.foot.step` | 换重、摆腿、恢复双脚支撑 | 由步态控制器接管并独占 `body`。验证两端支撑、接触切换、踝中心位移和稳定落脚。 |

建议使用实际标定的掌心点。末端结构不同时公布等效控制点。标定张开时，手的 +X 从腕朝中指根部，+Z 指向手背，+Y 补全右手系。`scene.sites` 指明实际观测点。接触面与控制点之间的偏移需要另行标定。

**当前人形仿真实现**根据任务开放不同能力。

| 机型与任务 | 声明能力 | 本机控制和测量 |
| --- | --- | --- |
| H1，Stand | `stand`、双手 `move` | [位置控制](../rcl/sim/backend.py)，踝部质心反馈，双臂使用阻尼雅可比控制和重力补偿。读取两个 MuJoCo 手部控制点。 |
| H1Hand，Stand | 在 H1 基础上增加双手食指、中指、无名指、小指的 `curl`，可选食指 `move` | 弯曲时测量近端伺服和联动肌腱的平均归一化长度。测食指指腹时跟踪碰撞网格的固定顶点。 |
| G1，Stand | `stand`、双手 `move`、双手食指和中指的 `curl` | [力矩控制](../rcl/sim/g1.py)，关节反馈、重力项和支撑力矩估计。每根手指测两个关节，左右手的闭合方向符号相反。 |
| H1 或 H1Hand，Reach 和 Push | 左手 `move`、`reach` 和 `path` | [单手策略权重](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab/data/reach_one_hand)。全身控制器独占 `body`，右手仍可观测。 |

G1 参考 [Dex3-1 手部电机顺序](https://github.com/unitreerobotics/unitree_mujoco/blob/main/unitree_robots/g1/g1_joint_index_dds.md)和[测评环境中的关节定义](https://github.com/carlosferrazza/humanoid-bench/blob/cb1189039151c8aadaaa987b442da54383c87fab/humanoid_bench/assets/robots/g1_torque.xml)，仿真将 three/four 映射到食指，five/six 映射到中指。G1 的 `curl` 最短 2,000 ms。H1Hand 可以更快，同一条 2,000 ms 的手势指令可在两者上执行。

[G1 迈步驱动](../rcl/sim/walking.py)演示了落脚控制。头部旋转和小腿单独控制仍只在 [0.1 MockRobot](HUMANOID.md) 中演示。测评环境中的头部只读。

实现[带落脚证据的迈步](../SPEC.zh-CN.md#带落脚证据的迈步)时，先绑定两个固定踝部测点及左右脚底与地面的接触对。在第一条控制命令发出前记录双脚，并用此时骨盆朝向的水平投影确定身体系的偏航角。每个控制周期积分结束后采集双踝位置和接触状态。支撑脚在世界系中保持原位。将参考值交给本地控制器，返回实测轨迹。最小抬脚高度、支撑脚最大漂移、摆腿时长和落地双脚支撑时长要针对设备分别标定。无法确认支撑时禁用迈步。

先按整段程序检查站距、可达性、时间和资源冲突。每步执行前，再按实测姿态重做几何检查。迈步独占全身直至落地。指令变更时，完成已接收的动作组，丢弃旧计划的剩余部分。待新观测确认站稳，才能再次迈步。[示例](../examples/walk.py)演示了预检、中断和收回。

实现[食指平移](SIMULATION.zh-CN.md#食指指腹平移)时，说明末节测点、局部轴、行程、误差和整手锁，提供手掌姿态和 `scene.sites` 中的测点供客户端核算。逐根手指标定，必要时声明距离下限。每组动作开始时复查支撑状态、姿态和关节限位。[H1Hand 适配器](../rcl/sim/fingertip.py) 控制掌指关节，同时稳定手掌。只能测量弯曲程度的设备应省略该指的 `move`。

如需提供[手指方向名](COMPACT.zh-CN.md#相对手指的方向)，在动作组开始时，测量哪个可用轴朝掌心、朝手背或远离中指。只声明确实重合的方向。两手独立标定。例如传感器旋转四分之一圈后，掌心方向可能对应 `forward`。客户端无法从路径推断该信息。逐个比较名称和原始轴对应的程序，并验证映射变化后旧快照失效。若某根手指没有明确的向外方向，省略横向名称。

实现[核验后复现](../rcl/pad_reference.py)时，把手指放在 `hand` 节点下。起始时用 `orientation_xyzw` 上报手在身体系的旋转，用 `scene.body_yaw_rad` 上报身体朝向。前后世界系观测要标识同一个末节测点。将回执中三维位移从起始手系转到世界系，客户端核验该向量与两次位置读数之差，允许 10⁻⁸ 米数值误差。这是对同一组采样的计算一致性检查。执行器跟踪误差另按设备容差验收。证据保留完整精度。只允许用同会话连续核实的等待来延续引用。

### arm/0.2

`body` 表示固定基座，`tool` 表示工具中心点 TCP，安装夹爪时增加 `tool.gripper`。基座正轴依次向前、向左、向上。节点记录基座系中的 TCP 位置，场景记录对应世界坐标。没有独立夹爪能力时省略该子节点。

[台架机械臂示例](../examples/arm.py)将同一程序翻译给两套虚拟设备。示例中基座系与世界系重合。TCP 从 `[0.30, 0, 0.25]` m 出发，先抬高 5 cm，再到 `[0.40, 0.05, 0.30]` m，最后闭合至 60%。

| 原生接口 | 位置编码 | 终点原生位置 | 最终开口 |
| --- | --- | --- | --- |
| `mm` | 向右、向前、向上，整数毫米 | `[-50, 400, 300]` | 32 mm，最大 80 mm |
| `counts` | 向上、向左、向前，每计数 50 µm | `[6000, 1000, 8000]` | 480 计数，最大 1,200 计数 |

这两个内存驱动仅验证轴向、单位转换和错误处理。没有机械臂动力学和力传感。夹爪换算公式为 `闭合度 = (全开间距 − 实测间距) / (全开间距 − 全闭间距)`。反解得到原生目标开口。本地标定时应确认符号、零位、量程和可实现的速度。

双臂可以使用 [dual_arm/0.3](DUAL-ARM.zh-CN.md) 声明两个工具和两副夹爪。

## 2. 编写驱动

Python [Adapter](../rcl/adapter.py) 负责解析、能力树预检、快照、请求去重以及按目标与观测计算误差。其他语言可直接实现[相同的传输契约](../SPEC.zh-CN.md)。使用 Python 宿主只需对接三个驱动方法。

| 方法 | 厂商需要提供的行为 |
| --- | --- |
| `describe() -> dict` | 读取一致的状态、边界、坐标系、场景物体和时钟。返回不含 `snapshot` 的树。状态没有实质变化时保持读数稳定，令牌由宿主生成。 |
| `preflight(program) -> None` | 在不运动的情况下检查已编译程序。不可行时抛出 `RCLError(code, message, step=i)`。宿主还会在下发每组前单独传入该组复检。 |
| `execute(group) -> Feedback` | 接收 `do` 数组或 `wait_ms` 等待组。同步启动所有成员，在本地监测并于组末测量，返回实耗毫秒数和有序实测值。 |

`Feedback(elapsed_ms, actuals, fault=None)` 中的 `actuals` 是与动作同序的元组。等待返回空元组。设备通信超时可用 `fault="TIMEOUT"`，提前中止用 `"ABORTED"`。缺失测量用 `None`。反馈无法确认时宿主停用该会话，最后一棵树只用于诊断。

| 动作 | 对应的 `actuals` 元素 |
| --- | --- |
| `move` 或未声明 `landing` 的 `step` | 在起始冻结系下的**实测位移**，三个分量以米为单位。步态驱动还要验证支撑切换。 |
| 声明 `landing` 的 `step` | 将含 `yaw_rad` 和 `samples` 的字典作为 `Feedback.actuals` 的唯一元素返回。宿主计算位移、接触时长、漂移并判定是否通过。 |
| `rotate` | 在冻结身体轴下的相对单位四元数 `[x,y,z,w]`。 |
| `curl` | [0,1] 之间的实测闭合度。 |
| `reach` | 以米为单位的**实测世界位置**。 |
| `path` | 每个尝试过的分段返回 `{"actual_m":[x,y,z],"elapsed_ms":n}`，按顺序组成列表。途经点超差时由驱动当场停止。 |
| `stand` | 结束时连续稳定的整数毫秒数。 |
| `press` | 从开始到每个周期末的开关布尔读数。首尾值须与前后两棵树中 `state.switches[id]` 一致。驱动在本地完成释放，宿主检查单次激活和[持续时间](CONTACT.zh-CN.md#测量按压和复位)。[同步按压](CONTACT.zh-CN.md#同时按下两个开关)另须测量接触，用同一时钟核对按下和松开时刻。 |
| `clamp` | 闭合开始时和每个周期末的实测开口，单位为米。首尾值须与能力树的 `gap_m` 一致。见[接触与移动](CONTACT.zh-CN.md)。 |
| `go` | 世界坐标下的机体原点 `[x,y]`，以米为单位，与组末的 `body_origin_m[:2]` 一致。 |

不允许把下发值直接抄成反馈。若请求 50 mm，实际只移动了 40 mm，驱动就必须报告 40 mm。下面的例子会在闭合夹爪前停止。

```python
from pathlib import Path
from examples.arm import BenchArm
from rcl.adapter import Adapter

driver = BenchArm("counts", gain=0.8)
host = Adapter(driver)
tree = host.observe()
source = Path("examples/arm.rcl").read_text(encoding="utf-8")
assert host.check(tree["snapshot"], source)["planned_ms"] == 1700
reply = host.run("lift-1", tree["snapshot"], source)
assert reply["error"]["code"] == "OUT_OF_TOLERANCE"
assert len(reply["reports"]) == 1 and driver.closure() == 0
assert host.run("lift-1", tree["snapshot"], source) == reply
```

## 3. 供 RUA 操作

在仓库根目录执行。前四条只需 Python 3.10+。后两条请先[安装仿真环境](SIMULATION.zh-CN.md)。

```bash
python3 -m examples.arm tree --model counts > arm-tree.json
python3 -m rcl.conformance arm-tree.json examples/arm.rcl
python3 -m examples.arm run examples/arm.rcl --model mm
python3 -m examples.arm run examples/arm.rcl --model counts
.venv/bin/python -m examples.rua --arm
.venv/bin/python -m examples.rua
```

安装 `python3 -m pip install ".[schema]"` 后，在离线命令中加入 `--schema` 还会校验输入树和编译结果的结构。[回执 Schema](../schemas/receipt.schema.json) 定义响应的外层结构。还需逐个核对回执内容与实际提交的动作。

支持简写的设备还应在同一快照上[验证动作目录](COMPACT.zh-CN.md#验证第三方动作目录)。要让模型能照抄 `left.tool.move_mm(direction,distance)` 这样的完整名称。只列方法后缀会让模型难以确定该控制哪一侧、哪个部位。

[RUA 侧规则客户端](../examples/rua.py)自动选择启用的 `reach` 部位，检查工作空间、轨迹模式、时长和剩余时间。两个端点使用同一套调用代码，只更换启动参数。示例无需特定 RUA 运行环境或模型 API。

客户端若支持 `mcpServers` 配置，将 [启动器](../scripts/rcl-mcp) 改为本机仓库中的绝对路径。切换到机械臂示例时将参数数组改为 `["arm","--model","counts"]`。

```json
{
  "mcpServers": {
    "rcl": {
      "command": "/absolute/path/to/rcl/scripts/rcl-mcp",
      "args": ["--task", "reach", "--robot", "h1hand", "--seed", "106", "--compensate"]
    }
  }
}
```

接入自己的驱动时，构造 `host = Adapter(your_driver)`，再用 [rcl.mcp_server](../rcl/mcp_server.py) 的 `server_for(host).run(transport="stdio")` 启动。标准输出专供 MCP 使用。所有工具共享同一会话并串行访问驱动。`rcl_observe()` 读取能力树，`rcl_check(snapshot, source)` 预检，`rcl_run(request_id, snapshot, source)` 执行一次。工具绑定使用 [Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk)。

### 同一会话的三种权限

构造服务时选择 `access`，宿主只注册下表中的工具。[MCP 工具注解](https://modelcontextprotocol.io/specification/2026-07-28/schema#toolannotations)方便客户端展示作用。权限由宿主落实，启动参数应由所有者控制。

| 权限 | 可用工具 |
| --- | --- |
| `observe` | `rcl_observe`、`rcl_catalog`、`rcl_durations` |
| `plan` | 以上读取工具，加上 `rcl_check`、`rcl_compare` |
| `control`（默认） | 以上全部工具，加上 `rcl_run` |

单个观察者可用 `server_for(robot, access="observe")`。用 `role_servers(robot)` 给三个客户端提供通往同一机器人的独立连接。返回的映射让观测、预检和发送动作共用一把锁。自行构造多个服务时，为它们传入同一把 `lock=`。传入相机的连接均可读图。每条连接只交给获准的客户端，绑定本身不做身份认证。

[示例](../examples/roles.py)在规划端预检有效请求，先在两个受限连接上尝试执行，再由执行端实际发送。随后用新观测核验回执，重发同一请求编号，并确认旧方案已经失效。

```bash
.venv/bin/python -m examples.roles --model h1hand
.venv/bin/python -m examples.roles --model counts
.venv/bin/python -m examples.roles --model mm
```

单个 stdio 客户端可在原启动参数后加 `--access observe` 或 `--access plan`，例如 `scripts/rcl-mcp arm --model counts --access plan`。不同启动进程各有独立的仿真。可选扩展 `pip install '.[mcp]'` 使用 Python 3.11 以上版本，支持从 2.4.1 起的兼容 MCP 2.x 更新。实验安装脚本记录了测试时使用的 SDK 版本。

### 给 Agent 提供简写

[简写语法](COMPACT.zh-CN.md)可复用原驱动。提供 `rcl_catalog`，便于模型复制完整路径、使用每台机器的默认时长。`check(..., preview=True)` 供人查看计划效果，`rcl_compare` 用于比对独立给出的程序。在[复核实验](../results/rua/review.csv)中，给模型追加完整时间表反而降低正确率，因此默认不附带。用户要求同时行动时，验收要比较动作分组和实测终点两项。

每个闭合动作都要标定真实行程。驱动器可能允许给出超出夹爪机械止点的目标。分别测量全开和全闭间隙，按 `(全开间隙 - 实测间隙) / (全开间隙 - 全闭间隙)` 发布闭合度。本机指令范围留在驱动内部。读数超出标定范围或采样无效时返回故障。若要声称抓牢，需单独测接触。参见 [X5 行程扫描](../integrations/rua/calibration.py)。

可用[快照相机](VISION.zh-CN.md#mcp-接口约定)向视觉模型提供 PNG。调用 `server_for(host, camera=read_png)`，传入同步、无参并返回图像字节的回调。取与观测状态同步采集的帧，相关图像或状态改变时使快照失效。服务端在回调前后检查快照，并与动作下发共用同一把锁。锁本身无法保证外部实时相机与状态同步。无法保证一致时就不提供该资源。参考仿真器在两批动作之间暂停时钟。

### 显示动作时长参数

参考 MCP 服务在观测锁内从同一份树生成 [`rcl_durations`](COMPACT.zh-CN.md#运动时长与停顿)。其他传输方式可实现相同的只读操作。为每个动作提供 `min_ms`、`max_ms` 和可选的 `default_ms`。带场景的规格还要声明 `scene.tick_ms`，有截止时间的回合要提供 `scene.remaining_ms`。宿主不会延长截止时间或缩放请求的时长。按固定步数派发的客户端可用 `window_ms` 进一步收紧时间间隔。

验收时，用同一快照上的 `rcl.usage.durations(tree, window_ms=...)` 逐项对照。要覆盖剩余时间不足一个窗口、设备默认时长落在两个可用值之间的情况。实际请求仍要预检。例如 H1Hand 食指即使有可用时长，也可能需要先站稳。

调用 `host.durations(window_ms=160)`，或用其他语言实现[时长响应格式](../schemas/durations.schema.json)。在同一个暂停的会话内保存观测树和时长响应。单独运行命令行会新建会话。本地试用时先生成参考文件，验收时把它换成驱动返回的结果。安装 `schema` 扩展后可加 `--schema`。语义检查会按原树和窗口核对每条路径、略过原因、签名、默认值和时间。

```bash
work=$(mktemp -d)
python3 -m rcl tree --json > "$work/tree.json"
python3 -m rcl.conformance "$work/tree.json" --window-ms 160 --emit-durations "$work/timing.json"
python3 -m rcl.conformance "$work/tree.json" --window-ms 160 --durations "$work/timing.json"
```

要核对规划层为单个程序提供的[独立时间表](COMPACT.zh-CN.md#核对各个动作何时结束)，可以复用上面的观测树。检查完全离线。若改为连续移动 1,120 毫秒，尽管总时长一致，也不会通过。

```bash
printf '%s\n' 'left.hand.move_mm(up,20,800ms).wait_ms(320)' > "$work/raise.rclc"
printf '%s\n' '[{"do_ms":{"left.hand":800}},{"wait_ms":320}]' > "$work/clock.json"
python3 -m rcl.conformance "$work/tree.json" "$work/raise.rclc" \
  --syntax compact/0.4 --expect-clock "$work/clock.json"
```

在客户端使用 `timeline.read_clock(text)`，可在 `timeline.check_clock` 比较动作组之前拦下重复 JSON 键、错误的组结构、非整数时长或过长输入。这个可选文件由调用方提供，无需改驱动。

### 点名和机身方向

设备已启用 `reach` 且标定了机身朝向时，可在**该节点的 reach 能力内部**加上 `"move_from_mm": true`，用 `scene.objects` 发布世界坐标点。若发布的是临时起点，应在该组开始时实测。点名只在本机器人当前回合有效，指令环境变化时应使临时点名过期。点名、位置、坐标变换或权限变化时让旧快照失效。找不到指定点就拒绝。宿主在预检前换算[机身方向](COMPACT.zh-CN.md#以指定点为起算点)。驱动收到一次普通的世界坐标到点动作，执行后测量终点，无需增加电机接口。

两种编码器执行[同一段程序](../examples/from-point.rclc)，终点都是 (400, 25, 300) 毫米。去掉 `--move-from-mm` 可验证拒绝行为。

```bash
python3 -m examples.arm catalog --move-from-mm
python3 -m examples.arm run examples/from-point.rclc --syntax compact/0.4 --move-from-mm --model mm
python3 -m examples.arm run examples/from-point.rclc --syntax compact/0.4 --move-from-mm --model counts
```

### 保留手或工具移动的起点

要支持[后续动作标签](COMPACT.zh-CN.md#重复手部移动或回到起点)，请为 `hand` 或 `tool` 保持稳定的 `scene.sites[path].site`。每次动作前后都在同一世界坐标系测量 `position_m`，以动作开始时的机身坐标系报告三维位移。客户端按起始 `body_yaw_rad` 旋转回执里的位移，与两个世界坐标的差比较，偏差不得超过 10 纳米。两者应由同一组未经舍入的测量值计算。这是数据一致性检查，设备实际精度仍以 `tolerance_m` 衡量。原点发生变化时让未使用的引用失效。驱动能以世界坐标点为目标时才声明 `reach`。

## 4. 接入验收

1. 用[能力树 Schema](../schemas/tree.schema.json)和 `python3 -m rcl.conformance tree.json program.rcl` 检查导出的树。命令只读取离线数据，不能证明轨迹实际可行。
2. 分别测试有效动作、缺失部位、禁用动作、错误单位、越界终点和父子资源冲突。任何预检拒绝都应为零下发。
3. 用已知数据验证位置与角度换算。测试旋转基座、非零原点、反向坐标轴和最小开口非零的夹爪。
4. 注入欠位移、读数丢失、超时和下发后断链，检查已发生的效果、后续动作停止和相同 ID 重试。参见[契约测试](../tests/test_adapter.py)。
5. 运行 `python3 -m unittest discover -v`，再在仿真中执行同样的脚本。任务结果和单动作结果分开统计。夹爪闭合通过不能单独证明物体已被拿起。

接 ROS 2 时，适配器可以作为 [Action 客户端](https://design.ros2.org/articles/actions.html)。将一组动作交给本地同步控制器，把反馈转换到声明的坐标系，拿到反馈后再生成回执。共享同一个控制器的耦合部位必须声明共同的锁。随仓库提供的 [ROS 2 包](../results/ros/push-102/) 是离线遥测记录，未连接 ROS 图。

接入真机还需独立授权、限位标定、本地安全监测、失联处置和现场风险评估。仓库未提供真机电机驱动、急停实现或硬件安全认证。系统集成风险可参考 [OSHA 机器人安全指引](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4)。

可以参照[检查参考控制器](../integrations/rua/contact/README.zh-CN.md#检查参考控制器)，通过固定路线、定时接触、成对桌面程序定位偏差。新接入的设备需要根据自身的实测结果重新校准。

### 离线核验一次已完成的批次

在**同一会话**里保存原始请求和前后观测。下面的示例用内存驱动器在新目录里写入三个文件，再离线核对。请求 ID 应取自派发记录。另一次单独的 `tree` 调用会开启新会话。

```bash
tmp=$(mktemp -d)
python3 -m examples.arm run examples/arm.rcl --model counts --record "$tmp/arm"
python3 -m rcl.conformance "$tmp/arm/before.json" examples/arm.rcl \
  --request-id example --receipt "$tmp/arm/receipt.json" --after "$tmp/arm/after.json"
python3 -m integrations.rua.receipt_audit
```

使用紧凑语法时，两条命令都要传 `--syntax compact/0.4`。安装 schema 扩展后，可给验收命令加上 `--schema`，同时检查四份 JSON 的结构。核验只针对声称成功的回执。程序核对请求 ID、前后快照、设备身份、含等待和并行组的总时长、场景时钟（若有）、动作报告的数量、顺序、单位、测量、误差计算和声明的容差。纯等待消耗时间，没有动作报告。

Python 入口是 [`verify_success(before, source, receipt, after, request_id=key, syntax="rcl")`](../rcl/receipt.py)。它假设整批沿用初始观测的容差。目标引用在每组开始时才解析。例如第二组要触达 `goal`，光凭首次观测无法确定该时刻目标所在的位置。核验程序按报告中的目标点重算误差，并在 `later_references` 列出需要用组首测量另行核对的引用。组号从零开始。

发现不一致会抛出 `RCLError`。通过 `transfer.dispatch` 执行普通紧凑指令时，客户端保留原回执和新观测，返回失败。保留已发生的动作效果，先对账再继续。核验不能证明传感器真实性、任务达标或允许重试。

最后一条[归档核验命令](../integrations/rua/receipt_audit.py)覆盖开关、导航和桌面仿真的 3,280 局，核对其中 10,067 张成功回执和 20,969 份动作报告。成功回执中有 2,203 张纯等待回执，另有 153 张失败回执单独计数。

### 检查等待时有没有漂移

调用方独立选择部位和限值。对于只包含等待且执行成功的批次，另存 `trace`，只含回执里的 `request_id`、`before`、`after` 和数组 `samples`。从初始观测后的下一拍记录到最后一拍。例如 `{"tick":141,"positions_m":{"left.hand":[0.1,0.2,0.9],"right.hand":[0.1,-0.2,0.9]}}`。每一拍包含相同的 1 至 32 个路径，用世界坐标和米表示。直接从控制器采样，只保存最后一帧会漏掉中途偏移。

```python
from rcl.receipt import verify_wait

result = verify_wait(before, "wait_ms(800)", receipt, after,
                     request_id="pause", syntax="compact/0.4",
                     paths=["left.hand", "right.hand"], max_drift_m=0.015,
                     trace=trace)
if not result["within_limit"]:
    print(result["peak_m"], result["peak_tick"])
```

返回每个部位达到最大偏移的首个 tick。全程静止时取起始 tick。缺拍、乱序、请求不符、测量点变化或与最终观测不符会抛出 `RCLError`。完整的记录也可能超限。这里只核对控制周期末的记录，传感器真实性和两次采样之间的运动需要另行验证。参见[四种机器人示例](../integrations/rua/move_cues.py)。

加上 `--schema` 可检查[采样格式](../schemas/wait-trace.schema.json)。命令打印各部位的最大偏移（米）和对应 tick。超限时退出码为 2，错误码为 `OUT_OF_TOLERANCE`。

```bash
python -m rcl.conformance before.json pause.rclc --syntax compact/0.4 \
  --request-id pause --receipt receipt.json --after after.json \
  --wait-trace trace.json --wait-path left.hand --wait-path right.hand --max-drift-m 0.015
```

### 核对动作组开始时目标在哪里

机械臂先移动 400 毫秒，再去触达 `goal`。如果零件已经移动，第二组应瞄准哪里？对具名的 `reach` 或 `go`，使用**该组开始时**实测的点。在本例中，时钟从零开始，每个时钟步 10 毫秒。记录应把 `goal` 绑定在第 1 组、第 40 个时钟步。

```bash
tmp=$(mktemp -d)
python3 -m examples.arm run examples/arm.rcl --model counts --record "$tmp/arm" --with-references
python3 -m rcl.conformance "$tmp/arm/before.json" examples/arm.rcl \
  --request-id example --receipt "$tmp/arm/receipt.json" --after "$tmp/arm/after.json" \
  --reference-log "$tmp/arm/references.json"
```

Python 宿主有场景时钟时，提交请求前调用 `host.enable_reference_log()`。执行 `run` 后单独保存 `host.reference_log(key)`，核验时把 `reference_log=log` 传给 `verify_success` 或 `verify_revision`。参考实现直接复制已有观测中的点，不增加传感器调用或仿真步数。此选项由宿主启用，不增加 RUA 权限。完全相同的请求重试保留原有记录。重置仿真前请保存记录，事后开启采样无法找回先前的观测。

其他厂商可以输出[相同的数据结构](../schemas/reference-log.schema.json)。请求 ID 要对应首尾快照、机器人、配置和时钟步长。`groups` 只收录首组以后实际执行并引用具名点的组。记录从零计的组号、场景绝对时钟步以及每个不同名称在世界坐标中的三维位置，单位为米。并行动作共享一次采样，时钟按组内最长时长推进，等待也计时。具名 `go` 只使用 XY。直接写入坐标或已展开为坐标的紧凑调用无须采样。

核验会拒绝缺项、多项或采样时机错误，重新核对目标、范围与误差。`sampled_references` 列出核对过的引用。未提供额外记录时，仍可查看 `later_references` 中的待核对项。[测试](../tests/test_reference_log.py)包含移动目标、双工具并行、批次中断，以及可选的 H1 和 H1Hand MuJoCo 仿真。这里验证记录间的一致性，传感器的准确性仍需独立测量。

### 把传感器读数关联到同类节点

可选的 [`if_seen` 选择器](COMPACT.zh-CN.md#仅在观测到指定标签时移动)完全由客户端实现。机器人继续公布普通紧凑方法。客户端按以下步骤准备输入。

1. 列出 1–32 个角色相同且子树互不重叠的候选节点。用标定好的图像区域或传感器对应到节点，映射不随本次检测结果变化。初次接入或相机发生变化后，核对左右关系。镜像画面会颠倒左右。
2. 预先定义 1–64 个可能出现的标签，包括本次可能缺席的标签。使用小写字母开头、后接小写字母、数字或下划线的标识符，最多 64 个字符。同一节点可以有多个不同标签。
3. 每次采样使用 1–128 个 ASCII 字符的标识，以字母或数字开头，后续可用字母、数字及 `_.:-`。读数、标定或映射有变化时更新这个标识。标识由客户端管理。
4. **每个**候选节点都要提供标签列表。确认没有标签时才用 `[]`。看不清、被遮挡或缺数据时用 `None`。不能删去候选节点以获得唯一匹配。
5. 将原观测保留到收到回答，用最新输入重新核对，匹配后再做常规预检。即使机器人位姿没有变化，相机变化也会使待执行的回答失效。绑定成功只说明选中了一个节点，不能证明传感器读数或用户意图正确。
6. 若请求指定唯一条件，将 `required_tag` 与传感器词表分开保存。观测和解析都要传入同一标签，即使画面中没有它也要保留。条件动作的整条回复都要交给解析器。出错时不能退回直接调用节点。该限制只保护目标标签，方法、参数和动作权限需单独检查。

如果指令按条件选部位，规划层可[在看到读数前从菜单选定条件](COMPACT.zh-CN.md#先选条件再看读数)。不要按检测到的标签筛选方法或候选节点。另一个进程可以在看不到指令的情况下测量场景。由客户端保留原提案，把最新读数交给原提案解析，不允许后来的检测结果修改原有标签、方法或参数。树快照变更后丢弃提案。即使按这个顺序调用，规划层也可能误读条件。原始请求已有结构化标签时，应独立检查。

### 对全部匹配部位一起预检

只有调用方明确允许所有匹配部位同时动作时才使用 [`each_seen`](COMPACT.zh-CN.md#同时移动所有匹配部位)。候选路径最多四条，必须一起检查资源占用。整组使用一个请求 ID 和一份快照。遇到冲突、预检失败或曝光变化要拒绝，不删除某个成员，也不拆成顺序执行。保留设备原有的避碰、可达性、支撑和时序检查。下发后若失败，根据实测状态恢复，两只手可能已经移动了不同距离。

对一组等时、机体坐标系下的同步平移，`rcl.move_reference.from_moves(before, source, receipt, after, request_id=key)` 用开始时机体的偏航角，把每份回执中的位移与对应世界坐标起终点核对。返回值按命令顺序列出每个实测动作。所有动作都必须覆盖整个时间段。有等待、时长不同或缺反馈都会失败。单次平移用 `from_move`。只看端点无法确定全程同步。若起动时间重要，要记录同步采样轨迹。

### 在实测升降后使用预选指令

使用 [HeightPlan](COMPACT.zh-CN.md#在运动开始前选择后续动作) 时，需要在整组动作前后读取每个候选手部或工具的同一世界测量点。机器人转身也要保持世界坐标系和测点标识稳定。每个部位都要报告初始身体坐标系下的实际位移。读取程序先逐个用世界端点核对，再比较世界高度变化及其正负号与阈值。中途改指令时应报告中断。旧指令的迟到回执不能触发后续动作。

宿主提供开头请求的标识、已选计划和紧接动作结束的当前观测。只有宿主能针对这份快照批准新的派发。此时重新检查所选集合的保持要求、防碰撞间距及其他动作限制。跳过动作不耗时。需要保持时另发指令，单独记录。

如果已有高度变化的绝对误差上界，构造计划时设置 `delta_error_mm`。这个值必须覆盖每个候选测点的**高度差误差**。例如起点和终点各有最多 0.1 毫米误差，且没有其他不确定性时，用 0.2 毫米即可覆盖差值。必要时还应计入配准和采样时刻的误差。运动跟踪容差不能证明传感器精度。应用要求误差保证而设备无法提供时，不要提供这项选择。

只要区间内可能有两种判定，包括有标签和没有标签两种情况，读数就是未知。整个后续动作都要返回 `UNOBSERVED`，不要只移动其他部位，也不要重试已经执行完的开头动作。可以通过新的观测流程获取更可靠的证据，再提出新动作。

## 流式执行期间指令改变

执行计划和每个缓存的参考值都应关联到产生它们的请求。接收端可能还有另一条队列。返回一批参考值只能说明已发送，控制器可能尚未执行。如果控制器允许在两个控制步之间更换动作，消费缓存前应再核对请求和必要观测。发生变化时，分别丢弃两端尚未执行的部分。多台机器人需各自处理。动作组中断时保留实测结果，不能据此认定到达终点。

[X5 仿真](../integrations/robodojo/README.zh-CN.md#一批动作执行到一半时改指令)每 40 毫秒检查指令和头部画面，缺少任一项时依据实测状态下发保持指令。收到新的有效指令后重新规划。下发保持指令后工具仍可能继续移动。各实现应说明实际能在哪一步中断、稳定前实测还会移动多少，以及输入丢失时如何处理。更改请求不会授予或恢复控制权。

### 在同一会话中更换指令

每次收到新指令，宿主都分配一个严格递增的修订号，即使用户把要求改回原话也一样。宿主自己保存编号和原文，调用 `host.revise(revision)`。这个线程安全的信号可以在执行期间送达。不要把它开放成模型工具。能力树只带编号。常规宿主调用仍串行处理，**规划前**先核对文字和观测的修订号。

```python
host.revise(7)
view = host.observe()
assert view["instruction_revision"] == 7
host.revise(8)
late = host.run("late", view["snapshot"], source_for_7)
assert late["error"]["code"] == "STALE"
assert late["elapsed_ms"] == 0
```

参考宿主忽略重复和更小的编号。指令更新后，丢掉队列中的程序，重新观察并规划。禁止给旧程序换一个新快照继续下发。已经完成的动作仍然有效，原样重试仍返回原回执。在把结果计入新任务前，再核对一次修订号。撤销控制权仍然不可逆。

按[仿真说明](SIMULATION.zh-CN.md)安装后运行 `.venv/bin/python -m examples.revision`。H1Hand 的双指并发移动共 800 毫秒，按默认策略，第 20 毫秒改口后该组仍会再执行 780 毫秒。后续卷指不会开始。若在下发前改口，两步都不会执行。这里采用仿真时钟。

### 每次下发参考值前检查指令

适配器可声明 `move.revision_tick_ms`，其值必须等于 `scene.tick_ms`。简写目录展示相同字段。当组内所有成员均为带此字段且时长相同的 `move` 时，宿主在每次下发参考值前检查指令，整组共用一次检查。其他组合仍以动作组为边界。修订号仍由控制方管理。

[机械臂示例](../examples/stream.py)实现了 `StreamingDriver.move_stream(group)`。进入上下文时不能运动。它提供的函数每次恰好推进一个场景周期，然后返回 `Feedback`，其中的经过时间和各成员实测位移都从**本组开始**累计，按源码顺序排列。每次测量都要检查。退出时关闭流，不推进时钟，也不把缓冲区剩余参考值送给机器人。本机控制器继续工作。丢测量、时钟不一致或退出结果不明时禁止继续下发。普通动作组仍走 `execute`。

第一条参考值前改口不会引发动作。执行了一部分时，所有成员都报 `interrupted`，包括已经进入容差范围的成员。最后一个周期完成时改口则保留该组的完整回执。设备报告的故障优先。此接口控制后续参考值的下发。[双指实验](SIMULATION.zh-CN.md#更换双指指令)另行实测手指随后移动了多远。

```bash
python3 -m examples.stream
python3 -m unittest tests.test_stream
```

### 核对旧请求执行到了哪里

对于带时钟的会话，保留起始观测、源码、回执和下一份观测。调用 `rcl.receipt.verify_revision(before, source, receipt, after, request_id=key, syntax=syntax)`。离线命令 `python3 -m rcl.conformance` 可在成功回执检查的原有参数上加 `--superseded`。不加时仍要求完整成功。

检查要求修订号增大、错误码为 `STALE`，并核对请求 ID、快照、时钟、动作顺序和测量。`completed_groups` 统计完整执行的组，含等待。`interrupted_ms` 只统计部分执行的平移组耗时。首条动作前拒绝时两项均为零。用 `--reference-log` 可核对已执行部分中首组之后的具名目标。物理效果仍需独立验证，中断回执通过核对也不能说明新任务已完成。

## 撤销控制权

应用可以明确结束某个会话的操作权限。例如，将本地的**取消会话**按钮接到实际执行命令的宿主对象上，调用 `host.revoke()`。模型生成的 RCL 以及模型可用的 MCP 工具都不能重新授权。自然语言中的“停下”仍依赖 Agent 正确理解。

```python
from rcl.adapter import Adapter

host = Adapter(driver)
snapshot = host.observe()["snapshot"]
preview = host.check(snapshot, source, preview=True)
host.revoke()
receipt = host.run("pending", snapshot, source)
assert receipt["status"] == "rejected"
assert receipt["error"]["code"] == "CONTROL_REVOKED"
```

- 撤销标志只会从未设置变为已设置。重复调用 `revoke()` 不改变结果。包括等待和已有预检结果的程序在内，新请求都收到 `CONTROL_REVOKED`。仍可读取观测和能力目录。看得到某项能力并不代表仍有执行权限。
- 控制方可以从另一个线程设置标志。普通观测、检查和执行仍按顺序进行。已经获准启动的动作组可能执行完毕，包含组内所有并行动作。若还有下一组，在它启动前返回 `interrupted` 和已有实测记录。最后一组若已完成，整条回执仍可能成功。原样重试旧 ID 只返回原回执，不重复执行。
- 丢弃待执行脚本、已绑定菜单和旧观测。在同一宿主上重置场景不会恢复控制权。只有应用控制方可以新建会话。该机制**无法中断已在执行的设备命令，也不提供硬件急停**。可运行 `python3 -m unittest tests.test_revoke` 和[仿真检查](../integrations/rua/tabletop/PROTOCOL.md#withdrawing-control-after-delivery)验证边界。
