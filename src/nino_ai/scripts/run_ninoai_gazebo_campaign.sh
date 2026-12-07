#!/usr/bin/env bash
set -eo pipefail

NINO_AI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$NINO_AI_DIR/../.." && pwd)"
cd "$REPO_ROOT"

# Source ROS 2 Jazzy and workspace overlay before enabling strict nounset.
source /opt/ros/jazzy/setup.bash
if [[ -f "$REPO_ROOT/install/setup.bash" ]]; then
    source "$REPO_ROOT/install/setup.bash"
fi

export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-139}"
export ROS_AUTOMATIC_DISCOVERY_RANGE="${ROS_AUTOMATIC_DISCOVERY_RANGE:-LOCALHOST}"
export GZ_IP="${GZ_IP:-127.0.0.1}"

export PYTHONPATH="$NINO_AI_DIR:$REPO_ROOT/src/nino_control:$REPO_ROOT/src/nino_rl${PYTHONPATH:+:$PYTHONPATH}"

PYTHON_BIN="${PYTHON_BIN:-$REPO_ROOT/.venv/bin/python}"
CONFIG_YAML="${CONFIG_YAML:-$NINO_AI_DIR/config/gazebo_shared_075ms.yaml}"
OUT_DIR="${OUT_DIR:-$REPO_ROOT/rl_runs/ninoai_gazebo_campaign}"
STAGE="${STAGE:-all}"
DEVICE="${DEVICE:-cuda}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-10}"

if [[ ! -x "$PYTHON_BIN" ]]; then
    echo "[NINO_AI_CAMPAIGN] ERROR: Python executable not found: $PYTHON_BIN" >&2
    exit 1
fi
if [[ ! -f "$CONFIG_YAML" ]]; then
    echo "[NINO_AI_CAMPAIGN] ERROR: Config YAML not found: $CONFIG_YAML" >&2
    exit 1
fi

mkdir -p "$OUT_DIR"

has_resumable_checkpoint() {
    local root="$1"
    [[ -f "$root/train_rl/latest_checkpoint/model.pt" ]] || \
    [[ -f "$root/latest_checkpoint/model.pt" ]] || \
    [[ -f "$root/train_rl/best_model/model.pt" ]] || \
    [[ -f "$root/best_model/model.pt" ]]
}

EXTRA_ARGS=("$@")

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    export GZ_PARTITION="nino_ai_campaign_p${attempt}_$$"
    ATTEMPT_LOG="$OUT_DIR/campaign_attempt_${attempt}.log"

    CMD=(
        "$PYTHON_BIN" -u -m nino_ai.gazebo_trainer
        --config "$CONFIG_YAML"
        --out-dir "$OUT_DIR"
        --stage "$STAGE"
        --device "$DEVICE"
    )

    if has_resumable_checkpoint "$OUT_DIR"; then
        CMD+=(--resume "$OUT_DIR")
    fi

    if (( ${#EXTRA_ARGS[@]} > 0 )); then
        CMD+=("${EXTRA_ARGS[@]}")
    fi

    echo "[NINO_AI_CAMPAIGN] Attempt ${attempt}/${MAX_ATTEMPTS}: GZ_PARTITION=${GZ_PARTITION} ROS_DOMAIN_ID=${ROS_DOMAIN_ID}"
    set +e
    "${CMD[@]}" 2>&1 | tee "$ATTEMPT_LOG"
    rc=${PIPESTATUS[0]}
    set -e

    if (( rc == 0 )); then
        echo "[NINO_AI_CAMPAIGN] Completed cleanly on attempt ${attempt}."
        exit 0
    fi

    echo "[NINO_AI_CAMPAIGN] Attempt ${attempt} exited with code ${rc}; retrying in 5s with --resume if available..." >&2
    sleep 5
done

echo "[NINO_AI_CAMPAIGN] ERROR: Exhausted ${MAX_ATTEMPTS} attempts." >&2
exit 1
