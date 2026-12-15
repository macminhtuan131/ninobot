"""Deterministic quality-gate evaluator for ID, held-out randomized, and OOD worlds."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import signal
from typing import Any, Mapping, Sequence

import numpy as np

from .config_loader import NinoAIExperimentConfig, load_experiment_config
from .convergence import _atomic_write_text
from .fair_benchmark import (
    ARM_DISPLAY_GROUP,
    EPISODE_CSV_COLUMNS,
    SUMMARY_METRICS,
    _atomic_write_csv,
    _build_arm_runtime,
    _summary_rows_to_nested,
)
from .gazebo_env import NinoAIGazeboEnv
from .gazebo_trainer import DEFAULT_CONFIG_PATH, _json_clean
from .history import CausalHistoryBuffer, GRUTemporalEncoder
from .contracts import FEATURE_DIM
from .metrics_gen3 import (
    CORRIDOR_LIMIT_CM,
    FeasibilitySpec,
    compute_barn_score,
    evaluate_feasibility,
    paired_wilcoxon_holm,
    prob_improvement_ci,
    stratified_bootstrap_iqm_ci,
    wilson_ci,
)
from .ood_worlds import ID_WORLD_SPECS, OOD_SCENARIO_SPECS
from .randomized_worlds import parse_randomized_world_key
from .runtime import ControllerMode, NinoAIRuntime

TUNE_RANDOMIZED_WORLDS: tuple[str, ...] = (
    "rand_cables_medium_s8001",
    "rand_ramp_medium_s8002",
    "rand_pothole_medium_s8003",
    "rand_mixed_medium_s8004",
)

HELD_OUT_RANDOMIZED_WORLDS: tuple[str, ...] = (
    "rand_mixed_easy_s9001",
    "rand_mixed_medium_s9002",
    "rand_mixed_medium_s9003",
    "rand_mixed_hard_s9004",
    "rand_mixed_hard_s9005",
    "rand_cables_hard_s9006",
)

HELD_OUT_RANDOMIZED_WORLDS_12: tuple[str, ...] = HELD_OUT_RANDOMIZED_WORLDS + (
    "rand_cables_medium_s9007",
    "rand_cables_hard_s9008",
    "rand_ramp_medium_s9009",
    "rand_ramp_hard_s9010",
    "rand_pothole_medium_s9011",
    "rand_pothole_hard_s9012",
)

_EVAL_ARM_DISPLAY_GROUP: dict[str, str] = {
    **ARM_DISPLAY_GROUP,
    "B0_iso": "NinoAI-B0-iso",
}
_VALID_HELDOUT_SUITES: tuple[str, ...] = ("6", "12")

QUALITY_GATE_NAMES: tuple[str, ...] = (
    "id_pass_100",
    "id_ct_under_3_5cm",
    "id_az_beats_b0",
    "rand_pass_ge_83",
    "ood_s1_ge_66",
    "ood_s2_100",
    "ood_s3_ge_66",
    "wm_cf_rank_ge_70",
)

_SPLIT_AGG_SCOPE: dict[str, str] = {
    "id": "ALL_3_MAPS",
    "tune": "TUNE_RANDOMIZED",
    "randomized": "HELD_OUT_RANDOMIZED",
    "ood": "ALL_OOD_SCENARIOS",
}

_AGG_SCOPES: frozenset[str] = frozenset(_SPLIT_AGG_SCOPE.values())
_VALID_EVAL_SPLITS: tuple[str, ...] = ("all", "tune", "heldout")


def summarize_quality_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        scope = str(row["scope"])
        group = str(row["group"])
        split = str(row["split"])
        buckets.setdefault((scope, group), []).append(row)
        agg_scope = _SPLIT_AGG_SCOPE.get(split)
        if agg_scope is not None:
            buckets.setdefault((agg_scope, group), []).append(row)

    out: list[dict[str, Any]] = []
    for (scope, group), items in sorted(buckets.items()):
        for metric in SUMMARY_METRICS:
            vals = np.asarray([float(it[metric]) for it in items], dtype=np.float64)
            std = float(np.std(vals, ddof=1)) if vals.size > 1 else 0.0
            out.append(
                {
                    "scope": scope,
                    "group": group,
                    "metric": metric,
                    "mean": float(np.mean(vals)),
                    "std": std,
                    "median": float(np.median(vals)),
                    "max": float(np.max(vals)),
                    "n": int(vals.size),
                }
            )
    return out


def _get_mean(
    nested: Mapping[str, Mapping[str, Mapping[str, Mapping[str, float]]]],
    scope: str,
    group: str,
    metric: str,
) -> float | None:
    entry = nested.get(scope, {}).get(group, {}).get(metric)
    if entry is None:
        return None
    val = float(entry["mean"])
    return val if math.isfinite(val) else None


def _build_quality_report_markdown(scorecard: Mapping[str, Any]) -> str:
    lines: list[str] = [
        "# NinoAI Randomized Curriculum Quality-Gate Report",
        "",
        f"Generated: {scorecard['generated_at']}",
        f"Overall Verdict: **{'PASS' if scorecard['overall_passed'] else 'FAIL'}**",
        "",
        "## 1. Held-Out Unseen Randomized Suite",
        "",
        ", ".join(f"`{w}`" for w in scorecard["held_out_randomized_worlds"]),
        "",
    ]

    if "TUNE_RANDOMIZED" in scorecard.get("summary", {}):
        tune_worlds = scorecard.get("tune_randomized_worlds", TUNE_RANDOMIZED_WORLDS)
        lines.extend(
            [
                "Tune Randomized Suite: " + ", ".join(f"`{w}`" for w in tune_worlds),
                "",
            ]
        )

    lines.extend(
        [
            "## 2. Quality Gates by Arm",
            "",
        ]
    )

    b0_ref = scorecard.get("b0_reference")
    if isinstance(b0_ref, Mapping) and b0_ref.get("id_az_rms") is not None:
        lines.append(
            f"Baseline `NinoAI-B0` (`ALL_3_MAPS`): `pass={b0_ref['id_pass_pct']:.1f}%`, "
            f"`truth_ct_rmse_cm={b0_ref['id_ct_rmse_cm']:.2f}`, `az_rms={b0_ref['id_az_rms']:.3f}`."
        )
        lines.append("")

    wm_cf_mc = scorecard.get("wm_counterfactual_mc_ranking_accuracy")
    wm_cf_det = scorecard.get("wm_counterfactual_ranking_accuracy")
    wm_cf = wm_cf_mc if wm_cf_mc is not None else wm_cf_det
    if wm_cf_mc is not None and wm_cf_det is not None:
        lines.append(
            f"World Model Counterfactual Ranking Accuracy (MC): `{wm_cf_mc:.4f}` (gate `>= 0.70`); "
            f"Deterministic: `{wm_cf_det:.4f}`."
        )
        lines.append("")
    elif wm_cf_mc is not None:
        lines.append(f"World Model Counterfactual Ranking Accuracy (MC): `{wm_cf_mc:.4f}` (gate `>= 0.70`).")
        lines.append("")
    elif wm_cf_det is not None:
        lines.append(f"World Model Counterfactual Ranking Accuracy: `{wm_cf_det:.4f}` (gate `>= 0.70`).")
        lines.append("")

    for arm, arm_data in scorecard["arms"].items():
        verdict = "PASS" if arm_data["all_passed"] else "FAIL"
        lines.extend(
            [
                f"### Arm `{arm}` ({arm_data['group']}) — **{verdict}**",
                "",
                "| Gate | Status | Observed | Threshold |",
                "| --- | --- | --- | --- |",
            ]
        )
        m = arm_data["metrics"]
        g = arm_data["gates"]
        b0_az = b0_ref.get("id_az_rms") if isinstance(b0_ref, Mapping) else None
        gate_rows: list[tuple[str, str, str]] = [
            ("id_pass_100", f"{m['id_pass_pct']:.1f}%" if m["id_pass_pct"] is not None else "N/A", ">= 100.0%"),
            (
                "id_ct_under_3_5cm",
                f"{m['id_ct_rmse_cm']:.2f} cm" if m["id_ct_rmse_cm"] is not None else "N/A",
                "<= 3.50 cm",
            ),
            (
                "id_az_beats_b0",
                f"{m['id_az_rms']:.3f}" if m["id_az_rms"] is not None else "N/A",
                f"< {b0_az:.3f} (B0)" if b0_az is not None else "< B0 az_rms",
            ),
            (
                "rand_pass_ge_83",
                f"{m['rand_pass_pct']:.1f}%" if m["rand_pass_pct"] is not None else "N/A",
                ">= 83.3%",
            ),
            (
                "ood_s1_ge_66",
                f"{m['ood_s1_pass_pct']:.1f}%" if m["ood_s1_pass_pct"] is not None else "N/A",
                ">= 66.7%",
            ),
            (
                "ood_s2_100",
                f"{m['ood_s2_pass_pct']:.1f}%" if m["ood_s2_pass_pct"] is not None else "N/A",
                ">= 100.0%",
            ),
            (
                "ood_s3_ge_66",
                f"{m['ood_s3_pass_pct']:.1f}%" if m["ood_s3_pass_pct"] is not None else "N/A",
                ">= 66.7%",
            ),
        ]
        if "wm_cf_rank_ge_70" in g:
            gate_rows.append(
                (
                    "wm_cf_rank_ge_70",
                    f"{wm_cf:.4f}" if wm_cf is not None else "N/A",
                    ">= 0.70",
                )
            )
        for g_name, obs_str, thr_str in gate_rows:
            status = "PASS" if g[g_name] else "FAIL"
            lines.append(f"| `{g_name}` | {status} | {obs_str} | {thr_str} |")
        summary_bits: list[str] = []
        if m.get("tune_pass_pct") is not None:
            summary_bits.append(f"`tune_pass_pct={m['tune_pass_pct']:.1f}%`")
        if m.get("worst_group_pass_pct") is not None:
            summary_bits.append(f"`worst_group_pass_pct={m['worst_group_pass_pct']:.1f}%`")
        if summary_bits:
            lines.append("")
            lines.append("Summary metrics: " + ", ".join(summary_bits) + ".")
        lines.append("")

    lines.extend(
        [
            "## 3. Scope Breakdown",
            "",
            "| Scope | Group | Pass (%) | CT RMSE (cm) | az_rms (m/s^2) | n |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    summary = scorecard["summary"]
    ordered_scopes = (
        "ALL_3_MAPS",
        *ID_WORLD_SPECS.keys(),
        "TUNE_RANDOMIZED",
        *TUNE_RANDOMIZED_WORLDS,
        "HELD_OUT_RANDOMIZED",
        *scorecard["held_out_randomized_worlds"],
        "ALL_OOD_SCENARIOS",
        *OOD_SCENARIO_SPECS.keys(),
    )
    for scope in ordered_scopes:
        scope_data = summary.get(scope)
        if not scope_data:
            continue
        for group in sorted(scope_data.keys()):
            b = scope_data[group]
            p_pct = b["mission_pass_pct"]["mean"]
            ct = b["truth_ct_rmse_cm"]["mean"]
            az = b["az_rms"]["mean"]
            n = int(b["mission_pass_pct"]["n"])
            lines.append(f"| `{scope}` | {group} | {p_pct:.1f}% | {ct:.2f} | {az:.3f} | {n} |")
    lines.append("")

    gen3_summary = scorecard.get("gen3_summary")
    if isinstance(gen3_summary, Mapping) and gen3_summary.get("arms"):
        lines.extend(
            [
                "## 4. Gen 3 Metrics & Tier 1-3 Summary",
                "",
                "| Arm | Pass [95% CI] | Feas [95% CI] | BARN Mean | BARN IQM [95% CI] | CT_RMSE | CT_p95 | CT_CVaR95 | m_min | Head_RMSE | az_rms | VDVz_iso | VDVtot | MTVV | CFz_iso | Trec | CoT | sat_pct | HV4D |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )

        def _fmt(v: Any, digits: int = 2, suffix: str = "") -> str:
            if v is None:
                return "N/A"
            try:
                f = float(v)
            except (TypeError, ValueError):
                return "N/A"
            if not math.isfinite(f):
                return "N/A"
            return f"{f:.{digits}f}{suffix}"

        for arm_name, a_sum in gen3_summary["arms"].items():
            pw = a_sum["pass_wilson"]
            fw = a_sum["feasible_wilson"]
            pass_s = f"{pw['pct']:.1f}% [{pw['ci_low']:.1f},{pw['ci_high']:.1f}]"
            feas_s = f"{fw['pct']:.1f}% [{fw['ci_low']:.1f},{fw['ci_high']:.1f}]"
            iqm_s = (
                f"{_fmt(a_sum['barn_iqm'], 3)} [{_fmt(a_sum['barn_iqm_ci_low'], 3)},{_fmt(a_sum['barn_iqm_ci_high'], 3)}]"
            )
            lines.append(
                f"| `{arm_name}` | {pass_s} | {feas_s} | {_fmt(a_sum['barn_mean'], 3)} | {iqm_s} | "
                f"{_fmt(a_sum['ct_rmse_cm'], 2)} | {_fmt(a_sum['ct_p95_cm'], 2)} | {_fmt(a_sum['ct_cvar95_cm'], 2)} | "
                f"{_fmt(a_sum['corridor_margin_min_cm'], 2)} | {_fmt(a_sum['heading_rmse_deg'], 2)} | "
                f"{_fmt(a_sum['az_rms'], 3)} | {_fmt(a_sum['vdv_z_iso'], 2)} | {_fmt(a_sum['vdv_total_iso'], 2)} | "
                f"{_fmt(a_sum['mtvv_z_iso'], 2)} | {_fmt(a_sum['cf_z_iso'], 2)} | {_fmt(a_sum['t_rec_mean_s'], 2)} | "
                f"{_fmt(a_sum['cot'], 3)} | {_fmt(a_sum['sat_pct'], 1)} | {_fmt(a_sum['hv4d'], 3)} |"
            )
        lines.append("")

        tier_gates = gen3_summary.get("tier_gates", {})
        if tier_gates:
            lines.extend(["### Gen 3 Tier 1-3 Gates", ""])
            for arm_name, tg in tier_gates.items():
                lines.append(
                    f"- `{arm_name}`: `tier1={'PASS' if tg['tier1_passed'] else 'FAIL'}`, "
                    f"`tier2={'PASS' if tg['tier2_passed'] else 'FAIL'}`, "
                    f"`tier3={'PASS' if tg['tier3_passed'] else 'FAIL'}`"
                )
            lines.append("")

        paired = gen3_summary.get("paired_comparisons", {})
        if paired:
            lines.extend(["### Paired Wilcoxon + Holm-Bonferroni vs Baselines", ""])
            for base_arm, targets in paired.items():
                for tgt_arm, cmp_data in targets.items():
                    wh = cmp_data.get("wilcoxon_holm", {})
                    p_bits = [
                        f"{m}: p_holm={_fmt(info.get('p_holm'), 4)}"
                        for m, info in wh.items()
                    ]
                    lines.append(
                        f"- `{tgt_arm}` vs `{base_arm}` (n_pair={int(cmp_data['n_paired'])}, "
                        f"n_mut={int(cmp_data['n_mutually_passing'])}): " + ", ".join(p_bits)
                    )
            lines.append("")

    return "\n".join(lines)


def _row_arm_name(row: Mapping[str, Any]) -> str:
    arm = row.get("arm")
    if isinstance(arm, str) and arm:
        return arm
    grp = str(row.get("group", ""))
    for k, v in _EVAL_ARM_DISPLAY_GROUP.items():
        if v == grp:
            return k
    return grp


def _finite_mean(rows: Sequence[Mapping[str, Any]], key: str) -> float:
    vals: list[float] = []
    for r in rows:
        raw = r.get(key)
        if raw is None:
            continue
        try:
            f = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            vals.append(f)
    return float(np.mean(vals)) if vals else float("nan")


def _finite_min(rows: Sequence[Mapping[str, Any]], key: str) -> float:
    vals: list[float] = []
    for r in rows:
        raw = r.get(key)
        if raw is None:
            continue
        try:
            f = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            vals.append(f)
    return float(np.min(vals)) if vals else float("nan")


def _row_barn(row: Mapping[str, Any]) -> float:
    raw = row.get("barn_score")
    if raw is not None:
        try:
            f = float(raw)
            if math.isfinite(f):
                return f
        except (TypeError, ValueError):
            pass
    return compute_barn_score(
        bool(row.get("mission_pass", False)),
        float(row.get("progress_m", 0.0)),
        float(row.get("duration_s", 0.0)),
    )


def _row_feasible(row: Mapping[str, Any], spec: FeasibilitySpec) -> bool:
    raw = row.get("feasible")
    if isinstance(raw, bool):
        return raw
    if raw is not None:
        return bool(raw)
    mission_pass = bool(row.get("mission_pass", False))
    ct_max = float(row.get("truth_ct_max_cm", float("nan")))
    v_avg = float(row.get("avg_speed_m_s", float("nan")))
    sat_raw = row.get("sat_pct", float("nan"))
    sat_pct = float(sat_raw) if sat_raw is not None else float("nan")
    hold_raw = row.get("safety_hold_pct", 0.0)
    hold_pct = float(hold_raw) if hold_raw is not None else 0.0
    prog_raw = row.get("progress_m")
    prog_m = float(prog_raw) if prog_raw is not None and math.isfinite(float(prog_raw)) else None
    feas, _, _ = evaluate_feasibility(
        mission_pass,
        ct_max,
        v_avg,
        sat_pct,
        hold_pct,
        spec=spec,
        progress_m=prog_m,
    )
    return feas


def _row_margin_cm(row: Mapping[str, Any], spec: FeasibilitySpec) -> float:
    raw = row.get("corridor_margin_cm")
    if raw is not None:
        try:
            f = float(raw)
            if math.isfinite(f):
                return f
        except (TypeError, ValueError):
            pass
    ct_max = row.get("truth_ct_max_cm")
    if ct_max is not None:
        try:
            f = float(ct_max)
            if math.isfinite(f):
                return float(spec.corridor_cm - f)
        except (TypeError, ValueError):
            pass
    return float("nan")


def _summarize_gen3_arm(
    rows: Sequence[Mapping[str, Any]],
    spec: FeasibilitySpec,
) -> dict[str, Any]:
    n = len(rows)
    k_pass = sum(1 for r in rows if bool(r.get("mission_pass", False)))
    k_feas = sum(1 for r in rows if _row_feasible(r, spec))
    p_pct, p_lo, p_hi = wilson_ci(k_pass, n)
    f_pct, f_lo, f_hi = wilson_ci(k_feas, n)

    barn_vals = [_row_barn(r) for r in rows]
    barn_mean = float(np.mean(barn_vals)) if barn_vals else float("nan")
    splits = {str(r.get("split", "all")) for r in rows}
    groups: dict[str, list[float]] = {}
    for r, bv in zip(rows, barn_vals):
        if len(splits) > 1:
            gkey = str(r.get("split", "all"))
        else:
            parsed = parse_randomized_world_key(str(r.get("scope", "")))
            gkey = parsed[0] if parsed is not None else str(r.get("scope", "all"))
        groups.setdefault(gkey, []).append(bv)
    barn_iqm, barn_iqm_lo, barn_iqm_hi = stratified_bootstrap_iqm_ci(groups)

    pass_rows = [r for r in rows if bool(r.get("mission_pass", False))]
    margins = [_row_margin_cm(r, spec) for r in pass_rows]
    finite_margins = [m for m in margins if math.isfinite(m)]
    corridor_margin_min_cm = float(np.min(finite_margins)) if finite_margins else float("nan")

    ct_p95 = _finite_mean(pass_rows, "truth_ct_p95_cm")
    if not math.isfinite(ct_p95):
        ct_p95 = _finite_mean(pass_rows, "ct_p95_cm")

    hv4d_vals: list[float] = []
    for r in rows:
        raw_hv = r.get("hv4d")
        if raw_hv is not None:
            try:
                f = float(raw_hv)
                if math.isfinite(f):
                    hv4d_vals.append(f)
            except (TypeError, ValueError):
                continue
    hv4d_mean = float(np.mean(hv4d_vals)) if hv4d_vals else float("nan")

    by_split: dict[str, Any] = {}
    for sp in sorted(splits):
        sp_rows = [r for r in rows if str(r.get("split", "all")) == sp]
        sp_n = len(sp_rows)
        sp_kp = sum(1 for r in sp_rows if bool(r.get("mission_pass", False)))
        sp_kf = sum(1 for r in sp_rows if _row_feasible(r, spec))
        sp_p, sp_plo, sp_phi = wilson_ci(sp_kp, sp_n)
        sp_f, sp_flo, sp_fhi = wilson_ci(sp_kf, sp_n)
        by_split[sp] = {
            "n": sp_n,
            "pass_pct": sp_p,
            "pass_ci": [sp_plo, sp_phi],
            "feasible_pct": sp_f,
            "feasible_ci": [sp_flo, sp_fhi],
        }

    return {
        "n": n,
        "n_pass": k_pass,
        "n_feasible": k_feas,
        "pass_wilson": {"pct": p_pct, "ci_low": p_lo, "ci_high": p_hi, "k": k_pass, "n": n},
        "feasible_wilson": {"pct": f_pct, "ci_low": f_lo, "ci_high": f_hi, "k": k_feas, "n": n},
        "barn_mean": barn_mean,
        "barn_iqm": barn_iqm,
        "barn_iqm_ci_low": barn_iqm_lo,
        "barn_iqm_ci_high": barn_iqm_hi,
        "ct_rmse_cm": _finite_mean(pass_rows, "truth_ct_rmse_cm"),
        "ct_p95_cm": ct_p95,
        "ct_cvar95_cm": _finite_mean(pass_rows, "ct_cvar95_cm"),
        "corridor_margin_min_cm": corridor_margin_min_cm,
        "heading_rmse_deg": _finite_mean(pass_rows, "heading_rmse_deg"),
        "az_rms": _finite_mean(pass_rows, "az_rms"),
        "vdv_z_iso": _finite_mean(pass_rows, "vdv_z_iso"),
        "vdv_total_iso": _finite_mean(pass_rows, "vdv_total_iso"),
        "mtvv_z_iso": _finite_mean(pass_rows, "mtvv_z_iso"),
        "cf_z_iso": _finite_mean(pass_rows, "cf_z_iso"),
        "t_rec_mean_s": _finite_mean(pass_rows, "t_rec_mean_s"),
        "cot": _finite_mean(pass_rows, "cot"),
        "sat_pct": _finite_mean(pass_rows, "sat_pct"),
        "hv4d": hv4d_mean,
        "avg_speed_m_s": _finite_mean(pass_rows, "avg_speed_m_s"),
        "speed_scale_mean": _finite_mean(pass_rows, "speed_scale_mean"),
        "by_split": by_split,
    }


def _compute_gen3_summary(
    episode_rows: Sequence[Mapping[str, Any]],
    *,
    evaluated_arms: Sequence[str],
    spec: FeasibilitySpec,
) -> dict[str, Any]:
    rows_by_arm: dict[str, list[Mapping[str, Any]]] = {}
    for r in episode_rows:
        rows_by_arm.setdefault(_row_arm_name(r), []).append(r)

    arms_summary: dict[str, Any] = {
        arm: _summarize_gen3_arm(arm_rows, spec) for arm, arm_rows in rows_by_arm.items()
    }

    paired_comparisons: dict[str, dict[str, Any]] = {}
    for base_arm in ("B0", "B0_iso"):
        if base_arm not in rows_by_arm:
            continue
        base_map = {
            (str(r.get("split", "")), str(r.get("scope", "")), int(r.get("seed", 0))): r
            for r in rows_by_arm[base_arm]
        }
        base_cmps: dict[str, Any] = {}
        for arm, arm_rows in rows_by_arm.items():
            if arm == base_arm:
                continue
            arm_map = {
                (str(r.get("split", "")), str(r.get("scope", "")), int(r.get("seed", 0))): r
                for r in arm_rows
            }
            keys = sorted(set(base_map) & set(arm_map))
            mut_keys = [
                k
                for k in keys
                if bool(arm_map[k].get("mission_pass", False))
                and bool(base_map[k].get("mission_pass", False))
            ]

            def _pair_arr(pair_keys: Sequence[tuple[str, str, int]], key: str) -> tuple[list[float], list[float]]:
                xs: list[float] = []
                ys: list[float] = []
                for k in pair_keys:
                    rx, ry = arm_map[k].get(key), base_map[k].get(key)
                    if rx is None or ry is None:
                        continue
                    try:
                        fx, fy = float(rx), float(ry)
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(fx) and math.isfinite(fy):
                        xs.append(fx)
                        ys.append(fy)
                return xs, ys

            barn_x = [_row_barn(arm_map[k]) for k in keys]
            barn_y = [_row_barn(base_map[k]) for k in keys]
            hv_x, hv_y = _pair_arr(keys, "hv4d")
            ct_key = "truth_ct_p95_cm" if any("truth_ct_p95_cm" in arm_map[k] for k in mut_keys) else "ct_p95_cm"
            ct_x, ct_y = _pair_arr(mut_keys, ct_key)
            vdv_x, vdv_y = _pair_arr(mut_keys, "vdv_z_iso")
            az_x, az_y = _pair_arr(mut_keys, "az_rms")
            cot_x, cot_y = _pair_arr(mut_keys, "cot")

            wh = paired_wilcoxon_holm(
                {
                    "barn_score": (barn_x, barn_y),
                    "hv4d": (hv_x, hv_y),
                    "ct_p95_cm": (ct_x, ct_y),
                    "vdv_z_iso": (vdv_x, vdv_y),
                    "az_rms": (az_x, az_y),
                    "cot": (cot_x, cot_y),
                }
            )
            p_imp = {
                "barn_score": list(prob_improvement_ci(barn_x, barn_y, higher_is_better=True)),
                "hv4d": list(prob_improvement_ci(hv_x, hv_y, higher_is_better=True)),
                "ct_p95_cm": list(prob_improvement_ci(ct_x, ct_y, higher_is_better=False)),
                "vdv_z_iso": list(prob_improvement_ci(vdv_x, vdv_y, higher_is_better=False)),
                "az_rms": list(prob_improvement_ci(az_x, az_y, higher_is_better=False)),
            }
            base_cmps[arm] = {
                "n_paired": len(keys),
                "n_mutually_passing": len(mut_keys),
                "wilcoxon_holm": wh,
                "prob_improvement": p_imp,
            }
        paired_comparisons[base_arm] = base_cmps

    b0_sum = arms_summary.get("B0")
    b0_iso_sum = arms_summary.get("B0_iso")
    tier_gates: dict[str, Any] = {}
    for arm in evaluated_arms:
        a_sum = arms_summary.get(arm)
        if a_sum is None:
            continue
        arm_rows = rows_by_arm.get(arm, [])
        id_rows = [r for r in arm_rows if str(r.get("split", "")) == "id"]
        rand_rows = [r for r in arm_rows if str(r.get("split", "")) == "randomized"]
        ood_s1_rows = [r for r in arm_rows if str(r.get("scope", "")) == "S1_payload_heavy_asym"]
        ood_s2_rows = [r for r in arm_rows if str(r.get("scope", "")) == "S2_slippery_ramp"]
        ood_s3_rows = [r for r in arm_rows if str(r.get("scope", "")) == "S3_unseen_cables_ood"]

        def _feas_pct(sub: Sequence[Mapping[str, Any]]) -> float | None:
            if not sub:
                return None
            return 100.0 * sum(1 for r in sub if _row_feasible(r, spec)) / len(sub)

        id_feas_pct = _feas_pct(id_rows)
        rand_feas_pct = _feas_pct(rand_rows)
        s1_feas_pct = _feas_pct(ood_s1_rows)
        s2_feas_pct = _feas_pct(ood_s2_rows)
        s3_feas_pct = _feas_pct(ood_s3_rows)
        id_ct_rmse = _finite_mean([r for r in id_rows if bool(r.get("mission_pass", False))], "truth_ct_rmse_cm")
        m_min = a_sum["corridor_margin_min_cm"]
        sat_m = a_sum["sat_pct"]

        t1 = {
            "t1_id_feasible_100": bool(id_feas_pct is not None and id_feas_pct >= 100.0 - 1e-9),
            "t1_heldout_feasible_ge_83": bool(rand_feas_pct is not None and round(rand_feas_pct, 1) >= 83.3),
            "t1_corridor_margin_pos": bool(math.isfinite(m_min) and m_min > 0.0),
            "t1_sat_under_cap": bool(math.isfinite(sat_m) and sat_m <= spec.sat_cap_pct + 1e-9),
            "t1_ood_s1_ge_66": bool(s1_feas_pct is not None and round(s1_feas_pct, 1) >= 66.7),
            "t1_ood_s2_100": bool(s2_feas_pct is not None and s2_feas_pct >= 100.0 - 1e-9),
            "t1_ood_s3_ge_66": bool(s3_feas_pct is not None and round(s3_feas_pct, 1) >= 66.7),
        }

        b0_vdv = b0_sum["vdv_z_iso"] if b0_sum is not None else float("nan")
        b0_az = b0_sum["az_rms"] if b0_sum is not None else float("nan")
        t2: dict[str, bool] = {
            "t2_id_ct_under_3_5cm": bool(math.isfinite(id_ct_rmse) and id_ct_rmse <= 3.5 + 1e-9),
            "t2_vdv_beats_b0": bool(
                math.isfinite(a_sum["vdv_z_iso"]) and math.isfinite(b0_vdv) and a_sum["vdv_z_iso"] < b0_vdv
            ),
            "t2_az_beats_b0": bool(
                math.isfinite(a_sum["az_rms"]) and math.isfinite(b0_az) and a_sum["az_rms"] < b0_az
            ),
            "t2_barn_iqm_ge_0_75": bool(math.isfinite(a_sum["barn_iqm"]) and a_sum["barn_iqm"] >= 0.75 - 1e-9),
        }
        if b0_iso_sum is not None:
            iso_vdv = b0_iso_sum["vdv_z_iso"]
            iso_az = b0_iso_sum["az_rms"]
            t2["t2_beats_b0_iso_comfort"] = bool(
                (math.isfinite(a_sum["vdv_z_iso"]) and math.isfinite(iso_vdv) and a_sum["vdv_z_iso"] < iso_vdv)
                or (math.isfinite(a_sum["az_rms"]) and math.isfinite(iso_az) and a_sum["az_rms"] < iso_az)
            )

        b0_hv = b0_sum["hv4d"] if b0_sum is not None else float("nan")
        p_hv_b0 = (
            paired_comparisons.get("B0", {}).get(arm, {}).get("prob_improvement", {}).get("hv4d", [float("nan")])[0]
        )
        t3: dict[str, bool] = {
            "t3_hv4d_beats_b0": bool(
                math.isfinite(a_sum["hv4d"]) and math.isfinite(b0_hv) and a_sum["hv4d"] > b0_hv
            ),
            "t3_prob_imp_hv4d_gt_50": bool(math.isfinite(p_hv_b0) and p_hv_b0 > 0.50),
        }
        if b0_iso_sum is not None:
            iso_hv = b0_iso_sum["hv4d"]
            p_hv_iso = (
                paired_comparisons.get("B0_iso", {})
                .get(arm, {})
                .get("prob_improvement", {})
                .get("hv4d", [float("nan")])[0]
            )
            t3["t3_hv4d_beats_b0_iso"] = bool(
                math.isfinite(a_sum["hv4d"]) and math.isfinite(iso_hv) and a_sum["hv4d"] > iso_hv
            )
            t3["t3_prob_imp_hv4d_gt_50_iso"] = bool(math.isfinite(p_hv_iso) and p_hv_iso > 0.50)

        t1_ok = all(t1.values())
        t2_ok = all(t2.values())
        t3_ok = all(t3.values())
        tier_gates[arm] = {
            "tier1": t1,
            "tier2": t2,
            "tier3": t3,
            "tier1_passed": t1_ok,
            "tier2_passed": t2_ok,
            "tier3_passed": t3_ok,
            "all_tiers_passed": t1_ok and t2_ok and t3_ok,
        }

    return {
        "feasibility_spec": {
            "v_floor_m_s": spec.v_floor_m_s,
            "corridor_cm": spec.corridor_cm,
            "sat_cap_pct": spec.sat_cap_pct,
            "hold_cap_pct": spec.hold_cap_pct,
            "min_progress_m": spec.min_progress_m,
        },
        "arms": arms_summary,
        "tier_gates": tier_gates,
        "paired_comparisons": paired_comparisons,
    }


def evaluate_quality_gates(
    episode_rows: Sequence[Mapping[str, Any]],
    *,
    wm_metrics: Mapping[str, Any] | None = None,
    target_arms: Sequence[str] = ("B4", "B8"),
    out_dir: Path | str | None = None,
    held_out_worlds: Sequence[str] | None = None,
    feasibility_spec: FeasibilitySpec = FeasibilitySpec(),
) -> dict[str, Any]:
    summary_rows = summarize_quality_rows(episode_rows)
    nested = _summary_rows_to_nested(summary_rows)

    b0_group = _EVAL_ARM_DISPLAY_GROUP["B0"]
    b0_id_pass = _get_mean(nested, "ALL_3_MAPS", b0_group, "mission_pass_pct")
    b0_id_ct = _get_mean(nested, "ALL_3_MAPS", b0_group, "truth_ct_rmse_cm")
    b0_id_az = _get_mean(nested, "ALL_3_MAPS", b0_group, "az_rms")

    wm_cf_acc: float | None = None
    wm_cf_det_acc: float | None = None
    wm_cf_mc_acc: float | None = None
    if wm_metrics is not None:
        raw_mc = wm_metrics.get("counterfactual_mc_ranking_accuracy")
        if raw_mc is not None and not isinstance(raw_mc, bool) and math.isfinite(float(raw_mc)):
            wm_cf_mc_acc = float(raw_mc)
        raw_det = wm_metrics.get("counterfactual_ranking_accuracy")
        if raw_det is not None and not isinstance(raw_det, bool) and math.isfinite(float(raw_det)):
            wm_cf_det_acc = float(raw_det)
        elif wm_cf_mc_acc is None:
            wm_cf_det_acc = 0.0
        wm_cf_acc = wm_cf_mc_acc if wm_cf_mc_acc is not None else wm_cf_det_acc

    present_groups = {str(r["group"]) for r in episode_rows}
    evaluated_arms = [
        arm for arm in target_arms if _EVAL_ARM_DISPLAY_GROUP.get(arm, arm) in present_groups
    ]
    if not evaluated_arms:
        evaluated_arms = list(target_arms)

    if held_out_worlds is not None:
        resolved_heldout_worlds = tuple(held_out_worlds)
    else:
        present_scopes = {str(r.get("scope", "")) for r in episode_rows}
        if any(w in present_scopes for w in HELD_OUT_RANDOMIZED_WORLDS_12[6:]):
            resolved_heldout_worlds = HELD_OUT_RANDOMIZED_WORLDS_12
        else:
            resolved_heldout_worlds = HELD_OUT_RANDOMIZED_WORLDS

    arms_out: dict[str, Any] = {}
    for arm in evaluated_arms:
        group = _EVAL_ARM_DISPLAY_GROUP.get(arm, arm)
        id_pass = _get_mean(nested, "ALL_3_MAPS", group, "mission_pass_pct")
        id_ct = _get_mean(nested, "ALL_3_MAPS", group, "truth_ct_rmse_cm")
        id_az = _get_mean(nested, "ALL_3_MAPS", group, "az_rms")
        tune_pass = _get_mean(nested, "TUNE_RANDOMIZED", group, "mission_pass_pct")
        rand_pass = _get_mean(nested, "HELD_OUT_RANDOMIZED", group, "mission_pass_pct")
        ood_s1 = _get_mean(nested, "S1_payload_heavy_asym", group, "mission_pass_pct")
        ood_s2 = _get_mean(nested, "S2_slippery_ramp", group, "mission_pass_pct")
        ood_s3 = _get_mean(nested, "S3_unseen_cables_ood", group, "mission_pass_pct")
        ood_s4 = _get_mean(nested, "S4_combined_extreme", group, "mission_pass_pct")

        scope_pass_vals = [
            val
            for scope in nested
            if scope not in _AGG_SCOPES
            and (val := _get_mean(nested, scope, group, "mission_pass_pct")) is not None
        ]
        if not scope_pass_vals:
            scope_pass_vals = [
                val
                for scope in nested
                if (val := _get_mean(nested, scope, group, "mission_pass_pct")) is not None
            ]
        worst_group_pass = min(scope_pass_vals) if scope_pass_vals else None

        gates: dict[str, bool] = {
            "id_pass_100": bool(id_pass is not None and id_pass >= 100.0 - 1e-9),
            "id_ct_under_3_5cm": bool(id_ct is not None and id_ct <= 3.5 + 1e-9),
            "id_az_beats_b0": bool(id_az is not None and b0_id_az is not None and id_az < b0_id_az),
            "rand_pass_ge_83": bool(rand_pass is not None and round(rand_pass, 1) >= 83.3),
            "ood_s1_ge_66": bool(ood_s1 is not None and round(ood_s1, 1) >= 66.7),
            "ood_s2_100": bool(ood_s2 is not None and ood_s2 >= 100.0 - 1e-9),
            "ood_s3_ge_66": bool(ood_s3 is not None and round(ood_s3, 1) >= 66.7),
        }
        if wm_cf_acc is not None:
            gates["wm_cf_rank_ge_70"] = bool(wm_cf_acc >= 0.70 - 1e-9)

        arms_out[arm] = {
            "arm": arm,
            "group": group,
            "gates": gates,
            "all_passed": all(gates.values()),
            "metrics": {
                "id_pass_pct": id_pass,
                "id_ct_rmse_cm": id_ct,
                "id_az_rms": id_az,
                "tune_pass_pct": tune_pass,
                "rand_pass_pct": rand_pass,
                "ood_s1_pass_pct": ood_s1,
                "ood_s2_pass_pct": ood_s2,
                "ood_s3_pass_pct": ood_s3,
                "ood_s4_pass_pct": ood_s4,
                "worst_group_pass_pct": worst_group_pass,
            },
        }

    gen3_summary = _compute_gen3_summary(
        episode_rows,
        evaluated_arms=evaluated_arms,
        spec=feasibility_spec,
    )

    scorecard: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tune_randomized_worlds": list(TUNE_RANDOMIZED_WORLDS),
        "held_out_randomized_worlds": list(resolved_heldout_worlds),
        "b0_reference": {
            "id_pass_pct": b0_id_pass,
            "id_ct_rmse_cm": b0_id_ct,
            "id_az_rms": b0_id_az,
        },
        "wm_counterfactual_ranking_accuracy": wm_cf_det_acc,
        "wm_counterfactual_mc_ranking_accuracy": wm_cf_mc_acc,
        "arms": arms_out,
        "overall_passed": bool(arms_out) and all(item["all_passed"] for item in arms_out.values()),
        "summary": nested,
        "gen3_summary": gen3_summary,
    }

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        _atomic_write_csv(out_path / "ninoai_quality_episodes.csv", EPISODE_CSV_COLUMNS, episode_rows)
        _atomic_write_csv(
            out_path / "ninoai_quality_summary.csv",
            ("scope", "group", "metric", "mean", "std", "median", "max", "n"),
            summary_rows,
        )
        _atomic_write_text(
            out_path / "quality_scorecard.json",
            json.dumps(_json_clean(scorecard), indent=2) + "\n",
        )
        _atomic_write_text(
            out_path / "QUALITY_REPORT.md",
            _build_quality_report_markdown(scorecard),
        )
    return scorecard


def _build_eval_arm_runtime(
    arm: str,
    cfg: NinoAIExperimentConfig,
    *,
    wm_bundle_path: Path | None,
    rl_ckpt_path: Path | None,
    governor_json_path: Path | None,
    device: str,
    iso_alpha: float = 0.835,
) -> NinoAIRuntime:
    if arm == "B0_iso":
        hist = CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len)
        enc = GRUTemporalEncoder(
            feature_dim=FEATURE_DIM,
            hidden_dim=cfg.training.encoder_hidden_dim,
            latent_dim=cfg.training.encoder_latent_dim,
        )
        alpha_f = float(iso_alpha)
        return NinoAIRuntime(
            envelope=cfg.envelope,
            mode=ControllerMode.CLASSICAL,
            history_buffer=hist,
            temporal_encoder=enc,
            alpha_schedule=lambda _step, _snap, _a=alpha_f: _a,
        )
    return _build_arm_runtime(
        arm,
        cfg,
        wm_bundle_path=wm_bundle_path,
        rl_ckpt_path=rl_ckpt_path,
        governor_json_path=governor_json_path,
        device=device,
    )


def run_randomized_quality_eval(
    cfg: NinoAIExperimentConfig,
    out_dir: Path | str,
    *,
    arms: Sequence[str] = ("B0", "B4", "B8"),
    id_seeds: int = 3,
    ood_seeds: int = 3,
    base_seed: int = 100,
    eval_split: str = "all",
    include_tune: bool = False,
    include_id: bool = True,
    include_heldout: bool = True,
    include_ood: bool = True,
    tune_seeds: int = 1,
    heldout_suite: str = "6",
    iso_alpha: float | None = None,
    wm_bundle_path: Path | None = None,
    rl_ckpt_path: Path | None = None,
    governor_json_path: Path | None = None,
    wm_metrics: Mapping[str, Any] | None = None,
    device: str = "cpu",
    env: NinoAIGazeboEnv | None = None,
    resume: bool = True,
    max_attempts: int = 3,
) -> dict[str, Any]:
    if eval_split not in _VALID_EVAL_SPLITS:
        raise ValueError(f"Unknown eval_split {eval_split!r}; expected one of {_VALID_EVAL_SPLITS}")
    if heldout_suite not in _VALID_HELDOUT_SUITES:
        raise ValueError(f"Unknown heldout_suite {heldout_suite!r}; expected one of {_VALID_HELDOUT_SUITES}")
    for arm in arms:
        if arm not in _EVAL_ARM_DISPLAY_GROUP:
            raise ValueError(f"Unknown arm {arm!r}; expected one of {tuple(_EVAL_ARM_DISPLAY_GROUP)}")
    if iso_alpha is not None:
        iso_f = float(iso_alpha)
        if not math.isfinite(iso_f) or not (0.0 < iso_f <= 1.0):
            raise ValueError(f"iso_alpha must lie in (0, 1], got {iso_alpha!r}")

    heldout_worlds = HELD_OUT_RANDOMIZED_WORLDS_12 if heldout_suite == "12" else HELD_OUT_RANDOMIZED_WORLDS

    if eval_split == "tune":
        use_id, use_tune, use_heldout, use_ood = False, True, False, False
    elif eval_split == "heldout":
        use_id, use_tune, use_heldout, use_ood = include_id, False, include_heldout, include_ood
    else:
        use_id, use_tune, use_heldout, use_ood = include_id, include_tune, include_heldout, include_ood

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    ckpt_dir = out_path / "checkpoints"
    partial_csv = out_path / "ninoai_quality_episodes_partial.csv"

    owned_env = env is None
    gz_env = env if env is not None else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=out_path / "gz_assets")
    episode_rows: list[dict[str, Any]] = []

    ordered_arms = [a for a in arms if a != "B0_iso"] + [a for a in arms if a == "B0_iso"]

    try:
        for arm in ordered_arms:
            runtime: NinoAIRuntime | None = None
            group = _EVAL_ARM_DISPLAY_GROUP[arm]
            resolved_iso_alpha = 0.835
            if arm == "B0_iso":
                if iso_alpha is not None:
                    resolved_iso_alpha = float(iso_alpha)
                else:
                    b4_scales = [
                        float(r["speed_scale_mean"])
                        for r in episode_rows
                        if r.get("arm") == "B4"
                        and r.get("speed_scale_mean") is not None
                        and math.isfinite(float(r["speed_scale_mean"]))
                    ]
                    if b4_scales:
                        resolved_iso_alpha = float(np.mean(b4_scales))

            eval_jobs: list[tuple[str, str, int]] = []
            if use_id:
                for w_key in ID_WORLD_SPECS.keys():
                    for s_idx in range(int(id_seeds)):
                        eval_jobs.append(("id", w_key, base_seed + s_idx))
            if use_tune:
                for w_key in TUNE_RANDOMIZED_WORLDS:
                    parsed = parse_randomized_world_key(w_key)
                    w_seed = parsed[2] if parsed is not None else base_seed
                    for s_idx in range(int(tune_seeds)):
                        eval_jobs.append(("tune", w_key, w_seed + s_idx))
            if use_heldout:
                for w_key in heldout_worlds:
                    parsed = parse_randomized_world_key(w_key)
                    w_seed = parsed[2] if parsed is not None else base_seed
                    eval_jobs.append(("randomized", w_key, w_seed))
            if use_ood:
                for w_key in OOD_SCENARIO_SPECS.keys():
                    for s_idx in range(int(ood_seeds)):
                        eval_jobs.append(("ood", w_key, base_seed + s_idx))

            for split_name, w_key, ep_seed in eval_jobs:
                ckpt_path = ckpt_dir / f"{arm}__{split_name}__{w_key}__s{ep_seed}.json"
                row: dict[str, Any] | None = None
                if resume and ckpt_path.is_file():
                    try:
                        loaded = json.loads(ckpt_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        loaded = None
                    if (
                        isinstance(loaded, dict)
                        and loaded.get("arm") == arm
                        and loaded.get("split") == split_name
                        and loaded.get("scope") == w_key
                        and not isinstance(loaded.get("seed"), bool)
                        and loaded.get("seed") == ep_seed
                    ):
                        row = loaded
                if row is not None:
                    episode_rows.append(row)
                    continue

                if runtime is None:
                    runtime = _build_eval_arm_runtime(
                        arm,
                        cfg,
                        wm_bundle_path=wm_bundle_path,
                        rl_ckpt_path=rl_ckpt_path,
                        governor_json_path=governor_json_path,
                        device=device,
                        iso_alpha=resolved_iso_alpha,
                    )
                m = gz_env.evaluate_episode(
                    runtime,
                    world_key=w_key,
                    seed=ep_seed,
                    session_dir=out_path / "sessions" / f"{arm}_{w_key}_s{ep_seed}",
                    max_attempts=max_attempts,
                )
                row = {
                    "scope": w_key,
                    "split": split_name,
                    "arm": arm,
                    "group": group,
                    "seed": ep_seed,
                    "mission_pass_pct": 100.0 if m["mission_pass"] else 0.0,
                    **m,
                }
                if arm == "B0_iso":
                    row["iso_alpha"] = resolved_iso_alpha
                _atomic_write_text(ckpt_path, json.dumps(_json_clean(row), indent=2))
                episode_rows.append(row)
                _atomic_write_csv(partial_csv, EPISODE_CSV_COLUMNS, episode_rows)
    finally:
        if owned_env:
            gz_env.close()

    target_arms = tuple(a for a in ("B1", "B4", "B8") if a in arms)
    feasibility_spec = FeasibilitySpec(
        v_floor_m_s=float(cfg.training.feasibility_v_floor_m_s),
        sat_cap_pct=float(cfg.training.feasibility_sat_cap_pct),
    )
    return evaluate_quality_gates(
        episode_rows,
        wm_metrics=wm_metrics,
        target_arms=target_arms or tuple(arms) or ("B4", "B8"),
        out_dir=out_path,
        held_out_worlds=heldout_worlds,
        feasibility_spec=feasibility_spec,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministic quality-gate evaluator for NinoAI randomized curriculum runs"
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--train-dir", type=Path, default=None)
    parser.add_argument("--wm-bundle", type=Path, default=None)
    parser.add_argument("--rl-ckpt", type=Path, default=None)
    parser.add_argument("--governor-json", type=Path, default=None)
    parser.add_argument("--wm-metrics-json", type=Path, default=None)
    parser.add_argument(
        "--arms", nargs="+", default=["B0", "B4", "B8"], choices=("B0", "B0_iso", "B1", "B4", "B8")
    )
    parser.add_argument("--id-seeds", type=int, default=3)
    parser.add_argument("--ood-seeds", type=int, default=3)
    parser.add_argument("--tune-seeds", type=int, default=1)
    parser.add_argument("--eval-split", default="all", choices=_VALID_EVAL_SPLITS)
    parser.add_argument("--heldout-suite", default="6", choices=_VALID_HELDOUT_SUITES)
    parser.add_argument("--iso-alpha", type=float, default=None)
    parser.add_argument("--include-tune", action="store_true")
    parser.add_argument("--base-seed", type=int, default=100)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = load_experiment_config(args.config)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    train_dir = Path(args.train_dir).resolve() if args.train_dir is not None else None
    if args.wm_bundle is not None:
        wm_bundle = args.wm_bundle
    elif train_dir is not None:
        best_wm = train_dir / "train_rl" / "best_model" / "world_model_bundle.pt"
        wm_bundle = best_wm if best_wm.is_file() else (train_dir / "world_model" / "world_model_bundle.pt")
    else:
        wm_bundle = None

    rl_ckpt = args.rl_ckpt or (train_dir / "train_rl" if train_dir else None)
    gov_json = args.governor_json or (train_dir / "calibrate" / "calibrated_governor.json" if train_dir else None)

    wm_metrics = None
    wm_metrics_path = args.wm_metrics_json or (
        train_dir / "world_model" / "world_model_metrics.json" if train_dir else None
    )
    if wm_metrics_path is not None and wm_metrics_path.is_file():
        wm_metrics = json.loads(wm_metrics_path.read_text(encoding="utf-8"))

    def _sig_handler(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    run_randomized_quality_eval(
        cfg,
        out_dir,
        arms=args.arms,
        id_seeds=args.id_seeds,
        ood_seeds=args.ood_seeds,
        base_seed=args.base_seed,
        eval_split=args.eval_split,
        include_tune=args.include_tune,
        tune_seeds=args.tune_seeds,
        heldout_suite=args.heldout_suite,
        iso_alpha=args.iso_alpha,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        governor_json_path=gov_json,
        wm_metrics=wm_metrics,
        device=args.device,
        resume=not args.no_resume,
        max_attempts=args.max_attempts,
    )
    return 0


__all__ = [
    "HELD_OUT_RANDOMIZED_WORLDS",
    "HELD_OUT_RANDOMIZED_WORLDS_12",
    "QUALITY_GATE_NAMES",
    "TUNE_RANDOMIZED_WORLDS",
    "evaluate_quality_gates",
    "main",
    "run_randomized_quality_eval",
    "summarize_quality_rows",
]


if __name__ == "__main__":
    raise SystemExit(main())
