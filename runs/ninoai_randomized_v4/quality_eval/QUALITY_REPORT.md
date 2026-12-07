# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-07T07:45:49.727241+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=2.87`, `az_rms=2.846`.

World Model Counterfactual Ranking Accuracy: `0.7708` (gate `>= 0.70`).

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.33 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.300 | < 2.846 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | FAIL | 33.3% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 33.3% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7708 | >= 0.70 |

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.90 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.376 | < 2.846 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 66.7% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 66.7% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7708 | >= 0.70 |

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 2.87 | 2.846 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 2.33 | 3.300 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 2.90 | 3.376 | 9 |
| `long_hall` | NinoAI-B0 | 100.0% | 5.79 | 5.716 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 4.08 | 6.006 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 5.15 | 5.538 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.42 | 1.373 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.41 | 2.822 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.78 | 2.985 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 2.39 | 1.448 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 2.51 | 1.073 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 2.78 | 1.605 | 3 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 100.0% | 4.78 | 4.335 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 100.0% | 3.71 | 4.981 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 100.0% | 4.34 | 4.107 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 4.06 | 6.778 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 3.62 | 4.775 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 2.99 | 2.916 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 3.91 | 3.893 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 3.53 | 8.493 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 4.20 | 4.836 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 5.13 | 3.307 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 3.42 | 1.279 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 3.97 | 3.497 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 4.61 | 3.259 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.89 | 4.360 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 3.42 | 2.980 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 3.81 | 3.807 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 3.58 | 3.119 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 4.53 | 4.202 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 7.13 | 4.964 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 5.25 | 7.860 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 6.95 | 6.213 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 75.0% | 6.61 | 3.606 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 41.7% | 7.05 | 3.512 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 58.3% | 7.77 | 4.765 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 100.0% | 6.85 | 5.730 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 33.3% | 8.97 | 3.946 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 66.7% | 7.30 | 5.271 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.51 | 0.908 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.97 | 1.091 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.61 | 4.624 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 6.37 | 7.043 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 33.3% | 8.48 | 5.851 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 66.7% | 8.77 | 8.071 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 12.72 | 0.741 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 9.78 | 3.162 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 14.40 | 1.095 | 3 |
