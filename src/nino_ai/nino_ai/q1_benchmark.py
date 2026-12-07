"""Q1-Parity Benchmark Runner & Report Generator for NinoAI.

Evaluates NinoAI arms against the exact 6-scenario (ID1-ID3 + S1-S3, S4 excluded)
Q1 unified benchmark protocol using 15 strictly objective physical metrics (zero RL
reward in tables), paired Wilcoxon signed-rank tests, Cohen's d effect sizes,
Markdown reporting, and 300-DPI grouped comparison figures.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import sys
from typing import Any, Mapping, Sequence
import warnings

import numpy as np
from scipy import stats as scipy_stats

from .config_loader import NinoAIExperimentConfig, load_experiment_config
from .convergence import _atomic_write_text
from .fair_benchmark import ARM_MODE_MAP, _atomic_write_csv, _build_arm_runtime, _get_pyplot
from .gazebo_env import NinoAIGazeboEnv
from .gazebo_trainer import _json_clean
from .ood_worlds import resolve_torque_rl_root
from .runtime import NinoAIRuntime

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_Q1_CONFIG_PATH = _PACKAGE_ROOT / "config" / "gazebo_q1_075ms.yaml"
DEFAULT_Q1_EPISODES_REL = "benchmark_results/q1_unified_420ep_20261207/q1_episodes.csv"


def default_q1_reference_csv() -> Path:
    return resolve_torque_rl_root() / DEFAULT_Q1_EPISODES_REL


DEFAULT_Q1_REF_CSV = default_q1_reference_csv()


@dataclass(frozen=True)
class Q1ScenarioSpec:
    scenario_key: str
    world_key: str
    group: str
    title: str
    short_label: str


@dataclass(frozen=True)
class Q1ControllerMeta:
    key: str
    label: str
    color: str
    is_ninoai: bool = False


Q1_SCENARIOS: tuple[Q1ScenarioSpec, ...] = (
    Q1ScenarioSpec(
        scenario_key="ID1_long_hall",
        world_key="long_hall",
        group="in_distribution",
        title="ID1: Cross-Cables (long_hall)",
        short_label="ID1: Cables\n(long_hall)",
    ),
    Q1ScenarioSpec(
        scenario_key="ID2_ramp_7cm",
        world_key="ramp_7cm",
        group="in_distribution",
        title="ID2: 7 cm Ramp + Arch (ramp_7cm)",
        short_label="ID2: Ramp 7cm\n(ramp_7cm)",
    ),
    Q1ScenarioSpec(
        scenario_key="ID3_pothole_2cm",
        world_key="pothole_2cm",
        group="in_distribution",
        title="ID3: 2 cm Potholes & Trenches (pothole_2cm)",
        short_label="ID3: Pothole 2cm\n(pothole_2cm)",
    ),
    Q1ScenarioSpec(
        scenario_key="S1_payload_heavy_asym",
        world_key="S1_payload_heavy_asym",
        group="ood",
        title="S1 (OOD): Asymmetric +3.0 kg Payload",
        short_label="S1: +3kg Asym\nPayload",
    ),
    Q1ScenarioSpec(
        scenario_key="S2_slippery_ramp",
        world_key="S2_slippery_ramp",
        group="ood",
        title="S2 (OOD): Slippery 7 cm Ramp (mu=0.35)",
        short_label="S2: Slippery\nRamp mu=0.35",
    ),
    Q1ScenarioSpec(
        scenario_key="S3_unseen_cables_ood",
        world_key="S3_unseen_cables_ood",
        group="ood",
        title="S3 (OOD): 15 Unseen OOD Cables (1.20x)",
        short_label="S3: 15 Unseen\nCables 1.20x",
    ),
)

Q1_SCENARIO_BY_KEY: dict[str, Q1ScenarioSpec] = {sc.scenario_key: sc for sc in Q1_SCENARIOS}

Q1_REF_CONTROLLERS: tuple[Q1ControllerMeta, ...] = (
    Q1ControllerMeta("PID", "PID", "#6366f1"),
    Q1ControllerMeta("LQR", "LQR / LQI", "#0ea5e9"),
    Q1ControllerMeta("SMC", "SMC (ISMC)", "#e11d48"),
    Q1ControllerMeta("LADRC_WHEEL", "LADRC (wc=30)", "#d97706"),
    Q1ControllerMeta("PURE_DEC_LADRC", "Pure Dec-LADRC", "#475569"),
    Q1ControllerMeta("SAC_SPEED_ONLY", "Dec-LADRC+SAC (Speed-Only)", "#0d9488"),
    Q1ControllerMeta("DEC_LADRC_SAC", "Dec-LADRC+SAC v3", "#15803d"),
)

Q1_REF_CONTROLLER_KEYS: tuple[str, ...] = tuple(c.key for c in Q1_REF_CONTROLLERS)

NINOAI_ARM_COLORS: dict[str, str] = {
    "B0": "#94a3b8",
    "B1": "#f59e0b",
    "B4": "#7c3aed",
    "B8": "#dc2626",
}

Q1_METRIC_KEYS: tuple[str, ...] = (
    "mission_pass_pct",
    "ct_rmse_cm",
    "ct_p95_cm",
    "ct_max_cm",
    "heading_rmse_deg",
    "ay_rms",
    "az_rms",
    "jerk_rms",
    "duration_s",
    "avg_speed_m_s",
    "speed_scale_mean",
    "torque_rms_nm",
    "torque_l2_energy",
    "slew_pct",
    "sat_pct",
)

LOWER_IS_BETTER: frozenset[str] = frozenset(
    {
        "ct_rmse_cm",
        "ct_p95_cm",
        "ct_max_cm",
        "heading_rmse_deg",
        "ay_rms",
        "az_rms",
        "jerk_rms",
        "duration_s",
        "torque_rms_nm",
        "torque_l2_energy",
        "slew_pct",
        "sat_pct",
    }
)

STAT_TEST_METRICS: tuple[str, ...] = (
    "ct_rmse_cm",
    "ct_max_cm",
    "heading_rmse_deg",
    "ay_rms",
    "az_rms",
    "jerk_rms",
    "duration_s",
    "torque_rms_nm",
)

EPISODE_CSV_COLUMNS: tuple[str, ...] = (
    "group",
    "scenario_key",
    "world_key",
    "arm",
    "ctrl_key",
    "seed",
    "outcome",
    *Q1_METRIC_KEYS,
    "steps",
)

SUMMARY_CSV_COLUMNS: tuple[str, ...] = (
    "scope",
    "group",
    "controller",
    "metric",
    "mean",
    "std",
    "median",
    "iqr",
    "max",
    "n",
)

STAT_TEST_CSV_COLUMNS: tuple[str, ...] = (
    "scope",
    "proposed",
    "baseline",
    "metric",
    "n_pairs",
    "proposed_mean",
    "baseline_mean",
    "delta_pct",
    "p_value",
    "significance",
    "cohen_d",
    "test",
)

TABLE_METRIC_SPECS: tuple[tuple[str, str, int, bool], ...] = (
    ("Mission Pass Rate (%)", "mission_pass_pct", 1, False),
    ("Cross-Track RMSE (cm)", "ct_rmse_cm", 2, True),
    ("Cross-Track P95 (cm)", "ct_p95_cm", 2, True),
    ("Cross-Track Max (cm)", "ct_max_cm", 2, True),
    ("Heading Error RMSE (deg)", "heading_rmse_deg", 2, True),
    ("Lateral Accel RMS Ay (m/s^2)", "ay_rms", 2, True),
    ("Vertical Accel RMS Az (m/s^2)", "az_rms", 2, True),
    ("Vertical Jerk RMS (m/s^3)", "jerk_rms", 1, True),
    ("Episode Duration (s)", "duration_s", 2, True),
    ("Average Speed (m/s)", "avg_speed_m_s", 3, True),
    ("Speed Scale Mean", "speed_scale_mean", 3, False),
    ("Wheel Torque RMS (N*m)", "torque_rms_nm", 3, True),
    ("Torque L2 Energy (N^2*m^2*s)", "torque_l2_energy", 2, True),
    ("Slew-Rate Limit Active (%)", "slew_pct", 1, True),
    ("Torque Saturation Active (%)", "sat_pct", 1, True),
)

METRIC_LABEL_BY_KEY: dict[str, str] = {k: label for label, k, _, _ in TABLE_METRIC_SPECS}


def format_arm_ctrl_key(arm: str, arm_label_prefix: str = "") -> str:
    clean = arm_label_prefix.strip()
    if not clean:
        return f"NinoAI_{arm}"
    return f"NinoAI_{arm}_{clean}"


def format_arm_label(arm: str, arm_label_prefix: str = "") -> str:
    clean = arm_label_prefix.strip()
    if not clean:
        return f"NinoAI-{arm}"
    return f"NinoAI-{arm} ({clean})"


def _safe_float(value: Any) -> float:
    if value is None or value == "":
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def load_q1_reference_episodes(
    csv_path: str | Path | None = None,
    *,
    allow_missing: bool = False,
) -> list[dict[str, Any]]:
    path = Path(csv_path) if csv_path is not None else default_q1_reference_csv()
    if not path.is_file():
        if allow_missing:
            return []
        raise FileNotFoundError(f"Q1 reference episodes CSV not found: {path}")

    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError(f"Empty Q1 reference CSV: {path}")
        for raw in reader:
            sc_key = str(raw.get("scenario_key", "")).strip()
            if sc_key not in Q1_SCENARIO_BY_KEY:
                continue
            ctrl_key = str(raw.get("ctrl_key", "")).strip()
            if ctrl_key not in Q1_REF_CONTROLLER_KEYS:
                continue
            sc = Q1_SCENARIO_BY_KEY[sc_key]
            row: dict[str, Any] = {
                "group": sc.group,
                "scenario_key": sc_key,
                "world_key": sc.world_key,
                "arm": "",
                "ctrl_key": ctrl_key,
                "seed": int(float(raw["seed"])),
                "outcome": str(raw.get("outcome", "")).strip(),
                "mission_pass_pct": _safe_float(raw.get("mission_pass_pct")),
                "ct_rmse_cm": _safe_float(raw.get("ct_rmse_cm", raw.get("amcl_rmse_cm"))),
                "ct_p95_cm": _safe_float(raw.get("ct_p95_cm", raw.get("amcl_p95_cm"))),
                "ct_max_cm": _safe_float(raw.get("ct_max_cm", raw.get("amcl_max_cm"))),
                "heading_rmse_deg": _safe_float(raw.get("heading_rmse_deg")),
                "ay_rms": _safe_float(raw.get("ay_rms")),
                "az_rms": _safe_float(raw.get("az_rms")),
                "jerk_rms": _safe_float(raw.get("jerk_rms")),
                "duration_s": _safe_float(raw.get("duration_s")),
                "avg_speed_m_s": _safe_float(raw.get("avg_speed_m_s")),
                "speed_scale_mean": _safe_float(raw.get("speed_scale_mean")),
                "torque_rms_nm": _safe_float(raw.get("torque_rms_nm")),
                "torque_l2_energy": _safe_float(raw.get("torque_l2_energy")),
                "slew_pct": _safe_float(raw.get("slew_pct")),
                "sat_pct": _safe_float(raw.get("sat_pct")),
                "steps": int(float(raw.get("steps", 0) or 0)),
            }
            rows.append(row)
    return rows


def _aggregate_metrics(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for k in Q1_METRIC_KEYS:
        vals = [
            float(r[k])
            for r in rows
            if k in r and r[k] is not None and math.isfinite(float(r[k]))
        ]
        if vals:
            arr = np.asarray(vals, dtype=np.float64)
            q25, q75 = np.percentile(arr, [25.0, 75.0])
            out[k] = {
                "mean": float(np.mean(arr)),
                "std": float(np.std(arr, ddof=1)) if arr.size > 1 else 0.0,
                "median": float(np.median(arr)),
                "iqr": float(q75 - q25),
                "max": float(np.max(arr)),
                "n": int(arr.size),
            }
        else:
            out[k] = {
                "mean": float("nan"),
                "std": 0.0,
                "median": float("nan"),
                "iqr": float("nan"),
                "max": float("nan"),
                "n": 0,
            }
    return out


def summarize_q1_episodes(
    all_episodes: Sequence[Mapping[str, Any]],
    controllers: Sequence[Q1ControllerMeta],
    scenarios: Sequence[Q1ScenarioSpec] = Q1_SCENARIOS,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary: dict[str, Any] = {
        "by_scenario": {},
        "ALL_IN_DIST": {},
        "ALL_OOD": {},
    }
    summary_rows: list[dict[str, Any]] = []

    for sc in scenarios:
        summary["by_scenario"][sc.scenario_key] = {}
        for ctrl in controllers:
            sub = [
                r
                for r in all_episodes
                if r["scenario_key"] == sc.scenario_key and r["ctrl_key"] == ctrl.key
            ]
            st = _aggregate_metrics(sub)
            summary["by_scenario"][sc.scenario_key][ctrl.key] = st
            for k in Q1_METRIC_KEYS:
                summary_rows.append(
                    {
                        "scope": sc.scenario_key,
                        "group": sc.group,
                        "controller": ctrl.key,
                        "metric": k,
                        **st[k],
                    }
                )

    for scope_key, group_name in (
        ("ALL_IN_DIST", "in_distribution"),
        ("ALL_OOD", "ood"),
    ):
        for ctrl in controllers:
            sub = [
                r
                for r in all_episodes
                if r["group"] == group_name and r["ctrl_key"] == ctrl.key
            ]
            st = _aggregate_metrics(sub)
            summary[scope_key][ctrl.key] = st
            for k in Q1_METRIC_KEYS:
                summary_rows.append(
                    {
                        "scope": scope_key,
                        "group": group_name,
                        "controller": ctrl.key,
                        "metric": k,
                        **st[k],
                    }
                )

    return summary, summary_rows


def _p_stars(p: float) -> str:
    if not math.isfinite(p):
        return "N/A"
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def compute_paired_stat_tests(
    all_episodes: Sequence[Mapping[str, Any]],
    *,
    proposed_keys: Sequence[str],
    baseline_keys: Sequence[str],
    scenarios: Sequence[Q1ScenarioSpec] = Q1_SCENARIOS,
) -> list[dict[str, Any]]:
    scopes: list[tuple[str, list[Mapping[str, Any]]]] = []
    in_dist_rows = [r for r in all_episodes if r["group"] == "in_distribution"]
    ood_rows = [r for r in all_episodes if r["group"] == "ood"]
    if in_dist_rows:
        scopes.append(("ALL_IN_DIST", in_dist_rows))
    if ood_rows:
        scopes.append(("ALL_OOD", ood_rows))
    for sc in scenarios:
        sc_rows = [r for r in all_episodes if r["scenario_key"] == sc.scenario_key]
        if sc_rows:
            scopes.append((sc.scenario_key, sc_rows))

    results: list[dict[str, Any]] = []
    for prop_key in proposed_keys:
        for scope_name, scope_rows in scopes:
            prop_by_pair = {
                (str(r["scenario_key"]), int(r["seed"])): r
                for r in scope_rows
                if r["ctrl_key"] == prop_key
            }
            if not prop_by_pair:
                continue
            for base_key in baseline_keys:
                if base_key == prop_key:
                    continue
                base_by_pair = {
                    (str(r["scenario_key"]), int(r["seed"])): r
                    for r in scope_rows
                    if r["ctrl_key"] == base_key
                }
                common_pairs = sorted(set(prop_by_pair) & set(base_by_pair))
                if not common_pairs:
                    continue
                for metric in STAT_TEST_METRICS:
                    p_vals: list[float] = []
                    b_vals: list[float] = []
                    for pair in common_pairs:
                        pv = _safe_float(prop_by_pair[pair].get(metric))
                        bv = _safe_float(base_by_pair[pair].get(metric))
                        if math.isfinite(pv) and math.isfinite(bv):
                            p_vals.append(pv)
                            b_vals.append(bv)
                    n_pairs = len(p_vals)
                    if n_pairs == 0:
                        continue
                    p_arr = np.asarray(p_vals, dtype=np.float64)
                    b_arr = np.asarray(b_vals, dtype=np.float64)
                    diff = p_arr - b_arr
                    p_mean = float(np.mean(p_arr))
                    b_mean = float(np.mean(b_arr))
                    delta_pct = (
                        100.0 * (p_mean - b_mean) / abs(b_mean)
                        if abs(b_mean) > 1e-12
                        else float("nan")
                    )

                    if np.allclose(diff, 0.0):
                        p_val = 1.0
                        test_name = "wilcoxon_identical"
                        cohen_d = 0.0
                    else:
                        try:
                            with warnings.catch_warnings():
                                warnings.filterwarnings(
                                    "ignore",
                                    category=UserWarning,
                                    module=r"scipy\.stats",
                                )
                                _, raw_p = scipy_stats.wilcoxon(
                                    p_arr,
                                    b_arr,
                                    zero_method="wilcox",
                                    alternative="two-sided",
                                )
                            p_val = float(raw_p)
                            test_name = "wilcoxon_paired"
                        except ValueError:
                            _, raw_p = scipy_stats.mannwhitneyu(
                                p_arr,
                                b_arr,
                                alternative="two-sided",
                            )
                            p_val = float(raw_p)
                            test_name = "mannwhitneyu_fallback"
                        diff_std = float(np.std(diff, ddof=1)) if n_pairs > 1 else 0.0
                        cohen_d = (
                            float(np.mean(diff) / diff_std)
                            if diff_std > 1e-12
                            else float("nan")
                        )

                    results.append(
                        {
                            "scope": scope_name,
                            "proposed": prop_key,
                            "baseline": base_key,
                            "metric": metric,
                            "n_pairs": n_pairs,
                            "proposed_mean": p_mean,
                            "baseline_mean": b_mean,
                            "delta_pct": delta_pct,
                            "p_value": p_val,
                            "significance": _p_stars(p_val),
                            "cohen_d": cohen_d,
                            "test": test_name,
                        }
                    )
    return results


def render_q1_comparison_png(
    out_path: Path,
    summary_by_scenario: Mapping[str, Any],
    scenarios: Sequence[Q1ScenarioSpec],
    controllers: Sequence[Q1ControllerMeta],
    suptitle: str,
) -> Path:
    plt = _get_pyplot()
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.titlesize": 10.5,
            "axes.labelsize": 9.2,
            "xtick.labelsize": 8.5,
            "ytick.labelsize": 8.3,
        }
    )
    fig, axes = plt.subplots(2, 2, figsize=(15.0, 9.4), dpi=300)
    x = np.arange(len(scenarios))
    n_ctrl = max(1, len(controllers))
    bar_w = 0.84 / n_ctrl
    short_labels = [sc.short_label for sc in scenarios]

    chart_specs = (
        (axes[0, 0], "mission_pass_pct", "Mission Pass Rate (%) — Higher is Better", "%", False),
        (axes[0, 1], "ct_rmse_cm", "Cross-Track RMSE (cm) — Lower is Better", "cm", True),
        (axes[1, 0], "az_rms", "Vertical Vibration RMS Az (m/s^2) — Lower is Better", "m/s^2", True),
        (axes[1, 1], "torque_rms_nm", "Wheel Torque RMS (N*m) — Lower is Better", "N*m", True),
    )

    legend_handles = None
    legend_labels = None
    for ax, key, title, ylabel, show_err in chart_specs:
        max_top = 0.0
        for idx, ctrl in enumerate(controllers):
            means: list[float] = []
            stds: list[float] = []
            for sc in scenarios:
                st = summary_by_scenario.get(sc.scenario_key, {}).get(ctrl.key, {}).get(key, {})
                m_val = _safe_float(st.get("mean"))
                s_val = _safe_float(st.get("std"))
                means.append(m_val if math.isfinite(m_val) else 0.0)
                stds.append(s_val if math.isfinite(s_val) else 0.0)
            offsets = x + (idx - 0.5 * (n_ctrl - 1)) * bar_w
            ax.bar(
                offsets,
                means,
                width=bar_w * 0.90,
                yerr=stds if show_err else None,
                capsize=2.0,
                error_kw={"elinewidth": 0.8, "alpha": 0.75},
                label=ctrl.label,
                color=ctrl.color,
                edgecolor="black" if ctrl.is_ninoai else None,
                linewidth=0.8 if ctrl.is_ninoai else 0.0,
                alpha=0.92,
            )
            for m_v, s_v in zip(means, stds if show_err else [0.0] * len(means)):
                max_top = max(max_top, m_v + s_v)

        ax.set_title(title, fontweight="bold", pad=8)
        ax.set_xticks(x)
        ax.set_xticklabels(short_labels)
        ax.set_ylabel(ylabel)
        ax.grid(axis="y", alpha=0.25, linestyle="--")
        ax.set_axisbelow(True)
        if key == "mission_pass_pct":
            ax.set_ylim(0.0, 118.0)
        else:
            ax.set_ylim(0.0, max(0.5, max_top * 1.18))
        if legend_handles is None:
            legend_handles, legend_labels = ax.get_legend_handles_labels()

    fig.suptitle(suptitle, fontsize=12.5, fontweight="bold", y=0.985)
    if legend_handles:
        fig.legend(
            legend_handles,
            legend_labels,
            loc="upper center",
            bbox_to_anchor=(0.5, 0.945),
            ncol=min(5, len(controllers)),
            frameon=False,
            fontsize=8.3,
        )
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.89))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.tmp.{os.getpid()}.png")
    try:
        fig.savefig(tmp_path, dpi=300, format="png")
        os.replace(tmp_path, out_path)
    finally:
        plt.close(fig)
        tmp_path.unlink(missing_ok=True)
    return out_path


def _fmt_num(val: float, dec: int = 2) -> str:
    if not math.isfinite(val):
        return "N/A"
    return f"{val:.{dec}f}"


def _render_15_metric_table(
    scope_dict: Mapping[str, Any],
    controllers: Sequence[Q1ControllerMeta],
) -> str:
    header = "| Physical Metric | " + " | ".join(c.label for c in controllers) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in controllers) + " |"
    lines = [header, sep]

    for label, key, dec, show_std in TABLE_METRIC_SPECS:
        finite_means = [
            _safe_float(scope_dict.get(c.key, {}).get(key, {}).get("mean"))
            for c in controllers
        ]
        valid = [v for v in finite_means if math.isfinite(v)]
        best = (min(valid) if key in LOWER_IS_BETTER else max(valid)) if valid else None

        cells: list[str] = []
        for c in controllers:
            st = scope_dict.get(c.key, {}).get(key, {})
            m = _safe_float(st.get("mean"))
            s = _safe_float(st.get("std"))
            if not math.isfinite(m):
                cells.append("N/A")
                continue
            txt = f"{_fmt_num(m, dec)} +/- {_fmt_num(s, dec)}" if show_std else _fmt_num(m, dec)
            if best is not None and math.isclose(m, best, rel_tol=1e-6, abs_tol=1e-6):
                txt = f"**{txt}**"
            cells.append(txt)
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _render_stat_test_tables(
    stat_rows: Sequence[Mapping[str, Any]],
    scope_name: str,
    ctrl_label_map: Mapping[str, str],
) -> str:
    scoped = [r for r in stat_rows if r["scope"] == scope_name]
    if not scoped:
        return "_No paired statistical test pairs available for this scope._"

    proposed_order = list(dict.fromkeys(str(r["proposed"]) for r in scoped))
    blocks: list[str] = []
    for prop_key in proposed_order:
        prop_label = ctrl_label_map.get(prop_key, prop_key)
        blocks.append(f"### Paired Wilcoxon Signed-Rank Test: `{prop_label}` vs Q1 Baselines ({scope_name})")
        blocks.append("")
        blocks.append(
            "| Baseline | Physical Metric | Pairs (n) | Proposed Mean | Baseline Mean | Delta (%) | p-value | Cohen's d |"
        )
        blocks.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for r in scoped:
            if r["proposed"] != prop_key:
                continue
            b_label = ctrl_label_map.get(str(r["baseline"]), str(r["baseline"]))
            m_label = METRIC_LABEL_BY_KEY.get(str(r["metric"]), str(r["metric"]))
            pv = _safe_float(r["p_value"])
            p_txt = "<0.001" if math.isfinite(pv) and pv < 0.001 else _fmt_num(pv, 4)
            delta = _safe_float(r["delta_pct"])
            delta_txt = f"{delta:+.1f}%" if math.isfinite(delta) else "N/A"
            blocks.append(
                f"| {b_label} | {m_label} | {int(r['n_pairs'])} | "
                f"{_fmt_num(_safe_float(r['proposed_mean']), 3)} | "
                f"{_fmt_num(_safe_float(r['baseline_mean']), 3)} | "
                f"{delta_txt} | {p_txt} ({r['significance']}) | "
                f"{_fmt_num(_safe_float(r['cohen_d']), 2)} |"
            )
        blocks.append("")
    return "\n".join(blocks).rstrip()


def build_q1_markdown_report(
    *,
    summary: Mapping[str, Any],
    stat_rows: Sequence[Mapping[str, Any]],
    controllers: Sequence[Q1ControllerMeta],
    scenarios: Sequence[Q1ScenarioSpec],
    cfg: NinoAIExperimentConfig | None,
    seeds: int,
    q1_ref_source: str | None,
) -> str:
    ctrl_label_map = {c.key: c.label for c in controllers}
    in_dist_scenarios = [sc for sc in scenarios if sc.group == "in_distribution"]
    ood_scenarios = [sc for sc in scenarios if sc.group == "ood"]

    deadline_s = cfg.gazebo.deadline_s if cfg is not None else 90.0
    max_dev_m = cfg.gazebo.max_path_deviation_m if cfg is not None else 0.20
    cruise_m_s = cfg.gazebo.cruise_m_s if cfg is not None else 0.75
    min_alpha = cfg.envelope.min_alpha if cfg is not None else 0.82
    control_dt_s = cfg.envelope.control_dt_s if cfg is not None else 0.10

    lines: list[str] = [
        "# NinoAI vs Q1 Unified Benchmark Parity Report (6 Scenarios, 15 Objective Physical Metrics)",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "## 1. Protocol Parity & Disclosed Architectural Differences",
        "",
        "| Protocol Parameter | Q1 Reference (`torque-add_rl_2`) | NinoAI Q1 Parity |",
        "| --- | --- | --- |",
        f"| Scenarios Evaluated | 6 (ID1-ID3 + S1-S3, S4 excluded) | 6 (ID1-ID3 + S1-S3, S4 excluded) |",
        f"| Seeds per Scenario | 10 deterministic seeds (1..10) | {seeds} deterministic seeds (1..{seeds}) |",
        f"| Inner Effort-Drive Control Rate | 1000 Hz (`control_rate = 1000.0`) | 1000 Hz (`effort_drive_q1_1000hz.yaml`) |",
        f"| Actuator Limits | `max_velocity_control_torque = 2.0 N*m`, `max_effort_rate = 10.0 N*m/s`, `max_wheel_torque = 12.0 N*m` | Identical (`2.0 N*m`, `10.0 N*m/s`, `12.0 N*m`) |",
        f"| Robot Geometry | `r = 0.0625 m`, `L = 0.34273666 m` | Identical (`r = 0.0625 m`, `L = 0.34273666 m`) |",
        f"| Mission Corridor & Deadline | `max_path_deviation = 0.20 m`, `max_episode_seconds = 90.0 s`, `v_ref = 0.75 m/s` | `max_path_deviation = {max_dev_m:.2f} m`, `deadline_s = {deadline_s:.1f} s`, `cruise = {cruise_m_s:.2f} m/s` |",
        f"| Goal Tolerance | `xy <= 0.25 m`, `|yaw| <= 0.25 rad` | Identical (`xy <= 0.25 m`, `|yaw| <= 0.25 rad`) |",
        f"| IMU & Torque Metrics | 50 Hz ZOH, 5.0 Hz LPF IMU, 50 Hz `/nino_drive/diagnostics` ZOH | Identical 50 Hz ZOH (`ImuParityTracker` + `DriveDiagnosticsTracker`) |",
        f"| Metric Policy | 15 objective physical metrics (zero RL reward) | 15 objective physical metrics (zero RL reward) |",
        f"| Q1 Reference Dataset | `{q1_ref_source or 'not loaded'}` | Paired on `(scenario_key, seed)` |",
        "",
        "### Disclosed Architectural Differences",
        "",
        f"1. **Outer Control Loop & Inner Loop Architecture:** NinoAI executes an outer {1.0 / control_dt_s:.0f} Hz (`control_dt_s = {control_dt_s:.2f} s`) speed-scaling policy/governor over an analytical corridor PD follower sending `/cmd_vel` to the 1000 Hz conditional-integrator velocity PI `effort_drive` (`accept_torque = false`), whereas Q1 `DEC_LADRC_SAC` runs 20 Hz Nav2 DWB (`step_seconds = 0.05 s`) plus 1000 Hz Decoupled LADRC with residual wheel torques.",
        "2. **Localization & Cross-Track Metric Source:** Q1 reference baselines evaluate `ct_rmse_cm` / `ct_p95_cm` / `ct_max_cm` from AMCL (`amcl_*_cm`), whereas NinoAI uses `CausalCorridorEstimator` (2D LiDAR corridor + wheel/IMU) for control and logs ground-truth cross-track error (`truth_ct_*_cm`) for strict physical pass auditing.",
        f"3. **Speed-Scale Floor:** NinoAI Q1 configs enforce `envelope.min_alpha = {min_alpha:.2f}`, whereas Q1 `DEC_LADRC_SAC` uses `min_speed_scale = 0.65`.",
        "4. **Training Sample Budget:** NinoAI trains in staged Gazebo rollouts + world-model Dyna/governor calibration (`O(60)` Gazebo episodes) vs `100,000` environment steps for Q1 `DEC_LADRC_SAC`.",
        "",
        "## 2. In-Distribution 3-Map Summary (`ALL_IN_DIST`: ID1-ID3)",
        "",
        _render_15_metric_table(summary.get("ALL_IN_DIST", {}), controllers),
        "",
        "![In-Distribution Comparison](q1_ninoai_indist_comparison.png)",
        "",
        _render_stat_test_tables(stat_rows, "ALL_IN_DIST", ctrl_label_map),
        "",
        "## 3. Zero-Shot OOD Summary (`ALL_OOD`: S1-S3, S4 Excluded)",
        "",
        _render_15_metric_table(summary.get("ALL_OOD", {}), controllers),
        "",
        "![OOD S1-S3 Comparison](q1_ninoai_ood_comparison.png)",
        "",
        _render_stat_test_tables(stat_rows, "ALL_OOD", ctrl_label_map),
        "",
        "## 4. Per-Scenario 15-Metric Breakdown (All 6 Scenarios)",
        "",
    ]

    for sc in (*in_dist_scenarios, *ood_scenarios):
        lines.append(f"### {sc.title}")
        lines.append("")
        lines.append(
            _render_15_metric_table(
                summary.get("by_scenario", {}).get(sc.scenario_key, {}),
                controllers,
            )
        )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_q1_benchmark_artifacts(
    nino_episodes: Sequence[Mapping[str, Any]],
    out_dir: Path,
    *,
    arms: Sequence[str],
    arm_label_prefix: str = "",
    ref_episodes: Sequence[Mapping[str, Any]] = (),
    cfg: NinoAIExperimentConfig | None = None,
    seeds: int = 10,
    q1_ref_source: str | None = None,
) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    ep_csv = out_dir / "ninoai_q1_episodes.csv"
    _atomic_write_csv(ep_csv, EPISODE_CSV_COLUMNS, nino_episodes)

    present_ref_keys = {str(r["ctrl_key"]) for r in ref_episodes}
    ref_metas = [c for c in Q1_REF_CONTROLLERS if c.key in present_ref_keys]
    nino_metas = [
        Q1ControllerMeta(
            key=format_arm_ctrl_key(arm, arm_label_prefix),
            label=format_arm_label(arm, arm_label_prefix),
            color=NINOAI_ARM_COLORS.get(arm, "#dc2626"),
            is_ninoai=True,
        )
        for arm in arms
    ]
    all_controllers = tuple([*ref_metas, *nino_metas])
    all_episodes = [*ref_episodes, *nino_episodes]

    summary, summary_rows = summarize_q1_episodes(all_episodes, all_controllers, Q1_SCENARIOS)
    sum_csv = out_dir / "ninoai_q1_summary.csv"
    _atomic_write_csv(sum_csv, SUMMARY_CSV_COLUMNS, summary_rows)

    target_arms = [arm for arm in ("B8", "B4") if arm in arms]
    target_keys = [format_arm_ctrl_key(arm, arm_label_prefix) for arm in target_arms]
    baseline_keys = [c.key for c in ref_metas]
    stat_rows = compute_paired_stat_tests(
        all_episodes,
        proposed_keys=target_keys,
        baseline_keys=baseline_keys,
        scenarios=Q1_SCENARIOS,
    )
    stat_csv = out_dir / "ninoai_q1_stat_tests.csv"
    _atomic_write_csv(stat_csv, STAT_TEST_CSV_COLUMNS, stat_rows)

    in_dist_scenarios = tuple(sc for sc in Q1_SCENARIOS if sc.group == "in_distribution")
    ood_scenarios = tuple(sc for sc in Q1_SCENARIOS if sc.group == "ood")

    fig_indist = render_q1_comparison_png(
        out_dir / "q1_ninoai_indist_comparison.png",
        summary["by_scenario"],
        in_dist_scenarios,
        all_controllers,
        f"Q1 Parity In-Distribution Comparison (ID1-ID3, {seeds} seeds/map)",
    )
    fig_ood = render_q1_comparison_png(
        out_dir / "q1_ninoai_ood_comparison.png",
        summary["by_scenario"],
        ood_scenarios,
        all_controllers,
        f"Q1 Parity Zero-Shot OOD Comparison (S1-S3, {seeds} seeds/scenario)",
    )

    md_text = build_q1_markdown_report(
        summary=summary,
        stat_rows=stat_rows,
        controllers=all_controllers,
        scenarios=Q1_SCENARIOS,
        cfg=cfg,
        seeds=seeds,
        q1_ref_source=q1_ref_source,
    )
    report_md = out_dir / "Q1_PARITY_BENCHMARK_REPORT.md"
    _atomic_write_text(report_md, md_text)

    return {
        "episodes_csv": ep_csv,
        "summary_csv": sum_csv,
        "stat_tests_csv": stat_csv,
        "report_md": report_md,
        "fig_indist": fig_indist,
        "fig_ood": fig_ood,
    }


def _episode_metrics_to_q1_row(
    *,
    sc: Q1ScenarioSpec,
    arm: str,
    ctrl_key: str,
    seed: int,
    metrics: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "group": sc.group,
        "scenario_key": sc.scenario_key,
        "world_key": sc.world_key,
        "arm": arm,
        "ctrl_key": ctrl_key,
        "seed": int(seed),
        "outcome": str(metrics.get("outcome", "FAILED")),
        "mission_pass_pct": 100.0 if bool(metrics.get("mission_pass", False)) else 0.0,
        "ct_rmse_cm": _safe_float(metrics.get("truth_ct_rmse_cm", metrics.get("ct_rmse_cm"))),
        "ct_p95_cm": _safe_float(metrics.get("truth_ct_p95_cm", metrics.get("ct_p95_cm"))),
        "ct_max_cm": _safe_float(metrics.get("truth_ct_max_cm", metrics.get("ct_max_cm"))),
        "heading_rmse_deg": _safe_float(metrics.get("heading_rmse_deg")),
        "ay_rms": _safe_float(metrics.get("ay_rms")),
        "az_rms": _safe_float(metrics.get("az_rms")),
        "jerk_rms": _safe_float(metrics.get("jerk_rms")),
        "duration_s": _safe_float(metrics.get("duration_s")),
        "avg_speed_m_s": _safe_float(metrics.get("avg_speed_m_s")),
        "speed_scale_mean": _safe_float(metrics.get("speed_scale_mean")),
        "torque_rms_nm": _safe_float(metrics.get("torque_rms_nm")),
        "torque_l2_energy": _safe_float(metrics.get("torque_l2_energy")),
        "slew_pct": _safe_float(metrics.get("slew_pct")),
        "sat_pct": _safe_float(metrics.get("sat_pct")),
        "steps": int(metrics.get("steps", 0)),
    }


def _load_checkpoint_row(
    ckpt_path: Path,
    *,
    arm: str,
    scenario_key: str,
    seed: int,
    ctrl_key: str,
) -> dict[str, Any] | None:
    if not ckpt_path.is_file():
        return None
    try:
        loaded = json.loads(ckpt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(loaded, dict):
        return None
    if (
        loaded.get("arm") != arm
        or loaded.get("scenario_key") != scenario_key
        or isinstance(loaded.get("seed"), bool)
        or loaded.get("seed") != seed
    ):
        return None
    sc = Q1_SCENARIO_BY_KEY[scenario_key]
    row: dict[str, Any] = {
        "group": sc.group,
        "scenario_key": sc.scenario_key,
        "world_key": sc.world_key,
        "arm": arm,
        "ctrl_key": ctrl_key,
        "seed": int(seed),
        "outcome": str(loaded.get("outcome", "FAILED")),
        "steps": int(loaded.get("steps", 0)),
    }
    for k in Q1_METRIC_KEYS:
        row[k] = _safe_float(loaded.get(k))
    return row


def run_q1_benchmark(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    arms: Sequence[str] = ("B0", "B4", "B8"),
    seeds: int = 10,
    wm_bundle_path: Path | None = None,
    rl_ckpt_path: Path | None = None,
    governor_json_path: Path | None = None,
    q1_ref_csv: Path | None = None,
    allow_missing_ref: bool = False,
    device: str = "cpu",
    env: NinoAIGazeboEnv | None = None,
    resume: bool = True,
    max_attempts: int = 3,
    arm_label_prefix: str = "",
) -> dict[str, Path]:
    if seeds < 1:
        raise ValueError(f"seeds must be >= 1, got {seeds}")
    for arm in arms:
        if arm not in ARM_MODE_MAP:
            raise ValueError(f"Unsupported arm {arm!r}; expected one of {sorted(ARM_MODE_MAP)}")

    ref_path = Path(q1_ref_csv) if q1_ref_csv is not None else default_q1_reference_csv()
    ref_episodes = load_q1_reference_episodes(ref_path, allow_missing=allow_missing_ref)
    ref_source = str(ref_path) if ref_path.is_file() else None

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = out_dir / "checkpoints"
    partial_csv = out_dir / "ninoai_q1_episodes_partial.csv"

    owned_env = env is None
    gz_env = (
        env
        if env is not None
        else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=out_dir / "gz_assets")
    )

    episode_rows: list[dict[str, Any]] = []
    try:
        for arm in arms:
            runtime: NinoAIRuntime | None = None
            ctrl_key = format_arm_ctrl_key(arm, arm_label_prefix)
            for sc in Q1_SCENARIOS:
                for seed in range(1, int(seeds) + 1):
                    ckpt_path = ckpt_dir / f"{arm}__{sc.scenario_key}__s{seed}.json"
                    if resume:
                        resumed = _load_checkpoint_row(
                            ckpt_path,
                            arm=arm,
                            scenario_key=sc.scenario_key,
                            seed=seed,
                            ctrl_key=ctrl_key,
                        )
                        if resumed is not None:
                            episode_rows.append(resumed)
                            continue

                    if runtime is None:
                        runtime = _build_arm_runtime(
                            arm,
                            cfg,
                            wm_bundle_path=wm_bundle_path,
                            rl_ckpt_path=rl_ckpt_path,
                            governor_json_path=governor_json_path,
                            device=device,
                        )

                    m = gz_env.evaluate_episode(
                        runtime,
                        world_key=sc.world_key,
                        seed=seed,
                        session_dir=out_dir / "sessions" / f"{arm}_{sc.scenario_key}_s{seed}",
                        max_attempts=max_attempts,
                    )
                    row = _episode_metrics_to_q1_row(
                        sc=sc,
                        arm=arm,
                        ctrl_key=ctrl_key,
                        seed=seed,
                        metrics=m,
                    )
                    _atomic_write_text(ckpt_path, json.dumps(_json_clean(row), indent=2))
                    episode_rows.append(row)
                    _atomic_write_csv(partial_csv, EPISODE_CSV_COLUMNS, episode_rows)
    finally:
        if owned_env:
            gz_env.close()

    return generate_q1_benchmark_artifacts(
        episode_rows,
        out_dir,
        arms=arms,
        arm_label_prefix=arm_label_prefix,
        ref_episodes=ref_episodes,
        cfg=cfg,
        seeds=int(seeds),
        q1_ref_source=ref_source,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministic Q1-parity 6-scenario benchmark runner and report generator"
    )
    parser.add_argument("--arms", nargs="+", default=["B0", "B4", "B8"], choices=("B0", "B1", "B4", "B8"))
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--config", type=Path, default=DEFAULT_Q1_CONFIG_PATH)
    parser.add_argument("--train-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--wm-bundle", type=Path, default=None)
    parser.add_argument("--rl-ckpt", type=Path, default=None)
    parser.add_argument("--governor-json", type=Path, default=None)
    parser.add_argument("--q1-ref-csv", type=Path, default=None)
    parser.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--arm-label-prefix", type=str, default="")
    parser.add_argument("--allow-missing-ref", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = load_experiment_config(args.config)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    train_dir = Path(args.train_dir).resolve() if args.train_dir is not None else None
    if args.wm_bundle is not None:
        wm_bundle: Path | None = args.wm_bundle
    elif train_dir is not None:
        best_wm = train_dir / "train_rl" / "best_model" / "world_model_bundle.pt"
        wm_bundle = best_wm if best_wm.is_file() else (train_dir / "world_model" / "world_model_bundle.pt")
    else:
        wm_bundle = None
    rl_ckpt = args.rl_ckpt or (train_dir / "train_rl" if train_dir else None)
    gov_json = args.governor_json or (train_dir / "calibrate" / "calibrated_governor.json" if train_dir else None)

    ref_csv = args.q1_ref_csv if args.q1_ref_csv is not None else default_q1_reference_csv()

    if args.report_only:
        ep_csv = out_dir / "ninoai_q1_episodes.csv"
        rows: list[dict[str, Any]] = []
        with ep_csv.open("r", encoding="utf-8", newline="") as f:
            for raw in csv.DictReader(f):
                row: dict[str, Any] = {
                    "group": str(raw["group"]),
                    "scenario_key": str(raw["scenario_key"]),
                    "world_key": str(raw["world_key"]),
                    "arm": str(raw["arm"]),
                    "ctrl_key": str(raw["ctrl_key"]),
                    "seed": int(float(raw["seed"])),
                    "outcome": str(raw["outcome"]),
                    "steps": int(float(raw.get("steps", 0) or 0)),
                }
                for k in Q1_METRIC_KEYS:
                    row[k] = _safe_float(raw.get(k))
                rows.append(row)
        ref_episodes = load_q1_reference_episodes(ref_csv, allow_missing=True)
        generate_q1_benchmark_artifacts(
            rows,
            out_dir,
            arms=args.arms,
            arm_label_prefix=args.arm_label_prefix,
            ref_episodes=ref_episodes,
            cfg=cfg,
            seeds=args.seeds,
            q1_ref_source=str(ref_csv) if ref_csv.is_file() else None,
        )
        return 0

    def _sig_handler(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    run_q1_benchmark(
        cfg,
        out_dir,
        arms=args.arms,
        seeds=args.seeds,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        governor_json_path=gov_json,
        q1_ref_csv=ref_csv,
        allow_missing_ref=args.allow_missing_ref,
        device=args.device,
        resume=not args.no_resume,
        max_attempts=args.max_attempts,
        arm_label_prefix=args.arm_label_prefix,
    )
    return 0


__all__ = [
    "DEFAULT_Q1_CONFIG_PATH",
    "DEFAULT_Q1_REF_CSV",
    "EPISODE_CSV_COLUMNS",
    "LOWER_IS_BETTER",
    "Q1ControllerMeta",
    "Q1ScenarioSpec",
    "Q1_METRIC_KEYS",
    "Q1_REF_CONTROLLERS",
    "Q1_REF_CONTROLLER_KEYS",
    "Q1_SCENARIOS",
    "Q1_SCENARIO_BY_KEY",
    "STAT_TEST_CSV_COLUMNS",
    "STAT_TEST_METRICS",
    "SUMMARY_CSV_COLUMNS",
    "build_q1_markdown_report",
    "compute_paired_stat_tests",
    "default_q1_reference_csv",
    "format_arm_ctrl_key",
    "format_arm_label",
    "generate_q1_benchmark_artifacts",
    "load_q1_reference_episodes",
    "main",
    "render_q1_comparison_png",
    "run_q1_benchmark",
    "summarize_q1_episodes",
]


if __name__ == "__main__":
    raise SystemExit(main())
