# 在仿真中运行 RCL

[English](SIMULATION.md) · [项目首页](../README.zh-CN.md) · [实现适配器](ADAPTER.zh-CN.md) · [评测结果](EVALUATION.zh-CN.md)

后端通过[原版 HumanoidBench](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab) 调用 [MuJoCo](https://mujoco.readthedocs.io/en/stable/overview.html)，用 Gymnasium 的 `reset` 和 `step` 驱动仿真。每个控制周期含 10 个 2 毫秒的物理步。收到等待指令时，50 Hz 的控制器继续工作。两次请求之间仿真时钟暂停，统计的仿真时间不包括 RUA 推理和通信。

## 安装

以下流程在 WSL 的 Linux x86_64、CPython 3.12 和 CPU 推理环境中验证过。建议安装 Git、Bash 和 uv。没有 uv 时请准备好 Python 3.12、venv 和 pip。从仓库根目录运行。

```bash
bash scripts/setup-sim.sh
source .venv/bin/activate
python -m unittest discover -v
```

脚本将依赖装进 `.venv`，并把指定提交的上游源码取到 `.external/humanoid-bench`。已有同版本源码时，可以在安装前把环境变量 `RCL_HB_PATH` 设为其绝对路径，运行时也要保留。上述本地目录均不随仓库分发。详见[仿真依赖](../requirements-sim.txt)和[首轮环境记录](../results/holdout/manifest.json)。核心语言和桌面机械臂示例只用 Python 标准库。缺少可选依赖时，相应测试会跳过。

## 交互操作

每次启动 CLI 都会新建会话。如需连续操作，使用 `serve`、MCP 服务或复用同一个 Python 对象。种子为 32 位无符号整数。适配器用同一枚种子分别初始化姿态和任务采样的随机数生成器。

```bash
python -m rcl.sim tree --task stand --robot g1 --json > g1-tree.json
python -m rcl.conformance g1-tree.json examples/sim/fingers.rcl
python -m rcl.sim check examples/sim/fingers.rcl --task stand --robot g1
python -m rcl.sim run examples/sim/balance.rcl --task stand --robot h1
python -m rcl.sim run examples/sim/gesture.rcl --task stand --robot h1hand
python -m rcl.sim run examples/sim/reach.rcl --task reach --seed 106 --compensate
python -m rcl.sim serve --task push --seed 805
```

在 `serve` 中每行发送一个 JSON 对象。先发 `{"method":"observe"}`，再发 `{"method":"check","snapshot":"…","source":"…"}`。把 `method` 改为 `run` 并添加唯一的 `request_id` 即可调度动作。`{"method":"scene"}` 只返回传感器数据。`snapshot` 必须原样取自本进程当前的观测。CLI 退出码 0、2、3、4 分别表示成功、拒绝、动作失败和中断。任务是否得分要另外查看回合结果。

```python
from rcl.sim import Humanoid

with Humanoid("reach", "h1hand", seed=106, compensate=True) as robot:
    for i in range(2):
        tree = robot.observe()
        source = 'rcl("humanoid/0.2").left.hand.reach(goal,10000ms)'
        assert robot.check(tree["snapshot"], source)["status"] == "valid"
        result = robot.run(f"batch-{i}", tree["snapshot"], source)
        print(result["status"], result["episode"]["passed"])
        if result["episode"]["passed"] is not None:
            break
```

独立的 [MCP 客户端](../examples/mcp_operator.py)把观察、检查和执行请求写入**新建的**日志文件。参见 [RUA 示例](../examples/rua.py)了解如何自动发现能力，或用[视觉操作器](VISION.zh-CN.md)把一句话和当前画面转为程序。[适配器指南](ADAPTER.zh-CN.md#3-供-rua-操作)里有客户端配置。

```bash
python -m examples.mcp_operator --task push --seed 805 --log runs/operator.jsonl
python -m benchmarks.replay --manual results/manual/push-805.jsonl
python -m benchmarks.replay h1hand/push/recover/102
python -m benchmarks.replay --from-dir results/paths h1hand/push/packed/309
python -m benchmarks.replay --from-dir results/portable g1/stand/portable/500
```

回放器重新初始化场景，按原顺序执行归档程序，逐项核对初始场景、状态、耗时、动作报告、误差和回合状态。快照标识会重新生成。其余数值要求精确相等。CPU 数学库、依赖版本或上游提交不同可能引起数值分歧。报告差异时请附运行环境和第一个不一致的字段。

### 手动推箱示例

选择种子 805。在 MCP 客户端中逐行提交以下四个批次，每批结束后观察更新的场景。这是[已记录的操作](../results/manual/push-805.jsonl)，坐标只适用于这个起点。

```text
rcl("humanoid/0.2").left.hand.reach(36cm,-20cm,1.11m,world,500ms)
rcl("humanoid/0.2").left.hand.path(world,via(65cm,-20cm,1.06m,1000ms),to(69cm,16cm,1.06m,1300ms))
rcl("humanoid/0.2").left.hand.path(world,via(55cm,8cm,1.12m,240ms),via(54cm,33cm,1.12m,240ms),to(74cm,49cm,1.12m,240ms))
rcl("humanoid/0.2").left.hand.path(world,via(98cm,39cm,1.12m,400ms),via(104cm,33cm,1.03m,600ms),to(72cm,14cm,1.03m,1160ms))
```

第一批让手到达起始位置。第二批把箱子推过了目标，手也没到达指定终点。第三批根据实测箱子位置绕到另一侧，手仍偏离终点。第四批轨迹还在执行时，箱子进入目标区域，任务随即结束。全程 244 个控制周期。这次操作没有检验箱子能否一直留在圈内。

## G1 等待时跟踪双手

一只手完成指令后，另一只手仍可能移动。G1 的平衡站立模式可启用 `--hold-hands`，Python 参数为 `hold_hands=True`。进入等待时，控制器记录双手的实测位置作为目标。连续等待沿用同一参考值，后续运动指令接管对应手臂，重置时清空参考值。每一拍照常进行物理仿真。其他模式和默认控制器保持不变。

```bash
printf '%s\n' 'body.stand(2000ms).right.hand.move_mm(down,24,800ms).wait_ms(800)' |
  .venv/bin/python -m rcl.sim run - --robot g1 --task stand --seed 65203 \
    --syntax compact/0.4 --hold-hands
.venv/bin/python -m unittest tests.test_wait
```

在种子 65203 最后 800 毫秒内，左手相对等待起点的最大位移从普通等待的 28.32 毫米降到位置反馈下的 2.91 毫米，右手由 3.06 降到 2.79 毫米。测试还会检查等待分段和后续运动。实际验收可用[漂移检查](ADAPTER.zh-CN.md#检查等待时有没有漂移)。

观看[18 秒仿真回放](../media/hand-wait.mp4)，比较[升降条件实验](VISION.zh-CN.md#目标条件缺失时仍保留原条件)的两个等待探针。全身视角展示普通等待，两处特写分别跟踪同一只手在普通等待和位置反馈下的变化。圆环标记等待起点。每次等待的曲线包含全部 40 个采样点，上方数字为截至当前的峰值。相机投影可能隐藏深度变化，曲线使用三维位移。两个探针独立于模型的决策。

```bash
MUJOCO_GL=egl .venv/bin/python -m integrations.rua.wait_video /tmp/g1-hand-wait.mp4
```

请选用新路径。用 `--zh-font PATH` 指定本地中文字体可生成中文标注。也可使用 `--preview` 并指定新目录，预览 8 帧画面。

### 同时检查手部朝向

在上面的 G1 站立练习中，可将 `--hold-hands` 换成 `--hold-hand-poses`（Python 参数 `hold_hand_poses=True`）。控制器在等待开始时记录双手测量点的位置和朝向，等待期间用阻尼最小二乘法调整每侧五个手臂关节。朝向是软目标，保留原来每次调整的关节限幅。下一个非等待动作组会清除朝向目标。

按[测试方案](../benchmarks/PROTOCOL.md)，用 4 个开发起点调参，再让三种控制器分别跑[另外 96 组](../results/motion/hand-wait)。每 20 毫秒采样，双手与各自起始位置的距离都要在 15 毫米内，旋转角度都要在 3° 内。还要保持双脚支撑、躯干直立和足够的头部高度，并成功完成下一步动作。此处单独测试仿真适配器，没有调用语言模型。

| 控制方式 | 800 毫秒 | 2,400 毫秒 | 合计 | 位置峰值，毫米，中位数 / 最大值 | 角度峰值，度，中位数 / 最大值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 普通等待 | 42/48 | 40/48 | 82/96 | 2.98 / 42.35 | 0.39 / 5.70 |
| 位置反馈 | 45/48 | 43/48 | 88/96 | 0.95 / 3.61 | 0.33 / 5.44 |
| 位置和朝向反馈 | 48/48 | 47/48 | 95/96 | 0.75 / 2.16 | 0.23 / 3.70 |

同时跟踪位置和朝向比普通等待多通过 13 组，比只跟踪位置多通过 7 组，两个对照中原来通过的都保住了。三种控制方式都保持支撑且完成了所有后续动作。起点 65523 先让右手用 1 秒向前移动 16 毫米，随后等待 2,400 毫秒。等待期间测得手部转角达到 3.70°，是唯一一次失败。位置和朝向反馈达到了这项练习的预设采用条件，普通等待仍为默认方式。

峰值较小也可能多走一段路。下表统计每 20 毫秒最大变化，以及累计路程超过首尾直线距离的部分和累计转角超过首尾最短转角的部分。每组每项取双手中较大值。

| 控制方式 | 单步最大变化，毫米 / 度 | 多走的距离，毫米，中位数 / 最大值 | 多转的角度，度，中位数 / 最大值 |
| --- | ---: | ---: | ---: |
| 普通等待 | 1.025 / 0.154 | 1.64 / 58.02 | 0.25 / 8.44 |
| 位置反馈 | 0.591 / 0.157 | 1.98 / 13.22 | 0.20 / 9.64 |
| 位置和朝向反馈 | 0.584 / 0.125 | 1.90 / 9.48 | 0.30 / 6.77 |

加入朝向反馈后，多转角度的中位数有所增加。`audit` 用原始记录计算各项指标，`replay` 还在 MuJoCo 中重新生成测量值。两条命令均可加 `--development` 检查调参用的 4 个起点。

```bash
python3 -m benchmarks.hand_wait audit
.venv/bin/python -m benchmarks.hand_wait replay
```

## 用 G1 迈步

可选的 [G1Steps 驱动](../rcl/sim/walking.py)在原版 G1 Stand 环境中测试落脚。沿用上面的仿真安装流程。默认站立驱动和上游奖励函数均保持原样。

```bash
python -m examples.walk
python -m benchmarks.walking audit
python -m benchmarks.walking replay
python -m benchmarks.walking run --out runs/steps.jsonl.gz
```

先站稳 1.2 秒，再刷新动作目录。左右脚均可在平地向前或向后迈 20–80 毫米，每步 5 秒。整段程序一起预检。当前标定允许双脚前后相差至多 110 毫米，横向间隔 200–290 毫米。[改令示例](../examples/walk.py)在第一步开始 2.4 秒、脚已离地时修改指令，控制器用剩余 2.6 秒完成该组，再取消下一步。规划指令更新不能用作急停。

[控制器](../rcl/sim/gait.py)先屈膝和换重，再抬脚、移动、落地并恢复双脚支撑。它通过关节力矩跟踪质心、骨盆和双脚，每 20 毫秒重算一次。只有 `env.step` 推进原版仿真。每个控制周期包含十个物理子步，积分完成后采样位置、接触和腿部关节限位。本任务只覆盖一个仿真型号的平地小步，未测试复杂地形、避障、跑步或真机。

[48 个新起点](../results/walking/g1.jsonl.gz)（63200–63247）每组运行 20 秒，走三步后保持 3.8 秒。前两步合批下发。三种次序分别交叉左右起步脚、前后方向和 20、40、60、80 毫米四种距离。**144 步全部通过[落脚验收](../SPEC.zh-CN.md#带落脚证据的迈步)**。最大落脚误差 1.86 毫米，支撑脚最大漂移 1.35 毫米，最小抬脚峰值 29.91 毫米。每步末段都在双脚支撑且误差达标的状态下保持了至少 2.08 秒。归一化控制量峰值不超过 0.551。腿部关节距限位最小仅余 0.00235 弧度，换型号需要重新标定。

`audit` 无需仿真器即可根据轨迹复算落脚回执。`replay` 还会从原始种子重跑程序，核对观测、接触、限位和测量值。这是脚本控制实验，不计入 RoboDojo 分数。

### 引用刚完成的一步

可选的[迈步引用](../rcl/step_reference.py)先核验一次已落地的迈步，再为后续指令提供脚和方向的名字。保留同一会话中的原始紧凑程序、请求编号、回执以及动作前后的观测。允许因指令更新而取消尚未启动的第二步。摆动中断、等待、完成了多步或缺少触地证据都不能建立引用。

```python
from rcl.step_reference import from_landing

last = from_landing(before, source, receipt, after, request_id=request_id)
menu = last.offer(after, authorized_calls)
choices = menu.describe()
# 如果刚才是左脚后退，@same 代表 left.foot，opposite_way 代表 forward。
next_source = menu.bind("@same.step_mm(opposite_way,50)", after)
```

这个例子要求菜单本来就允许这只脚前进 50 毫米。模型只能选择展示过的调用。等待保持原写法。调用者明确要求步长不变时，可传入 `same_distance=True`，只保留原指令步长和原有等待。此处以请求步长为准，实测位移单独记录。适配器仍须针对当前观测检查并执行解析出的紧凑命令。

方向使用当前机身坐标轴。反向迈步会产生新的运动和误差，需要独立核验落脚与触地，不能保证回到原世界坐标。

## 食指指腹平移

H1Hand Stand 启用 `--fingertips` 后，先 `body.stand(2000ms)`，再试 `left.hand.index.move_mm(up,10)`。适配器以 20 毫秒为周期控制掌指关节，跟踪手指末节碰撞网格的固定顶点。测量的是仿真指腹上的点。测试没有物体接触。

手系的前方沿张开的手指。局部 `up` 指向手背，`down` 指向掌心。初始时掌心朝上，所以局部 `up` 可能朝地面。要让食指远离同手中指，左手用 `right`，右手用 `left`。请读取各动作自己的 `directions`。适配器把手掌刚体的 +Z、+X、+Y 轴依次映射到前、左、上。

- 每次平移的标定范围是 4–12 毫米，用时 600–1,600 毫秒，默认 800 毫秒。实测误差上限为 1.5 毫米。平移一根手指需要整手锁。[示例](../examples/sim/index.rclc)先同时移动双手食指，各自反向，再分别向外张开。
- 预留两秒稳定时间。每组开始时复查站姿、双脚支撑、肌腱释放、掌指关节姿态和预计关节限位。食指已弯曲时可能返回 `UNREACHABLE`，可先张开再观察。前一组允许完成，后续组仍可能失败。
- 回执用动作开始时的手系验收。另测基准提供的 `left_hand` 或 `right_hand` 手部测点的漂移。还可以相减前后两次手指的局部 `position_m`，两次偏移各自相对当时的手掌姿态。手掌移动时两种位移可能不同。

```bash
python -m rcl.sim catalog --task stand --fingertips
python -m rcl.sim run --task stand --fingertips --syntax compact/0.4 examples/sim/index.rclc
python -m examples.mcp_operator --task stand --seed 0 --fingertips --syntax compact/0.4 --program examples/sim/index.rclc --log index.jsonl
python -m benchmarks.replay --manual index.jsonl
python -m benchmarks.index_pad replay
python -m benchmarks.index_pad replay --rotation
```

### 两轮配对控制实验

[脚本](../benchmarks/index_pad.py)仅用种子 0–3 开发。每个新种子开始两段序列，每段三次独立的双手并行请求，覆盖相反方向、反向复位和向外张开，距离为 4 或 12 毫米。每次请求都重新观察，包括上次失败的情况。两种控制方式从相同的实测姿态开始。两侧指腹都达标才算一组通过。这里在未修改的仿真环境中测试固定动作，语言理解和完整 Stand 任务另外评估。

| 实验 | 单指通过 | 双指同时通过 | 三组全过 | 手部漂移中位数 | 末端误差第 95 百分位 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [62800–62823](../results/fingers/index.json)，关闭手臂反馈 | 252/288 | 108/144 | 15/48 | 1.222 毫米 | 1.946 毫米 |
| 相同起点，维持手部测点 | 288/288 | 144/144 | 48/48 | 0.148 毫米 | 1.012 毫米 |
| [62824–62847](../results/fingers/rotation.json)，维持手部测点 | 288/288 | 144/144 | 48/48 | 0.154 毫米 | 1.042 毫米 |
| 相同起点，额外稳定手掌旋转 | 288/288 | 144/144 | 48/48 | 0.193 毫米 | 1.013 毫米 |

稳定手部测点后，新增 36 组通过，没有回退。按随手掌转动的坐标系复查，288 次动作中仍有 35 次误差超过 1.5 毫米。第二轮给手掌增加虚拟参考点，把 35% 的权重分给跟随手掌的目标。在新的起点上，两套坐标系都达标的次数从 257 增至 288，局部误差峰值从 2.280 降到 1.127 毫米，手部漂移中位数增加 0.039 毫米。`--fingertips` 用这套改进后的控制器。各轮每种方案的 6,240 个运动采样点均保持双脚着地。

同时启用 `--fingertips --finger-names` 后，两根食指都声明 `toward_palm` 对应 `down`，`toward_back` 对应 `up`。`away_from_middle` 在左手对应 `right`，右手对应 `left`。MCP 使用同样两个选项也能运行[这段程序](../examples/sim/finger-names.rclc)。

```bash
python -m rcl.sim run --task stand --robot h1hand --seed 63400 --fingertips --finger-names --syntax compact/0.4 examples/sim/finger-names.rclc
```

### 延迟后复现手指实测位移

运行 `.venv/bin/python -m examples.pad_copy`。[示例](../examples/pad_copy.py)核验一次单指平移，再逐条核验十次 80 毫秒等待，随后为另一根手指提供两个距离和一次等待。以下回答选用上次相对手指的方向和实测行程。

```python
from rcl.pad_reference import from_move

last = from_move(before, source, receipt, after, request_id="open")
# 如果中间有等待，每次都用 last.after_wait(...) 的返回值更新 last。
menu = last.offer(after, "right.hand.index", authorized_calls)
next_source = menu.bind("@other.move_by(same_way,measured)", after)
```

`after` 使用最后一次核实的等待结束时的观测，没有等待时用动作刚结束的观测。`@same` 和 `@other` 指向这两根手指。`requested` 复制原参数。`measured` 复制实际位移在原始动作轴上的投影，四舍六入五成双到 0.001 毫米。目标手指用自己的标定表解释 `same_way`。距离相等时两个名称可以指向同一条命令。`relative=False` 显示原方向名。只有调用者指定方向不变时才用 `same_direction=True` 去掉其他方向。

种子 63601 下，左手食指按要求远离中指 6 毫米，沿指令轴实测 6.182 毫米。右手食指收到 6.182 毫米，实测 6.269 毫米。两次局部轴分别为 `right` 和 `left`，都在设备容差内。这是无接触的脚本测试。客户端返回一条原有候选命令，执行前主机仍要核对当前观测和姿势。

### 更换双指指令

使用 `Humanoid("stand", "h1hand", fingertips=True, interrupt_pads=True)` 时，控制方可以在 20 毫秒一次的参考值之间中断等时长的双指平移。中断后的等待期间，控制器持续跟踪中断时测得的位置，直到新动作开始。默认策略会执行完当前组。见[适配器约定](ADAPTER.zh-CN.md#每次下发参考值前检查指令)和[实验方案](../benchmarks/PROTOCOL.md#superseding-an-h1hand-index-movement)。

我们在 800 毫秒双指移动的六个时刻分别改口，然后等待至原程序本应结束的时刻。每秒采样 50 次。改口后 800 毫秒内，**两根手指**的指腹始终距改口时的实测世界坐标不超过 1.5 毫米才算达标。表中时间是收到信号后仍执行旧请求的仿真时长，不含传输和语言理解。

| [18 个新起点](../results/fingers/revision-test.json.gz) | 达标 | 漂移中位数 / 最大值 | 额外时长中位数 / 最大值 |
| --- | ---: | ---: | ---: |
| 执行完当前组 | 13/108 | 2.942 / 10.742 毫米 | 400 / 780 毫秒 |
| 逐周期检查，中断后主动保持 | 92/108 | 0.729 / 2.286 毫米 | 0 / 0 毫秒 |

逐周期检查时，90 次提前改口全部达标，最大漂移 1.138 毫米。在第 800 毫秒改口时动作恰好结束，两种控制器都进入普通等待，只有 2/18 达标。所有改口用例都没有执行后续卷指，双脚全程保持支撑。没有改口的对照轨迹逐帧一致。[六个开发起点](../results/fingers/revision-development.json.gz)上的达标数分别为 5/36 和 31/36。每个起点都做了多次配对仿真。

```bash
python3 -m benchmarks.index_revision audit
.venv/bin/python -m benchmarks.index_revision replay --development
.venv/bin/python -m benchmarks.index_revision replay
```

### 在等待期间保持最后的实测位置

上一组实验在第 800 毫秒暴露出另一种情况。此时双指已经完成移动，没有触发中断保持。在 H1Hand Stand 同时启用 `fingertips=True` 和 `hold_pads=True`，等时长的指腹动作组结束时会记下实测位置。之后的等待持续跟踪这些世界坐标，直到新动作开始。控制器不会恢复旧轨迹，也不会用原目标代替实测位置。

在[另外 18 个起点](../results/fingers/hold-test.json.gz)上，我们交叉测试三组方向和 600、800、1,600 毫秒三种动作时长。在**最后一个周期**改口，先等 200 毫秒，观察一次，再等 1,400 毫秒。两根手指的指腹在指定时段内始终漂移不超过 1.5 毫米才算达标。162 对轨迹直到改口时的实测值都一致，全程双脚支撑。之后单独请求的卷指全部通过。54 对直接卷指的对照轨迹也逐帧一致。

| 完成后等待 | 普通等待 | 跟踪指腹实测位置 | 跟踪时漂移中位数 / 最大值 |
| --- | ---: | ---: | ---: |
| 前 800 毫秒 | 57/162 | 162/162 | 0.396 / 0.683 毫米 |
| 全部 1,600 毫秒 | 10/162 | 162/162 | 0.416 / 0.683 毫米 |

同一起点重复使用。这里只测了双脚支撑时经过标定的食指指腹。见[开发轨迹](../results/fingers/hold-development.json.gz)和[独立方案](../benchmarks/PROTOCOL.md#holding-a-completed-pad-movement)。

```bash
python3 -m benchmarks.index_hold audit
.venv/bin/python -m benchmarks.index_hold replay --development
.venv/bin/python -m benchmarks.index_hold replay
```

## 复现评测表格

```bash
python3 -m benchmarks.audit
python -m benchmarks.audit --physics --workers 7
python -m benchmarks.run --start 100 --count 100 --workers 7 --out runs/initial
python -m benchmarks.run --suite paths --start 300 --count 100 --workers 7 --out runs/paths
python -m benchmarks.run --suite portable --start 500 --count 100 --workers 7 --out runs/portable
python -m benchmarks.run --suite fingers --start 500 --count 100 --workers 7 --out runs/fingers
for suite in initial paths portable fingers; do
    python -m benchmarks.analyze "runs/$suite"
done
```

`audit` 读取四组归档并重算指标，保留原始结果。`run` 在不同目录中重新规划和执行。内存不足时将 `--workers` 设为 1。要快速检查安装，可以在初始实验的 `run` 命令中使用 `--count 1 --robots h1hand --tasks reach`。加 `--resume` 能复用本地已完成且参数一致的批次。请保留完整尝试记录，避免在重复实验里只选高分。

## ROS 2 遥测与视频

```bash
mkdir -p runs
python -m benchmarks.replay h1hand/push/recover/102 --bag runs/push-102
python -m benchmarks.replay --manual results/manual/push-805.jsonl --video runs/manual.mp4
python -m benchmarks.transfer_video --out runs/transfer.mp4
python -m benchmarks.render h1hand/push/recover/102 h1hand/stand/motions/100 h1hand/reach/corrected/106 --seconds 10 --out runs/tasks.mp4
```

使用新的 bag 目录。[rosbags](https://ternaris.gitlab.io/rosbags/topics/rosbag2.html) 会写出兼容 ROS 2 Jazzy 的 SQLite3 记录，再读回核对。[示例 bag](../results/ros/push-102/) 含 189 个控制周期的 6 路遥测和 8 对程序与回执，共 1,150 条消息。时间戳从仿真时间零开始。已有兼容的 ROS 2 环境时可用 `ros2 bag info results/ros/push-102` 查看。记录和校验都无需启动 ROS 守护进程或连接机器人。

| `/rcl_sim/` 下的话题 | 类型 | 内容 |
| --- | --- | --- |
| `joint_states` | `sensor_msgs/msg/JointState` | 按关节地址提取的铰链关节位置和速度 |
| `pelvis` | `geometry_msgs/msg/PoseStamped` | 浮动基座位姿，四元数转换为 xyzw 顺序 |
| `left_hand`、`right_hand`、`goal`、`box` | `geometry_msgs/msg/PointStamped` | 场景里存在这些对象时，记录其世界坐标 |
| `source`、`receipt` | `std_msgs/msg/String` | 调度前的 RCL 源码和返回时的 JSON 回执 |

视频使用 EGL、imageio-ffmpeg 自带的本地 H.264 编码器和 DejaVu 字体。无画面运行及 ROS 导出无需渲染器。彩色标记和手部轨迹只用于画面注释，录制期间不改变物理参数或奖励。多任务视频中每段最多十秒，跨机型视频只对比完全相同的首批动作。

### 适配器边界

这里的适配器在 H1、H1Hand 和 G1 上支持 Stand，在 H1 与 H1Hand 上支持 Reach 和 Push。上游 Stand 环境初始化 G1 时会改变全局高度常量。RCL 拒绝在同一进程内重叠运行 G1 和 H1 的 Stand 会话，并在关闭 G1 时恢复原值。请用上下文管理器，或显式关闭会话。并行仿真使用独立进程，[评测脚本](../benchmarks/run.py)已经这样处理。
