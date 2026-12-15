from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy import signal

import nino_ai
from nino_ai import (
    CORRIDOR_LIMIT_CM,
    HELD_OUT_RANDOMIZED_WORLDS,
    HELD_OUT_RANDOMIZED_WORLDS_12,
    HV_NADIR_REF,
    NOMINAL_MASS_KG,
    BestConvergenceTracker,
    DriveDiagnosticsSample,
    FeasibilitySpec,
    Gen3EpisodeMetrics,
    ImuSampleRecord,
    TrainingConfig,
    compute_barn_score,
    compute_episode_metrics,
    compute_gen3_waveform_metrics,
    compute_hv4d_point,
    evaluate_feasibility,
    iqm,
    iso2631_filters,
    load_experiment_config,
    paired_wilcoxon_holm,
    parse_randomized_world_key,
    prob_improvement_ci,
    run_randomized_quality_eval,
    stratified_bootstrap_iqm_ci,
    wilson_ci,
)
from nino_ai.config_loader import _parse_training
from nino_ai.eval_randomized_quality import TUNE_RANDOMIZED_WORLDS
from nino_ai.ood_worlds import ID_WORLD_SPECS, OOD_SCENARIO_SPECS


def test_iso2631_wk_wd_frequency_response() -> None:
    (bk, ak), (bd, ad) = iso2631_filters(fs=50.0)
    freqs = np.array([1.0, 2.0, 5.0, 8.0], dtype=np.float64)
    _, hk = signal.freqz(bk, ak, worN=freqs, fs=50.0)
    _, hd = signal.freqz(bd, ad, worN=freqs, fs=50.0)

    expected_wk = np.array([0.482, 0.533, 1.044, 1.021], dtype=np.float64)
    expected_wd = np.array([1.011, 0.888, 0.395, 0.231], dtype=np.float64)

    assert np.allclose(np.abs(hk), expected_wk, atol=0.03)
    assert np.allclose(np.abs(hd), expected_wd, atol=0.03)


def test_waveform_vdv_analytic_and_gen3_episode_metrics() -> None:
    fs = 50.0
    dur_s = 16.0
    t_imu = np.arange(0.0, dur_s, 1.0 / fs, dtype=np.float64)
    f_sig = 5.0
    amp = 2.0
    az = amp * np.sin(2.0 * math.pi * f_sig * t_imu)
    ax = np.zeros_like(t_imu)
    ay = np.zeros_like(t_imu)

    (bk, ak), _ = iso2631_filters(fs=fs)
    _, hk = signal.freqz(bk, ak, worN=[f_sig], fs=fs)
    wk_5hz = float(np.abs(hk[0]))
    vdv_analytic = wk_5hz * amp * ((3.0 / 8.0) * dur_s) ** 0.25

    t_pose = np.arange(0.0, dur_s, 0.1, dtype=np.float64)
    ct_m = np.zeros_like(t_pose)
    ct_m[:10] = 0.08
    ct_m[10:20] = 0.12
    yaw_err = np.zeros_like(t_pose)
    yaw_err[:10] = math.radians(7.0)
    v_body = np.full_like(t_pose, 0.75)

    t_ctrl = np.arange(0.0, dur_s, 0.02, dtype=np.float64)
    tau_l = np.full_like(t_ctrl, 0.5)
    tau_r = np.full_like(t_ctrl, 0.5)
    w_l = np.full_like(t_ctrl, 0.75 / 0.0625)
    w_r = np.full_like(t_ctrl, 0.75 / 0.0625)

    wf = compute_gen3_waveform_metrics(
        imu_t=t_imu,
        ax=ax,
        ay=ay,
        az=az,
        pose_t=t_pose,
        ct_m=ct_m,
        yaw_err_rad=yaw_err,
        v_body=v_body,
        ctrl_t=t_ctrl,
        tau_l=tau_l,
        tau_r=tau_r,
        w_l=w_l,
        w_r=w_r,
        progress_m=11.0,
    )
    assert wf["vdv_z_iso"] == pytest.approx(vdv_analytic, rel=0.06)
    assert wf["vdv_total_iso"] == pytest.approx(wf["vdv_z_iso"], rel=1e-6)
    assert wf["mtvv_z_iso"] > 0.0
    assert wf["cf_z_iso"] == pytest.approx(math.sqrt(2.0), rel=0.15)
    assert wf["ct_p95_cm"] == pytest.approx(12.0, abs=1e-6)
    assert wf["ct_cvar95_cm"] == pytest.approx(12.0, abs=1e-6)
    assert wf["corridor_margin_cm"] == pytest.approx(8.0, abs=1e-6)
    assert wf["wheel_slip_mean"] == pytest.approx(0.0, abs=1e-9)
    assert wf["shock_event_count"] == pytest.approx(0.0)
    assert wf["t_rec_mean_s"] == pytest.approx(0.0)

    expected_energy = float(np.sum((0.5 * 12.0 + 0.5 * 12.0) * 0.02) * len(t_ctrl))
    assert wf["mech_energy_j"] == pytest.approx(expected_energy, rel=0.01)
    assert wf["cot"] == pytest.approx(wf["mech_energy_j"] / (NOMINAL_MASS_KG * 9.81 * 11.0), rel=1e-9)

    az_shock = az.copy()
    az_shock[25] = 8.0
    ct_shock = ct_m.copy()
    ct_shock[5:12] = 0.08
    ct_shock[12:20] = 0.0
    wf_shock = compute_gen3_waveform_metrics(
        imu_t=t_imu,
        ax=ax,
        ay=ay,
        az=az_shock,
        pose_t=t_pose,
        ct_m=ct_shock,
        yaw_err_rad=yaw_err,
        v_body=v_body,
        ctrl_t=t_ctrl,
        tau_l=tau_l,
        tau_r=tau_r,
        w_l=w_l,
        w_r=w_r,
        progress_m=11.0,
    )
    assert wf_shock["shock_event_count"] == pytest.approx(1.0)
    assert wf_shock["t_rec_mean_s"] == pytest.approx(0.7, abs=0.15)


def test_barn_feasibility_hv4d_and_stats() -> None:
    with pytest.raises(ValueError):
        FeasibilitySpec(v_floor_m_s=0.0)
    with pytest.raises(ValueError):
        FeasibilitySpec(hold_cap_pct=-0.1)

    assert compute_barn_score(False, 11.0, 14.0) == 0.0
    assert compute_barn_score(True, 11.25, 15.0, v_cruise=0.75) == pytest.approx(1.0)
    assert compute_barn_score(True, 11.25, 30.0, v_cruise=0.75) == pytest.approx(0.5)
    assert compute_barn_score(True, 11.25, 100.0, v_cruise=0.75) == pytest.approx(0.25)

    ok, viol, reasons = evaluate_feasibility(True, 12.0, 0.70, 10.0, 0.0, progress_m=11.0)
    assert ok is True
    assert viol == 0.0
    assert reasons == ()

    slow_ok, slow_viol, slow_reasons = evaluate_feasibility(True, 12.0, 0.45, 10.0, 0.0, progress_m=11.0)
    assert slow_ok is False
    assert slow_viol > 0.0
    assert "speed" in slow_reasons

    short_ok, _, short_reasons = evaluate_feasibility(True, 10.0, 0.70, 5.0, 0.0, progress_m=9.5)
    assert short_ok is False
    assert "min_progress" in short_reasons

    assert compute_hv4d_point(5.0, 20.0, 15.0, 0.2, mission_pass=False) == 0.0
    assert compute_hv4d_point(5.0, float("nan"), 15.0, 0.2, mission_pass=True) == 0.0
    hv = compute_hv4d_point(0.0, 0.0, 0.0, 0.0, nadir=HV_NADIR_REF, mission_pass=True)
    assert hv == pytest.approx(1.0)

    pct, lo, hi = wilson_ci(5, 6)
    assert pct == pytest.approx(500.0 / 6.0)
    assert 0.0 <= lo < pct < hi <= 100.0

    assert iqm([1.0, 2.0, 3.0, 100.0]) == pytest.approx(2.5)
    pt_iqm, b_lo, b_hi = stratified_bootstrap_iqm_ci({"a": [0.7, 0.8, 0.9, 1.0], "b": [0.6, 0.7, 0.8, 0.9]}, n_boot=200)
    assert b_lo <= pt_iqm <= b_hi

    p_imp, p_lo, p_hi = prob_improvement_ci([0.8, 0.9, 0.95], [0.4, 0.5, 0.6], higher_is_better=True, n_boot=200)
    assert p_imp == pytest.approx(1.0)
    assert p_lo <= p_imp <= p_hi

    wh = paired_wilcoxon_holm(
        {
            "improved": ([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [2.0, 3.0, 4.0, 5.0, 6.0, 7.0]),
            "identical": ([1.0, 1.0, 1.0, 1.0, 1.0, 1.0], [1.0, 1.0, 1.0, 1.0, 1.0, 1.0]),
            "too_small": ([1.0, 2.0], [2.0, 3.0]),
        }
    )
    assert wh["improved"]["p_raw"] is not None
    assert wh["improved"]["p_holm"] is not None
    assert wh["identical"]["p_raw"] is None
    assert wh["identical"]["p_holm"] is None
    assert wh["too_small"]["p_raw"] is None
    assert wh["too_small"]["p_holm"] is None


def test_gazebo_compute_episode_metrics_with_and_without_waveforms() -> None:
    m_min = compute_episode_metrics(
        truth_ct_m=[0.04, -0.05, 0.03],
        est_ct_m=[0.04, -0.04, 0.03],
        heading_err_rad=[0.01, -0.01, 0.0],
        imu_metrics={"az_rms": 2.0, "az_peak": 8.0},
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=15.0,
        ep_reward=20.0,
    )
    assert m_min["corridor_margin_cm"] == pytest.approx(CORRIDOR_LIMIT_CM - 5.0)
    assert m_min["cf_z_raw"] == pytest.approx(4.0)
    assert m_min["feasible"] is True
    assert m_min["barn_score"] == pytest.approx((11.0 / 0.75) / 15.0)
    assert math.isnan(m_min["vdv_z_iso"])
    assert math.isnan(m_min["cot"])
    assert math.isnan(m_min["t_rec_mean_s"])
    assert math.isnan(m_min["hv4d"])

    imu_samples = [
        ImuSampleRecord(
            stamp_s=i * 0.02,
            lin_acc=(0.1, 0.2, 1.5 * math.sin(2.0 * math.pi * 5.0 * i * 0.02)),
            filtered_acc=(0.0, 0.0, 0.0),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
        )
        for i in range(250)
    ]
    drive_samples = [
        DriveDiagnosticsSample(
            sim_time_s=i * 0.02,
            left_actual_rad_s=12.0,
            right_actual_rad_s=12.0,
            left_pi_nm=0.4,
            right_pi_nm=0.4,
            left_applied_nm=0.4,
            right_applied_nm=0.4,
            left_limited=False,
            right_limited=False,
        )
        for i in range(250)
    ]
    step_stamps = [i * 0.1 for i in range(50)]
    m_full = compute_episode_metrics(
        truth_ct_m=[0.03] * 50,
        est_ct_m=[0.02] * 50,
        heading_err_rad=[0.01] * 50,
        imu_metrics={"az_rms": 1.1, "az_peak": 2.2},
        outcome="SUCCEEDED",
        progress_m=11.0,
        duration_s=15.0,
        ep_reward=25.0,
        actual_speeds_m_s=[0.75] * 50,
        drive_metrics={"sat_pct": 2.0},
        imu_samples=imu_samples,
        drive_samples=drive_samples,
        step_stamps_s=step_stamps,
    )
    assert math.isfinite(m_full["vdv_z_iso"]) and m_full["vdv_z_iso"] > 0.0
    assert math.isfinite(m_full["cot"]) and m_full["cot"] > 0.0
    assert math.isfinite(m_full["hv4d"]) and m_full["hv4d"] > 0.0
    assert m_full["feasible"] is True
    assert m_full["ct_cvar95_cm"] == pytest.approx(3.0)


def test_best_convergence_tracker_gen3_constrained_and_config(tmp_path: Path) -> None:
    parsed_cfg = _parse_training({"selection_mode": "gen3_constrained", "feasibility_v_floor_m_s": 0.52})
    assert parsed_cfg.selection_mode == "gen3_constrained"
    assert parsed_cfg.feasibility_v_floor_m_s == pytest.approx(0.52)

    with pytest.raises(ValueError, match="selection_mode"):
        TrainingConfig(selection_mode="bad_mode")

    best_dir = tmp_path / "gen3_conv"
    worlds = (
        "rand_cables_medium_s8001",
        "rand_cables_hard_s9006",
        "rand_ramp_medium_s8002",
    )
    tracker = BestConvergenceTracker(
        best_dir,
        worlds=worlds,
        window_per_world=1,
        keep_top_k=2,
        selection_mode="gen3_constrained",
        feasibility_v_floor_m_s=0.52,
    )

    def make_saver(tag: str):
        def _save(dst: Path) -> dict[str, Any]:
            (dst / "model.pt").write_text(tag, encoding="utf-8")
            return {"tag": tag, "nan_val": float("nan")}

        return _save

    # Initial feasible checkpoint with modest reward (5.0) and hv4d=0.40
    tracker.record_episode(
        100,
        "rand_cables_medium_s8001",
        "SUCCEEDED",
        True,
        5.0,
        150,
        2.5,
        6.0,
        0.3,
        1.0,
        checkpoint_saver=make_saver("s100"),
        feasible=True,
        hv4d=0.40,
    )
    tracker.record_episode(
        200,
        "rand_cables_hard_s9006",
        "SUCCEEDED",
        True,
        5.0,
        150,
        2.5,
        6.0,
        0.3,
        1.0,
        checkpoint_saver=make_saver("s200"),
        feasible=True,
        hv4d=0.40,
    )
    r3 = tracker.record_episode(
        300,
        "rand_ramp_medium_s8002",
        "SUCCEEDED",
        True,
        5.0,
        150,
        2.5,
        6.0,
        0.3,
        1.0,
        checkpoint_saver=make_saver("s300"),
        feasible=True,
        hv4d=0.40,
    )
    assert r3.is_new_best is True
    assert tracker.best_step == 300
    assert tracker.best_score == pytest.approx((1.0, 1.0, 0.40))

    # Huge RL reward (999.0) on a slow/infeasible pass must NOT beat feasible checkpoint!
    r4 = tracker.record_episode(
        400,
        "rand_cables_medium_s8001",
        "SUCCEEDED",
        True,
        999.0,
        300,
        1.5,
        3.0,
        0.1,
        0.2,
        checkpoint_saver=make_saver("s400"),
        feasible=False,
        hv4d=0.95,
    )
    assert r4.is_new_best is False
    assert tracker.best_step == 300

    # Feasible pass with LOWER reward (1.0) and HIGHER hv4d (0.55) MUST win!
    r5 = tracker.record_episode(
        500,
        "rand_cables_medium_s8001",
        "SUCCEEDED",
        True,
        1.0,
        140,
        2.0,
        5.0,
        0.2,
        0.8,
        checkpoint_saver=make_saver("s500"),
        feasible=True,
        hv4d=0.55,
    )
    assert r5.is_new_best is True
    assert tracker.best_step == 500

    # Another feasible improvement -> prunes step_300? Wait: keep_top_k=2 keeps step_500 and step_600.
    r6 = tracker.record_episode(
        600,
        "rand_ramp_medium_s8002",
        "SUCCEEDED",
        True,
        0.5,
        130,
        1.8,
        4.5,
        0.2,
        0.7,
        checkpoint_saver=make_saver("s600"),
        feasible=True,
        hv4d=0.70,
    )
    assert r6.is_new_best is True
    assert tracker.best_step == 600
    kept = sorted(p.name for p in (best_dir / "best_checkpoints").iterdir() if p.is_dir())
    assert kept == ["step_500", "step_600"]

    resumed = BestConvergenceTracker(
        best_dir,
        worlds=worlds,
        window_per_world=1,
        keep_top_k=2,
        selection_mode="gen3_constrained",
        feasibility_v_floor_m_s=0.52,
    )
    assert resumed.best_step == 600
    assert resumed.best_score == pytest.approx(tracker.best_score)
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "s600"


def test_heldout_worlds_12_and_eval_b0_iso_gen3_summary(tmp_path: Path) -> None:
    assert len(HELD_OUT_RANDOMIZED_WORLDS_12) == 12
    assert HELD_OUT_RANDOMIZED_WORLDS_12[:6] == HELD_OUT_RANDOMIZED_WORLDS
    assert set(HELD_OUT_RANDOMIZED_WORLDS_12).isdisjoint(set(TUNE_RANDOMIZED_WORLDS))

    families: set[str] = set()
    for w_key in HELD_OUT_RANDOMIZED_WORLDS_12:
        parsed = parse_randomized_world_key(w_key)
        assert parsed is not None
        families.add(parsed[0])
    assert families == {"cables", "ramp", "pothole", "mixed"}

    # Verify lazy package exports
    assert nino_ai.HELD_OUT_RANDOMIZED_WORLDS_12 == HELD_OUT_RANDOMIZED_WORLDS_12
    assert nino_ai.Gen3EpisodeMetrics is Gen3EpisodeMetrics
    assert nino_ai.compute_barn_score is compute_barn_score
    assert nino_ai.iso2631_filters is iso2631_filters

    cfg = load_experiment_config(Path(__file__).resolve().parent.parent / "config" / "gazebo_shared_075ms.yaml")

    class _Gen3StubEnv:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, int, float]] = []

        def evaluate_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            seed: int,
            session_dir: Path | None = None,
            max_attempts: int = 3,
        ) -> dict[str, Any]:
            alpha_probe = float(runtime._alpha_schedule(0, None)) if runtime._alpha_schedule is not None else 1.0
            if runtime.mode.value == "B0" and alpha_probe < 0.99:
                arm_tag = "B0_iso"
            else:
                arm_tag = runtime.mode.value
            self.calls.append((arm_tag, world_key, seed, alpha_probe))

            if arm_tag == "B0":
                sp_scale = 1.0
                v_avg = 0.74
                az = 3.2
                vdv = 24.0
                ct_p95 = 7.0
                cot = 0.32
                m_pass = world_key != "rand_cables_hard_s9008"
            elif arm_tag == "B0_iso":
                sp_scale = alpha_probe
                v_avg = 0.74 * alpha_probe
                az = 2.6
                vdv = 20.0
                ct_p95 = 6.0
                cot = 0.28
                m_pass = True
            else:
                sp_scale = 0.82
                v_avg = 0.64
                az = 1.8
                vdv = 14.0
                ct_p95 = 3.2
                cot = 0.22
                m_pass = True

            dur = 11.0 / v_avg
            hv = compute_hv4d_point(ct_p95, vdv, dur, cot, mission_pass=m_pass)
            return {
                "outcome": "SUCCEEDED" if m_pass else "FAILED",
                "mission_pass": m_pass,
                "infeasibility_stop": False,
                "progress_m": 11.0 if m_pass else 5.0,
                "duration_s": dur,
                "ep_reward": 20.0 if m_pass else -5.0,
                "steps": 150,
                "avg_speed_m_s": v_avg,
                "speed_scale_mean": sp_scale,
                "requested_alpha_mean": sp_scale,
                "governor_intervened_pct": 0.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": 1.9,
                "truth_ct_p95_cm": ct_p95,
                "truth_ct_max_cm": ct_p95 + 2.0,
                "est_ct_rmse_cm": 1.8,
                "heading_rmse_deg": 1.5,
                "ay_rms": 0.5,
                "ay_peak": 1.5,
                "az_rms": az,
                "az_peak": az * 4.0,
                "jerk_rms": 30.0,
                "roll_rate_rms": 0.1,
                "pitch_rate_rms": 0.2,
                "sat_pct": 4.0,
                "vdv_z_iso": vdv,
                "vdv_total_iso": vdv * 1.1,
                "mtvv_z_iso": 2.5,
                "cf_z_iso": 4.5,
                "ct_cvar95_cm": ct_p95 + 0.5,
                "corridor_margin_cm": CORRIDOR_LIMIT_CM - (ct_p95 + 2.0),
                "t_rec_mean_s": 0.4,
                "barn_score": compute_barn_score(m_pass, 11.0 if m_pass else 5.0, dur),
                "feasible": m_pass,
                "constraint_viol": 0.0 if m_pass else 1.0,
                "hv4d": hv,
            }

        def close(self) -> None:
            return None

    stub = _Gen3StubEnv()
    out_dir = tmp_path / "eval_gen3"
    # Test B0, B0_iso (before B1!), and B1 with heldout_suite="12" and iso_alpha=0.82
    scorecard = run_randomized_quality_eval(
        cfg,
        out_dir,
        arms=("B0", "B0_iso", "B1"),
        id_seeds=1,
        ood_seeds=1,
        heldout_suite="12",
        iso_alpha=0.82,
        env=stub,  # type: ignore[arg-type]
    )
    expected_per_arm = len(ID_WORLD_SPECS) * 1 + 12 + len(OOD_SCENARIO_SPECS) * 1
    assert len(stub.calls) == 3 * expected_per_arm
    assert len(scorecard["held_out_randomized_worlds"]) == 12
    assert "gen3_summary" in scorecard
    g3 = scorecard["gen3_summary"]
    assert set(g3["arms"].keys()) == {"B0", "B0_iso", "B1"}
    assert "B0" in g3["paired_comparisons"]
    assert "B0_iso" in g3["paired_comparisons"]
    assert g3["tier_gates"]["B1"]["tier1_passed"] is True
    assert g3["tier_gates"]["B1"]["tier2_passed"] is True
    assert g3["tier_gates"]["B1"]["tier3_passed"] is True

    report = (out_dir / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    assert "Gen 3 Metrics & Tier 1-3 Summary" in report
    assert "rand_pothole_hard_s9012" in report

    # Verify default iso_alpha falls back to 0.835 when B4 is absent,
    # and matches realized B4 speed_scale_mean when B4 is present (even if B0_iso is listed first).
    stub2 = _Gen3StubEnv()
    run_randomized_quality_eval(
        cfg,
        tmp_path / "eval_iso_default",
        arms=("B0_iso",),
        id_seeds=1,
        include_heldout=False,
        include_ood=False,
        env=stub2,  # type: ignore[arg-type]
    )
    assert all(alpha == pytest.approx(0.835) for _, _, _, alpha in stub2.calls)

    from nino_ai.gazebo_trainer import save_world_model_bundle
    from nino_ai.learning import RecurrentSAC
    from nino_ai.world_model import NinoWorldEnsemble, NominalClosedLoopDynamics
    from nino_ai.history import GRUTemporalEncoder
    from nino_ai.contracts import FEATURE_DIM

    wm_dir = tmp_path / "wm_b4"
    wm_dir.mkdir(parents=True, exist_ok=True)
    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    dynamics = NominalClosedLoopDynamics()
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dynamics,
    )
    wm_bundle = wm_dir / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_bundle,
        encoder=enc,
        world_model=wm,
        dynamics=dynamics,
        envelope=cfg.envelope,
        contract_sha256=cfg.contract["sha256"],
        metrics={},
    )
    sac = RecurrentSAC(cfg.sac, contract_sha256=cfg.contract["sha256"])
    rl_ckpt = wm_dir / "model.pt"
    sac.save_checkpoint(rl_ckpt, cfg.contract)

    stub3 = _Gen3StubEnv()
    run_randomized_quality_eval(
        cfg,
        tmp_path / "eval_iso_matches_b4",
        arms=("B0_iso", "B4"),
        id_seeds=1,
        include_heldout=False,
        include_ood=False,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        env=stub3,  # type: ignore[arg-type]
    )
    iso_alphas = [alpha for tag, _, _, alpha in stub3.calls if tag == "B0_iso"]
    assert iso_alphas and all(a == pytest.approx(0.82) for a in iso_alphas)
