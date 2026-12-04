"""Runnable end-to-end Curved Multi-Aisle Arena Sightline demonstration script.

Runs offline by default (saving isolated .3dm + JSON/MD reports to local-work/curved_arena_demo/),
and when invoked with --live-rhino syncs into an active Rhino 9 disposable document,
verifies repeat idempotency, checks RhinoCommon MeshRays parity, and captures views.
"""

import argparse
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    SyncSafetyPolicy,
    create_blank_meters_3dm,
    load_mvp_config_from_dict,
    run_mvp_pipeline,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Curved Multi-Aisle Arena Sightline pipeline.")
    parser.add_argument("--live-rhino", action="store_true", help="Sync & verify inside active live Rhino 9 bridge.")
    parser.add_argument(
        "--out-dir",
        default=os.path.join(_REPO_ROOT, "local-work", "curved_arena_demo"),
        help="Disposable output directory (gitignored).",
    )
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    cfg_dict = {
        "plan_id": "curved_arena_8row_2aisle_staggered",
        "topology": "curved",
        "parameters": {
            "num_rows": 8,
            "first_row_distance_m": 8.0,
            "row_tread_m": 0.85,
            "stage_height_m": 1.00,
            "aps_height_above_stage_m": 0.10,
            "first_row_eye_above_aps_m": 0.75,
            "head_top_offset_m": 0.10,
            "target_c_value_m": 0.120,
            "staggered": True,
            "seat_width_m": 0.50,
        },
        "curved_layout": {
            "arc_sweep_deg": 100.0,
            "center_y_m": 0.0,
            "num_aisles": 2,
            "max_seats_between_aisles": 14,
            "aisle_width_m": 1.20,
            "curved_stage_apron": True,
            "include_torso_obstacles": True,
            "arc_subdivisions_per_bay": 8,
            "tier_id": "TIER_01",
            "tier_index": 1,
        },
        "raycast": {"include_torsos": True},
        "output_3dm_path": os.path.join(args.out_dir, "curved_offline_export.3dm"),
        "report_dir": args.out_dir,
    }
    cfg = load_mvp_config_from_dict(cfg_dict)

    live_client = RhinoClient(timeout=120.0) if args.live_rhino else None
    live_save = os.path.join(args.out_dir, "disposable_curved_arena_saved.3dm") if args.live_rhino else None
    policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True) if args.live_rhino else None
    views_dir = os.path.join(args.out_dir, "screenshots") if args.live_rhino else None

    if not args.live_rhino:
        blank = os.path.join(args.out_dir, "disposable_curved_arena.3dm")
        if not os.path.exists(blank):
            create_blank_meters_3dm(blank)

    res = run_mvp_pipeline(
        cfg,
        live_client=live_client,
        live_policy=policy,
        save_live_3dm_path=live_save,
        capture_views_dir=views_dir,
    )

    print(f"Plan: {res.scene.plan_id} (topology={res.scene.layout_topology}, tier={res.scene.tier_id})")
    print(
        f"Geometry Valid: {res.scene.is_geometry_valid} | "
        f"Built Seats: {res.scene.capacity_summary.built_seats}/{res.scene.capacity_summary.requested_seats} | "
        f"Aisles: {len(res.scene.aisles)}"
    )
    print(
        f"3D Visibility: {res.visibility_report.clear_primary_count} clear / "
        f"{res.visibility_report.obstructed_primary_count} obstructed | "
        f"Blockers: {dict(res.visibility_report.blocker_breakdown)}"
    )
    if res.offline_export:
        print(f"Offline .3dm: {res.offline_export.file_path} ({res.offline_export.total_objects} objects)")
    if res.live_sync_first and res.live_sync_repeat and res.live_ray_parity:
        print(
            f"Live Sync #1: created={res.live_sync_first.created_count}, "
            f"total={res.live_sync_first.managed_total_after}, unit={res.live_sync_first.unit_system}"
        )
        print(
            f"Live Sync #2 (Idempotency): created={res.live_sync_repeat.created_count}, "
            f"deleted={res.live_sync_repeat.deleted_count}, unchanged={res.live_sync_repeat.unchanged_count}"
        )
        print(
            f"RhinoCommon MeshRays Parity: passed={res.live_ray_parity.passed}, "
            f"max_diff={res.live_ray_parity.max_hit_distance_diff_m:.6f} m"
        )
        print(f"Screenshots: {dict(res.captured_views)}")
    print(f"Reports: {res.report_md_path} | {res.report_json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
