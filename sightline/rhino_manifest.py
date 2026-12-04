"""Unified deterministic render & sync manifest builder for offline .3dm export and live Rhino sync."""

import hashlib
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.geometry_models import BoundingBox3D, ExtrudedPolygonSpec, FocalPointSpec, OrientedBox3D, SightlineScenePlan
from sightline.ray_models import ObstructionCategory, SceneVisibilityReport, TriangleMeshSpec
from sightline.raycast_py import extruded_polygon_to_triangle_mesh, oriented_box_to_triangle_mesh

PROTECTED_REFERENCE_FILENAMES = frozenset({"untitled.3dm", "full script.gh"})


def compute_item_hash(payload: Mapping[str, Any]) -> str:
    """Return deterministic 16-char SHA-256 hex digest for canonical JSON item payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def build_scene_render_manifest(
    scene: SightlineScenePlan,
    visibility_report: Optional[SceneVisibilityReport] = None,
    extra_focal_points: Sequence[FocalPointSpec] = (),
    custom_meshes: Sequence[TriangleMeshSpec] = (),
    layer_prefix: str = "ArenaSightline",
    include_head_obstacles: bool = True,
    include_torso_obstacles: bool = True,
    include_rays: bool = True,
    include_custom_meshes: bool = True,
    safety_policy: Optional[Mapping[str, Any]] = None,
    save_path: Optional[str] = None,
    inject_failure_after_create_index: Optional[int] = None,
) -> Dict[str, Any]:
    """Build single canonical JSON-serializable manifest shared by export and live sync."""
    if save_path and os.path.basename(save_path).lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(f"Refusing save_path targeting protected file '{save_path}'.")

    prefix = f"{layer_prefix}::{scene.plan_id}"
    items: List[Dict[str, Any]] = []

    def _box_item(
        eid: str,
        suffix: str,
        cat: str,
        color: Tuple[int, int, int, int],
        min_pt: Tuple[float, float, float],
        max_pt: Tuple[float, float, float],
    ) -> Dict[str, Any]:
        core: Dict[str, Any] = {
            "element_id": eid,
            "layer": f"{prefix}::{suffix}",
            "category": cat,
            "color_rgba": list(color),
            "geometry_kind": "box",
            "min": [round(float(v), 9) for v in min_pt],
            "max": [round(float(v), 9) for v in max_pt],
        }
        core["hash"] = compute_item_hash(core)
        return core

    def _mesh_item(
        eid: str,
        suffix: str,
        cat: str,
        color: Tuple[int, int, int, int],
        mesh: TriangleMeshSpec,
    ) -> Dict[str, Any]:
        core: Dict[str, Any] = {
            "element_id": eid,
            "layer": f"{prefix}::{suffix}",
            "category": cat,
            "color_rgba": list(color),
            "geometry_kind": "mesh",
            "vertices": [[round(float(v.x_m), 9), round(float(v.y_m), 9), round(float(v.z_m), 9)] for v in mesh.vertices],
            "triangles": [[int(i) for i in t] for t in mesh.triangles],
        }
        core["hash"] = compute_item_hash(core)
        return core

    def _solid_item(
        eid: str,
        suffix: str,
        cat: str,
        color: Tuple[int, int, int, int],
        bbox: BoundingBox3D,
        prism: Optional[ExtrudedPolygonSpec] = None,
        obox: Optional[OrientedBox3D] = None,
        obst_cat: ObstructionCategory = ObstructionCategory.CUSTOM_OBSTRUCTION,
    ) -> Dict[str, Any]:
        if prism is not None:
            mesh = extruded_polygon_to_triangle_mesh(prism, eid, obst_cat, layer_name=f"{prefix}::{suffix}")
            return _mesh_item(eid, suffix, cat, color, mesh)
        if obox is not None:
            mesh = oriented_box_to_triangle_mesh(obox, eid, obst_cat, layer_name=f"{prefix}::{suffix}")
            return _mesh_item(eid, suffix, cat, color, mesh)
        return _box_item(
            eid,
            suffix,
            cat,
            color,
            (bbox.min_pt.x_m, bbox.min_pt.y_m, bbox.min_pt.z_m),
            (bbox.max_pt.x_m, bbox.max_pt.y_m, bbox.max_pt.z_m),
        )

    # 1. Stage
    items.append(
        _solid_item(
            scene.stage.element_id,
            "01_Stage",
            "STAGE",
            (70, 90, 120, 255),
            scene.stage.bbox,
            prism=scene.stage.prism,
            obst_cat=ObstructionCategory.STAGE,
        )
    )

    # 2. Scene focal points + deduplicated extra focal points
    seen_focals = set()
    all_focals = list(scene.focal_points) + list(extra_focal_points)
    for fp in all_focals:
        if fp.element_id in seen_focals:
            continue
        seen_focals.add(fp.element_id)
        core: Dict[str, Any] = {
            "element_id": fp.element_id,
            "layer": f"{prefix}::02_FocalPoints",
            "category": "FOCAL_POINT",
            "color_rgba": [255, 200, 0, 255],
            "geometry_kind": "point",
            "point": [round(float(fp.point.x_m), 9), round(float(fp.point.y_m), 9), round(float(fp.point.z_m), 9)],
        }
        core["hash"] = compute_item_hash(core)
        items.append(core)

    # 3. Split row platforms
    for plat in scene.row_platforms:
        items.append(
            _solid_item(
                plat.element_id,
                "03_RowPlatforms",
                "ROW_PLATFORM",
                (140, 150, 165, 255),
                plat.bbox,
                prism=plat.prism,
                obst_cat=ObstructionCategory.ROW_PLATFORM,
            )
        )

    # 4. Aisle landings & grounded solid stair steps
    for aisle in scene.aisles:
        for ld in aisle.landings:
            items.append(
                _solid_item(
                    ld.element_id,
                    "04_AisleStairs",
                    "AISLE_LANDING",
                    (180, 155, 115, 255),
                    ld.bbox,
                    prism=ld.prism,
                    obox=ld.oriented_box,
                    obst_cat=ObstructionCategory.AISLE_STEP,
                )
            )
        for st in aisle.steps:
            items.append(
                _solid_item(
                    st.element_id,
                    "04_AisleStairs",
                    "AISLE_STEP",
                    (195, 165, 120, 255),
                    st.bbox,
                    prism=st.prism,
                    obox=st.oriented_box,
                    obst_cat=ObstructionCategory.AISLE_STEP,
                )
            )

    # 5. Seats, head obstacles & torso proxies
    summary_map = {s.seat_id: s for s in visibility_report.seat_summaries} if visibility_report else {}
    for seat in scene.seats:
        s_sum = summary_map.get(seat.seat_id)
        if s_sum is None:
            seat_color = (65, 135, 210, 255)
        elif not s_sum.is_primary_clear:
            seat_color = (220, 50, 50, 255)
        elif s_sum.worst_grade.value == "MARGINAL":
            seat_color = (235, 165, 35, 255)
        else:
            seat_color = (45, 175, 85, 255)

        items.append(
            _solid_item(
                seat.element_id,
                "05_Seats",
                "SEAT",
                seat_color,
                seat.seat_bbox,
                obox=seat.seat_oriented_box,
                obst_cat=ObstructionCategory.CUSTOM_OBSTRUCTION,
            )
        )
        if include_head_obstacles:
            items.append(
                _solid_item(
                    seat.head_obstacle.element_id,
                    "06_HeadObstacles",
                    "HEAD",
                    (235, 195, 160, 255),
                    seat.head_obstacle.bbox,
                    obox=seat.head_obstacle.oriented_box,
                    obst_cat=ObstructionCategory.HEAD,
                )
            )
            if include_torso_obstacles and seat.head_obstacle.torso_bbox is not None:
                items.append(
                    _solid_item(
                        f"{seat.head_obstacle.element_id}_TORSO",
                        "06_HeadObstacles",
                        "TORSO",
                        (180, 155, 130, 255),
                        seat.head_obstacle.torso_bbox,
                        obox=seat.head_obstacle.torso_oriented_box,
                        obst_cat=ObstructionCategory.TORSO,
                    )
                )

    # 6. Vomitories, overhang soffits, and wheelchair bays
    for vom in scene.vomitories:
        items.append(
            _solid_item(
                f"{vom.element_id}_CHEEK_L",
                "09_Vomitories",
                "VOMITORY_WALL",
                (170, 120, 95, 255),
                vom.left_cheek_obox.to_aabb(),
                obox=vom.left_cheek_obox,
                obst_cat=ObstructionCategory.VOMITORY_WALL,
            )
        )
        items.append(
            _solid_item(
                f"{vom.element_id}_CHEEK_R",
                "09_Vomitories",
                "VOMITORY_WALL",
                (170, 120, 95, 255),
                vom.right_cheek_obox.to_aabb(),
                obox=vom.right_cheek_obox,
                obst_cat=ObstructionCategory.VOMITORY_WALL,
            )
        )
        items.append(
            _solid_item(
                f"{vom.element_id}_RAMP",
                "09_Vomitories",
                "VOMITORY_RAMP",
                (155, 135, 110, 255),
                vom.floor_ramp_obox.to_aabb(),
                obox=vom.floor_ramp_obox,
                obst_cat=ObstructionCategory.AISLE_STEP,
            )
        )

    for oh in scene.overhang_soffits:
        items.append(
            _solid_item(
                f"{oh.element_id}_SOFFIT",
                "10_OverhangSoffits",
                "OVERHANG_SOFFIT",
                (115, 125, 140, 255),
                oh.soffit_prism.to_aabb(),
                prism=oh.soffit_prism,
                obst_cat=ObstructionCategory.OVERHANG_SOFFIT,
            )
        )
        if oh.fascia_prism is not None:
            items.append(
                _solid_item(
                    f"{oh.element_id}_FASCIA",
                    "10_OverhangSoffits",
                    "OVERHANG_FASCIA",
                    (95, 105, 125, 255),
                    oh.fascia_prism.to_aabb(),
                    prism=oh.fascia_prism,
                    obst_cat=ObstructionCategory.OVERHANG_SOFFIT,
                )
            )
        if oh.railing_prism is not None:
            items.append(
                _solid_item(
                    f"{oh.element_id}_RAILING",
                    "10_OverhangSoffits",
                    "BALCONY_RAILING",
                    (185, 210, 225, 255),
                    oh.railing_prism.to_aabb(),
                    prism=oh.railing_prism,
                    obst_cat=ObstructionCategory.BALCONY_RAILING,
                )
            )

    for wb in scene.wheelchair_bays:
        items.append(
            _solid_item(
                wb.element_id,
                "11_WheelchairBays",
                "WHEELCHAIR_BAY",
                (70, 185, 220, 255),
                wb.deck_obox.to_aabb(),
                obox=wb.deck_obox,
                obst_cat=ObstructionCategory.ROW_PLATFORM,
            )
        )

    # 7. Custom obstructions (deterministic coordinate-based hash)
    if include_custom_meshes:
        for spec in custom_meshes:
            core = {
                "element_id": spec.element_id,
                "layer": f"{prefix}::08_CustomObstructions",
                "category": spec.category.value,
                "color_rgba": [165, 65, 175, 255],
                "geometry_kind": "mesh",
                "vertices": [[round(float(v.x_m), 9), round(float(v.y_m), 9), round(float(v.z_m), 9)] for v in spec.vertices],
                "triangles": [[int(i) for i in t] for t in spec.triangles],
            }
            core["hash"] = compute_item_hash(core)
            items.append(core)

    # 7. Sightline rays
    if include_rays:
        if visibility_report is not None:
            for ray in visibility_report.ray_results:
                is_high_ball = ray.focal_priority.value == "HIGH_BALL"
                if is_high_ball:
                    suffix = "07_Rays_HighBall_Clear" if ray.is_clear_3d else "07_Rays_HighBall_Blocked"
                    color = [75, 180, 255, 255] if ray.is_clear_3d else [220, 80, 220, 255]
                else:
                    suffix = "07_Rays_Clear" if ray.is_clear_3d else "07_Rays_Blocked"
                    color = [40, 190, 90, 255] if ray.is_clear_3d else [235, 45, 45, 255]
                core = {
                    "element_id": ray.element_id,
                    "layer": f"{prefix}::{suffix}",
                    "category": "RAY_3D",
                    "color_rgba": color,
                    "geometry_kind": "line",
                    "start": [round(float(ray.origin_eye.x_m), 9), round(float(ray.origin_eye.y_m), 9), round(float(ray.origin_eye.z_m), 9)],
                    "end": [round(float(ray.target_focal.x_m), 9), round(float(ray.target_focal.y_m), 9), round(float(ray.target_focal.z_m), 9)],
                }
                core["hash"] = compute_item_hash(core)
                items.append(core)
        else:
            for ray in scene.rays:
                core = {
                    "element_id": ray.element_id,
                    "layer": f"{prefix}::07_Rays_Pending",
                    "category": "RAY_PENDING",
                    "color_rgba": [160, 160, 160, 255],
                    "geometry_kind": "line",
                    "start": [round(float(ray.origin_eye.x_m), 9), round(float(ray.origin_eye.y_m), 9), round(float(ray.origin_eye.z_m), 9)],
                    "end": [round(float(ray.target_focal.x_m), 9), round(float(ray.target_focal.y_m), 9), round(float(ray.target_focal.z_m), 9)],
                }
                core["hash"] = compute_item_hash(core)
                items.append(core)

    manifest: Dict[str, Any] = {
        "plan_id": scene.plan_id,
        "unit_system": scene.unit_system,
        "safety_policy": dict(safety_policy) if safety_policy is not None else {},
        "save_path": os.path.abspath(save_path) if save_path else None,
        "items": items,
    }
    if inject_failure_after_create_index is not None:
        manifest["inject_failure_after_create_index"] = int(inject_failure_after_create_index)
    return manifest
