"""Causal 2D [dv, dyaw] residual projection and corridor reward contract (v5).

Isolated from frozen v4 artifacts. Fixes float tolerance in envelope checks,
raises wheel slew/yaw authority for diagonal cables, and adds bounded 2D
bidirectional speed + yaw residual projection with clean stop-fade at zero.
"""
from dataclasses import asdict, dataclass, fields
from enum import Enum
import hashlib
import json
import math
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import yaml

CONTRACT_ID = "nino_recovery_2d_residual_v5_1_software_contract"
RELEASE = "software_contract_only"
EPS = 1e-12
ROUNDTRIP_EPS = 1e-9


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _positive(obj):
    for field in fields(obj):
        value = getattr(obj, field.name)
        if not _number(value) or value <= 0:
            raise ValueError(f"Invalid positive field {field.name}")


def _strict(mapping, allowed):
    expected = set(allowed)
    if not isinstance(mapping, Mapping) or set(mapping) != expected:
        raise ValueError("Configuration fields must match schema exactly")


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _clamp(value, low, high):
    return min(high, max(low, value))


@dataclass(frozen=True)
class Residual2DSettings:
    max_speed_delta_m_s: float = 0.05
    max_yaw_delta_rad_s: float = 0.40
    wheel_speed_m_s: float = 0.45
    forward_m_s: float = 0.40
    yaw_rad_s: float = 1.00
    nominal_yaw_rad_s: float = 0.55
    wheel_acceleration_m_s2: float = 0.80
    separation_m: float = 0.34273666
    stop_fade_speed_m_s: float = 0.05
    maximum_source_age_s: float = 0.04
    maximum_command_age_s: float = 0.2
    maximum_interval_s: float = 0.15
    history_frames: int = 5

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name == "history_frames":
                if type(value) is not int or value < 1:
                    raise ValueError("history_frames must be positive int")
            elif not _number(value) or value <= 0:
                raise ValueError(f"Invalid positive field {field.name}")
        if self.forward_m_s > self.wheel_speed_m_s:
            raise ValueError("Forward cap cannot exceed wheel speed cap")
        if self.nominal_yaw_rad_s > self.yaw_rad_s:
            raise ValueError("Nominal yaw cap cannot exceed total yaw cap")
        if self.max_speed_delta_m_s >= self.forward_m_s:
            raise ValueError("Speed residual delta must stay below forward cap")
        if self.max_yaw_delta_rad_s >= self.yaw_rad_s:
            raise ValueError("Yaw residual delta must stay below total yaw cap")


@dataclass(frozen=True)
class ProjectionState:
    baseline_wheel_m_s: tuple[float, float] = (0.0, 0.0)
    final_wheel_m_s: tuple[float, float] = (0.0, 0.0)
    baseline_latched: bool = False
    final_latched: bool = False

    def __post_init__(self):
        for name in ("baseline_wheel_m_s", "final_wheel_m_s"):
            pair = getattr(self, name)
            if not isinstance(pair, tuple) or len(pair) != 2 or not all(_number(x) for x in pair):
                raise ValueError(f"Invalid wheel pair {name}")
        if type(self.baseline_latched) is not bool or type(self.final_latched) is not bool:
            raise ValueError("Latch flags must be booleans")

    def to_dict(self):
        return dict(
            baseline_wheel_m_s=list(self.baseline_wheel_m_s),
            final_wheel_m_s=list(self.final_wheel_m_s),
            baseline_latched=self.baseline_latched,
            final_latched=self.final_latched,
        )


def _wheels_to_body(pair, separation_m):
    return (pair[0] + pair[1]) / 2.0, (pair[1] - pair[0]) / separation_m


def _body_to_wheels(v, yaw, separation_m):
    half = yaw * separation_m / 2.0
    return (v - half, v + half)


def _state_in_envelope(state, settings):
    for pair in (state.baseline_wheel_m_s, state.final_wheel_m_s):
        v, yaw = _wheels_to_body(pair, settings.separation_m)
        if (
            max(abs(pair[0]), abs(pair[1])) > settings.wheel_speed_m_s + EPS
            or v < -EPS
            or v > settings.forward_m_s + EPS
            or abs(yaw) > settings.yaw_rad_s + ROUNDTRIP_EPS
        ):
            return False
    bv, byaw = _wheels_to_body(state.baseline_wheel_m_s, settings.separation_m)
    fv, fyaw = _wheels_to_body(state.final_wheel_m_s, settings.separation_m)
    return (
        abs(fv - bv) <= settings.max_speed_delta_m_s + ROUNDTRIP_EPS
        and abs(fyaw - byaw) <= settings.max_yaw_delta_rad_s + ROUNDTRIP_EPS
    )


@dataclass(frozen=True)
class Health:
    permission: bool
    emergency_stop: bool
    fault: bool
    imu_age_s: float
    wheel_age_s: float
    command_age_s: float
    history_real_frames: int


@dataclass(frozen=True)
class ProjectionResult:
    next_state: ProjectionState
    proposed_action: tuple[float, float]
    requested_speed_delta_m_s: float
    requested_yaw_delta_rad_s: float
    accepted_speed_delta_m_s: float
    accepted_yaw_delta_rad_s: float
    nominal_body_reference: tuple[float, float]
    final_body_reference: tuple[float, float]
    reason: str
    learning_eligible: bool


def _project_to_feasible_wheels(w_des, w_lo, w_hi, v_lo, v_hi, h_lo, h_hi):
    """Exact minimum-distance projection onto wheel box intersected with (v, half) box."""
    l_min, r_min = float(w_lo[0]), float(w_lo[1])
    l_max, r_max = float(w_hi[0]), float(w_hi[1])
    s_lo, s_hi = 2.0 * float(v_lo), 2.0 * float(v_hi)
    d_lo, d_hi = 2.0 * float(h_lo), 2.0 * float(h_hi)

    def inside(wl, wr):
        return (
            l_min - EPS <= wl <= l_max + EPS
            and r_min - EPS <= wr <= r_max + EPS
            and s_lo - ROUNDTRIP_EPS <= wl + wr <= s_hi + ROUNDTRIP_EPS
            and d_lo - ROUNDTRIP_EPS <= wr - wl <= d_hi + ROUNDTRIP_EPS
        )

    tx, ty = float(w_des[0]), float(w_des[1])
    if inside(tx, ty):
        return (tx, ty), True

    # Each boundary line as a*wl + b*wr = c
    lines = (
        (1.0, 0.0, l_min),
        (1.0, 0.0, l_max),
        (0.0, 1.0, r_min),
        (0.0, 1.0, r_max),
        (1.0, 1.0, s_lo),
        (1.0, 1.0, s_hi),
        (-1.0, 1.0, d_lo),
        (-1.0, 1.0, d_hi),
    )
    candidates = []
    # 1. All feasible pairwise line intersections (polygon vertices).
    for i in range(len(lines)):
        a1, b1, c1 = lines[i]
        for j in range(i + 1, len(lines)):
            a2, b2, c2 = lines[j]
            det = a1 * b2 - a2 * b1
            if abs(det) < 1e-12:
                continue
            wl = (c1 * b2 - c2 * b1) / det
            wr = (a1 * c2 - a2 * c1) / det
            if inside(wl, wr):
                candidates.append((wl, wr))
    # 2. Orthogonal projection of w_des onto each boundary line.
    for a, b, c in lines:
        norm2 = a * a + b * b
        t = (a * tx + b * ty - c) / norm2
        wl, wr = tx - a * t, ty - b * t
        if inside(wl, wr):
            candidates.append((wl, wr))
    if not candidates:
        return (tx, ty), False
    best = min(candidates, key=lambda p: (p[0] - tx) ** 2 + (p[1] - ty) ** 2)
    return (_clamp(best[0], l_min, l_max), _clamp(best[1], r_min, r_max)), True


def project_residual_2d(settings, state, nominal_body_reference, action, dt_s, health):
    """Shape nominal independently, then project 2D [dv, dyaw] residual safely."""
    try:
        act_pair = (float(action[0]), float(action[1]))
    except (TypeError, IndexError, ValueError):
        act_pair = (0.0, 0.0)

    def stop(reason):
        stopped = ProjectionState((0.0, 0.0), (0.0, 0.0), True, True)
        return ProjectionResult(
            stopped, act_pair, 0.0, 0.0, 0.0, 0.0, (0.0, 0.0), (0.0, 0.0), reason, False
        )

    if not _state_in_envelope(state, settings):
        return stop("invalid_state")
    if state.baseline_latched or state.final_latched:
        return stop("stop_latched")
    valid_health = (
        all(type(x) is bool for x in (health.permission, health.emergency_stop, health.fault))
        and all(_number(x) and x >= 0 for x in (health.imu_age_s, health.wheel_age_s, health.command_age_s))
        and type(health.history_real_frames) is int
        and health.history_real_frames >= 0
    )
    valid_action = (
        hasattr(action, "__len__")
        and len(action) == 2
        and all(_number(x) and -1.0 <= float(x) <= 1.0 for x in action)
    )
    valid_input = (
        valid_action
        and _number(dt_s)
        and 0.0 < dt_s <= settings.maximum_interval_s
        and isinstance(nominal_body_reference, tuple)
        and len(nominal_body_reference) == 2
        and all(_number(x) for x in nominal_body_reference)
    )
    if not valid_health or not valid_input:
        return stop("invalid_input")
    if not health.permission or health.emergency_stop or health.fault:
        return stop("authority_or_fault")
    if (
        max(health.imu_age_s, health.wheel_age_s) > settings.maximum_source_age_s
        or health.command_age_s > settings.maximum_command_age_s
    ):
        return stop("stale_source")

    v_nom, yaw_nom = float(nominal_body_reference[0]), float(nominal_body_reference[1])
    if (
        v_nom < -EPS
        or v_nom > settings.forward_m_s + EPS
        or abs(yaw_nom) > settings.nominal_yaw_rad_s + ROUNDTRIP_EPS
    ):
        return stop("outside_forward_envelope")

    v_nom = _clamp(v_nom, 0.0, settings.forward_m_s)
    yaw_nom = _clamp(yaw_nom, -settings.nominal_yaw_rad_s, settings.nominal_yaw_rad_s)
    req_nom_wheels = _body_to_wheels(v_nom, yaw_nom, settings.separation_m)
    max_w = max(abs(req_nom_wheels[0]), abs(req_nom_wheels[1]))
    if max_w > settings.wheel_speed_m_s:
        scale = settings.wheel_speed_m_s / max_w
        req_nom_wheels = (req_nom_wheels[0] * scale, req_nom_wheels[1] * scale)

    slew = settings.wheel_acceleration_m_s2 * dt_s
    diffs = tuple(a - b for a, b in zip(req_nom_wheels, state.baseline_wheel_m_s))
    factor = min(1.0, slew / max(map(abs, diffs))) if any(diffs) else 1.0
    baseline = tuple(b + factor * d for b, d in zip(state.baseline_wheel_m_s, diffs))
    v_base, yaw_base = _wheels_to_body(baseline, settings.separation_m)
    half_base = yaw_base * settings.separation_m / 2.0

    warmup = health.history_real_frames < settings.history_frames
    # Fade residual authority smoothly to zero as baseline commands a full stop at goal.
    motion_mag = v_base + abs(half_base)
    fade = _clamp(motion_mag / settings.stop_fade_speed_m_s, 0.0, 1.0)
    eff_max_dv = 0.0 if warmup else settings.max_speed_delta_m_s * fade
    eff_max_dw = 0.0 if warmup else settings.max_yaw_delta_rad_s * fade
    eff_max_dhalf = eff_max_dw * settings.separation_m / 2.0

    req_dv = eff_max_dv * act_pair[0]
    req_dw = eff_max_dw * act_pair[1]

    v_lo = max(0.0, v_base - eff_max_dv)
    v_hi = min(settings.forward_m_s, v_base + eff_max_dv)
    half_cap = settings.yaw_rad_s * settings.separation_m / 2.0
    h_lo = max(-half_cap, half_base - eff_max_dhalf)
    h_hi = min(half_cap, half_base + eff_max_dhalf)

    w_lo = (
        max(-settings.wheel_speed_m_s, state.final_wheel_m_s[0] - slew),
        max(-settings.wheel_speed_m_s, state.final_wheel_m_s[1] - slew),
    )
    w_hi = (
        min(settings.wheel_speed_m_s, state.final_wheel_m_s[0] + slew),
        min(settings.wheel_speed_m_s, state.final_wheel_m_s[1] + slew),
    )

    desired_v = _clamp(v_base + req_dv, v_lo, v_hi)
    desired_h = _clamp(half_base + req_dw * settings.separation_m / 2.0, h_lo, h_hi)
    w_des = (desired_v - desired_h, desired_v + desired_h)

    final, ok = _project_to_feasible_wheels(w_des, w_lo, w_hi, v_lo, v_hi, h_lo, h_hi)
    if not ok:
        # Fallback: relax residual toward shaped baseline inside final wheel slew box.
        final, ok_base = _project_to_feasible_wheels(
            baseline, w_lo, w_hi,
            max(0.0, v_base - settings.max_speed_delta_m_s),
            min(settings.forward_m_s, v_base + settings.max_speed_delta_m_s),
            max(-half_cap, half_base - settings.max_yaw_delta_rad_s * settings.separation_m / 2.0),
            min(half_cap, half_base + settings.max_yaw_delta_rad_s * settings.separation_m / 2.0),
        )
        if not ok_base:
            return stop("infeasible_projection")

    next_state = ProjectionState(baseline, final)
    if not _state_in_envelope(next_state, settings):
        return stop("infeasible_projection")

    v_final, yaw_final = _wheels_to_body(final, settings.separation_m)
    acc_dv = _clamp(v_final - v_base, -settings.max_speed_delta_m_s, settings.max_speed_delta_m_s)
    acc_dw = _clamp(yaw_final - yaw_base, -settings.max_yaw_delta_rad_s, settings.max_yaw_delta_rad_s)
    return ProjectionResult(
        next_state=next_state,
        proposed_action=act_pair,
        requested_speed_delta_m_s=req_dv,
        requested_yaw_delta_rad_s=req_dw,
        accepted_speed_delta_m_s=acc_dv,
        accepted_yaw_delta_rad_s=acc_dw,
        nominal_body_reference=(v_base, yaw_base),
        final_body_reference=(v_final, yaw_final),
        reason="history_warmup" if warmup else "projected",
        learning_eligible=not warmup,
    )


@dataclass(frozen=True)
class MissionReference:
    route_length_m: float = 4.0
    cruise_m_s: float = 0.2
    startup_acceleration_m_s2: float = 0.1
    approach_distance_m: float = 0.4
    deadline_s: float = 40.0

    def __post_init__(self):
        _positive(self)
        if self.approach_distance_m > self.route_length_m:
            raise ValueError("Approach must fit inside route")

    def target(self, elapsed_s, route_progress_m):
        if not _number(elapsed_s) or elapsed_s < 0 or not _number(route_progress_m):
            raise ValueError("Invalid mission state")
        if elapsed_s >= self.deadline_s:
            return 0.0
        approach = min(1.0, max(0.0, (self.route_length_m - route_progress_m) / self.approach_distance_m))
        return min(self.cruise_m_s * approach, self.startup_acceleration_m_s2 * elapsed_s)


class EndReason(str, Enum):
    ONGOING = "ongoing"
    SUCCESS = "success"
    PHYSICAL_FAILURE = "physical_failure"
    INTRINSIC_DEADLINE = "intrinsic_deadline"
    EXTERNAL_SAMPLING = "external_sampling"
    CAMPAIGN_CUTOFF = "campaign_cutoff"
    INVALID_SOURCE = "invalid_source"


@dataclass(frozen=True)
class EndFlags:
    terminated: bool
    truncated: bool
    bootstrap: bool
    valid_transition: bool


def end_flags(reason):
    if not isinstance(reason, EndReason):
        raise ValueError("Unknown end reason")
    if reason is EndReason.INVALID_SOURCE:
        return EndFlags(False, False, False, False)
    terminal = reason in (EndReason.SUCCESS, EndReason.PHYSICAL_FAILURE, EndReason.INTRINSIC_DEADLINE)
    truncated = reason in (EndReason.EXTERNAL_SAMPLING, EndReason.CAMPAIGN_CUTOFF)
    return EndFlags(terminal, truncated, not terminal, True)


@dataclass(frozen=True)
class RewardSettings:
    route_length_m: float = 4.0
    corridor_m: float = 0.1
    cross_scale_m: float = 0.05
    heading_scale_rad: float = 0.5
    speed_scale_m_s: float = 0.05
    progress_weight: float = 1.0
    cross_weight: float = 0.15
    heading_weight: float = 0.15
    speed_weight: float = 0.1
    time_weight: float = 0.02
    action_weight: float = 0.02
    yaw_action_weight: float = 0.12
    action_change_weight: float = 0.002
    yaw_action_change_weight: float = 0.012
    stability_weight: float = 0.01
    success_bonus: float = 5.0
    failure_penalty: float = 10.0
    deadline_s: float = 40.0

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if not _number(value) or value < 0:
                raise ValueError(f"Invalid reward field {field.name}")
        if min(
            self.route_length_m, self.corridor_m, self.cross_scale_m,
            self.heading_scale_rad, self.speed_scale_m_s, self.deadline_s
        ) <= 0:
            raise ValueError("Reward scales and horizon must be positive")


@dataclass(frozen=True)
class RewardState:
    highest_credited_progress_m: float = 0.0
    previous_elapsed_s: float = 0.0
    previous_accepted_action: tuple[float, float] = (0.0, 0.0)
    closed_reason: EndReason = EndReason.ONGOING
    highest_seen_progress_m: float = 0.0

    def __post_init__(self):
        if (
            not all(_number(x) and x >= 0 for x in (self.highest_credited_progress_m, self.previous_elapsed_s, self.highest_seen_progress_m))
            or not isinstance(self.previous_accepted_action, tuple)
            or len(self.previous_accepted_action) != 2
            or not all(_number(x) and -1.0 - ROUNDTRIP_EPS <= x <= 1.0 + ROUNDTRIP_EPS for x in self.previous_accepted_action)
            or not isinstance(self.closed_reason, EndReason)
        ):
            raise ValueError("Invalid v5 reward state")


@dataclass(frozen=True)
class RewardLabels:
    elapsed_s: float
    progress_m: float
    cross_error_m: float
    heading_error_rad: float
    speed_error_m_s: float
    accepted_action: tuple[float, float]
    stability_cost: float
    end_reason: EndReason = EndReason.ONGOING


@dataclass(frozen=True)
class RewardResult:
    next_state: RewardState
    total: float
    terms: Mapping[str, float]
    end: EndFlags
    end_reason: EndReason


def _squared_ratio(value, scale):
    ratio = value / scale
    return ratio * ratio


def score_reward(settings, state, labels):
    """Corridor high-water progress + tracking + 2D residual regularization."""
    numeric = (
        labels.elapsed_s, labels.progress_m, labels.cross_error_m,
        labels.heading_error_rad, labels.speed_error_m_s, labels.stability_cost,
        labels.accepted_action[0], labels.accepted_action[1],
    )
    if (
        not all(_number(x) for x in numeric)
        or labels.elapsed_s <= state.previous_elapsed_s
        or not all(-1.0 - ROUNDTRIP_EPS <= x <= 1.0 + ROUNDTRIP_EPS for x in labels.accepted_action)
        or labels.stability_cost < 0
    ):
        raise ValueError("Invalid or nonmonotonic v5 reward labels")
    flags = end_flags(labels.end_reason)
    if not flags.valid_transition:
        raise ValueError("Invalid sources must not create a reward transition")
    if (
        state.highest_credited_progress_m > settings.route_length_m
        or state.highest_seen_progress_m > settings.route_length_m
        or state.highest_credited_progress_m > state.highest_seen_progress_m
    ):
        raise ValueError("Reward state belongs to another route")
    if state.closed_reason is not EndReason.ONGOING:
        raise ValueError("Episode already closed; reset before scoring another transition")
    reason = labels.end_reason
    if reason is EndReason.INTRINSIC_DEADLINE and labels.elapsed_s < settings.deadline_s:
        raise ValueError("Deadline terminal before deadline")
    if reason is EndReason.SUCCESS and labels.elapsed_s > settings.deadline_s:
        raise ValueError("Success after intrinsic task deadline")
    if labels.elapsed_s >= settings.deadline_s and reason in (
        EndReason.ONGOING, EndReason.EXTERNAL_SAMPLING, EndReason.CAMPAIGN_CUTOFF
    ):
        reason = EndReason.INTRINSIC_DEADLINE
    flags = end_flags(reason)
    dt = labels.elapsed_s - state.previous_elapsed_s
    seen = max(state.highest_seen_progress_m, min(settings.route_length_m, max(0.0, labels.progress_m)))
    credit = state.highest_credited_progress_m
    if abs(labels.cross_error_m) <= settings.corridor_m:
        credit = min(seen, credit + (seen - state.highest_seen_progress_m))
    qv, qw = labels.accepted_action
    pv, pw = state.previous_accepted_action
    action_pen = -(settings.action_weight * qv * qv + settings.yaw_action_weight * qw * qw) * dt
    action_change_pen = -(
        settings.action_change_weight * (qv - pv) ** 2
        + settings.yaw_action_change_weight * (qw - pw) ** 2
    ) / dt
    terms = {
        "progress": settings.progress_weight * (credit - state.highest_credited_progress_m) / settings.route_length_m,
        "cross": -settings.cross_weight * _squared_ratio(labels.cross_error_m, settings.cross_scale_m) * dt,
        "heading": -settings.heading_weight * _squared_ratio(labels.heading_error_rad, settings.heading_scale_rad) * dt,
        "speed": -settings.speed_weight * _squared_ratio(labels.speed_error_m_s, settings.speed_scale_m_s) * dt,
        "time": -settings.time_weight * dt,
        "action": action_pen,
        "action_change": action_change_pen,
        "stability": -settings.stability_weight * labels.stability_cost * dt,
        "terminal": settings.success_bonus if reason is EndReason.SUCCESS else -settings.failure_penalty if flags.terminated else 0.0,
    }
    total = sum(terms.values())
    if not all(math.isfinite(value) for value in (*terms.values(), total)):
        raise ValueError("Nonfinite reward result; no usable transition")
    next_state = RewardState(credit, labels.elapsed_s, (qv, qw), reason, seen)
    return RewardResult(next_state, total, MappingProxyType(terms), flags, reason)


@dataclass(frozen=True)
class V5Config:
    projection: Residual2DSettings
    mission: MissionReference
    reward: RewardSettings
    learning_rate: float
    terrain: dict


class _UniqueKeysLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader, node):
    pairs = loader.construct_pairs(node, deep=True)
    if any(not isinstance(key, str) for key, _ in pairs) or len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("Configuration keys must be unique strings")
    return dict(pairs)


_UniqueKeysLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load_config(path):
    try:
        data = yaml.load(Path(path).read_text(), Loader=_UniqueKeysLoader)
    except yaml.YAMLError as error:
        raise ValueError("Malformed YAML configuration") from error
    _strict(
        data,
        (
            "schema_version", "contract_id", "release", "numeric_status",
            "projection", "mission", "reward", "algorithm", "curriculum", "terrain",
        ),
    )
    expected = dict(
        schema_version=1,
        contract_id=CONTRACT_ID,
        release=RELEASE,
        numeric_status="experimental_proposals_not_operational_thresholds",
    )
    if any(data[key] != value or type(data[key]) is not type(value) for key, value in expected.items()):
        raise ValueError("Unsupported v5 contract metadata")
    parsed = []
    for name, cls in (("projection", Residual2DSettings), ("mission", MissionReference), ("reward", RewardSettings)):
        _strict(data[name], (f.name for f in fields(cls)))
        parsed.append(cls(**data[name]))
    _strict(data["algorithm"], ("name", "learning_rate"))
    _strict(data["curriculum"], ("maximum_stage",))
    rate = data["algorithm"]["learning_rate"]
    if (
        data["algorithm"]["name"] != "TD3"
        or not _number(rate)
        or rate <= 0
        or type(data["curriculum"]["maximum_stage"]) is not int
        or data["curriculum"]["maximum_stage"] != 0
    ):
        raise ValueError("Unsupported v5 algorithm or curriculum configuration")
    terrain = data["terrain"]
    _strict(terrain, ("tall_cable", "asym_pothole", "mixed"))
    projection, mission, reward = parsed
    if mission.route_length_m != reward.route_length_m or mission.deadline_s != reward.deadline_s:
        raise ValueError("Mission and reward route/deadline must agree")
    if mission.cruise_m_s > projection.forward_m_s:
        raise ValueError("Mission exceeds forward reference envelope")
    return V5Config(projection, mission, reward, rate, terrain)


def identity(config):
    return dict(
        contract_id=CONTRACT_ID,
        release=RELEASE,
        config_sha256=_hash(asdict(config)),
        implementation_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        action_sha256=_hash(dict(
            map="dv=a0*max_dv,dyaw=a1*max_dyaw",
            neutral=[0.0, 0.0],
            replay="requested_normalized_2d_before_projection",
            max_speed_delta_m_s=config.projection.max_speed_delta_m_s,
            max_yaw_delta_rad_s=config.projection.max_yaw_delta_rad_s,
        )),
        projection_sha256=_hash(dict(
            version="residual_2d_slew_stopfade_v5",
            settings=asdict(config.projection),
            state=[f.name for f in fields(ProjectionState)],
        )),
        reward_sha256=_hash(dict(
            version="corridor_high_water_2d_v5",
            settings=asdict(config.reward),
        )),
    )
