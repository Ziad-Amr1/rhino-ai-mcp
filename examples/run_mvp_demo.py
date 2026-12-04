"""Runnable end-to-end Arena Sightline MVP demonstration script.

Runs offline by default (saving isolated .3dm + JSON/MD reports to local-work/mvp_demo/),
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
    parser = argparse.ArgumentParser(description="Run Arena Sightline MVP pipeline.")
    parser.add_argument("--live-rhino", action="store_true", help="Sync & verify inside active live Rhino 9 bridge.")
    parser.add_argument(
        "--out-dir",
        default=os.path.join(_REPO_ROOT, "local-work", "mvp_demo"),
        help="Disposable output directory (gitignored).",
    )
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    # Demonstrate both C=150mm clear layout and C=120mm analytical-vs-3D discrepancy / obstruction
    cfg_dict = {
        "plan_id": "mvp_arena_section_c150_with_curb",
        "parameters": {
            "num_rows": 5,
            "first_row_distance_m": 4.0,
            "row_tread_m": 0.90,
            "stage_height_m": 1.0,
            "aps_height_above_stage_m": 0.05,
            "first_row_eye_above_aps_m": 0.60,
            "target_c_value_m": 0.150,
            "staggered": False,
        },
        "layout": {
            "seats_per_bay": 4,
            "num_bays": 2,
            "aisle_width_m": 1.20,
            "include_torso_obstacles": True,
        },
        "raycast": {"include_torsos": True},
        "extra_obstacles": [
            {
                "element_id": "FRONT_GUARDRAIL_BLOCKER",
                "min": [-1.50, 2.20, 1.00],
                "max": [-1.25, 2.35, 1.85],
                "category": "CUSTOM_OBSTRUCTION",
            }
        ],
        "output_3dm_path": os.path.join(args.out_dir, "mvp_offline_export.3dm"),
        "report_dir": args.out_dir,
    }
    cfg = load_mvp_config_from_dict(cfg_dict)

    live_client = RhinoClient(timeout=120.0) if args.live_rhino else None
    live_save = os.path.join(args.out_dir, "disposable_mvp_arena_saved.3dm") if args.live_rhino else None
    policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True) if args.live_rhino else None
    views_dir = os.path.join(args.out_dir, "screenshots") if args.live_rhino else None

    if not args.live_rhino:
        blank = os.path.join(args.out_dir, "disposable_mvp_arena.3dm")
        if not os.path.exists(blank):
            create_blank_meters_3dm(blank)

    res = run_mvp_pipeline(
        cfg,
        live_client=live_client,
        live_policy=policy,
        save_live_3dm_path=live_save,
        capture_views_dir=views_dir,
    )

    print(f"Plan: {res.scene.plan_id}")
    print(f"Geometry Valid: {res.scene.is_geometry_valid} | Built Seats: {res.scene.capacity_summary.built_seats}/{res.scene.capacity_summary.requested_seats}")
    print(f"3D Visibility: {res.visibility_report.clear_primary_count} clear / {res.visibility_report.obstructed_primary_count} obstructed | Blockers: {dict(res.visibility_report.blocker_breakdown)}")
    if res.offline_export:
        print(f"Offline .3dm: {res.offline_export.file_path} ({res.offline_export.total_objects} objects)")
    if res.live_sync_first and res.live_sync_repeat and res.live_ray_parity:
        print(f"Live Sync #1: created={res.live_sync_first.created_count}, total={res.live_sync_first.managed_total_after}, unit={res.live_sync_first.unit_system}")
        print(f"Live Sync #2 (Idempotency): created={res.live_sync_repeat.created_count}, deleted={res.live_sync_repeat.deleted_count}, unchanged={res.live_sync_repeat.unchanged_count}")
        print(f"RhinoCommon MeshRays Parity: passed={res.live_ray_parity.passed}, max_diff={res.live_ray_parity.max_hit_distance_diff_m:.6f} m")
        print(f"Screenshots: {dict(res.captured_views)}")
    print(f"Reports: {res.report_md_path} | {res.report_json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
