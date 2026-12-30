# RCL

**Contributor:** mengwEX | **Paper:** [Technical report](https://github.com/mengwEX/rcl/tree/main/integrations/robodojo) | **arXiv:** Not applicable | **Original code:** [Robot Control Language](https://github.com/mengwEX/rcl)

This is the **imitation-learning control** in the RCL language study. RGB, language and observation history predict an eight-tick motion. The adapter emits RCL, compiles that exact source and returns sampled EE references. A single checkpoint serves all tasks. The separate RUA experiment uses a language model to choose actions.

## Installation

Copy this folder into `RoboDojo/XPolicyLab/policy/RCL`. Use Python 3.11 and a dedicated policy environment. The parent checkout supplies `env_cfg` and the [shared policy utilities](https://github.com/XPolicyLab/XPolicyLab/tree/e17e8b0934d193374a1aa16d90c9f0c64ca46d2e). From this directory run the following. Set `RCL_TORCH_INDEX=https://download.pytorch.org/whl/cu128` for the tested CUDA build. By default the installer uses CPU PyTorch. Set `RCL_SOURCE` to the absolute path of a local RCL checkout for development.

```bash
bash install.sh
bash download_checkpoint.sh
```

The downloaded files are `checkpoints/RoboDojo-rcl1-arx_x5-ee-0/config.json` and `weights.safetensors` alongside it. The downloader validates both SHA-256 digests. With `--with-dense` it also downloads the offline control under `RoboDojo-dense-arx_x5-ee-0`. Only `rcl1` is used in deployment.

## Data Processing

For training from scratch, use a new run name to avoid overwriting a release. Set `RCL_RAW` to an absolute directory containing `data/` to reuse a local mirror. The optional fifth argument limits demonstrations per task. Use 100 for the full split.

```bash
bash process_data.sh RoboDojo study arx_x5 ee 100
```

The input is the published [LeRobot v3.0 EE export](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326/data/RoboDojo_ee_lerobot_v30_video). We use the official `observation.state`, `action`, `frame_index`, `episode_index` and `task_index` columns. For RGB we pair head-camera H.264 previews by episode and timestamp. These are ordinary video streams. The server handles all XPolicyLab image-bit decoding. Training reads one custom NPZ cache per episode under `data/RoboDojo-study-arx_x5-ee` for causal state features, frames and local target deltas. The source files and checksums are in `data_manifest.json`.

## Training

```bash
bash train.sh RoboDojo study arx_x5 ee 0 0
```

Arguments are benchmark, run name, environment, action type, training seed and GPU. The script saves the best validation weights under `checkpoints/RoboDojo-study-arx_x5-ee-0`. Training retains tensors on the training device. The released checkpoint used one RTX 5070, 40 epochs and 512 windows per batch.

## Evaluation

Use the ten XPolicyLab arguments. The ninth can be a Conda name or an absolute environment path, and the last names a Conda client environment with XPolicyLab dependencies. Run the debug client without Isaac Sim.

```bash
EVAL_ENV_TYPE=debug DEBUG_OBS_ENCODED=0 bash eval.sh RoboDojo stack_bowls rcl1 arx_x5 ee 0 0 0 "$VIRTUAL_ENV" base
EVAL_ENV_TYPE=debug DEBUG_OBS_ENCODED=1 bash eval.sh RoboDojo stack_bowls rcl1 arx_x5 ee 0 0 0 "$VIRTUAL_ENV" base
```

`eval_batch` defaults to true. Both debug encodings and both single and batch execution were tested. See the [upstream deployment flow](https://github.com/XPolicyLab/XPolicyLab#-deployment-flow) for simulator prerequisites. This implementation supports **arx_x5 / ee only**. The training descriptions are short. When available, runtime language comes from `extra_info.detailed_instruction`. The debug fallback uses `instruction`. Preview images, runtime cameras and instruction text may differ substantially. The fixed eight-tick horizon can miss contacts. Debug success and offline errors do not measure task completion. No official ranking is claimed.

The launchers and deployment loop derive from the Apache-2.0 XPolicyLab demo policy. They were adapted for RCL, local environment paths and loopback port selection.
