from __future__ import annotations

from dataclasses import dataclass
import math

from .contracts import TerrainExperienceEntry, is_finite_number


@dataclass(frozen=True)
class TerrainQueryResult:
    found: bool
    entry: TerrainExperienceEntry | None
    stale: bool
    age_s: float | None
    confidence: float


class TerrainMemoryStore:
    def __init__(
        self,
        *,
        cell_size_m: float = 0.25,
        num_direction_bins: int = 8,
        max_age_s: float = 600.0,
        min_samples_confident: int = 3,
    ) -> None:
        if not (is_finite_number(cell_size_m) and cell_size_m > 0.0):
            raise ValueError("cell_size_m must be finite and positive")
        if type(num_direction_bins) is not int or num_direction_bins < 1:
            raise ValueError("num_direction_bins must be an integer >= 1")
        if not (is_finite_number(max_age_s) and max_age_s > 0.0):
            raise ValueError("max_age_s must be finite and positive")
        if type(min_samples_confident) is not int or min_samples_confident < 1:
            raise ValueError("min_samples_confident must be an integer >= 1")

        self.cell_size_m = float(cell_size_m)
        self.num_direction_bins = int(num_direction_bins)
        self.max_age_s = float(max_age_s)
        self.min_samples_confident = int(min_samples_confident)
        self._entries: dict[tuple[int, int, int], TerrainExperienceEntry] = {}

    def quantize_pose(self, x_m: float, y_m: float, heading_rad: float) -> tuple[int, int, int]:
        if not all(is_finite_number(v) for v in (x_m, y_m, heading_rad)):
            raise ValueError("Pose coordinates must be finite")
        cell_x = int(math.floor(float(x_m) / self.cell_size_m))
        cell_y = int(math.floor(float(y_m) / self.cell_size_m))
        wrapped = float(heading_rad) % (2.0 * math.pi)
        direction_bin = int(math.floor(wrapped / (2.0 * math.pi) * self.num_direction_bins)) % self.num_direction_bins
        return (cell_x, cell_y, direction_bin)

    def put(self, entry: TerrainExperienceEntry) -> None:
        if not (0 <= entry.direction_bin < self.num_direction_bins):
            raise ValueError(f"direction_bin must lie in [0, {self.num_direction_bins - 1}]")
        key = (entry.cell_x, entry.cell_y, entry.direction_bin)
        self._entries[key] = entry

    def get(self, cell_x: int, cell_y: int, direction_bin: int) -> TerrainExperienceEntry | None:
        return self._entries.get((int(cell_x), int(cell_y), int(direction_bin)))

    def delete(self, cell_x: int, cell_y: int, direction_bin: int) -> bool:
        return self._entries.pop((int(cell_x), int(cell_y), int(direction_bin)), None) is not None

    def record(
        self,
        x_m: float,
        y_m: float,
        heading_rad: float,
        *,
        timestamp_s: float,
        traversability_score: float,
        mean_vertical_impact_m_s2: float,
        recommended_alpha: float,
        epistemic_uncertainty: float,
        surface_tag: str = "unknown",
    ) -> TerrainExperienceEntry:
        key = self.quantize_pose(x_m, y_m, heading_rad)
        existing = self._entries.get(key)
        if existing is None:
            entry = TerrainExperienceEntry(
                cell_x=key[0],
                cell_y=key[1],
                direction_bin=key[2],
                timestamp_s=float(timestamp_s),
                traversability_score=float(traversability_score),
                mean_vertical_impact_m_s2=float(mean_vertical_impact_m_s2),
                recommended_alpha=float(recommended_alpha),
                epistemic_uncertainty=float(epistemic_uncertainty),
                sample_count=1,
                surface_tag=surface_tag,
            )
        else:
            n_prev = existing.sample_count
            n_new = n_prev + 1
            entry = TerrainExperienceEntry(
                cell_x=key[0],
                cell_y=key[1],
                direction_bin=key[2],
                timestamp_s=max(existing.timestamp_s, float(timestamp_s)),
                traversability_score=(existing.traversability_score * n_prev + float(traversability_score)) / n_new,
                mean_vertical_impact_m_s2=(
                    existing.mean_vertical_impact_m_s2 * n_prev + float(mean_vertical_impact_m_s2)
                )
                / n_new,
                recommended_alpha=(existing.recommended_alpha * n_prev + float(recommended_alpha)) / n_new,
                epistemic_uncertainty=(existing.epistemic_uncertainty * n_prev + float(epistemic_uncertainty)) / n_new,
                sample_count=n_new,
                surface_tag=surface_tag if surface_tag != "unknown" else existing.surface_tag,
            )
        self._entries[key] = entry
        return entry

    def query(
        self,
        x_m: float,
        y_m: float,
        heading_rad: float,
        *,
        now_s: float,
    ) -> TerrainQueryResult:
        if not is_finite_number(now_s):
            raise ValueError("now_s must be finite")
        key = self.quantize_pose(x_m, y_m, heading_rad)
        entry = self._entries.get(key)
        if entry is None:
            return TerrainQueryResult(found=False, entry=None, stale=True, age_s=None, confidence=0.0)

        age = max(0.0, float(now_s) - entry.timestamp_s)
        stale = age > self.max_age_s
        if stale:
            return TerrainQueryResult(found=True, entry=entry, stale=True, age_s=age, confidence=0.0)

        recency = max(0.0, 1.0 - age / self.max_age_s)
        sample_factor = min(1.0, entry.sample_count / self.min_samples_confident)
        uncertainty_factor = 1.0 / (1.0 + entry.epistemic_uncertainty)
        confidence = float(max(0.0, min(1.0, recency * sample_factor * uncertainty_factor)))
        return TerrainQueryResult(found=True, entry=entry, stale=False, age_s=age, confidence=confidence)

    def prune_stale(self, now_s: float) -> int:
        if not is_finite_number(now_s):
            raise ValueError("now_s must be finite")
        stale_keys = [
            key
            for key, entry in self._entries.items()
            if (float(now_s) - entry.timestamp_s) > self.max_age_s
        ]
        for key in stale_keys:
            del self._entries[key]
        return len(stale_keys)

    def clear(self) -> None:
        self._entries.clear()

    def entries(self) -> tuple[TerrainExperienceEntry, ...]:
        return tuple(self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)


__all__ = ["TerrainMemoryStore", "TerrainQueryResult"]
