#!/usr/bin/env bash
# Local, fixed Agent-track plan. Does not submit, upload, register or modify a policy.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mode="${1:---dry-run}"
case "$mode" in
    --dry-run|--probe|--run) ;;
    *) echo "Usage: bash scripts/run-dojo.sh [--dry-run|--probe|--run]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || exit 2
dojo="${RCL_DOJO:-$root/.external/RoboDojo}"
policy="${RCL_POLICY_ENV:-$root/.venv-rua}"
sim="${RCL_SIM_ENV:-robodojo}"
out="${RCL_OUTPUT:-$root/runs/dojo-$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$(dirname "$out")"
mkdir "$out"
out="$(cd "$out" && pwd)"
if [[ "$mode" != --dry-run ]]; then
    if [[ "${CONDA_DEFAULT_ENV:-}" == "$sim" ]]; then
        probe=(python)
    else
        probe=(conda run --no-capture-output -n "$sim" python)
    fi
    # Kit can exit zero on a missing device. Require a marker after RGB readback.
    probe_status=0
    "${probe[@]}" "$root/integrations/robodojo/camera.py" >"$out/camera.log" 2>&1 || probe_status=$?
    if ! python3 -I "$root/integrations/robodojo/camera_report.py" "$out" "$probe_status"; then
        echo "No usable Isaac RGB frame. No benchmark started. Inspect $out/camera.log" >&2
        exit 3
    fi
    echo "Rendering probe passed. See $out/camera.log"
    [[ "$mode" == --run ]] || exit 0
    ckpt="$dojo/XPolicyLab/policy/RUA/checkpoints/RoboDojo-qwen3vl-arx_x5-ee-0"
    (cd "$dojo"; "$policy/bin/python" -m XPolicyLab.policy.RUA.download_checkpoint --verify "$ckpt")
fi
cd "$dojo"
[[ -f XPolicyLab/policy/RUA/model.py ]] || { echo 'Run bash scripts/setup-dojo.sh --agent first.' >&2; exit 2; }
flags=(--policy-dir XPolicyLab/policy/RUA --env-cfg arx_x5 --action-type ee --seed 0
       --ckpt qwen3vl --policy-env "$policy" --eval-env "$sim" --eval-num native
       --dimension generalization,memory,precision,long-horizon
       --summary "$out/summary.json" --markdown "$out/summary.md")
if [[ "$mode" == --dry-run ]]; then flags+=(--dry-run); fi
bash scripts/robodojo.sh benchmark "${flags[@]}" >"$out/runner.log" 2>&1 || {
    tail -15 "$out/runner.log" >&2
    exit 1
}
python3 - "$out/summary.json" "$mode" <<'PY'
import json
import sys
with open(sys.argv[1]) as f:
    s = json.load(f)
print(sys.argv[1], s["counts"])
expected = "DRY_RUN" if sys.argv[2] == "--dry-run" else "PASS"
if (s["counts"].get(expected, 0) != 46 or len({r["task"] for r in s["results"]}) != 46
        or any(r["status"] != expected for r in s["results"])):
    raise SystemExit("Expected 46 configurations for the four Agent dimensions on this revision")
PY
