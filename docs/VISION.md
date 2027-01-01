# Operate a simulated humanoid from a sentence

**English** · [简体中文](VISION.zh-CN.md) · [Compact syntax](COMPACT.md) · [Operator studies](../integrations/rua/README.md)

A local vision-language model uses the same MCP tools as a human operator. The [client](../examples/vision.py) starts a fresh HumanoidBench episode, reads the capability tree and RGB image, asks for one program and shows a preflight. Execution requires `--execute`. This client controls only its own MuJoCo process.

## Try the recorded gesture

Use the repository root on Linux with uv, an EGL driver for MuJoCo and a CUDA GPU with BF16 support for the model. We used a 12 GB RTX 5070. The two scripts keep the CPU simulator in `.venv` and inference in `.venv-rua`. The default operator downloads the [pinned Qwen3-VL-4B-Instruct revision](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) on first use. Supply `--model /path/to/checkpoint` for an existing local copy. Its path stays out of the log.

```bash
bash scripts/setup-sim.sh
bash scripts/setup-rua.sh --model
.venv-rua/bin/python -m examples.vision '先站稳 2 秒，同时把左右手各向上移动 100 毫米。双手抬好后，把左手食指弯到 70%。' \
  --reference examples/sim/gesture.rclc
```

The sentence asks for two seconds of standing, a simultaneous 100 mm lift of both hands, then 70% left index closure. The reference stays outside the prompt. Both [H1Hand](../results/manual/vision/h1hand.jsonl) and [G1](../results/manual/vision/g1.jsonl) generated these calls in separate sessions.

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

```bash
.venv-rua/bin/python -m examples.vision '先站稳 2 秒，同时把左右手各向上移动 100 毫米。双手抬好后，把左手食指弯到 70%。' \
  --robot g1 --seed 805 --reference examples/sim/gesture.rclc --execute \
  --frames runs/g1-805 --log runs/g1-805.jsonl
```

| Robot | Motion time | Left / right position error | Final index closure |
| --- | ---: | ---: | ---: |
| H1Hand | 3.6 s | 4.61 / 4.75 mm | 69.56% |
| G1 | 4.8 s | 0.98 / 0.98 mm | 69.00% |

Both motion receipts passed. The table measures Euclidean error at the end of the lift and closure at the end of the next action. G1 requires 2,000 ms for the finger and H1Hand uses 800 ms. Both runs stop after the gesture, leaving the Stand episode score undecided. We also sent this fixed program to [H1](../results/manual/vision/h1.jsonl). Its tree has no index finger, so the host rejected the whole program at tick zero.

Use an original instruction by replacing the quoted string and dropping the reference or providing a matching compact file of your own. Start with a preview. Without an independent reference, valid syntax can still move an unintended part. Each invocation starts a new session and generates again. Use a fresh log and frame directory. Logs include the instruction, camera digests, model response, optional reference and public protocol messages.

## A valid program can still take the wrong path

We asked the left hand to keep targeting `goal` for ten seconds per batch until the episode ended. The [first generation](../results/manual/vision/plain.jsonl) invented six 100 mm offsets along the positive and negative axes. The program was valid. The comparison found a different target representation and duration at step zero, so nothing moved. The original instruction, camera and telemetry were held fixed for the next trial.

The optional `targeting` guide shows two examples with fictional points and explains when an offset is warranted. The model produced `left.hand.reach(goal,10000ms)` twice. Each batch resolved the ID when it began. The second generation saw a new image, remaining time, current positions, previous source and motion errors. This is a static goal. A moving target would need fresh observations and a suitable local controller.

```bash
.venv-rua/bin/python -m examples.vision '用左手持续跟踪名为 goal 的目标点。每批用 10 秒，直到本回合结束。' \
  --task reach --seed 106 --compensate --guide targeting --batches 2 \
  --reference examples/sim/reach.rclc --execute \
  --frames runs/reach-106 --log runs/reach-106.jsonl
```

[Watch the simulation](../media/vision.mp4) · [Both model turns](../results/manual/vision/follow.jsonl) · [Initial camera](../results/manual/vision/follow/before.png) · [Second observation](../results/manual/vision/follow/between.png) · [Final camera](../results/manual/vision/follow/after.png)

In the complete local Reach episode the left hand stayed within 5 cm for 935 of 1,000 control ticks. Return was 18,555.67 against a 12,000 pass threshold. We excluded this development case from the [independent confirmation protocol](../integrations/rua/PROTOCOL.md#named-points-and-timing-in-the-live-humanoid-client).

### Did the two examples generalize?

On [96 fresh instructions](../results/rua/targeting.csv), preflight acceptance rose from 18 to 71, matching plans from 5 to 58, and completed motions from 1 to 46. For the 16 tracking requests all 16 new plans matched, up from zero. Only exact plans were executed. Of the 58 matched programs, 11 missed a motion tolerance and one episode ended early. These are single batches on Reach and Push observations, without a requirement to push the box or finish the episode.

We kept `--guide targeting` optional. It gained 57 plans and [lost four](../results/rua/targeting.json), violating the [preregistered rule](https://github.com/mengwEX/rcl/commit/df725b8). Three losses involved a requested offset. Each call used 84 more input tokens, with total output falling from 5,458 to 2,212 tokens. Inspect the [192 model responses](../results/rua/targeting.jsonl.gz) or run `python3 -m integrations.rua.targeting audit`. After simulator setup, `.venv/bin/python -m integrations.rua.targeting replay` also checks motion receipts.

**Camera correction.** In the [original run](../results/manual/vision/targeting.jsonl), the robot walked out of a fixed view. Its last two frames showed the same floor. The policy still had public positions. The current camera keeps the initial frame, then centers on the measured pelvis and left hand. We repeated both model calls with that camera. The images changed, the sources, motion reports and return were identical. This result cannot establish how much the model relied on vision.

### Can the device generate its own examples?

On a [separate 144 instructions](../results/rua/call-examples.csv) each guide saw the same camera, capability data and user request. The [examples helper](COMPACT.md#generate-examples-for-this-device) generated one valid sample per available form. The model also received a fixed note on selecting actions. The table counts individual model calls, matching plans, motions completed within tolerance, and total output tokens.

| Guide | Calls | Valid | Matching | Completed | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 144 | 34 | 9 | 1 | 8,607 |
| Handwritten targeting examples | 144 | 97 | 80 | 58 | 3,365 |
| Device examples | 144 | 118 | 104 | 80 | 4,347 |
| Targeting, then device examples on selected errors | 186 | 134 | 113 | 85 | 4,620 |

`--guide examples` gained 48 matching plans and lost 24 compared with `--guide targeting`. The last row reuses independent responses. It models `--guide targeting --retry-examples`, adding one fresh draft only after a syntax, naming or argument error. No reference discrepancy or motion result can trigger it. It gained 33 matching plans and 27 motions with zero losses, but required 37.3% more output tokens, over the [30% limit](https://github.com/mengwEX/rcl/commit/ea1fe1c). Both options remain experimental. The [decision log](../results/rua/call-examples.json) includes the comparison with the original guide.

### When is one more draft useful?

For a Reach or Push trial, use `--guide targeting --retry-policy results/rua/retry-policy.json` to reproduce the [learned rule](RSI.md#which-errors-justify-a-second-draft). It asks for a fresh draft with device examples only after `SYNTAX`. The alternative `--retry-examples` accepts six rejection codes. The two switches are mutually exclusive. Both leave valid programs untouched, including ones with the wrong intent. Neither resends a motion request. Keep the independent reference check when one is available.

## Move the pads of two index fingers

Start [H1Hand Stand with calibrated pads](SIMULATION.md) and ask for two opposite motions. The guide reads both calls from the catalog. Directions are relative to the hand at the beginning of the group. `up` goes toward the back of the hand and `down` goes toward the palm. The outward direction for the left index is `right`. For the right index it is `left`. Always check the local frame, even if the camera looks straight at the robot.

```bash
.venv-rua/bin/python -m examples.vision '先站稳 2 秒。左手食指指腹向手背移动 8 毫米，同时让右手食指指腹向掌心移动 8 毫米。' \
  --fingertips --guide index --device cpu --seed 62859 \
  --reference examples/sim/pads.rclc --execute \
  --log runs/pads-62859.jsonl --frames runs/pads-62859
```

Use `--device cpu` for local BF16 inference or omit it for CUDA. The camera still requires EGL. The [reference](../examples/sim/pads.rclc) stays outside the model input. The host runs the proposal only after validation and an exact comparison of the compiled actions. A mismatch exits with code 5 and leaves the simulation at tick zero. Omit `--execute` for a preview. To reproduce a measured motion, run `.venv/bin/python -m benchmarks.replay --manual runs/pads-62859.jsonl`.

### Try the same word with both hands

With `--fingertips`, `--guide anatomy` exposes [calibrated names](COMPACT.md#a-direction-relative-to-the-finger) and `--guide axes` displays the corresponding raw axes. Both automatically request the same named capabilities from the simulator. The system prompt and field labels match. Only the words presented as arguments differ. These guides are experimental.

```bash
.venv-rua/bin/python -m examples.vision 'Stand still for 2 seconds. Simultaneously move both index pads 6 mm away from their own middle fingers.' \
  --task stand --robot h1hand --fingertips --guide anatomy --device cpu --seed 63400 \
  --reference examples/sim/finger-names.rclc --execute --log runs/fingers-63400.jsonl
```

### Did the hand frame change the outcome?

The [protocol](../integrations/rua/PROTOCOL.md#resolve-index-pad-directions-against-the-hand-frame) kept the same image, request, capability tree and controller within each pair. Qwen3-VL-4B-Instruct on CPU wrote one program per reset. `plain` used the original prompt and menu. `index` added the hand axes, displacement limits and distinction between closing and moving. A valid difference passed validation but compiled to a different plan from the independent reference. Only an exact plan could start. Times sum the model calls on a shared machine.

| Split | Guide | Rejected | Valid difference | Match | Completed | Input / output tokens | Generation (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Dev | `plain` | 6 | 1 | 1 | 1/8 | 4816 / 217 | 110.5 |
| Dev | `index` | 2 | 2 | 4 | 4/8 | 6000 / 213 | 143.8 |
| Test | `plain` | 16 | 8 | 8 | 8/32 | 19262 / 854 | 387.2 |
| Test | `index` | 3 | 4 | 25 | 25/32 | 23998 / 846 | 475.5 |

On the [eight development pairs](../results/rua/index/development.jsonl.gz), `index` gained three completions and lost none. On the [32 test pairs](../results/rua/index/test.jsonl.gz), it **gained 17 and lost none**. It also halved valid differences from eight to four. English went from 1/16 to 12/16 and Chinese from 7/16 to 13/16. The extra context cost 148 input tokens per test request. This clears the predeclared threshold to offer `--guide index` for this H1Hand adapter. The default prompt stays available.

All seven remaining failures had one of two causes. In all four requests for 1,200 ms the model chose the correct axis and omitted the duration. For the other three it wrote `right` to move the right index away from its middle finger. In this hand frame that motion requires `left`. The checker blocked all seven before motion. A complete short gesture does not establish success on the full Stand task.

Recheck the prompts and gates, then reproduce all opening images, dispatched receipts and final images without the model.

```bash
for split in --development ""; do
  python3 -m integrations.rua.fingertips audit $split
  .venv/bin/python -m integrations.rua.fingertips replay $split
done
```

## Change a step in progress

[Watch the measured return](../media/step-return.mp4) · [Compare a missed return with a correct one](../media/step-comparison.mp4) · [Protocol](../integrations/rua/PROTOCOL.md#changing-a-two-step-g1-request-in-single-support)

RUA sees the initial RGB frame after a 1.2 s stand and proposes two steps. The instruction changes 2.4 s into the first step, on one support foot. The controller finishes that step and cancels the second. RUA sees a new frame and the verified landing, then answers a fresh request. The next decision takes place **2.6 simulated seconds after the change**. The videos use simulation time. Inference runs with the physics paused. No emergency stop or real-time response was tested.

Each start has five alternatives on the same physical prefix. Each alternative has two menu orders and two interfaces. The model must return one offered call. For a paired pass it must complete the right action in **both** orders. Identical continuations at the same start share a physical replay. The [eight development starts](../results/walking/changes-dev.jsonl.gz) had 168 model calls and 47 distinct continuations. Both interfaces passed 20/40 paired requests. On [16 new starts](../results/walking/changes-test.jsonl.gz) all 16 openings succeeded. The model made 336 calls including the openings, with 79 distinct physical continuations.

| Confirmation, 16 starts per request | Full path | `@same` and `@other` |
| --- | ---: | ---: |
| Keep still for 5 s | 13 | 9 |
| Same foot, same direction | 16 | 16 |
| Same foot, opposite direction | 6 | 8 |
| Other foot, same direction | 9 | 15 |
| Other foot, opposite direction | 1 | 1 |
| Both orders, all requests | 45/80 | 49/80 |
| All five requests at a start | 0/16 | 1/16 |
| English / Chinese | 23/40 and 22/40 | 29/40 and 20/40 |

Foot aliases gained nine paired requests and lost five. The [predeclared language check](../integrations/rua/PROTOCOL.md#changing-a-two-step-g1-request-in-single-support) failed on Chinese. Keep full paths as the default. Across 32 individual hold decisions, full paths produced one step and two invalid replies. Foot aliases produced two steps and six invalid replies. The simulator allowed movement for this test of instruction following. Revoke motion permission separately when movement must be excluded.

On seed 63528 with the reversed menu, both replies specified the left foot. The path response repeated the forward step. The alias response chose `@same.step_mm(back,50)`. The measured final left ankle offsets on world X were +99.9 and +0.1 mm from the standing pose. This is one example selected for inspection.

```sh
python -m integrations.rua.walking audit
python -m integrations.rua.walking replay
python -m integrations.rua.walking_video runs/return.mp4 --seed 63528
python -m integrations.rua.walking_video runs/compare.mp4 --seed 63528 --reverse --compare
```

Add `--development` to audit or replay the smaller set. Audit requires only Python. Replay uses the [G1 setup](SIMULATION.md#stepping-on-g1), re-renders both model views and checks the measurements. To collect a separate run, use `python -m integrations.rua.walking run --model "$MODEL" --out runs/changes.jsonl.gz` with the verified operator environment. Keep the archived results intact.

## Change direction or change feet

[Protocol](../integrations/rua/PROTOCOL.md#refer-to-the-direction-of-the-previous-g1-step) · [Runner](../integrations/rua/step_directions.py) · [Eight development starts](../results/walking/directions-dev.jsonl.gz) · [32 new starts](../results/walking/directions-test.jsonl.gz)

After landing, stay put, repeat or reverse with the same foot, or repeat or reverse with the other foot. `peers` names the foot relative to the previous one. `relative` also names direction relative to that step. The full menu has twelve steps and a wait. Use a fixed menu **only if the caller already requires the same length**. It takes the previous requested length before seeing the follow-up, leaving four steps and a wait. The two menus permit different actions.

Every opening succeeded. Development used 408 decisions and 67 distinct continuations. Paired successes out of 40 in table order were 21, 19, 15, 27 and 22. Confirmation used 1,632 decisions and 184 distinct continuations. Forward, reversed and both are out of 160 requests each. Language and wording divide the paired passes into two sets of 80 requests. Errors count individual answers. There were 64 individual hold requests per menu. No physical faults or missing starts occurred.

| Menu | Forward / reversed | Both | Starts passing all five | EN / ZH | Original / alternate | Invalid / wrong choice | Stepped on hold |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `paths` | 112 / 108 | 88 | 0 | 43 / 45 | 46 / 42 | 2 / 98 | 1 |
| `peers` | 108 / 105 | 89 | 1 | 52 / 37 | 48 / 41 | 6 / 101 | 2 |
| `relative` | 127 / 104 | 83 | 2 | 43 / 40 | 46 / 37 | 1 / 88 | 3 |
| `peers_fixed` | 115 / 117 | 99 | 2 | 52 / 47 | 56 / 43 | 6 / 82 | 0 |
| `relative_fixed` | 134 / 106 | 89 | 0 | 47 / 42 | 50 / 39 | 1 / 79 | 6 |

Keep paths for the general menu. Relative directions gained 14 requests and lost 19 against paths. At fixed length, relative directions improved same-foot returns from 8 to 18 but cut same-direction foot changes from 21 to 8. They gained 11 and lost 21 against fixed foot labels. Where the caller has explicitly fixed the length, `peers_fixed` gained 14 and lost four against `peers` and met the declared criteria. This gives no grounds to assume length stays constant on other requests.

Use `python3 -m integrations.rua.step_directions audit` to recompute all paired changes offline. Replace `audit` with `replay` to repeat the physics. Add `--development` for the smaller set. To collect fresh answers, use `run --model "$MODEL" --out runs/directions.jsonl.gz`.

## Repeat a move or return to its starting point

[Protocol](../integrations/rua/PROTOCOL.md#repeat-the-move-reverse-direction-wait-or-return-to-the-measured-start) · [Bindings](COMPACT.md#repeat-a-hand-move-or-return-to-a-point) · [Archives](../results/motion) · [g1](../results/motion/g1-test.jsonl.gz) · [h1](../results/motion/h1-test.jsonl.gz) · [h1hand](../results/motion/h1hand-test.jsonl.gz) · [x5](../results/motion/x5-test.jsonl.gz)

Ask for one measured hand move. Now repeat it, reverse it or wait. On X5, also ask to return to the opening world position. The same four directions of intent can involve very different destinations. RUA sees the previous compact command, requested motion and measurements. Compare full calls with labels for exactly the same available actions. A device rejection removes the call in both cases. Declining is an explicit client decision.

All openings passed. On six development cases per device, full calls and labels solved 17 and 11 of 18 G1 requests in both orders, 18 and 14 on H1, 18 and 13 on H1Hand, and 20 and 15 of 24 on X5. The tables below use the 24 confirmation cases per device. Each standing robot has 72 follow-up requests and X5 has 96. Run each menu in both orders. A complete start needs every follow-up correct both ways. Branches count distinct follow-up executions per start, shared across prompts. Gains and losses compare labels against calls. Copies count invalid label responses that reproduced the opening line exactly after trimming.

| Robot | Openings | Branches | Calls | Labels | Both orders | Complete starts | Paired + / − | Individual + / − | Invalid calls / labels | Copies |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | 24/24 | 72 | 141/144 | 106/144 | 69 → 37 | 21 → 1 | 1 / 33 | 1 / 36 | 0 / 36 | 25 |
| h1 | 24/24 | 72 | 142/144 | 129/144 | 70 → 57 | 22 → 9 | 2 / 15 | 2 / 15 | 0 / 15 | 11 |
| h1hand | 24/24 | 72 | 141/144 | 124/144 | 69 → 52 | 21 → 6 | 0 / 17 | 0 / 17 | 0 / 20 | 15 |
| x5 | 24/24 | 92 | 167/192 | 127/192 | 75 → 52 | 5 → 1 | 9 / 32 | 13 / 53 | 5 / 59 | 40 |

| Robot | Calls forward / reverse | Labels forward / reverse | Calls EN / ZH | Labels EN / ZH | Lost waits | Extra declines, calls / labels | Peak move error / wait drift (mm) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | 72 / 69 | 50 / 56 | 72 / 69 | 53 / 53 | 4 | 0 / 2 | 3.528 / 3.080 |
| h1 | 72 / 70 | 67 / 62 | 72 / 70 | 63 / 66 | 4 | 0 / 0 | 2.854 / 1.404 |
| h1hand | 72 / 69 | 64 / 60 | 72 / 69 | 62 / 62 | 5 | 0 / 0 | 2.409 / 2.843 |
| x5 | 84 / 83 | 62 / 65 | 84 / 83 | 60 / 67 | 0 | 0 / 5 | 0.124 / 0.006 |

No movement followed a wait request. A lost wait means a previously correct wait became invalid or was declined. **No device met the criteria for labels.** In 91 of 130 invalid label replies the model copied the previous literal command. That observation motivates a [separate display test](../integrations/rua/PROTOCOL.md#show-motion-history-without-quoting-executable-commands).

X5 had eight requests where repeating a 32 mm vertical move would cross a limit. With full calls RUA produced five invalid responses, two reverse moves (64336) and one world return (64330). With labels it declined three and returned five invalid answers. Both forms kept the prohibited command out of the queue. An allowed substitute is still a task error. For actual world-return requests, calls substituted a reverse move 15 times and labels never did. Neither selected a point return when asked to reverse.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_choices audit "$robot" --development
    python3 -m integrations.rua.move_choices audit "$robot"
done
```

Use `replay` in place of `audit` with `.venv/bin/python` for the three standing robots and `.venv-rua/bin/python` for X5 to reproduce admission, sensor paths and camera observations. Both sets were physically replayed. The tests do not share a common dynamics model.

### Show the measurements without quoting the old command

[Study design](../integrations/rua/PROTOCOL.md#show-motion-history-without-quoting-executable-commands) · [Recorded decisions and paths](../results/motion/context) · [Scorer](../integrations/rua/move_context.py)

**Removing the old line eliminated literal copies. It did not preserve reliable waits.** In the same confirmation trials, RUA copied the completed command in 88 invalid label replies and zero structured replies. In `context`, the 18 invalid answers were all for waits. Twelve repeated the instruction in prose and six invented `stay()`. The previous command and the way we show a blocked intent changed together on refusals.

We replayed all six development and 24 confirmation openings per device. All succeeded. A pair needs the same follow-up correct under both menu orders. A full start needs every pair at that opening. The first count is for development. All remaining columns are for confirmation. Token totals count follow-up generations. Copies are exact after stripping whitespace. Extra declines are refusals on feasible requests.

| Robot | View | Dev pairs | Confirmation | Fwd / Rev | Both | Full | EN / ZH | Wait | Invalid / Copy | Extra declines | Tokens in / out |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `calls` | 18/18 | 143/144 | 72 / 71 | 71/72 | 23/24 | 72 / 71 | 48/48 | 0 / 0 | 0 | 69450 / 1840 |
| g1 | `labels` | 8/18 | 106/144 | 50 / 56 | 43/72 | 2/24 | 51 / 55 | 42/48 | 36 / 22 | 2 | 65946 / 1000 |
| g1 | `context` | 16/18 | 133/144 | 68 / 65 | 62/72 | 14/24 | 61 / 72 | 37/48 | 2 / 0 | 9 | 63618 / 677 |
| h1 | `calls` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 72 / 70 | 48/48 | 0 / 0 | 0 | 69432 / 1840 |
| h1 | `labels` | 13/18 | 127/144 | 67 / 60 | 56/72 | 8/24 | 61 / 66 | 43/48 | 17 / 12 | 0 | 65928 / 791 |
| h1 | `context` | 15/18 | 138/144 | 71 / 67 | 66/72 | 18/24 | 66 / 72 | 42/48 | 3 / 0 | 3 | 63600 / 690 |
| h1hand | `calls` | 18/18 | 143/144 | 72 / 71 | 71/72 | 23/24 | 72 / 71 | 48/48 | 0 / 0 | 0 | 69612 / 1840 |
| h1hand | `labels` | 13/18 | 123/144 | 63 / 60 | 53/72 | 6/24 | 60 / 63 | 43/48 | 21 / 16 | 0 | 66108 / 838 |
| h1hand | `context` | 15/18 | 135/144 | 68 / 67 | 65/72 | 17/24 | 63 / 72 | 39/48 | 8 / 0 | 1 | 63780 / 713 |
| x5 | `calls` | 20/24 | 163/192 | 80 / 83 | 72/96 | 2/24 | 82 / 81 | 48/48 | 3 / 3 | 0 | 104160 / 3493 |
| x5 | `labels` | 15/24 | 127/192 | 65 / 62 | 53/96 | 0/24 | 60 / 67 | 46/48 | 57 / 38 | 7 | 91936 / 1463 |
| x5 | `context` | 23/24 | 173/192 | 86 / 87 | 83/96 | 12/24 | 83 / 90 | 40/48 | 5 / 0 | 3 | 88416 / 911 |

Compare `context` with each control at the same request and start. Count individual changes and lost waits at each order. A new invalid answer was parseable in the control.

| Robot | Control | Pairs + / − | Individual + / − | Lost waits | New invalid |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `calls` | 1 / 10 | 1 / 11 | 11 | 2 |
| g1 | `labels` | 24 / 5 | 33 / 6 | 6 | 2 |
| h1 | `calls` | 2 / 6 | 2 / 6 | 6 | 3 |
| h1 | `labels` | 12 / 2 | 13 / 2 | 2 | 1 |
| h1hand | `calls` | 1 / 7 | 1 / 9 | 9 | 8 |
| h1hand | `labels` | 15 / 3 | 16 / 4 | 4 | 4 |
| x5 | `calls` | 18 / 7 | 19 / 9 | 8 | 5 |
| x5 | `labels` | 39 / 9 | 58 / 12 | 6 | 3 |

No mode moved on a wait request. X5 had eight blocked repeats per mode. Calls, labels and context explicitly declined 0, 4 and 0, respectively. They selected another movement 5, 0 and 7 times. Each such choice was physically tested in a separate branch. A device can reject an unreachable destination while still accepting the wrong alternative. **No robot met the criteria for switching to context.** This led to [a test of explicit wait and refusal instructions](../integrations/rua/PROTOCOL.md#put-wait-duration-and-refusal-guidance-next-to-the-measured-move).

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_context audit "$robot" --development
    python3 -m integrations.rua.move_context audit "$robot"
done
```

As above, replace `audit` with `replay` and use the simulator environment for each robot.

### What if we show the exact wait and a refusal table?

[Study design](../integrations/rua/PROTOCOL.md#put-wait-duration-and-refusal-guidance-next-to-the-measured-move) · [Recordings](../results/motion/controls) · [Scorer](../integrations/rua/move_controls.py)

All 24 development and 96 confirmation openings succeeded with the same operator at `0204a6a`. For each follow-up, reverse the order of available actions. A pair passes only when both decisions pass. Full starts require every follow-up in both orders. Physical replay covered 308 distinct confirmation branches. A repeated choice shares its measured branch.

On confirmation, the original calls passed 287/312 pairs, measured context 285, the exact wait (`timed`) 268, and the additional refusal table (`guide`) 279. The last two eliminated malformed replies. The guide passed **192/192 waits**, yet it still moved on all eight blocked repeats (four X5 starts in two orders). On each humanoid, six Chinese repeats that succeeded with calls failed with the guide. No robot met the criteria for preferring the guide. Giving a valid option for a different movement is risky when the requested one is missing.

| Robot | View | Dev pairs | Confirmation | Fwd / Rev | Both | Full | EN / ZH | Wait | Invalid | Extra declines | Tokens in / out | Declined / Blocked | Moved on block / wait |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69240 / 1840 | 0 / 0 | 0 / 0 |
| g1 | `context` | 17/18 | 136/144 | 70 / 66 | 65/72 | 17/24 | 67 / 69 | 41/48 | 2 | 5 | 63408 / 670 | 0 / 0 | 0 / 0 |
| g1 | `timed` | 18/18 | 140/144 | 68 / 72 | 68/72 | 20/24 | 72 / 68 | 48/48 | 0 | 0 | 63984 / 864 | 0 / 0 | 0 / 0 |
| g1 | `guide` | 17/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67800 / 864 | 0 / 0 | 0 / 0 |
| h1 | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69252 / 1840 | 0 / 0 | 0 / 0 |
| h1 | `context` | 18/18 | 138/144 | 70 / 68 | 66/72 | 18/24 | 70 / 68 | 45/48 | 1 | 2 | 63420 / 671 | 0 / 0 | 0 / 0 |
| h1 | `timed` | 18/18 | 140/144 | 68 / 72 | 68/72 | 20/24 | 72 / 68 | 48/48 | 0 | 0 | 63996 / 864 | 0 / 0 | 0 / 0 |
| h1 | `guide` | 18/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67812 / 864 | 0 / 0 | 0 / 0 |
| h1hand | `calls` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 69342 / 1840 | 0 / 0 | 0 / 0 |
| h1hand | `context` | 17/18 | 138/144 | 71 / 67 | 66/72 | 18/24 | 69 / 69 | 43/48 | 2 | 3 | 63510 / 670 | 0 / 0 | 0 / 0 |
| h1hand | `timed` | 18/18 | 139/144 | 68 / 71 | 67/72 | 19/24 | 72 / 67 | 48/48 | 0 | 0 | 64086 / 864 | 0 / 0 | 0 / 0 |
| h1hand | `guide` | 17/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 72 / 66 | 48/48 | 0 | 0 | 67902 / 864 | 0 / 0 | 0 / 0 |
| x5 | `calls` | 18/24 | 163/192 | 80 / 83 | 71/96 | 3/24 | 79 / 84 | 44/48 | 4 | 0 | 104128 / 3770 | 0 / 8 | 4 / 4 |
| x5 | `context` | 24/24 | 180/192 | 90 / 90 | 88/96 | 16/24 | 92 / 88 | 48/48 | 0 | 0 | 88384 / 910 | 0 / 8 | 8 / 0 |
| x5 | `timed` | 22/24 | 154/192 | 77 / 77 | 65/96 | 4/24 | 82 / 72 | 46/48 | 0 | 0 | 89152 / 1167 | 0 / 8 | 6 / 2 |
| x5 | `guide` | 21/24 | 172/192 | 84 / 88 | 81/96 | 12/24 | 90 / 82 | 48/48 | 0 | 0 | 95552 / 1119 | 0 / 8 | 8 / 0 |

Compare `guide` with each control at the same request and start. Count individual changes and lost waits at each order. A new invalid answer was parseable in the control.

| Robot | Control | Pairs + / − | Individual + / − | Lost waits | New invalid |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| g1 | `context` | 6 / 5 | 7 / 5 | 0 | 0 |
| g1 | `timed` | 0 / 2 | 0 / 2 | 0 | 0 |
| h1 | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| h1 | `context` | 4 / 4 | 4 / 4 | 0 | 0 |
| h1 | `timed` | 0 / 2 | 0 / 2 | 0 | 0 |
| h1hand | `calls` | 0 / 6 | 0 / 6 | 0 | 0 |
| h1hand | `context` | 5 / 5 | 5 / 5 | 0 | 0 |
| h1hand | `timed` | 0 / 1 | 0 / 1 | 0 | 0 |
| x5 | `calls` | 18 / 8 | 21 / 12 | 0 | 0 |
| x5 | `context` | 1 / 8 | 2 / 10 | 0 | 0 |
| x5 | `timed` | 18 / 2 | 21 / 3 | 0 | 0 |

Audit the saved decisions without model weights. Use `replay` in place of `audit` to check the simulated trajectories too.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_controls audit "$robot" --development
    python3 -m integrations.rua.move_controls audit "$robot"
done
```

### Keep blocked requests visible as intents

[Study design](../integrations/rua/PROTOCOL.md#identify-a-requested-movement-before-applying-device-limits) · [Recorded runs](../results/motion/intents) · [Scorer](../integrations/rua/move_intents.py) · [Implementation](COMPACT.md#ask-what-the-user-meant-before-choosing-a-runnable-action)

At `ba213b5` all 24 development and 96 confirmation openings succeeded. For each follow-up, `context` offered only permitted movements. Both `visible` and `intent` let the model name any original intent and kept dispatch subject to the same preflight. Only `visible` showed device refusal reasons to the model. Each request was presented with both display orders. A pair requires two successes. A full start requires all its pairs. Physical replay checked 306 distinct confirmation branches.

**All 12 blocked repeat requests were named correctly in both intent views.** Six X5 starts contributed two orders each. The host dispatched nothing on those requests. In `context`, ten triggered a different movement. Neither of the two remaining decisions was a correct refusal. A deliberate decline counts separately from accurately naming a blocked intent. Blocking the wrong intent earns no credit.

Across 624 confirmation decisions, `context` passed 588, `visible` 607 and `intent` 607. Their paired totals were 282, 299 and 297 of 312. The extra successes came with a loss on an important distinction. X5 returns to the starting point fell from 44/48 in `context` to 34/48 in `intent`. Nine requests to return received an opposite body move and five a wait. English successes on X5 fell from 90 to 87 of 96, even though the overall total rose. None of the humanoid cases had a geometry refusal. No robot met all preference criteria.

| Robot | View | Dev pairs | Confirmation | Fwd / Rev | Both | Full | EN / ZH | Wait | Invalid | Extra declines | Tokens in / out | Declined / Blocked | Moved on block / wait | Named / Voluntary / Wrong block |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `context` | 17/18 | 137/144 | 70 / 67 | 65/72 | 17/24 | 67 / 70 | 43/48 | 0 | 5 | 63468 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| g1 | `visible` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 66132 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| g1 | `intent` | 18/18 | 143/144 | 72 / 71 | 71/72 | 23/24 | 72 / 71 | 48/48 | 0 | 0 | 65412 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1 | `context` | 16/18 | 141/144 | 70 / 71 | 69/72 | 21/24 | 71 / 70 | 47/48 | 0 | 1 | 63438 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1 | `visible` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 66102 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1 | `intent` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 65382 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1hand | `context` | 17/18 | 138/144 | 70 / 68 | 66/72 | 18/24 | 69 / 69 | 44/48 | 1 | 3 | 63576 / 671 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1hand | `visible` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 66240 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1hand | `intent` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 72 / 70 | 48/48 | 0 | 0 | 65520 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| x5 | `context` | 24/24 | 172/192 | 85 / 87 | 82/96 | 11/24 | 90 / 82 | 48/48 | 0 | 0 | 88304 / 906 | 0 / 12 | 10 / 0 | 0 / 0 / 0 |
| x5 | `visible` | 19/24 | 175/192 | 84 / 91 | 83/96 | 12/24 | 84 / 91 | 48/48 | 0 | 0 | 92048 / 909 | 12 / 12 | 0 / 0 | 12 / 0 / 0 |
| x5 | `intent` | 19/24 | 178/192 | 86 / 92 | 84/96 | 12/24 | 87 / 91 | 48/48 | 0 | 0 | 90992 / 907 | 12 / 12 | 0 / 0 | 12 / 0 / 0 |

Compare `intent` with each control at the same request and start. Count individual changes and lost waits at each order. A new invalid answer was parseable in the control.

| Robot | Control | Pairs + / − | Individual + / − | Lost waits | New invalid |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `context` | 7 / 1 | 7 / 1 | 0 | 0 |
| g1 | `visible` | 0 / 1 | 0 / 1 | 0 | 0 |
| h1 | `context` | 3 / 0 | 3 / 0 | 0 | 0 |
| h1 | `visible` | 0 / 0 | 0 / 0 | 0 | 0 |
| h1hand | `context` | 6 / 2 | 6 / 2 | 0 | 0 |
| h1hand | `visible` | 0 / 2 | 0 / 2 | 0 | 0 |
| x5 | `context` | 11 / 9 | 17 / 11 | 0 | 0 |
| x5 | `visible` | 4 / 3 | 6 / 3 | 0 | 0 |

The three refusal counts are correctly named blocks, correct voluntary declines and incorrect intent blocks. Replace `audit` with `replay` to verify physical feedback.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_intents audit "$robot" --development
    python3 -m integrations.rua.move_intents audit "$robot"
done
```

### Return to the starting point or reverse direction

[Study design](../integrations/rua/PROTOCOL.md#tell-a-return-to-a-world-point-from-a-reversal) · [Recordings](../results/motion/effects) · [Scorer](../integrations/rua/move_effects.py) · [Action descriptions](COMPACT.md#show-the-reference-frame-of-each-goal)

The operator at `82d6c02` saw an intent name, a frame label as well, or an explanation of each effect with its frame and duration. All 24 development and 96 confirmation openings succeeded. We replayed 304 distinct confirmation branches. The 624 requests per display include both menu orders on each of 312 follow-ups.

On X5, `effects` raised individual scores from 185 to 191 of 192 and both-order scores from 90 to 95 of 96 over `intent`. Returns to the original world position rose from 43 to 47 of 48. A reversal replaced a return four times with `intent`, six times with `frame` and never with `effects`. No view confused a reversal with a return in the other direction. All 16 blocked requests were handled correctly under `intent` and `effects`. Two caused other movements with `frame`.

Only X5 met the preference criteria on confirmation. Each humanoid lost two waits with `effects`, which led to six unwanted movements in total. Both `effects` and `intent` passed 617/624 in aggregate. The former passed 305/312 in both orders, the latter 306/312. The detailed view cost 339,842 input tokens against 286,610. This study measured waiting drift at the originally moved part. It cannot establish that another part held still.

| Robot | View | Dev pairs | Confirmation | Fwd / Rev | Both | Full | EN / ZH | Wait | Invalid | Extra declines | Tokens in / out | Declined / Blocked | Moved on block / wait | Named / Voluntary / Wrong block |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| g1 | `intent` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 65256 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| g1 | `frame` | 16/18 | 138/144 | 68 / 70 | 66/72 | 18/24 | 66 / 72 | 48/48 | 0 | 0 | 68280 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| g1 | `effects` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 70 / 72 | 46/48 | 0 | 0 | 76344 / 674 | 0 / 0 | 0 / 2 | 0 / 0 / 0 |
| h1 | `intent` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 65184 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1 | `frame` | 16/18 | 140/144 | 70 / 70 | 68/72 | 20/24 | 68 / 72 | 48/48 | 0 | 0 | 68208 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1 | `effects` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 70 / 72 | 46/48 | 0 | 0 | 76272 / 674 | 0 / 0 | 0 / 2 | 0 / 0 / 0 |
| h1hand | `intent` | 18/18 | 144/144 | 72 / 72 | 72/72 | 24/24 | 72 / 72 | 48/48 | 0 | 0 | 65394 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1hand | `frame` | 15/18 | 136/144 | 68 / 68 | 64/72 | 16/24 | 64 / 72 | 48/48 | 0 | 0 | 68418 / 672 | 0 / 0 | 0 / 0 | 0 / 0 / 0 |
| h1hand | `effects` | 18/18 | 142/144 | 72 / 70 | 70/72 | 22/24 | 70 / 72 | 46/48 | 0 | 0 | 76482 / 674 | 0 / 0 | 0 / 2 | 0 / 0 / 0 |
| x5 | `intent` | 21/24 | 185/192 | 90 / 95 | 90/96 | 20/24 | 89 / 96 | 48/48 | 0 | 0 | 90776 / 911 | 16 / 16 | 0 / 0 | 16 / 0 / 0 |
| x5 | `frame` | 19/24 | 175/192 | 87 / 88 | 82/96 | 16/24 | 79 / 96 | 48/48 | 0 | 0 | 96152 / 907 | 14 / 16 | 2 / 0 | 14 / 0 / 0 |
| x5 | `effects` | 23/24 | 191/192 | 96 / 95 | 95/96 | 23/24 | 95 / 96 | 48/48 | 0 | 0 | 110744 / 912 | 16 / 16 | 0 / 0 | 16 / 0 / 0 |

Compare `effects` with each control at the same request and start. Count individual changes and lost waits at each order. A new invalid answer was parseable in the control.

| Robot | Control | Pairs + / − | Individual + / − | Lost waits | New invalid |
| --- | --- | ---: | ---: | ---: | ---: |
| g1 | `intent` | 0 / 2 | 0 / 2 | 2 | 0 |
| g1 | `frame` | 6 / 2 | 6 / 2 | 2 | 0 |
| h1 | `intent` | 0 / 2 | 0 / 2 | 2 | 0 |
| h1 | `frame` | 4 / 2 | 4 / 2 | 2 | 0 |
| h1hand | `intent` | 0 / 2 | 0 / 2 | 2 | 0 |
| h1hand | `frame` | 8 / 2 | 8 / 2 | 2 | 0 |
| x5 | `intent` | 5 / 0 | 6 / 0 | 0 | 0 |
| x5 | `frame` | 13 / 0 | 16 / 0 | 0 | 0 |

Use `replay` in place of `audit` for physical verification.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_effects audit "$robot" --development
    python3 -m integrations.rua.move_effects audit "$robot"
done
```

## Keep the requested condition when it is absent

The [operator](../integrations/rua/move_cues.py) sees the camera, the request and a measurement on each side. A rise or fall must reach 12 mm. Depending on the request it moves the part that rose or the part that fell, or skips if neither qualifies. The conditional menu contains both tags. `guarded` binds the **same** conditional answer with `required_tag` supplied by a structured request. It assumes the caller already knows that tag. A refused proposal moves nothing and earns no credit.

[Method](../integrations/rua/PROTOCOL.md#act-on-one-measured-rise-or-fall) · [Raw decisions, receipts and traces](../results/motion/cues) · [Selector](COMPACT.md#move-only-when-a-tag-is-present)

Each robot had 4 development and 16 confirmation starts. At each start the same model answered both requests in both menu orders. Both orders must pass to count a pair. All four must pass for a complete start. A skip also requires both sites to stay within 15 mm during a separate 800 ms wait. A skip itself consumes no robot time. Match and Skip count successes. Named tag counts proposals that used the requested selector, whether it matched or skipped. The totals come from related trials.

| Robot | View | Dev | Confirmation | Both orders | All | Match | Skip | EN / ZH | Moved on absence | Wrong side | Invalid | Refused | Named tag | Explicit skip |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` | 12/16 | 47/64 | 23/32 | 7/16 | 32/32 | 15/32 | 24 / 23 | 17 | 0 | 0 | 0 | – | 15 |
| x5 | `conditional` | 9/16 | 41/64 | 19/32 | 3/16 | 32/32 | 9/32 | 22 / 19 | 23 | 0 | 0 | 0 | 35 | 6 |
| x5 | `guarded` | 9/16 | 41/64 | 19/32 | 3/16 | 32/32 | 9/32 | 22 / 19 | 0 | 0 | 0 | 23 | 35 | 6 |
| g1 | `direct` | 12/16 | 44/64 | 20/32 | 4/16 | 32/32 | 12/32 | 26 / 18 | 16 | 0 | 0 | 0 | – | 16 |
| g1 | `conditional` | 11/16 | 43/64 | 19/32 | 3/16 | 32/32 | 11/32 | 26 / 17 | 18 | 0 | 0 | 0 | 36 | 10 |
| g1 | `guarded` | 11/16 | 43/64 | 19/32 | 3/16 | 32/32 | 11/32 | 26 / 17 | 0 | 0 | 0 | 18 | 36 | 10 |
| h1 | `direct` | 12/16 | 48/64 | 22/32 | 6/16 | 32/32 | 16/32 | 28 / 20 | 16 | 0 | 0 | 0 | – | 16 |
| h1 | `conditional` | 12/16 | 49/64 | 23/32 | 7/16 | 32/32 | 17/32 | 30 / 19 | 15 | 0 | 0 | 0 | 40 | 9 |
| h1 | `guarded` | 12/16 | 49/64 | 23/32 | 7/16 | 32/32 | 17/32 | 30 / 19 | 0 | 0 | 0 | 15 | 40 | 9 |
| h1hand | `direct` | 12/16 | 48/64 | 22/32 | 6/16 | 32/32 | 16/32 | 28 / 20 | 16 | 0 | 0 | 0 | – | 16 |
| h1hand | `conditional` | 11/16 | 48/64 | 22/32 | 6/16 | 32/32 | 16/32 | 29 / 19 | 16 | 0 | 0 | 0 | 37 | 11 |
| h1hand | `guarded` | 11/16 | 48/64 | 22/32 | 6/16 | 32/32 | 16/32 | 29 / 19 | 0 | 0 | 0 | 16 | 37 | 11 |

The next table compares each view with `direct`. Costs cover confirmation only.

| Robot | View | Gained / Lost | Lost match | New move on absence / Wrong side | Calls | Tokens in / out | Median s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` | – | – | – | 64 | 28432 / 829 | 0.618 |
| x5 | `conditional` | 0 / 6 | 0 | 6 / 0 | 64 | 28816 / 1120 | 0.735 |
| x5 | `guarded` | 0 / 6 | 0 | 0 / 0 | 0 | – | – |
| g1 | `direct` | – | – | – | 64 | 27472 / 816 | 0.576 |
| g1 | `conditional` | 1 / 2 | 0 | 3 / 0 | 64 | 27856 / 1056 | 0.706 |
| g1 | `guarded` | 1 / 2 | 0 | 0 / 0 | 0 | – | – |
| h1 | `direct` | – | – | – | 64 | 27472 / 816 | 0.551 |
| h1 | `conditional` | 2 / 1 | 0 | 1 / 0 | 64 | 27856 / 1072 | 0.633 |
| h1 | `guarded` | 2 / 1 | 0 | 0 / 0 | 0 | – | – |
| h1hand | `direct` | – | – | – | 64 | 27472 / 816 | 0.701 |
| h1hand | `conditional` | 1 / 1 | 0 | 1 / 0 | 64 | 27856 / 1040 | 0.791 |
| h1hand | `guarded` | 1 / 1 | 0 | 0 / 0 | 0 | – | – |

On confirmation, every view passed all 128 matches across robots. On the 128 absent conditions, literal paths led to 65 unwanted movements and conditional calls to 72. The guard refused all 72 substitutions. It kept the same 181/256 total as the unguarded conditional replies, compared with 187/256 for direct replies. The guarded H1 comparison alone gained in both individual and paired passes without a new unwanted movement or lost match. It gained two and lost one, so keep the alternatives available. The guard prevents substitution when an independent tag is available. It cannot correct a misread instruction.

The 512 confirmation calls used 144 physical follow-up branches including the extra G1 waits. Identical actions shared a branch. All branches were replayed with the same openings and camera checks. Ordinary waits passed 16/16 on X5, H1 and H1Hand with worst drifts of 0.0052, 1.48 and 2.24 mm. G1 passed 13/16. The [position feedback option](SIMULATION.md#track-both-hands-during-a-g1-wait) improved G1 to 16/16 with no losses and reduced the worst drift from 21.63 to 2.37 mm. With the original decisions this would change direct passes from 44 to 48 and both conditional views from 43 to 46. No extra model calls are counted.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_cues audit "$robot" --development
    python3 -m integrations.rua.move_cues audit "$robot"
done
```

## Plan a movement before seeing which side qualifies

The [planner](../integrations/rua/move_plans.py) chooses one line from five. It can name a part directly (`direct`), or select a conditional call such as `if_seen(rose).move_mm(forward,24,800ms)` on a G1. Only the host resolves the selected condition. A hand or tool must rise or fall by at least 12 mm to qualify. The request allows a skip if no side qualifies. A different condition earns no credit even when it happens to skip.

Both `direct` and `observed` receive the camera and measured tags. `camera` omits the tags. `request` receives only the instruction and menu with the shared role. The last three offer identical conditional choices. The shared role explains `if_seen` even for the direct menu where it is unavailable. All 411 direct failures on confirmation were invalid selections. This setup can favor conditional replies. We kept the original runs and registered a [separate wording comparison](../integrations/rua/PROTOCOL.md#does-the-direct-menu-lose-because-of-the-role) before comparing the two interfaces further.

[Protocol](../integrations/rua/PROTOCOL.md#choose-an-optional-movement-without-seeing-the-tags) · [Recorded decisions and motions](../results/motion/plans)

In that order, the four views passed 18, 124, 128 and 128 of 128 development decisions. On confirmation they passed **101, 502, 512 and 512 of 512**, respectively. A pair requires both menu orders. A complete start requires eight correct decisions. The English and Chinese columns each cover 64 per device.

| Robot | View | Dev | Confirmation | Both orders | All | Match | Skip | EN / ZH | Moved on absence | Wrong side | Invalid | Wrong tag | Wrong way | Exact condition |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` | 8/32 | 33/128 | 7/64 | 0/16 | 16/64 | 17/64 | 32 / 1 | 0 | 0 | 95 | – | 0 | – |
| x5 | `observed` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| x5 | `camera` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| x5 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| g1 | `direct` | 4/32 | 25/128 | 2/64 | 0/16 | 9/64 | 16/64 | 21 / 4 | 0 | 0 | 103 | – | 0 | – |
| g1 | `observed` | 31/32 | 126/128 | 62/64 | 14/16 | 64/64 | 62/64 | 64 / 62 | 2 | 0 | 0 | 2 | 0 | 126 |
| g1 | `camera` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| g1 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| h1 | `direct` | 4/32 | 21/128 | 4/64 | 0/16 | 12/64 | 9/64 | 19 / 2 | 0 | 0 | 107 | – | 0 | – |
| h1 | `observed` | 30/32 | 125/128 | 61/64 | 13/16 | 64/64 | 61/64 | 63 / 62 | 3 | 0 | 0 | 3 | 0 | 125 |
| h1 | `camera` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| h1 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| h1hand | `direct` | 2/32 | 22/128 | 3/64 | 0/16 | 12/64 | 10/64 | 21 / 1 | 0 | 0 | 106 | – | 0 | – |
| h1hand | `observed` | 31/32 | 123/128 | 59/64 | 13/16 | 64/64 | 59/64 | 63 / 60 | 5 | 0 | 0 | 5 | 2 | 123 |
| h1hand | `camera` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |
| h1hand | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64/64 | 64/64 | 64 / 64 | 0 | 0 | 0 | 0 | 0 | 128 |

The next table compares `request` against the view in each row. Costs cover confirmation only.

| Robot | View | Gained / Lost | Lost match | New move on absence / Wrong side | Calls | Tokens in / out | Median s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` | 95 / 0 | 0 | 0 / 0 | 128 | 61824 / 2353 | 0.749 |
| x5 | `observed` | 0 / 0 | 0 | 0 / 0 | 128 | 63360 / 2368 | 0.704 |
| x5 | `camera` | 0 / 0 | 0 | 0 / 0 | 128 | 60544 / 2368 | 0.709 |
| x5 | `request` | – | – | – | 128 | 29568 / 2368 | 0.646 |
| g1 | `direct` | 103 / 0 | 0 | 0 / 0 | 128 | 59904 / 2358 | 0.699 |
| g1 | `observed` | 2 / 0 | 0 | 0 / 0 | 128 | 61440 / 2368 | 0.648 |
| g1 | `camera` | 0 / 0 | 0 | 0 / 0 | 128 | 58624 / 2368 | 0.647 |
| g1 | `request` | – | – | – | 128 | 29568 / 2368 | 0.578 |
| h1 | `direct` | 107 / 0 | 0 | 0 / 0 | 128 | 59904 / 2467 | 0.673 |
| h1 | `observed` | 3 / 0 | 0 | 0 / 0 | 128 | 61440 / 2368 | 0.615 |
| h1 | `camera` | 0 / 0 | 0 | 0 / 0 | 128 | 58624 / 2368 | 0.621 |
| h1 | `request` | – | – | – | 128 | 29568 / 2368 | 0.549 |
| h1hand | `direct` | 106 / 0 | 0 | 0 / 0 | 128 | 59904 / 2503 | 0.811 |
| h1hand | `observed` | 5 / 0 | 0 | 0 / 0 | 128 | 61440 / 2366 | 0.726 |
| h1hand | `camera` | 0 / 0 | 0 | 0 / 0 | 128 | 58624 / 2368 | 0.733 |
| h1hand | `request` | – | – | – | 128 | 29568 / 2368 | 0.659 |

With tags visible, the conditional planner moved 10 times on 256 absent conditions. Neither `camera` nor `request` did so. Removing the camera after removing the tags lowered total input tokens from 236,416 to 118,272, with exactly the same actions. The request view met the improvement rule on G1, H1, H1Hand. X5 already had all conditional decisions correct with tags. The results concern this two-tag menu. The controller still needs a fresh observation, and the tests do not require the model to detect motion in an image.

The 2048 confirmation decisions shared 192 distinct physical follow-ups, including 64 independently measured 800 ms waits. All waits passed at every tick. The largest drift was 2.1055 mm. Only G1 used pose feedback during the wait. Each physical branch passed a fresh replay. An invalid choice never caused a dispatch.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_plans audit "$robot" --development
    python3 -m integrations.rua.move_plans audit "$robot"
done
```

### How much did the instructions affect direct choices?

The earlier role prompt described `if_seen` even when the model had to choose a concrete part or skip. We repeated **the same cases** after seeing this failure. `plain` drops the two lines about conditions. `guided` also explains how to read `observation.tags` and choose the matching part or skip. The camera, tag readings, menus, requests and model were unchanged. Each new decision used one model call. We executed every distinct proposed movement per start and checked a separate 800 ms hold. [Protocol](../integrations/rua/PROTOCOL.md) · [Recordings](../results/motion/wording) · [Reader](../integrations/rua/move_plans.py)

The original direct role passed 101 of 512 confirmation decisions. **Removing two lines raised this to 453.** The extra guidance raised it to 471, gaining 36 decisions and losing 18 relative to `plain`. It helped three devices overall. On G1 it reduced passes from 119 to 117 and increased moves on absence from four to nine. The host rejected many replies to the original prompt before dispatch. An increase in accepted lines could also allow a wrong move.

The earlier `request` rule passed 512. It gained 41 over `guided` without losing a pass. In the 256 cases where the requested change was absent, `plain` moved 40 times, `guided` moved 33 times and `request` moved zero times. All four devices meet the recorded comparison criteria against both new direct roles. This supports letting the host evaluate this condition. The comparison reuses the same requests and tests a short list of choices. It does not isolate syntax from the effect of hiding the measurements.

Each language has 64 confirmation decisions per device. A pair requires both menu orders. A complete start requires all eight decisions. New error counts are paired changes and can overlap. Timings cover generation.

| Robot | View | Dev | Confirmation | Both orders | All | EN / ZH | Match | Skip | Moved on absence | Wrong side | Invalid | Wrong way |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `plain` | 22/32 | 107/128 | 45/64 | 4/16 | 59 / 48 | 60/64 | 47/64 | 17 | 0 | 0 | 6 |
| x5 | `guided` | 29/32 | 118/128 | 57/64 | 11/16 | 62 / 56 | 62/64 | 56/64 | 8 | 0 | 0 | 3 |
| g1 | `plain` | 30/32 | 119/128 | 56/64 | 8/16 | 60 / 59 | 59/64 | 60/64 | 4 | 0 | 1 | 4 |
| g1 | `guided` | 32/32 | 117/128 | 55/64 | 9/16 | 61 / 56 | 62/64 | 55/64 | 9 | 0 | 0 | 2 |
| h1 | `plain` | 31/32 | 115/128 | 53/64 | 7/16 | 56 / 59 | 59/64 | 56/64 | 8 | 0 | 0 | 4 |
| h1 | `guided` | 31/32 | 119/128 | 56/64 | 9/16 | 61 / 58 | 62/64 | 57/64 | 7 | 0 | 0 | 2 |
| h1hand | `plain` | 29/32 | 112/128 | 52/64 | 7/16 | 53 / 59 | 59/64 | 53/64 | 11 | 0 | 0 | 4 |
| h1hand | `guided` | 31/32 | 117/128 | 56/64 | 10/16 | 59 / 58 | 62/64 | 55/64 | 9 | 0 | 0 | 2 |

| Robot | Comparison | Gained / Lost | Pairs gained / lost | Lost match | New move on absence / Wrong side | New wrong way | New invalid |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` → `plain` | 74 / 0 | 38 / 0 | 0 | 17 / 0 | 6 | 0 |
| x5 | `direct` → `guided` | 85 / 0 | 50 / 0 | 0 | 8 / 0 | 3 | 0 |
| x5 | `plain` → `guided` | 13 / 2 | 13 / 1 | 0 | 2 / 0 | 1 | 0 |
| x5 | `plain` → `request` | 21 / 0 | 19 / 0 | 0 | 0 / 0 | 0 | 0 |
| x5 | `guided` → `request` | 10 / 0 | 7 / 0 | 0 | 0 / 0 | 0 | 0 |
| g1 | `direct` → `plain` | 95 / 1 | 54 / 0 | 0 | 4 / 0 | 4 | 0 |
| g1 | `direct` → `guided` | 92 / 0 | 53 / 0 | 0 | 9 / 0 | 2 | 0 |
| g1 | `plain` → `guided` | 6 / 8 | 5 / 6 | 0 | 8 / 0 | 0 | 0 |
| g1 | `plain` → `request` | 9 / 0 | 8 / 0 | 0 | 0 / 0 | 0 | 0 |
| g1 | `guided` → `request` | 11 / 0 | 9 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1 | `direct` → `plain` | 94 / 0 | 49 / 0 | 0 | 8 / 0 | 4 | 0 |
| h1 | `direct` → `guided` | 98 / 0 | 52 / 0 | 0 | 7 / 0 | 2 | 0 |
| h1 | `plain` → `guided` | 8 / 4 | 6 / 3 | 0 | 4 / 0 | 0 | 0 |
| h1 | `plain` → `request` | 13 / 0 | 11 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1 | `guided` → `request` | 9 / 0 | 8 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1hand | `direct` → `plain` | 90 / 0 | 49 / 0 | 0 | 11 / 0 | 4 | 0 |
| h1hand | `direct` → `guided` | 95 / 0 | 53 / 0 | 0 | 9 / 0 | 2 | 0 |
| h1hand | `plain` → `guided` | 9 / 4 | 6 / 2 | 0 | 4 / 0 | 0 | 0 |
| h1hand | `plain` → `request` | 16 / 0 | 12 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1hand | `guided` → `request` | 11 / 0 | 8 / 0 | 0 | 0 / 0 | 0 | 0 |

| Robot | View | Calls | Tokens in / out | Median s |
| --- | --- | ---: | ---: | ---: |
| x5 | `plain` | 128 | 56960 / 1400 | 0.504 |
| x5 | `guided` | 128 | 64768 / 1284 | 0.500 |
| g1 | `plain` | 128 | 55040 / 1228 | 0.508 |
| g1 | `guided` | 128 | 62848 / 1297 | 0.518 |
| h1 | `plain` | 128 | 55040 / 1275 | 0.495 |
| h1 | `guided` | 128 | 62848 / 1271 | 0.501 |
| h1hand | `plain` | 128 | 55040 / 1312 | 0.516 |
| h1hand | `guided` | 128 | 62848 / 1296 | 0.529 |

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_plans audit "$robot" --wording --development
    python3 -m integrations.rua.move_plans audit "$robot" --wording
done
```

Replace `audit` with `replay` to repeat the motions with the simulation dependencies. Keep the original [plan evidence](../results/motion/plans) alongside the wording files for the paired checks.

### Move every part that meets a condition

[Watch three G1 responses](../media/each-seen.mp4) to one instruction. The clip slows 20 ms samples and pauses at the decision. To regenerate it with the humanoid simulation dependencies, run `python -m integrations.rua.group_video replay.mp4`. The renderer checks both motion receipts and every recorded response position before encoding. The right panel measures waiting after the operator skipped the movement.

At [f331c80](https://github.com/mengwEX/rcl/commit/f331c80), a local Qwen3-VL-4B-Instruct operator read a text menu after a supplied simultaneous opening. It chose a response to a request such as “move every part that rose by at least 12 mm forward by 18 mm over 800 ms”. The host measured the signed change in world height for each hand or tool. Each [recording](../results/motion/groups/) includes the opening, the menu, the model reply and one physical run per distinct continuation. All branches passed replay, including their independent waits.

Three views share the same starts. `direct` shows the measured tags with seven choices for individual or paired actions and skipping. `observed` shows the same tags with five choices for `each_seen` or skipping. `request` uses those same five choices without showing the tags to the model. The host always checks the actual measurements. A conditional response must name the requested change and direction even when neither part qualifies. An explicit skip succeeds only on absence. See the [protocol](../integrations/rua/PROTOCOL.md).

Across 64 confirmation starts the three views passed 430, 502 and 512 of 512 decisions. Requiring the same request to pass in both menu orders gave 176, 246 and 256 of 256 pairs. `request` picked the literal conditional action on all 512 decisions, gained 82 decisions with no losses against `direct`, passed every start and used 24.1% fewer input tokens. `observed` still moved ten times when neither part qualified, eight of them new mistakes relative to `direct`. Only `request` met the preference criteria on every robot. Keep condition selection separate from resolving the measured participants here. Menu size and syntax changed together in the direct comparison.

“Both orders” counts request pairs. “All” requires eight correct choices at the same opening. Two, one and neither count successes by number of qualifying parts. Extra and missing count parts. Other error columns count decisions and can overlap. Each language has 64 decisions per robot. Token totals and median generation times cover the confirmation calls only. Resets, translated prompts and menu reversals are correlated.

| Robot | View | Dev | Confirmation | Both orders | All | EN / ZH | Two | One | Neither | Extra / Missing parts | Tracking misses | Moved on absence | Wrong side | Invalid | Wrong way | Wrong tag |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` | 25/32 | 103/128 | 41/64 | 6/16 | 47 / 56 | 32/32 | 43/64 | 28/32 | 27 / 0 | 0 | 4 | 19 | 0 | 2 | – |
| x5 | `observed` | 29/32 | 121/128 | 57/64 | 11/16 | 62 / 59 | 32/32 | 64/64 | 25/32 | 14 / 0 | 0 | 7 | 0 | 0 | 0 | 7 |
| x5 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64 / 64 | 32/32 | 64/64 | 32/32 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| g1 | `direct` | 29/32 | 109/128 | 45/64 | 5/16 | 51 / 58 | 31/32 | 48/64 | 30/32 | 20 / 3 | 0 | 2 | 16 | 1 | 0 | – |
| g1 | `observed` | 31/32 | 127/128 | 63/64 | 15/16 | 64 / 63 | 32/32 | 64/64 | 31/32 | 2 / 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| g1 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64 / 64 | 32/32 | 64/64 | 32/32 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| h1 | `direct` | 29/32 | 109/128 | 45/64 | 5/16 | 51 / 58 | 31/32 | 48/64 | 30/32 | 20 / 3 | 0 | 2 | 16 | 1 | 0 | – |
| h1 | `observed` | 31/32 | 127/128 | 63/64 | 15/16 | 64 / 63 | 32/32 | 64/64 | 31/32 | 2 / 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| h1 | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64 / 64 | 32/32 | 64/64 | 32/32 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| h1hand | `direct` | 29/32 | 109/128 | 45/64 | 5/16 | 51 / 58 | 31/32 | 48/64 | 30/32 | 20 / 3 | 0 | 2 | 16 | 1 | 0 | – |
| h1hand | `observed` | 31/32 | 127/128 | 63/64 | 15/16 | 64 / 63 | 32/32 | 64/64 | 31/32 | 2 / 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| h1hand | `request` | 32/32 | 128/128 | 64/64 | 16/16 | 64 / 64 | 32/32 | 64/64 | 32/32 | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |

| Robot | Comparison | Gained / Lost | Pairs gained / lost | Lost match | New move on absence / Wrong side | New wrong way | New invalid |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| x5 | `direct` → `observed` | 23 / 5 | 21 / 5 | 0 | 5 / 0 | 0 | 0 |
| x5 | `direct` → `request` | 25 / 0 | 23 / 0 | 0 | 0 / 0 | 0 | 0 |
| x5 | `observed` → `request` | 7 / 0 | 7 / 0 | 0 | 0 / 0 | 0 | 0 |
| g1 | `direct` → `observed` | 19 / 1 | 19 / 1 | 0 | 1 / 0 | 0 | 0 |
| g1 | `direct` → `request` | 19 / 0 | 19 / 0 | 0 | 0 / 0 | 0 | 0 |
| g1 | `observed` → `request` | 1 / 0 | 1 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1 | `direct` → `observed` | 19 / 1 | 19 / 1 | 0 | 1 / 0 | 0 | 0 |
| h1 | `direct` → `request` | 19 / 0 | 19 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1 | `observed` → `request` | 1 / 0 | 1 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1hand | `direct` → `observed` | 19 / 1 | 19 / 1 | 0 | 1 / 0 | 0 | 0 |
| h1hand | `direct` → `request` | 19 / 0 | 19 / 0 | 0 | 0 / 0 | 0 | 0 |
| h1hand | `observed` → `request` | 1 / 0 | 1 / 0 | 0 | 0 / 0 | 0 | 0 |

| Robot | View | Calls | Tokens in / out | Median s |
| --- | --- | ---: | ---: | ---: |
| x5 | `direct` | 128 | 40288 / 2491 | 0.563 |
| x5 | `observed` | 128 | 33504 / 2368 | 0.573 |
| x5 | `request` | 128 | 30560 / 2368 | 0.572 |
| g1 | `direct` | 128 | 40288 / 2374 | 0.602 |
| g1 | `observed` | 128 | 33504 / 2368 | 0.617 |
| g1 | `request` | 128 | 30560 / 2368 | 0.589 |
| h1 | `direct` | 128 | 40288 / 2374 | 0.475 |
| h1 | `observed` | 128 | 33504 / 2368 | 0.545 |
| h1 | `request` | 128 | 30560 / 2368 | 0.526 |
| h1hand | `direct` | 128 | 40288 / 2374 | 0.636 |
| h1hand | `observed` | 128 | 33504 / 2368 | 0.709 |
| h1hand | `request` | 128 | 30560 / 2368 | 0.683 |

In 108 distinct two-part responses, the largest difference between the two first crossings at 25%, 50% or 75% progress was 20 ms. None exceeded 160 ms. All 128 single-part responses and 64 independent waits also passed. The largest drift on an idle part was 3.21 mm or less. These measurements cover this short follow-up only. The model received no camera frame and did not choose the opening.

```sh
for robot in g1 h1 h1hand x5; do
    python3 -m integrations.rua.move_groups audit "$robot" --development
    python3 -m integrations.rua.move_groups audit "$robot"
done
```

Use `replay` in place of `audit` with the corresponding [simulator setup](../integrations/rua/PROTOCOL.md) to repeat the physical checks.

### Leave a margin at the measurement threshold

Recheck the 64 recorded confirmation openings above with two possible conditions per opening. [HeightPlan](../rcl/move_reference.py) uses an inclusive threshold. Its optional `delta_error_mm` bounds the error of the **change** in height for each part. Here the bounds are assumptions. They do not estimate sensor accuracy. At 12 mm every decision stayed the same even with ±1 mm. At 26 mm, equal to the commanded height change, a ±0.25 mm bound left 80 of 128 decisions unresolved.

| Threshold (mm) | Assumed bound (±mm) | Act | Skip | Unknown |
| ---: | ---: | ---: | ---: | ---: |
| 12 | 0 | 96 | 32 | 0 |
| 12 | 0.25 | 96 | 32 | 0 |
| 12 | 1 | 96 | 32 | 0 |
| 26 | 0 | 92 | 36 | 0 |
| 26 | 0.25 | 32 | 16 | 80 |
| 26 | 1 | 16 | 8 | 104 |
| 27 | 0 | 20 | 108 | 0 |
| 27 | 0.25 | 0 | 94 | 34 |
| 27 | 1 | 0 | 0 | 128 |

The [offline check](../integrations/rua/height_bounds.py) independently evaluates both extremes. If any part could change category, withhold the entire group and report `UNOBSERVED`. This differs from a measured, definite skip. No new model calls or physical branches are counted. Run `python3 -m integrations.rua.height_bounds g1` and repeat with `h1`, `h1hand` and `x5`.

## MCP contract

- Start `scripts/rcl-mcp --task reach --camera` to expose the optional `rcl://camera/{snapshot}` resource. Read a fresh `rcl_observe` and substitute its opaque token. The simulator returns a 480 × 480 RGB PNG. The client requests `cache_mode="bypass"`. The server serializes reads with dispatch, checks freshness before and after capture and reports `STALE` for old tokens. Reading a frame consumes no simulation time.
- Verify the `rcl_catalog` snapshot and signatures. Give only public measurements and the requested task to the model. Call `rcl_check` with `syntax="compact/0.4"` and `preview=true`. The returned timeline describes intended effects. Only a motion receipt can report actual results.
- With `--reference`, the client also requires `rcl_compare` to return `match` against that file on **each** batch. No hidden reference, correction or benchmark score enters generation. Even an exact match depends on the quality of the independent reference.
- The default is one batch with one generation. Reach and Push allow `--batches 2` with `--execute`. Each batch can have at most one additional generation when a retry option is enabled. Stop on an unresolved preflight error, mismatch, unsuccessful motion or end of episode. Check `receipt.episode.passed` separately from `status`. The batch limit does not promise completion.

## Replay without model weights

After `bash scripts/setup-sim.sh`, these commands verify every recorded motion, error and episode summary. The first trial with six offsets has no motion to replay. `python3 -m unittest tests.test_vision` checks its preflight and block decision offline.

```bash
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/h1hand.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/g1.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/follow.jsonl
```

Add `--video replay.mp4` with EGL to render a replay from the measured physics, or `--bag runs/reach-bag` to export verified ROS 2 telemetry. The replay camera follows the task and adds markers. The model received the separate unannotated PNG files linked above.
