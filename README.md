# RCL · Robot Control Language

**让大模型拿遥控器。** RCL 给 Agent 一棵可查询的身体能力树，以及一组可以编成短脚本的元动作。首个规格是 **`humanoid/0.1` 人形机器人**，当前为开放讨论的草案。

假设你想让机器人向左看，抬起左手，再把左手食指尖往掌心侧移动 5 毫米。Agent 可以一次写完这段程序。

```rcl
rcl("humanoid/0.1")
  .parallel(
    head.rotate(z, 15deg, body, 500ms),
    left.hand.move(up, 8cm, body, 700ms)
  )
  .left.hand.index.move(down, 5mm, hand, 250ms)
```

头和手同时开始，两个动作都达标才动食指。这里的 `body` 指机器人自身，`hand` 指左手随动的局部坐标系。手翻过来以后，`hand` 的下方也会翻过来。整段计划用时 950 ms，模型只需提交一次。

## 从 Browser Use 到 Robot Use

| 浏览器里的问题 | RCL 的答案 |
| --- | --- |
| 页面有哪些元素？ | `observe()` 返回身体能力树，列出部位、角色、状态、动作和限制 |
| 要操作哪个元素？ | 用 `left.hand.index` 定位左手食指，用 `left.shin` 定位左小腿 |
| 点哪里、按什么键？ | `move` 平移控制点，`rotate` 旋转部位，`curl` 设置闭合度，`step` 迈一步 |
| 可以点击吗？ | 能力缺失、暂时禁用和参数越界有不同的错误码 |
| 怎么一次操作多步？ | 点号串行，`parallel` 并行，`wait` 等待。每步由本地控制器验收 |
| 页面有没有变化？ | 读回目标值、实测值、误差和新快照，再决定下一批 |

**可移植的单位是动作的含义。** 两家厂商都声明 `left.hand.move(up, 8cm, body, 700ms)` 时，就约定了同一控制点、方向、距离和时长。厂商各自决定如何求解关节轨迹、维持平衡和跟踪目标。夹爪可以支持整手闭合，不能独立动食指时就省略食指节点。调用方能在整批动作开始前发现差异。

## 本地试用

Python 3.10+，运行示例只用标准库。在项目根目录执行。

```bash
python3 -m rcl tree                                      # 读身体树
python3 -m rcl tree --model grip --json                  # 完整能力与数值限制
python3 -m rcl compile examples/greet.rcl                 # 查看编译结果
python3 -m rcl check examples/greet.rcl --model grip     # 整批预检
python3 -m rcl run examples/greet.rcl                     # 默认五指机型 dex
python3 -m rcl run examples/finger.rcl                    # 独立手指
python3 -m rcl run examples/shin.rcl --support right      # 右腿支撑的测试场景
python3 -m rcl run examples/step.rcl                      # 交替迈步
python3 -m examples.feedback                             # 根据新观测补偿一次
python3 -m unittest discover -v
```

`tree` 把重复的能力声明放在树下方。例如 `move#6` 引用本次输出的第 6 项能力，`locks=self` 代表锁定当前部位。脚本使用完整路径和动作名，省略编号。加 `--json` 能得到适配器使用的完整结构。测试中的两项 JSON Schema 检查需要可选的 `jsonschema>=4.10`，缺少时自动跳过。

再试一次 `python3 -m rcl check examples/finger.rcl --model grip`。预期在第 0 步收到 `NO_TARGET`，整批都不会执行。命令也可从 `-` 读取标准输入。退出码 0 表示成功，2 表示拒绝，3 表示执行中失败。

### 误差怎么处理

`examples.feedback` 把模拟直线位移设成请求的 90%。Agent 计划抬手 80 mm 后闭手。实际只抬起 72 mm，超出这台虚拟机声明的 2 mm 容差，闭手被取消。示例重新读手的位置，单独请求剩下的 8 mm，最终距原目标 0.8 mm。它没有重放原程序，也没有假定下一次误差一定相同。

**本仓库只运行内存中的模拟器。** 它验证语言、状态和回执，使用虚拟时间，不做动力学、碰撞、稳定性或真实接触仿真，也没有真机输出。各个 CLI 进程独立，连续观测和重试请使用同一个 [MockRobot 对象](examples/feedback.py)。

## 规范与实现

| 想做什么 | 从这里开始 |
| --- | --- |
| 实现解析器、编排器或 Agent 工具 | [语言与执行规范](SPEC.md) |
| 为一台人形机器人声明能力 | [人形规格与适配要求](docs/HUMANOID.md) |
| 让模型生成可检查的脚本 | [Agent 提示词与交互示例](docs/AGENT.md) |
| 对接机器可读格式 | [程序 Schema](schemas/program.schema.json) · [能力树 Schema](schemas/tree.schema.json) |
| 验证另一个实现 | [示例脚本](examples/) · [一致性测试](tests/) · [Python 参考实现](rcl/) |

新动作提案应说明目标部位、控制点、单位、适用坐标系、资源冲突、完成条件和失败示例。后续形态可以复用语言及执行协议，各自发布带版本的身体规格。草案采用 [Apache-2.0](LICENSE)。
