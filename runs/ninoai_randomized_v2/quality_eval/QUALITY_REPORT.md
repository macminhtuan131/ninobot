# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-06T16:59:32.986768+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=88.9%`, `truth_ct_rmse_cm=3.61`, `az_rms=3.694`.

World Model Counterfactual Ranking Accuracy: `0.7292` (gate `>= 0.70`).

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.53 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.022 | < 3.694 (B0) |
| `rand_pass_ge_83` | FAIL | 66.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | FAIL | 66.7% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | FAIL | 3.60 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.556 | < 3.694 (B0) |
| `rand_pass_ge_83` | FAIL | 66.7% | >= 83.3% |
| `ood_s1_ge_66` | FAIL | 0.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 88.9% | 3.61 | 3.694 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 2.53 | 3.022 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 3.60 | 2.556 | 9 |
| `long_hall` | NinoAI-B0 | 100.0% | 7.32 | 8.665 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 4.75 | 6.253 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 6.79 | 4.787 | 3 |
| `ramp_7cm` | NinoAI-B0 | 66.7% | 0.36 | 0.641 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 1.06 | 1.771 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.86 | 1.748 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 3.15 | 1.776 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.79 | 1.042 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 3.16 | 1.133 | 3 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 66.7% | 8.00 | 4.755 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 66.7% | 8.46 | 2.499 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 66.7% | 9.41 | 3.412 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 5.49 | 8.064 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 3.24 | 2.551 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 4.83 | 3.019 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 5.55 | 5.485 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 5.46 | 3.181 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 4.73 | 3.191 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 4.75 | 3.349 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 4.13 | 4.021 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 5.00 | 2.418 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 5.59 | 4.690 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 5.19 | 3.067 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 5.69 | 4.207 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 0.0% | 9.22 | 6.426 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 0.0% | 14.62 | 1.567 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 0.0% | 17.32 | 4.274 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 0.0% | 17.41 | 0.518 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 0.0% | 18.12 | 0.605 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 0.0% | 18.90 | 3.364 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 50.0% | 7.15 | 4.420 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 41.7% | 4.89 | 3.222 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 33.3% | 8.44 | 3.491 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 0.0% | 8.67 | 6.689 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 66.7% | 6.35 | 4.787 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 0.0% | 10.66 | 3.467 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.76 | 1.385 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 66.7% | 1.81 | 1.649 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 1.29 | 1.713 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 7.32 | 7.608 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 33.3% | 4.34 | 5.418 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 33.3% | 8.70 | 7.944 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 11.83 | 1.995 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 7.06 | 1.034 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 13.12 | 0.841 | 3 |
