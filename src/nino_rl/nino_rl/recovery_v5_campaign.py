"""Qualified simulator campaigns for 2D [dv, dyaw] residual TD3 (v5). No hardware access."""
import argparse
from copy import deepcopy
from dataclasses import asdict, replace
import fcntl
import json
import math
from pathlib import Path
import pickle
import shutil
import signal
import tarfile
from tempfile import TemporaryDirectory
import time
import uuid

import gymnasium as gym
import numpy as np

from . import recovery_runner as runner
from . import recovery_v5_runtime as runtime
from .recovery_campaign import CampaignOperations, CampaignStop, file_manifest, write_checkpoint
from .recovery_training import capture_rng, restore_rng, verify_replay_row
from .recovery_training_contract import EpisodeAssignment, read_json, sha
from .recovery_v5_bank import prepare, require_bank, sample_layout, v5_sources
from .recovery_v5_campaign_contract import (
    CAMPAIGN_KIND,
    CHECKPOINT_KIND,
    PHYSICAL_TERMINALS,
    CampaignRequest,
    ReadyBank,
    algorithm,
    campaign_identity,
    inspect_checkpoint,
    require_ready,
    resume_compatibility,
)
from .recovery_v5_environment import V5Env, governor_action
from .residual_workflow import save
from .unknown_step_runner import append


class FixtureLifecycle(runner.SoftwareFixtureBackend):
    index = -1

    def reset(self, seed=None):
        self.index += 1
        return super().reset(seed)

    def result(self):
        view, info = super().result()
        x0, y0, yaw = self.config["backend"]["initial_pose_xy_yaw"]
        info["physical_sample"] = replace(
            info["physical_sample"],
            pose_m_rad=(x0 + self.x * math.cos(yaw), y0 + self.x * math.sin(yaw), 0.1, 0.0, 0.0, yaw),
        )
        return view, info

    def _close_current(self):
        pass


class V5EpisodeRetention:
    """Retain compact traces for all episodes and bounded raw archives for successes and failures."""

    def __init__(self, root, request):
        self.root, self.request = Path(root).resolve(), request
        self.records = []

    def finish(self, episode, assignment, outcome, qc):
        record = self.root / "episode_records" / episode
        record.mkdir(parents=True, exist_ok=True)
        raw = self.root / "episodes" / episode
        if raw.exists():
            files = {str(p.relative_to(raw)): sha(p) for p in raw.rglob("*") if p.is_file()}
            archive = record / "raw.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(raw, arcname=episode)
            receipt = dict(
                episode_id=episode,
                archive=str(archive.relative_to(self.root)),
                archive_sha256=sha(archive),
                raw_files=files,
                raw_qc=qc,
            )
            save(record / "archive.json", receipt)
            shutil.rmtree(raw)
        else:
            archive, receipt = None, dict(raw_files={}, raw_qc=qc)
        summary = dict(
            episode_id=episode,
            assignment=assignment,
            outcome=outcome,
            source_qc=qc,
            task_success=outcome.get("task_success") is True,
            archive=None if archive is None else str(archive.relative_to(self.root)),
            archive_sha256=receipt.get("archive_sha256"),
            retained_raw=archive is not None,
        )
        save(record / "summary.json", summary)
        self.records.append(summary)
        self._prune_archives()
        save(self.root / "retention.json", self.records)

    def retained_bytes(self):
        return sum(
            (self.root / r["archive"]).stat().st_size
            for r in self.records
            if r.get("retained_raw") and (self.root / r["archive"]).exists()
        )

    def _prune_group(self, rows, keep_n, reason):
        keep = {r["episode_id"] for r in rows[-keep_n:]} if keep_n > 0 else set()
        first = {}
        for row in rows:
            first.setdefault(row["assignment"]["family"], row["episode_id"])
        keep.update(first.values())
        for row in rows:
            if row["episode_id"] in keep:
                continue
            path = (self.root / row["archive"]).resolve()
            if not path.is_relative_to(self.root / "episode_records") or sha(path) != row["archive_sha256"]:
                raise ValueError("Refuse pruning an unowned or changed episode archive")
            save(
                path.with_name("pruned.json"),
                dict(
                    kind="nino_v5_raw_pruned_v1",
                    archive=str(path),
                    archive_sha256=row["archive_sha256"],
                    task_success=row["task_success"],
                    source_qc_valid=True,
                ),
            )
            path.unlink()
            row.update(retained_raw=False, prune_reason=reason)
            save(self.root / "episode_records" / row["episode_id"] / "summary.json", row)

    def _prune_archives(self):
        successes = [
            r for r in self.records
            if r["task_success"] and r.get("retained_raw") and (self.root / r["archive"]).is_relative_to(self.root)
        ]
        failures = [
            r for r in self.records
            if not r["task_success"] and r.get("retained_raw") and (self.root / r["archive"]).is_relative_to(self.root)
        ]
        self._prune_group(successes, self.request.successful_raw_keep, "successful_episode_retention_limit")
        self._prune_group(failures, self.request.failed_raw_keep, "failed_episode_retention_limit")


class V5CampaignEnv(gym.Env):
    observation_space = V5Env.observation_space
    action_space = V5Env.action_space

    def __init__(self, out, request, ready):
        super().__init__()
        self.out = Path(out).resolve()
        self.request = request
        self.ready = ready
        self.config = ready.bank["config"]
        layout = ready.layout(request.families[0])
        self.backend = (
            FixtureLifecycle(runtime.runtime_configuration(self.config, layout)[0])
            if request.software_fixture
            else runtime.make_backend(
                self.config, layout, ready.bank["envelope"], self.out, maximum_launches=request.maximum_launches
            )
        )
        self.retention = V5EpisodeRetention(self.out, request)
        self.physical_terminals = PHYSICAL_TERMINALS
        self.episode_qc = (
            (lambda ep: dict(valid=True, synthetic_fixture=True, episodes={ep: dict(valid=True, synthetic_fixture=True)}))
            if request.software_fixture
            else self._retained_episode_qc
        )
        self.inner = None
        self.phase = "ready"
        self.count = 0
        self.cursor = 0
        self.launch_attempts = 0
        self.episode_steps = 0
        self.current_limit = 400
        self.current = None
        self.current_trace = None
        self.last = None
        self.assignments = []
        self.completed = []
        self.censored = []
        self.qc_records = {}
        self.artifact_roots = [str(self.out)]

    def require_resources(self):
        free = shutil.disk_usage(self.out).free
        if free < self.request.minimum_free_bytes:
            raise RuntimeError(f"Low disk space: {free} < {self.request.minimum_free_bytes}")

    def _retained_episode_qc(self, episode):
        raw = self.out / "episodes" / episode
        reset_json = self.out / (episode + "_reset.json")
        trace_path = self.out / "episode_records" / episode / "environment_trace.jsonl"
        if raw.exists():
            with TemporaryDirectory(prefix="nino_v5_episode_qc_") as tmp:
                audit = Path(tmp)
                (audit / "episodes").mkdir()
                (audit / "episodes" / episode).symlink_to(raw, target_is_directory=True)
                (audit / (episode + "_reset.json")).symlink_to(reset_json)
                (audit / "environment_trace.jsonl").symlink_to(trace_path)
                qc = runner.raw_qc(audit)
            save(self.out / "episode_records" / episode / "source_qc.json", qc)
            return qc
        archive = self.out / "episode_records" / episode / "raw.tar.gz"
        if archive.exists():
            with TemporaryDirectory(prefix="nino_v5_archive_qc_") as tmp:
                audit = Path(tmp)
                (audit / "episodes").mkdir()
                with tarfile.open(archive, "r:gz") as tar:
                    tar.extractall(audit / "episodes", filter="data")
                (audit / (episode + "_reset.json")).symlink_to(reset_json)
                (audit / "environment_trace.jsonl").symlink_to(trace_path)
                qc = runner.raw_qc(audit)
            save(self.out / "episode_records" / episode / "source_qc.json", qc)
            return qc
        return self.qc_records[episode]

    def _abort_failed_startup(self, record):
        self.phase = "failed"
        try:
            self.backend._close_current()
        finally:
            if self.current is not None:
                save(record / "startup_failed.json", dict(assignment=self.current, status="failed"))

    def reset(self, *, seed=None, options=None):
        if self.phase != "ready":
            raise RuntimeError("Finish stored v5 episode before reset")
        self.require_resources()
        if self.count >= self.request.transitions or self.launch_attempts >= self.request.maximum_launches:
            raise CampaignStop("campaign_budget")
        family = self.request.families[self.cursor % len(self.request.families)]
        layout = sample_layout(
            self.ready.bank, family, "train", self.request.seed, self.cursor // len(self.request.families)
        )
        c, g, protocol, condition = runtime.runtime_configuration(self.config, layout)
        self.backend._close_current()
        self.backend.world = layout["world"]
        self.backend.config, self.backend.gconf = deepcopy(c), deepcopy(g)
        self.backend.protocol, self.backend.condition = deepcopy(protocol), deepcopy(condition)
        assignment = EpisodeAssignment(
            f"episode_{self.launch_attempts}", family, 0, layout["id"], layout["world_sha256"]
        )
        self.current = asdict(assignment)
        self.assignments.append(self.current)
        self.cursor += 1
        self.launch_attempts += 1
        self.current_limit = min(400, self.request.transitions - self.count)
        record = self.out / "episode_records" / assignment.episode_id
        record.mkdir(parents=True)
        self.current_trace = record / "environment_trace.jsonl"
        self.phase = "failed"
        try:
            self.inner = runtime.make_environment(self.config, layout, self.ready.bank["envelope"], self.backend, c)
            observation, info = self.inner.reset(seed=layout["seed"])
        except BaseException:
            self._abort_failed_startup(record)
            raise
        save(
            self.out / (assignment.episode_id + "_reset.json"),
            dict(reset=info, assignment=self.current, private_layout=layout, environment_identity=self.inner.identity),
        )
        save(
            self.out / "current_world.json",
            dict(
                world=layout["world"],
                world_sha256=layout["world_sha256"],
                family=family,
                episode=self.launch_attempts - 1,
                trace=str(self.current_trace),
            ),
        )
        self.episode_steps, self.last, self.phase = 0, None, "active"
        return observation, dict(info, recovery_assignment=self.current)

    def step(self, action):
        if self.phase != "active":
            raise RuntimeError("V5 episode is not active")
        observation, reward, terminated, truncated, info = self.inner.step(action)
        self.episode_steps += 1
        self.count += 1
        cutoff = not terminated and not truncated and self.episode_steps >= self.current_limit
        if cutoff:
            truncated = True
            info["task"] = dict(
                info["task"],
                terminated=False,
                truncated=True,
                bootstrap=True,
                right_censored=True,
                end_reason="campaign_cutoff",
                termination_reason="campaign_transition_limit",
            )
        info["TimeLimit.truncated"] = bool(truncated and not terminated)
        row = dict(
            info,
            episode=self.launch_attempts - 1,
            episode_id=self.current["episode_id"],
            step=self.episode_steps,
            global_step=self.count,
            reward=float(reward),
            terminated=bool(terminated),
            truncated=bool(truncated),
            done=bool(terminated or truncated),
        )
        append(self.current_trace, row)
        self.last = row
        if terminated or truncated:
            self.phase = "awaiting_store"
        return observation, float(reward), bool(terminated), bool(truncated), info

    def finish_stored_episode(self):
        if self.phase != "awaiting_store":
            raise RuntimeError("No finished v5 episode awaiting closure")
        ep = self.current["episode_id"]
        outcome = deepcopy(self.last["task"])
        self.backend._close_current()
        qc = self.episode_qc(ep)
        if not qc.get("valid"):
            raise ValueError(f"V5 source QC failed for {ep}: {qc}")
        self.qc_records[ep] = qc
        self.retention.finish(ep, self.current, outcome, qc)
        entry = dict(assignment=self.current, steps=self.episode_steps, outcome=outcome)
        if outcome.get("terminated") and outcome.get("termination_reason") in self.physical_terminals:
            self.completed.append(entry)
        else:
            self.censored.append(entry)
        self.phase = "ready"

    def audit_sources(self):
        episodes = {}
        for entry in self.completed + self.censored:
            ep = entry["assignment"]["episode_id"]
            episodes[ep] = self.qc_records[ep]
        return dict(valid=all(v.get("valid") for v in episodes.values()), episodes=episodes)

    def state(self):
        return dict(
            transitions=self.count,
            cursor=self.cursor,
            launch_attempts=self.launch_attempts,
            assignments=deepcopy(self.assignments),
            completed=deepcopy(self.completed),
            censored=deepcopy(self.censored),
            qc_records=deepcopy(self.qc_records),
            artifact_roots=list(self.artifact_roots),
        )

    def restore(self, data):
        self.count = int(data["transitions"])
        self.cursor = int(data["cursor"])
        self.launch_attempts = int(data["launch_attempts"])
        self.assignments = deepcopy(data["assignments"])
        self.completed = deepcopy(data["completed"])
        self.censored = deepcopy(data["censored"])
        self.qc_records = deepcopy(data["qc_records"])
        roots = list(data.get("artifact_roots", []))
        if str(self.out) not in roots:
            roots.append(str(self.out))
        self.artifact_roots = roots
        self.phase = "ready"

    def close(self):
        self.backend.close()


def operations():
    return CampaignOperations(
        kind=CAMPAIGN_KIND,
        checkpoint_kind=CHECKPOINT_KIND,
        algorithm=algorithm,
        inspect=inspect_checkpoint,
        source_check=v5_sources,
        sparse_checkpoints=True,
    )


def build_model_v5(vec, request, settings=None):
    from stable_baselines3 import TD3
    from stable_baselines3.common.noise import NormalActionNoise
    from .guided_td3_contract import zero_initialize

    settings = algorithm(request) if settings is None else settings
    action_dim = int(vec.action_space.shape[0])
    keys = (
        "gamma",
        "tau",
        "batch_size",
        "buffer_size",
        "learning_starts",
        "policy_delay",
        "target_policy_noise",
        "target_noise_clip",
        "train_freq",
        "gradient_steps",
    )
    model = TD3(
        "MlpPolicy",
        vec,
        seed=request.seed,
        device="cpu",
        **{k: settings[k] for k in keys},
        learning_rate=settings["actor_lr"],
        policy_kwargs=dict(net_arch=settings["network_arch"]),
        tensorboard_log=None,
        action_noise=NormalActionNoise(np.zeros(action_dim), np.ones(action_dim) * settings["exploration_noise"]),
    )
    zero_initialize(model)
    return model


def train_v5(out, request, ready, identity, *, env=None, stop_after=None, ops=None):
    import torch
    from stable_baselines3 import TD3
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.monitor import Monitor
    from .common_training_studio_v2 import actor_steps
    from .studio_deferred_reset import DeferredResetVecEnv

    out = Path(out)
    ops = ops or operations()
    env = env or V5CampaignEnv(out, request, ready)
    vec = DeferredResetVecEnv(Monitor(env))
    model, verified, checkpoint, error, stop_reason = None, 0, None, None, "transition_budget"
    last_checkpoint_step = 0
    pause = dict(requested=False)
    prior_signals = {}
    started = time.monotonic()
    torch.set_num_threads(1)

    class Trace(BaseCallback):
        def _on_step(self):
            np.testing.assert_allclose(self.locals["buffer_actions"][0], env.last["replay_action"], atol=2e-6, rtol=0.0)
            env.last["reward"] = float(self.locals["rewards"][0])
            return True

        def _on_rollout_end(self):
            nonlocal verified
            verify_replay_row(model, env.last, (int(model.replay_buffer.pos) - 1) % model.buffer_size)
            verified += 1
            if vec.pending_reset:
                env.finish_stored_episode()

        def _on_rollout_start(self):
            nonlocal checkpoint, last_checkpoint_step, stop_reason
            n = int(model.num_timesteps)
            alg = ops.algorithm(request)
            sigma_start = float(alg["exploration_noise"])
            sigma_end = float(alg.get("exploration_noise_end", sigma_start))
            frac = min(1.0, max(0.0, n / max(1, request.transitions)))
            sigma_now = sigma_start + (sigma_end - sigma_start) * frac
            if getattr(model, "action_noise", None) is not None and hasattr(model.action_noise, "_sigma"):
                model.action_noise._sigma = np.ones_like(model.action_noise._sigma) * sigma_now
            save(
                out / "progress.json",
                dict(
                    kind=ops.kind,
                    status="running",
                    global_steps=n,
                    target_steps=request.transitions,
                    replay_rows_verified=verified,
                    actor_updates=actor_steps(model),
                    critic_updates=int(model._n_updates),
                    exploration_sigma=sigma_now,
                    episode=env.launch_attempts - 1,
                    family=None if env.current is None else env.current["family"],
                    phase="optimizer_complete",
                    elapsed_wall_s=time.monotonic() - started,
                ),
            )
            model.logger.record("campaign/replay_rows_verified", verified)
            model.logger.record("campaign/actor_updates", actor_steps(model))
            model.logger.record("campaign/critic_updates", int(model._n_updates))
            model.logger.record("campaign/exploration_sigma", sigma_now)
            if n % 100 == 0:
                model.logger.dump(n)
            if (out / "STOP").exists():
                pause["requested"] = True
            if not vec.pending_reset:
                return
            milestone = n // request.checkpoint_every > last_checkpoint_step // request.checkpoint_every
            warmup = ops.algorithm(request)["learning_starts"]
            early = last_checkpoint_step == 0 or last_checkpoint_step <= warmup < n
            if (
                not ops.sparse_checkpoints
                or milestone
                or early
                or pause["requested"]
                or (stop_after is not None and n >= stop_after)
            ):
                checkpoint = write_checkpoint(
                    model, out, request, identity, env, verified,
                    qualified=True, reason="episode_boundary", milestone=milestone, operations=ops,
                )
                last_checkpoint_step = n
            if pause["requested"] or (stop_after is not None and n >= stop_after):
                stop_reason = "paused_at_episode_boundary"
                raise CampaignStop(stop_reason)
            if env.launch_attempts >= request.maximum_launches:
                stop_reason = "launch_budget_exhausted"
                raise CampaignStop(stop_reason)
            if env.retention.retained_bytes() > request.raw_retention_bytes:
                stop_reason = "raw_retention_budget"
                raise CampaignStop(stop_reason)
            if time.monotonic() - started > request.wall_seconds:
                stop_reason = "wall_budget"
                raise CampaignStop(stop_reason)
            try:
                vec.reset_after_store(model)
            except BaseException:
                if last_checkpoint_step != n:
                    checkpoint = write_checkpoint(
                        model, out, request, identity, env, verified,
                        qualified=True, reason="boundary_preserved_before_startup_failure",
                        milestone=milestone, operations=ops,
                    )
                    last_checkpoint_step = n
                raise

    try:
        if request.resume is None:
            model = build_model_v5(vec, request, ops.algorithm(request))
        else:
            inspected = ops.inspect(request.resume, expected_identity=identity)
            if inspected["state"]["transitions"] >= request.transitions:
                raise ValueError("Campaign transition budget already spent")
            model = TD3.load(Path(inspected["path"]) / "model.zip", env=vec, device="cpu", force_reset=False)
            model.load_replay_buffer(Path(inspected["path"]) / "replay_buffer.pkl")
            env.restore(inspected["state"])
            verified = inspected["replay_audit"]["rows_verified"]
            if int(model.num_timesteps) != verified or model.replay_buffer.size() != min(verified, model.buffer_size):
                raise ValueError("Resumed v5 model/replay counters differ")
            with (Path(inspected["path"]) / "rng.pkl").open("rb") as stream:
                restore_rng(model, pickle.load(stream))
            vec.pending_reset = True
            last_checkpoint_step = verified
            checkpoint = Path(inspected["path"])
        model.tensorboard_log = str(out / "tensorboard")
        before = [p.detach().clone() for p in model.actor.parameters()]
        for signum in (signal.SIGINT, signal.SIGTERM):
            prior_signals[signum] = signal.signal(signum, lambda *_: pause.update(requested=True))
        try:
            model.learn(
                total_timesteps=request.transitions - int(model.num_timesteps),
                callback=Trace(),
                reset_num_timesteps=request.resume is None,
                log_interval=1,
            )
        except CampaignStop as exc:
            stop_reason = str(exc)
        source_pass = ops.source_check() == identity["source_pins"]
        valid = bool(source_pass and env.audit_sources()["valid"] and verified == model.num_timesteps)
        if not valid:
            raise ValueError("V5 campaign final source/replay audit failed")
        if verified > ops.algorithm(request)["learning_starts"] and (model._n_updates <= 0 or actor_steps(model) <= 0):
            raise ValueError("V5 campaign failed to update the TD3 actor and critic")
        checkpoint = write_checkpoint(
            model, out, request, identity, env, verified,
            qualified=True, reason=stop_reason,
            milestone=verified // request.checkpoint_every > last_checkpoint_step // request.checkpoint_every,
            operations=ops,
        )
        l1_change = float(sum((a.detach() - b).abs().sum().item() for a, b in zip(model.actor.parameters(), before)))
        result = dict(
            status="completed" if verified == request.transitions else "paused",
            stop_reason=stop_reason,
            global_transitions=int(model.num_timesteps),
            replay_rows_verified=verified,
            launch_attempts=env.launch_attempts,
            critic_updates=int(model._n_updates),
            actor_updates=actor_steps(model),
            actor_parameter_l1_change=l1_change,
            checkpoint=str(checkpoint),
            checkpoint_qualified=True,
            source_identity_pass=source_pass,
            source_qc=env.audit_sources(),
            hardware_actions=0,
            learned_benefit_verified=False,
        )
        save(out / "progress.json", dict(result, global_steps=verified, target_steps=request.transitions, phase="closed"))
        save(
            out / "job.json",
            dict(
                kind=ops.kind,
                status="closed",
                error=None,
                closure_error=None,
                wall_s=time.monotonic() - started,
                clean_closure=True,
                hardware_actions=0,
            ),
        )
        return result
    except BaseException as exc:
        error = repr(exc)
        save(
            out / "progress.json",
            dict(
                status="failed",
                error=error,
                global_transitions=0 if model is None else int(model.num_timesteps),
                latest_boundary_checkpoint=None if checkpoint is None else str(checkpoint),
                hardware_actions=0,
                learned_benefit_verified=False,
                global_steps=0 if model is None else int(model.num_timesteps),
                target_steps=request.transitions,
                phase="failed",
            ),
        )
        save(
            out / "job.json",
            dict(
                kind=ops.kind,
                status="failed",
                error=error,
                closure_error=None,
                wall_s=time.monotonic() - started,
                clean_closure=True,
                hardware_actions=0,
            ),
        )
        raise
    finally:
        for signum, handler in prior_signals.items():
            signal.signal(signum, handler)
        env.close()


def run_train(request, out, *, stop_after=None):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    ready = require_ready(request)
    identity = campaign_identity(request, ready)
    save(out / "request.json", request.state())
    save(out / "identity.json", identity)
    if request.resume is not None:
        parent = inspect_checkpoint(request.resume, expected_identity=identity)
        migration = resume_compatibility(parent["identity"], identity)
        save(
            out / "resume_migration.json",
            dict(
                migration,
                parent_checkpoint=str(request.resume),
                parent_manifest_sha256=parent["manifest_sha256"],
                starting_global_steps=parent["global_steps"],
                additional_steps=request.transitions - parent["global_steps"],
            ),
        )
    env = V5CampaignEnv(out, request, ready)
    result = train_v5(out, request, ready, identity, env=env, stop_after=stop_after, ops=operations())
    save(out / "manifest.json", file_manifest(out))
    return result


def run_case(request, bank, layout, arm, out, *, checkpoint=None):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    pins = v5_sources()
    backend = runtime.make_backend(bank["config"], layout, bank["envelope"], out, maximum_launches=1)
    env = runtime.make_environment(bank["config"], layout, bank["envelope"], backend)
    model = None
    if arm == "td3":
        from stable_baselines3 import TD3

        candidate = inspect_checkpoint(checkpoint, check_runtime=False)
        if candidate["identity"]["controller_abi"] != env.adapter.identity:
            raise ValueError("Evaluation v5 actor ABI mismatch")
        model = TD3.load(Path(checkpoint) / "model.zip", device="cpu")
    error, closed, last = None, False, None
    started = time.monotonic()
    save(out / "job.json", dict(kind=CAMPAIGN_KIND, status="running", source_pins=pins, arm=arm))
    try:
        observation, info = env.reset(seed=layout["seed"])
        save(
            out / "episode_0_reset.json",
            dict(reset=info, private_layout=layout, environment_identity=env.identity),
        )
        for index in range(400):
            if time.monotonic() - started > request.wall_seconds:
                raise TimeoutError("V5 qualification wall budget exhausted")
            action = (
                [0.0, 0.0]
                if arm == "classical"
                else [-0.5, 0.0]
                if arm == "constant"
                else governor_action(observation)
                if arm == "governor"
                else model.predict(observation, deterministic=True)[0]
            )
            observation, reward, term, trunc, info = env.step(action)
            last = dict(info, episode=0, step=index + 1, reward=reward, terminated=term, truncated=trunc)
            append(out / "environment_trace.jsonl", last)
            save(
                out / "progress.json",
                dict(
                    kind=CAMPAIGN_KIND,
                    status="running",
                    phase="qualification",
                    global_steps=index + 1,
                    target_steps=400,
                    family=layout["family"],
                    arm=arm,
                ),
            )
            if term or trunc:
                break
        if not last or not last["terminated"] or last["truncated"]:
            raise ValueError("No classified intrinsic/physical v5 terminal")
        if last["task"]["termination_reason"] not in PHYSICAL_TERMINALS:
            raise ValueError("Unknown v5 physical terminal")
    except BaseException as exc:
        error = repr(exc)
        raise
    finally:
        try:
            env.close()
            closed = True
        finally:
            qc = runner.raw_qc(out)
            result = dict(
                family=layout["family"],
                arm=arm,
                layout_id=layout["id"],
                split=layout["split"],
                world_sha256=layout["world_sha256"],
                bank_sha256=sha(request.prepared_root / "inputs/bank.json"),
                source_qc=qc,
                outcome=None if last is None else last["task"],
                optimizer_updates=0,
                learned_benefit_verified=False,
                hardware_actions=0,
            )
            save(out / "result.json", result)
            save(out / "source_qc.json", qc)
            save(
                out / "job.json",
                dict(
                    kind=CAMPAIGN_KIND,
                    status="failed" if error else "completed",
                    error=error,
                    clean_closure=closed,
                    source_pins=pins,
                    arm=arm,
                    hardware_actions=0,
                ),
            )
            save(out / "manifest.json", file_manifest(out))
    if not qc["valid"] or pins != v5_sources():
        raise ValueError("V5 retained source QC or identity failed")
    return result


def qualify(request, out):
    bank = require_bank(request.prepared_root)
    results = {}
    for family in request.families:
        layout = sample_layout(bank, family, "tune", 0, 0)
        for arm in ("classical", "constant", "governor"):
            results[family + "/" + arm] = run_case(request, bank, layout, arm, Path(out) / family / arm)
    require_ready(replace(request, qualification_root=Path(out).resolve()))
    return dict(status="completed", qualification_pass=True, cases=list(results), hardware_actions=0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("prepare", "software-smoke", "qualify", "train", "evaluate", "inspect-checkpoint"),
    )
    parser.add_argument("--request", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args(argv)
    if args.action == "inspect-checkpoint":
        result = inspect_checkpoint(args.checkpoint)
    elif args.action == "prepare":
        bank = prepare(args.output)
        result = dict(status="completed", layouts=len(bank["layouts"]), prepared_root=str(args.output))
    else:
        if args.request is None or args.output is None:
            parser.error("--request and --output required")
        raw = read_json(args.request)
        if args.action == "software-smoke":
            raw.update(software_fixture=True, learning_starts=32, transitions=64)
        request = CampaignRequest.parse(raw)
        lock_path = Path.home() / "nino_research/.factory_sim.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action in ("software-smoke", "train"):
                if args.action == "train" and request.software_fixture:
                    raise ValueError("Fixture checkpoint cannot authorize simulator research training")
                result = run_train(request, args.output)
            elif args.action == "qualify":
                result = qualify(request, args.output)
            else:
                bank = require_bank(request.prepared_root)
                results = {}
                for family in request.families:
                    rows = [r for r in bank["layouts"] if r["family"] == family and r["split"] == request.evaluation_split]
                    for layout in rows:
                        for arm in ("classical", "constant", "governor", "td3"):
                            key = layout["id"] + "/" + arm
                            results[key] = run_case(
                                request, bank, layout, arm, args.output / key, checkpoint=args.checkpoint
                            )
                result = dict(status="completed", cases=list(results), learned_benefit_verified=False)
    print(json.dumps(result, allow_nan=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
