#!/usr/bin/env bash
# Install into the selected policy Python. No simulator, system libraries or data.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
xpl="$(cd "$here/../.." && pwd)"
[[ -f "$xpl/model_template.py" ]] || { echo "Install inside XPolicyLab/policy/RCL." >&2; exit 2; }
pip_cmd=(python -m pip install)
if [[ "${RCL_USE_UV:-}" == 1 ]]; then
    pip_cmd=(uv pip install --python "$(command -v python)")
fi
if ! python -c 'import torch; assert torch.__version__.split("+")[0] == "2.8.0"' 2>/dev/null; then
    "${pip_cmd[@]}" torch==2.8.0 --index-url "${RCL_TORCH_INDEX:-https://download.pytorch.org/whl/cpu}"
fi
source_path=${RCL_SOURCE:-git+https://github.com/mengwEX/rcl.git@e390dece99ab844e9567d7be636aa0c1273519a8}
"${pip_cmd[@]}" -r "$here/requirements.txt" -e "$xpl" "$source_path"
cd "$xpl/.."
python -c 'from XPolicyLab.policy.RCL.model import Model; from rcl import dual; print("RCL policy imports OK")'
