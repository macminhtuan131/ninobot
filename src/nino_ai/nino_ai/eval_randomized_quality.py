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
from .ood_worlds import ID_WORLD_SPECS, OOD_SCENARIO_SPECS
from .randomized_worlds import parse_randomized_world_key
from .runtime import NinoAIRuntime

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

    wm_cf = scorecard.get("wm_counterfactual_ranking_accuracy")
    if wm_cf is not None:
        lines.append(f"World Model Counterfactual Ranking Accuracy: `{wm_cf:.4f}` (gate `>= 0.70`).")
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
        *HELD_OUT_RANDOMIZED_WORLDS,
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
    return "\n".join(lines)


def evaluate_quality_gates(
    episode_rows: Sequence[Mapping[str, Any]],
    *,
    wm_metrics: Mapping[str, Any] | None = None,
    target_arms: Sequence[str] = ("B4", "B8"),
    out_dir: Path | str | None = None,
) -> dict[str, Any]:
    summary_rows = summarize_quality_rows(episode_rows)
    nested = _summary_rows_to_nested(summary_rows)

    b0_group = ARM_DISPLAY_GROUP["B0"]
    b0_id_pass = _get_mean(nested, "ALL_3_MAPS", b0_group, "mission_pass_pct")
    b0_id_ct = _get_mean(nested, "ALL_3_MAPS", b0_group, "truth_ct_rmse_cm")
    b0_id_az = _get_mean(nested, "ALL_3_MAPS", b0_group, "az_rms")

    wm_cf_acc: float | None = None
    if wm_metrics is not None:
        raw_cf = wm_metrics.get("counterfactual_ranking_accuracy")
        wm_cf_acc = float(raw_cf) if raw_cf is not None and math.isfinite(float(raw_cf)) else 0.0

    present_groups = {str(r["group"]) for r in episode_rows}
    evaluated_arms = [
        arm for arm in target_arms if ARM_DISPLAY_GROUP.get(arm, arm) in present_groups
    ]
    if not evaluated_arms:
        evaluated_arms = list(target_arms)

    arms_out: dict[str, Any] = {}
    for arm in evaluated_arms:
        group = ARM_DISPLAY_GROUP.get(arm, arm)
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

    scorecard: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tune_randomized_worlds": list(TUNE_RANDOMIZED_WORLDS),
        "held_out_randomized_worlds": list(HELD_OUT_RANDOMIZED_WORLDS),
        "b0_reference": {
            "id_pass_pct": b0_id_pass,
            "id_ct_rmse_cm": b0_id_ct,
            "id_az_rms": b0_id_az,
        },
        "wm_counterfactual_ranking_accuracy": wm_cf_acc,
        "arms": arms_out,
        "overall_passed": bool(arms_out) and all(item["all_passed"] for item in arms_out.values()),
        "summary": nested,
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

    try:
        for arm in arms:
            runtime: NinoAIRuntime | None = None
            group = ARM_DISPLAY_GROUP[arm]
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
                for w_key in HELD_OUT_RANDOMIZED_WORLDS:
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
                _atomic_write_text(ckpt_path, json.dumps(_json_clean(row), indent=2))
                episode_rows.append(row)
                _atomic_write_csv(partial_csv, EPISODE_CSV_COLUMNS, episode_rows)
    finally:
        if owned_env:
            gz_env.close()

    target_arms = tuple(a for a in ("B1", "B4", "B8") if a in arms)
    return evaluate_quality_gates(
        episode_rows,
        wm_metrics=wm_metrics,
        target_arms=target_arms or tuple(arms) or ("B4", "B8"),
        out_dir=out_path,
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
    parser.add_argument("--arms", nargs="+", default=["B0", "B4", "B8"], choices=("B0", "B1", "B4", "B8"))
    parser.add_argument("--id-seeds", type=int, default=3)
    parser.add_argument("--ood-seeds", type=int, default=3)
    parser.add_argument("--tune-seeds", type=int, default=1)
    parser.add_argument("--eval-split", default="all", choices=_VALID_EVAL_SPLITS)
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
    "QUALITY_GATE_NAMES",
    "TUNE_RANDOMIZED_WORLDS",
    "evaluate_quality_gates",
    "main",
    "run_randomized_quality_eval",
    "summarize_quality_rows",
]


if __name__ == "__main__":
    raise SystemExit(main())
