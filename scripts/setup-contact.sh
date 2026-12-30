#!/usr/bin/env bash
# Stock Gymnasium-Robotics Fetch calibration, replay and recording. Keep MuJoCo
# separate from HumanoidBench. Only live operator calls need setup-rua.sh --model.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
if [[ $# -ne 0 ]]; then
    echo "Usage: bash scripts/setup-contact.sh" >&2
    exit 2
fi
command -v uv >/dev/null || { echo "Install uv first." >&2; exit 2; }
env_dir="$root/.venv-fetch"
if [[ ! -x "$env_dir/bin/python" ]]; then uv venv --python 3.12 "$env_dir"; fi
python="$env_dir/bin/python"
uv pip install --python "$python" -e . gymnasium==1.4.0 gymnasium-robotics==1.4.3 \
    mujoco==4.2.0 numpy==2.6.0 Pillow==13.0.0 imageio-ffmpeg==0.8.2 jsonschema==4.26.0 mcp==2.4.1
uv pip check --python "$python"
echo "Ready. Run source .venv-fetch/bin/activate"
