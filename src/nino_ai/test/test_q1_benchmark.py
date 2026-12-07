from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import yaml

from nino_ai.config_loader import load_experiment_config
from nino_ai.contracts import FEATURE_DIM, contract_identity
from nino_ai.gazebo_env import (
    DRIVE_DIAG_FALLBACK_INDICES,
    DRIVE_DIAG_FIELD_NAMES,
    DriveDiagnosticsTracker,
    compute_episode_metrics,
    weighted_quantile,
)
from nino_ai.gazebo_trainer import save_world_model_bundle
from nino_ai.history import GRUTemporalEncoder
from nino_ai.learning import RecurrentSAC
from nino_ai.runtime import ControllerMode
from nino_ai.q1_benchmark import (
    DEFAULT_Q1_CONFIG_PATH,
    DEFAULT_Q1_REF_CSV,
    EPISODE_CSV_COLUMNS,
    Q1_METRIC_KEYS,
    Q1_REF_CONTROLLER_KEYS,
    Q1_SCENARIOS,
    STAT_TEST_METRICS,
    compute_paired_stat_tests,
    load_q1_reference_episodes,
    run_q1_benchmark,
)
from nino_ai.world_model import NinoWorldEnsemble

NINO_AI_ROOT = Path(__file__).resolve().parents[1]
Q1_EFFORT_DRIVE_YAML = NINO_AI_ROOT / "config" / "effort_drive_q1_1000hz.yaml"
Q1_SHOT1_YAML = NINO_AI_ROOT / "config" / "gazebo_q1_075ms.yaml"
Q1_SHOT2_YAML = NINO_AI_ROOT / "config" / "gazebo_q1_shot2_075ms.yaml"


def test_drive_diagnostics_tracker_zoh_math_clipping_and_parsing() -> None:
    tracker = DriveDiagnosticsTracker(wheel_radius=0.0625, sat_limit=2.0)

    # Pre-episode sample (must be clipped out when start_sim_s=1.0).
    tracker.append(0.50, 0.0, 0.0, 2.0, 2.0, 5.0, 5.0, True, True)

    # Active window timestamps: 1.00, 1.02 (duplicate overridden), 1.05, 1.10
    # Sorted unique timestamps: [1.00, 1.02, 1.05, 1.10]
    # np.diff(ct, prepend=ct[0]) = [0.00, 0.02, 0.03, 0.05] -> cw[0]=cw[1] => [0.02, 0.02, 0.03, 0.05]
    tracker.append(1.00, 8.0, 8.0, 1.0, 1.0, 0.4, 0.6, False, False)
    tracker.append(1.02, 0.0, 0.0, 0.0, 0.0, 9.0, 9.0, True, True)
    tracker.append(1.02, 10.0, 10.0, 2.0, 1.5, 1.0, 1.0, True, False)
    tracker.append(1.05, 12.0, 8.0, -1.99995, 0.5, 0.8, 0.6, False, True)
    tracker.append(1.10, 8.0, 12.0, 0.5, 0.5, 0.0, 0.0, False, False)

    # Post-episode sample (must be clipped out when end_sim_s=1.10).
    tracker.append(1.20, 0.0, 0.0, 2.0, 2.0, 4.0, 4.0, True, True)

    m = tracker.compute_metrics(start_sim_s=1.00, end_sim_s=1.10)
    cw = np.array([0.02, 0.02, 0.03, 0.05], dtype=np.float64)
    tau_l = np.array([0.4, 1.0, 0.8, 0.0], dtype=np.float64)
    tau_r = np.array([0.6, 1.0, 0.6, 0.0], dtype=np.float64)
    expected_rms = math.sqrt(float(np.average(0.5 * (tau_l**2 + tau_r**2), weights=cw)))
    expected_l2 = float(np.sum((tau_l**2 + tau_r**2) * cw))
    expected_slew = 100.0 * float(np.average([0.0, 1.0, 1.0, 0.0], weights=cw))
    expected_sat = 100.0 * float(np.average([0.0, 1.0, 1.0, 0.0], weights=cw))
    expected_speed = float(np.average(0.0625 * np.array([8.0, 10.0, 10.0, 10.0]), weights=cw))

    assert m["sample_count"] == pytest.approx(4.0)
    assert m["torque_rms_nm"] == pytest.approx(expected_rms, rel=1e-9)
    assert m["torque_l2_energy"] == pytest.approx(expected_l2, rel=1e-9)
    assert m["slew_pct"] == pytest.approx(expected_slew, rel=1e-9)
    assert m["sat_pct"] == pytest.approx(expected_sat, rel=1e-9)
    assert m["diag_avg_speed_m_s"] == pytest.approx(expected_speed, rel=1e-9)

    # Configurable sat_limit override.
    m_high_sat = tracker.compute_metrics(start_sim_s=1.00, end_sim_s=1.10, sat_limit=2.5)
    assert m_high_sat["sat_pct"] == pytest.approx(0.0)

    # Header-label parsing and fallback positional index parsing.
    t_parse = DriveDiagnosticsTracker(wheel_radius=0.0625, sat_limit=2.0)
    reordered_labels = list(reversed(DRIVE_DIAG_FIELD_NAMES))
    reordered_vals = [1.0, 0.0, 0.5, 0.5, 1.0, 2.0, 8.0, 8.0, 2.00]
    rec1 = t_parse.append_from_array(reordered_vals, labels=reordered_labels)
    assert rec1 is not None
    assert rec1.sim_time_s == pytest.approx(2.00)
    assert rec1.left_pi_nm == pytest.approx(2.0)
    assert rec1.right_limited is True and rec1.left_limited is False

    raw_array = [0.0] * 24
    fallback_vals = [2.02, 12.0, 12.0, 0.5, 0.5, 0.3, 0.4, 0.0, 0.0]
    for idx, val in zip(DRIVE_DIAG_FALLBACK_INDICES, fallback_vals):
        raw_array[idx] = val
    rec2 = t_parse.append_from_array(raw_array, labels=None)
    assert rec2 is not None
    assert rec2.sim_time_s == pytest.approx(2.02)
    assert rec2.left_applied_nm == pytest.approx(0.3)
    assert rec2.right_applied_nm == pytest.approx(0.4)


def test_weighted_quantile_and_compute_episode_metrics_backward_compat() -> None:
    vals = [0.01, 0.05, 0.10, 0.20]
    weights = [0.50, 0.30, 0.15, 0.05]
    # CDF: [0.50, 0.80, 0.95, 1.00] -> q=0.95 maps directly to 0.10.
    assert weighted_quantile(vals, weights, 0.95) == pytest.approx(0.10, abs=1e-9)
    assert math.isnan(weighted_quantile([], [], 0.95))

    imu_m = {"ay_rms": 1.1, "ay_peak": 2.0, "az_rms": 2.2, "az_peak": 4.0, "jerk_rms": 90.0}
    m_compat = compute_episode_metrics(
        truth_ct_m=vals,
        est_ct_m=vals,
        heading_err_rad=[0.01, -0.02, 0.03, -0.01],
        imu_metrics=imu_m,
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=18.0,
        ep_reward=10.0,
        step_dts_s=weights,
    )
    assert m_compat["truth_ct_p95_cm"] == pytest.approx(10.0, abs=1e-9)
    assert math.isnan(m_compat["torque_rms_nm"])
    assert math.isnan(m_compat["torque_l2_energy"])
    assert math.isnan(m_compat["slew_pct"])
    assert math.isnan(m_compat["sat_pct"])

    m_with_drive = compute_episode_metrics(
        truth_ct_m=vals,
        est_ct_m=vals,
        heading_err_rad=[0.01, -0.02, 0.03, -0.01],
        imu_metrics=imu_m,
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=18.0,
        ep_reward=10.0,
        drive_metrics={
            "torque_rms_nm": 0.44,
            "torque_l2_energy": 7.2,
            "slew_pct": 52.0,
            "sat_pct": 11.5,
        },
    )
    assert m_with_drive["torque_rms_nm"] == pytest.approx(0.44)
    assert m_with_drive["torque_l2_energy"] == pytest.approx(7.2)
    assert m_with_drive["slew_pct"] == pytest.approx(52.0)
    assert m_with_drive["sat_pct"] == pytest.approx(11.5)


def test_q1_configs_parity_and_shared_contract_sha() -> None:
    ed_params = yaml.safe_load(Q1_EFFORT_DRIVE_YAML.read_text(encoding="utf-8"))["effort_drive"]["ros__parameters"]
    assert ed_params["control_rate"] == pytest.approx(1000.0)
    assert ed_params["max_velocity_control_torque"] == pytest.approx(2.0)
    assert ed_params["max_effort_rate"] == pytest.approx(10.0)
    assert ed_params["max_wheel_torque"] == pytest.approx(12.0)
    assert ed_params["odom_publish_rate"] == pytest.approx(50.0)
    assert ed_params["torque_status_publish_rate"] == pytest.approx(50.0)
    assert ed_params["wheel_radius"] == pytest.approx(0.0625)
    assert ed_params["wheel_separation"] == pytest.approx(0.34273666)

    cfg1 = load_experiment_config(Q1_SHOT1_YAML)
    cfg2 = load_experiment_config(Q1_SHOT2_YAML)

    assert cfg1.contract["sha256"] == cfg2.contract["sha256"]
    assert cfg1.contract["sha256"] == contract_identity(cfg1.envelope)["sha256"]
    assert cfg1.config_sha256 != cfg2.config_sha256

    for cfg in (cfg1, cfg2):
        assert cfg.envelope.min_alpha == pytest.approx(0.82)
        assert cfg.gazebo.deadline_s == pytest.approx(90.0)
        assert Path(cfg.gazebo.effort_drive_config).resolve() == Q1_EFFORT_DRIVE_YAML.resolve()
        assert cfg.gazebo.kp_y == pytest.approx(3.20)
        assert cfg.gazebo.kp_yaw == pytest.approx(2.60)
        assert cfg.gazebo.kd_yaw == pytest.approx(0.24)
        assert cfg.sac.init_alpha == pytest.approx(0.05)
        assert cfg.sac.actor_lr == pytest.approx(0.0008)
        assert cfg.sac.critic_lr == pytest.approx(0.0008)
        assert cfg.sac.alpha_lr == pytest.approx(0.003)
        assert cfg.sac.target_entropy == pytest.approx(-0.5)

    assert cfg1.reward.progress_weight == pytest.approx(12.0)
    assert cfg1.reward.speed_scale_m_s == pytest.approx(0.18)
    assert cfg1.reward.speed_weight == pytest.approx(0.15)
    assert cfg1.reward.cross_weight == pytest.approx(1.40)
    assert cfg1.reward.impact_scale_m_s2 == pytest.approx(4.0)
    assert cfg1.reward.impact_weight == pytest.approx(0.70)
    assert cfg1.reward.stall_penalty_per_s == pytest.approx(2.50)

    assert cfg2.reward.progress_weight == pytest.approx(14.0)
    assert cfg2.reward.speed_scale_m_s == pytest.approx(0.16)
    assert cfg2.reward.speed_weight == pytest.approx(0.30)
    assert cfg2.reward.cross_weight == pytest.approx(1.60)
    assert cfg2.reward.impact_scale_m_s2 == pytest.approx(4.5)
    assert cfg2.reward.impact_weight == pytest.approx(0.55)
    assert cfg2.reward.stall_penalty_per_s == pytest.approx(3.00)


class _MockQ1Env:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    def evaluate_episode(
        self,
        runtime,
        *,
        world_key: str,
        seed: int,
        session_dir=None,
        max_attempts: int = 3,
    ) -> dict:
        mode = runtime.mode
        self.calls.append((mode.value, world_key, int(seed)))
        if mode == ControllerMode.RMBRL_RG:
            base = 2.0
        elif mode == ControllerMode.RECURRENT_SAC:
            base = 2.4
        else:
            base = 3.2
        jitter = 0.15 * float(seed)
        return {
            "outcome": "SUCCEEDED",
            "mission_pass": True,
            "infeasibility_stop": False,
            "progress_m": 11.0,
            "duration_s": 17.5 + 0.1 * seed,
            "ep_reward": 99.0,
            "steps": 175,
            "avg_speed_m_s": 0.62 - 0.002 * seed,
            "speed_scale_mean": 0.96 if mode != ControllerMode.CLASSICAL else 1.0,
            "truth_ct_rmse_cm": base + jitter,
            "truth_ct_p95_cm": (base + jitter) * 1.9,
            "truth_ct_max_cm": (base + jitter) * 2.3,
            "est_ct_rmse_cm": base + 0.1,
            "heading_rmse_deg": 2.1 + 0.05 * seed,
            "ay_rms": 1.6 + 0.04 * seed,
            "az_rms": 2.4 + 0.08 * seed,
            "jerk_rms": 110.0 + 3.0 * seed,
            "torque_rms_nm": 0.43 + 0.005 * seed,
            "torque_l2_energy": 6.8 + 0.2 * seed,
            "slew_pct": 48.0 + 0.5 * seed,
            "sat_pct": 9.0 + 0.2 * seed,
        }

    def close(self) -> None:
        pass


def _write_synthetic_q1_ref_csv(path: Path, seeds: int) -> Path:
    fields = [
        "group",
        "scenario_key",
        "ctrl_key",
        "seed",
        "outcome",
        "mission_pass_pct",
        "amcl_rmse_cm",
        "amcl_p95_cm",
        "amcl_max_cm",
        "heading_rmse_deg",
        "ay_rms",
        "az_rms",
        "jerk_rms",
        "duration_s",
        "avg_speed_m_s",
        "speed_scale_mean",
        "torque_rms_nm",
        "torque_l2_energy",
        "slew_pct",
        "sat_pct",
        "steps",
        "source",
    ]
    rows = []
    for sc in Q1_SCENARIOS:
        for c_idx, ctrl_key in enumerate(Q1_REF_CONTROLLER_KEYS):
            for seed in range(1, seeds + 1):
                offset = 0.35 * c_idx + 0.1 * seed
                rows.append(
                    {
                        "group": sc.group,
                        "scenario_key": sc.scenario_key,
                        "ctrl_key": ctrl_key,
                        "seed": seed,
                        "outcome": "SUCCEEDED",
                        "mission_pass_pct": 100.0 if c_idx >= 4 else 80.0,
                        "amcl_rmse_cm": 3.5 + offset,
                        "amcl_p95_cm": 7.0 + 1.5 * offset,
                        "amcl_max_cm": 9.0 + 1.8 * offset,
                        "heading_rmse_deg": 2.5 + 0.1 * offset,
                        "ay_rms": 2.0 + 0.1 * offset,
                        "az_rms": 3.0 + 0.15 * offset,
                        "jerk_rms": 130.0 + 4.0 * offset,
                        "duration_s": 18.0 + 0.2 * offset,
                        "avg_speed_m_s": 0.60,
                        "speed_scale_mean": 0.98 if "SAC" in ctrl_key else 1.0,
                        "torque_rms_nm": 0.45 + 0.01 * offset,
                        "torque_l2_energy": 7.5 + 0.3 * offset,
                        "slew_pct": 55.0,
                        "sat_pct": 12.0,
                        "steps": 360,
                        "source": "synthetic",
                    }
                )
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _make_dummy_artifacts(tmp_path: Path, cfg) -> tuple[Path, Path]:
    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
    )
    wm_path = tmp_path / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_path,
        encoder=enc,
        world_model=wm,
        dynamics=wm.dynamics,
        envelope=cfg.envelope,
        contract_sha256=cfg.contract["sha256"],
        metrics={"val_1step_rmse": 0.1},
    )
    sac = RecurrentSAC(cfg.sac, contract_sha256=cfg.contract["sha256"], envelope=cfg.envelope)
    ckpt_path = tmp_path / "model.pt"
    sac.save_checkpoint(ckpt_path, cfg.contract)
    return wm_path, ckpt_path


def test_q1_benchmark_end_to_end_resume_stats_report_and_figures(tmp_path: Path) -> None:
    cfg = load_experiment_config(DEFAULT_Q1_CONFIG_PATH)
    wm_path, ckpt_path = _make_dummy_artifacts(tmp_path, cfg)

    ref_csv = DEFAULT_Q1_REF_CSV if DEFAULT_Q1_REF_CSV.is_file() else _write_synthetic_q1_ref_csv(tmp_path / "ref_q1.csv", seeds=3)
    ref_rows = load_q1_reference_episodes(ref_csv)
    assert len(ref_rows) > 0
    assert {r["ctrl_key"] for r in ref_rows} == set(Q1_REF_CONTROLLER_KEYS)
    assert {r["scenario_key"] for r in ref_rows} == {sc.scenario_key for sc in Q1_SCENARIOS}

    out_dir = tmp_path / "q1_out"
    env = _MockQ1Env()
    artifacts = run_q1_benchmark(
        cfg,
        out_dir,
        arms=("B0", "B4", "B8"),
        seeds=3,
        wm_bundle_path=wm_path,
        rl_ckpt_path=ckpt_path,
        q1_ref_csv=ref_csv,
        env=env,
        resume=True,
        arm_label_prefix="shot1",
    )

    assert len(env.calls) == 3 * 6 * 3
    for key in ("episodes_csv", "summary_csv", "stat_tests_csv", "report_md", "fig_indist", "fig_ood"):
        assert artifacts[key].is_file()
        assert artifacts[key].stat().st_size > 0

    # Verify per-episode checkpoint files exist with exact naming convention.
    assert (out_dir / "checkpoints" / "B8__ID1_long_hall__s1.json").is_file()
    assert (out_dir / "checkpoints" / "B0__S3_unseen_cables_ood__s3.json").is_file()

    # Verify resume skips all completed episodes.
    env_resume = _MockQ1Env()
    run_q1_benchmark(
        cfg,
        out_dir,
        arms=("B0", "B4", "B8"),
        seeds=3,
        wm_bundle_path=wm_path,
        rl_ckpt_path=ckpt_path,
        q1_ref_csv=ref_csv,
        env=env_resume,
        resume=True,
        arm_label_prefix="shot1",
    )
    assert len(env_resume.calls) == 0

    # Verify episodes CSV contains all 15 physical metrics and ZERO RL reward columns.
    with artifacts["episodes_csv"].open("r", encoding="utf-8", newline="") as f:
        ep_reader = csv.DictReader(f)
        assert tuple(ep_reader.fieldnames or ()) == EPISODE_CSV_COLUMNS
        ep_rows = list(ep_reader)
    assert len(ep_rows) == 3 * 6 * 3
    assert "ep_reward" not in (ep_reader.fieldnames or ())
    assert "reward" not in (ep_reader.fieldnames or ())

    # Verify summary CSV covers ALL_IN_DIST, ALL_OOD, and all 6 scenarios for all 7 Q1 + 3 NinoAI controllers.
    with artifacts["summary_csv"].open("r", encoding="utf-8", newline="") as f:
        sum_rows = list(csv.DictReader(f))
    scopes = {r["scope"] for r in sum_rows}
    controllers = {r["controller"] for r in sum_rows}
    assert scopes == {"ALL_IN_DIST", "ALL_OOD", *(sc.scenario_key for sc in Q1_SCENARIOS)}
    assert set(Q1_REF_CONTROLLER_KEYS).issubset(controllers)
    assert {"NinoAI_B0_shot1", "NinoAI_B4_shot1", "NinoAI_B8_shot1"}.issubset(controllers)
    assert {r["metric"] for r in sum_rows} == set(Q1_METRIC_KEYS)

    # Verify exact summary math for NinoAI_B8_shot1 on ID1_long_hall ct_rmse_cm (2.15, 2.30, 2.45).
    b8_id1_ct = next(
        r
        for r in sum_rows
        if r["scope"] == "ID1_long_hall"
        and r["controller"] == "NinoAI_B8_shot1"
        and r["metric"] == "ct_rmse_cm"
    )
    expected_vals = np.array([2.15, 2.30, 2.45])
    assert float(b8_id1_ct["mean"]) == pytest.approx(float(np.mean(expected_vals)), rel=1e-6)
    assert float(b8_id1_ct["std"]) == pytest.approx(float(np.std(expected_vals, ddof=1)), rel=1e-6)
    assert float(b8_id1_ct["median"]) == pytest.approx(float(np.median(expected_vals)), rel=1e-6)
    q25, q75 = np.percentile(expected_vals, [25.0, 75.0])
    assert float(b8_id1_ct["iqr"]) == pytest.approx(float(q75 - q25), rel=1e-6)
    assert float(b8_id1_ct["max"]) == pytest.approx(2.45, rel=1e-6)
    assert int(float(b8_id1_ct["n"])) == 3

    # Verify paired Wilcoxon + Cohen's d tests for both B8 and B4 vs all 7 Q1 baselines on ALL_IN_DIST & ALL_OOD.
    with artifacts["stat_tests_csv"].open("r", encoding="utf-8", newline="") as f:
        stat_rows = list(csv.DictReader(f))
    assert {r["proposed"] for r in stat_rows} == {"NinoAI_B8_shot1", "NinoAI_B4_shot1"}
    for scope_name in ("ALL_IN_DIST", "ALL_OOD"):
        for prop_key in ("NinoAI_B8_shot1", "NinoAI_B4_shot1"):
            scoped = [r for r in stat_rows if r["scope"] == scope_name and r["proposed"] == prop_key]
            assert {r["baseline"] for r in scoped} == set(Q1_REF_CONTROLLER_KEYS)
            assert {r["metric"] for r in scoped} == set(STAT_TEST_METRICS)
            assert all(int(r["n_pairs"]) == 9 for r in scoped)

    # Verify Markdown report structure and absence of RL reward in tables.
    report_text = artifacts["report_md"].read_text(encoding="utf-8")
    assert "## 1. Protocol Parity & Disclosed Architectural Differences" in report_text
    assert "## 2. In-Distribution 3-Map Summary" in report_text
    assert "## 3. Zero-Shot OOD Summary" in report_text
    assert "## 4. Per-Scenario 15-Metric Breakdown" in report_text
    assert "q1_ninoai_indist_comparison.png" in report_text
    assert "q1_ninoai_ood_comparison.png" in report_text
    assert "ep_reward" not in report_text
    assert "RewV2" not in report_text

    # Verify PNG magic bytes.
    for fig_key in ("fig_indist", "fig_ood"):
        assert artifacts[fig_key].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_stat_tests_identical_zero_diff_and_cli_help() -> None:
    identical_rows = []
    for seed in (1, 2, 3):
        for ctrl in ("NinoAI_B8", "PID"):
            identical_rows.append(
                {
                    "group": "in_distribution",
                    "scenario_key": "ID1_long_hall",
                    "ctrl_key": ctrl,
                    "seed": seed,
                    **{k: 1.0 for k in Q1_METRIC_KEYS},
                }
            )
    res = compute_paired_stat_tests(
        identical_rows,
        proposed_keys=("NinoAI_B8",),
        baseline_keys=("PID",),
    )
    assert res
    assert all(r["test"] == "wilcoxon_identical" and r["p_value"] == 1.0 and r["cohen_d"] == 0.0 for r in res)

    proc = subprocess.run(
        [sys.executable, "-W", "error", "-m", "nino_ai.q1_benchmark", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--arm-label-prefix" in proc.stdout
    assert "--no-resume" in proc.stdout
