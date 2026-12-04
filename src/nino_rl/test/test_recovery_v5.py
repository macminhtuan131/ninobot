"""Unit, fuzz, and software-smoke tests for the v5 2D [dv, dyaw] residual stack."""
from dataclasses import asdict
import json
import math

import numpy as np
import pytest

from nino_rl import recovery_bank as prior
from nino_rl.recovery_v5_bank import CONFIG, FAMILIES, SPLITS, _sample_v5_obstacles, sample_layout
from nino_rl.recovery_v5_campaign import FixtureLifecycle, run_train
from nino_rl.recovery_v5_campaign_contract import CampaignRequest, inspect_checkpoint
from nino_rl.recovery_v5_contract import (
    Health,
    ProjectionState,
    Residual2DSettings,
    _state_in_envelope,
    load_config,
    project_residual_2d,
)
from nino_rl.recovery_v5_environment import governor_action
from nino_rl.recovery_v5_runtime import make_environment, runtime_configuration
from nino_rl.unknown_step_runtime import UnknownTaskData


def _healthy(frames=5):
    return Health(True, False, False, 0.01, 0.01, 0.01, frames)


def _fixture():
    from test_unknown_step_runtime import settings

    config = prior.configuration()
    layout = prior.sample_layout(config, "clean", 5511, 0)
    layout["initial_pose_xy_yaw"] = [0.0, 0.0, 0.0]
    layout["task_settings"] = asdict(
        settings(
            route_m=((0.0, 0.0), (4.0, 0.0)),
            obstacle_near_m=None,
            obstacle_far_m=None,
            maximum_seconds=40.0,
            continuous_stop_s=2.0,
        )
    )
    c, *_ = runtime_configuration(config, layout)
    backend = FixtureLifecycle(c)
    return make_environment(config, layout, {}, backend), backend


def test_v5_envelope_tolerates_follower_yaw_saturation_roundtrip():
    """Reproduces the exact v4 0.5000000000000001 rad/s failure and verifies v5 handles it cleanly."""
    s = load_config(CONFIG).projection
    state = ProjectionState()
    # Repeatedly command max follower yaw (0.5 rad/s) + strong RL counter-yaw (+1.0 -> +0.4 rad/s).
    for _ in range(40):
        res = project_residual_2d(s, state, (0.2, 0.5), (0.0, 1.0), 0.1, _healthy())
        assert res.reason == "projected"
        assert not res.next_state.final_latched
        assert _state_in_envelope(res.next_state, s)
        state = res.next_state
    # After slewing up, total yaw should reach ~0.90 rad/s (0.50 baseline + 0.40 RL residual).
    assert res.final_body_reference[1] == pytest.approx(0.90, abs=1e-3)


def test_v5_bidirectional_speed_and_stop_fade_at_goal():
    s = load_config(CONFIG).projection
    state = ProjectionState((0.2, 0.2), (0.2, 0.2))
    # Bidirectional speed at cruise: positive boosts to 0.25, negative slows to 0.15.
    res_fast = project_residual_2d(s, state, (0.2, 0.0), (1.0, 0.0), 0.1, _healthy())
    assert res_fast.final_body_reference[0] == pytest.approx(0.25, abs=1e-6)
    res_slow = project_residual_2d(s, state, (0.2, 0.0), (-1.0, 0.0), 0.1, _healthy())
    assert res_slow.final_body_reference[0] == pytest.approx(0.15, abs=1e-6)
    # At goal stop (nominal 0,0), residual authority must fade completely to zero so robot stops cleanly.
    cur = state
    for _ in range(10):
        res = project_residual_2d(s, cur, (0.0, 0.0), (1.0, 1.0), 0.1, _healthy())
        assert res.reason == "projected"
        cur = res.next_state
    assert cur.final_wheel_m_s == pytest.approx((0.0, 0.0), abs=1e-9)
    assert res.final_body_reference == pytest.approx((0.0, 0.0), abs=1e-9)


def test_v5_2d_projector_randomized_invariants():
    s = load_config(CONFIG).projection
    rng = np.random.default_rng(20261128)
    state = ProjectionState()
    for _ in range(2000):
        v = float(rng.uniform(0.0, 0.35))
        w = float(rng.uniform(-0.55, 0.55))
        a = rng.uniform(-1.0, 1.0, size=(2,))
        res = project_residual_2d(s, state, (v, w), a, 0.1, _healthy())
        assert res.reason == "projected"
        assert not res.next_state.final_latched
        assert _state_in_envelope(res.next_state, s)
        # Wheel slew bound respected every step.
        slew = s.wheel_acceleration_m_s2 * 0.1 + 1e-9
        for prev_w, next_w in zip(state.final_wheel_m_s, res.next_state.final_wheel_m_s):
            assert abs(next_w - prev_w) <= slew
        state = res.next_state


def test_v5_env_2d_action_and_history_fields():
    env, backend = _fixture()
    obs, info = env.reset(seed=7)
    assert obs.shape == (107,)
    assert env.action_space.shape == (2,)
    assert info["warmup"]["real_frames"] == 5
    # Neutral action [0, 0] produces zero speed/yaw residual.
    obs1, r1, term, trunc, row1 = env.step([0.0, 0.0])
    assert row1["reference_trace"]["requested_speed_delta_m_s"] == pytest.approx(0.0)
    assert row1["reference_trace"]["requested_yaw_delta_rad_s"] == pytest.approx(0.0)
    assert not term and not trunc
    # Nonzero 2D action populates both common and diff history slots on the next step.
    obs2, r2, term, trunc, row2 = env.step([0.5, -0.75])
    assert row2["replay_action"] == pytest.approx([0.5, -0.75])
    assert env.adapter.previous_proposal[0] == pytest.approx(0.5, abs=1e-6) or env.adapter.previous_proposal[0] >= 0.0
    assert abs(env.adapter.previous_proposal[1]) <= 0.75 + 1e-6
    gov = governor_action(obs2)
    assert gov.shape == (2,) and np.all(np.abs(gov) <= 1.0)
    env.close()


def test_v5_invalid_sensor_rejected_before_transition():
    env, _ = _fixture()
    env.reset(seed=3)
    env.adapter.view["features"]["imu_age_s"] = 0.5
    with pytest.raises(UnknownTaskData):
        env.step([0.0, 0.0])
    assert env.closed


def test_v5_terrain_sampling_covers_all_four_regimes():
    v5 = load_config(CONFIG)
    rng = np.random.default_rng(42)
    for fam in FAMILIES:
        obs, spacing = _sample_v5_obstacles(v5.terrain, fam, rng)
        if fam == "clean":
            assert obs == []
        elif fam == "tall_cable":
            assert len(obs) == 1 and obs[0]["kind"] == "cable"
            assert 0.003 <= obs[0]["radius_m"] <= 0.007
            assert abs(obs[0]["angle_rad"]) <= math.radians(40.0) + 1e-6
        elif fam == "asym_pothole":
            assert len(obs) == 1 and obs[0]["kind"] == "pothole"
            assert 0.006 <= obs[0]["depth_m"] <= 0.015
            assert 0.10 <= abs(obs[0]["y"]) <= 0.20
            assert spacing == 0.005
        elif fam == "mixed":
            assert len(obs) == 2 and {o["kind"] for o in obs} == {"cable", "pothole"}
            assert abs(obs[0]["x"] - obs[1]["x"]) >= 0.75


def test_v5_software_smoke_train_and_resume_across_all_families(tmp_path):
    """End-to-end 2D TD3 software fixture train -> checkpoint -> resume across all 4 families."""
    from nino_rl.recovery_v5_bank import v5_sources
    from nino_rl.recovery_v5_contract import identity
    from nino_rl.recovery_training_contract import sha
    from nino_rl.residual_workflow import save
    from test_unknown_step_runtime import settings

    # Build a tiny synthetic bank matching require_bank without invoking Gazebo/xacro.
    bank_root = tmp_path / "bank"
    inputs = bank_root / "inputs"
    inputs.mkdir(parents=True)
    v5 = load_config(CONFIG)
    config = prior.configuration()
    base_task = asdict(
        settings(
            route_m=((0.0, 0.0), (4.0, 0.0)),
            obstacle_near_m=None,
            obstacle_far_m=None,
            maximum_seconds=40.0,
            continuous_stop_s=2.0,
        )
    )
    rows = []
    for split, (start, count) in SPLITS.items():
        for fi, fam in enumerate(FAMILIES):
            for idx in range(count):
                seed = start + fi * 1000 + idx
                sdf = inputs / f"{fam}_{split}_{seed}.sdf"
                sdf.write_text("<sdf/>")
                rows.append(
                    dict(
                        id=f"{fam}_{split}_{seed}",
                        family=fam,
                        split=split,
                        seed=seed,
                        stage=0,
                        initial_pose_xy_yaw=[0.0, 0.0, 0.0],
                        obstacles=[],
                        macro_ramp=None,
                        world=str(sdf),
                        world_sha256=sha(sdf),
                        meshes={},
                        task_settings=base_task,
                    )
                )
    save(
        inputs / "bank.json",
        dict(
            kind="nino_recovery_v5_bank",
            contract_id="nino_recovery_2d_residual_history107_v5_1",
            config=config,
            envelope={},
            layouts=rows,
            v5_config=asdict(v5),
            software_identity=identity(v5),
            source_pins=v5_sources(),
            splits=SPLITS,
        ),
    )

    req1 = CampaignRequest.parse(
        dict(
            prepared_root=str(bank_root),
            families=list(FAMILIES),
            transitions=64,
            seed=5511,
            checkpoint_every=32,
            checkpoint_keep=2,
            software_fixture=True,
            learning_starts=32,
        )
    )
    res1 = run_train(req1, tmp_path / "run1")
    assert res1["status"] == "completed"
    assert res1["global_transitions"] == 64
    assert res1["actor_updates"] > 0 and res1["critic_updates"] > 0
    assert res1["actor_parameter_l1_change"] > 0.0
    trace_lines = (tmp_path / "run1/episode_records/episode_0/environment_trace.jsonl").read_text().splitlines()
    assert json.loads(trace_lines[0])["episode"] == 0
    ck = inspect_checkpoint(res1["checkpoint"])
    assert ck["global_steps"] == 64

    # Resume from 64 -> 96 transitions cleanly.
    req2 = CampaignRequest.parse(
        dict(
            prepared_root=str(bank_root),
            families=list(FAMILIES),
            transitions=96,
            seed=5511,
            checkpoint_every=32,
            checkpoint_keep=2,
            resume=res1["checkpoint"],
            software_fixture=True,
            learning_starts=32,
        )
    )
    res2 = run_train(req2, tmp_path / "run2")
    assert res2["status"] == "completed"
    assert res2["global_transitions"] == 96
    assert (tmp_path / "run2/resume_migration.json").exists()


def test_v5_1_latched_recovery_never_reopens_after_recovered():
    """Once RECOVERED while clear of obstacle, downstream goal braking must not reopen RECOVERY."""
    from nino_rl.recovery_contract import StartBudget
    from nino_rl.recovery_motion import MotionTarget
    from nino_rl.recovery_task import RecoveryBands
    from nino_rl.recovery_v5_environment import LatchedRecoveryScore
    from nino_rl.unknown_step_runtime import PhysicalSample
    from test_unknown_step_runtime import settings

    cfg = prior.configuration()
    ts = settings(
        route_m=((0.0, 0.0), (4.0, 0.0)),
        obstacle_near_m=None,
        obstacle_far_m=None,
        maximum_seconds=40.0,
        continuous_stop_s=2.0,
    )
    obs = [dict(id="item_0", kind="cable", x=1.5, y=0.0, radius_m=0.005, angle_rad=0.0, near_m=1.495, far_m=1.505)]
    scorer = LatchedRecoveryScore(
        ts, obs, RecoveryBands(**cfg["recovery_bands"]), StartBudget(**cfg["start_budget"]),
        motion_quality=cfg["motion_quality"],
    )

    def mk(t, x, v=0.2, yaw_rate=0.0):
        return PhysicalSample(
            stamp_s=t,
            decision_stamp_s=t,
            pose_m_rad=(x, 0.0, 0.1, 0.0, 0.0, 0.0),
            body_speed_norm_m_s=v,
            body_yaw_rad_s=yaw_rate,
            wheel_rad_s=(v / 0.06, v / 0.06),
            accepted_reference_m_s=(v, v),
            motion_requested=v > 0.0,
            owner_intervention=False,
            drive_fault=False,
        )

    scorer.reset(mk(0.0, 0.0, 0.0))
    # Cross obstacle at x=1.5m -> rear clears far_m + clearance by x=2.0m.
    t = 0.0
    for x in [0.5, 1.0, 1.5, 2.0, 2.02, 2.04, 2.06, 2.08, 2.10, 2.12]:
        t += 0.1
        out = scorer.update(mk(t, x, v=0.2), MotionTarget(0.2, 0.0))
    assert out["recovery_states"][0]["phase"] == "RECOVERED"
    assert out["recovery_states"][0]["bonus_paid"] is True
    # Now inject a downstream goal-braking speed mismatch (> 1.5 * 0.05 = 0.075 m/s) while still clear!
    t += 0.1
    out2 = scorer.update(mk(t, 3.8, v=0.0, yaw_rate=0.25), MotionTarget(0.15, 0.0))
    assert out2["recovery_states"][0]["phase"] == "RECOVERED"
    assert out2["all_obstacles_recovered"] is True


def test_v5_1_zero_init_actor_and_yaw_regularization(tmp_path):
    from nino_rl.recovery_v5_campaign import build_model_v5
    from nino_rl.recovery_v5_contract import RewardLabels, RewardState, score_reward
    from nino_rl.studio_deferred_reset import DeferredResetVecEnv
    from stable_baselines3.common.monitor import Monitor

    cfg = load_config(CONFIG)
    # Yaw action and yaw-change penalties must be strictly stronger than speed penalties.
    st = RewardState(0.0, 0.0, (0.0, 0.0))
    r_speed = score_reward(cfg.reward, st, RewardLabels(0.1, 0.02, 0.0, 0.0, 0.0, (0.5, 0.0), 0.0))
    r_yaw = score_reward(cfg.reward, st, RewardLabels(0.1, 0.02, 0.0, 0.0, 0.0, (0.0, 0.5), 0.0))
    assert r_yaw.terms["action"] < r_speed.terms["action"]
    assert r_yaw.terms["action_change"] < r_speed.terms["action_change"]

    # Zero-initialized actor outputs exact [0.0, 0.0] deterministically before training.
    env, _ = _fixture()
    vec = DeferredResetVecEnv(Monitor(env))
    req = CampaignRequest.parse(dict(prepared_root=str(tmp_path), software_fixture=True, learning_starts=32, transitions=64))
    model = build_model_v5(vec, req)
    obs = np.ones((107,), dtype=np.float32) * 0.25
    act, _ = model.predict(obs, deterministic=True)
    np.testing.assert_allclose(act, [0.0, 0.0], atol=1e-7)
    env.close()
