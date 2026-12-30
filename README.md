# Robot Control Language

**English** · [简体中文](README.zh-CN.md)

**RCL is a general-purpose robot control language specification for RUA.** RUA reads a robot's capability tree, writes a short program and checks what actually moved. Each robot implements the advertised actions with its own planner, controller or skill.

The first profile targets humanoids, with a second profile for fixed-base arms. This repository includes a reference interpreter, MCP tools, a MuJoCo adapter, 2,900 replayable HumanoidBench episodes and an offline ROS 2 recording. The reference implementations run in simulation only.

[Language specification](SPEC.md) · [Adapter guide](docs/ADAPTER.md) · [RUA client](examples/rua.py) · [Transfer video](media/transfer.mp4) · [Evaluation](docs/EVALUATION.md) · [Apache-2.0](LICENSE)

[![H1Hand pushing a box. Blue marks the tracked hand site and green marks the target.](media/mcp-805.gif)](media/mcp-805.mp4)

**A complete MCP session.** In this [recorded run](results/manual/push-805.jsonl) on seed 805, the first push overshot. After inspecting the new box position, the operator moved around it and pushed back. Four batches took 4.88 simulated seconds. The box went from 13.06 cm to 4.84 cm from the goal. The episode scored 966.55 against a pass threshold of 700. Entering the goal ended the episode and interrupted the last hand motion.

## How RUA operates a robot

| Browser interaction | RCL equivalent |
| --- | --- |
| Read an accessibility tree | `observe()` returns addressable parts, limits, measurements, scene objects and a snapshot |
| Locate an element | `left.hand` addresses the hand, `left.hand.index` its index finger, and `goal` a scene object |
| Click or type | `move` translates a point, `curl` sets closure, `stand` stabilizes, `reach` targets a point and `path` follows waypoints |
| Batch operations | Chain calls in sequence, use `parallel` for independent actions and `wait` to continue local control |
| Inspect the result | `check` preflights the batch. `run` returns goals, measurements, errors, motion status and an optional episode score |

On H1Hand and G1 in Stand, this program stabilizes the robot, raises both hands together and curls the left index finger.

```rcl
rcl("humanoid/0.2")
  .body.stand(2000ms)
  .parallel(
    left.hand.move(up, 10cm, body, 800ms),
    right.hand.move(up, 10cm, body, 800ms)
  )
  .left.hand.index.curl(70%, 2000ms)
```

In Reach, the upstream single-hand policy moves the whole body to guide the left hand. The tree advertises only the actions available for the current task.

```rcl
rcl("humanoid/0.2").left.hand.reach(goal, 10000ms)
```

## Implement the same action on different robots

A driver implements three methods. `describe()` advertises capabilities and measurements, `preflight()` checks local constraints, and `execute()` dispatches a group and returns measured effects. The RCL host handles parsing, lock conflicts, request deduplication and error checks. The [adapter guide](docs/ADAPTER.md) defines the control point, frame and acceptance criteria for each action.

For example, [one arm program](examples/arm.rcl) raises the tool center point 5 cm, reaches a named target and closes the gripper to 60%. The two [in-memory drivers](examples/arm.py) use different axis orders and encode positions in millimetres or encoder counts. Try them from the project root with Python 3.10+ and no dependencies.

```bash
python3 -m examples.arm run examples/arm.rcl --model mm
python3 -m examples.arm run examples/arm.rcl --model counts
```

## Run on WSL or Linux

Tested on x86_64 with Python 3.12 and a CPU. Install Git and preferably uv. Allow several GB for the pinned [HumanoidBench checkout](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab), its policies and Python dependencies.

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

The last command starts an interactive MCP client. Enter one complete program per line and press Ctrl+D to exit. To connect RUA, launch `python -m rcl.sim.mcp_server --task push --seed 805` over stdio. Each process hosts one episode and exposes `rcl_observe`, `rcl_check` and `rcl_run`.

Run `python -m examples.rua` or `python -m examples.rua --arm` to let the same sample client discover a capable `reach` endpoint on either robot. See the [MCP configuration](docs/ADAPTER.md#3-connect-rua) and [simulation guide](docs/SIMULATION.md).

For a dependency-free introduction, use Python 3.10+ to run `python3 -m rcl tree` and `python3 -m rcl run examples/greet.rcl` from the project root. These use the [0.1 mock](docs/MOCK.md). Run the tests with `python3 -m unittest discover -v`.

## Can the same program run on different robots?

The [transfer program](examples/sim/portable.rcl) stabilizes the robot, moves the left hand in six directions, then raises and lowers both hands. Each configuration received identical source across 100 seeds (500–599), with 1,000 measured translations per configuration. [Watch the synchronized replay](media/transfer.mp4).

| Configuration | Local control | Stand and all 11 actions passed | Mean error | P95 |
| --- | --- | --- | --- | --- |
| H1 | Position | 100/100 | 0.765 mm | 1.851 mm |
| H1Hand | Position | 100/100 | 4.300 mm | 5.376 mm |
| G1 | Torque | 100/100 | 1.198 mm | 1.767 mm |

The [four-finger program](examples/sim/fingers.rcl) passed 100/100 on both H1Hand and G1. H1 lacks individual fingers and rejects the whole batch with `NO_TARGET` before moving. G1 supports Stand only. See the [translation](results/portable/summary.csv) and [closure](results/fingers/summary.csv) measurements.

## What changed after evaluation?

The first two experiments used H1 with two end-effector configurations. Each row below compares the same 100 seeds within H1Hand.

| Experiment | Episodes passed | Observation |
| --- | --- | --- |
| Stand, fixed joint targets → ankle feedback | 0 → 100 | Adding the motion routine retained 100 passes with a mean translation error of 4.29 mm |
| Reach, single-axis moves → named goal | 39 → 99 | Batches fell from 20 to 2. Local correction then raised time within 5 cm from 64.16% to 88.86% |
| Push, direct → staged approach → replan | 25 → 36 → 54 | Excluding starts inside the goal and requiring sampled hand or forearm contact gave 51/97 for replanning |
| Push, separate commands → one `path` per route | 68 → 68 | On **100 fresh seeds**, every outcome matched. Mean batches fell from 7.94 to 3.07 |

The first three rows use seeds 100–199, the last uses 300–399. The difference between 54 and 68 does not estimate a batching effect. All 2,900 episodes used deterministic planners with privileged simulator state. The separate MCP example is excluded. These experiments do not test model inference speed, visual perception or hardware transfer. H1 and G1 share a manufacturer.

[Initial results and confidence intervals](results/holdout/summary.csv) · [Path experiment](results/paths/summary.csv) · [Offline ROS 2 bag](results/ros/push-102/) · [Planner code](benchmarks/agent.py)

Use `python3 -m benchmarks.audit` to recompute and verify the tables from the archives. After installing the simulator, add `--physics --workers 7` to execute every recorded program and compare each receipt and score.

## Implement RCL

- [RCL Core 0.2](SPEC.md) defines the syntax, actions, scene model, scheduling and retry rules. The [legacy 0.1 specification](docs/LEGACY.zh-CN.md) and [body definitions](docs/HUMANOID.md) remain available for existing clients.
- The [program schema](schemas/program.schema.json), [tree schema](schemas/tree.schema.json) and [receipt schema](schemas/receipt.schema.json) describe wire formats. The host also checks bounds and resource conflicts.
- See the [driver interface](rcl/adapter.py), [simulation adapters](rcl/sim/) and [contract tests](tests/). For each action, specify a control point, unit, frame, lock, completion condition and failure behavior.

The RCL source and specifications use [Apache-2.0](LICENSE). The setup script fetches the external environment, robot assets and policy weights separately. Their respective licenses apply.
