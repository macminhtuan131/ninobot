"""NinoAI Gen 3 ISO 2631-1 comfort, feasibility, BARN, hypervolume, and statistical criteria."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Mapping, Sequence
import warnings

import numpy as np
from scipy import signal, stats

NOMINAL_MASS_KG: float = 5.5905812676
GRAVITY: float = 9.81
WHEEL_RADIUS_M: float = 0.0625
V_CRUISE_M_S: float = 0.75
CORRIDOR_LIMIT_CM: float = 20.0
HV_NADIR_REF: tuple[float, float, float, float] = (15.0, 80.0, 45.0, 0.80)


def _check_finite_bound(name: str, value: float, *, allow_zero: bool = False) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if allow_zero:
        if val < 0.0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
    else:
        if val <= 0.0:
            raise ValueError(f"{name} must be > 0, got {value!r}")
    return val


@dataclass(frozen=True)
class FeasibilitySpec:
    """Hard operational constraints separating feasible episodes from slow/saturated passes."""

    v_floor_m_s: float = 0.55
    corridor_cm: float = CORRIDOR_LIMIT_CM
    sat_cap_pct: float = 25.0
    hold_cap_pct: float = 2.0
    min_progress_m: float = 10.5

    def __post_init__(self) -> None:
        object.__setattr__(self, "v_floor_m_s", _check_finite_bound("v_floor_m_s", self.v_floor_m_s))
        object.__setattr__(self, "corridor_cm", _check_finite_bound("corridor_cm", self.corridor_cm))
        object.__setattr__(self, "sat_cap_pct", _check_finite_bound("sat_cap_pct", self.sat_cap_pct))
        object.__setattr__(
            self, "hold_cap_pct", _check_finite_bound("hold_cap_pct", self.hold_cap_pct, allow_zero=True)
        )
        object.__setattr__(self, "min_progress_m", _check_finite_bound("min_progress_m", self.min_progress_m))


@dataclass(frozen=True)
class Gen3EpisodeMetrics:
    """Gen 3 episode-level comfort, safety, efficiency, and multi-objective hypervolume metrics."""

    vdv_z_iso: float
    vdv_total_iso: float
    mtvv_z_iso: float
    cf_z_iso: float
    cf_z_raw: float
    aw_z_rms: float
    ct_p95_cm: float
    ct_cvar95_cm: float
    corridor_margin_cm: float
    t_rec_mean_s: float
    t_rec_max_s: float
    shock_event_count: float
    mech_energy_j: float
    cot: float
    wheel_slip_mean: float
    wheel_slip_p95: float
    barn_score: float
    feasible: bool
    constraint_viol: float
    viol_reasons: tuple[str, ...]
    hv4d: float

    def to_metrics_dict(self) -> dict[str, Any]:
        """Convert metrics to a JSON-friendly dictionary."""
        out = asdict(self)
        out["viol_reasons"] = list(self.viol_reasons)
        return out


def iso2631_filters(fs: float = 50.0) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """Build discrete ISO 2631-1 Wk (vertical) and Wd (horizontal) bilinear IIR filters."""
    fs_f = _check_finite_bound("fs", fs)
    w1 = 2.0 * math.pi * 0.4
    q1 = 1.0 / math.sqrt(2.0)
    b_h, a_h = [1.0, 0.0, 0.0], [1.0, w1 / q1, w1 * w1]

    w3 = 2.0 * math.pi * 12.5
    w4 = 2.0 * math.pi * 12.5
    q4 = 0.63
    b_tk, a_tk = [w4 * w4 / w3, w4 * w4], [1.0, w4 / q4, w4 * w4]
    w5 = 2.0 * math.pi * 2.37
    q5 = 0.91
    w6 = 2.0 * math.pi * 3.35
    q6 = 0.91
    b_sk, a_sk = [1.0, w5 / q5, w5 * w5], [1.0, w6 / q6, w6 * w6]
    b_wk = np.convolve(np.convolve(b_h, b_tk), b_sk)
    a_wk = np.convolve(np.convolve(a_h, a_tk), a_sk)
    bk, ak = signal.bilinear(b_wk, a_wk, fs=fs_f)

    w3d = 2.0 * math.pi * 2.0
    w4d = 2.0 * math.pi * 2.0
    b_td, a_td = [w4d * w4d / w3d, w4d * w4d], [1.0, w4d / q4, w4d * w4d]
    b_wd = np.convolve(b_h, b_td)
    a_wd = np.convolve(a_h, a_td)
    bd, ad = signal.bilinear(b_wd, a_wd, fs=fs_f)
    return ((bk, ak), (bd, ad))


def compute_gen3_waveform_metrics(
    imu_t: Sequence[float] | np.ndarray,
    ax: Sequence[float] | np.ndarray,
    ay: Sequence[float] | np.ndarray,
    az: Sequence[float] | np.ndarray,
    pose_t: Sequence[float] | np.ndarray,
    ct_m: Sequence[float] | np.ndarray,
    yaw_err_rad: Sequence[float] | np.ndarray,
    v_body: Sequence[float] | np.ndarray,
    ctrl_t: Sequence[float] | np.ndarray,
    tau_l: Sequence[float] | np.ndarray,
    tau_r: Sequence[float] | np.ndarray,
    w_l: Sequence[float] | np.ndarray,
    w_r: Sequence[float] | np.ndarray,
    progress_m: float,
    wheel_radius: float = WHEEL_RADIUS_M,
    robot_mass_kg: float = NOMINAL_MASS_KG,
    gravity: float = GRAVITY,
    corridor_cm: float = CORRIDOR_LIMIT_CM,
) -> dict[str, float]:
    """Compute ISO 2631-1 vibration dose, CT tail, shock recovery, CoT, and slip metrics."""
    imu_t_arr = np.asarray(imu_t, dtype=np.float64)
    ax_arr = np.asarray(ax, dtype=np.float64)
    ay_arr = np.asarray(ay, dtype=np.float64)
    az_arr = np.asarray(az, dtype=np.float64)
    pose_t_arr = np.asarray(pose_t, dtype=np.float64)
    ct_m_arr = np.asarray(ct_m, dtype=np.float64)
    yaw_arr = np.asarray(yaw_err_rad, dtype=np.float64)
    v_body_arr = np.asarray(v_body, dtype=np.float64)
    ctrl_t_arr = np.asarray(ctrl_t, dtype=np.float64)
    tau_l_arr = np.asarray(tau_l, dtype=np.float64)
    tau_r_arr = np.asarray(tau_r, dtype=np.float64)
    w_l_arr = np.asarray(w_l, dtype=np.float64)
    w_r_arr = np.asarray(w_r, dtype=np.float64)

    out: dict[str, float] = {}
    if imu_t_arr.size >= 10 and (imu_t_arr[-1] - imu_t_arr[0]) > 0.2:
        _, idx = np.unique(imu_t_arr, return_index=True)
        t_u = imu_t_arr[idx]
        if t_u.size >= 10 and (t_u[-1] - t_u[0]) > 0.2:
            ax_u, ay_u, az_u = ax_arr[idx], ay_arr[idx], az_arr[idx]
            fs = 50.0
            dt = 1.0 / fs
            t_grid = np.arange(t_u[0], t_u[-1], dt)
            ax_g = np.interp(t_grid, t_u, ax_u)
            ay_g = np.interp(t_grid, t_u, ay_u)
            az_g = np.interp(t_grid, t_u, az_u)

            (bk, ak), (bd, ad) = iso2631_filters(fs=fs)
            aw_x = signal.lfilter(bd, ad, ax_g)
            aw_y = signal.lfilter(bd, ad, ay_g)
            aw_z = signal.lfilter(bk, ak, az_g)

            aw_z_rms = float(np.sqrt(np.mean(aw_z ** 2)))
            aw_z_peak = float(np.max(np.abs(aw_z)))
            az_raw_rms = float(np.sqrt(np.mean(az_g ** 2)))
            az_raw_peak = float(np.max(np.abs(az_g)))

            vdv_x = float(np.power(np.sum(aw_x ** 4) * dt, 0.25))
            vdv_y = float(np.power(np.sum(aw_y ** 4) * dt, 0.25))
            vdv_z = float(np.power(np.sum(aw_z ** 4) * dt, 0.25))
            vdv_total = float(np.power((1.4 * vdv_x) ** 4 + (1.4 * vdv_y) ** 4 + vdv_z ** 4, 0.25))
            vdv_z_raw = float(np.power(np.sum(az_g ** 4) * dt, 0.25))

            win = max(1, int(round(1.0 * fs)))
            if aw_z.size >= win:
                csum = np.cumsum(np.insert(aw_z ** 2, 0, 0.0))
                run_rms = np.sqrt((csum[win:] - csum[:-win]) / win)
                mtvv_z = float(np.max(run_rms))
            else:
                mtvv_z = aw_z_rms

            out.update(
                {
                    "aw_z_rms": aw_z_rms,
                    "aw_z_peak": aw_z_peak,
                    "cf_z_iso": float(aw_z_peak / aw_z_rms) if aw_z_rms > 1e-9 else 0.0,
                    "cf_z_raw": float(az_raw_peak / az_raw_rms) if az_raw_rms > 1e-9 else 0.0,
                    "vdv_z_iso": vdv_z,
                    "vdv_total_iso": vdv_total,
                    "vdv_z_raw": vdv_z_raw,
                    "mtvv_z_iso": mtvv_z,
                }
            )
        else:
            for k in (
                "aw_z_rms",
                "aw_z_peak",
                "cf_z_iso",
                "cf_z_raw",
                "vdv_z_iso",
                "vdv_total_iso",
                "vdv_z_raw",
                "mtvv_z_iso",
            ):
                out[k] = float("nan")
    else:
        for k in (
            "aw_z_rms",
            "aw_z_peak",
            "cf_z_iso",
            "cf_z_raw",
            "vdv_z_iso",
            "vdv_total_iso",
            "vdv_z_raw",
            "mtvv_z_iso",
        ):
            out[k] = float("nan")

    if pose_t_arr.size >= 5 and ct_m_arr.size == pose_t_arr.size:
        abs_ct = np.abs(ct_m_arr)
        p95 = float(np.percentile(abs_ct, 95))
        tail = abs_ct[abs_ct >= p95]
        cvar95 = float(np.mean(tail)) if tail.size > 0 else p95
        out["ct_p95_cm"] = 100.0 * p95
        out["ct_cvar95_cm"] = 100.0 * cvar95
        out["ct_max_cm"] = 100.0 * float(np.max(abs_ct))
        out["corridor_margin_cm"] = float(corridor_cm) - out["ct_max_cm"]
    else:
        out["ct_p95_cm"] = float("nan")
        out["ct_cvar95_cm"] = float("nan")
        out["ct_max_cm"] = float("nan")
        out["corridor_margin_cm"] = float("nan")

    if imu_t_arr.size >= 10 and pose_t_arr.size >= 5 and ct_m_arr.size == pose_t_arr.size and yaw_arr.size == pose_t_arr.size:
        shock_idx = np.where(np.abs(az_arr) > 5.0)[0]
        event_times: list[float] = []
        last_ev = -1e9
        for i in shock_idx:
            t_ev = float(imu_t_arr[i])
            if t_ev - last_ev >= 0.5:
                event_times.append(t_ev)
                last_ev = t_ev
        rec_times: list[float] = []
        yaw_thresh = math.radians(5.0)
        for t_ev in event_times:
            post = np.where(pose_t_arr >= t_ev)[0]
            if post.size == 0:
                continue
            ok = (np.abs(ct_m_arr[post]) < 0.05) & (np.abs(yaw_arr[post]) < yaw_thresh)
            found: float | None = None
            for k_idx in range(post.size):
                if ok[k_idx]:
                    t_cand = float(pose_t_arr[post[k_idx]])
                    w_mask = (pose_t_arr[post] >= t_cand) & (pose_t_arr[post] <= t_cand + 0.15)
                    if np.all(ok[w_mask]):
                        found = max(0.0, t_cand - t_ev)
                        break
            if found is None:
                found = max(0.0, float(pose_t_arr[-1]) - t_ev)
            rec_times.append(found)
        out["shock_event_count"] = float(len(event_times))
        out["t_rec_mean_s"] = float(np.mean(rec_times)) if rec_times else 0.0
        out["t_rec_max_s"] = float(np.max(rec_times)) if rec_times else 0.0
    else:
        out["shock_event_count"] = 0.0
        out["t_rec_mean_s"] = float("nan")
        out["t_rec_max_s"] = float("nan")

    if ctrl_t_arr.size >= 2 and math.isfinite(progress_m) and progress_m > 0.1:
        _, c_idx = np.unique(ctrl_t_arr, return_index=True)
        ct_u = ctrl_t_arr[c_idx]
        tl_u = tau_l_arr[c_idx]
        tr_u = tau_r_arr[c_idx]
        wl_u = w_l_arr[c_idx]
        wr_u = w_r_arr[c_idx]
        dt_c = np.diff(ct_u, prepend=ct_u[0])
        if dt_c.size > 1:
            dt_c[0] = dt_c[1]
        dt_c = np.clip(dt_c, 0.0, 0.2)
        mech_power = np.abs(tl_u * wl_u) + np.abs(tr_u * wr_u)
        mech_energy_j = float(np.sum(mech_power * dt_c))
        cot = mech_energy_j / (float(robot_mass_kg) * float(gravity) * float(progress_m))
        out["mech_energy_j"] = mech_energy_j
        out["cot"] = float(cot)

        v_body_aligned: np.ndarray | None = None
        if v_body_arr.size == ctrl_t_arr.size:
            v_body_aligned = v_body_arr[c_idx]
        elif v_body_arr.size >= 2 and pose_t_arr.size == v_body_arr.size:
            _, p_idx = np.unique(pose_t_arr, return_index=True)
            if p_idx.size >= 2:
                v_body_aligned = np.interp(ct_u, pose_t_arr[p_idx], v_body_arr[p_idx])

        if v_body_aligned is not None:
            v_wheel = float(wheel_radius) * 0.5 * (wl_u + wr_u)
            slip = np.abs(v_wheel - v_body_aligned) / np.maximum(np.abs(v_wheel), 0.05)
            out["wheel_slip_mean"] = float(np.mean(slip))
            out["wheel_slip_p95"] = float(np.percentile(slip, 95))
        else:
            out["wheel_slip_mean"] = float("nan")
            out["wheel_slip_p95"] = float("nan")
    else:
        out["mech_energy_j"] = float("nan")
        out["cot"] = float("nan")
        out["wheel_slip_mean"] = float("nan")
        out["wheel_slip_p95"] = float("nan")

    return out


def compute_barn_score(
    mission_pass: bool,
    progress_m: float,
    duration_s: float,
    v_cruise: float = V_CRUISE_M_S,
) -> float:
    """Compute BARN speed-adjusted navigation score in [0, 1]."""
    if (
        not mission_pass
        or not math.isfinite(progress_m)
        or not math.isfinite(duration_s)
        or not math.isfinite(v_cruise)
        or progress_m <= 0.0
        or duration_s <= 0.0
        or v_cruise <= 0.0
    ):
        return 0.0
    ot = float(progress_m) / float(v_cruise)
    clipped_at = min(max(float(duration_s), 1.0 * ot), 4.0 * ot)
    return float(ot / clipped_at)


def evaluate_feasibility(
    mission_pass: bool,
    ct_max_cm: float,
    v_avg: float,
    sat_pct: float,
    safety_hold_pct: float,
    spec: FeasibilitySpec = FeasibilitySpec(),
    *,
    progress_m: float | None = None,
) -> tuple[bool, float, tuple[str, ...]]:
    """Evaluate hard feasibility constraints and normalized constraint violation."""
    reasons: list[str] = []
    viol = 0.0
    if not mission_pass:
        reasons.append("fail")
        viol += 1.0
    if progress_m is not None and mission_pass:
        if not math.isfinite(progress_m) or float(progress_m) < spec.min_progress_m:
            reasons.append("min_progress")
            viol += (
                max(0.0, (spec.min_progress_m - float(progress_m)) / spec.min_progress_m)
                if math.isfinite(progress_m)
                else 1.0
            )
    if not math.isfinite(ct_max_cm) or float(ct_max_cm) > spec.corridor_cm:
        reasons.append("ct_max")
        viol += (
            max(0.0, (float(ct_max_cm) - spec.corridor_cm) / spec.corridor_cm)
            if math.isfinite(ct_max_cm)
            else 1.0
        )
    if not math.isfinite(v_avg) or float(v_avg) < spec.v_floor_m_s:
        reasons.append("speed")
        viol += (
            max(0.0, (spec.v_floor_m_s - float(v_avg)) / spec.v_floor_m_s)
            if math.isfinite(v_avg)
            else 1.0
        )
    if math.isfinite(sat_pct) and float(sat_pct) > spec.sat_cap_pct:
        reasons.append("sat")
        viol += (float(sat_pct) - spec.sat_cap_pct) / spec.sat_cap_pct
    if math.isfinite(safety_hold_pct) and float(safety_hold_pct) > spec.hold_cap_pct:
        reasons.append("hold")
        viol += (float(safety_hold_pct) - spec.hold_cap_pct) / max(spec.hold_cap_pct, 1.0)
    return (len(reasons) == 0, float(viol), tuple(reasons))


def compute_hv4d_point(
    ct_p95_cm: float,
    vdv_z_iso: float,
    duration_s: float,
    cot: float,
    nadir: tuple[float, float, float, float] = HV_NADIR_REF,
    *,
    mission_pass: bool = True,
) -> float:
    """Compute single-episode 4D dominated hypervolume against normalized nadir reference."""
    if not mission_pass:
        return 0.0
    vals = (float(ct_p95_cm), float(vdv_z_iso), float(duration_s), float(cot))
    if not all(math.isfinite(v) for v in vals):
        return 0.0
    nadir_arr = np.asarray(nadir, dtype=np.float64)
    if nadir_arr.shape != (4,) or not np.all(np.isfinite(nadir_arr)) or np.any(nadir_arr <= 0.0):
        raise ValueError(f"nadir must contain 4 finite positive numbers, got {nadir!r}")
    norm_vec = np.asarray(vals, dtype=np.float64) / nadir_arr
    clipped = np.clip(norm_vec, 0.0, 1.0)
    return float(np.prod(1.0 - clipped))


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float, float]:
    """Return (pct, ci_low_pct, ci_high_pct) Wilson score binomial confidence interval."""
    if n <= 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(max(0.0, (p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return (100.0 * p, 100.0 * max(0.0, center - half), 100.0 * min(1.0, center + half))


def iqm(values: Sequence[float] | np.ndarray) -> float:
    """Compute interquartile mean (middle 50% sorted observations)."""
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return float("nan")
    if arr.size < 4:
        return float(np.mean(arr))
    s = np.sort(arr)
    n = s.size
    lo = int(math.floor(0.25 * n))
    hi = int(math.ceil(0.75 * n))
    mid = s[lo:hi]
    return float(np.mean(mid)) if mid.size > 0 else float(np.mean(s))


def stratified_bootstrap_iqm_ci(
    groups: Mapping[str, Sequence[float]],
    n_boot: int = 5000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Compute (iqm, ci_low, ci_high) via stratified bootstrap over terrain/split groups."""
    valid_groups = [
        np.asarray([float(v) for v in vs if math.isfinite(float(v))], dtype=np.float64)
        for vs in groups.values()
    ]
    valid_groups = [g for g in valid_groups if g.size > 0]
    if not valid_groups:
        return (float("nan"), float("nan"), float("nan"))
    pt = iqm(np.concatenate(valid_groups))
    rng = np.random.default_rng(seed)
    boots = np.empty(int(n_boot), dtype=np.float64)
    for i in range(int(n_boot)):
        sample = np.concatenate([rng.choice(g, size=g.size, replace=True) for g in valid_groups])
        boots[i] = iqm(sample)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return (float(pt), float(lo), float(hi))


def prob_improvement_ci(
    x: Sequence[float] | np.ndarray,
    y: Sequence[float] | np.ndarray,
    higher_is_better: bool = True,
    n_boot: int = 5000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Compute Mann-Whitney probability of improvement P(X > Y) with bootstrap 95% CI."""
    x_arr = np.asarray(x, dtype=np.float64)
    y_arr = np.asarray(y, dtype=np.float64)
    x_arr = x_arr[np.isfinite(x_arr)]
    y_arr = y_arr[np.isfinite(y_arr)]
    if x_arr.size == 0 or y_arr.size == 0:
        return (float("nan"), float("nan"), float("nan"))

    def _p(a: np.ndarray, b: np.ndarray) -> float:
        diff = a[:, None] - b[None, :]
        if not higher_is_better:
            diff = -diff
        return float(np.mean((diff > 0).astype(np.float64) + 0.5 * (diff == 0).astype(np.float64)))

    pt = _p(x_arr, y_arr)
    rng = np.random.default_rng(seed)
    boots = np.empty(int(n_boot), dtype=np.float64)
    for i in range(int(n_boot)):
        boots[i] = _p(
            rng.choice(x_arr, size=x_arr.size, replace=True),
            rng.choice(y_arr, size=y_arr.size, replace=True),
        )
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return (pt, float(lo), float(hi))


def paired_wilcoxon_holm(
    metrics_pairs: Mapping[str, tuple[Sequence[float], Sequence[float]]],
) -> dict[str, dict[str, float | None]]:
    """Run paired Wilcoxon signed-rank tests with Holm-Bonferroni correction across metrics."""
    out: dict[str, dict[str, float | None]] = {}
    raw_pvals: list[tuple[str, float]] = []

    for name, (xs, ys) in metrics_pairs.items():
        x_arr = np.asarray(xs, dtype=np.float64)
        y_arr = np.asarray(ys, dtype=np.float64)
        if x_arr.shape != y_arr.shape:
            raise ValueError(f"Metric {name!r} pair lengths mismatch: {x_arr.shape} vs {y_arr.shape}")
        mask = np.isfinite(x_arr) & np.isfinite(y_arr)
        x_clean = x_arr[mask]
        y_clean = y_arr[mask]
        diffs = x_clean - y_clean
        n_pairs = int(diffs.size)
        n_nonzero = int(np.sum(diffs != 0.0))
        median_diff = float(np.median(diffs)) if n_pairs > 0 else None

        if n_pairs < 5 or n_nonzero == 0:
            out[str(name)] = {
                "n": float(n_pairs),
                "n_nonzero": float(n_nonzero),
                "median_diff": median_diff,
                "statistic": None,
                "p_raw": None,
                "p_holm": None,
            }
            continue

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            res = stats.wilcoxon(x_clean, y_clean, zero_method="wilcox")
        stat_f = float(res.statistic)
        p_raw = float(res.pvalue)
        if not math.isfinite(p_raw):
            out[str(name)] = {
                "n": float(n_pairs),
                "n_nonzero": float(n_nonzero),
                "median_diff": median_diff,
                "statistic": None,
                "p_raw": None,
                "p_holm": None,
            }
            continue

        out[str(name)] = {
            "n": float(n_pairs),
            "n_nonzero": float(n_nonzero),
            "median_diff": median_diff,
            "statistic": stat_f,
            "p_raw": p_raw,
            "p_holm": p_raw,
        }
        raw_pvals.append((str(name), p_raw))

    if raw_pvals:
        raw_pvals.sort(key=lambda item: item[1])
        m = len(raw_pvals)
        running = 0.0
        for rank, (name, pv) in enumerate(raw_pvals):
            adj = min(1.0, max(running, pv * (m - rank)))
            running = adj
            out[name]["p_holm"] = float(adj)

    return out


__all__ = [
    "CORRIDOR_LIMIT_CM",
    "FeasibilitySpec",
    "GRAVITY",
    "Gen3EpisodeMetrics",
    "HV_NADIR_REF",
    "NOMINAL_MASS_KG",
    "V_CRUISE_M_S",
    "WHEEL_RADIUS_M",
    "compute_barn_score",
    "compute_gen3_waveform_metrics",
    "compute_hv4d_point",
    "evaluate_feasibility",
    "iqm",
    "iso2631_filters",
    "paired_wilcoxon_holm",
    "prob_improvement_ci",
    "stratified_bootstrap_iqm_ci",
    "wilson_ci",
]
