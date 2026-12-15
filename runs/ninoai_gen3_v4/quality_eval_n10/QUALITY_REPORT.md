# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-13T22:48:20.007190+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=96.7%`, `truth_ct_rmse_cm=1.81`, `az_rms=3.255`.

World Model Counterfactual Ranking Accuracy (MC): `0.8125` (gate `>= 0.70`); Deterministic: `0.7083`.

### Arm `B1` (NinoAI-B1) — **PASS**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.15 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.489 | < 3.255 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 80.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 80.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.8125 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.20 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.275 | < 3.255 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.8125 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.26 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.220 | < 3.255 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 80.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 50.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.8125 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 96.7% | 1.81 | 3.255 | 30 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.18 | 3.376 | 30 |
| `ALL_3_MAPS` | NinoAI-B1 | 100.0% | 1.15 | 2.489 | 30 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.20 | 3.275 | 30 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.26 | 3.220 | 30 |
| `long_hall` | NinoAI-B0 | 90.0% | 4.31 | 6.094 | 10 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 2.84 | 6.978 | 10 |
| `long_hall` | NinoAI-B1 | 100.0% | 2.79 | 4.621 | 10 |
| `long_hall` | NinoAI-B4 | 100.0% | 3.03 | 6.846 | 10 |
| `long_hall` | NinoAI-B8 | 100.0% | 3.01 | 6.065 | 10 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.38 | 2.251 | 10 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.30 | 2.040 | 10 |
| `ramp_7cm` | NinoAI-B1 | 100.0% | 0.46 | 1.664 | 10 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.29 | 1.349 | 10 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.41 | 2.272 | 10 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 0.73 | 1.421 | 10 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 0.40 | 1.109 | 10 |
| `pothole_2cm` | NinoAI-B1 | 100.0% | 0.21 | 1.182 | 10 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 0.29 | 1.629 | 10 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 0.35 | 1.325 | 10 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 100.0% | 1.73 | 3.566 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 1.45 | 4.716 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B1 | 100.0% | 1.18 | 1.795 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 100.0% | 1.41 | 3.586 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 100.0% | 1.44 | 2.448 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.77 | 5.074 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 3.53 | 8.830 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B1 | 100.0% | 2.86 | 2.573 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 3.53 | 9.543 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 3.65 | 5.326 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 100.0% | 0.33 | 1.516 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 100.0% | 0.25 | 1.406 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B1 | 100.0% | 0.32 | 1.330 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 100.0% | 0.32 | 1.101 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 100.0% | 0.40 | 1.075 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.61 | 1.147 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.26 | 0.920 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B1 | 100.0% | 0.23 | 0.981 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.37 | 0.773 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.27 | 1.490 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 2.19 | 6.527 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 1.78 | 7.708 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B1 | 100.0% | 1.32 | 2.294 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 1.43 | 2.928 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 1.43 | 1.900 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 83.3% | 2.61 | 3.699 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 83.3% | 2.27 | 3.364 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B1 | 91.7% | 1.80 | 2.466 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 83.3% | 2.26 | 3.596 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 83.3% | 2.37 | 3.195 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 2.98 | 2.371 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.85 | 2.484 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B1 | 100.0% | 1.82 | 0.935 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.53 | 2.405 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 2.84 | 3.700 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.57 | 6.540 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.10 | 6.460 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B1 | 100.0% | 2.07 | 1.751 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.00 | 3.754 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 2.39 | 4.489 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.84 | 5.396 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.41 | 3.504 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B1 | 100.0% | 1.78 | 5.077 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.36 | 4.755 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 2.25 | 2.476 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.19 | 4.614 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 2.28 | 2.548 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B1 | 100.0% | 1.80 | 2.511 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.13 | 3.641 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 1.91 | 4.249 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 2.62 | 4.406 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 3.30 | 4.235 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B1 | 100.0% | 2.42 | 2.719 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 3.20 | 2.426 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 3.07 | 5.448 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 0.0% | 9.08 | 1.993 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 0.0% | 8.28 | 5.361 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B1 | 100.0% | 6.23 | 3.970 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 0.0% | 7.76 | 6.949 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 0.0% | 7.84 | 4.823 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.49 | 6.395 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 3.13 | 7.820 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B1 | 100.0% | 2.34 | 3.743 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 2.92 | 10.026 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 3.29 | 4.747 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 3.87 | 7.022 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 3.32 | 4.449 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B1 | 100.0% | 2.87 | 4.520 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 3.20 | 5.197 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 3.97 | 3.760 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.11 | 0.787 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.02 | 0.571 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B1 | 100.0% | 0.02 | 2.142 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 0.02 | 0.599 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 0.03 | 0.765 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.02 | 0.068 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.00 | 0.097 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B1 | 0.0% | 0.00 | 0.248 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 0.00 | 0.606 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 0.01 | 0.125 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 0.76 | 2.338 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.19 | 1.031 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B1 | 100.0% | 0.07 | 1.016 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 0.28 | 1.529 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 0.33 | 1.089 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 0.75 | 2.462 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.39 | 1.805 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B1 | 100.0% | 0.17 | 0.960 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 0.73 | 1.269 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 0.48 | 2.672 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 50.0% | 7.39 | 4.082 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 2.60 | 4.080 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B1 | 65.0% | 3.43 | 3.344 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 75.0% | 5.18 | 3.980 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 57.5% | 6.35 | 4.154 | 40 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 70.0% | 6.36 | 6.126 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 3.64 | 5.923 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B1 | 80.0% | 3.06 | 5.034 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 3.68 | 6.216 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 80.0% | 4.79 | 6.509 | 10 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.48 | 1.807 | 10 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.53 | 2.413 | 10 |
| `S2_slippery_ramp` | NinoAI-B1 | 100.0% | 0.72 | 1.512 | 10 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.53 | 1.518 | 10 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.55 | 2.111 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 30.0% | 9.73 | 6.337 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 3.40 | 6.888 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B1 | 80.0% | 3.99 | 6.024 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 100.0% | 3.40 | 6.202 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 50.0% | 6.64 | 6.259 | 10 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 13.00 | 2.058 | 10 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 2.84 | 1.095 | 10 |
| `S4_combined_extreme` | NinoAI-B1 | 0.0% | 5.95 | 0.807 | 10 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 13.11 | 1.983 | 10 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 13.43 | 1.736 | 10 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 73.3% [63.1,81.5] | 47.7% [37.4,58.1] | 0.611 | 0.750 [0.614,0.821] | 2.01 | 4.18 | 4.66 | 3.15 | 2.74 | 3.688 | 32.93 | 33.97 | 16.22 | 12.56 | 0.35 | 0.284 | 17.3 | 0.155 |
| `B1` | 82.6% [73.2,89.1] | 39.5% [29.9,50.1] | 0.585 | 0.686 [0.648,0.719] | 1.72 | 3.88 | 4.49 | 2.26 | 2.61 | 3.124 | 29.99 | 31.05 | 14.53 | 14.10 | 0.29 | 0.264 | 16.4 | 0.173 |
| `B4` | 86.0% [77.2,91.8] | 45.3% [35.3,55.8] | 0.650 | 0.733 [0.701,0.764] | 1.85 | 3.94 | 4.45 | 9.07 | 2.73 | 3.886 | 35.57 | 36.25 | 17.07 | 13.53 | 0.30 | 0.256 | 18.3 | 0.178 |
| `B8` | 77.9% [68.1,85.4] | 43.0% [33.1,53.6] | 0.602 | 0.727 [0.640,0.767] | 1.75 | 3.80 | 4.30 | 1.86 | 2.66 | 3.667 | 33.81 | 34.52 | 16.35 | 13.09 | 0.32 | 0.264 | 16.1 | 0.164 |
| `B0_iso` | 86.0% [77.2,91.8] | 45.3% [35.3,55.8] | 0.652 | 0.735 [0.701,0.768] | 1.84 | 3.90 | 4.41 | 8.46 | 2.73 | 4.152 | 37.90 | 38.64 | 17.90 | 13.06 | 0.28 | 0.254 | 18.3 | 0.169 |

### Gen 3 Tier 1-3 Gates

- `B1`: `tier1=FAIL`, `tier2=FAIL`, `tier3=PASS`
- `B4`: `tier1=FAIL`, `tier2=FAIL`, `tier3=PASS`
- `B8`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B1` vs `B0` (n_pair=86, n_mut=59): barn_score: p_holm=0.0030, hv4d: p_holm=0.0030, ct_p95_cm: p_holm=0.0030, vdv_z_iso: p_holm=0.0090, az_rms: p_holm=0.0011, cot: p_holm=0.0000
- `B4` vs `B0` (n_pair=86, n_mut=63): barn_score: p_holm=0.0021, hv4d: p_holm=0.0019, ct_p95_cm: p_holm=0.0003, vdv_z_iso: p_holm=0.4807, az_rms: p_holm=0.4156, cot: p_holm=0.0000
- `B8` vs `B0` (n_pair=86, n_mut=61): barn_score: p_holm=0.0000, hv4d: p_holm=0.1404, ct_p95_cm: p_holm=0.0019, vdv_z_iso: p_holm=0.5342, az_rms: p_holm=0.5342, cot: p_holm=0.0000
- `B0_iso` vs `B0` (n_pair=86, n_mut=63): barn_score: p_holm=0.0028, hv4d: p_holm=0.0124, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=86, n_mut=63): barn_score: p_holm=0.0028, hv4d: p_holm=0.0124, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B1` vs `B0_iso` (n_pair=86, n_mut=70): barn_score: p_holm=0.0000, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=0.0308, az_rms: p_holm=0.0040, cot: p_holm=0.0040
- `B4` vs `B0_iso` (n_pair=86, n_mut=74): barn_score: p_holm=0.1735, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=1.0000
- `B8` vs `B0_iso` (n_pair=86, n_mut=67): barn_score: p_holm=1.0000, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
