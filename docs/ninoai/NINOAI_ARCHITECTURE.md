# NinoAI Generation 1 Architecture (`RMBRL-RG`)

**Contract ID:** `nino_ai_rmbrl_rg_v1`  
**Target Package:** `src/nino_ai/` (pure Python + NumPy + PyTorch; zero ROS runtime dependency)  
**Hardware Status:** Software simulation and shadow-inference ready; `hardware_authorized = False` until real actuator/IMU calibration completes.

---

## 1. POMDP Formulation `[HYPOTHESIS]`

Ninobot traversing uneven factory floors is a partially observable constrained control problem $(\mathcal{S}, \mathcal{A}, \mathcal{O}, \mathcal{T}, R, \mathcal{C}, \gamma)$:
- **Hidden physical state $s_t \in \mathcal{S}$:** true body 6-DoF pose/velocity, passive caster swivel angles and ground contact forces, local friction $\mu(x,y)$, instantaneous wheel slip, unmapped cable/pothole geometry, payload mass/COM.
- **Deployable observation $o_t \in \mathcal{O}$:** synchronized IMU (accel/gyro/orientation), wheel encoder velocities, follower nominal reference $(v_{\text{nom}}, \omega_{\text{nom}})$, previous requested & accepted commands, projection & governor state, and sensor age/validity masks. Simulator ground truth never enters $o_t$.
- **Action interface $a_t \in [-1, 1]$ (Phase 1 longitudinal reference adaptation):** $\alpha_{\text{RL}} = \alpha_{\min} + \frac{a_t + 1}{2}(\alpha_{\max} - \alpha_{\min}) \in [\alpha_{\min}, 1.0]$, requesting $v_{\text{req}} = \alpha_{\text{RL}} v_{\text{nom}}$ while the classical follower keeps yaw authority (optional 2D extension gated behind ablation evidence).

---

## 2. System Pipeline and Ownership Hierarchy

```text
Synchronized Sensors (IMU + Encoders + Follower Nominal Ref)
   │
   ▼  [1] Validity & Freshness Gate (nino_ai.safety / nino_ai.history)
Physics-Informed Feature Builder (gravity-compensated a_z, v_wheel, yaw_consistency,
                                  jerk, RMS proxies, command-response residual)
   │
   ▼  [2] Causal Multi-Timescale History Buffer (fast / medium / slow rings, strict stamps)
Recurrent Temporal Encoder (GRU baseline; optional multi-timescale TCN+GRU) -> z_t
   │
   ├──▶ [3] Candidate Reference Generator + Non-Mutating Projection Preview
   │        (reuses nino_rl.recovery_v4_contract / v5_contract pure projection)
   │        -> feasible multi-step command profiles {u^(c)_{t:t+H-1}}
   │
   ▼  [4] NinoWorld: Hybrid Nominal Closed-Loop Dynamics + Probabilistic Residual Ensemble
          (M=3..5 Gaussian models -> predicted next states, aleatoric & epistemic uncertainty)
   │
   ▼  [5] Recurrent SAC Policy (separate actor & twin-critic GRUs, episode sequence replay)
          -> proposed longitudinal reference adaptation a_RL
   │
   ▼  [6] Risk-Aware Predictive Reference Governor (Monte Carlo K-sample CVaR + uncertainty)
          -> selects acceptable candidate profile (or triggers validated fallback)
   │
   ▼  [7] Live Reference Projection & Command Shaping (single live state owner)
   │
   ▼  [8] Independent Deterministic Safety Supervisor (E-stop, tilt, stall, stale, deadline)
   │
   ▼  [9] Closed-Loop Velocity Backend (Gazebo EffortDrive / STM32H7 + CyberGear /cmd_vel)
```

**Single-Owner Command Authority Rule:**
1. The follower owns nominal path tracking and yaw reference.
2. Recurrent SAC proposes longitudinal reference scaling.
3. The Predictive Reference Governor regulates the proposal against predicted tail risk and epistemic uncertainty.
4. Reference Projection enforces exact wheel speed and slew envelopes.
5. The Independent Safety Supervisor (and on hardware, STM32H7 watchdog/E-stop) holds unconditional override authority.

---

## 3. Core Mathematical Design Decisions

1. **Hybrid Closed-Loop World Model (`world_model.py`) `[LITERATURE]` `[HYPOTHESIS]`:**
   $$\hat{x}_{t+1} = f_{\text{nom}}(x_t, u^{\text{acc}}_t) + \Delta f_{\theta_m}(z_t, x_t, u^{\text{acc}}_t), \quad \Delta f_{\theta_m} \sim \mathcal{N}(\mu_m, \operatorname{diag}(\sigma^2_m))$$
   - $f_{\text{nom}}$ models first-order closed-loop wheel/body velocity lag ($\tau_v, \tau_\omega$) matching the velocity-controlled actuator contract, not direct-torque dynamics.
   - Ensemble total variance decomposes cleanly into aleatoric ($\frac{1}{M}\sum_m \sigma_m^2$) and epistemic ($\operatorname{Var}_m(\mu_m)$).
2. **True Distributional CVaR (`governor.py`) `[LITERATURE]`:**
   - Draws $K$ Monte Carlo rollouts ($K=32..64$) across ensemble members and predicted aleatoric noise at each step over horizon $H$, computes per-rollout instability cost $C^{(k)}$, and evaluates exact fractional Acerbi-Tasche empirical $\operatorname{CVaR}_\alpha(C)$ over the upper $(1-\alpha)K$ tail.
   - Separate epistemic uncertainty penalty $-\lambda_{\text{unc}} \bar{\sigma}_{\text{epi}}$ prevents overconfident extrapolation on unfamiliar terrain without falsely claiming formal safety certification.
3. **Recurrent SAC (`learning.py`) `[LITERATURE]`:**
   - Separate actor GRU and twin-critic GRUs (Ni et al., ICML 2022) trained on fixed-length episode chunks with burn-in warm-up, explicit valid/padding masks, exact `terminated` (no bootstrap) vs `truncated` (bootstrap) targets, and explicit storage of both `requested_action` and `accepted_command`.
4. **Ramp-Safe Physical Reward (`reward.py`) `[ASSUMPTION]` `[HYPOTHESIS]`:**
   - Uses an **independent mission velocity reference** so slowing down cannot artificially inflate tracking reward.
   - Separates road-relative pitch oscillation (`pitch_rate` and dynamic pitch deviation) from steady ramp inclination so climbing a ramp is not penalized as instability.
5. **Generation 2 Extension Hook (`terrain_memory.py`):**
   - Defines versioned `TerrainExperienceEntry` and spatial index interfaces (`TerrainMemoryStore`) decoupled from Generation 1 control so spatial memory and later fleet sharing (Gen 3) can plug in without modifying the Gen 1 control contract.
