# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-09T07:34:29.065885+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=3.00`, `az_rms=3.869`.

World Model Counterfactual Ranking Accuracy: `0.7083` (gate `>= 0.70`).

### Arm `B1` (NinoAI-B1) — **PASS**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.59 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.156 | < 3.869 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7083 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.96 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.380 | < 3.869 (B0) |
| `rand_pass_ge_83` | PASS | 83.3% | >= 83.3% |
| `ood_s1_ge_66` | FAIL | 50.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 50.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7083 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | FAIL | 83.3% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 2.49 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.149 | < 3.869 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | FAIL | 50.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7083 | >= 0.70 |

Summary metrics: `tune_pass_pct=100.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 3.00 | 3.869 | 6 |
| `ALL_3_MAPS` | NinoAI-B1 | 100.0% | 2.59 | 3.156 | 6 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.96 | 2.380 | 6 |
| `ALL_3_MAPS` | NinoAI-B8 | 83.3% | 2.49 | 3.149 | 6 |
| `long_hall` | NinoAI-B0 | 100.0% | 6.32 | 7.180 | 2 |
| `long_hall` | NinoAI-B1 | 100.0% | 5.39 | 6.407 | 2 |
| `long_hall` | NinoAI-B4 | 100.0% | 3.54 | 3.693 | 2 |
| `long_hall` | NinoAI-B8 | 50.0% | 4.93 | 6.689 | 2 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.29 | 2.688 | 2 |
| `ramp_7cm` | NinoAI-B1 | 100.0% | 1.28 | 2.194 | 2 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 1.33 | 2.281 | 2 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 1.16 | 1.174 | 2 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 2.38 | 1.740 | 2 |
| `pothole_2cm` | NinoAI-B1 | 100.0% | 1.09 | 0.869 | 2 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.02 | 1.165 | 2 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 1.38 | 1.584 | 2 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 100.0% | 2.54 | 3.833 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B1 | 100.0% | 1.66 | 3.293 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 100.0% | 1.70 | 2.345 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 100.0% | 1.81 | 1.993 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 5.63 | 8.505 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B1 | 100.0% | 4.05 | 5.886 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 4.66 | 5.022 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 4.39 | 4.859 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 100.0% | 0.06 | 0.773 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B1 | 100.0% | 0.02 | 0.555 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 100.0% | 0.02 | 0.824 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 100.0% | 0.02 | 0.695 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 2.00 | 1.027 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B1 | 100.0% | 0.38 | 1.273 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.53 | 0.946 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.50 | 0.926 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 2.46 | 5.028 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B1 | 100.0% | 2.20 | 5.460 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 1.61 | 2.588 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 2.33 | 1.490 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 100.0% | 4.22 | 4.271 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B1 | 83.3% | 3.27 | 2.302 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 83.3% | 2.46 | 3.127 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 100.0% | 3.25 | 3.575 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 4.46 | 4.014 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B1 | 100.0% | 3.10 | 1.350 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.40 | 2.754 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 3.19 | 3.005 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.97 | 1.714 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B1 | 100.0% | 2.24 | 1.204 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.52 | 4.187 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 2.32 | 5.478 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 4.05 | 3.618 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B1 | 100.0% | 4.11 | 1.502 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.52 | 4.064 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 2.66 | 2.640 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 3.30 | 4.605 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B1 | 100.0% | 3.08 | 4.349 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 1.90 | 4.966 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 2.14 | 3.964 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 3.00 | 3.694 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B1 | 0.0% | 0.08 | 0.156 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 0.0% | 0.15 | 0.218 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 2.65 | 3.379 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 7.50 | 7.984 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B1 | 100.0% | 7.01 | 5.248 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 5.26 | 2.574 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 6.53 | 2.984 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 62.5% | 7.36 | 4.987 | 8 |
| `ALL_OOD_SCENARIOS` | NinoAI-B1 | 75.0% | 5.29 | 5.034 | 8 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 50.0% | 3.88 | 2.806 | 8 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 62.5% | 3.75 | 3.053 | 8 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 100.0% | 6.08 | 6.761 | 2 |
| `S1_payload_heavy_asym` | NinoAI-B1 | 100.0% | 5.68 | 7.320 | 2 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 50.0% | 5.37 | 4.816 | 2 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 100.0% | 4.26 | 5.017 | 2 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 1.05 | 3.703 | 2 |
| `S2_slippery_ramp` | NinoAI-B1 | 100.0% | 1.62 | 0.892 | 2 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 1.86 | 0.741 | 2 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 1.66 | 1.175 | 2 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 50.0% | 8.88 | 7.408 | 2 |
| `S3_unseen_cables_ood` | NinoAI-B1 | 100.0% | 6.15 | 10.632 | 2 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 50.0% | 6.41 | 5.176 | 2 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 50.0% | 8.08 | 5.274 | 2 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 13.43 | 2.076 | 2 |
| `S4_combined_extreme` | NinoAI-B1 | 0.0% | 7.69 | 1.291 | 2 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 1.89 | 0.490 | 2 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 1.00 | 0.747 | 2 |
