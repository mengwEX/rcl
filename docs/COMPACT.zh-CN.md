# RCL 简写语法 0.4

[English](COMPACT.md) · **简体中文** · [通用规范](../SPEC.zh-CN.md) · [设备适配](ADAPTER.zh-CN.md) · [实验记录](../integrations/rua/README.zh-CN.md)

**适用范围**　RUA 可以在请求里显式选择 `compact/0.4`。默认的 `rcl` 仍然要求规格头、显式单位和时长。机器人继续声明自己的形态规格，例如 `humanoid/0.2`。两种语法编译成同一份[程序结构](../schemas/program.schema.json)，共用驱动和[回执格式](../schemas/receipt.schema.json)。

双臂客户端可以选择[移动时重复夹爪闭合目标](DUAL-ARM.zh-CN.md#移动时重复夹爪闭合目标)。先绑定回答，再按普通简写语法解析。

## 第一段程序

先站稳两秒，再同时抬高双手 100 毫米，最后把左手食指弯曲到标定行程的 70%。

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

[同一份文件](../examples/sim/gesture.rclc)在 H1Hand 上用时 3,600 毫秒，在 G1 上用时 4,800 毫秒。双手共用一个 800 毫秒的动作组。G1 声明手指控制至少需要 2,000 毫秒。没有独立手指的 H1 在站立前就拒绝整批。驱动应依据自身控制器如实公布范围和最短执行时间。

```bash
.venv/bin/python -m rcl.sim catalog --task stand --robot g1
.venv/bin/python -m rcl.sim check examples/sim/gesture.rclc --task stand --robot g1 --syntax compact/0.4 --preview
.venv/bin/python -m rcl.sim run examples/sim/gesture.rclc --task stand --robot h1hand --syntax compact/0.4
```

## 语法

使用 UTF-8，建议扩展名 `.rclc`。宿主不靠文件名选择语法。[Core](../SPEC.zh-CN.md) 的标识符、注释、大小限制和错误语义仍适用。即使只有一只机械臂，也必须写完整路径。不写规格头，首个动作前不加点。

```ebnf
program   = group, { separator, group } ;
separator = "." | line_break ;
group     = call | "wait_ms", "(", integer, ")" | "wait_remaining", "(", ")"
          | "parallel", "(", call, ",", call, { ",", call }, ")" ;
call      = target, ".", verb, "(", [ values, [ ",", duration ] | duration ], ")" ;
target    = name, { ".", name } ;
values    = literal, { ",", literal } ;
literal   = name | decimal | quoted_name ;
quoted_name = '"', name, '"' ;
duration  = integer, "ms" ;
integer   = 1..6 ASCII digits ;
decimal   = [ "-" ], integer, [ ".", integer ] ;
name      = [a-z][a-z0-9_]* ;
```

- **两个完整的外层动作组之间**用点号、LF、CR 或 CRLF 表示顺序执行。点号前后可有空白和 `//` 行注释。参数列表内部的换行只是空白，不能替代逗号。空格、直接拼接、分号或末尾多写一个点都不合法。
- 只有 `parallel` 表示同时开始。每组限 2 至 4 个资源锁互不冲突的调用，不可嵌套，组内不能等待。先完成的动作保持到组结束。普通动作或等待占一项，展开后的路径逐点计数，每批最多 32 项。总时长必须同时满足 10,000 毫秒上限和当前场景剩余时间。源码和展开结果各自不超过 16,384 个 UTF-8 字节。
- 只接受字面量，不接受正号、科学计数法、表达式、变量、循环或隐式单位换算。只有末尾的时长参数带单位。在目标部位后写 `move_mm(up,50,400ms)`，把 `50` 写成 `50mm` 会被拒绝。`wait_ms(400)` 只接受一个裸整数。等待和动作时长均为时钟周期的正整数倍。
- `wait_remaining()` 为可选写法。要求能力树和目录中都有 `"wait_remaining": true`，且场景有明确期限。可单独使用，也可作为最后一个顺序动作组。它展开为正时长等待，时长等于当前剩余预算减去此前各组的计划耗时。并行组按最长成员计时。剩余预算必须在单批 10000 毫秒以内。不能截断、拆分或在时钟耗尽、缺失时使用。整批要在同一快照上预检。前面任一组失败就不会执行等待。[搬运客户端](CONTACT.zh-CN.md)另有跨请求的显式等待简写。
- `quoted_name` 按需启用。观察和目录都带 `"quoted_names": true` 时，点位编号、方向或轴才可以加半角双引号。此时 `tool.sweep("block","goal")` 和 `tool.sweep(block,goal)` 展开结果相同。不能写字符串表达式、转义内容、任意文本、带引号的数字或路径，也不能改变单位。现有设备沿用原写法。
- 指定轨迹模式或包含途经点的 `path` 请用[标准 RCL](../SPEC.zh-CN.md)。简写没有提供某种拼写时，仍应查能力树确认设备是否支持相应功能。

## 逐组复核已提出的动作序列

Agent 一次写出多步、驱动需要逐步观察时，可用 `rcl.compact.group_plan(source, tree)`。只有整段提案通过初始快照校验才会返回结果。`plan.canonical` 是完整展开式，`plan.groups` 是由各组紧凑源代码组成的不可变元组。`parallel(...)` 始终保持为一组。解析器会识别路径内的点号、组间注释和调用内换行。

```python
from rcl.compact import group_plan

plan = group_plan("left.hand.move_mm(up,60,700ms).wait_ms(320)", tree)
assert plan.groups == ("left.hand.move_mm(up,60,700ms)", "wait_ms(320)")
```

先让驱动预检完整批次。逐组执行时，每组得到确认后重新观察，复核剩余计划，再用当前快照校验下一组源码。先前的展开式不能授权复用旧定位点、沿用截止时间变化前的时长，或直接派发动作。若执行结果不明或指令改变，先停下并核对实际情况。这个辅助函数不发送命令、不产生执行回执，也不判定任务是否完成。

## 运动时长与停顿

要求工具用 640 毫秒完成移动，就把 `640ms` 放在**动作参数里**。若接着还要停 320 毫秒，再写下一组。

```text
left.tool.move_mm(up,36,640ms)
wait_ms(320)
```

两组共用时 960 毫秒。省略动作末尾的时长会沿用设备默认值。后续等待不改变前一次运动的时长。

通过 MCP 调用 `rcl_durations(window_ms=160)`，也可以在本地调用 `rcl.usage.durations(tree, window_ms=160)`。省略 `window_ms` 时只按设备时钟计算。可选窗口是 1 到 10,000 毫秒的整数。核对 `snapshot`、`profile`、`syntax` 与动作目录一致。调用名称和单位都沿用原目录。

可运行 `python3 -m rcl durations --window-ms 160` 或 `.venv/bin/python -m rcl.sim durations --task stand --fingertips --window-ms 160`。使用 `rcl.sim serve` 时单独发送一行 `{"method":"durations","window_ms":160}`。快照变更后重新核对[响应](ADAPTER.zh-CN.md#显示动作时长参数)。

- `step_ms` 取设备步长和执行窗口的最小公倍数。设备每 40 毫秒一步、每次下发四步时，间隔为 160 毫秒。
- 将 `calls` 模板里的 `Nms` 替换为整数和字面后缀 `ms`。单个动作的可用时长从 `first_ms` 到 `last_ms`，含两端，每次增加 `step_ms`。`default_ms` 保持不变。若 `default_fits` 为假，须显式指定时长。无法准确满足请求的时长应拒绝。
- `wait` 使用整数参数 `wait_ms(N)`，剩余时间不足一个窗口时为 null。`omitted` 列出固定时长、单独按压规则或没有可用窗口的调用。这些调用仍由普通动作目录说明。

范围只对当前快照下的单次调用有效。完整程序仍须由驱动预检截止时间、平衡、可达性和资源冲突。[示例客户端](../examples/durations.py)可运行 `.venv/bin/python -m examples.durations --model h1hand`，也可把模型换为 `counts` 或 `mm`。它先比较耗时 1,200 毫秒的移动和耗时 800 毫秒的移动加 400 毫秒停顿，再执行前者。人形在比较前先站稳两秒。

## 先规划时序，再填动作

规划层可以先决定哪些动作同时开始，再选设备调用。[时序工具](../rcl/timeline.py)是可选的，输入一行各组的动作数和明确要求的等待。对站立仿真器读取 `tree = robot.observe()` 后，下面的计划依次执行一个动作、两个同步动作、等待 320 毫秒、再执行一个动作。

```python
from rcl import compile_rcl, timeline
from rcl.compact import COMPACT, expand

timing = "1 2 wait_ms(320) 1"
rows = """body.stand(2000ms)
left.hand.move_mm(up,100)
right.hand.move_mm(up,100)
left.hand.index.curl_pct(70)"""
source = timeline.bind(timing, rows, tree)
timeline.check(timing, compile_rcl(expand(source, tree)))
preview = robot.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
```

每组用一个 1 到 4 的数字表示动作数。各项用空格或制表符隔开。等待使用无前导零的正整数毫秒。按序填入动作，每行一条无注释的简写调用，且每行只能展开出一个动作。等待只写进时序行。若整段只有等待，`rows` 传空字符串。展开后仍然受 32 项和 10,000 毫秒总预算限制。

`bind` 根据这次观测逐行检查，再校验整批。资源冲突、手指不存在或行数错误都会在派发前拒绝整批提议。示例只生成常规简写程序并调用 `check`。这套动作在 MuJoCo 的 H1Hand 上实测 3,920 毫秒，在 G1 上实测 5,120 毫秒。H1 缺少手指，在绑定时就拒绝了程序。

如果另有独立编写的程序，可以把已通过校验的中间表示交给 `timeline.pattern(ir)` 查看各组动作数和等待，或用 `timeline.check(timing, ir)` 找出首个差异，错误码为 `TIMING`，组编号从 0 开始。它不比较动作目标、运动时长或实测效果，还需[完整程序比较](../rcl/preview.py)和[回执核验](ADAPTER.zh-CN.md)。时序行留在客户端。设备仍接收普通简写程序，按原流程预检、授权并核对快照。

### 核对各个动作何时结束

用 1,120 毫秒移动，与先移动 800 毫秒再等 320 毫秒，总时长相同。后者需要更早到达。要在执行前核验，可将规划层提供的时间表与简写程序通过 `rcl_check` 后的标准源码交给 `timeline.check_clock`。

```python
from rcl import compile_rcl, timeline

expected = [{"do_ms": {"left.tool": 800}}, {"wait_ms": 320}]
ir = compile_rcl(checked["canonical"])
timeline.check_clock(expected, ir)
```

每行一组。`do_ms` 按目标部位写明各动作的总时长。`{"do_ms":{"left.tool":800,"right.gripper":320}}` 中两个动作同时开始，下一组在 800 毫秒后开始。较短动作的时长仍是 320 毫秒。组内目标顺序无关紧要。`wait_ms` 单独占一行。时间使用正整数毫秒。组宽、项目数和总时间沿用批次上限。解码外部 JSON 时应拒绝重复键。

`timeline.clock(ir)` 从校验后的中间表示提取上述各行。预期时间表应独立提供。若有差异，`TIMING` 给出首个不同组的从零开始编号 `step`、预期行 `expected` 和实际行 `actual`。缺行用 `null`。有差异就不要发送这批动作。匹配只证明目标部位和标称动作时长一致，不能确认动作种类、方向、各路径点时间、按住时长、负载下的实际到达时间或运动授权。可运行[三种设备的示例](../examples/durations.py)。

### 核对每个时长出现的次数

规划层可以每行写一组。`part=800ms` 表示部位动作时长，`+` 连接同时进行的动作，`wait_ms(320)` 单独占一行。只接受整数毫秒。这种客户端记法生成时间表数据，不执行机器人动作。

```python
from rcl import timeline

rows = timeline.read_rows("right.gripper=480ms + left.tool=800ms\nwait_ms(320)",
                          supplied_ms=[800, 480, 320])
assert rows == [{"do_ms": {"left.tool": 800, "right.gripper": 480}}, {"wait_ms": 320}]
```

若请求给每项操作都明确写了时长，将这些整数单独传给 `supplied_ms`。读取 JSON 时间表后也可调用 `timeline.check_durations(rows, times)`。每次等待计一次，同时动作则每个部位分别计。原始时长每出现一次只用一次，不能漏掉。例如，只提供 `[640]` 时，先写 `right.tool=640ms` 再写 `wait_ms(640)` 会报 `TIMING`。如果确实分别指定了两次 640 毫秒，就传 `[640, 640]`。单独一个 `?` 表示时间表不完整，不能绑定。

请求使用默认值、多个动作共用一个时长或只有总截止时间时，不适用这项检查。客户端应从独立来源取得时长，不能用提案反推。即使数值和次数全部对上，部位、顺序或分组仍可能有误。保留独立时间表的 `check_clock` 核对和设备预检。

### 绑定前核对参与部位

客户端独立知道哪些部位应同时动作时，可调用 `timeline.check_groups(rows, groups)`。按先后顺序提供分组，例如从已确认的任务计划读取。每个内层列表中的部位同时开始。明确的等待写成 `[]`。同一部位连续动作，就在不同组里重复列出它。

```python
from rcl import timeline

groups = [["left.tool", "right.gripper"], [], ["right.gripper"]]
rows = timeline.read_rows("right.gripper=560ms + left.tool=1040ms\nwait_ms(240)\nright.gripper=400ms",
                          supplied_ms=[1040, 560, 240, 400])
timeline.check_groups(rows, groups)
```

首组两个部位可以交换书写顺序。若把这两个部位拆成两行，或把末尾的运动换成 `wait_ms(400)`，即使每个时长都用得上也会失败。`TIMING` 会指出首个不符的 `step`，`expected` 与 `actual` 是排序后的部位列表，`null` 代表整组缺失。遇到差异时丢弃提案。若两个部位的时长互换，这项检查无法识别，需用 `check_clock` 核对。

### 把独立时间表和未指定时长的动作合成一份提案

一个规划器可以提供时间表，另一个选择动作。下面假定双臂机器人已提供对应调用。传给 `timeline.bind_clock` 的每一行只填一个目录中的普通调用，省略时长。从外部读取 JSON 时先用 `timeline.read_clock`。

```python
from rcl import timeline

clock = [{"do_ms": {"left.tool": 800}}, {"wait_ms": 320}]
proposal = timeline.bind_clock(clock, "left.tool.move_mm(up,28)", tree, window_ms=160)
assert proposal == "left.tool.move_mm(up,28,800ms)\nwait_ms(320)"
```

同组内按完整部位名查找时长，保留动作原来的书写顺序。部位重复、缺失或不属于本组时都会被拒绝。动作列表不接受注释、等待、已经标明时长的调用、固定时序路径、按压和搬运序列。时间表只有等待时，传入空字符串。指定 `window_ms` 后，各项时长既要对齐设备时钟，也必须是窗口长度的整数倍。并行动作中较短的一项也要满足条件。

输出是新提案。检查整份展开结果，逐项对照原始指令核对动作和时间表，再按常规流程做设备预检。已有程序应直接用 `check_clock` 检查。不能为了让两份提案看起来一致而删除其中一份的等待或时长参数。

## 提供下一次等待

需要单独等待时，`rcl.compact.next_wait(tree, max_ms=10000)` 返回一条已有的简写调用。输入应是已校验、带明确期限的观测。上限须为单批预算内的正整数，按设备周期向下取整。上限不足一个周期、时钟无效或时间已耗尽都会拒绝。只有设备声明了 `wait_remaining()` 且剩余时间能一次用完，才会给出这条调用。其他情况取对齐后的上限和剩余时间中较小的值，提供 `wait_ms(n)`。

例如，剩余 13,200 毫秒、时钟周期 20 毫秒时，先提供 `wait_ms(10000)`。收到成功回执后，重新读取时钟和当前指令。若仍需要等待 3,200 毫秒，根据设备能力，下一次可提供 `wait_remaining()` 或 `wait_ms(3200)`。每次派发都要用自己的快照和授权。这个辅助函数不会改写操作者的程序，也不会自动安排下一次等待。

## 可选的客户端回复格式

交互控制器让模型写出程序或提出结束请求时，可以选用 `rcl.compact.read_reply(text, tree)`。它返回正文 `body`、检查过的标准源码 `canonical` 和布尔值 `finish`。原文用于审计，整条回复一起计入字节上限。

```text
parallel(left.gripper.curl_pct(35),right.gripper.curl_pct(62))
finish()
```

标记只能独占最后一行，耗时为零，不增加机器人动作。单独回复 `finish()` 时两个程序字段都是空值。正文不完整、标记重复或嵌套、资源锁冲突都会导致整条回复被拒绝。标准的 `expand`、`check`、`run` 仍然只接受普通程序。

这次校验同时返回 `reply.groups`，方便在步骤之间重新观测。每项保留一个完整的外层动作组。上例双手同时动作，只有一组。末尾要求保持姿势时，无需增加动作组。如果明确要求暂停 160 毫秒，在 `finish()` 前单独写一行 `wait_ms(160)`，此时共有**两组**，多消耗 160 毫秒。单独回复 `finish()` 时元组为空。不得为凑足指令时长自行补写或删去等待。

只把通过检查的程序交给已有的快照和驱动校验。最后一次必要观测确认运动后，客户端才可接受结束请求。执行失败、中断、观测缺失或指令改变时撤销这个请求。客户端可以据此结束本次规划，正在运动的设备不会因此刹车。保持载荷、等待规定时长或证明任务成功都需要单独的控制和证据。

## 动作签名与展开

目录包含完整动作名、参数名、默认毫秒数、锁和适用的坐标系。一项能力可以对应多种简写。按名称引用目标时，`scene.objects` 中必须存在公开的对应条目。方向、坐标范围和实时状态以 `observe` 为准。不能凭机器人外形推断可调用动作。

| 部位路径后的调用 | 补上时长前的语义 |
| --- | --- |
| `stand()` | 调用人形机器人的站稳控制器 |
| `move_mm(direction,distance)` | 在声明坐标系中沿允许方向平移正数毫米 |
| `step_mm(direction,distance)` | 用指定脚迈步，受支撑状态和步态限值约束 |
| `rotate_deg(axis,angle)` | 以声明坐标系里的 x、y 或 z 轴按右手定则旋转有符号角度 |
| `curl_pct(percent)` | 设定绝对闭合百分比，0 到 100 之间且满足行程限位 |
| `reach(id)` | 在本动作组开始时解析世界点名称 |
| `reach_mm(x,y,z)` | 到达以毫米表示的世界坐标点 |
| `offset_mm(id,dx,dy,dz)` | 在**当前快照**里读取目标点，加上世界坐标系下的毫米偏移，再展开为坐标字面量 |
| `move_from_mm(id,direction,distance)` | 在**当前快照**里相对指定点沿机身方向偏移一段正距离，要求 `reach.move_from_mm=true` |
| `approach(id)` | 先到快照点上方，再下降到该点。设备必须声明 `path.approach` |
| `sweep(object,target)` | 按设备标定做四段水平推扫，必须独立成批。要求 `path.sweep` |
| `press_ms(id,hold)` | 以毫秒指定开关的有效时间。从 `holds_ms` 中选一个整数，动作总时长为该数加 `overhead_ms`。禁止另填时长。[同步按压](CONTACT.zh-CN.md#同时按下两个开关)时每个工具只接受一个保持时间。可选的重复时长参数见 [max_presses](CONTACT.zh-CN.md#对同一开关依次按压)。 |
| `clamp()` | 在当前位置闭合，测量夹爪开口的稳定区间。仅限 `contact_arm/0.2` |
| `pick(object)`、`place(target)` | 单独运行一组[抓取或放置动作](CONTACT.zh-CN.md#抓取和放置)，然后重新观察。工具必须声明 `handling` |
| `body.go(id)`、`body.go_mm(x,y)` | 按路标或世界坐标移动机体原点。仅限 `mobile/0.2` |
| `pose_mm(x,y,z,qx,qy,qz,qw)` | 毫米世界坐标和单位四元数，见[双臂规格](DUAL-ARM.zh-CN.md) |

允许自定时长的调用可在末尾追加时长，例如 `stand(2000ms)`。各种到点写法都展开为 `reach`，支持 `track` 时优先使用，否则使用 `linear`。`offset_mm` 的每个坐标按十进制计算 `1000 × snapshot_m + delta_mm`，以最接近值舍入到毫米的小数点后六位，正好居中时取偶数。再检查目标是否在工作空间内。相关状态变化时宿主必须使旧快照失效。目标移动后请重新观测，偏移指令不会隐式追踪。

### 以指定点为起算点

`tool.move_mm(right,25)` 从工具当前位置向右移动 25 毫米。`tool.move_from_mm(goal,right,25)` 则从当前姿态直接移到 `goal` 右侧 25 毫米的位置。后者只下发**一次到点动作**，不途经 `goal`。要回到该点，直接用 `tool.reach(goal)`。只能引用当前观测中的点名。

目录标注 `op="reach"`、`frame="world"` 和 `direction_frame="body"`。选取机身坐标系的单位向量，前为 +X、左为 +Y、上为 +Z、后为 −X、右为 −Y、下为 −Z。按快照中 `scene.body_yaw_rad` 绕世界 Z 轴旋转，将结果乘以毫米表示的正距离，再按上述 `offset_mm` 规则叠加世界坐标偏移。这里的距离相对于指定点。工具实际要走的距离可能更长，驱动仍需预检完整到点轨迹和物理限制。

[两种编码器示例](ADAPTER.zh-CN.md#点名和机身方向)都朝世界 +X，右方为 −Y。[X5 实验](../integrations/robodojo/README.zh-CN.md)朝世界 +Y，右方为 +X。没有声明此能力的设备继续拒绝该写法。

标记 `timing="by_hold"` 时，`ms` 是默认保持时间对应的总时长。RUA 要显式选择保持时间。标记 `timing="fixed"` 时，只能省略时长或明确写出各段时长之和。其他动作省略时长时优先取设备声明的 `default_ms`，它必须在时长范围内且与周期对齐。见[接触与移动](CONTACT.zh-CN.md)中的展开规则。

两者都没声明时，记控制周期为 `q` 毫秒，旧规格没有时钟时取 1。默认值为 `min(floor(max_ms/q) × q, ceil(max(800,min_ms)/q) × q)`。没有合法时长则拒绝。禁止自动拉长显式给出的时长、为赶上截止时间压缩动作、调换左右、裁剪坐标或虚构夹爪。

平移能力声明 `min_m` 时，目录项同时给出 `directions`、`min_mm`、`max_mm` 和 `tolerance_mm`。后三项为树中的米值乘以 1,000。[H1Hand Stand](SIMULATION.zh-CN.md#食指指腹平移) 启用 `--fingertips` 后，`left.hand.index.move_mm(up,10)` 展开为 `.left.hand.index.move(up,10mm,hand,800ms)`。逐项检查动作自己的坐标系。`left.hand.move_mm(up,10)` 使用本体系，移动的是另一个测点。

### 移到指定点正上方，允许换一次视角

无论左右手，标记**正上方**都沿世界坐标 +Z。把标记、高度和时长写在一起。[客户端辅助接口](../rcl/locate.py)每次只返回一条已有的紧凑命令。设备需支持世界坐标到点和时钟。可选的换视角还要求机体坐标平移及端点测量。

```text
left.tool.above_or_wait_mm(red_ring,220,800ms).look_once(back,60,640ms)
```

主机只列出当前授权范围内的完整调用。没有换视角权限时省略后缀。同一条指令只使用一个 `Request`。`scene.objects` 只提供当前观测中能唯一确定的目标中心。多视角不一致时不提供该点。`calibrated` 和 `exposure` 由传感器适配器提供，模型无权填写。

| 当前观测 | 返回的唯一命令 |
| --- | --- |
| 已标定，指定目标有读数 | `left.tool.offset_mm(red_ring,0,0,220,800ms)` |
| 已标定、无读数、首次观测、允许后退 | `left.tool.move_mm(back,60,640ms)` |
| 缺标定、无读数且未获准换视角、或第二次仍无读数 | `wait_ms(800)` |

```python
from rcl.locate import Request

line = "left.tool.above_or_wait_mm(red_ring,220,800ms).look_once(back,60,640ms)"
task = Request(tree, [line], request_id="look_1", exposure=frame_id, calibrated=ready)
step = task.select(answer, tree, exposure=frame_id, calibrated=ready)
```

只把 `step.source` 送入常规预检。若 `step.kind == "look"`，用原请求 ID 执行换视角，等实测结果和**新一帧**观测，再调用 `task.after_look(current, exposure=next_id, calibrated=ready_now, receipt=result)`。它会核对运动回执和实际位置，只能返回到点或等待。下一条命令使用新的请求 ID。旧帧、改令、运动失败或结果不明时都不能据此重试。

流式主机也可将独立核验过的控制窗口列表交给 `after_tracking`。每条记录包括 `request_id`、`before`（起始快照）、`source`（换视角的紧凑命令）、相对运动起点的 `start_ms`、`ms` 与 `result="tracked"`。主机须先验证测量来源及其与实际派发的对应关系。辅助接口再按场景时钟核对连续区间和实测终点。请求对象与已验收窗口都由主机保管，派发前先持久化。内存锁只覆盖同一个对象。若进程丢失请求对象，先核对上次派发结果再考虑新动作。

[测试](../tests/test_locate.py)覆盖并发选择、被改动的回执和二次定位失败。安装 HumanoidBench 后运行 `.venv/bin/python -m unittest tests.test_locate`。在 Reach 种子 106 开启补偿时，H1 和 H1Hand 用 9800 毫秒到达目标正上方 60 毫米，终点误差分别为 12.4 和 16.7 毫米。两者声明的容差均为 50 毫米。相同初始场景禁用标定后都执行了定时等待。这些是脚本适配检查。

#### 展示可选的定位请求

用 `task.describe()` 展示原始授权。例如，两种工具、八个标记、五种高度和三种时长组成的完整菜单，只需两条模板和三份取值表就能表达 240 种选择。工具名和可选的换视角后缀必须照抄，不能用摄像头名代替工具。只用 `TARGET`、`HEIGHT_MM`、`TIME` 中列出的值填好一条模板。时间选项已包含 `ms`。把完整的一行交给 `task.select`。

```json
{"templates":["left.tool.above_or_wait_mm(TARGET,HEIGHT_MM,TIME)"],"TARGET":["blue_patch","red_ring"],"HEIGHT_MM":[180,220],"TIME":["800ms","1120ms"]}
```

模板展示的每种组合都须得到授权。例如，两个标记中只有一个允许再次观察，此时接口改用 `{"calls":[...]}` 逐条列出允许的调用。修改返回的描述不会改变原始授权。可选项与当前能否看见标记无关。

主机可显式允许长度带单位。例如 `task.match_mm("left.tool.above_or_wait_mm(red_ring,220mm,800ms)")` 返回高度写成 `220` 的已授权调用。获准的 `look_once` 距离也可写作 `60mm`。保留原始回答，再将匹配结果与最新观测一起交给 `task.select`。仅匹配不会预留动作。仍须检查完整授权、时长后缀、观测是否新鲜以及运动限制。不做单位换算，不接受其他单位、参数内部空白或额外动作。默认 `select` 接口不变。

#### 解释为什么执行这个动作

保留主机 `Request` 返回的原始 `step`。用 `task.explain(step)` 查看决定这条命令的观测条件。以下例子中，定时等待是所选指令的一部分。

```json
{"target":"red_ring","observation":"uncalibrated","after_look":false,"branch":"wait","command":"wait_ms(800)"}
```

`located` 对应 `above`。`unlocated` 在授权时可先执行一次 `look`，否则进入 `wait`。`uncalibrated` 总是选择 `wait`。处理新观测后，`after_look` 为真，之前的解释失效。来自其他请求的步骤、复制的步骤或旧步骤都不能取出当前决定。

解释只说明为何选择这条命令。先对照指令检查所选目标和时长，再用独立执行回执核对实际命令、实测时长和结果。目标选错时也可能出现按时完成的等待。

### 重复手部移动，或回到起点

工具从 300 毫米处出发，请求前进 25 毫米，实际到达 324 毫米。这时后退 25 毫米的目标是 **299 毫米**。回到起点的目标是 **300 毫米**。运行 `python3 -m examples.repeat_motion`，可在两种采用不同编码器的内存机械臂上验证。

客户端可选用 `rcl.move_reference.from_move(before, source, receipt, after, request_id=key)`。只接受一次已完成的手或工具沿机身轴的 `move_mm`。请求距离须大于设备容差。程序核对同一物理测点在两次世界坐标观测中的变化和回执里的实测位移，同时保留最初的测点位置和请求的动作。

规划层按展示顺序将已授权的调用子集交给 `movement.offer(after, calls)`。操作者接收 `menu.describe()` 并返回其中一个标签。调用方用 `menu.bind(answer, latest_tree)` 取回原始 compact 字符串，再按常规流程预检。这些标签仅供客户端使用，RCL 解析器不接受。

| 答复 | 同一测点可绑定的调用 |
| --- | --- |
| `select(repeat)` | 沿**当前**机身坐标系重复原请求的方向、距离和时长 |
| `select(opposite)` | 方向相反，保留请求的距离和时长 |
| `select(start_position)` | 用 `reach_mm` 在相同时长内到达最初测得的**世界**坐标 |
| `select(wait)` | 明确提供的一个 `wait_ms` |

展示菜单前还应逐项调用实际设备的预检。从 1,038 毫米处向下移动 32 毫米可以成功，再做一次却可能越过 980 毫米的下限。

```python
menu, refused = movement.offer(after, authorized).preflight(host)
label = choose(menu.describe(), refused)
source = menu.bind(label, host.observe())
```

`refused` 记录原调用及对应的几何错误。若所有候选都被拒绝，返回 `NO_CHOICE`。快照过期或检查结果不一致时整个菜单失效。无法满足请求时，客户端可以在本地拒绝，不能擅自改成等待或反向移动。正式派发时仍须检查最终选择。

若只允许返回标签，可用 `menu.context(host.observe(), refused)`。它保留同样的测量值和可选标签，并用意图名给出拒绝原因，例如 `"unavailable": {"repeat": "LIMIT"}`。传入同一次预检返回的拒绝记录。这个接口检查快照，拒绝重叠或歧义标签，无法认证设备或调用方提供的拒绝记录。这样可以避免在标签旁放一行可执行的旧代码。可选动作没有增加，被拒的标签仍然不能绑定。

例如站立时手部只支持相对位移，就不能承诺回到世界坐标起点。回到起点仅指定位置，不保证姿态或沿原路径返回。需要等待时，`movement.after_wait(before, source, receipt, after, request_id=key)` 可将引用延续到单次已核实等待后的新观测。此时须重建菜单，任何旧绑定都已失效。

#### 标明等待时长和拒绝方式

可选的操作菜单把 `select(wait)` 换成明确提供的等待调用，例如 `wait_ms(800)`，可执行移动仍使用原标签。`reply_by_intent` 展示每种候选意图和同一次预检中的拒绝项。例如不能再次移动时，重复意图对应 `decline()`，不会自动换成其他移动。同一份观测和菜单下的所有题目看到相同的映射。

```python
controls = menu.controls(host.observe(), refused)
view = controls.describe(host.observe())
# Present view to the operator. Check its answer against a current observation.
line = controls.bind(answer, host.observe())
```

只有明确回答 `decline()` 才返回 `None`。此时仅在本地记录拒绝，不下发动作。非法回答或观测过期会抛出 RCL 错误。有效的非空结果仍需通过授权、快照匹配及常规下发检查。菜单不能保证所选动作符合人的请求，允许的动作范围应独立决定。

#### 先识别请求，再判断能否执行

运行 `python3 -m examples.blocked_motion`。两种[内存机械臂](../examples/blocked_motion.py)从 400 毫米升到 520 毫米。再升 120 毫米会超出 550 毫米的上限。选择 `intent(repeat)` 后两台都停在 520 毫米，只有明确选择 `intent(opposite)` 才会下降。

宿主保留授权候选的完整顺序。可选的客户端视图允许操作者指出请求的原意，即使设备不能完成这个动作。给操作者看请求和这个视图，预检结果留在宿主。

```python
from rcl.compact import COMPACT

full = movement.offer(after, authorized)
allowed, refused = full.preflight(host)
reply = choose_intent(request, full.intents(host.observe()))
latest = host.observe()
result = full.resolve_intent(reply, latest, allowed, refused)
if result.status == "selected":
    receipt = host.run(key, latest["snapshot"], result.source, syntax=COMPACT)
```

候选名称包括 `intent(repeat)`、`intent(opposite)`、`intent(start_position)`、`intent(wait)`，只显示原来提供的意图。它们仅用于客户端答复，不能写进普通 RCL 程序。选中可执行动作时，`selected` 携带原紧凑调用。下发时仍要检查并验证回执。`blocked` 只携带意图和几何拒绝原因，主动回答 `decline()` 时也没有动作源码。这两种都只记录，不下发。观测过期、语法错误或预检结果与原候选不一致时停止。全部候选被拒时，预检抛出 `NO_CHOICE`，到此结束。

宿主必须自己保留授权范围和真实预检结果。调用者不能通过回传这两个对象证明拥有权限。模型仍可能误解请求，选中另一个允许执行的动作，需要单独测试这种错误。

##### 显示每个目标的参考坐标系

`full.intents(tree, effects=True)` 会加上 `effects`，键是实际提供的答复。重复与反向都按**当前机身坐标系**和原指令距离执行。可选的回到起点引用 `start_world_m` 中记录的**世界坐标点**。等待使用自己的时长。跟踪误差和朝向变化都可能使这两种回程不同。比如下令移动 24 毫米，实际只移了 23 毫米。反向仍要求走 24 毫米，回到起点则以原来那个点为目标。

映射仅描述目标，也包括可能被设备拦截的目标。它不提供额外权限或可执行代码。主动拒绝不带动作描述。实现方只绑定界面显示的意图，重新核对观测，沿用预检和回执检查。无需改电机驱动。

### 仅在观测到指定标签时移动

用户要求“看到红色才抬起红色那边的手”，操作方可写 `if_seen(red).move_mm(up,20,640ms)`。这个可选的客户端选择器只使用**当前观测**，不会等待未来事件。

先固定能参与选择的节点，调用 `rcl.cues.observe(tree, paths, vocabulary, exposure=id, readings=labels)`。向操作方展示 `view.describe()`。下发前用 `view.resolve(reply, current_tree, exposure=current_id, readings=current_labels)` 重新核对。运行 `python3 -m examples.conditional_move` 可查看[五种结果](../examples/conditional_move.py)。

| 当前观测 | 结果 |
| --- | --- |
| 只有一只手带这个标签 | `matched`，在这只手上用原方法，例如 `right.hand.move_mm(up,20,640ms)` |
| 所有手都看清了，没有匹配 | `skipped`，没有源码，不下发，不消耗机器人时间 |
| 任一读数不明，即使另一只手已匹配 | `UNOBSERVED` |
| 多个节点匹配 | `AMBIGUOUS` |
| 树、采样标识或有效读数发生变化 | `STALE` |

如果请求指定了**红色**，即使画面里有绿色，也不能换成 `if_seen(green)`。读图之前先从请求里确定目标。在 `observe` 和 `resolve` **两次调用**中都传入 `required_tag="red"`。回复改用其他已知标签会返回 `SCOPE`，即使红色缺失也是如此。解析时漏传或改动这个设置会返回 `STALE`。词表之外的标签会返回 `NO_REFERENCE`。两次都不指定时，仍可用词表里的任一标签作为条件。

只允许直接调用所选节点的一个紧凑语法方法。不能连接多个动作、嵌套选择器、追加相对子路径或结束标志。匹配后按目标节点的能力检查动作。没有匹配时，各候选节点上的动作都必须有效才能报告跳过。标签拼错会报错。只有任务允许跳过时才使用这个形式。如果任务要求必须完成动作，在没有匹配时应继续找证据。

只有解析后的普通紧凑语法才进入授权、预检和执行。跳过只说明本次条件不成立，不产生保持、等待、运动回执或任务结论。参见[接入传感器](ADAPTER.zh-CN.md#把传感器读数关联到同类节点)。

### 先选条件，再看读数

处理可跳过的动作时，规划层可先只看指令和 `menu.choices()`。客户端核对完整答复并保存所选条件和动作，再让感知层给出标签。用最新的树和样本解析原提案。示例用固定的答复和读数，实际接入时需要获取并复核当前样本。

```python
from rcl import MockRobot, cues

robot = MockRobot()
tree = robot.observe()
hands = ("left.hand", "right.hand")
words = ("red", "blue")
scope = {"required_tag": "red"}
menu = cues.offer(tree, hands, words, ["move_mm(up,20,640ms)"], **scope)
options = menu.choices()
plan = menu.select("if_seen(red).move_mm(up,20,640ms)", tree)

sample = dict(exposure="camera.42", readings={"left.hand": [], "right.hand": ["red"]})
view = cues.observe(tree, hands, words, **scope, **sample)
result = plan.resolve(view, robot.observe(), **scope, **sample)
assert result.source == "right.hand.move_mm(up,20,640ms)"
```

无论标签出现还是缺失，菜单的候选项都相同。传入没有目标前缀的方法列表。菜单检查每种方法能否用于每个候选部位，标签和方法组合最多 64 个。可选的 `required_tag` 限制客户端能接受的答案，不根据指定标签删减选项。要么在三个调用中提供同一个值，要么都不提供。缺少独立约束时，规划层仍有可能误读指令。

`select` 只接受完整的一项，允许首尾空白。直接写部位路径、替换参数或追加动作都会被拒绝。树快照、候选部位或词表发生变化后要重新选择。读数未知或有多个匹配仍按原规则报错。解析所得命令仍需经过授权和设备预检。以上调用都不会驱动机器人。

### 同时移动所有匹配部位

“把**所有**标红的手同时抬起来”可用 `selector="each_seen"` 构建菜单。默认的 `if_seen` 仍要求唯一匹配。答复不能更换选择器。普通 `view.resolve` 只接受 `if_seen`，使用 `each_seen` 时要通过已保存的计划解析。

```python
from rcl import MockRobot, cues

robot = MockRobot()
tree = robot.observe()
hands = ("left.hand", "right.hand")
scope = dict(required_tag="red")
menu = cues.offer(tree, hands, ["red", "blue"], ["move_mm(up,20,640ms)"],
                  selector="each_seen", **scope)
plan = menu.select("each_seen(red).move_mm(up,20,640ms)", tree)
sample = dict(exposure="camera.43", readings={k: ["red"] for k in hands})
view = cues.observe(tree, hands, menu.vocabulary, **sample, **scope)
result = plan.resolve(view, robot.observe(), **sample, **scope)
assert result.targets == hands
assert result.source == "parallel(left.hand.move_mm(up,20,640ms),right.hand.move_mm(up,20,640ms))"
```

候选部位最多四个。即使最后只匹配了一部分，每个方法也必须能分别用于每个部位，并通过全组并行检查。解析时按路径排序重新检查实际匹配的子集。返回的 `GroupResolution` 在 `status="matched"` 时包含全部匹配路径 `targets` 和一行普通调用。匹配一个就生成单个调用，匹配两个以上就生成一个 `parallel(...)`。没有匹配时返回 `status="skipped"`、`targets=()` 和 `source=None`。任何一个读数未知，整组都不下发，不保留可见子集。整组通过检查后至多提交一次。上例只构造提案。

### 在运动开始前选择后续动作

对“这次运动后，让每只上升至少 12 毫米的手向前移”，可在开头执行前选定后续动作，固定所选行、开头指令和阈值。规划层可以选行，开头请求标识由宿主提供。

```python
from rcl import cues
from rcl.move_reference import HeightPlan

opening = "parallel(left.hand.move_mm(up,26,800ms),right.hand.move_mm(down,26,800ms))"
menu = cues.offer(before, ["left.hand", "right.hand"], ["rose", "fell"],
                  ["move_mm(forward,24,800ms)", "move_mm(back,24,800ms)"],
                  selector="each_seen")
choice = menu.select("each_seen(rose).move_mm(forward,24,800ms)", before)
follow = HeightPlan(choice, opening, request_id="first", threshold_mm=12)

# After independent approval and execution of the opening
result = follow.resolve(receipt, current)
```

如果实测左手上升 26 毫米，右手下降 26 毫米，`result.source` 为 `left.hand.move_mm(forward,24,800ms)`。两个匹配部位得到一条并行命令。没有匹配则为 `None`。菜单限定了标签时，解析也要传原来的 `required_tag`。只接受唯一匹配时使用 `if_seen`。

规划器可以一次回复两行。请在**批准第一步之前**用 `HeightPlan.read` 一起读取。下例由规划器选择哪只手上升，由宿主控制两个菜单和 12 毫米的阈值。

```python
other = "parallel(left.hand.move_mm(down,26,800ms),right.hand.move_mm(up,26,800ms))"
reply = opening + "\neach_seen(rose).move_mm(forward,24,800ms)"
follow = HeightPlan.read(reply, before, menu=menu, openings=[opening, other],
                         request_id="first", threshold_mm=12)
```

开头菜单包含 1 至 64 条互不重复的单行命令。回复必须从两个菜单各选一行，先写开头，再写条件，以 LF 或 CRLF 分隔。行首尾可有空格或制表符，文末可有一次换行。任一处出错都要舍弃整份回复。通过后，先依据同一份观测检查 `follow.opening`，执行后再按上例调用 `follow.resolve(receipt, current)`。读取器本身不会执行任何一行。

开头必须对全部候选部位执行一组同时、等时、身体坐标系下的移动，每段距离都要超过适配器容差。升降看首尾世界高度之差，等于正负阈值也算。回执中每个部位的实测位移都要和端点吻合。中途改指令、快照过时或菜单失效都要停止。只有经核对的这段运动能连接两份快照。普通选择仍绑定一份快照。后续命令必须单独预检和授权。

宿主构造 `HeightPlan` 或调用 `HeightPlan.read` 时可以传入 `delta_error_mm`，默认值 0 表示直接按报告读数判断。例如阈值为 12 毫米、`delta_error_mm=0.2` 时，报告上升 12.2 毫米就达标，11.7 毫米不达标。从 11.8 毫米到不足 12.2 毫米的读数均不确定。任一部位不确定，整个后续动作返回 `UNOBSERVED`，不能算作已确认跳过。下降的判定与上升对称。

[适配要求](ADAPTER.zh-CN.md#在实测升降后使用预选指令) · [测试](../tests/test_height.py)

### 请求迈一步

`body.stand()` 成功后**重新观察**，在新目录中查找 `left.foot.step_mm` 和 `right.foot.step_mm`。[G1 示例](SIMULATION.zh-CN.md#用-g1-迈步)中的 `left.foot.step_mm(forward,60)` 让左踝沿起始朝向前进 60 毫米，耗时 5,000 毫秒，独占 `body`。第二行要等落脚后才执行。即使每句单独合法，也要对两句一起预检。

目录中的可选字段 `landing` 给出 `min_swing_ms`、`settle_ms`、`min_lift_mm` 和 `max_drift_mm`，用于完成后验收。完整能力树和回执使用米。其他设备提供的 `step` 可能不包含这组额外证据。

### 相对手指的方向

`finger` 节点的 `move` 若采用 `hand` 坐标系且声明了 `min_m`，可以提供非空对象 `direction_names`。目录中该指的 `move_mm` 必须给出相同映射。每个值都必须是该动作 `directions` 中的方向，键只允许以下三种。

| 键 | 含义 |
| --- | --- |
| `toward_palm` | 朝掌心一侧 |
| `toward_back` | 朝手背一侧 |
| `away_from_middle` | 横向远离同手中指 |

前两项同时出现时，方向必须相反。第三项须与已声明的前两项分别垂直。省略未标定项。必须按当前快照和目标手指逐一展开名称，再校验规范动作。未声明的名称直接拒绝。原始轴名仍有效，规范 `move` 只接受原始轴名。名称不改变行程、时长、状态检查或资源锁。

例如，[H1Hand 适配器](SIMULATION.zh-CN.md#食指指腹平移) 开启两项指腹选项后，下面一行会展开为沿两个相反手部轴同时移动。

```text
parallel(left.hand.index.move_mm(away_from_middle,6),right.hand.index.move_mm(away_from_middle,6))
```

## 接口与检查

1. 调用 `rcl_observe()` 和 `rcl_catalog()`，核对两者的 `snapshot` 与 `profile` 一致。目录给出 `syntax`、`tick_ms` 和按完整名称索引的 `calls`。`left.tool.move_mm(direction,distance)` 是签名，用具体字面量替换其中的参数。
2. 调用 `rcl_check(snapshot,source,syntax="compact/0.4",preview=true)`。通过时返回 `planned_ms` 与实际校验的标准源码。可选的 `preview` 按组列出 `start_ms`、`duration_ms` 和 `actions`，动作效果包括带坐标系的 `delta_mm`、`xyz_mm`、`closed_pct`、`degrees`、`xyzw` 或 `at_group_start`。预览只给计划时刻和请求值，不能当作传感器读数。
3. 可选的 `rcl_compare(snapshot,source,reference,syntax,reference_syntax)` 对同一个快照预检两份程序，不下发动作。参考程序默认沿用第一份语法。`match` 要求编译后的组、目标、动作、模式、时长和数值一致。只忽略**同一并行组内部**的排列。比较时使用未为显示而舍入的中间表示。即使目前坐标相同，按名称动态解析与写死坐标也有区别。`different` 给出从零计数的首个不同步骤和字段，`rejected` 指明哪份程序没通过。结构一致不代表符合意图，两段程序也可能犯同一种错。比较操作不授权执行，也不自动改写。
4. 通过 `rcl_run(request_id,snapshot,source,syntax)` 下发原文。超时重试时必须保持 **ID、快照、语法和源码四者完全相同**。同 ID 改输入返回 `ID_CONFLICT`，新 ID 搭配旧快照返回 `STALE`。执行后重新观测，失败或中断后也一样。任务是否完成需要独立于动作回执判断。

Python `Session` 方法省略 `rcl_` 前缀，可选参数用关键字传入。JSON Lines 使用 `method` 与同名字段。未知语法版本返回 `SYNTAX_VERSION`，参数个数错误返回 `ARITY`，数值格式或单位错误返回 `UNIT`。其他能力错误沿用 Core。不会切换到另一个解析器猜测含义。

### 预检拒绝时的说明

`preview=true` 在预检拒绝时可以额外返回 `diagnostic` 字段，保留原来的 `error`。`parallel` 只有一个成员时，整批仍以 `SYNTAX` 拒绝。参考实现返回 `rule="PARALLEL_WIDTH"`、`actual=1`、`minimum=2`、`maximum=4` 和提示文字。需要回看指令，判断应该单独写一个动作，还是补上漏掉的同步动作。禁止自动去掉分组或执行部分程序。改完后重新预检整批。普通预检、程序比对和运行回执的错误信息保持不变。行列从 1 开始编号，CR、LF、CRLF 均计一次换行。

## 设备只需适配一次

宿主可以用 [`expand(source, tree)`](../rcl/compact.py) 获取经过类型检查的标准源码。离线展开只校验公开能力树。在线宿主还须核对快照有效性、调用驱动预检，并在下发时重查。使用 [`Adapter`](../rcl/adapter.py) 的设备直接继承这些行为。实时控制器按本机时钟运行。

```rclc
tool.offset_mm(goal,5,-20,15)
tool.gripper.curl_pct(60)
```

示例机械臂的初始目标为 (400, 50, 300) 毫米，第一条指令解析为 (405, 30, 315) 毫米。两个串行动作共用时 1,600 毫秒。[MCP 客户端](../examples/compact.py)用独立给出的坐标复核，然后读取实测位置与闭合度，最后重发同一个请求并检查没有重复运动。

```bash
python3 -m examples.arm tree --model counts > arm-tree.json
python3 -m rcl.conformance arm-tree.json --emit-catalog arm-catalog.json
python3 -m rcl.conformance arm-tree.json examples/arm.rclc --syntax compact/0.4 --catalog arm-catalog.json
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
.venv/bin/python -m examples.compact --model counts
.venv/bin/python -m examples.compact --model mm
```

最后两条需要先完成[仿真安装](SIMULATION.zh-CN.md)以使用 MCP。另见[语法测试](../tests/test_compact.py)、[复核测试](../tests/test_preview.py)和[操作实验方案](../integrations/rua/PROTOCOL.md)。

## 验证第三方动作目录

`--emit-catalog` 将参考实现的结果写入新文件。测试独立实现时，请把它实际返回的 `rcl_catalog` 传给 `--catalog`，同时提供**同一会话、同一快照**的 `rcl_observe`。单独启动两次 CLI 会产生两个会话。加 `--schema` 可以校验 [JSON Schema](../schemas/catalog.schema.json)。离线检查不会下发运动。

`calls` 应完整列出树中每项已启用能力的每种适用简写，省略禁用或缺失的能力。独立等待 `wait_ms` 和原始 `path` 不进目录。有标定的路径可提供 `approach` 或 `sweep`，都声明 `timing="fixed"`，后者还需 `batch="alone"`。每条记录必须给出对应的核心动作 `op`、不含时长的有序参数名 `args`、不含空格的完整签名 `signature`、整数默认时长 `ms` 和无重复的资源锁 `locks`。能力声明了 `frame` 时一并给出。原样保留 `profile` 和 `snapshot`，提供 `syntax` 和 `tick_ms`。[目录测试](../tests/test_catalog.py)覆盖了缺失名称、签名错误、时长错误和过期快照。

## 为当前设备生成调用示例

客户端可直接从公开的能力树生成[已检查的调用示例](../rcl/usage.py)，无需加载驱动。保存上文的 `arm-tree.json` 后执行下列命令。

```bash
python3 -m rcl.conformance arm-tree.json --emit-examples arm-examples.json
```

`rcl.usage.examples(tree)` 返回 `syntax`、`profile`、`snapshot` 和 `examples` 映射。键是动作目录中的完整路径。例如，`tool.offset_mm` 可以对应 `tool.offset_mm(goal,5,-20,15,800ms)`。每条都是**独立的写法示例**，已经针对这个快照通过公开的展开和校验规则。该函数不会下发动作、调用驱动预检或接收用户指令。示例与规范要求的动作目录分开提供。

不同实现可选择不同的示例值。参考实现使用设备声明的方向与限制、可用的目标名称或实测控制点，并显式写出符合设备时间网格的默认时长。只有通过全部公开检查的示例才会出现。场景中没有对象时省略引用名称的示例。剩余时间很短时，即便显式选用更短时长仍可执行，也可能缺少默认时长的示例。缺少示例不代表能力被禁用。更新观测后需要重新生成。操作者应从用户要求中确定实际参数，预检**整批**程序并保留必要的独立比对。不要把示例拼在一起执行。

[视觉操作端](VISION.zh-CN.md)在 Reach 和 Push 中支持 `--guide examples`。可选的 `--retry-examples` 只在特定预检错误后让模型再写一次草稿。遇到通信超时，请原样重发同一个请求。
