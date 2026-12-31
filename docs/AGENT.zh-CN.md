# 用 RCL 接入 RUA

[English](AGENT.md) · **简体中文** · [简写语法](COMPACT.zh-CN.md) · [实现机器人](ADAPTER.zh-CN.md) · [视觉操作](VISION.zh-CN.md)

把当前观测、任务和**现在能用的动作**交给 RUA。RUA 写源码。客户端管理会话、快照、请求 ID、尝试次数和执行授权。机器人负责本地控制，返回实测结果。即使每个动作都准确到位，选错物体仍然会让任务失败。

## 试一下两种重试

在仓库根目录用 Python 3.10 或更新版本运行。示例使用两个内存驱动和两份预先写好的草稿，无须安装模型或仿真器。

```bash
python3 -m examples.recovery
```

任务是“用 800 毫秒把工具抬高 4 厘米，再用 800 毫秒闭合到一半”。第一份草稿的首行以 `40,800)` 结尾，时长漏写了单位。预检返回 `ARITY`，时钟没有前进。第二份草稿如下。

```rclc
tool.move_mm(up,40,800ms)
tool.gripper.curl_pct(50)
```

[示例程序](../examples/recovery.py)用独立提供的参考动作检查新草稿。接下来故意丢弃执行回执，在**同一会话**中重发**内容完全相同的原请求**。以毫米和编码器计数为原生单位的两个驱动都得到下表的结果。

| 驱动响应 | 实测抬高 | 最终闭合度 | 已执行时间 | 重试额外时钟步 |
| --- | ---: | ---: | ---: | ---: |
| 全行程 | 40 mm | 50% | 1,600 ms | 0 |
| 只走 80% | 32 mm | 0% | 800 ms | 0 |

第二种响应在闭爪前就触发了 `OUT_OF_TOLERANCE`。机械臂已经抬高 32 毫米，若换 ID 再做一次相对运动，就可能抬过头。这里成功找回的正是一份动作失败回执。

## 通过 MCP 做一次决策

在[同一个服务会话](ADAPTER.zh-CN.md#3-供-rua-操作)上调用所有工具。[简写客户端](../examples/compact.py)演示了预检与执行，[视觉客户端](../examples/vision.py)会让本地模型写草稿。两者都可以参考以下步骤。

1. 调用 `rcl_observe()` 和 `rcl_catalog()`。核对两者的快照和目录声明的 `compact/0.4` 语法。读取已启用路径、单位、坐标系、取值范围、锁、时钟和测量值。需要视觉时按需读取 `rcl://camera/{snapshot}`。若观测不一致就重新读取。
2. 给 RUA 提供指令、相关测量、上次回执和完整调用路径。每次只让它写一个有界批次。只有明确要求同时开始且资源互不冲突的动作才用 `parallel(...)`。下一步依赖新观测时结束当前批次。
3. 调用 `rcl_check(snapshot,source,syntax="compact/0.4",preview=true)`，核对展开后的动作和时长。有独立参考动作时还可调用 `rcl_compare`，发现差异先复核。预检成功不会锁定资源。
4. 得到执行授权后，保存完整请求，再调用 `rcl_run(request_id,snapshot,source,syntax="compact/0.4")`。每次新下发分配新 ID。串行调用，记录回执并重新观测，核对请求 ID、前后快照、测量、耗时和剩余预算。
5. 单独判断任务是否完成。抓取要检查指定物体、夹爪受阻、抬起和释放。移动要检查路线、接触和在终点停留的时间。评分器的隐藏数据不能进入模型提示。

| 发生了什么 | 客户端怎么做 |
| --- | --- |
| 本地表单或 `rcl_check` 在下发前拒绝 | 对照错误和指令检查草稿。新草稿仍要基于当前观测完整预检。重复同一份无效草稿不会推进动作。 |
| `rcl_run` 返回 `rejected` | 保存该 ID 的拒绝回执，检查原因。改写后使用新 ID。观测过期时重新读取。 |
| 不知道 `rcl_run` 是否执行 | 只有原会话还在时，才可以用完全相同的 ID、快照、语法和源码重试。如果第一次没送达，这次可能实际执行。身份或状态不确定时禁止继续下发新动作。重置场景或重启服务后，无法取回原先的内存回执。 |
| 收到 `failed` 或 `interrupted` | 保留已经发生的动作，丢弃未执行的后续程序。重新观测再规划。设备状态无法确认时交给控制方处理。 |
| 用户修改了任务 | 丢弃旧草稿，重新核对已完成的部分。控制方显式[撤销控制权](ADAPTER.zh-CN.md#撤销控制权)能阻止新的动作组，已获准执行的一组仍可能完成。 |

## 接收方能直接读懂哪种写法

| RUA 输出 | 谁处理 | 设备最终收到的动作 |
| --- | --- | --- |
| `left.hand.move_mm(up,40)` | 支持简写的宿主 | 一次经过预检的平移 |
| `@other.hand.index.move_mm(up,6)` | [成对部件选择器](#用同一只手还是另一只手) | 在明确配对的另一侧执行所选的单条简写动作 |
| `wait_remaining()` | 明确启用了该能力的简写宿主 | 按实测剩余时间保持到任务结束 |
| `body.visit(@red,@blue)` | 可选[路标客户端](../rcl/visit.py) | 每段重新查找路标并下发一次 `body.go(id)` |
| `tool.transfer(a,spare,b,home_a,a,home_b)` | 可选[搬运客户端](../rcl/transfer.py) | 六次分别预检的抓取或释放 |
| `tool.apply(transfer,@blue,@red,p,q)` | 可选[动作模式客户端](../rcl/macro.py) | 按角色解析方块和圆垫，分别检查并派发每次抓取和释放 |
| `tool.resume(stack)` | 可选[续做客户端](../rcl/resume.py) | 核实已松爪，再抓起另一块，叠到第一块上 |
| `tool.expect_pickups()` | 可选[规划检查](CONTACT.zh-CN.md#核对完整抓取顺序) | 拒绝包含抓取的方案。需要等待时仍须单独调用。 |
| `scan(2,left,right,red,1000,blue,400)` | 可选[扫描客户端](../examples/scan_client.py) | 每块面板一组按压，松开后重新读图 |

只向模型展示已实现的写法。客户端要先展开调用，再把具体动作交给简写宿主。以上面的 `apply` 为例，[两种拼法](RSI.zh-CN.md#换一张桌子验证等价名称)在同一个起点可能表达相同的搬运，换个布局就可能变成不同动作。每个参数都要根据当前观测树绑定。遇到拒绝时，不可猜测缺失的动作。绑定、测量和失败条件见[接触与移动约定](CONTACT.zh-CN.md)。

## 用同一只手还是另一只手

可选的[成对部件选择器](../rcl/peers.py)在一次决策中提供两个名字。`@same` 指向已有证据确认的部件根节点，`@other` 指向应用指定的这一对中唯一的另一个部件。两条路径必须都存在，子树不能重叠，角色必须相同。例如，可以明确指定两只手、两个夹爪或身体两侧。客户端保存本次请求的原始选项，只向 RUA 展示说明。如果前次动作涉及多个部件，或配对关系不明确，就要求指定具体目标。

```python
from rcl import MockRobot, peers
from rcl.compact import COMPACT
from rcl.receipt import verify_success

robot = MockRobot()
first = robot.observe()
source = "left.hand.index.move_mm(up,6)"
receipt = robot.run("first", first["snapshot"], source, syntax=COMPACT)
current = robot.observe()
verify_success(first, source, receipt, current, request_id="first", syntax=COMPACT)
origin = receipt["reports"][0]["action"]["target"].split(".")[0]
counterpart = {"left": "right", "right": "left"}[origin]
options = peers.offer(current, origin, counterpart, [
    "left.hand.index.move_mm(up,6)",
    "right.hand.index.move_mm(up,6)",
    "wait_ms(800)",
])
print(options.describe())
answer = "@other.hand.index.move_mm(up,6)"
bound = options.bind(answer, robot.observe())
assert bound == "right.hand.index.move_mm(up,6)"
print(robot.check(current["snapshot"], bound, syntax=COMPACT))
```

示例直接给出第二次选择，停在预检。接入智能体时，改由 RUA 选择，再用原快照和新的请求编号派发绑定后的简写指令。[测试](../tests/test_peers.py)涵盖人形与双臂设备。厂商适配器沿用原来的观测、能力检查、派发和实测回执接口。

客户端接收 1 至 128 个选项，每项为两个子树之一上的单个简写动作或一条 `wait_ms`。所有选项都要根据当前树校验。上次动作已核验并不授予下一次执行许可。观测一旦变化，即便快照编号被复用，原选项也会失效。参数内部不替换名字。每个选项都明确写出方向和距离。例如，支持解剖方向时，两侧可以将同名方向映射到不同的轴。保留模型的选择，并在设备端重新检查。

## 给简写模型的简短提示

客户端提供本回合已核对的目录。默认 `rcl` 语法需使用[核心规范](../SPEC.zh-CN.md)中的形态规格头。[同一套目标选择逻辑](../examples/rua.py)可用于单臂和人形机器人。

```text
读取当前测量和剩余时间。只选择这个目录里启用的动作。
复制包含左右侧和部位的完整调用路径。使用函数名中标明的单位。
按顺序执行的动作之间换行。只有同时开始才用 parallel(...)。
当下一步取决于新测量时，在这里结束当前批次。
若被拒绝，核对错误和原始要求后再写新草稿。
请求 ID、重试和下发由客户端负责。
```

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
