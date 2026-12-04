"""Pure-Python 3D BVH + Moller-Trumbore ray-triangle intersection engine (Stage 2.2)."""

from dataclasses import dataclass
import math
from typing import AbstractSet, Any, List, Mapping, Optional, Sequence, Tuple

from sightline.geometry_models import (
    BoundingBox3D,
    ExtrudedPolygonSpec,
    OrientedBox3D,
    Point3D,
)
from sightline.ray_models import ObstructionCategory, RayHit, TriangleMeshSpec

# Outward-wound box triangle index template over 8 corners
_BOX_TRIANGLES: Tuple[Tuple[int, int, int], ...] = (
    # Bottom (z_min, -Z)
    (0, 2, 1),
    (0, 3, 2),
    # Top (z_max, +Z)
    (4, 5, 6),
    (4, 6, 7),
    # Front (y_min, -Y)
    (0, 1, 5),
    (0, 5, 4),
    # Back (y_max, +Y)
    (2, 3, 7),
    (2, 7, 6),
    # Left (x_min, -X)
    (0, 4, 7),
    (0, 7, 3),
    # Right (x_max, +X)
    (1, 2, 6),
    (1, 6, 5),
)


def box_to_triangle_mesh(
    bbox: BoundingBox3D,
    element_id: str,
    category: ObstructionCategory,
    owner_seat_id: Optional[str] = None,
    row_number: Optional[int] = None,
    layer_name: str = "Sightline::08_Obstacles",
    metadata: Optional[Mapping[str, Any]] = None,
) -> TriangleMeshSpec:
    """Convert a valid BoundingBox3D into an indexed 12-triangle TriangleMeshSpec."""
    if not bbox.is_valid:
        raise ValueError(f"Cannot convert invalid BoundingBox3D for '{element_id}'.")
    x0, y0, z0 = bbox.min_pt.x_m, bbox.min_pt.y_m, bbox.min_pt.z_m
    x1, y1, z1 = bbox.max_pt.x_m, bbox.max_pt.y_m, bbox.max_pt.z_m
    vertices = (
        Point3D(x0, y0, z0),  # 0
        Point3D(x1, y0, z0),  # 1
        Point3D(x1, y1, z0),  # 2
        Point3D(x0, y1, z0),  # 3
        Point3D(x0, y0, z1),  # 4
        Point3D(x1, y0, z1),  # 5
        Point3D(x1, y1, z1),  # 6
        Point3D(x0, y1, z1),  # 7
    )
    return TriangleMeshSpec(
        element_id=element_id,
        category=category,
        vertices=vertices,
        triangles=_BOX_TRIANGLES,
        bbox=bbox,
        owner_seat_id=owner_seat_id,
        row_number=row_number,
        layer_name=layer_name,
        metadata=metadata or {},
    )


def oriented_box_to_triangle_mesh(
    obox: OrientedBox3D,
    element_id: str,
    category: ObstructionCategory,
    owner_seat_id: Optional[str] = None,
    row_number: Optional[int] = None,
    layer_name: str = "Sightline::08_Obstacles",
    metadata: Optional[Mapping[str, Any]] = None,
) -> TriangleMeshSpec:
    """Convert a valid OrientedBox3D into an indexed 12-triangle TriangleMeshSpec."""
    if not obox.is_valid:
        raise ValueError(f"Cannot convert invalid OrientedBox3D for '{element_id}'.")
    vertices = obox.corners_8()
    return TriangleMeshSpec(
        element_id=element_id,
        category=category,
        vertices=vertices,
        triangles=_BOX_TRIANGLES,
        bbox=obox.to_aabb(),
        owner_seat_id=owner_seat_id,
        row_number=row_number,
        layer_name=layer_name,
        metadata=metadata or {},
    )


def _polygon_signed_area_2d(pts: Sequence[Tuple[float, float]]) -> float:
    n = len(pts)
    area2 = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    return 0.5 * area2


def _point_in_triangle_2d(
    p: Tuple[float, float],
    a: Tuple[float, float],
    b: Tuple[float, float],
    c: Tuple[float, float],
) -> bool:
    def _cross(o: Tuple[float, float], u: Tuple[float, float], v: Tuple[float, float]) -> float:
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])

    c1 = _cross(a, b, p)
    c2 = _cross(b, c, p)
    c3 = _cross(c, a, p)
    return c1 >= -1e-12 and c2 >= -1e-12 and c3 >= -1e-12


def _triangulate_ccw_polygon_2d(pts: Sequence[Tuple[float, float]]) -> List[Tuple[int, int, int]]:
    """Triangulate a simple CCW 2D polygon using deterministic ear clipping."""
    n = len(pts)
    if n < 3:
        return []
    if n == 3:
        return [(0, 1, 2)]

    indices = list(range(n))
    tris: List[Tuple[int, int, int]] = []
    guard = 0
    max_iters = n * n + 8
    while len(indices) > 3 and guard < max_iters:
        guard += 1
        found_ear = False
        m = len(indices)
        for idx in range(m):
            i_prev = indices[(idx - 1) % m]
            i_curr = indices[idx]
            i_next = indices[(idx + 1) % m]
            a, b, c = pts[i_prev], pts[i_curr], pts[i_next]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-12:
                continue
            contains_other = False
            for j in indices:
                if j in (i_prev, i_curr, i_next):
                    continue
                if _point_in_triangle_2d(pts[j], a, b, c):
                    contains_other = True
                    break
            if not contains_other:
                tris.append((i_prev, i_curr, i_next))
                del indices[idx]
                found_ear = True
                break
        if not found_ear:
            break
    if len(indices) == 3:
        tris.append((indices[0], indices[1], indices[2]))
    return tris


def extruded_polygon_to_triangle_mesh(
    spec: ExtrudedPolygonSpec,
    element_id: str,
    category: ObstructionCategory,
    owner_seat_id: Optional[str] = None,
    row_number: Optional[int] = None,
    layer_name: str = "Sightline::08_Obstacles",
    metadata: Optional[Mapping[str, Any]] = None,
) -> TriangleMeshSpec:
    """Convert a vertical ExtrudedPolygonSpec into a closed outward-wound TriangleMeshSpec."""
    if not spec.is_valid:
        raise ValueError(f"Cannot convert invalid ExtrudedPolygonSpec for '{element_id}'.")

    pts = list(spec.footprint_xy)
    if _polygon_signed_area_2d(pts) < 0.0:
        pts.reverse()
    n = len(pts)

    if spec.quad_strip_n >= 2 and n == 2 * spec.quad_strip_n:
        k = spec.quad_strip_n
        cap_tris: List[Tuple[int, int, int]] = []
        for i in range(k - 1):
            f0 = i
            f1 = i + 1
            b1 = 2 * k - 1 - (i + 1)
            b0 = 2 * k - 1 - i
            cap_tris.append((f0, f1, b1))
            cap_tris.append((f0, b1, b0))
    else:
        cap_tris = _triangulate_ccw_polygon_2d(pts)

    if not cap_tris:
        raise ValueError(f"Failed to triangulate ExtrudedPolygonSpec footprint for '{element_id}'.")

    z0 = spec.z_min_m
    z1 = spec.z_max_m
    vertices = tuple(
        [Point3D(x, y, z0) for x, y in pts] + [Point3D(x, y, z1) for x, y in pts]
    )

    triangles: List[Tuple[int, int, int]] = []
    # Bottom cap (-Z outward normal)
    for i0, i1, i2 in cap_tris:
        triangles.append((i0, i2, i1))
    # Top cap (+Z outward normal)
    for i0, i1, i2 in cap_tris:
        triangles.append((n + i0, n + i1, n + i2))
    # Perimeter side walls (outward normals)
    for i in range(n):
        j = (i + 1) % n
        triangles.append((i, j, n + j))
        triangles.append((i, n + j, n + i))

    return TriangleMeshSpec(
        element_id=element_id,
        category=category,
        vertices=tuple(vertices),
        triangles=tuple(triangles),
        bbox=spec.to_aabb(),
        owner_seat_id=owner_seat_id,
        row_number=row_number,
        layer_name=layer_name,
        metadata=metadata or {},
    )


@dataclass(frozen=True)
class BVHNode:
    """Immutable binary BVH node over indexed `(mesh_idx, tri_idx)` references."""

    bbox: BoundingBox3D
    left: Optional["BVHNode"] = None
    right: Optional["BVHNode"] = None
    tri_refs: Tuple[Tuple[int, int], ...] = ()


def _tri_bbox_and_centroid(
    mesh: TriangleMeshSpec,
    tri_idx: int,
) -> Tuple[BoundingBox3D, Tuple[float, float, float]]:
    i0, i1, i2 = mesh.triangles[tri_idx]
    v0, v1, v2 = mesh.vertices[i0], mesh.vertices[i1], mesh.vertices[i2]
    bbox = BoundingBox3D(
        min_pt=Point3D(
            min(v0.x_m, v1.x_m, v2.x_m),
            min(v0.y_m, v1.y_m, v2.y_m),
            min(v0.z_m, v1.z_m, v2.z_m),
        ),
        max_pt=Point3D(
            max(v0.x_m, v1.x_m, v2.x_m),
            max(v0.y_m, v1.y_m, v2.y_m),
            max(v0.z_m, v1.z_m, v2.z_m),
        ),
    )
    cx = (v0.x_m + v1.x_m + v2.x_m) / 3.0
    cy = (v0.y_m + v1.y_m + v2.y_m) / 3.0
    cz = (v0.z_m + v1.z_m + v2.z_m) / 3.0
    return bbox, (cx, cy, cz)


def _merge_bboxes(boxes: Sequence[BoundingBox3D]) -> BoundingBox3D:
    return BoundingBox3D(
        min_pt=Point3D(
            min(b.min_pt.x_m for b in boxes),
            min(b.min_pt.y_m for b in boxes),
            min(b.min_pt.z_m for b in boxes),
        ),
        max_pt=Point3D(
            max(b.max_pt.x_m for b in boxes),
            max(b.max_pt.y_m for b in boxes),
            max(b.max_pt.z_m for b in boxes),
        ),
    )


def build_bvh(meshes: Sequence[TriangleMeshSpec], leaf_size: int = 8) -> Optional[BVHNode]:
    """Build a deterministic median-split BVH over all triangles in meshes."""
    if leaf_size < 1:
        raise ValueError("leaf_size must be >= 1.")
    records: List[Tuple[int, int, BoundingBox3D, Tuple[float, float, float]]] = []
    for m_idx, mesh in enumerate(meshes):
        for t_idx in range(len(mesh.triangles)):
            t_bbox, centroid = _tri_bbox_and_centroid(mesh, t_idx)
            records.append((m_idx, t_idx, t_bbox, centroid))
    if not records:
        return None

    def _recurse(items: List[Tuple[int, int, BoundingBox3D, Tuple[float, float, float]]]) -> BVHNode:
        node_bbox = _merge_bboxes([it[2] for it in items])
        if len(items) <= leaf_size:
            return BVHNode(bbox=node_bbox, tri_refs=tuple((it[0], it[1]) for it in items))

        c_xs = [it[3][0] for it in items]
        c_ys = [it[3][1] for it in items]
        c_zs = [it[3][2] for it in items]
        spans = (
            max(c_xs) - min(c_xs),
            max(c_ys) - min(c_ys),
            max(c_zs) - min(c_zs),
        )
        axis = spans.index(max(spans))
        if spans[axis] <= 1e-12:
            return BVHNode(bbox=node_bbox, tri_refs=tuple((it[0], it[1]) for it in items))

        sorted_items = sorted(items, key=lambda it: (it[3][axis], it[0], it[1]))
        mid = len(sorted_items) // 2
        return BVHNode(
            bbox=node_bbox,
            left=_recurse(sorted_items[:mid]),
            right=_recurse(sorted_items[mid:]),
        )

    return _recurse(records)


def intersect_ray_aabb(
    origin: Point3D,
    direction: Tuple[float, float, float],
    bbox: BoundingBox3D,
    t_min: float,
    t_max: float,
    eps: float = 1e-7,
) -> Optional[float]:
    """Return earliest entry distance in [t_min, t_max] if ray hits padded AABB."""
    ox, oy, oz = origin.x_m, origin.y_m, origin.z_m
    b_mins = (bbox.min_pt.x_m - eps, bbox.min_pt.y_m - eps, bbox.min_pt.z_m - eps)
    b_maxs = (bbox.max_pt.x_m + eps, bbox.max_pt.y_m + eps, bbox.max_pt.z_m + eps)
    orig = (ox, oy, oz)

    t0 = t_min
    t1 = t_max
    for i in range(3):
        d = direction[i]
        if abs(d) < 1e-15:
            if orig[i] < b_mins[i] or orig[i] > b_maxs[i]:
                return None
        else:
            inv_d = 1.0 / d
            near = (b_mins[i] - orig[i]) * inv_d
            far = (b_maxs[i] - orig[i]) * inv_d
            if near > far:
                near, far = far, near
            if near > t0:
                t0 = near
            if far < t1:
                t1 = far
            if t0 > t1:
                return None
    return t0


def intersect_ray_triangle(
    origin: Point3D,
    direction: Tuple[float, float, float],
    v0: Point3D,
    v1: Point3D,
    v2: Point3D,
    eps: float = 1e-7,
) -> Optional[float]:
    """Two-sided Moller-Trumbore ray-triangle intersection returning distance t >= 0.

    Handles shared triangle seams and grazing edges using barycentric band eps,
    while allowing near-parallel finite-angle rays (e.g., sin(theta) ~ 1e-5) to hit
    cleanly without scale-sensitive determinant false rejections.
    """
    e1x = v1.x_m - v0.x_m
    e1y = v1.y_m - v0.y_m
    e1z = v1.z_m - v0.z_m
    e2x = v2.x_m - v0.x_m
    e2y = v2.y_m - v0.y_m
    e2z = v2.z_m - v0.z_m

    dx, dy, dz = direction
    px = dy * e2z - dz * e2y
    py = dz * e2x - dx * e2z
    pz = dx * e2y - dy * e2x

    det = e1x * px + e1y * py + e1z * pz
    # Scale parallel guard by triangle area scale so small-angle rays remain exact
    area_scale = math.sqrt((e1x * e1x + e1y * e1y + e1z * e1z) * (e2x * e2x + e2y * e2y + e2z * e2z))
    if area_scale <= 0.0:
        return None
    if abs(det) <= (1e-12 * area_scale):
        return None

    inv_det = 1.0 / det
    tx = origin.x_m - v0.x_m
    ty = origin.y_m - v0.y_m
    tz = origin.z_m - v0.z_m

    u = (tx * px + ty * py + tz * pz) * inv_det
    if u < -eps or u > (1.0 + eps):
        return None

    qx = ty * e1z - tz * e1y
    qy = tz * e1x - tx * e1z
    qz = tx * e1y - ty * e1x

    v = (dx * qx + dy * qy + dz * qz) * inv_det
    if v < -eps or (u + v) > (1.0 + eps):
        return None

    t = (e2x * qx + e2y * qy + e2z * qz) * inv_det
    if t < 0.0:
        return None
    return t


def cast_ray_bvh(
    origin: Point3D,
    target: Point3D,
    meshes: Sequence[TriangleMeshSpec],
    bvh: Optional[BVHNode],
    t_min_m: float = 0.05,
    t_max_offset_m: float = 0.05,
    eps: float = 1e-7,
    exclude_mesh_ids: AbstractSet[str] = frozenset(),
) -> Optional[RayHit]:
    """Cast a ray from origin toward target and return earliest RayHit inside active interval."""
    if bvh is None:
        return None
    dx = target.x_m - origin.x_m
    dy = target.y_m - origin.y_m
    dz = target.z_m - origin.z_m
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length <= (t_min_m + t_max_offset_m):
        return None

    unit_dir = (dx / length, dy / length, dz / length)
    t_limit = length - t_max_offset_m
    if t_limit <= t_min_m:
        return None

    best_t = t_limit + eps
    best_hit: Optional[RayHit] = None

    stack: List[Tuple[float, BVHNode]] = []
    root_t = intersect_ray_aabb(origin, unit_dir, bvh.bbox, t_min_m, best_t, eps=eps)
    if root_t is None:
        return None
    stack.append((root_t, bvh))

    while stack:
        node_t, node = stack.pop()
        if node_t > best_t:
            continue

        if node.tri_refs:
            for m_idx, t_idx in node.tri_refs:
                mesh = meshes[m_idx]
                if mesh.element_id in exclude_mesh_ids:
                    continue
                i0, i1, i2 = mesh.triangles[t_idx]
                t_hit = intersect_ray_triangle(
                    origin,
                    unit_dir,
                    mesh.vertices[i0],
                    mesh.vertices[i1],
                    mesh.vertices[i2],
                    eps=eps,
                )
                if t_hit is not None and t_min_m <= t_hit <= t_limit and t_hit < best_t:
                    best_t = t_hit
                    best_hit = RayHit(
                        distance_m=t_hit,
                        point=Point3D(
                            origin.x_m + unit_dir[0] * t_hit,
                            origin.y_m + unit_dir[1] * t_hit,
                            origin.z_m + unit_dir[2] * t_hit,
                        ),
                        mesh_id=mesh.element_id,
                        category=mesh.category,
                        owner_seat_id=mesh.owner_seat_id,
                        row_number=mesh.row_number,
                        triangle_index=t_idx,
                    )
        else:
            candidates: List[Tuple[float, BVHNode]] = []
            for child in (node.left, node.right):
                if child is not None:
                    ct = intersect_ray_aabb(origin, unit_dir, child.bbox, t_min_m, best_t, eps=eps)
                    if ct is not None:
                        candidates.append((ct, child))
            # Push farther child first so nearer child pops first
            candidates.sort(key=lambda item: item[0], reverse=True)
            stack.extend(candidates)

    return best_hit
