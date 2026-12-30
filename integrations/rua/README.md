# How RUA uses RCL

**English** · [简体中文](README.zh-CN.md) · [Language](../../docs/COMPACT.md) · [Experiment plan](PROTOCOL.md) · [Results](../../results/rua/) · [RoboDojo adapter](../robodojo/README.md)

RUA is the operator. It reads observations, chooses actions, writes RCL, inspects receipts and decides what to try next. RCL supplies the language and checks. The robot implements the motion and provides feedback. We used a locally hosted [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) as a reproducible example operator. It generated the actual programs in these experiments. The core has no model dependency.

[![RUA follows a moved blue inspection point in MuJoCo](../../media/rua.gif)](../../media/rua.mp4)

The [30-second replay](../../media/rua.mp4) uses measured joints, the original camera and model output from seeds 102, 103 and 174. It includes one failed case. Pauses are for reading. The on-screen clock measures simulated time.

## What improved

[Contact and navigation](contact/README.md) extends the pointing experiments to loaded motion, support, release, travel and memory. Compare real operator programs on matched simulator resets and inspect the device checks behind each step.

**80 paired scenes, 240 complete episodes.** We froze the three interfaces [before testing](https://github.com/mengwEX/rcl/commit/555376a). Every group received identical initial pixels, measurements and instructions. Each episode allowed three generations of at most 144 output tokens including EOS. The operator saw earlier raw programs and motion receipts from that episode. It received no benchmark score or hidden goal. Greedy BF16 generation used an RTX 5070. [Per-turn evidence](../../results/rua/holdout.jsonl.gz) · [Tables](../../results/rua/summary.csv) · [Pairing](../../results/rua/paired.json)

| Interface shown to the operator | First preflight accepted | First task pass | Final task pass | Generations | Output tokens per episode | Generation seconds per episode |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Standard RCL plus complete examples | 75 | 40 | 61 | 144 | 104.68 | 3.63 |
| Compact without showing the offset call | 75 | 37 | 61 | 146 | 42.81 | 1.66 |
| Compact including `offset_mm` | 79 | 55 | 78 | 109 | 30.03 | 1.18 |

The full card gained 17 cases and lost none relative to the standard card. It used 71.3% fewer output tokens and 24.3% fewer generations. Shortening the spelling alone mainly cut token cost. The point-relative operation removed a common source of arithmetic errors. The compiler was identical in both compact groups. The short card did not induce spontaneous use of `offset_mm`. These are comparisons of syntax **and its presentation**, including examples. Wall times include local warm-up and contention.

| Family, 20 scenes each | Standard | Short | With offset |
| --- | ---: | ---: | ---: |
| One arm | 20 | 20 | 20 |
| Both arms | 20 | 20 | 20 |
| World XYZ offset from a named point | 2 | 2 | 18 |
| Marker moves after first dispatch | 19 | 19 | 20 |

The [inspection fixture](workcell.py) has two X5 arms and four colored markers. Opaque letters and colors are shuffled. RGB is the only association between letter and color. The public tree contains calibrated XYZ points, 270 mm above the tabletop. Each arm controls the origin of link6. A pass requires both tools within 15 mm and both closures within 8 percentage points, including parts requested to stay still. The shifted-marker case requires a second observation. Inspecting an unloaded point tests neither grasp nor contact. The offset-heavy distribution, calibration, one checkpoint and synthetic language limit generalization. No RoboDojo layout or leaderboard result is used.

In seeds **174 and 178** the requested coordinates were correct. The first reach missed by 20.59 and 24.50 mm. Even the last attempts missed by 16.92 and 20.48 mm. The host stopped the remaining gripper calls. Those episodes remain failures.

## The improvement cycle

We use simulation to improve the language, its explanations and the device contract. A human reviews changes to the implementation. Model weights remain fixed. The benchmark layout is outside this cycle.

1. Save request, observed capabilities, raw response, image hash, full check, receipts, measured state and a separate task outcome. On development seeds 0–23 the initial prompt produced 72 rejections, including 54 unit errors. Complete examples raised completion from 0 to 18/24 with unchanged canonical grammar.
2. Test one general idea at a time. The first compact parser required dots. It failed on valid calls separated by newlines. [Paired development responses](../../results/rua/development.json) were identical on the first turn. Accepting newlines only at complete outer group boundaries preserved all 24 valid programs, admitted 21 more and kept three malformed programs rejected. Nineteen additional first responses completed the goal. Later inputs naturally change after dispatch.
3. Log regressions as well as gains. [`regression.py`](regression.py) checks the initial images, observation, instruction, model, original text, accepted IR and physical outcome. It rejects a changed meaning or a lost episode. Use `--pair before.jsonl.gz after.jsonl.gz` on paired *development* records with the same schema.
4. Freeze the checkpoint, prompt, controller, budgets and comparison rule before new cases. Report every case and leave all earlier scores intact. Use fresh seeds for the next round. The [protocol](PROTOCOL.md) gives each split and hypothesis. This is an evaluation and revision workflow, with no automatic promotion to a robot.

## Humanoids and intent

Try the [live vision client](../../docs/VISION.md) with a sentence, a camera snapshot and the same RCL tools a human uses. A [bounded search](../../docs/RSI.md#which-errors-justify-a-second-draft) selected `SYNTAX` for a second draft. That rule completed 96 of 192 new motions, up from 89. It missed the improvement requirement on H1 and stays experimental.

In the [humanoid recursive self-improvement study](../../docs/RSI.md), two automated proposals regressed eight and one previously correct instructions. A separate timing note gained six passes in development but fell from 179 to 173 on 192 fresh instructions. Diagnostic feedback fixed eight repairs while losing three. We kept the original guide and optional diagnostics. [17-second comparison](../../media/timing.mp4)

| Experiment | Observation | Decision |
| --- | --- | --- |
| [32 gestures written from H1Hand RGB](../../results/rua/gestures.csv) | The same compact source passed 30/32 on H1Hand and 30/32 on G1. Both missed two English lift directions. All 16 Chinese cases passed on both. | Derive omitted times from local capabilities. Total time was 3.6 vs 4.8 seconds. Copying H1Hand timings to G1 failed preflight 32 times. A common explicit 2 s finger time also worked on both. H1 rejected the missing finger before motion. |
| [48 synthetic reviews](../../results/rua/review.csv) | Ordinary KEEP-or-edit passed 28. Adding the structured preview passed 22. Both missed 12/12 injected wrong fingers. | Keep previews optional for inspection. An accepted program can still request the wrong part. |
| [192 new synthetic drafts](../../results/rua/agreement.csv) | Plain review accepted 50/96 incorrect drafts. A separate transcription of the instruction plus `compare` accepted 0/96 incorrect and 96/96 correct drafts. Output cost rose from 8.8 to 30.2 tokens per review. | Record comparison evidence. The synthetic fault frequency and simplicity overstate its real-world value. Separate model calls can share errors. |
| [120 paired H1Hand instructions](../../results/rua/grouping.csv) | `parallel(a,b)` passed 111, experimental `a & b` passed 118. Both passed all 60 simultaneous requests. Infix gained nine serial cases but regressed two and saved only 0.54% of tokens. | Keep `parallel`. The alternative failed the predeclared no-regression and 5% token-saving criteria. `&` is absent from released RCL. |

The humanoid studies run HumanoidBench Stand to the end after valid, completed actions. They require matching the requested actions and passing the control and standing checks. The review trials additionally simulate the reviewed programs to evaluate possible rewrites. `compare` itself never dispatches. The historical [2,900 scripted episodes](../../docs/EVALUATION.md) form a separate experiment.

## Full action names and timing

The [XPolicyLab bridge](../robodojo/bridge.py) runs on the independent cell with a real image and two active environment IDs in reverse order. It feeds only the public observation to the model. Eight development instructions yielded 1/8, 6/8 and 8/8 with strict grouping, as we added full signatures and made timing explicit. The first two logs scored endpoints only (2/8 and 8/8). Replaying them also checks the stricter rule.

On [96 fresh instructions](../../results/rua/addressing.csv), every task contained a translation. Bare method descriptions produced 96 syntax rejections. The revised catalog and instruction card yielded 95 valid programs, 92 endpoint passes and **91 strict passes**. Three programs translated twice, one inserted an extra wait, and one tried to put a single action in a parallel group. The strict measure checks prescribed groups and exact values. It can penalize other physically acceptable approaches.

Independent transcription without seeing the draft blocked all five faulty programs but also **35 of 91 correct programs**. It often serialized simultaneous requests. A different model-generated program alone is a poor reason to block dispatch. Use `compare` with a trusted reference when one exists. [Raw records](../../results/rua/addressing.jsonl.gz)

## A point and a pose have different contracts

- **Calibrate closure.** The X5 command range permits −10 to 44 mm while the physical slide range is 0 to 44 mm. Using physical travel reduced mean error in percentage points from 9.03 to 0.64 in [MuJoCo](../../results/rua/sweep-mujoco.json) and 9.05 to 0.70 in [Isaac Sim](../../results/rua/sweep-isaac.json). Both went from 9 to 21 of 21 paired jaw settings within 8 points. We retained the original [control-study scale](../robodojo/PROTOCOL.md).
- **Check wrist drift.** Lowering the IK orientation weight only for unloaded point goals raised the 15 mm success count from 91 to 120 in [MuJoCo](../../results/rua/pointing-mujoco.csv), and from 81 to 103 in [Isaac Sim](../../results/rua/pointing-isaac.csv), across the same 120 new targets. Maximum drift was about 31°. The two engines have different actuator and velocity-limit implementations.
- **Settle within the deadline.** On another 120 targets, reserve up to two 40 ms feedback ticks inside the same 800 ms tracked reach. Combined with the point-only setting both engines achieved 120/120. Mean endpoint errors were 0.17 and 0.38 mm. Adding a 5° drift requirement left 102/120 in each. [MuJoCo factorial](../../results/rua/settling-mujoco.csv) · [Isaac factorial](../../results/rua/settling-isaac.csv)
- **Return to the operator.** On [96 more offset-only cases](../../results/rua/transfer.csv), the frozen operator wrote [identical first responses](../../results/rua/transfer.json) in both conditions. The original driver passed 88, the optional `Bench(..., point_only=True)` passed 96 in a single turn. Requiring wrist drift ≤ 5° reversed the comparison to **88 vs 76**. The setting stays opt-in. Specify `pose` and measure both tolerances whenever orientation matters. These new cases never replace the original comparison.

## Reproduce

For a new generation run on the same inputs, download the [RGB bundle](https://github.com/mengwEX/rcl/releases/download/v0.2.1-alpha.1/rua-rgb.tar.gz) and run `.venv-rua/bin/python -m integrations.rua.images rua-rgb.tar.gz --restore runs/observations` after setup. This restores 432 camera and observation pairs for `targeting`, `call-examples` and `retry` to a new directory without model answers or reference programs.

From the repository root on x86_64 Linux or WSL, the first two commands below use only Python 3.10+. The remaining commands use a Python 3.11 environment with CPU MuJoCo and a hash-checked robot-only download of approximately 8.8 MB. Add `--pixels` only for byte-exact RGB comparison on a matching EGL renderer and font installation.

```bash
python3 -m integrations.rua.report
python3 -m integrations.rua.regression
bash scripts/setup-rua.sh
source .venv-rua/bin/activate
python -m integrations.rua.replay
python -m integrations.rua.replay --variant offset --seed 174
python -m integrations.rua.transfer --replay
python -m integrations.rua.render --out runs-preview.mp4
python -m integrations.rua.pointing --audit --backend mujoco
python -m integrations.rua.pointing --audit --backend isaac --settling
```

The [release](https://github.com/mengwEX/rcl/releases/tag/v0.2.1-alpha.1) includes `rua-rgb.tar.gz`. Use `python -m integrations.rua.images rua-rgb.tar.gz` to verify 1,109 unique PNGs against the recorded pixel hashes. `replay` also accepts `--stage initial`, `examples` or `lines`. Use [the historical parser](https://github.com/mengwEX/rcl/commit/b2d52a5) for the dot-only stage. `report` audits all 384 language episodes and 700 generations without changing results.

For the humanoid trials use a separate [HumanoidBench environment](../../docs/SIMULATION.md). The grouping and reviewer studies take a few minutes on CPU.

```bash
bash scripts/setup-sim.sh
.venv/bin/python -m integrations.rua.gestures replay
.venv/bin/python -m integrations.rua.review replay
.venv/bin/python -m integrations.rua.agreement replay --workers 4
.venv/bin/python -m integrations.rua.grouping replay --workers 4
```

To regenerate model outputs, use a suitable CUDA GPU. The following downloads the frozen upstream checkpoint, roughly 8.9 GB. Use a new directory for each run. Replaying recorded output and generating it again are separate checks. Hardware, numerical kernels and library versions can affect decoding.

```bash
bash scripts/setup-dojo.sh --agent
source .venv-rua/bin/activate
POLICY=.external/RoboDojo/XPolicyLab/policy/RUA
bash "$POLICY/download_checkpoint.sh"
MODEL="$POLICY/checkpoints/RoboDojo-qwen3vl-arx_x5-ee-0"
python -m integrations.rua.trials --raw .external/rua --dojo .external/rua --model "$MODEL" --out runs/fresh --split holdout --variant examples short offset --images
python -m integrations.rua.report --root runs/fresh-report --pack holdout runs/fresh
python -m integrations.rua.report --root runs/fresh-report --holdout-only --write
python -m integrations.rua.transfer --model "$MODEL" --root runs/new-transfer
python -m integrations.rua.addressing --replay
```

Run `bash scripts/setup-rua.sh` first for the independent workcell geometry. The [adapter setup](../robodojo/README.md) supplies XPolicyLab. The model-only alternative `bash scripts/setup-rua.sh --model` uses the same pinned weights via the model hub when `--model` is omitted. The `addressing` and `bridge` checks require XPolicyLab, even in playback. To regenerate humanoid records use `prepare` with `.venv/bin/python`, `generate --model "$MODEL"` with `.venv-rua/bin/python` and `score --root runs/your-report` with `.venv/bin/python` for the selected study. Use the same fresh `--folder` in all three commands. See the [controller reproduction commands](../robodojo/README.md) for Isaac Sim.
