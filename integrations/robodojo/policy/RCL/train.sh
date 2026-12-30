#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 6 || $1 != RoboDojo || ! $2 =~ ^[a-zA-Z0-9_-]+$ || $3 != arx_x5 || $4 != ee || ! $5 =~ ^[0-9]+$ ]]; then
    echo "Usage: bash train.sh RoboDojo <ckpt_name> arx_x5 ee <seed> <gpu_id>" >&2
    exit 2
fi
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here/../../.."
dim="$(bash XPolicyLab/utils/get_action_dim.sh "$PWD" "$3" "$4")"
run="$(python - "$@" "$dim" <<'PY'
import sys
from XPolicyLab.utils.checkpoint_resolver import build_run_dir_name
from XPolicyLab.policy.RCL.features import FIELDS, SIDES
_, bench, ckpt, robot, action, seed, _, dimension = sys.argv
if int(dimension) != len(FIELDS) * len(SIDES):
    raise ValueError("Robot and training dimensions differ")
print(build_run_dir_name(dict(bench_name=bench, ckpt_name=ckpt, env_cfg_type=robot,
                              action_type=action, seed=seed)))
PY
)"
export CUDA_VISIBLE_DEVICES="$6"
exec python -m XPolicyLab.policy.RCL.train --data "$here/data/$1-$2-$3-$4" \
    --out "$here/checkpoints/$run" --seed "$5"
