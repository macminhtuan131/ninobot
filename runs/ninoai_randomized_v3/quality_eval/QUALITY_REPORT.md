# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-07T05:23:43.416000+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=88.9%`, `truth_ct_rmse_cm=3.75`, `az_rms=3.402`.

World Model Counterfactual Ranking Accuracy: `0.7292` (gate `>= 0.70`).

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.52 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.883 | < 3.402 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.38 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 4.008 | < 3.402 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 88.9% | 3.75 | 3.402 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 2.52 | 2.883 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 2.38 | 4.008 | 9 |
| `long_hall` | NinoAI-B0 | 66.7% | 8.02 | 6.507 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 4.46 | 5.742 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 4.96 | 8.051 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.77 | 2.016 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 1.46 | 1.619 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.20 | 2.495 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 2.46 | 1.682 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.64 | 1.290 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 2.00 | 1.479 | 3 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 100.0% | 5.18 | 3.369 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 100.0% | 4.58 | 4.556 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 100.0% | 4.70 | 3.066 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 5.80 | 2.224 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 3.42 | 5.910 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 4.62 | 1.915 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 4.65 | 2.968 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 5.03 | 3.931 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 4.37 | 4.958 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 4.06 | 2.195 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 3.37 | 7.508 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 3.54 | 1.230 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 4.21 | 4.880 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 4.37 | 2.467 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 4.67 | 3.184 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 4.34 | 1.846 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 4.51 | 3.808 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 3.93 | 4.326 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 8.04 | 6.098 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 6.80 | 3.711 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 7.10 | 2.784 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 50.0% | 7.23 | 3.748 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 58.3% | 7.00 | 3.472 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 50.0% | 5.17 | 3.504 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 66.7% | 7.43 | 6.286 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 6.11 | 5.749 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 66.7% | 5.78 | 5.514 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 1.01 | 1.152 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 2.37 | 1.494 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.49 | 1.878 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 33.3% | 8.66 | 6.800 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 33.3% | 7.38 | 5.805 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 33.3% | 8.87 | 5.225 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 11.81 | 0.755 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 12.16 | 0.839 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 5.53 | 1.399 | 3 |
