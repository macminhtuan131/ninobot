from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
import yaml

from nino_ai.config_loader import GazeboTaskConfig, load_experiment_config
from nino_ai.contracts import OperatingEnvelope
from nino_ai.dec_ladrc_drive import (
    DecLadrcConfig,
    DecLadrcCore,
    DecoupledBodyADRC,
    clamp,
)
from nino_ai.gazebo_env import (
    CorridorPoseEstimate,
    DriveDiagnosticsTracker,
    NinoAIGazeboEnv,
    NominalPathFollower,
    PathFollowerConfig,
    _read_effort_drive_sat_limit,
)

NINO_AI_ROOT = Path(__file__).resolve().parents[1]
DEC_LADRC_YAML = NINO_AI_ROOT / "config" / "dec_ladrc_gen3_1000hz.yaml"
CONTROLLERS_1000HZ_YAML = NINO_AI_ROOT / "config" / "controllers_1000hz.yaml"
LAUNCH_PATH = NINO_AI_ROOT / "launch" / "nino_ai_gazebo.launch.py"
BASE_EXPERIMENT_YAML = NINO_AI_ROOT / "config" / "gazebo_gen2_randomized_20hz.yaml"


def _simulate_planar_plant(
    core: DecLadrcCore,
    *,
    linear_cmd: float,
    angular_cmd: float,
    steps: int = 1500,
    dt: float = 0.001,
    mass_eff: float = 5.59,
    yaw_inertia_eff: float = 0.120,
    disturbance_wheel_torques: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float, list[list[float]]]:
    r = core.config.wheel_radius
    L = core.config.wheel_separation
    v = 0.0
    w = 0.0
    history: list[list[float]] = []

    for _ in range(steps):
        omega_l = (v - 0.5 * L * w) / r
        omega_r = (v + 0.5 * L * w) / r
        tau = core.step(linear_cmd, angular_cmd, [omega_l, omega_r], dt)
        history.append(list(tau))

        tau_l_net = tau[0] + disturbance_wheel_torques[0]
        tau_r_net = tau[1] + disturbance_wheel_torques[1]
        tau_c = tau_r_net + tau_l_net
        tau_d = tau_r_net - tau_l_net

        v += (tau_c / (r * mass_eff)) * dt
        w += (tau_d * L / (2.0 * r * yaw_inertia_eff)) * dt

    return v, w, history


def test_dec_ladrc_config_validation() -> None:
    cfg = DecLadrcConfig()
    assert cfg.wheel_radius == pytest.approx(0.0625)
    assert cfg.wheel_separation == pytest.approx(0.34273666)
    assert cfg.mass_eff == pytest.approx(5.59)
    assert cfg.yaw_inertia_eff == pytest.approx(0.120)
    assert cfg.control_rate == pytest.approx(1000.0)

    positive_fields = (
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
    )
    for field_name in positive_fields:
        for bad_val in (0.0, -1.0, float("nan"), float("inf"), True):
            with pytest.raises(ValueError):
                DecLadrcConfig(**{field_name: bad_val})


def test_dec_ladrc_step_response_linear_and_yaw() -> None:
    core_linear = DecLadrcCore(DecLadrcConfig())
    v_lin, w_lin, _ = _simulate_planar_plant(
        core_linear,
        linear_cmd=0.75,
        angular_cmd=0.0,
        steps=2000,
    )
    assert v_lin == pytest.approx(0.75, abs=0.015)
    assert w_lin == pytest.approx(0.0, abs=0.01)

    core_yaw = DecLadrcCore(DecLadrcConfig())
    v_yaw, w_yaw, _ = _simulate_planar_plant(
        core_yaw,
        linear_cmd=0.75,
        angular_cmd=0.5,
        steps=2000,
    )
    assert v_yaw == pytest.approx(0.75, abs=0.015)
    assert w_yaw == pytest.approx(0.5, abs=0.015)


def test_dec_ladrc_rejects_asymmetric_external_yaw_disturbance() -> None:
    core = DecLadrcCore(DecLadrcConfig())
    v_out, w_out, _ = _simulate_planar_plant(
        core,
        linear_cmd=0.75,
        angular_cmd=0.0,
        steps=2500,
        disturbance_wheel_torques=(0.20, -0.20),
    )
    assert v_out == pytest.approx(0.75, abs=0.02)
    assert abs(w_out) < 0.02

    _, d_omega_hat = core.adrc.disturbance_body
    # Applied disturbance tau_d_ext = -0.20 - 0.20 = -0.40 N.m -> LESO estimates ~ -0.40 N.m.
    assert d_omega_hat == pytest.approx(-0.40, abs=0.05)


def test_dec_ladrc_torque_slew_and_failsafe_guards() -> None:
    cfg = DecLadrcConfig(max_velocity_control_torque=2.0, max_effort_rate=10.0)
    core = DecLadrcCore(cfg)
    dt = 0.001

    prev = [0.0, 0.0]
    for _ in range(200):
        tau = core.step(1.5, 2.0, [0.0, 0.0], dt)
        assert all(abs(val) <= 2.0 + 1e-9 for val in tau)
        assert all(abs(val - old) <= 10.0 * dt + 1e-9 for val, old in zip(tau, prev))
        prev = tau

    # Startup stale and missing wheel-state behavior must stay at zero without creep.
    fresh_core = DecLadrcCore(cfg)
    assert fresh_core.step(0.5, 0.2, [0.0, 0.0], dt, have_wheel_state=False) == [0.0, 0.0]
    assert fresh_core.step(0.5, 0.2, [0.0, 0.0], dt, command_is_fresh=False) == [0.0, 0.0]

    # Non-finite / non-positive dt failsafes must reset LESO and return [0.0, 0.0].
    assert core.step(0.75, 0.0, [0.0, 0.0], 0.0) == [0.0, 0.0]
    assert core.step(0.75, 0.0, [0.0, 0.0], -0.001) == [0.0, 0.0]
    assert core.step(float("nan"), 0.0, [0.0, 0.0], dt) == [0.0, 0.0]
    assert core.step(0.75, 0.0, [float("inf"), 0.0], dt) == [0.0, 0.0]
    assert not core.adrc.initialized
    assert core.adrc.disturbance_body == (0.0, 0.0)


def test_dec_ladrc_compute_performance() -> None:
    core = DecLadrcCore(DecLadrcConfig())
    steps = 2000
    t0 = time.perf_counter()
    for i in range(steps):
        omega = 5.0 * clamp(i / 500.0, 0.0, 1.0)
        core.step(0.75, 0.25, [omega, omega + 0.2], 0.001)
    elapsed_s = time.perf_counter() - t0
    per_step_ms = (elapsed_s / steps) * 1000.0
    assert per_step_ms < 0.1


def test_dec_ladrc_yaml_and_config_validation() -> None:
    assert DEC_LADRC_YAML.is_file()
    raw = yaml.safe_load(DEC_LADRC_YAML.read_text(encoding="utf-8"))
    params = raw["effort_drive"]["ros__parameters"]
    assert params["use_sim_time"] is True
    assert params["control_rate"] == pytest.approx(1000.0)
    assert params["mass_eff"] == pytest.approx(5.59)
    assert params["yaw_inertia_eff"] == pytest.approx(0.120)
    assert params["omega_c_linear"] == pytest.approx(32.0)
    assert params["omega_o_linear"] == pytest.approx(96.0)
    assert params["omega_c_yaw"] == pytest.approx(100.0)
    assert params["omega_o_yaw"] == pytest.approx(240.0)
    assert _read_effort_drive_sat_limit(DEC_LADRC_YAML) == pytest.approx(2.0)

    cfg = DecLadrcConfig(
        wheel_radius=params["wheel_radius"],
        wheel_separation=params["wheel_separation"],
        mass_eff=params["mass_eff"],
        yaw_inertia_eff=params["yaw_inertia_eff"],
        omega_c_linear=params["omega_c_linear"],
        omega_o_linear=params["omega_o_linear"],
        omega_c_yaw=params["omega_c_yaw"],
        omega_o_yaw=params["omega_o_yaw"],
        disturbance_torque_limit_linear=params["disturbance_torque_limit_linear"],
        disturbance_torque_limit_yaw=params["disturbance_torque_limit_yaw"],
        max_wheel_speed=params["max_wheel_speed"],
        max_wheel_acceleration=params["max_wheel_acceleration"],
        max_wheel_torque=params["max_wheel_torque"],
        max_velocity_control_torque=params["max_velocity_control_torque"],
        max_effort_rate=params["max_effort_rate"],
        command_timeout=params["command_timeout"],
        control_rate=params["control_rate"],
        odom_publish_rate=params["odom_publish_rate"],
        torque_status_publish_rate=params["torque_status_publish_rate"],
    )
    assert cfg == DecLadrcConfig()

    assert GazeboTaskConfig().inner_loop == "pi"
    assert GazeboTaskConfig(inner_loop="dec_ladrc").inner_loop == "dec_ladrc"
    for invalid_loop in ("", "lqr", "adrc"):
        with pytest.raises(ValueError):
            GazeboTaskConfig(inner_loop=invalid_loop)

    env = NinoAIGazeboEnv(envelope=OperatingEnvelope(), inner_loop="dec_ladrc")
    assert env.inner_loop == "dec_ladrc"
    with pytest.raises(ValueError):
        NinoAIGazeboEnv(envelope=OperatingEnvelope(), inner_loop="invalid")


def test_diagnostics_compatibility_and_launch_conditions() -> None:
    tracker = DriveDiagnosticsTracker(wheel_radius=0.0625, sat_limit=2.0)
    labels = [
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
    ]
    tracker.append_from_array(
        [
            0.02, 0.75, 0.0, 0.75, 0.0, 1.0, 1.0, 12.0, 12.0, 11.8, 11.9,
            2.0, 1.5, 0.0, 0.0, 2.0, 1.5, 0.5, 0.5, 1.0, 1.0, 1.0, 0.0, 1.0, 0.1, -0.05,
        ],
        labels=labels,
    )
    tracker.append_from_array(
        [
            0.04, 0.75, 0.0, 0.75, 0.0, 1.0, 1.0, 12.0, 12.0, 12.0, 12.0,
            1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.1, 0.0,
        ],
        labels=labels,
    )
    metrics = tracker.compute_metrics()
    assert metrics["sat_pct"] == pytest.approx(50.0)
    assert metrics["slew_pct"] == pytest.approx(50.0)

    launch_text = LAUNCH_PATH.read_text(encoding="utf-8")
    assert "inner_loop" in launch_text
    assert "nino_ai.dec_ladrc_drive" in launch_text


def test_system_python3_launch_and_importability() -> None:
    sys_python = Path("/usr/bin/python3")
    if not sys_python.exists():
        pytest.skip("/usr/bin/python3 not available")

    cmd = [
        "bash",
        "-c",
        (
            "source /opt/ros/jazzy/setup.bash && "
            f"PYTHONPATH={NINO_AI_ROOT} /usr/bin/python3 -W error -c "
            "\"import nino_ai.dec_ladrc_drive as d; "
            "assert d.DecLadrcCore is not None and d.DecoupledBodyADRC is not None\" && "
            f"PYTHONPATH={NINO_AI_ROOT} /usr/bin/python3 -W error -m nino_ai.dec_ladrc_drive --help"
        ),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False, env=os.environ.copy())
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    assert "Dec-LADRC" in res.stdout


def test_controllers_1000hz_yaml_validity() -> None:
    assert CONTROLLERS_1000HZ_YAML.is_file()
    raw = yaml.safe_load(CONTROLLERS_1000HZ_YAML.read_text(encoding="utf-8"))
    cm_params = raw["controller_manager"]["ros__parameters"]
    assert cm_params["update_rate"] == 1000
    assert cm_params["use_sim_time"] is True
    assert cm_params["enforce_command_limits"] is True
    assert cm_params["joint_state_broadcaster"]["type"] == "joint_state_broadcaster/JointStateBroadcaster"
    assert cm_params["wheel_effort_controller"]["type"] == "effort_controllers/JointGroupEffortController"
    assert raw["wheel_effort_controller"]["ros__parameters"]["joints"] == [
        "left_wheel_joint",
        "right_wheel_joint",
    ]
    assert raw["joint_state_broadcaster"]["ros__parameters"]["update_rate"] == 500


def test_urdf_file_and_max_nominal_yaw_config_propagation(tmp_path: Path) -> None:
    assert GazeboTaskConfig().max_nominal_yaw_rad_s is None
    assert GazeboTaskConfig(max_nominal_yaw_rad_s=0.60).max_nominal_yaw_rad_s == pytest.approx(0.60)
    for bad_yaw in (0.0, -0.5, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            GazeboTaskConfig(max_nominal_yaw_rad_s=bad_yaw)
        with pytest.raises(ValueError):
            PathFollowerConfig(max_nominal_yaw_rad_s=bad_yaw)
        with pytest.raises(ValueError):
            NinoAIGazeboEnv(envelope=OperatingEnvelope(), max_nominal_yaw_rad_s=bad_yaw)
    with pytest.raises(ValueError):
        NinoAIGazeboEnv(envelope=OperatingEnvelope(), urdf_file="   ")

    fake_urdf = tmp_path / "custom_nino.urdf.xacro"
    fake_urdf.write_text("<robot name='nino'/>\n", encoding="utf-8")

    raw_cfg = yaml.safe_load(BASE_EXPERIMENT_YAML.read_text(encoding="utf-8"))
    raw_cfg["gazebo"]["urdf_file"] = str(fake_urdf)
    raw_cfg["gazebo"]["max_nominal_yaw_rad_s"] = 0.60
    raw_cfg["gazebo"]["inner_loop"] = "dec_ladrc"
    raw_cfg["gazebo"]["effort_drive_config"] = str(DEC_LADRC_YAML)

    cfg_path = tmp_path / "exp_gen3.yaml"
    cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")

    loaded = load_experiment_config(cfg_path)
    assert loaded.gazebo.urdf_file == str(fake_urdf.resolve())
    assert loaded.gazebo.max_nominal_yaw_rad_s == pytest.approx(0.60)
    assert loaded.gazebo.inner_loop == "dec_ladrc"

    env = NinoAIGazeboEnv.from_experiment_config(loaded)
    assert env.urdf_file == fake_urdf.resolve()
    assert env.max_nominal_yaw_rad_s == pytest.approx(0.60)
    assert env.path_follower.config.max_nominal_yaw_rad_s == pytest.approx(0.60)


def _ros_subprocess_env(*, include_install_pkgs: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    ros_site = "/opt/ros/jazzy/lib/python3.12/site-packages"
    if Path(ros_site).is_dir():
        existing_pp = env.get("PYTHONPATH", "")
        entries = [p for p in existing_pp.split(os.pathsep) if p]
        if ros_site not in entries:
            entries.append(ros_site)
        env["PYTHONPATH"] = os.pathsep.join(entries)
    if include_install_pkgs:
        repo_root = NINO_AI_ROOT.parents[1]
        prefixes = [
            str(repo_root / "install" / pkg)
            for pkg in ("nino_control", "nino_description")
            if (repo_root / "install" / pkg).is_dir()
        ]
        existing_ament = env.get("AMENT_PREFIX_PATH", "")
        env["AMENT_PREFIX_PATH"] = os.pathsep.join(
            prefixes + ([existing_ament] if existing_ament else [])
        )
    return env


def test_start_ros_session_passes_urdf_file(tmp_path: Path) -> None:
    if not Path("/opt/ros/jazzy/lib/python3.12/site-packages").is_dir():
        pytest.skip("ROS 2 Jazzy python packages not available")

    fake_urdf = tmp_path / "env_urdf.xacro"
    fake_urdf.write_text("<robot name='nino'/>\n", encoding="utf-8")
    asset_urdf = tmp_path / "asset_urdf.xacro"
    asset_urdf.write_text("<robot name='nino'/>\n", encoding="utf-8")
    world_sdf = tmp_path / "long_hall.sdf"
    world_sdf.write_text("<sdf version='1.8'/>\n", encoding="utf-8")

    script = f"""
import subprocess
from pathlib import Path
from nino_ai.contracts import OperatingEnvelope
from nino_ai.gazebo_env import NinoAIGazeboEnv
from nino_ai.ood_worlds import GeneratedWorldAssets

env = NinoAIGazeboEnv(
    envelope=OperatingEnvelope(),
    inner_loop="dec_ladrc",
    urdf_file={str(fake_urdf)!r},
)
captured = []

class _Sentinel(RuntimeError):
    pass

def fake_popen(cmd, **kwargs):
    captured.append(list(cmd))
    raise _Sentinel("captured")

subprocess.Popen = fake_popen
try:
    for urdf_xacro, name in ((None, "s1"), (Path({str(asset_urdf)!r}), "s2")):
        try:
            env._start_ros_session(
                GeneratedWorldAssets(world_key="long_hall", world_sdf=Path({str(world_sdf)!r}), urdf_xacro=urdf_xacro),
                Path({str(tmp_path)!r}) / name,
            )
        except _Sentinel:
            pass
finally:
    env.close()

assert f"urdf_file:={str(fake_urdf.resolve())}" in captured[0], captured[0]
assert "inner_loop:=dec_ladrc" in captured[0], captured[0]
assert f"urdf_file:={str(asset_urdf)}" in captured[1], captured[1]
"""
    res = subprocess.run(
        [sys.executable, "-W", "error", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_ros_subprocess_env(),
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"


def test_nominal_path_follower_max_nominal_yaw_cap() -> None:
    pose = CorridorPoseEstimate(
        x_m=2.0,
        y_m=-0.25,
        yaw_rad=-0.40,
        v_m_s=0.75,
        yaw_rate_rad_s=0.0,
        scan_valid=True,
    )

    gen2_envelope = OperatingEnvelope()
    unbounded_gen2 = NominalPathFollower(PathFollowerConfig())
    _, yaw_gen2 = unbounded_gen2.compute_command(pose, elapsed_s=2.0, envelope=gen2_envelope)
    assert yaw_gen2 == pytest.approx(gen2_envelope.max_yaw_rad_s - 1e-6)

    gen3_envelope = OperatingEnvelope(max_yaw_rad_s=1.80, wheel_speed_m_s=1.0)
    unbounded_gen3 = NominalPathFollower(PathFollowerConfig())
    _, yaw_unbounded = unbounded_gen3.compute_command(pose, elapsed_s=2.0, envelope=gen3_envelope)
    assert yaw_unbounded > 1.0

    capped = NominalPathFollower(PathFollowerConfig(max_nominal_yaw_rad_s=0.60))
    _, yaw_capped = capped.compute_command(pose, elapsed_s=2.0, envelope=gen3_envelope)
    assert yaw_capped == pytest.approx(0.60 - 1e-6)
    assert yaw_capped < yaw_unbounded


def test_launch_context_selects_controllers_file_by_inner_loop() -> None:
    repo_root = NINO_AI_ROOT.parents[1]
    if not (repo_root / "install" / "nino_control").is_dir() or not (repo_root / "install" / "nino_description").is_dir():
        pytest.skip("nino_control/nino_description install prefixes not present")
    if not Path("/opt/ros/jazzy/lib/python3.12/site-packages").is_dir():
        pytest.skip("ROS 2 Jazzy python packages not available")

    script = f"""
import importlib.util
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node

spec = importlib.util.spec_from_file_location("nino_ai_gazebo_launch", {str(LAUNCH_PATH)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

ld = mod.generate_launch_description()
rsp = next(e for e in ld.entities if isinstance(e, Node) and e._Node__package == "robot_state_publisher")
param_val = next(iter(rsp._Node__parameters[0].values()))
cmd_subst = param_val.value[0]

def eval_urdf(inner_loop: str, controllers_file: str = "") -> str:
    ctx = LaunchContext()
    for act in ld.entities:
        if isinstance(act, DeclareLaunchArgument):
            act.execute(ctx)
    ctx.launch_configurations["inner_loop"] = inner_loop
    ctx.launch_configurations["controllers_file"] = controllers_file
    return cmd_subst.perform(ctx)

urdf_dec = eval_urdf("dec_ladrc")
assert {str(CONTROLLERS_1000HZ_YAML)!r} in urdf_dec

urdf_pi = eval_urdf("pi")
assert "nino_control/share/nino_control/config/controllers.yaml" in urdf_pi
assert {str(CONTROLLERS_1000HZ_YAML)!r} not in urdf_pi

urdf_override = eval_urdf("pi", controllers_file="/tmp/custom_controllers.yaml")
assert "/tmp/custom_controllers.yaml" in urdf_override
"""
    res = subprocess.run(
        [sys.executable, "-W", "error", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=_ros_subprocess_env(include_install_pkgs=True),
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
