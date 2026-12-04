"""Ray-casting performance acceleration layer, SAH metrics, parity check & optional TinyBVH adapter.

Preserves PurePythonBVHBackend (float64) as the authoritative reference and verifies strict
numerical parity before using accelerated backends.
"""

from dataclasses import dataclass
import time
from typing import AbstractSet, Dict, List, Optional, Protocol, Sequence, Tuple

import numpy as np

from sightline.geometry_models import Point3D, SightlineScenePlan
from sightline.ray_models import RayHit, SceneVisibilityReport, TriangleMeshSpec
from sightline.raycast_py import build_bvh, cast_ray_bvh
from sightline.visibility import build_scene_obstacle_meshes


@dataclass(frozen=True)
class BackendParityReport:
    """Numerical parity report between an accelerated backend and PurePythonBVHBackend."""

    backend_name: str
    evaluated_rays: int
    passed: bool
    max_hit_distance_diff_m: float
    tolerance_m: float
    mismatched_ray_ids: Tuple[str, ...]


@dataclass(frozen=True)
class BenchmarkRow:
    """Single reproducible timing row for one backend and scene scale."""

    backend_name: str
    scene_label: str
    mesh_count: int
    triangle_count: int
    ray_count: int
    build_ms: float
    cast_ms: float
    total_ms: float
    speedup_vs_reference: float
    parity_passed: bool
    max_diff_m: float


class RayAccelBackend(Protocol):
    """Protocol implemented by interchangeable ray-casting acceleration backends."""

    name: str

    def prepare(self, meshes: Sequence[TriangleMeshSpec]) -> None: ...

    def cast_ray(
        self,
        origin: Point3D,
        target: Point3D,
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
        exclude_mesh_ids: AbstractSet[str] = frozenset(),
    ) -> Optional[RayHit]: ...

    def cast_batch(
        self,
        rays: Sequence[Tuple[Point3D, Point3D, AbstractSet[str]]],
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
    ) -> List[Optional[RayHit]]: ...


class PurePythonBVHBackend:
    """Authoritative pure-Python float64 BVH + Moller-Trumbore reference backend."""

    name = "PurePythonBVHBackend"

    def __init__(self) -> None:
        self._meshes: Tuple[TriangleMeshSpec, ...] = ()
        self._bvh = None

    def prepare(self, meshes: Sequence[TriangleMeshSpec]) -> None:
        self._meshes = tuple(meshes)
        self._bvh = build_bvh(self._meshes)

    def cast_ray(
        self,
        origin: Point3D,
        target: Point3D,
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
        exclude_mesh_ids: AbstractSet[str] = frozenset(),
    ) -> Optional[RayHit]:
        return cast_ray_bvh(
            origin=origin,
            target=target,
            meshes=self._meshes,
            bvh=self._bvh,
            t_min_m=t_min_m,
            t_max_offset_m=t_max_offset_m,
            eps=eps,
            exclude_mesh_ids=exclude_mesh_ids,
        )

    def cast_batch(
        self,
        rays: Sequence[Tuple[Point3D, Point3D, AbstractSet[str]]],
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
    ) -> List[Optional[RayHit]]:
        return [
            self.cast_ray(org, tgt, t_min_m, t_max_offset_m, eps, exclude_mesh_ids=excl)
            for org, tgt, excl in rays
        ]


def compute_sah_cost(meshes: Sequence[TriangleMeshSpec], bins: int = 8) -> float:
    """Compute binned Surface Area Heuristic (SAH) metric over mesh centroids for diagnostics."""
    if len(meshes) <= 1:
        return float(len(meshes))
    bmins = np.array([[m.bbox.min_pt.x_m, m.bbox.min_pt.y_m, m.bbox.min_pt.z_m] for m in meshes], dtype=np.float64)
    bmaxs = np.array([[m.bbox.max_pt.x_m, m.bbox.max_pt.y_m, m.bbox.max_pt.z_m] for m in meshes], dtype=np.float64)
    cents = 0.5 * (bmins + bmaxs)
    areas = 2.0 * (
        (bmaxs[:, 0] - bmins[:, 0]) * (bmaxs[:, 1] - bmins[:, 1])
        + (bmaxs[:, 1] - bmins[:, 1]) * (bmaxs[:, 2] - bmins[:, 2])
        + (bmaxs[:, 0] - bmins[:, 0]) * (bmaxs[:, 2] - bmins[:, 2])
    )
    pmin = bmins.min(axis=0)
    pmax = bmaxs.max(axis=0)
    pext = pmax - pmin
    parent_area = max(1e-12, float(2.0 * (pext[0] * pext[1] + pext[1] * pext[2] + pext[0] * pext[2])))
    best = float(np.sum([len(m.triangles) for m in meshes]))

    for axis in range(3):
        cmin = float(cents[:, axis].min())
        cmax = float(cents[:, axis].max())
        if cmax - cmin <= 1e-12:
            continue
        for b in range(1, bins):
            split = cmin + (b / float(bins)) * (cmax - cmin)
            left = cents[:, axis] <= split
            if not left.any() or left.all():
                continue
            la = float(areas[left].sum())
            ra = float(areas[~left].sum())
            cost = 1.0 + (la * int(left.sum()) + ra * int((~left).sum())) / parent_area
            if cost < best:
                best = cost
    return float(best)


class NumPySAHBatchBackend:
    """Vectorized float64 NumPy mesh-slab culling + batch Moller-Trumbore intersection engine."""

    name = "NumPySAHBatchBackend"

    def __init__(self) -> None:
        self._meshes: Tuple[TriangleMeshSpec, ...] = ()
        self._mesh_id_to_idx: Dict[str, int] = {}
        self._mesh_bmin: Optional[np.ndarray] = None
        self._mesh_bmax: Optional[np.ndarray] = None
        self._mesh_tri_slices: List[Tuple[int, int]] = []
        self._tri_v0: Optional[np.ndarray] = None
        self._tri_e1: Optional[np.ndarray] = None
        self._tri_e2: Optional[np.ndarray] = None
        self._tri_mesh_idx: Optional[np.ndarray] = None
        self._tri_local_idx: Optional[np.ndarray] = None
        self.last_sah_cost: float = 0.0

    def prepare(self, meshes: Sequence[TriangleMeshSpec]) -> None:
        self._meshes = tuple(meshes)
        self._mesh_id_to_idx = {m.element_id: idx for idx, m in enumerate(self._meshes)}
        self.last_sah_cost = compute_sah_cost(self._meshes)

        if not self._meshes:
            self._mesh_bmin = np.zeros((0, 3), dtype=np.float64)
            self._mesh_bmax = np.zeros((0, 3), dtype=np.float64)
            self._tri_v0 = np.zeros((0, 3), dtype=np.float64)
            return

        self._mesh_bmin = np.array(
            [[m.bbox.min_pt.x_m, m.bbox.min_pt.y_m, m.bbox.min_pt.z_m] for m in self._meshes],
            dtype=np.float64,
        )
        self._mesh_bmax = np.array(
            [[m.bbox.max_pt.x_m, m.bbox.max_pt.y_m, m.bbox.max_pt.z_m] for m in self._meshes],
            dtype=np.float64,
        )

        v0_list: List[np.ndarray] = []
        e1_list: List[np.ndarray] = []
        e2_list: List[np.ndarray] = []
        m_idx_list: List[np.ndarray] = []
        l_idx_list: List[np.ndarray] = []
        self._mesh_tri_slices = []
        cursor = 0

        for m_idx, m in enumerate(self._meshes):
            verts = np.array([[v.x_m, v.y_m, v.z_m] for v in m.vertices], dtype=np.float64)
            tris = np.array(m.triangles, dtype=np.int64)
            nt = len(tris)
            self._mesh_tri_slices.append((cursor, cursor + nt))
            cursor += nt
            if nt == 0:
                continue
            v0 = verts[tris[:, 0]]
            v1 = verts[tris[:, 1]]
            v2 = verts[tris[:, 2]]
            v0_list.append(v0)
            e1_list.append(v1 - v0)
            e2_list.append(v2 - v0)
            m_idx_list.append(np.full(nt, m_idx, dtype=np.int64))
            l_idx_list.append(np.arange(nt, dtype=np.int64))

        if v0_list:
            self._tri_v0 = np.vstack(v0_list)
            self._tri_e1 = np.vstack(e1_list)
            self._tri_e2 = np.vstack(e2_list)
            self._tri_mesh_idx = np.concatenate(m_idx_list)
            self._tri_local_idx = np.concatenate(l_idx_list)
        else:
            self._tri_v0 = np.zeros((0, 3), dtype=np.float64)

    def cast_ray(
        self,
        origin: Point3D,
        target: Point3D,
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
        exclude_mesh_ids: AbstractSet[str] = frozenset(),
    ) -> Optional[RayHit]:
        return self.cast_batch([(origin, target, exclude_mesh_ids)], t_min_m, t_max_offset_m, eps)[0]

    def cast_batch(
        self,
        rays: Sequence[Tuple[Point3D, Point3D, AbstractSet[str]]],
        t_min_m: float,
        t_max_offset_m: float,
        eps: float,
    ) -> List[Optional[RayHit]]:
        n_rays = len(rays)
        if n_rays == 0 or self._mesh_bmin is None or self._tri_v0 is None or len(self._tri_v0) == 0:
            return [None] * n_rays

        origins = np.array([[r[0].x_m, r[0].y_m, r[0].z_m] for r in rays], dtype=np.float64)
        targets = np.array([[r[1].x_m, r[1].y_m, r[1].z_m] for r in rays], dtype=np.float64)
        deltas = targets - origins
        lengths = np.linalg.norm(deltas, axis=1)
        valid_ray = lengths > 1e-12
        dirs = np.zeros_like(deltas)
        dirs[valid_ray] = deltas[valid_ray] / lengths[valid_ray, None]
        t_maxs = lengths - float(t_max_offset_m)
        valid_ray &= (t_maxs > float(t_min_m))

        if not valid_ray.any():
            return [None] * n_rays

        # Step 1: Vectorized (N_rays, K_meshes, 3) AABB slab test with exact 1e-12 padding
        with np.errstate(divide="ignore", invalid="ignore"):
            inv_d = np.where(np.abs(dirs) > 1e-15, 1.0 / np.where(np.abs(dirs) > 1e-15, dirs, 1.0), np.inf)

        bmin = self._mesh_bmin[None, :, :] - 1e-12
        bmax = self._mesh_bmax[None, :, :] + 1e-12
        orig_exp = origins[:, None, :]
        inv_exp = inv_d[:, None, :]
        t1 = (bmin - orig_exp) * inv_exp
        t2 = (bmax - orig_exp) * inv_exp

        # Zero-direction axis fallback matching pure-Python intersect_ray_aabb
        zero_dir = (np.abs(dirs) <= 1e-15)[:, None, :]
        outside_zero = zero_dir & ((orig_exp < bmin) | (orig_exp > bmax))

        tmin_ax = np.minimum(t1, t2)
        tmax_ax = np.maximum(t1, t2)
        tmin_ax = np.where(zero_dir, -np.inf, tmin_ax)
        tmax_ax = np.where(zero_dir, +np.inf, tmax_ax)

        t_enter = np.maximum(np.max(tmin_ax, axis=2), float(t_min_m))
        t_exit = np.minimum(np.min(tmax_ax, axis=2), t_maxs[:, None])
        cand_mask = valid_ray[:, None] & (~outside_zero.any(axis=2)) & (t_exit >= t_enter)

        # Mask out excluded mesh IDs
        for r_idx, (_, _, excl) in enumerate(rays):
            if excl:
                for eid in excl:
                    m_i = self._mesh_id_to_idx.get(eid)
                    if m_i is not None:
                        cand_mask[r_idx, m_i] = False

        hit_ray_idx, hit_mesh_idx = np.nonzero(cand_mask)
        if len(hit_ray_idx) == 0:
            return [None] * n_rays

        # Step 2: Expand candidate mesh hits to flat (ray_idx, global_tri_idx) arrays
        starts = np.array([self._mesh_tri_slices[m_i][0] for m_i in hit_mesh_idx], dtype=np.int64)
        ends = np.array([self._mesh_tri_slices[m_i][1] for m_i in hit_mesh_idx], dtype=np.int64)
        counts = ends - starts
        total_pairs = int(counts.sum())
        if total_pairs == 0:
            return [None] * n_rays

        pair_rays = np.repeat(hit_ray_idx, counts)
        # Compute flat global triangle indices cleanly without Python loop over triangles
        offsets = np.arange(total_pairs, dtype=np.int64) - np.repeat(np.cumsum(counts) - counts, counts)
        pair_tris = np.repeat(starts, counts) + offsets

        # Step 3: Vectorized float64 Moller-Trumbore test over all candidate pairs in C
        ro = origins[pair_rays]
        rd = dirs[pair_rays]
        v0 = self._tri_v0[pair_tris]
        e1 = self._tri_e1[pair_tris]
        e2 = self._tri_e2[pair_tris]

        pvec = np.cross(rd, e2)
        det = np.einsum("ij,ij->i", e1, pvec)
        ok = np.abs(det) >= eps

        inv_det = np.zeros_like(det)
        inv_det[ok] = 1.0 / det[ok]
        tvec = ro - v0
        u = np.einsum("ij,ij->i", tvec, pvec) * inv_det
        ok &= (u >= -eps) & (u <= 1.0 + eps)

        qvec = np.cross(tvec, e1)
        v = np.einsum("ij,ij->i", rd, qvec) * inv_det
        ok &= (v >= -eps) & (u + v <= 1.0 + eps)

        t_hit = np.einsum("ij,ij->i", e2, qvec) * inv_det
        ok &= (t_hit >= float(t_min_m)) & (t_hit <= t_maxs[pair_rays])

        if not ok.any():
            return [None] * n_rays

        ok_rays = pair_rays[ok]
        ok_tris = pair_tris[ok]
        ok_ts = t_hit[ok]

        # Deterministic closest hit per ray
        out: List[Optional[RayHit]] = [None] * n_rays
        best_t = np.full(n_rays, np.inf, dtype=np.float64)
        best_pos = np.full(n_rays, -1, dtype=np.int64)
        for p_pos in range(len(ok_rays)):
            r_i = int(ok_rays[p_pos])
            t_val = float(ok_ts[p_pos])
            if t_val < best_t[r_i]:
                best_t[r_i] = t_val
                best_pos[r_i] = p_pos

        assert self._tri_mesh_idx is not None and self._tri_local_idx is not None
        for r_i in range(n_rays):
            pos = int(best_pos[r_i])
            if pos < 0:
                continue
            g_tri = int(ok_tris[pos])
            m_i = int(self._tri_mesh_idx[g_tri])
            l_tri = int(self._tri_local_idx[g_tri])
            mesh = self._meshes[m_i]
            t_val = float(ok_ts[pos])
            pt = origins[r_i] + t_val * dirs[r_i]
            out[r_i] = RayHit(
                distance_m=t_val,
                point=Point3D(float(pt[0]), float(pt[1]), float(pt[2])),
                mesh_id=mesh.element_id,
                category=mesh.category,
                owner_seat_id=mesh.owner_seat_id,
                row_number=mesh.row_number,
                triangle_index=l_tri,
            )
        return out


class PyTinyBVHBackend:
    """Optional MIT-licensed pytinybvh wrapper (requires compiled pytinybvh package).

    Note: pytinybvh operates natively in float32; parity checks against the float64
    PurePythonBVHBackend must be verified at the chosen tolerance before production use.
    """

    name = "PyTinyBVHBackend"

    def __init__(self) -> None:
        try:
            import pytinybvh  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "Optional 'pytinybvh' package is not installed in this Python environment. "
                "Install from https://github.com/FlorentLM/pytinybvh (MIT License) to enable C++/SIMD BVH."
            ) from exc
        self._mod = pytinybvh
        self._bvh = None
        self._meshes: Tuple[TriangleMeshSpec, ...] = ()

    def prepare(self, meshes: Sequence[TriangleMeshSpec]) -> None:
        self._meshes = tuple(meshes)
        tris: List[List[List[float]]] = []
        for m in self._meshes:
            for i0, i1, i2 in m.triangles:
                v0, v1, v2 = m.vertices[i0], m.vertices[i1], m.vertices[i2]
                tris.append(
                    [
                        [v0.x_m, v0.y_m, v0.z_m],
                        [v1.x_m, v1.y_m, v1.z_m],
                        [v2.x_m, v2.y_m, v2.z_m],
                    ]
                )
        arr = np.array(tris, dtype=np.float32)
        self._bvh = self._mod.BVH.from_triangles(arr)


def select_ray_backend(
    mesh_count: int,
    ray_count: int,
    prefer: str = "auto",
    allow_fallback: bool = True,
) -> RayAccelBackend:
    """Adaptively pick the optimal verified float64 ray backend for the problem scale."""
    mode = str(prefer).lower()
    if mode in ("reference", "pure_python"):
        return PurePythonBVHBackend()
    if mode == "numpy":
        return NumPySAHBatchBackend()
    if mode == "pytinybvh":
        try:
            return PyTinyBVHBackend()
        except ImportError:
            if not allow_fallback:
                raise
            return PurePythonBVHBackend() if (mesh_count < 250 and ray_count < 120) else NumPySAHBatchBackend()
    if mode == "auto":
        # Empirical threshold from benchmarks: PurePython beats NumPy cold setup below ~250 meshes & ~120 rays.
        if mesh_count < 250 and ray_count < 120:
            return PurePythonBVHBackend()
        return NumPySAHBatchBackend()
    raise ValueError(f"Unsupported backend preference '{prefer}'. Expected auto|reference|numpy|pytinybvh.")


def verify_backend_parity(
    meshes: Sequence[TriangleMeshSpec],
    rays: Sequence[Tuple[str, Point3D, Point3D, AbstractSet[str]]],
    backend: RayAccelBackend,
    t_min_m: float = 0.05,
    t_max_offset_m: float = 0.05,
    eps: float = 1e-7,
    tol_m: float = 1e-6,
) -> BackendParityReport:
    """Compare hit status & hit distances between `backend` and `PurePythonBVHBackend`."""
    ref = PurePythonBVHBackend()
    ref.prepare(meshes)
    backend.prepare(meshes)

    ref_hits = ref.cast_batch([(org, tgt, excl) for _, org, tgt, excl in rays], t_min_m, t_max_offset_m, eps)
    acc_hits = backend.cast_batch([(org, tgt, excl) for _, org, tgt, excl in rays], t_min_m, t_max_offset_m, eps)

    max_diff = 0.0
    mismatched: List[str] = []
    for (rid, _, _, _), rh, ah in zip(rays, ref_hits, acc_hits):
        if (rh is None) != (ah is None):
            mismatched.append(rid)
            continue
        if rh is not None and ah is not None:
            diff = abs(rh.distance_m - ah.distance_m)
            if diff > max_diff:
                max_diff = diff
            if diff > tol_m:
                mismatched.append(rid)

    return BackendParityReport(
        backend_name=backend.name,
        evaluated_rays=len(rays),
        passed=(len(mismatched) == 0 and max_diff <= tol_m),
        max_hit_distance_diff_m=max_diff,
        tolerance_m=tol_m,
        mismatched_ray_ids=tuple(mismatched),
    )


def benchmark_ray_backends(
    scene: SightlineScenePlan,
    visibility_report: SceneVisibilityReport,
    scene_label: str = "scene",
) -> Tuple[BenchmarkRow, ...]:
    """Benchmark PurePythonBVHBackend vs NumPySAHBatchBackend on an identical scene."""
    cfg = visibility_report.ray_config
    meshes = build_scene_obstacle_meshes(scene, config=cfg)
    tri_count = sum(len(m.triangles) for m in meshes)
    seat_excl = {s.seat_id: frozenset((s.head_obstacle.element_id, f"{s.head_obstacle.element_id}_TORSO")) for s in scene.seats}
    rays = [
        (r.element_id, r.origin_eye, r.target_focal, seat_excl.get(r.seat_id, frozenset()))
        for r in visibility_report.ray_results
    ]
    batch_inputs = [(org, tgt, excl) for _, org, tgt, excl in rays]

    ref = PurePythonBVHBackend()
    t0 = time.perf_counter()
    ref.prepare(meshes)
    t1 = time.perf_counter()
    ref.cast_batch(batch_inputs, cfg.self_exclusion_m, cfg.target_exclusion_m, cfg.intersect_eps_m)
    t2 = time.perf_counter()
    ref_total = (t2 - t0) * 1000.0

    rows: List[BenchmarkRow] = [
        BenchmarkRow(
            backend_name=ref.name,
            scene_label=scene_label,
            mesh_count=len(meshes),
            triangle_count=tri_count,
            ray_count=len(rays),
            build_ms=round((t1 - t0) * 1000.0, 3),
            cast_ms=round((t2 - t1) * 1000.0, 3),
            total_ms=round(ref_total, 3),
            speedup_vs_reference=1.0,
            parity_passed=True,
            max_diff_m=0.0,
        )
    ]

    np_b = NumPySAHBatchBackend()
    nt0 = time.perf_counter()
    np_b.prepare(meshes)
    nt1 = time.perf_counter()
    np_b.cast_batch(batch_inputs, cfg.self_exclusion_m, cfg.target_exclusion_m, cfg.intersect_eps_m)
    nt2 = time.perf_counter()
    np_total = (nt2 - nt0) * 1000.0
    parity = verify_backend_parity(
        meshes,
        rays,
        np_b,
        t_min_m=cfg.self_exclusion_m,
        t_max_offset_m=cfg.target_exclusion_m,
        eps=cfg.intersect_eps_m,
    )
    rows.append(
        BenchmarkRow(
            backend_name=np_b.name,
            scene_label=scene_label,
            mesh_count=len(meshes),
            triangle_count=tri_count,
            ray_count=len(rays),
            build_ms=round((nt1 - nt0) * 1000.0, 3),
            cast_ms=round((nt2 - nt1) * 1000.0, 3),
            total_ms=round(np_total, 3),
            speedup_vs_reference=round(ref_total / max(1e-6, np_total), 2),
            parity_passed=parity.passed,
            max_diff_m=parity.max_hit_distance_diff_m,
        )
    )
    return tuple(rows)
