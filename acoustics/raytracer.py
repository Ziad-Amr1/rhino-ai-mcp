"""Genuine 3D geometric acoustic simulation engine (Direct, 1st-Order ISM, & BVH Ray Tracing)."""

from dataclasses import dataclass, field
import math
import random
import time
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from acoustics.electroacoustics import compute_directional_attenuation_db
from acoustics.formulas import compute_weighted_spl_db
from acoustics.geometry import (
    AcousticScene3D,
    AcousticTriangleMesh,
    BVHNode,
    Point3D,
    Vector3D,
    build_acoustic_bvh,
    cast_acoustic_ray,
    compute_scene_surface_area_and_bbox,
)
from acoustics.metrics import ReceiverETCReport, evaluate_etc_metrics
from acoustics.models import (
    OCTAVE_BANDS,
    require_non_negative_float,
    require_positive_float,
    require_strict_int,
)


@dataclass(frozen=True)
class RayTracingConfig:
    """Configuration for pure-Python 3D geometric acoustic ray tracing & 1st-order ISM."""

    num_rays: int = 1200
    max_order: int = 20
    cutoff_time_s: float = 2.0
    sample_rate_hz: int = 1000
    receiver_radius_m: Optional[float] = None
    include_image_source_order1: bool = True
    energy_threshold: float = 1e-7
    seed: int = 42
    record_sample_paths: int = 24
    use_uniform_seed_directions: bool = True

    def __post_init__(self) -> None:
        require_strict_int(self.num_rays, "num_rays", minimum=1)
        require_strict_int(self.max_order, "max_order", minimum=1)
        require_positive_float(self.cutoff_time_s, "cutoff_time_s")
        require_strict_int(self.sample_rate_hz, "sample_rate_hz", minimum=100)
        if self.receiver_radius_m is not None:
            require_positive_float(self.receiver_radius_m, "receiver_radius_m")
        require_positive_float(self.energy_threshold, "energy_threshold")
        require_strict_int(self.record_sample_paths, "record_sample_paths", minimum=0)


@dataclass(frozen=True)
class ReflectionPath3D:
    """Recorded 3D acoustic propagation path (direct, 1st-order image-source, or ray bounce)."""

    source_id: str
    receiver_id: Optional[str]
    order: int
    path_kind: str
    points: Tuple[Point3D, ...]
    total_length_m: float
    arrival_time_s: float


@dataclass(frozen=True)
class Receiver3DResult:
    """3D acoustic simulation outputs evaluated at one receiver position."""

    receiver_id: str
    name: str
    zone: str
    seat_id: Optional[str]
    position: Point3D
    direct_occluded_by_source: Mapping[str, bool]
    direct_arrival_time_s: Optional[float]
    image_source_hits_order1: int
    monte_carlo_hits: int
    spl_by_band_db: Mapping[int, float]
    spl_a_dba: float
    spl_c_dbc: float
    etc_report: Optional[ReceiverETCReport]


@dataclass(frozen=True)
class Simulation3DResult:
    """Complete output of real 3D triangle-mesh acoustic ray tracing."""

    scene_id: str
    methodology: str
    is_3d_ray_tracing: bool
    config: RayTracingConfig
    total_surface_area_m2: float
    total_ray_bounces: int
    elapsed_s: float
    receiver_results: Tuple[Receiver3DResult, ...]
    sample_reflection_paths: Tuple[ReflectionPath3D, ...] = ()
    warnings: Tuple[str, ...] = ()


def _fibonacci_sphere_directions(n: int) -> List[Vector3D]:
    """Generate near-uniform isotropic 3D unit vectors via golden-angle spiral."""
    dirs: List[Vector3D] = []
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        y = 1.0 - (2.0 * (i + 0.5) / float(n))
        radius = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden_angle * i
        x = math.cos(theta) * radius
        z = math.sin(theta) * radius
        dirs.append(Vector3D(x, y, z).normalized())
    return dirs


def _diffuse_hemisphere_direction(normal: Vector3D, rng: random.Random) -> Vector3D:
    """Sample cosine-weighted Lambertian random direction in positive hemisphere of normal."""
    # Orthonormal basis (t1, t2, normal)
    n = normal.normalized()
    ref = Vector3D(1.0, 0.0, 0.0) if abs(n.dx_m) < 0.8 else Vector3D(0.0, 1.0, 0.0)
    t1 = ref.cross(n).normalized()
    t2 = n.cross(t1).normalized()
    u1 = rng.random()
    u2 = rng.random()
    r = math.sqrt(u1)
    phi = 2.0 * math.pi * u2
    lx = r * math.cos(phi)
    ly = r * math.sin(phi)
    lz = math.sqrt(max(0.0, 1.0 - u1))
    return Vector3D(
        lx * t1.dx_m + ly * t2.dx_m + lz * n.dx_m,
        lx * t1.dy_m + ly * t2.dy_m + lz * n.dy_m,
        lx * t1.dz_m + ly * t2.dz_m + lz * n.dz_m,
    ).normalized()


def _mirror_point_across_plane(pt: Point3D, plane_pt: Point3D, normal: Vector3D) -> Point3D:
    vx = pt.x_m - plane_pt.x_m
    vy = pt.y_m - plane_pt.y_m
    vz = pt.z_m - plane_pt.z_m
    dist = vx * normal.dx_m + vy * normal.dy_m + vz * normal.dz_m
    return Point3D(
        pt.x_m - 2.0 * dist * normal.dx_m,
        pt.y_m - 2.0 * dist * normal.dy_m,
        pt.z_m - 2.0 * dist * normal.dz_m,
    )


def _segment_sphere_hit_distance(
    p0: Point3D,
    dir_u: Vector3D,
    seg_len: float,
    center: Point3D,
    radius_m: float,
) -> Optional[float]:
    """Return distance along segment from p0 if ray passes within radius_m of sphere center."""
    wx = center.x_m - p0.x_m
    wy = center.y_m - p0.y_m
    wz = center.z_m - p0.z_m
    proj = wx * dir_u.dx_m + wy * dir_u.dy_m + wz * dir_u.dz_m
    if proj <= 1e-6 or proj >= seg_len:
        return None
    d2 = (wx * wx + wy * wy + wz * wz) - (proj * proj)
    if d2 <= radius_m * radius_m:
        return proj
    return None


def _is_segment_clear(
    p_from: Point3D,
    p_to: Point3D,
    bvh: BVHNode,
    meshes: Sequence[AcousticTriangleMesh],
    tol_m: float = 2e-3,
) -> bool:
    dx = p_to.x_m - p_from.x_m
    dy = p_to.y_m - p_from.y_m
    dz = p_to.z_m - p_from.z_m
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)
    if dist <= tol_m:
        return True
    hit = cast_acoustic_ray(
        p_from,
        Vector3D(dx / dist, dy / dist, dz / dist),
        bvh,
        meshes,
        t_min=tol_m,
        t_max=dist - tol_m,
    )
    return hit is None


def trace_scene_3d(
    scene: AcousticScene3D,
    config: Optional[RayTracingConfig] = None,
) -> Simulation3DResult:
    """Execute genuine 3D geometric acoustics: Direct occlusion + 1st-order ISM + 8-band BVH ray tracing."""
    t_start = time.perf_counter()
    cfg = config if config is not None else RayTracingConfig()
    rng = random.Random(cfg.seed)

    bvh = build_acoustic_bvh(scene.meshes)
    total_area, _ = compute_scene_surface_area_and_bbox(scene)
    c = scene.environment.speed_of_sound_m_s
    air_4m = scene.environment.air_attenuation_4m
    rho_c = scene.environment.air_density_kg_m3 * c

    fs = cfg.sample_rate_hz
    n_bins = int(round(cfg.cutoff_time_s * fs)) + 1
    n_bands = len(OCTAVE_BANDS)
    n_rec = len(scene.receivers)

    # Per-receiver 8-band intensity ETCs scaled by fs so sum(etc)/fs == total intensity (W/m^2)
    rec_etcs: List[List[List[float]]] = [
        [[0.0] * n_bins for _ in range(n_bands)]
        for _ in range(n_rec)
    ]
    rec_total_intensity: List[List[float]] = [[0.0] * n_bands for _ in range(n_rec)]
    rec_occluded: List[Dict[str, bool]] = [{} for _ in range(n_rec)]
    rec_min_arrival: List[Optional[float]] = [None] * n_rec
    rec_ism_hits: List[int] = [0] * n_rec
    rec_mc_hits: List[int] = [0] * n_rec
    recorded_paths: List[ReflectionPath3D] = []

    def _inject_arrival(rec_idx: int, band_idx: int, t_arr_s: float, intensity_w_m2: float) -> None:
        if t_arr_s < 0.0 or t_arr_s >= cfg.cutoff_time_s or intensity_w_m2 <= 0.0:
            return
        b_idx = min(n_bins - 1, max(0, int(round(t_arr_s * fs))))
        rec_etcs[rec_idx][band_idx][b_idx] += intensity_w_m2 * fs
        rec_total_intensity[rec_idx][band_idx] += intensity_w_m2
        prev_min = rec_min_arrival[rec_idx]
        if prev_min is None or t_arr_s < prev_min:
            rec_min_arrival[rec_idx] = t_arr_s

    # Precompute source octave watts W = 10^((Lw - 120)/10)
    source_power_watts: List[Tuple[float, ...]] = [
        tuple(math.pow(10.0, (lw - 120.0) / 10.0) for lw in src.sound_power_db_octaves)
        for src in scene.sources
    ]

    # 1. Exact Direct Sound (with BVH shadow ray occlusion test) & 1st-Order Image Source Method
    # Deduplicate planar reflector planes across triangles (mesh_id + quantized normal + offset)
    reflector_planes: List[Tuple[int, Point3D, Vector3D, AcousticTriangleMesh]] = []
    if cfg.include_image_source_order1:
        seen_planes = set()
        for m_idx, mesh in enumerate(scene.meshes):
            for t_idx, tri in enumerate(mesh.triangles):
                nrm = mesh.face_normals[t_idx]
                p0 = mesh.vertices[tri[0]]
                d_plane = nrm.dx_m * p0.x_m + nrm.dy_m * p0.y_m + nrm.dz_m * p0.z_m
                key = (m_idx, round(nrm.dx_m, 4), round(nrm.dy_m, 4), round(nrm.dz_m, 4), round(d_plane, 4))
                if key not in seen_planes:
                    seen_planes.add(key)
                    reflector_planes.append((m_idx, p0, nrm, mesh))

    for s_idx, src in enumerate(scene.sources):
        src_delay_s = src.delay_ms / 1000.0
        w_bands = source_power_watts[s_idx]

        for r_idx, rec in enumerate(scene.receivers):
            dx = rec.position.x_m - src.position.x_m
            dy = rec.position.y_m - src.position.y_m
            dz = rec.position.z_m - src.position.z_m
            dist = max(0.25, math.sqrt(dx * dx + dy * dy + dz * dz))
            clear = _is_segment_clear(src.position, rec.position, bvh, scene.meshes, tol_m=2e-3)
            rec_occluded[r_idx][src.source_id] = not clear

            if clear:
                dir_atten_db = compute_directional_attenuation_db(
                    src.position,
                    src.aim_direction,
                    rec.position,
                    src.vertical_dispersion_deg,
                    src.horizontal_dispersion_deg,
                )
                dir_factor = src.directivity_q * math.pow(10.0, -dir_atten_db / 10.0)
                t_arr = src_delay_s + (dist / c)
                for b in range(n_bands):
                    m_air = air_4m[b] / 4.0
                    i_dir = (w_bands[b] * dir_factor / (4.0 * math.pi * dist * dist)) * math.exp(-m_air * dist)
                    _inject_arrival(r_idx, b, t_arr, i_dir)
                if len(recorded_paths) < cfg.record_sample_paths:
                    recorded_paths.append(
                        ReflectionPath3D(
                            source_id=src.source_id,
                            receiver_id=rec.receiver_id,
                            order=0,
                            path_kind="DIRECT",
                            points=(src.position, rec.position),
                            total_length_m=dist,
                            arrival_time_s=t_arr,
                        )
                    )

            # 1st-Order Image Source Method
            if cfg.include_image_source_order1:
                for m_idx, p_plane, n_plane, ref_mesh in reflector_planes:
                    # Only reflect if source sits in front of plane (or accept both sides)
                    img_pt = _mirror_point_across_plane(src.position, p_plane, n_plane)
                    vx = rec.position.x_m - img_pt.x_m
                    vy = rec.position.y_m - img_pt.y_m
                    vz = rec.position.z_m - img_pt.z_m
                    img_dist = math.sqrt(vx * vx + vy * vy + vz * vz)
                    if img_dist <= 0.25:
                        continue
                    v_dir = Vector3D(vx / img_dist, vy / img_dist, vz / img_dist)
                    # Intersect ray (img_pt -> rec) with BVH to check if first surface hit belongs to reflector
                    first_hit = cast_acoustic_ray(img_pt, v_dir, bvh, scene.meshes, t_min=1e-3, t_max=img_dist - 1e-3)
                    # Note: img_pt is behind the wall, so ray from rec -> img_pt must hit m_idx!
                    back_dir = Vector3D(-v_dir.dx_m, -v_dir.dy_m, -v_dir.dz_m)
                    wall_hit = cast_acoustic_ray(rec.position, back_dir, bvh, scene.meshes, t_min=1e-3, t_max=img_dist - 1e-3)
                    if wall_hit is None or wall_hit.mesh_index != m_idx:
                        continue
                    # Ensure unobstructed path from src -> wall_hit AND wall_hit -> rec
                    if not _is_segment_clear(src.position, wall_hit.point, bvh, scene.meshes, tol_m=3e-3):
                        continue
                    # Compute exact path length d1 + d2 == img_dist
                    d1 = math.sqrt(
                        (wall_hit.point.x_m - src.position.x_m) ** 2
                        + (wall_hit.point.y_m - src.position.y_m) ** 2
                        + (wall_hit.point.z_m - src.position.z_m) ** 2
                    )
                    d2 = wall_hit.distance_m
                    path_len = d1 + d2
                    t_arr = src_delay_s + (path_len / c)
                    dir_atten_db = compute_directional_attenuation_db(
                        src.position,
                        src.aim_direction,
                        wall_hit.point,
                        src.vertical_dispersion_deg,
                        src.horizontal_dispersion_deg,
                    )
                    dir_factor = src.directivity_q * math.pow(10.0, -dir_atten_db / 10.0)
                    rec_ism_hits[r_idx] += 1
                    for b in range(n_bands):
                        m_air = air_4m[b] / 4.0
                        spec_frac = 1.0 - ref_mesh.material.scattering[b]
                        refl = (1.0 - ref_mesh.material.alpha[b]) * spec_frac
                        i_ism = (w_bands[b] * dir_factor * refl / (4.0 * math.pi * path_len * path_len)) * math.exp(
                            -m_air * path_len
                        )
                        _inject_arrival(r_idx, b, t_arr, i_ism)
                    if len(recorded_paths) < cfg.record_sample_paths:
                        recorded_paths.append(
                            ReflectionPath3D(
                                source_id=src.source_id,
                                receiver_id=rec.receiver_id,
                                order=1,
                                path_kind="IMAGE_SOURCE_O1",
                                points=(src.position, wall_hit.point, rec.position),
                                total_length_m=path_len,
                                arrival_time_s=t_arr,
                            )
                        )

    # 2. Multi-Order 3D Monte Carlo Ray Tracing (8 octave bands coupled along geometry paths)
    base_dirs = (
        _fibonacci_sphere_directions(cfg.num_rays)
        if cfg.use_uniform_seed_directions
        else [
            _diffuse_hemisphere_direction(Vector3D(0.0, 0.0, 1.0), rng)
            for _ in range(cfg.num_rays)
        ]
    )
    total_bounces = 0
    rec_radii = [
        (cfg.receiver_radius_m if cfg.receiver_radius_m is not None else rec.radius_m)
        for rec in scene.receivers
    ]
    rec_areas = [math.pi * r * r for r in rec_radii]

    for s_idx, src in enumerate(scene.sources):
        src_delay_s = src.delay_ms / 1000.0
        w_bands = source_power_watts[s_idx]

        for ray_idx, init_dir in enumerate(base_dirs):
            # Initial beam weighting relative to uniform 4pi sphere
            probe_target = Point3D(
                src.position.x_m + init_dir.dx_m,
                src.position.y_m + init_dir.dy_m,
                src.position.z_m + init_dir.dz_m,
            )
            dir_atten_db = compute_directional_attenuation_db(
                src.position,
                src.aim_direction,
                probe_target,
                src.vertical_dispersion_deg,
                src.horizontal_dispersion_deg,
            )
            dir_mult = src.directivity_q * math.pow(10.0, -dir_atten_db / 10.0)
            ray_power = [(w_bands[b] * dir_mult) / float(cfg.num_rays) for b in range(n_bands)]

            ray_pos = src.position
            ray_dir = init_dir
            cum_dist = 0.0
            last_was_diffuse = False
            path_pts: List[Point3D] = [src.position]

            for order in range(1, cfg.max_order + 1):
                hit = cast_acoustic_ray(ray_pos, ray_dir, bvh, scene.meshes, t_min=1e-4, t_max=500.0)
                if hit is None:
                    break

                seg_len = hit.distance_m
                total_bounces += 1
                path_pts.append(hit.point)

                # Collect receiver intersections for reflected rays (order >= 2, or diffuse order == 1 if ISM active)
                collect_segment = (order >= 2) or (not cfg.include_image_source_order1) or last_was_diffuse
                if collect_segment:
                    for r_idx, rec in enumerate(scene.receivers):
                        proj = _segment_sphere_hit_distance(ray_pos, ray_dir, seg_len, rec.position, rec_radii[r_idx])
                        if proj is not None:
                            hit_dist = cum_dist + proj
                            t_arr = src_delay_s + (hit_dist / c)
                            if t_arr < cfg.cutoff_time_s:
                                rec_mc_hits[r_idx] += 1
                                area_r = rec_areas[r_idx]
                                for b in range(n_bands):
                                    m_air = air_4m[b] / 4.0
                                    i_hit = (ray_power[b] / area_r) * math.exp(-m_air * hit_dist)
                                    _inject_arrival(r_idx, b, t_arr, i_hit)

                cum_dist += seg_len
                if src_delay_s + (cum_dist / c) >= cfg.cutoff_time_s:
                    break

                # Surface absorption + scattering reflection
                mat = scene.meshes[hit.mesh_index].material
                max_p = 0.0
                avg_scat = 0.0
                for b in range(n_bands):
                    ray_power[b] *= (1.0 - mat.alpha[b])
                    if ray_power[b] > max_p:
                        max_p = ray_power[b]
                    avg_scat += mat.scattering[b]
                avg_scat /= float(n_bands)

                # Compare normalized energy drop against threshold
                if max_p <= cfg.energy_threshold * max(w_bands) / float(cfg.num_rays):
                    break

                n_surf = hit.normal
                # Reflect direction: specular or Lambertian diffuse scatter
                if rng.random() < avg_scat:
                    ray_dir = _diffuse_hemisphere_direction(n_surf, rng)
                    last_was_diffuse = True
                else:
                    dot_dn = ray_dir.dx_m * n_surf.dx_m + ray_dir.dy_m * n_surf.dy_m + ray_dir.dz_m * n_surf.dz_m
                    ray_dir = Vector3D(
                        ray_dir.dx_m - 2.0 * dot_dn * n_surf.dx_m,
                        ray_dir.dy_m - 2.0 * dot_dn * n_surf.dy_m,
                        ray_dir.dz_m - 2.0 * dot_dn * n_surf.dz_m,
                    ).normalized()
                    last_was_diffuse = False

                ray_pos = Point3D(
                    hit.point.x_m + 1e-4 * n_surf.dx_m,
                    hit.point.y_m + 1e-4 * n_surf.dy_m,
                    hit.point.z_m + 1e-4 * n_surf.dz_m,
                )

            if len(path_pts) >= 3 and len(recorded_paths) < cfg.record_sample_paths and (ray_idx % max(1, cfg.num_rays // 12) == 0):
                recorded_paths.append(
                    ReflectionPath3D(
                        source_id=src.source_id,
                        receiver_id=None,
                        order=len(path_pts) - 1,
                        path_kind="MONTE_CARLO_3D",
                        points=tuple(path_pts[:6]),
                        total_length_m=cum_dist,
                        arrival_time_s=src_delay_s + cum_dist / c,
                    )
                )

    # 3. Post-process ray-traced ETCs per receiver using Phase A2 ISO 3382-1 metrics
    rec_results: List[Receiver3DResult] = []
    warnings: List[str] = []
    for r_idx, rec in enumerate(scene.receivers):
        spl_map: Dict[int, float] = {}
        spl_list: List[float] = []
        for b_idx, freq in enumerate(OCTAVE_BANDS):
            spl_val = 120.0 + 10.0 * math.log10(max(1e-30, rec_total_intensity[r_idx][b_idx]))
            spl_map[freq] = spl_val
            spl_list.append(spl_val)

        spl_a = compute_weighted_spl_db(spl_list, weighting="A")
        spl_c = compute_weighted_spl_db(spl_list, weighting="C")

        t0 = rec_min_arrival[r_idx] if rec_min_arrival[r_idx] is not None else 0.0
        etc_rep: Optional[ReceiverETCReport] = None
        if any(rec_total_intensity[r_idx]):
            try:
                etc_rep = evaluate_etc_metrics(
                    rec_etcs[r_idx],
                    sample_rate_hz=float(fs),
                    start_time_s=t0,
                    noise_db_octaves=scene.ambient_noise_db,
                    rho_c=rho_c,
                )
            except ValueError as exc:
                warnings.append(f"Receiver '{rec.receiver_id}' ETC evaluation note: {exc}")

        rec_results.append(
            Receiver3DResult(
                receiver_id=rec.receiver_id,
                name=rec.name,
                zone=rec.zone,
                seat_id=rec.seat_id,
                position=rec.position,
                direct_occluded_by_source=rec_occluded[r_idx],
                direct_arrival_time_s=rec_min_arrival[r_idx],
                image_source_hits_order1=rec_ism_hits[r_idx],
                monte_carlo_hits=rec_mc_hits[r_idx],
                spl_by_band_db=spl_map,
                spl_a_dba=spl_a,
                spl_c_dbc=spl_c,
                etc_report=etc_rep,
            )
        )

    elapsed_s = time.perf_counter() - t_start
    return Simulation3DResult(
        scene_id=scene.scene_id,
        methodology="PURE_PYTHON_3D_RAY_TRACING",
        is_3d_ray_tracing=True,
        config=cfg,
        total_surface_area_m2=total_area,
        total_ray_bounces=total_bounces,
        elapsed_s=elapsed_s,
        receiver_results=tuple(rec_results),
        sample_reflection_paths=tuple(recorded_paths),
        warnings=tuple(warnings),
    )
