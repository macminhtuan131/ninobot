from __future__ import annotations

from .contracts import (
    OperatingEnvelope,
    SafetyAction,
    SafetyVerdict,
    SensorSnapshot,
    is_finite_number,
)


class SafetySupervisor:
    def __init__(
        self,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        *,
        slope_hold_pitch_rad: float = 0.05,
        min_stall_motion_m_s: float = 0.05,
    ) -> None:
        if not (is_finite_number(slope_hold_pitch_rad) and slope_hold_pitch_rad > 0.0):
            raise ValueError("slope_hold_pitch_rad must be finite and positive")
        if not (is_finite_number(min_stall_motion_m_s) and min_stall_motion_m_s > 0.0):
            raise ValueError("min_stall_motion_m_s must be finite and positive")
        self.envelope = envelope
        self.slope_hold_pitch_rad = float(slope_hold_pitch_rad)
        self.min_stall_motion_m_s = float(min_stall_motion_m_s)
        self._stall_elapsed_s: float = 0.0

    @property
    def stall_elapsed_s(self) -> float:
        return self._stall_elapsed_s

    def reset(self) -> None:
        self._stall_elapsed_s = 0.0

    def evaluate(
        self,
        snapshot: SensorSnapshot,
        proposed_v_m_s: float,
        proposed_yaw_rad_s: float,
        *,
        dt_s: float | None = None,
        history_ready: bool = True,
        epistemic_uncertainty: float = 0.0,
        inference_ms: float = 0.0,
        road_pitch_rad: float | None = None,
    ) -> SafetyVerdict:
        env = self.envelope
        step_dt = env.control_dt_s if dt_s is None else dt_s
        reasons: list[str] = []

        if snapshot.emergency_stop:
            reasons.append("emergency_stop")
        if not snapshot.permission:
            reasons.append("no_operator_permission")
        if snapshot.fault:
            reasons.append("system_fault")

        snap_finite = snapshot.is_finite()
        cmd_finite = is_finite_number(proposed_v_m_s) and is_finite_number(proposed_yaw_rad_s)
        road_pitch_valid = road_pitch_rad is None or is_finite_number(road_pitch_rad)
        meta_finite = (
            is_finite_number(step_dt)
            and is_finite_number(epistemic_uncertainty)
            and is_finite_number(inference_ms)
            and road_pitch_valid
        )
        if not snap_finite:
            reasons.append("nonfinite_sensor")
        if not cmd_finite:
            reasons.append("nonfinite_command")
        if not meta_finite:
            reasons.append("nonfinite_diagnostic")

        if is_finite_number(step_dt) and not (0.0 < step_dt <= env.max_step_gap_s):
            reasons.append("invalid_step_dt")

        if snap_finite:
            if not snapshot.has_nonnegative_ages():
                reasons.append("negative_sensor_age")
            elif (
                not snapshot.sensors_fresh
                or max(snapshot.imu_age_s, snapshot.wheel_age_s) > env.max_sensor_age_s
                or snapshot.command_age_s > env.max_command_age_s
            ):
                reasons.append("stale_sensor_or_command")

            if abs(snapshot.roll_rad) > env.max_tilt_rad or abs(snapshot.pitch_rad) > env.max_tilt_rad:
                reasons.append("excessive_inclination")

        if cmd_finite:
            half = abs(proposed_yaw_rad_s) * env.wheel_track_m / 2.0
            if (
                proposed_v_m_s < -1e-9
                or proposed_v_m_s > env.max_forward_m_s + 1e-9
                or abs(proposed_yaw_rad_s) > env.max_yaw_rad_s + 1e-9
                or (proposed_v_m_s + half) > env.wheel_speed_m_s + 1e-9
            ):
                reasons.append("command_out_of_bounds")

        if is_finite_number(epistemic_uncertainty):
            if epistemic_uncertainty < 0.0 or epistemic_uncertainty > env.max_epistemic_uncertainty:
                reasons.append("excessive_epistemic_uncertainty")

        if is_finite_number(inference_ms):
            if inference_ms < 0.0 or inference_ms > env.max_inference_ms:
                reasons.append("inference_deadline_miss")

        if not history_ready:
            reasons.append("history_not_ready")

        if snap_finite and cmd_finite and is_finite_number(step_dt) and 0.0 < step_dt <= env.max_step_gap_s:
            max_wheel_v = max(
                abs(snapshot.wheel_l_rad_s) * env.wheel_radius_l_m,
                abs(snapshot.wheel_r_rad_s) * env.wheel_radius_r_m,
            )
            motion_requested = max(proposed_v_m_s, abs(snapshot.prev_accepted_v_m_s)) >= self.min_stall_motion_m_s
            if motion_requested and max_wheel_v < env.stall_speed_m_s:
                self._stall_elapsed_s += float(step_dt)
            else:
                self._stall_elapsed_s = 0.0
            if self._stall_elapsed_s >= env.stall_window_s - 1e-9:
                reasons.append("prolonged_wheel_stall")

        if road_pitch_rad is not None and is_finite_number(road_pitch_rad):
            effective_pitch = float(road_pitch_rad)
        elif is_finite_number(snapshot.pitch_rad):
            effective_pitch = float(snapshot.pitch_rad)
        else:
            effective_pitch = 0.0
        on_slope = abs(effective_pitch) > self.slope_hold_pitch_rad

        if not reasons:
            return SafetyVerdict(
                safe=True,
                action=SafetyAction.ALLOW,
                command_v_m_s=float(proposed_v_m_s),
                command_yaw_rad_s=float(proposed_yaw_rad_s),
                reasons=(),
                stall_elapsed_s=self._stall_elapsed_s,
                slope_hold_active=False,
            )

        if snapshot.emergency_stop:
            action = SafetyAction.EMERGENCY_STOP
        elif on_slope:
            action = SafetyAction.HOLD_BRAKE
        else:
            action = SafetyAction.CONTROLLED_STOP

        return SafetyVerdict(
            safe=False,
            action=action,
            command_v_m_s=0.0,
            command_yaw_rad_s=0.0,
            reasons=tuple(reasons),
            stall_elapsed_s=self._stall_elapsed_s,
            slope_hold_active=on_slope,
        )


__all__ = ["SafetySupervisor"]
