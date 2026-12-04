"""Finite reproducible v5 terrain bank: clean + tall/diagonal cables + asymmetric potholes + mixed."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from . import recovery_bank as prior
from . import recovery_runner as runner
from .recovery_v5_contract import identity, load_config
from .recovery_v5_environment import CONTRACT_ID
from .recovery_training_contract import read_json, sha
from .residual_factory_workflow import repo
from .residual_workflow import save

CONFIG = repo() / "src/nino_rl/config/recovery_v5.yaml"
FAMILIES = ("clean", "tall_cable", "asym_pothole", "mixed")
SPLITS = dict(train=(551100, 6), tune=(651100, 2), heldout=(751100, 2))

V5_SOURCE_FILES = (
    "src/nino_rl/config/recovery_v5.yaml",
    "src/nino_rl/nino_rl/recovery_v5_contract.py",
    "src/nino_rl/nino_rl/recovery_v5_environment.py",
    "src/nino_rl/nino_rl/recovery_v5_bank.py",
    "src/nino_rl/nino_rl/recovery_v5_runtime.py",
    "src/nino_rl/nino_rl/recovery_v5_campaign_contract.py",
    "src/nino_rl/nino_rl/recovery_v5_campaign.py",
)


def v5_sources():
    root = repo()
    base = runner.sources()
    v5_files = {rel: sha(root / rel) for rel in V5_SOURCE_FILES}
    return dict(base, v5_files=v5_files)


def _cable_obstacle(obs_id, x, radius_m, angle_rad, half_length_m):
    support = half_length_m * abs(math.sin(angle_rad)) + radius_m
    return dict(
        id=obs_id,
        kind="cable",
        x=float(x),
        y=0.0,
        radius_m=float(radius_m),
        angle_rad=float(angle_rad),
        half_length_m=float(half_length_m),
        depth_m=None,
        near_m=float(x - support),
        far_m=float(x + support),
    )


def _pothole_obstacle(obs_id, x, y, radius_m, depth_m):
    return dict(
        id=obs_id,
        kind="pothole",
        x=float(x),
        y=float(y),
        radius_m=float(radius_m),
        angle_rad=0.0,
        half_length_m=0.0,
        depth_m=float(depth_m),
        near_m=float(x - radius_m),
        far_m=float(x + radius_m),
    )


def _sample_v5_obstacles(v5_terrain, family, rng):
    if family == "clean":
        return [], None
    if family == "tall_cable":
        t = v5_terrain["tall_cable"]
        x = float(rng.uniform(*t["x_m"]))
        r = float(rng.uniform(*t["radius_m"]))
        angle = float(rng.uniform(*t["angle_rad"]))
        return [_cable_obstacle("item_0", x, r, angle, t["half_length_m"])], None
    if family == "asym_pothole":
        t = v5_terrain["asym_pothole"]
        x = float(rng.uniform(*t["x_m"]))
        sign = -1.0 if int(rng.integers(0, 2)) == 0 else 1.0
        y = sign * float(rng.uniform(*t["lateral_abs_m"]))
        r = float(rng.uniform(*t["radius_m"]))
        d = float(rng.uniform(*t["depth_m"]))
        return [_pothole_obstacle("item_0", x, y, r, d)], float(t["mesh_spacing_m"])
    if family == "mixed":
        t = v5_terrain["mixed"]
        x1 = float(rng.uniform(*t["first_x_m"]))
        x2 = float(rng.uniform(*t["second_x_m"]))
        cable_first = bool(int(rng.integers(0, 2)) == 0)
        cx, px = (x1, x2) if cable_first else (x2, x1)
        cr = float(rng.uniform(*t["cable_radius_m"]))
        cang = float(rng.uniform(*t["cable_angle_rad"]))
        sign = -1.0 if int(rng.integers(0, 2)) == 0 else 1.0
        py = sign * float(rng.uniform(*t["pothole_lateral_abs_m"]))
        pr = float(rng.uniform(*t["pothole_radius_m"]))
        pd = float(rng.uniform(*t["pothole_depth_m"]))
        cable = _cable_obstacle("item_0" if cable_first else "item_1", cx, cr, cang, t["half_length_m"])
        hole = _pothole_obstacle("item_1" if cable_first else "item_0", px, py, pr, pd)
        items = [cable, hole] if cable_first else [hole, cable]
        return items, float(t["mesh_spacing_m"])
    raise ValueError("Unknown v5 family: " + str(family))


def prepare(root):
    import xacro
    from .residual_sim_pilot import prepare_worlds
    from .unknown_step_geometry import collision_envelope
    from . import unknown_step_plan

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=False)
    inputs = root / "inputs"
    inputs.mkdir()
    config = prior.configuration()
    v5 = load_config(CONFIG)
    inherited = inputs / "inherited"
    inherited.mkdir()
    worlds = prepare_worlds(inherited)
    urdf = inherited / "reference_robot.urdf"
    urdf.write_text(
        xacro.process_file(
            str(repo() / "src/nino_description/urdf/nino.urdf.xacro"),
            mappings=dict(contact_lab="true", terrain_preview="false", caster_wheel_damping="0.001"),
        ).toprettyxml()
    )
    envelope = collision_envelope(urdf, repo() / "src/nino_description")
    base = asdict(unknown_step_plan.task_settings(envelope, dict(bump_x_m=None)))
    rows = []
    for split, (start, count) in SPLITS.items():
        for family_index, family in enumerate(FAMILIES):
            for index in range(count):
                seed = start + family_index * 1000 + index
                rng = np.random.default_rng(seed)
                initial = [0.0, 0.0, 0.0]
                if family == "clean":
                    c_clean = config["families"]["clean"]
                    initial = [
                        float(rng.uniform(-c_clean["initial_xy_proposal_m"], c_clean["initial_xy_proposal_m"])),
                        float(rng.uniform(-c_clean["initial_xy_proposal_m"], c_clean["initial_xy_proposal_m"])),
                        float(rng.uniform(-c_clean["initial_yaw_proposal_rad"], c_clean["initial_yaw_proposal_rad"])),
                    ]
                obstacles, mesh_spacing = _sample_v5_obstacles(v5.terrain, family, rng)
                has_hole = any(o["kind"] == "pothole" for o in obstacles)
                layout = dict(
                    contract_id=CONTRACT_ID,
                    family=family,
                    seed=seed,
                    stage=0,
                    split=split,
                    initial_pose_xy_yaw=initial,
                    obstacles=obstacles,
                    floor_mu=1.0,
                    macro_ramp=None,
                    mesh_spacing_m=mesh_spacing,
                    floor_representation="tiles_and_patches" if has_hole else "box",
                    floor_merge_flat_tiles=has_hole,
                    physics_qualified=False,
                    metadata_actor_input=False,
                    initial_pose_application="requested_spawn_then_independent_settled_start_gate",
                )
                digest = hashlib.sha256(json.dumps(layout, sort_keys=True).encode()).hexdigest()
                layout["id"] = f"{family}_{split}_{seed}_{digest[:12]}"
                target = inputs / (layout["id"] + ".sdf")
                meshes = prior.write_world(
                    worlds["clear_box"],
                    target,
                    layout,
                    inputs / "meshes",
                    scheduling=config["simulation_scheduling"],
                )
                task = deepcopy(base)
                task.update(
                    route_m=config["route_m"],
                    obstacle_near_m=None,
                    obstacle_far_m=None,
                    maximum_cross_track_m=config["maximum_cross_track_m"],
                    maximum_seconds=config["horizon_s"],
                    continuous_stop_s=config["continuous_stop_s"],
                )
                rows.append(
                    dict(
                        layout,
                        world=str(target),
                        world_sha256=sha(target),
                        meshes={str(p): sha(p) for p in meshes},
                        task_settings=task,
                    )
                )
    result = dict(
        kind="nino_recovery_v5_bank",
        contract_id=CONTRACT_ID,
        config=config,
        envelope=envelope,
        layouts=rows,
        v5_config=asdict(v5),
        software_identity=identity(v5),
        source_pins=v5_sources(),
        hardware_authorized=False,
        physics_qualified=False,
        sampling="uniform_finite_train_bank_without_replacement_per_cycle",
        splits=SPLITS,
    )
    save(inputs / "bank.json", result)
    return result


def require_bank(root):
    root = Path(root).resolve()
    bank = read_json(root / "inputs/bank.json")
    if (
        bank.get("kind") != "nino_recovery_v5_bank"
        or bank.get("contract_id") != CONTRACT_ID
        or bank.get("source_pins") != v5_sources()
        or bank.get("software_identity") != identity(load_config(CONFIG))
    ):
        raise ValueError("V5 prepared source/config identity changed; prepare a new immutable bank")
    seen = set()
    for row in bank["layouts"]:
        if (
            row["split"] not in SPLITS
            or row["family"] not in FAMILIES
            or row["id"] in seen
            or row["world_sha256"] != sha(row["world"])
            or any(sha(path) != digest for path, digest in row["meshes"].items())
        ):
            raise ValueError("V5 layout identity or split changed")
        seen.add(row["id"])
    expected = sum(n for _, n in SPLITS.values()) * len(FAMILIES)
    if len(seen) != expected:
        raise ValueError("Incomplete v5 train/tune/heldout bank")
    return bank


def sample_layout(bank, family, split, seed, index):
    rows = [r for r in bank["layouts"] if r["family"] == family and r["split"] == split]
    if not rows or type(index) is not int or index < 0:
        raise ValueError("Invalid v5 bank selection")
    cycle, offset = divmod(index, len(rows))
    order = np.random.default_rng(np.random.SeedSequence([seed, FAMILIES.index(family), cycle])).permutation(len(rows))
    return deepcopy(rows[int(order[offset])])
