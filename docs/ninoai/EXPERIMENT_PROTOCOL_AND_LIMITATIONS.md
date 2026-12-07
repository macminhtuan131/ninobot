# NinoAI Experimental Protocol, Measured Smoke Results, and Limitations

**Date:** `2026-12-04`  
**Receipt Artifact:** `/home/tuanmac/.gemini/antigravity/brain/76d8f951-6e76-4b75-86d3-b08ba2a40e29/scratch/ninoai_ablation_receipt.json`  
**Fixture Scope:** `closed_loop_software_physics_fixture` (`calibrated_to_gazebo = False`, `hardware_authorized = False`) `[MEASURED]`

---

## 1. Staged Experimental Protocol `[VERIFIED-CODE]`

Implemented in `src/nino_ai/nino_ai/experiments.py` (`run_staged_ablation`):
1. **Strict Scenario Isolation:** Disjoint `train` (16 scenarios, 48 trajectories), `val` (5 unseen scenarios, 15 trajectories), and unseen `heldout` (10 scenarios) covering flat floors, low/tall cables, shallow/asymmetric potholes, uphill/downhill ramps, low friction, heavy payloads, passive caster snag drag, and mixed combinations (`wm_split_disjoint = True`, `wm_val_uses_val_scenarios = True`).
2. **Stage 3–4 (World Model):** Collect diverse command-response trajectories on `train` and `val` separately, train a 5-member `NinoWorldEnsemble` using frozen initial `z_t` for multi-step rollouts (zero future-latent leakage), freeze weights, and evaluate 1-step RMSE, causal frozen-`z_t` multi-step RMSE, 90% prediction interval coverage, and paired counterfactual command ranking on unseen `heldout` rollouts.
3. **Stage 6–7 (Controlled 5-Arm Ablation):** Train `RecurrentSAC` on `train` scenarios (separate actor/critic GRUs, episode sequence replay, burn-in, causal post-step `next_obs` on truncated episodes), then evaluate **5 arms (`B0`, `B1`, `B4`, `B6`, `B8`)** deterministically on identical unseen `heldout` scenarios under identical `project_slowdown` and `SafetySupervisor` limits.
4. **Stage 9 (Edge Latency):** Profile single-thread CPU inference latency of `B8` (`NinoAIRuntime`) over 201 active steps.

---

## 2. Measured Results (`quick=False`, `seed=7`, wall time `162.48 s`) `[MEASURED]`

### 2.1 NinoWorld Ensemble Quality (5 members, causal frozen `z_t`)
| Metric | Unseen Validation Split (`val_ids`) | Unseen Heldout Split (`heldout_ids`) |
|---|---:|---:|
| Loss (`initial -> final`) | `-2.1723 -> -3.2369` | — |
| 1-step RMSE | `0.0559` | `0.0624` |
| Multi-step RMSE (`H=5`, frozen `z_t`) | `0.1003` | `0.1289` |
| 90% Coverage (1-step / multi-step) | `99.26%` / `98.32%` | `99.07%` / `97.47%` |
| Paired Counterfactual Ranking Accuracy (24 unseen pairs) | — | **`83.33%` (20/24)** (`Spearman = 0.3062`) |

### 2.2 Unseen Heldout Ablation Comparison (10 Unseen Scenarios, `0` Safety Interventions)
| Arm | Description | Success | Mean Progress (m) | Stall (s) | Peak `|a_z|` (m/s²) ↓ | RMS `a_z` (m/s²) ↓ | CT RMSE (mm) ↓ | Gov Rate | Fallback | Mean Reward |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **B0** | Classical follower | `80%` | `3.809` | `0.00` | `2.988` | `0.724` | `58.4` | `0.000` | `0.000` | `-2.449` |
| **B1** | Reactive Governor (`governor_core`) | **`90%`** | `3.868` | `0.00` | `2.619` | `0.612` | `54.8` | `0.211` | `0.000` | **`-2.423`** |
| **B4** | Recurrent SAC (`16` train eps) | **`90%`** | **`3.988`** | `0.00` | `1.121` | `0.259` | `25.0` | `0.000` | `0.000` | `-19.351` |
| **B6** | Deterministic Predictive Governor | `60%` | `2.838` | `0.48` | `1.039` | `0.183` | **`11.4`** | `0.742` | `0.095` | `-17.801` |
| **B8** | **Full RMBRL-RG** (`16` train eps) | `50%` | `2.873` | `0.48` | **`0.627`** | **`0.157`** | `12.0` | `0.847` | `0.079` | `-19.322` |

### 2.3 Honest Scientific Interpretation `[MEASURED]` `[LIMITATION]`
- **Stability and tracking win:** `B8` reduced peak vertical impact by **79% vs `B0`** (`0.627` vs `2.988 m/s²`) and **76% vs `B1`**, and cut cross-track RMSE by **79% vs `B0`** (`12.0` vs `58.4 mm`).
- **Completion-rate bottleneck diagnosed (not hidden):** `B1` and `B4` beat `B6` and `B8` on raw completion (`90%` vs `60%` / `50%`). Per-step diagnostics showed the exact root cause: once a high-resistance disturbance starts (`ho_cable_01`, `ho_heavy_payload_01`, `ho_caster_snag_01`, `ho_mixed_01`), every moving candidate exceeded `max_cvar_cost = 6.0` (predicted CVaR `16..45`), forcing `controlled_crawl` fallback (`alpha = 0.25`, `0.08 m/s`) below the high-resistance stall threshold (`0.092+ m/s`) for `1.2 s`. Additionally, `B4` and `B8` only received `16` training episodes (`240` gradient steps, leaving entropy `alpha ~ 0.93` undertrained), and `B8`'s high intervention rate (`84.7%`) introduces off-policy credit-assignment mismatch between rejected RL proposals and governor-executed commands.
- This directly confirms a central scientific principle of NinoAI: **slower fallback is not universally safer under resistance**, so CVaR acceptance ceilings, variance calibration (`LOG_VAR_MIN` / post-hoc temperature scaling), momentum-preserving fallbacks, and longer multi-seed SAC budgets are required before Gazebo or publication claims.

---

## 3. Unresolved Limitations and Next Validated Steps `[LIMITATION]`

1. **Software physics fixture vs Gazebo Harmonic:** Current ablation results use `ClosedLoopTerrainFixture` (`calibrated_to_gazebo = False`). Next step is collecting real Gazebo trajectories across the 40-world `v5` bank via `V4V5SnapshotBridge`, calibrating `NinoWorldEnsemble`, and running multi-seed (`n >= 3`) Gazebo ablations including `B2` (History100 TD3), `B3` (Feedforward SAC), `B5` (Multi-timescale SAC), and `B7` (Recurrent SAC + predictive features without governor override).
2. **CVaR threshold & variance calibration:** `97.5%` empirical coverage at nominal `90%` reflects conservative lower variance clamping (`LOG_VAR_MIN = -7.0`) and uncalibrated thresholds (`max_cvar_cost = 6.0`). Calibrate variance temperature and risk ceilings on `bank["val"]` before scaling to Gazebo.
3. **B8 off-policy credit assignment & SAC budget:** Train `B4`/`B8` beyond 16 episodes (target `>= 10k` transitions in software or `>= 50k–200k` in Gazebo) and add an intervention/rejection regularizer or behavior-aligned critic update so rejected RL proposals are not credited for governor rescues.
4. **Pre-Gazebo & Pi 5 interface gaps:** `V4V5SnapshotBridge` needs true `roll/pitch` orientation from IMU quaternion (not `0.0` default) for ramp gravity compensation, `max_sensor_age_s` (`50 ms`) should be tuned for the real `47 Hz` Pi stream polled at `10 Hz`, and `project_slowdown` turn-in-place latching (`nominal_v < |nominal_yaw| * track / 2`) must be guarded before Nav2 integration.
5. **External `deep-research` MCP defect:** Local MCP server raised `httpx.Timeout` vs `httpx2.Timeout` error with `api_key_present = false`; literature review was verified directly via primary web search.
