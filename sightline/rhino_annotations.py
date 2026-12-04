"""Native Rhino 9 Visual Sightline Dimensions & Ray Annotation System (Phase 2B).

Builds persistent, editable RhinoCommon annotation entities (LinearDimension,
AngularDimension, TextEntity, TextDot, curves, arcs, points, NamedViews) organized
under the 4-root / 22-child layer hierarchy (ANALYSIS, DIMENSIONS, ANGLES, ANNOTATIONS).

All geometric values, angles, clearances, and callouts are derived strictly from existing
Phase 1/2 engine outputs (SightlineScenePlan, SceneVisibilityReport, ArenaHumanVisionReport).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from rhino_client import RhinoClient
from sightline.geometry_models import Point3D, SeatInstance, SightlineScenePlan
from sightline.human_vision import ArenaHumanVisionReport, FocusTargetSpec, SeatHumanVisionResult
from sightline.ray_models import SceneVisibilityReport, SeatRayVisibilityResult
from sightline.rhino_sync import _exec_static_runner

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# Organized Layer Hierarchy & Consistent Semantic Color Legend
# ---------------------------------------------------------------------------

ANNOTATION_LAYERS: Tuple[Tuple[str, Tuple[int, int, int, int], str], ...] = (
    # ANALYSIS (Points, Rays & Obstructions)
    ("ANALYSIS::EYE_POINTS", (37, 99, 235, 255), "Audience seated/wheelchair eye points (Z_floor + 1.12m / 1.20m)"),
    ("ANALYSIS::HEAD_TOP_POINTS", (234, 88, 12, 255), "Spectator head-top crown points (Z_eye + head_top_offset)"),
    ("ANALYSIS::FOCUS_POINTS", (220, 38, 38, 255), "Arrival Points of Sight (APS) & elevated/boundary focus targets"),
    ("ANALYSIS::CLEAR_RAYS", (22, 163, 74, 255), "Unobstructed 3D sightline rays from eye to focus point"),
    ("ANALYSIS::BLOCKED_RAYS", (220, 38, 38, 255), "Obstructed 3D sightline rays (hit head/balcony/vomitory/stage)"),
    ("ANALYSIS::OBSTRUCTION_MARKERS", (219, 39, 119, 255), "Exact 3D ray-obstacle intersection crosshairs & hit markers"),
    # DIMENSIONS (Native LinearDimension Entities)
    ("DIMENSIONS::D1_FIRST_ROW_DISTANCE", (30, 64, 175, 255), "Horizontal distance from first row / eye to governing boundary or target"),
    ("DIMENSIONS::ROW_TREAD", (71, 85, 105, 255), "Horizontal row-to-row tread pitch d/T (m)"),
    ("DIMENSIONS::RISER_HEIGHT", (180, 83, 9, 255), "Vertical floor elevation step height y/R between consecutive rows (m)"),
    ("DIMENSIONS::EYE_HEIGHT", (2, 132, 199, 255), "Spectator anthropometric eye height above finished row floor (m)"),
    ("DIMENSIONS::HEAD_HEIGHT", (217, 119, 6, 255), "Spectator head-top crown elevation above finished row floor (m)"),
    ("DIMENSIONS::HEAD_CLEARANCE", (124, 58, 237, 255), "Vertical clearance above front spectator head crown (m)"),
    ("DIMENSIONS::C_VALUE", (13, 148, 136, 255), "Sightline C-value: ray elevation minus front spectator eye elevation (m)"),
    # ANGLES (Native AngularDimension Entities & Arcs)
    ("ANGLES::HORIZONTAL_VIEW_ANGLES", (109, 40, 217, 255), "Horizontal viewing yaw angle & apparent subtended court/stage cone (deg)"),
    ("ANGLES::VERTICAL_VIEW_ANGLES", (21, 128, 61, 255), "Vertical sightline elevation/depression angle from horizontal (deg)"),
    ("ANGLES::HEAD_TILT", (225, 29, 72, 255), "Required neck pitch tilt beyond +/-15 deg static eye comfort cone (deg)"),
    ("ANGLES::SECTOR_SWEEP", (67, 56, 202, 255), "Radial architectural bay/sector sweep angle around arena center (deg)"),
    ("ANGLES::SEAT_ORIENTATION", (8, 145, 178, 255), "Inward seat-forward facing azimuth vector relative to arena +X axis (deg)"),
    # ANNOTATIONS (TextEntity, TextDot & Legends)
    ("ANNOTATIONS::SEAT_IDS", (15, 23, 42, 255), "Compact TextDot identifiers for selected representative seats"),
    ("ANNOTATIONS::FOCAL_LABELS", (153, 27, 27, 255), "Compact TextDot labels for APS, basket rings, performer & stage targets"),
    ("ANNOTATIONS::CALCULATION_LABELS", (30, 41, 59, 255), "Detailed native TextEntity analytical callouts and formulas"),
    ("ANNOTATIONS::LEGENDS", (15, 23, 42, 255), "Persistent key table mapping colors, layers and quantities in model space"),
)

_LAYER_COLOR_MAP: Dict[str, Tuple[int, int, int, int]] = {p: c for p, c, _ in ANNOTATION_LAYERS}

DEFAULT_DIMSTYLES: Dict[str, Dict[str, Any]] = {
    "Arena_Section_Detail": {
        "text_height": 0.14,
        "arrow_length": 0.11,
        "ext_offset": 0.04,
        "ext_extension": 0.06,
        "text_gap": 0.035,
        "length_resolution": 3,
        "angle_resolution": 1,
    },
    "Arena_Plan_Overview": {
        "text_height": 0.42,
        "arrow_length": 0.34,
        "ext_offset": 0.12,
        "ext_extension": 0.18,
        "text_gap": 0.10,
        "length_resolution": 2,
        "angle_resolution": 1,
    },
}


def _stable_hash(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _normalize(v: Tuple[float, float, float]) -> Tuple[float, float, float]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n <= 1e-12:
        return (1.0, 0.0, 0.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _r3(p: Point3D) -> Tuple[float, float, float]:
    return (round(p.x_m, 6), round(p.y_m, 6), round(p.z_m, 6))


def _section_plane_basis(eye_pt: Point3D, focus_pt: Point3D) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """Return right-handed vertical section plane axes (u_horiz, world_z) facing the side viewer."""
    dx = focus_pt.x_m - eye_pt.x_m
    dy = focus_pt.y_m - eye_pt.y_m
    d = math.hypot(dx, dy)
    if d <= 1e-6:
        ux, uy = -1.0, 0.0
    else:
        ux, uy = dx / d, dy / d
    return ((ux, uy, 0.0), (0.0, 0.0, 1.0))


def _coplanar_angular_item(
    *,
    element_id: str,
    layer: str,
    apex: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    p2: Tuple[float, float, float],
    radius: float,
    prefix: str,
    suffix: str = "",
    dimstyle: str = "Arena_Section_Detail",
    seat_id: str = "",
    focus_id: str = "",
    expected_deg: Optional[float] = None,
) -> Dict[str, Any]:
    """Construct an AngularDimension payload with an exact coplanar basis through (apex, p1, p2)."""
    v1 = (p1[0] - apex[0], p1[1] - apex[1], p1[2] - apex[2])
    v2 = (p2[0] - apex[0], p2[1] - apex[1], p2[2] - apex[2])
    u1 = _normalize(v1)
    u2 = _normalize(v2)
    w = _cross(u1, u2)
    wn = math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
    if wn <= 1e-6:
        # Degenerate zero angle fallback: pick orthogonal vertical or Z normal
        if abs(u1[2]) < 0.9:
            w = _normalize(_cross(u1, (0.0, 0.0, 1.0)))
        else:
            w = (0.0, 1.0, 0.0)
    else:
        w = (w[0] / wn, w[1] / wn, w[2] / wn)
    v_y = _normalize(_cross(w, u1))
    bis = _normalize((u1[0] + u2[0], u1[1] + u2[1], u1[2] + u2[2]))
    arc_pt = (
        round(apex[0] + radius * bis[0], 6),
        round(apex[1] + radius * bis[1], 6),
        round(apex[2] + radius * bis[2], 6),
    )
    dot12 = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1] + u1[2] * u2[2]))
    calc_deg = round(math.degrees(math.acos(dot12)), 4)

    body = {
        "element_id": element_id,
        "kind": "angular_dimension",
        "layer": layer,
        "dimstyle": dimstyle,
        "plane_origin": [round(x, 6) for x in apex],
        "plane_x": [round(x, 6) for x in u1],
        "plane_y": [round(x, 6) for x in v_y],
        "apex": [round(x, 6) for x in apex],
        "p1": [round(x, 6) for x in p1],
        "p2": [round(x, 6) for x in p2],
        "arc_pt": list(arc_pt),
        "prefix": prefix,
        "suffix": suffix,
        "seat_id": seat_id,
        "focus_id": focus_id,
        "color_rgba": list(_LAYER_COLOR_MAP.get(layer, (109, 40, 217, 255))),
        "expected_value_deg": expected_deg if expected_deg is not None else calc_deg,
    }
    body["hash"] = _stable_hash(body)
    return body


def _linear_dim_item(
    *,
    element_id: str,
    layer: str,
    plane_origin: Tuple[float, float, float],
    plane_x: Tuple[float, float, float],
    plane_y: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    p2: Tuple[float, float, float],
    dimline_pt: Tuple[float, float, float],
    prefix: str,
    suffix: str = " m",
    dimstyle: str = "Arena_Section_Detail",
    seat_id: str = "",
    focus_id: str = "",
) -> Dict[str, Any]:
    dist = math.sqrt((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2 + (p2[2] - p1[2]) ** 2)
    # Orient plane X strictly along p1->p2 so RhinoCommon LinearDimension.Create measures exact true 3D distance
    dir_x = _normalize((p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]))
    mid = (0.5 * (p1[0] + p2[0]), 0.5 * (p1[1] + p2[1]), 0.5 * (p1[2] + p2[2]))
    off = (dimline_pt[0] - mid[0], dimline_pt[1] - mid[1], dimline_pt[2] - mid[2])
    dot_ox = off[0] * dir_x[0] + off[1] * dir_x[1] + off[2] * dir_x[2]
    perp = (off[0] - dot_ox * dir_x[0], off[1] - dot_ox * dir_x[1], off[2] - dot_ox * dir_x[2])
    if math.sqrt(perp[0] ** 2 + perp[1] ** 2 + perp[2] ** 2) > 1e-6:
        dir_y = _normalize(perp)
    else:
        dot_yx = plane_y[0] * dir_x[0] + plane_y[1] * dir_x[1] + plane_y[2] * dir_x[2]
        py_ort = (plane_y[0] - dot_yx * dir_x[0], plane_y[1] - dot_yx * dir_x[1], plane_y[2] - dot_yx * dir_x[2])
        if math.sqrt(py_ort[0] ** 2 + py_ort[1] ** 2 + py_ort[2] ** 2) > 1e-6:
            dir_y = _normalize(py_ort)
        else:
            dir_y = _normalize(_cross((0.0, 1.0, 0.0) if abs(dir_x[1]) < 0.9 else (1.0, 0.0, 0.0), dir_x))
    body = {
        "element_id": element_id,
        "kind": "linear_dimension",
        "layer": layer,
        "dimstyle": dimstyle,
        "plane_origin": [round(x, 6) for x in p1],
        "plane_x": [round(x, 6) for x in dir_x],
        "plane_y": [round(x, 6) for x in dir_y],
        "p1": [round(x, 6) for x in p1],
        "p2": [round(x, 6) for x in p2],
        "dimline_pt": [round(x, 6) for x in dimline_pt],
        "prefix": prefix,
        "suffix": suffix,
        "seat_id": seat_id,
        "focus_id": focus_id,
        "color_rgba": list(_LAYER_COLOR_MAP.get(layer, (30, 64, 175, 255))),
        "expected_value_m": round(dist, 6),
    }
    body["hash"] = _stable_hash(body)
    return body


def _make_item(kind: str, element_id: str, layer: str, **kwargs: Any) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "element_id": element_id,
        "kind": kind,
        "layer": layer,
        "color_rgba": list(_LAYER_COLOR_MAP.get(layer, (80, 80, 80, 255))),
        **kwargs,
    }
    body["hash"] = _stable_hash(body)
    return body


# ---------------------------------------------------------------------------
# Structured Section, Callout & Full Plan Dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SeatCalloutRecord:
    """Complete verified technical callout for a selected spectator seat."""

    seat_id: str
    tier_id: str
    zone: str
    row_number: int
    seat_xyz_m: Tuple[float, float, float]
    eye_elevation_m: float
    head_top_elevation_m: float
    focus_point_id: str
    focus_elevation_m: float
    horizontal_distance_m: float
    vertical_viewing_angle_deg: float
    horizontal_viewing_angle_deg: float
    apparent_subtended_angle_deg: float
    seat_orientation_deg: float
    analytical_c_value_m: Optional[float]
    head_clearance_m: Optional[float]
    is_line_of_sight_clear: bool
    obstruction_type: str
    comfort_status: str
    required_head_tilt_deg: float

    def to_label_text(self) -> str:
        c_str = f"{self.analytical_c_value_m * 1000.0:.1f} mm" if self.analytical_c_value_m is not None else "Row 1 (N/A)"
        hc_str = f"{self.head_clearance_m * 1000.0:+.1f} mm" if self.head_clearance_m is not None else "N/A"
        return (
            f"SEAT {self.seat_id} ({self.tier_id} | {self.zone} | Row {self.row_number})\n"
            f"Coord=({self.seat_xyz_m[0]:.2f}, {self.seat_xyz_m[1]:.2f}, {self.seat_xyz_m[2]:.2f})m | "
            f"EyeZ={self.eye_elevation_m:.3f}m | HeadTopZ={self.head_top_elevation_m:.3f}m\n"
            f"Focus={self.focus_point_id} (Z={self.focus_elevation_m:.2f}m) | D_h={self.horizontal_distance_m:.2f}m\n"
            f"Vert={self.vertical_viewing_angle_deg:+.2f}deg | HorizYaw={self.horizontal_viewing_angle_deg:.1f}deg | "
            f"Subtended={self.apparent_subtended_angle_deg:.1f}deg\n"
            f"C-val={c_str} | HeadClr={hc_str} | ReqTilt={self.required_head_tilt_deg:.2f}deg\n"
            f"3D LOS={self.is_line_of_sight_clear} ({self.obstruction_type}) | Comfort={self.comfort_status}"
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "tier_id": self.tier_id,
            "zone": self.zone,
            "row_number": self.row_number,
            "seat_xyz_m": [round(x, 4) for x in self.seat_xyz_m],
            "eye_elevation_m": round(self.eye_elevation_m, 4),
            "head_top_elevation_m": round(self.head_top_elevation_m, 4),
            "focus_point_id": self.focus_point_id,
            "focus_elevation_m": round(self.focus_elevation_m, 4),
            "horizontal_distance_m": round(self.horizontal_distance_m, 4),
            "vertical_viewing_angle_deg": round(self.vertical_viewing_angle_deg, 3),
            "horizontal_viewing_angle_deg": round(self.horizontal_viewing_angle_deg, 3),
            "apparent_subtended_angle_deg": round(self.apparent_subtended_angle_deg, 3),
            "seat_orientation_deg": round(self.seat_orientation_deg, 3),
            "analytical_c_value_m": round(self.analytical_c_value_m, 5) if self.analytical_c_value_m is not None else None,
            "head_clearance_m": round(self.head_clearance_m, 5) if self.head_clearance_m is not None else None,
            "is_line_of_sight_clear": self.is_line_of_sight_clear,
            "obstruction_type": self.obstruction_type,
            "comfort_status": self.comfort_status,
            "required_head_tilt_deg": round(self.required_head_tilt_deg, 3),
        }


@dataclass(frozen=True)
class AnnotatedSectionRequest:
    """Target specification for one dedicated vertical sightline section."""

    section_id: str
    title: str
    seat_id: str
    focus_target_id: str
    include_head_tilt: bool = True


@dataclass(frozen=True)
class NamedViewSpec:
    """Coordinated Rhino 9 camera view persisted as a NamedView."""

    name: str
    cam_xyz: Tuple[float, float, float]
    tgt_xyz: Tuple[float, float, float]
    parallel: bool = False
    lens_mm: float = 28.0
    ortho_half_w: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "cam_xyz": [round(x, 4) for x in self.cam_xyz],
            "tgt_xyz": [round(x, 4) for x in self.tgt_xyz],
            "parallel": self.parallel,
            "lens_mm": self.lens_mm,
            "ortho_half_w": self.ortho_half_w,
        }


@dataclass(frozen=True)
class ArenaAnnotationPlan:
    """Complete serializable Rhino annotation payload bound to exact engine results."""

    plan_id: str
    scenario_type: str
    items: Tuple[Dict[str, Any], ...]
    callouts: Tuple[SeatCalloutRecord, ...]
    named_views: Tuple[NamedViewSpec, ...]
    section_metadata: Tuple[Dict[str, Any], ...] = ()
    expected_linear_dims: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))
    expected_angular_dims: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))

    def to_manifest_dict(self, *, clear_existing: bool = False) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "scenario_type": self.scenario_type,
            "clear_existing": clear_existing,
            "layers": [
                {"path": path, "color_rgba": list(col), "description": desc}
                for path, col, desc in ANNOTATION_LAYERS
            ],
            "dimstyles": DEFAULT_DIMSTYLES,
            "items": list(self.items),
            "named_views": [nv.to_dict() for nv in self.named_views],
        }


# ---------------------------------------------------------------------------
# Engine Lookups & Angle Disambiguation Helpers
# ---------------------------------------------------------------------------

def _seat_az_deg(fwd_xy: Tuple[float, float]) -> float:
    ang = math.degrees(math.atan2(fwd_xy[1], fwd_xy[0]))
    return ang if ang >= 0.0 else (ang + 360.0)


def _find_front_spectator(
    scene: SightlineScenePlan,
    seat: SeatInstance,
    focus_pt: Point3D,
) -> Optional[SeatInstance]:
    """Find the actual spectator immediately in front of `seat` along the eye->focus corridor."""
    if seat.row_number <= 1:
        return None
    same_tier_ahead = [
        s for s in scene.seats
        if s.tier_id == seat.tier_id and s.row_number == seat.row_number - 1
    ]
    if not same_tier_ahead:
        return None
    # Pick front spectator closest to the sightline segment from eye -> focus (projected into XY)
    ex, ey = seat.eye_point.x_m, seat.eye_point.y_m
    fx, fy = focus_pt.x_m, focus_pt.y_m
    dx, dy = fx - ex, fy - ey
    seg_len2 = max(1e-9, dx * dx + dy * dy)

    def _ray_corridor_score(cand: SeatInstance) -> float:
        px, py = cand.eye_point.x_m - ex, cand.eye_point.y_m - ey
        t = max(0.0, min(1.0, (px * dx + py * dy) / seg_len2))
        proj_x = ex + t * dx
        proj_y = ey + t * dy
        perp_d = math.hypot(cand.eye_point.x_m - proj_x, cand.eye_point.y_m - proj_y)
        same_bay_bonus = 0.0 if cand.bay_index == seat.bay_index else 0.50
        return perp_d + same_bay_bonus

    return min(same_tier_ahead, key=_ray_corridor_score)


def _subtended_extremal_points(
    eye_xy: Tuple[float, float],
    corners_xy: Sequence[Tuple[float, float]],
) -> Tuple[Tuple[float, float], Tuple[float, float], float]:
    """Return exact extremal CW & CCW court/stage boundary points and subtended span (deg)."""
    angles: List[Tuple[float, Tuple[float, float]]] = []
    for cx, cy in corners_xy:
        ang = math.atan2(cy - eye_xy[1], cx - eye_xy[0])
        angles.append((ang, (cx, cy)))
    if len(angles) < 2:
        return ((0.0, 0.0), (1.0, 0.0), 0.0)
    ang_vals = sorted(a[0] for a in angles)
    gaps = [ang_vals[i + 1] - ang_vals[i] for i in range(len(ang_vals) - 1)]
    gaps.append((2.0 * math.pi - ang_vals[-1]) + ang_vals[0])
    max_gap_idx = max(range(len(gaps)), key=lambda i: gaps[i])
    min_ang = ang_vals[(max_gap_idx + 1) % len(ang_vals)]
    max_ang = ang_vals[max_gap_idx]
    span_deg = math.degrees(2.0 * math.pi - gaps[max_gap_idx])

    def _pt_near(target_a: float) -> Tuple[float, float]:
        return min(angles, key=lambda pair: abs(math.atan2(math.sin(pair[0] - target_a), math.cos(pair[0] - target_a))))[1]

    return (_pt_near(min_ang), _pt_near(max_ang), span_deg)


def build_seat_callout(
    scene: SightlineScenePlan,
    vis_rep: SceneVisibilityReport,
    hv_rep: ArenaHumanVisionReport,
    seat_id: str,
    focus_target_id: str,
) -> SeatCalloutRecord:
    """Build verified SeatCalloutRecord combining 3D BVH visibility + human vision results."""
    seat_map = {s.seat_id: s for s in scene.seats}
    hv_map = {s.seat_id: s for s in hv_rep.seat_results}
    vis_rays = {(r.seat_id, r.focal_point_id): r for r in vis_rep.ray_results}
    focus_map = {t.target_id: t for t in hv_rep.focus_targets}

    seat = seat_map[seat_id]
    hv = hv_map[seat_id]
    ft = focus_map.get(focus_target_id) or hv_rep.focus_targets[0]
    tm = hv.get_target(ft.target_id)
    v_ray = vis_rays.get((seat_id, ft.target_id)) or next(
        (r for r in vis_rep.ray_results if r.seat_id == seat_id),
        None,
    )

    front = _find_front_spectator(scene, seat, ft.point)
    c_val = hv.analytical_c_value_m
    head_clr: Optional[float] = None
    if front is not None:
        d_total = math.hypot(ft.point.x_m - seat.eye_point.x_m, ft.point.y_m - seat.eye_point.y_m)
        d_f = math.hypot(ft.point.x_m - front.eye_point.x_m, ft.point.y_m - front.eye_point.y_m)
        if d_total > 1e-6:
            t_f = max(0.0, min(1.0, 1.0 - (d_f / d_total)))
            z_ray_f = seat.eye_point.z_m + t_f * (ft.point.z_m - seat.eye_point.z_m)
            c_val_ray = z_ray_f - front.eye_point.z_m
            head_clr = z_ray_f - front.head_obstacle.crown_z_m
            if c_val is None or ft.target_id != hv.c_value_design_target_id:
                c_val = c_val_ray

    if v_ray is not None:
        is_clr = bool(v_ray.is_clear_3d)
        obs_str = v_ray.first_blocker_category.value if (not is_clr and v_ray.first_blocker_category) else "NONE"
    else:
        is_clr = bool(hv.is_3d_primary_clear)
        obs_str = "NONE" if is_clr else "OBSTRUCTED"

    # Comfort check MUST remain strictly independent of geometric LOS!
    req_tilt = max(tm.required_head_tilt_up_deg, tm.required_head_tilt_down_deg)
    if not is_clr:
        comfort = f"UNCOMFORTABLE (Blocked by {obs_str})"
    elif not hv.within_eye_rotation_limits or hv.apparent_horizontal_extent_deg > hv_rep.config.neufert_cone_front_deg:
        flags = []
        if not hv.within_eye_rotation_limits:
            flags.append("Exceeds Eye Rot +25/-30deg")
        if hv.apparent_horizontal_extent_deg > hv_rep.config.neufert_cone_front_deg:
            flags.append(f"Wide Cone {hv.apparent_horizontal_extent_deg:.1f}>110deg")
        comfort = f"CLEAR BUT STRAINED ({'; '.join(flags)})"
    else:
        comfort = "COMFORTABLE (Clear & Within Eye/Neufert Bounds)"

    return SeatCalloutRecord(
        seat_id=seat.seat_id,
        tier_id=seat.tier_id,
        zone=hv.zone,
        row_number=seat.row_number,
        seat_xyz_m=_r3(seat.seat_center),
        eye_elevation_m=seat.eye_point.z_m,
        head_top_elevation_m=seat.head_obstacle.crown_z_m,
        focus_point_id=ft.target_id,
        focus_elevation_m=ft.point.z_m,
        horizontal_distance_m=tm.horizontal_distance_m,
        vertical_viewing_angle_deg=tm.vertical_angle_deg,
        horizontal_viewing_angle_deg=tm.horizontal_yaw_deg,
        apparent_subtended_angle_deg=hv.apparent_horizontal_extent_deg,
        seat_orientation_deg=_seat_az_deg(hv.seat_forward_xy),
        analytical_c_value_m=c_val,
        head_clearance_m=head_clr,
        is_line_of_sight_clear=is_clr,
        obstruction_type=obs_str,
        comfort_status=comfort,
        required_head_tilt_deg=req_tilt,
    )


# ---------------------------------------------------------------------------
# Section Builder (15 Dimensioned Items Along Exact Sightline Plane)
# ---------------------------------------------------------------------------

def build_annotated_section_plan(
    scene: SightlineScenePlan,
    vis_rep: SceneVisibilityReport,
    hv_rep: ArenaHumanVisionReport,
    seat_id: str,
    focus_target_id: str,
    *,
    section_id: str,
    include_head_tilt: bool = True,
    add_floor_grid_lines: bool = True,
) -> Tuple[Tuple[Dict[str, Any], ...], SeatCalloutRecord, Dict[str, Any]]:
    """Build native Rhino annotations for one dedicated vertical seat-to-focus section."""
    seat_map = {s.seat_id: s for s in scene.seats}
    seat = seat_map[seat_id]
    focus_map = {t.target_id: t for t in hv_rep.focus_targets}
    ft = focus_map[focus_target_id]
    callout = build_seat_callout(scene, vis_rep, hv_rep, seat_id, focus_target_id)
    vis_ray: Optional[SeatRayVisibilityResult] = next(
        (r for r in vis_rep.ray_results if r.seat_id == seat_id and r.focal_point_id == focus_target_id),
        None,
    )

    eye_pt = seat.eye_point
    head_top_pt = Point3D(seat.eye_point.x_m, seat.eye_point.y_m, seat.head_obstacle.crown_z_m)
    seat_fl_z = float(seat.metadata.get("finished_floor_z_m", seat.seat_bbox.min_pt.z_m))
    seat_fl_pt = Point3D(eye_pt.x_m, eye_pt.y_m, seat_fl_z)

    u_h, z_ax = _section_plane_basis(eye_pt, ft.point)
    d_horiz = math.hypot(ft.point.x_m - eye_pt.x_m, ft.point.y_m - eye_pt.y_m)

    def _pt_offset(base: Point3D, along_uh: float, z_override: Optional[float] = None) -> Tuple[float, float, float]:
        return (
            round(base.x_m + along_uh * u_h[0], 6),
            round(base.y_m + along_uh * u_h[1], 6),
            round(base.z_m if z_override is None else z_override, 6),
        )

    items: List[Dict[str, Any]] = []
    px = _pt_offset(eye_pt, 0.0, seat_fl_z)

    # 1 & 2. Finished floor datum & seat/human vertical schematic lines
    fl_ref_z = min(seat_fl_z, scene.stage.height_m) - 0.55
    items.append(
        _make_item(
            "line", f"{section_id}_FLOOR_DATUM", "DIMENSIONS::D1_FIRST_ROW_DISTANCE",
            p1=list(_pt_offset(eye_pt, -0.70, seat_fl_z)),
            p2=list(_pt_offset(eye_pt, 0.60, seat_fl_z)),
            seat_id=seat_id, focus_id=focus_target_id, plot_weight_mm=0.35,
        )
    )
    items.append(
        _make_item(
            "polyline", f"{section_id}_SEAT_PROFILE", "ANNOTATIONS::CALCULATION_LABELS",
            points=[
                list(_pt_offset(eye_pt, -0.25, seat_fl_z)),
                list(_pt_offset(eye_pt, -0.25, seat_fl_z + 0.85)),
                list(_pt_offset(eye_pt, -0.20, seat_fl_z + 0.45)),
                list(_pt_offset(eye_pt, +0.25, seat_fl_z + 0.45)),
                list(_pt_offset(eye_pt, +0.25, seat_fl_z)),
            ],
            seat_id=seat_id, focus_id=focus_target_id,
        )
    )

    # 3 & 4. Audience eye point & head-top point
    items.append(_make_item("point", f"{section_id}_EYE_PT", "ANALYSIS::EYE_POINTS", point=list(_r3(eye_pt)), seat_id=seat_id, focus_id=focus_target_id))
    items.append(_make_item("point", f"{section_id}_HEAD_PT", "ANALYSIS::HEAD_TOP_POINTS", point=list(_r3(head_top_pt)), seat_id=seat_id, focus_id=focus_target_id))
    items.append(_make_item("line", f"{section_id}_EYE_STALK", "DIMENSIONS::EYE_HEIGHT", p1=list(_r3(seat_fl_pt)), p2=list(_r3(eye_pt)), seat_id=seat_id))
    items.append(_make_item("line", f"{section_id}_HEAD_STALK", "DIMENSIONS::HEAD_HEIGHT", p1=list(_r3(eye_pt)), p2=list(_r3(head_top_pt)), seat_id=seat_id))

    # 12 & 13. Native LinearDimensions for Seated Eye Height & Head-Top Height (clean horizontal spacing)
    items.append(
        _linear_dim_item(
            element_id=f"{section_id}_DIM_EYE_HEIGHT",
            layer="DIMENSIONS::EYE_HEIGHT",
            plane_origin=px, plane_x=u_h, plane_y=z_ax,
            p1=_r3(seat_fl_pt), p2=_r3(eye_pt),
            dimline_pt=_pt_offset(eye_pt, -0.78, seat_fl_z + 0.56),
            prefix="Eye H = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
        )
    )
    items.append(
        _linear_dim_item(
            element_id=f"{section_id}_DIM_HEAD_HEIGHT",
            layer="DIMENSIONS::HEAD_HEIGHT",
            plane_origin=px, plane_x=u_h, plane_y=z_ax,
            p1=_r3(seat_fl_pt), p2=_r3(head_top_pt),
            dimline_pt=_pt_offset(eye_pt, -1.78, seat_fl_z + 0.61),
            prefix="Head H = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
        )
    )

    # 6 & 7. Focus point, label & Sightline Ray (+ obstruction marker if blocked!)
    items.append(_make_item("point", f"{section_id}_FOCUS_PT", "ANALYSIS::FOCUS_POINTS", point=list(_r3(ft.point)), seat_id=seat_id, focus_id=focus_target_id))
    items.append(_make_item("text_dot", f"{section_id}_FOCUS_DOT", "ANNOTATIONS::FOCAL_LABELS", text=f"{ft.target_id} ({ft.point.z_m:.2f}m)", point=list(_r3(ft.point)), font_height=11, focus_id=focus_target_id))
    items.append(_make_item("text_dot", f"{section_id}_SEAT_DOT", "ANNOTATIONS::SEAT_IDS", text=f"{seat_id} (Z={eye_pt.z_m:.2f}m)", point=list(_pt_offset(head_top_pt, -0.45, head_top_pt.z_m + 0.85)), font_height=11, seat_id=seat_id))

    ray_layer = "ANALYSIS::CLEAR_RAYS" if callout.is_line_of_sight_clear else "ANALYSIS::BLOCKED_RAYS"
    items.append(
        _make_item(
            "line", f"{section_id}_SIGHTLINE_RAY", ray_layer,
            p1=list(_r3(eye_pt)), p2=list(_r3(ft.point)),
            seat_id=seat_id, focus_id=focus_target_id, plot_weight_mm=0.45,
        )
    )
    # Horizontal reference line from eye for exact angle construction
    items.append(
        _make_item(
            "line", f"{section_id}_HORIZ_REF_RAY", "ANGLES::VERTICAL_VIEW_ANGLES",
            p1=list(_r3(eye_pt)),
            p2=list(_pt_offset(eye_pt, min(d_horiz, 6.0), eye_pt.z_m)),
            seat_id=seat_id, focus_id=focus_target_id,
        )
    )

    if (not callout.is_line_of_sight_clear) and vis_ray is not None and vis_ray.hit_point is not None:
        hp = vis_ray.hit_point
        items.append(_make_item("point", f"{section_id}_OBS_PT", "ANALYSIS::OBSTRUCTION_MARKERS", point=list(_r3(hp)), seat_id=seat_id, focus_id=focus_target_id))
        items.append(_make_item("line", f"{section_id}_OBS_X1", "ANALYSIS::OBSTRUCTION_MARKERS", p1=[hp.x_m - 0.16, hp.y_m - 0.16, hp.z_m - 0.16], p2=[hp.x_m + 0.16, hp.y_m + 0.16, hp.z_m + 0.16], seat_id=seat_id))
        items.append(_make_item("line", f"{section_id}_OBS_X2", "ANALYSIS::OBSTRUCTION_MARKERS", p1=[hp.x_m - 0.16, hp.y_m + 0.16, hp.z_m + 0.16], p2=[hp.x_m + 0.16, hp.y_m - 0.16, hp.z_m - 0.16], seat_id=seat_id))
        items.append(_make_item("text_dot", f"{section_id}_OBS_DOT", "ANALYSIS::OBSTRUCTION_MARKERS", text=f"BLOCKED: {callout.obstruction_type}", point=[hp.x_m, hp.y_m, hp.z_m + 0.22], font_height=11, seat_id=seat_id))

    # 9. Horizontal distance between eye and target
    ref_horiz_p1 = (eye_pt.x_m, eye_pt.y_m, fl_ref_z)
    ref_horiz_p2 = (ft.point.x_m, ft.point.y_m, fl_ref_z)
    items.append(
        _linear_dim_item(
            element_id=f"{section_id}_DIM_HORIZ_DIST",
            layer="DIMENSIONS::D1_FIRST_ROW_DISTANCE",
            plane_origin=ref_horiz_p1, plane_x=u_h, plane_y=z_ax,
            p1=ref_horiz_p1, p2=ref_horiz_p2,
            dimline_pt=(0.5 * (eye_pt.x_m + ft.point.x_m), 0.5 * (eye_pt.y_m + ft.point.y_m), fl_ref_z - 0.38),
            prefix="D_h = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
        )
    )

    # 5, 8, 10, 11. Front spectator immediately ahead: Eye, Head-Top, C-value, Head Clearance, Row Tread, Riser Height
    front = _find_front_spectator(scene, seat, ft.point)
    if front is not None:
        f_fl_z = float(front.metadata.get("finished_floor_z_m", front.seat_bbox.min_pt.z_m))
        f_eye = front.eye_point
        f_head = Point3D(f_eye.x_m, f_eye.y_m, front.head_obstacle.crown_z_m)
        items.append(_make_item("point", f"{section_id}_FRONT_EYE_PT", "ANALYSIS::EYE_POINTS", point=list(_r3(f_eye)), seat_id=seat_id))
        items.append(_make_item("point", f"{section_id}_FRONT_HEAD_PT", "ANALYSIS::HEAD_TOP_POINTS", point=list(_r3(f_head)), seat_id=seat_id))
        items.append(_make_item("line", f"{section_id}_FRONT_STALK", "ANALYSIS::HEAD_TOP_POINTS", p1=[f_eye.x_m, f_eye.y_m, f_fl_z], p2=list(_r3(f_head)), seat_id=seat_id))
        items.append(_make_item("line", f"{section_id}_FRONT_FLOOR", "DIMENSIONS::ROW_TREAD", p1=[f_eye.x_m - 0.35 * u_h[0], f_eye.y_m - 0.35 * u_h[1], f_fl_z], p2=[f_eye.x_m + 0.35 * u_h[0], f_eye.y_m + 0.35 * u_h[1], f_fl_z], seat_id=seat_id))

        # Project front spectator coordinate onto sightline ray in the section plane
        s_front = (f_eye.x_m - eye_pt.x_m) * u_h[0] + (f_eye.y_m - eye_pt.y_m) * u_h[1]
        t_front = max(0.0, min(1.0, s_front / max(1e-6, d_horiz)))
        z_ray_f = eye_pt.z_m + t_front * (ft.point.z_m - eye_pt.z_m)
        f_proj_eye = _pt_offset(eye_pt, s_front, f_eye.z_m)
        f_proj_head = _pt_offset(eye_pt, s_front, f_head.z_m)
        f_proj_ray = _pt_offset(eye_pt, s_front, z_ray_f)

        # Vertical ray clearance check lines + native LinearDimensions for C-value & Head Clearance
        if abs(z_ray_f - f_eye.z_m) >= 0.004:
            items.append(
                _linear_dim_item(
                    element_id=f"{section_id}_DIM_C_VALUE",
                    layer="DIMENSIONS::C_VALUE",
                    plane_origin=f_proj_eye, plane_x=u_h, plane_y=z_ax,
                    p1=f_proj_eye, p2=f_proj_ray,
                    dimline_pt=_pt_offset(eye_pt, s_front + 0.72, 0.5 * (f_eye.z_m + z_ray_f)),
                    prefix="C = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
                )
            )
        if abs(z_ray_f - f_head.z_m) >= 0.004:
            items.append(
                _linear_dim_item(
                    element_id=f"{section_id}_DIM_HEAD_CLEARANCE",
                    layer="DIMENSIONS::HEAD_CLEARANCE",
                    plane_origin=f_proj_head, plane_x=u_h, plane_y=z_ax,
                    p1=f_proj_head, p2=f_proj_ray,
                    dimline_pt=_pt_offset(eye_pt, s_front + 1.55, 0.5 * (f_head.z_m + z_ray_f)),
                    prefix="Head Clr = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
                )
            )

        # Row tread & riser step dimensions between seat floor and front floor
        seat_on_front_z = _pt_offset(eye_pt, 0.0, f_fl_z)
        front_on_front_z = _pt_offset(eye_pt, s_front, f_fl_z)
        if abs(s_front) >= 0.05:
            items.append(
                _linear_dim_item(
                    element_id=f"{section_id}_DIM_ROW_TREAD",
                    layer="DIMENSIONS::ROW_TREAD",
                    plane_origin=seat_on_front_z, plane_x=u_h, plane_y=z_ax,
                    p1=seat_on_front_z, p2=front_on_front_z,
                    dimline_pt=_pt_offset(eye_pt, 0.5 * s_front, f_fl_z - 0.52),
                    prefix="Tread = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
                )
            )
        riser_m = abs(seat_fl_z - f_fl_z)
        if riser_m >= 0.005:
            items.append(
                _linear_dim_item(
                    element_id=f"{section_id}_DIM_RISER_HEIGHT",
                    layer="DIMENSIONS::RISER_HEIGHT",
                    plane_origin=seat_on_front_z, plane_x=u_h, plane_y=z_ax,
                    p1=seat_on_front_z, p2=_pt_offset(eye_pt, 0.0, seat_fl_z),
                    dimline_pt=_pt_offset(eye_pt, -0.35, 0.5 * (seat_fl_z + f_fl_z)),
                    prefix="Riser y = ", suffix=" m", seat_id=seat_id, focus_id=focus_target_id,
                )
            )

    # 14. Vertical Sightline Angle (AngularDimension between horizontal ref and ray)
    ang_r = min(3.2, max(1.6, 0.25 * d_horiz))
    ray_dir = _normalize((ft.point.x_m - eye_pt.x_m, ft.point.y_m - eye_pt.y_m, ft.point.z_m - eye_pt.z_m))
    p_horiz = _pt_offset(eye_pt, ang_r, eye_pt.z_m)
    p_ray = (round(eye_pt.x_m + ang_r * ray_dir[0], 6), round(eye_pt.y_m + ang_r * ray_dir[1], 6), round(eye_pt.z_m + ang_r * ray_dir[2], 6))
    sign_txt = "+" if callout.vertical_viewing_angle_deg >= 0 else "-"
    if abs(callout.vertical_viewing_angle_deg) >= 0.25:
        items.append(
            _coplanar_angular_item(
                element_id=f"{section_id}_ANG_VERTICAL_GAZE",
                layer="ANGLES::VERTICAL_VIEW_ANGLES",
                apex=_r3(eye_pt), p1=p_horiz, p2=p_ray, radius=ang_r * 0.82,
                prefix=f"Vert Gaze ({sign_txt}) = ",
                seat_id=seat_id, focus_id=focus_target_id,
                expected_deg=abs(callout.vertical_viewing_angle_deg),
            )
        )

    # 15. Required Head Tilt beyond static +/-15 deg cone (where applicable)
    if include_head_tilt and callout.required_head_tilt_deg >= 0.25:
        limit_sign = 1.0 if callout.vertical_viewing_angle_deg >= 0.0 else -1.0
        lim_rad = math.radians(15.0 * limit_sign)
        lim_r = ang_r * 1.25
        p_lim = (
            round(eye_pt.x_m + lim_r * math.cos(lim_rad) * u_h[0], 6),
            round(eye_pt.y_m + lim_r * math.cos(lim_rad) * u_h[1], 6),
            round(eye_pt.z_m + lim_r * math.sin(lim_rad), 6),
        )
        p_ray_tilt = (
            round(eye_pt.x_m + lim_r * ray_dir[0], 6),
            round(eye_pt.y_m + lim_r * ray_dir[1], 6),
            round(eye_pt.z_m + lim_r * ray_dir[2], 6),
        )
        items.append(
            _make_item("line", f"{section_id}_STATIC_EYE_LIMIT", "ANGLES::HEAD_TILT", p1=list(_r3(eye_pt)), p2=list(p_lim), seat_id=seat_id, focus_id=focus_target_id)
        )
        items.append(
            _coplanar_angular_item(
                element_id=f"{section_id}_ANG_HEAD_TILT",
                layer="ANGLES::HEAD_TILT",
                apex=_r3(eye_pt), p1=p_lim, p2=p_ray_tilt, radius=lim_r * 0.90,
                prefix="Req Head Tilt = ",
                seat_id=seat_id, focus_id=focus_target_id,
                expected_deg=callout.required_head_tilt_deg,
            )
        )

    # Vertical callout TextEntity placed cleanly in open sky space above the sightline corridor
    callout_z = max(head_top_pt.z_m + 3.1, ft.point.z_m + 2.4)
    lbl_pt = _pt_offset(eye_pt, max(1.2, 0.22 * d_horiz), callout_z)
    items.append(
        _make_item(
            "text_entity", f"{section_id}_TEXT_CALLOUT", "ANNOTATIONS::CALCULATION_LABELS",
            plane_origin=list(lbl_pt), plane_x=list(u_h), plane_y=list(z_ax),
            text=f"[SECTION {section_id}]\n" + callout.to_label_text(),
            text_height=0.18, wrap_width=14.0, seat_id=seat_id, focus_id=focus_target_id,
        )
    )

    # Optimal section camera looking perpendicular to vertical section plane
    mid_s = 0.46 * d_horiz
    mid_z = 0.5 * (eye_pt.z_m + ft.point.z_m)
    cam_perp = (u_h[1], -u_h[0], 0.0)
    sec_meta = {
        "section_id": section_id,
        "seat_id": seat_id,
        "focus_target_id": focus_target_id,
        "plane_midpoint": [round(eye_pt.x_m + mid_s * u_h[0], 4), round(eye_pt.y_m + mid_s * u_h[1], 4), round(mid_z, 4)],
        "plane_normal": [round(cam_perp[0], 6), round(cam_perp[1], 6), 0.0],
        "horiz_distance_m": round(d_horiz, 4),
        "callout": callout.to_dict(),
    }
    return tuple(items), callout, sec_meta


# ---------------------------------------------------------------------------
# Annotated Plan View Builder (Disambiguated 4 Angular Quantities + Linear Dims)
# ---------------------------------------------------------------------------

def build_annotated_plan_overlay(
    scene: SightlineScenePlan,
    vis_rep: SceneVisibilityReport,
    hv_rep: ArenaHumanVisionReport,
    representative_seat_ids: Sequence[str],
    *,
    scenario_type: str,
    extent_corners_xy: Sequence[Tuple[float, float]],
    plan_id: str,
) -> Tuple[Tuple[Dict[str, Any], ...], Tuple[SeatCalloutRecord, ...]]:
    """Create dimensioned top-view geometry with distinct Sector Sweep, Orientation, Yaw & Subtended angles."""
    items: List[Dict[str, Any]] = []
    callouts: List[SeatCalloutRecord] = []

    seat_map = {s.seat_id: s for s in scene.seats}
    hv_map = {s.seat_id: s for s in hv_rep.seat_results}
    vis_map = {(r.seat_id, r.focal_point_id): r for r in vis_rep.ray_results}
    primary_fp = scene.focal_points[0]

    z_plan = max(
        0.15,
        (scene.stage.height_m + 0.15) if scenario_type == "concert" else 0.15,
    )
    world_xy_origin = (0.0, 0.0, z_plan)
    px_xy = (1.0, 0.0, 0.0)
    py_xy = (0.0, 1.0, 0.0)

    # 1. Stage / Court outline & overall boundary LinearDimensions
    sb = scene.stage.bbox
    sx0, sx1 = sb.min_pt.x_m, sb.max_pt.x_m
    sy0, sy1 = sb.min_pt.y_m, sb.max_pt.y_m
    cx = 0.5 * (sx0 + sx1)
    cy = 0.5 * (sy0 + sy1)

    items.append(
        _make_item(
            "polyline", f"{plan_id}_STAGE_OUTLINE", "ANNOTATIONS::FOCAL_LABELS",
            points=[[sx0, sy0, z_plan], [sx1, sy0, z_plan], [sx1, sy1, z_plan], [sx0, sy1, z_plan], [sx0, sy0, z_plan]],
            plot_weight_mm=0.45,
        )
    )
    items.append(
        _linear_dim_item(
            element_id=f"{plan_id}_DIM_COURT_STAGE_LEN",
            layer="DIMENSIONS::D1_FIRST_ROW_DISTANCE",
            plane_origin=world_xy_origin, plane_x=px_xy, plane_y=py_xy,
            p1=(sx0, sy0, z_plan), p2=(sx1, sy0, z_plan),
            dimline_pt=(cx, sy0 - 1.8, z_plan),
            prefix=("Court L = " if scenario_type == "basketball" else "Stage D = "),
            dimstyle="Arena_Plan_Overview",
        )
    )
    items.append(
        _linear_dim_item(
            element_id=f"{plan_id}_DIM_COURT_STAGE_WID",
            layer="DIMENSIONS::D1_FIRST_ROW_DISTANCE",
            plane_origin=world_xy_origin, plane_x=px_xy, plane_y=py_xy,
            p1=(sx1, sy0, z_plan), p2=(sx1, sy1, z_plan),
            dimline_pt=(sx1 + 1.8, cy, z_plan),
            prefix=("Court W = " if scenario_type == "basketball" else "Stage W = "),
            dimstyle="Arena_Plan_Overview",
        )
    )

    # Focus labels on plan (offset Y slightly on collinear X focals so TextDots never overlap)
    for fp_idx, fp in enumerate(scene.focal_points):
        items.append(_make_item("point", f"{plan_id}_FP_{fp.element_id}", "ANALYSIS::FOCUS_POINTS", point=[fp.point.x_m, fp.point.y_m, max(z_plan, fp.point.z_m)], focus_id=fp.element_id))
        dy_tag = ((fp_idx % 3) - 1) * 1.1 if abs(fp.point.y_m) < 0.2 else 0.0
        items.append(_make_item("text_dot", f"{plan_id}_FPDOT_{fp.element_id}", "ANNOTATIONS::FOCAL_LABELS", text=f"{fp.element_id} ({fp.point.z_m:.2f}m)", point=[fp.point.x_m, fp.point.y_m + dy_tag, max(z_plan, fp.point.z_m) + 0.15], font_height=10, focus_id=fp.element_id))

    # 2. D1 First-Row distance, Row Tread & Aisle Width on Plan
    r1_seats = [s for s in scene.seats if s.tier_id == "TIER_01" and s.row_number == 1]
    if r1_seats:
        # Pick cardinal North sideline (basketball) or Front-East (concert) Row-1 anchor
        if scenario_type == "basketball":
            r1_ref = min(r1_seats, key=lambda s: abs(s.seat_center.x_m) + (0.0 if s.seat_center.y_m > 0 else 50.0))
            edge_pt = (r1_ref.seat_center.x_m, sy1, z_plan)
            d_pt = (r1_ref.seat_center.x_m - 2.2, 0.5 * (sy1 + r1_ref.seat_center.y_m), z_plan)
        else:
            r1_ref = min(r1_seats, key=lambda s: abs(s.seat_center.y_m) + (0.0 if s.seat_center.x_m > 0 else 50.0))
            edge_pt = (sx1, r1_ref.seat_center.y_m, z_plan)
            d_pt = (0.5 * (sx1 + r1_ref.seat_center.x_m), r1_ref.seat_center.y_m - 2.2, z_plan)

        items.append(
            _linear_dim_item(
                element_id=f"{plan_id}_DIM_PLAN_D1_EDGE",
                layer="DIMENSIONS::D1_FIRST_ROW_DISTANCE",
                plane_origin=world_xy_origin, plane_x=px_xy, plane_y=py_xy,
                p1=edge_pt, p2=(r1_ref.seat_center.x_m, r1_ref.seat_center.y_m, z_plan),
                dimline_pt=d_pt, prefix="Pi_edge = ", dimstyle="Arena_Plan_Overview",
            )
        )
        row_tread_m = float(scene.study_result.parameters.row_tread_m)
        r1_fwd_x = -r1_ref.frame.y_axis.dx_m if r1_ref.frame is not None else 0.0
        r1_fwd_y = -r1_ref.frame.y_axis.dy_m if r1_ref.frame is not None else -1.0
        r2_proj = (
            round(r1_ref.seat_center.x_m - row_tread_m * r1_fwd_x, 6),
            round(r1_ref.seat_center.y_m - row_tread_m * r1_fwd_y, 6),
            z_plan,
        )
        items.append(
            _linear_dim_item(
                element_id=f"{plan_id}_DIM_PLAN_TREAD",
                layer="DIMENSIONS::ROW_TREAD",
                plane_origin=world_xy_origin, plane_x=px_xy, plane_y=py_xy,
                p1=(r1_ref.seat_center.x_m, r1_ref.seat_center.y_m, z_plan),
                p2=r2_proj,
                dimline_pt=(0.5 * (r1_ref.seat_center.x_m + r2_proj[0]) + 1.5, 0.5 * (r1_ref.seat_center.y_m + r2_proj[1]), z_plan),
                prefix="d/T = ", dimstyle="Arena_Plan_Overview",
            )
        )
    if scene.aisles:
        a0 = scene.aisles[0]
        if a0.steps:
            st0 = a0.steps[0]
            ob = st0.oriented_box
            if ob is not None:
                c8 = ob.xy_corners()
                items.append(
                    _linear_dim_item(
                        element_id=f"{plan_id}_DIM_PLAN_AISLE_W",
                        layer="DIMENSIONS::ROW_TREAD",
                        plane_origin=world_xy_origin, plane_x=px_xy, plane_y=py_xy,
                        p1=(c8[0][0], c8[0][1], z_plan), p2=(c8[1][0], c8[1][1], z_plan),
                        dimline_pt=(0.5 * (c8[0][0] + c8[1][0]), 0.5 * (c8[0][1] + c8[1][1]) - 1.2, z_plan),
                        prefix="Aisle = ", dimstyle="Arena_Plan_Overview",
                    )
                )

    # 3. Radial Sector Sweep Angle (Quantity A: Distinct radial aisle-to-aisle sector arc around arena center)
    if len(scene.aisles) >= 2:
        a_pts = []
        for asl in scene.aisles:
            if asl.landings and asl.landings[0].oriented_box is not None:
                c = asl.landings[0].oriented_box.center
                ang = math.atan2(c.y_m, c.x_m)
                a_pts.append((ang, (c.x_m, c.y_m)))
        a_pts.sort(key=lambda item: item[0])
        if len(a_pts) >= 2:
            # Show two radial sector lines & native AngularDimension around bowl center
            a0_rad, pt0 = a_pts[len(a_pts) // 4]
            a1_rad, pt1 = a_pts[(len(a_pts) // 4) + 1] if (len(a_pts) // 4) + 1 < len(a_pts) else a_pts[0]
            sweep_deg = abs(math.degrees(math.atan2(math.sin(a1_rad - a0_rad), math.cos(a1_rad - a0_rad))))
            r_ray = 24.5
            p_r0 = (r_ray * math.cos(a0_rad), r_ray * math.sin(a0_rad), z_plan)
            p_r1 = (r_ray * math.cos(a1_rad), r_ray * math.sin(a1_rad), z_plan)
            items.append(_make_item("line", f"{plan_id}_SECTOR_EDGE_0", "ANGLES::SECTOR_SWEEP", p1=[0.0, 0.0, z_plan], p2=list(p_r0)))
            items.append(_make_item("line", f"{plan_id}_SECTOR_EDGE_1", "ANGLES::SECTOR_SWEEP", p1=[0.0, 0.0, z_plan], p2=list(p_r1)))
            items.append(
                _coplanar_angular_item(
                    element_id=f"{plan_id}_ANG_SECTOR_SWEEP",
                    layer="ANGLES::SECTOR_SWEEP",
                    apex=(0.0, 0.0, z_plan), p1=p_r0, p2=p_r1, radius=19.5,
                    prefix="Sector Sweep (Bay) = ", dimstyle="Arena_Plan_Overview",
                    expected_deg=sweep_deg,
                )
            )

    # 4. Representative Seats: Horizontal Rays + Quantities B (Seat Orient), C (Horiz Yaw), D (Apparent Subtended)
    for idx, sid in enumerate(representative_seat_ids):
        if sid not in seat_map or sid not in hv_map:
            continue
        seat = seat_map[sid]
        hv = hv_map[sid]
        callout = build_seat_callout(scene, vis_rep, hv_rep, sid, primary_fp.element_id)
        callouts.append(callout)

        ep_plan = (seat.eye_point.x_m, seat.eye_point.y_m, z_plan)
        ex, ey = seat.eye_point.x_m, seat.eye_point.y_m
        fx, fy = hv.seat_forward_xy

        # Seat Eye Point & ID Label
        items.append(_make_item("point", f"{plan_id}_EYE_{sid}", "ANALYSIS::EYE_POINTS", point=list(_r3(seat.eye_point)), seat_id=sid))
        items.append(_make_item("text_dot", f"{plan_id}_DOT_{sid}", "ANNOTATIONS::SEAT_IDS", text=f"{sid} | C={callout.analytical_c_value_m*1000:.0f}mm" if callout.analytical_c_value_m is not None else f"{sid} | Row1", point=[ex, ey, seat.head_obstacle.crown_z_m + 0.18], font_height=10, seat_id=sid))

        # Horizontal Ray (Plan + 3D Ray for Perspective/Front/Right)
        v_r = vis_map.get((sid, primary_fp.element_id))
        clr_flag = bool(v_r.is_clear_3d) if v_r is not None else bool(hv.is_3d_primary_clear)
        r_lyr = "ANALYSIS::CLEAR_RAYS" if clr_flag else "ANALYSIS::BLOCKED_RAYS"
        items.append(_make_item("line", f"{plan_id}_RAY3D_{sid}", r_lyr, p1=list(_r3(seat.eye_point)), p2=list(_r3(primary_fp.point)), seat_id=sid, focus_id=primary_fp.element_id, plot_weight_mm=0.35))
        items.append(_make_item("line", f"{plan_id}_RAYPLAN_{sid}", r_lyr, p1=list(ep_plan), p2=[primary_fp.point.x_m, primary_fp.point.y_m, z_plan], seat_id=sid, focus_id=primary_fp.element_id))

        # Quantity B: Seat Orientation vector + Azimuth angle relative to local +X axis (first 4 seats to keep plan uncluttered)
        fwd_pt = (ex + 3.8 * fx, ey + 3.8 * fy, z_plan)
        items.append(_make_item("line", f"{plan_id}_ORIENT_VEC_{sid}", "ANGLES::SEAT_ORIENTATION", p1=list(ep_plan), p2=list(fwd_pt), seat_id=sid, plot_weight_mm=0.35))
        if idx < 3 and abs(math.degrees(math.atan2(fy, fx))) > 1.0:
            xref_pt = (ex + 3.2, ey, z_plan)
            items.append(_make_item("line", f"{plan_id}_ORIENT_XREF_{sid}", "ANGLES::SEAT_ORIENTATION", p1=list(ep_plan), p2=list(xref_pt), seat_id=sid))
            orient_180 = abs(math.degrees(math.atan2(fy, fx)))
            items.append(
                _coplanar_angular_item(
                    element_id=f"{plan_id}_ANG_ORIENT_{sid}",
                    layer="ANGLES::SEAT_ORIENTATION",
                    apex=ep_plan, p1=xref_pt, p2=fwd_pt, radius=2.2,
                    prefix="Seat Orient (from +X) = ", dimstyle="Arena_Plan_Overview", seat_id=sid,
                    expected_deg=orient_180,
                )
            )

        # Quantity C: Horizontal Viewing Yaw (between Seat Forward Axis and Primary Target Ray) on off-axis corner seats
        tx_d, ty_d = primary_fp.point.x_m - ex, primary_fp.point.y_m - ey
        t_norm = math.hypot(tx_d, ty_d)
        if t_norm > 1e-6:
            cos_yaw = max(-1.0, min(1.0, (tx_d * fx + ty_d * fy) / t_norm))
            yaw_deg = math.degrees(math.acos(cos_yaw))
            if yaw_deg >= 3.0 and idx in (2, 4, 6, 8):
                tgt_ray_pt = (ex + 5.2 * (tx_d / t_norm), ey + 5.2 * (ty_d / t_norm), z_plan)
                items.append(
                    _coplanar_angular_item(
                        element_id=f"{plan_id}_ANG_YAW_{sid}",
                        layer="ANGLES::HORIZONTAL_VIEW_ANGLES",
                        apex=ep_plan, p1=fwd_pt, p2=tgt_ray_pt, radius=3.3,
                        prefix="Horiz Yaw (to APS) = ", dimstyle="Arena_Plan_Overview", seat_id=sid,
                        expected_deg=yaw_deg,
                    )
                )

        # Quantity D: Apparent Subtended Court / Stage Viewing Cone (for key seats 0, 5, 7, 9)
        if idx in (0, 3, 5, 7, 9) and len(extent_corners_xy) >= 2:
            c_a, c_b, span_deg = _subtended_extremal_points((ex, ey), extent_corners_xy)
            items.append(_make_item("line", f"{plan_id}_CONE_A_{sid}", "ANGLES::HORIZONTAL_VIEW_ANGLES", p1=list(ep_plan), p2=[c_a[0], c_a[1], z_plan], seat_id=sid))
            items.append(_make_item("line", f"{plan_id}_CONE_B_{sid}", "ANGLES::HORIZONTAL_VIEW_ANGLES", p1=list(ep_plan), p2=[c_b[0], c_b[1], z_plan], seat_id=sid))
            if span_deg < 175.0:
                items.append(
                    _coplanar_angular_item(
                        element_id=f"{plan_id}_ANG_SUBTENDED_{sid}",
                        layer="ANGLES::HORIZONTAL_VIEW_ANGLES",
                        apex=ep_plan, p1=(c_a[0], c_a[1], z_plan), p2=(c_b[0], c_b[1], z_plan), radius=6.2,
                        prefix="Subtended Cone = ", dimstyle="Arena_Plan_Overview", seat_id=sid,
                        expected_deg=span_deg,
                    )
                )

        # Anchor TextEntity Callout radially outside the outer perimeter for top key seats
        if idx in (0, 2, 5, 7, 9):
            out_scale = 1.38
            lbl_pos = (round(ex * out_scale, 3), round(ey * out_scale, 3), z_plan + 0.25)
            items.append(_make_item("line", f"{plan_id}_LEADER_{sid}", "ANNOTATIONS::CALCULATION_LABELS", p1=list(ep_plan), p2=list(lbl_pos), seat_id=sid))
            items.append(
                _make_item(
                    "text_entity", f"{plan_id}_CALLOUT_{sid}", "ANNOTATIONS::CALCULATION_LABELS",
                    plane_origin=list(lbl_pos), plane_x=[1.0, 0.0, 0.0], plane_y=[0.0, 1.0, 0.0],
                    text=callout.to_label_text(), text_height=0.38, wrap_width=14.0,
                    dimstyle="Arena_Plan_Overview", seat_id=sid, focus_id=primary_fp.element_id,
                )
            )

    # 5. Persistent Legend TextEntity Block outside bowl
    leg_lines = [f"PHASE 2B RHINO ANNOTATION LEGEND — {scene.plan_id} (Meters / Degrees)"]
    for lpath, _, ldesc in ANNOTATION_LAYERS:
        leg_lines.append(f"• {lpath}: {ldesc}")
    leg_origin = [sx0 - 14.0, sy0 - 20.0, z_plan + 0.1]
    items.append(
        _make_item(
            "text_entity", f"{plan_id}_LEGEND_BLOCK", "ANNOTATIONS::LEGENDS",
            plane_origin=leg_origin, plane_x=[1.0, 0.0, 0.0], plane_y=[0.0, 1.0, 0.0],
            text="\n".join(leg_lines), text_height=0.45, wrap_width=42.0,
            dimstyle="Arena_Plan_Overview",
        )
    )
    return tuple(items), tuple(callouts)


# ---------------------------------------------------------------------------
# Full Coordinated Arena Annotation Plan Builder
# ---------------------------------------------------------------------------

def build_arena_annotation_plan(
    scene: SightlineScenePlan,
    vis_rep: SceneVisibilityReport,
    hv_rep: ArenaHumanVisionReport,
    *,
    scenario_type: str,
    representative_seat_ids: Sequence[str],
    extent_corners_xy: Sequence[Tuple[float, float]],
    section_requests: Sequence[AnnotatedSectionRequest] = (),
    plan_id: Optional[str] = None,
) -> ArenaAnnotationPlan:
    """Assemble full Rhino annotation payload + coordinated 4-view NamedView camera specs."""
    pid = plan_id or f"{scene.plan_id}_ANNOTATED"
    plan_items, plan_callouts = build_annotated_plan_overlay(
        scene, vis_rep, hv_rep, representative_seat_ids,
        scenario_type=scenario_type, extent_corners_xy=extent_corners_xy, plan_id=pid,
    )

    all_items: List[Dict[str, Any]] = list(plan_items)
    all_callouts: List[SeatCalloutRecord] = list(plan_callouts)
    sec_meta_list: List[Dict[str, Any]] = []

    for sreq in section_requests:
        s_items, s_call, s_meta = build_annotated_section_plan(
            scene, vis_rep, hv_rep,
            seat_id=sreq.seat_id, focus_target_id=sreq.focus_target_id,
            section_id=sreq.section_id, include_head_tilt=sreq.include_head_tilt,
        )
        all_items.extend(s_items)
        all_callouts.append(s_call)
        sec_meta_list.append(s_meta)

    exp_lin: Dict[str, float] = {}
    exp_ang: Dict[str, float] = {}
    for it in all_items:
        if it["kind"] == "linear_dimension":
            exp_lin[it["element_id"]] = float(it["expected_value_m"])
        elif it["kind"] == "angular_dimension":
            exp_ang[it["element_id"]] = float(it["expected_value_deg"])

    # Deduplicate items by element_id while preserving deterministic order
    dedup: Dict[str, Dict[str, Any]] = {}
    for it in all_items:
        dedup[it["element_id"]] = it

    sb = scene.stage.bbox
    mid_x = 0.5 * (sb.min_pt.x_m + sb.max_pt.x_m)
    named_views = (
        NamedViewSpec(f"{pid}_Top", (0.0, 0.0, 92.0), (0.0, 0.0, 0.0), parallel=True, ortho_half_w=38.0),
        NamedViewSpec(f"{pid}_Perspective", (36.0, -34.0, 24.0), (mid_x * 0.2, 0.0, 1.8), parallel=False, lens_mm=30.0),
        NamedViewSpec(f"{pid}_Front", (0.0, -48.0, 4.0), (0.0, 0.0, 2.8), parallel=True, ortho_half_w=30.0),
        NamedViewSpec(f"{pid}_Right", (48.0, 0.0, 4.0), (0.0, 0.0, 2.8), parallel=True, ortho_half_w=26.0),
    )

    return ArenaAnnotationPlan(
        plan_id=pid,
        scenario_type=scenario_type,
        items=tuple(dedup.values()),
        callouts=tuple(all_callouts),
        named_views=named_views,
        section_metadata=tuple(sec_meta_list),
        expected_linear_dims=MappingProxyType(exp_lin),
        expected_angular_dims=MappingProxyType(exp_ang),
    )


# ---------------------------------------------------------------------------
# Live Rhino Synchronization, .3dm Verification & Interactive Inspector
# ---------------------------------------------------------------------------

def sync_annotations_to_live_rhino(
    client: RhinoClient,
    plan: ArenaAnnotationPlan,
    *,
    clear_existing: bool = False,
) -> Dict[str, Any]:
    """Synchronize ArenaAnnotationPlan idempotently into live Rhino 9."""
    payload = plan.to_manifest_dict(clear_existing=clear_existing)
    with tempfile.NamedTemporaryFile("w", suffix="_phase2b_ann.json", delete=False, encoding="utf-8") as tf:
        json.dump(payload, tf)
        mpath = tf.name
    try:
        return _exec_static_runner(client, "sync_annotations.py", "run_sync_annotations_from_manifest", mpath)
    finally:
        if os.path.exists(mpath):
            os.remove(mpath)


def clear_annotations_in_live_rhino(client: RhinoClient) -> Dict[str, Any]:
    """Remove only arena_annotation='true' objects without touching bowl geometry."""
    payload = {"clear_all_annotations_only": True}
    with tempfile.NamedTemporaryFile("w", suffix="_phase2b_clr.json", delete=False, encoding="utf-8") as tf:
        json.dump(payload, tf)
        mpath = tf.name
    try:
        return _exec_static_runner(client, "sync_annotations.py", "run_sync_annotations_from_manifest", mpath)
    finally:
        if os.path.exists(mpath):
            os.remove(mpath)


def toggle_annotation_layers(
    client: RhinoClient,
    layer_substrings: Sequence[str],
    visible: bool,
) -> Dict[str, Any]:
    """Independently show or hide annotation/ray/dimension layer categories in live Rhino 9."""
    code = (
        "import Rhino\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "subs = {subs}\n"
        "vis = {vis}\n"
        "changed = []\n"
        "for lyr in doc.Layers:\n"
        "    if lyr.IsDeleted:\n"
        "        continue\n"
        "    fp = lyr.FullPath or lyr.Name\n"
        "    if any(s in fp for s in subs):\n"
        "        lyr.IsVisible = vis\n"
        "        changed.append(fp)\n"
        "doc.Views.Redraw()\n"
        "result = str(changed)\n"
    ).format(subs=repr([str(s) for s in layer_substrings]), vis="True" if visible else "False")
    return client.execute_python(code)


def verify_persisted_annotations_in_3dm(
    client: RhinoClient,
    file_3dm_path: Path,
    plan: ArenaAnnotationPlan,
    *,
    lin_tol_m: float = 0.002,
    ang_tol_deg: float = 0.15,
) -> Dict[str, Any]:
    """Read back a saved .3dm inside live Rhino 9 and verify all Native Dim values match engine."""
    req = {"file_3dm_path": str(Path(file_3dm_path).resolve())}
    with tempfile.NamedTemporaryFile("w", suffix="_phase2b_verify.json", delete=False, encoding="utf-8") as tf:
        json.dump(req, tf)
        mpath = tf.name
    try:
        raw = _exec_static_runner(client, "sync_annotations.py", "verify_persisted_annotations_in_3dm", mpath)
    finally:
        if os.path.exists(mpath):
            os.remove(mpath)

    persisted = raw.get("persisted_dims", {})
    lin_checks: List[Dict[str, Any]] = []
    ang_checks: List[Dict[str, Any]] = []
    mismatches: List[str] = []

    for eid, exp_m in plan.expected_linear_dims.items():
        got = persisted.get(eid)
        if got is None or got.get("kind") != "linear_dimension":
            mismatches.append(f"{eid}: missing linear_dimension in reopened .3dm")
            continue
        got_m = float(got["numeric_value"])
        diff = abs(got_m - exp_m)
        ok = diff <= lin_tol_m
        if not ok:
            mismatches.append(f"{eid}: expected {exp_m:.4f}m, got {got_m:.4f}m")
        lin_checks.append({"element_id": eid, "expected_m": exp_m, "persisted_m": got_m, "diff_m": diff, "prefix": got["prefix"], "passed": ok})

    for eid, exp_deg in plan.expected_angular_dims.items():
        got = persisted.get(eid)
        if got is None or got.get("kind") != "angular_dimension":
            mismatches.append(f"{eid}: missing angular_dimension in reopened .3dm")
            continue
        got_deg = float(got["numeric_value_deg"])
        diff = abs(got_deg - exp_deg)
        ok = diff <= ang_tol_deg
        if not ok:
            mismatches.append(f"{eid}: expected {exp_deg:.2f}deg, got {got_deg:.2f}deg")
        ang_checks.append({"element_id": eid, "expected_deg": exp_deg, "persisted_deg": got_deg, "diff_deg": diff, "prefix": got["prefix"], "passed": ok})

    return {
        "file_3dm_path": str(file_3dm_path),
        "unit_system": raw.get("unit_system"),
        "total_persisted_annotations": raw.get("total_annotations", 0),
        "kind_counts": raw.get("kind_counts", {}),
        "named_views_persisted": raw.get("named_views", []),
        "linear_dims_verified": len(lin_checks),
        "angular_dims_verified": len(ang_checks),
        "mismatches": mismatches,
        "all_verified": len(mismatches) == 0 and (len(lin_checks) + len(ang_checks) > 0),
        "linear_sample": lin_checks[:12],
        "angular_sample": ang_checks[:12],
    }


def inspect_seat_in_live_rhino(
    client: RhinoClient,
    scene: SightlineScenePlan,
    vis_rep: SceneVisibilityReport,
    hv_rep: ArenaHumanVisionReport,
    *,
    seat_id: str,
    focus_target_id: str,
    view_mode: str = "section",
) -> Dict[str, Any]:
    """Interactive inspection helper: build & sync one seat+focus analysis and frame camera."""
    sec_id = f"INTERACTIVE_{seat_id}_{focus_target_id}"
    sec_items, callout, s_meta = build_annotated_section_plan(
        scene, vis_rep, hv_rep, seat_id, focus_target_id, section_id=sec_id,
    )
    ann_plan = ArenaAnnotationPlan(
        plan_id=sec_id,
        scenario_type="interactive",
        items=sec_items,
        callouts=(callout,),
        named_views=(),
        section_metadata=(s_meta,),
    )
    sync_res = sync_annotations_to_live_rhino(client, ann_plan, clear_existing=True)

    mid = s_meta["plane_midpoint"]
    nrm = s_meta["plane_normal"]
    seat_obj = {s.seat_id: s for s in scene.seats}[seat_id]
    foc_pt = {t.target_id: t for t in hv_rep.focus_targets}[focus_target_id].point

    vm = view_mode.lower().strip()
    if vm == "plan":
        cam = (0.5 * (seat_obj.eye_point.x_m + foc_pt.x_m), 0.5 * (seat_obj.eye_point.y_m + foc_pt.y_m), 45.0)
        tgt = (0.5 * (seat_obj.eye_point.x_m + foc_pt.x_m), 0.5 * (seat_obj.eye_point.y_m + foc_pt.y_m), 0.5)
        par = True
    elif vm == "perspective":
        cam = (seat_obj.eye_point.x_m + 5.0 * nrm[0] - 4.0, seat_obj.eye_point.y_m + 5.0 * nrm[1] - 4.0, seat_obj.eye_point.z_m + 4.0)
        tgt = (mid[0], mid[1], mid[2])
        par = False
    else:
        # Section perpendicular to ray plane
        d_cam = max(14.0, s_meta["horiz_distance_m"] * 0.95)
        cam = (mid[0] + d_cam * nrm[0], mid[1] + d_cam * nrm[1], mid[2])
        tgt = (mid[0], mid[1], mid[2])
        par = True

    code = (
        "import Rhino\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "view = doc.Views.ActiveView\n"
        "vp = view.ActiveViewport\n"
        "if {par}:\n"
        "    vp.ChangeToParallelProjection(True)\n"
        "else:\n"
        "    vp.ChangeToPerspectiveProjection(True, 30.0)\n"
        "vp.SetCameraLocations(Rhino.Geometry.Point3d({tx},{ty},{tz}), Rhino.Geometry.Point3d({cx},{cy},{cz}))\n"
        "vp.CameraUp = Rhino.Geometry.Vector3d(0.0, 0.0, 1.0) if abs({cx}-{tx})+abs({cy}-{ty}) > 1e-3 else Rhino.Geometry.Vector3d(0.0, 1.0, 0.0)\n"
        "view.Redraw()\n"
        "result = 'CAMERA_FRAMED'\n"
    ).format(par="True" if par else "False", cx=cam[0], cy=cam[1], cz=cam[2], tx=tgt[0], ty=tgt[1], tz=tgt[2])
    client.execute_python(code)
    return {"sync": sync_res, "callout": callout.to_dict(), "view_mode": vm, "section_meta": s_meta}
