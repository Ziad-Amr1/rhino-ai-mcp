"""Integrated end-to-end validation runner across all 9 required Arena Sightline capabilities."""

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
    PlayingFieldProfile,
    RayCastConfig,
    SeatingLayoutConfig,
    SectorPlacementSpec,
    SightlineParameters,
    StandingScenarioConfig,
    SyncSafetyPolicy,
    TierSpec,
    VomitoryConfig,
    WheelchairBayConfig,
    attach_wheelchair_bays,
    audit_scene_against_standard,
    benchmark_ray_backends,
    build_curved_seating_scene,
    build_multi_sector_bowl,
    build_multi_tier_scene,
    build_scene_from_optimized_candidate,
    build_straight_seating_scene,
    evaluate_multi_tier_sightlines,
    evaluate_scene_visibility_3d,
    evaluate_standing_crowd_visibility,
    optimize_curved_arena_profile,
    solve_isocidomal_profile,
    sync_scene_to_live_rhino,
    verify_rhinocommon_ray_parity,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate all 9 Arena Sightline Engine workflows end-to-end.")
    parser.add_argument("--live-rhino", action="store_true", help="Also run live Rhino 9 sync & MeshRays parity check.")
    args = parser.parse_args()

    results = {}

    # 1. Straight single-aisle seating layout
    p_straight = SightlineParameters(
        num_rows=5, first_row_distance_m=4.0, row_tread_m=0.90, stage_height_m=1.0,
        aps_height_above_stage_m=0.05, first_row_eye_above_aps_m=0.60,
        eye_height_m=1.12, head_top_offset_m=0.13, target_c_value_m=0.150, staggered=False,
    )
    sc_straight = build_straight_seating_scene(solve_isocidomal_profile(p_straight), SeatingLayoutConfig(seats_per_bay=4, num_bays=2), plan_id="e2e_straight")
    vis_straight = evaluate_scene_visibility_3d(sc_straight)
    results["1_straight"] = {
        "valid": sc_straight.is_geometry_valid,
        "built": sc_straight.capacity_summary.built_seats,
        "omitted": sc_straight.capacity_summary.omitted_seats,
        "clear": vis_straight.clear_primary_count,
        "obstructed": vis_straight.obstructed_primary_count,
    }

    # 2. Curved / radial seating (before vs after head_top_offset fix)
    p_curved_13 = SightlineParameters(
        num_rows=8, first_row_distance_m=8.0, row_tread_m=0.85, stage_height_m=1.0,
        aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=0.75,
        eye_height_m=1.12, head_top_offset_m=0.13, target_c_value_m=0.120, staggered=True, seat_width_m=0.50,
    )
    p_curved_10 = SightlineParameters(
        num_rows=8, first_row_distance_m=8.0, row_tread_m=0.85, stage_height_m=1.0,
        aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=0.75,
        eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.120, staggered=True, seat_width_m=0.50,
    )
    cfg_curved = CurvedLayoutConfig(arc_sweep_deg=100.0, num_aisles=2, aisle_width_m=1.20, include_torso_obstacles=True)
    sc_c13 = build_curved_seating_scene(solve_isocidomal_profile(p_curved_13), config=cfg_curved, plan_id="e2e_curved_h130")
    v_c13 = evaluate_scene_visibility_3d(sc_c13, config=RayCastConfig(include_torsos=True))
    sc_c10 = build_curved_seating_scene(solve_isocidomal_profile(p_curved_10), config=cfg_curved, plan_id="e2e_curved_h100")
    v_c10 = evaluate_scene_visibility_3d(sc_c10, config=RayCastConfig(include_torsos=True), accel_mode="auto")
    results["2_curved"] = {
        "before_c120_head130": {"valid": sc_c13.is_geometry_valid, "seats": sc_c13.capacity_summary.built_seats, "clear": v_c13.clear_primary_count, "blocked": v_c13.obstructed_primary_count},
        "after_c120_head100": {"valid": sc_c10.is_geometry_valid, "seats": sc_c10.capacity_summary.built_seats, "clear": v_c10.clear_primary_count, "blocked": v_c10.obstructed_primary_count},
    }

    # 3 & 4 & 5 & 6. Multi-tier + vomitories + multi-aisle + wheelchair bay + high-ball + standards
    s1 = solve_isocidomal_profile(SightlineParameters(num_rows=6, first_row_distance_m=8.0, row_tread_m=0.85, stage_height_m=1.0, aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=0.90, eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.120, staggered=True, seat_width_m=0.50))
    s2 = solve_isocidomal_profile(SightlineParameters(num_rows=4, first_row_distance_m=12.5, row_tread_m=1.15, stage_height_m=1.0, aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=5.30, eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.160, staggered=False, seat_width_m=0.50))
    sc_mt = build_multi_tier_scene(
        "e2e_multi_tier",
        tiers=(
            TierSpec("TIER_01", 1, s1, CurvedLayoutConfig(arc_sweep_deg=90.0, num_aisles=2, vomitories=(VomitoryConfig(aisle_index=1, start_row=3, end_row=4, opening_width_m=2.20),))),
            TierSpec("TIER_02", 2, s2, CurvedLayoutConfig(arc_sweep_deg=90.0, num_aisles=None), fascia_height_m=0.25, balcony_railing_height_m=0.35),
        ),
        include_high_ball_focals=True,
        far_touchline_y_m=-18.0,
    )
    sc_mt_wc = attach_wheelchair_bays(sc_mt, configs=(WheelchairBayConfig(row_number=4, bay_index=2, tier_id="TIER_01", deck_width_m=1.40, deck_depth_m=1.40),))
    vis_mt, mt_sum = evaluate_multi_tier_sightlines(sc_mt_wc)
    stand_cmp = evaluate_standing_crowd_visibility(sc_mt_wc, StandingScenarioConfig(standing_eye_delta_m=0.58))
    fifa_audit = audit_scene_against_standard(sc_mt_wc, vis_mt, profile=FIFA_STADIUM_BOWL_GUIDELINE, multi_tier_summary=mt_sum)

    results["3_4_6_multi_tier_vomitories_high_ball"] = {
        "valid": sc_mt_wc.is_geometry_valid,
        "issues": len(sc_mt_wc.geometry_issues),
        "built": sc_mt_wc.capacity_summary.built_seats,
        "omitted": sc_mt_wc.capacity_summary.omitted_seats,
        "vomitories": len(sc_mt_wc.vomitories),
        "aisles": len(sc_mt_wc.aisles),
        "per_tier_primary": mt_sum.per_tier_primary_clear,
        "per_tier_high_ball": mt_sum.per_tier_high_ball_clear,
        "overhang_blocked": list(mt_sum.all_overhang_blocked_seat_ids),
    }
    results["5_wheelchair_standing"] = {
        "seated_clear": stand_cmp.seated_clear_count,
        "standing_clear": stand_cmp.standing_clear_count,
        "wc_clear_ids": list(stand_cmp.wheelchair_bay_clear_ids),
        "wc_clear_under_standing": stand_cmp.wheelchair_clear_under_standing,
    }
    results["7_fifa_standards"] = {
        "hard_passed": fifa_audit.hard_constraints_passed,
        "pref_passed": fifa_audit.preference_checks_passed,
        "counts": dict(fifa_audit.summary_counts),
    }

    # Multi-sector bowl check
    field = PlayingFieldProfile.indoor_basketball_court()
    bowl = build_multi_sector_bowl(
        "e2e_multi_sector",
        field,
        (
            SectorPlacementSpec("NORTH", "straight", (0.0, 12.0), 0.0, solve_isocidomal_profile(p_straight), straight_config=SeatingLayoutConfig(seats_per_bay=4, num_bays=2)),
            SectorPlacementSpec("SOUTH", "straight", (0.0, -12.0), 180.0, solve_isocidomal_profile(p_straight), straight_config=SeatingLayoutConfig(seats_per_bay=4, num_bays=2)),
        ),
    )
    results["multi_sector"] = {"valid": bowl.is_geometry_valid, "built": bowl.capacity_summary.built_seats}

    # 8. Optimization baseline vs Pareto optimal comparison
    base_params = SightlineParameters(num_rows=6, first_row_distance_m=8.0, row_tread_m=0.80, stage_height_m=1.0, aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=0.65, eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.080, staggered=False, seat_width_m=0.50)
    base_study = solve_isocidomal_profile(base_params)
    base_scene = build_curved_seating_scene(base_study, CurvedLayoutConfig(arc_sweep_deg=80.0, num_aisles=2))
    base_vis = evaluate_scene_visibility_3d(base_scene, config=RayCastConfig(include_torsos=False))
    opt_res = optimize_curved_arena_profile(num_rows=6, first_row_distance_m=8.0, arc_sweep_deg=80.0, num_aisles=2, population_size=8, generations=3, seed=42)
    best_cand = max(opt_res.pareto_front, key=lambda c: (c.objectives["clear_primary_pct"], c.objectives["built_seats"], -c.objectives["max_abs_rake_deg"]))
    opt_scene, opt_vis = build_scene_from_optimized_candidate(best_cand, num_rows=6, first_row_distance_m=8.0, arc_sweep_deg=80.0, num_aisles=2)
    results["8_optimization"] = {
        "baseline": {
            "c_m": 0.080,
            "tread_m": 0.80,
            "clear": base_vis.clear_primary_count,
            "total": base_vis.total_evaluated_seats,
            "clear_pct": round(100.0 * base_vis.clear_primary_count / base_vis.total_evaluated_seats, 2),
            "rake_deg": round(base_study.max_abs_rake_angle_deg, 3),
        },
        "pareto_best": {
            "variables": dict(best_cand.variables),
            "clear": opt_vis.clear_primary_count,
            "total": opt_vis.total_evaluated_seats,
            "clear_pct": round(100.0 * opt_vis.clear_primary_count / opt_vis.total_evaluated_seats, 2),
            "rake_deg": best_cand.objectives["max_abs_rake_deg"],
            "pareto_front_size": len(opt_res.pareto_front),
            "total_evals": opt_res.total_evaluations,
        },
    }

    bench = benchmark_ray_backends(sc_c10, v_c10, scene_label="curved_8row")
    results["ray_accel_sample"] = [
        {"backend": r.backend_name, "total_ms": r.total_ms, "speedup": r.speedup_vs_reference, "parity": r.parity_passed, "max_diff_m": r.max_diff_m}
        for r in bench
    ]

    if args.live_rhino:
        client = RhinoClient(timeout=120.0)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)
        try:
            s1_res = sync_scene_to_live_rhino(client, sc_mt_wc, visibility_report=vis_mt, policy=policy)
            s2_res = sync_scene_to_live_rhino(client, sc_mt_wc, visibility_report=vis_mt, policy=policy)
            par = verify_rhinocommon_ray_parity(client, sc_mt_wc, vis_mt, tolerance_m=1e-3)
            results["9_live_rhino"] = {
                "created": s1_res.created_count,
                "repeat_created": s2_res.created_count,
                "repeat_unchanged": s2_res.unchanged_count,
                "parity_passed": par.passed,
                "max_diff_m": par.max_hit_distance_diff_m,
            }
        finally:
            client.execute_python(
                """
to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) and o.Attributes.GetUserString("arena_plan_id") == "e2e_multi_tier"]
for gid in to_del:
    doc.Objects.Delete(gid, True)
doc.Views.Redraw()
result = len(to_del)
"""
            )

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
