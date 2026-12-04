"""Create, inspect and seal Nino real test sessions."""
import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import tempfile
import time


HERE = Path(__file__).resolve().parent
RECIPES = ("stationary", "straight", "yaw", "rigid_bump", "soft_cable")
CORE_TOPICS = {
    "/imu/data": ("sensor_msgs/msg/Imu", "Raw IMU in sensor frame"),
    "/motor_fb": ("sensor_msgs/msg/JointState", "Raw named wheel position and speed"),
    "/motor_status": ("std_msgs/msg/UInt8", "Firmware flags and feedback freshness"),
}
MOTION_TOPICS = {
    "/teleop/cmd_vel": ("geometry_msgs/msg/Twist", "Keyboard reference"),
    "/cmd_vel": ("geometry_msgs/msg/Twist", "Final ROS request; receipt is not firmware execution"),
    "/teleop/status": ("std_msgs/msg/String", "Guard status, limits, owner and fault context"),
}
OPTIONAL_TOPICS = {
    "/motor_enable": "Enable/disable request",
    "/cmd_torque": "Competing torque request",
    "/cmd_mit": "Competing MIT request",
    "/joint_states": "Derived wheel feedback",
    "/imu/bridge": "Derived IMU",
    "/imu/debug": "Driver IMU diagnostics",
    "/odom": "Estimator context",
    "/odom/unfiltered": "Encoder odometry",
    "/tf": "Dynamic transforms",
    "/tf_static": "Declared sensor transforms",
    "/scan_raw": "Optional LiDAR context",
    "/scan": "Optional scan consumed by another stack",
    "/collision_monitor_state": "Monitor state if present",
    "/diagnostics": "System diagnostics",
}


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def load(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def required_topics(recipe):
    return CORE_TOPICS if recipe == "stationary" else CORE_TOPICS | MOTION_TOPICS


def prepare(recipe):
    parent = Path(os.environ.get("NINO_TRIALS_DIR", HERE.parent.parent / "real_data" / "sim_calibration"))
    parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    case = Path(tempfile.mkdtemp(prefix=f"{recipe}_{now:%Y%m%dT%H%M%SZ}_", dir=parent))
    required = required_topics(recipe)
    topics = [dict(name=name, required=True, purpose=purpose)
              for name, (_, purpose) in required.items()]
    topics.extend(dict(name=name, required=False, purpose=purpose)
                  for name, purpose in OPTIONAL_TOPICS.items())
    save(case / "topics.json", dict(schema_version=1, profile_id=f"nino_real_test_{recipe}_v1",
         duration_s=60, max_session_mb=256, reserve_disk_mb=1024, storage_id="sqlite3", topics=topics))
    save(case / "session.json", dict(schema_version=1, session_id=case.name, recipe=recipe,
         date_utc=now.isoformat(), backend="stationary_observer" if recipe == "stationary" else "guarded_firmware_velocity",
         operator=None, condition_id=None, repetition=None, split=None,
         surface_and_condition=None, load_kg_and_position=None, caster_initial_angles_or_description=None,
         geometry=dict(wheel_radius_unloaded_left_right_m=None, loaded_rolling_radius_left_right_m=None,
             wheel_track_m=None, mass_kg=None, loaded_ground_clearance_m=None, caster_diameter_m=None,
             caster_trail_m=None, method_and_uncertainty=None),
         imu_mount_frame_and_evidence=None, firmware_identity=None,
         battery_or_supply_context=None, actual_reference_limits_and_evidence=None))
    save(case / "trial.json", dict(schema_version=1, session_id=case.name, outcome=None,
         outcome_options=["completed", "blocked", "stalled", "aborted", "unknown"],
         stop_reason=None, obstacle=dict(id=None, material=None, diameter_m=None,
             exposed_height_m=None, width_m=None, length_m=None, approach_angle_deg=None,
             start_to_obstacle_m=None, attachment=None, slack_or_tension_description=None, deformed_or_shifted=None,
             position_after_m=None, measurement_uncertainty_m=None),
         body_reference=dict(method=None, marker_and_floor_axes=None, start_xy_m=None,
             end_xy_m=None, start_yaw_deg=None, end_yaw_deg=None, uncertainty_m=None,
             time_series_reference=None),
         events=[], event_example=dict(name="contact_observed", source="operator",
             time_s=None, clock_and_origin=None, uncertainty_s=None),
         notes=None, physical_calibration_accepted=False, td3_replay_eligible=False))
    shutil.copyfile(HERE / "qos.yaml", case / "qos.yaml")
    shutil.copyfile(HERE / "recipes" / (recipe + ".md"), case / "Bai_thu.md")
    if recipe != "stationary":
        shutil.copyfile(HERE / "teleop_low_speed.yaml", case / "teleop_low_speed.yaml")
    print(case.resolve())


def validate_graph(required, endpoints):
    issues = []
    for name, (type_name, _) in required.items():
        publishers = endpoints[name]
        if not publishers or {p["type"] for p in publishers} != {type_name}:
            issues.append(f"{name}: cần publisher kiểu {type_name}")
        if name == "/cmd_vel" and (len(publishers) != 1 or publishers[0]["node"] != "/teleop_guard"):
            issues.append("/cmd_vel: cần đúng một publisher /teleop_guard")
        if name == "/teleop/cmd_vel" and (
            len(publishers) != 1 or publishers[0]["node"] != "/nino_teleop_keyboard"
        ):
            issues.append("/teleop/cmd_vel: cần đúng một publisher /nino_teleop_keyboard")
    return issues


def ready(case):
    import rclpy

    session = load(case / "session.json")
    recipe = session["recipe"]
    if recipe not in RECIPES:
        raise SystemExit("Tên bài thu không có trong bộ cấu hình.")
    required = required_topics(recipe)
    config_required = {row["name"] for row in load(case / "topics.json")["topics"] if row["required"]}
    if not required.keys() <= config_required:
        raise SystemExit("topics.json thiếu kênh bắt buộc của bài thu.")
    rclpy.init()
    node = rclpy.create_node("nino_collection_preflight")
    try:
        until = time.monotonic() + 4
        while time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=0.15)
        endpoints = {}
        for name in required:
            endpoints[name] = [
                dict(node=f"{entry.node_namespace.rstrip('/')}/{entry.node_name}", type=entry.topic_type)
                for entry in node.get_publishers_info_by_topic(name)
            ]
    finally:
        node.destroy_node()
        rclpy.shutdown()
    issues = validate_graph(required, endpoints)
    snapshot = dict(domain=os.environ.get("ROS_DOMAIN_ID", "0"), publishers=endpoints, issues=issues)
    save(case / "preflight.json", snapshot)
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    if issues:
        raise SystemExit("Chưa đủ topic/owner. Kiểm tra overlay, ROS domain, Agent và nguồn USB.")
    print("Graph đạt. Kiểm mẫu mới và trạng thái guard theo README trước khi thao tác.")


def seal(case):
    raw = case / "raw"
    hashes = load(raw / "sha256.json")
    manifest = load(raw / "manifest.json")
    if manifest.get("status") not in ("captured_not_calibrated", "incomplete"):
        raise SystemExit("Recorder chưa có kết quả cuối phiên.")
    data_hashes = {name: expected for name, expected in hashes.items()
                   if name not in {"collector_source", "audit_source"}}
    if "manifest.json" not in data_hashes:
        raise SystemExit("Raw checksum thiếu manifest.json.")
    for name, expected in data_hashes.items():
        path = (raw / name).resolve()
        if not path.is_relative_to(raw.resolve()) or digest(path) != expected:
            raise SystemExit("Sai checksum raw: " + name)
    trial = load(case / "trial.json")
    if trial.get("session_id") != load(raw / "session.json").get("session_id"):
        raise SystemExit("trial.json và dữ liệu raw khác session_id.")
    if trial.get("outcome") not in trial["outcome_options"]:
        raise SystemExit("Điền outcome trong trial.json trước khi seal.")
    for name in ("manifest.json", "sha256.json"):
        trial[f"raw_{name.removesuffix('.json')}_sha256"] = digest(raw / name)
    save(case / "trial.json", trial)
    paths = [p for p in case.iterdir() if p.is_file() and p.name != "annotation_sha256.json"]
    snapshot = case / "config_snapshot"
    if snapshot.is_dir():
        paths.extend(p for p in snapshot.rglob("*") if p.is_file())
    save(case / "annotation_sha256.json", {str(p.relative_to(case)): digest(p) for p in sorted(paths)})
    print(f"Đã kiểm hash và lưu annotation. Trạng thái raw: {manifest['status']}")
    if manifest["status"] == "incomplete":
        print("Giữ phiên làm chẩn đoán. Xem raw/manifest.json để biết mục còn thiếu.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("prepare").add_argument("recipe", choices=RECIPES)
    for action in ("ready", "seal"):
        sub.add_parser(action).add_argument("case", type=Path)
    options = parser.parse_args()
    if options.action == "prepare":
        prepare(options.recipe)
    elif options.action == "ready":
        ready(options.case.resolve(strict=True))
    else:
        seal(options.case.resolve(strict=True))


if __name__ == "__main__":
    main()
