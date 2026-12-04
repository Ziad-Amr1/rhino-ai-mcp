"""Wheelchair super-riser sizing, accessible bay placement, and standing-crowd 3D analysis."""

from dataclasses import dataclass, replace
from enum import Enum
import math
from typing import Dict, List, Optional, Sequence, Tuple

from sightline.geometry_models import (
    BoundingBox3D,
    Frame3D,
    HeadObstacleSpec,
    OrientedBox3D,
    Point3D,
    SeatInstance,
    SightlineScenePlan,
    Vector3D,
    WheelchairBaySpec,
)
from sightline.ray_models import RayCastConfig, SceneVisibilityReport
from sightline.visibility import evaluate_scene_visibility_3d


class SpectatorPosture(str, Enum):
    """Spectator eye-height posture condition for sightline evaluation."""

    SEATED = "SEATED"
    WHEELCHAIR = "WHEELCHAIR"
    STANDING = "STANDING"


@dataclass(frozen=True)
class WheelchairBayConfig:
    """Accessible wheelchair bay + companion seat geometry & super-riser target."""

    row_number: int
    bay_index: int = 1
    tier_id: str = "TIER_01"
    deck_width_m: float = 1.40
    deck_depth_m: float = 1.40
    wheelchair_eye_above_deck_m: float = 1.20
    standing_head_crown_above_floor_m: float = 1.82
    target_c_value_m: float = 0.120
    extra_radial_setback_m: float = 0.45


@dataclass(frozen=True)
class StandingScenarioConfig:
    """Configuration for elevated standing-crowd eye/head simulation."""

    standing_eye_delta_m: float = 0.58
    standing_row_numbers: Optional[Tuple[int, ...]] = None


@dataclass(frozen=True)
class StandingVisibilityComparison:
    """Comparison of 3D sightline clear counts under seated vs standing crowd ahead."""

    seated_clear_count: int
    standing_clear_count: int
    seated_total_seats: int
    wheelchair_bay_clear_ids: Tuple[str, ...]
    wheelchair_bay_blocked_ids: Tuple[str, ...]
    wheelchair_clear_under_standing: bool
    standing_report: SceneVisibilityReport


def compute_wheelchair_super_riser_m(
    d_wheelchair_m: float,
    d_ahead_m: float,
    floor_ahead_z_m: float,
    base_row_floor_z_m: float,
    aps_z_m: float,
    standing_head_crown_above_floor_m: float = 1.82,
    wheelchair_eye_above_deck_m: float = 1.20,
    target_c_value_m: float = 0.120,
) -> Tuple[float, float]:
    """Return (required_deck_floor_z_m, super_riser_height_m) clearing standing row ahead."""
    if d_ahead_m <= 0.0 or d_wheelchair_m <= d_ahead_m:
        raise ValueError("Require 0 < d_ahead_m < d_wheelchair_m for super-riser calculation.")
    z_standing_crown = floor_ahead_z_m + standing_head_crown_above_floor_m
    z_clearance_line_at_ahead = z_standing_crown + target_c_value_m
    z_eye_req = aps_z_m + ((z_clearance_line_at_ahead - aps_z_m) * d_wheelchair_m) / d_ahead_m
    z_deck_req = z_eye_req - wheelchair_eye_above_deck_m
    super_riser = max(0.0, z_deck_req - base_row_floor_z_m)
    return (z_deck_req, super_riser)


def attach_wheelchair_bays(
    scene: SightlineScenePlan,
    configs: Sequence[WheelchairBayConfig],
) -> SightlineScenePlan:
    """Attach accessible super-riser WheelchairBaySpec decks cleanly onto an existing scene."""
    if not configs:
        return scene

    foc_primary = scene.focal_points[0].point
    low_primary_focals = [
        f.point
        for f in scene.focal_points
        if f.point.z_m <= foc_primary.z_m + 1.0
    ] or [foc_primary]

    seats_by_key: Dict[Tuple[str, int, int], List[SeatInstance]] = {}
    rows_seats: Dict[Tuple[str, int], List[SeatInstance]] = {}
    for s in scene.seats:
        seats_by_key.setdefault((s.tier_id, s.row_number, s.bay_index), []).append(s)
        rows_seats.setdefault((s.tier_id, s.row_number), []).append(s)

    bays: List[WheelchairBaySpec] = list(scene.wheelchair_bays)
    for idx, wc in enumerate(configs, start=1):
        cand = seats_by_key.get((wc.tier_id, wc.row_number, wc.bay_index), [])
        if not cand:
            raise ValueError(
                f"Cannot anchor WheelchairBayConfig at tier='{wc.tier_id}', row={wc.row_number}, bay={wc.bay_index}."
            )
        anchor = cand[len(cand) // 2]
        frame = anchor.frame or Frame3D(
            origin=anchor.seat_center,
            x_axis=Vector3D(1.0, 0.0, 0.0),
            y_axis=Vector3D(0.0, 1.0, 0.0),
            z_axis=Vector3D(0.0, 0.0, 1.0),
        )
        base_floor = anchor.seat_bbox.min_pt.z_m
        deck_center_xy = frame.local_to_world(0.0, wc.extra_radial_setback_m, 0.0)
        ahead_row = wc.row_number if wc.extra_radial_setback_m > 0.05 else (wc.row_number - 1)

        best_z_deck = base_floor
        for r_ahead in range(1, ahead_row + 1):
            ahead_list = seats_by_key.get((wc.tier_id, r_ahead, wc.bay_index)) or rows_seats.get((wc.tier_id, r_ahead), [])
            if not ahead_list:
                continue
            ahead_seat = ahead_list[len(ahead_list) // 2]
            floor_ahead = ahead_seat.seat_bbox.min_pt.z_m
            ax, ay = ahead_seat.eye_point.x_m, ahead_seat.eye_point.y_m
            for fp in low_primary_focals:
                vx_f = fp.x_m - deck_center_xy.x_m
                vy_f = fp.y_m - deck_center_xy.y_m
                d_wc_f = math.hypot(vx_f, vy_f)
                d_ahead_f = math.hypot(ax - fp.x_m, ay - fp.y_m)
                forward_dot = (ax - deck_center_xy.x_m) * vx_f + (ay - deck_center_xy.y_m) * vy_f
                if forward_dot > 0.0 and d_ahead_f > 0.50 and d_wc_f > d_ahead_f + 0.10:
                    z_req, _ = compute_wheelchair_super_riser_m(
                        d_wheelchair_m=d_wc_f,
                        d_ahead_m=d_ahead_f,
                        floor_ahead_z_m=floor_ahead,
                        base_row_floor_z_m=base_floor,
                        aps_z_m=fp.z_m,
                        standing_head_crown_above_floor_m=wc.standing_head_crown_above_floor_m,
                        wheelchair_eye_above_deck_m=wc.wheelchair_eye_above_deck_m,
                        target_c_value_m=wc.target_c_value_m,
                    )
                    if z_req > best_z_deck:
                        best_z_deck = z_req

        z_deck = best_z_deck
        super_riser = max(0.0, best_z_deck - base_floor)

        deck_top = max(base_floor, z_deck)
        slab_h = max(0.20, super_riser + 0.20)
        deck_center = Point3D(deck_center_xy.x_m, deck_center_xy.y_m, deck_top - 0.5 * slab_h)
        deck_frame = Frame3D(origin=deck_center, x_axis=frame.x_axis, y_axis=frame.y_axis, z_axis=frame.z_axis)
        deck_obox = OrientedBox3D(
            center=deck_center,
            frame=deck_frame,
            size_x_m=wc.deck_width_m,
            size_y_m=wc.deck_depth_m,
            size_z_m=slab_h,
        )
        wc_eye = Point3D(deck_center_xy.x_m, deck_center_xy.y_m, deck_top + wc.wheelchair_eye_above_deck_m)
        comp_xy = frame.local_to_world(0.45, wc.extra_radial_setback_m, 0.0)
        comp_center = Point3D(comp_xy.x_m, comp_xy.y_m, deck_top + 0.45)

        bays.append(
            WheelchairBaySpec(
                element_id=f"WC_BAY_{wc.tier_id}_R{wc.row_number:02d}_B{wc.bay_index}_{idx:02d}",
                row_number=wc.row_number,
                bay_index=wc.bay_index,
                deck_obox=deck_obox,
                companion_seat_center=comp_center,
                wheelchair_eye_point=wc_eye,
                super_riser_height_m=super_riser,
                deck_width_m=wc.deck_width_m,
                deck_depth_m=wc.deck_depth_m,
                bbox=deck_obox.to_aabb(),
                tier_id=wc.tier_id,
                tier_index=anchor.tier_index,
                metadata={
                    "row_number": wc.row_number,
                    "deck_top_z_m": deck_top,
                    "super_riser_height_m": super_riser,
                },
            )
        )

    return replace(scene, wheelchair_bays=tuple(bays))


def evaluate_standing_crowd_visibility(
    scene: SightlineScenePlan,
    standing_cfg: Optional[StandingScenarioConfig] = None,
    ray_config: Optional[RayCastConfig] = None,
) -> StandingVisibilityComparison:
    """Evaluate 3D sightlines when seated rows stand up, including super-riser wheelchair bays."""
    scfg = standing_cfg if standing_cfg is not None else StandingScenarioConfig()
    rcfg = ray_config if ray_config is not None else RayCastConfig(include_torsos=True)

    seated_report = evaluate_scene_visibility_3d(scene, config=rcfg)

    def _raise_bbox_z(bb: BoundingBox3D, dz: float) -> BoundingBox3D:
        return BoundingBox3D(
            min_pt=Point3D(bb.min_pt.x_m, bb.min_pt.y_m, bb.min_pt.z_m + dz),
            max_pt=Point3D(bb.max_pt.x_m, bb.max_pt.y_m, bb.max_pt.z_m + dz),
        )

    def _raise_obox_z(ob: OrientedBox3D, dz: float) -> OrientedBox3D:
        return OrientedBox3D(
            center=Point3D(ob.center.x_m, ob.center.y_m, ob.center.z_m + dz),
            frame=Frame3D(
                origin=Point3D(ob.frame.origin.x_m, ob.frame.origin.y_m, ob.frame.origin.z_m + dz),
                x_axis=ob.frame.x_axis,
                y_axis=ob.frame.y_axis,
                z_axis=ob.frame.z_axis,
            ),
            size_x_m=ob.size_x_m,
            size_y_m=ob.size_y_m,
            size_z_m=ob.size_z_m,
        )

    elevated_seats: List[SeatInstance] = []
    for s in scene.seats:
        applies = (scfg.standing_row_numbers is None) or (s.row_number in scfg.standing_row_numbers)
        dz = scfg.standing_eye_delta_m if applies else 0.0
        ho = s.head_obstacle
        z_floor_s = s.seat_bbox.min_pt.z_m
        standing_head_bot = ho.bbox.min_pt.z_m + dz
        standing_torso_bot = z_floor_s + 0.45
        if applies and standing_head_bot > standing_torso_bot + 0.01:
            t_frame = ho.oriented_box.frame if ho.oriented_box is not None else Frame3D(
                origin=ho.center,
                x_axis=Vector3D(1.0, 0.0, 0.0),
                y_axis=Vector3D(0.0, 1.0, 0.0),
                z_axis=Vector3D(0.0, 0.0, 1.0),
            )
            t_center = Point3D(ho.center.x_m, ho.center.y_m, 0.5 * (standing_torso_bot + standing_head_bot))
            stand_torso_ob: Optional[OrientedBox3D] = OrientedBox3D(
                center=t_center,
                frame=Frame3D(origin=t_center, x_axis=t_frame.x_axis, y_axis=t_frame.y_axis, z_axis=t_frame.z_axis),
                size_x_m=0.44,
                size_y_m=0.24,
                size_z_m=standing_head_bot - standing_torso_bot,
            )
            stand_torso_bb: Optional[BoundingBox3D] = stand_torso_ob.to_aabb()
        else:
            stand_torso_ob = ho.torso_oriented_box
            stand_torso_bb = ho.torso_bbox

        new_ho = HeadObstacleSpec(
            element_id=ho.element_id,
            seat_id=ho.seat_id,
            row_number=ho.row_number,
            center=Point3D(ho.center.x_m, ho.center.y_m, ho.center.z_m + dz),
            width_m=ho.width_m,
            depth_m=ho.depth_m,
            height_m=ho.height_m,
            crown_z_m=ho.crown_z_m + dz,
            bbox=_raise_bbox_z(ho.bbox, dz),
            torso_bbox=stand_torso_bb,
            oriented_box=_raise_obox_z(ho.oriented_box, dz) if ho.oriented_box is not None else None,
            torso_oriented_box=stand_torso_ob,
            provenance=ho.provenance,
            layer_name=ho.layer_name,
            metadata={**dict(ho.metadata), "tier_id": s.tier_id, "sector_id": str(s.metadata.get("sector_id", scene.sector_id))},
        )
        elevated_seats.append(replace(s, head_obstacle=new_ho))

    standing_rcfg = replace(rcfg, include_torsos=True)
    standing_obstacle_scene = replace(scene, seats=tuple(elevated_seats))
    standing_report = evaluate_scene_visibility_3d(standing_obstacle_scene, config=standing_rcfg)

    # Evaluate each WheelchairBaySpec eye position against the standing-obstacle scene by adding virtual WC probes
    wc_clear_ids: List[str] = []
    wc_blocked_ids: List[str] = []
    if scene.wheelchair_bays:
        wc_seats: List[SeatInstance] = list(elevated_seats)
        for wb in scene.wheelchair_bays:
            dummy_frame = wb.deck_obox.frame
            wc_head_box = OrientedBox3D(
                center=wb.wheelchair_eye_point,
                frame=dummy_frame,
                size_x_m=0.18,
                size_y_m=0.20,
                size_z_m=0.22,
            )
            wc_ho = HeadObstacleSpec(
                element_id=f"HEAD_{wb.element_id}",
                seat_id=wb.element_id,
                row_number=wb.row_number,
                center=wb.wheelchair_eye_point,
                width_m=0.18,
                depth_m=0.20,
                height_m=0.22,
                crown_z_m=wb.wheelchair_eye_point.z_m + 0.11,
                bbox=wc_head_box.to_aabb(),
                oriented_box=wc_head_box,
            )
            wc_seats.append(
                SeatInstance(
                    element_id=f"PROBE_{wb.element_id}",
                    seat_id=wb.element_id,
                    row_number=wb.row_number,
                    bay_index=wb.bay_index,
                    bay_side="ACCESSIBLE",
                    seat_index_in_bay=1,
                    stagger_offset_m=0.0,
                    seat_center=wb.companion_seat_center,
                    eye_point=wb.wheelchair_eye_point,
                    seat_bbox=wb.bbox,
                    head_obstacle=wc_ho,
                    analytical_c_prev_row_m=None,
                    analytical_c_two_rows_ahead_m=None,
                    frame=dummy_frame,
                    seat_oriented_box=wb.deck_obox,
                    tier_id=wb.tier_id,
                    tier_index=wb.tier_index,
                )
            )
        wc_scene = replace(standing_obstacle_scene, seats=tuple(wc_seats))
        wc_rep = evaluate_scene_visibility_3d(wc_scene, config=standing_rcfg)
        wc_sum_map = {s.seat_id: s for s in wc_rep.seat_summaries}
        for wb in scene.wheelchair_bays:
            s_res = wc_sum_map[wb.element_id]
            if s_res.is_primary_clear:
                wc_clear_ids.append(wb.element_id)
            else:
                wc_blocked_ids.append(wb.element_id)

    return StandingVisibilityComparison(
        seated_clear_count=seated_report.clear_primary_count,
        standing_clear_count=standing_report.clear_primary_count,
        seated_total_seats=seated_report.total_evaluated_seats,
        wheelchair_bay_clear_ids=tuple(wc_clear_ids),
        wheelchair_bay_blocked_ids=tuple(wc_blocked_ids),
        wheelchair_clear_under_standing=(len(wc_blocked_ids) == 0 and len(wc_clear_ids) > 0),
        standing_report=standing_report,
    )
