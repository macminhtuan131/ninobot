from __future__ import annotations

import math
import sys

import numpy as np
import pytest
import torch

import nino_ai
from nino_ai.contracts import (
    CONTRACT_ID,
    CONTRACT_VERSION,
    FEATURE_DIM,
    FEATURE_NAMES,
    FEATURE_SCALES,
    FEATURE_UNITS,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.history import (
    CLIP_LIMIT,
    CausalHistoryBuffer,
    GRUTemporalEncoder,
    MultiTimescaleEncoder,
    extract_physics_features,
    extract_physics_features_from_dict,
)
from nino_ai.world_model import WorldModelTrajectory, split_trajectories

G = 9.80665


def _make_snapshot(
    *,
    stamp_s: float = 1.0,
    receipt_s: float | None = None,
    accel_xyz: tuple[float, float, float] | None = None,
    gyro_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    roll_rad: float = 0.0,
    pitch_rad: float = 0.0,
    wheel_l_rad_s: float = 3.2,
    wheel_r_rad_s: float = 3.2,
    nominal_v_m_s: float = 0.20,
    nominal_yaw_rad_s: float = 0.0,
    prev_requested_alpha: float = 1.0,
    prev_accepted_v_m_s: float = 0.20,
    prev_accepted_yaw_rad_s: float = 0.0,
    imu_age_s: float = 0.01,
    wheel_age_s: float = 0.01,
    command_age_s: float = 0.02,
    motor_load_proxy: float = 0.2,
    permission: bool = True,
    emergency_stop: bool = False,
    fault: bool = False,
    sensors_fresh: bool = True,
    includes_gravity: bool = True,
) -> SensorSnapshot:
    if accel_xyz is None:
        if includes_gravity:
            accel_xyz = (
                -G * math.sin(pitch_rad),
                G * math.cos(pitch_rad) * math.sin(roll_rad),
                G * math.cos(pitch_rad) * math.cos(roll_rad),
            )
        else:
            accel_xyz = (0.0, 0.0, 0.0)
    return SensorSnapshot(
        stamp_s=stamp_s,
        receipt_s=stamp_s + 0.005 if receipt_s is None else receipt_s,
        accel_xyz=accel_xyz,
        gyro_xyz=gyro_xyz,
        roll_rad=roll_rad,
        pitch_rad=pitch_rad,
        wheel_l_rad_s=wheel_l_rad_s,
        wheel_r_rad_s=wheel_r_rad_s,
        nominal_v_m_s=nominal_v_m_s,
        nominal_yaw_rad_s=nominal_yaw_rad_s,
        prev_requested_alpha=prev_requested_alpha,
        prev_accepted_v_m_s=prev_accepted_v_m_s,
        prev_accepted_yaw_rad_s=prev_accepted_yaw_rad_s,
        imu_age_s=imu_age_s,
        wheel_age_s=wheel_age_s,
        command_age_s=command_age_s,
        motor_load_proxy=motor_load_proxy,
        permission=permission,
        emergency_stop=emergency_stop,
        fault=fault,
        sensors_fresh=sensors_fresh,
        includes_gravity=includes_gravity,
    )


def test_zero_ros_imports() -> None:
    assert "rclpy" not in sys.modules
    assert nino_ai.CONTRACT_ID == CONTRACT_ID


def test_operating_envelope_validation_and_contract_identity() -> None:
    env = OperatingEnvelope()
    assert env.hardware_authorized is False
    assert env.wheel_radius_l_m == pytest.approx(0.0625)
    assert env.wheel_track_m == pytest.approx(0.34273666)

    with pytest.raises(ValueError):
        OperatingEnvelope(min_alpha=0.8, max_alpha=0.5)
    with pytest.raises(ValueError):
        OperatingEnvelope(control_dt_s=0.20, max_step_gap_s=0.15)
    with pytest.raises(ValueError):
        OperatingEnvelope(max_forward_m_s=0.50, wheel_speed_m_s=0.40)
    with pytest.raises(ValueError):
        OperatingEnvelope(max_tilt_rad=math.pi / 2.0)
    with pytest.raises(ValueError):
        OperatingEnvelope(max_epistemic_uncertainty=-1.0)
    with pytest.raises(ValueError):
        OperatingEnvelope(hardware_authorized=1)  # type: ignore[arg-type]

    id_a = contract_identity(env)
    id_b = contract_identity(OperatingEnvelope())
    assert id_a == id_b
    assert id_a["contract_id"] == CONTRACT_ID
    assert id_a["contract_version"] == CONTRACT_VERSION
    assert len(id_a["sha256"]) == 64

    id_changed = contract_identity(OperatingEnvelope(max_forward_m_s=0.35))
    assert id_changed["sha256"] != id_a["sha256"]

    id_extra = contract_identity(env, extra={"model": "gru_v1"})
    assert id_extra["sha256"] != id_a["sha256"]


def test_feature_schema_ordering_units_scales_and_yaw_consistency_naming() -> None:
    assert FEATURE_DIM == 18
    assert len(FEATURE_NAMES) == 18
    assert set(FEATURE_UNITS.keys()) == set(FEATURE_NAMES)
    assert set(FEATURE_SCALES.keys()) == set(FEATURE_NAMES)
    assert all(scale > 0.0 for scale in FEATURE_SCALES.values())
    assert "yaw_consistency_rad_s" in FEATURE_NAMES
    assert not any("slip" in name.lower() for name in FEATURE_NAMES)

    env = OperatingEnvelope()
    snap = _make_snapshot(
        wheel_l_rad_s=2.0,
        wheel_r_rad_s=4.0,
        gyro_xyz=(0.1, -0.2, 0.25),
    )
    feat = extract_physics_features(snap, None, env)
    idx = {name: i for i, name in enumerate(FEATURE_NAMES)}
    expected_yaw_wheel = (4.0 * env.wheel_radius_r_m - 2.0 * env.wheel_radius_l_m) / env.wheel_track_m
    assert feat.raw[idx["yaw_wheel_rad_s"]] == pytest.approx(expected_yaw_wheel)
    assert feat.raw[idx["yaw_consistency_rad_s"]] == pytest.approx(expected_yaw_wheel - 0.25)


def test_gravity_compensation_and_clipping() -> None:
    env = OperatingEnvelope()
    tilted_rest = _make_snapshot(roll_rad=0.25, pitch_rad=-0.20, includes_gravity=True)
    feat_rest = extract_physics_features(tilted_rest, None, env)
    idx = {name: i for i, name in enumerate(FEATURE_NAMES)}
    assert feat_rest.raw[idx["vertical_accel_m_s2"]] == pytest.approx(0.0, abs=1e-6)
    assert feat_rest.raw[idx["accel_rms_m_s2"]] == pytest.approx(0.0, abs=1e-6)

    bump_accel = (
        tilted_rest.accel_xyz[0] - 2.5 * math.sin(-0.20),
        tilted_rest.accel_xyz[1] + 2.5 * math.cos(-0.20) * math.sin(0.25),
        tilted_rest.accel_xyz[2] + 2.5 * math.cos(-0.20) * math.cos(0.25),
    )
    tilted_bump = _make_snapshot(
        stamp_s=1.1,
        roll_rad=0.25,
        pitch_rad=-0.20,
        accel_xyz=bump_accel,
        includes_gravity=True,
    )
    feat_bump = extract_physics_features(tilted_bump, tilted_rest, env)
    assert feat_bump.raw[idx["vertical_accel_m_s2"]] == pytest.approx(2.5, abs=1e-5)
    assert feat_bump.raw[idx["vertical_jerk_m_s3"]] == pytest.approx(25.0, abs=1e-4)

    extreme = _make_snapshot(accel_xyz=(0.0, 0.0, G + 100.0), gyro_xyz=(50.0, -50.0, 0.0))
    feat_extreme = extract_physics_features(extreme, None, env)
    assert all(-CLIP_LIMIT <= v <= CLIP_LIMIT for v in feat_extreme.normalized)
    assert feat_extreme.normalized[idx["vertical_accel_m_s2"]] == pytest.approx(CLIP_LIMIT)
    assert feat_extreme.normalized[idx["pitch_rate_rad_s"]] == pytest.approx(-CLIP_LIMIT)


def test_privileged_field_and_invalid_sensor_rejection() -> None:
    env = OperatingEnvelope()
    snap = _make_snapshot()
    payload = {
        "stamp_s": snap.stamp_s,
        "receipt_s": snap.receipt_s,
        "accel_xyz": snap.accel_xyz,
        "gyro_xyz": snap.gyro_xyz,
        "roll_rad": snap.roll_rad,
        "pitch_rad": snap.pitch_rad,
        "wheel_l_rad_s": snap.wheel_l_rad_s,
        "wheel_r_rad_s": snap.wheel_r_rad_s,
        "nominal_v_m_s": snap.nominal_v_m_s,
        "nominal_yaw_rad_s": snap.nominal_yaw_rad_s,
        "prev_requested_alpha": snap.prev_requested_alpha,
        "prev_accepted_v_m_s": snap.prev_accepted_v_m_s,
        "prev_accepted_yaw_rad_s": snap.prev_accepted_yaw_rad_s,
        "imu_age_s": snap.imu_age_s,
        "wheel_age_s": snap.wheel_age_s,
        "command_age_s": snap.command_age_s,
    }
    valid_vec = extract_physics_features_from_dict(payload, None, env)
    assert len(valid_vec.normalized) == FEATURE_DIM

    privileged = dict(payload, terrain_friction=0.4)
    with pytest.raises(ValueError, match="Unexpected or privileged"):
        extract_physics_features_from_dict(privileged, None, env)
    with pytest.raises(ValueError, match="Unexpected or privileged"):
        extract_physics_features(dict(payload, ground_truth_pose=(1.0, 2.0, 0.0)), None, env)

    with pytest.raises(ValueError):
        extract_physics_features(_make_snapshot(imu_age_s=-0.01), None, env)
    with pytest.raises(ValueError):
        extract_physics_features(_make_snapshot(roll_rad=float("nan")), None, env)


def test_causal_history_buffer_startup_and_resets() -> None:
    env = OperatingEnvelope(max_step_gap_s=0.15)
    buf = CausalHistoryBuffer(env, medium_len=5, multi_timescale=False)

    for i in range(4):
        batch = buf.push(_make_snapshot(stamp_s=1.0 + 0.1 * i))
        assert not batch.ready
        assert batch.real_frames == i + 1
        assert batch.medium.shape == (5, FEATURE_DIM)
        assert batch.fast is None and batch.slow is None

    ready_batch = buf.push(_make_snapshot(stamp_s=1.4))
    assert ready_batch.ready
    assert ready_batch.real_frames == 5
    assert ready_batch.reset_reason is None

    dup_batch = buf.push(_make_snapshot(stamp_s=1.4))
    assert not dup_batch.ready
    assert dup_batch.real_frames == 0
    assert dup_batch.reset_reason == "duplicate_timestamp"

    for i in range(5):
        ready_batch = buf.push(_make_snapshot(stamp_s=2.0 + 0.1 * i))
    assert ready_batch.ready

    rev_batch = buf.push(_make_snapshot(stamp_s=2.3))
    assert not rev_batch.ready
    assert rev_batch.real_frames == 0
    assert rev_batch.reset_reason == "reversed_timestamp"

    for i in range(5):
        ready_batch = buf.push(_make_snapshot(stamp_s=3.0 + 0.1 * i))
    assert ready_batch.ready

    gap_batch = buf.push(_make_snapshot(stamp_s=4.0))
    assert not gap_batch.ready
    assert gap_batch.real_frames == 0
    assert gap_batch.reset_reason == "timestamp_gap"

    for i in range(5):
        recovered = buf.push(_make_snapshot(stamp_s=4.1 + 0.1 * i))
    assert recovered.ready
    assert recovered.real_frames == 5

    bad_batch = buf.push(_make_snapshot(stamp_s=4.6, roll_rad=float("nan")))
    assert not bad_batch.ready
    assert bad_batch.real_frames == 0
    assert bad_batch.reset_reason == "invalid_sensor"


def test_multi_timescale_buffer_causality_and_immutability() -> None:
    env = OperatingEnvelope()
    buf = CausalHistoryBuffer(env, medium_len=6, multi_timescale=True, fast_len=6, slow_len=4, slow_stride=2)
    assert buf.required_frames == 8

    for i in range(8):
        batch = buf.push(_make_snapshot(stamp_s=1.0 + 0.1 * i, motor_load_proxy=0.1 * i))
    assert batch.ready
    assert batch.fast is not None and batch.fast.shape == (6, FEATURE_DIM)
    assert batch.medium.shape == (6, FEATURE_DIM)
    assert batch.slow is not None and batch.slow.shape == (4, FEATURE_DIM)

    saved_medium = batch.medium.copy()
    saved_slow = batch.slow.copy()
    with pytest.raises(ValueError):
        batch.medium[0, 0] = 99.0

    idx_load = FEATURE_NAMES.index("motor_load_proxy")
    assert batch.slow[-1, idx_load] == pytest.approx(0.5 * (0.6 + 0.7), abs=1e-5)

    next_batch = buf.push(_make_snapshot(stamp_s=1.8, motor_load_proxy=4.0))
    assert next_batch.ready
    np.testing.assert_allclose(batch.medium, saved_medium)
    np.testing.assert_allclose(batch.slow, saved_slow)


def test_gru_and_multi_timescale_encoders_shapes_resets_and_causality() -> None:
    torch.manual_seed(7)
    gru = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    gru.eval()

    x_seq = torch.randn(2, 6, FEATURE_DIM)
    z_seq, h_seq = gru(x_seq)
    assert z_seq.shape == (2, 16)
    assert h_seq.shape == (1, 2, 32)

    h_step = gru.reset_state(batch_size=2)
    z_step = None
    for t in range(6):
        z_step, h_step = gru(x_seq[:, t, :], h_step)
    assert z_step is not None
    assert torch.allclose(z_seq, z_step, atol=1e-5)

    h_reset = gru.reset_state(batch_size=2)
    z_fresh_a, _ = gru(x_seq[:, 0, :], h_reset)
    z_fresh_b, _ = gru(x_seq[:, 0, :], gru.reset_state(batch_size=2))
    assert torch.allclose(z_fresh_a, z_fresh_b, atol=1e-6)

    mt = MultiTimescaleEncoder(feature_dim=FEATURE_DIM, fast_dim=16, medium_dim=24, slow_dim=16, latent_dim=20)
    mt.eval()
    z_mt, h_mt = mt(x_seq)
    assert z_mt.shape == (2, 20)
    assert h_mt.medium.shape == (1, 2, 24)
    assert h_mt.slow.shape == (1, 2, 16)

    x_perturbed = x_seq.clone()
    x_perturbed[:, 4:, :] += 10.0
    fast_base = mt.fast_sequence_features(x_seq)
    fast_pert = mt.fast_sequence_features(x_perturbed)
    assert torch.allclose(fast_base[:, :4, :], fast_pert[:, :4, :], atol=1e-6)
    assert not torch.allclose(fast_base[:, 4:, :], fast_pert[:, 4:, :], atol=1e-4)

    h_s = mt.reset_state(batch_size=2)
    z_s1, h_s1 = mt(x_seq[:, 0, :], hidden=h_s)
    z_s2, _ = mt(x_seq[:, 0, :], hidden=mt.reset_state(batch_size=2))
    assert z_s1.shape == (2, 20)
    assert h_s1.fast_window is not None
    assert torch.allclose(z_s1, z_s2, atol=1e-6)


def test_trajectory_split_episode_isolation() -> None:
    rng = np.random.default_rng(0)
    trajs = []
    for ep in range(20):
        for seg in range(2):
            trajs.append(
                WorldModelTrajectory(
                    episode_id=f"ep_{ep:02d}",
                    latent_z=rng.normal(size=(5, 8)).astype(np.float32),
                    states=rng.normal(size=(6, 7)).astype(np.float32),
                    cmds=rng.uniform(0.0, 0.3, size=(5, 2)).astype(np.float32),
                    stalled=np.zeros(5, dtype=np.float32),
                )
            )
    tr, va, te = split_trajectories(trajs, train_frac=0.7, val_frac=0.15, seed=42)
    tr_eps = {t.episode_id for t in tr}
    va_eps = {t.episode_id for t in va}
    te_eps = {t.episode_id for t in te}
    assert tr_eps and va_eps and te_eps
    assert tr_eps.isdisjoint(va_eps)
    assert tr_eps.isdisjoint(te_eps)
    assert va_eps.isdisjoint(te_eps)
    assert len(tr) + len(va) + len(te) == len(trajs)

    transitions = [
        ReplayTransition(
            episode_id=f"rep_{ep}",
            step_index=step,
            stamp_s=float(step) * 0.1,
            features=np.zeros(FEATURE_DIM, dtype=np.float32),
            pred_state=np.zeros(7, dtype=np.float32),
            accepted_cmd=(0.2, 0.0),
            next_pred_state=np.zeros(7, dtype=np.float32),
            stalled=False,
        )
        for ep in range(10)
        for step in range(4)
    ]
    r_tr, r_va, r_te = split_trajectories(transitions, train_frac=0.6, val_frac=0.2, seed=3)
    assert {r.episode_id for r in r_tr}.isdisjoint({r.episode_id for r in r_va})
    assert {r.episode_id for r in r_tr}.isdisjoint({r.episode_id for r in r_te})
    assert {r.episode_id for r in r_va}.isdisjoint({r.episode_id for r in r_te})
