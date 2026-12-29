# RCL 语言与执行规范 · 草案 0.1

本文定义文本语法、编译结果和宿主行为。[Humanoid 规格](docs/HUMANOID.md) 定义部位、动作和验收规则。两份文档一起构成 `humanoid/0.1`。文中的“必须”表示互操作要求，“建议”允许实现自行选择。未声明的语法和能力默认拒绝。

## 1. 一次交互

```text
Agent                 RCL 宿主                         机器人适配器
  │ observe() ───────────▶│ 读取部位、状态、可用动作 ──────▶│
  │◀── tree + snapshot ──│◀──────────────────────────────│
  │ check(snapshot, src) ▶│ 编译、检查整批，无副作用          │
  │◀── valid / rejected ─│                                │
  │ run(id, snapshot, src)▶│ 重新预检，按组下发 ────────────▶│ 本地规划与闭环
  │                      │◀── 每组实测与完成状态 ──────────│
  │◀── result ───────────│ 达标才继续，遇错停止              │
  │ observe() ───────────▶│ 获取最新身体树                  │
```

这些是宿主提供的工具，可封装为本地函数或 RPC。一次会话绑定一台机器人、一个授权上下文和一个写入者。模型只提交有限的动作程序。读取新观测、判断任务是否完成、修改程序都发生在批次之间。宿主可以在一次工具调用内部完成预检和执行。

| 工具 | 成功结果 | 约定 |
| --- | --- | --- |
| `observe()` | [能力树](schemas/tree.schema.json)，含 `snapshot` | 只读。快照由宿主签发，调用方当作不透明字符串 |
| `check(snapshot, source)` | `{"status":"valid","planned_ms":950}` | 可选的独立预检。失败返回 `rejected` 和 `error`。不保留资源 |
| `run(request_id, snapshot, source)` | 第 5 节的回执 | 必须自行预检。请求 ID 由调用方分配，匹配 `[A-Za-z0-9_-]{1,64}` |

所有工具都在脚本之外。脚本不能切换设备、授权能力、修改限制、读取文件、发网络请求或直接访问电机。首版不定义网络传输、设备发现或身份认证。

## 2. 文本语法

扩展名 `.rcl`，UTF-8，无 BOM，区分大小写。空格、Tab、CR、LF 和从 `//` 到行尾的注释只允许出现在词法单元之间。换行不终止调用。下列 EBNF 中单引号表示字面量，花括号表示重复零次或多次，方括号表示可选。

```ebnf
program   = 'rcl', '(', '"humanoid/0.1"', ')', chain, { chain } ;
chain     = '.', ( action | parallel | wait ) ;
parallel  = 'parallel', '(', action, ',', action, { ',', action }, ')' ;
wait      = 'wait', '(', duration, ')' ;
action    = path, '.', ( translation | rotation | closure ) ;
path      = name, { '.', name } ;
translation = ( 'move' | 'step' ), '(', direction, ',', length, ',',
              frame, ',', duration, ')' ;
rotation  = 'rotate', '(', axis, ',', angle, ',', frame, ',', duration, ')' ;
closure   = 'curl', '(', fraction, ',', duration, ')' ;
direction = 'forward' | 'back' | 'left' | 'right' | 'up' | 'down' ;
axis      = 'x' | 'y' | 'z' ;
frame     = 'body' | 'hand' ;
length    = decimal, ( 'mm' | 'cm' | 'm' ) ;
angle     = decimal, ( 'deg' | 'rad' ) ;
fraction  = decimal, '%' ;
duration  = digits, 'ms' ;
decimal   = [ '-' ], digits, [ '.', digits ] ;
```

- `name` 匹配 `[a-z][a-z0-9_]*`。`digits` 为 1 到 6 位 ASCII 数字。数值和单位是一个连续词法单元。禁止指数、正号、裸数、NaN 和 Infinity。
- 距离必须大于 0，反方向用方向词表达。旋转角满足 `0 < |angle| ≤ π rad`。闭合度为 0% 到 100%。时长为 1 到 10000 的整数毫秒。还要满足目标能力的限制。
- 最长 16384 字节，每批 1 到 32 项。每个动作或等待各占一项。并行组包含 2 到 4 个动作，不允许嵌套、等待或尾逗号。
- 点号前是部位路径，最后一次调用是动作。路径根 `body` 在子节点路径中省略。使用固定版本，不自动回退。未知路径在能力检查时拒绝。
- 没有变量、循环、表达式、条件、动态求值和隐式单位。更复杂的策略由外层 Agent 或宿主产生下一批动作。

## 3. 编译结果

编译器将源文本转换成 [Program JSON](schemas/program.schema.json)。例如以下两种表示等价。

```rcl
rcl("humanoid/0.1")
  .parallel(head.rotate(z, 15deg, body, 500ms), left.hand.move(up, 8cm, body, 700ms))
  .left.hand.index.curl(35%, 250ms)
```

```json
{
  "profile": "humanoid/0.1",
  "steps": [
    {"do": [
      {"target": "head", "op": "rotate", "axis": "z", "angle_rad": 0.2617993877991494, "frame": "body", "ms": 500},
      {"target": "left.hand", "op": "move", "direction": "up", "distance_m": 0.08, "frame": "body", "ms": 700}
    ]},
    {"do": [
      {"target": "left.hand.index", "op": "curl", "fraction": 0.35, "ms": 250}
    ]}
  ]
}
```

`steps` 按顺序执行。每步只包含 `do` 或 `wait_ms`。单动作编译为长度为 1 的 `do`。等待示例为 `{"wait_ms":200}`。距离转米，角度转弧度，百分数除以 100，时长保留整数毫秒。实现应使用至少双精度的数值精度。

参考宿主的入口只接受源码。若另一个宿主接受外部 JSON，必须拒绝重复键、非有限数值和未知字段，先按 Schema 检查结构，再执行同样的预算、能力和运行时检查。Schema 无法表达所有跨字段限制。

## 4. 执行语义

### 4.1 预检与重放

1. 在会话内先查请求 ID。同一 ID、同一快照和完全相同的源码重试，返回原回执，禁止二次执行。相同 ID 改变内容时返回 `ID_CONFLICT`。不同会话不共享去重记录。
2. 新请求必须提供当前有效的快照。快照过期、设备重连、权限或相关控制状态改变时返回 `STALE`，要求重新观察。已经接受的批次消耗该快照，即使中途失败也必须换发。静态拒绝不消耗快照。
3. 编译整段，检查所有动作的目标、操作、可用状态、参数范围、坐标系、锁和预算。预检以提交时的树为准，不能寄希望于前一步解除后一步的禁用状态。若需要这种转换，应分批观察。
4. 任何预检错误都拒绝整批，零动作下发。检查通过仅表示符合当前声明的能力。开始每组前，适配器必须根据最新状态重检可行性。状态失效或不可测时停止。

### 4.2 调度

- 一组中的动作共享起始采样时刻，目标相对于该时刻的实测状态计算。按组同时启动，不允许暗中改成串行。需要严格同步而控制器无法保证时拒绝该组。
- 每个动作的 `ms` 是期望运动时长。并行组的计划耗时取组内最大值。较早结束的动作须保持完成条件到组末。所有成员都达标后才能进入下一步。不得为追赶时间绕过本地限制。
- `wait(ms)` 是在本地持续监控下延迟下一步，不关闭控制器。计划总时长为各步耗时之和，包含等待，最多 10000 ms。真实耗时另计。真机宿主还必须实施独立超时和失联处置。
- 并行成员分别声明独占的 `locks`。同一路径、祖先与后代冲突，按完整点分段比较。`body` 与一切冲突。例如 `left.hand` 与 `left.hand.index` 冲突。适配器可为耦合部位声明共同的上级锁。
- 任何成员失败时停止发起后续组，正在运行的成员由本地控制器按设备策略安全中止或收尾。保留已发生的物理效果和可获得的报告。禁止隐式回滚、重试、缩小目标、替换部位或放宽容差。

## 5. 回执与错误

`run` 返回终态。下例是一个欠行程的简化数值示例，快照 ID 仅用于展示。

```json
{
  "request_id": "lift", "before": "s7", "after": "s8",
  "status": "failed", "elapsed_ms": 700,
  "reports": [{
    "step": 0,
    "action": {"target": "left.hand", "op": "move", "direction": "up", "distance_m": 0.08, "frame": "body", "ms": 700},
    "goal": [0, 0, 0.08], "actual": [0, 0, 0.072],
    "unit": "m", "error": 0.008, "tolerance": 0.002, "status": "failed"
  }],
  "error": {"code": "OUT_OF_TOLERANCE", "message": "Observe before replanning", "step": 0}
}
```

| 批次状态 | 含义 |
| --- | --- |
| `rejected` | 本次没有执行。报告为空，耗时 0。旧请求携带的 `before` 可能已过期 |
| `succeeded` | 所有动作均以实测结果通过验收，所有等待完成 |
| `failed` | 已接受，执行或复检失败。可能发生部分运动，必须重新观察 |

`before` 为提交的快照，`after` 为生成回执时的快照标识。重放的回执是历史记录。必须通过 `observe()` 获取当前树。`elapsed_ms` 为本地耗时。报告按步骤及源码内的成员顺序排列，步骤从 0 开始，等待占步骤但没有报告。每个已启动动作都应有报告。若中止或丢失反馈，应返回 `status:"failed"`、`actual:null` 和 `error:null`，不得用目标值代替观测。

失败时顶层 `error` 必须含 `code`、`message`，可附 `step`、`target`、`op` 或从 1 开始的 `line`、`column`。按错误码处理，不解析消息文本。

| 错误码 | 调用方处理 |
| --- | --- |
| `SYNTAX` · `UNIT` · `RANGE` · `OP` · `PROFILE` | 修正语法、单位、取值、动作或版本 |
| `BUDGET` · `CONFLICT` | 拆短程序或把冲突动作改成串行 |
| `NO_TARGET` · `UNSUPPORTED` | 缺部位或缺动作。重新选用任务允许的能力 |
| `DISABLED` · `FRAME` · `AXIS` · `DIRECTION` · `LIMIT` | 读能力及禁用原因，检查参考系与边界 |
| `BAD_ID` · `ID_CONFLICT` · `STALE` | 检查请求身份和最新观测。结果不明时先查原请求 |
| `OUT_OF_TOLERANCE` | 已运动但超差。先取新观测，检查环境和剩余目标 |
| `UNREACHABLE` · `TIMEOUT` · `FEEDBACK_LOST` · `ABORTED` | 适配器拒绝、超时、反馈丢失或中止。按设备策略处置，禁止自动重放 |

## 6. 范围与参考

`0.1` 定义短批次的同步终态接口。参考实现是单写者、内存去重、虚拟时间。断电后的结果确认、实时进度流、远程取消协议、场景物体树、接触力和抓取效果留给后续规范。接入真机前还需满足 [本地控制要求](docs/HUMANOID.md#真机适配边界)。

设计借鉴了 [WAI-ARIA 的角色、状态与属性](https://www.w3.org/TR/wai-aria-1.2/) 和 [ROS 2 Actions 的目标、反馈与结果](https://design.ros2.org/articles/actions.html)。RCL 的字段、动作与执行规则由本草案定义，不依赖特定中间件。
