from __future__ import annotations

import math
import sys

import numpy as np
import pytest
import torch

from nino_control.residual_pipeline import ObservationAssembler
from nino_rl.recovery_v4_contract import Health, ProjectionState
from nino_ai.contracts import (
    FEATURE_DIM,
    OperatingEnvelope,
    ReplayTransition,
    SafetyAction,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.governor import GovernorConfig, PredictiveReferenceGovernor, ProjectionPreviewAdapter
from nino_ai.history import CausalHistoryBuffer, GRUTemporalEncoder, MultiTimescaleEncoder, extract_physics_features
from nino_ai.learning import (
    LOG_STD_MAX,
    LOG_STD_MIN,
    RecurrentActor,
    RecurrentSAC,
    RecurrentSACConfig,
    RecurrentTwinCritic,
    SequenceBatch,
    SequenceReplayBuffer,
    action_to_alpha,
    alpha_to_action,
)
from nino_ai.runtime import (
    ControllerMode,
    NinoAIRuntime,
    V4V5SnapshotBridge,
    profile_runtime_latency,
)
from nino_ai.world_model import NinoWorldEnsemble

G = 9.80665


def _make_snapshot(
    *,
    stamp_s: float = 1.0,
    nominal_v_m_s: float = 0.28,
    nominal_yaw_rad_s: float = 0.0,
    wheel_l_rad_s: float = 4.0,
    wheel_r_rad_s: float = 4.0,
    vertical_bump: float = 0.0,
    roll_rad: float = 0.0,
    pitch_rad: float = 0.0,
    imu_age_s: float = 0.01,
    wheel_age_s: float = 0.01,
    command_age_s: float = 0.02,
    sensors_fresh: bool = True,
    emergency_stop: bool = False,
    fault: bool = False,
    permission: bool = True,
) -> SensorSnapshot:
    accel = (
        -G * math.sin(pitch_rad),
        G * math.cos(pitch_rad) * math.sin(roll_rad),
        G * math.cos(pitch_rad) * math.cos(roll_rad) + vertical_bump,
    )
    return SensorSnapshot(
        stamp_s=stamp_s,
        receipt_s=stamp_s + 0.004,
        accel_xyz=accel,
        gyro_xyz=(0.02, -0.01, 0.0),
        roll_rad=roll_rad,
        pitch_rad=pitch_rad,
        wheel_l_rad_s=wheel_l_rad_s,
        wheel_r_rad_s=wheel_r_rad_s,
        nominal_v_m_s=nominal_v_m_s,
        nominal_yaw_rad_s=nominal_yaw_rad_s,
        prev_requested_alpha=1.0,
        prev_accepted_v_m_s=0.20,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=imu_age_s,
        wheel_age_s=wheel_age_s,
        command_age_s=command_age_s,
        motor_load_proxy=0.15,
        permission=permission,
        emergency_stop=emergency_stop,
        fault=fault,
        sensors_fresh=sensors_fresh,
        includes_gravity=True,
    )


def _make_episode(
    ep_id: str,
    ep_tag: float,
    length: int,
    obs_dim: int,
    *,
    end_terminated: bool,
    end_truncated: bool,
) -> list[ReplayTransition]:
    transitions: list[ReplayTransition] = []
    for t in range(length):
        is_last = t == length - 1
        obs = np.full(obs_dim, ep_tag + 0.01 * t, dtype=np.float32)
        next_obs = np.full(obs_dim, ep_tag + 0.01 * (t + 1), dtype=np.float32)
        req_act = np.array([min(1.0, max(-1.0, 0.5 - 0.05 * t))], dtype=np.float32)
        acc_act = np.array([min(1.0, max(-1.0, -0.25 - 0.02 * t))], dtype=np.float32)
        transitions.append(
            ReplayTransition(
                episode_id=ep_id,
                step_index=t,
                stamp_s=0.1 * t,
                features=np.zeros(FEATURE_DIM, dtype=np.float32),
                pred_state=np.zeros(7, dtype=np.float32),
                accepted_cmd=(0.18, 0.0),
                next_pred_state=np.zeros(7, dtype=np.float32),
                stalled=False,
                reward=0.25 * (t + 1),
                done=is_last and (end_terminated or end_truncated),
                requested_alpha=action_to_alpha(float(req_act[0])),
                nominal_cmd=(0.30, 0.0),
                obs=obs,
                next_obs=next_obs,
                requested_action=req_act,
                accepted_action=acc_act,
                governor_intervened=True,
                projection_state={"baseline_wheel_m_s": [0.3, 0.3], "final_wheel_m_s": [0.18, 0.18]},
                terminated=is_last and end_terminated,
                truncated=is_last and end_truncated,
            )
        )
    return transitions


def test_sequence_replay_boundary_isolation_padding_and_bootstrap_flags() -> None:
    obs_dim = 8
    buf = SequenceReplayBuffer(obs_dim=obs_dim, action_dim=1, max_episodes=10, seed=17)

    ep_term = _make_episode("ep_term", 10.0, length=5, obs_dim=obs_dim, end_terminated=True, end_truncated=False)
    ep_trunc = _make_episode("ep_trunc", 20.0, length=14, obs_dim=obs_dim, end_terminated=False, end_truncated=True)
    ep_long = _make_episode("ep_long", 30.0, length=24, obs_dim=obs_dim, end_terminated=True, end_truncated=False)

    buf.add_episode(ep_term)
    buf.add_episode(ep_trunc)
    for tr in ep_long:
        buf.add_transition(tr)

    assert buf.num_episodes == 3
    assert buf.num_transitions == 5 + 14 + 24

    stored = buf.episodes[0][0]
    assert stored.governor_intervened is True
    assert stored.accepted_command == (0.18, 0.0)
    assert stored.projection_state is not None
    assert stored.requested_action is not None and stored.accepted_action is not None
    assert not np.allclose(stored.requested_action, stored.accepted_action)

    burn_in = 4
    seq_len = 10
    batch = buf.sample(batch_size=48, seq_len=seq_len, burn_in=burn_in)
    total_len = burn_in + seq_len
    assert batch.obs_seq.shape == (48, total_len, obs_dim)
    assert batch.next_obs_seq.shape == (48, total_len, obs_dim)
    assert batch.prev_action_seq.shape == (48, total_len, 1)
    assert batch.replay_action_seq.shape == (48, total_len, 1)
    assert batch.reward_seq.shape == (48, total_len, 1)
    assert batch.burn_in_mask.shape == (48, total_len, 1)
    assert batch.train_mask.shape == (48, total_len, 1)
    assert batch.terminated_mask.shape == (48, total_len, 1)

    assert torch.all(batch.burn_in_mask * batch.train_mask == 0.0)
    assert torch.all(batch.burn_in_mask[:, burn_in:, :] == 0.0)
    assert torch.all(batch.train_mask[:, :burn_in, :] == 0.0)

    seen_truncated_nonterminated = False
    seen_terminated = False
    seen_padded_short = False

    tag_map = {"ep_term": 10.0, "ep_trunc": 20.0, "ep_long": 30.0}
    ep_lookup = {"ep_term": ep_term, "ep_trunc": ep_trunc, "ep_long": ep_long}

    for b in range(48):
        ep_id = batch.episode_ids[b]
        expected_tag = tag_map[ep_id]
        ep_src = ep_lookup[ep_id]
        valid = (batch.burn_in_mask[b, :, 0] + batch.train_mask[b, :, 0]) > 0.5
        padded = ~valid
        if padded.any() and ep_id == "ep_term":
            seen_padded_short = True
            assert torch.all(batch.obs_seq[b, padded] == 0.0)
            assert torch.all(batch.reward_seq[b, padded] == 0.0)

        valid_obs = batch.obs_seq[b, valid, 0].numpy()
        assert np.all((valid_obs >= expected_tag - 1e-4) & (valid_obs < expected_tag + 1.0))

        valid_indices = torch.nonzero(valid, as_tuple=False).squeeze(-1).tolist()
        for slot in valid_indices:
            step_t = int(round((float(batch.obs_seq[b, slot, 0].item()) - expected_tag) / 0.01))
            np.testing.assert_allclose(
                batch.replay_action_seq[b, slot].numpy(),
                ep_src[step_t].requested_action,
                atol=1e-6,
            )
            if step_t == 0:
                np.testing.assert_allclose(batch.prev_action_seq[b, slot].numpy(), np.zeros(1), atol=1e-6)
            else:
                np.testing.assert_allclose(
                    batch.prev_action_seq[b, slot].numpy(),
                    ep_src[step_t - 1].accepted_action,
                    atol=1e-6,
                )
            if batch.truncated_mask[b, slot, 0].item() > 0.5:
                assert batch.terminated_mask[b, slot, 0].item() == 0.0
                seen_truncated_nonterminated = True
            if batch.terminated_mask[b, slot, 0].item() > 0.5:
                seen_terminated = True

    assert seen_truncated_nonterminated
    assert seen_terminated
    assert seen_padded_short


def test_terminated_vs_truncated_bellman_bootstrapping_effect() -> None:
    cfg = RecurrentSACConfig(obs_dim=6, action_dim=1, hidden_dim=16, mlp_dim=16, seq_len=3, burn_in=1, batch_size=2)
    agent_term = RecurrentSAC(cfg, seed=11)
    agent_trunc = RecurrentSAC(cfg, seed=11)

    with torch.no_grad():
        for agent in (agent_term, agent_trunc):
            for p in agent.critic.parameters():
                p.zero_()
            for p in agent.critic_target.parameters():
                p.zero_()
            agent.critic_target.q1_head[-1].bias.fill_(5.0)
            agent.critic_target.q2_head[-1].bias.fill_(5.0)
            agent.log_alpha.fill_(-10.0)

    def make_batch(terminated_val: float, truncated_val: float) -> SequenceBatch:
        b_size, total_len = 2, 4
        term_mask = torch.zeros((b_size, total_len, 1))
        trunc_mask = torch.zeros((b_size, total_len, 1))
        term_mask[:, -1, 0] = terminated_val
        trunc_mask[:, -1, 0] = truncated_val
        burn_mask = torch.zeros((b_size, total_len, 1))
        burn_mask[:, 0, 0] = 1.0
        tr_mask = torch.zeros((b_size, total_len, 1))
        tr_mask[:, -1, 0] = 1.0
        return SequenceBatch(
            obs_seq=torch.ones((b_size, total_len, 6)),
            next_obs_seq=torch.ones((b_size, total_len, 6)),
            prev_action_seq=torch.zeros((b_size, total_len, 1)),
            replay_action_seq=torch.zeros((b_size, total_len, 1)),
            accepted_action_seq=torch.zeros((b_size, total_len, 1)),
            reward_seq=torch.zeros((b_size, total_len, 1)),
            terminated_mask=term_mask,
            truncated_mask=trunc_mask,
            burn_in_mask=burn_mask,
            train_mask=tr_mask,
            episode_ids=("ep_a", "ep_b"),
        )

    diag_term = agent_term.update(make_batch(terminated_val=1.0, truncated_val=0.0))
    diag_trunc = agent_trunc.update(make_batch(terminated_val=0.0, truncated_val=1.0))

    assert diag_term["critic_loss"] < 1e-4
    assert diag_trunc["critic_loss"] > 40.0


def test_recurrent_sac_shapes_logprob_updates_and_checkpoint_parity(tmp_path) -> None:
    torch.manual_seed(5)
    env = OperatingEnvelope()
    cid = contract_identity(env, extra={"obs_dim": 12})
    cfg = RecurrentSACConfig(
        obs_dim=12,
        action_dim=1,
        hidden_dim=32,
        mlp_dim=32,
        seq_len=6,
        burn_in=2,
        batch_size=8,
    )
    assert cfg.target_entropy == pytest.approx(-1.0)

    agent = RecurrentSAC(cfg, contract_sha256=cid["sha256"], envelope=env, seed=5)
    assert agent.actor.gru is not agent.critic.gru
    assert set(id(p) for p in agent.actor.parameters()).isdisjoint(set(id(p) for p in agent.critic.parameters()))

    obs_2d = torch.randn(4, 12)
    prev_2d = torch.zeros(4, 1)
    mean_2d, log_std_2d, h_2d = agent.actor(obs_2d, prev_2d)
    assert mean_2d.shape == (4, 1)
    assert log_std_2d.shape == (4, 1)
    assert h_2d.shape == (1, 4, 32)
    assert float(log_std_2d.min().item()) >= LOG_STD_MIN - 1e-6
    assert float(log_std_2d.max().item()) <= LOG_STD_MAX + 1e-6

    obs_3d = torch.randn(4, 6, 12)
    prev_3d = torch.zeros(4, 6, 1)
    act_3d, logp_3d, h_3d = agent.actor.act(obs_3d, prev_3d, deterministic=False)
    assert act_3d.shape == (4, 6, 1)
    assert logp_3d.shape == (4, 6, 1)
    assert h_3d.shape == (1, 4, 32)
    assert torch.all(act_3d >= -1.0) and torch.all(act_3d <= 1.0)
    assert torch.all(torch.isfinite(logp_3d))

    q1, q2, hc = agent.critic(obs_3d, prev_3d, act_3d)
    assert q1.shape == (4, 6, 1)
    assert q2.shape == (4, 6, 1)
    assert hc.shape == (1, 4, 32)

    for ep in range(4):
        agent.replay_buffer.add_episode(
            _make_episode(f"ep_{ep}", float(ep), 10, 12, end_terminated=(ep % 2 == 0), end_truncated=(ep % 2 == 1))
        )

    actor_w_before = agent.actor.mean_head.weight.detach().clone()
    critic_w_before = agent.critic.q1_head[0].weight.detach().clone()
    target_w_before = agent.critic_target.q1_head[0].weight.detach().clone()
    alpha_before = agent.alpha

    for _ in range(5):
        diag = agent.update()
        assert set(diag.keys()) == {"critic_loss", "actor_loss", "alpha_loss", "alpha", "q_mean", "log_prob_mean"}
        assert all(math.isfinite(v) for v in diag.values())

    assert not torch.allclose(actor_w_before, agent.actor.mean_head.weight.detach())
    assert not torch.allclose(critic_w_before, agent.critic.q1_head[0].weight.detach())
    assert not torch.allclose(target_w_before, agent.critic_target.q1_head[0].weight.detach())
    assert agent.alpha != alpha_before

    ckpt_path = tmp_path / "sac_ckpt.pt"
    with pytest.raises(ValueError):
        agent.save_checkpoint(ckpt_path, {"sha256": "0" * 64})
    agent.save_checkpoint(ckpt_path, cid)

    with pytest.raises(ValueError):
        RecurrentSAC.load_checkpoint(ckpt_path, expected_contract_sha256="f" * 64)

    reloaded = RecurrentSAC.load_checkpoint(ckpt_path, expected_contract_sha256=cid["sha256"])
    h1 = agent.reset_actor_state(1)
    h2 = reloaded.reset_actor_state(1)
    rng = np.random.default_rng(9)
    for _ in range(6):
        o = rng.normal(size=12).astype(np.float32)
        pa = rng.uniform(-1.0, 1.0, size=1).astype(np.float32)
        a1, lp1, h1 = agent.select_action(o, pa, h1, deterministic=True)
        a2, lp2, h2 = reloaded.select_action(o, pa, h2, deterministic=True)
        np.testing.assert_allclose(a1, a2, atol=1e-6)
        assert abs(lp1 - lp2) <= 1e-6


def test_runtime_all_five_modes_and_nonmutating_preview() -> None:
    torch.manual_seed(3)
    env = OperatingEnvelope()
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    world_model = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    sac = RecurrentSAC(RecurrentSACConfig(obs_dim=obs_dim, hidden_dim=32, mlp_dim=32), envelope=env, seed=3)
    gov_cfg = GovernorConfig(horizon=5, num_mc_samples=32)

    slew_limit = env.wheel_accel_m_s2 * env.control_dt_s + 1e-5

    for mode in (
        ControllerMode.CLASSICAL,
        ControllerMode.REACTIVE_GOVERNOR,
        ControllerMode.RECURRENT_SAC,
        ControllerMode.PREDICTIVE_GOVERNOR,
        ControllerMode.RMBRL_RG,
    ):
        hb = CausalHistoryBuffer(env, medium_len=5)
        rt = NinoAIRuntime(
            envelope=env,
            mode=mode,
            history_buffer=hb,
            temporal_encoder=encoder,
            world_model=world_model if mode in (ControllerMode.PREDICTIVE_GOVERNOR, ControllerMode.RMBRL_RG) else None,
            sac_policy=sac if mode in (ControllerMode.RECURRENT_SAC, ControllerMode.RMBRL_RG) else None,
            governor_config=gov_cfg,
        )

        for i in range(4):
            tr = rt.step(_make_snapshot(stamp_s=1.0 + 0.1 * i, nominal_v_m_s=0.0, wheel_l_rad_s=0.0, wheel_r_rad_s=0.0))
            assert not tr.history_ready
            assert tr.final_cmd == (0.0, 0.0)
            assert tr.rl_requested_alpha is None
            assert tr.governor_decision is None

        prev_v = 0.0
        for step_k in range(5):
            snap = _make_snapshot(
                stamp_s=1.4 + 0.1 * step_k,
                nominal_v_m_s=0.28,
                wheel_l_rad_s=prev_v / env.wheel_radius_l_m,
                wheel_r_rad_s=prev_v / env.wheel_radius_r_m,
                vertical_bump=2.0 if step_k == 2 else 0.0,
            )
            tr = rt.step(snap, deterministic=True, seed=10 + step_k)
            assert tr.history_ready
            assert tr.mode == mode
            assert tr.safety_verdict.safe
            assert 0.0 <= tr.final_cmd[0] <= env.max_forward_m_s + 1e-6
            assert abs(tr.final_cmd[0] - prev_v) <= slew_limit
            if mode in (ControllerMode.RECURRENT_SAC, ControllerMode.RMBRL_RG):
                assert tr.rl_requested_alpha is not None
                assert env.min_alpha - 1e-6 <= tr.rl_requested_alpha <= env.max_alpha + 1e-6
            else:
                assert tr.rl_requested_alpha is None
            if mode in (ControllerMode.PREDICTIVE_GOVERNOR, ControllerMode.RMBRL_RG):
                assert tr.governor_decision is not None
            else:
                assert tr.governor_decision is None
            prev_v = tr.final_cmd[0]

    mt_enc = MultiTimescaleEncoder(feature_dim=FEATURE_DIM, fast_dim=16, medium_dim=16, slow_dim=16, latent_dim=16)
    rt_mt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.PREDICTIVE_GOVERNOR,
        history_buffer=CausalHistoryBuffer(env, medium_len=4, multi_timescale=True, fast_len=4, slow_len=2, slow_stride=2),
        temporal_encoder=mt_enc,
        world_model=world_model,
        governor_config=gov_cfg,
    )
    for i in range(5):
        tr = rt_mt.step(_make_snapshot(stamp_s=2.0 + 0.1 * i))
    assert tr.history_ready
    assert tr.safety_verdict.safe


def test_runtime_stale_sensor_resets_hidden_states_and_model_failure_fallback() -> None:
    torch.manual_seed(19)
    env = OperatingEnvelope()
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    world_model = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    sac = RecurrentSAC(RecurrentSACConfig(obs_dim=obs_dim, hidden_dim=32, mlp_dim=32), envelope=env, seed=19)
    rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
        temporal_encoder=encoder,
        world_model=world_model,
        sac_policy=sac,
        governor_config=GovernorConfig(horizon=5, num_mc_samples=32),
    )

    for i in range(6):
        tr = rt.step(_make_snapshot(stamp_s=1.0 + 0.1 * i, nominal_v_m_s=0.25))
    assert tr.history_ready
    assert isinstance(rt.encoder_hidden, torch.Tensor)
    assert rt.actor_hidden is not None
    assert float(rt.encoder_hidden.abs().sum().item()) > 0.0
    assert float(rt.actor_hidden.abs().sum().item()) > 0.0

    stale_trace = rt.step(_make_snapshot(stamp_s=1.6, sensors_fresh=False, imu_age_s=0.12))
    assert not stale_trace.history_ready
    assert stale_trace.fallback_used
    assert not stale_trace.safety_verdict.safe
    assert stale_trace.final_cmd == (0.0, 0.0)
    assert float(rt.encoder_hidden.abs().sum().item()) == 0.0
    assert float(rt.actor_hidden.abs().sum().item()) == 0.0

    for i in range(5):
        tr = rt.step(_make_snapshot(stamp_s=2.0 + 0.1 * i, nominal_v_m_s=0.25))
    assert tr.history_ready

    fail_trace = rt.step(_make_snapshot(stamp_s=2.5, nominal_v_m_s=0.25), inject_model_failure=True)
    assert fail_trace.fallback_used
    assert fail_trace.governor_decision is not None
    assert fail_trace.governor_decision.fallback_used
    assert not fail_trace.safety_verdict.safe
    assert fail_trace.safety_verdict.action == SafetyAction.CONTROLLED_STOP
    assert fail_trace.final_cmd == (0.0, 0.0)


def test_v4_v5_snapshot_bridge_and_latency_profiler() -> None:
    env = OperatingEnvelope()
    geom = {"radius_l": env.wheel_radius_l_m, "radius_r": env.wheel_radius_r_m, "separation": env.wheel_track_m}
    assembler = ObservationAssembler(geom, max_age_s=0.2)
    assembler.push("imu", (0.05, -0.04, 0.02, 0.1, -0.1, G + 0.3), receipt_s=1.0, source_s=1.0, frame="imu_link")
    assembler.push("wheel", (3.5, 3.6), receipt_s=1.0, source_s=1.0, frame="drive_wheels")
    assembler.push("baseline", (0.25, 0.02), receipt_s=1.0, source_s=None, frame="base_link")
    assembler.push("final", (0.22, 0.02), receipt_s=1.0, source_s=None, frame="base_link")
    assembler.push("status", {"permission": True, "fault": False, "emergency_stop": False}, receipt_s=1.0, source_s=1.0)
    view = assembler.view(1.01)

    bridge = V4V5SnapshotBridge(env)
    snap = bridge.to_snapshot(view, roll_rad=0.05, pitch_rad=-0.04)
    feat = extract_physics_features(snap, None, env)
    assert len(feat.normalized) == FEATURE_DIM
    assert snap.nominal_v_m_s == pytest.approx(0.25)
    assert snap.prev_accepted_v_m_s == pytest.approx(0.22)

    bad_view = dict(view, source_samples=dict(view["source_samples"], ground_truth_pose={"values": [1.0, 2.0]}))
    with pytest.raises(ValueError, match="Privileged"):
        bridge.to_snapshot(bad_view)

    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    world_model = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    sac = RecurrentSAC(RecurrentSACConfig(obs_dim=obs_dim, hidden_dim=32, mlp_dim=32), envelope=env, seed=21)
    rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
        temporal_encoder=encoder,
        world_model=world_model,
        sac_policy=sac,
        governor_config=GovernorConfig(horizon=5, num_mc_samples=32),
    )

    snaps = [_make_snapshot(stamp_s=1.0 + 0.1 * i, nominal_v_m_s=0.26) for i in range(25)]
    threads_before = torch.get_num_threads()
    prof = profile_runtime_latency(rt, snaps, single_thread=True)
    assert torch.get_num_threads() == threads_before

    for key in ("mean_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "deadline_ms", "deadline_violation_rate"):
        assert key in prof
        assert math.isfinite(prof[key])
    assert 0.0 < prof["mean_ms"] <= prof["max_ms"]
    assert prof["p50_ms"] <= prof["p95_ms"] <= prof["p99_ms"] <= prof["max_ms"]
    assert 0.0 <= prof["deadline_violation_rate"] <= 1.0
    assert "rclpy" not in sys.modules


def test_world_model_rollout_batch_matches_single_rollout() -> None:
    torch.manual_seed(41)
    ens = NinoWorldEnsemble(latent_dim=8, ensemble_size=3, hidden_dim=32)
    z = np.linspace(-0.5, 0.5, 8, dtype=np.float32)
    s0 = np.array([0.25, 0.0, 0.0, 0.1, -0.05, 0.8, 0.2], dtype=np.float32)
    cmds = [
        [(0.32, 0.0)] * 5,
        [(0.20, 0.05)] * 5,
        [(0.10, -0.05)] * 5,
    ]
    batched = ens.rollout_batch(z, s0, cmds, num_mc_samples=32, seed=77)
    assert len(batched) == len(cmds)
    for c_idx, cmd_seq in enumerate(cmds):
        single = ens.rollout(z, s0, cmd_seq, num_mc_samples=32, seed=77)
        np.testing.assert_allclose(batched[c_idx].mean_seq, single.mean_seq, atol=1e-5)
        np.testing.assert_allclose(batched[c_idx].epistemic_var_seq, single.epistemic_var_seq, atol=1e-5)
        np.testing.assert_allclose(batched[c_idx].mc_trajectories, single.mc_trajectories, atol=1e-5)


def test_reactive_governor_resets_on_timestamp_gap_and_boundary_projection_parity() -> None:
    env = OperatingEnvelope()
    rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.REACTIVE_GOVERNOR,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
    )

    for i in range(4):
        tr = rt.step(_make_snapshot(stamp_s=0.1 * i, nominal_v_m_s=0.0, wheel_l_rad_s=0.0, wheel_r_rad_s=0.0))
        assert not tr.history_ready

    for k in range(12):
        bump = 4.5 if k >= 8 else 0.0
        tr = rt.step(
            _make_snapshot(
                stamp_s=0.4 + 0.1 * k,
                nominal_v_m_s=0.30,
                wheel_l_rad_s=4.5,
                wheel_r_rad_s=4.5,
                vertical_bump=bump,
            )
        )
        assert tr.history_ready
    assert rt.reactive_governor.phase == "HOLD"
    assert rt.reactive_governor.scale < 1.0
    assert rt.reactive_governor.events >= 1

    gap_trace = rt.step(_make_snapshot(stamp_s=2.5, nominal_v_m_s=0.30))
    assert not gap_trace.history_ready
    assert gap_trace.projection_reason == "timestamp_gap"
    assert gap_trace.final_cmd == (0.0, 0.0)
    assert rt.reactive_governor.phase == "CRUISE"
    assert rt.reactive_governor.scale == pytest.approx(1.0)
    assert rt.reactive_governor.elapsed == pytest.approx(0.0)
    assert rt.reactive_governor.events == 0
    assert rt.reactive_governor.filtered_vertical == pytest.approx(0.0)
    assert rt.reactive_governor.previous_targets is None

    for k in range(5):
        rec = rt.step(_make_snapshot(stamp_s=2.6 + 0.1 * k, nominal_v_m_s=0.25))
    assert rec.history_ready
    assert rec.safety_verdict.safe
    assert rec.requested_alpha == pytest.approx(1.0)

    adapter = ProjectionPreviewAdapter(env, history_frames=5)
    health = Health(True, False, False, 0.01, 0.01, 0.02, 10)
    half_max = 0.5 * env.max_yaw_rad_s * env.wheel_track_m
    boundary_cmds = (
        (env.max_forward_m_s, 0.0),
        (0.25, env.max_yaw_rad_s),
        (env.wheel_speed_m_s - half_max, env.max_yaw_rad_s),
        (env.max_forward_m_s, env.max_yaw_rad_s),
    )

    for nom_v, nom_yaw in boundary_cmds:
        start_state = ProjectionState(baseline_wheel_m_s=(0.36, 0.36), final_wheel_m_s=(0.36, 0.36))
        accepted, reasons, feasible = adapter.preview_horizon(
            start_state,
            (nom_v, nom_yaw),
            (1.0,) * 5,
            health,
        )
        assert feasible is True
        assert all(r == "projected" for r in reasons)

        rt_live = NinoAIRuntime(
            envelope=env,
            mode=ControllerMode.CLASSICAL,
            history_buffer=CausalHistoryBuffer(env, medium_len=5),
        )
        for i in range(4):
            rt_live.step(_make_snapshot(stamp_s=0.1 * i, nominal_v_m_s=0.0, wheel_l_rad_s=0.0, wheel_r_rad_s=0.0))
        rt_live._projection_state = start_state
        for step_k in range(5):
            tr_live = rt_live.step(
                _make_snapshot(
                    stamp_s=0.4 + 0.1 * step_k,
                    nominal_v_m_s=nom_v,
                    nominal_yaw_rad_s=nom_yaw,
                    wheel_l_rad_s=5.0,
                    wheel_r_rad_s=5.0,
                )
            )
            assert tr_live.safety_verdict.safe
            assert tr_live.projection_reason == "projected"
            assert tr_live.projection_state is not None
            assert tr_live.projection_state["final_latched"] is False
            assert tr_live.projected_cmd == pytest.approx(accepted[step_k], abs=1e-9)


def test_runtime_multi_timescale_encoder_matches_encode_history_batch_and_post_step_obs() -> None:
    torch.manual_seed(31)
    env = OperatingEnvelope()
    mt_enc = MultiTimescaleEncoder(
        feature_dim=FEATURE_DIM,
        fast_dim=16,
        medium_dim=16,
        slow_dim=16,
        latent_dim=16,
        slow_stride=2,
    )
    mt_enc.eval()
    world_model = NinoWorldEnsemble(latent_dim=16, ensemble_size=3, hidden_dim=32)
    hb = CausalHistoryBuffer(env, medium_len=6, multi_timescale=True, fast_len=6, slow_len=3, slow_stride=2)
    rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.PREDICTIVE_GOVERNOR,
        history_buffer=hb,
        temporal_encoder=mt_enc,
        world_model=world_model,
        governor_config=GovernorConfig(horizon=4, num_mc_samples=32),
    )

    last_trace = None
    for i in range(7):
        snap = _make_snapshot(
            stamp_s=1.0 + 0.1 * i,
            nominal_v_m_s=0.22 + 0.01 * i,
            wheel_l_rad_s=3.0 + 0.3 * i,
            wheel_r_rad_s=3.0 + 0.25 * i,
            vertical_bump=0.4 * ((-1) ** i),
        )
        last_trace = rt.step(snap, deterministic=True, seed=5 + i)

    assert last_trace is not None
    assert last_trace.history_ready
    assert last_trace.latent_z is not None
    with torch.no_grad():
        expected_z = mt_enc.encode_history_batch(rt.history_buffer.snapshot_batch()).detach().cpu().numpy()
        feat_t = torch.as_tensor(np.array(last_trace.features_norm, copy=True)).unsqueeze(0)
        single_step_z, _ = mt_enc(feat_t, hidden=mt_enc.reset_state(1))
        single_step_np = single_step_z.squeeze(0).detach().cpu().numpy()

    np.testing.assert_allclose(last_trace.latent_z, expected_z, atol=1e-6)
    assert not np.allclose(last_trace.latent_z, single_step_np, atol=1e-3)

    next_snap = _make_snapshot(
        stamp_s=1.7,
        nominal_v_m_s=0.30,
        wheel_l_rad_s=5.2,
        wheel_r_rad_s=5.2,
        vertical_bump=1.5,
    )
    frames_before = rt.history_buffer.real_frames
    proj_before = rt.projection_state.to_dict()
    peeked_obs = rt.encode_post_step_obs(next_snap)
    assert rt.history_buffer.real_frames == frames_before
    assert rt.projection_state.to_dict() == proj_before

    actual_next = rt.step(next_snap, deterministic=True, seed=12)
    assert actual_next.policy_obs is not None
    np.testing.assert_allclose(peeked_obs, actual_next.policy_obs, atol=1e-6)

    gru_rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
    )
    for i in range(5):
        gru_rt.step(_make_snapshot(stamp_s=3.0 + 0.1 * i, nominal_v_m_s=0.25))
    h_before = gru_rt.encoder_hidden.detach().clone()
    gru_next = _make_snapshot(stamp_s=3.5, nominal_v_m_s=0.30, wheel_l_rad_s=5.0, wheel_r_rad_s=5.0)
    gru_peek = gru_rt.encode_post_step_obs(gru_next)
    assert torch.equal(gru_rt.encoder_hidden, h_before)
    gru_actual = gru_rt.step(gru_next)
    assert gru_actual.policy_obs is not None
    np.testing.assert_allclose(gru_peek, gru_actual.policy_obs, atol=1e-6)

    sloped_fault = gru_rt.step(_make_snapshot(stamp_s=3.6, pitch_rad=0.12, imu_age_s=0.10))
    assert not sloped_fault.safety_verdict.safe
    assert sloped_fault.safety_verdict.action is SafetyAction.HOLD_BRAKE
    assert sloped_fault.safety_verdict.slope_hold_active is True



