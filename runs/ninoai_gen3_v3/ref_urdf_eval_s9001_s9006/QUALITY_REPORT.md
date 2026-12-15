# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-10T17:28:33.540161+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=1.36`, `az_rms=3.332`.

World Model Counterfactual Ranking Accuracy: `0.6458` (gate `>= 0.70`).

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.20 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.429 | < 3.332 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6458 | >= 0.70 |

Summary metrics: `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.26 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.688 | < 3.332 (B0) |
| `rand_pass_ge_83` | PASS | 100.0% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | FAIL | 66.7% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | FAIL | 0.6458 | >= 0.70 |

Summary metrics: `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 1.36 | 3.332 | 9 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.11 | 3.613 | 9 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.20 | 3.429 | 9 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.26 | 2.688 | 9 |
| `long_hall` | NinoAI-B0 | 100.0% | 2.30 | 7.002 | 3 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 1.93 | 7.463 | 3 |
| `long_hall` | NinoAI-B4 | 100.0% | 2.30 | 6.027 | 3 |
| `long_hall` | NinoAI-B8 | 100.0% | 2.18 | 4.848 | 3 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.47 | 1.831 | 3 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.29 | 1.808 | 3 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.28 | 2.611 | 3 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.65 | 1.717 | 3 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 1.30 | 1.163 | 3 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 1.09 | 1.567 | 3 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.03 | 1.650 | 3 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 0.96 | 1.499 | 3 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 100.0% | 2.45 | 4.176 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 100.0% | 2.21 | 5.233 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 100.0% | 2.51 | 4.269 | 6 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 100.0% | 1.99 | 3.314 | 6 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 2.32 | 2.495 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.46 | 1.596 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 2.23 | 1.882 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 1.72 | 3.454 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.42 | 3.461 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.05 | 4.345 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 2.28 | 2.758 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 1.29 | 4.435 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.83 | 2.775 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.37 | 3.676 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.65 | 3.738 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 2.00 | 1.718 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 1.87 | 3.806 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 1.75 | 4.276 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.08 | 5.616 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 2.17 | 3.739 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 2.53 | 6.196 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 2.99 | 10.076 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 2.97 | 3.669 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 2.45 | 2.360 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 2.76 | 6.322 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 100.0% | 2.65 | 7.429 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 2.85 | 7.948 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 2.32 | 4.179 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 75.0% | 6.61 | 4.553 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 5.38 | 5.147 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 75.0% | 6.27 | 3.654 | 12 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 66.7% | 5.61 | 4.637 | 12 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 100.0% | 5.28 | 5.676 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 2.84 | 7.138 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 4.51 | 4.690 | 3 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 100.0% | 3.91 | 6.977 | 3 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.59 | 3.767 | 3 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.63 | 2.288 | 3 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.39 | 2.271 | 3 |
| `S2_slippery_ramp` | NinoAI-B8 | 66.7% | 0.41 | 1.561 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 3.02 | 6.832 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 2.78 | 5.675 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 100.0% | 2.86 | 5.841 | 3 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 100.0% | 3.10 | 5.897 | 3 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 17.53 | 1.937 | 3 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 15.27 | 5.489 | 3 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 17.31 | 1.815 | 3 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 15.04 | 4.113 | 3 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.747 | 0.828 [0.779,0.875] | 2.23 | 4.96 | 5.66 | 1.12 | 3.11 | 4.328 | 39.89 | 41.03 | 19.71 | 13.86 | 0.28 | 0.254 | 18.9 | 0.151 |
| `B4` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.734 | 0.813 [0.763,0.862] | 2.05 | 4.18 | 4.79 | 1.76 | 3.04 | 3.953 | 34.82 | 35.30 | 16.91 | 12.57 | 0.36 | 0.252 | 17.1 | 0.170 |
| `B8` | 85.2% [67.5,94.1] | 48.1% [30.7,66.0] | 0.664 | 0.761 [0.688,0.798] | 1.98 | 4.39 | 5.07 | 3.33 | 2.94 | 3.752 | 33.42 | 34.93 | 15.79 | 12.57 | 0.27 | 0.241 | 16.5 | 0.168 |
| `B0_iso` | 88.9% [71.9,96.1] | 51.9% [34.0,69.3] | 0.720 | 0.798 [0.754,0.841] | 1.75 | 3.77 | 4.27 | 10.18 | 2.67 | 4.551 | 42.47 | 43.03 | 20.35 | 14.01 | 0.19 | 0.246 | 17.0 | 0.159 |

### Gen 3 Tier 1-3 Gates

- `B4`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`
- `B8`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B4` vs `B0` (n_pair=27, n_mut=24): barn_score: p_holm=0.0002, hv4d: p_holm=0.5663, ct_p95_cm: p_holm=0.0420, vdv_z_iso: p_holm=0.6610, az_rms: p_holm=0.6610, cot: p_holm=0.0089
- `B8` vs `B0` (n_pair=27, n_mut=23): barn_score: p_holm=0.0001, hv4d: p_holm=0.3102, ct_p95_cm: p_holm=0.0541, vdv_z_iso: p_holm=0.4224, az_rms: p_holm=0.4224, cot: p_holm=0.0000
- `B0_iso` vs `B0` (n_pair=27, n_mut=24): barn_score: p_holm=0.0001, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.0261, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=27, n_mut=24): barn_score: p_holm=0.0001, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.0261, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B4` vs `B0_iso` (n_pair=27, n_mut=24): barn_score: p_holm=0.0020, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=1.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B8` vs `B0_iso` (n_pair=27, n_mut=23): barn_score: p_holm=0.0001, hv4d: p_holm=0.6074, ct_p95_cm: p_holm=0.6074, vdv_z_iso: p_holm=0.3208, az_rms: p_holm=0.3786, cot: p_holm=0.0000
