from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from enum import Enum
import hashlib
import json
import math
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np

from nino_rl.recovery_v4_contract import SlowdownSettings

CONTRACT_ID = "nino_ai_rmbrl_rg_v1"
CONTRACT_VERSION = 1

FEATURE_NAMES: tuple[str, ...] = (
    "v_wheel_m_s",
    "yaw_wheel_rad_s",
    "yaw_consistency_rad_s",
    "wheel_asymmetry",
    "vertical_accel_m_s2",
    "accel_rms_m_s2",
    "gyro_rms_rad_s",
    "vertical_jerk_m_s3",
    "roll_rate_rad_s",
    "pitch_rate_rad_s",
    "cmd_vel_residual_m_s",
    "motor_load_proxy",
    "nominal_v_m_s",
    "nominal_yaw_rad_s",
    "prev_requested_alpha",
    "prev_accepted_v_m_s",
    "imu_age_s",
    "wheel_age_s",
)

FEATURE_UNITS: dict[str, str] = {
    "v_wheel_m_s": "m/s",
    "yaw_wheel_rad_s": "rad/s",
    "yaw_consistency_rad_s": "rad/s",
    "wheel_asymmetry": "dimensionless",
    "vertical_accel_m_s2": "m/s^2",
    "accel_rms_m_s2": "m/s^2",
    "gyro_rms_rad_s": "rad/s",
    "vertical_jerk_m_s3": "m/s^3",
    "roll_rate_rad_s": "rad/s",
    "pitch_rate_rad_s": "rad/s",
    "cmd_vel_residual_m_s": "m/s",
    "motor_load_proxy": "ratio",
    "nominal_v_m_s": "m/s",
    "nominal_yaw_rad_s": "rad/s",
    "prev_requested_alpha": "ratio",
    "prev_accepted_v_m_s": "m/s",
    "imu_age_s": "s",
    "wheel_age_s": "s",
}

FEATURE_SCALES: dict[str, float] = {
    "v_wheel_m_s": 0.40,
    "yaw_wheel_rad_s": 0.55,
    "yaw_consistency_rad_s": 0.55,
    "wheel_asymmetry": 1.0,
    "vertical_accel_m_s2": 3.0,
    "accel_rms_m_s2": 3.0,
    "gyro_rms_rad_s": 1.0,
    "vertical_jerk_m_s3": 20.0,
    "roll_rate_rad_s": 1.0,
    "pitch_rate_rad_s": 1.0,
    "cmd_vel_residual_m_s": 0.25,
    "motor_load_proxy": 1.0,
    "nominal_v_m_s": 0.40,
    "nominal_yaw_rad_s": 0.55,
    "prev_requested_alpha": 1.0,
    "prev_accepted_v_m_s": 0.40,
    "imu_age_s": 0.05,
    "wheel_age_s": 0.05,
}

FEATURE_DIM = len(FEATURE_NAMES)

PRED_STATE_NAMES: tuple[str, ...] = (
    "v_body_m_s",
    "yaw_rate_rad_s",
    "cross_track_m",
    "pitch_rate_rad_s",
    "roll_rate_rad_s",
    "vertical_impact_m_s2",
    "motor_load_proxy",
)

PRED_STATE_DIM = len(PRED_STATE_NAMES)

PRIVILEGED_OBS_NAMES: tuple[str, ...] = (
    "friction_mu",
    "payload_norm",
    "has_cables",
    "has_ramps",
    "has_potholes",
    "is_mixed",
    "truth_ct_norm",
    "window_sat_frac",
)

PRIVILEGED_OBS_DIM = len(PRIVILEGED_OBS_NAMES)


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _canonicalize(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, Mapping):
        return {str(k): _canonicalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonicalize(v) for v in value]
    return value


def _sha256_canonical(payload: Any) -> str:
    encoded = json.dumps(
        _canonicalize(payload),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _readonly_array(arr: np.ndarray) -> np.ndarray:
    out = np.array(arr, dtype=np.float32, copy=True)
    out.setflags(write=False)
    return out


@dataclass(frozen=True)
class OperatingEnvelope:
    wheel_radius_l_m: float = 0.0625
    wheel_radius_r_m: float = 0.0625
    wheel_track_m: float = 0.34273666
    max_forward_m_s: float = 0.40
    max_yaw_rad_s: float = 0.55
    wheel_speed_m_s: float = 0.40
    wheel_accel_m_s2: float = 0.40
    min_alpha: float = 0.25
    max_alpha: float = 1.0
    control_dt_s: float = 0.10
    max_sensor_age_s: float = 0.05
    max_command_age_s: float = 0.20
    max_step_gap_s: float = 0.15
    max_tilt_rad: float = 0.45
    stall_speed_m_s: float = 0.02
    stall_window_s: float = 1.2
    max_epistemic_uncertainty: float = 1.5
    max_inference_ms: float = 50.0
    hardware_authorized: bool = False
    max_yaw_residual_rad_s: float = 0.0

    def __post_init__(self) -> None:
        if type(self.hardware_authorized) is not bool:
            raise ValueError("hardware_authorized must be a boolean")
        for f in fields(self):
            if f.name == "hardware_authorized":
                continue
            val = getattr(self, f.name)
            if f.name == "max_yaw_residual_rad_s":
                if not is_finite_number(val) or val < 0.0:
                    raise ValueError("max_yaw_residual_rad_s must be finite and non-negative")
                continue
            if not is_finite_number(val) or val <= 0.0:
                raise ValueError(f"{f.name} must be finite and positive")
        if not (0.0 < self.min_alpha <= self.max_alpha <= 1.0):
            raise ValueError("Alpha bounds must satisfy 0 < min_alpha <= max_alpha <= 1")
        if self.max_yaw_residual_rad_s > self.max_yaw_rad_s + 1e-12:
            raise ValueError("max_yaw_residual_rad_s cannot exceed max_yaw_rad_s")
        if self.control_dt_s > self.max_step_gap_s:
            raise ValueError("control_dt_s cannot exceed max_step_gap_s")
        if self.max_forward_m_s > self.wheel_speed_m_s + 1e-12:
            raise ValueError("max_forward_m_s cannot exceed wheel_speed_m_s")
        if self.max_tilt_rad >= math.pi / 2.0:
            raise ValueError("max_tilt_rad must be strictly less than pi/2")

    def to_slowdown_settings(
        self,
        *,
        history_frames: int = 10,
        max_slowdown_m_s: float | None = None,
    ) -> SlowdownSettings:
        slowdown_cap = min(self.max_forward_m_s, self.wheel_speed_m_s)
        bound = slowdown_cap if max_slowdown_m_s is None else float(max_slowdown_m_s)
        return SlowdownSettings(
            max_slowdown_m_s=bound,
            wheel_speed_m_s=self.wheel_speed_m_s,
            forward_m_s=self.max_forward_m_s,
            yaw_rad_s=self.max_yaw_rad_s,
            wheel_acceleration_m_s2=self.wheel_accel_m_s2,
            separation_m=self.wheel_track_m,
            maximum_source_age_s=self.max_sensor_age_s,
            maximum_command_age_s=self.max_command_age_s,
            maximum_interval_s=self.max_step_gap_s,
            history_frames=int(history_frames),
        )


@dataclass(frozen=True)
class SensorSnapshot:
    stamp_s: float
    receipt_s: float
    accel_xyz: tuple[float, float, float]
    gyro_xyz: tuple[float, float, float]
    roll_rad: float
    pitch_rad: float
    wheel_l_rad_s: float
    wheel_r_rad_s: float
    nominal_v_m_s: float
    nominal_yaw_rad_s: float
    prev_requested_alpha: float
    prev_accepted_v_m_s: float
    prev_accepted_yaw_rad_s: float
    imu_age_s: float
    wheel_age_s: float
    command_age_s: float
    motor_load_proxy: float = 0.0
    permission: bool = True
    emergency_stop: bool = False
    fault: bool = False
    sensors_fresh: bool = True
    includes_gravity: bool = True
    window_az_peak_m_s2: float | None = None
    window_sat_frac: float | None = None
    window_torque_asym: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.accel_xyz, tuple) or len(self.accel_xyz) != 3:
            raise ValueError("accel_xyz must be a 3-tuple")
        if not isinstance(self.gyro_xyz, tuple) or len(self.gyro_xyz) != 3:
            raise ValueError("gyro_xyz must be a 3-tuple")
        for flag_name in ("permission", "emergency_stop", "fault", "sensors_fresh", "includes_gravity"):
            if type(getattr(self, flag_name)) is not bool:
                raise ValueError(f"{flag_name} must be a boolean")

    def numeric_values(self) -> tuple[float, ...]:
        return (
            self.stamp_s,
            self.receipt_s,
            *self.accel_xyz,
            *self.gyro_xyz,
            self.roll_rad,
            self.pitch_rad,
            self.wheel_l_rad_s,
            self.wheel_r_rad_s,
            self.nominal_v_m_s,
            self.nominal_yaw_rad_s,
            self.prev_requested_alpha,
            self.prev_accepted_v_m_s,
            self.prev_accepted_yaw_rad_s,
            self.imu_age_s,
            self.wheel_age_s,
            self.command_age_s,
            self.motor_load_proxy,
        )

    def is_finite(self) -> bool:
        if not all(is_finite_number(v) for v in self.numeric_values()):
            return False
        if self.window_az_peak_m_s2 is not None and not is_finite_number(self.window_az_peak_m_s2):
            return False
        if self.window_sat_frac is not None:
            if not is_finite_number(self.window_sat_frac) or not (0.0 <= float(self.window_sat_frac) <= 1.0):
                return False
        if self.window_torque_asym is not None:
            if not is_finite_number(self.window_torque_asym) or float(self.window_torque_asym) < 0.0:
                return False
        return True

    def has_nonnegative_ages(self) -> bool:
        return (
            is_finite_number(self.imu_age_s)
            and is_finite_number(self.wheel_age_s)
            and is_finite_number(self.command_age_s)
            and self.imu_age_s >= 0.0
            and self.wheel_age_s >= 0.0
            and self.command_age_s >= 0.0
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        for key in ("window_az_peak_m_s2", "window_sat_frac", "window_torque_asym"):
            if payload[key] is None:
                del payload[key]
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SensorSnapshot:
        if not isinstance(data, Mapping):
            raise ValueError("SensorSnapshot payload must be a mapping")
        allowed = {f.name for f in fields(cls)}
        unexpected = set(data.keys()) - allowed
        if unexpected:
            raise ValueError(f"Unexpected or privileged sensor fields rejected: {sorted(unexpected)}")
        optional = {
            "motor_load_proxy",
            "permission",
            "emergency_stop",
            "fault",
            "sensors_fresh",
            "includes_gravity",
            "window_az_peak_m_s2",
            "window_sat_frac",
            "window_torque_asym",
        }
        required = {f.name for f in fields(cls) if f.name not in optional}
        missing = required - set(data.keys())
        if missing:
            raise ValueError(f"Missing required sensor fields: {sorted(missing)}")
        coerced = dict(data)
        for vec_key in ("accel_xyz", "gyro_xyz"):
            val = coerced[vec_key]
            if not isinstance(val, (tuple, list)) or len(val) != 3:
                raise ValueError(f"{vec_key} must have length 3")
            coerced[vec_key] = (float(val[0]), float(val[1]), float(val[2]))
        return cls(**coerced)


@dataclass(frozen=True)
class PhysicsFeatureVector:
    stamp_s: float
    raw: tuple[float, ...]
    normalized: tuple[float, ...]
    names: tuple[str, ...] = FEATURE_NAMES

    def __post_init__(self) -> None:
        if not is_finite_number(self.stamp_s):
            raise ValueError("stamp_s must be finite")
        if len(self.raw) != FEATURE_DIM or len(self.normalized) != FEATURE_DIM or len(self.names) != FEATURE_DIM:
            raise ValueError(f"Expected {FEATURE_DIM} physics features")
        if not all(is_finite_number(v) for v in self.raw) or not all(is_finite_number(v) for v in self.normalized):
            raise ValueError("Feature values must be finite")

    def as_array(self, *, normalized: bool = True) -> np.ndarray:
        values = self.normalized if normalized else self.raw
        arr = np.asarray(values, dtype=np.float32)
        arr.setflags(write=False)
        return arr


@dataclass(frozen=True)
class HistoryBatch:
    ready: bool
    real_frames: int
    last_stamp_s: float | None
    medium: np.ndarray
    fast: np.ndarray | None = None
    slow: np.ndarray | None = None
    reset_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "medium", _readonly_array(self.medium))
        if self.fast is not None:
            object.__setattr__(self, "fast", _readonly_array(self.fast))
        if self.slow is not None:
            object.__setattr__(self, "slow", _readonly_array(self.slow))


@dataclass(frozen=True)
class ActionSpec:
    action_dim: int = 1
    min_alpha: float = 0.25
    max_alpha: float = 1.0
    max_yaw_residual_rad_s: float = 0.0

    def __post_init__(self) -> None:
        if type(self.action_dim) is not int or self.action_dim not in (1, 2):
            raise ValueError("action_dim must be 1 or 2")
        if not (
            is_finite_number(self.min_alpha)
            and is_finite_number(self.max_alpha)
            and 0.0 < self.min_alpha <= self.max_alpha <= 1.0
        ):
            raise ValueError("Alpha bounds must satisfy 0 < min_alpha <= max_alpha <= 1")
        if not (is_finite_number(self.max_yaw_residual_rad_s) and self.max_yaw_residual_rad_s >= 0.0):
            raise ValueError("max_yaw_residual_rad_s must be finite and non-negative")

    @classmethod
    def from_envelope(cls, envelope: OperatingEnvelope, action_dim: int = 1) -> ActionSpec:
        return cls(
            action_dim=action_dim,
            min_alpha=envelope.min_alpha,
            max_alpha=envelope.max_alpha,
            max_yaw_residual_rad_s=envelope.max_yaw_residual_rad_s,
        )


def apply_yaw_residual(
    nominal_cmd: tuple[float, float],
    yaw_residual_rad_s: float,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> tuple[float, float]:
    nom_v = float(nominal_cmd[0])
    nom_yaw = float(nominal_cmd[1])
    if not (is_finite_number(nom_v) and is_finite_number(nom_yaw)):
        raise ValueError("nominal_cmd must contain finite numbers")
    if not is_finite_number(yaw_residual_rad_s):
        raise ValueError("yaw_residual_rad_s must be finite")
    max_res = float(envelope.max_yaw_residual_rad_s)
    clamped_res = max(-max_res, min(max_res, float(yaw_residual_rad_s)))
    clamped_yaw = max(-float(envelope.max_yaw_rad_s), min(float(envelope.max_yaw_rad_s), nom_yaw + clamped_res))
    return (nom_v, float(clamped_yaw))


@dataclass(frozen=True)
class CandidateProfile:
    name: str
    alphas: tuple[float, ...]
    requested_cmds: tuple[tuple[float, float], ...]
    accepted_cmds: tuple[tuple[float, float], ...]
    projection_reasons: tuple[str, ...]
    feasible: bool
    is_fallback: bool = False
    yaw_residuals: tuple[float, ...] = ()


@dataclass(frozen=True)
class WorldModelPrediction:
    mean_seq: np.ndarray
    aleatoric_var_seq: np.ndarray
    epistemic_var_seq: np.ndarray
    stall_prob_seq: np.ndarray
    mc_trajectories: np.ndarray
    mc_stall_probs: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(self, "mean_seq", _readonly_array(self.mean_seq))
        object.__setattr__(self, "aleatoric_var_seq", _readonly_array(self.aleatoric_var_seq))
        object.__setattr__(self, "epistemic_var_seq", _readonly_array(self.epistemic_var_seq))
        object.__setattr__(self, "stall_prob_seq", _readonly_array(self.stall_prob_seq))
        object.__setattr__(self, "mc_trajectories", _readonly_array(self.mc_trajectories))
        object.__setattr__(self, "mc_stall_probs", _readonly_array(self.mc_stall_probs))

    @property
    def epistemic_norm_seq(self) -> np.ndarray:
        return np.sqrt(np.maximum(0.0, np.sum(self.epistemic_var_seq, axis=-1)))

    @property
    def peak_epistemic_uncertainty(self) -> float:
        return float(np.max(self.epistemic_norm_seq))

    @property
    def mean_epistemic_uncertainty(self) -> float:
        return float(np.mean(self.epistemic_norm_seq))

    def is_finite(self) -> bool:
        return bool(
            np.all(np.isfinite(self.mean_seq))
            and np.all(np.isfinite(self.aleatoric_var_seq))
            and np.all(np.isfinite(self.epistemic_var_seq))
            and np.all(np.isfinite(self.stall_prob_seq))
            and np.all(np.isfinite(self.mc_trajectories))
            and np.all(np.isfinite(self.mc_stall_probs))
        )


@dataclass(frozen=True)
class RiskBreakdown:
    candidate_name: str
    expected_progress: float
    mean_instability_cost: float
    cvar_cost: float
    epistemic_uncertainty: float
    epistemic_penalty: float
    action_deviation_cost: float
    smoothness_cost: float
    terminal_value: float
    max_stall_prob: float
    objective: float
    acceptable: bool
    rejection_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GovernorDecision:
    selected_profile: str
    requested_alpha: float
    accepted_v_m_s: float
    accepted_yaw_rad_s: float
    fallback_used: bool
    fallback_reason: str | None
    selected_risk: RiskBreakdown
    all_risks: tuple[RiskBreakdown, ...]
    epistemic_uncertainty: float
    inference_ms: float
    rl_alpha: float | None = None
    requested_yaw_residual_rad_s: float = 0.0
    rl_yaw_residual_rad_s: float | None = None


class SafetyAction(str, Enum):
    ALLOW = "allow"
    CONTROLLED_STOP = "controlled_stop"
    HOLD_BRAKE = "hold_brake"
    EMERGENCY_STOP = "emergency_stop"


@dataclass(frozen=True)
class SafetyVerdict:
    safe: bool
    action: SafetyAction
    command_v_m_s: float
    command_yaw_rad_s: float
    reasons: tuple[str, ...] = ()
    stall_elapsed_s: float = 0.0
    slope_hold_active: bool = False


@dataclass(frozen=True)
class ReplayTransition:
    episode_id: str
    step_index: int
    stamp_s: float
    features: np.ndarray
    pred_state: np.ndarray
    accepted_cmd: tuple[float, float]
    next_pred_state: np.ndarray
    stalled: bool
    reward: float = 0.0
    done: bool = False
    requested_alpha: float = 1.0
    nominal_cmd: tuple[float, float] = (0.0, 0.0)
    obs: np.ndarray | None = None
    next_obs: np.ndarray | None = None
    requested_action: np.ndarray | None = None
    accepted_action: np.ndarray | None = None
    governor_intervened: bool = False
    projection_state: Mapping[str, Any] | None = None
    terminated: bool = False
    truncated: bool = False
    privileged_obs: np.ndarray | None = None
    next_privileged_obs: np.ndarray | None = None
    requested_yaw_residual_rad_s: float = 0.0
    costs: tuple[float, float, float] | tuple[float, float, float, float] = (0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        object.__setattr__(self, "features", _readonly_array(self.features))
        object.__setattr__(self, "pred_state", _readonly_array(self.pred_state))
        object.__setattr__(self, "next_pred_state", _readonly_array(self.next_pred_state))
        if self.obs is not None:
            object.__setattr__(self, "obs", _readonly_array(self.obs))
        if self.next_obs is not None:
            object.__setattr__(self, "next_obs", _readonly_array(self.next_obs))
        if self.requested_action is not None:
            object.__setattr__(self, "requested_action", _readonly_array(self.requested_action))
        if self.accepted_action is not None:
            object.__setattr__(self, "accepted_action", _readonly_array(self.accepted_action))
        if self.privileged_obs is not None:
            object.__setattr__(self, "privileged_obs", _readonly_array(self.privileged_obs))
        if self.next_privileged_obs is not None:
            object.__setattr__(self, "next_privileged_obs", _readonly_array(self.next_privileged_obs))
        if self.projection_state is not None:
            object.__setattr__(self, "projection_state", MappingProxyType(dict(self.projection_state)))
        for flag_name in ("governor_intervened", "terminated", "truncated"):
            if type(getattr(self, flag_name)) is not bool:
                raise ValueError(f"{flag_name} must be a boolean")
        if isinstance(self.costs, (str, bytes)) or not hasattr(self.costs, "__len__"):
            raise ValueError("costs must be a 3-tuple or 4-tuple of finite numbers")
        costs_tuple = tuple(self.costs)
        if len(costs_tuple) not in (3, 4) or not all(is_finite_number(c) for c in costs_tuple):
            raise ValueError("costs must be a 3-tuple or 4-tuple of finite numbers")
        object.__setattr__(self, "costs", tuple(float(c) for c in costs_tuple))

    @property
    def accepted_command(self) -> tuple[float, float]:
        return self.accepted_cmd


@dataclass(frozen=True)
class TerrainExperienceEntry:
    cell_x: int
    cell_y: int
    direction_bin: int
    timestamp_s: float
    traversability_score: float
    mean_vertical_impact_m_s2: float
    recommended_alpha: float
    epistemic_uncertainty: float
    sample_count: int = 1
    surface_tag: str = "unknown"

    def __post_init__(self) -> None:
        if type(self.cell_x) is not int or type(self.cell_y) is not int or type(self.direction_bin) is not int:
            raise ValueError("Spatial cell indices and direction_bin must be integers")
        if type(self.sample_count) is not int or self.sample_count < 1:
            raise ValueError("sample_count must be an integer >= 1")
        for name in (
            "timestamp_s",
            "traversability_score",
            "mean_vertical_impact_m_s2",
            "recommended_alpha",
            "epistemic_uncertainty",
        ):
            if not is_finite_number(getattr(self, name)):
                raise ValueError(f"{name} must be finite")
        if not (0.0 <= self.traversability_score <= 1.0):
            raise ValueError("traversability_score must lie in [0, 1]")
        if not (0.0 <= self.recommended_alpha <= 1.0):
            raise ValueError("recommended_alpha must lie in [0, 1]")
        if self.mean_vertical_impact_m_s2 < 0.0 or self.epistemic_uncertainty < 0.0:
            raise ValueError("Impact and epistemic uncertainty must be non-negative")


def contract_identity(
    envelope: OperatingEnvelope,
    *,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(envelope, OperatingEnvelope):
        raise ValueError("envelope must be an OperatingEnvelope")
    envelope_dict = asdict(envelope)
    if envelope.max_yaw_residual_rad_s == 0.0:
        envelope_dict.pop("max_yaw_residual_rad_s", None)
    payload: dict[str, Any] = {
        "contract_id": CONTRACT_ID,
        "contract_version": CONTRACT_VERSION,
        "envelope": envelope_dict,
        "feature_names": list(FEATURE_NAMES),
        "feature_units": dict(FEATURE_UNITS),
        "feature_scales": dict(FEATURE_SCALES),
        "pred_state_names": list(PRED_STATE_NAMES),
    }
    if extra is not None:
        payload["extra"] = _canonicalize(extra)
    digest = _sha256_canonical(payload)
    return {**payload, "sha256": digest}
