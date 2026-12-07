from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import datetime, timezone
import html
import json
import math
import os
from pathlib import Path
import signal
import sys
from typing import Any, Mapping, Sequence

import numpy as np
import torch

from .config_loader import NinoAIExperimentConfig, load_experiment_config
from .contracts import FEATURE_DIM
from .convergence import _atomic_write_text
from .gazebo_env import NinoAIGazeboEnv
from .gazebo_trainer import (
    DEFAULT_CONFIG_PATH,
    _json_clean,
    _resolve_rl_eval_model,
    load_world_model_bundle,
    make_governor_from_preset,
)
from .history import CausalHistoryBuffer, GRUTemporalEncoder
from .learning import RecurrentSAC
from .ood_worlds import (
    ID_WORLD_SPECS,
    OOD_SCENARIO_SPECS,
    TORQUE_RL_ROOT,
    _TORQUE_RL_ROOT_CANDIDATES,
)
from .runtime import ControllerMode, NinoAIRuntime


def _resolve_torque_rl_ref_csv(rel_path: str) -> Path:
    for root in _TORQUE_RL_ROOT_CANDIDATES:
        candidate = root / rel_path
        if candidate.is_file():
            return candidate
    return TORQUE_RL_ROOT / rel_path


DEFAULT_ID_REF_CSV = _resolve_torque_rl_ref_csv(
    "rl_training/runs/eval_ladrc_decoupled_v3_opt1_wc100b115_3maps/tong_hop_3_map.csv"
)
DEFAULT_OOD_REF_CSV = _resolve_torque_rl_ref_csv(
    "rl_training/runs/eval_robustness_ood/robustness_summary.csv"
)

ARM_MODE_MAP: dict[str, ControllerMode] = {
    "B0": ControllerMode.CLASSICAL,
    "B1": ControllerMode.REACTIVE_GOVERNOR,
    "B4": ControllerMode.RECURRENT_SAC,
    "B8": ControllerMode.RMBRL_RG,
}
ARM_DISPLAY_GROUP: dict[str, str] = {
    "B0": "NinoAI-B0",
    "B1": "NinoAI-B1",
    "B4": "NinoAI-B4",
    "B8": "NinoAI-B8",
}

REF_ID_GROUPS: tuple[tuple[str, str], ...] = (
    ("PID", "PID (torque-rl2)"),
    ("LQR", "LQR (torque-rl2)"),
    ("SMC", "SMC (torque-rl2)"),
    ("ADRC", "Pure LADRC wc30 (torque-rl2)"),
    ("PURE_B115", "Pure LADRC B115 (torque-rl2)"),
    ("OPT1_100K", "Opt1 LADRC+SAC 100K"),
)
REF_OOD_GROUPS: tuple[tuple[str, str], ...] = (
    ("PID", "PID (torque-rl2)"),
    ("LQR", "LQR (torque-rl2)"),
    ("SMC", "SMC (torque-rl2)"),
    ("PURE_B115", "Pure LADRC B115"),
    ("OPT1_100K", "Opt1 LADRC+SAC 100K"),
)

SUMMARY_METRICS: tuple[str, ...] = (
    "mission_pass_pct",
    "truth_ct_rmse_cm",
    "truth_ct_max_cm",
    "est_ct_rmse_cm",
    "heading_rmse_deg",
    "ay_rms",
    "ay_peak",
    "az_rms",
    "az_peak",
    "jerk_rms",
    "roll_rate_rms",
    "pitch_rate_rms",
    "duration_s",
    "avg_speed_m_s",
    "speed_scale_mean",
    "requested_alpha_mean",
    "governor_intervened_pct",
    "safety_hold_pct",
    "ep_reward",
    "progress_m",
)

EPISODE_CSV_COLUMNS: tuple[str, ...] = (
    "scope",
    "split",
    "arm",
    "group",
    "seed",
    "outcome",
    "mission_pass",
    "mission_pass_pct",
    "infeasibility_stop",
    "progress_m",
    "duration_s",
    "steps",
    "avg_speed_m_s",
    "speed_scale_mean",
    "requested_alpha_mean",
    "governor_intervened_pct",
    "safety_hold_pct",
    "truth_ct_rmse_cm",
    "truth_ct_max_cm",
    "est_ct_rmse_cm",
    "heading_rmse_deg",
    "ay_rms",
    "ay_peak",
    "az_rms",
    "az_peak",
    "jerk_rms",
    "roll_rate_rms",
    "pitch_rate_rms",
    "ep_reward",
)


def _parse_summary_csv(path: Path) -> dict[str, dict[str, dict[str, dict[str, float]]]]:
    if not path.is_file():
        raise FileNotFoundError(f"Reference summary CSV not found: {path}")
    parsed: dict[str, dict[str, dict[str, dict[str, float]]]] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        required = {"scope", "group", "metric", "mean", "std", "median", "max", "n"}
        if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"CSV {path} missing required columns {sorted(required)}")
        for row in reader:
            scope = str(row["scope"]).strip()
            group = str(row["group"]).strip()
            metric = str(row["metric"]).strip()
            parsed.setdefault(scope, {}).setdefault(group, {})[metric] = {
                "mean": float(row["mean"]),
                "std": float(row["std"]),
                "median": float(row["median"]),
                "max": float(row["max"]),
                "n": float(row["n"]),
            }
    return parsed


def load_torque_rl_reference(
    *,
    id_csv_path: str | Path = DEFAULT_ID_REF_CSV,
    ood_csv_path: str | Path = DEFAULT_OOD_REF_CSV,
    extra_200k_csv_path: str | Path | None = None,
    allow_missing: bool = False,
) -> dict[str, Any]:
    id_p = Path(id_csv_path)
    ood_p = Path(ood_csv_path)

    id_data: dict[str, Any] = {}
    ood_data: dict[str, Any] = {}
    if id_p.is_file():
        id_data = _parse_summary_csv(id_p)
    elif not allow_missing:
        raise FileNotFoundError(f"torque-add_rl_2 ID summary CSV not found: {id_p}")

    if ood_p.is_file():
        ood_data = _parse_summary_csv(ood_p)
    elif not allow_missing:
        raise FileNotFoundError(f"torque-add_rl_2 OOD summary CSV not found: {ood_p}")

    extra_200k: dict[str, Any] = {}
    extra_p = Path(extra_200k_csv_path) if extra_200k_csv_path is not None else None
    if extra_p is not None and extra_p.is_file():
        extra_200k = _parse_summary_csv(extra_p)

    return {
        "id_3map": id_data,
        "ood": ood_data,
        "extra_200k": extra_200k,
        "sources": {
            "id_csv": str(id_p) if id_p.is_file() else None,
            "ood_csv": str(ood_p) if ood_p.is_file() else None,
            "extra_200k_csv": str(extra_p) if (extra_p is not None and extra_p.is_file()) else None,
        },
    }


def _build_arm_runtime(
    arm: str,
    cfg: NinoAIExperimentConfig,
    *,
    wm_bundle_path: Path | None,
    rl_ckpt_path: Path | None,
    governor_json_path: Path | None,
    device: str,
) -> NinoAIRuntime:
    mode = ARM_MODE_MAP[arm]
    hist = CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len)
    if mode in (ControllerMode.CLASSICAL, ControllerMode.REACTIVE_GOVERNOR):
        enc = GRUTemporalEncoder(
            feature_dim=FEATURE_DIM,
            hidden_dim=cfg.training.encoder_hidden_dim,
            latent_dim=cfg.training.encoder_latent_dim,
        )
        return NinoAIRuntime(
            envelope=cfg.envelope,
            mode=mode,
            history_buffer=hist,
            temporal_encoder=enc,
        )

    if rl_ckpt_path is None:
        raise FileNotFoundError(f"Arm {arm} requires trained RL checkpoint")

    model_pt, paired_wm = _resolve_rl_eval_model(rl_ckpt_path)
    resolved_wm = wm_bundle_path if wm_bundle_path is not None else paired_wm
    if resolved_wm is None or not resolved_wm.is_file():
        raise FileNotFoundError(f"Arm {arm} requires world_model_bundle.pt, missing: {resolved_wm}")

    encoder, world_model, _, _, _ = load_world_model_bundle(
        resolved_wm,
        expected_contract_sha256=cfg.contract["sha256"],
        device=device,
    )
    sac = RecurrentSAC.load_checkpoint(model_pt, cfg.contract["sha256"], device=device)

    preset = None
    if governor_json_path is not None and governor_json_path.is_file():
        preset = json.loads(governor_json_path.read_text(encoding="utf-8")).get("winner")
    gov = make_governor_from_preset(world_model, cfg.envelope, cfg.governor, preset)

    return NinoAIRuntime(
        envelope=cfg.envelope,
        mode=mode,
        history_buffer=hist,
        temporal_encoder=encoder,
        world_model=world_model if mode == ControllerMode.RMBRL_RG else None,
        governor=gov if mode == ControllerMode.RMBRL_RG else None,
        sac_policy=sac,
    )


def summarize_episode_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        scope = str(row["scope"])
        group = str(row["group"])
        split = str(row["split"])
        buckets.setdefault((scope, group), []).append(row)
        agg_scope = "ALL_3_MAPS" if split == "id" else "ALL_OOD_SCENARIOS"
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


def _summary_rows_to_nested(summary_rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, dict[str, dict[str, float]]]]:
    nested: dict[str, dict[str, dict[str, dict[str, float]]]] = {}
    for row in summary_rows:
        nested.setdefault(str(row["scope"]), {}).setdefault(str(row["group"]), {})[str(row["metric"])] = {
            "mean": float(row["mean"]),
            "std": float(row["std"]),
            "median": float(row["median"]),
            "max": float(row["max"]),
            "n": float(row["n"]),
        }
    return nested


def _atomic_write_csv(path: Path, columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(columns))
            writer.writeheader()
            for r in rows:
                writer.writerow({col: r.get(col, "") for col in columns})
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _get_pyplot() -> Any:
    import matplotlib

    # System .pth files on Ubuntu ROS2 hosts can pre-register dist-packages mpl_toolkits ahead of venv matplotlib.
    venv_mpl_tk = Path(matplotlib.__file__).resolve().parent.parent / "mpl_toolkits"
    if venv_mpl_tk.is_dir() and "mpl_toolkits" in sys.modules:
        tk_path = getattr(sys.modules["mpl_toolkits"], "__path__", None)
        if tk_path is not None and str(venv_mpl_tk) not in tk_path:
            tk_path.insert(0, str(venv_mpl_tk))

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def _plot_id_pareto(
    nino_nested: Mapping[str, Any],
    ref_id: Mapping[str, Any],
    out_path: Path,
) -> Path:
    plt = _get_pyplot()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.0, 5.4), dpi=300)
    scope_ref = ref_id.get("ALL_3_MAPS", {})
    scope_nino = nino_nested.get("ALL_3_MAPS", {})

    ref_pts: list[tuple[str, float, float, float]] = []
    for grp, label in REF_ID_GROUPS:
        g = scope_ref.get(grp)
        if not g:
            continue
        ct = float(g["amcl_rmse_cm"]["mean"])
        az = float(g["az_rms"]["mean"])
        pr = float(g["mission_pass_pct"]["mean"])
        ref_pts.append((label, ct, az, pr))

    nino_pts: list[tuple[str, float, float, float]] = []
    for arm_grp in ("NinoAI-B0", "NinoAI-B1", "NinoAI-B4", "NinoAI-B8"):
        g = scope_nino.get(arm_grp)
        if not g:
            continue
        ct = float(g["truth_ct_rmse_cm"]["mean"])
        az = float(g["az_rms"]["mean"])
        pr = float(g["mission_pass_pct"]["mean"])
        nino_pts.append((arm_grp, ct, az, pr))

    for label, ct, az, pr in ref_pts:
        ax1.scatter(ct, az, s=95, marker="s", color="#3b6e8c", edgecolors="black", linewidths=0.8, zorder=3)
        ax1.annotate(f"{label}\n({pr:.0f}%)", (ct, az), textcoords="offset points", xytext=(6, 4), fontsize=7.5)

    nino_colors = {"NinoAI-B0": "#9e9e9e", "NinoAI-B1": "#e69f00", "NinoAI-B4": "#009e73", "NinoAI-B8": "#d55e00"}
    for label, ct, az, pr in nino_pts:
        ax1.scatter(
            ct,
            az,
            s=125,
            marker="o",
            color=nino_colors.get(label, "#d55e00"),
            edgecolors="black",
            linewidths=0.9,
            zorder=4,
        )
        ax1.annotate(f"{label}\n({pr:.0f}%)", (ct, az), textcoords="offset points", xytext=(6, -12), fontsize=8, fontweight="bold")

    ax1.set_title("ID 3-Map Pareto: Tracking RMSE vs Vertical Vibration", fontsize=10.5, fontweight="bold")
    ax1.set_xlabel("Cross-Track RMSE (cm) [AMCL for torque-rl2, Truth for NinoAI]", fontsize=9)
    ax1.set_ylabel("Vertical Accel RMS az_rms (m/s^2)", fontsize=9)
    ax1.grid(True, linestyle="--", alpha=0.35)

    all_labels = [x[0] for x in ref_pts] + [x[0] for x in nino_pts]
    all_pass = [x[3] for x in ref_pts] + [x[3] for x in nino_pts]
    all_colors = ["#3b6e8c"] * len(ref_pts) + [nino_colors.get(x[0], "#d55e00") for x in nino_pts]
    y_pos = np.arange(len(all_labels))
    ax2.barh(y_pos, all_pass, color=all_colors, edgecolor="black", linewidth=0.6)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(all_labels, fontsize=8)
    ax2.set_xlim(0.0, 108.0)
    ax2.set_xlabel("ALL_3_MAPS Mission Pass (%)", fontsize=9)
    ax2.set_title("ID 3-Map Aggregate Pass Rate", fontsize=10.5, fontweight="bold")
    ax2.grid(True, axis="x", linestyle="--", alpha=0.35)
    for idx, val in enumerate(all_pass):
        ax2.text(val + 1.5, idx, f"{val:.1f}%", va="center", fontsize=7.5)

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300)
    plt.close(fig)
    return out_path


def _plot_ood_comparison(
    nino_nested: Mapping[str, Any],
    ref_ood: Mapping[str, Any],
    out_path: Path,
) -> Path:
    plt = _get_pyplot()
    scenarios = list(OOD_SCENARIO_SPECS.keys())
    groups: list[tuple[str, str, str, str]] = []
    for grp, label in REF_OOD_GROUPS:
        if any(grp in ref_ood.get(sc, {}) for sc in scenarios):
            groups.append(("ref", grp, label, "#4c78a8" if grp != "OPT1_100K" else "#72b7b2"))
    nino_palette = {"NinoAI-B0": "#9e9e9e", "NinoAI-B1": "#e69f00", "NinoAI-B4": "#009e73", "NinoAI-B8": "#d55e00"}
    for arm_grp in ("NinoAI-B0", "NinoAI-B1", "NinoAI-B4", "NinoAI-B8"):
        if any(arm_grp in nino_nested.get(sc, {}) for sc in scenarios):
            groups.append(("nino", arm_grp, arm_grp, nino_palette[arm_grp]))

    fig, axes = plt.subplots(3, 1, figsize=(12.5, 10.5), dpi=300, sharex=True)
    x = np.arange(len(scenarios))
    width = 0.80 / max(1, len(groups))

    specs = (
        ("mission_pass_pct", "mission_pass_pct", "Mission Pass (%)"),
        ("amcl_rmse_cm", "truth_ct_rmse_cm", "Cross-Track RMSE (cm)"),
        ("az_rms", "az_rms", "Vertical Accel az_rms (m/s^2)"),
    )
    for ax, (ref_m, nino_m, ylabel) in zip(axes, specs):
        for g_idx, (kind, key, label, color) in enumerate(groups):
            vals = []
            for sc in scenarios:
                src = ref_ood if kind == "ref" else nino_nested
                metric_name = ref_m if kind == "ref" else nino_m
                val = src.get(sc, {}).get(key, {}).get(metric_name, {}).get("mean", 0.0)
                vals.append(float(val))
            offset = (g_idx - 0.5 * (len(groups) - 1)) * width
            ax.bar(x + offset, vals, width=width, label=label, color=color, edgecolor="black", linewidth=0.4)
        ax.set_ylabel(ylabel, fontsize=9)
        ax.grid(True, axis="y", linestyle="--", alpha=0.35)

    axes[0].set_title("OOD 4-Scenario Robustness Comparison (torque-add_rl_2 vs NinoAI)", fontsize=11, fontweight="bold")
    axes[0].set_ylim(0.0, 110.0)
    axes[0].legend(ncol=min(5, max(1, len(groups))), fontsize=7.5, loc="upper right")
    axes[-1].set_xticks(x)
    axes[-1].set_xticklabels(scenarios, fontsize=8.5)

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300)
    plt.close(fig)
    return out_path


def _plot_training_and_wm(
    wm_metrics: Mapping[str, Any] | None,
    convergence_csv: Path | None,
    out_path: Path,
) -> Path:
    plt = _get_pyplot()
    fig, (ax_wm, ax_rl) = plt.subplots(1, 2, figsize=(13.0, 4.8), dpi=300)

    if wm_metrics:
        labels = ["1-Step RMSE", "H5 RMSE", "1-Step Cov90", "H5 Cov90", "CF Rank Acc"]
        vals = [
            float(wm_metrics.get("val_1step_rmse_eval", wm_metrics.get("val_1step_rmse", 0.0))),
            float(wm_metrics.get("val_multistep_rmse_h5", wm_metrics.get("val_multistep_rmse", 0.0))),
            float(wm_metrics.get("val_1step_coverage_90_eval", wm_metrics.get("val_1step_coverage_90", 0.0))),
            float(wm_metrics.get("val_multistep_coverage_90_h5", wm_metrics.get("val_coverage_90", 0.0))),
            float(wm_metrics.get("counterfactual_ranking_accuracy", 0.0)),
        ]
        colors = ["#4c78a8", "#54a24b", "#f58518", "#e45756", "#b279a2"]
        bars = ax_wm.bar(np.arange(len(labels)), vals, color=colors, edgecolor="black", linewidth=0.6)
        ax_wm.set_xticks(np.arange(len(labels)))
        ax_wm.set_xticklabels(labels, fontsize=8, rotation=15)
        ax_wm.set_title("World Model Validation Diagnostics", fontsize=10.5, fontweight="bold")
        ax_wm.grid(True, axis="y", linestyle="--", alpha=0.35)
        for b, v in zip(bars, vals):
            ax_wm.text(b.get_x() + b.get_width() * 0.5, v + 0.02, f"{v:.3f}", ha="center", va="bottom", fontsize=7.5)
    else:
        ax_wm.text(0.5, 0.5, "World model metrics not supplied", ha="center", va="center", fontsize=9)
        ax_wm.set_title("World Model Validation Diagnostics", fontsize=10.5, fontweight="bold")

    if convergence_csv is not None and convergence_csv.is_file():
        ep_idx: list[int] = []
        ep_rew: list[float] = []
        win_pass: list[float] = []
        with convergence_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                ep_idx.append(int(row["episode_idx"]))
                ep_rew.append(float(row["ep_reward"]))
                wp = row.get("window_pass_rate", "")
                win_pass.append(float(wp) * 100.0 if wp else math.nan)
        if ep_idx:
            ax_rl.plot(ep_idx, ep_rew, marker="o", markersize=3.5, color="#1f77b4", label="Episode Reward")
            ax_rl.set_xlabel("Gazebo Training Episode", fontsize=9)
            ax_rl.set_ylabel("Episode Reward", fontsize=9, color="#1f77b4")
            ax_rl.grid(True, linestyle="--", alpha=0.35)
            ax_rl_r = ax_rl.twinx()
            valid_wp = [(e, w) for e, w in zip(ep_idx, win_pass) if math.isfinite(w)]
            if valid_wp:
                ax_rl_r.plot(
                    [p[0] for p in valid_wp],
                    [p[1] for p in valid_wp],
                    linestyle="--",
                    color="#d55e00",
                    label="Rolling Pass %",
                )
            ax_rl_r.set_ylabel("Window Pass (%)", fontsize=9, color="#d55e00")
            ax_rl_r.set_ylim(-5.0, 108.0)
        else:
            ax_rl.text(0.5, 0.5, "Empty convergence_history.csv", ha="center", va="center", fontsize=9)
    else:
        ax_rl.text(0.5, 0.5, "convergence_history.csv not supplied", ha="center", va="center", fontsize=9)
    ax_rl.set_title("NinoAI Gazebo RL Convergence", fontsize=10.5, fontweight="bold")

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=300)
    plt.close(fig)
    return out_path


def _fmt_stat(bucket: Mapping[str, Any] | None, metric: str, precision: int = 2) -> str:
    if not bucket or metric not in bucket:
        return "N/A"
    m = bucket[metric]
    return f"{m['mean']:.{precision}f} +/- {m['std']:.{precision}f} (n={int(m['n'])})"


def _build_markdown_report(
    *,
    nino_nested: Mapping[str, Any],
    ref: Mapping[str, Any],
    wm_metrics: Mapping[str, Any] | None,
    training_summary: Mapping[str, Any] | None,
    id_seeds: int,
    ood_seeds: int,
) -> str:
    lines: list[str] = [
        "# NinoAI vs `torque-add_rl_2` Fair Head-to-Head Benchmark Report",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "## 1. ID 3-Map Summary (`ALL_3_MAPS`: `long_hall`, `ramp_7cm`, `pothole_2cm`)",
        "",
        "| Group | Source | Pass (%) | CT RMSE (cm) [Est/AMCL] | az_rms (m/s^2) | Avg Speed (m/s) | Speed Scale |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    ref_id = ref.get("id_3map", {})
    for grp, label in REF_ID_GROUPS:
        b = ref_id.get("ALL_3_MAPS", {}).get(grp)
        if b:
            lines.append(
                f"| {label} | torque-add_rl_2 | {_fmt_stat(b, 'mission_pass_pct', 1)} | "
                f"{_fmt_stat(b, 'amcl_rmse_cm', 2)} [AMCL] | {_fmt_stat(b, 'az_rms', 2)} | "
                f"{_fmt_stat(b, 'avg_speed_m_s', 3)} | {_fmt_stat(b, 'speed_scale_mean', 3)} |"
            )
    for arm_grp in ("NinoAI-B0", "NinoAI-B1", "NinoAI-B4", "NinoAI-B8"):
        b = nino_nested.get("ALL_3_MAPS", {}).get(arm_grp)
        if b:
            lines.append(
                f"| {arm_grp} | NinoAI (Gazebo) | {_fmt_stat(b, 'mission_pass_pct', 1)} | "
                f"{_fmt_stat(b, 'truth_ct_rmse_cm', 2)} [Truth] / {_fmt_stat(b, 'est_ct_rmse_cm', 2)} [Est] | "
                f"{_fmt_stat(b, 'az_rms', 2)} | {_fmt_stat(b, 'avg_speed_m_s', 3)} | "
                f"{_fmt_stat(b, 'speed_scale_mean', 3)} |"
            )

    lines.extend(
        [
            "",
            "![ID 3-Map Pareto](fig1_id_3map_pareto.png)",
            "",
            "## 2. OOD 4-Scenario Robustness (`ALL_OOD_SCENARIOS` & Per-Scenario)",
            "",
            "| Scope | Group | Pass (%) | CT RMSE (cm) [AMCL / Truth] | az_rms (m/s^2) | Avg Speed (m/s) |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    ref_ood = ref.get("ood", {})
    for sc in ("ALL_OOD_SCENARIOS", *OOD_SCENARIO_SPECS.keys()):
        for grp, label in REF_OOD_GROUPS:
            b = ref_ood.get(sc, {}).get(grp)
            if b:
                lines.append(
                    f"| {sc} | {label} | {_fmt_stat(b, 'mission_pass_pct', 1)} | "
                    f"{_fmt_stat(b, 'amcl_rmse_cm', 2)} [AMCL] | {_fmt_stat(b, 'az_rms', 2)} | "
                    f"{_fmt_stat(b, 'avg_speed_m_s', 3)} |"
                )
        for arm_grp in ("NinoAI-B0", "NinoAI-B1", "NinoAI-B4", "NinoAI-B8"):
            b = nino_nested.get(sc, {}).get(arm_grp)
            if b:
                lines.append(
                    f"| {sc} | {arm_grp} | {_fmt_stat(b, 'mission_pass_pct', 1)} | "
                    f"{_fmt_stat(b, 'truth_ct_rmse_cm', 2)} [Truth] | {_fmt_stat(b, 'az_rms', 2)} | "
                    f"{_fmt_stat(b, 'avg_speed_m_s', 3)} |"
                )

    lines.extend(
        [
            "",
            "![OOD 4-Scenario Comparison](fig2_ood_4scenario_comparison.png)",
            "",
            "## 3. World Model & Training Convergence",
            "",
            "![NinoAI Training and World Model](fig3_ninoai_training_and_wm.png)",
            "",
        ]
    )
    if wm_metrics:
        lines.append(f"- World Model Validation: `1step_rmse={wm_metrics.get('val_1step_rmse_eval', wm_metrics.get('val_1step_rmse'))}`, `h5_rmse={wm_metrics.get('val_multistep_rmse_h5', wm_metrics.get('val_multistep_rmse'))}`, `cf_rank_acc={wm_metrics.get('counterfactual_ranking_accuracy')}`.")
    if training_summary:
        lines.append(f"- RL Training Budget: `{training_summary.get('total_episodes')} episodes`, `update_steps={training_summary.get('update_steps')}`, `best_step={training_summary.get('best_step')}`.")

    lines.extend(
        [
            "",
            "## 4. Fairness & Confounds Disclosure",
            "",
            "This head-to-head comparison spans two distinct control architectures evaluated under matched Gazebo SDF worlds and goal tolerances (`0.25 m`, `|yaw| <= 0.25 rad`), with the following explicit architectural confounds:",
            "",
            "1. **Low-level Control Interface & Rate:** NinoAI commands `/cmd_vel` at 10 Hz (`control_dt_s=0.10s`) tracked by a 500 Hz wheel-velocity PI loop (`effort_drive_matched_075ms.yaml`, `max_velocity_control_torque=2.0 Nm`), whereas `torque-add_rl_2` (`Pure LADRC`, `Opt1 LADRC+SAC`) runs a 1000 Hz decoupled LADRC inner torque controller with RL torque residuals.",
            "2. **State Estimation & Path Follower:** NinoAI pairs a causal 2D LiDAR-corridor + wheel/IMU estimator (`CausalCorridorEstimator`, hardcoded `hall_half_width_m=2.0`) with an analytical corridor PD follower, and logs both ground-truth (`truth_ct_rmse_cm`) and causal estimated (`est_ct_rmse_cm`) cross-track RMSE; `torque-add_rl_2` uses Nav2 DWB + AMCL (`amcl_rmse_cm`, ~1-2 cm localization floor).",
            "3. **Training Sample Budget & Checkpoint Lineage:** NinoAI evaluates `best_model/model.pt` with its paired snapshot `world_model_bundle.pt` trained from staged real-Gazebo collection + short-horizon online/Dyna updates (`O(20-60)` Gazebo episodes), whereas `Opt1 LADRC+SAC 100K` trains for `100,000` RL steps. Stage-2 validation metrics (`world_model_metrics.json`) report the pre-finetune world model while online finetune metadata is tracked separately (`world_model_finetune_meta.json`).",
            "4. **`min_alpha_floor` Asymmetry:** `NinoAI-B4` uses the envelope floor `min_alpha=0.60`, whereas calibrated `NinoAI-B8` (`conservative` preset) enforces `min_alpha_floor=0.65` in the governor candidate generator.",
            "5. **`mission_pass` & IMU Parity Criteria:** `mission_pass` enforces 2D Euclidean goal arrival (`<= 0.25 m`), terminal heading `|yaw| <= 0.25 rad`, and ~50 Hz ground-truth cross-track excursion `truth_ct_max <= 0.20 m`; IMU metrics use 50 Hz ZOH weighting clipped to the active episode window with a 5 Hz low-pass filter and `0.10 s` jerk derivative gap cap.",
            f"6. **OOD URDF Payload Layout, Seed Counts & Export Scope:** OOD payload scenarios (`S1_payload_heavy_asym`, `S4_combined_extreme`) attach a non-colliding `ood_payload_link` inertial+visual wrapper xacro (`generate_payload_xacro`) to `base_link` so 2D LiDAR rays are never occluded. NinoAI aggregates `{id_seeds}` deterministic seeds per ID map (`3 x {id_seeds} = {3 * id_seeds}`) and `{ood_seeds}` per OOD scenario (`4 x {ood_seeds} = {4 * ood_seeds}`) vs `n=5` (`n=15` ID, `n=20` OOD) in `torque-add_rl_2`. The `.npz` export (`NumpyNinoAIActor`) exports `GRUTemporalEncoder + RecurrentActor` only, excluding `NinoWorldEnsemble` and `PredictiveReferenceGovernor`.",
            "",
        ]
    )
    return "\n".join(lines)


def _markdown_to_html(md_text: str) -> str:
    body_lines: list[str] = []
    in_table = False
    for raw in md_text.splitlines():
        line = raw.rstrip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= {"-", ":"} and c for c in cells):
                continue
            if not in_table:
                body_lines.append("<table>")
                tag = "th"
                in_table = True
            else:
                tag = "td"
            row_html = "".join(f"<{tag}>{html.escape(c)}</{tag}>" for c in cells)
            body_lines.append(f"<tr>{row_html}</tr>")
            continue
        if in_table:
            body_lines.append("</table>")
            in_table = False
        if line.startswith("# "):
            body_lines.append(f"<h1>{html.escape(line[2:])}</h1>")
        elif line.startswith("## "):
            body_lines.append(f"<h2>{html.escape(line[3:])}</h2>")
        elif line.startswith("![") and "](" in line and line.endswith(")"):
            alt = line[2 : line.index("](")]
            src = line[line.index("](") + 2 : -1]
            body_lines.append(f'<p><img src="{html.escape(src)}" alt="{html.escape(alt)}" style="max-width:100%;"/></p>')
        elif line:
            body_lines.append(f"<p>{html.escape(line)}</p>")
    if in_table:
        body_lines.append("</table>")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
        "<title>NinoAI Fair Benchmark Report</title>"
        "<style>body{font-family:sans-serif;max-width:1100px;margin:2rem auto;line-height:1.5;}"
        "table{border-collapse:collapse;width:100%;margin:1rem 0;font-size:0.9rem;}"
        "th,td{border:1px solid #ccc;padding:6px 8px;text-align:left;}th{background:#f4f4f4;}</style>"
        "</head><body>\n"
        + "\n".join(body_lines)
        + "\n</body></html>\n"
    )


def generate_benchmark_artifacts(
    episode_rows: Sequence[Mapping[str, Any]],
    out_dir: Path,
    *,
    ref: Mapping[str, Any],
    wm_metrics: Mapping[str, Any] | None = None,
    training_summary: Mapping[str, Any] | None = None,
    convergence_csv: Path | None = None,
    id_seeds: int = 5,
    ood_seeds: int = 5,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ep_csv = out_dir / "ninoai_episodes.csv"
    _atomic_write_csv(ep_csv, EPISODE_CSV_COLUMNS, episode_rows)

    summary_rows = summarize_episode_rows(episode_rows)
    sum_csv = out_dir / "ninoai_summary.csv"
    _atomic_write_csv(
        sum_csv,
        ("scope", "group", "metric", "mean", "std", "median", "max", "n"),
        summary_rows,
    )

    nino_nested = _summary_rows_to_nested(summary_rows)
    h2h_json = out_dir / "head_to_head_comparison.json"
    _atomic_write_text(
        h2h_json,
        json.dumps(
            _json_clean(
                {
                    "ninoai": nino_nested,
                    "torque_rl_reference": ref,
                    "wm_metrics": wm_metrics,
                    "training_summary": training_summary,
                    "id_seeds": id_seeds,
                    "ood_seeds": ood_seeds,
                }
            ),
            indent=2,
        ),
    )

    fig1 = _plot_id_pareto(nino_nested, ref.get("id_3map", {}), out_dir / "fig1_id_3map_pareto.png")
    fig2 = _plot_ood_comparison(nino_nested, ref.get("ood", {}), out_dir / "fig2_ood_4scenario_comparison.png")
    fig3 = _plot_training_and_wm(wm_metrics, convergence_csv, out_dir / "fig3_ninoai_training_and_wm.png")

    md_text = _build_markdown_report(
        nino_nested=nino_nested,
        ref=ref,
        wm_metrics=wm_metrics,
        training_summary=training_summary,
        id_seeds=id_seeds,
        ood_seeds=ood_seeds,
    )
    md_path = out_dir / "FAIR_BENCHMARK_REPORT.md"
    html_path = out_dir / "fair_benchmark_report.html"
    _atomic_write_text(md_path, md_text)
    _atomic_write_text(html_path, _markdown_to_html(md_text))

    return {
        "episodes_csv": ep_csv,
        "summary_csv": sum_csv,
        "comparison_json": h2h_json,
        "fig1": fig1,
        "fig2": fig2,
        "fig3": fig3,
        "report_md": md_path,
        "report_html": html_path,
    }


def run_fair_benchmark(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    arms: Sequence[str] = ("B0", "B1", "B4", "B8"),
    id_seeds: int = 5,
    ood_seeds: int = 5,
    base_seed: int = 100,
    wm_bundle_path: Path | None = None,
    rl_ckpt_path: Path | None = None,
    governor_json_path: Path | None = None,
    convergence_csv: Path | None = None,
    wm_metrics: Mapping[str, Any] | None = None,
    training_summary: Mapping[str, Any] | None = None,
    id_ref_csv: Path = DEFAULT_ID_REF_CSV,
    ood_ref_csv: Path = DEFAULT_OOD_REF_CSV,
    extra_200k_csv: Path | None = None,
    allow_missing_ref: bool = False,
    device: str = "cpu",
    env: NinoAIGazeboEnv | None = None,
    resume: bool = True,
    max_attempts: int = 3,
) -> dict[str, Path]:
    ref = load_torque_rl_reference(
        id_csv_path=id_ref_csv,
        ood_csv_path=ood_ref_csv,
        extra_200k_csv_path=extra_200k_csv,
        allow_missing=allow_missing_ref,
    )

    owned_env = env is None
    gz_env = env if env is not None else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=out_dir / "gz_assets")
    ckpt_dir = out_dir / "checkpoints"
    partial_csv = out_dir / "ninoai_episodes_partial.csv"
    episode_rows: list[dict[str, Any]] = []

    try:
        for arm in arms:
            runtime: NinoAIRuntime | None = None
            group = ARM_DISPLAY_GROUP[arm]
            for split_name, world_keys, n_seeds in (
                ("id", tuple(ID_WORLD_SPECS.keys()), id_seeds),
                ("ood", tuple(OOD_SCENARIO_SPECS.keys()), ood_seeds),
            ):
                for w_key in world_keys:
                    for s_idx in range(int(n_seeds)):
                        ep_seed = base_seed + s_idx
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
                            world_key=w_key,
                            seed=ep_seed,
                            session_dir=out_dir / "sessions" / f"{arm}_{w_key}_s{ep_seed}",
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
                        _atomic_write_text(ckpt_path, json.dumps(_json_clean(row), indent=2))
                        episode_rows.append(row)
                        _atomic_write_csv(partial_csv, EPISODE_CSV_COLUMNS, episode_rows)
    finally:
        if owned_env:
            gz_env.close()

    return generate_benchmark_artifacts(
        episode_rows,
        out_dir,
        ref=ref,
        wm_metrics=wm_metrics,
        training_summary=training_summary,
        convergence_csv=convergence_csv,
        id_seeds=id_seeds,
        ood_seeds=ood_seeds,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fair head-to-head Gazebo benchmark and report suite")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--train-dir", type=Path, default=None)
    parser.add_argument("--wm-bundle", type=Path, default=None)
    parser.add_argument("--rl-ckpt", type=Path, default=None)
    parser.add_argument("--governor-json", type=Path, default=None)
    parser.add_argument("--arms", nargs="+", default=["B0", "B1", "B4", "B8"], choices=("B0", "B1", "B4", "B8"))
    parser.add_argument("--id-seeds", type=int, default=5)
    parser.add_argument("--ood-seeds", type=int, default=5)
    parser.add_argument("--base-seed", type=int, default=100)
    parser.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    parser.add_argument("--id-ref-csv", type=Path, default=DEFAULT_ID_REF_CSV)
    parser.add_argument("--ood-ref-csv", type=Path, default=DEFAULT_OOD_REF_CSV)
    parser.add_argument("--extra-200k-csv", type=Path, default=None)
    parser.add_argument("--report-only", action="store_true")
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
    conv_csv = train_dir / "train_rl" / "convergence_history.csv" if train_dir else None

    wm_metrics = None
    if train_dir and (train_dir / "world_model" / "world_model_metrics.json").is_file():
        wm_metrics = json.loads((train_dir / "world_model" / "world_model_metrics.json").read_text(encoding="utf-8"))
    train_summary = None
    if train_dir and (train_dir / "train_rl" / "training_summary.json").is_file():
        train_summary = json.loads((train_dir / "train_rl" / "training_summary.json").read_text(encoding="utf-8"))

    if args.report_only:
        ep_csv = out_dir / "ninoai_episodes.csv"
        with ep_csv.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r["mission_pass"] = str(r.get("mission_pass", "")).lower() in ("true", "1")
        ref = load_torque_rl_reference(
            id_csv_path=args.id_ref_csv,
            ood_csv_path=args.ood_ref_csv,
            extra_200k_csv_path=args.extra_200k_csv,
            allow_missing=True,
        )
        generate_benchmark_artifacts(
            rows,
            out_dir,
            ref=ref,
            wm_metrics=wm_metrics,
            training_summary=train_summary,
            convergence_csv=conv_csv,
            id_seeds=args.id_seeds,
            ood_seeds=args.ood_seeds,
        )
        return 0

    def _sig_handler(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    run_fair_benchmark(
        cfg,
        out_dir,
        arms=args.arms,
        id_seeds=args.id_seeds,
        ood_seeds=args.ood_seeds,
        base_seed=args.base_seed,
        wm_bundle_path=wm_bundle,
        rl_ckpt_path=rl_ckpt,
        governor_json_path=gov_json,
        convergence_csv=conv_csv,
        wm_metrics=wm_metrics,
        training_summary=train_summary,
        id_ref_csv=args.id_ref_csv,
        ood_ref_csv=args.ood_ref_csv,
        extra_200k_csv=args.extra_200k_csv,
        device=args.device,
    )
    return 0


__all__ = [
    "ARM_DISPLAY_GROUP",
    "ARM_MODE_MAP",
    "DEFAULT_ID_REF_CSV",
    "DEFAULT_OOD_REF_CSV",
    "EPISODE_CSV_COLUMNS",
    "SUMMARY_METRICS",
    "generate_benchmark_artifacts",
    "load_torque_rl_reference",
    "main",
    "run_fair_benchmark",
    "summarize_episode_rows",
]


if __name__ == "__main__":
    raise SystemExit(main())
