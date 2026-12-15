# NinoAI Randomized Curriculum Quality-Gate Report

Generated: 2026-12-14T16:31:39.943905+00:00
Overall Verdict: **PASS**

## 1. Held-Out Unseen Randomized Suite

`rand_mixed_easy_s9001`, `rand_mixed_medium_s9002`, `rand_mixed_medium_s9003`, `rand_mixed_hard_s9004`, `rand_mixed_hard_s9005`, `rand_cables_hard_s9006`, `rand_cables_medium_s9007`, `rand_cables_hard_s9008`, `rand_ramp_medium_s9009`, `rand_ramp_hard_s9010`, `rand_pothole_medium_s9011`, `rand_pothole_hard_s9012`

Tune Randomized Suite: `rand_cables_medium_s8001`, `rand_ramp_medium_s8002`, `rand_pothole_medium_s8003`, `rand_mixed_medium_s8004`

## 2. Quality Gates by Arm

Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass=100.0%`, `truth_ct_rmse_cm=1.37`, `az_rms=3.600`.

World Model Counterfactual Ranking Accuracy (MC): `0.7292` (gate `>= 0.70`); Deterministic: `0.7292`.

### Arm `B4` (NinoAI-B4) — **PASS**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.32 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.046 | < 3.600 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 80.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

Summary metrics: `tune_pass_pct=75.0%`, `worst_group_pass_pct=0.0%`.

### Arm `B8` (NinoAI-B8) — **PASS**

| Gate | Status | Observed | Threshold |
| --- | --- | --- | --- |
| `id_pass_100` | PASS | 100.0% | >= 100.0% |
| `id_ct_under_3_5cm` | PASS | 1.08 cm | <= 3.50 cm |
| `id_az_beats_b0` | PASS | 3.398 | < 3.600 (B0) |
| `rand_pass_ge_83` | PASS | 91.7% | >= 83.3% |
| `ood_s1_ge_66` | PASS | 100.0% | >= 66.7% |
| `ood_s2_100` | PASS | 100.0% | >= 100.0% |
| `ood_s3_ge_66` | PASS | 100.0% | >= 66.7% |
| `wm_cf_rank_ge_70` | PASS | 0.7292 | >= 0.70 |

Summary metrics: `tune_pass_pct=75.0%`, `worst_group_pass_pct=0.0%`.

## 3. Scope Breakdown

| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |
| --- | --- | --- | --- | --- | --- |
| `ALL_3_MAPS` | NinoAI-B0 | 100.0% | 1.37 | 3.600 | 30 |
| `ALL_3_MAPS` | NinoAI-B0-iso | 100.0% | 1.18 | 3.679 | 30 |
| `ALL_3_MAPS` | NinoAI-B4 | 100.0% | 1.32 | 3.046 | 30 |
| `ALL_3_MAPS` | NinoAI-B8 | 100.0% | 1.08 | 3.398 | 30 |
| `long_hall` | NinoAI-B0 | 100.0% | 2.30 | 7.129 | 10 |
| `long_hall` | NinoAI-B0-iso | 100.0% | 2.13 | 7.554 | 10 |
| `long_hall` | NinoAI-B4 | 100.0% | 2.26 | 6.516 | 10 |
| `long_hall` | NinoAI-B8 | 100.0% | 1.90 | 6.479 | 10 |
| `ramp_7cm` | NinoAI-B0 | 100.0% | 0.51 | 2.282 | 10 |
| `ramp_7cm` | NinoAI-B0-iso | 100.0% | 0.38 | 2.163 | 10 |
| `ramp_7cm` | NinoAI-B4 | 100.0% | 0.41 | 1.306 | 10 |
| `ramp_7cm` | NinoAI-B8 | 100.0% | 0.19 | 2.352 | 10 |
| `pothole_2cm` | NinoAI-B0 | 100.0% | 1.31 | 1.390 | 10 |
| `pothole_2cm` | NinoAI-B0-iso | 100.0% | 1.02 | 1.322 | 10 |
| `pothole_2cm` | NinoAI-B4 | 100.0% | 1.29 | 1.317 | 10 |
| `pothole_2cm` | NinoAI-B8 | 100.0% | 1.14 | 1.362 | 10 |
| `TUNE_RANDOMIZED` | NinoAI-B0 | 75.0% | 1.40 | 3.845 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B0-iso | 75.0% | 1.34 | 3.509 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B4 | 75.0% | 1.44 | 1.934 | 4 |
| `TUNE_RANDOMIZED` | NinoAI-B8 | 75.0% | 1.30 | 3.400 | 4 |
| `rand_cables_medium_s8001` | NinoAI-B0 | 100.0% | 3.01 | 6.083 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B0-iso | 100.0% | 2.35 | 6.979 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B4 | 100.0% | 2.68 | 3.118 | 1 |
| `rand_cables_medium_s8001` | NinoAI-B8 | 100.0% | 2.95 | 7.551 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0 | 0.0% | 0.01 | 0.934 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B0-iso | 0.0% | 0.00 | 0.533 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B4 | 0.0% | 0.00 | 0.891 | 1 |
| `rand_ramp_medium_s8002` | NinoAI-B8 | 0.0% | 0.01 | 0.992 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0 | 100.0% | 0.70 | 1.963 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B0-iso | 100.0% | 0.53 | 1.727 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B4 | 100.0% | 0.52 | 1.023 | 1 |
| `rand_pothole_medium_s8003` | NinoAI-B8 | 100.0% | 0.77 | 1.379 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0 | 100.0% | 1.87 | 6.400 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B0-iso | 100.0% | 2.48 | 4.796 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B4 | 100.0% | 2.55 | 2.704 | 1 |
| `rand_mixed_medium_s8004` | NinoAI-B8 | 100.0% | 1.48 | 3.679 | 1 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0 | 91.7% | 1.98 | 4.015 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B0-iso | 91.7% | 1.69 | 3.574 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B4 | 91.7% | 1.95 | 3.062 | 12 |
| `HELD_OUT_RANDOMIZED` | NinoAI-B8 | 91.7% | 1.57 | 3.590 | 12 |
| `rand_mixed_easy_s9001` | NinoAI-B0 | 100.0% | 1.77 | 3.291 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B0-iso | 100.0% | 1.78 | 4.525 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B4 | 100.0% | 1.48 | 2.560 | 1 |
| `rand_mixed_easy_s9001` | NinoAI-B8 | 100.0% | 1.88 | 4.688 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0 | 100.0% | 2.37 | 6.947 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B0-iso | 100.0% | 2.04 | 5.543 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B4 | 100.0% | 1.91 | 2.147 | 1 |
| `rand_mixed_medium_s9002` | NinoAI-B8 | 100.0% | 1.88 | 3.306 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0 | 100.0% | 2.74 | 2.346 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B0-iso | 100.0% | 1.63 | 3.950 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B4 | 100.0% | 2.59 | 4.693 | 1 |
| `rand_mixed_medium_s9003` | NinoAI-B8 | 100.0% | 1.78 | 2.078 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0 | 100.0% | 2.18 | 2.971 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B0-iso | 100.0% | 1.67 | 4.340 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B4 | 100.0% | 2.07 | 2.092 | 1 |
| `rand_mixed_hard_s9004` | NinoAI-B8 | 100.0% | 1.91 | 3.820 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0 | 100.0% | 3.23 | 5.240 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B0-iso | 100.0% | 2.90 | 4.307 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B4 | 100.0% | 3.44 | 5.730 | 1 |
| `rand_mixed_hard_s9005` | NinoAI-B8 | 100.0% | 2.16 | 9.541 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0 | 100.0% | 2.76 | 8.213 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B0-iso | 100.0% | 2.74 | 3.978 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B4 | 100.0% | 3.05 | 7.356 | 1 |
| `rand_cables_hard_s9006` | NinoAI-B8 | 100.0% | 2.80 | 2.790 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0 | 100.0% | 3.14 | 7.087 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B0-iso | 100.0% | 3.07 | 5.180 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B4 | 100.0% | 3.05 | 3.730 | 1 |
| `rand_cables_medium_s9007` | NinoAI-B8 | 100.0% | 2.19 | 5.196 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0 | 100.0% | 3.47 | 7.511 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B0-iso | 100.0% | 2.85 | 5.258 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B4 | 100.0% | 3.00 | 4.587 | 1 |
| `rand_cables_hard_s9008` | NinoAI-B8 | 100.0% | 2.37 | 7.843 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0 | 100.0% | 0.03 | 0.731 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B0-iso | 100.0% | 0.04 | 2.269 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B4 | 100.0% | 0.02 | 0.828 | 1 |
| `rand_ramp_medium_s9009` | NinoAI-B8 | 100.0% | 0.10 | 0.891 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0 | 0.0% | 0.00 | 0.114 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B0-iso | 0.0% | 0.00 | 0.071 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B4 | 0.0% | 0.01 | 0.061 | 1 |
| `rand_ramp_hard_s9010` | NinoAI-B8 | 0.0% | 0.01 | 0.425 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0 | 100.0% | 0.95 | 1.739 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B0-iso | 100.0% | 0.83 | 1.172 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B4 | 100.0% | 1.44 | 1.210 | 1 |
| `rand_pothole_medium_s9011` | NinoAI-B8 | 100.0% | 0.87 | 1.025 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0 | 100.0% | 1.14 | 1.990 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B0-iso | 100.0% | 0.73 | 2.299 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B4 | 100.0% | 1.38 | 1.745 | 1 |
| `rand_pothole_hard_s9012` | NinoAI-B8 | 100.0% | 0.93 | 1.481 | 1 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0 | 72.5% | 6.49 | 5.438 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B0-iso | 75.0% | 5.89 | 5.073 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B4 | 70.0% | 5.08 | 5.118 | 40 |
| `ALL_OOD_SCENARIOS` | NinoAI-B8 | 75.0% | 4.99 | 4.739 | 40 |
| `S1_payload_heavy_asym` | NinoAI-B0 | 90.0% | 5.41 | 6.663 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B0-iso | 100.0% | 3.13 | 6.904 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B4 | 80.0% | 4.61 | 6.081 | 10 |
| `S1_payload_heavy_asym` | NinoAI-B8 | 100.0% | 2.71 | 5.610 | 10 |
| `S2_slippery_ramp` | NinoAI-B0 | 100.0% | 0.31 | 2.274 | 10 |
| `S2_slippery_ramp` | NinoAI-B0-iso | 100.0% | 0.40 | 1.555 | 10 |
| `S2_slippery_ramp` | NinoAI-B4 | 100.0% | 0.60 | 1.966 | 10 |
| `S2_slippery_ramp` | NinoAI-B8 | 100.0% | 0.42 | 1.794 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0 | 100.0% | 2.83 | 8.009 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B0-iso | 100.0% | 2.50 | 7.245 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B4 | 100.0% | 2.92 | 7.794 | 10 |
| `S3_unseen_cables_ood` | NinoAI-B8 | 100.0% | 2.64 | 7.165 | 10 |
| `S4_combined_extreme` | NinoAI-B0 | 0.0% | 17.40 | 4.807 | 10 |
| `S4_combined_extreme` | NinoAI-B0-iso | 0.0% | 17.53 | 4.586 | 10 |
| `S4_combined_extreme` | NinoAI-B4 | 0.0% | 12.19 | 4.633 | 10 |
| `S4_combined_extreme` | NinoAI-B8 | 0.0% | 14.19 | 4.387 | 10 |

## 4. Gen 3 Metrics & Tier 1-3 Summary

| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `B0` | 84.9% [75.8,90.9] | 57.0% [46.4,66.9] | 0.717 | 0.824 [0.790,0.856] | 2.04 | 4.41 | 4.96 | 0.80 | 2.92 | 4.573 | 39.68 | 40.38 | 19.43 | 12.47 | 0.28 | 0.254 | 18.5 | 0.160 |
| `B4` | 83.7% [74.5,90.0] | 59.3% [48.7,69.1] | 0.672 | 0.785 [0.763,0.804] | 1.88 | 4.13 | 4.69 | 0.01 | 2.69 | 3.902 | 34.48 | 35.09 | 16.25 | 12.51 | 0.21 | 0.243 | 17.6 | 0.172 |
| `B8` | 86.0% [77.2,91.8] | 58.1% [47.6,68.0] | 0.695 | 0.786 [0.755,0.816] | 1.54 | 3.24 | 3.66 | 10.95 | 2.64 | 4.093 | 37.04 | 38.16 | 17.94 | 12.88 | 0.19 | 0.247 | 16.4 | 0.176 |
| `B0_iso` | 86.0% [77.2,91.8] | 60.5% [49.9,70.1] | 0.697 | 0.792 [0.764,0.820] | 1.64 | 3.48 | 3.96 | 7.01 | 2.51 | 4.375 | 38.93 | 39.79 | 18.19 | 12.67 | 0.18 | 0.246 | 16.8 | 0.168 |

### Gen 3 Tier 1-3 Gates

- `B4`: `tier1=FAIL`, `tier2=PASS`, `tier3=FAIL`
- `B8`: `tier1=FAIL`, `tier2=PASS`, `tier3=PASS`

### Paired Wilcoxon + Holm-Bonferroni vs Baselines

- `B4` vs `B0` (n_pair=86, n_mut=72): barn_score: p_holm=0.0000, hv4d: p_holm=0.2189, ct_p95_cm: p_holm=0.7363, vdv_z_iso: p_holm=0.2071, az_rms: p_holm=0.1453, cot: p_holm=0.0000
- `B8` vs `B0` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.1462, ct_p95_cm: p_holm=0.0001, vdv_z_iso: p_holm=0.3346, az_rms: p_holm=0.2598, cot: p_holm=0.0000
- `B0_iso` vs `B0` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.7046, ct_p95_cm: p_holm=0.0007, vdv_z_iso: p_holm=0.8238, az_rms: p_holm=0.7046, cot: p_holm=0.0000
- `B0` vs `B0_iso` (n_pair=86, n_mut=73): barn_score: p_holm=0.0000, hv4d: p_holm=0.7046, ct_p95_cm: p_holm=0.0007, vdv_z_iso: p_holm=0.8238, az_rms: p_holm=0.7046, cot: p_holm=0.0000
- `B4` vs `B0_iso` (n_pair=86, n_mut=72): barn_score: p_holm=0.0857, hv4d: p_holm=0.7404, ct_p95_cm: p_holm=0.0004, vdv_z_iso: p_holm=0.4490, az_rms: p_holm=0.4490, cot: p_holm=0.6689
- `B8` vs `B0_iso` (n_pair=86, n_mut=74): barn_score: p_holm=0.3717, hv4d: p_holm=0.5688, ct_p95_cm: p_holm=0.5397, vdv_z_iso: p_holm=0.5747, az_rms: p_holm=0.5747, cot: p_holm=0.3750
