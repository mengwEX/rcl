# RUA 如何使用 RCL

[English](README.md) · **简体中文** · [语法规范](../../docs/COMPACT.zh-CN.md) · [实验方案](PROTOCOL.md) · [原始结果](../../results/rua/) · [RoboDojo 适配器](../robodojo/README.zh-CN.md)

RUA 读取观测、选择动作、编写 RCL、检查回执，再决定下一步。RCL 提供通用语言和检查机制。机器人负责运动控制和实测反馈。这里用本地 [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) 作为可复现的示例操作端。模型实际生成了实验中的控制程序，语言核心不依赖任何模型。

[![RUA 在 MuJoCo 中追踪移动后的蓝色检测点](../../media/rua.gif)](../../media/rua.mp4)

[30 秒回放](../../media/rua.mp4)取自种子 102、103 和 174，以实测关节状态还原原相机画面，右侧显示模型输出，含一个失败案例。视频插入了阅读停顿，时钟显示实际仿真用时。

## 哪些改动有效

[接触操作与导航](contact/README.zh-CN.md)把实验从指向目标扩展到负载搬运、支撑、释放、行走和记忆。可以查看 RUA 在相同初始状态下实际写出的程序，以及每一步的设备验收过程。

**80 个配对场景，共 240 个完整回合**。在[比较前冻结三种接口](https://github.com/mengwEX/rcl/commit/555376a)。每组的初始像素、测量值和指令相同。每个回合最多生成三次，每次最多输出 144 个 token，计入结束符。模型能看到本回合此前的程序原文和动作回执，收不到隐藏目标或测评得分。RTX 5070 本地运行，BF16 贪心解码。[逐轮日志](../../results/rua/holdout.jsonl.gz) · [汇总表](../../results/rua/summary.csv) · [配对比较](../../results/rua/paired.json)

| 展示给模型的接口 | 首次预检通过 | 首次任务通过 | 最终任务通过 | 生成次数 | 平均输出 token / 回合 | 平均生成秒数 / 回合 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 标准 RCL 加完整示例 | 75 | 40 | 61 | 144 | 104.68 | 3.63 |
| 简写，未展示偏移调用 | 75 | 37 | 61 | 146 | 42.81 | 1.66 |
| 简写，展示 `offset_mm` | 79 | 55 | 78 | 109 | 30.03 | 1.18 |

完整简写方案相对标准方案新增通过 17 个，没有原来通过、后来失败的场景。输出 token 减少 71.3%，生成次数减少 24.3%。只改短语法主要节省 token。命名点偏移能减少模型手算坐标时的错误。两个简写组共用编译器，未展示偏移调用的一组没有自发使用它。实验同时改变了语法展示、签名列表和示例，不能将所有收益归于解析器。耗时包含本机预热和负载影响。

| 类型，每类 20 个 | 标准 | 简写 | 简写加偏移 |
| --- | ---: | ---: | ---: |
| 单臂 | 20 | 20 | 20 |
| 双臂 | 20 | 20 | 20 |
| 基于命名点的世界 XYZ 偏移 | 2 | 2 | 18 |
| 首次执行后标记移动 | 19 | 19 | 20 |

[独立检测台](workcell.py)有两台 X5 和四个彩色标记。每轮随机打乱字母编号和颜色，只能看 RGB 判断颜色与编号的对应关系。公开能力树列出标定好的检测点，位于桌面上方 270 毫米。机械臂控制点为 link6 原点。任务通过要求两臂位置误差均不超过 15 毫米、闭合误差均不超过 8 个百分点，包含应保持不动的部位。移动目标至少要再观测一次。这里测的是空载指向，未测试接触和抓取。偏移任务的占比、预标定、单一模型和合成指令都限制了推广范围。实验没有使用 RoboDojo 布局或榜单结果。

**种子 174 和 178** 的目标坐标写对了，但首次到点分别差 20.59 和 24.50 毫米，最后一次仍差 16.92 和 20.48 毫米。宿主取消了剩余的夹爪动作。两个失败结果原样保留。

## 持续改进流程

用仿真反馈迭代语言、调用说明和设备契约。改动经过人工复核，模型权重保持冻结。正式测评布局不进入该流程。

1. 保存指令、能力、模型原文、图像摘要、预检、回执、实测状态和独立的任务结果。在开发种子 0–23 上，最初的提示产生 72 次拒绝，其中 54 次为单位错误。改成完整示例后，标准语法不变，完成率由 0 提到 18/24。
2. 每轮检验一个通用设计。早期简写要求用点连接，模型用换行分隔完整调用时会失败。[开发集配对数据](../../results/rua/development.json)中 48 对首轮输出逐字相同。只允许在完整外层动作组之间换行后，原先有效的 24 份行为不变，新增接受 21 份，其中 19 份首轮完成，另 3 份错误程序继续被拒绝。实际执行后，后续观测和生成内容自然可能不同。
3. 记录收益和回退。[`regression.py`](regression.py) 检查初始图像、观测、指令、模型、原文、已通过的编译结果和物理效果。如果原有语义改变或有回合从通过变为失败，检查会报错。新开发数据使用同样的结构，通过 `--pair before.jsonl.gz after.jsonl.gz` 进行配对检查。
4. 冻结模型、提示、驱动、预算和比较规则后再跑新场景。完整记录每个案例，不覆盖早期结果。下一轮使用新种子。[实验协议](PROTOCOL.md)列出了每轮假设和划分。实验代码不会把候选改动自动部署到机器人上。

## 人形与意图复核

在[实时视觉客户端](../../docs/VISION.zh-CN.md)里，输入一句话，模型读取相机快照，使用和人工操作相同的 RCL 工具。[有界搜索](../../docs/RSI.zh-CN.md#哪些错误值得再写一次)选择了仅在 `SYNTAX` 时重写。在 192 条新指令上，动作达标由 89 条增至 96 条，H1 的改进未达到门槛，仍然只供实验。

在[人形动作的递归自我改进（RSI）实验](../../docs/RSI.zh-CN.md)中，两个自动候选分别回退 8 条和 1 条。另一条人工时序说明在开发集新增通过 6 条，却在 192 条新指令上从 179 条降至 173 条。预检诊断帮助 8 条修复，也损失 3 条。保留原版调用说明和可选诊断。[17 秒动作对照](../../media/timing.mp4)

| 实验 | 观察 | 决策 |
| --- | --- | --- |
| [看 H1Hand 相机写 32 次手势](../../results/rua/gestures.csv) | 原文直接在 H1Hand 和 G1 各通过 30/32。两组都把两条英文抬手指令写错方向。16 条中文在两组全部通过。 | 省略的时长由设备能力决定，总时长分别为 3.6 秒和 4.8 秒。照抄 H1Hand 的展开时长，G1 有 32 次预检失败。手写统一 2 秒的手指时间也能适配两台设备。H1 在运动前就拒绝缺失的手指。 |
| [48 条人工草稿](../../results/rua/review.csv) | 模型直接确认或改写，通过 28 条。追加结构化动作预览后只通过 22 条。两组都漏掉了全部 12 个手指错误。 | 预览保留为可选检查工具。合法程序也可能动错部位。 |
| [192 条全新人工草稿](../../results/rua/agreement.csv) | 直接复核漏放 50/96 份错误草稿。另一次调用只读指令独立转写，再用 `compare` 比对，漏放 0/96，正确草稿 96/96 均通过。每次复核平均输出由 8.8 增至 30.2 个 token。 | 记录差异供检查。合成错误的频率和形式不代表真实分布。同一模型的两次调用可能重复同一种错误。 |
| [120 对人形动作分组](../../results/rua/grouping.csv) | `parallel(a,b)` 通过 111 条，实验写法 `a & b` 通过 118 条。两组都完成全部 60 条同时动作。新写法在串行任务上新增 9 条、回退 2 条，仅节省 0.54% token。 | 保留 `parallel`。候选写法未达到事先规定的无回退和节省 5% token 的条件。公开语法不接受 `&`。 |

人形实验在有效动作完成后继续运行 HumanoidBench Stand 到回合结束，并同时核对请求内容、实测动作和站立成绩。复核实验额外在仿真中执行改写结果以评估效果。`compare` 接口本身绝不下发动作。历史的 [2,900 个脚本回合](../../docs/EVALUATION.zh-CN.md)单独统计。

## 完整路径与时序

[XPolicyLab 适配实验](../robodojo/bridge.py)使用独立工作台的真实画面，两路环境按相反顺序提交观测和取回动作。模型只读公开观测。8 条开发指令按严格时序验收，从 1/8 到 6/8，再到 8/8。两次改动分别是提供完整签名、明确同时与依次的语义。早期两份日志只检查终点，分别为 2/8 和 8/8。回放时还会按严格规则验收。

[96 条新指令](../../results/rua/addressing.csv)全部包含平移动作。早期只解释裸方法名的方案 96 条均被语法拒绝。完整目录和新调用说明下，95 条合法，92 条满足终点要求，**91 条严格通过**。其中 3 条多平移一次，1 条多等待一次，1 条把单个动作放进并行组。严格指标会核对精确分组和参数，其他在物理上也可行的写法可能被扣分。

不看原稿的独立转写拦住 5 条问题程序，也误拦了 **35/91 条正确程序**，主要因为把同时动作写成了依次执行。另一份模型答案不适合直接充当强制放行条件。有可信参考程序时才据此核对。[逐轮记录](../../results/rua/addressing.jsonl.gz)

## 到点和位姿的不同要求

- **标定闭合度**。X5 的指令范围允许 −10 到 44 毫米，实际滑动关节范围是 0 到 44 毫米。按物理行程标定后，平均误差在 [MuJoCo](../../results/rua/sweep-mujoco.json) 从 9.03 降到 0.64 个百分点，在 [Isaac Sim](../../results/rua/sweep-isaac.json) 从 9.05 降到 0.70。双夹爪都在 8 个百分点内的设置由 9/21 变为 21/21。[早期对照实验](../robodojo/PROTOCOL.md)仍保留原量程。
- **检查手腕偏转**。只对空载到点降低逆运动学中的朝向权重。在同一批 120 个新目标上，15 毫米内的到点次数在 [MuJoCo](../../results/rua/pointing-mujoco.csv) 从 91 升到 120，在 [Isaac Sim](../../results/rua/pointing-isaac.csv) 从 81 升到 103。最大朝向偏差约 31°。两套引擎的驱动和速度限位实现有差别。
- **在既有时长内稳定末端**。再取 120 个新目标，在 800 毫秒的跟踪动作内最多留出两个 40 毫秒反馈周期。与空载到点设置合用时，两套引擎均通过 120/120，平均误差 0.17 和 0.38 毫米。额外要求偏转不超过 5° 时都只通过 102/120。[MuJoCo 对照](../../results/rua/settling-mujoco.csv) · [Isaac 对照](../../results/rua/settling-isaac.csv)
- **交回模型操作**。[另外 96 个全新的偏移任务](../../results/rua/transfer.csv)中，冻结模型的[首轮原文逐字相同](../../results/rua/transfer.json)。原驱动通过 88 条，选用 `Bench(..., point_only=True)` 后 96 条均一次完成。额外要求手腕偏转 ≤ 5° 时，结果反过来是 **88 对 76**。因此空载优化仍需显式选择。姿态重要时应使用 `pose` 并测量两项误差。该组数据不会替换早期比较。

## 本地复现

如需用相同输入重新生成，下载[图像包](https://github.com/mengwEX/rcl/releases/download/v0.2.1-alpha.1/rua-rgb.tar.gz)，完成安装后运行 `.venv-rua/bin/python -m integrations.rua.images rua-rgb.tar.gz --restore runs/observations`。在新目录中恢复 `targeting`、`call-examples`、`retry` 共 432 对画面和观测，不包含模型答案或参考程序。

在 x86_64 Linux 或 WSL 的仓库根目录执行。前两条只需 Python 3.10+。后续使用 Python 3.11、CPU MuJoCo 以及约 8.8 MB 经过哈希校验的机器人文件。在 EGL 驱动和字体一致的机器上加 `--pixels` 可以逐像素核对。

```bash
python3 -m integrations.rua.report
python3 -m integrations.rua.regression
bash scripts/setup-rua.sh
source .venv-rua/bin/activate
python -m integrations.rua.replay
python -m integrations.rua.replay --variant offset --seed 174
python -m integrations.rua.transfer --replay
python -m integrations.rua.render --out runs-preview.mp4
python -m integrations.rua.pointing --audit --backend mujoco
python -m integrations.rua.pointing --audit --backend isaac --settling
```

[发布页](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1)提供 `rua-rgb.tar.gz`。执行 `python -m integrations.rua.images rua-rgb.tar.gz` 可按日志里的像素摘要校验 1,109 张去重后的 PNG。`replay` 也接受 `--stage initial`、`examples` 或 `lines`。点号限定版需要使用[对应历史解析器](https://github.com/mengwEX/rcl/commit/b2d52a5)。`report` 会核对全部 384 个语言实验回合和 700 次生成，不修改已有结果。

人形任务使用单独的 [HumanoidBench 环境](../../docs/SIMULATION.zh-CN.md)。分组和复核实验在 CPU 上可能耗时数分钟。

```bash
bash scripts/setup-sim.sh
.venv/bin/python -m integrations.rua.gestures replay
.venv/bin/python -m integrations.rua.review replay
.venv/bin/python -m integrations.rua.agreement replay --workers 4
.venv/bin/python -m integrations.rua.grouping replay --workers 4
```

需要重新调用模型时使用 CUDA GPU。以下流程下载约 8.9 GB 冻结模型，每次试验应使用新目录。重放已保存程序和重新生成程序是两种检查。硬件、数值计算内核、依赖版本可能影响解码。

```bash
bash scripts/setup-dojo.sh --agent
source .venv-rua/bin/activate
POLICY=.external/RoboDojo/XPolicyLab/policy/RUA
bash "$POLICY/download_checkpoint.sh"
MODEL="$POLICY/checkpoints/RoboDojo-qwen3vl-arx_x5-ee-0"
python -m integrations.rua.trials --raw .external/rua --dojo .external/rua --model "$MODEL" --out runs/fresh --split holdout --variant examples short offset --images
python -m integrations.rua.report --root runs/fresh-report --pack holdout runs/fresh
python -m integrations.rua.report --root runs/fresh-report --holdout-only --write
python -m integrations.rua.transfer --model "$MODEL" --root runs/new-transfer
python -m integrations.rua.addressing --replay
```

先用 `bash scripts/setup-rua.sh` 安装独立工作台几何模型。[适配器安装脚本](../robodojo/README.zh-CN.md)提供 XPolicyLab。只装模型也可用 `bash scripts/setup-rua.sh --model`，运行时省略 `--model` 路径就从模型仓库读取同一版本。`addressing` 和 `bridge` 即使只回放也需要 XPolicyLab。重新生成人形记录时，对同一个实验模块依次用 `.venv/bin/python` 执行 `prepare`、`.venv-rua/bin/python` 执行 `generate --model "$MODEL"`、`.venv/bin/python` 执行 `score --root runs/your-report`。三步共用一个新的 `--folder`。Isaac Sim 的操作见[控制器复现说明](../robodojo/README.zh-CN.md)。
