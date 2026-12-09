from __future__ import annotations

import csv
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import torch
import yaml

import nino_ai
from nino_ai.config_loader import (
    NinoAIExperimentConfig,
    load_experiment_config,
    validate_experiment_config,
)
from nino_ai.contracts import (
    FEATURE_DIM,
    PRED_STATE_DIM,
    OperatingEnvelope,
    ReplayTransition,
    SafetyAction,
    SafetyVerdict,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.convergence import BestConvergenceTracker, CSV_COLUMNS
from nino_ai.export_npz import NumpyNinoAIActor, export_ninoai_actor_npz
from nino_ai.fair_benchmark import (
    DEFAULT_ID_REF_CSV,
    DEFAULT_OOD_REF_CSV,
    EPISODE_CSV_COLUMNS,
    _build_arm_runtime,
    generate_benchmark_artifacts,
    load_torque_rl_reference,
    run_fair_benchmark,
)
from nino_ai.gazebo_env import (
    GRAVITY_M_S2,
    CausalCorridorEstimator,
    CorridorEstimatorConfig,
    GazeboStepInfo,
    ImuParityTracker,
    NinoAIGazeboEnv,
    NominalPathFollower,
    PathFollowerConfig,
    compute_episode_metrics,
)
from nino_ai.gazebo_trainer import (
    DEFAULT_GOVERNOR_PRESETS,
    FloorBoundedCandidateGenerator,
    GovernorPreset,
    TrajectoryArchiveEpisode,
    _reencode_episode_for_sac,
    _resolve_rl_eval_model,
    _resolve_rl_resume_model,
    load_trajectory_archive,
    load_world_model_bundle,
    make_governor_from_preset,
    save_trajectory_archive,
    save_world_model_bundle,
    stage_calibrate,
    stage_export,
    stage_world_model,
)
from nino_ai.history import CausalHistoryBuffer, GRUTemporalEncoder, extract_physics_features
from nino_ai.learning import RecurrentSAC, RecurrentSACConfig
from nino_ai.ood_worlds import (
    ALL_WORLD_SPECS,
    ID_WORLD_SPECS,
    OOD_CABLE_SPECS,
    OOD_SCENARIO_SPECS,
    prepare_world_assets,
)
from nino_ai.runtime import ControllerMode, NinoAIRuntime, RuntimeStepTrace
from nino_ai.safety import SafetySupervisor
from nino_ai.world_model import NinoWorldEnsemble, NominalClosedLoopDynamics

NINO_AI_ROOT = Path(__file__).resolve().parents[1]
SHARED_CFG_PATH = NINO_AI_ROOT / "config" / "gazebo_shared_075ms.yaml"
EFFORT_DRIVE_CFG_PATH = NINO_AI_ROOT / "config" / "effort_drive_matched_075ms.yaml"
LAUNCH_PATH = NINO_AI_ROOT / "launch" / "nino_ai_gazebo.launch.py"


def _synthetic_hall_scan(
    x_base: float,
    y_base: float,
    yaw_base: float,
    *,
    hall_half_width: float = 2.0,
    x_min: float = -2.0,
    x_max: float = 12.0,
    laser_offset_x: float = 0.20,
    num_samples: int = 360,
) -> tuple[np.ndarray, float, float]:
    lx = x_base + laser_offset_x * math.cos(yaw_base)
    ly = y_base + laser_offset_x * math.sin(yaw_base)
    angle_min = -math.pi
    angle_inc = (2.0 * math.pi) / num_samples
    ranges = np.empty(num_samples, dtype=np.float64)

    for i in range(num_samples):
        phi = angle_min + i * angle_inc
        alpha = yaw_base + phi
        dx = math.cos(alpha)
        dy = math.sin(alpha)
        candidates: list[float] = []
        if dy > 1e-6:
            candidates.append((hall_half_width - ly) / dy)
        elif dy < -1e-6:
            candidates.append((-hall_half_width - ly) / dy)
        if dx > 1e-6:
            candidates.append((x_max - lx) / dx)
        elif dx < -1e-6:
            candidates.append((x_min - lx) / dx)
        pos = [d for d in candidates if d > 0.08]
        r = min(pos) if pos else 12.0
        ranges[i] = min(12.0, r)
    return ranges, angle_min, angle_inc


def test_config_loader_075ms_parity_sha_and_strict_rejection(tmp_path: Path) -> None:
    assert OperatingEnvelope().max_forward_m_s == pytest.approx(0.40)

    ed_raw = yaml.safe_load(EFFORT_DRIVE_CFG_PATH.read_text(encoding="utf-8"))
    ed_params = ed_raw["effort_drive"]["ros__parameters"]
    assert ed_params["wheel_radius"] == pytest.approx(0.0625)
    assert ed_params["wheel_separation"] == pytest.approx(0.34273666)
    assert ed_params["velocity_kp"] == pytest.approx(0.30)
    assert ed_params["velocity_ki"] == pytest.approx(0.10)
    assert ed_params["integral_limit"] == pytest.approx(4.0)
    assert ed_params["max_wheel_speed"] == pytest.approx(15.0)
    assert ed_params["max_wheel_acceleration"] == pytest.approx(12.0)
    assert ed_params["max_wheel_torque"] == pytest.approx(12.0)
    assert ed_params["max_velocity_control_torque"] == pytest.approx(2.0)
    assert ed_params["max_effort_rate"] == pytest.approx(10.0)
    assert ed_params["control_rate"] == pytest.approx(500.0)
    assert ed_params["pi_integrator_profile"] == "conditional_v1"
    assert ed_params["accept_cmd_vel"] is True
    assert ed_params["accept_torque"] is False

    cfg = load_experiment_config(SHARED_CFG_PATH)
    assert isinstance(cfg, NinoAIExperimentConfig)
    assert cfg.envelope.hardware_authorized is False
    assert cfg.envelope.max_forward_m_s == pytest.approx(0.80)
    assert cfg.envelope.wheel_speed_m_s == pytest.approx(0.9375)
    assert cfg.envelope.max_yaw_rad_s == pytest.approx(1.50)
    assert cfg.envelope.wheel_accel_m_s2 == pytest.approx(2.50)
    assert cfg.envelope.min_alpha == pytest.approx(0.60)
    assert cfg.envelope.max_alpha == pytest.approx(1.0)
    assert cfg.envelope.control_dt_s == pytest.approx(0.10)
    assert cfg.envelope.max_sensor_age_s == pytest.approx(0.12)
    assert cfg.envelope.stall_window_s == pytest.approx(2.5)
    assert cfg.envelope.max_epistemic_uncertainty == pytest.approx(16.0)
    assert cfg.envelope.max_inference_ms == pytest.approx(250.0)
    assert cfg.training.wm_hidden_dim == 64
    assert cfg.governor.horizon == 4
    assert cfg.governor.num_mc_samples == 32
    assert cfg.governor.max_cvar_cost == pytest.approx(15.0)
    assert cfg.governor.max_epistemic_uncertainty == pytest.approx(4.5)
    assert cfg.governor.max_stall_prob == pytest.approx(0.75)
    assert cfg.governor.progress_weight == pytest.approx(8.0)
    assert cfg.governor.lambda_risk == pytest.approx(0.40)
    assert cfg.governor.weights.impact_scale_m_s2 == pytest.approx(8.0)
    assert cfg.governor.weights.pitch_rate_scale_rad_s == pytest.approx(1.5)
    assert cfg.governor.weights.roll_rate_scale_rad_s == pytest.approx(1.5)
    assert cfg.reward.impact_scale_m_s2 == pytest.approx(6.0)
    assert cfg.reward.impact_weight == pytest.approx(0.25)
    assert cfg.reward.progress_weight == pytest.approx(8.0)
    assert cfg.reward.success_bonus == pytest.approx(25.0)
    assert cfg.reward.failure_penalty == pytest.approx(25.0)
    assert cfg.gazebo.cruise_m_s == pytest.approx(0.75)
    assert cfg.gazebo.route_length_m == pytest.approx(11.0)
    assert cfg.gazebo.max_path_deviation_m == pytest.approx(0.20)
    assert cfg.gazebo.deadline_s == pytest.approx(45.0)
    assert cfg.gazebo.worlds == ("long_hall", "ramp_7cm", "long_hall", "pothole_2cm")
    assert cfg.gazebo.ros_domain_id == 139
    assert cfg.sac.obs_dim == NinoAIRuntime.policy_obs_dim(cfg.training.encoder_latent_dim)
    assert cfg.contract["sha256"] == contract_identity(cfg.envelope)["sha256"]
    assert validate_experiment_config(cfg) == cfg

    base_dict = yaml.safe_load(SHARED_CFG_PATH.read_text(encoding="utf-8"))
    base_dict["gazebo"]["effort_drive_config"] = str(EFFORT_DRIVE_CFG_PATH.resolve())

    def dump_and_load(mutated: dict, name: str) -> NinoAIExperimentConfig:
        p = tmp_path / f"{name}.yaml"
        p.write_text(yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8")
        return load_experiment_config(p)

    # Sensitivity check: scalar change alters config_sha256.
    changed = yaml.safe_load(yaml.safe_dump(base_dict))
    changed["training"]["seed"] = 99
    cfg_changed = dump_and_load(changed, "changed_seed")
    assert cfg_changed.config_sha256 != cfg.config_sha256

    # Hardware safety rejection.
    hw_true = yaml.safe_load(yaml.safe_dump(base_dict))
    hw_true["envelope"]["hardware_authorized"] = True
    with pytest.raises(ValueError, match="hardware_authorized"):
        dump_and_load(hw_true, "hw_true")

    # Unknown top-level and nested key rejection.
    bad_top = yaml.safe_load(yaml.safe_dump(base_dict))
    bad_top["unexpected_section"] = {"x": 1}
    with pytest.raises(ValueError, match="unknown"):
        dump_and_load(bad_top, "bad_top")

    bad_nested = yaml.safe_load(yaml.safe_dump(base_dict))
    bad_nested["governor"]["weights"]["unknown_weight"] = 1.0
    with pytest.raises(ValueError, match="Unknown keys"):
        dump_and_load(bad_nested, "bad_nested")

    # Non-finite number rejection.
    bad_nan = yaml.safe_load(yaml.safe_dump(base_dict))
    bad_nan["gazebo"]["cruise_m_s"] = float("nan")
    with pytest.raises(ValueError, match="finite"):
        dump_and_load(bad_nan, "bad_nan")

    # Missing path rejection.
    bad_path = yaml.safe_load(yaml.safe_dump(base_dict))
    bad_path["gazebo"]["effort_drive_config"] = str(tmp_path / "does_not_exist.yaml")
    with pytest.raises(FileNotFoundError):
        dump_and_load(bad_path, "bad_path")


def test_ood_worlds_generation_and_launch_domain_isolation(tmp_path: Path) -> None:
    assert set(ID_WORLD_SPECS.keys()) == {"long_hall", "ramp_7cm", "pothole_2cm"}
    assert set(OOD_SCENARIO_SPECS.keys()) == {
        "S1_payload_heavy_asym",
        "S2_slippery_ramp",
        "S3_unseen_cables_ood",
        "S4_combined_extreme",
    }
    assert len(OOD_CABLE_SPECS) == 15

    for key in ALL_WORLD_SPECS:
        assets = prepare_world_assets(key, tmp_path / "assets")
        assert assets.world_sdf.is_file()
        assert assets.physics_dt_s == pytest.approx(0.001)
        tree = ET.parse(assets.world_sdf)
        root = tree.getroot()
        world_el = root.find("world")
        assert world_el is not None and world_el.attrib.get("name") == "long_hall"
        rtf = float(world_el.findtext("physics/real_time_factor") or "1.0")
        assert rtf == pytest.approx(0.0)
        for uri_el in root.iter("uri"):
            uri = (uri_el.text or "").strip()
            assert not uri.startswith("../")
            if uri.startswith("file://"):
                assert Path(uri[len("file://") :]).is_file()

        if key == "S2_slippery_ramp":
            mus = [float(el.text) for el in root.iter("mu") if el.text]
            mu2s = [float(el.text) for el in root.iter("mu2") if el.text]
            assert mus and all(abs(m - 0.35) < 1e-6 for m in mus)
            assert mu2s and all(abs(m - 0.35) < 1e-6 for m in mu2s)

        if key in ("S3_unseen_cables_ood", "S4_combined_extreme"):
            cables_link = world_el.find("model[@name='cable_bumps']/link[@name='cables']")
            assert cables_link is not None
            cols = cables_link.findall("collision")
            assert len(cols) == 15
            for col_el, (_, expected_r, _, _) in zip(cols, OOD_CABLE_SPECS):
                rad = float(col_el.findtext("geometry/cylinder/radius") or "0")
                assert rad == pytest.approx(expected_r, abs=1e-6)

        if key == "S1_payload_heavy_asym":
            assert assets.urdf_xacro is not None and assets.urdf_xacro.is_file()
            xroot = ET.parse(assets.urdf_xacro).getroot()
            plink = xroot.find(".//link[@name='ood_payload_link']")
            assert plink is not None and plink.find("collision") is None
            assert float(plink.find("inertial/mass").attrib["value"]) == pytest.approx(3.0)
            pjoint = xroot.find(".//joint[@name='ood_payload_joint']")
            assert pjoint is not None
            assert pjoint.find("origin").attrib["xyz"] == "0.060000 0.040000 0.110000"

    launch_text = LAUNCH_PATH.read_text(encoding="utf-8")
    assert '"139"' in launch_text
    assert '"77"' not in launch_text and '"82"' not in launch_text
    assert "world_control_bridge" in launch_text
    assert "ControlWorld" in launch_text
    assert "WorldStatistics" in launch_text


def test_imu_parity_tracker_gravity_filter_and_zoh_metrics() -> None:
    tracker = ImuParityTracker(cutoff_hz=5.0, max_gap_s=0.10)
    roll = 0.20
    pitch = -0.15
    cr, sr = math.cos(0.5 * roll), math.sin(0.5 * roll)
    cp, sp = math.cos(0.5 * pitch), math.sin(0.5 * pitch)
    qx = sr * cp
    qy = cr * sp
    qz = -sr * sp
    qw = cr * cp

    # Pure gravity in body frame should produce ~0 linear acceleration.
    gx = GRAVITY_M_S2 * 2.0 * (qx * qz - qw * qy)
    gy = GRAVITY_M_S2 * 2.0 * (qy * qz + qw * qx)
    gz = GRAVITY_M_S2 * (1.0 - 2.0 * (qx * qx + qy * qy))

    rec0 = tracker.append(0.0, (gx, gy, gz), (qx, qy, qz, qw), (0.0, 0.0, 0.0))
    assert np.allclose(rec0.lin_acc, (0.0, 0.0, 0.0), atol=1e-6)
    assert rec0.roll_rad == pytest.approx(roll, abs=1e-6)
    assert rec0.pitch_rad == pytest.approx(pitch, abs=1e-6)

    # Step response on flat orientation with 5 Hz causal ZOH low-pass filter.
    tracker.reset()
    dt = 0.02
    tau = 1.0 / (2.0 * math.pi * 5.0)
    alpha = tau / (tau + dt)
    tracker.append(0.0, (0.0, 0.0, GRAVITY_M_S2), (0.0, 0.0, 0.0, 1.0), (0.1, -0.2, 0.0))
    rec1 = tracker.append(0.02, (0.0, 1.0, GRAVITY_M_S2 + 2.0), (0.0, 0.0, 0.0, 1.0), (0.1, -0.2, 0.0))
    rec2 = tracker.append(0.04, (0.0, 1.0, GRAVITY_M_S2 + 2.0), (0.0, 0.0, 0.0, 1.0), (0.1, -0.2, 0.0))

    expected_f1_y = (1.0 - alpha) * 1.0
    expected_f1_z = (1.0 - alpha) * 2.0
    expected_f2_z = alpha * expected_f1_z + (1.0 - alpha) * 2.0
    assert rec1.filtered_acc[1] == pytest.approx(expected_f1_y, rel=1e-6)
    assert rec1.filtered_acc[2] == pytest.approx(expected_f1_z, rel=1e-6)
    assert rec2.filtered_acc[2] == pytest.approx(expected_f2_z, rel=1e-6)

    m = tracker.metrics()
    # Two equal ZOH intervals [0.00, 0.02) with value 0 and [0.02, 0.04) with value f1.
    assert m["ay_rms"] == pytest.approx(math.sqrt(0.5 * (0.0**2 + expected_f1_y**2)), rel=1e-6)
    assert m["az_rms"] == pytest.approx(math.sqrt(0.5 * (0.0**2 + expected_f1_z**2)), rel=1e-6)
    assert m["az_peak"] == pytest.approx(expected_f2_z, rel=1e-6)
    assert m["roll_rate_rms"] == pytest.approx(0.1, rel=1e-6)
    assert m["pitch_rate_rms"] == pytest.approx(0.2, rel=1e-6)
    expected_jerk_rms = math.sqrt(0.5 * (((expected_f1_z - 0.0) / dt) ** 2 + ((expected_f2_z - expected_f1_z) / dt) ** 2))
    assert m["jerk_rms"] == pytest.approx(expected_jerk_rms, rel=1e-5)


def test_causal_corridor_estimator_and_nominal_follower_convergence() -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    env = cfg.envelope
    dt = env.control_dt_s

    estimator = CausalCorridorEstimator(
        CorridorEstimatorConfig(
            wheel_radius_l_m=env.wheel_radius_l_m,
            wheel_radius_r_m=env.wheel_radius_r_m,
            wheel_track_m=env.wheel_track_m,
        )
    )
    follower = NominalPathFollower(PathFollowerConfig(cruise_m_s=0.75, route_length_m=11.0))

    # True robot starts offset/rotated while estimator starts at origin (0, 0, 0).
    x_true, y_true, yaw_true = 0.35, 0.14, 0.09
    estimator.reset(0.0, 0.0, 0.0)

    for step in range(45):
        ranges, ang_min, ang_inc = _synthetic_hall_scan(x_true, y_true, yaw_true)
        pose = estimator.update_scan(ranges, ang_min, ang_inc)
        assert pose.scan_valid is True

        v_nom, w_nom = follower.compute_command(pose, step * dt, env)
        half = 0.5 * env.wheel_track_m * abs(w_nom)
        assert 0.0 <= v_nom <= env.max_forward_m_s
        assert abs(w_nom) <= env.max_yaw_rad_s
        assert v_nom + half <= env.wheel_speed_m_s + 1e-9

        yaw_mid = yaw_true + 0.5 * w_nom * dt
        x_true += v_nom * math.cos(yaw_mid) * dt
        y_true += v_nom * math.sin(yaw_mid) * dt
        yaw_true = math.atan2(math.sin(yaw_true + w_nom * dt), math.cos(yaw_true + w_nom * dt))

        wl = (v_nom - 0.5 * env.wheel_track_m * w_nom) / env.wheel_radius_l_m
        wr = (v_nom + 0.5 * env.wheel_track_m * w_nom) / env.wheel_radius_r_m
        estimator.predict(dt, wl, wr, w_nom)

    final_ranges, ang_min, ang_inc = _synthetic_hall_scan(x_true, y_true, yaw_true)
    final_pose = estimator.update_scan(final_ranges, ang_min, ang_inc)
    assert abs(final_pose.y_m - y_true) < 0.015
    assert abs(final_pose.yaw_rad - yaw_true) < 0.015
    assert abs(final_pose.x_m - x_true) < 0.05
    assert abs(y_true) < 0.025
    assert abs(yaw_true) < 0.025

    pass_m = compute_episode_metrics(
        truth_ct_m=[0.05, -0.04, 0.02],
        est_ct_m=[0.04, -0.03, 0.02],
        heading_err_rad=[0.01, -0.01, 0.0],
        imu_metrics={"ay_rms": 0.4, "ay_peak": 0.9, "az_rms": 1.1, "az_peak": 2.4, "jerk_rms": 15.0, "roll_rate_rms": 0.1, "pitch_rate_rms": 0.15},
        outcome="SUCCEEDED",
        progress_m=11.05,
        duration_s=15.2,
        ep_reward=25.0,
        max_path_deviation_m=0.20,
        infeasibility_stop=False,
    )
    assert pass_m["mission_pass"] is True
    assert pass_m["truth_ct_max_cm"] == pytest.approx(5.0)

    fail_dev = compute_episode_metrics(
        truth_ct_m=[0.05, 0.22, 0.02],
        est_ct_m=[0.05, 0.18, 0.02],
        heading_err_rad=[0.0, 0.0, 0.0],
        imu_metrics={},
        outcome="SUCCEEDED",
        progress_m=11.02,
        duration_s=15.5,
        ep_reward=20.0,
        max_path_deviation_m=0.20,
        infeasibility_stop=False,
    )
    assert fail_dev["mission_pass"] is False


def test_best_convergence_tracker_ranking_pruning_and_resume(tmp_path: Path) -> None:
    best_dir = tmp_path / "best_conv"
    tracker = BestConvergenceTracker(
        best_dir,
        worlds=["long_hall", "ramp_7cm", "long_hall", "pothole_2cm"],
        window_per_world=1,
        keep_top_k=2,
    )
    assert tracker.expected_worlds == ("long_hall", "ramp_7cm", "pothole_2cm")

    def make_saver(tag: str):
        def _save(dst: Path) -> dict:
            (dst / "weights.bin").write_text(tag, encoding="utf-8")
            return {"tag": tag}

        return _save

    r1 = tracker.record_episode(100, "long_hall", "SUCCEEDED", True, 10.0, 100, 2.0, 4.0, 0.3, 1.0, checkpoint_saver=make_saver("w1"))
    assert r1.window_ready is False
    assert r1.is_new_best is False

    tracker.record_episode(200, "ramp_7cm", "SUCCEEDED", True, 10.0, 100, 2.0, 4.0, 0.3, 1.0, checkpoint_saver=make_saver("w2"))
    # Window becomes ready at step 300: pass_rate=1.0, mean_reward=10.0, mean_az=1.0.
    r3 = tracker.record_episode(300, "pothole_2cm", "SUCCEEDED", True, 10.0, 100, 2.0, 4.0, 0.3, 1.0, checkpoint_saver=make_saver("step300"))
    assert r3.window_ready is True
    assert r3.is_new_best is True
    assert tracker.best_step == 300
    assert (best_dir / "best_model" / "weights.bin").read_text(encoding="utf-8") == "step300"

    # Lower pass_rate with higher reward must NOT beat higher pass_rate.
    r4 = tracker.record_episode(400, "long_hall", "FAILED", False, 50.0, 100, 2.0, 4.0, 0.3, 0.1, checkpoint_saver=make_saver("step400"))
    assert r4.is_new_best is False

    # Restore 1.0 pass_rate, same reward 10.0, lower az_rms (0.4 vs 1.0) -> -mean_az_rms tie-break wins!
    r5 = tracker.record_episode(500, "long_hall", "SUCCEEDED", True, 10.0, 100, 2.0, 4.0, 0.3, 0.4, checkpoint_saver=make_saver("step500"))
    assert r5.is_new_best is True
    assert tracker.best_step == 500

    # Higher reward 12.0 at 1.0 pass_rate -> wins and prunes step_300 (keep_top_k=2).
    r6 = tracker.record_episode(600, "ramp_7cm", "SUCCEEDED", True, 12.0, 100, 2.0, 4.0, 0.3, 0.9, checkpoint_saver=make_saver("step600"))
    assert r6.is_new_best is True
    assert tracker.best_step == 600
    assert (best_dir / "best_model" / "weights.bin").read_text(encoding="utf-8") == "step600"

    kept = sorted(p.name for p in (best_dir / "best_checkpoints").iterdir() if p.is_dir())
    assert kept == ["step_500", "step_600"]

    with (best_dir / "convergence_history.csv").open("r", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert tuple(rows[0]) == CSV_COLUMNS
    assert len(rows) == 7

    state = json.loads((best_dir / "best_state.json").read_text(encoding="utf-8"))
    assert state["best_step"] == 600

    resumed = BestConvergenceTracker(best_dir, worlds=["long_hall", "ramp_7cm", "pothole_2cm"], window_per_world=1, keep_top_k=2)
    assert resumed.best_step == 600
    assert resumed.episode_idx == 6


def test_best_convergence_tracker_resume_repopulates_window_buffers(tmp_path: Path) -> None:
    best_dir = tmp_path / "shot1_resume"
    worlds = ("long_hall", "ramp_7cm", "pothole_2cm")

    def make_saver(tag: str):
        def _save(dst: Path) -> dict:
            (dst / "model.pt").write_text(tag, encoding="utf-8")
            return {"tag": tag}

        return _save

    tracker = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    partial_episodes = [
        (100, "long_hall", 10.0, 1.0),
        (200, "long_hall", 11.0, 0.9),
        (300, "ramp_7cm", 12.0, 0.8),
        (400, "ramp_7cm", 13.0, 0.7),
        (500, "pothole_2cm", 14.0, 0.6),
    ]
    for step, world, reward, az in partial_episodes:
        rec = tracker.record_episode(
            step, world, "SUCCEEDED", True, reward, 100, 2.0, 4.0, 0.3, az, checkpoint_saver=make_saver(f"s{step}")
        )
        assert rec.window_ready is False
        assert rec.is_new_best is False
    assert tracker.best_step is None
    assert not (best_dir / "best_model" / "model.pt").exists()

    resumed = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    assert resumed.best_step is None
    assert resumed.episode_idx == 5

    rec6 = resumed.record_episode(
        600, "pothole_2cm", "SUCCEEDED", True, 15.0, 100, 2.0, 4.0, 0.3, 0.5, checkpoint_saver=make_saver("s600")
    )
    assert rec6.window_ready is True
    assert rec6.is_new_best is True
    assert rec6.window_pass_rate == pytest.approx(1.0)
    assert rec6.mean_reward == pytest.approx(12.5)
    assert rec6.mean_az_rms == pytest.approx(0.75)
    assert resumed.best_step == 600
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s600"

    state = json.loads((best_dir / "best_state.json").read_text(encoding="utf-8"))
    assert state["best_step"] == 600
    assert state["best_score"] == pytest.approx([1.0, 12.5, -0.75])


def test_best_convergence_tracker_idempotent_multi_restart_preservation(tmp_path: Path) -> None:
    best_dir = tmp_path / "multi_restart"
    worlds = ("long_hall", "ramp_7cm", "pothole_2cm")

    def make_saver(tag: str):
        def _save(dst: Path) -> dict:
            (dst / "model.pt").write_text(tag, encoding="utf-8")
            return {"tag": tag}

        return _save

    t1 = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    for step, world in [
        (100, "long_hall"),
        (200, "long_hall"),
        (300, "ramp_7cm"),
        (400, "ramp_7cm"),
        (500, "pothole_2cm"),
        (600, "pothole_2cm"),
    ]:
        t1.record_episode(step, world, "SUCCEEDED", True, 10.0, 100, 2.0, 4.0, 0.3, 1.0, checkpoint_saver=make_saver(f"s{step}"))
    assert t1.best_step == 600
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s600"

    t2 = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    worse = t2.record_episode(700, "long_hall", "FAILED", False, 5.0, 100, 5.0, 8.0, 0.8, 2.0, checkpoint_saver=make_saver("s700"))
    assert worse.window_ready is True
    assert worse.is_new_best is False
    assert t2.best_step == 600
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s600"

    (best_dir / "best_state.json").write_text(json.dumps({"best_step": None, "best_score": None, "episode_idx": 7}), encoding="utf-8")
    t2_reconciled = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    assert t2_reconciled.best_step == 600
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s600"
    reconciled_state = json.loads((best_dir / "best_state.json").read_text(encoding="utf-8"))
    assert reconciled_state["best_step"] == 600

    t3 = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    t3.record_episode(800, "long_hall", "SUCCEEDED", True, 20.0, 100, 1.5, 3.0, 0.2, 0.5, checkpoint_saver=make_saver("s800"))
    better = t3.record_episode(900, "long_hall", "SUCCEEDED", True, 22.0, 100, 1.5, 3.0, 0.2, 0.5, checkpoint_saver=make_saver("s900"))
    assert better.window_ready is True
    assert better.is_new_best is True
    assert t3.best_step == 900
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s900"
    final_state = json.loads((best_dir / "best_state.json").read_text(encoding="utf-8"))
    assert final_state["best_step"] == 900
    assert final_state["best_score"][0] == pytest.approx(1.0)
    assert final_state["best_score"][1] > 10.0

    (best_dir / "best_state.json").unlink()
    for p in (best_dir / "best_checkpoints").rglob("best_info.json"):
        p.unlink()
    (best_dir / "best_model" / "best_info.json").unlink()
    t4 = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    assert t4.best_step == 900
    assert t4.best_score is not None
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s900"


def test_best_convergence_tracker_corrupt_trailing_csv_resilience(tmp_path: Path) -> None:
    best_dir = tmp_path / "corrupt_csv"
    worlds = ("long_hall", "ramp_7cm", "pothole_2cm")

    def make_saver(tag: str):
        def _save(dst: Path) -> dict:
            (dst / "model.pt").write_text(tag, encoding="utf-8")
            return {"tag": tag}

        return _save

    t1 = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    for step, world in [
        (100, "long_hall"),
        (200, "long_hall"),
        (300, "ramp_7cm"),
        (400, "ramp_7cm"),
        (500, "pothole_2cm"),
    ]:
        t1.record_episode(step, world, "SUCCEEDED", True, 12.0, 100, 2.0, 4.0, 0.3, 0.9, checkpoint_saver=make_saver(f"s{step}"))

    csv_path = best_dir / "convergence_history.csv"
    csv_text = csv_path.read_text(encoding="utf-8").replace(",SUCCEEDED,1,", ",SUCCEEDED,True,", 1)
    csv_path.write_text(csv_text + "600,6,pothole_2cm,SUCC", encoding="utf-8")

    resumed = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    assert resumed.episode_idx == 5
    assert resumed.best_step is None

    rec = resumed.record_episode(650, "pothole_2cm", "SUCCEEDED", True, 14.0, 100, 2.0, 4.0, 0.3, 0.8, checkpoint_saver=make_saver("s650"))
    assert rec.window_ready is True
    assert rec.is_new_best is True
    assert resumed.best_step == 650
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s650"

    resumed_again = BestConvergenceTracker(best_dir, worlds=worlds, window_per_world=2, min_per_world=2)
    assert resumed_again.episode_idx == 6
    assert resumed_again.best_step == 650
    rec_next = resumed_again.record_episode(
        750, "pothole_2cm", "SUCCEEDED", True, 16.0, 100, 2.0, 4.0, 0.3, 0.7, checkpoint_saver=make_saver("s750")
    )
    assert rec_next.window_ready is True
    assert rec_next.is_new_best is True
    assert resumed_again.best_step == 750


def test_export_ninoai_actor_npz_pytorch_equivalence_and_tamper_rejection(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    env = cfg.envelope
    ident = contract_identity(env)

    torch.manual_seed(19)
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    sac_cfg = RecurrentSACConfig(obs_dim=obs_dim, action_dim=1, hidden_dim=32, mlp_dim=32)
    sac = RecurrentSAC(sac_cfg, contract_sha256=ident["sha256"], envelope=env, seed=19)
    wm = NinoWorldEnsemble(latent_dim=encoder.latent_dim, ensemble_size=3, hidden_dim=32)

    runtime = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
        temporal_encoder=encoder,
        world_model=wm,
        sac_policy=sac,
    )

    npz_path = tmp_path / "ninoai_actor.npz"
    summary = export_ninoai_actor_npz(runtime, npz_path, verify=True, verify_samples=32, seed=7, tolerance=1e-5)
    assert npz_path.is_file()
    assert summary["verified"] is True
    assert summary["max_abs_error"] < 1e-5
    assert summary["contract_sha256"] == ident["sha256"]

    np_actor = NumpyNinoAIActor.from_npz(npz_path, expected_contract_sha256=ident["sha256"])
    np_actor.reset()
    enc_h = encoder.reset_state(1)
    act_h = sac.reset_actor_state(1)

    rng = np.random.default_rng(123)
    encoder.eval()
    sac.actor.eval()
    with torch.no_grad():
        for _ in range(12):
            feat = rng.uniform(-2.0, 2.0, size=(FEATURE_DIM,)).astype(np.float32)
            t_lat, enc_h = encoder(torch.as_tensor(feat).unsqueeze(0), enc_h)
            np_lat, _ = np_actor.encode_features(feat)
            assert np.max(np.abs(t_lat.squeeze(0).numpy() - np_lat)) < 1e-5

            obs = rng.uniform(-1.5, 1.5, size=(obs_dim,)).astype(np.float32)
            obs[: encoder.latent_dim] = np_lat
            prev_a = rng.uniform(-1.0, 1.0, size=(1,)).astype(np.float32)
            t_act, _, act_h = sac.actor.act(
                torch.as_tensor(obs).unsqueeze(0),
                torch.as_tensor(prev_a).unsqueeze(0),
                act_h,
                deterministic=True,
            )
            np_act, np_alpha, _ = np_actor.select_action(obs, prev_a)
            assert np.max(np.abs(t_act.squeeze(0).numpy() - np_act)) < 1e-5
            assert np_actor.action_to_alpha(float(t_act.item())) == pytest.approx(np_alpha, abs=1e-5)

    with pytest.raises(ValueError, match="SHA-256"):
        NumpyNinoAIActor.from_npz(npz_path, expected_contract_sha256="0" * 64)

    # NinoAIGazeboEnv construction from config must not import rclpy.
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg)
    assert gz_env.ros_domain_id == 139
    assert "rclpy" not in sys.modules
    assert hasattr(nino_ai, "NinoAIGazeboEnv")


def test_gazebo_env_hardening_ages_goal_tolerance_metrics_and_retry(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    assert cfg.envelope.max_sensor_age_s == pytest.approx(0.12)
    assert cfg.gazebo.kp_y == pytest.approx(2.60)
    assert cfg.gazebo.kp_yaw == pytest.approx(2.20)
    assert cfg.gazebo.kd_yaw == pytest.approx(0.18)
    assert cfg.gazebo.goal_xy_tolerance_m == pytest.approx(0.25)

    pf = PathFollowerConfig()
    assert pf.kp_y == pytest.approx(2.60)
    assert pf.kp_yaw == pytest.approx(2.20)
    assert pf.kd_yaw == pytest.approx(0.18)

    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz")
    assert gz_env.goal_xy_tolerance_m == pytest.approx(0.25)
    assert gz_env.path_follower.config.kp_y == pytest.approx(2.60)

    # Verify _build_causal_snapshot passes REAL ages instead of clamping to 0.9 * max_sensor_age_s.
    class _Stamp:
        def __init__(self, t_s: float) -> None:
            self.sec = int(math.floor(t_s))
            self.nanosec = int(round((t_s - self.sec) * 1e9))

    class _Header:
        def __init__(self, t_s: float) -> None:
            self.stamp = _Stamp(t_s)

    class _Vec3:
        def __init__(self, x: float, y: float, z: float) -> None:
            self.x, self.y, self.z = x, y, z

    class _ImuMsg:
        def __init__(self, t_s: float) -> None:
            self.header = _Header(t_s)
            self.linear_acceleration = _Vec3(0.0, 0.0, GRAVITY_M_S2)
            self.angular_velocity = _Vec3(0.0, 0.0, 0.0)

    class _JointMsg:
        def __init__(self, t_s: float) -> None:
            self.header = _Header(t_s)
            self.velocity = [0.0, 0.0]
            self.effort = [0.0, 0.0]

    gz_env._episode_start_s = 10.0
    gz_env._last_cmd_s = 10.90
    gz_env._joint_indices = (0, 1)
    gz_env._latest_imu = _ImuMsg(10.85)
    gz_env._latest_joints = _JointMsg(10.96)
    snap_stale = gz_env._build_causal_snapshot(stamp_s=11.00)
    assert snap_stale.imu_age_s == pytest.approx(0.15, abs=1e-6)
    assert snap_stale.wheel_age_s == pytest.approx(0.04, abs=1e-6)
    assert snap_stale.command_age_s == pytest.approx(0.10, abs=1e-6)

    sup = SafetySupervisor(cfg.envelope)
    verdict_stale = sup.evaluate(snap_stale, 0.2, 0.0, history_ready=True)
    assert verdict_stale.safe is False
    assert "stale_sensor_or_command" in verdict_stale.reasons

    gz_env._latest_imu = _ImuMsg(10.94)
    snap_jitter = gz_env._build_causal_snapshot(stamp_s=11.00)
    assert snap_jitter.imu_age_s == pytest.approx(0.06, abs=1e-6)
    verdict_ok = sup.evaluate(snap_jitter, 0.2, 0.0, history_ready=True)
    assert verdict_ok.safe is True

    # Goal tolerance check: 11.0 - 0.25 = 10.75 m.
    assert (10.76 >= gz_env.route_length_m - gz_env.goal_xy_tolerance_m) is True
    assert (10.74 >= gz_env.route_length_m - gz_env.goal_xy_tolerance_m) is False

    # Episode metrics speed-scale & intervention fields.
    ep_m = compute_episode_metrics(
        truth_ct_m=[0.02, -0.02, 0.01],
        est_ct_m=[0.02, -0.01, 0.01],
        heading_err_rad=[0.0, 0.0, 0.0],
        imu_metrics={"az_rms": 1.2},
        outcome="SUCCEEDED",
        progress_m=10.80,
        duration_s=18.0,
        ep_reward=14.0,
        speed_scales=[0.80, 0.90, 1.00],
        requested_alphas=[0.80, 0.90, 1.00],
        governor_intervened=[True, False, False],
        safety_holds=[False, False, True],
        actual_speeds_m_s=[0.50, 0.60, 0.70],
    )
    assert ep_m["speed_scale_mean"] == pytest.approx(0.90)
    assert ep_m["requested_alpha_mean"] == pytest.approx(0.90)
    assert ep_m["governor_intervened_pct"] == pytest.approx(100.0 / 3.0)
    assert ep_m["safety_hold_pct"] == pytest.approx(100.0 / 3.0)
    assert ep_m["avg_speed_m_s"] == pytest.approx(0.60)

    # Reset retry-once resilience.
    calls: list[str] = []
    close_calls = 0

    def fake_close() -> None:
        nonlocal close_calls
        close_calls += 1

    def fake_reset_once(*, world_key: str, work_dir: Path):
        calls.append(world_key)
        if len(calls) == 1:
            raise TimeoutError("transient startup hiccup")
        return snap_jitter

    gz_env.close = fake_close  # type: ignore[method-assign]
    gz_env._reset_once = fake_reset_once  # type: ignore[method-assign]
    out_snap = gz_env.reset(world_key="long_hall", max_attempts=2)
    assert out_snap is snap_jitter
    assert len(calls) == 2
    assert close_calls >= 1


def test_trajectory_archive_world_model_bundle_and_convergence_checkpoint_roundtrip(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    env = cfg.envelope
    sha = cfg.contract["sha256"]
    rng = np.random.default_rng(77)

    episodes: list[TrajectoryArchiveEpisode] = []
    for ep_i, (world_key, split, sched) in enumerate(
        [
            ("long_hall", "train", "B0"),
            ("ramp_7cm", "train", "alpha_055"),
            ("long_hall", "val", "B0"),
            ("long_hall", "val", "alpha_055"),
        ]
    ):
        ep_id = f"ep_{ep_i:02d}_{world_key}_{sched}"
        trs: list[ReplayTransition] = []
        v_nom = 0.70
        v_exec = 0.70 if sched == "B0" else 0.38
        for t in range(14):
            feat = rng.normal(0.0, 0.25, size=(FEATURE_DIM,)).astype(np.float32)
            s_cur = np.array([v_exec, 0.02, 0.01, 0.01, 0.01, 0.3, 0.1], dtype=np.float32)
            s_nxt = np.array([v_exec, 0.01, 0.01, 0.01, 0.01, 0.4 if sched == "B0" else 0.15, 0.1], dtype=np.float32)
            obs = rng.normal(0.0, 0.2, size=(cfg.sac.obs_dim,)).astype(np.float32)
            nxt_obs = rng.normal(0.0, 0.2, size=(cfg.sac.obs_dim,)).astype(np.float32)
            trs.append(
                ReplayTransition(
                    episode_id=ep_id,
                    step_index=t,
                    stamp_s=t * 0.1,
                    features=feat,
                    pred_state=s_cur,
                    accepted_cmd=(v_exec, 0.0),
                    next_pred_state=s_nxt,
                    stalled=False,
                    reward=0.5,
                    done=(t == 13),
                    requested_alpha=1.0 if sched == "B0" else 0.55,
                    nominal_cmd=(v_nom, 0.0),
                    obs=obs,
                    next_obs=nxt_obs,
                    requested_action=np.array([1.0 if sched == "B0" else -0.2], dtype=np.float32),
                    accepted_action=np.array([1.0 if sched == "B0" else -0.2], dtype=np.float32),
                    governor_intervened=(sched != "B0"),
                    projection_state={"baseline_wheel_m_s": (v_nom, v_nom), "final_wheel_m_s": (v_exec, v_exec), "baseline_latched": False, "final_latched": False},
                    terminated=(t == 13),
                    truncated=False,
                )
            )
        episodes.append(
            TrajectoryArchiveEpisode(
                episode_id=ep_id,
                world_key=world_key,
                split=split,
                schedule_kind=sched,
                transitions=tuple(trs),
                metrics={"mission_pass": True, "az_rms": 1.0},
            )
        )

    arc_path = tmp_path / "collect" / "collected_trajectories.npz"
    manifest_path = tmp_path / "collect" / "collection_manifest.json"
    save_trajectory_archive(episodes, arc_path, manifest_path=manifest_path)
    assert arc_path.is_file() and manifest_path.is_file()

    reloaded = load_trajectory_archive(arc_path)
    assert len(reloaded) == len(episodes)
    assert reloaded[0].episode_id == episodes[0].episode_id
    assert np.allclose(reloaded[0].transitions[0].features, episodes[0].transitions[0].features)
    assert np.allclose(reloaded[1].transitions[3].obs, episodes[1].transitions[3].obs)

    bundle_path = stage_world_model(
        cfg,
        tmp_path,
        archive_path=arc_path,
        wm_epochs=3,
        encoder_epochs=3,
        batch_size=16,
        device="cpu",
        seed=11,
    )
    assert bundle_path.is_file()
    enc_l, wm_l, _, env_l, wm_m = load_world_model_bundle(bundle_path, expected_contract_sha256=sha, device="cpu")
    assert env_l == env
    assert wm_m["counterfactual_num_pairs"] >= 1.0

    # BestConvergenceTracker + RecurrentSAC checkpoint restore round-trip.
    rl_dir = tmp_path / "train_rl"
    sac = RecurrentSAC(cfg.sac, contract_sha256=sha, envelope=env, seed=11)
    for ep in reloaded[:2]:
        sac.replay_buffer.add_episode(ep.transitions)
    diag = sac.update()
    assert math.isfinite(diag["critic_loss"])

    tracker = BestConvergenceTracker(rl_dir, worlds=cfg.gazebo.worlds, window_per_world=1, keep_top_k=2)

    def saver(dst: Path) -> dict:
        sac.save_checkpoint(dst / "model.pt", cfg.contract)
        return {"update_steps": sac.update_steps}

    for w_idx, world_key in enumerate(("long_hall", "ramp_7cm", "pothole_2cm")):
        tracker.record_episode(
            step=sac.update_steps + w_idx,
            world=world_key,
            outcome="SUCCEEDED",
            mission_pass=True,
            ep_reward=12.0 + w_idx,
            ep_steps=14,
            rmse_ct_cm=2.5,
            max_ct_cm=4.0,
            ay_rms=0.4,
            az_rms=1.1,
            checkpoint_saver=saver,
        )
    best_model = rl_dir / "best_model" / "model.pt"
    assert best_model.is_file()

    restored_sac = RecurrentSAC.load_checkpoint(best_model, sha, device="cpu")
    assert restored_sac.update_steps == sac.update_steps
    obs_test = torch.zeros((1, cfg.sac.obs_dim))
    prev_test = torch.zeros((1, cfg.sac.action_dim))
    with torch.no_grad():
        a1, _, _ = sac.actor.act(obs_test, prev_test, deterministic=True)
        a2, _, _ = restored_sac.actor.act(obs_test, prev_test, deterministic=True)
    assert torch.allclose(a1, a2)

    # Export & single-thread CPU latency check + preset & calibrated_governor.json compatibility.
    cal_dir = tmp_path / "calibrate"
    cal_dir.mkdir(parents=True, exist_ok=True)
    winner_preset = next(p for p in DEFAULT_GOVERNOR_PRESETS if p.name == "balanced")
    (cal_dir / "calibrated_governor.json").write_text(
        json.dumps(
            {
                "winner": {
                    "name": winner_preset.name,
                    "max_cvar_cost": winner_preset.max_cvar_cost,
                    "lambda_risk": winner_preset.lambda_risk,
                    "progress_weight": winner_preset.progress_weight,
                    "min_alpha_floor": winner_preset.min_alpha_floor,
                }
            }
        ),
        encoding="utf-8",
    )
    gov_cal = make_governor_from_preset(wm_l, env, cfg.governor, json.loads((cal_dir / "calibrated_governor.json").read_text(encoding="utf-8"))["winner"])
    assert isinstance(gov_cal.candidate_generator, FloorBoundedCandidateGenerator)
    assert gov_cal.candidate_generator.min_alpha_floor == pytest.approx(0.65)

    threads_before = torch.get_num_threads()
    export_report_path = stage_export(cfg, tmp_path, wm_bundle_path=bundle_path, rl_dir=rl_dir, seed=11)
    assert torch.get_num_threads() == threads_before
    export_rep = json.loads(export_report_path.read_text(encoding="utf-8"))
    assert export_rep["export"]["verified"] is True
    assert export_rep["numpy_actor_latency_ms"]["mean_ms"] > 0.0
    assert enc_l.latent_dim == cfg.training.encoder_latent_dim
    assert wm_l.ensemble_size == cfg.training.wm_ensemble_size

    # Re-encoding mmap-loaded read-only archive transitions must emit zero PyTorch warnings.
    reencoded = _reencode_episode_for_sac(
        reloaded[0],
        encoder=enc_l,
        world_model=wm_l,
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
    )
    assert len(reencoded) == len(reloaded[0].transitions)

    # Named governor_preset export path works without calibrated_governor.json.
    export_preset_path = stage_export(
        cfg,
        tmp_path / "preset_export",
        wm_bundle_path=bundle_path,
        rl_dir=rl_dir,
        governor_preset="smooth",
        seed=11,
    )
    assert export_preset_path.is_file()


def test_load_torque_rl_reference_and_synthetic_benchmark_report(tmp_path: Path) -> None:
    if not (DEFAULT_ID_REF_CSV.is_file() and DEFAULT_OOD_REF_CSV.is_file()):
        pytest.skip("torque-add_rl_2 reference CSVs not present in isolated environment")

    ref = load_torque_rl_reference()
    assert "ALL_3_MAPS" in ref["id_3map"]
    for grp in ("PID", "LQR", "SMC", "ADRC", "OPT1_100K"):
        assert grp in ref["id_3map"]["ALL_3_MAPS"]
        assert "mission_pass_pct" in ref["id_3map"]["ALL_3_MAPS"][grp]
        assert "amcl_rmse_cm" in ref["id_3map"]["ALL_3_MAPS"][grp]
    assert "ALL_OOD_SCENARIOS" in ref["ood"]
    for grp in ("PID", "LQR", "SMC", "PURE_B115", "OPT1_100K"):
        assert grp in ref["ood"]["ALL_OOD_SCENARIOS"]

    # Synthetic benchmark report + 300 DPI PNG rendering verification.
    fake_rows: list[dict] = []
    for arm, grp, base_az, base_ct, pass_val in (
        ("B0", "NinoAI-B0", 5.5, 4.2, True),
        ("B1", "NinoAI-B1", 4.1, 4.0, True),
        ("B4", "NinoAI-B4", 3.6, 3.8, True),
        ("B8", "NinoAI-B8", 2.9, 3.5, True),
    ):
        for split_name, worlds in (
            ("id", tuple(ID_WORLD_SPECS.keys())),
            ("ood", tuple(OOD_SCENARIO_SPECS.keys())),
        ):
            for w in worlds:
                for seed_i in range(2):
                    fake_rows.append(
                        {
                            "scope": w,
                            "split": split_name,
                            "arm": arm,
                            "group": grp,
                            "seed": seed_i,
                            "outcome": "SUCCEEDED" if pass_val else "FAILED",
                            "mission_pass": pass_val,
                            "mission_pass_pct": 100.0 if pass_val else 0.0,
                            "infeasibility_stop": False,
                            "progress_m": 10.9,
                            "duration_s": 18.0,
                            "steps": 180,
                            "avg_speed_m_s": 0.60,
                            "speed_scale_mean": 0.90 if arm == "B8" else 1.0,
                            "requested_alpha_mean": 0.90 if arm == "B8" else 1.0,
                            "governor_intervened_pct": 25.0 if arm == "B8" else 0.0,
                            "safety_hold_pct": 0.0,
                            "truth_ct_rmse_cm": base_ct,
                            "truth_ct_max_cm": base_ct * 1.8,
                            "est_ct_rmse_cm": base_ct * 0.9,
                            "heading_rmse_deg": 2.0,
                            "ay_rms": 1.2,
                            "ay_peak": 12.0,
                            "az_rms": base_az,
                            "az_peak": base_az * 8.0,
                            "jerk_rms": 90.0,
                            "roll_rate_rms": 0.2,
                            "pitch_rate_rms": 0.4,
                            "ep_reward": 18.0,
                        }
                    )

    conv_csv = tmp_path / "convergence_history.csv"
    tracker = BestConvergenceTracker(tmp_path / "conv", worlds=("long_hall", "ramp_7cm", "pothole_2cm"), window_per_world=1)
    for idx, w in enumerate(("long_hall", "ramp_7cm", "pothole_2cm")):
        tracker.record_episode(10 * (idx + 1), w, "SUCCEEDED", True, 12.0 + idx, 100, 3.0, 5.0, 0.5, 2.0)
    conv_csv = tmp_path / "conv" / "convergence_history.csv"

    artifacts = generate_benchmark_artifacts(
        fake_rows,
        tmp_path / "report",
        ref=ref,
        wm_metrics={"val_1step_rmse": 0.12, "val_multistep_rmse": 0.24, "val_1step_coverage_90": 0.91, "val_coverage_90": 0.89, "counterfactual_ranking_accuracy": 0.95},
        training_summary={"total_episodes": 30, "update_steps": 960, "best_step": 640},
        convergence_csv=conv_csv,
        id_seeds=2,
        ood_seeds=2,
    )
    for key in ("episodes_csv", "summary_csv", "comparison_json", "fig1", "fig2", "fig3", "report_md", "report_html"):
        assert artifacts[key].is_file()
        assert artifacts[key].stat().st_size > 0

    for fig_key in ("fig1", "fig2", "fig3"):
        raw_bytes = artifacts[fig_key].read_bytes()
        assert raw_bytes[:8] == b"\x89PNG\r\n\x1a\n"

    md_text = artifacts["report_md"].read_text(encoding="utf-8")
    assert "Fairness & Confounds Disclosure" in md_text
    assert "NinoAI-B8" in md_text
    assert "Opt1 LADRC+SAC 100K" in md_text
    html_text = artifacts["report_html"].read_text(encoding="utf-8")
    assert "<table>" in html_text and "fig1_id_3map_pareto.png" in html_text


def test_warmup_runtime_executes_full_models_without_leftover_state(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    assert cfg.training.wm_hidden_dim == 64
    assert cfg.envelope.min_alpha == pytest.approx(0.60)
    assert [p.name for p in DEFAULT_GOVERNOR_PRESETS] == [
        "balanced",
        "smooth",
        "agile",
        "conservative",
        "rl_shield",
        "rl_adaptive",
    ]
    assert all(p.min_alpha_floor >= cfg.envelope.min_alpha for p in DEFAULT_GOVERNOR_PRESETS)

    env = cfg.envelope
    ident = contract_identity(env)
    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
    )
    sac = RecurrentSAC(cfg.sac, contract_sha256=ident["sha256"], envelope=env, seed=17)
    runtime = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(env, medium_len=cfg.training.history_len),
        temporal_encoder=encoder,
        world_model=wm,
        sac_policy=sac,
        governor_config=cfg.governor,
    )

    predict_calls: list[float] = []
    rollout_calls = 0
    policy_calls = 0
    orig_predict = wm.predict_step
    orig_rollout_batch = wm.rollout_batch
    orig_select = sac.select_action

    def spy_predict(latent_z, pred_state, cmd):
        predict_calls.append(float(cmd[0, 0]))
        return orig_predict(latent_z, pred_state, cmd)

    def spy_rollout_batch(*args, **kwargs):
        nonlocal rollout_calls
        rollout_calls += 1
        return orig_rollout_batch(*args, **kwargs)

    def spy_select(*args, **kwargs):
        nonlocal policy_calls
        policy_calls += 1
        return orig_select(*args, **kwargs)

    wm.predict_step = spy_predict  # type: ignore[method-assign]
    wm.rollout_batch = spy_rollout_batch  # type: ignore[method-assign]
    sac.select_action = spy_select  # type: ignore[method-assign]

    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz")
    first_snap = SensorSnapshot(
        stamp_s=1.0,
        receipt_s=1.002,
        accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
        gyro_xyz=(0.0, 0.0, 0.0),
        roll_rad=0.0,
        pitch_rad=0.0,
        wheel_l_rad_s=0.0,
        wheel_r_rad_s=0.0,
        nominal_v_m_s=0.0,
        nominal_yaw_rad_s=0.0,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=0.0,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=0.005,
        wheel_age_s=0.005,
        command_age_s=0.01,
        motor_load_proxy=0.0,
    )

    returned_snap = gz_env._warmup_runtime(runtime, first_snap)
    assert returned_snap is first_snap
    assert len(predict_calls) >= 1
    assert predict_calls[-1] == pytest.approx(0.5)
    assert rollout_calls >= 1
    assert policy_calls >= 1
    assert runtime.history_buffer.real_frames == runtime.history_buffer.required_frames - 1
    assert runtime.history_buffer.ready is False

    trace = runtime.step(first_snap, deterministic=True, seed=17)
    assert trace.history_ready is True
    assert trace.safety_verdict.safe is True
    assert trace.requested_alpha >= env.min_alpha - 1e-6


def test_reset_once_settles_physics_and_collect_episode_requires_sustained_safety_holds(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz")

    snap0 = SensorSnapshot(
        stamp_s=2.02,
        receipt_s=2.022,
        accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
        gyro_xyz=(0.0, 0.0, 0.0),
        roll_rad=0.0,
        pitch_rad=0.0,
        wheel_l_rad_s=0.0,
        wheel_r_rad_s=0.0,
        nominal_v_m_s=0.5,
        nominal_yaw_rad_s=0.0,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=0.0,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=0.005,
        wheel_age_s=0.005,
        command_age_s=0.0,
        motor_load_proxy=0.0,
    )

    events: list[tuple] = []

    class _DummyClient:
        def service_is_ready(self) -> bool:
            return True

    class _DummyPub:
        def get_subscription_count(self) -> int:
            return 1

    class _DummyNode:
        def __init__(self) -> None:
            self.queried_topics: list[str] = []

        def count_publishers(self, topic: str) -> int:
            self.queried_topics.append(topic)
            return 1 if topic == "/wheel_effort_controller/commands" else 0

    dummy_node = _DummyNode()

    def fake_start_ros_session(assets, work_dir: Path) -> None:
        gz_env._control_client = _DummyClient()
        gz_env._cmd_pub = _DummyPub()
        gz_env._node = dummy_node
        gz_env._latest_imu = object()
        gz_env._latest_joints = object()
        gz_env._latest_scan = object()
        gz_env._latest_truth = object()
        gz_env._latest_stats = {"paused": False, "iterations": 100, "sim_s": 2.00}

    def fake_call_world_control(*, pause: bool, multi_step: int = 0) -> None:
        events.append(("control", pause, multi_step))

    def fake_pause_barrier(expected_iterations: int | None = None) -> dict:
        events.append(("barrier", expected_iterations))
        if expected_iterations is None:
            return {"paused": True, "iterations": 100, "sim_s": 2.00}
        return {"paused": True, "iterations": int(expected_iterations), "sim_s": 2.05}

    def fake_publish_cmd_vel(v: float, w: float) -> None:
        events.append(("cmd_vel", v, w))

    def fake_build_causal_snapshot(*, stamp_s: float) -> SensorSnapshot:
        events.append(("snapshot", stamp_s))
        return snap0

    gz_env.close = lambda: None  # type: ignore[method-assign]
    gz_env._start_ros_session = fake_start_ros_session  # type: ignore[method-assign]
    gz_env._call_world_control = fake_call_world_control  # type: ignore[method-assign]
    gz_env._pause_barrier = fake_pause_barrier  # type: ignore[method-assign]
    gz_env._publish_cmd_vel = fake_publish_cmd_vel  # type: ignore[method-assign]
    gz_env._build_causal_snapshot = fake_build_causal_snapshot  # type: ignore[method-assign]

    out_reset = gz_env._reset_once(world_key="long_hall", work_dir=tmp_path / "reset_settle")
    assert out_reset is snap0
    assert "/wheel_effort_controller/commands" in dummy_node.queried_topics
    assert gz_env._episode_start_s == pytest.approx(2.05)
    assert gz_env._last_cmd_s == pytest.approx(2.05)
    assert gz_env._episode_active is True
    assert gz_env._truth_ct_max_m == pytest.approx(0.0)
    assert events == [
        ("control", True, 0),
        ("barrier", None),
        ("cmd_vel", 0.0, 0.0),
        ("control", True, 50),
        ("barrier", 150),
        ("snapshot", 2.05),
    ]

    class _FakeRuntime:
        mode = ControllerMode.RMBRL_RG

        def __init__(
            self,
            safe_sequence: list[bool],
            reasons_sequence: list[tuple[str, ...]] | None = None,
        ) -> None:
            self._safe_seq = safe_sequence
            self._reasons_seq = reasons_sequence
            self._idx = 0

        def step(self, snap: SensorSnapshot, *, deterministic: bool = False, seed: int = 0) -> RuntimeStepTrace:
            safe = self._safe_seq[self._idx]
            if self._reasons_seq is not None:
                reasons = self._reasons_seq[self._idx]
            else:
                reasons = () if safe else ("stale_sensor_or_command",)
            self._idx += 1
            verdict = SafetyVerdict(
                safe=safe,
                action=SafetyAction.ALLOW if safe else SafetyAction.HOLD_BRAKE,
                command_v_m_s=0.6 if safe else 0.0,
                command_yaw_rad_s=0.0,
                reasons=reasons,
            )
            return RuntimeStepTrace(
                stamp_s=snap.stamp_s,
                mode=self.mode,
                history_ready=True,
                nominal_cmd=(0.6, 0.0),
                rl_requested_alpha=1.0,
                governor_decision=None,
                projected_cmd=(0.6, 0.0),
                safety_verdict=verdict,
                final_cmd=(verdict.command_v_m_s, verdict.command_yaw_rad_s),
                inference_ms=1.0,
                epistemic_uncertainty=0.1,
                fallback_used=False,
                requested_alpha=1.0,
                policy_obs=np.zeros((cfg.sac.obs_dim,), dtype=np.float32),
                pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
                features_norm=np.zeros((FEATURE_DIM,), dtype=np.float32),
            )

        def encode_post_step_obs(self, snap: SensorSnapshot) -> np.ndarray:
            return np.zeros((cfg.sac.obs_dim,), dtype=np.float32)

        def build_replay_transition(
            self,
            *,
            episode_id: str,
            step_index: int,
            trace: RuntimeStepTrace,
            next_obs: np.ndarray,
            next_pred_state: np.ndarray,
            reward: float,
            terminated: bool,
            truncated: bool,
            stalled: bool,
        ) -> ReplayTransition:
            return ReplayTransition(
                episode_id=episode_id,
                step_index=step_index,
                stamp_s=trace.stamp_s,
                features=np.zeros((FEATURE_DIM,), dtype=np.float32),
                pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
                accepted_cmd=trace.final_cmd,
                next_pred_state=next_pred_state,
                stalled=stalled,
                reward=reward,
                done=terminated or truncated,
                requested_alpha=trace.requested_alpha,
                nominal_cmd=trace.nominal_cmd,
                obs=trace.policy_obs,
                next_obs=next_obs,
                terminated=terminated,
                truncated=truncated,
            )

    def run_synthetic_episode(
        safe_seq: list[bool],
        reasons_seq: list[tuple[str, ...]] | None = None,
    ) -> tuple[list[ReplayTransition], dict]:
        ep_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz_ep")
        ep_env.close = lambda: None  # type: ignore[method-assign]
        ep_env.reset = lambda **kwargs: snap0  # type: ignore[method-assign]
        ep_env._warmup_runtime = lambda runtime, snap: snap  # type: ignore[method-assign]
        ep_env._episode_start_s = 2.02
        step_counter = {"n": 0}

        def fake_step_world(cmd_exec, *, requested_alpha: float = 1.0, safety_safe: bool = True):
            idx = step_counter["n"]
            step_counter["n"] += 1
            done = idx == len(safe_seq) - 1
            t_s = 2.02 + 0.1 * (idx + 1)
            next_snap = SensorSnapshot(
                stamp_s=t_s,
                receipt_s=t_s + 0.002,
                accel_xyz=snap0.accel_xyz,
                gyro_xyz=snap0.gyro_xyz,
                roll_rad=0.0,
                pitch_rad=0.0,
                wheel_l_rad_s=6.0,
                wheel_r_rad_s=6.0,
                nominal_v_m_s=0.6,
                nominal_yaw_rad_s=0.0,
                prev_requested_alpha=1.0,
                prev_accepted_v_m_s=float(cmd_exec[0]),
                prev_accepted_yaw_rad_s=float(cmd_exec[1]),
                imu_age_s=0.005,
                wheel_age_s=0.005,
                command_age_s=0.01,
                motor_load_proxy=0.1,
            )
            info = GazeboStepInfo(
                stamp_s=t_s,
                progress_m=10.90 if done else 1.0 + idx,
                truth_ct_m=0.01,
                est_ct_m=0.01,
                heading_err_rad=0.0,
                actual_v_m_s=float(cmd_exec[0]),
                actual_yaw_rad_s=0.0,
                vertical_accel_m_s2=0.5,
                pitch_rad=0.0,
                pitch_rate_rad_s=0.0,
                roll_rad=0.0,
                roll_rate_rad_s=0.0,
                motor_load_proxy=0.1,
                stalled=False,
                succeeded=done,
                failed=False,
                failure_reason=None,
                infeasibility_stop=not safety_safe,
                terminated=done,
                truncated=False,
                reward_step=1.0,
                pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
            )
            return next_snap, info

        ep_env.step_world = fake_step_world  # type: ignore[method-assign]
        return ep_env.collect_episode(_FakeRuntime(safe_seq, reasons_seq))  # type: ignore[arg-type]

    transient_seq = [False, True] + [False] * 11 + [True, True]
    trs_transient, m_transient = run_synthetic_episode(transient_seq)
    assert len(trs_transient) == 15
    assert m_transient["outcome"] == "SUCCEEDED"
    assert m_transient["infeasibility_stop"] is False
    assert m_transient["mission_pass"] is True
    assert m_transient["safety_hold_pct"] == pytest.approx(100.0 * 12.0 / 15.0)

    warmup_safe_seq = [True, False, False, False, False, False, False, True, True]
    warmup_reasons_seq = [
        (),
        ("stale_sensor_or_command", "history_not_ready"),
        ("history_not_ready",),
        ("history_not_ready",),
        ("history_not_ready",),
        ("history_not_ready",),
        ("history_not_ready",),
        (),
        (),
    ]
    trs_warmup, m_warmup = run_synthetic_episode(warmup_safe_seq, warmup_reasons_seq)
    assert len(trs_warmup) == 9
    assert m_warmup["outcome"] == "SUCCEEDED"
    assert m_warmup["infeasibility_stop"] is False
    assert m_warmup["mission_pass"] is True
    assert m_warmup["safety_hold_pct"] == pytest.approx(100.0 * 6.0 / 9.0)

    sustained_seq = [True] + [False] * 12 + [True, True]
    trs_sustained, m_sustained = run_synthetic_episode(sustained_seq)
    assert m_sustained["steps"] == 13
    assert len(trs_sustained) == 13
    assert trs_sustained[-1].terminated is True
    assert trs_sustained[-1].truncated is False
    assert m_sustained["outcome"] == "FAILED"
    assert m_sustained["infeasibility_stop"] is True
    assert m_sustained["mission_pass"] is False
    assert m_sustained["safety_hold_pct"] == pytest.approx(100.0 * 12.0 / 13.0)


def test_collect_and_evaluate_episode_retry_mid_episode_runtime_error_without_state_leak(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz_retry")
    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    runtime = NinoAIRuntime(
        envelope=cfg.envelope,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
        temporal_encoder=encoder,
    )

    def make_snap(t_s: float, *, imu_age_s: float = 0.005) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=t_s,
            receipt_s=t_s + 0.002,
            accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=5.0,
            wheel_r_rad_s=5.0,
            nominal_v_m_s=0.6,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.6,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=imu_age_s,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
        )

    attempt_idx = 0
    step_in_attempt = 0
    close_calls = 0
    seen_session_dirs: list[Path | None] = []
    always_fail = False

    def fake_close() -> None:
        nonlocal close_calls
        close_calls += 1

    def fake_reset(*, world_key: str = "long_hall", session_dir: str | Path | None = None, **kwargs) -> SensorSnapshot:
        nonlocal attempt_idx, step_in_attempt
        attempt_idx += 1
        step_in_attempt = 0
        seen_session_dirs.append(Path(session_dir) if session_dir is not None else None)
        gz_env._episode_start_s = 1.0
        return make_snap(1.0)

    def fake_step_world(cmd_exec, *, requested_alpha: float = 1.0, safety_safe: bool = True):
        nonlocal step_in_attempt
        idx = step_in_attempt
        step_in_attempt += 1
        t_s = 1.0 + 0.1 * (idx + 1)

        if always_fail or attempt_idx == 1:
            if idx >= 5:
                raise RuntimeError("gz sim exited with code -9")
            next_snap = make_snap(t_s, imu_age_s=0.50)
            reward = 10.0
            done = False
            progress = 1.0 + idx
        else:
            done = idx == 1
            next_snap = make_snap(t_s, imu_age_s=0.005)
            reward = 1.5
            progress = 10.90 if done else 5.0

        info = GazeboStepInfo(
            stamp_s=t_s,
            progress_m=progress,
            truth_ct_m=0.02,
            est_ct_m=0.02,
            heading_err_rad=0.0,
            actual_v_m_s=float(cmd_exec[0]),
            actual_yaw_rad_s=0.0,
            vertical_accel_m_s2=0.4,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
            motor_load_proxy=0.1,
            stalled=False,
            succeeded=done,
            failed=False,
            failure_reason=None,
            infeasibility_stop=not safety_safe,
            terminated=done,
            truncated=False,
            reward_step=reward,
            pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
        )
        return next_snap, info

    gz_env.close = fake_close  # type: ignore[method-assign]
    gz_env.reset = fake_reset  # type: ignore[method-assign]
    gz_env.step_world = fake_step_world  # type: ignore[method-assign]

    base_sess = tmp_path / "sessions" / "ep01"
    transitions, metrics = gz_env.collect_episode(
        runtime,
        world_key="long_hall",
        episode_id="retry_ep",
        seed=7,
        session_dir=base_sess,
        max_attempts=3,
    )
    assert attempt_idx == 2
    assert close_calls == 2
    assert seen_session_dirs == [base_sess, base_sess.with_name("ep01_attempt2")]
    assert len(transitions) == 2
    assert metrics["steps"] == 2
    assert metrics["ep_reward"] == pytest.approx(3.0)
    assert metrics["outcome"] == "SUCCEEDED"
    assert metrics["infeasibility_stop"] is False
    assert metrics["mission_pass"] is True

    attempt_idx = 0
    close_calls = 0
    seen_session_dirs.clear()
    eval_sess = tmp_path / "sessions" / "eval01"
    eval_metrics = gz_env.evaluate_episode(
        runtime,
        world_key="ramp_7cm",
        seed=11,
        session_dir=eval_sess,
        max_attempts=3,
    )
    assert attempt_idx == 2
    assert close_calls == 2
    assert seen_session_dirs == [eval_sess, eval_sess.with_name("eval01_attempt2")]
    assert eval_metrics["steps"] == 2
    assert eval_metrics["ep_reward"] == pytest.approx(3.0)
    assert eval_metrics["world_key"] == "ramp_7cm"

    always_fail = True
    attempt_idx = 0
    close_calls = 0
    with pytest.raises(RuntimeError, match="-9"):
        gz_env.collect_episode(runtime, world_key="long_hall", max_attempts=2)
    assert attempt_idx == 2
    assert close_calls == 2


def test_stage_calibrate_checkpoint_resume_and_preset_invalidation(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    env = cfg.envelope
    sha = cfg.contract["sha256"]

    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
    )
    dynamics = NominalClosedLoopDynamics(tau_v=0.16, tau_w=0.15, dt_s=env.control_dt_s)
    bundle_path = tmp_path / "world_model" / "world_model_bundle.pt"
    save_world_model_bundle(
        bundle_path,
        encoder=encoder,
        world_model=wm,
        dynamics=dynamics,
        envelope=env,
        contract_sha256=sha,
        metrics={"val_1step_rmse": 0.1},
    )

    sac = RecurrentSAC(cfg.sac, contract_sha256=sha, envelope=env, seed=5)
    rl_dir = tmp_path / "train_rl"
    sac.save_checkpoint(rl_dir / "best_model" / "model.pt", cfg.contract)

    preset_a = GovernorPreset(name="alpha_a", max_cvar_cost=15.0, lambda_risk=0.40, progress_weight=8.0, min_alpha_floor=0.65)
    preset_b = GovernorPreset(name="beta_b", max_cvar_cost=12.0, lambda_risk=0.80, progress_weight=6.0, min_alpha_floor=0.60)

    class _FakeCalEnv:
        def __init__(self) -> None:
            self.calls: list[tuple[float, str, int, int]] = []

        def evaluate_episode(
            self,
            runtime: NinoAIRuntime,
            *,
            world_key: str,
            seed: int,
            session_dir: Path,
            max_attempts: int = 3,
        ) -> dict:
            lam = float(runtime.governor.config.lambda_risk)
            self.calls.append((lam, world_key, seed, max_attempts))
            az = 1.0 if lam < 0.60 else 2.5
            return {
                "world_key": world_key,
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "az_rms": az,
                "truth_ct_rmse_cm": 2.0,
            }

        def close(self) -> None:
            pass

    fake_env = _FakeCalEnv()
    out_dir = tmp_path / "cal_run"
    cal_path = stage_calibrate(
        cfg,
        out_dir,
        wm_bundle_path=bundle_path,
        rl_dir=rl_dir,
        presets=(preset_a, preset_b),
        seed=42,
        env=fake_env,  # type: ignore[arg-type]
        resume=True,
        max_attempts=4,
    )
    assert cal_path.is_file()
    id_worlds = tuple(ID_WORLD_SPECS.keys())
    assert len(fake_env.calls) == 2 * len(id_worlds)
    assert all(c[3] == 4 for c in fake_env.calls)

    ckpt_a = out_dir / "calibrate" / "checkpoints" / f"{preset_a.name}__{id_worlds[0]}.json"
    assert ckpt_a.is_file()
    ckpt_payload = json.loads(ckpt_a.read_text(encoding="utf-8"))
    expected_hash_a = hashlib.sha256(
        json.dumps(
            {
                "lambda_action": preset_a.lambda_action,
                "lambda_risk": preset_a.lambda_risk,
                "lambda_smooth": preset_a.lambda_smooth,
                "max_cvar_cost": preset_a.max_cvar_cost,
                "min_alpha_floor": preset_a.min_alpha_floor,
                "name": preset_a.name,
                "progress_weight": preset_a.progress_weight,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    assert ckpt_payload["preset_hash"] == expected_hash_a
    assert ckpt_payload["world_key"] == id_worlds[0]
    assert json.loads(cal_path.read_text(encoding="utf-8"))["winner"]["name"] == "alpha_a"

    fake_env.calls.clear()
    stage_calibrate(
        cfg,
        out_dir,
        wm_bundle_path=bundle_path,
        rl_dir=rl_dir,
        presets=(preset_a, preset_b),
        seed=42,
        env=fake_env,  # type: ignore[arg-type]
        resume=True,
        max_attempts=4,
    )
    assert fake_env.calls == []

    preset_a_changed = replace(preset_a, lambda_risk=0.95)
    fake_env.calls.clear()
    stage_calibrate(
        cfg,
        out_dir,
        wm_bundle_path=bundle_path,
        rl_dir=rl_dir,
        presets=(preset_a_changed, preset_b),
        seed=42,
        env=fake_env,  # type: ignore[arg-type]
        resume=True,
        max_attempts=4,
    )
    assert len(fake_env.calls) == len(id_worlds)
    assert {c[1] for c in fake_env.calls} == set(id_worlds)
    assert all(c[0] == pytest.approx(0.95) for c in fake_env.calls)
    updated_payload = json.loads(ckpt_a.read_text(encoding="utf-8"))
    assert updated_payload["preset_hash"] != expected_hash_a


def test_run_fair_benchmark_episode_checkpoints_partial_csv_and_resume(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    out_dir = tmp_path / "bench"

    class _FakeBenchEnv:
        def __init__(self, *, fail_on_world: str | None = None) -> None:
            self.fail_on_world = fail_on_world
            self.calls: list[tuple[str, str, int, int]] = []

        def evaluate_episode(
            self,
            runtime: NinoAIRuntime,
            *,
            world_key: str,
            seed: int,
            session_dir: Path,
            max_attempts: int = 3,
        ) -> dict:
            self.calls.append((runtime.mode.value, world_key, seed, max_attempts))
            if self.fail_on_world is not None and world_key == self.fail_on_world:
                raise RuntimeError("simulated mid-benchmark crash")
            return {
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "infeasibility_stop": False,
                "progress_m": 10.9,
                "duration_s": 18.0,
                "steps": 180,
                "avg_speed_m_s": 0.60,
                "speed_scale_mean": 1.0,
                "requested_alpha_mean": 1.0,
                "governor_intervened_pct": 0.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": 3.5,
                "truth_ct_max_cm": 5.0,
                "est_ct_rmse_cm": 3.0,
                "heading_rmse_deg": 1.5,
                "ay_rms": 0.8,
                "ay_peak": 4.0,
                "az_rms": 2.5,
                "az_peak": 9.0,
                "jerk_rms": 50.0,
                "roll_rate_rms": 0.2,
                "pitch_rate_rms": 0.3,
                "ep_reward": 18.0,
            }

        def close(self) -> None:
            pass

    first_ood_world = tuple(OOD_SCENARIO_SPECS.keys())[0]
    crashing_env = _FakeBenchEnv(fail_on_world=first_ood_world)
    with pytest.raises(RuntimeError, match="simulated mid-benchmark crash"):
        run_fair_benchmark(
            cfg,
            out_dir,
            arms=("B0",),
            id_seeds=1,
            ood_seeds=1,
            base_seed=100,
            allow_missing_ref=True,
            env=crashing_env,  # type: ignore[arg-type]
            resume=True,
            max_attempts=5,
        )

    id_worlds = tuple(ID_WORLD_SPECS.keys())
    ood_worlds = tuple(OOD_SCENARIO_SPECS.keys())
    assert len(crashing_env.calls) == len(id_worlds) + 1
    assert all(c[3] == 5 for c in crashing_env.calls)

    for w_key in id_worlds:
        ckpt = out_dir / "checkpoints" / f"B0__id__{w_key}__s100.json"
        assert ckpt.is_file()
        data = json.loads(ckpt.read_text(encoding="utf-8"))
        assert (data["arm"], data["split"], data["scope"], data["seed"]) == ("B0", "id", w_key, 100)

    partial_csv = out_dir / "ninoai_episodes_partial.csv"
    assert partial_csv.is_file()
    with partial_csv.open("r", encoding="utf-8", newline="") as f:
        partial_rows = list(csv.DictReader(f))
    assert len(partial_rows) == len(id_worlds)
    assert tuple(partial_rows[0].keys()) == EPISODE_CSV_COLUMNS

    resuming_env = _FakeBenchEnv(fail_on_world=None)
    artifacts = run_fair_benchmark(
        cfg,
        out_dir,
        arms=("B0",),
        id_seeds=1,
        ood_seeds=1,
        base_seed=100,
        allow_missing_ref=True,
        env=resuming_env,  # type: ignore[arg-type]
        resume=True,
        max_attempts=5,
    )
    assert [c[1] for c in resuming_env.calls] == list(ood_worlds)
    assert all(c[3] == 5 for c in resuming_env.calls)

    with partial_csv.open("r", encoding="utf-8", newline="") as f:
        final_partial_rows = list(csv.DictReader(f))
    with artifacts["episodes_csv"].open("r", encoding="utf-8", newline="") as f:
        final_ep_rows = list(csv.DictReader(f))
    assert len(final_partial_rows) == len(id_worlds) + len(ood_worlds)
    assert len(final_ep_rows) == len(id_worlds) + len(ood_worlds)

    resuming_env.calls.clear()
    run_fair_benchmark(
        cfg,
        out_dir,
        arms=("B0",),
        id_seeds=1,
        ood_seeds=1,
        base_seed=100,
        allow_missing_ref=True,
        env=resuming_env,  # type: ignore[arg-type]
        resume=True,
        max_attempts=5,
    )
    assert resuming_env.calls == []


def test_resolve_rl_eval_model_prefers_best_model_and_paired_wm(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    env = cfg.envelope
    sha = cfg.contract["sha256"]

    rl_dir = tmp_path / "train_rl"
    sac_best = RecurrentSAC(cfg.sac, contract_sha256=sha, envelope=env, seed=101)
    sac_best.save_checkpoint(rl_dir / "best_model" / "model.pt", cfg.contract)

    sac_latest = RecurrentSAC(cfg.sac, contract_sha256=sha, envelope=env, seed=202)
    sac_latest.save_checkpoint(rl_dir / "latest_checkpoint" / "model.pt", cfg.contract)

    torch.manual_seed(111)
    enc_best = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    wm_best = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
    )
    dyn = NominalClosedLoopDynamics(tau_v=0.16, tau_w=0.15, dt_s=env.control_dt_s)
    paired_wm_path = rl_dir / "best_model" / "world_model_bundle.pt"
    save_world_model_bundle(
        paired_wm_path,
        encoder=enc_best,
        world_model=wm_best,
        dynamics=dyn,
        envelope=env,
        contract_sha256=sha,
        metrics={"tag": "best_paired"},
    )

    wm_other_path = tmp_path / "world_model" / "world_model_bundle.pt"
    torch.manual_seed(999)
    wm_other = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
    )
    save_world_model_bundle(
        wm_other_path,
        encoder=enc_best,
        world_model=wm_other,
        dynamics=dyn,
        envelope=env,
        contract_sha256=sha,
        metrics={"tag": "stage2_other"},
    )

    resume_pt, _ = _resolve_rl_resume_model(rl_dir)
    eval_pt, eval_wm = _resolve_rl_eval_model(rl_dir)
    assert resume_pt == rl_dir / "latest_checkpoint" / "model.pt"
    assert eval_pt == rl_dir / "best_model" / "model.pt"
    assert eval_wm == paired_wm_path

    runtime = _build_arm_runtime(
        "B8",
        cfg,
        wm_bundle_path=None,
        rl_ckpt_path=rl_dir,
        governor_json_path=None,
        device="cpu",
    )
    assert runtime.sac_policy is not None
    assert runtime.world_model is not None
    for p_loaded, p_best in zip(runtime.sac_policy.actor.parameters(), sac_best.actor.parameters()):
        assert torch.allclose(p_loaded, p_best)
    assert any(
        not torch.allclose(p_loaded, p_latest)
        for p_loaded, p_latest in zip(runtime.sac_policy.actor.parameters(), sac_latest.actor.parameters())
    )
    for p_loaded, p_best in zip(runtime.world_model.parameters(), wm_best.parameters()):
        assert torch.allclose(p_loaded, p_best)

    captured_runtimes: list[NinoAIRuntime] = []

    class _SpyEnv:
        def evaluate_episode(self, rt: NinoAIRuntime, *, world_key: str, seed: int, session_dir: Path, max_attempts: int = 3) -> dict:
            captured_runtimes.append(rt)
            return {
                "world_key": world_key,
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "az_rms": 1.0,
                "truth_ct_rmse_cm": 2.0,
            }

        def close(self) -> None:
            pass

    preset = GovernorPreset(name="only", max_cvar_cost=15.0, lambda_risk=0.40, progress_weight=8.0, min_alpha_floor=0.65)
    stage_calibrate(
        cfg,
        tmp_path,
        wm_bundle_path=None,
        rl_dir=rl_dir,
        presets=(preset,),
        seed=7,
        env=_SpyEnv(),  # type: ignore[arg-type]
        resume=False,
    )
    assert captured_runtimes
    for p_loaded, p_best in zip(captured_runtimes[0].sac_policy.actor.parameters(), sac_best.actor.parameters()):
        assert torch.allclose(p_loaded, p_best)
    for p_loaded, p_best in zip(captured_runtimes[0].world_model.parameters(), wm_best.parameters()):
        assert torch.allclose(p_loaded, p_best)

    export_report = stage_export(cfg, tmp_path, rl_dir=rl_dir, seed=7)
    assert export_report.is_file()


def test_goal_2d_yaw_50hz_ct_override_and_pred_state_schema_parity(tmp_path: Path) -> None:
    cfg = load_experiment_config(SHARED_CFG_PATH)
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz_parity")
    assert gz_env.goal_yaw_tolerance_rad == pytest.approx(0.25)

    m_override_fail = compute_episode_metrics(
        truth_ct_m=[0.05, 0.08, 0.04],
        est_ct_m=[0.04, 0.06, 0.03],
        heading_err_rad=[0.0, 0.0, 0.0],
        imu_metrics={},
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=16.0,
        ep_reward=25.0,
        max_path_deviation_m=0.20,
        truth_ct_max_m_override=0.23,
    )
    assert m_override_fail["truth_ct_max_cm"] == pytest.approx(23.0)
    assert m_override_fail["mission_pass"] is False

    m_override_none = compute_episode_metrics(
        truth_ct_m=[0.05, 0.12, 0.04],
        est_ct_m=[0.04, 0.10, 0.03],
        heading_err_rad=[0.0, 0.0, 0.0],
        imu_metrics={},
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=16.0,
        ep_reward=25.0,
        max_path_deviation_m=0.20,
    )
    assert m_override_none["truth_ct_max_cm"] == pytest.approx(12.0)
    assert m_override_none["mission_pass"] is True

    gz_env._proc = object()  # type: ignore[assignment]
    gz_env._control_client = object()
    gz_env._episode_start_s = 1.0
    gz_env._episode_active = True
    gz_env._boundary_sim_s = 1.0
    gz_env._boundary_iter = 100
    gz_env._sync_iterations = 100
    gz_env._publish_cmd_vel = lambda v, w: None  # type: ignore[method-assign]
    gz_env._call_world_control = lambda *, pause, multi_step=0: None  # type: ignore[method-assign]

    step_time = {"t": 1.0, "iter": 100}

    def fake_barrier(expected_iterations: int | None = None) -> dict:
        step_time["t"] += 0.1
        step_time["iter"] += 100
        gz_env._boundary_sim_s = step_time["t"]
        gz_env._boundary_iter = step_time["iter"]
        return {"paused": True, "iterations": step_time["iter"], "sim_s": step_time["t"]}

    gz_env._pause_barrier = fake_barrier  # type: ignore[method-assign]
    gz_env._read_wheel_state = lambda: (8.0, 8.0, 0.5, 0.5)  # type: ignore[method-assign]
    gz_env.estimator.reset(0.0, 0.11, 0.0)

    truth_pose = {"val": (10.80, 0.18, 0.05, 0.5, 0.0)}
    gz_env._read_truth_pose = lambda: truth_pose["val"]  # type: ignore[method-assign]

    snap_2d_miss, info_2d_miss = gz_env.step_world((0.5, 0.0))
    assert info_2d_miss.succeeded is False
    expected_pred = NinoAIRuntime._build_pred_state(
        snap_2d_miss,
        extract_physics_features(snap_2d_miss, envelope=gz_env.envelope).raw,
    )
    assert np.allclose(info_2d_miss.pred_state, expected_pred)
    assert info_2d_miss.pred_state[2] == pytest.approx(0.0)

    truth_pose["val"] = (10.95, 0.05, 0.30, 0.5, 0.0)
    _, info_yaw_miss = gz_env.step_world((0.5, 0.0))
    assert info_yaw_miss.succeeded is False

    truth_pose["val"] = (10.95, 0.05, 0.10, 0.5, 0.0)
    _, info_ok = gz_env.step_world((0.5, 0.0))
    assert info_ok.succeeded is True

    gz_env._truth_ct_max_m = 0.40
    truth_pose["val"] = (5.0, 0.05, 0.0, 0.5, 0.0)
    _, info_depart = gz_env.step_world((0.5, 0.0))
    assert info_depart.failed is True
    assert info_depart.failure_reason == "corridor_departure"


def test_imu_parity_tracker_window_clipping_and_jerk_gap_cap() -> None:
    tracker = ImuParityTracker(cutoff_hz=5.0, max_gap_s=0.30, jerk_max_gap_s=0.10)
    q_id = (0.0, 0.0, 0.0, 1.0)
    tracker.append(0.50, (0.0, 0.0, GRAVITY_M_S2 + 50.0), q_id, (0.0, 0.0, 0.0))
    tracker.append(0.52, (0.0, 0.0, GRAVITY_M_S2), q_id, (0.0, 0.0, 0.0))

    tracker.append(1.00, (0.0, 0.0, GRAVITY_M_S2), q_id, (0.1, 0.0, 0.0))
    tracker.append(1.02, (0.0, 0.0, GRAVITY_M_S2 + 2.0), q_id, (0.1, 0.0, 0.0))
    tracker.append(1.20, (0.0, 0.0, GRAVITY_M_S2 + 12.0), q_id, (0.1, 0.0, 0.0))
    tracker.append(1.22, (0.0, 0.0, GRAVITY_M_S2 + 12.0), q_id, (0.1, 0.0, 0.0))

    tracker.append(2.00, (0.0, 0.0, GRAVITY_M_S2 + 80.0), q_id, (0.0, 0.0, 0.0))

    unclipped = tracker.metrics()
    clipped = tracker.metrics(start_s=1.00, end_s=1.22)
    assert clipped["sample_count"] == pytest.approx(4.0)
    assert clipped["az_peak"] < unclipped["az_peak"]

    s_ep = [s for s in tracker._samples if 1.00 - 1e-9 <= s.stamp_s <= 1.22 + 1e-9]
    j_01 = (s_ep[1].filtered_acc[2] - s_ep[0].filtered_acc[2]) / 0.02
    j_23 = (s_ep[3].filtered_acc[2] - s_ep[2].filtered_acc[2]) / 0.02
    expected_jerk_rms = math.sqrt(0.5 * (j_01 * j_01 + j_23 * j_23))
    assert clipped["jerk_rms"] == pytest.approx(expected_jerk_rms, rel=1e-5)

    w0, w1, w2 = 0.02, 0.18, 0.02
    expected_az_rms = math.sqrt(
        (w0 * s_ep[0].filtered_acc[2] ** 2 + w1 * s_ep[1].filtered_acc[2] ** 2 + w2 * s_ep[2].filtered_acc[2] ** 2)
        / (w0 + w1 + w2)
    )
    assert clipped["az_rms"] == pytest.approx(expected_az_rms, rel=1e-5)


def test_fair_benchmark_report_includes_pure_b115_table2_tags_and_confounds(tmp_path: Path) -> None:
    stat = {"mean": 100.0, "std": 0.0, "median": 100.0, "max": 100.0, "n": 5.0}
    ref_group = {
        "mission_pass_pct": stat,
        "amcl_rmse_cm": {"mean": 3.2, "std": 0.4, "median": 3.1, "max": 3.8, "n": 5.0},
        "az_rms": {"mean": 4.1, "std": 0.3, "median": 4.0, "max": 4.5, "n": 5.0},
        "avg_speed_m_s": {"mean": 0.62, "std": 0.01, "median": 0.62, "max": 0.63, "n": 5.0},
        "speed_scale_mean": {"mean": 1.0, "std": 0.0, "median": 1.0, "max": 1.0, "n": 5.0},
    }
    ref = {
        "id_3map": {
            "ALL_3_MAPS": {
                "ADRC": ref_group,
                "PURE_B115": ref_group,
                "OPT1_100K": ref_group,
            }
        },
        "ood": {
            "ALL_OOD_SCENARIOS": {
                "PURE_B115": ref_group,
                "OPT1_100K": ref_group,
            }
        },
    }
    rows = [
        {
            "scope": "long_hall",
            "split": "id",
            "arm": "B8",
            "group": "NinoAI-B8",
            "seed": 100,
            "outcome": "SUCCEEDED",
            "mission_pass": True,
            "mission_pass_pct": 100.0,
            "infeasibility_stop": False,
            "progress_m": 10.9,
            "duration_s": 18.0,
            "steps": 180,
            "avg_speed_m_s": 0.60,
            "speed_scale_mean": 0.90,
            "requested_alpha_mean": 0.90,
            "governor_intervened_pct": 20.0,
            "safety_hold_pct": 0.0,
            "truth_ct_rmse_cm": 3.5,
            "truth_ct_max_cm": 6.0,
            "est_ct_rmse_cm": 3.2,
            "heading_rmse_deg": 1.5,
            "ay_rms": 0.8,
            "ay_peak": 4.0,
            "az_rms": 2.5,
            "az_peak": 9.0,
            "jerk_rms": 50.0,
            "roll_rate_rms": 0.2,
            "pitch_rate_rms": 0.3,
            "ep_reward": 18.0,
        },
        {
            "scope": "S1_payload_heavy_asym",
            "split": "ood",
            "arm": "B8",
            "group": "NinoAI-B8",
            "seed": 100,
            "outcome": "SUCCEEDED",
            "mission_pass": True,
            "mission_pass_pct": 100.0,
            "infeasibility_stop": False,
            "progress_m": 10.9,
            "duration_s": 18.0,
            "steps": 180,
            "avg_speed_m_s": 0.60,
            "speed_scale_mean": 0.90,
            "requested_alpha_mean": 0.90,
            "governor_intervened_pct": 20.0,
            "safety_hold_pct": 0.0,
            "truth_ct_rmse_cm": 3.9,
            "truth_ct_max_cm": 7.0,
            "est_ct_rmse_cm": 3.4,
            "heading_rmse_deg": 1.8,
            "ay_rms": 0.9,
            "ay_peak": 4.5,
            "az_rms": 2.8,
            "az_peak": 10.0,
            "jerk_rms": 55.0,
            "roll_rate_rms": 0.2,
            "pitch_rate_rms": 0.3,
            "ep_reward": 17.0,
        },
    ]

    artifacts = generate_benchmark_artifacts(rows, tmp_path / "rep", ref=ref, id_seeds=3, ood_seeds=3)
    md = artifacts["report_md"].read_text(encoding="utf-8")
    assert "Pure LADRC wc30 (torque-rl2)" in md
    assert "Pure LADRC B115 (torque-rl2)" in md
    assert md.index("Pure LADRC B115 (torque-rl2)") < md.index("Opt1 LADRC+SAC 100K")
    assert "| Scope | Group | Pass (%) | CT RMSE (cm) [AMCL / Truth] | az_rms (m/s^2) | Avg Speed (m/s) |" in md
    table2 = md.split("## 2. OOD 4-Scenario Robustness")[1].split("## 3.")[0]
    assert "[AMCL]" in table2
    assert "[Truth]" in table2
    sec4 = md.split("## 4. Fairness & Confounds Disclosure")[1]
    for token in (
        "hall_half_width_m=2.0",
        "best_model/model.pt",
        "world_model_finetune_meta.json",
        "min_alpha_floor",
        "|yaw| <= 0.25 rad",
        "truth_ct_max <= 0.20 m",
        "0.10 s",
        "NumpyNinoAIActor",
    ):
        assert token in sec4
