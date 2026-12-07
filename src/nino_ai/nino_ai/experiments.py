from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from nino_control.governor_core import GovernorSettings, ReactiveGovernor

from .contracts import (
    FEATURE_DIM,
    PRED_STATE_DIM,
    OperatingEnvelope,
    SensorSnapshot,
    contract_identity,
    is_finite_number,
)
from .governor import GovernorConfig, PredictiveReferenceGovernor, ProjectionPreviewAdapter, RiskWeights
from .history import CausalHistoryBuffer, GRUTemporalEncoder, extract_physics_features
from .learning import RecurrentSAC, RecurrentSACConfig
from .reward import NinoAIReward, RewardConfig, RewardStepInput
from .runtime import ControllerMode, NinoAIRuntime, profile_runtime_latency
from .safety import SafetySupervisor
from .world_model import (
    CounterfactualPair,
    NinoWorldEnsemble,
    NominalClosedLoopDynamics,
    WorldModelTrajectory,
    evaluate_counterfactual_accuracy,
    evaluate_multistep_rollout,
    train_world_model,
)

GRAVITY_M_S2 = 9.80665


@dataclass(frozen=True)
class TerrainSegment:
    kind: str
    start_m: float
    end_m: float
    roughness: float = 0.0
    bump_height_m: float = 0.0
    asymmetry: float = 0.0
    grade_rad: float = 0.0
    friction_mu: float = 1.0
    caster_drag: float = 0.0

    def __post_init__(self) -> None:
        if self.end_m <= self.start_m:
            raise ValueError("TerrainSegment end_m must exceed start_m")
        if not (is_finite_number(self.friction_mu) and 0.1 <= self.friction_mu <= 1.5):
            raise ValueError("friction_mu must lie in [0.1, 1.5]")
        if not (is_finite_number(self.asymmetry) and -1.0 <= self.asymmetry <= 1.0):
            raise ValueError("asymmetry must lie in [-1.0, 1.0]")


@dataclass(frozen=True)
class TerrainScenario:
    scenario_id: str
    split: str
    category: str
    route_length_m: float = 4.0
    cruise_m_s: float = 0.32
    deadline_s: float = 28.0
    payload_mass_kg: float = 0.0
    base_friction_mu: float = 1.0
    sensor_noise_scale: float = 0.02
    segments: tuple[TerrainSegment, ...] = ()

    def __post_init__(self) -> None:
        if self.split not in ("train", "val", "heldout"):
            raise ValueError("split must be 'train', 'val', or 'heldout'")
        if self.route_length_m <= 0.0 or self.cruise_m_s <= 0.0 or self.deadline_s <= 0.0:
            raise ValueError("route_length_m, cruise_m_s, and deadline_s must be positive")


def build_terrain_bank(seed: int = 42) -> dict[str, tuple[TerrainScenario, ...]]:
    rng = np.random.default_rng(int(seed))

    def jitter(val: float, span: float, lo: float, hi: float) -> float:
        return float(max(lo, min(hi, val + rng.uniform(-span, span))))

    train = (
        TerrainScenario(
            scenario_id="tr_flat_01",
            split="train",
            category="flat",
            segments=(TerrainSegment("flat", 0.0, 4.0),),
        ),
        TerrainScenario(
            scenario_id="tr_cable_01",
            split="train",
            category="cable",
            segments=(
                TerrainSegment("cable", jitter(1.1, 0.1, 0.7, 1.4), 2.1, roughness=0.75, bump_height_m=0.020),
                TerrainSegment("cable", 2.5, 3.3, roughness=0.85, bump_height_m=0.022),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_cable_02",
            split="train",
            category="cable",
            payload_mass_kg=2.5,
            segments=(
                TerrainSegment("cable", 0.8, 2.0, roughness=0.95, bump_height_m=0.025, caster_drag=0.18),
                TerrainSegment("cable", 2.6, 3.5, roughness=0.65, bump_height_m=0.018),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_pothole_01",
            split="train",
            category="pothole",
            segments=(
                TerrainSegment("pothole", 0.9, 2.2, roughness=1.05, bump_height_m=0.024, asymmetry=0.15),
                TerrainSegment("pothole", 2.6, 3.4, roughness=0.85, bump_height_m=0.020, asymmetry=-0.10),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_pothole_02",
            split="train",
            category="pothole",
            segments=(
                TerrainSegment("pothole", 1.2, 2.8, roughness=1.15, bump_height_m=0.026, asymmetry=0.20),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_asym_pothole_01",
            split="train",
            category="asymmetric_pothole",
            segments=(
                TerrainSegment("asymmetric_pothole", 0.8, 2.1, roughness=1.0, bump_height_m=0.024, asymmetry=0.75),
                TerrainSegment("asymmetric_pothole", 2.4, 3.4, roughness=0.9, bump_height_m=0.022, asymmetry=-0.70),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_asym_pothole_02",
            split="train",
            category="asymmetric_pothole",
            segments=(
                TerrainSegment("asymmetric_pothole", 1.0, 2.7, roughness=1.1, bump_height_m=0.025, asymmetry=-0.80),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_ramp_up_01",
            split="train",
            category="ramp_up",
            segments=(
                TerrainSegment("ramp_up", 0.8, 2.9, roughness=0.12, grade_rad=0.12),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_ramp_up_02",
            split="train",
            category="ramp_up",
            payload_mass_kg=3.0,
            segments=(
                TerrainSegment("ramp_up", 0.7, 2.5, roughness=0.18, grade_rad=0.14),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_ramp_down_01",
            split="train",
            category="ramp_down",
            segments=(
                TerrainSegment("ramp_down", 0.9, 2.8, roughness=0.25, grade_rad=-0.11),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_low_friction_01",
            split="train",
            category="low_friction",
            base_friction_mu=0.55,
            segments=(
                TerrainSegment("low_friction", 0.7, 2.9, roughness=0.60, bump_height_m=0.014, asymmetry=0.45, friction_mu=0.40),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_heavy_payload_01",
            split="train",
            category="heavy_payload",
            payload_mass_kg=6.5,
            segments=(
                TerrainSegment("heavy_payload", 0.8, 2.0, roughness=0.55, bump_height_m=0.016, grade_rad=0.08),
                TerrainSegment("heavy_payload", 2.3, 3.4, roughness=0.70, bump_height_m=0.018),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_caster_snag_01",
            split="train",
            category="caster_snag",
            segments=(
                TerrainSegment("caster_snag", 0.9, 2.3, roughness=0.75, bump_height_m=0.018, asymmetry=0.55, caster_drag=0.55),
                TerrainSegment("caster_snag", 2.6, 3.4, roughness=0.55, bump_height_m=0.014, asymmetry=-0.45, caster_drag=0.45),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_mixed_01",
            split="train",
            category="mixed",
            payload_mass_kg=2.0,
            segments=(
                TerrainSegment("cable", 0.7, 1.5, roughness=0.85, bump_height_m=0.022),
                TerrainSegment("ramp_up", 1.6, 2.6, roughness=0.15, grade_rad=0.11),
                TerrainSegment("asymmetric_pothole", 2.7, 3.5, roughness=0.95, bump_height_m=0.022, asymmetry=0.65),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_mixed_02",
            split="train",
            category="mixed",
            base_friction_mu=0.75,
            segments=(
                TerrainSegment("caster_snag", 0.8, 1.7, roughness=0.70, bump_height_m=0.017, asymmetry=-0.50, caster_drag=0.50),
                TerrainSegment("low_friction", 1.8, 2.7, roughness=0.55, bump_height_m=0.015, asymmetry=0.40, friction_mu=0.42),
                TerrainSegment("ramp_down", 2.8, 3.6, roughness=0.35, grade_rad=-0.10),
            ),
        ),
        TerrainScenario(
            scenario_id="tr_mixed_03",
            split="train",
            category="mixed",
            payload_mass_kg=4.0,
            segments=(
                TerrainSegment("pothole", 0.6, 1.6, roughness=1.0, bump_height_m=0.024, asymmetry=0.30),
                TerrainSegment("ramp_up", 1.8, 2.7, roughness=0.20, grade_rad=0.13),
                TerrainSegment("cable", 2.9, 3.6, roughness=0.80, bump_height_m=0.021, caster_drag=0.25),
            ),
        ),
    )

    val = (
        TerrainScenario(
            scenario_id="val_cable_01",
            split="val",
            category="cable",
            segments=(
                TerrainSegment("cable", 1.0, 2.3, roughness=0.90, bump_height_m=0.023, caster_drag=0.15),
            ),
        ),
        TerrainScenario(
            scenario_id="val_asym_01",
            split="val",
            category="asymmetric_pothole",
            segments=(
                TerrainSegment("asymmetric_pothole", 0.9, 2.4, roughness=1.05, bump_height_m=0.024, asymmetry=0.78),
            ),
        ),
        TerrainScenario(
            scenario_id="val_ramp_01",
            split="val",
            category="ramp_up",
            payload_mass_kg=2.5,
            segments=(
                TerrainSegment("ramp_up", 0.8, 2.7, roughness=0.16, grade_rad=0.13),
            ),
        ),
        TerrainScenario(
            scenario_id="val_caster_01",
            split="val",
            category="caster_snag",
            segments=(
                TerrainSegment("caster_snag", 1.1, 2.6, roughness=0.80, bump_height_m=0.019, asymmetry=-0.55, caster_drag=0.58),
            ),
        ),
        TerrainScenario(
            scenario_id="val_mixed_01",
            split="val",
            category="mixed",
            payload_mass_kg=3.0,
            segments=(
                TerrainSegment("cable", 0.7, 1.5, roughness=0.88, bump_height_m=0.022),
                TerrainSegment("low_friction", 1.7, 2.5, roughness=0.60, bump_height_m=0.015, asymmetry=0.45, friction_mu=0.42),
                TerrainSegment("ramp_up", 2.6, 3.5, roughness=0.18, grade_rad=0.12),
            ),
        ),
    )

    heldout = (
        TerrainScenario(
            scenario_id="ho_flat_01",
            split="heldout",
            category="flat",
            segments=(TerrainSegment("flat", 0.0, 4.0),),
        ),
        TerrainScenario(
            scenario_id="ho_cable_01",
            split="heldout",
            category="cable",
            payload_mass_kg=1.5,
            segments=(
                TerrainSegment("cable", 0.9, 1.9, roughness=0.92, bump_height_m=0.024, caster_drag=0.12),
                TerrainSegment("cable", 2.4, 3.4, roughness=0.88, bump_height_m=0.023),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_pothole_01",
            split="heldout",
            category="pothole",
            segments=(
                TerrainSegment("pothole", 0.85, 2.15, roughness=1.12, bump_height_m=0.026, asymmetry=-0.22),
                TerrainSegment("pothole", 2.55, 3.45, roughness=0.95, bump_height_m=0.022, asymmetry=0.18),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_asym_pothole_01",
            split="heldout",
            category="asymmetric_pothole",
            segments=(
                TerrainSegment("asymmetric_pothole", 0.95, 2.25, roughness=1.08, bump_height_m=0.025, asymmetry=-0.82),
                TerrainSegment("asymmetric_pothole", 2.50, 3.40, roughness=0.96, bump_height_m=0.023, asymmetry=0.72),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_ramp_up_01",
            split="heldout",
            category="ramp_up",
            payload_mass_kg=3.5,
            segments=(
                TerrainSegment("ramp_up", 0.75, 2.85, roughness=0.18, grade_rad=0.135),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_ramp_down_01",
            split="heldout",
            category="ramp_down",
            segments=(
                TerrainSegment("ramp_down", 0.85, 2.95, roughness=0.35, bump_height_m=0.010, grade_rad=-0.12),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_low_friction_01",
            split="heldout",
            category="low_friction",
            base_friction_mu=0.52,
            segments=(
                TerrainSegment("low_friction", 0.80, 3.00, roughness=0.68, bump_height_m=0.016, asymmetry=-0.52, friction_mu=0.38),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_heavy_payload_01",
            split="heldout",
            category="heavy_payload",
            payload_mass_kg=7.0,
            segments=(
                TerrainSegment("heavy_payload", 0.80, 1.95, roughness=0.60, bump_height_m=0.018, grade_rad=0.09),
                TerrainSegment("heavy_payload", 2.25, 3.35, roughness=0.82, bump_height_m=0.021, caster_drag=0.20),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_caster_snag_01",
            split="heldout",
            category="caster_snag",
            segments=(
                TerrainSegment("caster_snag", 0.90, 2.35, roughness=0.85, bump_height_m=0.020, asymmetry=0.62, caster_drag=0.60),
                TerrainSegment("caster_snag", 2.60, 3.45, roughness=0.65, bump_height_m=0.016, asymmetry=-0.50, caster_drag=0.48),
            ),
        ),
        TerrainScenario(
            scenario_id="ho_mixed_01",
            split="heldout",
            category="mixed",
            payload_mass_kg=3.0,
            base_friction_mu=0.80,
            segments=(
                TerrainSegment("cable", 0.65, 1.45, roughness=0.90, bump_height_m=0.023, caster_drag=0.20),
                TerrainSegment("ramp_up", 1.55, 2.45, roughness=0.16, grade_rad=0.125),
                TerrainSegment("asymmetric_pothole", 2.55, 3.55, roughness=1.05, bump_height_m=0.024, asymmetry=0.74, friction_mu=0.48),
            ),
        ),
    )

    return {"train": train, "val": val, "heldout": heldout}


@dataclass(frozen=True)
class FixtureStepInfo:
    progress_m: float
    cross_track_m: float
    heading_rad: float
    actual_v_m_s: float
    actual_yaw_rad_s: float
    vertical_accel_m_s2: float
    pitch_rad: float
    pitch_rate_rad_s: float
    roll_rad: float
    roll_rate_rad_s: float
    road_pitch_rad: float
    motor_load_proxy: float
    stalled: bool
    succeeded: bool
    failed: bool
    failure_reason: str | None
    terminated: bool
    truncated: bool
    pred_state: np.ndarray


class ClosedLoopTerrainFixture:
    fixture_kind = "closed_loop_software_physics_fixture"
    calibrated_to_gazebo = False
    calibrated_to_hardware = False

    def __init__(
        self,
        scenario: TerrainScenario,
        *,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        seed: int = 0,
    ) -> None:
        self.scenario = scenario
        self.envelope = envelope
        self.seed = int(seed)
        self._rng = np.random.default_rng(self.seed)
        self.reset(seed=self.seed)

    def reset(self, *, seed: int | None = None) -> SensorSnapshot:
        if seed is not None:
            self.seed = int(seed)
        self._rng = np.random.default_rng(self.seed)
        self.time_s = 0.0
        self.x_m = 0.0
        self.y_m = 0.0
        self.heading_rad = 0.0
        self.v_l_m_s = 0.0
        self.v_r_m_s = 0.0
        self.roll_rad = 0.0
        self.pitch_rad = 0.0
        self.roll_rate = 0.0
        self.pitch_rate = 0.0
        self.yaw_rate = 0.0
        self.v_accel_m_s2 = 0.0
        self.motor_load = 0.0
        self.stall_elapsed_s = 0.0
        self.prev_requested_alpha = 1.0
        self.prev_accepted_v = 0.0
        self.prev_accepted_yaw = 0.0
        self.step_count = 0
        self.done = False
        return self._build_snapshot(nominal_cmd=(0.0, 0.0), stamp_s=0.0)

    def save_state(self) -> dict[str, Any]:
        return {
            "rng_state": self._rng.bit_generator.state,
            "time_s": self.time_s,
            "x_m": self.x_m,
            "y_m": self.y_m,
            "heading_rad": self.heading_rad,
            "v_l_m_s": self.v_l_m_s,
            "v_r_m_s": self.v_r_m_s,
            "roll_rad": self.roll_rad,
            "pitch_rad": self.pitch_rad,
            "roll_rate": self.roll_rate,
            "pitch_rate": self.pitch_rate,
            "yaw_rate": self.yaw_rate,
            "v_accel_m_s2": self.v_accel_m_s2,
            "motor_load": self.motor_load,
            "stall_elapsed_s": self.stall_elapsed_s,
            "prev_requested_alpha": self.prev_requested_alpha,
            "prev_accepted_v": self.prev_accepted_v,
            "prev_accepted_yaw": self.prev_accepted_yaw,
            "step_count": self.step_count,
            "done": self.done,
        }

    def restore_state(self, state: Mapping[str, Any]) -> None:
        self._rng = np.random.default_rng(self.seed)
        self._rng.bit_generator.state = state["rng_state"]
        for key in (
            "time_s",
            "x_m",
            "y_m",
            "heading_rad",
            "v_l_m_s",
            "v_r_m_s",
            "roll_rad",
            "pitch_rad",
            "roll_rate",
            "pitch_rate",
            "yaw_rate",
            "v_accel_m_s2",
            "motor_load",
            "stall_elapsed_s",
            "prev_requested_alpha",
            "prev_accepted_v",
            "prev_accepted_yaw",
            "step_count",
            "done",
        ):
            setattr(self, key, state[key])

    def _terrain_at(self, x_m: float) -> tuple[float, float, float, float, float, float]:
        roughness = 0.0
        bump_h = 0.0
        asym = 0.0
        grade = 0.0
        mu = self.scenario.base_friction_mu
        caster = 0.0
        for seg in self.scenario.segments:
            if seg.start_m <= x_m <= seg.end_m:
                # Smooth entry/exit apron yields causal proprioceptive onset before peak bump severity.
                entry = min(1.0, (x_m - seg.start_m) / 0.22)
                exit_ = min(1.0, (seg.end_m - x_m) / 0.12)
                blend = 0.35 + 0.65 * min(entry, exit_)
                roughness = max(roughness, seg.roughness * blend)
                bump_h = max(bump_h, seg.bump_height_m * blend)
                if abs(seg.asymmetry) > abs(asym):
                    asym = seg.asymmetry * blend
                grade += seg.grade_rad * min(1.0, (x_m - seg.start_m) / 0.15)
                mu = min(mu, seg.friction_mu)
                caster = max(caster, seg.caster_drag * blend)
        return roughness, bump_h, asym, grade, mu, caster

    def nominal_mission_cmd(self, time_s: float | None = None) -> tuple[float, float]:
        t = self.time_s if time_s is None else float(time_s)
        sc = self.scenario
        env = self.envelope
        if t >= sc.deadline_s:
            return (0.0, 0.0)
        remaining = max(0.0, sc.route_length_m - self.x_m)
        approach = min(1.0, remaining / 0.35)
        startup = min(1.0, (t + env.control_dt_s) / 0.50)
        nom_v = min(env.max_forward_m_s, sc.cruise_m_s * max(0.25, approach) * startup)
        if remaining <= 1e-4:
            return (0.0, 0.0)
        raw_yaw = -1.6 * self.y_m - 1.2 * self.heading_rad
        max_yaw_by_v = (0.85 * nom_v) / (0.5 * env.wheel_track_m)
        yaw_cap = min(0.95 * env.max_yaw_rad_s, max_yaw_by_v)
        nom_yaw = max(-yaw_cap, min(yaw_cap, raw_yaw))
        return (float(nom_v), float(nom_yaw))

    def _build_snapshot(
        self,
        *,
        nominal_cmd: tuple[float, float],
        stamp_s: float,
    ) -> SensorSnapshot:
        env = self.envelope
        noise = self.scenario.sensor_noise_scale
        gx = -GRAVITY_M_S2 * math.sin(self.pitch_rad)
        gy = GRAVITY_M_S2 * math.cos(self.pitch_rad) * math.sin(self.roll_rad)
        gz = GRAVITY_M_S2 * math.cos(self.pitch_rad) * math.cos(self.roll_rad)
        # Project dynamic vertical acceleration back into body frame so gravity compensation recovers v_accel_m_s2.
        az_dyn = self.v_accel_m_s2 + float(self._rng.normal(0.0, noise * 2.0))
        ax = gx - az_dyn * math.sin(self.pitch_rad) + float(self._rng.normal(0.0, noise))
        ay = gy + az_dyn * math.cos(self.pitch_rad) * math.sin(self.roll_rad) + float(self._rng.normal(0.0, noise))
        az = gz + az_dyn * math.cos(self.pitch_rad) * math.cos(self.roll_rad)

        gyro_x = self.roll_rate + float(self._rng.normal(0.0, noise * 0.5))
        gyro_y = self.pitch_rate + float(self._rng.normal(0.0, noise * 0.5))
        gyro_z = self.yaw_rate + float(self._rng.normal(0.0, noise * 0.5))

        return SensorSnapshot(
            stamp_s=float(stamp_s),
            receipt_s=float(stamp_s + 0.004),
            accel_xyz=(float(ax), float(ay), float(az)),
            gyro_xyz=(float(gyro_x), float(gyro_y), float(gyro_z)),
            roll_rad=float(self.roll_rad),
            pitch_rad=float(self.pitch_rad),
            wheel_l_rad_s=float(self.v_l_m_s / env.wheel_radius_l_m),
            wheel_r_rad_s=float(self.v_r_m_s / env.wheel_radius_r_m),
            nominal_v_m_s=float(nominal_cmd[0]),
            nominal_yaw_rad_s=float(nominal_cmd[1]),
            prev_requested_alpha=float(self.prev_requested_alpha),
            prev_accepted_v_m_s=float(self.prev_accepted_v),
            prev_accepted_yaw_rad_s=float(self.prev_accepted_yaw),
            imu_age_s=0.008,
            wheel_age_s=0.008,
            command_age_s=0.012,
            motor_load_proxy=float(self.motor_load),
            permission=True,
            emergency_stop=False,
            fault=False,
            sensors_fresh=True,
            includes_gravity=True,
        )

    def warmup_runtime(self, runtime: NinoAIRuntime) -> SensorSnapshot:
        runtime.reset()
        n_frames = runtime.history_buffer.required_frames
        dt = self.envelope.control_dt_s
        for i in range(n_frames - 1):
            t_warm = -dt * (n_frames - 1 - i)
            snap = self._build_snapshot(nominal_cmd=(0.0, 0.0), stamp_s=t_warm)
            runtime.step(snap, road_pitch_rad=0.0, deterministic=True)
        start_nom = self.nominal_mission_cmd(0.0)
        return self._build_snapshot(nominal_cmd=start_nom, stamp_s=0.0)

    def step(
        self,
        accepted_cmd: tuple[float, float],
        *,
        requested_alpha: float = 1.0,
    ) -> tuple[SensorSnapshot, FixtureStepInfo]:
        env = self.envelope
        sc = self.scenario
        dt = env.control_dt_s
        substeps = 5
        h = dt / substeps
        mass_scale = 1.0 + sc.payload_mass_kg / 15.0
        tau_w = 0.15 * mass_scale

        v_cmd = max(0.0, min(env.max_forward_m_s, float(accepted_cmd[0])))
        w_cmd = max(-env.max_yaw_rad_s, min(env.max_yaw_rad_s, float(accepted_cmd[1])))
        half_cmd = 0.5 * env.wheel_track_m * w_cmd
        wl_cmd = max(0.0, v_cmd - half_cmd)
        wr_cmd = max(0.0, v_cmd + half_cmd)

        peak_az_step = 0.0
        road_pitch = 0.0

        for _ in range(substeps):
            self.time_s += h
            rough, bump_h, asym, grade, mu, caster = self._terrain_at(self.x_m)
            road_pitch = grade

            grade_drag = 0.45 * math.sin(grade) * mass_scale
            lip_drag = 2.6 * bump_h * (0.4 + 0.6 * rough) * mass_scale
            caster_load = 0.24 * caster * mass_scale
            resist = max(0.0, grade_drag + lip_drag + caster_load)

            v_body_prev = 0.5 * (self.v_l_m_s + self.v_r_m_s)
            # Low command torque on steep uphill/heavy load/snag risks drive-wheel stall.
            stall_threshold_v = 0.95 * resist
            stalling_now = (
                v_cmd >= 0.03
                and resist > 0.082
                and v_cmd < stall_threshold_v
                and v_body_prev < stall_threshold_v + 0.02
            )

            traction = min(1.0, 0.55 + 0.45 * mu)
            asym_drag_l = max(0.0, asym) * (0.14 * rough + 0.18 * caster)
            asym_drag_r = max(0.0, -asym) * (0.14 * rough + 0.18 * caster)

            if stalling_now:
                eff_wl = 0.006
                eff_wr = 0.006
            else:
                eff_wl = max(0.0, wl_cmd * traction - 0.18 * resist - asym_drag_l * v_body_prev)
                eff_wr = max(0.0, wr_cmd * traction - 0.18 * resist - asym_drag_r * v_body_prev)

            alpha_w = 1.0 - math.exp(-h / tau_w)
            self.v_l_m_s += alpha_w * (eff_wl - self.v_l_m_s)
            self.v_r_m_s += alpha_w * (eff_wr - self.v_r_m_s)

            v_body = 0.5 * (self.v_l_m_s + self.v_r_m_s)
            w_wheel = (self.v_r_m_s - self.v_l_m_s) / env.wheel_track_m

            spatial_wave = 0.55 + 0.45 * math.sin(2.0 * math.pi * self.x_m / 0.24)
            v2 = v_body * v_body
            mu_amp = 1.0 / max(0.45, mu**0.5)

            impact_mag = spatial_wave * (24.0 * rough + 260.0 * bump_h) * v2 * mu_amp
            impact_sign = 1.0 if math.cos(2.0 * math.pi * self.x_m / 0.24) >= 0.0 else -0.85
            target_az = impact_sign * impact_mag
            self.v_accel_m_s2 = 0.50 * self.v_accel_m_s2 + 0.50 * target_az
            if abs(self.v_accel_m_s2) > abs(peak_az_step):
                peak_az_step = self.v_accel_m_s2

            pitch_target = grade + 0.16 * (rough + 10.0 * bump_h) * v2 * math.sin(2.0 * math.pi * self.x_m / 0.26)
            pitch_acc = 26.0 * (pitch_target - self.pitch_rad) - 7.5 * self.pitch_rate
            pitch_acc += (18.0 * rough + 210.0 * bump_h) * v2 * math.cos(2.0 * math.pi * self.x_m / 0.22)
            self.pitch_rate += pitch_acc * h
            self.pitch_rad += self.pitch_rate * h

            roll_target = 0.18 * asym * (rough + 12.0 * bump_h) * v2 * mu_amp
            roll_acc = 28.0 * (roll_target - self.roll_rad) - 7.5 * self.roll_rate
            roll_acc += (16.0 * asym * rough + 180.0 * asym * bump_h + 10.0 * caster * (1.0 if asym >= 0 else -1.0)) * v2 * mu_amp
            self.roll_rate += roll_acc * h
            self.roll_rad += self.roll_rate * h

            yaw_kick = (
                4.2 * asym * (rough + 10.0 * bump_h)
                + 2.4 * caster * (1.0 if asym >= 0.0 else -1.0)
            ) * v2 / max(0.35, mu)
            self.yaw_rate = 0.60 * self.yaw_rate + 0.40 * (w_wheel * traction + yaw_kick)

            self.heading_rad += self.yaw_rate * h
            self.x_m += v_body * math.cos(self.heading_rad) * h
            self.y_m += v_body * math.sin(self.heading_rad) * h

            load_target = min(
                2.5,
                0.35 * (v_cmd / env.max_forward_m_s) + 1.8 * resist + (0.9 if stalling_now else 0.0),
            )
            self.motor_load = 0.70 * self.motor_load + 0.30 * load_target

        v_body_end = 0.5 * (self.v_l_m_s + self.v_r_m_s)
        max_wheel = max(abs(self.v_l_m_s), abs(self.v_r_m_s))
        motion_cmd = v_cmd >= 0.05
        stalled_step = motion_cmd and max_wheel < env.stall_speed_m_s
        if stalled_step:
            self.stall_elapsed_s += dt
        else:
            self.stall_elapsed_s = 0.0

        self.prev_requested_alpha = float(requested_alpha)
        self.prev_accepted_v = v_cmd
        self.prev_accepted_yaw = w_cmd
        self.step_count += 1

        failure_reason: str | None = None
        if abs(self.roll_rad) > env.max_tilt_rad or abs(self.pitch_rad) > env.max_tilt_rad:
            failure_reason = "excessive_tilt"
        elif abs(self.y_m) > 0.35:
            failure_reason = "corridor_departure"
        elif self.stall_elapsed_s >= env.stall_window_s - 1e-9:
            failure_reason = "prolonged_stall"

        failed = failure_reason is not None
        succeeded = (not failed) and self.x_m >= sc.route_length_m
        terminated = failed or succeeded
        truncated = (not terminated) and (self.time_s >= sc.deadline_s - 1e-9)
        self.done = terminated or truncated

        next_nom = (0.0, 0.0) if self.done else self.nominal_mission_cmd(self.time_s)
        next_snap = self._build_snapshot(nominal_cmd=next_nom, stamp_s=self.time_s)

        pred_state = np.array(
            [
                v_body_end,
                self.yaw_rate,
                self.y_m,
                self.pitch_rate,
                self.roll_rate,
                abs(peak_az_step),
                self.motor_load,
            ],
            dtype=np.float32,
        )
        info = FixtureStepInfo(
            progress_m=float(self.x_m),
            cross_track_m=float(self.y_m),
            heading_rad=float(self.heading_rad),
            actual_v_m_s=float(v_body_end),
            actual_yaw_rad_s=float(self.yaw_rate),
            vertical_accel_m_s2=float(peak_az_step),
            pitch_rad=float(self.pitch_rad),
            pitch_rate_rad_s=float(self.pitch_rate),
            roll_rad=float(self.roll_rad),
            roll_rate_rad_s=float(self.roll_rate),
            road_pitch_rad=float(road_pitch),
            motor_load_proxy=float(self.motor_load),
            stalled=bool(stalled_step),
            succeeded=bool(succeeded),
            failed=bool(failed),
            failure_reason=failure_reason,
            terminated=bool(terminated),
            truncated=bool(truncated),
            pred_state=pred_state,
        )
        return next_snap, info


def _collect_raw_episode(
    scenario: TerrainScenario,
    envelope: OperatingEnvelope,
    episode_id: str,
    schedule_kind: str,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    fixture = ClosedLoopTerrainFixture(scenario, envelope=envelope, seed=seed)
    buf = CausalHistoryBuffer(envelope, medium_len=5)

    n_warm = buf.required_frames
    dt = envelope.control_dt_s
    for i in range(n_warm - 1):
        snap_w = fixture._build_snapshot(nominal_cmd=(0.0, 0.0), stamp_s=-dt * (n_warm - 1 - i))
        buf.push(snap_w)

    snap = fixture._build_snapshot(nominal_cmd=fixture.nominal_mission_cmd(0.0), stamp_s=0.0)
    prev_snap: SensorSnapshot | None = None

    feat_seq: list[np.ndarray] = []
    states_list: list[np.ndarray] = []
    cmds_list: list[np.ndarray] = []
    stalled_list: list[float] = []

    cur_alpha = float(rng.uniform(0.30, 1.0))
    hold_steps = 0

    for _ in range(int(round(scenario.deadline_s / dt))):
        batch = buf.push(snap)
        feat = extract_physics_features(snap, prev_snap, envelope)
        prev_snap = snap
        feat_norm = feat.as_array(normalized=True)

        cur_pred = np.array(
            [
                feat.raw[0],
                snap.gyro_xyz[2],
                fixture.y_m,
                snap.gyro_xyz[1],
                snap.gyro_xyz[0],
                abs(feat.raw[4]),
                feat.raw[11],
            ],
            dtype=np.float32,
        )
        if not states_list:
            states_list.append(cur_pred)

        if schedule_kind == "full":
            alpha = 1.0
        elif schedule_kind == "moderate":
            alpha = 0.65
        elif schedule_kind == "slow":
            alpha = 0.42
        else:
            if hold_steps <= 0:
                cur_alpha = float(rng.choice([0.28, 0.45, 0.65, 0.85, 1.0]))
                hold_steps = int(rng.integers(6, 15))
            hold_steps -= 1
            alpha = cur_alpha

        nom_v, nom_yaw = snap.nominal_v_m_s, snap.nominal_yaw_rad_s
        cmd = (nom_v * alpha, nom_yaw)
        next_snap, info = fixture.step(cmd, requested_alpha=alpha)

        if batch.ready:
            feat_seq.append(feat_norm)
            cmds_list.append(np.array([cmd[0], cmd[1]], dtype=np.float32))
            states_list.append(info.pred_state)
            stalled_list.append(1.0 if info.stalled else 0.0)

        snap = next_snap
        if info.terminated or info.truncated:
            break

    return (
        np.stack(feat_seq, axis=0).astype(np.float32),
        np.stack(states_list, axis=0).astype(np.float32),
        np.stack(cmds_list, axis=0).astype(np.float32),
        np.asarray(stalled_list, dtype=np.float32),
    )


def _train_temporal_encoder(
    encoder: GRUTemporalEncoder,
    dynamics: NominalClosedLoopDynamics,
    train_raw: Sequence[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
    *,
    epochs: int = 16,
    lr: float = 3e-3,
    seed: int = 0,
) -> None:
    torch.manual_seed(int(seed))
    aux_head = nn.Sequential(
        nn.Linear(encoder.latent_dim + PRED_STATE_DIM + 2, 64),
        nn.SiLU(),
        nn.Linear(64, PRED_STATE_DIM),
    )
    opt = torch.optim.Adam(list(encoder.parameters()) + list(aux_head.parameters()), lr=lr)

    max_len = max(row[1].shape[0] for row in train_raw)
    n_ep = len(train_raw)
    feats_pad = np.zeros((n_ep, max_len, FEATURE_DIM), dtype=np.float32)
    states_pad = np.zeros((n_ep, max_len, PRED_STATE_DIM), dtype=np.float32)
    next_pad = np.zeros((n_ep, max_len, PRED_STATE_DIM), dtype=np.float32)
    cmds_pad = np.zeros((n_ep, max_len, 2), dtype=np.float32)
    mask_pad = np.zeros((n_ep, max_len, 1), dtype=np.float32)
    for i, (_, f_np, s_np, c_np, _) in enumerate(train_raw):
        t_len = f_np.shape[0]
        feats_pad[i, :t_len] = f_np
        states_pad[i, :t_len] = s_np[:-1]
        next_pad[i, :t_len] = s_np[1:]
        cmds_pad[i, :t_len] = c_np
        mask_pad[i, :t_len, 0] = 1.0

    feats_t = torch.as_tensor(feats_pad, dtype=torch.float32)
    states_t = torch.as_tensor(states_pad, dtype=torch.float32)
    next_t = torch.as_tensor(next_pad, dtype=torch.float32)
    cmds_t = torch.as_tensor(cmds_pad, dtype=torch.float32)
    mask_t = torch.as_tensor(mask_pad, dtype=torch.float32)
    denom = mask_t.sum().clamp(min=1.0) * PRED_STATE_DIM

    encoder.train()
    aux_head.train()
    for _ in range(epochs):
        projected = encoder.input_proj(feats_t)
        gru_out, _ = encoder.gru(projected)
        z_seq = encoder.out_proj(gru_out)

        nom_next = dynamics(states_t, cmds_t)
        delta = aux_head(torch.cat((z_seq, states_t, cmds_t), dim=-1))
        loss = ((nom_next + delta - next_t).pow(2) * mask_t).sum() / denom

        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(encoder.parameters(), max_norm=5.0)
        opt.step()

    encoder.eval()
    for p in encoder.parameters():
        p.requires_grad_(False)


def _encode_trajectories(
    encoder: GRUTemporalEncoder,
    raw_episodes: Sequence[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
) -> list[WorldModelTrajectory]:
    encoder.eval()
    trajs: list[WorldModelTrajectory] = []
    with torch.no_grad():
        for ep_id, feats_np, states_np, cmds_np, stalled_np in raw_episodes:
            feats_t = torch.as_tensor(feats_np, dtype=torch.float32).unsqueeze(0)
            gru_out, _ = encoder.gru(encoder.input_proj(feats_t))
            z_seq = encoder.out_proj(gru_out).squeeze(0).detach().cpu().numpy().astype(np.float32)
            trajs.append(
                WorldModelTrajectory(
                    episode_id=ep_id,
                    latent_z=z_seq,
                    states=states_np,
                    cmds=cmds_np,
                    stalled=stalled_np,
                )
            )
    return trajs


def _evaluate_world_model_heldout(
    world_model: NinoWorldEnsemble,
    encoder: GRUTemporalEncoder,
    heldout_scenarios: Sequence[TerrainScenario],
    envelope: OperatingEnvelope,
    *,
    num_pairs: int,
    horizon: int = 5,
    seed: int = 101,
) -> dict[str, float]:
    rng = np.random.default_rng(int(seed))
    raw_ho: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    for idx, sc in enumerate(heldout_scenarios):
        raw = _collect_raw_episode(sc, envelope, f"ho_wm_{idx}", "mixed", seed + 100 + idx)
        raw_ho.append((f"ho_wm_{idx}", *raw))
    ho_trajs = _encode_trajectories(encoder, raw_ho)

    ho_eval = evaluate_multistep_rollout(
        world_model,
        ho_trajs,
        horizon=horizon,
        num_mc_samples=16,
        stride=max(1, horizon // 2),
        seed=seed,
    )

    pairs: list[CounterfactualPair] = []
    alpha_combos = [(1.0, 0.40), (0.38, 1.0), (0.95, 0.50), (0.45, 0.90), (0.85, 0.32), (0.30, 0.80)]
    disturbed_ho = [sc for sc in heldout_scenarios if sc.category != "flat"] or list(heldout_scenarios)

    for p_idx in range(num_pairs):
        sc = disturbed_ho[p_idx % len(disturbed_ho)]
        fixture = ClosedLoopTerrainFixture(sc, envelope=envelope, seed=seed + 500 + p_idx)
        buf = CausalHistoryBuffer(envelope, medium_len=5)
        dt = envelope.control_dt_s
        for i in range(buf.required_frames - 1):
            buf.push(fixture._build_snapshot(nominal_cmd=(0.0, 0.0), stamp_s=-dt * (buf.required_frames - 1 - i)))

        snap = fixture._build_snapshot(nominal_cmd=fixture.nominal_mission_cmd(0.0), stamp_s=0.0)
        prev_snap: SensorSnapshot | None = None
        h_enc = encoder.reset_state(1)
        latent_z = np.zeros(encoder.latent_dim, dtype=np.float32)
        target_x = float(rng.uniform(1.0, 1.75))

        for _ in range(90):
            buf.push(snap)
            feat = extract_physics_features(snap, prev_snap, envelope)
            prev_snap = snap
            with torch.no_grad():
                feat_in = torch.as_tensor(np.array(feat.as_array(normalized=True), copy=True)).unsqueeze(0)
                z_t, h_enc = encoder(feat_in, h_enc)
            latent_z = z_t.squeeze(0).detach().cpu().numpy().astype(np.float32)
            if fixture.x_m >= target_x or fixture.done:
                break
            cmd_pre = (snap.nominal_v_m_s * 0.85, snap.nominal_yaw_rad_s)
            snap, info_pre = fixture.step(cmd_pre, requested_alpha=0.85)
            if info_pre.terminated or info_pre.truncated:
                break

        if fixture.done:
            continue

        saved = fixture.save_state()
        init_feat = extract_physics_features(snap, prev_snap, envelope)
        init_state = np.array(
            [
                init_feat.raw[0],
                snap.gyro_xyz[2],
                fixture.y_m,
                snap.gyro_xyz[1],
                snap.gyro_xyz[0],
                abs(init_feat.raw[4]),
                init_feat.raw[11],
            ],
            dtype=np.float32,
        )
        alpha_a, alpha_b = alpha_combos[p_idx % len(alpha_combos)]

        def branch(alpha_val: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
            fixture.restore_state(saved)
            cur_snap = snap
            cmds_b: list[np.ndarray] = []
            states_b: list[np.ndarray] = []
            stalls_b: list[float] = []
            for _ in range(horizon):
                c = (cur_snap.nominal_v_m_s * alpha_val, cur_snap.nominal_yaw_rad_s)
                cur_snap, inf = fixture.step(c, requested_alpha=alpha_val)
                cmds_b.append(np.array([c[0], c[1]], dtype=np.float32))
                states_b.append(inf.pred_state)
                stalls_b.append(1.0 if inf.stalled else 0.0)
            return (
                np.stack(cmds_b, axis=0),
                np.stack(states_b, axis=0),
                np.asarray(stalls_b, dtype=np.float32),
            )

        cmd_a, gt_a, st_a = branch(alpha_a)
        cmd_b, gt_b, st_b = branch(alpha_b)
        pairs.append(
            CounterfactualPair(
                latent_z=latent_z,
                init_state=init_state,
                cmd_seq_a=cmd_a,
                cmd_seq_b=cmd_b,
                gt_states_a=gt_a,
                gt_states_b=gt_b,
                gt_stalled_a=st_a,
                gt_stalled_b=st_b,
            )
        )

    cf = evaluate_counterfactual_accuracy(world_model, pairs, num_mc_samples=32, seed=seed)
    return {
        "heldout_1step_rmse": ho_eval["1step_rmse"],
        "heldout_multistep_rmse": ho_eval["multistep_rmse"],
        "heldout_1step_coverage_90": ho_eval["1step_coverage_90"],
        "heldout_coverage_90": ho_eval["multistep_coverage_90"],
        "counterfactual_spearman": float(cf["spearman_correlation"]),
        "counterfactual_ranking_accuracy": float(cf["pairwise_ranking_accuracy"]),
        "counterfactual_num_pairs": float(cf["num_pairs"]),
    }


def _train_sac_policy(
    *,
    mode: ControllerMode,
    train_scenarios: Sequence[TerrainScenario],
    envelope: OperatingEnvelope,
    encoder: GRUTemporalEncoder,
    world_model: NinoWorldEnsemble | None,
    governor_config: GovernorConfig,
    num_episodes: int,
    updates_per_episode: int,
    seed: int,
) -> tuple[RecurrentSAC, dict[str, float]]:
    obs_dim = NinoAIRuntime.policy_obs_dim(encoder.latent_dim)
    cid = contract_identity(envelope, extra={"latent_dim": encoder.latent_dim, "obs_dim": obs_dim})
    sac_cfg = RecurrentSACConfig(
        obs_dim=obs_dim,
        action_dim=1,
        hidden_dim=48,
        mlp_dim=48,
        seq_len=12,
        burn_in=4,
        batch_size=16,
        actor_lr=5e-4,
        critic_lr=5e-4,
        alpha_lr=3e-4,
        max_episodes=max(200, num_episodes * 2),
    )
    sac = RecurrentSAC(sac_cfg, contract_sha256=cid["sha256"], envelope=envelope, seed=seed)
    reward_fn = NinoAIReward(RewardConfig(route_length_m=4.0))

    runtime = NinoAIRuntime(
        envelope=envelope,
        mode=mode,
        history_buffer=CausalHistoryBuffer(envelope, medium_len=5),
        temporal_encoder=encoder,
        world_model=world_model,
        sac_policy=sac,
        governor_config=governor_config,
    )

    last_diag: dict[str, float] = {
        "critic_loss": 0.0,
        "actor_loss": 0.0,
        "alpha_loss": 0.0,
        "alpha": sac.alpha,
        "q_mean": 0.0,
        "log_prob_mean": 0.0,
    }
    ep_rewards: list[float] = []

    for ep in range(num_episodes):
        sc = train_scenarios[ep % len(train_scenarios)]
        fixture = ClosedLoopTerrainFixture(sc, envelope=envelope, seed=seed + 1000 + ep)
        snap = fixture.warmup_runtime(runtime)
        rew_state = reward_fn.reset()
        ep_transitions = []
        ep_return = 0.0
        road_pitch = 0.0
        last_next_snap: SensorSnapshot | None = None

        max_steps = int(round(sc.deadline_s / envelope.control_dt_s))
        for step_idx in range(max_steps):
            trace = runtime.step(
                snap,
                road_pitch_rad=road_pitch,
                deterministic=False,
                seed=seed + ep * 31 + step_idx,
            )
            cmd_exec = trace.final_cmd
            req_alpha_step = trace.requested_alpha

            next_snap, info = fixture.step(cmd_exec, requested_alpha=req_alpha_step)
            last_next_snap = next_snap
            road_pitch = info.road_pitch_rad
            rew_res = reward_fn.compute(
                rew_state,
                RewardStepInput(
                    dt_s=envelope.control_dt_s,
                    progress_m=info.progress_m,
                    actual_v_m_s=info.actual_v_m_s,
                    nominal_mission_v_m_s=snap.nominal_v_m_s,
                    accepted_v_m_s=cmd_exec[0],
                    requested_alpha=max(0.0, min(1.0, req_alpha_step)),
                    cross_track_m=info.cross_track_m,
                    heading_error_rad=info.heading_rad,
                    vertical_accel_m_s2=info.vertical_accel_m_s2,
                    pitch_rad=info.pitch_rad,
                    pitch_rate_rad_s=info.pitch_rate_rad_s,
                    roll_rad=info.roll_rad,
                    roll_rate_rad_s=info.roll_rate_rad_s,
                    road_pitch_rad=info.road_pitch_rad,
                    motor_load_proxy=info.motor_load_proxy,
                    stalled=info.stalled,
                    succeeded=info.succeeded,
                    failed=info.failed,
                ),
            )
            rew_state = rew_res.next_state
            ep_return += rew_res.total

            next_obs = trace.policy_obs
            if next_obs is not None:
                if ep_transitions:
                    prev_tr = ep_transitions[-1]
                    ep_transitions[-1] = runtime.build_replay_transition(
                        episode_id=prev_tr["episode_id"],
                        step_index=prev_tr["step_index"],
                        trace=prev_tr["trace"],
                        next_obs=next_obs,
                        next_pred_state=prev_tr["next_pred_state"],
                        reward=prev_tr["reward"],
                        terminated=prev_tr["terminated"],
                        truncated=prev_tr["truncated"],
                        stalled=prev_tr["stalled"],
                    )
                ep_transitions.append(
                    {
                        "episode_id": f"{mode.value}_tr_{ep:04d}",
                        "step_index": step_idx,
                        "trace": trace,
                        "next_pred_state": info.pred_state,
                        "reward": rew_res.total,
                        "terminated": info.terminated,
                        "truncated": info.truncated,
                        "stalled": info.stalled,
                    }
                )

            snap = next_snap
            if info.terminated or info.truncated:
                break

        if ep_transitions:
            last_item = ep_transitions[-1]
            if isinstance(last_item, dict):
                if last_next_snap is not None and last_next_snap.is_finite():
                    final_next_obs = runtime.encode_post_step_obs(last_next_snap)
                else:
                    final_next_obs = last_item["trace"].policy_obs
                ep_transitions[-1] = runtime.build_replay_transition(
                    episode_id=last_item["episode_id"],
                    step_index=last_item["step_index"],
                    trace=last_item["trace"],
                    next_obs=final_next_obs,
                    next_pred_state=last_item["next_pred_state"],
                    reward=last_item["reward"],
                    terminated=last_item["terminated"],
                    truncated=last_item["truncated"],
                    stalled=last_item["stalled"],
                )
            sac.replay_buffer.add_episode(ep_transitions)

        ep_rewards.append(ep_return)
        if sac.replay_buffer.num_episodes >= 2:
            for _ in range(updates_per_episode):
                last_diag = sac.update()

    last_diag["mean_train_return"] = float(np.mean(ep_rewards)) if ep_rewards else 0.0
    last_diag["train_episodes"] = float(num_episodes)
    last_diag["update_steps"] = float(sac.update_steps)
    return sac, last_diag


def _evaluate_arm_on_heldout(
    *,
    runtime: NinoAIRuntime,
    heldout_scenarios: Sequence[TerrainScenario],
    envelope: OperatingEnvelope,
    seed: int,
) -> dict[str, Any]:
    reward_fn = NinoAIReward(RewardConfig(route_length_m=4.0))

    per_scenario: list[dict[str, Any]] = []
    for idx, sc in enumerate(heldout_scenarios):
        fixture = ClosedLoopTerrainFixture(sc, envelope=envelope, seed=seed + 2000 + idx)
        snap = fixture.warmup_runtime(runtime)
        rew_state = reward_fn.reset()
        road_pitch = 0.0

        az_vals: list[float] = []
        pr_vals: list[float] = []
        rr_vals: list[float] = []
        vel_err_vals: list[float] = []
        ct_vals: list[float] = []
        stall_steps = 0
        safety_interventions = 0
        gov_interventions = 0
        fallbacks = 0
        ep_reward = 0.0
        succeeded = False
        failed = False
        failure_reason: str | None = None

        max_steps = int(round(sc.deadline_s / envelope.control_dt_s))
        for step_idx in range(max_steps):
            trace = runtime.step(
                snap,
                road_pitch_rad=road_pitch,
                deterministic=True,
                seed=seed + idx * 97 + step_idx,
            )
            if not trace.safety_verdict.safe:
                safety_interventions += 1
            if trace.governor_intervened:
                gov_interventions += 1
            if trace.fallback_used:
                fallbacks += 1

            next_snap, info = fixture.step(trace.final_cmd, requested_alpha=trace.requested_alpha)
            road_pitch = info.road_pitch_rad

            az_vals.append(info.vertical_accel_m_s2)
            pr_vals.append(info.pitch_rate_rad_s)
            rr_vals.append(info.roll_rate_rad_s)
            vel_err_vals.append(info.actual_v_m_s - snap.nominal_v_m_s)
            ct_vals.append(info.cross_track_m)
            if info.stalled:
                stall_steps += 1

            rew_res = reward_fn.compute(
                rew_state,
                RewardStepInput(
                    dt_s=envelope.control_dt_s,
                    progress_m=info.progress_m,
                    actual_v_m_s=info.actual_v_m_s,
                    nominal_mission_v_m_s=snap.nominal_v_m_s,
                    accepted_v_m_s=trace.final_cmd[0],
                    requested_alpha=max(0.0, min(1.0, trace.requested_alpha)),
                    cross_track_m=info.cross_track_m,
                    heading_error_rad=info.heading_rad,
                    vertical_accel_m_s2=info.vertical_accel_m_s2,
                    pitch_rad=info.pitch_rad,
                    pitch_rate_rad_s=info.pitch_rate_rad_s,
                    roll_rad=info.roll_rad,
                    roll_rate_rad_s=info.roll_rate_rad_s,
                    road_pitch_rad=info.road_pitch_rad,
                    motor_load_proxy=info.motor_load_proxy,
                    stalled=info.stalled,
                    succeeded=info.succeeded,
                    failed=info.failed,
                ),
            )
            rew_state = rew_res.next_state
            ep_reward += rew_res.total

            snap = next_snap
            if info.terminated or info.truncated:
                succeeded = info.succeeded
                failed = info.failed
                failure_reason = info.failure_reason
                break

        steps_taken = max(1, len(az_vals))
        az_arr = np.asarray(az_vals, dtype=np.float64)
        pr_arr = np.asarray(pr_vals, dtype=np.float64)
        rr_arr = np.asarray(rr_vals, dtype=np.float64)
        ve_arr = np.asarray(vel_err_vals, dtype=np.float64)
        ct_arr = np.asarray(ct_vals, dtype=np.float64)

        per_scenario.append(
            {
                "scenario_id": sc.scenario_id,
                "category": sc.category,
                "succeeded": bool(succeeded),
                "failed": bool(failed),
                "failure_reason": failure_reason,
                "completion_time_s": float(fixture.time_s),
                "progress_m": float(fixture.x_m),
                "peak_abs_az_m_s2": float(np.max(np.abs(az_arr))),
                "rms_az_m_s2": float(np.sqrt(np.mean(az_arr * az_arr))),
                "pitch_rate_rms_rad_s": float(np.sqrt(np.mean(pr_arr * pr_arr))),
                "roll_rate_rms_rad_s": float(np.sqrt(np.mean(rr_arr * rr_arr))),
                "velocity_rmse_m_s": float(np.sqrt(np.mean(ve_arr * ve_arr))),
                "cross_track_rmse_m": float(np.sqrt(np.mean(ct_arr * ct_arr))),
                "peak_abs_cross_track_m": float(np.max(np.abs(ct_arr))),
                "stall_duration_s": float(stall_steps * envelope.control_dt_s),
                "safety_interventions": int(safety_interventions),
                "governor_intervention_rate": float(gov_interventions / steps_taken),
                "fallback_rate": float(fallbacks / steps_taken),
                "episode_reward": float(ep_reward),
            }
        )

    def mean_key(key: str) -> float:
        return float(np.mean([row[key] for row in per_scenario]))

    return {
        "mode": runtime.mode.value,
        "stability": {
            "peak_abs_az_m_s2": float(np.max([r["peak_abs_az_m_s2"] for r in per_scenario])),
            "mean_peak_abs_az_m_s2": mean_key("peak_abs_az_m_s2"),
            "rms_az_m_s2": mean_key("rms_az_m_s2"),
            "pitch_rate_rms_rad_s": mean_key("pitch_rate_rms_rad_s"),
            "roll_rate_rms_rad_s": mean_key("roll_rate_rms_rad_s"),
        },
        "tracking": {
            "velocity_rmse_m_s": mean_key("velocity_rmse_m_s"),
            "cross_track_rmse_m": mean_key("cross_track_rmse_m"),
            "peak_abs_cross_track_m": float(np.max([r["peak_abs_cross_track_m"] for r in per_scenario])),
        },
        "productivity": {
            "success_rate": float(np.mean([1.0 if r["succeeded"] else 0.0 for r in per_scenario])),
            "mean_completion_time_s": mean_key("completion_time_s"),
            "mean_progress_m": mean_key("progress_m"),
            "mean_stall_duration_s": mean_key("stall_duration_s"),
            "mean_episode_reward": mean_key("episode_reward"),
        },
        "safety": {
            "total_safety_interventions": int(sum(r["safety_interventions"] for r in per_scenario)),
            "mean_safety_interventions": mean_key("safety_interventions"),
            "governor_intervention_rate": mean_key("governor_intervention_rate"),
            "fallback_rate": mean_key("fallback_rate"),
        },
        "per_scenario": per_scenario,
    }


def _generate_latency_snapshots(
    scenario: TerrainScenario,
    envelope: OperatingEnvelope,
    *,
    num_active_steps: int = 200,
    seed: int = 999,
) -> list[SensorSnapshot]:
    fixture = ClosedLoopTerrainFixture(scenario, envelope=envelope, seed=seed)
    dt = envelope.control_dt_s
    snaps: list[SensorSnapshot] = []
    warmup_n = 5
    for i in range(warmup_n):
        snaps.append(fixture._build_snapshot(nominal_cmd=(0.0, 0.0), stamp_s=-dt * (warmup_n - i)))

    cur_snap = fixture._build_snapshot(nominal_cmd=fixture.nominal_mission_cmd(0.0), stamp_s=0.0)
    snaps.append(cur_snap)
    for step_idx in range(1, num_active_steps):
        nom_v, nom_yaw = cur_snap.nominal_v_m_s, cur_snap.nominal_yaw_rad_s
        if fixture.done:
            # Keep timestamps monotonic and nominal healthy across the 200-step timing loop.
            fixture.x_m = 0.5
            fixture.y_m = 0.0
            fixture.heading_rad = 0.0
            fixture.roll_rad = 0.0
            fixture.pitch_rad = 0.0
            fixture.stall_elapsed_s = 0.0
            fixture.done = False
            nom_v, nom_yaw = (scenario.cruise_m_s, 0.0)
        cur_snap, _ = fixture.step((nom_v * 0.80, nom_yaw), requested_alpha=0.80)
        snaps.append(
            SensorSnapshot(
                stamp_s=float(step_idx) * dt,
                receipt_s=float(step_idx) * dt + 0.004,
                accel_xyz=cur_snap.accel_xyz,
                gyro_xyz=cur_snap.gyro_xyz,
                roll_rad=cur_snap.roll_rad,
                pitch_rad=cur_snap.pitch_rad,
                wheel_l_rad_s=cur_snap.wheel_l_rad_s,
                wheel_r_rad_s=cur_snap.wheel_r_rad_s,
                nominal_v_m_s=max(0.15, cur_snap.nominal_v_m_s),
                nominal_yaw_rad_s=cur_snap.nominal_yaw_rad_s,
                prev_requested_alpha=0.80,
                prev_accepted_v_m_s=max(0.12, cur_snap.prev_accepted_v_m_s),
                prev_accepted_yaw_rad_s=cur_snap.prev_accepted_yaw_rad_s,
                imu_age_s=0.008,
                wheel_age_s=0.008,
                command_age_s=0.012,
                motor_load_proxy=cur_snap.motor_load_proxy,
                permission=True,
                emergency_stop=False,
                fault=False,
                sensors_fresh=True,
                includes_gravity=True,
            )
        )
    return snaps


def run_staged_ablation(
    output_dir: Path | None = None,
    *,
    seed: int = 7,
    quick: bool = True,
) -> dict[str, Any]:
    prev_threads = torch.get_num_threads()
    # Small CPU MLPs contend heavily on many-core OpenMP pools; single-thread avoids thread-sync overhead.
    torch.set_num_threads(1)
    try:
        return _run_staged_ablation_impl(output_dir=output_dir, seed=seed, quick=quick)
    finally:
        torch.set_num_threads(prev_threads)


def _run_staged_ablation_impl(
    output_dir: Path | None = None,
    *,
    seed: int = 7,
    quick: bool = True,
) -> dict[str, Any]:
    torch.manual_seed(int(seed))
    np.random.seed(int(seed))

    envelope = OperatingEnvelope()
    bank = build_terrain_bank(seed=42)
    train_scenarios = bank["train"]
    val_scenarios = bank["val"]
    heldout_scenarios = bank["heldout"]

    if quick:
        wm_schedules = ("full", "mixed")
        encoder_epochs = 10
        wm_epochs = 14
        wm_batch_size = 192
        ensemble_size = 3
        wm_hidden = 48
        cf_pairs = 12
        sac_episodes_b4 = 4
        sac_episodes_b8 = 4
        sac_updates_per_ep = 6
        train_mc_samples = 32
        eval_mc_samples = 32
        latency_steps = 200
    else:
        wm_schedules = ("full", "moderate", "mixed")
        encoder_epochs = 24
        wm_epochs = 32
        wm_batch_size = 256
        ensemble_size = 5
        wm_hidden = 48
        cf_pairs = 24
        sac_episodes_b4 = 16
        sac_episodes_b8 = 16
        sac_updates_per_ep = 16
        train_mc_samples = 32
        eval_mc_samples = 64
        latency_steps = 200

    raw_wm_train: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    ep_counter = 0
    for sc in train_scenarios:
        for sched in wm_schedules:
            ep_id = f"stage3_tr_{ep_counter:04d}_{sc.scenario_id}_{sched}"
            raw = _collect_raw_episode(sc, envelope, ep_id, sched, seed + 50 + ep_counter)
            raw_wm_train.append((ep_id, *raw))
            ep_counter += 1

    raw_wm_val: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    val_counter = 0
    for sc in val_scenarios:
        for sched in wm_schedules:
            ep_id = f"stage3_val_{val_counter:04d}_{sc.scenario_id}_{sched}"
            raw = _collect_raw_episode(sc, envelope, ep_id, sched, seed + 500 + val_counter)
            raw_wm_val.append((ep_id, *raw))
            val_counter += 1

    tr_ids = {row[0] for row in raw_wm_train}
    va_ids = {row[0] for row in raw_wm_val}
    tr_sc_ids = {s.scenario_id for s in train_scenarios}
    va_sc_ids = {s.scenario_id for s in val_scenarios}
    ho_sc_ids = {s.scenario_id for s in heldout_scenarios}
    assert tr_ids.isdisjoint(va_ids), "World model train/val episode split leaked"
    assert tr_sc_ids.isdisjoint(va_sc_ids), "World model train/val scenario split leaked"
    assert tr_sc_ids.isdisjoint(ho_sc_ids), "Train/heldout scenario split leaked"
    assert va_sc_ids.isdisjoint(ho_sc_ids), "Val/heldout scenario split leaked"

    dynamics = NominalClosedLoopDynamics(tau_v=0.16, tau_w=0.15, dt_s=envelope.control_dt_s)
    encoder = GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=32, latent_dim=16)
    _train_temporal_encoder(encoder, dynamics, raw_wm_train, epochs=encoder_epochs, lr=3e-3, seed=seed)

    wm_train_trajs = _encode_trajectories(encoder, raw_wm_train)
    wm_val_trajs = _encode_trajectories(encoder, raw_wm_val)

    world_model = NinoWorldEnsemble(
        latent_dim=encoder.latent_dim,
        ensemble_size=ensemble_size,
        hidden_dim=wm_hidden,
        dynamics=dynamics,
    )

    with torch.no_grad():
        z_v0 = torch.as_tensor(np.concatenate([t.latent_z for t in wm_val_trajs], axis=0), dtype=torch.float32)
        s_v0 = torch.as_tensor(np.concatenate([t.states[:-1] for t in wm_val_trajs], axis=0), dtype=torch.float32)
        c_v0 = torch.as_tensor(np.concatenate([t.cmds for t in wm_val_trajs], axis=0), dtype=torch.float32)
        sn_v0 = torch.as_tensor(np.concatenate([t.states[1:] for t in wm_val_trajs], axis=0), dtype=torch.float32)
        st_v0 = torch.as_tensor(np.concatenate([t.stalled for t in wm_val_trajs], axis=0), dtype=torch.float32)
        m0, lv0, sl0 = world_model.predict_step_raw(z_v0, s_v0, c_v0)
        init_nll = torch.stack(
            [0.5 * (lv0[m] + (sn_v0 - m0[m]).pow(2) * torch.exp(-lv0[m])).mean() for m in range(ensemble_size)]
        ).mean()
        init_st = torch.stack(
            [F.binary_cross_entropy_with_logits(sl0[m].squeeze(-1), st_v0) for m in range(ensemble_size)]
        ).mean()
        initial_val_loss = float((init_nll + 0.5 * init_st).item())

    wm_fit_metrics = train_world_model(
        world_model,
        wm_train_trajs,
        wm_val_trajs,
        epochs=wm_epochs,
        batch_size=wm_batch_size,
        lr=3e-3,
        multistep_horizon=4,
        multistep_weight=0.5,
        seed=seed,
    )
    world_model.eval()
    for p in world_model.parameters():
        p.requires_grad_(False)

    wm_heldout_metrics = _evaluate_world_model_heldout(
        world_model,
        encoder,
        heldout_scenarios,
        envelope,
        num_pairs=cf_pairs,
        horizon=5,
        seed=seed + 77,
    )

    gov_weights = RiskWeights(
        impact=1.6,
        pitch_rate=0.6,
        roll_rate=0.6,
        tracking_error=0.8,
        stall_prob=3.5,
        motor_load=0.4,
        impact_scale_m_s2=1.5,
        pitch_rate_scale_rad_s=0.6,
        roll_rate_scale_rad_s=1.0,
        cross_track_scale_m=0.10,
    )
    train_gov_cfg = GovernorConfig(
        horizon=5,
        num_mc_samples=train_mc_samples,
        lambda_risk=1.2,
        lambda_uncertainty=0.5,
        lambda_action=0.5,
        progress_weight=2.2,
        max_cvar_cost=6.0,
        weights=gov_weights,
    )
    eval_gov_cfg = GovernorConfig(
        horizon=5,
        num_mc_samples=eval_mc_samples,
        lambda_risk=1.2,
        lambda_uncertainty=0.5,
        lambda_action=0.5,
        progress_weight=2.2,
        max_cvar_cost=6.0,
        weights=gov_weights,
    )

    sac_b4, sac_b4_diag = _train_sac_policy(
        mode=ControllerMode.RECURRENT_SAC,
        train_scenarios=train_scenarios,
        envelope=envelope,
        encoder=encoder,
        world_model=None,
        governor_config=train_gov_cfg,
        num_episodes=sac_episodes_b4,
        updates_per_episode=sac_updates_per_ep,
        seed=seed + 200,
    )
    sac_b8, sac_b8_diag = _train_sac_policy(
        mode=ControllerMode.RMBRL_RG,
        train_scenarios=train_scenarios,
        envelope=envelope,
        encoder=encoder,
        world_model=world_model,
        governor_config=train_gov_cfg,
        num_episodes=sac_episodes_b8,
        updates_per_episode=sac_updates_per_ep,
        seed=seed + 300,
    )

    def make_runtime(mode: ControllerMode) -> NinoAIRuntime:
        hb = CausalHistoryBuffer(envelope, medium_len=5)
        ss = envelope.to_slowdown_settings(history_frames=hb.required_frames)
        preview = ProjectionPreviewAdapter(envelope, settings=ss)
        gov = (
            PredictiveReferenceGovernor(
                world_model,
                envelope=envelope,
                config=eval_gov_cfg,
                preview_adapter=preview,
            )
            if mode in (ControllerMode.PREDICTIVE_GOVERNOR, ControllerMode.RMBRL_RG)
            else None
        )
        policy = (
            sac_b4
            if mode == ControllerMode.RECURRENT_SAC
            else (sac_b8 if mode == ControllerMode.RMBRL_RG else None)
        )
        return NinoAIRuntime(
            envelope=envelope,
            mode=mode,
            history_buffer=hb,
            temporal_encoder=encoder,
            world_model=world_model if gov is not None else None,
            governor=gov,
            reactive_governor=ReactiveGovernor(GovernorSettings(wheel_radius_m=envelope.wheel_radius_l_m)),
            sac_policy=policy,
            safety=SafetySupervisor(envelope),
            slowdown_settings=ss,
        )

    arms_results: dict[str, Any] = {}
    b8_eval_runtime: NinoAIRuntime | None = None
    for mode in (
        ControllerMode.CLASSICAL,
        ControllerMode.REACTIVE_GOVERNOR,
        ControllerMode.RECURRENT_SAC,
        ControllerMode.PREDICTIVE_GOVERNOR,
        ControllerMode.RMBRL_RG,
    ):
        rt = make_runtime(mode)
        arms_results[mode.value] = _evaluate_arm_on_heldout(
            runtime=rt,
            heldout_scenarios=heldout_scenarios,
            envelope=envelope,
            seed=seed + 400,
        )
        if mode == ControllerMode.RMBRL_RG:
            b8_eval_runtime = rt

    assert b8_eval_runtime is not None
    latency_snaps = _generate_latency_snapshots(
        heldout_scenarios[-1],
        envelope,
        num_active_steps=latency_steps,
        seed=seed + 900,
    )
    latency_metrics = profile_runtime_latency(b8_eval_runtime, latency_snaps, single_thread=True)

    receipt: dict[str, Any] = {
        "fixture_kind": ClosedLoopTerrainFixture.fixture_kind,
        "calibrated_to_gazebo": False,
        "calibrated_to_hardware": False,
        "seed": int(seed),
        "quick": bool(quick),
        "contract_sha256": contract_identity(envelope)["sha256"],
        "envelope": asdict(envelope),
        "scenario_splits": {
            "train_ids": [s.scenario_id for s in train_scenarios],
            "val_ids": [s.scenario_id for s in val_scenarios],
            "heldout_ids": [s.scenario_id for s in heldout_scenarios],
            "train_val_disjoint": set(s.scenario_id for s in train_scenarios).isdisjoint(
                set(s.scenario_id for s in val_scenarios)
            ),
            "train_heldout_disjoint": set(s.scenario_id for s in train_scenarios).isdisjoint(
                set(s.scenario_id for s in heldout_scenarios)
            ),
            "val_heldout_disjoint": set(s.scenario_id for s in val_scenarios).isdisjoint(
                set(s.scenario_id for s in heldout_scenarios)
            ),
        },
        "stage3_collection": {
            "num_episodes": len(raw_wm_train) + len(raw_wm_val),
            "num_wm_train_episodes": len(raw_wm_train),
            "num_wm_val_episodes": len(raw_wm_val),
            "wm_split_disjoint": tr_ids.isdisjoint(va_ids) and tr_sc_ids.isdisjoint(va_sc_ids),
            "wm_val_uses_val_scenarios": True,
        },
        "prediction": {
            "ensemble_size": ensemble_size,
            "initial_val_loss": initial_val_loss,
            **wm_fit_metrics,
            **wm_heldout_metrics,
        },
        "stage6_sac": {
            "B4": sac_b4_diag,
            "B8": sac_b8_diag,
        },
        "arms": arms_results,
        "latency": latency_metrics,
    }

    if output_dir is not None:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        receipt_path = out_dir / "ablation_receipt.json"
        receipt_path.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    return receipt


__all__ = [
    "ClosedLoopTerrainFixture",
    "FixtureStepInfo",
    "TerrainScenario",
    "TerrainSegment",
    "build_terrain_bank",
    "run_staged_ablation",
]
