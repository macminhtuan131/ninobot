# Existing Governor and History System Analysis (Phase A)

All findings below are `[VERIFIED-CODE]` at commit `8dc4cf0` unless explicitly marked otherwise.

---

## 1. Existing Governor Implementations

The repository currently contains **two distinct mechanisms called "governor"**, neither of which runs jointly with active RL policies:

### 1.1 `ReactiveGovernor` (`src/nino_control/nino_control/governor_core.py:11-232`) + ROS Wrapper `SpeedGovernor` (`speed_governor.py`)
- **Mathematical formulation:**
  - Gravity-rotated vertical acceleration: $a_z^w = -\sin\theta a_x + \cos\theta\sin\phi a_y + \cos\theta\cos\phi a_z - g$ (`governor_core.py:88-93`).
  - Peak sample $p_k = \max(|a_z^w|, a_{z,\text{rms}}, a_{z,\text{peak}})$, causally filtered via $f_k = f_{k-1} + \frac{dt}{\tau_f + dt}(p_k - f_{k-1})$ with $\tau_f = 0.05\,\text{s}$ (`L161-162`).
  - Wheel tracking error $e_w = \max(|\omega_L - \omega^*_L|, |\omega_R - \omega^*_R|) R_w$ against acceleration-adjusted threshold $\theta_{\text{err}} = 0.06 + 0.10 \cdot a_{\text{tgt}}$ (`L173-175`).
  - Normalized trigger ratio $r = \max(f_k / 1.5,\; \dot{\psi}_{rp} / 0.35,\; e_w / \theta_{\text{err}})$ (`L176-177`).
- **State machine & hysteresis:** `CRUISE -> DELAY -> HOLD -> RECOVER -> CRUISE`, plus `STALL` and latched `FAILSAFE` (`scale = 0`). Triggers at $r \ge 1.0$ sustained for `confirmation_seconds = 0.04 s` after `startup_seconds = 0.80 s` while moving ($\ge 0.10\,\text{m/s}$). Releases at $r \le 0.6$ (`40%` hysteresis) sustained for `quiet_seconds = 0.30 s` after `minimum_hold_seconds = 0.80 s` (or `maximum_hold_seconds = 2.5 s`).
- **Rate limits & bounds:** `scale` $\in [0.55, 1.0]$ slewed at `0.4 /s`; `dt` must satisfy $0 < dt \le 0.25\,\text{s}$ and `fresh=True`, otherwise latches `FAILSAFE`.
- **Runtime enablement:** `speed_governor.yaml:1-32` has `enabled: false`. `make_environment(..., governor=False)` disables it in every RL config (`ppo.yaml`, `recovery_v4.yaml`, `recovery_v5.yaml`).
- **Guarantee level:** Parameters are explicitly **heuristic / uncalibrated** (`governor_core.py:3-4`, `audit_governor_foundations.py:137-143` marks `H2_validated=False`). Only software bounds (`scale` bounds, stale-data `FAILSAFE`) are guaranteed.

### 1.2 Stateless Benchmark `governor_action()` (`recovery_v4_environment.py:141-148`, `recovery_v5_environment.py:202-213`)
- Reads newest frame `obs[80:100] * SCALES` (raw `gyro_xyz`, raw unrotated `accel_z`).
- Trigger: `max(|gyro_x|, |gyro_y|, |gyro_z|) > 0.15` OR `|accel_z - 9.80665| > 1.0`.
- `v4` outputs binary slowdown (`+1.0` -> `0.02 m/s` vs `-1.0` -> `0.0 m/s`).
- `v5` outputs `[a_v, a_w]`: `a_v = -0.5` if disturbed else `0.0`; `a_w = clip(-1.5 * (gyro_z - baseline_yaw), -1, 1)` when `|yaw_err_rate| > 0.08`.
- **Interaction with RL:** Mutually exclusive benchmark arm inside `evaluate()` (`recovery_v5_campaign.py:688-696`). Never runs concurrently with TD3.

---

## 2. Existing History and Observation Pipeline

### 2.1 Feature Schema (`src/nino_control/nino_control/residual_velocity.py:14-25, 77-93`)
20 features per frame, each divided by `SCALES` and clipped to `[-5.0, 5.0]`:
- Baseline refs: `baseline_v_m_s` (`/0.4`), `baseline_yaw_rad_s` (`/1.0`)
- Wheel speeds: `wheel_l_rad_s`, `wheel_r_rad_s` (`/10.0`)
- IMU body rates & raw accels (retaining gravity): `gyro_x,y,z_rad_s` (`/2.0`), `accel_x,y,z_m_s2` (`/19.62`)
- Previous final command & normalized proposal/accepted residuals: `last_final_v_m_s`, `last_final_yaw_rad_s`, `previous_proposal_{common,diff}`, `previous_accepted_{common,diff}`
- Sensor receipt ages: `imu_age_s`, `wheel_age_s` (`/0.2`, must be `>= 0`)
- Derived physics proxies: `nominal_yaw_consistency_rad_s = (v_R - v_L)/B - gyro_z`, `nominal_wheel_asymmetry = (v_R - v_L)/max((|v_L|+|v_R|)/2, 0.01)`

### 2.2 Evolution to 107D (`V4Adapter` & `V5Adapter`)
- Buffer: `deque(maxlen=5)`, `oldest_to_newest`, `10 Hz` (`dt = 0.1 s`, total span `0.4 s`).
- Extra 7 `STATE_FEATURES`: normalized `baseline_{left,right}_m_s`, `final_{left,right}_m_s`, `baseline_stop_latched`, `final_stop_latched`, and `remaining_mission_time_fraction`.
- **Timestamps & reset:** `ObservationAssembler` (`residual_pipeline.py:9-58`) enforces strictly increasing receipt and source timestamps so duplicates never renew freshness. `FeatureHistory` and `V4/V5Adapter` reject duplicate/reversed stamps or gaps `> 0.15 s`. `V4Env.reset` / `V5Env.reset` run 4 zero-command warmup advances so 5 real frames exist before episode step 0 (no padded tensor reaches the learner).
- **Leakage & real-robot compatibility:** Strict key whitelisting prevents GT/oracle channels from entering observations. However, `accel_x,y,z` is **not gravity-compensated** in the 20D frame, `0.4 s` span is too short for slow ramp/payload dynamics, and `PortableActor` / `residual_shadow.py` do not yet support 107D contracts.

### 2.3 Action Projection & Replay Semantics
- `v4` (`project_slowdown`): 1D slowdown `[0, 0.02] m/s`, nonnegative wheel speeds, slew `0.1 m/s²`, yaw cap `0.5 rad/s`.
- `v5` (`project_residual_2d` -> `_project_to_feasible_wheels`): exact closed-form 2D Euclidean projection onto the feasible convex polygon in `(w_L, w_R)` space with slew `0.80 m/s²`, wheel cap `±0.45 m/s`, yaw cap `±1.0 rad/s`, stop-fade below `0.05 m/s`.
- **Replay semantics:** Replay buffers store the **requested normalized action before projection**, verified every step via `assert_allclose` (`recovery_v5_campaign.py:440`), while `V5Env._sample` (`recovery_v5_environment.py:368-374`) was simplified compared to `V4Env._sample` and no longer re-checks `source_admission`/`estimator_audit` directly inside `_sample` (relies on adapter/QC).
