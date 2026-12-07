from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import torch

import nino_ai
from nino_ai.config_loader import load_experiment_config
from nino_ai.contracts import (
    FEATURE_DIM,
    FEATURE_NAMES,
    PRED_STATE_DIM,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.eval_randomized_quality import (
    HELD_OUT_RANDOMIZED_WORLDS,
    evaluate_quality_gates,
    run_randomized_quality_eval,
)
from nino_ai.gazebo_env import (
    GRAVITY_M_S2,
    CorridorPoseEstimate,
    NinoAIGazeboEnv,
    NominalPathFollower,
    PathFollowerConfig,
)
from nino_ai.gazebo_trainer import (
    DEFAULT_GOVERNOR_PRESETS,
    GovernorPreset,
    TrajectoryArchiveEpisode,
    _build_val_counterfactual_pairs,
    _generate_dyna_rollout_episodes,
    build_randomized_collect_plan,
    build_randomized_rl_schedule,
    make_governor_from_preset,
    save_world_model_bundle,
    stage_calibrate,
    stage_collect,
    stage_train_rl,
)
from nino_ai.history import GRUTemporalEncoder, extract_physics_features
from nino_ai.learning import RecurrentSAC, RecurrentSACConfig
from nino_ai.ood_worlds import ID_WORLD_SPECS, OOD_SCENARIO_SPECS, prepare_world_assets
from nino_ai.randomized_worlds import (
    ACTIVE_X_MAX,
    ACTIVE_X_MIN,
    GOAL_SAFE_X_MIN,
    MAX_POTHOLE_SLOPE_DEG,
    RANDOMIZED_FAMILIES,
    RANDOMIZED_TIERS,
    SPAWN_SAFE_X_MAX,
    TIER_FRICTION_RANGES,
    RandomizedCable,
    RandomizedPotholeCavity,
    RandomizedPotholeZone,
    RandomizedWorldLayout,
    parse_randomized_world_key,
    randomized_world_bucket,
    sample_randomized_layout,
    validate_layout,
    write_pothole_zone_obj,
)
from nino_ai.runtime import ControllerMode, NinoAIRuntime
from nino_ai.world_model import (
    NinoWorldEnsemble,
    NominalClosedLoopDynamics,
    WorldModelTrajectory,
    evaluate_counterfactual_accuracy,
)

NINO_AI_ROOT = Path(__file__).resolve().parents[1]
RANDOMIZED_CFG_PATH = NINO_AI_ROOT / "config" / "gazebo_randomized_075ms.yaml"


def _parse_obj(path: Path) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("v "):
            _, x, y, z = line.split()[:4]
            verts.append((float(x), float(y), float(z)))
        elif line.startswith("f "):
            parts = [int(tok.split("/")[0]) - 1 for tok in line.split()[1:4]]
            faces.append((parts[0], parts[1], parts[2]))
    return np.asarray(verts, dtype=np.float64), faces


def test_parse_world_key_bucket_and_layout_invariants_across_seeds() -> None:
    assert parse_randomized_world_key("rand_mixed_medium_s1001") == ("mixed", "medium", 1001)
    assert parse_randomized_world_key("rand_cables_hard_s0") == ("cables", "hard", 0)
    assert parse_randomized_world_key("long_hall") is None
    assert parse_randomized_world_key("rand_unknown_easy_s1") is None
    assert parse_randomized_world_key("rand_mixed_extreme_s1") is None
    assert parse_randomized_world_key("rand_mixed_easy_s-1") is None

    assert randomized_world_bucket("rand_mixed_hard_s9005") == "rand_mixed"
    assert randomized_world_bucket("rand_cables_easy_s42") == "rand_cables"
    assert randomized_world_bucket("long_hall") == "long_hall"
    assert randomized_world_bucket("ramp_7cm") == "ramp_7cm"

    assert ACTIVE_X_MIN == pytest.approx(1.00)
    assert ACTIVE_X_MAX == pytest.approx(10.05)
    assert SPAWN_SAFE_X_MAX == pytest.approx(0.95)
    assert TIER_FRICTION_RANGES == {
        "easy": (0.88, 1.05),
        "medium": (0.82, 1.05),
        "hard": (0.78, 1.05),
    }

    seen_payloads = {"easy": 0, "medium": 0, "hard": 0}
    seeds = list(range(100, 140))
    for family in RANDOMIZED_FAMILIES:
        for tier in RANDOMIZED_TIERS:
            mu_lo, mu_hi = TIER_FRICTION_RANGES[tier]
            for seed in seeds:
                layout = sample_randomized_layout(family, tier, seed)
                assert layout == sample_randomized_layout(family, tier, seed)
                validate_layout(layout)
                assert mu_lo <= layout.friction_mu <= mu_hi

                if layout.payload is not None:
                    seen_payloads[tier] += 1
                    px, py, pz = layout.payload.xyz
                    assert -0.05 <= px <= 0.06
                    assert -0.04 <= py <= 0.04
                    assert pz == pytest.approx(0.11)
                    if tier == "medium":
                        assert 0.8 <= layout.payload.mass_kg <= 1.8
                    elif tier == "hard":
                        assert 1.5 <= layout.payload.mass_kg <= 2.6

                for r in layout.ramps:
                    assert ACTIVE_X_MIN <= r.x_start < r.x_end <= ACTIVE_X_MAX
                    assert r.x_start > SPAWN_SAFE_X_MAX and r.x_end < GOAL_SAFE_X_MIN
                for z in layout.pothole_zones:
                    assert ACTIVE_X_MIN <= z.x_start < z.x_end <= ACTIVE_X_MAX
                    assert z.x_start > SPAWN_SAFE_X_MAX and z.x_end < GOAL_SAFE_X_MIN
                for c in layout.cables:
                    assert ACTIVE_X_MIN <= c.x_m <= ACTIVE_X_MAX
                    max_yaw = 27.0 if tier == "hard" else 24.0
                    assert -max_yaw <= c.yaw_deg <= max_yaw
                    max_r = 0.0155 if tier == "hard" else 0.01375
                    assert 0.005 <= c.radius_m <= max_r

                if family == "mixed":
                    assert 1 <= len(layout.ramps) <= 2
                    assert len(layout.pothole_zones) == 1
                    assert 4 <= len(layout.cables) <= 7

    assert seen_payloads["easy"] == 0
    assert seen_payloads["medium"] > 0
    assert seen_payloads["hard"] > 0

    bad_crossing = RandomizedWorldLayout(
        world_key="rand_cables_easy_s1",
        family="cables",
        tier="easy",
        seed=1,
        friction_mu=0.95,
        cables=(
            RandomizedCable(x_m=3.0, radius_m=0.01, yaw_deg=20.0, is_orange=True),
            RandomizedCable(x_m=3.6, radius_m=0.01, yaw_deg=-20.0, is_orange=True),
        ),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="cross or too close"):
        validate_layout(bad_crossing)

    bad_spawn_cable = RandomizedWorldLayout(
        world_key="rand_cables_hard_s1",
        family="cables",
        tier="hard",
        seed=1,
        friction_mu=0.80,
        cables=(RandomizedCable(x_m=0.90, radius_m=0.01, yaw_deg=0.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="outside"):
        validate_layout(bad_spawn_cable)

    bad_spawn_diagonal = RandomizedWorldLayout(
        world_key="rand_cables_hard_s2",
        family="cables",
        tier="hard",
        seed=2,
        friction_mu=0.80,
        cables=(RandomizedCable(x_m=1.00, radius_m=0.01, yaw_deg=20.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="safe spawn"):
        validate_layout(bad_spawn_diagonal)

    bad_friction = RandomizedWorldLayout(
        world_key="rand_cables_hard_s3",
        family="cables",
        tier="hard",
        seed=3,
        friction_mu=0.70,
        cables=(RandomizedCable(x_m=2.0, radius_m=0.01, yaw_deg=0.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="friction_mu"):
        validate_layout(bad_friction)

    hard_steep = RandomizedWorldLayout(
        world_key="rand_cables_hard_s4",
        family="cables",
        tier="hard",
        seed=4,
        friction_mu=0.80,
        cables=(RandomizedCable(x_m=3.0, radius_m=0.0155, yaw_deg=27.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    validate_layout(hard_steep)

    med_too_thick = RandomizedWorldLayout(
        world_key="rand_cables_medium_s4",
        family="cables",
        tier="medium",
        seed=4,
        friction_mu=0.85,
        cables=(RandomizedCable(x_m=3.0, radius_m=0.0155, yaw_deg=20.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="radius"):
        validate_layout(med_too_thick)

    med_too_steep = RandomizedWorldLayout(
        world_key="rand_cables_medium_s5",
        family="cables",
        tier="medium",
        seed=5,
        friction_mu=0.85,
        cables=(RandomizedCable(x_m=3.0, radius_m=0.013, yaw_deg=27.0, is_orange=True),),
        ramps=(),
        pothole_zones=(),
    )
    with pytest.raises(ValueError, match="yaw"):
        validate_layout(med_too_steep)


def test_write_pothole_zone_obj_watertight_and_bounded_slope(tmp_path: Path) -> None:
    zone = RandomizedPotholeZone(
        name="pothole_zone_01",
        x_start=2.0,
        x_end=4.6,
        cavities=(
            RandomizedPotholeCavity(kind="circle", x_center=2.65, y_center=0.19, depth_m=0.020, outer_diameter_m=0.40),
            RandomizedPotholeCavity(kind="circle", x_center=3.35, y_center=-0.20, depth_m=0.020, outer_diameter_m=0.40),
            RandomizedPotholeCavity(kind="trench", x_center=4.05, y_center=0.0, depth_m=0.020, outer_diameter_m=0.36),
        ),
    )
    obj_path = write_pothole_zone_obj(zone, tmp_path / "zone.obj", seed=1234)
    assert obj_path.is_file()

    verts, faces = _parse_obj(obj_path)
    assert np.all(np.isfinite(verts))
    assert verts[:, 0].min() == pytest.approx(2.0, abs=1e-6)
    assert verts[:, 0].max() == pytest.approx(4.6, abs=1e-6)
    assert verts[:, 1].min() == pytest.approx(-1.0, abs=1e-6)
    assert verts[:, 1].max() == pytest.approx(1.0, abs=1e-6)
    assert verts[:, 2].min() == pytest.approx(0.0, abs=1e-6)
    assert 0.022 <= verts[:, 2].max() <= 0.0265

    # Verify recessed cavity floor near z ~ 0.004 m inside circular cavity center.
    near_cav = verts[
        (verts[:, 2] > 0.0)
        & (np.abs(verts[:, 0] - 2.65) <= 0.05)
        & (np.abs(verts[:, 1] - 0.19) <= 0.05)
    ]
    assert near_cav.size > 0
    assert 0.001 <= float(near_cav[:, 2].min()) <= 0.007

    # Watertight oriented closed 2-manifold check: every directed edge has an exact opposite twin once.
    half_edges: Counter[tuple[int, int]] = Counter()
    max_top_slope = 0.0
    signed_vol_6 = 0.0
    for a, b, c in faces:
        half_edges[(a, b)] += 1
        half_edges[(b, c)] += 1
        half_edges[(c, a)] += 1
        p0, p1, p2 = verts[a], verts[b], verts[c]
        n = np.cross(p1 - p0, p2 - p0)
        signed_vol_6 += float(np.dot(p0, n))
        if n[2] > 1e-12:
            slope = math.degrees(math.acos(max(-1.0, min(1.0, float(n[2]) / float(np.linalg.norm(n))))))
            max_top_slope = max(max_top_slope, slope)

    assert all(cnt == 1 for cnt in half_edges.values())
    assert all(half_edges[(v, u)] == 1 for (u, v) in half_edges)
    assert signed_vol_6 > 0.0
    assert max_top_slope <= MAX_POTHOLE_SLOPE_DEG


def test_prepare_world_assets_randomized_mixed_world(tmp_path: Path) -> None:
    assets = prepare_world_assets("rand_mixed_medium_s1001", tmp_path)
    assert assets.world_key == "rand_mixed_medium_s1001"
    assert assets.world_sdf.is_file()
    assert assets.physics_dt_s == pytest.approx(0.001)

    layout_json = tmp_path / "layout.json"
    assert layout_json.is_file()
    layout_data = json.loads(layout_json.read_text(encoding="utf-8"))
    assert layout_data["world_key"] == "rand_mixed_medium_s1001"
    assert len(layout_data["cables"]) >= 4
    assert len(layout_data["ramps"]) >= 1
    assert len(layout_data["pothole_zones"]) == 1

    root = ET.parse(assets.world_sdf).getroot()
    world_el = root.find("world")
    assert world_el is not None and world_el.attrib.get("name") == "long_hall"
    assert float(world_el.findtext("physics/real_time_factor") or "1.0") == pytest.approx(0.0)

    model_names = [m.attrib.get("name", "") for m in world_el.findall("model")]
    assert "enclosed_hall" in model_names
    assert "cable_bumps" in model_names
    assert any(name.startswith(("ramp_7cm_", "arch_ramp_7cm_")) for name in model_names)
    assert any(name.startswith("pothole_zone_") for name in model_names)

    mesh_uris = [(u.text or "").strip() for u in root.iter("uri")]
    assert any(u.endswith(("ramp_7cm.obj", "arch_ramp_7cm.obj")) for u in mesh_uris)
    assert any("pothole_zone_" in u and u.endswith(".obj") for u in mesh_uris)
    for uri in mesh_uris:
        assert uri.startswith("file://")
        assert Path(uri[len("file://") :]).is_file()


def test_randomized_config_and_governor_min_alpha_floor() -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
    assert cfg.envelope.min_alpha == pytest.approx(0.72)
    assert cfg.envelope.max_alpha == pytest.approx(1.0)
    assert cfg.envelope.max_sensor_age_s == pytest.approx(0.16)
    assert cfg.sac.init_alpha == pytest.approx(0.05)
    assert cfg.sac.actor_lr == pytest.approx(0.0008)
    assert cfg.sac.critic_lr == pytest.approx(0.0008)
    assert cfg.sac.alpha_lr == pytest.approx(0.003)
    assert cfg.sac.target_entropy == pytest.approx(-0.5)
    assert cfg.reward.progress_weight == pytest.approx(12.0)
    assert cfg.reward.speed_scale_m_s == pytest.approx(0.18)
    assert cfg.reward.speed_weight == pytest.approx(0.15)
    assert cfg.reward.cross_scale_m == pytest.approx(0.06)
    assert cfg.reward.cross_weight == pytest.approx(1.40)
    assert cfg.reward.impact_scale_m_s2 == pytest.approx(4.0)
    assert cfg.reward.impact_weight == pytest.approx(0.70)
    assert cfg.reward.pitch_rate_weight == pytest.approx(0.25)
    assert cfg.reward.roll_rate_weight == pytest.approx(0.25)
    assert cfg.reward.stall_penalty_per_s == pytest.approx(2.50)
    assert cfg.reward.success_bonus == pytest.approx(45.0)
    assert cfg.reward.failure_penalty == pytest.approx(45.0)
    assert cfg.gazebo.kp_y == pytest.approx(3.20)
    assert cfg.gazebo.kp_yaw == pytest.approx(2.60)
    assert cfg.gazebo.kd_yaw == pytest.approx(0.24)
    assert cfg.governor.horizon == 4
    assert cfg.governor.num_mc_samples == 32
    assert cfg.governor.max_cvar_cost == pytest.approx(12.0)
    assert cfg.governor.max_epistemic_uncertainty == pytest.approx(4.5)
    assert cfg.governor.max_stall_prob == pytest.approx(0.75)
    assert cfg.governor.lambda_action == pytest.approx(3.0)
    assert cfg.governor.lambda_smooth == pytest.approx(0.75)
    assert cfg.governor.progress_weight == pytest.approx(4.5)
    assert cfg.governor.lambda_risk == pytest.approx(0.65)
    assert cfg.governor.weights.impact_scale_m_s2 == pytest.approx(8.0)
    assert cfg.training.wm_hidden_dim == 64
    assert cfg.training.updates_per_episode == 24
    assert cfg.training.total_episodes == 60

    dynamics = NominalClosedLoopDynamics(dt_s=cfg.envelope.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dynamics,
    )
    by_name = {p.name: p for p in DEFAULT_GOVERNOR_PRESETS}
    assert set(by_name) == {"balanced", "smooth", "agile", "conservative", "rl_shield", "rl_adaptive"}
    assert by_name["rl_shield"] == GovernorPreset(
        name="rl_shield",
        max_cvar_cost=12.0,
        lambda_risk=0.65,
        progress_weight=4.5,
        min_alpha_floor=0.78,
        lambda_action=3.5,
        lambda_smooth=0.85,
    )
    assert by_name["rl_adaptive"] == GovernorPreset(
        name="rl_adaptive",
        max_cvar_cost=14.0,
        lambda_risk=0.50,
        progress_weight=5.5,
        min_alpha_floor=0.80,
        lambda_action=2.5,
        lambda_smooth=0.75,
    )

    for preset in DEFAULT_GOVERNOR_PRESETS:
        gov = make_governor_from_preset(wm, cfg.envelope, cfg.governor, preset)
        assert gov.candidate_generator.min_alpha_floor >= cfg.envelope.min_alpha
        expected_la = preset.lambda_action if preset.lambda_action is not None else cfg.governor.lambda_action
        expected_ls = preset.lambda_smooth if preset.lambda_smooth is not None else cfg.governor.lambda_smooth
        assert gov.config.lambda_action == pytest.approx(expected_la)
        assert gov.config.lambda_smooth == pytest.approx(expected_ls)

    gov_shield = make_governor_from_preset(wm, cfg.envelope, cfg.governor, by_name["rl_shield"])
    gov_adaptive = make_governor_from_preset(wm, cfg.envelope, cfg.governor, by_name["rl_adaptive"])
    assert gov_shield.config.lambda_smooth == pytest.approx(0.85)
    assert gov_adaptive.config.lambda_smooth == pytest.approx(0.75)

    gov_from_map = make_governor_from_preset(
        wm,
        cfg.envelope,
        cfg.governor,
        {
            "name": "rl_shield",
            "max_cvar_cost": 12.0,
            "lambda_risk": 0.65,
            "progress_weight": 4.5,
            "min_alpha_floor": 0.78,
            "lambda_action": 3.5,
            "lambda_smooth": 0.85,
        },
    )
    assert gov_from_map.config.lambda_action == pytest.approx(3.5)
    assert gov_from_map.config.lambda_smooth == pytest.approx(0.85)


def test_randomized_curriculum_collect_and_train_rl_with_stub(tmp_path: Path) -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
    plan = build_randomized_collect_plan(12, 1, seed=42)
    val_worlds = {w for _, w, split, _, _ in plan if split == "val"}
    assert {
        "long_hall",
        "ramp_7cm",
        "pothole_2cm",
        "rand_mixed_medium_s9101",
        "rand_mixed_hard_s9102",
        "rand_cables_hard_s9103",
    }.issubset(val_worlds)

    rl_sched = build_randomized_rl_schedule(20, seed=42)
    assert len(rl_sched) == 20
    # Ensure no train world collides with held-out evaluation seeds 9001..9006 or val 9101..9103.
    reserved = set(HELD_OUT_RANDOMIZED_WORLDS) | {
        "rand_mixed_medium_s9101",
        "rand_mixed_hard_s9102",
        "rand_cables_hard_s9103",
    }
    assert set(rl_sched).isdisjoint(reserved)

    def _make_stub_transitions(ep_id: str, obs_dim: int, steps: int = 8) -> list[ReplayTransition]:
        out: list[ReplayTransition] = []
        for t in range(steps):
            out.append(
                ReplayTransition(
                    episode_id=ep_id,
                    step_index=t,
                    stamp_s=float(t) * 0.1,
                    features=np.zeros(FEATURE_DIM, dtype=np.float32),
                    pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
                    accepted_cmd=(0.65, 0.0),
                    next_pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
                    stalled=False,
                    reward=1.5,
                    done=(t == steps - 1),
                    requested_alpha=0.90,
                    nominal_cmd=(0.75, 0.0),
                    obs=np.zeros(obs_dim, dtype=np.float32),
                    next_obs=np.zeros(obs_dim, dtype=np.float32),
                    requested_action=np.array([0.5], dtype=np.float32),
                    accepted_action=np.array([0.5], dtype=np.float32),
                    governor_intervened=False,
                    terminated=(t == steps - 1),
                    truncated=False,
                )
            )
        return out

    class _StubEnv:
        def __init__(self) -> None:
            self.seen_worlds: list[str] = []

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
            self.seen_worlds.append(world_key)
            trs = _make_stub_transitions(episode_id, cfg.sac.obs_dim)
            metrics = {
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "infeasibility_stop": False,
                "progress_m": 11.0,
                "duration_s": 16.0,
                "steps": len(trs),
                "avg_speed_m_s": 0.68,
                "speed_scale_mean": 0.91,
                "requested_alpha_mean": 0.91,
                "governor_intervened_pct": 10.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": 2.4,
                "truth_ct_max_cm": 5.0,
                "est_ct_rmse_cm": 2.1,
                "heading_rmse_deg": 1.8,
                "ay_rms": 0.8,
                "ay_peak": 3.0,
                "az_rms": 1.9,
                "az_peak": 7.5,
                "jerk_rms": 40.0,
                "roll_rate_rms": 0.15,
                "pitch_rate_rms": 0.25,
                "ep_reward": 24.0,
            }
            return trs, metrics

        def evaluate_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            seed: int = 0,
            session_dir: Path | None = None,
            max_attempts: int = 3,
        ) -> dict[str, Any]:
            _, metrics = self.collect_episode(
                runtime,
                world_key=world_key,
                episode_id=f"eval_{world_key}",
                deterministic=True,
                seed=seed,
                session_dir=session_dir,
            )
            return metrics

        def close(self) -> None:
            return None

    stub = _StubEnv()
    archive = stage_collect(
        cfg,
        tmp_path,
        collect_episodes=4,
        val_episodes_per_world=1,
        seed=7,
        curriculum="randomized",
        env=stub,  # type: ignore[arg-type]
    )
    assert archive.is_file()
    assert any(w.startswith("rand_") for w in stub.seen_worlds)

    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    dyn = NominalClosedLoopDynamics(dt_s=cfg.envelope.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dyn,
    )
    wm_bundle = tmp_path / "world_model" / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_bundle,
        encoder=enc,
        world_model=wm,
        dynamics=dyn,
        envelope=cfg.envelope,
        contract_sha256=cfg.contract["sha256"],
        metrics={"counterfactual_ranking_accuracy": 0.78},
    )

    rl_dir = stage_train_rl(
        cfg,
        tmp_path,
        wm_bundle_path=wm_bundle,
        archive_path=archive,
        mode=ControllerMode.RMBRL_RG,
        total_episodes=4,
        updates_per_episode=1,
        wm_finetune_every=0,
        curriculum="randomized",
        device="cpu",
        seed=7,
        env=stub,  # type: ignore[arg-type]
    )
    layouts_jsonl = rl_dir / "episode_layouts.jsonl"
    assert layouts_jsonl.is_file()
    records = [json.loads(line) for line in layouts_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(records) == 4
    assert any(rec["world_bucket"].startswith("rand_") and rec["layout"] is not None for rec in records)

    stub.seen_worlds.clear()
    shield_preset = next(p for p in DEFAULT_GOVERNOR_PRESETS if p.name == "rl_shield")
    cal_path = stage_calibrate(
        cfg,
        tmp_path,
        wm_bundle_path=wm_bundle,
        rl_dir=rl_dir,
        presets=(shield_preset,),
        curriculum="randomized",
        device="cpu",
        seed=7,
        env=stub,  # type: ignore[arg-type]
        resume=False,
    )
    assert cal_path.is_file()
    assert stub.seen_worlds == [
        "long_hall",
        "ramp_7cm",
        "pothole_2cm",
        "rand_mixed_medium_s9101",
        "rand_cables_hard_s9103",
    ]


def test_eval_randomized_quality_gates_and_stub_runner(tmp_path: Path) -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)

    # Prepare minimal valid checkpoint + world model bundle for B4 and B8 arms.
    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    dyn = NominalClosedLoopDynamics(dt_s=cfg.envelope.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dyn,
    )
    wm_bundle = tmp_path / "wm" / "world_model_bundle.pt"
    save_world_model_bundle(
        wm_bundle,
        encoder=enc,
        world_model=wm,
        dynamics=dyn,
        envelope=cfg.envelope,
        contract_sha256=cfg.contract["sha256"],
        metrics={"counterfactual_ranking_accuracy": 0.76},
    )
    sac = RecurrentSAC(cfg.sac, contract_sha256=cfg.contract["sha256"], envelope=cfg.envelope, seed=1)
    rl_ckpt = tmp_path / "rl" / "model.pt"
    sac.save_checkpoint(rl_ckpt, cfg.contract)

    class _FakeEvalEnv:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, int]] = []

        def evaluate_episode(
            self,
            runtime: Any,
            *,
            world_key: str,
            seed: int = 0,
            session_dir: Path | None = None,
            max_attempts: int = 3,
        ) -> dict[str, Any]:
            arm_mode = runtime.mode.value
            self.calls.append((arm_mode, world_key, seed))

            # B8 passes every gate; B4 intentionally fails id_ct_under_3_5cm and ood_s1_ge_66.
            mission_pass = True
            if arm_mode == "B4" and world_key == "S1_payload_heavy_asym" and seed in (100, 101):
                mission_pass = False
            if arm_mode == "B8" and world_key == "rand_cables_hard_s9006":
                mission_pass = False  # 5/6 = 83.33% -> passes rand_pass_ge_83
            if arm_mode == "B8" and world_key == "S1_payload_heavy_asym" and seed == 100:
                mission_pass = False  # 2/3 = 66.67% -> passes ood_s1_ge_66
            if arm_mode == "B8" and world_key == "S3_unseen_cables_ood" and seed == 100:
                mission_pass = False  # 2/3 = 66.67% -> passes ood_s3_ge_66

            az_rms = 4.2 if arm_mode == "B0" else (3.1 if arm_mode == "B8" else 3.4)
            ct_rmse = 3.1 if arm_mode in ("B0", "B8") else 3.9
            return {
                "outcome": "SUCCEEDED" if mission_pass else "FAILED",
                "mission_pass": mission_pass,
                "infeasibility_stop": False,
                "progress_m": 11.0 if mission_pass else 6.0,
                "duration_s": 16.5,
                "steps": 165,
                "avg_speed_m_s": 0.66,
                "speed_scale_mean": 0.90,
                "requested_alpha_mean": 0.90,
                "governor_intervened_pct": 12.0 if arm_mode == "B8" else 0.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": ct_rmse,
                "truth_ct_max_cm": ct_rmse * 1.9,
                "est_ct_rmse_cm": ct_rmse * 0.9,
                "heading_rmse_deg": 2.0,
                "ay_rms": 0.9,
                "ay_peak": 4.0,
                "az_rms": az_rms,
                "az_peak": az_rms * 5.0,
                "jerk_rms": 55.0,
                "roll_rate_rms": 0.2,
                "pitch_rate_rms": 0.3,
                "ep_reward": 28.0 if mission_pass else -10.0,
            }

        def close(self) -> None:
            return None

    eval_out = tmp_path / "quality_eval"
    stub_env = _FakeEvalEnv()
    scorecard = run_randomized_quality_eval(
        cfg,
        eval_out,
        arms=("B0", "B4", "B8"),
        id_seeds=3,
        ood_seeds=3,
        base_seed=100,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        wm_metrics={"counterfactual_ranking_accuracy": 0.76},
        device="cpu",
        env=stub_env,  # type: ignore[arg-type]
    )

    expected_per_arm = len(ID_WORLD_SPECS) * 3 + len(HELD_OUT_RANDOMIZED_WORLDS) + len(OOD_SCENARIO_SPECS) * 3
    assert len(stub_env.calls) == 3 * expected_per_arm

    assert (eval_out / "quality_scorecard.json").is_file()
    assert (eval_out / "QUALITY_REPORT.md").is_file()
    assert (eval_out / "checkpoints").is_dir()

    b8_gates = scorecard["arms"]["B8"]["gates"]
    assert b8_gates == {
        "id_pass_100": True,
        "id_ct_under_3_5cm": True,
        "id_az_beats_b0": True,
        "rand_pass_ge_83": True,
        "ood_s1_ge_66": True,
        "ood_s2_100": True,
        "ood_s3_ge_66": True,
        "wm_cf_rank_ge_70": True,
    }
    assert scorecard["arms"]["B8"]["all_passed"] is True

    b4_gates = scorecard["arms"]["B4"]["gates"]
    assert b4_gates["id_ct_under_3_5cm"] is False
    assert b4_gates["ood_s1_ge_66"] is False
    assert scorecard["arms"]["B4"]["all_passed"] is False
    assert scorecard["overall_passed"] is False

    # Resuming on the same out_dir must hit checkpoints without running a single new episode.
    stub_env.calls.clear()
    resumed = run_randomized_quality_eval(
        cfg,
        eval_out,
        arms=("B0", "B4", "B8"),
        id_seeds=3,
        ood_seeds=3,
        base_seed=100,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        wm_metrics={"counterfactual_ranking_accuracy": 0.65},
        device="cpu",
        env=stub_env,  # type: ignore[arg-type]
    )
    assert len(stub_env.calls) == 0
    assert resumed["arms"]["B8"]["gates"]["wm_cf_rank_ge_70"] is False

    # Direct evaluate_quality_gates call without wm_metrics omits wm_cf_rank_ge_70 cleanly.
    rows = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((eval_out / "checkpoints").glob("*.json"))
    ]
    direct = evaluate_quality_gates(rows, wm_metrics=None, target_arms=("B8",), out_dir=tmp_path / "direct")
    assert "wm_cf_rank_ge_70" not in direct["arms"]["B8"]["gates"]
    assert direct["arms"]["B8"]["all_passed"] is True
    assert (tmp_path / "direct" / "quality_scorecard.json").is_file()
    assert (tmp_path / "direct" / "QUALITY_REPORT.md").is_file()

    # Package-level re-exports resolve cleanly.
    assert nino_ai.HELD_OUT_RANDOMIZED_WORLDS == HELD_OUT_RANDOMIZED_WORLDS
    assert nino_ai.parse_randomized_world_key is parse_randomized_world_key


def test_build_pred_state_clamps_impact_az() -> None:
    def _snap(az: float) -> SensorSnapshot:
        return SensorSnapshot(
            stamp_s=1.0,
            receipt_s=1.002,
            accel_xyz=(0.0, 0.0, az),
            gyro_xyz=(0.05, -0.04, 0.02),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=6.0,
            wheel_r_rad_s=6.0,
            nominal_v_m_s=0.4,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=0.4,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.2,
            includes_gravity=False,
        )

    v_accel_idx = FEATURE_NAMES.index("vertical_accel_m_s2")
    for raw_az, expected_impact in ((370.0, 15.0), (-370.0, 15.0), (4.2, 4.2)):
        snap = _snap(raw_az)
        feat = extract_physics_features(snap)
        assert feat.raw[v_accel_idx] == pytest.approx(raw_az)
        pred_state = NinoAIRuntime._build_pred_state(snap, feat.raw)
        assert pred_state[5] == pytest.approx(expected_impact)


def test_build_causal_snapshot_uses_filtered_imu_when_available(tmp_path: Path) -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
    gz_env = NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=tmp_path / "gz")

    class _Stamp:
        def __init__(self, t_s: float) -> None:
            self.sec = int(math.floor(t_s))
            self.nanosec = int(round((t_s - self.sec) * 1e9))

    class _Header:
        def __init__(self, t_s: float) -> None:
            self.stamp = _Stamp(t_s)

    class _Vec3:
        def __init__(self, x: float, y: float, z: float) -> None:
            self.x, self.y, self.z = x, y, z

    class _ImuMsg:
        def __init__(self, t_s: float, az: float) -> None:
            self.header = _Header(t_s)
            self.linear_acceleration = _Vec3(0.0, 0.0, az)
            self.angular_velocity = _Vec3(0.01, -0.02, 0.03)

    gz_env._episode_start_s = 1.0
    gz_env._last_cmd_s = 1.0
    gz_env._latest_imu = _ImuMsg(1.001, GRAVITY_M_S2 + 370.0)

    snap_raw = gz_env._build_causal_snapshot(stamp_s=1.01)
    assert snap_raw.includes_gravity is True
    assert snap_raw.accel_xyz[2] == pytest.approx(GRAVITY_M_S2 + 370.0)

    gz_env.imu_tracker.append(1.000, (0.0, 0.0, GRAVITY_M_S2), (0.0, 0.0, 0.0, 1.0), (0.01, -0.02, 0.03))
    rec = gz_env.imu_tracker.append(1.001, (0.0, 0.0, GRAVITY_M_S2 + 370.0), (0.0, 0.0, 0.0, 1.0), (0.01, -0.02, 0.03))

    snap_filt = gz_env._build_causal_snapshot(stamp_s=1.01)
    assert snap_filt.includes_gravity is False
    assert snap_filt.accel_xyz == pytest.approx(rec.filtered_acc)
    assert abs(snap_filt.accel_xyz[2]) < 15.0
    feat = extract_physics_features(snap_filt, envelope=cfg.envelope)
    assert feat.raw[FEATURE_NAMES.index("vertical_accel_m_s2")] == pytest.approx(rec.filtered_acc[2])


def test_val_counterfactual_pairs_spatial_alignment_multi_world_and_crn() -> None:
    dt_s = 0.10
    horizon = 5
    worlds = ("w0_cables", "w1_ramp", "w2_pothole")
    val_eps: list[TrajectoryArchiveEpisode] = []
    val_trajs: list[WorldModelTrajectory] = []

    for w_idx, world_key in enumerate(worlds):
        for tag, speed, length, bump_az in (("fast", 0.80, 45, 8.0), ("slow", 0.40, 95, 3.0)):
            ep_id = f"{world_key}_{tag}"
            states = np.zeros((length + 1, PRED_STATE_DIM), dtype=np.float32)
            states[:, 0] = speed
            x_pos = np.arange(length + 1, dtype=np.float64) * speed * dt_s
            bump_mask = (x_pos >= 1.80) & (x_pos <= 2.20)
            states[bump_mask, 5] = bump_az
            cmds = np.tile(np.array([[speed, 0.0]], dtype=np.float32), (length, 1))
            latent_z = np.zeros((length, 4), dtype=np.float32)
            latent_z[:, 0] = float(w_idx)
            stalled = np.zeros(length, dtype=np.float32)

            val_eps.append(
                TrajectoryArchiveEpisode(
                    episode_id=ep_id,
                    world_key=world_key,
                    split="val",
                    schedule_kind="B0" if tag == "fast" else "alpha_075",
                    transitions=(),
                    metrics={},
                )
            )
            val_trajs.append(
                WorldModelTrajectory(
                    episode_id=ep_id,
                    latent_z=latent_z,
                    states=states,
                    cmds=cmds,
                    stalled=stalled,
                )
            )

    pairs = _build_val_counterfactual_pairs(val_eps, val_trajs, horizon=horizon, max_pairs=9, dt_s=dt_s)
    assert len(pairs) == 9
    world_counts = Counter(int(round(float(p.latent_z[0]))) for p in pairs)
    assert world_counts == {0: 3, 1: 3, 2: 3}

    bump_pairs = [p for p in pairs if float(np.max(p.gt_states_a[:, 5])) > 5.0]
    assert len(bump_pairs) == 3
    for p in bump_pairs:
        assert float(np.max(p.gt_states_b[:, 5])) == pytest.approx(3.0)

    ens = NinoWorldEnsemble(latent_dim=4, ensemble_size=3, hidden_dim=16)
    seen_seeds: list[int | None] = []
    orig_rollout = ens.rollout

    def _spy_rollout(*args: Any, **kwargs: Any) -> Any:
        seen_seeds.append(kwargs.get("seed"))
        return orig_rollout(*args, **kwargs)

    ens.rollout = _spy_rollout  # type: ignore[method-assign]
    evaluate_counterfactual_accuracy(ens, pairs[:2], num_mc_samples=4, seed=17)
    assert seen_seeds == [17, 17, 18, 18]


def test_recurrent_sac_learns_state_dependent_policy_and_roundtrips_init_alpha(tmp_path: Path) -> None:
    obs_dim = 8
    env = OperatingEnvelope(min_alpha=0.72, max_alpha=1.0)
    cid = contract_identity(env)
    sac_cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=1,
        hidden_dim=32,
        mlp_dim=32,
        seq_len=8,
        burn_in=2,
        batch_size=32,
        actor_lr=3e-3,
        critic_lr=3e-3,
        alpha_lr=3e-3,
        init_alpha=0.05,
        target_entropy=-0.5,
    )
    agent = RecurrentSAC(sac_cfg, contract_sha256=cid["sha256"], envelope=env, seed=17)
    assert agent.alpha == pytest.approx(0.05, rel=1e-5)
    assert agent.critic.action_embed_dim == max(16, sac_cfg.mlp_dim // 4)

    rng = np.random.default_rng(17)
    for ep_idx in range(36):
        regime = 1.0 if (ep_idx % 2 == 0) else -1.0
        trs: list[ReplayTransition] = []
        ep_id = f"regime_ep_{ep_idx:03d}"
        for t in range(12):
            obs = np.zeros(obs_dim, dtype=np.float32)
            obs[0] = regime
            obs[1:] = rng.normal(0.0, 0.05, size=obs_dim - 1).astype(np.float32)
            next_obs = np.zeros(obs_dim, dtype=np.float32)
            next_obs[0] = regime
            next_obs[1:] = rng.normal(0.0, 0.05, size=obs_dim - 1).astype(np.float32)
            act_val = float(rng.uniform(-1.0, 1.0))
            reward = float(regime * act_val)
            act_arr = np.array([act_val], dtype=np.float32)
            trs.append(
                ReplayTransition(
                    episode_id=ep_id,
                    step_index=t,
                    stamp_s=0.1 * t,
                    features=np.zeros(FEATURE_DIM, dtype=np.float32),
                    pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
                    accepted_cmd=(0.65, 0.0),
                    next_pred_state=np.zeros(PRED_STATE_DIM, dtype=np.float32),
                    stalled=False,
                    reward=reward,
                    done=(t == 11),
                    requested_alpha=0.86,
                    nominal_cmd=(0.75, 0.0),
                    obs=obs,
                    next_obs=next_obs,
                    requested_action=act_arr,
                    accepted_action=act_arr,
                    governor_intervened=False,
                    terminated=False,
                    truncated=(t == 11),
                )
            )
        agent.replay_buffer.add_episode(trs)

    for _ in range(120):
        diag = agent.update()
        assert all(math.isfinite(v) for v in diag.values())

    actions_a: list[float] = []
    actions_b: list[float] = []
    for regime_val, bucket in ((1.0, actions_a), (-1.0, actions_b)):
        for trial in range(6):
            h = agent.reset_actor_state(1)
            prev_a = np.zeros(1, dtype=np.float32)
            for _ in range(6):
                obs = np.zeros(obs_dim, dtype=np.float32)
                obs[0] = regime_val
                obs[1:] = rng.normal(0.0, 0.05, size=obs_dim - 1).astype(np.float32)
                act, _, h = agent.select_action(obs, prev_a, h, deterministic=True)
                prev_a = act
            bucket.append(float(prev_a[0]))

    mean_a = float(np.mean(actions_a))
    mean_b = float(np.mean(actions_b))
    assert mean_a - mean_b > 0.5, f"Expected regime separation > 0.5, got mean_A={mean_a:.3f}, mean_B={mean_b:.3f}"

    ckpt_path = tmp_path / "sac_v4.pt"
    agent.save_checkpoint(ckpt_path, cid)
    reloaded = RecurrentSAC.load_checkpoint(ckpt_path, cid["sha256"])
    assert reloaded.config.init_alpha == pytest.approx(0.05)
    assert reloaded.alpha == pytest.approx(agent.alpha, rel=1e-6)
    for k, v in agent.critic.action_embed.state_dict().items():
        assert torch.allclose(v, reloaded.critic.action_embed.state_dict()[k])

    legacy_payload = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    legacy_payload["config"].pop("init_alpha", None)
    legacy_path = tmp_path / "sac_legacy.pt"
    torch.save(legacy_payload, legacy_path)
    reloaded_legacy = RecurrentSAC.load_checkpoint(legacy_path, cid["sha256"])
    assert reloaded_legacy.config.init_alpha == pytest.approx(1.0)
    assert reloaded_legacy.alpha == pytest.approx(agent.alpha, rel=1e-6)

    with pytest.raises(ValueError, match="init_alpha"):
        RecurrentSACConfig(obs_dim=obs_dim, init_alpha=0.0)


def test_nominal_path_follower_steering_priority_saturation() -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
    env = cfg.envelope
    follower = NominalPathFollower(
        PathFollowerConfig(
            cruise_m_s=cfg.gazebo.cruise_m_s,
            route_length_m=cfg.gazebo.route_length_m,
            kp_y=cfg.gazebo.kp_y,
            kp_yaw=cfg.gazebo.kp_yaw,
            kd_yaw=cfg.gazebo.kd_yaw,
        )
    )
    kick_pose = CorridorPoseEstimate(
        x_m=4.0,
        y_m=0.18,
        yaw_rad=0.35,
        v_m_s=0.70,
        yaw_rate_rad_s=0.40,
        scan_valid=True,
    )
    v_nom, yaw_nom = follower.compute_command(kick_pose, elapsed_s=3.0, envelope=env)
    assert abs(yaw_nom) > 1.25
    assert abs(yaw_nom) <= env.max_yaw_rad_s
    assert 0.0 <= v_nom <= env.max_forward_m_s
    assert abs(v_nom) + 0.5 * env.wheel_track_m * abs(yaw_nom) <= env.wheel_speed_m_s + 1e-9

    assert PathFollowerConfig().kp_y == pytest.approx(2.60)
    assert PathFollowerConfig().kp_yaw == pytest.approx(2.20)
    assert PathFollowerConfig().kd_yaw == pytest.approx(0.18)


def test_dyna_rollouts_use_envelope_alpha_bounds_and_within_episode_variation() -> None:
    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
    env = cfg.envelope
    enc = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    )
    dyn = NominalClosedLoopDynamics(dt_s=env.control_dt_s)
    wm = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dyn,
    )
    trs = [
        ReplayTransition(
            episode_id="seed_ep",
            step_index=t,
            stamp_s=0.1 * t,
            features=np.zeros(FEATURE_DIM, dtype=np.float32),
            pred_state=np.array([0.70, 0.0, 0.0, 0.0, 0.0, 0.2, 0.1], dtype=np.float32),
            accepted_cmd=(0.70, 0.0),
            next_pred_state=np.array([0.70, 0.0, 0.0, 0.0, 0.0, 0.2, 0.1], dtype=np.float32),
            stalled=False,
            reward=1.0,
            done=(t == 5),
            requested_alpha=0.90,
            nominal_cmd=(0.75, 0.0),
        )
        for t in range(6)
    ]
    seed_ep = TrajectoryArchiveEpisode(
        episode_id="seed_ep",
        world_key="long_hall",
        split="train",
        schedule_kind="B0",
        transitions=tuple(trs),
        metrics={},
    )
    dyna_eps = _generate_dyna_rollout_episodes(
        [seed_ep],
        encoder=enc,
        world_model=wm,
        envelope=env,
        mode=ControllerMode.RMBRL_RG,
        count=10,
        horizon=6,
        seed=13,
    )
    assert len(dyna_eps) == 10
    varying_odd_found = False
    for d_idx, ep_trs in enumerate(dyna_eps):
        alphas = [tr.requested_alpha for tr in ep_trs]
        assert all(env.min_alpha - 1e-6 <= a <= env.max_alpha + 1e-6 for a in alphas)
        if d_idx % 2 == 0:
            assert len(set(round(a, 6) for a in alphas)) == 1
        elif len(set(round(a, 6) for a in alphas)) > 1:
            varying_odd_found = True
    assert varying_odd_found
