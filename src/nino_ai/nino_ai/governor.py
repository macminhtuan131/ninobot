from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable, Sequence

import numpy as np

from nino_rl.recovery_v4_contract import (
    Health,
    ProjectionState,
    SlowdownSettings,
    project_slowdown,
)

from .contracts import (
    CandidateProfile,
    GovernorDecision,
    OperatingEnvelope,
    RiskBreakdown,
    apply_yaw_residual,
    is_finite_number,
)
from .world_model import NinoWorldEnsemble


def compute_cvar(costs: np.ndarray | Sequence[float], alpha: float = 0.90) -> float:
    if not (is_finite_number(alpha) and 0.0 < alpha < 1.0):
        raise ValueError("alpha must lie strictly in (0, 1)")
    arr = np.asarray(costs, dtype=np.float64).reshape(-1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        raise ValueError("costs must be a non-empty finite array")

    sorted_costs = np.sort(arr)
    k = sorted_costs.size
    exact_tail = k * (1.0 - float(alpha))
    n_full = int(math.floor(exact_tail))
    frac = exact_tail - n_full

    total = float(np.sum(sorted_costs[k - n_full :])) if n_full > 0 else 0.0
    if frac > 0.0:
        total += frac * float(sorted_costs[k - n_full - 1])
    return float(total / exact_tail)


@dataclass(frozen=True)
class RiskWeights:
    impact: float = 1.0
    pitch_rate: float = 0.6
    roll_rate: float = 0.6
    tracking_error: float = 0.8
    stall_prob: float = 3.0
    motor_load: float = 0.4
    impact_scale_m_s2: float = 3.0
    pitch_rate_scale_rad_s: float = 1.0
    roll_rate_scale_rad_s: float = 1.0
    cross_track_scale_m: float = 0.10
    motor_load_scale: float = 1.0

    def __post_init__(self) -> None:
        for name in ("impact", "pitch_rate", "roll_rate", "tracking_error", "stall_prob", "motor_load"):
            val = getattr(self, name)
            if not is_finite_number(val) or val < 0.0:
                raise ValueError(f"{name} must be finite and non-negative")
        for name in (
            "impact_scale_m_s2",
            "pitch_rate_scale_rad_s",
            "roll_rate_scale_rad_s",
            "cross_track_scale_m",
            "motor_load_scale",
        ):
            val = getattr(self, name)
            if not is_finite_number(val) or val <= 0.0:
                raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class GovernorConfig:
    horizon: int = 5
    num_mc_samples: int = 64
    cvar_alpha: float = 0.90
    lambda_risk: float = 1.0
    lambda_uncertainty: float = 0.5
    lambda_action: float = 0.25
    lambda_smooth: float = 0.15
    progress_weight: float = 5.0
    terminal_value_weight: float = 1.0
    max_cvar_cost: float = 5.0
    max_epistemic_uncertainty: float = 1.5
    max_stall_prob: float = 0.50
    fallback_mode: str = "controlled_crawl"
    weights: RiskWeights = RiskWeights()

    def __post_init__(self) -> None:
        if type(self.horizon) is not int or self.horizon < 1:
            raise ValueError("horizon must be an integer >= 1")
        if type(self.num_mc_samples) is not int or self.num_mc_samples < 32:
            raise ValueError("num_mc_samples must be an integer >= 32 for empirical CVaR")
        if not (is_finite_number(self.cvar_alpha) and 0.0 < self.cvar_alpha < 1.0):
            raise ValueError("cvar_alpha must lie in (0, 1)")
        for name in (
            "lambda_risk",
            "lambda_uncertainty",
            "lambda_action",
            "lambda_smooth",
            "progress_weight",
            "terminal_value_weight",
            "max_cvar_cost",
            "max_epistemic_uncertainty",
        ):
            val = getattr(self, name)
            if not is_finite_number(val) or val < 0.0:
                raise ValueError(f"{name} must be finite and non-negative")
        if not (is_finite_number(self.max_stall_prob) and 0.0 <= self.max_stall_prob <= 1.0):
            raise ValueError("max_stall_prob must lie in [0, 1]")
        if self.fallback_mode not in ("controlled_crawl", "controlled_stop"):
            raise ValueError("fallback_mode must be 'controlled_crawl' or 'controlled_stop'")


class ProjectionPreviewAdapter:
    def __init__(
        self,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        *,
        settings: SlowdownSettings | None = None,
        history_frames: int = 10,
    ) -> None:
        self.envelope = envelope
        self.settings = (
            settings
            if settings is not None
            else envelope.to_slowdown_settings(history_frames=history_frames)
        )

    def alpha_to_action(self, alpha: float, nominal_v_m_s: float) -> float:
        slowdown = max(0.0, (1.0 - float(alpha)) * max(0.0, float(nominal_v_m_s)))
        action = 2.0 * slowdown / self.settings.max_slowdown_m_s - 1.0
        return float(max(-1.0, min(1.0, action)))

    def clamp_nominal_for_projection(self, nominal_cmd: tuple[float, float]) -> tuple[float, float]:
        nv, ny = float(nominal_cmd[0]), float(nominal_cmd[1])
        if not (is_finite_number(nv) and is_finite_number(ny)):
            return (nv, ny)
        # Stay 1e-9 inside exact envelope ceilings so recovery_v4_contract strict > check avoids float-rounding latches.
        if 0.0 <= nv <= self.settings.forward_m_s and abs(ny) <= self.settings.yaw_rad_s:
            ny = max(-(self.settings.yaw_rad_s - 1e-9), min(self.settings.yaw_rad_s - 1e-9, ny))
            nv = min(self.settings.forward_m_s - 1e-9, nv)
            half_n = abs(ny) * self.settings.separation_m * 0.5
            max_v_wheel = self.settings.wheel_speed_m_s - half_n - 1e-9
            if nv >= half_n and max_v_wheel >= half_n and nv > max_v_wheel:
                nv = max_v_wheel
        return (nv, ny)

    def preview_horizon(
        self,
        live_state: ProjectionState,
        nominal_cmd: tuple[float, float],
        alphas: Sequence[float],
        health: Health,
        *,
        yaw_residuals: Sequence[float] | None = None,
        dt_s: float | None = None,
        stop_profile: bool = False,
    ) -> tuple[tuple[tuple[float, float], ...], tuple[str, ...], bool]:
        if yaw_residuals is not None and len(yaw_residuals) != len(alphas):
            raise ValueError("yaw_residuals length must match alphas length")
        step_dt = self.envelope.control_dt_s if dt_s is None else float(dt_s)
        # Clone ProjectionState explicitly so multi-step preview can never touch live state.
        sim_state = ProjectionState(
            baseline_wheel_m_s=(float(live_state.baseline_wheel_m_s[0]), float(live_state.baseline_wheel_m_s[1])),
            final_wheel_m_s=(float(live_state.final_wheel_m_s[0]), float(live_state.final_wheel_m_s[1])),
            baseline_latched=bool(live_state.baseline_latched),
            final_latched=bool(live_state.final_latched),
        )
        accepted_cmds: list[tuple[float, float]] = []
        reasons: list[str] = []
        feasible = True

        for h, alpha in enumerate(alphas):
            step_health = Health(
                permission=health.permission,
                emergency_stop=health.emergency_stop,
                fault=health.fault,
                imu_age_s=health.imu_age_s,
                wheel_age_s=health.wheel_age_s,
                command_age_s=health.command_age_s,
                history_real_frames=health.history_real_frames + h,
            )
            if stop_profile or alpha <= 0.0:
                ref = (0.0, 0.0)
                action = 1.0
            else:
                yr = float(yaw_residuals[h]) if yaw_residuals is not None else 0.0
                step_nom = apply_yaw_residual(nominal_cmd, yr, self.envelope) if yr != 0.0 else nominal_cmd
                nom_v, nom_yaw = self.clamp_nominal_for_projection(step_nom)
                ref = (nom_v, nom_yaw)
                action = self.alpha_to_action(alpha, nom_v)

            res = project_slowdown(self.settings, sim_state, ref, action, step_dt, step_health)
            sim_state = res.next_state
            accepted_cmds.append((float(res.final_body_reference[0]), float(res.final_body_reference[1])))
            reasons.append(res.reason)
            if sim_state.final_latched or res.reason not in ("projected", "history_warmup"):
                feasible = False

        return tuple(accepted_cmds), tuple(reasons), feasible


class CandidateGenerator:
    def __init__(
        self,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        *,
        horizon: int = 5,
    ) -> None:
        if horizon < 1:
            raise ValueError("horizon must be >= 1")
        self.envelope = envelope
        self.horizon = int(horizon)

    def _clip_alpha(self, value: float) -> float:
        return float(max(self.envelope.min_alpha, min(self.envelope.max_alpha, value)))

    def _ramp(self, start: float, target: float) -> tuple[float, ...]:
        if self.horizon == 1:
            return (target,)
        return tuple(
            start + (target - start) * ((i + 1) / self.horizon)
            for i in range(self.horizon)
        )

    def generate(
        self,
        nominal_cmd: tuple[float, float],
        preview_adapter: ProjectionPreviewAdapter,
        live_state: ProjectionState,
        health: Health,
        *,
        prev_requested_alpha: float = 1.0,
        rl_alpha: float | None = None,
        rl_yaw_residual: float = 0.0,
    ) -> tuple[CandidateProfile, ...]:
        nom_v, nom_yaw = float(nominal_cmd[0]), float(nominal_cmd[1])
        cur_alpha = self._clip_alpha(prev_requested_alpha)
        mild_target = self._clip_alpha(0.80)
        moderate_target = self._clip_alpha(0.60)
        slow_cruise_target = self._clip_alpha(0.45)
        crawl_target = self.envelope.min_alpha
        recovery_target = self._clip_alpha(cur_alpha + 0.30)
        zero_yrs = tuple(0.0 for _ in range(self.horizon))

        specs: list[tuple[str, tuple[float, ...], tuple[float, ...], bool]] = [
            ("nominal", tuple(self.envelope.max_alpha for _ in range(self.horizon)), zero_yrs, False),
            (
                "mild_slowdown",
                tuple(self._clip_alpha(a) for a in self._ramp(max(cur_alpha, mild_target), mild_target)),
                zero_yrs,
                False,
            ),
            (
                "moderate_slowdown",
                tuple(self._clip_alpha(a) for a in self._ramp(max(cur_alpha, moderate_target), moderate_target)),
                zero_yrs,
                False,
            ),
            ("slow_cruise", tuple(slow_cruise_target for _ in range(self.horizon)), zero_yrs, False),
            ("crawl", tuple(crawl_target for _ in range(self.horizon)), zero_yrs, False),
            (
                "smooth_recovery",
                tuple(self._clip_alpha(a) for a in self._ramp(cur_alpha, recovery_target)),
                zero_yrs,
                False,
            ),
            ("controlled_stop", tuple(0.0 for _ in range(self.horizon)), zero_yrs, True),
        ]
        if rl_alpha is not None and is_finite_number(rl_alpha):
            clipped_rl = self._clip_alpha(float(rl_alpha))
            max_res = float(self.envelope.max_yaw_residual_rad_s)
            clamped_yaw = (
                max(-max_res, min(max_res, float(rl_yaw_residual)))
                if is_finite_number(rl_yaw_residual)
                else 0.0
            )
            specs.append(
                (
                    "rl_proposal",
                    tuple(clipped_rl for _ in range(self.horizon)),
                    tuple(clamped_yaw for _ in range(self.horizon)),
                    False,
                )
            )
            if abs(clamped_yaw) > 1e-3:
                specs.append(
                    (
                        "rl_no_yaw_res",
                        tuple(clipped_rl for _ in range(self.horizon)),
                        zero_yrs,
                        False,
                    )
                )

        profiles: list[CandidateProfile] = []
        for name, alphas, yaw_residuals, is_stop in specs:
            requested = tuple(
                (0.0, 0.0) if is_stop else apply_yaw_residual((nom_v * a, nom_yaw), yr, self.envelope)
                for a, yr in zip(alphas, yaw_residuals)
            )
            accepted, reasons, feasible = preview_adapter.preview_horizon(
                live_state,
                nominal_cmd,
                alphas,
                health,
                yaw_residuals=yaw_residuals,
                stop_profile=is_stop,
            )
            profiles.append(
                CandidateProfile(
                    name=name,
                    alphas=alphas,
                    requested_cmds=requested,
                    accepted_cmds=accepted,
                    projection_reasons=reasons,
                    feasible=feasible,
                    is_fallback=is_stop,
                    yaw_residuals=yaw_residuals,
                )
            )
        return tuple(profiles)


class PredictiveReferenceGovernor:
    def __init__(
        self,
        world_model: NinoWorldEnsemble,
        *,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        config: GovernorConfig = GovernorConfig(),
        preview_adapter: ProjectionPreviewAdapter | None = None,
        candidate_generator: CandidateGenerator | None = None,
        terminal_value_fn: Callable[[np.ndarray, np.ndarray], float] | None = None,
    ) -> None:
        self.world_model = world_model
        self.envelope = envelope
        self.config = config
        self.preview_adapter = (
            preview_adapter if preview_adapter is not None else ProjectionPreviewAdapter(envelope)
        )
        self.candidate_generator = (
            candidate_generator
            if candidate_generator is not None
            else CandidateGenerator(envelope, horizon=config.horizon)
        )
        self.terminal_value_fn = terminal_value_fn

    def _instability_costs(self, mc_trajectories: np.ndarray, mc_stall_probs: np.ndarray) -> np.ndarray:
        w = self.config.weights
        ct = mc_trajectories[:, :, 2] / w.cross_track_scale_m
        pr = mc_trajectories[:, :, 3] / w.pitch_rate_scale_rad_s
        rr = mc_trajectories[:, :, 4] / w.roll_rate_scale_rad_s
        imp = mc_trajectories[:, :, 5] / w.impact_scale_m_s2
        load = mc_trajectories[:, :, 6] / w.motor_load_scale

        per_step = (
            w.impact * (imp * imp)
            + w.pitch_rate * (pr * pr)
            + w.roll_rate * (rr * rr)
            + w.tracking_error * (ct * ct)
            + w.motor_load * (load * load)
            + w.stall_prob * np.clip(mc_stall_probs, 0.0, 1.0)
        )
        return np.mean(per_step, axis=1)

    def _safe_fallback_profile(
        self,
        nominal_cmd: tuple[float, float],
        live_state: ProjectionState,
        health: Health,
    ) -> tuple[str, float, tuple[float, float]]:
        if self.config.fallback_mode == "controlled_crawl":
            alpha = self.envelope.min_alpha
            accepted, _, feasible = self.preview_adapter.preview_horizon(
                live_state,
                nominal_cmd,
                (alpha,),
                health,
                stop_profile=False,
            )
            if feasible and all(is_finite_number(x) for x in accepted[0]):
                return "controlled_crawl", alpha, accepted[0]

        accepted_stop, _, feasible_stop = self.preview_adapter.preview_horizon(
            live_state,
            nominal_cmd,
            (0.0,),
            health,
            stop_profile=True,
        )
        if feasible_stop and all(is_finite_number(x) for x in accepted_stop[0]):
            return "controlled_stop", 0.0, accepted_stop[0]
        return "controlled_stop", 0.0, (0.0, 0.0)

    def select(
        self,
        latent_z: np.ndarray,
        current_pred_state: np.ndarray,
        nominal_cmd: tuple[float, float],
        live_projection_state: ProjectionState,
        health: Health,
        *,
        prev_requested_alpha: float = 1.0,
        rl_alpha: float | None = None,
        rl_yaw_residual: float = 0.0,
        seed: int | None = None,
    ) -> GovernorDecision:
        t0 = time.perf_counter()
        z_arr = np.asarray(latent_z, dtype=np.float32)
        s_arr = np.asarray(current_pred_state, dtype=np.float32)

        profiles = self.candidate_generator.generate(
            nominal_cmd,
            self.preview_adapter,
            live_projection_state,
            health,
            prev_requested_alpha=prev_requested_alpha,
            rl_alpha=rl_alpha,
            rl_yaw_residual=rl_yaw_residual,
        )

        breakdowns: list[RiskBreakdown] = []
        acceptable_pairs: list[tuple[CandidateProfile, RiskBreakdown]] = []
        wm_error_seen = False
        # Share one MC seed across candidates (Common Random Numbers) to eliminate pairwise noise jitter.
        shared_seed = int(seed) if seed is not None else int(np.random.SeedSequence().entropy % (2**31 - 1))

        batched_preds: dict[int, Any] | None = None
        feasible_indices = [idx for idx, p in enumerate(profiles) if p.feasible]
        if feasible_indices and hasattr(self.world_model, "rollout_batch"):
            try:
                unique_seqs: list[tuple[tuple[float, float], ...]] = []
                seq_to_slot: dict[tuple[tuple[float, float], ...], int] = {}
                idx_to_slot: list[tuple[int, int]] = []
                for idx in feasible_indices:
                    seq = profiles[idx].accepted_cmds
                    slot = seq_to_slot.get(seq)
                    if slot is None:
                        slot = len(unique_seqs)
                        seq_to_slot[seq] = slot
                        unique_seqs.append(seq)
                    idx_to_slot.append((idx, slot))
                preds_list = self.world_model.rollout_batch(
                    z_arr,
                    s_arr,
                    unique_seqs,
                    num_mc_samples=self.config.num_mc_samples,
                    seed=shared_seed,
                )
                if len(preds_list) == len(unique_seqs):
                    batched_preds = {idx: preds_list[slot] for idx, slot in idx_to_slot}
                else:
                    batched_preds = None
            except Exception:
                batched_preds = None

        for idx, profile in enumerate(profiles):
            if not profile.feasible:
                breakdowns.append(
                    RiskBreakdown(
                        candidate_name=profile.name,
                        expected_progress=0.0,
                        mean_instability_cost=float("inf"),
                        cvar_cost=float("inf"),
                        epistemic_uncertainty=float("inf"),
                        epistemic_penalty=float("inf"),
                        action_deviation_cost=0.0,
                        smoothness_cost=0.0,
                        terminal_value=0.0,
                        max_stall_prob=1.0,
                        objective=float("-inf"),
                        acceptable=False,
                        rejection_reasons=("infeasible_projection",),
                    )
                )
                continue

            if batched_preds is not None and idx in batched_preds:
                pred = batched_preds[idx]
            else:
                try:
                    pred = self.world_model.rollout(
                        z_arr,
                        s_arr,
                        profile.accepted_cmds,
                        num_mc_samples=self.config.num_mc_samples,
                        seed=shared_seed,
                    )
                except Exception:
                    wm_error_seen = True
                    breakdowns.append(
                        RiskBreakdown(
                            candidate_name=profile.name,
                            expected_progress=0.0,
                            mean_instability_cost=float("inf"),
                            cvar_cost=float("inf"),
                            epistemic_uncertainty=float("inf"),
                            epistemic_penalty=float("inf"),
                            action_deviation_cost=0.0,
                            smoothness_cost=0.0,
                            terminal_value=0.0,
                            max_stall_prob=1.0,
                            objective=float("-inf"),
                            acceptable=False,
                            rejection_reasons=("world_model_error",),
                        )
                    )
                    continue

            if not pred.is_finite():
                wm_error_seen = True
                breakdowns.append(
                    RiskBreakdown(
                        candidate_name=profile.name,
                        expected_progress=0.0,
                        mean_instability_cost=float("inf"),
                        cvar_cost=float("inf"),
                        epistemic_uncertainty=float("inf"),
                        epistemic_penalty=float("inf"),
                        action_deviation_cost=0.0,
                        smoothness_cost=0.0,
                        terminal_value=0.0,
                        max_stall_prob=1.0,
                        objective=float("-inf"),
                        acceptable=False,
                        rejection_reasons=("nonfinite_world_model",),
                    )
                )
                continue

            mc_costs = self._instability_costs(pred.mc_trajectories, pred.mc_stall_probs)
            mean_cost = float(np.mean(mc_costs))
            cvar_cost = compute_cvar(mc_costs, alpha=self.config.cvar_alpha)
            epistemic = pred.peak_epistemic_uncertainty
            epistemic_penalty = self.config.lambda_uncertainty * epistemic
            max_stall = float(np.max(pred.stall_prob_seq))
            expected_progress = float(
                np.sum(np.maximum(0.0, pred.mean_seq[:, 0]) * self.envelope.control_dt_s)
            )
            if rl_alpha is not None and is_finite_number(rl_alpha):
                alpha_dev = float(np.mean([(a - float(rl_alpha)) ** 2 for a in profile.alphas]))
                yaw_dev = 0.0
                if self.envelope.max_yaw_residual_rad_s > 1e-12 and is_finite_number(rl_yaw_residual):
                    clamped_rl_yr = max(
                        -self.envelope.max_yaw_residual_rad_s,
                        min(self.envelope.max_yaw_residual_rad_s, float(rl_yaw_residual)),
                    )
                    yrs = profile.yaw_residuals if profile.yaw_residuals else (0.0,) * len(profile.alphas)
                    yaw_dev = float(
                        np.mean([((yr - clamped_rl_yr) / self.envelope.max_yaw_residual_rad_s) ** 2 for yr in yrs])
                    )
                action_dev = self.config.lambda_action * (alpha_dev + yaw_dev)
            else:
                action_dev = 0.0
            smooth_cost = self.config.lambda_smooth * ((profile.alphas[0] - float(prev_requested_alpha)) ** 2)
            terminal_val = (
                self.config.terminal_value_weight * float(self.terminal_value_fn(z_arr, pred.mean_seq[-1]))
                if self.terminal_value_fn is not None
                else 0.0
            )
            objective = (
                self.config.progress_weight * expected_progress
                + terminal_val
                - self.config.lambda_risk * cvar_cost
                - epistemic_penalty
                - action_dev
                - smooth_cost
            )

            rejections: list[str] = []
            if not is_finite_number(objective):
                rejections.append("nonfinite_objective")
            if cvar_cost > self.config.max_cvar_cost:
                rejections.append("cvar_ceiling_exceeded")
            if epistemic > self.config.max_epistemic_uncertainty:
                rejections.append("epistemic_ceiling_exceeded")
            if max_stall > self.config.max_stall_prob:
                rejections.append("stall_prob_ceiling_exceeded")

            acceptable = len(rejections) == 0
            breakdown = RiskBreakdown(
                candidate_name=profile.name,
                expected_progress=expected_progress,
                mean_instability_cost=mean_cost,
                cvar_cost=cvar_cost,
                epistemic_uncertainty=epistemic,
                epistemic_penalty=epistemic_penalty,
                action_deviation_cost=action_dev,
                smoothness_cost=smooth_cost,
                terminal_value=terminal_val,
                max_stall_prob=max_stall,
                objective=objective,
                acceptable=acceptable,
                rejection_reasons=tuple(rejections),
            )
            breakdowns.append(breakdown)
            if acceptable:
                acceptable_pairs.append((profile, breakdown))

        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        rl_yaw_out = float(rl_yaw_residual) if rl_alpha is not None else None
        if acceptable_pairs and not wm_error_seen:
            # Reserve fallback stop profiles for cases where no moving candidate satisfies the risk ceilings.
            moving_pairs = [pair for pair in acceptable_pairs if not pair[0].is_fallback]
            pool = moving_pairs if moving_pairs else acceptable_pairs
            best_profile, best_risk = max(pool, key=lambda pair: pair[1].objective)
            selected_yaw_res = float(best_profile.yaw_residuals[0]) if best_profile.yaw_residuals else 0.0
            return GovernorDecision(
                selected_profile=best_profile.name,
                requested_alpha=float(best_profile.alphas[0]),
                accepted_v_m_s=float(best_profile.accepted_cmds[0][0]),
                accepted_yaw_rad_s=float(best_profile.accepted_cmds[0][1]),
                fallback_used=False,
                fallback_reason=None,
                selected_risk=best_risk,
                all_risks=tuple(breakdowns),
                epistemic_uncertainty=best_risk.epistemic_uncertainty,
                inference_ms=elapsed_ms,
                rl_alpha=rl_alpha,
                requested_yaw_residual_rad_s=selected_yaw_res,
                rl_yaw_residual_rad_s=rl_yaw_out,
            )

        fb_name, fb_alpha, fb_cmd = self._safe_fallback_profile(
            nominal_cmd,
            live_projection_state,
            health,
        )
        if wm_error_seen:
            reported_epistemic = float("inf")
            fb_reason = "world_model_failure"
        else:
            finite_epistemics = [b.epistemic_uncertainty for b in breakdowns if is_finite_number(b.epistemic_uncertainty)]
            reported_epistemic = max(finite_epistemics) if finite_epistemics else float("inf")
            fb_reason = "no_acceptable_candidate"
        fb_risk = RiskBreakdown(
            candidate_name=fb_name,
            expected_progress=0.0,
            mean_instability_cost=0.0,
            cvar_cost=0.0,
            epistemic_uncertainty=reported_epistemic,
            epistemic_penalty=0.0,
            action_deviation_cost=0.0,
            smoothness_cost=0.0,
            terminal_value=0.0,
            max_stall_prob=0.0,
            objective=float("-inf"),
            acceptable=False,
            rejection_reasons=(fb_reason,),
        )
        return GovernorDecision(
            selected_profile=fb_name,
            requested_alpha=float(fb_alpha),
            accepted_v_m_s=float(fb_cmd[0]),
            accepted_yaw_rad_s=float(fb_cmd[1]),
            fallback_used=True,
            fallback_reason=fb_reason,
            selected_risk=fb_risk,
            all_risks=tuple(breakdowns),
            epistemic_uncertainty=reported_epistemic,
            inference_ms=elapsed_ms,
            rl_alpha=rl_alpha,
            requested_yaw_residual_rad_s=0.0,
            rl_yaw_residual_rad_s=rl_yaw_out,
        )


__all__ = [
    "CandidateGenerator",
    "GovernorConfig",
    "PredictiveReferenceGovernor",
    "ProjectionPreviewAdapter",
    "RiskWeights",
    "compute_cvar",
]
