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

Both motion receipts passed. The table measures Euclidean error at the end of the lift and closure at the end of the next action. G1 requires 2,000 ms for the finger and H1Hand uses 800 ms. Both runs stop after the gesture, leaving the Stand episode score undecided.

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

[Watch the simulation](../media/vision.mp4) · [Both model turns](../results/manual/vision/targeting.jsonl) · [Initial camera](../results/manual/vision/targeting/before.png) · [Second observation](../results/manual/vision/targeting/between.png) · [Final camera](../results/manual/vision/targeting/after.png)

In the complete local Reach episode the left hand stayed within 5 cm for 935 of 1,000 control ticks. Return was 18,555.67 against a 12,000 pass threshold. A single case used for development cannot estimate a success rate. See the [independent confirmation protocol](../integrations/rua/PROTOCOL.md#named-points-and-timing-in-the-live-humanoid-client).

## MCP contract

- Start `scripts/rcl-mcp --task reach --camera` to expose the optional `rcl://camera/{snapshot}` resource. Read a fresh `rcl_observe` and substitute its opaque token. The simulator returns a 480 × 480 RGB PNG. The client requests `cache_mode="bypass"`. The server serializes reads with dispatch, checks freshness before and after capture and reports `STALE` for old tokens. Reading a frame consumes no simulation time.
- Verify the `rcl_catalog` snapshot and signatures. Give only public measurements and the requested task to the model. Call `rcl_check` with `syntax="compact/0.4"` and `preview=true`. The returned timeline describes intended effects. Only a motion receipt can report actual results.
- With `--reference`, the client also requires `rcl_compare` to return `match` against that file on **each** batch. No hidden reference, correction or benchmark score enters generation. Even an exact match depends on the quality of the independent reference.
- The default is one model turn. Reach and Push allow `--batches 2` with `--execute`. Stop at the first failed check, mismatch, unsuccessful motion or end of episode. Check `receipt.episode.passed` separately from `status`. The batch limit does not promise completion.

## Replay without model weights

After `bash scripts/setup-sim.sh`, these commands verify every recorded motion, error and episode summary. The first trial with six offsets has no motion to replay. `python3 -m unittest tests.test_vision` checks its preflight and block decision offline.

```bash
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/h1hand.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/g1.jsonl
.venv/bin/python -m benchmarks.replay --manual results/manual/vision/targeting.jsonl
```

Add `--video replay.mp4` with EGL to render a replay from the measured physics, or `--bag runs/reach-bag` to export verified ROS 2 telemetry. The replay camera follows the task and adds markers. The model received the separate unannotated PNG files linked above.
