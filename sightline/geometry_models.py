"""Pure-Python 3D geometry intermediate representation (IR) for sightline layouts.

Independent of RhinoCommon and Grasshopper. All linear coordinates use Meters.

Right-Handed Cartesian Coordinate Convention:
  - Origin (0.0, 0.0, 0.0): Center of stage front apron edge at global datum Z=0.
  - +X (Lateral): Stage right / plan right (+X) = audience left when seated facing
    the stage (-Y); stage left / plan left (-X) = audience right when facing -Y,
    symmetric around X=0 (bay_side uses PLAN_LEFT for X < 0 and PLAN_RIGHT for X > 0).
  - +Y (Longitudinal): Stage extends into -Y ([-stage_depth_m, 0.0]); seating rows
    advance into +Y (away from stage) at Y_eye = row.distance_from_aps_m.
  - +Z (Vertical): Global elevation above datum (stage top at stage_height_m,
    APS at params.aps_elevation_m, row n floor at floor_elevation_global_m).
"""

from dataclasses import dataclass, field
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple

from sightline.models import ProvenanceTag, SightlineStudyResult


COORDINATE_CONVENTION_SUMMARY: str = (
    "Meters, right-handed (X*Y=Z): Origin (0,0,0) at front stage apron center on datum Z=0; "
    "+Z = vertical up; +Y = away from stage (seating depth); "
    "+X = Stage Right / Plan Right / Audience Left facing -Y (bay_side='PLAN_RIGHT'); "
    "-X = Stage Left / Plan Left / Audience Right facing -Y (bay_side='PLAN_LEFT')."
)


def _freeze_mapping(raw: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    """Return an immutable MappingProxyType copy of metadata."""
    if not raw:
        return MappingProxyType({})
    return MappingProxyType(dict(raw))


@dataclass(frozen=True)
class Point3D:
    """Immutable 3D coordinate in meters."""

    x_m: float
    y_m: float
    z_m: float


@dataclass(frozen=True)
class Vector3D:
    """Immutable 3D displacement or unit direction vector."""

    dx_m: float
    dy_m: float
    dz_m: float


@dataclass(frozen=True)
class BoundingBox3D:
    """Immutable axis-aligned 3D bounding box in meters."""

    min_pt: Point3D
    max_pt: Point3D

    @property
    def is_valid(self) -> bool:
        """Return True if all coordinates are finite and min <= max on each axis."""
        coords = (
            self.min_pt.x_m,
            self.min_pt.y_m,
            self.min_pt.z_m,
            self.max_pt.x_m,
            self.max_pt.y_m,
            self.max_pt.z_m,
        )
        if not all(math.isfinite(c) for c in coords):
            return False
        return (
            self.min_pt.x_m <= self.max_pt.x_m
            and self.min_pt.y_m <= self.max_pt.y_m
            and self.min_pt.z_m <= self.max_pt.z_m
        )

    @property
    def size_x_m(self) -> float:
        """Box extent along X in meters."""
        return self.max_pt.x_m - self.min_pt.x_m

    @property
    def size_y_m(self) -> float:
        """Box extent along Y in meters."""
        return self.max_pt.y_m - self.min_pt.y_m

    @property
    def size_z_m(self) -> float:
        """Box extent along Z in meters."""
        return self.max_pt.z_m - self.min_pt.z_m

    def overlaps(self, other: "BoundingBox3D", tol_m: float = 1e-6) -> bool:
        """Return True only when interiors overlap strictly beyond tol_m on all 3 axes."""
        if not (self.is_valid and other.is_valid):
            return False
        ox = min(self.max_pt.x_m, other.max_pt.x_m) - max(self.min_pt.x_m, other.min_pt.x_m)
        oy = min(self.max_pt.y_m, other.max_pt.y_m) - max(self.min_pt.y_m, other.min_pt.y_m)
        oz = min(self.max_pt.z_m, other.max_pt.z_m) - max(self.min_pt.z_m, other.min_pt.z_m)
        return (ox > tol_m) and (oy > tol_m) and (oz > tol_m)


@dataclass(frozen=True)
class Frame3D:
    """Right-handed orthonormal local coordinate frame in meters."""

    origin: Point3D
    x_axis: Vector3D
    y_axis: Vector3D
    z_axis: Vector3D = Vector3D(0.0, 0.0, 1.0)

    def is_orthonormal(self, tol: float = 1e-6) -> bool:
        """Verify unit axis lengths, mutual orthogonality, and right-handed orientation."""
        vals = (
            self.origin.x_m, self.origin.y_m, self.origin.z_m,
            self.x_axis.dx_m, self.x_axis.dy_m, self.x_axis.dz_m,
            self.y_axis.dx_m, self.y_axis.dy_m, self.y_axis.dz_m,
            self.z_axis.dx_m, self.z_axis.dy_m, self.z_axis.dz_m,
        )
        if not all(math.isfinite(v) for v in vals):
            return False

        def _dot(a: Vector3D, b: Vector3D) -> float:
            return a.dx_m * b.dx_m + a.dy_m * b.dy_m + a.dz_m * b.dz_m

        nx = math.sqrt(_dot(self.x_axis, self.x_axis))
        ny = math.sqrt(_dot(self.y_axis, self.y_axis))
        nz = math.sqrt(_dot(self.z_axis, self.z_axis))
        if abs(nx - 1.0) > tol or abs(ny - 1.0) > tol or abs(nz - 1.0) > tol:
            return False
        if (
            abs(_dot(self.x_axis, self.y_axis)) > tol
            or abs(_dot(self.y_axis, self.z_axis)) > tol
            or abs(_dot(self.x_axis, self.z_axis)) > tol
        ):
            return False
        cx = self.x_axis.dy_m * self.y_axis.dz_m - self.x_axis.dz_m * self.y_axis.dy_m
        cy = self.x_axis.dz_m * self.y_axis.dx_m - self.x_axis.dx_m * self.y_axis.dz_m
        cz = self.x_axis.dx_m * self.y_axis.dy_m - self.x_axis.dy_m * self.y_axis.dx_m
        handed = cx * self.z_axis.dx_m + cy * self.z_axis.dy_m + cz * self.z_axis.dz_m
        return handed > (1.0 - tol)

    def local_to_world(self, lx: float, ly: float, lz: float) -> Point3D:
        """Transform local coordinates (lx, ly, lz) into world Point3D."""
        return Point3D(
            self.origin.x_m + lx * self.x_axis.dx_m + ly * self.y_axis.dx_m + lz * self.z_axis.dx_m,
            self.origin.y_m + lx * self.x_axis.dy_m + ly * self.y_axis.dy_m + lz * self.z_axis.dy_m,
            self.origin.z_m + lx * self.x_axis.dz_m + ly * self.y_axis.dz_m + lz * self.z_axis.dz_m,
        )


@dataclass(frozen=True)
class OrientedBox3D:
    """Right-handed oriented 3D box specified by center, orthonormal Frame3D, and sizes."""

    center: Point3D
    frame: Frame3D
    size_x_m: float
    size_y_m: float
    size_z_m: float

    @property
    def is_valid(self) -> bool:
        """Return True iff frame is orthonormal and box dimensions are positive and finite."""
        return (
            self.frame.is_orthonormal()
            and all(math.isfinite(v) and v > 0.0 for v in (self.size_x_m, self.size_y_m, self.size_z_m))
        )

    def corners_8(self) -> Tuple[Point3D, ...]:
        """Return 8 corners ordered consistently with _BOX_TRIANGLES (bottom CCW, then top CCW)."""
        hx = 0.5 * self.size_x_m
        hy = 0.5 * self.size_y_m
        hz = 0.5 * self.size_z_m
        local_frame = Frame3D(
            origin=self.center,
            x_axis=self.frame.x_axis,
            y_axis=self.frame.y_axis,
            z_axis=self.frame.z_axis,
        )
        return (
            local_frame.local_to_world(-hx, -hy, -hz),
            local_frame.local_to_world(+hx, -hy, -hz),
            local_frame.local_to_world(+hx, +hy, -hz),
            local_frame.local_to_world(-hx, +hy, -hz),
            local_frame.local_to_world(-hx, -hy, +hz),
            local_frame.local_to_world(+hx, -hy, +hz),
            local_frame.local_to_world(+hx, +hy, +hz),
            local_frame.local_to_world(-hx, +hy, +hz),
        )

    def xy_corners(self) -> Tuple[Tuple[float, float], ...]:
        """Return bottom-plane 4 XY footprint vertices."""
        pts = self.corners_8()
        return tuple((pt.x_m, pt.y_m) for pt in pts[:4])

    def to_aabb(self) -> BoundingBox3D:
        """Return tight world axis-aligned BoundingBox3D enclosing all 8 oriented corners."""
        pts = self.corners_8()
        return BoundingBox3D(
            min_pt=Point3D(
                min(p.x_m for p in pts),
                min(p.y_m for p in pts),
                min(p.z_m for p in pts),
            ),
            max_pt=Point3D(
                max(p.x_m for p in pts),
                max(p.y_m for p in pts),
                max(p.z_m for p in pts),
            ),
        )


@dataclass(frozen=True)
class ExtrudedPolygonSpec:
    """Vertical extrusion of a closed 2D polygon footprint between z_min_m and z_max_m."""

    footprint_xy: Tuple[Tuple[float, float], ...]
    z_min_m: float
    z_max_m: float
    quad_strip_n: int = 0

    def __post_init__(self) -> None:
        pts = tuple((float(p[0]), float(p[1])) for p in self.footprint_xy)
        object.__setattr__(self, "footprint_xy", pts)

    @property
    def is_valid(self) -> bool:
        """Return True iff polygon has >=3 finite vertices and z_max_m > z_min_m."""
        if len(self.footprint_xy) < 3:
            return False
        if not (math.isfinite(self.z_min_m) and math.isfinite(self.z_max_m) and self.z_max_m > self.z_min_m):
            return False
        for x, y in self.footprint_xy:
            if not (math.isfinite(x) and math.isfinite(y)):
                return False
        if self.quad_strip_n != 0 and (self.quad_strip_n < 2 or len(self.footprint_xy) != 2 * self.quad_strip_n):
            return False
        return True

    def to_aabb(self) -> BoundingBox3D:
        """Return tight axis-aligned BoundingBox3D enclosing the extruded prism."""
        xs = [p[0] for p in self.footprint_xy]
        ys = [p[1] for p in self.footprint_xy]
        return BoundingBox3D(
            min_pt=Point3D(min(xs), min(ys), self.z_min_m),
            max_pt=Point3D(max(xs), max(ys), self.z_max_m),
        )


class ValidationSeverity(str, Enum):
    """Severity level for geometric scene validation."""

    ERROR = "ERROR"
    WARNING = "WARNING"


class ValidationCategory(str, Enum):
    """Distinct geometry error taxonomy (strictly separated from sightline pass/fail)."""

    INVALID_DIMENSION = "INVALID_DIMENSION"
    ROW_ORDER_ERROR = "ROW_ORDER_ERROR"
    SEAT_OVERLAP = "SEAT_OVERLAP"
    AISLE_ENCROACHMENT = "AISLE_ENCROACHMENT"
    INFEASIBLE_STAIR = "INFEASIBLE_STAIR"
    STAIR_OVERLAP = "STAIR_OVERLAP"
    STAIR_PLATFORM_OVERLAP = "STAIR_PLATFORM_OVERLAP"
    PLATFORM_CONTAINMENT_ERROR = "PLATFORM_CONTAINMENT_ERROR"
    REFERENCE_INTEGRITY_ERROR = "REFERENCE_INTEGRITY_ERROR"
    DUPLICATE_ID = "DUPLICATE_ID"
    CAPACITY_MISMATCH = "CAPACITY_MISMATCH"
    EGRESS_VIOLATION = "EGRESS_VIOLATION"
    OVERHANG_CLASH = "OVERHANG_CLASH"


@dataclass(frozen=True)
class GeometryValidationIssue:
    """Single geometric defect detected in a SightlineScenePlan."""

    severity: ValidationSeverity
    category: ValidationCategory
    element_id: str
    message: str


def _default_layout_provenance_map() -> Dict[str, ProvenanceTag]:
    """Return provenance classifications for layout & obstacle proxy defaults."""
    return {
        "seats_per_bay": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "num_bays": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "aisle_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_height_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_pan_height_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_rear_clearance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "eye_offset_from_row_back_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "platform_slab_thickness_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stage_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stage_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "head_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "shoulder_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "torso_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stagger_trim_outer_seat": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "abs_tol_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
    }


@dataclass(frozen=True)
class SeatingLayoutConfig:
    """Configurable 3D layout assumptions for straight seating sections.

    All architectural clearance and anthropometric proxy defaults are tagged
    UNVERIFIED_DESIGN_ASSUMPTION unless overridden with verified project codes.
    """

    seats_per_bay: int = 4
    num_bays: int = 2
    aisle_width_m: float = 1.20
    seat_depth_m: float = 0.50
    seat_height_m: float = 0.85
    seat_pan_height_m: float = 0.45
    seat_rear_clearance_m: float = 0.05
    eye_offset_from_row_back_m: float = 0.25
    platform_slab_thickness_m: float = 0.20
    stage_depth_m: float = 4.00
    stage_width_m: Optional[float] = None
    head_depth_m: float = 0.20
    include_torso_obstacles: bool = False
    shoulder_width_m: float = 0.44
    torso_depth_m: float = 0.24
    stagger_trim_outer_seat: bool = False
    selected_seat_ids: Optional[Tuple[str, ...]] = None
    abs_tol_m: float = 1e-3
    provenance: Mapping[str, ProvenanceTag] = field(default_factory=_default_layout_provenance_map)

    def __post_init__(self) -> None:
        merged = _default_layout_provenance_map()
        if self.provenance:
            merged.update(dict(self.provenance))
        object.__setattr__(self, "provenance", MappingProxyType(merged))
        if self.selected_seat_ids is not None:
            object.__setattr__(self, "selected_seat_ids", tuple(self.selected_seat_ids))


@dataclass(frozen=True)
class StageSpec:
    """3D specification for the stage platform."""

    element_id: str
    bbox: BoundingBox3D
    apron_center: Point3D
    width_m: float
    depth_m: float
    height_m: float
    prism: Optional[ExtrudedPolygonSpec] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::01_Stage"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class FocalPointSpec:
    """Named 3D focal point (APS) specification."""

    element_id: str
    label: str
    point: Point3D
    layer_name: str = "Sightline::02_FocalPoints"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class RowPlatformSpec:
    """Analytical stepped seating-bay platform solid for one row and bay.

    Represents geometric seating-tier deck solids separated from the dedicated
    aisle/stair channel; this is an analytical IR boundary, not a structural
    requirement for disconnected reinforced-concrete framing.
    """

    element_id: str
    row_number: int
    y_front_m: float
    y_back_m: float
    floor_z_m: float
    slab_thickness_m: float
    row_elevation_rise_m: float
    bbox: BoundingBox3D
    bay_index: int = 1
    bay_side: str = "PLAN_RIGHT"
    prism: Optional[ExtrudedPolygonSpec] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::03_RowPlatforms"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class AisleStepSpec:
    """Single walkable aisle stair tread/riser block bridging row decks."""

    element_id: str
    aisle_id: str
    row_number: int
    step_index: int
    is_intermediate: bool
    riser_m: float
    going_m: float
    bbox: BoundingBox3D
    prism: Optional[ExtrudedPolygonSpec] = None
    oriented_box: Optional[OrientedBox3D] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::04_AisleStairs"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class AisleLandingSpec:
    """Walkable aisle floor landing slab (e.g., Row 1 entry or flat transitions)."""

    element_id: str
    aisle_id: str
    row_number: int
    floor_z_m: float
    slab_thickness_m: float
    bbox: BoundingBox3D
    prism: Optional[ExtrudedPolygonSpec] = None
    oriented_box: Optional[OrientedBox3D] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::04_AisleStairs"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class AisleSpec:
    """3D specification for an access aisle and its walkable step blocks."""

    element_id: str
    x_min_m: float
    x_max_m: float
    width_m: float
    y_start_m: float
    y_end_m: float
    steps: Tuple[AisleStepSpec, ...]
    landings: Tuple[AisleLandingSpec, ...] = ()
    center_angle_deg: Optional[float] = None
    frame: Optional[Frame3D] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::04_AisleStairs"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "steps", tuple(self.steps))
        object.__setattr__(self, "landings", tuple(self.landings))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class HeadObstacleSpec:
    """Configurable anthropometric head (and optional torso) proxy for ray tests.

    Represents a simplified geometric approximation, NOT validated human anthropometry.
    """

    element_id: str
    seat_id: str
    row_number: int
    center: Point3D
    width_m: float
    depth_m: float
    height_m: float
    crown_z_m: float
    bbox: BoundingBox3D
    torso_bbox: Optional[BoundingBox3D] = None
    oriented_box: Optional[OrientedBox3D] = None
    torso_oriented_box: Optional[OrientedBox3D] = None
    provenance: ProvenanceTag = ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION
    layer_name: str = "Sightline::06_HeadObstacles"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class SeatInstance:
    """Traceable seat position, bounding box, eye point, and head proxy."""

    element_id: str
    seat_id: str
    row_number: int
    bay_index: int
    bay_side: str
    seat_index_in_bay: int
    stagger_offset_m: float
    seat_center: Point3D
    eye_point: Point3D
    seat_bbox: BoundingBox3D
    head_obstacle: HeadObstacleSpec
    analytical_c_prev_row_m: Optional[float]
    analytical_c_two_rows_ahead_m: Optional[float]
    frame: Optional[Frame3D] = None
    seat_oriented_box: Optional[OrientedBox3D] = None
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::05_Seats"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class SightlineRaySpec:
    """3D sightline ray specification (prior to Stage 2.2 ray-obstruction evaluation)."""

    element_id: str
    seat_id: str
    row_number: int
    focal_point_id: str
    origin_eye: Point3D
    target_focal: Point3D
    length_m: float
    horizontal_angle_from_axis_deg: float
    vertical_angle_deg: float
    layer_name: str = "Sightline::07_SightlineRays"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class OmittedSeatRecord:
    """Explicit record of a requested seat slot omitted by an authorized layout policy."""

    seat_id: str
    row_number: int
    bay_index: int
    bay_side: str
    seat_index_in_bay: int
    reason: str
    policy_flag: str
    nominal_x_center_m: float
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


def _is_strict_int(val: Any) -> bool:
    """Return True only when val is an int and not a bool."""
    return isinstance(val, int) and not isinstance(val, bool)


@dataclass(frozen=True)
class CapacitySummary:
    """Explicit seat capacity accounting enforcing requested == built + omitted."""

    requested_seats: int
    built_seats: int
    omitted_seats: int
    omission_breakdown: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        frozen = MappingProxyType(dict(self.omission_breakdown)) if self.omission_breakdown else MappingProxyType({})
        object.__setattr__(self, "omission_breakdown", frozen)

    @property
    def is_accounting_balanced(self) -> bool:
        """Return True iff counts are strict non-negative ints and requested == built + omitted."""
        if not (
            _is_strict_int(self.requested_seats)
            and _is_strict_int(self.built_seats)
            and _is_strict_int(self.omitted_seats)
        ):
            return False
        if self.requested_seats < 0 or self.built_seats < 0 or self.omitted_seats < 0:
            return False
        for k, v in self.omission_breakdown.items():
            if not isinstance(k, str) or not k.strip() or not _is_strict_int(v) or v < 0:
                return False
        return (
            self.requested_seats == (self.built_seats + self.omitted_seats)
            and sum(self.omission_breakdown.values()) == self.omitted_seats
        )

    @classmethod
    def from_scene_data(
        cls,
        requested_seats: int,
        seats: Tuple[SeatInstance, ...],
        omitted_seats: Tuple[OmittedSeatRecord, ...],
    ) -> "CapacitySummary":
        """Construct an authoritative CapacitySummary directly from built and omitted collections."""
        breakdown: Dict[str, int] = {}
        for rec in omitted_seats:
            breakdown[rec.policy_flag] = breakdown.get(rec.policy_flag, 0) + 1
        return cls(
            requested_seats=requested_seats,
            built_seats=len(seats),
            omitted_seats=len(omitted_seats),
            omission_breakdown=breakdown,
        )


@dataclass(frozen=True)
class VomitorySpec:
    """Walkable vomitory portal carved through a seating tier with cheek walls and floor ramp."""

    element_id: str
    aisle_id: str
    start_row: int
    end_row: int
    opening_width_m: float
    opening_height_m: float
    left_cheek_obox: OrientedBox3D
    right_cheek_obox: OrientedBox3D
    floor_ramp_obox: OrientedBox3D
    bbox: BoundingBox3D
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::09_Vomitories"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class OverhangSoffitSpec:
    """Upper-tier structural cantilever soffit, fascia, and balcony front railing envelope."""

    element_id: str
    upper_tier_id: str
    upper_tier_index: int
    soffit_prism: ExtrudedPolygonSpec
    fascia_prism: Optional[ExtrudedPolygonSpec]
    railing_prism: Optional[ExtrudedPolygonSpec]
    min_soffit_z_m: float
    overhang_depth_m: float
    bbox: BoundingBox3D
    layer_name: str = "Sightline::10_OverhangSoffits"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class WheelchairBaySpec:
    """Accessible wheelchair bay + companion seat deck (super-riser or front-of-tier)."""

    element_id: str
    row_number: int
    bay_index: int
    deck_obox: OrientedBox3D
    companion_seat_center: Point3D
    wheelchair_eye_point: Point3D
    super_riser_height_m: float
    deck_width_m: float
    deck_depth_m: float
    bbox: BoundingBox3D
    tier_id: str = "TIER_01"
    tier_index: int = 1
    layer_name: str = "Sightline::11_WheelchairBays"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class SightlineScenePlan:
    """Complete Rhino-independent 3D scene IR generated from Phase 1 analysis."""

    plan_id: str
    unit_system: str
    coordinate_convention: str
    layout_config: SeatingLayoutConfig
    study_result: SightlineStudyResult
    stage: StageSpec
    focal_points: Tuple[FocalPointSpec, ...]
    row_platforms: Tuple[RowPlatformSpec, ...]
    aisles: Tuple[AisleSpec, ...]
    seats: Tuple[SeatInstance, ...]
    rays: Tuple[SightlineRaySpec, ...]
    geometry_issues: Tuple[GeometryValidationIssue, ...]
    analytical_sightline_warnings: Tuple[str, ...]
    is_geometry_valid: bool
    assumptions_disclaimer: Tuple[str, ...]
    omitted_seats: Tuple[OmittedSeatRecord, ...] = ()
    capacity_summary: CapacitySummary = field(default_factory=lambda: CapacitySummary(0, 0, 0))
    layout_topology: str = "straight"
    tier_id: str = "TIER_01"
    tier_index: int = 1
    vomitories: Tuple[VomitorySpec, ...] = ()
    overhang_soffits: Tuple[OverhangSoffitSpec, ...] = ()
    wheelchair_bays: Tuple[WheelchairBaySpec, ...] = ()
    sector_id: str = "SECTOR_01"

    def __post_init__(self) -> None:
        object.__setattr__(self, "omitted_seats", tuple(self.omitted_seats))
        object.__setattr__(self, "vomitories", tuple(self.vomitories))
        object.__setattr__(self, "overhang_soffits", tuple(self.overhang_soffits))
        object.__setattr__(self, "wheelchair_bays", tuple(self.wheelchair_bays))
