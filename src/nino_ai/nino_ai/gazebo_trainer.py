from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sys
from time import perf_counter
from typing import Any, Callable, ClassVar, Mapping, Sequence

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from .config_loader import NinoAIExperimentConfig, load_experiment_config
from .contracts import (
    FEATURE_DIM,
    PRED_STATE_DIM,
    OperatingEnvelope,
    ReplayTransition,
    SensorSnapshot,
    apply_yaw_residual,
    contract_identity,
    is_finite_number,
)
from .convergence import BestConvergenceTracker, _atomic_write_text
from .export_npz import NumpyNinoAIActor, export_ninoai_actor_npz
from .gazebo_env import NinoAIGazeboEnv
from .governor import CandidateGenerator, GovernorConfig, PredictiveReferenceGovernor, ProjectionPreviewAdapter
from .history import CausalHistoryBuffer, GRUTemporalEncoder
from .learning import (
    PIDLagrangianController,
    RecurrentSAC,
    accepted_cmd_to_action,
    accepted_cmd_to_controls_action,
    action_to_alpha,
    action_to_yaw_residual,
    alpha_to_action,
    controls_to_action,
)
from .ood_worlds import ID_WORLD_SPECS
from .randomized_worlds import (
    MIN_ADR_FRICTION_MU,
    PLRLevelBuffer,
    parse_randomized_world_key,
    randomized_world_bucket,
    sample_randomized_layout,
)
from .runtime import ControllerMode, NinoAIRuntime, profile_runtime_latency
from .world_model import (
    CounterfactualPair,
    NinoWorldEnsemble,
    NominalClosedLoopDynamics,
    WorldModelTrajectory,
    _default_trajectory_cost,
    evaluate_counterfactual_accuracy,
    evaluate_multistep_rollout,
    split_trajectories,
    train_world_model,
)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "gazebo_shared_075ms.yaml"
COLLECT_SCHEDULES: tuple[str, ...] = ("B0", "B1", "alpha_055", "alpha_070", "alpha_085", "random_walk")
RANDOMIZED_COLLECT_SCHEDULES: tuple[str, ...] = (
    "B0",
    "B1",
    "alpha_075",
    "alpha_088",
    "alpha_095",
    "random_walk",
)
RANDOMIZED_VAL_WORLDS: tuple[str, ...] = (
    "long_hall",
    "ramp_7cm",
    "pothole_2cm",
    "rand_mixed_medium_s9101",
    "rand_mixed_hard_s9102",
    "rand_cables_hard_s9103",
)


@dataclass(frozen=True)
class TrajectoryArchiveEpisode:
    episode_id: str
    world_key: str
    split: str
    schedule_kind: str
    transitions: tuple[ReplayTransition, ...]
    metrics: Mapping[str, Any]


@dataclass(frozen=True)
class GovernorPreset:
    name: str
    max_cvar_cost: float
    lambda_risk: float
    progress_weight: float
    min_alpha_floor: float
    lambda_action: float | None = None
    lambda_smooth: float | None = None


DEFAULT_GOVERNOR_PRESETS: tuple[GovernorPreset, ...] = (
    GovernorPreset(name="balanced", max_cvar_cost=15.0, lambda_risk=0.40, progress_weight=8.0, min_alpha_floor=0.65),
    GovernorPreset(name="smooth", max_cvar_cost=12.0, lambda_risk=0.70, progress_weight=6.5, min_alpha_floor=0.60),
    GovernorPreset(name="agile", max_cvar_cost=18.0, lambda_risk=0.25, progress_weight=10.0, min_alpha_floor=0.70),
    GovernorPreset(name="conservative", max_cvar_cost=12.0, lambda_risk=0.90, progress_weight=6.0, min_alpha_floor=0.65),
    GovernorPreset(
        name="rl_shield",
        max_cvar_cost=12.0,
        lambda_risk=0.65,
        progress_weight=4.5,
        min_alpha_floor=0.78,
        lambda_action=3.5,
        lambda_smooth=0.85,
    ),
    GovernorPreset(
        name="rl_adaptive",
        max_cvar_cost=14.0,
        lambda_risk=0.50,
        progress_weight=5.5,
        min_alpha_floor=0.80,
        lambda_action=2.5,
        lambda_smooth=0.75,
    ),
)


class FloorBoundedCandidateGenerator(CandidateGenerator):
    def __init__(
        self,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        *,
        horizon: int = 5,
        min_alpha_floor: float = 0.25,
    ) -> None:
        super().__init__(envelope, horizon=horizon)
        self.min_alpha_floor = float(max(envelope.min_alpha, min(envelope.max_alpha, min_alpha_floor)))

    def _clip_alpha(self, value: float) -> float:
        return float(max(self.min_alpha_floor, min(self.envelope.max_alpha, value)))


def make_governor_from_preset(
    world_model: NinoWorldEnsemble,
    envelope: OperatingEnvelope,
    base_cfg: GovernorConfig,
    preset: GovernorPreset | Mapping[str, Any] | None = None,
) -> PredictiveReferenceGovernor:
    if preset is None:
        return PredictiveReferenceGovernor(world_model, envelope=envelope, config=base_cfg)
    if isinstance(preset, Mapping):
        raw_la = preset.get("lambda_action")
        raw_ls = preset.get("lambda_smooth")
        p = GovernorPreset(
            name=str(preset.get("name", "calibrated")),
            max_cvar_cost=float(preset["max_cvar_cost"]),
            lambda_risk=float(preset["lambda_risk"]),
            progress_weight=float(preset["progress_weight"]),
            min_alpha_floor=float(preset["min_alpha_floor"]),
            lambda_action=float(raw_la) if raw_la is not None else None,
            lambda_smooth=float(raw_ls) if raw_ls is not None else None,
        )
    else:
        p = preset
    gov_updates: dict[str, Any] = {
        "max_cvar_cost": p.max_cvar_cost,
        "lambda_risk": p.lambda_risk,
        "progress_weight": p.progress_weight,
    }
    if p.lambda_action is not None:
        gov_updates["lambda_action"] = float(p.lambda_action)
    if p.lambda_smooth is not None:
        gov_updates["lambda_smooth"] = float(p.lambda_smooth)
    gov_cfg = replace(base_cfg, **gov_updates)
    min_alpha_floor = max(float(p.min_alpha_floor), float(envelope.min_alpha))
    cand_gen = FloorBoundedCandidateGenerator(
        envelope,
        horizon=gov_cfg.horizon,
        min_alpha_floor=min_alpha_floor,
    )
    return PredictiveReferenceGovernor(
        world_model,
        envelope=envelope,
        config=gov_cfg,
        candidate_generator=cand_gen,
    )


def _json_clean(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, Mapping):
        return {str(k): _json_clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_clean(v) for v in obj]
    if hasattr(obj, "item") and callable(obj.item):
        return _json_clean(obj.item())
    if hasattr(obj, "tolist") and callable(obj.tolist):
        return _json_clean(obj.tolist())
    return str(obj)


def _atomic_save_npz(path: Path, arrays: Mapping[str, np.ndarray]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("wb") as f:
            np.savez_compressed(f, **arrays)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return path


def _atomic_save_torch(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("wb") as f:
            torch.save(dict(payload), f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return path


def save_trajectory_archive(
    episodes: Sequence[TrajectoryArchiveEpisode],
    npz_path: str | Path,
    *,
    manifest_path: str | Path | None = None,
) -> Path:
    out_npz = Path(npz_path)
    arrays: dict[str, np.ndarray] = {}
    ep_metas: list[dict[str, Any]] = []

    for idx, ep in enumerate(episodes):
        trs = ep.transitions
        if not trs:
            continue
        prefix = f"ep_{idx:05d}"
        arrays[f"{prefix}_features"] = np.stack([t.features for t in trs], axis=0).astype(np.float32)
        arrays[f"{prefix}_pred_state"] = np.stack([t.pred_state for t in trs], axis=0).astype(np.float32)
        arrays[f"{prefix}_next_pred_state"] = np.stack([t.next_pred_state for t in trs], axis=0).astype(np.float32)
        arrays[f"{prefix}_accepted_cmd"] = np.asarray([t.accepted_cmd for t in trs], dtype=np.float32)
        arrays[f"{prefix}_nominal_cmd"] = np.asarray([t.nominal_cmd for t in trs], dtype=np.float32)
        arrays[f"{prefix}_stalled"] = np.asarray([1.0 if t.stalled else 0.0 for t in trs], dtype=np.float32)
        arrays[f"{prefix}_reward"] = np.asarray([t.reward for t in trs], dtype=np.float32)
        arrays[f"{prefix}_terminated"] = np.asarray([1 if t.terminated else 0 for t in trs], dtype=np.uint8)
        arrays[f"{prefix}_truncated"] = np.asarray([1 if t.truncated else 0 for t in trs], dtype=np.uint8)
        arrays[f"{prefix}_requested_alpha"] = np.asarray([t.requested_alpha for t in trs], dtype=np.float32)
        if any(t.requested_yaw_residual_rad_s != 0.0 for t in trs):
            arrays[f"{prefix}_requested_yaw_residual_rad_s"] = np.asarray(
                [t.requested_yaw_residual_rad_s for t in trs], dtype=np.float32
            )
        arrays[f"{prefix}_governor_intervened"] = np.asarray(
            [1 if t.governor_intervened else 0 for t in trs], dtype=np.uint8
        )
        arrays[f"{prefix}_stamp_s"] = np.asarray([t.stamp_s for t in trs], dtype=np.float64)

        has_obs = all(t.obs is not None and t.next_obs is not None for t in trs)
        if has_obs:
            arrays[f"{prefix}_obs"] = np.stack([t.obs for t in trs if t.obs is not None], axis=0).astype(np.float32)
            arrays[f"{prefix}_next_obs"] = np.stack(
                [t.next_obs for t in trs if t.next_obs is not None], axis=0
            ).astype(np.float32)

        has_act = all(t.requested_action is not None and t.accepted_action is not None for t in trs)
        if has_act:
            arrays[f"{prefix}_req_action"] = np.stack(
                [t.requested_action for t in trs if t.requested_action is not None], axis=0
            ).astype(np.float32)
            arrays[f"{prefix}_acc_action"] = np.stack(
                [t.accepted_action for t in trs if t.accepted_action is not None], axis=0
            ).astype(np.float32)

        has_proj = all(t.projection_state is not None for t in trs)
        if has_proj:
            proj_rows = []
            for t in trs:
                ps = t.projection_state or {}
                bw = ps.get("baseline_wheel_m_s", (0.0, 0.0))
                fw = ps.get("final_wheel_m_s", (0.0, 0.0))
                proj_rows.append(
                    [
                        float(bw[0]),
                        float(bw[1]),
                        float(fw[0]),
                        float(fw[1]),
                        1.0 if ps.get("baseline_latched", False) else 0.0,
                        1.0 if ps.get("final_latched", False) else 0.0,
                    ]
                )
            arrays[f"{prefix}_proj_state"] = np.asarray(proj_rows, dtype=np.float32)

        has_priv = all(t.privileged_obs is not None and t.next_privileged_obs is not None for t in trs)
        if has_priv:
            arrays[f"{prefix}_priv_obs"] = np.stack(
                [t.privileged_obs for t in trs if t.privileged_obs is not None], axis=0
            ).astype(np.float32)
            arrays[f"{prefix}_next_priv_obs"] = np.stack(
                [t.next_privileged_obs for t in trs if t.next_privileged_obs is not None], axis=0
            ).astype(np.float32)
        has_costs = any(t.costs != (0.0, 0.0, 0.0) for t in trs)
        if has_costs:
            cost_dim = max(len(t.costs) for t in trs)
            if cost_dim == 3:
                arrays[f"{prefix}_costs"] = np.asarray([t.costs for t in trs], dtype=np.float32)
            else:
                arrays[f"{prefix}_costs"] = np.asarray(
                    [
                        (
                            float(t.costs[0]),
                            float(t.costs[1]),
                            float(t.costs[2]),
                            float(t.costs[3]) if len(t.costs) >= 4 else 0.0,
                        )
                        for t in trs
                    ],
                    dtype=np.float32,
                )

        ep_metas.append(
            {
                "prefix": prefix,
                "episode_id": str(ep.episode_id),
                "world_key": str(ep.world_key),
                "split": str(ep.split),
                "schedule_kind": str(ep.schedule_kind),
                "num_steps": int(len(trs)),
                "has_obs": bool(has_obs),
                "has_act": bool(has_act),
                "has_proj": bool(has_proj),
                "has_priv": bool(has_priv),
                "has_costs": bool(has_costs),
                "metrics": _json_clean(dict(ep.metrics)),
            }
        )

    manifest = {
        "format_version": 1,
        "num_episodes": len(ep_metas),
        "total_steps": sum(m["num_steps"] for m in ep_metas),
        "episodes": ep_metas,
    }
    arrays["manifest_json"] = np.array(json.dumps(manifest, sort_keys=True))
    _atomic_save_npz(out_npz, arrays)
    if manifest_path is not None:
        _atomic_write_text(Path(manifest_path), json.dumps(manifest, indent=2))
    return out_npz


def load_trajectory_archive(npz_path: str | Path) -> list[TrajectoryArchiveEpisode]:
    path = Path(npz_path)
    if not path.is_file():
        raise FileNotFoundError(f"Trajectory archive not found: {path}")

    episodes: list[TrajectoryArchiveEpisode] = []
    with np.load(str(path), allow_pickle=False) as arc:
        manifest = json.loads(str(arc["manifest_json"].item()))
        for meta in manifest["episodes"]:
            p = str(meta["prefix"])
            ep_id = str(meta["episode_id"])
            feats = arc[f"{p}_features"]
            pred_s = arc[f"{p}_pred_state"]
            next_pred_s = arc[f"{p}_next_pred_state"]
            acc_cmd = arc[f"{p}_accepted_cmd"]
            nom_cmd = arc[f"{p}_nominal_cmd"]
            stalled = arc[f"{p}_stalled"]
            reward = arc[f"{p}_reward"]
            terminated = arc[f"{p}_terminated"]
            truncated = arc[f"{p}_truncated"]
            req_alpha = arc[f"{p}_requested_alpha"]
            req_yaw_res = arc[f"{p}_requested_yaw_residual_rad_s"] if f"{p}_requested_yaw_residual_rad_s" in arc else None
            gov_int = arc[f"{p}_governor_intervened"]
            stamps = arc[f"{p}_stamp_s"]
            obs = arc[f"{p}_obs"] if f"{p}_obs" in arc else None
            next_obs = arc[f"{p}_next_obs"] if f"{p}_next_obs" in arc else None
            req_act = arc[f"{p}_req_action"] if f"{p}_req_action" in arc else None
            acc_act = arc[f"{p}_acc_action"] if f"{p}_acc_action" in arc else None
            proj = arc[f"{p}_proj_state"] if f"{p}_proj_state" in arc else None
            priv_obs = arc[f"{p}_priv_obs"] if f"{p}_priv_obs" in arc else None
            next_priv_obs = arc[f"{p}_next_priv_obs"] if f"{p}_next_priv_obs" in arc else None
            costs_arr = arc[f"{p}_costs"] if f"{p}_costs" in arc else None

            trs: list[ReplayTransition] = []
            for t in range(int(feats.shape[0])):
                term_b = bool(terminated[t])
                trunc_b = bool(truncated[t])
                proj_dict = None
                if proj is not None:
                    proj_dict = {
                        "baseline_wheel_m_s": (float(proj[t, 0]), float(proj[t, 1])),
                        "final_wheel_m_s": (float(proj[t, 2]), float(proj[t, 3])),
                        "baseline_latched": bool(proj[t, 4] > 0.5),
                        "final_latched": bool(proj[t, 5] > 0.5),
                    }
                trs.append(
                    ReplayTransition(
                        episode_id=ep_id,
                        step_index=t,
                        stamp_s=float(stamps[t]),
                        features=feats[t],
                        pred_state=pred_s[t],
                        accepted_cmd=(float(acc_cmd[t, 0]), float(acc_cmd[t, 1])),
                        next_pred_state=next_pred_s[t],
                        stalled=bool(stalled[t] > 0.5),
                        reward=float(reward[t]),
                        done=term_b or trunc_b,
                        requested_alpha=float(req_alpha[t]),
                        nominal_cmd=(float(nom_cmd[t, 0]), float(nom_cmd[t, 1])),
                        obs=obs[t] if obs is not None else None,
                        next_obs=next_obs[t] if next_obs is not None else None,
                        requested_action=req_act[t] if req_act is not None else None,
                        accepted_action=acc_act[t] if acc_act is not None else None,
                        governor_intervened=bool(gov_int[t]),
                        projection_state=proj_dict,
                        terminated=term_b,
                        truncated=trunc_b,
                        privileged_obs=priv_obs[t] if priv_obs is not None else None,
                        next_privileged_obs=next_priv_obs[t] if next_priv_obs is not None else None,
                        requested_yaw_residual_rad_s=float(req_yaw_res[t]) if req_yaw_res is not None else 0.0,
                        costs=(
                            tuple(float(costs_arr[t, k]) for k in range(int(costs_arr.shape[1])))
                            if costs_arr is not None
                            else (0.0, 0.0, 0.0)
                        ),
                    )
                )
            episodes.append(
                TrajectoryArchiveEpisode(
                    episode_id=ep_id,
                    world_key=str(meta["world_key"]),
                    split=str(meta["split"]),
                    schedule_kind=str(meta["schedule_kind"]),
                    transitions=tuple(trs),
                    metrics=dict(meta.get("metrics", {})),
                )
            )
    return episodes


def _episode_to_raw_tuple(
    ep: TrajectoryArchiveEpisode,
) -> tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    trs = ep.transitions
    feats = np.stack([t.features for t in trs], axis=0).astype(np.float32)
    states = np.concatenate(
        [trs[0].pred_state[None, :], np.stack([t.next_pred_state for t in trs], axis=0)],
        axis=0,
    ).astype(np.float32)
    cmds = np.asarray([t.accepted_cmd for t in trs], dtype=np.float32)
    stalled = np.asarray([1.0 if t.stalled else 0.0 for t in trs], dtype=np.float32)
    return ep.episode_id, feats, states, cmds, stalled


def _make_alpha_schedule(schedule_kind: str, seed: int, *, min_alpha: float = 0.40):
    if schedule_kind in ("B0", "alpha_100"):
        return lambda _step, _snap: 1.0
    if schedule_kind.startswith("alpha_"):
        suffix = schedule_kind[len("alpha_") :]
        if suffix.isdigit() and len(suffix) in (2, 3):
            val = float(int(suffix)) / 100.0
            if 0.0 < val <= 1.0:
                return lambda _step, _snap, _v=val: _v
    if schedule_kind == "random_walk":
        rng = np.random.default_rng(int(seed))
        if min_alpha >= 0.70:
            levels = (round(min_alpha, 4), 0.78, 0.86, 0.94, 1.0)
        else:
            levels = (0.40, 0.55, 0.70, 0.85, 1.0)
        state = {"alpha": float(rng.choice(levels)), "hold": int(rng.integers(6, 15))}

        def _sched(_step: int, _snap: SensorSnapshot) -> float:
            if state["hold"] <= 0:
                state["alpha"] = float(rng.choice(levels))
                state["hold"] = int(rng.integers(6, 15))
            state["hold"] -= 1
            return state["alpha"]

        return _sched
    raise ValueError(f"Unknown collection schedule_kind: {schedule_kind!r}")


def _make_yaw_residual_schedule(
    schedule_kind: str,
    seed: int,
    *,
    max_yaw_residual_rad_s: float,
    allow_b0: bool = False,
) -> Callable[[int, SensorSnapshot], float] | None:
    if max_yaw_residual_rad_s <= 0.0:
        return None
    if (not allow_b0) and schedule_kind in ("B0", "alpha_100"):
        return None
    rng = np.random.default_rng(int(seed) + 4099)
    phase = float(rng.uniform(0.0, 2.0 * math.pi))
    period_steps = 36.0 if schedule_kind == "random_walk" else 44.0
    amp = (0.50 if schedule_kind == "random_walk" else 0.35) * float(max_yaw_residual_rad_s)

    def _sched(step: int, _snap: SensorSnapshot) -> float:
        return float(amp * math.sin(2.0 * math.pi * float(step) / period_steps + phase))

    return _sched


def _should_excite_yaw_residual(
    split: str,
    schedule_kind: str,
    ep_id: str,
    *,
    train_index: int | None = None,
) -> bool:
    if split != "train":
        return False
    if schedule_kind == "B1":
        return False
    if schedule_kind == "random_walk":
        return True
    m = re.match(r"^collect_tr_(\d+)", str(ep_id))
    if m is not None:
        idx = int(m.group(1))
    elif train_index is not None:
        idx = int(train_index)
    else:
        idx = 0
    cycle = idx // len(RANDOMIZED_COLLECT_SCHEDULES)
    return (cycle % 2) == 1


def _accepts_kwarg(fn: Any, kwarg: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if kwarg in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def build_randomized_collect_plan(
    collect_episodes: int,
    val_episodes_per_world: int,
    *,
    seed: int = 42,
) -> list[tuple[str, str, str, str, int]]:
    train_cycle: tuple[str, ...] = (
        "long_hall",
        "rand_mixed_easy",
        "rand_cables_easy",
        "ramp_7cm",
        "rand_ramp_easy",
        "rand_pothole_easy",
        "pothole_2cm",
        "rand_mixed_medium",
        "rand_cables_medium",
        "rand_ramp_medium",
        "rand_pothole_medium",
        "rand_mixed_hard",
        "rand_cables_hard",
        "rand_mixed_medium",
        "rand_mixed_hard",
    )
    plan: list[tuple[str, str, str, str, int]] = []
    seed_offset = abs(int(seed)) % 500
    for idx in range(int(collect_episodes)):
        template = train_cycle[idx % len(train_cycle)]
        if template.startswith("rand_"):
            world_seed = 1000 + seed_offset + idx
            world_key = f"{template}_s{world_seed}"
        else:
            world_key = template
        sched = RANDOMIZED_COLLECT_SCHEDULES[idx % len(RANDOMIZED_COLLECT_SCHEDULES)]
        ep_id = f"collect_tr_{idx:04d}_{world_key}_{sched}"
        plan.append((ep_id, world_key, "train", sched, seed + idx))

    val_schedules = ("B0", "alpha_075", "random_walk", "B1")
    val_idx = 0
    for world_key in RANDOMIZED_VAL_WORLDS:
        for v_i in range(int(val_episodes_per_world)):
            sched = val_schedules[v_i % len(val_schedules)]
            ep_id = f"collect_val_{val_idx:04d}_{world_key}_{sched}"
            plan.append((ep_id, world_key, "val", sched, seed + 10000 + val_idx))
            val_idx += 1
    return plan


def build_randomized_rl_schedule(total_episodes: int, *, seed: int = 42) -> list[str]:
    n_total = max(0, int(total_episodes))
    if n_total == 0:
        return []
    n_easy = int(round(0.25 * n_total)) if n_total >= 4 else min(1, n_total)
    n_med = int(round(0.40 * n_total)) if n_total >= 4 else max(0, n_total - n_easy)
    n_hard = max(0, n_total - n_easy - n_med)

    easy_pattern: tuple[str, ...] = (
        "rand_cables_easy",
        "rand_ramp_easy",
        "rand_pothole_easy",
        "rand_mixed_easy",
        "long_hall",
        "rand_mixed_easy",
        "ramp_7cm",
        "pothole_2cm",
    )
    med_pattern: tuple[str, ...] = (
        "rand_mixed_medium",
        "rand_cables_medium",
        "rand_mixed_medium",
        "long_hall",
        "rand_mixed_medium",
        "ramp_7cm",
        "rand_cables_medium",
        "pothole_2cm",
        "rand_ramp_medium",
        "rand_pothole_medium",
    )
    hard_pattern: tuple[str, ...] = (
        "rand_mixed_hard",
        "rand_cables_hard",
        "rand_mixed_hard",
        "long_hall",
        "rand_mixed_hard",
        "rand_cables_hard",
        "ramp_7cm",
        "rand_mixed_hard",
        "pothole_2cm",
    )

    seed_base = 2000 + (abs(int(seed)) % 1000)
    schedule: list[str] = []
    ep_counter = 0
    for count, pattern in (
        (n_easy, easy_pattern),
        (n_med, med_pattern),
        (n_hard, hard_pattern),
    ):
        for local_i in range(count):
            template = pattern[local_i % len(pattern)]
            if template.startswith("rand_"):
                schedule.append(f"{template}_s{seed_base + ep_counter}")
            else:
                schedule.append(template)
            ep_counter += 1
    return schedule


@dataclass
class AdaptiveCurriculumState:
    TIERS: ClassVar[tuple[str, ...]] = ("easy", "medium", "hard")
    FAMILY_CYCLE: ClassVar[tuple[str, ...]] = (
        "mixed",
        "cables",
        "ramp",
        "pothole",
        "mixed",
        "cables",
        "ramp",
        "pothole",
    )
    FAMILIES: ClassVar[tuple[str, ...]] = ("mixed", "cables", "ramp", "pothole")
    WINDOW_PER_FAMILY: ClassVar[int] = 3
    FRICTION_EXPANSION_SCHEDULE: ClassVar[tuple[float, ...]] = (0.78, 0.65, 0.55, 0.45)

    seed: int = 42
    tier_index: int = 0
    episode_counter: int = 0
    episodes_in_tier: int = 0
    family_outcomes: dict[str, list[bool]] = field(
        default_factory=lambda: {"mixed": [], "cables": [], "ramp": [], "pothole": []}
    )
    tier_history: list[dict[str, Any]] = field(default_factory=list)
    mastery_gating: bool = False
    plr_replay_prob: float = 0.0
    hard_friction_min_mu: float = 0.78
    sat_cap_pct: float = 25.0
    demote_require_all_families: bool = False
    plr_buffer: PLRLevelBuffer | None = None
    plr_draw_counter: int = 0
    last_choice_source: str = "adr_fresh"

    def __post_init__(self) -> None:
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if type(self.tier_index) is not int or not (0 <= self.tier_index < len(self.TIERS)):
            raise ValueError(f"tier_index must lie in [0, {len(self.TIERS) - 1}]")
        if type(self.episode_counter) is not int or self.episode_counter < 0:
            raise ValueError("episode_counter must be an integer >= 0")
        if type(self.episodes_in_tier) is not int or self.episodes_in_tier < 0:
            raise ValueError("episodes_in_tier must be an integer >= 0")
        if type(self.mastery_gating) is not bool:
            raise ValueError("mastery_gating must be a boolean")
        if isinstance(self.plr_replay_prob, bool) or not is_finite_number(self.plr_replay_prob):
            raise ValueError("plr_replay_prob must be finite")
        self.plr_replay_prob = float(self.plr_replay_prob)
        if not (0.0 <= self.plr_replay_prob <= 1.0):
            raise ValueError("plr_replay_prob must lie in [0.0, 1.0]")
        if isinstance(self.hard_friction_min_mu, bool) or not is_finite_number(self.hard_friction_min_mu):
            raise ValueError("hard_friction_min_mu must be finite")
        self.hard_friction_min_mu = float(self.hard_friction_min_mu)
        if not (MIN_ADR_FRICTION_MU - 1e-6 <= self.hard_friction_min_mu <= 1.05 + 1e-6):
            raise ValueError(f"hard_friction_min_mu must lie in [{MIN_ADR_FRICTION_MU}, 1.05]")
        if isinstance(self.sat_cap_pct, bool) or not is_finite_number(self.sat_cap_pct):
            raise ValueError("sat_cap_pct must be finite")
        self.sat_cap_pct = float(self.sat_cap_pct)
        if not (0.0 < self.sat_cap_pct <= 100.0):
            raise ValueError("sat_cap_pct must lie in (0.0, 100.0]")
        if type(self.demote_require_all_families) is not bool:
            raise ValueError("demote_require_all_families must be a boolean")
        if type(self.plr_draw_counter) is not int or self.plr_draw_counter < 0:
            raise ValueError("plr_draw_counter must be an integer >= 0")
        if self.last_choice_source not in ("adr_fresh", "plr"):
            raise ValueError("last_choice_source must be 'adr_fresh' or 'plr'")
        if self.plr_replay_prob > 0.0 and self.plr_buffer is None:
            self.plr_buffer = PLRLevelBuffer()
        normalized: dict[str, list[bool]] = {}
        for fam in self.FAMILIES:
            vals = self.family_outcomes.get(fam, [])
            normalized[fam] = [bool(v) for v in vals][-self.WINDOW_PER_FAMILY :]
        self.family_outcomes = normalized
        self.tier_history = [dict(item) for item in self.tier_history]

    @property
    def tier(self) -> str:
        return self.TIERS[self.tier_index]

    def _resolve_family(self, world_key: str) -> str:
        parsed = parse_randomized_world_key(world_key)
        if parsed is not None and parsed[0] in self.FAMILIES:
            return parsed[0]
        if world_key in self.FAMILIES:
            return world_key
        key_l = world_key.lower()
        if "mixed" in key_l:
            return "mixed"
        if "ramp" in key_l:
            return "ramp"
        if "pothole" in key_l:
            return "pothole"
        return "cables"

    def next_world_key(self) -> str:
        if self.plr_replay_prob > 0.0:
            step_rng = np.random.default_rng(
                np.random.SeedSequence(
                    [abs(int(self.seed)), int(self.episode_counter), int(self.plr_draw_counter), 7919]
                )
            )
            self.plr_draw_counter += 1
            if (
                self.plr_buffer is not None
                and self.plr_buffer.active_count > 0
                and float(step_rng.random()) < self.plr_replay_prob
            ):
                wk = self.plr_buffer.sample_world_key(step_rng)
                if wk is not None:
                    self.last_choice_source = "plr"
                    return wk
        self.last_choice_source = "adr_fresh"
        family = self.FAMILY_CYCLE[self.episode_counter % len(self.FAMILY_CYCLE)]
        tier = self.TIERS[self.tier_index]
        seed_base = 3000 + (abs(int(self.seed)) % 1000)
        return f"rand_{family}_{tier}_s{seed_base + self.episode_counter}"

    def record_outcome(
        self,
        world_key: str,
        mission_pass: bool,
        *,
        ct_max_cm: float | None = None,
        avg_speed_m_s: float | None = None,
        sat_pct: float | None = None,
        regret_score: float | None = None,
    ) -> dict[str, Any]:
        if self.mastery_gating:
            eff_pass = (
                bool(mission_pass)
                and (ct_max_cm is None or (is_finite_number(ct_max_cm) and float(ct_max_cm) <= 15.0))
                and (avg_speed_m_s is None or (is_finite_number(avg_speed_m_s) and float(avg_speed_m_s) >= 0.55))
                and (sat_pct is None or not is_finite_number(sat_pct) or float(sat_pct) <= float(self.sat_cap_pct))
            )
        else:
            eff_pass = bool(mission_pass)

        if self.plr_replay_prob > 0.0:
            if self.plr_buffer is None:
                self.plr_buffer = PLRLevelBuffer()
            regret_val = (
                max(0.0, float(regret_score))
                if regret_score is not None and is_finite_number(regret_score)
                else (0.0 if eff_pass else 1.0)
            )
            self.plr_buffer.record(world_key, self.episode_counter, regret_val)

        family = self._resolve_family(world_key)
        self.episode_counter += 1
        self.episodes_in_tier += 1
        self.family_outcomes[family] = (self.family_outcomes[family] + [eff_pass])[
            -self.WINDOW_PER_FAMILY :
        ]

        all_vals = [v for fam in self.FAMILIES for v in self.family_outcomes[fam]]
        overall_pass = float(sum(1 for v in all_vals if v)) / float(len(all_vals)) if all_vals else 0.0
        family_rates = {
            fam: float(sum(1 for v in vals if v)) / float(len(vals))
            for fam, vals in self.family_outcomes.items()
            if vals
        }
        worst_group_pass = min(family_rates.values()) if family_rates else 0.0

        prev_tier = self.TIERS[self.tier_index]
        action = "hold"
        all_families_ready = all(len(self.family_outcomes[fam]) >= 2 for fam in self.FAMILIES)
        overall_thresh = 0.85 if self.mastery_gating else 0.80

        if (
            self.tier_index < len(self.TIERS) - 1
            and self.episodes_in_tier >= 8
            and all_families_ready
            and overall_pass >= overall_thresh
            and worst_group_pass >= 0.67
        ):
            self.tier_index += 1
            action = "promote"
            self.tier_history.append(
                {
                    "episode_counter": int(self.episode_counter),
                    "action": action,
                    "from_tier": prev_tier,
                    "to_tier": self.TIERS[self.tier_index],
                    "episodes_in_tier": int(self.episodes_in_tier),
                    "overall_pass": float(overall_pass),
                    "worst_group_pass": float(worst_group_pass),
                }
            )
            self.episodes_in_tier = 0
            self.family_outcomes = {fam: [] for fam in self.FAMILIES}
        elif (
            self.mastery_gating
            and prev_tier == "hard"
            and self.episodes_in_tier >= 8
            and all_families_ready
            and overall_pass >= overall_thresh
            and worst_group_pass >= 0.67
            and self.hard_friction_min_mu > MIN_ADR_FRICTION_MU + 1e-6
        ):
            prev_mu = float(self.hard_friction_min_mu)
            next_mu = max(
                MIN_ADR_FRICTION_MU,
                next((m for m in self.FRICTION_EXPANSION_SCHEDULE if m < prev_mu - 1e-6), MIN_ADR_FRICTION_MU),
            )
            self.hard_friction_min_mu = next_mu
            action = "expand_friction"
            self.tier_history.append(
                {
                    "episode_counter": int(self.episode_counter),
                    "action": action,
                    "from_tier": prev_tier,
                    "to_tier": prev_tier,
                    "from_mu": prev_mu,
                    "to_mu": next_mu,
                    "episodes_in_tier": int(self.episodes_in_tier),
                    "overall_pass": float(overall_pass),
                    "worst_group_pass": float(worst_group_pass),
                }
            )
            self.episodes_in_tier = 0
            self.family_outcomes = {fam: [] for fam in self.FAMILIES}
        elif (
            self.episodes_in_tier >= 8
            and worst_group_pass < 0.50
            and (not self.demote_require_all_families or all_families_ready)
        ):
            if prev_tier == "hard" and self.hard_friction_min_mu < 0.78 - 1e-6:
                prev_mu = float(self.hard_friction_min_mu)
                rev_sched = tuple(reversed(self.FRICTION_EXPANSION_SCHEDULE))
                next_mu = min(0.78, next((m for m in rev_sched if m > prev_mu + 1e-6), 0.78))
                self.hard_friction_min_mu = next_mu
                action = "tighten_friction"
                self.tier_history.append(
                    {
                        "episode_counter": int(self.episode_counter),
                        "action": action,
                        "from_tier": prev_tier,
                        "to_tier": prev_tier,
                        "from_mu": prev_mu,
                        "to_mu": next_mu,
                        "episodes_in_tier": int(self.episodes_in_tier),
                        "overall_pass": float(overall_pass),
                        "worst_group_pass": float(worst_group_pass),
                    }
                )
                self.episodes_in_tier = 0
                self.family_outcomes = {fam: [] for fam in self.FAMILIES}
            elif self.tier_index > 0:
                self.tier_index -= 1
                action = "demote"
                self.tier_history.append(
                    {
                        "episode_counter": int(self.episode_counter),
                        "action": action,
                        "from_tier": prev_tier,
                        "to_tier": self.TIERS[self.tier_index],
                        "episodes_in_tier": int(self.episodes_in_tier),
                        "overall_pass": float(overall_pass),
                        "worst_group_pass": float(worst_group_pass),
                    }
                )
                self.episodes_in_tier = 0
                self.family_outcomes = {fam: [] for fam in self.FAMILIES}

        return {
            "action": action,
            "tier": self.TIERS[self.tier_index],
            "tier_index": int(self.tier_index),
            "episode_counter": int(self.episode_counter),
            "episodes_in_tier": int(self.episodes_in_tier),
            "overall_pass": float(overall_pass),
            "worst_group_pass": float(worst_group_pass),
            "family_pass_rates": {k: float(v) for k, v in family_rates.items()},
            "hard_friction_min_mu": float(self.hard_friction_min_mu),
            "eff_pass": bool(eff_pass),
            "choice_source": self.last_choice_source,
        }

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "seed": int(self.seed),
            "tier_index": int(self.tier_index),
            "tier": self.tier,
            "episode_counter": int(self.episode_counter),
            "episodes_in_tier": int(self.episodes_in_tier),
            "family_outcomes": {fam: list(self.family_outcomes[fam]) for fam in self.FAMILIES},
            "tier_history": [dict(item) for item in self.tier_history],
            "mastery_gating": bool(self.mastery_gating),
            "plr_replay_prob": float(self.plr_replay_prob),
            "hard_friction_min_mu": float(self.hard_friction_min_mu),
            "sat_cap_pct": float(self.sat_cap_pct),
            "demote_require_all_families": bool(self.demote_require_all_families),
            "plr_draw_counter": int(self.plr_draw_counter),
            "last_choice_source": self.last_choice_source,
        }
        if self.plr_buffer is not None:
            payload["plr_buffer"] = self.plr_buffer.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AdaptiveCurriculumState:
        if not isinstance(data, Mapping):
            raise ValueError("AdaptiveCurriculumState payload must be a mapping")
        raw_plr = data.get("plr_buffer")
        plr_buf = PLRLevelBuffer.from_dict(dict(raw_plr)) if isinstance(raw_plr, Mapping) else None
        raw_sat = data.get("sat_cap_pct", 25.0)
        sat_cap_val: Any = 25.0 if raw_sat is None else (raw_sat if isinstance(raw_sat, bool) else float(raw_sat))
        return cls(
            seed=int(data.get("seed", 42)),
            tier_index=int(data.get("tier_index", 0)),
            episode_counter=int(data.get("episode_counter", 0)),
            episodes_in_tier=int(data.get("episodes_in_tier", 0)),
            family_outcomes={
                fam: [bool(v) for v in data.get("family_outcomes", {}).get(fam, [])]
                for fam in cls.FAMILIES
            },
            tier_history=list(data.get("tier_history", [])),
            mastery_gating=bool(data.get("mastery_gating", False)),
            plr_replay_prob=float(data.get("plr_replay_prob", 0.0)),
            hard_friction_min_mu=float(data.get("hard_friction_min_mu", 0.78)),
            sat_cap_pct=sat_cap_val,
            demote_require_all_families=bool(data.get("demote_require_all_families", False)),
            plr_buffer=plr_buf,
            plr_draw_counter=int(data.get("plr_draw_counter", 0)),
            last_choice_source=str(data.get("last_choice_source", "adr_fresh")),
        )

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        _atomic_write_text(target, json.dumps(_json_clean(self.to_dict()), indent=2))
        return target

    @classmethod
    def load(cls, path: str | Path) -> AdaptiveCurriculumState:
        target = Path(path)
        if not target.is_file():
            raise FileNotFoundError(f"Curriculum state file not found: {target}")
        raw = json.loads(target.read_text(encoding="utf-8"))
        return cls.from_dict(raw)


def _resolve_device(requested: str | None) -> torch.device:
    if requested is None or requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dev = torch.device(requested)
    if dev.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested via --device cuda, but torch.cuda.is_available() is False")
    return dev


def stage_collect(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    collect_episodes: int = 18,
    val_episodes_per_world: int = 2,
    seed: int = 42,
    curriculum: str = "static",
    env: NinoAIGazeboEnv | None = None,
) -> Path:
    if curriculum not in ("static", "randomized", "adr"):
        raise ValueError(f"Unknown curriculum {curriculum!r}; expected 'static', 'randomized', or 'adr'")
    collect_dir = out_dir / "collect"
    collect_dir.mkdir(parents=True, exist_ok=True)
    archive_path = collect_dir / "collected_trajectories.npz"
    manifest_path = collect_dir / "collection_manifest.json"

    existing: list[TrajectoryArchiveEpisode] = []
    done_ids: set[str] = set()
    if archive_path.is_file():
        existing = load_trajectory_archive(archive_path)
        done_ids = {ep.episode_id for ep in existing}

    if curriculum in ("randomized", "adr"):
        plan = build_randomized_collect_plan(collect_episodes, val_episodes_per_world, seed=seed)
    else:
        train_worlds = tuple(ID_WORLD_SPECS.keys())
        plan = []
        for idx in range(int(collect_episodes)):
            world_key = train_worlds[idx % len(train_worlds)]
            sched = COLLECT_SCHEDULES[(idx // len(train_worlds)) % len(COLLECT_SCHEDULES)]
            ep_id = f"collect_tr_{idx:04d}_{world_key}_{sched}"
            plan.append((ep_id, world_key, "train", sched, seed + idx))

        val_schedules = ("B0", "alpha_055", "random_walk", "B1")
        val_idx = 0
        for world_key in train_worlds:
            for v_i in range(int(val_episodes_per_world)):
                sched = val_schedules[v_i % len(val_schedules)]
                ep_id = f"collect_val_{val_idx:04d}_{world_key}_{sched}"
                plan.append((ep_id, world_key, "val", sched, seed + 10000 + val_idx))
                val_idx += 1

    owned_env = env is None
    gz_env = env if env is not None else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=collect_dir / "gz_assets")
    episodes = list(existing)
    train_counter = 0
    try:
        for ep_id, world_key, split, sched, ep_seed in plan:
            if split == "train":
                current_train_idx: int | None = train_counter
                train_counter += 1
            else:
                current_train_idx = None
            if ep_id in done_ids:
                continue
            dummy_enc = GRUTemporalEncoder(
                feature_dim=FEATURE_DIM,
                hidden_dim=cfg.training.encoder_hidden_dim,
                latent_dim=cfg.training.encoder_latent_dim,
            )
            if sched == "B1":
                runtime = NinoAIRuntime(
                    envelope=cfg.envelope,
                    mode=ControllerMode.REACTIVE_GOVERNOR,
                    history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
                    temporal_encoder=dummy_enc,
                )
            else:
                excite_yaw = (
                    cfg.sac.action_dim == 2
                    and _should_excite_yaw_residual(split, sched, ep_id, train_index=current_train_idx)
                )
                yaw_sched = (
                    _make_yaw_residual_schedule(
                        sched,
                        ep_seed,
                        max_yaw_residual_rad_s=cfg.envelope.max_yaw_residual_rad_s,
                        allow_b0=True,
                    )
                    if excite_yaw
                    else None
                )
                runtime = NinoAIRuntime(
                    envelope=cfg.envelope,
                    mode=ControllerMode.CLASSICAL,
                    history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
                    temporal_encoder=dummy_enc,
                    alpha_schedule=_make_alpha_schedule(sched, ep_seed, min_alpha=cfg.envelope.min_alpha),
                    yaw_residual_schedule=yaw_sched,
                    action_dim=cfg.sac.action_dim,
                )
            trs, metrics = gz_env.collect_episode(
                runtime,
                world_key=world_key,
                episode_id=ep_id,
                deterministic=(sched != "random_walk"),
                seed=ep_seed,
                session_dir=collect_dir / "sessions" / ep_id,
            )
            if trs:
                episodes.append(
                    TrajectoryArchiveEpisode(
                        episode_id=ep_id,
                        world_key=world_key,
                        split=split,
                        schedule_kind=sched,
                        transitions=tuple(trs),
                        metrics=metrics,
                    )
                )
                done_ids.add(ep_id)
                save_trajectory_archive(episodes, archive_path, manifest_path=manifest_path)
    finally:
        if owned_env:
            gz_env.close()

    if not archive_path.is_file():
        save_trajectory_archive(episodes, archive_path, manifest_path=manifest_path)
    return archive_path


def _train_encoder_device(
    encoder: GRUTemporalEncoder,
    dynamics: NominalClosedLoopDynamics,
    train_raw: Sequence[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
    *,
    epochs: int,
    lr: float = 3e-3,
    seed: int = 0,
) -> None:
    torch.manual_seed(int(seed))
    ref = next(encoder.parameters())
    device = ref.device
    dtype = ref.dtype
    dynamics = dynamics.to(device=device, dtype=dtype)
    aux_head = nn.Sequential(
        nn.Linear(encoder.latent_dim + PRED_STATE_DIM + 2, 64),
        nn.SiLU(),
        nn.Linear(64, PRED_STATE_DIM),
    ).to(device=device, dtype=dtype)
    opt = torch.optim.Adam(list(encoder.parameters()) + list(aux_head.parameters()), lr=lr)

    max_len = max(row[1].shape[0] for row in train_raw)
    n_ep = len(train_raw)
    feats_pad = np.zeros((n_ep, max_len, FEATURE_DIM), dtype=np.float32)
    states_pad = np.zeros((n_ep, max_len, PRED_STATE_DIM), dtype=np.float32)
    next_pad = np.zeros((n_ep, max_len, PRED_STATE_DIM), dtype=np.float32)
    cmds_pad = np.zeros((n_ep, max_len, 2), dtype=np.float32)
    mask_pad = np.zeros((n_ep, max_len, 1), dtype=np.float32)
    for i, (_, f_np, s_np, c_np, _) in enumerate(train_raw):
        t_len = f_np.shape[0]
        feats_pad[i, :t_len] = f_np
        states_pad[i, :t_len] = s_np[:-1]
        next_pad[i, :t_len] = s_np[1:]
        cmds_pad[i, :t_len] = c_np
        mask_pad[i, :t_len, 0] = 1.0

    feats_t = torch.as_tensor(feats_pad, device=device, dtype=dtype)
    states_t = torch.as_tensor(states_pad, device=device, dtype=dtype)
    next_t = torch.as_tensor(next_pad, device=device, dtype=dtype)
    cmds_t = torch.as_tensor(cmds_pad, device=device, dtype=dtype)
    mask_t = torch.as_tensor(mask_pad, device=device, dtype=dtype)
    denom = mask_t.sum().clamp(min=1.0) * PRED_STATE_DIM

    encoder.train()
    aux_head.train()
    for _ in range(epochs):
        projected = encoder.input_proj(feats_t)
        gru_out, _ = encoder.gru(projected)
        z_seq = encoder.out_proj(gru_out)

        nom_next = dynamics(states_t, cmds_t)
        delta = aux_head(torch.cat((z_seq, states_t, cmds_t), dim=-1))
        loss = ((nom_next + delta - next_t).pow(2) * mask_t).sum() / denom

        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(encoder.parameters(), max_norm=5.0)
        opt.step()

    encoder.eval()
    for p in encoder.parameters():
        p.requires_grad_(False)


def _encode_trajectories_device(
    encoder: GRUTemporalEncoder,
    raw_episodes: Sequence[tuple[str, np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
) -> list[WorldModelTrajectory]:
    encoder.eval()
    ref = next(encoder.parameters())
    trajs: list[WorldModelTrajectory] = []
    with torch.no_grad():
        for ep_id, feats_np, states_np, cmds_np, stalled_np in raw_episodes:
            feats_t = torch.as_tensor(feats_np, device=ref.device, dtype=ref.dtype).unsqueeze(0)
            gru_out, _ = encoder.gru(encoder.input_proj(feats_t))
            z_seq = encoder.out_proj(gru_out).squeeze(0).detach().cpu().numpy().astype(np.float32)
            trajs.append(
                WorldModelTrajectory(
                    episode_id=ep_id,
                    latent_z=z_seq,
                    states=states_np,
                    cmds=cmds_np,
                    stalled=stalled_np,
                )
            )
    return trajs


def _build_val_counterfactual_pairs(
    val_episodes: Sequence[TrajectoryArchiveEpisode],
    val_trajs: Sequence[WorldModelTrajectory],
    *,
    horizon: int = 5,
    min_speed_delta: float = 0.08,
    max_pairs: int = 48,
    dt_s: float = 0.10,
    max_spatial_gap_m: float = 0.20,
) -> list[CounterfactualPair]:
    if max_pairs <= 0 or horizon < 1:
        return []
    traj_by_id = {t.episode_id: t for t in val_trajs}
    by_world: dict[str, list[TrajectoryArchiveEpisode]] = {}
    for ep in val_episodes:
        by_world.setdefault(ep.world_key, []).append(ep)

    world_candidates: dict[str, list[CounterfactualPair]] = {}
    for world_key in sorted(by_world):
        eps = by_world[world_key]
        if len(eps) < 2:
            continue
        cands: list[CounterfactualPair] = []
        for i in range(len(eps)):
            for j in range(i + 1, len(eps)):
                ta = traj_by_id.get(eps[i].episode_id)
                tb = traj_by_id.get(eps[j].episode_id)
                if ta is None or tb is None or ta.length < horizon or tb.length < horizon:
                    continue
                xa = np.cumsum(np.maximum(0.0, ta.states[:-1, 0].astype(np.float64)) * float(dt_s))
                xb = np.cumsum(np.maximum(0.0, tb.states[:-1, 0].astype(np.float64)) * float(dt_s))
                for sa in range(0, max(0, ta.length - horizon + 1), horizon):
                    sb = int(np.argmin(np.abs(xb - xa[sa])))
                    if abs(float(xb[sb] - xa[sa])) > float(max_spatial_gap_m) or sb + horizon > tb.length:
                        continue
                    cmd_a = ta.cmds[sa : sa + horizon]
                    cmd_b = tb.cmds[sb : sb + horizon]
                    if abs(float(np.mean(cmd_a[:, 0])) - float(np.mean(cmd_b[:, 0]))) < min_speed_delta:
                        continue
                    cands.append(
                        CounterfactualPair(
                            latent_z=ta.latent_z[sa],
                            init_state=ta.states[sa],
                            cmd_seq_a=cmd_a,
                            cmd_seq_b=cmd_b,
                            gt_states_a=ta.states[sa + 1 : sa + horizon + 1],
                            gt_states_b=tb.states[sb + 1 : sb + horizon + 1],
                            gt_stalled_a=ta.stalled[sa : sa + horizon],
                            gt_stalled_b=tb.stalled[sb : sb + horizon],
                        )
                    )
        if cands:
            world_candidates[world_key] = cands

    paired_worlds = sorted(world_candidates)
    if not paired_worlds:
        return []

    per_world = max(1, max_pairs // len(paired_worlds))
    pairs: list[CounterfactualPair] = []
    remaining: dict[str, list[CounterfactualPair]] = {}

    for wk in paired_worlds:
        cands = world_candidates[wk]
        k = min(per_world, len(cands))
        picked_idx = set(np.round(np.linspace(0, len(cands) - 1, num=k)).astype(int).tolist())
        for idx in sorted(picked_idx):
            if len(pairs) >= max_pairs:
                return pairs
            pairs.append(cands[idx])
        remaining[wk] = [cands[idx] for idx in range(len(cands)) if idx not in picked_idx]

    while len(pairs) < max_pairs:
        progressed = False
        for wk in paired_worlds:
            rem = remaining[wk]
            if not rem:
                continue
            pairs.append(rem.pop(0))
            progressed = True
            if len(pairs) >= max_pairs:
                break
        if not progressed:
            break

    return pairs


def save_world_model_bundle(
    path: str | Path,
    *,
    encoder: GRUTemporalEncoder,
    world_model: NinoWorldEnsemble,
    dynamics: NominalClosedLoopDynamics,
    envelope: OperatingEnvelope,
    contract_sha256: str,
    metrics: Mapping[str, Any],
) -> Path:
    payload = {
        "format_version": 1,
        "contract_sha256": str(contract_sha256),
        "envelope": asdict(envelope),
        "encoder_config": {
            "feature_dim": int(encoder.feature_dim),
            "hidden_dim": int(encoder.hidden_dim),
            "latent_dim": int(encoder.latent_dim),
            "num_layers": int(encoder.num_layers),
        },
        "encoder_state_dict": {k: v.detach().cpu() for k, v in encoder.state_dict().items()},
        "world_model_config": {
            "latent_dim": int(world_model.latent_dim),
            "ensemble_size": int(world_model.ensemble_size),
            "hidden_dim": int(world_model.hidden_dim),
            "log_var_min": float(world_model.log_var_min),
            "log_var_max": float(world_model.log_var_max),
        },
        "world_model_state_dict": {k: v.detach().cpu() for k, v in world_model.state_dict().items()},
        "dynamics_config": {
            "tau_v": float(dynamics.tau_v),
            "tau_w": float(dynamics.tau_w),
            "dt_s": float(dynamics.dt_s),
            "disturbance_decay": float(dynamics.disturbance_decay),
            "load_gain": float(dynamics.load_gain),
        },
        "metrics": _json_clean(dict(metrics)),
    }
    return _atomic_save_torch(Path(path), payload)


def load_world_model_bundle(
    path: str | Path,
    *,
    expected_contract_sha256: str | None = None,
    device: str | torch.device = "cpu",
) -> tuple[GRUTemporalEncoder, NinoWorldEnsemble, NominalClosedLoopDynamics, OperatingEnvelope, dict[str, Any]]:
    payload = torch.load(Path(path), map_location=device, weights_only=True)
    saved_sha = str(payload["contract_sha256"])
    if expected_contract_sha256 is not None and saved_sha != expected_contract_sha256:
        raise ValueError(f"World model contract SHA-256 mismatch: expected {expected_contract_sha256}, got {saved_sha}")
    envelope = OperatingEnvelope(**payload["envelope"])
    dyn_cfg = payload["dynamics_config"]
    dynamics = NominalClosedLoopDynamics(**dyn_cfg).to(device=device)
    enc_cfg = payload["encoder_config"]
    encoder = GRUTemporalEncoder(**enc_cfg).to(device=device)
    encoder.load_state_dict(payload["encoder_state_dict"])
    encoder.eval()
    for p in encoder.parameters():
        p.requires_grad_(False)
    wm_cfg = payload["world_model_config"]
    world_model = NinoWorldEnsemble(dynamics=dynamics, **wm_cfg).to(device=device)
    world_model.load_state_dict(payload["world_model_state_dict"])
    world_model.eval()
    return encoder, world_model, dynamics, envelope, dict(payload.get("metrics", {}))


def _evaluate_mc_counterfactual_ranking_accuracy(
    ensemble: NinoWorldEnsemble,
    paired_rollouts: Sequence[CounterfactualPair],
    *,
    num_mc_samples: int = 32,
    seed: int = 0,
) -> float:
    if not paired_rollouts:
        return 0.0
    correct_sign = 0
    nonzero_gt = 0
    for i, pair in enumerate(paired_rollouts):
        pair_seed = seed + i
        pred_a = ensemble.rollout(
            pair.latent_z,
            pair.init_state,
            pair.cmd_seq_a,
            num_mc_samples=num_mc_samples,
            seed=pair_seed,
        )
        pred_b = ensemble.rollout(
            pair.latent_z,
            pair.init_state,
            pair.cmd_seq_b,
            num_mc_samples=num_mc_samples,
            seed=pair_seed,
        )
        mc_cost_a = float(
            np.mean(
                [
                    _default_trajectory_cost(pred_a.mc_trajectories[m], pred_a.mc_stall_probs[m])
                    for m in range(pred_a.mc_trajectories.shape[0])
                ]
            )
        )
        mc_cost_b = float(
            np.mean(
                [
                    _default_trajectory_cost(pred_b.mc_trajectories[m], pred_b.mc_stall_probs[m])
                    for m in range(pred_b.mc_trajectories.shape[0])
                ]
            )
        )
        p_diff = mc_cost_a - mc_cost_b
        g_diff = _default_trajectory_cost(pair.gt_states_a, pair.gt_stalled_a) - _default_trajectory_cost(
            pair.gt_states_b, pair.gt_stalled_b
        )
        if abs(g_diff) > 1e-12:
            nonzero_gt += 1
            if (p_diff > 0.0 and g_diff > 0.0) or (p_diff < 0.0 and g_diff < 0.0):
                correct_sign += 1
    return float(correct_sign / nonzero_gt) if nonzero_gt > 0 else 0.0


def stage_world_model(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    archive_path: str | Path | None = None,
    wm_epochs: int = 40,
    encoder_epochs: int = 24,
    batch_size: int = 128,
    device: str | torch.device = "cpu",
    seed: int = 42,
) -> Path:
    src_archive = Path(archive_path) if archive_path is not None else (out_dir / "collect" / "collected_trajectories.npz")
    episodes = load_trajectory_archive(src_archive)
    if not episodes:
        raise ValueError(f"No episodes found in trajectory archive: {src_archive}")

    train_eps = [ep for ep in episodes if ep.split == "train"]
    val_eps = [ep for ep in episodes if ep.split == "val"]
    if not train_eps:
        train_eps = list(episodes)
    if not val_eps:
        raw_all = [_episode_to_raw_tuple(ep) for ep in episodes]
        ep_by_id = {ep.episode_id: ep for ep in episodes}
        all_wm_dummy = [
            WorldModelTrajectory(ep_id, np.zeros((f.shape[0], 1), dtype=np.float32), s, c, st)
            for ep_id, f, s, c, st in raw_all
        ]
        tr_dummy, va_dummy, te_dummy = split_trajectories(all_wm_dummy, train_frac=0.75, val_frac=0.25, seed=seed)
        tr_ids = {t.episode_id for t in tr_dummy}
        va_ids = {t.episode_id for t in (va_dummy + te_dummy)}
        if not va_ids:
            va_ids = tr_ids
        train_eps = [ep_by_id[eid] for eid in sorted(tr_ids)]
        val_eps = [ep_by_id[eid] for eid in sorted(va_ids)]

    assert {e.episode_id for e in train_eps}.isdisjoint({e.episode_id for e in val_eps}) or len(episodes) == 1

    dev = torch.device(device)
    disturbance_decay = float(0.65 ** (cfg.envelope.control_dt_s / 0.10))
    dynamics = NominalClosedLoopDynamics(
        tau_v=0.16,
        tau_w=0.15,
        dt_s=cfg.envelope.control_dt_s,
        disturbance_decay=disturbance_decay,
    ).to(dev)
    encoder = GRUTemporalEncoder(
        feature_dim=FEATURE_DIM,
        hidden_dim=cfg.training.encoder_hidden_dim,
        latent_dim=cfg.training.encoder_latent_dim,
    ).to(dev)

    train_raw = [_episode_to_raw_tuple(ep) for ep in train_eps]
    val_raw = [_episode_to_raw_tuple(ep) for ep in val_eps]
    _train_encoder_device(encoder, dynamics, train_raw, epochs=encoder_epochs, lr=3e-3, seed=seed)

    train_trajs = _encode_trajectories_device(encoder, train_raw)
    val_trajs = _encode_trajectories_device(encoder, val_raw)

    world_model = NinoWorldEnsemble(
        latent_dim=cfg.training.encoder_latent_dim,
        ensemble_size=cfg.training.wm_ensemble_size,
        hidden_dim=cfg.training.wm_hidden_dim,
        dynamics=dynamics,
    ).to(dev)

    fit_metrics = train_world_model(
        world_model,
        train_trajs,
        val_trajs,
        epochs=wm_epochs,
        batch_size=batch_size,
        lr=3e-3,
        multistep_horizon=5,
        multistep_weight=0.5,
        seed=seed,
    )
    val_eval = evaluate_multistep_rollout(world_model, val_trajs, horizon=5, num_mc_samples=16, seed=seed)
    pairs = _build_val_counterfactual_pairs(val_eps, val_trajs, horizon=5, dt_s=cfg.envelope.control_dt_s)
    if pairs:
        cf_metrics = evaluate_counterfactual_accuracy(world_model, pairs, num_mc_samples=32, seed=seed)
        cf_mc_ranking_acc = _evaluate_mc_counterfactual_ranking_accuracy(
            world_model,
            pairs,
            num_mc_samples=32,
            seed=seed,
        )
    else:
        cf_metrics = {"spearman_correlation": 0.0, "pairwise_ranking_accuracy": 0.0, "num_pairs": 0.0}
        cf_mc_ranking_acc = 0.0

    metrics = {
        **fit_metrics,
        "val_1step_rmse_eval": val_eval["1step_rmse"],
        "val_multistep_rmse_h5": val_eval["multistep_rmse"],
        "val_1step_coverage_90_eval": val_eval["1step_coverage_90"],
        "val_multistep_coverage_90_h5": val_eval["multistep_coverage_90"],
        "counterfactual_spearman": cf_metrics["spearman_correlation"],
        "counterfactual_ranking_accuracy": cf_metrics["pairwise_ranking_accuracy"],
        "counterfactual_mc_ranking_accuracy": cf_mc_ranking_acc,
        "counterfactual_num_pairs": cf_metrics["num_pairs"],
        "num_train_episodes": len(train_trajs),
        "num_val_episodes": len(val_trajs),
        "device": str(dev),
    }

    wm_dir = out_dir / "world_model"
    wm_dir.mkdir(parents=True, exist_ok=True)
    bundle_path = wm_dir / "world_model_bundle.pt"
    save_world_model_bundle(
        bundle_path,
        encoder=encoder,
        world_model=world_model,
        dynamics=dynamics,
        envelope=cfg.envelope,
        contract_sha256=cfg.contract["sha256"],
        metrics=metrics,
    )
    _atomic_write_text(wm_dir / "world_model_metrics.json", json.dumps(_json_clean(metrics), indent=2))
    return bundle_path


def _reencode_episode_for_sac(
    ep: TrajectoryArchiveEpisode,
    *,
    encoder: GRUTemporalEncoder,
    world_model: NinoWorldEnsemble | None,
    envelope: OperatingEnvelope,
    mode: ControllerMode,
    action_dim: int = 1,
) -> list[ReplayTransition]:
    ref = next(encoder.parameters())
    encoder.eval()
    h = encoder.reset_state(1, device=ref.device, dtype=ref.dtype)
    latents: list[np.ndarray] = []
    with torch.no_grad():
        for tr in ep.transitions:
            ft = torch.as_tensor(
                np.array(tr.features, dtype=np.float32, copy=True),
                device=ref.device,
                dtype=ref.dtype,
            ).unsqueeze(0)
            lat, h = encoder(ft, h)
            latents.append(lat.squeeze(0).detach().cpu().numpy().astype(np.float32))
    if not latents:
        return []

    ws = envelope.wheel_speed_m_s
    obs_list: list[np.ndarray] = []
    for idx, tr in enumerate(ep.transitions):
        lat = latents[idx]
        if world_model is not None and mode == ControllerMode.RMBRL_RG:
            with torch.no_grad():
                means, _, stall_logits = world_model.predict_step(
                    lat[None, :],
                    tr.pred_state[None, :],
                    np.asarray([[tr.nominal_cmd[0], tr.nominal_cmd[1]]], dtype=np.float32),
                )
            ens_mean = means.mean(dim=0)[0]
            epis = float(torch.sqrt(torch.clamp(means.var(dim=0, unbiased=False).sum(), min=0.0)).item())
            stall_p = float(torch.sigmoid(stall_logits).mean().item())
            risk_sum = np.clip(
                np.array(
                    [
                        abs(float(ens_mean[5].item())) / 3.0,
                        math.hypot(float(ens_mean[3].item()), float(ens_mean[4].item())),
                        stall_p,
                        epis / envelope.max_epistemic_uncertainty,
                    ],
                    dtype=np.float32,
                ),
                0.0,
                5.0,
            )
        else:
            risk_sum = np.zeros(4, dtype=np.float32)

        ps = tr.projection_state or {}
        bw = ps.get("baseline_wheel_m_s", (0.0, 0.0))
        fw = ps.get("final_wheel_m_s", (0.0, 0.0))
        proj_feat = np.array(
            [
                float(bw[0]) / ws,
                float(bw[1]) / ws,
                float(fw[0]) / ws,
                float(fw[1]) / ws,
                1.0 if ps.get("baseline_latched", False) else 0.0,
                1.0 if ps.get("final_latched", False) else 0.0,
            ],
            dtype=np.float32,
        )
        nom_norm = np.array(
            [tr.nominal_cmd[0] / envelope.max_forward_m_s, tr.nominal_cmd[1] / envelope.max_yaw_rad_s],
            dtype=np.float32,
        )
        obs_vec = np.clip(np.concatenate((lat, tr.features, nom_norm, risk_sum, proj_feat), axis=0), -5.0, 5.0)
        obs_list.append(obs_vec.astype(np.float32))

    rebuilt: list[ReplayTransition] = []
    for idx, tr in enumerate(ep.transitions):
        nxt_obs = obs_list[idx + 1] if idx + 1 < len(obs_list) else obs_list[idx]
        req_yaw_res = float(tr.requested_yaw_residual_rad_s)
        if req_yaw_res == 0.0 and tr.requested_action is not None and len(tr.requested_action) >= 2:
            req_yaw_res = action_to_yaw_residual(float(tr.requested_action[1]), envelope)
        req_act = controls_to_action(tr.requested_alpha, req_yaw_res, envelope, action_dim=action_dim)
        acc_act = accepted_cmd_to_controls_action(tr.accepted_cmd, tr.nominal_cmd, envelope, action_dim=action_dim)
        if tr.next_privileged_obs is not None:
            nxt_priv = tr.next_privileged_obs
        elif idx + 1 < len(ep.transitions) and ep.transitions[idx + 1].privileged_obs is not None:
            nxt_priv = ep.transitions[idx + 1].privileged_obs
        else:
            nxt_priv = tr.privileged_obs
        rebuilt.append(
            replace(
                tr,
                obs=obs_list[idx],
                next_obs=nxt_obs,
                requested_action=req_act,
                accepted_action=acc_act,
                privileged_obs=tr.privileged_obs,
                next_privileged_obs=nxt_priv,
                requested_yaw_residual_rad_s=req_yaw_res,
            )
        )
    return rebuilt


def _generate_dyna_rollout_episodes(
    seed_episodes: Sequence[TrajectoryArchiveEpisode],
    *,
    encoder: GRUTemporalEncoder,
    world_model: NinoWorldEnsemble,
    envelope: OperatingEnvelope,
    mode: ControllerMode,
    count: int = 8,
    horizon: int = 5,
    seed: int = 42,
    action_dim: int = 1,
) -> list[list[ReplayTransition]]:
    rng = np.random.default_rng(int(seed))
    usable = [ep for ep in seed_episodes if len(ep.transitions) >= 2]
    if not usable:
        return []

    alpha_grid = np.linspace(envelope.min_alpha, envelope.max_alpha, 4)
    yaw_res_grid = (
        np.linspace(-envelope.max_yaw_residual_rad_s, envelope.max_yaw_residual_rad_s, 5)
        if (action_dim == 2 and envelope.max_yaw_residual_rad_s > 0.0)
        else np.array([0.0], dtype=np.float64)
    )

    dyna_eps: list[list[ReplayTransition]] = []
    for d_idx in range(count):
        src_ep = usable[int(rng.integers(0, len(usable)))]
        rebuilt = _reencode_episode_for_sac(
            src_ep,
            encoder=encoder,
            world_model=world_model,
            envelope=envelope,
            mode=mode,
            action_dim=action_dim,
        )
        t0 = int(rng.integers(0, len(rebuilt)))
        anchor = rebuilt[t0]
        raw_ep = _episode_to_raw_tuple(src_ep)
        encoded = _encode_trajectories_device(encoder, [raw_ep])[0]
        z_t = encoded.latent_z[t0]
        cur_state = anchor.pred_state.copy()
        cur_obs = anchor.obs.copy() if anchor.obs is not None else np.zeros(1, dtype=np.float32)
        alpha_val = float(rng.choice(alpha_grid))
        yaw_res_val = float(rng.choice(yaw_res_grid)) if action_dim == 2 else 0.0
        nom_cmd = anchor.nominal_cmd
        ep_id = f"dyna_{d_idx:04d}"
        trs: list[ReplayTransition] = []

        for h_step in range(horizon):
            if d_idx % 2 == 1:
                alpha_val = float(rng.choice(alpha_grid))
                if action_dim == 2:
                    yaw_res_val = float(rng.choice(yaw_res_grid))
            scaled_nom = (float(nom_cmd[0]) * alpha_val, float(nom_cmd[1]))
            cmd = apply_yaw_residual(scaled_nom, yaw_res_val, envelope) if action_dim == 2 else scaled_nom
            pred = world_model.rollout(z_t, cur_state, [cmd], num_mc_samples=16, seed=seed + d_idx * 13 + h_step)
            nxt_state = pred.mean_seq[0]
            stall_b = bool(pred.stall_prob_seq[0] > 0.5)
            # Approximate step reward along forward velocity vs vertical impact & tracking residual.
            v_err = (float(nxt_state[0]) - float(nom_cmd[0])) / 0.12
            az_pen = (float(nxt_state[5]) / 2.0) ** 2
            rew = float(0.4 * nxt_state[0] * envelope.control_dt_s - 0.30 * az_pen * envelope.control_dt_s - 0.15 * v_err * v_err * envelope.control_dt_s)
            req_act = controls_to_action(alpha_val, yaw_res_val, envelope, action_dim=action_dim)
            acc_act = accepted_cmd_to_controls_action(cmd, nom_cmd, envelope, action_dim=action_dim)
            nxt_obs = cur_obs.copy()
            if nxt_obs.shape[0] >= encoder.latent_dim + 1:
                nxt_obs[encoder.latent_dim] = np.clip(float(nxt_state[0]) / 0.40, -5.0, 5.0)
            trs.append(
                ReplayTransition(
                    episode_id=ep_id,
                    step_index=h_step,
                    stamp_s=anchor.stamp_s + h_step * envelope.control_dt_s,
                    features=anchor.features,
                    pred_state=cur_state,
                    accepted_cmd=cmd,
                    next_pred_state=nxt_state,
                    stalled=stall_b,
                    reward=rew,
                    done=(h_step == horizon - 1),
                    requested_alpha=alpha_val,
                    nominal_cmd=nom_cmd,
                    obs=cur_obs,
                    next_obs=nxt_obs,
                    requested_action=req_act,
                    accepted_action=acc_act,
                    governor_intervened=False,
                    terminated=False,
                    truncated=(h_step == horizon - 1),
                    privileged_obs=anchor.privileged_obs,
                    next_privileged_obs=anchor.privileged_obs,
                    requested_yaw_residual_rad_s=yaw_res_val,
                )
            )
            cur_state = nxt_state
            cur_obs = nxt_obs
        if trs:
            dyna_eps.append(trs)
    return dyna_eps


def _resolve_rl_resume_model(resume_path: Path) -> tuple[Path, Path | None]:
    if resume_path.is_file():
        return resume_path, resume_path.parent
    for sub in (
        "latest_checkpoint/model.pt",
        "train_rl/latest_checkpoint/model.pt",
        "best_model/model.pt",
        "train_rl/best_model/model.pt",
        "model.pt",
    ):
        cand = resume_path / sub
        if cand.is_file():
            return cand, cand.parent
    raise FileNotFoundError(f"No model.pt checkpoint found under resume path: {resume_path}")


def _resolve_rl_eval_model(eval_path: Path) -> tuple[Path, Path | None]:
    if eval_path.is_file():
        paired_wm = eval_path.parent / "world_model_bundle.pt"
        return eval_path, (paired_wm if paired_wm.is_file() else None)
    for sub in (
        "best_model/model.pt",
        "train_rl/best_model/model.pt",
        "latest_checkpoint/model.pt",
        "train_rl/latest_checkpoint/model.pt",
        "model.pt",
    ):
        cand = eval_path / sub
        if cand.is_file():
            paired_wm = cand.parent / "world_model_bundle.pt"
            return cand, (paired_wm if paired_wm.is_file() else None)
    raise FileNotFoundError(f"No model.pt checkpoint found under eval path: {eval_path}")


def stage_train_rl(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    wm_bundle_path: str | Path | None = None,
    archive_path: str | Path | None = None,
    resume_dir: str | Path | None = None,
    mode: ControllerMode = ControllerMode.RMBRL_RG,
    total_episodes: int | None = None,
    updates_per_episode: int | None = None,
    updates_per_step: int = 0,
    pretrain_sac: bool = False,
    wm_finetune_every: int = 10,
    curriculum: str = "static",
    device: str | torch.device = "cpu",
    seed: int | None = None,
    env: NinoAIGazeboEnv | None = None,
) -> Path:
    if curriculum not in ("static", "randomized", "adr"):
        raise ValueError(f"Unknown curriculum {curriculum!r}; expected 'static', 'randomized', or 'adr'")
    rl_dir = out_dir / "train_rl"
    rl_dir.mkdir(parents=True, exist_ok=True)
    dev = torch.device(device)
    resolved_seed = cfg.training.seed if seed is None else int(seed)
    ep_target = cfg.training.total_episodes if total_episodes is None else int(total_episodes)
    upd_per_ep = cfg.training.updates_per_episode if updates_per_episode is None else int(updates_per_episode)

    bundle_p = Path(wm_bundle_path) if wm_bundle_path is not None else (out_dir / "world_model" / "world_model_bundle.pt")
    rl_bundle_p = rl_dir / "world_model_bundle.pt"
    latest_dir = rl_dir / "latest_checkpoint"
    resume_target = Path(resume_dir) if resume_dir is not None else (latest_dir if (latest_dir / "model.pt").is_file() else None)
    if resume_target is not None and rl_bundle_p.is_file():
        load_bundle_p = rl_bundle_p
    else:
        load_bundle_p = bundle_p
    encoder, world_model, _, _, wm_bundle_metrics = load_world_model_bundle(
        load_bundle_p,
        expected_contract_sha256=cfg.contract["sha256"],
        device=dev,
    )
    active_bundle_p = (
        bundle_p
        if bundle_p.resolve().is_relative_to(out_dir.resolve())
        else rl_bundle_p
    )
    if active_bundle_p == rl_bundle_p and not rl_bundle_p.is_file():
        active_bundle_p = load_bundle_p

    sac_cfg = replace(cfg.sac, device=str(dev))
    sac = RecurrentSAC(
        sac_cfg,
        contract_sha256=cfg.contract["sha256"],
        envelope=cfg.envelope,
        seed=resolved_seed,
    )

    real_episodes: list[TrajectoryArchiveEpisode] = []
    ep_bucket_map: dict[str, str] = {}
    if resume_target is not None:
        model_pt, ckpt_folder = _resolve_rl_resume_model(resume_target)
        sac = RecurrentSAC.load_checkpoint(
            model_pt,
            cfg.contract["sha256"],
            device=str(dev),
        )
        replay_npz = ckpt_folder / "replay_episodes.npz" if ckpt_folder is not None else None
        if replay_npz is not None and replay_npz.is_file():
            loaded_eps = load_trajectory_archive(replay_npz)
            for ep in loaded_eps:
                if not ep.episode_id.startswith("dyna_"):
                    real_episodes.append(ep)
                    ep_bucket_map[ep.episode_id] = randomized_world_bucket(ep.world_key)
                sac.replay_buffer.add_episode(ep.transitions)

    src_archive = Path(archive_path) if archive_path is not None else (out_dir / "collect" / "collected_trajectories.npz")
    collected_eps: list[TrajectoryArchiveEpisode] = load_trajectory_archive(src_archive) if src_archive.is_file() else []

    if pretrain_sac and sac.update_steps == 0 and collected_eps:
        train_collected = [ep for ep in collected_eps if ep.split == "train"] or collected_eps
        for ep in train_collected:
            rebuilt = _reencode_episode_for_sac(
                ep,
                encoder=encoder,
                world_model=world_model,
                envelope=cfg.envelope,
                mode=mode,
                action_dim=cfg.sac.action_dim,
            )
            if rebuilt:
                sac.replay_buffer.add_episode(rebuilt)
                ep_bucket_map[rebuilt[0].episode_id] = randomized_world_bucket(ep.world_key)
        dyna_eps = _generate_dyna_rollout_episodes(
            train_collected,
            encoder=encoder,
            world_model=world_model,
            envelope=cfg.envelope,
            mode=mode,
            count=min(16, max(4, len(train_collected))),
            horizon=5,
            seed=resolved_seed,
            action_dim=cfg.sac.action_dim,
        )
        for d_trs in dyna_eps:
            sac.replay_buffer.add_episode(d_trs)
        if sac.replay_buffer.num_episodes >= 2:
            for _ in range(max(16, upd_per_ep * 2)):
                sac.update()

    adr_state: AdaptiveCurriculumState | None = None
    adr_state_path = rl_dir / "curriculum_state.json"
    if curriculum == "adr":
        if adr_state_path.is_file():
            adr_state = AdaptiveCurriculumState.load(adr_state_path)
        elif resume_dir is not None and (Path(resume_dir) / "curriculum_state.json").is_file():
            adr_state = AdaptiveCurriculumState.load(Path(resume_dir) / "curriculum_state.json")
        elif resume_dir is not None and (Path(resume_dir).parent / "curriculum_state.json").is_file():
            adr_state = AdaptiveCurriculumState.load(Path(resume_dir).parent / "curriculum_state.json")
        else:
            adr_state = AdaptiveCurriculumState(
                seed=resolved_seed,
                mastery_gating=cfg.training.adr_mastery_gating,
                plr_replay_prob=cfg.training.plr_replay_prob,
                sat_cap_pct=float(cfg.training.feasibility_sat_cap_pct),
                demote_require_all_families=bool(cfg.training.adr_demote_require_all_families),
            )
        # Apply active config feasibility/hysteresis even when resuming from legacy curriculum_state.json.
        adr_state.sat_cap_pct = float(cfg.training.feasibility_sat_cap_pct)
        adr_state.demote_require_all_families = bool(cfg.training.adr_demote_require_all_families)
        rl_schedule: list[str] = []
        tracker_worlds: Sequence[str] = ("rand_cables", "rand_ramp", "rand_pothole", "rand_mixed")
    elif curriculum == "randomized":
        rl_schedule = build_randomized_rl_schedule(ep_target, seed=resolved_seed)
        tracker_worlds = tuple(dict.fromkeys(randomized_world_bucket(w) for w in rl_schedule)) or cfg.gazebo.worlds
    else:
        rl_schedule = [cfg.gazebo.worlds[ep % len(cfg.gazebo.worlds)] for ep in range(ep_target)]
        tracker_worlds = cfg.gazebo.worlds

    lag_state_path = rl_dir / "lagrangian_state.json"
    if lag_state_path.is_file():
        lag_ctrl = PIDLagrangianController.load(lag_state_path, config=cfg.lagrangian)
    elif resume_dir is not None and (Path(resume_dir) / "lagrangian_state.json").is_file():
        lag_ctrl = PIDLagrangianController.load(Path(resume_dir) / "lagrangian_state.json", config=cfg.lagrangian)
    elif resume_dir is not None and (Path(resume_dir).parent / "lagrangian_state.json").is_file():
        lag_ctrl = PIDLagrangianController.load(
            Path(resume_dir).parent / "lagrangian_state.json",
            config=cfg.lagrangian,
        )
    else:
        lag_ctrl = PIDLagrangianController(cfg.lagrangian)

    tracker = BestConvergenceTracker(
        rl_dir,
        worlds=tracker_worlds,
        window_per_world=cfg.training.window_per_world,
        keep_top_k=cfg.training.keep_top_k,
        selection_mode=cfg.training.selection_mode,
        feasibility_v_floor_m_s=cfg.training.feasibility_v_floor_m_s,
        tier_gated=cfg.training.tracker_tier_gated,
    )
    start_ep = tracker.episode_idx
    layouts_jsonl_path = rl_dir / "episode_layouts.jsonl"

    runtime = NinoAIRuntime(
        envelope=cfg.envelope,
        mode=mode,
        history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
        temporal_encoder=encoder,
        world_model=world_model if mode == ControllerMode.RMBRL_RG else None,
        sac_policy=sac,
        governor_config=cfg.governor,
    )

    owned_env = env is None
    gz_env = env if env is not None else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=rl_dir / "gz_assets")
    last_diag: dict[str, float] = {}
    grad_cos_mean: float | None = None
    ep_history: list[dict[str, Any]] = []

    def _save_snapshot_bundle(dst_dir: Path) -> dict[str, Any]:
        sac.save_checkpoint(dst_dir / "model.pt", cfg.contract)
        shutil.copy2(active_bundle_p, dst_dir / "world_model_bundle.pt")
        meta = {
            "mode": mode.value,
            "contract_sha256": cfg.contract["sha256"],
            "update_steps": int(sac.update_steps),
            "episode_idx": int(tracker.episode_idx),
        }
        _atomic_write_text(dst_dir / "runtime_meta.json", json.dumps(meta, indent=2))
        return meta

    try:
        for ep in range(start_ep, ep_target):
            ep_adr_tier_index: int | None = None
            if curriculum == "adr":
                assert adr_state is not None
                ep_adr_tier_index = int(adr_state.tier_index)
                world_key = adr_state.next_world_key()
                world_bucket = randomized_world_bucket(world_key)
            else:
                world_key = rl_schedule[ep]
                world_bucket = randomized_world_bucket(world_key) if curriculum == "randomized" else world_key
            ep_id = f"{mode.value}_ep_{ep:04d}_{world_key}"
            collect_kwargs: dict[str, Any] = {
                "world_key": world_key,
                "episode_id": ep_id,
                "deterministic": False,
                "seed": resolved_seed + ep,
                "session_dir": rl_dir / "sessions" / ep_id,
            }
            ep_mu_min = adr_state.hard_friction_min_mu if (adr_state is not None and adr_state.tier == "hard") else None
            if ep_mu_min is not None and _accepts_kwarg(gz_env.collect_episode, "friction_mu_min"):
                collect_kwargs["friction_mu_min"] = ep_mu_min
            trs, metrics = gz_env.collect_episode(runtime, **collect_kwargs)

            if trs:
                sac.replay_buffer.add_episode(trs)
                ep_bucket_map[ep_id] = world_bucket
                real_episodes.append(
                    TrajectoryArchiveEpisode(
                        episode_id=ep_id,
                        world_key=world_key,
                        split="train",
                        schedule_kind=mode.value,
                        transitions=tuple(trs),
                        metrics=metrics,
                    )
                )

            lag_lambdas = lag_ctrl.lambdas if cfg.lagrangian.enabled else None
            if sac.replay_buffer.num_episodes >= 2:
                n_updates = upd_per_ep + max(0, int(updates_per_step)) * len(trs)
                for _ in range(n_updates):
                    last_diag = sac.update(lagrangian_lambdas=lag_lambdas)

            mean_ct = float(metrics.get("mean_cost_ct", 0.0))
            mean_shock = float(metrics.get("mean_cost_shock", 0.0))
            mean_sat = float(metrics.get("mean_cost_sat", 0.0))
            mean_speed = (
                float(metrics["mean_cost_speed"])
                if metrics.get("mean_cost_speed") is not None
                else (0.0 if cfg.lagrangian.d_speed is not None else None)
            )
            lag_diag = lag_ctrl.update_episode(mean_ct, mean_shock, mean_sat, mean_speed=mean_speed)
            if cfg.lagrangian.enabled:
                lag_ctrl.save(lag_state_path)

            if (ep + 1) % 4 == 0 and sac.replay_buffer.num_episodes >= 4:
                present_buckets = sorted(
                    {
                        ep_bucket_map[ep_trs[0].episode_id]
                        for ep_trs in sac.replay_buffer.episodes
                        if ep_trs[0].episode_id in ep_bucket_map
                    }
                )
                if len(present_buckets) >= 2:
                    diag_bs = min(sac.config.batch_size, 16)
                    cos_vals: list[float] = []
                    for i in range(len(present_buckets)):
                        for j in range(i + 1, len(present_buckets)):
                            if len(cos_vals) >= 6:
                                break
                            b_i, b_j = present_buckets[i], present_buckets[j]
                            batch_a = sac.replay_buffer.sample_by_predicate(
                                diag_bs,
                                lambda ep_trs, _b=b_i: ep_bucket_map.get(ep_trs[0].episode_id) == _b,
                                seq_len=sac.config.seq_len,
                                burn_in=sac.config.burn_in,
                                device=dev,
                            )
                            batch_b = sac.replay_buffer.sample_by_predicate(
                                diag_bs,
                                lambda ep_trs, _b=b_j: ep_bucket_map.get(ep_trs[0].episode_id) == _b,
                                seq_len=sac.config.seq_len,
                                burn_in=sac.config.burn_in,
                                device=dev,
                            )
                            cos_vals.append(sac.compute_group_grad_cosine(batch_a, batch_b))
                    if cos_vals:
                        grad_cos_mean = float(np.mean(cos_vals))

            if grad_cos_mean is not None:
                last_diag = {**last_diag, "grad_cos_mean": grad_cos_mean}

            adr_status: dict[str, Any] | None = None
            if curriculum == "adr" and adr_state is not None:
                raw_regret = float(last_diag.get("critic_loss", 0.0)) + float(metrics.get("constraint_viol", 0.0))
                if not math.isfinite(raw_regret):
                    raw_regret = 0.0 if bool(metrics.get("mission_pass", False)) else 1.0
                adr_status = adr_state.record_outcome(
                    world_key,
                    bool(metrics.get("mission_pass", False)),
                    ct_max_cm=float(metrics["truth_ct_max_cm"]) if metrics.get("truth_ct_max_cm") is not None else None,
                    avg_speed_m_s=float(metrics["avg_speed_m_s"]) if metrics.get("avg_speed_m_s") is not None else None,
                    sat_pct=float(metrics["sat_pct"]) if metrics.get("sat_pct") is not None else None,
                    regret_score=raw_regret,
                )
                adr_state.save(adr_state_path)

            if wm_finetune_every > 0 and (ep + 1) % wm_finetune_every == 0:
                real_pool = [
                    e
                    for e in (collected_eps + real_episodes)
                    if not e.episode_id.startswith("dyna_") and e.transitions
                ]
                train_pool = [e for e in real_pool if e.split == "train"]
                val_pool = [e for e in real_pool if e.split == "val"] or train_pool[-2:]
                if len(train_pool) >= 2 and val_pool:
                    tr_trajs = _encode_trajectories_device(encoder, [_episode_to_raw_tuple(e) for e in train_pool])
                    va_trajs = _encode_trajectories_device(encoder, [_episode_to_raw_tuple(e) for e in val_pool])
                    ft_metrics = train_world_model(
                        world_model,
                        tr_trajs,
                        va_trajs,
                        epochs=8,
                        batch_size=128,
                        lr=1e-3,
                        multistep_horizon=5,
                        seed=resolved_seed + ep,
                    )
                    world_model.eval()
                    updated_wm_metrics = {**wm_bundle_metrics, "finetuned_at_ep": ep + 1}
                    save_target = (
                        bundle_p
                        if bundle_p.resolve().is_relative_to(out_dir.resolve())
                        else rl_bundle_p
                    )
                    save_world_model_bundle(
                        save_target,
                        encoder=encoder,
                        world_model=world_model,
                        dynamics=world_model.dynamics,
                        envelope=cfg.envelope,
                        contract_sha256=cfg.contract["sha256"],
                        metrics=updated_wm_metrics,
                    )
                    active_bundle_p = save_target
                    wm_bundle_metrics = updated_wm_metrics
                    _atomic_write_text(
                        save_target.parent / "world_model_finetune_meta.json",
                        json.dumps(
                            _json_clean(
                                {
                                    "finetuned_at_ep": ep + 1,
                                    "num_train_episodes": len(tr_trajs),
                                    "num_val_episodes": len(va_trajs),
                                    "finetune_metrics": ft_metrics,
                                }
                            ),
                            indent=2,
                        ),
                    )

            extra_record: dict[str, Any] = {**metrics, **last_diag, "raw_world_key": world_key}
            if cfg.lagrangian.enabled:
                extra_record["lagrangian_lambdas"] = list(lag_diag["lambdas"])
                if len(lag_diag["lambdas"]) >= 4:
                    extra_record["lam_speed"] = float(lag_diag["lambdas"][3])
            if adr_status is not None:
                extra_record["adr_tier"] = adr_status["tier"]
                extra_record["adr_tier_index"] = (
                    ep_adr_tier_index if ep_adr_tier_index is not None else int(adr_status["tier_index"])
                )
                extra_record["adr_action"] = adr_status["action"]
                extra_record["hard_friction_min_mu"] = adr_status["hard_friction_min_mu"]
                extra_record["adr_choice_source"] = adr_status["choice_source"]
            rec = tracker.record_episode(
                step=int(sac.update_steps),
                world=world_bucket,
                outcome=str(metrics["outcome"]),
                mission_pass=bool(metrics["mission_pass"]),
                ep_reward=float(metrics["ep_reward"]),
                ep_steps=int(metrics["steps"]),
                rmse_ct_cm=float(metrics["truth_ct_rmse_cm"]),
                max_ct_cm=float(metrics["truth_ct_max_cm"]),
                ay_rms=float(metrics["ay_rms"]),
                az_rms=float(metrics["az_rms"]),
                extra=extra_record,
                checkpoint_saver=_save_snapshot_bundle,
                feasible=bool(metrics["feasible"]) if metrics.get("feasible") is not None else None,
                hv4d=float(metrics["hv4d"]) if metrics.get("hv4d") is not None else None,
                avg_speed_m_s=float(metrics["avg_speed_m_s"]) if metrics.get("avg_speed_m_s") is not None else None,
                barn_score=float(metrics["barn_score"]) if metrics.get("barn_score") is not None else None,
                vdv_z_iso=float(metrics["vdv_z_iso"]) if metrics.get("vdv_z_iso") is not None else None,
            )
            ep_history.append({"episode_idx": rec.episode_idx, "world": world_key, "bucket": world_bucket, **metrics})

            if curriculum in ("randomized", "adr"):
                parsed_rand = parse_randomized_world_key(world_key)
                layout_record: dict[str, Any] = {
                    "episode_idx": int(rec.episode_idx),
                    "episode_id": ep_id,
                    "world_key": world_key,
                    "world_bucket": world_bucket,
                    "outcome": str(metrics["outcome"]),
                    "mission_pass": bool(metrics["mission_pass"]),
                    "layout": (
                        sample_randomized_layout(*parsed_rand, friction_mu_min=ep_mu_min).to_dict()
                        if parsed_rand is not None
                        else None
                    ),
                }
                if adr_status is not None:
                    layout_record["adr_tier"] = adr_status["tier"]
                    layout_record["adr_action"] = adr_status["action"]
                    layout_record["hard_friction_min_mu"] = adr_status["hard_friction_min_mu"]
                    layout_record["adr_choice_source"] = adr_status["choice_source"]
                with layouts_jsonl_path.open("a", encoding="utf-8") as lf:
                    lf.write(json.dumps(_json_clean(layout_record), sort_keys=True) + "\n")
                    lf.flush()
                    os.fsync(lf.fileno())

            latest_dir.mkdir(parents=True, exist_ok=True)
            sac.save_checkpoint(latest_dir / "model.pt", cfg.contract)
            if real_episodes:
                save_trajectory_archive(real_episodes[-100:], latest_dir / "replay_episodes.npz")
            trainer_state_payload: dict[str, Any] = {
                "episode_idx": int(tracker.episode_idx),
                "update_steps": int(sac.update_steps),
                "best_step": tracker.best_step,
                "mode": mode.value,
                "curriculum": curriculum,
            }
            if adr_state is not None:
                trainer_state_payload["adr_tier"] = adr_state.tier
                trainer_state_payload["adr_tier_index"] = int(adr_state.tier_index)
                trainer_state_payload["hard_friction_min_mu"] = float(adr_state.hard_friction_min_mu)
            if cfg.lagrangian.enabled:
                trainer_state_payload["lagrangian"] = lag_ctrl.state.to_dict()
            _atomic_write_text(
                latest_dir / "trainer_state.json",
                json.dumps(trainer_state_payload, indent=2),
            )
    finally:
        if owned_env:
            gz_env.close()

    summary: dict[str, Any] = {
        "mode": mode.value,
        "curriculum": curriculum,
        "total_episodes": int(tracker.episode_idx),
        "target_episodes": int(ep_target),
        "update_steps": int(sac.update_steps),
        "best_step": tracker.best_step,
        "best_score": list(tracker.best_score) if tracker.best_score is not None else None,
        "last_diag": _json_clean(last_diag),
        "grad_cos_mean": grad_cos_mean,
        "device": str(dev),
        "episodes_ran_this_call": len(ep_history),
    }
    if adr_state is not None:
        summary["adr_tier"] = adr_state.tier
        summary["adr_tier_index"] = int(adr_state.tier_index)
        summary["hard_friction_min_mu"] = float(adr_state.hard_friction_min_mu)
        summary["adr_state"] = adr_state.to_dict()
    if cfg.lagrangian.enabled:
        summary["lagrangian"] = lag_ctrl.state.to_dict()
        if len(lag_ctrl.lambdas) >= 4:
            summary["lam_speed"] = float(lag_ctrl.lambdas[3])
    _atomic_write_text(rl_dir / "training_summary.json", json.dumps(_json_clean(summary), indent=2))
    return rl_dir


def stage_calibrate(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    wm_bundle_path: str | Path | None = None,
    rl_dir: str | Path | None = None,
    presets: Sequence[GovernorPreset] = DEFAULT_GOVERNOR_PRESETS,
    curriculum: str = "static",
    device: str | torch.device = "cpu",
    seed: int = 42,
    env: NinoAIGazeboEnv | None = None,
    resume: bool = True,
    max_attempts: int = 3,
) -> Path:
    if curriculum not in ("static", "randomized", "adr"):
        raise ValueError(f"Unknown curriculum {curriculum!r}; expected 'static', 'randomized', or 'adr'")
    cal_dir = out_dir / "calibrate"
    cal_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = cal_dir / "checkpoints"
    dev = torch.device(device)

    rl_root = Path(rl_dir) if rl_dir is not None else (out_dir / "train_rl")
    model_pt, paired_wm = _resolve_rl_eval_model(rl_root)
    if wm_bundle_path is not None:
        bundle_p = Path(wm_bundle_path)
    elif paired_wm is not None:
        bundle_p = paired_wm
    else:
        bundle_p = out_dir / "world_model" / "world_model_bundle.pt"

    encoder, world_model, _, _, _ = load_world_model_bundle(
        bundle_p,
        expected_contract_sha256=cfg.contract["sha256"],
        device=dev,
    )
    sac = RecurrentSAC.load_checkpoint(model_pt, cfg.contract["sha256"], device=str(dev))

    if curriculum in ("randomized", "adr"):
        cal_worlds: tuple[str, ...] = (
            "long_hall",
            "ramp_7cm",
            "pothole_2cm",
            "rand_mixed_medium_s9101",
            "rand_cables_hard_s9103",
        )
    else:
        cal_worlds = tuple(ID_WORLD_SPECS.keys())
    owned_env = env is None
    gz_env = env if env is not None else NinoAIGazeboEnv.from_experiment_config(cfg, assets_root=cal_dir / "gz_assets")
    results: list[dict[str, Any]] = []

    try:
        for preset in presets:
            preset_dict = asdict(preset)
            preset_hash = hashlib.sha256(
                json.dumps(_json_clean(preset_dict), sort_keys=True).encode("utf-8")
            ).hexdigest()
            gov = make_governor_from_preset(world_model, cfg.envelope, cfg.governor, preset)
            runtime = NinoAIRuntime(
                envelope=cfg.envelope,
                mode=ControllerMode.RMBRL_RG,
                history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
                temporal_encoder=encoder,
                world_model=world_model,
                governor=gov,
                sac_policy=sac,
            )
            world_metrics: list[dict[str, Any]] = []
            for w_idx, world_key in enumerate(cal_worlds):
                ckpt_path = ckpt_dir / f"{preset.name}__{world_key}.json"
                m: dict[str, Any] | None = None
                if resume and ckpt_path.is_file():
                    try:
                        cached = json.loads(ckpt_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        cached = None
                    if (
                        isinstance(cached, dict)
                        and cached.get("preset_hash") == preset_hash
                        and cached.get("world_key") == world_key
                        and isinstance(cached.get("metrics"), dict)
                    ):
                        m = cached["metrics"]
                if m is None:
                    m = gz_env.evaluate_episode(
                        runtime,
                        world_key=world_key,
                        seed=seed + w_idx,
                        session_dir=cal_dir / "sessions" / f"{preset.name}_{world_key}",
                        max_attempts=max_attempts,
                    )
                    ckpt_payload = {
                        "preset_name": preset.name,
                        "preset_hash": preset_hash,
                        "world_key": world_key,
                        "metrics": _json_clean(m),
                    }
                    _atomic_write_text(ckpt_path, json.dumps(ckpt_payload, indent=2))
                world_metrics.append(m)
            pass_rate = float(np.mean([1.0 if m["mission_pass"] else 0.0 for m in world_metrics]))
            mean_az = float(np.mean([float(m["az_rms"]) for m in world_metrics]))
            mean_ct = float(np.mean([float(m["truth_ct_rmse_cm"]) for m in world_metrics]))
            pareto_cost = mean_az + mean_ct
            results.append(
                {
                    "preset": preset_dict,
                    "mission_pass_rate": pass_rate,
                    "mean_az_rms": mean_az,
                    "mean_truth_ct_rmse_cm": mean_ct,
                    "pareto_cost": pareto_cost,
                    "per_world": _json_clean(world_metrics),
                }
            )
    finally:
        if owned_env:
            gz_env.close()

    winner = max(results, key=lambda r: (round(r["mission_pass_rate"], 6), -r["pareto_cost"]))
    payload = {
        "winner": winner["preset"],
        "winner_summary": {
            "mission_pass_rate": winner["mission_pass_rate"],
            "mean_az_rms": winner["mean_az_rms"],
            "mean_truth_ct_rmse_cm": winner["mean_truth_ct_rmse_cm"],
            "pareto_cost": winner["pareto_cost"],
        },
        "candidates": results,
    }
    cal_path = cal_dir / "calibrated_governor.json"
    _atomic_write_text(cal_path, json.dumps(_json_clean(payload), indent=2))
    return cal_path


def stage_export(
    cfg: NinoAIExperimentConfig,
    out_dir: Path,
    *,
    wm_bundle_path: str | Path | None = None,
    rl_dir: str | Path | None = None,
    governor_json: str | Path | None = None,
    governor_preset: str | Path | GovernorPreset | Mapping[str, Any] | None = None,
    seed: int = 42,
) -> Path:
    export_dir = out_dir / "export"
    export_dir.mkdir(parents=True, exist_ok=True)

    rl_root = Path(rl_dir) if rl_dir is not None else (out_dir / "train_rl")
    model_pt, paired_wm = _resolve_rl_eval_model(rl_root)
    if wm_bundle_path is not None:
        bundle_p = Path(wm_bundle_path)
    elif paired_wm is not None:
        bundle_p = paired_wm
    else:
        bundle_p = out_dir / "world_model" / "world_model_bundle.pt"

    encoder, world_model, _, _, _ = load_world_model_bundle(
        bundle_p,
        expected_contract_sha256=cfg.contract["sha256"],
        device="cpu",
    )
    sac = RecurrentSAC.load_checkpoint(model_pt, cfg.contract["sha256"], device="cpu")

    preset: GovernorPreset | Mapping[str, Any] | None = None
    if governor_preset is not None:
        if isinstance(governor_preset, (GovernorPreset, Mapping)):
            preset = governor_preset
        else:
            preset_str = str(governor_preset)
            preset_path = Path(preset_str)
            if preset_path.is_file():
                raw = json.loads(preset_path.read_text(encoding="utf-8"))
                preset = raw["winner"] if isinstance(raw, Mapping) and "winner" in raw else raw
            elif preset_str.lstrip().startswith("{"):
                raw = json.loads(preset_str)
                preset = raw["winner"] if isinstance(raw, Mapping) and "winner" in raw else raw
            else:
                matches = [p for p in DEFAULT_GOVERNOR_PRESETS if p.name == preset_str]
                if not matches:
                    raise ValueError(
                        f"Unknown governor preset {preset_str!r}; expected file path, JSON object, or one of {[p.name for p in DEFAULT_GOVERNOR_PRESETS]}"
                    )
                preset = matches[0]
    else:
        gov_p = Path(governor_json) if governor_json is not None else (out_dir / "calibrate" / "calibrated_governor.json")
        if gov_p.is_file():
            raw = json.loads(gov_p.read_text(encoding="utf-8"))
            preset = raw["winner"] if isinstance(raw, Mapping) and "winner" in raw else raw

    gov = make_governor_from_preset(world_model, cfg.envelope, cfg.governor, preset)
    runtime = NinoAIRuntime(
        envelope=cfg.envelope,
        mode=ControllerMode.RMBRL_RG,
        history_buffer=CausalHistoryBuffer(cfg.envelope, medium_len=cfg.training.history_len),
        temporal_encoder=encoder,
        world_model=world_model,
        governor=gov,
        sac_policy=sac,
    )

    npz_path = export_dir / "ninoai_actor.npz"
    export_summary = export_ninoai_actor_npz(runtime, npz_path, verify=True, verify_samples=64, seed=seed)

    dt = cfg.envelope.control_dt_s
    snaps = [
        SensorSnapshot(
            stamp_s=float(i) * dt,
            receipt_s=float(i) * dt + 0.002,
            accel_xyz=(0.05, 0.02, 9.81),
            gyro_xyz=(0.01, -0.01, 0.02),
            roll_rad=0.0,
            pitch_rad=0.0,
            wheel_l_rad_s=10.0,
            wheel_r_rad_s=10.0,
            nominal_v_m_s=cfg.gazebo.cruise_m_s,
            nominal_yaw_rad_s=0.0,
            prev_requested_alpha=1.0,
            prev_accepted_v_m_s=cfg.gazebo.cruise_m_s,
            prev_accepted_yaw_rad_s=0.0,
            imu_age_s=0.005,
            wheel_age_s=0.005,
            command_age_s=0.01,
            motor_load_proxy=0.1,
        )
        for i in range(120)
    ]
    prev_threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        runtime_latency = profile_runtime_latency(runtime, snaps, single_thread=True)

        np_actor = NumpyNinoAIActor.from_npz(npz_path, expected_contract_sha256=cfg.contract["sha256"])
        np_actor.reset()
        rng = np.random.default_rng(seed)
        np_times_ms: list[float] = []
        prev_act = np.zeros((sac.config.action_dim,), dtype=np.float32)
        for _ in range(120):
            feat = rng.uniform(-1.0, 1.0, size=(FEATURE_DIM,)).astype(np.float32)
            obs = rng.uniform(-1.0, 1.0, size=(sac.config.obs_dim,)).astype(np.float32)
            t0 = perf_counter()
            lat, _ = np_actor.encode_features(feat)
            obs[: encoder.latent_dim] = lat
            act, _, _ = np_actor.select_action(obs, prev_act)
            np_times_ms.append((perf_counter() - t0) * 1000.0)
            prev_act = act
    finally:
        torch.set_num_threads(prev_threads)

    np_arr = np.asarray(np_times_ms, dtype=np.float64)
    report = {
        "export": export_summary,
        "runtime_latency_ms": runtime_latency,
        "numpy_actor_latency_ms": {
            "mean_ms": float(np.mean(np_arr)),
            "p50_ms": float(np.percentile(np_arr, 50.0)),
            "p95_ms": float(np.percentile(np_arr, 95.0)),
            "max_ms": float(np.max(np_arr)),
        },
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    report_path = export_dir / "export_report.json"
    _atomic_write_text(report_path, json.dumps(_json_clean(report), indent=2))
    return report_path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Staged real-Gazebo RMBRL-RG trainer for NinoAI")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--device", default="auto", choices=("auto", "cuda", "cpu"))
    parser.add_argument(
        "--stage",
        default="all",
        choices=("collect", "world_model", "train_rl", "calibrate", "export", "all"),
    )
    parser.add_argument("--resume", type=Path, default=None)
    parser.add_argument("--collect-archive", type=Path, default=None)
    parser.add_argument("--wm-bundle", type=Path, default=None)
    parser.add_argument("--rl-dir", type=Path, default=None)
    parser.add_argument("--governor-json", type=Path, default=None)
    parser.add_argument("--governor-preset", default=None)
    parser.add_argument("--collect-episodes", type=int, default=18)
    parser.add_argument("--val-episodes-per-world", type=int, default=2)
    parser.add_argument("--rl-episodes", type=int, default=None)
    parser.add_argument("--wm-epochs", type=int, default=40)
    parser.add_argument("--updates-per-step", type=int, default=0)
    parser.add_argument("--updates-per-episode", type=int, default=None)
    parser.add_argument("--wm-finetune-every", type=int, default=10)
    parser.add_argument("--pretrain-sac", action="store_true")
    parser.add_argument("--curriculum", default="static", choices=("static", "randomized", "adr"))
    parser.add_argument("--mode", default="B8", choices=("B4", "B8"))
    parser.add_argument("--seed", type=int, default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    cfg = load_experiment_config(args.config)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dev = _resolve_device(args.device)
    seed = cfg.training.seed if args.seed is None else int(args.seed)
    mode = ControllerMode(args.mode)

    active_env: list[NinoAIGazeboEnv] = []

    def _sig_handler(signum: int, _frame: Any) -> None:
        for e in active_env:
            e.close()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        archive_path = args.collect_archive
        if args.stage in ("collect", "all"):
            if archive_path is None:
                archive_path = stage_collect(
                    cfg,
                    out_dir,
                    collect_episodes=args.collect_episodes,
                    val_episodes_per_world=args.val_episodes_per_world,
                    seed=seed,
                    curriculum=args.curriculum,
                )

        wm_bundle = args.wm_bundle
        if args.stage in ("world_model", "all"):
            default_wm = out_dir / "world_model" / "world_model_bundle.pt"
            if args.stage == "all" and args.resume is not None and wm_bundle is None and default_wm.is_file():
                wm_bundle = default_wm
            else:
                wm_bundle = stage_world_model(
                    cfg,
                    out_dir,
                    archive_path=archive_path,
                    wm_epochs=args.wm_epochs,
                    device=dev,
                    seed=seed,
                )

        rl_dir = args.rl_dir
        if args.stage in ("train_rl", "all"):
            rl_dir = stage_train_rl(
                cfg,
                out_dir,
                wm_bundle_path=wm_bundle,
                archive_path=archive_path,
                resume_dir=args.resume,
                mode=mode,
                total_episodes=args.rl_episodes,
                updates_per_episode=args.updates_per_episode,
                updates_per_step=args.updates_per_step,
                pretrain_sac=args.pretrain_sac,
                wm_finetune_every=args.wm_finetune_every,
                curriculum=args.curriculum,
                device=dev,
                seed=seed,
            )

        gov_json = args.governor_json
        if args.stage in ("calibrate", "all"):
            gov_json = stage_calibrate(
                cfg,
                out_dir,
                wm_bundle_path=args.wm_bundle,
                rl_dir=rl_dir,
                curriculum=args.curriculum,
                device=dev,
                seed=seed,
            )

        if args.stage in ("export", "all"):
            stage_export(
                cfg,
                out_dir,
                wm_bundle_path=args.wm_bundle,
                rl_dir=rl_dir,
                governor_json=gov_json,
                governor_preset=args.governor_preset,
                seed=seed,
            )
    finally:
        for e in active_env:
            e.close()

    return 0


__all__ = [
    "AdaptiveCurriculumState",
    "COLLECT_SCHEDULES",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_GOVERNOR_PRESETS",
    "FloorBoundedCandidateGenerator",
    "GovernorPreset",
    "RANDOMIZED_COLLECT_SCHEDULES",
    "RANDOMIZED_VAL_WORLDS",
    "TrajectoryArchiveEpisode",
    "_resolve_rl_eval_model",
    "_should_excite_yaw_residual",
    "build_randomized_collect_plan",
    "build_randomized_rl_schedule",
    "load_trajectory_archive",
    "load_world_model_bundle",
    "main",
    "make_governor_from_preset",
    "save_trajectory_archive",
    "save_world_model_bundle",
    "stage_calibrate",
    "stage_collect",
    "stage_export",
    "stage_train_rl",
    "stage_world_model",
]


if __name__ == "__main__":
    raise SystemExit(main())
