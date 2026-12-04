"""Runnable 2-tier curved arena demo with vomitories, overhang soffit, wheelchair bay & high-ball rays."""

import argparse
import json
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    CurvedLayoutConfig,
    FIFA_STADIUM_BOWL_GUIDELINE,
    SightlineParameters,
    SyncSafetyPolicy,
    TierSpec,
    VomitoryConfig,
    WheelchairBayConfig,
    attach_wheelchair_bays,
    audit_scene_against_standard,
    build_multi_tier_scene,
    capture_live_rhino_views,
    evaluate_multi_tier_sightlines,
    export_scene_to_3dm,
    save_live_rhino_document,
    solve_isocidomal_profile,
    sync_scene_to_live_rhino,
    verify_rhinocommon_ray_parity,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 2-Tier Curved Arena Sightline Demo.")
    parser.add_argument("--live-rhino", action="store_true", help="Sync & verify inside active live Rhino 9.")
    parser.add_argument(
        "--out-dir",
        default=os.path.join(_REPO_ROOT, "local-work", "multi_tier_demo"),
        help="Disposable output directory (gitignored).",
    )
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    s1 = solve_isocidomal_profile(
        SightlineParameters(
            num_rows=6,
            first_row_distance_m=8.0,
            row_tread_m=0.85,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=0.90,
            eye_height_m=1.12,
            head_top_offset_m=0.10,
            target_c_value_m=0.120,
            staggered=True,
            seat_width_m=0.50,
        )
    )
    s2 = solve_isocidomal_profile(
        SightlineParameters(
            num_rows=4,
            first_row_distance_m=12.5,
            row_tread_m=1.15,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=5.30,
            eye_height_m=1.12,
            head_top_offset_m=0.10,
            target_c_value_m=0.160,
            staggered=False,
            seat_width_m=0.50,
        )
    )
    cfg1 = CurvedLayoutConfig(
        arc_sweep_deg=90.0,
        num_aisles=2,
        aisle_width_m=1.20,
        vomitories=(VomitoryConfig(aisle_index=1, start_row=3, end_row=4, opening_width_m=2.20),),
    )
    cfg2 = CurvedLayoutConfig(
        arc_sweep_deg=90.0,
        num_aisles=None,  # Auto-compute radial aisles so outer tier rows respect max_seats_between_aisles=14
        max_seats_between_aisles=14,
        aisle_width_m=1.20,
        tier_id="TIER_02",
        tier_index=2,
    )
    base_scene = build_multi_tier_scene(
        "multi_tier_2aisle_vom_arena",
        tiers=(
            TierSpec("TIER_01", 1, s1, cfg1),
            TierSpec("TIER_02", 2, s2, cfg2, fascia_height_m=0.25, balcony_railing_height_m=0.35),
        ),
        include_high_ball_focals=True,
        far_touchline_y_m=-18.0,
    )
    scene = attach_wheelchair_bays(
        base_scene,
        configs=(WheelchairBayConfig(row_number=4, bay_index=2, tier_id="TIER_01", deck_width_m=1.40, deck_depth_m=1.40),),
    )
    vis, mt_sum = evaluate_multi_tier_sightlines(scene)
    audit = audit_scene_against_standard(scene, vis, profile=FIFA_STADIUM_BOWL_GUIDELINE, multi_tier_summary=mt_sum)

    offline_3dm = os.path.join(args.out_dir, "multi_tier_offline_export.3dm")
    export_manifest = export_scene_to_3dm(scene, offline_3dm, visibility_report=vis)

    summary = {
        "plan_id": scene.plan_id,
        "geometry_valid": scene.is_geometry_valid,
        "geometry_issues": [
            {
                "severity": i.severity.value,
                "category": i.category.value,
                "element_id": i.element_id,
                "message": i.message,
            }
            for i in scene.geometry_issues
        ],
        "built_seats": scene.capacity_summary.built_seats,
        "omitted_seats": scene.capacity_summary.omitted_seats,
        "aisle_counts_by_tier": {
            "TIER_01": sum(1 for a in scene.aisles if a.tier_id == "TIER_01"),
            "TIER_02": sum(1 for a in scene.aisles if a.tier_id == "TIER_02"),
        },
        "vomitories": len(scene.vomitories),
        "overhang_soffits": len(scene.overhang_soffits),
        "wheelchair_bays": len(scene.wheelchair_bays),
        "per_tier_primary_clear": mt_sum.per_tier_primary_clear,
        "per_tier_high_ball_clear": mt_sum.per_tier_high_ball_clear,
        "overhang_blocked_seats": list(mt_sum.all_overhang_blocked_seat_ids),
        "fifa_hard_passed": audit.hard_constraints_passed,
        "offline_objects": export_manifest.total_objects,
    }

    if args.live_rhino:
        client = RhinoClient(timeout=120.0)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)
        sync1 = sync_scene_to_live_rhino(client, scene, visibility_report=vis, policy=policy)
        sync2 = sync_scene_to_live_rhino(client, scene, visibility_report=vis, policy=policy)
        parity = verify_rhinocommon_ray_parity(client, scene, vis, tolerance_m=1e-3)
        views = capture_live_rhino_views(client, os.path.join(args.out_dir, "screenshots"), prefix=scene.plan_id)
        saved_path = save_live_rhino_document(client, os.path.join(args.out_dir, "disposable_multi_tier_saved.3dm"))
        summary["live_sync_created"] = sync1.created_count
        summary["live_sync_repeat_unchanged"] = sync2.unchanged_count
        summary["live_ray_parity_passed"] = parity.passed
        summary["live_ray_max_diff_m"] = parity.max_hit_distance_diff_m
        summary["screenshots"] = views
        summary["saved_to"] = saved_path

    report_path = os.path.join(args.out_dir, "multi_tier_summary.json")
    with open(report_path, "w", encoding="utf-8") as jf:
        json.dump(summary, jf, indent=2)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
