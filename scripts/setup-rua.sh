#!/usr/bin/env bash
# Replay needs only a CPU. --model adds the local vision-language operator.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --model ) ]]; then
    echo "Usage: bash scripts/setup-rua.sh [--model]" >&2
    exit 2
fi
command -v uv >/dev/null || { echo "Install uv first." >&2; exit 2; }
env_dir="$root/.venv-rua"
if [[ ! -x "$env_dir/bin/python" ]]; then uv venv --python 3.11 "$env_dir"; fi
python="$env_dir/bin/python"
uv pip install --python "$python" -e . numpy==1.26.4 scipy==1.13.1 PyYAML==6.0.5 \
    opencv-python-headless==4.10.0.84 mujoco==3.1.6 Pillow==13.0.0 imageio-ffmpeg==0.8.2
"$python" -m integrations.rua.assets
if [[ "${1:-}" == --model ]]; then
    uv pip install --python "$python" torch==2.8.0 torchvision==0.23.0 \
        --index-url "${RCL_TORCH_INDEX:-https://download.pytorch.org/whl/cu128}"
    uv pip install --python "$python" -r integrations/rua/requirements-model.txt mcp==2.4.1
fi
uv pip check --python "$python"
echo "Ready. Run source .venv-rua/bin/activate"
