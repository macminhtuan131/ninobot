from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
from time import perf_counter
from typing import Any, Mapping

import numpy as np

from .contracts import (
    CONTRACT_ID,
    CONTRACT_VERSION,
    FEATURE_DIM,
    FEATURE_NAMES,
    FEATURE_SCALES,
    FEATURE_UNITS,
    PRED_STATE_NAMES,
    OperatingEnvelope,
    contract_identity,
    is_finite_number,
)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    pos = x >= 0.0
    out = np.empty_like(x, dtype=np.float64)
    out[pos] = 1.0 / (1.0 + np.exp(-x[pos]))
    exp_x = np.exp(x[~pos])
    out[~pos] = exp_x / (1.0 + exp_x)
    return out


def _silu(x: np.ndarray) -> np.ndarray:
    return x * _sigmoid(x)


def _layer_norm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray, eps: float) -> np.ndarray:
    mean = np.mean(x, axis=-1, keepdims=True)
    var = np.var(x, axis=-1, keepdims=True)
    return ((x - mean) / np.sqrt(var + eps)) * weight + bias


def _gru_step(
    x_step: np.ndarray,
    h_prev: np.ndarray,
    w_ih_t: np.ndarray,
    w_hh_t: np.ndarray,
    b_ih: np.ndarray,
    b_hh: np.ndarray,
    hidden_dim: int,
) -> np.ndarray:
    gi = x_step @ w_ih_t + b_ih
    gh = h_prev @ w_hh_t + b_hh
    h = hidden_dim
    r = _sigmoid(gi[:, :h] + gh[:, :h])
    z = _sigmoid(gi[:, h : 2 * h] + gh[:, h : 2 * h])
    n = np.tanh(gi[:, 2 * h :] + r * gh[:, 2 * h :])
    return (1.0 - z) * n + z * h_prev


def _prepare_gru_layers(
    archive: Any,
    prefix: str,
    num_layers: int,
) -> list[dict[str, np.ndarray]]:
    layers: list[dict[str, np.ndarray]] = []
    for idx in range(num_layers):
        layers.append(
            {
                "w_ih_t": np.ascontiguousarray(archive[f"{prefix}_gru_weight_ih_l{idx}"].astype(np.float64).T),
                "w_hh_t": np.ascontiguousarray(archive[f"{prefix}_gru_weight_hh_l{idx}"].astype(np.float64).T),
                "b_ih": np.ascontiguousarray(archive[f"{prefix}_gru_bias_ih_l{idx}"].astype(np.float64)),
                "b_hh": np.ascontiguousarray(archive[f"{prefix}_gru_bias_hh_l{idx}"].astype(np.float64)),
            }
        )
    return layers


class NumpyNinoAIActor:
    """Self-contained pure-NumPy inference runtime for GRUTemporalEncoder + RecurrentActor."""

    def __init__(
        self,
        *,
        envelope: OperatingEnvelope,
        contract_sha256: str,
        metadata: Mapping[str, Any],
        enc_cfg: Mapping[str, Any],
        actor_cfg: Mapping[str, Any],
        enc_weights: Mapping[str, Any],
        actor_weights: Mapping[str, Any],
    ) -> None:
        self.envelope = envelope
        self.contract_sha256 = str(contract_sha256)
        self.metadata = dict(metadata)

        self.feature_dim = int(enc_cfg["feature_dim"])
        self.enc_hidden_dim = int(enc_cfg["hidden_dim"])
        self.latent_dim = int(enc_cfg["latent_dim"])
        self.enc_num_layers = int(enc_cfg["num_layers"])
        self._enc_input_eps = float(enc_cfg.get("input_norm_eps", 1e-5))
        self._enc_out_eps = float(enc_cfg.get("out_norm_eps", 1e-5))

        self.obs_dim = int(actor_cfg["obs_dim"])
        self.action_dim = int(actor_cfg["action_dim"])
        self.actor_hidden_dim = int(actor_cfg["hidden_dim"])
        self.actor_mlp_dim = int(actor_cfg["mlp_dim"])
        self.actor_num_layers = int(actor_cfg["num_layers"])
        self._actor_input_eps = float(actor_cfg.get("input_norm_eps", 1e-5))

        self._enc_w = dict(enc_weights)
        self._actor_w = dict(actor_weights)
        self._encoder_hidden = np.zeros((self.enc_num_layers, 1, self.enc_hidden_dim), dtype=np.float64)
        self._actor_hidden = np.zeros((self.actor_num_layers, 1, self.actor_hidden_dim), dtype=np.float64)
        self.reset()

    @property
    def encoder_hidden(self) -> np.ndarray:
        return self._encoder_hidden.astype(np.float32, copy=True)

    @property
    def actor_hidden(self) -> np.ndarray:
        return self._actor_hidden.astype(np.float32, copy=True)

    def reset(self) -> None:
        self._encoder_hidden = np.zeros((self.enc_num_layers, 1, self.enc_hidden_dim), dtype=np.float64)
        self._actor_hidden = np.zeros((self.actor_num_layers, 1, self.actor_hidden_dim), dtype=np.float64)

    @classmethod
    def from_npz(
        cls,
        path: str | Path,
        *,
        expected_contract_sha256: str | None = None,
    ) -> NumpyNinoAIActor:
        npz_path = Path(path)
        if not npz_path.is_file():
            raise FileNotFoundError(f"Actor NPZ archive not found: {npz_path}")

        with np.load(str(npz_path), allow_pickle=False) as archive:
            if "metadata_json" not in archive:
                raise ValueError("Missing metadata_json in NPZ archive")
            meta = json.loads(str(archive["metadata_json"].item()))
            if not isinstance(meta, Mapping):
                raise ValueError("Malformed metadata_json in NPZ archive")

            envelope = OperatingEnvelope(**meta["envelope"])
            computed_identity = contract_identity(envelope)
            saved_sha = str(meta.get("contract_sha256", ""))
            if not saved_sha or saved_sha != computed_identity["sha256"]:
                raise ValueError(
                    f"Contract SHA-256 mismatch: expected {computed_identity['sha256']}, got {saved_sha}"
                )
            ident_meta = meta.get("contract_identity")
            if isinstance(ident_meta, Mapping) and ident_meta.get("sha256") != saved_sha:
                raise ValueError("Inconsistent contract_identity sha256 in NPZ metadata")
            if expected_contract_sha256 is not None and saved_sha != expected_contract_sha256:
                raise ValueError(
                    f"Expected contract SHA-256 {expected_contract_sha256}, got {saved_sha}"
                )

            saved_names = tuple(meta.get("feature_names", ()))
            if saved_names != FEATURE_NAMES:
                raise ValueError(f"FEATURE_NAMES mismatch in NPZ archive: {saved_names} != {FEATURE_NAMES}")

            saved_scales = meta.get("feature_scales")
            if not isinstance(saved_scales, Mapping) or set(saved_scales.keys()) != set(FEATURE_SCALES.keys()):
                raise ValueError("FEATURE_SCALES keys mismatch in NPZ archive")
            for name in FEATURE_NAMES:
                if not math.isclose(float(saved_scales[name]), float(FEATURE_SCALES[name]), rel_tol=0.0, abs_tol=1e-12):
                    raise ValueError(
                        f"FEATURE_SCALES mismatch for {name}: {saved_scales[name]} != {FEATURE_SCALES[name]}"
                    )

            enc_cfg = dict(meta["encoder"])
            actor_cfg = dict(meta["actor"])
            enc_num_layers = int(enc_cfg["num_layers"])
            actor_num_layers = int(actor_cfg["num_layers"])
            num_mlp_layers = int(actor_cfg["num_mlp_layers"])

            enc_weights = {
                "in_w_t": np.ascontiguousarray(archive["enc_input_linear_weight"].astype(np.float64).T),
                "in_b": np.ascontiguousarray(archive["enc_input_linear_bias"].astype(np.float64)),
                "in_norm_w": np.ascontiguousarray(archive["enc_input_norm_weight"].astype(np.float64)),
                "in_norm_b": np.ascontiguousarray(archive["enc_input_norm_bias"].astype(np.float64)),
                "gru_layers": _prepare_gru_layers(archive, "enc", enc_num_layers),
                "out_w_t": np.ascontiguousarray(archive["enc_out_linear_weight"].astype(np.float64).T),
                "out_b": np.ascontiguousarray(archive["enc_out_linear_bias"].astype(np.float64)),
                "out_norm_w": np.ascontiguousarray(archive["enc_out_norm_weight"].astype(np.float64)),
                "out_norm_b": np.ascontiguousarray(archive["enc_out_norm_bias"].astype(np.float64)),
            }

            mlp_layers = [
                (
                    np.ascontiguousarray(archive[f"actor_mlp_{idx}_weight"].astype(np.float64).T),
                    np.ascontiguousarray(archive[f"actor_mlp_{idx}_bias"].astype(np.float64)),
                )
                for idx in range(num_mlp_layers)
            ]
            actor_weights = {
                "in_w_t": np.ascontiguousarray(archive["actor_input_linear_weight"].astype(np.float64).T),
                "in_b": np.ascontiguousarray(archive["actor_input_linear_bias"].astype(np.float64)),
                "in_norm_w": np.ascontiguousarray(archive["actor_input_norm_weight"].astype(np.float64)),
                "in_norm_b": np.ascontiguousarray(archive["actor_input_norm_bias"].astype(np.float64)),
                "gru_layers": _prepare_gru_layers(archive, "actor", actor_num_layers),
                "mlp_layers": mlp_layers,
                "mean_w_t": np.ascontiguousarray(archive["actor_mean_weight"].astype(np.float64).T),
                "mean_b": np.ascontiguousarray(archive["actor_mean_bias"].astype(np.float64)),
            }

        return cls(
            envelope=envelope,
            contract_sha256=saved_sha,
            metadata=meta,
            enc_cfg=enc_cfg,
            actor_cfg=actor_cfg,
            enc_weights=enc_weights,
            actor_weights=actor_weights,
        )

    def encode_features(
        self,
        features_norm: np.ndarray,
        encoder_hidden: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        arr = np.asarray(features_norm, dtype=np.float64)
        if not np.all(np.isfinite(arr)):
            raise ValueError("features_norm must contain finite values")

        squeeze_batch = False
        if arr.ndim == 1:
            if arr.shape != (self.feature_dim,):
                raise ValueError(f"Expected shape ({self.feature_dim},), got {arr.shape}")
            seq = arr[None, None, :]
            squeeze_batch = True
        elif arr.ndim == 2:
            if arr.shape[1] != self.feature_dim:
                raise ValueError(f"Expected shape (B, {self.feature_dim}), got {arr.shape}")
            seq = arr[:, None, :]
        elif arr.ndim == 3:
            if arr.shape[2] != self.feature_dim or arr.shape[1] < 1:
                raise ValueError(f"Expected shape (B, T>=1, {self.feature_dim}), got {arr.shape}")
            seq = arr
        else:
            raise ValueError(f"Expected 1D, 2D, or 3D features_norm, got shape {arr.shape}")

        batch_size, seq_len, _ = seq.shape
        expected_h_shape = (self.enc_num_layers, batch_size, self.enc_hidden_dim)
        if encoder_hidden is None:
            if batch_size == 1:
                h = self._encoder_hidden.copy()
            else:
                h = np.zeros(expected_h_shape, dtype=np.float64)
        else:
            h = np.array(encoder_hidden, dtype=np.float64, copy=True)
            if h.shape != expected_h_shape or not np.all(np.isfinite(h)):
                raise ValueError(f"Expected finite encoder_hidden of shape {expected_h_shape}, got {h.shape}")

        w = self._enc_w
        proj = _silu(
            _layer_norm(
                seq @ w["in_w_t"] + w["in_b"],
                w["in_norm_w"],
                w["in_norm_b"],
                self._enc_input_eps,
            )
        )

        last_out = np.empty((batch_size, self.enc_hidden_dim), dtype=np.float64)
        for t in range(seq_len):
            layer_in = proj[:, t, :]
            next_layers = []
            for layer_idx, gru_layer in enumerate(w["gru_layers"]):
                h_l = _gru_step(
                    layer_in,
                    h[layer_idx],
                    gru_layer["w_ih_t"],
                    gru_layer["w_hh_t"],
                    gru_layer["b_ih"],
                    gru_layer["b_hh"],
                    self.enc_hidden_dim,
                )
                next_layers.append(h_l)
                layer_in = h_l
            h = np.stack(next_layers, axis=0)
            last_out = layer_in

        latent = _layer_norm(
            last_out @ w["out_w_t"] + w["out_b"],
            w["out_norm_w"],
            w["out_norm_b"],
            self._enc_out_eps,
        )

        if encoder_hidden is None and batch_size == 1:
            self._encoder_hidden = h.copy()

        latent_out = latent[0] if squeeze_batch else latent
        return latent_out.astype(np.float32), h.astype(np.float32)

    def select_action(
        self,
        policy_obs: np.ndarray,
        prev_accepted_action: np.ndarray,
        actor_hidden: np.ndarray | None = None,
    ) -> tuple[np.ndarray, float, np.ndarray]:
        obs_arr = np.asarray(policy_obs, dtype=np.float64)
        prev_arr = np.asarray(prev_accepted_action, dtype=np.float64)
        if not np.all(np.isfinite(obs_arr)) or not np.all(np.isfinite(prev_arr)):
            raise ValueError("policy_obs and prev_accepted_action must be finite")

        if obs_arr.ndim == 1:
            obs_arr = obs_arr[None, :]
        elif obs_arr.ndim != 2 or obs_arr.shape[0] != 1:
            raise ValueError(f"Expected policy_obs shape ({self.obs_dim},) or (1, {self.obs_dim}), got {obs_arr.shape}")
        if obs_arr.shape[1] != self.obs_dim:
            raise ValueError(f"Expected obs_dim={self.obs_dim}, got {obs_arr.shape[1]}")

        if prev_arr.ndim == 1:
            prev_arr = prev_arr[None, :]
        elif prev_arr.ndim != 2 or prev_arr.shape[0] != 1:
            raise ValueError(
                f"Expected prev_accepted_action shape ({self.action_dim},) or (1, {self.action_dim}), "
                f"got {prev_arr.shape}"
            )
        if prev_arr.shape[1] != self.action_dim:
            raise ValueError(f"Expected action_dim={self.action_dim}, got {prev_arr.shape[1]}")

        expected_h_shape = (self.actor_num_layers, 1, self.actor_hidden_dim)
        if actor_hidden is None:
            h = self._actor_hidden.copy()
        else:
            h = np.array(actor_hidden, dtype=np.float64, copy=True)
            if h.shape != expected_h_shape or not np.all(np.isfinite(h)):
                raise ValueError(f"Expected finite actor_hidden of shape {expected_h_shape}, got {h.shape}")

        w = self._actor_w
        x = np.concatenate((obs_arr, prev_arr), axis=-1)
        proj = _silu(
            _layer_norm(
                x @ w["in_w_t"] + w["in_b"],
                w["in_norm_w"],
                w["in_norm_b"],
                self._actor_input_eps,
            )
        )

        layer_in = proj
        next_layers = []
        for layer_idx, gru_layer in enumerate(w["gru_layers"]):
            h_l = _gru_step(
                layer_in,
                h[layer_idx],
                gru_layer["w_ih_t"],
                gru_layer["w_hh_t"],
                gru_layer["b_ih"],
                gru_layer["b_hh"],
                self.actor_hidden_dim,
            )
            next_layers.append(h_l)
            layer_in = h_l
        h_next = np.stack(next_layers, axis=0)

        mlp_h = layer_in
        for wt, b in w["mlp_layers"]:
            mlp_h = _silu(mlp_h @ wt + b)

        mean = mlp_h @ w["mean_w_t"] + w["mean_b"]
        action = np.tanh(mean)[0].astype(np.float32)

        if actor_hidden is None:
            self._actor_hidden = h_next.copy()

        alpha = self.action_to_alpha(float(action[0]))
        return action, alpha, h_next.astype(np.float32)

    def select_controls(
        self,
        policy_obs: np.ndarray,
        prev_accepted_action: np.ndarray,
        actor_hidden: np.ndarray | None = None,
    ) -> tuple[np.ndarray, tuple[float, float], np.ndarray]:
        action, alpha, h_next = self.select_action(policy_obs, prev_accepted_action, actor_hidden)
        yaw_res = self.action_to_yaw_residual(float(action[1])) if action.size >= 2 else 0.0
        return action, (alpha, yaw_res), h_next

    def action_to_alpha(self, action: float) -> float:
        if not is_finite_number(action):
            raise ValueError("action must be finite")
        clipped = max(-1.0, min(1.0, float(action)))
        span = self.envelope.max_alpha - self.envelope.min_alpha
        return float(self.envelope.min_alpha + 0.5 * (clipped + 1.0) * span)

    def action_to_yaw_residual(self, action_val: float) -> float:
        if not is_finite_number(action_val):
            raise ValueError("action_val must be finite")
        clipped = max(-1.0, min(1.0, float(action_val)))
        return float(clipped * self.envelope.max_yaw_residual_rad_s)


def _tensor_to_numpy(tensor: Any) -> np.ndarray:
    return tensor.detach().cpu().numpy().astype(np.float32, copy=True)


def _resolve_export_components(runtime_or_components: Any) -> tuple[Any, Any, OperatingEnvelope, str | None]:
    from .history import GRUTemporalEncoder, MultiTimescaleEncoder
    from .learning import RecurrentActor, RecurrentSAC

    if isinstance(runtime_or_components, Mapping):
        temporal_encoder = runtime_or_components.get("temporal_encoder")
        sac_or_actor = runtime_or_components.get("sac_policy")
        if sac_or_actor is None and "sac_policy" not in runtime_or_components:
            sac_or_actor = runtime_or_components.get("actor")
        envelope = runtime_or_components.get("envelope")
    else:
        temporal_encoder = getattr(runtime_or_components, "temporal_encoder", None)
        sac_or_actor = getattr(runtime_or_components, "sac_policy", None)
        if sac_or_actor is None and not hasattr(runtime_or_components, "sac_policy"):
            sac_or_actor = getattr(runtime_or_components, "actor", None)
        envelope = getattr(runtime_or_components, "envelope", None)

    if temporal_encoder is None:
        raise ValueError("Missing temporal_encoder (expected GRUTemporalEncoder)")
    if isinstance(temporal_encoder, MultiTimescaleEncoder):
        raise ValueError("MultiTimescaleEncoder is not supported for NPZ export; expected GRUTemporalEncoder")
    if not isinstance(temporal_encoder, GRUTemporalEncoder):
        raise ValueError(
            f"Unsupported temporal_encoder type {type(temporal_encoder).__name__}; expected GRUTemporalEncoder"
        )

    if sac_or_actor is None:
        raise ValueError("Missing sac_policy / RecurrentActor for NPZ export")

    policy_contract_sha: str | None = None
    if isinstance(sac_or_actor, RecurrentSAC):
        actor = sac_or_actor.actor
        policy_contract_sha = sac_or_actor.contract_sha256
        if envelope is None:
            envelope = sac_or_actor.envelope
    elif isinstance(sac_or_actor, RecurrentActor):
        actor = sac_or_actor
    else:
        raise ValueError(
            f"Unsupported sac_policy type {type(sac_or_actor).__name__}; expected RecurrentSAC or RecurrentActor"
        )

    if not isinstance(envelope, OperatingEnvelope):
        raise ValueError("Missing or invalid envelope (expected OperatingEnvelope)")

    if temporal_encoder.feature_dim != FEATURE_DIM:
        raise ValueError(
            f"GRUTemporalEncoder feature_dim ({temporal_encoder.feature_dim}) != FEATURE_DIM ({FEATURE_DIM})"
        )

    return temporal_encoder, actor, envelope, policy_contract_sha


def _extract_sequential_linear_norm_silu(module: Any, name: str, nn_mod: Any) -> tuple[Any, Any]:
    if not isinstance(module, nn_mod.Sequential) or len(module) != 3:
        raise ValueError(f"Expected {name} to be Sequential(Linear, LayerNorm, SiLU)")
    linear, norm, act = module[0], module[1], module[2]
    if not isinstance(linear, nn_mod.Linear) or not isinstance(norm, nn_mod.LayerNorm) or not isinstance(act, nn_mod.SiLU):
        raise ValueError(f"Unexpected layer types in {name}")
    return linear, norm


def _extract_gru_weights(gru: Any, prefix: str, nn_mod: Any) -> dict[str, np.ndarray]:
    if not isinstance(gru, nn_mod.GRU) or gru.bidirectional:
        raise ValueError(f"Expected unidirectional nn.GRU for {prefix}")
    arrays: dict[str, np.ndarray] = {}
    for idx in range(gru.num_layers):
        for kind in ("weight_ih", "weight_hh", "bias_ih", "bias_hh"):
            key = f"{kind}_l{idx}"
            tensor = getattr(gru, key, None)
            if tensor is None:
                raise ValueError(f"Missing GRU parameter {key} on {prefix}")
            arrays[f"{prefix}_gru_{key}"] = _tensor_to_numpy(tensor)
    return arrays


def _verify_parity(
    *,
    temporal_encoder: Any,
    actor: Any,
    envelope: OperatingEnvelope,
    out_path: Path,
    contract_sha256: str,
    verify_samples: int,
    seed: int,
    tolerance: float,
) -> dict[str, Any]:
    import torch
    from .learning import action_to_alpha, action_to_controls

    if verify_samples < 1:
        raise ValueError("verify_samples must be >= 1")

    np_actor = NumpyNinoAIActor.from_npz(out_path, expected_contract_sha256=contract_sha256)
    rng = np.random.default_rng(seed)

    enc_ref = next(temporal_encoder.parameters())
    act_ref = next(actor.parameters())

    seq_len = min(16, int(verify_samples))
    max_latent_err = 0.0
    max_action_err = 0.0
    max_alpha_err = 0.0
    max_yaw_res_err = 0.0
    numpy_time_s = 0.0

    torch_enc_h = temporal_encoder.reset_state(1, device=enc_ref.device, dtype=enc_ref.dtype)
    torch_act_h = actor.reset_state(1, device=act_ref.device, dtype=act_ref.dtype)
    np_actor.reset()

    with torch.no_grad():
        for step_idx in range(int(verify_samples)):
            if step_idx > 0 and step_idx % seq_len == 0:
                torch_enc_h = temporal_encoder.reset_state(1, device=enc_ref.device, dtype=enc_ref.dtype)
                torch_act_h = actor.reset_state(1, device=act_ref.device, dtype=act_ref.dtype)
                np_actor.reset()

            feat_norm = rng.uniform(-5.0, 5.0, size=(FEATURE_DIM,)).astype(np.float32)
            feat_t = torch.as_tensor(feat_norm, dtype=enc_ref.dtype, device=enc_ref.device).unsqueeze(0)
            torch_latent, torch_enc_h = temporal_encoder(feat_t, torch_enc_h)
            torch_latent_np = torch_latent.squeeze(0).detach().cpu().numpy().astype(np.float64)

            t0 = perf_counter()
            np_latent, _ = np_actor.encode_features(feat_norm)
            numpy_time_s += perf_counter() - t0
            max_latent_err = max(max_latent_err, float(np.max(np.abs(torch_latent_np - np_latent.astype(np.float64)))))

            policy_obs = rng.uniform(-5.0, 5.0, size=(actor.obs_dim,)).astype(np.float32)
            if actor.obs_dim >= temporal_encoder.latent_dim:
                policy_obs[: temporal_encoder.latent_dim] = np_latent
            prev_act = rng.uniform(-1.0, 1.0, size=(actor.action_dim,)).astype(np.float32)

            obs_t = torch.as_tensor(policy_obs, dtype=act_ref.dtype, device=act_ref.device).unsqueeze(0)
            prev_t = torch.as_tensor(prev_act, dtype=act_ref.dtype, device=act_ref.device).unsqueeze(0)
            torch_act, _, torch_act_h = actor.act(obs_t, prev_t, torch_act_h, deterministic=True)
            torch_act_np = torch_act.squeeze(0).detach().cpu().numpy().astype(np.float64)

            if actor.action_dim >= 2:
                torch_alpha, torch_yaw_res = action_to_controls(torch_act_np, envelope)
                t1 = perf_counter()
                np_act, (np_alpha, np_yaw_res), _ = np_actor.select_controls(policy_obs, prev_act)
                numpy_time_s += perf_counter() - t1
                max_yaw_res_err = max(max_yaw_res_err, abs(float(torch_yaw_res) - float(np_yaw_res)))
            else:
                torch_alpha = float(action_to_alpha(float(torch_act_np[0]), envelope))
                t1 = perf_counter()
                np_act, np_alpha, _ = np_actor.select_action(policy_obs, prev_act)
                numpy_time_s += perf_counter() - t1

            max_action_err = max(max_action_err, float(np.max(np.abs(torch_act_np - np_act.astype(np.float64)))))
            max_alpha_err = max(max_alpha_err, abs(torch_alpha - float(np_alpha)))

    max_abs_error = max(max_latent_err, max_action_err, max_alpha_err, max_yaw_res_err)
    if max_abs_error >= tolerance:
        raise RuntimeError(
            f"NumPy export parity check failed: max_abs_error={max_abs_error:.3e} >= {tolerance:.3e} "
            f"(latent={max_latent_err:.3e}, action={max_action_err:.3e}, "
            f"alpha={max_alpha_err:.3e}, yaw_res={max_yaw_res_err:.3e})"
        )

    return {
        "verify_samples": int(verify_samples),
        "max_latent_error": max_latent_err,
        "max_action_error": max_action_err,
        "max_alpha_error": max_alpha_err,
        "max_yaw_residual_error": max_yaw_res_err,
        "max_abs_error": max_abs_error,
        "avg_numpy_latency_ms": (numpy_time_s * 1000.0) / float(verify_samples),
    }


def export_ninoai_actor_npz(
    runtime_or_components: Any,
    output_path: str | Path,
    *,
    verify: bool = True,
    verify_samples: int = 64,
    seed: int = 42,
    tolerance: float = 1e-5,
) -> dict[str, Any]:
    from torch import nn

    temporal_encoder, actor, envelope, policy_contract_sha = _resolve_export_components(runtime_or_components)
    ident = contract_identity(envelope)
    if policy_contract_sha is not None and policy_contract_sha != ident["sha256"]:
        raise ValueError(
            f"Contract SHA-256 mismatch: RecurrentSAC={policy_contract_sha}, OperatingEnvelope={ident['sha256']}"
        )

    enc_in_lin, enc_in_norm = _extract_sequential_linear_norm_silu(
        temporal_encoder.input_proj, "temporal_encoder.input_proj", nn
    )
    if not isinstance(temporal_encoder.out_proj, nn.Sequential) or len(temporal_encoder.out_proj) != 2:
        raise ValueError("Expected temporal_encoder.out_proj to be Sequential(Linear, LayerNorm)")
    enc_out_lin, enc_out_norm = temporal_encoder.out_proj[0], temporal_encoder.out_proj[1]
    if not isinstance(enc_out_lin, nn.Linear) or not isinstance(enc_out_norm, nn.LayerNorm):
        raise ValueError("Unexpected layer types in temporal_encoder.out_proj")

    act_in_lin, act_in_norm = _extract_sequential_linear_norm_silu(
        actor.input_proj, "actor.input_proj", nn
    )
    if not isinstance(actor.mlp, nn.Sequential):
        raise ValueError("Expected actor.mlp to be nn.Sequential")
    mlp_linears: list[Any] = []
    for mod in actor.mlp:
        if isinstance(mod, nn.Linear):
            mlp_linears.append(mod)
        elif not isinstance(mod, nn.SiLU):
            raise ValueError(f"Unsupported layer in actor.mlp: {type(mod).__name__}")
    if not mlp_linears:
        raise ValueError("actor.mlp contains no Linear layers")
    if not isinstance(actor.mean_head, nn.Linear):
        raise ValueError(f"Expected nn.Linear for actor.mean_head, got {type(actor.mean_head).__name__}")

    arrays: dict[str, np.ndarray] = {
        "enc_input_linear_weight": _tensor_to_numpy(enc_in_lin.weight),
        "enc_input_linear_bias": _tensor_to_numpy(enc_in_lin.bias),
        "enc_input_norm_weight": _tensor_to_numpy(enc_in_norm.weight),
        "enc_input_norm_bias": _tensor_to_numpy(enc_in_norm.bias),
        "enc_out_linear_weight": _tensor_to_numpy(enc_out_lin.weight),
        "enc_out_linear_bias": _tensor_to_numpy(enc_out_lin.bias),
        "enc_out_norm_weight": _tensor_to_numpy(enc_out_norm.weight),
        "enc_out_norm_bias": _tensor_to_numpy(enc_out_norm.bias),
        "actor_input_linear_weight": _tensor_to_numpy(act_in_lin.weight),
        "actor_input_linear_bias": _tensor_to_numpy(act_in_lin.bias),
        "actor_input_norm_weight": _tensor_to_numpy(act_in_norm.weight),
        "actor_input_norm_bias": _tensor_to_numpy(act_in_norm.bias),
        "actor_mean_weight": _tensor_to_numpy(actor.mean_head.weight),
        "actor_mean_bias": _tensor_to_numpy(actor.mean_head.bias),
    }
    arrays.update(_extract_gru_weights(temporal_encoder.gru, "enc", nn))
    arrays.update(_extract_gru_weights(actor.gru, "actor", nn))
    for idx, lin in enumerate(mlp_linears):
        arrays[f"actor_mlp_{idx}_weight"] = _tensor_to_numpy(lin.weight)
        arrays[f"actor_mlp_{idx}_bias"] = _tensor_to_numpy(lin.bias)

    metadata: dict[str, Any] = {
        "format_version": 1,
        "contract_id": CONTRACT_ID,
        "contract_version": CONTRACT_VERSION,
        "contract_sha256": ident["sha256"],
        "contract_identity": ident,
        "envelope": asdict(envelope),
        "feature_names": list(FEATURE_NAMES),
        "feature_units": dict(FEATURE_UNITS),
        "feature_scales": dict(FEATURE_SCALES),
        "pred_state_names": list(PRED_STATE_NAMES),
        "encoder": {
            "feature_dim": int(temporal_encoder.feature_dim),
            "hidden_dim": int(temporal_encoder.hidden_dim),
            "latent_dim": int(temporal_encoder.latent_dim),
            "num_layers": int(temporal_encoder.num_layers),
            "input_norm_eps": float(enc_in_norm.eps),
            "out_norm_eps": float(enc_out_norm.eps),
        },
        "actor": {
            "obs_dim": int(actor.obs_dim),
            "action_dim": int(actor.action_dim),
            "hidden_dim": int(actor.hidden_dim),
            "mlp_dim": int(actor.mlp_dim),
            "num_layers": int(actor.gru.num_layers),
            "num_mlp_layers": len(mlp_linears),
            "input_norm_eps": float(act_in_norm.eps),
        },
    }
    arrays["metadata_json"] = np.array(json.dumps(metadata, sort_keys=True))

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp")

    enc_was_training = temporal_encoder.training
    act_was_training = actor.training
    temporal_encoder.eval()
    actor.eval()
    try:
        try:
            # Pass an open binary handle so np.savez does not append ".npz" to tmp_path.
            with tmp_path.open("wb") as f:
                np.savez(f, **arrays)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, out_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        result: dict[str, Any] = {
            "output_path": str(out_path),
            "output_bytes": int(out_path.stat().st_size),
            "contract_sha256": ident["sha256"],
            "feature_dim": int(temporal_encoder.feature_dim),
            "latent_dim": int(temporal_encoder.latent_dim),
            "obs_dim": int(actor.obs_dim),
            "action_dim": int(actor.action_dim),
            "verified": bool(verify),
        }
        if verify:
            result.update(
                _verify_parity(
                    temporal_encoder=temporal_encoder,
                    actor=actor,
                    envelope=envelope,
                    out_path=out_path,
                    contract_sha256=ident["sha256"],
                    verify_samples=verify_samples,
                    seed=seed,
                    tolerance=tolerance,
                )
            )
        return result
    finally:
        if enc_was_training:
            temporal_encoder.train()
        if act_was_training:
            actor.train()


__all__ = [
    "NumpyNinoAIActor",
    "export_ninoai_actor_npz",
]
