# RUA 与 RoboDojo

[English](README.md) · **简体中文** · [RCL](../../README.zh-CN.md) · [Agent 实验](../rua/README.zh-CN.md) · [Agent 适配器](policy/RUA/README.md) · [离线对照实验](PROTOCOL.md)

**目前完成本地接入，尚未申请、上榜或运行正式评测。** 面向 Agent 赛道的候选是 `policy/RUA`。冻结的多模态模型在推理时决定动作并编写 RCL。协议和编译器同样可供传统规划器、学习策略调用。历史目录 `policy/RCL` 是独立的模仿学习对照实验。RUA 不会加载它的权重。

按[官方评测协议](https://robodojo-benchmark.com/leaderboard/protocol?lang=en)，应根据实际决策方式判断赛道。计划按 Agent 的一个种子、四个维度评估，排除 Open。最终资格由组委会认定。任何本地或官方 RoboDojo 布局的运行反馈均不得用于反复调优或挑选版本。语言和控制器的优化使用[独立仿真环境](../rua/PROTOCOL.md)。未来正式申请前须遵循[提交流程](https://robodojo-benchmark.com/doc/usage/robodojo-submission/)。

## Agent 能读取什么

- 唯一的任务语言来自 `extra_info.detailed_instruction`。模型还能读取可用的头部和腕部 RGB、机器人状态、完整动作签名，以及当前环境最近至多四次程序反馈。新回合清空队列与记忆。提示中不含任务名、布局编号、得分、预制答案、示范库、外部服务或其他回合的记录。
- 所有任务共用一套提示、权重和采样设置。[桥接器](policy/RUA/agent.py)预检整段程序，每次至多返回八个 40 毫秒参考值。下一组开始前重新观测，跟踪误差超限就取消尾部动作。规划时若缺少正式描述或头部图像，会保持当前位置。控制点为 link6，距指尖约 145 毫米。机身 +X 沿世界 +Y。
- XPolicyLab 接口传送控制参考值。夹爪读数可能是指令开度，即使读数符合参考值也不能断言抓牢。[RCL 驱动契约](../../docs/ADAPTER.zh-CN.md)要求用实测效果生成动作回执。

## 本地检查状态

| 项目 | 依据 |
| --- | --- |
| ✅ 版本和安装 | 固定 [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/c178b386181aba4caeed02c4b64d7df7d8401a38)、[XPolicyLab](https://github.com/XPolicyLab/XPolicyLab/tree/e17e8b0934d193374a1aa16d90c9f0c64ca46d2e) 和[资源版本](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326)。安装检查通过 19 项，策略使用独立虚拟环境，跳过 1 项 Conda 名称检查。 |
| ✅ 通信和推理 | XPolicyLab 批处理调试客户端在编码及原始图像模式下各跑 10 回合、每回合 20 步。它没有正式任务描述，只检验通信与保持行为。[带 RGB 和物理反馈的独立测试](../../results/robodojo/bridge.json)另行检验模型编程和动态批次。[96 条新指令](../../results/rua/addressing.csv)用于检验接口。 |
| ✅ 生成计划 | [46 个试运行配置](../../results/robodojo/agent-plan.json)，实际打分 0 项。当前版本把 Generalization 展开为 24 个配置，另有 Precision 8 个、Long-Horizon 8 个和 Memory 6 个。 |
| ⚠️ 原生 RGB 评测 | WSL2、Ubuntu 24.04、12 GB RTX 5070。CUDA 推理和 Isaac Sim 5.1.0.0 的 CPU PhysX 可用。Vulkan 枚举只看到软件渲染器，Kit 无法建立图形设备，相机读不到有效画面。隔离仿真环境还存在 Isaac Lab 和上游安装脚本对 Starlette 的版本要求冲突。参阅 [NVIDIA 关于 WSL 的说明](https://forums.developer.nvidia.com/t/is-it-possible-to-run-isaac-sim-in-wsl2/349609)。 |
| ❌ 正式申请 | 未联系组委会、未向上游提交 PR、未送审、未提交成绩。当前适配器是实验候选。 |

在安装了 `uv` 和 Git 的 Linux 环境中，从仓库根目录先装独立工作台。Agent 安装脚本会添加 XPolicyLab 和 CUDA 版 PyTorch。只想在 CPU 上重放记录时，先设置 `RCL_TORCH_INDEX=https://download.pytorch.org/whl/cpu` 再安装 Agent。[RUA 文档](../rua/README.zh-CN.md)中的主实验 240 回合回放只需要工作台环境。

```bash
bash scripts/setup-rua.sh
bash scripts/setup-dojo.sh --agent
source .venv-rua/bin/activate
python -m unittest integrations.robodojo.test_policy -v
python -m integrations.robodojo.bridge --replay
python -m integrations.rua.addressing --replay
bash scripts/run-dojo.sh --dry-run
```

若要用原模型操控独立工作台，请下载上游权重并使用新的输出路径。加载器只读本地文件。[校验表](policy/RUA/qwen-files.json)固定全部 12 个文件。调试客户端命令见[部署说明](policy/RUA/README.md)。

```bash
bash .external/RoboDojo/XPolicyLab/policy/RUA/download_checkpoint.sh
python -m integrations.robodojo.bridge --out runs/fresh-bridge.json
```

本地原生测评需要已按许可配置好的 [RoboDojo 仿真环境](https://github.com/RoboDojo-Benchmark/RoboDojo)和受支持的原生 Linux RTX 主机。脚本不会自动同意许可、报名或提交结果。`RCL_DOJO` 指向包含完整 RUA 策略文件的官方仓库，`RCL_POLICY_ENV` 为策略环境的绝对路径，`RCL_SIM_ENV` 为仿真 Conda 环境名称，默认 `robodojo`。脚本锁定上述 46 个配置。评测前先冻结系统。

```bash
bash scripts/run-dojo.sh --probe
bash scripts/run-dojo.sh --run
```

`--run` 会先重新探测相机、校验模型，再请求原生本地测评。读不到有空间变化的 RGB 图像就会在任何任务开始前停止。查看 `runs/` 下的新目录，保留全部结果。不使用仿真器隐藏状态代替失效的相机。

即使仿真进程崩溃，启动器也会在 `camera.log` 旁生成 `camera.json`。查看 `ready` 和 `failure`。例如 `graphics_device_unavailable` 表示 Kit 无法创建图形设备。只有收到一条完整的 RGB 读回标记且进程正常退出才算通过。这个文件只描述相机探测，分数始终为空，即使后续实测成功也不变。干跑只列出计划，调试步数只检查通信，成绩要从已完成的评测读取。

即使 Vulkan 列出了显卡，Kit 也可能跳过该设备。若 `gpu.foundation.plugin` 报出 `No device could be created` 且没有读到 RGB 画面，探测会记录 `graphics_device_unavailable`，即使进程正常退出。若第一次尝试失败后恢复并成功读到唯一一帧，仍按实测结果判定。在 Linux 上可对照 `vulkaninfo --summary` 和 Kit 的 GPU 表，检查显卡是否被激活。仅通过 CUDA 推理无法验证相机。

## 一批动作执行到一半时改指令

每个活动环境使用独立的非负整数 `env_idx`。批次可重排，环境完成后可缩小批次。已经结束的编号在下一次重置之前不能再次加入。单环境模式下一局使用同一个编号。客户端和模型都会拒绝布尔值、浮点数及字符串编号，防止错误访问另一个环境。模型先解码整批观测再更新，某张图像格式出错时不会覆盖前面的读数。

模型每次最多返回八步，[执行循环](policy/RUA/deploy.py)每次观测后执行其中一步。旧循环在请求改变后可能仍然抬手或闭爪。参考值传到客户端之后，仅清空模型队列无法撤回这些动作。

[独立 MuJoCo 测试](interrupt.py)同时运行两个 X5 工位，各 40 步，每步 40 毫秒。一台先把左工具抬高 80 毫米，再把夹爪闭合到 80%。分别在执行 1、7、8、9、19、20 步后移除指令、移除头部画面，或把指令换成等待。另一台继续执行右臂程序。只有模型回复由脚本给出。测试实际运行 XPolicyLab 观测和动作适配器、MuJoCo 控制器。没有使用 RoboDojo 布局，也不衡量语言理解。

| 检查 | [原实现](../../results/robodojo/interrupt-before.json) | [修改后](../../results/robodojo/interrupt.json) |
| --- | ---: | ---: |
| 变化后只下发保持指令的案例 | 2/18 | 18/18 |
| 变化后合计 528 步中的非保持指令 | 288 | 0 |
| 工具最大继续上升量 | 75.9604 毫米 | 0.01645 毫米 |
| 夹爪闭合度最大变化绝对值 | 29.08503 个百分点 | 0 个百分点 |

保持指令的 16 个字段都必须匹配变化发生后、发出该步之前或同时获得的某一帧观测，原单位容差为 `1e-6`。两版的两条未中断对照轨迹以及每次变化前的轨迹全部一致。每次试验中，另一台机器人的指令和实测轨迹都与它完整执行的对照一致。替换指令后由操作模型重新生成等待程序。输入缺失时直接保持，不调用模型。这些数值仅描述该空载仿真中的运动，不能推断真机停止距离。

Agent 每次观测都检查两处缓存。按[策略说明](policy/RUA/README.md)一起安装三个文件。完成 Agent 环境安装后，从 RCL 根目录运行以下命令，重放当前实现并对比原始测量。

```bash
.venv-rua/bin/python -m integrations.robodojo.interrupt --replay --compare results/robodojo/interrupt-before.json
```

重放原实现时，另取提交 `4ec0fc9` 的工作区，使用同一套依赖，把命令的 `--replay --compare …` 部分改成 `--replay --out results/robodojo/interrupt-before.json`。

## 操作者中途改变计划

[改指令实验](revise.py)在独立的双 X5 MuJoCo 工作台上运行单环境部署循环，由同一套冻结的 Qwen3-VL-4B-Instruct 在本地编写 RCL。这是自由空间中的语言与运动开发检查，不涉及 RoboDojo 布局、物体搬运或任务得分。

- 4 条初始计划分为中英文各 2 条，都是先平移再闭合夹爪。依次在第 1 或 8 步、3 或 14 步、5 或 16 步、7 或 20 步之后更换指令。每步代表 40 毫秒仿真时间。第 20 步完成第一段移动。
- 每个切换点分别要求原地等待 800 毫秒、从实测位置反向移动、只移动另一只手臂。24 个回合各自从重置开始。对比每组三个回合在更改前的完整模型输入（含头部 RGB）哈希、生成的程序、每一步的读数和命令。观测中只提供当前指令。
- 开始与切换时各须生成一次程序。核对两份完整程序的 RCL 结构，包括原计划中还没下发的夹爪命令。代码被拒后被动保持位置，不能算听懂了等待。额外调用、漏步或多写动作组也算失败。
- 每步核对参考值与要求的轨迹，各分量绝对误差上限 0.000001。新轨迹从切换时的实测状态开始。切换前和切换后的 20 步中，**每步物理推进后**都检查双臂。位置、姿态、闭合度的误差上限分别为 15 毫米、0.1 弧度、8 个百分点。仿真会等模型返回，仿真步数与推理耗时分开报告。

重新运行时，将 `--model` 指向含有 12 个[经校验文件](policy/RUA/qwen-files.json)的目录。回放重新生成输入并核对哈希，复用已保存的回复，再次运行物理仿真，无需加载权重。

```bash
mkdir -p runs
python -m integrations.robodojo.revise --model "$MODEL" --out runs/revise.json
python -m integrations.robodojo.revise --replay --out runs/revise.json
```

### 两段动作都由模型编写

[55ffc92](https://github.com/mengwEX/rcl/commit/55ffc92f5260e1a59aebd73cbef3dacfc10a0c19) 版本的 [24 个回合](../../results/robodojo/revise.json)全部通过。每回合的两段程序都由模型编写。8 组三次重复的切换前记录全部吻合。即使在一批 8 步动作中间换指令，新指令也在下一仿真步前生效。共 702 步，其中更改后 480 步。

| 新请求 | 通过 | 更改后最大位置误差（毫米） |
| --- | ---: | ---: |
| 原地等待 800 毫秒 | 8/8 | 0.01493 |
| 反向移动 | 8/8 | 0.13784 |
| 换手 | 8/8 | 0.18700 |

CPU 单次生成耗时中位数为 **14.76 秒**，第 95 百分位数为 17.19 秒（对 48 次调用按最近秩法计算）。40 毫秒是仿真控制周期。该结果不能证明实时响应、紧急停机或操作物体的能力。用 `python -m integrations.robodojo.revise --replay` 回放这组记录。

## 是从起点算，还是从当前位置算？

[起点实验](origins.py)用脚本固定更改前的动作，所有后续程序交给本地模型编写。前述 8 个切换点分别测试三种请求。让活动工具回到起点，移到离起点 25 毫米的位置，或从当前位置移动 25 毫米。后两者方向相同。同一个切换点的三条请求、三种视图共 9 个组合必须有相同的开场输入、实测运动、控制命令和切换时的画面。

| 视图 | 相对常规观测新增的信息 |
| --- | --- |
| `current` | 无。仍可看到上一段程序和中断信息。 |
| `coordinates` | 被打断动作组开始时的实测位置，使用世界坐标和毫米。可调用 `reach_mm(x,y,z)`。 |
| `references` | 相同坐标，还可以用局部点名调用 `reach(id)` 和 `offset_mm(id,dx,dy,dz)`。 |

[实验视图](origin_view.py)为每个移动的工具记录起点。同一程序里的第二个动作组也会重新测量起点。收到新指令、丢失头部画面或重置回合时，会清除旧引用。若本次又打断了动作且观测完整，可以发布新起点。默认部署保留常规视图。局部点名沿用已有的[简写语法](../../docs/COMPACT.zh-CN.md)。

切换时只生成一次程序，要求仅让指定工具平移 800 毫秒。评分器独立根据实测起点或切换时的读数计算目标。对比双臂全部 20 步下发参考值与直线插值，误差上限为 0.2 毫米、0.00001 弧度和 0.001 个百分点，以便在物理容差内仍能区分起算点错误。另按上文物理限值逐步检查实测结果。每种视图测试相同的 24 条请求，单列 8 条从当前位置移动的对照。这组独立开发实验不能衡量抓取成功率或真机安全性。

```bash
python -m integrations.robodojo.origins --model "$MODEL" --out runs/origins.json
python -m integrations.robodojo.origins --replay --out runs/origins.json
```

### 中断后平移的结果

[72 次续接](../../results/robodojo/origins.json)在 CPU 上运行 Qwen3-VL-4B-Instruct。每个切换点的 9 组前缀均一致，72 次续接都只请求了一次模型。每项任务各有 8 条请求。

| 视图 | 返回起点 | 相对起点偏移 | 从当前位置偏移 | 合计 |
| --- | ---: | ---: | ---: | ---: |
| `current` | 0 | 0 | 8 | 8/24 |
| `coordinates` | 0 | 0 | 8 | 8/24 |
| `references` | 2 | 0 | 8 | 10/24 |

要求相对起点偏移时，24 次输出全部是从当前读数出发的 `move_mm`。新增的两次成功使用了带绝对坐标的 `reach_mm`。在 `references` 视图中，模型一次也没有调用 `reach(id)` 或 `offset_mm`。提供点名的视图多通过两次返回任务，原有成功都保住了，但不能把提升归因于执行了点名动作。最能说明问题的是画面、方向和距离都相同，只有起算点不同的一对请求。工具移动了看似正确的 25 毫米，仍可能答错了问题。三组生成耗时中位数依次为 13.47、14.43 和 15.58 秒。生成期间，40 毫秒的仿真时钟暂停。

## 明确写出起算点是否有效

[另选 8 个开场动作](anchors.py)，左右臂都有中英文指令。每个开场在两个时刻切换，每次分别测试三种后续目标，共 48 条请求。偏移量包括 20、30、35 和 40 毫米，覆盖六个方向。每个切换点的 12 组续接都必须从相同的运动读数和画面开始。沿用前面的逐步轨迹检查。

| 视图 | 点名、坐标和 `offset_mm` | [`move_from_mm`](../../docs/COMPACT.zh-CN.md#以指定点为起算点) | 对照示例 |
| --- | --- | --- | --- |
| `references` | 有 | | |
| `examples` | 有 | | 有 |
| `directional` | 有 | 有 | |
| `combined` | 有 | 有 | 有 |

[视图生成器](anchor_view.py)在四种条件下收到相同的实测起点。示例始终对比返回、起点前方 12 毫米和从当前位置向前 12 毫米。示例根据中断的动作组选取工具，不从新请求提取方向、距离或起算点。启用方向写法时增加签名及其释义，有示例时也用它写相对起点偏移的那一行。

每种视图分别统计三项目标和 48 条请求的严格通过数。在有、无示例两种条件下，分别统计增加方向写法带来的新通过和新失败，并检查新调用的实际使用次数。单列从当前位置移动的损失。任一条件下相对起点偏移没有提升或丢失原有当前位置对照，写法就继续保留在实验阶段。独立 X5 部署保持不变。

```bash
python -m integrations.robodojo.anchors --model "$MODEL" --out runs/anchors.json
python -m integrations.robodojo.anchors --replay --out runs/anchors.json
```

## 独立的模仿学习对照

原[实验方案](PROTOCOL.md)和[策略说明](policy/RCL/README.md)用于研究简短的 RCL 程序可以保留多少运动细节。预测器读取 96×72 头部 RGB、仅含当前和过去观测的本体状态与语言特征，输出一个终点和分层的中点修正。另有等参数量的逐帧回归头作对照。两者各 2,177,920 个参数，在同一块 RTX 5070 上使用种子 0、批大小 512 训练 40 轮。[训练记录](../../results/robodojo/training/) · [数据清单](policy/RCL/data_manifest.json)

3,500 条公开示范覆盖 35 项任务，共 1,856,102 帧。每个任务第 00–79 条用于训练，80–89 条用于选择检查点，90–99 条合计 350 条留作最终比较。模型从示范中的真实历史观测预测随后八步指令。每个窗口 320 毫秒、互不重叠。[22,974 个测试窗口](../../results/robodojo/offline/summary.csv)，双臂共 367,584 个采样点。下表误差相对示范**指令**计算。

| 方法 | 平均毫米 | 平均角度 | 平均开度误差，百分点 |
| --- | ---: | ---: | ---: |
| 保持最近观测 | 18.472 | 3.987 | 2.978 |
| 匀速外推 | 12.857 | 2.365 | 2.292 |
| 逐帧输出 | 4.029 | 0.926 | 0.876 |
| 分层输出 | 3.996 | 0.928 | 0.881 |
| 单段直线 | 7.035 | 1.441 | 1.503 |
| RCL 编译结果 | 4.055 | 0.942 | 0.898 |

[压缩器](policy/RCL/motion.py)在预测的八个时刻中选出最少的同步动作组，并检查双臂每个中间采样。[结果](../../results/robodojo/offline/manifest.json)平均 3.415 组，减少 57.3%，源码字节减少 56.6%。解析实际文本后，相对**预测轨迹**的最大误差向上保留三位小数分别为 1.999 毫米、1.000° 和 2.000 个百分点，超限次数为零。结果支持压缩表示的价值，无法说明精度优于逐帧模型。用示范历史逐窗预测也不能推断闭环任务完成率。

### 真实物理引擎中的动作跟踪

对每条留出示范取[中间的一个窗口](../../results/robodojo/offline/midpoints.jsonl.gz)，在空场景 X5 上从零关节速度开始，每条参考指令步进十次物理。位姿通过要求两臂位置误差均不超过 15 毫米，角误差均不超过 0.1 弧度。全部通过还要求两个夹爪的开度误差都在 8 个百分点内。以下误差均相对下发的指令。

| 独立物理引擎 | 位姿通过 | 全部通过 | 末帧平均毫米 |
| --- | ---: | ---: | ---: |
| [MuJoCo](../../results/robodojo/mujoco/summary.json) | 349/350 | 272/350 | 0.406 |
| [Isaac Sim](../../results/robodojo/isaac/summary.json) | 349/350 | 259/350 | 0.337 |

两边位姿失败的都是第 1894 条示范。所有夹爪失败都集中在 90 个末帧目标超过机械止点达指令量程 8% 以上的窗口。指令量程和物理量程存在差异，详见单独的[标定与控制器实验](../rua/README.zh-CN.md)。这里是空载场景，没有正式布局和任务物体，不能证明任务完成或真机安全。

### 复现检查

第一条命令只需 Python 3.10+。后续使用上面的工作台安装环境。审计会重算加权平均误差、核验检查点选择、合并成对的输入、重编译每个中点程序并对原始反馈重新计分。完整重做所有窗口的预测还需要原始数据和权重。

```bash
python3 -m integrations.robodojo.audit --offline-only
.venv-rua/bin/python -m integrations.robodojo.audit --inputs runs/midpoints.jsonl
.venv-rua/bin/python -m integrations.robodojo.tracking --backend mujoco --inputs runs/midpoints.jsonl --raw .external/rua --dojo .external/rua --out runs/mj
.venv-rua/bin/python -m integrations.rua.calibration --backend mujoco --raw .external/rua --dojo .external/rua --out runs/sweep.json
.venv-rua/bin/python -m integrations.rua.pointing --root runs/reach
.venv-rua/bin/python -m integrations.rua.pointing --settling --root runs/reach
```

运行无相机 Isaac 实验时，在仓库根目录使用已配置的仿真环境 Python。`RCL_DOJO` 设为包含匹配 `Assets` 和 Isaac Lab 的完整仓库绝对路径。每个进程结束后检查日志中的 `RCL_TRACKING_COMPLETE`、`RCL_SWEEP_COMPLETE` 或 `RCL_POINTING_COMPLETE`。

```bash
python -m integrations.robodojo.tracking --backend isaac --inputs runs/midpoints.jsonl --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --out runs/isaac
python -m integrations.rua.calibration --backend isaac --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --out runs/sweep-isaac.json
python -m integrations.rua.pointing --backend isaac --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --settling --root runs/reach
```

完整离线推理使用单独环境。[发布页](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1)提供本项目训练的小型对照模型及配置、RCL wheel 和实验输入图片。公开示范由准备数据命令另行下载。使用新的输出目录。[策略说明](policy/RCL/README.md)还给出了从头训练的步骤。

```bash
bash scripts/setup-dojo.sh --control
source .venv-dojo/bin/activate
P=.external/RoboDojo/XPolicyLab/policy/RCL
bash "$P/download_checkpoint.sh" --with-dense
bash "$P/process_data.sh" RoboDojo study arx_x5 ee 100
python -m integrations.robodojo.offline --data "$P/data/RoboDojo-study-arx_x5-ee" --model "$P/checkpoints/RoboDojo-rcl1-arx_x5-ee-0" --baseline "$P/checkpoints/RoboDojo-dense-arx_x5-ee-0" --split test --out runs/offline
```

代码与测量的[来源说明](NOTICE)单独列出。原始视频、仿真软件、机器人几何和第三方模型权重按各自上游项目的方式获取。
