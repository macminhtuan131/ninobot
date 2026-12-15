from __future__ import annotations

from collections import deque
import copy
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import torch
from torch import nn
from torch.distributions import Normal

from .contracts import (
    OperatingEnvelope,
    ReplayTransition,
    _canonicalize,
    contract_identity,
    is_finite_number,
)
from .convergence import _atomic_write_text

LOG_STD_MIN = -5.0
LOG_STD_MAX = 2.0
SQUASH_EPS = 1e-6
LOG_ALPHA_MIN = -10.0
LOG_ALPHA_MAX = 2.0


def action_to_alpha(action: float, envelope: OperatingEnvelope = OperatingEnvelope()) -> float:
    if not is_finite_number(action):
        raise ValueError("action must be finite")
    clipped = max(-1.0, min(1.0, float(action)))
    span = envelope.max_alpha - envelope.min_alpha
    return float(envelope.min_alpha + 0.5 * (clipped + 1.0) * span)


def alpha_to_action(alpha: float, envelope: OperatingEnvelope = OperatingEnvelope()) -> float:
    if not is_finite_number(alpha):
        raise ValueError("alpha must be finite")
    span = envelope.max_alpha - envelope.min_alpha
    if span <= 1e-12:
        return 1.0
    clipped = max(envelope.min_alpha, min(envelope.max_alpha, float(alpha)))
    return float(max(-1.0, min(1.0, 2.0 * (clipped - envelope.min_alpha) / span - 1.0)))


def accepted_cmd_to_action(
    accepted_v_m_s: float,
    nominal_v_m_s: float,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> float:
    if nominal_v_m_s <= 1e-6:
        return -1.0
    ratio = max(0.0, min(1.0, float(accepted_v_m_s) / float(nominal_v_m_s)))
    return alpha_to_action(max(envelope.min_alpha, min(envelope.max_alpha, ratio)), envelope)


def action_to_yaw_residual(
    action_val: float,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> float:
    if not is_finite_number(action_val):
        raise ValueError("action_val must be finite")
    clipped = max(-1.0, min(1.0, float(action_val)))
    return float(clipped * envelope.max_yaw_residual_rad_s)


def yaw_residual_to_action(
    delta_omega: float,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> float:
    if not is_finite_number(delta_omega):
        raise ValueError("delta_omega must be finite")
    max_res = float(envelope.max_yaw_residual_rad_s)
    if max_res <= 1e-12:
        return 0.0
    return float(max(-1.0, min(1.0, float(delta_omega) / max_res)))


def action_to_controls(
    action: Sequence[float] | np.ndarray,
    envelope: OperatingEnvelope = OperatingEnvelope(),
) -> tuple[float, float]:
    arr = np.asarray(action, dtype=np.float64).reshape(-1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        raise ValueError("action must be a non-empty finite sequence")
    alpha = action_to_alpha(float(arr[0]), envelope)
    delta_omega = action_to_yaw_residual(float(arr[1]), envelope) if arr.size >= 2 else 0.0
    return (alpha, delta_omega)


def controls_to_action(
    alpha: float,
    delta_omega: float = 0.0,
    envelope: OperatingEnvelope = OperatingEnvelope(),
    *,
    action_dim: int = 1,
) -> np.ndarray:
    if action_dim == 1:
        return np.array([alpha_to_action(alpha, envelope)], dtype=np.float32)
    if action_dim == 2:
        return np.array(
            [alpha_to_action(alpha, envelope), yaw_residual_to_action(delta_omega, envelope)],
            dtype=np.float32,
        )
    raise ValueError(f"action_dim must be 1 or 2, got {action_dim}")


def accepted_cmd_to_controls_action(
    accepted_cmd: tuple[float, float],
    nominal_cmd: tuple[float, float],
    envelope: OperatingEnvelope = OperatingEnvelope(),
    *,
    action_dim: int = 1,
) -> np.ndarray:
    alpha_act = accepted_cmd_to_action(float(accepted_cmd[0]), float(nominal_cmd[0]), envelope)
    if action_dim == 1:
        return np.array([alpha_act], dtype=np.float32)
    if action_dim == 2:
        yaw_res = float(accepted_cmd[1]) - float(nominal_cmd[1])
        return np.array([alpha_act, yaw_residual_to_action(yaw_res, envelope)], dtype=np.float32)
    raise ValueError(f"action_dim must be 1 or 2, got {action_dim}")


@dataclass(frozen=True)
class RecurrentSACConfig:
    obs_dim: int
    action_dim: int = 1
    hidden_dim: int = 64
    mlp_dim: int = 64
    seq_len: int = 16
    burn_in: int = 4
    batch_size: int = 32
    gamma: float = 0.99
    tau: float = 0.005
    actor_lr: float = 3e-4
    critic_lr: float = 3e-4
    alpha_lr: float = 3e-4
    init_alpha: float = 1.0
    target_entropy: float | None = None
    max_episodes: int = 2000
    grad_clip_norm: float = 10.0
    device: str = "cpu"
    privileged_obs_dim: int = 0
    event_sample_prob: float = 0.0

    def __post_init__(self) -> None:
        for name in ("obs_dim", "action_dim", "hidden_dim", "mlp_dim", "seq_len", "batch_size", "max_episodes"):
            val = getattr(self, name)
            if type(val) is not int or val < 1:
                raise ValueError(f"{name} must be an integer >= 1")
        if type(self.burn_in) is not int or self.burn_in < 0:
            raise ValueError("burn_in must be an integer >= 0")
        if type(self.privileged_obs_dim) is not int or self.privileged_obs_dim < 0:
            raise ValueError("privileged_obs_dim must be an integer >= 0")
        if not (is_finite_number(self.event_sample_prob) and 0.0 <= float(self.event_sample_prob) <= 1.0):
            raise ValueError("event_sample_prob must be a finite float in [0.0, 1.0]")
        object.__setattr__(self, "event_sample_prob", float(self.event_sample_prob))
        if not (is_finite_number(self.gamma) and 0.0 < self.gamma <= 1.0):
            raise ValueError("gamma must lie in (0, 1]")
        if not (is_finite_number(self.tau) and 0.0 < self.tau <= 1.0):
            raise ValueError("tau must lie in (0, 1]")
        for name in ("actor_lr", "critic_lr", "alpha_lr", "init_alpha", "grad_clip_norm"):
            val = getattr(self, name)
            if not (is_finite_number(val) and val > 0.0):
                raise ValueError(f"{name} must be finite and positive")
        if self.target_entropy is None:
            object.__setattr__(self, "target_entropy", -float(self.action_dim))
        elif not is_finite_number(self.target_entropy):
            raise ValueError("target_entropy must be finite")


@dataclass(frozen=True)
class SequenceBatch:
    obs_seq: torch.Tensor
    next_obs_seq: torch.Tensor
    prev_action_seq: torch.Tensor
    replay_action_seq: torch.Tensor
    accepted_action_seq: torch.Tensor
    reward_seq: torch.Tensor
    terminated_mask: torch.Tensor
    truncated_mask: torch.Tensor
    burn_in_mask: torch.Tensor
    train_mask: torch.Tensor
    episode_ids: tuple[str, ...]
    privileged_obs_seq: torch.Tensor | None = None
    next_privileged_obs_seq: torch.Tensor | None = None
    cost_seq: torch.Tensor | None = None


class RecurrentActor(nn.Module):
    def __init__(
        self,
        obs_dim: int,
        action_dim: int = 1,
        hidden_dim: int = 64,
        mlp_dim: int = 64,
    ) -> None:
        super().__init__()
        self.obs_dim = int(obs_dim)
        self.action_dim = int(action_dim)
        self.hidden_dim = int(hidden_dim)
        self.mlp_dim = int(mlp_dim)

        self.input_proj = nn.Sequential(
            nn.Linear(self.obs_dim + self.action_dim, self.hidden_dim),
            nn.LayerNorm(self.hidden_dim),
            nn.SiLU(),
        )
        self.gru = nn.GRU(self.hidden_dim, self.hidden_dim, batch_first=True)
        self.mlp = nn.Sequential(
            nn.Linear(self.hidden_dim, self.mlp_dim),
            nn.SiLU(),
            nn.Linear(self.mlp_dim, self.mlp_dim),
            nn.SiLU(),
        )
        self.mean_head = nn.Linear(self.mlp_dim, self.action_dim)
        self.log_std_head = nn.Linear(self.mlp_dim, self.action_dim)

        nn.init.uniform_(self.mean_head.weight, -3e-3, 3e-3)
        nn.init.zeros_(self.mean_head.bias)
        nn.init.uniform_(self.log_std_head.weight, -3e-3, 3e-3)
        nn.init.constant_(self.log_std_head.bias, -0.5)

    def reset_state(
        self,
        batch_size: int = 1,
        *,
        device: torch.device | None = None,
        dtype: torch.dtype | None = None,
    ) -> torch.Tensor:
        ref = next(self.parameters())
        dev = ref.device if device is None else device
        dt = ref.dtype if dtype is None else dtype
        return torch.zeros((1, batch_size, self.hidden_dim), device=dev, dtype=dt)

    def forward(
        self,
        obs: torch.Tensor,
        prev_action: torch.Tensor,
        hidden: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        squeeze_t = obs.ndim == 2
        if squeeze_t:
            obs_seq = obs.unsqueeze(1)
            prev_seq = prev_action.unsqueeze(1)
        elif obs.ndim == 3:
            obs_seq = obs
            prev_seq = prev_action
        else:
            raise ValueError(f"Expected 2D or 3D obs tensor, got shape {tuple(obs.shape)}")

        if hidden is None:
            hidden = self.reset_state(obs_seq.shape[0], device=obs_seq.device, dtype=obs_seq.dtype)

        x = torch.cat((obs_seq, prev_seq), dim=-1)
        gru_out, next_hidden = self.gru(self.input_proj(x), hidden)
        h = self.mlp(gru_out)
        mean = self.mean_head(h)
        log_std = torch.clamp(self.log_std_head(h), LOG_STD_MIN, LOG_STD_MAX)
        if squeeze_t:
            return mean.squeeze(1), log_std.squeeze(1), next_hidden
        return mean, log_std, next_hidden

    def act(
        self,
        obs: torch.Tensor,
        prev_action: torch.Tensor,
        hidden: torch.Tensor | None = None,
        deterministic: bool = False,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        mean, log_std, next_hidden = self.forward(obs, prev_action, hidden)
        std = torch.exp(log_std)
        dist = Normal(mean, std)
        raw_u = mean if deterministic else dist.rsample()
        action = torch.tanh(raw_u)
        log_prob = dist.log_prob(raw_u) - torch.log(torch.clamp(1.0 - action.pow(2), min=0.0) + SQUASH_EPS)
        log_prob = log_prob.sum(dim=-1, keepdim=True)
        return action, log_prob, next_hidden


class RecurrentTwinCritic(nn.Module):
    def __init__(
        self,
        obs_dim: int,
        action_dim: int = 1,
        hidden_dim: int = 64,
        mlp_dim: int = 64,
    ) -> None:
        super().__init__()
        self.obs_dim = int(obs_dim)
        self.action_dim = int(action_dim)
        self.hidden_dim = int(hidden_dim)
        self.mlp_dim = int(mlp_dim)

        self.input_proj = nn.Sequential(
            nn.Linear(self.obs_dim + self.action_dim, self.hidden_dim),
            nn.LayerNorm(self.hidden_dim),
            nn.SiLU(),
        )
        self.gru = nn.GRU(self.hidden_dim, self.hidden_dim, batch_first=True)
        self.action_embed_dim = max(16, self.mlp_dim // 4)
        self.action_embed = nn.Sequential(
            nn.Linear(self.action_dim, self.action_embed_dim),
            nn.SiLU(),
        )
        q_in_dim = self.hidden_dim + self.action_embed_dim
        self.q1_head = nn.Sequential(
            nn.Linear(q_in_dim, self.mlp_dim),
            nn.SiLU(),
            nn.Linear(self.mlp_dim, self.mlp_dim),
            nn.SiLU(),
            nn.Linear(self.mlp_dim, 1),
        )
        self.q2_head = nn.Sequential(
            nn.Linear(q_in_dim, self.mlp_dim),
            nn.SiLU(),
            nn.Linear(self.mlp_dim, self.mlp_dim),
            nn.SiLU(),
            nn.Linear(self.mlp_dim, 1),
        )

    def reset_state(
        self,
        batch_size: int = 1,
        *,
        device: torch.device | None = None,
        dtype: torch.dtype | None = None,
    ) -> torch.Tensor:
        ref = next(self.parameters())
        dev = ref.device if device is None else device
        dt = ref.dtype if dtype is None else dtype
        return torch.zeros((1, batch_size, self.hidden_dim), device=dev, dtype=dt)

    def encode(
        self,
        obs: torch.Tensor,
        prev_action: torch.Tensor,
        hidden: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        squeeze_t = obs.ndim == 2
        if squeeze_t:
            obs_seq = obs.unsqueeze(1)
            prev_seq = prev_action.unsqueeze(1)
        elif obs.ndim == 3:
            obs_seq = obs
            prev_seq = prev_action
        else:
            raise ValueError(f"Expected 2D or 3D obs tensor, got shape {tuple(obs.shape)}")

        if hidden is None:
            hidden = self.reset_state(obs_seq.shape[0], device=obs_seq.device, dtype=obs_seq.dtype)

        x = torch.cat((obs_seq, prev_seq), dim=-1)
        gru_out, next_hidden = self.gru(self.input_proj(x), hidden)
        if squeeze_t:
            return gru_out.squeeze(1), next_hidden
        return gru_out, next_hidden

    def forward(
        self,
        obs: torch.Tensor,
        prev_action: torch.Tensor,
        action: torch.Tensor,
        hidden: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        gru_out, next_hidden = self.encode(obs, prev_action, hidden)
        qa = torch.cat((gru_out, self.action_embed(action)), dim=-1)
        return self.q1_head(qa), self.q2_head(qa), next_hidden


class SequenceReplayBuffer:
    def __init__(
        self,
        obs_dim: int,
        action_dim: int = 1,
        *,
        max_episodes: int = 2000,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        seed: int | None = None,
        privileged_obs_dim: int = 0,
        event_sample_prob: float = 0.0,
    ) -> None:
        if type(obs_dim) is not int or obs_dim < 1:
            raise ValueError("obs_dim must be an integer >= 1")
        if type(action_dim) is not int or action_dim < 1:
            raise ValueError("action_dim must be an integer >= 1")
        if type(max_episodes) is not int or max_episodes < 1:
            raise ValueError("max_episodes must be an integer >= 1")
        if type(privileged_obs_dim) is not int or privileged_obs_dim < 0:
            raise ValueError("privileged_obs_dim must be an integer >= 0")
        if not (is_finite_number(event_sample_prob) and 0.0 <= float(event_sample_prob) <= 1.0):
            raise ValueError("event_sample_prob must be a finite float in [0.0, 1.0]")
        self.obs_dim = obs_dim
        self.action_dim = action_dim
        self.max_episodes = max_episodes
        self.envelope = envelope
        self.privileged_obs_dim = privileged_obs_dim
        self.event_sample_prob = float(event_sample_prob)
        self._episodes: deque[tuple[ReplayTransition, ...]] = deque(maxlen=max_episodes)
        self._active: list[ReplayTransition] = []
        self._rng = np.random.default_rng(seed)

    @property
    def num_episodes(self) -> int:
        return len(self._episodes)

    @property
    def num_transitions(self) -> int:
        return sum(len(ep) for ep in self._episodes)

    @property
    def episodes(self) -> tuple[tuple[ReplayTransition, ...], ...]:
        return tuple(self._episodes)

    def _extract_obs(self, tr: ReplayTransition) -> np.ndarray:
        arr = tr.obs if tr.obs is not None else tr.features
        out = np.asarray(arr, dtype=np.float32).reshape(-1)
        if out.shape != (self.obs_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(f"Expected finite obs of shape ({self.obs_dim},), got {out.shape}")
        return out

    def _extract_next_obs(self, tr: ReplayTransition, fallback_next: ReplayTransition | None) -> np.ndarray:
        if tr.next_obs is not None:
            arr = tr.next_obs
        elif fallback_next is not None:
            arr = fallback_next.obs if fallback_next.obs is not None else fallback_next.features
        else:
            arr = tr.obs if tr.obs is not None else tr.features
        out = np.asarray(arr, dtype=np.float32).reshape(-1)
        if out.shape != (self.obs_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(f"Expected finite next_obs of shape ({self.obs_dim},), got {out.shape}")
        return out

    def _extract_requested_action(self, tr: ReplayTransition) -> np.ndarray:
        if tr.requested_action is not None:
            out = np.asarray(tr.requested_action, dtype=np.float32).reshape(-1)
        elif self.action_dim in (1, 2):
            out = controls_to_action(
                tr.requested_alpha,
                tr.requested_yaw_residual_rad_s,
                self.envelope,
                action_dim=self.action_dim,
            )
        else:
            raise ValueError("requested_action is required when action_dim > 2")
        if out.shape != (self.action_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(f"Expected finite requested_action of shape ({self.action_dim},), got {out.shape}")
        return out

    def _extract_accepted_action(self, tr: ReplayTransition) -> np.ndarray:
        if tr.accepted_action is not None:
            out = np.asarray(tr.accepted_action, dtype=np.float32).reshape(-1)
        elif self.action_dim in (1, 2):
            out = accepted_cmd_to_controls_action(
                tr.accepted_cmd,
                tr.nominal_cmd,
                self.envelope,
                action_dim=self.action_dim,
            )
        else:
            raise ValueError("accepted_action is required when action_dim > 2")
        if out.shape != (self.action_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(f"Expected finite accepted_action of shape ({self.action_dim},), got {out.shape}")
        return out

    def _extract_privileged_obs(self, tr: ReplayTransition) -> np.ndarray:
        if self.privileged_obs_dim == 0:
            return np.zeros((0,), dtype=np.float32)
        if tr.privileged_obs is None:
            return np.zeros((self.privileged_obs_dim,), dtype=np.float32)
        out = np.asarray(tr.privileged_obs, dtype=np.float32).reshape(-1)
        if out.shape != (self.privileged_obs_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(
                f"Expected finite privileged_obs of shape ({self.privileged_obs_dim},), got {out.shape}"
            )
        return out

    def _extract_next_privileged_obs(
        self,
        tr: ReplayTransition,
        fallback_next: ReplayTransition | None,
    ) -> np.ndarray:
        if self.privileged_obs_dim == 0:
            return np.zeros((0,), dtype=np.float32)
        if tr.next_privileged_obs is not None:
            arr = tr.next_privileged_obs
        elif fallback_next is not None and fallback_next.privileged_obs is not None:
            arr = fallback_next.privileged_obs
        elif tr.privileged_obs is not None:
            arr = tr.privileged_obs
        else:
            return np.zeros((self.privileged_obs_dim,), dtype=np.float32)
        out = np.asarray(arr, dtype=np.float32).reshape(-1)
        if out.shape != (self.privileged_obs_dim,) or not np.all(np.isfinite(out)):
            raise ValueError(
                f"Expected finite next_privileged_obs of shape ({self.privileged_obs_dim},), got {out.shape}"
            )
        return out

    @staticmethod
    def _episode_event_indices(ep: Sequence[ReplayTransition]) -> list[int]:
        indices: list[int] = []
        for idx, tr in enumerate(ep):
            ps = tr.pred_state
            is_event = bool(tr.stalled)
            if not is_event and ps.shape[0] > 5 and abs(float(ps[5])) >= 1.5:
                is_event = True
            if not is_event and ps.shape[0] > 3 and abs(float(ps[3])) >= 0.35:
                is_event = True
            if not is_event and ps.shape[0] > 6 and float(ps[6]) >= 0.70:
                is_event = True
            if is_event:
                indices.append(idx)
        return indices

    def add_episode(self, transitions: Sequence[ReplayTransition]) -> None:
        if not transitions:
            raise ValueError("Episode transitions must be non-empty")
        ep_id = transitions[0].episode_id
        for idx, tr in enumerate(transitions):
            if not isinstance(tr, ReplayTransition):
                raise ValueError("Expected ReplayTransition elements")
            if tr.episode_id != ep_id:
                raise ValueError("All transitions in an episode must share one episode_id")
            if not is_finite_number(tr.reward):
                raise ValueError("Transition reward must be finite")
            self._extract_obs(tr)
            nxt = transitions[idx + 1] if idx + 1 < len(transitions) else None
            self._extract_next_obs(tr, nxt)
            self._extract_requested_action(tr)
            self._extract_accepted_action(tr)
            if self.privileged_obs_dim > 0:
                self._extract_privileged_obs(tr)
                self._extract_next_privileged_obs(tr, nxt)
        self._episodes.append(tuple(transitions))

    def add_transition(self, transition: ReplayTransition) -> None:
        if self._active and transition.episode_id != self._active[0].episode_id:
            self.finish_episode()
        self._active.append(transition)
        if transition.terminated or transition.truncated or transition.done:
            self.finish_episode()

    def finish_episode(self) -> None:
        if self._active:
            self.add_episode(self._active)
            self._active.clear()

    def can_sample(self, batch_size: int) -> bool:
        return len(self._episodes) >= 1 and self.num_transitions >= max(1, int(batch_size))

    def sample(
        self,
        batch_size: int,
        *,
        seq_len: int = 16,
        burn_in: int = 4,
        device: torch.device | str = "cpu",
        event_sample_prob: float | None = None,
        episode_filter: Callable[[tuple[ReplayTransition, ...]], bool] | None = None,
    ) -> SequenceBatch:
        if not self._episodes:
            raise ValueError("Cannot sample from an empty SequenceReplayBuffer")
        if batch_size < 1 or seq_len < 1 or burn_in < 0:
            raise ValueError("batch_size and seq_len must be >= 1 and burn_in >= 0")
        p_event = self.event_sample_prob if event_sample_prob is None else float(event_sample_prob)
        if not (is_finite_number(p_event) and 0.0 <= p_event <= 1.0):
            raise ValueError("event_sample_prob must be a finite float in [0.0, 1.0]")

        episodes_list = (
            [ep for ep in self._episodes if episode_filter(ep)]
            if episode_filter is not None
            else list(self._episodes)
        )
        if not episodes_list:
            raise ValueError("No episodes match episode_filter in SequenceReplayBuffer")

        lengths = np.asarray([len(ep) for ep in episodes_list], dtype=np.float64)
        probs = lengths / lengths.sum()
        chosen_indices = self._rng.choice(len(episodes_list), size=batch_size, replace=True, p=probs)
        chosen_eps = [episodes_list[int(ep_idx)] for ep_idx in chosen_indices]
        cost_dim = max((len(tr.costs) for ep in chosen_eps for tr in ep), default=3)

        total_len = burn_in + seq_len
        obs_batch = np.zeros((batch_size, total_len, self.obs_dim), dtype=np.float32)
        next_obs_batch = np.zeros((batch_size, total_len, self.obs_dim), dtype=np.float32)
        prev_act_batch = np.zeros((batch_size, total_len, self.action_dim), dtype=np.float32)
        replay_act_batch = np.zeros((batch_size, total_len, self.action_dim), dtype=np.float32)
        accepted_act_batch = np.zeros((batch_size, total_len, self.action_dim), dtype=np.float32)
        reward_batch = np.zeros((batch_size, total_len, 1), dtype=np.float32)
        cost_batch = np.zeros((batch_size, total_len, cost_dim), dtype=np.float32)
        terminated_batch = np.zeros((batch_size, total_len, 1), dtype=np.float32)
        truncated_batch = np.zeros((batch_size, total_len, 1), dtype=np.float32)
        burn_in_mask = np.zeros((batch_size, total_len, 1), dtype=np.float32)
        train_mask = np.zeros((batch_size, total_len, 1), dtype=np.float32)
        priv_batch = (
            np.zeros((batch_size, total_len, self.privileged_obs_dim), dtype=np.float32)
            if self.privileged_obs_dim > 0
            else None
        )
        next_priv_batch = (
            np.zeros((batch_size, total_len, self.privileged_obs_dim), dtype=np.float32)
            if self.privileged_obs_dim > 0
            else None
        )
        ep_ids: list[str] = []

        for b, ep in enumerate(chosen_eps):
            ep_len = len(ep)
            ep_ids.append(ep[0].episode_id)

            max_start = max(0, ep_len - seq_len)
            event_indices = self._episode_event_indices(ep) if p_event > 0.0 else []
            if event_indices and float(self._rng.random()) < p_event:
                evt_t = event_indices[int(self._rng.integers(0, len(event_indices)))]
                lo = max(0, evt_t - seq_len + 1)
                hi = min(max_start, evt_t)
                train_start = lo if lo >= hi else int(self._rng.integers(lo, hi + 1))
            else:
                train_start = int(self._rng.integers(0, max_start + 1))
            avail_burn = min(burn_in, train_start)
            valid_train = min(seq_len, ep_len - train_start)

            window_ep_start = train_start - avail_burn
            window_slot_start = burn_in - avail_burn
            window_count = avail_burn + valid_train

            for offset in range(window_count):
                t = window_ep_start + offset
                slot = window_slot_start + offset
                tr = ep[t]
                nxt_tr = ep[t + 1] if t + 1 < ep_len else None

                obs_batch[b, slot] = self._extract_obs(tr)
                next_obs_batch[b, slot] = self._extract_next_obs(tr, nxt_tr)
                if t > 0:
                    prev_act_batch[b, slot] = self._extract_accepted_action(ep[t - 1])
                replay_act_batch[b, slot] = self._extract_requested_action(tr)
                accepted_act_batch[b, slot] = self._extract_accepted_action(tr)
                reward_batch[b, slot, 0] = float(tr.reward)
                c_arr = np.asarray(tr.costs, dtype=np.float32)
                cost_batch[b, slot, : c_arr.shape[0]] = c_arr
                terminated_batch[b, slot, 0] = 1.0 if tr.terminated else 0.0
                truncated_batch[b, slot, 0] = 1.0 if tr.truncated else 0.0
                if priv_batch is not None and next_priv_batch is not None:
                    priv_batch[b, slot] = self._extract_privileged_obs(tr)
                    next_priv_batch[b, slot] = self._extract_next_privileged_obs(tr, nxt_tr)

                if slot < burn_in:
                    burn_in_mask[b, slot, 0] = 1.0
                else:
                    train_mask[b, slot, 0] = 1.0

        dev = torch.device(device)
        return SequenceBatch(
            obs_seq=torch.as_tensor(obs_batch, device=dev),
            next_obs_seq=torch.as_tensor(next_obs_batch, device=dev),
            prev_action_seq=torch.as_tensor(prev_act_batch, device=dev),
            replay_action_seq=torch.as_tensor(replay_act_batch, device=dev),
            accepted_action_seq=torch.as_tensor(accepted_act_batch, device=dev),
            reward_seq=torch.as_tensor(reward_batch, device=dev),
            terminated_mask=torch.as_tensor(terminated_batch, device=dev),
            truncated_mask=torch.as_tensor(truncated_batch, device=dev),
            burn_in_mask=torch.as_tensor(burn_in_mask, device=dev),
            train_mask=torch.as_tensor(train_mask, device=dev),
            episode_ids=tuple(ep_ids),
            privileged_obs_seq=torch.as_tensor(priv_batch, device=dev) if priv_batch is not None else None,
            next_privileged_obs_seq=(
                torch.as_tensor(next_priv_batch, device=dev) if next_priv_batch is not None else None
            ),
            cost_seq=torch.as_tensor(cost_batch, device=dev),
        )

    def sample_by_predicate(
        self,
        batch_size: int,
        predicate: Callable[[tuple[ReplayTransition, ...]], bool],
        *,
        seq_len: int = 16,
        burn_in: int = 4,
        device: torch.device | str = "cpu",
        event_sample_prob: float | None = None,
    ) -> SequenceBatch:
        return self.sample(
            batch_size,
            seq_len=seq_len,
            burn_in=burn_in,
            device=device,
            event_sample_prob=event_sample_prob,
            episode_filter=predicate,
        )


class RecurrentSAC:
    def __init__(
        self,
        config: RecurrentSACConfig,
        *,
        contract_sha256: str | None = None,
        envelope: OperatingEnvelope = OperatingEnvelope(),
        seed: int | None = None,
    ) -> None:
        self.config = config
        self.envelope = envelope
        self.device = torch.device(config.device)
        resolved_sha = (
            contract_identity(envelope)["sha256"] if contract_sha256 is None else str(contract_sha256)
        )
        if not resolved_sha:
            raise ValueError("contract_sha256 must be a non-empty string")
        self.contract_sha256 = resolved_sha

        if seed is not None:
            torch.manual_seed(int(seed))

        self.actor = RecurrentActor(
            config.obs_dim,
            action_dim=config.action_dim,
            hidden_dim=config.hidden_dim,
            mlp_dim=config.mlp_dim,
        ).to(self.device)
        critic_obs_dim = config.obs_dim + config.privileged_obs_dim
        self.critic = RecurrentTwinCritic(
            critic_obs_dim,
            action_dim=config.action_dim,
            hidden_dim=config.hidden_dim,
            mlp_dim=config.mlp_dim,
        ).to(self.device)
        self.critic_target = copy.deepcopy(self.critic).to(self.device)
        for p in self.critic_target.parameters():
            p.requires_grad_(False)

        init_log_alpha = max(LOG_ALPHA_MIN, min(LOG_ALPHA_MAX, math.log(float(config.init_alpha))))
        self.log_alpha = torch.full(
            (1,),
            init_log_alpha,
            device=self.device,
            dtype=torch.float32,
            requires_grad=True,
        )
        self.target_entropy = float(
            -float(config.action_dim) if config.target_entropy is None else config.target_entropy
        )

        self.actor_optimizer = torch.optim.Adam(self.actor.parameters(), lr=config.actor_lr)
        self.critic_optimizer = torch.optim.Adam(self.critic.parameters(), lr=config.critic_lr)
        self.alpha_optimizer = torch.optim.Adam([self.log_alpha], lr=config.alpha_lr)

        self.replay_buffer = SequenceReplayBuffer(
            config.obs_dim,
            config.action_dim,
            max_episodes=config.max_episodes,
            envelope=envelope,
            seed=seed,
            privileged_obs_dim=config.privileged_obs_dim,
            event_sample_prob=config.event_sample_prob,
        )
        self.update_steps: int = 0

    @property
    def alpha(self) -> float:
        return float(torch.exp(self.log_alpha.detach()).cpu().item())

    def reset_actor_state(self, batch_size: int = 1) -> torch.Tensor:
        return self.actor.reset_state(batch_size=batch_size, device=self.device)

    def select_action(
        self,
        obs: np.ndarray | torch.Tensor,
        prev_accepted_action: np.ndarray | torch.Tensor,
        hidden: torch.Tensor | None = None,
        *,
        deterministic: bool = False,
    ) -> tuple[np.ndarray, float, torch.Tensor]:
        obs_t = (
            obs.to(device=self.device, dtype=torch.float32)
            if isinstance(obs, torch.Tensor)
            else torch.as_tensor(np.array(obs, dtype=np.float32, copy=True), device=self.device)
        )
        prev_t = (
            prev_accepted_action.to(device=self.device, dtype=torch.float32)
            if isinstance(prev_accepted_action, torch.Tensor)
            else torch.as_tensor(np.array(prev_accepted_action, dtype=np.float32, copy=True), device=self.device)
        )
        if obs_t.ndim == 1:
            obs_t = obs_t.unsqueeze(0)
        if prev_t.ndim == 1:
            prev_t = prev_t.unsqueeze(0)

        was_training = self.actor.training
        self.actor.eval()
        try:
            with torch.no_grad():
                action_t, log_prob_t, next_hidden = self.actor.act(
                    obs_t, prev_t, hidden, deterministic=deterministic
                )
        finally:
            if was_training:
                self.actor.train()

        action_np = action_t.squeeze(0).detach().cpu().numpy().astype(np.float32)
        log_prob_val = float(log_prob_t.squeeze().detach().cpu().item())
        return action_np, log_prob_val, next_hidden.detach()

    def _critic_obs(self, obs: torch.Tensor, priv: torch.Tensor | None) -> torch.Tensor:
        priv_dim = self.config.privileged_obs_dim
        if priv_dim == 0:
            return obs
        if priv is None:
            zeros = torch.zeros((*obs.shape[:-1], priv_dim), device=obs.device, dtype=obs.dtype)
            return torch.cat((obs, zeros), dim=-1)
        if priv.shape[-1] != priv_dim:
            raise ValueError(f"Expected privileged_obs dim {priv_dim}, got {priv.shape[-1]}")
        return torch.cat((obs, priv.to(device=obs.device, dtype=obs.dtype)), dim=-1)

    def _burn_in_hidden(
        self,
        batch: SequenceBatch,
        burn_in: int,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        batch_size = batch.obs_seq.shape[0]
        h_actor = self.actor.reset_state(batch_size=batch_size, device=self.device)
        h_critic = self.critic.reset_state(batch_size=batch_size, device=self.device)
        h_target = self.critic_target.reset_state(batch_size=batch_size, device=self.device)
        if burn_in == 0:
            return h_actor, h_critic, h_target

        # Keep hidden states strictly zero across zero-padded burn-in slots so episode step 0 matches online reset.
        with torch.no_grad():
            for t in range(burn_in):
                obs_t = batch.obs_seq[:, t, :].to(self.device)
                prev_t = batch.prev_action_seq[:, t, :].to(self.device)
                mask_t = batch.burn_in_mask[:, t, :].to(self.device).unsqueeze(0) > 0.5
                priv_t = (
                    batch.privileged_obs_seq[:, t, :].to(self.device)
                    if batch.privileged_obs_seq is not None
                    else None
                )
                critic_obs_t = self._critic_obs(obs_t, priv_t)

                _, _, h_a_next = self.actor(obs_t, prev_t, h_actor)
                _, h_c_next = self.critic.encode(critic_obs_t, prev_t, h_critic)
                _, h_t_next = self.critic_target.encode(critic_obs_t, prev_t, h_target)

                h_actor = torch.where(mask_t, h_a_next, h_actor)
                h_critic = torch.where(mask_t, h_c_next, h_critic)
                h_target = torch.where(mask_t, h_t_next, h_target)

        return h_actor.detach(), h_critic.detach(), h_target.detach()

    def _actor_grad_vector(self, batch: SequenceBatch) -> torch.Tensor:
        burn_in = self.config.burn_in
        if batch.obs_seq.shape[1] <= burn_in:
            raise ValueError("SequenceBatch length must exceed burn_in")
        h_actor, h_critic, _ = self._burn_in_hidden(batch, burn_in)
        obs_tr = batch.obs_seq[:, burn_in:, :].to(self.device)
        prev_act_tr = batch.prev_action_seq[:, burn_in:, :].to(self.device)
        train_mask = batch.train_mask[:, burn_in:, :].to(self.device)
        priv_tr = (
            batch.privileged_obs_seq[:, burn_in:, :].to(self.device)
            if batch.privileged_obs_seq is not None
            else None
        )
        critic_obs_tr = self._critic_obs(obs_tr, priv_tr)
        denom = train_mask.sum().clamp(min=1.0)
        alpha = torch.exp(self.log_alpha.detach())

        pi_act, pi_logp, _ = self.actor.act(obs_tr, prev_act_tr, h_actor, deterministic=False)
        q1_pi, q2_pi, _ = self.critic(critic_obs_tr, prev_act_tr, pi_act, h_critic)
        q_pi = torch.min(q1_pi, q2_pi)
        actor_loss = ((alpha * pi_logp - q_pi) * train_mask).sum() / denom

        actor_params = tuple(p for p in self.actor.parameters() if p.requires_grad)
        grads = torch.autograd.grad(
            actor_loss,
            actor_params,
            retain_graph=False,
            create_graph=False,
            allow_unused=True,
        )
        flat = [
            (g.detach().reshape(-1) if g is not None else torch.zeros_like(p).reshape(-1))
            for g, p in zip(grads, actor_params)
        ]
        return torch.cat(flat, dim=0)

    def compute_group_grad_cosine(self, batch_a: SequenceBatch, batch_b: SequenceBatch) -> float:
        actor_was_training = self.actor.training
        critic_was_training = self.critic.training
        self.actor.train()
        self.critic.train()
        try:
            grad_a = self._actor_grad_vector(batch_a)
            grad_b = self._actor_grad_vector(batch_b)
        finally:
            self.actor.train(actor_was_training)
            self.critic.train(critic_was_training)

        norm_a = float(torch.linalg.vector_norm(grad_a).item())
        norm_b = float(torch.linalg.vector_norm(grad_b).item())
        if not (math.isfinite(norm_a) and math.isfinite(norm_b)) or norm_a < 1e-12 or norm_b < 1e-12:
            return 0.0
        cos = float((torch.dot(grad_a, grad_b) / (norm_a * norm_b)).item())
        if not math.isfinite(cos):
            return 0.0
        return max(-1.0, min(1.0, cos))

    def update(
        self,
        batch: SequenceBatch | None = None,
        *,
        lagrangian_lambdas: Sequence[float] | None = None,
    ) -> dict[str, float]:
        cfg = self.config
        if batch is None:
            batch = self.replay_buffer.sample(
                cfg.batch_size,
                seq_len=cfg.seq_len,
                burn_in=cfg.burn_in,
                device=self.device,
            )

        burn_in = cfg.burn_in
        if batch.obs_seq.shape[1] <= burn_in:
            raise ValueError("SequenceBatch length must exceed burn_in")

        self.actor.train()
        self.critic.train()
        self.critic_target.eval()

        h_actor, h_critic, h_target = self._burn_in_hidden(batch, burn_in)

        obs_tr = batch.obs_seq[:, burn_in:, :].to(self.device)
        next_obs_tr = batch.next_obs_seq[:, burn_in:, :].to(self.device)
        prev_act_tr = batch.prev_action_seq[:, burn_in:, :].to(self.device)
        replay_act_tr = batch.replay_action_seq[:, burn_in:, :].to(self.device)
        acc_act_tr = batch.accepted_action_seq[:, burn_in:, :].to(self.device)
        reward_tr = batch.reward_seq[:, burn_in:, :].to(self.device)
        penalty_tr: torch.Tensor | None = None
        effective_reward_tr = reward_tr
        if lagrangian_lambdas is not None:
            if isinstance(lagrangian_lambdas, (str, bytes)) or not hasattr(lagrangian_lambdas, "__len__"):
                raise ValueError("lagrangian_lambdas must be a 3-tuple or 4-tuple of finite non-negative numbers")
            lam_seq = tuple(lagrangian_lambdas)
            if len(lam_seq) not in (3, 4) or not all(
                is_finite_number(lam) and float(lam) >= 0.0 for lam in lam_seq
            ):
                raise ValueError("lagrangian_lambdas must be a 3-tuple or 4-tuple of finite non-negative numbers")
            if batch.cost_seq is not None and batch.cost_seq.shape[-1] > 0:
                active_dim = min(len(lam_seq), int(batch.cost_seq.shape[-1]))
                cost_tr = torch.clamp(batch.cost_seq[:, burn_in:, :active_dim].to(self.device), min=0.0, max=20.0)
                lam_t = torch.as_tensor(
                    [float(x) for x in lam_seq[:active_dim]],
                    dtype=reward_tr.dtype,
                    device=self.device,
                ).view(1, 1, active_dim)
                penalty_tr = (cost_tr * lam_t).sum(dim=-1, keepdim=True)
                effective_reward_tr = reward_tr - penalty_tr
        terminated_tr = batch.terminated_mask[:, burn_in:, :].to(self.device)
        train_mask = batch.train_mask[:, burn_in:, :].to(self.device)
        priv_tr = (
            batch.privileged_obs_seq[:, burn_in:, :].to(self.device)
            if batch.privileged_obs_seq is not None
            else None
        )
        next_priv_tr = (
            batch.next_privileged_obs_seq[:, burn_in:, :].to(self.device)
            if batch.next_privileged_obs_seq is not None
            else None
        )
        critic_obs_tr = self._critic_obs(obs_tr, priv_tr)
        critic_next_obs_tr = self._critic_obs(next_obs_tr, next_priv_tr)

        denom = train_mask.sum().clamp(min=1.0)
        alpha = torch.exp(self.log_alpha.detach())

        # Construct T+1 next-step streams so short truncated episodes bootstrap on exact next_obs_tr rather than padding.
        obs_ext = torch.cat((obs_tr[:, :1, :], next_obs_tr), dim=1)
        critic_obs_ext = torch.cat((critic_obs_tr[:, :1, :], critic_next_obs_tr), dim=1)
        prev_act_ext = torch.cat((prev_act_tr[:, :1, :], acc_act_tr), dim=1)

        with torch.no_grad():
            next_act_all, next_logp_all, _ = self.actor.act(obs_ext, prev_act_ext, h_actor, deterministic=False)
            q1_t_all, q2_t_all, _ = self.critic_target(critic_obs_ext, prev_act_ext, next_act_all, h_target)
            next_logp = next_logp_all[:, 1:, :]
            min_q_target = torch.min(q1_t_all[:, 1:, :], q2_t_all[:, 1:, :]) - alpha * next_logp
            bootstrap = 1.0 - terminated_tr
            target_q = effective_reward_tr + cfg.gamma * bootstrap * min_q_target

        q1, q2, _ = self.critic(critic_obs_tr, prev_act_tr, replay_act_tr, h_critic)
        critic_loss = (((q1 - target_q).pow(2) + (q2 - target_q).pow(2)) * train_mask).sum() / denom

        self.critic_optimizer.zero_grad()
        critic_loss.backward()
        torch.nn.utils.clip_grad_norm_(self.critic.parameters(), max_norm=cfg.grad_clip_norm)
        self.critic_optimizer.step()

        for p in self.critic.parameters():
            p.requires_grad_(False)
        try:
            pi_act, pi_logp, _ = self.actor.act(obs_tr, prev_act_tr, h_actor, deterministic=False)
            q1_pi, q2_pi, _ = self.critic(critic_obs_tr, prev_act_tr, pi_act, h_critic)
            q_pi = torch.min(q1_pi, q2_pi)
            actor_loss = ((alpha * pi_logp - q_pi) * train_mask).sum() / denom

            self.actor_optimizer.zero_grad()
            actor_loss.backward()
            torch.nn.utils.clip_grad_norm_(self.actor.parameters(), max_norm=cfg.grad_clip_norm)
            self.actor_optimizer.step()
        finally:
            for p in self.critic.parameters():
                p.requires_grad_(True)

        alpha_loss = (-(self.log_alpha * (pi_logp.detach() + self.target_entropy)) * train_mask).sum() / denom
        self.alpha_optimizer.zero_grad()
        alpha_loss.backward()
        self.alpha_optimizer.step()
        with torch.no_grad():
            self.log_alpha.clamp_(LOG_ALPHA_MIN, LOG_ALPHA_MAX)

        with torch.no_grad():
            for p_t, p in zip(self.critic_target.parameters(), self.critic.parameters()):
                p_t.data.mul_(1.0 - cfg.tau).add_(p.data, alpha=cfg.tau)

        self.update_steps += 1
        q_mean = float((0.5 * (q1.detach() + q2.detach()) * train_mask).sum().item() / denom.item())
        log_prob_mean = float((pi_logp.detach() * train_mask).sum().item() / denom.item())
        diag = {
            "critic_loss": float(critic_loss.detach().cpu().item()),
            "actor_loss": float(actor_loss.detach().cpu().item()),
            "alpha_loss": float(alpha_loss.detach().cpu().item()),
            "alpha": self.alpha,
            "q_mean": q_mean,
            "log_prob_mean": log_prob_mean,
        }
        if penalty_tr is not None:
            diag["lagrangian_penalty_mean"] = float((penalty_tr.detach() * train_mask).sum().item() / denom.item())
        return diag

    def save_checkpoint(
        self,
        path: str | Path,
        contract_identity_dict: Mapping[str, Any],
    ) -> Path:
        if not isinstance(contract_identity_dict, Mapping) or "sha256" not in contract_identity_dict:
            raise ValueError("contract_identity_dict must be a mapping containing 'sha256'")
        digest = str(contract_identity_dict["sha256"])
        if digest != self.contract_sha256:
            raise ValueError(
                f"Contract SHA-256 mismatch when saving checkpoint: expected {self.contract_sha256}, got {digest}"
            )
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config": asdict(self.config),
            "envelope": asdict(self.envelope),
            "contract_sha256": digest,
            "contract_identity": _canonicalize(dict(contract_identity_dict)),
            "actor_state_dict": self.actor.state_dict(),
            "critic_state_dict": self.critic.state_dict(),
            "critic_target_state_dict": self.critic_target.state_dict(),
            "log_alpha": float(self.log_alpha.detach().cpu().item()),
            "actor_optimizer": self.actor_optimizer.state_dict(),
            "critic_optimizer": self.critic_optimizer.state_dict(),
            "alpha_optimizer": self.alpha_optimizer.state_dict(),
            "update_steps": int(self.update_steps),
        }
        torch.save(payload, out_path)
        return out_path

    @classmethod
    def load_checkpoint(
        cls,
        path: str | Path,
        expected_contract_sha256: str,
        *,
        device: str | None = None,
    ) -> RecurrentSAC:
        if not expected_contract_sha256:
            raise ValueError("expected_contract_sha256 must be non-empty")
        target_dev = device if device is not None else "cpu"
        payload = torch.load(Path(path), map_location=target_dev, weights_only=True)
        if not isinstance(payload, Mapping):
            raise ValueError("Malformed checkpoint payload")

        saved_sha = payload.get("contract_sha256")
        ident = payload.get("contract_identity")
        ident_sha = ident.get("sha256") if isinstance(ident, Mapping) else None
        if saved_sha != expected_contract_sha256 or (ident_sha is not None and ident_sha != expected_contract_sha256):
            raise ValueError(
                f"Checkpoint contract SHA-256 mismatch: expected {expected_contract_sha256}, got {saved_sha}"
            )

        cfg_data = dict(payload["config"])
        cfg_data.setdefault("privileged_obs_dim", 0)
        cfg_data.setdefault("event_sample_prob", 0.0)
        if device is not None:
            cfg_data["device"] = device
        config = RecurrentSACConfig(**cfg_data)
        envelope = OperatingEnvelope(**payload["envelope"]) if "envelope" in payload else OperatingEnvelope()
        agent = cls(config, contract_sha256=str(saved_sha), envelope=envelope)
        agent.actor.load_state_dict(payload["actor_state_dict"])
        agent.critic.load_state_dict(payload["critic_state_dict"])
        agent.critic_target.load_state_dict(payload["critic_target_state_dict"])
        with torch.no_grad():
            agent.log_alpha.fill_(float(payload["log_alpha"]))
        if "actor_optimizer" in payload:
            agent.actor_optimizer.load_state_dict(payload["actor_optimizer"])
        if "critic_optimizer" in payload:
            agent.critic_optimizer.load_state_dict(payload["critic_optimizer"])
        if "alpha_optimizer" in payload:
            agent.alpha_optimizer.load_state_dict(payload["alpha_optimizer"])
        agent.update_steps = int(payload.get("update_steps", 0))
        return agent


def _validate_cost_tuple(
    values: Sequence[float],
    name: str,
    *,
    allowed_lengths: tuple[int, ...] = (3, 4),
) -> tuple[float, ...]:
    if isinstance(values, (str, bytes)) or not hasattr(values, "__len__"):
        raise ValueError(f"{name} must be a tuple of length {allowed_lengths} of finite numbers")
    vals = tuple(values)
    if len(vals) not in allowed_lengths or not all(is_finite_number(v) for v in vals):
        raise ValueError(f"{name} must be a tuple of length {allowed_lengths} of finite numbers")
    return tuple(float(v) for v in vals)


def _resize_channel_tuple(values: tuple[float, ...], target_len: int) -> tuple[float, ...]:
    if len(values) == target_len:
        return values
    if len(values) < target_len:
        return values + (0.0,) * (target_len - len(values))
    return values[:target_len]


@dataclass(frozen=True)
class PIDLagrangianConfig:
    enabled: bool = False
    d_ct: float = 0.25
    d_shock: float = 0.40
    d_sat: float = 0.20
    d_speed: float | None = None
    kp: float = 0.40
    ki: float = 0.15
    kd: float = 0.05
    lambda_max: float = 3.0
    integral_max: float = 10.0

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        for name in ("d_ct", "d_shock", "d_sat", "kp", "ki", "kd", "integral_max"):
            val = getattr(self, name)
            if not (is_finite_number(val) and float(val) >= 0.0):
                raise ValueError(f"{name} must be finite and >= 0.0")
            object.__setattr__(self, name, float(val))
        if self.d_speed is not None:
            if not (is_finite_number(self.d_speed) and float(self.d_speed) > 0.0):
                raise ValueError("d_speed must be finite and > 0.0")
            object.__setattr__(self, "d_speed", float(self.d_speed))
        if not (is_finite_number(self.lambda_max) and float(self.lambda_max) > 0.0):
            raise ValueError("lambda_max must be finite and > 0.0")
        object.__setattr__(self, "lambda_max", float(self.lambda_max))


@dataclass
class PIDLagrangianState:
    lambdas: tuple[float, ...] = (0.0, 0.0, 0.0)
    integrals: tuple[float, ...] = (0.0, 0.0, 0.0)
    prev_deltas: tuple[float, ...] = (0.0, 0.0, 0.0)
    episode_count: int = 0
    last_deltas: tuple[float, ...] = (0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        self.lambdas = _validate_cost_tuple(self.lambdas, "lambdas")
        self.integrals = _validate_cost_tuple(self.integrals, "integrals")
        self.prev_deltas = _validate_cost_tuple(self.prev_deltas, "prev_deltas")
        self.last_deltas = _validate_cost_tuple(self.last_deltas, "last_deltas")
        lengths = {len(self.lambdas), len(self.integrals), len(self.prev_deltas), len(self.last_deltas)}
        if len(lengths) != 1:
            raise ValueError("lambdas, integrals, prev_deltas, and last_deltas must have matching length")
        if type(self.episode_count) is not int or self.episode_count < 0:
            raise ValueError("episode_count must be an integer >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "lambdas": [float(x) for x in self.lambdas],
            "integrals": [float(x) for x in self.integrals],
            "prev_deltas": [float(x) for x in self.prev_deltas],
            "episode_count": int(self.episode_count),
            "last_deltas": [float(x) for x in self.last_deltas],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PIDLagrangianState:
        if not isinstance(data, Mapping):
            raise ValueError("PIDLagrangianState payload must be a mapping")
        lambdas = _validate_cost_tuple(data.get("lambdas", (0.0, 0.0, 0.0)), "lambdas")
        default_zeros = (0.0,) * len(lambdas)
        return cls(
            lambdas=lambdas,
            integrals=_validate_cost_tuple(data.get("integrals", default_zeros), "integrals"),
            prev_deltas=_validate_cost_tuple(data.get("prev_deltas", default_zeros), "prev_deltas"),
            episode_count=int(data.get("episode_count", 0)),
            last_deltas=_validate_cost_tuple(data.get("last_deltas", default_zeros), "last_deltas"),
        )


class PIDLagrangianController:
    CHANNEL_NAMES: tuple[str, ...] = ("ct", "shock", "sat", "speed")

    def __init__(
        self,
        config: PIDLagrangianConfig = PIDLagrangianConfig(),
        state: PIDLagrangianState | None = None,
    ) -> None:
        if not isinstance(config, PIDLagrangianConfig):
            raise ValueError("config must be a PIDLagrangianConfig")
        self.config = config
        n_ch = 4 if config.d_speed is not None else 3
        if state is None:
            zeros = (0.0,) * n_ch
            self.state = PIDLagrangianState(
                lambdas=zeros,
                integrals=zeros,
                prev_deltas=zeros,
                last_deltas=zeros,
            )
        else:
            self.state = PIDLagrangianState(
                lambdas=_resize_channel_tuple(state.lambdas, n_ch),
                integrals=_resize_channel_tuple(state.integrals, n_ch),
                prev_deltas=_resize_channel_tuple(state.prev_deltas, n_ch),
                episode_count=state.episode_count,
                last_deltas=_resize_channel_tuple(state.last_deltas, n_ch),
            )

    @property
    def lambdas(self) -> tuple[float, ...]:
        return self.state.lambdas

    @property
    def targets(self) -> tuple[float, ...]:
        if self.config.d_speed is not None:
            return (self.config.d_ct, self.config.d_shock, self.config.d_sat, self.config.d_speed)
        return (self.config.d_ct, self.config.d_shock, self.config.d_sat)

    def _resolve_episode_costs(
        self,
        mean_costs: Sequence[float] | float | None,
        mean_shock: float | None,
        mean_sat: float | None,
        mean_speed: float | None,
        mean_ct: float | None,
    ) -> tuple[float, ...]:
        n_ch = len(self.targets)
        if mean_ct is not None:
            if mean_costs is not None or mean_shock is None or mean_sat is None:
                raise ValueError("Specify either mean_costs sequence or (mean_ct, mean_shock, mean_sat)")
            raw: list[float] = [mean_ct, mean_shock, mean_sat]
            if mean_speed is not None:
                raw.append(mean_speed)
            vals = _validate_cost_tuple(raw, "mean_costs")
        elif mean_costs is not None and not isinstance(mean_costs, (str, bytes)) and hasattr(mean_costs, "__len__"):
            if mean_shock is not None or mean_sat is not None:
                raise ValueError("Cannot pass both a mean_costs sequence and mean_shock/mean_sat")
            vals = _validate_cost_tuple(mean_costs, "mean_costs")
            if mean_speed is not None:
                if not is_finite_number(mean_speed):
                    raise ValueError("mean_speed must be a finite number")
                vals = (vals[0], vals[1], vals[2], float(mean_speed))
        else:
            if mean_costs is None or mean_shock is None or mean_sat is None:
                raise ValueError("update_episode requires a 3/4-tuple or (mean_ct, mean_shock, mean_sat)")
            raw = [mean_costs, mean_shock, mean_sat]
            if mean_speed is not None:
                raw.append(mean_speed)
            vals = _validate_cost_tuple(raw, "mean_costs")

        if len(vals) < n_ch:
            return _resize_channel_tuple(vals, n_ch)
        return vals[:n_ch]

    def update_episode(
        self,
        mean_costs: Sequence[float] | float | None = None,
        mean_shock: float | None = None,
        mean_sat: float | None = None,
        mean_speed: float | None = None,
        *,
        mean_ct: float | None = None,
    ) -> dict[str, Any]:
        costs = self._resolve_episode_costs(mean_costs, mean_shock, mean_sat, mean_speed, mean_ct)
        n_ch = len(self.targets)
        if not self.config.enabled:
            zeros = (0.0,) * n_ch
            self.state.lambdas = zeros
            self.state.integrals = zeros
            self.state.prev_deltas = zeros
            self.state.last_deltas = zeros
            return {
                "enabled": False,
                "lambdas": self.state.lambdas,
                "deltas": self.state.last_deltas,
                "integrals": self.state.integrals,
                "mean_costs": costs,
                "episode_count": int(self.state.episode_count),
            }

        cfg = self.config
        targets = self.targets
        new_lambdas: list[float] = []
        new_integrals: list[float] = []
        new_deltas: list[float] = []

        for k in range(n_ch):
            delta = costs[k] - targets[k]
            prev_integ = self.state.integrals[k]
            prev_delta = self.state.prev_deltas[k]
            cand_integ = max(0.0, min(cfg.integral_max, prev_integ + delta))
            lam_raw = cfg.kp * delta + cfg.ki * cand_integ + cfg.kd * (delta - prev_delta)

            if lam_raw >= cfg.lambda_max and delta > 0.0:
                integ = prev_integ
            elif lam_raw <= 0.0 and delta < 0.0 and prev_integ <= 0.0:
                integ = 0.0
            else:
                integ = cand_integ

            lam = max(0.0, min(cfg.lambda_max, lam_raw))
            new_lambdas.append(float(lam))
            new_integrals.append(float(integ))
            new_deltas.append(float(delta))

        self.state.lambdas = tuple(new_lambdas)
        self.state.integrals = tuple(new_integrals)
        self.state.prev_deltas = tuple(new_deltas)
        self.state.last_deltas = tuple(new_deltas)
        self.state.episode_count += 1
        return {
            "enabled": True,
            "lambdas": self.state.lambdas,
            "deltas": self.state.last_deltas,
            "integrals": self.state.integrals,
            "mean_costs": costs,
            "episode_count": int(self.state.episode_count),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": asdict(self.config),
            **self.state.to_dict(),
        }

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        _atomic_write_text(target, json.dumps(self.to_dict(), indent=2))
        return target

    @classmethod
    def load(
        cls,
        path: str | Path,
        config: PIDLagrangianConfig | None = None,
    ) -> PIDLagrangianController:
        target = Path(path)
        if not target.is_file():
            raise FileNotFoundError(f"Lagrangian state file not found: {target}")
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise ValueError("Malformed lagrangian state payload")
        resolved_cfg = (
            config
            if config is not None
            else (PIDLagrangianConfig(**raw["config"]) if isinstance(raw.get("config"), Mapping) else PIDLagrangianConfig())
        )
        return cls(resolved_cfg, PIDLagrangianState.from_dict(raw))


__all__ = [
    "LOG_ALPHA_MAX",
    "LOG_ALPHA_MIN",
    "LOG_STD_MAX",
    "LOG_STD_MIN",
    "PIDLagrangianConfig",
    "PIDLagrangianController",
    "PIDLagrangianState",
    "RecurrentActor",
    "RecurrentSAC",
    "RecurrentSACConfig",
    "RecurrentTwinCritic",
    "SQUASH_EPS",
    "SequenceBatch",
    "SequenceReplayBuffer",
    "accepted_cmd_to_action",
    "accepted_cmd_to_controls_action",
    "action_to_alpha",
    "action_to_controls",
    "action_to_yaw_residual",
    "alpha_to_action",
    "controls_to_action",
    "yaw_residual_to_action",
]
