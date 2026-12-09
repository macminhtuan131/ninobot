# Official Tuned Reference Targets on NinoAI Randomized Maps

Note: Reference controllers report `amcl_rmse_cm` (Nav2/AMCL stack, `real_time_factor=1.0`); NinoAI Gen 2 reports `truth_ct_rmse_cm` (causal LiDAR+odom follower). Same 20 Hz step (`0.05 s`), 1000 Hz inner loop, `0.75 m/s` nominal speed, identical actuator limits (`2.0 N*m`, `10.0 N*m/s`), and identical randomized `.sdf` / `.obj` obstacles.

## 1. Tuning Results on `TUNE_RANDOMIZED_WORLDS` (`s8001..s8004`, n=4)

| Family | Candidate | Pass | CT RMSE (cm) | `az_rms` (m/s^2) | Pareto (CT+az) | `v_avg` (m/s) | Torque (Nm) | Selected |
|---|---|---:|---:|---:|---:|---:|---:|:---:|
| `LQR` | `LQR_default` | 4/4 (100%) | 2.99 | 4.742 | 7.73 | 0.613 | 0.473 |  |
| `LQR` | `LQR_stiff_yaw` | 4/4 (100%) | 2.85 | 4.336 | 7.19 | 0.608 | 0.481 |  |
| `LQR` | `LQR_smooth` | 4/4 (100%) | 2.98 | 1.917 | 4.90 | 0.610 | 0.477 | **YES** |
| `PURE_DEC_LADRC` | `DEC_LADRC_b115` | 4/4 (100%) | 3.24 | 5.137 | 8.38 | 0.610 | 0.489 |  |
| `PURE_DEC_LADRC` | `DEC_LADRC_soft_lin` | 4/4 (100%) | 3.53 | 2.893 | 6.42 | 0.610 | 0.490 | **YES** |
| `PURE_DEC_LADRC` | `DEC_LADRC_stiff_yaw` | 4/4 (100%) | 3.30 | 3.531 | 6.83 | 0.610 | 0.488 |  |
| `SAC_SPEED_ONLY` | `SAC_SPEED_ONLY_default` | 4/4 (100%) | 3.71 | 2.900 | 6.61 | 0.580 | 0.478 | **YES** |
| `DEC_LADRC_SAC` | `DEC_LADRC_SAC_default` | 4/4 (100%) | 2.77 | 2.601 | 5.38 | 0.597 | 0.487 |  |
| `DEC_LADRC_SAC` | `DEC_LADRC_SAC_responsive` | 4/4 (100%) | 2.59 | 2.143 | 4.74 | 0.599 | 0.491 | **YES** |
| `DEC_LADRC_SAC` | `DEC_LADRC_SAC_soft_lin` | 4/4 (100%) | 3.31 | 3.488 | 6.80 | 0.600 | 0.487 |  |

## 2. Locked Targets on Unseen `HELD_OUT_RANDOMIZED_WORLDS` (`s9001..s9006`, n=6) vs NinoAI Gen 2

| Controller | Type | Pass | CT RMSE (cm) | `az_rms` (m/s^2) | Pareto (CT+az) | `v_avg` (m/s) |
|---|---|---:|---:|---:|---:|---:|
| **`LQR_smooth`** | Tuned Ref Target | 6/6 (100.0%) | 3.89 | 5.708 | 9.60 | 0.603 |
| **`DEC_LADRC_soft_lin`** | Tuned Ref Target | 6/6 (100.0%) | 4.56 | 5.066 | 9.62 | 0.601 |
| **`SAC_SPEED_ONLY_default`** | Tuned Ref Target | 5/6 (83.3%) | 4.27 | 4.190 | 8.46 | 0.581 |
| **`DEC_LADRC_SAC_responsive`** | Tuned Ref Target | 6/6 (100.0%) | 3.86 | 4.048 | 7.91 | 0.584 |
| `NinoAI-B0` (Gen 2) | NinoAI Current | 6/6 (100.0%) | 4.22 | 4.271 | 8.49 | 0.574 |
| `NinoAI-B1` (Gen 2) | NinoAI Current | 5/6 (83.3%) | 3.27 | 2.302 | 5.57 | 0.393 |
| `NinoAI-B4` (Gen 2) | NinoAI Current | 5/6 (83.3%) | 2.46 | 3.127 | 5.59 | 0.413 |
| `NinoAI-B8` (Gen 2) | NinoAI Current | 6/6 (100.0%) | 3.25 | 3.575 | 6.82 | 0.476 |

## 3. Per-World Held-Out Breakdown (Tuned Reference Targets)

| World | Controller | Pass | Outcome | CT RMSE (cm) | `az_rms` (m/s^2) | `v_avg` (m/s) |
|---|---|---:|---|---:|---:|---:|
| `rand_mixed_easy_s9001` | `LQR_smooth` | 100% | `SUCCEEDED` | 4.18 | 6.309 | 0.629 |
| `rand_mixed_medium_s9002` | `LQR_smooth` | 100% | `SUCCEEDED` | 3.04 | 5.618 | 0.608 |
| `rand_mixed_medium_s9003` | `LQR_smooth` | 100% | `SUCCEEDED` | 4.49 | 3.995 | 0.617 |
| `rand_mixed_hard_s9004` | `LQR_smooth` | 100% | `SUCCEEDED` | 4.86 | 5.504 | 0.602 |
| `rand_mixed_hard_s9005` | `LQR_smooth` | 100% | `SUCCEEDED` | 2.20 | 3.645 | 0.598 |
| `rand_cables_hard_s9006` | `LQR_smooth` | 100% | `SUCCEEDED` | 4.59 | 9.178 | 0.566 |
| `rand_mixed_easy_s9001` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 5.57 | 5.765 | 0.626 |
| `rand_mixed_medium_s9002` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 4.12 | 3.464 | 0.606 |
| `rand_mixed_medium_s9003` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 4.11 | 6.761 | 0.613 |
| `rand_mixed_hard_s9004` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 6.07 | 2.487 | 0.596 |
| `rand_mixed_hard_s9005` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 3.45 | 3.371 | 0.598 |
| `rand_cables_hard_s9006` | `DEC_LADRC_soft_lin` | 100% | `SUCCEEDED` | 4.04 | 8.548 | 0.569 |
| `rand_mixed_easy_s9001` | `SAC_SPEED_ONLY_default` | 100% | `SUCCEEDED` | 4.79 | 3.114 | 0.591 |
| `rand_mixed_medium_s9002` | `SAC_SPEED_ONLY_default` | 100% | `SUCCEEDED` | 4.61 | 3.952 | 0.589 |
| `rand_mixed_medium_s9003` | `SAC_SPEED_ONLY_default` | 100% | `SUCCEEDED` | 4.90 | 1.325 | 0.583 |
| `rand_mixed_hard_s9004` | `SAC_SPEED_ONLY_default` | 0% | `SUCCEEDED` | 4.44 | 2.295 | 0.600 |
| `rand_mixed_hard_s9005` | `SAC_SPEED_ONLY_default` | 100% | `SUCCEEDED` | 3.36 | 5.306 | 0.572 |
| `rand_cables_hard_s9006` | `SAC_SPEED_ONLY_default` | 100% | `SUCCEEDED` | 3.51 | 9.148 | 0.551 |
| `rand_mixed_easy_s9001` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 4.11 | 1.438 | 0.598 |
| `rand_mixed_medium_s9002` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 4.35 | 3.973 | 0.590 |
| `rand_mixed_medium_s9003` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 4.36 | 4.646 | 0.590 |
| `rand_mixed_hard_s9004` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 2.71 | 2.931 | 0.594 |
| `rand_mixed_hard_s9005` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 3.84 | 2.498 | 0.570 |
| `rand_cables_hard_s9006` | `DEC_LADRC_SAC_responsive` | 100% | `SUCCEEDED` | 3.80 | 8.802 | 0.560 |
