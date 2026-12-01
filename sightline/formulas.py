"""Pure-Python analytical sightline engineering engine.

Implements course-verified isocidomal curves, zoned constant-rise profiles,
seating-rise vs. walkable aisle-step decomposition, independent C-value checks
for rows (n-1) and (n-2), simplified 2D rectilinear staggered window checks,
visual cones, and configurable balcony/VIP railing geometric checks.

Uses Python standard library modules only. Full 3D, curved-bowl, and
head/shoulder ray-mesh occlusion checks are intentionally deferred to Phase 3.
"""

import math
from typing import Dict, List, Optional, Sequence, Tuple

from sightline.models import (
    AisleStepDecomposition,
    ArenaScenario,
    FloorProfileMode,
    ProvenanceTag,
    RailingCheckResult,
    RowSightlineResult,
    SightlineParameters,
    SightlineStudyResult,
    StaggerAnalysisResult,
    StaggerRayTestResult,
    VisualConeCheckResult,
    ZoneSpec,
)

_TOL = 1e-9

_STAGGER_LIMITATIONS: Tuple[str, ...] = (
    "Simplified 2D rectilinear parallel-row approximation only.",
    "Assumes straight, infinitely wide rows with uniform seat_width_m pitch and exact 50% stagger.",
    "Does not model concentric radial arena curvature, radial splay, or aisle breaks.",
    "Ignores 3D sightline ray elevation, head depth, torso/shoulders, and row (n-2)+ off-axis hits.",
    "Full 3D ray-mesh head/shoulder occlusion analysis is deferred to Phase 3.",
)


def _require_finite(**values: float) -> None:
    """Validate that all keyword numerical arguments are finite real numbers."""
    for name, val in values.items():
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise ValueError(f"{name} must be a finite real number.")


def _validate_parameters(params: SightlineParameters) -> None:
    """Validate finiteness and physical bounds of SightlineParameters."""
    if isinstance(params.num_rows, bool) or not isinstance(params.num_rows, int) or params.num_rows < 1:
        raise ValueError("num_rows must be an integer >= 1.")

    numeric_fields = {
        "first_row_distance_m": params.first_row_distance_m,
        "row_tread_m": params.row_tread_m,
        "stage_height_m": params.stage_height_m,
        "aps_height_above_stage_m": params.aps_height_above_stage_m,
        "eye_height_m": params.eye_height_m,
        "head_top_offset_m": params.head_top_offset_m,
        "target_c_value_m": params.target_c_value_m,
        "seat_width_m": params.seat_width_m,
        "head_width_m": params.head_width_m,
        "interpupillary_distance_m": params.interpupillary_distance_m,
        "min_aisle_riser_m": params.min_aisle_riser_m,
        "max_aisle_riser_m": params.max_aisle_riser_m,
        "min_aisle_going_m": params.min_aisle_going_m,
        "max_rake_angle_deg": params.max_rake_angle_deg,
        "max_upward_gaze_deg": params.max_upward_gaze_deg,
        "max_downward_gaze_deg": params.max_downward_gaze_deg,
        "target_focal_width_m": params.target_focal_width_m,
    }
    if params.first_row_floor_elevation_m is not None:
        numeric_fields["first_row_floor_elevation_m"] = params.first_row_floor_elevation_m
    if params.first_row_eye_above_aps_m is not None:
        numeric_fields["first_row_eye_above_aps_m"] = params.first_row_eye_above_aps_m
    _require_finite(**numeric_fields)

    if params.first_row_distance_m <= 0.0:
        raise ValueError("first_row_distance_m must be positive.")
    if params.row_tread_m <= 0.0:
        raise ValueError("row_tread_m must be positive.")
    if params.eye_height_m <= 0.0:
        raise ValueError("eye_height_m must be positive.")
    if params.head_top_offset_m <= 0.0:
        raise ValueError("head_top_offset_m must be positive.")
    if params.target_c_value_m < 0.0:
        raise ValueError("target_c_value_m cannot be negative.")
    if params.seat_width_m <= 0.0:
        raise ValueError("seat_width_m must be positive.")
    if params.head_width_m < 0.0:
        raise ValueError("head_width_m cannot be negative.")
    if params.interpupillary_distance_m < 0.0:
        raise ValueError("interpupillary_distance_m cannot be negative.")
    if params.min_aisle_riser_m <= 0.0:
        raise ValueError("min_aisle_riser_m must be positive.")
    if params.max_aisle_riser_m < params.min_aisle_riser_m:
        raise ValueError("max_aisle_riser_m must be >= min_aisle_riser_m.")
    if params.min_aisle_going_m < 0.0:
        raise ValueError("min_aisle_going_m cannot be negative.")
    if not (0.0 < params.max_rake_angle_deg <= 90.0):
        raise ValueError("max_rake_angle_deg must lie in (0, 90].")
    if not (0.0 < params.max_upward_gaze_deg <= 90.0):
        raise ValueError("max_upward_gaze_deg must lie in (0, 90].")
    if not (0.0 < params.max_downward_gaze_deg <= 90.0):
        raise ValueError("max_downward_gaze_deg must lie in (0, 90].")
    if params.target_focal_width_m <= 0.0:
        raise ValueError("target_focal_width_m must be positive.")


def decompose_aisle_steps(
    row_elevation_rise_m: float,
    tread_m: float,
    min_riser_m: float = 0.100,
    max_riser_m: float = 0.180,
    min_going_m: float = 0.280,
) -> AisleStepDecomposition:
    """Decompose a row-to-row deck rise into integer walkable aisle steps.

    Selection Policy:
        Selects the SMALLEST feasible positive integer step count k (minimizing
        intermediate aisle steps and maximizing tread going) that satisfies BOTH:
          1. min_riser_m <= (row_elevation_rise_m / k) <= max_riser_m
          2. (tread_m / k) >= min_going_m

    Candidate Search Bounding:
        Bounds k from below by k_min = ceil(rise / max_riser_m) and from above by
        min(floor(rise / min_riser_m), floor(tread_m / min_going_m)) when
        min_going_m > 0, giving O(1) rejection for arbitrarily large rises.

    Returns an explicit infeasible result if no valid integer k exists.
    """
    _require_finite(
        row_elevation_rise_m=row_elevation_rise_m,
        tread_m=tread_m,
        min_riser_m=min_riser_m,
        max_riser_m=max_riser_m,
        min_going_m=min_going_m,
    )
    if tread_m <= 0.0:
        raise ValueError("tread_m must be positive.")
    if min_riser_m <= 0.0:
        raise ValueError("min_riser_m must be positive.")
    if max_riser_m < min_riser_m:
        raise ValueError("max_riser_m must be >= min_riser_m.")
    if min_going_m < 0.0:
        raise ValueError("min_going_m cannot be negative.")

    if abs(row_elevation_rise_m) <= _TOL:
        return AisleStepDecomposition(
            row_elevation_rise_m=0.0,
            feasible=True,
            aisle_steps_per_row=0,
            intermediate_steps=0,
            aisle_step_riser_m=0.0,
            aisle_step_going_m=tread_m,
            min_riser_m=min_riser_m,
            max_riser_m=max_riser_m,
            min_going_m=min_going_m,
            reason="Flat row transition requires 0 aisle risers.",
        )

    if row_elevation_rise_m < -_TOL:
        return AisleStepDecomposition(
            row_elevation_rise_m=row_elevation_rise_m,
            feasible=False,
            aisle_steps_per_row=None,
            intermediate_steps=None,
            aisle_step_riser_m=None,
            aisle_step_going_m=None,
            min_riser_m=min_riser_m,
            max_riser_m=max_riser_m,
            min_going_m=min_going_m,
            reason=(
                f"Negative row elevation rise ({row_elevation_rise_m:.4f} m) "
                "cannot form ascending walkable aisle steps."
            ),
        )

    k_min = max(1, math.ceil((row_elevation_rise_m / max_riser_m) - _TOL))
    k_riser_max = math.floor((row_elevation_rise_m / min_riser_m) + _TOL)
    if min_going_m > 0.0:
        k_going_max = math.floor((tread_m / min_going_m) + _TOL)
        k_upper = min(k_riser_max, k_going_max)
    else:
        k_going_max = k_riser_max
        k_upper = k_riser_max

    riser_tol = _TOL * max(1.0, max_riser_m)
    going_tol = _TOL * max(1.0, min_going_m)

    for k in range(k_min, k_upper + 1):
        riser = row_elevation_rise_m / k
        going = tread_m / k
        riser_ok = (min_riser_m - riser_tol) <= riser <= (max_riser_m + riser_tol)
        going_ok = going >= (min_going_m - going_tol)
        if riser_ok and going_ok:
            return AisleStepDecomposition(
                row_elevation_rise_m=row_elevation_rise_m,
                feasible=True,
                aisle_steps_per_row=k,
                intermediate_steps=k - 1,
                aisle_step_riser_m=riser,
                aisle_step_going_m=going,
                min_riser_m=min_riser_m,
                max_riser_m=max_riser_m,
                min_going_m=min_going_m,
                reason=(
                    f"{k} aisle step(s) ({k - 1} intermediate): "
                    f"riser={riser * 1000.0:.1f} mm, going={going * 1000.0:.1f} mm."
                ),
            )

    if k_min > k_riser_max:
        reason = (
            f"Infeasible row rise {row_elevation_rise_m * 1000.0:.1f} mm: no integer "
            f"step count produces a riser within [{min_riser_m * 1000.0:.1f}, "
            f"{max_riser_m * 1000.0:.1f}] mm."
        )
    else:
        reason = (
            f"Infeasible row rise {row_elevation_rise_m * 1000.0:.1f} mm on tread "
            f"{tread_m * 1000.0:.1f} mm: riser-valid step counts (min k={k_min}) "
            f"violate min going {min_going_m * 1000.0:.1f} mm (max going-valid k={k_going_max})."
        )

    return AisleStepDecomposition(
        row_elevation_rise_m=row_elevation_rise_m,
        feasible=False,
        aisle_steps_per_row=None,
        intermediate_steps=None,
        aisle_step_riser_m=None,
        aisle_step_going_m=None,
        min_riser_m=min_riser_m,
        max_riser_m=max_riser_m,
        min_going_m=min_going_m,
        reason=reason,
    )


def compute_isocidomal_eye_elevations_recursive(
    d1_m: float,
    tread_m: float,
    e1_m: float,
    c_value_m: float,
    num_rows: int,
) -> List[float]:
    """Compute eye elevations above APS via recursive isocidomal formula."""
    _require_finite(d1_m=d1_m, tread_m=tread_m, e1_m=e1_m, c_value_m=c_value_m)
    if isinstance(num_rows, bool) or not isinstance(num_rows, int) or num_rows < 1:
        raise ValueError("num_rows must be an integer >= 1.")
    if d1_m <= 0.0 or tread_m <= 0.0 or c_value_m < 0.0:
        raise ValueError("d1_m > 0, tread_m > 0, and c_value_m >= 0 are required.")

    elevations = [float(e1_m)]
    for n in range(2, num_rows + 1):
        d_prev = d1_m + (n - 2) * tread_m
        d_curr = d1_m + (n - 1) * tread_m
        e_curr = (d_curr / d_prev) * (elevations[-1] + c_value_m)
        elevations.append(e_curr)
    return elevations


def compute_isocidomal_eye_elevations_summation(
    d1_m: float,
    tread_m: float,
    e1_m: float,
    c_value_m: float,
    num_rows: int,
) -> List[float]:
    """Compute eye elevations above APS via Frink Plate 19 harmonic summation."""
    _require_finite(d1_m=d1_m, tread_m=tread_m, e1_m=e1_m, c_value_m=c_value_m)
    if isinstance(num_rows, bool) or not isinstance(num_rows, int) or num_rows < 1:
        raise ValueError("num_rows must be an integer >= 1.")
    if d1_m <= 0.0 or tread_m <= 0.0 or c_value_m < 0.0:
        raise ValueError("d1_m > 0, tread_m > 0, and c_value_m >= 0 are required.")

    elevations = [float(e1_m)]
    harmonic_sum = 0.0
    base_slope = e1_m / d1_m
    for n in range(2, num_rows + 1):
        d_prev = d1_m + (n - 2) * tread_m
        d_curr = d1_m + (n - 1) * tread_m
        harmonic_sum += 1.0 / d_prev
        elevations.append(d_curr * (base_slope + c_value_m * harmonic_sum))
    return elevations


def compute_constant_rise_for_target_c(
    d1_m: float,
    tread_m: float,
    e1_m: float,
    c_value_m: float,
    num_rows: int,
) -> float:
    """Return minimum constant row rise achieving target C at the back row."""
    _require_finite(d1_m=d1_m, tread_m=tread_m, e1_m=e1_m, c_value_m=c_value_m)
    if isinstance(num_rows, bool) or not isinstance(num_rows, int) or num_rows < 1:
        raise ValueError("num_rows must be an integer >= 1.")
    if d1_m <= 0.0 or tread_m <= 0.0 or c_value_m < 0.0:
        raise ValueError("d1_m > 0, tread_m > 0, and c_value_m >= 0 are required.")
    if num_rows == 1:
        return 0.0
    d_n = d1_m + (num_rows - 1) * tread_m
    return (c_value_m * d_n + tread_m * e1_m) / d1_m


def evaluate_sightline_clearance(
    d_viewer_m: float,
    e_viewer_m: float,
    d_ahead_m: float,
    e_ahead_m: float,
) -> float:
    """Compute vertical ray clearance above an ahead spectator's eye level."""
    _require_finite(
        d_viewer_m=d_viewer_m,
        e_viewer_m=e_viewer_m,
        d_ahead_m=d_ahead_m,
        e_ahead_m=e_ahead_m,
    )
    if d_viewer_m <= 0.0 or d_ahead_m <= 0.0 or d_ahead_m >= d_viewer_m:
        raise ValueError("0 < d_ahead_m < d_viewer_m is required.")
    return (d_ahead_m / d_viewer_m) * e_viewer_m - e_ahead_m


def analyze_staggered_lateral_window(
    seat_width_m: float = 0.530,
    head_width_m: float = 0.180,
    tread_m: float = 0.900,
    interpupillary_distance_m: float = 0.063,
    first_row_distance_m: Optional[float] = None,
    target_focal_width_m: Optional[float] = None,
) -> StaggerAnalysisResult:
    """Compute simplified 2D rectilinear unobstructed oblique window through row (n-1).

    Limitations:
        Simplified 2D rectilinear model assuming straight parallel rows, uniform
        half-seat stagger, centerline spectator, and zero head depth. Evaluates
        oblique stage-edge occlusion at Row 2 (D_2 = first_row_distance_m + tread_m),
        the first row behind a staggered preceding row. Full 3D curved-bowl and
        head/shoulder ray-mesh analysis is deferred to Phase 3.
    """
    _require_finite(
        seat_width_m=seat_width_m,
        head_width_m=head_width_m,
        tread_m=tread_m,
        interpupillary_distance_m=interpupillary_distance_m,
    )
    if seat_width_m <= 0.0 or head_width_m < 0.0 or tread_m <= 0.0 or interpupillary_distance_m < 0.0:
        raise ValueError("Invalid geometric dimensions for stagger window analysis.")

    stagger_offset = seat_width_m / 2.0
    clear_half_mono = max(0.0, stagger_offset - (head_width_m / 2.0))
    clear_half_bino = max(0.0, clear_half_mono - (interpupillary_distance_m / 2.0))

    phi_mono = math.degrees(math.atan2(clear_half_mono, tread_m))
    phi_bino = math.degrees(math.atan2(clear_half_bino, tread_m))

    eval_dist: Optional[float] = None
    exceeds_mono: Optional[bool] = None
    exceeds_bino: Optional[bool] = None
    warning: Optional[str] = None
    if first_row_distance_m is not None and target_focal_width_m is not None:
        _require_finite(
            first_row_distance_m=first_row_distance_m,
            target_focal_width_m=target_focal_width_m,
        )
        if first_row_distance_m <= 0.0 or target_focal_width_m <= 0.0:
            raise ValueError("first_row_distance_m and target_focal_width_m must be positive.")
        # Row 2 (D_2 = D_1 + tread) is the first row with a preceding staggered row (Row 1).
        eval_dist = first_row_distance_m + tread_m
        half_cone_deg = math.degrees(math.atan2(target_focal_width_m / 2.0, eval_dist))
        exceeds_mono = half_cone_deg > (phi_mono + _TOL)
        exceeds_bino = half_cone_deg > (phi_bino + _TOL)
        if exceeds_mono:
            warning = (
                f"At Row 2 (D2={eval_dist:.2f} m), oblique focal edge half-angle "
                f"({half_cone_deg:.2f} deg) exceeds both binocular ({phi_bino:.2f} deg) "
                f"and monocular ({phi_mono:.2f} deg) 2D staggered windows; row (n-1) "
                "head interception occurs for off-axis targets."
            )
        elif exceeds_bino:
            warning = (
                f"At Row 2 (D2={eval_dist:.2f} m), oblique focal edge half-angle "
                f"({half_cone_deg:.2f} deg) exceeds binocular 2D staggered window "
                f"({phi_bino:.2f} deg), though within monocular window ({phi_mono:.2f} deg); "
                "partial one-eye head interception expected at oblique targets."
            )

    return StaggerAnalysisResult(
        seat_width_m=seat_width_m,
        stagger_offset_m=stagger_offset,
        head_width_m=head_width_m,
        tread_m=tread_m,
        interpupillary_distance_m=interpupillary_distance_m,
        clear_half_window_monocular_m=clear_half_mono,
        clear_half_window_binocular_m=clear_half_bino,
        max_oblique_angle_monocular_deg=phi_mono,
        max_oblique_angle_binocular_deg=phi_bino,
        evaluation_row_distance_m=eval_dist,
        target_half_width_exceeds_monocular_window_at_second_row=exceeds_mono,
        target_half_width_exceeds_binocular_window_at_second_row=exceeds_bino,
        oblique_occlusion_warning=warning,
        limitations=_STAGGER_LIMITATIONS,
    )


def evaluate_staggered_ray_at_prev_row(
    row_distance_m: float,
    tread_m: float,
    target_x_m: float,
    seat_width_m: float = 0.530,
    head_width_m: float = 0.180,
) -> StaggerRayTestResult:
    """Evaluate simplified 2D rectilinear plan-view clearance past row (n-1) heads.

    Limitations:
        2D monocular horizontal projection assuming straight parallel rows,
        exact half-seat stagger, zero head depth, and no 3D vertical ray check
        (which could pass over the head even when horizontally aligned). Full 3D
        ray-mesh checking belongs to Phase 3.
    """
    _require_finite(
        row_distance_m=row_distance_m,
        tread_m=tread_m,
        target_x_m=target_x_m,
        seat_width_m=seat_width_m,
        head_width_m=head_width_m,
    )
    if tread_m <= 0.0 or row_distance_m <= tread_m:
        raise ValueError("row_distance_m > tread_m > 0 is required.")
    if seat_width_m <= 0.0 or head_width_m < 0.0:
        raise ValueError("seat_width_m > 0 and head_width_m >= 0 are required.")

    oblique_angle_deg = math.degrees(math.atan2(abs(target_x_m), row_distance_m))
    ray_x_prev = target_x_m * (tread_m / row_distance_m)
    k = math.floor(ray_x_prev / seat_width_m)
    head_center = (k + 0.5) * seat_width_m
    lateral_dist = abs(ray_x_prev - head_center)
    hits = lateral_dist < ((head_width_m / 2.0) - _TOL)

    return StaggerRayTestResult(
        row_distance_m=row_distance_m,
        target_x_m=target_x_m,
        oblique_angle_deg=oblique_angle_deg,
        ray_x_at_prev_row_m=ray_x_prev,
        nearest_prev_row_head_center_m=head_center,
        lateral_clearance_to_prev_row_head_m=lateral_dist,
        hits_prev_row_head=hits,
        model_assumption=(
            "Simplified 2D rectilinear monocular projection assuming uniform half-seat "
            "stagger and zero head depth; does not check 3D vertical clearance or curves."
        ),
    )


def check_balcony_railing_clearance(
    d_front_eye_m: float,
    e_front_eye_above_aps_m: float,
    eye_height_m: float,
    railing_solid_height_m: float,
    railing_total_height_m: float,
    railing_distance_forward_of_eye_m: float,
) -> RailingCheckResult:
    """Check Frink Plate 19 geometric condition: solid railing below front-row ray."""
    _require_finite(
        d_front_eye_m=d_front_eye_m,
        e_front_eye_above_aps_m=e_front_eye_above_aps_m,
        eye_height_m=eye_height_m,
        railing_solid_height_m=railing_solid_height_m,
        railing_total_height_m=railing_total_height_m,
        railing_distance_forward_of_eye_m=railing_distance_forward_of_eye_m,
    )
    if d_front_eye_m <= 0.0:
        raise ValueError("d_front_eye_m must be positive.")
    if not (0.0 < railing_distance_forward_of_eye_m < d_front_eye_m):
        raise ValueError("railing_distance_forward_of_eye_m must lie strictly within (0, d_front_eye_m).")
    if eye_height_m <= 0.0:
        raise ValueError("eye_height_m must be positive.")
    if railing_solid_height_m < 0.0 or railing_total_height_m < railing_solid_height_m:
        raise ValueError("railing_total_height_m >= railing_solid_height_m >= 0 is required.")

    sightline_height_m = eye_height_m - e_front_eye_above_aps_m * (
        railing_distance_forward_of_eye_m / d_front_eye_m
    )
    margin_m = sightline_height_m - railing_solid_height_m
    return RailingCheckResult(
        railing_solid_height_m=railing_solid_height_m,
        railing_total_height_m=railing_total_height_m,
        railing_distance_forward_of_eye_m=railing_distance_forward_of_eye_m,
        sightline_height_at_railing_above_floor_m=sightline_height_m,
        clearance_margin_m=margin_m,
        clear_of_solid_railing=(margin_m >= -_TOL),
        provenance=ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
    )


def evaluate_visual_cones(
    rows: Sequence[RowSightlineResult],
    zone1_max_deg: float = 110.0,
    zone2_max_deg: float = 60.0,
    zone3_max_deg: float = 30.0,
) -> VisualConeCheckResult:
    """Evaluate horizontal viewing cones and lecture distance contours (16.PNG)."""
    if not rows:
        raise ValueError("At least one row is required for visual cone evaluation.")
    _require_finite(zone1_max_deg=zone1_max_deg, zone2_max_deg=zone2_max_deg, zone3_max_deg=zone3_max_deg)

    z1_angle = rows[0].horizontal_subtended_angle_deg
    z1_ok = z1_angle <= (zone1_max_deg + _TOL)

    if len(rows) >= 3:
        z2_angle: Optional[float] = rows[len(rows) // 2].horizontal_subtended_angle_deg
        z2_ok: Optional[bool] = z2_angle <= (zone2_max_deg + _TOL)
    else:
        z2_angle = None
        z2_ok = None

    if len(rows) >= 2:
        z3_angle: Optional[float] = rows[-1].horizontal_subtended_angle_deg
        z3_ok: Optional[bool] = z3_angle <= (zone3_max_deg + _TOL)
    else:
        z3_angle = None
        z3_ok = None

    max_dist = max(r.visibility_distance_m for r in rows)
    if max_dist <= 30.0 + _TOL:
        category = "<=30m (Lecture Contour 1: <= 30 m)"
    elif max_dist <= 35.0 + _TOL:
        category = "30-35m (Lecture Contour 2: 30-35 m)"
    elif max_dist <= 40.0 + _TOL:
        category = "35-40m (Lecture Contour 3: 35-40 m)"
    elif max_dist <= 50.0 + _TOL:
        category = "40-50m (Lecture Contour 4: 40-50 m)"
    else:
        category = ">50m (Beyond 50 m Lecture Contour)"

    return VisualConeCheckResult(
        zone1_front_angle_deg=z1_angle,
        zone1_compliant=z1_ok,
        zone2_mid_angle_deg=z2_angle,
        zone2_compliant=z2_ok,
        zone3_rear_angle_deg=z3_angle,
        zone3_compliant=z3_ok,
        max_visibility_distance_m=max_dist,
        distance_category=category,
    )


def _build_study_result(
    mode: FloorProfileMode,
    params: SightlineParameters,
    row_specs: Sequence[Tuple[float, float, float, Optional[str]]],
    check_uniform_within_zones: bool,
) -> SightlineStudyResult:
    """Assemble full analytical study from (distance, eye_above_aps, tread, zone_name) tuples."""
    rows: List[RowSightlineResult] = []
    warnings: List[str] = []
    infeasible_rows: List[int] = []
    zone_risers: Dict[str, List[float]] = {}

    aps_z = params.aps_elevation_m
    half_width = params.target_focal_width_m / 2.0

    for idx, (dist, e_aps, tread_used, zone_name) in enumerate(row_specs):
        row_num = idx + 1
        rise_m = 0.0 if idx == 0 else (e_aps - row_specs[idx - 1][1])
        is_reverse = (idx > 0) and (rise_m < -_TOL)
        rake_deg = 0.0 if idx == 0 else math.degrees(math.atan2(rise_m, tread_used))
        rake_ok = (not is_reverse) and (abs(rake_deg) <= (params.max_rake_angle_deg + _TOL))

        aisle_decomp = decompose_aisle_steps(
            row_elevation_rise_m=rise_m,
            tread_m=tread_used,
            min_riser_m=params.min_aisle_riser_m,
            max_riser_m=params.max_aisle_riser_m,
            min_going_m=params.min_aisle_going_m,
        )
        if not aisle_decomp.feasible:
            infeasible_rows.append(row_num)
            warnings.append(f"Row {row_num}: {aisle_decomp.reason}")
        elif idx > 0 and zone_name is not None and aisle_decomp.aisle_step_riser_m is not None:
            zone_risers.setdefault(zone_name, []).append(aisle_decomp.aisle_step_riser_m)

        c1: Optional[float] = None
        c2: Optional[float] = None
        c_ratio: Optional[float] = None
        clears_1: Optional[bool] = None
        clears_2: Optional[bool] = None
        meets_target_prev: Optional[bool] = None
        two_row_vs_double_target_m: Optional[float] = None

        if idx >= 1:
            d_prev, e_prev, _, _ = row_specs[idx - 1]
            c1 = evaluate_sightline_clearance(dist, e_aps, d_prev, e_prev)
            clears_1 = c1 >= (params.head_top_offset_m - _TOL)
            meets_target_prev = c1 >= (params.target_c_value_m - _TOL)

        if idx >= 2:
            d_two, e_two, _, _ = row_specs[idx - 2]
            c2 = evaluate_sightline_clearance(dist, e_aps, d_two, e_two)
            clears_2 = c2 >= (params.head_top_offset_m - _TOL)
            if c1 is not None and abs(c1) > _TOL:
                c_ratio = c2 / c1
            two_row_vs_double_target_m = c2 - (2.0 * params.target_c_value_m)

        v_angle_deg = math.degrees(math.atan2(-e_aps, dist))
        v_ok = (-params.max_downward_gaze_deg - _TOL) <= v_angle_deg <= (params.max_upward_gaze_deg + _TOL)
        h_angle_deg = 2.0 * math.degrees(math.atan2(half_width, dist))
        vis_dist = math.hypot(dist, e_aps)
        eye_global = aps_z + e_aps
        floor_global = eye_global - params.eye_height_m

        rows.append(
            RowSightlineResult(
                row_number=row_num,
                distance_from_aps_m=dist,
                eye_elevation_above_aps_m=e_aps,
                eye_elevation_global_m=eye_global,
                floor_elevation_global_m=floor_global,
                row_elevation_rise_m=rise_m,
                rake_angle_deg=rake_deg,
                is_reverse_slope=is_reverse,
                rake_compliant=rake_ok,
                aisle_steps=aisle_decomp,
                c_value_prev_row_m=c1,
                c_value_two_rows_ahead_m=c2,
                c_ratio_2_to_1=c_ratio,
                clears_prev_row_head=clears_1,
                clears_two_rows_ahead_head=clears_2,
                meets_target_c_prev_row=meets_target_prev,
                two_row_clearance_vs_double_target_c_m=two_row_vs_double_target_m,
                vertical_sightline_angle_deg=v_angle_deg,
                vertical_gaze_compliant=v_ok,
                horizontal_subtended_angle_deg=h_angle_deg,
                visibility_distance_m=vis_dist,
            )
        )

    c1_values = [r.c_value_prev_row_m for r in rows if r.c_value_prev_row_m is not None]
    c2_values = [r.c_value_two_rows_ahead_m for r in rows if r.c_value_two_rows_ahead_m is not None]
    has_reverse = any(r.is_reverse_slope for r in rows)
    all_rakes_ok = all(r.rake_compliant for r in rows)
    if has_reverse:
        rev_rows = [r.row_number for r in rows if r.is_reverse_slope]
        warnings.append(f"Reverse (negative) seating slope detected at row(s): {rev_rows}.")
    exceeded_rakes = [r.row_number for r in rows if abs(r.rake_angle_deg) > (params.max_rake_angle_deg + _TOL)]
    if exceeded_rakes:
        warnings.append(f"Rake magnitude exceeds {params.max_rake_angle_deg:.1f} deg at row(s): {exceeded_rakes}.")

    uniform_ok = len(infeasible_rows) == 0
    if uniform_ok and check_uniform_within_zones:
        for z_name, risers in zone_risers.items():
            if risers and (max(risers) - min(risers)) > 1e-6:
                uniform_ok = False
                warnings.append(
                    f"Zone '{z_name}' has non-uniform aisle step risers "
                    f"({min(risers) * 1000.0:.1f} to {max(risers) * 1000.0:.1f} mm)."
                )
    elif not check_uniform_within_zones and len(rows) > 2:
        all_risers = [
            r.aisle_steps.aisle_step_riser_m
            for r in rows[1:]
            if r.aisle_steps.aisle_step_riser_m is not None
        ]
        if all_risers and (max(all_risers) - min(all_risers)) > 1e-4:
            uniform_ok = False
            warnings.append(
                "Continuously curving/varying profile produces varying aisle step risers across rows; "
                "group into stepped constant-rise zones for uniform stair construction."
            )

    all_target_c_ok = all(r.meets_target_c_prev_row is not False for r in rows)
    if not all_target_c_ok:
        bad_c = [r.row_number for r in rows if r.meets_target_c_prev_row is False]
        warnings.append(
            f"Adjacent-row target C-value ({params.target_c_value_m * 1000.0:.1f} mm) not met at row(s): {bad_c}."
        )

    if params.staggered:
        all_head_ok = all(r.clears_two_rows_ahead_head is not False for r in rows)
        head_label = "Physical two-row head clearance"
    else:
        all_head_ok = all(r.clears_prev_row_head is not False for r in rows)
        head_label = "Physical adjacent-row head clearance"
    if not all_head_ok:
        bad_head = [
            r.row_number
            for r in rows
            if (r.clears_two_rows_ahead_head is False if params.staggered else r.clears_prev_row_head is False)
        ]
        warnings.append(
            f"{head_label} ({params.head_top_offset_m * 1000.0:.1f} mm) not met at row(s): {bad_head}."
        )

    all_gaze_ok = all(r.vertical_gaze_compliant for r in rows)
    if not all_gaze_ok:
        bad_gaze = [r.row_number for r in rows if not r.vertical_gaze_compliant]
        warnings.append(
            f"Vertical gaze exceeds [{-params.max_downward_gaze_deg:.1f}, "
            f"+{params.max_upward_gaze_deg:.1f}] deg at row(s): {bad_gaze}."
        )

    stagger_res: Optional[StaggerAnalysisResult] = None
    if params.staggered and len(rows) >= 2:
        stagger_res = analyze_staggered_lateral_window(
            seat_width_m=params.seat_width_m,
            head_width_m=params.head_width_m,
            tread_m=params.row_tread_m,
            interpupillary_distance_m=params.interpupillary_distance_m,
            first_row_distance_m=params.first_row_distance_m,
            target_focal_width_m=params.target_focal_width_m,
        )
        if stagger_res.oblique_occlusion_warning:
            warnings.append(stagger_res.oblique_occlusion_warning)

    visual_cone = evaluate_visual_cones(rows)
    return SightlineStudyResult(
        profile_mode=mode,
        parameters=params,
        rows=tuple(rows),
        all_rakes_compliant=all_rakes_ok,
        has_reverse_slope=has_reverse,
        all_aisle_steps_feasible=(len(infeasible_rows) == 0),
        infeasible_aisle_rows=tuple(infeasible_rows),
        aisle_riser_uniform_within_zones=uniform_ok,
        all_rows_meet_target_c=all_target_c_ok,
        all_rows_clear_governing_head=all_head_ok,
        all_vertical_gaze_compliant=all_gaze_ok,
        min_c_prev_row_m=min(c1_values) if c1_values else None,
        min_c_two_rows_ahead_m=min(c2_values) if c2_values else None,
        max_abs_rake_angle_deg=max(abs(r.rake_angle_deg) for r in rows),
        stagger_analysis=stagger_res,
        visual_cone=visual_cone,
        warnings=tuple(warnings),
    )


def solve_isocidomal_profile(params: SightlineParameters) -> SightlineStudyResult:
    """Solve an exact isocidomal (equal-seeing) curve across num_rows."""
    _validate_parameters(params)
    e1 = params.resolved_e1_m
    e_rec = compute_isocidomal_eye_elevations_recursive(
        d1_m=params.first_row_distance_m,
        tread_m=params.row_tread_m,
        e1_m=e1,
        c_value_m=params.target_c_value_m,
        num_rows=params.num_rows,
    )
    e_sum = compute_isocidomal_eye_elevations_summation(
        d1_m=params.first_row_distance_m,
        tread_m=params.row_tread_m,
        e1_m=e1,
        c_value_m=params.target_c_value_m,
        num_rows=params.num_rows,
    )
    max_diff = max(abs(a - b) for a, b in zip(e_rec, e_sum))
    if max_diff > 1e-7:
        raise RuntimeError(f"Isocidomal recursive/summation mismatch: {max_diff}")

    specs = [
        (params.first_row_distance_m + i * params.row_tread_m, e_rec[i], params.row_tread_m, None)
        for i in range(params.num_rows)
    ]
    return _build_study_result(
        mode=FloorProfileMode.ISOCIDOMAL,
        params=params,
        row_specs=specs,
        check_uniform_within_zones=False,
    )


def solve_constant_rise_profile(
    params: SightlineParameters,
    constant_rise_m: Optional[float] = None,
) -> SightlineStudyResult:
    """Solve a linear constant-rise seating bank (specified rise or minimum for target C)."""
    _validate_parameters(params)
    e1 = params.resolved_e1_m
    if constant_rise_m is not None:
        _require_finite(constant_rise_m=constant_rise_m)
        rise = float(constant_rise_m)
    else:
        rise = compute_constant_rise_for_target_c(
            d1_m=params.first_row_distance_m,
            tread_m=params.row_tread_m,
            e1_m=e1,
            c_value_m=params.target_c_value_m,
            num_rows=params.num_rows,
        )
    specs = [
        (
            params.first_row_distance_m + i * params.row_tread_m,
            e1 + i * rise,
            params.row_tread_m,
            "Constant Bank",
        )
        for i in range(params.num_rows)
    ]
    return _build_study_result(
        mode=FloorProfileMode.CONSTANT_RISE,
        params=params,
        row_specs=specs,
        check_uniform_within_zones=True,
    )


def solve_zoned_profile(
    params: SightlineParameters,
    zones: Sequence[ZoneSpec],
) -> SightlineStudyResult:
    """Solve a stepped multi-zone constant-rise seating profile."""
    _validate_parameters(params)
    if not zones:
        raise ValueError("At least one ZoneSpec is required.")

    seen_names: set[str] = set()
    total_zone_rows = 0
    for z in zones:
        clean_name = z.name.strip()
        if not clean_name:
            raise ValueError("Zone name must be non-empty.")
        if clean_name in seen_names:
            raise ValueError(f"Duplicate zone name '{clean_name}' is not allowed.")
        seen_names.add(clean_name)

        if isinstance(z.row_count, bool) or not isinstance(z.row_count, int) or z.row_count < 1:
            raise ValueError(f"Zone '{clean_name}' must contain an integer row_count >= 1.")
        _require_finite(row_elevation_rise_m=z.row_elevation_rise_m)
        if z.row_tread_m is not None:
            _require_finite(row_tread_m=z.row_tread_m)
            if z.row_tread_m <= 0.0:
                raise ValueError(f"Zone '{clean_name}' row_tread_m must be positive.")
        total_zone_rows += z.row_count

    if total_zone_rows != params.num_rows:
        raise ValueError(
            f"Sum of zone row_count ({total_zone_rows}) must match params.num_rows ({params.num_rows})."
        )
    if zones[0].row_count == 1 and abs(zones[0].row_elevation_rise_m) > _TOL:
        raise ValueError(
            f"Zone '{zones[0].name.strip()}' has row_count=1 and cannot specify a non-zero "
            f"row_elevation_rise_m ({zones[0].row_elevation_rise_m:.4f} m) because Row 1 is a datum."
        )

    specs: List[Tuple[float, float, float, Optional[str]]] = []
    curr_d = params.first_row_distance_m
    curr_e = params.resolved_e1_m
    first = True

    for z in zones:
        clean_name = z.name.strip()
        tread_z = z.row_tread_m if z.row_tread_m is not None else params.row_tread_m
        for _ in range(z.row_count):
            if first:
                specs.append((curr_d, curr_e, tread_z, clean_name))
                first = False
            else:
                curr_d += tread_z
                curr_e += z.row_elevation_rise_m
                specs.append((curr_d, curr_e, tread_z, clean_name))

    return _build_study_result(
        mode=FloorProfileMode.ZONED_CONSTANT_RISE,
        params=params,
        row_specs=specs,
        check_uniform_within_zones=True,
    )


def preset_scenario_a_sports_lower_tier(num_rows: int = 16) -> SightlineParameters:
    """Return baseline parameters for Scenario A (Sports Mode lower tier).

    Court slab sits at 0.0 m (ASSIGNMENT_BRIEF); near sideline APS at 0.0 m,
    28.0 m FIBA court length, and 0.090 m UK Green Guide baseline target C
    belong to external out-of-course references and remain user-configurable.
    All default provenance keys are preserved via SightlineParameters merge.
    """
    return SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=4.00,
        row_tread_m=0.90,
        stage_height_m=0.00,
        aps_height_above_stage_m=0.00,
        first_row_floor_elevation_m=0.50,
        eye_height_m=1.12,
        head_top_offset_m=0.13,
        target_c_value_m=0.090,
        staggered=False,
        target_focal_width_m=28.0,
        scenario=ArenaScenario.SPORTS_BASKETBALL,
        provenance={
            "num_rows": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "stage_height_m": ProvenanceTag.ASSIGNMENT_BRIEF,
            "aps_height_above_stage_m": ProvenanceTag.EXTERNAL_REFERENCE_OUTSIDE_COURSE,
            "first_row_distance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "first_row_floor_elevation_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "row_tread_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
            "eye_height_m": ProvenanceTag.OFFICIAL_LECTURE,
            "head_top_offset_m": ProvenanceTag.OFFICIAL_LECTURE,
            "target_c_value_m": ProvenanceTag.EXTERNAL_REFERENCE_OUTSIDE_COURSE,
            "target_focal_width_m": ProvenanceTag.EXTERNAL_REFERENCE_OUTSIDE_COURSE,
        },
    )


def preset_scenario_b_concert_main_tier(num_rows: int = 18) -> SightlineParameters:
    """Return baseline parameters for Scenario B (Concert End-Stage lower tier).

    Reflects Slide 25/27 stage width (24 m default, configurable up to 42 m) and
    Frink Plate 19 APS 50 mm above a 1.20 m student-example stage height.
    Note: With first_row_distance_m=4.50 m and 24 m stage width, Row 1 subtends
    138.89 deg (> 110 deg Zone 1 guideline) as an intentional baseline needing tuning.
    All default provenance keys are preserved via SightlineParameters merge.
    """
    return SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=4.50,
        row_tread_m=0.95,
        stage_height_m=1.20,
        aps_height_above_stage_m=0.05,
        first_row_floor_elevation_m=0.50,
        eye_height_m=1.12,
        head_top_offset_m=0.13,
        target_c_value_m=0.120,
        staggered=False,
        target_focal_width_m=24.0,
        scenario=ArenaScenario.CONCERT_END_STAGE,
        provenance={
            "num_rows": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "stage_height_m": ProvenanceTag.STUDENT_EXAMPLE,
            "aps_height_above_stage_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
            "first_row_distance_m": ProvenanceTag.STUDENT_EXAMPLE,
            "first_row_floor_elevation_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "row_tread_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
            "eye_height_m": ProvenanceTag.OFFICIAL_LECTURE,
            "head_top_offset_m": ProvenanceTag.OFFICIAL_LECTURE,
            "target_c_value_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
            "target_focal_width_m": ProvenanceTag.ASSIGNMENT_BRIEF,
        },
    )
