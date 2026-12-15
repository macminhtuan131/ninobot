# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-09T17:29:45.452077+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=88.9%`, `truth_ct_rmse_cm=2.28`, `az_rms=3.023`.

World Model Counterfactual Ranking Accuracy: `0.5833` (gate `>= 0.70`).

### Arm `B1` (NinoAI-B1) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.11 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.110 | < 3.023 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 66.7% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.5833 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | FAIL | 6.24 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.283 | < 3.023 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 0.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.5833 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | FAIL | 6.49 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.954 | < 3.023 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | FAIL | 66.7% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 0.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.5833 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 88.9% | 2.28 | 3.023 | 9 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.41 | 3.745 | 9 |
| `ALL_3_MAPS` | NinoAI-B1 | 100.0% | 1.11 | 3.110 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 6.24 | 3.283 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 6.49 | 2.954 | 9 |
| `long_hall` | NinoAI-B0 | 66.7% | 5.67 | 4.995 | 3 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 3.28 | 6.980 | 3 |
| `long_hall` | NinoAI-B1 | 100.0% | 2.73 | 6.880 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 5.54 | 6.286 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 6.35 | 5.406 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.49 | 2.528 | 3 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.34 | 2.421 | 3 |
| `ramp_7cm` | NinoAI-B1 | 100.0% | 0.39 | 1.315 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 6.54 | 2.006 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 6.49 | 1.816 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 0.67 | 1.546 | 3 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 0.62 | 1.833 | 3 |
| `pothole_2cm` | NinoAI-B1 | 100.0% | 0.22 | 1.135 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 6.64 | 1.558 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 6.62 | 1.641 | 3 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 100.0% | 1.67 | 3.535 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 1.52 | 3.148 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B1 | 100.0% | 1.24 | 1.644 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 100.0% | 6.64 | 3.958 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 100.0% | 6.77 | 2.489 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.48 | 8.512 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 3.79 | 7.922 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B1 | 100.0% | 2.87 | 3.045 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 7.49 | 8.919 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 8.27 | 2.467 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 100.0% | 0.63 | 1.537 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 100.0% | 0.34 | 1.165 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B1 | 100.0% | 0.23 | 0.658 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 100.0% | 6.52 | 1.326 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 100.0% | 6.43 | 1.798 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.54 | 1.564 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.44 | 1.189 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B1 | 100.0% | 0.26 | 1.109 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 6.63 | 1.418 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 6.59 | 1.302 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 2.02 | 2.526 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 1.51 | 2.316 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B1 | 100.0% | 1.60 | 1.764 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 5.94 | 4.170 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 5.78 | 4.389 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 83.3% | 2.72 | 3.934 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 83.3% | 2.37 | 3.764 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B1 | 83.3% | 1.96 | 3.169 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 83.3% | 7.41 | 3.450 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 83.3% | 7.94 | 3.562 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 3.00 | 3.532 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.87 | 5.043 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B1 | 100.0% | 1.56 | 3.204 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 6.97 | 6.191 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 6.62 | 3.895 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.96 | 2.089 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.64 | 4.146 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B1 | 100.0% | 1.73 | 5.393 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 6.85 | 2.848 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 7.35 | 4.543 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.79 | 1.660 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.56 | 3.848 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B1 | 100.0% | 2.47 | 4.004 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 7.36 | 2.963 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 7.22 | 5.783 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.29 | 2.563 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 2.24 | 3.100 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B1 | 100.0% | 1.93 | 2.773 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 5.51 | 4.101 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 5.77 | 2.570 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 4.42 | 3.067 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 3.43 | 6.707 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B1 | 100.0% | 2.72 | 5.559 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 7.50 | 2.463 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 7.57 | 3.449 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 0.0% | 7.99 | 4.410 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 0.0% | 7.66 | 6.671 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B1 | 0.0% | 7.85 | 4.580 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 0.0% | 11.89 | 5.984 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 0.0% | 16.77 | 1.184 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.43 | 12.721 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 3.37 | 5.160 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B1 | 100.0% | 2.02 | 3.779 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 7.95 | 5.066 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 7.89 | 7.589 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 3.74 | 9.431 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 3.32 | 5.114 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B1 | 100.0% | 2.56 | 4.831 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 7.92 | 6.811 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 8.98 | 7.687 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.20 | 1.493 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.04 | 0.795 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B1 | 100.0% | 0.02 | 0.770 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 6.51 | 0.847 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 6.39 | 1.473 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.00 | 0.959 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.01 | 0.119 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B1 | 0.0% | 0.00 | 0.129 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 6.54 | 0.122 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 6.56 | 0.201 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 0.77 | 2.556 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.76 | 1.406 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B1 | 100.0% | 0.08 | 0.828 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 7.01 | 1.116 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 6.94 | 1.467 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 1.08 | 2.724 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.54 | 3.056 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B1 | 100.0% | 0.55 | 2.183 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 6.91 | 2.884 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 7.29 | 2.901 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 66.7% | 6.47 | 4.467 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 50.0% | 8.31 | 3.236 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B1 | 66.7% | 3.30 | 3.603 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 41.7% | 9.42 | 5.209 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 33.3% | 9.02 | 3.136 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 66.7% | 8.88 | 4.404 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 4.19 | 4.312 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B1 | 100.0% | 2.71 | 5.127 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 66.7% | 7.93 | 6.319 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 66.7% | 6.57 | 6.237 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.57 | 2.226 | 3 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.32 | 3.738 | 3 |
| `S2_slippery_ramp` | NinoAI-B1 | 100.0% | 0.67 | 0.985 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 6.78 | 2.605 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 66.7% | 6.84 | 0.904 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 4.10 | 7.856 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 0.0% | 16.05 | 3.491 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B1 | 66.7% | 5.05 | 7.757 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 0.0% | 11.43 | 7.645 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 0.0% | 10.89 | 4.342 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 12.35 | 3.381 | 3 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 12.69 | 1.404 | 3 |
| `S4_combined_extreme` | NinoAI-B1 | 0.0% | 4.77 | 0.544 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 11.55 | 4.267 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 11.80 | 1.062 | 3 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 81.1% [65.8,90.5] | 51.4% [35.9,66.6] | 0.662 | 0.778 [0.650,0.838] | 2.18 | 4.60 | 5.04 | 7.48 | 3.10 | 4.069 | 35.74 | 36.21 | 16.73 | 12.45 | 0.41 | 0.287 | 18.3 | 0.154 |
| `B1` | 83.8% [68.9,92.3] | 37.8% [24.1,53.9] | 0.588 | 0.671 [0.606,0.720] | 1.59 | 3.55 | 3.97 | 9.47 | 2.61 | 3.245 | 32.18 | 32.57 | 15.40 | 14.04 | 0.28 | 0.251 | 15.2 | 0.177 |
| `B4` | 75.7% [59.9,86.6] | 48.6% [33.4,64.1] | 0.619 | 0.771 [0.587,0.834] | 6.63 | 10.14 | 10.64 | 0.40 | 3.13 | 3.651 | 33.67 | 34.25 | 16.55 | 13.43 | 4.77 | 0.279 | 16.2 | 0.072 |
| `B8` | 73.0% [57.0,84.6] | 43.2% [28.7,59.1] | 0.592 | 0.720 [0.546,0.812] | 6.78 | 10.30 | 10.90 | 0.61 | 3.20 | 3.430 | 31.39 | 32.58 | 15.56 | 13.80 | 5.05 | 0.280 | 16.6 | 0.071 |
| `B0_iso` | 78.4% [62.8,88.6] | 48.6% [33.4,64.1] | 0.635 | 0.771 [0.622,0.830] | 1.83 | 3.82 | 4.22 | 8.54 | 2.76 | 3.752 | 35.31 | 36.71 | 17.24 | 13.89 | 0.32 | 0.263 | 16.5 | 0.160 |

### Gen 3 Tier 1-3 Gates

- `B1`: `tier1=FAIL`, `tier2=FAIL`, `tier3=PASS`
- `B4`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`
- `B8`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B1` vs `B0` (n_pair=37, n_mut=29): barn_score: p_holm=0.0007, hv4d: p_holm=0.0710, ct_p95_cm: p_holm=0.0047, vdv_z_iso: p_holm=0.3467, az_rms: p_holm=0.0710, cot: p_holm=0.0000
- `B4` vs `B0` (n_pair=37, n_mut=27): barn_score: p_holm=0.0344, hv4d: p_holm=0.0001, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0155
- `B8` vs `B0` (n_pair=37, n_mut=25): barn_score: p_holm=0.0201, hv4d: p_holm=0.0000, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0221
- `B0_iso` vs `B0` (n_pair=37, n_mut=27): barn_score: p_holm=0.0946, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.0008, vdv_z_iso: p_holm=0.9377, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=37, n_mut=27): barn_score: p_holm=0.0946, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.0008, vdv_z_iso: p_holm=0.9377, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B1` vs `B0_iso` (n_pair=37, n_mut=29): barn_score: p_holm=0.0015, hv4d: p_holm=0.1306, ct_p95_cm: p_holm=0.0553, vdv_z_iso: p_holm=0.1184, az_rms: p_holm=0.0553, cot: p_holm=0.0015
- `B4` vs `B0_iso` (n_pair=37, n_mut=28): barn_score: p_holm=1.0000, hv4d: p_holm=0.0000, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B8` vs `B0_iso` (n_pair=37, n_mut=27): barn_score: p_holm=1.0000, hv4d: p_holm=0.0000, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
