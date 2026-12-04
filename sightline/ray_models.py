"""Pure-Python 3D ray-casting and visibility data models (Stage 2.2).

Rhino-independent immutable specifications for obstacle triangle meshes,
numerically justified ray tolerances, per-ray obstruction hits, and tiered
focal-point visibility grades strictly separated from Phase 1 C-values.
"""

from dataclasses import dataclass, field
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple

from sightline.geometry_models import BoundingBox3D, Point3D, _freeze_mapping
from sightline.models import ProvenanceTag


class FocalPriority(str, Enum):
    """Priority tier for scenario-aware focal-point evaluation."""

    PRIMARY = "PRIMARY"
    HIGH_BALL = "HIGH_BALL"
    SECONDARY = "SECONDARY"
    OPTIONAL = "OPTIONAL"


class ObstructionCategory(str, Enum):
    """Physical obstacle category for 3D sightline blocker attribution."""

    HEAD = "HEAD"
    TORSO = "TORSO"
    ROW_PLATFORM = "ROW_PLATFORM"
    AISLE_STEP = "AISLE_STEP"
    STAGE = "STAGE"
    VOMITORY_WALL = "VOMITORY_WALL"
    OVERHANG_SOFFIT = "OVERHANG_SOFFIT"
    BALCONY_RAILING = "BALCONY_RAILING"
    CUSTOM_OBSTRUCTION = "CUSTOM_OBSTRUCTION"


class VisibilityGrade(str, Enum):
    """3D sightline quality classification distinct from Phase 1 C-value pass/fail."""

    EXCELLENT = "EXCELLENT"
    GOOD = "GOOD"
    MARGINAL = "MARGINAL"
    OBSTRUCTED = "OBSTRUCTED"


def _is_finite_real(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _default_raycast_provenance() -> Dict[str, ProvenanceTag]:
    return {
        "intersect_eps_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "self_exclusion_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "target_exclusion_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "marginal_clearance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "good_clearance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
    }


@dataclass(frozen=True)
class TriangleMeshSpec:
    """Watertight indexed triangle mesh in meters for pure-Python ray casting."""

    element_id: str
    category: ObstructionCategory
    vertices: Tuple[Point3D, ...]
    triangles: Tuple[Tuple[int, int, int], ...]
    bbox: BoundingBox3D
    owner_seat_id: Optional[str] = None
    row_number: Optional[int] = None
    layer_name: str = "Sightline::08_Obstacles"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "vertices", tuple(self.vertices))
        object.__setattr__(self, "triangles", tuple(tuple(int(i) for i in tri) for tri in self.triangles))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class RayCastConfig:
    """Configurable ray-casting tolerances and visibility grading parameters.

    intersect_eps_m=1e-7 m is chosen for float64 arena coordinates (~10^2 m scale,
    ULP ~1.4e-14 m) after cross-product/barycentric transforms, separate from
    live RhinoCommon MeshRays parity tolerance (1e-3 m).

    marginal_clearance_m (0.010 m) and good_clearance_m (0.030 m) measure physical
    vertical clearance ABOVE the top of intersected/underpassed forward obstacle
    bounding boxes (e.g., head crown or curb top), or underneath overhead soffits,
    distinct from Phase 1 eye-level C-values.
    """

    intersect_eps_m: float = 1e-7
    self_exclusion_m: float = 0.05
    target_exclusion_m: float = 0.05
    marginal_clearance_m: float = 0.010
    good_clearance_m: float = 0.030
    include_row_platforms: bool = True
    include_aisle_steps: bool = True
    include_stage: bool = True
    include_torsos: bool = False
    include_vomitories: bool = True
    include_overhangs: bool = True
    focal_priorities: Mapping[str, FocalPriority] = field(default_factory=lambda: MappingProxyType({}))
    provenance: Mapping[str, ProvenanceTag] = field(default_factory=_default_raycast_provenance)

    def __post_init__(self) -> None:
        for name in (
            "intersect_eps_m",
            "self_exclusion_m",
            "target_exclusion_m",
            "marginal_clearance_m",
            "good_clearance_m",
        ):
            val = getattr(self, name)
            if not _is_finite_real(val):
                raise ValueError(f"{name} must be a finite real number.")
        if self.intersect_eps_m <= 0.0:
            raise ValueError("intersect_eps_m must be positive.")
        if self.self_exclusion_m < 0.0 or self.target_exclusion_m < 0.0:
            raise ValueError("self_exclusion_m and target_exclusion_m cannot be negative.")
        if self.marginal_clearance_m < 0.0 or self.good_clearance_m < self.marginal_clearance_m:
            raise ValueError("0 <= marginal_clearance_m <= good_clearance_m is required.")

        fp_frozen = MappingProxyType(dict(self.focal_priorities)) if self.focal_priorities else MappingProxyType({})
        object.__setattr__(self, "focal_priorities", fp_frozen)

        merged = _default_raycast_provenance()
        if self.provenance:
            merged.update(dict(self.provenance))
        object.__setattr__(self, "provenance", MappingProxyType(merged))


@dataclass(frozen=True)
class RayHit:
    """Closest triangle intersection along a 3D ray segment."""

    distance_m: float
    point: Point3D
    mesh_id: str
    category: ObstructionCategory
    owner_seat_id: Optional[str]
    row_number: Optional[int]
    triangle_index: int


@dataclass(frozen=True)
class SeatRayVisibilityResult:
    """3D visibility evaluation for one (seat_id, focal_point_id) ray."""

    element_id: str
    seat_id: str
    row_number: int
    focal_point_id: str
    focal_priority: FocalPriority
    origin_eye: Point3D
    target_focal: Point3D
    ray_length_m: float
    horizontal_angle_from_axis_deg: float
    vertical_angle_deg: float
    is_clear_3d: bool
    first_blocker_id: Optional[str]
    first_blocker_category: Optional[ObstructionCategory]
    hit_distance_m: Optional[float]
    hit_point: Optional[Point3D]
    min_vertical_clearance_m: Optional[float]
    grade: VisibilityGrade
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))


@dataclass(frozen=True)
class SeatVisibilitySummary:
    """Per-seat summary pairing 3D visibility with Phase 1 analytical metrics."""

    seat_id: str
    row_number: int
    bay_index: int
    bay_side: str
    is_primary_clear: bool
    is_all_clear: bool
    worst_grade: VisibilityGrade
    min_vertical_clearance_m: Optional[float]
    first_primary_blocker_id: Optional[str]
    first_primary_blocker_category: Optional[ObstructionCategory]
    analytical_c_prev_row_m: Optional[float]
    analytical_meets_target: Optional[bool]
    analytical_vs_3d_discrepancy: bool


@dataclass(frozen=True)
class SceneVisibilityReport:
    """Complete Stage 2.2 3D visibility analysis report for a SightlineScenePlan."""

    plan_id: str
    unit_system: str
    ray_config: RayCastConfig
    total_evaluated_seats: int
    total_rays: int
    clear_primary_count: int
    obstructed_primary_count: int
    failed_seat_ids: Tuple[str, ...]
    discrepancy_seat_ids: Tuple[str, ...]
    blocker_breakdown: Mapping[str, int]
    grade_breakdown: Mapping[str, int]
    ray_results: Tuple[SeatRayVisibilityResult, ...]
    seat_summaries: Tuple[SeatVisibilitySummary, ...]
    assumptions_disclaimer: Tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "failed_seat_ids", tuple(self.failed_seat_ids))
        object.__setattr__(self, "discrepancy_seat_ids", tuple(self.discrepancy_seat_ids))
        object.__setattr__(self, "blocker_breakdown", MappingProxyType(dict(self.blocker_breakdown)))
        object.__setattr__(self, "grade_breakdown", MappingProxyType(dict(self.grade_breakdown)))
        object.__setattr__(self, "ray_results", tuple(self.ray_results))
        object.__setattr__(self, "seat_summaries", tuple(self.seat_summaries))
        object.__setattr__(self, "assumptions_disclaimer", tuple(self.assumptions_disclaimer))
