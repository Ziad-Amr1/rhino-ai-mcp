"""Human Vision, Multi-Focus Target Evaluation, Viewing Angles & First-Row Comfort Engine.

Strictly separates:
  1. Audience eye & head-top coordinates (floor_z + seated_eye_height_m, no double-add)
  2. Analytical C-value clearance (computed separately from viewing angles & obstructions)
  3. Vertical viewing angles (upward/downward relative to horizontal eye level)
  4. Apparent horizontal viewing extent across actual court/stage boundary corners
     (distinct from bowl radial arc sweep) vs Neufert 30/60/110 deg zones
  5. Eye rotation limits (+25/-30 deg), visual field (+50/-70 deg, +/-62 deg binocular),
     explicit head/neck posture model, & QSC ~30 deg cinema front-row guidance
  6. Dedicated First-Row Comfort Validation evaluating low and elevated targets separately.
"""

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.geometry_models import Point3D, SeatInstance, SightlineScenePlan
from sightline.ray_models import SceneVisibilityReport


@dataclass(frozen=True)
class HumanVisionConfig:
    """Configurable anthropometric, visual-field, eye-rotation, and neck-posture parameters."""

    seated_eye_height_m: float = 1.12       # Course Lecture Slide 10 / 15 (112 cm / 44 in)
    head_top_offset_m: float = 0.13         # Course Lecture 02_data refrence/9.PNG (13 cm)
    wheelchair_eye_height_m: float = 1.20
    normal_resting_gaze_deg: float = -15.0  # Normal seated line of sight (15 deg down, 6.PNG)
    eye_rotation_up_limit_deg: float = 25.0 # Max eye rotation upward without head tilt (6.PNG)
    eye_rotation_down_limit_deg: float = 30.0
    visual_field_up_limit_deg: float = 50.0
    visual_field_down_limit_deg: float = 70.0
    binocular_horiz_half_deg: float = 62.0
    symbol_recognition_half_deg: float = 30.0
    neufert_cone_front_deg: float = 110.0
    neufert_cone_mid_deg: float = 60.0
    neufert_cone_rear_deg: float = 30.0
    qsc_front_row_head_tilt_guidance_deg: float = 30.0  # Cinema-design guidance (NOT binding arena code)
    neutral_head_pitch_deg: float = 0.0
    eye_in_head_up_compensation_deg: float = 15.0
    eye_in_head_down_compensation_deg: float = 15.0
    comfortable_head_yaw_deg: float = 30.0
    max_head_yaw_deg: float = 45.0
    posture_model_note: str = (
        "Assumes upright neutral torso/neck (0 deg head pitch) with +/-15 deg comfortable "
        "eye-in-head compensation before vertical head tilt is accumulated; QSC 30 deg is a "
        "cinema guidance benchmark, not a binding arena regulation."
    )


@dataclass(frozen=True)
class FocusTargetSpec:
    """Single 3D focus point with explicit design vs gameplay role and source trace."""

    target_id: str
    label: str
    point: Point3D
    role: str  # "C_VALUE_DESIGN" | "GAMEPLAY_LOW" | "ELEVATED_TARGET" | "STAGE_REGION"
    source_or_assumption: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "label": self.label,
            "xyz_m": [round(self.point.x_m, 4), round(self.point.y_m, 4), round(self.point.z_m, 4)],
            "role": self.role,
            "source_or_assumption": self.source_or_assumption,
        }


@dataclass(frozen=True)
class TargetViewingMetrics:
    """Sightline geometry and visual/neck metrics from one seat eye to one focus target."""

    target_id: str
    role: str
    distance_3d_m: float
    horizontal_distance_m: float
    vertical_angle_deg: float  # + upward, - downward relative to horizontal eye level
    horizontal_yaw_deg: float  # signed yaw relative to seat forward vector
    exceeds_eye_rotation_up: bool
    exceeds_eye_rotation_down: bool
    required_head_tilt_up_deg: float
    required_head_tilt_down_deg: float
    required_head_yaw_deg: float
    exceeds_qsc_guidance: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "role": self.role,
            "distance_3d_m": round(self.distance_3d_m, 4),
            "horizontal_distance_m": round(self.horizontal_distance_m, 4),
            "vertical_angle_deg": round(self.vertical_angle_deg, 3),
            "horizontal_yaw_deg": round(self.horizontal_yaw_deg, 3),
            "exceeds_eye_rotation_up": self.exceeds_eye_rotation_up,
            "exceeds_eye_rotation_down": self.exceeds_eye_rotation_down,
            "required_head_tilt_up_deg": round(self.required_head_tilt_up_deg, 3),
            "required_head_tilt_down_deg": round(self.required_head_tilt_down_deg, 3),
            "required_head_yaw_deg": round(self.required_head_yaw_deg, 3),
            "exceeds_qsc_guidance": self.exceeds_qsc_guidance,
        }


@dataclass(frozen=True)
class SeatHumanVisionResult:
    """Complete per-seat vision, eye point, head-top, C-value, and angle record."""

    seat_id: str
    row_number: int
    tier_id: str
    zone: str
    finished_floor_z_m: float
    seat_position: Point3D
    eye_point: Point3D
    head_top_point: Point3D
    seat_forward_xy: Tuple[float, float]
    analytical_c_value_m: Optional[float]
    c_value_design_target_id: str
    apparent_horizontal_extent_deg: float
    neufert_zone_class: str  # "<=30 Optimal" | "<=60 Mid" | "<=110 Front/Max" | ">110 Exceeds Neufert Limit"
    max_upward_angle_deg: float
    max_downward_angle_deg: float
    max_abs_yaw_deg: float
    max_required_head_tilt_up_deg: float
    max_required_head_tilt_down_deg: float
    within_eye_rotation_limits: bool
    within_visual_field_limits: bool
    is_3d_primary_clear: Optional[bool]
    target_metrics: Tuple[TargetViewingMetrics, ...]

    def get_target(self, target_id: str) -> TargetViewingMetrics:
        for tm in self.target_metrics:
            if tm.target_id == target_id:
                return tm
        raise KeyError(f"Target '{target_id}' not found on seat '{self.seat_id}'.")

    def to_csv_dict(self) -> Dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "row": self.row_number,
            "tier_id": self.tier_id,
            "zone": self.zone,
            "floor_z_m": round(self.finished_floor_z_m, 4),
            "eye_x_m": round(self.eye_point.x_m, 4),
            "eye_y_m": round(self.eye_point.y_m, 4),
            "eye_z_m": round(self.eye_point.z_m, 4),
            "head_top_z_m": round(self.head_top_point.z_m, 4),
            "c_value_m": round(self.analytical_c_value_m, 4) if self.analytical_c_value_m is not None else "",
            "apparent_horiz_deg": round(self.apparent_horizontal_extent_deg, 2),
            "neufert_zone": self.neufert_zone_class,
            "max_up_deg": round(self.max_upward_angle_deg, 2),
            "max_down_deg": round(self.max_downward_angle_deg, 2),
            "max_abs_yaw_deg": round(self.max_abs_yaw_deg, 2),
            "req_head_tilt_up_deg": round(self.max_required_head_tilt_up_deg, 2),
            "req_head_tilt_down_deg": round(self.max_required_head_tilt_down_deg, 2),
            "within_eye_rotation": self.within_eye_rotation_limits,
            "within_visual_field": self.within_visual_field_limits,
            "clear_3d_primary": self.is_3d_primary_clear,
        }


@dataclass(frozen=True)
class FirstRowSeatComfortReport:
    """Detailed comfort verification for one representative first-row seat."""

    seat_id: str
    tier_id: str
    zone: str
    eye_point: Point3D
    nearest_low_target_id: str
    nearest_low_vertical_deg: float
    nearest_elevated_target_id: str
    nearest_elevated_vertical_deg: float
    apparent_horizontal_extent_deg: float
    max_abs_yaw_deg: float
    required_head_tilt_up_deg: float
    required_head_tilt_down_deg: float
    eye_rotation_ok: bool
    qsc_guidance_ok: bool
    comfort_approved: bool
    notes: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "tier_id": self.tier_id,
            "zone": self.zone,
            "eye_xyz_m": [round(self.eye_point.x_m, 4), round(self.eye_point.y_m, 4), round(self.eye_point.z_m, 4)],
            "nearest_low_target_id": self.nearest_low_target_id,
            "nearest_low_vertical_deg": round(self.nearest_low_vertical_deg, 3),
            "nearest_elevated_target_id": self.nearest_elevated_target_id,
            "nearest_elevated_vertical_deg": round(self.nearest_elevated_vertical_deg, 3),
            "apparent_horizontal_extent_deg": round(self.apparent_horizontal_extent_deg, 2),
            "max_abs_yaw_deg": round(self.max_abs_yaw_deg, 2),
            "required_head_tilt_up_deg": round(self.required_head_tilt_up_deg, 2),
            "required_head_tilt_down_deg": round(self.required_head_tilt_down_deg, 2),
            "eye_rotation_ok": self.eye_rotation_ok,
            "qsc_guidance_ok": self.qsc_guidance_ok,
            "comfort_approved": self.comfort_approved,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class FirstRowValidationReport:
    """Dedicated Section 6 first-row comfort report (distinct from C-value)."""

    scenario_name: str
    representative_seats: Tuple[FirstRowSeatComfortReport, ...]
    worst_upward_seat_id: str
    worst_upward_deg: float
    worst_downward_seat_id: str
    worst_downward_deg: float
    worst_horizontal_seat_id: str
    worst_horizontal_deg: float
    all_representative_approved: bool
    modification_recommendations: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_name": self.scenario_name,
            "worst_upward_seat_id": self.worst_upward_seat_id,
            "worst_upward_deg": round(self.worst_upward_deg, 3),
            "worst_downward_seat_id": self.worst_downward_seat_id,
            "worst_downward_deg": round(self.worst_downward_deg, 3),
            "worst_horizontal_seat_id": self.worst_horizontal_seat_id,
            "worst_horizontal_deg": round(self.worst_horizontal_deg, 3),
            "all_representative_approved": self.all_representative_approved,
            "modification_recommendations": list(self.modification_recommendations),
            "representative_seats": [r.to_dict() for r in self.representative_seats],
        }


@dataclass(frozen=True)
class ArenaHumanVisionReport:
    """Full arena human-vision, viewing-angle, and first-row comfort report."""

    plan_id: str
    scenario_name: str
    config: HumanVisionConfig
    focus_targets: Tuple[FocusTargetSpec, ...]
    extent_corners_xy: Tuple[Tuple[float, float], ...]
    seat_results: Tuple[SeatHumanVisionResult, ...]
    first_row_validation: FirstRowValidationReport
    summary_stats: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "summary_stats", MappingProxyType(dict(self.summary_stats)))

    def get_seat(self, seat_id: str) -> SeatHumanVisionResult:
        for s in self.seat_results:
            if s.seat_id == seat_id:
                return s
        raise KeyError(f"Seat '{seat_id}' not found.")

    def to_zone_summary(self) -> List[Dict[str, Any]]:
        grouped: Dict[Tuple[str, str], List[SeatHumanVisionResult]] = {}
        for sr in self.seat_results:
            grouped.setdefault((sr.tier_id, sr.zone), []).append(sr)
        rows: List[Dict[str, Any]] = []
        for (tid, zn), items in sorted(grouped.items()):
            c_vals = [x.analytical_c_value_m for x in items if x.analytical_c_value_m is not None]
            rows.append({
                "tier_id": tid,
                "zone": zn,
                "seat_count": len(items),
                "min_c_m": round(min(c_vals), 4) if c_vals else None,
                "mean_c_m": round(sum(c_vals) / len(c_vals), 4) if c_vals else None,
                "max_upward_deg": round(max(x.max_upward_angle_deg for x in items), 2),
                "max_downward_deg": round(max(x.max_downward_angle_deg for x in items), 2),
                "max_horiz_extent_deg": round(max(x.apparent_horizontal_extent_deg for x in items), 2),
                "min_horiz_extent_deg": round(min(x.apparent_horizontal_extent_deg for x in items), 2),
                "max_abs_yaw_deg": round(max(x.max_abs_yaw_deg for x in items), 2),
                "pct_within_eye_rotation": round(100.0 * sum(1 for x in items if x.within_eye_rotation_limits) / len(items), 1),
            })
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "scenario_name": self.scenario_name,
            "posture_model_note": self.config.posture_model_note,
            "focus_targets": [f.to_dict() for f in self.focus_targets],
            "summary_stats": dict(self.summary_stats),
            "zone_summary": self.to_zone_summary(),
            "first_row_validation": self.first_row_validation.to_dict(),
        }

    def to_markdown(self) -> str:
        st = self.summary_stats
        fr = self.first_row_validation
        lines = [
            f"# Human Vision & Viewing-Angle Report — {self.scenario_name}",
            "",
            f"- **Plan ID:** `{self.plan_id}`",
            f"- **Seats Evaluated:** `{len(self.seat_results)}`",
            f"- **Anthropometrics:** Seated eye height = `{self.config.seated_eye_height_m:.2f} m` above finished floor (no seat-height double-add); Head-top offset = `+{self.config.head_top_offset_m:.2f} m`",
            f"- **Max Upward / Downward Angles:** `+{st.get('max_upward_angle_deg', 0.0):.2f}°` / `-{st.get('max_downward_angle_deg', 0.0):.2f}°`",
            f"- **Apparent Horizontal Court/Stage Extent:** `{st.get('min_horiz_extent_deg', 0.0):.1f}°` to `{st.get('max_horiz_extent_deg', 0.0):.1f}°`",
            f"- **Within Eye-Rotation Bounds (+{self.config.eye_rotation_up_limit_deg}° / -{self.config.eye_rotation_down_limit_deg}°):** `{st.get('pct_within_eye_rotation', 0.0):.1f}%`",
            "",
            "## Focus Targets Evaluated",
            "",
            "| Target ID | Role | XYZ (m) | Source / Assumption |",
            "|---|---|---|---|",
        ]
        for fp in self.focus_targets:
            lines.append(
                f"| `{fp.target_id}` | {fp.role} | `({fp.point.x_m:.2f}, {fp.point.y_m:.2f}, {fp.point.z_m:.2f})` | {fp.source_or_assumption} |"
            )

        lines.extend([
            "",
            "## First-Row Comfort Validation (Independent of C-Value)",
            "",
            f"- **Worst Upward First-Row Seat:** `{fr.worst_upward_seat_id}` (`+{fr.worst_upward_deg:.2f}°`)",
            f"- **Worst Downward First-Row Seat:** `{fr.worst_downward_seat_id}` (`-{fr.worst_downward_deg:.2f}°`)",
            f"- **Worst Horizontal Apparent Angle:** `{fr.worst_horizontal_seat_id}` (`{fr.worst_horizontal_deg:.2f}°`)",
            f"- **All Representative Row-1 Seats Comfort-Approved:** `{fr.all_representative_approved}`",
            "",
            "| Seat ID | Zone | Low Target Vert | Elevated Target Vert | Horiz Extent | Max Yaw | Req Tilt Up | Eye Rot OK | QSC <=30d OK | Approved |",
            "|---|---|---:|---:|---:|---:|---:|---|---|---|",
        ])
        for r in fr.representative_seats:
            lines.append(
                f"| `{r.seat_id}` | {r.zone} | {r.nearest_low_vertical_deg:+.2f}° | {r.nearest_elevated_vertical_deg:+.2f}° | "
                f"{r.apparent_horizontal_extent_deg:.1f}° | {r.max_abs_yaw_deg:.1f}° | {r.required_head_tilt_up_deg:.2f}° | "
                f"{r.eye_rotation_ok} | {r.qsc_guidance_ok} | **{r.comfort_approved}** |"
            )
        lines.extend(["", f"> **Posture Assumption:** {self.config.posture_model_note}", ""])
        return "\n".join(lines)


def build_basketball_focus_targets(
    court_length_m: float = 28.0,
    court_width_m: float = 15.0,
    surface_z_m: float = 0.0,
    ring_height_m: float = 3.05,
    high_ball_z_m: float = 12.0,
) -> Tuple[Tuple[FocusTargetSpec, ...], Tuple[Tuple[float, float], ...]]:
    """Return FIBA 28x15m (+2m boundary) low, sideline, corner, & 3.05m basket ring targets."""
    hx = 0.5 * court_length_m
    hy = 0.5 * court_width_m
    ring_x = hx - 1.575  # FIBA Official Basketball Rules 2026: backboard/ring center 1.575 m from inner endline
    z_low = surface_z_m + 0.05
    z_ring = surface_z_m + ring_height_m

    targets = (
        FocusTargetSpec("FOCAL_CENTER_COURT", "Center Court Floor", Point3D(0.0, 0.0, z_low), "C_VALUE_DESIGN", "FIBA 28x15 m center court datum (0.05 m APS)"),
        FocusTargetSpec("FOCAL_SIDELINE_NORTH", "North Sideline Boundary", Point3D(0.0, hy, z_low), "GAMEPLAY_LOW", "FIBA Official Rules 2026: 15 m width boundary"),
        FocusTargetSpec("FOCAL_SIDELINE_SOUTH", "South Sideline Boundary", Point3D(0.0, -hy, z_low), "GAMEPLAY_LOW", "FIBA Official Rules 2026: 15 m width boundary"),
        FocusTargetSpec("FOCAL_ENDLINE_EAST", "East Baseline", Point3D(hx, 0.0, z_low), "GAMEPLAY_LOW", "FIBA Official Rules 2026: 28 m length baseline"),
        FocusTargetSpec("FOCAL_ENDLINE_WEST", "West Baseline", Point3D(-hx, 0.0, z_low), "GAMEPLAY_LOW", "FIBA Official Rules 2026: 28 m length baseline"),
        FocusTargetSpec("FOCAL_CORNER_NE", "NE Court Corner", Point3D(hx, hy, z_low), "GAMEPLAY_LOW", "FIBA court corner (distributed coverage)"),
        FocusTargetSpec("FOCAL_CORNER_SW", "SW Court Corner", Point3D(-hx, -hy, z_low), "GAMEPLAY_LOW", "FIBA court corner (distributed coverage)"),
        FocusTargetSpec("FOCAL_BASKET_EAST", "East FIBA Basket Ring", Point3D(ring_x, 0.0, z_ring), "ELEVATED_TARGET", "FIBA Official Basketball Rules 2026: ring 3.05 m above floor"),
        FocusTargetSpec("FOCAL_BASKET_WEST", "West FIBA Basket Ring", Point3D(-ring_x, 0.0, z_ring), "ELEVATED_TARGET", "FIBA Official Basketball Rules 2026: ring 3.05 m above floor"),
        FocusTargetSpec("FOCAL_HIGH_BALL", "Arena High-Ball Target", Point3D(0.0, 0.0, surface_z_m + high_ball_z_m), "ELEVATED_TARGET", "Arena overhead clearance trajectory benchmark (assumption)"),
    )
    court_corners = ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))
    return targets, court_corners


def build_concert_focus_targets(
    stage_front_x_m: float = -8.0,
    stage_depth_m: float = 12.0,
    stage_width_m: float = 20.0,
    stage_height_m: float = 1.20,
    performer_eye_height_m: float = 1.65,
    elevated_target_offset_m: float = 5.50,
) -> Tuple[Tuple[FocusTargetSpec, ...], Tuple[Tuple[float, float], ...]]:
    """Return multi-point concert targets (apron, center, L/R wings, performer eye, rig)."""
    sx0 = stage_front_x_m - stage_depth_m
    sx1 = stage_front_x_m
    cx = 0.5 * (sx0 + sx1)
    hy = 0.5 * stage_width_m
    z_fl = stage_height_m + 0.05

    targets = (
        FocusTargetSpec("FOCAL_STAGE_APRON", "Concert Stage Front Apron", Point3D(sx1, 0.0, z_fl), "C_VALUE_DESIGN", f"Stage height {stage_height_m:.2f} m scenario assumption (not universal)"),
        FocusTargetSpec("FOCAL_STAGE_CENTER", "Stage Center Floor", Point3D(cx, 0.0, z_fl), "STAGE_REGION", "Mid-stage floor surface"),
        FocusTargetSpec("FOCAL_STAGE_LEFT", "Stage Left Edge", Point3D(cx, hy * 0.85, z_fl), "STAGE_REGION", f"Configurable stage width {stage_width_m:.1f} m left proscenium edge"),
        FocusTargetSpec("FOCAL_STAGE_RIGHT", "Stage Right Edge", Point3D(cx, -hy * 0.85, z_fl), "STAGE_REGION", f"Configurable stage width {stage_width_m:.1f} m right proscenium edge"),
        FocusTargetSpec("FOCAL_PERFORMER_EYE", "Standing Performer Eye/Head", Point3D(sx1 - 2.0, 0.0, stage_height_m + performer_eye_height_m), "ELEVATED_TARGET", f"Assumed standing performer eye (+{performer_eye_height_m:.2f} m above stage)"),
        FocusTargetSpec("FOCAL_STAGE_HIGH", "Upper Rig / LED Backdrop", Point3D(cx, 0.0, stage_height_m + elevated_target_offset_m), "ELEVATED_TARGET", f"Assumed elevated visual/screen height (+{elevated_target_offset_m:.2f} m above stage)"),
    )
    # Apparent stage proscenium corners (front line + center performance envelope)
    stage_corners = ((sx1, -hy), (sx1, hy), (sx0, hy), (sx0, -hy))
    return targets, stage_corners


def compute_apparent_horizontal_extent_deg(
    eye_xy: Tuple[float, float],
    extent_corners_xy: Sequence[Tuple[float, float]],
) -> float:
    """Compute true angular extent (deg) subtended at eye_xy across extent_corners_xy."""
    if len(extent_corners_xy) < 2:
        return 0.0
    angles: List[float] = []
    sum_vx, sum_vy = 0.0, 0.0
    for cx, cy in extent_corners_xy:
        dx = cx - eye_xy[0]
        dy = cy - eye_xy[1]
        d = math.hypot(dx, dy)
        if d <= 1e-9:
            return 180.0
        sum_vx += dx / d
        sum_vy += dy / d
        angles.append(math.atan2(dy, dx))

    if math.hypot(sum_vx, sum_vy) <= 1e-9:
        return 180.0
    ref_ang = math.atan2(sum_vy, sum_vx)
    rel: List[float] = []
    for a in angles:
        da = (a - ref_ang + math.pi) % (2.0 * math.pi) - math.pi
        rel.append(da)
    return min(180.0, math.degrees(max(rel) - min(rel)))


def _classify_neufert_cone(horiz_deg: float, cfg: HumanVisionConfig) -> str:
    if horiz_deg <= cfg.neufert_cone_rear_deg + 1e-6:
        return "<=30 Optimal (Eye Only)"
    if horiz_deg <= cfg.neufert_cone_mid_deg + 1e-6:
        return "<=60 Mid (Slight Head)"
    if horiz_deg <= cfg.neufert_cone_front_deg + 1e-6:
        return "<=110 Front Limit"
    return ">110 Exceeds Neufert Limit"


def evaluate_seat_target_metrics(
    eye_pt: Point3D,
    seat_fwd_xy: Tuple[float, float],
    target: FocusTargetSpec,
    cfg: HumanVisionConfig,
) -> TargetViewingMetrics:
    """Pure closed-form calculation of vertical gaze, yaw, eye-rotation & head-tilt."""
    dx = target.point.x_m - eye_pt.x_m
    dy = target.point.y_m - eye_pt.y_m
    dz = target.point.z_m - eye_pt.z_m
    horiz_d = math.hypot(dx, dy)
    dist_3d = math.sqrt(dx * dx + dy * dy + dz * dz)
    vert_deg = math.degrees(math.atan2(dz, max(1e-9, horiz_d)))

    fx, fy = seat_fwd_xy
    fn = math.hypot(fx, fy)
    fx, fy = (fx / fn, fy / fn) if fn > 1e-9 else (0.0, -1.0)
    if horiz_d > 1e-9:
        ux, uy = dx / horiz_d, dy / horiz_d
        cross_z = fx * uy - fy * ux
        dot_xy = max(-1.0, min(1.0, fx * ux + fy * uy))
        yaw_deg = math.degrees(math.atan2(cross_z, dot_xy))
    else:
        yaw_deg = 0.0

    ex_up = vert_deg > cfg.eye_rotation_up_limit_deg + 1e-6
    ex_dn = (-vert_deg) > cfg.eye_rotation_down_limit_deg + 1e-6
    tilt_up = max(0.0, vert_deg - cfg.eye_in_head_up_compensation_deg)
    tilt_dn = max(0.0, (-vert_deg) - cfg.eye_in_head_down_compensation_deg)
    req_yaw = max(0.0, abs(yaw_deg) - 15.0)
    ex_qsc = vert_deg > cfg.qsc_front_row_head_tilt_guidance_deg + 1e-6

    return TargetViewingMetrics(
        target_id=target.target_id,
        role=target.role,
        distance_3d_m=dist_3d,
        horizontal_distance_m=horiz_d,
        vertical_angle_deg=vert_deg,
        horizontal_yaw_deg=yaw_deg,
        exceeds_eye_rotation_up=ex_up,
        exceeds_eye_rotation_down=ex_dn,
        required_head_tilt_up_deg=tilt_up,
        required_head_tilt_down_deg=tilt_dn,
        required_head_yaw_deg=req_yaw,
        exceeds_qsc_guidance=ex_qsc,
    )


def evaluate_arena_human_vision(
    scene: SightlineScenePlan,
    focus_targets: Sequence[FocusTargetSpec],
    extent_corners_xy: Sequence[Tuple[float, float]],
    *,
    scenario_name: str = "",
    vision_config: Optional[HumanVisionConfig] = None,
    visibility_report: Optional[SceneVisibilityReport] = None,
) -> ArenaHumanVisionReport:
    """Evaluate per-seat human vision, viewing angles & dedicated first-row comfort."""
    if not scene.seats:
        raise ValueError("Cannot evaluate human vision on an empty scene.")
    if not focus_targets:
        raise ValueError("evaluate_arena_human_vision requires at least one FocusTargetSpec.")

    cfg = vision_config if vision_config is not None else HumanVisionConfig()
    vis_map = {s.seat_id: s.is_primary_clear for s in visibility_report.seat_summaries} if visibility_report else {}
    design_fp_id = next((t.target_id for t in focus_targets if t.role == "C_VALUE_DESIGN"), focus_targets[0].target_id)

    seat_results: List[SeatHumanVisionResult] = []
    for s in scene.seats:
        # Derive finished floor elevation directly without double-adding seat pan height
        floor_z = float(s.metadata.get("finished_floor_z_m", s.seat_bbox.min_pt.z_m))
        eye_h = float(s.metadata.get("eye_height_m", cfg.seated_eye_height_m))
        head_off = float(s.metadata.get("head_top_offset_m", cfg.head_top_offset_m))

        # Recompute canonical eye & head-top Z consistently from finished floor datum
        eye_pt = Point3D(s.eye_point.x_m, s.eye_point.y_m, floor_z + eye_h)
        head_top_pt = Point3D(eye_pt.x_m, eye_pt.y_m, eye_pt.z_m + head_off)
        fwd_xy = (
            (-s.frame.y_axis.dx_m, -s.frame.y_axis.dy_m)
            if s.frame is not None
            else (0.0, -1.0)
        )

        tm_list = tuple(evaluate_seat_target_metrics(eye_pt, fwd_xy, tgt, cfg) for tgt in focus_targets)
        horiz_ext = compute_apparent_horizontal_extent_deg((eye_pt.x_m, eye_pt.y_m), extent_corners_xy)
        n_cls = _classify_neufert_cone(horiz_ext, cfg)

        max_up = max(0.0, max(tm.vertical_angle_deg for tm in tm_list))
        max_dn = max(0.0, max(-tm.vertical_angle_deg for tm in tm_list))
        max_yaw = max(abs(tm.horizontal_yaw_deg) for tm in tm_list)
        max_tilt_up = max(tm.required_head_tilt_up_deg for tm in tm_list)
        max_tilt_dn = max(tm.required_head_tilt_down_deg for tm in tm_list)

        eye_rot_ok = (max_up <= cfg.eye_rotation_up_limit_deg + 1e-6) and (max_dn <= cfg.eye_rotation_down_limit_deg + 1e-6)
        vf_ok = (max_up <= cfg.visual_field_up_limit_deg + 1e-6) and (max_dn <= cfg.visual_field_down_limit_deg + 1e-6) and (max_yaw <= cfg.binocular_horiz_half_deg + 1e-6)

        seat_results.append(
            SeatHumanVisionResult(
                seat_id=s.seat_id,
                row_number=s.row_number,
                tier_id=s.tier_id,
                zone=str(s.metadata.get("zone", s.bay_side)),
                finished_floor_z_m=floor_z,
                seat_position=s.seat_center,
                eye_point=eye_pt,
                head_top_point=head_top_pt,
                seat_forward_xy=fwd_xy,
                analytical_c_value_m=s.analytical_c_prev_row_m,
                c_value_design_target_id=design_fp_id,
                apparent_horizontal_extent_deg=horiz_ext,
                neufert_zone_class=n_cls,
                max_upward_angle_deg=max_up,
                max_downward_angle_deg=max_dn,
                max_abs_yaw_deg=max_yaw,
                max_required_head_tilt_up_deg=max_tilt_up,
                max_required_head_tilt_down_deg=max_tilt_dn,
                within_eye_rotation_limits=eye_rot_ok,
                within_visual_field_limits=vf_ok,
                is_3d_primary_clear=vis_map.get(s.seat_id),
                target_metrics=tm_list,
            )
        )

    # Dedicated Section 6 First-Row Comfort Validation (independent of C-value!)
    row1_by_zone: Dict[Tuple[str, str], List[SeatHumanVisionResult]] = {}
    for sr in seat_results:
        if sr.row_number == 1:
            row1_by_zone.setdefault((sr.tier_id, sr.zone), []).append(sr)

    low_ids = {t.target_id for t in focus_targets if t.role != "ELEVATED_TARGET"}
    elev_ids = {t.target_id for t in focus_targets if t.role == "ELEVATED_TARGET"} or low_ids

    rep_reports: List[FirstRowSeatComfortReport] = []
    for (tid, zn), r1_list in sorted(row1_by_zone.items()):
        sr = r1_list[len(r1_list) // 2]
        low_tms = [tm for tm in sr.target_metrics if tm.target_id in low_ids] or list(sr.target_metrics)
        elev_tms = [tm for tm in sr.target_metrics if tm.target_id in elev_ids] or list(sr.target_metrics)
        near_low = min(low_tms, key=lambda t: t.horizontal_distance_m)
        near_elev = min(elev_tms, key=lambda t: t.horizontal_distance_m)

        # Tier 1 first row specifically checks front comfort (upward, yaw, horiz <= 110 deg)
        eye_ok = sr.within_eye_rotation_limits and (sr.max_abs_yaw_deg <= cfg.max_head_yaw_deg + 1e-6)
        qsc_ok = sr.max_upward_angle_deg <= cfg.qsc_front_row_head_tilt_guidance_deg + 1e-6
        horiz_ok = (sr.apparent_horizontal_extent_deg <= cfg.neufert_cone_front_deg + 1e-6) or (sr.tier_id != "TIER_01")
        approved = bool(eye_ok and qsc_ok and horiz_ok)

        note_parts: List[str] = []
        if not qsc_ok:
            note_parts.append(f"Upward gaze {sr.max_upward_angle_deg:.1f} deg > QSC {cfg.qsc_front_row_head_tilt_guidance_deg:.0f} deg guidance")
        if not sr.within_eye_rotation_limits:
            note_parts.append("Exceeds eye rotation limit (+25/-30 deg)")
        if sr.max_abs_yaw_deg > cfg.max_head_yaw_deg + 1e-6:
            note_parts.append(f"Head yaw {sr.max_abs_yaw_deg:.1f} deg > {cfg.max_head_yaw_deg:.0f} deg limit")
        if not horiz_ok:
            note_parts.append(f"Apparent court/stage angle {sr.apparent_horizontal_extent_deg:.1f} deg > Neufert 110 deg limit")
        if not note_parts:
            note_parts.append("Comfortable posture wrt low & elevated targets")

        rep_reports.append(
            FirstRowSeatComfortReport(
                seat_id=sr.seat_id,
                tier_id=tid,
                zone=zn,
                eye_point=sr.eye_point,
                nearest_low_target_id=near_low.target_id,
                nearest_low_vertical_deg=near_low.vertical_angle_deg,
                nearest_elevated_target_id=near_elev.target_id,
                nearest_elevated_vertical_deg=near_elev.vertical_angle_deg,
                apparent_horizontal_extent_deg=sr.apparent_horizontal_extent_deg,
                max_abs_yaw_deg=sr.max_abs_yaw_deg,
                required_head_tilt_up_deg=sr.max_required_head_tilt_up_deg,
                required_head_tilt_down_deg=sr.max_required_head_tilt_down_deg,
                eye_rotation_ok=sr.within_eye_rotation_limits,
                qsc_guidance_ok=qsc_ok,
                comfort_approved=approved,
                notes="; ".join(note_parts),
            )
        )

    all_r1 = [sr for sr in seat_results if sr.row_number == 1] or seat_results
    worst_up = max(all_r1, key=lambda x: x.max_upward_angle_deg)
    worst_dn = max(all_r1, key=lambda x: x.max_downward_angle_deg)
    worst_hz = max(all_r1, key=lambda x: x.apparent_horizontal_extent_deg)

    recs: List[str] = []
    if worst_up.max_upward_angle_deg > cfg.qsc_front_row_head_tilt_guidance_deg:
        recs.append(
            f"Increase first-row setback or lower stage/high target: {worst_up.seat_id} sees +{worst_up.max_upward_angle_deg:.1f} deg upward (> QSC 30 deg)."
        )
    if worst_hz.apparent_horizontal_extent_deg > cfg.neufert_cone_front_deg:
        recs.append(
            f"Row-1 court/stage setback tight at {worst_hz.seat_id} (apparent cone {worst_hz.apparent_horizontal_extent_deg:.1f} deg > 110 deg Neufert front limit)."
        )
    if not recs:
        recs.append("First-row setback, stage/floor datum, and target elevations satisfy configured comfort & eye-rotation criteria.")

    fr_report = FirstRowValidationReport(
        scenario_name=scenario_name or scene.plan_id,
        representative_seats=tuple(rep_reports),
        worst_upward_seat_id=worst_up.seat_id,
        worst_upward_deg=worst_up.max_upward_angle_deg,
        worst_downward_seat_id=worst_dn.seat_id,
        worst_downward_deg=worst_dn.max_downward_angle_deg,
        worst_horizontal_seat_id=worst_hz.seat_id,
        worst_horizontal_deg=worst_hz.apparent_horizontal_extent_deg,
        all_representative_approved=all(r.comfort_approved for r in rep_reports),
        modification_recommendations=tuple(recs),
    )

    stats = {
        "total_seats": len(seat_results),
        "max_upward_angle_deg": round(max(s.max_upward_angle_deg for s in seat_results), 3),
        "max_downward_angle_deg": round(max(s.max_downward_angle_deg for s in seat_results), 3),
        "min_horiz_extent_deg": round(min(s.apparent_horizontal_extent_deg for s in seat_results), 2),
        "max_horiz_extent_deg": round(max(s.apparent_horizontal_extent_deg for s in seat_results), 2),
        "max_abs_yaw_deg": round(max(s.max_abs_yaw_deg for s in seat_results), 2),
        "pct_within_eye_rotation": round(100.0 * sum(1 for s in seat_results if s.within_eye_rotation_limits) / len(seat_results), 2),
        "pct_within_visual_field": round(100.0 * sum(1 for s in seat_results if s.within_visual_field_limits) / len(seat_results), 2),
    }

    return ArenaHumanVisionReport(
        plan_id=scene.plan_id,
        scenario_name=scenario_name or scene.plan_id,
        config=cfg,
        focus_targets=tuple(focus_targets),
        extent_corners_xy=tuple(extent_corners_xy),
        seat_results=tuple(seat_results),
        first_row_validation=fr_report,
        summary_stats=stats,
    )
