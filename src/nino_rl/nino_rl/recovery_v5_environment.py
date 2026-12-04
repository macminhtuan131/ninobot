"""Causal 2D [dv, dyaw] residual v5 Gym boundary with separate physical scoring labels."""
from collections import deque
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import math

import gymnasium as gym
import numpy as np

from nino_control.residual_velocity import FEATURES, SCALES, feature_frame
from .recovery_v5_contract import (
    EndReason,
    Health,
    ProjectionState,
    RewardLabels,
    RewardState,
    identity as software_identity,
    project_residual_2d,
    score_reward,
)
from .recovery_task import RecoveryScore
from .recovery_motion import MotionTarget
from .unknown_step_runtime import PhysicalSample, UnknownTaskData

CONTRACT_ID = "nino_recovery_2d_residual_history107_v5_1"
MISSION_TARGET_SOURCE = "frozen_mission_time_and_truth_route_progress_v5_1"
STATE_FEATURES = (
    "baseline_left_m_s",
    "baseline_right_m_s",
    "final_left_m_s",
    "final_right_m_s",
    "baseline_stop_latched",
    "final_stop_latched",
    "remaining_mission_time_fraction",
)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class V5Adapter:
    observation_space = gym.spaces.Box(-5.0, 5.0, shape=(107,), dtype=np.float32)
    action_space = gym.spaces.Box(-1.0, 1.0, shape=(2,), dtype=np.float32)

    def __init__(self, config, controller_config):
        self.config, self.controller = config, deepcopy(controller_config)
        if config.projection.history_frames != 5 or controller_config["control_interval_s"] != 0.1:
            raise ValueError("V5 ABI requires five real frames at 10 Hz")
        payload = dict(
            contract_id=CONTRACT_ID,
            software=software_identity(config),
            observation_size=107,
            features=list(FEATURES),
            scales=list(SCALES),
            history_frames=5,
            frame_order="oldest_to_newest",
            exact_state=list(STATE_FEATURES),
            state_wheel_scale=config.projection.wheel_speed_m_s,
            action_size=2,
            replay_action="requested_normalized_2d_before_projection",
            previous_proposal_common="requested_speed_delta_fraction",
            previous_proposal_diff="requested_yaw_delta_fraction",
            previous_accepted_common="accepted_speed_delta_fraction",
            previous_accepted_diff="accepted_yaw_delta_fraction",
            geometry=controller_config["nominal_geometry"],
            mission_target_actor_input=False,
        )
        self.identity = dict(payload, abi_sha256=_digest(payload))
        self.reset()

    def reset(self):
        self.rows, self.times = deque(maxlen=5), deque(maxlen=5)
        self.state = ProjectionState()
        self.previous_proposal = (0.0, 0.0)
        self.previous_accepted = (0.0, 0.0)
        self.view = None
        self.pending = False

    @property
    def history_real_frames(self):
        return len(self.rows)

    def observe(self, view, *, elapsed_s):
        if self.pending:
            raise RuntimeError("Project before accepting the next observation")
        features = view["features"]
        if set(features) not in (set(FEATURES[:18]), set(FEATURES)):
            raise UnknownTaskData("Only declared sensor and command features may enter actor history")
        if any(type(view[k]) is not bool for k in ("permission", "sensors_fresh", "fault", "emergency_stop")):
            raise UnknownTaskData("Explicit source and ownership flags required")
        if set(view.get("source_samples", {})) - {"imu", "wheel", "baseline", "final", "status"}:
            raise UnknownTaskData("Privileged source channel prohibited")
        stamp = view["stamp_s"]
        if not math.isfinite(stamp) or self.times and not 0 < stamp - self.times[-1] <= 0.15 + 1e-9:
            raise UnknownTaskData("History needs distinct increasing source-backed decisions")
        sample = dict(features)
        sample.update(
            previous_proposal_common=self.previous_proposal[0],
            previous_proposal_diff=self.previous_proposal[1],
            previous_accepted_common=self.previous_accepted[0],
            previous_accepted_diff=self.previous_accepted[1],
        )
        geometry = self.controller["nominal_geometry"]
        try:
            frame = feature_frame(sample, geometry["radius_l"], geometry["radius_r"], geometry["separation"])
        except (ValueError, KeyError, TypeError) as exc:
            raise UnknownTaskData("Invalid actor sensor payload") from exc
        self.rows.append(frame)
        self.times.append(stamp)
        self.view = deepcopy(view)
        self.pending = True
        return self.observation(elapsed_s)

    def observation(self, elapsed_s):
        if not math.isfinite(elapsed_s) or elapsed_s < 0:
            raise UnknownTaskData("Invalid mission clock")
        if len(self.rows) != 5:
            return None
        p = self.state
        scale = self.config.projection.wheel_speed_m_s
        exact = [
            *(v / scale for v in (*p.baseline_wheel_m_s, *p.final_wheel_m_s)),
            float(p.baseline_latched),
            float(p.final_latched),
            max(0.0, (self.config.mission.deadline_s - elapsed_s) / self.config.mission.deadline_s),
        ]
        return np.asarray([x for row in self.rows for x in row] + exact, dtype=np.float32)

    def project(self, action):
        if not self.pending:
            raise RuntimeError("Observe before projecting")
        value = np.asarray(action, dtype=np.float64)
        if value.shape != (2,) or not np.all(np.isfinite(value)) or np.max(np.abs(value)) > 1.0:
            raise ValueError("Finite shape-(2,) action in [-1,1]^2 required")
        view = self.view
        health = Health(
            view["permission"],
            view["emergency_stop"],
            view["fault"],
            float(view["features"]["imu_age_s"]),
            float(view["features"]["wheel_age_s"]),
            float(view["command_age_s"]),
            len(self.rows),
        )
        if not view["sensors_fresh"]:
            health = Health(
                health.permission,
                health.emergency_stop,
                health.fault,
                math.inf,
                health.wheel_age_s,
                health.command_age_s,
                len(self.rows),
            )
        result = project_residual_2d(
            self.config.projection, self.state, tuple(view["baseline"]), value, 0.1, health
        )
        self.state, self.pending = result.next_state, False
        self.previous_proposal = (
            result.requested_speed_delta_m_s / self.config.projection.max_speed_delta_m_s,
            result.requested_yaw_delta_rad_s / self.config.projection.max_yaw_delta_rad_s,
        )
        self.previous_accepted = (
            result.accepted_speed_delta_m_s / self.config.projection.max_speed_delta_m_s,
            result.accepted_yaw_delta_rad_s / self.config.projection.max_yaw_delta_rad_s,
        )
        return result

    def trace(self, result):
        return dict(
            contract_id=CONTRACT_ID,
            abi_sha256=self.identity["abi_sha256"],
            requested_action=list(result.proposed_action),
            replay_action=list(result.proposed_action),
            requested_speed_delta_m_s=result.requested_speed_delta_m_s,
            requested_yaw_delta_rad_s=result.requested_yaw_delta_rad_s,
            accepted_speed_delta_m_s=result.accepted_speed_delta_m_s,
            accepted_yaw_delta_rad_s=result.accepted_yaw_delta_rad_s,
            accepted_action_normalized=list(self.previous_accepted),
            accepted_common_normalized=self.previous_accepted[0],
            accepted_diff_normalized=self.previous_accepted[1],
            shaped_baseline_wheel_m_s=list(result.next_state.baseline_wheel_m_s),
            accepted_reference_wheel_m_s=list(result.next_state.final_wheel_m_s),
            nominal_body_reference=list(result.nominal_body_reference),
            body_reference=list(result.final_body_reference),
            baseline_state_independent_of_policy=True,
            projection_state=result.next_state.to_dict(),
            reason=result.reason,
            learning_eligible=result.learning_eligible,
            motor_execution_verified=False,
            reference_evidence="drive_request_ack_not_hardware_execution",
        )

    def require_checkpoint(self, candidate):
        if candidate != self.identity:
            raise ValueError("V5 observation/action identity mismatch")


def governor_action(observation):
    """Frozen 2D sensor-only reactive baseline: slowdown + yaw-rate damping."""
    values = np.asarray(observation, dtype=float)
    if values.shape != (107,) or not np.all(np.isfinite(values)):
        raise ValueError("Governor requires a valid v5 observation")
    frame = values[80:100] * np.asarray(SCALES)
    # frame[1]: baseline_yaw_rad_s, frame[4..6]: gyro_xyz, frame[9]: accel_z
    disturbed = max(abs(frame[4]), abs(frame[5]), abs(frame[6])) > 0.15 or abs(frame[9] - 9.80665) > 1.0
    a_v = -0.5 if disturbed else 0.0
    yaw_err_rate = frame[6] - frame[1]
    a_w = float(np.clip(-1.5 * yaw_err_rate, -1.0, 1.0)) if abs(yaw_err_rate) > 0.08 else 0.0
    return np.asarray([a_v, a_w], dtype=np.float32)


class LatchedRecoveryScore(RecoveryScore):
    """RecoveryScore variant where RECOVERED stays locked unless robot re-enters obstacle."""

    def update(self, sample, motion_target):
        previous = self.last
        result = super(RecoveryScore, self).update(sample)
        dt = sample.stamp_s - previous.stamp_s
        motion = self.motion_evaluator.update(previous, sample, motion_target)
        now = sample.stamp_s
        bands = self.bands
        normalized = (
            abs(result["cross_track_m"]) / bands.cross_track_m,
            abs(result["heading_error_rad"]) / bands.heading_rad,
            abs(sample.body_yaw_rad_s - motion_target.yaw_rad_s) / bands.yaw_rate_rad_s,
            motion["road_relative_tilt_rad"] / bands.tilt_rad,
            abs(motion["target_speed_error_m_s"]) / bands.speed_error_m_s,
            abs(motion["truth_lateral_velocity_fd_m_s"]) / bands.speed_error_m_s,
        )
        events = dict(clearance=0, recovery=0)
        recovery_timeout = False
        for obstacle, state in zip(self.obstacles, self.phases):
            if result["terminated"] and not result["task_success"]:
                continue
            still_clear = result["rear_support_m"] > obstacle["far_m"] + self.c.clearance_m
            # v5.1 fix: once RECOVERED and still clear, stay permanently RECOVERED (do not reopen during goal braking).
            if state["phase"] == "RECOVERED" and not still_clear:
                state.update(phase="RECOVERY", stable_since_s=None, recovery_started_at_s=now)
            if state["phase"] == "APPROACH" and result["front_support_m"] >= obstacle["near_m"] - self.c.clearance_m:
                state["phase"] = "CROSSING"
            if state["phase"] == "CROSSING" and still_clear:
                state.update(
                    phase="RECOVERY",
                    cleared_at_s=now,
                    cleared_progress_m=result["progress_m"],
                    recovery_started_at_s=now,
                )
                events["clearance"] += 1
            if state["phase"] == "RECOVERY":
                if not still_clear or max(normalized) > bands.exit_multiplier:
                    state["stable_since_s"] = None
                elif state["stable_since_s"] is None and max(normalized) <= 1.0:
                    state["stable_since_s"] = now
                if state["stable_since_s"] is not None and now - state["stable_since_s"] >= bands.hold_s - 1e-8:
                    state.update(
                        phase="RECOVERED",
                        recovered_at_s=now,
                        recovery_time_s=now - state["recovery_started_at_s"],
                        recovery_distance_m=result["progress_m"] - state["cleared_progress_m"],
                    )
                    if not state["bonus_paid"]:
                        events["recovery"] += 1
                        state["bonus_paid"] = True
                elif now - state["recovery_started_at_s"] >= bands.maximum_recovery_s - 1e-8:
                    recovery_timeout = True
        all_recovered = all(s["phase"] == "RECOVERED" for s in self.phases)
        all_clear_now = all(result["rear_support_m"] > r["far_m"] + self.c.clearance_m for r in self.obstacles)
        if self.obstacles and any(s["cleared_at_s"] is not None for s in self.phases):
            self.post_rows.append((result["cross_track_m"], result["heading_error_rad"], dt))
        if result["task_success"] and (not all_recovered or not all_clear_now):
            result.update(task_success=False, termination_reason="incomplete_recovery")
        elif recovery_timeout and not result["terminated"]:
            result.update(task_success=False, terminated=True, termination_reason="recovery_timeout")
        quality = self.motion_quality
        quality_pass = (
            quality is not None
            and motion["moving_target_speed_rmse_m_s"] is not None
            and motion["moving_target_speed_rmse_m_s"] <= quality.maximum_speed_rmse_m_s
            and result["cross_track_rmse_m"] <= quality.maximum_cross_track_rmse_m
            and result["heading_rmse_rad"] <= quality.maximum_heading_rmse_rad
        )
        if result["task_success"] and quality is not None and not quality_pass:
            result.update(task_success=False, termination_reason="motion_quality_violation")
        self.done = result["terminated"]
        self.last_events = events
        post = self.post_rows
        post_time = sum(row[2] for row in post)
        result.update(
            contract_id=CONTRACT_ID,
            recovery_states=[dict(s) for s in self.phases],
            stability_cost=((sample.body_yaw_rad_s - motion_target.yaw_rad_s) / bands.yaw_rate_rad_s) ** 2
            + (motion["road_relative_tilt_rad"] / bands.tilt_rad) ** 2,
            motion_quality_pass=quality_pass,
            clearance_events=events["clearance"],
            recovery_events=events["recovery"],
            all_obstacles_recovered=all_recovered,
            whole_robot_clear=all_clear_now,
            crossing_count=sum(s["cleared_at_s"] is not None for s in self.phases),
            recovery_count=sum(s["phase"] == "RECOVERED" for s in self.phases),
            crossing_evidence="conservative_route_geometry_not_loaded_contact",
            post_clearance_duration_s=post_time,
            post_cross_track_rmse_m=(
                math.sqrt(sum(r[0] ** 2 * r[2] for r in post) / post_time) if post_time > 0 else None
            ),
            post_heading_rmse_rad=(
                math.sqrt(sum(r[1] ** 2 * r[2] for r in post) / post_time) if post_time > 0 else None
            ),
            post_cross_track_p95_m=(
                float(np.percentile([abs(r[0]) for r in post], 95)) if post else None
            ),
            post_maximum_cross_track_m=(max(abs(r[0]) for r in post) if post else None),
            **motion,
        )
        return result


class V5Env(gym.Env):
    observation_space = V5Adapter.observation_space
    action_space = V5Adapter.action_space

    def __init__(
        self,
        config,
        controller_config,
        backend,
        task_settings,
        obstacles,
        bands,
        start_budget,
        *,
        runtime_identity,
        macro_ramp=None,
        motion_quality,
    ):
        super().__init__()
        if (
            controller_config["control_interval_s"] != task_settings.interval_s
            or math.dist(*task_settings.route_m) != config.mission.route_length_m
            or task_settings.maximum_seconds != config.mission.deadline_s
        ):
            raise ValueError("V5 mission clock or route disagrees with simulator task")
        self.config, self.backend, self.settings = config, backend, task_settings
        self.adapter = V5Adapter(config, controller_config)
        self.scorer = LatchedRecoveryScore(
            task_settings, obstacles, bands, start_budget, macro_ramp=macro_ramp, motion_quality=motion_quality
        )
        self.identity = dict(
            contract_id=CONTRACT_ID,
            controller_abi=self.adapter.identity,
            mission_target_source=MISSION_TARGET_SOURCE,
            task_settings=asdict(task_settings),
            obstacles=deepcopy(obstacles),
            recovery_bands=asdict(bands),
            start_budget=asdict(start_budget),
            motion_quality=deepcopy(motion_quality),
            macro_ramp=deepcopy(macro_ramp),
            runtime_identity=deepcopy(runtime_identity),
        )
        self.epoch_s = 0.0
        self.reward_state = RewardState()
        self.current_observation = None
        self.done, self.closed = True, False

    def _sample(self, view, info):
        sample = info.get("physical_sample")
        if isinstance(sample, PhysicalSample):
            return sample
        if isinstance(sample, dict):
            return PhysicalSample(**sample)
        raise UnknownTaskData("Missing independent physical sample")

    def _abort(self):
        self.done, self.current_observation = True, None
        self.close()

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if self.closed:
            raise RuntimeError("Environment closed")
        self.done = True
        self.adapter.reset()
        try:
            view, info = self.backend.reset(seed=seed)
            physical = self._sample(view, info)
            backend_reset = dict(info, physical_sample=asdict(physical))
            warmup = [dict(stamp_s=physical.stamp_s, decision_stamp_s=physical.decision_stamp_s)]
            self.adapter.observe(view, elapsed_s=0.0)
            for _ in range(4):
                result = self.adapter.project([0.0, 0.0])
                if result.next_state.final_latched:
                    raise UnknownTaskData("Warmup source or authority STOP")
                view, _, term, trunc, info = self.backend.advance_reference(0.0, 0.0, self.settings.interval_s)
                physical = self._sample(view, info)
                if term or trunc:
                    raise UnknownTaskData("Backend ended during reset warmup")
                self.adapter.observe(view, elapsed_s=0.0)
                warmup.append(dict(stamp_s=physical.stamp_s, decision_stamp_s=physical.decision_stamp_s))
            self.adapter.state = ProjectionState()
            self.adapter.previous_proposal = (0.0, 0.0)
            self.adapter.previous_accepted = (0.0, 0.0)
            initial_estimate = info.get("estimator_audit", view.get("estimator_audit"))
            initial = self.scorer.reset(
                physical,
                estimated_start_pose=(initial_estimate["pose"] if initial_estimate is not None else None),
            )
            self.epoch_s = physical.decision_stamp_s
            self.reward_state = RewardState(highest_seen_progress_m=max(0.0, initial["progress_m"]))
            self.current_observation = self.adapter.observation(0.0)
            self.done = False
            return self.current_observation.copy(), dict(
                info,
                physical_sample=asdict(physical),
                backend_reset=backend_reset,
                warmup=dict(real_frames=5, source_frames=warmup, replay_rows=0, zero_advances=4),
                task_initial=dict(initial, physical_sample=asdict(physical)),
                task_contract_id=CONTRACT_ID,
                abi_sha256=self.adapter.identity["abi_sha256"],
            )
        except Exception:
            self._abort()
            raise

    def step(self, action):
        if self.done or self.closed:
            raise RuntimeError("Reset before stepping a terminal or closed environment")
        before = self.current_observation.copy()
        try:
            projected = self.adapter.project(action)
            trace = self.adapter.trace(projected)
            if projected.reason in ("stale_source", "invalid_input", "invalid_state", "authority_or_fault", "stop_latched"):
                self.backend.advance_reference(0.0, 0.0, self.settings.interval_s)
                raise UnknownTaskData(f"Current source invalid ({projected.reason}); STOP and no replay transition")
            view, _, backend_terminal, backend_truncated, info = self.backend.advance_reference(
                *projected.final_body_reference, self.settings.interval_s
            )
            physical = self._sample(view, info)
            elapsed = physical.decision_stamp_s - self.epoch_s
            progress = self.scorer.geometry(physical)["progress_m"]
            target = MotionTarget(self.config.mission.target(elapsed, progress), 0.0)
            outcome = self.scorer.update(physical, target)
            outcome.update(
                contract_id=CONTRACT_ID,
                motion_target_source=MISSION_TARGET_SOURCE,
                inherited_geometry_scorer="LatchedRecoveryScore",
                mission_target=asdict(target),
            )
            if projected.next_state.final_latched:
                outcome.update(task_success=False, terminated=True, termination_reason="reference_intervention")
            if backend_terminal and not outcome["terminated"]:
                raise UnknownTaskData("Unclassified backend terminal")
            if elapsed >= self.config.mission.deadline_s - 1e-8:
                reason = EndReason.INTRINSIC_DEADLINE
                elapsed = max(elapsed, self.config.mission.deadline_s)
            elif outcome["task_success"]:
                reason = EndReason.SUCCESS
            elif outcome["terminated"]:
                reason = EndReason.PHYSICAL_FAILURE
            elif backend_truncated:
                reason = EndReason.EXTERNAL_SAMPLING
            else:
                reason = EndReason.ONGOING
            result = score_reward(
                self.config.reward,
                self.reward_state,
                RewardLabels(
                    elapsed,
                    outcome["progress_m"],
                    outcome["cross_track_m"],
                    outcome["heading_error_rad"],
                    outcome["target_speed_error_m_s"],
                    tuple(trace["accepted_action_normalized"]),
                    outcome["stability_cost"],
                    reason,
                ),
            )
            self.reward_state = result.next_state
            outcome.update(
                terminated=result.end.terminated,
                truncated=result.end.truncated,
                end_reason=result.end_reason.value,
                bootstrap=result.end.bootstrap,
                right_censored=result.end.truncated,
                task_success=result.end_reason is EndReason.SUCCESS,
            )
            if result.end_reason is EndReason.INTRINSIC_DEADLINE:
                outcome["termination_reason"] = "intrinsic_deadline"
            elif backend_truncated and not result.end.terminated:
                outcome["termination_reason"] = "external_cutoff"
            self.current_observation = self.adapter.observe(view, elapsed_s=elapsed)
            self.done = result.end.terminated or result.end.truncated
        except Exception:
            self._abort()
            raise
        return self.current_observation.copy(), result.total, result.end.terminated, result.end.truncated, dict(
            info,
            physical_sample=asdict(physical),
            task=outcome,
            reward_terms=dict(result.terms),
            reward_state=asdict(self.reward_state),
            task_contract_id=CONTRACT_ID,
            abi_sha256=self.adapter.identity["abi_sha256"],
            observation=before.tolist(),
            next_observation=self.current_observation.tolist(),
            requested_scalar_action=trace["replay_action"],
            replay_action=trace["replay_action"],
            reference_trace=trace,
            truth_used_for_guidance=False,
        )

    def require_checkpoint(self, candidate):
        if candidate != self.identity:
            raise ValueError("Full v5 environment identity mismatch")

    def close(self):
        if not self.closed:
            self.done, self.closed = True, True
            self.backend.close()
