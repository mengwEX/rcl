#!/usr/bin/env bash
# Install policy tooling only. No Isaac Sim, license acceptance, data or submissions.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
case "${1:---control}" in
    --agent) policy=RUA; env_dir="$root/.venv-rua" ;;
    --control) policy=RCL; env_dir="$root/.venv-dojo" ;;
    *) echo 'Usage: bash scripts/setup-dojo.sh [--agent|--control]' >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo 'Select one policy.' >&2; exit 2; }
dojo="$root/.external/RoboDojo"
adapter="$dojo/XPolicyLab/policy/$policy"
dojo_sha=c178b386181aba4caeed02c4b64d7df7d8401a38
xpl_sha=e17e8b0934d193374a1aa16d90c9f0c64ca46d2e
command -v uv >/dev/null || { echo "Install uv first." >&2; exit 2; }
if [[ ! -d "$dojo/.git" ]]; then
    mkdir -p "$root/.external"
    [[ ! -e "$dojo" ]] || { echo "Move $dojo aside first." >&2; exit 2; }
    git clone --no-checkout --filter=blob:none --no-tags https://github.com/RoboDojo-Benchmark/RoboDojo.git "$dojo"
fi
if [[ ! -f "$dojo/scripts/robodojo.sh" ]] && [[ -z "$(git -C "$dojo" ls-files | head -c 1 || true)" ]]; then
    git -C "$dojo" checkout --detach "$dojo_sha"
fi
[[ "$(git -C "$dojo" rev-parse HEAD)" == "$dojo_sha" ]] || { echo "Unexpected RoboDojo version" >&2; exit 2; }
if [[ ! -e "$dojo/XPolicyLab/.git" ]]; then
    git -C "$dojo" submodule update --init --depth 1 -- XPolicyLab
fi
[[ "$(git -C "$dojo/XPolicyLab" rev-parse HEAD)" == "$xpl_sha" ]] || { echo "Unexpected XPolicyLab version" >&2; exit 2; }
mkdir -p "$adapter"
src="$root/integrations/robodojo/policy/$policy"
files=("$src"/*.py "$src"/*.sh "$src"/*.yml "$src"/*.json "$src"/requirements.txt "$src"/README.md)
for f in "${files[@]}"; do
    dst="$adapter/${f##*/}"
    if [[ -e "$dst" ]] && ! cmp -s "$f" "$dst"; then
        echo "Review the existing adapter file before replacing it: $dst" >&2
        exit 2
    fi
done
for f in "${files[@]}"; do if [[ ! -e "$adapter/${f##*/}" ]]; then cp -L "$f" "$adapter/"; fi; done
if [[ ! -x "$env_dir/bin/python" ]]; then uv venv --python 3.11 "$env_dir"; fi
export PATH="$env_dir/bin:$PATH"
export RCL_USE_UV=1 RCL_SOURCE="$root"
bash "$adapter/install.sh"
uv pip check --python "$env_dir/bin/python"
echo "Ready. Run source $env_dir/bin/activate"
