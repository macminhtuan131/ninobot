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
    PRIVILEGED_OBS_DIM,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    contract_identity,
)
from nino_ai.eval_randomized_quality import (
    HELD_OUT_RANDOMIZED_WORLDS,
    TUNE_RANDOMIZED_WORLDS,
    evaluate_quality_gates,
    run_randomized_quality_eval,
)
from nino_ai.gazebo_env import (
    GRAVITY_M_S2,
    CorridorPoseEstimate,
    DriveDiagnosticsTracker,
    ImuParityTracker,
    NinoAIGazeboEnv,
    NominalPathFollower,
    PathFollowerConfig,
)
from nino_ai.gazebo_trainer import (
    AdaptiveCurriculumState,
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
    MAX_RAMP_SLOPE_DEG,
    MAX_TRAPEZOID_RAMP_SLOPE_DEG,
    RANDOMIZED_FAMILIES,
    RANDOMIZED_TIERS,
    SPAWN_SAFE_X_MAX,
    TIER_FRICTION_RANGES,
    TIER_POTHOLE_DEPTH_RANGES,
    TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES,
    TIER_POTHOLE_WALL_SLOPE_DEG_RANGES,
    TIER_RAMP_HEIGHT_RANGES,
    TIER_RAMP_SLOPE_DEG_RANGES,
    TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES,
    RandomizedCable,
    RandomizedPotholeCavity,
    RandomizedPotholeZone,
    RandomizedRamp,
    RandomizedWorldLayout,
    parse_randomized_world_key,
    randomized_world_bucket,
    sample_randomized_layout,
    validate_layout,
    write_pothole_zone_obj,
    write_ramp_obj,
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


def test_randomized_pothole_depth_and_slope_tiers_and_obj_sweep(tmp_path: Path) -> None:
    assert TIER_POTHOLE_DEPTH_RANGES == {
        "easy": (0.010, 0.018),
        "medium": (0.014, 0.025),
        "hard": (0.018, 0.032),
    }
    assert TIER_POTHOLE_WALL_SLOPE_DEG_RANGES == {
        "easy": (7.0, 13.0),
        "medium": (9.0, 17.5),
        "hard": (11.0, 21.0),
    }
    assert TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES == {
        "easy": (5.5, 8.5),
        "medium": (6.5, 10.5),
        "hard": (7.5, 12.5),
    }

    default_cav = RandomizedPotholeCavity(kind="circle", x_center=2.5, y_center=0.18)
    assert default_cav.depth_m == pytest.approx(0.020)
    assert default_cav.bevel_width_m == pytest.approx(0.09)
    assert default_cav.wall_slope_deg == pytest.approx(round(math.degrees(math.atan2(0.020, 0.09)), 3))
    assert default_cav.to_dict()["wall_slope_deg"] == default_cav.wall_slope_deg

    default_zone = RandomizedPotholeZone(name="z", x_start=2.0, x_end=4.0, cavities=(default_cav,))
    assert default_zone.deck_z == pytest.approx(0.024)
    assert default_zone.bevel_length_m == pytest.approx(0.20)
    assert default_zone.entry_slope_deg == pytest.approx(round(math.degrees(math.atan2(0.024, 0.20)), 3))
    assert default_zone.to_dict()["entry_slope_deg"] == default_zone.entry_slope_deg

    seeds = list(range(200, 248))
    obj_seeds = (200, 217, 239)
    for family in ("pothole", "mixed"):
        for tier in RANDOMIZED_TIERS:
            depth_lo, depth_hi = TIER_POTHOLE_DEPTH_RANGES[tier]
            wall_lo, wall_hi = TIER_POTHOLE_WALL_SLOPE_DEG_RANGES[tier]
            entry_lo, entry_hi = TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES[tier]

            depths: set[float] = set()
            wall_slopes: set[float] = set()
            bevel_widths: set[float] = set()
            deck_zs: set[float] = set()
            entry_slopes: set[float] = set()
            bevel_lens: set[float] = set()

            for seed in seeds:
                layout = sample_randomized_layout(family, tier, seed)
                assert layout == sample_randomized_layout(family, tier, seed)
                validate_layout(layout)
                assert layout.pothole_zones

                layout_dict = layout.to_dict()
                for z_idx, (zone, zone_dict) in enumerate(zip(layout.pothole_zones, layout_dict["pothole_zones"])):
                    assert zone.cavities
                    assert zone.deck_z == pytest.approx(round(max(c.depth_m for c in zone.cavities) + 0.005, 4))
                    assert 0.14 <= zone.bevel_length_m <= 0.24
                    assert entry_lo <= zone.entry_slope_deg <= entry_hi
                    assert zone_dict["entry_slope_deg"] == zone.entry_slope_deg
                    deck_zs.add(zone.deck_z)
                    entry_slopes.add(zone.entry_slope_deg)
                    bevel_lens.add(zone.bevel_length_m)

                    for cav, cav_dict in zip(zone.cavities, zone_dict["cavities"]):
                        assert depth_lo <= cav.depth_m <= depth_hi
                        assert 0.0 < cav.depth_m < zone.deck_z
                        assert cav.bevel_width_m >= max(0.055, cav.depth_m / math.tan(math.radians(21.5))) - 1e-6
                        assert cav.bevel_width_m <= 0.5 * cav.outer_diameter_m - 0.045 + 1e-6
                        assert wall_lo <= cav.wall_slope_deg <= wall_hi
                        assert cav.wall_slope_deg <= MAX_POTHOLE_SLOPE_DEG
                        assert cav_dict["wall_slope_deg"] == cav.wall_slope_deg
                        depths.add(cav.depth_m)
                        wall_slopes.add(cav.wall_slope_deg)
                        bevel_widths.add(cav.bevel_width_m)

                    if seed in obj_seeds:
                        obj_path = write_pothole_zone_obj(
                            zone,
                            tmp_path / f"{family}_{tier}_s{seed}_z{z_idx}.obj",
                            seed=seed * 31 + (z_idx + 1) * 101,
                        )
                        verts, faces = _parse_obj(obj_path)
                        assert np.all(np.isfinite(verts))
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
                                slope = math.degrees(
                                    math.acos(max(-1.0, min(1.0, float(n[2]) / float(np.linalg.norm(n)))))
                                )
                                max_top_slope = max(max_top_slope, slope)
                        assert all(cnt == 1 for cnt in half_edges.values())
                        assert all(half_edges[(v, u)] == 1 for (u, v) in half_edges)
                        assert signed_vol_6 > 0.0
                        assert max_top_slope <= MAX_POTHOLE_SLOPE_DEG

            assert len(depths) > 10
            assert len(wall_slopes) > 10
            assert len(bevel_widths) > 10
            assert len(deck_zs) > 5
            assert len(entry_slopes) > 10
            assert len(bevel_lens) > 10

    def _pothole_layout(
        *,
        tier: str = "easy",
        depth_m: float = 0.015,
        bevel_width_m: float = 0.09,
        deck_z: float = 0.020,
        bevel_length_m: float = 0.18,
    ) -> RandomizedWorldLayout:
        return RandomizedWorldLayout(
            world_key=f"rand_pothole_{tier}_s1",
            family="pothole",
            tier=tier,
            seed=1,
            friction_mu=0.95,
            cables=(),
            ramps=(),
            pothole_zones=(
                RandomizedPotholeZone(
                    name="pothole_zone_01",
                    x_start=2.0,
                    x_end=4.0,
                    deck_z=deck_z,
                    bevel_length_m=bevel_length_m,
                    cavities=(
                        RandomizedPotholeCavity(
                            kind="circle",
                            x_center=3.0,
                            y_center=0.18,
                            depth_m=depth_m,
                            outer_diameter_m=0.40,
                            bevel_width_m=bevel_width_m,
                        ),
                    ),
                ),
            ),
        )

    validate_layout(_pothole_layout())
    with pytest.raises(ValueError, match="depth_m"):
        validate_layout(_pothole_layout(tier="easy", depth_m=0.025, deck_z=0.030))
    with pytest.raises(ValueError, match="bevel_width_m"):
        validate_layout(_pothole_layout(bevel_width_m=0.0))
    with pytest.raises(ValueError, match="bevel_width_m"):
        validate_layout(_pothole_layout(bevel_width_m=0.18))
    with pytest.raises(ValueError, match="wall_slope_deg"):
        validate_layout(_pothole_layout(tier="hard", depth_m=0.030, deck_z=0.035, bevel_width_m=0.055))
    with pytest.raises(ValueError, match="Invalid cavity depth"):
        validate_layout(_pothole_layout(depth_m=0.015, deck_z=0.015))
    with pytest.raises(ValueError, match="bevel_length_m"):
        validate_layout(_pothole_layout(bevel_length_m=0.0))


def test_randomized_ramp_height_and_slope_tiers_and_obj_sweep(tmp_path: Path) -> None:
    assert MAX_RAMP_SLOPE_DEG == pytest.approx(28.0)
    assert MAX_TRAPEZOID_RAMP_SLOPE_DEG == pytest.approx(18.5)
    assert TIER_RAMP_HEIGHT_RANGES == {
        "easy": (0.035, 0.055),
        "medium": (0.050, 0.075),
        "hard": (0.060, 0.085),
    }
    assert TIER_RAMP_SLOPE_DEG_RANGES == {
        "easy": (8.0, 14.0),
        "medium": (12.0, 20.0),
        "hard": (15.0, 26.0),
    }
    assert TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES == {
        "easy": (8.0, 13.0),
        "medium": (11.0, 16.0),
        "hard": (13.0, 18.5),
    }

    legacy_flat = RandomizedRamp(kind="ramp_7cm", x_center=3.0, x_span=1.04)
    assert legacy_flat.height_m == pytest.approx(0.07)
    assert legacy_flat.mesh_file == "ramp_7cm.obj"
    assert legacy_flat.slope_deg is None
    assert legacy_flat.plateau_len_m is None
    assert legacy_flat.y_half_width == pytest.approx(1.0)
    expected_flat_slope = round(math.degrees(math.atan2(0.07, 0.5 * (1.04 - 0.45 * 1.04))), 3)
    assert legacy_flat.max_slope_deg == pytest.approx(expected_flat_slope)
    legacy_flat_dict = legacy_flat.to_dict()
    assert legacy_flat_dict["slope_deg"] is None
    assert legacy_flat_dict["plateau_len_m"] is None
    assert legacy_flat_dict["y_half_width"] == pytest.approx(1.0)
    assert legacy_flat_dict["max_slope_deg"] == legacy_flat.max_slope_deg

    legacy_arch = RandomizedRamp(
        kind="arch_ramp_7cm",
        x_center=5.0,
        x_span=0.55,
        height_m=0.07,
        mesh_file="arch_ramp_7cm.obj",
    )
    expected_arch_slope = round(math.degrees(math.atan(math.pi * 0.07 / 0.55)), 3)
    assert legacy_arch.max_slope_deg == pytest.approx(expected_arch_slope)
    assert legacy_arch.to_dict()["max_slope_deg"] == legacy_arch.max_slope_deg

    validate_layout(
        RandomizedWorldLayout(
            world_key="rand_ramp_easy_s1",
            family="ramp",
            tier="easy",
            seed=1,
            friction_mu=0.95,
            cables=(),
            ramps=(legacy_flat, legacy_arch),
            pothole_zones=(),
        )
    )

    def _assert_ramp_obj_valid(ramp: RandomizedRamp, obj_path: Path) -> None:
        text = obj_path.read_text(encoding="utf-8")
        assert text.splitlines()[0].startswith("# nino_ai randomized ramp max_slope_deg=")
        verts, faces = _parse_obj(obj_path)
        assert np.all(np.isfinite(verts))
        assert verts[:, 0].min() == pytest.approx(-0.5 * ramp.x_span, abs=1e-5)
        assert verts[:, 0].max() == pytest.approx(0.5 * ramp.x_span, abs=1e-5)
        assert verts[:, 1].min() == pytest.approx(-ramp.y_half_width, abs=1e-5)
        assert verts[:, 1].max() == pytest.approx(ramp.y_half_width, abs=1e-5)
        assert verts[:, 2].min() == pytest.approx(0.0, abs=1e-6)
        assert verts[:, 2].max() == pytest.approx(ramp.height_m, abs=1e-5)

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
        kind_cap = MAX_TRAPEZOID_RAMP_SLOPE_DEG if ramp.kind == "ramp_7cm" else MAX_RAMP_SLOPE_DEG
        assert max_top_slope <= kind_cap + 1e-3
        assert max_top_slope <= ramp.max_slope_deg + 0.05

    _assert_ramp_obj_valid(legacy_flat, write_ramp_obj(legacy_flat, tmp_path / "legacy_flat.obj"))
    _assert_ramp_obj_valid(legacy_arch, write_ramp_obj(legacy_arch, tmp_path / "legacy_arch.obj"))

    seeds = list(range(300, 348))
    obj_seeds = (300, 319, 341)
    for family in ("ramp", "mixed"):
        for tier in RANDOMIZED_TIERS:
            h_lo, h_hi = TIER_RAMP_HEIGHT_RANGES[tier]
            arch_s_lo, arch_s_hi = TIER_RAMP_SLOPE_DEG_RANGES[tier]
            trap_s_lo, trap_s_hi = TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES[tier]
            heights: set[float] = set()
            slopes: set[float] = set()
            x_spans: set[float] = set()

            for seed in seeds:
                layout = sample_randomized_layout(family, tier, seed)
                assert layout == sample_randomized_layout(family, tier, seed)
                validate_layout(layout)
                assert layout.ramps

                layout_dict = layout.to_dict()
                for r_idx, (ramp, ramp_dict) in enumerate(zip(layout.ramps, layout_dict["ramps"])):
                    assert ramp.slope_deg is not None
                    assert h_lo <= ramp.height_m <= h_hi
                    assert ramp_dict["slope_deg"] == ramp.slope_deg
                    assert ramp_dict["plateau_len_m"] == ramp.plateau_len_m
                    assert ramp_dict["y_half_width"] == ramp.y_half_width
                    assert ramp_dict["max_slope_deg"] == ramp.max_slope_deg
                    if ramp.kind == "arch_ramp_7cm":
                        assert arch_s_lo <= ramp.max_slope_deg <= arch_s_hi
                        assert ramp.max_slope_deg <= 26.0
                        assert ramp.max_slope_deg <= MAX_RAMP_SLOPE_DEG
                        assert ramp.plateau_len_m is None
                        assert 0.40 <= ramp.x_span <= 0.95
                    else:
                        assert trap_s_lo <= ramp.max_slope_deg <= trap_s_hi
                        assert ramp.max_slope_deg <= MAX_TRAPEZOID_RAMP_SLOPE_DEG
                        assert ramp.plateau_len_m is not None
                        assert 0.32 <= ramp.plateau_len_m <= 0.46
                        assert 0.10 <= ramp.plateau_len_m <= ramp.x_span - 0.10

                    heights.add(ramp.height_m)
                    slopes.add(ramp.max_slope_deg)
                    x_spans.add(ramp.x_span)

                    if seed in obj_seeds:
                        obj_path = write_ramp_obj(
                            ramp,
                            tmp_path / f"{family}_{tier}_s{seed}_r{r_idx}.obj",
                        )
                        _assert_ramp_obj_valid(ramp, obj_path)

            assert len(heights) > 10
            assert len(slopes) > 10
            assert len(x_spans) > 10

    def _ramp_layout(
        *,
        tier: str = "easy",
        kind: str = "ramp_7cm",
        x_span: float = 0.80,
        height_m: float = 0.045,
        slope_deg: float | None = 11.0,
        plateau_len_m: float | None = 0.36,
    ) -> RandomizedWorldLayout:
        return RandomizedWorldLayout(
            world_key=f"rand_ramp_{tier}_s1",
            family="ramp",
            tier=tier,
            seed=1,
            friction_mu=0.95,
            cables=(),
            ramps=(
                RandomizedRamp(
                    kind=kind,
                    x_center=3.0,
                    x_span=x_span,
                    height_m=height_m,
                    slope_deg=slope_deg,
                    plateau_len_m=plateau_len_m,
                ),
            ),
            pothole_zones=(),
        )

    validate_layout(_ramp_layout())
    validate_layout(
        _ramp_layout(
            tier="hard",
            kind="arch_ramp_7cm",
            x_span=0.55,
            height_m=0.075,
            slope_deg=23.2,
            plateau_len_m=None,
        )
    )
    with pytest.raises(ValueError, match="height_m"):
        validate_layout(_ramp_layout(tier="easy", height_m=0.075))
    with pytest.raises(ValueError, match="height_m"):
        validate_layout(_ramp_layout(height_m=0.0, slope_deg=None))
    with pytest.raises(ValueError, match="max_slope_deg"):
        validate_layout(_ramp_layout(tier="hard", height_m=0.075, slope_deg=19.5))
    with pytest.raises(ValueError, match="max_slope_deg"):
        validate_layout(
            _ramp_layout(
                tier="hard",
                kind="arch_ramp_7cm",
                x_span=0.45,
                height_m=0.075,
                slope_deg=29.5,
                plateau_len_m=None,
            )
        )
    with pytest.raises(ValueError, match="max_slope_deg"):
        validate_layout(_ramp_layout(tier="easy", height_m=0.045, slope_deg=13.8))
    with pytest.raises(ValueError, match="x_span"):
        validate_layout(_ramp_layout(x_span=0.0, plateau_len_m=None))
    with pytest.raises(ValueError, match="plateau_len_m"):
        validate_layout(_ramp_layout(x_span=0.80, plateau_len_m=0.05))
    with pytest.raises(ValueError, match="plateau_len_m"):
        validate_layout(_ramp_layout(x_span=0.80, plateau_len_m=0.75))

    steep_trap_ramp = RandomizedRamp(
        kind="ramp_7cm",
        x_center=3.0,
        x_span=0.70,
        height_m=0.075,
        slope_deg=20.556,
        plateau_len_m=0.30,
    )
    with pytest.raises(ValueError, match="top slope"):
        write_ramp_obj(steep_trap_ramp, tmp_path / "too_steep_trap.obj")

    valid_steep_arch = RandomizedRamp(
        kind="arch_ramp_7cm",
        x_center=3.0,
        x_span=0.55,
        height_m=0.075,
        slope_deg=23.192,
        plateau_len_m=None,
    )
    _assert_ramp_obj_valid(valid_steep_arch, write_ramp_obj(valid_steep_arch, tmp_path / "valid_arch.obj"))

    too_steep_arch = RandomizedRamp(
        kind="arch_ramp_7cm",
        x_center=3.0,
        x_span=0.40,
        height_m=0.085,
        slope_deg=33.7,
        plateau_len_m=None,
    )
    with pytest.raises(ValueError, match="top slope"):
        write_ramp_obj(too_steep_arch, tmp_path / "too_steep_arch.obj")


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
    assert any(("ramp_7cm_" in u or "arch_ramp_7cm_" in u) and u.endswith(".obj") for u in mesh_uris)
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


def test_imu_parity_tracker_window_summary_captures_mid_tick_spike() -> None:
    tracker = ImuParityTracker(cutoff_hz=0.0, max_gap_s=0.10)
    empty = tracker.window_summary(1.0, 1.05)
    assert empty == {
        "count": 0.0,
        "az_peak_m_s2": 0.0,
        "az_abs_peak_m_s2": 0.0,
        "az_rms_m_s2": 0.0,
        "gyro_peak_rad_s": 0.0,
    }

    q_id = (0.0, 0.0, 0.0, 1.0)
    tracker.append(0.990, (0.0, 0.0, GRAVITY_M_S2 + 50.0), q_id, (5.0, 0.0, 0.0))
    tracker.append(1.010, (0.0, 0.0, GRAVITY_M_S2 + 0.5), q_id, (0.3, 0.4, 0.0))
    tracker.append(1.025, (0.0, 0.0, GRAVITY_M_S2 - 6.0), q_id, (0.0, 0.0, 1.2))
    tracker.append(1.050, (0.0, 0.0, GRAVITY_M_S2 + 0.1), q_id, (0.0, 0.1, 0.0))

    assert tracker.latest is not None
    assert abs(tracker.latest.filtered_acc[2]) == pytest.approx(0.1, abs=1e-6)

    win = tracker.window_summary(1.000, 1.050)
    assert win["count"] == pytest.approx(3.0)
    assert win["az_peak_m_s2"] == pytest.approx(-6.0, abs=1e-6)
    assert win["az_abs_peak_m_s2"] == pytest.approx(6.0, abs=1e-6)
    expected_rms = math.sqrt((0.5**2 + (-6.0) ** 2 + 0.1**2) / 3.0)
    assert win["az_rms_m_s2"] == pytest.approx(expected_rms, abs=1e-6)
    assert win["gyro_peak_rad_s"] == pytest.approx(1.2, abs=1e-6)


def test_drive_diagnostics_tracker_window_summary_exact_metrics() -> None:
    tracker = DriveDiagnosticsTracker(wheel_radius=0.0625, sat_limit=2.0)
    empty = tracker.window_summary(1.0, 1.05)
    assert empty == {
        "count": 0.0,
        "sat_frac": 0.0,
        "slew_frac": 0.0,
        "torque_asym_nm": 0.0,
        "peak_torque_nm": 0.0,
    }

    tracker.append(0.950, 5.0, 5.0, 2.5, 2.5, 2.0, 2.0, True, True)
    tracker.append(1.010, 5.0, 5.0, 1.0, 1.0, 0.5, 0.5, False, False)
    tracker.append(1.020, 5.0, 5.0, 2.2, 0.6, 2.0, 0.5, False, False)
    tracker.append(1.030, 5.0, 5.0, 1.2, -0.8, 1.1, -0.8, True, False)
    tracker.append(1.050, 5.0, 5.0, 0.4, 0.4, 0.4, 0.4, False, False)

    win = tracker.window_summary(1.000, 1.050)
    assert win["count"] == pytest.approx(4.0)
    assert win["sat_frac"] == pytest.approx(2.0 / 4.0)
    assert win["slew_frac"] == pytest.approx(1.0 / 4.0)
    assert win["torque_asym_nm"] == pytest.approx(1.9, abs=1e-9)
    assert win["peak_torque_nm"] == pytest.approx(2.0, abs=1e-9)


def test_extract_physics_features_windowed_fields_and_v1_compatibility() -> None:
    base = SensorSnapshot(
        stamp_s=2.0,
        receipt_s=2.002,
        accel_xyz=(0.0, 0.0, 0.4),
        gyro_xyz=(0.1, -0.1, 0.05),
        roll_rad=0.0,
        pitch_rad=0.0,
        wheel_l_rad_s=6.0,
        wheel_r_rad_s=6.0,
        nominal_v_m_s=0.6,
        nominal_yaw_rad_s=0.0,
        prev_requested_alpha=0.9,
        prev_accepted_v_m_s=0.55,
        prev_accepted_yaw_rad_s=0.0,
        imu_age_s=0.005,
        wheel_age_s=0.005,
        command_age_s=0.01,
        motor_load_proxy=0.2,
        includes_gravity=False,
    )
    base_dict = base.to_dict()
    assert "window_az_peak_m_s2" not in base_dict
    assert "window_sat_frac" not in base_dict
    assert "window_torque_asym" not in base_dict
    rebuilt_base = SensorSnapshot.from_dict(base_dict)
    assert rebuilt_base == base

    feat_base = extract_physics_features(base)
    feat_rebuilt = extract_physics_features(rebuilt_base)
    assert feat_base.raw == feat_rebuilt.raw
    assert feat_base.normalized == feat_rebuilt.normalized
    assert len(feat_base.raw) == FEATURE_DIM == 18

    az_idx = FEATURE_NAMES.index("vertical_accel_m_s2")
    load_idx = FEATURE_NAMES.index("motor_load_proxy")
    assert feat_base.raw[az_idx] == pytest.approx(0.4)
    assert feat_base.raw[load_idx] == pytest.approx(0.2)

    windowed = SensorSnapshot(
        **base_dict,
        window_az_peak_m_s2=-5.5,
        window_sat_frac=0.75,
        window_torque_asym=3.2,
    )
    win_dict = windowed.to_dict()
    assert win_dict["window_az_peak_m_s2"] == pytest.approx(-5.5)
    assert win_dict["window_sat_frac"] == pytest.approx(0.75)
    assert win_dict["window_torque_asym"] == pytest.approx(3.2)
    assert SensorSnapshot.from_dict(win_dict) == windowed
    assert windowed.is_finite()

    feat_win = extract_physics_features(windowed)
    assert feat_win.raw[az_idx] == pytest.approx(-5.5)
    assert feat_win.raw[load_idx] == pytest.approx(1.6)

    sat_dominant = SensorSnapshot(**base_dict, window_az_peak_m_s2=0.1, window_sat_frac=0.85, window_torque_asym=0.4)
    feat_sat = extract_physics_features(sat_dominant)
    assert feat_sat.raw[az_idx] == pytest.approx(0.4)
    assert feat_sat.raw[load_idx] == pytest.approx(0.85)

    clamped_asym = SensorSnapshot(**base_dict, window_torque_asym=20.0)
    assert extract_physics_features(clamped_asym).raw[load_idx] == pytest.approx(5.0)

    assert not SensorSnapshot(**base_dict, window_az_peak_m_s2=float("nan")).is_finite()
    assert not SensorSnapshot(**base_dict, window_sat_frac=-0.1).is_finite()
    assert not SensorSnapshot(**base_dict, window_sat_frac=1.1).is_finite()
    assert not SensorSnapshot(**base_dict, window_torque_asym=-0.5).is_finite()


def test_build_causal_snapshot_windowed_fast_telemetry_toggle(tmp_path: Path) -> None:
    cfg_20hz = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen2_randomized_20hz.yaml")
    env_on = NinoAIGazeboEnv.from_experiment_config(cfg_20hz, assets_root=tmp_path / "gz_on")
    env_off = NinoAIGazeboEnv.from_experiment_config(
        cfg_20hz,
        assets_root=tmp_path / "gz_off",
        windowed_fast_telemetry=False,
    )
    assert env_on.windowed_fast_telemetry is True
    assert env_off.windowed_fast_telemetry is False

    q_id = (0.0, 0.0, 0.0, 1.0)
    for gz_env in (env_on, env_off):
        gz_env._episode_start_s = 1.0
        gz_env._last_cmd_s = 1.0
        gz_env.imu_tracker = ImuParityTracker(cutoff_hz=0.0, max_gap_s=0.15)
        gz_env.imu_tracker.append(1.010, (0.0, 0.0, GRAVITY_M_S2 + 0.2), q_id, (0.0, 0.0, 0.0))
        gz_env.imu_tracker.append(1.025, (0.0, 0.0, GRAVITY_M_S2 + 7.5), q_id, (0.0, 0.0, 0.5))
        gz_env.imu_tracker.append(1.050, (0.0, 0.0, GRAVITY_M_S2 + 0.1), q_id, (0.0, 0.0, 0.0))
        gz_env.drive_tracker.append(1.020, 6.0, 6.0, 2.1, 0.5, 2.0, 0.5, False, False)
        gz_env.drive_tracker.append(1.040, 6.0, 6.0, 0.5, 0.5, 0.5, 0.5, False, False)

    snap_off = env_off._build_causal_snapshot(stamp_s=1.050)
    assert snap_off.window_az_peak_m_s2 is None
    assert snap_off.window_sat_frac is None
    assert snap_off.window_torque_asym is None

    snap_on = env_on._build_causal_snapshot(stamp_s=1.050)
    assert snap_on.window_az_peak_m_s2 == pytest.approx(7.5, abs=1e-6)
    assert snap_on.window_sat_frac == pytest.approx(0.5, abs=1e-6)
    assert snap_on.window_torque_asym == pytest.approx(1.5, abs=1e-6)

    env_on.imu_tracker.append(1.075, (0.0, 0.0, GRAVITY_M_S2 - 2.0), q_id, (0.0, 0.0, 0.0))
    env_on.drive_tracker.append(1.080, 6.0, 6.0, 0.8, 0.2, 0.8, 0.2, False, False)
    snap_next = env_on._build_causal_snapshot(stamp_s=1.100)
    assert snap_next.window_az_peak_m_s2 == pytest.approx(-2.0, abs=1e-6)
    assert snap_next.window_sat_frac == pytest.approx(0.0, abs=1e-6)
    assert snap_next.window_torque_asym == pytest.approx(0.6, abs=1e-6)


def test_gen2_randomized_20hz_config_loads_and_validates() -> None:
    cfg = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen2_randomized_20hz.yaml")
    assert cfg.envelope.control_dt_s == pytest.approx(0.05)
    assert cfg.envelope.min_alpha == pytest.approx(0.35)
    assert cfg.envelope.hardware_authorized is False
    assert cfg.gazebo.windowed_fast_telemetry is True
    assert cfg.gazebo.startup_timeout_s == pytest.approx(90.0)
    assert cfg.gazebo.deadline_s == pytest.approx(90.0)
    assert Path(cfg.gazebo.effort_drive_config).name == "effort_drive_q1_1000hz.yaml"
    assert cfg.training.history_len == 8
    assert cfg.training.total_episodes == 48
    assert cfg.training.updates_per_episode == 24
    assert cfg.sac.privileged_obs_dim == 8
    assert cfg.sac.event_sample_prob == pytest.approx(0.5)


def test_adaptive_curriculum_state_promote_hold_demote_and_persistence(tmp_path: Path) -> None:
    assert nino_ai.AdaptiveCurriculumState is AdaptiveCurriculumState

    state = AdaptiveCurriculumState(seed=42)
    assert state.tier == "easy"
    assert state.tier_index == 0

    first_8_worlds: list[str] = []
    for i in range(8):
        wk = state.next_world_key()
        first_8_worlds.append(wk)
        parsed = parse_randomized_world_key(wk)
        assert parsed is not None
        assert parsed[1] == "easy"
        assert parsed[2] == 3042 + i
        outcome = state.record_outcome(wk, True)
        if i < 7:
            assert outcome["action"] == "hold"
            assert state.tier == "easy"
        else:
            assert outcome["action"] == "promote"
            assert state.tier == "medium"

    first_8_families = [parse_randomized_world_key(w)[0] for w in first_8_worlds]  # type: ignore[index]
    assert first_8_families[0] == "mixed"
    assert Counter(first_8_families) == {"mixed": 2, "cables": 2, "ramp": 2, "pothole": 2}
    assert state.episodes_in_tier == 0
    assert len(state.tier_history) == 1
    assert state.tier_history[-1]["from_tier"] == "easy"
    assert state.tier_history[-1]["to_tier"] == "medium"

    saved_path = state.save(tmp_path / "curriculum_state.json")
    restored = AdaptiveCurriculumState.load(saved_path)
    assert restored == state
    assert restored.next_world_key() == state.next_world_key()

    for i in range(8):
        wk = restored.next_world_key()
        passed = not (i == 0)
        res = restored.record_outcome(wk, passed)
        assert res["action"] == "hold"
    assert restored.tier == "medium"
    assert restored.episodes_in_tier == 8

    for _ in range(4):
        wk = restored.next_world_key()
        res = restored.record_outcome(wk, True)
        assert res["action"] == "hold"
    assert restored.tier == "medium"
    assert restored.family_outcomes["mixed"] == [False, True, True]

    wk = restored.next_world_key()
    res = restored.record_outcome(wk, True)
    assert res["action"] == "promote"
    assert restored.tier == "hard"
    assert restored.episodes_in_tier == 0

    for i in range(8):
        wk = restored.next_world_key()
        parsed = parse_randomized_world_key(wk)
        assert parsed is not None and parsed[1] == "hard"
        passed = parsed[0] != "cables"
        res = restored.record_outcome(wk, passed)
        if i < 7:
            assert res["action"] == "hold"
        else:
            assert res["action"] == "demote"
    assert restored.tier == "medium"
    assert restored.tier_history[-1]["action"] == "demote"
    assert restored.tier_history[-1]["from_tier"] == "hard"
    assert restored.tier_history[-1]["to_tier"] == "medium"


def test_stage_train_rl_adr_with_asymmetric_critic_and_resume(tmp_path: Path) -> None:
    cfg = load_experiment_config(NINO_AI_ROOT / "config" / "gazebo_gen2_randomized_20hz.yaml")
    assert cfg.sac.privileged_obs_dim == PRIVILEGED_OBS_DIM
    assert cfg.sac.event_sample_prob == pytest.approx(0.5)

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
        metrics={"counterfactual_ranking_accuracy": 0.80},
    )

    class _AdrStubEnv:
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
            rng = np.random.default_rng(seed)
            trs: list[ReplayTransition] = []
            steps = 10
            for t in range(steps):
                pred_s = np.zeros(PRED_STATE_DIM, dtype=np.float32)
                if t == 5:
                    pred_s[5] = 2.0
                priv = np.array([0.9, 0.1, 1.0, 0.0, 0.0, 0.0, 0.05 * t, 0.2], dtype=np.float32)
                trs.append(
                    ReplayTransition(
                        episode_id=episode_id,
                        step_index=t,
                        stamp_s=0.05 * t,
                        features=np.zeros(FEATURE_DIM, dtype=np.float32),
                        pred_state=pred_s,
                        accepted_cmd=(0.65, 0.0),
                        next_pred_state=pred_s,
                        stalled=False,
                        reward=1.5,
                        done=(t == steps - 1),
                        requested_alpha=0.85,
                        nominal_cmd=(0.75, 0.0),
                        obs=rng.normal(0.0, 0.1, size=cfg.sac.obs_dim).astype(np.float32),
                        next_obs=rng.normal(0.0, 0.1, size=cfg.sac.obs_dim).astype(np.float32),
                        requested_action=np.array([0.4], dtype=np.float32),
                        accepted_action=np.array([0.4], dtype=np.float32),
                        governor_intervened=False,
                        terminated=(t == steps - 1),
                        truncated=False,
                        privileged_obs=priv,
                        next_privileged_obs=priv,
                    )
                )
            metrics = {
                "outcome": "SUCCEEDED",
                "mission_pass": True,
                "infeasibility_stop": False,
                "progress_m": 11.0,
                "duration_s": 16.0,
                "steps": steps,
                "avg_speed_m_s": 0.68,
                "speed_scale_mean": 0.90,
                "requested_alpha_mean": 0.88,
                "governor_intervened_pct": 8.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": 2.2,
                "truth_ct_max_cm": 4.8,
                "est_ct_rmse_cm": 2.0,
                "heading_rmse_deg": 1.6,
                "ay_rms": 0.7,
                "ay_peak": 2.8,
                "az_rms": 1.8,
                "az_peak": 6.5,
                "jerk_rms": 35.0,
                "roll_rate_rms": 0.12,
                "pitch_rate_rms": 0.22,
                "ep_reward": 26.0,
            }
            return trs, metrics

        def close(self) -> None:
            return None

    stub = _AdrStubEnv()
    rl_dir = stage_train_rl(
        cfg,
        tmp_path,
        wm_bundle_path=wm_bundle,
        mode=ControllerMode.RMBRL_RG,
        total_episodes=8,
        updates_per_episode=1,
        wm_finetune_every=0,
        curriculum="adr",
        device="cpu",
        seed=13,
        env=stub,  # type: ignore[arg-type]
    )
    assert len(stub.seen_worlds) == 8
    assert all(parse_randomized_world_key(w)[1] == "easy" for w in stub.seen_worlds)  # type: ignore[index]

    curr_state_path = rl_dir / "curriculum_state.json"
    assert curr_state_path.is_file()
    mid_state = AdaptiveCurriculumState.load(curr_state_path)
    assert mid_state.tier == "medium"
    assert mid_state.episode_counter == 8

    summary_1 = json.loads((rl_dir / "training_summary.json").read_text(encoding="utf-8"))
    assert summary_1["curriculum"] == "adr"
    assert summary_1["adr_tier"] == "medium"
    assert summary_1["best_step"] is not None
    assert summary_1["grad_cos_mean"] is not None
    assert -1.0 <= float(summary_1["grad_cos_mean"]) <= 1.0
    assert "grad_cos_mean" in summary_1["last_diag"]

    stub.seen_worlds.clear()
    stage_train_rl(
        cfg,
        tmp_path,
        wm_bundle_path=wm_bundle,
        mode=ControllerMode.RMBRL_RG,
        total_episodes=16,
        updates_per_episode=1,
        wm_finetune_every=0,
        curriculum="adr",
        device="cpu",
        seed=13,
        env=stub,  # type: ignore[arg-type]
    )
    assert len(stub.seen_worlds) == 8
    assert all(parse_randomized_world_key(w)[1] == "medium" for w in stub.seen_worlds)  # type: ignore[index]

    final_state = AdaptiveCurriculumState.load(curr_state_path)
    assert final_state.tier == "hard"
    assert final_state.episode_counter == 16

    summary_2 = json.loads((rl_dir / "training_summary.json").read_text(encoding="utf-8"))
    assert summary_2["total_episodes"] == 16
    assert summary_2["adr_tier"] == "hard"
    assert summary_2["best_step"] is not None
    assert summary_2["grad_cos_mean"] is not None
    assert -1.0 <= float(summary_2["grad_cos_mean"]) <= 1.0

    loaded_sac = RecurrentSAC.load_checkpoint(rl_dir / "latest_checkpoint" / "model.pt", cfg.contract["sha256"])
    assert loaded_sac.config.privileged_obs_dim == PRIVILEGED_OBS_DIM
    assert loaded_sac.config.event_sample_prob == pytest.approx(0.5)


def test_tune_randomized_worlds_disjoint_and_worst_group_eval_all_arms(tmp_path: Path) -> None:
    val_worlds = {
        "rand_mixed_medium_s9101",
        "rand_mixed_hard_s9102",
        "rand_cables_hard_s9103",
    }
    assert set(TUNE_RANDOMIZED_WORLDS).isdisjoint(set(HELD_OUT_RANDOMIZED_WORLDS))
    assert set(TUNE_RANDOMIZED_WORLDS).isdisjoint(val_worlds)
    for w_key in TUNE_RANDOMIZED_WORLDS:
        parsed = parse_randomized_world_key(w_key)
        assert parsed is not None
        family, tier, seed = parsed
        assert not (3000 <= seed <= 3999)
        validate_layout(sample_randomized_layout(family, tier, seed))

    cfg = load_experiment_config(RANDOMIZED_CFG_PATH)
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
        metrics={"counterfactual_ranking_accuracy": 0.78},
    )
    sac = RecurrentSAC(cfg.sac, contract_sha256=cfg.contract["sha256"], envelope=cfg.envelope, seed=2)
    rl_ckpt = tmp_path / "rl" / "model.pt"
    sac.save_checkpoint(rl_ckpt, cfg.contract)

    class _TuneStubEnv:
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

            mission_pass = True
            if arm_mode == "B1" and world_key == "rand_ramp_medium_s8002":
                mission_pass = False
            if arm_mode == "B4" and world_key == "rand_pothole_medium_s8003" and seed == 8003:
                mission_pass = False
            if arm_mode == "B8" and world_key == "rand_cables_hard_s9006":
                mission_pass = False

            return {
                "outcome": "SUCCEEDED" if mission_pass else "FAILED",
                "mission_pass": mission_pass,
                "infeasibility_stop": False,
                "progress_m": 11.0 if mission_pass else 5.0,
                "duration_s": 16.0,
                "steps": 160,
                "avg_speed_m_s": 0.68,
                "speed_scale_mean": 0.90,
                "requested_alpha_mean": 0.90,
                "governor_intervened_pct": 10.0 if arm_mode in ("B1", "B8") else 0.0,
                "safety_hold_pct": 0.0,
                "truth_ct_rmse_cm": 2.8,
                "truth_ct_max_cm": 5.2,
                "est_ct_rmse_cm": 2.4,
                "heading_rmse_deg": 1.8,
                "ay_rms": 0.8,
                "ay_peak": 3.2,
                "az_rms": 4.0 if arm_mode == "B0" else 3.0,
                "az_peak": 15.0,
                "jerk_rms": 45.0,
                "roll_rate_rms": 0.15,
                "pitch_rate_rms": 0.25,
                "ep_reward": 25.0 if mission_pass else -12.0,
            }

        def close(self) -> None:
            return None

    stub = _TuneStubEnv()
    eval_out = tmp_path / "tune_eval"
    scorecard = run_randomized_quality_eval(
        cfg,
        eval_out,
        arms=("B0", "B1", "B4", "B8"),
        id_seeds=2,
        tune_seeds=2,
        include_tune=True,
        include_ood=False,
        base_seed=100,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        device="cpu",
        env=stub,  # type: ignore[arg-type]
    )

    expected_per_arm = len(ID_WORLD_SPECS) * 2 + len(TUNE_RANDOMIZED_WORLDS) * 2 + len(HELD_OUT_RANDOMIZED_WORLDS)
    assert len(stub.calls) == 4 * expected_per_arm
    assert "TUNE_RANDOMIZED" in scorecard["summary"]
    assert "ALL_OOD_SCENARIOS" not in scorecard["summary"]
    assert set(scorecard["arms"].keys()) == {"B1", "B4", "B8"}

    assert scorecard["arms"]["B1"]["metrics"]["tune_pass_pct"] == pytest.approx(75.0)
    assert scorecard["arms"]["B1"]["metrics"]["worst_group_pass_pct"] == pytest.approx(0.0)

    assert scorecard["arms"]["B4"]["metrics"]["tune_pass_pct"] == pytest.approx(87.5)
    assert scorecard["arms"]["B4"]["metrics"]["worst_group_pass_pct"] == pytest.approx(50.0)

    assert scorecard["arms"]["B8"]["metrics"]["tune_pass_pct"] == pytest.approx(100.0)
    assert scorecard["arms"]["B8"]["metrics"]["rand_pass_pct"] == pytest.approx(500.0 / 6.0)
    assert scorecard["arms"]["B8"]["metrics"]["worst_group_pass_pct"] == pytest.approx(0.0)

    report_md = (eval_out / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    assert "TUNE_RANDOMIZED" in report_md
    assert "worst_group_pass_pct" in report_md
    assert "tune_pass_pct" in report_md

    stub.calls.clear()
    tune_only = run_randomized_quality_eval(
        cfg,
        tmp_path / "tune_only",
        arms=("B0", "B1"),
        eval_split="tune",
        tune_seeds=1,
        device="cpu",
        env=stub,  # type: ignore[arg-type]
    )
    assert len(stub.calls) == 2 * len(TUNE_RANDOMIZED_WORLDS)
    assert set(tune_only["summary"].keys()) == {"TUNE_RANDOMIZED", *TUNE_RANDOMIZED_WORLDS}
    assert tune_only["arms"]["B1"]["metrics"]["tune_pass_pct"] == pytest.approx(75.0)
    assert tune_only["arms"]["B1"]["metrics"]["worst_group_pass_pct"] == pytest.approx(0.0)

    with pytest.raises(ValueError, match="eval_split"):
        run_randomized_quality_eval(
            cfg,
            tmp_path / "bad_split",
            arms=("B0",),
            eval_split="invalid",
            env=stub,  # type: ignore[arg-type]
        )
