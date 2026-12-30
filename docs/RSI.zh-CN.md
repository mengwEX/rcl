# 用仿真反馈改进 RCL

[English](RSI.md) · **简体中文** · [RUA 实验报告](../integrations/rua/README.zh-CN.md) · [简写语法](COMPACT.zh-CN.md) · [预先固定的评测方案](../integrations/rua/PROTOCOL.md)

RUA 写出的程序可以语法合法、机器人每个动作都达到要求，最后仍然动错手指。需要把预检、运动和用户意图分开验收。[17 秒并排回放](../media/timing.mp4)展示两条中文指令，各自从相同的 H1Hand 初始状态执行两份真实模型输出。一条改善，一条退步。画面中的文字是英文译文，插入的阅读停顿不计入仿真时间。

## 哪些环节能自动改进

本项目的递归自我改进实验（RSI）限定在 **RUA 看到的动作调用说明**。程序分析开发集失败原因，生成候选改动，让同一个冻结模型重新写程序，在 MuJoCo 中测量执行效果。达标的版本进入下一轮，未达标的丢弃并保留记录。人负责制定候选范围、复核和发布。代码不会改模型权重、执行模型输出的宿主代码或改动真机控制器。

语言本身和驱动的变化另外测试，由人复核。例如，在完整外层动作组之间允许换行后，开发集 48 对首轮原文中，原先有效的 24 份保留原意，又有 21 份通过预检。[解析器对照](../integrations/rua/regression.py)要求观测和首轮原文完全相同，检查以前合法的程序和运动结果是否被改变。[命名点偏移](../integrations/rua/README.zh-CN.md)和[夹爪行程标定](ADAPTER.zh-CN.md)分别处理不同层的问题。

| 最先出现的差异 | 检查依据 | 可试的改动 |
| --- | --- | --- |
| 解析或预检失败 | 程序原文、报错位置、签名、快照 | 明确参数单位，增加可选诊断 |
| 程序合法但不符合意图 | 可信的独立参考程序与 `rcl_compare` | 修改动作调用说明或分组规则 |
| 指令与实测不一致 | 回执、控制点、坐标系、标定 | 修改本地驱动，重放同一份源码 |
| 运动成功但任务没完成 | 独立任务指标、新观测、应保持不变的部位 | 重新规划或细化任务验收 |

## 两轮自动搜索，两个候选都被拒绝

把之前的[分组写法实验](../results/rua/grouping.csv)转作开发数据，只用 `parallel` 组的 120 条记录。系统区分预检错误、首次动作组差异和执行错误。只有动作组宽度错误会触发本轮搜索。选出最常出错、还未尝试的一对动作类型，从可信参考程序抽取两个调用，并列演示先后做和同时做的不同写法。模型的错误输出不会直接变成下一轮提示。

每轮使用相同的初始 RGB 和 H1Hand 能力，每条指令只给一次生成机会，上限 144 个 token。动作部位、顺序、并行关系和数值都要匹配，机器人要完成运动并通过 HumanoidBench Stand 的整回合评分。采用条件为新增通过至少一条、零回退、每条平均新增输入不超过 128 个 token、总输出增长不超过 5%。下一轮从上一次通过检查的版本继续。

| 120 条开发指令 | 通过 | 新增 | 回退 | 处理 |
| --- | ---: | ---: | ---: | --- |
| 原说明 | 111 | 0 | 0 | 初始版本 |
| [两次手指调用示例](../results/rua/rsi/round-1.jsonl.gz) | 109 | 6 | 8 | 拒绝 |
| [手部平移与手指示例](../results/rua/rsi/round-2.jsonl.gz) | 119 | 9 | 1 | 拒绝 |
| [单独测试的时序说明](../results/rua/rsi/wording.json) | 117 | 6 | 0 | 进入新指令验证 |

第 2210 条原先多抬了一次左手，第二个候选修复了这个问题。第 2298 条原先正确，第二个候选却交换了两手的动作顺序，还把右手中指写成左手中指。[冻结记录](../results/rua/rsi/frozen.json)保留两个候选和每个新增、回退的案例。[搜索规则](https://github.com/mengwEX/rcl/commit/52fdfa6)和[新指令生成代码](https://github.com/mengwEX/rcl/commit/d668073)均提前提交。

## 新的时序说明能否推广

自动搜索失败后，单独[固定了一段中英文说明](https://github.com/mengwEX/rcl/commit/3e6a7d8)，只解释按顺序、同时和分组结束后的动作。这是人工提出的新假设，未增加具体的左右手、手指和数值示例。在新指令生成模型输出前先[固定开发结果](https://github.com/mengwEX/rcl/commit/d7f8120)。

192 条全新指令覆盖两种语言、两种时序、六个方向和八种动作组合。每条都把相同的 H1Hand 初始画面、能力和指令交给两个版本，分别生成一次程序。把**完全相同的源码**再交给 G1，使用它自己的默认时长。两台机器人共用模型原文，所以共 384 次生成、768 次仿真验证。生成到第 46 对后进程中断，从第 47 对继续。再次核对了原来 46 个文件的摘要，完全不变。

**新指令的结果没有达到采用条件。** 在 H1Hand 上，原说明通过 179/192，新说明通过 173/192。G1 配对结果相同。新增 1 条，回退 7 条。串行从 84/96 降至 79/96，并行从 95/96 降至 94/96。预定规则要求两台机器各新增至少 4 条、无回退，且满足上述成本限制。保留原说明。记录中的 `selected` 一列指参与验证的时序说明，最终的采用决定见 `recommend` 字段。

[逐项变化](../results/rua/rsi/confirmation.json) · [时序、语言和组合统计](../results/rua/rsi/confirmation.csv) · [程序和回执](../results/rua/rsi/confirmation.jsonl.gz)

## 遇到只有一个成员的并行组，能不能自动去掉括号

时序说明在开发集剩下的 3 个语法错误都是 `parallel` 只写了一项。下面这段草稿会在预检时被拒绝。

```rclc
body.stand(2000ms)
right.hand.move_mm(up,34)
parallel(left.hand.index.curl_pct(34))
```

有位用户只想弯左手食指，另一位还想同时把左手中指弯到 54%。两份错误草稿完全相同，自动去掉并行组只能满足前者。宿主会拒绝整批，保持快照不变，不消耗控制周期。`rcl_check(..., preview=true)` 可返回[错误说明](COMPACT.zh-CN.md#预检拒绝时的说明)。RUA 需要回看用户意图，再预检完整的新程序。

在 96 条人工构造的 H1Hand 修复指令上，普通错误信息通过 48 条，加入诊断后通过 53 条。诊断帮助修复了 8 条多余分组，也让 3 条原来能补全动作的指令退步。平均增加 53 个输入 token。启用条件为至少新增 4 条、零回退、平均增加不超过 80 个输入 token。保留为可选功能。两组各只允许一次纯文本修复机会。这个实验刻意平衡了两种错误，无法估计真实发生率。

[修复统计](../results/rua/repair.csv) · [模型原文与执行结果](../results/rua/repair.jsonl.gz) · [预先固定的实验](https://github.com/mengwEX/rcl/commit/e5ff038)

## 复现或扩展

从仓库根目录执行。第一条仅需要 Python 3.10+，可以检查公开结果与采纳决策。其他命令使用[人形仿真环境](SIMULATION.md)和 CPU 重放，无需下载模型权重。渲染视频需要 EGL。

```bash
bash scripts/verify.sh --offline
bash scripts/setup-sim.sh
.venv/bin/python -m integrations.rua.rsi replay --workers 4
.venv/bin/python -m integrations.rua.rsi_confirm replay --wording --workers 4
.venv/bin/python -m integrations.rua.repair replay --workers 4
MUJOCO_GL=egl .venv/bin/python -m integrations.rua.timing_video --out timing.mp4
```

`bash scripts/verify.sh --humanoid` 还会重跑旧的人形实验。按[对应环境说明](../integrations/rua/README.zh-CN.md)安装后，`--arms` 检查双臂工作台，`--agent` 重放 XPolicyLab 接入，`--all` 完成全部四类检查。重放读取存档，不会提交成绩。

以下命令在 CUDA 主机上用固定版本的大模型**重新生成**。请先完成上面的人形安装，并安装 uv。下载模型约需 8.9 GB。每次使用新的输出目录，保留历史结果。已有本地模型时可给 `fit`、`wording`、`run`、`generate` 加上 `--model /path/to/model`，全程保持同一模型。搜索从归档的开发基准开始。如果本机的采纳决定发生变化，先检查原因，再决定是否比较不同方法。

```bash
bash scripts/setup-rua.sh --model
SIM=.venv/bin/python
VLM=.venv-rua/bin/python
ROOT=runs/new-study
"$SIM" -m integrations.rua.rsi fit --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi wording --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi_confirm run --wording --root "$ROOT" --folder runs/confirm --workers 4
"$SIM" -m integrations.rua.repair prepare --folder runs/faults
"$VLM" -m integrations.rua.repair generate --folder runs/faults
"$SIM" -m integrations.rua.repair score --root "$ROOT" --folder runs/faults --workers 4
```

确认阶段中断时，使用相同的参数并加 `--resume` 继续。程序会检查提示、观测和已完整生成的连续配对记录。每次迭代都保留失败样本、计算所有生成成本、记录模型与驱动版本，并使用新指令复核后再决定采用与否。禁止使用保留集或 RoboDojo 布局、分数调优。这里的合成实验只用一个模型、两台相关的人形机器人和已知站立环境，不能推断真机能力或通用机器人的得分。
