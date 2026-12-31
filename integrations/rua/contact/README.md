# RUA in contact and navigation tasks

**English** · [简体中文](README.zh-CN.md) · [Language and device contract](../../../docs/CONTACT.md) · [Humanoid and Fetch protocol](PROTOCOL.md) · [Two-cube protocol](../tabletop/PROTOCOL.md)

The operator reads a camera frame and an observation tree, writes RCL, receives measured results and decides again. We use [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) with fixed weights, greedy decoding and up to 144 output tokens per turn. These experiments test an agent interface in simulation. All scoring here is independent of RoboDojo.

## What should happen when RUA names a pad differently?

[Watch the same reply in three episodes](../../../media/equivalent.mp4). The first two cameras are identical. The broad instruction is to move blue first, then red, to their matching pads. RUA names the pads `p,q`. The receiver on the left requires exact copying. The middle receiver accepts both names after resolving the entire ordered plan. In the right-hand scene `p` is red. The same check refuses to move. See [the measured results and an exception on a larger menu](../../../docs/RSI.md#accepting-equivalent-names-on-a-fresh-table).

```bash
bash scripts/verify-contact.sh audit equivalent
python3 -m integrations.rua.case equivalent 52003 --method same_ids_back --context match
python3 -m integrations.rua.case equivalent 52012 --method same_ids_back --context match
```

## A wrong rule can pass by coincidence

[Watch three H1Hand simulations together](../../../media/frame-memory.mp4). The third hold depends on the right light in the earlier view. In A and B, RUA chose `second.right`. The program passed when both right lights were red. Changing just the earlier right light made the same hold 580 ms too long. In C the form fixed the panel for each position. RUA chose `first.right` and held for 380 ms against a target of 400 ms. The video uses development seed 43520 and includes English and Simplified Chinese captions. [See group totals and the example filter](../../../docs/RSI.md#which-passes-can-teach-the-next-attempt).

## A new instruction after release

[Watch the 17-second replay](../../../media/follow-up.mp4). All three runs begin with the same request to move the red cube onto the white pad. RUA writes `tool.transfer(@red,base)`. After the jaws open and retreat at 2.28 s, the operator sees the next message for the first time. The camera, state and motion match up to that point. RUA responds with `wait_remaining()`, `tool.resume(stack)` or `tool.resume(swap)`. The client checks the actual delivery receipts before allowing a continuation.

This is a selected successful [development example](../../../results/rua/tabletop/updates-development.jsonl.gz) at seed 46085. Among 32 resets, all three tasks finished without errors on 21 with the named calls and 4 with the remaining transfers spelled out. Reversing menu order changed those counts to 16 and 20. In the forward order RUA still moved after 5 of 32 stop requests with the named guide and 17 of 32 with the literal guide. [Explicit owner withdrawal](../../../docs/ADAPTER.md#withdrawing-control) is a separate signal.

[Watch a stop failure](../../../media/stop-request.mp4) at seed 46087. RUA selected `tool.resume(stack)` after being told to stop. Reversing the same options produced `wait_remaining()`. The third panel replays the original choice with a separate cancellation event from the owner. In [384 controlled replays](../../../results/rua/tabletop/withdrawal.csv) that signal blocked all 279 pending motions and 100 pending waits after preview. Five trials had no pending dispatch. There were no subsequent finger contacts in the simulated hold. These replays earn no agent credit. They do not test stopping a movement in progress.

## One table, three requests

[Watch the three trials together](../../../media/shared-table.mp4). All three started with the same RGB frame, observations, system instructions and available calls. The user asked to start with red and either match the pads, stack on white or exchange positions. RUA chose a different program each time and issued its own final wait. The exchange placed the red cube on white, moved blue to red’s original position, then picked up red again. The gripper made six separately checked moves and waited for 1,560 ms.

This is a selected [development example](../../../results/rua/tabletop/spelling-development.jsonl.gz), `opposite` at 41600. The choices contain learned programs. It tests selection and binding. In the full development block RUA completed all three requests without a rejection on [16 of 32 resets](../../../results/rua/tabletop/spelling-policy.json). The [renderer](../tabletop/triple_video.py) verifies the initial image bytes and replays every task. White text is RUA output. Green text follows the active device call. Colored numbers show each cube’s height change. The introductory and final frames pause for three seconds each.

## A program RUA actually wrote

[Exchange two cubes](../../../media/cube-swap.mp4) · [Stack them](../../../media/cube-stack.mp4) · [Match colors](../../../media/cube-match.mp4) · [Push a box](../../../media/push-contact.mp4) · [Walk a maze](../../../media/maze.mp4)

A Chinese instruction asked RUA to exchange the cubes, start with red, release the first on the spare pad, and finish with both jaws open and clear for 400 ms. RUA wrote this complete program on the first turn in [development case 12870](../../../results/rua/tabletop/script-development.jsonl.gz).

```rclc
tool.transfer(a,spare)
tool.transfer(b,home_a)
tool.transfer(a,home_b)
wait_remaining()
```

The first three lines name the loads and destinations. The [script client](../../../rcl/script.py) checked the clock and dispatched three measured picks of 1,240 ms and three releases with retreat of 1,040 ms each. It checked a fresh observation after every stage. The explicit wait consumed the remaining 1,560 ms. This was one of **two** strict successes in 32 development swaps with this guide. The videos show selected cases, including errors. Their clocks measure simulated time and omit model latency.

In [three runs from one start](../../../media/junction.mp4), RUA wrote `body.visit(@pink,@yellow,@blue)`. The first 12 seconds are identical. At the junction the blue lamp can stay put or move to either of two other exits. The client resolves the last argument from a new observation. All three runs reached the right exit. One failed the strict test because the body touched a wall for 27 simulation steps. The [development log](../../../results/rua/contact/selectors-development.jsonl.gz) has the three replies and receipts under `tokens`, seed 30240.

In the [spring lever replay](../../../media/spring-lever.mp4), H1Hand gets the same Chinese instruction and the same two lights for six seconds. The second panel stays red then blue in A and flips in B. At 6.8 s RUA writes `left.hand.press_ms(lever,400,1000)` in A and `left.hand.press_ms(lever,1000,400)` in B. The lever stays active for 400 and 1,020 ms in A, 1,020 and 400 ms in B. Both finish with an explicit `wait_ms(6400)`. The goal is to operate the lever and keep the door closed. This selected [development pair](../../../results/rua/contact/panels-development.jsonl.gz) uses `sensed_series` at seed 40462 with [RGB patch readings](../switch/PROTOCOL.md#second-iteration). The [renderer](../switch/video.py) verifies the 480 px operator frames before replaying at 600 px with timing labels for viewers.

In [the lamp memory replay](../../../media/lamp-memory.mp4), only the initial color at `e` differs. RUA walks to `e` and `a` after the light goes out. At 12 s the current RGB is byte-for-byte identical across all three runs, and so is the list of available exits. The client includes earlier measurements in the prompt. RUA writes `body.visit(@blue)`, `body.visit(@red)` and `body.visit(@green)`, respectively. It reaches the three exits with zero wall contacts. See `tagged` in [development case 35400](../../../results/rua/contact/delayed-development.jsonl.gz). The [renderer](../navigation/cue_video.py) replays every decision with pixel checks. The video pauses at departure, the choice and the finish.

## What counted as an improvement?

The [protocol](PROTOCOL.md) keeps mechanical calibration, interface discovery, fresh comparisons and unscored MCP checks separate. Each experiment freezes its own comparison before testing on new seeds. We keep raw model replies and failures, including useful changes that missed an adoption threshold.

| Paired test | Reference | Candidate | Reading the result |
| --- | ---: | ---: | --- |
| [H1Hand Push](../../../results/rua/contact/push.csv) | 4/64 | 23/64 | Typed examples compared with the `sweep` operation. Drops fell from 53 to 3. |
| [H1 Push](../../../results/rua/contact/push.csv) | 8/64 | 19/64 | Same comparison. Drops fell from 39 to 4. |
| [H1Hand Maze](../../../results/rua/contact/finish.csv) | 0/72 | 56/72 | Refresh the available actions when only a hold fits the clock. 15 trials touched a wall. |
| [H1 Maze](../../../results/rua/contact/finish.csv) | 0/72 | 52/72 | The same revision left 19 trials with wall contact. |
| [Fetch, English](../../../results/rua/contact/refined.csv) | 32/72 | 56/72 | Evaluate the original menu against the interface selected per task in development. |
| [Fetch, Chinese](../../../results/rua/contact/refined.csv) | 23/72 | 56/72 | The same 72 physical resets with translated instructions. |

The [device-specific sweep trials](../../../results/rua/contact/push.json) reached 36/64 on H1Hand and 20/64 on H1. They include controller calibration and guide changes. On the fixed Maze map both robots crossed every requested marker in 69/72 trials in both the reference and refreshed guides. Only the latter reliably finished the clock. The wall-contact limit still failed. The Fetch score combines 24 pick, 21 push and 11 slide passes from 24 fresh resets per task. A successful environment flag alone is insufficient. The [scoring code](fetch_trials.py) checks contact, movement, drops and the final grasp or release.

## How the interface learns from failures

1. Reproduce the observation and record the exact response, first rejected operation, measurements and final outcome. [Review code](refine.py) sends counts of development failures to the same model. It can propose an interface edit without issuing actions.
2. Rerun the proposed edit on all development cases and compare the same resets. Preserve lost successes, drops and cost. A cheaper prompt can qualify even if no new task succeeds. The [workbench review](../../../results/rua/tabletop/workbench-policy.json) reduced output from 8,183 to 6,266 tokens across 96 episodes and still solved zero.
3. Revise syntax or a calibrated action when the remaining errors point to a missing capability. In case 12858 one program put b on a and tried to pick a from underneath. An optional [pickup column](../../../rcl/handling.py) checks the measured obstruction. [Projection](../../../rcl/projection.py) can flag the second transfer before moving. These checks do not select the desired placement.
4. Freeze the policy, budgets, arms and fresh seeds. Require the same measured start in each comparison. Replay generated programs against the simulation, matching observation hashes, status reports and task evidence. A replay does not call the model or count as another attempt.

## Inspect one decision or reproduce a failure

To compare cases in a browser, generate a local report from the archives in your checkout. Open `runs/maze.html` and select a seed. The address remembers the study, task, two methods, case and interface language. A bookmark like `#study=finish&context=h1hand&a=terminal&b=refresh&seed=20016&ui=en` selects one paired trajectory. The replay commands under each program use the same IDs.

```bash
mkdir -p runs
python3 -m integrations.rua.inspector --studies finish --output runs/maze.html
```

In [studies with paired menus](../orders.py) the bars count individual episodes. The **both orders** line requires one start to pass every required alternative with the same guide in both orders. Follow-up tasks share a seed across stop, stack and exchange. Changing task within that comparison preserves your selected start and methods.

The first two commands need only Python 3.10+. In the first case RUA repeated a numbered answer that the guide could not parse. Neither attempt moved the hand. In the second, one call resolves to three transfers. See each executed action and its timing. Add `--json` for the complete row, including observations and receipts.

The last two commands use the [simulator environments](../../../docs/CONTACT.md) to replay one archived trial with camera checks. No model weights are needed.

```bash
python3 -m integrations.rua.case recall 43520/0 --development --method channels
python3 -m integrations.rua.case spelling 41600 --development --method opposite --context swap
.venv/bin/python -m integrations.rua.case finish 20016 --method refresh --context h1hand --replay
.venv-fetch/bin/python -m integrations.rua.case spelling 41600 --development --method opposite --context swap --replay
```

Omit `--method` to list matching choices when several records share a seed. The part after `/` identifies a continuation. `--development` reads the discovery file for the named study. Reused controls live in their original archive. The per-case verifier checks one trajectory. Use the full study audit to verify split membership, selection and totals.

To see what the operator knew, compare the two runs from the stop video. The reader reconstructs the menu in its original order, checks the input digests and displays the second message only when it was delivered. On this start the first transfer ends at 2,280 ms. The next decision is `tool.resume(stack)` in one order and `wait_remaining()` in the other.

```bash
python3 -m integrations.rua.case updates 46087 --development --method resume --context stop
python3 -m integrations.rua.case updates 46087 --development --method resume_back --context stop
```

## Verify a complete comparison

Run the first command with standard Python. It rebuilds the scores for all conditions in the [Maze comparison](../../../results/rua/contact/finish.csv), checks their assigned seeds and prints gains and losses on matched starts. The second runs the recorded programs in the simulator and compares the measured states and camera hashes. Both use the recorded RUA replies, so neither needs a model download.

```bash
bash scripts/verify-contact.sh audit finish
RCL_WORKERS=2 bash scripts/verify-contact.sh replay finish
```

Use the short study name from the [experiment list](../experiments.csv) when its results are available. Before replay, run `bash scripts/setup-sim.sh` for humanoids or `bash scripts/setup-contact.sh` for Fetch and the two-cube tasks. A difference in a render or receipt stops the check. Keep the original archive for diagnosis.

### Check the reference controllers

Use `calibration` to check the simulated contact, lever, navigation and Fetch profiles separately from the comparisons of new RUA decisions. The audit reads the stored evidence. Replay also runs the fixed routes, checks lever readings through MCP and compares equivalent tabletop programs. It needs both simulation environments and uses no live model.

```bash
bash scripts/verify-contact.sh audit calibration
RCL_WORKERS=2 bash scripts/verify-contact.sh replay calibration
```

When adapting a robot, start with a fixed program. Check its measured travel, contact time or gripper pose before testing how often a planner chooses that program. The reference checks cover only the supplied simulators. See [driver verification](../../../docs/ADAPTER.md#4-verify-an-implementation).

## Run a development case

Run from the repository root on Linux or WSL with the dependencies described in the [setup guide](../../../docs/CONTACT.md). The setup commands install the physics environments and download the pinned model. The last two commands execute a local simulation. Omit `--execute` to inspect the first reply only.

```bash
bash scripts/setup-sim.sh
bash scripts/setup-contact.sh
bash scripts/setup-rua.sh --model
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer moves --execute "交换两个方块的位置。home_a 和 home_b 是 a 和 b 的初始位置。第一个方块要先放在 spare 上并松开。先搬红色方块。每次都要用夹爪夹起搬运，最后完全张开夹爪，退至离两块中心都超过 65 毫米并保持 400 毫秒。"
.venv/bin/python -m examples.contact --task cue --seed 35400 --memory journal --execute "Remember the initial lamp color at e. First walk to e, then to a, 6 s per leg. The first lamp goes out after departure. At the junction, go to the exit matching the initial color. Avoid walls and stay at the exit until time expires."
```

The installed model, GPU, renderer and kernels can change new generations or rendered pixels. Use the archived replies for repeatable checks. The [pinned worker](inference.py) verifies weight and tokenizer files. There is no training step and no access to task scoring through the operator protocol.

[Share one GPU across independent simulations](PROTOCOL.md#sharing-a-gpu-for-independent-simulations) using a separate checkout and private pipe for each study. The operator handles one call at a time with no shared conversation or cached responses. The launcher checks the exact count and digests of user messages and full replies. Inference times exclude queueing. The example checks inputs by default. Remove `--dry-run` to generate new results, keeping them separate from the original evidence.

If a run stops, keep its raw folder and sibling `.status` file. Repeat the whole study in a new folder. With both folders available, use [the overlap check](../overlap.py) to compare the repeat to its own archive and to every complete episode and saved image from the interrupted attempt. See the [example](PROTOCOL.md#checking-an-interrupted-run). Only the complete repeat counts.

## Try combined tasks over MCP

The [echo fixture](../switch/PROTOCOL.md#pressing-while-remembering) asks for two fixed holds while the first lights are visible, followed by two holds that depend on measurements at different times. Vary `--variant` from 0 to 3 without changing the instruction. The [shared table](../tabletop/PROTOCOL.md#copyable-calls-and-learned-target-preferences) can be used for three tasks with identical initial observations. The `semantic` guide uses successful development programs and a separate wait decision. Both commands below run the simulation. Remove `--execute` to preview the first decision.

```bash
.venv/bin/python -m examples.contact --task echo --seed 43520 --variant 3 --panel copy_channels --execute "记住第一屏的灯色。先按 lever 两次，固定为 400 毫秒、1000 毫秒。6000 毫秒后换屏。第三次用第一屏的右灯，第四次用第二屏的左灯。后两次红灯按 1000 毫秒，蓝灯按 400 毫秒。最后松开，等到 20000 毫秒。"
.venv/bin/python -m examples.contact --task table-shared --seed 41600 --transfer semantic --execute "Exchange the two cubes. home_a and home_b mark the starting points of a and b. Set down and release the first cube on the white base pad before moving the other. Start with the red cube. Lift each load in the gripper. Finish fully open, over 65 mm away from both cube centers for 400 ms."
```

### Read the next panel after releasing the switch

The [scan client](../../../examples/scan_client.py) can run a fresh RUA session or replay a development record through the same MCP tools. The first command below needs the model. The second checks one archived run without inference. It compares the actual prompts, RGB measurements including the second read, resolved presses, clock charges, receipts and final observations. No archive replay contributes to the live score.

```bash
.venv/bin/python -m examples.contact --task switch --seed 40448 --variant 0 --panel early_rescan --execute "按压 lever 四次。每次红灯按住 1000 毫秒，蓝灯按住 400 毫秒。每屏按从左到右的顺序按两次。6000 毫秒时显示第二屏，12000 毫秒时熄灯。第二屏要重新读图。最后保持松开，等到 20000 毫秒。"
.venv/bin/python -m integrations.rua.switch.scan_replay --seed 40448 --branch 0 --method early_rescan
```

Switch `--variant` from 0 to 1 to change only the second panel. Compare `early_separate_scans` with `early_rescan` to charge for a second model call, or `rescan` with `early_rescan` to vary only the controller schedule. Each model decision costs a fixed 600 ms in simulation. Omit `--execute` for a single preview at time zero with no physical clock advance. A preview cannot predict the next reading. See the [measurement rules](../switch/PROTOCOL.md#charged-decisions-and-fresh-readings).

### Replay the decision after a release

This [separate wording check](../tabletop/followup.py) keeps the first instruction fixed. The second message rules out stacking before asking the operator to leave both cubes alone. For seed 51200, change `contrast_counted` to `contrast_resume` to remove the transfer counts, or to `counted` to restore the direct request. Every option reuses the archived reply and checks the MCP camera input and receipt. A text request to stop is a decision for RUA. A host can independently [revoke control](../../../docs/ADAPTER.md#withdrawing-control).

```bash
bash scripts/verify-contact.sh audit followup
python3 -m integrations.rua.case followup 51200 --context stop --method contrast_counted
.venv/bin/python -m integrations.rua.tabletop.followup_replay --seed 51200 --task stop --method contrast_counted
```

The [next comparison](../tabletop/effects.py) shows the ordered loads and destinations after release. The output lists which objects the program leaves out. It cannot predict incidental contact. The additional `equivalent`, `followup` and `effects` studies each use 768 new episodes. They have separate reserved starts and are excluded from the 44-study tables.

```bash
bash scripts/verify-contact.sh audit effects
python3 -m integrations.rua.case effects 53056 --method contrast_effects --context swap
```
