# NinoAI Observation, Action, and Replay Contracts

**Contract ID:** `nino_ai_rmbrl_rg_v1` (`CONTRACT_VERSION = 1`) `[VERIFIED-CODE]`  
**Implementation:** `src/nino_ai/nino_ai/contracts.py`, `history.py`, `learning.py`, `runtime.py`

---

## 1. Deployable Physics-Informed Feature Schema (18D) `[VERIFIED-CODE]`

Every frame is extracted causally from `SensorSnapshot` in `src/nino_ai/nino_ai/history.py` via `extract_physics_features(...)`, normalized by `FEATURE_SCALES`, and clipped to `[-5.0, 5.0]`. Unexpected or privileged simulator keys are rejected at the boundary (`SensorSnapshot.from_dict`).

| Index | Feature Name | Unit | Scale | Semantics |
|---:|---|---|---:|---|
| 0 | `v_wheel_m_s` | `m/s` | `0.40` | `(r_R * omega_R + r_L * omega_L) / 2` |
| 1 | `yaw_wheel_rad_s` | `rad/s` | `0.55` | `(r_R * omega_R - r_L * omega_L) / track` |
| 2 | `yaw_consistency_rad_s` | `rad/s` | `0.55` | `yaw_wheel - gyro_z` (consistency proxy, **never** labeled measured slip) |
| 3 | `wheel_asymmetry` | `1` | `1.0` | `(v_R - v_L) / (|v_R| + |v_L| + 0.05)` |
| 4 | `vertical_accel_m_s2` | `m/s^2` | `3.0` | Gravity-compensated world-frame `a_z` (reusing `nino_control.governor_core.vertical_acceleration`) |
| 5 | `accel_rms_m_s2` | `m/s^2` | `3.0` | Instantaneous 3-axis IMU acceleration RMS (`sqrt(mean(a_x^2 + a_y^2 + a_z^2))`, with gravity-compensated `a_z`) |
| 6 | `gyro_rms_rad_s` | `rad/s` | `1.0` | Instantaneous 3-axis body angular-rate RMS (`sqrt(mean(g_x^2 + g_y^2 + g_z^2))`) |
| 7 | `vertical_jerk_m_s3` | `m/s^3` | `20.0` | Causal finite difference of gravity-compensated `a_z` (`0.0` on step 0) |
| 8 | `roll_rate_rad_s` | `rad/s` | `1.0` | Body-frame IMU `gyro_x` |
| 9 | `pitch_rate_rad_s` | `rad/s` | `1.0` | Body-frame IMU `gyro_y` |
| 10 | `cmd_vel_residual_m_s` | `m/s` | `0.25` | `prev_accepted_v - v_wheel` |
| 11 | `motor_load_proxy` | `ratio` | `1.0` | Non-electrical effort/load proxy (distinct from electrical energy) |
| 12 | `nominal_v_m_s` | `m/s` | `0.40` | Classical follower nominal linear reference |
| 13 | `nominal_yaw_rad_s` | `rad/s` | `0.55` | Classical follower nominal yaw-rate reference |
| 14 | `prev_requested_alpha` | `ratio` | `1.0` | Previous policy/governor requested velocity scale `alpha` |
| 15 | `prev_accepted_v_m_s` | `m/s` | `0.40` | Previous post-projection accepted linear command |
| 16 | `imu_age_s` | `s` | `0.05` | Non-negative IMU receipt age |
| 17 | `wheel_age_s` | `s` | `0.05` | Non-negative wheel encoder receipt age |

---

## 2. Multi-Timescale Causal History Contract `[VERIFIED-CODE]`

- **Single-timescale baseline (`GRUTemporalEncoder`):** `medium` causal ring (`10 Hz`, configurable length `5..10`).
- **Multi-timescale encoder (`MultiTimescaleEncoder`):** Fast 1D left-padded causal TCN + Medium GRU + Slow GRU fused via MLP + `LayerNorm` -> latent `z_t`.
- **Timestamp & reset invariants:** Strictly increasing `stamp_s`, gap `<= max_step_gap_s` (`0.15 s`), non-negative ages, and finite sensor values. Any duplicate, reversed timestamp, gap, or stale sample resets both `CausalHistoryBuffer` (`ready=False`) and recurrent hidden states (encoder + actor) cleanly.

---

## 3. Action, Projection, and Sequence Replay Semantics `[VERIFIED-CODE]`

- **Longitudinal action space (Phase 1):** $a_t \in [-1, 1] \mapsto \alpha_{\text{RL}} = \alpha_{\min} + \frac{a_t + 1}{2}(\alpha_{\max} - \alpha_{\min}) \in [0.25, 1.0]$. Never accelerates above the nominal mission reference; classical follower retains yaw authority.
- **Projection preview invariance:** `ProjectionPreviewAdapter.preview_horizon(...)` clones `ProjectionState` before rolling `nino_rl.recovery_v4_contract.project_slowdown` over horizon `H`, guaranteeing byte-identical live projection state during candidate evaluation.
- **Replay consistency (`SequenceReplayBuffer` in `learning.py`):**
  - Stores BOTH `requested_action` (for actor/critic policy alignment) and `accepted_action` / `accepted_command` (for recurrent transition conditioning and system identification), plus `governor_intervened`, `projection_state`, `terminated`, and `truncated`.
  - Samples fixed-length windows `(B, burn_in + train_len)` strictly inside single episodes (zero cross-episode leakage).
  - Applies `burn_in` hidden warm-up under `torch.no_grad()`, masks padded timesteps out of all losses, and bootstraps target Q with `(1.0 - terminated)` so `truncated` episodes retain value bootstrapping while true `terminated` episodes do not.
  - Checkpoints embed `contract_sha256` from `contract_identity(...)`; `RecurrentSAC.load_checkpoint` rejects mismatched contracts with `ValueError`.
