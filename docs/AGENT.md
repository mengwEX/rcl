# 用 RCL 接入 Agent

把 `observe`、`check` 和 `run` 注册为三个工具，绑定在同一会话上。宿主负责快照和请求 ID 的传递。模型只写 RCL 源码，业务层可以用 Python、Lua 或 JavaScript 调用宿主。一次工具调用可以提交多组动作。

## RUA 推荐入口

[从中文指令到 MuJoCo 动作](VISION.zh-CN.md)展示了本地模型通过 MCP 读取同一快照的图像和状态、生成程序、复核目标并读取实测回执的过程。先预览，显式传入 `--execute` 才会执行。

在同一会话增加两个只读工具 `rcl_catalog` 与 `rcl_compare`。客户端示例见 [examples/compact.py](../examples/compact.py)，完整语法见[简写规范](COMPACT.zh-CN.md)。选择 `syntax="compact/0.4"` 后可直接写动作。宿主传递快照和请求 ID，模型只接触可用签名、任务指令、观测和本回合回执。

```text
先读取能力树和动作目录，核对快照。复制包含左右侧和部位的完整调用路径。
使用目录给出的单位。移动用正数毫米，转动用有符号角度，闭合用绝对百分比。
前一组完成后再行动，用点或换行。同时开始必须用 parallel(...)。
预检不通过时，读错误并重新计划。只有明确要求的时长才写在末尾并加 ms。
超时用原 ID、快照、语法和源码重试。执行结束后读取实测值，再判断任务是否完成。
```

若有独立的预期动作，可在下发前调用 `rcl_compare`。两者不一致时先检查差异，不能自动替换。在受控复核实验里，完整预览对小模型有负面影响，因此预览默认关闭。参见[实验与复现](../integrations/rua/README.zh-CN.md)。

## 供 RUA 使用的 0.2 接口

当前版本请先读[通用规范](../SPEC.zh-CN.md)和[适配指南](ADAPTER.zh-CN.md)。通过 MCP 启动 [RCL 服务](../scripts/rcl-mcp)后，把以下约定交给 RUA。

```text
先调用 rcl_observe，读取 profile、nodes、scene 和 snapshot。只选择实际启用的动作。
以返回的 profile 作为源码头。世界坐标读 scene.sites 和 scene.objects，时间遵循 tick_ms。
对指定目标选取支持 reach 的控制点，检查 modes、工作空间、锁、min_ms 和 max_ms。
若缺少能力就说明原因。不得把手腕到点、手指闭合、物体接触和任务成功混为一谈。
调用 rcl_check(snapshot,source)。通过后用同一快照和源码调用 rcl_run(request_id,snapshot,source)。
每批后重新观测。超差时根据新位置重算，超时后禁止换 ID 重发。remaining_ms 为零时结束。
```

[可运行的 RUA 侧客户端](../examples/rua.py)在两个不同规格上使用同一选择逻辑。以下保留 0.1 模拟机示例。

## 可直接用于提示词的 0.1 约定

```text
你通过 RCL humanoid/0.1 控制一台人形机器人。

1. 先用 observe 读当前身体能力树。只调用实际存在且 enabled 的动作。
   左右以机器人自身为准。检查每个动作的坐标系、参数范围、时长和锁。
2. 仅生成以 rcl("humanoid/0.1") 开头的链式脚本。
   .路径.move(方向, 距离, body或hand, 时长) 是相对平移。
   .路径.rotate(x或y或z, 有符号角度, body, 时长) 是相对旋转。
   .路径.curl(百分比, 时长) 是绝对闭合度，0% 张开，100% 闭合。
   .路径.step(水平方向, 距离, body, 时长) 是指定脚迈一步。
   .wait(时长) 延迟下一步。时长用整数ms，距离用mm/cm/m，角度用deg/rad。
   方向用 forward/back/left/right/up/down。body 的 +X 前、+Y 左、+Z 上。
   hand 的 +X 指向中指，+Z 指向手背。正 Z 旋转把前方转向左侧。
3. 用 .parallel(动作, 动作) 同时启动 2 到 4 个资源无冲突的动作，
   括号内的动作没有前导点。其他动作依次执行。最多 32 项且计划总时长不超过 10 秒。
4. 只批量提交不依赖新信息的步骤。在需要确认物体、接触或姿态处结束批次。
   目标部位缺失时说明能力缺口。禁止用另一个部位、增大力或扩大行程来代替。
5. 用本次快照 check，成功后用相同快照和源码 run。读取报告并重新 observe。
   请求超时且结果未知时用原 ID 和原内容确认结果。不要以新 ID 重放相对动作。
   超差后根据实测状态评估剩余目标。没有足够观测就停止并说明缺少什么。
```

## 一条任务在两台设备上的处理

用户说“抬起左手 8 厘米，食指弯到一半”。先找到 `left.hand` 及 `left.hand.index`。两个动作共享资源，因此顺序执行。

```rcl
rcl("humanoid/0.1")
  .left.hand.move(up, 8cm, body, 700ms)
  .left.hand.index.curl(50%, 300ms)
```

- 在 `dex` 上预检成功，预计耗时 1000 ms。执行后检查两条报告。
- 在 `grip` 上，能力树没有 `left.hand.index`。应报告“这台设备能抬左手，但没有可独立控制的左手食指”。如果仍提交整批，宿主在第 1 步预检时报 `NO_TARGET`，第 0 步也不会执行。

用户如果只要求“抬起左手并合拢一半”，两台设备都可以使用 `left.hand.curl(50%, 300ms)`。整手闭合和单指闭合是两个不同目标。

## 在 Python 里完成一轮

```python
from rcl import MockRobot

robot = MockRobot("dex")
tree = robot.observe()
source = 'rcl("humanoid/0.1").left.hand.move(up, 8cm, body, 700ms)'
preview = robot.check(tree["snapshot"], source)
if preview["status"] == "valid":
    result = robot.run("lift-1", tree["snapshot"], source)
    latest = robot.observe()
    print(result["status"], result["reports"], latest["snapshot"])
```

[补偿示例](../examples/feedback.py) 展示一次有限的重新规划。可以记录 `任务、初始树、源码、预检结果、回执、结束树` 作为模型训练或回归测试样本。保留失败样本、设备型号和观测来源，明确区分模拟数据与真机数据。任务结果要单独标注，例如闭手成功不能直接标成“杯子已拿稳”。
