from __future__ import annotations

import copy
import math

import numpy as np
import pytest
import torch

from nino_rl.recovery_v4_contract import Health, ProjectionState

from nino_ai.contracts import (
    OperatingEnvelope,
    SafetyAction,
    SensorSnapshot,
    WorldModelPrediction,
)
from nino_ai.governor import (
    CandidateGenerator,
    GovernorConfig,
    PredictiveReferenceGovernor,
    ProjectionPreviewAdapter,
    compute_cvar,
)
from nino_ai.history import CausalHistoryBuffer, MultiTimescaleEncoder
from nino_ai.reward import NinoAIReward, RewardConfig, RewardStepInput
from nino_ai.safety import SafetySupervisor
from nino_ai.terrain_memory import TerrainMemoryStore
from nino_ai.world_model import (
    CounterfactualPair,
    LOG_VAR_MAX,
    LOG_VAR_MIN,
    NinoWorldEnsemble,
    NominalClosedLoopDynamics,
    WorldModelTrajectory,
    evaluate_counterfactual_accuracy,
    evaluate_multistep_rollout,
    split_trajectories,
    train_world_model,
)

G = 9.80665


def _synthetic_step(
    z: np.ndarray,
    state: np.ndarray,
    cmd: np.ndarray,
    rng: np.random.Generator,
    *,
    noise_scale: float = 0.02,
) -> tuple[np.ndarray, float]:
    dt = 0.10
    alpha_v = 1.0 - math.exp(-dt / 0.18)
    alpha_w = 1.0 - math.exp(-dt / 0.15)
    roughness = float(max(0.0, z[0]))
    v, w, ct, pr, rr, imp, load = [float(x) for x in state]
    v_cmd, w_cmd = float(cmd[0]), float(cmd[1])

    v_next = v + alpha_v * (v_cmd - v) - 0.12 * roughness * v
    w_next = w + alpha_w * (w_cmd - w)
    ct_next = ct + v * math.sin((w - w_cmd) * dt) * dt + 0.02 * roughness * v_cmd * dt
    pr_next = 0.55 * pr + 1.4 * roughness * (v_cmd**2)
    rr_next = 0.55 * rr + 1.1 * roughness * (v_cmd**2)
    imp_next = 0.50 * imp + 6.5 * roughness * (v_cmd**2)
    load_next = 0.50 * load + 0.40 * abs(v_cmd) + 0.55 * roughness * abs(v_cmd)

    nxt = np.array([v_next, w_next, ct_next, pr_next, rr_next, imp_next, load_next], dtype=np.float32)
    if noise_scale > 0.0:
        nxt = nxt + rng.normal(0.0, noise_scale, size=7).astype(np.float32)
    stalled = 1.0 if (roughness > 1.2 and v_cmd > 0.30) else 0.0
    return nxt, stalled


def _build_synthetic_dataset(
    num_episodes: int = 24,
    horizon: int = 12,
    latent_dim: int = 4,
    seed: int = 11,
) -> list[WorldModelTrajectory]:
    rng = np.random.default_rng(seed)
    trajs: list[WorldModelTrajectory] = []
    for ep in range(num_episodes):
        roughness = float(rng.uniform(0.0, 1.4))
        z_ep = np.zeros(latent_dim, dtype=np.float32)
        z_ep[0] = roughness
        z_ep[1:] = rng.normal(0.0, 0.25, size=latent_dim - 1).astype(np.float32)

        zs = np.repeat(z_ep[None, :], horizon, axis=0)
        states = np.zeros((horizon + 1, 7), dtype=np.float32)
        states[0, 0] = float(rng.uniform(0.08, 0.30))
        cmds = np.zeros((horizon, 2), dtype=np.float32)
        stalled = np.zeros(horizon, dtype=np.float32)

        for t in range(horizon):
            cmds[t, 0] = float(rng.uniform(0.08, 0.38))
            cmds[t, 1] = float(rng.uniform(-0.20, 0.20))
            nxt, st = _synthetic_step(z_ep, states[t], cmds[t], rng, noise_scale=0.015)
            states[t + 1] = nxt
            stalled[t] = st

        trajs.append(
            WorldModelTrajectory(
                episode_id=f"syn_{ep:03d}",
                latent_z=zs,
                states=states,
                cmds=cmds,
                stalled=stalled,
            )
        )
    return trajs


def _healthy_snapshot(
    *,
    stamp_s: float = 1.0,
    roll_rad: float = 0.0,
    pitch_rad: float = 0.0,
    wheel_l_rad_s: float = 3.2,
    wheel_r_rad_s: float = 3.2,
    imu_age_s: float = 0.01,
    wheel_age_s: float = 0.01,
    command_age_s: float = 0.02,
    permission: bool = True,
    emergency_stop: bool = False,
    fault: bool = False,
    sensors_fresh: bool = True,
    prev_accepted_v_m_s: float = 0.20,
) -> SensorSnapshot:
    accel = (
        -G * math.sin(pitch_rad),
        G * math.cos(pitch_rad) * math.sin(roll_rad),
        G * math.cos(pitch_rad) * math.cos(roll_rad),
    )
    return SensorSnapshot(
        stamp_s=stamp_s,
        receipt_s=stamp_s + 0.005,
        accel_xyz=accel,
        gyro_xyz=(0.0, 0.0, 0.0),
        roll_rad=roll_rad,
        pitch_rad=pitch_rad,
        wheel_l_rad_s=wheel_l_rad_s,
        wheel_r_rad_s=wheel_r_rad_s,
        nominal_v_m_s=0.25,
        nominal_yaw_rad_s=0.0,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=prev_accepted_v_m_s,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=imu_age_s,
        wheel_age_s=wheel_age_s,
        command_age_s=command_age_s,
        permission=permission,
        emergency_stop=emergency_stop,
        fault=fault,
        sensors_fresh=sensors_fresh,
    )


def test_projection_preview_does_not_mutate_live_state() -> None:
    env = OperatingEnvelope()
    adapter = ProjectionPreviewAdapter(env, history_frames=5)
    live = ProjectionState(baseline_wheel_m_s=(0.24, 0.28), final_wheel_m_s=(0.20, 0.24))
    snapshot_before = copy.deepcopy(live.to_dict())
    health = Health(
        permission=True,
        emergency_stop=False,
        fault=False,
        imu_age_s=0.01,
        wheel_age_s=0.01,
        command_age_s=0.02,
        history_real_frames=10,
    )

    accepted, reasons, feasible = adapter.preview_horizon(
        live,
        (0.30, 0.10),
        (0.75, 0.60, 0.50, 0.50, 0.50),
        health,
    )
    assert feasible
    assert len(accepted) == 5
    assert all(r == "projected" for r in reasons)
    assert live.to_dict() == snapshot_before
    assert live == ProjectionState(baseline_wheel_m_s=(0.24, 0.28), final_wheel_m_s=(0.20, 0.24))

    slew_limit = env.wheel_accel_m_s2 * env.control_dt_s + 1e-6
    prev_v = sum(live.final_wheel_m_s) / 2.0
    for v_step, yaw_step in accepted:
        assert abs(v_step - prev_v) <= slew_limit
        assert 0.0 <= v_step <= env.max_forward_m_s + 1e-6
        assert abs(yaw_step) <= env.max_yaw_rad_s + 1e-6
        prev_v = v_step


def test_world_model_ensemble_shapes_clamping_and_ood_epistemic_separation() -> None:
    torch.manual_seed(5)
    with pytest.raises(ValueError):
        NinoWorldEnsemble(latent_dim=4, ensemble_size=2)
    with pytest.raises(ValueError):
        NinoWorldEnsemble(latent_dim=4, ensemble_size=6)

    ens = NinoWorldEnsemble(latent_dim=4, ensemble_size=3, hidden_dim=48)
    z = torch.zeros(2, 4)
    s = torch.zeros(2, 7)
    c = torch.tensor([[0.25, 0.0], [0.15, 0.1]], dtype=torch.float32)

    means, log_vars, stall_logits = ens.predict_step_raw(z, s, c)
    assert means.shape == (3, 2, 7)
    assert log_vars.shape == (3, 2, 7)
    assert stall_logits.shape == (3, 2, 1)
    assert float(log_vars.detach().min().item()) >= LOG_VAR_MIN - 1e-6
    assert float(log_vars.detach().max().item()) <= LOG_VAR_MAX + 1e-6

    pred_a = ens.rollout(np.zeros(4), np.zeros(7), np.full((5, 2), [0.2, 0.0]), num_mc_samples=48, seed=19)
    pred_b = ens.rollout(np.zeros(4), np.zeros(7), np.full((5, 2), [0.2, 0.0]), num_mc_samples=48, seed=19)
    assert pred_a.mean_seq.shape == (5, 7)
    assert pred_a.aleatoric_var_seq.shape == (5, 7)
    assert pred_a.epistemic_var_seq.shape == (5, 7)
    assert pred_a.stall_prob_seq.shape == (5,)
    assert pred_a.mc_trajectories.shape == (48, 5, 7)
    assert pred_a.mc_stall_probs.shape == (48, 5)
    np.testing.assert_allclose(pred_a.mc_trajectories, pred_b.mc_trajectories)

    trajs = _build_synthetic_dataset(num_episodes=24, horizon=10, latent_dim=4, seed=7)
    tr, va, _ = split_trajectories(trajs, train_frac=0.75, val_frac=0.15, seed=7)
    train_world_model(ens, tr, va, epochs=35, batch_size=64, lr=4e-3, multistep_horizon=3, seed=7)

    id_z = np.array([0.5, 0.0, 0.0, 0.0], dtype=np.float32)
    ood_z = np.array([14.0, -12.0, 10.0, -11.0], dtype=np.float32)
    init_s = np.array([0.20, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)
    cmds = np.tile(np.array([[0.25, 0.0]], dtype=np.float32), (5, 1))

    pred_id = ens.rollout(id_z, init_s, cmds, num_mc_samples=48, seed=1)
    pred_ood = ens.rollout(ood_z, init_s, cmds, num_mc_samples=48, seed=1)
    assert pred_ood.peak_epistemic_uncertainty > 3.0 * pred_id.peak_epistemic_uncertainty


def test_world_model_training_convergence_and_counterfactual_ranking() -> None:
    torch.manual_seed(13)
    trajs = _build_synthetic_dataset(num_episodes=30, horizon=12, latent_dim=4, seed=13)
    train_t, val_t, test_t = split_trajectories(trajs, train_frac=0.7, val_frac=0.15, seed=13)

    ens = NinoWorldEnsemble(
        latent_dim=4,
        ensemble_size=3,
        hidden_dim=64,
        dynamics=NominalClosedLoopDynamics(tau_v=0.18, tau_w=0.15, dt_s=0.10),
    )

    with torch.no_grad():
        z_va = torch.as_tensor(np.concatenate([t.latent_z for t in val_t], axis=0))
        s_va = torch.as_tensor(np.concatenate([t.states[:-1] for t in val_t], axis=0))
        c_va = torch.as_tensor(np.concatenate([t.cmds for t in val_t], axis=0))
        sn_va = torch.as_tensor(np.concatenate([t.states[1:] for t in val_t], axis=0))
        init_means, _, _ = ens.predict_step(z_va, s_va, c_va)
        untrained_rmse = float(torch.sqrt(torch.mean((init_means.mean(dim=0) - sn_va).pow(2))).item())

    metrics = train_world_model(
        ens,
        train_t,
        val_t,
        epochs=55,
        batch_size=64,
        lr=4e-3,
        multistep_horizon=4,
        seed=13,
    )
    assert metrics["val_1step_rmse"] < 0.35 * untrained_rmse
    assert metrics["val_multistep_rmse"] < 0.40 * untrained_rmse
    assert 0.55 <= metrics["val_coverage_90"] <= 1.0

    rng = np.random.default_rng(101)
    pairs: list[CounterfactualPair] = []
    for i in range(16):
        roughness = float(0.25 + 0.07 * i)
        z = np.array([roughness, 0.0, 0.0, 0.0], dtype=np.float32)
        s0 = np.array([0.25, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)
        v_fast = float(rng.uniform(0.30, 0.38))
        v_slow = float(rng.uniform(0.08, 0.18))
        if i % 2 == 0:
            cmd_a = np.tile([v_fast, 0.0], (5, 1)).astype(np.float32)
            cmd_b = np.tile([v_slow, 0.0], (5, 1)).astype(np.float32)
        else:
            cmd_a = np.tile([v_slow, 0.0], (5, 1)).astype(np.float32)
            cmd_b = np.tile([v_fast, 0.0], (5, 1)).astype(np.float32)

        gt_a, st_a = [], []
        gt_b, st_b = [], []
        cur_a, cur_b = s0.copy(), s0.copy()
        for h in range(5):
            cur_a, sa = _synthetic_step(z, cur_a, cmd_a[h], rng, noise_scale=0.0)
            cur_b, sb = _synthetic_step(z, cur_b, cmd_b[h], rng, noise_scale=0.0)
            gt_a.append(cur_a)
            st_a.append(sa)
            gt_b.append(cur_b)
            st_b.append(sb)
        pairs.append(
            CounterfactualPair(
                latent_z=z,
                init_state=s0,
                cmd_seq_a=cmd_a,
                cmd_seq_b=cmd_b,
                gt_states_a=np.stack(gt_a, axis=0),
                gt_states_b=np.stack(gt_b, axis=0),
                gt_stalled_a=np.asarray(st_a, dtype=np.float32),
                gt_stalled_b=np.asarray(st_b, dtype=np.float32),
            )
        )

    cf_metrics = evaluate_counterfactual_accuracy(ens, pairs, num_mc_samples=32, seed=5)
    assert cf_metrics["spearman_correlation"] > 0.75
    assert cf_metrics["pairwise_ranking_accuracy"] >= 0.85


def test_empirical_cvar_ordering_and_exact_tail() -> None:
    costs = np.array([float(i) for i in range(1, 101)], dtype=np.float64)
    mean_c = float(np.mean(costs))
    cvar_50 = compute_cvar(costs, alpha=0.50)
    cvar_90 = compute_cvar(costs, alpha=0.90)
    assert cvar_90 >= cvar_50 >= mean_c
    assert cvar_90 == pytest.approx(95.5, abs=1e-9)
    assert cvar_50 == pytest.approx(75.5, abs=1e-9)

    skewed = np.concatenate([np.zeros(60), np.array([10.0, 20.0, 30.0, 40.0])])
    assert compute_cvar(skewed, alpha=0.90) > compute_cvar(skewed, alpha=0.50) > float(np.mean(skewed))


class _ScriptedWorldModel:
    def __init__(
        self,
        *,
        roughness: float = 0.0,
        epistemic_std: float = 0.05,
        fail: bool = False,
        emit_nan: bool = False,
    ) -> None:
        self.roughness = roughness
        self.epistemic_std = epistemic_std
        self.fail = fail
        self.emit_nan = emit_nan

    def rollout(
        self,
        latent_z: np.ndarray,
        init_state: np.ndarray,
        cmd_seq: tuple[tuple[float, float], ...],
        *,
        num_mc_samples: int = 64,
        seed: int | None = None,
    ) -> WorldModelPrediction:
        if self.fail:
            raise RuntimeError("world model inference fault")
        h = len(cmd_seq)
        k = num_mc_samples
        mean_seq = np.zeros((h, 7), dtype=np.float32)
        aleatoric = np.full((h, 7), 0.001, dtype=np.float32)
        epistemic = np.full((h, 7), (self.epistemic_std**2) / 7.0, dtype=np.float32)
        stall_seq = np.zeros((h,), dtype=np.float32)
        mc = np.zeros((k, h, 7), dtype=np.float32)
        mc_stall = np.zeros((k, h), dtype=np.float32)

        rng = np.random.default_rng(0 if seed is None else seed)
        for step, (v_cmd, yaw_cmd) in enumerate(cmd_seq):
            impact = self.roughness * (v_cmd / 0.35) ** 2 * 5.0
            pitch_r = self.roughness * (v_cmd / 0.35) ** 2 * 1.2
            mean_seq[step] = [v_cmd, yaw_cmd, 0.0, pitch_r, 0.5 * pitch_r, impact, 0.3 * v_cmd]
            stall_seq[step] = min(0.9, 0.05 * self.roughness * (v_cmd / 0.35))
            mc[:, step, :] = mean_seq[step] + rng.normal(0.0, 0.02, size=(k, 7))
            mc_stall[:, step] = stall_seq[step]

        if self.emit_nan:
            mean_seq[0, 0] = float("nan")

        return WorldModelPrediction(
            mean_seq=mean_seq,
            aleatoric_var_seq=aleatoric,
            epistemic_var_seq=epistemic,
            stall_prob_seq=stall_seq,
            mc_trajectories=mc,
            mc_stall_probs=mc_stall,
        )


def test_governor_arch_a_vs_arch_c_and_fallbacks() -> None:
    env = OperatingEnvelope()
    live = ProjectionState(baseline_wheel_m_s=(0.30, 0.30), final_wheel_m_s=(0.30, 0.30))
    live_copy = copy.deepcopy(live.to_dict())
    health = Health(True, False, False, 0.01, 0.01, 0.02, 10)
    z = np.zeros(4, dtype=np.float32)
    s0 = np.array([0.30, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)

    gov_calm = PredictiveReferenceGovernor(
        _ScriptedWorldModel(roughness=0.0),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48),
    )
    dec_calm = gov_calm.select(z, s0, (0.35, 0.0), live, health, prev_requested_alpha=1.0, rl_alpha=None, seed=1)
    assert not dec_calm.fallback_used
    assert dec_calm.selected_profile == "nominal"
    assert live.to_dict() == live_copy

    gov_rough = PredictiveReferenceGovernor(
        _ScriptedWorldModel(roughness=2.5),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48, max_cvar_cost=3.0),
    )
    dec_rough = gov_rough.select(z, s0, (0.35, 0.0), live, health, prev_requested_alpha=1.0, rl_alpha=None, seed=1)
    assert not dec_rough.fallback_used
    assert dec_rough.requested_alpha < 0.70

    gov_arch_c = PredictiveReferenceGovernor(
        _ScriptedWorldModel(roughness=0.0),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48, lambda_action=10.0, progress_weight=0.5),
    )
    dec_c = gov_arch_c.select(z, s0, (0.35, 0.0), live, health, prev_requested_alpha=0.72, rl_alpha=0.72, seed=1)
    assert not dec_c.fallback_used
    assert dec_c.selected_profile == "rl_proposal"
    assert dec_c.requested_alpha == pytest.approx(0.72)

    dec_c_unsafe = gov_rough.select(z, s0, (0.35, 0.0), live, health, prev_requested_alpha=1.0, rl_alpha=1.0, seed=1)
    assert not dec_c_unsafe.fallback_used
    assert dec_c_unsafe.selected_profile != "rl_proposal"
    rl_risk = next(r for r in dec_c_unsafe.all_risks if r.candidate_name == "rl_proposal")
    assert not rl_risk.acceptable
    assert "cvar_ceiling_exceeded" in rl_risk.rejection_reasons

    gov_ood = PredictiveReferenceGovernor(
        _ScriptedWorldModel(roughness=0.5, epistemic_std=2.5),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48, max_epistemic_uncertainty=1.5, fallback_mode="controlled_crawl"),
    )
    dec_ood = gov_ood.select(z, s0, (0.35, 0.0), live, health, seed=1)
    assert dec_ood.fallback_used
    assert dec_ood.fallback_reason == "no_acceptable_candidate"
    assert dec_ood.selected_profile == "controlled_crawl"
    assert dec_ood.requested_alpha == pytest.approx(env.min_alpha)

    gov_err = PredictiveReferenceGovernor(
        _ScriptedWorldModel(fail=True),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48, fallback_mode="controlled_stop"),
    )
    dec_err = gov_err.select(z, s0, (0.35, 0.0), live, health, seed=1)
    assert dec_err.fallback_used
    assert dec_err.fallback_reason == "world_model_failure"
    assert dec_err.selected_profile == "controlled_stop"
    assert math.isfinite(dec_err.accepted_v_m_s)

    gov_nan = PredictiveReferenceGovernor(
        _ScriptedWorldModel(emit_nan=True),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=48, fallback_mode="controlled_stop"),
    )
    dec_nan = gov_nan.select(z, s0, (0.35, 0.0), live, health, seed=1)
    assert dec_nan.fallback_used
    assert dec_nan.fallback_reason == "world_model_failure"
    assert live.to_dict() == live_copy


def test_reward_anti_exploit_invariants() -> None:
    reward = NinoAIReward(RewardConfig())

    st_nom = reward.reset()
    nom_total = 0.0
    for i in range(1, 11):
        res = reward.compute(
            st_nom,
            RewardStepInput(
                dt_s=0.1,
                progress_m=0.03 * i,
                actual_v_m_s=0.30,
                nominal_mission_v_m_s=0.30,
                accepted_v_m_s=0.30,
                requested_alpha=1.0,
                cross_track_m=0.0,
                heading_error_rad=0.0,
                vertical_accel_m_s2=0.0,
                pitch_rad=0.0,
                pitch_rate_rad_s=0.0,
                roll_rad=0.0,
                roll_rate_rad_s=0.0,
            ),
        )
        st_nom = res.next_state
        nom_total += res.total

    st_stall = reward.reset()
    stall_total = 0.0
    for _ in range(10):
        res = reward.compute(
            st_stall,
            RewardStepInput(
                dt_s=0.1,
                progress_m=0.0,
                actual_v_m_s=0.0,
                nominal_mission_v_m_s=0.30,
                accepted_v_m_s=0.0,
                requested_alpha=0.25,
                cross_track_m=0.0,
                heading_error_rad=0.0,
                vertical_accel_m_s2=0.0,
                pitch_rad=0.0,
                pitch_rate_rad_s=0.0,
                roll_rad=0.0,
                roll_rate_rad_s=0.0,
                stalled=True,
            ),
        )
        st_stall = res.next_state
        stall_total += res.total
    assert stall_total < 0.0
    assert nom_total > stall_total

    st_crawl = reward.reset()
    crawl_total = 0.0
    for i in range(1, 11):
        res = reward.compute(
            st_crawl,
            RewardStepInput(
                dt_s=0.1,
                progress_m=0.0075 * i,
                actual_v_m_s=0.075,
                nominal_mission_v_m_s=0.30,
                accepted_v_m_s=0.075,
                requested_alpha=0.25,
                cross_track_m=0.0,
                heading_error_rad=0.0,
                vertical_accel_m_s2=0.0,
                pitch_rad=0.0,
                pitch_rate_rad_s=0.0,
                roll_rad=0.0,
                roll_rate_rad_s=0.0,
            ),
        )
        st_crawl = res.next_state
        crawl_total += res.total
    assert nom_total > crawl_total
    assert res.terms["speed_tracking"] < 0.0

    st_osc = reward.reset()
    res_fwd = reward.compute(
        st_osc,
        RewardStepInput(
            dt_s=0.1,
            progress_m=0.50,
            actual_v_m_s=0.30,
            nominal_mission_v_m_s=0.30,
            accepted_v_m_s=0.30,
            requested_alpha=1.0,
            cross_track_m=0.0,
            heading_error_rad=0.0,
            vertical_accel_m_s2=0.0,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
        ),
    )
    res_back = reward.compute(
        res_fwd.next_state,
        RewardStepInput(
            dt_s=0.1,
            progress_m=0.20,
            actual_v_m_s=0.0,
            nominal_mission_v_m_s=0.30,
            accepted_v_m_s=0.0,
            requested_alpha=1.0,
            cross_track_m=0.0,
            heading_error_rad=0.0,
            vertical_accel_m_s2=0.0,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
        ),
    )
    res_repeat = reward.compute(
        res_back.next_state,
        RewardStepInput(
            dt_s=0.1,
            progress_m=0.50,
            actual_v_m_s=0.30,
            nominal_mission_v_m_s=0.30,
            accepted_v_m_s=0.30,
            requested_alpha=1.0,
            cross_track_m=0.0,
            heading_error_rad=0.0,
            vertical_accel_m_s2=0.0,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
        ),
    )
    assert res_fwd.terms["progress"] > 0.0
    assert res_back.terms["progress"] == 0.0
    assert res_repeat.terms["progress"] == 0.0

    flat = reward.compute(
        reward.reset(),
        RewardStepInput(
            dt_s=0.1,
            progress_m=0.03,
            actual_v_m_s=0.30,
            nominal_mission_v_m_s=0.30,
            accepted_v_m_s=0.30,
            requested_alpha=1.0,
            cross_track_m=0.0,
            heading_error_rad=0.0,
            vertical_accel_m_s2=0.0,
            pitch_rad=0.0,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
            road_pitch_rad=0.0,
        ),
    )
    ramp = reward.compute(
        reward.reset(),
        RewardStepInput(
            dt_s=0.1,
            progress_m=0.03,
            actual_v_m_s=0.30,
            nominal_mission_v_m_s=0.30,
            accepted_v_m_s=0.30,
            requested_alpha=1.0,
            cross_track_m=0.0,
            heading_error_rad=0.0,
            vertical_accel_m_s2=0.0,
            pitch_rad=0.22,
            pitch_rate_rad_s=0.0,
            roll_rad=0.0,
            roll_rate_rad_s=0.0,
            road_pitch_rad=0.22,
        ),
    )
    assert ramp.total == pytest.approx(flat.total, abs=1e-12)
    assert ramp.terms["road_relative_pitch"] == pytest.approx(0.0)


def test_safety_supervisor_fail_closed_triggers_and_slope_hold() -> None:
    env = OperatingEnvelope()
    sup = SafetySupervisor(env)

    ok = sup.evaluate(_healthy_snapshot(), 0.25, 0.0)
    assert ok.safe
    assert ok.action is SafetyAction.ALLOW
    assert ok.command_v_m_s == pytest.approx(0.25)

    v_nan = sup.evaluate(_healthy_snapshot(roll_rad=float("nan")), 0.25, 0.0)
    assert not v_nan.safe
    assert "nonfinite_sensor" in v_nan.reasons
    assert v_nan.command_v_m_s == 0.0

    v_estop = sup.evaluate(_healthy_snapshot(emergency_stop=True), 0.25, 0.0)
    assert not v_estop.safe
    assert v_estop.action is SafetyAction.EMERGENCY_STOP
    assert "emergency_stop" in v_estop.reasons

    v_perm = sup.evaluate(_healthy_snapshot(permission=False), 0.25, 0.0)
    assert not v_perm.safe
    assert "no_operator_permission" in v_perm.reasons

    v_fault = sup.evaluate(_healthy_snapshot(fault=True), 0.25, 0.0)
    assert not v_fault.safe
    assert "system_fault" in v_fault.reasons

    v_nan_cmd = sup.evaluate(_healthy_snapshot(), float("nan"), 0.0)
    assert not v_nan_cmd.safe
    assert "nonfinite_command" in v_nan_cmd.reasons

    v_stale = sup.evaluate(_healthy_snapshot(imu_age_s=0.10), 0.25, 0.0)
    assert not v_stale.safe
    assert v_stale.action is SafetyAction.CONTROLLED_STOP
    assert "stale_sensor_or_command" in v_stale.reasons

    v_tilt = sup.evaluate(_healthy_snapshot(roll_rad=0.50), 0.25, 0.0)
    assert not v_tilt.safe
    assert "excessive_inclination" in v_tilt.reasons

    v_bounds = sup.evaluate(_healthy_snapshot(), 0.50, 0.0)
    assert not v_bounds.safe
    assert "command_out_of_bounds" in v_bounds.reasons

    v_epi = sup.evaluate(_healthy_snapshot(), 0.25, 0.0, epistemic_uncertainty=2.0)
    assert not v_epi.safe
    assert "excessive_epistemic_uncertainty" in v_epi.reasons

    v_dead = sup.evaluate(_healthy_snapshot(), 0.25, 0.0, inference_ms=65.0)
    assert not v_dead.safe
    assert "inference_deadline_miss" in v_dead.reasons

    v_startup = sup.evaluate(_healthy_snapshot(), 0.25, 0.0, history_ready=False)
    assert not v_startup.safe
    assert "history_not_ready" in v_startup.reasons

    v_slope = sup.evaluate(_healthy_snapshot(imu_age_s=0.10), 0.25, 0.0, road_pitch_rad=0.12)
    assert not v_slope.safe
    assert v_slope.action is SafetyAction.HOLD_BRAKE
    assert v_slope.slope_hold_active is True
    assert v_slope.command_v_m_s == 0.0

    sup.reset()
    stalled_snap = _healthy_snapshot(wheel_l_rad_s=0.0, wheel_r_rad_s=0.0, prev_accepted_v_m_s=0.25)
    verdict = None
    for step in range(12):
        verdict = sup.evaluate(stalled_snap, 0.25, 0.0, dt_s=0.10)
        if step < 11:
            assert verdict.safe
    assert verdict is not None
    assert not verdict.safe
    assert "prolonged_wheel_stall" in verdict.reasons


def test_terrain_memory_crud_staleness_and_confidence() -> None:
    store = TerrainMemoryStore(cell_size_m=0.25, num_direction_bins=8, max_age_s=100.0, min_samples_confident=3)

    q_empty = store.query(1.0, 2.0, 0.1, now_s=10.0)
    assert not q_empty.found
    assert q_empty.stale
    assert q_empty.confidence == 0.0

    e1 = store.record(
        1.05,
        2.05,
        0.10,
        timestamp_s=10.0,
        traversability_score=0.80,
        mean_vertical_impact_m_s2=0.5,
        recommended_alpha=0.85,
        epistemic_uncertainty=0.2,
        surface_tag="gravel",
    )
    assert len(store) == 1
    assert e1.sample_count == 1
    q1 = store.query(1.05, 2.05, 0.10, now_s=10.0)
    assert q1.found and not q1.stale

    e2 = store.record(
        1.10,
        2.10,
        0.12,
        timestamp_s=12.0,
        traversability_score=0.60,
        mean_vertical_impact_m_s2=1.5,
        recommended_alpha=0.65,
        epistemic_uncertainty=0.2,
    )
    assert len(store) == 1
    assert e2.sample_count == 2
    assert e2.traversability_score == pytest.approx(0.70)
    assert e2.recommended_alpha == pytest.approx(0.75)
    assert e2.surface_tag == "gravel"

    q2 = store.query(1.10, 2.10, 0.12, now_s=12.0)
    assert q2.confidence > q1.confidence

    q_opp_dir = store.query(1.10, 2.10, math.pi, now_s=12.0)
    assert not q_opp_dir.found

    q_stale = store.query(1.10, 2.10, 0.12, now_s=150.0)
    assert q_stale.found and q_stale.stale and q_stale.confidence == 0.0

    pruned = store.prune_stale(now_s=150.0)
    assert pruned == 1
    assert len(store) == 0

    store.put(e2)
    assert store.get(e2.cell_x, e2.cell_y, e2.direction_bin) == e2
    assert store.delete(e2.cell_x, e2.cell_y, e2.direction_bin) is True
    assert store.delete(e2.cell_x, e2.cell_y, e2.direction_bin) is False


def test_end_to_end_pipeline_integration() -> None:
    torch.manual_seed(21)
    env = OperatingEnvelope()
    buf = CausalHistoryBuffer(env, medium_len=6, multi_timescale=True, fast_len=6, slow_len=3, slow_stride=2)
    encoder = MultiTimescaleEncoder(latent_dim=16)
    encoder.eval()
    ensemble = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    ensemble.eval()
    governor = PredictiveReferenceGovernor(
        ensemble,
        envelope=env,
        config=GovernorConfig(horizon=4, num_mc_samples=32, max_cvar_cost=10.0, max_epistemic_uncertainty=5.0),
        preview_adapter=ProjectionPreviewAdapter(env, history_frames=buf.required_frames),
        terminal_value_fn=lambda _z, s_end: float(s_end[0]),
    )
    supervisor = SafetySupervisor(env)

    batch = None
    for i in range(buf.required_frames):
        snap = _healthy_snapshot(stamp_s=1.0 + 0.1 * i)
        batch = buf.push(snap)
    assert batch is not None and batch.ready

    with torch.no_grad():
        latent_z = encoder.encode_history_batch(batch).numpy()
    assert latent_z.shape == (16,)

    live = ProjectionState(baseline_wheel_m_s=(0.20, 0.20), final_wheel_m_s=(0.20, 0.20))
    live_before = copy.deepcopy(live.to_dict())
    health = Health(True, False, False, 0.01, 0.01, 0.02, batch.real_frames)
    pred_state = np.array([0.20, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)

    decision = governor.select(latent_z, pred_state, (0.25, 0.0), live, health, seed=9)
    assert live.to_dict() == live_before
    assert not decision.fallback_used

    verdict = supervisor.evaluate(
        _healthy_snapshot(stamp_s=2.0),
        decision.accepted_v_m_s,
        decision.accepted_yaw_rad_s,
        history_ready=batch.ready,
        epistemic_uncertainty=decision.epistemic_uncertainty,
        inference_ms=min(decision.inference_ms, env.max_inference_ms),
    )
    assert verdict.safe
    assert verdict.action is SafetyAction.ALLOW


def test_safety_supervisor_slope_fallback_and_nonfinite_road_pitch() -> None:
    env = OperatingEnvelope()
    sup = SafetySupervisor(env)

    slope_snap = _healthy_snapshot(imu_age_s=0.10, pitch_rad=0.12)
    v_default = sup.evaluate(slope_snap, 0.25, 0.0)
    assert not v_default.safe
    assert v_default.action is SafetyAction.HOLD_BRAKE
    assert v_default.slope_hold_active is True
    assert v_default.command_v_m_s == 0.0

    v_none = sup.evaluate(slope_snap, 0.25, 0.0, road_pitch_rad=None)
    assert not v_none.safe
    assert v_none.action is SafetyAction.HOLD_BRAKE
    assert v_none.slope_hold_active is True

    v_flat_override = sup.evaluate(slope_snap, 0.25, 0.0, road_pitch_rad=0.0)
    assert not v_flat_override.safe
    assert v_flat_override.action is SafetyAction.CONTROLLED_STOP
    assert v_flat_override.slope_hold_active is False

    v_nan_pitch = sup.evaluate(_healthy_snapshot(pitch_rad=0.0), 0.25, 0.0, road_pitch_rad=float("nan"))
    assert not v_nan_pitch.safe
    assert "nonfinite_diagnostic" in v_nan_pitch.reasons
    assert v_nan_pitch.command_v_m_s == 0.0

    v_inf_pitch = sup.evaluate(_healthy_snapshot(pitch_rad=0.0), 0.25, 0.0, road_pitch_rad=float("inf"))
    assert not v_inf_pitch.safe
    assert "nonfinite_diagnostic" in v_inf_pitch.reasons
    assert v_inf_pitch.command_v_m_s == 0.0


class _PartialFailWorldModel(_ScriptedWorldModel):
    def __init__(self, *, fail_on_call: int = 2, emit_nan_on_call: int | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.fail_on_call = fail_on_call
        self.emit_nan_on_call = emit_nan_on_call
        self._calls = 0

    def rollout(self, *args, **kwargs) -> WorldModelPrediction:
        self._calls += 1
        if self._calls == self.fail_on_call:
            raise RuntimeError("partial candidate world-model error")
        pred = super().rollout(*args, **kwargs)
        if self.emit_nan_on_call is not None and self._calls == self.emit_nan_on_call:
            bad_mean = pred.mean_seq.copy()
            bad_mean[0, 0] = float("nan")
            return WorldModelPrediction(
                mean_seq=bad_mean,
                aleatoric_var_seq=pred.aleatoric_var_seq,
                epistemic_var_seq=pred.epistemic_var_seq,
                stall_prob_seq=pred.stall_prob_seq,
                mc_trajectories=pred.mc_trajectories,
                mc_stall_probs=pred.mc_stall_probs,
            )
        return pred


def test_governor_partial_world_model_failure_not_masked_and_slow_cruise_candidate() -> None:
    env = OperatingEnvelope()
    live = ProjectionState(baseline_wheel_m_s=(0.30, 0.30), final_wheel_m_s=(0.30, 0.30))
    health = Health(True, False, False, 0.01, 0.01, 0.02, 10)
    z = np.zeros(4, dtype=np.float32)
    s0 = np.array([0.30, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)
    sup = SafetySupervisor(env)

    profiles = CandidateGenerator(env, horizon=5).generate((0.32, 0.0), ProjectionPreviewAdapter(env), live, health)
    names = [p.name for p in profiles]
    assert "slow_cruise" in names
    assert names.index("moderate_slowdown") < names.index("slow_cruise") < names.index("crawl")
    slow_prof = next(p for p in profiles if p.name == "slow_cruise")
    assert slow_prof.alphas == (0.45,) * 5

    gov_exc = PredictiveReferenceGovernor(
        _PartialFailWorldModel(roughness=0.0, epistemic_std=0.05, fail_on_call=2),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=32, fallback_mode="controlled_crawl"),
    )
    dec_exc = gov_exc.select(z, s0, (0.32, 0.0), live, health, seed=3)
    assert dec_exc.fallback_used is True
    assert dec_exc.fallback_reason == "world_model_failure"
    assert math.isinf(dec_exc.epistemic_uncertainty)

    verdict_exc = sup.evaluate(
        _healthy_snapshot(),
        dec_exc.accepted_v_m_s,
        dec_exc.accepted_yaw_rad_s,
        epistemic_uncertainty=dec_exc.epistemic_uncertainty,
    )
    assert not verdict_exc.safe
    assert verdict_exc.action is SafetyAction.CONTROLLED_STOP
    assert verdict_exc.command_v_m_s == 0.0

    gov_nan = PredictiveReferenceGovernor(
        _PartialFailWorldModel(roughness=0.0, epistemic_std=0.05, fail_on_call=999, emit_nan_on_call=3),  # type: ignore[arg-type]
        envelope=env,
        config=GovernorConfig(horizon=5, num_mc_samples=32, fallback_mode="controlled_crawl"),
    )
    dec_nan = gov_nan.select(z, s0, (0.32, 0.0), live, health, seed=3)
    assert dec_nan.fallback_used is True
    assert dec_nan.fallback_reason == "world_model_failure"
    assert math.isinf(dec_nan.epistemic_uncertainty)

    verdict_slope = sup.evaluate(
        _healthy_snapshot(pitch_rad=0.12),
        dec_nan.accepted_v_m_s,
        dec_nan.accepted_yaw_rad_s,
        epistemic_uncertainty=dec_nan.epistemic_uncertainty,
    )
    assert not verdict_slope.safe
    assert verdict_slope.action is SafetyAction.HOLD_BRAKE
    assert verdict_slope.command_v_m_s == 0.0


def test_evaluate_multistep_rollout_uses_frozen_initial_z() -> None:
    torch.manual_seed(29)
    ens = NinoWorldEnsemble(latent_dim=4, ensemble_size=3, hidden_dim=32)
    ens.eval()

    z0 = np.array([0.4, -0.2, 0.1, 0.3], dtype=np.float32)
    z_frozen = np.repeat(z0[None, :], 4, axis=0)
    z_future_shifted = z_frozen.copy()
    z_future_shifted[1:] = np.array([25.0, -30.0, 20.0, -15.0], dtype=np.float32)

    states = np.zeros((5, 7), dtype=np.float32)
    states[:, 0] = np.linspace(0.20, 0.28, 5, dtype=np.float32)
    cmds = np.tile(np.array([[0.28, 0.0]], dtype=np.float32), (4, 1))
    stalled = np.zeros(4, dtype=np.float32)

    traj_frozen = WorldModelTrajectory("ep_f", z_frozen, states, cmds, stalled)
    traj_shifted = WorldModelTrajectory("ep_s", z_future_shifted, states, cmds, stalled)

    m_frozen = evaluate_multistep_rollout(ens, [traj_frozen], horizon=4, num_mc_samples=16, seed=7)
    m_shifted = evaluate_multistep_rollout(ens, [traj_shifted], horizon=4, num_mc_samples=16, seed=7)
    assert m_shifted["multistep_rmse"] == pytest.approx(m_frozen["multistep_rmse"], abs=1e-6)
    assert m_shifted["multistep_coverage_90"] == pytest.approx(m_frozen["multistep_coverage_90"], abs=1e-6)
    assert m_shifted["1step_rmse"] != pytest.approx(m_frozen["1step_rmse"], abs=1e-3)


