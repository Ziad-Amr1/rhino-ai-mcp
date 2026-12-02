"""3D triangle-mesh acoustic geometry, sources, receivers, and BVH ray intersection (Phase A3)."""

from dataclasses import dataclass, field
import math
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from acoustics.materials import get_material
from acoustics.models import (
    NUM_OCTAVE_BANDS,
    AcousticEnvironment,
    AcousticMaterial,
    normalize_octave_tuple,
    require_finite_float,
    require_positive_float,
)


@dataclass(frozen=True)
class Point3D:
    """Immutable 3D point in meters."""

    x_m: float
    y_m: float
    z_m: float


@dataclass(frozen=True)
class Vector3D:
    """Immutable 3D vector in meters."""

    dx_m: float
    dy_m: float
    dz_m: float

    def length(self) -> float:
        return math.sqrt(self.dx_m * self.dx_m + self.dy_m * self.dy_m + self.dz_m * self.dz_m)

    def normalized(self) -> "Vector3D":
        mag = self.length()
        if mag <= 1e-12:
            raise ValueError("Cannot normalize zero-length Vector3D.")
        return Vector3D(self.dx_m / mag, self.dy_m / mag, self.dz_m / mag)

    def dot(self, other: "Vector3D") -> float:
        return self.dx_m * other.dx_m + self.dy_m * other.dy_m + self.dz_m * other.dz_m

    def cross(self, other: "Vector3D") -> "Vector3D":
        return Vector3D(
            self.dy_m * other.dz_m - self.dz_m * other.dy_m,
            self.dz_m * other.dx_m - self.dx_m * other.dz_m,
            self.dx_m * other.dy_m - self.dy_m * other.dx_m,
        )


@dataclass(frozen=True)
class BoundingBox3D:
    """Immutable axis-aligned 3D bounding box."""

    min_pt: Point3D
    max_pt: Point3D

    @property
    def is_valid(self) -> bool:
        coords = (
            self.min_pt.x_m,
            self.min_pt.y_m,
            self.min_pt.z_m,
            self.max_pt.x_m,
            self.max_pt.y_m,
            self.max_pt.z_m,
        )
        return all(math.isfinite(c) for c in coords) and (
            self.min_pt.x_m <= self.max_pt.x_m
            and self.min_pt.y_m <= self.max_pt.y_m
            and self.min_pt.z_m <= self.max_pt.z_m
        )


def _triangle_normal_and_area(p0: Point3D, p1: Point3D, p2: Point3D) -> Tuple[Vector3D, float]:
    ux, uy, uz = p1.x_m - p0.x_m, p1.y_m - p0.y_m, p1.z_m - p0.z_m
    vx, vy, vz = p2.x_m - p0.x_m, p2.y_m - p0.y_m, p2.z_m - p0.z_m
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-14:
        return Vector3D(0.0, 0.0, 1.0), 0.0
    return Vector3D(nx / mag, ny / mag, nz / mag), 0.5 * mag


@dataclass(frozen=True)
class AcousticTriangleMesh:
    """Closed or planar indexed 3D triangle mesh assigned an AcousticMaterial."""

    mesh_id: str
    vertices: Tuple[Point3D, ...]
    triangles: Tuple[Tuple[int, int, int], ...]
    material: AcousticMaterial
    layer_name: str = "Acoustic::Geometry"
    face_normals: Tuple[Vector3D, ...] = field(init=False)
    total_area_m2: float = field(init=False)
    bbox: BoundingBox3D = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.mesh_id, str) or not self.mesh_id.strip():
            raise ValueError("mesh_id must be a non-empty string.")
        verts = tuple(self.vertices)
        tris = tuple((int(t[0]), int(t[1]), int(t[2])) for t in self.triangles)
        if not verts or not tris:
            raise ValueError(f"Mesh '{self.mesh_id}' requires non-empty vertices and triangles.")
        nv = len(verts)
        normals: List[Vector3D] = []
        area_sum = 0.0
        for i0, i1, i2 in tris:
            if not (0 <= i0 < nv and 0 <= i1 < nv and 0 <= i2 < nv):
                raise ValueError(f"Triangle index out of range in mesh '{self.mesh_id}'.")
            nrm, area = _triangle_normal_and_area(verts[i0], verts[i1], verts[i2])
            normals.append(nrm)
            area_sum += area
        bb = BoundingBox3D(
            min_pt=Point3D(min(v.x_m for v in verts), min(v.y_m for v in verts), min(v.z_m for v in verts)),
            max_pt=Point3D(max(v.x_m for v in verts), max(v.y_m for v in verts), max(v.z_m for v in verts)),
        )
        object.__setattr__(self, "vertices", verts)
        object.__setattr__(self, "triangles", tris)
        object.__setattr__(self, "face_normals", tuple(normals))
        object.__setattr__(self, "total_area_m2", area_sum)
        object.__setattr__(self, "bbox", bb)


@dataclass(frozen=True)
class AcousticSourceSpec:
    """3D acoustic point/directional source with 8-band sound power spectrum (dB re 1e-12 W)."""

    source_id: str
    name: str
    position: Point3D
    aim_direction: Vector3D = field(default_factory=lambda: Vector3D(0.0, 0.0, -1.0))
    sound_power_db_octaves: Tuple[float, ...] = (65.0, 70.0, 74.0, 76.0, 74.0, 70.0, 65.0, 59.0)
    directivity_q: float = 1.0
    vertical_dispersion_deg: float = 360.0
    horizontal_dispersion_deg: float = 360.0
    delay_ms: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be a non-empty string.")
        object.__setattr__(self, "aim_direction", self.aim_direction.normalized())
        object.__setattr__(
            self,
            "sound_power_db_octaves",
            normalize_octave_tuple(self.sound_power_db_octaves, "sound_power_db_octaves"),
        )
        object.__setattr__(self, "directivity_q", require_positive_float(self.directivity_q, "directivity_q"))
        vd = require_positive_float(self.vertical_dispersion_deg, "vertical_dispersion_deg")
        hd = require_positive_float(self.horizontal_dispersion_deg, "horizontal_dispersion_deg")
        object.__setattr__(self, "vertical_dispersion_deg", min(360.0, vd))
        object.__setattr__(self, "horizontal_dispersion_deg", min(360.0, hd))
        object.__setattr__(self, "delay_ms", require_finite_float(self.delay_ms, "delay_ms"))


@dataclass(frozen=True)
class AcousticReceiverSpec:
    """3D acoustic receiver station (e.g. audience seat ear position)."""

    receiver_id: str
    name: str
    position: Point3D
    radius_m: float = 0.75
    zone: str = ""
    seat_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.receiver_id, str) or not self.receiver_id.strip():
            raise ValueError("receiver_id must be a non-empty string.")
        object.__setattr__(self, "radius_m", require_positive_float(self.radius_m, "radius_m"))


@dataclass(frozen=True)
class AcousticScene3D:
    """Complete 3D triangle-mesh scene, sources, receivers, and medium environment."""

    scene_id: str
    name: str
    meshes: Tuple[AcousticTriangleMesh, ...]
    sources: Tuple[AcousticSourceSpec, ...]
    receivers: Tuple[AcousticReceiverSpec, ...]
    environment: AcousticEnvironment = field(default_factory=AcousticEnvironment)
    ambient_noise_db: Optional[Tuple[float, ...]] = None

    def __post_init__(self) -> None:
        meshes_t = tuple(self.meshes)
        srcs_t = tuple(self.sources)
        recs_t = tuple(self.receivers)
        if not meshes_t:
            raise ValueError("AcousticScene3D requires at least one AcousticTriangleMesh.")
        if not srcs_t:
            raise ValueError("AcousticScene3D requires at least one AcousticSourceSpec.")
        if not recs_t:
            raise ValueError("AcousticScene3D requires at least one AcousticReceiverSpec.")
        object.__setattr__(self, "meshes", meshes_t)
        object.__setattr__(self, "sources", srcs_t)
        object.__setattr__(self, "receivers", recs_t)
        if self.ambient_noise_db is not None:
            object.__setattr__(
                self,
                "ambient_noise_db",
                normalize_octave_tuple(self.ambient_noise_db, "ambient_noise_db"),
            )


@dataclass(frozen=True)
class MeshRayHit:
    """3D ray-triangle intersection record against AcousticScene3D meshes."""

    distance_m: float
    point: Point3D
    normal: Vector3D
    mesh_index: int
    tri_index: int
    mesh_id: str


@dataclass(frozen=True)
class BVHNode:
    """Binary BVH node indexing (mesh_idx, tri_idx) pairs."""

    bbox: BoundingBox3D
    left: Optional["BVHNode"] = None
    right: Optional["BVHNode"] = None
    tri_refs: Tuple[Tuple[int, int], ...] = ()


def make_box_room_meshes(
    length_x_m: float,
    width_y_m: float,
    height_z_m: float,
    materials_by_face: Optional[Mapping[str, AcousticMaterial]] = None,
    default_material: Optional[AcousticMaterial] = None,
    origin_min: Point3D = Point3D(0.0, 0.0, 0.0),
) -> Tuple[AcousticTriangleMesh, ...]:
    """Construct 6 inward-facing planar wall/floor/ceiling meshes forming a watertight room."""
    lx = require_positive_float(length_x_m, "length_x_m")
    wy = require_positive_float(width_y_m, "width_y_m")
    hz = require_positive_float(height_z_m, "height_z_m")
    fallback = default_material or get_material("MAT_PLASTER_LIME")
    mat_map = dict(materials_by_face) if materials_by_face else {}

    x0, y0, z0 = origin_min.x_m, origin_min.y_m, origin_min.z_m
    x1, y1, z1 = x0 + lx, y0 + wy, z0 + hz

    # Inward-facing quad definitions: (name, 4 CCW vertices viewed from room interior, layer)
    faces = (
        ("ROOM_FLOOR", (Point3D(x0, y0, z0), Point3D(x1, y0, z0), Point3D(x1, y1, z0), Point3D(x0, y1, z0)), "Acoustic::Floor"),
        ("ROOM_CEILING", (Point3D(x0, y0, z1), Point3D(x0, y1, z1), Point3D(x1, y1, z1), Point3D(x1, y0, z1)), "Acoustic::Ceiling"),
        ("ROOM_WALL_Y0", (Point3D(x0, y0, z0), Point3D(x0, y0, z1), Point3D(x1, y0, z1), Point3D(x1, y0, z0)), "Acoustic::Walls"),
        ("ROOM_WALL_Y1", (Point3D(x0, y1, z0), Point3D(x1, y1, z0), Point3D(x1, y1, z1), Point3D(x0, y1, z1)), "Acoustic::Walls"),
        ("ROOM_WALL_X0", (Point3D(x0, y0, z0), Point3D(x0, y1, z0), Point3D(x0, y1, z1), Point3D(x0, y0, z1)), "Acoustic::Walls"),
        ("ROOM_WALL_X1", (Point3D(x1, y0, z0), Point3D(x1, y0, z1), Point3D(x1, y1, z1), Point3D(x1, y1, z0)), "Acoustic::Walls"),
    )

    meshes: List[AcousticTriangleMesh] = []
    for name, quad, layer in faces:
        mat = mat_map.get(name, fallback)
        meshes.append(
            AcousticTriangleMesh(
                mesh_id=name,
                vertices=quad,
                triangles=((0, 1, 2), (0, 2, 3)),
                material=mat,
                layer_name=layer,
            )
        )
    return tuple(meshes)


def make_obstacle_box_mesh(
    mesh_id: str,
    min_pt: Point3D,
    max_pt: Point3D,
    material: AcousticMaterial,
    layer_name: str = "Acoustic::Obstacles",
) -> AcousticTriangleMesh:
    """Create a closed 12-triangle outward-wound box mesh for partitions, piers, or barriers."""
    x0, y0, z0 = min_pt.x_m, min_pt.y_m, min_pt.z_m
    x1, y1, z1 = max_pt.x_m, max_pt.y_m, max_pt.z_m
    if not (x1 > x0 and y1 > y0 and z1 > z0):
        raise ValueError(f"Obstacle '{mesh_id}' requires max_pt > min_pt on all 3 axes.")
    verts = (
        Point3D(x0, y0, z0),
        Point3D(x1, y0, z0),
        Point3D(x1, y1, z0),
        Point3D(x0, y1, z0),
        Point3D(x0, y0, z1),
        Point3D(x1, y0, z1),
        Point3D(x1, y1, z1),
        Point3D(x0, y1, z1),
    )
    tris = (
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    )
    return AcousticTriangleMesh(
        mesh_id=mesh_id,
        vertices=verts,
        triangles=tris,
        material=material,
        layer_name=layer_name,
    )


def compute_scene_surface_area_and_bbox(scene: AcousticScene3D) -> Tuple[float, BoundingBox3D]:
    """Return total triangle surface area (m2) and merged scene bounding box."""
    total_area = sum(m.total_area_m2 for m in scene.meshes)
    bb = BoundingBox3D(
        min_pt=Point3D(
            min(m.bbox.min_pt.x_m for m in scene.meshes),
            min(m.bbox.min_pt.y_m for m in scene.meshes),
            min(m.bbox.min_pt.z_m for m in scene.meshes),
        ),
        max_pt=Point3D(
            max(m.bbox.max_pt.x_m for m in scene.meshes),
            max(m.bbox.max_pt.y_m for m in scene.meshes),
            max(m.bbox.max_pt.z_m for m in scene.meshes),
        ),
    )
    return total_area, bb


def _tri_bbox_centroid(mesh: AcousticTriangleMesh, tri_idx: int) -> Tuple[BoundingBox3D, Tuple[float, float, float]]:
    i0, i1, i2 = mesh.triangles[tri_idx]
    v0, v1, v2 = mesh.vertices[i0], mesh.vertices[i1], mesh.vertices[i2]
    bb = BoundingBox3D(
        min_pt=Point3D(min(v0.x_m, v1.x_m, v2.x_m), min(v0.y_m, v1.y_m, v2.y_m), min(v0.z_m, v1.z_m, v2.z_m)),
        max_pt=Point3D(max(v0.x_m, v1.x_m, v2.x_m), max(v0.y_m, v1.y_m, v2.y_m), max(v0.z_m, v1.z_m, v2.z_m)),
    )
    return bb, (
        (v0.x_m + v1.x_m + v2.x_m) / 3.0,
        (v0.y_m + v1.y_m + v2.y_m) / 3.0,
        (v0.z_m + v1.z_m + v2.z_m) / 3.0,
    )


def build_acoustic_bvh(meshes: Sequence[AcousticTriangleMesh], max_leaf_tris: int = 4) -> BVHNode:
    """Build median-split binary BVH over all triangles across AcousticTriangleMesh sequence."""
    items: List[Tuple[int, int, BoundingBox3D, Tuple[float, float, float]]] = []
    for m_idx, mesh in enumerate(meshes):
        for t_idx in range(len(mesh.triangles)):
            bb, cent = _tri_bbox_centroid(mesh, t_idx)
            items.append((m_idx, t_idx, bb, cent))

    if not items:
        raise ValueError("Cannot build BVH from empty triangle list.")

    def _recurse(subset: List[Tuple[int, int, BoundingBox3D, Tuple[float, float, float]]]) -> BVHNode:
        bb = BoundingBox3D(
            min_pt=Point3D(
                min(x[2].min_pt.x_m for x in subset),
                min(x[2].min_pt.y_m for x in subset),
                min(x[2].min_pt.z_m for x in subset),
            ),
            max_pt=Point3D(
                max(x[2].max_pt.x_m for x in subset),
                max(x[2].max_pt.y_m for x in subset),
                max(x[2].max_pt.z_m for x in subset),
            ),
        )
        if len(subset) <= max_leaf_tris:
            return BVHNode(bbox=bb, tri_refs=tuple((x[0], x[1]) for x in subset))

        cxs = [x[3][0] for x in subset]
        cys = [x[3][1] for x in subset]
        czs = [x[3][2] for x in subset]
        spans = (max(cxs) - min(cxs), max(cys) - min(cys), max(czs) - min(czs))
        axis = spans.index(max(spans))
        if spans[axis] <= 1e-12:
            return BVHNode(bbox=bb, tri_refs=tuple((x[0], x[1]) for x in subset))
        subset.sort(key=lambda x: x[3][axis])
        mid = len(subset) // 2
        return BVHNode(bbox=bb, left=_recurse(subset[:mid]), right=_recurse(subset[mid:]))

    return _recurse(items)


def _intersect_aabb(
    ox: float,
    oy: float,
    oz: float,
    inv_dx: float,
    inv_dy: float,
    inv_dz: float,
    bbox: BoundingBox3D,
    t_min: float,
    t_max: float,
) -> bool:
    t0x = (bbox.min_pt.x_m - ox) * inv_dx
    t1x = (bbox.max_pt.x_m - ox) * inv_dx
    if t0x > t1x:
        t0x, t1x = t1x, t0x
    t_enter = max(t_min, t0x)
    t_exit = min(t_max, t1x)
    if t_enter > t_exit:
        return False

    t0y = (bbox.min_pt.y_m - oy) * inv_dy
    t1y = (bbox.max_pt.y_m - oy) * inv_dy
    if t0y > t1y:
        t0y, t1y = t1y, t0y
    t_enter = max(t_enter, t0y)
    t_exit = min(t_exit, t1y)
    if t_enter > t_exit:
        return False

    t0z = (bbox.min_pt.z_m - oz) * inv_dz
    t1z = (bbox.max_pt.z_m - oz) * inv_dz
    if t0z > t1z:
        t0z, t1z = t1z, t0z
    return max(t_enter, t0z) <= min(t_exit, t1z)


def _intersect_tri(
    ox: float,
    oy: float,
    oz: float,
    dx: float,
    dy: float,
    dz: float,
    v0: Point3D,
    v1: Point3D,
    v2: Point3D,
    t_min: float,
    t_max: float,
) -> Optional[float]:
    """Two-sided Moller-Trumbore ray-triangle intersection returning distance t or None."""
    e1x, e1y, e1z = v1.x_m - v0.x_m, v1.y_m - v0.y_m, v1.z_m - v0.z_m
    e2x, e2y, e2z = v2.x_m - v0.x_m, v2.y_m - v0.y_m, v2.z_m - v0.z_m
    px = dy * e2z - dz * e2y
    py = dz * e2x - dx * e2z
    pz = dx * e2y - dy * e2x
    det = e1x * px + e1y * py + e1z * pz
    if -1e-12 < det < 1e-12:
        return None
    inv_det = 1.0 / det
    tx, ty, tz = ox - v0.x_m, oy - v0.y_m, oz - v0.z_m
    u = (tx * px + ty * py + tz * pz) * inv_det
    if u < -1e-9 or u > 1.0 + 1e-9:
        return None
    qx = ty * e1z - tz * e1y
    qy = tz * e1x - tx * e1z
    qz = tx * e1y - ty * e1x
    v = (dx * qx + dy * qy + dz * qz) * inv_det
    if v < -1e-9 or (u + v) > 1.0 + 1e-9:
        return None
    t = (e2x * qx + e2y * qy + e2z * qz) * inv_det
    if t < t_min or t > t_max:
        return None
    return t


def cast_acoustic_ray(
    origin: Point3D,
    direction: Vector3D,
    bvh: BVHNode,
    meshes: Sequence[AcousticTriangleMesh],
    t_min: float = 1e-4,
    t_max: float = 1e9,
) -> Optional[MeshRayHit]:
    """Trace a ray against BVH triangles, returning closest MeshRayHit with normal facing incoming ray."""
    d = direction.normalized()
    ox, oy, oz = origin.x_m, origin.y_m, origin.z_m
    dx, dy, dz = d.dx_m, d.dy_m, d.dz_m
    inv_dx = (1.0 / dx) if abs(dx) > 1e-15 else 1e30
    inv_dy = (1.0 / dy) if abs(dy) > 1e-15 else 1e30
    inv_dz = (1.0 / dz) if abs(dz) > 1e-15 else 1e30

    best_t = t_max
    best_ref: Optional[Tuple[int, int]] = None
    stack: List[BVHNode] = [bvh]

    while stack:
        node = stack.pop()
        if not _intersect_aabb(ox, oy, oz, inv_dx, inv_dy, inv_dz, node.bbox, t_min, best_t):
            continue
        if node.tri_refs:
            for m_idx, t_idx in node.tri_refs:
                mesh = meshes[m_idx]
                i0, i1, i2 = mesh.triangles[t_idx]
                t = _intersect_tri(
                    ox,
                    oy,
                    oz,
                    dx,
                    dy,
                    dz,
                    mesh.vertices[i0],
                    mesh.vertices[i1],
                    mesh.vertices[i2],
                    t_min,
                    best_t,
                )
                if t is not None and t < best_t:
                    best_t = t
                    best_ref = (m_idx, t_idx)
        else:
            if node.left is not None:
                stack.append(node.left)
            if node.right is not None:
                stack.append(node.right)

    if best_ref is None:
        return None
    m_idx, t_idx = best_ref
    mesh = meshes[m_idx]
    nrm = mesh.face_normals[t_idx]
    if (nrm.dx_m * dx + nrm.dy_m * dy + nrm.dz_m * dz) > 0.0:
        nrm = Vector3D(-nrm.dx_m, -nrm.dy_m, -nrm.dz_m)
    hit_pt = Point3D(ox + best_t * dx, oy + best_t * dy, oz + best_t * dz)
    return MeshRayHit(
        distance_m=best_t,
        point=hit_pt,
        normal=nrm,
        mesh_index=m_idx,
        tri_index=t_idx,
        mesh_id=mesh.mesh_id,
    )
