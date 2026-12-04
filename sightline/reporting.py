"""End-to-end MVP pipeline orchestration and automated traceable reporting (Stage 8.1 MVP)."""

from dataclasses import dataclass, field
import json
import os
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Tuple

from rhino_client import RhinoClient
from sightline.curved_layout import CurvedLayoutConfig, build_curved_seating_scene
from sightline.formulas import solve_isocidomal_profile, solve_zoned_profile
from sightline.geometry_models import (
    BoundingBox3D,
    FocalPointSpec,
    Point3D,
    SeatingLayoutConfig,
    SightlineScenePlan,
)
from sightline.layout import build_straight_seating_scene
from sightline.models import ArenaScenario, SightlineParameters, ZoneSpec
from sightline.ray_models import (
    FocalPriority,
    ObstructionCategory,
    RayCastConfig,
    SceneVisibilityReport,
    TriangleMeshSpec,
)
from sightline.raycast_py import box_to_triangle_mesh
from sightline.rhino_export import RhinoExportManifest, export_scene_to_3dm
from sightline.rhino_sync import (
    LiveSyncResult,
    RayParityReport,
    SyncSafetyPolicy,
    capture_live_rhino_views,
    save_live_rhino_document,
    sync_scene_to_live_rhino,
    verify_rhinocommon_ray_parity,
)
from sightline.visibility import evaluate_scene_visibility_3d


@dataclass(frozen=True)
class ArenaMvpConfig:
    """Structured configuration for an end-to-end straight or curved arena sightline study."""

    plan_id: str
    parameters: SightlineParameters
    layout_config: SeatingLayoutConfig = field(default_factory=SeatingLayoutConfig)
    ray_config: RayCastConfig = field(default_factory=RayCastConfig)
    extra_focal_points: Tuple[FocalPointSpec, ...] = ()
    extra_obstacles: Tuple[TriangleMeshSpec, ...] = ()
    output_3dm_path: Optional[str] = None
    report_dir: Optional[str] = None
    profile_mode: str = "isocidomal"
    zones: Tuple[ZoneSpec, ...] = ()
    topology: str = "straight"
    curved_layout_config: Optional[CurvedLayoutConfig] = None


@dataclass(frozen=True)
class MvpExecutionResult:
    """Complete verified output bundle from running an ArenaMvpConfig end to end."""

    config: ArenaMvpConfig
    scene: SightlineScenePlan
    visibility_report: SceneVisibilityReport
    offline_export: Optional[RhinoExportManifest] = None
    live_sync_first: Optional[LiveSyncResult] = None
    live_sync_repeat: Optional[LiveSyncResult] = None
    live_ray_parity: Optional[RayParityReport] = None
    captured_views: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    report_json_path: Optional[str] = None
    report_md_path: Optional[str] = None
    saved_live_3dm_path: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "captured_views",
            MappingProxyType(dict(self.captured_views)) if self.captured_views else MappingProxyType({}),
        )


def load_mvp_config_from_dict(raw: Mapping[str, Any]) -> ArenaMvpConfig:
    """Parse a structured dictionary/JSON config into an immutable ArenaMvpConfig."""
    p = raw.get("parameters", {})
    scenario_val = p.get("scenario", ArenaScenario.CONCERT_END_STAGE.value)
    params = SightlineParameters(
        num_rows=int(p.get("num_rows", 6)),
        first_row_distance_m=float(p.get("first_row_distance_m", 4.0)),
        row_tread_m=float(p.get("row_tread_m", 0.90)),
        stage_height_m=float(p.get("stage_height_m", 1.0)),
        aps_height_above_stage_m=float(p.get("aps_height_above_stage_m", 0.05)),
        first_row_eye_above_aps_m=float(p.get("first_row_eye_above_aps_m", 0.60)),
        eye_height_m=float(p.get("eye_height_m", 1.12)),
        head_top_offset_m=float(p.get("head_top_offset_m", 0.13)),
        head_width_m=float(p.get("head_width_m", 0.18)),
        seat_width_m=float(p.get("seat_width_m", 0.53)),
        target_c_value_m=float(p.get("target_c_value_m", 0.150)),
        staggered=bool(p.get("staggered", False)),
        target_focal_width_m=float(p.get("target_focal_width_m", 8.0)),
        min_aisle_riser_m=float(p.get("min_aisle_riser_m", 0.10)),
        max_aisle_riser_m=float(p.get("max_aisle_riser_m", 0.18)),
        min_aisle_going_m=float(p.get("min_aisle_going_m", 0.28)),
        max_rake_angle_deg=float(p.get("max_rake_angle_deg", 35.0)),
        scenario=ArenaScenario(scenario_val),
    )

    lc = raw.get("layout", {})
    layout_cfg = SeatingLayoutConfig(
        seats_per_bay=int(lc.get("seats_per_bay", 4)),
        num_bays=int(lc.get("num_bays", 2)),
        aisle_width_m=float(lc.get("aisle_width_m", 1.20)),
        seat_depth_m=float(lc.get("seat_depth_m", 0.50)),
        seat_height_m=float(lc.get("seat_height_m", 0.85)),
        seat_pan_height_m=float(lc.get("seat_pan_height_m", 0.45)),
        seat_rear_clearance_m=float(lc.get("seat_rear_clearance_m", 0.05)),
        eye_offset_from_row_back_m=float(lc.get("eye_offset_from_row_back_m", 0.25)),
        platform_slab_thickness_m=float(lc.get("platform_slab_thickness_m", 0.20)),
        stage_depth_m=float(lc.get("stage_depth_m", 4.00)),
        stage_width_m=float(lc["stage_width_m"]) if lc.get("stage_width_m") is not None else None,
        head_depth_m=float(lc.get("head_depth_m", 0.20)),
        include_torso_obstacles=bool(lc.get("include_torso_obstacles", False)),
        stagger_trim_outer_seat=bool(lc.get("stagger_trim_outer_seat", False)),
    )

    rc = raw.get("raycast", {})
    priorities = {
        str(k): FocalPriority(str(v))
        for k, v in dict(rc.get("focal_priorities", {})).items()
    }
    ray_cfg = RayCastConfig(
        intersect_eps_m=float(rc.get("intersect_eps_m", 1e-7)),
        self_exclusion_m=float(rc.get("self_exclusion_m", 0.05)),
        target_exclusion_m=float(rc.get("target_exclusion_m", 0.05)),
        marginal_clearance_m=float(rc.get("marginal_clearance_m", 0.010)),
        good_clearance_m=float(rc.get("good_clearance_m", 0.030)),
        include_torsos=bool(rc.get("include_torsos", False)),
        focal_priorities=priorities,
    )

    profile_mode = str(raw.get("profile_mode", "isocidomal")).lower()
    if profile_mode not in ("isocidomal", "zoned"):
        raise ValueError(f"Unsupported profile_mode '{profile_mode}'. Expected 'isocidomal' or 'zoned'.")
    raw_zones = raw.get("zones", ())
    zones = tuple(
        ZoneSpec(
            name=str(z["name"]),
            row_count=int(z["row_count"]),
            row_elevation_rise_m=float(z["row_elevation_rise_m"]),
            row_tread_m=float(z["row_tread_m"]) if z.get("row_tread_m") is not None else None,
        )
        for z in raw_zones
    )
    if profile_mode == "zoned" and not zones:
        raise ValueError("profile_mode='zoned' requires a non-empty 'zones' list.")

    extra_focals = tuple(
        FocalPointSpec(
            element_id=str(fp["element_id"]),
            label=str(fp.get("label", fp["element_id"])),
            point=Point3D(*(float(x) for x in fp["point"])),
        )
        for fp in raw.get("extra_focal_points", ())
    )

    extra_obs = tuple(
        box_to_triangle_mesh(
            bbox=BoundingBox3D(
                Point3D(*(float(x) for x in ob["min"])),
                Point3D(*(float(x) for x in ob["max"])),
            ),
            element_id=str(ob["element_id"]),
            category=ObstructionCategory(str(ob.get("category", ObstructionCategory.CUSTOM_OBSTRUCTION.value))),
        )
        for ob in raw.get("extra_obstacles", ())
    )

    topology = str(raw.get("topology", "straight")).lower()
    if topology not in ("straight", "curved"):
        raise ValueError(f"Unsupported topology '{topology}'. Expected 'straight' or 'curved'.")

    curved_cfg: Optional[CurvedLayoutConfig] = None
    if topology == "curved" or raw.get("curved_layout") is not None:
        clc = raw.get("curved_layout", raw.get("layout", {}))
        curved_cfg = CurvedLayoutConfig(
            arc_sweep_deg=float(clc.get("arc_sweep_deg", 90.0)),
            center_y_m=float(clc.get("center_y_m", 0.0)),
            num_aisles=int(clc["num_aisles"]) if clc.get("num_aisles") is not None else None,
            max_seats_between_aisles=int(clc.get("max_seats_between_aisles", 14)),
            aisle_width_m=float(clc.get("aisle_width_m", 1.20)),
            min_aisle_width_m=float(clc.get("min_aisle_width_m", 1.10)),
            envelope_half_width_m=(
                float(clc["envelope_half_width_m"]) if clc.get("envelope_half_width_m") is not None else None
            ),
            envelope_y_max_m=float(clc["envelope_y_max_m"]) if clc.get("envelope_y_max_m") is not None else None,
            seat_depth_m=float(clc.get("seat_depth_m", 0.50)),
            seat_height_m=float(clc.get("seat_height_m", 0.85)),
            seat_pan_height_m=float(clc.get("seat_pan_height_m", 0.45)),
            seat_rear_clearance_m=float(clc.get("seat_rear_clearance_m", 0.05)),
            eye_offset_from_row_back_m=float(clc.get("eye_offset_from_row_back_m", 0.25)),
            platform_slab_thickness_m=float(clc.get("platform_slab_thickness_m", 0.20)),
            stage_depth_m=float(clc.get("stage_depth_m", 4.00)),
            stage_width_m=float(clc["stage_width_m"]) if clc.get("stage_width_m") is not None else None,
            curved_stage_apron=bool(clc.get("curved_stage_apron", True)),
            head_depth_m=float(clc.get("head_depth_m", 0.20)),
            include_torso_obstacles=bool(clc.get("include_torso_obstacles", False)),
            stagger_trim_outer_seat=bool(clc.get("stagger_trim_outer_seat", False)),
            arc_subdivisions_per_bay=int(clc.get("arc_subdivisions_per_bay", 8)),
            tier_id=str(clc.get("tier_id", "TIER_01")),
            tier_index=int(clc.get("tier_index", 1)),
        )

    return ArenaMvpConfig(
        plan_id=str(raw.get("plan_id", "mvp_straight_arena")),
        parameters=params,
        layout_config=layout_cfg,
        ray_config=ray_cfg,
        extra_focal_points=extra_focals,
        extra_obstacles=extra_obs,
        output_3dm_path=raw.get("output_3dm_path"),
        report_dir=raw.get("report_dir"),
        profile_mode=profile_mode,
        zones=zones,
        topology=topology,
        curved_layout_config=curved_cfg,
    )


def _to_jsonable(obj: Any) -> Any:
    """Recursively convert MappingProxyType and tuples into JSON-serializable built-ins."""
    if isinstance(obj, Mapping):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    return obj


def build_report_dict(res: MvpExecutionResult) -> Dict[str, Any]:
    """Build deterministic JSON-serializable summary dictionary for a completed run."""
    study = res.scene.study_result
    vis = res.visibility_report
    cap = res.scene.capacity_summary
    c_vals = [r.c_value_prev_row_m for r in study.rows if r.c_value_prev_row_m is not None]

    active_layout = (
        res.config.curved_layout_config
        if res.config.topology == "curved" and res.config.curved_layout_config is not None
        else res.config.layout_config
    )
    provenance_rows = [
        {"parameter": k, "provenance": v.value}
        for k, v in sorted(res.config.parameters.provenance.items())
    ] + [
        {"parameter": f"layout.{k}", "provenance": v.value}
        for k, v in sorted(active_layout.provenance.items())
    ]

    return {
        "plan_id": res.scene.plan_id,
        "scenario": res.config.parameters.scenario.value,
        "profile_mode": res.config.profile_mode,
        "topology": res.scene.layout_topology,
        "tier_id": res.scene.tier_id,
        "tier_index": res.scene.tier_index,
        "num_aisles": len(res.scene.aisles),
        "unit_system": res.scene.unit_system,
        "capacity": {
            "requested_seats": cap.requested_seats,
            "built_seats": cap.built_seats,
            "omitted_seats": cap.omitted_seats,
            "omission_breakdown": dict(cap.omission_breakdown),
            "is_accounting_balanced": cap.is_accounting_balanced,
            "omitted_seat_ids": [o.seat_id for o in res.scene.omitted_seats],
        },
        "geometry_validation": {
            "is_geometry_valid": res.scene.is_geometry_valid,
            "issue_count": len(res.scene.geometry_issues),
            "issues": [
                {
                    "severity": iss.severity.value,
                    "category": iss.category.value,
                    "element_id": iss.element_id,
                    "message": iss.message,
                }
                for iss in res.scene.geometry_issues
            ],
        },
        "analytical_sightlines": {
            "num_rows": len(study.rows),
            "all_aisle_steps_feasible": study.all_aisle_steps_feasible,
            "max_abs_rake_deg": round(study.max_abs_rake_angle_deg, 4),
            "min_c_prev_row_m": round(min(c_vals), 6) if c_vals else None,
            "max_c_prev_row_m": round(max(c_vals), 6) if c_vals else None,
            "analytical_warnings": list(study.warnings),
        },
        "visibility_3d": {
            "total_evaluated_seats": vis.total_evaluated_seats,
            "total_rays": vis.total_rays,
            "clear_primary_count": vis.clear_primary_count,
            "obstructed_primary_count": vis.obstructed_primary_count,
            "failed_pct": round((100.0 * vis.obstructed_primary_count / max(1, vis.total_evaluated_seats)), 2),
            "failed_seat_ids": list(vis.failed_seat_ids),
            "discrepancy_seat_ids": list(vis.discrepancy_seat_ids),
            "blocker_breakdown": dict(vis.blocker_breakdown),
            "grade_breakdown": dict(vis.grade_breakdown),
        },
        "offline_export": {
            "file_path": res.offline_export.file_path,
            "total_objects": res.offline_export.total_objects,
            "category_counts": dict(res.offline_export.category_counts),
        } if res.offline_export else None,
        "live_rhino": {
            "synced_first": _to_jsonable(res.live_sync_first.raw) if res.live_sync_first else None,
            "synced_repeat": _to_jsonable(res.live_sync_repeat.raw) if res.live_sync_repeat else None,
            "ray_parity": {
                "evaluated_rays": res.live_ray_parity.evaluated_rays,
                "passed": res.live_ray_parity.passed,
                "max_hit_distance_diff_m": res.live_ray_parity.max_hit_distance_diff_m,
                "tolerance_m": res.live_ray_parity.tolerance_m,
                "mismatched_status_ids": list(res.live_ray_parity.mismatched_status_ids),
            } if res.live_ray_parity else None,
            "captured_views": _to_jsonable(res.captured_views),
            "saved_to": res.saved_live_3dm_path or (res.live_sync_first.saved_to if res.live_sync_first else None),
        },
        "provenance_register": provenance_rows,
        "assumptions_disclaimer": [
            (
                "Live RhinoCommon Intersection.MeshRays parity verified against Stage 2.2 pure-Python raycaster."
                if (
                    res.live_ray_parity is not None
                    and res.live_ray_parity.passed
                    and "no RhinoCommon 3D ray intersection has been run yet" in d
                )
                else d
            )
            for d in (list(res.scene.assumptions_disclaimer) + list(vis.assumptions_disclaimer))
        ],
    }


def generate_mvp_report(res: MvpExecutionResult, report_dir: str) -> Tuple[str, str]:
    """Write traceable mvp_report.json and mvp_report.md to report_dir."""
    os.makedirs(report_dir, exist_ok=True)
    payload = build_report_dict(res)
    json_path = os.path.abspath(os.path.join(report_dir, f"{res.scene.plan_id}_mvp_report.json"))
    md_path = os.path.abspath(os.path.join(report_dir, f"{res.scene.plan_id}_mvp_report.md"))

    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump(payload, jf, indent=2)

    cap = payload["capacity"]
    gv = payload["geometry_validation"]
    an = payload["analytical_sightlines"]
    v3 = payload["visibility_3d"]
    lines: List[str] = [
        f"# Arena Sightline MVP Execution & Validation Report — `{payload['plan_id']}`",
        "",
        "## 1. Configuration & Scenario",
        f"- **Scenario:** `{payload['scenario']}` | **Topology:** `{payload['topology']}` | **Profile:** `{payload['profile_mode']}` | **Tier:** `{payload['tier_id']}` | **Units:** `{payload['unit_system']}`",
        f"- **Rows / Aisles / Bays:** `{an['num_rows']}` rows, `{payload['num_aisles']}` aisle(s), staggered=`{res.config.parameters.staggered}`",
        "",
        "## 2. Capacity Accounting & Geometry Validation",
        f"- **Capacity:** `requested={cap['requested_seats']}`, `built={cap['built_seats']}`, `omitted={cap['omitted_seats']}` (`balanced={cap['is_accounting_balanced']}`)",
        f"- **Geometry Valid:** `{gv['is_geometry_valid']}` (`issue_count={gv['issue_count']}`)",
        "",
        "## 3. Analytical Sightlines vs. 3D Ray Visibility",
        f"- **Analytical C-value range (prev row):** `{an['min_c_prev_row_m']}` m to `{an['max_c_prev_row_m']}` m | **Max rake:** `{an['max_abs_rake_deg']}` deg | **Stairs feasible:** `{an['all_aisle_steps_feasible']}`",
        f"- **3D Visibility (Primary focals):** `{v3['clear_primary_count']}/{v3['total_evaluated_seats']}` clear, `{v3['obstructed_primary_count']}` obstructed (`{v3['failed_pct']}%` failed across `{v3['total_rays']}` rays)",
        f"- **Grade breakdown:** `{v3['grade_breakdown']}`",
        f"- **Blocker breakdown:** `{v3['blocker_breakdown']}`",
        f"- **Analytical-vs-3D Discrepancy Seats:** `{v3['discrepancy_seat_ids']}`",
        "",
        "## 4. Rhino Export & Live Verification",
    ]
    if payload["offline_export"]:
        lines.append(f"- **Offline `.3dm`:** `{payload['offline_export']['file_path']}` (`{payload['offline_export']['total_objects']}` objects)")
    if res.live_sync_first:
        lines.append(f"- **Live Rhino 9 Initial Sync:** doc=`{res.live_sync_first.doc_name}`, created=`{res.live_sync_first.created_count}`, total_managed=`{res.live_sync_first.managed_total_after}`, unmanaged=`{res.live_sync_first.unmanaged_count}`")
    if res.live_sync_repeat:
        lines.append(f"- **Live Rhino 9 Repeat Sync (Idempotency):** created=`{res.live_sync_repeat.created_count}`, deleted=`{res.live_sync_repeat.deleted_count}`, unchanged=`{res.live_sync_repeat.unchanged_count}`")
    if res.live_ray_parity:
        lines.append(f"- **RhinoCommon `MeshRays` Parity:** passed=`{res.live_ray_parity.passed}` (`evaluated={res.live_ray_parity.evaluated_rays}`, `max_diff={res.live_ray_parity.max_hit_distance_diff_m:.6f} m <= {res.live_ray_parity.tolerance_m} m`)")
    if res.captured_views:
        lines.append(f"- **Captured Viewports:** `{dict(res.captured_views)}`")
    if payload["live_rhino"]["saved_to"]:
        lines.append(f"- **Saved Live `.3dm`:** `{payload['live_rhino']['saved_to']}`")
    lines.extend([
        "",
        "## 5. Verified Calculations vs. Configurable Assumptions & Limitations",
        "- **Provenance Summary:**",
    ])
    for item in payload["provenance_register"]:
        lines.append(f"  - `{item['parameter']}`: `{item['provenance']}`")
    lines.append("- **Disclaimers:**")
    for disc in payload["assumptions_disclaimer"]:
        lines.append(f"  - {disc}")

    with open(md_path, "w", encoding="utf-8") as mf:
        mf.write("\n".join(lines) + "\n")
    return json_path, md_path


def run_mvp_pipeline(
    config: ArenaMvpConfig,
    live_client: Optional[RhinoClient] = None,
    live_policy: Optional[SyncSafetyPolicy] = None,
    save_live_3dm_path: Optional[str] = None,
    capture_views_dir: Optional[str] = None,
) -> MvpExecutionResult:
    """Execute complete MVP pipeline from structured config to validated Rhino & report."""
    if config.profile_mode == "zoned":
        if not config.zones:
            raise ValueError("profile_mode='zoned' requires non-empty zones in ArenaMvpConfig.")
        study = solve_zoned_profile(config.parameters, config.zones)
    elif config.profile_mode == "isocidomal":
        study = solve_isocidomal_profile(config.parameters)
    else:
        raise ValueError(f"Unsupported profile_mode '{config.profile_mode}'.")

    if config.topology == "curved":
        scene = build_curved_seating_scene(
            study,
            config=config.curved_layout_config or CurvedLayoutConfig(),
            plan_id=config.plan_id,
        )
    elif config.topology == "straight":
        scene = build_straight_seating_scene(study, config=config.layout_config, plan_id=config.plan_id)
    else:
        raise ValueError(f"Unsupported topology '{config.topology}'.")
    vis_report = evaluate_scene_visibility_3d(
        scene,
        config=config.ray_config,
        extra_focal_points=config.extra_focal_points,
        extra_meshes=config.extra_obstacles,
    )

    offline_manifest: Optional[RhinoExportManifest] = None
    if config.output_3dm_path:
        offline_manifest = export_scene_to_3dm(
            scene,
            config.output_3dm_path,
            visibility_report=vis_report,
            extra_focal_points=config.extra_focal_points,
            custom_meshes=config.extra_obstacles,
        )

    sync1: Optional[LiveSyncResult] = None
    sync2: Optional[LiveSyncResult] = None
    parity: Optional[RayParityReport] = None
    captured: Dict[str, str] = {}
    saved_live_path: Optional[str] = None

    if live_client is not None:
        sync1 = sync_scene_to_live_rhino(
            live_client,
            scene,
            visibility_report=vis_report,
            extra_focal_points=config.extra_focal_points,
            custom_meshes=config.extra_obstacles,
            policy=live_policy,
        )
        sync2 = sync_scene_to_live_rhino(
            live_client,
            scene,
            visibility_report=vis_report,
            extra_focal_points=config.extra_focal_points,
            custom_meshes=config.extra_obstacles,
            policy=live_policy,
        )
        parity = verify_rhinocommon_ray_parity(
            live_client,
            scene,
            vis_report,
            extra_meshes=config.extra_obstacles,
        )
        if capture_views_dir:
            captured = capture_live_rhino_views(live_client, capture_views_dir, prefix=config.plan_id)
        if save_live_3dm_path:
            saved_live_path = save_live_rhino_document(live_client, save_live_3dm_path)

    provisional = MvpExecutionResult(
        config=config,
        scene=scene,
        visibility_report=vis_report,
        offline_export=offline_manifest,
        live_sync_first=sync1,
        live_sync_repeat=sync2,
        live_ray_parity=parity,
        captured_views=captured,
        saved_live_3dm_path=saved_live_path,
    )

    json_path: Optional[str] = None
    md_path: Optional[str] = None
    if config.report_dir:
        json_path, md_path = generate_mvp_report(provisional, config.report_dir)

    return MvpExecutionResult(
        config=provisional.config,
        scene=provisional.scene,
        visibility_report=provisional.visibility_report,
        offline_export=provisional.offline_export,
        live_sync_first=provisional.live_sync_first,
        live_sync_repeat=provisional.live_sync_repeat,
        live_ray_parity=provisional.live_ray_parity,
        captured_views=provisional.captured_views,
        report_json_path=json_path,
        report_md_path=md_path,
        saved_live_3dm_path=provisional.saved_live_3dm_path,
    )
