"""Multi-tier curved seating builder, cantilevered overhang clash checks, and high-ball evaluation."""

from dataclasses import dataclass, replace
import math
from typing import Dict, List, Optional, Sequence, Tuple

from sightline.curved_layout import (
    CurvedLayoutConfig,
    _polar_point_xy,
    _row_tread_for_index,
    build_curved_seating_scene,
)
from sightline.geometry_models import (
    COORDINATE_CONVENTION_SUMMARY,
    AisleSpec,
    BoundingBox3D,
    CapacitySummary,
    ExtrudedPolygonSpec,
    FocalPointSpec,
    GeometryValidationIssue,
    OmittedSeatRecord,
    OverhangSoffitSpec,
    Point3D,
    RowPlatformSpec,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    ValidationCategory,
    ValidationSeverity,
    VomitorySpec,
)
from sightline.models import RowSightlineResult, SightlineStudyResult
from sightline.ray_models import FocalPriority, ObstructionCategory, RayCastConfig, SceneVisibilityReport
from sightline.visibility import evaluate_scene_visibility_3d


@dataclass(frozen=True)
class TierSpec:
    """Configuration for one concentric seating tier within a multi-tier bowl."""

    tier_id: str
    tier_index: int
    study: SightlineStudyResult
    curved_config: CurvedLayoutConfig
    radial_setback_m: float = 0.0
    base_elevation_offset_m: float = 0.0
    soffit_thickness_m: float = 0.45
    fascia_height_m: float = 0.35
    balcony_railing_height_m: float = 0.90


@dataclass(frozen=True)
class MultiTierVisibilitySummary:
    """Aggregated primary and FIFA/UEFA high-ball 3D sightline metrics per tier."""

    plan_id: str
    per_tier_primary_clear: Dict[str, Tuple[int, int]]
    per_tier_high_ball_clear: Dict[str, Tuple[int, int]]
    overhang_blocked_primary_seat_ids: Tuple[str, ...]
    overhang_blocked_high_ball_seat_ids: Tuple[str, ...]
    all_overhang_blocked_seat_ids: Tuple[str, ...]


def _offset_study_rows(
    study: SightlineStudyResult,
    radial_setback_m: float,
    base_elevation_offset_m: float,
) -> SightlineStudyResult:
    if abs(radial_setback_m) < 1e-12 and abs(base_elevation_offset_m) < 1e-12:
        return study
    new_params = replace(
        study.parameters,
        first_row_distance_m=study.parameters.first_row_distance_m + radial_setback_m,
    )
    new_rows: List[RowSightlineResult] = []
    for r in study.rows:
        new_rows.append(
            replace(
                r,
                distance_from_aps_m=r.distance_from_aps_m + radial_setback_m,
                floor_elevation_global_m=r.floor_elevation_global_m + base_elevation_offset_m,
                eye_elevation_global_m=r.eye_elevation_global_m + base_elevation_offset_m,
                eye_elevation_above_aps_m=r.eye_elevation_above_aps_m + base_elevation_offset_m,
            )
        )
    return replace(
        study,
        parameters=new_params,
        rows=tuple(new_rows),
    )


def _prefix_curved_tier(
    sub_scene: SightlineScenePlan,
    tier_id: str,
    tier_index: int,
) -> Tuple[
    Tuple[RowPlatformSpec, ...],
    Tuple[AisleSpec, ...],
    Tuple[SeatInstance, ...],
    Tuple[OmittedSeatRecord, ...],
    Tuple[VomitorySpec, ...],
    Tuple[SightlineRaySpec, ...],
]:
    platforms = tuple(
        replace(
            p,
            element_id=f"{tier_id}_{p.element_id}",
            tier_id=tier_id,
            tier_index=tier_index,
            metadata={**dict(p.metadata), "tier_id": tier_id, "tier_index": tier_index},
        )
        for p in sub_scene.row_platforms
    )
    aisles: List[AisleSpec] = []
    for a in sub_scene.aisles:
        new_aid = f"{tier_id}_{a.element_id}"
        landings = tuple(
            replace(
                ld,
                element_id=f"{tier_id}_{ld.element_id}",
                aisle_id=new_aid,
                tier_id=tier_id,
                tier_index=tier_index,
                metadata={**dict(ld.metadata), "tier_id": tier_id},
            )
            for ld in a.landings
        )
        steps = tuple(
            replace(
                st,
                element_id=f"{tier_id}_{st.element_id}",
                aisle_id=new_aid,
                tier_id=tier_id,
                tier_index=tier_index,
                metadata={**dict(st.metadata), "tier_id": tier_id},
            )
            for st in a.steps
        )
        aisles.append(
            replace(
                a,
                element_id=new_aid,
                landings=landings,
                steps=steps,
                tier_id=tier_id,
                tier_index=tier_index,
                metadata={**dict(a.metadata), "tier_id": tier_id},
            )
        )

    seats: List[SeatInstance] = []
    for s in sub_scene.seats:
        new_sid = f"{tier_id}_{s.seat_id}"
        ho = replace(
            s.head_obstacle,
            element_id=f"HEAD_{new_sid}",
            seat_id=new_sid,
            metadata={**dict(s.head_obstacle.metadata), "tier_id": tier_id, "tier_index": tier_index},
        )
        seats.append(
            replace(
                s,
                element_id=f"SEAT_{new_sid}",
                seat_id=new_sid,
                head_obstacle=ho,
                tier_id=tier_id,
                tier_index=tier_index,
                metadata={**dict(s.metadata), "tier_id": tier_id, "tier_index": tier_index},
            )
        )

    omitted = tuple(
        replace(
            o,
            seat_id=f"{tier_id}_{o.seat_id}",
            metadata={**dict(o.metadata), "tier_id": tier_id},
        )
        for o in sub_scene.omitted_seats
    )
    vomitories = tuple(
        replace(
            v,
            element_id=f"{tier_id}_{v.element_id}",
            aisle_id=f"{tier_id}_{v.aisle_id}",
            tier_id=tier_id,
            tier_index=tier_index,
            metadata={**dict(v.metadata), "tier_id": tier_id},
        )
        for v in sub_scene.vomitories
    )
    rays = tuple(
        replace(
            r,
            element_id=f"{tier_id}_{r.element_id}",
            seat_id=f"{tier_id}_{r.seat_id}",
            metadata={**dict(r.metadata), "tier_id": tier_id},
        )
        for r in sub_scene.rays
    )
    return platforms, tuple(aisles), tuple(seats), omitted, vomitories, rays


def _build_overhang_soffit(
    tier: TierSpec,
    upper_study: SightlineStudyResult,
    lower_max_r_back: float,
) -> OverhangSoffitSpec:
    """Create cantilevered soffit slab, fascia nose, and balcony front railing for an upper tier."""
    cfg = tier.curved_config
    tread0 = _row_tread_for_index(upper_study, 0)
    r0_eye = upper_study.rows[0].distance_from_aps_m - cfg.center_y_m
    r0_back = r0_eye + cfg.eye_offset_from_row_back_m
    r_front = r0_back - tread0

    r_last_back = (upper_study.rows[-1].distance_from_aps_m - cfg.center_y_m) + cfg.eye_offset_from_row_back_m
    r_cantilever_back = r_front + max(2.0, min(4.0, r_last_back - r_front))

    z_upper_floor = upper_study.rows[0].floor_elevation_global_m
    z_slab_bot = z_upper_floor - cfg.platform_slab_thickness_m
    z_soffit_bot = z_slab_bot - tier.soffit_thickness_m

    sweep_rad = math.radians(cfg.arc_sweep_deg)
    half_sweep = 0.5 * sweep_rad
    n_arc = max(8, cfg.arc_subdivisions_per_bay * 2)

    def _arc_strip_prism(r_in: float, r_out: float, z0: float, z1: float) -> ExtrudedPolygonSpec:
        f_pts = [_polar_point_xy(cfg.center_y_m, r_in, -half_sweep + (j / float(n_arc)) * sweep_rad) for j in range(n_arc + 1)]
        b_pts = [_polar_point_xy(cfg.center_y_m, r_out, -half_sweep + (j / float(n_arc)) * sweep_rad) for j in range(n_arc + 1)]
        return ExtrudedPolygonSpec(
            footprint_xy=tuple(f_pts + list(reversed(b_pts))),
            z_min_m=z0,
            z_max_m=z1,
            quad_strip_n=n_arc + 1,
        )

    soffit_prism = _arc_strip_prism(r_front, r_cantilever_back, z_soffit_bot, z_slab_bot)
    fascia_prism = _arc_strip_prism(
        max(0.5, r_front - 0.15),
        r_front + 0.15,
        z_soffit_bot,
        z_upper_floor + tier.fascia_height_m,
    )
    railing_prism: Optional[ExtrudedPolygonSpec] = None
    if tier.balcony_railing_height_m > 0.05:
        railing_prism = _arc_strip_prism(
            r_front + 0.03,
            r_front + 0.11,
            z_upper_floor + tier.fascia_height_m,
            z_upper_floor + tier.balcony_railing_height_m,
        )

    all_bbs = [soffit_prism.to_aabb(), fascia_prism.to_aabb()]
    if railing_prism is not None:
        all_bbs.append(railing_prism.to_aabb())
    oh_bbox = BoundingBox3D(
        min_pt=Point3D(
            min(b.min_pt.x_m for b in all_bbs),
            min(b.min_pt.y_m for b in all_bbs),
            min(b.min_pt.z_m for b in all_bbs),
        ),
        max_pt=Point3D(
            max(b.max_pt.x_m for b in all_bbs),
            max(b.max_pt.y_m for b in all_bbs),
            max(b.max_pt.z_m for b in all_bbs),
        ),
    )

    return OverhangSoffitSpec(
        element_id=f"{tier.tier_id}_OVERHANG_SOFFIT",
        upper_tier_id=tier.tier_id,
        upper_tier_index=tier.tier_index,
        soffit_prism=soffit_prism,
        fascia_prism=fascia_prism,
        railing_prism=railing_prism,
        min_soffit_z_m=z_soffit_bot,
        overhang_depth_m=max(0.0, lower_max_r_back - r_front),
        bbox=oh_bbox,
        metadata={"r_front_m": r_front, "r_cantilever_back_m": r_cantilever_back},
    )


def build_multi_tier_scene(
    plan_id: str,
    tiers: Sequence[TierSpec],
    include_high_ball_focals: bool = True,
    high_ball_center_z_m: float = 15.0,
    high_ball_far_z_m: float = 5.0,
    far_touchline_y_m: float = -45.0,
    min_overhang_headroom_m: float = 2.30,
) -> SightlineScenePlan:
    """Build an integrated multi-tier curved arena bowl with cantilever overhang & high-ball focals."""
    if not tiers:
        raise ValueError("build_multi_tier_scene requires at least one TierSpec.")
    ordered = sorted(tiers, key=lambda t: t.tier_index)

    all_platforms: List[RowPlatformSpec] = []
    all_aisles: List[AisleSpec] = []
    all_seats: List[SeatInstance] = []
    all_omitted: List[OmittedSeatRecord] = []
    all_vomitories: List[VomitorySpec] = []
    all_rays: List[SightlineRaySpec] = []
    all_overhangs: List[OverhangSoffitSpec] = []
    all_issues: List[GeometryValidationIssue] = []
    all_warnings: List[str] = []

    total_requested = 0
    stage_ref = None
    primary_focal_ref: Optional[FocalPointSpec] = None
    prev_tier_max_r_back = 0.0
    prev_tier_seats: List[SeatInstance] = []

    for tier in ordered:
        adj_study = _offset_study_rows(tier.study, tier.radial_setback_m, tier.base_elevation_offset_m)
        cfg_t = replace(
            tier.curved_config,
            tier_id=tier.tier_id,
            tier_index=tier.tier_index,
        )
        sub_scene = build_curved_seating_scene(adj_study, config=cfg_t, plan_id=f"{plan_id}_{tier.tier_id}")
        if stage_ref is None:
            stage_ref = sub_scene.stage
            primary_focal_ref = sub_scene.focal_points[0]

        total_requested += sub_scene.capacity_summary.requested_seats
        all_warnings.extend(f"[{tier.tier_id}] {w}" for w in sub_scene.analytical_sightline_warnings)
        all_issues.extend(
            GeometryValidationIssue(
                severity=iss.severity,
                category=iss.category,
                element_id=f"{tier.tier_id}_{iss.element_id}",
                message=f"[{tier.tier_id}] {iss.message}",
            )
            for iss in sub_scene.geometry_issues
        )

        plats, aisles, seats, omitted, vomitories, rays = _prefix_curved_tier(sub_scene, tier.tier_id, tier.tier_index)
        all_platforms.extend(plats)
        all_aisles.extend(aisles)
        all_seats.extend(seats)
        all_omitted.extend(omitted)
        all_vomitories.extend(vomitories)
        all_rays.extend(rays)

        if tier.tier_index > 1:
            overhang = _build_overhang_soffit(tier, adj_study, prev_tier_max_r_back)
            all_overhangs.append(overhang)
            r_oh_front = float(overhang.metadata.get("r_front_m", 0.0))
            for low_seat in prev_tier_seats:
                r_low = math.hypot(low_seat.eye_point.x_m, low_seat.eye_point.y_m - cfg_t.center_y_m)
                if r_low >= r_oh_front - cfg_t.seat_depth_m:
                    headroom = overhang.min_soffit_z_m - low_seat.seat_bbox.min_pt.z_m
                    if headroom < min_overhang_headroom_m:
                        all_issues.append(
                            GeometryValidationIssue(
                                severity=ValidationSeverity.ERROR,
                                category=ValidationCategory.OVERHANG_CLASH,
                                element_id=low_seat.element_id,
                                message=(
                                    f"Insufficient headroom ({headroom:.3f} m < {min_overhang_headroom_m:.2f} m) "
                                    f"under '{overhang.element_id}' above '{low_seat.seat_id}'."
                                ),
                            )
                        )

        prev_tier_max_r_back = max(float(p.metadata.get("r_back_m", 0.0)) for p in plats)
        prev_tier_seats = list(seats)

    assert stage_ref is not None and primary_focal_ref is not None
    focals: List[FocalPointSpec] = [primary_focal_ref]
    if include_high_ball_focals:
        focals.append(
            FocalPointSpec(
                element_id="FOCAL_HIGH_BALL_CENTER",
                label="FIFA/UEFA High-Ball Center (15 m)",
                point=Point3D(0.0, 0.0, stage_ref.height_m + high_ball_center_z_m),
                metadata={"focal_priority": FocalPriority.HIGH_BALL.value},
            )
        )
        focals.append(
            FocalPointSpec(
                element_id="FOCAL_HIGH_BALL_FAR",
                label="FIFA/UEFA High-Ball Far Touchline (5 m)",
                point=Point3D(0.0, far_touchline_y_m, stage_ref.height_m + high_ball_far_z_m),
                metadata={"focal_priority": FocalPriority.HIGH_BALL.value},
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
        layout_config=ordered[0].curved_config,  # type: ignore[arg-type]
        study_result=ordered[0].study,
        stage=stage_ref,
        focal_points=tuple(focals),
        row_platforms=tuple(all_platforms),
        aisles=tuple(all_aisles),
        seats=seats_tuple,
        rays=tuple(all_rays),
        geometry_issues=tuple(all_issues),
        analytical_sightline_warnings=tuple(all_warnings),
        is_geometry_valid=is_valid,
        assumptions_disclaimer=(
            "Multi-tier curved scene evaluates cantilevered overhang clearances and FIFA/UEFA-inspired high-ball focals in 3D.",
            "High-ball focal points (15 m center / 5 m far touchline) are explicit geometry inputs and do not certify statutory compliance.",
        ),
        omitted_seats=omitted_tuple,
        capacity_summary=cap_summary,
        layout_topology="multi_tier_curved",
        tier_id=ordered[-1].tier_id,
        tier_index=ordered[-1].tier_index,
        vomitories=tuple(all_vomitories),
        overhang_soffits=tuple(all_overhangs),
    )


def evaluate_multi_tier_sightlines(
    scene: SightlineScenePlan,
    ray_config: Optional[RayCastConfig] = None,
) -> Tuple[SceneVisibilityReport, MultiTierVisibilitySummary]:
    """Evaluate 3D sightlines across all tiers cleanly separating PRIMARY vs HIGH_BALL results."""
    base_cfg = ray_config if ray_config is not None else RayCastConfig(include_torsos=True, include_overhangs=True)
    priorities = dict(base_cfg.focal_priorities)
    for fp in scene.focal_points:
        if "HIGH_BALL" in fp.element_id or fp.metadata.get("focal_priority") == FocalPriority.HIGH_BALL.value:
            priorities[fp.element_id] = FocalPriority.HIGH_BALL
        else:
            priorities.setdefault(fp.element_id, FocalPriority.PRIMARY)

    cfg = RayCastConfig(
        intersect_eps_m=base_cfg.intersect_eps_m,
        self_exclusion_m=base_cfg.self_exclusion_m,
        target_exclusion_m=base_cfg.target_exclusion_m,
        marginal_clearance_m=base_cfg.marginal_clearance_m,
        good_clearance_m=base_cfg.good_clearance_m,
        include_row_platforms=base_cfg.include_row_platforms,
        include_aisle_steps=base_cfg.include_aisle_steps,
        include_stage=base_cfg.include_stage,
        include_torsos=base_cfg.include_torsos,
        include_vomitories=base_cfg.include_vomitories,
        include_overhangs=base_cfg.include_overhangs,
        focal_priorities=priorities,
    )
    report = evaluate_scene_visibility_3d(scene, config=cfg)

    seat_tier = {s.seat_id: s.tier_id for s in scene.seats}
    prim_counts: Dict[str, List[int]] = {}
    hb_counts: Dict[str, List[int]] = {}
    oh_prim_blocked: List[str] = []
    oh_hb_blocked: List[str] = []

    rays_by_seat: Dict[str, List[Tuple[FocalPriority, bool, Optional[ObstructionCategory]]]] = {}
    for rr in report.ray_results:
        rays_by_seat.setdefault(rr.seat_id, []).append((rr.focal_priority, rr.is_clear_3d, rr.first_blocker_category))

    for sid, rlist in rays_by_seat.items():
        tid = seat_tier.get(sid, "TIER_01")
        prim = [item for item in rlist if item[0] == FocalPriority.PRIMARY]
        hb = [item for item in rlist if item[0] == FocalPriority.HIGH_BALL]

        if prim:
            pc = prim_counts.setdefault(tid, [0, 0])
            pc[1] += 1
            if all(item[1] for item in prim):
                pc[0] += 1
            elif any(item[2] in (ObstructionCategory.OVERHANG_SOFFIT, ObstructionCategory.BALCONY_RAILING) for item in prim):
                oh_prim_blocked.append(sid)
        if hb:
            hc = hb_counts.setdefault(tid, [0, 0])
            hc[1] += 1
            if all(item[1] for item in hb):
                hc[0] += 1
            elif any(item[2] in (ObstructionCategory.OVERHANG_SOFFIT, ObstructionCategory.BALCONY_RAILING) for item in hb):
                oh_hb_blocked.append(sid)

    summary = MultiTierVisibilitySummary(
        plan_id=scene.plan_id,
        per_tier_primary_clear={k: (v[0], v[1]) for k, v in sorted(prim_counts.items())},
        per_tier_high_ball_clear={k: (v[0], v[1]) for k, v in sorted(hb_counts.items())},
        overhang_blocked_primary_seat_ids=tuple(sorted(oh_prim_blocked)),
        overhang_blocked_high_ball_seat_ids=tuple(sorted(oh_hb_blocked)),
        all_overhang_blocked_seat_ids=tuple(sorted(set(oh_prim_blocked) | set(oh_hb_blocked))),
    )
    return report, summary
