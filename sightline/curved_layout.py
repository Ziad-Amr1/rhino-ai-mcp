"""Pure-Python deterministic curved/radial seating layout generator and validator.

Integrates parametric Grasshopper-style concentric curved seating arcs,
tangent Frame3D seat orientation, multi-aisle parallel-sided radial corridors,
rectangular envelope clipping with full CapacitySummary accounting, and
future-ready tier metadata into the Arena Sightline IR.
"""

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sightline.formulas import solve_isocidomal_profile
from sightline.geometry_models import (
    COORDINATE_CONVENTION_SUMMARY,
    AisleLandingSpec,
    AisleSpec,
    AisleStepSpec,
    BoundingBox3D,
    CapacitySummary,
    ExtrudedPolygonSpec,
    FocalPointSpec,
    Frame3D,
    GeometryValidationIssue,
    HeadObstacleSpec,
    OmittedSeatRecord,
    OrientedBox3D,
    Point3D,
    RowPlatformSpec,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    StageSpec,
    ValidationCategory,
    ValidationSeverity,
    Vector3D,
    VomitorySpec,
)
from sightline.models import ProvenanceTag, SightlineParameters, SightlineStudyResult

_TOL = 1e-9

_CURVED_ASSUMPTIONS_DISCLAIMER: Tuple[str, ...] = (
    "Stage 2.1 curved/radial geometry generates Rhino-independent 3D IR prisms and oriented boxes.",
    "Concentric curved bay platforms and parallel-sided radial aisle corridors form an analytical IR boundary, not a structural framing prescription.",
    "Head/torso obstacle dimensions, arc clearances, and egress defaults are configurable unverified assumptions unless matched to project codes.",
    "Future-ready tier_id/tier_index metadata labels a single tier ('TIER_01'); multi-tier overhang sightlines require explicit upper-tier geometry.",
)


def _is_strict_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_real(val: object) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _default_curved_provenance_map() -> Dict[str, ProvenanceTag]:
    return {
        "arc_sweep_deg": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "center_y_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "max_seats_between_aisles": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "aisle_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "min_aisle_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_height_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_pan_height_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_rear_clearance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "eye_offset_from_row_back_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "platform_slab_thickness_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stage_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "head_depth_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stagger_trim_outer_seat": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
    }


@dataclass(frozen=True)
class VomitoryConfig:
    """Configuration for one vomitory portal carved along an existing radial aisle."""

    aisle_index: int = 1
    start_row: int = 3
    end_row: int = 5
    opening_width_m: float = 2.40
    opening_height_m: float = 2.40
    cheek_wall_thickness_m: float = 0.25
    cheek_wall_height_m: float = 1.15


@dataclass(frozen=True)
class CurvedLayoutConfig:
    """Configurable 3D layout assumptions for concentric curved/radial seating sections."""

    arc_sweep_deg: float = 90.0
    center_y_m: float = 0.0
    num_aisles: Optional[int] = None
    max_seats_between_aisles: int = 14
    aisle_width_m: float = 1.20
    min_aisle_width_m: float = 1.10
    envelope_half_width_m: Optional[float] = None
    envelope_y_max_m: Optional[float] = None
    seat_depth_m: float = 0.50
    seat_height_m: float = 0.85
    seat_pan_height_m: float = 0.45
    seat_rear_clearance_m: float = 0.05
    eye_offset_from_row_back_m: float = 0.25
    platform_slab_thickness_m: float = 0.20
    stage_depth_m: float = 4.00
    stage_width_m: Optional[float] = None
    curved_stage_apron: bool = True
    head_depth_m: float = 0.20
    include_torso_obstacles: bool = False
    shoulder_width_m: float = 0.44
    torso_depth_m: float = 0.24
    stagger_trim_outer_seat: bool = False
    selected_seat_ids: Optional[Tuple[str, ...]] = None
    abs_tol_m: float = 1e-3
    arc_subdivisions_per_bay: int = 8
    tier_id: str = "TIER_01"
    tier_index: int = 1
    vomitories: Tuple[VomitoryConfig, ...] = ()
    provenance: Dict[str, ProvenanceTag] = field(default_factory=_default_curved_provenance_map)

    def __post_init__(self) -> None:
        merged = _default_curved_provenance_map()
        if self.provenance:
            merged.update(dict(self.provenance))
        object.__setattr__(self, "provenance", MappingProxyType(merged))
        object.__setattr__(self, "vomitories", tuple(self.vomitories))
        if self.selected_seat_ids is not None:
            object.__setattr__(self, "selected_seat_ids", tuple(self.selected_seat_ids))


def _row_tread_for_index(study: SightlineStudyResult, idx: int) -> float:
    rows = study.rows
    if idx >= 1:
        return rows[idx].distance_from_aps_m - rows[idx - 1].distance_from_aps_m
    if len(rows) >= 2:
        return rows[1].distance_from_aps_m - rows[0].distance_from_aps_m
    return study.parameters.row_tread_m


def _polar_point_xy(center_y_m: float, radius_m: float, theta_rad: float) -> Tuple[float, float]:
    """Convert polar (radius, azimuth from +Y toward +X) to world XY."""
    return (radius_m * math.sin(theta_rad), center_y_m + radius_m * math.cos(theta_rad))


def _radial_frame(origin: Point3D, theta_rad: float) -> Frame3D:
    """Build orthonormal Frame3D with +X tangent-right, +Y radial-outward, +Z up."""
    c = math.cos(theta_rad)
    s = math.sin(theta_rad)
    return Frame3D(
        origin=origin,
        x_axis=Vector3D(c, -s, 0.0),
        y_axis=Vector3D(s, c, 0.0),
        z_axis=Vector3D(0.0, 0.0, 1.0),
    )


def _convex_polys_overlap_2d(
    poly_a: Sequence[Tuple[float, float]],
    poly_b: Sequence[Tuple[float, float]],
    tol_m: float = 1e-6,
) -> bool:
    """Return True iff two convex 2D polygons have strictly positive overlap beyond tol_m (SAT)."""
    for poly in (poly_a, poly_b):
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            ex = x1 - x0
            ey = y1 - y0
            length = math.hypot(ex, ey)
            if length <= 1e-12:
                continue
            nx = -ey / length
            ny = ex / length
            projs_a = [px * nx + py * ny for px, py in poly_a]
            projs_b = [px * nx + py * ny for px, py in poly_b]
            overlap = min(max(projs_a), max(projs_b)) - max(min(projs_a), min(projs_b))
            if overlap <= tol_m:
                return False
    return True


def _obb_overlaps_3d(a: OrientedBox3D, b: OrientedBox3D, tol_m: float = 1e-6) -> bool:
    """Return True iff two vertical-axis OrientedBox3D solids overlap beyond tol_m in X/Y and Z."""
    az0 = a.center.z_m - 0.5 * a.size_z_m
    az1 = a.center.z_m + 0.5 * a.size_z_m
    bz0 = b.center.z_m - 0.5 * b.size_z_m
    bz1 = b.center.z_m + 0.5 * b.size_z_m
    if (min(az1, bz1) - max(az0, bz0)) <= tol_m:
        return False
    return _convex_polys_overlap_2d(a.xy_corners(), b.xy_corners(), tol_m=tol_m)


def _extruded_quad_strip_overlaps_obb_3d(
    prism: ExtrudedPolygonSpec,
    obox: OrientedBox3D,
    tol_m: float = 1e-6,
) -> bool:
    """Exact 3D intersection check between a vertical quad-strip prism and vertical OBB."""
    oz0 = obox.center.z_m - 0.5 * obox.size_z_m
    oz1 = obox.center.z_m + 0.5 * obox.size_z_m
    if (min(prism.z_max_m, oz1) - max(prism.z_min_m, oz0)) <= tol_m:
        return False
    obb_xy = obox.xy_corners()
    k = prism.quad_strip_n
    pts = prism.footprint_xy
    if k >= 2 and len(pts) == 2 * k:
        for i in range(k - 1):
            quad = (pts[i], pts[i + 1], pts[2 * k - 1 - (i + 1)], pts[2 * k - 1 - i])
            if _convex_polys_overlap_2d(quad, obb_xy, tol_m=tol_m):
                return True
        return False
    return _convex_polys_overlap_2d(pts, obb_xy, tol_m=tol_m)


def _seat_clipped_by_envelope(
    seat_obox: OrientedBox3D,
    config: CurvedLayoutConfig,
) -> Optional[str]:
    """Return descriptive reason if any corner of seat_obox falls outside rectangular hall envelope."""
    corners = seat_obox.xy_corners()
    if config.envelope_half_width_m is not None:
        max_x = max(abs(x) for x, _ in corners)
        if max_x > config.envelope_half_width_m + config.abs_tol_m:
            return (
                f"Curved row wing extends beyond lateral hall envelope half-width "
                f"({max_x:.3f} m > {config.envelope_half_width_m:.3f} m)."
            )
    if config.envelope_y_max_m is not None:
        max_y = max(y for _, y in corners)
        if max_y > config.envelope_y_max_m + config.abs_tol_m:
            return (
                f"Curved seat extends beyond rear hall envelope y_max "
                f"({max_y:.3f} m > {config.envelope_y_max_m:.3f} m)."
            )
    return None


def _compute_bay_seat_angles(
    theta_left_rad: float,
    theta_right_rad: float,
    has_left_aisle: bool,
    has_right_aisle: bool,
    row_number: int,
    r_seat_center: float,
    r_seat_min: float,
    seat_width_m: float,
    seat_depth_m: float,
    aisle_half_width_m: float,
    aisle_angles_rad: Sequence[float],
    left_aisle_idx: Optional[int],
    right_aisle_idx: Optional[int],
    staggered: bool,
    stagger_trim_outer_seat: bool,
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float, float]]]:
    """Compute non-overlapping tangential seat centers inside one bay for a given row.

    Returns:
      - placed: list of (seat_index_in_bay, theta_rad)
      - trimmed: list of (seat_index_in_bay, theta_rad, stagger_offset_m)
    """
    span = theta_right_rad - theta_left_rad
    if span <= 1e-6 or r_seat_min <= 0.5 * aisle_half_width_m:
        return [], []

    # Exact minimum angular pitch so inner seat front corners never collide.
    dtheta = 2.0 * math.atan2(0.5 * seat_width_m, r_seat_min) + 1e-5

    # Exact half-width angle required at r_seat_min so rotated seat corners do not enter parallel aisle.
    # For a seat at offset delta from aisle center, minimum corner distance to aisle centerline
    # occurs around inner corner: r_seat_center * sin(delta) - half_seat_w*cos(delta) - half_seat_d*sin(delta).
    # Solving r_seat_min * sin(delta_pad) >= aisle_half_width + half_seat_w gives safe center bound.
    half_seat_rad = math.atan2(0.5 * seat_width_m, r_seat_min) + 1e-5
    if (aisle_half_width_m + 0.5 * seat_width_m) >= r_seat_min * 0.999:
        return [], []

    # Account for outer seat corners staying clear of parallel aisle sides:
    # seat center at theta_center with local (-hw, +-hd) corners must keep x_local_to_aisle >= aisle_half_width_m.
    def _clears_aisle(theta_c: float, aisle_idx: Optional[int], sign: int) -> bool:
        if aisle_idx is None:
            return True
        alpha = aisle_angles_rad[aisle_idx]
        ux_t = math.cos(alpha)
        uy_t = -math.sin(alpha)
        c_t = math.cos(theta_c)
        s_t = math.sin(theta_c)
        cx = r_seat_center * s_t
        cy_rel = r_seat_center * c_t
        hw = 0.5 * seat_width_m
        hd = 0.5 * seat_depth_m
        for lx in (-hw, +hw):
            for ly in (-hd, +hd):
                px = cx + lx * c_t + ly * s_t
                py_rel = cy_rel + lx * (-s_t) + ly * c_t
                perp = px * ux_t + py_rel * uy_t
                if sign > 0 and perp < aisle_half_width_m - 1e-6:
                    return False
                if sign < 0 and perp > -aisle_half_width_m + 1e-6:
                    return False
        return True

    theta_c_min = theta_left_rad + half_seat_rad
    theta_c_max = theta_right_rad - half_seat_rad
    # Tighten slightly until both aisle corners clear parallel aisle edges cleanly
    while left_aisle_idx is not None and theta_c_min < theta_c_max and not _clears_aisle(theta_c_min, left_aisle_idx, +1):
        theta_c_min += 0.0005
    while right_aisle_idx is not None and theta_c_max > theta_c_min and not _clears_aisle(theta_c_max, right_aisle_idx, -1):
        theta_c_max -= 0.0005

    usable = theta_c_max - theta_c_min
    if usable < -1e-6:
        return [], []

    max_count = 1 + int(math.floor((usable + 1e-9) / dtheta))
    if max_count < 1:
        return [], []

    is_even = (row_number % 2 == 0)
    bounded_both = has_left_aisle and has_right_aisle
    placed: List[Tuple[int, float]] = []
    trimmed: List[Tuple[int, float, float]] = []

    if not staggered or max_count == 1:
        used_span = (max_count - 1) * dtheta
        start = 0.5 * (theta_c_min + theta_c_max) - 0.5 * used_span
        for s in range(1, max_count + 1):
            placed.append((s, start + (s - 1) * dtheta))
        return placed, trimmed

    if stagger_trim_outer_seat:
        used_span = (max_count - 1) * dtheta
        start = 0.5 * (theta_c_min + theta_c_max) - 0.5 * used_span
        shift = (0.5 * dtheta) if is_even else 0.0
        for s in range(1, max_count + 1):
            tc = start + (s - 1) * dtheta + shift
            if tc <= theta_c_max + 1e-9 and _clears_aisle(tc, left_aisle_idx, +1) and _clears_aisle(tc, right_aisle_idx, -1):
                placed.append((s, tc))
            else:
                trimmed.append((s, tc, 0.5 * r_seat_center * dtheta))
        return placed, trimmed

    # Preserve requested capacity cleanly across both interior & outer bays when stagger_trim_outer_seat=False:
    # - Interior bay (bounded on both sides by aisles): reserve 0.5 * dtheta inside [theta_c_min, theta_c_max]
    #   so odd (-0.25) and even (+0.25) rows both achieve exact half-seat stagger inside fixed aisles.
    # - Outer left bay (no left aisle): even row shifts -0.5 * dtheta outward (away from right aisle).
    # - Outer right bay (no right aisle): even row shifts +0.5 * dtheta outward (away from left aisle).
    if bounded_both and usable >= 0.5 * dtheta:
        stag_count = 1 + int(math.floor((usable - 0.5 * dtheta + 1e-9) / dtheta))
        stag_span = (stag_count - 1) * dtheta
        bay_mid = 0.5 * (theta_c_min + theta_c_max)
        shift = (0.25 * dtheta) if is_even else (-0.25 * dtheta)
        start = bay_mid - 0.5 * stag_span + shift
    elif not has_left_aisle and has_right_aisle:
        stag_count = max_count
        used_span = (stag_count - 1) * dtheta
        shift = (-0.5 * dtheta) if is_even else 0.0
        # Anchor near the right aisle edge cleanly so odd starts right-justified within [theta_c_min, theta_c_max]
        start = theta_c_max - used_span + shift
    elif has_left_aisle and not has_right_aisle:
        stag_count = max_count
        shift = (0.5 * dtheta) if is_even else 0.0
        start = theta_c_min + shift
    else:
        stag_count = max_count
        stag_span = (stag_count - 1) * dtheta
        bay_mid = 0.5 * (theta_c_min + theta_c_max)
        shift = (0.25 * dtheta) if is_even else (-0.25 * dtheta)
        start = bay_mid - 0.5 * stag_span + shift

    for s in range(1, stag_count + 1):
        tc = start + (s - 1) * dtheta
        ok_l = (left_aisle_idx is None) or _clears_aisle(tc, left_aisle_idx, +1)
        ok_r = (right_aisle_idx is None) or _clears_aisle(tc, right_aisle_idx, -1)
        if ok_l and ok_r:
            placed.append((s, tc))
        else:
            trimmed.append((s, tc, (0.5 if is_even else 0.0) * r_seat_center * dtheta))
    return placed, trimmed


def validate_curved_config(config: CurvedLayoutConfig, study: SightlineStudyResult) -> None:
    """Validate finiteness and positive geometric bounds for curved/radial arena generation."""
    if not _is_finite_real(config.arc_sweep_deg) or config.arc_sweep_deg <= 0.0 or config.arc_sweep_deg > 270.0:
        raise ValueError("arc_sweep_deg must be a finite number in (0, 270].")
    if not _is_finite_real(config.center_y_m):
        raise ValueError("center_y_m must be finite.")
    if config.num_aisles is not None and (not _is_strict_int(config.num_aisles) or config.num_aisles < 1):
        raise ValueError("num_aisles must be an integer >= 1 when provided.")
    if not _is_strict_int(config.max_seats_between_aisles) or config.max_seats_between_aisles < 1:
        raise ValueError("max_seats_between_aisles must be an integer >= 1.")
    if not _is_strict_int(config.arc_subdivisions_per_bay) or config.arc_subdivisions_per_bay < 2:
        raise ValueError("arc_subdivisions_per_bay must be an integer >= 2.")
    if not _is_strict_int(config.tier_index) or config.tier_index < 1:
        raise ValueError("tier_index must be an integer >= 1.")
    if not isinstance(config.tier_id, str) or not config.tier_id.strip():
        raise ValueError("tier_id must be a non-empty string.")

    pos_fields = (
        ("aisle_width_m", config.aisle_width_m),
        ("min_aisle_width_m", config.min_aisle_width_m),
        ("seat_depth_m", config.seat_depth_m),
        ("seat_height_m", config.seat_height_m),
        ("seat_pan_height_m", config.seat_pan_height_m),
        ("eye_offset_from_row_back_m", config.eye_offset_from_row_back_m),
        ("platform_slab_thickness_m", config.platform_slab_thickness_m),
        ("stage_depth_m", config.stage_depth_m),
        ("head_depth_m", config.head_depth_m),
        ("shoulder_width_m", config.shoulder_width_m),
        ("torso_depth_m", config.torso_depth_m),
        ("abs_tol_m", config.abs_tol_m),
    )
    for name, val in pos_fields:
        if not _is_finite_real(val) or float(val) <= 0.0:
            raise ValueError(f"{name} must be a finite positive number.")
    if not _is_finite_real(config.seat_rear_clearance_m) or config.seat_rear_clearance_m < 0.0:
        raise ValueError("seat_rear_clearance_m must be finite and >= 0.")
    if config.envelope_half_width_m is not None and (
        not _is_finite_real(config.envelope_half_width_m) or config.envelope_half_width_m <= 0.0
    ):
        raise ValueError("envelope_half_width_m must be finite and > 0.")
    if config.envelope_y_max_m is not None and (
        not _is_finite_real(config.envelope_y_max_m) or config.envelope_y_max_m <= 0.0
    ):
        raise ValueError("envelope_y_max_m must be finite and > 0.")

    if not study.rows:
        raise ValueError("SightlineStudyResult must contain at least one row.")
    params = study.parameters
    needed_tread = config.seat_depth_m + config.seat_rear_clearance_m
    for idx, row in enumerate(study.rows):
        tread_i = _row_tread_for_index(study, idx)
        if tread_i + config.abs_tol_m < needed_tread:
            raise ValueError(
                f"Row {row.row_number} tread ({tread_i:.3f} m) cannot fit seat_depth_m + seat_rear_clearance_m ({needed_tread:.3f} m)."
            )
        r_eye = row.distance_from_aps_m - config.center_y_m
        r_back = r_eye + config.eye_offset_from_row_back_m
        r_front = r_back - tread_i
        if r_front <= 0.5 * config.aisle_width_m + 0.10:
            raise ValueError(
                f"Row {row.row_number} inner radius ({r_front:.3f} m) is too small for aisle_width_m ({config.aisle_width_m:.3f} m)."
            )
        if not row.aisle_steps.feasible:
            raise ValueError(f"Phase 1 aisle step infeasible at Row {row.row_number}: {row.aisle_steps.reason}")


def _simulate_max_bay_seats_for_aisle_count(
    study: SightlineStudyResult,
    config: CurvedLayoutConfig,
    num_aisles: int,
) -> int:
    """Return peak seat count placed in any bay across all rows for a candidate num_aisles."""
    sweep_rad = math.radians(config.arc_sweep_deg)
    half_sweep = 0.5 * sweep_rad
    aisle_angles = [-half_sweep + (k + 1) * (sweep_rad / (num_aisles + 1)) for k in range(num_aisles)]
    hw_aisle = 0.5 * config.aisle_width_m
    params = study.parameters

    max_seats = 0
    prev_r_back: Optional[float] = None
    for idx, row in enumerate(study.rows):
        tread_i = _row_tread_for_index(study, idx)
        r_eye = row.distance_from_aps_m - config.center_y_m
        r_back = r_eye + config.eye_offset_from_row_back_m
        r_front = r_back - tread_i if prev_r_back is None else prev_r_back
        prev_r_back = r_back
        r_seat_max = r_back - config.seat_rear_clearance_m
        r_seat_min = r_seat_max - config.seat_depth_m
        r_seat_c = 0.5 * (r_seat_min + r_seat_max)
        edge_pad = math.asin(min(0.99, hw_aisle / r_seat_min))

        num_bays = num_aisles + 1
        for bay_idx in range(1, num_bays + 1):
            has_l = bay_idx > 1
            has_r = bay_idx < num_bays
            l_aisle = (bay_idx - 2) if has_l else None
            r_aisle = (bay_idx - 1) if has_r else None
            t_l = (aisle_angles[l_aisle] + edge_pad) if l_aisle is not None else (-half_sweep)
            t_r = (aisle_angles[r_aisle] - edge_pad) if r_aisle is not None else (+half_sweep)
            placed, _ = _compute_bay_seat_angles(
                theta_left_rad=t_l,
                theta_right_rad=t_r,
                has_left_aisle=has_l,
                has_right_aisle=has_r,
                row_number=row.row_number,
                r_seat_center=r_seat_c,
                r_seat_min=r_seat_min,
                seat_width_m=params.seat_width_m,
                seat_depth_m=config.seat_depth_m,
                aisle_half_width_m=hw_aisle,
                aisle_angles_rad=aisle_angles,
                left_aisle_idx=l_aisle,
                right_aisle_idx=r_aisle,
                staggered=params.staggered,
                stagger_trim_outer_seat=config.stagger_trim_outer_seat,
            )
            if len(placed) > max_seats:
                max_seats = len(placed)
    return max_seats


def resolve_aisle_count(study: SightlineStudyResult, config: CurvedLayoutConfig) -> int:
    """Return configured num_aisles, or minimum num_aisles >= 1 meeting max_seats_between_aisles."""
    if config.num_aisles is not None:
        return config.num_aisles
    for a_count in range(1, 65):
        peak = _simulate_max_bay_seats_for_aisle_count(study, config, a_count)
        if peak <= config.max_seats_between_aisles:
            return a_count
    raise ValueError("Could not satisfy max_seats_between_aisles within 64 radial aisles.")


def build_curved_seating_scene(
    study: SightlineStudyResult,
    config: Optional[CurvedLayoutConfig] = None,
    plan_id: str = "curved_section_v1",
) -> SightlineScenePlan:
    """Build a traceable, Rhino-independent 3D concentric curved/radial seating scene IR."""
    cfg = config if config is not None else CurvedLayoutConfig()
    validate_curved_config(cfg, study)

    params = study.parameters
    num_aisles = resolve_aisle_count(study, cfg)
    num_bays = num_aisles + 1
    sweep_rad = math.radians(cfg.arc_sweep_deg)
    half_sweep = 0.5 * sweep_rad
    aisle_angles_rad = [-half_sweep + (k + 1) * (sweep_rad / (num_aisles + 1)) for k in range(num_aisles)]
    hw_aisle = 0.5 * cfg.aisle_width_m

    # Row radial bounds
    row_r_front: Dict[int, float] = {}
    row_r_back: Dict[int, float] = {}
    prev_r_back: Optional[float] = None
    for idx, row in enumerate(study.rows):
        tread_i = _row_tread_for_index(study, idx)
        r_eye = row.distance_from_aps_m - cfg.center_y_m
        r_back = r_eye + cfg.eye_offset_from_row_back_m
        r_front = r_back - tread_i if prev_r_back is None else prev_r_back
        prev_r_back = r_back
        row_r_front[row.row_number] = r_front
        row_r_back[row.row_number] = r_back

    outermost_r_back = row_r_back[study.rows[-1].row_number]
    innermost_r_front = row_r_front[study.rows[0].row_number]

    # Stage & Focal point (placed strictly on y <= 0 or safely inside Row 1 inner clearance)
    default_stage_w = max(params.target_focal_width_m, 2.0 * innermost_r_front * math.sin(min(half_sweep, math.pi / 2.2)))
    stage_w = cfg.stage_width_m if cfg.stage_width_m is not None else default_stage_w
    stage_z_min = 0.0 if params.stage_height_m > _TOL else (params.stage_height_m - cfg.platform_slab_thickness_m)
    stage_z_max = params.stage_height_m

    if cfg.curved_stage_apron:
        # Smooth polygonal thrust/apron stage passing through (0, 0) at front center with curved wing lip
        n_st = 16
        half_sw_m = 0.5 * stage_w
        apron_bow = min(0.85, 0.25 * cfg.stage_depth_m)
        st_front: List[Tuple[float, float]] = []
        for j in range(n_st):
            u = -1.0 + 2.0 * (j / float(n_st - 1))
            x = u * half_sw_m
            y_lip = -apron_bow * (u * u)
            if y_lip < -(cfg.stage_depth_m - 0.5):
                y_lip = -(cfg.stage_depth_m - 0.5)
            st_front.append((x, y_lip))
        st_back: List[Tuple[float, float]] = [(u * half_sw_m, -cfg.stage_depth_m) for u in [(-1.0 + 2.0 * (j / float(n_st - 1))) for j in range(n_st)]]
        # Note: st_front has y <= 0 (outermost/top in -Y..0), st_back has y = -stage_depth_m (bottom).
        # Build CCW loop: st_back[0..n_st-1] (bottom left->right) + st_front[n_st-1..0] (top right->left)
        stage_pts = tuple(st_back + list(reversed(st_front)))
        stage_prism: Optional[ExtrudedPolygonSpec] = ExtrudedPolygonSpec(
            footprint_xy=stage_pts,
            z_min_m=stage_z_min,
            z_max_m=stage_z_max,
            quad_strip_n=n_st,
        )
        stage_bbox = stage_prism.to_aabb()
    else:
        stage_prism = None
        stage_bbox = BoundingBox3D(
            min_pt=Point3D(-0.5 * stage_w, -cfg.stage_depth_m, stage_z_min),
            max_pt=Point3D(0.5 * stage_w, 0.0, stage_z_max),
        )

    stage = StageSpec(
        element_id="STAGE_01",
        bbox=stage_bbox,
        apron_center=Point3D(0.0, 0.0, params.stage_height_m),
        width_m=stage_w,
        depth_m=cfg.stage_depth_m,
        height_m=params.stage_height_m,
        prism=stage_prism,
        tier_id=cfg.tier_id,
        tier_index=cfg.tier_index,
        metadata={
            "plan_id": plan_id,
            "layout_topology": "curved",
            "curved_stage_apron": cfg.curved_stage_apron,
        },
    )

    focal_pt = FocalPointSpec(
        element_id="FOCAL_APS_01",
        label="Stage Front Apron APS",
        point=Point3D(0.0, 0.0, params.aps_elevation_m),
        metadata={
            "plan_id": plan_id,
            "aps_height_above_stage_m": params.aps_height_above_stage_m,
            "center_y_m": cfg.center_y_m,
        },
    )

    # First pass seat placement per row/bay
    candidate_seats_by_row_bay: Dict[
        Tuple[int, int], Tuple[List[Tuple[int, float]], List[Tuple[int, float, float]], float, float, str]
    ] = {}
    for row in study.rows:
        r_f = row_r_front[row.row_number]
        r_b = row_r_back[row.row_number]
        r_seat_max = r_b - cfg.seat_rear_clearance_m
        r_seat_min = r_seat_max - cfg.seat_depth_m
        r_seat_c = 0.5 * (r_seat_min + r_seat_max)
        for bay_idx in range(1, num_bays + 1):
            has_l = bay_idx > 1
            has_r = bay_idx < num_bays
            l_aisle = (bay_idx - 2) if has_l else None
            r_aisle = (bay_idx - 1) if has_r else None
            t_l_front = (aisle_angles_rad[l_aisle] + math.asin(min(0.99, hw_aisle / r_f))) if l_aisle is not None else (-half_sweep)
            t_r_front = (aisle_angles_rad[r_aisle] - math.asin(min(0.99, hw_aisle / r_f))) if r_aisle is not None else (+half_sweep)

            placed, trimmed = _compute_bay_seat_angles(
                theta_left_rad=t_l_front,
                theta_right_rad=t_r_front,
                has_left_aisle=has_l,
                has_right_aisle=has_r,
                row_number=row.row_number,
                r_seat_center=r_seat_c,
                r_seat_min=r_seat_min,
                seat_width_m=params.seat_width_m,
                seat_depth_m=cfg.seat_depth_m,
                aisle_half_width_m=hw_aisle,
                aisle_angles_rad=aisle_angles_rad,
                left_aisle_idx=l_aisle,
                right_aisle_idx=r_aisle,
                staggered=params.staggered,
                stagger_trim_outer_seat=cfg.stagger_trim_outer_seat,
            )
            mid_bay = 0.5 * (t_l_front + t_r_front)
            if mid_bay < -1e-6:
                b_side = "PLAN_LEFT"
            elif mid_bay > 1e-6:
                b_side = "PLAN_RIGHT"
            else:
                b_side = "CENTER"
            candidate_seats_by_row_bay[(row.row_number, bay_idx)] = (placed, trimmed, r_seat_c, r_seat_min, b_side)

    # Row platforms: smooth annular quad-strip prisms bounded by concentric arcs [r_front, r_back]
    # and exact parallel-sided aisle clearance lines [alpha_L + asin(hw/r), alpha_R - asin(hw/r)].
    platforms: List[RowPlatformSpec] = []
    plat_lookup: Dict[Tuple[int, int], RowPlatformSpec] = {}
    sub = cfg.arc_subdivisions_per_bay
    for row in study.rows:
        r_f = row_r_front[row.row_number]
        r_b = row_r_back[row.row_number]
        z_top = row.floor_elevation_global_m
        z_bot = z_top - cfg.platform_slab_thickness_m

        for bay_idx in range(1, num_bays + 1):
            has_l = bay_idx > 1
            has_r = bay_idx < num_bays
            l_aisle = (bay_idx - 2) if has_l else None
            r_aisle = (bay_idx - 1) if has_r else None

            # Evaluate angular span at r_f and r_b independently so adjacent bay sides stay EXACTLY
            # parallel to the constant-width aisle corridor at both inner and outer radii.
            placed_bay, _, _, r_seat_min_bay, _ = candidate_seats_by_row_bay[(row.row_number, bay_idx)]
            pad_half_seat_ang = math.atan2(0.5 * params.seat_width_m, r_seat_min_bay) + 0.005
            wing_left = -half_sweep
            wing_right = +half_sweep
            if placed_bay:
                if not has_l:
                    wing_left = min(wing_left, placed_bay[0][1] - pad_half_seat_ang)
                if not has_r:
                    wing_right = max(wing_right, placed_bay[-1][1] + pad_half_seat_ang)

            tl_f = (aisle_angles_rad[l_aisle] + math.asin(min(0.99, hw_aisle / r_f))) if l_aisle is not None else wing_left
            tr_f = (aisle_angles_rad[r_aisle] - math.asin(min(0.99, hw_aisle / r_f))) if r_aisle is not None else wing_right
            tl_b = (aisle_angles_rad[l_aisle] + math.asin(min(0.99, hw_aisle / r_b))) if l_aisle is not None else wing_left
            tr_b = (aisle_angles_rad[r_aisle] - math.asin(min(0.99, hw_aisle / r_b))) if r_aisle is not None else wing_right

            front_arc = [
                _polar_point_xy(cfg.center_y_m, r_f, tl_f + (j / float(sub)) * (tr_f - tl_f))
                for j in range(sub + 1)
            ]
            back_arc = [
                _polar_point_xy(cfg.center_y_m, r_b, tl_b + (j / float(sub)) * (tr_b - tl_b))
                for j in range(sub + 1)
            ]
            # Order CCW around ring: front[0..sub] (left->right) + back[sub..0] (right->left)
            # wait: since x=r sin(theta), y=cy+r cos(theta), increasing theta moves RIGHT (+X) while back is at larger r (+Y):
            # front[0..sub] goes left->right (bottom), back[sub..0] goes right->left (top) -> strictly CCW!
            footprint_xy = tuple(front_arc + list(reversed(back_arc)))
            prism = ExtrudedPolygonSpec(
                footprint_xy=footprint_xy,
                z_min_m=z_bot,
                z_max_m=z_top,
                quad_strip_n=sub + 1,
            )
            plat_bbox = prism.to_aabb()
            _, _, _, _, b_side = candidate_seats_by_row_bay[(row.row_number, bay_idx)]
            plat = RowPlatformSpec(
                element_id=f"ROW_{row.row_number:02d}_B{bay_idx}_PLATFORM",
                row_number=row.row_number,
                y_front_m=plat_bbox.min_pt.y_m,
                y_back_m=plat_bbox.max_pt.y_m,
                floor_z_m=z_top,
                slab_thickness_m=cfg.platform_slab_thickness_m,
                row_elevation_rise_m=row.row_elevation_rise_m,
                bbox=plat_bbox,
                bay_index=bay_idx,
                bay_side=b_side,
                prism=prism,
                tier_id=cfg.tier_id,
                tier_index=cfg.tier_index,
                metadata={
                    "row": row.row_number,
                    "bay": bay_idx,
                    "bay_side": b_side,
                    "r_front_m": r_f,
                    "r_back_m": r_b,
                    "layout_topology": "curved",
                },
            )
            platforms.append(plat)
            plat_lookup[(row.row_number, bay_idx)] = plat

    # Build parallel-sided radial aisles with grounded solid OrientedBox3D steps & landings
    next_step_entry_r: Dict[int, float] = {}
    for idx in range(1, len(study.rows)):
        row = study.rows[idx]
        decomp = row.aisle_steps
        prev_row = study.rows[idx - 1]
        k = int(decomp.aisle_steps_per_row or 0)
        dz = row.floor_elevation_global_m - prev_row.floor_elevation_global_m
        if k >= 2 and abs(dz) > _TOL:
            going = float(decomp.aisle_step_going_m)
            next_step_entry_r[idx] = row_r_front[row.row_number] - (k - 1) * going

    aisles: List[AisleSpec] = []
    for k_aisle, alpha in enumerate(aisle_angles_rad, start=1):
        aisle_id = f"AISLE_{k_aisle:02d}"
        alpha_deg = math.degrees(alpha)
        aisle_frame = _radial_frame(Point3D(0.0, cfg.center_y_m, 0.0), alpha)

        steps: List[AisleStepSpec] = []
        landings: List[AisleLandingSpec] = []

        for idx, row in enumerate(study.rows):
            decomp = row.aisle_steps
            r_f_curr = row_r_front[row.row_number]
            r_b_curr = row_r_back[row.row_number]
            z_top_curr = row.floor_elevation_global_m

            if idx == 0:
                land_r_end = next_step_entry_r.get(idx + 1, r_b_curr)
                land_len = land_r_end - r_f_curr
                r_mid = 0.5 * (r_f_curr + land_r_end)
                z_mid = z_top_curr - 0.5 * cfg.platform_slab_thickness_m
                obox = OrientedBox3D(
                    center=aisle_frame.local_to_world(0.0, r_mid, z_mid),
                    frame=aisle_frame,
                    size_x_m=cfg.aisle_width_m,
                    size_y_m=land_len,
                    size_z_m=cfg.platform_slab_thickness_m,
                )
                landings.append(
                    AisleLandingSpec(
                        element_id=f"{aisle_id}_R{row.row_number:02d}_LANDING",
                        aisle_id=aisle_id,
                        row_number=row.row_number,
                        floor_z_m=z_top_curr,
                        slab_thickness_m=cfg.platform_slab_thickness_m,
                        bbox=obox.to_aabb(),
                        oriented_box=obox,
                        tier_id=cfg.tier_id,
                        tier_index=cfg.tier_index,
                        metadata={"row": row.row_number, "aisle_angle_deg": alpha_deg},
                    )
                )
                continue

            prev_row = study.rows[idx - 1]
            prev_z = prev_row.floor_elevation_global_m
            k_steps = int(decomp.aisle_steps_per_row or 0)
            dz = z_top_curr - prev_z

            if k_steps == 0 or abs(dz) <= _TOL:
                land_r_end = next_step_entry_r.get(idx + 1, r_b_curr)
                land_len = land_r_end - r_f_curr
                r_mid = 0.5 * (r_f_curr + land_r_end)
                z_mid = z_top_curr - 0.5 * cfg.platform_slab_thickness_m
                obox = OrientedBox3D(
                    center=aisle_frame.local_to_world(0.0, r_mid, z_mid),
                    frame=aisle_frame,
                    size_x_m=cfg.aisle_width_m,
                    size_y_m=land_len,
                    size_z_m=cfg.platform_slab_thickness_m,
                )
                landings.append(
                    AisleLandingSpec(
                        element_id=f"{aisle_id}_R{row.row_number:02d}_LANDING",
                        aisle_id=aisle_id,
                        row_number=row.row_number,
                        floor_z_m=z_top_curr,
                        slab_thickness_m=cfg.platform_slab_thickness_m,
                        bbox=obox.to_aabb(),
                        oriented_box=obox,
                        tier_id=cfg.tier_id,
                        tier_index=cfg.tier_index,
                        metadata={"row": row.row_number, "flat_transition": True, "aisle_angle_deg": alpha_deg},
                    )
                )
                continue

            riser = float(decomp.aisle_step_riser_m)
            going = float(decomp.aisle_step_going_m)
            next_entry = next_step_entry_r.get(idx + 1, r_b_curr)

            for j in range(1, k_steps + 1):
                r_min = r_f_curr - (k_steps - j) * going
                r_max = next_entry if j == k_steps else (r_min + going)
                z_bot = prev_z - cfg.platform_slab_thickness_m
                z_top = prev_z + j * riser
                step_h = z_top - z_bot
                step_obox = OrientedBox3D(
                    center=aisle_frame.local_to_world(0.0, 0.5 * (r_min + r_max), 0.5 * (z_bot + z_top)),
                    frame=aisle_frame,
                    size_x_m=cfg.aisle_width_m,
                    size_y_m=r_max - r_min,
                    size_z_m=step_h,
                )
                steps.append(
                    AisleStepSpec(
                        element_id=f"{aisle_id}_R{row.row_number:02d}_STEP_{j:02d}",
                        aisle_id=aisle_id,
                        row_number=row.row_number,
                        step_index=j,
                        is_intermediate=(j < k_steps),
                        riser_m=riser,
                        going_m=r_max - r_min,
                        bbox=step_obox.to_aabb(),
                        oriented_box=step_obox,
                        tier_id=cfg.tier_id,
                        tier_index=cfg.tier_index,
                        metadata={
                            "row": row.row_number,
                            "step_index": j,
                            "total_steps_for_row": k_steps,
                            "aisle_angle_deg": alpha_deg,
                            "r_min_m": r_min,
                            "r_max_m": r_max,
                        },
                    )
                )

        # Compute full corridor bounding box
        end_r = outermost_r_back
        start_r = innermost_r_front
        all_boxes = [ld.bbox for ld in landings] + [st.bbox for st in steps]
        aisle_bbox_min_x = min(b.min_pt.x_m for b in all_boxes)
        aisle_bbox_max_x = max(b.max_pt.x_m for b in all_boxes)
        aisle_bbox_min_y = min(b.min_pt.y_m for b in all_boxes)
        aisle_bbox_max_y = max(b.max_pt.y_m for b in all_boxes)

        aisles.append(
            AisleSpec(
                element_id=aisle_id,
                x_min_m=aisle_bbox_min_x,
                x_max_m=aisle_bbox_max_x,
                width_m=cfg.aisle_width_m,
                y_start_m=aisle_bbox_min_y,
                y_end_m=aisle_bbox_max_y,
                steps=tuple(steps),
                landings=tuple(landings),
                center_angle_deg=alpha_deg,
                frame=aisle_frame,
                tier_id=cfg.tier_id,
                tier_index=cfg.tier_index,
                metadata={
                    "num_steps": len(steps),
                    "num_landings": len(landings),
                    "aisle_angle_deg": alpha_deg,
                    "r_start_m": start_r,
                    "r_end_m": end_r,
                },
            )
        )

    # Vomitory construction & portal exclusion zones (checked during seat carving)
    vomitories: List[VomitorySpec] = []
    vomitory_zones: List[Tuple[str, OrientedBox3D]] = []
    row_by_num = {r.row_number: r for r in study.rows}
    for v_idx, vcfg in enumerate(cfg.vomitories, start=1):
        if not (1 <= vcfg.aisle_index <= len(aisles)):
            raise ValueError(f"Vomitory aisle_index={vcfg.aisle_index} outside valid range 1..{len(aisles)}.")
        if vcfg.start_row not in row_by_num or vcfg.end_row not in row_by_num or vcfg.end_row < vcfg.start_row:
            raise ValueError(f"Invalid vomitory row span {vcfg.start_row}..{vcfg.end_row}.")
        target_aisle = aisles[vcfg.aisle_index - 1]
        a_frame = target_aisle.frame
        assert a_frame is not None
        r_v_start = row_r_front[vcfg.start_row]
        r_v_end = row_r_back[vcfg.end_row]
        r_v_len = r_v_end - r_v_start
        r_v_mid = 0.5 * (r_v_start + r_v_end)
        z_start_floor = row_by_num[vcfg.start_row].floor_elevation_global_m
        z_end_floor = row_by_num[vcfg.end_row].floor_elevation_global_m
        wall_z0 = z_start_floor - cfg.platform_slab_thickness_m
        wall_z1 = z_end_floor + vcfg.cheek_wall_height_m
        wall_h = wall_z1 - wall_z0
        hw_open = 0.5 * vcfg.opening_width_m
        cheek_offset_x = hw_open + 0.5 * vcfg.cheek_wall_thickness_m

        cheek_l = OrientedBox3D(
            center=a_frame.local_to_world(-cheek_offset_x, r_v_mid, 0.5 * (wall_z0 + wall_z1)),
            frame=a_frame,
            size_x_m=vcfg.cheek_wall_thickness_m,
            size_y_m=r_v_len,
            size_z_m=wall_h,
        )
        cheek_r = OrientedBox3D(
            center=a_frame.local_to_world(+cheek_offset_x, r_v_mid, 0.5 * (wall_z0 + wall_z1)),
            frame=a_frame,
            size_x_m=vcfg.cheek_wall_thickness_m,
            size_y_m=r_v_len,
            size_z_m=wall_h,
        )
        ramp_obox = OrientedBox3D(
            center=a_frame.local_to_world(0.0, r_v_mid, z_start_floor - 0.5 * cfg.platform_slab_thickness_m),
            frame=a_frame,
            size_x_m=vcfg.opening_width_m,
            size_y_m=r_v_len,
            size_z_m=cfg.platform_slab_thickness_m,
        )
        zone_obox = OrientedBox3D(
            center=a_frame.local_to_world(0.0, r_v_mid, 0.5 * (wall_z0 + wall_z1)),
            frame=a_frame,
            size_x_m=vcfg.opening_width_m + 2.0 * vcfg.cheek_wall_thickness_m + 0.05,
            size_y_m=r_v_len + 0.05,
            size_z_m=wall_h + 2.0,
        )
        all_v_pts = list(cheek_l.corners_8()) + list(cheek_r.corners_8()) + list(ramp_obox.corners_8())
        v_bbox = BoundingBox3D(
            min_pt=Point3D(min(p.x_m for p in all_v_pts), min(p.y_m for p in all_v_pts), min(p.z_m for p in all_v_pts)),
            max_pt=Point3D(max(p.x_m for p in all_v_pts), max(p.y_m for p in all_v_pts), max(p.z_m for p in all_v_pts)),
        )
        vom_id = f"VOM_{target_aisle.element_id}_R{vcfg.start_row:02d}_R{vcfg.end_row:02d}_{v_idx:02d}"
        vomitories.append(
            VomitorySpec(
                element_id=vom_id,
                aisle_id=target_aisle.element_id,
                start_row=vcfg.start_row,
                end_row=vcfg.end_row,
                opening_width_m=vcfg.opening_width_m,
                opening_height_m=vcfg.opening_height_m,
                left_cheek_obox=cheek_l,
                right_cheek_obox=cheek_r,
                floor_ramp_obox=ramp_obox,
                bbox=v_bbox,
                tier_id=cfg.tier_id,
                tier_index=cfg.tier_index,
                metadata={"vomitory_index": v_idx, "aisle_id": target_aisle.element_id},
            )
        )
        vomitory_zones.append((vom_id, zone_obox))

    # Seats, Oriented Head/Torso Obstacles & Capacity Accounting
    seats: List[SeatInstance] = []
    omitted_records: List[OmittedSeatRecord] = []
    seat_map: Dict[str, SeatInstance] = {}
    head_height_m = 2.0 * params.head_top_offset_m
    requested_seats_total = 0

    for row in study.rows:
        z_floor = row.floor_elevation_global_m
        z_eye = row.eye_elevation_global_m
        z_crown = z_eye + params.head_top_offset_m
        r_eye = row.distance_from_aps_m - cfg.center_y_m

        for bay_idx in range(1, num_bays + 1):
            placed, trimmed, r_seat_c, _, b_side = candidate_seats_by_row_bay[(row.row_number, bay_idx)]
            requested_seats_total += len(placed) + len(trimmed)

            for s_trim_idx, theta_trim, stag_dx in trimmed:
                nom_x, _ = _polar_point_xy(cfg.center_y_m, r_seat_c, theta_trim)
                omitted_records.append(
                    OmittedSeatRecord(
                        seat_id=f"R{row.row_number:02d}_B{bay_idx}_S{s_trim_idx:02d}",
                        row_number=row.row_number,
                        bay_index=bay_idx,
                        bay_side=b_side,
                        seat_index_in_bay=s_trim_idx,
                        reason=(
                            f"Outer seat trimmed on staggered row {row.row_number} "
                            f"(stagger_trim_outer_seat=True)."
                        ),
                        policy_flag="stagger_trim_outer_seat",
                        nominal_x_center_m=nom_x,
                        metadata={"row": row.row_number, "bay": bay_idx, "theta_deg": math.degrees(theta_trim)},
                    )
                )

            for s_idx, theta_c in placed:
                seat_id = f"R{row.row_number:02d}_B{bay_idx}_S{s_idx:02d}"
                sx, sy = _polar_point_xy(cfg.center_y_m, r_seat_c, theta_c)
                ex, ey = _polar_point_xy(cfg.center_y_m, r_eye, theta_c)
                seat_frame = _radial_frame(Point3D(sx, sy, z_floor), theta_c)

                seat_obox = OrientedBox3D(
                    center=Point3D(sx, sy, z_floor + 0.5 * cfg.seat_height_m),
                    frame=seat_frame,
                    size_x_m=params.seat_width_m,
                    size_y_m=cfg.seat_depth_m,
                    size_z_m=cfg.seat_height_m,
                )

                clip_reason = _seat_clipped_by_envelope(seat_obox, cfg)
                if clip_reason is not None:
                    omitted_records.append(
                        OmittedSeatRecord(
                            seat_id=seat_id,
                            row_number=row.row_number,
                            bay_index=bay_idx,
                            bay_side=b_side,
                            seat_index_in_bay=s_idx,
                            reason=clip_reason,
                            policy_flag="envelope_boundary_clip",
                            nominal_x_center_m=sx,
                            metadata={"row": row.row_number, "bay": bay_idx, "theta_deg": math.degrees(theta_c)},
                        )
                    )
                    continue

                vom_hit_id: Optional[str] = None
                for z_vom_id, z_box in vomitory_zones:
                    if _obb_overlaps_3d(seat_obox, z_box, tol_m=cfg.abs_tol_m):
                        vom_hit_id = z_vom_id
                        break
                if vom_hit_id is not None:
                    omitted_records.append(
                        OmittedSeatRecord(
                            seat_id=seat_id,
                            row_number=row.row_number,
                            bay_index=bay_idx,
                            bay_side=b_side,
                            seat_index_in_bay=s_idx,
                            reason=f"Carved out for vomitory portal '{vom_hit_id}'.",
                            policy_flag="vomitory_opening",
                            nominal_x_center_m=sx,
                            metadata={"row": row.row_number, "bay": bay_idx, "vomitory_id": vom_hit_id},
                        )
                    )
                    continue

                head_obox = OrientedBox3D(
                    center=Point3D(ex, ey, z_eye),
                    frame=seat_frame,
                    size_x_m=params.head_width_m,
                    size_y_m=cfg.head_depth_m,
                    size_z_m=head_height_m,
                )
                torso_obox: Optional[OrientedBox3D] = None
                torso_aabb: Optional[BoundingBox3D] = None
                if cfg.include_torso_obstacles:
                    tz0 = z_floor + cfg.seat_pan_height_m
                    tz1 = z_eye - params.head_top_offset_m
                    if tz1 > tz0 + _TOL:
                        torso_obox = OrientedBox3D(
                            center=Point3D(ex, ey, 0.5 * (tz0 + tz1)),
                            frame=seat_frame,
                            size_x_m=cfg.shoulder_width_m,
                            size_y_m=cfg.torso_depth_m,
                            size_z_m=tz1 - tz0,
                        )
                        torso_aabb = torso_obox.to_aabb()

                head_obs = HeadObstacleSpec(
                    element_id=f"HEAD_{seat_id}",
                    seat_id=seat_id,
                    row_number=row.row_number,
                    center=Point3D(ex, ey, z_eye),
                    width_m=params.head_width_m,
                    depth_m=cfg.head_depth_m,
                    height_m=head_height_m,
                    crown_z_m=z_crown,
                    bbox=head_obox.to_aabb(),
                    torso_bbox=torso_aabb,
                    oriented_box=head_obox,
                    torso_oriented_box=torso_obox,
                    provenance=ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
                    metadata={"seat_id": seat_id, "row": row.row_number, "theta_deg": math.degrees(theta_c)},
                )

                stag_arc_m = (
                    (0.25 if row.row_number % 2 == 0 else -0.25)
                    * (2.0 * params.seat_width_m)
                    if (params.staggered and not cfg.stagger_trim_outer_seat)
                    else 0.0
                )
                seat_inst = SeatInstance(
                    element_id=f"SEAT_{seat_id}",
                    seat_id=seat_id,
                    row_number=row.row_number,
                    bay_index=bay_idx,
                    bay_side=b_side,
                    seat_index_in_bay=s_idx,
                    stagger_offset_m=stag_arc_m,
                    seat_center=Point3D(sx, sy, z_floor + cfg.seat_pan_height_m),
                    eye_point=Point3D(ex, ey, z_eye),
                    seat_bbox=seat_obox.to_aabb(),
                    head_obstacle=head_obs,
                    analytical_c_prev_row_m=row.c_value_prev_row_m,
                    analytical_c_two_rows_ahead_m=row.c_value_two_rows_ahead_m,
                    frame=seat_frame,
                    seat_oriented_box=seat_obox,
                    tier_id=cfg.tier_id,
                    tier_index=cfg.tier_index,
                    metadata={
                        "seat_id": seat_id,
                        "row": row.row_number,
                        "bay": bay_idx,
                        "bay_side": b_side,
                        "theta_deg": math.degrees(theta_c),
                        "layout_topology": "curved",
                    },
                )
                seats.append(seat_inst)
                seat_map[seat_id] = seat_inst

    # Sightline rays
    if cfg.selected_seat_ids is not None:
        missing = [sid for sid in cfg.selected_seat_ids if sid not in seat_map]
        if missing:
            raise ValueError(f"selected_seat_ids contains unknown seat_id(s): {missing}")
        eval_seats = [seat_map[sid] for sid in cfg.selected_seat_ids]
    else:
        eval_seats = seats

    rays: List[SightlineRaySpec] = []
    fp = focal_pt.point
    for seat in eval_seats:
        dx = fp.x_m - seat.eye_point.x_m
        dy = fp.y_m - seat.eye_point.y_m
        dz = fp.z_m - seat.eye_point.z_m
        length = math.sqrt(dx * dx + dy * dy + dz * dz)
        horiz_len = math.hypot(dx, dy)
        fwd_x = -seat.frame.y_axis.dx_m if seat.frame is not None else 0.0
        fwd_y = -seat.frame.y_axis.dy_m if seat.frame is not None else -1.0
        if horiz_len > _TOL:
            cos_h = max(-1.0, min(1.0, (dx * fwd_x + dy * fwd_y) / horiz_len))
            horiz_angle = math.degrees(math.acos(cos_h))
        else:
            horiz_angle = 0.0
        vert_angle = math.degrees(math.atan2(dz, horiz_len))
        rays.append(
            SightlineRaySpec(
                element_id=f"RAY_{seat.seat_id}_TO_{focal_pt.element_id}",
                seat_id=seat.seat_id,
                row_number=seat.row_number,
                focal_point_id=focal_pt.element_id,
                origin_eye=seat.eye_point,
                target_focal=fp,
                length_m=length,
                horizontal_angle_from_axis_deg=horiz_angle,
                vertical_angle_deg=vert_angle,
                metadata={
                    "seat_id": seat.seat_id,
                    "row": seat.row_number,
                    "focal_point_id": focal_pt.element_id,
                    "ray_3d_status": "PENDING_STAGE_2_2",
                },
            )
        )

    omitted_tuple = tuple(omitted_records)
    seats_tuple = tuple(seats)
    cap_summary = CapacitySummary.from_scene_data(
        requested_seats=requested_seats_total,
        seats=seats_tuple,
        omitted_seats=omitted_tuple,
    )

    provisional = SightlineScenePlan(
        plan_id=plan_id,
        unit_system="Meters",
        coordinate_convention=COORDINATE_CONVENTION_SUMMARY,
        layout_config=cfg,  # type: ignore[arg-type]
        study_result=study,
        stage=stage,
        focal_points=(focal_pt,),
        row_platforms=tuple(platforms),
        aisles=tuple(aisles),
        seats=seats_tuple,
        rays=tuple(rays),
        geometry_issues=(),
        analytical_sightline_warnings=study.warnings,
        is_geometry_valid=False,
        assumptions_disclaimer=_CURVED_ASSUMPTIONS_DISCLAIMER,
        omitted_seats=omitted_tuple,
        capacity_summary=cap_summary,
        layout_topology="curved",
        tier_id=cfg.tier_id,
        tier_index=cfg.tier_index,
        vomitories=tuple(vomitories),
    )
    issues = validate_curved_scene_plan(provisional)
    is_valid = not any(i.severity == ValidationSeverity.ERROR for i in issues)

    return SightlineScenePlan(
        plan_id=plan_id,
        unit_system="Meters",
        coordinate_convention=COORDINATE_CONVENTION_SUMMARY,
        layout_config=cfg,  # type: ignore[arg-type]
        study_result=study,
        stage=stage,
        focal_points=(focal_pt,),
        row_platforms=tuple(platforms),
        aisles=tuple(aisles),
        seats=seats_tuple,
        rays=tuple(rays),
        geometry_issues=issues,
        analytical_sightline_warnings=study.warnings,
        is_geometry_valid=is_valid,
        assumptions_disclaimer=_CURVED_ASSUMPTIONS_DISCLAIMER,
        omitted_seats=omitted_tuple,
        capacity_summary=cap_summary,
        layout_topology="curved",
        tier_id=cfg.tier_id,
        tier_index=cfg.tier_index,
        vomitories=tuple(vomitories),
    )


def validate_curved_scene_plan(scene: SightlineScenePlan) -> Tuple[GeometryValidationIssue, ...]:
    """Perform pure-Python 3D geometric, OBB SAT, multi-aisle, egress & capacity audit."""
    issues: List[GeometryValidationIssue] = []
    cfg = scene.layout_config
    tol = float(getattr(cfg, "abs_tol_m", 1e-3))

    # 1. Duplicate ID checks
    seen_ids: Set[str] = set()
    all_ids: List[str] = [scene.stage.element_id]
    all_ids.extend(fp.element_id for fp in scene.focal_points)
    all_ids.extend(p.element_id for p in scene.row_platforms)
    for aisle in scene.aisles:
        all_ids.append(aisle.element_id)
        all_ids.extend(ld.element_id for ld in aisle.landings)
        all_ids.extend(st.element_id for st in aisle.steps)
    for seat in scene.seats:
        all_ids.append(seat.element_id)
        all_ids.append(seat.head_obstacle.element_id)
    all_ids.extend(v.element_id for v in scene.vomitories)
    all_ids.extend(oh.element_id for oh in scene.overhang_soffits)
    all_ids.extend(wb.element_id for wb in scene.wheelchair_bays)
    all_ids.extend(ray.element_id for ray in scene.rays)

    for eid in all_ids:
        if eid in seen_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.DUPLICATE_ID,
                    element_id=eid,
                    message=f"Duplicate element_id '{eid}' detected.",
                )
            )
        seen_ids.add(eid)

    # 2. Orthonormal Frame3D checks on curved seats & aisles
    for seat in scene.seats:
        if seat.frame is not None and not seat.frame.is_orthonormal():
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=seat.element_id,
                    message=f"Seat '{seat.seat_id}' has non-orthonormal or left-handed Frame3D.",
                )
            )
        if seat.seat_oriented_box is None or not seat.seat_oriented_box.is_valid:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=seat.element_id,
                    message=f"Seat '{seat.seat_id}' missing valid OrientedBox3D.",
                )
            )
        if seat.head_obstacle.oriented_box is None or not seat.head_obstacle.oriented_box.is_valid:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=seat.head_obstacle.element_id,
                    message=f"HeadObstacle '{seat.head_obstacle.element_id}' missing valid OrientedBox3D.",
                )
            )

    # 3. Seat-seat 3D OBB SAT non-overlap
    seats_by_row: Dict[int, List[SeatInstance]] = {}
    for s in scene.seats:
        seats_by_row.setdefault(s.row_number, []).append(s)

    for row_num, row_seats in seats_by_row.items():
        n = len(row_seats)
        for i in range(n):
            sa = row_seats[i]
            if sa.seat_oriented_box is None:
                continue
            for j in range(i + 1, n):
                sb = row_seats[j]
                if sb.seat_oriented_box is None:
                    continue
                if _obb_overlaps_3d(sa.seat_oriented_box, sb.seat_oriented_box, tol_m=tol):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.SEAT_OVERLAP,
                            element_id=sa.element_id,
                            message=f"Seats '{sa.seat_id}' and '{sb.seat_id}' overlap in row {row_num}.",
                        )
                    )

    # 4. Egress checks: aisle width & seats-between-aisles limit
    min_w = float(getattr(cfg, "min_aisle_width_m", 1.10))
    max_between = int(getattr(cfg, "max_seats_between_aisles", 14))
    for aisle in scene.aisles:
        if aisle.width_m + tol < min_w:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.EGRESS_VIOLATION,
                    element_id=aisle.element_id,
                    message=f"Aisle '{aisle.element_id}' width ({aisle.width_m:.3f} m) < min_aisle_width_m ({min_w:.3f} m).",
                )
            )
    for vom in scene.vomitories:
        for seat in scene.seats:
            if seat.seat_oriented_box is None or seat.tier_id != vom.tier_id:
                continue
            if _obb_overlaps_3d(seat.seat_oriented_box, vom.left_cheek_obox, tol_m=tol) or _obb_overlaps_3d(
                seat.seat_oriented_box, vom.right_cheek_obox, tol_m=tol
            ):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.AISLE_ENCROACHMENT,
                        element_id=seat.element_id,
                        message=f"Seat '{seat.seat_id}' overlaps vomitory wall '{vom.element_id}'.",
                    )
                )
    row_bay_counts: Dict[Tuple[int, int], int] = {}
    for s in scene.seats:
        key = (s.row_number, s.bay_index)
        row_bay_counts[key] = row_bay_counts.get(key, 0) + 1
    for (r_num, b_idx), cnt in row_bay_counts.items():
        if cnt > max_between:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.EGRESS_VIOLATION,
                    element_id=f"ROW_{r_num:02d}_B{b_idx}",
                    message=f"Row {r_num} Bay {b_idx} has {cnt} seats exceeding max_seats_between_aisles ({max_between}).",
                )
            )

    # 5. Multi-aisle stair continuity, encroachment & stair-vs-platform SAT checks
    for aisle in scene.aisles:
        if aisle.frame is not None and not aisle.frame.is_orthonormal():
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=aisle.element_id,
                    message=f"Aisle '{aisle.element_id}' has invalid Frame3D.",
                )
            )

        # Seat vs Aisle OBB overlap
        aisle_boxes: List[Tuple[str, OrientedBox3D]] = []
        for ld in aisle.landings:
            if ld.oriented_box is not None:
                aisle_boxes.append((ld.element_id, ld.oriented_box))
        for st in aisle.steps:
            if st.oriented_box is not None:
                aisle_boxes.append((st.element_id, st.oriented_box))

        for seat in scene.seats:
            if seat.seat_oriented_box is None:
                continue
            for ab_id, ab_box in aisle_boxes:
                if _obb_overlaps_3d(seat.seat_oriented_box, ab_box, tol_m=tol):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.AISLE_ENCROACHMENT,
                            element_id=seat.element_id,
                            message=f"Seat '{seat.seat_id}' encroaches into aisle solid '{ab_id}'.",
                        )
                    )

        # Stair/landing vs bay platform 3D SAT non-overlap
        for ab_id, ab_box in aisle_boxes:
            for plat in scene.row_platforms:
                if plat.prism is not None and _extruded_quad_strip_overlaps_obb_3d(plat.prism, ab_box, tol_m=tol):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.STAIR_PLATFORM_OVERLAP,
                            element_id=ab_id,
                            message=f"Aisle solid '{ab_id}' positively intersects platform '{plat.element_id}'.",
                        )
                    )

        # Intra-aisle radial continuity & step-step non-overlap along aisle local +Y (radial direction)
        segs: List[Tuple[str, float, float, OrientedBox3D]] = []
        if aisle.frame is not None:
            for ld in aisle.landings:
                if ld.oriented_box is not None:
                    r0 = (
                        (ld.oriented_box.center.x_m - aisle.frame.origin.x_m) * aisle.frame.y_axis.dx_m
                        + (ld.oriented_box.center.y_m - aisle.frame.origin.y_m) * aisle.frame.y_axis.dy_m
                    )
                    segs.append((ld.element_id, r0 - 0.5 * ld.oriented_box.size_y_m, r0 + 0.5 * ld.oriented_box.size_y_m, ld.oriented_box))
            for st in aisle.steps:
                if st.oriented_box is not None:
                    r0 = (
                        (st.oriented_box.center.x_m - aisle.frame.origin.x_m) * aisle.frame.y_axis.dx_m
                        + (st.oriented_box.center.y_m - aisle.frame.origin.y_m) * aisle.frame.y_axis.dy_m
                    )
                    segs.append((st.element_id, r0 - 0.5 * st.oriented_box.size_y_m, r0 + 0.5 * st.oriented_box.size_y_m, st.oriented_box))
        segs.sort(key=lambda item: item[1])
        for i in range(1, len(segs)):
            prev_id, _, prev_r_end, prev_box = segs[i - 1]
            curr_id, curr_r_start, _, curr_box = segs[i]
            if curr_r_start - prev_r_end > tol:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INFEASIBLE_STAIR,
                        element_id=curr_id,
                        message=(
                            f"Horizontal radial stair discontinuity in '{aisle.element_id}' between "
                            f"'{prev_id}' (r_end={prev_r_end:.4f} m) and '{curr_id}' (r_start={curr_r_start:.4f} m)."
                        ),
                    )
                )
            if _obb_overlaps_3d(prev_box, curr_box, tol_m=tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.STAIR_OVERLAP,
                        element_id=curr_id,
                        message=f"Aisle blocks '{prev_id}' and '{curr_id}' overlap in '{aisle.element_id}'.",
                    )
                )

    # 6. Capacity accounting & mutually exclusive built vs omitted seat IDs
    built_ids = {s.seat_id for s in scene.seats}
    omit_ids = {o.seat_id for o in scene.omitted_seats}
    if len(built_ids) != len(scene.seats) or len(omit_ids) != len(scene.omitted_seats) or (built_ids & omit_ids):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.CAPACITY_MISMATCH,
                element_id="CAPACITY_LEDGER",
                message="Built and omitted seat_id collections must be unique and mutually exclusive.",
            )
        )
    if not scene.capacity_summary.is_accounting_balanced or scene.capacity_summary.built_seats != len(scene.seats) or scene.capacity_summary.omitted_seats != len(scene.omitted_seats):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.CAPACITY_MISMATCH,
                element_id="CAPACITY_LEDGER",
                message="CapacitySummary does not balance requested == built + omitted against collections.",
            )
        )

    return tuple(issues)


def build_curved_arena_fixture(
    num_rows: int = 8,
    arc_sweep_deg: float = 90.0,
    num_aisles: Optional[int] = 2,
    staggered: bool = True,
    target_c_value_m: float = 0.12,
    include_torso_obstacles: bool = False,
    envelope_half_width_m: Optional[float] = None,
    plan_id: str = "curved_arena_fixture_v1",
) -> SightlineScenePlan:
    """Construct a complete curved/radial multi-aisle arena fixture using Phase 1 isocidomal solver."""
    params = SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=8.0,
        row_tread_m=0.85,
        stage_height_m=1.00,
        aps_height_above_stage_m=0.10,
        first_row_eye_above_aps_m=0.92,
        eye_height_m=1.12,
        head_top_offset_m=0.10,
        target_c_value_m=target_c_value_m,
        staggered=staggered,
        seat_width_m=0.50,
        target_focal_width_m=10.0,
    )
    study = solve_isocidomal_profile(params)
    cfg = CurvedLayoutConfig(
        arc_sweep_deg=arc_sweep_deg,
        center_y_m=0.0,
        num_aisles=num_aisles,
        max_seats_between_aisles=14,
        aisle_width_m=1.20,
        include_torso_obstacles=include_torso_obstacles,
        envelope_half_width_m=envelope_half_width_m,
    )
    return build_curved_seating_scene(study=study, config=cfg, plan_id=plan_id)
