"""Playing-field profiles, custom-axis rigid transforms, and multi-sector bowl composition.

Implements modular stadium/arena composition inspired by BowlBuilder / Antlion / Milev & Jacoby:
  PlayingFieldProfile -> per-sector layout (straight or curved) -> rigid XY axes -> unified SightlineScenePlan.
"""

from dataclasses import dataclass
import math
from typing import Dict, List, Optional, Sequence, Tuple

from sightline.curved_layout import CurvedLayoutConfig, _convex_polys_overlap_2d, build_curved_seating_scene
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
    SeatingLayoutConfig,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    StageSpec,
    ValidationCategory,
    ValidationSeverity,
    Vector3D,
    VomitorySpec,
)
from sightline.layout import build_straight_seating_scene
from sightline.models import SightlineStudyResult


@dataclass(frozen=True)
class PlayingFieldProfile:
    """Configurable playing surface / performance apron boundary and focal targets."""

    field_type: str
    length_m: float
    width_m: float
    corner_radius_m: float = 0.0
    touchline_margin_m: float = 5.0
    surface_z_m: float = 0.0
    aps_height_above_surface_m: float = 0.0

    @classmethod
    def fifa_football_pitch(cls) -> "PlayingFieldProfile":
        """Standard 105 m x 68 m association football pitch."""
        return cls(
            field_type="football_pitch",
            length_m=105.0,
            width_m=68.0,
            corner_radius_m=0.0,
            touchline_margin_m=6.0,
            surface_z_m=0.0,
            aps_height_above_surface_m=0.0,
        )

    @classmethod
    def indoor_basketball_court(cls) -> "PlayingFieldProfile":
        """28 m x 15 m indoor basketball court."""
        return cls(
            field_type="basketball_court",
            length_m=28.0,
            width_m=15.0,
            corner_radius_m=0.0,
            touchline_margin_m=3.5,
            surface_z_m=0.0,
            aps_height_above_surface_m=0.0,
        )

    @classmethod
    def concert_end_stage(cls, stage_w_m: float = 18.0, stage_d_m: float = 12.0) -> "PlayingFieldProfile":
        """Indoor arena end-stage profile."""
        return cls(
            field_type="concert_end_stage",
            length_m=stage_w_m,
            width_m=stage_d_m,
            corner_radius_m=2.0,
            touchline_margin_m=4.0,
            surface_z_m=1.0,
            aps_height_above_surface_m=0.10,
        )

    def to_stage_spec(self, plan_id: str) -> StageSpec:
        """Convert the playing field / stage profile into a StageSpec Stage floor prism."""
        hx = 0.5 * self.length_m
        hy = 0.5 * self.width_m
        z0 = self.surface_z_m - 0.30
        z1 = self.surface_z_m
        if self.corner_radius_m > 1e-6:
            r = min(self.corner_radius_m, 0.45 * self.length_m, 0.45 * self.width_m)
            pts: List[Tuple[float, float]] = []
            corners = (
                (hx - r, -hy + r, -0.5 * math.pi, 0.0),
                (hx - r, hy - r, 0.0, 0.5 * math.pi),
                (-hx + r, hy - r, 0.5 * math.pi, math.pi),
                (-hx + r, -hy + r, math.pi, 1.5 * math.pi),
            )
            for cx, cy, a0, a1 in corners:
                for step in range(4):
                    ang = a0 + (step / 3.0) * (a1 - a0)
                    pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
            prism = ExtrudedPolygonSpec(footprint_xy=tuple(pts), z_min_m=z0, z_max_m=z1)
            bbox = prism.to_aabb()
        else:
            prism = ExtrudedPolygonSpec(
                footprint_xy=((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)),
                z_min_m=z0,
                z_max_m=z1,
            )
            bbox = prism.to_aabb()
        return StageSpec(
            element_id="FIELD_STAGE_01",
            bbox=bbox,
            apron_center=Point3D(0.0, 0.0, self.surface_z_m),
            width_m=self.length_m,
            depth_m=self.width_m,
            height_m=self.surface_z_m,
            prism=prism,
            metadata={"plan_id": plan_id, "field_type": self.field_type},
        )

    def default_focal_points(self) -> Tuple[FocalPointSpec, ...]:
        """Generate perimeter touchline/center focal points on the playing field."""
        z = self.surface_z_m + self.aps_height_above_surface_m
        hx = 0.5 * self.length_m
        hy = 0.5 * self.width_m
        return (
            FocalPointSpec("FOCAL_CENTER", "Field Center", Point3D(0.0, 0.0, z)),
            FocalPointSpec("FOCAL_NORTH_LINE", "North Touchline", Point3D(0.0, hy, z)),
            FocalPointSpec("FOCAL_SOUTH_LINE", "South Touchline", Point3D(0.0, -hy, z)),
            FocalPointSpec("FOCAL_EAST_LINE", "East Goal Line", Point3D(hx, 0.0, z)),
            FocalPointSpec("FOCAL_WEST_LINE", "West Goal Line", Point3D(-hx, 0.0, z)),
        )


@dataclass(frozen=True)
class SectorPlacementSpec:
    """Single sector placed along a custom axis / local origin around the bowl."""

    sector_id: str
    topology: str
    origin_xy: Tuple[float, float]
    rotation_deg: float
    study: SightlineStudyResult
    straight_config: Optional[SeatingLayoutConfig] = None
    curved_config: Optional[CurvedLayoutConfig] = None
    focal_point_id: str = "FOCAL_CENTER"


def transform_xy(x: float, y: float, origin_xy: Tuple[float, float], rotation_deg: float) -> Tuple[float, float]:
    """Rotate (x, y) CCW in XY by rotation_deg and translate by origin_xy."""
    rad = math.radians(rotation_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return (origin_xy[0] + x * c - y * s, origin_xy[1] + x * s + y * c)


def transform_point_3d(pt: Point3D, origin_xy: Tuple[float, float], rotation_deg: float) -> Point3D:
    nx, ny = transform_xy(pt.x_m, pt.y_m, origin_xy, rotation_deg)
    return Point3D(nx, ny, pt.z_m)


def transform_vector_3d(v: Vector3D, rotation_deg: float) -> Vector3D:
    rad = math.radians(rotation_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return Vector3D(v.dx_m * c - v.dy_m * s, v.dx_m * s + v.dy_m * c, v.dz_m)


def transform_frame_3d(frame: Frame3D, origin_xy: Tuple[float, float], rotation_deg: float) -> Frame3D:
    return Frame3D(
        origin=transform_point_3d(frame.origin, origin_xy, rotation_deg),
        x_axis=transform_vector_3d(frame.x_axis, rotation_deg),
        y_axis=transform_vector_3d(frame.y_axis, rotation_deg),
        z_axis=frame.z_axis,
    )


def bbox_to_oriented_box(bbox: BoundingBox3D) -> OrientedBox3D:
    """Convert an axis-aligned BoundingBox3D to an OrientedBox3D in world axes."""
    cx = 0.5 * (bbox.min_pt.x_m + bbox.max_pt.x_m)
    cy = 0.5 * (bbox.min_pt.y_m + bbox.max_pt.y_m)
    cz = 0.5 * (bbox.min_pt.z_m + bbox.max_pt.z_m)
    return OrientedBox3D(
        center=Point3D(cx, cy, cz),
        frame=Frame3D(
            origin=Point3D(cx, cy, cz),
            x_axis=Vector3D(1.0, 0.0, 0.0),
            y_axis=Vector3D(0.0, 1.0, 0.0),
            z_axis=Vector3D(0.0, 0.0, 1.0),
        ),
        size_x_m=bbox.size_x_m,
        size_y_m=bbox.size_y_m,
        size_z_m=bbox.size_z_m,
    )


def transform_oriented_box_3d(
    obox: OrientedBox3D,
    origin_xy: Tuple[float, float],
    rotation_deg: float,
) -> OrientedBox3D:
    return OrientedBox3D(
        center=transform_point_3d(obox.center, origin_xy, rotation_deg),
        frame=transform_frame_3d(obox.frame, origin_xy, rotation_deg),
        size_x_m=obox.size_x_m,
        size_y_m=obox.size_y_m,
        size_z_m=obox.size_z_m,
    )


def transform_prism_spec(
    spec: ExtrudedPolygonSpec,
    origin_xy: Tuple[float, float],
    rotation_deg: float,
) -> ExtrudedPolygonSpec:
    new_pts = tuple(transform_xy(px, py, origin_xy, rotation_deg) for px, py in spec.footprint_xy)
    return ExtrudedPolygonSpec(
        footprint_xy=new_pts,
        z_min_m=spec.z_min_m,
        z_max_m=spec.z_max_m,
        quad_strip_n=spec.quad_strip_n,
    )


def build_multi_sector_bowl(
    plan_id: str,
    field_profile: PlayingFieldProfile,
    sectors: Sequence[SectorPlacementSpec],
    extra_focal_points: Sequence[FocalPointSpec] = (),
) -> SightlineScenePlan:
    """Compose multiple straight and/or curved sectors around a playing field cleanly."""
    if not sectors:
        raise ValueError("build_multi_sector_bowl requires at least one SectorPlacementSpec.")

    stage = field_profile.to_stage_spec(plan_id)
    base_focals = list(field_profile.default_focal_points()) + list(extra_focal_points)
    focal_by_id: Dict[str, FocalPointSpec] = {fp.element_id: fp for fp in base_focals}

    all_platforms: List[RowPlatformSpec] = []
    all_aisles: List[AisleSpec] = []
    all_seats: List[SeatInstance] = []
    all_rays: List[SightlineRaySpec] = []
    all_omitted: List[OmittedSeatRecord] = []
    all_vomitories: List[VomitorySpec] = []
    all_issues: List[GeometryValidationIssue] = []
    all_warnings: List[str] = []

    total_requested = 0
    sector_platform_bounds: List[Tuple[str, ExtrudedPolygonSpec]] = []

    for sec in sectors:
        if sec.topology == "curved":
            sub_scene = build_curved_seating_scene(
                sec.study,
                config=sec.curved_config or CurvedLayoutConfig(),
                plan_id=f"{plan_id}_{sec.sector_id}",
            )
        elif sec.topology == "straight":
            sub_scene = build_straight_seating_scene(
                sec.study,
                config=sec.straight_config or SeatingLayoutConfig(),
                plan_id=f"{plan_id}_{sec.sector_id}",
            )
        else:
            raise ValueError(f"Unsupported sector topology '{sec.topology}'.")

        total_requested += sub_scene.capacity_summary.requested_seats
        all_warnings.extend(f"[{sec.sector_id}] {w}" for w in sub_scene.analytical_sightline_warnings)
        all_issues.extend(
            GeometryValidationIssue(
                severity=iss.severity,
                category=iss.category,
                element_id=f"{sec.sector_id}_{iss.element_id}",
                message=f"[{sec.sector_id}] {iss.message}",
            )
            for iss in sub_scene.geometry_issues
        )

        px, py = sec.origin_xy
        rot = sec.rotation_deg

        # Transform platforms
        for plat in sub_scene.row_platforms:
            base_prism = plat.prism
            if base_prism is None:
                b = plat.bbox
                base_prism = ExtrudedPolygonSpec(
                    footprint_xy=(
                        (b.min_pt.x_m, b.min_pt.y_m),
                        (b.max_pt.x_m, b.min_pt.y_m),
                        (b.max_pt.x_m, b.max_pt.y_m),
                        (b.min_pt.x_m, b.max_pt.y_m),
                    ),
                    z_min_m=b.min_pt.z_m,
                    z_max_m=b.max_pt.z_m,
                )
            t_prism = transform_prism_spec(base_prism, (px, py), rot)
            t_bbox = t_prism.to_aabb()
            new_plat = RowPlatformSpec(
                element_id=f"{sec.sector_id}_{plat.element_id}",
                row_number=plat.row_number,
                y_front_m=t_bbox.min_pt.y_m,
                y_back_m=t_bbox.max_pt.y_m,
                floor_z_m=plat.floor_z_m,
                slab_thickness_m=plat.slab_thickness_m,
                row_elevation_rise_m=plat.row_elevation_rise_m,
                bbox=t_bbox,
                bay_index=plat.bay_index,
                bay_side=plat.bay_side,
                prism=t_prism,
                tier_id=plat.tier_id,
                tier_index=plat.tier_index,
                layer_name=plat.layer_name,
                metadata={**dict(plat.metadata), "sector_id": sec.sector_id},
            )
            all_platforms.append(new_plat)
            sector_platform_bounds.append((sec.sector_id, t_prism))

        # Transform aisles
        for aisle in sub_scene.aisles:
            new_aisle_id = f"{sec.sector_id}_{aisle.element_id}"
            new_landings: List[AisleLandingSpec] = []
            for ld in aisle.landings:
                base_ob = ld.oriented_box if ld.oriented_box is not None else bbox_to_oriented_box(ld.bbox)
                t_ob = transform_oriented_box_3d(base_ob, (px, py), rot)
                new_landings.append(
                    AisleLandingSpec(
                        element_id=f"{sec.sector_id}_{ld.element_id}",
                        aisle_id=new_aisle_id,
                        row_number=ld.row_number,
                        floor_z_m=ld.floor_z_m,
                        slab_thickness_m=ld.slab_thickness_m,
                        bbox=t_ob.to_aabb(),
                        oriented_box=t_ob,
                        tier_id=ld.tier_id,
                        tier_index=ld.tier_index,
                        layer_name=ld.layer_name,
                        metadata={**dict(ld.metadata), "sector_id": sec.sector_id},
                    )
                )
            new_steps: List[AisleStepSpec] = []
            for st in aisle.steps:
                base_ob = st.oriented_box if st.oriented_box is not None else bbox_to_oriented_box(st.bbox)
                t_ob = transform_oriented_box_3d(base_ob, (px, py), rot)
                new_steps.append(
                    AisleStepSpec(
                        element_id=f"{sec.sector_id}_{st.element_id}",
                        aisle_id=new_aisle_id,
                        row_number=st.row_number,
                        step_index=st.step_index,
                        is_intermediate=st.is_intermediate,
                        riser_m=st.riser_m,
                        going_m=st.going_m,
                        bbox=t_ob.to_aabb(),
                        oriented_box=t_ob,
                        tier_id=st.tier_id,
                        tier_index=st.tier_index,
                        layer_name=st.layer_name,
                        metadata={**dict(st.metadata), "sector_id": sec.sector_id},
                    )
                )
            t_frame = transform_frame_3d(aisle.frame, (px, py), rot) if aisle.frame is not None else None
            all_boxes = [ld.bbox for ld in new_landings] + [st.bbox for st in new_steps]
            all_aisles.append(
                AisleSpec(
                    element_id=new_aisle_id,
                    x_min_m=min(b.min_pt.x_m for b in all_boxes) if all_boxes else aisle.x_min_m,
                    x_max_m=max(b.max_pt.x_m for b in all_boxes) if all_boxes else aisle.x_max_m,
                    width_m=aisle.width_m,
                    y_start_m=min(b.min_pt.y_m for b in all_boxes) if all_boxes else aisle.y_start_m,
                    y_end_m=max(b.max_pt.y_m for b in all_boxes) if all_boxes else aisle.y_end_m,
                    steps=tuple(new_steps),
                    landings=tuple(new_landings),
                    center_angle_deg=(aisle.center_angle_deg + rot) if aisle.center_angle_deg is not None else rot,
                    frame=t_frame,
                    tier_id=aisle.tier_id,
                    tier_index=aisle.tier_index,
                    layer_name=aisle.layer_name,
                    metadata={**dict(aisle.metadata), "sector_id": sec.sector_id},
                )
            )

        # Transform vomitories
        for vom in sub_scene.vomitories:
            cl = transform_oriented_box_3d(vom.left_cheek_obox, (px, py), rot)
            cr = transform_oriented_box_3d(vom.right_cheek_obox, (px, py), rot)
            rm = transform_oriented_box_3d(vom.floor_ramp_obox, (px, py), rot)
            all_v_pts = list(cl.corners_8()) + list(cr.corners_8()) + list(rm.corners_8())
            all_vomitories.append(
                VomitorySpec(
                    element_id=f"{sec.sector_id}_{vom.element_id}",
                    aisle_id=f"{sec.sector_id}_{vom.aisle_id}",
                    start_row=vom.start_row,
                    end_row=vom.end_row,
                    opening_width_m=vom.opening_width_m,
                    opening_height_m=vom.opening_height_m,
                    left_cheek_obox=cl,
                    right_cheek_obox=cr,
                    floor_ramp_obox=rm,
                    bbox=BoundingBox3D(
                        min_pt=Point3D(min(p.x_m for p in all_v_pts), min(p.y_m for p in all_v_pts), min(p.z_m for p in all_v_pts)),
                        max_pt=Point3D(max(p.x_m for p in all_v_pts), max(p.y_m for p in all_v_pts), max(p.z_m for p in all_v_pts)),
                    ),
                    tier_id=vom.tier_id,
                    tier_index=vom.tier_index,
                    layer_name=vom.layer_name,
                    metadata={**dict(vom.metadata), "sector_id": sec.sector_id},
                )
            )

        # Transform seats & head/torso obstacles + target sector focal point
        target_fp = focal_by_id.get(sec.focal_point_id, base_focals[0])
        for seat in sub_scene.seats:
            new_sid = f"{sec.sector_id}_{seat.seat_id}"
            base_seat_ob = seat.seat_oriented_box if seat.seat_oriented_box is not None else bbox_to_oriented_box(seat.seat_bbox)
            t_seat_ob = transform_oriented_box_3d(base_seat_ob, (px, py), rot)
            t_frame = t_seat_ob.frame
            t_eye = transform_point_3d(seat.eye_point, (px, py), rot)
            t_center = transform_point_3d(seat.seat_center, (px, py), rot)

            ho = seat.head_obstacle
            base_head_ob = ho.oriented_box if ho.oriented_box is not None else bbox_to_oriented_box(ho.bbox)
            t_head_ob = transform_oriented_box_3d(base_head_ob, (px, py), rot)
            t_torso_ob: Optional[OrientedBox3D] = None
            if ho.torso_oriented_box is not None:
                t_torso_ob = transform_oriented_box_3d(ho.torso_oriented_box, (px, py), rot)
            elif ho.torso_bbox is not None:
                t_torso_ob = transform_oriented_box_3d(bbox_to_oriented_box(ho.torso_bbox), (px, py), rot)

            t_ho = HeadObstacleSpec(
                element_id=f"HEAD_{new_sid}",
                seat_id=new_sid,
                row_number=ho.row_number,
                center=t_eye,
                width_m=ho.width_m,
                depth_m=ho.depth_m,
                height_m=ho.height_m,
                crown_z_m=ho.crown_z_m,
                bbox=t_head_ob.to_aabb(),
                torso_bbox=t_torso_ob.to_aabb() if t_torso_ob is not None else None,
                oriented_box=t_head_ob,
                torso_oriented_box=t_torso_ob,
                provenance=ho.provenance,
                layer_name=ho.layer_name,
                metadata={**dict(ho.metadata), "sector_id": sec.sector_id, "tier_id": seat.tier_id},
            )
            t_seat = SeatInstance(
                element_id=f"SEAT_{new_sid}",
                seat_id=new_sid,
                row_number=seat.row_number,
                bay_index=seat.bay_index,
                bay_side=seat.bay_side,
                seat_index_in_bay=seat.seat_index_in_bay,
                stagger_offset_m=seat.stagger_offset_m,
                seat_center=t_center,
                eye_point=t_eye,
                seat_bbox=t_seat_ob.to_aabb(),
                head_obstacle=t_ho,
                analytical_c_prev_row_m=seat.analytical_c_prev_row_m,
                analytical_c_two_rows_ahead_m=seat.analytical_c_two_rows_ahead_m,
                frame=t_frame,
                seat_oriented_box=t_seat_ob,
                tier_id=seat.tier_id,
                tier_index=seat.tier_index,
                layer_name=seat.layer_name,
                metadata={**dict(seat.metadata), "sector_id": sec.sector_id},
            )
            all_seats.append(t_seat)

            dx = target_fp.point.x_m - t_eye.x_m
            dy = target_fp.point.y_m - t_eye.y_m
            dz = target_fp.point.z_m - t_eye.z_m
            ray_len = math.sqrt(dx * dx + dy * dy + dz * dz)
            horiz_len = math.hypot(dx, dy)
            fwd_x = -t_frame.y_axis.dx_m
            fwd_y = -t_frame.y_axis.dy_m
            cos_h = max(-1.0, min(1.0, (dx * fwd_x + dy * fwd_y) / max(1e-12, horiz_len)))
            all_rays.append(
                SightlineRaySpec(
                    element_id=f"RAY_{new_sid}_TO_{target_fp.element_id}",
                    seat_id=new_sid,
                    row_number=seat.row_number,
                    focal_point_id=target_fp.element_id,
                    origin_eye=t_eye,
                    target_focal=target_fp.point,
                    length_m=ray_len,
                    horizontal_angle_from_axis_deg=math.degrees(math.acos(cos_h)),
                    vertical_angle_deg=math.degrees(math.atan2(dz, horiz_len)),
                    metadata={"sector_id": sec.sector_id, "tier_id": seat.tier_id},
                )
            )

        for omit in sub_scene.omitted_seats:
            all_omitted.append(
                OmittedSeatRecord(
                    seat_id=f"{sec.sector_id}_{omit.seat_id}",
                    row_number=omit.row_number,
                    bay_index=omit.bay_index,
                    bay_side=omit.bay_side,
                    seat_index_in_bay=omit.seat_index_in_bay,
                    reason=f"[{sec.sector_id}] {omit.reason}",
                    policy_flag=omit.policy_flag,
                    nominal_x_center_m=omit.nominal_x_center_m,
                    metadata={**dict(omit.metadata), "sector_id": sec.sector_id},
                )
            )

    # Cross-sector platform & seat overlap detection via OBB / AABB guard
    tol = 1e-3
    for i in range(len(sector_platform_bounds)):
        sec_a, prism_a = sector_platform_bounds[i]
        a_bb = prism_a.to_aabb()
        for j in range(i + 1, len(sector_platform_bounds)):
            sec_b, prism_b = sector_platform_bounds[j]
            if sec_a == sec_b:
                continue
            b_bb = prism_b.to_aabb()
            if not a_bb.overlaps(b_bb, tol_m=tol):
                continue
            if _convex_polys_overlap_2d(prism_a.footprint_xy, prism_b.footprint_xy, tol_m=tol):
                all_issues.append(
                    GeometryValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        category=ValidationCategory.SEAT_OVERLAP,
                        element_id=f"{sec_a}_VS_{sec_b}",
                        message=f"Cross-sector overlap detected between sectors '{sec_a}' and '{sec_b}'.",
                    )
                )

    seats_tuple = tuple(all_seats)
    omitted_tuple = tuple(all_omitted)
    cap_summary = CapacitySummary.from_scene_data(
        requested_seats=total_requested,
        seats=seats_tuple,
        omitted_seats=omitted_tuple,
    )
    is_valid = not any(i.severity == ValidationSeverity.ERROR for i in all_issues)

    return SightlineScenePlan(
        plan_id=plan_id,
        unit_system="Meters",
        coordinate_convention=COORDINATE_CONVENTION_SUMMARY,
        layout_config=sectors[0].straight_config or SeatingLayoutConfig(),
        study_result=sectors[0].study,
        stage=stage,
        focal_points=tuple(base_focals),
        row_platforms=tuple(all_platforms),
        aisles=tuple(all_aisles),
        seats=seats_tuple,
        rays=tuple(all_rays),
        geometry_issues=tuple(all_issues),
        analytical_sightline_warnings=tuple(all_warnings),
        is_geometry_valid=is_valid,
        assumptions_disclaimer=(
            "Multi-sector bowl composes sector geometry via rigid XY Frame3D transforms from the authoritative Python IR.",
        ),
        omitted_seats=omitted_tuple,
        capacity_summary=cap_summary,
        layout_topology="multi_sector",
        tier_id="TIER_01",
        tier_index=1,
        vomitories=tuple(all_vomitories),
        sector_id="BOWL_MULTI",
    )
