# RUA 接触操作与导航实验

[English](README.md) · **简体中文** · [语言与设备约定](../../../docs/CONTACT.zh-CN.md) · [人形和 Fetch 实验方案](PROTOCOL.md) · [双物体实验方案](../tabletop/PROTOCOL.md)

操作者读取相机画面和观测树，编写 RCL，查看实测反馈，再决定下一步。实验用 [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17)，固定权重，贪心解码，每轮最多输出 144 个 token。这里测量的是仿真中的 Agent 接口能力，全部成绩独立于 RoboDojo。

## RUA 换了个名字称呼圆垫，该不该执行

[观看同一条回答的三次回放](../../../media/equivalent.mp4)。前两栏的相机输入相同。要求先蓝后红，把两个方块放到同色圆垫上。RUA 用 `p,q` 称呼垫子。左栏要求逐字复制，拒绝了回答。中间一栏核对完整的搬运顺序，确认两种写法等价后执行。右栏换了布局，`p` 是红垫，同样的检查拒绝执行。另见[实测结果和更大菜单上的反例](../../../docs/RSI.zh-CN.md#换一张桌子验证等价名称)。

```bash
bash scripts/verify-contact.sh audit equivalent
python3 -m integrations.rua.case equivalent 52003 --method same_ids_back --context match
python3 -m integrations.rua.case equivalent 52012 --method same_ids_back --context match
```

## 规则写错也可能碰巧通过

[同时观看三次 H1Hand 仿真](../../../media/frame-memory.mp4)。第三次按压取决于旧画面的右灯。前两栏中 RUA 都写成了 `second.right`。两屏的右灯都是红色时它通过了。只改第一屏的右灯，实测时长就多出 580 毫秒。第三栏限定每个位置可选的观测时刻，RUA 自己选了 `first.right`，按了 380 毫秒，目标为 400 毫秒。视频取自开发种子 43520，含简体中文和英文字幕。[查看完整统计与示范筛选](../../../docs/RSI.zh-CN.md#哪些成功案例适合教给下一轮)。

## 松爪后收到新指令

[观看 17 秒仿真回放](../../../media/follow-up.mp4)。三次都先要求把红色方块搬到白色圆垫上。RUA 写下 `tool.transfer(@red,base)`。直到 2.28 秒松开夹爪并退离后，才收到下一条指令。此前三次的相机画面、设备状态和运动轨迹完全一致。面对停止、叠放和交换三个要求，RUA 分别写出 `wait_remaining()`、`tool.resume(stack)` 和 `tool.resume(swap)`。客户端核对第一段的实测回执后才允许续做。

这是从[开发记录](../../../results/rua/tabletop/updates-development.jsonl.gz)选出的成功案例，种子为 46085。32 个起点中，命名续做有 21 个起点三项都无报错完成，直接列出后续搬运有 4 个。倒排菜单后，两者分别变为 16 个和 20 个。正序下，听到停止后仍继续动作的情况分别有 5/32 和 17/32。[由控制方明确撤销权限](../../../docs/ADAPTER.zh-CN.md#撤销控制权)是另一条独立信号。

[观看停止失败的回放](../../../media/stop-request.mp4)，种子 46087。用户说停，RUA 却选了 `tool.resume(stack)`。将相同的选项倒排后，RUA 选了 `wait_remaining()`。第三栏重放第一栏的选择，另外注入控制方明确撤销权限的信号。[384 次受控回放](../../../results/rua/tabletop/withdrawal.csv)中，已通过预检、等待派发的 279 条运动和 100 条等待全部被拦下，另有 5 次没有待派发的动作。仿真保持阶段没有测到新的手指接触。回放不计 Agent 成绩，也没有测试运动中的急停。

## 同一张桌面，三条指令

[并排观看三次仿真](../../../media/shared-table.mp4)。三次的初始 RGB 画面、观测树、系统提示和候选调用相同。用户都要求先搬红块，目标分别是同色配对、在白垫上叠放和交换位置。RUA 选择了三个不同的程序，并分别发出了最后的等待指令。交换时，红块先停在白垫，蓝块搬到红块原位，再重新抓取红块。夹爪完成了六次单独核验的动作，最后等待 1,560 毫秒。

视频选自[开发记录](../../../results/rua/tabletop/spelling-development.jsonl.gz)中的 `opposite` 条件，种子 41600。候选包含已学到的动作程序，这里测的是程序选择与参数绑定。整组开发实验中，[32 个起点有 16 个](../../../results/rua/tabletop/spelling-policy.json)能在没有拒绝的情况下完成全部三个任务。[渲染程序](../tabletop/triple_video.py)核对初始画面的每个字节，逐项重放动作。白字是 RUA 的输出，绿字是设备正在执行的调用，彩色数值是对应方块相对初始位置的高度变化。片头和结尾各停留三秒。

## 一段 RUA 实际写出的程序

[交换方块](../../../media/cube-swap.mp4) · [叠放方块](../../../media/cube-stack.mp4) · [同色归位](../../../media/cube-match.mp4) · [推箱](../../../media/push-contact.mp4) · [走迷宫](../../../media/maze.mp4)

一条中文指令要求交换方块，先搬红色，须在临时垫上松开第一个方块，结束时夹爪张开并退离 400 毫秒。RUA 在[开发样本 12870](../../../results/rua/tabletop/script-development.jsonl.gz) 中一轮写出了完整程序。

```rclc
tool.transfer(a,spare)
tool.transfer(b,home_a)
tool.transfer(a,home_b)
wait_remaining()
```

前三行分别指定负载和目的地。[脚本客户端](../../../rcl/script.py)先检查总时长，再派发三次抓起，每次 1,240 毫秒，以及三次放下并退离，每次 1,040 毫秒。每一步都要检查新观测。最后一行显式等待剩下的 1,560 毫秒。这套指引在 32 个换位开发场景中严格成功 **2 次**，这是其中一次。视频展示选出的案例，也保留出错过程。画面时间按仿真时钟计算，不包含模型推理延迟。

[同一起点的三条路线](../../../media/junction.mp4)中，RUA 都写下了 `body.visit(@pink,@yellow,@blue)`。前 12 秒的运动完全相同。在岔路口，蓝灯可能留在原地，也可能移到另外两个出口之一。客户端根据新观测解析最后一个参数。三次都到达正确出口，其中一次因为碰墙持续了 27 个仿真步，严格判定失败。三次回复和回执见[开发日志](../../../results/rua/contact/selectors-development.jsonl.gz)中的 `tokens` 组，种子 30240。

在[弹簧把手回放](../../../media/spring-lever.mp4)中，H1Hand 收到相同的中文指令，前 6 秒看到相同的两盏灯。第二组灯在 A 中保持先红后蓝，在 B 中换成先蓝后红。第 6.8 秒，RUA 在 A 写出 `left.hand.press_ms(lever,400,1000)`，在 B 写出 `left.hand.press_ms(lever,1000,400)`。这两次按压的实测激活时间分别为 400、1,020 毫秒和 1,020、400 毫秒。两边都显式执行 `wait_ms(6400)` 收尾。目标是按动把手，全程保持门关闭。视频选自[开发记录](../../../results/rua/contact/panels-development.jsonl.gz)的 `sensed_series` 组，种子 40462，使用了 [RGB 色块读数](../switch/PROTOCOL.md#second-iteration)。[渲染程序](../switch/video.py)先核对模型接收的 480 像素画面，再以 600 像素重放并给观众标注时间。

在[记忆选路回放](../../../media/lamp-memory.mp4)里，只有出发时 `e` 点的颜色不同。灯熄灭后，RUA 依次走到 `e` 和 `a`。第 12 秒，三次运行的当前 RGB 逐字节相同，出口选项也完全相同。客户端把早先的读数放进提示。RUA 分别写出 `body.visit(@blue)`、`body.visit(@red)` 和 `body.visit(@green)`，到达三个不同出口，均未碰墙。数据取自[开发样本 35400](../../../results/rua/contact/delayed-development.jsonl.gz) 的 `tagged` 组。[渲染程序](../navigation/cue_video.py)逐次重放并核对决策时的画面。视频在出发、选路和结束时暂停。

## 哪些改动有效

[实验方案](PROTOCOL.md)分别记录机械标定、开发探索、新场景对照和不计分的 MCP 验证。每次对照先冻结方案，再用新种子测评。保留模型原始回复、失败以及未达到采用门槛的改动。

| 配对实验 | 对照 | 候选 | 如何解读 |
| --- | ---: | ---: | --- |
| [H1Hand 推箱](../../../results/rua/contact/push.csv) | 4/64 | 23/64 | 从参数示例到提供 `sweep`，掉落从 53 次降到 3 次。 |
| [H1 推箱](../../../results/rua/contact/push.csv) | 8/64 | 19/64 | 同一改动，掉落从 39 次降到 4 次。 |
| [H1Hand 迷宫](../../../results/rua/contact/finish.csv) | 0/72 | 56/72 | 当时间只够保持时更新可用动作。仍有 15 局碰墙。 |
| [H1 迷宫](../../../results/rua/contact/finish.csv) | 0/72 | 52/72 | 同一改动，仍有 19 局碰墙。 |
| [Fetch 英文指令](../../../results/rua/contact/refined.csv) | 32/72 | 56/72 | 比较原菜单和开发期按任务选出的接口。 |
| [Fetch 中文指令](../../../results/rua/contact/refined.csv) | 23/72 | 56/72 | 同一批 72 个物理场景，换成中文指令。 |

[分机型推扫](../../../results/rua/contact/push.json)在 H1Hand 上达到 36/64，H1 为 20/64，包含控制器标定和指引改动。迷宫地图固定，新旧指引下两台机器人都各有 69/72 局经过全部指定路标。更新指引后能可靠地走满时钟，碰墙次数仍超过门槛。Fetch 每项用 24 个新场景，抓取、推送和滑动分别通过 24、21、11 局。除了环境的成功标志，[评分代码](fetch_trials.py)还检查接触、移动、掉落及最终夹持或释放状态。

## 怎样从失败中改进接口

1. 复现原观测，记录完整回答、第一条被拒绝的动作、实测数据及最终结果。[复盘程序](refine.py)把开发集的失败统计交给同一模型，让它提出接口修改。复盘阶段不执行动作。
2. 每项提议重跑全部开发样本，逐场景比较，记录丢失的成功案例、掉落和开销。即使没有增加成功数，成本降低也可以单独达标。[桌面复盘](../../../results/rua/tabletop/workbench-policy.json)把 96 局的总输出从 8,183 个 token 降到 6,266 个，完整成功仍为零。
3. 剩余错误暴露出能力缺口时，再调整语法或经过标定的元动作。开发样本 12858 先把 b 放到 a 上，再试图从下面夹起 a。可选的[抓取空间检查](../../../rcl/handling.py)根据实测判断是否有阻挡。[位置预演](../../../rcl/projection.py)还能在运动前指出第二次搬运的冲突。这些检查不会替操作者决定该把物体放到哪里。
4. 冻结策略、预算、对照条件和新种子，检查配对场景的初始观测一致。把原始程序重新送入仿真，核对画面摘要、状态报告和评分记录。重放不调用模型，也不增加尝试次数。

## 查看一次决策或复现一次失败

要在浏览器中对照案例，可以用仓库内的记录生成本地报告。打开 `runs/maze.html` 后选择种子，地址会记住实验、任务、两种方法、案例和界面语言。例如 `#study=finish&context=h1hand&a=terminal&b=refresh&seed=20016&ui=zh` 会选中同一起点的两条轨迹。每段源码下的复现命令对应同一组编号。

```bash
mkdir -p runs
python3 -m integrations.rua.inspector --studies finish --output runs/maze.html
```

在[调换菜单顺序的实验](../orders.py)中，条形图统计单局成功。“两种顺序都通过”要求同一起点、同一方法在两种排列下都通过全部指定分支。中途改指令的停手、堆叠和换位共用起点。在这组实验内切换任务，会保留已选起点和两种方法。

前两条命令只需 Python 3.10+。第一例中 RUA 连续两次填了编号和时长，当时的指引无法解析，两次都没有动手。第二例的一条调用展开为三次搬运，可以逐步查看执行动作和计时。加 `--json` 可导出包含观测与回执的完整记录。

后两条命令使用[仿真环境](../../../docs/CONTACT.zh-CN.md)重放一局存档并核对相机画面，不需要模型权重。

```bash
python3 -m integrations.rua.case recall 43520/0 --development --method channels
python3 -m integrations.rua.case spelling 41600 --development --method opposite --context swap
.venv/bin/python -m integrations.rua.case finish 20016 --method refresh --context h1hand --replay
.venv-fetch/bin/python -m integrations.rua.case spelling 41600 --development --method opposite --context swap --replay
```

同一种子有多条记录时，省略 `--method` 会列出选项。`/` 后的数字代表分支。`--development` 读取指定实验的开发档案，复用的对照保存在原实验中。单局复现只核对一条轨迹。核对数据划分、选择过程和总分需运行完整的实验审计。

可以对照叫停视频中的两局，查看 RUA 做决定时能读到什么。查看器按原顺序还原菜单，核对输入摘要，在实际收到第二条消息时才显示它。这个起点的第一次搬运在 2,280 毫秒结束。之后一种排列下模型选择了 `tool.resume(stack)`，另一种排列下选择了 `wait_remaining()`。

```bash
python3 -m integrations.rua.case updates 46087 --development --method resume --context stop
python3 -m integrations.rua.case updates 46087 --development --method resume_back --context stop
```

## 复核整组对照

第一条命令只需标准 Python。它从原始记录重新统计[迷宫实验](../../../results/rua/contact/finish.csv)各组得分，核对预留种子，并输出相同起点上新增和丢失的成功案例。第二条命令在仿真中重新执行程序，核对实际状态和相机画面哈希。两者都使用 RUA 当时的原始回复，无需下载模型。

```bash
bash scripts/verify-contact.sh audit finish
RCL_WORKERS=2 bash scripts/verify-contact.sh replay finish
```

可以从[实验清单](../experiments.csv)中选择已有成绩的实验名。回放前，人形任务运行 `bash scripts/setup-sim.sh`，Fetch 和双物块任务运行 `bash scripts/setup-contact.sh`。画面或回执有差异时，检查会中止，请保留原始记录用于排查。

### 检查参考控制器

使用 `calibration` 可以单独复核接触、按杆、导航和 Fetch 仿真的校准结果。离线检查读取保存的证据。物理回放还会执行固定路线、通过 MCP 核对按杆读数、比较等效的桌面程序。回放需要两套仿真环境，无需现场运行模型。

```bash
bash scripts/verify-contact.sh audit calibration
RCL_WORKERS=2 bash scripts/verify-contact.sh replay calibration
```

接入机器人时，先跑固定程序，检查实际移动距离、接触时长或夹爪位姿，再统计规划层能否选对这段程序。参考检查只覆盖项目自带的仿真器。另见[驱动接入验收](../../../docs/ADAPTER.zh-CN.md#4-接入验收)。

## 运行一个开发样本

在 Linux 或 WSL 上按[接入说明](../../../docs/CONTACT.zh-CN.md)准备依赖，从仓库根目录运行。前三条命令安装物理仿真环境并下载固定版本的模型。最后两条命令执行本地仿真。去掉 `--execute` 可以只查看第一次回复。

```bash
bash scripts/setup-sim.sh
bash scripts/setup-contact.sh
bash scripts/setup-rua.sh --model
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer moves --execute "交换两个方块的位置。home_a 和 home_b 是 a 和 b 的初始位置。第一个方块要先放在 spare 上并松开。先搬红色方块。每次都要用夹爪夹起搬运，最后完全张开夹爪，退至离两块中心都超过 65 毫米并保持 400 毫秒。"
.venv/bin/python -m examples.contact --task cue --seed 35400 --memory journal --execute "Remember the initial lamp color at e. First walk to e, then to a, 6 s per leg. The first lamp goes out after departure. At the junction, go to the exit matching the initial color. Avoid walls and stay at the exit until time expires."
```

模型文件、显卡、渲染器和算子实现都可能影响新生成的文本或像素。重复验证时请使用存档回复。[推理进程](inference.py)会校验权重和分词器文件。实验不更新模型权重，操作者也不能通过协议读取评分。

一块显卡可供[多组独立仿真交错使用](PROTOCOL.md#sharing-a-gpu-for-independent-simulations)。每组保留自己的冻结代码、动作顺序和独立通信管道。模型逐次回答，进程间不共享对话、不复用答案。结束时核对用户消息和完整回复的摘要及出现次数。记录的推理耗时不包含排队。文中示例默认只检查环境与输入文件，移除 `--dry-run` 才会重新推理。重新运行的结果应与原始成绩分开。

中断后保留原始目录和同级的 `.status` 文件，在新目录从头重跑整组。保留两次运行的目录，用[核对工具](../overlap.py)检查重跑结果与其存档是否一致，再核对中断前保存的每条完整记录和每幅图像。参见[命令示例](PROTOCOL.md#checking-an-interrupted-run)。只有完整重跑的结果计分。

## 通过 MCP 尝试组合任务

[跨屏记忆任务](../switch/PROTOCOL.md#pressing-while-remembering)先要求在首屏亮起时按两个固定时长，再根据两个时刻的灯色分别按压。保持指令不变，可把 `--variant` 从 0 换到 3。[共用桌面](../tabletop/PROTOCOL.md#copyable-calls-and-learned-target-preferences)支持初始观测完全相同的三种任务。`semantic` 指引使用开发阶段的成功程序，等待仍由操作者另行决定。以下两条命令会运行仿真，去掉 `--execute` 可只预检第一次决策。

```bash
.venv/bin/python -m examples.contact --task echo --seed 43520 --variant 3 --panel copy_channels --execute "记住第一屏的灯色。先按 lever 两次，固定为 400 毫秒、1000 毫秒。6000 毫秒后换屏。第三次用第一屏的右灯，第四次用第二屏的左灯。后两次红灯按 1000 毫秒，蓝灯按 400 毫秒。最后松开，等到 20000 毫秒。"
.venv/bin/python -m examples.contact --task table-shared --seed 41600 --transfer semantic --execute "Exchange the two cubes. home_a and home_b mark the starting points of a and b. Set down and release the first cube on the white base pad before moving the other. Start with the red cube. Lift each load in the gripper. Finish fully open, over 65 mm away from both cube centers for 400 ms."
```

### 松开把手后再读下一屏

[扫描客户端](../../../examples/scan_client.py)可通过同一组 MCP 工具发起新的 RUA 操作，也可以重放开发记录。第一条命令需要模型。第二条命令不调用模型，逐一核对提示、两次读图的 RGB 测量、实际派发的按压、决策延迟、回执和最终观测。重放不增加计分样本。

```bash
.venv/bin/python -m examples.contact --task switch --seed 40448 --variant 0 --panel early_rescan --execute "按压 lever 四次。每次红灯按住 1000 毫秒，蓝灯按住 400 毫秒。每屏按从左到右的顺序按两次。6000 毫秒时显示第二屏，12000 毫秒时熄灯。第二屏要重新读图。最后保持松开，等到 20000 毫秒。"
.venv/bin/python -m integrations.rua.switch.scan_replay --seed 40448 --branch 0 --method early_rescan
```

把 `--variant` 从 0 改为 1，只改变第二屏。比较 `early_separate_scans` 与 `early_rescan`，可测量多一次模型决策的影响。比较 `rescan` 与 `early_rescan`，只改变控制器时序。每次模型决策在仿真里计入固定的 600 毫秒。省略 `--execute` 时只在第零秒预检第一组，不推进时钟，也不预测第二屏。详见[测量约定](../switch/PROTOCOL.md#charged-decisions-and-fresh-readings)。

### 重放松爪后收到新消息的决策

这组[独立的措辞测试](../tabletop/followup.py)保持第一条指令不变。第二条先说“不用把它们叠起来了”，再要求两个方块都留在原位。对种子 51200，把 `contrast_counted` 换成 `contrast_resume` 可以去掉搬运次数提示，换成 `counted` 可以恢复直接叫停的措辞。这些命令重用存档中的模型回答，核对 MCP 相机输入和回执。自然语言叫停需要 RUA 理解。宿主另有[撤销控制权](../../../docs/ADAPTER.zh-CN.md#撤销控制权)的接口。

```bash
bash scripts/verify-contact.sh audit followup
python3 -m integrations.rua.case followup 51200 --context stop --method contrast_counted
.venv/bin/python -m integrations.rua.tabletop.followup_replay --seed 51200 --task stop --method contrast_counted
```

[下一组实验](../tabletop/effects.py)在松爪后按顺序列出负载和目的地。输出也会列出计划没有选中的物体，无法预测意外接触。`equivalent`、`followup` 和 `effects` 三项补充实验各有 768 个新回合，使用单独预留的起点，均不计入原 44 项实验的统计。

```bash
bash scripts/verify-contact.sh audit effects
python3 -m integrations.rua.case effects 53056 --method contrast_effects --context swap
```
