from __future__ import annotations

import json
import math
import sys

import numpy as np

from nino_ai.contracts import FEATURE_DIM, OperatingEnvelope
from nino_ai.experiments import (
    ClosedLoopTerrainFixture,
    TerrainScenario,
    TerrainSegment,
    _train_sac_policy,
    build_terrain_bank,
    run_staged_ablation,
)
from nino_ai.governor import GovernorConfig
from nino_ai.history import GRUTemporalEncoder
from nino_ai.runtime import ControllerMode


def test_terrain_bank_splits_and_closed_loop_fixture_tradeoffs() -> None:
    bank = build_terrain_bank(seed=42)
    assert set(bank.keys()) == {"train", "val", "heldout"}

    train_ids = {s.scenario_id for s in bank["train"]}
    val_ids = {s.scenario_id for s in bank["val"]}
    heldout_ids = {s.scenario_id for s in bank["heldout"]}
    assert train_ids.isdisjoint(val_ids)
    assert train_ids.isdisjoint(heldout_ids)
    assert val_ids.isdisjoint(heldout_ids)

    expected_categories = {
        "flat",
        "cable",
        "pothole",
        "asymmetric_pothole",
        "ramp_up",
        "ramp_down",
        "low_friction",
        "heavy_payload",
        "caster_snag",
        "mixed",
    }
    assert {s.category for s in bank["train"]} == expected_categories
    assert {s.category for s in bank["heldout"]} == expected_categories

    assert ClosedLoopTerrainFixture.fixture_kind == "closed_loop_software_physics_fixture"
    assert ClosedLoopTerrainFixture.calibrated_to_gazebo is False

    env = OperatingEnvelope()
    cable_sc = next(s for s in bank["heldout"] if s.category == "cable")

    def run_const_alpha(alpha: float) -> float:
        fx = ClosedLoopTerrainFixture(cable_sc, envelope=env, seed=13)
        peak_az = 0.0
        for _ in range(180):
            nom = fx.nominal_mission_cmd()
            _, info = fx.step((nom[0] * alpha, nom[1]), requested_alpha=alpha)
            peak_az = max(peak_az, abs(info.vertical_accel_m_s2))
            if info.terminated or info.truncated:
                break
        return peak_az

    fast_peak = run_const_alpha(1.0)
    slow_peak = run_const_alpha(0.5)
    assert fast_peak > 1.5 * slow_peak


def test_run_staged_ablation_quick_end_to_end(tmp_path) -> None:
    receipt = run_staged_ablation(tmp_path, seed=7, quick=True)

    receipt_path = tmp_path / "ablation_receipt.json"
    assert receipt_path.exists()
    loaded = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert loaded["fixture_kind"] == "closed_loop_software_physics_fixture"
    assert loaded["scenario_splits"]["train_val_disjoint"] is True
    assert loaded["scenario_splits"]["train_heldout_disjoint"] is True
    assert loaded["scenario_splits"]["val_heldout_disjoint"] is True
    assert loaded["stage3_collection"]["wm_split_disjoint"] is True
    assert loaded["stage3_collection"]["wm_val_uses_val_scenarios"] is True
    assert loaded["stage3_collection"]["num_wm_train_episodes"] == len(loaded["scenario_splits"]["train_ids"]) * 2
    assert loaded["stage3_collection"]["num_wm_val_episodes"] == len(loaded["scenario_splits"]["val_ids"]) * 2

    pred = loaded["prediction"]
    assert pred["val_loss"] < pred["initial_val_loss"]
    assert math.isfinite(pred["heldout_1step_rmse"]) and pred["heldout_1step_rmse"] > 0.0
    assert math.isfinite(pred["heldout_multistep_rmse"]) and pred["heldout_multistep_rmse"] > 0.0
    assert 0.0 <= pred["val_1step_coverage_90"] <= 1.0
    assert 0.0 <= pred["heldout_1step_coverage_90"] <= 1.0
    assert 0.0 <= pred["heldout_coverage_90"] <= 1.0
    assert -1.0 <= pred["counterfactual_spearman"] <= 1.0
    assert 0.0 <= pred["counterfactual_ranking_accuracy"] <= 1.0

    expected_arms = ("B0", "B1", "B4", "B6", "B8")
    assert set(loaded["arms"].keys()) == set(expected_arms)
    heldout_count = len(loaded["scenario_splits"]["heldout_ids"])

    for arm_name in expected_arms:
        arm = loaded["arms"][arm_name]
        assert len(arm["per_scenario"]) == heldout_count
        for group in ("stability", "tracking", "productivity", "safety"):
            assert group in arm
            for val in arm[group].values():
                assert math.isfinite(float(val))
        assert 0.0 <= arm["productivity"]["success_rate"] <= 1.0

    lat = loaded["latency"]
    for key in ("mean_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "deadline_ms", "deadline_violation_rate"):
        assert math.isfinite(lat[key])
    assert lat["mean_ms"] > 0.0
    assert lat["num_measured_steps"] >= 190.0
    assert "rclpy" not in sys.modules


def test_truncated_episode_replay_has_distinct_bootstrap_next_obs() -> None:
    env = OperatingEnvelope()
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=16, latent_dim=8)
    encoder.eval()
    short_moving = TerrainScenario(
        scenario_id="tr_short_trunc",
        split="train",
        category="flat",
        route_length_m=4.0,
        cruise_m_s=0.30,
        deadline_s=1.6,
        segments=(TerrainSegment("flat", 0.0, 4.0),),
    )

    sac, _ = _train_sac_policy(
        mode=ControllerMode.RECURRENT_SAC,
        train_scenarios=(short_moving,),
        envelope=env,
        encoder=encoder,
        world_model=None,
        governor_config=GovernorConfig(horizon=4, num_mc_samples=32),
        num_episodes=2,
        updates_per_episode=1,
        seed=13,
    )

    assert sac.replay_buffer.num_episodes == 2
    seen_truncated = 0
    for ep in sac.replay_buffer.episodes:
        last = ep[-1]
        if last.truncated and not last.terminated:
            seen_truncated += 1
            assert last.obs is not None and last.next_obs is not None
            assert np.all(np.isfinite(last.next_obs))
            assert not np.allclose(last.next_obs, last.obs, atol=1e-4)
    assert seen_truncated == 2

