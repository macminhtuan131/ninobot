# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-13T16:23:16.554605+00:00
Overall Verdict: **FAIL**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=1.31`, `az_rms=3.327`.

World Model Counterfactual Ranking Accuracy (MC): `0.8125` (gate `>= 0.70`); Deterministic: `0.7083`.

### Arm `B4` (NinoAI-B4) — **FAIL**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 0.93 cm | <= 3.50 cm |
| `id_az_beats_b0` | FAIL | 3.390 | < 3.327 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.8125 | >= 0.70 |

Summary metrics: `tune_pass_pct=75.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **PASS**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 0.93 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 2.703 | < 3.327 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.8125 | >= 0.70 |

Summary metrics: `tune_pass_pct=75.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 1.31 | 3.327 | 30 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 0.99 | 3.299 | 30 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 0.93 | 3.390 | 30 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 0.93 | 2.703 | 30 |
| `long_hall` | NinoAI-B0 | 100.0% | 2.13 | 6.108 | 10 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 1.90 | 7.170 | 10 |
| `long_hall` | NinoAI-B4 | 100.0% | 2.03 | 7.271 | 10 |
| `long_hall` | NinoAI-B8 | 100.0% | 1.82 | 5.566 | 10 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.48 | 2.403 | 10 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.20 | 1.597 | 10 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.15 | 1.732 | 10 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.41 | 1.343 | 10 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 1.32 | 1.470 | 10 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 0.85 | 1.130 | 10 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 0.61 | 1.166 | 10 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 0.54 | 1.201 | 10 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 75.0% | 1.52 | 2.653 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 75.0% | 1.53 | 3.133 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 75.0% | 1.29 | 3.992 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 75.0% | 1.74 | 2.828 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.63 | 4.145 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 1.89 | 5.688 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 1.53 | 9.946 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 2.48 | 4.463 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 0.0% | 0.00 | 0.814 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 0.0% | 0.01 | 0.232 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 0.0% | 0.01 | 0.417 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 0.0% | 0.00 | 0.657 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.61 | 0.866 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.66 | 1.125 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.30 | 1.003 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.36 | 1.026 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 1.85 | 4.785 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 3.55 | 5.487 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 3.32 | 4.602 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 4.10 | 5.166 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 91.7% | 2.01 | 3.970 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 91.7% | 1.66 | 4.325 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 91.7% | 1.63 | 3.786 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 91.7% | 1.51 | 3.912 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 1.97 | 3.843 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.51 | 6.500 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 1.53 | 4.127 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 1.49 | 3.636 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.35 | 6.477 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 1.67 | 5.089 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 1.62 | 9.440 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 1.59 | 5.490 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.42 | 3.215 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 2.19 | 4.978 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.26 | 5.578 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 1.57 | 5.290 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.12 | 2.897 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 1.60 | 5.346 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 1.85 | 3.182 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 1.40 | 5.106 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 3.07 | 5.542 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 2.99 | 3.381 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 2.66 | 3.055 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 2.17 | 2.679 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 3.14 | 9.132 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 100.0% | 2.69 | 9.052 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 2.58 | 5.069 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 2.26 | 6.721 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.32 | 3.934 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 2.89 | 6.603 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 3.03 | 6.535 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 3.14 | 8.165 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 3.11 | 7.752 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 2.88 | 8.212 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 2.73 | 4.959 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 3.15 | 6.147 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.23 | 1.619 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.11 | 0.727 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 0.02 | 0.541 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 0.07 | 1.219 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.02 | 0.148 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.00 | 0.139 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 0.02 | 0.282 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 0.01 | 0.209 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 1.17 | 1.402 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.63 | 0.841 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 0.43 | 1.260 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 0.43 | 0.843 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 1.23 | 1.674 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.75 | 1.031 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 0.87 | 1.398 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 0.82 | 1.437 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 72.5% | 6.27 | 5.362 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 4.08 | 4.815 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 75.0% | 5.67 | 4.558 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 75.0% | 5.13 | 4.688 | 40 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 90.0% | 3.99 | 6.277 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 2.74 | 7.052 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 100.0% | 2.46 | 5.889 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 100.0% | 2.89 | 5.471 | 10 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.63 | 2.630 | 10 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.25 | 2.005 | 10 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.50 | 1.899 | 10 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.35 | 1.948 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 2.88 | 7.096 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 2.45 | 6.113 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 100.0% | 2.29 | 6.934 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 100.0% | 2.55 | 7.027 | 10 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 17.57 | 5.446 | 10 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 10.89 | 4.088 | 10 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 17.45 | 3.510 | 10 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 14.72 | 4.307 | 10 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 84.9% [75.8,90.9] | 57.0% [46.4,66.9] | 0.718 | 0.823 [0.790,0.855] | 1.86 | 4.04 | 4.58 | 6.52 | 2.80 | 4.241 | 37.77 | 38.99 | 18.40 | 13.20 | 0.24 | 0.254 | 18.3 | 0.162 |
| `B4` | 86.0% [77.2,91.8] | 55.8% [45.3,65.8] | 0.677 | 0.770 [0.746,0.794] | 1.42 | 2.98 | 3.39 | 10.40 | 2.34 | 4.184 | 37.50 | 38.28 | 18.07 | 12.97 | 0.16 | 0.241 | 15.8 | 0.176 |
| `B8` | 86.0% [77.2,91.8] | 50.0% [39.7,60.3] | 0.687 | 0.771 [0.741,0.804] | 1.50 | 3.27 | 3.73 | 7.24 | 2.40 | 3.824 | 33.46 | 34.50 | 16.25 | 12.50 | 0.18 | 0.244 | 15.3 | 0.188 |
| `B0_iso` | 86.0% [77.2,91.8] | 57.0% [46.4,66.9] | 0.679 | 0.772 [0.747,0.797] | 1.49 | 3.14 | 3.60 | 9.37 | 2.35 | 4.253 | 39.62 | 40.33 | 19.37 | 13.48 | 0.17 | 0.240 | 15.8 | 0.174 |

### Gen 3 Tier 1-3 Gates

- `B4`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`
- `B8`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B4` vs `B0` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.2385, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=0.9193, az_rms: p_holm=0.9193, cot: p_holm=0.0000
- `B8` vs `B0` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.0023, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=0.0987, az_rms: p_holm=0.0987, cot: p_holm=0.0000
- `B0_iso` vs `B0` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.3199, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.3199, ct_p95_cm: p_holm=0.0000, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.0000
- `B4` vs `B0_iso` (n_pair=86, n_mut=74): barn_score: p_holm=0.2068, hv4d: p_holm=1.0000, ct_p95_cm: p_holm=0.5922, vdv_z_iso: p_holm=1.0000, az_rms: p_holm=1.0000, cot: p_holm=0.2068
- `B8` vs `B0_iso` (n_pair=86, n_mut=74): barn_score: p_holm=0.0976, hv4d: p_holm=0.2276, ct_p95_cm: p_holm=0.5303, vdv_z_iso: p_holm=0.1768, az_rms: p_holm=0.4826, cot: p_holm=0.0000
