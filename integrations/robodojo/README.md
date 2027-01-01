# RUA and RoboDojo

**English** · [简体中文](README.zh-CN.md) · [RCL](../../README.md) · [Agent experiments](../rua/README.md) · [Agent adapter](policy/RUA/README.md) · [Offline control](PROTOCOL.md)

**Local integration only. No application, leaderboard score or official run.** The Agent candidate is `policy/RUA`. A frozen multimodal model chooses the actions and writes RCL programs at inference time. The protocol and compiler can also carry actions from a classical planner or a learned policy. The old `policy/RCL` directory is the separate imitation-learning control. RUA never loads its weights.

Under the [evaluation protocol](https://robodojo-benchmark.com/leaderboard/protocol?lang=en), classification follows the actual decision process. Our proposed Agent evaluation uses one seed and four dimensions, excluding Open. The organizers decide eligibility. Never use feedback from a local or official benchmark layout for iterative improvement or version selection. We use [independent simulation fixtures](../rua/PROTOCOL.md) for language and controller development. Follow the [official submission procedure](https://robodojo-benchmark.com/doc/usage/robodojo-submission/) before any future submission.

## What the Agent receives

- The only task language comes from `extra_info.detailed_instruction`. The model also gets available head/wrist RGB, measured state, qualified action signatures and up to four recent program results in that environment. New episodes clear the queues and memory. No task names, layout IDs, scores, precomputed answers, demonstration library, external services or shared episode history enter the prompt.
- The same prompt, weights and sampling settings operate every environment. [The bridge](policy/RUA/agent.py) preflights the whole program and returns up to eight 40 ms references at a time. It reobserves before the next group and cancels the tail after a missed reference. Missing instruction or head RGB at planning time produces a hold. The reference point is link6, roughly 145 mm behind the fingertips. Body +X points along world +Y.
- The XPolicyLab interface carries reference commands. Its aperture field can represent a requested opening. A successful reference check alone cannot establish a grasp. The [RCL driver contract](../../docs/ADAPTER.md) requires measured effects for a motion receipt.

## Local checks

| Check | Evidence |
| --- | --- |
| ✅ Pinned checkout and installation | [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/c178b386181aba4caeed02c4b64d7df7d8401a38), [XPolicyLab](https://github.com/XPolicyLab/XPolicyLab/tree/e17e8b0934d193374a1aa16d90c9f0c64ca46d2e), [public assets](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326). 19 install checks passed, one Conda-name check skipped for the policy virtual environment. |
| ✅ Protocol and inference | XPolicyLab debug client ran encoded and raw batch transport, ten 20-step episodes per encoding. It lacks the official description and exercises hold behavior. [Real independent RGB and physical feedback](../../results/robodojo/bridge.json) tested program generation and masked batches. [96 paired cases](../../results/rua/addressing.csv) test generalization of the interface. |
| ✅ Schedule generation | [46 dry runs](../../results/robodojo/agent-plan.json), zero scored tasks. The checkout expands Generalization to 24 configurations, plus Precision 8, Long-Horizon 8 and Memory 6. |
| ⚠️ Native RGB evaluation | WSL2, Ubuntu 24.04, 12 GB RTX 5070. CUDA inference and CPU PhysX worked with Isaac Sim 5.1.0.0. The Vulkan device list had only a software renderer. Kit failed to create the graphics device and the camera returned no valid frame. The isolated simulator stack also has conflicting Starlette pins from Isaac Lab and the upstream setup. See [NVIDIA's WSL note](https://forums.developer.nvidia.com/t/is-it-possible-to-run-isaac-sim-in-wsl2/349609). |
| ❌ Official submission | No organizer consultation, upstream PR, official verification or upload. The current adapter is an experimental candidate. |

From a Linux checkout with `uv` and Git, install the independent workcell first. The Agent setup adds XPolicyLab and CUDA PyTorch. For CPU-only recorded playback choose `RCL_TORCH_INDEX=https://download.pytorch.org/whl/cpu` before the Agent setup. The geometry-only installation in [the RUA guide](../rua/README.md) is sufficient for the main 240-episode replay.

```bash
bash scripts/setup-rua.sh
bash scripts/setup-dojo.sh --agent
source .venv-rua/bin/activate
python -m unittest integrations.robodojo.test_policy -v
python -m integrations.robodojo.bridge --replay
python -m integrations.rua.addressing --replay
bash scripts/run-dojo.sh --dry-run
```

To run the independent workcell with the original model, install the upstream weights and use a new output path. The model loader is local-only. [File hashes](policy/RUA/qwen-files.json) pin all twelve files. For debug client commands, see the [deployment README](policy/RUA/README.md).

```bash
bash .external/RoboDojo/XPolicyLab/policy/RUA/download_checkpoint.sh
python -m integrations.robodojo.bridge --out runs/fresh-bridge.json
```

Use a separately licensed, working [RoboDojo simulator installation](https://github.com/RoboDojo-Benchmark/RoboDojo) on a supported native Linux RTX host for native local evaluation. The scripts never accept a license, register a team or submit results. `RCL_DOJO` selects the checkout with the materialized RUA policy, `RCL_POLICY_ENV` the absolute policy environment, and `RCL_SIM_ENV` the simulator Conda name (default `robodojo`). The current script is pinned to the 46 configurations above. Freeze the system first.

```bash
bash scripts/run-dojo.sh --probe
bash scripts/run-dojo.sh --run
```

`--run` repeats the independent camera probe, verifies the checkpoint and requests native evaluation. The script stops before any benchmark episode if it cannot read a spatially varying RGB image. Inspect the new directory under `runs/`. Retain every outcome. No fallback replaces a missing camera with privileged state.

The launcher records `camera.json` next to `camera.log`, even when the simulator process crashes. Check `ready` and `failure`. For example, `graphics_device_unavailable` means Kit could not create a graphics device. A successful probe requires one full RGB marker and a clean exit. This file describes only the camera check. Its score is always null, even if a later evaluation succeeds. A dry run only enumerates the plan. Debug steps only check transport. Obtain a score from a completed evaluation.

A device listed by Vulkan may still be skipped by Kit. If the log reports `No device could be created` from `gpu.foundation.plugin` and no RGB frame, the probe reports `graphics_device_unavailable` even when the process exits cleanly. A single successful RGB readback after a recoverable first attempt remains valid. On Linux compare `vulkaninfo --summary` with the Kit GPU table and check its active column. CUDA inference alone cannot validate the camera.

## Changes inside an action chunk

Use one nonnegative integer `env_idx` per active environment. A batch can change order or shrink as episodes finish. A completed index cannot return until the next reset. In single mode keep the same index throughout the episode. The client and model reject booleans, fractional numbers and string indices before they can address another slot. The model decodes the complete batch before updating any slot. A malformed image leaves the earlier readings intact.

The model can return eight ticks at once. The [deployment loop](policy/RUA/deploy.py) consumes one per observation. The old loop could keep lifting or close a gripper after the request changed. Once a reference had reached the client, clearing the model's queue alone did not remove it.

The [independent MuJoCo test](interrupt.py) runs two X5 cells for 40 ticks at 40 ms each. One lifts its left tool by 80 mm and then closes the gripper to 80%. After 1, 7, 8, 9, 19 or 20 steps, remove the instruction, remove the head view, or replace the instruction with a request to wait. The other cell continues a right-arm program. Only the model replies are scripted. The test runs the XPolicyLab observation and action adapters and the MuJoCo controllers. It does not run a RoboDojo layout or measure language understanding.

| Check | [Original](../../results/robodojo/interrupt-before.json) | [Revised](../../results/robodojo/interrupt.json) |
| --- | ---: | ---: |
| Cases with only holds after the change | 2/18 | 18/18 |
| Non-hold references in the next 528 steps | 288 | 0 |
| Largest additional upward motion | 75.9604 mm | 0.01645 mm |
| Largest absolute change in gripper closure | 29.08503 pp | 0 pp |

For a hold, all 16 command fields must match an observation taken at or after the change and no later than the command, within `1e-6` in the native units. The two control runs and every pre-change sequence match across versions. In every trial, the other cell's commands and measured trajectory match its full control run. With a replacement request the operator generates a new wait. Missing input produces a hold without generation. The remaining motion is measured on this unloaded fixture. These values do not establish a hardware stop distance.

The Agent checks both queues at each observation. Install all three files together as described in the [policy guide](policy/RUA/README.md). To replay the current implementation and compare it with the archived measurements, run this from the RCL root after Agent setup.

```bash
.venv-rua/bin/python -m integrations.robodojo.interrupt --replay --compare results/robodojo/interrupt-before.json
```

To reproduce the earlier run, use a separate checkout at `4ec0fc9` with the same dependencies. Run the command with `--replay --out results/robodojo/interrupt-before.json` in place of `--replay --compare …`.

## When the operator changes the plan

The [instruction change experiment](revise.py) uses the single-environment deployment loop in an independent dual X5 MuJoCo cell. It exercises local RCL generation with the same frozen Qwen3-VL-4B-Instruct model. This is a development check of language and motion in free space. It uses no RoboDojo layout, object transfer or task score.

- Start four different two-step plans, two in English and two in Chinese. Each begins with a translation and has a pending gripper command. Change the instruction after steps 1 or 8, 3 or 14, 5 or 16, and 7 or 20 respectively. Each step represents 40 ms of simulation. Step 20 finishes the first move.
- At each cut, independently ask to wait for 800 ms, reverse from the measured pose, or move only the other arm. Run all 24 episodes from reset. Verify that the three openings match by hashing the full model input including head RGB and comparing the generated program and every reading and command up to the change. Only the current instruction enters the observation.
- Require one generation at the start and one at the change. Check each entire program, including the unissued gripper command in the first one, against the requested RCL structure. A rejected response followed by a passive hold fails a wait request. Additional calls, missing steps or extra groups fail too.
- Compare every reference with the requested path (absolute tolerance 0.000001 per component). Use the current measured state to plan the new path. Check both arms after **every** physics step of the prefix and 20-step continuation. The limits are 15 mm of position error, 0.1 rad of orientation error and 8 percentage points of closure error. Report simulation ticks separately from inference time. The simulator waits for the model.

For a new run, point `--model` at the directory containing the twelve [verified files](policy/RUA/qwen-files.json). Replay regenerates the inputs, validates their hashes, reuses the saved replies and repeats the physics without loading weights.

```bash
mkdir -p runs
python -m integrations.robodojo.revise --model "$MODEL" --out runs/revise.json
python -m integrations.robodojo.revise --replay --out runs/revise.json
```

### Mid-motion changes with generated programs

[All 24 episodes](../../results/robodojo/revise.json) at [55ffc92](https://github.com/mengwEX/rcl/commit/55ffc92f5260e1a59aebd73cbef3dacfc10a0c19) passed. The model wrote both programs in every episode. All eight trios had matching prefixes. The change arrived before the next simulation step, including inside an eight-step action chunk. There were 702 steps in total, 480 after the instruction changed.

| New request | Passed | Largest position error after change, mm |
| --- | ---: | ---: |
| Wait 800 ms | 8/8 | 0.01493 |
| Reverse | 8/8 | 0.13784 |
| Switch arm | 8/8 | 0.18700 |

The median generation took **14.76 s** on CPU. The 95th percentile was 17.19 s (nearest rank over 48 calls). The 40 ms control interval is simulated time. These results do not establish real-time response, handling of an emergency stop or object manipulation. Use `python -m integrations.robodojo.revise --replay` for the recorded exercise.

## Which position does “from there” mean?

In the [starting point experiment](origins.py) a scripted opening fixes the motion before each change. The local model chooses every continuation. Each of the eight cuts above gets three different requests. Return the active tool to its start, finish 25 mm from that start, or move 25 mm from the current reading. The last two use the same direction. A prefix must match across all nine combinations of request and view at that cut, including the opening input, measured motion, commands and new camera frame.

| View | Information added to the usual observation |
| --- | --- |
| `current` | None. The agent can still see its previous program and the interruption. |
| `coordinates` | The measured position at the beginning of the interrupted group, in world mm. The agent can use `reach_mm(x,y,z)`. |
| `references` | The same coordinates and local point names for `reach(id)` and `offset_mm(id,dx,dy,dz)`. |

The [experimental view](origin_view.py) keeps a measured point per moving tool. It starts a new record for each group, including a second group in the same program. It discards the previous reference on a new instruction, a missing head view or an episode reset. A new interruption with valid inputs can publish a new point. The base deployment keeps the current view. These local points use the existing [compact vocabulary](../../docs/COMPACT.md).

One request at the cut must produce a single 800 ms translation of the requested tool. Compute the target from the measured start or the cut reading, separately from the language compiler. Check each of the 20 issued references for both arms against linear interpolation within 0.2 mm, 0.00001 rad and 0.001 percentage points. This distinguishes a small reference error from physical tolerance. Also check every reading against the requested path with the same physical limits as above. Count each view over the same 24 requests. Report the eight current-position controls separately. These are independent development trials. They cannot measure grasp success or physical safety.

```bash
python -m integrations.robodojo.origins --model "$MODEL" --out runs/origins.json
python -m integrations.robodojo.origins --replay --out runs/origins.json
```

### Results for interrupted translations

The [72 continuations](../../results/robodojo/origins.json) used Qwen3-VL-4B-Instruct on CPU. Every cut had nine matched prefixes. All 72 continuations used exactly one model request. Each cell counts eight requests.

| View | Back to start | Offset from start | Offset from here | Total |
| --- | ---: | ---: | ---: | ---: |
| `current` | 0 | 0 | 8 | 8/24 |
| `coordinates` | 0 | 0 | 8 | 8/24 |
| `references` | 2 | 0 | 8 | 10/24 |

For all 24 start-relative offsets the model generated `move_mm` from the current reading. Even the two new successes used literal `reach_mm` coordinates. No reply in `references` actually called `reach(id)` or `offset_mm`. The extra presentation helped on two returns and lost no earlier passes, but this run cannot attribute the difference to invoking a named point. The most useful counterexample is a request pair with the same camera frame, direction and distance and different origins. An apparently reasonable 25 mm motion can answer the wrong question. Median model times were 13.47, 14.43 and 15.58 s respectively. The 40 ms simulation clock pauses during generation.

## Does an explicit origin help?

[Eight different openings](anchors.py) use each arm in both English and Chinese. Two cuts per opening and three continuation goals give 48 requests. Offsets of 20, 30, 35 and 40 mm cover all six directions. For each cut, all twelve continuations must start with the same observed motion and pixels. Apply the earlier path checks unchanged.

| View | Named coordinates and `offset_mm` | [`move_from_mm`](../../docs/COMPACT.md#a-displacement-from-a-named-point) | Worked examples |
| --- | --- | --- | --- |
| `references` | Yes | | |
| `examples` | Yes | | Yes |
| `directional` | Yes | Yes | |
| `combined` | Yes | Yes | Yes |

The [view generator](anchor_view.py) receives the same measured start in all four views. Examples always contrast return, 12 mm forward of the start, and 12 mm forward from here. They use the active tool identified from the interrupted group. They never choose a direction, distance or origin from the new request. Switching the directional form on adds the signature and its explanation. The worked start-relative example then uses that signature.

Report the three goal counts and strict 48-request totals per view. Count paired gains and losses from adding the directional form with and without examples. Also count actual use of the new call. Keep current-position losses visible. An optional form stays experimental if it fails to increase start-relative offset successes or loses current-position controls in either comparison. The separate X5 deployment remains unchanged.

```bash
python -m integrations.robodojo.anchors --model "$MODEL" --out runs/anchors.json
python -m integrations.robodojo.anchors --replay --out runs/anchors.json
```

## Separate imitation control

The original [experiment plan](PROTOCOL.md) and [policy documentation](policy/RCL/README.md) describe the control. It tests how much detail a short RCL program can preserve. The motion predictor uses 96×72 head RGB, causal proprioception and language features. It outputs one endpoint and hierarchical midpoint corrections. An equal-parameter network with a dense output head supplies a comparison. Each had 2,177,920 parameters and trained for 40 epochs on one RTX 5070 with seed 0 and batch size 512. [Training logs](../../results/robodojo/training/) · [Data manifest](policy/RCL/data_manifest.json)

The 3,500 public demonstrations span 35 tasks and 1,856,102 frames. Per task, episodes 00–79 trained the model, 80–89 selected the checkpoint, and 90–99 provided 350 held-out episodes. On each non-overlapping 320 ms window the policy sees the recorded history, then predicts eight commands. [22,974 test windows](../../results/robodojo/offline/summary.csv), both arms, 367,584 arm samples. All errors refer to recorded **commands**.

| Method | Mean mm | Mean ° | Mean opening error, percentage points |
| --- | ---: | ---: | ---: |
| Hold last observation | 18.472 | 3.987 | 2.978 |
| Constant velocity | 12.857 | 2.365 | 2.292 |
| Dense output | 4.029 | 0.926 | 0.876 |
| Hierarchical output | 3.996 | 0.928 | 0.881 |
| One straight segment | 7.035 | 1.441 | 1.503 |
| Compiled RCL | 4.055 | 0.942 | 0.898 |

The [compressor](policy/RCL/motion.py) minimizes the number of synchronized groups over the predicted 8-tick path. It tests every intermediate sample for both tools. The [result](../../results/robodojo/offline/manifest.json) used 3.415 groups on average, a 57.3% reduction. Text bytes fell by 56.6%. Maximum deviations from the **predicted** samples after compiling the actual source were 1.999 mm, 1.000° and 2.000 percentage points rounded up, with zero threshold violations. This supports compact representation. The comparison with the dense head establishes no accuracy advantage. Teacher-forced predictions do not measure closed-loop success.

### Physical control check

One [midpoint program](../../results/robodojo/offline/midpoints.jsonl.gz) per held-out episode, on an empty X5 rig, zero initial velocity, 10 physics steps per reference. Two measured positions within 15 mm and angles within 0.1 rad are required. Full pass adds a maximum opening error of 8 percentage points on both grippers. Distances below are relative to the issued command.

| Independent physics | Pose passed | Full passed | Final mean mm |
| --- | ---: | ---: | ---: |
| [MuJoCo](../../results/robodojo/mujoco/summary.json) | 349/350 | 272/350 | 0.406 |
| [Isaac Sim](../../results/robodojo/isaac/summary.json) | 349/350 | 259/350 | 0.337 |

Both missed the pose from episode 1894. All gripper misses fell among the 90 windows whose final command exceeded the physical stop by more than 8 percentage points of command range. The command and physical ranges differ. See the separate [calibration and controller experiments](../rua/README.md). The rig is unloaded, without task objects or official layouts. This test cannot demonstrate task completion or real-world safety.

### Reproduce the checks

The first command uses only Python 3.10+. The rest require the geometry-only setup above. The audit recomputes weighted mean errors, verifies checkpoint selection, merges matching input records, recompiles every midpoint and rescores the raw feedback. It cannot recreate all window predictions without the original data and weights.

```bash
python3 -m integrations.robodojo.audit --offline-only
.venv-rua/bin/python -m integrations.robodojo.audit --inputs runs/midpoints.jsonl
.venv-rua/bin/python -m integrations.robodojo.tracking --backend mujoco --inputs runs/midpoints.jsonl --raw .external/rua --dojo .external/rua --out runs/mj
.venv-rua/bin/python -m integrations.rua.calibration --backend mujoco --raw .external/rua --dojo .external/rua --out runs/sweep.json
.venv-rua/bin/python -m integrations.rua.pointing --root runs/reach
.venv-rua/bin/python -m integrations.rua.pointing --settling --root runs/reach
```

For camera-free Isaac use a configured simulator Python from the repository root. Set `RCL_DOJO` to the absolute full checkout with the matching `Assets` directory and Isaac Lab. Confirm the `RCL_TRACKING_COMPLETE`, `RCL_SWEEP_COMPLETE` or `RCL_POINTING_COMPLETE` marker after each process.

```bash
python -m integrations.robodojo.tracking --backend isaac --inputs runs/midpoints.jsonl --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --out runs/isaac
python -m integrations.rua.calibration --backend isaac --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --out runs/sweep-isaac.json
python -m integrations.rua.pointing --backend isaac --raw "$RCL_DOJO" --dojo "$RCL_DOJO" --settling --root runs/reach
```

For complete offline inference use a separate environment. The [release](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1) contains only our small control checkpoints and configurations, the RCL wheel and recorded study images. Data preparation downloads public demonstration files separately. Use new output directories. The [policy guide](policy/RCL/README.md) also documents training from scratch.

```bash
bash scripts/setup-dojo.sh --control
source .venv-dojo/bin/activate
P=.external/RoboDojo/XPolicyLab/policy/RCL
bash "$P/download_checkpoint.sh" --with-dense
bash "$P/process_data.sh" RoboDojo study arx_x5 ee 100
python -m integrations.robodojo.offline --data "$P/data/RoboDojo-study-arx_x5-ee" --model "$P/checkpoints/RoboDojo-rcl1-arx_x5-ee-0" --baseline "$P/checkpoints/RoboDojo-dense-arx_x5-ee-0" --split test --out runs/offline
```

The software and measurements have separate [attribution notes](NOTICE). Raw video, simulator software, geometry and third-party model weights are obtained from their respective upstream projects.
