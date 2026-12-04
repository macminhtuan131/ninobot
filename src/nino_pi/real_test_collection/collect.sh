#!/usr/bin/env bash
set -eo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
action="${1:-}"
if [[ $# != 2 || ! "$action" =~ ^(prepare|check|ready|record|seal)$ ]]; then
    echo "Dùng: bash collect.sh prepare {stationary|straight|yaw|rigid_bump|soft_cable}" >&2
    echo "     bash collect.sh {check|ready|record|seal} THU_MUC_LUOT" >&2
    exit 2
fi
if [[ "$action" == prepare || "$action" == seal ]]; then
    exec /usr/bin/python3 "$here/session.py" "$@"
fi

if [[ "$action" != check ]]; then
    source "$here/../../scripts/env.sh"
    export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
    export ROS_AUTOMATIC_DISCOVERY_RANGE="${ROS_AUTOMATIC_DISCOVERY_RANGE:-SUBNET}"
fi
collector="${NINO_COLLECTOR_ROOT:-$HOME/nino_runtime/real_to_sim_collection_20261118_v1}"
export PYTHONPATH="$collector${PYTHONPATH:+:$PYTHONPATH}"
if [[ "$action" == ready || "$action" == record ]]; then
    /usr/bin/python3 "$here/session.py" ready "$2"
    [[ "$action" == ready ]] && exit 0
fi
case_dir="$(realpath -e -- "$2")"
args=(--config "$case_dir/topics.json" --session "$case_dir/session.json"
      --qos "$case_dir/qos.yaml" --output "$case_dir/raw")
[[ "$action" == check ]] && args+=(--check)
exec /usr/bin/python3 -m nino_pi.collect_real_data "${args[@]}"
