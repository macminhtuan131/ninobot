"""Standalone headless Gazebo Sim launch file for NinoAI evaluation and training."""

from functools import partial
import os
from pathlib import Path

from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    LogInfo,
    RegisterEventHandler,
    SetEnvironmentVariable,
    Shutdown,
    UnsetEnvironmentVariable,
)
from launch.conditions import IfCondition
from launch.event_handlers import OnProcessExit
from launch.substitutions import (
    Command,
    EnvironmentVariable,
    EqualsSubstitution,
    IfElseSubstitution,
    LaunchConfiguration,
    PathJoinSubstitution,
)
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackagePrefix, FindPackageShare

NINO_AI_ROOT = Path(__file__).resolve().parents[1]

SNAP_DESKTOP_ENVIRONMENT = (
    "GDK_PIXBUF_MODULEDIR",
    "GDK_PIXBUF_MODULE_FILE",
    "GIO_LAUNCHED_DESKTOP_FILE",
    "GIO_MODULE_DIR",
    "GSETTINGS_SCHEMA_DIR",
    "GTK_EXE_PREFIX",
    "GTK_IM_MODULE_FILE",
    "GTK_MODULES",
    "GTK_PATH",
    "LOCPATH",
    "SNAP",
    "SNAP_ARCH",
    "SNAP_COMMON",
    "SNAP_CONTEXT",
    "SNAP_COOKIE",
    "SNAP_DATA",
    "SNAP_EUID",
    "SNAP_INSTANCE_NAME",
    "SNAP_LAUNCHER_ARCH_TRIPLET",
    "SNAP_LIBRARY_PATH",
    "SNAP_NAME",
    "SNAP_REAL_HOME",
    "SNAP_REVISION",
    "SNAP_UID",
    "SNAP_USER_COMMON",
    "SNAP_USER_DATA",
    "SNAP_VERSION",
    "XDG_DATA_HOME",
)
NVIDIA_EGL_VENDOR = Path("/usr/share/glvnd/egl_vendor.d/10_nvidia.json")


def after_required_process(event, context, *, label, success_actions):
    """Stop startup if a required launch process exits with a non-zero code."""
    if event.returncode != 0:
        message = f"{label} failed (exit {event.returncode}); stopping simulation startup"
        return [LogInfo(msg=f"ERROR: {message}"), Shutdown(reason=message)]
    return list(success_actions)


def generate_launch_description():
    package_share = FindPackageShare("nino_description")
    default_urdf_file = PathJoinSubstitution(
        [package_share, "urdf", "nino.urdf.xacro"]
    )
    default_world_sdf = PathJoinSubstitution(
        [package_share, "worlds", LaunchConfiguration("world")]
    )
    resolved_world_sdf = IfElseSubstitution(
        EqualsSubstitution(LaunchConfiguration("world_sdf"), ""),
        if_value=default_world_sdf,
        else_value=LaunchConfiguration("world_sdf"),
    )
    default_effort_drive_config = str(
        NINO_AI_ROOT / "config" / "effort_drive_matched_075ms.yaml"
    )
    default_controllers_file = IfElseSubstitution(
        EqualsSubstitution(LaunchConfiguration("inner_loop"), "dec_ladrc"),
        if_value=str(NINO_AI_ROOT / "config" / "controllers_1000hz.yaml"),
        else_value=PathJoinSubstitution(
            [FindPackageShare("nino_control"), "config", "controllers.yaml"]
        ),
    )
    resolved_controllers_file = IfElseSubstitution(
        EqualsSubstitution(LaunchConfiguration("controllers_file"), ""),
        if_value=default_controllers_file,
        else_value=LaunchConfiguration("controllers_file"),
    )
    bridge_config = PathJoinSubstitution([package_share, "config", "bridge.yaml"])

    robot_description = ParameterValue(
        Command([
            "xacro ",
            LaunchConfiguration("urdf_file"),
            " controllers_file:=",
            resolved_controllers_file,
            " contact_lab:=",
            LaunchConfiguration("contact_lab"),
            " terrain_preview:=",
            LaunchConfiguration("terrain_preview"),
            " caster_wheel_damping:=",
            LaunchConfiguration("caster_wheel_damping"),
        ]),
        value_type=str,
    )

    clean_gz_sim = PathJoinSubstitution(
        [FindPackagePrefix("nino_description"), "lib", "nino_description", "gz_sim_clean"]
    )
    gazebo = ExecuteProcess(
        cmd=[
            clean_gz_sim,
            "-r",
            IfElseSubstitution(
                LaunchConfiguration("headless"), if_value="-s", else_value=""
            ),
            "-v",
            LaunchConfiguration("verbosity"),
            resolved_world_sdf,
            "--force-version",
            "8",
        ],
        name="gazebo",
        output="screen",
        on_exit=Shutdown(),
    )

    spawn_nino = Node(
        package="ros_gz_sim",
        executable="create",
        name="spawn_nino",
        output="screen",
        parameters=[{
            "world": LaunchConfiguration("world_name"),
            "name": "nino",
            "topic": "/robot_description",
            "x": ParameterValue(LaunchConfiguration("spawn_x"), value_type=float),
            "y": ParameterValue(LaunchConfiguration("spawn_y"), value_type=float),
            "z": 0.0,
            "Y": ParameterValue(LaunchConfiguration("spawn_yaw"), value_type=float),
        }],
    )

    controller_spawner = Node(
        package="controller_manager",
        executable="spawner",
        name="control_spawner",
        output="screen",
        arguments=[
            "joint_state_broadcaster",
            "wheel_effort_controller",
            "--controller-manager",
            "/controller_manager",
            "--controller-manager-timeout",
            LaunchConfiguration("controller_startup_timeout"),
            "--switch-timeout",
            LaunchConfiguration("controller_startup_timeout"),
            "--service-call-timeout",
            LaunchConfiguration("controller_startup_timeout"),
            "--activate-as-group",
        ],
    )

    effort_drive = Node(
        package="nino_control",
        executable="effort_drive",
        name="effort_drive",
        output="screen",
        condition=IfCondition(EqualsSubstitution(LaunchConfiguration("inner_loop"), "pi")),
        parameters=[
            LaunchConfiguration("effort_drive_config"),
            {"use_sim_time": True},
        ],
    )

    pythonpath_entries = [str(NINO_AI_ROOT)]
    if os.environ.get("PYTHONPATH"):
        pythonpath_entries.append(os.environ["PYTHONPATH"])
    dec_ladrc_drive = ExecuteProcess(
        cmd=[
            "python3",
            "-m",
            "nino_ai.dec_ladrc_drive",
            "--ros-args",
            "--params-file",
            LaunchConfiguration("effort_drive_config"),
            "-p",
            "use_sim_time:=true",
        ],
        name="effort_drive",
        output="screen",
        condition=IfCondition(EqualsSubstitution(LaunchConfiguration("inner_loop"), "dec_ladrc")),
        additional_env={"PYTHONPATH": os.pathsep.join(pythonpath_entries)},
    )

    ros_domain_id = os.environ.get(
        "ROS_DOMAIN_ID", os.environ.get("NINO_ROS_DOMAIN_ID", "139")
    )

    return LaunchDescription([
        DeclareLaunchArgument(
            "world_sdf",
            default_value="",
            description="Explicit path to an SDF world; falls back to nino_description/worlds/<world>",
        ),
        DeclareLaunchArgument(
            "world",
            default_value="long_hall.sdf",
            description="Fallback world filename in nino_description/worlds",
        ),
        DeclareLaunchArgument(
            "world_name",
            default_value="long_hall",
            description="SDF world name used for spawn and world control bridges",
        ),
        DeclareLaunchArgument(
            "urdf_file",
            default_value=default_urdf_file,
            description="Path to robot URDF/xacro file",
        ),
        DeclareLaunchArgument(
            "controllers_file",
            default_value="",
            description="Path to ros2_control controller YAML (auto-selected by inner_loop when empty)",
        ),
        DeclareLaunchArgument(
            "effort_drive_config",
            default_value=default_effort_drive_config,
            description="Path to effort_drive parameter YAML",
        ),
        DeclareLaunchArgument(
            "inner_loop",
            default_value="pi",
            description="Inner-loop drive controller ('pi' or 'dec_ladrc')",
        ),
        DeclareLaunchArgument(
            "headless",
            default_value="true",
            description="Run Gazebo server without GUI client",
        ),
        DeclareLaunchArgument(
            "verbosity",
            default_value="2",
            description="Gazebo Sim console verbosity (0-4)",
        ),
        DeclareLaunchArgument("contact_lab", default_value="false"),
        DeclareLaunchArgument("terrain_preview", default_value="false"),
        DeclareLaunchArgument("caster_wheel_damping", default_value="0.001"),
        *(DeclareLaunchArgument(k, default_value="0.0") for k in ("spawn_x", "spawn_y", "spawn_yaw")),
        DeclareLaunchArgument(
            "controller_startup_timeout",
            default_value="30",
            description="Startup controller discovery/service/activation timeout (seconds)",
        ),
        SetEnvironmentVariable("ROS_DOMAIN_ID", ros_domain_id),
        SetEnvironmentVariable("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST"),
        SetEnvironmentVariable("GZ_IP", "127.0.0.1"),
        SetEnvironmentVariable(
            "GZ_SIM_RESOURCE_PATH",
            [
                package_share,
                "/..:",
                EnvironmentVariable("GZ_SIM_RESOURCE_PATH", default_value=""),
            ],
        ),
        SetEnvironmentVariable(
            "GZ_SIM_SYSTEM_PLUGIN_PATH",
            [
                EnvironmentVariable("GZ_SIM_SYSTEM_PLUGIN_PATH", default_value=""),
                ":",
                EnvironmentVariable("LD_LIBRARY_PATH", default_value=""),
            ],
        ),
        *[UnsetEnvironmentVariable(name) for name in SNAP_DESKTOP_ENVIRONMENT],
        SetEnvironmentVariable(
            "XDG_DATA_DIRS",
            "/usr/share/ubuntu:/usr/share/gnome:/usr/local/share:"
            "/usr/share:/var/lib/snapd/desktop",
        ),
        SetEnvironmentVariable("QT_LOGGING_RULES", "*.warning=false"),
        *(
            [
                SetEnvironmentVariable(
                    "__EGL_VENDOR_LIBRARY_FILENAMES",
                    str(NVIDIA_EGL_VENDOR),
                )
            ]
            if NVIDIA_EGL_VENDOR.exists()
            else []
        ),
        gazebo,
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            name="robot_state_publisher",
            output="screen",
            parameters=[{"robot_description": robot_description, "use_sim_time": True}],
        ),
        spawn_nino,
        Node(
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="ros_gz_bridge",
            output="screen",
            parameters=[{"config_file": bridge_config}],
        ),
        Node(
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="world_control_bridge",
            output="screen",
            arguments=[
                ["/world/", LaunchConfiguration("world_name"), "/control@ros_gz_interfaces/srv/ControlWorld"],
                [
                    "/world/",
                    LaunchConfiguration("world_name"),
                    "/stats@ros_gz_interfaces/msg/WorldStatistics[gz.msgs.WorldStatistics",
                ],
            ],
        ),
        RegisterEventHandler(
            OnProcessExit(
                target_action=spawn_nino,
                on_exit=partial(
                    after_required_process,
                    label="Robot spawn",
                    success_actions=[controller_spawner],
                ),
            )
        ),
        RegisterEventHandler(
            OnProcessExit(
                target_action=controller_spawner,
                on_exit=partial(
                    after_required_process,
                    label="Controller activation",
                    success_actions=[effort_drive, dec_ladrc_drive],
                ),
            )
        ),
    ])
