"""Physically faithful randomized Gazebo world generator (cables, ramps, potholes, mixed)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

import numpy as np

from .ood_worlds import (
    DEFAULT_NINO_XACRO,
    EXPECTED_WORLD_NAME,
    MESH_SEARCH_DIRS,
    TORQUE_WORLDS_DIR,
    GeneratedWorldAssets,
    PayloadSpec,
    _rewrite_physics,
    generate_payload_xacro,
    resolve_mesh_path,
    validate_world_assets,
    write_text_atomic,
)

RANDOMIZED_FAMILIES: tuple[str, ...] = ("cables", "ramp", "pothole", "mixed")
RANDOMIZED_TIERS: tuple[str, ...] = ("easy", "medium", "hard")

SPAWN_SAFE_X_MIN = -0.25
SPAWN_SAFE_X_MAX = 0.95
GOAL_SAFE_X_MIN = 10.20
GOAL_SAFE_X_MAX = 12.00
ACTIVE_X_MIN = 1.00
ACTIVE_X_MAX = 10.05

HALL_HALF_WIDTH_Y = 2.0
CABLE_CORRIDOR_HALF_Y = 0.30
RAMP_POTHOLE_HALF_Y = 1.0
MIN_RIGID_GAP_M = 0.50
SAMPLE_RIGID_GAP_M = 0.55
CABLE_BLOCK_BASE_CLEARANCE_M = 0.45
CABLE_PAIR_MIN_DX_M = 0.50
CABLE_PAIR_MARGIN_M = 0.05
MAX_POTHOLE_SLOPE_DEG = 25.0
MAX_TRAPEZOID_RAMP_SLOPE_DEG = 18.5
MAX_RAMP_SLOPE_DEG = 28.0

RAMP_SPECS: dict[str, tuple[float, float, str]] = {
    "ramp_7cm": (1.04, 0.07, "ramp_7cm.obj"),
    "arch_ramp_7cm": (0.55, 0.07, "arch_ramp_7cm.obj"),
}

TIER_RAMP_HEIGHT_RANGES: dict[str, tuple[float, float]] = {
    "easy": (0.035, 0.055),
    "medium": (0.050, 0.075),
    "hard": (0.060, 0.085),
}

TIER_RAMP_SLOPE_DEG_RANGES: dict[str, tuple[float, float]] = {
    "easy": (8.0, 14.0),
    "medium": (12.0, 20.0),
    "hard": (15.0, 26.0),
}

TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES: dict[str, tuple[float, float]] = {
    "easy": (8.0, 13.0),
    "medium": (11.0, 16.0),
    "hard": (13.0, 18.5),
}

_RAMP_MAX_SLOPE_BY_KIND: dict[str, float] = {
    "ramp_7cm": MAX_TRAPEZOID_RAMP_SLOPE_DEG,
    "arch_ramp_7cm": MAX_RAMP_SLOPE_DEG,
}

_RAMP_TIER_SLOPE_RANGES_BY_KIND: dict[str, dict[str, tuple[float, float]]] = {
    "ramp_7cm": TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES,
    "arch_ramp_7cm": TIER_RAMP_SLOPE_DEG_RANGES,
}

TIER_FRICTION_RANGES: dict[str, tuple[float, float]] = {
    "easy": (0.88, 1.05),
    "medium": (0.82, 1.05),
    "hard": (0.78, 1.05),
}
MIN_ADR_FRICTION_MU = 0.45

TIER_POTHOLE_DEPTH_RANGES: dict[str, tuple[float, float]] = {
    "easy": (0.010, 0.018),
    "medium": (0.014, 0.025),
    "hard": (0.018, 0.032),
}

TIER_POTHOLE_WALL_SLOPE_DEG_RANGES: dict[str, tuple[float, float]] = {
    "easy": (7.0, 13.0),
    "medium": (9.0, 17.5),
    "hard": (11.0, 21.0),
}

TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES: dict[str, tuple[float, float]] = {
    "easy": (5.5, 8.5),
    "medium": (6.5, 10.5),
    "hard": (7.5, 12.5),
}

_WORLD_KEY_RE = re.compile(r"^rand_(cables|ramp|pothole|mixed)_(easy|medium|hard)_s([0-9]+)$")


@dataclass(frozen=True)
class RandomizedCable:
    x_m: float
    radius_m: float
    yaw_deg: float
    is_orange: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "x_m": float(self.x_m),
            "radius_m": float(self.radius_m),
            "yaw_deg": float(self.yaw_deg),
            "is_orange": bool(self.is_orange),
        }


@dataclass(frozen=True)
class RandomizedRamp:
    kind: str
    x_center: float
    x_span: float
    height_m: float = 0.07
    mesh_file: str = "ramp_7cm.obj"
    slope_deg: float | None = None
    plateau_len_m: float | None = None
    y_half_width: float = RAMP_POTHOLE_HALF_Y

    @property
    def x_start(self) -> float:
        return float(self.x_center - 0.5 * self.x_span)

    @property
    def x_end(self) -> float:
        return float(self.x_center + 0.5 * self.x_span)

    @property
    def max_slope_deg(self) -> float:
        if self.slope_deg is not None:
            return round(float(self.slope_deg), 3)
        if self.kind == "arch_ramp_7cm":
            return round(math.degrees(math.atan(math.pi * self.height_m / max(self.x_span, 1e-6))), 3)
        plat = self.plateau_len_m if self.plateau_len_m is not None else min(0.50, 0.45 * self.x_span)
        incline = max(0.05, 0.5 * (self.x_span - plat))
        return round(math.degrees(math.atan2(self.height_m, incline)), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": str(self.kind),
            "x_center": float(self.x_center),
            "x_span": float(self.x_span),
            "x_start": self.x_start,
            "x_end": self.x_end,
            "height_m": float(self.height_m),
            "mesh_file": str(self.mesh_file),
            "slope_deg": None if self.slope_deg is None else float(self.slope_deg),
            "plateau_len_m": None if self.plateau_len_m is None else float(self.plateau_len_m),
            "y_half_width": float(self.y_half_width),
            "max_slope_deg": self.max_slope_deg,
        }


@dataclass(frozen=True)
class RandomizedPotholeCavity:
    kind: str
    x_center: float
    y_center: float
    depth_m: float = 0.020
    outer_diameter_m: float = 0.40
    bevel_width_m: float = 0.09

    @property
    def wall_slope_deg(self) -> float:
        return round(math.degrees(math.atan2(self.depth_m, self.bevel_width_m)), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": str(self.kind),
            "x_center": float(self.x_center),
            "y_center": float(self.y_center),
            "depth_m": float(self.depth_m),
            "outer_diameter_m": float(self.outer_diameter_m),
            "bevel_width_m": float(self.bevel_width_m),
            "wall_slope_deg": self.wall_slope_deg,
        }


@dataclass(frozen=True)
class RandomizedPotholeZone:
    name: str
    x_start: float
    x_end: float
    cavities: tuple[RandomizedPotholeCavity, ...]
    y_half_width: float = RAMP_POTHOLE_HALF_Y
    deck_z: float = 0.024
    bevel_length_m: float = 0.20
    grid_step_m: float = 0.04
    roughness_m: float = 0.002

    @property
    def entry_slope_deg(self) -> float:
        return round(math.degrees(math.atan2(self.deck_z, self.bevel_length_m)), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": str(self.name),
            "x_start": float(self.x_start),
            "x_end": float(self.x_end),
            "y_half_width": float(self.y_half_width),
            "deck_z": float(self.deck_z),
            "bevel_length_m": float(self.bevel_length_m),
            "entry_slope_deg": self.entry_slope_deg,
            "grid_step_m": float(self.grid_step_m),
            "roughness_m": float(self.roughness_m),
            "cavities": [c.to_dict() for c in self.cavities],
        }


@dataclass(frozen=True)
class RandomizedWorldLayout:
    world_key: str
    family: str
    tier: str
    seed: int
    friction_mu: float
    cables: tuple[RandomizedCable, ...]
    ramps: tuple[RandomizedRamp, ...]
    pothole_zones: tuple[RandomizedPotholeZone, ...]
    payload: PayloadSpec | None = None

    def to_dict(self) -> dict[str, Any]:
        payload_dict = None
        if self.payload is not None:
            payload_dict = {
                "mass_kg": float(self.payload.mass_kg),
                "xyz": [float(v) for v in self.payload.xyz],
                "box_size": [float(v) for v in self.payload.box_size],
            }
        return {
            "world_key": str(self.world_key),
            "family": str(self.family),
            "tier": str(self.tier),
            "seed": int(self.seed),
            "friction_mu": float(self.friction_mu),
            "cables": [c.to_dict() for c in self.cables],
            "ramps": [r.to_dict() for r in self.ramps],
            "pothole_zones": [z.to_dict() for z in self.pothole_zones],
            "payload": payload_dict,
        }


def parse_randomized_world_key(world_key: str) -> tuple[str, str, int] | None:
    if not isinstance(world_key, str):
        return None
    match = _WORLD_KEY_RE.match(world_key)
    if match is None:
        return None
    family, tier, seed_str = match.group(1), match.group(2), match.group(3)
    return family, tier, int(seed_str)


def randomized_world_bucket(world_key: str) -> str:
    parsed = parse_randomized_world_key(world_key)
    if parsed is None:
        return world_key
    family, _, _ = parsed
    return f"rand_{family}"


def _cable_pair_min_dx(yaw_a_deg: float, r_a: float, yaw_b_deg: float, r_b: float) -> float:
    ta = math.tan(math.radians(yaw_a_deg))
    tb = math.tan(math.radians(yaw_b_deg))
    return max(
        CABLE_PAIR_MIN_DX_M,
        HALL_HALF_WIDTH_Y * abs(ta - tb) + r_a + r_b + CABLE_PAIR_MARGIN_M,
    )


def _cable_block_clearance(yaw_deg: float, radius_m: float) -> float:
    return RAMP_POTHOLE_HALF_Y * abs(math.tan(math.radians(yaw_deg))) + radius_m + CABLE_BLOCK_BASE_CLEARANCE_M


def _cable_corridor_half_x(yaw_deg: float, radius_m: float) -> float:
    return CABLE_CORRIDOR_HALF_Y * abs(math.tan(math.radians(yaw_deg))) + radius_m


def _cavity_half_x(cavity: RandomizedPotholeCavity) -> float:
    return 0.5 * cavity.outer_diameter_m


def _resolve_friction_bounds(tier: str, friction_mu_min: float | None) -> tuple[float, float]:
    tier_mu_lo, mu_hi = TIER_FRICTION_RANGES[tier]
    if friction_mu_min is None:
        return tier_mu_lo, mu_hi
    if isinstance(friction_mu_min, bool) or not math.isfinite(float(friction_mu_min)):
        raise ValueError(f"friction_mu_min must be a finite number, got {friction_mu_min!r}")
    mu_min_f = float(friction_mu_min)
    if not (MIN_ADR_FRICTION_MU - 1e-6 <= mu_min_f <= mu_hi + 1e-6):
        raise ValueError(
            f"friction_mu_min {mu_min_f} out of allowed range [{MIN_ADR_FRICTION_MU}, {mu_hi}]"
        )
    return min(tier_mu_lo, mu_min_f), mu_hi


def validate_layout(
    layout: RandomizedWorldLayout,
    *,
    friction_mu_min: float | None = None,
) -> None:
    if layout.family not in RANDOMIZED_FAMILIES:
        raise ValueError(f"Unknown randomized family: {layout.family!r}")
    if layout.tier not in RANDOMIZED_TIERS:
        raise ValueError(f"Unknown randomized tier: {layout.tier!r}")
    if layout.seed < 0:
        raise ValueError(f"Seed must be non-negative, got {layout.seed}")
    expected_key = f"rand_{layout.family}_{layout.tier}_s{layout.seed}"
    if layout.world_key != expected_key:
        raise ValueError(f"world_key mismatch: expected {expected_key!r}, got {layout.world_key!r}")

    mu_lo, mu_hi = _resolve_friction_bounds(layout.tier, friction_mu_min)
    if not math.isfinite(layout.friction_mu) or not (mu_lo - 1e-6 <= layout.friction_mu <= mu_hi + 1e-6):
        raise ValueError(
            f"friction_mu {layout.friction_mu} out of tier {layout.tier!r} range [{mu_lo}, {mu_hi}]"
        )

    if layout.family == "cables" and not layout.cables:
        raise ValueError("cables family must contain at least one cable")
    if layout.family == "ramp" and not layout.ramps:
        raise ValueError("ramp family must contain at least one ramp")
    if layout.family == "pothole" and not layout.pothole_zones:
        raise ValueError("pothole family must contain at least one pothole zone")
    if layout.family == "mixed" and not (layout.cables and layout.ramps and layout.pothole_zones):
        raise ValueError("mixed family must contain cables, ramps, and pothole_zones")

    rigid_blocks: list[tuple[float, float, str]] = []
    ramp_h_lo, ramp_h_hi = TIER_RAMP_HEIGHT_RANGES[layout.tier]
    for ramp in layout.ramps:
        if ramp.kind not in RAMP_SPECS:
            raise ValueError(f"Unknown ramp kind: {ramp.kind!r}")
        if not math.isfinite(ramp.x_span) or ramp.x_span <= 0.0:
            raise ValueError(f"Ramp {ramp.kind} x_span must be positive, got {ramp.x_span}")
        if not math.isfinite(ramp.height_m) or ramp.height_m <= 0.0:
            raise ValueError(f"Ramp {ramp.kind} height_m must be positive, got {ramp.height_m}")
        if not math.isfinite(ramp.y_half_width) or ramp.y_half_width <= 0.0:
            raise ValueError(f"Ramp {ramp.kind} y_half_width must be positive, got {ramp.y_half_width}")
        if ramp.plateau_len_m is not None:
            if not math.isfinite(ramp.plateau_len_m) or not (0.10 <= ramp.plateau_len_m <= ramp.x_span - 0.10):
                raise ValueError(
                    f"Ramp {ramp.kind} plateau_len_m {ramp.plateau_len_m} outside [0.10, {ramp.x_span - 0.10:.4f}]"
                )
        if ramp.slope_deg is not None:
            if not math.isfinite(ramp.slope_deg):
                raise ValueError(f"Ramp {ramp.kind} slope_deg must be finite, got {ramp.slope_deg}")
            if not (ramp_h_lo - 1e-6 <= ramp.height_m <= ramp_h_hi + 1e-6):
                raise ValueError(
                    f"Ramp {ramp.kind} height_m {ramp.height_m} out of tier {layout.tier!r} range "
                    f"[{ramp_h_lo}, {ramp_h_hi}]"
                )
            max_kind_slope = _RAMP_MAX_SLOPE_BY_KIND[ramp.kind]
            ramp_s_lo, ramp_s_hi = _RAMP_TIER_SLOPE_RANGES_BY_KIND[ramp.kind][layout.tier]
            if ramp.max_slope_deg > max_kind_slope:
                raise ValueError(
                    f"Ramp {ramp.kind} max_slope_deg {ramp.max_slope_deg:.3f} deg exceeds "
                    f"{max_kind_slope:.1f} deg"
                )
            if not (ramp_s_lo - 0.05 <= ramp.max_slope_deg <= ramp_s_hi + 0.05):
                raise ValueError(
                    f"Ramp {ramp.kind} max_slope_deg {ramp.max_slope_deg:.3f} deg out of tier {layout.tier!r} "
                    f"range [{ramp_s_lo}, {ramp_s_hi}]"
                )
        if ramp.x_start < ACTIVE_X_MIN - 1e-6 or ramp.x_end > ACTIVE_X_MAX + 1e-6:
            raise ValueError(
                f"Ramp {ramp.kind} [{ramp.x_start:.4f}, {ramp.x_end:.4f}] outside active zone [{ACTIVE_X_MIN}, {ACTIVE_X_MAX}]"
            )
        if ramp.x_start <= SPAWN_SAFE_X_MAX or ramp.x_end >= GOAL_SAFE_X_MIN:
            raise ValueError(f"Ramp {ramp.kind} encroaches on safe spawn/goal zone")
        rigid_blocks.append((ramp.x_start, ramp.x_end, f"ramp:{ramp.kind}"))

    depth_lo, depth_hi = TIER_POTHOLE_DEPTH_RANGES[layout.tier]
    for zone in layout.pothole_zones:
        if zone.x_start < ACTIVE_X_MIN - 1e-6 or zone.x_end > ACTIVE_X_MAX + 1e-6:
            raise ValueError(
                f"Pothole zone {zone.name} [{zone.x_start:.4f}, {zone.x_end:.4f}] outside active zone"
            )
        if zone.x_start <= SPAWN_SAFE_X_MAX or zone.x_end >= GOAL_SAFE_X_MIN:
            raise ValueError(f"Pothole zone {zone.name} encroaches on safe spawn/goal zone")
        if not math.isfinite(zone.bevel_length_m) or zone.bevel_length_m <= 0.0:
            raise ValueError(
                f"Pothole zone {zone.name} bevel_length_m must be positive, got {zone.bevel_length_m}"
            )
        if not math.isfinite(zone.deck_z) or zone.deck_z <= 0.0:
            raise ValueError(f"Pothole zone {zone.name} deck_z must be positive, got {zone.deck_z}")
        if zone.x_end - zone.x_start <= 2.0 * zone.bevel_length_m:
            raise ValueError(f"Pothole zone {zone.name} too short for entry/exit bevels")
        plateau_lo = zone.x_start + zone.bevel_length_m
        plateau_hi = zone.x_end - zone.bevel_length_m
        for cav in zone.cavities:
            if cav.kind not in ("circle", "trench"):
                raise ValueError(f"Unknown cavity kind: {cav.kind!r}")
            hx = _cavity_half_x(cav)
            if cav.x_center - hx < plateau_lo - 1e-6 or cav.x_center + hx > plateau_hi + 1e-6:
                raise ValueError(
                    f"Cavity at x={cav.x_center:.3f} exceeds plateau [{plateau_lo:.3f}, {plateau_hi:.3f}]"
                )
            if not math.isfinite(cav.depth_m) or not (depth_lo - 1e-6 <= cav.depth_m <= depth_hi + 1e-6):
                raise ValueError(
                    f"Cavity depth_m {cav.depth_m} out of tier {layout.tier!r} range [{depth_lo}, {depth_hi}]"
                )
            if not (0.0 < cav.depth_m < zone.deck_z):
                raise ValueError(f"Invalid cavity depth {cav.depth_m} for deck_z={zone.deck_z}")
            if not math.isfinite(cav.bevel_width_m) or cav.bevel_width_m <= 0.0:
                raise ValueError(f"Cavity bevel_width_m must be positive, got {cav.bevel_width_m}")
            max_bevel_w = 0.5 * cav.outer_diameter_m - 0.03
            if cav.bevel_width_m >= max_bevel_w:
                raise ValueError(
                    f"Cavity bevel_width_m {cav.bevel_width_m} must be < {max_bevel_w:.4f}"
                )
            if cav.wall_slope_deg > MAX_POTHOLE_SLOPE_DEG:
                raise ValueError(
                    f"Cavity wall_slope_deg {cav.wall_slope_deg:.3f} deg exceeds {MAX_POTHOLE_SLOPE_DEG:.1f} deg"
                )
        if zone.cavities and zone.deck_z <= max(c.depth_m for c in zone.cavities):
            raise ValueError(f"Pothole zone {zone.name} deck_z={zone.deck_z} must exceed max cavity depth")
        rigid_blocks.append((zone.x_start, zone.x_end, f"pothole:{zone.name}"))

    rigid_blocks.sort(key=lambda item: item[0])
    for idx in range(len(rigid_blocks) - 1):
        a_start, a_end, a_name = rigid_blocks[idx]
        b_start, b_end, b_name = rigid_blocks[idx + 1]
        gap = b_start - a_end
        if gap < MIN_RIGID_GAP_M - 1e-6:
            raise ValueError(
                f"Rigid blocks {a_name} [{a_start:.3f}, {a_end:.3f}] and {b_name} [{b_start:.3f}, {b_end:.3f}] "
                f"violate minimum gap {MIN_RIGID_GAP_M:.2f} m (gap={gap:.4f} m)"
            )

    max_radius = 0.0155 if layout.tier == "hard" else 0.01375
    max_yaw = 27.0 if layout.tier == "hard" else 24.0
    for idx, cable in enumerate(layout.cables):
        if not (ACTIVE_X_MIN - 1e-6 <= cable.x_m <= ACTIVE_X_MAX + 1e-6):
            raise ValueError(f"Cable {idx} x_m={cable.x_m:.4f} outside [{ACTIVE_X_MIN}, {ACTIVE_X_MAX}]")
        if not (0.005 - 1e-9 <= cable.radius_m <= max_radius + 1e-9):
            raise ValueError(f"Cable {idx} radius {cable.radius_m} outside [0.005, {max_radius}]")
        if not (-max_yaw - 1e-6 <= cable.yaw_deg <= max_yaw + 1e-6):
            raise ValueError(f"Cable {idx} yaw {cable.yaw_deg} outside [{-max_yaw:g}, {max_yaw:g}] deg")
        half_corr = _cable_corridor_half_x(cable.yaw_deg, cable.radius_m)
        if cable.x_m - half_corr <= SPAWN_SAFE_X_MAX or cable.x_m + half_corr >= GOAL_SAFE_X_MIN:
            raise ValueError(f"Cable {idx} at x={cable.x_m:.3f} encroaches on safe spawn/goal corridor")

        clearance = _cable_block_clearance(cable.yaw_deg, cable.radius_m)
        for b_start, b_end, b_name in rigid_blocks:
            if (b_start - clearance + 1e-6) < cable.x_m < (b_end + clearance - 1e-6):
                raise ValueError(
                    f"Cable {idx} at x={cable.x_m:.3f} (yaw={cable.yaw_deg:.1f} deg) violates "
                    f"{clearance:.3f} m clearance from {b_name} [{b_start:.3f}, {b_end:.3f}]"
                )

    for i in range(len(layout.cables)):
        for j in range(i + 1, len(layout.cables)):
            ci = layout.cables[i]
            cj = layout.cables[j]
            min_dx = _cable_pair_min_dx(ci.yaw_deg, ci.radius_m, cj.yaw_deg, cj.radius_m)
            actual_dx = abs(ci.x_m - cj.x_m)
            if actual_dx < min_dx - 1e-6:
                raise ValueError(
                    f"Cables {i} (x={ci.x_m:.3f}, yaw={ci.yaw_deg:.1f}) and "
                    f"{j} (x={cj.x_m:.3f}, yaw={cj.yaw_deg:.1f}) cross or too close: "
                    f"dx={actual_dx:.4f} < {min_dx:.4f}"
                )


def _sample_payload(rng: np.random.Generator, tier: str) -> PayloadSpec | None:
    if tier == "easy":
        return None
    if tier == "medium":
        if float(rng.random()) >= 0.40:
            return None
        mass = round(float(rng.uniform(0.8, 1.8)), 4)
        px = round(float(rng.uniform(-0.05, 0.06)), 4)
        py = round(float(rng.uniform(-0.04, 0.04)), 4)
        return PayloadSpec(mass_kg=mass, xyz=(px, py, 0.11))
    if float(rng.random()) >= 0.50:
        return None
    mass = round(float(rng.uniform(1.5, 2.6)), 4)
    px = round(float(rng.uniform(-0.05, 0.06)), 4)
    py = round(float(rng.uniform(-0.04, 0.04)), 4)
    return PayloadSpec(mass_kg=mass, xyz=(px, py, 0.11))


def _make_pothole_zone(
    rng: np.random.Generator,
    *,
    name: str,
    x_start: float,
    x_end: float,
    num_circles: int,
    num_trenches: int,
    tier: str = "medium",
) -> RandomizedPotholeZone:
    if tier not in TIER_POTHOLE_DEPTH_RANGES:
        raise ValueError(f"Unknown randomized tier: {tier!r}")

    depth_lo, depth_hi = TIER_POTHOLE_DEPTH_RANGES[tier]
    wall_lo, wall_hi = TIER_POTHOLE_WALL_SLOPE_DEG_RANGES[tier]
    entry_lo, entry_hi = TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES[tier]

    edge_margin = 0.08
    cavity_gap = 0.14

    kinds = ["circle"] * num_circles + ["trench"] * num_trenches
    rng.shuffle(kinds)
    diameters = [0.40 if k == "circle" else 0.36 for k in kinds]

    cav_depths: list[float] = []
    cav_bevels: list[float] = []
    for diam in diameters:
        depth_m = round(float(rng.uniform(depth_lo, depth_hi)), 4)
        target_slope_deg = float(rng.uniform(wall_lo, wall_hi))
        raw_bevel = depth_m / math.tan(math.radians(target_slope_deg))
        # Clamp bevel width so inner flat floor stays >= 0.045 m and discretized mesh slope stays <= 25 deg.
        bevel_lo = max(0.055, depth_m / math.tan(math.radians(21.5)), depth_m / math.tan(math.radians(wall_hi)))
        bevel_hi = min(0.5 * diam - 0.045, depth_m / math.tan(math.radians(wall_lo)))
        bevel_lo_4 = math.ceil(bevel_lo * 1e4 - 1e-9) / 1e4
        bevel_hi_4 = math.floor(bevel_hi * 1e4 + 1e-9) / 1e4
        bevel_width_m = round(max(bevel_lo_4, min(bevel_hi_4, raw_bevel)), 4)
        cav_depths.append(depth_m)
        cav_bevels.append(bevel_width_m)

    deck_z = round(max(cav_depths) + 0.005, 4) if cav_depths else 0.024
    entry_slope_deg = float(rng.uniform(entry_lo, entry_hi))
    raw_bevel_len = deck_z / math.tan(math.radians(entry_slope_deg))
    len_lo = max(0.14, deck_z / math.tan(math.radians(entry_hi)))
    len_hi = min(0.24, deck_z / math.tan(math.radians(entry_lo)))
    len_lo_4 = math.ceil(len_lo * 1e4 - 1e-9) / 1e4
    len_hi_4 = math.floor(len_hi * 1e4 + 1e-9) / 1e4
    bevel_length_m = round(max(len_lo_4, min(len_hi_4, raw_bevel_len)), 4)

    plateau_lo = x_start + bevel_length_m + edge_margin
    plateau_hi = x_end - bevel_length_m - edge_margin

    min_span = sum(diameters) + cavity_gap * max(0, len(kinds) - 1)
    avail = plateau_hi - plateau_lo
    if avail < min_span - 1e-6:
        raise ValueError(f"Pothole zone {name} plateau {avail:.3f} m too short for cavities ({min_span:.3f} m)")

    slack = max(0.0, avail - min_span)
    weights = rng.uniform(0.2, 1.0, size=len(kinds) + 1)
    extras = slack * (weights / np.sum(weights))

    cavities: list[RandomizedPotholeCavity] = []
    cursor = plateau_lo + float(extras[0])
    y_sign = 1.0 if float(rng.random()) < 0.5 else -1.0
    for idx, (kind, diam, depth_m, bevel_width_m) in enumerate(zip(kinds, diameters, cav_depths, cav_bevels)):
        cx = round(cursor + 0.5 * diam, 4)
        if kind == "circle":
            cy = round(y_sign * float(rng.uniform(0.17, 0.22)), 4)
            y_sign = -y_sign
        else:
            cy = 0.0
        cavities.append(
            RandomizedPotholeCavity(
                kind=kind,
                x_center=cx,
                y_center=cy,
                depth_m=depth_m,
                outer_diameter_m=diam,
                bevel_width_m=bevel_width_m,
            )
        )
        cursor += diam + cavity_gap + float(extras[idx + 1])

    return RandomizedPotholeZone(
        name=name,
        x_start=round(x_start, 4),
        x_end=round(x_end, 4),
        cavities=tuple(cavities),
        deck_z=deck_z,
        bevel_length_m=bevel_length_m,
    )


def _sample_cables_in_slot(
    rng: np.random.Generator,
    *,
    x_lo: float,
    x_hi: float,
    count: int,
    r_min: float,
    r_max: float,
    yaw_min_deg: float,
    yaw_max_deg: float,
    has_left_block: bool,
    has_right_block: bool,
    initial_sign: int,
) -> list[RandomizedCable]:
    radii = [round(float(rng.uniform(r_min, r_max)), 6) for _ in range(count)]
    signs = [initial_sign if (k % 2 == 0) else -initial_sign for k in range(count)]
    yaws_abs = [float(rng.uniform(yaw_min_deg, yaw_max_deg)) for _ in range(count)]

    def _compute_bounds(abs_yaws: list[float]) -> tuple[float, float, list[float]]:
        signed = [s * y for s, y in zip(signs, abs_yaws)]
        c_first_min = (
            x_lo + _cable_block_clearance(signed[0], radii[0]) + 0.01
            if has_left_block
            else max(x_lo, SPAWN_SAFE_X_MAX + _cable_corridor_half_x(signed[0], radii[0]) + 0.02)
        )
        c_last_max = (
            x_hi - _cable_block_clearance(signed[-1], radii[-1]) - 0.01
            if has_right_block
            else min(x_hi, GOAL_SAFE_X_MIN - _cable_corridor_half_x(signed[-1], radii[-1]) - 0.02)
        )
        gaps = [
            _cable_pair_min_dx(signed[k], radii[k], signed[k + 1], radii[k + 1]) + 0.01
            for k in range(count - 1)
        ]
        return c_first_min, c_last_max, gaps

    c_first_min, c_last_max, gaps = _compute_bounds(yaws_abs)
    for _ in range(16):
        if c_last_max - c_first_min >= sum(gaps):
            break
        yaws_abs = [max(3.0, y * 0.84) for y in yaws_abs]
        c_first_min, c_last_max, gaps = _compute_bounds(yaws_abs)

    slack = (c_last_max - c_first_min) - sum(gaps)
    if slack < 0.0:
        raise ValueError(
            f"Unable to fit {count} cables inside [{x_lo:.3f}, {x_hi:.3f}] "
            f"(available={c_last_max - c_first_min:.3f}, needed={sum(gaps):.3f})"
        )

    weights = rng.uniform(0.25, 1.0, size=count + 1)
    extras = slack * (weights / np.sum(weights))
    xs: list[float] = []
    cur = c_first_min + float(extras[0])
    xs.append(cur)
    for k in range(count - 1):
        cur = cur + gaps[k] + float(extras[k + 1])
        xs.append(cur)

    cables: list[RandomizedCable] = []
    for x_val, rad, sign, y_abs in zip(xs, radii, signs, yaws_abs):
        yaw_deg = round(sign * y_abs, 3)
        cables.append(
            RandomizedCable(
                x_m=round(x_val, 4),
                radius_m=rad,
                yaw_deg=yaw_deg,
                is_orange=(rad >= 0.0085),
            )
        )
    return cables


def _sample_cables_family(
    rng: np.random.Generator,
    tier: str,
) -> tuple[tuple[RandomizedCable, ...], tuple[RandomizedRamp, ...], tuple[RandomizedPotholeZone, ...]]:
    cfg_by_tier = {
        "easy": (6, 8, 0.005, 0.0110, 6.0, 16.0),
        "medium": (8, 11, 0.006, 0.01375, 8.0, 22.0),
        "hard": (10, 13, 0.007, 0.0155, 10.0, 27.0),
    }
    n_lo, n_hi, r_lo, r_hi, y_lo, y_hi = cfg_by_tier[tier]
    count = int(rng.integers(n_lo, n_hi + 1))
    init_sign = 1 if float(rng.random()) < 0.5 else -1
    cables = _sample_cables_in_slot(
        rng,
        x_lo=ACTIVE_X_MIN,
        x_hi=ACTIVE_X_MAX,
        count=count,
        r_min=r_lo,
        r_max=r_hi,
        yaw_min_deg=y_lo,
        yaw_max_deg=y_hi,
        has_left_block=False,
        has_right_block=False,
        initial_sign=init_sign,
    )
    return tuple(cables), (), ()


def _sample_ramp_geometry(
    rng: np.random.Generator,
    kind: str,
    tier: str,
) -> tuple[float, float, float, float | None]:
    if kind not in RAMP_SPECS:
        raise ValueError(f"Unknown ramp kind: {kind!r}")
    if tier not in TIER_RAMP_HEIGHT_RANGES:
        raise ValueError(f"Unknown randomized tier: {tier!r}")

    h_lo, h_hi = TIER_RAMP_HEIGHT_RANGES[tier]
    slope_lo, slope_hi = _RAMP_TIER_SLOPE_RANGES_BY_KIND[kind][tier]

    height_m = round(float(rng.uniform(h_lo, h_hi)), 4)
    target_slope = float(rng.uniform(slope_lo, slope_hi))

    if kind == "arch_ramp_7cm":
        raw_span = math.pi * height_m / math.tan(math.radians(target_slope))
        span_lo = max(0.40, math.pi * height_m / math.tan(math.radians(slope_hi)))
        span_hi = min(0.95, math.pi * height_m / math.tan(math.radians(slope_lo)))
        span_lo_4 = math.ceil(span_lo * 1e4 - 1e-9) / 1e4
        span_hi_4 = math.floor(span_hi * 1e4 + 1e-9) / 1e4
        x_span = round(max(span_lo_4, min(span_hi_4, raw_span)), 4)
        slope_deg = round(math.degrees(math.atan(math.pi * height_m / x_span)), 3)
        return x_span, height_m, slope_deg, None

    plateau_len_m = round(float(rng.uniform(0.32, 0.46)), 4)
    raw_incline = height_m / math.tan(math.radians(target_slope))
    inc_lo = max(0.14, height_m / math.tan(math.radians(slope_hi)))
    inc_hi = min(0.45, height_m / math.tan(math.radians(slope_lo)))
    inc_lo_4 = math.ceil(inc_lo * 1e4 - 1e-9) / 1e4
    inc_hi_4 = math.floor(inc_hi * 1e4 + 1e-9) / 1e4
    incline_len = round(max(inc_lo_4, min(inc_hi_4, raw_incline)), 4)
    x_span = round(plateau_len_m + 2.0 * incline_len, 4)
    slope_deg = round(math.degrees(math.atan2(height_m, incline_len)), 3)
    return x_span, height_m, slope_deg, plateau_len_m


def _sample_ramp_family(
    rng: np.random.Generator,
    tier: str,
) -> tuple[tuple[RandomizedCable, ...], tuple[RandomizedRamp, ...], tuple[RandomizedPotholeZone, ...]]:
    if tier == "easy":
        count = 2
        min_gap = 0.80
    elif tier == "medium":
        count = 3
        min_gap = 0.65
    else:
        count = int(rng.integers(3, 5))
        min_gap = SAMPLE_RIGID_GAP_M

    kinds = [str(rng.choice(("ramp_7cm", "arch_ramp_7cm"))) for _ in range(count)]
    if "ramp_7cm" not in kinds:
        kinds[0] = "ramp_7cm"
    sampled_geoms = [_sample_ramp_geometry(rng, k, tier) for k in kinds]
    spans = [g[0] for g in sampled_geoms]
    total_min = sum(spans) + min_gap * (count - 1)
    slack = (ACTIVE_X_MAX - ACTIVE_X_MIN) - total_min
    if slack < 0.0:
        raise ValueError(f"Unable to pack {count} ramps in tier={tier!r}: total_min={total_min:.4f}")
    weights = rng.uniform(0.25, 1.0, size=count + 1)
    extras = slack * (weights / np.sum(weights))

    ramps: list[RandomizedRamp] = []
    cursor = ACTIVE_X_MIN + float(extras[0])
    for idx, (kind, (span, height, slope_deg, plateau_len_m)) in enumerate(zip(kinds, sampled_geoms)):
        mesh_file = RAMP_SPECS[kind][2]
        ramps.append(
            RandomizedRamp(
                kind=kind,
                x_center=round(cursor + 0.5 * span, 4),
                x_span=span,
                height_m=height,
                mesh_file=mesh_file,
                slope_deg=slope_deg,
                plateau_len_m=plateau_len_m,
            )
        )
        cursor += span + min_gap + float(extras[idx + 1])
    return (), tuple(ramps), ()


def _sample_pothole_family(
    rng: np.random.Generator,
    tier: str,
) -> tuple[tuple[RandomizedCable, ...], tuple[RandomizedRamp, ...], tuple[RandomizedPotholeZone, ...]]:
    if tier == "easy":
        zone_specs = [(int(rng.integers(3, 5)), int(rng.integers(0, 2)))]
    elif tier == "medium":
        if float(rng.random()) < 0.5:
            zone_specs = [(int(rng.integers(4, 7)), int(rng.integers(1, 3)))]
        else:
            zone_specs = [(2, 1), (int(rng.integers(2, 4)), int(rng.integers(0, 2)))]
    else:
        if float(rng.random()) < 0.5:
            zone_specs = [(int(rng.integers(5, 8)), 2)]
        else:
            zone_specs = [(3, 1), (int(rng.integers(2, 5)), 1)]

    n_zones = len(zone_specs)
    min_lens = [0.66 + 0.54 * (nc + nt) for nc, nt in zone_specs]
    avail_total = (ACTIVE_X_MAX - ACTIVE_X_MIN) - SAMPLE_RIGID_GAP_M * (n_zones - 1)
    target_frac = {"easy": 0.58, "medium": 0.72, "hard": 0.84}[tier]
    target_total = max(sum(min_lens) + 0.15 * n_zones, min(avail_total - 0.10, avail_total * target_frac))
    extra_zone = max(0.0, target_total - sum(min_lens))
    zone_lens = [ml + extra_zone / n_zones for ml in min_lens]

    outer_slack = max(0.0, (ACTIVE_X_MAX - ACTIVE_X_MIN) - sum(zone_lens) - SAMPLE_RIGID_GAP_M * (n_zones - 1))
    weights = rng.uniform(0.25, 1.0, size=n_zones + 1)
    extras = outer_slack * (weights / np.sum(weights))

    zones: list[RandomizedPotholeZone] = []
    cursor = ACTIVE_X_MIN + float(extras[0])
    for idx, ((nc, nt), z_len) in enumerate(zip(zone_specs, zone_lens)):
        zones.append(
            _make_pothole_zone(
                rng,
                name=f"pothole_zone_{idx + 1:02d}",
                x_start=cursor,
                x_end=cursor + z_len,
                num_circles=nc,
                num_trenches=nt,
                tier=tier,
            )
        )
        cursor += z_len + SAMPLE_RIGID_GAP_M + float(extras[idx + 1])
    return (), (), tuple(zones)


def _min_cable_block_span(count: int, *, has_left_block: bool, has_right_block: bool) -> float:
    edge_pad = 0.58
    left_pad = edge_pad if has_left_block else 0.12
    right_pad = edge_pad if has_right_block else 0.12
    return left_pad + right_pad + max(0, count - 1) * 0.53 + 0.08


def _sample_mixed_family(
    rng: np.random.Generator,
    tier: str,
) -> tuple[tuple[RandomizedCable, ...], tuple[RandomizedRamp, ...], tuple[RandomizedPotholeZone, ...]]:
    if tier == "easy":
        ramp_kinds = [str(rng.choice(("ramp_7cm", "arch_ramp_7cm")))]
        num_circles, num_trenches = 2, 0
        num_cables = int(rng.integers(4, 6))
        r_lo, r_hi, y_lo, y_hi = 0.005, 0.0110, 6.0, 18.0
    elif tier == "medium":
        if float(rng.random()) < 0.55:
            ramp_kinds = ["ramp_7cm", "arch_ramp_7cm"]
        else:
            ramp_kinds = [str(rng.choice(("ramp_7cm", "arch_ramp_7cm")))]
        num_circles = int(rng.integers(2, 4))
        num_trenches = int(rng.integers(0, 2))
        num_cables = int(rng.integers(4, 7))
        r_lo, r_hi, y_lo, y_hi = 0.006, 0.01375, 8.0, 22.0
    else:
        ramp_kinds = ["ramp_7cm", "arch_ramp_7cm"]
        num_circles = int(rng.integers(2, 4))
        num_trenches = 1
        num_cables = int(rng.integers(5, 8))
        r_lo, r_hi, y_lo, y_hi = 0.007, 0.0155, 10.0, 27.0

    pothole_len = round(0.66 + 0.54 * (num_circles + num_trenches) + float(rng.uniform(0.06, 0.22)), 4)
    sampled_ramps = [
        (k, *_sample_ramp_geometry(rng, k, tier))
        for k in ramp_kinds
    ]

    def _build_block_order(n_cab: int, split_cables: bool) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = [
            {
                "type": "ramp",
                "kind": k,
                "span": span,
                "height_m": height_m,
                "slope_deg": slope_deg,
                "plateau_len_m": plateau_len_m,
            }
            for k, span, height_m, slope_deg, plateau_len_m in sampled_ramps
        ]
        blocks.append(
            {
                "type": "pothole",
                "span": pothole_len,
                "num_circles": num_circles,
                "num_trenches": num_trenches,
            }
        )
        if split_cables and n_cab >= 4:
            k1 = n_cab // 2
            k2 = n_cab - k1
            blocks.append({"type": "cables", "count": k1})
            blocks.append({"type": "cables", "count": k2})
        else:
            blocks.append({"type": "cables", "count": n_cab})
        return blocks

    def _evaluate_order(order: list[dict[str, Any]]) -> tuple[float, list[float], list[float]]:
        widths: list[float] = []
        gaps_after: list[float] = []
        for idx, blk in enumerate(order):
            if blk["type"] == "cables":
                has_l = idx > 0 and order[idx - 1]["type"] != "cables"
                has_r = idx < len(order) - 1 and order[idx + 1]["type"] != "cables"
                widths.append(_min_cable_block_span(blk["count"], has_left_block=has_l, has_right_block=has_r))
            else:
                widths.append(float(blk["span"]))
            if idx < len(order) - 1:
                nxt = order[idx + 1]
                if blk["type"] != "cables" and nxt["type"] != "cables":
                    gaps_after.append(SAMPLE_RIGID_GAP_M)
                else:
                    gaps_after.append(0.0)
        return sum(widths) + sum(gaps_after), widths, gaps_after

    available_span = ACTIVE_X_MAX - ACTIVE_X_MIN
    chosen_order: list[dict[str, Any]] | None = None
    chosen_widths: list[float] = []
    chosen_gaps: list[float] = []

    for candidate_cables in (num_cables, max(4, num_cables - 1), 4):
        split_options = [True, False] if float(rng.random()) < 0.5 else [False, True]
        for do_split in split_options:
            base_blocks = _build_block_order(candidate_cables, do_split)
            for _ in range(16):
                perm = list(base_blocks)
                rng.shuffle(perm)
                if any(
                    perm[i]["type"] == "cables" and perm[i + 1]["type"] == "cables"
                    for i in range(len(perm) - 1)
                ):
                    continue
                total_min, widths, gaps_after = _evaluate_order(perm)
                if total_min <= available_span - 0.05:
                    chosen_order = perm
                    chosen_widths = widths
                    chosen_gaps = gaps_after
                    break
            if chosen_order is not None:
                break
        if chosen_order is not None:
            break

    if chosen_order is None:
        raise ValueError(f"Failed to pack mixed layout for tier={tier!r}")

    slack = available_span - (sum(chosen_widths) + sum(chosen_gaps))
    n_blocks = len(chosen_order)
    # Give cable zones extra room first so diagonal cables can carry wider yaw angles.
    cable_indices = [i for i, b in enumerate(chosen_order) if b["type"] == "cables"]
    cable_slack = slack * 0.70
    gap_slack = slack - cable_slack

    block_widths = list(chosen_widths)
    if cable_indices:
        c_weights = rng.uniform(0.4, 1.0, size=len(cable_indices))
        c_extras = cable_slack * (c_weights / np.sum(c_weights))
        for idx, extra_w in zip(cable_indices, c_extras):
            block_widths[idx] += float(extra_w)

    g_weights = rng.uniform(0.25, 1.0, size=n_blocks + 1)
    g_extras = gap_slack * (g_weights / np.sum(g_weights))

    ramps: list[RandomizedRamp] = []
    pothole_zones: list[RandomizedPotholeZone] = []
    cables: list[RandomizedCable] = []

    cursor = ACTIVE_X_MIN + float(g_extras[0])
    init_sign = 1 if float(rng.random()) < 0.5 else -1
    for idx, (blk, width) in enumerate(zip(chosen_order, block_widths)):
        x_lo = cursor
        x_hi = cursor + width
        if blk["type"] == "ramp":
            kind = str(blk["kind"])
            mesh_file = RAMP_SPECS[kind][2]
            ramps.append(
                RandomizedRamp(
                    kind=kind,
                    x_center=round(0.5 * (x_lo + x_hi), 4),
                    x_span=float(blk["span"]),
                    height_m=float(blk["height_m"]),
                    mesh_file=mesh_file,
                    slope_deg=float(blk["slope_deg"]),
                    plateau_len_m=blk["plateau_len_m"],
                )
            )
        elif blk["type"] == "pothole":
            pothole_zones.append(
                _make_pothole_zone(
                    rng,
                    name=f"pothole_zone_{len(pothole_zones) + 1:02d}",
                    x_start=x_lo,
                    x_end=x_hi,
                    num_circles=int(blk["num_circles"]),
                    num_trenches=int(blk["num_trenches"]),
                    tier=tier,
                )
            )
        else:
            has_l = idx > 0 and chosen_order[idx - 1]["type"] != "cables"
            has_r = idx < n_blocks - 1 and chosen_order[idx + 1]["type"] != "cables"
            slot_cables = _sample_cables_in_slot(
                rng,
                x_lo=x_lo,
                x_hi=x_hi,
                count=int(blk["count"]),
                r_min=r_lo,
                r_max=r_hi,
                yaw_min_deg=y_lo,
                yaw_max_deg=y_hi,
                has_left_block=has_l,
                has_right_block=has_r,
                initial_sign=init_sign,
            )
            cables.extend(slot_cables)
            init_sign = -init_sign
        if idx < n_blocks - 1:
            cursor = x_hi + chosen_gaps[idx] + float(g_extras[idx + 1])

    cables.sort(key=lambda c: c.x_m)
    ramps.sort(key=lambda r: r.x_center)
    pothole_zones.sort(key=lambda z: z.x_start)
    return tuple(cables), tuple(ramps), tuple(pothole_zones)


def sample_randomized_layout(
    family: str,
    tier: str,
    seed: int,
    *,
    friction_mu_min: float | None = None,
) -> RandomizedWorldLayout:
    if family not in RANDOMIZED_FAMILIES:
        raise ValueError(f"Unknown randomized family {family!r}; expected one of {RANDOMIZED_FAMILIES}")
    if tier not in RANDOMIZED_TIERS:
        raise ValueError(f"Unknown randomized tier {tier!r}; expected one of {RANDOMIZED_TIERS}")
    if type(seed) is not int or seed < 0:
        raise ValueError(f"seed must be a non-negative integer, got {seed!r}")

    fam_idx = RANDOMIZED_FAMILIES.index(family)
    tier_idx = RANDOMIZED_TIERS.index(tier)
    rng = np.random.default_rng(np.random.SeedSequence([seed, fam_idx + 11, tier_idx + 101]))

    mu_lo, mu_hi = _resolve_friction_bounds(tier, friction_mu_min)
    friction_mu = round(float(rng.uniform(mu_lo, mu_hi)), 4)
    payload = _sample_payload(rng, tier)

    if family == "cables":
        cables, ramps, pothole_zones = _sample_cables_family(rng, tier)
    elif family == "ramp":
        cables, ramps, pothole_zones = _sample_ramp_family(rng, tier)
    elif family == "pothole":
        cables, ramps, pothole_zones = _sample_pothole_family(rng, tier)
    else:
        cables, ramps, pothole_zones = _sample_mixed_family(rng, tier)

    layout = RandomizedWorldLayout(
        world_key=f"rand_{family}_{tier}_s{seed}",
        family=family,
        tier=tier,
        seed=seed,
        friction_mu=friction_mu,
        cables=cables,
        ramps=ramps,
        pothole_zones=pothole_zones,
        payload=payload,
    )
    validate_layout(layout, friction_mu_min=friction_mu_min)
    return layout


def write_ramp_obj(ramp: RandomizedRamp, out_path: Path | str) -> Path:
    if ramp.kind not in RAMP_SPECS:
        raise ValueError(f"Unknown ramp kind: {ramp.kind!r}")
    if not math.isfinite(ramp.x_span) or ramp.x_span <= 0.0:
        raise ValueError(f"Ramp {ramp.kind} x_span must be positive, got {ramp.x_span}")
    if not math.isfinite(ramp.height_m) or ramp.height_m <= 0.0:
        raise ValueError(f"Ramp {ramp.kind} height_m must be positive, got {ramp.height_m}")
    if not math.isfinite(ramp.y_half_width) or ramp.y_half_width <= 0.0:
        raise ValueError(f"Ramp {ramp.kind} y_half_width must be positive, got {ramp.y_half_width}")

    half_span = 0.5 * float(ramp.x_span)
    height = float(ramp.height_m)
    half_y = float(ramp.y_half_width)

    if ramp.kind == "arch_ramp_7cm":
        nx = 49
        xs = np.linspace(-half_span, half_span, nx, dtype=np.float64)
        zs = 0.5 * height * (1.0 + np.cos(math.pi * xs / half_span))
        zs[0] = 0.0
        zs[-1] = 0.0
    else:
        plat = (
            float(ramp.plateau_len_m)
            if ramp.plateau_len_m is not None
            else min(0.50, 0.45 * float(ramp.x_span))
        )
        if not math.isfinite(plat) or not (0.0 < plat < float(ramp.x_span)):
            raise ValueError(f"Ramp {ramp.kind} plateau_len_m {plat} must lie strictly inside (0, {ramp.x_span})")
        half_plat = 0.5 * plat
        xs = np.array([-half_span, -half_plat, half_plat, half_span], dtype=np.float64)
        zs = np.array([0.0, height, height, 0.0], dtype=np.float64)
        nx = len(xs)

    if not np.all(np.isfinite(xs)) or not np.all(np.isfinite(zs)):
        raise ValueError(f"Non-finite coordinates generated in ramp mesh {ramp.kind}")

    ys = np.array([-half_y, half_y], dtype=np.float64)
    ny = 2

    vertices: list[tuple[float, float, float]] = []
    top_idx = np.zeros((nx, ny), dtype=np.int64)
    for i in range(nx):
        for j in range(ny):
            vertices.append((float(xs[i]), float(ys[j]), float(zs[i])))
            top_idx[i, j] = len(vertices)

    bot_idx = np.zeros((nx, ny), dtype=np.int64)
    for j in range(ny):
        bot_idx[0, j] = top_idx[0, j]
        bot_idx[nx - 1, j] = top_idx[nx - 1, j]
    for i in range(1, nx - 1):
        for j in range(ny):
            vertices.append((float(xs[i]), float(ys[j]), 0.0))
            bot_idx[i, j] = len(vertices)

    verts_arr = np.asarray(vertices, dtype=np.float64)
    faces: list[tuple[int, int, int]] = []

    max_slope_deg = 0.0
    for i in range(nx - 1):
        v00 = int(top_idx[i, 0])
        v10 = int(top_idx[i + 1, 0])
        v11 = int(top_idx[i + 1, 1])
        v01 = int(top_idx[i, 1])
        for tri in ((v00, v10, v11), (v00, v11, v01)):
            p0, p1, p2 = verts_arr[tri[0] - 1], verts_arr[tri[1] - 1], verts_arr[tri[2] - 1]
            n = np.cross(p1 - p0, p2 - p0)
            n_norm = float(np.linalg.norm(n))
            if n_norm <= 1e-12 or n[2] <= 0.0:
                raise ValueError(f"Invalid upward triangle normal in ramp {ramp.kind}")
            slope_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(n[2]) / n_norm))))
            if slope_deg > max_slope_deg:
                max_slope_deg = slope_deg
            faces.append(tri)

    max_allowed_slope = _RAMP_MAX_SLOPE_BY_KIND[ramp.kind]
    if max_slope_deg > max_allowed_slope + 1e-3:
        raise ValueError(
            f"Ramp {ramp.kind} top slope {max_slope_deg:.3f} deg exceeds {max_allowed_slope:.1f} deg"
        )

    for i in range(nx - 1):
        b00 = int(bot_idx[i, 0])
        b10 = int(bot_idx[i + 1, 0])
        b11 = int(bot_idx[i + 1, 1])
        b01 = int(bot_idx[i, 1])
        faces.append((b00, b01, b11))
        faces.append((b00, b11, b10))

    faces.append((int(top_idx[0, 1]), int(top_idx[1, 1]), int(bot_idx[1, 1])))
    for i in range(1, nx - 2):
        faces.append((int(top_idx[i, 1]), int(top_idx[i + 1, 1]), int(bot_idx[i + 1, 1])))
        faces.append((int(top_idx[i, 1]), int(bot_idx[i + 1, 1]), int(bot_idx[i, 1])))
    faces.append((int(top_idx[nx - 2, 1]), int(top_idx[nx - 1, 1]), int(bot_idx[nx - 2, 1])))

    faces.append((int(top_idx[0, 0]), int(bot_idx[1, 0]), int(top_idx[1, 0])))
    for i in range(1, nx - 2):
        faces.append((int(top_idx[i, 0]), int(bot_idx[i, 0]), int(bot_idx[i + 1, 0])))
        faces.append((int(top_idx[i, 0]), int(bot_idx[i + 1, 0]), int(top_idx[i + 1, 0])))
    faces.append((int(top_idx[nx - 2, 0]), int(bot_idx[nx - 2, 0]), int(top_idx[nx - 1, 0])))

    half_edges: dict[tuple[int, int], int] = {}
    signed_vol_6 = 0.0
    normal_index: dict[tuple[int, int, int], int] = {}
    normals: list[tuple[float, float, float]] = []
    face_lines: list[str] = []
    for a, b, c in faces:
        for edge in ((a, b), (b, c), (c, a)):
            half_edges[edge] = half_edges.get(edge, 0) + 1
        p0, p1, p2 = verts_arr[a - 1], verts_arr[b - 1], verts_arr[c - 1]
        n = np.cross(p1 - p0, p2 - p0)
        signed_vol_6 += float(np.dot(p0, n))
        n_norm = float(np.linalg.norm(n))
        if n_norm <= 1e-12:
            raise ValueError(f"Degenerate triangle generated in ramp mesh {ramp.kind}")
        nx_v, ny_v, nz_v = float(n[0] / n_norm), float(n[1] / n_norm), float(n[2] / n_norm)
        key = (int(round(nx_v * 1e6)), int(round(ny_v * 1e6)), int(round(nz_v * 1e6)))
        n_idx = normal_index.get(key)
        if n_idx is None:
            normals.append((nx_v, ny_v, nz_v))
            n_idx = len(normals)
            normal_index[key] = n_idx
        face_lines.append(f"f {a}//{n_idx} {b}//{n_idx} {c}//{n_idx}")

    if signed_vol_6 <= 0.0:
        raise ValueError(f"Ramp mesh {ramp.kind} has non-positive signed volume {signed_vol_6 / 6.0:.6f}")
    if any(cnt != 1 for cnt in half_edges.values()) or any(half_edges.get((v, u), 0) != 1 for u, v in half_edges):
        raise ValueError(f"Ramp mesh {ramp.kind} is not a watertight 2-manifold")

    lines = [
        f"# nino_ai randomized ramp max_slope_deg={max_slope_deg:.3f}",
        f"# kind={ramp.kind}, x_span={ramp.x_span:.4f}, height_m={ramp.height_m:.4f}, y_half_width={ramp.y_half_width:.4f}",
        f"o {ramp.kind}",
    ]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices)
    lines.extend(f"vn {nx_v:.12f} {ny_v:.12f} {nz_v:.12f}" for nx_v, ny_v, nz_v in normals)
    lines.extend(face_lines)
    written = write_text_atomic(Path(out_path), "\n".join(lines) + "\n")
    return written.resolve()


def write_pothole_zone_obj(zone: RandomizedPotholeZone, out_path: Path | str, seed: int) -> Path:
    """Write a watertight raised-deck pothole zone triangle mesh (.obj) with bounded slopes."""
    nx = max(5, int(round((zone.x_end - zone.x_start) / zone.grid_step_m)) + 1)
    ny = max(5, int(round((2.0 * zone.y_half_width) / zone.grid_step_m)) + 1)
    xs = np.linspace(zone.x_start, zone.x_end, nx, dtype=np.float64)
    ys = np.linspace(-zone.y_half_width, zone.y_half_width, ny, dtype=np.float64)

    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    raw_noise = rng.uniform(-zone.roughness_m, zone.roughness_m, size=(nx, ny))
    # 3x3 box smooth keeps ±2 mm micro-roughness without introducing spiky triangle normals.
    padded = np.pad(raw_noise, ((1, 1), (1, 1)), mode="edge")
    smooth_noise = (
        padded[:-2, :-2]
        + padded[:-2, 1:-1]
        + padded[:-2, 2:]
        + padded[1:-1, :-2]
        + 2.0 * padded[1:-1, 1:-1]
        + padded[1:-1, 2:]
        + padded[2:, :-2]
        + padded[2:, 1:-1]
        + padded[2:, 2:]
    ) / 10.0

    z_top = np.zeros((nx, ny), dtype=np.float64)
    for i, x_val in enumerate(xs):
        d_entry = x_val - zone.x_start
        d_exit = zone.x_end - x_val
        ramp_factor = min(1.0, max(0.0, d_entry / zone.bevel_length_m), max(0.0, d_exit / zone.bevel_length_m))
        deck_h = zone.deck_z * ramp_factor
        for j, y_val in enumerate(ys):
            if i == 0 or i == nx - 1:
                z_top[i, j] = 0.0
                continue
            cav_depth = 0.0
            for cav in zone.cavities:
                if cav.kind == "circle":
                    r_outer = 0.5 * cav.outer_diameter_m
                    r_inner = max(0.04, r_outer - cav.bevel_width_m)
                    dist = math.hypot(x_val - cav.x_center, y_val - cav.y_center)
                    if dist <= r_inner:
                        d_val = cav.depth_m
                    elif dist < r_outer:
                        d_val = cav.depth_m * (r_outer - dist) / (r_outer - r_inner)
                    else:
                        d_val = 0.0
                else:
                    h_outer = 0.5 * cav.outer_diameter_m
                    h_inner = max(0.04, h_outer - cav.bevel_width_m)
                    dist = abs(x_val - cav.x_center)
                    if dist <= h_inner:
                        d_val = cav.depth_m
                    elif dist < h_outer:
                        d_val = cav.depth_m * (h_outer - dist) / (h_outer - h_inner)
                    else:
                        d_val = 0.0
                if d_val > cav_depth:
                    cav_depth = d_val

            rough = float(smooth_noise[i, j]) if (ramp_factor >= 0.999 and 0 < j < ny - 1) else 0.0
            z_val = deck_h - cav_depth + rough
            z_top[i, j] = max(0.001, min(zone.deck_z + zone.roughness_m, z_val))

    if not np.all(np.isfinite(z_top)):
        raise ValueError("Non-finite height generated in pothole zone mesh")

    # Shared edge vertices at i=0 and i=nx-1 (where z_top == 0) yield a clean closed 2-manifold.
    vertices: list[tuple[float, float, float]] = []
    top_idx = np.zeros((nx, ny), dtype=np.int64)
    for i in range(nx):
        for j in range(ny):
            vertices.append((float(xs[i]), float(ys[j]), float(z_top[i, j])))
            top_idx[i, j] = len(vertices)

    bot_idx = np.zeros((nx, ny), dtype=np.int64)
    for j in range(ny):
        bot_idx[0, j] = top_idx[0, j]
        bot_idx[nx - 1, j] = top_idx[nx - 1, j]
    for i in range(1, nx - 1):
        for j in range(ny):
            vertices.append((float(xs[i]), float(ys[j]), 0.0))
            bot_idx[i, j] = len(vertices)

    verts_arr = np.asarray(vertices, dtype=np.float64)
    faces: list[tuple[int, int, int]] = []

    max_slope_deg = 0.0
    for i in range(nx - 1):
        for j in range(ny - 1):
            v00 = int(top_idx[i, j])
            v10 = int(top_idx[i + 1, j])
            v11 = int(top_idx[i + 1, j + 1])
            v01 = int(top_idx[i, j + 1])
            for tri in ((v00, v10, v11), (v00, v11, v01)):
                p0, p1, p2 = verts_arr[tri[0] - 1], verts_arr[tri[1] - 1], verts_arr[tri[2] - 1]
                n = np.cross(p1 - p0, p2 - p0)
                n_norm = float(np.linalg.norm(n))
                if n_norm <= 1e-12 or n[2] <= 0.0:
                    raise ValueError(f"Invalid upward triangle normal in {zone.name}")
                slope_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(n[2]) / n_norm))))
                if slope_deg > max_slope_deg:
                    max_slope_deg = slope_deg
                faces.append(tri)

    if max_slope_deg > MAX_POTHOLE_SLOPE_DEG:
        raise ValueError(
            f"Pothole zone {zone.name} top slope {max_slope_deg:.2f} deg exceeds {MAX_POTHOLE_SLOPE_DEG:.1f} deg"
        )

    # Bottom surface (-Z outward normal).
    for i in range(nx - 1):
        for j in range(ny - 1):
            b00 = int(bot_idx[i, j])
            b10 = int(bot_idx[i + 1, j])
            b11 = int(bot_idx[i + 1, j + 1])
            b01 = int(bot_idx[i, j + 1])
            faces.append((b00, b01, b11))
            faces.append((b00, b11, b10))

    # Left wall y = +y_half_width (j = ny - 1, +Y outward normal).
    j_left = ny - 1
    faces.append((int(top_idx[0, j_left]), int(top_idx[1, j_left]), int(bot_idx[1, j_left])))
    for i in range(1, nx - 2):
        faces.append((int(top_idx[i, j_left]), int(top_idx[i + 1, j_left]), int(bot_idx[i + 1, j_left])))
        faces.append((int(top_idx[i, j_left]), int(bot_idx[i + 1, j_left]), int(bot_idx[i, j_left])))
    faces.append((int(top_idx[nx - 2, j_left]), int(top_idx[nx - 1, j_left]), int(bot_idx[nx - 2, j_left])))

    # Right wall y = -y_half_width (j = 0, -Y outward normal).
    faces.append((int(top_idx[0, 0]), int(bot_idx[1, 0]), int(top_idx[1, 0])))
    for i in range(1, nx - 2):
        faces.append((int(top_idx[i, 0]), int(bot_idx[i, 0]), int(bot_idx[i + 1, 0])))
        faces.append((int(top_idx[i, 0]), int(bot_idx[i + 1, 0]), int(top_idx[i + 1, 0])))
    faces.append((int(top_idx[nx - 2, 0]), int(bot_idx[nx - 2, 0]), int(top_idx[nx - 1, 0])))

    normal_index: dict[tuple[int, int, int], int] = {}
    normals: list[tuple[float, float, float]] = []
    face_lines: list[str] = []
    for a, b, c in faces:
        p0, p1, p2 = verts_arr[a - 1], verts_arr[b - 1], verts_arr[c - 1]
        n = np.cross(p1 - p0, p2 - p0)
        n_norm = float(np.linalg.norm(n))
        if n_norm <= 1e-12:
            nx_v, ny_v, nz_v = 0.0, 0.0, 1.0
        else:
            nx_v, ny_v, nz_v = float(n[0] / n_norm), float(n[1] / n_norm), float(n[2] / n_norm)
        key = (int(round(nx_v * 1e6)), int(round(ny_v * 1e6)), int(round(nz_v * 1e6)))
        n_idx = normal_index.get(key)
        if n_idx is None:
            normals.append((nx_v, ny_v, nz_v))
            n_idx = len(normals)
            normal_index[key] = n_idx
        face_lines.append(f"f {a}//{n_idx} {b}//{n_idx} {c}//{n_idx}")

    lines = [
        f"# Watertight randomized pothole zone: {zone.name}",
        f"# X=[{zone.x_start:.4f}, {zone.x_end:.4f}], deck_z={zone.deck_z:.4f}, max_slope_deg={max_slope_deg:.2f}",
        f"o {zone.name}",
    ]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices)
    lines.extend(f"vn {nx_v:.12f} {ny_v:.12f} {nz_v:.12f}" for nx_v, ny_v, nz_v in normals)
    lines.extend(face_lines)
    written = write_text_atomic(Path(out_path), "\n".join(lines) + "\n")
    return written.resolve()


def _append_randomized_cables_model(world_el: ET.Element, cables: tuple[RandomizedCable, ...], mu: float) -> None:
    if not cables:
        return
    model_el = ET.SubElement(world_el, "model", name="cable_bumps")
    ET.SubElement(model_el, "static").text = "true"
    link_el = ET.SubElement(model_el, "link", name="cables")
    for idx, cable in enumerate(cables, start=1):
        yaw_rad = math.radians(cable.yaw_deg)
        length_m = (2.0 * HALL_HALF_WIDTH_Y) / math.cos(yaw_rad)
        pose_text = f"{cable.x_m:.4f} 0 {cable.radius_m:.6f} 1.57079632679 0 {yaw_rad:.9f}"

        col = ET.SubElement(link_el, "collision", name=f"cable_{idx:02d}_collision")
        ET.SubElement(col, "pose").text = pose_text
        geom_c = ET.SubElement(col, "geometry")
        cyl_c = ET.SubElement(geom_c, "cylinder")
        ET.SubElement(cyl_c, "radius").text = f"{cable.radius_m:.6f}"
        ET.SubElement(cyl_c, "length").text = f"{length_m:.6f}"
        ode = ET.SubElement(ET.SubElement(ET.SubElement(col, "surface"), "friction"), "ode")
        ET.SubElement(ode, "mu").text = f"{mu:.4g}"
        ET.SubElement(ode, "mu2").text = f"{mu:.4g}"

        vis = ET.SubElement(link_el, "visual", name=f"cable_{idx:02d}_visual")
        ET.SubElement(vis, "pose").text = pose_text
        geom_v = ET.SubElement(vis, "geometry")
        cyl_v = ET.SubElement(geom_v, "cylinder")
        ET.SubElement(cyl_v, "radius").text = f"{cable.radius_m:.6f}"
        ET.SubElement(cyl_v, "length").text = f"{length_m:.6f}"
        mat = ET.SubElement(vis, "material")
        if cable.is_orange:
            ET.SubElement(mat, "ambient").text = "0.42 0.15 0.02 1"
            ET.SubElement(mat, "diffuse").text = "0.92 0.32 0.04 1"
        else:
            ET.SubElement(mat, "ambient").text = "0.04 0.04 0.04 1"
            ET.SubElement(mat, "diffuse").text = "0.08 0.08 0.08 1"


def _append_mesh_model(
    world_el: ET.Element,
    *,
    model_name: str,
    link_name: str,
    pose_text: str,
    mesh_uri: str,
    mu: float,
    ambient: str,
    diffuse: str,
    specular: str,
) -> None:
    model_el = ET.SubElement(world_el, "model", name=model_name)
    ET.SubElement(model_el, "static").text = "true"
    ET.SubElement(model_el, "pose").text = pose_text
    link_el = ET.SubElement(model_el, "link", name=link_name)

    col = ET.SubElement(link_el, "collision", name=f"{link_name}_collision")
    mesh_c = ET.SubElement(ET.SubElement(col, "geometry"), "mesh")
    ET.SubElement(mesh_c, "uri").text = mesh_uri
    ET.SubElement(mesh_c, "scale").text = "1 1 1"
    ode = ET.SubElement(ET.SubElement(ET.SubElement(col, "surface"), "friction"), "ode")
    ET.SubElement(ode, "mu").text = f"{mu:.4g}"
    ET.SubElement(ode, "mu2").text = f"{mu:.4g}"

    vis = ET.SubElement(link_el, "visual", name=f"{link_name}_visual")
    mesh_v = ET.SubElement(ET.SubElement(vis, "geometry"), "mesh")
    ET.SubElement(mesh_v, "uri").text = mesh_uri
    ET.SubElement(mesh_v, "scale").text = "1 1 1"
    mat = ET.SubElement(vis, "material")
    ET.SubElement(mat, "ambient").text = ambient
    ET.SubElement(mat, "diffuse").text = diffuse
    ET.SubElement(mat, "specular").text = specular


def generate_randomized_world_assets(
    world_key: str,
    out_dir: Path | str,
    *,
    base_worlds_dir: Path | None = None,
    base_xacro: Path | None = None,
    friction_mu_min: float | None = None,
) -> tuple[GeneratedWorldAssets, RandomizedWorldLayout]:
    parsed = parse_randomized_world_key(world_key)
    if parsed is None:
        raise ValueError(
            f"Invalid randomized world_key {world_key!r}; expected rand_<family>_<tier>_s<seed>"
        )
    family, tier, seed = parsed
    layout = sample_randomized_layout(family, tier, seed, friction_mu_min=friction_mu_min)

    worlds_root = Path(base_worlds_dir) if base_worlds_dir is not None else TORQUE_WORLDS_DIR
    src_sdf = (worlds_root / "long_hall.sdf").resolve()
    if not src_sdf.is_file():
        raise FileNotFoundError(f"Base long_hall.sdf not found: {src_sdf}")

    mesh_search = MESH_SEARCH_DIRS
    if base_worlds_dir is not None:
        mesh_search = tuple(dict.fromkeys((Path(base_worlds_dir).parent / "meshes", *MESH_SEARCH_DIRS)))

    tree = ET.parse(src_sdf)
    root = tree.getroot()
    world_el = root.find("world")
    if world_el is None or world_el.attrib.get("name") != EXPECTED_WORLD_NAME:
        raise ValueError(f'Expected <world name="{EXPECTED_WORLD_NAME}"> in {src_sdf}')

    physics_dt_s = _rewrite_physics(world_el, 0.0, src_sdf)

    for model_el in list(world_el.findall("model")):
        if model_el.attrib.get("name") == "cable_bumps":
            world_el.remove(model_el)

    mu_text = f"{layout.friction_mu:.4g}"
    for tag in ("mu", "mu2"):
        for el in world_el.iter(tag):
            el.text = mu_text

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    _append_randomized_cables_model(world_el, layout.cables, mu=layout.friction_mu)

    for idx, ramp in enumerate(layout.ramps, start=1):
        if ramp.slope_deg is not None:
            obj_path = write_ramp_obj(ramp, target_dir / f"{world_key}_{ramp.kind}_{idx:02d}.obj")
            mesh_uri = f"file://{obj_path.resolve()}"
        else:
            mesh_path = resolve_mesh_path(ramp.mesh_file, search_dirs=mesh_search)
            mesh_uri = f"file://{mesh_path}"
        if ramp.kind == "arch_ramp_7cm":
            ambient, diffuse, specular = "0.18 0.14 0.06 1", "0.55 0.42 0.10 1", "0.06 0.06 0.06 1"
            link_name = "arch"
        else:
            ambient, diffuse, specular = "0.08 0.08 0.08 1", "0.16 0.16 0.16 1", "0.03 0.03 0.03 1"
            link_name = "platform"
        _append_mesh_model(
            world_el,
            model_name=f"{ramp.kind}_{idx:02d}",
            link_name=link_name,
            pose_text=f"{ramp.x_center:.4f} 0 0 0 0 0",
            mesh_uri=mesh_uri,
            mu=layout.friction_mu,
            ambient=ambient,
            diffuse=diffuse,
            specular=specular,
        )

    for idx, zone in enumerate(layout.pothole_zones, start=1):
        obj_path = write_pothole_zone_obj(
            zone,
            target_dir / f"{world_key}_{zone.name}.obj",
            seed=seed * 31 + idx * 101,
        )
        _append_mesh_model(
            world_el,
            model_name=zone.name,
            link_name="track",
            pose_text="0 0 0 0 0 0",
            mesh_uri=f"file://{obj_path}",
            mu=layout.friction_mu,
            ambient="0.14 0.16 0.19 1",
            diffuse="0.24 0.27 0.31 1",
            specular="0.04 0.04 0.04 1",
        )

    ET.indent(tree, space="  ")
    xml_text = ET.tostring(root, encoding="unicode", xml_declaration=True)
    world_sdf = write_text_atomic(target_dir / f"{world_key}.sdf", xml_text + "\n").resolve()

    urdf_xacro: Path | None = None
    if layout.payload is not None:
        urdf_xacro = generate_payload_xacro(
            target_dir / f"{world_key}.urdf.xacro",
            mass_kg=layout.payload.mass_kg,
            xyz=layout.payload.xyz,
            box_size=layout.payload.box_size,
            base_xacro=base_xacro if base_xacro is not None else DEFAULT_NINO_XACRO,
        ).resolve()

    layout_json_text = json.dumps(layout.to_dict(), indent=2) + "\n"
    write_text_atomic(target_dir / "layout.json", layout_json_text)
    write_text_atomic(target_dir / f"{world_key}_layout.json", layout_json_text)

    assets = GeneratedWorldAssets(
        world_key=world_key,
        world_sdf=world_sdf,
        urdf_xacro=urdf_xacro,
        world_name=EXPECTED_WORLD_NAME,
        physics_dt_s=physics_dt_s,
    )
    validate_world_assets(assets)
    return assets, layout


@dataclass(frozen=True)
class PLRLevelEntry:
    world_key: str
    regret: float
    seen_count: int
    last_seen_ep: int
    unsolvable: bool = False

    def __post_init__(self) -> None:
        if type(self.world_key) is not str or not self.world_key.strip():
            raise ValueError("world_key must be a non-empty string")
        if isinstance(self.regret, bool) or not math.isfinite(float(self.regret)) or float(self.regret) < 0.0:
            raise ValueError("regret must be finite and >= 0.0")
        if type(self.seen_count) is not int or self.seen_count < 1:
            raise ValueError("seen_count must be an integer >= 1")
        if type(self.last_seen_ep) is not int or self.last_seen_ep < 0:
            raise ValueError("last_seen_ep must be an integer >= 0")
        if type(self.unsolvable) is not bool:
            raise ValueError("unsolvable must be a boolean")
        object.__setattr__(self, "regret", float(self.regret))

    def to_dict(self) -> dict[str, Any]:
        return {
            "world_key": self.world_key,
            "regret": float(self.regret),
            "seen_count": int(self.seen_count),
            "last_seen_ep": int(self.last_seen_ep),
            "unsolvable": bool(self.unsolvable),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PLRLevelEntry:
        return cls(
            world_key=str(data["world_key"]),
            regret=float(data["regret"]),
            seen_count=int(data["seen_count"]),
            last_seen_ep=int(data["last_seen_ep"]),
            unsolvable=bool(data.get("unsolvable", False)),
        )


class PLRLevelBuffer:
    def __init__(
        self,
        *,
        alpha: float = 1.0,
        staleness_coef: float = 0.1,
        eps: float = 1e-3,
        max_entries: int = 256,
        entries: dict[str, PLRLevelEntry] | list[PLRLevelEntry] | tuple[PLRLevelEntry, ...] | None = None,
        total_ep: int = 0,
    ) -> None:
        if isinstance(alpha, bool) or not math.isfinite(float(alpha)) or float(alpha) < 0.0:
            raise ValueError("alpha must be finite and >= 0.0")
        if isinstance(staleness_coef, bool) or not math.isfinite(float(staleness_coef)) or float(staleness_coef) < 0.0:
            raise ValueError("staleness_coef must be finite and >= 0.0")
        if isinstance(eps, bool) or not math.isfinite(float(eps)) or float(eps) <= 0.0:
            raise ValueError("eps must be finite and > 0.0")
        if type(max_entries) is not int or max_entries < 1:
            raise ValueError("max_entries must be an integer >= 1")
        if type(total_ep) is not int or total_ep < 0:
            raise ValueError("total_ep must be an integer >= 0")

        self.alpha = float(alpha)
        self.staleness_coef = float(staleness_coef)
        self.eps = float(eps)
        self.max_entries = max_entries
        self._total_ep = total_ep
        self._entries: dict[str, PLRLevelEntry] = {}
        if entries is not None:
            seq = entries.values() if isinstance(entries, dict) else entries
            for item in seq:
                self._entries[item.world_key] = item
                self._total_ep = max(self._total_ep, item.last_seen_ep)

    def __len__(self) -> int:
        return len(self._entries)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PLRLevelBuffer):
            return NotImplemented
        return (
            self.alpha == other.alpha
            and self.staleness_coef == other.staleness_coef
            and self.eps == other.eps
            and self.max_entries == other.max_entries
            and self._total_ep == other._total_ep
            and self._entries == other._entries
        )

    @property
    def active_count(self) -> int:
        return sum(1 for e in self._entries.values() if not e.unsolvable)

    @property
    def entries(self) -> dict[str, PLRLevelEntry]:
        return dict(self._entries)

    def record(
        self,
        world_key: str,
        ep_idx: int,
        regret: float,
        unsolvable: bool = False,
    ) -> PLRLevelEntry:
        if type(ep_idx) is not int or ep_idx < 0:
            raise ValueError("ep_idx must be an integer >= 0")
        if isinstance(regret, bool) or not math.isfinite(float(regret)):
            raise ValueError("regret must be a finite number")
        prev = self._entries.get(world_key)
        seen_count = prev.seen_count + 1 if prev is not None else 1
        entry = PLRLevelEntry(
            world_key=world_key,
            regret=max(0.0, float(regret)),
            seen_count=seen_count,
            last_seen_ep=ep_idx,
            unsolvable=bool(unsolvable),
        )
        self._entries[world_key] = entry
        self._total_ep = max(self._total_ep, ep_idx)
        if len(self._entries) > self.max_entries:
            victim_key = min(
                self._entries.keys(),
                key=lambda k: (
                    not self._entries[k].unsolvable,
                    self._entries[k].regret,
                    self._entries[k].last_seen_ep,
                    k,
                ),
            )
            del self._entries[victim_key]
        return entry

    def weights(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for wk, entry in self._entries.items():
            if entry.unsolvable:
                continue
            staleness = max(0, self._total_ep - entry.last_seen_ep)
            regret_term = (max(0.0, entry.regret) + self.eps) ** self.alpha
            staleness_bonus = 1.0 + self.staleness_coef * staleness
            out[wk] = float(regret_term * staleness_bonus)
        return out

    def sample_world_key(self, rng: Any = None) -> str | None:
        w_map = self.weights()
        if not w_map:
            return None
        keys = list(w_map.keys())
        vals = [w_map[k] for k in keys]
        total = float(sum(vals))
        if total <= 0.0 or not math.isfinite(total):
            return keys[0]
        if rng is None:
            rng = np.random.default_rng()
        u = float(rng.random()) * total
        acc = 0.0
        for k, w in zip(keys, vals):
            acc += w
            if u <= acc:
                return k
        return keys[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": float(self.alpha),
            "staleness_coef": float(self.staleness_coef),
            "eps": float(self.eps),
            "max_entries": int(self.max_entries),
            "total_ep": int(self._total_ep),
            "entries": {k: v.to_dict() for k, v in self._entries.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PLRLevelBuffer:
        raw_entries = data.get("entries", {})
        parsed_entries = {
            str(k): PLRLevelEntry.from_dict(v)
            for k, v in raw_entries.items()
        }
        return cls(
            alpha=float(data.get("alpha", 1.0)),
            staleness_coef=float(data.get("staleness_coef", 0.1)),
            eps=float(data.get("eps", 1e-3)),
            max_entries=int(data.get("max_entries", 256)),
            entries=parsed_entries,
            total_ep=int(data.get("total_ep", 0)),
        )


__all__ = [
    "ACTIVE_X_MAX",
    "ACTIVE_X_MIN",
    "GOAL_SAFE_X_MAX",
    "GOAL_SAFE_X_MIN",
    "MAX_POTHOLE_SLOPE_DEG",
    "MAX_RAMP_SLOPE_DEG",
    "MAX_TRAPEZOID_RAMP_SLOPE_DEG",
    "MIN_ADR_FRICTION_MU",
    "PLRLevelBuffer",
    "PLRLevelEntry",
    "RANDOMIZED_FAMILIES",
    "RANDOMIZED_TIERS",
    "RAMP_SPECS",
    "SPAWN_SAFE_X_MAX",
    "SPAWN_SAFE_X_MIN",
    "TIER_FRICTION_RANGES",
    "TIER_POTHOLE_DEPTH_RANGES",
    "TIER_POTHOLE_ENTRY_SLOPE_DEG_RANGES",
    "TIER_POTHOLE_WALL_SLOPE_DEG_RANGES",
    "TIER_RAMP_HEIGHT_RANGES",
    "TIER_RAMP_SLOPE_DEG_RANGES",
    "TIER_TRAPEZOID_RAMP_SLOPE_DEG_RANGES",
    "RandomizedCable",
    "RandomizedPotholeCavity",
    "RandomizedPotholeZone",
    "RandomizedRamp",
    "RandomizedWorldLayout",
    "generate_randomized_world_assets",
    "parse_randomized_world_key",
    "randomized_world_bucket",
    "sample_randomized_layout",
    "validate_layout",
    "write_pothole_zone_obj",
    "write_ramp_obj",
]
