# NinoAI Safety Architecture and Sim-to-Real Deployment Protocol

**Hardware Authorization Status:** `hardware_authorized = False` `[VERIFIED-CODE]`  
**Implementation:** `src/nino_ai/nino_ai/safety.py`, `src/nino_ai/nino_ai/runtime.py`

---

## 1. Independent Deterministic Safety Supervisor `[VERIFIED-CODE]`

`SafetySupervisor` (`src/nino_ai/nino_ai/safety.py`) executes downstream of the RL actor, Predictive Reference Governor, and live `project_slowdown`. Neither the neural network nor the world model can bypass it.

| Trigger Condition | Deterministic Action | Rationale |
|---|---|---|
| `emergency_stop=True` or `permission=False` or `fault=True` | `EMERGENCY_STOP` (`0, 0`) | Unconditional operator/hardware authority |
| Non-finite sensor values or non-finite proposed command | `SAFE_FALLBACK` (`HOLD_BRAKE` on slope, `CONTROLLED_STOP` on flat) | Prevents NaN/Inf actuation |
| `imu_age_s` / `wheel_age_s > max_sensor_age_s` or `command_age_s > max_command_age_s` | `SAFE_FALLBACK` + reset recurrent hidden states | Prevents acting on stale telemetry |
| `max(|roll|, |pitch|) > max_tilt_rad` (`0.45 rad`) | `SAFE_FALLBACK` | Tip-over / severe inclination protection |
| Prolonged wheel stall (`v_wheel < 0.02 m/s` while `v_cmd >= 0.05 m/s` for `>= 1.2 s`) | `SAFE_FALLBACK` | Prevents prolonged motor thermal overload |
| `epistemic_uncertainty > max_epistemic_uncertainty` (`1.5`) | `SAFE_FALLBACK` | Out-of-distribution world-model fallback (empirical, **not** a formal safety certificate) |
| `inference_ms > max_inference_ms` (`50.0 ms`) | `SAFE_FALLBACK` | Deterministic deadline-miss behavior |
| `history_ready=False` | `STARTUP_NOMINAL` / bounded zero-residual | Safe warmup before temporal belief converges |

**Slope-Aware Fallback:** On inclines (`|road_pitch_rad| > 0.05 rad`), `SafetySupervisor` signals `SafetyAction.HOLD_BRAKE` rather than blind coasting/zero-torque so the velocity/braking backend explicitly holds position against rollback.

---

## 2. Raspberry Pi 5 Deployment and Edge Latency `[MEASURED]` `[LIMITATION]`

- **Zero-ROS pure-Python inference core:** `src/nino_ai/nino_ai/` imports only Python stdlib, NumPy, PyTorch, and pure-Python helpers from `nino_control`/`nino_rl` (verified: zero `rclpy` imports).
- **Measured single-thread CPU latency (`B8` full RMBRL-RG, 5 ensemble members × 64 MC particles, `H=5`, 7 candidates including `slow_cruise`, 201 active steps on host CPU with `torch.set_num_threads(1)`):**
  - `mean = 17.25 ms`, `p50 = 16.87 ms`, `p95 = 18.77 ms`, `p99 = 20.30 ms`, `max = 20.81 ms` (`0.0%` violation vs `50.0 ms` / `20 Hz` deadline).
  - `[LIMITATION]` Host x86_64 single-thread timing is an encouraging proxy, **not** a substitute for on-device Raspberry Pi 5 ARM64 thermal and jitter profiling.
- **Required Pre-Deployment Hardware Gates (Before Setting `hardware_authorized = True`):**
  1. Verify flashed STM32H7 binary commit and CyberGear vs `robstride_drv` CAN semantics (`STM32_USB_INTEGRATION.md:165-168`).
  2. Calibrate effective wheel radius (`0.0625 m` sim vs `0.060 m` Pi), track width (`0.3427 m` vs `0.345 m`), and IMU yaw mounting (`0°` vs `+90°`).
  3. Profile `NinoAIRuntime` on Raspberry Pi 5 (`mean/p95/p99/max` ms, CPU/RAM/thermal) and run shadow-mode inference (`authority = 0.0`) logging side-by-side predictions against real robot trajectories before any closed-loop physical actuation.
  4. Preserve STM32H7 independent watchdog and hardware E-stop as unconditional final authority.
