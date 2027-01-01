# Robot Control Language 通用机器人控制语言规范

[English](SPEC.md) · **简体中文** · [机器人适配指南](docs/ADAPTER.zh-CN.md) · [返回首页](README.zh-CN.md)

**RCL Core 0.2 公开草案**。RUA 用短脚本描述期望发生的物理效果。形态规格为可寻址部位命名，给出控制点和动作语义。具体机器人按当前能力声明自己支持的子集。厂商适配器负责轨迹生成、反馈控制和本机约束。

“必须”表示互操作要求，“建议”表示推荐做法，“可以”表示可选项。正文定义行为，JSON Schema 定义结构，完整实现需要同时满足两者。参考传输使用本地标准输入输出。规范不限定中间件、关节排列或模型提供方。

双臂机器人使用独立的 [dual_arm/0.3 扩展](docs/DUAL-ARM.zh-CN.md)，增加同时约束位置和朝向的 `pose`。[简写语法 0.4](docs/COMPACT.zh-CN.md) 定义可选的书写方式、命名点偏移、默认时长、动作目录、预览和结构比较。下文定义 Core 0.2。

## 1. 会话

每个会话绑定一台机器人、一种规格和一个写入者。宿主必须串行处理所有写请求。RUA 使用以下三个操作，MCP 绑定给操作名加 `rcl_` 前缀。

| 操作 | 输入 | 输出 |
| --- | --- | --- |
| `observe` | 无 | 同一次采样的[能力树](schemas/tree.schema.json)与不透明的 `snapshot` |
| `check` | `snapshot, source` | `{"status":"valid","planned_ms":800}` 或带错误的 `rejected` |
| `run` | `request_id, snapshot, source` | 实测回执或拒绝原因 |

`observe` 和 `check` 不得下发动作。预检通过不占用资源。真实设备可能在模型思考期间发生变化。状态发生相关变化时必须使旧快照失效，下发前必须重新检查。仿真可以在批次之间暂停。

`request_id` 匹配 `[A-Za-z0-9_-]{1,64}`。先检查会话内的请求记录，再检查快照。相同 ID、相同快照和完全相同的源码必须返回原回执的副本，包括原来就被拒绝的请求。相同 ID 改变输入返回 `ID_CONFLICT`。传输超时不得换 ID 重发。内存去重仅在当前会话有效，新会话无法据此判断前一物理动作是否已执行。

可选的[简写接口](docs/COMPACT.zh-CN.md)增加 `syntax` 字段，默认值为 `rcl`。该字段也必须纳入重试身份。支持扩展的宿主必须在同一份快照上检查源码和展开结果，两条输入路径均遵守 Core 的全部规则。

控制方可以为会话绑定指令。启用时，树中的 `instruction_revision` 为宿主分配的整数，范围为 1 至 9007199254740991。即使所有测量和指令文字都相同，收到更大的修订号也必须使旧快照失效。忽略重复或更小的编号。下发前发现过期时用 `STALE` 拒绝。动作开始后，最多执行完已获准的当前组，保留已有测量，以 `STALE` 中断剩余程序。若最后一组已完整结束，保留其执行结果。见[更换指令](docs/ADAPTER.zh-CN.md#在同一会话中更换指令)。

## 2. 能力树与形态规格

树含 `robot`、`profile`、`snapshot`、`nodes` 和 `scene`。每个节点有唯一的点分路径 `path`、角色 `role`、实测状态 `state` 和能力表 `actions`。`body` 是唯一根。`tool`、`left` 等顶层路径直属根，其余父节点必须存在。数组顺序没有语义。

每项能力必须列出 `enabled`、`locks`、`min_ms`、`max_ms` 和动作特有的参数边界。禁用时须附 `reason`。部位不存在、部位缺少动作、动作暂时禁用三种情况分别处理。调用方必须先读树。每把锁指向树中一个节点，至少有一把覆盖目标。两个路径相同、存在祖先关系或其中一个是 `body` 时互斥。按完整的路径段比较。

| 层次 | 约定 |
| --- | --- |
| 通用核心 0.2 | 会话、语法、调度、测量、错误和 `move`、`rotate`、`curl`、`reach`、`path`，以及可选的实测按压 `press` |
| `humanoid/0.2` | 左右身体部位，扩展 `stand` 和 `step`。手可以暴露独立手指。参见[人形映射](docs/ADAPTER.zh-CN.md#humanoid02)。 |
| `arm/0.2` | 固定基座，`tool` 为工具中心点，可选 `tool.gripper`。参见[机械臂映射](docs/ADAPTER.zh-CN.md#arm02)。 |
| `contact_arm/0.2` | 在机械臂动作上增加可选的 [`clamp` 夹爪开口测量](docs/CONTACT.zh-CN.md)。 |
| `mobile/0.2` | 在根节点提供可选的 [`go` 平面移动](docs/CONTACT.zh-CN.md)，适用于有定位反馈的移动平台。 |
| 其他 `kind/0.2` | 另行公布一组路径、角色、控制点和通用动作子集。编译器识别通用语法，宿主仍须显式绑定完全匹配的规格。 |
| `humanoid/0.1` | [旧版契约](docs/LEGACY.zh-CN.md)，没有场景、`reach`、`path` 或 `stand`。禁止隐式升级。 |

新增形态可以省略不支持的能力。增加动词或改变已有动词的含义，需要显式修订语法或规格版本。更换机型、固件或末端执行器时，如果语义不变，更新能力声明即可。

### 场景与坐标

传输使用米、弧度、整数毫秒，空间向量顺序为 `[x,y,z]`，平面 `go` 的目标和结果为 `[x,y]`。`body` 是右手系，+X 向前、+Y 向左、+Z 向上。各规格规定原点和朝向标定方式。`world` 在会话期间固定。`hand` 固连目标侧手掌。以下矩阵作用于列向量。

- `scene.frame` 为 `world`。`body_origin_m` 和 `body_yaw_rad` 描述重力对齐的基座。位置换算为 `p_world = body_origin_m + Rz(body_yaw_rad) × p_body`。位移只乘旋转矩阵。
- `scene.sites[path]` 给出物理参考点 `site` 和实测世界坐标 `position_m`。节点中的位置采用该规格定义的局部系。手部控制点可能与实际接触面相距数厘米。
- `scene.objects[name]` 给出 `target` 或 `object` 角色和世界坐标 `position_m`。名称是当前场景引用。**执行组开始时**解析并冻结目标。物体有可能移动时，执行完必须重新读取。
- `tick_ms` 为时间量子，`tick` 为当前计数。`remaining_ms` 是剩余窗口，开放会话可用 `null`，零表示回合已结束。人形场景额外报告 `head_height_m`。
- 在组开始时冻结相对坐标轴。即使本体移动，也在该冻结系中比较前后实测位姿。单位四元数顺序为 `[x,y,z,w]`，整体变号代表相同旋转。
- `move` 和 `step` 的距离为正，且不超过 `max_m`。能力如声明 `min_m`，它必须为正且不超过 `max_m`。下限取等，低于下限时以 `LIMIT` 拒绝，禁止偷偷放大指令。`tolerance_m` 另行限制实测误差。
- 人形机器人的手指在 `hand` 坐标系平移时，适配器说明控制点、手掌原点和局部轴。提供手掌姿态时，手节点的 `orientation_xyzw` 将手局部向量转到 `body`，手指节点的 `position_m` 表示控制点相对手部测点的手系坐标。用控制点世界坐标之差求实测位移，再转入动作开始时的手系。直接相减两次局部偏移会掩盖手掌移动。

## 3. 文本与编译结果

源码为 UTF-8，无 BOM，扩展名 `.rcl`。标识符区分大小写。词法单元之间允许空白和 `//` 行注释，数字与单位之间不得插入空格，引号内的规格标识不可拆分。下列 EBNF 用单引号表示字面量，花括号表示重复，方括号表示可选。

```ebnf
program     = 'rcl', '(', profile, ')', chain, { chain } ;
profile     = '"', name, '/0.2"' ;
chain       = '.', ( action | parallel | wait ) ;
parallel    = 'parallel', '(', action, ',', action, { ',', action }, ')' ;
wait        = 'wait', '(', duration, ')' ;
action      = target, '.', ( translation | rotation | closure | reach | route | stand | clamp | press | go ) ;
target      = name, { '.', name } ;
translation = ( 'move' | 'step' ), '(', direction, ',', length, ',', frame, ',', duration, ')' ;
rotation    = 'rotate', '(', axis, ',', angle, ',', frame, ',', duration, ')' ;
closure     = 'curl', '(', fraction, ',', duration, ')' ;
reach       = 'reach', '(', ( name | xyz, ',', 'world' ), ',', [ 'linear', ',' ], duration, ')' ;
route       = 'path', '(', 'world', ',', via, { ',', via }, ',', 'to', point, ')' ;
via         = 'via', point ;
point       = '(', xyz, ',', duration, ')' ;
xyz         = length, ',', length, ',', length ;
stand       = 'stand', '(', duration, ')' ;
clamp       = 'clamp', '(', duration, ')' ;
press       = 'press', '(', name, ',', duration, ',', duration, ')' ;
go          = 'go', '(', ( name | length, ',', length, ',', 'world' ), ',', duration, ')' ;
direction   = 'forward' | 'back' | 'left' | 'right' | 'up' | 'down' ;
axis        = 'x' | 'y' | 'z' ;
frame       = 'body' | 'hand' ;
length      = decimal, ( 'mm' | 'cm' | 'm' ) ;
angle       = decimal, ( 'rad' | 'deg' ) ;
fraction    = decimal, '%' ;
duration    = digits, 'ms' ;
decimal     = [ '-' ], digits, [ '.', digits ] ;
```

`name` 匹配 `[a-z][a-z0-9_]*`。每段 `digits` 含 1–6 位 ASCII 数字。距离为正，坐标可为零或负数。角度满足 `0 < abs(angle) ≤ π` 弧度。闭合度从 0% 到 100%。时长为 1–10000 的整数毫秒，还要满足能力限制。不提供循环、变量、表达式、嵌套并行或任意宿主语言调用。

```rcl
rcl("arm/0.2")
  .tool.move(up, 5cm, body, 400ms)
  .tool.reach(goal, 800ms)
  .tool.gripper.curl(60%, 500ms)
```

[编译结果](schemas/program.schema.json)使用 SI 单位，闭合度归一到 [0,1]，每个执行组是一个 `do` 数组。等待使用 `{"wait_ms":200}`。上例编译为以下结构。

```json
{
  "profile": "arm/0.2",
  "steps": [
    {"do": [{"target":"tool","op":"move","direction":"up","distance_m":0.05,"frame":"body","ms":400}]},
    {"do": [{"target":"tool","op":"reach","ref":"goal","frame":"world","mode":"track","ms":800}]},
    {"do": [{"target":"tool.gripper","op":"curl","fraction":0.6,"ms":500}]}
  ]
}
```

参考宿主接受源码。接受外部 JSON 程序的其他实现必须额外拒绝重复键、非有限数、未知字段和与各段时长之和不一致的路径总时长。不得把 RCL 交给宿主语言求值。

## 4. 元动作与验收

| 动作 | 含义和最低验收要求 |
| --- | --- |
| `move(direction,distance,frame,ms)` | 按方向平移控制点。用冻结坐标系下的实测位移与请求向量比较，欧氏误差 ≤ `tolerance_m`。 |
| `rotate(axis,angle,body,ms)` | 以控制点为中心，绕自身坐标轴做右手相对旋转。相对四元数误差 `2 acos(min(1,abs(dot(q_goal,q_actual))))` ≤ `tolerance_rad`。 |
| `curl(fraction,ms)` | 绝对闭合度。0% 为标定张开，100% 为标定闭合。绝对比例误差 ≤ `tolerance_fraction`。闭合达标不证明抓稳了物体。 |
| `press(id,hold,total)` | 对有可测开关的设备，按压指定目标一次。保持时间和包含抬手复位的总时长均须显式带单位。按[开关采样规则](docs/CONTACT.zh-CN.md#测量按压和复位)验收。默认独占当前组。两工具均声明[同步按压](docs/CONTACT.zh-CN.md#同时按下两个开关)能力时才允许成对并行。 |
| `gripper.clamp(ms)` | 仅限 `contact_arm/0.2`。原地闭合，记录每个周期的开口。按[开口判据](docs/CONTACT.zh-CN.md)报告末尾连续稳定的毫秒数。 |
| `body.go(id,ms)` 或 `body.go(x,y,world,ms)` | 仅限 `mobile/0.2`。要求世界平面上的机体原点到达目的地，按实测 [x,y] 与目标的欧氏距离验收。 |
| `reach(goal,ms)` 或 `reach(x,y,z,world,ms)` | 到达冻结的世界坐标。默认 `track` 下发终点设定值。时长前可加 `linear` 要求线性插值设定值。终点误差 ≤ `tolerance_m`。 |
| `path(world,via(…),to(…))` | 1–7 个途经点和恰好 1 个终点，每点给出该段时长。各段从实测起点线性插值。途经点误差大于 `max_via_error_m` 时停止，终点使用 `tolerance_m`。每个已尝试点都要留下实测记录。 |
| `wait(ms)` | 保持本地控制器运行指定时间，不产生动作报告。 |
| `body.stand(ms)` | 仅人形。结束前至少连续 `settle_ms` 满足头高、直立度和双脚支撑条件。报告连续稳定毫秒数与缺口。 |
| `foot.step(direction,distance,body,ms)` | 仅人形，需指定左右脚。独占 `body`，起步时确认有效支撑，移动踝参考点并验证落脚支撑稳定。当前动力学适配器未开放此能力。 |

引用名与显式坐标只能二选一。`linear` 仅约束设定值，不能保证无碰撞。路径编译为有序 `points`，每点含 `position_m` 和 `ms`。末项为终点。

```rcl
rcl("humanoid/0.2")
  .left.hand.path(world,
    via(65cm, -20cm, 1.06m, 1000ms),
    to(69cm, 16cm, 1.06m, 1300ms))
```

### 带落脚证据的迈步

`humanoid/0.2` 驱动可在 `left.foot` 或 `right.foot` 上选择声明 `step.landing`。场景须提供左右脚的世界系测点，每只脚都要有布尔值 `contact`。动作独占 `body`，只能在双脚支撑时启用。方向取动作组开始时身体系的水平方向。`min_m` 必须大于 `tolerance_m` 的两倍。`min_swing_ms` 和 `settle_ms` 为正整数，且均为设备周期的整数倍。它们之和再加两个接触切换周期不得超过 `min_ms`。`min_lift_m` 和 `max_drift_m` 都必须为正。

回执的 `foot_trace` 记录动作组开始时的 `yaw_rad` 和从起点到每个周期结束时的 `samples`，含首尾帧。每帧包含两个世界系位置 `left_m`、`right_m` 和两路地面接触 `left_contact`、`right_contact`。宿主据此复算下列指标。

- 支撑脚全程接触地面。它相对起点的最大三维距离不得超过 `max_drift_m`。
- 在同一次连续离地期间满足最短时长，相对起点至少抬高 `min_lift_m`，且沿目标轴移动不少于请求距离减容差。只计算**首个与末个离地采样之间**的移动。
- 结束前双脚连续接触地面，三维位移误差连续处于容差内，持续至少 `settle_ms`。N 个连续有效读数只能证明 N−1 个时间间隔，切换瞬间不计入时长。

除身体系位移和误差外，报告还包含原始 `foot_trace`，以及 `landing` 中的 `supported`、`drift_m`、`settle_ms` 和 `swings`。宿主核对每组前后的场景。离线检查衔接相邻轨迹，并在批次边界有观测时核对端点。它无法恢复未记录的中间场景，也无法发现采样间隙内的运动。参见[驱动要求](docs/ADAPTER.zh-CN.md#humanoid02)。

## 5. 调度与反馈

1. 每批至多 16,384 字节、32 项、10,000 ms。普通动作或等待各计一项，路径按点数计项。`parallel` 接受 2–4 个动作。等待和路径分段在内的所有时长必须符合时间量子。组耗时取成员时长的最大值，路径耗时取各段之和。
2. **任何动作开始前**，基于同一快照预检整批，检查版本、限制、锁、引用、时间预算和本地可行性。已知违规时整批拒绝。
3. 每组开始前按最新状态复检，各成员同时启动。较早完成的成员保持至组末，逐项验收。不支持同步时拒绝。不得替换部位、丢弃动作、放宽容差或暗中改为串行。
4. 任一失败立即停止发起后续组，保留已经发生的效果。接受批次后签发新快照，即使随后首组失败。按源码顺序报告实测值，重新观察后再规划。
5. 回执含 `request_id`、`before`、`after`、`status`、`elapsed_ms` 和 `reports`。每个已启动动作含从零开始的 `step`、`action`、`goal`、`actual`、`unit`、`error`、`tolerance`、`status`。路径额外报告 `measurements`，含从零开始的 `index`、`actual_m`、`error_m` 与本段 `elapsed_ms`。反馈丢失时实测值和误差用空值，禁止用目标值填充。

| 状态 | 含义 |
| --- | --- |
| `rejected` | 未下发，耗时为零，报告为空。 |
| `succeeded` | 所有动作均已通过验收，等待均已完成。 |
| `failed` | 执行失败或运行时复检失败，可能发生部分运动。 |
| `interrupted` | 环境提前结束、指令更换，或控制方撤销授权。宿主返回已有测量。 |

可选字段 `episode` 单独描述外部任务。`episode.passed` 在终止或截断前为空。箱子入圈时环境可以中断最后一个手部动作。手部动作完成时，外部任务也可能尚未完成。参见 [MCP 操作记录](results/manual/push-805.jsonl)。

### 后续动作组的可选参考点证据

带场景时钟的批次以初始观测为第 0 组的起点。后续的 `reach` 和 `go` 使用引用时，以该组开始时的实测位置为准。宿主可在回执外另存[参考点日志](schemas/reference-log.schema.json)，按执行顺序记录各相关组起始时的绝对 tick 和该组用到的全部不同参考点。更换指令后略去未启动的后续组。等待只推进时间，固定坐标保持不变。

[实现指南](docs/ADAPTER.zh-CN.md#核对动作组开始时目标在哪里)给出核对方式。同一请求重试时保留原始测量，无需重新执行或获取新快照。

### 等待期间的可选测量证据

等待成功说明指定时间已经过去。上层还可以事先选定若干部位和世界坐标系下允许的最大位移。对于有场景时钟、只含等待的批次，另存绑定请求与前后快照的[采样记录](docs/ADAPTER.zh-CN.md#检查等待时有没有漂移)。每个控制周期末记录所有选定部位的位置。连续等待均以批次初始观测为基准，最大欧氏距离小于或等于限值才达标。超出限值仍保留原执行回执。

### 错误

顶层 `error` 有稳定的 `code` 和供人阅读的 `message`，可以附带 `step`、`point`、`target`、`op` 或从 1 开始的 `line`、`column`。调用方根据错误码处理。

| 错误码 | 调用方应对 |
| --- | --- |
| `INPUT`、`PROFILE`、`SYNTAX`、`UNIT`、`RANGE`、`OP` | 修正请求格式、版本、语法或数值。 |
| `BAD_ID`、`ID_CONFLICT`、`STALE` | 确认请求身份，更新观测。 |
| `NO_TARGET`、`UNSUPPORTED`、`DISABLED`、`NO_REFERENCE` | 检查可用部位、动作和当前场景。 |
| `ROLE`、`PLANE`、`BATCH` | 核对引用角色、平面高度和动作是否需要独立成批。 |
| `FRAME`、`DIRECTION`、`AXIS`、`LIMIT`、`TIME_GRID`、`BUDGET`、`CONFLICT` | 在能力边界内修改计划。 |
| `UNREACHABLE`、`OUT_OF_TOLERANCE`、`PATH_DEVIATION` | 重新观察，判断是否适合继续，按剩余量重新规划。 |
| `EPISODE_ENDED`、`TIMEOUT`、`ABORTED`、`FEEDBACK_LOST` | 停止，先确认任务或驱动状态。 |
| `CONTROL_REVOKED` | 控制方已撤销此会话的动作权限。Agent 不得换新 ID 重试或自行重开会话。见[撤销控制权](docs/ADAPTER.zh-CN.md#撤销控制权)。 |

本草案没有规定授权、物理急停、网络取消、持久化恢复或安全认证。机器人本地控制器保留拒绝动作的权力。实现前请读[适配器检查表](docs/ADAPTER.zh-CN.md)。
