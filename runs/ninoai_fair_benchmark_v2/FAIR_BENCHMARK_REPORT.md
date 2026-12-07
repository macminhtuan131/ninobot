# NinoAI vs `torque-add_rl_2` Fair Head-to-Head Benchmark Report

Generated: 2026-12-06T13:02:37.954960+00:00

## 1. ID 3-Map Summary (`ALL_3_MAPS`: `long_hall`, `ramp_7cm`, `pothole_2cm`)

| Group | Source | Pass (%) | CT RMSE (cm) [Est/AMCL] | az_rms (m/s^2) | Avg Speed (m/s) | Speed Scale |
| --- | --- | --- | --- | --- | --- | --- |
| PID (torque-rl2) | torque-add_rl_2 | 86.7 +/- 35.2 (n=15) | 5.84 +/- 2.46 (n=15) [AMCL] | 2.97 +/- 2.93 (n=15) | 0.611 +/- 0.035 (n=15) | 1.000 +/- 0.000 (n=15) |
| LQR (torque-rl2) | torque-add_rl_2 | 100.0 +/- 0.0 (n=15) | 3.09 +/- 0.99 (n=15) [AMCL] | 3.51 +/- 3.11 (n=15) | 0.616 +/- 0.031 (n=15) | 1.000 +/- 0.000 (n=15) |
| SMC (torque-rl2) | torque-add_rl_2 | 86.7 +/- 35.2 (n=15) | 4.13 +/- 2.52 (n=15) [AMCL] | 3.39 +/- 2.70 (n=15) | 0.623 +/- 0.026 (n=15) | 1.000 +/- 0.000 (n=15) |
| Pure LADRC wc30 (torque-rl2) | torque-add_rl_2 | 80.0 +/- 41.4 (n=15) | 4.84 +/- 2.83 (n=15) [AMCL] | 3.30 +/- 2.69 (n=15) | 0.612 +/- 0.037 (n=15) | 1.000 +/- 0.000 (n=15) |
| Pure LADRC B115 (torque-rl2) | torque-add_rl_2 | 93.3 +/- 25.8 (n=15) | 3.32 +/- 1.49 (n=15) [AMCL] | 3.86 +/- 3.85 (n=15) | 0.615 +/- 0.032 (n=15) | 1.000 +/- 0.000 (n=15) |
| Opt1 LADRC+SAC 100K | torque-add_rl_2 | 100.0 +/- 0.0 (n=15) | 2.68 +/- 1.03 (n=15) [AMCL] | 2.79 +/- 2.42 (n=15) | 0.610 +/- 0.035 (n=15) | 0.979 +/- 0.012 (n=15) |
| NinoAI-B0 | NinoAI (Gazebo) | 100.0 +/- 0.0 (n=9) | 3.71 +/- 2.79 (n=9) [Truth] / 3.71 +/- 2.75 (n=9) [Est] | 3.82 +/- 3.40 (n=9) | 0.611 +/- 0.073 (n=9) | 1.000 +/- 0.000 (n=9) |
| NinoAI-B1 | NinoAI (Gazebo) | 88.9 +/- 33.3 (n=9) | 2.54 +/- 1.98 (n=9) [Truth] / 2.54 +/- 1.97 (n=9) [Est] | 1.88 +/- 2.09 (n=9) | 0.475 +/- 0.190 (n=9) | 0.758 +/- 0.275 (n=9) |
| NinoAI-B4 | NinoAI (Gazebo) | 100.0 +/- 0.0 (n=9) | 2.66 +/- 1.64 (n=9) [Truth] / 2.67 +/- 1.60 (n=9) [Est] | 2.93 +/- 1.77 (n=9) | 0.507 +/- 0.060 (n=9) | 0.794 +/- 0.009 (n=9) |
| NinoAI-B8 | NinoAI (Gazebo) | 100.0 +/- 0.0 (n=9) | 3.41 +/- 2.01 (n=9) [Truth] / 3.40 +/- 1.99 (n=9) [Est] | 2.98 +/- 2.09 (n=9) | 0.599 +/- 0.081 (n=9) | 0.908 +/- 0.036 (n=9) |

![ID 3-Map Pareto](fig1_id_3map_pareto.png)

## 2. OOD 4-Scenario Robustness (`ALL_OOD_SCENARIOS` & Per-Scenario)

| Scope | Group | Pass (%) | CT RMSE (cm) [AMCL / Truth] | az_rms (m/s^2) | Avg Speed (m/s) |
| --- | --- | --- | --- | --- | --- |
| ALL_OOD_SCENARIOS | PID (torque-rl2) | 40.0 +/- 50.3 (n=20) | 9.72 +/- 4.63 (n=20) [AMCL] | 3.76 +/- 2.38 (n=20) | 0.536 +/- 0.068 (n=20) |
| ALL_OOD_SCENARIOS | LQR (torque-rl2) | 50.0 +/- 51.3 (n=20) | 8.81 +/- 5.47 (n=20) [AMCL] | 4.77 +/- 3.29 (n=20) | 0.526 +/- 0.091 (n=20) |
| ALL_OOD_SCENARIOS | SMC (torque-rl2) | 30.0 +/- 47.0 (n=20) | 9.72 +/- 4.58 (n=20) [AMCL] | 6.02 +/- 4.30 (n=20) | 0.540 +/- 0.079 (n=20) |
| ALL_OOD_SCENARIOS | Pure LADRC B115 | 55.0 +/- 51.0 (n=20) | 8.58 +/- 5.20 (n=20) [AMCL] | 4.99 +/- 3.17 (n=20) | 0.536 +/- 0.072 (n=20) |
| ALL_OOD_SCENARIOS | Opt1 LADRC+SAC 100K | 60.0 +/- 50.3 (n=20) | 6.61 +/- 3.92 (n=20) [AMCL] | 4.12 +/- 2.90 (n=20) | 0.535 +/- 0.059 (n=20) |
| ALL_OOD_SCENARIOS | NinoAI-B0 | 66.7 +/- 49.2 (n=12) | 7.25 +/- 4.54 (n=12) [Truth] | 4.45 +/- 2.93 (n=12) | 0.490 +/- 0.133 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B1 | 58.3 +/- 51.5 (n=12) | 7.88 +/- 5.26 (n=12) [Truth] | 3.95 +/- 3.60 (n=12) | 0.414 +/- 0.171 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B4 | 50.0 +/- 52.2 (n=12) | 7.94 +/- 5.30 (n=12) [Truth] | 2.59 +/- 2.08 (n=12) | 0.391 +/- 0.120 (n=12) |
| ALL_OOD_SCENARIOS | NinoAI-B8 | 41.7 +/- 51.5 (n=12) | 6.81 +/- 4.72 (n=12) [Truth] | 3.07 +/- 2.93 (n=12) | 0.416 +/- 0.189 (n=12) |
| S1_payload_heavy_asym | PID (torque-rl2) | 20.0 +/- 44.7 (n=5) | 10.96 +/- 1.73 (n=5) [AMCL] | 5.81 +/- 2.62 (n=5) | 0.521 +/- 0.026 (n=5) |
| S1_payload_heavy_asym | LQR (torque-rl2) | 0.0 +/- 0.0 (n=5) | 11.83 +/- 2.39 (n=5) [AMCL] | 6.52 +/- 1.36 (n=5) | 0.467 +/- 0.088 (n=5) |
| S1_payload_heavy_asym | SMC (torque-rl2) | 0.0 +/- 0.0 (n=5) | 12.68 +/- 2.72 (n=5) [AMCL] | 7.51 +/- 3.72 (n=5) | 0.498 +/- 0.068 (n=5) |
| S1_payload_heavy_asym | Pure LADRC B115 | 20.0 +/- 44.7 (n=5) | 9.35 +/- 2.23 (n=5) [AMCL] | 6.05 +/- 2.08 (n=5) | 0.522 +/- 0.014 (n=5) |
| S1_payload_heavy_asym | Opt1 LADRC+SAC 100K | 60.0 +/- 54.8 (n=5) | 6.73 +/- 2.09 (n=5) [AMCL] | 5.31 +/- 3.71 (n=5) | 0.524 +/- 0.012 (n=5) |
| S1_payload_heavy_asym | NinoAI-B0 | 66.7 +/- 57.7 (n=3) | 9.44 +/- 3.42 (n=3) [Truth] | 6.34 +/- 1.66 (n=3) | 0.502 +/- 0.003 (n=3) |
| S1_payload_heavy_asym | NinoAI-B1 | 100.0 +/- 0.0 (n=3) | 6.23 +/- 0.63 (n=3) [Truth] | 5.87 +/- 2.15 (n=3) | 0.472 +/- 0.017 (n=3) |
| S1_payload_heavy_asym | NinoAI-B4 | 100.0 +/- 0.0 (n=3) | 4.92 +/- 0.34 (n=3) [Truth] | 3.99 +/- 0.59 (n=3) | 0.428 +/- 0.024 (n=3) |
| S1_payload_heavy_asym | NinoAI-B8 | 66.7 +/- 57.7 (n=3) | 7.12 +/- 0.28 (n=3) [Truth] | 4.56 +/- 1.83 (n=3) | 0.456 +/- 0.026 (n=3) |
| S2_slippery_ramp | PID (torque-rl2) | 100.0 +/- 0.0 (n=5) | 3.15 +/- 1.38 (n=5) [AMCL] | 2.07 +/- 0.77 (n=5) | 0.630 +/- 0.004 (n=5) |
| S2_slippery_ramp | LQR (torque-rl2) | 100.0 +/- 0.0 (n=5) | 2.31 +/- 0.42 (n=5) [AMCL] | 1.23 +/- 0.45 (n=5) | 0.636 +/- 0.004 (n=5) |
| S2_slippery_ramp | SMC (torque-rl2) | 100.0 +/- 0.0 (n=5) | 2.68 +/- 0.79 (n=5) [AMCL] | 2.29 +/- 1.67 (n=5) | 0.636 +/- 0.004 (n=5) |
| S2_slippery_ramp | Pure LADRC B115 | 100.0 +/- 0.0 (n=5) | 2.19 +/- 0.48 (n=5) [AMCL] | 1.88 +/- 0.54 (n=5) | 0.629 +/- 0.003 (n=5) |
| S2_slippery_ramp | Opt1 LADRC+SAC 100K | 80.0 +/- 44.7 (n=5) | 1.89 +/- 0.25 (n=5) [AMCL] | 1.61 +/- 1.12 (n=5) | 0.609 +/- 0.041 (n=5) |
| S2_slippery_ramp | NinoAI-B0 | 100.0 +/- 0.0 (n=3) | 0.91 +/- 0.15 (n=3) [Truth] | 1.60 +/- 0.71 (n=3) | 0.656 +/- 0.002 (n=3) |
| S2_slippery_ramp | NinoAI-B1 | 100.0 +/- 0.0 (n=3) | 1.76 +/- 0.90 (n=3) [Truth] | 0.84 +/- 0.61 (n=3) | 0.579 +/- 0.017 (n=3) |
| S2_slippery_ramp | NinoAI-B4 | 100.0 +/- 0.0 (n=3) | 1.81 +/- 0.92 (n=3) [Truth] | 1.45 +/- 0.90 (n=3) | 0.531 +/- 0.019 (n=3) |
| S2_slippery_ramp | NinoAI-B8 | 100.0 +/- 0.0 (n=3) | 0.86 +/- 0.31 (n=3) [Truth] | 1.32 +/- 0.49 (n=3) | 0.651 +/- 0.008 (n=3) |
| S3_unseen_cables_ood | PID (torque-rl2) | 40.0 +/- 54.8 (n=5) | 10.03 +/- 2.75 (n=5) [AMCL] | 5.47 +/- 1.13 (n=5) | 0.542 +/- 0.019 (n=5) |
| S3_unseen_cables_ood | LQR (torque-rl2) | 100.0 +/- 0.0 (n=5) | 5.96 +/- 1.58 (n=5) [AMCL] | 8.25 +/- 2.01 (n=5) | 0.559 +/- 0.005 (n=5) |
| S3_unseen_cables_ood | SMC (torque-rl2) | 20.0 +/- 44.7 (n=5) | 10.72 +/- 1.26 (n=5) [AMCL] | 8.29 +/- 3.59 (n=5) | 0.561 +/- 0.014 (n=5) |
| S3_unseen_cables_ood | Pure LADRC B115 | 100.0 +/- 0.0 (n=5) | 7.11 +/- 1.57 (n=5) [AMCL] | 8.12 +/- 1.51 (n=5) | 0.552 +/- 0.012 (n=5) |
| S3_unseen_cables_ood | Opt1 LADRC+SAC 100K | 100.0 +/- 0.0 (n=5) | 5.93 +/- 1.97 (n=5) [AMCL] | 6.79 +/- 0.88 (n=5) | 0.540 +/- 0.006 (n=5) |
| S3_unseen_cables_ood | NinoAI-B0 | 100.0 +/- 0.0 (n=3) | 6.72 +/- 0.55 (n=3) [Truth] | 7.76 +/- 0.93 (n=3) | 0.506 +/- 0.020 (n=3) |
| S3_unseen_cables_ood | NinoAI-B1 | 33.3 +/- 57.7 (n=3) | 8.39 +/- 3.29 (n=3) [Truth] | 8.38 +/- 0.76 (n=3) | 0.463 +/- 0.030 (n=3) |
| S3_unseen_cables_ood | NinoAI-B4 | 0.0 +/- 0.0 (n=3) | 10.35 +/- 0.55 (n=3) [Truth] | 4.24 +/- 2.84 (n=3) | 0.383 +/- 0.008 (n=3) |
| S3_unseen_cables_ood | NinoAI-B8 | 0.0 +/- 0.0 (n=3) | 9.06 +/- 2.06 (n=3) [Truth] | 5.71 +/- 4.06 (n=3) | 0.340 +/- 0.114 (n=3) |
| S4_combined_extreme | PID (torque-rl2) | 0.0 +/- 0.0 (n=5) | 14.75 +/- 1.36 (n=5) [AMCL] | 1.69 +/- 0.58 (n=5) | 0.452 +/- 0.024 (n=5) |
| S4_combined_extreme | LQR (torque-rl2) | 0.0 +/- 0.0 (n=5) | 15.15 +/- 3.06 (n=5) [AMCL] | 3.08 +/- 2.70 (n=5) | 0.443 +/- 0.040 (n=5) |
| S4_combined_extreme | SMC (torque-rl2) | 0.0 +/- 0.0 (n=5) | 12.80 +/- 1.96 (n=5) [AMCL] | 5.99 +/- 5.62 (n=5) | 0.462 +/- 0.052 (n=5) |
| S4_combined_extreme | Pure LADRC B115 | 0.0 +/- 0.0 (n=5) | 15.67 +/- 1.93 (n=5) [AMCL] | 3.93 +/- 3.71 (n=5) | 0.442 +/- 0.045 (n=5) |
| S4_combined_extreme | Opt1 LADRC+SAC 100K | 0.0 +/- 0.0 (n=5) | 11.91 +/- 1.12 (n=5) [AMCL] | 2.77 +/- 1.84 (n=5) | 0.468 +/- 0.045 (n=5) |
| S4_combined_extreme | NinoAI-B0 | 0.0 +/- 0.0 (n=3) | 11.94 +/- 0.39 (n=3) [Truth] | 2.11 +/- 1.03 (n=3) | 0.298 +/- 0.005 (n=3) |
| S4_combined_extreme | NinoAI-B1 | 0.0 +/- 0.0 (n=3) | 15.12 +/- 0.81 (n=3) [Truth] | 0.70 +/- 0.46 (n=3) | 0.144 +/- 0.014 (n=3) |
| S4_combined_extreme | NinoAI-B4 | 0.0 +/- 0.0 (n=3) | 14.68 +/- 2.59 (n=3) [Truth] | 0.67 +/- 0.11 (n=3) | 0.221 +/- 0.061 (n=3) |
| S4_combined_extreme | NinoAI-B8 | 0.0 +/- 0.0 (n=3) | 10.20 +/- 6.35 (n=3) [Truth] | 0.70 +/- 0.42 (n=3) | 0.216 +/- 0.168 (n=3) |

![OOD 4-Scenario Comparison](fig2_ood_4scenario_comparison.png)

## 3. World Model & Training Convergence

![NinoAI Training and World Model](fig3_ninoai_training_and_wm.png)

- World Model Validation: `1step_rmse=2.010899782180786`, `h5_rmse=2.1533899856579253`, `cf_rank_acc=0.5833333333333334`.
- RL Training Budget: `20 episodes`, `update_steps=1056`, `best_step=1008`.

## 4. Fairness & Confounds Disclosure

This head-to-head comparison spans two distinct control architectures evaluated under matched Gazebo SDF worlds and goal tolerances (`0.25 m`, `|yaw| <= 0.25 rad`), with the following explicit architectural confounds:

1. **Low-level Control Interface & Rate:** NinoAI commands `/cmd_vel` at 10 Hz (`control_dt_s=0.10s`) tracked by a 500 Hz wheel-velocity PI loop (`effort_drive_matched_075ms.yaml`, `max_velocity_control_torque=2.0 Nm`), whereas `torque-add_rl_2` (`Pure LADRC`, `Opt1 LADRC+SAC`) runs a 1000 Hz decoupled LADRC inner torque controller with RL torque residuals.
2. **State Estimation & Path Follower:** NinoAI pairs a causal 2D LiDAR-corridor + wheel/IMU estimator (`CausalCorridorEstimator`, hardcoded `hall_half_width_m=2.0`) with an analytical corridor PD follower, and logs both ground-truth (`truth_ct_rmse_cm`) and causal estimated (`est_ct_rmse_cm`) cross-track RMSE; `torque-add_rl_2` uses Nav2 DWB + AMCL (`amcl_rmse_cm`, ~1-2 cm localization floor).
3. **Training Sample Budget & Checkpoint Lineage:** NinoAI evaluates `best_model/model.pt` with its paired snapshot `world_model_bundle.pt` trained from staged real-Gazebo collection + short-horizon online/Dyna updates (`O(20-60)` Gazebo episodes), whereas `Opt1 LADRC+SAC 100K` trains for `100,000` RL steps. Stage-2 validation metrics (`world_model_metrics.json`) report the pre-finetune world model while online finetune metadata is tracked separately (`world_model_finetune_meta.json`).
4. **`min_alpha_floor` Asymmetry:** `NinoAI-B4` uses the envelope floor `min_alpha=0.60`, whereas calibrated `NinoAI-B8` (`conservative` preset) enforces `min_alpha_floor=0.65` in the governor candidate generator.
5. **`mission_pass` & IMU Parity Criteria:** `mission_pass` enforces 2D Euclidean goal arrival (`<= 0.25 m`), terminal heading `|yaw| <= 0.25 rad`, and ~50 Hz ground-truth cross-track excursion `truth_ct_max <= 0.20 m`; IMU metrics use 50 Hz ZOH weighting clipped to the active episode window with a 5 Hz low-pass filter and `0.10 s` jerk derivative gap cap.
6. **OOD URDF Payload Layout, Seed Counts & Export Scope:** OOD payload scenarios (`S1_payload_heavy_asym`, `S4_combined_extreme`) attach a non-colliding `ood_payload_link` inertial+visual wrapper xacro (`generate_payload_xacro`) to `base_link` so 2D LiDAR rays are never occluded. NinoAI aggregates `3` deterministic seeds per ID map (`3 x 3 = 9`) and `3` per OOD scenario (`4 x 3 = 12`) vs `n=5` (`n=15` ID, `n=20` OOD) in `torque-add_rl_2`. The `.npz` export (`NumpyNinoAIActor`) exports `GRUTemporalEncoder + RecurrentActor` only, excluding `NinoWorldEnsemble` and `PredictiveReferenceGovernor`.
