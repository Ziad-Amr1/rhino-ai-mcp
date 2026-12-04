"""Seven Determinants of Vision and academic calculation framework.

Implements the exact Seven Determinants of Vision extracted from the course
lecture and supplied reference materials:
  - Lecture: SIGHT LINE lecture.pdf (Dr. Mohamed EL-Mersawy, 2026/2027),
    Slide 10 (SIGHTLINES / SEATING ARRANGEMENT 09, numbered 1..7) and
    Slide 21 (DETERMINANTS OF VISION IN HALLS, numbered 01..07).
  - Supporting slides & reference frames: Slides 7-15 and 02_data refrence/6.PNG-13.PNG.

Every determinant links the analytical definition, formula, parameters,
units, measured scene value, target criterion, engineering assumptions,
and exact course source reference directly to live SightlineScenePlan geometry.
"""

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.geometry_models import Point3D, RowPlatformSpec, SeatInstance, SightlineScenePlan
from sightline.ray_models import SceneVisibilityReport


@dataclass(frozen=True)
class DeterminantSourceRef:
    """Traceable reference to the supplied academic lecture or visual diagram."""

    source_id: str
    title: str
    slide_or_page: str
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "slide_or_page": self.slide_or_page,
            "note": self.note,
        }


_LECTURE_SLIDE_10 = DeterminantSourceRef(
    source_id="LECTURE_2026_S10",
    title="SIGHT LINE lecture.pdf — Technical Installation 06 (Dr. Mohamed EL-Mersawy, 2026/2027)",
    slide_or_page="Slide 10 (Section 02 / Sightline geometry & dimensional parameters, 1..7) & Slide 21",
    note="Defines the numbered 7 sightline parameters: Stage Height, Point of Focus, Row-1 Distance, Head Top Level, Eye Height, Row Spacing, Riser Height.",
)
_LECTURE_SLIDE_7 = DeterminantSourceRef(
    source_id="LECTURE_2026_S07",
    title="SIGHT LINE lecture.pdf — Plan Geometry & Visual Field (Dr. Mohamed EL-Mersawy, 2026/2027)",
    slide_or_page="Slide 7 & Slide 12 (Ref 01); 02_data refrence/6.PNG-8.PNG",
    note="Horizontal viewing cones <= 110 deg (front zone), <= 60 deg (mid zone), <= 30 deg (rear zone); vertical limits +/-35 deg (comfort 25 deg up / 30 deg down).",
)
_LECTURE_SLIDE_8_9 = DeterminantSourceRef(
    source_id="LECTURE_2026_S08_09",
    title="SIGHT LINE lecture.pdf — Seat Clearances, Obstructions & Circulation",
    slide_or_page="Slides 8-9 & Slide 13 (Ref 02); 02_data refrence/9.PNG, 12.PNG",
    note="Back-to-back row spacing >= 0.90 m (90 cm), clear passage >= 0.30 m (30 cm), seated eye height 1.12 m (112 cm / 44 in), head top offset ~0.12-0.13 m, max stepped slope 35 deg.",
)
_LECTURE_SLIDE_11_15 = DeterminantSourceRef(
    source_id="LECTURE_2026_S11_15",
    title="SIGHT LINE lecture.pdf — Inclination Curve & Theater Sightlines",
    slide_or_page="Slides 11 & 15 (Ref 04); 02_data refrence/11.PNG-12.PNG",
    note="Isocidomal floor slope E_n = D_n * (E_1/D_1 + C * sum(1/D_j)), constant-rise C-value check C_n = E_n*(D_{n-1}/D_n) - E_{n-1}, Gellinek inclination, balcony overhang & railing checks.",
)


@dataclass(frozen=True)
class DeterminantEvaluation:
    """Complete academic & quantitative evaluation of one Determinant of Vision."""

    determinant_id: str
    number: int
    name: str
    symbol: str
    definition: str
    formula_expression: str
    input_parameters: Mapping[str, Any]
    calculated_value: Optional[float]
    unit: str
    target_criterion: str
    passed: bool
    engineering_assumptions: Tuple[str, ...]
    source_references: Tuple[DeterminantSourceRef, ...]
    details: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_parameters", MappingProxyType(dict(self.input_parameters)))
        object.__setattr__(self, "engineering_assumptions", tuple(self.engineering_assumptions))
        object.__setattr__(self, "source_references", tuple(self.source_references))
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "determinant_id": self.determinant_id,
            "number": self.number,
            "name": self.name,
            "symbol": self.symbol,
            "definition": self.definition,
            "formula_expression": self.formula_expression,
            "input_parameters": dict(self.input_parameters),
            "calculated_value": self.calculated_value,
            "unit": self.unit,
            "target_criterion": self.target_criterion,
            "passed": self.passed,
            "engineering_assumptions": list(self.engineering_assumptions),
            "source_references": [r.to_dict() for r in self.source_references],
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class RowDeterminantCalculation:
    """Row-level calculation table row tying 3D geometry to the Seven Determinants."""

    row_number: int
    tier_id: str
    sector_id: str
    seat_count: int
    distance_from_aps_m: float
    floor_elevation_m: float
    eye_elevation_m: float
    riser_height_m: float
    tread_depth_m: float
    rake_angle_deg: float
    analytical_c_value_m: Optional[float]
    vertical_sightline_angle_deg: float
    horizontal_viewing_angle_deg: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "row_number": self.row_number,
            "tier_id": self.tier_id,
            "sector_id": self.sector_id,
            "seat_count": self.seat_count,
            "distance_from_aps_m": round(self.distance_from_aps_m, 4),
            "floor_elevation_m": round(self.floor_elevation_m, 4),
            "eye_elevation_m": round(self.eye_elevation_m, 4),
            "riser_height_m": round(self.riser_height_m, 4),
            "tread_depth_m": round(self.tread_depth_m, 4),
            "rake_angle_deg": round(self.rake_angle_deg, 3),
            "analytical_c_value_m": (
                round(self.analytical_c_value_m, 4) if self.analytical_c_value_m is not None else None
            ),
            "vertical_sightline_angle_deg": round(self.vertical_sightline_angle_deg, 3),
            "horizontal_viewing_angle_deg": round(self.horizontal_viewing_angle_deg, 3),
        }


@dataclass(frozen=True)
class SevenDeterminantsReport:
    """Complete academic Seven Determinants of Vision report for one arena scene."""

    plan_id: str
    scenario_name: str
    event_type: str
    determinants: Tuple[DeterminantEvaluation, ...]
    row_calculations: Tuple[RowDeterminantCalculation, ...]
    all_passed: bool
    passed_count: int
    total_count: int
    horizontal_cone_summary: Mapping[str, Any]
    c_value_summary: Mapping[str, Any]
    disclaimer: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "determinants", tuple(self.determinants))
        object.__setattr__(self, "row_calculations", tuple(self.row_calculations))
        object.__setattr__(self, "horizontal_cone_summary", MappingProxyType(dict(self.horizontal_cone_summary)))
        object.__setattr__(self, "c_value_summary", MappingProxyType(dict(self.c_value_summary)))

    def get(self, determinant_id: str) -> DeterminantEvaluation:
        for d in self.determinants:
            if d.determinant_id == determinant_id:
                return d
        raise KeyError(f"Unknown determinant_id '{determinant_id}'.")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "scenario_name": self.scenario_name,
            "event_type": self.event_type,
            "all_passed": self.all_passed,
            "passed_count": self.passed_count,
            "total_count": self.total_count,
            "determinants": [d.to_dict() for d in self.determinants],
            "row_calculations": [r.to_dict() for r in self.row_calculations],
            "horizontal_cone_summary": dict(self.horizontal_cone_summary),
            "c_value_summary": dict(self.c_value_summary),
            "disclaimer": self.disclaimer,
        }

    def to_markdown(self) -> str:
        lines: List[str] = [
            f"# Seven Determinants of Vision — {self.scenario_name or self.plan_id}",
            "",
            f"- **Plan ID:** `{self.plan_id}`",
            f"- **Event Type:** `{self.event_type}`",
            f"- **Overall Evaluation:** `{self.passed_count}/{self.total_count}` determinants satisfied (`all_passed={self.all_passed}`)",
            "",
            "## Summary Matrix",
            "",
            "| # | Determinant | Symbol | Measured | Criterion | Status | Primary Source |",
            "|---|---|---|---|---|---|---|",
        ]
        for d in self.determinants:
            meas = f"{d.calculated_value:.4f} {d.unit}" if d.calculated_value is not None else f"N/A ({d.unit})"
            status = "PASS" if d.passed else "FAIL"
            src = d.source_references[0].slide_or_page if d.source_references else "Course Lecture"
            lines.append(
                f"| D{d.number} | {d.name} | `{d.symbol}` | {meas} | {d.target_criterion} | **{status}** | {src} |"
            )

        lines.extend(["", "## Detailed Determinants & Engineering Formulations", ""])
        for d in self.determinants:
            status = "PASS" if d.passed else "FAIL"
            lines.extend(
                [
                    f"### {d.determinant_id}: {d.name} (`{d.symbol}`) — {status}",
                    "",
                    f"- **Definition:** {d.definition}",
                    f"- **Formula:** `{d.formula_expression}`",
                    f"- **Target Criterion:** {d.target_criterion}",
                    f"- **Calculated Value:** `{d.calculated_value}` {d.unit}",
                    f"- **Inputs:** `{dict(d.input_parameters)}`",
                    "- **Engineering Assumptions:** " + "; ".join(d.engineering_assumptions),
                    "- **Source Citations:** "
                    + "; ".join(f"{r.title} [{r.slide_or_page}]" for r in d.source_references),
                    "",
                ]
            )

        lines.extend(
            [
                "## Row-by-Row Sightline Calculation Table (Sampled Across Sectors/Tiers)",
                "",
                "| Tier | Sector | Row | Seats | D (m) | Floor Z (m) | Eye Z (m) | Riser y (m) | Tread d (m) | Rake (deg) | C-Value (m) | Vert Gaze (deg) | Horiz Cone (deg) |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for r in self.row_calculations:
            c_str = f"{r.analytical_c_value_m:.4f}" if r.analytical_c_value_m is not None else "—"
            lines.append(
                f"| {r.tier_id} | {r.sector_id} | {r.row_number} | {r.seat_count} | "
                f"{r.distance_from_aps_m:.3f} | {r.floor_elevation_m:.3f} | {r.eye_elevation_m:.3f} | "
                f"{r.riser_height_m:.3f} | {r.tread_depth_m:.3f} | {r.rake_angle_deg:.2f} | "
                f"{c_str} | {r.vertical_sightline_angle_deg:.2f} | {r.horizontal_viewing_angle_deg:.2f} |"
            )

        lines.extend(["", f"> **Disclaimer:** {self.disclaimer}", ""])
        return "\n".join(lines)


def _point_to_segment_distance_xy(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    abx = bx - ax
    aby = by - ay
    denom = abx * abx + aby * aby
    if denom <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / denom))
    return math.hypot(px - (ax + t * abx), py - (ay + t * aby))


def _min_xy_distance_to_stage(
    pts_xy: Sequence[Tuple[float, float]],
    stage_poly_xy: Sequence[Tuple[float, float]],
    stage_bbox_xy: Tuple[float, float, float, float],
) -> float:
    sx0, sy0, sx1, sy1 = stage_bbox_xy
    min_d = float("inf")
    # Point-to-stage-edges distance (0.0 if inside axis-aligned or polygon edge touches)
    for px, py in pts_xy:
        if sx0 <= px <= sx1 and sy0 <= py <= sy1:
            # Inside AABB; check polygon winding if polygon provided
            inside = True
            if len(stage_poly_xy) >= 3:
                inside = _point_in_poly_xy(px, py, stage_poly_xy)
            if inside:
                return 0.0
        if len(stage_poly_xy) >= 2:
            n = len(stage_poly_xy)
            for idx in range(n):
                ax, ay = stage_poly_xy[idx]
                bx, by = stage_poly_xy[(idx + 1) % n]
                d = _point_to_segment_distance_xy(px, py, ax, ay, bx, by)
                if d < min_d:
                    min_d = d
        else:
            cx = max(sx0, min(px, sx1))
            cy = max(sy0, min(py, sy1))
            d = math.hypot(px - cx, py - cy)
            if d < min_d:
                min_d = d
    return min_d


def _point_in_poly_xy(px: float, py: float, poly: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _platform_footprint_points(plat: RowPlatformSpec) -> Tuple[Tuple[float, float], ...]:
    if plat.prism is not None and plat.prism.footprint_xy:
        return plat.prism.footprint_xy
    b = plat.bbox
    return (
        (b.min_pt.x_m, b.min_pt.y_m),
        (b.max_pt.x_m, b.min_pt.y_m),
        (b.max_pt.x_m, b.max_pt.y_m),
        (b.min_pt.x_m, b.max_pt.y_m),
    )


def _seat_horizontal_angle_to_stage_width_deg(
    eye: Point3D,
    stage_width_m: float,
    stage_center: Point3D,
    forward_xy: Tuple[float, float],
) -> float:
    """Compute subtended horizontal viewing cone (deg) across the front stage/field span."""
    half_w = 0.5 * max(0.5, stage_width_m)
    fx, fy = forward_xy
    # Right vector perpendicular to forward in XY
    rx, ry = -fy, fx
    p_left = (stage_center.x_m - half_w * rx, stage_center.y_m - half_w * ry)
    p_right = (stage_center.x_m + half_w * rx, stage_center.y_m + half_w * ry)
    v1x, v1y = p_left[0] - eye.x_m, p_left[1] - eye.y_m
    v2x, v2y = p_right[0] - eye.x_m, p_right[1] - eye.y_m
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 <= 1e-9 or n2 <= 1e-9:
        return 180.0
    cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_a))


def evaluate_seven_determinants(
    scene: SightlineScenePlan,
    visibility_report: Optional[SceneVisibilityReport] = None,
    *,
    scenario_name: str = "",
    event_type: str = "arena",
    head_top_offset_m: Optional[float] = None,
    eye_height_m: Optional[float] = None,
    seat_depth_m: Optional[float] = None,
    target_c_value_m: Optional[float] = None,
    min_first_row_distance_m: float = 1.50,
    min_row_spacing_m: float = 0.90,
    min_clear_passage_m: float = 0.30,
    max_rake_deg: float = 35.0,
    max_stage_height_m: float = 1.80,
) -> SevenDeterminantsReport:
    """Evaluate all Seven Determinants of Vision from SightlineScenePlan geometry.

    Uses exact course definitions from Dr. Mohamed EL-Mersawy's 2026/2027 lecture
    (SIGHT LINE lecture.pdf Slides 7-15 & 21) and supplied reference diagrams.
    """
    if not scene.seats:
        raise ValueError("Cannot evaluate Seven Determinants on a scene with zero seats.")
    if not scene.focal_points:
        raise ValueError("Cannot evaluate Seven Determinants on a scene with zero focal points.")

    params = scene.study_result.parameters
    resolved_eye_h = float(eye_height_m if eye_height_m is not None else params.eye_height_m)
    resolved_head_off = float(head_top_offset_m if head_top_offset_m is not None else params.head_top_offset_m)
    resolved_seat_depth = float(seat_depth_m if seat_depth_m is not None else scene.layout_config.seat_depth_m)
    resolved_target_c = float(target_c_value_m if target_c_value_m is not None else params.target_c_value_m)

    aps_fp = scene.focal_points[0]
    aps_pt = aps_fp.point
    stage_height_m = float(scene.stage.height_m)
    aps_above_stage_m = float(aps_pt.z_m - stage_height_m)

    # Group seats and platforms by (tier_id, sector_id, row_number)
    grouped_seats: Dict[Tuple[str, str, int], List[SeatInstance]] = {}
    for s in scene.seats:
        sec_id = str(s.metadata.get("sector_id", scene.sector_id))
        grouped_seats.setdefault((s.tier_id, sec_id, s.row_number), []).append(s)

    grouped_plats: Dict[Tuple[str, str, int], List[RowPlatformSpec]] = {}
    for p in scene.row_platforms:
        sec_id = str(p.metadata.get("sector_id", scene.sector_id))
        grouped_plats.setdefault((p.tier_id, sec_id, p.row_number), []).append(p)

    # Sort groups cleanly by (tier_id, sector_id, row_number)
    groups_by_bank: Dict[Tuple[str, str], List[int]] = {}
    for tier_id, sec_id, row_num in grouped_seats:
        groups_by_bank.setdefault((tier_id, sec_id), []).append(row_num)
    for key in groups_by_bank:
        groups_by_bank[key] = sorted(set(groups_by_bank[key]))

    stage_poly = (
        scene.stage.prism.footprint_xy
        if (scene.stage.prism is not None and scene.stage.prism.footprint_xy)
        else ()
    )
    sb = scene.stage.bbox
    stage_bbox_xy = (sb.min_pt.x_m, sb.min_pt.y_m, sb.max_pt.x_m, sb.max_pt.y_m)

    row_calcs: List[RowDeterminantCalculation] = []
    tread_values: List[float] = []
    riser_values: List[float] = []
    rake_values: List[float] = []
    all_c_values: List[float] = []
    vert_gaze_values: List[float] = []
    front_zone_angles: List[float] = []
    mid_zone_angles: List[float] = []
    rear_zone_angles: List[float] = []
    row1_edge_setbacks: List[float] = []
    row1_aps_distances: List[float] = []

    for (tier_id, sec_id), row_nums in sorted(groups_by_bank.items()):
        is_floor_seating = "FLOOR" in tier_id.upper() or "FLOOR" in sec_id.upper()
        n_rows_bank = len(row_nums)
        prev_eye: Optional[Point3D] = None
        prev_floor_z: Optional[float] = None

        for idx, rn in enumerate(row_nums):
            r_seats = grouped_seats[(tier_id, sec_id, rn)]
            mid_seat = r_seats[len(r_seats) // 2]
            eye = mid_seat.eye_point
            d_horiz = math.hypot(eye.x_m - aps_pt.x_m, eye.y_m - aps_pt.y_m)
            plats = grouped_plats.get((tier_id, sec_id, rn), [])
            floor_z = plats[0].floor_z_m if plats else (eye.z_m - resolved_eye_h)

            if mid_seat.frame is not None:
                fwd_xy = (-mid_seat.frame.y_axis.dx_m, -mid_seat.frame.y_axis.dy_m)
            else:
                norm_xy = max(1e-9, d_horiz)
                fwd_xy = ((aps_pt.x_m - eye.x_m) / norm_xy, (aps_pt.y_m - eye.y_m) / norm_xy)

            if idx == 0:
                if not is_floor_seating:
                    row1_aps_distances.append(d_horiz)
                    if plats:
                        min_edge_d = min(
                            _min_xy_distance_to_stage(_platform_footprint_points(pl), stage_poly, stage_bbox_xy)
                            for pl in plats
                        )
                        row1_edge_setbacks.append(min_edge_d)
                    else:
                        row1_edge_setbacks.append(max(0.0, d_horiz - 0.5 * scene.stage.depth_m))
                # Measure orthogonal tread depth from next row along row-back axis (or platform metadata)
                plat_tread = float(plats[0].metadata["tread_m"]) if (plats and "tread_m" in plats[0].metadata) else None
                if plat_tread is not None:
                    tread = plat_tread
                elif n_rows_bank >= 2:
                    next_seats = grouped_seats[(tier_id, sec_id, row_nums[1])]
                    next_eye = next_seats[len(next_seats) // 2].eye_point
                    back_dx = next_eye.x_m - eye.x_m
                    back_dy = next_eye.y_m - eye.y_m
                    axial_t = abs(back_dx * (-fwd_xy[0]) + back_dy * (-fwd_xy[1]))
                    tread = axial_t if axial_t > 0.05 else math.hypot(back_dx, back_dy)
                else:
                    tread = params.row_tread_m
                riser = 0.0
                rake_deg = 0.0
            else:
                assert prev_eye is not None and prev_floor_z is not None
                plat_tread = float(plats[0].metadata["tread_m"]) if (plats and "tread_m" in plats[0].metadata) else None
                if plat_tread is not None:
                    tread = plat_tread
                else:
                    back_dx = eye.x_m - prev_eye.x_m
                    back_dy = eye.y_m - prev_eye.y_m
                    axial_t = abs(back_dx * (-fwd_xy[0]) + back_dy * (-fwd_xy[1]))
                    tread = max(0.05, axial_t if axial_t > 0.05 else math.hypot(back_dx, back_dy))
                riser = floor_z - prev_floor_z
                rake_deg = math.degrees(math.atan2(abs(riser), tread))

            if idx > 0 or n_rows_bank == 1:
                tread_values.append(tread)
            if idx > 0:
                riser_values.append(riser)
                rake_values.append(rake_deg)

            # Analytical C-value wrt previous row in same (tier, sector)
            c_val = mid_seat.analytical_c_prev_row_m
            if c_val is None and prev_eye is not None:
                d_prev = math.hypot(prev_eye.x_m - aps_pt.x_m, prev_eye.y_m - aps_pt.y_m)
                if d_prev > 1e-6:
                    e_curr = eye.z_m - aps_pt.z_m
                    e_prev = prev_eye.z_m - aps_pt.z_m
                    c_val = e_curr * (d_prev / max(1e-6, d_horiz)) - e_prev
            if c_val is not None:
                all_c_values.append(c_val)

            vert_deg = math.degrees(math.atan2(aps_pt.z_m - eye.z_m, max(1e-6, d_horiz)))
            vert_gaze_values.append(abs(vert_deg))

            # Horizontal cone across representative viewing span
            span_w = min(scene.stage.width_m, params.target_focal_width_m) if scene.stage.width_m > 0 else params.target_focal_width_m
            horiz_cone_deg = _seat_horizontal_angle_to_stage_width_deg(
                eye, span_w, scene.stage.apron_center, fwd_xy
            )

            # Classify into Zone 1 (front third), Zone 2 (middle), Zone 3 (rear)
            frac = idx / max(1, n_rows_bank - 1) if n_rows_bank > 1 else 0.0
            if frac < 0.34:
                front_zone_angles.append(horiz_cone_deg)
            elif frac < 0.67:
                mid_zone_angles.append(horiz_cone_deg)
            else:
                rear_zone_angles.append(horiz_cone_deg)

            row_calcs.append(
                RowDeterminantCalculation(
                    row_number=rn,
                    tier_id=tier_id,
                    sector_id=sec_id,
                    seat_count=len(r_seats),
                    distance_from_aps_m=d_horiz,
                    floor_elevation_m=floor_z,
                    eye_elevation_m=eye.z_m,
                    riser_height_m=riser,
                    tread_depth_m=tread,
                    rake_angle_deg=rake_deg,
                    analytical_c_value_m=c_val,
                    vertical_sightline_angle_deg=vert_deg,
                    horizontal_viewing_angle_deg=horiz_cone_deg,
                )
            )
            prev_eye = eye
            prev_floor_z = floor_z

    # Also gather every built seat's exact C-value if populated
    seat_c_all = [s.analytical_c_prev_row_m for s in scene.seats if s.analytical_c_prev_row_m is not None]
    eff_c_values = seat_c_all if seat_c_all else all_c_values
    min_c = min(eff_c_values) if eff_c_values else resolved_target_c
    mean_c = sum(eff_c_values) / len(eff_c_values) if eff_c_values else resolved_target_c
    max_c = max(eff_c_values) if eff_c_values else resolved_target_c

    min_setback_m = min(row1_edge_setbacks) if row1_edge_setbacks else params.first_row_distance_m
    min_aps_r1_m = min(row1_aps_distances) if row1_aps_distances else params.first_row_distance_m
    min_tread = min(tread_values) if tread_values else params.row_tread_m
    min_clear_pass = min_tread - resolved_seat_depth
    max_rake = max(rake_values) if rake_values else 0.0
    max_riser = max(riser_values) if riser_values else 0.0
    min_riser = min(riser_values) if riser_values else 0.0
    max_vert_gaze = max(vert_gaze_values) if vert_gaze_values else 0.0

    # Horizontal viewing cones (Lecture Slide 7: 110 / 60 / 30 deg guidelines)
    z1_ang = max(front_zone_angles) if front_zone_angles else 0.0
    z2_ang = max(mid_zone_angles) if mid_zone_angles else None
    z3_ang = max(rear_zone_angles) if rear_zone_angles else None
    # Also retain Phase 1 study_result visual cone if populated
    study_cone = scene.study_result.visual_cone

    vis_3d_clear_pct: Optional[float] = None
    if visibility_report is not None and visibility_report.total_evaluated_seats > 0:
        vis_3d_clear_pct = 100.0 * (visibility_report.clear_primary_count / float(visibility_report.total_evaluated_seats))

    # Build exact 7 Determinants matching Lecture Slide 10 (1..7) & Slide 21 (01..07)
    d1 = DeterminantEvaluation(
        determinant_id="D1",
        number=1,
        name="Height of the Stage / Event Floor",
        symbol="Y_sk / H_stage",
        definition=(
            "Vertical datum elevation of the stage apron or playing/event surface relative to "
            "the ground auditorium datum (z = 0.0 m). Controls vertical sightline origin and neck tilt."
        ),
        formula_expression="H_stage = z_stage_top - z_datum; z_APS = H_stage + h_aps_above_stage",
        input_parameters={
            "stage_width_m": round(scene.stage.width_m, 3),
            "stage_depth_m": round(scene.stage.depth_m, 3),
            "max_stage_height_m": max_stage_height_m,
        },
        calculated_value=round(stage_height_m, 4),
        unit="m",
        target_criterion=f"0.00 m <= H_stage <= {max_stage_height_m:.2f} m",
        passed=(0.0 - 1e-6 <= stage_height_m <= max_stage_height_m + 1e-6),
        engineering_assumptions=(
            "Measured from global z=0.0 m floor datum; playing courts sit near 0.00 m while concert end stages raise to 0.90-1.50 m.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_11_15),
        details={"stage_element_id": scene.stage.element_id, "aps_above_stage_m": round(aps_above_stage_m, 4)},
    )

    d2 = DeterminantEvaluation(
        determinant_id="D2",
        number=2,
        name="Point of Focus on the Stage / Event Floor (APS)",
        symbol="P / APS",
        definition=(
            "Arrival Point of Sight (P / APS): governing 3D focal point(s) on the playing court "
            "or stage apron line toward which all spectator sightlines must converge unobstructed."
        ),
        formula_expression="APS = (x_aps, y_aps, H_stage + h_aps); ray_i = APS - Eye_i",
        input_parameters={
            "focal_point_count": len(scene.focal_points),
            "primary_focal_id": aps_fp.element_id,
            "primary_focal_xyz_m": [round(aps_pt.x_m, 3), round(aps_pt.y_m, 3), round(aps_pt.z_m, 3)],
        },
        calculated_value=round(aps_pt.z_m, 4),
        unit="m (APS z)",
        target_criterion=">= 1 valid focal point defined & 3D rays traced (max vertical gaze <= 35.0 deg)",
        passed=(len(scene.focal_points) >= 1 and max_vert_gaze <= 35.0 + 1e-6),
        engineering_assumptions=(
            "Sports courts evaluate perimeter touchlines/center plus 12-15 m high-ball targets where defined; end-stage concerts focus on performer apron datum.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_11_15),
        details={
            "focal_ids": [fp.element_id for fp in scene.focal_points],
            "max_vertical_gaze_deg": round(max_vert_gaze, 3),
        },
    )

    d3_passed = (min_setback_m + 1e-6 >= min_first_row_distance_m) and (max_vert_gaze <= 35.0 + 1e-6)
    d3 = DeterminantEvaluation(
        determinant_id="D3",
        number=3,
        name="Distance Between First Row and Stage / Event Edge",
        symbol="Pi / D_1",
        definition=(
            "Clear horizontal setback (Pi >= 1.50 m) between the front edge of the first fixed/tiered "
            "seating row and the stage or playing-field boundary, governing horizontal viewing cones "
            "(110 deg front, 60 deg mid, 30 deg rear) and vertical sightline comfort (<= 35 deg)."
        ),
        formula_expression=(
            "Pi = min_xy_dist(Row_1_front, Stage_edge); "
            "alpha_horiz = arccos((v_L . v_R)/(|v_L||v_R|)); theta_vert = atan2(z_APS - z_eye, D)"
        ),
        input_parameters={
            "min_first_row_setback_m": min_first_row_distance_m,
            "target_focal_width_m": round(params.target_focal_width_m, 3),
            "cone_limits_deg": {"front": 110.0, "mid": 60.0, "rear": 30.0, "vertical": 35.0},
        },
        calculated_value=round(min_setback_m, 4),
        unit="m",
        target_criterion=f"Setback Pi >= {min_first_row_distance_m:.2f} m and vertical gaze <= 35.0 deg",
        passed=d3_passed,
        engineering_assumptions=(
            "When flat/retractable floor seating is added on the arena floor for concerts, setback Pi is measured at the tiered bowl perimeter edge and both APS radial & edge setbacks are reported.",
            "In 360-deg multi-sector sports arenas, side/end sectors are checked for clear touchline setback >= 1.50 m.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_7),
        details={
            "min_aps_radial_distance_m": round(min_aps_r1_m, 4),
            "front_zone_max_horiz_cone_deg": round(z1_ang, 2),
            "mid_zone_max_horiz_cone_deg": round(z2_ang, 2) if z2_ang is not None else None,
            "rear_zone_max_horiz_cone_deg": round(z3_ang, 2) if z3_ang is not None else None,
            "study_visual_cone_category": study_cone.distance_category,
            "max_vertical_gaze_deg": round(max_vert_gaze, 3),
        },
    )

    c_thresh_check = min(resolved_target_c, 0.090) if abs(resolved_target_c - 0.090) > 1e-6 else resolved_target_c
    # Enforce strictly against the caller's target_c_value_m
    d4_passed = (min_c + 1e-6 >= resolved_target_c) and (
        visibility_report is None or visibility_report.obstructed_primary_count == 0
    )
    d4 = DeterminantEvaluation(
        determinant_id="D4",
        number=4,
        name="Head Top Level and Sightline C-Value Clearance",
        symbol="c / C_n",
        definition=(
            "Vertical clearance (c, C-value) between a spectator's sightline ray to APS and the top of "
            "the head (eye height + crown offset, ~1.22-1.25 m) of spectators seated in rows ahead."
        ),
        formula_expression=(
            "C_n = E_n * (D_{n-1} / D_n) - E_{n-1}; "
            "Crown_level = Floor_z + H_eye + head_top_offset_m"
        ),
        input_parameters={
            "head_top_offset_m": resolved_head_off,
            "crown_above_floor_m": round(resolved_eye_h + resolved_head_off, 4),
            "target_c_value_m": resolved_target_c,
        },
        calculated_value=round(min_c, 4),
        unit="m (min C-value)",
        target_criterion=f"min C_n >= {resolved_target_c:.3f} m"
        + (" and 0 primary 3D obstructions" if visibility_report is not None else ""),
        passed=d4_passed,
        engineering_assumptions=(
            f"Seated head-top crown offset = {resolved_head_off:.3f} m above eye level (total crown {resolved_eye_h + resolved_head_off:.3f} m; lecture diagram shows 10-13 cm).",
            "Staggered seating improves lateral gaps around row (n-1) heads, while curved rows with radials verify 3D clearance via BVH raycasting.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_8_9, _LECTURE_SLIDE_11_15),
        details={
            "min_c_m": round(min_c, 4),
            "mean_c_m": round(mean_c, 4),
            "max_c_m": round(max_c, 4),
            "primary_3d_clear_pct": round(vis_3d_clear_pct, 2) if vis_3d_clear_pct is not None else None,
            "primary_3d_obstructed_count": visibility_report.obstructed_primary_count if visibility_report else None,
        },
    )

    d5 = DeterminantEvaluation(
        determinant_id="D5",
        number=5,
        name="Eye Height (Seated Spectator)",
        symbol="Y_a / H_eye",
        definition=(
            "Vertical elevation of the spectator's eye point above their row floor slab, "
            "documented in the lecture as 1.12 m (112 cm / 44 in) for standard seated spectators."
        ),
        formula_expression="z_eye,n = z_floor,n + H_eye; E_n = z_eye,n - z_APS",
        input_parameters={
            "configured_eye_height_m": resolved_eye_h,
            "lecture_standard_eye_height_m": 1.12,
            "wheelchair_eye_height_m": 1.20,
        },
        calculated_value=round(resolved_eye_h, 4),
        unit="m",
        target_criterion="1.05 m <= H_eye <= 1.25 m (lecture standard = 1.12 m)",
        passed=(1.05 - 1e-6 <= resolved_eye_h <= 1.25 + 1e-6),
        engineering_assumptions=(
            "Seated adult anthropometric datum taken as 1.12 m (112 cm) per Lecture Slide 10 & Slide 15; wheelchair bays use 1.20 m eye height.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_8_9),
        details={
            "row_1_eye_global_z_m": round(row_calcs[0].eye_elevation_m, 4) if row_calcs else None,
            "max_eye_global_z_m": round(max(r.eye_elevation_m for r in row_calcs), 4) if row_calcs else None,
        },
    )

    d6_passed = (min_tread + 1e-6 >= min_row_spacing_m) and (min_clear_pass + 1e-6 >= min_clear_passage_m)
    d6 = DeterminantEvaluation(
        determinant_id="D6",
        number=6,
        name="Distance Between Rows (Row-to-Row Spacing / Tread)",
        symbol="d / T",
        definition=(
            "Horizontal back-to-back row spacing (tread depth d / T >= 0.90 m per Slide 8) "
            "and resulting clear knee/passageway width (>= 0.30 m between seat back and folded front seat)."
        ),
        formula_expression="T_n = D_n - D_{n-1}; Clear_passage = T_n - seat_depth_m",
        input_parameters={
            "seat_depth_m": resolved_seat_depth,
            "min_row_spacing_m": min_row_spacing_m,
            "min_clear_passage_m": min_clear_passage_m,
        },
        calculated_value=round(min_tread, 4),
        unit="m",
        target_criterion=f"T >= {min_row_spacing_m:.2f} m back-to-back and clear passage >= {min_clear_passage_m:.2f} m",
        passed=d6_passed,
        engineering_assumptions=(
            f"Seat depth assumed {resolved_seat_depth:.3f} m; back-to-back spacing < 0.90 m or passage < 0.30 m flags egress/comfort violation per Lecture Slide 8.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_8_9),
        details={
            "min_tread_m": round(min_tread, 4),
            "max_tread_m": round(max(tread_values) if tread_values else min_tread, 4),
            "min_clear_passage_m": round(min_clear_pass, 4),
        },
    )

    d7_passed = (max_rake <= max_rake_deg + 1e-6) and scene.study_result.all_aisle_steps_feasible
    d7 = DeterminantEvaluation(
        determinant_id="D7",
        number=7,
        name="Stair Riser Height and Seating Bowl Rake",
        symbol="y / R / K_n",
        definition=(
            "Inter-row vertical floor step height (y / R_n = E_n - E_{n-1}) producing progressive "
            "rake angle theta_n = atan(R_n / T_n) <= 35 deg, decomposed into walkable radial aisle steps."
        ),
        formula_expression=(
            "Isocidomal: E_n = D_n * (E_1 / D_1 + C * sum_{j=1..n-1}(1 / D_j)); "
            "R_n = E_n - E_{n-1}; rake_n = atan(R_n / T_n)"
        ),
        input_parameters={
            "max_rake_deg": max_rake_deg,
            "min_aisle_riser_m": params.min_aisle_riser_m,
            "max_aisle_riser_m": params.max_aisle_riser_m,
            "profile_mode": scene.study_result.profile_mode.value,
        },
        calculated_value=round(max_rake, 3),
        unit="deg (max rake)",
        target_criterion=f"Max rake <= {max_rake_deg:.1f} deg and all aisle steps feasible",
        passed=d7_passed,
        engineering_assumptions=(
            "Stepped arena tiers above 35 deg exceed maximum safe stepped rake (Slide 9 / Slide 11) and must be constrained by tread widening or balcony splitting.",
        ),
        source_references=(_LECTURE_SLIDE_10, _LECTURE_SLIDE_8_9, _LECTURE_SLIDE_11_15),
        details={
            "min_row_riser_m": round(min_riser, 4),
            "max_row_riser_m": round(max_riser, 4),
            "all_aisle_steps_feasible": scene.study_result.all_aisle_steps_feasible,
            "infeasible_aisle_rows": list(scene.study_result.infeasible_aisle_rows),
        },
    )

    dets = (d1, d2, d3, d4, d5, d6, d7)
    passed_count = sum(1 for d in dets if d.passed)
    cone_summary = {
        "front_zone_max_deg": round(z1_ang, 2),
        "front_zone_limit_deg": 110.0,
        "front_zone_ok": z1_ang <= 110.0 + 1e-6,
        "mid_zone_max_deg": round(z2_ang, 2) if z2_ang is not None else None,
        "mid_zone_limit_deg": 60.0,
        "mid_zone_ok": (z2_ang <= 60.0 + 1e-6) if z2_ang is not None else None,
        "rear_zone_max_deg": round(z3_ang, 2) if z3_ang is not None else None,
        "rear_zone_limit_deg": 30.0,
        "rear_zone_ok": (z3_ang <= 30.0 + 1e-6) if z3_ang is not None else None,
        "max_vertical_gaze_deg": round(max_vert_gaze, 2),
        "vertical_limit_deg": 35.0,
    }
    c_summary = {
        "min_c_m": round(min_c, 4),
        "mean_c_m": round(mean_c, 4),
        "max_c_m": round(max_c, 4),
        "target_c_m": resolved_target_c,
        "evaluated_rows": len(row_calcs),
        "evaluated_seats": len(scene.seats),
    }

    return SevenDeterminantsReport(
        plan_id=scene.plan_id,
        scenario_name=scenario_name or scene.plan_id,
        event_type=event_type,
        determinants=dets,
        row_calculations=tuple(row_calcs),
        all_passed=(passed_count == len(dets)),
        passed_count=passed_count,
        total_count=len(dets),
        horizontal_cone_summary=cone_summary,
        c_value_summary=c_summary,
        disclaimer=(
            "Evaluates the Seven Determinants of Vision from Dr. Mohamed EL-Mersawy's 2026/2027 "
            "Technical Installation lecture slides and course reference diagrams against live 3D scene geometry. "
            "Academic calculations support conceptual/preliminary design and do not substitute for licensed "
            "structural, mechanical, fire/life-safety, or AHJ code certification."
        ),
    )
