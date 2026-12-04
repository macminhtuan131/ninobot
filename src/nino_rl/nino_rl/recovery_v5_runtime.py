"""Simulator factories for the v5 2D residual actor ABI. Construction never starts Gazebo."""
from . import recovery_runner as prior
from .recovery_v5_bank import CONFIG
from .recovery_v5_contract import load_config
from .recovery_v5_environment import CONTRACT_ID, V5Env
from .recovery_contract import StartBudget
from .recovery_task import RecoveryBands
from .unknown_step_runtime import TaskSettings


def runtime_configuration(config, layout):
    controller, guidance, protocol, condition = prior.runtime_configuration(config, layout)
    v5 = load_config(CONFIG)
    controller["purpose"] = CONTRACT_ID
    controller["backend"]["scenario_id"] = CONTRACT_ID
    # Align controller reference_limits with v5 expanded yaw & wheel-slew envelope.
    controller["reference_limits"] = dict(
        controller["reference_limits"],
        max_forward_m_s=v5.projection.forward_m_s,
        max_yaw_rad_s=v5.projection.yaw_rad_s,
        max_wheel_m_s=v5.projection.wheel_speed_m_s,
        max_wheel_accel_m_s2=v5.projection.wheel_acceleration_m_s2,
        separation_m=v5.projection.separation_m,
    )
    guidance["baseline_id"] = CONTRACT_ID + "_causal_follower"
    protocol["protocol_id"] = CONTRACT_ID
    condition["scenario"] = CONTRACT_ID
    for block in (controller["backend"], controller["task"], protocol):
        block["horizon_s"] = config["horizon_s"] + 1.0
        block["command_until_s"] = config["horizon_s"] + 1.0
    return controller, guidance, protocol, condition


def make_environment(config, layout, envelope, backend, controller=None, *, v5_config=None):
    c, g, protocol, condition = runtime_configuration(config, layout)
    return V5Env(
        v5_config or load_config(CONFIG),
        controller or c,
        backend,
        TaskSettings(**layout["task_settings"]),
        layout["obstacles"],
        RecoveryBands(**config["recovery_bands"]),
        StartBudget(**config["start_budget"]),
        runtime_identity=dict(guidance=g, protocol=protocol, condition=condition),
        macro_ramp=layout.get("macro_ramp"),
        motion_quality=config["motion_quality"],
    )


def make_backend(config, layout, envelope, output, *, maximum_launches):
    from .recovery_startup import RecoveryBackend
    from .reliable_episode import EpisodeLifecycle

    c, g, protocol, condition = runtime_configuration(config, layout)
    limits = dict(
        training_episodes_per_seed_maximum=maximum_launches,
        observer_start_deadline_s=15.0,
        feedback_deadline_s=5.0,
        observer_ipc_grace_s=1.0,
        maximum_support_age_ns=40_000_000,
    )
    return EpisodeLifecycle(
        c,
        output / "episodes",
        layout["world"],
        g,
        protocol,
        condition,
        limits,
        backend_factory=lambda *args: RecoveryBackend(*args, expected_envelope=envelope),
    )
