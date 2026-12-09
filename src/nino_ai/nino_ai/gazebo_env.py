from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Any, Mapping, Sequence
import uuid

import numpy as np
import yaml

from .contracts import OperatingEnvelope, ReplayTransition, SensorSnapshot, is_finite_number
from .config_loader import NinoAIExperimentConfig
from .history import extract_physics_features
from .ood_worlds import ALL_WORLD_SPECS, GeneratedWorldAssets, prepare_world_assets
from .randomized_worlds import parse_randomized_world_key, sample_randomized_layout
from .reward import NinoAIReward, NinoRewardState, RewardConfig, RewardStepInput
from .runtime import NinoAIRuntime

GRAVITY_M_S2 = 9.80665


def _world_privileged_static(world_key: str) -> tuple[float, float, float, float, float, float]:
    parsed = parse_randomized_world_key(world_key)
    if parsed is not None:
        layout = sample_randomized_layout(*parsed)
        payload_kg = float(layout.payload.mass_kg) if layout.payload is not None else 0.0
        return (
            float(layout.friction_mu),
            payload_kg / 6.0,
            1.0 if layout.cables else 0.0,
            1.0 if layout.ramps else 0.0,
            1.0 if layout.pothole_zones else 0.0,
            1.0 if layout.family == "mixed" else 0.0,
        )

    spec = ALL_WORLD_SPECS.get(world_key)
    key_l = world_key.lower()
    if spec is not None:
        friction_mu = float(spec.friction_override) if spec.friction_override is not None else 1.0
        payload_kg = float(spec.payload.mass_kg) if spec.payload is not None else 0.0
        base_l = spec.base_world.lower()
        has_ramps = 1.0 if ("ramp" in key_l or "ramp" in base_l) else 0.0
        has_potholes = 1.0 if ("pothole" in key_l or "pothole" in base_l) else 0.0
        has_cables = (
            1.0
            if (
                spec.ood_cables
                or "cable" in key_l
                or (has_ramps == 0.0 and has_potholes == 0.0 and "long_hall" in base_l)
            )
            else 0.0
        )
        is_mixed = 1.0 if "mixed" in key_l else 0.0
        return (friction_mu, payload_kg / 6.0, has_cables, has_ramps, has_potholes, is_mixed)

    has_ramps = 1.0 if "ramp" in key_l else 0.0
    has_potholes = 1.0 if "pothole" in key_l else 0.0
    has_cables = 1.0 if ("cable" in key_l or "long_hall" in key_l) else 0.0
    is_mixed = 1.0 if "mixed" in key_l else 0.0
    return (1.0, 0.0, has_cables, has_ramps, has_potholes, is_mixed)


def _build_privileged_obs(
    static_priv: tuple[float, float, float, float, float, float],
    truth_ct_m: float,
    snap: SensorSnapshot,
) -> np.ndarray:
    ct_norm = float(np.clip(float(truth_ct_m) / 0.20, -2.0, 2.0))
    sat_frac = float(snap.window_sat_frac) if snap.window_sat_frac is not None else 0.0
    return np.array(
        [*static_priv, ct_norm, float(np.clip(sat_frac, 0.0, 1.0))],
        dtype=np.float32,
    )


def _wrap_angle(angle_rad: float) -> float:
    return math.atan2(math.sin(angle_rad), math.cos(angle_rad))


def _quat_to_euler_and_gravity(
    accel_xyz: tuple[float, float, float],
    quat_xyzw: tuple[float, float, float, float],
) -> tuple[np.ndarray, float, float, float]:
    qx, qy, qz, qw = (float(v) for v in quat_xyzw)
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if not math.isfinite(norm) or norm < 1e-6:
        raise ValueError("IMU orientation quaternion is degenerate or non-finite")
    x, y, z, w = qx / norm, qy / norm, qz / norm, qw / norm
    roll = math.atan2(2.0 * (w * x + y * z), 1.0 - 2.0 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2.0 * (w * y - z * x))))
    yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    gravity = GRAVITY_M_S2 * np.array(
        [
            2.0 * (x * z - w * y),
            2.0 * (y * z + w * x),
            1.0 - 2.0 * (x * x + y * y),
        ],
        dtype=np.float64,
    )
    lin_acc = np.asarray(accel_xyz, dtype=np.float64) - gravity
    if not np.all(np.isfinite(lin_acc)):
        raise ValueError("IMU linear acceleration contains non-finite values")
    return lin_acc, roll, pitch, yaw


@dataclass(frozen=True)
class CorridorEstimatorConfig:
    hall_half_width_m: float = 2.0
    laser_offset_x_m: float = 0.20
    wheel_radius_l_m: float = 0.0625
    wheel_radius_r_m: float = 0.0625
    wheel_track_m: float = 0.34273666
    scan_y_gain: float = 0.70
    scan_yaw_gain: float = 0.60
    scan_x_gain: float = 0.25
    max_wall_width_err_m: float = 0.35
    front_wall_x_m: float = 12.0
    rear_wall_x_m: float = -2.0


@dataclass(frozen=True)
class CorridorPoseEstimate:
    x_m: float
    y_m: float
    yaw_rad: float
    v_m_s: float
    yaw_rate_rad_s: float
    scan_valid: bool = False


class CausalCorridorEstimator:
    def __init__(self, config: CorridorEstimatorConfig = CorridorEstimatorConfig()) -> None:
        self.config = config
        self._x_m = 0.0
        self._y_m = 0.0
        self._yaw_rad = 0.0
        self._v_m_s = 0.0
        self._yaw_rate_rad_s = 0.0
        self._scan_valid = False

    @property
    def pose(self) -> CorridorPoseEstimate:
        return CorridorPoseEstimate(
            x_m=self._x_m,
            y_m=self._y_m,
            yaw_rad=self._yaw_rad,
            v_m_s=self._v_m_s,
            yaw_rate_rad_s=self._yaw_rate_rad_s,
            scan_valid=self._scan_valid,
        )

    def reset(self, x_m: float = 0.0, y_m: float = 0.0, yaw_rad: float = 0.0) -> CorridorPoseEstimate:
        self._x_m = float(x_m)
        self._y_m = float(y_m)
        self._yaw_rad = _wrap_angle(float(yaw_rad))
        self._v_m_s = 0.0
        self._yaw_rate_rad_s = 0.0
        self._scan_valid = False
        return self.pose

    def predict(
        self,
        dt_s: float,
        wheel_l_rad_s: float,
        wheel_r_rad_s: float,
        gyro_z_rad_s: float,
    ) -> CorridorPoseEstimate:
        if not (is_finite_number(dt_s) and dt_s > 0.0):
            return self.pose
        cfg = self.config
        v_l = float(wheel_l_rad_s) * cfg.wheel_radius_l_m
        v_r = float(wheel_r_rad_s) * cfg.wheel_radius_r_m
        v_wheel = 0.5 * (v_l + v_r)
        yaw_rate = float(gyro_z_rad_s) if is_finite_number(gyro_z_rad_s) else (v_r - v_l) / cfg.wheel_track_m
        yaw_mid = self._yaw_rad + 0.5 * yaw_rate * dt_s
        self._x_m += v_wheel * math.cos(yaw_mid) * dt_s
        self._y_m += v_wheel * math.sin(yaw_mid) * dt_s
        self._yaw_rad = _wrap_angle(self._yaw_rad + yaw_rate * dt_s)
        self._v_m_s = v_wheel
        self._yaw_rate_rad_s = yaw_rate
        return self.pose

    @staticmethod
    def _fit_wall_yaw(px: np.ndarray, py: np.ndarray) -> tuple[float | None, int]:
        if px.size < 5 or float(np.std(px)) < 0.15:
            return None, 0
        slope, intercept = np.polyfit(px, py, 1)
        residuals = np.abs(py - (slope * px + intercept))
        mad = float(np.median(residuals))
        thresh = max(0.06, 2.5 * mad)
        inliers = residuals <= thresh
        if int(np.sum(inliers)) < 5 or float(np.std(px[inliers])) < 0.15:
            return None, 0
        slope_clean, _ = np.polyfit(px[inliers], py[inliers], 1)
        return math.atan(-float(slope_clean)), int(np.sum(inliers))

    def update_scan(
        self,
        ranges: Sequence[float] | np.ndarray,
        angle_min: float,
        angle_increment: float,
        *,
        range_min: float = 0.08,
        range_max: float = 12.0,
        roll_rad: float = 0.0,
        pitch_rad: float = 0.0,
    ) -> CorridorPoseEstimate:
        r_arr = np.asarray(ranges, dtype=np.float64)
        if r_arr.ndim != 1 or r_arr.size < 16 or not is_finite_number(angle_increment) or angle_increment == 0.0:
            self._scan_valid = False
            return self.pose

        cfg = self.config
        angles = float(angle_min) + np.arange(r_arr.size, dtype=np.float64) * float(angle_increment)
        valid = np.isfinite(r_arr) & (r_arr >= max(0.08, float(range_min))) & (r_arr <= min(11.95, float(range_max)))
        if not np.any(valid):
            self._scan_valid = False
            return self.pose

        r_v = r_arr[valid]
        phi_v = angles[valid]
        global_ang = self._yaw_rad + phi_v
        sin_g = np.sin(global_ang)
        cos_g = np.cos(global_ang)

        px = cfg.laser_offset_x_m + r_v * np.cos(phi_v)
        py = r_v * np.sin(phi_v)

        left_mask = (sin_g > 0.70) & (r_v > 0.30) & (r_v < 4.50)
        right_mask = (sin_g < -0.70) & (r_v > 0.30) & (r_v < 4.50)

        yaw_l, cnt_l = self._fit_wall_yaw(px[left_mask], py[left_mask])
        yaw_r, cnt_r = self._fit_wall_yaw(px[right_mask], py[right_mask])

        yaw_candidates: list[float] = []
        if yaw_l is not None and abs(_wrap_angle(yaw_l - self._yaw_rad)) < 0.55:
            yaw_candidates.append(yaw_l)
        if yaw_r is not None and abs(_wrap_angle(yaw_r - self._yaw_rad)) < 0.55:
            yaw_candidates.append(yaw_r)

        if len(yaw_candidates) == 2 and abs(_wrap_angle(yaw_candidates[0] - yaw_candidates[1])) < 0.25:
            yaw_scan = _wrap_angle(0.5 * (yaw_candidates[0] + yaw_candidates[1]))
            self._yaw_rad = _wrap_angle(self._yaw_rad + cfg.scan_yaw_gain * _wrap_angle(yaw_scan - self._yaw_rad))
        elif yaw_candidates:
            pick = yaw_candidates[0] if cnt_l >= cnt_r else yaw_candidates[-1]
            self._yaw_rad = _wrap_angle(self._yaw_rad + cfg.scan_yaw_gain * _wrap_angle(pick - self._yaw_rad))

        sin_yaw = math.sin(self._yaw_rad)
        cos_yaw = math.cos(self._yaw_rad)
        y_left_vals = cfg.hall_half_width_m - (px[left_mask] * sin_yaw + py[left_mask] * cos_yaw)
        y_right_vals = -cfg.hall_half_width_m - (px[right_mask] * sin_yaw + py[right_mask] * cos_yaw)

        y_scan: float | None = None
        if y_left_vals.size >= 3 and y_right_vals.size >= 3:
            y_l_med = float(np.median(y_left_vals))
            y_r_med = float(np.median(y_right_vals))
            if abs(y_l_med - y_r_med) <= cfg.max_wall_width_err_m:
                y_scan = 0.5 * (y_l_med + y_r_med)
        elif y_left_vals.size >= 5:
            cand = float(np.median(y_left_vals))
            if abs(cand - self._y_m) < 0.50:
                y_scan = cand
        elif y_right_vals.size >= 5:
            cand = float(np.median(y_right_vals))
            if abs(cand - self._y_m) < 0.50:
                y_scan = cand

        if y_scan is not None:
            self._y_m += cfg.scan_y_gain * (y_scan - self._y_m)
            self._scan_valid = True
        else:
            self._scan_valid = False

        if abs(roll_rad) < 0.08 and abs(pitch_rad) < 0.04 and self._scan_valid:
            front_mask = (cos_g > 0.94) & (r_v > 0.60) & (r_v < 11.8)
            rear_mask = (cos_g < -0.94) & (r_v > 0.60) & (r_v < 11.8)
            x_ests: list[float] = []
            for mask, wall_x in ((front_mask, cfg.front_wall_x_m), (rear_mask, cfg.rear_wall_x_m)):
                if int(np.sum(mask)) >= 3:
                    x_pts = wall_x - (px[mask] * cos_yaw - py[mask] * sin_yaw)
                    med = float(np.median(x_pts))
                    if float(np.median(np.abs(x_pts - med))) < 0.08 and abs(med - self._x_m) < 0.80:
                        x_ests.append(med)
            if x_ests:
                self._x_m += cfg.scan_x_gain * (float(np.mean(x_ests)) - self._x_m)

        return self.pose


@dataclass(frozen=True)
class PathFollowerConfig:
    cruise_m_s: float = 0.75
    route_length_m: float = 11.0
    startup_ramp_s: float = 0.80
    approach_distance_m: float = 0.80
    min_approach_scale: float = 0.20
    kp_y: float = 2.60
    kp_yaw: float = 2.20
    kd_yaw: float = 0.18
    goal_tolerance_m: float = 0.02


class NominalPathFollower:
    def __init__(self, config: PathFollowerConfig = PathFollowerConfig()) -> None:
        self.config = config

    def compute_command(
        self,
        pose: CorridorPoseEstimate,
        elapsed_s: float,
        envelope: OperatingEnvelope,
    ) -> tuple[float, float]:
        cfg = self.config
        remaining = max(0.0, cfg.route_length_m - pose.x_m)
        if remaining <= cfg.goal_tolerance_m:
            return (0.0, 0.0)
        startup = min(1.0, max(0.0, (float(elapsed_s) + envelope.control_dt_s) / cfg.startup_ramp_s))
        approach = min(1.0, remaining / cfg.approach_distance_m)
        v_raw = cfg.cruise_m_s * max(cfg.min_approach_scale, approach) * startup

        raw_yaw = -cfg.kp_y * pose.y_m - cfg.kp_yaw * pose.yaw_rad - cfg.kd_yaw * pose.yaw_rate_rad_s
        yaw_cap = max(0.0, envelope.max_yaw_rad_s - 1e-6)
        yaw_nom = max(-yaw_cap, min(yaw_cap, raw_yaw))
        half_n = abs(yaw_nom) * 0.5 * envelope.wheel_track_m
        v_wheel_cap = max(0.0, envelope.wheel_speed_m_s - half_n - 1e-6)
        v_nom = max(0.0, min(envelope.max_forward_m_s - 1e-6, v_wheel_cap, v_raw))
        return (float(v_nom), float(yaw_nom))


@dataclass(frozen=True)
class ImuSampleRecord:
    stamp_s: float
    lin_acc: tuple[float, float, float]
    filtered_acc: tuple[float, float, float]
    gyro_xyz: tuple[float, float, float]
    roll_rad: float
    pitch_rad: float


class ImuParityTracker:
    def __init__(
        self,
        *,
        cutoff_hz: float = 5.0,
        max_gap_s: float = 0.10,
        jerk_max_gap_s: float = 0.10,
    ) -> None:
        if cutoff_hz < 0.0 or max_gap_s <= 0.0 or jerk_max_gap_s <= 0.0:
            raise ValueError("cutoff_hz must be >= 0 and max_gap_s/jerk_max_gap_s must be > 0")
        self.cutoff_hz = float(cutoff_hz)
        self.tau = 1.0 / (2.0 * math.pi * self.cutoff_hz) if self.cutoff_hz > 0.0 else 0.0
        self.max_gap_s = float(max_gap_s)
        self.jerk_max_gap_s = float(jerk_max_gap_s)
        self._samples: list[ImuSampleRecord] = []
        self._filtered: np.ndarray | None = None
        self._last_stamp: float | None = None

    def reset(self) -> None:
        self._samples.clear()
        self._filtered = None
        self._last_stamp = None

    @property
    def sample_count(self) -> int:
        return len(self._samples)

    @property
    def latest(self) -> ImuSampleRecord | None:
        return self._samples[-1] if self._samples else None

    def append(
        self,
        stamp_s: float,
        accel_xyz: tuple[float, float, float],
        quat_xyzw: tuple[float, float, float, float],
        gyro_xyz: tuple[float, float, float],
    ) -> ImuSampleRecord:
        if not is_finite_number(stamp_s):
            raise ValueError("IMU stamp_s must be finite")
        if not all(is_finite_number(v) for v in gyro_xyz):
            raise ValueError("IMU gyro contains non-finite values")
        lin_acc, roll, pitch, _ = _quat_to_euler_and_gravity(accel_xyz, quat_xyzw)

        if self._filtered is None or self._last_stamp is None:
            filtered = lin_acc.copy()
        else:
            dt = float(stamp_s) - self._last_stamp
            if dt < 0.0:
                raise ValueError("IMU timestamp moved backwards")
            if dt == 0.0:
                return self._samples[-1]
            alpha = self.tau / (self.tau + dt) if self.tau > 0.0 else 0.0
            filtered = alpha * self._filtered + (1.0 - alpha) * lin_acc

        self._filtered = filtered.copy()
        self._last_stamp = float(stamp_s)
        rec = ImuSampleRecord(
            stamp_s=float(stamp_s),
            lin_acc=(float(lin_acc[0]), float(lin_acc[1]), float(lin_acc[2])),
            filtered_acc=(float(filtered[0]), float(filtered[1]), float(filtered[2])),
            gyro_xyz=(float(gyro_xyz[0]), float(gyro_xyz[1]), float(gyro_xyz[2])),
            roll_rad=float(roll),
            pitch_rad=float(pitch),
        )
        self._samples.append(rec)
        return rec

    def window_az_peak(self, start_s: float, end_s: float) -> float:
        vals = [
            abs(s.filtered_acc[2])
            for s in self._samples
            if start_s - 1e-9 <= s.stamp_s <= end_s + 1e-9
        ]
        if vals:
            return float(max(vals))
        return abs(self._samples[-1].filtered_acc[2]) if self._samples else 0.0

    def window_summary(self, since_s: float, until_s: float) -> dict[str, float]:
        lo = float(since_s) - 1e-9
        hi = float(until_s) + 1e-9
        recs = [rec for rec in self._samples if lo < rec.stamp_s <= hi]
        if not recs:
            return {
                "count": 0.0,
                "az_peak_m_s2": 0.0,
                "az_abs_peak_m_s2": 0.0,
                "az_rms_m_s2": 0.0,
                "gyro_peak_rad_s": 0.0,
            }
        az_vals = [rec.filtered_acc[2] for rec in recs]
        az_peak = max(az_vals, key=abs)
        az_rms = math.sqrt(sum(v * v for v in az_vals) / len(az_vals))
        gyro_peak = max(
            math.sqrt(
                rec.gyro_xyz[0] * rec.gyro_xyz[0]
                + rec.gyro_xyz[1] * rec.gyro_xyz[1]
                + rec.gyro_xyz[2] * rec.gyro_xyz[2]
            )
            for rec in recs
        )
        return {
            "count": float(len(recs)),
            "az_peak_m_s2": float(az_peak),
            "az_abs_peak_m_s2": float(abs(az_peak)),
            "az_rms_m_s2": float(az_rms),
            "gyro_peak_rad_s": float(gyro_peak),
        }

    def metrics(
        self,
        *,
        start_s: float | None = None,
        end_s: float | None = None,
    ) -> dict[str, float]:
        samples = self._samples
        if start_s is not None or end_s is not None:
            lo = float(start_s) - 1e-9 if start_s is not None else -math.inf
            hi = float(end_s) + 1e-9 if end_s is not None else math.inf
            samples = [s for s in samples if lo <= s.stamp_s <= hi]

        if len(samples) < 2:
            return {
                "ay_rms": 0.0,
                "ay_peak": 0.0,
                "az_rms": 0.0,
                "az_peak": 0.0,
                "jerk_rms": 0.0,
                "roll_rate_rms": 0.0,
                "pitch_rate_rms": 0.0,
                "sample_count": float(len(samples)),
            }

        ay_vals: list[float] = []
        az_vals: list[float] = []
        rr_vals: list[float] = []
        pr_vals: list[float] = []
        weights: list[float] = []
        jerk_vals: list[float] = []
        jerk_w: list[float] = []

        for s0, s1 in zip(samples[:-1], samples[1:]):
            dt = s1.stamp_s - s0.stamp_s
            if dt <= 0.0:
                continue
            dt_w = min(dt, self.max_gap_s)
            ay_vals.append(s0.filtered_acc[1])
            az_vals.append(s0.filtered_acc[2])
            rr_vals.append(s0.gyro_xyz[0])
            pr_vals.append(s0.gyro_xyz[1])
            weights.append(dt_w)
            if 1e-4 < dt <= self.jerk_max_gap_s:
                jerk_vals.append((s1.filtered_acc[2] - s0.filtered_acc[2]) / dt)
                jerk_w.append(dt)

        if not weights:
            return {
                "ay_rms": 0.0,
                "ay_peak": 0.0,
                "az_rms": 0.0,
                "az_peak": 0.0,
                "jerk_rms": 0.0,
                "roll_rate_rms": 0.0,
                "pitch_rate_rms": 0.0,
                "sample_count": float(len(samples)),
            }

        w_arr = np.asarray(weights, dtype=np.float64)
        ay_arr = np.asarray(ay_vals, dtype=np.float64)
        az_arr = np.asarray(az_vals, dtype=np.float64)
        rr_arr = np.asarray(rr_vals, dtype=np.float64)
        pr_arr = np.asarray(pr_vals, dtype=np.float64)

        all_ay = np.abs([s.filtered_acc[1] for s in samples])
        all_az = np.abs([s.filtered_acc[2] for s in samples])

        if jerk_vals:
            j_arr = np.asarray(jerk_vals, dtype=np.float64)
            jw_arr = np.asarray(jerk_w, dtype=np.float64)
            jerk_rms = float(np.sqrt(np.average(j_arr * j_arr, weights=jw_arr)))
        else:
            jerk_rms = 0.0

        return {
            "ay_rms": float(np.sqrt(np.average(ay_arr * ay_arr, weights=w_arr))),
            "ay_peak": float(np.max(all_ay)),
            "az_rms": float(np.sqrt(np.average(az_arr * az_arr, weights=w_arr))),
            "az_peak": float(np.max(all_az)),
            "jerk_rms": jerk_rms,
            "roll_rate_rms": float(np.sqrt(np.average(rr_arr * rr_arr, weights=w_arr))),
            "pitch_rate_rms": float(np.sqrt(np.average(pr_arr * pr_arr, weights=w_arr))),
            "sample_count": float(len(samples)),
        }


DRIVE_DIAG_FIELD_NAMES: tuple[str, ...] = (
    "sim_time_s",
    "left_actual_rad_s",
    "right_actual_rad_s",
    "left_pi_nm",
    "right_pi_nm",
    "left_applied_nm",
    "right_applied_nm",
    "left_limited",
    "right_limited",
)
DRIVE_DIAG_FALLBACK_INDICES: tuple[int, ...] = (0, 9, 10, 11, 12, 17, 18, 19, 20)


def weighted_quantile(
    values: Sequence[float] | np.ndarray,
    weights: Sequence[float] | np.ndarray,
    q: float,
) -> float:
    v = np.asarray(values, dtype=np.float64)
    w = np.asarray(weights, dtype=np.float64)
    if v.size == 0 or w.size != v.size or not math.isfinite(float(q)):
        return float("nan")
    w_sum = float(np.sum(w))
    if not math.isfinite(w_sum) or w_sum <= 0.0:
        return float("nan")
    idx = np.argsort(v)
    v_sorted = v[idx]
    w_sorted = w[idx]
    cdf = np.cumsum(w_sorted) / w_sum
    return float(np.interp(float(q), cdf, v_sorted))


@dataclass(frozen=True)
class DriveDiagnosticsSample:
    sim_time_s: float
    left_actual_rad_s: float
    right_actual_rad_s: float
    left_pi_nm: float
    right_pi_nm: float
    left_applied_nm: float
    right_applied_nm: float
    left_limited: bool
    right_limited: bool


class DriveDiagnosticsTracker:
    def __init__(
        self,
        *,
        wheel_radius: float = 0.0625,
        sat_limit: float = 2.0,
    ) -> None:
        if not is_finite_number(wheel_radius) or float(wheel_radius) <= 0.0:
            raise ValueError("wheel_radius must be finite and positive")
        if not is_finite_number(sat_limit) or float(sat_limit) <= 0.0:
            raise ValueError("sat_limit must be finite and positive")
        self.wheel_radius = float(wheel_radius)
        self.sat_limit = float(sat_limit)
        self._samples: list[DriveDiagnosticsSample] = []

    def reset(self) -> None:
        self._samples.clear()

    @property
    def sample_count(self) -> int:
        return len(self._samples)

    def append(
        self,
        sim_time_s: float,
        left_actual_rad_s: float,
        right_actual_rad_s: float,
        left_pi_nm: float,
        right_pi_nm: float,
        left_applied_nm: float,
        right_applied_nm: float,
        left_limited: bool | float | int,
        right_limited: bool | float | int,
    ) -> DriveDiagnosticsSample:
        nums = (
            sim_time_s,
            left_actual_rad_s,
            right_actual_rad_s,
            left_pi_nm,
            right_pi_nm,
            left_applied_nm,
            right_applied_nm,
        )
        if not all(is_finite_number(v) for v in nums):
            raise ValueError("Drive diagnostics sample contains non-finite numeric fields")
        rec = DriveDiagnosticsSample(
            sim_time_s=float(sim_time_s),
            left_actual_rad_s=float(left_actual_rad_s),
            right_actual_rad_s=float(right_actual_rad_s),
            left_pi_nm=float(left_pi_nm),
            right_pi_nm=float(right_pi_nm),
            left_applied_nm=float(left_applied_nm),
            right_applied_nm=float(right_applied_nm),
            left_limited=bool(left_limited) if isinstance(left_limited, bool) else bool(float(left_limited) > 0.5),
            right_limited=bool(right_limited) if isinstance(right_limited, bool) else bool(float(right_limited) > 0.5),
        )
        self._samples.append(rec)
        return rec

    def append_from_array(
        self,
        data: Sequence[float],
        labels: Sequence[str] | None = None,
    ) -> DriveDiagnosticsSample | None:
        if not data:
            return None
        indices: tuple[int, ...] | None = None
        if labels:
            label_to_idx = {name.strip(): idx for idx, name in enumerate(labels) if name.strip()}
            if all(field in label_to_idx for field in DRIVE_DIAG_FIELD_NAMES):
                indices = tuple(label_to_idx[field] for field in DRIVE_DIAG_FIELD_NAMES)
        if indices is None:
            indices = DRIVE_DIAG_FALLBACK_INDICES
        if max(indices) >= len(data):
            return None
        return self.append(
            data[indices[0]],
            data[indices[1]],
            data[indices[2]],
            data[indices[3]],
            data[indices[4]],
            data[indices[5]],
            data[indices[6]],
            data[indices[7]],
            data[indices[8]],
        )

    def compute_metrics(
        self,
        start_sim_s: float | None = None,
        end_sim_s: float | None = None,
        *,
        sat_limit: float | None = None,
    ) -> dict[str, float]:
        samples = self._samples
        if start_sim_s is not None or end_sim_s is not None:
            lo = float(start_sim_s) - 1e-9 if start_sim_s is not None else -math.inf
            hi = float(end_sim_s) + 1e-9 if end_sim_s is not None else math.inf
            samples = [s for s in samples if lo <= s.sim_time_s <= hi]

        by_stamp: dict[float, DriveDiagnosticsSample] = {}
        for s in samples:
            by_stamp[s.sim_time_s] = s
        ct = sorted(by_stamp)
        if not ct:
            return {
                "torque_rms_nm": float("nan"),
                "torque_l2_energy": float("nan"),
                "slew_pct": float("nan"),
                "sat_pct": float("nan"),
                "diag_avg_speed_m_s": float("nan"),
                "sample_count": 0.0,
            }

        ct_arr = np.asarray(ct, dtype=np.float64)
        cw = np.diff(ct_arr, prepend=ct_arr[0])
        if len(cw) > 1:
            cw[0] = cw[1]

        cw_sum = float(np.sum(cw))
        if cw_sum <= 0.0:
            return {
                "torque_rms_nm": float("nan"),
                "torque_l2_energy": float("nan"),
                "slew_pct": float("nan"),
                "sat_pct": float("nan"),
                "diag_avg_speed_m_s": float("nan"),
                "sample_count": float(len(ct)),
            }

        tau_l = np.asarray([by_stamp[t].left_applied_nm for t in ct], dtype=np.float64)
        tau_r = np.asarray([by_stamp[t].right_applied_nm for t in ct], dtype=np.float64)
        pi_l = np.asarray([by_stamp[t].left_pi_nm for t in ct], dtype=np.float64)
        pi_r = np.asarray([by_stamp[t].right_pi_nm for t in ct], dtype=np.float64)
        w_l = np.asarray([by_stamp[t].left_actual_rad_s for t in ct], dtype=np.float64)
        w_r = np.asarray([by_stamp[t].right_actual_rad_s for t in ct], dtype=np.float64)
        slew_any = np.asarray(
            [by_stamp[t].left_limited or by_stamp[t].right_limited for t in ct],
            dtype=np.float64,
        )
        limit = self.sat_limit if sat_limit is None else float(sat_limit)
        sat_any = ((np.abs(pi_l) >= limit - 1e-4) | (np.abs(pi_r) >= limit - 1e-4)).astype(np.float64)

        torque_sq_pair = 0.5 * (tau_l**2 + tau_r**2)
        torque_rms_nm = float(np.sqrt(np.average(torque_sq_pair, weights=cw)))
        torque_l2_energy = float(np.sum((tau_l**2 + tau_r**2) * cw))
        slew_pct = 100.0 * float(np.average(slew_any, weights=cw))
        sat_pct = 100.0 * float(np.average(sat_any, weights=cw))
        speed = self.wheel_radius * 0.5 * (w_l + w_r)
        diag_avg_speed_m_s = float(np.average(np.abs(speed), weights=cw))

        return {
            "torque_rms_nm": torque_rms_nm,
            "torque_l2_energy": torque_l2_energy,
            "slew_pct": slew_pct,
            "sat_pct": sat_pct,
            "diag_avg_speed_m_s": diag_avg_speed_m_s,
            "sample_count": float(len(ct)),
        }

    def window_summary(self, since_s: float, until_s: float) -> dict[str, float]:
        lo = float(since_s) - 1e-9
        hi = float(until_s) + 1e-9
        samples = [s for s in self._samples if lo < s.sim_time_s <= hi]
        if not samples:
            return {
                "count": 0.0,
                "sat_frac": 0.0,
                "slew_frac": 0.0,
                "torque_asym_nm": 0.0,
                "peak_torque_nm": 0.0,
            }
        n = len(samples)
        sat_thresh = self.sat_limit - 1e-6
        sat_count = sum(
            1
            for s in samples
            if abs(s.left_applied_nm) >= sat_thresh
            or abs(s.right_applied_nm) >= sat_thresh
            or s.left_limited
            or s.right_limited
        )
        slew_count = sum(1 for s in samples if s.left_limited or s.right_limited)
        torque_asym = max(abs(s.left_applied_nm - s.right_applied_nm) for s in samples)
        peak_torque = max(max(abs(s.left_applied_nm), abs(s.right_applied_nm)) for s in samples)
        return {
            "count": float(n),
            "sat_frac": float(sat_count) / float(n),
            "slew_frac": float(slew_count) / float(n),
            "torque_asym_nm": float(torque_asym),
            "peak_torque_nm": float(peak_torque),
        }


def _read_effort_drive_sat_limit(effort_drive_config: Path, default: float = 2.0) -> float:
    try:
        if not effort_drive_config.is_file():
            return float(default)
        raw = yaml.safe_load(effort_drive_config.read_text(encoding="utf-8"))
        val = raw["effort_drive"]["ros__parameters"].get("max_velocity_control_torque", default)
        if is_finite_number(val) and float(val) > 0.0:
            return float(val)
    except Exception:
        pass
    return float(default)


def compute_episode_metrics(
    *,
    truth_ct_m: Sequence[float],
    est_ct_m: Sequence[float],
    heading_err_rad: Sequence[float],
    imu_metrics: Mapping[str, float],
    outcome: str,
    progress_m: float,
    duration_s: float,
    ep_reward: float,
    max_path_deviation_m: float = 0.20,
    infeasibility_stop: bool = False,
    speed_scales: Sequence[float] | None = None,
    requested_alphas: Sequence[float] | None = None,
    governor_intervened: Sequence[bool] | None = None,
    safety_holds: Sequence[bool] | None = None,
    actual_speeds_m_s: Sequence[float] | None = None,
    truth_ct_max_m_override: float | None = None,
    step_dts_s: Sequence[float] | None = None,
    drive_metrics: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    t_ct = np.asarray(truth_ct_m, dtype=np.float64)
    e_ct = np.asarray(est_ct_m, dtype=np.float64)
    h_err = np.asarray(heading_err_rad, dtype=np.float64)

    truth_ct_rmse_cm = float(100.0 * np.sqrt(np.mean(t_ct * t_ct))) if t_ct.size else 0.0
    if t_ct.size:
        if step_dts_s is not None and len(step_dts_s) == t_ct.size:
            ct_weights = np.asarray(step_dts_s, dtype=np.float64)
            if float(np.sum(ct_weights)) <= 0.0:
                ct_weights = np.ones(t_ct.size, dtype=np.float64)
        else:
            ct_weights = np.ones(t_ct.size, dtype=np.float64)
        truth_ct_p95_cm = 100.0 * weighted_quantile(np.abs(t_ct), ct_weights, 0.95)
    else:
        truth_ct_p95_cm = 0.0
    step_truth_ct_max_m = float(np.max(np.abs(t_ct))) if t_ct.size else 0.0
    truth_ct_max_m = (
        max(step_truth_ct_max_m, float(truth_ct_max_m_override))
        if truth_ct_max_m_override is not None
        else step_truth_ct_max_m
    )
    truth_ct_max_cm = 100.0 * truth_ct_max_m
    est_ct_rmse_cm = float(100.0 * np.sqrt(np.mean(e_ct * e_ct))) if e_ct.size else 0.0
    heading_rmse_deg = float(math.degrees(np.sqrt(np.mean(h_err * h_err)))) if h_err.size else 0.0

    if speed_scales is None:
        speed_scale_mean = 1.0
    else:
        ss_arr = np.asarray(speed_scales, dtype=np.float64)
        speed_scale_mean = float(np.mean(ss_arr)) if ss_arr.size else 0.0

    if requested_alphas is None:
        requested_alpha_mean = 1.0
    else:
        ra_arr = np.asarray(requested_alphas, dtype=np.float64)
        requested_alpha_mean = float(np.mean(ra_arr)) if ra_arr.size else 0.0

    if governor_intervened is None:
        governor_intervened_pct = 0.0
    else:
        gi_arr = np.asarray(governor_intervened, dtype=np.float64)
        governor_intervened_pct = 100.0 * float(np.mean(gi_arr)) if gi_arr.size else 0.0

    if safety_holds is None:
        safety_hold_pct = 0.0
    else:
        sh_arr = np.asarray(safety_holds, dtype=np.float64)
        safety_hold_pct = 100.0 * float(np.mean(sh_arr)) if sh_arr.size else 0.0

    if actual_speeds_m_s is None:
        avg_speed_m_s = float(progress_m) / float(duration_s) if float(duration_s) > 0.0 else 0.0
    else:
        sp_arr = np.asarray(actual_speeds_m_s, dtype=np.float64)
        avg_speed_m_s = float(np.mean(sp_arr)) if sp_arr.size else 0.0

    mission_pass = bool(
        outcome == "SUCCEEDED"
        and not infeasibility_stop
        and truth_ct_max_m <= float(max_path_deviation_m)
    )

    dm = drive_metrics if drive_metrics is not None else {}

    return {
        "outcome": str(outcome),
        "mission_pass": mission_pass,
        "infeasibility_stop": bool(infeasibility_stop),
        "progress_m": float(progress_m),
        "duration_s": float(duration_s),
        "ep_reward": float(ep_reward),
        "steps": int(t_ct.size),
        "avg_speed_m_s": avg_speed_m_s,
        "speed_scale_mean": speed_scale_mean,
        "requested_alpha_mean": requested_alpha_mean,
        "governor_intervened_pct": governor_intervened_pct,
        "safety_hold_pct": safety_hold_pct,
        "truth_ct_rmse_cm": truth_ct_rmse_cm,
        "truth_ct_p95_cm": truth_ct_p95_cm,
        "truth_ct_max_cm": truth_ct_max_cm,
        "est_ct_rmse_cm": est_ct_rmse_cm,
        "heading_rmse_deg": heading_rmse_deg,
        "ay_rms": float(imu_metrics.get("ay_rms", 0.0)),
        "ay_peak": float(imu_metrics.get("ay_peak", 0.0)),
        "az_rms": float(imu_metrics.get("az_rms", 0.0)),
        "az_peak": float(imu_metrics.get("az_peak", 0.0)),
        "jerk_rms": float(imu_metrics.get("jerk_rms", 0.0)),
        "roll_rate_rms": float(imu_metrics.get("roll_rate_rms", 0.0)),
        "pitch_rate_rms": float(imu_metrics.get("pitch_rate_rms", 0.0)),
        "torque_rms_nm": float(dm.get("torque_rms_nm", float("nan"))),
        "torque_l2_energy": float(dm.get("torque_l2_energy", float("nan"))),
        "slew_pct": float(dm.get("slew_pct", float("nan"))),
        "sat_pct": float(dm.get("sat_pct", float("nan"))),
    }


@dataclass(frozen=True)
class GazeboStepInfo:
    stamp_s: float
    progress_m: float
    truth_ct_m: float
    est_ct_m: float
    heading_err_rad: float
    actual_v_m_s: float
    actual_yaw_rad_s: float
    vertical_accel_m_s2: float
    pitch_rad: float
    pitch_rate_rad_s: float
    roll_rad: float
    roll_rate_rad_s: float
    motor_load_proxy: float
    stalled: bool
    succeeded: bool
    failed: bool
    failure_reason: str | None
    infeasibility_stop: bool
    terminated: bool
    truncated: bool
    reward_step: float
    pred_state: np.ndarray


class NinoAIGazeboEnv:
    def __init__(
        self,
        *,
        envelope: OperatingEnvelope,
        reward_config: RewardConfig | None = None,
        cruise_m_s: float = 0.75,
        route_length_m: float = 11.0,
        max_path_deviation_m: float = 0.20,
        deadline_s: float = 45.0,
        kp_y: float = 2.60,
        kp_yaw: float = 2.20,
        kd_yaw: float = 0.18,
        goal_xy_tolerance_m: float = 0.25,
        goal_yaw_tolerance_rad: float = 0.25,
        effort_drive_config: str | Path | None = None,
        ros_domain_id: int = 139,
        headless: bool = True,
        startup_timeout_s: float = 45.0,
        step_timeout_s: float = 5.0,
        assets_root: str | Path = "/tmp/nino_ai_gazebo_assets",
        windowed_fast_telemetry: bool = False,
    ) -> None:
        self.envelope = envelope
        self.cruise_m_s = float(cruise_m_s)
        self.route_length_m = float(route_length_m)
        self.max_path_deviation_m = float(max_path_deviation_m)
        self.deadline_s = float(deadline_s)
        self.kp_y = float(kp_y)
        self.kp_yaw = float(kp_yaw)
        self.kd_yaw = float(kd_yaw)
        self.goal_xy_tolerance_m = float(goal_xy_tolerance_m)
        if not (0.0 <= self.goal_xy_tolerance_m < self.route_length_m):
            raise ValueError("goal_xy_tolerance_m must lie in [0, route_length_m)")
        if not (is_finite_number(goal_yaw_tolerance_rad) and float(goal_yaw_tolerance_rad) >= 0.0):
            raise ValueError("goal_yaw_tolerance_rad must be finite and >= 0")
        self.goal_yaw_tolerance_rad = float(goal_yaw_tolerance_rad)
        self.ros_domain_id = int(ros_domain_id)
        self.headless = bool(headless)
        self.startup_timeout_s = float(startup_timeout_s)
        self.step_timeout_s = float(step_timeout_s)
        self.assets_root = Path(assets_root)
        self.windowed_fast_telemetry = bool(windowed_fast_telemetry)

        pkg_root = Path(__file__).resolve().parents[1]
        self.effort_drive_config = (
            Path(effort_drive_config).resolve()
            if effort_drive_config is not None
            else (pkg_root / "config" / "effort_drive_matched_075ms.yaml").resolve()
        )
        self.launch_file = (pkg_root / "launch" / "nino_ai_gazebo.launch.py").resolve()

        self.reward_fn = NinoAIReward(
            reward_config
            if reward_config is not None
            else RewardConfig(route_length_m=self.route_length_m, corridor_m=self.max_path_deviation_m)
        )
        self.estimator = CausalCorridorEstimator(
            CorridorEstimatorConfig(
                wheel_radius_l_m=envelope.wheel_radius_l_m,
                wheel_radius_r_m=envelope.wheel_radius_r_m,
                wheel_track_m=envelope.wheel_track_m,
            )
        )
        self.path_follower = NominalPathFollower(
            PathFollowerConfig(
                cruise_m_s=self.cruise_m_s,
                route_length_m=self.route_length_m,
                kp_y=self.kp_y,
                kp_yaw=self.kp_yaw,
                kd_yaw=self.kd_yaw,
            )
        )
        self.imu_tracker = ImuParityTracker(
            cutoff_hz=5.0,
            max_gap_s=envelope.max_step_gap_s,
            jerk_max_gap_s=0.10,
        )
        self._drive_diag_tracker = DriveDiagnosticsTracker(
            wheel_radius=0.5 * (envelope.wheel_radius_l_m + envelope.wheel_radius_r_m),
            sat_limit=_read_effort_drive_sat_limit(self.effort_drive_config, default=2.0),
        )

        self._proc: subprocess.Popen[str] | None = None
        self._log_file: Any = None
        self._context: Any = None
        self._node: Any = None
        self._executor: Any = None
        self._spin_thread: threading.Thread | None = None
        self._spin_stop = threading.Event()
        self._data_lock = threading.Lock()
        self._control_client: Any = None
        self._cmd_pub: Any = None

        self._latest_imu: Any = None
        self._latest_joints: Any = None
        self._latest_scan: Any = None
        self._latest_truth: Any = None
        self._latest_stats: dict[str, Any] | None = None
        self._imu_wall_s: float = 0.0
        self._joint_wall_s: float = 0.0
        self._scan_wall_s: float = 0.0
        self._truth_wall_s: float = 0.0
        self._joint_indices: tuple[int, int] | None = None
        self._scan_seq: int = 0
        self._last_consumed_scan_seq: int = 0

        self._assets: GeneratedWorldAssets | None = None
        self._sync_iterations: int = 100
        self._boundary_sim_s: float = 0.0
        self._boundary_iter: int = 0
        self._episode_start_s: float = 0.0
        self._episode_active: bool = False
        self._truth_ct_max_m: float = 0.0
        self._rew_state: NinoRewardState = self.reward_fn.reset()
        self._prev_requested_alpha: float = 1.0
        self._prev_accepted_v: float = 0.0
        self._prev_accepted_yaw: float = 0.0
        self._stall_elapsed_s: float = 0.0
        self._last_cmd_s: float = 0.0
        self._last_snapshot_stamp_s: float | None = None

    @property
    def drive_tracker(self) -> DriveDiagnosticsTracker:
        return self._drive_diag_tracker

    def __enter__(self) -> NinoAIGazeboEnv:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    @classmethod
    def from_experiment_config(
        cls,
        cfg: NinoAIExperimentConfig,
        **overrides: Any,
    ) -> NinoAIGazeboEnv:
        kwargs: dict[str, Any] = {
            "envelope": cfg.envelope,
            "reward_config": cfg.reward,
            "cruise_m_s": cfg.gazebo.cruise_m_s,
            "route_length_m": cfg.gazebo.route_length_m,
            "max_path_deviation_m": cfg.gazebo.max_path_deviation_m,
            "deadline_s": cfg.gazebo.deadline_s,
            "kp_y": cfg.gazebo.kp_y,
            "kp_yaw": cfg.gazebo.kp_yaw,
            "kd_yaw": cfg.gazebo.kd_yaw,
            "goal_xy_tolerance_m": cfg.gazebo.goal_xy_tolerance_m,
            "effort_drive_config": cfg.gazebo.effort_drive_config,
            "ros_domain_id": cfg.gazebo.ros_domain_id,
            "headless": cfg.gazebo.headless,
            "startup_timeout_s": cfg.gazebo.startup_timeout_s,
            "step_timeout_s": cfg.gazebo.step_timeout_s,
            "windowed_fast_telemetry": cfg.gazebo.windowed_fast_telemetry,
        }
        kwargs.update(overrides)
        return cls(**kwargs)

    def _isolated_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["ROS_DOMAIN_ID"] = str(self.ros_domain_id)
        env["NINO_ROS_DOMAIN_ID"] = str(self.ros_domain_id)
        env["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
        env["GZ_IP"] = "127.0.0.1"
        env["GZ_PARTITION"] = f"nino_ai_{os.getpid()}_{uuid.uuid4().hex[:10]}"
        return env

    def _terminate_process_group(self) -> None:
        if self._proc is None:
            return
        proc = self._proc
        self._proc = None
        if proc.poll() is None:
            try:
                pgid = os.getpgid(proc.pid)
                for sig, wait_s in (
                    (signal.SIGINT, 2.0),
                    (signal.SIGTERM, 2.0),
                    (signal.SIGKILL, 2.0),
                ):
                    if proc.poll() is not None:
                        break
                    os.killpg(pgid, sig)
                    try:
                        proc.wait(timeout=wait_s)
                    except subprocess.TimeoutExpired:
                        continue
            except ProcessLookupError:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

    def close(self) -> None:
        with self._data_lock:
            self._episode_active = False
        self._spin_stop.set()
        if self._spin_thread is not None and self._spin_thread.is_alive():
            self._spin_thread.join(timeout=2.0)
        self._spin_thread = None
        if self._executor is not None:
            try:
                self._executor.shutdown()
            except Exception:
                pass
            self._executor = None
        if self._node is not None:
            try:
                self._node.destroy_node()
            except Exception:
                pass
            self._node = None
        if self._context is not None:
            try:
                self._context.shutdown()
            except Exception:
                pass
            self._context = None
        self._control_client = None
        self._cmd_pub = None
        self._terminate_process_group()

    def _start_ros_session(self, assets: GeneratedWorldAssets, session_dir: Path) -> None:
        import rclpy
        from geometry_msgs.msg import Twist
        from nav_msgs.msg import Odometry
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.node import Node
        from rclpy.parameter import Parameter
        from rclpy.qos import qos_profile_sensor_data
        from ros_gz_interfaces.msg import WorldStatistics
        from ros_gz_interfaces.srv import ControlWorld
        from sensor_msgs.msg import Imu, JointState, LaserScan
        from std_msgs.msg import Float64MultiArray

        env = self._isolated_env()
        session_dir.mkdir(parents=True, exist_ok=True)
        log_path = session_dir / "gazebo_launch.log"
        self._log_file = log_path.open("w", encoding="utf-8")

        launch_cmd = [
            "ros2",
            "launch",
            str(self.launch_file),
            f"world_sdf:={assets.world_sdf}",
            f"world_name:={assets.world_name}",
            f"effort_drive_config:={self.effort_drive_config}",
            f"headless:={'true' if self.headless else 'false'}",
            "contact_lab:=false",
            "terrain_preview:=false",
            "caster_wheel_damping:=0.001",
        ]
        if assets.urdf_xacro is not None:
            launch_cmd.append(f"urdf_file:={assets.urdf_xacro}")

        self._proc = subprocess.Popen(
            launch_cmd,
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

        self._context = rclpy.Context()
        self._context.init(domain_id=self.ros_domain_id)
        node_name = f"nino_ai_gazebo_env_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        self._node = Node(
            node_name,
            context=self._context,
            parameter_overrides=[Parameter("use_sim_time", value=True)],
        )

        def on_imu(msg: Any) -> None:
            with self._data_lock:
                self._latest_imu = msg
                self._imu_wall_s = time.monotonic()
                stamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
                q = msg.orientation
                a = msg.linear_acceleration
                w = msg.angular_velocity
                try:
                    self.imu_tracker.append(
                        stamp,
                        (a.x, a.y, a.z),
                        (q.x, q.y, q.z, q.w),
                        (w.x, w.y, w.z),
                    )
                except ValueError:
                    pass

        def on_joints(msg: Any) -> None:
            with self._data_lock:
                self._latest_joints = msg
                self._joint_wall_s = time.monotonic()
                if self._joint_indices is None and "left_wheel_joint" in msg.name and "right_wheel_joint" in msg.name:
                    self._joint_indices = (
                        msg.name.index("left_wheel_joint"),
                        msg.name.index("right_wheel_joint"),
                    )

        def on_scan(msg: Any) -> None:
            with self._data_lock:
                self._latest_scan = msg
                self._scan_wall_s = time.monotonic()
                self._scan_seq += 1

        def on_truth(msg: Any) -> None:
            with self._data_lock:
                self._latest_truth = msg
                self._truth_wall_s = time.monotonic()
                if self._episode_active:
                    self._truth_ct_max_m = max(
                        self._truth_ct_max_m,
                        abs(float(msg.pose.pose.position.y)),
                    )

        def on_stats(msg: Any) -> None:
            with self._data_lock:
                self._latest_stats = {
                    "paused": bool(msg.paused),
                    "iterations": int(msg.iterations),
                    "sim_s": float(msg.sim_time.sec + msg.sim_time.nanosec * 1e-9),
                }

        def on_drive_diag(msg: Any) -> None:
            labels: list[str] | None = None
            if msg.layout.dim and msg.layout.dim[0].label:
                labels = [part.strip() for part in msg.layout.dim[0].label.split(",")]
            with self._data_lock:
                try:
                    self._drive_diag_tracker.append_from_array(msg.data, labels=labels)
                except ValueError:
                    pass

        self._node.create_subscription(Imu, "/imu/data", on_imu, qos_profile_sensor_data)
        self._node.create_subscription(JointState, "/joint_states", on_joints, qos_profile_sensor_data)
        self._node.create_subscription(LaserScan, "/scan", on_scan, qos_profile_sensor_data)
        self._node.create_subscription(Odometry, "/ground_truth/odom", on_truth, qos_profile_sensor_data)
        self._node.create_subscription(Float64MultiArray, "/nino_drive/diagnostics", on_drive_diag, 100)
        self._node.create_subscription(
            WorldStatistics,
            f"/world/{assets.world_name}/stats",
            on_stats,
            10,
        )
        self._cmd_pub = self._node.create_publisher(Twist, "/cmd_vel", 10)
        self._control_client = self._node.create_client(ControlWorld, f"/world/{assets.world_name}/control")

        self._executor = SingleThreadedExecutor(context=self._context)
        self._executor.add_node(self._node)
        self._spin_stop.clear()
        self._spin_thread = threading.Thread(target=self._spin_loop, daemon=True)
        self._spin_thread.start()

    def _spin_loop(self) -> None:
        while not self._spin_stop.is_set():
            if self._executor is None:
                break
            try:
                self._executor.spin_once(timeout_sec=0.01)
            except Exception:
                if self._spin_stop.is_set():
                    break

    def _wait_until(self, predicate: Any, timeout_s: float, label: str) -> None:
        deadline = time.monotonic() + timeout_s
        while not predicate():
            if self._proc is not None and self._proc.poll() is not None:
                raise RuntimeError(f"Gazebo launch exited prematurely ({self._proc.returncode}) while waiting for {label}")
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out after {timeout_s:.1f}s waiting for {label}")
            time.sleep(0.01)

    def _call_world_control(self, *, pause: bool, multi_step: int = 0) -> None:
        from ros_gz_interfaces.srv import ControlWorld

        req = ControlWorld.Request()
        req.world_control.pause = bool(pause)
        if multi_step > 0:
            req.world_control.multi_step = int(multi_step)
        fut = self._control_client.call_async(req)
        self._wait_until(fut.done, self.step_timeout_s, f"ControlWorld(pause={pause}, multi_step={multi_step})")
        res = fut.result()
        if not res.success:
            raise RuntimeError(f"ControlWorld request failed: pause={pause}, multi_step={multi_step}")

    def _pause_barrier(self, expected_iterations: int | None = None) -> dict[str, Any]:
        def ready() -> bool:
            with self._data_lock:
                st = self._latest_stats
                if st is None or not st["paused"]:
                    return False
                if expected_iterations is not None and st["iterations"] < expected_iterations:
                    return False
                sim_s = st["sim_s"]
            clock_s = self._node.get_clock().now().nanoseconds * 1e-9
            return clock_s >= sim_s - 1e-8

        self._wait_until(ready, self.step_timeout_s, "Gazebo pause barrier")
        with self._data_lock:
            assert self._latest_stats is not None
            stats = dict(self._latest_stats)
        target_s = stats["sim_s"]
        max_lag = min(0.05, self.envelope.max_sensor_age_s * 0.75)

        def feedback_ready() -> bool:
            with self._data_lock:
                imu = self._latest_imu
                js = self._latest_joints
                if imu is None or js is None:
                    return False
                imu_s = float(imu.header.stamp.sec + imu.header.stamp.nanosec * 1e-9)
                js_s = float(js.header.stamp.sec + js.header.stamp.nanosec * 1e-9)
                return imu_s >= target_s - max_lag and js_s >= target_s - max_lag

        try:
            self._wait_until(feedback_ready, min(1.0, self.step_timeout_s), "Gazebo feedback sync")
        except TimeoutError:
            pass
        self._boundary_iter = stats["iterations"]
        self._boundary_sim_s = stats["sim_s"]
        return stats

    def _publish_cmd_vel(self, v_m_s: float, yaw_rad_s: float) -> None:
        from geometry_msgs.msg import Twist

        msg = Twist()
        msg.linear.x = float(v_m_s)
        msg.angular.z = float(yaw_rad_s)
        self._cmd_pub.publish(msg)
        self._last_cmd_s = self._boundary_sim_s

    def _read_wheel_state(self) -> tuple[float, float, float, float]:
        with self._data_lock:
            js = self._latest_joints
            idx = self._joint_indices
        if js is None or idx is None:
            return 0.0, 0.0, 0.0, 0.0
        li, ri = idx
        wl = float(js.velocity[li]) if len(js.velocity) > li else 0.0
        wr = float(js.velocity[ri]) if len(js.velocity) > ri else 0.0
        el = float(js.effort[li]) if len(js.effort) > li else 0.0
        er = float(js.effort[ri]) if len(js.effort) > ri else 0.0
        return wl, wr, el, er

    def _read_truth_pose(self) -> tuple[float, float, float, float, float]:
        with self._data_lock:
            odom = self._latest_truth
        if odom is None:
            return 0.0, 0.0, 0.0, 0.0, 0.0
        p = odom.pose.pose.position
        q = odom.pose.pose.orientation
        tw = odom.twist.twist
        norm = math.sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w)
        yaw = 0.0
        if norm > 1e-6:
            qx, qy, qz, qw = q.x / norm, q.y / norm, q.z / norm, q.w / norm
            yaw = math.atan2(2.0 * (qw * qz + qx * qy), 1.0 - 2.0 * (qy * qy + qz * qz))
        return float(p.x), float(p.y), yaw, float(tw.linear.x), float(tw.angular.z)

    def _build_causal_snapshot(self, *, stamp_s: float) -> SensorSnapshot:
        window_az_peak: float | None = None
        window_sat_frac: float | None = None
        window_torque_asym: float | None = None
        with self._data_lock:
            imu = self._latest_imu
            js = self._latest_joints
            scan = self._latest_scan
            scan_seq = self._scan_seq
            imu_rec = self.imu_tracker.latest
            if self.windowed_fast_telemetry:
                since_s = (
                    self._last_snapshot_stamp_s
                    if self._last_snapshot_stamp_s is not None
                    else float(stamp_s) - self.envelope.control_dt_s
                )
                imu_win = self.imu_tracker.window_summary(since_s, stamp_s)
                drv_win = self.drive_tracker.window_summary(since_s, stamp_s)
                if imu_win["count"] > 0.0:
                    window_az_peak = imu_win["az_peak_m_s2"]
                if drv_win["count"] > 0.0:
                    window_sat_frac = drv_win["sat_frac"]
                    window_torque_asym = drv_win["torque_asym_nm"]
                self._last_snapshot_stamp_s = float(stamp_s)

        wl, wr, el, er = self._read_wheel_state()
        if scan is not None and scan_seq != self._last_consumed_scan_seq:
            roll = imu_rec.roll_rad if imu_rec is not None else 0.0
            pitch = imu_rec.pitch_rad if imu_rec is not None else 0.0
            self.estimator.update_scan(
                scan.ranges,
                scan.angle_min,
                scan.angle_increment,
                range_min=scan.range_min,
                range_max=scan.range_max,
                roll_rad=roll,
                pitch_rad=pitch,
            )
            self._last_consumed_scan_seq = scan_seq

        pose = self.estimator.pose
        elapsed = max(0.0, stamp_s - self._episode_start_s)
        nom_v, nom_yaw = self.path_follower.compute_command(pose, elapsed, self.envelope)

        if imu is not None:
            imu_stamp = float(imu.header.stamp.sec + imu.header.stamp.nanosec * 1e-9)
            gx, gy, gz = float(imu.angular_velocity.x), float(imu.angular_velocity.y), float(imu.angular_velocity.z)
            imu_age = max(0.0, stamp_s - imu_stamp)
            if imu_rec is not None:
                ax, ay, az = imu_rec.filtered_acc
                includes_gravity = False
            else:
                ax, ay, az = (
                    float(imu.linear_acceleration.x),
                    float(imu.linear_acceleration.y),
                    float(imu.linear_acceleration.z),
                )
                includes_gravity = True
        elif imu_rec is not None:
            ax, ay, az = imu_rec.filtered_acc
            gx, gy, gz = imu_rec.gyro_xyz
            imu_age = max(0.0, stamp_s - imu_rec.stamp_s)
            includes_gravity = False
        else:
            ax, ay, az = 0.0, 0.0, GRAVITY_M_S2
            gx, gy, gz = 0.0, 0.0, 0.0
            imu_age = 0.0
            includes_gravity = True

        if js is not None:
            js_stamp = float(js.header.stamp.sec + js.header.stamp.nanosec * 1e-9)
            wheel_age = max(0.0, stamp_s - js_stamp)
        else:
            wheel_age = 0.0

        roll_rad = imu_rec.roll_rad if imu_rec is not None else 0.0
        pitch_rad = imu_rec.pitch_rad if imu_rec is not None else 0.0
        v_wheel = 0.5 * (wl * self.envelope.wheel_radius_l_m + wr * self.envelope.wheel_radius_r_m)
        torque_proxy = 0.5 * (abs(el) + abs(er)) / 12.0
        vel_proxy = min(5.0, abs(self._prev_accepted_v - v_wheel) / max(self.envelope.max_forward_m_s, 1e-6))
        load_proxy = max(torque_proxy, vel_proxy)

        return SensorSnapshot(
            stamp_s=float(stamp_s),
            receipt_s=float(stamp_s + 0.002),
            accel_xyz=(ax, ay, az),
            gyro_xyz=(gx, gy, gz),
            roll_rad=roll_rad,
            pitch_rad=pitch_rad,
            wheel_l_rad_s=wl,
            wheel_r_rad_s=wr,
            nominal_v_m_s=nom_v,
            nominal_yaw_rad_s=nom_yaw,
            prev_requested_alpha=self._prev_requested_alpha,
            prev_accepted_v_m_s=self._prev_accepted_v,
            prev_accepted_yaw_rad_s=self._prev_accepted_yaw,
            imu_age_s=imu_age,
            wheel_age_s=wheel_age,
            command_age_s=max(0.0, stamp_s - self._last_cmd_s),
            motor_load_proxy=float(load_proxy),
            permission=True,
            emergency_stop=False,
            fault=False,
            sensors_fresh=True,
            includes_gravity=includes_gravity,
            window_az_peak_m_s2=window_az_peak,
            window_sat_frac=window_sat_frac,
            window_torque_asym=window_torque_asym,
        )

    def _reset_once(
        self,
        *,
        world_key: str,
        work_dir: Path,
    ) -> SensorSnapshot:
        with self._data_lock:
            self._episode_active = False
            self._truth_ct_max_m = 0.0
        self.close()
        assets = prepare_world_assets(world_key, work_dir / "assets")
        self._assets = assets
        self._sync_iterations = int(round(self.envelope.control_dt_s / assets.physics_dt_s))
        if self._sync_iterations < 1:
            raise ValueError("control_dt_s must be at least one physics step")

        self.imu_tracker.reset()
        self._drive_diag_tracker.reset()
        self._last_snapshot_stamp_s = None
        self.estimator.reset()
        self._rew_state = self.reward_fn.reset()
        self._prev_requested_alpha = 1.0
        self._prev_accepted_v = 0.0
        self._prev_accepted_yaw = 0.0
        self._stall_elapsed_s = 0.0
        self._last_consumed_scan_seq = 0
        self._latest_imu = None
        self._latest_joints = None
        self._latest_scan = None
        self._latest_truth = None
        self._latest_stats = None
        self._joint_indices = None
        self._scan_seq = 0

        self._start_ros_session(assets, work_dir)
        self._wait_until(lambda: self._control_client.service_is_ready(), self.startup_timeout_s, "ControlWorld service")
        self._wait_until(
            lambda: (
                self._latest_imu is not None
                and self._latest_joints is not None
                and self._latest_scan is not None
                and self._latest_truth is not None
                and self._latest_stats is not None
                and self._cmd_pub.get_subscription_count() > 0
                and self._node is not None
                and self._node.count_publishers("/wheel_effort_controller/commands") > 0
            ),
            self.startup_timeout_s,
            "initial Gazebo sensors, stats, and effort_drive subscriber/publisher",
        )

        self._call_world_control(pause=True)
        stats = self._pause_barrier()
        self._publish_cmd_vel(0.0, 0.0)
        self._call_world_control(pause=True, multi_step=50)
        stats = self._pause_barrier(expected_iterations=int(stats["iterations"]) + 50)
        self._episode_start_s = stats["sim_s"]
        self._last_cmd_s = self._episode_start_s
        with self._data_lock:
            self._truth_ct_max_m = 0.0
            self._episode_active = True
        return self._build_causal_snapshot(stamp_s=self._episode_start_s)

    def reset(
        self,
        *,
        world_key: str = "long_hall",
        session_dir: str | Path | None = None,
        max_attempts: int = 2,
    ) -> SensorSnapshot:
        attempts = max(1, int(max_attempts))
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            if session_dir is None:
                work_dir = self.assets_root / f"{world_key}_{uuid.uuid4().hex[:8]}"
            elif attempt == 1:
                work_dir = Path(session_dir)
            else:
                base = Path(session_dir)
                work_dir = base.with_name(f"{base.name}_retry{attempt}")
            try:
                return self._reset_once(world_key=world_key, work_dir=work_dir)
            except (TimeoutError, RuntimeError) as exc:
                last_exc = exc
                self.close()
                if attempt >= attempts:
                    raise
                time.sleep(1.0)
        assert last_exc is not None
        raise last_exc

    def step_world(
        self,
        cmd_exec: tuple[float, float],
        *,
        requested_alpha: float = 1.0,
        safety_safe: bool = True,
    ) -> tuple[SensorSnapshot, GazeboStepInfo]:
        if self._proc is None or self._control_client is None:
            raise RuntimeError("NinoAIGazeboEnv.reset() must be called before step_world()")

        v_cmd = max(0.0, min(self.envelope.max_forward_m_s, float(cmd_exec[0])))
        w_cmd = max(-self.envelope.max_yaw_rad_s, min(self.envelope.max_yaw_rad_s, float(cmd_exec[1])))
        start_s = self._boundary_sim_s
        expected_iter = self._boundary_iter + self._sync_iterations

        self._publish_cmd_vel(v_cmd, w_cmd)
        self._call_world_control(pause=True, multi_step=self._sync_iterations)
        stats = self._pause_barrier(expected_iterations=expected_iter)
        end_s = stats["sim_s"]
        dt_s = max(1e-4, end_s - start_s)

        wl, wr, el, er = self._read_wheel_state()
        with self._data_lock:
            imu_rec = self.imu_tracker.latest
            az_peak_step = self.imu_tracker.window_az_peak(start_s, end_s)
        gz = imu_rec.gyro_xyz[2] if imu_rec is not None else 0.0
        self.estimator.predict(dt_s, wl, wr, gz)

        next_snap = self._build_causal_snapshot(stamp_s=end_s)
        est_pose = self.estimator.pose
        tx, ty, tyaw, tv, tw = self._read_truth_pose()
        with self._data_lock:
            if self._episode_active:
                self._truth_ct_max_m = max(self._truth_ct_max_m, abs(ty))
            truth_ct_max_m = self._truth_ct_max_m

        roll_rad = imu_rec.roll_rad if imu_rec is not None else 0.0
        pitch_rad = imu_rec.pitch_rad if imu_rec is not None else 0.0
        roll_rate = imu_rec.gyro_xyz[0] if imu_rec is not None else 0.0
        pitch_rate = imu_rec.gyro_xyz[1] if imu_rec is not None else 0.0
        max_wheel = max(abs(wl) * self.envelope.wheel_radius_l_m, abs(wr) * self.envelope.wheel_radius_r_m)

        stalled_step = v_cmd >= 0.05 and max_wheel < self.envelope.stall_speed_m_s
        self._stall_elapsed_s = (self._stall_elapsed_s + dt_s) if stalled_step else 0.0

        failure_reason: str | None = None
        if abs(roll_rad) > self.envelope.max_tilt_rad or abs(pitch_rad) > self.envelope.max_tilt_rad:
            failure_reason = "excessive_tilt"
        elif max(abs(ty), truth_ct_max_m) > max(self.max_path_deviation_m * 1.75, 0.35):
            failure_reason = "corridor_departure"
        elif self._stall_elapsed_s >= self.envelope.stall_window_s - 1e-9:
            failure_reason = "prolonged_stall"

        failed = failure_reason is not None
        succeeded = (
            (not failed)
            and math.hypot(tx - self.route_length_m, ty) <= self.goal_xy_tolerance_m
            and abs(_wrap_angle(tyaw)) <= self.goal_yaw_tolerance_rad
        )
        elapsed_s = end_s - self._episode_start_s
        truncated = (not failed) and (not succeeded) and (elapsed_s >= self.deadline_s - 1e-9)
        terminated = failed or succeeded

        rew_res = self.reward_fn.compute(
            self._rew_state,
            RewardStepInput(
                dt_s=dt_s,
                progress_m=tx,
                actual_v_m_s=tv,
                nominal_mission_v_m_s=next_snap.nominal_v_m_s,
                accepted_v_m_s=v_cmd,
                requested_alpha=max(0.0, min(1.0, float(requested_alpha))),
                cross_track_m=ty,
                heading_error_rad=tyaw,
                vertical_accel_m_s2=az_peak_step,
                pitch_rad=pitch_rad,
                pitch_rate_rad_s=pitch_rate,
                roll_rad=roll_rad,
                roll_rate_rad_s=roll_rate,
                motor_load_proxy=next_snap.motor_load_proxy,
                stalled=stalled_step,
                succeeded=succeeded,
                failed=failed,
            ),
        )
        self._rew_state = rew_res.next_state
        self._prev_requested_alpha = float(requested_alpha)
        self._prev_accepted_v = v_cmd
        self._prev_accepted_yaw = w_cmd

        next_feat = extract_physics_features(next_snap, envelope=self.envelope)
        pred_state = NinoAIRuntime._build_pred_state(next_snap, next_feat.raw)
        info = GazeboStepInfo(
            stamp_s=end_s,
            progress_m=tx,
            truth_ct_m=ty,
            est_ct_m=est_pose.y_m,
            heading_err_rad=tyaw,
            actual_v_m_s=tv,
            actual_yaw_rad_s=tw,
            vertical_accel_m_s2=az_peak_step,
            pitch_rad=pitch_rad,
            pitch_rate_rad_s=pitch_rate,
            roll_rad=roll_rad,
            roll_rate_rad_s=roll_rate,
            motor_load_proxy=next_snap.motor_load_proxy,
            stalled=stalled_step,
            succeeded=succeeded,
            failed=failed,
            failure_reason=failure_reason,
            infeasibility_stop=not safety_safe,
            terminated=terminated,
            truncated=truncated,
            reward_step=rew_res.total,
            pred_state=pred_state,
        )
        return next_snap, info

    def _warmup_runtime(self, runtime: NinoAIRuntime, first_snap: SensorSnapshot) -> SensorSnapshot:
        dt = self.envelope.control_dt_s
        req_frames = max(1, runtime.history_buffer.required_frames)

        def _make_warm_snap(t_warm: float, nominal_v_m_s: float) -> SensorSnapshot:
            return SensorSnapshot(
                stamp_s=t_warm,
                receipt_s=t_warm + 0.002,
                accel_xyz=first_snap.accel_xyz,
                gyro_xyz=first_snap.gyro_xyz,
                roll_rad=first_snap.roll_rad,
                pitch_rad=first_snap.pitch_rad,
                wheel_l_rad_s=first_snap.wheel_l_rad_s,
                wheel_r_rad_s=first_snap.wheel_r_rad_s,
                nominal_v_m_s=nominal_v_m_s,
                nominal_yaw_rad_s=0.0,
                prev_requested_alpha=1.0,
                prev_accepted_v_m_s=0.0,
                prev_accepted_yaw_rad_s=0.0,
                imu_age_s=0.005,
                wheel_age_s=0.005,
                command_age_s=0.01,
                motor_load_proxy=0.0,
                permission=True,
                emergency_stop=False,
                fault=False,
                sensors_fresh=True,
                includes_gravity=first_snap.includes_gravity,
            )

        # Pre-reset dry-run through history_ready=True so world_model and sac_policy kernels warm up before step 0.
        runtime.reset()
        jit_v = float(first_snap.nominal_v_m_s) if first_snap.nominal_v_m_s > 0.0 else 0.5
        for i in range(req_frames):
            t_jit = first_snap.stamp_s - dt * (req_frames - i)
            nom_v = jit_v if i == req_frames - 1 else 0.0
            runtime.step(_make_warm_snap(t_jit, nom_v), deterministic=True)

        runtime.reset()
        n_warm = max(0, runtime.history_buffer.required_frames - 1)
        for i in range(n_warm):
            t_warm = first_snap.stamp_s - dt * (n_warm - i)
            runtime.step(_make_warm_snap(t_warm, 0.0), deterministic=True)
        return first_snap

    def collect_episode(
        self,
        runtime: NinoAIRuntime,
        *,
        world_key: str = "long_hall",
        episode_id: str | None = None,
        deterministic: bool = False,
        seed: int = 0,
        session_dir: str | Path | None = None,
        max_attempts: int = 3,
    ) -> tuple[list[ReplayTransition], dict[str, Any]]:
        ep_id = episode_id or f"{runtime.mode.value}_{world_key}_{uuid.uuid4().hex[:6]}"
        attempts = max(1, int(max_attempts))
        max_steps = int(round(self.deadline_s / self.envelope.control_dt_s)) + 5
        static_priv = _world_privileged_static(world_key)
        last_exc: Exception | None = None

        for attempt in range(1, attempts + 1):
            if session_dir is None:
                attempt_session_dir: str | Path | None = None
            elif attempt == 1:
                attempt_session_dir = session_dir
            else:
                base = Path(session_dir)
                attempt_session_dir = base.with_name(f"{base.name}_attempt{attempt}")

            pending: list[dict[str, Any]] = []
            transitions: list[ReplayTransition] = []
            truth_ct: list[float] = []
            est_ct: list[float] = []
            heading_errs: list[float] = []
            speed_scales: list[float] = []
            requested_alphas: list[float] = []
            governor_intervened_flags: list[bool] = []
            safety_hold_flags: list[bool] = []
            actual_speeds: list[float] = []
            step_dts: list[float] = []
            ep_reward = 0.0
            outcome = "TIME_LIMIT"
            infeasible = False
            consecutive_safety_holds = 0
            last_progress = 0.0
            last_duration = 0.0
            last_stamp_s = 0.0
            episode_truth_ct_max_m = 0.0
            last_next_snap: SensorSnapshot | None = None
            imu_m: dict[str, float] = {}
            drive_m: dict[str, float] | None = None
            succeeded_attempt = False

            try:
                snap = self.reset(world_key=world_key, session_dir=attempt_session_dir)
                last_stamp_s = self._episode_start_s
                cur_truth_ct_m = float(self._read_truth_pose()[1])
                snap = self._warmup_runtime(runtime, snap)

                for step_idx in range(max_steps):
                    priv_obs = _build_privileged_obs(static_priv, cur_truth_ct_m, snap)
                    trace = runtime.step(snap, deterministic=deterministic, seed=seed + step_idx)
                    next_snap, info = self.step_world(
                        trace.final_cmd,
                        requested_alpha=trace.requested_alpha,
                        safety_safe=trace.safety_verdict.safe,
                    )
                    last_next_snap = next_snap
                    truth_ct.append(info.truth_ct_m)
                    est_ct.append(info.est_ct_m)
                    heading_errs.append(info.heading_err_rad)
                    step_dts.append(max(1e-4, float(info.stamp_s) - last_stamp_s))
                    if trace.nominal_cmd[0] > 0.10:
                        speed_scales.append(float(trace.final_cmd[0]) / float(trace.nominal_cmd[0]))
                    requested_alphas.append(float(trace.requested_alpha))
                    governor_intervened_flags.append(bool(trace.governor_intervened))
                    safety_hold_flags.append(not bool(trace.safety_verdict.safe))
                    actual_speeds.append(float(info.actual_v_m_s))
                    ep_reward += info.reward_step
                    last_progress = info.progress_m
                    last_stamp_s = info.stamp_s
                    last_duration = info.stamp_s - self._episode_start_s
                    is_warmup_only_hold = (
                        not trace.safety_verdict.safe
                        and tuple(trace.safety_verdict.reasons) == ("history_not_ready",)
                    )
                    if trace.safety_verdict.safe:
                        consecutive_safety_holds = 0
                    elif not is_warmup_only_hold:
                        consecutive_safety_holds += 1
                    safety_hold_abort = consecutive_safety_holds >= 12
                    if safety_hold_abort:
                        infeasible = True

                    if trace.policy_obs is not None:
                        if pending:
                            prev = pending[-1]
                            tr_built = runtime.build_replay_transition(
                                episode_id=ep_id,
                                step_index=prev["step_index"],
                                trace=prev["trace"],
                                next_obs=trace.policy_obs,
                                next_pred_state=prev["next_pred_state"],
                                reward=prev["reward"],
                                terminated=prev["terminated"],
                                truncated=prev["truncated"],
                                stalled=prev["stalled"],
                            )
                            transitions.append(
                                replace(
                                    tr_built,
                                    privileged_obs=prev["privileged_obs"],
                                    next_privileged_obs=priv_obs,
                                )
                            )
                        pending.append(
                            {
                                "step_index": step_idx,
                                "trace": trace,
                                "next_pred_state": info.pred_state,
                                "reward": info.reward_step,
                                "terminated": info.terminated or safety_hold_abort,
                                "truncated": False if safety_hold_abort else info.truncated,
                                "stalled": info.stalled,
                                "privileged_obs": priv_obs,
                            }
                        )

                    snap = next_snap
                    cur_truth_ct_m = float(info.truth_ct_m)
                    if safety_hold_abort:
                        outcome = "FAILED"
                        break
                    if info.succeeded:
                        outcome = "SUCCEEDED"
                        break
                    if info.failed:
                        outcome = "FAILED"
                        break
                    if info.truncated:
                        outcome = "TIME_LIMIT"
                        break

                if pending:
                    last_item = pending[-1]
                    if last_next_snap is not None and last_next_snap.is_finite():
                        final_obs = runtime.encode_post_step_obs(last_next_snap)
                    else:
                        final_obs = last_item["trace"].policy_obs
                    tr_built = runtime.build_replay_transition(
                        episode_id=ep_id,
                        step_index=last_item["step_index"],
                        trace=last_item["trace"],
                        next_obs=final_obs,
                        next_pred_state=last_item["next_pred_state"],
                        reward=last_item["reward"],
                        terminated=last_item["terminated"],
                        truncated=last_item["truncated"],
                        stalled=last_item["stalled"],
                    )
                    transitions.append(
                        replace(
                            tr_built,
                            privileged_obs=last_item["privileged_obs"],
                            next_privileged_obs=last_item["privileged_obs"],
                        )
                    )

                with self._data_lock:
                    self._episode_active = False
                    episode_truth_ct_max_m = self._truth_ct_max_m
                    imu_m = self.imu_tracker.metrics(
                        start_s=self._episode_start_s,
                        end_s=last_stamp_s,
                    )
                    drive_m = self._drive_diag_tracker.compute_metrics(
                        start_sim_s=self._episode_start_s,
                        end_sim_s=last_stamp_s,
                    )
                succeeded_attempt = True
            except (TimeoutError, RuntimeError) as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise
            finally:
                self.close()

            if succeeded_attempt:
                break
            time.sleep(1.0)
        else:
            assert last_exc is not None
            raise last_exc

        metrics = compute_episode_metrics(
            truth_ct_m=truth_ct,
            est_ct_m=est_ct,
            heading_err_rad=heading_errs,
            imu_metrics=imu_m,
            outcome=outcome,
            progress_m=last_progress,
            duration_s=last_duration,
            ep_reward=ep_reward,
            max_path_deviation_m=self.max_path_deviation_m,
            infeasibility_stop=infeasible,
            speed_scales=speed_scales,
            requested_alphas=requested_alphas,
            governor_intervened=governor_intervened_flags,
            safety_holds=safety_hold_flags,
            actual_speeds_m_s=actual_speeds,
            truth_ct_max_m_override=episode_truth_ct_max_m,
            step_dts_s=step_dts,
            drive_metrics=drive_m,
        )
        metrics["world_key"] = world_key
        metrics["episode_id"] = ep_id
        return transitions, metrics

    def evaluate_episode(
        self,
        runtime: NinoAIRuntime,
        *,
        world_key: str = "long_hall",
        seed: int = 0,
        session_dir: str | Path | None = None,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        _, metrics = self.collect_episode(
            runtime,
            world_key=world_key,
            deterministic=True,
            seed=seed,
            session_dir=session_dir,
            max_attempts=max_attempts,
        )
        return metrics


__all__ = [
    "CausalCorridorEstimator",
    "CorridorEstimatorConfig",
    "CorridorPoseEstimate",
    "DRIVE_DIAG_FALLBACK_INDICES",
    "DRIVE_DIAG_FIELD_NAMES",
    "DriveDiagnosticsSample",
    "DriveDiagnosticsTracker",
    "GazeboStepInfo",
    "ImuParityTracker",
    "ImuSampleRecord",
    "NinoAIGazeboEnv",
    "NominalPathFollower",
    "PathFollowerConfig",
    "compute_episode_metrics",
    "weighted_quantile",
]
