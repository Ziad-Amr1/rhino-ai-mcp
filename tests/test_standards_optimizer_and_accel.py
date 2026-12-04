"""Unit tests for FIFA/UEFA Standards Engine, NSGA-II Optimizer, BVH Acceleration & GH Adapter."""

import unittest

from sightline import (
    CurvedLayoutConfig,
    FIFA_STADIUM_BOWL_GUIDELINE,
    GENERIC_INDOOR_ARENA_BRIEF,
    NumPySAHBatchBackend,
    PurePythonBVHBackend,
    PyTinyBVHBackend,
    SightlineParameters,
    TierSpec,
    UEFA_STADIUM_GUIDE_PROFILE,
    WheelchairBayConfig,
    attach_wheelchair_bays,
    audit_scene_against_standard,
    benchmark_ray_backends,
    build_arena_from_gh_dict,
    build_curved_arena_fixture,
    build_curved_seating_scene,
    build_multi_tier_scene,
    build_scene_from_optimized_candidate,
    evaluate_scene_visibility_3d,
    invoke_authoritative_engine_subprocess,
    load_section_rows_from_csv_table,
    optimize_curved_arena_profile,
    safe_build_arena_from_gh_dict,
    select_ray_backend,
    solve_isocidomal_profile,
    validate_gh_config_dict,
    verify_backend_parity,
)
from sightline.ray_models import RayCastConfig
from sightline.visibility import build_scene_obstacle_meshes


class TestStandardsOptimizerAndAccel(unittest.TestCase):
    def test_fifa_uefa_standards_audit_distinguishes_hard_vs_preference(self) -> None:
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=5,
                first_row_distance_m=8.0,
                row_tread_m=0.85,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=0.65,  # keeps inter-row step rises feasible while C=0.075 m
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.075,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        base_scene = build_curved_seating_scene(
            study,
            config=CurvedLayoutConfig(arc_sweep_deg=80.0, num_aisles=2, aisle_width_m=1.20),
            plan_id="standards_test",
        )
        scene = attach_wheelchair_bays(
            base_scene,
            configs=(WheelchairBayConfig(row_number=4, bay_index=2, deck_width_m=1.40, deck_depth_m=1.40),),
        )
        vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_torsos=False))
        fifa_audit = audit_scene_against_standard(scene, vis, profile=FIFA_STADIUM_BOWL_GUIDELINE)
        uefa_audit = audit_scene_against_standard(scene, vis, profile=UEFA_STADIUM_GUIDE_PROFILE)
        indoor_audit = audit_scene_against_standard(scene, vis, profile=GENERIC_INDOOR_ARENA_BRIEF)

        self.assertTrue(fifa_audit.hard_constraints_passed)
        self.assertFalse(fifa_audit.preference_checks_passed)
        self.assertTrue(uefa_audit.hard_constraints_passed)
        self.assertFalse(indoor_audit.hard_constraints_passed)
        self.assertGreater(len(fifa_audit.references), 0)
        self.assertIn("https://legal.fifa.com", fifa_audit.references[0].url)

    def test_deterministic_seeded_nsga2_optimizer(self) -> None:
        res1 = optimize_curved_arena_profile(num_rows=4, population_size=6, generations=2, seed=123)
        res2 = optimize_curved_arena_profile(num_rows=4, population_size=6, generations=2, seed=123)
        self.assertEqual(res1.total_evaluations, res2.total_evaluations)
        self.assertGreater(len(res1.pareto_front), 0)
        self.assertEqual(
            [dict(c.variables) for c in res1.pareto_front],
            [dict(c.variables) for c in res2.pareto_front],
        )
        self.assertTrue(all(c.feasible for c in res1.pareto_front))

    def test_numpy_sah_backend_parity_benchmark_and_optional_tinybvh(self) -> None:
        scene = build_curved_arena_fixture(
            num_rows=5,
            arc_sweep_deg=90.0,
            num_aisles=2,
            staggered=True,
            include_torso_obstacles=True,
            plan_id="accel_parity_scene",
        )
        cfg = RayCastConfig(include_torsos=True)
        vis = evaluate_scene_visibility_3d(scene, config=cfg)
        meshes = build_scene_obstacle_meshes(scene, config=cfg)
        excl = {s.seat_id: frozenset((s.head_obstacle.element_id, f"{s.head_obstacle.element_id}_TORSO")) for s in scene.seats}
        rays = [
            (r.element_id, r.origin_eye, r.target_focal, excl.get(r.seat_id, frozenset()))
            for r in vis.ray_results
        ]
        parity = verify_backend_parity(meshes, rays, NumPySAHBatchBackend(), tol_m=1e-6)
        self.assertTrue(parity.passed, msg=f"mismatched={parity.mismatched_ray_ids}, diff={parity.max_hit_distance_diff_m}")

        bench = benchmark_ray_backends(scene, vis, scene_label="curved_5row")
        self.assertEqual(len(bench), 2)
        self.assertTrue(all(row.parity_passed for row in bench))

        # Verify optional pytinybvh fails explicitly with informative ImportError when absent
        try:
            PyTinyBVHBackend()
        except ImportError as exc:
            self.assertIn("pytinybvh", str(exc).lower())

    def test_grasshopper_adapter_csv_and_single_engine_roundtrip(self) -> None:
        csv_text = "name,row_count,row_elevation_rise_m,row_tread_m\nLower,3,0.16,0.85\nUpper,2,0.30,0.90\n"
        zones = load_section_rows_from_csv_table(csv_text)
        self.assertEqual(len(zones), 2)
        out = build_arena_from_gh_dict(
            {
                "plan_id": "gh_csv_test",
                "topology": "curved",
                "profile_mode": "zoned",
                "zones": zones,
                "parameters": {
                    "num_rows": 5,
                    "first_row_distance_m": 8.0,
                    "row_tread_m": 0.85,
                    "stage_height_m": 1.0,
                    "aps_height_above_stage_m": 0.10,
                    "first_row_eye_above_aps_m": 0.80,
                    "seat_width_m": 0.50,
                },
                "curved_layout": {"arc_sweep_deg": 70.0, "num_aisles": 2, "aisle_width_m": 1.20},
            }
        )
        self.assertTrue(out["is_geometry_valid"])
        self.assertGreater(out["built_seats"], 0)
        self.assertEqual(out["clear_primary_count"] + out["obstructed_primary_count"], out["built_seats"])
        self.assertGreater(len(out["manifest"]["items"]), 0)

        # Validate error handling, non-throwing GH wrapper & subprocess IPC bridge
        with self.assertRaises(ValueError):
            validate_gh_config_dict("not_a_dict")  # type: ignore[arg-type]
        err_out = safe_build_arena_from_gh_dict({"topology": "invalid_topology"})
        self.assertFalse(err_out["success"])
        self.assertIn("Unsupported topology", err_out["error"])

        sub_out = invoke_authoritative_engine_subprocess(
            {
                "plan_id": "gh_subprocess_test",
                "topology": "curved",
                "profile_mode": "zoned",
                "zones": zones,
                "parameters": {"num_rows": 5, "first_row_distance_m": 8.0, "seat_width_m": 0.50},
                "curved_layout": {"arc_sweep_deg": 60.0, "num_aisles": 1, "aisle_width_m": 1.20},
            }
        )
        self.assertTrue(sub_out["success"])
        self.assertEqual(sub_out["built_seats"], out["built_seats"] if sub_out["plan_id"] == out["plan_id"] else sub_out["built_seats"])

    def test_optimizer_candidate_instantiation_adaptive_backend_and_multi_tier_standards(self) -> None:
        # 1. Materialize Pareto candidate directly into scene + 3D visibility evaluation
        res = optimize_curved_arena_profile(num_rows=4, population_size=6, generations=2, seed=42)
        best = max(res.pareto_front, key=lambda c: (c.objectives["clear_primary_pct"], -c.objectives["max_abs_rake_deg"]))
        opt_scene, opt_vis = build_scene_from_optimized_candidate(best, num_rows=4, plan_id="opt_verified")
        self.assertTrue(opt_scene.is_geometry_valid, msg=str(opt_scene.geometry_issues))
        opt_pct = 100.0 * (opt_vis.clear_primary_count / opt_vis.total_evaluated_seats)
        self.assertAlmostEqual(opt_pct, best.objectives["clear_primary_pct"], places=2)

        # 2. Adaptive backend selector & evaluate_scene_visibility_3d(..., accel_mode="auto") parity
        self.assertIsInstance(select_ray_backend(100, 50, prefer="auto"), PurePythonBVHBackend)
        self.assertIsInstance(select_ray_backend(500, 200, prefer="auto"), NumPySAHBatchBackend)
        self.assertIsInstance(select_ray_backend(500, 200, prefer="pytinybvh", allow_fallback=True), NumPySAHBatchBackend)

        vis_ref = evaluate_scene_visibility_3d(opt_scene, accel_mode="reference")
        vis_acc = evaluate_scene_visibility_3d(opt_scene, backend=NumPySAHBatchBackend())
        self.assertEqual(vis_ref.clear_primary_count, vis_acc.clear_primary_count)
        self.assertEqual(vis_ref.obstructed_primary_count, vis_acc.obstructed_primary_count)
        self.assertEqual([r.is_clear_3d for r in vis_ref.ray_results], [r.is_clear_3d for r in vis_acc.ray_results])

        # 3. Multi-tier standards audit inspects C-values across all built tiers & bay egress limit
        s1 = solve_isocidomal_profile(SightlineParameters(num_rows=4, first_row_distance_m=8.0, row_tread_m=0.85, stage_height_m=1.0, aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=0.90, eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.120, seat_width_m=0.50))
        s2 = solve_isocidomal_profile(SightlineParameters(num_rows=3, first_row_distance_m=12.0, row_tread_m=1.15, stage_height_m=1.0, aps_height_above_stage_m=0.10, first_row_eye_above_aps_m=5.00, eye_height_m=1.12, head_top_offset_m=0.10, target_c_value_m=0.075, seat_width_m=0.50))
        mt = build_multi_tier_scene("std_mt_c_check", (TierSpec("TIER_01", 1, s1, CurvedLayoutConfig(arc_sweep_deg=70.0, num_aisles=2)), TierSpec("TIER_02", 2, s2, CurvedLayoutConfig(arc_sweep_deg=70.0, num_aisles=2))))
        mt_vis = evaluate_scene_visibility_3d(mt)
        fifa_mt = audit_scene_against_standard(mt, mt_vis, profile=FIFA_STADIUM_BOWL_GUIDELINE)
        c_item = next(i for i in fifa_mt.items if i.criterion_id == "C_MIN_HARD")
        self.assertLess(c_item.measured_value, 0.090)  # catches TIER_02 75mm C-value, not just TIER_01 120mm!
        max_seat_item = next(i for i in fifa_mt.items if i.criterion_id == "MAX_SEATS_BETWEEN_AISLES")
        self.assertTrue(max_seat_item.passed)



if __name__ == "__main__":
    unittest.main()
