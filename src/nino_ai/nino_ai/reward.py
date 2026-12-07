from __future__ import annotations

from dataclasses import dataclass, fields
from types import MappingProxyType
from typing import Mapping

from nino_control.governor_core import vertical_acceleration

from .contracts import is_finite_number


@dataclass(frozen=True)
class RewardConfig:
    route_length_m: float = 4.0
    corridor_m: float = 0.15
    progress_weight: float = 4.0
    speed_scale_m_s: float = 0.08
    speed_weight: float = 0.35
    cross_scale_m: float = 0.08
    cross_weight: float = 0.25
    heading_scale_rad: float = 0.40
    heading_weight: float = 0.20
    impact_scale_m_s2: float = 2.0
    impact_weight: float = 0.30
    rel_pitch_scale_rad: float = 0.20
    rel_pitch_weight: float = 0.15
    pitch_rate_scale_rad_s: float = 0.60
    pitch_rate_weight: float = 0.20
    roll_rate_scale_rad_s: float = 0.60
    roll_rate_weight: float = 0.20
    motor_load_scale: float = 1.0
    motor_load_weight: float = 0.10
    cmd_rate_scale_m_s2: float = 0.40
    cmd_rate_weight: float = 0.05
    intervention_weight: float = 0.15
    stall_penalty_per_s: float = 1.50
    time_penalty_per_s: float = 0.05
    success_bonus: float = 5.0
    failure_penalty: float = 10.0

    def __post_init__(self) -> None:
        positive_fields = {
            "route_length_m",
            "corridor_m",
            "speed_scale_m_s",
            "cross_scale_m",
            "heading_scale_rad",
            "impact_scale_m_s2",
            "rel_pitch_scale_rad",
            "pitch_rate_scale_rad_s",
            "roll_rate_scale_rad_s",
            "motor_load_scale",
            "cmd_rate_scale_m_s2",
        }
        for f in fields(self):
            val = getattr(self, f.name)
            if not is_finite_number(val) or val < 0.0:
                raise ValueError(f"{f.name} must be finite and non-negative")
            if f.name in positive_fields and val <= 0.0:
                raise ValueError(f"{f.name} must be strictly positive")


@dataclass(frozen=True)
class NinoRewardState:
    highest_seen_progress_m: float = 0.0
    highest_credited_progress_m: float = 0.0
    prev_accepted_v_m_s: float = 0.0
    elapsed_s: float = 0.0

    def __post_init__(self) -> None:
        for name in ("highest_seen_progress_m", "highest_credited_progress_m", "prev_accepted_v_m_s", "elapsed_s"):
            val = getattr(self, name)
            if not is_finite_number(val) or val < 0.0:
                raise ValueError(f"{name} must be finite and non-negative")
        if self.highest_credited_progress_m > self.highest_seen_progress_m + 1e-12:
            raise ValueError("highest_credited_progress_m cannot exceed highest_seen_progress_m")


@dataclass(frozen=True)
class RewardStepInput:
    dt_s: float
    progress_m: float
    actual_v_m_s: float
    nominal_mission_v_m_s: float
    accepted_v_m_s: float
    requested_alpha: float
    cross_track_m: float
    heading_error_rad: float
    vertical_accel_m_s2: float
    pitch_rad: float
    pitch_rate_rad_s: float
    roll_rad: float
    roll_rate_rad_s: float
    road_pitch_rad: float = 0.0
    road_pitch_rate_rad_s: float = 0.0
    road_roll_rad: float = 0.0
    motor_load_proxy: float = 0.0
    stalled: bool = False
    succeeded: bool = False
    failed: bool = False


@dataclass(frozen=True)
class NinoRewardResult:
    next_state: NinoRewardState
    total: float
    terms: Mapping[str, float]


def _sq_ratio(val: float, scale: float) -> float:
    r = val / scale
    return r * r


class NinoAIReward:
    def __init__(self, config: RewardConfig = RewardConfig()) -> None:
        self.config = config

    def reset(self) -> NinoRewardState:
        return NinoRewardState()

    @staticmethod
    def gravity_compensated_impact(
        accel_xyz: tuple[float, float, float],
        roll_rad: float,
        pitch_rad: float,
        *,
        includes_gravity: bool = True,
    ) -> float:
        return float(vertical_acceleration(accel_xyz, roll_rad, pitch_rad, includes_gravity=includes_gravity))

    def compute(self, state: NinoRewardState, step: RewardStepInput) -> NinoRewardResult:
        c = self.config
        numeric = (
            step.dt_s,
            step.progress_m,
            step.actual_v_m_s,
            step.nominal_mission_v_m_s,
            step.accepted_v_m_s,
            step.requested_alpha,
            step.cross_track_m,
            step.heading_error_rad,
            step.vertical_accel_m_s2,
            step.pitch_rad,
            step.pitch_rate_rad_s,
            step.roll_rad,
            step.roll_rate_rad_s,
            step.road_pitch_rad,
            step.road_pitch_rate_rad_s,
            step.road_roll_rad,
            step.motor_load_proxy,
        )
        if not all(is_finite_number(v) for v in numeric):
            raise ValueError("RewardStepInput contains non-finite values")
        if step.dt_s <= 0.0:
            raise ValueError("dt_s must be strictly positive")
        if not (0.0 <= step.requested_alpha <= 1.0):
            raise ValueError("requested_alpha must lie in [0, 1]")
        if step.succeeded and step.failed:
            raise ValueError("Step cannot simultaneously succeed and fail")

        dt = float(step.dt_s)
        clamped_progress = min(c.route_length_m, max(0.0, float(step.progress_m)))
        seen = max(state.highest_seen_progress_m, clamped_progress)
        credit = state.highest_credited_progress_m
        if abs(step.cross_track_m) <= c.corridor_m:
            credit = min(seen, credit + (seen - state.highest_seen_progress_m))

        progress_delta = credit - state.highest_credited_progress_m
        # Track the independent mission velocity reference so self-slowdown cannot hide speed error.
        speed_error = step.actual_v_m_s - step.nominal_mission_v_m_s
        # Measure pitch relative to road grade so steady climbing is not penalized as instability.
        rel_pitch = step.pitch_rad - step.road_pitch_rad
        rel_pitch_rate = step.pitch_rate_rad_s - step.road_pitch_rate_rad_s
        cmd_accel = (step.accepted_v_m_s - state.prev_accepted_v_m_s) / dt

        terminal = 0.0
        if step.succeeded:
            terminal = c.success_bonus
        elif step.failed:
            terminal = -c.failure_penalty

        terms = {
            "progress": c.progress_weight * (progress_delta / c.route_length_m),
            "speed_tracking": -c.speed_weight * _sq_ratio(speed_error, c.speed_scale_m_s) * dt,
            "cross_track": -c.cross_weight * _sq_ratio(step.cross_track_m, c.cross_scale_m) * dt,
            "heading": -c.heading_weight * _sq_ratio(step.heading_error_rad, c.heading_scale_rad) * dt,
            "vertical_impact": -c.impact_weight * _sq_ratio(step.vertical_accel_m_s2, c.impact_scale_m_s2) * dt,
            "road_relative_pitch": -c.rel_pitch_weight * _sq_ratio(rel_pitch, c.rel_pitch_scale_rad) * dt,
            "pitch_rate": -c.pitch_rate_weight * _sq_ratio(rel_pitch_rate, c.pitch_rate_scale_rad_s) * dt,
            "roll_rate": -c.roll_rate_weight * _sq_ratio(step.roll_rate_rad_s, c.roll_rate_scale_rad_s) * dt,
            "motor_load": -c.motor_load_weight * _sq_ratio(step.motor_load_proxy, c.motor_load_scale) * dt,
            "command_rate": -c.cmd_rate_weight * _sq_ratio(cmd_accel, c.cmd_rate_scale_m_s2) * dt,
            "intervention": -c.intervention_weight * ((1.0 - step.requested_alpha) ** 2) * dt,
            "stall": (-c.stall_penalty_per_s * dt) if step.stalled else 0.0,
            "time": -c.time_penalty_per_s * dt,
            "terminal": terminal,
        }
        total = float(sum(terms.values()))
        next_state = NinoRewardState(
            highest_seen_progress_m=seen,
            highest_credited_progress_m=credit,
            prev_accepted_v_m_s=max(0.0, float(step.accepted_v_m_s)),
            elapsed_s=state.elapsed_s + dt,
        )
        return NinoRewardResult(
            next_state=next_state,
            total=total,
            terms=MappingProxyType(terms),
        )


__all__ = [
    "NinoAIReward",
    "NinoRewardResult",
    "NinoRewardState",
    "RewardConfig",
    "RewardStepInput",
]
