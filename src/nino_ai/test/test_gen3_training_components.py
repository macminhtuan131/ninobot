from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch

import nino_ai
from nino_ai.config_loader import TrainingConfig, load_experiment_config, validate_experiment_config
from nino_ai.contracts import (
    FEATURE_DIM,
    PRED_STATE_DIM,
    PRIVILEGED_OBS_DIM,
    ActionSpec,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.convergence import BestConvergenceTracker
from nino_ai.eval_randomized_quality import (
    HELD_OUT_RANDOMIZED_WORLDS,
    evaluate_quality_gates,
    run_randomized_quality_eval,
)
from nino_ai.gazebo_env import (
    GRAVITY_M_S2,
    DriveDiagnosticsTracker,
    GazeboStepInfo,
    NinoAIGazeboEnv,
)
from nino_ai.metrics_gen3 import FeasibilitySpec
from nino_ai.ood_worlds import ID_WORLD_SPECS, OOD_SCENARIO_SPECS
from nino_ai.gazebo_trainer import (
    RANDOMIZED_COLLECT_SCHEDULES,
    AdaptiveCurriculumState,
    TrajectoryArchiveEpisode,
    _make_yaw_residual_schedule,
    _should_excite_yaw_residual,
    build_randomized_collect_plan,
    load_trajectory_archive,
    load_world_model_bundle,
    save_trajectory_archive,
    save_world_model_bundle,
    stage_collect,
    stage_train_rl,
    stage_world_model,
)
from nino_ai.world_model import NinoWorldEnsemble, NominalClosedLoopDynamics
from nino_ai.history import CausalHistoryBuffer, GRUTemporalEncoder
from nino_ai.learning import (
    PIDLagrangianConfig,
    PIDLagrangianController,
    PIDLagrangianState,
    RecurrentSAC,
    RecurrentSACConfig,
    SequenceReplayBuffer,
)
from nino_ai.randomized_worlds import (
    MIN_ADR_FRICTION_MU,
    PLRLevelBuffer,
    TIER_FRICTION_RANGES,
    sample_randomized_layout,
    validate_layout,
)
from nino_ai.runtime import ControllerMode, NinoAIRuntime

NINO_AI_ROOT = Path(__file__).resolve().parent.parent


def _make_transition(
    ep_id: str,
    step_idx: int,
    *,
    obs_dim: int = 56,
    action_dim: int = 2,
    reward: float = 1.0,
    costs: tuple[float, float, float] = (0.0, 0.0, 0.0),
    terminated: bool = False,
    truncated: bool = False,
) -> ReplayTransition:
    obs = np.full(obs_dim, 0.1 * (step_idx + 1), dtype=np.float32)
    next_obs = obs + 0.05
    act = np.zeros(action_dim, dtype=np.float32)
    return ReplayTransition(
        episode_id=ep_id,
        step_index=step_idx,
        stamp_s=0.05 * step_idx,
        features=np.zeros(FEATURE_DIM, dtype=np.float32),
        pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
        accepted_cmd=(0.6, 0.0),
        next_pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
        stalled=False,
        reward=reward,
        done=terminated or truncated,
        obs=obs,
        next_obs=next_obs,
        requested_action=act,
        accepted_action=act,
        terminated=terminated,
        truncated=truncated,
        privileged_obs=np.zeros(PRIVILEGED_OBS_DIM, dtype=np.float32),
        next_privileged_obs=np.zeros(PRIVILEGED_OBS_DIM, dtype=np.float32),
        costs=costs,
    )


def _make_snapshot(stamp_s: float = 1.0) -> SensorSnapshot:
    return SensorSnapshot(
        stamp_s=stamp_s,
        receipt_s=stamp_s + 0.002,
        accel_xyz=(0.0, 0.0, 9.80665),
        gyro_xyz=(0.0, 0.0, 0.0),
        roll_rad=0.0,
        pitch_rad=0.0,
        wheel_l_rad_s=12.0,
        wheel_r_rad_s=12.0,
        nominal_v_m_s=0.75,
        nominal_yaw_rad_s=0.0,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=0.75,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=0.01,
        wheel_age_s=0.01,
        command_age_s=0.02,
        motor_load_proxy=0.1,
    )


def test_pid_lagrangian_config_validation_and_controller_dynamics(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        PIDLagrangianConfig(enabled="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PIDLagrangianConfig(d_ct=-0.1)
    with pytest.raises(ValueError):
        PIDLagrangianConfig(lambda_max=0.0)
    with pytest.raises(ValueError):
        PIDLagrangianConfig(integral_max=-1.0)

    disabled_ctrl = PIDLagrangianController(PIDLagrangianConfig(enabled=False))
    out_off = disabled_ctrl.update_episode((2.0, 3.0, 1.0))
    assert out_off["enabled"] is False
    assert disabled_ctrl.lambdas == (0.0, 0.0, 0.0)

    cfg = PIDLagrangianConfig(
        enabled=True,
        d_ct=0.25,
        d_shock=0.40,
        d_sat=0.20,
        kp=0.50,
        ki=0.20,
        kd=0.10,
        lambda_max=2.0,
        integral_max=5.0,
    )
    ctrl = PIDLagrangianController(cfg)

    prev_lam = ctrl.lambdas[0]
    for _ in range(3):
        ctrl.update_episode((0.75, 0.40, 0.20))
        assert ctrl.lambdas[0] > prev_lam
        assert ctrl.lambdas[1] == pytest.approx(0.0)
        assert ctrl.lambdas[2] == pytest.approx(0.0)
        prev_lam = ctrl.lambdas[0]

    for _ in range(15):
        ctrl.update_episode((3.0, 0.40, 0.20))
    sat_integral = ctrl.state.integrals[0]
    assert ctrl.lambdas[0] == pytest.approx(cfg.lambda_max)
    ctrl.update_episode((3.0, 0.40, 0.20))
    assert ctrl.lambdas[0] == pytest.approx(cfg.lambda_max)
    assert ctrl.state.integrals[0] == pytest.approx(sat_integral)

    for _ in range(40):
        ctrl.update_episode((0.0, 0.0, 0.0))
    assert ctrl.lambdas == (0.0, 0.0, 0.0)
    assert all(i >= 0.0 for i in ctrl.state.integrals)

    saved = ctrl.save(tmp_path / "lagrangian_state.json")
    ctrl.update_episode((1.0, 1.0, 0.5))
    saved = ctrl.save(tmp_path / "lagrangian_state.json")
    restored = PIDLagrangianController.load(saved, cfg)
    assert restored.lambdas == pytest.approx(ctrl.lambdas)
    assert restored.state.integrals == pytest.approx(ctrl.state.integrals)
    assert restored.state.prev_deltas == pytest.approx(ctrl.state.prev_deltas)
    assert restored.state.episode_count == ctrl.state.episode_count


def test_replay_costs_and_sac_lagrangian_penalty_without_mutation(tmp_path: Path) -> None:
    default_tr = _make_transition("ep0", 0)
    assert default_tr.costs == (0.0, 0.0, 0.0)

    with pytest.raises(ValueError):
        _make_transition("ep_bad", 0, costs=(0.1, float("nan"), 0.0))
    with pytest.raises(ValueError):
        ReplayTransition(
            episode_id="ep_bad_len",
            step_index=0,
            stamp_s=0.0,
            features=np.zeros(FEATURE_DIM, dtype=np.float32),
            pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
            accepted_cmd=(0.5, 0.0),
            next_pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
            stalled=False,
            costs=(0.1, 0.2),  # type: ignore[arg-type]
        )

    obs_dim = 56
    buf = SequenceReplayBuffer(obs_dim=obs_dim, action_dim=2, privileged_obs_dim=PRIVILEGED_OBS_DIM, seed=7)
    ep_a = [_make_transition("ep_a", t, obs_dim=obs_dim, reward=2.0, costs=(1.5, 0.5, 0.25), terminated=(t == 9)) for t in range(10)]
    ep_b = [_make_transition("ep_b", t, obs_dim=obs_dim, reward=2.0, costs=(1.5, 0.5, 0.25), terminated=(t == 9)) for t in range(10)]
    buf.add_episode(ep_a)
    buf.add_episode(ep_b)

    batch = buf.sample(4, seq_len=6, burn_in=2)
    assert batch.cost_seq is not None
    assert tuple(batch.cost_seq.shape) == (4, 8, 3)

    pred_batch = buf.sample_by_predicate(4, lambda trs: trs[0].episode_id == "ep_a", seq_len=6, burn_in=2)
    assert pred_batch.cost_seq is not None
    assert tuple(pred_batch.cost_seq.shape) == (4, 8, 3)

    sac_cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=2,
        hidden_dim=16,
        mlp_dim=16,
        seq_len=6,
        burn_in=2,
        batch_size=4,
        privileged_obs_dim=PRIVILEGED_OBS_DIM,
    )
    env_cfg = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    sha = contract_identity(env_cfg)["sha256"]
    sac_base = RecurrentSAC(sac_cfg, contract_sha256=sha, envelope=env_cfg, seed=11)
    sac_pen = copy.deepcopy(sac_base)

    raw_reward_before = batch.reward_seq.clone()
    torch.manual_seed(123)
    diag_base = sac_base.update(batch)
    torch.manual_seed(123)
    diag_pen = sac_pen.update(batch, lagrangian_lambdas=(1.0, 2.0, 1.0))

    assert "lagrangian_penalty_mean" not in diag_base
    assert diag_pen["lagrangian_penalty_mean"] == pytest.approx(1.5 * 1.0 + 0.5 * 2.0 + 0.25 * 1.0)
    assert diag_pen["critic_loss"] != pytest.approx(diag_base["critic_loss"])
    assert torch.equal(batch.reward_seq, raw_reward_before)
    assert all(tr.reward == 2.0 for ep in buf.episodes for tr in ep)

    npz_path = save_trajectory_archive(
        [
            TrajectoryArchiveEpisode(
                episode_id="ep_a",
                world_key="rand_mixed_hard_s1",
                split="train",
                schedule_kind="rmbrl_rg",
                transitions=tuple(ep_a),
                metrics={"mission_pass": True},
            )
        ],
        tmp_path / "archive.npz",
    )
    loaded = load_trajectory_archive(npz_path)
    assert loaded[0].transitions[0].costs == pytest.approx((1.5, 0.5, 0.25))


def test_mastery_gated_adr_friction_expansion_and_plr_replay(tmp_path: Path) -> None:
    assert nino_ai.MIN_ADR_FRICTION_MU == MIN_ADR_FRICTION_MU == pytest.approx(0.45)
    assert TIER_FRICTION_RANGES["hard"] == (0.78, 1.05)

    state = AdaptiveCurriculumState(seed=42, mastery_gating=True, plr_replay_prob=0.0)
    assert state.tier == "easy"
    assert state.hard_friction_min_mu == pytest.approx(0.78)

    for _ in range(8):
        wk = state.next_world_key()
        res = state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.40, sat_pct=5.0)
        assert res["eff_pass"] is False
        assert state.tier == "easy"

    for _ in range(8):
        wk = state.next_world_key()
        res = state.record_outcome(wk, True, ct_max_cm=17.5, avg_speed_m_s=0.65, sat_pct=5.0)
        assert res["eff_pass"] is False
        assert state.tier == "easy"

    for _ in range(8):
        wk = state.next_world_key()
        res = state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=30.0)
        assert res["eff_pass"] is False
        assert state.tier == "easy"

    for _ in range(12):
        wk = state.next_world_key()
        state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=10.0)
    assert state.tier == "medium"

    for _ in range(8):
        wk = state.next_world_key()
        state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=10.0)
    assert state.tier == "hard"
    assert state.hard_friction_min_mu == pytest.approx(0.78)

    expected_mus = (0.65, 0.55, 0.45)
    for target_mu in expected_mus:
        for _ in range(8):
            wk = state.next_world_key()
            res = state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=10.0)
        assert state.tier == "hard"
        assert res["action"] == "expand_friction"
        assert state.hard_friction_min_mu == pytest.approx(target_mu)

    for _ in range(8):
        wk = state.next_world_key()
        res = state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=10.0)
    assert state.hard_friction_min_mu == pytest.approx(0.45)
    assert res["action"] == "hold"

    actions_after_045_fail = []
    for _ in range(8):
        wk = state.next_world_key()
        res = state.record_outcome(wk, False, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=10.0)
        actions_after_045_fail.append(res["action"])
    assert state.tier == "hard"
    assert "tighten_friction" in actions_after_045_fail
    assert state.hard_friction_min_mu == pytest.approx(0.55)

    low_mu_layouts = [
        sample_randomized_layout("mixed", "hard", seed=s, friction_mu_min=0.45)
        for s in range(100, 140)
    ]
    assert any(layout.friction_mu < 0.78 for layout in low_mu_layouts)
    assert all(0.45 <= layout.friction_mu <= 1.05 for layout in low_mu_layouts)
    low_layout = next(layout for layout in low_mu_layouts if layout.friction_mu < 0.78)
    validate_layout(low_layout, friction_mu_min=0.45)
    with pytest.raises(ValueError):
        validate_layout(low_layout)

    plr = PLRLevelBuffer(alpha=1.0, staleness_coef=0.1, eps=1e-3)
    plr.record("rand_mixed_hard_s1", ep_idx=1, regret=0.0)
    plr.record("rand_cables_hard_s2", ep_idx=2, regret=4.0)
    plr.record("rand_ramp_hard_s3", ep_idx=3, regret=10.0, unsolvable=True)

    rng = np.random.default_rng(77)
    draws = [plr.sample_world_key(rng) for _ in range(200)]
    assert "rand_ramp_hard_s3" not in draws
    assert draws.count("rand_cables_hard_s2") > draws.count("rand_mixed_hard_s1")

    plr_state = AdaptiveCurriculumState(seed=9, mastery_gating=True, plr_replay_prob=0.50)
    wk0 = plr_state.next_world_key()
    plr_state.record_outcome(wk0, False, regret_score=3.0)
    saved_curr = plr_state.save(tmp_path / "curriculum_state.json")
    restored_curr = AdaptiveCurriculumState.load(saved_curr)
    assert restored_curr == plr_state

    sources = set()
    for _ in range(30):
        restored_curr.next_world_key()
        sources.add(restored_curr.last_choice_source)
    assert sources == {"adr_fresh", "plr"}


def test_gen3_config_loading_yaw_schedule_and_stage_train_rl_integration(tmp_path: Path) -> None:
    cfg_gen3 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_dec_ladrc_20hz.yaml")
    assert cfg_gen3.lagrangian.enabled is True
    assert cfg_gen3.lagrangian.d_ct == pytest.approx(0.25)
    assert cfg_gen3.lagrangian.d_shock == pytest.approx(0.40)
    assert cfg_gen3.lagrangian.d_sat == pytest.approx(0.20)
    assert cfg_gen3.sac.action_dim == 2
    assert cfg_gen3.envelope.max_yaw_residual_rad_s == pytest.approx(0.35)
    assert cfg_gen3.gazebo.inner_loop == "dec_ladrc"
    assert cfg_gen3.training.selection_mode == "gen3_constrained"
    assert cfg_gen3.training.adr_mastery_gating is True
    assert cfg_gen3.training.plr_replay_prob == pytest.approx(0.50)

    cfg_gen2 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen2_randomized_20hz.yaml")
    assert cfg_gen2.lagrangian.enabled is False
    assert cfg_gen2.training.adr_mastery_gating is False
    assert cfg_gen2.training.plr_replay_prob == pytest.approx(0.0)

    with pytest.raises(ValueError):
        TrainingConfig(plr_replay_prob=1.5)
    with pytest.raises(ValueError):
        TrainingConfig(adr_mastery_gating="true")  # type: ignore[arg-type]

    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg_gen3.training.encoder_hidden_dim,
        latent_dim=cfg_gen3.training.encoder_latent_dim,
    )
    rt = NinoAIRuntime(
        envelope=cfg_gen3.envelope,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(cfg_gen3.envelope, medium_len=cfg_gen3.training.history_len),
        temporal_encoder=enc,
        yaw_residual_schedule=lambda step, _snap: 0.25 * np.sin(0.5 * step),
        action_dim=2,
    )
    yaw_vals = []
    for k in range(cfg_gen3.training.history_len + 4):
        tr = rt.step(_make_snapshot(stamp_s=1.0 + k * 0.05), deterministic=True)
        if tr.history_ready:
            yaw_vals.append(tr.requested_yaw_residual_rad_s)
    assert any(abs(v) > 1e-4 for v in yaw_vals)
    assert all(abs(v) <= cfg_gen3.envelope.max_yaw_residual_rad_s + 1e-6 for v in yaw_vals)

    raw_ep = TrajectoryArchiveEpisode(
        episode_id="collect_0",
        world_key="rand_mixed_easy_s100",
        split="train",
        schedule_kind="alpha_085",
        transitions=tuple(
            _make_transition("collect_0", t, obs_dim=cfg_gen3.sac.obs_dim, terminated=(t == 19))
            for t in range(20)
        ),
        metrics={"mission_pass": True},
    )
    val_ep = TrajectoryArchiveEpisode(
        episode_id="collect_val_0",
        world_key="long_hall",
        split="val",
        schedule_kind="B0",
        transitions=tuple(
            _make_transition("collect_val_0", t, obs_dim=cfg_gen3.sac.obs_dim, terminated=(t == 19))
            for t in range(20)
        ),
        metrics={"mission_pass": True},
    )
    arc_path = save_trajectory_archive([raw_ep, val_ep], tmp_path / "collect" / "collected_trajectories.npz")
    dyn = NominalClosedLoopDynamics(dt_s=cfg_gen3.envelope.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg_gen3.training.encoder_latent_dim,
        ensemble_size=cfg_gen3.training.wm_ensemble_size,
        hidden_dim=cfg_gen3.training.wm_hidden_dim,
        dynamics=dyn,
    )
    wm_bundle = tmp_path / "world_model" / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_bundle,
        encoder=enc,
        world_model=wm,
        dynamics=dyn,
        envelope=cfg_gen3.envelope,
        contract_sha256=cfg_gen3.contract["sha256"],
        metrics={"counterfactual_ranking_accuracy": 0.80},
    )

    class _Gen3StubEnv:
        def __init__(self) -> None:
            self.seen_mu_mins: list[float | None] = []
            self.seen_yaw_residuals: list[float] = []

        def collect_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            episode_id: str,
            deterministic: bool = False,
            seed: int = 0,
            session_dir: Path | None = None,
            friction_mu_min: float | None = None,
        ) -> tuple[list[ReplayTransition], dict[str, Any]]:
            self.seen_mu_mins.append(friction_mu_min)
            runtime.reset()
            for k in range(cfg_gen3.training.history_len + 3):
                tr_step = runtime.step(_make_snapshot(stamp_s=1.0 + k * 0.05), deterministic=deterministic)
                if tr_step.history_ready:
                    self.seen_yaw_residuals.append(tr_step.requested_yaw_residual_rad_s)
            trs = [
                _make_transition(
                    episode_id,
                    t,
                    obs_dim=cfg_gen3.sac.obs_dim,
                    reward=1.0,
                    costs=(0.60, 0.20, 0.05),
                    terminated=(t == 19),
                )
                for t in range(20)
            ]
            metrics = {
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "ep_reward": 20.0,
                "steps": 20,
                "avg_speed_m_s": 0.65,
                "truth_ct_rmse_cm": 4.0,
                "truth_ct_max_cm": 11.0,
                "ay_rms": 0.2,
                "az_rms": 1.1,
                "sat_pct": 5.0,
                "feasible": True,
                "constraint_viol": 0.0,
                "hv4d": 0.55,
                "barn_score": 0.62,
                "vdv_z_iso": 2.1,
                "mean_cost_ct": 0.60,
                "mean_cost_shock": 0.20,
                "mean_cost_sat": 0.05,
            }
            return trs, metrics

    collect_stub = _Gen3StubEnv()
    collect_arc = stage_collect(
        cfg_gen3,
        tmp_path,
        collect_episodes=10,
        val_episodes_per_world=0,
        curriculum="static",
        env=collect_stub,  # type: ignore[arg-type]
    )
    assert collect_arc.is_file()
    assert any(abs(y) > 1e-4 for y in collect_stub.seen_yaw_residuals)

    stub_env = _Gen3StubEnv()
    rl_dir = stage_train_rl(
        cfg_gen3,
        tmp_path,
        wm_bundle_path=wm_bundle,
        archive_path=arc_path,
        total_episodes=4,
        updates_per_episode=2,
        wm_finetune_every=0,
        curriculum="adr",
        env=stub_env,  # type: ignore[arg-type]
    )

    assert (rl_dir / "lagrangian_state.json").is_file()
    assert (rl_dir / "curriculum_state.json").is_file()
    assert (rl_dir / "training_summary.json").is_file()

    restored_lag = PIDLagrangianController.load(rl_dir / "lagrangian_state.json", cfg_gen3.lagrangian)
    assert restored_lag.state.episode_count == 4
    assert restored_lag.lambdas[0] > 0.0
    assert restored_lag.lambdas[1] == pytest.approx(0.0)
    assert restored_lag.lambdas[2] == pytest.approx(0.0)

    restored_curr = AdaptiveCurriculumState.load(rl_dir / "curriculum_state.json")
    assert restored_curr.mastery_gating is True
    assert restored_curr.plr_replay_prob == pytest.approx(0.50)
    assert restored_curr.episode_counter == 4


def test_yaw_excitation_deconfounding_schedule_and_stage_collect(tmp_path: Path) -> None:
    for sched in RANDOMIZED_COLLECT_SCHEDULES:
        assert _should_excite_yaw_residual("val", sched, f"collect_val_0000_long_hall_{sched}") is False
        assert _should_excite_yaw_residual("val", sched, f"collect_tr_0006_long_hall_{sched}", train_index=6) is False

    assert _make_yaw_residual_schedule("B0", 0, max_yaw_residual_rad_s=0.35, allow_b0=False) is None
    assert _make_yaw_residual_schedule("alpha_100", 0, max_yaw_residual_rad_s=0.35, allow_b0=False) is None
    assert _make_yaw_residual_schedule("B0", 0, max_yaw_residual_rad_s=0.0, allow_b0=True) is None

    b0_sched = _make_yaw_residual_schedule("B0", 0, max_yaw_residual_rad_s=0.35, allow_b0=True)
    assert b0_sched is not None
    snap = _make_snapshot()
    vals = [b0_sched(step, snap) for step in range(50)]
    assert any(abs(v) > 1e-4 for v in vals)
    assert all(-0.35 <= v <= 0.35 for v in vals)

    plan = build_randomized_collect_plan(24, 2, seed=42)
    train_counts: dict[str, dict[bool, int]] = {
        s: {False: 0, True: 0} for s in ("B0", "alpha_075", "alpha_088", "alpha_095")
    }
    for ep_id, _wk, split, sched, _ep_seed in plan:
        excite = _should_excite_yaw_residual(split, sched, ep_id)
        if split == "val":
            assert excite is False
        elif sched == "B1":
            assert excite is False
        elif sched == "random_walk":
            assert excite is True
        elif sched in train_counts:
            train_counts[sched][excite] += 1

    for sched, counts in train_counts.items():
        assert counts[True] == 2, f"{sched} True count={counts[True]}"
        assert counts[False] == 2, f"{sched} False count={counts[False]}"

    cfg_gen3 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_dec_ladrc_20hz.yaml")

    class _CollectSplitStubEnv:
        def __init__(self) -> None:
            self.yaw_by_ep: dict[str, list[float]] = {}

        def collect_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            episode_id: str,
            deterministic: bool = False,
            seed: int = 0,
            session_dir: Path | None = None,
        ) -> tuple[list[ReplayTransition], dict[str, Any]]:
            runtime.reset()
            yaws: list[float] = []
            for k in range(cfg_gen3.training.history_len + 5):
                tr_step = runtime.step(_make_snapshot(stamp_s=1.0 + k * 0.05), deterministic=deterministic)
                if tr_step.history_ready:
                    yaws.append(tr_step.requested_yaw_residual_rad_s)
            self.yaw_by_ep[episode_id] = yaws
            trs = [
                _make_transition(episode_id, t, obs_dim=cfg_gen3.sac.obs_dim, terminated=(t == 11))
                for t in range(12)
            ]
            return trs, {"mission_pass": True, "outcome": "SUCCEEDED"}

    stub = _CollectSplitStubEnv()
    stage_collect(
        cfg_gen3,
        tmp_path,
        collect_episodes=12,
        val_episodes_per_world=2,
        seed=42,
        curriculum="randomized",
        env=stub,  # type: ignore[arg-type]
    )
    val_eps = [ep_id for ep_id in stub.yaw_by_ep if ep_id.startswith("collect_val_")]
    assert len(val_eps) > 0
    for ep_id in val_eps:
        assert all(abs(y) <= 1e-9 for y in stub.yaw_by_ep[ep_id])
    b0_cycle0 = [ep_id for ep_id in stub.yaw_by_ep if ep_id.startswith("collect_tr_0000_") and ep_id.endswith("_B0")]
    b0_cycle1 = [ep_id for ep_id in stub.yaw_by_ep if ep_id.startswith("collect_tr_0006_") and ep_id.endswith("_B0")]
    assert len(b0_cycle0) == 1 and len(b0_cycle1) == 1
    assert all(abs(y) <= 1e-9 for y in stub.yaw_by_ep[b0_cycle0[0]])
    assert any(abs(y) > 1e-4 for y in stub.yaw_by_ep[b0_cycle1[0]])


def test_stage_world_model_dt_scaled_decay_and_mc_cf_metric(tmp_path: Path) -> None:
    cfg_gen3 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_dec_ladrc_20hz.yaml")
    assert cfg_gen3.envelope.control_dt_s == pytest.approx(0.05)

    dyn_10hz = NominalClosedLoopDynamics(dt_s=0.10, disturbance_decay=float(0.65 ** (0.10 / 0.10)))
    assert dyn_10hz.disturbance_decay == pytest.approx(0.65, abs=1e-6)

    rng = np.random.default_rng(123)
    episodes: list[TrajectoryArchiveEpisode] = []
    for ep_i, (world_key, split, sched) in enumerate(
        [
            ("long_hall", "train", "B0"),
            ("ramp_7cm", "train", "alpha_075"),
            ("long_hall", "val", "B0"),
            ("long_hall", "val", "alpha_075"),
        ]
    ):
        ep_id = f"ep_{ep_i:02d}_{world_key}_{sched}"
        v_exec = 0.70 if sched == "B0" else 0.45
        trs: list[ReplayTransition] = []
        for t in range(12):
            feat = rng.normal(0.0, 0.2, size=(FEATURE_DIM,)).astype(np.float32)
            s_cur = np.array([v_exec, 0.0, 0.01, 0.02, 0.01, 0.35 if sched == "B0" else 0.15, 0.1], dtype=np.float32)
            s_nxt = np.array([v_exec, 0.0, 0.01, 0.01, 0.01, 0.40 if sched == "B0" else 0.12, 0.1], dtype=np.float32)
            obs = rng.normal(0.0, 0.2, size=(cfg_gen3.sac.obs_dim,)).astype(np.float32)
            nxt_obs = rng.normal(0.0, 0.2, size=(cfg_gen3.sac.obs_dim,)).astype(np.float32)
            trs.append(
                ReplayTransition(
                    episode_id=ep_id,
                    step_index=t,
                    stamp_s=t * cfg_gen3.envelope.control_dt_s,
                    features=feat,
                    pred_state=s_cur,
                    accepted_cmd=(v_exec, 0.0),
                    next_pred_state=s_nxt,
                    stalled=False,
                    reward=0.5,
                    done=(t == 11),
                    obs=obs,
                    next_obs=nxt_obs,
                    requested_action=np.zeros(cfg_gen3.sac.action_dim, dtype=np.float32),
                    accepted_action=np.zeros(cfg_gen3.sac.action_dim, dtype=np.float32),
                    terminated=(t == 11),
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
                metrics={"mission_pass": True},
            )
        )

    arc_path = save_trajectory_archive(episodes, tmp_path / "collect" / "collected_trajectories.npz")
    bundle_path = stage_world_model(
        cfg_gen3,
        tmp_path,
        archive_path=arc_path,
        wm_epochs=2,
        encoder_epochs=2,
        batch_size=16,
        device="cpu",
        seed=17,
    )
    _, _, dyn_loaded, _, wm_metrics = load_world_model_bundle(
        bundle_path,
        expected_contract_sha256=cfg_gen3.contract["sha256"],
        device="cpu",
    )
    assert dyn_loaded.dt_s == pytest.approx(0.05)
    assert dyn_loaded.disturbance_decay == pytest.approx(0.65 ** 0.5, abs=1e-6)
    assert wm_metrics["counterfactual_num_pairs"] >= 1.0
    assert "counterfactual_mc_ranking_accuracy" in wm_metrics
    assert 0.0 <= wm_metrics["counterfactual_mc_ranking_accuracy"] <= 1.0

    disk_metrics = json.loads((tmp_path / "world_model" / "world_model_metrics.json").read_text(encoding="utf-8"))
    assert "counterfactual_mc_ranking_accuracy" in disk_metrics
    assert disk_metrics["counterfactual_mc_ranking_accuracy"] == pytest.approx(
        wm_metrics["counterfactual_mc_ranking_accuracy"]
    )


def test_gen3_v2_config_validation_and_1dof_contract() -> None:
    cfg_v2 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v2_dec_ladrc_20hz.yaml")
    assert validate_experiment_config(cfg_v2) == cfg_v2
    assert cfg_v2.sac.action_dim == 1
    assert cfg_v2.sac.target_entropy == pytest.approx(-0.7)
    assert cfg_v2.envelope.max_yaw_residual_rad_s == pytest.approx(0.0)
    assert cfg_v2.envelope.min_alpha == pytest.approx(0.62)
    assert cfg_v2.lagrangian.d_sat == pytest.approx(0.25)
    assert cfg_v2.training.feasibility_v_floor_m_s == pytest.approx(0.55)
    assert cfg_v2.gazebo.inner_loop == "dec_ladrc"

    spec = ActionSpec.from_envelope(cfg_v2.envelope, action_dim=cfg_v2.sac.action_dim)
    assert spec.action_dim == 1
    assert spec.max_yaw_residual_rad_s == pytest.approx(0.0)


def test_collect_episode_zero_motion_startup_hang_auto_retry_and_single_attempt(tmp_path: Path) -> None:
    cfg_v2 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v2_dec_ladrc_20hz.yaml")
    dt = cfg_v2.envelope.control_dt_s

    def make_runtime() -> NinoAIRuntime:
        encoder = GRUTemporalEncoder(
            feature_dim=FEATURE_DIM,
            hidden_dim=cfg_v2.training.encoder_hidden_dim,
            latent_dim=cfg_v2.training.encoder_latent_dim,
        )
        return NinoAIRuntime(
            envelope=cfg_v2.envelope,
            mode=ControllerMode.CLASSICAL,
            history_buffer=CausalHistoryBuffer(cfg_v2.envelope, medium_len=cfg_v2.training.history_len),
            temporal_encoder=encoder,
            action_dim=cfg_v2.sac.action_dim,
        )

    def make_snap(t_s: float, wheel_rad_s: float) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=t_s,
            receipt_s=t_s + 0.002,
            accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=wheel_rad_s,
            wheel_r_rad_s=wheel_rad_s,
            nominal_v_m_s=0.75,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.75,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
        )

    def run_case(*, max_attempts: int, hang_attempts: set[int]) -> tuple[dict[str, Any], int, list[int]]:
        gz_env = NinoAIGazeboEnv.from_experiment_config(cfg_v2, assets_root=tmp_path / f"gz_{max_attempts}")
        reset_calls = 0
        steps_per_attempt: list[int] = []

        def fake_reset(**kwargs) -> SensorSnapshot:
            nonlocal reset_calls
            reset_calls += 1
            steps_per_attempt.append(0)
            gz_env._episode_start_s = 1.0
            return make_snap(1.0, 0.0)

        def fake_step_world(cmd_exec, *, requested_alpha: float = 1.0, safety_safe: bool = True):
            steps_per_attempt[-1] += 1
            idx = steps_per_attempt[-1] - 1
            if idx >= 4:
                assert cmd_exec[0] > 0.5
            t_s = 1.0 + dt * (idx + 1)
            hanging = reset_calls in hang_attempts
            if hanging:
                next_snap = make_snap(t_s, 0.0)
                info = GazeboStepInfo(
                    stamp_s=t_s,
                    progress_m=0.0,
                    truth_ct_m=0.0,
                    est_ct_m=0.0,
                    heading_err_rad=0.0,
                    actual_v_m_s=0.0,
                    actual_yaw_rad_s=0.0,
                    vertical_accel_m_s2=0.0,
                    pitch_rad=0.0,
                    pitch_rate_rad_s=0.0,
                    roll_rad=0.0,
                    roll_rate_rad_s=0.0,
                    motor_load_proxy=0.0,
                    stalled=False,
                    succeeded=False,
                    failed=False,
                    failure_reason=None,
                    infeasibility_stop=False,
                    terminated=False,
                    truncated=(idx >= 34),
                    reward_step=-0.05,
                    pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
                )
            else:
                done = idx >= 8
                next_snap = make_snap(t_s, float(cmd_exec[0]) / cfg_v2.envelope.wheel_radius_l_m)
                info = GazeboStepInfo(
                    stamp_s=t_s,
                    progress_m=11.0 if done else 2.5 * (idx + 1),
                    truth_ct_m=0.01,
                    est_ct_m=0.01,
                    heading_err_rad=0.0,
                    actual_v_m_s=float(cmd_exec[0]),
                    actual_yaw_rad_s=0.0,
                    vertical_accel_m_s2=0.2,
                    pitch_rad=0.0,
                    pitch_rate_rad_s=0.0,
                    roll_rad=0.0,
                    roll_rate_rad_s=0.0,
                    motor_load_proxy=0.1,
                    stalled=False,
                    succeeded=done,
                    failed=False,
                    failure_reason=None,
                    infeasibility_stop=False,
                    terminated=done,
                    truncated=False,
                    reward_step=1.0,
                    pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
                )
            return next_snap, info

        gz_env.close = lambda: None  # type: ignore[method-assign]
        gz_env.reset = fake_reset  # type: ignore[method-assign]
        gz_env.step_world = fake_step_world  # type: ignore[method-assign]
        _, metrics = gz_env.collect_episode(
            make_runtime(),
            world_key="long_hall",
            max_attempts=max_attempts,
        )
        return metrics, reset_calls, steps_per_attempt

    metrics_retry, resets_retry, steps_retry = run_case(max_attempts=2, hang_attempts={1})
    assert resets_retry == 2
    assert steps_retry[0] == 26
    assert metrics_retry["outcome"] == "SUCCEEDED"
    assert metrics_retry["mission_pass"] is True

    metrics_single, resets_single, steps_single = run_case(max_attempts=1, hang_attempts={1})
    assert resets_single == 1
    assert steps_single == [35]
    assert metrics_single["outcome"] == "TIME_LIMIT"


def test_reset_dec_ladrc_drive_diagnostics_readiness_pump_and_timeout(tmp_path: Path) -> None:
    cfg_v2 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v2_dec_ladrc_20hz.yaml")
    gz_env = NinoAIGazeboEnv.from_experiment_config(
        cfg_v2,
        assets_root=tmp_path / "gz_diag",
        startup_timeout_s=0.2,
        step_timeout_s=0.2,
    )

    class _DummyClient:
        def service_is_ready(self) -> bool:
            return True

    class _DummyPub:
        def get_subscription_count(self) -> int:
            return 1

    class _DummyNode:
        def count_publishers(self, topic: str) -> int:
            return 1 if topic == "/wheel_effort_controller/commands" else 0

    pump_calls: list[int] = []
    ready_on_pump = {"enabled": True}

    def fake_start_ros_session(assets, work_dir: Path) -> None:
        gz_env._control_client = _DummyClient()
        gz_env._cmd_pub = _DummyPub()
        gz_env._node = _DummyNode()
        gz_env._latest_imu = object()
        gz_env._latest_joints = object()
        gz_env._latest_scan = object()
        gz_env._latest_truth = object()
        gz_env._latest_stats = {"paused": False, "iterations": 100, "sim_s": 2.00}

    def fake_call_world_control(*, pause: bool, multi_step: int = 0) -> None:
        if multi_step == 10:
            pump_calls.append(multi_step)
            if ready_on_pump["enabled"]:
                gz_env._drive_diag_tracker.append(
                    2.055, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, False, have_wheel_state=1.0
                )

    def fake_pause_barrier(expected_iterations: int | None = None) -> dict:
        if expected_iterations is None:
            return {"paused": True, "iterations": 100, "sim_s": 2.00}
        return {"paused": True, "iterations": int(expected_iterations), "sim_s": 2.05}

    gz_env.close = lambda: None  # type: ignore[method-assign]
    gz_env._start_ros_session = fake_start_ros_session  # type: ignore[method-assign]
    gz_env._call_world_control = fake_call_world_control  # type: ignore[method-assign]
    gz_env._pause_barrier = fake_pause_barrier  # type: ignore[method-assign]
    gz_env._publish_cmd_vel = lambda v, w: None  # type: ignore[method-assign]
    gz_env._build_causal_snapshot = lambda *, stamp_s: _make_snapshot(stamp_s=stamp_s)  # type: ignore[method-assign]

    snap = gz_env._reset_once(world_key="long_hall", work_dir=tmp_path / "diag_ok")
    assert snap.stamp_s == pytest.approx(2.05)
    assert pump_calls == [10]

    ready_on_pump["enabled"] = False
    with pytest.raises(TimeoutError, match="have_wheel_state|wheel state"):
        gz_env._reset_once(world_key="long_hall", work_dir=tmp_path / "diag_timeout")


def test_speed_floor_pid_lagrangian_4ch_and_3ch_backward_compat(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        PIDLagrangianConfig(d_speed=0.0)
    with pytest.raises(ValueError):
        PIDLagrangianConfig(d_speed=-0.1)
    with pytest.raises(ValueError):
        PIDLagrangianConfig(d_speed=float("nan"))

    cfg_4ch = PIDLagrangianConfig(
        enabled=True,
        d_ct=0.25,
        d_shock=0.40,
        d_sat=0.25,
        d_speed=0.15,
        kp=0.40,
        ki=0.15,
        kd=0.05,
        lambda_max=3.0,
        integral_max=10.0,
    )
    ctrl = PIDLagrangianController(cfg_4ch)
    assert len(ctrl.lambdas) == 4
    assert ctrl.lambdas == (0.0, 0.0, 0.0, 0.0)

    diag1 = ctrl.update_episode(0.10, 0.20, 0.10, mean_speed=0.55)
    assert len(diag1["lambdas"]) == 4
    assert ctrl.lambdas[0] == pytest.approx(0.0)
    assert ctrl.lambdas[1] == pytest.approx(0.0)
    assert ctrl.lambdas[2] == pytest.approx(0.0)
    assert ctrl.lambdas[3] > 0.0

    diag2 = ctrl.update_episode((0.10, 0.20, 0.10, 0.55))
    assert diag2["lambdas"][3] > diag1["lambdas"][3]
    assert ctrl.state.episode_count == 2

    state_dict = ctrl.state.to_dict()
    assert len(state_dict["lambdas"]) == 4
    assert PIDLagrangianState.from_dict(state_dict) == ctrl.state
    with pytest.raises(ValueError, match="matching length"):
        PIDLagrangianState(lambdas=(0.1, 0.2, 0.3, 0.4), integrals=(0.0, 0.0, 0.0))

    state_path = ctrl.save(tmp_path / "lag_4ch.json")
    restored = PIDLagrangianController.load(state_path, cfg_4ch)
    assert restored.lambdas == pytest.approx(ctrl.lambdas)
    assert restored.state.integrals == pytest.approx(ctrl.state.integrals)
    assert restored.state.episode_count == 2

    # Legacy 3-channel state resumes cleanly into a 4-channel controller with speed channel at 0.0.
    legacy_path = tmp_path / "lag_legacy_3ch.json"
    legacy_path.write_text(
        json.dumps(
            {
                "lambdas": [0.5, 0.2, 0.1],
                "integrals": [1.0, 0.4, 0.2],
                "prev_deltas": [0.1, 0.0, 0.0],
                "last_deltas": [0.1, 0.0, 0.0],
                "episode_count": 5,
            }
        ),
        encoding="utf-8",
    )
    upgraded = PIDLagrangianController.load(legacy_path, cfg_4ch)
    assert upgraded.lambdas == pytest.approx((0.5, 0.2, 0.1, 0.0))
    assert upgraded.state.episode_count == 5

    # Mixed 3-tuple (legacy) and 4-tuple (v3) transitions replay and archive without errors.
    obs_dim = 56
    tr3 = _make_transition("ep_3ch", 0, obs_dim=obs_dim, costs=(0.5, 0.2, 0.1))
    tr4 = _make_transition("ep_4ch", 0, obs_dim=obs_dim, costs=(0.5, 0.2, 0.1, 0.8))  # type: ignore[arg-type]
    assert tr3.costs == (0.5, 0.2, 0.1)
    assert tr4.costs == (0.5, 0.2, 0.1, 0.8)
    with pytest.raises(ValueError):
        _make_transition("ep_5ch", 0, costs=(0.1, 0.2, 0.3, 0.4, 0.5))  # type: ignore[arg-type]

    ep_3 = [
        _make_transition("ep_3ch", t, obs_dim=obs_dim, reward=2.0, costs=(0.5, 0.2, 0.1), terminated=(t == 9))
        for t in range(10)
    ]
    ep_4 = [
        _make_transition("ep_4ch", t, obs_dim=obs_dim, reward=2.0, costs=(0.5, 0.2, 0.1, 0.8), terminated=(t == 9))  # type: ignore[arg-type]
        for t in range(10)
    ]

    arc_mixed = save_trajectory_archive(
        [
            TrajectoryArchiveEpisode("ep_3ch", "long_hall", "train", "B0", tuple(ep_3), {"mission_pass": True}),
            TrajectoryArchiveEpisode("ep_4ch", "long_hall", "train", "B0", tuple(ep_4), {"mission_pass": True}),
        ],
        tmp_path / "mixed_archive.npz",
    )
    loaded_mixed = load_trajectory_archive(arc_mixed)
    assert loaded_mixed[0].transitions[0].costs == pytest.approx((0.5, 0.2, 0.1))
    assert loaded_mixed[1].transitions[0].costs == pytest.approx((0.5, 0.2, 0.1, 0.8))

    buf_3 = SequenceReplayBuffer(obs_dim=obs_dim, action_dim=2, privileged_obs_dim=PRIVILEGED_OBS_DIM, seed=3)
    buf_3.add_episode(loaded_mixed[0].transitions)
    batch_3 = buf_3.sample(4, seq_len=6, burn_in=2)
    assert batch_3.cost_seq is not None
    assert tuple(batch_3.cost_seq.shape) == (4, 8, 3)

    buf_mixed = SequenceReplayBuffer(obs_dim=obs_dim, action_dim=2, privileged_obs_dim=PRIVILEGED_OBS_DIM, seed=5)
    buf_mixed.add_episode(loaded_mixed[0].transitions)
    buf_mixed.add_episode(loaded_mixed[1].transitions)
    batch_4 = buf_mixed.sample(8, seq_len=6, burn_in=2)
    assert batch_4.cost_seq is not None
    assert tuple(batch_4.cost_seq.shape) == (8, 8, 4)

    sac_cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=2,
        hidden_dim=16,
        mlp_dim=16,
        seq_len=6,
        burn_in=2,
        batch_size=4,
        privileged_obs_dim=PRIVILEGED_OBS_DIM,
    )
    env_cfg = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    sha = contract_identity(env_cfg)["sha256"]
    sac = RecurrentSAC(sac_cfg, contract_sha256=sha, envelope=env_cfg, seed=19)
    diag_4on4 = sac.update(batch_4, lagrangian_lambdas=(1.0, 1.0, 1.0, 2.0))
    assert diag_4on4["lagrangian_penalty_mean"] > 0.0
    diag_4on3 = sac.update(batch_3, lagrangian_lambdas=(1.0, 2.0, 1.0, 5.0))
    assert diag_4on3["lagrangian_penalty_mean"] == pytest.approx(0.5 * 1.0 + 0.2 * 2.0 + 0.1 * 1.0)
    diag_3on4 = sac.update(batch_4, lagrangian_lambdas=(1.0, 1.0, 1.0))
    assert diag_3on4["lagrangian_penalty_mean"] == pytest.approx(0.5 * 1.0 + 0.2 * 1.0 + 0.1 * 1.0)


def test_gazebo_env_collect_episode_computes_4th_speed_floor_cost(tmp_path: Path) -> None:
    cfg_v3 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v3_dec_ladrc_20hz.yaml")
    dt = cfg_v3.envelope.control_dt_s
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg_v3, assets_root=tmp_path / "gz_speed_cost")

    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg_v3.training.encoder_hidden_dim,
        latent_dim=cfg_v3.training.encoder_latent_dim,
    )
    runtime = NinoAIRuntime(
        envelope=cfg_v3.envelope,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(cfg_v3.envelope, medium_len=cfg_v3.training.history_len),
        temporal_encoder=encoder,
        action_dim=cfg_v3.sac.action_dim,
    )

    def make_snap(t_s: float, wheel_rad_s: float) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=t_s,
            receipt_s=t_s + 0.002,
            accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=wheel_rad_s,
            wheel_r_rad_s=wheel_rad_s,
            nominal_v_m_s=0.75,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.75,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
        )

    step_counter = {"n": 0}

    def fake_reset(**kwargs) -> SensorSnapshot:
        gz_env._episode_start_s = 1.0
        return make_snap(1.0, 0.45 / cfg_v3.envelope.wheel_radius_l_m)

    def fake_step_world(cmd_exec, *, requested_alpha: float = 1.0, safety_safe: bool = True):
        idx = step_counter["n"]
        step_counter["n"] += 1
        t_s = 1.0 + dt * (idx + 1)
        done = idx >= 13
        actual_v = 0.45  # triggers c_speed = ((0.60 - 0.45) / 0.15) ** 2 = 1.0 once step_idx >= 10
        next_snap = make_snap(t_s, actual_v / cfg_v3.envelope.wheel_radius_l_m)
        info = GazeboStepInfo(
            stamp_s=t_s,
            progress_m=11.0 if done else 0.7 * (idx + 1),
            truth_ct_m=0.01,
            est_ct_m=0.01,
            heading_err_rad=0.0,
            actual_v_m_s=actual_v,
            actual_yaw_rad_s=0.0,
            vertical_accel_m_s2=0.2,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
            motor_load_proxy=0.1,
            stalled=False,
            succeeded=done,
            failed=False,
            failure_reason=None,
            infeasibility_stop=False,
            terminated=done,
            truncated=False,
            reward_step=1.0,
            pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
        )
        return next_snap, info

    gz_env.close = lambda: None  # type: ignore[method-assign]
    gz_env.reset = fake_reset  # type: ignore[method-assign]
    gz_env.step_world = fake_step_world  # type: ignore[method-assign]
    transitions, metrics = gz_env.collect_episode(runtime, world_key="long_hall", max_attempts=1)

    assert len(transitions) > 0
    assert all(len(tr.costs) == 4 for tr in transitions)
    by_step = {tr.step_index: tr.costs[3] for tr in transitions}
    assert all(c == pytest.approx(0.0) for s, c in by_step.items() if s < 10)
    assert all(c == pytest.approx(1.0) for s, c in by_step.items() if s >= 10)
    # 14 steps total (0..13): steps 0..9 have c_speed=0.0, steps 10..13 have c_speed=1.0 -> mean 4/14
    assert metrics["mean_cost_speed"] == pytest.approx(4.0 / 14.0)


def test_tier_gated_best_convergence_tracker_and_resume(tmp_path: Path) -> None:
    best_dir = tmp_path / "tier_gated_best"
    worlds = ("rand_cables", "rand_ramp", "rand_pothole", "rand_mixed")
    tracker = BestConvergenceTracker(
        best_dir,
        worlds=worlds,
        window_per_world=1,
        keep_top_k=1,
        selection_mode="gen3_constrained",
        feasibility_v_floor_m_s=0.55,
        tier_gated=True,
    )

    def make_saver(tag: str):
        def _save(dst: Path) -> dict[str, Any]:
            (dst / "model.pt").write_text(tag, encoding="utf-8")
            return {"tag": tag}

        return _save

    step = 0
    for w in worlds:
        step += 10
        rec = tracker.record_episode(
            step,
            w,
            "SUCCEEDED",
            True,
            10.0,
            100,
            2.0,
            5.0,
            0.2,
            0.8,
            extra={"adr_tier_index": 0},
            checkpoint_saver=make_saver(f"easy_{step}"),
            feasible=True,
            hv4d=0.30,
        )
    assert rec.is_new_best is True
    assert tracker.best_tier_index == 0
    assert tracker.best_score == pytest.approx((1.0, 1.0, 0.30))

    # One transient hard-tier episode (1 of 4 < ceil(4/2)=2) keeps window_tier=0; lower score must NOT win.
    step += 10
    rec_transient = tracker.record_episode(
        step,
        worlds[0],
        "SUCCEEDED",
        True,
        8.0,
        110,
        2.0,
        5.0,
        0.2,
        0.8,
        extra={"adr_tier_index": 2},
        checkpoint_saver=make_saver("transient_hard"),
        feasible=False,
        hv4d=0.20,
    )
    assert rec_transient.is_new_best is False
    assert tracker.best_tier_index == 0
    assert tracker.best_score == pytest.approx((1.0, 1.0, 0.30))

    # Second hard-tier episode reaches 2/4 == ceil(4/2): window_tier=2 supersedes easy-tier (1.0, 1.0, 0.30).
    step += 10
    rec_hard = tracker.record_episode(
        step,
        worlds[1],
        "SUCCEEDED",
        True,
        9.0,
        110,
        2.0,
        5.0,
        0.2,
        0.8,
        extra={"adr_tier_index": 2},
        checkpoint_saver=make_saver("hard_win"),
        feasible=True,
        hv4d=0.20,
    )
    # Per-world feasible_pass_rates are [0.0, 1.0, 1.0, 1.0] and hv4d=[0.20, 0.20, 0.30, 0.30] -> (0.0, 0.75, 0.25)
    assert rec_hard.is_new_best is True
    assert tracker.best_tier_index == 2
    assert tracker.best_score == pytest.approx((0.0, 0.75, 0.25))
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "hard_win"

    # Regression back to easy tier (4 easy episodes -> window_tier=0) with higher score (1.0, 1.0, 0.40) MUST be refused.
    for w in worlds:
        step += 10
        rec_reg = tracker.record_episode(
            step,
            w,
            "SUCCEEDED",
            True,
            12.0,
            90,
            1.5,
            4.0,
            0.1,
            0.5,
            extra={"adr_tier_index": 0},
            checkpoint_saver=make_saver(f"easy_reg_{step}"),
            feasible=True,
            hv4d=0.40,
        )
        assert rec_reg.is_new_best is False
    assert tracker.best_tier_index == 2
    assert tracker.best_score == pytest.approx((0.0, 0.75, 0.25))

    state_json = json.loads((best_dir / "best_state.json").read_text(encoding="utf-8"))
    assert state_json["best_tier_index"] == 2

    resumed = BestConvergenceTracker(
        best_dir,
        worlds=worlds,
        window_per_world=1,
        keep_top_k=1,
        selection_mode="gen3_constrained",
        feasibility_v_floor_m_s=0.55,
        tier_gated=True,
    )
    assert resumed.best_tier_index == 2
    assert resumed.best_score == pytest.approx((0.0, 0.75, 0.25))
    assert (best_dir / "best_model" / "model.pt").read_text(encoding="utf-8") == "hard_win"

    # Legacy best_state.json without best_tier_index defaults to 0 cleanly.
    legacy_dir = tmp_path / "legacy_state_dir"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "best_state.json").write_text(
        json.dumps(
            {
                "selection_mode": "gen3_constrained",
                "best_score": [1.0, 1.0, 0.25],
                "best_step": 100,
                "episode_idx": 4,
            }
        ),
        encoding="utf-8",
    )
    legacy_resumed = BestConvergenceTracker(
        legacy_dir,
        worlds=worlds,
        window_per_world=1,
        selection_mode="gen3_constrained",
        tier_gated=True,
    )
    assert legacy_resumed.best_tier_index == 0
    assert legacy_resumed.best_score == pytest.approx((1.0, 1.0, 0.25))


def test_gen3_v3_config_loading_and_validation() -> None:
    cfg_v3 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v3_dec_ladrc_20hz.yaml")
    assert validate_experiment_config(cfg_v3) == cfg_v3
    assert cfg_v3.envelope.min_alpha == pytest.approx(0.72)
    assert cfg_v3.envelope.max_inference_ms == pytest.approx(400.0)
    assert cfg_v3.lagrangian.d_speed == pytest.approx(0.15)
    assert cfg_v3.training.total_episodes == 100
    assert cfg_v3.training.tracker_tier_gated is True

    cfg_v2 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v2_dec_ladrc_20hz.yaml")
    assert cfg_v2.lagrangian.d_speed is None
    assert cfg_v2.training.tracker_tier_gated is False

    with pytest.raises(ValueError):
        TrainingConfig(tracker_tier_gated="true")  # type: ignore[arg-type]


def test_gen3_v4_config_loading_validation_and_env_wiring() -> None:
    cfg_v4 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v4_dec_ladrc_20hz.yaml")
    assert validate_experiment_config(cfg_v4) == cfg_v4
    assert cfg_v4.envelope.min_alpha == pytest.approx(0.78)
    assert cfg_v4.lagrangian.d_sat == pytest.approx(0.30)
    assert cfg_v4.lagrangian.d_speed == pytest.approx(0.12)
    assert cfg_v4.training.total_episodes == 100
    assert cfg_v4.training.feasibility_sat_cap_pct == pytest.approx(30.0)
    assert cfg_v4.training.adr_demote_require_all_families is True
    assert cfg_v4.training.tracker_tier_gated is True

    default_training = TrainingConfig()
    assert default_training.feasibility_sat_cap_pct == pytest.approx(25.0)
    assert default_training.adr_demote_require_all_families is False

    for bad_sat in (0.0, -5.0, 100.1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            TrainingConfig(feasibility_sat_cap_pct=bad_sat)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        TrainingConfig(adr_demote_require_all_families="true")  # type: ignore[arg-type]

    env = NinoAIGazeboEnv.from_experiment_config(cfg_v4)
    assert env.feasibility_spec == FeasibilitySpec(v_floor_m_s=0.55, sat_cap_pct=30.0)


def test_adr_v4_sat_cap_and_demote_hysteresis(tmp_path: Path) -> None:
    state = AdaptiveCurriculumState(
        seed=42,
        tier_index=1,
        mastery_gating=True,
        plr_replay_prob=0.0,
        sat_cap_pct=30.0,
        demote_require_all_families=True,
    )
    assert state.tier == "medium"

    cables_res = state.record_outcome(
        "rand_cables_medium_s100",
        True,
        ct_max_cm=10.0,
        avg_speed_m_s=0.65,
        sat_pct=27.0,
    )
    assert cables_res["eff_pass"] is True

    strict_state = AdaptiveCurriculumState(seed=42, mastery_gating=True, sat_cap_pct=25.0)
    strict_res = strict_state.record_outcome(
        "rand_cables_medium_s100",
        True,
        ct_max_cm=10.0,
        avg_speed_m_s=0.65,
        sat_pct=27.0,
    )
    assert strict_res["eff_pass"] is False

    # Incomplete family window (pothole has < 2 outcomes) must hold rather than demote.
    incomplete_seq = [
        ("rand_mixed_medium_s1", True),
        ("rand_cables_medium_s2", True),
        ("rand_ramp_medium_s3", True),
        ("rand_mixed_medium_s4", True),
        ("rand_cables_medium_s5", True),
        ("rand_ramp_medium_s6", True),
        ("rand_pothole_medium_s7", False),
    ]
    for wk, ok in incomplete_seq:
        res = state.record_outcome(wk, ok, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=27.0)
        assert res["action"] == "hold"
        assert state.tier == "medium"

    # Once all 4 families reach >= 2 outcomes with worst_group_pass < 0.50, demotion fires.
    demote_res = state.record_outcome(
        "rand_pothole_medium_s8",
        False,
        ct_max_cm=10.0,
        avg_speed_m_s=0.65,
        sat_pct=27.0,
    )
    assert demote_res["action"] == "demote"
    assert state.tier == "easy"

    # Roundtrip persistence and legacy JSON fallback.
    saved = state.save(tmp_path / "curr_v4.json")
    restored = AdaptiveCurriculumState.load(saved)
    assert restored == state
    assert restored.sat_cap_pct == pytest.approx(30.0)
    assert restored.demote_require_all_families is True

    legacy_path = tmp_path / "curr_legacy.json"
    legacy_payload = state.to_dict()
    legacy_payload.pop("sat_cap_pct")
    legacy_payload.pop("demote_require_all_families")
    legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
    legacy_restored = AdaptiveCurriculumState.load(legacy_path)
    assert legacy_restored.sat_cap_pct == pytest.approx(25.0)
    assert legacy_restored.demote_require_all_families is False

    # Mastery at 27.0% sat promotes easy -> medium -> hard and expands hard_friction_min_mu down to 0.45.
    prog_state = AdaptiveCurriculumState(
        seed=42,
        mastery_gating=True,
        plr_replay_prob=0.0,
        sat_cap_pct=30.0,
        demote_require_all_families=True,
    )
    for _ in range(8):
        wk = prog_state.next_world_key()
        prog_state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=27.0)
    assert prog_state.tier == "medium"

    for _ in range(8):
        wk = prog_state.next_world_key()
        prog_state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=27.0)
    assert prog_state.tier == "hard"
    assert prog_state.hard_friction_min_mu == pytest.approx(0.78)

    for expected_mu in (0.65, 0.55, 0.45):
        for _ in range(8):
            wk = prog_state.next_world_key()
            res = prog_state.record_outcome(wk, True, ct_max_cm=10.0, avg_speed_m_s=0.65, sat_pct=27.0)
        assert res["action"] == "expand_friction"
        assert prog_state.hard_friction_min_mu == pytest.approx(expected_mu)


def test_evaluate_quality_gates_mc_cf_fallback_and_sat_cap(tmp_path: Path) -> None:
    def _row(arm: str, split: str, scope: str, seed: int, *, sat_pct: float = 27.0) -> dict[str, Any]:
        is_b0 = arm == "B0"
        return {
            "scope": scope,
            "split": split,
            "arm": arm,
            "group": "NinoAI-B0" if is_b0 else "NinoAI-B8",
            "seed": seed,
            "outcome": "SUCCEEDED",
            "mission_pass": True,
            "mission_pass_pct": 100.0,
            "infeasibility_stop": False,
            "progress_m": 11.0,
            "duration_s": 17.0,
            "steps": 340,
            "avg_speed_m_s": 0.65,
            "speed_scale_mean": 0.88,
            "requested_alpha_mean": 0.88,
            "governor_intervened_pct": 10.0,
            "safety_hold_pct": 0.0,
            "truth_ct_rmse_cm": 3.0 if not is_b0 else 4.0,
            "truth_ct_max_cm": 10.0,
            "est_ct_rmse_cm": 3.0,
            "heading_rmse_deg": 2.0,
            "ay_rms": 0.8,
            "ay_peak": 3.0,
            "az_rms": 1.2 if not is_b0 else 2.5,
            "az_peak": 5.0 if not is_b0 else 9.0,
            "jerk_rms": 20.0,
            "roll_rate_rms": 0.2,
            "pitch_rate_rms": 0.2,
            "ep_reward": 20.0,
            "ct_p95_cm": 8.0,
            "vdv_z_iso": 2.0 if not is_b0 else 3.5,
            "sat_pct": sat_pct,
            "barn_score": 0.90 if not is_b0 else 0.70,
            "hv4d": 0.60 if not is_b0 else 0.40,
            "corridor_margin_cm": 10.0,
        }

    rows: list[dict[str, Any]] = []
    for arm in ("B0", "B8"):
        for w in ID_WORLD_SPECS:
            rows.append(_row(arm, "id", w, 100))
        for w in HELD_OUT_RANDOMIZED_WORLDS:
            rows.append(_row(arm, "randomized", w, 200))
        for w in OOD_SCENARIO_SPECS:
            rows.append(_row(arm, "ood", w, 300))

    mc_scorecard = evaluate_quality_gates(
        rows,
        wm_metrics={
            "counterfactual_ranking_accuracy": 0.6458,
            "counterfactual_mc_ranking_accuracy": 0.7292,
        },
        target_arms=("B8",),
        out_dir=tmp_path / "mc_pass",
        feasibility_spec=FeasibilitySpec(v_floor_m_s=0.55, sat_cap_pct=30.0),
    )
    assert mc_scorecard["wm_counterfactual_mc_ranking_accuracy"] == pytest.approx(0.7292)
    assert mc_scorecard["wm_counterfactual_ranking_accuracy"] == pytest.approx(0.6458)
    assert mc_scorecard["arms"]["B8"]["gates"]["wm_cf_rank_ge_70"] is True
    assert mc_scorecard["arms"]["B8"]["all_passed"] is True
    t1_mc = mc_scorecard["gen3_summary"]["tier_gates"]["B8"]["tier1"]
    assert t1_mc["t1_sat_under_cap"] is True
    assert t1_mc["t1_id_feasible_100"] is True
    mc_md = (tmp_path / "mc_pass" / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    assert "0.7292" in mc_md
    assert "0.6458" in mc_md

    det_scorecard = evaluate_quality_gates(
        rows,
        wm_metrics={"counterfactual_ranking_accuracy": 0.6458},
        target_arms=("B8",),
        out_dir=tmp_path / "det_fallback",
        feasibility_spec=FeasibilitySpec(v_floor_m_s=0.55, sat_cap_pct=25.0),
    )
    assert det_scorecard["wm_counterfactual_mc_ranking_accuracy"] is None
    assert det_scorecard["wm_counterfactual_ranking_accuracy"] == pytest.approx(0.6458)
    assert det_scorecard["arms"]["B8"]["gates"]["wm_cf_rank_ge_70"] is False
    t1_det = det_scorecard["gen3_summary"]["tier_gates"]["B8"]["tier1"]
    assert t1_det["t1_sat_under_cap"] is False
    assert t1_det["t1_id_feasible_100"] is False
    det_md = (tmp_path / "det_fallback" / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    assert "World Model Counterfactual Ranking Accuracy: `0.6458` (gate `>= 0.70`)." in det_md


def test_stage_train_rl_v4_wm_finetune_1dof_4channel_and_adr_wiring(tmp_path: Path) -> None:
    cfg_v4 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v4_dec_ladrc_20hz.yaml")
    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg_v4.training.encoder_hidden_dim,
        latent_dim=cfg_v4.training.encoder_latent_dim,
    )
    dyn = NominalClosedLoopDynamics(dt_s=cfg_v4.envelope.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg_v4.training.encoder_latent_dim,
        ensemble_size=cfg_v4.training.wm_ensemble_size,
        hidden_dim=cfg_v4.training.wm_hidden_dim,
        dynamics=dyn,
    )
    wm_bundle = tmp_path / "world_model" / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_bundle,
        encoder=enc,
        world_model=wm,
        dynamics=dyn,
        envelope=cfg_v4.envelope,
        contract_sha256=cfg_v4.contract["sha256"],
        metrics={"counterfactual_mc_ranking_accuracy": 0.75},
    )

    train_ep = TrajectoryArchiveEpisode(
        episode_id="collect_0",
        world_key="rand_mixed_easy_s100",
        split="train",
        schedule_kind="alpha_085",
        transitions=tuple(
            _make_transition(
                "collect_0",
                t,
                obs_dim=cfg_v4.sac.obs_dim,
                action_dim=cfg_v4.sac.action_dim,
                costs=(0.2, 0.1, 0.05, 0.02),  # type: ignore[arg-type]
                terminated=(t == 11),
            )
            for t in range(12)
        ),
        metrics={"mission_pass": True},
    )
    val_ep = TrajectoryArchiveEpisode(
        episode_id="collect_val_0",
        world_key="long_hall",
        split="val",
        schedule_kind="B0",
        transitions=tuple(
            _make_transition(
                "collect_val_0",
                t,
                obs_dim=cfg_v4.sac.obs_dim,
                action_dim=cfg_v4.sac.action_dim,
                costs=(0.2, 0.1, 0.05, 0.02),  # type: ignore[arg-type]
                terminated=(t == 11),
            )
            for t in range(12)
        ),
        metrics={"mission_pass": True},
    )
    arc_path = save_trajectory_archive([train_ep, val_ep], tmp_path / "collect" / "collected_trajectories.npz")

    class _V4StubEnv:
        def collect_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            episode_id: str,
            deterministic: bool = False,
            seed: int = 0,
            session_dir: Path | None = None,
            friction_mu_min: float | None = None,
        ) -> tuple[list[ReplayTransition], dict[str, Any]]:
            trs = [
                _make_transition(
                    episode_id,
                    t,
                    obs_dim=cfg_v4.sac.obs_dim,
                    action_dim=cfg_v4.sac.action_dim,
                    costs=(0.3, 0.1, 0.27, 0.05),  # type: ignore[arg-type]
                    terminated=(t == 11),
                )
                for t in range(12)
            ]
            return trs, {
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "ep_reward": 12.0,
                "steps": 12,
                "avg_speed_m_s": 0.65,
                "truth_ct_rmse_cm": 3.0,
                "truth_ct_max_cm": 9.0,
                "ay_rms": 0.2,
                "az_rms": 1.1,
                "sat_pct": 27.0,
                "feasible": True,
                "constraint_viol": 0.0,
                "hv4d": 0.60,
                "barn_score": 0.85,
                "vdv_z_iso": 2.0,
                "mean_cost_ct": 0.3,
                "mean_cost_shock": 0.1,
                "mean_cost_sat": 0.27,
                "mean_cost_speed": 0.05,
            }

    rl_dir = stage_train_rl(
        cfg_v4,
        tmp_path,
        wm_bundle_path=wm_bundle,
        archive_path=arc_path,
        total_episodes=2,
        updates_per_episode=1,
        wm_finetune_every=2,
        curriculum="adr",
        env=_V4StubEnv(),  # type: ignore[arg-type]
    )
    assert (tmp_path / "world_model" / "world_model_finetune_meta.json").is_file()
    curr = AdaptiveCurriculumState.load(rl_dir / "curriculum_state.json")
    assert curr.sat_cap_pct == pytest.approx(30.0)
    assert curr.demote_require_all_families is True
    assert all(all(vals) for vals in curr.family_outcomes.values() if vals)


def test_window_torque_sat_frac_ignores_slew_and_collect_episode_uses_it(tmp_path: Path) -> None:
    tracker = DriveDiagnosticsTracker(wheel_radius=0.0625, sat_limit=2.0)
    assert tracker.window_torque_sat_frac(1.0, 1.05) == pytest.approx(0.0)

    # Prior-window sample at 0.990 is excluded; slew-limited sample below torque limit is ignored.
    tracker.append(0.990, 5.0, 5.0, 2.5, 2.5, 2.0, 2.0, True, True)
    tracker.append(1.010, 5.0, 5.0, 1.2, -0.8, 1.1, -0.8, True, False)
    tracker.append(1.025, 5.0, 5.0, 0.5, 2.0 - 1e-4, 0.5, 1.9, False, False)
    tracker.append(1.040, 5.0, 5.0, 0.4, 0.4, 0.4, 0.4, False, True)
    tracker.append(1.050, 5.0, 5.0, 1.95, 0.4, 1.95, 0.4, False, False)

    assert tracker.window_torque_sat_frac(1.000, 1.050) == pytest.approx(1.0 / 4.0)
    assert tracker.window_summary(1.000, 1.050)["sat_frac"] == pytest.approx(2.0 / 4.0)

    cfg_v4 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v4_dec_ladrc_20hz.yaml")
    dt = cfg_v4.envelope.control_dt_s
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg_v4, assets_root=tmp_path / "gz_sat_cost")

    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg_v4.training.encoder_hidden_dim,
        latent_dim=cfg_v4.training.encoder_latent_dim,
    )
    runtime = NinoAIRuntime(
        envelope=cfg_v4.envelope,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(cfg_v4.envelope, medium_len=cfg_v4.training.history_len),
        temporal_encoder=encoder,
        action_dim=cfg_v4.sac.action_dim,
    )

    def make_snap(t_s: float, window_sat_frac: float) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=t_s,
            receipt_s=t_s + 0.002,
            accel_xyz=(0.0, 0.0, GRAVITY_M_S2),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=10.0,
            wheel_r_rad_s=10.0,
            nominal_v_m_s=0.75,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.75,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
            window_sat_frac=window_sat_frac,
        )

    step_counter = {"n": 0}

    def fake_reset(**kwargs) -> SensorSnapshot:
        gz_env._episode_start_s = 1.0
        gz_env._drive_diag_tracker.reset()
        # Step 0 window (1.00, 1.05]: 2 slew-only samples + 0 torque-saturated samples -> c_sat must be 0.0.
        gz_env._drive_diag_tracker.append(1.01, 10.0, 10.0, 0.8, 0.8, 0.8, 0.8, True, False)
        gz_env._drive_diag_tracker.append(1.03, 10.0, 10.0, 0.9, 0.9, 0.9, 0.9, False, True)
        # Step 1 window (1.05, 1.10]: 1 of 2 samples is torque-saturated -> c_sat must be 0.5.
        gz_env._drive_diag_tracker.append(1.07, 10.0, 10.0, 2.05, 0.5, 2.0, 0.5, False, False)
        gz_env._drive_diag_tracker.append(1.09, 10.0, 10.0, 0.4, 0.4, 0.4, 0.4, True, True)
        # Step 2 window (1.10, 1.15]: no drive_tracker samples -> falls back to next_snap.window_sat_frac (0.75).
        return make_snap(1.0, 0.0)

    def fake_step_world(cmd_exec, *, requested_alpha: float = 1.0, safety_safe: bool = True):
        idx = step_counter["n"]
        step_counter["n"] += 1
        t_s = 1.0 + dt * (idx + 1)
        done = idx >= 2
        next_snap = make_snap(t_s, 0.75)
        info = GazeboStepInfo(
            stamp_s=t_s,
            progress_m=11.0 if done else 0.7 * (idx + 1),
            truth_ct_m=0.0,
            est_ct_m=0.0,
            heading_err_rad=0.0,
            actual_v_m_s=0.7,
            actual_yaw_rad_s=0.0,
            vertical_accel_m_s2=0.1,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
            motor_load_proxy=0.1,
            stalled=False,
            succeeded=done,
            failed=False,
            failure_reason=None,
            infeasibility_stop=False,
            terminated=done,
            truncated=False,
            reward_step=1.0,
            pred_state=np.zeros((PRED_STATE_DIM,), dtype=np.float32),
        )
        return next_snap, info

    gz_env.close = lambda: None  # type: ignore[method-assign]
    gz_env.reset = fake_reset  # type: ignore[method-assign]
    gz_env.step_world = fake_step_world  # type: ignore[method-assign]
    transitions, _ = gz_env.collect_episode(runtime, world_key="long_hall", max_attempts=1)
    by_step = {tr.step_index: tr.costs[2] for tr in transitions}
    assert by_step[0] == pytest.approx(0.0)
    assert by_step[1] == pytest.approx(0.5)
    assert by_step[2] == pytest.approx(0.75)


def test_wait_drive_diagnostics_ready_steps_clock_iteratively_until_wheel_state_ready(tmp_path: Path) -> None:
    cfg_v4 = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen3_v4_dec_ladrc_20hz.yaml")
    gz_env = NinoAIGazeboEnv.from_experiment_config(
        cfg_v4,
        assets_root=tmp_path / "gz_diag_iter",
        startup_timeout_s=2.5,
        step_timeout_s=2.5,
    )
    # Seed an early sample with have_wheel_state=0.0 so samples_empty is False.
    gz_env._drive_diag_tracker.append(
        2.005, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, False, have_wheel_state=0.0
    )

    pump_calls: list[int] = []

    def fake_call_world_control(*, pause: bool, multi_step: int = 0) -> None:
        assert pause is True
        pump_calls.append(multi_step)
        if len(pump_calls) == 1:
            gz_env._drive_diag_tracker.append(
                2.015, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, False, have_wheel_state=0.0
            )
        elif len(pump_calls) >= 2:
            gz_env._drive_diag_tracker.append(
                2.025, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, False, have_wheel_state=1.0
            )

    def fake_pause_barrier(expected_iterations: int | None = None) -> dict[str, Any]:
        iters = 100 if expected_iterations is None else int(expected_iterations)
        return {"paused": True, "iterations": iters, "sim_s": 2.0 + 0.001 * (iters - 100)}

    gz_env._call_world_control = fake_call_world_control  # type: ignore[method-assign]
    gz_env._pause_barrier = fake_pause_barrier  # type: ignore[method-assign]

    stats = gz_env._wait_drive_diagnostics_ready({"paused": True, "iterations": 100, "sim_s": 2.00})
    assert pump_calls == [10, 10]
    assert stats["iterations"] == 120
