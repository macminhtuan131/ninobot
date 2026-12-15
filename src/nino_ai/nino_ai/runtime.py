from __future__ import annotations

import copy
from dataclasses import dataclass
from enum import Enum
import math
import time
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import torch

from nino_control.governor_core import GovernorFrame, GovernorSettings, ReactiveGovernor
from nino_rl.recovery_v4_contract import (
    Health,
    ProjectionState,
    SlowdownSettings,
    project_slowdown,
)

from .contracts import (
    FEATURE_DIM,
    FEATURE_NAMES,
    PRED_STATE_DIM,
    GovernorDecision,
    HistoryBatch,
    OperatingEnvelope,
    ReplayTransition,
    SafetyVerdict,
    SensorSnapshot,
    apply_yaw_residual,
    is_finite_number,
)
from .governor import (
    GovernorConfig,
    PredictiveReferenceGovernor,
    ProjectionPreviewAdapter,
)
from .history import (
    CausalHistoryBuffer,
    GRUTemporalEncoder,
    MultiTimescaleEncoder,
    MultiTimescaleHidden,
    extract_physics_features,
)
from .learning import (
    RecurrentSAC,
    accepted_cmd_to_action,
    accepted_cmd_to_controls_action,
    action_to_alpha,
    action_to_controls,
    alpha_to_action,
    controls_to_action,
)
from .safety import SafetySupervisor
from .world_model import NinoWorldEnsemble

_IDX_V_WHEEL = FEATURE_NAMES.index("v_wheel_m_s")
_IDX_V_ACCEL = FEATURE_NAMES.index("vertical_accel_m_s2")
_IDX_MOTOR_LOAD = FEATURE_NAMES.index("motor_load_proxy")

_ALLOWED_V4V5_SOURCES = frozenset({"imu", "wheel", "baseline", "final", "status"})
_REQUIRED_V4V5_VIEW_KEYS = frozenset(
    {
        "features",
        "baseline",
        "stamp_s",
        "permission",
        "sensors_fresh",
        "fault",
        "emergency_stop",
        "command_age_s",
    }
)
_REQUIRED_V4V5_FEATURE_KEYS = frozenset(
    {
        "wheel_l_rad_s",
        "wheel_r_rad_s",
        "gyro_x_rad_s",
        "gyro_y_rad_s",
        "gyro_z_rad_s",
        "accel_x_m_s2",
        "accel_y_m_s2",
        "accel_z_m_s2",
        "imu_age_s",
        "wheel_age_s",
    }
)


class ControllerMode(str, Enum):
    CLASSICAL = "B0"
    REACTIVE_GOVERNOR = "B1"
    RECURRENT_SAC = "B4"
    PREDICTIVE_GOVERNOR = "B6"
    RMBRL_RG = "B8"


@dataclass(frozen=True)
class RuntimeStepTrace:
    stamp_s: float
    mode: ControllerMode
    history_ready: bool
    nominal_cmd: tuple[float, float]
    rl_requested_alpha: float | None
    governor_decision: GovernorDecision | None
    projected_cmd: tuple[float, float]
    safety_verdict: SafetyVerdict
    final_cmd: tuple[float, float]
    inference_ms: float
    epistemic_uncertainty: float
    fallback_used: bool
    requested_alpha: float = 1.0
    projection_reason: str = "projected"
    governor_intervened: bool = False
    projection_state: Mapping[str, Any] | None = None
    policy_obs: np.ndarray | None = None
    latent_z: np.ndarray | None = None
    pred_state: np.ndarray | None = None
    features_norm: np.ndarray | None = None
    rl_requested_yaw_residual_rad_s: float | None = None
    requested_yaw_residual_rad_s: float = 0.0

    def __post_init__(self) -> None:
        if self.projection_state is not None:
            object.__setattr__(self, "projection_state", MappingProxyType(dict(self.projection_state)))
        for arr_name in ("policy_obs", "latent_z", "pred_state", "features_norm"):
            val = getattr(self, arr_name)
            if val is not None:
                ro = np.array(val, dtype=np.float32, copy=True)
                ro.setflags(write=False)
                object.__setattr__(self, arr_name, ro)


class V4V5SnapshotBridge:
    def __init__(self, envelope: OperatingEnvelope = OperatingEnvelope()) -> None:
        self.envelope = envelope

    def to_snapshot(
        self,
        view: Mapping[str, Any],
        *,
        roll_rad: float = 0.0,
        pitch_rad: float = 0.0,
        prev_requested_alpha: float = 1.0,
        motor_load_proxy: float | None = None,
        includes_gravity: bool = True,
    ) -> SensorSnapshot:
        if not isinstance(view, Mapping):
            raise ValueError("v4/v5 view must be a mapping")
        missing_view = _REQUIRED_V4V5_VIEW_KEYS - set(view.keys())
        if missing_view:
            raise ValueError(f"Missing required v4/v5 view fields: {sorted(missing_view)}")

        source_samples = view.get("source_samples")
        if source_samples is not None:
            if not isinstance(source_samples, Mapping):
                raise ValueError("source_samples must be a mapping when provided")
            extra_sources = set(source_samples.keys()) - _ALLOWED_V4V5_SOURCES
            if extra_sources:
                raise ValueError(f"Privileged v4/v5 source channels rejected: {sorted(extra_sources)}")

        for flag in ("permission", "sensors_fresh", "fault", "emergency_stop"):
            if type(view[flag]) is not bool:
                raise ValueError(f"view['{flag}'] must be a boolean")

        features = view["features"]
        if not isinstance(features, Mapping):
            raise ValueError("view['features'] must be a mapping")
        missing_feat = _REQUIRED_V4V5_FEATURE_KEYS - set(features.keys())
        if missing_feat:
            raise ValueError(f"Missing required v4/v5 feature fields: {sorted(missing_feat)}")

        baseline = view["baseline"]
        if not isinstance(baseline, (tuple, list)) or len(baseline) != 2:
            raise ValueError("view['baseline'] must be a 2-element sequence")

        stamp_s = float(view["stamp_s"])
        receipt_s = float(view.get("receipt_s", stamp_s))
        wheel_l = float(features["wheel_l_rad_s"])
        wheel_r = float(features["wheel_r_rad_s"])
        last_final_v = float(features.get("last_final_v_m_s", 0.0))
        last_final_yaw = float(features.get("last_final_yaw_rad_s", 0.0))

        if motor_load_proxy is None:
            v_wheel = 0.5 * (wheel_l * self.envelope.wheel_radius_l_m + wheel_r * self.envelope.wheel_radius_r_m)
            residual = abs(last_final_v - v_wheel)
            load_val = min(5.0, residual / max(self.envelope.max_forward_m_s, 1e-6))
        else:
            load_val = float(motor_load_proxy)

        return SensorSnapshot(
            stamp_s=stamp_s,
            receipt_s=receipt_s,
            accel_xyz=(
                float(features["accel_x_m_s2"]),
                float(features["accel_y_m_s2"]),
                float(features["accel_z_m_s2"]),
            ),
            gyro_xyz=(
                float(features["gyro_x_rad_s"]),
                float(features["gyro_y_rad_s"]),
                float(features["gyro_z_rad_s"]),
            ),
            roll_rad=float(roll_rad),
            pitch_rad=float(pitch_rad),
            wheel_l_rad_s=wheel_l,
            wheel_r_rad_s=wheel_r,
            nominal_v_m_s=float(baseline[0]),
            nominal_yaw_rad_s=float(baseline[1]),
            prev_requested_alpha=float(prev_requested_alpha),
            prev_accepted_v_m_s=last_final_v,
            prev_accepted_yaw_rad_s=last_final_yaw,
            imu_age_s=float(features["imu_age_s"]),
            wheel_age_s=float(features["wheel_age_s"]),
            command_age_s=float(view["command_age_s"]),
            motor_load_proxy=load_val,
            permission=view["permission"],
            emergency_stop=view["emergency_stop"],
            fault=view["fault"],
            sensors_fresh=view["sensors_fresh"],
            includes_gravity=bool(includes_gravity),
        )


class _FailingWorldModel:
    def rollout(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("Injected world-model failure")


class NinoAIRuntime:
    def __init__(
        self,
        *,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        mode: ControllerMode = ControllerMode.RMBRL_RG,
        history_buffer: CausalHistoryBuffer | None = None,
        temporal_encoder: GRUTemporalEncoder | MultiTimescaleEncoder | None = None,
        world_model: NinoWorldEnsemble | None = None,
        governor: PredictiveReferenceGovernor | None = None,
        reactive_governor: ReactiveGovernor | None = None,
        sac_policy: RecurrentSAC | None = None,
        safety: SafetySupervisor | None = None,
        slowdown_settings: SlowdownSettings | None = None,
        governor_config: GovernorConfig | None = None,
        alpha_schedule: Callable[[int, SensorSnapshot], float] | None = None,
        yaw_residual_schedule: Callable[[int, SensorSnapshot], float] | None = None,
        action_dim: int | None = None,
    ) -> None:
        self.envelope = envelope
        self.mode = mode if isinstance(mode, ControllerMode) else ControllerMode(mode)
        self.history_buffer = (
            history_buffer if history_buffer is not None else CausalHistoryBuffer(envelope, medium_len=5)
        )
        self.temporal_encoder: GRUTemporalEncoder | MultiTimescaleEncoder = (
            temporal_encoder
            if temporal_encoder is not None
            else GRUTemporalEncoder(feature_dim=FEATURE_DIM, hidden_dim=64, latent_dim=32)
        )
        self.slowdown_settings = (
            slowdown_settings
            if slowdown_settings is not None
            else envelope.to_slowdown_settings(history_frames=self.history_buffer.required_frames)
        )
        self.preview_adapter = ProjectionPreviewAdapter(envelope, settings=self.slowdown_settings)

        if governor is not None:
            self.governor: PredictiveReferenceGovernor | None = governor
            self.world_model: NinoWorldEnsemble | None = (
                world_model if world_model is not None else governor.world_model
            )
        elif world_model is not None:
            self.world_model = world_model
            self.governor = PredictiveReferenceGovernor(
                world_model,
                envelope=envelope,
                config=governor_config if governor_config is not None else GovernorConfig(),
                preview_adapter=self.preview_adapter,
            )
        else:
            self.world_model = None
            self.governor = None

        self.reactive_governor = (
            reactive_governor
            if reactive_governor is not None
            else ReactiveGovernor(GovernorSettings(wheel_radius_m=envelope.wheel_radius_l_m))
        )
        self.sac_policy = sac_policy
        self.safety = safety if safety is not None else SafetySupervisor(envelope)
        self._alpha_schedule = alpha_schedule
        self._yaw_residual_schedule = yaw_residual_schedule

        if self.mode in (ControllerMode.RECURRENT_SAC, ControllerMode.RMBRL_RG) and self.sac_policy is None:
            raise ValueError(f"Mode {self.mode.value} requires a RecurrentSAC policy")
        if self.mode in (ControllerMode.PREDICTIVE_GOVERNOR, ControllerMode.RMBRL_RG) and self.governor is None:
            raise ValueError(f"Mode {self.mode.value} requires a PredictiveReferenceGovernor or world_model")
        if self.sac_policy is not None and self.sac_policy.config.obs_dim != self.obs_dim:
            raise ValueError(
                f"RecurrentSAC obs_dim ({self.sac_policy.config.obs_dim}) != runtime obs_dim ({self.obs_dim})"
            )

        self._action_dim = (
            int(action_dim)
            if action_dim is not None
            else (
                self.sac_policy.config.action_dim
                if self.sac_policy is not None
                else (2 if yaw_residual_schedule is not None else 1)
            )
        )
        self._projection_state = ProjectionState()
        self._encoder_hidden: torch.Tensor | MultiTimescaleHidden = self.temporal_encoder.reset_state(1)
        self._actor_hidden: torch.Tensor | None = (
            self.sac_policy.reset_actor_state(1) if self.sac_policy is not None else None
        )
        self._prev_accepted_cmd: tuple[float, float] = (0.0, 0.0)
        self._prev_requested_alpha: float = 1.0
        self._prev_accepted_action = np.zeros(self._action_dim, dtype=np.float32)
        self._last_valid_snapshot: SensorSnapshot | None = None
        self._last_stamp_s: float | None = None
        self._step_counter: int = 0

    @staticmethod
    def policy_obs_dim(latent_dim: int) -> int:
        return int(latent_dim) + FEATURE_DIM + 2 + 4 + 6

    @property
    def obs_dim(self) -> int:
        return self.policy_obs_dim(self.temporal_encoder.latent_dim)

    @property
    def projection_state(self) -> ProjectionState:
        return self._projection_state

    @property
    def encoder_hidden(self) -> torch.Tensor | MultiTimescaleHidden:
        return self._encoder_hidden

    @property
    def actor_hidden(self) -> torch.Tensor | None:
        return self._actor_hidden

    @property
    def prev_accepted_cmd(self) -> tuple[float, float]:
        return self._prev_accepted_cmd

    @property
    def prev_requested_alpha(self) -> float:
        return self._prev_requested_alpha

    def _reset_recurrent_states(self) -> None:
        self._encoder_hidden = self.temporal_encoder.reset_state(1)
        self._actor_hidden = self.sac_policy.reset_actor_state(1) if self.sac_policy is not None else None
        self._prev_accepted_action = np.zeros(self._action_dim, dtype=np.float32)
        self._prev_requested_alpha = 1.0

    def reset(self) -> None:
        self.history_buffer.reset()
        self._reset_recurrent_states()
        self._projection_state = ProjectionState()
        self.reactive_governor.reset()
        self.safety.reset()
        self._prev_accepted_cmd = (0.0, 0.0)
        self._last_valid_snapshot = None
        self._last_stamp_s = None
        self._step_counter = 0

    def _encode_step(
        self,
        features_norm: np.ndarray,
        batch: HistoryBatch | None = None,
    ) -> np.ndarray:
        ref = next(self.temporal_encoder.parameters())
        was_training = self.temporal_encoder.training
        self.temporal_encoder.eval()
        try:
            with torch.no_grad():
                if isinstance(self.temporal_encoder, MultiTimescaleEncoder):
                    hist_batch = batch if batch is not None else self.history_buffer.snapshot_batch()
                    latent_t = self.temporal_encoder.encode_history_batch(hist_batch, device=ref.device)
                    return latent_t.detach().cpu().numpy().astype(np.float32)
                feat_t = torch.as_tensor(
                    np.array(features_norm, dtype=np.float32, copy=True),
                    dtype=ref.dtype,
                    device=ref.device,
                ).unsqueeze(0)
                latent_t, next_h = self.temporal_encoder(feat_t, self._encoder_hidden)
        finally:
            if was_training:
                self.temporal_encoder.train()
        self._encoder_hidden = next_h
        return latent_t.squeeze(0).detach().cpu().numpy().astype(np.float32)

    @staticmethod
    def _build_pred_state(snapshot: SensorSnapshot, raw_features: tuple[float, ...]) -> np.ndarray:
        return np.array(
            [
                raw_features[_IDX_V_WHEEL],
                snapshot.gyro_xyz[2],
                0.0,
                snapshot.gyro_xyz[1],
                snapshot.gyro_xyz[0],
                min(abs(raw_features[_IDX_V_ACCEL]), 15.0),
                raw_features[_IDX_MOTOR_LOAD],
            ],
            dtype=np.float32,
        )

    def _world_model_risk_summary(
        self,
        latent_z: np.ndarray,
        pred_state: np.ndarray,
        nominal_cmd: tuple[float, float],
        *,
        inject_model_failure: bool,
    ) -> tuple[np.ndarray, bool]:
        if (
            self.world_model is None
            or inject_model_failure
            or self.mode not in (ControllerMode.PREDICTIVE_GOVERNOR, ControllerMode.RMBRL_RG)
        ):
            return np.zeros(4, dtype=np.float32), False
        try:
            with torch.no_grad():
                means, _, stall_logits = self.world_model.predict_step(
                    latent_z[None, :],
                    pred_state[None, :],
                    np.asarray([[nominal_cmd[0], nominal_cmd[1]]], dtype=np.float32),
                )
            ens_mean = means.mean(dim=0)[0]
            epistemic = float(torch.sqrt(torch.clamp(means.var(dim=0, unbiased=False).sum(), min=0.0)).item())
            stall_prob = float(torch.sigmoid(stall_logits).mean().item())
            impact_norm = abs(float(ens_mean[5].item())) / 3.0
            rate_norm = math.hypot(float(ens_mean[3].item()), float(ens_mean[4].item()))
            summary = np.array(
                [
                    impact_norm,
                    rate_norm,
                    stall_prob,
                    epistemic / self.envelope.max_epistemic_uncertainty,
                ],
                dtype=np.float32,
            )
            if not np.all(np.isfinite(summary)):
                return np.zeros(4, dtype=np.float32), True
            return np.clip(summary, 0.0, 5.0), False
        except Exception:
            return np.zeros(4, dtype=np.float32), True

    def _build_policy_obs(
        self,
        latent_z: np.ndarray,
        features_norm: np.ndarray,
        nominal_cmd: tuple[float, float],
        risk_summary: np.ndarray,
    ) -> np.ndarray:
        env = self.envelope
        ws = env.wheel_speed_m_s
        p = self._projection_state
        nom_norm = np.array(
            [
                nominal_cmd[0] / env.max_forward_m_s,
                nominal_cmd[1] / env.max_yaw_rad_s,
            ],
            dtype=np.float32,
        )
        proj_feat = np.array(
            [
                p.baseline_wheel_m_s[0] / ws,
                p.baseline_wheel_m_s[1] / ws,
                p.final_wheel_m_s[0] / ws,
                p.final_wheel_m_s[1] / ws,
                float(p.baseline_latched),
                float(p.final_latched),
            ],
            dtype=np.float32,
        )
        obs = np.concatenate((latent_z, features_norm, nom_norm, risk_summary, proj_feat), axis=0)
        return np.clip(obs.astype(np.float32), -5.0, 5.0)

    def encode_post_step_obs(self, snapshot: SensorSnapshot) -> np.ndarray:
        if not snapshot.is_finite() or not snapshot.has_nonnegative_ages():
            raise ValueError("Cannot encode post-step observation from invalid SensorSnapshot")
        feat = extract_physics_features(snapshot, self._last_valid_snapshot, self.envelope)
        features_norm = feat.as_array(normalized=True)
        pred_state = self._build_pred_state(snapshot, feat.raw)
        ref = next(self.temporal_encoder.parameters())
        was_training = self.temporal_encoder.training
        self.temporal_encoder.eval()
        try:
            with torch.no_grad():
                if isinstance(self.temporal_encoder, MultiTimescaleEncoder):
                    hist_copy = copy.deepcopy(self.history_buffer)
                    next_batch = hist_copy.push(snapshot)
                    if next_batch.reset_reason is not None:
                        raise ValueError(f"Post-step snapshot triggered history reset: {next_batch.reset_reason}")
                    latent_z = (
                        self.temporal_encoder.encode_history_batch(next_batch, device=ref.device)
                        .detach()
                        .cpu()
                        .numpy()
                        .astype(np.float32)
                    )
                else:
                    feat_t = torch.as_tensor(
                        np.array(features_norm, dtype=np.float32, copy=True),
                        dtype=ref.dtype,
                        device=ref.device,
                    ).unsqueeze(0)
                    latent_t, _ = self.temporal_encoder(feat_t, self._encoder_hidden)
                    latent_z = latent_t.squeeze(0).detach().cpu().numpy().astype(np.float32)
        finally:
            if was_training:
                self.temporal_encoder.train()
        nominal_cmd = (float(snapshot.nominal_v_m_s), float(snapshot.nominal_yaw_rad_s))
        risk_summary, _ = self._world_model_risk_summary(
            latent_z,
            pred_state,
            nominal_cmd,
            inject_model_failure=False,
        )
        return self._build_policy_obs(latent_z, features_norm, nominal_cmd, risk_summary)

    def _select_governor_decision(
        self,
        latent_z: np.ndarray,
        pred_state: np.ndarray,
        nominal_cmd: tuple[float, float],
        health: Health,
        *,
        rl_alpha: float | None,
        rl_yaw_residual: float = 0.0,
        inject_model_failure: bool,
        seed: int | None,
    ) -> GovernorDecision:
        assert self.governor is not None
        if inject_model_failure:
            failing_gov = PredictiveReferenceGovernor(
                _FailingWorldModel(),  # type: ignore[arg-type]
                envelope=self.governor.envelope,
                config=self.governor.config,
                preview_adapter=self.governor.preview_adapter,
                candidate_generator=self.governor.candidate_generator,
                terminal_value_fn=self.governor.terminal_value_fn,
            )
            return failing_gov.select(
                latent_z,
                pred_state,
                nominal_cmd,
                self._projection_state,
                health,
                prev_requested_alpha=self._prev_requested_alpha,
                rl_alpha=rl_alpha,
                rl_yaw_residual=rl_yaw_residual,
                seed=seed,
            )
        return self.governor.select(
            latent_z,
            pred_state,
            nominal_cmd,
            self._projection_state,
            health,
            prev_requested_alpha=self._prev_requested_alpha,
            rl_alpha=rl_alpha,
            rl_yaw_residual=rl_yaw_residual,
            seed=seed,
        )

    def _update_prev_accepted_action(
        self,
        final_cmd: tuple[float, float],
        nominal_cmd: tuple[float, float],
    ) -> None:
        self._prev_accepted_action = accepted_cmd_to_controls_action(
            final_cmd,
            nominal_cmd,
            self.envelope,
            action_dim=self._action_dim,
        )

    def step(
        self,
        snapshot: SensorSnapshot,
        *,
        road_pitch_rad: float | None = None,
        deterministic: bool = True,
        inject_model_failure: bool = False,
        seed: int | None = None,
    ) -> RuntimeStepTrace:
        t0 = time.perf_counter()
        self._step_counter += 1

        prev_snap = self._last_valid_snapshot
        if self._last_stamp_s is not None and is_finite_number(snapshot.stamp_s):
            raw_dt = float(snapshot.stamp_s) - self._last_stamp_s
        else:
            raw_dt = self.envelope.control_dt_s
        step_dt = raw_dt if 0.0 < raw_dt <= self.envelope.max_step_gap_s else self.envelope.control_dt_s

        batch = self.history_buffer.push(snapshot)
        nominal_cmd = (
            (float(snapshot.nominal_v_m_s), float(snapshot.nominal_yaw_rad_s))
            if is_finite_number(snapshot.nominal_v_m_s) and is_finite_number(snapshot.nominal_yaw_rad_s)
            else (0.0, 0.0)
        )

        if batch.reset_reason is not None:
            self._reset_recurrent_states()
            self._projection_state = ProjectionState()
            self.reactive_governor.reset()
            self._last_valid_snapshot = None
            self._last_stamp_s = None
            pre_ms = (time.perf_counter() - t0) * 1000.0
            verdict = self.safety.evaluate(
                snapshot,
                0.0,
                0.0,
                dt_s=step_dt,
                history_ready=False,
                epistemic_uncertainty=0.0,
                inference_ms=pre_ms,
                road_pitch_rad=road_pitch_rad,
            )
            final_cmd = (verdict.command_v_m_s, verdict.command_yaw_rad_s)
            self._prev_accepted_cmd = final_cmd
            total_ms = (time.perf_counter() - t0) * 1000.0
            return RuntimeStepTrace(
                stamp_s=float(snapshot.stamp_s) if is_finite_number(snapshot.stamp_s) else 0.0,
                mode=self.mode,
                history_ready=False,
                nominal_cmd=nominal_cmd,
                rl_requested_alpha=None,
                governor_decision=None,
                projected_cmd=(0.0, 0.0),
                safety_verdict=verdict,
                final_cmd=final_cmd,
                inference_ms=total_ms,
                epistemic_uncertainty=0.0,
                fallback_used=True,
                requested_alpha=0.0,
                projection_reason=batch.reset_reason,
                governor_intervened=False,
                projection_state=self._projection_state.to_dict(),
            )

        feat = extract_physics_features(snapshot, prev_snap, self.envelope)
        features_norm = feat.as_array(normalized=True)
        pred_state = self._build_pred_state(snapshot, feat.raw)
        latent_z = self._encode_step(features_norm, batch)
        self._last_valid_snapshot = snapshot
        self._last_stamp_s = float(snapshot.stamp_s)

        health = Health(
            permission=snapshot.permission,
            emergency_stop=snapshot.emergency_stop,
            fault=snapshot.fault,
            imu_age_s=snapshot.imu_age_s if snapshot.sensors_fresh else math.inf,
            wheel_age_s=snapshot.wheel_age_s,
            command_age_s=snapshot.command_age_s,
            history_real_frames=batch.real_frames,
        )

        if not batch.ready:
            proj_nom = self.preview_adapter.clamp_nominal_for_projection(nominal_cmd)
            proj_res = project_slowdown(
                self.slowdown_settings,
                self._projection_state,
                proj_nom,
                -1.0,
                step_dt,
                health,
            )
            projected_cmd = (float(proj_res.final_body_reference[0]), float(proj_res.final_body_reference[1]))
            pre_ms = (time.perf_counter() - t0) * 1000.0
            verdict = self.safety.evaluate(
                snapshot,
                projected_cmd[0],
                projected_cmd[1],
                dt_s=step_dt,
                history_ready=False,
                epistemic_uncertainty=0.0,
                inference_ms=pre_ms,
                road_pitch_rad=road_pitch_rad,
            )
            final_cmd = (verdict.command_v_m_s, verdict.command_yaw_rad_s)
            # Keep projection state synchronized with actual zeroed startup reference during warmup.
            self._projection_state = proj_res.next_state if verdict.safe else ProjectionState()
            self._prev_accepted_cmd = final_cmd
            self._prev_requested_alpha = 1.0
            self._prev_accepted_action = np.zeros(self._action_dim, dtype=np.float32)
            total_ms = (time.perf_counter() - t0) * 1000.0
            return RuntimeStepTrace(
                stamp_s=float(snapshot.stamp_s),
                mode=self.mode,
                history_ready=False,
                nominal_cmd=nominal_cmd,
                rl_requested_alpha=None,
                governor_decision=None,
                projected_cmd=projected_cmd,
                safety_verdict=verdict,
                final_cmd=final_cmd,
                inference_ms=total_ms,
                epistemic_uncertainty=0.0,
                fallback_used=not verdict.safe,
                requested_alpha=1.0,
                projection_reason=proj_res.reason,
                governor_intervened=False,
                projection_state=self._projection_state.to_dict(),
                latent_z=latent_z,
                pred_state=pred_state,
                features_norm=features_norm,
            )

        risk_summary, probe_failed = self._world_model_risk_summary(
            latent_z,
            pred_state,
            nominal_cmd,
            inject_model_failure=inject_model_failure,
        )
        policy_obs = self._build_policy_obs(latent_z, features_norm, nominal_cmd, risk_summary)

        rl_requested_alpha: float | None = None
        rl_requested_yaw_res: float | None = None
        governor_decision: GovernorDecision | None = None
        selected_alpha = 1.0
        selected_yaw_res = 0.0
        epistemic_uncertainty = 0.0
        fallback_used = False
        governor_intervened = False
        stop_requested = False

        rollout_seed = (int(seed) if seed is not None else 0) + self._step_counter * 17

        if self.mode == ControllerMode.CLASSICAL:
            if self._alpha_schedule is not None:
                raw_alpha = float(self._alpha_schedule(self._step_counter, snapshot))
                selected_alpha = max(self.envelope.min_alpha, min(self.envelope.max_alpha, raw_alpha))
            else:
                selected_alpha = 1.0
            if self._yaw_residual_schedule is not None and self.envelope.max_yaw_residual_rad_s > 0.0:
                raw_yaw_res = float(self._yaw_residual_schedule(self._step_counter, snapshot))
                max_yr = float(self.envelope.max_yaw_residual_rad_s)
                selected_yaw_res = max(-max_yr, min(max_yr, raw_yaw_res))
        elif self.mode == ControllerMode.REACTIVE_GOVERNOR:
            left_target = self._projection_state.final_wheel_m_s[0] / self.envelope.wheel_radius_l_m
            right_target = self._projection_state.final_wheel_m_s[1] / self.envelope.wheel_radius_r_m
            gov_frame = GovernorFrame(
                vertical_m_s2=float(feat.raw[_IDX_V_ACCEL]),
                body_rate_rad_s=math.hypot(snapshot.gyro_xyz[0], snapshot.gyro_xyz[1]),
                left_velocity_rad_s=snapshot.wheel_l_rad_s,
                right_velocity_rad_s=snapshot.wheel_r_rad_s,
                left_target_rad_s=left_target,
                right_target_rad_s=right_target,
                executed_linear_m_s=snapshot.prev_accepted_v_m_s,
            )
            gov_out = self.reactive_governor.update(
                gov_frame,
                step_dt,
                nominal_cmd[0],
                nominal_cmd[1],
                fresh=snapshot.sensors_fresh,
            )
            if gov_out["phase"] == "FAILSAFE":
                selected_alpha = 0.0
                stop_requested = True
                fallback_used = True
            else:
                selected_alpha = float(gov_out["scale"])
                governor_intervened = selected_alpha < 1.0 - 1e-4
        elif self.mode == ControllerMode.RECURRENT_SAC:
            assert self.sac_policy is not None
            action_np, _, next_actor_h = self.sac_policy.select_action(
                policy_obs,
                self._prev_accepted_action,
                self._actor_hidden,
                deterministic=deterministic,
            )
            self._actor_hidden = next_actor_h
            rl_requested_alpha, rl_yaw_res = action_to_controls(action_np, self.envelope)
            selected_alpha = rl_requested_alpha
            if self._action_dim >= 2:
                rl_requested_yaw_res = rl_yaw_res
                selected_yaw_res = rl_yaw_res
        elif self.mode == ControllerMode.PREDICTIVE_GOVERNOR:
            governor_decision = self._select_governor_decision(
                latent_z,
                pred_state,
                nominal_cmd,
                health,
                rl_alpha=None,
                inject_model_failure=inject_model_failure or probe_failed,
                seed=rollout_seed,
            )
            selected_alpha = governor_decision.requested_alpha
            selected_yaw_res = governor_decision.requested_yaw_residual_rad_s
            epistemic_uncertainty = governor_decision.epistemic_uncertainty
            fallback_used = governor_decision.fallback_used
            stop_requested = selected_alpha <= 0.0 or governor_decision.selected_profile == "controlled_stop"
            governor_intervened = selected_alpha < 1.0 - 1e-3 or fallback_used
        elif self.mode == ControllerMode.RMBRL_RG:
            assert self.sac_policy is not None
            action_np, _, next_actor_h = self.sac_policy.select_action(
                policy_obs,
                self._prev_accepted_action,
                self._actor_hidden,
                deterministic=deterministic,
            )
            self._actor_hidden = next_actor_h
            rl_requested_alpha, rl_yaw_res = action_to_controls(action_np, self.envelope)
            if self._action_dim >= 2:
                rl_requested_yaw_res = rl_yaw_res

            governor_decision = self._select_governor_decision(
                latent_z,
                pred_state,
                nominal_cmd,
                health,
                rl_alpha=rl_requested_alpha,
                rl_yaw_residual=(rl_yaw_res if self._action_dim >= 2 else 0.0),
                inject_model_failure=inject_model_failure or probe_failed,
                seed=rollout_seed,
            )
            selected_alpha = governor_decision.requested_alpha
            selected_yaw_res = governor_decision.requested_yaw_residual_rad_s
            epistemic_uncertainty = governor_decision.epistemic_uncertainty
            fallback_used = governor_decision.fallback_used
            stop_requested = selected_alpha <= 0.0 or governor_decision.selected_profile == "controlled_stop"
            governor_intervened = (
                abs(selected_alpha - rl_requested_alpha) > 1e-3
                or (self._action_dim >= 2 and abs(selected_yaw_res - rl_yaw_res) > 1e-3)
                or governor_decision.fallback_used
            )

        if stop_requested:
            selected_yaw_res = 0.0
            proj_res = project_slowdown(
                self.slowdown_settings,
                self._projection_state,
                (0.0, 0.0),
                1.0,
                step_dt,
                health,
            )
        else:
            effective_nom = (
                apply_yaw_residual(nominal_cmd, selected_yaw_res, self.envelope)
                if (self._action_dim >= 2 or selected_yaw_res != 0.0)
                else nominal_cmd
            )
            proj_nom = self.preview_adapter.clamp_nominal_for_projection(effective_nom)
            proj_action = self.preview_adapter.alpha_to_action(selected_alpha, proj_nom[0])
            proj_res = project_slowdown(
                self.slowdown_settings,
                self._projection_state,
                proj_nom,
                proj_action,
                step_dt,
                health,
            )

        projected_cmd = (float(proj_res.final_body_reference[0]), float(proj_res.final_body_reference[1]))
        if proj_res.next_state.final_latched:
            fallback_used = True

        pre_safety_ms = (time.perf_counter() - t0) * 1000.0
        verdict = self.safety.evaluate(
            snapshot,
            projected_cmd[0],
            projected_cmd[1],
            dt_s=step_dt,
            history_ready=True,
            epistemic_uncertainty=epistemic_uncertainty,
            inference_ms=pre_safety_ms,
            road_pitch_rad=road_pitch_rad,
        )

        if verdict.safe:
            self._projection_state = proj_res.next_state
            final_cmd = (verdict.command_v_m_s, verdict.command_yaw_rad_s)
        else:
            fallback_used = True
            final_cmd = (verdict.command_v_m_s, verdict.command_yaw_rad_s)
            self._projection_state = ProjectionState()
            if any(
                r in verdict.reasons
                for r in ("emergency_stop", "system_fault", "stale_sensor_or_command", "nonfinite_sensor")
            ):
                self._reset_recurrent_states()
                self.reactive_governor.reset()

        self._prev_accepted_cmd = final_cmd
        self._prev_requested_alpha = selected_alpha
        self._update_prev_accepted_action(final_cmd, nominal_cmd)

        total_ms = (time.perf_counter() - t0) * 1000.0
        return RuntimeStepTrace(
            stamp_s=float(snapshot.stamp_s),
            mode=self.mode,
            history_ready=True,
            nominal_cmd=nominal_cmd,
            rl_requested_alpha=rl_requested_alpha,
            governor_decision=governor_decision,
            projected_cmd=projected_cmd,
            safety_verdict=verdict,
            final_cmd=final_cmd,
            inference_ms=total_ms,
            epistemic_uncertainty=epistemic_uncertainty,
            fallback_used=fallback_used,
            requested_alpha=selected_alpha,
            projection_reason=proj_res.reason,
            governor_intervened=governor_intervened,
            projection_state=self._projection_state.to_dict(),
            policy_obs=policy_obs,
            latent_z=latent_z,
            pred_state=pred_state,
            features_norm=features_norm,
            rl_requested_yaw_residual_rad_s=rl_requested_yaw_res,
            requested_yaw_residual_rad_s=selected_yaw_res,
        )

    def build_replay_transition(
        self,
        *,
        episode_id: str,
        step_index: int,
        trace: RuntimeStepTrace,
        next_obs: np.ndarray,
        next_pred_state: np.ndarray,
        reward: float,
        terminated: bool,
        truncated: bool,
        stalled: bool,
    ) -> ReplayTransition:
        if trace.policy_obs is None or trace.pred_state is None or trace.features_norm is None:
            raise ValueError("Cannot build ReplayTransition from a warmup or invalid trace")
        req_alpha = trace.rl_requested_alpha if trace.rl_requested_alpha is not None else trace.requested_alpha
        req_yaw_res = (
            trace.rl_requested_yaw_residual_rad_s
            if trace.rl_requested_yaw_residual_rad_s is not None
            else trace.requested_yaw_residual_rad_s
        )
        req_action = controls_to_action(req_alpha, req_yaw_res, self.envelope, action_dim=self._action_dim)
        acc_action = accepted_cmd_to_controls_action(
            trace.final_cmd,
            trace.nominal_cmd,
            self.envelope,
            action_dim=self._action_dim,
        )
        return ReplayTransition(
            episode_id=episode_id,
            step_index=int(step_index),
            stamp_s=float(trace.stamp_s),
            features=trace.features_norm,
            pred_state=trace.pred_state,
            accepted_cmd=trace.final_cmd,
            next_pred_state=np.asarray(next_pred_state, dtype=np.float32),
            stalled=bool(stalled),
            reward=float(reward),
            done=bool(terminated or truncated),
            requested_alpha=float(req_alpha),
            nominal_cmd=trace.nominal_cmd,
            obs=trace.policy_obs,
            next_obs=np.asarray(next_obs, dtype=np.float32),
            requested_action=req_action,
            accepted_action=acc_action,
            governor_intervened=bool(trace.governor_intervened),
            projection_state=trace.projection_state,
            terminated=bool(terminated),
            truncated=bool(truncated),
            requested_yaw_residual_rad_s=float(req_yaw_res),
        )


def profile_runtime_latency(
    runtime: NinoAIRuntime,
    snapshots: Sequence[SensorSnapshot],
    *,
    single_thread: bool = True,
) -> dict[str, float]:
    if not snapshots:
        raise ValueError("snapshots must be non-empty")

    prev_threads = torch.get_num_threads()
    if single_thread:
        torch.set_num_threads(1)

    active_ms: list[float] = []
    all_ms: list[float] = []
    try:
        runtime.reset()
        for snap in snapshots:
            t0 = time.perf_counter()
            trace = runtime.step(snap, deterministic=True)
            wall_ms = (time.perf_counter() - t0) * 1000.0
            all_ms.append(wall_ms)
            if trace.history_ready:
                active_ms.append(wall_ms)
    finally:
        if single_thread:
            torch.set_num_threads(prev_threads)

    samples = np.asarray(active_ms if active_ms else all_ms, dtype=np.float64)
    deadline_ms = float(runtime.envelope.max_inference_ms)
    return {
        "mean_ms": float(np.mean(samples)),
        "p50_ms": float(np.percentile(samples, 50.0)),
        "p95_ms": float(np.percentile(samples, 95.0)),
        "p99_ms": float(np.percentile(samples, 99.0)),
        "max_ms": float(np.max(samples)),
        "deadline_ms": deadline_ms,
        "deadline_violation_rate": float(np.mean(samples > deadline_ms)),
        "num_measured_steps": float(samples.size),
    }


__all__ = [
    "ControllerMode",
    "NinoAIRuntime",
    "RuntimeStepTrace",
    "V4V5SnapshotBridge",
    "profile_runtime_latency",
]
