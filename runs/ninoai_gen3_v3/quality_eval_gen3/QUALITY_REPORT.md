# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-10T15:53:25.492500+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=1.65`, `az_rms=2.942`.

World Model Counterfactual Ranking Accuracy: `0.6458` (gate `>= 0.70`).

### Arm `B1` (NinoAI-B1) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | FAIL | 88.9% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.57 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.033 | < 2.942 (B0) |
| `rand_pass_ge_83` | FAIL | 75.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6458 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.41 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.494 | < 2.942 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 66.7% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6458 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.43 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.006 | < 2.942 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 0.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6458 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 1.65 | 2.942 | 9 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.37 | 2.784 | 9 |
| `ALL_3_MAPS` | NinoAI-B1 | 88.9% | 1.57 | 3.033 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.41 | 3.494 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.43 | 3.006 | 9 |
| `long_hall` | NinoAI-B0 | 100.0% | 3.82 | 5.385 | 3 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 3.33 | 5.974 | 3 |
| `long_hall` | NinoAI-B1 | 66.7% | 4.09 | 7.547 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 3.14 | 7.366 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 3.44 | 6.365 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.43 | 1.742 | 3 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.26 | 1.243 | 3 |
| `ramp_7cm` | NinoAI-B1 | 100.0% | 0.40 | 0.560 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.39 | 1.379 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.25 | 1.231 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 0.69 | 1.699 | 3 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 0.53 | 1.136 | 3 |
| `pothole_2cm` | NinoAI-B1 | 100.0% | 0.23 | 0.991 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 0.69 | 1.736 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 0.61 | 1.423 | 3 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 100.0% | 1.79 | 2.481 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 1.43 | 3.268 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B1 | 100.0% | 1.18 | 2.042 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 100.0% | 1.59 | 2.825 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 100.0% | 1.64 | 3.151 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.82 | 3.726 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 3.51 | 6.927 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B1 | 100.0% | 2.86 | 5.116 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 3.41 | 3.924 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 3.83 | 5.842 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 100.0% | 0.51 | 1.401 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 100.0% | 0.12 | 1.479 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B1 | 100.0% | 0.30 | 0.671 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 100.0% | 0.34 | 1.330 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 100.0% | 0.09 | 1.290 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.57 | 1.586 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.30 | 1.702 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B1 | 100.0% | 0.22 | 0.910 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.49 | 1.364 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.34 | 1.713 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 2.26 | 3.213 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 1.80 | 2.965 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B1 | 100.0% | 1.33 | 1.472 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 2.11 | 4.680 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 2.29 | 3.759 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 91.7% | 2.64 | 3.919 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 83.3% | 2.58 | 4.324 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B1 | 75.0% | 1.63 | 2.482 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 91.7% | 2.21 | 3.813 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 83.3% | 1.98 | 2.911 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 3.09 | 2.607 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 2.83 | 3.630 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B1 | 100.0% | 1.37 | 3.271 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.21 | 3.168 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 1.33 | 1.974 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.49 | 4.913 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.63 | 2.117 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B1 | 100.0% | 1.97 | 3.229 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.15 | 3.422 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 2.30 | 7.294 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 3.21 | 4.957 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 3.13 | 2.427 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B1 | 100.0% | 2.12 | 1.763 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.73 | 3.432 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 2.12 | 3.614 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.45 | 5.978 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 2.33 | 8.933 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B1 | 100.0% | 1.88 | 4.290 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.33 | 7.531 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 2.43 | 3.510 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 4.17 | 5.753 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 3.30 | 6.252 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B1 | 0.0% | 0.05 | 0.285 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 2.90 | 4.697 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 0.0% | 0.15 | 0.386 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 6.75 | 4.061 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 0.0% | 9.45 | 5.495 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B1 | 0.0% | 7.25 | 4.447 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 6.67 | 6.342 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 7.34 | 3.387 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.47 | 7.063 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 3.04 | 9.820 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B1 | 100.0% | 2.11 | 4.107 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 3.24 | 7.055 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 3.11 | 5.306 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 4.40 | 6.487 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 3.40 | 9.013 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B1 | 100.0% | 2.20 | 5.426 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 3.24 | 5.309 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 3.52 | 5.743 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.06 | 1.552 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.05 | 0.635 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B1 | 100.0% | 0.02 | 0.471 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 0.02 | 0.766 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 0.03 | 0.685 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.00 | 0.105 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.01 | 0.068 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B1 | 0.0% | 0.00 | 0.191 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 0.01 | 0.191 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 0.01 | 0.126 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 0.72 | 1.246 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.22 | 2.027 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B1 | 100.0% | 0.10 | 0.905 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 0.52 | 1.053 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 0.33 | 1.366 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 0.85 | 2.307 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.58 | 1.476 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B1 | 100.0% | 0.48 | 1.396 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 0.54 | 2.794 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 1.09 | 1.542 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 66.7% | 6.64 | 4.740 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 5.24 | 4.337 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B1 | 58.3% | 4.75 | 3.632 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 58.3% | 6.96 | 3.687 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 41.7% | 6.08 | 3.431 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 100.0% | 4.90 | 6.668 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 4.20 | 6.310 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B1 | 100.0% | 3.60 | 5.627 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 66.7% | 7.57 | 5.080 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 66.7% | 7.35 | 6.115 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.34 | 3.045 | 3 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.43 | 2.177 | 3 |
| `S2_slippery_ramp` | NinoAI-B1 | 100.0% | 0.71 | 1.142 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.61 | 0.876 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.86 | 1.421 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 66.7% | 8.59 | 7.134 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 3.52 | 7.233 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B1 | 33.3% | 5.45 | 6.491 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 66.7% | 5.94 | 7.889 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 0.0% | 11.29 | 5.662 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 12.73 | 2.114 | 3 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 12.80 | 1.627 | 3 |
| `S4_combined_extreme` | NinoAI-B1 | 0.0% | 9.23 | 1.267 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 13.74 | 0.904 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 4.81 | 0.523 | 3 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 86.5% [72.0,94.1] | 51.4% [35.9,66.6] | 0.698 | 0.789 [0.721,0.853] | 2.43 | 4.92 | 5.49 | 3.91 | 3.32 | 3.972 | 36.60 | 37.88 | 18.07 | 13.03 | 0.54 | 0.307 | 19.6 | 0.156 |
| `B1` | 75.7% [59.9,86.6] | 37.8% [24.1,53.9] | 0.537 | 0.663 [0.479,0.719] | 1.48 | 3.28 | 3.79 | 8.39 | 2.37 | 2.806 | 26.45 | 26.87 | 13.03 | 12.79 | 0.26 | 0.245 | 13.8 | 0.182 |
| `B4` | 83.8% [68.9,92.3] | 48.6% [33.4,64.1] | 0.666 | 0.770 [0.688,0.833] | 2.06 | 4.35 | 4.94 | 3.90 | 3.04 | 3.854 | 34.94 | 35.66 | 16.91 | 12.38 | 0.43 | 0.301 | 17.4 | 0.169 |
| `B8` | 75.7% [59.9,86.6] | 43.2% [28.7,59.1] | 0.577 | 0.717 [0.547,0.783] | 1.98 | 4.38 | 4.87 | 0.47 | 2.79 | 3.280 | 30.56 | 31.45 | 14.67 | 13.41 | 0.43 | 0.277 | 14.8 | 0.166 |
| `B0_iso` | 86.5% [72.0,94.1] | 51.4% [35.9,66.6] | 0.678 | 0.760 [0.704,0.815] | 2.00 | 4.22 | 4.78 | 6.85 | 2.96 | 4.113 | 39.66 | 40.86 | 19.99 | 13.66 | 0.37 | 0.258 | 17.9 | 0.173 |

### Gen 3 Tier 1-3 Gates

- `B1`: `tier1=FAIL`, `tier2=FAIL`, `tier3=PASS`
- `B4`: `tier1=FAIL`, `tier2=PASS`, `tier3=FAIL`
- `B8`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B1` vs `B0` (n_pair=37, n_mut=27): barn_score: p_holm=0.0000, hv4d: p_holm=0.0097, ct_p95_cm: p_holm=0.0097, vdv_z_iso: p_holm=0.0097, az_rms: p_holm=0.0045, cot: p_holm=0.0000
- `B4` vs `B0` (n_pair=37, n_mut=30): barn_score: p_holm=0.0002, hv4d: p_holm=0.6958, ct_p95_cm: p_holm=0.1381, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0356
- `B8` vs `B0` (n_pair=37, n_mut=28): barn_score: p_holm=0.0000, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=0.5025, cot: p_holm=0.0000
- `B0_iso` vs `B0` (n_pair=37, n_mut=31): barn_score: p_holm=0.0001, hv4d: p_holm=0.1485, ct_p95_cm: p_holm=0.0033, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=37, n_mut=31): barn_score: p_holm=0.0001, hv4d: p_holm=0.1485, ct_p95_cm: p_holm=0.0033, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B1` vs `B0_iso` (n_pair=37, n_mut=28): barn_score: p_holm=0.0000, hv4d: p_holm=0.5563, ct_p95_cm: p_holm=0.2206, vdv_z_iso: p_holm=0.0126, az_rms: p_holm=0.0053, cot: p_holm=0.5563
- `B4` vs `B0_iso` (n_pair=37, n_mut=30): barn_score: p_holm=0.0130, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=0.3844, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B8` vs `B0_iso` (n_pair=37, n_mut=27): barn_score: p_holm=0.0000, hv4d: p_holm=0.7419, ct_p95_cm: p_holm=0.7419, vdv_z_iso: p_holm=0.9397, az_rms: p_holm=0.9397, cot: p_holm=0.0001
