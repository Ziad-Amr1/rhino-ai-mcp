"""Pure-Python deterministic straight seating layout generator and validator.

Translates Phase 1 SightlineStudyResult analytical outputs into traceable,
Rhino-independent 3D geometry specifications in meters. Distinguishes geometry
errors from Phase 1 analytical sightline warnings and refuses to fabricate
stair geometry when Phase 1 aisle-step decomposition is infeasible.
"""

import math
from typing import Dict, List, Optional, Set, Tuple

from sightline.formulas import solve_isocidomal_profile
from sightline.geometry_models import (
    COORDINATE_CONVENTION_SUMMARY,
    AisleLandingSpec,
    AisleSpec,
    AisleStepSpec,
    BoundingBox3D,
    CapacitySummary,
    FocalPointSpec,
    GeometryValidationIssue,
    HeadObstacleSpec,
    OmittedSeatRecord,
    Point3D,
    RowPlatformSpec,
    SeatingLayoutConfig,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    StageSpec,
    ValidationCategory,
    ValidationSeverity,
)
from sightline.models import ProvenanceTag, SightlineParameters, SightlineStudyResult

_TOL = 1e-9

_ASSUMPTIONS_DISCLAIMER: Tuple[str, ...] = (
    "Stage 2.1 generates Rhino-independent 3D geometry IR only; no RhinoCommon 3D ray intersection has been run yet.",
    "Split bay seating platforms and dedicated aisle channels are an analytical geometry IR representation, not a structural mandate for disconnected concrete slabs.",
    "Phase 1 centerline C-values alone do NOT prove 3D off-axis or oblique sightline clearance for all seats.",
    "Head/torso obstacle dimensions and architectural bay/aisle clearances are configurable unverified assumptions, not validated human anthropometry or local code clauses.",
    "Vertical-slice defaults represent a deterministic test fixture, not a universal indoor arena design standard.",
)


def _is_strict_int(val: object) -> bool:
    """Return True only for non-boolean int values."""
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_real(val: object) -> bool:
    """Return True only for finite real int/float values (excluding bool)."""
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _require_finite(**values: float) -> None:
    """Validate that all named arguments are finite real numbers (excluding bool)."""
    for name, val in values.items():
        if not _is_finite_real(val):
            raise ValueError(f"{name} must be a finite real number.")


def _row_tread_for_index(study: SightlineStudyResult, idx: int) -> float:
    """Return effective longitudinal tread depth for row index idx in meters."""
    rows = study.rows
    if idx >= 1:
        return rows[idx].distance_from_aps_m - rows[idx - 1].distance_from_aps_m
    if len(rows) >= 2:
        # Honor Zone 1 spacing when consecutive rows define a zone tread.
        return rows[1].distance_from_aps_m - rows[0].distance_from_aps_m
    return study.parameters.row_tread_m


def validate_layout_config(config: SeatingLayoutConfig, study: SightlineStudyResult) -> None:
    """Validate finiteness, positive dimensions, and row-tread packing fit."""
    if isinstance(config.seats_per_bay, bool) or not isinstance(config.seats_per_bay, int) or config.seats_per_bay < 1:
        raise ValueError("seats_per_bay must be an integer >= 1.")
    if isinstance(config.num_bays, bool) or not isinstance(config.num_bays, int) or config.num_bays not in (1, 2):
        raise ValueError("num_bays must be 1 or 2 for a straight single-aisle section.")

    numeric = {
        "aisle_width_m": config.aisle_width_m,
        "seat_depth_m": config.seat_depth_m,
        "seat_height_m": config.seat_height_m,
        "seat_pan_height_m": config.seat_pan_height_m,
        "seat_rear_clearance_m": config.seat_rear_clearance_m,
        "eye_offset_from_row_back_m": config.eye_offset_from_row_back_m,
        "platform_slab_thickness_m": config.platform_slab_thickness_m,
        "stage_depth_m": config.stage_depth_m,
        "head_depth_m": config.head_depth_m,
        "shoulder_width_m": config.shoulder_width_m,
        "torso_depth_m": config.torso_depth_m,
        "abs_tol_m": config.abs_tol_m,
    }
    if config.stage_width_m is not None:
        numeric["stage_width_m"] = config.stage_width_m
    _require_finite(**numeric)

    if config.aisle_width_m <= 0.0:
        raise ValueError("aisle_width_m must be positive.")
    if config.seat_depth_m <= 0.0:
        raise ValueError("seat_depth_m must be positive.")
    if config.seat_pan_height_m <= 0.0 or config.seat_height_m <= config.seat_pan_height_m:
        raise ValueError("0 < seat_pan_height_m < seat_height_m is required.")
    if config.seat_rear_clearance_m < 0.0:
        raise ValueError("seat_rear_clearance_m cannot be negative.")
    if config.eye_offset_from_row_back_m <= 0.0:
        raise ValueError("eye_offset_from_row_back_m must be positive.")
    if config.platform_slab_thickness_m <= 0.0:
        raise ValueError("platform_slab_thickness_m must be positive.")
    if config.stage_depth_m <= 0.0:
        raise ValueError("stage_depth_m must be positive.")
    if config.stage_width_m is not None and config.stage_width_m <= 0.0:
        raise ValueError("stage_width_m must be positive.")
    if config.head_depth_m <= 0.0 or config.shoulder_width_m <= 0.0 or config.torso_depth_m <= 0.0:
        raise ValueError("head_depth_m, shoulder_width_m, and torso_depth_m must be positive.")
    if config.abs_tol_m <= 0.0:
        raise ValueError("abs_tol_m must be positive.")
    if not study.rows:
        raise ValueError("SightlineStudyResult must contain at least one row.")

    for idx in range(len(study.rows)):
        tread_i = _row_tread_for_index(study, idx)
        if tread_i <= 0.0:
            raise ValueError(f"Row {idx + 1} has non-positive tread depth ({tread_i:.4f} m).")
        if (config.seat_depth_m + config.seat_rear_clearance_m) > (tread_i + _TOL):
            raise ValueError(
                f"Row {idx + 1} tread ({tread_i:.3f} m) cannot accommodate seat_depth_m + "
                f"seat_rear_clearance_m ({config.seat_depth_m + config.seat_rear_clearance_m:.3f} m)."
            )
        if config.eye_offset_from_row_back_m >= (tread_i - _TOL):
            raise ValueError(
                f"eye_offset_from_row_back_m ({config.eye_offset_from_row_back_m:.3f} m) "
                f"must be strictly less than Row {idx + 1} tread ({tread_i:.3f} m)."
            )


def _check_positive_box(
    bbox: BoundingBox3D,
    element_id: str,
    issues: List[GeometryValidationIssue],
    label: str,
    min_extent_m: float = _TOL,
) -> None:
    """Append INVALID_DIMENSION if bbox is invalid or thinner than min_extent_m."""
    if (
        not bbox.is_valid
        or bbox.size_x_m <= min_extent_m
        or bbox.size_y_m <= min_extent_m
        or bbox.size_z_m <= min_extent_m
    ):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.INVALID_DIMENSION,
                element_id=element_id,
                message=f"{label} '{element_id}' has invalid or degenerate bounding box.",
            )
        )


def _check_finite_point(
    pt: Point3D,
    element_id: str,
    issues: List[GeometryValidationIssue],
    label: str,
) -> None:
    """Append INVALID_DIMENSION if any coordinate of pt is non-finite or bool."""
    if not (_is_finite_real(pt.x_m) and _is_finite_real(pt.y_m) and _is_finite_real(pt.z_m)):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.INVALID_DIMENSION,
                element_id=element_id,
                message=f"{label} '{element_id}' contains non-finite point coordinates.",
            )
        )


def _rect_overlap_xy(a: BoundingBox3D, x_min: float, x_max: float, y_min: float, y_max: float, tol: float) -> bool:
    """Return True if bounding box a overlaps 2D XY rectangle strictly beyond tol."""
    if not a.is_valid:
        return False
    ox = min(a.max_pt.x_m, x_max) - max(a.min_pt.x_m, x_min)
    oy = min(a.max_pt.y_m, y_max) - max(a.min_pt.y_m, y_min)
    return (ox > tol) and (oy > tol)


def validate_scene_plan(scene: SightlineScenePlan) -> Tuple[GeometryValidationIssue, ...]:
    """Validate 3D geometry invariants independently of analytical sightline results."""
    issues: List[GeometryValidationIssue] = []
    raw_tol = scene.layout_config.abs_tol_m
    if not _is_finite_real(raw_tol) or float(raw_tol) <= 0.0:
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.INVALID_DIMENSION,
                element_id="LAYOUT_CONFIG",
                message="layout_config.abs_tol_m must be a positive finite real number.",
            )
        )
        tol = 1e-3
    else:
        tol = float(raw_tol)

    valid_bay_sides = ("PLAN_LEFT", "PLAN_RIGHT")
    study_rows = scene.study_result.rows
    study_row_map = {r.row_number: r for r in study_rows}
    study_params = scene.study_result.parameters

    # 1. Duplicate element_id and duplicate built seat_id checks
    seen_ids: Set[str] = set()
    all_ids: List[str] = [scene.stage.element_id]
    all_ids.extend(fp.element_id for fp in scene.focal_points)
    all_ids.extend(plat.element_id for plat in scene.row_platforms)
    for aisle in scene.aisles:
        all_ids.append(aisle.element_id)
        all_ids.extend(ld.element_id for ld in aisle.landings)
        all_ids.extend(st.element_id for st in aisle.steps)
    for seat in scene.seats:
        all_ids.append(seat.element_id)
        all_ids.append(seat.head_obstacle.element_id)
    all_ids.extend(ray.element_id for ray in scene.rays)

    for eid in all_ids:
        if eid in seen_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.DUPLICATE_ID,
                    element_id=eid,
                    message=f"Duplicate element_id '{eid}' detected in scene plan.",
                )
            )
        seen_ids.add(eid)

    seen_seat_ids: Set[str] = set()
    for seat in scene.seats:
        if seat.seat_id in seen_seat_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.DUPLICATE_ID,
                    element_id=seat.element_id,
                    message=f"Duplicate built seat_id '{seat.seat_id}' detected in scene plan.",
                )
            )
        seen_seat_ids.add(seat.seat_id)

    # 2. Bounding-box, finite point, focal point, and aisle extent checks
    _check_positive_box(scene.stage.bbox, scene.stage.element_id, issues, "Stage", min_extent_m=tol)
    _check_finite_point(scene.stage.apron_center, scene.stage.element_id, issues, "StageApronCenter")
    focal_ids: Set[str] = set()
    for fp in scene.focal_points:
        _check_finite_point(fp.point, fp.element_id, issues, "FocalPoint")
        focal_ids.add(fp.element_id)

    for aisle in scene.aisles:
        vals_ok = (
            _is_finite_real(aisle.x_min_m)
            and _is_finite_real(aisle.x_max_m)
            and _is_finite_real(aisle.width_m)
            and _is_finite_real(aisle.y_start_m)
            and _is_finite_real(aisle.y_end_m)
        )
        if (
            not vals_ok
            or (aisle.x_max_m - aisle.x_min_m) <= tol
            or (aisle.y_end_m - aisle.y_start_m) <= tol
            or abs((aisle.x_max_m - aisle.x_min_m) - aisle.width_m) > tol
        ):
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=aisle.element_id,
                    message=f"Aisle '{aisle.element_id}' has invalid or inconsistent dimensions.",
                )
            )

    # 3. Row ordering, platform completeness, scalar/bbox consistency, non-overlap & aisle clearance
    for i in range(1, len(study_rows)):
        if study_rows[i].distance_from_aps_m <= study_rows[i - 1].distance_from_aps_m + tol:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.ROW_ORDER_ERROR,
                    element_id=f"ROW_{study_rows[i].row_number:02d}",
                    message=(
                        f"Row {study_rows[i].row_number} distance ({study_rows[i].distance_from_aps_m:.3f} m) "
                        f"is not strictly greater than Row {study_rows[i - 1].row_number} "
                        f"({study_rows[i - 1].distance_from_aps_m:.3f} m)."
                    ),
                )
            )

    plat_by_key: Dict[Tuple[int, int], RowPlatformSpec] = {}
    plats_by_bay: Dict[int, List[RowPlatformSpec]] = {}
    for plat in scene.row_platforms:
        _check_positive_box(plat.bbox, plat.element_id, issues, "RowPlatform", min_extent_m=tol)
        scalars_ok = (
            _is_strict_int(plat.row_number)
            and _is_strict_int(plat.bay_index)
            and plat.bay_side in valid_bay_sides
            and _is_finite_real(plat.y_front_m)
            and _is_finite_real(plat.y_back_m)
            and _is_finite_real(plat.floor_z_m)
            and _is_finite_real(plat.slab_thickness_m)
            and plat.slab_thickness_m > tol
            and plat.y_back_m > plat.y_front_m + tol
        )
        bbox_matches = (
            scalars_ok
            and plat.bbox.is_valid
            and abs(plat.bbox.min_pt.y_m - plat.y_front_m) <= tol
            and abs(plat.bbox.max_pt.y_m - plat.y_back_m) <= tol
            and abs(plat.bbox.max_pt.z_m - plat.floor_z_m) <= tol
            and abs(plat.bbox.min_pt.z_m - (plat.floor_z_m - plat.slab_thickness_m)) <= tol
        )
        if not bbox_matches:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=plat.element_id,
                    message=f"Row platform '{plat.element_id}' has invalid scalars, bay_side, or scalar/bbox mismatch.",
                )
            )
        key = (plat.row_number, plat.bay_index)
        if key in plat_by_key:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                    element_id=plat.element_id,
                    message=f"Duplicate platform mapping for row={plat.row_number}, bay={plat.bay_index}.",
                )
            )
        else:
            plat_by_key[key] = plat
        plats_by_bay.setdefault(plat.bay_index, []).append(plat)

        for aisle in scene.aisles:
            if _rect_overlap_xy(plat.bbox, aisle.x_min_m, aisle.x_max_m, aisle.y_start_m, aisle.y_end_m, tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.AISLE_ENCROACHMENT,
                        element_id=plat.element_id,
                        message=(
                            f"Row platform '{plat.element_id}' encroaches into aisle '{aisle.element_id}' channel."
                        ),
                    )
                )

    expected_plat_keys = {
        (r.row_number, b)
        for r in study_rows
        for b in range(1, scene.layout_config.num_bays + 1)
    }
    for missing_key in sorted(expected_plat_keys - set(plat_by_key.keys())):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                element_id=f"ROW_{missing_key[0]:02d}_B{missing_key[1]}_PLATFORM",
                message=f"Missing row platform for Row {missing_key[0]}, Bay {missing_key[1]}.",
            )
        )
    for extra_key in sorted(set(plat_by_key.keys()) - expected_plat_keys):
        extra_plat = plat_by_key[extra_key]
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                element_id=extra_plat.element_id,
                message=f"Unexpected row platform '{extra_plat.element_id}' for row={extra_key[0]}, bay={extra_key[1]}.",
            )
        )

    for bay_idx in sorted(plats_by_bay):
        sorted_bay_plats = sorted(plats_by_bay[bay_idx], key=lambda p: p.row_number)
        for i in range(1, len(sorted_bay_plats)):
            prev_p = sorted_bay_plats[i - 1]
            curr_p = sorted_bay_plats[i]
            if curr_p.y_front_m < prev_p.y_back_m - tol or prev_p.bbox.overlaps(curr_p.bbox, tol_m=tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.ROW_ORDER_ERROR,
                        element_id=curr_p.element_id,
                        message=(
                            f"Row platform {curr_p.element_id} overlaps or precedes {prev_p.element_id}."
                        ),
                    )
                )
            elif curr_p.y_front_m > prev_p.y_back_m + tol:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.ROW_ORDER_ERROR,
                        element_id=curr_p.element_id,
                        message=(
                            f"Row platform {curr_p.element_id} has longitudinal gap of "
                            f"{(curr_p.y_front_m - prev_p.y_back_m) * 1000.0:.1f} mm after {prev_p.element_id}."
                        ),
                    )
                )

    for idx, plat in enumerate(scene.row_platforms):
        for other in scene.row_platforms[idx + 1:]:
            if plat.bbox.overlaps(other.bbox, tol_m=tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.ROW_ORDER_ERROR,
                        element_id=plat.element_id,
                        message=f"Row platform '{plat.element_id}' overlaps '{other.element_id}' in 3D.",
                    )
                )

    # 4. Seat/obstacle validity, referential links, containment, pairwise overlap & 2D aisle clearance
    for idx, seat in enumerate(scene.seats):
        _check_positive_box(seat.seat_bbox, seat.element_id, issues, "Seat", min_extent_m=tol)
        _check_positive_box(seat.head_obstacle.bbox, seat.head_obstacle.element_id, issues, "HeadObstacle", min_extent_m=tol)
        if seat.head_obstacle.torso_bbox is not None:
            _check_positive_box(
                seat.head_obstacle.torso_bbox,
                f"{seat.head_obstacle.element_id}_TORSO",
                issues,
                "TorsoObstacle",
                min_extent_m=tol,
            )
        _check_finite_point(seat.seat_center, seat.element_id, issues, "SeatCenter")
        _check_finite_point(seat.eye_point, seat.element_id, issues, "EyePoint")
        _check_finite_point(seat.head_obstacle.center, seat.head_obstacle.element_id, issues, "HeadCenter")

        if (
            seat.bay_side not in valid_bay_sides
            or seat.head_obstacle.seat_id != seat.seat_id
            or seat.head_obstacle.row_number != seat.row_number
        ):
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                    element_id=seat.element_id,
                    message=f"Seat '{seat.seat_id}' has invalid bay_side or mismatched HeadObstacle reference.",
                )
            )

        plat = plat_by_key.get((seat.row_number, seat.bay_index))
        if plat is None:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.PLATFORM_CONTAINMENT_ERROR,
                    element_id=seat.element_id,
                    message=f"Seat '{seat.seat_id}' has no matching platform for row={seat.row_number}, bay={seat.bay_index}.",
                )
            )
        elif seat.seat_bbox.is_valid:
            if (
                seat.seat_bbox.min_pt.x_m < plat.bbox.min_pt.x_m - tol
                or seat.seat_bbox.max_pt.x_m > plat.bbox.max_pt.x_m + tol
                or seat.seat_bbox.min_pt.y_m < plat.y_front_m - tol
                or seat.seat_bbox.max_pt.y_m > plat.y_back_m + tol
                or abs(seat.seat_bbox.min_pt.z_m - plat.floor_z_m) > tol
            ):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.PLATFORM_CONTAINMENT_ERROR,
                        element_id=seat.element_id,
                        message=(
                            f"Seat '{seat.seat_id}' is not contained on platform '{plat.element_id}' "
                            f"within floor/XY tolerance."
                        ),
                    )
                )

        for other in scene.seats[idx + 1:]:
            if seat.seat_bbox.overlaps(other.seat_bbox, tol_m=tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.SEAT_OVERLAP,
                        element_id=seat.element_id,
                        message=f"Seat '{seat.seat_id}' overlaps '{other.seat_id}'.",
                    )
                )
        for aisle in scene.aisles:
            if _rect_overlap_xy(seat.seat_bbox, aisle.x_min_m, aisle.x_max_m, aisle.y_start_m, aisle.y_end_m, tol):
                overlap_x = min(seat.seat_bbox.max_pt.x_m, aisle.x_max_m) - max(seat.seat_bbox.min_pt.x_m, aisle.x_min_m)
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.AISLE_ENCROACHMENT,
                        element_id=seat.element_id,
                        message=(
                            f"Seat '{seat.seat_id}' encroaches into aisle '{aisle.element_id}' "
                            f"[{aisle.x_min_m:.3f}, {aisle.x_max_m:.3f}] by {overlap_x * 1000.0:.1f} mm."
                        ),
                    )
                )

    for ray in scene.rays:
        _check_finite_point(ray.origin_eye, ray.element_id, issues, "RayOrigin")
        _check_finite_point(ray.target_focal, ray.element_id, issues, "RayTarget")
        if not _is_finite_real(ray.length_m) or ray.length_m <= tol:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INVALID_DIMENSION,
                    element_id=ray.element_id,
                    message=f"Ray '{ray.element_id}' has invalid or non-positive length.",
                )
            )
        if ray.seat_id not in seen_seat_ids or ray.focal_point_id not in focal_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                    element_id=ray.element_id,
                    message=(
                        f"Ray '{ray.element_id}' references missing seat_id '{ray.seat_id}' "
                        f"or focal_point_id '{ray.focal_point_id}'."
                    ),
                )
            )

    # 5. Stair feasibility, landing/step scalar/bbox consistency, non-overlap & horizontal continuity
    all_steps: List[AisleStepSpec] = []
    all_landings: List[AisleLandingSpec] = []
    steps_by_row: Dict[int, List[AisleStepSpec]] = {}
    for aisle in scene.aisles:
        for ld in aisle.landings:
            all_landings.append(ld)
            _check_positive_box(ld.bbox, ld.element_id, issues, "AisleLanding", min_extent_m=tol)
            if ld.aisle_id != aisle.element_id or ld.row_number not in study_row_map:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                        element_id=ld.element_id,
                        message=f"Aisle landing '{ld.element_id}' has invalid aisle_id or row_number reference.",
                    )
                )
            if (
                not _is_finite_real(ld.floor_z_m)
                or not _is_finite_real(ld.slab_thickness_m)
                or ld.slab_thickness_m <= tol
                or (
                    ld.bbox.is_valid
                    and (
                        abs(ld.bbox.max_pt.z_m - ld.floor_z_m) > tol
                        or abs(ld.bbox.size_z_m - ld.slab_thickness_m) > tol
                    )
                )
            ):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INVALID_DIMENSION,
                        element_id=ld.element_id,
                        message=f"Aisle landing '{ld.element_id}' has invalid elevation/slab thickness or bbox mismatch.",
                    )
                )
            for plat in scene.row_platforms:
                if ld.bbox.overlaps(plat.bbox, tol_m=tol):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.STAIR_PLATFORM_OVERLAP,
                            element_id=ld.element_id,
                            message=f"Aisle landing '{ld.element_id}' overlaps platform '{plat.element_id}' in 3D.",
                        )
                    )

        for st in aisle.steps:
            all_steps.append(st)
            _check_positive_box(st.bbox, st.element_id, issues, "AisleStep", min_extent_m=tol)
            steps_by_row.setdefault(st.row_number, []).append(st)
            if st.aisle_id != aisle.element_id or st.row_number not in study_row_map:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.REFERENCE_INTEGRITY_ERROR,
                        element_id=st.element_id,
                        message=f"Aisle step '{st.element_id}' has invalid aisle_id or row_number reference.",
                    )
                )
            if (
                not _is_finite_real(st.riser_m)
                or not _is_finite_real(st.going_m)
                or st.riser_m <= tol
                or (st.bbox.is_valid and abs(st.bbox.size_y_m - st.going_m) > tol)
                or (st.bbox.is_valid and st.bbox.size_z_m < st.riser_m - tol)
            ):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INVALID_DIMENSION,
                        element_id=st.element_id,
                        message=f"Aisle step '{st.element_id}' has invalid riser/going or bbox mismatch.",
                    )
                )
            elif (
                st.going_m < study_params.min_aisle_going_m - tol
                or st.riser_m < study_params.min_aisle_riser_m - tol
                or st.riser_m > study_params.max_aisle_riser_m + tol
            ):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INFEASIBLE_STAIR,
                        element_id=st.element_id,
                        message=(
                            f"Aisle step '{st.element_id}' violates stair bounds "
                            f"(riser={st.riser_m:.4f} m, going={st.going_m:.4f} m < min {study_params.min_aisle_going_m:.4f} m)."
                        ),
                    )
                )
            for plat in scene.row_platforms:
                if st.bbox.overlaps(plat.bbox, tol_m=tol):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.STAIR_PLATFORM_OVERLAP,
                            element_id=st.element_id,
                            message=f"Aisle step '{st.element_id}' overlaps platform '{plat.element_id}' in 3D.",
                        )
                    )

        if all(r.aisle_steps.feasible for r in study_rows) and (aisle.landings or aisle.steps):
            spans = sorted(
                [(elem.bbox.min_pt.y_m, elem.bbox.max_pt.y_m) for elem in (*aisle.landings, *aisle.steps)],
                key=lambda s: (s[0], s[1]),
            )
            cursor = spans[0][0]
            if cursor > aisle.y_start_m + tol:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INFEASIBLE_STAIR,
                        element_id=aisle.element_id,
                        message=(
                            f"Aisle '{aisle.element_id}' lacks Row 1 landing coverage from "
                            f"y={aisle.y_start_m:.3f} to {cursor:.3f}."
                        ),
                    )
                )
            for seg_start, seg_end in spans:
                if seg_start > cursor + tol:
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.INFEASIBLE_STAIR,
                            element_id=aisle.element_id,
                            message=(
                                f"Aisle '{aisle.element_id}' has longitudinal continuity gap "
                                f"from y={cursor:.3f} to {seg_start:.3f}."
                            ),
                        )
                    )
                if seg_end > cursor:
                    cursor = seg_end
            if cursor < aisle.y_end_m - tol:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INFEASIBLE_STAIR,
                        element_id=aisle.element_id,
                        message=(
                            f"Aisle '{aisle.element_id}' ends prematurely at y={cursor:.3f} "
                            f"before aisle end {aisle.y_end_m:.3f}."
                        ),
                    )
                )

    for row in study_rows:
        if not row.aisle_steps.feasible:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.INFEASIBLE_STAIR,
                    element_id=f"AISLE_ROW_{row.row_number:02d}",
                    message=f"No stair steps generated for Row {row.row_number}: {row.aisle_steps.reason}",
                )
            )
            if row.row_number in steps_by_row:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.INFEASIBLE_STAIR,
                        element_id=f"AISLE_ROW_{row.row_number:02d}",
                        message=f"Infeasible Row {row.row_number} improperly contains fabricated stair geometry.",
                    )
                )

    aisle_solids: List[Tuple[str, BoundingBox3D]] = [
        (ld.element_id, ld.bbox) for ld in all_landings
    ] + [
        (step.element_id, step.bbox) for step in all_steps
    ]
    for idx, (eid_a, box_a) in enumerate(aisle_solids):
        for eid_b, box_b in aisle_solids[idx + 1:]:
            if box_a.overlaps(box_b, tol_m=tol):
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.STAIR_OVERLAP,
                        element_id=eid_a,
                        message=f"Aisle solid '{eid_a}' overlaps '{eid_b}'.",
                    )
                )

    # 6. OmittedSeatRecord validity & authoritative CapacitySummary verification
    omitted_ids: Set[str] = set()
    for rec in scene.omitted_seats:
        rec_valid = (
            isinstance(rec.seat_id, str)
            and bool(rec.seat_id.strip())
            and _is_strict_int(rec.row_number)
            and rec.row_number in study_row_map
            and _is_strict_int(rec.bay_index)
            and 1 <= rec.bay_index <= scene.layout_config.num_bays
            and rec.bay_side in valid_bay_sides
            and _is_strict_int(rec.seat_index_in_bay)
            and 1 <= rec.seat_index_in_bay <= scene.layout_config.seats_per_bay
            and isinstance(rec.reason, str)
            and bool(rec.reason.strip())
            and isinstance(rec.policy_flag, str)
            and bool(rec.policy_flag.strip())
            and _is_finite_real(rec.nominal_x_center_m)
        )
        if not rec_valid:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.CAPACITY_MISMATCH,
                    element_id=rec.seat_id if rec.seat_id else "OMITTED_SEAT_RECORD",
                    message=f"Invalid OmittedSeatRecord fields for '{rec.seat_id}'.",
                )
            )
        if rec.seat_id in omitted_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.CAPACITY_MISMATCH,
                    element_id=rec.seat_id,
                    message=f"Duplicate omitted seat_id '{rec.seat_id}' detected.",
                )
            )
        omitted_ids.add(rec.seat_id)

    cap = scene.capacity_summary
    expected_requested = len(study_rows) * scene.layout_config.num_bays * scene.layout_config.seats_per_bay
    derived = CapacitySummary.from_scene_data(expected_requested, scene.seats, scene.omitted_seats)
    overlap_ids = seen_seat_ids & omitted_ids

    if (
        not cap.is_accounting_balanced
        or cap.requested_seats != expected_requested
        or cap.built_seats != len(scene.seats)
        or cap.omitted_seats != len(scene.omitted_seats)
        or dict(cap.omission_breakdown) != dict(derived.omission_breakdown)
        or len(seen_seat_ids) != len(scene.seats)
        or len(omitted_ids) != len(scene.omitted_seats)
        or bool(overlap_ids)
    ):
        issues.append(
            GeometryValidationIssue(
                severity=ValidationSeverity.ERROR,
                category=ValidationCategory.CAPACITY_MISMATCH,
                element_id="CAPACITY_LEDGER",
                message=(
                    f"Capacity accounting mismatch: requested={cap.requested_seats} "
                    f"(expected {expected_requested}), built={cap.built_seats} (unique={len(seen_seat_ids)}), "
                    f"omitted={cap.omitted_seats} (unique={len(omitted_ids)}), "
                    f"breakdown={dict(cap.omission_breakdown)} vs derived={dict(derived.omission_breakdown)}, "
                    f"colliding_ids={sorted(overlap_ids)}."
                ),
            )
        )

    return tuple(issues)


def _compute_bay_seats_x(
    bay_index: int,
    row_number: int,
    seats_per_bay: int,
    seat_width_m: float,
    x_aisle_min_m: float,
    x_aisle_max_m: float,
    num_bays: int,
    staggered: bool,
    stagger_trim_outer_seat: bool,
) -> Tuple[str, float, List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Return (bay_side, stagger_offset_m, retained_centers, omitted_centers)."""
    is_stagger_row = staggered and (row_number % 2 == 0)
    half_stagger = (seat_width_m / 2.0) if is_stagger_row else 0.0
    trim_outer = bool(is_stagger_row and stagger_trim_outer_seat and seats_per_bay > 1)
    count = (seats_per_bay - 1) if trim_outer else seats_per_bay

    centers: List[Tuple[int, float]] = []
    omitted: List[Tuple[int, float]] = []
    if num_bays == 2 and bay_index == 1:
        bay_side = "PLAN_LEFT"
        for s in range(1, seats_per_bay + 1):
            x_c = x_aisle_min_m - ((s - 0.5) * seat_width_m) - half_stagger
            if s <= count:
                centers.append((s, x_c))
            else:
                omitted.append((s, x_c))
        return bay_side, -half_stagger, centers, omitted

    bay_side = "PLAN_RIGHT"
    for s in range(1, seats_per_bay + 1):
        x_c = x_aisle_max_m + ((s - 0.5) * seat_width_m) + half_stagger
        if s <= count:
            centers.append((s, x_c))
        else:
            omitted.append((s, x_c))
    return bay_side, half_stagger, centers, omitted


def build_straight_seating_scene(
    study: SightlineStudyResult,
    config: Optional[SeatingLayoutConfig] = None,
    plan_id: str = "straight_section_v1",
) -> SightlineScenePlan:
    """Build a traceable, Rhino-independent 3D straight seating section scene IR."""
    cfg = config if config is not None else SeatingLayoutConfig()
    validate_layout_config(cfg, study)

    params = study.parameters
    seat_w = params.seat_width_m
    bay_w = cfg.seats_per_bay * seat_w

    if cfg.num_bays == 2:
        x_aisle_min = -cfg.aisle_width_m / 2.0
        x_aisle_max = cfg.aisle_width_m / 2.0
        base_x_min = x_aisle_min - bay_w
        base_x_max = x_aisle_max + bay_w
    else:
        x_aisle_min = -cfg.aisle_width_m
        x_aisle_max = 0.0
        base_x_min = x_aisle_min
        base_x_max = bay_w

    has_even_row = any(r.row_number % 2 == 0 for r in study.rows)
    extra_x = (seat_w / 2.0) if (params.staggered and (not cfg.stagger_trim_outer_seat or cfg.seats_per_bay == 1) and has_even_row) else 0.0
    plat_x_min = base_x_min - (extra_x if cfg.num_bays == 2 else 0.0)
    plat_x_max = base_x_max + extra_x
    total_seating_w = plat_x_max - plat_x_min

    stage_w = cfg.stage_width_m if cfg.stage_width_m is not None else max(params.target_focal_width_m, total_seating_w)
    stage_x_center = (plat_x_min + plat_x_max) / 2.0 if cfg.num_bays == 1 else 0.0
    stage_z_min = 0.0 if params.stage_height_m > _TOL else (params.stage_height_m - cfg.platform_slab_thickness_m)
    stage_z_max = params.stage_height_m

    stage = StageSpec(
        element_id="STAGE_01",
        bbox=BoundingBox3D(
            min_pt=Point3D(stage_x_center - stage_w / 2.0, -cfg.stage_depth_m, stage_z_min),
            max_pt=Point3D(stage_x_center + stage_w / 2.0, 0.0, stage_z_max),
        ),
        apron_center=Point3D(stage_x_center, 0.0, params.stage_height_m),
        width_m=stage_w,
        depth_m=cfg.stage_depth_m,
        height_m=params.stage_height_m,
        metadata={
            "plan_id": plan_id,
            "stage_height_m": params.stage_height_m,
        },
    )

    focal_pt = FocalPointSpec(
        element_id="FOCAL_APS_01",
        label="Stage Front Apron APS",
        point=Point3D(stage_x_center, 0.0, params.aps_elevation_m),
        metadata={
            "plan_id": plan_id,
            "aps_height_above_stage_m": params.aps_height_above_stage_m,
        },
    )

    # Split bay seating platforms (Option 1A: dedicated aisle channel [x_aisle_min, x_aisle_max])
    platforms: List[RowPlatformSpec] = []
    plat_lookup: Dict[Tuple[int, int], RowPlatformSpec] = {}
    bay_platform_bounds: List[Tuple[int, str, float, float]] = (
        [(1, "PLAN_LEFT", plat_x_min, x_aisle_min), (2, "PLAN_RIGHT", x_aisle_max, plat_x_max)]
        if cfg.num_bays == 2
        else [(1, "PLAN_RIGHT", x_aisle_max, plat_x_max)]
    )
    prev_y_back: Optional[float] = None
    for idx, row in enumerate(study.rows):
        tread_i = _row_tread_for_index(study, idx)
        y_back = row.distance_from_aps_m + cfg.eye_offset_from_row_back_m
        y_front = y_back - tread_i if prev_y_back is None else prev_y_back
        prev_y_back = y_back
        for bay_idx, b_side, bx_min, bx_max in bay_platform_bounds:
            plat_bbox = BoundingBox3D(
                min_pt=Point3D(bx_min, y_front, row.floor_elevation_global_m - cfg.platform_slab_thickness_m),
                max_pt=Point3D(bx_max, y_back, row.floor_elevation_global_m),
            )
            plat = RowPlatformSpec(
                element_id=f"ROW_{row.row_number:02d}_B{bay_idx}_PLATFORM",
                row_number=row.row_number,
                y_front_m=y_front,
                y_back_m=y_back,
                floor_z_m=row.floor_elevation_global_m,
                slab_thickness_m=cfg.platform_slab_thickness_m,
                row_elevation_rise_m=row.row_elevation_rise_m,
                bbox=plat_bbox,
                bay_index=bay_idx,
                bay_side=b_side,
                metadata={
                    "row": row.row_number,
                    "bay": bay_idx,
                    "bay_side": b_side,
                    "tread_m": tread_i,
                    "rake_angle_deg": round(row.rake_angle_deg, 4),
                },
            )
            platforms.append(plat)
            plat_lookup[(row.row_number, bay_idx)] = plat

    # Aisle landings & grounded solid stair steps (strictly gated on feasible AisleStepDecomposition)
    next_step_entry_y: Dict[int, float] = {}
    for idx in range(1, len(study.rows)):
        row = study.rows[idx]
        decomp = row.aisle_steps
        if (
            decomp.feasible
            and decomp.aisle_steps_per_row not in (None, 0)
            and decomp.aisle_step_going_m is not None
        ):
            k = decomp.aisle_steps_per_row
            going = decomp.aisle_step_going_m
            y_front_curr = plat_lookup[(row.row_number, 1)].y_front_m
            next_step_entry_y[idx] = y_front_curr - (k - 1) * going

    landings: List[AisleLandingSpec] = []
    steps: List[AisleStepSpec] = []

    r1_row = study.rows[0]
    r1_plat = plat_lookup[(r1_row.row_number, 1)]
    r1_y_end = next_step_entry_y.get(1, r1_plat.y_back_m)
    if r1_y_end > r1_plat.y_front_m + _TOL:
        landings.append(
            AisleLandingSpec(
                element_id=f"AISLE_01_R{r1_row.row_number:02d}_LANDING",
                aisle_id="AISLE_01",
                row_number=r1_row.row_number,
                floor_z_m=r1_row.floor_elevation_global_m,
                slab_thickness_m=cfg.platform_slab_thickness_m,
                bbox=BoundingBox3D(
                    min_pt=Point3D(x_aisle_min, r1_plat.y_front_m, r1_row.floor_elevation_global_m - cfg.platform_slab_thickness_m),
                    max_pt=Point3D(x_aisle_max, r1_y_end, r1_row.floor_elevation_global_m),
                ),
                metadata={"row": r1_row.row_number, "kind": "row1_entry_landing"},
            )
        )

    for idx in range(1, len(study.rows)):
        row = study.rows[idx]
        decomp = row.aisle_steps
        if not decomp.feasible:
            continue
        row_plat = plat_lookup[(row.row_number, 1)]
        if decomp.aisle_steps_per_row in (None, 0):
            y_end = next_step_entry_y.get(idx + 1, row_plat.y_back_m)
            if y_end > row_plat.y_front_m + _TOL:
                landings.append(
                    AisleLandingSpec(
                        element_id=f"AISLE_01_R{row.row_number:02d}_LANDING",
                        aisle_id="AISLE_01",
                        row_number=row.row_number,
                        floor_z_m=row.floor_elevation_global_m,
                        slab_thickness_m=cfg.platform_slab_thickness_m,
                        bbox=BoundingBox3D(
                            min_pt=Point3D(x_aisle_min, row_plat.y_front_m, row.floor_elevation_global_m - cfg.platform_slab_thickness_m),
                            max_pt=Point3D(x_aisle_max, y_end, row.floor_elevation_global_m),
                        ),
                        metadata={"row": row.row_number, "kind": "flat_transition_landing"},
                    )
                )
            continue

        assert decomp.aisle_step_riser_m is not None and decomp.aisle_step_going_m is not None
        k = decomp.aisle_steps_per_row
        riser = decomp.aisle_step_riser_m
        going = decomp.aisle_step_going_m
        prev_z = study.rows[idx - 1].floor_elevation_global_m
        y_front_curr = row_plat.y_front_m
        next_entry_y = next_step_entry_y.get(idx + 1, row_plat.y_back_m)

        for j in range(1, k + 1):
            y_min = y_front_curr - (k - j) * going
            if j == k:
                y_max = next_entry_y
            else:
                y_max = y_min + going
            z_bot = prev_z - cfg.platform_slab_thickness_m
            z_top = prev_z + j * riser
            step_id = f"AISLE_01_R{row.row_number:02d}_STEP_{j:02d}"
            steps.append(
                AisleStepSpec(
                    element_id=step_id,
                    aisle_id="AISLE_01",
                    row_number=row.row_number,
                    step_index=j,
                    is_intermediate=(j < k),
                    riser_m=riser,
                    going_m=y_max - y_min,
                    bbox=BoundingBox3D(
                        min_pt=Point3D(x_aisle_min, y_min, z_bot),
                        max_pt=Point3D(x_aisle_max, y_max, z_top),
                    ),
                    metadata={
                        "row": row.row_number,
                        "step_index": j,
                        "total_steps_for_row": k,
                        "is_intermediate": j < k,
                        "grounded_soffit_z_m": z_bot,
                    },
                )
            )

    aisle = AisleSpec(
        element_id="AISLE_01",
        x_min_m=x_aisle_min,
        x_max_m=x_aisle_max,
        width_m=cfg.aisle_width_m,
        y_start_m=platforms[0].y_front_m,
        y_end_m=platforms[-1].y_back_m,
        steps=tuple(steps),
        landings=tuple(landings),
        metadata={"num_steps": len(steps), "num_landings": len(landings)},
    )

    # Seats and head obstacles
    seats: List[SeatInstance] = []
    omitted_records: List[OmittedSeatRecord] = []
    seat_map: Dict[str, SeatInstance] = {}
    head_height_m = 2.0 * params.head_top_offset_m
    half_seat_w = seat_w / 2.0
    half_head_w = params.head_width_m / 2.0
    half_head_d = cfg.head_depth_m / 2.0

    for idx, row in enumerate(study.rows):
        plat = plat_lookup[(row.row_number, 1)]
        y_eye = row.distance_from_aps_m
        y_seat_max = plat.y_back_m - cfg.seat_rear_clearance_m
        y_seat_min = y_seat_max - cfg.seat_depth_m
        y_seat_center = (y_seat_min + y_seat_max) / 2.0
        z_floor = row.floor_elevation_global_m
        z_eye = row.eye_elevation_global_m
        z_crown = z_eye + params.head_top_offset_m

        for bay_idx in range(1, cfg.num_bays + 1):
            bay_side, stagger_dx, seat_xs, omitted_xs = _compute_bay_seats_x(
                bay_index=bay_idx,
                row_number=row.row_number,
                seats_per_bay=cfg.seats_per_bay,
                seat_width_m=seat_w,
                x_aisle_min_m=x_aisle_min,
                x_aisle_max_m=x_aisle_max,
                num_bays=cfg.num_bays,
                staggered=params.staggered,
                stagger_trim_outer_seat=cfg.stagger_trim_outer_seat,
            )
            for s_omit_idx, x_omit_c in omitted_xs:
                omit_id = f"R{row.row_number:02d}_B{bay_idx}_S{s_omit_idx:02d}"
                omitted_records.append(
                    OmittedSeatRecord(
                        seat_id=omit_id,
                        row_number=row.row_number,
                        bay_index=bay_idx,
                        bay_side=bay_side,
                        seat_index_in_bay=s_omit_idx,
                        reason=(
                            f"Outer seat trimmed on staggered even row {row.row_number} "
                            f"to maintain fixed nominal bay envelope (stagger_trim_outer_seat=True)."
                        ),
                        policy_flag="stagger_trim_outer_seat",
                        nominal_x_center_m=x_omit_c,
                        metadata={
                            "row": row.row_number,
                            "bay": bay_idx,
                            "bay_side": bay_side,
                            "stagger_offset_m": stagger_dx,
                        },
                    )
                )
            for s_idx, x_c in seat_xs:
                seat_id = f"R{row.row_number:02d}_B{bay_idx}_S{s_idx:02d}"
                seat_bbox = BoundingBox3D(
                    min_pt=Point3D(x_c - half_seat_w, y_seat_min, z_floor),
                    max_pt=Point3D(x_c + half_seat_w, y_seat_max, z_floor + cfg.seat_height_m),
                )
                head_bbox = BoundingBox3D(
                    min_pt=Point3D(x_c - half_head_w, y_eye - half_head_d, z_eye - params.head_top_offset_m),
                    max_pt=Point3D(x_c + half_head_w, y_eye + half_head_d, z_crown),
                )
                torso_bbox: Optional[BoundingBox3D] = None
                if cfg.include_torso_obstacles:
                    torso_bbox = BoundingBox3D(
                        min_pt=Point3D(
                            x_c - cfg.shoulder_width_m / 2.0,
                            y_eye - cfg.torso_depth_m / 2.0,
                            z_floor + cfg.seat_pan_height_m,
                        ),
                        max_pt=Point3D(
                            x_c + cfg.shoulder_width_m / 2.0,
                            y_eye + cfg.torso_depth_m / 2.0,
                            z_eye - params.head_top_offset_m,
                        ),
                    )
                head_obs = HeadObstacleSpec(
                    element_id=f"HEAD_{seat_id}",
                    seat_id=seat_id,
                    row_number=row.row_number,
                    center=Point3D(x_c, y_eye, z_eye),
                    width_m=params.head_width_m,
                    depth_m=cfg.head_depth_m,
                    height_m=head_height_m,
                    crown_z_m=z_crown,
                    bbox=head_bbox,
                    torso_bbox=torso_bbox,
                    provenance=ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
                    metadata={"seat_id": seat_id, "row": row.row_number},
                )
                seat_inst = SeatInstance(
                    element_id=f"SEAT_{seat_id}",
                    seat_id=seat_id,
                    row_number=row.row_number,
                    bay_index=bay_idx,
                    bay_side=bay_side,
                    seat_index_in_bay=s_idx,
                    stagger_offset_m=stagger_dx,
                    seat_center=Point3D(x_c, y_seat_center, z_floor + cfg.seat_pan_height_m),
                    eye_point=Point3D(x_c, y_eye, z_eye),
                    seat_bbox=seat_bbox,
                    head_obstacle=head_obs,
                    analytical_c_prev_row_m=row.c_value_prev_row_m,
                    analytical_c_two_rows_ahead_m=row.c_value_two_rows_ahead_m,
                    metadata={
                        "seat_id": seat_id,
                        "row": row.row_number,
                        "bay": bay_idx,
                        "bay_side": bay_side,
                        "stagger_offset_m": stagger_dx,
                    },
                )
                seats.append(seat_inst)
                seat_map[seat_id] = seat_inst

    # Sightline ray specifications (evaluated seats)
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
        horiz_angle = math.degrees(math.atan2(abs(dx), abs(dy)))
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

    capacity_summary = CapacitySummary.from_scene_data(
        requested_seats=len(study.rows) * cfg.num_bays * cfg.seats_per_bay,
        seats=tuple(seats),
        omitted_seats=tuple(omitted_records),
    )

    provisional = SightlineScenePlan(
        plan_id=plan_id,
        unit_system="Meters",
        coordinate_convention=COORDINATE_CONVENTION_SUMMARY,
        layout_config=cfg,
        study_result=study,
        stage=stage,
        focal_points=(focal_pt,),
        row_platforms=tuple(platforms),
        aisles=(aisle,),
        seats=tuple(seats),
        rays=tuple(rays),
        geometry_issues=(),
        analytical_sightline_warnings=study.warnings,
        is_geometry_valid=True,
        assumptions_disclaimer=_ASSUMPTIONS_DISCLAIMER,
        omitted_seats=tuple(omitted_records),
        capacity_summary=capacity_summary,
    )
    issues = validate_scene_plan(provisional)
    has_errors = any(iss.severity == ValidationSeverity.ERROR for iss in issues)

    return SightlineScenePlan(
        plan_id=provisional.plan_id,
        unit_system=provisional.unit_system,
        coordinate_convention=provisional.coordinate_convention,
        layout_config=provisional.layout_config,
        study_result=provisional.study_result,
        stage=provisional.stage,
        focal_points=provisional.focal_points,
        row_platforms=provisional.row_platforms,
        aisles=provisional.aisles,
        seats=provisional.seats,
        rays=provisional.rays,
        geometry_issues=issues,
        analytical_sightline_warnings=provisional.analytical_sightline_warnings,
        is_geometry_valid=not has_errors,
        assumptions_disclaimer=provisional.assumptions_disclaimer,
        omitted_seats=provisional.omitted_seats,
        capacity_summary=provisional.capacity_summary,
    )


def build_vertical_slice_fixture(
    staggered: bool = False,
    target_c_value_m: float = 0.120,
    num_rows: int = 5,
    selected_seat_ids: Optional[Tuple[str, ...]] = None,
    stagger_trim_outer_seat: bool = False,
) -> SightlineScenePlan:
    """Build the Phase 2 vertical-slice test fixture (NOT an arena design standard).

    Anchored to the verified Phase 1 benchmark (D1=4.0 m, T=0.90 m, stage=1.0 m,
    APS=+0.05 m, E1=0.60 m, He=1.12 m, head_top_offset=0.13 m) with 2 symmetrical
    bays of 4 seats/row separated by a 1.20 m central aisle.
    """
    params = SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=4.0,
        row_tread_m=0.9,
        stage_height_m=1.0,
        aps_height_above_stage_m=0.05,
        first_row_eye_above_aps_m=0.60,
        eye_height_m=1.12,
        head_top_offset_m=0.13,
        target_c_value_m=target_c_value_m,
        staggered=staggered,
        target_focal_width_m=8.0,
    )
    study = solve_isocidomal_profile(params)
    cfg = SeatingLayoutConfig(
        seats_per_bay=4,
        num_bays=2,
        aisle_width_m=1.20,
        stage_width_m=8.0,
        stage_depth_m=4.0,
        stagger_trim_outer_seat=stagger_trim_outer_seat,
        selected_seat_ids=selected_seat_ids,
    )
    return build_straight_seating_scene(
        study=study,
        config=cfg,
        plan_id=f"vertical_slice_{'staggered' if staggered else 'aligned'}_r{num_rows}",
    )
