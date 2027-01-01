# 接触操作与移动机器人

[English](CONTACT.md) · **简体中文** · [核心规范](../SPEC.zh-CN.md) · [简写语法](COMPACT.zh-CN.md) · [适配指南](ADAPTER.zh-CN.md)

这些能力在开发分支中按需启用。一个元动作应该有能测量的结束条件。动作回执告诉 RUA 设备做到了什么。用户的任务是否完成，还要看下一次观测。

| 观测 | 调用 | 适配器如何验收 |
| --- | --- | --- |
| 箱子和目标在同一平面 | `left.hand.sweep(box,goal)` | 测量三个途经点和工具终点 |
| 夹爪位于物体上方 | `tool.approach(block)` | 先验收上方的预备点，再验收观测到的物体中心 |
| 夹爪已张开并对准物体 | `tool.gripper.clamp()` | 闭合期间，开口在非零范围内保持稳定 |
| 走廊里有已登记的路标 | `body.go(a)` | 测量机体原点的平面位置 |

## 发现和预检

这些可选接口的完整用例见 [RUA 的实验结果和回放](../integrations/rua/contact/README.zh-CN.md)。

读取同一快照的 `observe` 和 `catalog`。设备应省略不支持的能力。调用方要区分 `UNSUPPORTED`、`DISABLED` 和 `NO_TARGET`。将模型原始简写交给 `check`，打开 `preview=true`，核对坐标、时长、资源锁和剩余预算。快照过期后，依赖它的几何计算也失效。在两次观测上运行同一句程序，可能得到两条不同的轨迹。

```rclc
left.hand.sweep(box,goal)
```

[H1Hand 标定文件](../examples/sim/sweep-h1hand.json)和 [H1 标定文件](../examples/sim/sweep-h1.json)是两份独立的试验配置。普通仿真默认不声明推扫能力。指定与机型匹配的配置后，可在不移动机器人的情况下检查路径。

```bash
bash scripts/setup-sim.sh
.venv/bin/python -m rcl.sim check examples/sim/sweep.rclc --task push --robot h1hand --seed 9004 --syntax compact/0.4 --preview --sweep-calibration examples/sim/sweep-h1hand.json
.venv/bin/python -m rcl.sim check examples/sim/sweep.rclc --task push --robot h1 --seed 9004 --syntax compact/0.4 --preview --sweep-calibration examples/sim/sweep-h1.json
```

## 把有标定的动作展开成路径

下面两个调用都要求对应部位已启用 `path`，且在该能力下声明相应配置。展开结果为 Core 的世界坐标路径，逐段指定时间，沿用原有资源锁和工作空间。目录用 `timing="fixed"` 声明固定时长，`ms` 是各段时长之和。调用方可以省略时长，显式填写时必须与总和一致，否则返回 `LIMIT`。展开后的每个点都要计入每批项数。任何点或时长不合法，整批拒绝。每尝试一个点就测量一次，途经点误差超过 `max_via_error_m` 时停止。最终按 `tolerance_m` 验收。

### 接近物体

在 `path.approach` 中声明正的 `clearance_m` 和两个 `segments_ms`。执行 `tool.approach(p)` 时，预检先读取当前快照中的 `p`。第一段到 `p + [0,0,clearance_m]`，第二段下降到 `p`。即使同一批的前一个动作移动了物体，预检确定的两点仍保持不变。每段都从当时实测的位置出发。是否开合夹爪由 RUA 决定。上方预备点只能规定路径形状，全程是否有障碍仍需单独检查。

### 水平推扫

部位同时需要 `path.sweep` 和 `scene.sites` 中的实测控制点。[参考实现](../rcl/sweep.py)使用下面的配置，单位为米和毫秒。

```json
{
  "approach_m": 0.08,
  "stop_m": 0.05,
  "lift_m": 0.10,
  "offset_m": [0, 0, 0],
  "plane_tolerance_m": 0.012,
  "segments_ms": [160, 360, 160, 480]
}
```

这是仿真 Fetch 推块时的标定，动作共 1,160 毫秒。每段时长都是与控制周期对齐的正整数，不低于 `min_segment_ms`。点数和总时长遵守 `path` 的限制。要求 `approach_m > stop_m ≥ 0`、抬升为正、平面容差非负、所有数值有限。可选的 `route` 默认为 `over`。

1. 按顺序读取 `object` 和 `target`。引用缺失、角色错误、高差超过 `plane_tolerance_m`、水平间距小于一微米分别返回 `NO_REFERENCE`、`ROLE`、`PLANE`、`DIRECTION`。
2. 令 `u` 为从物体指向目标的水平单位向量。后方点的平面坐标等于物体坐标加上标定偏移，再减去 `approach_m × u`。终点等于目标坐标加偏移，再减去 `stop_m × u`。工作高度为物体 Z 加偏移 Z。
3. 取当下控制点的 Z 与工作高度加 `lift_m` 的较大者为上方高度。`over` 的第一点位于当前工具正上方。`flank` 从后方点沿垂直于推扫方向、朝向工具一侧的方向偏移 `approach_m`，并使用上方高度。工具正好在中线上时选取 `[-u_y,u_x]`。
4. 第二点到达后方点上空，第三点下降到工作高度，第四点保持工作高度水平移到终点。每个坐标以毫米为单位保留六位小数，正好居中时取偶数。
5. 目录声明 `batch="alone"`。同批混入其他动作或并行执行时返回 `BATCH`。执行后，RUA 可以观察物体的新位置、使用新请求 ID 再推一次。推扫本身不做自动重试、摩擦力估计或任务判分。

## 分开测量闭合度和夹爪受阻

能报告两指物理开口的机械臂可选用 `contact_arm/0.2`。原有 `curl_pct` 仍表示位置目标。夹住方块时，夹爪可能无法闭合到 100%，按位置判定失败是合理的。`clamp()` 验收的是另一种效果。

```rclc
tool.gripper.curl_pct(0)
tool.approach(block)
tool.gripper.clamp()
```

这段程序到夹紧为止。观察新画面、开口和物体位置后再决定是否抬升。例如 `tool.move_mm(up,100)` 请求工具上移 100 毫米，还要确认物体也跟着移动。机械卡滞同样可能满足开口条件。[Fetch 实验](../integrations/rua/contact/PROTOCOL.md)另外核对双指实际接触、抬升和最终保持或释放。

- 使用 `role="gripper"` 节点和 `state.gap_m`。`clamp` 声明锁、时长范围、`min_gap_m`、`max_gap_m`、`max_drift_m` 和 `settle_ms`。要求 `0 < min_gap_m < max_gap_m`，且 `0 ≤ max_drift_m < max_gap_m − min_gap_m`。稳定期必须为正、按周期对齐，且不能长于 `min_ms`。
- 标准写法 `tool.gripper.clamp(200ms)` 要求在当前位置按设备本地限制闭合。保持这条夹爪指令，直到收到新的夹爪指令或本地停止。具体控制和约束由适配器实现。动作必须和所在动作组同时结束。参考驱动不会自行抬升或搬运。
- 闭合开始和每个控制周期结束时各记录一次开口。读数必须有限且非负。首尾两次必须和相应能力树的 `gap_m` 相同。[适配器](../rcl/adapter.py)保存 `gap_samples_m`，从末尾倒推最长连续区间，要求所有读数都在开口范围内，且**整个区间的极差**不超过漂移上限。区间内有 `k` 个样本时，稳定时长为 `max(0,k−1) × tick_ms`。
- 回执的 `unit="ms"`，目标是 `settle_ms`，实测值为连续稳定时长，误差是 `max(0,goal−actual)`，容差为零。未达标时以 `OUT_OF_TOLERANCE` 停止这一批。反馈缺失或不一致时以 `FEEDBACK_LOST` 停用会话。

## 用机体原点验收移动

绑定 `mobile/0.2`，根节点 `body` 持有 `body` 锁。`scene.sites.body.position_m` 与 `scene.body_origin_m` 使用同一实测位置。人形机器人参考骨盆，轮式平台可以选用经过定位的底盘中心。行走和底盘控制器由设备自行选择。这个规格只定义一次移动，路径选择仍由调用方负责。

```rclc
body.go(a)
```

命名路标要求 `role="target"`，动作组开始时取路标的 XY。`body.go_mm(3000,0)` 使用世界坐标系的毫米值。标准语法分别为 `body.go(a,6000ms)` 和 `body.go(3m,0m,world,6000ms)`。编译结果在 `ref` 与 `xy_m` 中二选一。能力必须声明 `world` 坐标系、二维 `low_xy_m` 和 `high_xy_m` 边界以及正的 `tolerance_m`。矩形外的目标一律拒绝，设备本地仍须检查可行性。

动作组结束时，返回实测的世界坐标 XY，必须等于新观测的 `scene.body_origin_m[:2]`，按米计算欧氏距离。此处只验收平面位置。朝向、高度、碰墙、经过的路标和停稳时长应单独测量。[迷宫驱动](../integrations/rua/navigation/maze.py)读取骨盆位置、速度和实测的手部偏移，修正本地运控策略跟踪的手部目标。每次去哪一个路标由调用方选择。

## 通过 MCP 操作

先安装[本地模型运行环境](../integrations/rua/README.zh-CN.md)和要使用的仿真器。下面的命令从仓库根目录运行。第一条调用仅预检，`--execute` 允许仿真执行。每次指定一个新的输出目录。要使用本地权重，可加 `--model /path/to/pinned/checkpoint`。[文件摘要](../integrations/rua/contact/operator.sha256)记录了实验使用的模型文件。

```bash
bash scripts/setup-sim.sh
bash scripts/setup-rua.sh --model
bash scripts/setup-contact.sh
.venv/bin/python -m examples.contact --task push --seed 9004 "Push box to goal with the left hand."
.venv/bin/python -m examples.contact --task fetch-pick --seed 9701 --execute --out runs/pick-demo "Pick up block, bring it to goal, put it down and release it."
.venv/bin/python -m examples.contact --task maze --seed 11006 --execute --out runs/maze-demo "Visit blue, red and yellow in that order. Avoid walls. Stay at the last marker until time expires."
```

[客户端](../examples/contact.py)保存模型原始文本、观测、相机摘要、预览和回执。它会因请求被拒绝、决策预算耗尽或回合结束而停止。对自定义指令，请结合最后一次观测核对结果。正式实验另有评分和回放工具。现有 MCP 客户端可直接使用 [scripts/rcl-mcp](../scripts/rcl-mcp)，参数为 `maze --seed 11006`、`fetch-pick --seed 9701`、`fetch-push --seed 9701` 或 `fetch-slide --seed 9701`。原有人形仿真服务支持 `--task push --camera --sweep-calibration examples/sim/sweep-h1hand.json`。所有示例均在本地仿真中执行。

批量重放 HumanoidBench 时建议使用[仿真进程池](../integrations/rua/sim_pool.py)，每个作业最多创建一个环境。在这套固定版本的 Linux 环境中，反复创建 H1Hand 后，即使关闭环境，底层仍会保留部分网格文件句柄。进程池会定期更换工作进程，文件句柄上限较低时会更频繁地更换。仿真器和物理核验规则保持原样。

## 跨多次观察的路线

当 `mobile/0.2` 设备已启用 `body.go`，并且 RUA 客户端实现了[路线检查](../rcl/route.py)，客户端可以提供 `body.route(b,c,a)`。这里的字母只是示例，实际编号从画面和当前能力树读取。该调用单独使用，按行走顺序接受 2 到 8 个不加引号的目标编号。服务端仍接收普通简写指令。未实现路线功能的客户端可以逐段发送。

1. 先调用 `prepare(raw, tree)`，在起步前检查全部编号、目标角色、XY 范围和时长。每段使用当前 `go` 的默认时长。总时长超过剩余时间，或段数超过客户端剩余下发次数时，拒绝整条路线。
2. 用 `plan.next_call(tree, receipts)` 取得下一条普通简写指令。每段用当前快照和独立请求 ID 预览、预检、运行，遵守单批时限。传输超时只能重试完全相同的请求。记录回执，重新观察并核对快照，再继续下一段。
3. 遇到错误、设备约束变化、路标变化、快照过期、时钟不符或未到达，就停止。已经走过的路不会回滚。把新画面和能力树交给 RUA 重做计划。宿主不代选路线、不补动作，也不会自动等待到结束。

下面通过 [MCP 客户端](../examples/route_client.py) 预览路线。加 `--execute` 才会推进仿真。

```bash
.venv/bin/python -m examples.contact --task maze --seed 11107 --route "Walk to the blue, red and yellow markers in order. Stay at the last until time expires."
```

可选客户端参数 `--route-hold` 额外提供 `body.route_hold(b,c,a)`。只有启用这个写法时，才给 `prepare` 传 `allow_hold=True`。这条指令明确要求在**核验最后一次到达**后再执行一次 `wait_ms(N)`。用当前有限时长扣除行走时间得到 `N`，必须在 1 到 10,000 毫秒内并对齐设备时钟。20 秒迷宫的预览列出 3 次各 6 秒的移动和 1 次 2 秒的等待，共占 4 个名额。某段没走到就不会等待。等待回执只证明执行时长，是否保持在终点范围内仍要单独测量。

## 抓取和放置

`contact_arm/0.2` 的工具节点可选填 `handling`，用已有动作组合出两种简写，每条单独占一批。例如，执行 `tool.pick(block)` 后，重新观察物块、夹爪开口和工具中心。确认夹对了物体，再用 `tool.place(goal)` 搬到放置点并松开。如果需要在空中目标保持夹紧，用 `tool.reach(goal)`。

```json
{
  "gripper": "tool.gripper",
  "lift_mm": 100,
  "delivery": "approach",
  "retreat_mm": 100,
  "capture_m": 0.022
}
```

- 适配器应提供工具中心的世界坐标、能竖直上移的 `move`、`path.approach`，以及具备实测开口、完全张开的 `curl` 和 `clamp` 的下属夹爪。直达式放置还要支持 `reach`。机体上方与世界上方一致、所需动作都启用时才声明此功能。抬升和退开用整数毫米标定，夹取时工具中心与物体中心的距离用米标定。
- 开口在夹紧标定区间之外时，`pick(object)` 依次完全张开、从上方接近、夹紧、抬升。开口落在区间内，且工具中心 `capture_m` 以内恰好有一个物体中心时，提供 `place(target)`，按配置执行 `reach` 或 `approach`，张开，最后按正值 `retreat_mm` 向上退开。开口受阻且无法唯一定位物体时，两种组合都停用。应用还要独立判断物体身份、支撑、净空和放置条件。物体可能滑脱，异物也可能卡住夹爪。
- 目录的 `sequence` 项列出展开后的有序核心动作 `steps`、资源锁并集、`batch="alone"`、`timing="fixed"` 和总时长。核心操作码保持不变。[编译器](../rcl/handling.py)先展开，再预检时间、角色和工作空间。预检失败时不启动。运行中实测失败会阻止后续动作，已完成的动作保留。需另外确认是否抓稳、任务是否完成。

Fetch 的短方案使用 `delivery="reach"`、`retreat_mm=0`，抓取 1,240 毫秒，放置 680 毫秒，能在 2,000 毫秒的回合内完成。[双物体工作台](../integrations/rua/tabletop/PROTOCOL.md)使用上面的较长方案。这些时长只针对相应仿真器。

## 人形推箱时选择用哪只手

HumanoidBench 另有双手到达控制器。选用 [H1Hand](../examples/sim/hands-h1hand.json) 或 [H1](../examples/sim/hands-h1.json) 的双手参数后，两只手都能调用到达、平移和推扫，仍然共用 `body` 锁。选中的手执行路径，另一只手以固定世界点待机。待机点取正 Y，右手待机时镜像到负 Y。途经点和终点均读取执行动作的那只手。回合记录分别统计左、右手接触的控制周期数，并给出两者并集。

```bash
.venv/bin/python -m rcl.sim check examples/sim/right-sweep.rclc --task push --robot h1hand --seed 9000 --syntax compact/0.4 --two-hands examples/sim/hands-h1hand.json --preview
scripts/rcl-mcp --task push --robot h1hand --seed 9000 --two-hands examples/sim/hands-h1hand.json --camera
```

把 `check` 改成 `run` 并去掉 `--preview` 即可本地执行。单手与双手参数文件分别绑定控制器，机型或控制器不匹配会被拒绝。[推扫参数搜索](../integrations/rua/contact/hands_calibration.py)和[待机点对照](../integrations/rua/contact/parking.py)使用固定 RCL 程序，只衡量设备表现。

## 跨多次观察搬运物体

实验性[搬运客户端](../rcl/transfer.py)允许 RUA 在一行里写一至三对物体和目标。以 `tool.transfer(a,spare,b,home_a,a,home_b)` 为例，先将 a 放到备用垫，再将 b 搬到 a 的原位，最后将 a 搬到 b 的原位。RUA 明确选择每个 ID 和顺序，设备只收到六条普通 compact 请求。Core 指令集保持不变。客户端不会自动选手、循环、后台移动或追加等待。

- 工具需要声明并标定 `handling`，且时钟有明确期限。用 `rcl.transfer` 的 `prepare(source, tree, slots=remaining)` 校验所有 ID、角色和按当前几何展开的动作，提前核对总时长和每对两个派发名额。ID 可用裸名字，设备声明 `quoted_names` 时也可加双引号。不允许嵌套调用、缺失参数或追加其他行。`plan.preview()` 给出顺序、各段时长和总时长。静态预览无法预知后续观察和设备预检结果。
- 调用 `plan.next_call(tree)` 取得一条源码，带最新快照和独立请求 ID 预检并执行。重新观察后用 `plan.advance(tree, receipt, after)` 返回的新对象替换原计划，直到下一条为 `None`。[MCP 示例](../examples/transfer_client.py)用 `dispatch` 依次发出检查、运行、观察请求，并核对请求 ID。应用管理连接，缺少回执就停止。
- 每段开始前，若有其他物体中心进入目标的 `capture_m` 半径就停止。堆叠点在对应搬运开始时重新解析，每段内目标漂移超过 `capture_m` 也会停止。核对设备能力、时钟、快照、展开后的动作和成功回执，包括途经点与夹爪采样。夹起后，要在受阻的夹爪附近只观察到指定物体，且实测升高至少为标定提升量的一半。放置后，夹爪要在张开容差内，间隙大于夹紧区间上限，且物体中心距目标不超过 `capture_m`。这些观测条件不能证明物理接触、支撑、避碰或整项任务成功。
- 中途失败时已经发生的动作保留。客户端不会猜下一个目标、续跑过期计划、撤销释放或自动补动作。把实际结果和当前画面交还 RUA，并独立判定任务结果。

[双物体实验](../integrations/rua/tabletop/PROTOCOL.md)在同一仿真器里提供三种操作方式。`--transfer separate` 分别选择夹起和放置，`--transfer pair` 一次搬运一个物体，`--transfer plan` 一次最多安排三次搬运。默认只预览并检查当前能执行的第一段，加 `--execute` 才会推进仿真。

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12864 --transfer plan "Swap the two cubes. Start with the blue cube. Release it on spare before moving the other cube. Finish open and clear."
```

## 编写逐步检查的多行脚本

可选的[搬运脚本](../rcl/script.py)运行在 RUA 客户端。机器人收到的仍是一次一段的普通 compact 请求。下面的例子先把 a 放到基座上，再使用重新观测到的 `top_a` 位置。

```text
tool.pick(a)
tool.place(a,base)
wait_ms(400)
tool.transfer(b,top_a)
wait_remaining()
```

同一工具最多连续搬运三次。每次可以写成紧邻的 `pick(object)` 与 `place(target)` 或 `place(object,target)` 两行，也可以直接写为 `transfer`。`place` 显式指定的物体须与前一行一致，夹起后还要用实测数据核对。双参数 `place` 仅用于客户端脚本。单行 `transfer` 可包含多对参数。每次完整搬运后最多追加一条等待。`wait_remaining()` 只能写在末尾或单独使用，请求等待恰好剩余的时间，时长须为正并能装入一次普通等待。每次夹起、放置、等待都占派发名额。`wait_ms` 的字面时长绝不自动缩短。

用 `rcl.script.prepare` 做静态预览，通过 `rcl.script.dispatch` 逐步检查、运行并重新观察。任何一行语法、范围、配对、时间网格或当前几何展开不合法，整段源码都会被拒绝。后续每段仍要由驱动按最新观测单独预检。失败即停止后续派发，包括结尾的等待。普通单行 compact 源码保持原有行为。实验中只有 `--transfer lines`、`--transfer stages` 和 `--transfer moves` 启用这些额外语法，后两种会把写法解释给操作模型。

## 随其他物体移动的目标点

世界坐标目标点可声明 `"anchor":{"object":"a","offset_m":[0,0,0.05]}`。其 `position_m` 必须等于所引物体的实测中心加上沿世界坐标轴的偏移，误差不超过一微米。只有目标点能带锚点，所引对象必须存在且角色为 `object`。引用缺失、连续嵌套或几何不符都会被拒绝。驱动在每次观察时重新计算目标点。方块的初始位置等固定点无需声明锚点。

若 `top_a` 跟随 a，RUA 可以请求 `tool.transfer(a,base,b,top_a)`。若 `top_b` 跟随 b，而计划要求把 b 放在 `top_b` 上，即使这个错误在最后一对参数里，也会在开始动作前返回 `SELF_REFERENCE`。单独调用 `place` 时也会根据观测到的负载检查这条规则。名称本身不代表依赖关系。没有这些元数据的设备仍要检查目标漂移和执行后的实测结果。

## 按观测属性或堆叠关系选择目标

可选的[引用客户端](../rcl/references.py)允许场景条目带有 `tags`，即由 1 至 16 个互异标识符组成的数组，每个最长 48 个字符。驱动只发布测得或已注册的属性。无法确定时省略标签。标签仅用于描述，不授予动作能力。物体移动时保留稳定 ID，注册关系改变时重新观察。

- 搬运行中的 `on(a)` 表示锚定在 a 正上方的唯一目标点，要求 X、Y 偏移均为零且 Z 偏移为正。这个查询只解析位置，物体能否得到支撑需要另外检查。
- 启用标签选择时，物体参数中的 `@red` 选择唯一带红色标签的物体，目标参数中的同名标签选择唯一的红色目标。`on(@red)` 先解析物体。匹配不到返回 `NO_REFERENCE`，匹配多个返回 `AMBIGUOUS`。角色错误或自引用都会在运动前被拒绝。每对参数及其顺序仍由 RUA 给出。
- 用 `rcl.references.bind(source, tree, tags=True)` 查看具体 ID。`dispatch` 按当前快照绑定，再将结果交给搬运脚本执行。保留原文、绑定结果、预检和回执。计划执行中任一已注册的标签集合或锚点发生改变都会停止，不能在运动过程中切换到新匹配的对象。

例如，若红色、蓝色各对应一个物体，设备还发布了红块上方的目标点和固定的 `base`，下面这段程序会将蓝块叠在红块上。

```text
tool.transfer(@red,base,@blue,on(@red))
wait_remaining()
```

[仿真适配器](../integrations/rua/tabletop/registration.py)从 RUA 看到的初始画面中，在注册点附近取 21 × 21 像素。当一个通道比另外两个通道分别至少高 80 个灰度级的像素超过半数时，才标对应原色。这个例子假设整局物体 ID 一直可追踪且表面颜色不变。`linked` 提供 `on`，`attributes` 额外显示标签，`aliases` 还允许 RUA 使用标签选择器。

```bash
.venv/bin/python -m examples.contact --task table-stack --seed 12832 --transfer aliases "Stack both cubes on the white base, red first. Finish open and clear."
```

## 追踪会变化的路标

有的任务要求到达指定**位置**，有的任务要求追踪可能移到别处的**标志**。RUA 要明确选择跟随的对象。

| RUA 写出的程序 | 何时确定目标 | 标志换到另一个位置后 |
| --- | --- | --- |
| `body.route(b,a,e)` | 在初始快照中固定字母 ID | 任何引用的路标发生变化，包括已登记的标签变化，都停止计划 |
| `body.visit(@red,@pink,@blue)` | 在每一段开始时查找唯一目标 | **后续路段**按当时的标志走。若**当前路段**的标志在途中换了位置，停在本段结束处 |

可选的 [visit 客户端](../rcl/visit.py)接受一到八个 `@标签`，要求启用 `body.go`、剩余时间有限，每段至少保留一个下发名额。结束后若需等待，要另行下令。开始前检查所有选择器、角色、范围和时长。每个标签必须对应唯一目标，负载上的同名标签不参与匹配。预览返回 `initial_calls` 和 `binding="per_leg"`，只固定下一段的实际调用。该用法不接受裸字母。

用 `visit.prepare(source, tree, slots=N)` 预览，或把 `visit.dispatch` 接到[普通 MCP 调用循环](../examples/route_client.py)。每段都单独检查并执行一次 `body.go(id)`，随后重新观测，留下原选择器和实际调用。回执、快照、底盘能力、目标几何、实际用时和实测到达位置都要一致。目标 ID 和各自的坐标必须保持不变，只有后续的标签查询可以指向另一个目标。标签消失或匹配多个目标时中断，已走过的路保留。该机制无法在单段动作中途重规划，也不提供避障或真机安全保证。

[岔路仿真](../integrations/rua/navigation/junction.py)在 12 秒时切换路标颜色。下例的情形 1 中，蓝灯从 `e` 转到 `d`。驱动对相机当前帧中每个注册 ID 的圆环取八个样本，至少六个一致才给出颜色。改为 `--variant 0` 保持原色，`--variant 2` 则指向第三个出口。第二条命令用原版机械臂试验[经过复核的 Fetch 菜单](../integrations/rua/contact/refinement.py)。两条命令默认只预览，加 `--execute` 才允许模型在仿真里运动。模型实际生成的程序可能与示例不同。

```bash
.venv/bin/python -m examples.contact --task junction --seed 30000 --variant 1 "Walk to the red, then the pink, then the blue sign in order. Allow 6 s per leg. The signs may change color at 12 s. Use the color visible then for the last leg. Avoid the walls. Stay at the last sign until time expires."
.venv/bin/python -m examples.contact --task fetch-pick --seed 16002 --reviewed "Pick up block and bring it to goal."
```

## 预演多次放置的结果

`rcl.projection.project(source, tree, slots=9, tags=False)` 可以离线检查[完整的搬运脚本](../rcl/projection.py)。先沿用脚本原有的引用、计时和搬运检查，再复制物体坐标，假设每次都能准确放到目标点。带 `anchor` 的点跟随所属物体更新，其他目标点固定。

每一步记录 `from_m`、`to_m` 和 `near_before`。如果负载当前位置距目标不超过设备的捕获半径，就标记 `already_near`。有时需要原地重新抓取，所以这只作提醒。若预演发现后续目标被占用，会列出 `occupied_by`，并令 `projected_m` 为 `null`。第一步遇到占用时仍由原抓取检查拒绝执行。预演顺利结束时，`projected_m` 给出假设的物体终点坐标，单位是米。预演假定精确释放且没有其他运动，无法保证支撑、稳定或避障。预演结果不能用来授权运动，也不会改写程序或观测。

[复核示例](../integrations/rua/tabletop/drafts.py)中，`--transfer reread` 让模型重新阅读自己尚未执行的草稿，`--transfer project` 还会展示预演结果。草稿都占用一个名额。只有加上 `--execute` 且模型再次输出完整可执行的程序后，机械臂才可能运动。下例会在第一次预演后停止。

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12864 --transfer project "Exchange the two cubes. Start with red. Put it on spare and release before moving the other cube. Finish with jaws open, clear of both cubes."
```

### 查看每个物体最后一次放置

在双方块场景的初始观测下，交换位置需要搬运三次。最后两次放置中不再包含临时放置点。

```python
from rcl import projection

source = "tool.transfer(a,base,b,home_a,a,home_b)\nwait_remaining()"
view = projection.final_releases(source, tree, slots=7)
assert view["first_pick"] == "a" and view["transfers"] == 3
assert [(s["pair"], s["load"], s["to"]) for s in view["releases"]] == [
    (1, "b", "home_a"), (2, "a", "home_b")
]
assert view["no_transfer_for"] == []
```

`final_releases` 是客户端只读查询，`slots` 和 `tags` 的用法与 `project` 相同。它检查完整投影，包括后续步骤的阻挡，失败时抛出 `RCLError`。结果用 `snapshot` 和绑定为具体 ID 的 `bound` 脚本标识计划。观测改变后重新计算。

- `transfers` 统计全部搬运对，同一个物体多次搬运会分别计数。`pair` 从零起算，忽略等待。列表按各物体最后一次搬运的先后排序。仅等待时 `first_pick` 为 `None`，放置列表为空。
- `no_transfer_for` 列出程序未抓取的物体 ID。它们仍可能因接触而移动。只写一对搬运参数可以是合法程序，但可能漏掉指令中的其他物体。不要自行补齐动作。
- `shared_tags` 列出物体与目标点共有的标签，按字典序排序。固定目标点的 `at_start_of` 列出起始中心与其完全重合的所有物体。正上方锚点提供 `above` 和 `dz_m`，其他锚点提供 `anchor` 和 `offset_m`。两类锚点的 `anchor_shift_m` 均表示放置时到计划结束时目标点的投影位移。即使为零也无法证明支撑稳定。

[放置回查](../results/rua/tabletop/releases.csv)将查询结果与有序下发回执核对。3,072 条历史首答中，919 条已被拒绝，2,153 条已执行脚本与回执全部一致。其中 29 条没有搬运某个物体，44 条重复搬运同一物体。964 条的最终目的地 ID 与参考答案一致，其中仍有 52 条首件顺序错误且未通过。应保留顺序核验和独立的运动评分。运行 `python3 -m integrations.rua.tabletop.expectation_audit --releases --check` 可复现。

### 核对预期的最终落点

把目标落点和为此提出的程序分开保存。可选的[落点检查客户端](../rcl/expect.py)能在发出第一次抓取前识别只写了一半的交换操作。

```python
from rcl import expect

goal = "tool.expect(a,home_b,b,home_a)"
proposal = "tool.transfer(a,base,b,home_a,a,home_b)\nwait_remaining()"
effect = expect.preview(goal, proposal, tree, slots=7)
requests = expect.dispatch(goal, proposal, tree, 7, "exchange")
```

在同一个搬运工具上声明一到三对 `object,target`，物体和目标各自不能重复。ID 以开头的观测树为准，`tags=True` 可用无歧义的 `@tag`，`on(x)` 目标跟随锚点。声明只保存在客户端，不占用动作槽位，也不授予权限。程序仍需正常逐步派发、核验回执。修改方案时保留调用方给出的目标。指令或起始观测改变后应重新确认。

从程序里删去 `a,home_b`，a 就留在临时垫上。`PROJECTED_GOAL` 会在发出请求前指出第一对未满足的落点。执行成功后，客户端用最后一次观测复核所有落点，有等待时也会等到等待结束。目标的捕获半径内只能有指定物体。最终不符时，返回 `failed` 和 `GOAL`，保留已执行步骤。设备不兼容或固定目标移位可能返回 `STALE`。客户端不会自行补步、撤销动作或重放失败请求。

[回顾性复核](../results/rua/tabletop/expectations.csv)给[同一桌面实验](../results/rua/tabletop/shared.csv)的提案提供了**已知正确的最终落点**。960 个首轮提案中原本有 80 个未通过预检。新检查可在其余 880 个中拦下 588 个，保留全部 278 个完整通过的样例。还有 14 个落点正确但任务未通过。仅凭落点无法核验顺序、抓取经过或稳定性。这项检查不给 Agent 加分。复核命令为 `python3 -m integrations.rua.tabletop.expectation_audit --check`。

### 指定先拿哪个物体

有先后要求时，可在终点声明之后单独写一行 `expect_first`。终点列表里的排列顺序仍不表示动作顺序。

```python
goal = "tool.expect(a,home_b,b,home_a)\ntool.expect_first(@red)"
effect = expect.preview(goal, proposal, tree, slots=7, tags=True)
requests = expect.dispatch(goal, proposal, tree, 7, "exchange", tags=True)
```

在同一个工具上指定一个物体。客户端在起始观测上一次性绑定 ID 或标签。标签缺失或有歧义时拒绝请求，不可根据场景点的顺序猜 ID。先检查投影终点，然后检查第一次抓取。首件错误或没有抓取时，以 `FIRST_PICK` 拒绝，绝不代替操作方调整搬运顺序。需要同时保留声明和拟执行的脚本。这项检查只验证指令顺序，不能证明真实接触、后续抓取顺序或中途经过了哪些点。

[3,072 条历史首轮回复](../results/rua/tabletop/pickups.csv)中，919 条原本就未通过预检。由**复核程序提供标准答案**后，终点检查额外拦下 1,189 条，首件检查再拦下 52 条。原先 912 条首轮完整成功记录全部保留。新增的 52 条拒绝都来自去除了颜色标签的灰度对照组。正常彩色观测下没有新增拒绝。复核程序知道目标物体的 ID，操作方从灰度画面未必能确定。这里只验证约束，不计入 Agent 成绩。复核命令为 `python3 -m integrations.rua.tabletop.expectation_audit --pickups --check`。

### 核对完整抓取顺序

可单独使用 `tool.expect_pickups(...)`，也可在 `tool.expect(...)` 的下一行用它替代 `expect_first`。按顺序列出零到三个物体 ID 或唯一标签，重复抓取同一块需要重复列出。等待不计入抓取。空序列只接受不抓取的程序，客户端不会自动补等待。

```python
from rcl import expect, resume

order = "tool.expect_pickups(a,b,a)"
goal = "tool.expect(a,home_b,b,home_a)\n" + order
proposal = "tool.transfer(a,spare,b,home_a,a,home_b)\nwait_remaining()"
view = expect.preview(goal, proposal, tree, slots=7)
assert view["pickups"] == ["a", "b", "a"]
```

续做时使用释放后的观测和已核实的首次搬运上下文。

```python
keep = dict(context, pickups="tool.expect_pickups()")
options = resume.offer(released, slots, **keep)
assert all(option.call == "wait_remaining()" for option in options)
```

若脚本不符，客户端在发出任何传输请求前返回 `PICKUP_ORDER`，附已解析的 `expected` 和 `actual` 列表。顺序只约束计划抓取的物体。指定落点时请同时使用 `expect`。是否接触、移位或完成，需要另查回执和观测。程序中断时 `pickups` 仍描述原计划。

[续做](../rcl/resume.py)时只列已核实释放之后的抓取。显示选项和调用 `resume.dispatch` 时都要保留同一份 `pickups` 参数。筛选只会缩小原菜单。选中不匹配的动作会返回 `NO_CHOICE`，即使该动作此前可用。菜单为空就停止规划本段。客户端继续检查原观测、设备和剩余次数，标签开关沿用原菜单。

```bash
.venv/bin/python -m examples.contact \
  'Move the blue cube onto the white base. Release and retreat.' \
  --task table-shared --seed 63104 --transfer delivery --model "$MODEL" \
  --after-release 'Leave both objects where they are.' \
  --after-pickups 'tool.expect_pickups()' --execute
```

可选的命令行约束由调用者提供。客户端在打开场景之前检查语法，保持首次模型输入不变。释放后才解析对象、筛选可见调用并复核模型回复。如果无法解析引用或没有匹配选项，首次搬运完成后会返回 `continuation_error`。该检查不能授予或撤销控制权。需要阻止包括等待在内的所有新动作组时，请使用[所有者撤权](ADAPTER.zh-CN.md#撤销控制权)。

### 检查抓取上方空间

开发样本 12858 先把 b 放在 a 上，接着又试图从下方抽走 a，结果夹爪同时提起了两块。对于从上向下接近的夹爪，可以在 `handling` 里声明 `"pickup_column": {"radius_m": 0.04, "height_m": 0.125}`。这组尺寸只用于当前仿真。不同设备要在场景坐标系里分别标定半径和高度，数值都必须为正。几何假设不成立时省略该字段。

- 对于 `pick(x)`，[抓取编译器](../rcl/handling.py)检查其余实测 `object` 中心。水平距离不超过半径、Z 坐标相对 x 的增量在零到高度之间时拒绝抓取，包含边界。目标点不参与阻挡判断。`BLOCKED` 返回 `target` 和排序后的 `blocked_by` 标识。重试前重新观测。`pickup_access(tree, node)` 返回每个物体的阻挡列表，未配置时返回 `None`。
- 可选的[预演客户端](../rcl/projection.py)还能在发出任何检查或执行请求之前检查后续搬运。`dispatch(source, tree, slots, request)` 接受和 `rcl.script` 相同的字面量程序。`PROJECTED_BLOCKED` 表示抓取可能受阻，`PROJECTED_OCCUPIED` 表示目标可能被占用。`pair` 从零开始计数。预演冲突时不会执行任何步骤，预演通过后仍要逐步实测检查。如果执行中才发现冲突，已完成的动作仍然生效。
- 这种检查只考虑已登记的中心点，并假设放置精确。可能漏掉碰撞，也可能挡住实际能完成的动作。直接控制电机的指令不受该检查保护。仍需在机器人侧独立实施运动限制和碰撞检测。

桌面示例里，`--transfer column` 启用实测检查，`preflight` 增加整段预演，`access` 再向操作者解释当前的 `blocked_by`。单独启动桌面 MCP 服务时用 `--menu --pickup-column`。

```bash
.venv/bin/python -m examples.contact --task table-stack --seed 12858 --transfer access "Stack the cubes on base, starting with red on the bottom. Finish open and clear."
```

### 让 RUA 看见可写的参数

`rcl.references.selectors(tree, role)` 返回从 `@tag` 写法到标识的排序映射。它会在指定的 `object` 或 `target` 角色内排除歧义。同一个颜色在物体和目标两个参数位上可以各有一个唯一匹配。映射只对当前观测有效。

指令指定颜色时，先保留这个要求，再核对画面。即使 `selectors` 没列出指定标签，也可以用 `tag_status` 查明原因。

```python
from rcl import references

wanted = ["@red", "@blue"]
objects = references.tag_status(tree, "object", wanted)
targets = references.tag_status(tree, "target", wanted)
```

传入由完整 `@tag` 字符串构成的列表或元组。每个不同标签返回一项，按首次出现的顺序排列。例如只有蓝色方块带颜色、两块垫子都有颜色时，`objects["@red"]` 为 `{"status":"NO_REFERENCE"}`。红色垫子可以让 `targets["@red"]` 返回 `{"status":"UNIQUE","target":"pad_r"}`。如果有两个蓝色方块，则蓝色物体对应 `{"status":"AMBIGUOUS"}`。只有唯一匹配时才返回 `object` 或 `target` 标识。

查询不会发出命令。每次观测更新后都要重新查。保留 `expect_first` 中指定的标签，派发前检查完整计划。缺失或有歧义时要说明原因。如果请求允许等待，且设备有有限时钟，可以另行提供等待选项。只有取得实测等待回执才算等待。抓取被拒只能证明这次抓取没有获准。

对于会变色的路标，`rcl.visit.options(tree, slots=6)` 返回 `tokens`、`max_tags` 和 `ms_per_tag`。它只列出当前唯一、有效的目标参数，不提供行走顺序。如果剩余时间或名额不足一段，或者没有可用标签，返回空列表，容量为零。实际程序仍需调用 `prepare`，每段行走都要核对新观测。

`--sign-guide tokens` 添加可写的参数列表。`--sign-guide scoped` 只展示该列表，省略重复的编号映射。`--heading` 启用专门为这个仿真路口标定的行走修正。

```bash
.venv/bin/python -m examples.contact --task junction --seed 30240 --variant 1 --sign-guide scoped --heading "Walk to pink, yellow, then blue. Follow the current lights and stay at the end."
```

### 从当前观测中选一个动作

[客户端菜单](../rcl/selection.py)可以为本轮操作列出一组参数齐全的动作。调用 `rcl.selection.transfers(tree, "tool", slots=remaining)`，把返回的对象和待回复的请求保存在一起。把 `offered.rows()` 展示给 Agent。每一行都有正整数 `id` 和实际执行的 `source`。例如第 2 行是 `tool.transfer(b,spare)` 时，Agent 可以回答 `select(2)`。编号只在本次观测有效。

- 按物体标识、目标标识的字典序列出当前可搬到不同位置的单次搬运，最后在可用时追加 `wait_remaining()`。排除距物体不超过 `capture_m` 的目的地，使用原有的搬运检查，包括设备声明的抓取阻挡检查。需要原地重抓时仍可以单独发出指令。超过 128 行就拒绝生成菜单。没有可选行时停止操作或切换接口。
- `offered.bind(answer, tree, slots=remaining)` 返回行号和源码。`offered.dispatch(answer, tree, remaining, request_id)` 先核对原观测、剩余名额和各行内容，再按常规发出检查、执行和观测请求。缺少选择、格式有误、行号越界都拒绝。观测或名额改变返回 `STALE`。回复仅授权所选动作。保留原回复、行号、绑定源码和回执。一次搬运消耗两次普通派发，等待消耗一次。收到回复后丢弃旧菜单。
- 客户端不知道用户的目标，不会推荐某一行。设备检查和实测后置条件继续生效。机器人不接受直接发给设备的 `select` 指令。

桌面示例中，`--transfer literal` 要求原样复制源码，`indexed` 要求选择行号，`reverse` 则把带编号的菜单倒序展示。三者使用相同的颜色观测、几何关系和筛选规则。

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer indexed "Swap the cubes, starting with red. Release the first cube on spare before moving the other."
```

### 取回过去的观测

有些任务需要在提示消失前记下它。[观测记录](../rcl/memory.py)归当前客户端和当前回合所有。它只保存当时测得的标签，不授予执行权限，不占用设备资源，也不能替代当前的标签解析。

- 使用 `memory.scan(tree)` 从校验过的树中复制可见的点标识、角色和标签。一次空观测也占一个位置。`memory.recall(readings, tree, window=8)` 按时间顺序返回最多八次观测，包含快照、时钟步数以及经过的毫秒数 `age_ms`。窗口为一时只取上一次观测，即使当时所有灯都熄灭。窗口为零时不返回历史。
- 对相机画面做过配准的客户端，可用 `memory.channels(tree, {"left": "red", "right": None}, rgb=digest)` 记录最多 32 个分类读数和画面摘要，和场景点记录一起回看。未知值用 `None`。应保留原图或测量证据供核验，摘要本身无法证明标签正确。通道名不能作为运动目标。
- 手动记录需要客户端显式开放单行 `remember(id)`，由客户端调用 `memory.scan(tree, source=answer)`。未知点返回 `NO_REFERENCE`，没有实测标签时返回 `NO_TAG`。成功后追加该条记录，报告 `remembered`，占用一次决策机会。设备不执行检查、运动或等待，仿真时间不推进。下一次物理动作仍依据当前观测进行常规检查。
- 重置、断开连接或设备身份改变时清空历史。读取时会检查设备、配置、坐标系、时钟分辨率和时间顺序。同一设备重新启动未必能靠这些检查识别。历史和当前测量须明确分开。路标改变后，重新观测再决定去向。

提示灯仿真里，`--memory current` 只展示当前标签，`recent` 补充上一次观测，`journal` 提供最近八次，`remember` 让 RUA 自己决定记录什么。最初的提示灯在出发后熄灭，三个出口灯在第 12 秒才亮起。

```bash
.venv/bin/python -m examples.contact --task cue --seed 35400 --variant 0 --memory remember "Remember the lamp at e. Walk to e, then a. Choose the exit matching the initial lamp and stay until time runs out."
```

使用观测历史时，`--memory attend` 会在重新看见灯光后提醒 RUA 区分历史位置和当前标签。`lit` 和 `tagged` 则把历史测量与当前可用的动作分开显示。对每个当前可见且唯一的标签，分别列出一条 `body.go(id)` 或 `body.visit(@tag)`，两种方式的行顺序都按 ID 排列。选项只来自新观测。操作者自行选择一行或等待。派发时重新检查引用和预算。

### 复用经过实测的搬运顺序

[搬运顺序](../rcl/routine.py)是多次搬运的一条客户端简写。操作者仍须指定工具、不同的物体和**按顺序列出的每一个目的地**。

```rclc
tool.routine(xyx,a,b,spare,home_a,home_b)
wait_remaining()
```

这里 `x` 指第一个物体参数，`y` 指第二个。展开后依次是 `a → spare`、`b → home_a`、`a → home_b`。每次都要实测抓起和释放。最后的等待仍要明确写出。

1. 对已检查的脚本调用 `routine.extract(source, tree)`，得到物体变量的顺序、不同物体的 ID 和目的地。把搬运顺序纳入客户端库之前，还需单独核对真实回执及任务结果。不要复用坐标、设备 ID 和旧的动作许可。
2. 只列出可用的顺序。每个顺序含一至三个字母，按首次出现的次序从 `xyz` 分配。第一位只能是 `x`。重复变量表示再次抓起同一个实测物体。不同变量须指定不同的物体 ID。每个字母对应一个目标，可以写目标 ID 或 `on(object)`。
3. 用 `routine.bind(source, tree, allowed=("xy", "xyx"))` 查看展开结果。`routine.dispatch` 检查整个计划、时间、预演冲突、新的实测数据及每份回执。一次允许一条搬运顺序及可选的末尾等待，也可单独等待。未提供的顺序、缺失的参数、未知引用或不唯一的锚点都会在运动前被拒绝。客户端不会补选遗漏的目的地。

`--transfer checked` 启用预演检查，`examples` 展示 RUA 成功操作后隐去实物名称的示例，`routine` 允许复用从中提取的搬运顺序。各任务收到的示例相同。设备端仍然接收普通 RCL。

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer routine "Swap the cubes, starting with red. Set down and release the first on spare. Finish open and clear."
```

## 测量按压和复位

可选操作 `press` 面向已登记的开关，例如弹簧复位的门把手。用开关传感器的读数测量实际激活时间。手到达指定位置不足以证明按压成功。这个开发中的扩展需要场景以及带有实测控制点的执行器。没有开关反馈的设备应省略该动作。

```rclc
left.hand.press_ms(lever,400)
left.hand.press_ms(lever,1000)
```

示例装置每次动作还要花 2,700 毫秒完成接近、触发和复位。两组共占 6,800 毫秒。展开后为

```rcl
rcl("humanoid/0.2").left.hand.press(lever,400ms,3100ms).left.hand.press(lever,1000ms,3700ms)
```

- **发现能力。** 节点在 `actions.press.refs` 中列出不同的开关 ID。每个 ID 必须对应场景中的 `target`，在 `state.switches` 中按 ID 给出布尔读数。处于激活状态的开关不能再次按压。每个动作组之前都要复查。
- **计算预算。** `holds_ms` 按严格递增顺序列出一至十六个正整数。每个值加减 `tolerance_ms` 得到的闭区间须互不相交且不含零。时长要对齐设备时钟。各保持时间加上 `overhead_ms` 得到允许的总时长。用最小和最大值填写 `min_ms` 和 `max_ms`，任选一个合法总时长作为 `default_ms`。简写菜单显示 `timing="by_hold"`、默认总时长、保持时间选项、额外耗时和开关 ID。RUA 填保持时间。核心语法同时写出两种时长。默认每次按压独占一组，两个工具明确支持同步按压时例外。
- **记录读数。** `Feedback.actuals` 要提供动作开始时及此后每个周期结束时的布尔读数。宿主核对首尾观测，在回执中写入完整的 `active_samples`。首个高电平采样开始计时，随后首个低电平采样结束计时。若一直处于高电平，只计算已观测的时长。
- **判定成功。** 起止时均须未激活，全程恰好一次高电平区间，开始时间不早于 `approach_ms`，持续时间与 `hold_ms` 的差在公布的容差内，末尾连续复位至少 `settle_ms`。以毫秒报告最长激活区间，无激活时为零。还要检查持续时间以外的条件。重复触发、过早触发或复位过晚都会令该组失败并停止余下批次。缺失或矛盾的读数触发现有的反馈故障处理。

[仿真实现](../integrations/rua/switch/device.py)的周期为 20 毫秒，接近用时 1,700 毫秒，容差 180 毫秒，最短复位 200 毫秒。把手转到 0.75 弧度时激活，回到 0.35 弧度时解除。这些阈值和控制参数仅适用于该仿真装置。接入其他设备时，应自行确定并验证传感器阈值和运动限制。

### 可选的接触证据

开关状态发生变化时，执行器可能没有碰到它。有第二个传感器可验证指定执行器与指定开关的接触时，在能力和目录中公布 `contact_window_ms`，值为 `[before, after]`。两个值均为非负整数毫秒且对齐时钟。前者不超过 `approach_ms`，后者小于允许的最短激活时间。

此时 `Feedback.actuals` 中每次按压的值改为字典，包含对齐的 `active_samples` 与 `contact_samples`。各数组在开始时和此后每个周期末各含一个布尔值。唯一一次激活的上升沿前后，在公布的闭区间内须测得至少一次接触。排除初始采样和松开时及此后的采样。回执保留两个数组和 `contact_verified`。采样完整却没有合格接触时该组失败。缺失或格式错误触发 `FEEDBACK_LOST` 并禁用会话。只有开关读数的设备省略该能力字段。

仿真监测模式采用 `[100,20]`。H1 末端的碰撞体在前臂，H1Hand 只看腕部与手部。设备另行检查每一组中的最低头部高度与最大门扇转角绝对值。越界后在该组结束时中止批次，禁用本局后续按压。这些信号均不包含目标序列。

### 同时按下两个开关

```rclc
parallel(left.tool.press_ms(a,480),right.tool.press_ms(c,480))
```

同时下发只能说明驱动何时收到指令。要核对开关实际动作的时差，两个工具的按压能力和目录都必须公布 `contact_window_ms` 与 `pair_skew_ms`。时差上限取两个工具中较小的值。各自的值必须是时钟周期的非负整数倍，且严格小于 `holds_ms[0] - tolerance_ms`。零表示两个边沿分别要落在相同的采样时刻。没有同步时钟的设备省略此字段。

1. 一组只接受两个单次按压。工具不同、资源锁不冲突、目标开关不同且已松开，保持时间相等，总时长也相等。驱动须在下发前判断同时运动是否可行。条件不满足时拒绝整批，禁止自行改成顺序按压。
2. 按源码顺序返回同一时钟上的两组开关与接触读数。包含初始读数和之后的每个周期。先分别验收单次按压和接触。任一项失败都停止整批，另一项可能已成功。反馈缺失或场景时钟不一致触发 `FEEDBACK_LOST`。
3. 两项单独合格后，分别计算**首次激活**和**激活后首次松开**的时差。两者的绝对值都不能超过上限。超限则两份报告均标记为失败，返回 `OUT_OF_TOLERANCE` 并取消后续动作。若采样周期为 4 毫秒、时差上限为 16 毫秒，按下和松开各允许相差四个周期。任何一个相差五个周期，即使两边保持时间都精确也要判失败。
4. 调用 `receipt.verify_success`，传入原始观测，复核整批。只验收一份报告无法证明两个工具同步。驱动实现可参考[独立 X5 仿真台](../integrations/rua/buttons/device.py)。

### 从同一菜单选择两个开关

调用方已有一组允许的简写程序时，可提供 `together(a,c,480)` 或 `then(a,c,480)`。[客户端](../rcl/press_pair.py)要求两个工具各按一个开关，保持时间相同。一个开关 ID 在整份菜单中只能对应同一个工具。可另加显式等待。每一项都要符合当前观测和常规限制。

```python
from rcl import press_pair
from rcl.compact import COMPACT

tree = host.observe()
a = "left.tool.press_ms(a,480)"
c = "right.tool.press_ms(c,480)"
menu = press_pair.offer(tree, [f"parallel({a},{c})", a+"."+c, c+"."+a, "wait_ms(2880)"])
menu.preflight(host)
labels = [name for name, _ in menu.choices]
source = menu.bind("then(c,a,480)", host.observe())
assert source == c+"."+a
assert host.check(tree["snapshot"], source, syntax=COMPACT)["status"] == "valid"
```

每次只用一种回答格式。选择 `literal=True` 时只接受相应的完整简写行。两种格式都允许调换同步指令中两个成员的书写顺序，返回的始终是原先核对过的程序。倒转串行顺序需要单独提供选项。数字表示**每个开关**的保持时间。上例中若每次按压额外耗时 2400 毫秒，同步总耗时为 2880 毫秒，串行为 5760 毫秒。客户端不授予运动权限，回答无效时不自动重试。将绑定后的代码和原快照提交给常规 RCL 宿主。机器人无需解析短名称。

### 客户端如何使用实测按键名称

仅在标定过的固定场景中启用[按键台](../integrations/rua/buttons/device.py)的 `Station(register=True)`。[读色器](../integrations/rua/buttons/registration.py)在获得任务前，从发给操作方的同一张 640 × 400 头部相机画面中读取四个 41 × 41 的窗口，分别统计红蓝绿黄像素。每个窗口的最高票颜色至少要有 250 票，且占已分类像素的 90% 以上，含 90%。不确定的按键不命名，不能用排除法补全。这套标定只适用于这里的滑轨、光照和相机。

```python
menu.preflight(host)
names = menu.tagged(tree, ["@"+tree["scene"]["objects"][key]["tags"][0] for key in ("a", "c")])
available = [label for label, _ in names.choices]
source = names.bind(answer, host.observe())
```

[客户端](../rcl/press_pair.py)对照当前目标对象解析每个标签，菜单涉及的每个按键都要有且仅有一个唯一标签。当菜单包含 `together(@red,@blue,480)` 时，交换两个标签仍代表同一组同时按下。使用 `then` 时必须保留顺序。绑定结果仍是使用设备编号的原始简写程序。标签缺失、重复、歧义或绑定过期都会使选择失败。标签不授予按键权限，仍需独立核对委托方的意图。场景发生变化时应重新观测。按键台默认不报告颜色。

#### 模板中把两个按键作为一个字段

长列表可调用 `menu.templates(tree)` 或 `names.templates(tree)`。每一行包含一个模板和字段的可选值。先**只选一行**，再为每个字段选一个完整值。`"@blue,@red"` 连同逗号是一个值。填好的调用仍交给原菜单的 `bind`。固定等待的字段表为空。

```json
{"template":"then({pair},{hold_ms})","fields":{"pair":["@blue,@red","@green,@red"],"hold_ms":[320,480]}}
```

这一行只能写出四种调用，不能先按蓝键再按绿键。仅在顺序规则相同且允许的时长集合完全一致时，才能合并多组按键。展开所有模板得到的选择集合与原菜单相同。`reverse=True` 会翻转行序和各字段的选项列表，保留每对按键内部的顺序。设备不需要支持新语法。

#### 先问时长，再选按键

上例中可以先从 `hold_ms(480)` 和 `wait_ms(2880)` 中选一项。按压时长指每个按键分别保持多久，等待则是完整动作。按设备编号选择用 `menu.timing(tree)`，按观测标签选择用 `names.timing(tree)`。下例的 `choose` 让操作方从列表中选一行。

```python
split = names.timing(host.observe())
options = split.durations(host.observe())
duration = choose(options)
pairs = split.pairs(duration, host.observe())
pair = choose(pairs) if pairs else None
source = split.bind(duration, pair, host.observe())
```

选择按压时长后会得到更短的菜单，例如 `then(@blue,@red)` 和 `together(@red,@blue)`。只列出原菜单在该时长下确实提供的按键组合。`then` 的先后顺序不能交换。选等待时，`pairs` 为空，`bind` 要求第二项为 `None`。时长按首次出现的顺序排列，同一时长内保留原有顺序。两次查询都可用 `reverse=True` 倒序展示。这些短句只供客户端选择，部分答案不能驱动设备。

每次选择和最终绑定前都重新读取观测。快照或绑定发生变化就丢弃两次选择，用重新检查过的菜单从头开始。核实权限后，只用原快照提交最终绑定出的简写程序。[时长对照实验](../integrations/rua/buttons/timing.py)保留并分别统计了两次决策。

### 标定双臂按键台

[独立 MuJoCo 模型](../integrations/rua/buttons/device.py)包含四个受重力作用的弹簧开关和两条带重力补偿的 X5 机械臂。每臂负责两个开关。驱动以 25 Hz 更新位姿，每 4 毫秒采样一次下压行程和接触。下压至少 5000 微米计为激活，指定夹指的法向力至少 100 毫牛计为接触。激活前 40 毫秒至后 12 毫秒内须有接触，激活只能有一段，保持时长允许相差 40 毫秒，两个开关各边沿允许相差 16 毫秒。未选开关全程检查意外受力和激活。

| 控制方式 | 通过 | 多次激活 | 最大保持时长误差 |
| --- | ---: | ---: | ---: |
| 阶跃更新目标 | 0/15 | 15 | 8 毫秒 |
| 每个物理周期插值 | 15/15 | 0 | 40 毫秒 |
| 将 40 毫秒从保持段移至复位稳定段 | 15/15 | 0 | 0 毫秒 |
| 沿用标定，左右轨道错开 | 96/96 | 0 | 0 毫秒 |

[归档](../results/buttons/calibration.jsonl.gz)保留了失败样本。即使最长一段的持续时间准确，两个位姿更新之间也可能出现短暂重复激活。前三行针对最外侧两个开关，在五个对称轨道位置上重复三种时长。最后一行改用四组不同的轨道位置，测试四个单键和四种双键组合，时长各取 320、480、640 毫秒。其中 48 次同步按压的按下和松开分别落在相同采样周期。这些是脚本驱动的本地仿真控制验证，无法分辨小于 4 毫秒的时差。

```sh
python3 -m integrations.rua.buttons.calibration audit
.venv-rua/bin/python -m integrations.rua.buttons.calibration replay
```

离线审计检查排程、原始传感数据、阈值、时钟、报告及最终读数。物理回放使用 [RUA 环境](../integrations/rua/README.zh-CN.md)，重新仿真并比对行程、载荷和关节。用同一模块的 `run --out runs/switches.jsonl.gz` 可另行采集。

### 操作者能否按对两个开关

[实验约定](../integrations/rua/PROTOCOL.md#choose-a-pair-of-colored-switches-and-verify-both-edges) · [运行程序](../integrations/rua/buttons/requests.py) · [开发集](../results/buttons/requests-dev.jsonl.gz) · [确认集](../results/buttons/requests-test.jsonl.gz) · [含顺序错误的回放](../media/switch-order.mp4)

根据一张头部相机图像和一句话，选两个颜色、按键顺序和按住时长，或在 2,880 毫秒内不碰任何开关。完整调用和短写法各有 36 条按压程序和一条等待。每个请求都把菜单正反各排一次，**两次**都满足任务和物理检查才计为通过。每种颜色布局有八项请求，英文和中文各四项。推理期间仿真暂停。

4 个开发起点产生 128 次决策和 40 条物理分支。完整调用通过 10/32，短写法通过 7/32，后者在一条英文等待指令后按了键（64403）。确认集包含 24 种布局、768 次决策和 248 条物理分支。下表正序、倒序和双顺序各有 192 项，动作类别和语言分项统计双顺序通过数。耗时为单次生成的中位秒数。

| 菜单 | 正序 | 倒序 | 双顺序 | 同时 / 左先 / 右先 / 等待 | 英 / 中 | 输入 / 输出词元 | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 完整 | 90 | 106 | 60 | 2 / 8 / 2 / 48 | 31 / 29 | 434,344 / 7,044 | 0.9153 |
| 短写 | 81 | 88 | 65 | 5 / 5 / 7 / 48 | 31 / 34 | 264,000 / 3,576 | 0.4521 |

短写法新增 15 项，丢失 10 项。左先从 8 项降到 5 项，没有满足采用条件。去掉等待题，完整调用通过 **12/144**，短写法通过 **17/144**。按 320、480、640 毫秒分组分别为 5/2/5 和 6/3/8。逐条统计最先发现的问题，选错键为 170 / 189 次，顺序错 16 / 15 次，时长错 0 / 10 次，无效答复 2 / 1 次。确认集没有等待时误按的情况，开发集的误按仍需保留。

两批一共 288 条不同的执行分支，物理回放都与实际发出的程序相符，包括选错键的程序。在 4 毫秒采样分辨率下没有重复触发、时长误差或双键边沿偏差。物理检查只能证明执行了选中的程序，另需核对程序是否匹配用户要求。

视频展示 64438 同一布局、菜单倒序下的三条英文请求。绿键和蓝键先同步按住 480 毫秒，第二次先绿后蓝。第三次要求蓝键先按，RUA 又选了先绿后蓝。后两次选择了同一条程序，复用同一份物理记录。对面相机只用于回放。每次试验最后一帧停留一秒。

```sh
python3 -m integrations.rua.buttons.requests audit --development
python3 -m integrations.rua.buttons.requests audit
.venv-rua/bin/python -m integrations.rua.buttons.requests replay
.venv-rua/bin/python -m integrations.rua.buttons.video order.mp4 --seed 64438 --mode calls --reverse --intents together left_first right_first
```

### 直接用颜色名写指令

[试验方案](../integrations/rua/PROTOCOL.md#separate-seeing-switch-colors-from-writing-their-names) · [运行程序](../integrations/rua/buttons/names.py) · [开发集](../results/buttons/names-dev.jsonl.gz) · [确认集](../results/buttons/names-test.jsonl.gz) · [三组并排回放](../media/switch-colors.mp4)

**允许直接写观测到的颜色名后，按键请求的双序成功从 16/144 提至 88/144。** 只补充相机读出的颜色表、依然用编号回答时，通过 57/144。这台经过标定的固定工位上，开发集 16 个按键和确认集 96 个按键的颜色全部读对。测量发生在指令到达之前，读色器不知道要按哪两个键。

三组的可用程序都是同样的 37 条。`ids` 组只看图像和编号菜单。`observed` 组还给出实测颜色表。`tagged` 组进一步将菜单和答复中的编号换为颜色名。前一项试验的滑轨位置、题目分配和提示不同。这里只比较同一试验内的三个条件。开发和确认共用措辞，确认时再次覆盖 24 种颜色排列。

双序要求菜单正序和逆序都答对。只有首列成绩来自开发的 4 种布局。确认时各顺序有 192 条请求，每类意图 48 条，每种语言 96 条。耗时取单次推理中位数。错误按每组 384 次决策逐次统计，只记录最先检测到的一项。丢失等待按双序结果比较，新增误按和物理故障按同一顺序下的单次决策比较。

| 展示 | 开发双序 | 正序 / 逆序 | 双序 | 双序按键 | 同时 / 左先 / 右先 / 等待 | 英 / 中 | 输入 / 输出词元 | 秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ids` | 6/32 | 80 / 74 | 53/192 | 16/144 | 10 / 3 / 3 / 37 | 32 / 21 | 275904 / 3878 | 0.4513 |
| `observed` | 17/32 | 133 / 130 | 105/192 | 57/144 | 41 / 12 / 4 / 48 | 48 / 57 | 284736 / 3624 | 0.4491 |
| `tagged` | 22/32 | 153 / 171 | 136/192 | 88/144 | 43 / 30 / 15 / 48 | 63 / 73 | 312384 / 4187 | 0.5218 |

| 展示变化 | 双序 + / − | 丢失等待 | 新增误按 | 新增物理故障 |
| --- | ---: | ---: | ---: | ---: |
| ids → observed | 54 / 2 | 0 | 0 | 0 |
| ids → tagged | 86 / 3 | 0 | 0 | 0 |
| observed → tagged | 38 / 7 | 0 | 0 | 0 |

| 错误 | 编号 | 颜色表与编号 | 颜色表与标签 |
| --- | ---: | ---: | ---: |
| 按键 | 174 | 72 | 15 |
| 次序 | 11 | 11 | 22 |
| 时长 | 10 | 28 | 20 |
| 无效答复 | 31 | 10 | 3 |
| 等待时按键 | 4 | 0 | 0 |
| 应按键时等待 | 0 | 0 | 0 |
| 物理故障 | 0 | 0 | 0 |

确认集达到预先设定的标签采用条件。代价包括提示变长，以及相对带颜色表的编号组**丢失 7 个原本正确的配对**。标签组最弱的是右侧先按。这类请求的 96 次决策中，时长错误 18 次、选错按键 12 次、次序错误 3 次、无效答复 2 次。在 35 次失败中，时长错误占了一半以上。

开发集 192 次决策对应 45 条物理分支，确认集 1,152 次决策对应 246 条。独立回放复现了相机投票和全部分支。以 4 毫秒为采样间隔，没有发现多余触发、按住时长偏差或同步触发的时间差。模型仍会选错程序。确认集只给编号时，等待请求中有 4 次实际按键。

视频选取 64603 下红黄两键的两条英文请求，分别回放两种菜单顺序。“先红后黄”只有标签组两次都做对。要求同时按时，标签组却在正序菜单下选了先后按。带颜色表的编号组两次都做对。同一段的三栏共用时间轴。某个程序提前结束时，保留它的末帧和累计按压时间，等其他程序结束。每段末帧显示一秒。

```sh
python3 -m integrations.rua.buttons.names audit --development
python3 -m integrations.rua.buttons.names audit
.venv-rua/bin/python -m integrations.rua.buttons.names replay --development
.venv-rua/bin/python -m integrations.rua.buttons.names replay
.venv-rua/bin/python -m integrations.rua.buttons.comparison comparison.mp4 --seed 64603
```

### 同时选择开关和按住时长

[实验设计](../integrations/rua/PROTOCOL.md#separate-switch-timing-from-the-pair) · [运行器](../integrations/rua/buttons/timing.py) · [开发记录](../results/buttons/timing-dev.jsonl.gz) · [验证记录](../results/buttons/timing-test.jsonl.gz)

**用一条模板同时填写开关组合和时长，192 条请求中有 160 条在菜单正反两种顺序下都答对。** 对比列出 37 行的菜单，新增 42 条成功，丢失 10 条。反转菜单仍然会让单次成功数从 185 降到 166。模板作为可选显示方式保留。它沿用同一组颜色标签、允许的组合与时长，解析器依然要求完整匹配。

Qwen3-VL-4B-Instruct 在三种条件下看到相同的头部图像和实测颜色表。验证集含 24 个新布局，每个布局分别用中文和英文提出三种按压请求及一条等待请求。每种菜单顺序共 192 次，每种意图各 48 次。最后一列只看要求按压的请求，两种顺序都要合法选中正确时长，开关选择独立计分。`timing` 只看第一轮。

| 显示方式 | 开发 /32 | 正序 / 反序 | 双序通过 /192 | 同时 / 左先 / 右先 / 等待 | 英 / 中 | 双序时长 /144 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tagged` | 20 | 155 / 157 | 128 | 39 / 21 / 20 / 48 | 60 / 68 | 99 |
| `templates` | 30 | 185 / 166 | 160 | 46 / 34 / 32 / 48 | 72 / 88 | 140 |
| `timing` | 12 | 72 / 72 | 72 | 24 / 0 / 0 / 48 | 48 / 24 | 24 |

| 显示方式 | 调用数 | 输入 / 输出 token | 每次决策中位秒数 | 无效 / 时长错 / 顺序错 / 开关错 |
| --- | ---: | ---: | ---: | ---: |
| `tagged` | 384 | 312384 / 4180 | 0.4904 | 4 / 45 / 10 / 13 |
| `templates` | 384 | 211776 / 4151 | 0.4509 | 0 / 2 / 23 / 8 |
| `timing` | 432 | 188832 / 5715 | 0.5832 | 240 / 0 / 0 / 0 |

先问时长再选组合没有通过预定标准。384 次首轮回答中 96 次选择等待，48 次选择一个时长，240 次无效。模型经常把顺序或开关也写进来，例如 `hold_ms(640) then hold_ms(640)`。解析器拒绝整个回答，只有有效的按压时长才会触发第二问。不能删掉无效动作中的一部分来提取时长。用模板时最常见的错误变成了顺序颠倒。

实测的 96 个开关标签全部正确。等待请求均未导致按压。包括选错但合法的动作在内，140 条不同的物理分支全部通过独立执行检查和回放。没有二次触发，在采样分辨率下按住时长误差与同时按下的时差均为零。初始状态和绑定程序完全相同时，多次决策共用一次物理执行结果。

```sh
python3 -m integrations.rua.buttons.timing audit --development
python3 -m integrations.rua.buttons.timing audit
.venv-rua/bin/python -m integrations.rua.buttons.timing replay --development
.venv-rua/bin/python -m integrations.rua.buttons.timing replay
```

### 对同一开关依次按压

驱动可以在按压能力与目录中公布 `max_presses`，默认值为一。取值更大时，调用者可在首个保持时间之后继续列出其余保持时间。上限不能超过 32 个动作，也不能超过 10000 毫秒内以最短时长能执行的次数。当前装置在允许两次按压时可以使用以下程序。

```rcl
left.hand.press_ms(lever,400,1000)
```

该写法展开为上例中的两条核心操作。开关 ID 保持不变，运动前宿主检查**所有**保持时间和总预算。每次按压都占用一个动作名额，都要接近、按下、松开并单独测量，通过后才能继续。禁止并行、覆盖总时长、隐式跨请求分组或截短末次按压。语法错误、非法时长和超出预算均导致整批拒绝。原有单次简写保持不变。

## 复用实测搬运程序

可选的[客户端库](../rcl/macro.py)接收名称到数据的映射。条目不能携带可执行代码。只开放经过审核的条目。调用者选择一项，按首次出现的顺序填入不同的搬运对象，再依次填入所有自由目标。例如，客户端可以将以下条目登记为 `exchange`。

```json
{"order":"xyx","targets":["temp","start_x","start_y"]}
```

如果观测中有不同的物体 `a` 和 `b`、空闲落点 `base`，以及分别被它们唯一占据的静态目标 `home_a` 和 `home_b`，以下程序

```rcl
tool.apply(exchange,a,b,base)
wait_remaining()
```

展开为

```rcl
tool.transfer(a,base)
tool.transfer(b,home_a)
tool.transfer(a,home_b)
wait_remaining()
```

- `start_x` 在任何动作发生前绑定一次。物体 `x` 的抓取半径内必须恰有一个不带锚点的目标，且仅有该物体占据这个目标。有歧义或找不到时整段拒绝。参照点取自本次调用时的观测，不隐式复用之前会话的起点。
- `on(x)` 绑定唯一登记在 `x` 正上方的点。保留其 ID，每一步后重新测量位置。未知变量、把物体放在自身上方或锚点不唯一均拒绝。其他目标符号都必须显式传参。不同符号须使用不同 ID。每个条目最多搬运三次，不能包含等待或嵌套调用。
- 展开后的源码与字面搬运程序共用[冲突检查](../rcl/projection.py)、预检以及分别记录的抓起和放下回执。每次搬运仍耗费两个派发名额。预览应展示完整展开结果。是否在末尾等待由调用者决定。驱动只需实现已公布的底层动作。

[RUA 实验](../integrations/rua/tabletop/pattern_study.py)从实测成功轨迹中提取结构，再请模型为它们命名。这些名称只在当前库内生效。不同机器人可以提供相同的基础动作，自行决定是否使用这些名称。

### 提供完整的程序选项

`macro.menu(tree, "tool", slots=slots, library=library)` 根据同一次观测列出参数已填好的程序。每行含局部编号 `id`、末尾带 `wait_remaining()` 的 `source` 和展开后的 RCL 源码 `bound`。须向操作者展示等待动作。菜单还可单独列出等待。自由编写的调用不会自动补等待。客户端保存原菜单，用 `menu.dispatch("select(3)", tree, slots, request, library=library)` 处理回复。派发前重新核对观测、剩余次数、程序定义与顺序，执行时逐步复测。

这个可选生成器枚举不同负载和空闲的固定落点，跳过有歧义或预测受阻的组合。输入不包含任务、得分或指定颜色。最多检查 512 种参数组合，最多提供 128 行。超限则拒绝整份菜单。通过预检仍可能出现无法到达或抓取失败。设备端只需支持底层搬运动作、观测与普通等待。

### 缩写能够唯一确定的程序

可选的[缩写客户端](../rcl/shortcuts.py)接收一组完整的程序调用。使用前先检查候选集合。操作方启用过滤时，客户端可以按学到的模板分组，再按实测关系缩小范围。每条调用至少写明程序名和第一个物体。参数前缀必须在这组候选中唯一。物体 ID 和指向同一物体的唯一标签在判定时视为同一个参数。

```python
from rcl import shortcuts

library = {"exchange": {"order": "xyx", "targets": ["temp", "start_x", "start_y"]}}
programs = [
    "tool.apply(exchange,@red,@blue,base)",
    "tool.apply(exchange,@blue,@red,base)",
    "wait_remaining()",
]
menu = shortcuts.offer(tree, "tool", programs, slots=slots, library=library, tags=True)
print(menu.rows())  # call, program, bound
index, program = menu.bind("tool.choose(exchange,@red)", tree, slots=slots, library=library)
```

这份菜单中的 `tool.choose(exchange,@red)` 对应第一条完整的调用。如果同样的两个物体按相同顺序搬运，但有两个不同的临时落点，两条候选就必须都写全参数。绑定重复或预测到冲突时，整份菜单无效。拒绝未列出的选项、残缺调用和尾随命令。等待单独决策。缩写只在当前菜单中有效。

收到回答之前保留不可变的菜单。通过与普通脚本相同的检查、执行、观测流程驱动 `menu.dispatch(answer, tree, slots, request, library=library)`。逐项核验回执，决策后丢弃菜单。快照、观测字段、剩余调用预算或模板定义发生变化都会让原选择失效。保留原始回答、完整的程序调用和展开脚本。设备只需实现下层搬运动作和时钟能力。以下命令可以让智能体在仿真中预览。

```bash
.venv/bin/python -m examples.contact --task table-shared --seed 41600 --transfer short "Swap the cubes, starting with red. Release the first on base before moving the other. Finish open and clear."
```

### 填写限定开关的时长表单

显式选定设备、目标和按压次数后，[客户端表单](../rcl/holds.py)允许操作方只填写时长。设备必须已声明这一动作并支持所需次数。向操作方同时展示作用范围、当前可选时长和位置编号。回答仅对这一次表单有效。

```python
from rcl import holds

form = holds.offer(tree, "left.hand.press_ms", "lever", 2)
print(form.public())
source = form.bind("1 400\n2 1000", tree)
assert source == "left.hand.press_ms(lever,400,1000)"
```

每个位置必须填写一对编号和合法时长。用 ASCII 空格、制表符或换行分隔。编号从一开始依次递增。只允许不带符号或前导零的十进制正整数。拒绝缺号、重号、注释、未提供的时长、已经激活的目标以及发生变化的观测。计入接近和释放耗时后，同时检查单次请求上限与剩余时间。保存原始回答和绑定结果，只有绑定后的紧凑调用能通过常规检查进入执行阶段。表单出错时，本次尝试不发动作。常规紧凑语法不接受裸数字列表。表单结束后，等待需要单独决策。

```bash
.venv/bin/python -m examples.contact --task echo --panel slots_memory --seed 43520 --variant 0 "Press lever for 1000 ms then 400 ms. For press three use the earlier left lamp and for four the new right lamp. Red means 400 ms and blue means 1000 ms. Release and wait until 20000 ms."
```

### 按观测标签选择按压时长

可选的[通道表单](../rcl/channel_holds.py)让 RUA 指定读哪次观测、哪个通道，以及如何将测得的标签换算为时长。下例先取早先画面的右灯，再取当前画面的左灯。两行位置编号仅在本次调用中有效。

```text
1 first.right
2 second.left
red 1000
blue 400
```

若选中的灯都是红色，结果是 `left.hand.press_ms(lever,1000,1000)`。若先红后蓝，结果是 `left.hand.press_ms(lever,1000,400)`。同一段代码可以按观测得到不同动作。改变映射必须由操作方明确写出。

```python
from rcl import channel_holds, memory

frames = {
    "first": memory.channels(previous, earlier_readings, rgb=earlier_frame_digest),
    "second": memory.channels(tree, current_readings, rgb=current_frame_digest),
}
form = channel_holds.offer(tree, "left.hand.press_ms", "lever", 2, frames, ["red", "blue"])
print(form.public())
source = form.bind(answer, tree)
```

客户端负责保管观测历史。读数必须从实际展示的 RGB 画面中登记，未知值用 `None`。只保留**同一回合**内最多八个命名画面，按严格递增的仿真步排列，最后一帧必须属于当前快照。重置时清空。图像摘要用于核对记录与画面的对应关系，本身无法证明传感器准确性或区分不同回合。

- 独立于用户要求提供标签词表。每个标签必须恰好出现一次，且对应设备支持的时长。未被使用的映射也要校验。
- 发送动作前先解析全部编号和选择器。名称不存在、所选通道读数缺失（`NO_READING`）或快照过期时整表拒绝，禁止拿旧值补缺。记录原始文本、`form.sources()` 和绑定后的调用。
- 把普通紧凑调用送到当前主机预检与执行。设备驱动只需实现已声明的按压能力。此写法限定在客户端表单中，不给设备增加评分逻辑、持久变量或通用表达式解析器。

需要提供可复制的选项时，调用 `form.line_choices()`。位置字段列出 `1 first.left`、`1 second.right` 等完整写法，时长字段列出 `red 400`、`red 1000` 等写法。每个位置都要列出全部选择器，包括读数缺失的通道。不要按实际读数筛选或排序。预检前把操作方整段原文一次性交给 `form.bind`。每行只表示一个字段，整批动作仍要符合设备时限。参见[选项顺序对照](../integrations/rua/switch/PROTOCOL.md#copying-fields-without-answering-for-the-operator)。下方命令也可使用 `--panel map_rows` 和 `--panel map_rows_back`。

若任务固定要求先读旧帧再读当前帧，可向 `channel_holds.offer` 传入 `frames_by_position=["first","second"]`。每个位置列出对应帧的全部通道，缺读的通道也保留。若回复 `2 first.left`，客户端在派发前以 `WRONG_FRAME` 拒绝。帧的次序只能由任务结构确定，不能根据指定侧、传感器读数或答案推导。需要 RUA 自行判断观测时刻时，省略这个参数。[两种排列的对照](../integrations/rua/switch/PROTOCOL.md#one-measurement-frame-per-position)用来检查选项顺序的影响。

### 通过参数位置指定观测

下列客户端调用与上面四行写法选择相同的两盏灯和颜色规则。

```text
left.hand.press_by(lever,first.right,second.left,red,1000,blue,400)
```

用 `form.signature()` 展示模板和各字段选项。参数位置决定按压顺序，选择器仍需写明帧名和通道名。最后一个选择器之后，按提供的标签顺序写全每个标签及对应时长，即使两盏灯同色也要填全。用逗号分隔，调用内部不加空格。`form.signature(reverse=True)` 只将每个字段的备选值倒序展示，含义保持不变。

```python
form = channel_holds.offer(tree, "left.hand.press_ms", "lever", 2, frames,
                           ["red", "blue"], frames_by_position=["first", "second"])
print(form.signature())
source = form.bind_call(answer, tree)
```

每次请求只向 RUA 提供一种格式，拒绝后不得换解析器重试。客户端检查工具、开关和参数个数，再按原表单的规则检查帧、读数、时限和快照。比如这里第一个位置选 `second.right`，派发前就会被拒绝。多项时长各自可选，组合后仍可能超过剩余时间。只有绑定成功的 `press_ms` 调用会交给设备。

在[两屏任务](../integrations/rua/switch/PROTOCOL.md#binding-a-rule-to-measurements)中，操作方先填写两次固定时长，第二屏亮起后才提供通道表单。以下命令会在本地仿真中执行。

```bash
.venv/bin/python -m examples.contact --task echo --panel slot_map --seed 43520 --variant 1 --execute "Press lever for 1000 ms then 400 ms. For press three use the earlier right lamp and for four the new left lamp. Red means 1000 ms and blue means 400 ms. Release and wait until 20000 ms."
```

## 松爪后再问一次

可选的[续执行客户端](../rcl/resume.py)允许 RUA 先完成一次搬运，收到新消息后再选择剩下的动作。例如红块是 `a`，蓝块是 `b`，叠放和换位都需要先把 `a` 搬到 `base`。操作方可以先发 `tool.transfer(@red,base)`，下一轮才在下列选项中决定如何继续。

| 新决定 | 本例剩余动作 |
| --- | --- |
| `tool.resume(stack)` | `tool.transfer(b,top_a)` |
| `tool.resume(swap)` | `tool.transfer(b,home_a,a,home_b)` |
| `wait_remaining()` | 保持当前状态直到该次限时仿真结束 |

名称来自客户端可检查的本地程序库。驱动只需实现[抓取和放置](#抓取和放置)、预检、执行与观测。下方示例在首次搬运完成前只向 RUA 展示第一条消息。去掉 `--execute` 后只预检第一阶段。

```bash
.venv/bin/python -m examples.contact --task table-shared --seed 46080 --transfer resume --execute "Move the blue cube to the white base. Release it and retreat." --after-release "Now stack the other cube on top. Finish open and clear until time expires."
```

- 保存初始的 `shortcuts.offer`、程序库和观测。`resume.starts(menu)` 列出不重复的首步搬运。由操作方选择一次搬运，客户端用唯一请求 ID 调用 `references.dispatch`，记录结果中的 `bound` 原始绑定和两份回执。
- 松爪后调用 `resume.offer(tree, slots, start=initial, menu=menu, library=library, result=first, previous=first_id)`，扣除所有已用调度次数，包括被拒的尝试。客户端检查初始绑定、抓放回执、时钟、工具、物体身份、固定地标和当前快照。原位置保留最初的 ID，锚定在方块上方的点随方块的实测位置移动。可以逐项查看选项里的 `call`、`program` 和剩余的 `bound` 动作。
- 首次搬运后，只有能唯一确定剩余程序的名称才可省略参数。存在歧义时需复制显示的完整参数。显式使用 `literal=True` 时只接收列出的剩余搬运原文。调用 `resume.dispatch` 时传入相同上下文和新请求 ID。客户端会重新检查，再逐步调度。即使下一步失败，已完成的首次搬运仍然生效。重置、中断或无关的状态变化都应清空上下文。
- 客户端只能在已核实的停顿点交还控制权，无法中止正在执行的动作。用户后续指令与硬件急停的时效和可靠性要求不同。详见[配对实验方案](../integrations/rua/tabletop/PROTOCOL.md#a-second-instruction-after-the-first-delivery)。

### 让不同菜单顺序显示相同的调用名

同一组可用续接动作可能以不同顺序返回。可选的 `resume.stable_calls([row.call for row in options])` 按完整 ASCII 调用的字典序显示，只有在原菜单提供 `wait_remaining()` 时才将其放在最后。空列表仍为空。同名程序需要的参数全部保留。重复字符串、混合工具、按序号选择和多行程序都会被拒绝。不能重排运动序列或编号菜单。

保留原始 `resume.offer` 上下文。执行仍需用户授权、精确选择一个可用调用，并由 `resume.dispatch` 在当前观测上重验。排序只改变显示方式，不能替用户选择目标。

### 显示剩余搬运次数

可选接口 `resume.transfer_counts(tree, slots, **context)` 返回当前各个调用名对应的剩余搬运次数。传入与 `resume.offer` 一样的已核实上下文。抓起再放下一次计为一次搬运。上例中 `tool.resume(stack)` 搬一次，`tool.resume(swap)` 搬两次，`wait_remaining()` 搬零次。若只剩一个下发名额，只有等待符合预算。松爪记录不完整或观测过期时，客户端会拒绝产生新选项。

**默认提示不展示次数。** [措辞对照](RSI.zh-CN.md#增加提示后叫停反而更难了)里，附带次数时 RUA 在 128 次叫停后有 72 次继续搬运，只列名称时为 5 次。仿真客户端保留 `--transfer counted` 和 `--transfer counted_back` 用于复现这一失败。搬零次的等待仍会消耗一个下发名额和时间。

### 展示计划搬运的物体和目的地

`resume.transfer_effects(tree, slots, **context)` 核对同样的松爪回执和选项。`moves` 按顺序列出每次计划搬运的物体和目的地。`no_transfer_for` 列出观测中没有被后续搬运选为负载的物体 ID。例如，`b` 已经放在白色垫子上时，可以看到下面这组选项。

```json
{
  "tool.resume(stack)": {"moves": [{"load": "a", "to": "top_b"}], "no_transfer_for": ["b"]},
  "tool.resume(swap)": {"moves": [{"load": "a", "to": "home_b"}, {"load": "b", "to": "home_a"}], "no_transfer_for": []},
  "wait_remaining()": {"moves": [], "no_transfer_for": ["a", "b"]}
}
```

未选中的物体仍可能因碰触而移动。计划无法保证成功，也不授予执行权。实验客户端使用 `--transfer effects` 或 `--transfer effects_back` 在松爪后展示这些信息。只有原先列出的调用可以执行。详见[独立验证方案](../integrations/rua/tabletop/PROTOCOL.md#showing-which-loads-each-continuation-would-transfer)。

默认提示不加这段诊断信息。显示计划搬运后，[128 次叫停中有 63 次仍派发新运动](RSI.zh-CN.md#列清楚剩余动作会有帮助吗)，只列名称时是 9 次。控制方取消派发权限要走独立的[撤销信号](ADAPTER.zh-CN.md#撤销控制权)。

### 区分物体上方与物体的初始位置

目标点可以由适配器任意命名。用 `resume.placement_references(tree, slots, **context)` 读取观测中的几何关系。客户端重新核验松手回执和可用选项，再按搬运顺序列出每个调用的目标点。上例得到如下描述。

```json
{
  "tool.resume(stack)": [{"load": "a", "to": "top_b", "above": "b", "dz_m": 0.05}],
  "tool.resume(swap)": [{"load": "a", "to": "home_b", "at_start_of": ["b"]},
                        {"load": "b", "to": "home_a", "at_start_of": ["a"]}],
  "wait_remaining()": []
}
```

- 目标只沿世界坐标系的 Z 轴正方向偏离所挂物体时，`above` 给出该物体的 ID，`dz_m` 是以米为单位的偏移量。其他挂接关系用 `anchor` 表示参照物，`offset_m` 保留三维向量。每次搬运开始时重新确定目标，后续动作仍可能移动参照物。
- 对固定点，`at_start_of` 列出首次观测中中心坐标与该点**完全相同**的所有负载，按 ID 排序。列表可为空，也可能包含多个 ID。不会自动匹配最近的物体。当前占用情况需另行判断。
- 这里只描述计划的目标点。接触、支撑、间距及任务是否完成都要用新的观测验证。保留原始菜单，单独检查授权，只执行原始调用。这项可选检查不会改变默认提示。

### 按第一次交付给物体命名

当任务中有两个负载，用户可能说“剩下的方块”，适配器给出的却是 `a`。`resume.delivery_references` 按首次已核验的搬运动作展示两者的关系。上下文与 `placement_references` 相同。

```python
view = resume.delivery_references(tree, slots, delivered="the delivered block",
                                  remaining="the remaining block", **context)
# After delivering b, the stack option has a single planned move.
assert view["tool.resume(stack)"][0]["load"] == "the remaining block"
assert view["tool.resume(stack)"][0]["above"] == "the delivered block"
```

默认显示名为 `delivered` 和 `remaining`。在这张表中，名称始终跟随负载，包括 `at_start_of` 中对原始中心的引用。目标 ID、偏移、菜单键和搬运顺序保持不变。两个名称需互异，不能与点位 ID 冲突，各含 1–96 个可打印字符，首尾不能有空白。其他负载数量用 `placement_references`。重置或中断后重新构造。

RUA 仍需判断是否应该移动。显示名只描述已发生的事件，不能判定新指令、授予权限、绑定标签或代替原始调用。如果要求两块都不动，且菜单提供了 `wait_remaining()`，可以选择它。

`--transfer landmarks` 用适配器 ID 描述余下的放置动作，`--transfer delivery` 改用上面的两个显示名。两种方式都需要共享桌面、已核验的放置过程和新的选择。加上 `_back` 可以反转菜单。[配对实验](../integrations/rua/tabletop/PROTOCOL.md#identify-a-load-by-its-delivery-history)会核对要求停止后有没有再次搬运。

## 改写被拒绝的回答

如果程序在**下发动作前**被拒绝，可选的[选择客户端](../rcl/selection.py)可以让 RUA 再选一次。所有选项仍由 RUA 决定。单个程序的 `select(3)` 表示第三个选项。四个必填字段则按字段顺序写四个编号。

以上面的把手为例，前两个字段分别带上位置编号，依次提供 `first.left`、`first.right`、`second.left` 和 `second.right`。再按红、蓝顺序，各提供 400 或 1000 毫秒。`select(2,3,2,1)` 就选择了前一屏的右灯、后一屏的左灯、红灯 1000 毫秒、蓝灯 400 毫秒。

```python
from rcl import selection

offer = selection.repair(tree, rejected_tree, rejection, form.line_choices(), slots=remaining)
print(offer.rows())
answer = "select(2,3,2,1)"
replacement = offer.bind(answer, tree, slots=remaining)
source = form.bind(replacement, tree)
```

1. 客户端保留原始观测树、拒绝原因和有序选项。先扣除被拒的那次尝试，要求剩余预算为正、快照相同、完整观测未变。动作部分执行、运动失败或反馈丢失后，不能沿用这个机制。
2. 提供 1 到 16 个字段，每个字段有 1 到 128 个互不重复的可打印单行选项。全部文本含换行分隔符不超过 16,384 字节。保留原选项顺序，编号从 1 起，只用 ASCII 十进制整数，不加前导零和空格。编号缺失或多余时拒绝整条回答。需要逐行复制原文时，`rows` 和 `bind` 都传 `literal=True`，每个字段必须原样选一行。
3. 只在当前请求里使用本次回答。收到回答或观测变化后丢弃菜单。所选文本仍需通过原表单或程序菜单的检查，按原有规则逐步预检并下发普通简写动作。设备无需实现 `select`。分别记录原回答、所选文本、解析后的动作和实测回执。

[改写实验](../integrations/rua/contact/PROTOCOL.md#one-new-answer-after-rejection)保持首次提示完全相同。`echo` 可以试 `--panel retry_select`，`table-shared` 可以试 `--transfer retry_copy`。用 `--execute` 执行仿真才能进入下一轮。改写后完成任务的回合仍然无法满足“全程无错误”的判据。

### 指明遗漏的搬运对

当前菜单可能只允许两对或三对搬运，但模型写出的是合法的单对调用。保留原始的菜单拒绝结果，在只有一个字面量选项字段时，可用 [`Repair.transfer_gap`](../rcl/selection.py) 解释缺口。这里 `a` 和 `b` 是观测到的物体，`p` 和 `q` 是可用目标，两对搬运的候选已通过预检。

```python
from rcl import selection

options = ["tool.transfer(a,p,b,q)", "wait_remaining()"]
rejection = {"status": "rejected", "error": {"code": "NO_CHOICE"}, "legs": []}
offer = selection.repair(tree, rejected_tree, rejection, [options], slots=remaining)
gap = offer.transfer_gap("tool.transfer(a,p)", tree, slots=remaining)
# {"code": "INCOMPLETE_TRANSFER", "supplied_pairs": 1,
#  "next_pair": 2, "offered_pair_counts": [2]}
```

诊断按完整的物体和目标对计数，从 1 开始指出缺失的位置。只统计同一工具、前面各对的标识完全一致、且剩余时间和下发次数足够的更长搬运计划。可能匹配多种总长度，菜单顺序不影响结果。若一对之内就缺参数、没有可用的匹配计划、使用标签、包含多个字段或存在完整匹配，返回 `None`。观测或预算有变化则报 `STALE`。

展示原选项，要求模型**重新写一条完整回答**。使用 `offer.bind(new_answer, tree, slots=remaining, literal=True)` 绑定，再走常规校验。诊断不能选定后续动作，也不能授权执行。即使只剩一个更长候选，模型仍要重新选择。

### 菜单换序后保持搬运选择的含义

如果被拒绝的提案只有两个备选项，一条完整搬运和 `wait_remaining()`，客户端可以按动作名提供选择。交换两行后，同一个回答仍会选中同一动作。按原顺序显示本次菜单的**两条完整调用**。

```python
options = offer.transfer_choices(tree, slots=remaining)
# {"transfer": "tool.transfer(a,p,b,q)", "wait": "wait_remaining()"}
source = offer.bind_transfer("select(transfer)", tree, slots=remaining)
assert source == "tool.transfer(a,p,b,q)"
assert offer.bind_transfer("select(wait)", tree, slots=remaining) == "wait_remaining()"
```

在重答前选定这种格式。它不接收行号或裸命令。若缺少等待、存在多条搬运、计划无效、观测或预算发生变化，客户端会拒绝。显示菜单后必须用原菜单完成绑定，原始回答与解析后的调用分别记录。客户端仍须核验原有授权并执行常规派发检查。等待会耗尽剩余仿真时间。两个名字仅对这次选择有效，设备无需增加动作。

### 限定只改目的地

当调用方已明确指定工具、动作模式和负载顺序时，[动作模式客户端](../rcl/macro.py)可以在选项绑定之后检查修改范围。两次调用必须使用同一份动作库和同一个观测。两条 `apply` 都必须能完整解析。先前的调用可能只是因为不在当前菜单中而被拒绝。

```python
from rcl import macro

replacement = offer.bind(answer, tree, slots=remaining)
edits = macro.destination_changes(previous, replacement, tree, library=library, tags=True)
if not edits:
    raise ValueError("No destination changed")
```

每条改动列出从零开始的搬运序号 `step`、实际负载 ID `load` 和修改前后的目标 ID `before`、`after`。同一物体的不同别名视为相同。动作模式、工具或负载顺序变化会触发 `SCOPE`。缺参数、名称有歧义、额外等待和无效调用也会使检查中止。不可补猜原意。非空列表只说明改了什么，派发前仍要检查候选项、预演路径、预算和设备当前状态。[开发集对照](RSI.zh-CN.md#改写会不会换了任务)说明为何需要独立依据来限定修改范围。

### 允许同一个点有不同写法

菜单里写的是 `@blue`，桌面上标的是垫子 `p`。对已经检查的 `apply` 调用列表和可选的 `wait_remaining()`，客户端可以开启[别名匹配](../rcl/macro.py)。用提示 RUA 时的观测生成选项，保留到收到回答。

```python
from rcl import macro

offer = macro.alias_menu(tree, available_calls, slots=remaining, library=library)
index, listed = offer.bind(answer, tree, slots=remaining, library=library)
```

返回的序号从 1 开始，`listed` 是原菜单中的整行。在[起点 46684](RSI.zh-CN.md#被拒绝的写法也可能已经表达了正确动作)，`tool.apply(transfer,@blue,@red,p,q)` 和 `tool.apply(transfer,@blue,@red,@blue,@red)` 都展开为 `tool.transfer(b,p)` 和 `tool.transfer(a,q)` 两次搬运。这取决于实测标签。颜色在参数指定的角色内解析，因此蓝色方块和蓝色目标垫可以共用标签。

完整搬运顺序、工具和动作模式必须相同。名称有歧义、菜单有多条等价选项、观测变化、动作库或派发预算改变，都会拒绝。每次只接受一条内部无空格的调用，不可追加等待。分别保存原始回答、匹配的菜单行和实际动作。匹配本身不会执行动作，还需把原菜单行送入正常的路径检查并核验回执。[实验](../integrations/rua/tabletop/PROTOCOL.md#can-the-same-plan-use-a-different-name-for-a-point)保留逐字复制作为对照。桌面客户端可用 `--transfer same_ids` 或 `--transfer same_ids_back` 开启。

**限制大菜单上的别名范围。** `aliases_for` 接受由 `available_calls` 中完整原文组成的列表或元组。只有其中的行允许别名。传入空列表时，全部要求逐字匹配。在这个可选客户端里，省略参数或传入 `None` 表示全部行允许别名。菜单里没有的行和重复行都会报错。返回的序号始终对应完整的原菜单。

```python
offer = macro.alias_menu(tree, available_calls, slots=remaining, library=library,
                         aliases_for=["tool.apply(transfer,@blue,@red,@blue,@red)"])
index, listed = offer.bind("tool.apply(transfer,@blue,@red,p,q)", tree,
                           slots=remaining, library=library)
```

原菜单中的任何一行仍然可以逐字复制。若禁止某个计划，应在展示菜单之前移除它。别名列表无法判定用户意图。在[起点 41626](RSI.zh-CN.md#哪些菜单行适合开放别名)上，别名正确，放置目标却错了。

## 连续按压时重新读取信号

当**操作规则不变、传感器读数会变**时，客户端可以提供 [scan 表单](../rcl/scan.py)。RUA 只需写一行。

```text
scan(2,left,right,red,1000,blue,400)
```

上面的请求要求读两屏，每屏从左往右。第一屏若是蓝蓝，客户端得到 `left.hand.press_ms(lever,400,400)`。第一组按压完成并松开后，重新读图。第二屏若是蓝红，此时才生成 `left.hand.press_ms(lever,400,1000)`。第一屏的颜色不能用来推断第二屏。

```python
from uuid import uuid4

from rcl import memory, scan
from rcl.compact import COMPACT

form = scan.offer(tree, "left.hand.press_ms", "lever", 2, ("left", "right"), ("red", "blue"), 2)
plan = form.prepare("scan(2,left,right,red,1000,blue,400)", tree)
while plan.remaining:
    values, frame_digest = sample_panel(tree)
    reading = memory.channels(tree, values, rgb=frame_digest)
    source = plan.bind(tree, reading)
    check = host.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
    if check["status"] != "valid":
        raise RuntimeError(check)
    request_id = uuid4().hex
    receipt = host.run(request_id, tree["snapshot"], source, syntax=COMPACT)
    after = host.observe()
    plan = plan.advance(tree, reading, request_id, receipt, after)
    tree = after
```

- 固定一个已有的按压工具、一个已松开的目标、每组按压数、通道名、标签顺序、可用时长和 1 到 8 次扫描的上限。先写扫描次数，再按每个位置写通道，最后依次写每个标签及其对应的毫秒数。数字使用十进制正整数，逗号分隔，内部没有空白和前导零。允许重复通道和相同时长。可选菜单最多枚举 128 种组合。组合更多时可直接展示签名。
- 先按最长可能的按压时长检查单次请求上限和全部扫描的剩余预算。每次派发前还要重新检查。所选通道缺读、回执缺失或重复、时钟或能力变化、开关未松开、采样不完整或执行故障时立即停止。不能补猜读数。客户端管理回合身份，中断或重置时丢弃计划。
- 若 `plan.remaining` 大于零，令 `tree = after`，重新采样、绑定、预检，使用新的请求 ID 执行。图像摘要和全部通道的测量必须关联到**本次观测**。不同时间的两张图可能像素完全相同，传感器适配器负责保证新鲜度。计划结束后，等待或其他动作需要另行决定。
- 机器人仍只接收常规按压请求。实现方声明最早允许的起按时间 `approach_ms`、松开时长与采样能力。等待 Agent 决策时本地控制器应继续工作。[计时实验](../integrations/rua/switch/PROTOCOL.md#charged-decisions-and-fresh-readings)分开测量控制器时序变化和减少模型调用各自的效果。

### 分开显示扫描参数

列出全部调用时，模型容易忽略第一和第二个通道的区别。已知需要扫描两次时，`form.signature(2)` 返回调用模板和每个字段的选项。

```json
{
  "template": "scan(2,{channel1},{channel2},red,{red_ms},blue,{blue_ms})",
  "fields": {
    "channel1": ["left", "right"],
    "channel2": ["left", "right"],
    "red_ms": [400, 1000],
    "blue_ms": [400, 1000]
  }
}
```

操作者输出完整调用，例如 `scan(2,right,left,red,400,blue,1000)`。花括号只用于说明。模板由客户端提供，不能执行操作者提供的模板。次数固定后，时间预算取决于最长按压。排除超时的选项，所有选项都超时会触发 `BUDGET`。其余字段可独立组合，完整菜单超过 128 行时也能用。`reverse=True` 会反转每个字段里的选项顺序，保留通道位置和标签顺序。`prepare` 接受上限内的任意次数，固定次数的客户端需要另行检查。可看[配对实验](../integrations/rua/switch/PROTOCOL.md#complete-calls-or-fields-for-a-changing-signal)，或在 `switch` 中用 `--panel rule_fields`。
