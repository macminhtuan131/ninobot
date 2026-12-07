from __future__ import annotations

from collections import deque
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence

CSV_COLUMNS: tuple[str, ...] = (
    "step",
    "episode_idx",
    "world",
    "outcome",
    "mission_pass",
    "ep_reward",
    "ep_steps",
    "rmse_ct_cm",
    "max_ct_cm",
    "ay_rms",
    "az_rms",
    "window_ready",
    "window_pass_rate",
    "mean_reward",
    "mean_rmse_ct_cm",
    "mean_az_rms",
    "is_new_best",
    "extra_json",
)


@dataclass(frozen=True)
class EpisodeMetricsRecord:
    step: int
    episode_idx: int
    world: str
    outcome: str
    mission_pass: bool
    ep_reward: float
    ep_steps: int
    rmse_ct_cm: float
    max_ct_cm: float
    ay_rms: float
    az_rms: float
    window_ready: bool = False
    window_pass_rate: float = math.nan
    mean_reward: float = math.nan
    mean_rmse_ct_cm: float = math.nan
    mean_az_rms: float = math.nan
    is_new_best: bool = False
    candidate_score: tuple[float, float, float] | None = None
    extra: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.extra is not None:
            object.__setattr__(self, "extra", MappingProxyType(dict(self.extra)))


EpisodeRecord = EpisodeMetricsRecord


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float cannot be serialized to JSON: {value}")
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "item") and callable(value.item):
        return _json_safe(value.item())
    if hasattr(value, "tolist") and callable(value.tolist):
        return _json_safe(value.tolist())
    return str(value)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _atomic_copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        with src.open("rb") as f_src, tmp.open("wb") as f_dst:
            shutil.copyfileobj(f_src, f_dst)
            f_dst.flush()
            os.fsync(f_dst.fileno())
        os.replace(tmp, dst)
        _fsync_dir(dst.parent)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _format_float(value: float) -> str:
    if not math.isfinite(value):
        return ""
    return f"{value:.6f}"


def _require_finite(name: str, value: float) -> float:
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value}")
    return out


class BestConvergenceTracker:
    """Track per-terrain rolling convergence and atomically persist top-k best checkpoints."""

    def __init__(
        self,
        best_dir: str | Path,
        worlds: Sequence[str],
        window_per_world: int = 2,
        min_per_world: int | None = None,
        keep_top_k: int = 5,
    ) -> None:
        if int(window_per_world) <= 0:
            raise ValueError("window_per_world must be positive")
        resolved_min = int(window_per_world) if min_per_world is None else int(min_per_world)
        if not (1 <= resolved_min <= int(window_per_world)):
            raise ValueError("min_per_world must be in [1, window_per_world]")
        if int(keep_top_k) <= 0:
            raise ValueError("keep_top_k must be positive")

        deduped = tuple(dict.fromkeys(str(w) for w in worlds if str(w)))
        if not deduped:
            raise ValueError("worlds must contain at least one non-empty world name")

        self.best_dir = Path(best_dir)
        self.checkpoints_dir = self.best_dir / "best_checkpoints"
        self.best_model_dir = self.best_dir / "best_model"
        self.state_path = self.best_dir / "best_state.json"
        self.csv_path = self.best_dir / "convergence_history.csv"

        self.best_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        self.best_model_dir.mkdir(parents=True, exist_ok=True)

        self.expected_worlds: tuple[str, ...] = deduped
        self.window_per_world = int(window_per_world)
        self.min_per_world = resolved_min
        self.keep_top_k = int(keep_top_k)

        self._world_buffers: dict[str, deque[EpisodeMetricsRecord]] = {
            w: deque(maxlen=self.window_per_world) for w in self.expected_worlds
        }
        self.best_score: tuple[float, float, float] | None = None
        self.best_step: int | None = None
        self.episode_idx: int = 0

        self._load_persistent_state()
        self._ensure_csv_header()

    def _load_persistent_state(self) -> None:
        if self.state_path.is_file():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                raw_score = state.get("best_score")
                if isinstance(raw_score, (list, tuple)) and len(raw_score) == 3:
                    self.best_score = (
                        round(float(raw_score[0]), 6),
                        float(raw_score[1]),
                        float(raw_score[2]),
                    )
                if state.get("best_step") is not None:
                    self.best_step = int(state["best_step"])
                if state.get("episode_idx") is not None:
                    self.episode_idx = max(self.episode_idx, int(state["episode_idx"]))
            except Exception:
                pass

        if self.csv_path.is_file() and self.csv_path.stat().st_size > 0:
            try:
                with self.csv_path.open("r", encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        ep_val = row.get("episode_idx")
                        if ep_val:
                            self.episode_idx = max(self.episode_idx, int(ep_val))
            except Exception:
                pass

    def _ensure_csv_header(self) -> None:
        if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
            with self.csv_path.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerow(CSV_COLUMNS)
                f.flush()
                os.fsync(f.fileno())
            _fsync_dir(self.csv_path.parent)

    def _compute_window_metrics(
        self,
    ) -> tuple[bool, float, float, float, float, dict[str, dict[str, Any]], tuple[float, float, float] | None]:
        window_ready = all(
            len(self._world_buffers.get(w, ())) >= self.min_per_world for w in self.expected_worlds
        )
        if not window_ready:
            return False, math.nan, math.nan, math.nan, math.nan, {}, None

        per_world: dict[str, dict[str, Any]] = {}
        for w in self.expected_worlds:
            entries = list(self._world_buffers[w])
            n = len(entries)
            per_world[w] = {
                "episodes": n,
                "pass_rate": sum(1.0 for e in entries if e.mission_pass) / n,
                "mean_reward": sum(e.ep_reward for e in entries) / n,
                "mean_rmse_ct_cm": sum(e.rmse_ct_cm for e in entries) / n,
                "mean_az_rms": sum(e.az_rms for e in entries) / n,
                "steps": [e.step for e in entries],
            }

        nw = len(self.expected_worlds)
        window_pass_rate = sum(per_world[w]["pass_rate"] for w in self.expected_worlds) / nw
        mean_reward = sum(per_world[w]["mean_reward"] for w in self.expected_worlds) / nw
        mean_rmse_ct_cm = sum(per_world[w]["mean_rmse_ct_cm"] for w in self.expected_worlds) / nw
        mean_az_rms = sum(per_world[w]["mean_az_rms"] for w in self.expected_worlds) / nw
        score = (round(window_pass_rate, 6), float(mean_reward), float(-mean_az_rms))
        return True, window_pass_rate, mean_reward, mean_rmse_ct_cm, mean_az_rms, per_world, score

    def _save_best_snapshot(
        self,
        *,
        step: int,
        episode_idx: int,
        candidate_score: tuple[float, float, float],
        window_pass_rate: float,
        mean_reward: float,
        mean_rmse_ct_cm: float,
        mean_az_rms: float,
        per_world: dict[str, dict[str, Any]],
        extra: Mapping[str, Any] | None,
        checkpoint_saver: Callable[[Path], Mapping[str, Any] | None] | None,
    ) -> None:
        stage_dir = self.checkpoints_dir / f".tmp_step_{step}_{os.getpid()}"
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        stage_dir.mkdir(parents=True, exist_ok=True)
        snap_dir = self.checkpoints_dir / f"step_{step}"
        backup_dir: Path | None = None

        timestamp = datetime.now(timezone.utc).isoformat()
        try:
            ckpt_meta = checkpoint_saver(stage_dir) if checkpoint_saver is not None else None
            best_info: dict[str, Any] = {
                "step": int(step),
                "episode_idx": int(episode_idx),
                "score": [candidate_score[0], candidate_score[1], candidate_score[2]],
                "window_pass_rate": float(window_pass_rate),
                "mean_reward": float(mean_reward),
                "mean_rmse_ct_cm": float(mean_rmse_ct_cm),
                "mean_az_rms": float(mean_az_rms),
                "expected_worlds": list(self.expected_worlds),
                "per_world": per_world,
                "extra": _json_safe(dict(extra)) if extra is not None else None,
                "checkpoint_meta": _json_safe(dict(ckpt_meta)) if ckpt_meta is not None else None,
                "timestamp": timestamp,
            }
            info_json = json.dumps(best_info, indent=2)
            _atomic_write_text(stage_dir / "best_info.json", info_json)

            if snap_dir.exists():
                backup_dir = self.checkpoints_dir / f".bak_step_{step}_{os.getpid()}"
                if backup_dir.exists():
                    shutil.rmtree(backup_dir)
                os.replace(snap_dir, backup_dir)
            os.replace(stage_dir, snap_dir)
            _fsync_dir(self.checkpoints_dir)
            if backup_dir is not None and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
        except Exception:
            if backup_dir is not None and backup_dir.exists() and not snap_dir.exists():
                os.replace(backup_dir, snap_dir)
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise

        self._sync_best_model_dir(snap_dir)

        state = {
            "best_score": [candidate_score[0], candidate_score[1], candidate_score[2]],
            "best_step": int(step),
            "window_pass_rate": float(window_pass_rate),
            "mean_reward": float(mean_reward),
            "mean_rmse_ct_cm": float(mean_rmse_ct_cm),
            "mean_az_rms": float(mean_az_rms),
            "episode_idx": int(episode_idx),
            "timestamp": timestamp,
        }
        _atomic_write_text(self.state_path, json.dumps(state, indent=2))
        self._prune_checkpoints()

    def _sync_best_model_dir(self, snap_dir: Path) -> None:
        rel_files = [
            p.relative_to(snap_dir)
            for p in sorted(snap_dir.rglob("*"))
            if p.is_file() and not p.name.endswith(".tmp")
        ]
        keep_set = set(rel_files)
        for rel in rel_files:
            _atomic_copy_file(snap_dir / rel, self.best_model_dir / rel)
        for existing in list(self.best_model_dir.rglob("*")):
            if existing.is_file() and existing.relative_to(self.best_model_dir) not in keep_set:
                existing.unlink(missing_ok=True)
        for d in sorted((p for p in self.best_model_dir.rglob("*") if p.is_dir()), reverse=True):
            if not any(d.iterdir()):
                d.rmdir()

    def _prune_checkpoints(self) -> None:
        scored: list[tuple[tuple[float, float, float, int], Path]] = []
        for entry in self.checkpoints_dir.iterdir():
            if not entry.is_dir() or not entry.name.startswith("step_"):
                continue
            info_path = entry / "best_info.json"
            if not info_path.is_file():
                continue
            try:
                info = json.loads(info_path.read_text(encoding="utf-8"))
                key = (
                    round(float(info["window_pass_rate"]), 6),
                    float(info["mean_reward"]),
                    -float(info["mean_az_rms"]),
                    int(info.get("step", 0)),
                )
                scored.append((key, entry))
            except Exception:
                continue

        scored.sort(key=lambda item: item[0], reverse=True)
        for _, victim in scored[self.keep_top_k :]:
            shutil.rmtree(victim, ignore_errors=True)

    def _append_csv_row(self, record: EpisodeMetricsRecord) -> None:
        extra_str = (
            json.dumps(_json_safe(dict(record.extra)), sort_keys=True, separators=(",", ":"))
            if record.extra is not None
            else ""
        )
        row = [
            record.step,
            record.episode_idx,
            record.world,
            record.outcome,
            int(record.mission_pass),
            _format_float(record.ep_reward),
            record.ep_steps,
            _format_float(record.rmse_ct_cm),
            _format_float(record.max_ct_cm),
            _format_float(record.ay_rms),
            _format_float(record.az_rms),
            int(record.window_ready),
            _format_float(record.window_pass_rate),
            _format_float(record.mean_reward),
            _format_float(record.mean_rmse_ct_cm),
            _format_float(record.mean_az_rms),
            int(record.is_new_best),
            extra_str,
        ]
        with self.csv_path.open("a", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(row)
            f.flush()
            os.fsync(f.fileno())

    def record_episode(
        self,
        step: int,
        world: str,
        outcome: str,
        mission_pass: bool,
        ep_reward: float,
        ep_steps: int,
        rmse_ct_cm: float,
        max_ct_cm: float,
        ay_rms: float,
        az_rms: float,
        extra: Mapping[str, Any] | None = None,
        checkpoint_saver: Callable[[Path], Mapping[str, Any] | None] | None = None,
    ) -> EpisodeMetricsRecord:
        world_str = str(world)
        if not world_str:
            raise ValueError("world must be a non-empty string")
        step_i = int(step)
        ep_steps_i = int(ep_steps)
        if step_i < 0 or ep_steps_i < 0:
            raise ValueError("step and ep_steps must be non-negative")

        ep_reward_f = _require_finite("ep_reward", ep_reward)
        rmse_f = _require_finite("rmse_ct_cm", rmse_ct_cm)
        max_ct_f = _require_finite("max_ct_cm", max_ct_cm)
        ay_f = _require_finite("ay_rms", ay_rms)
        az_f = _require_finite("az_rms", az_rms)
        mission_pass_b = bool(mission_pass)

        next_ep_idx = self.episode_idx + 1
        base_record = EpisodeMetricsRecord(
            step=step_i,
            episode_idx=next_ep_idx,
            world=world_str,
            outcome=str(outcome),
            mission_pass=mission_pass_b,
            ep_reward=ep_reward_f,
            ep_steps=ep_steps_i,
            rmse_ct_cm=rmse_f,
            max_ct_cm=max_ct_f,
            ay_rms=ay_f,
            az_rms=az_f,
            extra=extra,
        )
        buf = self._world_buffers.setdefault(world_str, deque(maxlen=self.window_per_world))
        buf.append(base_record)

        (
            window_ready,
            window_pass_rate,
            mean_reward,
            mean_rmse_ct_cm,
            mean_az_rms,
            per_world,
            candidate_score,
        ) = self._compute_window_metrics()

        is_new_best = False
        if window_ready and candidate_score is not None:
            if self.best_score is None or candidate_score > self.best_score:
                self._save_best_snapshot(
                    step=step_i,
                    episode_idx=next_ep_idx,
                    candidate_score=candidate_score,
                    window_pass_rate=window_pass_rate,
                    mean_reward=mean_reward,
                    mean_rmse_ct_cm=mean_rmse_ct_cm,
                    mean_az_rms=mean_az_rms,
                    per_world=per_world,
                    extra=extra,
                    checkpoint_saver=checkpoint_saver,
                )
                self.best_score = candidate_score
                self.best_step = step_i
                is_new_best = True

        self.episode_idx = next_ep_idx
        record = EpisodeMetricsRecord(
            step=step_i,
            episode_idx=next_ep_idx,
            world=world_str,
            outcome=str(outcome),
            mission_pass=mission_pass_b,
            ep_reward=ep_reward_f,
            ep_steps=ep_steps_i,
            rmse_ct_cm=rmse_f,
            max_ct_cm=max_ct_f,
            ay_rms=ay_f,
            az_rms=az_f,
            window_ready=window_ready,
            window_pass_rate=window_pass_rate,
            mean_reward=mean_reward,
            mean_rmse_ct_cm=mean_rmse_ct_cm,
            mean_az_rms=mean_az_rms,
            is_new_best=is_new_best,
            candidate_score=candidate_score,
            extra=extra,
        )
        self._append_csv_row(record)
        return record


__all__ = [
    "BestConvergenceTracker",
    "CSV_COLUMNS",
    "EpisodeMetricsRecord",
    "EpisodeRecord",
]
