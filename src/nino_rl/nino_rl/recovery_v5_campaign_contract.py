"""Versioned v5 resource, replay, and simulator qualification boundary."""
from dataclasses import asdict, dataclass
from pathlib import Path

from . import recovery_runner as runner
from .recovery_campaign_contract import CHECKPOINT_FILES, PHYSICAL_TERMINALS as PRIOR_TERMINALS
from .recovery_training_contract import read_json, require_manifest, sha
from .recovery_v5_bank import CONFIG, FAMILIES, require_bank, sample_layout, v5_sources
from .recovery_v5_contract import load_config
from .recovery_v5_environment import CONTRACT_ID, V5Adapter
from .recovery_v5_runtime import runtime_configuration

CAMPAIGN_KIND = "nino_recovery_v5_campaign"
CHECKPOINT_KIND = "nino_recovery_v5_checkpoint"
PHYSICAL_TERMINALS = PRIOR_TERMINALS | {
    "intrinsic_deadline",
    "reference_intervention",
    "owner_intervention",
    "drive_fault",
}


@dataclass(frozen=True)
class CampaignRequest:
    prepared_root: Path
    families: tuple = FAMILIES
    transitions: int = 200000
    seed: int = 5511
    checkpoint_every: int = 25000
    checkpoint_keep: int = 10
    wall_seconds: int = 345600
    maximum_launches: int = 2000
    minimum_free_bytes: int = 4294967296
    raw_retention_bytes: int = 536870912
    successful_raw_keep: int = 2
    failed_raw_keep: int = 10
    resume: Path | None = None
    qualification_root: Path | None = None
    software_fixture: bool = False
    learning_starts: int = 1000
    evaluation_split: str = "heldout"
    episode_transition_limit: int = 400

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or "prepared_root" not in raw or set(raw) - set(cls.__dataclass_fields__):
            raise ValueError("Unknown or missing v5 request fields")
        value = dict(raw)
        for key in ("prepared_root", "resume", "qualification_root"):
            if value.get(key) is not None:
                if not isinstance(value[key], str) or not value[key].strip():
                    raise ValueError("Nonempty v5 path required")
                value[key] = Path(value[key]).expanduser().resolve()
        families = value.get("families", list(FAMILIES))
        if (
            not isinstance(families, list)
            or not families
            or len(set(families)) != len(families)
            or not set(families) <= set(FAMILIES)
        ):
            raise ValueError("V5 supports clean, tall_cable, asym_pothole, and mixed families only")
        value["families"] = tuple(families)
        request = cls(**value)
        for key, low, high in (
            ("transitions", 64, 1000000),
            ("seed", 0, 2**31 - 1),
            ("checkpoint_every", 1, 200000),
            ("checkpoint_keep", 2, 32),
            ("wall_seconds", 60, 604800),
            ("maximum_launches", 1, 4000),
            ("minimum_free_bytes", 2**31, 2**50),
            ("raw_retention_bytes", 2**28, 2**40),
            ("successful_raw_keep", 0, 20),
            ("failed_raw_keep", 0, 50),
            ("learning_starts", 1, 10000),
        ):
            if type(getattr(request, key)) is not int or not low <= getattr(request, key) <= high:
                raise ValueError("Invalid v5 limit " + key)
        if type(request.software_fixture) is not bool or request.episode_transition_limit != 400:
            raise ValueError("Explicit fixture flag and 400-step finite task required")
        if request.evaluation_split not in ("tune", "heldout"):
            raise ValueError("Evaluation must use tune or heldout split")
        if (
            not request.software_fixture
            and request.learning_starts != 1000
            or request.software_fixture
            and request.learning_starts != 32
        ):
            raise ValueError("Fixture warmup is 32; physical campaign warmup is 1000")
        if request.maximum_launches * 400 < request.transitions:
            raise ValueError("Insufficient launch budget")
        return request

    def state(self):
        value = asdict(self)
        value["families"] = list(self.families)
        for key in ("prepared_root", "resume", "qualification_root"):
            value[key] = None if value[key] is None else str(value[key])
        return value


def algorithm(request):
    return dict(
        name="TD3",
        actor_lr=load_config(CONFIG).learning_rate,
        critic_lr=load_config(CONFIG).learning_rate,
        gamma=0.99,
        tau=0.005,
        batch_size=256,
        buffer_size=min(200000, max(1000, request.transitions)),
        learning_starts=request.learning_starts,
        policy_delay=2,
        target_policy_noise=0.2,
        target_noise_clip=0.5,
        exploration_noise=0.10,
        exploration_noise_end=0.02,
        actor_initialization="zero_final_linear_and_sync_target",
        train_freq=1,
        gradient_steps=1,
        network_arch=[256, 256],
        learning_rate_semantics="one_shared_SB3_schedule",
    )


@dataclass(frozen=True)
class ReadyBank:
    root: Path
    bank: dict
    receipts: dict

    def layout(self, family, stage=0):
        if stage != 0 or family not in FAMILIES:
            raise ValueError("Only qualified v5 stage zero")
        return sample_layout(self.bank, family, "train", 0, 0)


def require_ready(request):
    bank = require_bank(request.prepared_root)
    receipts = {}
    if request.software_fixture:
        return ReadyBank(request.prepared_root, bank, dict(synthetic_fixture=True))
    root = request.qualification_root or request.prepared_root / "qualification"
    pins = v5_sources()
    for family in request.families:
        for arm in ("classical", "constant", "governor"):
            directory = root / family / arm
            manifest = require_manifest(
                directory,
                ("job.json", "result.json", "source_qc.json", "episode_0_reset.json", "environment_trace.jsonl"),
            )
            job, result, qc = (read_json(directory / name) for name in ("job.json", "result.json", "source_qc.json"))
            outcome = result.get("outcome") or {}
            # Clean classical must succeed; harder obstacle families only require valid physical closure/QC
            # because classical/constant/governor may legitimately fail on severe diagonal obstacles.
            clean_must_succeed = family == "clean" and arm == "classical"
            if (
                job.get("kind") != CAMPAIGN_KIND
                or job.get("status") != "completed"
                or job.get("source_pins") != pins
                or job.get("clean_closure") is not True
                or result.get("bank_sha256") != sha(request.prepared_root / "inputs/bank.json")
                or result.get("family") != family
                or result.get("arm") != arm
                or qc.get("valid") is not True
                or outcome.get("measurement_valid") is not True
                or outcome.get("terminated") is not True
                or outcome.get("truncated") is not False
                or outcome.get("termination_reason") not in PHYSICAL_TERMINALS
                or (clean_must_succeed and outcome.get("task_success") is not True)
            ):
                raise ValueError("V5 simulator qualification failed " + family + "/" + arm)
            retained = runner.raw_qc(directory)
            if retained.get("valid") is not True:
                raise ValueError("Retained raw qualification failed")
            receipts[family + "/" + arm] = dict(
                manifest_sha256=sha(directory / "manifest.json"),
                result_sha256=manifest["result.json"],
            )
    return ReadyBank(request.prepared_root, bank, receipts)


def campaign_identity(request, ready):
    from .residual_workflow import runtime_versions

    sample = ready.layout(request.families[0])
    controller, guidance, protocol, condition = runtime_configuration(ready.bank["config"], sample)
    v5 = load_config(CONFIG)
    return dict(
        kind=CAMPAIGN_KIND,
        contract_id=CONTRACT_ID,
        request=request.state(),
        profile=algorithm(request),
        controller_abi=V5Adapter(v5, controller).identity,
        v5_config=asdict(v5),
        runtime_identity=dict(guidance=guidance, protocol=protocol, condition=condition),
        bank_sha256=sha(request.prepared_root / "inputs/bank.json"),
        qualification=ready.receipts,
        source_pins=v5_sources(),
        versions=runtime_versions(),
        hardware_authorized=False,
    )


RESUME_OPERATION_FILES = frozenset(
    "src/nino_rl/nino_rl/" + name + ".py"
    for name in (
        "recovery_campaign",
        "recovery_campaign_contract",
        "recovery_v5_campaign",
        "recovery_v5_campaign_contract",
        "factory_velocity_backend",
        "studio_startup_repair",
        "coverage_reset_readiness",
    )
)


def _flatten(value, prefix=""):
    items = {}
    for key, entry in value.items():
        name = f"{prefix}/{key}"
        if isinstance(entry, dict):
            items.update(_flatten(entry, name))
        else:
            items[name] = entry
    return items


def resume_compatibility(parent, child):
    for key in ("kind", "contract_id", "controller_abi", "v5_config", "runtime_identity", "hardware_authorized"):
        if parent.get(key) != child.get(key):
            raise ValueError("V5 resume identity mismatch: " + key)
    if (
        parent.get("profile") != child.get("profile")
        and {k: v for k, v in parent.get("profile", {}).items() if k != "buffer_size"}
        != {k: v for k, v in child.get("profile", {}).items() if k != "buffer_size"}
    ):
        raise ValueError("V5 resume algorithm changed")
    req_p, req_c = parent.get("request", {}), child.get("request", {})
    for key in ("families", "seed", "software_fixture", "learning_starts", "episode_transition_limit"):
        if req_p.get(key) != req_c.get(key):
            raise ValueError("V5 resume request changed: " + key)
    if parent.get("bank_sha256") != child.get("bank_sha256"):
        def strip_bank(bank):
            rows = [
                {k: v for k, v in r.items() if k not in ("world", "meshes")}
                for r in bank["layouts"]
            ]
            return dict(
                kind=bank.get("kind"),
                contract_id=bank.get("contract_id"),
                config=bank.get("config"),
                envelope=bank.get("envelope"),
                v5_config=bank.get("v5_config"),
                software_identity=bank.get("software_identity"),
                splits=bank.get("splits"),
                layouts=rows,
            )

        p_bank = read_json(Path(req_p["prepared_root"]) / "inputs/bank.json")
        c_bank = read_json(Path(req_c["prepared_root"]) / "inputs/bank.json")
        if strip_bank(p_bank) != strip_bank(c_bank):
            raise ValueError("V5 resume bank semantics changed")
    old_pins, new_pins = _flatten(parent.get("source_pins", {})), _flatten(child.get("source_pins", {}))
    changes = sorted(k for k in set(old_pins) | set(new_pins) if old_pins.get(k) != new_pins.get(k))
    for key in changes:
        if not any(key.endswith("/" + path) for path in RESUME_OPERATION_FILES):
            raise ValueError("V5 learning/physics source changed: " + key)
    return dict(
        valid=True,
        operation_source_changes=changes,
        parent_target=req_p["transitions"],
        target=req_c["transitions"],
        learning_semantics_unchanged=True,
    )


def inspect_checkpoint(path, *, expected_identity=None, require_resumable=True, verify_files=True, check_runtime=True):
    root = Path(path).expanduser().resolve()
    if root.is_file():
        root = root.parent
    manifest = require_manifest(root, CHECKPOINT_FILES)
    if set(manifest) != CHECKPOINT_FILES:
        raise ValueError("V5 checkpoint file set differs")
    identity, meta, state, qc, replay = (
        read_json(root / name)
        for name in ("identity.json", "checkpoint.json", "state.json", "source_qc.json", "replay_audit.json")
    )
    if identity.get("kind") != CAMPAIGN_KIND or meta.get("kind") != CHECKPOINT_KIND:
        raise ValueError("V5 checkpoint kind differs; v3/v4 cannot resume into v5")
    if expected_identity is not None:
        resume_compatibility(identity, expected_identity)
    request = CampaignRequest.parse(identity["request"])
    n = state.get("transitions")
    if (
        type(n) is not int
        or not 0 <= n <= request.transitions
        or meta.get("global_steps") != n
        or meta.get("replay_size") != min(n, identity["profile"]["buffer_size"])
        or replay != dict(valid=True, rows_verified=n)
    ):
        raise ValueError("V5 replay counters differ")
    eligible = (
        meta.get("qualified") is True
        and meta.get("episode_boundary") is True
        and meta.get("optimizer_boundary") is True
        and qc.get("valid") is True
        and len(state.get("completed", [])) + len(state.get("censored", [])) == state.get("launch_attempts")
    )
    if meta.get("resumable") is not eligible or require_resumable and not eligible:
        raise ValueError("V5 diagnostic checkpoint is not resumable")
    if check_runtime and expected_identity is None and identity.get("source_pins") != v5_sources():
        raise ValueError("V5 checkpoint sources changed")
    return dict(
        path=str(root),
        identity=identity,
        checkpoint=meta,
        state=state,
        source_qc=qc,
        replay_audit=replay,
        manifest_sha256=sha(root / "manifest.json"),
        global_steps=n,
        replay_size=meta["replay_size"],
        critic_updates=meta["critic_updates"],
        actor_updates=meta["actor_updates"],
        families=list(request.families),
    )
