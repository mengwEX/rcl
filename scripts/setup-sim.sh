#!/usr/bin/env bash
# Make an isolated CPU runtime. The upstream environment and weights stay outside Git.
set -euo pipefail
cd "$(dirname "$0")/.."
ref=cb1189039151c8aadaaa987b442da54383c87fab
dest="${RCL_HB_PATH:-.external/humanoid-bench}"
if [[ ! -e "$dest" ]]; then
    git init -q "$dest"
    git -C "$dest" remote add origin https://github.com/carlosferrazza/humanoid-bench.git
    git -C "$dest" fetch --depth=1 origin "$ref"
    git -C "$dest" checkout -q --detach FETCH_HEAD
fi
if [[ "$(git -C "$dest" rev-parse HEAD)" != "$ref" ]]; then
    echo "Expected HumanoidBench $ref in $dest. Set RCL_HB_PATH to a fresh checkout." >&2
    exit 1
fi
if command -v uv >/dev/null; then
    [[ -x .venv/bin/python ]] || uv venv .venv --python 3.12
    install=(uv pip install --python .venv/bin/python)
else
    [[ -x .venv/bin/python ]] || python3 -m venv .venv
    install=(.venv/bin/python -m pip install)
fi
"${install[@]}" -r requirements-sim.txt
"${install[@]}" 'torch==2.8.0+cpu' --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python -m rcl.sim tree --task reach --seed 0
