#!/usr/bin/env bash
# Local, read-only evidence checks. No downloads, inference, license changes or submissions.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mode="${1:---offline}"
workers="${RCL_WORKERS:-4}"
case "$mode" in
    --offline|--humanoid|--arms|--agent|--contact|--all) ;;
    *) echo "Usage: bash scripts/verify.sh [--offline|--humanoid|--arms|--agent|--contact|--all]" >&2; exit 2 ;;
esac
[[ $# -le 1 && "$workers" =~ ^[1-9][0-9]*$ ]] || { echo "Use one mode and a positive RCL_WORKERS." >&2; exit 2; }

export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export MUJOCO_GL="${MUJOCO_GL:-egl}" HF_HUB_OFFLINE=1
sim=.venv/bin/python
arms=.venv-rua/bin/python
run_module() {
    local python="$1"
    shift
    echo ">>> $python -m $*"
    "$python" -m "$@"
}

if [[ "$mode" == --offline || "$mode" == --all ]]; then
    run_module python3 unittest discover -q
    run_module python3 benchmarks.audit
    run_module python3 benchmarks.walking audit
    run_module python3 integrations.rua.walking audit --development
    run_module python3 integrations.rua.walking audit
    run_module python3 integrations.rua.step_directions audit --development
    run_module python3 integrations.rua.step_directions audit
    run_module python3 integrations.rua.buttons.calibration audit
    run_module python3 integrations.rua.buttons.requests audit --development
    run_module python3 integrations.rua.buttons.requests audit
    run_module python3 integrations.rua.buttons.names audit --development
    run_module python3 integrations.rua.buttons.names audit
    run_module python3 integrations.rua.buttons.timing audit --development
    run_module python3 integrations.rua.buttons.timing audit
    for robot in g1 h1 h1hand x5; do
        run_module python3 integrations.rua.move_choices audit "$robot" --development
        run_module python3 integrations.rua.move_choices audit "$robot"
        run_module python3 integrations.rua.move_context audit "$robot" --development
        run_module python3 integrations.rua.move_context audit "$robot"
        run_module python3 integrations.rua.move_controls audit "$robot" --development
        run_module python3 integrations.rua.move_controls audit "$robot"
        run_module python3 integrations.rua.move_intents audit "$robot" --development
        run_module python3 integrations.rua.move_intents audit "$robot"
        run_module python3 integrations.rua.move_effects audit "$robot" --development
        run_module python3 integrations.rua.move_effects audit "$robot"
        run_module python3 integrations.rua.move_cues audit "$robot" --development
        run_module python3 integrations.rua.move_cues audit "$robot"
        run_module python3 integrations.rua.move_plans audit "$robot" --development
        run_module python3 integrations.rua.move_groups audit "$robot" --development
        run_module python3 integrations.rua.move_plans audit "$robot" --development --wording
        run_module python3 integrations.rua.move_plans audit "$robot"
        run_module python3 integrations.rua.move_groups audit "$robot"
        run_module python3 integrations.rua.height_bounds "$robot"
        run_module python3 integrations.rua.move_plans audit "$robot" --wording
    done
    run_module python3 benchmarks.index_revision audit --development
    run_module python3 benchmarks.index_revision audit
    run_module python3 benchmarks.index_hold audit --development
    run_module python3 benchmarks.index_hold audit
    run_module python3 benchmarks.hand_wait audit --development
    run_module python3 benchmarks.hand_wait audit
    run_module python3 examples.stream
    run_module python3 integrations.rua.report
    run_module python3 integrations.rua.regression
    run_module python3 integrations.rua.rsi audit
    run_module python3 integrations.rua.rsi_confirm audit --wording
    run_module python3 integrations.rua.repair audit
    run_module python3 integrations.rua.targeting audit
    run_module python3 integrations.rua.call_examples audit
    run_module python3 integrations.rua.retry audit
    run_module python3 integrations.rua.retry_live audit
    run_module python3 integrations.rua.fingertips audit --development
    run_module python3 integrations.rua.fingertips audit
    run_module python3 integrations.robodojo.audit --offline-only
fi

if [[ "$mode" == --humanoid || "$mode" == --all ]]; then
    [[ -x "$sim" ]] || { echo "Run bash scripts/setup-sim.sh first." >&2; exit 2; }
    run_module "$sim" unittest discover -q
    for model in h1hand counts mm; do
        run_module "$sim" examples.durations --model "$model"
        run_module "$sim" examples.roles --model "$model"
    done
    run_module "$sim" examples.revision
    run_module "$sim" examples.walk
    run_module "$sim" examples.pad_copy
    run_module "$sim" benchmarks.walking replay
    run_module "$sim" integrations.rua.walking replay --development
    run_module "$sim" integrations.rua.walking replay
    run_module "$sim" integrations.rua.step_directions replay --development
    run_module "$sim" integrations.rua.step_directions replay
    for robot in g1 h1 h1hand; do
        run_module "$sim" integrations.rua.move_choices replay "$robot" --development
        run_module "$sim" integrations.rua.move_choices replay "$robot"
        run_module "$sim" integrations.rua.move_context replay "$robot" --development
        run_module "$sim" integrations.rua.move_context replay "$robot"
        run_module "$sim" integrations.rua.move_controls replay "$robot" --development
        run_module "$sim" integrations.rua.move_controls replay "$robot"
        run_module "$sim" integrations.rua.move_intents replay "$robot" --development
        run_module "$sim" integrations.rua.move_intents replay "$robot"
        run_module "$sim" integrations.rua.move_effects replay "$robot" --development
        run_module "$sim" integrations.rua.move_effects replay "$robot"
        run_module "$sim" integrations.rua.move_cues replay "$robot" --development
        run_module "$sim" integrations.rua.move_cues replay "$robot"
        run_module "$sim" integrations.rua.move_plans replay "$robot" --development
        run_module "$sim" integrations.rua.move_groups replay "$robot" --development
        run_module "$sim" integrations.rua.move_plans replay "$robot" --development --wording
        run_module "$sim" integrations.rua.move_plans replay "$robot"
        run_module "$sim" integrations.rua.move_groups replay "$robot"
        run_module "$sim" integrations.rua.move_plans replay "$robot" --wording
    done
    run_module "$sim" benchmarks.index_pad replay
    run_module "$sim" benchmarks.index_pad replay --rotation
    run_module "$sim" benchmarks.index_revision replay --development
    run_module "$sim" benchmarks.index_revision replay
    run_module "$sim" benchmarks.index_hold replay --development
    run_module "$sim" benchmarks.index_hold replay
    run_module "$sim" benchmarks.hand_wait replay --development
    run_module "$sim" benchmarks.hand_wait replay
    run_module "$sim" integrations.rua.fingertips replay --development
    run_module "$sim" integrations.rua.fingertips replay
    for trial in h1hand g1 targeting follow; do
        run_module "$sim" benchmarks.replay --manual "results/manual/vision/$trial.jsonl"
    done
    run_module "$sim" integrations.rua.gestures replay
    run_module "$sim" integrations.rua.review replay
    for study in agreement grouping rsi repair; do
        run_module "$sim" "integrations.rua.$study" replay --workers "$workers"
    done
    run_module "$sim" integrations.rua.rsi_confirm replay --wording --workers "$workers"
    run_module "$sim" integrations.rua.targeting replay --workers "$workers"
    run_module "$sim" integrations.rua.call_examples replay --workers "$workers"
    run_module "$sim" integrations.rua.retry replay --workers "$workers"
    run_module "$sim" benchmarks.audit --physics --workers "$workers"
fi

if [[ "$mode" == --arms || "$mode" == --all ]]; then
    [[ -x "$arms" ]] || { echo "Run bash scripts/setup-rua.sh first." >&2; exit 2; }
    for stage in initial examples lines holdout; do
        run_module "$arms" integrations.rua.replay --stage "$stage"
    done
    run_module "$arms" integrations.rua.transfer --replay
    run_module "$arms" integrations.rua.buttons.calibration replay
    run_module "$arms" integrations.rua.buttons.requests replay --development
    run_module "$arms" integrations.rua.buttons.requests replay
    run_module "$arms" integrations.rua.buttons.names replay --development
    run_module "$arms" integrations.rua.buttons.names replay
    run_module "$arms" integrations.rua.buttons.timing replay --development
    run_module "$arms" integrations.rua.buttons.timing replay
    run_module "$arms" integrations.rua.move_choices replay x5 --development
    run_module "$arms" integrations.rua.move_choices replay x5
    run_module "$arms" integrations.rua.move_context replay x5 --development
    run_module "$arms" integrations.rua.move_context replay x5
    run_module "$arms" integrations.rua.move_controls replay x5 --development
    run_module "$arms" integrations.rua.move_controls replay x5
    run_module "$arms" integrations.rua.move_intents replay x5 --development
    run_module "$arms" integrations.rua.move_intents replay x5
    run_module "$arms" integrations.rua.move_effects replay x5 --development
    run_module "$arms" integrations.rua.move_effects replay x5
    run_module "$arms" integrations.rua.move_cues replay x5 --development
    run_module "$arms" integrations.rua.move_cues replay x5
    run_module "$arms" integrations.rua.move_plans replay x5 --development
    run_module "$arms" integrations.rua.move_groups replay x5 --development
    run_module "$arms" integrations.rua.move_plans replay x5 --development --wording
    run_module "$arms" integrations.rua.move_plans replay x5
    run_module "$arms" integrations.rua.move_groups replay x5
    run_module "$arms" integrations.rua.move_plans replay x5 --wording
    run_module "$arms" integrations.rua.pointing --backend mujoco --development --audit
    for engine in mujoco isaac; do
        run_module "$arms" integrations.rua.pointing --backend "$engine" --audit
        run_module "$arms" integrations.rua.pointing --backend "$engine" --audit --settling
    done
    run_module "$arms" integrations.robodojo.audit
fi

if [[ "$mode" == --agent || "$mode" == --all ]]; then
    [[ -x "$arms" && -d .external/rua && -d .external/RoboDojo/XPolicyLab/policy/RUA ]] || {
        echo "Run bash scripts/setup-rua.sh and bash scripts/setup-dojo.sh --agent first." >&2; exit 2;
    }
    run_module "$arms" unittest integrations.robodojo.test_policy -q
    run_module "$arms" integrations.robodojo.bridge --replay
    run_module "$arms" integrations.robodojo.interrupt --replay --compare results/robodojo/interrupt-before.json
    run_module "$arms" integrations.robodojo.revise --replay
    run_module "$arms" integrations.robodojo.origins --replay
    run_module "$arms" integrations.rua.addressing --replay
fi
if [[ "$mode" == --contact || "$mode" == --all ]]; then
    [[ -x "$sim" && -x .venv-fetch/bin/python ]] || {
        echo "Run bash scripts/setup-sim.sh and bash scripts/setup-contact.sh first." >&2; exit 2;
    }
    run_module .venv-fetch/bin/python unittest discover -q
    bash scripts/verify-contact.sh replay
fi
echo "Passed $mode"
