# RUA

**Contributor** mengwEX · **Paper** [Technical report](https://github.com/mengwEX/rcl/tree/main/integrations/robodojo) · **arXiv** N/A · **Original code** [Robot Control Language](https://github.com/mengwEX/rcl)

A frozen [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) reads the detailed instruction, available RGB views, robot state, a capability catalog and its four most recent local receipts. It writes compact RCL directly. The compiler checks each whole program. The bridge then resolves one group at a time into 40 ms end-effector references and checks the next observation. A failed group cancels later groups. This is a candidate for evaluation as an Agent, pending organizer review.

## Installation

Use the upstream RoboDojo checkout with its XPolicyLab submodule and the ARX X5 configuration. From RCL run `bash scripts/setup-dojo.sh --agent`, which installs this folder with the shared launchers materialized. For a manual install, use `cp -RL` from the repository to follow the three launcher symlinks. Keep `agent.py`, `model.py` and `deploy.py` from the same revision. Use a separate Python 3.11 policy environment with a CUDA GPU. The scripts below run inside `XPolicyLab/policy/RUA`. Set `RCL_SOURCE` to an absolute local checkout for development. The default installer uses PyTorch 2.8 with CUDA 12.8.

```bash
bash install.sh
bash download_checkpoint.sh
```

The downloader requests 12 files from a fixed upstream revision, about 8.9 GB, then verifies SHA-256 against `qwen-files.json`. The run directory is `checkpoints/RoboDojo-qwen3vl-arx_x5-ee-0`. To verify an existing model, run `bash download_checkpoint.sh --verify /path/to/model`. The model loads only local files. No model weights are redistributed here.

## Data processing and training

RUA uses the original checkpoint without fine-tuning, training data conversion, demonstrations or task-specific recipes. There is no `train.sh` or `process_data.sh` for this inference-only adapter. The sibling RCL imitation control is a different policy and is never loaded or routed to. Each reset clears every environment's queues, sampled references and conversation history.

## Evaluation

Set `VIRTUAL_ENV` by activating the policy environment. The last argument names a Conda environment with the upstream debug client installed. Use the actual client environment in place of `base` if needed.

```bash
EVAL_ENV_TYPE=debug DEBUG_OBS_ENCODED=0 bash eval.sh RoboDojo stack_bowls qwen3vl arx_x5 ee 0 0 0 "$VIRTUAL_ENV" base
EVAL_ENV_TYPE=debug DEBUG_OBS_ENCODED=1 bash eval.sh RoboDojo stack_bowls qwen3vl arx_x5 ee 0 0 0 "$VIRTUAL_ENV" base
```

The diagnostic client lacks the official detail description. These runs exercise transport and hold behavior. To test actual program generation without benchmark layouts, use the [independent workcell](https://github.com/mengwEX/rcl/tree/main/integrations/rua). For a fixed native evaluation use the [local run instructions](https://github.com/mengwEX/rcl/tree/main/integrations/robodojo) on a supported system.

Supported configuration is `arx_x5 / ee` only, with batch deployment enabled. XPolicyLab decodes the image stream and packs robot state. Only `extra_info.detailed_instruction` supplies task language. A missing instruction or head image produces a hold. The same prompt, model and decoding settings serve every task. The 8-tick maximum chunk, limited recent memory and lack of metric depth may restrict performance. Aperture readings can represent commands. They cannot prove contact or grasp. There are no official results or submissions.

On every observation, both the model and the deployment loop check the trimmed Detail Description and whether a head color frame is present. A change drops all remaining references and unstarted groups in that slot. Missing input results in a hold. With valid new input the operator plans from the measured state. An interrupted program in recent history has no tracking verdict. Its `pending_ticks` counts only references still in the model process. The deployment loop may have discarded additional references. The two queues are independent of other active environments.

The launchers and deployment loop derive from the Apache-2.0 XPolicyLab demo policy. They were adapted for RCL, local environments and loopback ports.
