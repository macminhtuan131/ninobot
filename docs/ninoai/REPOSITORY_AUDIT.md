# NinoAI Repository Audit (Phase A)

**Repository:** `/home/tuanmac/ninorobot`  
**Branch / Commit:** `Collecting-datas` / `8dc4cf0` (`origin/main` = `8dc4cf0`)  
**Audit Date:** `2026-12-04`  
**Hardware Authorization:** `False` (all simulator contracts strictly separated from physical actuation)

Evidence classification tags used throughout `docs/ninoai/`:
- `[VERIFIED-CODE]` Directly inspected in source/config at HEAD `8dc4cf0`.
- `[MEASURED]` Observed in recorded experiment logs, test executions, or real Pi rosbags.
- `[LITERATURE]` Verified in primary peer-reviewed or arXiv publications.
- `[ASSUMPTION]` Engineering/model assumption requiring future physical measurement.
- `[HYPOTHESIS]` Falsifiable research hypothesis to test experimentally.
- `[LIMITATION]` Known unresolved gap or constraint.

---

## 1. ROS 2 Packages and Dependencies `[VERIFIED-CODE]`

| Package | Build | Key Role | Entry Points / Core Modules |
|---|---|---|---|
| `nino_description` | `ament_cmake` | URDF/Xacro, meshes, Gazebo Harmonic worlds | `urdf/nino.urdf.xacro`, `worlds/*.sdf`, `scripts/gz_sim_clean` |
| `nino_control` | `ament_python` | Pure-Python control core, effort PI, governors, shadow node | `effort_drive`, `speed_governor`, `residual_shadow`, `residual_velocity.py`, `residual_pipeline.py`, `governor_core.py` |
| `nino_rl` | `ament_python` | Lockstep Gazebo env, recovery v3/v4/v5 contracts, TD3 campaigns, 158 test files | `recovery_v4_*.py`, `recovery_v5_*.py`, `unknown_step_runtime.py`, `recovery_task.py` |
| `nino_pi` | `ament_python` | Pi 5 / STM32H7 telemetry, hardware audit, rosbag collector, Studio backend | `command_gate`, `hardware_audit`, `collect_real_data`, `mode_bridge`, `studio_*.py` |
| `linorobot2*` (6 pkgs) | mixed | Upstream bringup/navigation/Gazebo supporting packages | `linorobot2_bringup`, `linorobot2_navigation`, `linorobot2_gazebo` |

**Local Python ML runtime (`[MEASURED]`):** `/home/tuanmac/ninorobot/.venv` provides PyTorch `2.13.0+cu126` (`cuda: True`), Gymnasium `1.3.0`, and Stable-Baselines3 `2.9.0`.

---

## 2. Digital Twin, URDF/SDF, and Passive Caster Geometry `[VERIFIED-CODE]`

Source: `src/nino_description/urdf/nino.urdf.xacro`, `src/nino_control/config/effort_drive.yaml`, `src/nino_rl/nino_rl/recovery_v5_bank.py`.

| Parameter | Simulator Value | Real Pi / Hardware Evidence | Status |
|---|---|---|---|
| Drive wheel radius | `0.0625 m` (`width 0.047 m`) | Pi config declares `0.060 m` | `[LIMITATION]` Uncalibrated mismatch |
| Drive wheel track separation | `0.34273666 m` (joint `y = ±0.1935 m`) | Pi config declares `0.345 m` | `[LIMITATION]` Uncalibrated mismatch |
| Drive wheel joint limits & contact | `±12 Nm`, `±24 rad/s`, `damping=0.02`, `mu=1.2`, `kp=1e6`, `kd=10` | Motor internal CAN loop; effort unverified | `[ASSUMPTION]` |
| Chassis `base_link` mass / clearance | `2.5 kg` (total modeled mass `5.5906 kg`), clearance `24.51 mm` | CAD-derived, not weighed | `[ASSUMPTION]` |
| Front passive casters (×2) | Mounted at `x=0.24362 m, y=±0.088 m, z=-0.0215 m` | Physical caster not independently measured | `[ASSUMPTION]` |
| Caster wheel radius / width / trail | `r = 0.016 m`, `w = 0.021 m`, **trail `= 0.016 m`** | CAD geometry | `[ASSUMPTION]` |
| Caster swivel & wheel dynamics | Swivel `damping=0.08, friction=0.01`; wheel `damping=0.01` (`0.001` in RL banks), `mu=0.35` | `0.001` is unvalidated sim candidate | `[LIMITATION]` |
| Caster bracket ground clearance | **`9.03 mm`** nominal (`caster_bracket_front1.STL`) | Explains bracket-first cable hits > `9 mm` | `[VERIFIED-CODE]` |
| Gazebo physics & rates | `1 ms` DART+Bullet (`rtf=0.2` in recovery banks); IMU `50 Hz`, joints `500 Hz`, GT odom `50 Hz` | Real Pi IMU/encoder `~47.0 Hz`, RPLIDAR `~6.9 Hz` | `[MEASURED]` Rate gap |
| IMU mounting | Sim `xyz=[0.05, 0, 0.10]`, `rpy=[0,0,0]` | Oct 27 check flagged yaw `+90°` candidate vs Pi identity | `[LIMITATION]` Must verify before transfer |

---

## 3. Existing Control, RL Contracts, and Experimental State `[VERIFIED-CODE]`

| Version | Contract ID | Obs / Action | Algorithm | Current Status |
|---|---|---|---|---|
| Legacy PPO | `control_v2` | `300D` (`60×5`) / `2D` | PPO (`train.py`) | Frozen historical |
| `v3` | `nino_recovery_history100_accepted_common_v3` | `100D` (`20×5`) / `1D` | TD3 | Superseded by `v4` |
| `common103_v2` | `nino_equal_information_common_103x1_v2` | `103D` / `1D` | TD3 | Historical scheduled-stop study |
| `v4` | `nino_recovery_slowdown_history107_v4` | `107D` (`100+7`) / `1D` slowdown `[0, 0.02] m/s` | TD3 | `[MEASURED]` Completed 200k; #1 on `short_obstacle` & zero-shot `clean` heldout (`24/24` QC) |
| `v5` / `v5.1` | `nino_recovery_2d_residual_history107_v5_1` | `107D` (`100+7`) / `2D` `[±0.05 m/s, ±0.40 rad/s]` | TD3 | `[MEASURED]` `v5` 200k (`905/905` eps, 0 faults): `2D governor` 6/8 pass vs `TD3` 3/8 pass (7/8 arrival, scorer bug). `v5.1` adds `LatchedRecoveryScore`, zero-init, yaw reg, noise decay; qualified 12/12 |

**Critical Gaps Identified at HEAD `8dc4cf0`:**
1. **No Recurrent RL or Sequence Replay:** Only feedforward MLP TD3 campaigns exist; SAC has zero configs, replay buffers, or tests (`residual_experiment.py` only exposes a factory name).
2. **No Action-Conditioned World Model or Predictive Governor:** Existing governors are strictly reactive (`ReactiveGovernor` state machine in `governor_core.py`, disabled in all RL configs; stateless 5-line `governor_action()` benchmark arm in `v4`/`v5`).
3. **No 107D Deployment Shadow Adapter:** `PortableActor` (`residual_actor.py:29`) and `residual_shadow.py` still hardcode 100D `ResidualPipeline` and 2D output shape.
4. **GUI Frontend Removed in `8dc4cf0`:** PyQt5 frontend files (`mode_gui.py`, `studio_panel.py`, etc.) were deleted in commit `8dc4cf0`, while backend telemetry/alignment/quality modules (`studio_telemetry.py`, `dataset_exporter.py`, `causal_alignment.py`) remain reusable.
5. **Unverified Real Actuator Firmware:** Operator reports Xiaomi CyberGear motors while reference firmware (`Microros_H723_USB@0d32593`) uses `robstride_drv` over FDCAN (`STM32_USB_INTEGRATION.md:165-167`). External velocity commands (`/cmd_vel`) must remain the deployment interface until motor firmware/CAN semantics are verified.
