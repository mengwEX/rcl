# RCL · Robot Control Language

**让大模型拿遥控器。** RCL 把人形机器人的身体部位、场景物体和可执行的动作交给 Agent。模型读一次能力树，写一批短脚本。本地控制器负责平衡和跟踪，执行完返回实测值，模型再决定是否纠偏。

RCL is an experimental action language for humanoid agents. Inspect a capability tree, check a bounded script and execute it over MCP or Python. Includes a MuJoCo adapter, 2,900 replayable HumanoidBench episodes and a ROS 2 recording. Simulation only.

[三种配置同步对照](media/transfer.mp4) · [操作录像](media/humanoid.mp4) · [测评数据](results/) · [实验设计](benchmarks/PROTOCOL.md) · [语言规范](SPEC.md) · [Apache-2.0](LICENSE)

[![手动通过 MCP 操作 H1Hand 推箱子，蓝点为左手控制点，绿色为目标](media/mcp-805.gif)](media/mcp-805.mp4)

**一次真实的协议交互**　上图是 [MCP 操作记录](results/manual/push-805.jsonl) 在 MuJoCo 中的回放。第 805 号种子，第一次推过了头，读回箱子位置后绕到另一侧推回。4 批脚本、4.88 秒仿真时间，箱子距目标从 13.06 cm 缩至 4.84 cm，得分 966.55，过关线 700。环境在首次入圈时结束，末条手部轨迹被中断。一次任务成功可以包含动作失败。

## 像用浏览器一样操作身体

| 浏览器 Agent | RCL |
| --- | --- |
| 读取无障碍树 | `observe()` 返回身体树、动作限制、传感器读数、场景和快照 |
| 定位元素 | `left.hand` 选左手，`left.hand.index` 选食指，`goal` 引用场景目标 |
| 点击、按键 | `move` 平移、`curl` 弯指、`stand` 稳定站立、`reach` 到点、`path` 经过多个途经点 |
| 批量操作 | 点号串行，`parallel` 并行，`wait` 让本地控制器继续运行 |
| 检查页面变化 | `check` 预检整批，`run` 回报目标、实测值、误差、动作状态与任务得分 |

下面这批动作可在 H1Hand 的 Stand 环境运行。先稳住身体，同时抬起双手，再弯曲左手食指。

```rcl
rcl("humanoid/0.2")
  .body.stand(2000ms)
  .parallel(
    left.hand.move(up, 10cm, body, 800ms),
    right.hand.move(up, 10cm, body, 800ms)
  )
  .left.hand.index.curl(70%, 500ms)
```

换到 Reach 环境，读取目标后可以直接写下面这句。适配器用上游单手策略控制全身，当前只暴露左手。手指、迈步等能力以每次实际返回的树为准。

```rcl
rcl("humanoid/0.2").left.hand.reach(goal, 10000ms)
```

## 在 WSL 或 Linux 上跑

在 x86_64、Python 3.12、CPU 环境验证。需要 Git，推荐安装 uv。脚本下载固定版本的 [HumanoidBench](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab) 和 CPU 依赖，首次运行请预留数 GB 空间。

```bash
git clone https://github.com/mengwEX/rcl.git
cd rcl
bash scripts/setup-sim.sh
source .venv/bin/activate
python -m rcl.sim tree --task stand
python -m rcl.sim run examples/sim/gesture.rcl --task stand
python -m rcl.sim run examples/sim/portable.rcl --task stand --robot g1
python -m benchmarks.replay --manual results/manual/push-805.jsonl
python -m examples.mcp_operator --task push --seed 805
```

最后一条启动交互式 MCP 客户端，每行输入一个完整程序，Ctrl+D 退出。想直接让 Agent 接管，可用 `python -m rcl.sim.mcp_server --task push --seed 805` 作为 stdio 服务。每个进程维护一个回合，工具为 `rcl_observe`、`rcl_check`、`rcl_run`。

只试语言可以跳过仿真安装。Python 3.10+ 在项目根目录运行 `python3 -m rcl tree` 与 `python3 -m rcl run examples/greet.rcl`。这两个命令使用 [0.1 MockRobot](docs/MOCK.md)，只验证协议。运行测试用 `python3 -m unittest discover -v`。

## 同一段源码在不同机型上表现怎样

[完整脚本](examples/sim/portable.rcl) 先站稳，再依次向六个方向移动左手，最后同时抬起、放下双手。对三种配置提交完全相同的源码。每种配置共 100 个回合、1,000 次手部位移，种子 500–599。可以看 [三机并排回放](media/transfer.mp4)。

| 配置 | 底层控制 | 站立与 11 项动作全部通过 | 平均位移误差 | P95 |
| --- | --- | --- | --- | --- |
| H1 | 位置控制 | 100/100 | 0.765 mm | 1.851 mm |
| H1Hand | 位置控制 | 100/100 | 4.300 mm | 5.376 mm |
| G1 | 力矩控制 | 100/100 | 1.198 mm | 1.767 mm |

[四指脚本](examples/sim/fingers.rcl) 在 H1Hand 和 G1 各通过 100/100 回合。普通 H1 因缺少独立手指，在整批开始前返回 `NO_TARGET`。G1 目前仅支持 Stand。查看[手部位移](results/portable/summary.csv)和[手指闭合度](results/fingers/summary.csv)统计。

## 哪些改动有用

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

- [核心语法、调度与幂等](SPEC.md) 及 [人形部位约定](docs/HUMANOID.md) 定义 0.1 基础。0.2 在此基础上引入场景、世界坐标、路径和回合状态。
- [程序 Schema](schemas/program.schema.json) 与 [能力树 Schema](schemas/tree.schema.json) 描述两版格式。参数范围与资源冲突还要经过运行时预检。
- [适配器](rcl/sim/) 和 [一致性测试](tests/) 给出可执行的接口约定。新增动作请说明控制点、单位、坐标系、锁、完成条件与失败案例。

本仓库的 RCL 源码和规范采用 [Apache-2.0](LICENSE)。外部环境、模型、训练权重和机器人资产由安装脚本单独获取，遵循各自的许可。这里没有真机输出接口。
