from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any, Mapping

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from nino_control.governor_core import vertical_acceleration

from .contracts import (
    FEATURE_DIM,
    FEATURE_NAMES,
    FEATURE_SCALES,
    FEATURE_UNITS,
    HistoryBatch,
    OperatingEnvelope,
    PhysicsFeatureVector,
    SensorSnapshot,
)

GRAVITY_M_S2 = 9.80665
CLIP_LIMIT = 5.0
ASYMMETRY_EPS_M_S = 0.05


def _linear_accel_body(
    accel_xyz: tuple[float, float, float],
    roll_rad: float,
    pitch_rad: float,
    includes_gravity: bool,
) -> tuple[float, float, float]:
    ax, ay, az = accel_xyz
    if not includes_gravity:
        return (ax, ay, az)
    # Match nino_control.governor_core.vertical_acceleration gravity projection sign convention.
    gx = -GRAVITY_M_S2 * math.sin(pitch_rad)
    gy = GRAVITY_M_S2 * math.cos(pitch_rad) * math.sin(roll_rad)
    gz = GRAVITY_M_S2 * math.cos(pitch_rad) * math.cos(roll_rad)
    return (ax - gx, ay - gy, az - gz)


def _coerce_snapshot(snapshot: SensorSnapshot | Mapping[str, Any]) -> SensorSnapshot:
    if isinstance(snapshot, SensorSnapshot):
        return snapshot
    if isinstance(snapshot, Mapping):
        return SensorSnapshot.from_dict(snapshot)
    raise ValueError("snapshot must be a SensorSnapshot or mapping")


def extract_physics_features(
    snapshot: SensorSnapshot | Mapping[str, Any],
    prev_snapshot: SensorSnapshot | Mapping[str, Any] | None = None,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> PhysicsFeatureVector:
    snap = _coerce_snapshot(snapshot)
    if not snap.is_finite():
        raise ValueError("SensorSnapshot contains non-finite values")
    if not snap.has_nonnegative_ages():
        raise ValueError("Sensor ages must be finite and non-negative")

    prev: SensorSnapshot | None = None
    if prev_snapshot is not None:
        prev = _coerce_snapshot(prev_snapshot)
        if not prev.is_finite():
            raise ValueError("Previous SensorSnapshot contains non-finite values")

    v_l = snap.wheel_l_rad_s * envelope.wheel_radius_l_m
    v_r = snap.wheel_r_rad_s * envelope.wheel_radius_r_m
    v_wheel = 0.5 * (v_l + v_r)
    yaw_wheel = (v_r - v_l) / envelope.wheel_track_m
    yaw_consistency = yaw_wheel - snap.gyro_xyz[2]
    wheel_asymmetry = (v_r - v_l) / (abs(v_r) + abs(v_l) + ASYMMETRY_EPS_M_S)

    v_accel = vertical_acceleration(
        snap.accel_xyz,
        snap.roll_rad,
        snap.pitch_rad,
        includes_gravity=snap.includes_gravity,
    )
    if snap.window_az_peak_m_s2 is not None and abs(snap.window_az_peak_m_s2) > abs(v_accel):
        v_accel = float(snap.window_az_peak_m_s2)
    lin_ax, lin_ay, lin_az = _linear_accel_body(
        snap.accel_xyz,
        snap.roll_rad,
        snap.pitch_rad,
        snap.includes_gravity,
    )
    accel_rms = math.sqrt((lin_ax * lin_ax + lin_ay * lin_ay + lin_az * lin_az) / 3.0)
    gx, gy, gz = snap.gyro_xyz
    gyro_rms = math.sqrt((gx * gx + gy * gy + gz * gz) / 3.0)

    vertical_jerk = 0.0
    if prev is not None:
        dt = snap.stamp_s - prev.stamp_s
        if 0.0 < dt <= envelope.max_step_gap_s:
            prev_v_accel = vertical_acceleration(
                prev.accel_xyz,
                prev.roll_rad,
                prev.pitch_rad,
                includes_gravity=prev.includes_gravity,
            )
            if prev.window_az_peak_m_s2 is not None and abs(prev.window_az_peak_m_s2) > abs(prev_v_accel):
                prev_v_accel = float(prev.window_az_peak_m_s2)
            vertical_jerk = (v_accel - prev_v_accel) / dt

    cmd_vel_residual = snap.prev_accepted_v_m_s - v_wheel
    load_val = float(snap.motor_load_proxy)
    if snap.window_sat_frac is not None:
        load_val = max(load_val, float(snap.window_sat_frac))
    if snap.window_torque_asym is not None:
        load_val = max(load_val, min(5.0, float(snap.window_torque_asym) / 2.0))

    raw = (
        v_wheel,
        yaw_wheel,
        yaw_consistency,
        wheel_asymmetry,
        v_accel,
        accel_rms,
        gyro_rms,
        vertical_jerk,
        gx,
        gy,
        cmd_vel_residual,
        load_val,
        snap.nominal_v_m_s,
        snap.nominal_yaw_rad_s,
        snap.prev_requested_alpha,
        snap.prev_accepted_v_m_s,
        snap.imu_age_s,
        snap.wheel_age_s,
    )
    normalized = tuple(
        max(-CLIP_LIMIT, min(CLIP_LIMIT, val / FEATURE_SCALES[name]))
        for name, val in zip(FEATURE_NAMES, raw)
    )
    return PhysicsFeatureVector(
        stamp_s=float(snap.stamp_s),
        raw=raw,
        normalized=normalized,
        names=FEATURE_NAMES,
    )


def extract_physics_features_from_dict(
    data: Mapping[str, Any],
    prev_data: SensorSnapshot | Mapping[str, Any] | None = None,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> PhysicsFeatureVector:
    return extract_physics_features(
        SensorSnapshot.from_dict(data),
        prev_snapshot=prev_data,
        envelope=envelope,
    )


class CausalHistoryBuffer:
    def __init__(
        self,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        *,
        medium_len: int = 10,
        multi_timescale: bool = False,
        fast_len: int = 10,
        slow_len: int = 6,
        slow_stride: int = 2,
    ) -> None:
        if medium_len < 1 or fast_len < 1 or slow_len < 1 or slow_stride < 1:
            raise ValueError("History lengths and stride must be positive integers")
        self.envelope = envelope
        self.medium_len = int(medium_len)
        self.multi_timescale = bool(multi_timescale)
        self.fast_len = int(fast_len)
        self.slow_len = int(slow_len)
        self.slow_stride = int(slow_stride)
        self._capacity = (
            max(self.medium_len, self.fast_len, self.slow_len * self.slow_stride)
            if self.multi_timescale
            else self.medium_len
        )
        self._frames: deque[np.ndarray] = deque(maxlen=self._capacity)
        self._last_snapshot: SensorSnapshot | None = None
        self._last_stamp_s: float | None = None
        self._real_frames: int = 0

    @property
    def required_frames(self) -> int:
        return self._capacity

    @property
    def real_frames(self) -> int:
        return self._real_frames

    @property
    def ready(self) -> bool:
        return self._real_frames >= self.required_frames

    def reset(self, reason: str | None = None) -> HistoryBatch:
        self._frames.clear()
        self._last_snapshot = None
        self._last_stamp_s = None
        self._real_frames = 0
        return self._build_batch(reset_reason=reason)

    def push(self, snapshot: SensorSnapshot | Mapping[str, Any]) -> HistoryBatch:
        try:
            snap = _coerce_snapshot(snapshot)
        except ValueError:
            return self.reset(reason="invalid_sensor")

        if not snap.is_finite() or not snap.has_nonnegative_ages():
            return self.reset(reason="invalid_sensor")

        if (
            not snap.sensors_fresh
            or max(snap.imu_age_s, snap.wheel_age_s) > self.envelope.max_sensor_age_s
            or snap.command_age_s > self.envelope.max_command_age_s
        ):
            return self.reset(reason="stale_sensor")

        if self._last_stamp_s is not None:
            dt = snap.stamp_s - self._last_stamp_s
            if dt == 0.0:
                return self.reset(reason="duplicate_timestamp")
            if dt < 0.0:
                return self.reset(reason="reversed_timestamp")
            if dt > self.envelope.max_step_gap_s:
                return self.reset(reason="timestamp_gap")

        try:
            feat = extract_physics_features(snap, self._last_snapshot, self.envelope)
        except ValueError:
            return self.reset(reason="invalid_sensor")

        self._frames.append(np.asarray(feat.normalized, dtype=np.float32))
        self._last_snapshot = snap
        self._last_stamp_s = float(snap.stamp_s)
        self._real_frames += 1
        return self._build_batch(reset_reason=None)

    def snapshot_batch(self) -> HistoryBatch:
        return self._build_batch(reset_reason=None)

    def _window(self, length: int) -> np.ndarray:
        out = np.zeros((length, FEATURE_DIM), dtype=np.float32)
        if not self._frames:
            return out
        available = list(self._frames)[-length:]
        out[length - len(available) :] = np.stack(available, axis=0)
        return out

    def _slow_window(self) -> np.ndarray:
        span = self.slow_len * self.slow_stride
        raw_span = self._window(span)
        reshaped = raw_span.reshape(self.slow_len, self.slow_stride, FEATURE_DIM)
        return reshaped.mean(axis=1).astype(np.float32)

    def _build_batch(self, *, reset_reason: str | None) -> HistoryBatch:
        medium = self._window(self.medium_len)
        if self.multi_timescale:
            fast = self._window(self.fast_len)
            slow = self._slow_window()
        else:
            fast = None
            slow = None
        return HistoryBatch(
            ready=self.ready,
            real_frames=self._real_frames,
            last_stamp_s=self._last_stamp_s,
            medium=medium,
            fast=fast,
            slow=slow,
            reset_reason=reset_reason,
        )


class GRUTemporalEncoder(nn.Module):
    def __init__(
        self,
        feature_dim: int = FEATURE_DIM,
        hidden_dim: int = 64,
        latent_dim: int = 32,
        num_layers: int = 1,
    ) -> None:
        super().__init__()
        self.feature_dim = int(feature_dim)
        self.hidden_dim = int(hidden_dim)
        self.latent_dim = int(latent_dim)
        self.num_layers = int(num_layers)

        self.input_proj = nn.Sequential(
            nn.Linear(self.feature_dim, self.hidden_dim),
            nn.LayerNorm(self.hidden_dim),
            nn.SiLU(),
        )
        self.gru = nn.GRU(
            self.hidden_dim,
            self.hidden_dim,
            num_layers=self.num_layers,
            batch_first=True,
        )
        self.out_proj = nn.Sequential(
            nn.Linear(self.hidden_dim, self.latent_dim),
            nn.LayerNorm(self.latent_dim),
        )

    def reset_state(
        self,
        batch_size: int = 1,
        *,
        device: torch.device | None = None,
        dtype: torch.dtype | None = None,
    ) -> torch.Tensor:
        ref = next(self.parameters())
        dev = ref.device if device is None else device
        dt = ref.dtype if dtype is None else dtype
        return torch.zeros((self.num_layers, batch_size, self.hidden_dim), device=dev, dtype=dt)

    def forward(
        self,
        x: torch.Tensor,
        hidden: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        if x.ndim == 2:
            seq = x.unsqueeze(1)
        elif x.ndim == 3:
            seq = x
        else:
            raise ValueError(f"Expected 2D (B, F) or 3D (B, T, F) tensor, got shape {tuple(x.shape)}")

        if hidden is None:
            hidden = self.reset_state(seq.shape[0], device=seq.device, dtype=seq.dtype)

        projected = self.input_proj(seq)
        out, next_hidden = self.gru(projected, hidden)
        latent = self.out_proj(out[:, -1, :])
        return latent, next_hidden


class _CausalConv1dBlock(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: int, dilation: int) -> None:
        super().__init__()
        self.pad = (kernel_size - 1) * dilation
        self.conv = nn.Conv1d(
            in_channels,
            out_channels,
            kernel_size=kernel_size,
            dilation=dilation,
        )
        self.norm = nn.LayerNorm(out_channels)
        self.act = nn.SiLU()

    def forward(self, x_bct: torch.Tensor) -> torch.Tensor:
        padded = F.pad(x_bct, (self.pad, 0))
        y = self.conv(padded)
        y = self.norm(y.transpose(1, 2)).transpose(1, 2)
        return self.act(y)


@dataclass(frozen=True)
class MultiTimescaleHidden:
    medium: torch.Tensor
    slow: torch.Tensor
    fast_window: torch.Tensor | None = None


class MultiTimescaleEncoder(nn.Module):
    def __init__(
        self,
        feature_dim: int = FEATURE_DIM,
        fast_dim: int = 32,
        medium_dim: int = 48,
        slow_dim: int = 32,
        latent_dim: int = 32,
        kernel_size: int = 3,
        slow_stride: int = 2,
    ) -> None:
        super().__init__()
        self.feature_dim = int(feature_dim)
        self.fast_dim = int(fast_dim)
        self.medium_dim = int(medium_dim)
        self.slow_dim = int(slow_dim)
        self.latent_dim = int(latent_dim)
        self.kernel_size = int(kernel_size)
        self.slow_stride = int(slow_stride)
        self.fast_receptive_field = 1 + (self.kernel_size - 1) * (1 + 2)

        self.fast_block_1 = _CausalConv1dBlock(self.feature_dim, self.fast_dim, self.kernel_size, dilation=1)
        self.fast_block_2 = _CausalConv1dBlock(self.fast_dim, self.fast_dim, self.kernel_size, dilation=2)
        self.medium_gru = nn.GRU(self.feature_dim, self.medium_dim, batch_first=True)
        self.slow_gru = nn.GRU(self.feature_dim, self.slow_dim, batch_first=True)

        fused_dim = self.fast_dim + self.medium_dim + self.slow_dim
        self.fusion = nn.Sequential(
            nn.Linear(fused_dim, self.latent_dim * 2),
            nn.LayerNorm(self.latent_dim * 2),
            nn.SiLU(),
            nn.Linear(self.latent_dim * 2, self.latent_dim),
            nn.LayerNorm(self.latent_dim),
        )

    def reset_state(
        self,
        batch_size: int = 1,
        *,
        device: torch.device | None = None,
        dtype: torch.dtype | None = None,
    ) -> MultiTimescaleHidden:
        ref = next(self.parameters())
        dev = ref.device if device is None else device
        dt = ref.dtype if dtype is None else dtype
        return MultiTimescaleHidden(
            medium=torch.zeros((1, batch_size, self.medium_dim), device=dev, dtype=dt),
            slow=torch.zeros((1, batch_size, self.slow_dim), device=dev, dtype=dt),
            fast_window=None,
        )

    def fast_sequence_features(self, fast_seq: torch.Tensor) -> torch.Tensor:
        x_bct = fast_seq.transpose(1, 2)
        y = self.fast_block_2(self.fast_block_1(x_bct))
        return y.transpose(1, 2)

    def _causal_pool(self, seq: torch.Tensor) -> torch.Tensor:
        t_len = seq.shape[1]
        if t_len < self.slow_stride:
            return seq
        usable = (t_len // self.slow_stride) * self.slow_stride
        trimmed = seq[:, t_len - usable :, :]
        return trimmed.reshape(seq.shape[0], usable // self.slow_stride, self.slow_stride, seq.shape[2]).mean(dim=2)

    def forward(
        self,
        medium_seq: torch.Tensor,
        *,
        fast_seq: torch.Tensor | None = None,
        slow_seq: torch.Tensor | None = None,
        hidden: MultiTimescaleHidden | None = None,
    ) -> tuple[torch.Tensor, MultiTimescaleHidden]:
        single_step = medium_seq.ndim == 2
        if single_step:
            med_in = medium_seq.unsqueeze(1)
        elif medium_seq.ndim == 3:
            med_in = medium_seq
        else:
            raise ValueError(f"Expected 2D (B, F) or 3D (B, T, F) tensor, got shape {tuple(medium_seq.shape)}")

        batch_size = med_in.shape[0]
        if hidden is None:
            hidden = self.reset_state(batch_size, device=med_in.device, dtype=med_in.dtype)

        if fast_seq is not None:
            fast_in = fast_seq.unsqueeze(1) if fast_seq.ndim == 2 else fast_seq
        elif single_step:
            if hidden.fast_window is None:
                fast_in = med_in
            else:
                fast_in = torch.cat([hidden.fast_window, med_in], dim=1)[:, -self.fast_receptive_field :, :]
        else:
            fast_in = med_in

        if slow_seq is not None:
            slow_in = slow_seq.unsqueeze(1) if slow_seq.ndim == 2 else slow_seq
        elif single_step:
            slow_in = med_in
        else:
            slow_in = self._causal_pool(med_in)

        fast_feat = self.fast_sequence_features(fast_in)[:, -1, :]
        med_out, next_med_h = self.medium_gru(med_in, hidden.medium)
        slow_out, next_slow_h = self.slow_gru(slow_in, hidden.slow)

        latent = self.fusion(torch.cat([fast_feat, med_out[:, -1, :], slow_out[:, -1, :]], dim=-1))
        next_fast_win = fast_in[:, -self.fast_receptive_field :, :].detach()
        return latent, MultiTimescaleHidden(medium=next_med_h, slow=next_slow_h, fast_window=next_fast_win)

    def encode_history_batch(
        self,
        batch: HistoryBatch,
        *,
        device: torch.device | None = None,
    ) -> torch.Tensor:
        ref = next(self.parameters())
        dev = ref.device if device is None else device
        med = torch.as_tensor(np.array(batch.medium, copy=True), dtype=ref.dtype, device=dev).unsqueeze(0)
        fast = (
            torch.as_tensor(np.array(batch.fast, copy=True), dtype=ref.dtype, device=dev).unsqueeze(0)
            if batch.fast is not None
            else None
        )
        slow = (
            torch.as_tensor(np.array(batch.slow, copy=True), dtype=ref.dtype, device=dev).unsqueeze(0)
            if batch.slow is not None
            else None
        )
        latent, _ = self.forward(med, fast_seq=fast, slow_seq=slow)
        return latent.squeeze(0)


__all__ = [
    "CLIP_LIMIT",
    "CausalHistoryBuffer",
    "FEATURE_DIM",
    "FEATURE_NAMES",
    "FEATURE_SCALES",
    "FEATURE_UNITS",
    "GRAVITY_M_S2",
    "GRUTemporalEncoder",
    "MultiTimescaleEncoder",
    "MultiTimescaleHidden",
    "extract_physics_features",
    "extract_physics_features_from_dict",
]
