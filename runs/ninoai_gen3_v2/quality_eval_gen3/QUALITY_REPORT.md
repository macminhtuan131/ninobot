# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-10T06:55:30.629842+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=88.9%`, `truth_ct_rmse_cm=2.34`, `az_rms=3.773`.

World Model Counterfactual Ranking Accuracy: `0.6250` (gate `>= 0.70`).

### Arm `B1` (NinoAI-B1) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.02 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.717 | < 3.773 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6250 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.61 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.508 | < 3.773 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 0.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6250 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.60 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.088 | < 3.773 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6250 | >= 0.70 |

Summary metrics: `tune_pass_pct=75.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 88.9% | 2.34 | 3.773 | 9 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.50 | 3.741 | 9 |
| `ALL_3_MAPS` | NinoAI-B1 | 100.0% | 1.02 | 2.717 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.61 | 3.508 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.60 | 3.088 | 9 |
| `long_hall` | NinoAI-B0 | 66.7% | 5.91 | 6.836 | 3 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 3.67 | 7.162 | 3 |
| `long_hall` | NinoAI-B1 | 100.0% | 2.40 | 5.279 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 3.79 | 7.115 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 3.70 | 5.989 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.35 | 3.041 | 3 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.27 | 2.207 | 3 |
| `ramp_7cm` | NinoAI-B1 | 100.0% | 0.41 | 1.587 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.34 | 1.589 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.40 | 1.834 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 0.77 | 1.443 | 3 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 0.56 | 1.854 | 3 |
| `pothole_2cm` | NinoAI-B1 | 100.0% | 0.25 | 1.284 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 0.70 | 1.821 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 0.70 | 1.443 | 3 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 100.0% | 1.45 | 3.023 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 1.97 | 2.971 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B1 | 100.0% | 1.44 | 3.227 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 100.0% | 1.58 | 3.131 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 75.0% | 1.43 | 2.609 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.74 | 3.924 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 4.01 | 4.537 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B1 | 100.0% | 2.74 | 6.598 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 4.16 | 6.276 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 0.0% | 3.10 | 4.368 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 100.0% | 0.18 | 1.273 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 100.0% | 0.46 | 3.651 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B1 | 100.0% | 0.36 | 0.576 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 100.0% | 0.06 | 1.760 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 100.0% | 0.32 | 1.410 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.45 | 1.409 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.58 | 1.729 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B1 | 100.0% | 0.43 | 1.094 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.38 | 1.196 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.76 | 1.477 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 1.42 | 5.486 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 2.82 | 1.969 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B1 | 100.0% | 2.23 | 4.639 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 1.72 | 3.290 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 1.54 | 3.179 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 83.3% | 2.94 | 3.391 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 83.3% | 2.54 | 3.465 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B1 | 91.7% | 1.84 | 2.266 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 83.3% | 2.60 | 3.168 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 83.3% | 2.73 | 2.552 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 1.83 | 3.653 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 2.50 | 3.305 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B1 | 100.0% | 1.67 | 2.749 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.55 | 3.061 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 2.53 | 2.534 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.82 | 6.898 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.47 | 4.180 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B1 | 100.0% | 1.91 | 3.635 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.42 | 3.536 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 2.30 | 2.282 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.93 | 2.060 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.76 | 3.234 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B1 | 100.0% | 2.04 | 1.129 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.65 | 2.969 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 3.13 | 2.017 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.03 | 3.051 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 2.28 | 1.871 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B1 | 100.0% | 1.62 | 2.494 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.46 | 3.904 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 2.31 | 5.671 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 2.96 | 2.014 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 3.30 | 10.672 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B1 | 100.0% | 2.86 | 3.798 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 3.83 | 5.979 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 3.26 | 4.245 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 0.0% | 13.35 | 3.243 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 0.0% | 8.63 | 4.529 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B1 | 100.0% | 6.14 | 3.082 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 0.0% | 8.78 | 2.748 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 0.0% | 10.47 | 3.073 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.17 | 6.181 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 3.08 | 4.525 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B1 | 100.0% | 2.52 | 1.836 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 3.10 | 5.300 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 3.05 | 2.635 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 4.27 | 7.873 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 3.83 | 4.975 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B1 | 100.0% | 2.80 | 4.827 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 4.11 | 4.725 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 3.51 | 3.438 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.04 | 1.532 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.25 | 0.727 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B1 | 100.0% | 0.02 | 0.522 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 0.04 | 1.356 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 0.20 | 0.727 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.01 | 0.077 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.00 | 0.093 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B1 | 0.0% | 0.00 | 0.128 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 0.01 | 0.214 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 0.06 | 0.260 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 0.79 | 1.552 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.67 | 1.614 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B1 | 100.0% | 0.07 | 1.263 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 0.54 | 2.287 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 0.60 | 1.496 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 1.04 | 2.562 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.71 | 1.851 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B1 | 100.0% | 0.46 | 1.732 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 0.66 | 1.939 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 1.35 | 2.248 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 50.0% | 8.80 | 4.706 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 50.0% | 7.42 | 4.287 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B1 | 58.3% | 5.66 | 4.203 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 50.0% | 7.27 | 3.560 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 66.7% | 5.98 | 3.559 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 66.7% | 9.25 | 6.289 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 66.7% | 6.21 | 7.435 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B1 | 100.0% | 2.82 | 7.296 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 4.74 | 6.308 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 66.7% | 6.06 | 6.446 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.70 | 3.169 | 3 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.77 | 2.806 | 3 |
| `S2_slippery_ramp` | NinoAI-B1 | 100.0% | 0.63 | 1.708 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.35 | 2.763 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.54 | 1.833 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 33.3% | 11.78 | 4.853 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 33.3% | 9.99 | 4.705 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B1 | 33.3% | 5.72 | 5.174 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 0.0% | 11.14 | 4.252 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 100.0% | 4.30 | 4.828 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 13.48 | 4.511 | 3 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 12.71 | 2.203 | 3 |
| `S4_combined_extreme` | NinoAI-B1 | 0.0% | 13.47 | 2.635 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 12.85 | 0.916 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 13.01 | 1.128 | 3 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 75.7% [59.9,86.6] | 54.1% [38.4,69.0] | 0.631 | 0.788 [0.582,0.852] | 1.97 | 4.14 | 4.74 | 5.90 | 2.83 | 3.992 | 35.02 | 36.06 | 16.88 | 12.71 | 0.37 | 0.283 | 16.5 | 0.149 |
| `B1` | 83.8% [68.9,92.3] | 40.5% [26.3,56.5] | 0.586 | 0.676 [0.601,0.726] | 1.67 | 3.67 | 4.28 | 6.04 | 2.66 | 3.090 | 29.90 | 31.03 | 14.49 | 14.16 | 0.42 | 0.273 | 15.0 | 0.176 |
| `B4` | 78.4% [62.8,88.6] | 48.6% [33.4,64.1] | 0.639 | 0.775 [0.624,0.836] | 2.02 | 4.19 | 4.71 | 6.48 | 2.84 | 3.668 | 32.61 | 33.24 | 15.69 | 12.48 | 0.37 | 0.278 | 17.1 | 0.163 |
| `B8` | 81.1% [65.8,90.5] | 51.4% [35.9,66.6] | 0.658 | 0.774 [0.639,0.840] | 2.13 | 4.51 | 5.01 | 4.97 | 3.11 | 3.148 | 28.52 | 29.10 | 13.66 | 13.29 | 0.42 | 0.284 | 17.6 | 0.169 |
| `B0_iso` | 78.4% [62.8,88.6] | 51.4% [35.9,66.6] | 0.641 | 0.780 [0.628,0.840] | 2.07 | 4.46 | 4.96 | 6.54 | 2.90 | 3.911 | 34.87 | 35.62 | 17.24 | 12.52 | 0.41 | 0.276 | 16.7 | 0.155 |

### Gen 3 Tier 1-3 Gates

- `B1`: `tier1=FAIL`, `tier2=FAIL`, `tier3=PASS`
- `B4`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`
- `B8`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B1` vs `B0` (n_pair=37, n_mut=28): barn_score: p_holm=0.0078, hv4d: p_holm=0.0060, ct_p95_cm: p_holm=0.0104, vdv_z_iso: p_holm=0.0104, az_rms: p_holm=0.0078, cot: p_holm=0.0000
- `B4` vs `B0` (n_pair=37, n_mut=27): barn_score: p_holm=0.0206, hv4d: p_holm=0.6789, ct_p95_cm: p_holm=0.9377, vdv_z_iso: p_holm=0.9377, az_rms: p_holm=0.9377, cot: p_holm=0.0010
- `B8` vs `B0` (n_pair=37, n_mut=27): barn_score: p_holm=0.1372, hv4d: p_holm=0.1372, ct_p95_cm: p_holm=0.9992, vdv_z_iso: p_holm=0.0420, az_rms: p_holm=0.0444, cot: p_holm=0.9992
- `B0_iso` vs `B0` (n_pair=37, n_mut=26): barn_score: p_holm=0.0154, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0003
- `B0` vs `B0_iso` (n_pair=37, n_mut=26): barn_score: p_holm=0.0154, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0003
- `B1` vs `B0_iso` (n_pair=37, n_mut=28): barn_score: p_holm=0.0046, hv4d: p_holm=0.0355, ct_p95_cm: p_holm=0.0001, vdv_z_iso: p_holm=0.0946, az_rms: p_holm=0.0355, cot: p_holm=0.0000
- `B4` vs `B0_iso` (n_pair=37, n_mut=28): barn_score: p_holm=1.0000, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.9415, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=1.0000
- `B8` vs `B0_iso` (n_pair=37, n_mut=27): barn_score: p_holm=0.9317, hv4d: p_holm=0.5396, ct_p95_cm: p_holm=0.9317, vdv_z_iso: p_holm=0.5396, az_rms: p_holm=0.2178, cot: p_holm=0.0029
