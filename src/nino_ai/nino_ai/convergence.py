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

from .randomized_worlds import parse_randomized_world_key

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
            return None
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


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if not isinstance(raw, str):
        raise ValueError(f"Expected boolean string, got {raw!r}")
    token = raw.strip().lower()
    if token in ("1", "true"):
        return True
    if token in ("0", "false"):
        return False
    raise ValueError(f"Invalid boolean token: {raw!r}")


def _parse_optional_float(raw: Any) -> float:
    if not isinstance(raw, str):
        raise ValueError(f"Expected string for float field, got {raw!r}")
    token = raw.strip()
    if token == "":
        return math.nan
    return _require_finite("float", float(token))


def _parse_score(raw: Any) -> tuple[float, float, float] | None:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        return None
    try:
        s0 = round(_require_finite("score[0]", float(raw[0])), 6)
        s1 = _require_finite("score[1]", float(raw[1]))
        s2 = _require_finite("score[2]", float(raw[2]))
    except (TypeError, ValueError):
        return None
    return (s0, s1, s2)


def _parse_non_negative_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val >= 0 else None


def _parse_best_info(info_path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(info_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, Mapping):
        return None
    step = _parse_non_negative_int(raw.get("step"))
    if step is None:
        return None
    score = _parse_score(raw.get("score"))
    if score is None:
        try:
            wpr = _require_finite("window_pass_rate", float(raw["window_pass_rate"]))
            mr = _require_finite("mean_reward", float(raw["mean_reward"]))
            maz = _require_finite("mean_az_rms", float(raw["mean_az_rms"]))
            score = (round(wpr, 6), mr, -maz)
        except (KeyError, TypeError, ValueError):
            return None
    ep_idx = _parse_non_negative_int(raw.get("episode_idx")) or 0
    try:
        window_pass_rate = float(raw["window_pass_rate"]) if "window_pass_rate" in raw else score[0]
        mean_reward = float(raw["mean_reward"]) if "mean_reward" in raw else score[1]
        mean_rmse_ct_cm = float(raw["mean_rmse_ct_cm"]) if raw.get("mean_rmse_ct_cm") is not None else math.nan
        mean_az_rms = float(raw["mean_az_rms"]) if "mean_az_rms" in raw else -score[2]
    except (TypeError, ValueError):
        window_pass_rate = score[0]
        mean_reward = score[1]
        mean_rmse_ct_cm = math.nan
        mean_az_rms = -score[2]
    timestamp = str(raw.get("timestamp") or datetime.now(timezone.utc).isoformat())
    selection_mode = str(raw.get("selection_mode") or "gen2_reward")
    best_tier_index = _parse_non_negative_int(raw.get("best_tier_index"))
    if best_tier_index is None and isinstance(raw.get("extra"), Mapping):
        best_tier_index = _parse_non_negative_int(raw["extra"].get("adr_tier_index"))
    if best_tier_index is None:
        best_tier_index = 0
    return {
        "step": step,
        "episode_idx": ep_idx,
        "score": score,
        "selection_mode": selection_mode,
        "best_tier_index": best_tier_index,
        "window_pass_rate": window_pass_rate,
        "mean_reward": mean_reward,
        "mean_rmse_ct_cm": mean_rmse_ct_cm,
        "mean_az_rms": mean_az_rms,
        "timestamp": timestamp,
    }


def _parse_csv_row(
    row: Mapping[str, Any],
    fieldnames: Sequence[str] | None = None,
) -> EpisodeMetricsRecord | None:
    if None in row:
        return None
    if fieldnames is not None and any(row.get(col) is None for col in fieldnames):
        return None
    try:
        raw_step = row.get("step")
        raw_ep_idx = row.get("episode_idx")
        raw_world = row.get("world")
        raw_outcome = row.get("outcome")
        raw_ep_steps = row.get("ep_steps")
        if (
            not isinstance(raw_step, str)
            or not isinstance(raw_ep_idx, str)
            or not isinstance(raw_world, str)
            or not isinstance(raw_outcome, str)
            or not isinstance(raw_ep_steps, str)
        ):
            return None
        world = raw_world.strip()
        if not world:
            return None
        step = _parse_non_negative_int(raw_step.strip())
        episode_idx = _parse_non_negative_int(raw_ep_idx.strip())
        ep_steps = _parse_non_negative_int(raw_ep_steps.strip())
        if step is None or episode_idx is None or ep_steps is None:
            return None

        mission_pass = _parse_bool(row.get("mission_pass"))
        ep_reward = _require_finite("ep_reward", float(row["ep_reward"]))
        rmse_ct_cm = _require_finite("rmse_ct_cm", float(row["rmse_ct_cm"]))
        max_ct_cm = _require_finite("max_ct_cm", float(row["max_ct_cm"]))
        ay_rms = _require_finite("ay_rms", float(row["ay_rms"]))
        az_rms = _require_finite("az_rms", float(row["az_rms"]))

        window_ready = _parse_bool(row["window_ready"]) if "window_ready" in row else False
        window_pass_rate = _parse_optional_float(row["window_pass_rate"]) if "window_pass_rate" in row else math.nan
        mean_reward = _parse_optional_float(row["mean_reward"]) if "mean_reward" in row else math.nan
        mean_rmse_ct_cm = _parse_optional_float(row["mean_rmse_ct_cm"]) if "mean_rmse_ct_cm" in row else math.nan
        mean_az_rms = _parse_optional_float(row["mean_az_rms"]) if "mean_az_rms" in row else math.nan
        is_new_best = _parse_bool(row["is_new_best"]) if "is_new_best" in row else False

        extra: Mapping[str, Any] | None = None
        if "extra_json" in row:
            raw_extra = row["extra_json"]
            if not isinstance(raw_extra, str):
                return None
            extra_str = raw_extra.strip()
            if extra_str:
                parsed_extra = json.loads(extra_str)
                if not isinstance(parsed_extra, Mapping):
                    return None
                extra = parsed_extra

        candidate_score: tuple[float, float, float] | None = None
        if (
            window_ready
            and math.isfinite(window_pass_rate)
            and math.isfinite(mean_reward)
            and math.isfinite(mean_az_rms)
        ):
            candidate_score = (round(window_pass_rate, 6), float(mean_reward), float(-mean_az_rms))

        return EpisodeMetricsRecord(
            step=step,
            episode_idx=episode_idx,
            world=world,
            outcome=raw_outcome,
            mission_pass=mission_pass,
            ep_reward=ep_reward,
            ep_steps=ep_steps,
            rmse_ct_cm=rmse_ct_cm,
            max_ct_cm=max_ct_cm,
            ay_rms=ay_rms,
            az_rms=az_rms,
            window_ready=window_ready,
            window_pass_rate=window_pass_rate,
            mean_reward=mean_reward,
            mean_rmse_ct_cm=mean_rmse_ct_cm,
            mean_az_rms=mean_az_rms,
            is_new_best=is_new_best,
            candidate_score=candidate_score,
            extra=extra,
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _world_family_group(world: str) -> str:
    parsed = parse_randomized_world_key(world)
    if parsed is not None:
        return parsed[0]
    return world


class BestConvergenceTracker:
    """Track per-terrain rolling convergence and atomically persist top-k best checkpoints."""

    def __init__(
        self,
        best_dir: str | Path,
        worlds: Sequence[str],
        window_per_world: int = 2,
        min_per_world: int | None = None,
        keep_top_k: int = 5,
        selection_mode: str = "gen2_reward",
        feasibility_v_floor_m_s: float = 0.52,
        tier_gated: bool = False,
    ) -> None:
        if int(window_per_world) <= 0:
            raise ValueError("window_per_world must be positive")
        resolved_min = int(window_per_world) if min_per_world is None else int(min_per_world)
        if not (1 <= resolved_min <= int(window_per_world)):
            raise ValueError("min_per_world must be in [1, window_per_world]")
        if int(keep_top_k) <= 0:
            raise ValueError("keep_top_k must be positive")
        mode_str = str(selection_mode)
        if mode_str not in ("gen2_reward", "gen3_constrained"):
            raise ValueError(f"selection_mode must be 'gen2_reward' or 'gen3_constrained', got {selection_mode!r}")
        v_floor_f = float(feasibility_v_floor_m_s)
        if not math.isfinite(v_floor_f) or v_floor_f <= 0.0:
            raise ValueError(f"feasibility_v_floor_m_s must be finite and > 0, got {feasibility_v_floor_m_s!r}")
        if type(tier_gated) is not bool:
            raise ValueError(f"tier_gated must be a boolean, got {tier_gated!r}")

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
        self.selection_mode: str = mode_str
        self.feasibility_v_floor_m_s: float = v_floor_f
        self.tier_gated: bool = tier_gated

        self._world_buffers: dict[str, deque[EpisodeMetricsRecord]] = {
            w: deque(maxlen=self.window_per_world) for w in self.expected_worlds
        }
        self.best_score: tuple[float, float, float] | None = None
        self.best_step: int | None = None
        self.best_tier_index: int = 0
        self.episode_idx: int = 0

        self._load_persistent_state()
        self._ensure_csv_header()

    def _record_is_feasible(self, record: EpisodeMetricsRecord) -> bool:
        if not record.mission_pass:
            return False
        extra = record.extra or {}
        raw_feas = extra.get("feasible")
        if isinstance(raw_feas, bool):
            return raw_feas
        if raw_feas is not None:
            return bool(raw_feas)
        if record.max_ct_cm > 20.0:
            return False
        raw_speed = extra.get("avg_speed_m_s")
        if raw_speed is not None:
            try:
                spd = float(raw_speed)
                if not math.isfinite(spd) or spd < self.feasibility_v_floor_m_s:
                    return False
            except (TypeError, ValueError):
                return False
        return True

    @staticmethod
    def _record_hv4d_or_barn(record: EpisodeMetricsRecord) -> float:
        extra = record.extra or {}
        for key in ("hv4d", "barn_score"):
            raw = extra.get(key)
            if raw is not None:
                try:
                    val = float(raw)
                    if math.isfinite(val):
                        return val
                except (TypeError, ValueError):
                    continue
        return 0.0

    @staticmethod
    def _record_tier_index(record: EpisodeMetricsRecord) -> int:
        extra = record.extra or {}
        raw = extra.get("adr_tier_index", 0)
        if raw is None or isinstance(raw, bool):
            return 0
        try:
            val = int(raw)
            return val if val >= 0 else 0
        except (TypeError, ValueError):
            return 0

    def _compute_window_tier(self) -> int:
        window = [
            entry
            for w in self.expected_worlds
            for entry in self._world_buffers.get(w, ())
        ]
        if not window:
            return 0
        threshold = math.ceil(len(window) / 2)
        tiers = [self._record_tier_index(rec) for rec in window]
        for cand in sorted(set(tiers), reverse=True):
            if sum(1 for t in tiers if t >= cand) >= threshold:
                return int(cand)
        return 0

    def _rank_key(self, tier_index: int, score: tuple[float, float, float]) -> tuple[Any, ...]:
        if self.tier_gated and self.selection_mode == "gen3_constrained":
            return (int(tier_index), score)
        return (score,)

    def _write_state(
        self,
        *,
        best_score: tuple[float, float, float],
        best_step: int,
        best_tier_index: int,
        window_pass_rate: float,
        mean_reward: float,
        mean_rmse_ct_cm: float,
        mean_az_rms: float,
        episode_idx: int,
        timestamp: str,
    ) -> None:
        state = {
            "selection_mode": self.selection_mode,
            "best_score": [best_score[0], best_score[1], best_score[2]],
            "best_step": int(best_step),
            "best_tier_index": int(best_tier_index),
            "window_pass_rate": float(window_pass_rate) if math.isfinite(window_pass_rate) else None,
            "mean_reward": float(mean_reward) if math.isfinite(mean_reward) else None,
            "mean_rmse_ct_cm": float(mean_rmse_ct_cm) if math.isfinite(mean_rmse_ct_cm) else None,
            "mean_az_rms": float(mean_az_rms) if math.isfinite(mean_az_rms) else None,
            "episode_idx": int(episode_idx),
            "timestamp": timestamp,
        }
        _atomic_write_text(self.state_path, json.dumps(state, indent=2))

    def _load_persistent_state(self) -> None:
        if self.state_path.is_file():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(state, Mapping):
                    ep_idx = _parse_non_negative_int(state.get("episode_idx"))
                    if ep_idx is not None:
                        self.episode_idx = max(self.episode_idx, ep_idx)
                    state_mode = str(state.get("selection_mode") or "gen2_reward")
                    parsed_score = _parse_score(state.get("best_score"))
                    parsed_step = _parse_non_negative_int(state.get("best_step"))
                    parsed_tier = _parse_non_negative_int(state.get("best_tier_index"))
                    if state_mode == self.selection_mode and parsed_score is not None and parsed_step is not None:
                        self.best_score = parsed_score
                        self.best_step = parsed_step
                        self.best_tier_index = 0 if parsed_tier is None else parsed_tier
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                pass

        best_csv_candidate: tuple[tuple[float, float, float], int, EpisodeMetricsRecord] | None = None
        if self.csv_path.is_file() and self.csv_path.stat().st_size > 0:
            try:
                with self.csv_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    reader = csv.DictReader(f)
                    fieldnames = reader.fieldnames
                    if fieldnames:
                        while True:
                            try:
                                row = next(reader)
                            except StopIteration:
                                break
                            except csv.Error:
                                continue
                            record = _parse_csv_row(row, fieldnames)
                            if record is None:
                                continue
                            self.episode_idx = max(self.episode_idx, record.episode_idx)
                            if record.world in self._world_buffers:
                                self._world_buffers[record.world].append(record)
                            if record.is_new_best and record.candidate_score is not None:
                                if best_csv_candidate is None or (record.candidate_score, record.step) > (
                                    best_csv_candidate[0],
                                    best_csv_candidate[1],
                                ):
                                    best_csv_candidate = (record.candidate_score, record.step, record)
            except OSError:
                pass

        best_model_info: dict[str, Any] | None = None
        bm_info_path = self.best_model_dir / "best_info.json"
        if bm_info_path.is_file():
            parsed_bm = _parse_best_info(bm_info_path)
            if parsed_bm is not None:
                self.episode_idx = max(self.episode_idx, parsed_bm["episode_idx"])
                if parsed_bm["selection_mode"] == self.selection_mode:
                    best_model_info = parsed_bm

        best_ckpt_snap: tuple[tuple[Any, ...], int, tuple[float, float, float], int, Path, dict[str, Any]] | None = None
        if self.checkpoints_dir.is_dir():
            for entry in self.checkpoints_dir.iterdir():
                if not entry.is_dir() or not entry.name.startswith("step_"):
                    continue
                info_path = entry / "best_info.json"
                if not info_path.is_file():
                    continue
                info = _parse_best_info(info_path)
                if info is None:
                    continue
                self.episode_idx = max(self.episode_idx, info["episode_idx"])
                if info["selection_mode"] != self.selection_mode:
                    continue
                rank = self._rank_key(info["best_tier_index"], info["score"])
                key = (rank, info["step"])
                if best_ckpt_snap is None or key > (best_ckpt_snap[0], best_ckpt_snap[1]):
                    best_ckpt_snap = (rank, info["step"], info["score"], info["best_tier_index"], entry, info)

        if best_ckpt_snap is not None:
            ckpt_rank, ckpt_step, ckpt_score, ckpt_tier, ckpt_dir, ckpt_info = best_ckpt_snap
            if self.best_score is None or ckpt_rank > self._rank_key(self.best_tier_index, self.best_score):
                self.best_score = ckpt_score
                self.best_step = ckpt_step
                self.best_tier_index = ckpt_tier
                if (
                    best_model_info is None
                    or best_model_info["step"] != ckpt_step
                    or best_model_info["score"] != ckpt_score
                    or best_model_info["best_tier_index"] != ckpt_tier
                ):
                    self._sync_best_model_dir(ckpt_dir)
                self._write_state(
                    best_score=ckpt_score,
                    best_step=ckpt_step,
                    best_tier_index=ckpt_tier,
                    window_pass_rate=ckpt_info["window_pass_rate"],
                    mean_reward=ckpt_info["mean_reward"],
                    mean_rmse_ct_cm=ckpt_info["mean_rmse_ct_cm"],
                    mean_az_rms=ckpt_info["mean_az_rms"],
                    episode_idx=self.episode_idx,
                    timestamp=ckpt_info["timestamp"],
                )

        if best_model_info is not None:
            bm_score = best_model_info["score"]
            bm_step = best_model_info["step"]
            bm_tier = best_model_info["best_tier_index"]
            if self.best_score is None or self._rank_key(bm_tier, bm_score) > self._rank_key(
                self.best_tier_index, self.best_score
            ):
                self.best_score = bm_score
                self.best_step = bm_step
                self.best_tier_index = bm_tier
                self._write_state(
                    best_score=bm_score,
                    best_step=bm_step,
                    best_tier_index=bm_tier,
                    window_pass_rate=best_model_info["window_pass_rate"],
                    mean_reward=best_model_info["mean_reward"],
                    mean_rmse_ct_cm=best_model_info["mean_rmse_ct_cm"],
                    mean_az_rms=best_model_info["mean_az_rms"],
                    episode_idx=self.episode_idx,
                    timestamp=best_model_info["timestamp"],
                )

        if self.best_score is None and best_csv_candidate is not None:
            has_best_model_files = self.best_model_dir.is_dir() and any(
                p.is_file() and not p.name.endswith(".tmp") for p in self.best_model_dir.rglob("*")
            )
            if has_best_model_files:
                csv_score, csv_step, csv_record = best_csv_candidate
                csv_tier = (
                    self._record_tier_index(csv_record)
                    if (self.tier_gated and self.selection_mode == "gen3_constrained")
                    else 0
                )
                self.best_score = csv_score
                self.best_step = csv_step
                self.best_tier_index = csv_tier
                self._write_state(
                    best_score=csv_score,
                    best_step=csv_step,
                    best_tier_index=csv_tier,
                    window_pass_rate=csv_record.window_pass_rate,
                    mean_reward=csv_record.mean_reward,
                    mean_rmse_ct_cm=csv_record.mean_rmse_ct_cm,
                    mean_az_rms=csv_record.mean_az_rms,
                    episode_idx=self.episode_idx,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )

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
                "feasible_pass_rate": sum(1.0 for e in entries if self._record_is_feasible(e)) / n,
                "mean_hv4d": sum(self._record_hv4d_or_barn(e) for e in entries) / n,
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

        if self.selection_mode == "gen3_constrained":
            family_buckets: dict[str, list[float]] = {}
            for w in self.expected_worlds:
                fam = _world_family_group(w)
                family_buckets.setdefault(fam, []).append(per_world[w]["feasible_pass_rate"])
            worst_group_feasible_pass = min(sum(vals) / len(vals) for vals in family_buckets.values())
            overall_feasible_pass = sum(per_world[w]["feasible_pass_rate"] for w in self.expected_worlds) / nw
            mean_hv4d = sum(per_world[w]["mean_hv4d"] for w in self.expected_worlds) / nw
            score = (round(worst_group_feasible_pass, 6), round(overall_feasible_pass, 6), float(mean_hv4d))
        else:
            score = (round(window_pass_rate, 6), float(mean_reward), float(-mean_az_rms))
        return True, window_pass_rate, mean_reward, mean_rmse_ct_cm, mean_az_rms, per_world, score

    def _save_best_snapshot(
        self,
        *,
        step: int,
        episode_idx: int,
        candidate_score: tuple[float, float, float],
        candidate_tier_index: int,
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
                "selection_mode": self.selection_mode,
                "best_tier_index": int(candidate_tier_index),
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
        self._write_state(
            best_score=candidate_score,
            best_step=step,
            best_tier_index=candidate_tier_index,
            window_pass_rate=window_pass_rate,
            mean_reward=mean_reward,
            mean_rmse_ct_cm=mean_rmse_ct_cm,
            mean_az_rms=mean_az_rms,
            episode_idx=episode_idx,
            timestamp=timestamp,
        )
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
        scored: list[tuple[tuple[Any, ...], Path]] = []
        for entry in self.checkpoints_dir.iterdir():
            if not entry.is_dir() or not entry.name.startswith("step_"):
                continue
            info_path = entry / "best_info.json"
            if not info_path.is_file():
                continue
            info = _parse_best_info(info_path)
            if info is None:
                continue
            scored.append(((self._rank_key(info["best_tier_index"], info["score"]), int(info["step"])), entry))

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
        needs_newline = False
        if self.csv_path.exists() and self.csv_path.stat().st_size > 0:
            with self.csv_path.open("rb") as fb:
                fb.seek(-1, os.SEEK_END)
                needs_newline = fb.read(1) != b"\n"
        with self.csv_path.open("a", encoding="utf-8", newline="") as f:
            if needs_newline:
                f.write("\n")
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
        *,
        feasible: bool | None = None,
        hv4d: float | None = None,
        avg_speed_m_s: float | None = None,
        barn_score: float | None = None,
        vdv_z_iso: float | None = None,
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

        merged_extra: dict[str, Any] | None = dict(extra) if extra is not None else None
        explicit_gen3: dict[str, Any] = {}
        if feasible is not None:
            explicit_gen3["feasible"] = bool(feasible)
        if hv4d is not None:
            explicit_gen3["hv4d"] = float(hv4d)
        if avg_speed_m_s is not None:
            explicit_gen3["avg_speed_m_s"] = float(avg_speed_m_s)
        if barn_score is not None:
            explicit_gen3["barn_score"] = float(barn_score)
        if vdv_z_iso is not None:
            explicit_gen3["vdv_z_iso"] = float(vdv_z_iso)
        if explicit_gen3:
            merged_extra = {**(merged_extra or {}), **explicit_gen3}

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
            extra=merged_extra,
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
            window_tier = (
                self._compute_window_tier()
                if (self.tier_gated and self.selection_mode == "gen3_constrained")
                else 0
            )
            if self.best_score is None or self._rank_key(window_tier, candidate_score) > self._rank_key(
                self.best_tier_index, self.best_score
            ):
                self._save_best_snapshot(
                    step=step_i,
                    episode_idx=next_ep_idx,
                    candidate_score=candidate_score,
                    candidate_tier_index=window_tier,
                    window_pass_rate=window_pass_rate,
                    mean_reward=mean_reward,
                    mean_rmse_ct_cm=mean_rmse_ct_cm,
                    mean_az_rms=mean_az_rms,
                    per_world=per_world,
                    extra=merged_extra,
                    checkpoint_saver=checkpoint_saver,
                )
                self.best_score = candidate_score
                self.best_step = step_i
                self.best_tier_index = window_tier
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
            extra=merged_extra,
        )
        self._append_csv_row(record)
        return record


__all__ = [
    "BestConvergenceTracker",
    "CSV_COLUMNS",
    "EpisodeMetricsRecord",
    "EpisodeRecord",
]
