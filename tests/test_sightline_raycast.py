"""Pure-Python unit tests for Stage 2.2 3D ray-casting and visibility analysis."""

import math
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    BoundingBox3D,
    FocalPointSpec,
    FocalPriority,
    ObstructionCategory,
    Point3D,
    RayCastConfig,
    SeatingLayoutConfig,
    SightlineParameters,
    VisibilityGrade,
    box_to_triangle_mesh,
    build_bvh,
    build_straight_seating_scene,
    build_vertical_slice_fixture,
    cast_ray_bvh,
    evaluate_scene_visibility_3d,
    solve_constant_rise_profile,
    solve_isocidomal_profile,
)


class TestRayCastNumericalAccuracy(unittest.TestCase):
    """Verify BVH + Moller-Trumbore numerical behavior on exact and edge cases."""

    def test_exact_box_hit_miss_shared_seam_grazing_and_large_coords(self) -> None:
        box = box_to_triangle_mesh(
            BoundingBox3D(Point3D(-1.0, 2.0, -1.0), Point3D(1.0, 4.0, 1.0)),
            element_id="BOX_TEST",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        bvh = build_bvh([box])

        # Exact frontal hit at Y = 2.0 m
        hit = cast_ray_bvh(Point3D(0.0, 0.0, 0.0), Point3D(0.0, 10.0, 0.0), [box], bvh)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertAlmostEqual(hit.distance_m, 2.0, places=9)
        self.assertEqual(hit.point, Point3D(0.0, 2.0, 0.0))

        # Ray hitting exact shared diagonal seam (x=0, z=0 on Y=2 face splits triangles)
        diag_hit = cast_ray_bvh(Point3D(0.0, 0.0, 0.0), Point3D(0.0, 10.0, 0.0), [box], bvh)
        self.assertIsNotNone(diag_hit)

        # Grazing edge hit along top edge Z=1.0 and clean miss just above at Z=1.001
        graze_hit = cast_ray_bvh(Point3D(0.0, 0.0, 1.0), Point3D(0.0, 10.0, 1.0), [box], bvh)
        self.assertIsNotNone(graze_hit)
        miss = cast_ray_bvh(Point3D(0.0, 0.0, 1.001), Point3D(0.0, 10.0, 1.001), [box], bvh)
        self.assertIsNone(miss)

        # Near-parallel shallow angle ray (sin(theta) ~ 1e-5) hitting top face Y=2..4
        shallow = cast_ray_bvh(
            Point3D(0.0, 0.0, 1.0 + 3e-5),
            Point3D(0.0, 10.0, 1.0 - 7e-5),
            [box],
            bvh,
        )
        self.assertIsNotNone(shallow)
        assert shallow is not None
        self.assertTrue(2.0 <= shallow.distance_m <= 4.0)

        # Large world coordinate translation (~1e4 m) preserves sub-millimeter precision
        shift = 10000.0
        far_box = box_to_triangle_mesh(
            BoundingBox3D(Point3D(shift - 1.0, shift + 2.0, shift - 1.0), Point3D(shift + 1.0, shift + 4.0, shift + 1.0)),
            element_id="FAR_BOX",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        far_bvh = build_bvh([far_box])
        far_hit = cast_ray_bvh(
            Point3D(shift, shift, shift),
            Point3D(shift, shift + 10.0, shift),
            [far_box],
            far_bvh,
        )
        self.assertIsNotNone(far_hit)
        assert far_hit is not None
        self.assertAlmostEqual(far_hit.distance_m, 2.0, places=6)


class TestSceneVisibility3DAndDiscrepancy(unittest.TestCase):
    """Verify full 3D visibility evaluation, discrepancy flags, and focal priorities."""

    def test_aligned_c150_all_clear_vs_c120_and_flat_floor_obstructed(self) -> None:
        # C=150mm > head_top_offset=130mm -> all 40 seats clear in 3D
        clear_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=5)
        clear_rep = evaluate_scene_visibility_3d(clear_scene)
        self.assertEqual(clear_rep.total_evaluated_seats, 40)
        self.assertEqual(clear_rep.clear_primary_count, 40)
        self.assertEqual(clear_rep.obstructed_primary_count, 0)
        self.assertEqual(clear_rep.failed_seat_ids, ())
        self.assertEqual(clear_rep.discrepancy_seat_ids, ())

        # C=120mm < head_top_offset=130mm passes analytical eye clearance, yet diagonal rays
        # from R02 outer seats (X=+/-2.455) to stage center hit R01 S03 finite-height heads!
        c120_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.120, num_rows=5)
        c120_rep = evaluate_scene_visibility_3d(c120_scene)
        self.assertEqual(c120_rep.clear_primary_count, 38)
        self.assertEqual(c120_rep.obstructed_primary_count, 2)
        self.assertEqual(c120_rep.failed_seat_ids, ("R02_B1_S04", "R02_B2_S04"))
        self.assertEqual(c120_rep.discrepancy_seat_ids, ("R02_B1_S04", "R02_B2_S04"))
        self.assertEqual(c120_rep.blocker_breakdown["HEAD"], 2)

        # Direct-ahead flat floor (rise = 0.0, focal directly ahead of Bay 1 Seat 1 at X=0.865):
        # Row 1 clears; every rear row (Rows 2..4) physically hits Row n-1 head!
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.05,
            first_row_eye_above_aps_m=0.60,
        )
        flat_scene = build_straight_seating_scene(
            solve_constant_rise_profile(params, 0.0),
            SeatingLayoutConfig(num_bays=1, seats_per_bay=1, aisle_width_m=1.20),
        )
        # Bay 1 single seat center is at X = +0.265 m; add direct-ahead primary focal at X = +0.265 m
        direct_fp = FocalPointSpec("FOCAL_DIRECT", "Direct Ahead APS", Point3D(0.265, 0.0, 1.05))
        flat_scene_direct = evaluate_scene_visibility_3d(
            flat_scene,
            config=RayCastConfig(focal_priorities={"FOCAL_APS_01": FocalPriority.OPTIONAL, "FOCAL_DIRECT": FocalPriority.PRIMARY}),
            extra_focal_points=[direct_fp],
        )
        self.assertEqual(flat_scene_direct.clear_primary_count, 1)  # Row 1 clear
        self.assertEqual(flat_scene_direct.obstructed_primary_count, 3)  # Rows 2..4 blocked
        self.assertEqual(flat_scene_direct.blocker_breakdown["HEAD"], 3)

    def test_staggered_oblique_analytical_vs_3d_discrepancy(self) -> None:
        # Staggered C=60mm passes adjacent C=0.060m analytically, yet outer seats look obliquely through Row n-1 heads
        staggered_scene = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5)
        rep = evaluate_scene_visibility_3d(staggered_scene)
        self.assertGreater(rep.obstructed_primary_count, 0)
        self.assertGreater(len(rep.discrepancy_seat_ids), 0)
        # Repeat evaluation is strictly deterministic
        rep2 = evaluate_scene_visibility_3d(staggered_scene)
        self.assertEqual(rep, rep2)

    def test_custom_obstruction_torso_and_tiered_focal_priorities(self) -> None:
        # Note: C=150mm passes at centerline D_{n-1}, yet finite head_depth=0.20m means Row 3 clips
        # Row 2 forehead edge; C=180mm clears even finite head depth while optional wing hits guardrail!
        base_study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=3,
                first_row_distance_m=4.0,
                row_tread_m=0.9,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.05,
                first_row_eye_above_aps_m=0.60,
                target_c_value_m=0.180,
            )
        )
        scene = build_straight_seating_scene(
            base_study,
            SeatingLayoutConfig(num_bays=1, seats_per_bay=2, include_torso_obstacles=True),
        )
        # Custom guardrail/column blocking ONLY optional right-side focal point
        opt_fp = FocalPointSpec("FOCAL_OPT_WING", "Side Wing Optional", Point3D(6.0, -2.0, 1.2))
        blocker = box_to_triangle_mesh(
            BoundingBox3D(Point3D(1.5, 2.0, 0.5), Point3D(4.0, 2.5, 2.5)),
            element_id="GUARDRAIL_WING_01",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        cfg = RayCastConfig(
            include_torsos=True,
            focal_priorities={
                "FOCAL_APS_01": FocalPriority.PRIMARY,
                "FOCAL_OPT_WING": FocalPriority.OPTIONAL,
            },
        )
        rep = evaluate_scene_visibility_3d(scene, config=cfg, extra_focal_points=[opt_fp], extra_meshes=[blocker])
        self.assertEqual(rep.clear_primary_count, 6)  # Primary APS 100% clear
        self.assertEqual(rep.obstructed_primary_count, 0)
        self.assertTrue(all(not s.is_all_clear for s in rep.seat_summaries))
        self.assertTrue(all(s.is_primary_clear and s.worst_grade != VisibilityGrade.OBSTRUCTED for s in rep.seat_summaries))
        # Verify optional rays hit GUARDRAIL_WING_01
        opt_blockers = {r.first_blocker_id for r in rep.ray_results if r.focal_point_id == "FOCAL_OPT_WING"}
        self.assertEqual(opt_blockers, {"GUARDRAIL_WING_01"})

    def test_p0_worst_point_clearance_crown_grading_and_row1_staggered_discrepancy(self) -> None:
        # 1. Worst-point interval clearance detects forehead edge tighter than midpoint on descending ray:
        # At C=150mm, R02 outer seat clears Row 1 S03 forehead edge by only 1.25mm (<10mm -> MARGINAL),
        # whereas at C=180mm all 40 seats clear >= 30.5mm (0 MARGINAL seats).
        c150_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=5)
        c150_rep = evaluate_scene_visibility_3d(c150_scene)
        r02_s04 = next(s for s in c150_rep.seat_summaries if s.seat_id == "R02_B1_S04")
        self.assertIsNotNone(r02_s04.min_vertical_clearance_m)
        assert r02_s04.min_vertical_clearance_m is not None
        self.assertAlmostEqual(r02_s04.min_vertical_clearance_m, 0.00125, places=5)
        self.assertEqual(r02_s04.worst_grade, VisibilityGrade.MARGINAL)

        c180_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.180, num_rows=5)
        c180_rep = evaluate_scene_visibility_3d(c180_scene)
        self.assertEqual(c180_rep.grade_breakdown.get(VisibilityGrade.MARGINAL.value, 0), 0)

        # 2. Overhead soffit obstacle strictly above ray yields positive under-soffit clearance!
        one_row_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=1)
        one_seat_cfg = RayCastConfig()
        overhead_soffit = box_to_triangle_mesh(
            BoundingBox3D(Point3D(0.0, 2.0, 1.60), Point3D(1.5, 3.0, 2.40)),
            element_id="OVERHEAD_SOFFIT_01",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        soffit_rep = evaluate_scene_visibility_3d(one_row_scene, config=one_seat_cfg, extra_meshes=[overhead_soffit])
        b2_s1_summary = next(s for s in soffit_rep.seat_summaries if s.seat_id == "R01_B2_S01")
        self.assertTrue(b2_s1_summary.is_primary_clear)
        self.assertIsNotNone(b2_s1_summary.min_vertical_clearance_m)
        assert b2_s1_summary.min_vertical_clearance_m is not None
        self.assertGreater(b2_s1_summary.min_vertical_clearance_m, 0.0)
        self.assertAlmostEqual(b2_s1_summary.min_vertical_clearance_m, 0.10, delta=0.04)

        # Curb below Row 1 B1 S4 ray is detected as Row 1 analytical-vs-3D discrepancy!
        row1_curb = box_to_triangle_mesh(
            BoundingBox3D(Point3D(-1.50, 2.20, 1.00), Point3D(-1.25, 2.35, 1.85)),
            element_id="ROW1_CURB",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        curb_rep = evaluate_scene_visibility_3d(c150_scene, extra_meshes=[row1_curb])
        self.assertIn("R01_B1_S04", curb_rep.failed_seat_ids)
        self.assertIn("R01_B1_S04", curb_rep.discrepancy_seat_ids)

        # 3. Staggered Row 3+ where Phase 1 already reports clears_two_rows_ahead_head=False must NOT be flagged as discrepancy!
        staggered_scene = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5)
        staggered_rep = evaluate_scene_visibility_3d(staggered_scene)
        row3_plus_fails = [s for s in staggered_rep.seat_summaries if s.row_number >= 3 and not s.is_primary_clear]
        self.assertGreater(len(row3_plus_fails), 0)
        for s in row3_plus_fails:
            row_res = next(r for r in staggered_scene.study_result.rows if r.row_number == s.row_number)
            if row_res.clears_two_rows_ahead_head is False:
                self.assertFalse(s.analytical_vs_3d_discrepancy)


if __name__ == "__main__":
    unittest.main()
