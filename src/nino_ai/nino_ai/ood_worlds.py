"""Dynamic ID/OOD Gazebo world SDF and payload xacro asset generator."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import threading
from typing import Optional
import xml.etree.ElementTree as ET

_TORQUE_RL_ROOT_CANDIDATES: tuple[Path, ...] = (
    Path("/home/tuanmac/Ninobot_controlled_with_torque-add_rl_2"),
    Path("/home/tuanmac/Ninobot_controlled_with_torque-add_rl_2-main"),
)


def resolve_torque_rl_root() -> Path:
    env_override = os.environ.get("NINO_TORQUE_RL_ROOT")
    if env_override:
        p = Path(env_override)
        if p.is_dir():
            return p
    for candidate in _TORQUE_RL_ROOT_CANDIDATES:
        if (candidate / "src/nino_description/worlds/long_hall.sdf").is_file():
            return candidate
    home_dir = Path("/home/tuanmac")
    if home_dir.is_dir():
        for match in sorted(home_dir.glob("Ninobot_controlled_with_torque-add_rl_2*")):
            if match.is_dir() and (match / "src/nino_description/worlds/long_hall.sdf").is_file():
                return match
    for candidate in _TORQUE_RL_ROOT_CANDIDATES:
        if candidate.is_dir():
            return candidate
    return _TORQUE_RL_ROOT_CANDIDATES[0]


TORQUE_RL_ROOT = resolve_torque_rl_root()
TORQUE_WORLDS_DIR = TORQUE_RL_ROOT / "src/nino_description/worlds"
DEFAULT_NINO_XACRO = Path("/home/tuanmac/ninorobot/src/nino_description/urdf/nino.urdf.xacro")
EXPECTED_WORLD_NAME = "long_hall"

MESH_SEARCH_DIRS: tuple[Path, ...] = tuple(
    dict.fromkeys(
        (
            Path("/home/tuanmac/ninorobot/install/nino_description/share/nino_description/meshes"),
            Path("/home/tuanmac/ninorobot/src/nino_description/meshes"),
            TORQUE_RL_ROOT / "src/nino_description/meshes",
            TORQUE_RL_ROOT / "install/nino_description/share/nino_description/meshes",
            *(root / "src/nino_description/meshes" for root in _TORQUE_RL_ROOT_CANDIDATES),
            *(root / "install/nino_description/share/nino_description/meshes" for root in _TORQUE_RL_ROOT_CANDIDATES),
        )
    )
)

# Unseen deterministic cable layout: 15 cables from 0.75 m to 9.65 m, 1.20x radii.
OOD_CABLE_SPECS: tuple[tuple[float, float, float, bool], ...] = (
    # (x_m, radius_m, yaw_deg, is_orange)
    (0.75, round(0.005000 * 1.20, 6), -16.0, False),
    (1.30, round(0.008750 * 1.20, 6), 22.0, True),
    (1.88, round(0.006250 * 1.20, 6), -26.0, False),
    (2.42, round(0.012500 * 1.20, 6), 14.0, True),
    (3.05, round(0.007500 * 1.20, 6), -28.0, False),
    (3.68, round(0.011250 * 1.20, 6), 20.0, True),
    (4.35, round(0.005625 * 1.20, 6), -18.0, False),
    (5.12, round(0.013750 * 1.20, 6), 25.0, True),
    (5.95, round(0.009375 * 1.20, 6), -24.0, True),
    (6.68, round(0.006875 * 1.20, 6), 15.0, False),
    (7.15, round(0.011875 * 1.20, 6), -27.0, True),
    (7.72, round(0.008125 * 1.20, 6), 21.0, False),
    (8.38, round(0.013125 * 1.20, 6), -13.0, True),
    (9.02, round(0.010000 * 1.20, 6), 26.0, True),
    (9.65, round(0.009375 * 1.20, 6), -19.0, False),
)


@dataclass(frozen=True)
class PayloadSpec:
    mass_kg: float
    xyz: tuple[float, float, float]
    box_size: tuple[float, float, float] = (0.22, 0.22, 0.08)

    def __post_init__(self) -> None:
        if not math.isfinite(self.mass_kg) or self.mass_kg <= 0.0:
            raise ValueError(f"mass_kg must be finite and positive, got {self.mass_kg}")
        if len(self.xyz) != 3 or not all(math.isfinite(v) for v in self.xyz):
            raise ValueError(f"xyz must be a 3-tuple of finite numbers, got {self.xyz}")
        if len(self.box_size) != 3 or not all(
            math.isfinite(v) and v > 0.0 for v in self.box_size
        ):
            raise ValueError(f"box_size dimensions must be finite and positive, got {self.box_size}")


@dataclass(frozen=True)
class WorldSpec:
    key: str
    base_world: str
    friction_override: Optional[float] = None
    ood_cables: bool = False
    payload: Optional[PayloadSpec] = None
    split: str = "id"
    world_name: str = EXPECTED_WORLD_NAME
    real_time_factor: float = 0.0

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("WorldSpec.key must be non-empty")
        if not self.base_world:
            raise ValueError("WorldSpec.base_world must be non-empty")
        if not self.world_name:
            raise ValueError("WorldSpec.world_name must be non-empty")
        if self.friction_override is not None and (
            not math.isfinite(self.friction_override) or self.friction_override <= 0.0
        ):
            raise ValueError(
                f"friction_override must be finite and positive, got {self.friction_override}"
            )
        if not math.isfinite(self.real_time_factor) or self.real_time_factor < 0.0:
            raise ValueError(
                f"real_time_factor must be finite and non-negative, got {self.real_time_factor}"
            )


@dataclass(frozen=True)
class GeneratedWorldAssets:
    world_key: str
    world_sdf: Path
    urdf_xacro: Optional[Path] = None
    world_name: str = EXPECTED_WORLD_NAME
    physics_dt_s: float = 0.001


ID_WORLD_SPECS: dict[str, WorldSpec] = {
    "long_hall": WorldSpec(
        key="long_hall",
        base_world="long_hall.sdf",
        split="id",
    ),
    "ramp_7cm": WorldSpec(
        key="ramp_7cm",
        base_world="long_hall_ramp_7cm.sdf",
        split="id",
    ),
    "pothole_2cm": WorldSpec(
        key="pothole_2cm",
        base_world="long_hall_pothole_2cm.sdf",
        split="id",
    ),
}

OOD_SCENARIO_SPECS: dict[str, WorldSpec] = {
    "S1_payload_heavy_asym": WorldSpec(
        key="S1_payload_heavy_asym",
        base_world="long_hall.sdf",
        payload=PayloadSpec(mass_kg=3.0, xyz=(0.06, 0.04, 0.11)),
        split="ood",
    ),
    "S2_slippery_ramp": WorldSpec(
        key="S2_slippery_ramp",
        base_world="long_hall_ramp_7cm.sdf",
        friction_override=0.35,
        split="ood",
    ),
    "S3_unseen_cables_ood": WorldSpec(
        key="S3_unseen_cables_ood",
        base_world="long_hall.sdf",
        ood_cables=True,
        split="ood",
    ),
    "S4_combined_extreme": WorldSpec(
        key="S4_combined_extreme",
        base_world="long_hall.sdf",
        friction_override=0.45,
        ood_cables=True,
        payload=PayloadSpec(mass_kg=2.5, xyz=(0.05, -0.035, 0.11)),
        split="ood",
    ),
}

ALL_WORLD_SPECS: dict[str, WorldSpec] = {**ID_WORLD_SPECS, **OOD_SCENARIO_SPECS}


def write_text_atomic(path: Path | str, content: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def resolve_mesh_path(
    rel_mesh: str,
    search_dirs: tuple[Path, ...] = MESH_SEARCH_DIRS,
) -> Path:
    clean_rel = rel_mesh.lstrip("/")
    for mesh_dir in search_dirs:
        candidate = (mesh_dir / clean_rel).resolve()
        if candidate.is_file():
            return candidate
    searched = ", ".join(str(d) for d in search_dirs)
    raise FileNotFoundError(f"Mesh {rel_mesh!r} not found in search paths: [{searched}]")


def generate_payload_xacro(
    out_path: Path | str,
    mass_kg: float,
    xyz: tuple[float, float, float],
    box_size: tuple[float, float, float] = (0.22, 0.22, 0.08),
    base_xacro: Path = DEFAULT_NINO_XACRO,
) -> Path:
    """Write a wrapper xacro attaching an inertial+visual payload box to base_link.

    Collision is intentionally omitted so the 2D LiDAR scan plane is never occluded.
    """
    payload = PayloadSpec(mass_kg=float(mass_kg), xyz=xyz, box_size=box_size)
    base_xacro_path = Path(base_xacro).resolve()
    if not base_xacro_path.is_file():
        raise FileNotFoundError(f"Base nino xacro not found: {base_xacro_path}")

    lx, ly, lz = (float(v) for v in payload.box_size)
    px, py, pz = (float(v) for v in payload.xyz)
    ixx = payload.mass_kg / 12.0 * (ly**2 + lz**2)
    iyy = payload.mass_kg / 12.0 * (lx**2 + lz**2)
    izz = payload.mass_kg / 12.0 * (lx**2 + ly**2)

    xml_text = (
        '<?xml version="1.0"?>\n'
        '<robot xmlns:xacro="http://www.ros.org/wiki/xacro" name="nino">\n'
        '  <xacro:arg name="contact_lab" default="false"/>\n'
        '  <xacro:arg name="terrain_preview" default="false"/>\n'
        '  <xacro:arg name="caster_wheel_damping" default="0.001"/>\n'
        f'  <xacro:include filename="{base_xacro_path}"/>\n\n'
        '  <link name="ood_payload_link">\n'
        "    <inertial>\n"
        '      <origin xyz="0 0 0" rpy="0 0 0"/>\n'
        f'      <mass value="{payload.mass_kg:.6f}"/>\n'
        "      <inertia\n"
        f'        ixx="{ixx:.8f}" ixy="0" ixz="0"\n'
        f'        iyy="{iyy:.8f}" iyz="0"\n'
        f'        izz="{izz:.8f}"/>\n'
        "    </inertial>\n"
        "    <visual>\n"
        '      <origin xyz="0 0 0" rpy="0 0 0"/>\n'
        "      <geometry>\n"
        f'        <box size="{lx:.6f} {ly:.6f} {lz:.6f}"/>\n'
        "      </geometry>\n"
        '      <material name="ood_payload_amber">\n'
        '        <color rgba="0.85 0.45 0.08 1.0"/>\n'
        "      </material>\n"
        "    </visual>\n"
        "  </link>\n\n"
        '  <joint name="ood_payload_joint" type="fixed">\n'
        '    <parent link="base_link"/>\n'
        '    <child link="ood_payload_link"/>\n'
        f'    <origin xyz="{px:.6f} {py:.6f} {pz:.6f}" rpy="0 0 0"/>\n'
        "  </joint>\n"
        "</robot>\n"
    )
    return write_text_atomic(Path(out_path), xml_text)


def _append_cable_elements(link_el: ET.Element, mu: float) -> None:
    for idx, (x_m, radius_m, yaw_deg, is_orange) in enumerate(OOD_CABLE_SPECS, start=1):
        yaw_rad = math.radians(yaw_deg)
        length_m = 4.0 / math.cos(yaw_rad)
        pose_text = f"{x_m:.4f} 0 {radius_m:.6f} 1.57079632679 0 {yaw_rad:.9f}"

        col = ET.SubElement(link_el, "collision", name=f"cable_{idx:02d}_collision")
        ET.SubElement(col, "pose").text = pose_text
        geom_c = ET.SubElement(col, "geometry")
        cyl_c = ET.SubElement(geom_c, "cylinder")
        ET.SubElement(cyl_c, "radius").text = f"{radius_m:.6f}"
        ET.SubElement(cyl_c, "length").text = f"{length_m:.6f}"
        surface = ET.SubElement(col, "surface")
        friction = ET.SubElement(surface, "friction")
        ode = ET.SubElement(friction, "ode")
        ET.SubElement(ode, "mu").text = f"{mu:.4g}"
        ET.SubElement(ode, "mu2").text = f"{mu:.4g}"

        vis = ET.SubElement(link_el, "visual", name=f"cable_{idx:02d}_visual")
        ET.SubElement(vis, "pose").text = pose_text
        geom_v = ET.SubElement(vis, "geometry")
        cyl_v = ET.SubElement(geom_v, "cylinder")
        ET.SubElement(cyl_v, "radius").text = f"{radius_m:.6f}"
        ET.SubElement(cyl_v, "length").text = f"{length_m:.6f}"
        mat = ET.SubElement(vis, "material")
        if is_orange:
            ET.SubElement(mat, "ambient").text = "0.42 0.15 0.02 1"
            ET.SubElement(mat, "diffuse").text = "0.92 0.32 0.04 1"
        else:
            ET.SubElement(mat, "ambient").text = "0.04 0.04 0.04 1"
            ET.SubElement(mat, "diffuse").text = "0.08 0.08 0.08 1"


def _resolve_source_world(base_world: str) -> Path:
    candidate = Path(base_world)
    if candidate.is_absolute():
        if not candidate.is_file():
            raise FileNotFoundError(f"Source world SDF not found: {candidate}")
        return candidate.resolve()
    src_sdf = TORQUE_WORLDS_DIR / base_world
    if not src_sdf.is_file():
        raise FileNotFoundError(f"Source world SDF not found: {src_sdf}")
    return src_sdf.resolve()


def _rewrite_world_uris(root: ET.Element, src_dir: Path) -> None:
    for uri_el in root.iter("uri"):
        text = (uri_el.text or "").strip()
        if text.startswith("../meshes/"):
            abs_mesh = resolve_mesh_path(text[len("../meshes/") :])
            uri_el.text = f"file://{abs_mesh}"
        elif text.startswith("../"):
            resolved = (src_dir / text).resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"Relative URI target not found: {text!r} -> {resolved}")
            uri_el.text = f"file://{resolved}"
        elif text.startswith("file://"):
            target = Path(text[len("file://") :])
            if not target.is_file():
                raise FileNotFoundError(f"File URI target not found: {target}")


def _rewrite_physics(world_el: ET.Element, real_time_factor: float, src_sdf: Path) -> float:
    physics_el = world_el.find("physics")
    if physics_el is None:
        raise ValueError(f"Expected <physics> element in {src_sdf}")
    step_el = physics_el.find("max_step_size")
    if step_el is None or step_el.text is None:
        raise ValueError(f"Expected <max_step_size> element in {src_sdf}")
    physics_dt_s = float(step_el.text.strip())
    if not math.isfinite(physics_dt_s) or physics_dt_s <= 0.0:
        raise ValueError(f"Invalid <max_step_size> {step_el.text!r} in {src_sdf}")

    rtf_el = physics_el.find("real_time_factor")
    if rtf_el is None:
        rtf_el = ET.SubElement(physics_el, "real_time_factor")
    rtf_el.text = f"{real_time_factor:.1f}" if real_time_factor == 0.0 else f"{real_time_factor:.6g}"
    return physics_dt_s


def _generate_world_sdf(spec: WorldSpec, out_dir: Path) -> tuple[Path, float]:
    src_sdf = _resolve_source_world(spec.base_world)
    tree = ET.parse(src_sdf)
    root = tree.getroot()
    world_el = root.find("world")
    if world_el is None or world_el.attrib.get("name") != spec.world_name:
        raise ValueError(f'Expected <world name="{spec.world_name}"> in {src_sdf}')

    physics_dt_s = _rewrite_physics(world_el, spec.real_time_factor, src_sdf)
    _rewrite_world_uris(root, src_sdf.parent)

    if spec.ood_cables:
        cables_link = None
        for model_el in world_el.findall("model"):
            if model_el.attrib.get("name") == "cable_bumps":
                cables_link = model_el.find("link[@name='cables']")
                break
        if cables_link is None:
            raise ValueError(f'Expected <model name="cable_bumps"><link name="cables"> in {src_sdf}')
        cables_link.clear()
        cables_link.attrib["name"] = "cables"
        cable_mu = spec.friction_override if spec.friction_override is not None else 0.9
        _append_cable_elements(cables_link, mu=cable_mu)

    if spec.friction_override is not None:
        mu_text = f"{spec.friction_override:.4g}"
        for tag in ("mu", "mu2"):
            for el in root.iter(tag):
                el.text = mu_text

    ET.indent(tree, space="  ")
    out_sdf = out_dir / f"{spec.key}.sdf"
    xml_text = ET.tostring(root, encoding="unicode", xml_declaration=True)
    written = write_text_atomic(out_sdf, xml_text + "\n")
    return written.resolve(), physics_dt_s


def validate_world_assets(assets: GeneratedWorldAssets) -> None:
    if not assets.world_sdf.is_file():
        raise FileNotFoundError(f"World SDF missing for {assets.world_key}: {assets.world_sdf}")

    tree = ET.parse(assets.world_sdf)
    root = tree.getroot()
    world_el = root.find("world")
    if world_el is None or world_el.attrib.get("name") != assets.world_name:
        raise ValueError(
            f'{assets.world_sdf} must preserve <world name="{assets.world_name}">'
        )

    physics_el = world_el.find("physics")
    if physics_el is None:
        raise ValueError(f"Missing <physics> in {assets.world_sdf}")
    rtf_el = physics_el.find("real_time_factor")
    if rtf_el is None or rtf_el.text is None:
        raise ValueError(f"Missing <real_time_factor> in {assets.world_sdf}")
    rtf = float(rtf_el.text.strip())
    if not math.isclose(rtf, 0.0, abs_tol=1e-12):
        raise ValueError(f"Expected real_time_factor == 0.0 in {assets.world_sdf}, got {rtf}")

    step_el = physics_el.find("max_step_size")
    if step_el is None or step_el.text is None:
        raise ValueError(f"Missing <max_step_size> in {assets.world_sdf}")
    step_s = float(step_el.text.strip())
    if not math.isclose(step_s, assets.physics_dt_s, rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError(
            f"Physics step mismatch in {assets.world_sdf}: {step_s} != {assets.physics_dt_s}"
        )

    for uri_el in root.iter("uri"):
        uri = (uri_el.text or "").strip()
        if uri.startswith("../"):
            raise ValueError(f"Unresolved relative URI {uri!r} in {assets.world_sdf}")
        if uri.startswith("file://"):
            mesh_path = Path(uri[len("file://") :])
            if not mesh_path.is_file():
                raise FileNotFoundError(f"Mesh URI target missing on disk: {mesh_path}")

    if assets.urdf_xacro is not None:
        if not assets.urdf_xacro.is_file():
            raise FileNotFoundError(f"Payload xacro missing for {assets.world_key}: {assets.urdf_xacro}")
        xacro_tree = ET.parse(assets.urdf_xacro)
        payload_link = xacro_tree.getroot().find(".//link[@name='ood_payload_link']")
        if payload_link is not None and payload_link.find("collision") is not None:
            raise ValueError(f"ood_payload_link must not define <collision> in {assets.urdf_xacro}")


def prepare_world_assets(
    world_key_or_spec: str | WorldSpec,
    out_dir: Path | str,
    *,
    base_worlds_dir: Path | None = None,
    base_xacro: Path | None = None,
    friction_mu_min: float | None = None,
) -> GeneratedWorldAssets:
    if isinstance(world_key_or_spec, str):
        if world_key_or_spec not in ALL_WORLD_SPECS:
            from .randomized_worlds import (
                generate_randomized_world_assets,
                parse_randomized_world_key,
            )

            if parse_randomized_world_key(world_key_or_spec) is not None:
                assets, _ = generate_randomized_world_assets(
                    world_key_or_spec,
                    out_dir,
                    base_worlds_dir=base_worlds_dir,
                    base_xacro=base_xacro,
                    friction_mu_min=friction_mu_min,
                )
                return assets
            valid = ", ".join(ALL_WORLD_SPECS.keys())
            raise KeyError(f"Unknown world key {world_key_or_spec!r}; valid keys: {valid}")
        spec = ALL_WORLD_SPECS[world_key_or_spec]
    elif isinstance(world_key_or_spec, WorldSpec):
        spec = world_key_or_spec
    else:
        raise TypeError(f"Expected str or WorldSpec, got {type(world_key_or_spec).__name__}")

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    world_sdf, physics_dt_s = _generate_world_sdf(spec, target_dir)

    urdf_xacro: Optional[Path] = None
    if spec.payload is not None:
        urdf_xacro = generate_payload_xacro(
            target_dir / f"{spec.key}.urdf.xacro",
            mass_kg=spec.payload.mass_kg,
            xyz=spec.payload.xyz,
            box_size=spec.payload.box_size,
            base_xacro=base_xacro if base_xacro is not None else DEFAULT_NINO_XACRO,
        ).resolve()

    assets = GeneratedWorldAssets(
        world_key=spec.key,
        world_sdf=world_sdf,
        urdf_xacro=urdf_xacro,
        world_name=spec.world_name,
        physics_dt_s=physics_dt_s,
    )
    validate_world_assets(assets)
    return assets
