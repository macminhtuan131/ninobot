from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from .contracts import (
    PRED_STATE_DIM,
    PRED_STATE_NAMES,
    ReplayTransition,
    WorldModelPrediction,
    is_finite_number,
)

LOG_VAR_MIN = -7.0
LOG_VAR_MAX = 2.0
Z_SCORE_90 = 1.6448536269514722


@dataclass(frozen=True)
class WorldModelTrajectory:
    episode_id: str
    latent_z: np.ndarray
    states: np.ndarray
    cmds: np.ndarray
    stalled: np.ndarray

    def __post_init__(self) -> None:
        z = np.asarray(self.latent_z, dtype=np.float32)
        s = np.asarray(self.states, dtype=np.float32)
        c = np.asarray(self.cmds, dtype=np.float32)
        st = np.asarray(self.stalled, dtype=np.float32)
        if z.ndim != 2 or s.ndim != 2 or c.ndim != 2 or st.ndim != 1:
            raise ValueError("Trajectory arrays must have shapes (T, Z), (T+1, 7), (T, 2), (T,)")
        t_len = z.shape[0]
        if t_len < 1 or s.shape != (t_len + 1, PRED_STATE_DIM) or c.shape != (t_len, 2) or st.shape != (t_len,):
            raise ValueError("Inconsistent trajectory step lengths or state dimensions")
        for arr in (z, s, c, st):
            arr.setflags(write=False)
        object.__setattr__(self, "latent_z", z)
        object.__setattr__(self, "states", s)
        object.__setattr__(self, "cmds", c)
        object.__setattr__(self, "stalled", st)

    @property
    def length(self) -> int:
        return int(self.cmds.shape[0])


@dataclass(frozen=True)
class CounterfactualPair:
    latent_z: np.ndarray
    init_state: np.ndarray
    cmd_seq_a: np.ndarray
    cmd_seq_b: np.ndarray
    gt_states_a: np.ndarray
    gt_states_b: np.ndarray
    gt_stalled_a: np.ndarray | None = None
    gt_stalled_b: np.ndarray | None = None


class NominalClosedLoopDynamics(nn.Module):
    def __init__(
        self,
        *,
        tau_v: float = 0.18,
        tau_w: float = 0.15,
        dt_s: float = 0.10,
        disturbance_decay: float = 0.65,
        load_gain: float = 0.40,
    ) -> None:
        super().__init__()
        if not all(is_finite_number(x) and x > 0.0 for x in (tau_v, tau_w, dt_s)):
            raise ValueError("tau_v, tau_w, and dt_s must be finite and positive")
        if not (is_finite_number(disturbance_decay) and 0.0 <= disturbance_decay <= 1.0):
            raise ValueError("disturbance_decay must lie in [0, 1]")
        if not (is_finite_number(load_gain) and load_gain >= 0.0):
            raise ValueError("load_gain must be non-negative")
        self.tau_v = float(tau_v)
        self.tau_w = float(tau_w)
        self.dt_s = float(dt_s)
        self.disturbance_decay = float(disturbance_decay)
        self.load_gain = float(load_gain)
        self.alpha_v = 1.0 - math.exp(-self.dt_s / self.tau_v)
        self.alpha_w = 1.0 - math.exp(-self.dt_s / self.tau_w)

    def forward(
        self,
        state: torch.Tensor,
        accepted_cmd: torch.Tensor,
        *,
        heading_err: torch.Tensor | None = None,
    ) -> torch.Tensor:
        v = state[..., 0]
        w = state[..., 1]
        ct = state[..., 2]
        pitch_rate = state[..., 3]
        roll_rate = state[..., 4]
        impact = state[..., 5]
        load = state[..., 6]

        v_cmd = accepted_cmd[..., 0]
        w_cmd = accepted_cmd[..., 1]

        v_next = v + self.alpha_v * (v_cmd - v)
        w_next = w + self.alpha_w * (w_cmd - w)
        # Approximate step heading drift from yaw-rate mismatch when heading is not explicit.
        h_err = (w - w_cmd) * self.dt_s if heading_err is None else heading_err
        ct_next = ct + v * torch.sin(h_err) * self.dt_s

        pitch_next = self.disturbance_decay * pitch_rate
        roll_next = self.disturbance_decay * roll_rate
        impact_next = self.disturbance_decay * impact
        load_next = 0.5 * load + 0.5 * self.load_gain * torch.abs(v_cmd)

        return torch.stack(
            (v_next, w_next, ct_next, pitch_next, roll_next, impact_next, load_next),
            dim=-1,
        )


class ProbabilisticResidualMember(nn.Module):
    def __init__(
        self,
        latent_dim: int,
        hidden_dim: int = 128,
        *,
        log_var_min: float = LOG_VAR_MIN,
        log_var_max: float = LOG_VAR_MAX,
    ) -> None:
        super().__init__()
        if log_var_min >= log_var_max:
            raise ValueError("log_var_min must be strictly less than log_var_max")
        self.latent_dim = int(latent_dim)
        self.hidden_dim = int(hidden_dim)
        self.log_var_min = float(log_var_min)
        self.log_var_max = float(log_var_max)
        in_dim = self.latent_dim + PRED_STATE_DIM + 2

        # Omit LayerNorm on the trunk so OOD input magnitude shifts preserve ensemble disagreement.
        self.trunk = nn.Sequential(
            nn.Linear(in_dim, self.hidden_dim),
            nn.SiLU(),
            nn.Linear(self.hidden_dim, self.hidden_dim),
            nn.SiLU(),
        )
        self.delta_mean_head = nn.Linear(self.hidden_dim, PRED_STATE_DIM)
        self.log_var_head = nn.Linear(self.hidden_dim, PRED_STATE_DIM)
        self.stall_head = nn.Linear(self.hidden_dim, 1)

        nn.init.normal_(self.delta_mean_head.weight, mean=0.0, std=0.02)
        nn.init.zeros_(self.delta_mean_head.bias)
        nn.init.normal_(self.log_var_head.weight, mean=0.0, std=0.02)
        # Scale initial aleatoric log-variances to physical channel units (notably small cross-track step noise).
        with torch.no_grad():
            self.log_var_head.bias.copy_(
                torch.tensor([-5.5, -5.0, -6.5, -4.5, -4.5, -3.5, -5.0], dtype=self.log_var_head.bias.dtype)
            )
        nn.init.normal_(self.stall_head.weight, mean=0.0, std=0.05)
        nn.init.constant_(self.stall_head.bias, -2.5)

    def forward(
        self,
        latent_z: torch.Tensor,
        pred_state: torch.Tensor,
        accepted_cmd: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        x = torch.cat((latent_z, pred_state, accepted_cmd), dim=-1)
        h = self.trunk(x)
        delta_mean = self.delta_mean_head(h)
        log_var = torch.clamp(self.log_var_head(h), self.log_var_min, self.log_var_max)
        stall_logit = self.stall_head(h)
        return delta_mean, log_var, stall_logit


class NinoWorldEnsemble(nn.Module):
    def __init__(
        self,
        latent_dim: int = 32,
        ensemble_size: int = 5,
        hidden_dim: int = 128,
        *,
        dynamics: NominalClosedLoopDynamics | None = None,
        log_var_min: float = LOG_VAR_MIN,
        log_var_max: float = LOG_VAR_MAX,
    ) -> None:
        super().__init__()
        if not (3 <= int(ensemble_size) <= 5):
            raise ValueError("ensemble_size must be between 3 and 5 inclusive")
        self.latent_dim = int(latent_dim)
        self.ensemble_size = int(ensemble_size)
        self.hidden_dim = int(hidden_dim)
        self.log_var_min = float(log_var_min)
        self.log_var_max = float(log_var_max)
        self.dynamics = dynamics if dynamics is not None else NominalClosedLoopDynamics()
        self.members = nn.ModuleList(
            [
                ProbabilisticResidualMember(
                    self.latent_dim,
                    hidden_dim=self.hidden_dim,
                    log_var_min=self.log_var_min,
                    log_var_max=self.log_var_max,
                )
                for _ in range(self.ensemble_size)
            ]
        )

    def _device_dtype(self) -> tuple[torch.device, torch.dtype]:
        ref = next(self.parameters())
        return ref.device, ref.dtype

    def _to_tensor(self, value: torch.Tensor | np.ndarray | Sequence[Any]) -> torch.Tensor:
        device, dtype = self._device_dtype()
        if isinstance(value, torch.Tensor):
            return value.to(device=device, dtype=dtype)
        return torch.as_tensor(np.array(value, copy=True), device=device, dtype=dtype)

    def predict_step_raw(
        self,
        latent_z: torch.Tensor,
        state: torch.Tensor,
        cmd: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        nominal_next = self.dynamics(state, cmd)
        means = []
        log_vars = []
        stall_logits = []
        for member in self.members:
            delta_mean, log_var, stall_logit = member(latent_z, state, cmd)
            means.append(nominal_next + delta_mean)
            log_vars.append(log_var)
            stall_logits.append(stall_logit)
        return (
            torch.stack(means, dim=0),
            torch.stack(log_vars, dim=0),
            torch.stack(stall_logits, dim=0),
        )

    def predict_step(
        self,
        latent_z: torch.Tensor | np.ndarray,
        state: torch.Tensor | np.ndarray,
        cmd: torch.Tensor | np.ndarray,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        z_t = self._to_tensor(latent_z)
        s_t = self._to_tensor(state)
        c_t = self._to_tensor(cmd)
        means, log_vars, stall_logits = self.predict_step_raw(z_t, s_t, c_t)
        return means, torch.exp(log_vars), stall_logits

    def rollout(
        self,
        latent_z: torch.Tensor | np.ndarray,
        init_state: torch.Tensor | np.ndarray,
        cmd_seq: torch.Tensor | np.ndarray | Sequence[tuple[float, float]],
        *,
        num_mc_samples: int = 64,
        seed: int | None = None,
    ) -> WorldModelPrediction:
        if num_mc_samples < 1:
            raise ValueError("num_mc_samples must be >= 1")
        device, dtype = self._device_dtype()
        z_t = self._to_tensor(latent_z)
        if z_t.ndim == 2 and z_t.shape[0] == 1:
            z_t = z_t.squeeze(0)
        if z_t.ndim != 1 or z_t.shape[0] != self.latent_dim:
            raise ValueError(f"Expected latent_z shape ({self.latent_dim},), got {tuple(z_t.shape)}")

        s0 = self._to_tensor(init_state)
        if s0.ndim == 2 and s0.shape[0] == 1:
            s0 = s0.squeeze(0)
        if s0.ndim != 1 or s0.shape[0] != PRED_STATE_DIM:
            raise ValueError(f"Expected init_state shape ({PRED_STATE_DIM},), got {tuple(s0.shape)}")

        cmds = self._to_tensor(cmd_seq)
        if cmds.ndim != 2 or cmds.shape[1] != 2 or cmds.shape[0] < 1:
            raise ValueError(f"Expected cmd_seq shape (H, 2) with H >= 1, got {tuple(cmds.shape)}")

        horizon = int(cmds.shape[0])
        k = int(num_mc_samples)
        generator = torch.Generator(device=device)
        if seed is not None:
            generator.manual_seed(int(seed))

        was_training = self.training
        self.eval()
        try:
            with torch.no_grad():
                z_rep = z_t.unsqueeze(0).expand(k, -1)
                states_k = s0.unsqueeze(0).expand(k, -1).clone()

                mean_seq = torch.empty((horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                aleatoric_var_seq = torch.empty((horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                epistemic_var_seq = torch.empty((horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                stall_prob_seq = torch.empty((horizon,), device=device, dtype=dtype)
                mc_trajectories = torch.empty((k, horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                mc_stall_probs = torch.empty((k, horizon), device=device, dtype=dtype)

                particle_idx = torch.arange(k, device=device)

                for h in range(horizon):
                    cmd_h = cmds[h].unsqueeze(0).expand(k, -1)
                    means, log_vars, stall_logits = self.predict_step_raw(z_rep, states_k, cmd_h)
                    vars_ = torch.exp(log_vars)
                    probs = torch.sigmoid(stall_logits).squeeze(-1)

                    mean_seq[h] = means.mean(dim=(0, 1))
                    aleatoric_var_seq[h] = vars_.mean(dim=(0, 1))
                    epistemic_var_seq[h] = means.var(dim=0, unbiased=False).mean(dim=0)
                    stall_prob_seq[h] = probs.mean(dim=(0, 1))

                    member_idx = torch.randint(
                        0,
                        self.ensemble_size,
                        (k,),
                        generator=generator,
                        device=device,
                    )
                    chosen_mean = means[member_idx, particle_idx]
                    chosen_var = vars_[member_idx, particle_idx]
                    chosen_prob = probs[member_idx, particle_idx]

                    noise = torch.randn(
                        chosen_mean.shape,
                        generator=generator,
                        device=device,
                        dtype=dtype,
                    )
                    next_states = chosen_mean + torch.sqrt(torch.clamp(chosen_var, min=1e-12)) * noise
                    mc_trajectories[:, h, :] = next_states
                    mc_stall_probs[:, h] = chosen_prob
                    states_k = next_states
        finally:
            if was_training:
                self.train()

        return WorldModelPrediction(
            mean_seq=mean_seq.detach().cpu().numpy(),
            aleatoric_var_seq=aleatoric_var_seq.detach().cpu().numpy(),
            epistemic_var_seq=epistemic_var_seq.detach().cpu().numpy(),
            stall_prob_seq=stall_prob_seq.detach().cpu().numpy(),
            mc_trajectories=mc_trajectories.detach().cpu().numpy(),
            mc_stall_probs=mc_stall_probs.detach().cpu().numpy(),
        )

    def rollout_batch(
        self,
        latent_z: torch.Tensor | np.ndarray,
        init_state: torch.Tensor | np.ndarray,
        cmd_seqs: torch.Tensor | np.ndarray | Sequence[Sequence[tuple[float, float]]],
        *,
        num_mc_samples: int = 64,
        seed: int | None = None,
    ) -> list[WorldModelPrediction]:
        if num_mc_samples < 1:
            raise ValueError("num_mc_samples must be >= 1")
        device, dtype = self._device_dtype()
        z_t = self._to_tensor(latent_z)
        if z_t.ndim == 2 and z_t.shape[0] == 1:
            z_t = z_t.squeeze(0)
        if z_t.ndim != 1 or z_t.shape[0] != self.latent_dim:
            raise ValueError(f"Expected latent_z shape ({self.latent_dim},), got {tuple(z_t.shape)}")

        s0 = self._to_tensor(init_state)
        if s0.ndim == 2 and s0.shape[0] == 1:
            s0 = s0.squeeze(0)
        if s0.ndim != 1 or s0.shape[0] != PRED_STATE_DIM:
            raise ValueError(f"Expected init_state shape ({PRED_STATE_DIM},), got {tuple(s0.shape)}")

        cmds = self._to_tensor(cmd_seqs)
        if cmds.ndim != 3 or cmds.shape[2] != 2 or cmds.shape[0] < 1 or cmds.shape[1] < 1:
            raise ValueError(f"Expected cmd_seqs shape (C, H, 2), got {tuple(cmds.shape)}")

        num_cand = int(cmds.shape[0])
        horizon = int(cmds.shape[1])
        k = int(num_mc_samples)
        ck = num_cand * k
        generator = torch.Generator(device=device)
        if seed is not None:
            generator.manual_seed(int(seed))

        was_training = self.training
        self.eval()
        try:
            with torch.no_grad():
                z_rep = z_t.unsqueeze(0).expand(ck, -1)
                states_ck = s0.unsqueeze(0).expand(ck, -1).clone()

                mean_seq = torch.empty((num_cand, horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                aleatoric_var_seq = torch.empty((num_cand, horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                epistemic_var_seq = torch.empty((num_cand, horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                stall_prob_seq = torch.empty((num_cand, horizon), device=device, dtype=dtype)
                mc_trajectories = torch.empty((num_cand, k, horizon, PRED_STATE_DIM), device=device, dtype=dtype)
                mc_stall_probs = torch.empty((num_cand, k, horizon), device=device, dtype=dtype)

                particle_idx = torch.arange(ck, device=device)

                for h in range(horizon):
                    cmd_h = cmds[:, h, :].unsqueeze(1).expand(num_cand, k, 2).reshape(ck, 2)
                    means, log_vars, stall_logits = self.predict_step_raw(z_rep, states_ck, cmd_h)
                    vars_ = torch.exp(log_vars)
                    probs = torch.sigmoid(stall_logits).squeeze(-1)

                    means_c = means.view(self.ensemble_size, num_cand, k, PRED_STATE_DIM)
                    vars_c = vars_.view(self.ensemble_size, num_cand, k, PRED_STATE_DIM)
                    probs_c = probs.view(self.ensemble_size, num_cand, k)

                    mean_seq[:, h, :] = means_c.mean(dim=(0, 2))
                    aleatoric_var_seq[:, h, :] = vars_c.mean(dim=(0, 2))
                    epistemic_var_seq[:, h, :] = means_c.var(dim=0, unbiased=False).mean(dim=1)
                    stall_prob_seq[:, h] = probs_c.mean(dim=(0, 2))

                    # Share particle member draws and Gaussian noise across candidates (Common Random Numbers).
                    member_k = torch.randint(0, self.ensemble_size, (k,), generator=generator, device=device)
                    member_ck = member_k.unsqueeze(0).expand(num_cand, k).reshape(ck)
                    chosen_mean = means[member_ck, particle_idx]
                    chosen_var = vars_[member_ck, particle_idx]
                    chosen_prob = probs[member_ck, particle_idx]

                    noise_k = torch.randn((k, PRED_STATE_DIM), generator=generator, device=device, dtype=dtype)
                    noise_ck = noise_k.unsqueeze(0).expand(num_cand, k, PRED_STATE_DIM).reshape(ck, PRED_STATE_DIM)
                    next_states = chosen_mean + torch.sqrt(torch.clamp(chosen_var, min=1e-12)) * noise_ck
                    mc_trajectories[:, :, h, :] = next_states.view(num_cand, k, PRED_STATE_DIM)
                    mc_stall_probs[:, :, h] = chosen_prob.view(num_cand, k)
                    states_ck = next_states
        finally:
            if was_training:
                self.train()

        mean_np = mean_seq.detach().cpu().numpy()
        alea_np = aleatoric_var_seq.detach().cpu().numpy()
        epis_np = epistemic_var_seq.detach().cpu().numpy()
        stall_np = stall_prob_seq.detach().cpu().numpy()
        mc_np = mc_trajectories.detach().cpu().numpy()
        mc_stall_np = mc_stall_probs.detach().cpu().numpy()
        return [
            WorldModelPrediction(
                mean_seq=mean_np[c],
                aleatoric_var_seq=alea_np[c],
                epistemic_var_seq=epis_np[c],
                stall_prob_seq=stall_np[c],
                mc_trajectories=mc_np[c],
                mc_stall_probs=mc_stall_np[c],
            )
            for c in range(num_cand)
        ]


def split_trajectories(
    trajectories: Sequence[WorldModelTrajectory] | Sequence[ReplayTransition],
    *,
    train_frac: float = 0.7,
    val_frac: float = 0.15,
    seed: int = 0,
) -> tuple[list[Any], list[Any], list[Any]]:
    if not (0.0 < train_frac < 1.0) or not (0.0 <= val_frac < 1.0) or train_frac + val_frac > 1.0 + 1e-12:
        raise ValueError("Invalid split fractions")
    if not trajectories:
        return [], [], []

    grouped: dict[str, list[Any]] = {}
    for item in trajectories:
        ep_id = item.episode_id
        grouped.setdefault(ep_id, []).append(item)

    ep_ids = sorted(grouped.keys())
    rng = np.random.default_rng(int(seed))
    rng.shuffle(ep_ids)

    n = len(ep_ids)
    n_train = max(1, int(round(n * train_frac)))
    n_val = int(round(n * val_frac)) if val_frac > 0.0 else 0
    if val_frac > 0.0 and n >= 2 and n_val == 0:
        n_val = 1
    if n_train + n_val > n:
        n_train = max(1, n - n_val)
    if train_frac + val_frac < 1.0 - 1e-12 and n >= 3 and n_train + n_val >= n:
        if n_train > 1:
            n_train -= 1
        elif n_val > 1:
            n_val -= 1

    train_ids = set(ep_ids[:n_train])
    val_ids = set(ep_ids[n_train : n_train + n_val])
    test_ids = set(ep_ids[n_train + n_val :])

    train_items = [item for ep in ep_ids if ep in train_ids for item in grouped[ep]]
    val_items = [item for ep in ep_ids if ep in val_ids for item in grouped[ep]]
    test_items = [item for ep in ep_ids if ep in test_ids for item in grouped[ep]]
    return train_items, val_items, test_items


def _gaussian_nll(mean: torch.Tensor, log_var: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    inv_var = torch.exp(-log_var)
    return 0.5 * (log_var + (target - mean).pow(2) * inv_var).mean()


def _flatten_steps(
    trajs: Sequence[WorldModelTrajectory],
    device: torch.device,
    dtype: torch.dtype,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    z = np.concatenate([t.latent_z for t in trajs], axis=0)
    s = np.concatenate([t.states[:-1] for t in trajs], axis=0)
    c = np.concatenate([t.cmds for t in trajs], axis=0)
    s_next = np.concatenate([t.states[1:] for t in trajs], axis=0)
    st = np.concatenate([t.stalled for t in trajs], axis=0)
    return (
        torch.as_tensor(z, device=device, dtype=dtype),
        torch.as_tensor(s, device=device, dtype=dtype),
        torch.as_tensor(c, device=device, dtype=dtype),
        torch.as_tensor(s_next, device=device, dtype=dtype),
        torch.as_tensor(st, device=device, dtype=dtype),
    )


def _extract_windows(
    trajs: Sequence[WorldModelTrajectory],
    horizon: int,
    device: torch.device,
    dtype: torch.dtype,
    *,
    stride: int = 1,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor] | None:
    step_stride = max(1, int(stride))
    z0_list, s0_list, c_list, target_list = [], [], [], []
    for t in trajs:
        if t.length < horizon:
            continue
        for start in range(0, t.length - horizon + 1, step_stride):
            z0_list.append(t.latent_z[start])
            s0_list.append(t.states[start])
            c_list.append(t.cmds[start : start + horizon])
            target_list.append(t.states[start + 1 : start + horizon + 1])
    if not z0_list:
        return None
    return (
        torch.as_tensor(np.stack(z0_list, axis=0), device=device, dtype=dtype),
        torch.as_tensor(np.stack(s0_list, axis=0), device=device, dtype=dtype),
        torch.as_tensor(np.stack(c_list, axis=0), device=device, dtype=dtype),
        torch.as_tensor(np.stack(target_list, axis=0), device=device, dtype=dtype),
    )


def evaluate_multistep_rollout(
    ensemble: NinoWorldEnsemble,
    trajs: Sequence[WorldModelTrajectory],
    *,
    horizon: int = 5,
    num_mc_samples: int = 16,
    stride: int = 1,
    seed: int = 0,
    chunk_size: int = 512,
) -> dict[str, float]:
    if not trajs:
        raise ValueError("trajs must be non-empty")
    if horizon < 1 or num_mc_samples < 1:
        raise ValueError("horizon and num_mc_samples must be >= 1")

    device, dtype = ensemble._device_dtype()
    z_all, s_all, c_all, sn_all, _ = _flatten_steps(trajs, device, dtype)

    was_training = ensemble.training
    ensemble.eval()
    try:
        with torch.no_grad():
            means_1, log_vars_1, _ = ensemble.predict_step_raw(z_all, s_all, c_all)
            ens_mean_1 = means_1.mean(dim=0)
            total_std_1 = torch.sqrt(
                torch.clamp(torch.exp(log_vars_1).mean(dim=0) + means_1.var(dim=0, unbiased=False), min=1e-12)
            )
            rmse_1step = float(torch.sqrt(torch.mean((ens_mean_1 - sn_all).pow(2))).cpu().item())
            cov_1step = float((torch.abs(sn_all - ens_mean_1) <= Z_SCORE_90 * total_std_1).float().mean().cpu().item())

            eff_h = min(int(horizon), max(t.length for t in trajs))
            windows = _extract_windows(trajs, eff_h, device, dtype, stride=stride)
            if windows is None:
                return {
                    "1step_rmse": rmse_1step,
                    "1step_coverage_90": cov_1step,
                    "multistep_rmse": rmse_1step,
                    "multistep_coverage_90": cov_1step,
                }

            wz0, ws0, wc, wt = windows
            n_win = int(ws0.shape[0])
            k = int(num_mc_samples)
            gen = torch.Generator(device=device)
            gen.manual_seed(int(seed))

            sq_err_sum = 0.0
            cov_hit_sum = 0.0
            total_elems = 0

            for start in range(0, n_win, chunk_size):
                end = min(n_win, start + chunk_size)
                b = end - start
                bk = b * k
                # Freeze z_t across the entire horizon to match causal online governor rollouts.
                z_rep = wz0[start:end].unsqueeze(1).expand(b, k, ensemble.latent_dim).reshape(bk, ensemble.latent_dim)
                states_bk = (
                    ws0[start:end].unsqueeze(1).expand(b, k, PRED_STATE_DIM).reshape(bk, PRED_STATE_DIM).clone()
                )
                c_chunk = wc[start:end]
                t_chunk = wt[start:end]
                particle_idx = torch.arange(bk, device=device)

                for h in range(eff_h):
                    cmd_h = c_chunk[:, h, :].unsqueeze(1).expand(b, k, 2).reshape(bk, 2)
                    means, log_vars, _ = ensemble.predict_step_raw(z_rep, states_bk, cmd_h)
                    vars_ = torch.exp(log_vars)

                    means_mbk = means.view(ensemble.ensemble_size, b, k, PRED_STATE_DIM)
                    vars_mbk = vars_.view(ensemble.ensemble_size, b, k, PRED_STATE_DIM)
                    pred_mean_h = means_mbk.mean(dim=(0, 2))
                    total_var_h = vars_mbk.mean(dim=(0, 2)) + means_mbk.var(dim=(0, 2), unbiased=False)
                    total_std_h = torch.sqrt(torch.clamp(total_var_h, min=1e-12))

                    target_h = t_chunk[:, h, :]
                    sq_err_sum += float((pred_mean_h - target_h).pow(2).sum().cpu().item())
                    cov_hit_sum += float(
                        (torch.abs(target_h - pred_mean_h) <= Z_SCORE_90 * total_std_h).float().sum().cpu().item()
                    )
                    total_elems += b * PRED_STATE_DIM

                    if h + 1 < eff_h:
                        member_idx = torch.randint(0, ensemble.ensemble_size, (bk,), generator=gen, device=device)
                        chosen_mean = means[member_idx, particle_idx]
                        chosen_var = vars_[member_idx, particle_idx]
                        noise = torch.randn(chosen_mean.shape, generator=gen, device=device, dtype=dtype)
                        states_bk = chosen_mean + torch.sqrt(torch.clamp(chosen_var, min=1e-12)) * noise

            rmse_multi = math.sqrt(sq_err_sum / max(1, total_elems))
            cov_multi = cov_hit_sum / max(1, total_elems)
    finally:
        if was_training:
            ensemble.train()

    return {
        "1step_rmse": rmse_1step,
        "1step_coverage_90": cov_1step,
        "multistep_rmse": float(rmse_multi),
        "multistep_coverage_90": float(cov_multi),
    }


def train_world_model(
    ensemble: NinoWorldEnsemble,
    train_trajs: Sequence[WorldModelTrajectory],
    val_trajs: Sequence[WorldModelTrajectory],
    *,
    epochs: int = 40,
    batch_size: int = 64,
    lr: float = 3e-3,
    weight_decay: float = 1e-4,
    multistep_horizon: int = 4,
    multistep_weight: float = 0.5,
    stall_weight: float = 0.5,
    seed: int = 0,
) -> dict[str, float]:
    if not train_trajs:
        raise ValueError("train_trajs must be non-empty")
    if not val_trajs:
        raise ValueError("val_trajs must be non-empty")
    if epochs < 1 or batch_size < 1 or multistep_horizon < 1:
        raise ValueError("epochs, batch_size, and multistep_horizon must be >= 1")

    device, dtype = ensemble._device_dtype()
    z_tr, s_tr, c_tr, sn_tr, st_tr = _flatten_steps(train_trajs, device, dtype)
    z_va, s_va, c_va, sn_va, st_va = _flatten_steps(val_trajs, device, dtype)

    eff_horizon = min(multistep_horizon, max(t.length for t in train_trajs))
    tr_windows = _extract_windows(train_trajs, eff_horizon, device, dtype) if eff_horizon >= 2 else None

    optimizers = [
        torch.optim.Adam(member.parameters(), lr=lr, weight_decay=weight_decay)
        for member in ensemble.members
    ]
    n_steps = z_tr.shape[0]
    rng = np.random.default_rng(int(seed))

    # Independent bootstrap pools keep members diverse off-manifold while converging in-distribution.
    bootstrap_indices = [
        rng.integers(0, n_steps, size=n_steps) if len(train_trajs) > 1 else np.arange(n_steps)
        for _ in range(ensemble.ensemble_size)
    ]

    ensemble.train()
    last_train_loss = 0.0
    for _epoch in range(epochs):
        epoch_loss_sum = 0.0
        epoch_batches = 0
        for m_idx, (member, opt) in enumerate(zip(ensemble.members, optimizers)):
            perm = bootstrap_indices[m_idx].copy()
            rng.shuffle(perm)
            for start in range(0, n_steps, batch_size):
                idx_np = perm[start : start + batch_size]
                idx = torch.as_tensor(idx_np, device=device, dtype=torch.long)

                opt.zero_grad()
                nom_next = ensemble.dynamics(s_tr[idx], c_tr[idx])
                d_mean, log_var, stall_logit = member(z_tr[idx], s_tr[idx], c_tr[idx])
                pred_mean = nom_next + d_mean

                nll_loss = _gaussian_nll(pred_mean, log_var, sn_tr[idx])
                stall_loss = F.binary_cross_entropy_with_logits(stall_logit.squeeze(-1), st_tr[idx])
                loss = nll_loss + stall_weight * stall_loss

                if tr_windows is not None and multistep_weight > 0.0:
                    wz0, ws0, wc, wt = tr_windows
                    n_win = ws0.shape[0]
                    w_bs = min(batch_size, n_win)
                    w_idx = torch.as_tensor(rng.integers(0, n_win, size=w_bs), device=device, dtype=torch.long)
                    z_frozen = wz0[w_idx]
                    cur_s = ws0[w_idx]
                    ms_loss = torch.zeros((), device=device, dtype=dtype)
                    for h in range(eff_horizon):
                        nom_h = ensemble.dynamics(cur_s, wc[w_idx, h])
                        dm_h, lv_h, _ = member(z_frozen, cur_s, wc[w_idx, h])
                        next_s = nom_h + dm_h
                        ms_loss = ms_loss + _gaussian_nll(next_s, lv_h, wt[w_idx, h])
                        cur_s = next_s
                    loss = loss + multistep_weight * (ms_loss / eff_horizon)

                loss.backward()
                torch.nn.utils.clip_grad_norm_(member.parameters(), max_norm=5.0)
                opt.step()

                epoch_loss_sum += float(loss.detach().cpu().item())
                epoch_batches += 1
        last_train_loss = epoch_loss_sum / max(1, epoch_batches)

    ensemble.eval()
    with torch.no_grad():
        means, log_vars, stall_logits = ensemble.predict_step_raw(z_va, s_va, c_va)
        val_nll = torch.stack([_gaussian_nll(means[m], log_vars[m], sn_va) for m in range(ensemble.ensemble_size)]).mean()
        val_stall = torch.stack(
            [F.binary_cross_entropy_with_logits(stall_logits[m].squeeze(-1), st_va) for m in range(ensemble.ensemble_size)]
        ).mean()
        val_loss = float((val_nll + stall_weight * val_stall).cpu().item())

    val_eval = evaluate_multistep_rollout(
        ensemble,
        val_trajs,
        horizon=multistep_horizon,
        num_mc_samples=16,
        stride=1,
        seed=seed,
    )

    return {
        "train_loss": float(last_train_loss),
        "val_loss": val_loss,
        "val_1step_rmse": val_eval["1step_rmse"],
        "val_multistep_rmse": val_eval["multistep_rmse"],
        "val_1step_coverage_90": val_eval["1step_coverage_90"],
        "val_coverage_90": val_eval["multistep_coverage_90"],
    }


def _average_ranks(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    n = arr.shape[0]
    order = np.argsort(arr, kind="mergesort")
    sorted_vals = arr[order]
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return ranks


def _spearman_corr(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 2 or y.size < 2:
        return 0.0
    rx = _average_ranks(x)
    ry = _average_ranks(y)
    rx_c = rx - rx.mean()
    ry_c = ry - ry.mean()
    denom = float(np.sqrt(np.sum(rx_c * rx_c) * np.sum(ry_c * ry_c)))
    if denom <= 1e-12:
        return 0.0
    return float(np.sum(rx_c * ry_c) / denom)


def _default_trajectory_cost(states: np.ndarray, stall_probs: np.ndarray | None) -> float:
    st = np.asarray(states, dtype=np.float64)
    ct = st[:, 2] / 0.10
    pr = st[:, 3]
    rr = st[:, 4]
    imp = st[:, 5] / 3.0
    load = st[:, 6]
    cost = float(np.sum(imp * imp + 0.6 * pr * pr + 0.6 * rr * rr + 0.8 * ct * ct + 0.4 * load * load))
    if stall_probs is not None:
        cost += 3.0 * float(np.sum(np.asarray(stall_probs, dtype=np.float64)))
    return cost


def evaluate_counterfactual_accuracy(
    ensemble: NinoWorldEnsemble,
    paired_rollouts: Sequence[CounterfactualPair | Mapping[str, Any]],
    *,
    cost_fn: Callable[[np.ndarray, np.ndarray | None], float] | None = None,
    num_mc_samples: int = 32,
    seed: int = 0,
) -> dict[str, float]:
    if not paired_rollouts:
        raise ValueError("paired_rollouts must be non-empty")
    scorer = cost_fn if cost_fn is not None else _default_trajectory_cost

    pred_diffs = []
    gt_diffs = []
    correct_sign = 0
    nonzero_gt = 0

    for i, item in enumerate(paired_rollouts):
        pair = item if isinstance(item, CounterfactualPair) else CounterfactualPair(**item)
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
        p_diff = scorer(pred_a.mean_seq, pred_a.stall_prob_seq) - scorer(pred_b.mean_seq, pred_b.stall_prob_seq)
        g_diff = scorer(pair.gt_states_a, pair.gt_stalled_a) - scorer(pair.gt_states_b, pair.gt_stalled_b)
        pred_diffs.append(p_diff)
        gt_diffs.append(g_diff)
        if abs(g_diff) > 1e-12:
            nonzero_gt += 1
            if (p_diff > 0.0 and g_diff > 0.0) or (p_diff < 0.0 and g_diff < 0.0):
                correct_sign += 1

    pred_arr = np.asarray(pred_diffs, dtype=np.float64)
    gt_arr = np.asarray(gt_diffs, dtype=np.float64)
    return {
        "spearman_correlation": _spearman_corr(pred_arr, gt_arr),
        "pairwise_ranking_accuracy": float(correct_sign / nonzero_gt) if nonzero_gt > 0 else 0.0,
        "num_pairs": float(len(paired_rollouts)),
    }


__all__ = [
    "CounterfactualPair",
    "LOG_VAR_MAX",
    "LOG_VAR_MIN",
    "NinoWorldEnsemble",
    "NominalClosedLoopDynamics",
    "PRED_STATE_DIM",
    "PRED_STATE_NAMES",
    "ProbabilisticResidualMember",
    "WorldModelTrajectory",
    "evaluate_counterfactual_accuracy",
    "evaluate_multistep_rollout",
    "split_trajectories",
    "train_world_model",
]
