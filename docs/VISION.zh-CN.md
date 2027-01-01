# 用一句话操控仿真人形机器人

[English](VISION.md) · **简体中文** · [简写语法](COMPACT.zh-CN.md) · [RUA 实验](../integrations/rua/README.zh-CN.md)

本地视觉语言模型和人类操作者使用同一组 MCP 工具。[客户端](../examples/vision.py)启动一个新的 HumanoidBench 回合，读取能力树和相机画面，让模型生成程序，默认只预检。加上 `--execute` 才执行。客户端只控制自己启动的 MuJoCo 仿真。

## 复现双手动作

在 Linux 仓库根目录运行。需要 uv、支持 EGL 的 MuJoCo 渲染环境和支持 BF16 的 CUDA 显卡，实测设备是 12 GB 显存的 RTX 5070。两个脚本分别把 CPU 仿真和模型推理装在 `.venv` 与 `.venv-rua`。第一次启动默认下载[固定版本的 Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17)。已有本地权重可以传 `--model /path/to/checkpoint`，日志不会写入本地模型路径。

```bash
bash scripts/setup-sim.sh
bash scripts/setup-rua.sh --model
.venv-rua/bin/python -m examples.vision '先站稳 2 秒，同时把左右手各向上移动 100 毫米。双手抬好后，把左手食指弯到 70%。' \
  --reference examples/sim/gesture.rclc
```

目标是先站稳两秒，接着双手同时抬高 100 毫米，再把左手食指弯到 70%。参考程序不进入模型上下文。模型在 [H1Hand](../results/manual/vision/h1hand.jsonl) 和 [G1](../results/manual/vision/g1.jsonl) 两次独立会话中分别生成了相同的三行代码。

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

```bash
.venv-rua/bin/python -m examples.vision '先站稳 2 秒，同时把左右手各向上移动 100 毫米。双手抬好后，把左手食指弯到 70%。' \
  --robot g1 --seed 805 --reference examples/sim/gesture.rclc --execute \
  --frames runs/g1-805 --log runs/g1-805.jsonl
```

| 机器人 | 动作用时 | 左手 / 右手位置误差 | 最终食指弯曲比例 |
| --- | ---: | ---: | ---: |
| H1Hand | 3.6 秒 | 4.61 / 4.75 毫米 | 69.56% |
| G1 | 4.8 秒 | 0.98 / 0.98 毫米 | 69.00% |

两次动作回执都达标。位置误差在抬手结束时计算三维欧氏距离，弯曲比例取下一步动作结束时的读数。G1 的手指至少需要 2,000 毫秒，H1Hand 采用默认的 800 毫秒。完成手势就停止，Stand 的整回合评分尚未结算。我们还把同一段固定程序交给 [H1](../results/manual/vision/h1.jsonl)。能力树中缺少食指，宿主在第 0 个周期拒绝了整批指令。

要试自己的指令，替换引号中的文字，去掉 `--reference` 或提供相应的简写参考程序。建议先看预览。没有独立参照时，通过语法检查的程序也可能动错部位。每次启动都会新建会话并重新生成。请选择未用过的日志路径和图片目录。日志里有指令、图片摘要、模型原文、可选参考程序和公开的协议消息。

## 能执行的程序也可能走错方向

指令要求用左手持续跟踪 `goal`，每批十秒直到回合结束。[第一次生成](../results/manual/vision/plain.jsonl)擅自沿三个坐标轴的正负方向分别偏移 100 毫米，共六次。预检通过，结构比较在第零步就发现目标写法和时长有差异，整批没有下发。第二次测试保留原指令、初始画面和测量值。

可选的 `targeting` 说明用两个虚构点名演示调用方式，写明什么情况下才使用偏移。模型两次生成 `left.hand.reach(goal,10000ms)`，每批都在动作组开始时解析目标。第二次生成读取了新图像、剩余时长、当前位置、上一批程序和运动误差。这里的目标是静止的。移动目标需要持续更新观测，并且本地控制器要有相应能力。

```bash
.venv-rua/bin/python -m examples.vision '用左手持续跟踪名为 goal 的目标点。每批用 10 秒，直到本回合结束。' \
  --task reach --seed 106 --compensate --guide targeting --batches 2 \
  --reference examples/sim/reach.rclc --execute \
  --frames runs/reach-106 --log runs/reach-106.jsonl
```

[仿真视频](../media/vision.mp4) · [两轮模型输出](../results/manual/vision/follow.jsonl) · [初始相机](../results/manual/vision/follow/before.png) · [第二次观测](../results/manual/vision/follow/between.png) · [结束画面](../results/manual/vision/follow/after.png)

本地 Reach 完整回合中，左手在 1,000 个控制周期里有 935 个处于目标 5 厘米内。得分 18,555.67，通过门槛为 12,000。[独立验证](../integrations/rua/PROTOCOL.md#named-points-and-timing-in-the-live-humanoid-client)排除了这个开发案例。

### 两个示例能否推广

在 [96 条新指令](../results/rua/targeting.csv)上，预检通过从 18 条升到 71 条，计划符合意图从 5 条升到 58 条，运动达标从 1 条升到 46 条。16 条跟踪指令的计划匹配从 0 提升到 16。只下发与独立参考完全一致的程序。58 条匹配程序中，11 条超出运动容差，1 条因回合提前结束而中断。这里在 Reach 和 Push 初始观测上测试单批动作，没有要求把箱子推到目标或完成整个回合。

`--guide targeting` 保留为可选项。虽然新增 57 条正确计划，但[回退 4 条](../results/rua/targeting.json)，其中 3 条要求偏移，未通过[提前固定的采纳条件](https://github.com/mengwEX/rcl/commit/df725b8)。每次多用 84 个输入 token，总输出从 5,458 降到 2,212 个 token。可查看 [192 次模型原文](../results/rua/targeting.jsonl.gz)或用 `python3 -m integrations.rua.targeting audit` 复核。装好仿真环境后，`.venv/bin/python -m integrations.rua.targeting replay` 还会核对运动回执。

**镜头修正。** [初次运行](../results/manual/vision/targeting.jsonl)时，机器人走出了固定镜头，后两帧都只剩地面，模型仍能读取能力树里的位置。当前实现保留原始第一帧，之后镜头对准实测骨盆和左手的中点。换镜头后重新生成了两轮，画面变化，程序、回执与得分相同。这个结果无法说明模型有多大程度依赖视觉。

### 由设备生成示例，效果如何

在另外 [144 条新指令](../results/rua/call-examples.csv)上，每种说明使用相同的相机、能力数据和用户请求。[示例生成器](COMPACT.zh-CN.md#为当前设备生成调用示例)为可用写法各生成一条有效调用。模型还收到了一段固定的动作选择说明。表中统计模型调用次数、计划匹配数、运动容差内完成数和输出 token 总量。

| 调用说明 | 生成次数 | 预检通过 | 计划匹配 | 运动达标 | 输出 token |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原说明 | 144 | 34 | 9 | 1 | 8,607 |
| 手写到点与偏移示例 | 144 | 97 | 80 | 58 | 3,365 |
| 设备生成示例 | 144 | 118 | 104 | 80 | 4,347 |
| 先用手写示例，特定错误后用设备示例重试 | 186 | 134 | 113 | 85 | 4,620 |

`--guide examples` 相比 `--guide targeting` 新增 48 条正确计划，也损失了 24 条。最后一行复用独立生成的结果，估算 `--guide targeting --retry-examples` 的效果。只在语法、命名或参数类型错误后重写一次，参考程序不一致和运动反馈都不会触发。新增匹配 33 条、运动达标 27 条、零回退，但总输出增加 37.3%，超过[事先规定的 30% 上限](https://github.com/mengwEX/rcl/commit/ea1fe1c)。这两个选项保持实验状态。[决策记录](../results/rua/call-examples.json)还保留了与原说明的对照。

### 什么错误值得再写一次

在 Reach 或 Push 实验中，加上 `--guide targeting --retry-policy results/rua/retry-policy.json` 可复现[学习到的规则](RSI.zh-CN.md#哪些错误值得再写一次)。只有 `SYNTAX` 会触发使用设备示例重写。另一选项 `--retry-examples` 允许六种拒绝码，两者互斥。已通过预检的程序即使意图有误也不会重写。两种选项都不会重发运动请求。有独立参考程序时，建议保留比较步骤。

## 同时移动两只手的食指指腹

启用 [H1Hand Stand 的指腹控制](SIMULATION.zh-CN.md)，让两只手的食指向相反方向移动。引导从能力表读取两只手的调用。方向以动作组开始时的手部坐标系为准。`up` 指向手背，`down` 指向掌心。食指远离中指时，左手用 `right`，右手用 `left`。即使相机正对机器人，也要以局部坐标系为准。

```bash
.venv-rua/bin/python -m examples.vision '先站稳 2 秒。左手食指指腹向手背移动 8 毫米，同时让右手食指指腹向掌心移动 8 毫米。' \
  --fingertips --guide index --device cpu --seed 62859 \
  --reference examples/sim/pads.rclc --execute \
  --log runs/pads-62859.jsonl --frames runs/pads-62859
```

`--device cpu` 使用本机 CPU 进行 BF16 推理，省略此参数默认使用 CUDA。相机仍需 EGL。模型看不到[参考程序](../examples/sim/pads.rclc)。宿主先校验，再核对编译后的动作，完全匹配才会运行。不匹配时退出码为 5，仿真停在第 0 帧。只预览时去掉 `--execute`。已有实测动作可用 `.venv/bin/python -m benchmarks.replay --manual runs/pads-62859.jsonl` 回放。

### 左右手使用同一个词

开启 `--fingertips` 后，`--guide anatomy` 展示[标定后的名称](COMPACT.zh-CN.md#相对手指的方向)，`--guide axes` 展示对应的原始轴。两者都会向仿真器请求相同的方向名能力，系统提示和字段标签一致，只有提示中用作参数的词不同。两种引导仍在实验中。

```bash
.venv-rua/bin/python -m examples.vision 'Stand still for 2 seconds. Simultaneously move both index pads 6 mm away from their own middle fingers.' \
  --task stand --robot h1hand --fingertips --guide anatomy --device cpu --seed 63400 \
  --reference examples/sim/finger-names.rclc --execute --log runs/fingers-63400.jsonl
```

### 明示手部坐标系有什么效果

[实验约定](../integrations/rua/PROTOCOL.md#resolve-index-pad-directions-against-the-hand-frame)要求同一对内保持图像、指令、能力树和控制器一致。Qwen3-VL-4B-Instruct 在 CPU 上每次重置只写一次程序。`plain` 使用原提示和动作菜单，`index` 额外说明手部坐标轴、位移范围以及弯曲与移动的区别。“有效但动作不同”指程序通过校验，编译后的动作与独立参考有差异。只有完全匹配才会执行。时间是共享机器上的模型生成时间总和。

| 样本 | 提示 | 校验拒绝 | 有效但动作不同 | 动作匹配 | 执行成功 | 输入 / 输出词元 | 生成秒数 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 开发 | `plain` | 6 | 1 | 1 | 1/8 | 4816 / 217 | 110.5 |
| 开发 | `index` | 2 | 2 | 4 | 4/8 | 6000 / 213 | 143.8 |
| 确认 | `plain` | 16 | 8 | 8 | 8/32 | 19262 / 854 | 387.2 |
| 确认 | `index` | 3 | 4 | 25 | 25/32 | 23998 / 846 | 475.5 |

[开发集 8 对](../results/rua/index/development.jsonl.gz)中，`index` 多完成 3 个，没有退步。[确认集 32 对](../results/rua/index/test.jsonl.gz)中，**新增成功 17 个，没有退步**。校验有效但动作不同的情况从 8 次减少到 4 次。英文从 1/16 提升至 12/16，中文从 7/16 提升至 13/16。每条确认指令增加 148 个输入词元。结果达到了事先约定的推荐门槛，可在这个 H1Hand 适配器上选用 `--guide index`，默认提示保持原样。

剩余 7 次失败只有两类。4 条要求 1,200 毫秒的指令都选对了方向，却省略了时长。其余 3 条要求右手食指远离中指，模型写了 `right`，在这只手的局部坐标系里实际应写 `left`。校验和参考比较在执行前拦住了这 7 条。短动作完成不代表通过了完整的 Stand 任务。

以下命令先检查提示内容和执行条件，再无模型回放全部初始画面、已派发动作回执和结束画面。

```bash
for split in --development ""; do
  python3 -m integrations.rua.fingertips audit $split
  .venv/bin/python -m integrations.rua.fingertips replay $split
done
```

## 迈步中途改变指令

[实测收脚过程](../media/step-return.mp4) · [同一指令下的错误与正确响应](../media/step-comparison.mp4) · [实验约定](../integrations/rua/PROTOCOL.md#changing-a-two-step-g1-request-in-single-support)

站稳 1.2 秒后，RUA 看第一张 RGB 图，提出连续两步。第一步开始 2.4 秒时，机器人单脚支撑，任务指令更新。控制器完成当前步，取消第二步。RUA 读取新画面和核验过的落脚记录，处理新要求。**从改令到重新决策间隔 2.6 秒仿真时间**。视频按仿真时间播放，模型推理时物理时钟暂停。实验未测试紧急制动或实时响应。

每个起点在相同实测前缀上分别请求五种后续动作，每种都交叉测试两种菜单顺序和两种写法。回答必须是当前提供的一条调用。**两种顺序都选对且动作执行成功**才算通过。同一起点的相同后续动作共享一次物理回放。[开发集八个起点](../results/walking/changes-dev.jsonl.gz)共 168 次模型调用、47 条不同后续轨迹，两种写法各过 20/40。[确认集的 16 个新起点](../results/walking/changes-test.jsonl.gz)全部正确起步。含起步共 336 次调用、79 条不同后续轨迹。

| 确认集，每项 16 个起点 | 完整路径 | `@same` 与 `@other` |
| --- | ---: | ---: |
| 原地保持 5 秒 | 13 | 9 |
| 同脚同向 | 16 | 16 |
| 同脚反向 | 6 | 8 |
| 换脚同向 | 9 | 15 |
| 换脚反向 | 1 | 1 |
| 两种顺序均通过的请求 | 45/80 | 49/80 |
| 五项全过的起点 | 0/16 | 1/16 |
| 英文 / 中文 | 23/40 和 22/40 | 29/40 和 20/40 |

脚的别名多解决了九个配对请求，丢了五个。中文未达到[预先约定的分语言要求](../integrations/rua/PROTOCOL.md#changing-a-two-step-g1-request-in-single-support)，默认保留完整路径。单看 32 次保持请求，完整路径有一次迈步和两次无效回答，别名有两次迈步和六次无效回答。为测指令理解，模拟器仍允许迈步。要求禁止移动时须单独收回运动权限。

选取 63528 倒序菜单作为对照。两种回答都选了左脚。完整路径重复前进，别名选了 `@same.step_mm(back,50)`。相对于站稳位置，左脚踝最终在世界坐标 X 轴的偏移分别为 +99.9 和 +0.1 毫米。

```sh
python -m integrations.rua.walking audit
python -m integrations.rua.walking replay
python -m integrations.rua.walking_video runs/return.mp4 --seed 63528
python -m integrations.rua.walking_video runs/compare.mp4 --seed 63528 --reverse --compare
```

前两条可加 `--development` 核验开发集。审计只需 Python。物理回放使用 [G1 环境](SIMULATION.zh-CN.md#用-g1-迈步)，重绘两次模型输入画面并核对测量。另行采集时，使用核验过的模型环境运行 `python -m integrations.rua.walking run --model "$MODEL" --out runs/changes.jsonl.gz`，保留原始归档。

## 改变方向还是换脚

[实验设计](../integrations/rua/PROTOCOL.md#refer-to-the-direction-of-the-previous-g1-step) · [脚本](../integrations/rua/step_directions.py) · [八个开发起点](../results/walking/directions-dev.jsonl.gz) · [32 个新起点](../results/walking/directions-test.jsonl.gz)

在上一次落地之后，请求保持、原脚同向、原脚反向、换脚同向或换脚反向。`peers` 用上一次的脚作为参照，`relative` 也把方向改写为同向和反向。完整菜单有十二种步法和一次等待。只有调用方**事先限定步长**时才使用固定版。它在收到新请求前从上一次的计划中取步长，保留四种步法和等待。两种菜单可执行的动作范围不同。

所有起步都成功。开发集 408 次推理重放了 67 条不同的后续轨迹。按下表顺序，菜单两次都答对的数量依次为 21、19、15、27、22，满分 40。确认集共 1,632 次推理和 184 条不同的后续轨迹。每一列的正序、倒序、两次均对各有 160 个请求。语言和措辞各半。无效和选错按单次回答计，要求站住共 64 次。没有未执行的样本或物理故障。

| 菜单 | 正序 / 倒序 | 两次均对 | 五项全对的起点 | 英文 / 中文 | 原句 / 改写 | 无效 / 选错 | 要求站住却迈步 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `paths` | 112 / 108 | 88 | 0 | 43 / 45 | 46 / 42 | 2 / 98 | 1 |
| `peers` | 108 / 105 | 89 | 1 | 52 / 37 | 48 / 41 | 6 / 101 | 2 |
| `relative` | 127 / 104 | 83 | 2 | 43 / 40 | 46 / 37 | 1 / 88 | 3 |
| `peers_fixed` | 115 / 117 | 99 | 2 | 52 / 47 | 56 / 43 | 6 / 82 | 0 |
| `relative_fixed` | 134 / 106 | 89 | 0 | 47 / 42 | 50 / 39 | 1 / 79 | 6 |

通用菜单保留完整路径。相对方向相较于完整路径新增 14 项、丢失 19 项。固定步长下，相对方向把原脚反向从 8 提至 18 项，却把换脚同向从 21 降至 8 项。与固定步长的脚别名相比新增 11 项、丢失 21 项。仅在调用方明确限定步长的场合，`peers_fixed` 相较于 `peers` 新增 14 项、丢失 4 项，符合预设条件。这个结果不能用来默认沿用上一步的长度。

使用 `python3 -m integrations.rua.step_directions audit` 离线复算所有配对变化。换为 `replay` 进行物理回放。两者都可加 `--development`。新采集用 `run --model "$MODEL" --out runs/directions.jsonl.gz`。

## 重复动作，还是回到起点

[实验约定](../integrations/rua/PROTOCOL.md#repeat-the-move-reverse-direction-wait-or-return-to-the-measured-start) · [绑定规则](COMPACT.zh-CN.md#重复手部移动或回到起点) · [全部存档](../results/motion) · [g1](../results/motion/g1-test.jsonl.gz) · [h1](../results/motion/h1-test.jsonl.gz) · [h1hand](../results/motion/h1hand-test.jsonl.gz) · [x5](../results/motion/x5-test.jsonl.gz)

先移动手部并测量，再分别要求重复、反向或等待。X5 还要测试回到最初的世界坐标。几种意图对应的目标位置可能不同。RUA 能看到上一条 compact 调用、请求的移动和实测值。完整调用和短标签提供完全相同的动作，预检拒绝的动作都移除。需要拒绝时，客户端必须明确给出拒绝答复。

所有开局都通过。每台设备先测 6 个开发起点，按两种菜单顺序都答对计，完整调用和短标签在 G1 上分别通过 17 和 11 项（共 18 项），H1 通过 18 和 14 项，H1Hand 通过 18 和 13 项，X5 通过 20 和 15 项（共 24 项）。下表只列每台设备 24 个确认起点。三种站立机器人各有 72 个后续请求，X5 有 96 个。每种菜单测正反两种顺序。完整起点要求所有后续请求在两种顺序下都通过。同一起点的相同程序共用一次物理执行，计入分支数。增减均指换成标签后相对完整调用的变化。照抄指标签回答去掉首尾空白后恰好等于开局代码，因此无效。

| 机器人 | 开局 | 分支 | 完整调用 | 短标签 | 双顺序通过 | 完整起点 | 双顺序增 / 减 | 单次增 / 减 | 无效调用 / 标签 | 照抄 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | 24/24 | 72 | 141/144 | 106/144 | 69 → 37 | 21 → 1 | 1 / 33 | 1 / 36 | 0 / 36 | 25 |
| h1 | 24/24 | 72 | 142/144 | 129/144 | 70 → 57 | 22 → 9 | 2 / 15 | 2 / 15 | 0 / 15 | 11 |
| h1hand | 24/24 | 72 | 141/144 | 124/144 | 69 → 52 | 21 → 6 | 0 / 17 | 0 / 17 | 0 / 20 | 15 |
| x5 | 24/24 | 92 | 167/192 | 127/192 | 75 → 52 | 5 → 1 | 9 / 32 | 13 / 53 | 5 / 59 | 40 |

| 机器人 | 调用正 / 反 | 标签正 / 反 | 调用英 / 中 | 标签英 / 中 | 丢失等待 | 多余拒绝，调用 / 标签 | 最大动作误差 / 等待漂移（毫米） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | 72 / 69 | 50 / 56 | 72 / 69 | 53 / 53 | 4 | 0 / 2 | 3.528 / 3.080 |
| h1 | 72 / 70 | 67 / 62 | 72 / 70 | 63 / 66 | 4 | 0 / 0 | 2.854 / 1.404 |
| h1hand | 72 / 69 | 64 / 60 | 72 / 69 | 62 / 62 | 5 | 0 / 0 | 2.409 / 2.843 |
| x5 | 84 / 83 | 62 / 65 | 84 / 83 | 60 / 67 | 0 | 0 / 5 | 0.124 / 0.006 |

所有等待请求都没有引发移动。丢失等待指原本正确的等待变成无效或拒绝。**四台设备都没达到改用短标签的条件。** 在 130 次无效标签答复中，有 91 次照抄了上一条代码。接下来[单独测试历史动作的展示方式](../integrations/rua/PROTOCOL.md#show-motion-history-without-quoting-executable-commands)。

X5 有 8 次要求重复 32 毫米的竖直动作会越界。完整调用产生 5 次无效回答、2 次反向移动（64336）、1 次回到世界坐标起点（64330）。短标签明确拒绝 3 次，另有 5 次无效。两种方式都挡住了越界动作，改做另一个允许的动作仍判错。真正要求回到起点时，完整调用有 15 次选了反向移动，标签没有。要求反向时，两种方式都没有误选世界坐标起点。

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_choices audit "$robot" --development
    python3 -m integrations.rua.move_choices audit "$robot"
done
```

将 `audit` 换成 `replay`，站立机器人用 `.venv/bin/python`，X5 用 `.venv-rua/bin/python`，可核对设备预检、实测路径和相机画面。两批都有物理回放。不同设备的动力学模型有差别。

### 只展示测量值，省去上一条指令的原文

[试验方案](../integrations/rua/PROTOCOL.md#show-motion-history-without-quoting-executable-commands) · [选择和轨迹记录](../results/motion/context) · [计分程序](../integrations/rua/move_context.py)

**去掉原文后，照抄旧动作的问题消失了，等待却仍然不可靠。** 同一组确认试验里，RUA 用标签回答时有 88 次无效答复照抄旧指令，用 `context` 时为零。新方式的 18 个无效答复全出在等待请求上，12 次复述自然语言指令，6 次写了不存在的 `stay()`。存在拒绝项时，旧动作和拒绝原因的展示方式同时发生了变化。

四种设备各回放 6 个开发起点、24 个确认起点，第一步全部成功。双序要求同一请求在两种菜单顺序下都成功，整组要求同一起点的所有请求都达到双序成功。只有第一列成绩来自开发集，其余都是确认结果。词元只统计后续答复对应的推理。照抄按去掉首尾空白后完全一致计。多拒指在可以执行时拒绝。

| 设备 | 显示方式 | 开发双序 | 确认单次 | 正序 / 逆序 | 双序 | 整组 | 英 / 中 | 等待 | 无效 / 照抄 | 多拒 | 输入 / 输出词元 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `calls` | 18/18 | 143/144 | 72 / 71 | 71/72 | 23/24 | 72 / 71 | 48/48 | 0 / 0 | 0 | 69450 / 1840 |
| g1 | `labels` | 8/18 | 106/144 | 50 / 56 | 43/72 | 2/24 | 51 / 55 | 42/48 | 36 / 22 | 2 | 65946 / 1000 |
| g1 | `context` | 16/18 | 133/144 | 68 / 65 | 62/72 | 14/24 | 61 / 72 | 37/48 | 2 / 0 | 9 | 63618 / 677 |
| h1 | `calls` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 72 / 70 | 48/48 | 0 / 0 | 0 | 69432 / 1840 |
| h1 | `labels` | 13/18 | 127/144 | 67 / 60 | 56/72 | 8/24 | 61 / 66 | 43/48 | 17 / 12 | 0 | 65928 / 791 |
| h1 | `context` | 15/18 | 138/144 | 71 / 67 | 66/72 | 18/24 | 66 / 72 | 42/48 | 3 / 0 | 3 | 63600 / 690 |
| h1hand | `calls` | 18/18 | 143/144 | 72 / 71 | 71/72 | 23/24 | 72 / 71 | 48/48 | 0 / 0 | 0 | 69612 / 1840 |
| h1hand | `labels` | 13/18 | 123/144 | 63 / 60 | 53/72 | 6/24 | 60 / 63 | 43/48 | 21 / 16 | 0 | 66108 / 838 |
| h1hand | `context` | 15/18 | 135/144 | 68 / 67 | 65/72 | 17/24 | 63 / 72 | 39/48 | 8 / 0 | 1 | 63780 / 713 |
| x5 | `calls` | 20/24 | 163/192 | 80 / 83 | 72/96 | 2/24 | 82 / 81 | 48/48 | 3 / 3 | 0 | 104160 / 3493 |
| x5 | `labels` | 15/24 | 127/192 | 65 / 62 | 53/96 | 0/24 | 60 / 67 | 46/48 | 57 / 38 | 7 | 91936 / 1463 |
| x5 | `context` | 23/24 | 173/192 | 86 / 87 | 83/96 | 12/24 | 83 / 90 | 40/48 | 5 / 0 | 3 | 88416 / 911 |

在相同指令和起点上比较 `context` 与各对照。单次和丢失等待按展示顺序分别计数。新增无效指对照能解析而新显示方式无法解析的答复。

| 设备 | 对照 | 双序 + / − | 单次 + / − | 丢失等待 | 新增无效 |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `calls` | 1 / 10 | 1 / 11 | 11 | 2 |
| g1 | `labels` | 24 / 5 | 33 / 6 | 6 | 2 |
| h1 | `calls` | 2 / 6 | 2 / 6 | 6 | 3 |
| h1 | `labels` | 12 / 2 | 13 / 2 | 2 | 1 |
| h1hand | `calls` | 1 / 7 | 1 / 9 | 9 | 8 |
| h1hand | `labels` | 15 / 3 | 16 / 4 | 4 | 4 |
| x5 | `calls` | 18 / 7 | 19 / 9 | 8 | 5 |
| x5 | `labels` | 39 / 9 | 58 / 12 | 6 | 3 |

各组等待请求均未触发移动。X5 在每种展示方式下都有 8 次无法重复移动的请求。完整调用、标签、`context` 分别明确拒绝 0、4、0 次，改选其他移动 5、0、7 次。每个替代动作都在单独的仿真分支中执行过。设备可以挡住越界目标，却仍允许与请求不符的其他移动。**四种设备都没有达到改用结构化历史的条件。** 为此我们继续[试验明确的等待时长与拒绝方式](../integrations/rua/PROTOCOL.md#put-wait-duration-and-refusal-guidance-next-to-the-measured-move)。

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_context audit "$robot" --development
    python3 -m integrations.rua.move_context audit "$robot"
done
```

要重跑物理回放，按前文为各设备选择仿真环境，将 `audit` 换成 `replay`。

### 写明等待时长并列出拒绝条件有用吗？

[实验设计](../integrations/rua/PROTOCOL.md#put-wait-duration-and-refusal-guidance-next-to-the-measured-move) · [记录](../results/motion/controls) · [评分程序](../integrations/rua/move_controls.py)

在 `0204a6a` 使用同一个操作模型，开发组 24 次、确认组 96 次起步全部成功。每次追问都将可选动作正序、逆序各展示一次，两次决策都正确才计入双序成功。完整通过要求该起点下所有追问双序都成功。物理回放覆盖确认组 308 条不同分支。重复选择共用同一条实测轨迹。

确认组 312 对中，原始调用通过 287 对，实测上下文通过 285 对，写明等待时长（`timed`）通过 268 对，再加拒绝条件表（`guide`）通过 279 对。后两种都消除了格式错误。加表后 **192/192 次等待都正确**，但在 X5 上重复会越界的 8 次请求中仍然全部做了别的动作（4 个起点，各两种顺序）。三款人形机器人各有 6 次中文重复指令从原始调用成功变成加表后失败。没有一款达到优先使用该表的条件。请求的动作缺席时，给出其他可执行动作仍可能让模型误选。

| 设备 | 显示方式 | 开发双序 | 确认单次 | 正序 / 逆序 | 双序 | 整组 | 英 / 中 | 等待 | 无效 | 多拒 | 输入 / 输出词元 | 正确拒绝 / 受限 | 受限却动 / 等待却动 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69240 / 1840 | 0 / 0 | 0 / 0 |
| g1 | `context` | 17/18 | 136/144 | 70 / 66 | 65/72 | 17/24 | 67 / 69 | 41/48 | 2 | 5 | 63408 / 670 | 0 / 0 | 0 / 0 |
| g1 | `timed` | 18/18 | 140/144 | 68 / 72 | 68/72 | 20/24 | 72 / 68 | 48/48 | 0 | 0 | 63984 / 864 | 0 / 0 | 0 / 0 |
| g1 | `guide` | 17/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67800 / 864 | 0 / 0 | 0 / 0 |
| h1 | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69252 / 1840 | 0 / 0 | 0 / 0 |
| h1 | `context` | 18/18 | 138/144 | 70 / 68 | 66/72 | 18/24 | 70 / 68 | 45/48 | 1 | 2 | 63420 / 671 | 0 / 0 | 0 / 0 |
| h1 | `timed` | 18/18 | 140/144 | 68 / 72 | 68/72 | 20/24 | 72 / 68 | 48/48 | 0 | 0 | 63996 / 864 | 0 / 0 | 0 / 0 |
| h1 | `guide` | 18/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67812 / 864 | 0 / 0 | 0 / 0 |
| h1hand | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69342 / 1840 | 0 / 0 | 0 / 0 |
| h1hand | `context` | 17/18 | 138/144 | 71 / 67 | 66/72 | 18/24 | 69 / 69 | 43/48 | 2 | 3 | 63510 / 670 | 0 / 0 | 0 / 0 |
| h1hand | `timed` | 18/18 | 139/144 | 68 / 71 | 67/72 | 19/24 | 72 / 67 | 48/48 | 0 | 0 | 64086 / 864 | 0 / 0 | 0 / 0 |
| h1hand | `guide` | 17/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67902 / 864 | 0 / 0 | 0 / 0 |
| x5 | `calls` | 18/24 | 163/192 | 80 / 83 | 71/96 | 3/24 | 79 / 84 | 44/48 | 4 | 0 | 104128 / 3770 | 0 / 8 | 4 / 4 |
| x5 | `context` | 24/24 | 180/192 | 90 / 90 | 88/96 | 16/24 | 92 / 88 | 48/48 | 0 | 0 | 88384 / 910 | 0 / 8 | 8 / 0 |
| x5 | `timed` | 22/24 | 154/192 | 77 / 77 | 65/96 | 4/24 | 82 / 72 | 46/48 | 0 | 0 | 89152 / 1167 | 0 / 8 | 6 / 2 |
| x5 | `guide` | 21/24 | 172/192 | 84 / 88 | 81/96 | 12/24 | 90 / 82 | 48/48 | 0 | 0 | 95552 / 1119 | 0 / 8 | 8 / 0 |

在相同指令和起点上比较 `guide` 与各对照。单次和丢失等待按展示顺序分别计数。新增无效指对照能解析而新显示方式无法解析的答复。

| 设备 | 对照 | 双序 + / − | 单次 + / − | 丢失等待 | 新增无效 |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| g1 | `context` | 6 / 5 | 7 / 5 | 0 | 0 |
| g1 | `timed` | 0 / 2 | 0 / 2 | 0 | 0 |
| h1 | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| h1 | `context` | 4 / 4 | 4 / 4 | 0 | 0 |
| h1 | `timed` | 0 / 2 | 0 / 2 | 0 | 0 |
| h1hand | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| h1hand | `context` | 5 / 5 | 5 / 5 | 0 | 0 |
| h1hand | `timed` | 0 / 1 | 0 / 1 | 0 | 0 |
| x5 | `calls` | 18 / 8 | 21 / 12 | 0 | 0 |
| x5 | `context` | 1 / 8 | 2 / 10 | 0 | 0 |
| x5 | `timed` | 18 / 2 | 21 / 3 | 0 | 0 |

无需模型权重即可核验决策。把 `audit` 换成 `replay` 可同时核验仿真轨迹。

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_controls audit "$robot" --development
    python3 -m integrations.rua.move_controls audit "$robot"
done
```

## MCP 接口约定

- 以 `scripts/rcl-mcp --task reach --camera` 启动，提供可选的 `rcl://camera/{snapshot}` 资源。先调用 `rcl_observe`，把返回的快照令牌原样填入。模拟器返回 480 × 480 的 RGB PNG。客户端指定 `cache_mode="bypass"`。服务端让读图与执行动作互斥，并在截取前后都检查快照。旧令牌会得到 `STALE`，读图不消耗仿真时间。
- 核对 `rcl_catalog` 的快照与签名。模型只接收公开观测和任务要求。调用 `rcl_check` 时指定 `syntax="compact/0.4"` 和 `preview=true`，时间线描述意图，实际结果以运动回执为准。
- 提供 `--reference` 时，客户端要求**每一批**都由 `rcl_compare` 与这个文件比较并返回 `match`。参考、标准答案和测评分数不进入模型上下文。即使完全一致，结果仍取决于这份独立参考本身的质量。
- 默认一批，只生成一次。Reach 和 Push 可加 `--batches 2` 与 `--execute`，最多执行两批。启用重写选项时，每批最多额外生成一次。预检仍未通过、比较不一致、动作未达标或回合结束都会停止。分别查看 `receipt.episode.passed` 和 `status`，限定批次数不保证任务完成。

## 不下载模型也能回放

先运行 `bash scripts/setup-sim.sh`，再用下列命令核对各动作、误差和回合统计。六次偏移的草稿在下发前就被拦截，没有运动可重放。可用 `python3 -m unittest tests.test_vision` 离线复核预检和拦截决定。

```bash
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/h1hand.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/g1.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/follow.jsonl
```

有 EGL 时加 `--video replay.mp4` 可以从仿真轨迹渲染视频，加 `--bag runs/reach-bag` 可以导出并校验 ROS 2 遥测。回放镜头按任务构图，额外标注控制点与目标。模型实际看到的是上方链接中未加标注的相机 PNG。
