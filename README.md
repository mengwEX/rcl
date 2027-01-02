# Robot Control Language

**English** · [简体中文](README.zh-CN.md)

**RCL is a general-purpose robot control language for RUA.** An agent can discover joints, links, contact sensors and supported motions, compose a program and use measured results to decide its next move. Each robot implements trajectory planning, balance and motor control locally. RCL works with different models and planners. The first profile targets humanoids, with additional profiles for single and dual arms.

[Body and joint control draft](docs/BODY.md) · [Connect RUA](docs/AGENT.md) · [Compact syntax](docs/COMPACT.md) · [Core specification](SPEC.md) · [Implement a robot](docs/ADAPTER.md) · [Contact and mobility](docs/CONTACT.md) · [Dual arms](docs/DUAL-ARM.md) · [RUA experiments](integrations/rua/README.md) · [RoboDojo](integrations/robodojo/README.md) · [Apache-2.0](LICENSE)

**In development.** The [dev/contact branch](https://github.com/mengwEX/rcl/tree/dev/contact) includes unreleased language experiments. The published [0.2.1 alpha 1 preview](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1) follows [0.2.0](https://github.com/mengwEX/rcl/releases/tag/v0.2.0). Python still reports `0.2.1a1`. Record the Git revision alongside the core and profile identifiers when reproducing a run.

## Combine joint and site targets

The [Body draft](docs/BODY.md) can raise the left hand, curl its middle finger and turn the right elbow together. The adapter declares joint directions, limits, coupling and write access, then reports measured results for each target.

```body
pose(1000, shift_mm(left.hand, up, 40), curl_pct(left.hand.middle, 45), by_deg(right.elbow.pitch, 10))
```

## Stand, raise both hands together and curl the left index finger

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

Send [these three lines](examples/sim/gesture.rclc) as one batch with `syntax="compact/0.4"`. `move_mm` uses millimetres and `curl_pct` sets a percentage of calibrated travel. Newlines run groups in sequence. `parallel` starts its members together. The host fills in omitted durations from the device's capabilities. H1Hand takes 3.6 seconds. G1 needs longer for its fingers and finishes in 4.8 seconds. A fingerless H1 rejects the whole batch with `NO_TARGET` before moving.

**[Try it from a sentence](docs/VISION.md).** A local vision-language model wrote the three lines above separately for H1Hand and G1 over MCP. Start with a preview. In a [complete Reach episode](media/vision.mp4) the operator read two camera frames and issued two batches. The hand was within 5 cm of the goal for 935 of 1,000 control ticks.

## Try RCL without a simulator

With Python 3.10+ and a recent Git, fetch just the language, schemas, examples and guides. The mock robot prints its capability tree and returns a receipt for a greeting. The arm example previews a program without dispatching it. These examples need no model, hardware or third-party Python packages.

```bash
git clone --filter=blob:none --sparse --depth 1 --single-branch --branch dev/contact https://github.com/mengwEX/rcl.git
cd rcl
git sparse-checkout set rcl schemas examples docs
python3 -m rcl tree
python3 -m rcl run examples/greet.rcl
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
```

To work with the simulation scripts and archived evidence later, run `git sparse-checkout disable` while online. Git will download the remaining files for the checked-out revision. The full setup below assumes a fresh checkout.

## What happens when a model writes RCL?

**[Watch the same line move two hands, one hand or neither](media/each-seen.mp4).** In three G1 simulations RUA chose `each_seen(rose).move_mm(forward,24,800ms)`. After a supplied opening, the host measured which hands rose at least 12 mm. It moved only those hands. [Compare four robots and three menus](docs/VISION.md#move-every-part-that-meets-a-condition).

**[Compare three switch controls side by side](media/switch-colors.mp4).** Watch the same X5 instruction with switch IDs, a color table, then color names as arguments. The measured traces show when the arms press the wrong switch or get the order or duration wrong. [Read the comparison](docs/CONTACT.md#using-the-colors-in-the-command).

**[Follow RUA in simulation](integrations/rua/contact/README.md).** Watch RUA [operate a spring lever](media/spring-lever.mp4), [push a box](media/push-contact.mp4), [follow changing signs](media/junction.mp4) or [handle three requests at the same table](media/shared-table.mp4). Each replay shows a selected case. The report separates model decisions, measured motion and task success.

For example, RUA crossed all three markers in [69 of 72 H1Hand maze trials](results/rua/contact/finish.csv) but failed to finish the clock in every trial. Refreshing the available actions as time ran out brought **56/72** strict passes. Fifteen trials still involved a wall contact. [Inspect a failure](docs/RSI.md#did-the-next-reply-fix-the-problem) or run `bash scripts/verify-contact.sh audit finish` from this checkout to recalculate the comparison.

[![RUA directing two X5 arms to track the blue inspection point after it moves](media/rua.gif)](media/rua.mp4)

The [30-second replay](media/rua.mp4) shows the model's source, simulated motion and measured errors, including a failure. A frozen Qwen3-VL-4B-Instruct tried three interfaces on the same 80 independent MuJoCo scenes, initial images and instructions. Each episode allowed up to three generations.

| Interface shown to the model | First-turn passes | Final passes | Mean output tokens per episode |
| --- | ---: | ---: | ---: |
| Standard RCL with complete examples | 40/80 | 61/80 | 104.68 |
| Compact | 37/80 | 61/80 | 42.81 |
| Compact with `offset_mm` signature and example | 55/80 | **78/80** | **30.03** |

Shorter syntax reduced generation cost. A call such as `left.tool.offset_mm(a,5,-20,15)` lets the host compute the target from a named point in the current snapshot. This reduced coordinate errors. Offset tasks improved from 2/20 to 18/20. Overall, 17 scenes gained a pass, none lost one and output tokens fell 71.3%. The interface changes included syntax guidance, signatures and examples. This X5 study covered unloaded pointing and gripper closure. Separate [Fetch trials](results/rua/contact/refined.csv) test grasping, lifting and release. Physical hardware remains untested.

The [operator report](integrations/rua/README.md) shows how we use failures to improve RCL, test on new scenes and retain regressions. RUA selects actions at inference time in our [RoboDojo Agent integration](integrations/robodojo/README.md). All design iterations use independent simulations. Isaac Sim lacked an RTX camera renderer on this WSL host. There is no official RoboDojo score.

From the project root, the first two commands check the records with Python 3.10+ alone. The last two use uv to install a separate environment and replay all 240 episodes on CPU without downloading model weights.

```bash
python3 -m integrations.rua.report
python3 -m integrations.rua.regression
bash scripts/setup-rua.sh
.venv-rua/bin/python -m integrations.rua.replay
```

## Which changes should ship?

One of [six paired tests](docs/RESULTS.md) changes the goal after release. On 64 layouts RUA had to handle stop, stack and exchange in both menu orders. Naming the remaining work increased complete layouts from **2 to 32**. One previously successful layout regressed. A new movement still followed 12 of 128 stop requests. Open the [offline explorer](results/rua/inspector.html) locally to compare individual runs from all 44 studies.

Our [humanoid RSI study](docs/RSI.md) selects examples from development failures, changes the usage guide and reruns the same model in simulation. One guide raised the pass count from 111/120 to 119/120 but turned a correct right-hand action into a left-hand one. We kept the original. [Watch both outcomes](media/timing.mp4) or run `bash scripts/verify.sh` to check the recorded decisions offline.

## How RUA operates a robot

| Browser interaction | RCL equivalent |
| --- | --- |
| Read an accessibility tree | `observe()` returns addressable parts, limits, measurements, scene objects and a snapshot |
| Locate an element | `left.hand` addresses the hand, `left.hand.index` its index finger, and `goal` a scene object |
| Click or type | `move` translates a point, `curl` sets closure, `stand` stabilizes, `reach` targets a point and `path` follows waypoints |
| Batch operations | Chain calls in sequence, use `parallel` for independent actions and `wait` to continue local control |
| Inspect the result | `check` preflights the batch. `run` returns goals, measurements, errors, motion status and an optional episode score |

Standard RCL specifies every duration. With a two-second finger action the same gesture takes 4.8 seconds in Stand on both H1Hand and G1.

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

### Step with either foot

After `body.stand()` succeeds, observe again. The [G1 driver](docs/SIMULATION.md#stepping-on-g1) accepts a pair of steps in a single batch. A task update during the first step can cancel the second. Run `.venv/bin/python -m examples.walk` to try it.

```rclc
left.foot.step_mm(forward,60)
right.foot.step_mm(forward,60)
```

In 48 scripted MuJoCo episodes, all 144 steps passed checks for foot lift, travel in the air, stance drift and stable landing. The largest measured error was 1.86 mm on the flat floor.

[Watch a change of plan](media/step-return.mp4) or [compare two replies to the same request](media/step-comparison.mp4). In a [separate test of RUA](docs/VISION.md#change-a-step-in-progress), the model started correctly on all 16 new scenes. Both menu orders had to succeed. Full paths passed 45/80 follow-ups and foot aliases passed 49/80. The aliases missed more hold requests.

## Implement the same action on different robots

A driver implements three methods. `describe()` advertises capabilities and measurements, `preflight()` checks local constraints, and `execute()` dispatches a group and returns measured effects. The RCL host handles parsing, lock conflicts, request deduplication and error checks. The [adapter guide](docs/ADAPTER.md) defines the control point, frame and acceptance criteria for each action.

Developers can [generate examples for their own device](docs/COMPACT.md#generate-examples-for-this-device) with `python3 -m rcl.conformance tree.json --emit-examples calls.json`. Use a saved observation. Each sample passes the public checks for that snapshot. The command never dispatches a motion.

For example, [one arm program](examples/arm.rcl) raises the tool center point 5 cm, reaches a named target and closes the gripper to 60%. The two [in-memory drivers](examples/arm.py) use different axis orders and encode positions in millimetres or encoder counts. Try them from the project root with Python 3.10+ and no dependencies.

```bash
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
python3 -m examples.arm run examples/arm.rcl --model mm
python3 -m examples.arm run examples/arm.rcl --model counts
```

## Run on WSL or Linux

Tested on x86_64 with Python 3.12 and a CPU. Install Git and preferably uv. Allow several GB for the pinned [HumanoidBench checkout](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab), its policies and Python dependencies.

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

The last command starts an interactive MCP client. Enter one complete program per line and press Ctrl+D to exit. To connect RUA, launch `python -m rcl.sim.mcp_server --task push --seed 805` over stdio. Each process hosts one episode. `rcl_observe` and `rcl_catalog` return a snapshot and available signatures. `rcl_check` preflights a program, `rcl_compare` checks two plans for differences and `rcl_run` dispatches and returns measurements.

Use [three clients on one robot](docs/ADAPTER.md#three-roles-on-one-session) to separate observation, planning and execution. Run `python -m examples.roles --model h1hand` to see the first two clients refused dispatch while the control client stands and moves one index finger.

For timed motion, [`rcl_durations`](docs/COMPACT.md#motion-duration-or-pause) gives the argument format and available intervals on this device. Use `left.hand.index.move_mm(up,8,1200ms)` to move over 1.2 seconds on a supporting hand. Use `wait_ms(1200)` for a pause.

Try the MCP arm client to check position, closure and duplicate requests, then run and replay the opening humanoid example. Choose a new log path for each recording. `--preview` prints the plan before executing. To inspect a plan without moving use `python -m rcl.sim check`.

```bash
python -m examples.compact --model counts
python -m examples.mcp_operator --task stand --program examples/sim/gesture.rclc --syntax compact/0.4 --preview --log runs/gesture.jsonl
python -m benchmarks.replay --manual runs/gesture.jsonl
```

Run `python -m examples.rua` or `python -m examples.rua --arm` to let the same sample client discover a capable `reach` endpoint on either robot. See the [MCP configuration](docs/ADAPTER.md#3-connect-rua) and [simulation guide](docs/SIMULATION.md).

For a dependency-free introduction, use Python 3.10+ to run `python3 -m rcl tree` and `python3 -m rcl run examples/greet.rcl` from the project root. These use the [0.1 mock](docs/MOCK.md). Run the tests with `python3 -m unittest discover -v`.

## Operating a humanoid via MCP

[![H1Hand pushing a box. Blue marks the tracked hand site and green marks the target.](media/mcp-805.gif)](media/mcp-805.mp4)

**A complete MCP session.** In this [recorded run](results/manual/push-805.jsonl) on seed 805, the first push overshot. After inspecting the new box position, the operator moved around it and pushed back. Four batches took 4.88 simulated seconds. The box went from 13.06 cm to 4.84 cm from the goal. The episode scored 966.55 against a pass threshold of 700. Entering the goal ended the episode and interrupted the last hand motion.

## Can the same program run on different robots?

The [transfer program](examples/sim/portable.rcl) stabilizes the robot, moves the left hand in six directions, then raises and lowers both hands. Each configuration received identical source across 100 seeds (500–599), with 1,000 measured translations per configuration. [Watch the synchronized replay](media/transfer.mp4).

| Configuration | Local control | Stand and all 11 actions passed | Mean error | P95 |
| --- | --- | --- | --- | --- |
| H1 | Position | 100/100 | 0.765 mm | 1.851 mm |
| H1Hand | Position | 100/100 | 4.300 mm | 5.376 mm |
| G1 | Torque | 100/100 | 1.198 mm | 1.767 mm |

The [four-finger program](examples/sim/fingers.rcl) passed 100/100 on both H1Hand and G1. H1 lacks individual fingers and rejects the whole batch with `NO_TARGET` before moving. G1 supports Stand only. See the [translation](results/portable/summary.csv) and [closure](results/fingers/summary.csv) measurements.

To move one fingertip a measured distance, use `left.hand.index.move_mm(up,10)` on H1Hand Stand with `--fingertips` after settling. Local `up` points toward the back of the hand. The [two-hand example](examples/sim/index.rclc) and [paired measurements](docs/SIMULATION.md#index-pad-motion) show why the driver also stabilizes the palm.

## 2,900 scripted humanoid episodes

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
- The [catalog schema](schemas/catalog.schema.json), [program schema](schemas/program.schema.json), [tree schema](schemas/tree.schema.json) and [receipt schema](schemas/receipt.schema.json) describe wire formats. The host also checks bounds and resource conflicts.
- See the [driver interface](rcl/adapter.py), [simulation adapters](rcl/sim/) and [contract tests](tests/). For each action, specify a control point, unit, frame, lock, completion condition and failure behavior.

The RCL source and specifications use [Apache-2.0](LICENSE). The setup script fetches the external environment, robot assets and policy weights separately. Their respective licenses apply.
