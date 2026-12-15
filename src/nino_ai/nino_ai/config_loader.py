from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import torch
import yaml

from .contracts import (
    FEATURE_DIM,
    OperatingEnvelope,
    _sha256_canonical,
    contract_identity,
    is_finite_number,
)
from .governor import GovernorConfig, RiskWeights
from .learning import PIDLagrangianConfig, RecurrentSACConfig
from .reward import RewardConfig

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_REQUIRED_TOP_LEVEL_SECTIONS = frozenset({"envelope", "governor", "sac", "reward", "gazebo", "training"})
_OPTIONAL_TOP_LEVEL_SECTIONS = frozenset({"lagrangian"})
_TOP_LEVEL_SECTIONS = _REQUIRED_TOP_LEVEL_SECTIONS | _OPTIONAL_TOP_LEVEL_SECTIONS


class _UniqueKeysLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, Any]:
    pairs = loader.construct_pairs(node, deep=True)
    keys: set[str] = set()
    for key, _ in pairs:
        if type(key) is not str or key in keys:
            raise ValueError(f"Configuration mapping keys must be unique strings, got {key!r}")
        keys.add(key)
    return dict(pairs)


_UniqueKeysLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def expected_policy_obs_dim(encoder_latent_dim: int) -> int:
    if type(encoder_latent_dim) is not int or encoder_latent_dim < 1:
        raise ValueError("encoder_latent_dim must be an integer >= 1")
    # Mirrors NinoAIRuntime.policy_obs_dim without importing runtime.py (avoids circular imports).
    return encoder_latent_dim + FEATURE_DIM + 12


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: set[str], section: str) -> None:
    unknown = set(mapping.keys()) - allowed
    if unknown:
        raise ValueError(f"Unknown keys in {section}: {sorted(unknown)}")


def _coerce_float(value: Any, name: str) -> float:
    if not is_finite_number(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def _require_int(value: Any, name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean, got {value!r}")
    return value


def _require_nonempty_str(value: Any, name: str) -> str:
    if type(value) is not str or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value


def _coerce_fields(
    raw: Mapping[str, Any],
    section: str,
    *,
    allowed: set[str],
    float_fields: set[str] = frozenset(),
    int_fields: set[str] = frozenset(),
    bool_fields: set[str] = frozenset(),
    str_fields: set[str] = frozenset(),
    nullable_float_fields: set[str] = frozenset(),
    nullable_int_fields: set[str] = frozenset(),
    nullable_str_fields: set[str] = frozenset(),
    passthrough_fields: set[str] = frozenset(),
) -> dict[str, Any]:
    _reject_unknown_keys(raw, allowed, section)
    out: dict[str, Any] = {}
    for key, val in raw.items():
        fqn = f"{section}.{key}"
        if key in passthrough_fields:
            out[key] = val
        elif key in float_fields:
            out[key] = _coerce_float(val, fqn)
        elif key in int_fields:
            out[key] = _require_int(val, fqn)
        elif key in bool_fields:
            out[key] = _require_bool(val, fqn)
        elif key in str_fields:
            out[key] = _require_nonempty_str(val, fqn)
        elif key in nullable_float_fields:
            out[key] = None if val is None else _coerce_float(val, fqn)
        elif key in nullable_int_fields:
            out[key] = None if val is None else _require_int(val, fqn)
        elif key in nullable_str_fields:
            out[key] = None if val is None else _require_nonempty_str(val, fqn)
    return out


@dataclass(frozen=True)
class GazeboTaskConfig:
    cruise_m_s: float = 0.75
    route_length_m: float = 11.0
    max_path_deviation_m: float = 0.20
    deadline_s: float = 45.0
    kp_y: float = 2.60
    kp_yaw: float = 2.20
    kd_yaw: float = 0.18
    max_nominal_yaw_rad_s: float | None = None
    goal_xy_tolerance_m: float = 0.25
    worlds: tuple[str, ...] = ("long_hall", "ramp_7cm", "long_hall", "pothole_2cm")
    effort_drive_config: str = "config/effort_drive_matched_075ms.yaml"
    inner_loop: str = "pi"
    urdf_file: str | None = None
    world_name: str = "long_hall"
    ros_domain_id: int = 139
    headless: bool = True
    startup_timeout_s: float = 45.0
    step_timeout_s: float = 5.0
    windowed_fast_telemetry: bool = False

    def __post_init__(self) -> None:
        for name in (
            "cruise_m_s",
            "route_length_m",
            "max_path_deviation_m",
            "deadline_s",
            "kp_y",
            "kp_yaw",
            "goal_xy_tolerance_m",
            "startup_timeout_s",
            "step_timeout_s",
        ):
            val = _coerce_float(getattr(self, name), f"gazebo.{name}")
            if val <= 0.0:
                raise ValueError(f"gazebo.{name} must be strictly positive")
            object.__setattr__(self, name, val)

        kd_yaw_val = _coerce_float(self.kd_yaw, "gazebo.kd_yaw")
        if kd_yaw_val < 0.0:
            raise ValueError("gazebo.kd_yaw must be non-negative")
        object.__setattr__(self, "kd_yaw", kd_yaw_val)

        if self.max_nominal_yaw_rad_s is not None:
            max_nom_yaw = _coerce_float(self.max_nominal_yaw_rad_s, "gazebo.max_nominal_yaw_rad_s")
            if max_nom_yaw <= 0.0:
                raise ValueError("gazebo.max_nominal_yaw_rad_s must be strictly positive")
            object.__setattr__(self, "max_nominal_yaw_rad_s", max_nom_yaw)

        if self.goal_xy_tolerance_m >= self.route_length_m:
            raise ValueError("gazebo.goal_xy_tolerance_m must be strictly less than gazebo.route_length_m")

        if not isinstance(self.worlds, (list, tuple)):
            raise ValueError("gazebo.worlds must be a sequence of non-empty strings")
        worlds_tuple = tuple(self.worlds)
        if not worlds_tuple:
            raise ValueError("gazebo.worlds must not be empty")
        for idx, world in enumerate(worlds_tuple):
            _require_nonempty_str(world, f"gazebo.worlds[{idx}]")
        object.__setattr__(self, "worlds", worlds_tuple)

        _require_nonempty_str(self.effort_drive_config, "gazebo.effort_drive_config")
        _require_nonempty_str(self.inner_loop, "gazebo.inner_loop")
        if self.inner_loop not in ("pi", "dec_ladrc"):
            raise ValueError(
                f"gazebo.inner_loop must be 'pi' or 'dec_ladrc', got {self.inner_loop!r}"
            )
        if self.urdf_file is not None:
            _require_nonempty_str(self.urdf_file, "gazebo.urdf_file")
        _require_nonempty_str(self.world_name, "gazebo.world_name")

        domain_id = _require_int(self.ros_domain_id, "gazebo.ros_domain_id")
        if domain_id < 0:
            raise ValueError("gazebo.ros_domain_id must be >= 0")
        _require_bool(self.headless, "gazebo.headless")
        _require_bool(self.windowed_fast_telemetry, "gazebo.windowed_fast_telemetry")


@dataclass(frozen=True)
class TrainingConfig:
    seed: int = 42
    total_episodes: int = 200
    updates_per_episode: int = 16
    history_len: int = 5
    encoder_hidden_dim: int = 64
    encoder_latent_dim: int = 32
    wm_ensemble_size: int = 5
    wm_hidden_dim: int = 128
    window_per_world: int = 2
    keep_top_k: int = 5
    selection_mode: str = "gen2_reward"
    feasibility_v_floor_m_s: float = 0.52
    feasibility_sat_cap_pct: float = 25.0
    adr_mastery_gating: bool = False
    adr_demote_require_all_families: bool = False
    plr_replay_prob: float = 0.0
    tracker_tier_gated: bool = False

    def __post_init__(self) -> None:
        int_names = (
            "seed",
            "total_episodes",
            "updates_per_episode",
            "history_len",
            "encoder_hidden_dim",
            "encoder_latent_dim",
            "wm_ensemble_size",
            "wm_hidden_dim",
            "window_per_world",
            "keep_top_k",
        )
        for name in int_names:
            val = _require_int(getattr(self, name), f"training.{name}")
            min_val = 0 if name in ("seed", "updates_per_episode") else 1
            if val < min_val:
                raise ValueError(f"training.{name} must be >= {min_val}")
        if not (3 <= self.wm_ensemble_size <= 5):
            raise ValueError("training.wm_ensemble_size must lie in [3, 5]")
        mode = _require_nonempty_str(self.selection_mode, "training.selection_mode")
        if mode not in ("gen2_reward", "gen3_constrained"):
            raise ValueError(
                f"training.selection_mode must be 'gen2_reward' or 'gen3_constrained', got {mode!r}"
            )
        v_floor = _coerce_float(self.feasibility_v_floor_m_s, "training.feasibility_v_floor_m_s")
        if v_floor <= 0.0:
            raise ValueError("training.feasibility_v_floor_m_s must be strictly positive")
        object.__setattr__(self, "feasibility_v_floor_m_s", v_floor)
        sat_cap = _coerce_float(self.feasibility_sat_cap_pct, "training.feasibility_sat_cap_pct")
        if not (0.0 < sat_cap <= 100.0):
            raise ValueError("training.feasibility_sat_cap_pct must lie in (0.0, 100.0]")
        object.__setattr__(self, "feasibility_sat_cap_pct", sat_cap)
        _require_bool(self.adr_mastery_gating, "training.adr_mastery_gating")
        _require_bool(self.adr_demote_require_all_families, "training.adr_demote_require_all_families")
        _require_bool(self.tracker_tier_gated, "training.tracker_tier_gated")
        plr_p = _coerce_float(self.plr_replay_prob, "training.plr_replay_prob")
        if not (0.0 <= plr_p <= 1.0):
            raise ValueError("training.plr_replay_prob must lie in [0.0, 1.0]")
        object.__setattr__(self, "plr_replay_prob", plr_p)


@dataclass(frozen=True)
class NinoAIExperimentConfig:
    envelope: OperatingEnvelope
    governor: GovernorConfig
    sac: RecurrentSACConfig
    reward: RewardConfig
    gazebo: GazeboTaskConfig
    training: TrainingConfig
    config_sha256: str = ""
    contract: Mapping[str, Any] = field(default_factory=dict)
    lagrangian: PIDLagrangianConfig = PIDLagrangianConfig()

    def __post_init__(self) -> None:
        if type(self.config_sha256) is not str:
            raise ValueError("config_sha256 must be a string")
        if not isinstance(self.contract, Mapping):
            raise ValueError("contract must be a mapping")
        object.__setattr__(self, "contract", MappingProxyType(dict(self.contract)))


def _resolve_existing_file(raw_path: str, *, config_dir: Path | None, field_name: str) -> str:
    path_str = _require_nonempty_str(raw_path, field_name)
    candidate = Path(path_str)
    if candidate.is_absolute():
        if candidate.is_file():
            return str(candidate.resolve())
        if candidate.exists():
            raise ValueError(f"{field_name} is not a file: {candidate}")
        raise FileNotFoundError(f"{field_name} file not found: {candidate}")

    search_roots = [root for root in (config_dir, _PACKAGE_ROOT) if root is not None]
    non_file_hit: Path | None = None
    for root in search_roots:
        resolved = (root / candidate).resolve()
        if resolved.is_file():
            return str(resolved)
        if resolved.exists() and non_file_hit is None:
            non_file_hit = resolved

    if non_file_hit is not None:
        raise ValueError(f"{field_name} is not a file: {non_file_hit}")
    raise FileNotFoundError(f"{field_name} file not found: {path_str}")


def _validate_torch_device(device: str) -> None:
    _require_nonempty_str(device, "sac.device")
    try:
        torch.device(device)
    except (RuntimeError, TypeError, ValueError) as err:
        raise ValueError(f"Invalid sac.device {device!r}: {err}") from err


def _validate_with_config_dir(
    cfg: NinoAIExperimentConfig,
    *,
    config_dir: Path | None,
) -> NinoAIExperimentConfig:
    if not isinstance(cfg, NinoAIExperimentConfig):
        raise ValueError("cfg must be a NinoAIExperimentConfig")
    if not isinstance(cfg.envelope, OperatingEnvelope):
        raise ValueError("envelope must be an OperatingEnvelope")
    if not isinstance(cfg.governor, GovernorConfig):
        raise ValueError("governor must be a GovernorConfig")
    if not isinstance(cfg.governor.weights, RiskWeights):
        raise ValueError("governor.weights must be a RiskWeights")
    if not isinstance(cfg.sac, RecurrentSACConfig):
        raise ValueError("sac must be a RecurrentSACConfig")
    if not isinstance(cfg.reward, RewardConfig):
        raise ValueError("reward must be a RewardConfig")
    if not isinstance(cfg.gazebo, GazeboTaskConfig):
        raise ValueError("gazebo must be a GazeboTaskConfig")
    if not isinstance(cfg.training, TrainingConfig):
        raise ValueError("training must be a TrainingConfig")
    if not isinstance(cfg.lagrangian, PIDLagrangianConfig):
        raise ValueError("lagrangian must be a PIDLagrangianConfig")

    if cfg.envelope.hardware_authorized:
        raise ValueError("hardware_authorized=True is forbidden for Gazebo experiment configs")

    _validate_torch_device(cfg.sac.device)

    if cfg.sac.action_dim not in (1, 2):
        raise ValueError(f"sac.action_dim must be 1 or 2, got {cfg.sac.action_dim}")
    if cfg.sac.action_dim == 2 and cfg.envelope.max_yaw_residual_rad_s <= 0.0:
        raise ValueError("sac.action_dim=2 requires envelope.max_yaw_residual_rad_s > 0.0")

    if cfg.gazebo.cruise_m_s > cfg.envelope.max_forward_m_s:
        raise ValueError(
            f"gazebo.cruise_m_s ({cfg.gazebo.cruise_m_s}) exceeds "
            f"envelope.max_forward_m_s ({cfg.envelope.max_forward_m_s})"
        )
    if cfg.gazebo.route_length_m <= 0.0 or cfg.reward.route_length_m <= 0.0:
        raise ValueError("route_length_m must be strictly positive")
    if not cfg.gazebo.worlds:
        raise ValueError("gazebo.worlds must not be empty")

    expected_obs_dim = expected_policy_obs_dim(cfg.training.encoder_latent_dim)
    if cfg.sac.obs_dim != expected_obs_dim:
        raise ValueError(
            f"sac.obs_dim ({cfg.sac.obs_dim}) != expected policy_obs_dim({cfg.training.encoder_latent_dim}) "
            f"= {expected_obs_dim}"
        )

    effort_path = _resolve_existing_file(
        cfg.gazebo.effort_drive_config,
        config_dir=config_dir,
        field_name="gazebo.effort_drive_config",
    )
    urdf_path = (
        _resolve_existing_file(
            cfg.gazebo.urdf_file,
            config_dir=config_dir,
            field_name="gazebo.urdf_file",
        )
        if cfg.gazebo.urdf_file is not None
        else None
    )
    resolved_gazebo = replace(cfg.gazebo, effort_drive_config=effort_path, urdf_file=urdf_path)

    contract_dict = contract_identity(cfg.envelope)
    sha_payload = {
        "envelope": asdict(cfg.envelope),
        "governor": asdict(cfg.governor),
        "sac": asdict(cfg.sac),
        "reward": asdict(cfg.reward),
        "gazebo": asdict(resolved_gazebo),
        "training": asdict(cfg.training),
        "lagrangian": asdict(cfg.lagrangian),
        "contract_sha256": contract_dict["sha256"],
    }
    digest = _sha256_canonical(sha_payload)
    return NinoAIExperimentConfig(
        envelope=cfg.envelope,
        governor=cfg.governor,
        sac=cfg.sac,
        reward=cfg.reward,
        gazebo=resolved_gazebo,
        training=cfg.training,
        config_sha256=digest,
        contract=MappingProxyType(contract_dict),
        lagrangian=cfg.lagrangian,
    )


def validate_experiment_config(cfg: NinoAIExperimentConfig) -> NinoAIExperimentConfig:
    return _validate_with_config_dir(cfg, config_dir=None)


def _parse_envelope(raw: Mapping[str, Any]) -> OperatingEnvelope:
    env_fields = {f.name for f in fields(OperatingEnvelope)}
    kwargs = _coerce_fields(
        raw,
        "envelope",
        allowed=env_fields,
        float_fields=env_fields - {"hardware_authorized"},
        bool_fields={"hardware_authorized"},
    )
    return OperatingEnvelope(**kwargs)


def _parse_governor(raw: Mapping[str, Any]) -> GovernorConfig:
    gov_fields = {f.name for f in fields(GovernorConfig)}
    int_fields = {"horizon", "num_mc_samples"}
    str_fields = {"fallback_mode"}
    kwargs = _coerce_fields(
        raw,
        "governor",
        allowed=gov_fields,
        float_fields=gov_fields - int_fields - str_fields - {"weights"},
        int_fields=int_fields,
        str_fields=str_fields,
        passthrough_fields={"weights"},
    )
    if "weights" in kwargs:
        raw_weights = _require_mapping(kwargs["weights"], "governor.weights")
        weight_fields = {f.name for f in fields(RiskWeights)}
        weight_kwargs = _coerce_fields(
            raw_weights,
            "governor.weights",
            allowed=weight_fields,
            float_fields=weight_fields,
        )
        kwargs["weights"] = RiskWeights(**weight_kwargs)
    return GovernorConfig(**kwargs)


def _parse_sac(raw: Mapping[str, Any], encoder_latent_dim: int) -> RecurrentSACConfig:
    sac_fields = {f.name for f in fields(RecurrentSACConfig)}
    int_fields = {
        "action_dim",
        "hidden_dim",
        "mlp_dim",
        "seq_len",
        "burn_in",
        "batch_size",
        "max_episodes",
        "privileged_obs_dim",
    }
    float_fields = {
        "gamma",
        "tau",
        "actor_lr",
        "critic_lr",
        "alpha_lr",
        "init_alpha",
        "grad_clip_norm",
        "event_sample_prob",
    }
    kwargs = _coerce_fields(
        raw,
        "sac",
        allowed=sac_fields,
        float_fields=float_fields,
        int_fields=int_fields,
        str_fields={"device"},
        nullable_int_fields={"obs_dim"},
        nullable_float_fields={"target_entropy"},
    )
    if kwargs.get("obs_dim") is None:
        kwargs["obs_dim"] = expected_policy_obs_dim(encoder_latent_dim)
    return RecurrentSACConfig(**kwargs)


def _parse_reward(raw: Mapping[str, Any]) -> RewardConfig:
    reward_fields = {f.name for f in fields(RewardConfig)}
    kwargs = _coerce_fields(
        raw,
        "reward",
        allowed=reward_fields,
        float_fields=reward_fields,
    )
    return RewardConfig(**kwargs)


def _parse_gazebo(raw: Mapping[str, Any]) -> GazeboTaskConfig:
    gazebo_fields = {f.name for f in fields(GazeboTaskConfig)}
    float_fields = {
        "cruise_m_s",
        "route_length_m",
        "max_path_deviation_m",
        "deadline_s",
        "kp_y",
        "kp_yaw",
        "kd_yaw",
        "goal_xy_tolerance_m",
        "startup_timeout_s",
        "step_timeout_s",
    }
    kwargs = _coerce_fields(
        raw,
        "gazebo",
        allowed=gazebo_fields,
        float_fields=float_fields,
        int_fields={"ros_domain_id"},
        bool_fields={"headless", "windowed_fast_telemetry"},
        str_fields={"effort_drive_config", "inner_loop", "world_name"},
        nullable_float_fields={"max_nominal_yaw_rad_s"},
        nullable_str_fields={"urdf_file"},
        passthrough_fields={"worlds"},
    )
    return GazeboTaskConfig(**kwargs)


def _parse_training(raw: Mapping[str, Any]) -> TrainingConfig:
    training_fields = {f.name for f in fields(TrainingConfig)}
    float_fields = {"feasibility_v_floor_m_s", "feasibility_sat_cap_pct", "plr_replay_prob"}
    bool_fields = {"adr_mastery_gating", "adr_demote_require_all_families", "tracker_tier_gated"}
    str_fields = {"selection_mode"}
    int_fields = training_fields - float_fields - bool_fields - str_fields
    kwargs = _coerce_fields(
        raw,
        "training",
        allowed=training_fields,
        int_fields=int_fields,
        float_fields=float_fields,
        bool_fields=bool_fields,
        str_fields=str_fields,
    )
    return TrainingConfig(**kwargs)


def _parse_lagrangian(raw: Mapping[str, Any]) -> PIDLagrangianConfig:
    lag_fields = {f.name for f in fields(PIDLagrangianConfig)}
    kwargs = _coerce_fields(
        raw,
        "lagrangian",
        allowed=lag_fields,
        float_fields=lag_fields - {"enabled", "d_speed"},
        bool_fields={"enabled"},
        nullable_float_fields={"d_speed"},
    )
    return PIDLagrangianConfig(**kwargs)


def load_experiment_config(yaml_path: str | Path) -> NinoAIExperimentConfig:
    if isinstance(yaml_path, str):
        if not yaml_path.strip():
            raise ValueError("yaml_path must be a non-empty path")
        path = Path(yaml_path)
    elif isinstance(yaml_path, Path):
        path = yaml_path
    else:
        raise ValueError(f"yaml_path must be str or Path, got {type(yaml_path).__name__}")

    if not path.is_absolute() and not path.exists():
        pkg_candidate = _PACKAGE_ROOT / path
        if pkg_candidate.exists():
            path = pkg_candidate

    if not path.exists():
        raise FileNotFoundError(f"Experiment config not found: {path}")
    if not path.is_file():
        raise ValueError(f"Experiment config path is not a file: {path}")

    resolved_yaml = path.resolve()
    try:
        raw_root = yaml.load(resolved_yaml.read_text(encoding="utf-8"), Loader=_UniqueKeysLoader)
    except yaml.YAMLError as err:
        raise ValueError(f"Malformed YAML in {resolved_yaml}: {err}") from err

    root = _require_mapping(raw_root, "experiment config root")
    missing = _REQUIRED_TOP_LEVEL_SECTIONS - set(root.keys())
    unknown = set(root.keys()) - _TOP_LEVEL_SECTIONS
    if missing or unknown:
        raise ValueError(
            f"Experiment config sections mismatch (missing={sorted(missing)}, unknown={sorted(unknown)})"
        )

    training = _parse_training(_require_mapping(root["training"], "training"))
    envelope = _parse_envelope(_require_mapping(root["envelope"], "envelope"))
    governor = _parse_governor(_require_mapping(root["governor"], "governor"))
    sac = _parse_sac(_require_mapping(root["sac"], "sac"), training.encoder_latent_dim)
    reward = _parse_reward(_require_mapping(root["reward"], "reward"))
    gazebo = _parse_gazebo(_require_mapping(root["gazebo"], "gazebo"))
    lagrangian = (
        _parse_lagrangian(_require_mapping(root["lagrangian"], "lagrangian"))
        if "lagrangian" in root
        else PIDLagrangianConfig()
    )

    cfg = NinoAIExperimentConfig(
        envelope=envelope,
        governor=governor,
        sac=sac,
        reward=reward,
        gazebo=gazebo,
        training=training,
        lagrangian=lagrangian,
    )
    return _validate_with_config_dir(cfg, config_dir=resolved_yaml.parent)


__all__ = [
    "GazeboTaskConfig",
    "NinoAIExperimentConfig",
    "TrainingConfig",
    "expected_policy_obs_dim",
    "load_experiment_config",
    "validate_experiment_config",
]
