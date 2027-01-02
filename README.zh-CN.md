# Robot Control Language

[English](README.md) · **简体中文**

**RCL 是供 RUA 操作机器人的通用控制语言。** RUA 可发现关节、连杆、接触传感器和可用动作，用程序组合目标，根据实测结果决定下一步。各家机器人自行实现轨迹、平衡和电机控制。RCL 与具体模型解耦，首个规格面向人形机器人，也支持单臂和双臂。

[身体与关节控制草案](docs/BODY.zh-CN.md) · [接入 RUA](docs/AGENT.zh-CN.md) · [简写语法](docs/COMPACT.zh-CN.md) · [核心规范](SPEC.zh-CN.md) · [适配新机器人](docs/ADAPTER.zh-CN.md) · [接触与移动](docs/CONTACT.zh-CN.md) · [双臂扩展](docs/DUAL-ARM.zh-CN.md) · [RUA 实验](integrations/rua/README.zh-CN.md) · [RoboDojo](integrations/robodojo/README.zh-CN.md) · [Apache-2.0](LICENSE)

**项目处于开发阶段。** [dev/contact 分支](https://github.com/mengwEX/rcl/tree/dev/contact)包含尚未发版的语言实验。已发布的 [0.2.1 alpha 1 预览版](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1)基于 [0.2.0](https://github.com/mengwEX/rcl/releases/tag/v0.2.0)，Python 包版本仍为 `0.2.1a1`。复现实验时请一并记录 Git 提交、核心协议和机型规格标识。

## 同时控制关节与部位

[Body 草案](docs/BODY.zh-CN.md)支持在一个姿态中同时抬左手、弯左中指和转右肘。适配器声明关节方向、限位、联动关系及控制权限，返回每个目标的实测结果。

```body
pose(1000, shift_mm(left.hand, up, 40), curl_pct(left.hand.middle, 45), by_deg(right.elbow.pitch, 10))
```

## 让机器人站稳、同时抬起双手，再弯曲左手食指

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

选择 `syntax="compact/0.4"`，把[这三行](examples/sim/gesture.rclc)作为一批提交。`move_mm` 用毫米，`curl_pct` 按校准行程指定闭合百分比。换行串行，`parallel` 同时开始。省略时长时，宿主按设备能力补全。H1Hand 用 3.6 秒，G1 的手指需要更久，整批用 4.8 秒。H1 缺少独立手指，预检返回 `NO_TARGET`，没有执行任何动作。

**[用一句中文直接操作](docs/VISION.zh-CN.md)。** 本地视觉语言模型通过 MCP 分别为 H1Hand 和 G1 写出了上面的三行程序，可以从只预览开始。在[完整 Reach 回合](media/vision.mp4)里，模型读取两次相机画面并下发两批动作，1,000 个控制周期里有 935 个周期手在目标 5 厘米内。

## 不装仿真器也能试用

准备 Python 3.10+ 和较新的 Git，只下载语言实现、数据格式、示例与指南。模拟驱动会打印能力树并返回打招呼动作的回执。机械臂示例只预览程序，不下发动作。这些命令都无需模型、硬件或第三方 Python 包。

```bash
git clone --filter=blob:none --sparse --depth 1 --single-branch --branch dev/contact https://github.com/mengwEX/rcl.git
cd rcl
git sparse-checkout set rcl schemas examples docs
python3 -m rcl tree
python3 -m rcl run examples/greet.rcl
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
```

要在同一目录里继续运行仿真或查看实验记录，联网执行 `git sparse-checkout disable` 即可补齐当前提交的其余文件。后文的完整安装步骤从一个新目录开始。

## 让模型实际写 RCL

**[同一行指令，双手前移、单手前移或原地等待](media/each-seen.mp4)。** 在三次 G1 仿真中，RUA 选了相同的 `each_seen(rose).move_mm(forward,24,800ms)`。给定起始动作后，宿主实测每只手的位移，只让上升至少 12 毫米的手向前移。[比较四种机器人和三种菜单](docs/VISION.zh-CN.md#让所有符合条件的部位一起动)。

**[并排看三种按键接口](media/switch-colors.mp4)。** 给 X5 同一条指令，分别只给按键编号、附上颜色表、允许用颜色名作参数。实测曲线能区分按错键、次序不对和时长不对。[查看对照结果](docs/CONTACT.zh-CN.md#直接用颜色名写指令)。

**[看 RUA 怎样操作仿真机器人](integrations/rua/contact/README.zh-CN.md)。** 可以看它[按压弹簧把手](media/spring-lever.mp4)、[推箱](media/push-contact.mp4)、[跟随变化的路标](media/junction.mp4)，或[在同一张桌面上分别执行三条指令](media/shared-table.mp4)。视频展示选取的案例，报告分别列出模型决策、实测运动和任务结果。

例如，在 [H1Hand 迷宫实验](results/rua/contact/finish.csv)中，RUA 有 69/72 次经过全部三个路标，但没有一次走满规定时间。临近截止时按剩余时长刷新可用动作，**严格通过达到 56/72**，仍有 15 次碰墙。可以[查看一次失败](docs/RSI.zh-CN.md#下一次回答修好了吗)，或在仓库根目录运行 `bash scripts/verify-contact.sh audit finish` 重算整组对照。

[![模型通过 RCL 操控两台 X5 追踪移动后的蓝色检测点](media/rua.gif)](media/rua.mp4)

[30 秒回放](media/rua.mp4)同时显示原始程序、仿真画面和实测误差，包含失败案例。在独立的 MuJoCo 工作台中，固定 Qwen3-VL-4B-Instruct，给三种接口相同的 80 个场景、初始图像和指令。每个场景最多生成三次。

| 给模型看的接口 | 首轮完成 | 最终完成 | 平均输出 token / 回合 |
| --- | ---: | ---: | ---: |
| 标准语法和完整示例 | 40/80 | 61/80 | 104.68 |
| 简写 | 37/80 | 61/80 | 42.81 |
| 简写加 `offset_mm` 签名与示例 | 55/80 | **78/80** | **30.03** |

简写先降低了生成成本。加入 `left.tool.offset_mm(a,5,-20,15)` 这样的调用后，宿主根据当前快照中的命名点计算目标，减少模型手算坐标的错误。偏移任务从 2/20 提高到 18/20。整体新增通过 17 个，回退 0 个，平均输出 token 减少 71.3%。实验同时改变了语法说明、动作目录和示例。这组 X5 任务限于空载指向和夹爪开合，另有 [Fetch 仿真实验](results/rua/contact/refined.csv)测试抓取、抬升和释放。尚未验证真机。

[RUA 实验报告](integrations/rua/README.zh-CN.md)解释如何从失败中改进语法、用新场景验证、保留回退案例。RUA 由模型在推理时选择动作，按 [RoboDojo Agent 方向](integrations/robodojo/README.zh-CN.md)接入。所有改进使用独立仿真。WSL 的 Isaac Sim 相机没有可用的 RTX 渲染，尚无 RoboDojo 正式成绩。

在仓库根目录，前两条命令仅用 Python 3.10+ 即可检查记录。后两条用 uv 安装独立环境，在 CPU 上重放 240 个回合，无需下载大模型。

```bash
python3 -m integrations.rua.report
python3 -m integrations.rua.regression
bash scripts/setup-rua.sh
.venv-rua/bin/python -m integrations.rua.replay
```

## 如何判断一次改动该不该保留

[六项配对实验](docs/RESULTS.zh-CN.md)中的一项测试在松手后改变目标。64 个布局各测停手、堆叠、交换三条后续指令和两种菜单顺序。按名称继续剩余工作后，六次全过的布局从 **2 个升至 32 个**，也有一个原本通过的布局退步。128 次停手请求里仍有 12 次发生后续搬运。在本地打开[离线查看器](results/rua/inspector.html)，可逐条对比全部 44 组实验。

人形动作的 [RSI 实验](docs/RSI.zh-CN.md)会从失败案例选取示例，重写调用说明，交给原模型重新生成并执行。一个候选把 111/120 提到 119/120，却让原本正确的右手动作变成了左手，因此保留原版。可以看[两次并排回放](media/timing.mp4)，或用 `bash scripts/verify.sh` 离线复核结果。

## RUA 如何控制机器人

| 浏览器 Agent | RCL |
| --- | --- |
| 读取无障碍树 | `observe()` 返回身体树、动作限制、传感器读数、场景和快照 |
| 定位元素 | `left.hand` 选左手，`left.hand.index` 选食指，`goal` 引用场景目标 |
| 点击、按键 | `move` 平移、`curl` 弯指、`stand` 稳定站立、`reach` 到点、`path` 经过多个途经点 |
| 批量操作 | 点号串行，`parallel` 并行，`wait` 让本地控制器继续运行 |
| 检查页面变化 | `check` 预检整批，`run` 回报目标、实测值、误差、动作状态与任务得分 |

下面是标准写法，显式指定每个时长。手指动作用 2 秒，整批在 H1Hand 和 G1 的 Stand 环境都用 4.8 秒。

```rcl
rcl("humanoid/0.2")
  .body.stand(2000ms)
  .parallel(
    left.hand.move(up, 10cm, body, 800ms),
    right.hand.move(up, 10cm, body, 800ms)
  )
  .left.hand.index.curl(70%, 2000ms)
```

换到 Reach 环境，读取目标后可以直接写下面这句。适配器用上游单手策略控制全身，当前只暴露左手。手指、迈步等能力以每次实际返回的树为准。

```rcl
rcl("humanoid/0.2").left.hand.reach(goal, 10000ms)
```

### 用左脚或右脚迈步

`body.stand()` 成功后重新观察。[G1 驱动](docs/SIMULATION.zh-CN.md#用-g1-迈步)允许一次下发两步。第一步期间收到新任务，可以取消第二步。运行 `.venv/bin/python -m examples.walk` 体验中途改令。

```rclc
left.foot.step_mm(forward,60)
right.foot.step_mm(forward,60)
```

在 48 组 MuJoCo 脚本实验中，144 步的抬脚、离地移动、支撑脚漂移和稳定落地检查全部通过。平地最大落脚误差为 1.86 毫米。

[看迈步中途改令](media/step-return.mp4)，或[比较同一句话下的两次回答](media/step-comparison.mp4)。[单独测试 RUA](docs/VISION.zh-CN.md#迈步中途改变指令)时，模型在 16 个新场景里都正确起步。后续任务要求正反两种菜单都通过，完整路径达到 45/80，脚的别名达到 49/80。别名漏掉了更多原地保持请求。

## 不同机器人如何实现同一个动作

厂商实现三个方法。用 `describe()` 公布本机能力与测量，用 `preflight()` 检查本地约束，再用 `execute()` 执行一组动作并报告实测值。RCL 宿主负责解析、冲突检查、请求去重和误差验收。[适配指南](docs/ADAPTER.zh-CN.md)逐项说明了控制点、坐标系和验收标准。

开发者可用 `python3 -m rcl.conformance tree.json --emit-examples calls.json` 从保存的观测中[为当前设备生成调用示例](docs/COMPACT.zh-CN.md#为当前设备生成调用示例)。每个示例都针对这份快照通过了公开检查，命令不会下发动作。

例如，下面的[机械臂脚本](examples/arm.rcl)先抬高工具中心点 5 cm，再移到场景目标，最后把夹爪闭合至 60%。两套[内存驱动](examples/arm.py)分别用毫米和编码器计数，坐标轴顺序也不同。用 Python 3.10+ 在仓库根目录直接试用，无需安装仿真依赖。

```bash
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
python3 -m examples.arm run examples/arm.rcl --model mm
python3 -m examples.arm run examples/arm.rcl --model counts
```

## 在 WSL 或 Linux 上跑

在 x86_64、Python 3.12、CPU 环境验证。需要 Git，推荐安装 uv。脚本下载固定版本的 [HumanoidBench](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab) 和 CPU 依赖，首次运行请预留数 GB 空间。

```bash
git clone --branch dev/contact https://github.com/mengwEX/rcl.git
cd rcl
bash scripts/setup-sim.sh
source .venv/bin/activate
python -m rcl.sim tree --task stand
python -m rcl.sim run examples/sim/gesture.rcl --task stand
python -m rcl.sim run examples/sim/portable.rcl --task stand --robot g1
python -m benchmarks.replay --manual results/manual/push-805.jsonl
python -m examples.mcp_operator --task push --seed 805
```

最后一条启动交互式 MCP 客户端，每行输入一个完整程序，Ctrl+D 退出。让 RUA 接管时，可用 `python -m rcl.sim.mcp_server --task push --seed 805` 作为 stdio 服务。每个进程维护一个回合。`rcl_observe` 和 `rcl_catalog` 返回快照与可用签名，`rcl_check` 预检整批，`rcl_compare` 比对两份程序，`rcl_run` 执行并返回实测结果。

用[三个客户端共享同一机器人](docs/ADAPTER.zh-CN.md#同一会话的三种权限)，分别负责感知、规划和执行。运行 `python -m examples.roles --model h1hand`，可以看到前两端发送动作时均被拒绝，执行端让人形机器人站起并移动一根食指。

指定运动时长时，[`rcl_durations`](docs/COMPACT.zh-CN.md#运动时长与停顿) 会给出当前设备支持的参数写法和时间间隔。支持这项动作的手可以用 `left.hand.index.move_mm(up,8,1200ms)` 花 1.2 秒移动。停顿则用 `wait_ms(1200)`。

下面先通过 MCP 检查机械臂的位置、闭合度与重复请求，再运行开头的人形程序并重放。每次记录用新的日志路径。`--preview` 让客户端在执行前打印计划，若只做预检请用 `python -m rcl.sim check`。

```bash
python -m examples.compact --model counts
python -m examples.mcp_operator --task stand --program examples/sim/gesture.rclc --syntax compact/0.4 --preview --log runs/gesture.jsonl
python -m benchmarks.replay --manual runs/gesture.jsonl
```

安装后运行 `python -m examples.rua` 或 `python -m examples.rua --arm`，同一个示例客户端会从树里找出可执行 `reach` 的部位。参见 [MCP 配置](docs/ADAPTER.zh-CN.md#3-供-rua-操作)和[仿真复现说明](docs/SIMULATION.zh-CN.md)。

只试语言可以跳过仿真安装。Python 3.10+ 在项目根目录运行 `python3 -m rcl tree` 与 `python3 -m rcl run examples/greet.rcl`。这两个命令使用 [0.1 MockRobot](docs/MOCK.md)，只验证协议。运行测试用 `python3 -m unittest discover -v`。

## 通过 MCP 操作人形机器人

[![手动通过 MCP 操作 H1Hand 推箱子，蓝点为左手控制点，绿色为目标](media/mcp-805.gif)](media/mcp-805.mp4)

**一次真实的协议交互**　上图是 [MCP 操作记录](results/manual/push-805.jsonl) 在 MuJoCo 中的回放。第 805 号种子，第一次推过了头，读回箱子位置后绕到另一侧推回。4 批脚本、4.88 秒仿真时间，箱子距目标从 13.06 cm 缩至 4.84 cm，得分 966.55，过关线 700。环境在首次入圈时结束，末条手部轨迹被中断。一次任务成功可以包含动作失败。

## 同一段源码在不同机型上表现怎样

[完整脚本](examples/sim/portable.rcl) 先站稳，再依次向六个方向移动左手，最后同时抬起、放下双手。对三种配置提交完全相同的源码。每种配置共 100 个回合、1,000 次手部位移，种子 500–599。可以看 [三机并排回放](media/transfer.mp4)。

| 配置 | 底层控制 | 站立与 11 项动作全部通过 | 平均位移误差 | P95 |
| --- | --- | --- | --- | --- |
| H1 | 位置控制 | 100/100 | 0.765 mm | 1.851 mm |
| H1Hand | 位置控制 | 100/100 | 4.300 mm | 5.376 mm |
| G1 | 力矩控制 | 100/100 | 1.198 mm | 1.767 mm |

[四指脚本](examples/sim/fingers.rcl) 在 H1Hand 和 G1 各通过 100/100 回合。普通 H1 因缺少独立手指，在整批开始前返回 `NO_TARGET`。G1 目前仅支持 Stand。查看[手部位移](results/portable/summary.csv)和[手指闭合度](results/fingers/summary.csv)统计。

要让一根手指平移指定距离，在 H1Hand Stand 中启用 `--fingertips`，站稳后使用 `left.hand.index.move_mm(up,10)`。局部 `up` 指向手背。[双手示例](examples/sim/index.rclc)和[配对测量](docs/SIMULATION.zh-CN.md#食指指腹平移)展示了驱动为什么还要稳定手掌。

## 固定规划器的 2,900 个人形仿真回合

在同一台 H1 的两种末端配置上各测了三项任务。下表是带灵巧手的 H1Hand，每种方法均为同一组 100 个种子的配对实验。

| 实验 | 通过回合 | 另外观察到的变化 |
| --- | --- | --- |
| Stand，固定关节目标 → 踝部反馈 | 0 → 100 | 加入双手和手指动作后仍全过，1,000 次手部位移的平均误差 4.29 mm |
| Reach，逐轴移动 → 引用目标 | 39 → 99 | 每回合从 20 批减至 2 批。开启局部补偿后，目标 5 cm 内的时间占比从 64.16% 增至 88.86% |
| Push，直接推 → 分段接近 → 观测后补推 | 25 → 36 → 54 | 排除初始就在目标内的场景，且要求采样到手或前臂接触，补推通过 51/97 |
| Push，逐点提交 → 合并为 `path` | 68 → 68 | **另取 100 个种子**，逐场成败相同，平均 7.94 → 3.07 批 |

前 3 行使用种子 100–199，最后一行使用 300–399，不能跨行把 54 到 68 归因于路径合并。连同跨机型测试，全部 2,900 回合都由固定脚本读取仿真真值完成，独立的 MCP 操作示例不计入。没有测语言模型推理速度、视觉识别或真机迁移。H1 和 G1 为同一厂商的机型，跨厂商兼容性仍待验证。

[首轮汇总与置信区间](results/holdout/summary.csv) · [路径实验](results/paths/summary.csv) · [ROS 2 离线回放包](results/ros/push-102/) · [规划器源码](benchmarks/agent.py)

运行 `python3 -m benchmarks.audit` 即可从存档重算并核对全部 CSV，无需物理引擎。安装仿真后加上 `--physics --workers 7` 可从每个初始状态重新执行存档里的原始 RCL，逐批比对报告和得分。

## 开发与接入

- [通用语言规范 0.2](SPEC.zh-CN.md) 定义文本、动作、场景、调度和幂等。[旧版 0.1](docs/LEGACY.zh-CN.md) 与[人形部位约定](docs/HUMANOID.md)供已有调用方参考。
- [动作目录 Schema](schemas/catalog.schema.json)、[程序 Schema](schemas/program.schema.json)、[能力树 Schema](schemas/tree.schema.json) 与 [回执 Schema](schemas/receipt.schema.json) 描述数据格式。参数范围与资源冲突还要经过运行时预检。
- [通用驱动接口](rcl/adapter.py)、[仿真实现](rcl/sim/)和[一致性测试](tests/) 给出可执行的接口约定。新增动作请说明控制点、单位、坐标系、锁、完成条件与失败案例。

本仓库的 RCL 源码和规范采用 [Apache-2.0](LICENSE)。外部环境、模型、训练权重和机器人资产由安装脚本单独获取，遵循各自的许可。这里没有真机输出接口。
