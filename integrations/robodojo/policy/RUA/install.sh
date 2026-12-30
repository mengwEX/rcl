#!/usr/bin/env bash
# Policy-side dependencies only. Downloads and simulator setup are separate.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
xpl="$(cd "$here/../.." && pwd)"
[[ -f "$xpl/model_template.py" ]] || { echo "Install inside XPolicyLab/policy/RUA." >&2; exit 2; }
pip_cmd=(python -m pip install)
if [[ "${RCL_USE_UV:-}" == 1 ]]; then
    pip_cmd=(uv pip install --python "$(command -v python)")
fi
if ! python -c 'import torch, torchvision; assert torch.__version__.split("+")[0] == "2.8.0" and torchvision.__version__.split("+")[0] == "0.23.0"' 2>/dev/null; then
    "${pip_cmd[@]}" torch==2.8.0 torchvision==0.23.0 --index-url "${RCL_TORCH_INDEX:-https://download.pytorch.org/whl/cu128}"
fi
source_path=${RCL_SOURCE:-git+https://github.com/mengwEX/rcl.git@v0.2.1-alpha.1}
"${pip_cmd[@]}" -r "$here/requirements.txt" -e "$xpl" "$source_path"
cd "$xpl/.."
python -c 'from XPolicyLab.policy.RUA.model import Model; from rcl.compact import COMPACT; print("RUA imports OK", COMPACT)'
