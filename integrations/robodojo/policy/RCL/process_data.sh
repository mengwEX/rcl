#!/usr/bin/env bash
set -euo pipefail
if [[ $# -lt 4 || $# -gt 5 || $1 != RoboDojo || ! $2 =~ ^[a-zA-Z0-9_-]+$ || $3 != arx_x5 || $4 != ee ]]; then
    echo "Usage: bash process_data.sh RoboDojo <ckpt_name> arx_x5 ee [demos_per_task]" >&2
    exit 2
fi
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here/../../.."
exec python -m XPolicyLab.policy.RCL.prepare --raw "${RCL_RAW:-$here/data/raw}" \
    --out "$here/data/$1-$2-$3-$4" --per-task "${5:-100}" --download
