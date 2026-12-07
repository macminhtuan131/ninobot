# NinoAI vs `torque-add_rl_2` Fair Head-to-Head Benchmark Report

Generated: 2026-12-05T17:39:18.250152+00:00

## 1. ID 3-Map Summary (`ALL_3_MAPS`: `long_hall`, `ramp_7cm`, `pothole_2cm`)

| Group | Source | Pass (%) | CT RMSE (cm) [Est/AMCL] | az_rms (m/s^2) | Avg Speed (m/s) | Speed Scale |
| --- | --- | --- | --- | --- | --- | --- |
| PID (torque-rl2) | torque-add_rl_2 | 86.7 +/- 35.2 (n=15) | 5.84 +/- 2.46 (n=15) [AMCL] | 2.97 +/- 2.93 (n=15) | 0.611 +/- 0.035 (n=15) | 1.000 +/- 0.000 (n=15) |
| LQR (torque-rl2) | torque-add_rl_2 | 100.0 +/- 0.0 (n=15) | 3.09 +/- 0.99 (n=15) [AMCL] | 3.51 +/- 3.11 (n=15) | 0.616 +/- 0.031 (n=15) | 1.000 +/- 0.000 (n=15) |
| SMC (torque-rl2) | torque-add_rl_2 | 86.7 +/- 35.2 (n=15) | 4.13 +/- 2.52 (n=15) [AMCL] | 3.39 +/- 2.70 (n=15) | 0.623 +/- 0.026 (n=15) | 1.000 +/- 0.000 (n=15) |
| Pure LADRC (torque-rl2) | torque-add_rl_2 | 80.0 +/- 41.4 (n=15) | 4.84 +/- 2.83 (n=15) [AMCL] | 3.30 +/- 2.69 (n=15) | 0.612 +/- 0.037 (n=15) | 1.000 +/- 0.000 (n=15) |
| Opt1 LADRC+SAC 100K | torque-add_rl_2 | 100.0 +/- 0.0 (n=15) | 2.68 +/- 1.03 (n=15) [AMCL] | 2.79 +/- 2.42 (n=15) | 0.610 +/- 0.035 (n=15) | 0.979 +/- 0.012 (n=15) |
| NinoAI-B0 | NinoAI (Gazebo) | 100.0 +/- 0.0 (n=9) | 3.98 +/- 2.92 (n=9) [Truth] / 3.99 +/- 2.90 (n=9) [Est] | 2.34 +/- 1.99 (n=9) | 0.630 +/- 0.077 (n=9) | 1.000 +/- 0.000 (n=9) |
| NinoAI-B1 | NinoAI (Gazebo) | 88.9 +/- 33.3 (n=9) | 2.87 +/- 1.83 (n=9) [Truth] / 2.84 +/- 1.75 (n=9) [Est] | 2.53 +/- 2.09 (n=9) | 0.552 +/- 0.071 (n=9) | 0.850 +/- 0.026 (n=9) |
| NinoAI-B4 | NinoAI (Gazebo) | 100.0 +/- 0.0 (n=9) | 2.47 +/- 1.31 (n=9) [Truth] / 2.46 +/- 1.31 (n=9) [Est] | 2.61 +/- 2.23 (n=9) | 0.518 +/- 0.054 (n=9) | 0.789 +/- 0.012 (n=9) |
| NinoAI-B8 | NinoAI (Gazebo) | 77.8 +/- 44.1 (n=9) | 3.10 +/- 3.14 (n=9) [Truth] / 3.10 +/- 3.06 (n=9) [Est] | 2.75 +/- 2.80 (n=9) | 0.524 +/- 0.214 (n=9) | 0.806 +/- 0.287 (n=9) |

![ID 3-Map Pareto](fig1_id_3map_pareto.png)

## 2. OOD 4-Scenario Robustness (`ALL_OOD_SCENARIOS` & Per-Scenario)

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | Avg Speed (m/s) |
| --- | --- | --- | --- | --- | --- |
| ALL_OOD_SCENARIOS | PID (torque-rl2) | 40.0 +/- 50.3 (n=20) | 9.72 +/- 4.63 (n=20) | 3.76 +/- 2.38 (n=20) | 0.536 +/- 0.068 (n=20) |
| ALL_OOD_SCENARIOS | LQR (torque-rl2) | 50.0 +/- 51.3 (n=20) | 8.81 +/- 5.47 (n=20) | 4.77 +/- 3.29 (n=20) | 0.526 +/- 0.091 (n=20) |
| ALL_OOD_SCENARIOS | SMC (torque-rl2) | 30.0 +/- 47.0 (n=20) | 9.72 +/- 4.58 (n=20) | 6.02 +/- 4.30 (n=20) | 0.540 +/- 0.079 (n=20) |
| ALL_OOD_SCENARIOS | Pure LADRC B115 | 55.0 +/- 51.0 (n=20) | 8.58 +/- 5.20 (n=20) | 4.99 +/- 3.17 (n=20) | 0.536 +/- 0.072 (n=20) |
| ALL_OOD_SCENARIOS | Opt1 LADRC+SAC 100K | 60.0 +/- 50.3 (n=20) | 6.61 +/- 3.92 (n=20) | 4.12 +/- 2.90 (n=20) | 0.535 +/- 0.059 (n=20) |
| ALL_OOD_SCENARIOS | NinoAI-B0 | 50.0 +/- 52.2 (n=12) | 7.85 +/- 4.82 (n=12) | 3.39 +/- 3.12 (n=12) | 0.509 +/- 0.129 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B1 | 41.7 +/- 51.5 (n=12) | 8.33 +/- 5.55 (n=12) | 2.36 +/- 2.46 (n=12) | 0.401 +/- 0.169 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B4 | 58.3 +/- 51.5 (n=12) | 7.01 +/- 5.16 (n=12) | 2.63 +/- 2.17 (n=12) | 0.411 +/- 0.123 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B8 | 58.3 +/- 51.5 (n=12) | 7.31 +/- 4.74 (n=12) | 2.98 +/- 2.32 (n=12) | 0.441 +/- 0.168 (n=12) |
| S1_payload_heavy_asym | PID (torque-rl2) | 20.0 +/- 44.7 (n=5) | 10.96 +/- 1.73 (n=5) | 5.81 +/- 2.62 (n=5) | 0.521 +/- 0.026 (n=5) |
| S1_payload_heavy_asym | LQR (torque-rl2) | 0.0 +/- 0.0 (n=5) | 11.83 +/- 2.39 (n=5) | 6.52 +/- 1.36 (n=5) | 0.467 +/- 0.088 (n=5) |
| S1_payload_heavy_asym | SMC (torque-rl2) | 0.0 +/- 0.0 (n=5) | 12.68 +/- 2.72 (n=5) | 7.51 +/- 3.72 (n=5) | 0.498 +/- 0.068 (n=5) |
| S1_payload_heavy_asym | Pure LADRC B115 | 20.0 +/- 44.7 (n=5) | 9.35 +/- 2.23 (n=5) | 6.05 +/- 2.08 (n=5) | 0.522 +/- 0.014 (n=5) |
| S1_payload_heavy_asym | Opt1 LADRC+SAC 100K | 60.0 +/- 54.8 (n=5) | 6.73 +/- 2.09 (n=5) | 5.31 +/- 3.71 (n=5) | 0.524 +/- 0.012 (n=5) |
| S1_payload_heavy_asym | NinoAI-B0 | 0.0 +/- 0.0 (n=3) | 11.34 +/- 1.74 (n=3) | 2.46 +/- 1.45 (n=3) | 0.473 +/- 0.039 (n=3) |
| S1_payload_heavy_asym | NinoAI-B1 | 0.0 +/- 0.0 (n=3) | 9.52 +/- 2.59 (n=3) | 2.54 +/- 2.81 (n=3) | 0.369 +/- 0.037 (n=3) |
| S1_payload_heavy_asym | NinoAI-B4 | 100.0 +/- 0.0 (n=3) | 5.32 +/- 1.64 (n=3) | 3.68 +/- 1.19 (n=3) | 0.427 +/- 0.027 (n=3) |
| S1_payload_heavy_asym | NinoAI-B8 | 66.7 +/- 57.7 (n=3) | 8.46 +/- 1.43 (n=3) | 4.83 +/- 3.33 (n=3) | 0.437 +/- 0.054 (n=3) |
| S2_slippery_ramp | PID (torque-rl2) | 100.0 +/- 0.0 (n=5) | 3.15 +/- 1.38 (n=5) | 2.07 +/- 0.77 (n=5) | 0.630 +/- 0.004 (n=5) |
| S2_slippery_ramp | LQR (torque-rl2) | 100.0 +/- 0.0 (n=5) | 2.31 +/- 0.42 (n=5) | 1.23 +/- 0.45 (n=5) | 0.636 +/- 0.004 (n=5) |
| S2_slippery_ramp | SMC (torque-rl2) | 100.0 +/- 0.0 (n=5) | 2.68 +/- 0.79 (n=5) | 2.29 +/- 1.67 (n=5) | 0.636 +/- 0.004 (n=5) |
| S2_slippery_ramp | Pure LADRC B115 | 100.0 +/- 0.0 (n=5) | 2.19 +/- 0.48 (n=5) | 1.88 +/- 0.54 (n=5) | 0.629 +/- 0.003 (n=5) |
| S2_slippery_ramp | Opt1 LADRC+SAC 100K | 80.0 +/- 44.7 (n=5) | 1.89 +/- 0.25 (n=5) | 1.61 +/- 1.12 (n=5) | 0.609 +/- 0.041 (n=5) |
| S2_slippery_ramp | NinoAI-B0 | 100.0 +/- 0.0 (n=3) | 0.91 +/- 0.20 (n=3) | 0.93 +/- 0.47 (n=3) | 0.684 +/- 0.010 (n=3) |
| S2_slippery_ramp | NinoAI-B1 | 100.0 +/- 0.0 (n=3) | 0.76 +/- 1.08 (n=3) | 1.22 +/- 1.19 (n=3) | 0.596 +/- 0.016 (n=3) |
| S2_slippery_ramp | NinoAI-B4 | 100.0 +/- 0.0 (n=3) | 1.53 +/- 0.88 (n=3) | 1.20 +/- 0.56 (n=3) | 0.552 +/- 0.010 (n=3) |
| S2_slippery_ramp | NinoAI-B8 | 100.0 +/- 0.0 (n=3) | 0.81 +/- 0.46 (n=3) | 1.41 +/- 1.12 (n=3) | 0.647 +/- 0.011 (n=3) |
| S3_unseen_cables_ood | PID (torque-rl2) | 40.0 +/- 54.8 (n=5) | 10.03 +/- 2.75 (n=5) | 5.47 +/- 1.13 (n=5) | 0.542 +/- 0.019 (n=5) |
| S3_unseen_cables_ood | LQR (torque-rl2) | 100.0 +/- 0.0 (n=5) | 5.96 +/- 1.58 (n=5) | 8.25 +/- 2.01 (n=5) | 0.559 +/- 0.005 (n=5) |
| S3_unseen_cables_ood | SMC (torque-rl2) | 20.0 +/- 44.7 (n=5) | 10.72 +/- 1.26 (n=5) | 8.29 +/- 3.59 (n=5) | 0.561 +/- 0.014 (n=5) |
| S3_unseen_cables_ood | Pure LADRC B115 | 100.0 +/- 0.0 (n=5) | 7.11 +/- 1.57 (n=5) | 8.12 +/- 1.51 (n=5) | 0.552 +/- 0.012 (n=5) |
| S3_unseen_cables_ood | Opt1 LADRC+SAC 100K | 100.0 +/- 0.0 (n=5) | 5.93 +/- 1.97 (n=5) | 6.79 +/- 0.88 (n=5) | 0.540 +/- 0.006 (n=5) |
| S3_unseen_cables_ood | NinoAI-B0 | 100.0 +/- 0.0 (n=3) | 6.80 +/- 1.15 (n=3) | 7.76 +/- 0.67 (n=3) | 0.531 +/- 0.008 (n=3) |
| S3_unseen_cables_ood | NinoAI-B1 | 66.7 +/- 57.7 (n=3) | 7.90 +/- 1.88 (n=3) | 5.22 +/- 2.01 (n=3) | 0.478 +/- 0.034 (n=3) |
| S3_unseen_cables_ood | NinoAI-B4 | 33.3 +/- 57.7 (n=3) | 6.64 +/- 1.68 (n=3) | 5.17 +/- 1.61 (n=3) | 0.430 +/- 0.005 (n=3) |
| S3_unseen_cables_ood | NinoAI-B8 | 66.7 +/- 57.7 (n=3) | 7.52 +/- 2.71 (n=3) | 3.99 +/- 1.71 (n=3) | 0.450 +/- 0.042 (n=3) |
| S4_combined_extreme | PID (torque-rl2) | 0.0 +/- 0.0 (n=5) | 14.75 +/- 1.36 (n=5) | 1.69 +/- 0.58 (n=5) | 0.452 +/- 0.024 (n=5) |
| S4_combined_extreme | LQR (torque-rl2) | 0.0 +/- 0.0 (n=5) | 15.15 +/- 3.06 (n=5) | 3.08 +/- 2.70 (n=5) | 0.443 +/- 0.040 (n=5) |
| S4_combined_extreme | SMC (torque-rl2) | 0.0 +/- 0.0 (n=5) | 12.80 +/- 1.96 (n=5) | 5.99 +/- 5.62 (n=5) | 0.462 +/- 0.052 (n=5) |
| S4_combined_extreme | Pure LADRC B115 | 0.0 +/- 0.0 (n=5) | 15.67 +/- 1.93 (n=5) | 3.93 +/- 3.71 (n=5) | 0.442 +/- 0.045 (n=5) |
| S4_combined_extreme | Opt1 LADRC+SAC 100K | 0.0 +/- 0.0 (n=5) | 11.91 +/- 1.12 (n=5) | 2.77 +/- 1.84 (n=5) | 0.468 +/- 0.045 (n=5) |
| S4_combined_extreme | NinoAI-B0 | 0.0 +/- 0.0 (n=3) | 12.33 +/- 1.13 (n=3) | 2.40 +/- 3.20 (n=3) | 0.346 +/- 0.025 (n=3) |
| S4_combined_extreme | NinoAI-B1 | 0.0 +/- 0.0 (n=3) | 15.13 +/- 0.76 (n=3) | 0.44 +/- 0.26 (n=3) | 0.162 +/- 0.018 (n=3) |
| S4_combined_extreme | NinoAI-B4 | 0.0 +/- 0.0 (n=3) | 14.58 +/- 2.10 (n=3) | 0.45 +/- 0.12 (n=3) | 0.236 +/- 0.079 (n=3) |
| S4_combined_extreme | NinoAI-B8 | 0.0 +/- 0.0 (n=3) | 12.47 +/- 2.92 (n=3) | 1.67 +/- 1.17 (n=3) | 0.228 +/- 0.137 (n=3) |

![OOD 4-Scenario Comparison](fig2_ood_4scenario_comparison.png)

## 3. World Model & Training Convergence

![NinoAI Training and World Model](fig3_ninoai_training_and_wm.png)

- World Model Validation: `1step_rmse=2.010899782180786`, `h5_rmse=2.1533899856579253`, `cf_rank_acc=0.5833333333333334`.
- RL Training Budget: `20 episodes`, `update_steps=1056`, `best_step=1008`.

## 4. Fairness & Confounds Disclosure

This head-to-head comparison spans two distinct control architectures evaluated under matched Gazebo SDF worlds and goal tolerances (`0.25 m`), with the following explicit architectural confounds:

1. **Low-level Control Interface & Rate:** NinoAI commands `/cmd_vel` at 10 Hz (`control_dt_s=0.10s`) tracked by a 500 Hz wheel-velocity PI loop (`effort_drive_matched_075ms.yaml`, `max_velocity_control_torque=2.0 Nm`), whereas `torque-add_rl_2` (`Pure LADRC`, `Opt1 LADRC+SAC`) runs a 1000 Hz decoupled LADRC inner torque controller with RL torque residuals.
2. **State Estimation:** NinoAI uses a causal 2D LiDAR-corridor + wheel/IMU odometry estimator (`CausalCorridorEstimator`) without map-based AMCL, and logs both ground-truth cross-track error (`truth_ct_rmse_cm`) and causal estimated cross-track error (`est_ct_rmse_cm`). `torque-add_rl_2` reports Nav2 AMCL cross-track RMSE (`amcl_rmse_cm`).
3. **Training Sample Budget:** NinoAI trains end-to-end from staged real-Gazebo collection + short-horizon online/Dyna updates (`O(20-60)` Gazebo episodes), whereas `Opt1 LADRC+SAC 100K` trains for `100,000` RL steps.
4. **OOD URDF Payload Layout:** NinoAI OOD payload scenarios (`S1_payload_heavy_asym`, `S4_combined_extreme`) attach a non-colliding `ood_payload_link` inertial+visual wrapper xacro (`generate_payload_xacro`) to `base_link` so 2D LiDAR rays are never occluded; inertial perturbations match the nominal mass/COM offsets.
5. **Seed Counts & Statistical Spread:** NinoAI ID metrics are aggregated over `3` deterministic seeds per map (`3 x 3 = 9` ID episodes per arm) and `3` deterministic seeds per OOD scenario (`4 x 3 = 12` OOD episodes per arm); `torque-add_rl_2` reference rows report `n=5` seeds per map/scenario (`n=15` ID, `n=20` OOD).
