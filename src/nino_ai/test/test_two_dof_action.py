from __future__ import annotations

from dataclasses import replace
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest
import torch

from nino_rl.recovery_v4_contract import Health, ProjectionState, project_slowdown

import nino_ai
from nino_ai.config_loader import (
    GazeboTaskConfig,
    NinoAIExperimentConfig,
    TrainingConfig,
    expected_policy_obs_dim,
    validate_experiment_config,
)
from nino_ai.contracts import (
    FEATURE_DIM,
    ActionSpec,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    apply_yaw_residual,
    contract_identity,
)
from nino_ai.export_npz import NumpyNinoAIActor, export_ninoai_actor_npz
from nino_ai.gazebo_trainer import (
    TrajectoryArchiveEpisode,
    _generate_dyna_rollout_episodes,
    _reencode_episode_for_sac,
    load_trajectory_archive,
    save_trajectory_archive,
)
from nino_ai.governor import (
    CandidateGenerator,
    GovernorConfig,
    PredictiveReferenceGovernor,
    ProjectionPreviewAdapter,
)
from nino_ai.history import CausalHistoryBuffer, GRUTemporalEncoder
from nino_ai.learning import (
    RecurrentSAC,
    RecurrentSACConfig,
    SequenceReplayBuffer,
    accepted_cmd_to_controls_action,
    action_to_controls,
    action_to_yaw_residual,
    controls_to_action,
    yaw_residual_to_action,
)
from nino_ai.reward import RewardConfig
from nino_ai.runtime import ControllerMode, NinoAIRuntime, profile_runtime_latency
from nino_ai.safety import SafetySupervisor
from nino_ai.world_model import (
    NinoWorldEnsemble,
    NominalClosedLoopDynamics,
    WorldModelTrajectory,
    train_world_model,
)

G = 9.80665


def _make_snapshot(
    *,
    stamp_s: float = 1.0,
    nominal_v_m_s: float = 0.28,
    nominal_yaw_rad_s: float = 0.05,
    wheel_l_rad_s: float = 4.2,
    wheel_r_rad_s: float = 4.5,
    prev_accepted_v_m_s: float = 0.28,
    prev_accepted_yaw_rad_s: float = 0.05,
) -> SensorSnapshot:
    return SensorSnapshot(
        stamp_s=stamp_s,
        receipt_s=stamp_s + 0.004,
        accel_xyz=(0.0, 0.0, G),
        gyro_xyz=(0.01, -0.01, nominal_yaw_rad_s),
        roll_rad=0.0,
        pitch_rad=0.0,
        wheel_l_rad_s=wheel_l_rad_s,
        wheel_r_rad_s=wheel_r_rad_s,
        nominal_v_m_s=nominal_v_m_s,
        nominal_yaw_rad_s=nominal_yaw_rad_s,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=prev_accepted_v_m_s,
        prev_accepted_yaw_rad_s=prev_accepted_yaw_rad_s,
        imu_age_s=0.01,
        wheel_age_s=0.01,
        command_age_s=0.02,
        motor_load_proxy=0.1,
    )


def test_action_spec_envelope_validation_and_contract_identity_compat() -> None:
    env_1d = OperatingEnvelope()
    env_1d_explicit = OperatingEnvelope(max_yaw_residual_rad_s=0.0)
    id_default = contract_identity(env_1d)
    id_explicit_zero = contract_identity(env_1d_explicit)
    assert id_default["sha256"] == id_explicit_zero["sha256"]
    assert "max_yaw_residual_rad_s" not in id_default["envelope"]

    env_2d = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    id_2d = contract_identity(env_2d)
    assert id_2d["sha256"] != id_default["sha256"]
    assert id_2d["envelope"]["max_yaw_residual_rad_s"] == pytest.approx(0.35)

    with pytest.raises(ValueError):
        OperatingEnvelope(max_yaw_residual_rad_s=-0.01)
    with pytest.raises(ValueError):
        OperatingEnvelope(max_yaw_residual_rad_s=float("nan"))
    with pytest.raises(ValueError):
        OperatingEnvelope(max_yaw_rad_s=0.55, max_yaw_residual_rad_s=0.60)

    spec_1d = ActionSpec.from_envelope(env_1d, action_dim=1)
    spec_2d = ActionSpec.from_envelope(env_2d, action_dim=2)
    assert spec_1d.action_dim == 1 and spec_1d.max_yaw_residual_rad_s == 0.0
    assert spec_2d.action_dim == 2 and spec_2d.max_yaw_residual_rad_s == pytest.approx(0.35)
    with pytest.raises(ValueError):
        ActionSpec(action_dim=3)
    with pytest.raises(ValueError):
        ActionSpec(min_alpha=0.9, max_alpha=0.5)

    effort_cfg = str(
        Path(__file__).resolve().parent.parent / "config" / "effort_drive_matched_075ms.yaml"
    )
    obs_dim = expected_policy_obs_dim(32)
    base_cfg = NinoAIExperimentConfig(
        envelope=env_1d,
        governor=GovernorConfig(),
        sac=RecurrentSACConfig(obs_dim=obs_dim, action_dim=2),
        reward=RewardConfig(),
        gazebo=GazeboTaskConfig(cruise_m_s=0.35, effort_drive_config=effort_cfg),
        training=TrainingConfig(),
    )
    with pytest.raises(ValueError, match="max_yaw_residual_rad_s"):
        validate_experiment_config(base_cfg)

    valid_2d_cfg = NinoAIExperimentConfig(
        envelope=env_2d,
        governor=GovernorConfig(),
        sac=RecurrentSACConfig(obs_dim=obs_dim, action_dim=2),
        reward=RewardConfig(),
        gazebo=GazeboTaskConfig(cruise_m_s=0.35, effort_drive_config=effort_cfg),
        training=TrainingConfig(),
    )
    validated = validate_experiment_config(valid_2d_cfg)
    assert validated.contract["sha256"] == id_2d["sha256"]

    bad_dim_cfg = NinoAIExperimentConfig(
        envelope=env_2d,
        governor=GovernorConfig(),
        sac=RecurrentSACConfig(obs_dim=obs_dim, action_dim=3),
        reward=RewardConfig(),
        gazebo=GazeboTaskConfig(cruise_m_s=0.35, effort_drive_config=effort_cfg),
        training=TrainingConfig(),
    )
    with pytest.raises(ValueError, match="action_dim"):
        validate_experiment_config(bad_dim_cfg)

    assert nino_ai.ActionSpec is ActionSpec
    assert nino_ai.apply_yaw_residual is apply_yaw_residual


def test_two_dof_conversion_helpers_and_safety_projection_bounds() -> None:
    env = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    assert action_to_yaw_residual(1.0, env) == pytest.approx(0.35)
    assert action_to_yaw_residual(-1.0, env) == pytest.approx(-0.35)
    assert yaw_residual_to_action(0.35, env) == pytest.approx(1.0)
    assert yaw_residual_to_action(0.175, env) == pytest.approx(0.5)
    assert yaw_residual_to_action(0.2, OperatingEnvelope(max_yaw_residual_rad_s=0.0)) == 0.0

    alpha, yr = action_to_controls(np.array([0.0, -0.5], dtype=np.float32), env)
    assert alpha == pytest.approx(0.625)
    assert yr == pytest.approx(-0.175)
    roundtrip = controls_to_action(alpha, yr, env, action_dim=2)
    np.testing.assert_allclose(roundtrip, np.array([0.0, -0.5], dtype=np.float32), atol=1e-6)

    acc_act = accepted_cmd_to_controls_action((0.25, 0.25), (0.40, 0.075), env, action_dim=2)
    assert acc_act.shape == (2,)
    assert acc_act[1] == pytest.approx(0.5, abs=1e-6)

    adapter = ProjectionPreviewAdapter(env, history_frames=5)
    supervisor = SafetySupervisor(env)
    health = Health(True, False, False, 0.01, 0.01, 0.02, 10)
    settings = env.to_slowdown_settings(history_frames=5)

    extreme_cases = [
        ((0.40, 0.45), -1.0, 5.0),
        ((0.40, -0.45), 1.0, -5.0),
        ((0.38, 0.50), 0.25, 0.35),
        ((0.15, 0.0), 0.50, 0.35),
        ((0.05, 0.0), 1.0, 0.35),
        ((0.60, 0.80), 1.0, 0.35),
    ]
    for nom_cmd, alpha_in, yaw_res_in in extreme_cases:
        shifted = apply_yaw_residual(nom_cmd, yaw_res_in, env)
        assert abs(shifted[1]) <= env.max_yaw_rad_s + 1e-12
        proj_nom = adapter.clamp_nominal_for_projection(shifted)
        state = ProjectionState(baseline_wheel_m_s=(0.20, 0.20), final_wheel_m_s=(0.20, 0.20))
        proj_act = adapter.alpha_to_action(max(env.min_alpha, min(env.max_alpha, alpha_in)), proj_nom[0])
        res = project_slowdown(settings, state, proj_nom, proj_act, env.control_dt_s, health)
        v_out, yaw_out = res.final_body_reference
        wheel_peak = v_out + abs(yaw_out) * env.wheel_track_m * 0.5
        assert 0.0 <= v_out <= env.max_forward_m_s + 1e-9
        assert abs(yaw_out) <= env.max_yaw_rad_s + 1e-9
        assert wheel_peak <= env.wheel_speed_m_s + 1e-9

        verdict = supervisor.evaluate(_make_snapshot(nominal_v_m_s=0.30, nominal_yaw_rad_s=0.0), v_out, yaw_out)
        assert verdict.command_v_m_s <= env.max_forward_m_s + 1e-9
        assert abs(verdict.command_yaw_rad_s) <= env.max_yaw_rad_s + 1e-9
        assert (verdict.command_v_m_s + abs(verdict.command_yaw_rad_s) * env.wheel_track_m * 0.5) <= env.wheel_speed_m_s + 1e-9


def test_recurrent_sac_2d_forward_replay_update_and_checkpoint_roundtrip(tmp_path: Path) -> None:
    torch.manual_seed(17)
    env = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    cid = contract_identity(env)
    cfg = RecurrentSACConfig(
        obs_dim=14,
        action_dim=2,
        hidden_dim=24,
        mlp_dim=24,
        seq_len=4,
        burn_in=2,
        batch_size=4,
    )
    assert cfg.target_entropy == pytest.approx(-2.0)

    agent = RecurrentSAC(cfg, contract_sha256=cid["sha256"], envelope=env, seed=17)
    obs_seq = torch.randn(3, 5, 14)
    prev_seq = torch.zeros(3, 5, 2)
    act_seq, logp_seq, _ = agent.actor.act(obs_seq, prev_seq, deterministic=False)
    assert act_seq.shape == (3, 5, 2)
    assert logp_seq.shape == (3, 5, 1)
    assert torch.all(act_seq >= -1.0) and torch.all(act_seq <= 1.0)

    buf = SequenceReplayBuffer(obs_dim=14, action_dim=2, max_episodes=8, envelope=env, seed=17)
    for ep_idx in range(4):
        trs: list[ReplayTransition] = []
        for t in range(7):
            is_last = t == 6
            tr = ReplayTransition(
                episode_id=f"ep2d_{ep_idx}",
                step_index=t,
                stamp_s=0.1 * t,
                features=np.zeros(FEATURE_DIM, dtype=np.float32),
                pred_state=np.zeros(7, dtype=np.float32),
                accepted_cmd=(0.24, 0.12),
                next_pred_state=np.zeros(7, dtype=np.float32),
                stalled=False,
                reward=0.2,
                done=is_last,
                requested_alpha=0.8,
                nominal_cmd=(0.30, 0.02),
                obs=np.full(14, 0.1 * ep_idx + 0.01 * t, dtype=np.float32),
                next_obs=np.full(14, 0.1 * ep_idx + 0.01 * (t + 1), dtype=np.float32),
                terminated=is_last,
                truncated=False,
                requested_yaw_residual_rad_s=0.15 if t % 2 == 0 else -0.10,
            )
            trs.append(tr)
        buf.add_episode(trs)
        agent.replay_buffer.add_episode(trs)

    sampled = buf.sample(batch_size=4, seq_len=4, burn_in=2)
    assert sampled.replay_action_seq.shape == (4, 6, 2)
    assert sampled.accepted_action_seq.shape == (4, 6, 2)

    diag = agent.update()
    assert all(math.isfinite(v) for v in diag.values())

    ckpt_path = tmp_path / "sac_2d.pt"
    agent.save_checkpoint(ckpt_path, cid)
    reloaded = RecurrentSAC.load_checkpoint(ckpt_path, expected_contract_sha256=cid["sha256"])
    assert reloaded.config.action_dim == 2
    assert reloaded.envelope.max_yaw_residual_rad_s == pytest.approx(0.35)

    obs_1 = np.random.default_rng(3).normal(size=14).astype(np.float32)
    prev_1 = np.array([0.2, -0.3], dtype=np.float32)
    a1, _, _ = agent.select_action(obs_1, prev_1, deterministic=True)
    a2, _, _ = reloaded.select_action(obs_1, prev_1, deterministic=True)
    assert a1.shape == (2,)
    np.testing.assert_allclose(a1, a2, atol=1e-6)


def test_two_dof_governor_candidates_and_cvar_yaw_residual_filtering() -> None:
    env = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    adapter = ProjectionPreviewAdapter(env, history_frames=5)
    gen = CandidateGenerator(env, horizon=5)
    live = ProjectionState(baseline_wheel_m_s=(0.25, 0.25), final_wheel_m_s=(0.25, 0.25))
    health = Health(True, False, False, 0.01, 0.01, 0.02, 10)

    cands = gen.generate(
        (0.30, 0.05),
        adapter,
        live,
        health,
        prev_requested_alpha=0.85,
        rl_alpha=0.85,
        rl_yaw_residual=0.20,
    )
    names = [c.name for c in cands]
    assert "rl_proposal" in names
    assert "rl_no_yaw_res" in names
    rl_prop = next(c for c in cands if c.name == "rl_proposal")
    rl_zero = next(c for c in cands if c.name == "rl_no_yaw_res")
    assert rl_prop.yaw_residuals == pytest.approx((0.20,) * 5)
    assert rl_zero.yaw_residuals == pytest.approx((0.0,) * 5)
    assert rl_prop.requested_cmds[0][1] == pytest.approx(0.25)
    assert rl_zero.requested_cmds[0][1] == pytest.approx(0.05)

    torch.manual_seed(9)
    rng = np.random.default_rng(9)
    trajs: list[WorldModelTrajectory] = []
    for ep in range(36):
        z_ep = np.zeros(4, dtype=np.float32)
        zs = np.repeat(z_ep[None, :], 8, axis=0)
        states = np.zeros((9, 7), dtype=np.float32)
        states[0, 0] = 0.25
        cmds = np.zeros((8, 2), dtype=np.float32)
        stalled = np.zeros(8, dtype=np.float32)
        for t in range(8):
            v_c = float(rng.uniform(0.15, 0.35))
            w_c = float(rng.uniform(-0.35, 0.35)) if ep % 2 == 0 else 0.0
            cmds[t] = (v_c, w_c)
            yaw_norm = w_c / 0.35
            states[t + 1] = np.array(
                [
                    v_c,
                    w_c,
                    0.22 * yaw_norm,
                    1.2 * (yaw_norm**2),
                    1.2 * (yaw_norm**2),
                    4.5 * (yaw_norm**2),
                    0.1,
                ],
                dtype=np.float32,
            )
        trajs.append(WorldModelTrajectory(f"wm_{ep}", zs, states, cmds, stalled))

    wm = NinoWorldEnsemble(
        latent_dim=4,
        ensemble_size=3,
        hidden_dim=48,
        dynamics=NominalClosedLoopDynamics(tau_v=0.10, tau_w=0.10, dt_s=0.10),
    )
    train_world_model(wm, trajs[:28], trajs[28:], epochs=45, batch_size=64, lr=4e-3, multistep_horizon=2, seed=9)
    wm.eval()

    z0 = np.zeros(4, dtype=np.float32)
    s0 = np.array([0.25, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1], dtype=np.float32)
    pred_zero = wm.rollout(z0, s0, [(0.252, 0.0)] * 5, num_mc_samples=32, seed=11)
    pred_yaw = wm.rollout(z0, s0, [(0.252, 0.35)] * 5, num_mc_samples=32, seed=11)
    assert float(np.max(np.abs(pred_yaw.mean_seq[:, 2]))) > float(np.max(np.abs(pred_zero.mean_seq[:, 2]))) + 0.05

    gov_risky_yaw = PredictiveReferenceGovernor(
        wm,
        envelope=env,
        config=GovernorConfig(
            horizon=5,
            num_mc_samples=32,
            lambda_action=25.0,
            lambda_risk=2.0,
            max_cvar_cost=3.5,
            max_epistemic_uncertainty=2.0,
            progress_weight=0.5,
        ),
    )
    dec_filtered = gov_risky_yaw.select(
        z0,
        s0,
        (0.28, 0.0),
        live,
        health,
        prev_requested_alpha=0.90,
        rl_alpha=0.90,
        rl_yaw_residual=0.35,
        seed=11,
    )
    assert not dec_filtered.fallback_used
    assert dec_filtered.selected_profile == "rl_no_yaw_res"
    assert dec_filtered.requested_alpha == pytest.approx(0.90)
    assert dec_filtered.requested_yaw_residual_rad_s == pytest.approx(0.0)
    assert dec_filtered.rl_yaw_residual_rad_s == pytest.approx(0.35)
    rl_prop_risk = next(r for r in dec_filtered.all_risks if r.candidate_name == "rl_proposal")
    assert not rl_prop_risk.acceptable
    assert "cvar_ceiling_exceeded" in rl_prop_risk.rejection_reasons

    gov_calm = PredictiveReferenceGovernor(
        wm,
        envelope=env,
        config=GovernorConfig(
            horizon=5,
            num_mc_samples=32,
            lambda_action=10.0,
            lambda_risk=0.01,
            max_cvar_cost=50.0,
            max_epistemic_uncertainty=5.0,
            progress_weight=0.2,
        ),
    )
    dec_accepted = gov_calm.select(
        z0,
        s0,
        (0.28, 0.0),
        live,
        health,
        prev_requested_alpha=0.90,
        rl_alpha=0.90,
        rl_yaw_residual=0.25,
        seed=11,
    )
    assert dec_accepted.selected_profile == "rl_proposal"
    assert dec_accepted.requested_yaw_residual_rad_s == pytest.approx(0.25)


def test_runtime_2d_replay_dyna_reencode_npz_parity_and_latency(tmp_path: Path) -> None:
    torch.manual_seed(23)
    env = OperatingEnvelope(max_yaw_residual_rad_s=0.35)
    ident = contract_identity(env)
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    world_model = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    sac = RecurrentSAC(
        RecurrentSACConfig(obs_dim=obs_dim, action_dim=2, hidden_dim=32, mlp_dim=32, seq_len=4, burn_in=2, batch_size=2),
        contract_sha256=ident["sha256"],
        envelope=env,
        seed=23,
    )
    gov_cfg = GovernorConfig(horizon=5, num_mc_samples=32, max_cvar_cost=50.0, max_epistemic_uncertainty=5.0)

    for mode in (ControllerMode.RECURRENT_SAC, ControllerMode.RMBRL_RG):
        rt = NinoAIRuntime(
            envelope=env,
            mode=mode,
            history_buffer=CausalHistoryBuffer(env, medium_len=5),
            temporal_encoder=encoder,
            world_model=world_model if mode == ControllerMode.RMBRL_RG else None,
            sac_policy=sac,
            governor_config=gov_cfg,
        )
        traces = []
        for i in range(9):
            snap = _make_snapshot(
                stamp_s=1.0 + 0.1 * i,
                nominal_v_m_s=0.0 if i < 4 else 0.28,
                nominal_yaw_rad_s=0.0 if i < 4 else 0.05,
                wheel_l_rad_s=0.0 if i < 4 else 4.2,
                wheel_r_rad_s=0.0 if i < 4 else 4.5,
            )
            traces.append(rt.step(snap, deterministic=True, seed=5 + i))
        active = [t for t in traces if t.history_ready]
        assert len(active) >= 4
        for tr in active:
            assert tr.safety_verdict.safe
            assert tr.rl_requested_yaw_residual_rad_s is not None
            assert tr.nominal_cmd == pytest.approx((0.28, 0.05))
            if mode == ControllerMode.RMBRL_RG:
                assert tr.governor_decision is not None
                assert tr.governor_decision.rl_yaw_residual_rad_s is not None

        tr_built = rt.build_replay_transition(
            episode_id=f"rt_{mode.value}",
            step_index=0,
            trace=active[0],
            next_obs=active[1].policy_obs,  # type: ignore[arg-type]
            next_pred_state=active[1].pred_state,  # type: ignore[arg-type]
            reward=0.5,
            terminated=False,
            truncated=False,
            stalled=False,
        )
        assert tr_built.requested_action is not None and tr_built.requested_action.shape == (2,)
        assert tr_built.accepted_action is not None and tr_built.accepted_action.shape == (2,)
        assert tr_built.nominal_cmd == pytest.approx((0.28, 0.05))

    rt_rmbrl = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
        temporal_encoder=encoder,
        world_model=world_model,
        sac_policy=sac,
        governor_config=gov_cfg,
    )
    ep_trs = []
    for i in range(10):
        snap = _make_snapshot(
            stamp_s=2.0 + 0.1 * i,
            nominal_v_m_s=0.0 if i < 4 else 0.28,
            nominal_yaw_rad_s=0.0 if i < 4 else 0.05,
        )
        tr_step = rt_rmbrl.step(snap, deterministic=True, seed=10 + i)
        if tr_step.history_ready and tr_step.policy_obs is not None and tr_step.pred_state is not None:
            ep_trs.append(
                replace(
                    rt_rmbrl.build_replay_transition(
                        episode_id="arc_2d",
                        step_index=len(ep_trs),
                        trace=tr_step,
                        next_obs=tr_step.policy_obs,
                        next_pred_state=tr_step.pred_state,
                        reward=0.4,
                        terminated=False,
                        truncated=(i == 9),
                        stalled=False,
                    ),
                    requested_yaw_residual_rad_s=0.18,
                    requested_action=controls_to_action(tr_step.requested_alpha, 0.18, env, action_dim=2),
                )
            )

    arc_ep = TrajectoryArchiveEpisode(
        episode_id="arc_2d",
        world_key="long_hall",
        split="train",
        schedule_kind="B8",
        transitions=tuple(ep_trs),
        metrics={"mission_pass": True},
    )
    arc_path = tmp_path / "traj_2d.npz"
    save_trajectory_archive([arc_ep], arc_path)
    loaded_eps = load_trajectory_archive(arc_path)
    assert len(loaded_eps) == 1
    assert loaded_eps[0].transitions[0].requested_yaw_residual_rad_s == pytest.approx(0.18)

    reencoded = _reencode_episode_for_sac(
        loaded_eps[0],
        encoder=encoder,
        world_model=world_model,
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        action_dim=2,
    )
    assert len(reencoded) == len(ep_trs)
    assert reencoded[0].requested_action is not None and reencoded[0].requested_action.shape == (2,)
    assert reencoded[0].accepted_action is not None and reencoded[0].accepted_action.shape == (2,)
    assert reencoded[0].requested_yaw_residual_rad_s == pytest.approx(0.18)

    dyna_eps = _generate_dyna_rollout_episodes(
        loaded_eps,
        encoder=encoder,
        world_model=world_model,
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        count=4,
        horizon=5,
        seed=23,
        action_dim=2,
    )
    assert len(dyna_eps) == 4
    assert all(tr.requested_action is not None and tr.requested_action.shape == (2,) for ep in dyna_eps for tr in ep)
    assert all(tr.accepted_action is not None and tr.accepted_action.shape == (2,) for ep in dyna_eps for tr in ep)
    assert any(abs(tr.requested_yaw_residual_rad_s) > 1e-3 for ep in dyna_eps for tr in ep)

    sac.replay_buffer.add_episode(reencoded)
    for d_ep in dyna_eps:
        sac.replay_buffer.add_episode(d_ep)
    diag = sac.update()
    assert all(math.isfinite(v) for v in diag.values())

    npz_path = tmp_path / "actor_2d.npz"
    summary = export_ninoai_actor_npz(rt_rmbrl, npz_path, verify=True, verify_samples=32, seed=23, tolerance=1e-5)
    assert summary["verified"] is True
    assert summary["action_dim"] == 2
    assert summary["max_abs_error"] < 1e-5
    assert summary["max_yaw_residual_error"] < 1e-5

    np_actor = NumpyNinoAIActor.from_npz(npz_path, expected_contract_sha256=ident["sha256"])
    np_actor.reset()
    rng = np.random.default_rng(23)
    prev_threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        np_times_ms: list[float] = []
        prev_act = np.zeros((2,), dtype=np.float32)
        for _ in range(100):
            feat = rng.uniform(-1.0, 1.0, size=(FEATURE_DIM,)).astype(np.float32)
            obs = rng.uniform(-1.0, 1.0, size=(obs_dim,)).astype(np.float32)
            t0 = perf_counter()
            lat, _ = np_actor.encode_features(feat)
            obs[: encoder.latent_dim] = lat
            act, (alpha_np, yaw_res_np), _ = np_actor.select_controls(obs, prev_act)
            np_times_ms.append((perf_counter() - t0) * 1000.0)
            assert act.shape == (2,)
            assert env.min_alpha - 1e-6 <= alpha_np <= env.max_alpha + 1e-6
            assert -env.max_yaw_residual_rad_s - 1e-6 <= yaw_res_np <= env.max_yaw_residual_rad_s + 1e-6
            prev_act = act

        snaps = [_make_snapshot(stamp_s=10.0 + 0.1 * i) for i in range(60)]
        rt_prof = profile_runtime_latency(rt_rmbrl, snaps, single_thread=True)
    finally:
        torch.set_num_threads(prev_threads)

    assert float(np.percentile(np.asarray(np_times_ms, dtype=np.float64), 99.0)) < 15.0
    assert rt_prof["p99_ms"] < 35.0
