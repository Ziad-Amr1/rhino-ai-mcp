"""Full Arena Bowl Generator — 360-degree Basketball, U-Shaped Concert & Center-Stage topologies.

Replaces disconnected isolated radial sectors with continuous G1-tangent parallel-offset
seating row loops around playing surfaces and stages:
  - FULL_360_BASKETBALL: Continuous 360° rounded-rectangular loop around FIBA 28x15 m court
    (+2 m boundary = 32x19 m clear floor area) and 3.05 m basket rings across 8 zones
    (SIDELINE_NORTH, SIDELINE_SOUTH, ENDLINE_EAST, ENDLINE_WEST, CORNER_NE/NW/SE/SW).
  - U_SHAPED_END_STAGE_CONCERT: Continuous open U-shaped loop wrapping main frontal zone
    (FRONT_EAST), left wing (WING_NORTH), right wing (WING_SOUTH), and corners (CORNER_NE/SE)
    with strictly zero seats behind the end-stage performance boundary.
  - CENTER_STAGE_IN_THE_ROUND: Optional 360° loop around a central concert plinth.

Every seat stores finished_floor_z_m, seat position, orientation Frame3D, eye point
(floor_z + eye_height_m without double-adding seat height), and head-top point.
"""

from dataclasses import dataclass, field, replace
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.accessibility import WheelchairBayConfig, attach_wheelchair_bays
from sightline.formulas import solve_isocidomal_profile, solve_zoned_profile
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
    OverhangSoffitSpec,
    Point3D,
    RowPlatformSpec,
    SeatingLayoutConfig,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    StageSpec,
    ValidationCategory,
    ValidationSeverity,
    Vector3D,
    VomitorySpec,
    WheelchairBaySpec,
)
from sightline.models import ProvenanceTag, SightlineParameters, SightlineStudyResult, ZoneSpec


class ArenaTopology(str, Enum):
    """Supported full-arena seating bowl topologies."""

    FULL_360_BASKETBALL = "FULL_360_BASKETBALL"
    U_SHAPED_END_STAGE_CONCERT = "U_SHAPED_END_STAGE_CONCERT"
    CENTER_STAGE_IN_THE_ROUND = "CENTER_STAGE_IN_THE_ROUND"


@dataclass(frozen=True)
class BowlTierConfig:
    """Configuration for one tier in a continuous full-arena seating bowl."""

    tier_id: str
    tier_index: int
    num_rows: int
    first_row_offset_m: float = 0.0
    row_tread_m: float = 0.90
    first_row_floor_z_m: float = 0.0
    target_c_value_m: float = 0.140
    constant_rise_m: Optional[float] = None
    staggered: bool = True
    seat_width_m: float = 0.52
    seat_depth_m: float = 0.55
    eye_height_m: float = 1.12
    head_top_offset_m: float = 0.13
    aisle_width_m: float = 1.20
    max_seats_between_aisles: int = 14
    vomitory_rows: Optional[Tuple[int, int]] = None
    vomitory_opening_width_m: float = 2.20
    soffit_thickness_m: float = 0.45
    fascia_height_m: float = 0.30
    balcony_railing_height_m: float = 0.90
    cantilever_depth_m: float = 3.0


@dataclass(frozen=True)
class ArenaBowlConfig:
    """Complete parametric configuration for a full 360-degree or U-shaped arena bowl."""

    plan_id: str
    topology: ArenaTopology
    court_or_stage_length_m: float = 28.0
    court_or_stage_width_m: float = 15.0
    safety_margin_m: float = 2.20
    corner_radius_base_m: float = 6.80
    loop_half_x_m: float = 11.50
    loop_half_y_m: float = 5.00
    surface_elevation_m: float = 0.0
    aps_height_above_surface_m: float = 0.05
    stage_front_x_m: Optional[float] = None  # For U-shaped concert stage front edge
    stage_rear_limit_x_m: Optional[float] = None
    include_floor_seating: bool = False
    floor_seating_rows: int = 4
    tiers: Tuple[BowlTierConfig, ...] = ()
    wheelchair_bays_count: int = 2
    wheelchair_deck_width_m: float = 1.40
    wheelchair_deck_depth_m: float = 1.50
    max_rake_angle_deg: float = 34.0
    min_overhang_headroom_m: float = 2.30

    def __post_init__(self) -> None:
        object.__setattr__(self, "tiers", tuple(self.tiers))


@dataclass(frozen=True)
class _LoopSegment:
    zone_name: str
    kind: str  # "line" | "arc"
    length_m: float
    s_start_m: float
    s_end_m: float
    is_corner: bool
    # Line parameters
    p0: Tuple[float, float] = (0.0, 0.0)
    p1: Tuple[float, float] = (0.0, 0.0)
    normal_xy: Tuple[float, float] = (1.0, 0.0)
    tangent_xy: Tuple[float, float] = (0.0, 1.0)
    # Arc parameters
    center_xy: Tuple[float, float] = (0.0, 0.0)
    radius_m: float = 1.0
    theta0_rad: float = 0.0
    theta1_rad: float = 0.0


class StadiumLoopCurve:
    """Piecewise G1-continuous parallel-offset stadium curve (straight lines + 90-deg arcs)."""

    def __init__(
        self,
        segments: Sequence[_LoopSegment],
        closed: bool,
    ) -> None:
        self.segments = tuple(segments)
        self.closed = closed
        self.total_length_m = sum(seg.length_m for seg in self.segments)

    @classmethod
    def closed_rounded_rect(
        cls,
        half_x: float,
        half_y: float,
        offset_radius: float,
    ) -> "StadiumLoopCurve":
        """Build 8-segment CCW G1 closed rounded-rectangle loop around origin."""
        r = max(0.5, float(offset_radius))
        ax = max(0.0, float(half_x))
        ay = max(0.0, float(half_y))

        specs: List[Tuple[str, str, Tuple[Any, ...]]] = [
            ("ENDLINE_EAST", "line", ((ax + r, -ay), (ax + r, ay), (1.0, 0.0), (0.0, 1.0), False)),
            ("CORNER_NE", "arc", ((ax, ay), r, 0.0, 0.5 * math.pi, True)),
            ("SIDELINE_NORTH", "line", ((ax, ay + r), (-ax, ay + r), (0.0, 1.0), (-1.0, 0.0), False)),
            ("CORNER_NW", "arc", ((-ax, ay), r, 0.5 * math.pi, math.pi, True)),
            ("ENDLINE_WEST", "line", ((-ax - r, ay), (-ax - r, -ay), (-1.0, 0.0), (0.0, -1.0), False)),
            ("CORNER_SW", "arc", ((-ax, -ay), r, math.pi, 1.5 * math.pi, True)),
            ("SIDELINE_SOUTH", "line", ((-ax, -ay - r), (ax, -ay - r), (0.0, -1.0), (1.0, 0.0), False)),
            ("CORNER_SE", "arc", ((ax, -ay), r, 1.5 * math.pi, 2.0 * math.pi, True)),
        ]
        segs: List[_LoopSegment] = []
        s_acc = 0.0
        for zname, kind, args in specs:
            if kind == "line":
                p0, p1, nxy, txy, is_c = args
                seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                if seg_len <= 1e-9:
                    continue
                segs.append(
                    _LoopSegment(
                        zone_name=zname,
                        kind="line",
                        length_m=seg_len,
                        s_start_m=s_acc,
                        s_end_m=s_acc + seg_len,
                        is_corner=is_c,
                        p0=p0,
                        p1=p1,
                        normal_xy=nxy,
                        tangent_xy=txy,
                    )
                )
            else:
                cxy, rad, th0, th1, is_c = args
                seg_len = abs(th1 - th0) * rad
                segs.append(
                    _LoopSegment(
                        zone_name=zname,
                        kind="arc",
                        length_m=seg_len,
                        s_start_m=s_acc,
                        s_end_m=s_acc + seg_len,
                        is_corner=is_c,
                        center_xy=cxy,
                        radius_m=rad,
                        theta0_rad=th0,
                        theta1_rad=th1,
                    )
                )
            s_acc += seg_len
        return cls(segs, closed=True)

    @classmethod
    def u_shaped_open_east(
        cls,
        wing_start_x: float,
        half_x: float,
        half_y: float,
        offset_radius: float,
    ) -> "StadiumLoopCurve":
        """Build continuous CCW G1 open U-loop: WING_SOUTH -> CORNER_SE -> FRONT_EAST -> CORNER_NE -> WING_NORTH."""
        r = max(0.5, float(offset_radius))
        ax = max(wing_start_x + 0.5, float(half_x))
        ay = max(0.5, float(half_y))
        specs: List[Tuple[str, str, Tuple[Any, ...]]] = [
            ("WING_SOUTH", "line", ((wing_start_x, -ay - r), (ax, -ay - r), (0.0, -1.0), (1.0, 0.0), False)),
            ("CORNER_SE", "arc", ((ax, -ay), r, 1.5 * math.pi, 2.0 * math.pi, True)),
            ("FRONT_EAST", "line", ((ax + r, -ay), (ax + r, ay), (1.0, 0.0), (0.0, 1.0), False)),
            ("CORNER_NE", "arc", ((ax, ay), r, 0.0, 0.5 * math.pi, True)),
            ("WING_NORTH", "line", ((ax, ay + r), (wing_start_x, ay + r), (0.0, 1.0), (-1.0, 0.0), False)),
        ]
        segs: List[_LoopSegment] = []
        s_acc = 0.0
        for zname, kind, args in specs:
            if kind == "line":
                p0, p1, nxy, txy, is_c = args
                seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                if seg_len <= 1e-9:
                    continue
                segs.append(
                    _LoopSegment(
                        zone_name=zname,
                        kind="line",
                        length_m=seg_len,
                        s_start_m=s_acc,
                        s_end_m=s_acc + seg_len,
                        is_corner=is_c,
                        p0=p0,
                        p1=p1,
                        normal_xy=nxy,
                        tangent_xy=txy,
                    )
                )
            else:
                cxy, rad, th0, th1, is_c = args
                seg_len = abs(th1 - th0) * rad
                segs.append(
                    _LoopSegment(
                        zone_name=zname,
                        kind="arc",
                        length_m=seg_len,
                        s_start_m=s_acc,
                        s_end_m=s_acc + seg_len,
                        is_corner=is_c,
                        center_xy=cxy,
                        radius_m=rad,
                        theta0_rad=th0,
                        theta1_rad=th1,
                    )
                )
            s_acc += seg_len
        return cls(segs, closed=False)

    def eval_segment_local(
        self,
        seg: _LoopSegment,
        local_s: float,
    ) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
        """Return (point_xy, tangent_xy, outward_normal_xy) at local_s in [0, seg.length_m]."""
        u = max(0.0, min(1.0, local_s / max(1e-12, seg.length_m)))
        if seg.kind == "line":
            x = seg.p0[0] + u * (seg.p1[0] - seg.p0[0])
            y = seg.p0[1] + u * (seg.p1[1] - seg.p0[1])
            return (x, y), seg.tangent_xy, seg.normal_xy
        theta = seg.theta0_rad + u * (seg.theta1_rad - seg.theta0_rad)
        c = math.cos(theta)
        s = math.sin(theta)
        x = seg.center_xy[0] + seg.radius_m * c
        y = seg.center_xy[1] + seg.radius_m * s
        # CCW tangent (-sin, cos), outward normal (cos, sin)
        return (x, y), (-s, c), (c, s)

    def eval_at_s(self, s_m: float) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float], _LoopSegment]:
        s_clamped = (s_m % self.total_length_m) if self.closed else max(0.0, min(self.total_length_m, s_m))
        for seg in self.segments:
            if s_clamped <= seg.s_end_m + 1e-9:
                pt, tan, nrm = self.eval_segment_local(seg, s_clamped - seg.s_start_m)
                return pt, tan, nrm, seg
        seg = self.segments[-1]
        pt, tan, nrm = self.eval_segment_local(seg, seg.length_m)
        return pt, tan, nrm, seg


def _resolve_zone_name_from_point(
    x: float,
    y: float,
    topology: ArenaTopology,
    seg_zone: str,
) -> str:
    return seg_zone


def _project_pt_to_loop_normal(
    base_pt: Tuple[float, float],
    out_normal: Tuple[float, float],
    dist_m: float,
) -> Tuple[float, float]:
    return (base_pt[0] + dist_m * out_normal[0], base_pt[1] + dist_m * out_normal[1])


def _sample_bay_quad_strip(
    loop_front: StadiumLoopCurve,
    loop_back: StadiumLoopCurve,
    s0_front: float,
    s1_front: float,
    s0_back: float,
    s1_back: float,
    n_samples: int,
    z_min_m: float,
    z_max_m: float,
) -> ExtrudedPolygonSpec:
    """Sample a continuous CCW quad-strip prism between matching stations on front and back offset loops."""
    k = max(2, n_samples)
    f_pts: List[Tuple[float, float]] = []
    b_pts: List[Tuple[float, float]] = []
    for i in range(k):
        u = i / float(k - 1)
        sf = s0_front + u * (s1_front - s0_front)
        sb = s0_back + u * (s1_back - s0_back)
        fp, _, _, _ = loop_front.eval_at_s(sf)
        bp, _, _, _ = loop_back.eval_at_s(sb)
        f_pts.append(fp)
        b_pts.append(bp)
    # Use outer arc forward + inner arc reversed so signed XY area is strictly positive CCW
    footprint = tuple(b_pts + list(reversed(f_pts)))
    return ExtrudedPolygonSpec(
        footprint_xy=footprint,
        z_min_m=z_min_m,
        z_max_m=z_max_m,
        quad_strip_n=k,
    )


def _oriented_box_overlap_2d(a: OrientedBox3D, b: OrientedBox3D, tol_m: float = 1e-4) -> bool:
    """Exact 2D Separating Axis Theorem overlap check between two XY oriented boxes."""
    if min(a.to_aabb().max_pt.z_m, b.to_aabb().max_pt.z_m) <= max(a.to_aabb().min_pt.z_m, b.to_aabb().min_pt.z_m) + tol_m:
        return False
    c_a = a.xy_corners()
    c_b = b.xy_corners()
    axes: List[Tuple[float, float]] = []
    for ob in (a, b):
        axes.append((ob.frame.x_axis.dx_m, ob.frame.x_axis.dy_m))
        axes.append((ob.frame.y_axis.dx_m, ob.frame.y_axis.dy_m))
    for ax, ay in axes:
        nrm = math.hypot(ax, ay)
        if nrm <= 1e-12:
            continue
        ux, uy = ax / nrm, ay / nrm
        pa = [px * ux + py * uy for px, py in c_a]
        pb = [px * ux + py * uy for px, py in c_b]
        if max(pa) <= min(pb) + tol_m or max(pb) <= min(pa) + tol_m:
            return False
    return True


def _build_fiba_basketball_court_stage(surface_z_m: float) -> Tuple[StageSpec, Tuple[FocalPointSpec, ...]]:
    """Build exact 28 x 15 m FIBA court (+2 m margin metadata) and court + 3.05 m ring focals."""
    hx, hy = 14.0, 7.5
    prism = ExtrudedPolygonSpec(
        footprint_xy=((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)),
        z_min_m=surface_z_m - 0.25,
        z_max_m=surface_z_m,
    )
    stage = StageSpec(
        element_id="FIBA_COURT_28x15",
        bbox=prism.to_aabb(),
        apron_center=Point3D(0.0, 0.0, surface_z_m),
        width_m=28.0,
        depth_m=15.0,
        height_m=surface_z_m,
        prism=prism,
        metadata={
            "standard": "FIBA Official Basketball Rules 2026",
            "playing_court_m": "28.0 x 15.0",
            "min_clear_boundary_m": 2.0,
            "min_total_floor_m": "32.0 x 19.0",
            "hoop_east_xyz_m": [12.425, 0.0, surface_z_m + 3.05],
            "hoop_west_xyz_m": [-12.425, 0.0, surface_z_m + 3.05],
        },
    )
    aps_z = surface_z_m + 0.05
    focals = (
        FocalPointSpec("FOCAL_CENTER_COURT", "Center Court Floor (C-Value Ref)", Point3D(0.0, 0.0, aps_z)),
        FocalPointSpec("FOCAL_SIDELINE_NORTH", "North Sideline Boundary", Point3D(0.0, hy, aps_z)),
        FocalPointSpec("FOCAL_SIDELINE_SOUTH", "South Sideline Boundary", Point3D(0.0, -hy, aps_z)),
        FocalPointSpec("FOCAL_ENDLINE_EAST", "East Baseline", Point3D(hx, 0.0, aps_z)),
        FocalPointSpec("FOCAL_ENDLINE_WEST", "West Baseline", Point3D(-hx, 0.0, aps_z)),
        FocalPointSpec("FOCAL_BASKET_EAST", "East FIBA Basket Ring (3.05 m)", Point3D(12.425, 0.0, surface_z_m + 3.05)),
        FocalPointSpec("FOCAL_BASKET_WEST", "West FIBA Basket Ring (3.05 m)", Point3D(-12.425, 0.0, surface_z_m + 3.05)),
        FocalPointSpec("FOCAL_HIGH_BALL", "Arena High-Ball Target (12.0 m)", Point3D(0.0, 0.0, surface_z_m + 12.0)),
    )
    return stage, focals


def _build_concert_end_stage(
    stage_front_x: float,
    stage_depth_m: float,
    stage_width_m: float,
    stage_height_m: float,
) -> Tuple[StageSpec, Tuple[FocalPointSpec, ...]]:
    sx0 = stage_front_x - stage_depth_m
    sx1 = stage_front_x
    hy = 0.5 * stage_width_m
    prism = ExtrudedPolygonSpec(
        footprint_xy=((sx0, -hy), (sx1, -hy), (sx1, hy), (sx0, hy)),
        z_min_m=-0.25,
        z_max_m=stage_height_m,
    )
    stage = StageSpec(
        element_id="CONCERT_END_STAGE",
        bbox=prism.to_aabb(),
        apron_center=Point3D(sx1, 0.0, stage_height_m),
        width_m=stage_width_m,
        depth_m=stage_depth_m,
        height_m=stage_height_m,
        prism=prism,
        metadata={
            "assumption_note": "Configured scenario stage geometry (not a universal fixed height).",
            "stage_front_x_m": sx1,
            "stage_rear_x_m": sx0,
        },
    )
    cx = 0.5 * (sx0 + sx1)
    aps_z = stage_height_m + 0.05
    focals = (
        FocalPointSpec("FOCAL_STAGE_APRON", "Concert Stage Front Apron", Point3D(sx1, 0.0, aps_z)),
        FocalPointSpec("FOCAL_STAGE_CENTER", "Stage Center Floor", Point3D(cx, 0.0, aps_z)),
        FocalPointSpec("FOCAL_STAGE_LEFT", "Stage Left Edge", Point3D(cx, hy * 0.85, aps_z)),
        FocalPointSpec("FOCAL_STAGE_RIGHT", "Stage Right Edge", Point3D(cx, -hy * 0.85, aps_z)),
        FocalPointSpec("FOCAL_PERFORMER_EYE", "Standing Performer Eye/Head (+1.65 m)", Point3D(cx + 1.5, 0.0, stage_height_m + 1.65)),
        FocalPointSpec("FOCAL_STAGE_HIGH", "Elevated Rig / Screen Top (+5.5 m)", Point3D(cx, 0.0, stage_height_m + 5.50)),
    )
    return stage, focals


def _solve_tier_study(
    tier: BowlTierConfig,
    ref_d1_m: float,
    stage_height_m: float,
    aps_above_surface_m: float,
    max_rake_deg: float,
    focal_width_m: float,
) -> SightlineStudyResult:
    params = SightlineParameters(
        num_rows=tier.num_rows,
        first_row_distance_m=max(1.50, ref_d1_m),
        row_tread_m=tier.row_tread_m,
        stage_height_m=stage_height_m,
        aps_height_above_stage_m=aps_above_surface_m,
        first_row_floor_elevation_m=tier.first_row_floor_z_m,
        eye_height_m=tier.eye_height_m,
        head_top_offset_m=tier.head_top_offset_m,
        target_c_value_m=tier.target_c_value_m,
        staggered=tier.staggered,
        seat_width_m=tier.seat_width_m,
        max_rake_angle_deg=max_rake_deg,
        target_focal_width_m=focal_width_m,
        provenance={"target_focal_width_m": ProvenanceTag.ASSIGNMENT_BRIEF},
    )
    if tier.constant_rise_m is not None:
        return solve_zoned_profile(
            params,
            [ZoneSpec(f"{tier.tier_id}_CONST", row_count=tier.num_rows, row_elevation_rise_m=tier.constant_rise_m, row_tread_m=tier.row_tread_m)],
        )
    return solve_isocidomal_profile(params)


def default_full_basketball_bowl_config(
    *,
    plan_id: str = "full_360_basketball_bowl",
    rows_tier1: int = 5,
    rows_tier2: int = 3,
    seat_width_m: float = 0.52,
    tread_m: float = 0.95,
    target_c_value_m: float = 0.175,
    head_top_offset_m: float = 0.10,
) -> ArenaBowlConfig:
    """Return balanced 2-tier 360-degree FIBA basketball bowl configuration."""
    t1_tread = max(0.95, tread_m)
    t2_tread = max(1.20, t1_tread + 0.25)
    tiers_list: List[BowlTierConfig] = [
        BowlTierConfig(
            tier_id="TIER_01",
            tier_index=1,
            num_rows=rows_tier1,
            first_row_offset_m=0.0,
            row_tread_m=t1_tread,
            first_row_floor_z_m=0.0,
            target_c_value_m=target_c_value_m,
            staggered=False,
            seat_width_m=seat_width_m,
            head_top_offset_m=head_top_offset_m,
            vomitory_rows=(3, 4) if rows_tier1 >= 5 else None,
        )
    ]
    if rows_tier2 > 0:
        tiers_list.append(
            BowlTierConfig(
                tier_id="TIER_02",
                tier_index=2,
                num_rows=rows_tier2,
                first_row_offset_m=rows_tier1 * t1_tread + 0.80,
                row_tread_m=t2_tread,
                first_row_floor_z_m=3.50,
                target_c_value_m=max(0.175, target_c_value_m + 0.01),
                staggered=False,
                seat_width_m=seat_width_m,
                head_top_offset_m=head_top_offset_m,
                fascia_height_m=0.25,
                balcony_railing_height_m=0.85,
                cantilever_depth_m=2.8,
            )
        )
    return ArenaBowlConfig(
        plan_id=plan_id,
        topology=ArenaTopology.FULL_360_BASKETBALL,
        court_or_stage_length_m=28.0,
        court_or_stage_width_m=15.0,
        safety_margin_m=2.0,
        loop_half_x_m=11.50,
        loop_half_y_m=5.00,
        corner_radius_base_m=6.80,
        surface_elevation_m=0.0,
        aps_height_above_surface_m=0.05,
        tiers=tuple(tiers_list),
        wheelchair_bays_count=4,
    )


def default_u_shaped_concert_bowl_config(
    *,
    plan_id: str = "u_shaped_concert_bowl",
    stage_height_m: float = 1.20,
    rows_tier1: int = 5,
    rows_tier2: int = 3,
    seat_width_m: float = 0.54,
    tread_m: float = 0.95,
    target_c_value_m: float = 0.185,
    head_top_offset_m: float = 0.10,
) -> ArenaBowlConfig:
    """Return balanced 2-tier U-shaped End-Stage Concert bowl (wings + corner + frontal zones)."""
    t1_tread = max(0.95, tread_m)
    t2_tread = max(1.20, t1_tread + 0.25)
    tiers_list: List[BowlTierConfig] = [
        BowlTierConfig(
            tier_id="TIER_01",
            tier_index=1,
            num_rows=rows_tier1,
            first_row_offset_m=0.0,
            row_tread_m=t1_tread,
            first_row_floor_z_m=0.80,
            target_c_value_m=target_c_value_m,
            staggered=False,
            seat_width_m=seat_width_m,
            head_top_offset_m=head_top_offset_m,
            vomitory_rows=(3, 4) if rows_tier1 >= 5 else None,
        )
    ]
    if rows_tier2 > 0:
        tiers_list.append(
            BowlTierConfig(
                tier_id="TIER_02",
                tier_index=2,
                num_rows=rows_tier2,
                first_row_offset_m=rows_tier1 * t1_tread + 0.80,
                row_tread_m=t2_tread,
                first_row_floor_z_m=4.30,
                target_c_value_m=max(0.175, target_c_value_m + 0.01),
                staggered=False,
                seat_width_m=seat_width_m,
                head_top_offset_m=head_top_offset_m,
                fascia_height_m=0.25,
                balcony_railing_height_m=0.85,
                cantilever_depth_m=2.6,
            )
        )
    return ArenaBowlConfig(
        plan_id=plan_id,
        topology=ArenaTopology.U_SHAPED_END_STAGE_CONCERT,
        court_or_stage_length_m=12.0,
        court_or_stage_width_m=20.0,
        safety_margin_m=2.20,
        stage_front_x_m=-8.0,
        stage_rear_limit_x_m=-20.0,
        loop_half_x_m=6.00,
        loop_half_y_m=7.50,
        corner_radius_base_m=6.50,
        surface_elevation_m=stage_height_m,
        aps_height_above_surface_m=0.05,
        tiers=tuple(tiers_list),
        wheelchair_bays_count=2,
    )


def default_center_stage_bowl_config(
    *,
    plan_id: str = "center_stage_360_bowl",
    rows_tier1: int = 4,
    seat_width_m: float = 0.54,
    tread_m: float = 0.95,
) -> ArenaBowlConfig:
    """Optional Center-Stage / In-the-Round 360-degree configuration."""
    return ArenaBowlConfig(
        plan_id=plan_id,
        topology=ArenaTopology.CENTER_STAGE_IN_THE_ROUND,
        court_or_stage_length_m=14.0,
        court_or_stage_width_m=14.0,
        safety_margin_m=2.20,
        loop_half_x_m=3.50,
        loop_half_y_m=3.50,
        corner_radius_base_m=6.00,
        surface_elevation_m=1.00,
        aps_height_above_surface_m=0.05,
        tiers=(
            BowlTierConfig(
                tier_id="TIER_01",
                tier_index=1,
                num_rows=rows_tier1,
                first_row_offset_m=0.0,
                row_tread_m=tread_m,
                first_row_floor_z_m=0.65,
                target_c_value_m=0.145,
                staggered=True,
                seat_width_m=seat_width_m,
                head_top_offset_m=0.10,
            ),
        ),
        wheelchair_bays_count=2,
    )


def _place_loop_aisles_and_bays(
    loop_ref: StadiumLoopCurve,
    aisle_width_m: float,
    max_seats_between_aisles: int,
    seat_width_m: float,
    max_outer_offset_m: float,
) -> Tuple[Tuple[float, ...], List[Tuple[float, float]]]:
    """Choose radial aisle center arc-lengths along loop_ref so bays respect max_seats_between_aisles."""
    # Evaluate required aisle count so even the outermost row respects max_seats_between_aisles
    scale_factor = (loop_ref.total_length_m + 2.0 * math.pi * max_outer_offset_m) / max(1e-6, loop_ref.total_length_m)
    max_bay_arc_inner = max(2.5, (max_seats_between_aisles * seat_width_m) / max(1.0, scale_factor))
    # Prefer balanced even count around full loop (min 8 for 360, min 5 for U-shape)
    min_aisles = 8 if loop_ref.closed else 5
    n_bays = max(min_aisles, int(math.ceil(loop_ref.total_length_m / max_bay_arc_inner)))
    if loop_ref.closed:
        # Ensure divisible by 4 when convenient for symmetric quad aisles
        n_bays = max(8, ((n_bays + 3) // 4) * 4)

    if loop_ref.closed:
        step = loop_ref.total_length_m / float(n_bays)
        aisle_s = tuple((i + 0.5) * step for i in range(n_bays))
        bays: List[Tuple[float, float]] = []
        for i in range(n_bays):
            s0 = aisle_s[i]
            s1 = aisle_s[(i + 1) % n_bays]
            if s1 < s0:
                s1 += loop_ref.total_length_m
            bays.append((s0, s1))
        return aisle_s, bays

    # Open U-loop: end-aisles slightly inset from wing ends, intermediate aisles evenly spaced
    step = loop_ref.total_length_m / float(n_bays)
    aisle_s = tuple(i * step for i in range(1, n_bays))
    bays = []
    anchors = [0.0] + list(aisle_s) + [loop_ref.total_length_m]
    for i in range(len(anchors) - 1):
        bays.append((anchors[i], anchors[i + 1]))
    return aisle_s, bays


def build_arena_bowl_scene(config: ArenaBowlConfig) -> SightlineScenePlan:
    """Build a complete, continuous, validated multi-tier 360-deg or U-shaped arena scene."""
    if not config.tiers:
        raise ValueError("ArenaBowlConfig requires at least one BowlTierConfig.")

    if config.topology == ArenaTopology.FULL_360_BASKETBALL:
        stage, focals = _build_fiba_basketball_court_stage(config.surface_elevation_m)
        primary_focal = focals[0]
        closed_loop = True
        wing_start_x = 0.0
        layout_topo_name = "full_360_bowl"
    elif config.topology == ArenaTopology.U_SHAPED_END_STAGE_CONCERT:
        s_front_x = config.stage_front_x_m if config.stage_front_x_m is not None else -8.0
        stage, focals = _build_concert_end_stage(
            stage_front_x=s_front_x,
            stage_depth_m=config.court_or_stage_length_m,
            stage_width_m=config.court_or_stage_width_m,
            stage_height_m=config.surface_elevation_m,
        )
        primary_focal = focals[0]
        closed_loop = False
        wing_start_x = s_front_x + 1.0  # All wing seating starts >= 1 m forward of stage front apron!
        layout_topo_name = "u_shaped_end_stage"
    else:
        stage, focals = _build_concert_end_stage(
            stage_front_x=0.5 * config.court_or_stage_length_m,
            stage_depth_m=config.court_or_stage_length_m,
            stage_width_m=config.court_or_stage_width_m,
            stage_height_m=config.surface_elevation_m,
        )
        stage = replace(stage, element_id="CENTER_STAGE_01", apron_center=Point3D(0.0, 0.0, config.surface_elevation_m))
        focals = (
            FocalPointSpec("FOCAL_CENTER_STAGE", "Center Stage Focus", Point3D(0.0, 0.0, config.surface_elevation_m + 0.05)),
            FocalPointSpec("FOCAL_PERFORMER_EYE", "Standing Performer Eye", Point3D(0.0, 0.0, config.surface_elevation_m + 1.65)),
        ) + focals[2:]
        primary_focal = focals[0]
        closed_loop = True
        wing_start_x = 0.0
        layout_topo_name = "center_stage_360"

    def _make_loop(radius_offset: float) -> StadiumLoopCurve:
        if closed_loop:
            return StadiumLoopCurve.closed_rounded_rect(config.loop_half_x_m, config.loop_half_y_m, config.corner_radius_base_m + radius_offset)
        return StadiumLoopCurve.u_shaped_open_east(wing_start_x, config.loop_half_x_m, config.loop_half_y_m, config.corner_radius_base_m + radius_offset)

    # Compute distance from governing near floor/stage boundary focals as Phase 1 D1 anchor
    base_loop = _make_loop(0.0)
    low_focals = [f.point for f in focals if f.point.z_m <= config.surface_elevation_m + 0.50] or [primary_focal.point]
    ref_d1_min = max(
        5.0,
        min(
            math.hypot(pt[0] - fp.x_m, pt[1] - fp.y_m)
            for seg in base_loop.segments
            for u_s in (0.1, 0.5, 0.9)
            for pt in [base_loop.eval_segment_local(seg, u_s * seg.length_m)[0]]
            for fp in low_focals
        ),
    )

    all_platforms: List[RowPlatformSpec] = []
    all_aisles: List[AisleSpec] = []
    all_seats: List[SeatInstance] = []
    all_rays: List[SightlineRaySpec] = []
    all_omitted: List[OmittedSeatRecord] = []
    all_vomitories: List[VomitorySpec] = []
    all_overhangs: List[OverhangSoffitSpec] = []
    all_issues: List[GeometryValidationIssue] = []
    all_warnings: List[str] = []

    ordered_tiers = sorted(config.tiers, key=lambda t: t.tier_index)
    primary_study: Optional[SightlineStudyResult] = None
    prev_tier_max_r_back = 0.0
    prev_tier_seats: List[SeatInstance] = []
    requested_total = 0

    for tier in ordered_tiers:
        t_off_start = tier.first_row_offset_m
        study = _solve_tier_study(
            tier,
            ref_d1_m=ref_d1_min + t_off_start + tier.row_tread_m - 0.25,
            stage_height_m=config.surface_elevation_m,
            aps_above_surface_m=config.aps_height_above_surface_m,
            max_rake_deg=config.max_rake_angle_deg,
            focal_width_m=config.court_or_stage_width_m,
        )
        if primary_study is None:
            primary_study = study
        all_warnings.extend(f"[{tier.tier_id}] {w}" for w in study.warnings)

        # Reference inner curve for this tier
        t_outer_span = tier.num_rows * tier.row_tread_m
        tier_inner_loop = _make_loop(t_off_start)
        aisle_s_list, bay_spans = _place_loop_aisles_and_bays(
            tier_inner_loop,
            tier.aisle_width_m,
            tier.max_seats_between_aisles,
            tier.seat_width_m,
            t_outer_span,
        )

        # Pick central vomitory aisle if requested
        vom_aisle_idx = len(aisle_s_list) // 2 if (tier.vomitory_rows and aisle_s_list) else None
        vom_rows = tier.vomitory_rows

        # Precompute row offset loops & aisle corridors
        slab_thick = 0.20
        seat_pan_h = 0.45
        seat_h = 0.85
        rear_clear = 0.05
        eye_off_back = 0.25
        half_aisle = 0.5 * tier.aisle_width_m

        # Build aisle stair steps & landings
        aisle_landings_by_idx: Dict[int, List[AisleLandingSpec]] = {i: [] for i in range(len(aisle_s_list))}
        aisle_steps_by_idx: Dict[int, List[AisleStepSpec]] = {i: [] for i in range(len(aisle_s_list))}

        row_front_loops: List[StadiumLoopCurve] = [_make_loop(t_off_start + r_idx * tier.row_tread_m) for r_idx in range(tier.num_rows)]
        row_back_loops: List[StadiumLoopCurve] = [_make_loop(t_off_start + (r_idx + 1) * tier.row_tread_m) for r_idx in range(tier.num_rows)]

        # Aisle steps along normal rays (right-handed Frame3D: x_axis × y_axis = +z)
        for a_idx, s_ref in enumerate(aisle_s_list):
            p_ref, _, n_ref, seg_ref = tier_inner_loop.eval_at_s(s_ref)
            tan_ref = (n_ref[1], -n_ref[0])
            frame_base = Frame3D(
                origin=Point3D(p_ref[0], p_ref[1], 0.0),
                x_axis=Vector3D(tan_ref[0], tan_ref[1], 0.0),
                y_axis=Vector3D(n_ref[0], n_ref[1], 0.0),
                z_axis=Vector3D(0.0, 0.0, 1.0),
            )
            r0_z = study.rows[0].floor_elevation_global_m
            ld0_c = _project_pt_to_loop_normal(p_ref, n_ref, 0.5 * tier.row_tread_m)
            ld0_pt = Point3D(ld0_c[0], ld0_c[1], r0_z - 0.5 * slab_thick)
            ld0_ob = OrientedBox3D(
                center=ld0_pt,
                frame=replace(frame_base, origin=ld0_pt),
                size_x_m=tier.aisle_width_m,
                size_y_m=tier.row_tread_m,
                size_z_m=slab_thick,
            )
            aid = f"{tier.tier_id}_AISLE_{a_idx + 1:02d}"
            aisle_landings_by_idx[a_idx].append(
                AisleLandingSpec(
                    element_id=f"{aid}_LANDING_R01",
                    aisle_id=aid,
                    row_number=1,
                    floor_z_m=r0_z,
                    slab_thickness_m=slab_thick,
                    bbox=ld0_ob.to_aabb(),
                    oriented_box=ld0_ob,
                    tier_id=tier.tier_id,
                    tier_index=tier.tier_index,
                )
            )
            for r_idx in range(1, tier.num_rows):
                row = study.rows[r_idx]
                prev_z = study.rows[r_idx - 1].floor_elevation_global_m
                decomp = row.aisle_steps
                if not decomp.feasible or decomp.aisle_steps_per_row is None:
                    all_issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.INFEASIBLE_STAIR,
                            element_id=aid,
                            message=f"Row {row.row_number} infeasible aisle step: {decomp.reason}",
                        )
                    )
                    continue
                k_steps = decomp.aisle_steps_per_row
                if k_steps == 0:
                    sc_xy = _project_pt_to_loop_normal(p_ref, n_ref, (r_idx + 0.5) * tier.row_tread_m)
                    sc_pt = Point3D(sc_xy[0], sc_xy[1], row.floor_elevation_global_m - 0.5 * slab_thick)
                    ld_ob = OrientedBox3D(
                        center=sc_pt,
                        frame=replace(frame_base, origin=sc_pt),
                        size_x_m=tier.aisle_width_m,
                        size_y_m=tier.row_tread_m,
                        size_z_m=slab_thick,
                    )
                    aisle_landings_by_idx[a_idx].append(
                        AisleLandingSpec(
                            element_id=f"{aid}_LANDING_R{row.row_number:02d}",
                            aisle_id=aid,
                            row_number=row.row_number,
                            floor_z_m=row.floor_elevation_global_m,
                            slab_thickness_m=slab_thick,
                            bbox=ld_ob.to_aabb(),
                            oriented_box=ld_ob,
                            tier_id=tier.tier_id,
                            tier_index=tier.tier_index,
                        )
                    )
                else:
                    going = tier.row_tread_m / float(k_steps)
                    riser = (row.floor_elevation_global_m - prev_z) / float(k_steps)
                    for st_i in range(1, k_steps + 1):
                        d_mid = r_idx * tier.row_tread_m + (st_i - 0.5) * going
                        z_top = prev_z + st_i * riser
                        s_bot = z_top - riser - slab_thick
                        st_h = z_top - s_bot
                        st_xy = _project_pt_to_loop_normal(p_ref, n_ref, d_mid)
                        st_pt = Point3D(st_xy[0], st_xy[1], 0.5 * (s_bot + z_top))
                        st_ob = OrientedBox3D(
                            center=st_pt,
                            frame=replace(frame_base, origin=st_pt),
                            size_x_m=tier.aisle_width_m,
                            size_y_m=going,
                            size_z_m=st_h,
                        )
                        aisle_steps_by_idx[a_idx].append(
                            AisleStepSpec(
                                element_id=f"{aid}_STEP_R{row.row_number:02d}_{st_i:02d}",
                                aisle_id=aid,
                                row_number=row.row_number,
                                step_index=st_i,
                                is_intermediate=(st_i < k_steps),
                                riser_m=riser,
                                going_m=going,
                                bbox=st_ob.to_aabb(),
                                oriented_box=st_ob,
                                tier_id=tier.tier_id,
                                tier_index=tier.tier_index,
                            )
                        )

            all_boxes = [ld.bbox for ld in aisle_landings_by_idx[a_idx]] + [st.bbox for st in aisle_steps_by_idx[a_idx]]
            all_aisles.append(
                AisleSpec(
                    element_id=aid,
                    x_min_m=min(b.min_pt.x_m for b in all_boxes) if all_boxes else p_ref[0] - half_aisle,
                    x_max_m=max(b.max_pt.x_m for b in all_boxes) if all_boxes else p_ref[0] + half_aisle,
                    width_m=tier.aisle_width_m,
                    y_start_m=min(b.min_pt.y_m for b in all_boxes) if all_boxes else p_ref[1] - half_aisle,
                    y_end_m=max(b.max_pt.y_m for b in all_boxes) if all_boxes else p_ref[1] + half_aisle,
                    steps=tuple(aisle_steps_by_idx[a_idx]),
                    landings=tuple(aisle_landings_by_idx[a_idx]),
                    frame=frame_base,
                    tier_id=tier.tier_id,
                    tier_index=tier.tier_index,
                    metadata={"zone": seg_ref.zone_name, "s_ref_m": round(s_ref, 3)},
                )
            )

        # Vomitory cheek walls along vom_aisle_idx
        vom_wall_oboxes: List[OrientedBox3D] = []
        if vom_aisle_idx is not None and vom_rows is not None:
            vr0, vr1 = vom_rows
            if 1 <= vr0 <= vr1 <= tier.num_rows:
                s_ref = aisle_s_list[vom_aisle_idx]
                p_ref, _, n_ref, _ = tier_inner_loop.eval_at_s(s_ref)
                tan_ref = (n_ref[1], -n_ref[0])
                aid = f"{tier.tier_id}_AISLE_{vom_aisle_idx + 1:02d}"
                d_start = (vr0 - 1) * tier.row_tread_m
                d_end = vr1 * tier.row_tread_m
                d_mid = 0.5 * (d_start + d_end)
                z_base = study.rows[vr0 - 1].floor_elevation_global_m
                wall_h = 0.85
                wall_t = 0.25
                open_w = max(tier.aisle_width_m + 0.40, tier.vomitory_opening_width_m)
                lat_off = 0.5 * open_w + 0.5 * wall_t

                def _make_v_box(lx: float, ly: float, z0: float, sx: float, sy: float, sz: float) -> OrientedBox3D:
                    wx = p_ref[0] + lx * tan_ref[0] + ly * n_ref[0]
                    wy = p_ref[1] + lx * tan_ref[1] + ly * n_ref[1]
                    pt = Point3D(wx, wy, z0 + 0.5 * sz)
                    frm = Frame3D(
                        origin=pt,
                        x_axis=Vector3D(tan_ref[0], tan_ref[1], 0.0),
                        y_axis=Vector3D(n_ref[0], n_ref[1], 0.0),
                        z_axis=Vector3D(0.0, 0.0, 1.0),
                    )
                    return OrientedBox3D(center=pt, frame=frm, size_x_m=sx, size_y_m=sy, size_z_m=sz)

                lc = _make_v_box(-lat_off, d_mid, z_base, wall_t, d_end - d_start, wall_h)
                rc = _make_v_box(+lat_off, d_mid, z_base, wall_t, d_end - d_start, wall_h)
                rm = _make_v_box(0.0, d_mid, z_base - 0.15, open_w, d_end - d_start, 0.15)
                vom_wall_oboxes.extend([lc, rc])
                v_pts = list(lc.corners_8()) + list(rc.corners_8()) + list(rm.corners_8())
                all_vomitories.append(
                    VomitorySpec(
                        element_id=f"{tier.tier_id}_VOMITORY_01",
                        aisle_id=aid,
                        start_row=vr0,
                        end_row=vr1,
                        opening_width_m=open_w,
                        opening_height_m=2.40,
                        left_cheek_obox=lc,
                        right_cheek_obox=rc,
                        floor_ramp_obox=rm,
                        bbox=BoundingBox3D(
                            min_pt=Point3D(min(p.x_m for p in v_pts), min(p.y_m for p in v_pts), min(p.z_m for p in v_pts)),
                            max_pt=Point3D(max(p.x_m for p in v_pts), max(p.y_m for p in v_pts), max(p.z_m for p in v_pts)),
                        ),
                        tier_id=tier.tier_id,
                        tier_index=tier.tier_index,
                    )
                )

        # Build continuous stepped bay platforms and place non-overlapping seats along each row loop
        tier_seats: List[SeatInstance] = []
        for r_idx, row in enumerate(study.rows):
            f_loop = row_front_loops[r_idx]
            b_loop = row_back_loops[r_idx]
            ratio_f = f_loop.total_length_m / max(1e-9, tier_inner_loop.total_length_m)
            ratio_b = b_loop.total_length_m / max(1e-9, tier_inner_loop.total_length_m)
            r_seat_off = tier.row_tread_m - rear_clear - 0.5 * tier.seat_depth_m
            s_seat_loop = _make_loop(t_off_start + r_idx * tier.row_tread_m + r_seat_off)
            ratio_s = s_seat_loop.total_length_m / max(1e-9, tier_inner_loop.total_length_m)

            # Seat inner-front radius offset along corners prevents curved seat-corner collisions
            row_floor_z = row.floor_elevation_global_m
            row_eye_z = row_floor_z + tier.eye_height_m
            row_crown_z = row_eye_z + tier.head_top_offset_m
            is_stagger = tier.staggered and (row.row_number % 2 == 0)

            for bay_idx, (sb0_ref, sb1_ref) in enumerate(bay_spans, start=1):
                has_left_aisle = closed_loop or (bay_idx > 1)
                has_right_aisle = closed_loop or (bay_idx < len(bay_spans))
                trim_l = (half_aisle + 0.02) if has_left_aisle else 0.15
                trim_r = (half_aisle + 0.02) if has_right_aisle else 0.15

                sf0 = sb0_ref * ratio_f + trim_l
                sf1 = sb1_ref * ratio_f - trim_r
                sb0 = sb0_ref * ratio_b + trim_l
                sb1 = sb1_ref * ratio_b - trim_r
                if sf1 - sf0 <= 0.40 or sb1 - sb0 <= 0.40:
                    continue

                plat_prism = _sample_bay_quad_strip(
                    f_loop, b_loop, sf0, sf1, sb0, sb1,
                    n_samples=8, z_min_m=row_floor_z - slab_thick, z_max_m=row_floor_z,
                )
                plat_bb = plat_prism.to_aabb()
                _, _, _, mid_seg = f_loop.eval_at_s(0.5 * (sf0 + sf1))
                all_platforms.append(
                    RowPlatformSpec(
                        element_id=f"{tier.tier_id}_R{row.row_number:02d}_B{bay_idx:02d}_PLATFORM",
                        row_number=row.row_number,
                        y_front_m=plat_bb.min_pt.y_m,
                        y_back_m=plat_bb.max_pt.y_m,
                        floor_z_m=row_floor_z,
                        slab_thickness_m=slab_thick,
                        row_elevation_rise_m=row.row_elevation_rise_m,
                        bbox=plat_bb,
                        bay_index=bay_idx,
                        bay_side=mid_seg.zone_name,
                        prism=plat_prism,
                        tier_id=tier.tier_id,
                        tier_index=tier.tier_index,
                        metadata={
                            "tread_m": tier.row_tread_m,
                            "zone": mid_seg.zone_name,
                            "rake_angle_deg": round(row.rake_angle_deg, 4),
                        },
                    )
                )

                # Distribute seats cleanly along s_seat_loop inside bay bounds
                ss0 = sb0_ref * ratio_s + (trim_l + 0.30 * tier.seat_width_m)
                ss1 = sb1_ref * ratio_s - (trim_r + 0.30 * tier.seat_width_m)
                span_s = ss1 - ss0
                if span_s < tier.seat_width_m:
                    continue

                # Extra pitch guard on tight corners so rear corners never collide
                eff_pitch = tier.seat_width_m + 0.04
                if mid_seg.is_corner:
                    r_c = max(2.0, config.corner_radius_base_m + t_off_start + r_idx * tier.row_tread_m)
                    eff_pitch = tier.seat_width_m * ((r_c + tier.seat_depth_m) / max(1.0, r_c - 0.5 * tier.seat_depth_m)) + 0.03

                n_seats = max(1, int(math.floor(span_s / eff_pitch)))
                stagger_shift = (0.5 * eff_pitch) if (is_stagger and n_seats > 1) else 0.0
                actual_step = span_s / float(n_seats)

                for s_i in range(n_seats):
                    s_pos = ss0 + (s_i + 0.5) * actual_step + (stagger_shift if s_i == 0 and stagger_shift > 0 else 0.0)
                    if s_i > 0 and stagger_shift > 0:
                        s_pos = ss0 + (s_i + 0.5) * (span_s - stagger_shift) / float(max(1, n_seats - 1)) + stagger_shift
                    if is_stagger and n_seats > 1:
                        # Place n_seats - 1 cleanly centered in half-shifted slots
                        if s_i == n_seats - 1:
                            continue
                        s_pos = ss0 + (s_i + 1.0) * (span_s / float(n_seats))

                    requested_total += 1
                    pt_xy, tan_xy, nrm_xy, seg_info = s_seat_loop.eval_at_s(s_pos)

                    # Orient seat: perpendicular inward (-nrm_xy) on closed bowls; smooth toward stage center on U-wings
                    fx, fy = -nrm_xy[0], -nrm_xy[1]
                    if config.topology == ArenaTopology.U_SHAPED_END_STAGE_CONCERT and seg_info.zone_name in ("WING_NORTH", "WING_SOUTH"):
                        # Slight ergonomic angle (22 deg toward stage center) while keeping row line clean
                        to_stage_x = primary_focal.point.x_m - pt_xy[0]
                        to_stage_y = primary_focal.point.y_m - pt_xy[1]
                        nrm_st = math.hypot(to_stage_x, to_stage_y)
                        if nrm_st > 1e-6:
                            sx, sy = to_stage_x / nrm_st, to_stage_y / nrm_st
                            # Blend 35% toward stage center so chairs stay clean on steps without neighbor collision
                            bx = 0.72 * fx + 0.28 * sx
                            by = 0.72 * fy + 0.28 * sy
                            bn = math.hypot(bx, by)
                            if bn > 1e-6:
                                fx, fy = bx / bn, by / bn

                    # Frame3D: +x right of spectator, +y backward (opposite view), +z up
                    seat_y_axis = Vector3D(-fx, -fy, 0.0)
                    seat_x_axis = Vector3D(-fy, fx, 0.0)  # right-hand X = Y_back x Z? Wait: X=(fx_right), X x Y_back = Z -> (+fy, -fx, 0)
                    # Check right-handedness: X=(fx_r, fy_r), Y=(-fx, -fy): X_x*Y_y - X_y*Y_x = +1
                    # (+fy)*(-fy) - (-fx)*(-fx) = -(fy^2+fx^2) = -1 (left-handed)! So X = (-fy, fx) gives (-fy)(-fy)-(fx)(-fx) = +1? Wait:
                    # X=(-fy, fx), Y=(-fx, -fy): Xx*Yy - Xy*Yx = (-fy)*(-fy) - (fx)*(-fx) = fy^2 + fx^2 = +1! YES right-handed!
                    seat_x_axis = Vector3D(-fy, fx, 0.0)
                    z_axis = Vector3D(0.0, 0.0, 1.0)

                    seat_c = Point3D(pt_xy[0], pt_xy[1], row_floor_z + 0.5 * seat_pan_h)
                    eye_pt = Point3D(pt_xy[0], pt_xy[1], row_eye_z)
                    head_top_pt = Point3D(pt_xy[0], pt_xy[1], row_crown_z)
                    seat_frame = Frame3D(origin=seat_c, x_axis=seat_x_axis, y_axis=seat_y_axis, z_axis=z_axis)
                    seat_obox = OrientedBox3D(
                        center=Point3D(pt_xy[0], pt_xy[1], row_floor_z + 0.5 * seat_h),
                        frame=Frame3D(origin=Point3D(pt_xy[0], pt_xy[1], row_floor_z + 0.5 * seat_h), x_axis=seat_x_axis, y_axis=seat_y_axis, z_axis=z_axis),
                        size_x_m=tier.seat_width_m,
                        size_y_m=tier.seat_depth_m,
                        size_z_m=seat_h,
                    )

                    # Check vomitory wall collision (carve out seats intersecting vomitory portal)
                    vom_hit = any(_oriented_box_overlap_2d(seat_obox, vb) for vb in vom_wall_oboxes)
                    sid = f"{tier.tier_id}_R{row.row_number:02d}_B{bay_idx:02d}_S{s_i + 1:02d}"
                    if vom_hit:
                        all_omitted.append(
                            OmittedSeatRecord(
                                seat_id=sid,
                                row_number=row.row_number,
                                bay_index=bay_idx,
                                bay_side=seg_info.zone_name,
                                seat_index_in_bay=s_i + 1,
                                reason="Carved for vomitory cheek wall / portal clearance",
                                policy_flag="VOMITORY_CLEARANCE",
                                nominal_x_center_m=pt_xy[0],
                                metadata={"zone": seg_info.zone_name, "tier_id": tier.tier_id},
                            )
                        )
                        continue

                    head_obox = OrientedBox3D(
                        center=eye_pt,
                        frame=Frame3D(origin=eye_pt, x_axis=seat_x_axis, y_axis=seat_y_axis, z_axis=z_axis),
                        size_x_m=0.18,
                        size_y_m=0.20,
                        size_z_m=2.0 * tier.head_top_offset_m,
                    )
                    head_spec = HeadObstacleSpec(
                        element_id=f"HEAD_{sid}",
                        seat_id=sid,
                        row_number=row.row_number,
                        center=eye_pt,
                        width_m=0.18,
                        depth_m=0.20,
                        height_m=2.0 * tier.head_top_offset_m,
                        crown_z_m=row_crown_z,
                        bbox=head_obox.to_aabb(),
                        oriented_box=head_obox,
                        metadata={
                            "tier_id": tier.tier_id,
                            "tier_index": tier.tier_index,
                            "zone": seg_info.zone_name,
                            "finished_floor_z_m": row_floor_z,
                            "head_top_z_m": row_crown_z,
                        },
                    )
                    seat_inst = SeatInstance(
                        element_id=f"SEAT_{sid}",
                        seat_id=sid,
                        row_number=row.row_number,
                        bay_index=bay_idx,
                        bay_side=seg_info.zone_name,
                        seat_index_in_bay=s_i + 1,
                        stagger_offset_m=0.5 * tier.seat_width_m if is_stagger else 0.0,
                        seat_center=seat_c,
                        eye_point=eye_pt,
                        seat_bbox=seat_obox.to_aabb(),
                        head_obstacle=head_spec,
                        analytical_c_prev_row_m=row.c_value_prev_row_m,
                        analytical_c_two_rows_ahead_m=row.c_value_two_rows_ahead_m,
                        frame=seat_frame,
                        seat_oriented_box=seat_obox,
                        tier_id=tier.tier_id,
                        tier_index=tier.tier_index,
                        metadata={
                            "zone": seg_info.zone_name,
                            "is_corner": seg_info.is_corner,
                            "finished_floor_z_m": round(row_floor_z, 5),
                            "eye_height_m": round(tier.eye_height_m, 4),
                            "head_top_offset_m": round(tier.head_top_offset_m, 4),
                            "head_top_xyz": [round(head_top_pt.x_m, 5), round(head_top_pt.y_m, 5), round(head_top_pt.z_m, 5)],
                            "loop_s_m": round(s_pos, 4),
                            "tier_id": tier.tier_id,
                            "tier_index": tier.tier_index,
                        },
                    )
                    tier_seats.append(seat_inst)
                    all_seats.append(seat_inst)

                    dx = primary_focal.point.x_m - eye_pt.x_m
                    dy = primary_focal.point.y_m - eye_pt.y_m
                    dz = primary_focal.point.z_m - eye_pt.z_m
                    ray_len = math.sqrt(dx * dx + dy * dy + dz * dz)
                    horiz_len = math.hypot(dx, dy)
                    cos_h = max(-1.0, min(1.0, (dx * fx + dy * fy) / max(1e-12, horiz_len)))
                    all_rays.append(
                        SightlineRaySpec(
                            element_id=f"RAY_{sid}_TO_{primary_focal.element_id}",
                            seat_id=sid,
                            row_number=row.row_number,
                            focal_point_id=primary_focal.element_id,
                            origin_eye=eye_pt,
                            target_focal=primary_focal.point,
                            length_m=ray_len,
                            horizontal_angle_from_axis_deg=math.degrees(math.acos(cos_h)),
                            vertical_angle_deg=math.degrees(math.atan2(dz, horiz_len)),
                            metadata={"zone": seg_info.zone_name, "tier_id": tier.tier_id},
                        )
                    )

        # Build continuous upper-tier cantilever soffit + fascia + railing if tier_index > 1
        if tier.tier_index > 1:
            z_up_fl = study.rows[0].floor_elevation_global_m
            z_slab_bot = z_up_fl - slab_thick
            z_sof_bot = z_slab_bot - tier.soffit_thickness_m
            oh_front_loop = row_front_loops[0]
            oh_back_loop = _make_loop(t_off_start + tier.cantilever_depth_m)
            oh_fascia_in = _make_loop(max(-0.5, t_off_start - 0.12))
            oh_fascia_out = _make_loop(t_off_start + 0.12)
            oh_rail_in = _make_loop(t_off_start + 0.02)
            oh_rail_out = _make_loop(t_off_start + 0.10)

            sof_prism = _sample_bay_quad_strip(
                oh_front_loop, oh_back_loop, 0.0, oh_front_loop.total_length_m, 0.0, oh_back_loop.total_length_m,
                n_samples=32, z_min_m=z_sof_bot, z_max_m=z_slab_bot,
            )
            fas_prism = _sample_bay_quad_strip(
                oh_fascia_in, oh_fascia_out, 0.0, oh_fascia_in.total_length_m, 0.0, oh_fascia_out.total_length_m,
                n_samples=32, z_min_m=z_sof_bot, z_max_m=z_up_fl + tier.fascia_height_m,
            )
            rail_prism = _sample_bay_quad_strip(
                oh_rail_in, oh_rail_out, 0.0, oh_rail_in.total_length_m, 0.0, oh_rail_out.total_length_m,
                n_samples=32, z_min_m=z_up_fl + tier.fascia_height_m, z_max_m=z_up_fl + tier.balcony_railing_height_m,
            )
            bbs = [sof_prism.to_aabb(), fas_prism.to_aabb(), rail_prism.to_aabb()]
            oh_bb = BoundingBox3D(
                min_pt=Point3D(min(b.min_pt.x_m for b in bbs), min(b.min_pt.y_m for b in bbs), min(b.min_pt.z_m for b in bbs)),
                max_pt=Point3D(max(b.max_pt.x_m for b in bbs), max(b.max_pt.y_m for b in bbs), max(b.max_pt.z_m for b in bbs)),
            )
            all_overhangs.append(
                OverhangSoffitSpec(
                    element_id=f"{tier.tier_id}_OVERHANG_SOFFIT",
                    upper_tier_id=tier.tier_id,
                    upper_tier_index=tier.tier_index,
                    soffit_prism=sof_prism,
                    fascia_prism=fas_prism,
                    railing_prism=rail_prism,
                    min_soffit_z_m=z_sof_bot,
                    overhang_depth_m=max(0.0, prev_tier_max_r_back - t_off_start),
                    bbox=oh_bb,
                    metadata={"t_off_start_m": t_off_start, "glazed_transparent_railing": True},
                )
            )
            # Check headroom under overhang above lower tier rear seats
            for ls in prev_tier_seats:
                ls_row_offset = (ls.row_number - 1) * ordered_tiers[0].row_tread_m
                if ls_row_offset >= t_off_start - 0.5:
                    hd = z_sof_bot - float(ls.metadata.get("finished_floor_z_m", ls.seat_bbox.min_pt.z_m))
                    if hd < config.min_overhang_headroom_m:
                        all_issues.append(
                            GeometryValidationIssue(
                                severity=ValidationSeverity.ERROR,
                                category=ValidationCategory.OVERHANG_CLASH,
                                element_id=ls.element_id,
                                message=f"Insufficient headroom ({hd:.3f} m < {config.min_overhang_headroom_m:.2f} m) under {tier.tier_id} soffit.",
                            )
                        )

        prev_tier_max_r_back = t_off_start + t_outer_span
        prev_tier_seats = tier_seats

    assert primary_study is not None
    cap = CapacitySummary.from_scene_data(requested_total, tuple(all_seats), tuple(all_omitted))
    dummy_layout_cfg = SeatingLayoutConfig(
        seats_per_bay=ordered_tiers[0].max_seats_between_aisles,
        num_bays=2,
        aisle_width_m=ordered_tiers[0].aisle_width_m,
        seat_depth_m=ordered_tiers[0].seat_depth_m,
        stage_width_m=config.court_or_stage_width_m,
        stage_depth_m=config.court_or_stage_length_m,
    )

    provisional = SightlineScenePlan(
        plan_id=config.plan_id,
        unit_system="Meters",
        coordinate_convention=COORDINATE_CONVENTION_SUMMARY,
        layout_config=dummy_layout_cfg,
        study_result=primary_study,
        stage=stage,
        focal_points=focals,
        row_platforms=tuple(all_platforms),
        aisles=tuple(all_aisles),
        seats=tuple(all_seats),
        rays=tuple(all_rays),
        geometry_issues=tuple(all_issues),
        analytical_sightline_warnings=tuple(all_warnings),
        is_geometry_valid=(not any(i.severity == ValidationSeverity.ERROR for i in all_issues)),
        assumptions_disclaimer=(
            "Full Arena Bowl Generator builds continuous G1 parallel-offset seating loops around courts/stages.",
            "Head crown & anthropometric eye dimensions remain configurable baselines requiring AHJ verification.",
        ),
        omitted_seats=tuple(all_omitted),
        capacity_summary=cap,
        layout_topology=layout_topo_name,
        tier_id=ordered_tiers[-1].tier_id,
        tier_index=ordered_tiers[-1].tier_index,
        vomitories=tuple(all_vomitories),
        overhang_soffits=tuple(all_overhangs),
        sector_id=layout_topo_name.upper(),
    )

    # Attach accessible wheelchair bays symmetrically around Tier 1
    scene = provisional
    if config.wheelchair_bays_count > 0:
        t1_rows = sorted({s.row_number for s in scene.seats if s.tier_id == "TIER_01"})
        if t1_rows:
            anchor_r = t1_rows[-1]
            bays_avail = sorted({s.bay_index for s in scene.seats if s.tier_id == "TIER_01" and s.row_number == anchor_r})
            if bays_avail:
                stride = max(1, len(bays_avail) // config.wheelchair_bays_count)
                chosen = [bays_avail[i * stride] for i in range(min(config.wheelchair_bays_count, len(bays_avail)))]
                wc_cfgs = [
                    WheelchairBayConfig(
                        row_number=anchor_r,
                        bay_index=b_i,
                        tier_id="TIER_01",
                        deck_width_m=config.wheelchair_deck_width_m,
                        deck_depth_m=config.wheelchair_deck_depth_m,
                        target_c_value_m=ordered_tiers[0].target_c_value_m,
                    )
                    for b_i in chosen
                ]
                scene = attach_wheelchair_bays(scene, wc_cfgs)

    # Run independent full-bowl topological & overlap validation
    extra_issues = validate_arena_bowl_scene(scene, config)
    merged_issues = tuple(list(scene.geometry_issues) + extra_issues)
    return replace(
        scene,
        geometry_issues=merged_issues,
        is_geometry_valid=(not any(i.severity == ValidationSeverity.ERROR for i in merged_issues)),
    )


def validate_arena_bowl_scene(
    scene: SightlineScenePlan,
    config: ArenaBowlConfig,
) -> List[GeometryValidationIssue]:
    """Validate 360/U-shape coverage, seat OBB non-overlap, orientation, & rear limits."""
    issues: List[GeometryValidationIssue] = []
    zones_present = {str(s.metadata.get("zone", s.bay_side)) for s in scene.seats}

    if config.topology == ArenaTopology.FULL_360_BASKETBALL:
        required_zones = {
            "SIDELINE_NORTH", "SIDELINE_SOUTH", "ENDLINE_EAST", "ENDLINE_WEST",
            "CORNER_NE", "CORNER_NW", "CORNER_SE", "CORNER_SW",
        }
        missing = sorted(required_zones - zones_present)
        if missing:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.ROW_ORDER_ERROR,
                    element_id=scene.plan_id,
                    message=f"360-degree Basketball bowl missing zones: {missing}.",
                )
            )
    elif config.topology == ArenaTopology.U_SHAPED_END_STAGE_CONCERT:
        required_u = {"FRONT_EAST", "WING_NORTH", "WING_SOUTH", "CORNER_NE", "CORNER_SE"}
        missing_u = sorted(required_u - zones_present)
        if missing_u:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.ROW_ORDER_ERROR,
                    element_id=scene.plan_id,
                    message=f"U-shaped Concert bowl missing zones: {missing_u}.",
                )
            )
        rear_limit = config.stage_front_x_m if config.stage_front_x_m is not None else -8.0
        for s in scene.seats:
            if s.seat_center.x_m < rear_limit - 1e-3:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.EGRESS_VIOLATION,
                        element_id=s.seat_id,
                        message=f"Seat '{s.seat_id}' x={s.seat_center.x_m:.2f} m sits behind end-stage limit {rear_limit:.2f} m.",
                    )
                )

    # Verify inward facing orientation toward focal center & zero seat-to-seat OBB overlap per row
    center_ref = scene.stage.apron_center
    seats_by_tier_row: Dict[Tuple[str, int], List[SeatInstance]] = {}
    seen_ids = set()
    for s in scene.seats:
        if s.seat_id in seen_ids:
            issues.append(
                GeometryValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    category=ValidationCategory.DUPLICATE_ID,
                    element_id=s.seat_id,
                    message=f"Duplicate seat_id '{s.seat_id}'.",
                )
            )
        seen_ids.add(s.seat_id)
        seats_by_tier_row.setdefault((s.tier_id, s.row_number), []).append(s)

        if s.frame is not None:
            fwd_x, fwd_y = -s.frame.y_axis.dx_m, -s.frame.y_axis.dy_m
            tx, ty = center_ref.x_m - s.seat_center.x_m, center_ref.y_m - s.seat_center.y_m
            if (fwd_x * tx + fwd_y * ty) <= 0.0:
                issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.ROW_ORDER_ERROR,
                        element_id=s.seat_id,
                        message=f"Seat '{s.seat_id}' faces away from stage/court center.",
                    )
                )

    for (tid, rn), row_seats in seats_by_tier_row.items():
        n = len(row_seats)
        for i in range(n):
            ob_a = row_seats[i].seat_oriented_box
            if ob_a is None:
                continue
            bb_a = row_seats[i].seat_bbox
            for j in range(i + 1, n):
                bb_b = row_seats[j].seat_bbox
                if not bb_a.overlaps(bb_b, tol_m=1e-4):
                    continue
                ob_b = row_seats[j].seat_oriented_box
                if ob_b is not None and _oriented_box_overlap_2d(ob_a, ob_b, tol_m=5e-4):
                    issues.append(
                        GeometryValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            category=ValidationCategory.SEAT_OVERLAP,
                            element_id=f"{row_seats[i].seat_id}_VS_{row_seats[j].seat_id}",
                            message=f"Seat footprint overlap in {tid} row {rn}.",
                        )
                    )

    return issues
