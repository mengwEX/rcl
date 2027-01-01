#!/usr/bin/env bash
# Read the checked-in evidence without inference, downloads or writes to the evidence directories.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="${1:-audit}"
workers="${RCL_WORKERS:-3}"
if [[ $# -gt 2 || ! "$mode" =~ ^(audit|replay)$ || ! "$workers" =~ ^[1-9][0-9]*$ ]]; then
    echo "Usage: bash scripts/verify-contact.sh [audit|replay] [STUDY|calibration] with a positive RCL_WORKERS" >&2
    exit 2
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export MUJOCO_GL="${MUJOCO_GL:-egl}" HF_HUB_OFFLINE=1
sim=.venv/bin/python
fetch=.venv-fetch/bin/python
check_study() {
    local python="$1" module="$2" detail="$3"
    shift 3
    local flags=()
    if [[ "$mode" == audit ]]; then
        python=python3
    else
        if [[ ! -x "$python" ]]; then
            echo "Missing $python. See integrations/rua/contact/README.md for simulator setup." >&2
            exit 2
        fi
        if [[ "$detail" != mcp ]]; then flags+=(--workers "$workers"); fi
        if [[ "$detail" == live ]]; then flags+=(--pixels); fi
        if [[ "$module" == contact.push_study ]]; then flags+=(--calibration); fi
    fi
    echo ">>> $python -m integrations.rua.$module $mode $* ${flags[*]}"
    "$python" -m "integrations.rua.$module" "$mode" "$@" "${flags[@]}"
}

check_additional() {
    check_study "$fetch" "tabletop.$1" live
    if [[ "$mode" == replay ]]; then "$sim" -m "integrations.rua.tabletop.${1}_replay"; fi
    if [[ "$1" == delivery ]]; then
        python3 -m integrations.rua.tabletop.pickup_audit --check
        if [[ "$mode" == replay ]]; then "$sim" -m integrations.rua.tabletop.pickup_replay; fi
    fi
}

check_calibration() {
    if [[ "$mode" == replay && ( ! -x "$sim" || ! -x "$fetch" ) ]]; then
        echo "Calibration replay needs both scripts/setup-sim.sh and scripts/setup-contact.sh." >&2
        exit 2
    fi
    check_study "$sim" contact.hands_calibration mechanical
    check_study "$sim" contact.parking mechanical
    check_study "$sim" contact.sides mechanical
    check_study "$sim" switch.calibration mechanical
    check_study "$sim" switch.posture mechanical
    check_study "$sim" switch.latency mechanical
    check_study "$sim" switch.latency mechanical --earlier
    check_study "$sim" switch.spacing mechanical
    if [[ "$mode" == replay ]]; then
        "$sim" -m integrations.rua.switch.scan_replay
        "$sim" -m integrations.rua.switch.scan_replay --signatures
    fi
    check_study "$sim" navigation.calibration mechanical
    check_study "$sim" navigation.junction_calibration mechanical
    check_study "$sim" navigation.junction_calibration mechanical --heading
    check_study "$sim" navigation.arrival mechanical
    check_study "$fetch" contact.fetch_calibration mechanical
    check_study "$fetch" tabletop.calibration mechanical
    if [[ "$mode" == replay ]]; then
        for equivalence in sequence transfer guarded selection routine; do
            "$fetch" -m integrations.rua.tabletop.calibration "$equivalence" --workers "$workers"
        done
    fi
    check_study "$fetch" tabletop.shared_calibration mechanical
    if [[ "$mode" == replay ]]; then "$fetch" -m integrations.rua.tabletop.shared_calibration patterns --workers "$workers"; fi
}

# The additional comparisons have reserved splits outside the original study registry.
selection="${2:-}"
if [[ "$selection" == calibration ]]; then
    check_calibration
    echo "$selection $mode passed"
    exit
fi
if [[ "$selection" =~ ^(followup|equivalent|effects|delivery)$ ]]; then
    check_additional "$selection"
    echo "$selection $mode passed"
    exit
fi

# Read the exact modules and variants from the same registry as the seed audit.
registry="$(python3 - "$selection" <<'PY'
import sys

from integrations.rua import inventory, records

studies = inventory.plan()
selected = sys.argv[1]
if selected and selected not in studies:
    print("Choose calibration, followup, equivalent, effects, delivery or a study from integrations/rua/experiments.csv", file=sys.stderr)
    sys.exit(2)
for name, entry in studies.items():
    if not selected or selected == name:
        env = "fetch" if name in records.FETCH+records.TABLETOP else "sim"
        print(env, entry["module"].removeprefix("integrations.rua."), entry["flag"])
PY
)"
while read -r stack module flag; do
    python="$sim"
    if [[ "$stack" == fetch ]]; then python="$fetch"; fi
    check_study "$python" "$module" live ${flag:+"$flag"}
done <<< "$registry"

if [[ -n "$selection" ]]; then
    python3 -m integrations.rua.inventory --studies "$selection"
    python3 -m integrations.rua.scorecard --studies "$selection"
    echo "$selection $mode passed"
    exit
fi

check_calibration
python3 -m integrations.rua.switch.demonstrations --check
python3 -m integrations.rua.tabletop.naming audit
python3 -m integrations.rua.tabletop.relations audit
if [[ "$mode" == replay ]]; then "$fetch" -m integrations.rua.tabletop.spelling_check --workers "$workers"; fi
python3 -m integrations.rua.tabletop.purpose audit
python3 -m integrations.rua.tabletop.retarget
python3 -m integrations.rua.tabletop.retarget --comparison
if [[ "$mode" == replay ]]; then "$fetch" -m integrations.rua.tabletop.spelling_check --prefixes --workers "$workers"; fi
if [[ "$mode" == replay ]]; then "$fetch" -m integrations.rua.tabletop.update_check --workers "$workers"; fi
check_study "$fetch" tabletop.withdrawal mechanical
check_additional followup
check_study "$fetch" tabletop.withdrawal mechanical --followup-stops
check_additional equivalent
check_additional effects
check_additional delivery
python3 -m integrations.rua.tabletop.expectation_audit --check
python3 -m integrations.rua.tabletop.expectation_audit --pickups --check
python3 -m integrations.rua.tabletop.expectation_audit --releases --check
python3 -m integrations.rua.tabletop.alias_audit audit
python3 -m integrations.rua.tabletop.alias_audit audit --comparison
if [[ "$mode" == replay ]]; then
    "$fetch" -m integrations.rua.tabletop.alias_audit replay
    "$fetch" -m integrations.rua.tabletop.alias_audit replay --comparison
fi
python3 -m integrations.rua.tabletop.completion --check
check_study "$sim" contact.mcp_traces mcp
check_study "$sim" contact.mcp_traces mcp --plans
check_study "$sim" contact.mcp_traces mcp --guides
check_study "$sim" contact.mcp_traces mcp --signs
check_study "$sim" contact.mcp_traces mcp --branches
check_study "$sim" contact.mcp_traces mcp --choices
check_study "$sim" contact.mcp_traces mcp --lessons
check_study "$sim" contact.mcp_traces mcp --delayed
check_study "$sim" contact.mcp_traces mcp --patterns
check_study "$sim" contact.mcp_traces mcp --switch
check_study "$sim" contact.mcp_traces mcp --echo
check_study "$sim" contact.mcp_traces mcp --spelling
check_study "$sim" contact.mcp_traces mcp --compact
check_study "$sim" contact.mcp_traces mcp --rules
check_study "$sim" contact.mcp_traces mcp --updates
check_study "$sim" contact.mcp_traces mcp --reconsider
python3 -m integrations.rua.inventory --check
python3 -m integrations.rua.inputs --development --check
python3 -m integrations.rua.inputs --check
python3 -m integrations.rua.diagnose overview | diff -u results/rua/rsi/redraft-development.csv -
python3 -m integrations.rua.redraft comparison --check
python3 -m integrations.rua.scorecard --check
python3 -m integrations.rua.orders --check
python3 -m integrations.rua.representative --check
python3 -m integrations.rua.inspector --check
echo "Contact and mobility $mode passed"
