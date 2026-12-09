from __future__ import annotations

from dataclasses import replace
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch

from nino_ai.contracts import (
    FEATURE_DIM,
    PRED_STATE_DIM,
    PRIVILEGED_OBS_DIM,
    PRIVILEGED_OBS_NAMES,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.export_npz import NumpyNinoAIActor, export_ninoai_actor_npz
from nino_ai.gazebo_env import (
    GazeboStepInfo,
    NinoAIGazeboEnv,
    _world_privileged_static,
)
from nino_ai.gazebo_trainer import (
    TrajectoryArchiveEpisode,
    _reencode_episode_for_sac,
    load_trajectory_archive,
    save_trajectory_archive,
)
from nino_ai.history import CausalHistoryBuffer, GRUTemporalEncoder
from nino_ai.learning import (
    RecurrentSAC,
    RecurrentSACConfig,
    SequenceReplayBuffer,
)
from nino_ai.runtime import ControllerMode, NinoAIRuntime


def _make_priv_episode(
    ep_id: str,
    length: int,
    obs_dim: int,
    priv_vec: np.ndarray,
    *,
    rng: np.random.Generator,
    event_steps: set[int] | None = None,
    reward_sign: float = 1.0,
) -> list[ReplayTransition]:
    event_set = event_steps or set()
    trs: list[ReplayTransition] = []
    for t in range(length):
        obs = rng.normal(0.0, 0.3, size=obs_dim).astype(np.float32)
        next_obs = rng.normal(0.0, 0.3, size=obs_dim).astype(np.float32)
        pred_state = np.zeros(PRED_STATE_DIM, dtype=np.float32)
        if t in event_set:
            pred_state[5] = 2.4
        act_val = float(rng.uniform(-1.0, 1.0))
        act_arr = np.array([act_val], dtype=np.float32)
        step_priv = priv_vec.astype(np.float32).copy()
        step_priv[6] = float(np.clip((t / max(1, length)) - 0.5, -2.0, 2.0))
        next_priv = priv_vec.astype(np.float32).copy()
        next_priv[6] = float(np.clip(((t + 1) / max(1, length)) - 0.5, -2.0, 2.0))
        trs.append(
            ReplayTransition(
                episode_id=ep_id,
                step_index=t,
                stamp_s=0.05 * t,
                features=np.zeros(FEATURE_DIM, dtype=np.float32),
                pred_state=pred_state,
                accepted_cmd=(0.55, 0.0),
                next_pred_state=pred_state,
                stalled=False,
                reward=float(reward_sign * act_val),
                done=(t == length - 1),
                requested_alpha=0.80,
                nominal_cmd=(0.75, 0.0),
                obs=obs,
                next_obs=next_obs,
                requested_action=act_arr,
                accepted_action=act_arr,
                governor_intervened=False,
                terminated=(t == length - 1),
                truncated=False,
                privileged_obs=step_priv,
                next_privileged_obs=next_priv,
            )
        )
    return trs


def test_asymmetric_critic_update_checkpoint_and_proprioceptive_actor_export(tmp_path: Path) -> None:
    assert PRIVILEGED_OBS_DIM == 8
    assert PRIVILEGED_OBS_NAMES == (
        "friction_mu",
        "payload_norm",
        "has_cables",
        "has_ramps",
        "has_potholes",
        "is_mixed",
        "truth_ct_norm",
        "window_sat_frac",
    )

    env = OperatingEnvelope(min_alpha=0.35, max_alpha=1.0, control_dt_s=0.05)
    cid = contract_identity(env)
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)

    with pytest.raises(ValueError, match="privileged_obs_dim"):
        RecurrentSACConfig(obs_dim=obs_dim, privileged_obs_dim=-1)
    with pytest.raises(ValueError, match="event_sample_prob"):
        RecurrentSACConfig(obs_dim=obs_dim, event_sample_prob=1.2)

    sac_cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=1,
        hidden_dim=32,
        mlp_dim=32,
        seq_len=8,
        burn_in=2,
        batch_size=8,
        privileged_obs_dim=PRIVILEGED_OBS_DIM,
        event_sample_prob=0.5,
    )
    agent = RecurrentSAC(sac_cfg, contract_sha256=cid["sha256"], envelope=env, seed=19)

    assert agent.actor.obs_dim == obs_dim
    assert agent.actor.input_proj[0].in_features == obs_dim + 1
    assert agent.critic.obs_dim == obs_dim + PRIVILEGED_OBS_DIM
    assert agent.critic.input_proj[0].in_features == obs_dim + PRIVILEGED_OBS_DIM + 1
    assert agent.critic_target.obs_dim == obs_dim + PRIVILEGED_OBS_DIM

    rng = np.random.default_rng(19)
    priv_a = np.array([0.85, 0.25, 1.0, 0.0, 0.0, 0.0, 0.1, 0.2], dtype=np.float32)
    priv_b = np.array([0.95, 0.0, 0.0, 1.0, 0.0, 0.0, -0.2, 0.6], dtype=np.float32)
    for ep_i in range(6):
        priv = priv_a if ep_i % 2 == 0 else priv_b
        agent.replay_buffer.add_episode(
            _make_priv_episode(f"ep_{ep_i}", 14, obs_dim, priv, rng=rng, event_steps={5, 10})
        )

    batch = agent.replay_buffer.sample(8, seq_len=8, burn_in=2)
    assert batch.privileged_obs_seq is not None
    assert batch.next_privileged_obs_seq is not None
    assert batch.privileged_obs_seq.shape == (8, 10, PRIVILEGED_OBS_DIM)
    assert batch.next_privileged_obs_seq.shape == (8, 10, PRIVILEGED_OBS_DIM)

    for _ in range(4):
        diag = agent.update()
        assert all(math.isfinite(v) for v in diag.values())
    assert agent.update_steps == 4

    batch_no_priv = replace(batch, privileged_obs_seq=None, next_privileged_obs_seq=None)
    diag_fallback = agent.update(batch_no_priv)
    assert all(math.isfinite(v) for v in diag_fallback.values())

    ckpt_path = tmp_path / "asym_sac.pt"
    agent.save_checkpoint(ckpt_path, cid)
    reloaded = RecurrentSAC.load_checkpoint(ckpt_path, cid["sha256"])
    assert reloaded.config.privileged_obs_dim == PRIVILEGED_OBS_DIM
    assert reloaded.config.event_sample_prob == pytest.approx(0.5)
    assert reloaded.critic.obs_dim == obs_dim + PRIVILEGED_OBS_DIM
    assert reloaded.actor.obs_dim == obs_dim

    obs_probe = rng.normal(0.0, 0.5, size=obs_dim).astype(np.float32)
    prev_probe = np.array([0.2], dtype=np.float32)
    a1, lp1, _ = agent.select_action(obs_probe, prev_probe, deterministic=True)
    a2, lp2, _ = reloaded.select_action(obs_probe, prev_probe, deterministic=True)
    np.testing.assert_allclose(a1, a2, atol=1e-6)
    assert abs(lp1 - lp2) < 1e-6

    runtime = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.RECURRENT_SAC,
        history_buffer=CausalHistoryBuffer(env, medium_len=5),
        temporal_encoder=encoder,
        sac_policy=reloaded,
    )
    npz_path = tmp_path / "asym_actor.npz"
    export_summary = export_ninoai_actor_npz(runtime, npz_path, verify=True, verify_samples=32, seed=23)
    assert export_summary["verified"] is True

    np_actor = NumpyNinoAIActor.from_npz(npz_path, expected_contract_sha256=cid["sha256"])
    assert np_actor.obs_dim == obs_dim
    np_actor.reset()
    h_torch = reloaded.reset_actor_state(1)
    prev_act = np.zeros((1,), dtype=np.float32)
    for _ in range(10):
        step_obs = rng.uniform(-1.0, 1.0, size=(obs_dim,)).astype(np.float32)
        torch_act, _, h_torch = reloaded.select_action(step_obs, prev_act, h_torch, deterministic=True)
        np_act, _, _ = np_actor.select_action(step_obs, prev_act)
        assert float(np.max(np.abs(torch_act - np_act))) < 1e-5
        prev_act = np_act

    legacy_cfg = RecurrentSACConfig(obs_dim=obs_dim, hidden_dim=32, mlp_dim=32, seq_len=8, burn_in=2, batch_size=8)
    legacy_agent = RecurrentSAC(legacy_cfg, contract_sha256=cid["sha256"], envelope=env, seed=5)
    legacy_path = tmp_path / "legacy_v1.pt"
    legacy_agent.save_checkpoint(legacy_path, cid)
    payload = torch.load(legacy_path, map_location="cpu", weights_only=True)
    payload["config"].pop("privileged_obs_dim", None)
    payload["config"].pop("event_sample_prob", None)
    torch.save(payload, legacy_path)
    loaded_legacy = RecurrentSAC.load_checkpoint(legacy_path, cid["sha256"])
    assert loaded_legacy.config.privileged_obs_dim == 0
    assert loaded_legacy.config.event_sample_prob == pytest.approx(0.0)


def test_event_balanced_replay_sampling_oversamples_contact_events() -> None:
    obs_dim = 6
    ep_len = 120
    seq_len = 8
    burn_in = 2
    event_steps = {30, 90}

    rng = np.random.default_rng(7)
    priv = np.zeros(PRIVILEGED_OBS_DIM, dtype=np.float32)
    ep = _make_priv_episode("sparse_ep", ep_len, obs_dim, priv, rng=rng, event_steps=event_steps)

    extra_events = [
        replace(ep[0], pred_state=np.array([0.5, 0.0, 0.0, 0.40, 0.0, 0.1, 0.1], dtype=np.float32)),
        replace(ep[1], pred_state=np.array([0.5, 0.0, 0.0, 0.0, 0.0, 0.1, 0.75], dtype=np.float32)),
        replace(ep[2], pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32), stalled=True),
        replace(ep[3], pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32), stalled=False),
    ]
    assert SequenceReplayBuffer._episode_event_indices(extra_events) == [0, 1, 2]

    tagged_ep = []
    for t, tr in enumerate(ep):
        obs = np.full(obs_dim, float(t), dtype=np.float32)
        tagged_ep.append(replace(tr, obs=obs, next_obs=obs))

    buf_uniform = SequenceReplayBuffer(obs_dim=obs_dim, seed=101, event_sample_prob=0.0)
    buf_event = SequenceReplayBuffer(obs_dim=obs_dim, seed=101, event_sample_prob=0.8)
    buf_uniform.add_episode(tagged_ep)
    buf_event.add_episode(tagged_ep)

    def _event_hit_rate(buf: SequenceReplayBuffer, n_samples: int = 400) -> float:
        batch = buf.sample(n_samples, seq_len=seq_len, burn_in=burn_in)
        train_steps = batch.obs_seq[:, burn_in:, 0].numpy().astype(int)
        hits = sum(1 for row in train_steps if any(int(s) in event_steps for s in row))
        return hits / float(n_samples)

    rate_uniform = _event_hit_rate(buf_uniform)
    rate_event = _event_hit_rate(buf_event)
    assert rate_uniform < 0.30
    assert rate_event > 0.70
    assert rate_event > rate_uniform + 0.45


def test_compute_group_grad_cosine_is_bounded_and_non_mutating() -> None:
    obs_dim = 8
    env = OperatingEnvelope()
    cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=1,
        hidden_dim=24,
        mlp_dim=24,
        seq_len=6,
        burn_in=2,
        batch_size=8,
        privileged_obs_dim=PRIVILEGED_OBS_DIM,
    )
    agent = RecurrentSAC(cfg, envelope=env, seed=31)
    rng = np.random.default_rng(31)
    priv_a = np.array([0.85, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
    priv_b = np.array([0.90, 0.2, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
    for i in range(4):
        agent.replay_buffer.add_episode(_make_priv_episode(f"grp_a_{i}", 10, obs_dim, priv_a, rng=rng, reward_sign=1.0))
        agent.replay_buffer.add_episode(_make_priv_episode(f"grp_b_{i}", 10, obs_dim, priv_b, rng=rng, reward_sign=-1.0))

    agent.update()
    steps_before = agent.update_steps
    actor_before = {k: v.detach().clone() for k, v in agent.actor.state_dict().items()}
    critic_before = {k: v.detach().clone() for k, v in agent.critic.state_dict().items()}
    opt_before = {k: {sk: sv.clone() if torch.is_tensor(sv) else sv for sk, sv in v.items()} for k, v in agent.actor_optimizer.state_dict()["state"].items()}
    grads_before = [p.grad.detach().clone() if p.grad is not None else None for p in agent.actor.parameters()]

    batch_a = agent.replay_buffer.sample_by_predicate(
        8, lambda ep: ep[0].episode_id.startswith("grp_a_"), seq_len=6, burn_in=2
    )
    batch_b = agent.replay_buffer.sample_by_predicate(
        8, lambda ep: ep[0].episode_id.startswith("grp_b_"), seq_len=6, burn_in=2
    )
    assert all(eid.startswith("grp_a_") for eid in batch_a.episode_ids)
    assert all(eid.startswith("grp_b_") for eid in batch_b.episode_ids)

    cos_val = agent.compute_group_grad_cosine(batch_a, batch_b)
    assert math.isfinite(cos_val)
    assert -1.0 <= cos_val <= 1.0

    zero_mask_batch = replace(batch_a, train_mask=torch.zeros_like(batch_a.train_mask))
    assert agent.compute_group_grad_cosine(zero_mask_batch, batch_b) == pytest.approx(0.0)

    assert agent.update_steps == steps_before
    for k, v in agent.actor.state_dict().items():
        assert torch.equal(v, actor_before[k])
    for k, v in agent.critic.state_dict().items():
        assert torch.equal(v, critic_before[k])
    for k, state_dict in agent.actor_optimizer.state_dict()["state"].items():
        for sk, sv in state_dict.items():
            if torch.is_tensor(sv):
                assert torch.equal(sv, opt_before[k][sk])
    for p, prev_g in zip(agent.actor.parameters(), grads_before):
        if prev_g is None:
            assert p.grad is None
        else:
            assert p.grad is not None and torch.equal(p.grad, prev_g)


def test_privileged_obs_archive_roundtrip_and_gazebo_env_collection(tmp_path: Path) -> None:
    assert _world_privileged_static("long_hall") == pytest.approx((1.0, 0.0, 1.0, 0.0, 0.0, 0.0))
    assert _world_privileged_static("ramp_7cm") == pytest.approx((1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    assert _world_privileged_static("pothole_2cm") == pytest.approx((1.0, 0.0, 0.0, 0.0, 1.0, 0.0))
    mixed_static = _world_privileged_static("rand_mixed_hard_s3010")
    assert len(mixed_static) == 6
    assert mixed_static[2:] == pytest.approx((1.0, 1.0, 1.0, 1.0))

    env = OperatingEnvelope(control_dt_s=0.05)
    enc = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=16, latent_dim=8)
    obs_dim = NinoAIRuntime.policy_obs_dim(enc.latent_dim)
    rng = np.random.default_rng(11)
    priv = np.array([0.88, 0.30, 1.0, 1.0, 1.0, 1.0, 0.25, 0.40], dtype=np.float32)
    trs = _make_priv_episode("arc_ep", 6, obs_dim, priv, rng=rng)
    ep = TrajectoryArchiveEpisode(
        episode_id="arc_ep",
        world_key="rand_mixed_hard_s3010",
        split="train",
        schedule_kind="B8",
        transitions=tuple(trs),
        metrics={"mission_pass": True},
    )
    arc_path = tmp_path / "priv_archive.npz"
    save_trajectory_archive([ep], arc_path)
    loaded = load_trajectory_archive(arc_path)
    assert len(loaded) == 1
    for orig, rest in zip(trs, loaded[0].transitions):
        assert rest.privileged_obs is not None and rest.next_privileged_obs is not None
        np.testing.assert_allclose(rest.privileged_obs, orig.privileged_obs, atol=1e-6)
        np.testing.assert_allclose(rest.next_privileged_obs, orig.next_privileged_obs, atol=1e-6)

    reencoded = _reencode_episode_for_sac(loaded[0], encoder=enc, world_model=None, envelope=env, mode=ControllerMode.RECURRENT_SAC)
    for orig, reb in zip(trs, reencoded):
        assert reb.privileged_obs is not None and reb.next_privileged_obs is not None
        np.testing.assert_allclose(reb.privileged_obs, orig.privileged_obs, atol=1e-6)
        np.testing.assert_allclose(reb.next_privileged_obs, orig.next_privileged_obs, atol=1e-6)

    gz_env = NinoAIGazeboEnv(envelope=env, assets_root=tmp_path / "gz")
    rt = NinoAIRuntime(
        envelope=env,
        mode=ControllerMode.CLASSICAL,
        history_buffer=CausalHistoryBuffer(env, medium_len=2),
        temporal_encoder=enc,
    )

    def _snap(t_s: float, sat_frac: float) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=t_s,
            receipt_s=t_s + 0.002,
            accel_xyz=(0.0, 0.0, 0.1),
            gyro_xyz=(0.0, 0.0, 0.0),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=6.0,
            wheel_r_rad_s=6.0,
            nominal_v_m_s=0.4,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.35,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
            includes_gravity=False,
            window_sat_frac=sat_frac,
        )

    step_counter = {"k": 0}
    ct_seq = [0.04, -0.08, 0.12]
    sat_seq = [0.1, 0.4, 0.8]

    def _fake_reset(*, world_key: str = "long_hall", session_dir: Any = None, max_attempts: int = 2) -> SensorSnapshot:
        gz_env._episode_start_s = 1.0
        return _snap(1.0, sat_seq[0])

    def _fake_step(
        cmd_exec: tuple[float, float],
        *,
        requested_alpha: float = 1.0,
        safety_safe: bool = True,
    ) -> tuple[SensorSnapshot, GazeboStepInfo]:
        k = step_counter["k"]
        step_counter["k"] += 1
        t_next = 1.0 + 0.05 * (k + 1)
        done = k >= 2
        info = GazeboStepInfo(
            stamp_s=t_next,
            progress_m=float(k + 1),
            truth_ct_m=ct_seq[k],
            est_ct_m=ct_seq[k],
            heading_err_rad=0.0,
            actual_v_m_s=0.4,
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
            pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
        )
        return _snap(t_next, sat_seq[min(k + 1, len(sat_seq) - 1)]), info

    gz_env.reset = _fake_reset  # type: ignore[method-assign]
    gz_env.step_world = _fake_step  # type: ignore[method-assign]

    collected_trs, _ = gz_env.collect_episode(rt, world_key="rand_mixed_hard_s3010", episode_id="stub_priv")
    assert len(collected_trs) == 3
    for idx, tr in enumerate(collected_trs):
        assert tr.privileged_obs is not None and tr.next_privileged_obs is not None
        assert tr.privileged_obs.shape == (PRIVILEGED_OBS_DIM,)
        np.testing.assert_allclose(tr.privileged_obs[:6], np.array(mixed_static, dtype=np.float32), atol=1e-6)
        if idx + 1 < len(collected_trs):
            np.testing.assert_allclose(tr.next_privileged_obs, collected_trs[idx + 1].privileged_obs, atol=1e-6)
        else:
            np.testing.assert_allclose(tr.next_privileged_obs, tr.privileged_obs, atol=1e-6)
    assert collected_trs[1].privileged_obs[6] == pytest.approx(ct_seq[0] / 0.20, abs=1e-6)
    assert collected_trs[1].privileged_obs[7] == pytest.approx(sat_seq[1], abs=1e-6)
