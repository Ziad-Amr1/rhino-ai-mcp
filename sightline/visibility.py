"""Stage 2.2 pure-Python 3D visibility and obstruction evaluator."""

import math
from typing import Dict, List, Optional, Sequence, Tuple

from sightline.geometry_models import FocalPointSpec, Point3D, SightlineScenePlan
from sightline.ray_models import (
    FocalPriority,
    ObstructionCategory,
    RayCastConfig,
    SceneVisibilityReport,
    SeatRayVisibilityResult,
    SeatVisibilitySummary,
    TriangleMeshSpec,
    VisibilityGrade,
)
from sightline.raycast_py import (
    box_to_triangle_mesh,
    build_bvh,
    cast_ray_bvh,
    extruded_polygon_to_triangle_mesh,
    oriented_box_to_triangle_mesh,
)

_VISIBILITY_DISCLAIMER: Tuple[str, ...] = (
    "Stage 2.2 3D ray intersections evaluate configurable geometric obstacle proxies in pure Python (Moller-Trumbore + BVH).",
    "Analytical Phase 1 C-values measure 2D vertical clearances over eye points, NOT 3D crown/torso/oblique ray clearance.",
    "Anthropometric head/torso dimensions and exclusion radii remain UNVERIFIED_DESIGN_ASSUMPTION until project-calibrated.",
)


def build_scene_obstacle_meshes(
    scene: SightlineScenePlan,
    config: Optional[RayCastConfig] = None,
    extra_meshes: Sequence[TriangleMeshSpec] = (),
) -> Tuple[TriangleMeshSpec, ...]:
    """Convert scene geometry (heads, optional torsos, platforms, steps, stage) to triangle meshes."""
    cfg = config if config is not None else RayCastConfig()
    meshes: List[TriangleMeshSpec] = []

    for seat in scene.seats:
        ho = seat.head_obstacle
        seat_meta = {
            "seat_id": seat.seat_id,
            "row": seat.row_number,
            "tier_id": seat.tier_id,
            "sector_id": str(seat.metadata.get("sector_id", scene.sector_id)),
        }
        if ho.oriented_box is not None:
            meshes.append(
                oriented_box_to_triangle_mesh(
                    obox=ho.oriented_box,
                    element_id=ho.element_id,
                    category=ObstructionCategory.HEAD,
                    owner_seat_id=seat.seat_id,
                    row_number=seat.row_number,
                    layer_name=ho.layer_name,
                    metadata=seat_meta,
                )
            )
        else:
            meshes.append(
                box_to_triangle_mesh(
                    bbox=ho.bbox,
                    element_id=ho.element_id,
                    category=ObstructionCategory.HEAD,
                    owner_seat_id=seat.seat_id,
                    row_number=seat.row_number,
                    layer_name=ho.layer_name,
                    metadata=seat_meta,
                )
            )
        if cfg.include_torsos and ho.torso_bbox is not None:
            if ho.torso_oriented_box is not None:
                meshes.append(
                    oriented_box_to_triangle_mesh(
                        obox=ho.torso_oriented_box,
                        element_id=f"{ho.element_id}_TORSO",
                        category=ObstructionCategory.TORSO,
                        owner_seat_id=seat.seat_id,
                        row_number=seat.row_number,
                        layer_name=ho.layer_name,
                        metadata=seat_meta,
                    )
                )
            else:
                meshes.append(
                    box_to_triangle_mesh(
                        bbox=ho.torso_bbox,
                        element_id=f"{ho.element_id}_TORSO",
                        category=ObstructionCategory.TORSO,
                        owner_seat_id=seat.seat_id,
                        row_number=seat.row_number,
                        layer_name=ho.layer_name,
                        metadata=seat_meta,
                    )
                )

    if cfg.include_row_platforms:
        for plat in scene.row_platforms:
            plat_meta = {
                "tier_id": plat.tier_id,
                "sector_id": str(plat.metadata.get("sector_id", scene.sector_id)),
            }
            if plat.prism is not None:
                meshes.append(
                    extruded_polygon_to_triangle_mesh(
                        spec=plat.prism,
                        element_id=plat.element_id,
                        category=ObstructionCategory.ROW_PLATFORM,
                        row_number=plat.row_number,
                        layer_name=plat.layer_name,
                        metadata=plat_meta,
                    )
                )
            else:
                meshes.append(
                    box_to_triangle_mesh(
                        bbox=plat.bbox,
                        element_id=plat.element_id,
                        category=ObstructionCategory.ROW_PLATFORM,
                        row_number=plat.row_number,
                        layer_name=plat.layer_name,
                        metadata=plat_meta,
                    )
                )

    if cfg.include_aisle_steps:
        for aisle in scene.aisles:
            for ld in aisle.landings:
                if ld.prism is not None:
                    meshes.append(
                        extruded_polygon_to_triangle_mesh(
                            spec=ld.prism,
                            element_id=ld.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=ld.row_number,
                            layer_name=ld.layer_name,
                        )
                    )
                elif ld.oriented_box is not None:
                    meshes.append(
                        oriented_box_to_triangle_mesh(
                            obox=ld.oriented_box,
                            element_id=ld.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=ld.row_number,
                            layer_name=ld.layer_name,
                        )
                    )
                else:
                    meshes.append(
                        box_to_triangle_mesh(
                            bbox=ld.bbox,
                            element_id=ld.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=ld.row_number,
                            layer_name=ld.layer_name,
                        )
                    )
            for st in aisle.steps:
                if st.prism is not None:
                    meshes.append(
                        extruded_polygon_to_triangle_mesh(
                            spec=st.prism,
                            element_id=st.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=st.row_number,
                            layer_name=st.layer_name,
                        )
                    )
                elif st.oriented_box is not None:
                    meshes.append(
                        oriented_box_to_triangle_mesh(
                            obox=st.oriented_box,
                            element_id=st.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=st.row_number,
                            layer_name=st.layer_name,
                        )
                    )
                else:
                    meshes.append(
                        box_to_triangle_mesh(
                            bbox=st.bbox,
                            element_id=st.element_id,
                            category=ObstructionCategory.AISLE_STEP,
                            row_number=st.row_number,
                            layer_name=st.layer_name,
                        )
                    )

    if cfg.include_stage:
        if scene.stage.prism is not None:
            meshes.append(
                extruded_polygon_to_triangle_mesh(
                    spec=scene.stage.prism,
                    element_id=scene.stage.element_id,
                    category=ObstructionCategory.STAGE,
                    layer_name=scene.stage.layer_name,
                )
            )
        else:
            meshes.append(
                box_to_triangle_mesh(
                    bbox=scene.stage.bbox,
                    element_id=scene.stage.element_id,
                    category=ObstructionCategory.STAGE,
                    layer_name=scene.stage.layer_name,
                )
            )

    if cfg.include_vomitories:
        for vom in scene.vomitories:
            meshes.append(
                oriented_box_to_triangle_mesh(
                    obox=vom.left_cheek_obox,
                    element_id=f"{vom.element_id}_CHEEK_L",
                    category=ObstructionCategory.VOMITORY_WALL,
                    layer_name=vom.layer_name,
                    metadata={"vomitory_id": vom.element_id, "tier_id": vom.tier_id},
                )
            )
            meshes.append(
                oriented_box_to_triangle_mesh(
                    obox=vom.right_cheek_obox,
                    element_id=f"{vom.element_id}_CHEEK_R",
                    category=ObstructionCategory.VOMITORY_WALL,
                    layer_name=vom.layer_name,
                    metadata={"vomitory_id": vom.element_id, "tier_id": vom.tier_id},
                )
            )

    if cfg.include_overhangs:
        for oh in scene.overhang_soffits:
            meshes.append(
                extruded_polygon_to_triangle_mesh(
                    spec=oh.soffit_prism,
                    element_id=f"{oh.element_id}_SOFFIT",
                    category=ObstructionCategory.OVERHANG_SOFFIT,
                    layer_name=oh.layer_name,
                    metadata={"upper_tier_id": oh.upper_tier_id},
                )
            )
            if oh.fascia_prism is not None:
                meshes.append(
                    extruded_polygon_to_triangle_mesh(
                        spec=oh.fascia_prism,
                        element_id=f"{oh.element_id}_FASCIA",
                        category=ObstructionCategory.OVERHANG_SOFFIT,
                        layer_name=oh.layer_name,
                        metadata={"upper_tier_id": oh.upper_tier_id},
                    )
                )
            if oh.railing_prism is not None and not bool(oh.metadata.get("glazed_transparent_railing", False)):
                meshes.append(
                    extruded_polygon_to_triangle_mesh(
                        spec=oh.railing_prism,
                        element_id=f"{oh.element_id}_RAILING",
                        category=ObstructionCategory.BALCONY_RAILING,
                        layer_name=oh.layer_name,
                        metadata={"upper_tier_id": oh.upper_tier_id},
                    )
                )

    meshes.extend(extra_meshes)
    return tuple(meshes)


def _segment_aabb_xy_interval(
    ox: float,
    oy: float,
    dx: float,
    dy: float,
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
    s_min: float,
    s_max: float,
) -> Optional[Tuple[float, float]]:
    """Return normalized [s_enter, s_exit] in (0,1) if 2D segment crosses XY box."""
    t0, t1 = s_min, s_max
    for orig, vel, b0, b1 in ((ox, dx, x_min, x_max), (oy, dy, y_min, y_max)):
        if abs(vel) < 1e-15:
            if orig < b0 or orig > b1:
                return None
        else:
            inv = 1.0 / vel
            a = (b0 - orig) * inv
            b = (b1 - orig) * inv
            if a > b:
                a, b = b, a
            if a > t0:
                t0 = a
            if b < t1:
                t1 = b
            if t0 > t1:
                return None
    return (t0, t1)


def _min_vertical_clearance_along_ray(
    origin: Point3D,
    target: Point3D,
    ray_length_m: float,
    seat_id: str,
    seat_row: int,
    meshes: Sequence[TriangleMeshSpec],
    cfg: RayCastConfig,
    seat_tier_id: str = "TIER_01",
    seat_sector_id: str = "SECTOR_01",
) -> Optional[float]:
    """Compute worst-point vertical margin over/under relevant obstacles crossed in XY."""
    dx = target.x_m - origin.x_m
    dy = target.y_m - origin.y_m
    dz = target.z_m - origin.z_m
    s_min = cfg.self_exclusion_m / ray_length_m
    s_max = (ray_length_m - cfg.target_exclusion_m) / ray_length_m
    if s_max <= s_min:
        return None

    relevant_cats = (
        ObstructionCategory.HEAD,
        ObstructionCategory.TORSO,
        ObstructionCategory.CUSTOM_OBSTRUCTION,
        ObstructionCategory.ROW_PLATFORM,
        ObstructionCategory.AISLE_STEP,
        ObstructionCategory.VOMITORY_WALL,
        ObstructionCategory.OVERHANG_SOFFIT,
        ObstructionCategory.BALCONY_RAILING,
    )
    row_forward_cats = (
        ObstructionCategory.HEAD,
        ObstructionCategory.TORSO,
        ObstructionCategory.ROW_PLATFORM,
    )

    min_margin: Optional[float] = None
    for m in meshes:
        if m.owner_seat_id == seat_id:
            continue
        if m.category not in relevant_cats:
            continue
        m_tier = m.metadata.get("tier_id", seat_tier_id)
        m_sector = m.metadata.get("sector_id", seat_sector_id)
        if m.category in row_forward_cats:
            if m_tier != seat_tier_id or m_sector != seat_sector_id:
                continue
            if m.row_number is not None and m.row_number >= seat_row:
                continue
        seg = _segment_aabb_xy_interval(
            origin.x_m,
            origin.y_m,
            dx,
            dy,
            m.bbox.min_pt.x_m,
            m.bbox.max_pt.x_m,
            m.bbox.min_pt.y_m,
            m.bbox.max_pt.y_m,
            s_min,
            s_max,
        )
        if seg is None:
            continue
        z_enter = origin.z_m + seg[0] * dz
        z_exit = origin.z_m + seg[1] * dz
        z_lo = min(z_enter, z_exit)
        z_hi = max(z_enter, z_exit)
        if m.category == ObstructionCategory.OVERHANG_SOFFIT:
            if z_hi <= m.bbox.min_pt.z_m:
                margin = m.bbox.min_pt.z_m - z_hi
            else:
                # Curved overhang mesh bbox can exceed solid XY arc without blocking ray; skip AABB false alarm
                continue
        elif z_lo >= m.bbox.max_pt.z_m:
            margin = z_lo - m.bbox.max_pt.z_m
        elif z_hi <= m.bbox.min_pt.z_m:
            margin = m.bbox.min_pt.z_m - z_hi
        else:
            margin = 0.0
        if min_margin is None or margin < min_margin:
            min_margin = margin
    return min_margin


def _grade_ray(is_clear: bool, min_clearance: Optional[float], cfg: RayCastConfig) -> VisibilityGrade:
    if not is_clear:
        return VisibilityGrade.OBSTRUCTED
    if min_clearance is None or min_clearance >= cfg.good_clearance_m:
        return VisibilityGrade.EXCELLENT
    if min_clearance >= cfg.marginal_clearance_m:
        return VisibilityGrade.GOOD
    return VisibilityGrade.MARGINAL


def _worst_grade(grades: Sequence[VisibilityGrade]) -> VisibilityGrade:
    order = {
        VisibilityGrade.EXCELLENT: 0,
        VisibilityGrade.GOOD: 1,
        VisibilityGrade.MARGINAL: 2,
        VisibilityGrade.OBSTRUCTED: 3,
    }
    return max(grades, key=lambda g: order[g]) if grades else VisibilityGrade.EXCELLENT


def evaluate_scene_visibility_3d(
    scene: SightlineScenePlan,
    config: Optional[RayCastConfig] = None,
    extra_focal_points: Sequence[FocalPointSpec] = (),
    extra_meshes: Sequence[TriangleMeshSpec] = (),
    accel_mode: str = "reference",
    backend: Optional[object] = None,
) -> SceneVisibilityReport:
    """Cast 3D rays for evaluated seats against all built & custom obstacle meshes."""
    cfg = config if config is not None else RayCastConfig()
    meshes = build_scene_obstacle_meshes(scene, config=cfg, extra_meshes=extra_meshes)

    focals: List[FocalPointSpec] = list(scene.focal_points) + list(extra_focal_points)
    if not focals:
        raise ValueError("Scene must contain at least one focal point for 3D ray evaluation.")

    seat_map = {s.seat_id: s for s in scene.seats}
    if scene.layout_config.selected_seat_ids is not None:
        eval_seats = [seat_map[sid] for sid in scene.layout_config.selected_seat_ids if sid in seat_map]
    else:
        eval_seats = list(scene.seats)

    study_row_map = {r.row_number: r for r in scene.study_result.rows}
    mesh_by_id = {m.element_id: m for m in meshes}

    use_accel = (backend is not None) or (str(accel_mode).lower() != "reference")
    batch_hits: Optional[List[Optional[object]]] = None
    bvh = None
    if use_accel:
        from sightline.acceleration import select_ray_backend

        batch_rays: List[Tuple[Point3D, Point3D, frozenset]] = []
        for seat in eval_seats:
            excl = frozenset((seat.head_obstacle.element_id, f"{seat.head_obstacle.element_id}_TORSO"))
            for fp in focals:
                batch_rays.append((seat.eye_point, fp.point, excl))
        active_backend = backend if backend is not None else select_ray_backend(
            len(meshes), len(batch_rays), prefer=accel_mode
        )
        active_backend.prepare(meshes)  # type: ignore[attr-defined]
        batch_hits = active_backend.cast_batch(  # type: ignore[attr-defined]
            batch_rays, cfg.self_exclusion_m, cfg.target_exclusion_m, cfg.intersect_eps_m
        )
    else:
        bvh = build_bvh(meshes)

    ray_results: List[SeatRayVisibilityResult] = []
    seat_summaries: List[SeatVisibilitySummary] = []
    failed_seat_ids: List[str] = []
    discrepancy_seat_ids: List[str] = []
    blocker_breakdown: Dict[str, int] = {}
    grade_breakdown: Dict[str, int] = {g.value: 0 for g in VisibilityGrade}
    clear_primary_count = 0
    obstructed_primary_count = 0

    ray_cursor = 0
    for seat in eval_seats:
        exclude_ids = frozenset((seat.head_obstacle.element_id, f"{seat.head_obstacle.element_id}_TORSO"))
        seat_rays: List[SeatRayVisibilityResult] = []

        for fp in focals:
            priority = cfg.focal_priorities.get(fp.element_id, FocalPriority.PRIMARY)
            dx = fp.point.x_m - seat.eye_point.x_m
            dy = fp.point.y_m - seat.eye_point.y_m
            dz = fp.point.z_m - seat.eye_point.z_m
            ray_len = math.sqrt(dx * dx + dy * dy + dz * dz)
            horiz_len = math.hypot(dx, dy)
            horiz_angle = math.degrees(math.atan2(abs(dx), abs(dy)))
            vert_angle = math.degrees(math.atan2(dz, horiz_len))

            if batch_hits is not None:
                hit = batch_hits[ray_cursor]  # type: ignore[assignment]
            else:
                hit = cast_ray_bvh(
                    origin=seat.eye_point,
                    target=fp.point,
                    meshes=meshes,
                    bvh=bvh,
                    t_min_m=cfg.self_exclusion_m,
                    t_max_offset_m=cfg.target_exclusion_m,
                    eps=cfg.intersect_eps_m,
                    exclude_mesh_ids=exclude_ids,
                )
            ray_cursor += 1
            is_clear = hit is None
            if hit is not None:
                blocker_mesh = mesh_by_id[hit.mesh_id]
                if hit.category == ObstructionCategory.OVERHANG_SOFFIT:
                    min_clear = min(0.0, blocker_mesh.bbox.min_pt.z_m - hit.point.z_m)
                else:
                    min_clear = min(0.0, hit.point.z_m - blocker_mesh.bbox.max_pt.z_m)
            else:
                min_clear = _min_vertical_clearance_along_ray(
                    origin=seat.eye_point,
                    target=fp.point,
                    ray_length_m=ray_len,
                    seat_id=seat.seat_id,
                    seat_row=seat.row_number,
                    meshes=meshes,
                    cfg=cfg,
                    seat_tier_id=seat.tier_id,
                    seat_sector_id=str(seat.metadata.get("sector_id", scene.sector_id)),
                )

            grade = _grade_ray(is_clear, min_clear, cfg)
            ray_res = SeatRayVisibilityResult(
                element_id=f"RAY_{seat.seat_id}_TO_{fp.element_id}",
                seat_id=seat.seat_id,
                row_number=seat.row_number,
                focal_point_id=fp.element_id,
                focal_priority=priority,
                origin_eye=seat.eye_point,
                target_focal=fp.point,
                ray_length_m=ray_len,
                horizontal_angle_from_axis_deg=horiz_angle,
                vertical_angle_deg=vert_angle,
                is_clear_3d=is_clear,
                first_blocker_id=hit.mesh_id if hit is not None else None,
                first_blocker_category=hit.category if hit is not None else None,
                hit_distance_m=hit.distance_m if hit is not None else None,
                hit_point=hit.point if hit is not None else None,
                min_vertical_clearance_m=min_clear,
                grade=grade,
                metadata={
                    "seat_id": seat.seat_id,
                    "row": seat.row_number,
                    "focal_point_id": fp.element_id,
                    "ray_3d_status": "CLEAR" if is_clear else "OBSTRUCTED",
                },
            )
            ray_results.append(ray_res)
            seat_rays.append(ray_res)

        primary_rays = [r for r in seat_rays if r.focal_priority == FocalPriority.PRIMARY]
        eval_primary = primary_rays if primary_rays else seat_rays
        is_primary_clear = all(r.is_clear_3d for r in eval_primary)
        is_all_clear = all(r.is_clear_3d for r in seat_rays)
        first_prim_block = next((r for r in eval_primary if not r.is_clear_3d), None)
        worst = _worst_grade([r.grade for r in eval_primary])
        grade_breakdown[worst.value] = grade_breakdown.get(worst.value, 0) + 1

        if is_primary_clear:
            clear_primary_count += 1
        else:
            obstructed_primary_count += 1
            failed_seat_ids.append(seat.seat_id)
            assert first_prim_block is not None and first_prim_block.first_blocker_category is not None
            cat_key = first_prim_block.first_blocker_category.value
            blocker_breakdown[cat_key] = blocker_breakdown.get(cat_key, 0) + 1

        margins = [r.min_vertical_clearance_m for r in eval_primary if r.min_vertical_clearance_m is not None]
        seat_min_clear = min(margins) if margins else None

        study_row = study_row_map.get(seat.row_number)
        analytical_ok = study_row.meets_target_c_prev_row if study_row is not None else None
        if study_row is None:
            analytical_clear_expected = False
        elif seat.row_number == 1:
            analytical_clear_expected = True
        elif scene.study_result.parameters.staggered and seat.row_number >= 3:
            analytical_clear_expected = bool(
                study_row.meets_target_c_prev_row is True and study_row.clears_two_rows_ahead_head is True
            )
        else:
            analytical_clear_expected = bool(study_row.meets_target_c_prev_row is True)
        discrepancy = bool(analytical_clear_expected and not is_primary_clear)
        if discrepancy:
            discrepancy_seat_ids.append(seat.seat_id)

        seat_summaries.append(
            SeatVisibilitySummary(
                seat_id=seat.seat_id,
                row_number=seat.row_number,
                bay_index=seat.bay_index,
                bay_side=seat.bay_side,
                is_primary_clear=is_primary_clear,
                is_all_clear=is_all_clear,
                worst_grade=worst,
                min_vertical_clearance_m=seat_min_clear,
                first_primary_blocker_id=first_prim_block.first_blocker_id if first_prim_block else None,
                first_primary_blocker_category=first_prim_block.first_blocker_category if first_prim_block else None,
                analytical_c_prev_row_m=seat.analytical_c_prev_row_m,
                analytical_meets_target=analytical_ok,
                analytical_vs_3d_discrepancy=discrepancy,
            )
        )

    return SceneVisibilityReport(
        plan_id=scene.plan_id,
        unit_system=scene.unit_system,
        ray_config=cfg,
        total_evaluated_seats=len(eval_seats),
        total_rays=len(ray_results),
        clear_primary_count=clear_primary_count,
        obstructed_primary_count=obstructed_primary_count,
        failed_seat_ids=tuple(failed_seat_ids),
        discrepancy_seat_ids=tuple(discrepancy_seat_ids),
        blocker_breakdown=blocker_breakdown,
        grade_breakdown=grade_breakdown,
        ray_results=tuple(ray_results),
        seat_summaries=tuple(seat_summaries),
        assumptions_disclaimer=_VISIBILITY_DISCLAIMER,
    )
