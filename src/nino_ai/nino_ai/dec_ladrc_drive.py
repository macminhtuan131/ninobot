"""Hardware-matched 1 kHz Decoupled Linear ADRC (Dec-LADRC) inner-loop drive node.

Pure Python standard library at import time so ROS 2 Jazzy can launch this
module directly via system ``/usr/bin/python3 -m nino_ai.dec_ladrc_drive``
without any virtualenv-only dependencies (no numpy, torch, or scipy).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from math import atan2, cos, exp, isfinite, sin
from typing import Any, Sequence

try:
    import rclpy
    from geometry_msgs.msg import TransformStamped, Twist
    from nav_msgs.msg import Odometry
    from rcl_interfaces.msg import ParameterDescriptor
    from rclpy.node import Node
    from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import JointState
    from std_msgs.msg import Float64MultiArray, MultiArrayDimension
    from std_srvs.srv import Trigger
    from tf2_ros import TransformBroadcaster

    _ROS_AVAILABLE = True
except ImportError:
    rclpy = None  # type: ignore[assignment]
    TransformStamped = Any  # type: ignore[assignment,misc]
    Twist = Any  # type: ignore[assignment,misc]
    Odometry = Any  # type: ignore[assignment,misc]
    ParameterDescriptor = Any  # type: ignore[assignment,misc]
    Node = object  # type: ignore[assignment,misc]
    HistoryPolicy = Any  # type: ignore[assignment,misc]
    QoSProfile = Any  # type: ignore[assignment,misc]
    ReliabilityPolicy = Any  # type: ignore[assignment,misc]
    JointState = Any  # type: ignore[assignment,misc]
    Float64MultiArray = Any  # type: ignore[assignment,misc]
    MultiArrayDimension = Any  # type: ignore[assignment,misc]
    Trigger = Any  # type: ignore[assignment,misc]
    TransformBroadcaster = Any  # type: ignore[assignment,misc]
    _ROS_AVAILABLE = False


URDF_HARD_TORQUE_LIMIT_NM = 12.0
MIN_CONTROL_DT_S = 1.0e-4
MAX_CONTROL_DT_S = 0.02


def clamp(value: float, lower: float, upper: float) -> float:
    """Limit value to the inclusive range [lower, upper]."""
    return max(lower, min(upper, value))


def wheel_angular_targets(
    linear_velocity: float,
    angular_velocity: float,
    wheel_radius: float,
    wheel_separation: float,
) -> tuple[float, float]:
    """Convert base velocity (m/s, rad/s) to left/right wheel rad/s."""
    half_track = 0.5 * wheel_separation
    left = (linear_velocity - angular_velocity * half_track) / wheel_radius
    right = (linear_velocity + angular_velocity * half_track) / wheel_radius
    return left, right


def limit_effort_commands(
    requested: Sequence[float],
    previous: Sequence[float],
    wheel_velocity: Sequence[float],
    dt: float,
    max_effort: float,
    max_effort_rate: float,
    soft_speed_limit: float,
) -> list[float]:
    """Slew-limit wheel effort and prevent torque into a soft wheel speed limit."""
    max_step = max_effort_rate * max(dt, 0.0)
    output: list[float] = []
    for target, old, velocity in zip(requested, previous, wheel_velocity):
        bounded = clamp(target, -max_effort, max_effort)
        effort = clamp(bounded, old - max_step, old + max_step)
        if velocity >= soft_speed_limit and effort > 0.0:
            effort = 0.0
        elif velocity <= -soft_speed_limit and effort < 0.0:
            effort = 0.0
        output.append(effort)
    return output


def integrate_wheel_odometry(
    x: float,
    y: float,
    yaw: float,
    left_velocity: float,
    right_velocity: float,
    wheel_radius: float,
    wheel_separation: float,
    dt: float,
) -> tuple[float, float, float, float, float]:
    """Integrate wheel velocities via midpoint rule and return pose and twist."""
    left_linear = left_velocity * wheel_radius
    right_linear = right_velocity * wheel_radius
    linear = 0.5 * (left_linear + right_linear)
    angular = (right_linear - left_linear) / wheel_separation
    delta_yaw = angular * dt
    midpoint_yaw = yaw + 0.5 * delta_yaw
    distance = linear * dt
    x += distance * cos(midpoint_yaw)
    y += distance * sin(midpoint_yaw)
    yaw = atan2(sin(yaw + delta_yaw), cos(yaw + delta_yaw))
    return x, y, yaw, linear, angular


def _validate_positive_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number, got {value!r}")
    numeric = float(value)
    if not isfinite(numeric) or numeric <= 0.0:
        raise ValueError(f"{name} must be finite and positive, got {value!r}")
    return numeric


@dataclass(frozen=True)
class DecLadrcConfig:
    """Validated parameters for the 1 kHz Dec-LADRC differential-drive controller."""

    wheel_radius: float = 0.0625
    wheel_separation: float = 0.34273666
    mass_eff: float = 5.59
    yaw_inertia_eff: float = 0.120
    omega_c_linear: float = 32.0
    omega_o_linear: float = 96.0
    omega_c_yaw: float = 100.0
    omega_o_yaw: float = 240.0
    disturbance_torque_limit_linear: float = 2.5
    disturbance_torque_limit_yaw: float = 2.0
    max_wheel_speed: float = 15.0
    max_wheel_acceleration: float = 12.0
    max_wheel_torque: float = 12.0
    max_velocity_control_torque: float = 2.0
    max_effort_rate: float = 10.0
    command_timeout: float = 0.5
    control_rate: float = 1000.0
    odom_publish_rate: float = 50.0
    torque_status_publish_rate: float = 50.0

    def __post_init__(self) -> None:
        for field_name in (
            "wheel_radius",
            "wheel_separation",
            "mass_eff",
            "yaw_inertia_eff",
            "omega_c_linear",
            "omega_o_linear",
            "omega_c_yaw",
            "omega_o_yaw",
            "disturbance_torque_limit_linear",
            "disturbance_torque_limit_yaw",
            "max_wheel_speed",
            "max_wheel_acceleration",
            "max_wheel_torque",
            "max_velocity_control_torque",
            "max_effort_rate",
            "command_timeout",
            "control_rate",
            "odom_publish_rate",
            "torque_status_publish_rate",
        ):
            validated = _validate_positive_float(field_name, getattr(self, field_name))
            object.__setattr__(self, field_name, validated)


class DecoupledBodyADRC:
    """Decoupled body-frame (v, Omega) 1st-order LADRC with 2nd-order LESOs + feedforward."""

    def __init__(
        self,
        wheel_radius: float = 0.0625,
        wheel_separation: float = 0.34273666,
        mass_eff: float = 5.59,
        yaw_inertia_eff: float = 0.120,
        omega_c_linear: float = 32.0,
        omega_o_linear: float = 96.0,
        omega_c_yaw: float = 100.0,
        omega_o_yaw: float = 240.0,
        disturbance_torque_limit_linear: float = 2.5,
        disturbance_torque_limit_yaw: float = 2.0,
    ) -> None:
        self.r = _validate_positive_float("wheel_radius", wheel_radius)
        self.L = _validate_positive_float("wheel_separation", wheel_separation)
        self.mass_eff = _validate_positive_float("mass_eff", mass_eff)
        self.yaw_inertia_eff = _validate_positive_float("yaw_inertia_eff", yaw_inertia_eff)
        self.omega_c_linear = _validate_positive_float("omega_c_linear", omega_c_linear)
        self.omega_o_linear = _validate_positive_float("omega_o_linear", omega_o_linear)
        self.omega_c_yaw = _validate_positive_float("omega_c_yaw", omega_c_yaw)
        self.omega_o_yaw = _validate_positive_float("omega_o_yaw", omega_o_yaw)
        self.disturbance_torque_limit_linear = _validate_positive_float(
            "disturbance_torque_limit_linear", disturbance_torque_limit_linear
        )
        self.disturbance_torque_limit_yaw = _validate_positive_float(
            "disturbance_torque_limit_yaw", disturbance_torque_limit_yaw
        )

        self.b0_linear = 1.0 / (self.r * self.mass_eff)
        self.b0_yaw = self.L / (2.0 * self.r * self.yaw_inertia_eff)

        self.z1_v = 0.0
        self.z2_v = 0.0
        self.z1_omega = 0.0
        self.z2_omega = 0.0
        self.initialized = False

    def reset(self, linear_velocity: float = 0.0, angular_velocity: float = 0.0) -> None:
        self.z1_v = float(linear_velocity) if isfinite(linear_velocity) else 0.0
        self.z2_v = 0.0
        self.z1_omega = float(angular_velocity) if isfinite(angular_velocity) else 0.0
        self.z2_omega = 0.0
        self.initialized = False

    @property
    def disturbance_body(self) -> tuple[float, float]:
        """Estimated body-channel disturbance torques (d_v_hat, d_omega_hat) [N.m], bounded."""
        d_v_hat = clamp(
            self.z2_v / self.b0_linear,
            -self.disturbance_torque_limit_linear,
            self.disturbance_torque_limit_linear,
        )
        d_omega_hat = clamp(
            self.z2_omega / self.b0_yaw,
            -self.disturbance_torque_limit_yaw,
            self.disturbance_torque_limit_yaw,
        )
        return (d_v_hat, d_omega_hat)

    def update(
        self,
        target_wheels: Sequence[float],
        target_wheel_accels: Sequence[float],
        measured_wheels: Sequence[float],
        applied_torques: Sequence[float],
        dt: float,
    ) -> list[float]:
        """Advance both body-frame current-estimator LESOs and return [tau_L, tau_R]."""
        if (
            not isfinite(dt)
            or dt <= 0.0
            or len(target_wheels) != 2
            or len(target_wheel_accels) != 2
            or len(measured_wheels) != 2
            or len(applied_torques) != 2
            or not all(
                isfinite(v)
                for v in (
                    *target_wheels,
                    *target_wheel_accels,
                    *measured_wheels,
                    *applied_torques,
                )
            )
        ):
            self.reset()
            return [0.0, 0.0]

        v_ref = 0.5 * self.r * (float(target_wheels[0]) + float(target_wheels[1]))
        w_ref = self.r * (float(target_wheels[1]) - float(target_wheels[0])) / self.L
        a_ref = 0.5 * self.r * (float(target_wheel_accels[0]) + float(target_wheel_accels[1]))
        alpha_ref = (
            self.r * (float(target_wheel_accels[1]) - float(target_wheel_accels[0])) / self.L
        )
        v_meas = 0.5 * self.r * (float(measured_wheels[0]) + float(measured_wheels[1]))
        w_meas = self.r * (float(measured_wheels[1]) - float(measured_wheels[0])) / self.L
        tau_c_exec = float(applied_torques[1]) + float(applied_torques[0])
        tau_d_exec = float(applied_torques[1]) - float(applied_torques[0])

        if not self.initialized:
            self.z1_v = v_meas
            self.z2_v = 0.0
            self.z1_omega = w_meas
            self.z2_omega = 0.0
            self.initialized = True
        else:
            z1_v_pred = self.z1_v + dt * self.z2_v + self.b0_linear * dt * tau_c_exec
            lam_v = exp(-self.omega_o_linear * dt)
            l1_v = 1.0 - lam_v * lam_v
            l2_v = ((1.0 - lam_v) ** 2) / dt
            err_v = v_meas - z1_v_pred
            self.z1_v = z1_v_pred + l1_v * err_v
            max_z2_v = self.b0_linear * self.disturbance_torque_limit_linear
            self.z2_v = clamp(self.z2_v + l2_v * err_v, -max_z2_v, max_z2_v)

            z1_w_pred = self.z1_omega + dt * self.z2_omega + self.b0_yaw * dt * tau_d_exec
            lam_w = exp(-self.omega_o_yaw * dt)
            l1_w = 1.0 - lam_w * lam_w
            l2_w = ((1.0 - lam_w) ** 2) / dt
            err_w = w_meas - z1_w_pred
            self.z1_omega = z1_w_pred + l1_w * err_w
            max_z2_w = self.b0_yaw * self.disturbance_torque_limit_yaw
            self.z2_omega = clamp(self.z2_omega + l2_w * err_w, -max_z2_w, max_z2_w)

        d_v_hat, d_omega_hat = self.disturbance_body
        tau_c = (a_ref + self.omega_c_linear * (v_ref - self.z1_v)) / self.b0_linear - d_v_hat
        tau_d = (alpha_ref + self.omega_c_yaw * (w_ref - self.z1_omega)) / self.b0_yaw - d_omega_hat
        return [0.5 * (tau_c - tau_d), 0.5 * (tau_c + tau_d)]


class DecLadrcCore:
    """Pure-Python inner-loop coordinator around DecoupledBodyADRC."""

    def __init__(self, config: DecLadrcConfig | None = None) -> None:
        self.config = config if config is not None else DecLadrcConfig()
        self.max_torque = min(self.config.max_wheel_torque, URDF_HARD_TORQUE_LIMIT_NM)
        self.max_velocity_torque = min(self.config.max_velocity_control_torque, self.max_torque)
        self.adrc = DecoupledBodyADRC(
            wheel_radius=self.config.wheel_radius,
            wheel_separation=self.config.wheel_separation,
            mass_eff=self.config.mass_eff,
            yaw_inertia_eff=self.config.yaw_inertia_eff,
            omega_c_linear=self.config.omega_c_linear,
            omega_o_linear=self.config.omega_o_linear,
            omega_c_yaw=self.config.omega_c_yaw,
            omega_o_yaw=self.config.omega_o_yaw,
            disturbance_torque_limit_linear=self.config.disturbance_torque_limit_linear,
            disturbance_torque_limit_yaw=self.config.disturbance_torque_limit_yaw,
        )
        self.target_velocity = [0.0, 0.0]
        self.applied_effort = [0.0, 0.0]
        self.last_raw_efforts = [0.0, 0.0]
        self.last_base_efforts = [0.0, 0.0]
        self.last_saturated = [False, False]
        self.last_slew_limited = [False, False]

    def reset(self, wheel_velocities: Sequence[float] | None = None) -> None:
        """Reset reference slew, executed torque memory, and LESO states."""
        self.target_velocity = [0.0, 0.0]
        self.applied_effort = [0.0, 0.0]
        self.last_raw_efforts = [0.0, 0.0]
        self.last_base_efforts = [0.0, 0.0]
        self.last_saturated = [False, False]
        self.last_slew_limited = [False, False]
        if (
            wheel_velocities is not None
            and len(wheel_velocities) == 2
            and all(isfinite(v) for v in wheel_velocities)
        ):
            v = 0.5 * self.config.wheel_radius * (float(wheel_velocities[0]) + float(wheel_velocities[1]))
            w = (
                self.config.wheel_radius
                * (float(wheel_velocities[1]) - float(wheel_velocities[0]))
                / self.config.wheel_separation
            )
            self.adrc.reset(v, w)
        else:
            self.adrc.reset(0.0, 0.0)

    def step(
        self,
        linear_cmd: float,
        angular_cmd: float,
        measured_wheels: Sequence[float],
        dt: float,
        *,
        command_is_fresh: bool = True,
        have_wheel_state: bool = True,
    ) -> list[float]:
        """Advance inner loop by ``dt`` seconds and return bounded wheel torques."""
        if (
            not isfinite(dt)
            or dt <= 0.0
            or not isfinite(linear_cmd)
            or not isfinite(angular_cmd)
            or len(measured_wheels) != 2
            or not all(isfinite(v) for v in measured_wheels)
        ):
            self.reset()
            return [0.0, 0.0]

        measured = [float(measured_wheels[0]), float(measured_wheels[1])]

        if not have_wheel_state:
            self.adrc.reset()
            self.target_velocity = [0.0, 0.0]
            self.last_raw_efforts = [0.0, 0.0]
            self.last_base_efforts = [0.0, 0.0]
            self.last_saturated = [False, False]
            efforts = limit_effort_commands(
                [0.0, 0.0],
                self.applied_effort,
                measured,
                dt,
                self.max_torque,
                self.config.max_effort_rate,
                self.config.max_wheel_speed,
            )
            self.last_slew_limited = [abs(eff) > 1.0e-9 for eff in efforts]
            self.applied_effort = list(efforts)
            return efforts

        linear = float(linear_cmd) if command_is_fresh else 0.0
        angular = float(angular_cmd) if command_is_fresh else 0.0
        zero_command = abs(linear) < 1.0e-9 and abs(angular) < 1.0e-9
        if zero_command:
            # Clear LESO disturbance integrators so zero/stale commands never wind up or creep.
            self.adrc.reset()

        requested_targets = wheel_angular_targets(
            linear,
            angular,
            self.config.wheel_radius,
            self.config.wheel_separation,
        )
        max_step = self.config.max_wheel_acceleration * dt
        target_accels = [0.0, 0.0]
        for index, requested in enumerate(requested_targets):
            bounded_target = clamp(requested, -self.config.max_wheel_speed, self.config.max_wheel_speed)
            delta = clamp(bounded_target - self.target_velocity[index], -max_step, max_step)
            self.target_velocity[index] += delta
            target_accels[index] = delta / dt

        if (
            not command_is_fresh
            and abs(measured[0]) < 1.0e-3
            and abs(measured[1]) < 1.0e-3
            and abs(self.target_velocity[0]) < 1.0e-6
            and abs(self.target_velocity[1]) < 1.0e-6
        ):
            raw_efforts = [0.0, 0.0]
        else:
            raw_efforts = self.adrc.update(
                self.target_velocity,
                target_accels,
                measured,
                self.applied_effort,
                dt,
            )

        self.last_raw_efforts = list(raw_efforts)
        self.last_saturated = [abs(e) >= self.max_velocity_torque for e in raw_efforts]
        base_efforts = [
            clamp(e, -self.max_velocity_torque, self.max_velocity_torque)
            for e in raw_efforts
        ]
        self.last_base_efforts = list(base_efforts)
        efforts = limit_effort_commands(
            base_efforts,
            self.applied_effort,
            measured,
            dt,
            self.max_torque,
            self.config.max_effort_rate,
            self.config.max_wheel_speed,
        )
        self.last_slew_limited = [
            abs(req - eff) > 1.0e-9
            for req, eff in zip(base_efforts, efforts)
        ]
        self.applied_effort = list(efforts)
        return efforts


class _ControlTimingWindow:
    """Read-only control-loop timing accumulator for diagnostics parity."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.count = 0
        self.invalid = 0
        self.fallbacks = 0
        self.long_intervals = 0
        self.future_joints = 0
        self.total = 0.0
        self.minimum: float | None = None
        self.maximum: float | None = None
        self.joint_age_max: float | None = None

    def observe(self, raw_dt: float, joint_age: float | None = None) -> None:
        self.count += 1
        if isfinite(raw_dt):
            self.total += raw_dt
            self.minimum = raw_dt if self.minimum is None else min(self.minimum, raw_dt)
            self.maximum = raw_dt if self.maximum is None else max(self.maximum, raw_dt)
            self.fallbacks += int(raw_dt <= 0.0 or raw_dt > 0.25)
            self.long_intervals += int(raw_dt > 0.004 + 1.0e-9)
        else:
            self.invalid += 1
        if joint_age is not None and isfinite(joint_age):
            self.joint_age_max = (
                joint_age if self.joint_age_max is None else max(self.joint_age_max, joint_age)
            )
            self.future_joints += int(joint_age < -0.001 - 1.0e-9)

    def take(self) -> dict[str, float]:
        values = {
            "control_updates": float(self.count),
            "control_raw_dt_sum_s": float(self.total),
            "control_raw_dt_min_s": self.minimum if self.minimum is not None else -1.0,
            "control_raw_dt_max_s": self.maximum if self.maximum is not None else -1.0,
            "control_dt_fallbacks": float(self.fallbacks),
            "control_dt_invalid": float(self.invalid),
            "control_dt_over_4ms": float(self.long_intervals),
            "control_joint_age_max_s": (
                self.joint_age_max if self.joint_age_max is not None else -1.0
            ),
            "control_future_joint_updates": float(self.future_joints),
        }
        self.reset()
        return values


class DecLadrcDriveNode(Node):
    """ROS 2 Jazzy 1 kHz Dec-LADRC node exposed as ``effort_drive``."""

    def __init__(self) -> None:
        if not _ROS_AVAILABLE:
            raise RuntimeError("ROS 2 Jazzy Python packages (rclpy) are required to run DecLadrcDriveNode")
        super().__init__("effort_drive")

        static_controller = ParameterDescriptor(read_only=True)
        self.declare_parameter("left_wheel_joint", "left_wheel_joint")
        self.declare_parameter("right_wheel_joint", "right_wheel_joint")
        self.declare_parameter("wheel_radius", 0.0625, static_controller)
        self.declare_parameter("wheel_separation", 0.34273666, static_controller)
        self.declare_parameter("mass_eff", 5.59, static_controller)
        self.declare_parameter("yaw_inertia_eff", 0.120, static_controller)
        self.declare_parameter("omega_c_linear", 32.0, static_controller)
        self.declare_parameter("omega_o_linear", 96.0, static_controller)
        self.declare_parameter("omega_c_yaw", 100.0, static_controller)
        self.declare_parameter("omega_o_yaw", 240.0, static_controller)
        self.declare_parameter("disturbance_torque_limit_linear", 2.5, static_controller)
        self.declare_parameter("disturbance_torque_limit_yaw", 2.0, static_controller)
        self.declare_parameter("max_wheel_speed", 15.0)
        self.declare_parameter("max_wheel_acceleration", 12.0, static_controller)
        self.declare_parameter("max_wheel_torque", 12.0, static_controller)
        self.declare_parameter("max_velocity_control_torque", 2.0, static_controller)
        self.declare_parameter("max_effort_rate", 10.0, static_controller)
        self.declare_parameter("command_timeout", 0.5)
        self.declare_parameter("control_rate", 1000.0)
        self.declare_parameter("odom_publish_rate", 50.0)
        self.declare_parameter("torque_status_publish_rate", 50.0)
        self.declare_parameter("odom_topic", "/odom")
        self.declare_parameter("odom_frame_id", "odom")
        self.declare_parameter("base_frame_id", "base_footprint")
        self.declare_parameter("publish_odom_tf", True)
        self.declare_parameter("accept_cmd_vel", True)

        # Optional legacy PI parameters declared so legacy YAML files load cleanly.
        self.declare_parameter("velocity_kp", 0.30)
        self.declare_parameter("velocity_ki", 0.10)
        self.declare_parameter("integral_limit", 4.0)
        self.declare_parameter("torque_command_timeout", 0.25)
        self.declare_parameter("pi_integrator_profile", "conditional_v1")
        self.declare_parameter("accept_torque", False)

        self.left_joint = str(self.get_parameter("left_wheel_joint").value)
        self.right_joint = str(self.get_parameter("right_wheel_joint").value)

        requested_max_torque = float(self.get_parameter("max_wheel_torque").value)
        self.config = DecLadrcConfig(
            wheel_radius=float(self.get_parameter("wheel_radius").value),
            wheel_separation=float(self.get_parameter("wheel_separation").value),
            mass_eff=float(self.get_parameter("mass_eff").value),
            yaw_inertia_eff=float(self.get_parameter("yaw_inertia_eff").value),
            omega_c_linear=float(self.get_parameter("omega_c_linear").value),
            omega_o_linear=float(self.get_parameter("omega_o_linear").value),
            omega_c_yaw=float(self.get_parameter("omega_c_yaw").value),
            omega_o_yaw=float(self.get_parameter("omega_o_yaw").value),
            disturbance_torque_limit_linear=float(
                self.get_parameter("disturbance_torque_limit_linear").value
            ),
            disturbance_torque_limit_yaw=float(
                self.get_parameter("disturbance_torque_limit_yaw").value
            ),
            max_wheel_speed=float(self.get_parameter("max_wheel_speed").value),
            max_wheel_acceleration=float(self.get_parameter("max_wheel_acceleration").value),
            max_wheel_torque=requested_max_torque,
            max_velocity_control_torque=float(
                self.get_parameter("max_velocity_control_torque").value
            ),
            max_effort_rate=float(self.get_parameter("max_effort_rate").value),
            command_timeout=float(self.get_parameter("command_timeout").value),
            control_rate=float(self.get_parameter("control_rate").value),
            odom_publish_rate=float(self.get_parameter("odom_publish_rate").value),
            torque_status_publish_rate=float(
                self.get_parameter("torque_status_publish_rate").value
            ),
        )
        if requested_max_torque > URDF_HARD_TORQUE_LIMIT_NM:
            self.get_logger().info("max_wheel_torque is capped at the URDF limit of 12.0 N.m")

        self.odom_frame = str(self.get_parameter("odom_frame_id").value)
        self.base_frame = str(self.get_parameter("base_frame_id").value)
        self.publish_odom_tf = bool(self.get_parameter("publish_odom_tf").value)
        self.accept_cmd_vel = bool(self.get_parameter("accept_cmd_vel").value)

        self.core = DecLadrcCore(self.config)

        self.effort_publisher = self.create_publisher(
            Float64MultiArray, "/wheel_effort_controller/commands", 10
        )
        self.applied_torque_publisher = self.create_publisher(
            Float64MultiArray, "/wheel_torque_applied", 10
        )
        self.diagnostic_publisher = self.create_publisher(
            Float64MultiArray, "/nino_drive/diagnostics", 100
        )
        self.odom_publisher = self.create_publisher(
            Odometry, str(self.get_parameter("odom_topic").value), 10
        )
        self.tf_broadcaster = (
            TransformBroadcaster(self) if self.publish_odom_tf else None
        )

        self.create_subscription(Twist, "/cmd_vel", self._cmd_vel_callback, 10)
        wheel_state_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            reliability=ReliabilityPolicy.BEST_EFFORT,
        )
        self.create_subscription(
            JointState, "/joint_states", self._joint_state_callback, wheel_state_qos
        )
        self.create_service(Trigger, "/reset_wheel_odometry", self._reset_odometry)

        now_ns = self.get_clock().now().nanoseconds
        self.last_control_ns = now_ns
        self.last_cmd_ns = 0
        self.last_odom_publish_ns = 0
        self.last_torque_status_publish_ns = 0

        self.requested_linear = 0.0
        self.requested_angular = 0.0
        self.wheel_velocity = [0.0, 0.0]
        self.have_wheel_state = False
        self.wheel_state_stamp_ns: int | None = None
        self.control_timing = _ControlTimingWindow()

        self.x = 0.0
        self.y = 0.0
        self.yaw = 0.0

        self.timer = self.create_timer(1.0 / self.config.control_rate, self._control_update)
        self.get_logger().info(
            f"Dec-LADRC effort drive ready at {self.config.control_rate:.0f} Hz "
            f"(b0_v={self.core.adrc.b0_linear:.3f}, b0_w={self.core.adrc.b0_yaw:.3f})"
        )

    def _reset_odometry(self, _request, response):
        """Reset wheel odometry and Dec-LADRC state after an episode reset."""
        self.x = 0.0
        self.y = 0.0
        self.yaw = 0.0
        self.requested_linear = 0.0
        self.requested_angular = 0.0
        self.last_cmd_ns = 0

        self.core.reset()
        self.control_timing.reset()

        now = self.get_clock().now()
        self.last_control_ns = now.nanoseconds
        self._publish_odometry(now, 0.0, 0.0)
        self.last_odom_publish_ns = now.nanoseconds

        response.success = True
        response.message = "Wheel odometry and Dec-LADRC controller state reset to zero"
        return response

    def _cmd_vel_callback(self, message: Twist) -> None:
        if not self.accept_cmd_vel:
            return
        if not isfinite(message.linear.x) or not isfinite(message.angular.z):
            self.get_logger().error("Ignoring non-finite /cmd_vel command")
            return
        self.requested_linear = float(message.linear.x)
        self.requested_angular = float(message.angular.z)
        self.last_cmd_ns = self.get_clock().now().nanoseconds

    def _joint_state_callback(self, message: JointState) -> None:
        velocity_by_name = dict(zip(message.name, message.velocity))
        if self.left_joint not in velocity_by_name or self.right_joint not in velocity_by_name:
            return
        left_v = float(velocity_by_name[self.left_joint])
        right_v = float(velocity_by_name[self.right_joint])
        if not (isfinite(left_v) and isfinite(right_v)):
            return
        self.wheel_velocity = [left_v, right_v]
        self.have_wheel_state = True
        stamp_ns = int(message.header.stamp.sec) * 1_000_000_000 + int(message.header.stamp.nanosec)
        self.wheel_state_stamp_ns = stamp_ns if stamp_ns > 0 else None

    def _control_update(self) -> None:
        now = self.get_clock().now()
        now_ns = now.nanoseconds

        if now_ns == self.last_control_ns:
            return
        if now_ns < self.last_control_ns:
            self.last_control_ns = now_ns
            self.last_odom_publish_ns = min(self.last_odom_publish_ns, now_ns)
            self.last_torque_status_publish_ns = min(self.last_torque_status_publish_ns, now_ns)
            return

        raw_dt = (now_ns - self.last_control_ns) * 1.0e-9
        self.last_control_ns = now_ns
        self.control_timing.observe(
            raw_dt,
            (now_ns - self.wheel_state_stamp_ns) * 1.0e-9
            if self.wheel_state_stamp_ns is not None
            else None,
        )
        dt = clamp(raw_dt, MIN_CONTROL_DT_S, MAX_CONTROL_DT_S)

        command_is_fresh = (
            self.accept_cmd_vel
            and self.last_cmd_ns > 0
            and (now_ns - self.last_cmd_ns) * 1.0e-9 <= self.config.command_timeout
        )
        executed_linear = self.requested_linear if (self.have_wheel_state and command_is_fresh) else 0.0
        executed_angular = self.requested_angular if (self.have_wheel_state and command_is_fresh) else 0.0

        efforts = self.core.step(
            self.requested_linear,
            self.requested_angular,
            self.wheel_velocity,
            dt,
            command_is_fresh=command_is_fresh,
            have_wheel_state=self.have_wheel_state,
        )

        command = Float64MultiArray()
        command.data = efforts
        self.effort_publisher.publish(command)

        torque_status_period_ns = int(1.0e9 / self.config.torque_status_publish_rate)
        if now_ns - self.last_torque_status_publish_ns >= torque_status_period_ns:
            self.applied_torque_publisher.publish(command)
            d_v_hat, d_omega_hat = self.core.adrc.disturbance_body
            timing = self.control_timing.take()
            timing["control_configured_period_s"] = 1.0 / self.config.control_rate
            timing["command_received_sim_s"] = self.last_cmd_ns * 1.0e-9
            base_fields = (
                "sim_time_s",
                "requested_linear_m_s",
                "requested_yaw_rad_s",
                "executed_linear_m_s",
                "executed_yaw_rad_s",
                "speed_scale",
                "filtered_speed_scale",
                "left_target_rad_s",
                "right_target_rad_s",
                "left_actual_rad_s",
                "right_actual_rad_s",
                "left_pi_nm",
                "right_pi_nm",
                "left_residual_nm",
                "right_residual_nm",
                "left_requested_effort_nm",
                "right_requested_effort_nm",
                "left_applied_nm",
                "right_applied_nm",
                "left_limited",
                "right_limited",
                "cmd_fresh",
                "policy_fresh",
                "have_wheel_state",
                "disturbance_linear_nm",
                "disturbance_yaw_nm",
            )
            fields = (*base_fields, *timing.keys())
            diagnostic = Float64MultiArray()
            diagnostic.layout.dim = [
                MultiArrayDimension(label=",".join(fields), size=len(fields), stride=len(fields))
            ]
            base_efforts = self.core.last_base_efforts
            diagnostic.data = [
                float(value)
                for value in (
                    now_ns * 1.0e-9,
                    self.requested_linear,
                    self.requested_angular,
                    executed_linear,
                    executed_angular,
                    1.0,
                    1.0,
                    *self.core.target_velocity,
                    *self.wheel_velocity,
                    *base_efforts,
                    0.0,
                    0.0,
                    *base_efforts,
                    *efforts,
                    float(self.core.last_slew_limited[0]),
                    float(self.core.last_slew_limited[1]),
                    float(command_is_fresh),
                    0.0,
                    float(self.have_wheel_state),
                    d_v_hat,
                    d_omega_hat,
                    *timing.values(),
                )
            ]
            self.diagnostic_publisher.publish(diagnostic)
            self.last_torque_status_publish_ns = now_ns

        if self.have_wheel_state:
            self.x, self.y, self.yaw, odom_linear, odom_angular = integrate_wheel_odometry(
                self.x,
                self.y,
                self.yaw,
                self.wheel_velocity[0],
                self.wheel_velocity[1],
                self.config.wheel_radius,
                self.config.wheel_separation,
                dt,
            )
            odom_period_ns = int(1.0e9 / self.config.odom_publish_rate)
            if now_ns - self.last_odom_publish_ns >= odom_period_ns:
                self._publish_odometry(now, odom_linear, odom_angular)
                self.last_odom_publish_ns = now_ns

    def _publish_odometry(self, stamp: Any, linear: float, angular: float) -> None:
        half_yaw = 0.5 * self.yaw
        orientation_z = sin(half_yaw)
        orientation_w = cos(half_yaw)

        message = Odometry()
        message.header.stamp = stamp.to_msg()
        message.header.frame_id = self.odom_frame
        message.child_frame_id = self.base_frame
        message.pose.pose.position.x = self.x
        message.pose.pose.position.y = self.y
        message.pose.pose.orientation.z = orientation_z
        message.pose.pose.orientation.w = orientation_w
        message.twist.twist.linear.x = linear
        message.twist.twist.angular.z = angular

        message.pose.covariance[0] = 0.02
        message.pose.covariance[7] = 0.02
        message.pose.covariance[14] = 1.0e6
        message.pose.covariance[21] = 1.0e6
        message.pose.covariance[28] = 1.0e6
        message.pose.covariance[35] = 0.05

        message.twist.covariance[0] = 0.02
        message.twist.covariance[7] = 0.02
        message.twist.covariance[14] = 1.0e6
        message.twist.covariance[21] = 1.0e6
        message.twist.covariance[28] = 1.0e6
        message.twist.covariance[35] = 0.05

        self.odom_publisher.publish(message)

        if self.tf_broadcaster is not None:
            transform = TransformStamped()
            transform.header = message.header
            transform.child_frame_id = self.base_frame
            transform.transform.translation.x = self.x
            transform.transform.translation.y = self.y
            transform.transform.rotation.z = orientation_z
            transform.transform.rotation.w = orientation_w
            self.tf_broadcaster.sendTransform(transform)

    def stop(self) -> None:
        """Send zero torque during a clean shutdown."""
        if not self.context.ok():
            return
        message = Float64MultiArray()
        message.data = [0.0, 0.0]
        try:
            self.effort_publisher.publish(message)
        except RuntimeError:
            pass


def main(args: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="nino_ai.dec_ladrc_drive",
        description="1 kHz Decoupled Linear ADRC (Dec-LADRC) effort_drive node.",
    )
    parser.parse_known_args(args)

    if not _ROS_AVAILABLE:
        raise RuntimeError(
            "ROS 2 Jazzy Python packages (rclpy) are not available in this Python environment."
        )

    rclpy.init(args=args)
    node = DecLadrcDriveNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except RuntimeError:
        if rclpy.ok():
            raise
    finally:
        if rclpy.ok():
            node.stop()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
