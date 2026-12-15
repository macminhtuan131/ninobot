# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-10T08:33:53.342346+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=1.37`, `az_rms=3.402`.

World Model Counterfactual Ranking Accuracy: `0.6250` (gate `>= 0.70`).

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.21 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.344 | < 3.402 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6250 | >= 0.70 |

Summary metrics: `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.33 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.392 | < 3.402 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6250 | >= 0.70 |

Summary metrics: `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 1.37 | 3.402 | 9 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.21 | 2.495 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.21 | 3.344 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.33 | 3.392 | 9 |
| `long_hall` | NinoAI-B0 | 100.0% | 2.32 | 7.020 | 3 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 2.18 | 5.262 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 2.31 | 6.373 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 2.04 | 6.936 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.56 | 1.574 | 3 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.28 | 1.139 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.12 | 1.813 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.62 | 1.642 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 1.22 | 1.612 | 3 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 1.15 | 1.084 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.20 | 1.847 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 1.33 | 1.598 | 3 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 100.0% | 2.45 | 5.566 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 2.45 | 5.609 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 100.0% | 2.55 | 4.788 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 100.0% | 2.52 | 4.593 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 2.62 | 1.622 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.79 | 6.559 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.00 | 3.662 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 2.05 | 2.445 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.84 | 8.946 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.02 | 4.809 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.49 | 3.807 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 2.14 | 6.643 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.37 | 1.621 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.57 | 3.543 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 3.24 | 3.080 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 2.29 | 3.090 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 1.85 | 9.509 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 1.75 | 5.845 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.03 | 4.332 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 2.42 | 5.560 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 2.12 | 6.027 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 3.48 | 4.848 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 2.76 | 7.263 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 3.08 | 4.017 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 2.92 | 5.672 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 100.0% | 3.06 | 8.052 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 2.76 | 6.584 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 3.15 | 5.805 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 75.0% | 7.24 | 6.093 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 5.73 | 5.278 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 75.0% | 6.86 | 4.574 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 75.0% | 5.32 | 5.747 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 100.0% | 4.83 | 8.551 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 4.61 | 8.910 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 4.97 | 7.789 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 100.0% | 4.76 | 9.032 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.31 | 2.654 | 3 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.45 | 1.393 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.65 | 1.231 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.40 | 3.013 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 3.06 | 7.434 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 2.32 | 7.248 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 100.0% | 2.57 | 7.731 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 100.0% | 2.82 | 6.959 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 20.75 | 5.734 | 3 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 15.54 | 3.561 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 19.23 | 1.544 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 13.31 | 3.983 | 3 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.747 | 0.825 [0.777,0.874] | 2.15 | 4.65 | 5.36 | 5.16 | 3.06 | 4.997 | 43.92 | 45.03 | 21.15 | 12.47 | 0.32 | 0.254 | 18.8 | 0.150 |
| `B4` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.737 | 0.816 [0.767,0.865] | 2.11 | 4.60 | 5.19 | 2.08 | 2.97 | 4.545 | 40.26 | 41.08 | 19.74 | 12.70 | 0.29 | 0.252 | 18.8 | 0.161 |
| `B8` | 88.9% [71.9,96.1] | 48.1% [30.7,66.0] | 0.739 | 0.813 [0.764,0.866] | 2.13 | 4.46 | 5.07 | 6.10 | 3.01 | 4.796 | 44.67 | 45.89 | 22.10 | 13.82 | 0.28 | 0.252 | 18.3 | 0.146 |
| `B0_iso` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.738 | 0.816 [0.766,0.865] | 1.99 | 4.37 | 4.97 | 1.87 | 2.90 | 4.532 | 39.05 | 41.46 | 19.22 | 12.31 | 0.24 | 0.252 | 18.4 | 0.170 |

### Gen 3 Tier 1-3 Gates

- `B4`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`
- `B8`: `tier1=FAIL`, `tier2=FAIL`, `tier3=FAIL`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B4` vs `B0` (n_pair=27, n_mut=24): barn_score: p_holm=0.0030, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0001
- `B8` vs `B0` (n_pair=27, n_mut=24): barn_score: p_holm=0.0068, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0820
- `B0_iso` vs `B0` (n_pair=27, n_mut=24): barn_score: p_holm=0.0011, hv4d: p_holm=0.5445, ct_p95_cm: p_holm=0.5445, vdv_z_iso: p_holm=0.5445, az_rms: p_holm=0.5445, cot: p_holm=0.0003
- `B0` vs `B0_iso` (n_pair=27, n_mut=24): barn_score: p_holm=0.0011, hv4d: p_holm=0.5445, ct_p95_cm: p_holm=0.5445, vdv_z_iso: p_holm=0.5445, az_rms: p_holm=0.5445, cot: p_holm=0.0003
- `B4` vs `B0_iso` (n_pair=27, n_mut=24): barn_score: p_holm=1.0000, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=1.0000
- `B8` vs `B0_iso` (n_pair=27, n_mut=24): barn_score: p_holm=0.7930, hv4d: p_holm=0.0825, ct_p95_cm: p_holm=0.7930, vdv_z_iso: p_holm=0.1056, az_rms: p_holm=0.7930, cot: p_holm=0.4834
