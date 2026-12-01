"""Independent pure-Python unit and regression tests for sightline engine."""

from fractions import Fraction
import math
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    ArenaScenario,
    FloorProfileMode,
    ProvenanceTag,
    SightlineParameters,
    ZoneSpec,
    analyze_staggered_lateral_window,
    check_balcony_railing_clearance,
    compute_constant_rise_for_target_c,
    compute_isocidomal_eye_elevations_recursive,
    compute_isocidomal_eye_elevations_summation,
    decompose_aisle_steps,
    evaluate_sightline_clearance,
    evaluate_staggered_ray_at_prev_row,
    evaluate_visual_cones,
    preset_scenario_a_sports_lower_tier,
    preset_scenario_b_concert_main_tier,
    solve_constant_rise_profile,
    solve_isocidomal_profile,
    solve_zoned_profile,
)


class TestIsocidomalBenchmark(unittest.TestCase):
    """Verify exact rational hand-calculated benchmark and large-N stability."""

    def test_five_row_exact_rational_benchmark_and_study_summaries(self) -> None:
        # Independent exact Fraction calculation: D1=4, T=9/10, E1=3/5, C=3/25
        d1, tread, e1, c_val = Fraction(4, 1), Fraction(9, 10), Fraction(3, 5), Fraction(3, 25)
        exact_e = [e1]
        for n in range(2, 6):
            d_prev = d1 + (n - 2) * tread
            d_curr = d1 + (n - 1) * tread
            exact_e.append((d_curr / d_prev) * (exact_e[-1] + c_val))

        e_rec = compute_isocidomal_eye_elevations_recursive(4.0, 0.9, 0.6, 0.12, 5)
        e_sum = compute_isocidomal_eye_elevations_summation(4.0, 0.9, 0.6, 0.12, 5)
        for i in range(5):
            self.assertAlmostEqual(e_rec[i], float(exact_e[i]), places=12)
            self.assertAlmostEqual(e_sum[i], float(exact_e[i]), places=12)

        params = SightlineParameters(
            num_rows=5,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.05,
            first_row_eye_above_aps_m=0.6,
            eye_height_m=1.12,
            head_top_offset_m=0.13,
            target_c_value_m=0.120,
        )
        study = solve_isocidomal_profile(params)
        self.assertEqual(study.profile_mode, FloorProfileMode.ISOCIDOMAL)
        self.assertTrue(study.all_rakes_compliant)
        self.assertFalse(study.has_reverse_slope)
        self.assertTrue(study.all_aisle_steps_feasible)
        self.assertEqual(study.infeasible_aisle_rows, ())
        self.assertFalse(study.aisle_riser_uniform_within_zones)
        self.assertTrue(study.all_rows_meet_target_c)
        # 120 mm target clearance < 130 mm physical head_top_offset_m
        self.assertFalse(study.all_rows_clear_governing_head)
        self.assertTrue(study.all_vertical_gaze_compliant)
        self.assertAlmostEqual(study.max_abs_rake_angle_deg, 20.63, places=2)

        expected_rise = [0.0000, 0.2820, 0.3040, 0.3227, 0.3388]
        for idx, row in enumerate(study.rows):
            self.assertAlmostEqual(row.eye_elevation_above_aps_m, float(exact_e[idx]), places=12)
            self.assertAlmostEqual(row.row_elevation_rise_m, expected_rise[idx], places=4)
            if idx >= 1:
                self.assertAlmostEqual(row.c_value_prev_row_m, 0.120, places=9)
                self.assertTrue(row.meets_target_c_prev_row)
                self.assertFalse(row.clears_prev_row_head)
                self.assertEqual(row.aisle_steps.aisle_steps_per_row, 2)
                self.assertEqual(row.aisle_steps.intermediate_steps, 1)

    def test_large_n_numerical_equivalence(self) -> None:
        e_rec = compute_isocidomal_eye_elevations_recursive(4.0, 0.9, 0.6, 0.12, 200)
        e_sum = compute_isocidomal_eye_elevations_summation(4.0, 0.9, 0.6, 0.12, 200)
        max_diff = max(abs(a - b) for a, b in zip(e_rec, e_sum))
        self.assertLess(max_diff, 1e-11)


class TestAisleStairValidation(unittest.TestCase):
    """Verify aisle step decomposition under simultaneous riser & going bounds."""

    def test_valid_single_and_multi_step_decompositions(self) -> None:
        r1 = decompose_aisle_steps(0.150, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r1.feasible)
        self.assertEqual(r1.aisle_steps_per_row, 1)
        self.assertEqual(r1.intermediate_steps, 0)

        # Rise 0.300 admits both k=2 (150mm, going=450mm) and k=3 (100mm, going=300mm);
        # documented policy picks smallest feasible k=2.
        r_tie = decompose_aisle_steps(0.300, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r_tie.feasible)
        self.assertEqual(r_tie.aisle_steps_per_row, 2)
        self.assertAlmostEqual(r_tie.aisle_step_riser_m, 0.150, places=6)

        r3 = decompose_aisle_steps(0.450, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r3.feasible)
        self.assertEqual(r3.aisle_steps_per_row, 3)
        self.assertEqual(r3.intermediate_steps, 2)
        self.assertAlmostEqual(r3.aisle_step_going_m, 0.300, places=6)

    def test_exact_min_max_riser_and_going_boundaries(self) -> None:
        r_min = decompose_aisle_steps(0.100, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r_min.feasible)
        self.assertEqual(r_min.aisle_steps_per_row, 1)

        r_max = decompose_aisle_steps(0.180, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r_max.feasible)
        self.assertEqual(r_max.aisle_steps_per_row, 1)

        # k=3 gives exact min_going = 0.84 / 3 = 0.280 m
        r_going = decompose_aisle_steps(0.450, tread_m=0.840, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertTrue(r_going.feasible)
        self.assertEqual(r_going.aisle_steps_per_row, 3)

    def test_flat_transition_is_feasible_with_zero_steps(self) -> None:
        r_flat = decompose_aisle_steps(0.0, tread_m=0.900)
        self.assertTrue(r_flat.feasible)
        self.assertEqual(r_flat.aisle_steps_per_row, 0)
        self.assertEqual(r_flat.intermediate_steps, 0)

    def test_infeasible_cases_and_large_rise_o1_rejection(self) -> None:
        # Gap between k=1 (220 > 180) and k=2 (110 < 140)
        r_gap = decompose_aisle_steps(0.220, tread_m=0.900, min_riser_m=0.140, max_riser_m=0.180, min_going_m=0.280)
        self.assertFalse(r_gap.feasible)
        self.assertIsNone(r_gap.aisle_steps_per_row)

        # Below min riser even at k=1
        r_low = decompose_aisle_steps(0.050, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertFalse(r_low.feasible)

        # Violates min going
        r_going = decompose_aisle_steps(0.600, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertFalse(r_going.feasible)
        self.assertIn("min going", r_going.reason)

        # Negative rise
        r_neg = decompose_aisle_steps(-0.050, tread_m=0.900)
        self.assertFalse(r_neg.feasible)

        # Extreme rise bounded by k_going_max rejects in O(1) without hanging
        r_huge = decompose_aisle_steps(1e7, tread_m=0.900, min_riser_m=0.100, max_riser_m=0.180, min_going_m=0.280)
        self.assertFalse(r_huge.feasible)
        self.assertIsNone(r_huge.aisle_steps_per_row)

    def test_both_isocidomal_and_zoned_propagate_infeasible_steps(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            first_row_eye_above_aps_m=0.6,
            min_aisle_riser_m=0.140,
            max_aisle_riser_m=0.180,
            min_aisle_going_m=0.280,
        )
        zoned = solve_zoned_profile(params, [ZoneSpec(name="Gap", row_count=4, row_elevation_rise_m=0.220)])
        self.assertFalse(zoned.all_aisle_steps_feasible)
        self.assertEqual(zoned.infeasible_aisle_rows, (2, 3, 4))

        # Isocidomal with huge C -> steep rise violating min_going
        iso_infeasible = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=3,
                first_row_distance_m=4.0,
                row_tread_m=0.9,
                stage_height_m=1.0,
                first_row_eye_above_aps_m=0.6,
                target_c_value_m=0.50,
                min_aisle_riser_m=0.100,
                max_aisle_riser_m=0.180,
                min_aisle_going_m=0.280,
            )
        )
        self.assertFalse(iso_infeasible.all_aisle_steps_feasible)
        self.assertEqual(iso_infeasible.infeasible_aisle_rows, (2, 3))


class TestReverseSlopesNumericalGuardsAndClearance(unittest.TestCase):
    """Regression tests for M1 (negative rake), M3 (NaN/inf), and clearance."""

    def test_zoned_negative_rake_flags_reverse_slope_and_max_abs_rake(self) -> None:
        study = solve_zoned_profile(
            SightlineParameters(num_rows=3, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0),
            [ZoneSpec(name="ReverseBank", row_count=3, row_elevation_rise_m=-0.80)],
        )
        self.assertTrue(study.has_reverse_slope)
        self.assertFalse(study.all_rakes_compliant)
        self.assertAlmostEqual(study.max_abs_rake_angle_deg, math.degrees(math.atan2(0.80, 0.90)), places=4)
        self.assertTrue(study.rows[1].is_reverse_slope)
        self.assertFalse(study.rows[1].rake_compliant)
        self.assertTrue(any("Reverse" in w for w in study.warnings))

    def test_isocidomal_reverse_slope_when_e1_below_negative_threshold(self) -> None:
        # E1=-0.48, D1=2.0, T=0.9, C=0.12 => E2 = (2.9/2.0)*(-0.36) = -0.522 (< E1 => rise -0.042m)
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=3,
                first_row_distance_m=2.0,
                row_tread_m=0.9,
                stage_height_m=2.0,
                aps_height_above_stage_m=0.05,
                first_row_eye_above_aps_m=-0.48,
                target_c_value_m=0.12,
            )
        )
        self.assertAlmostEqual(study.rows[1].eye_elevation_above_aps_m, -0.522, places=6)
        self.assertAlmostEqual(study.rows[1].row_elevation_rise_m, -0.042, places=6)
        self.assertTrue(study.rows[1].is_reverse_slope)
        self.assertTrue(study.has_reverse_slope)
        self.assertFalse(study.all_rakes_compliant)

    def test_nan_inf_and_bool_rejected_across_all_public_functions(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                decompose_aisle_steps(bad, 0.9)
            with self.assertRaises(ValueError):
                decompose_aisle_steps(0.2, bad)
            with self.assertRaises(ValueError):
                compute_isocidomal_eye_elevations_recursive(bad, 0.9, 0.6, 0.12, 3)
            with self.assertRaises(ValueError):
                compute_isocidomal_eye_elevations_summation(4.0, 0.9, bad, 0.12, 3)
            with self.assertRaises(ValueError):
                compute_constant_rise_for_target_c(4.0, 0.9, 0.6, bad, 3)
            with self.assertRaises(ValueError):
                evaluate_sightline_clearance(bad, 1.0, 4.0, 0.6)
            with self.assertRaises(ValueError):
                analyze_staggered_lateral_window(tread_m=bad)
            with self.assertRaises(ValueError):
                evaluate_staggered_ray_at_prev_row(5.8, 0.9, bad)
            with self.assertRaises(ValueError):
                check_balcony_railing_clearance(15.0, bad, 1.12, 0.7, 1.0, 0.7)
            with self.assertRaises(ValueError):
                solve_isocidomal_profile(
                    SightlineParameters(num_rows=3, first_row_distance_m=bad, row_tread_m=0.9, stage_height_m=1.0)
                )
            with self.assertRaises(ValueError):
                solve_constant_rise_profile(
                    SightlineParameters(num_rows=3, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0),
                    constant_rise_m=bad,
                )
            with self.assertRaises(ValueError):
                solve_zoned_profile(
                    SightlineParameters(num_rows=3, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0),
                    [ZoneSpec(name="Z", row_count=3, row_elevation_rise_m=bad)],
                )

        with self.assertRaises(ValueError):
            compute_isocidomal_eye_elevations_recursive(4.0, 0.9, 0.6, 0.12, True)  # type: ignore[arg-type]

    def test_direct_evaluate_sightline_clearance(self) -> None:
        # Sightline from (10, 2.5) at D=6 hits Z = 2.5*(6/10)=1.5; ahead eye at 1.38 => C = 0.12 m
        self.assertAlmostEqual(evaluate_sightline_clearance(10.0, 2.5, 6.0, 1.38), 0.12, places=9)
        with self.assertRaises(ValueError):
            evaluate_sightline_clearance(6.0, 1.5, 6.0, 1.0)
        with self.assertRaises(ValueError):
            evaluate_sightline_clearance(6.0, 1.5, 0.0, 1.0)


class TestStaggeredCValueProofsAndLimits(unittest.TestCase):
    """Verify M2 (staggered C semantics) and M5 (2D rectilinear window & boundaries)."""

    def test_constant_rise_staggered_target_vs_physical_head_clearance(self) -> None:
        # With target_c=0.060 and head_top_offset=0.130, 10-row constant rise achieves C1>=60mm, C2=120mm.
        # Adjacent-row target C passes AND C2 == 2*C analytically, yet physical 130mm head clearance fails!
        params = SightlineParameters(
            num_rows=10,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            first_row_eye_above_aps_m=0.6,
            head_top_offset_m=0.130,
            target_c_value_m=0.060,
            staggered=True,
        )
        r_const = compute_constant_rise_for_target_c(4.0, 0.9, 0.6, 0.060, 10)
        self.assertAlmostEqual(r_const, 0.3165, places=4)

        study = solve_constant_rise_profile(params)
        self.assertTrue(study.rows[1].meets_target_c_prev_row)
        self.assertIsNone(study.rows[1].two_row_clearance_vs_double_target_c_m)
        for row in study.rows[2:]:
            self.assertAlmostEqual(row.c_ratio_2_to_1, 2.0, places=6)
            self.assertTrue(row.meets_target_c_prev_row)
            self.assertGreaterEqual(row.two_row_clearance_vs_double_target_c_m, -1e-9)
        self.assertAlmostEqual(study.rows[9].c_value_prev_row_m, 0.060, places=9)
        self.assertAlmostEqual(study.rows[9].c_value_two_rows_ahead_m, 0.120, places=9)
        self.assertAlmostEqual(study.rows[9].two_row_clearance_vs_double_target_c_m, 0.0, places=9)
        self.assertTrue(study.all_rows_meet_target_c)
        self.assertFalse(study.rows[9].clears_two_rows_ahead_head)
        self.assertFalse(study.all_rows_clear_governing_head)
        self.assertTrue(any("Physical two-row head clearance" in w for w in study.warnings))
        self.assertFalse(any("Adjacent-row target C-value" in w for w in study.warnings))

    def test_isocidomal_60mm_adjacent_c_passes_while_physical_two_row_head_fails(self) -> None:
        # C_{n, n-2} = C * (1 + D_{n-2}/D_{n-1}) < 2*C strictly => Row 3 gets 108.98 mm < 120 mm.
        # Adjacent-row target C (60mm) STILL PASSES; physical two-row head clearance (130mm) fails!
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=10,
                first_row_distance_m=4.0,
                row_tread_m=0.9,
                stage_height_m=1.0,
                first_row_eye_above_aps_m=0.6,
                head_top_offset_m=0.130,
                target_c_value_m=0.060,
                staggered=True,
            )
        )
        self.assertAlmostEqual(study.rows[2].c_value_two_rows_ahead_m * 1000.0, 108.98, places=2)
        self.assertAlmostEqual(study.rows[4].c_value_two_rows_ahead_m * 1000.0, 111.94, places=2)
        self.assertAlmostEqual(study.rows[9].c_value_two_rows_ahead_m * 1000.0, 115.18, places=2)
        self.assertAlmostEqual(study.rows[2].two_row_clearance_vs_double_target_c_m * 1000.0, -11.02, places=2)
        self.assertTrue(study.rows[2].meets_target_c_prev_row)
        self.assertTrue(study.all_rows_meet_target_c)
        self.assertFalse(study.rows[2].clears_two_rows_ahead_head)
        self.assertFalse(study.all_rows_clear_governing_head)

    def test_isocidomal_staggered_passes_both_when_head_cleared_despite_below_2c(self) -> None:
        # Hand-calculated with target_c=0.075, D1=4.0, T=0.9, E1=0.6, head_top_offset=0.130:
        # Row 3: C_(3,1) = 75 * (1 + 4.0/4.9) = 136.2245 mm (>= 130 mm physical head, yet < 2*75=150 mm)
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=10,
                first_row_distance_m=4.0,
                row_tread_m=0.9,
                stage_height_m=1.0,
                first_row_eye_above_aps_m=0.6,
                head_top_offset_m=0.130,
                target_c_value_m=0.075,
                staggered=True,
            )
        )
        self.assertAlmostEqual(study.rows[2].c_value_two_rows_ahead_m * 1000.0, 136.22, places=2)
        self.assertAlmostEqual(study.rows[2].two_row_clearance_vs_double_target_c_m * 1000.0, -13.78, places=2)
        self.assertTrue(study.all_rows_meet_target_c)
        self.assertTrue(study.all_rows_clear_governing_head)

    def test_staggered_window_evaluates_row2_binocular_and_monocular(self) -> None:
        # At D1=4.0, T=0.9 => D2=4.90m. Clear half windows: mono=0.175m (11.00 deg), bino=0.1435m (9.06 deg).
        win_mono_fail = analyze_staggered_lateral_window(
            seat_width_m=0.530,
            head_width_m=0.180,
            tread_m=0.900,
            interpupillary_distance_m=0.063,
            first_row_distance_m=4.0,
            target_focal_width_m=24.0,
        )
        self.assertAlmostEqual(win_mono_fail.evaluation_row_distance_m, 4.90, places=4)
        self.assertAlmostEqual(win_mono_fail.max_oblique_angle_monocular_deg, 11.00, places=2)
        self.assertAlmostEqual(win_mono_fail.max_oblique_angle_binocular_deg, 9.06, places=2)
        self.assertTrue(win_mono_fail.target_half_width_exceeds_monocular_window_at_second_row)
        self.assertTrue(win_mono_fail.target_half_width_exceeds_binocular_window_at_second_row)
        self.assertGreaterEqual(len(win_mono_fail.limitations), 4)

        # Binocular-only trigger: half-width 0.875m at D2=4.90m -> atan(0.875/4.9)=10.12 deg (9.06 < 10.12 < 11.00)
        win_bino_only = analyze_staggered_lateral_window(
            seat_width_m=0.530,
            head_width_m=0.180,
            tread_m=0.900,
            interpupillary_distance_m=0.063,
            first_row_distance_m=4.0,
            target_focal_width_m=1.75,
        )
        self.assertFalse(win_bino_only.target_half_width_exceeds_monocular_window_at_second_row)
        self.assertTrue(win_bino_only.target_half_width_exceeds_binocular_window_at_second_row)
        self.assertIn("binocular", win_bino_only.oblique_occlusion_warning.lower())

    def test_staggered_ray_left_right_symmetry_and_head_edge_boundary(self) -> None:
        right = evaluate_staggered_ray_at_prev_row(5.80, 0.90, 1.5, 0.530, 0.180)
        left = evaluate_staggered_ray_at_prev_row(5.80, 0.90, -1.5, 0.530, 0.180)
        self.assertTrue(right.hits_prev_row_head)
        self.assertTrue(left.hits_prev_row_head)
        self.assertAlmostEqual(right.nearest_prev_row_head_center_m, 0.265, places=6)
        self.assertAlmostEqual(left.nearest_prev_row_head_center_m, -0.265, places=6)
        self.assertAlmostEqual(right.lateral_clearance_to_prev_row_head_m, left.lateral_clearance_to_prev_row_head_m, places=9)

        # Exact grazing boundary: ray_x_prev = 0.265 + 0.090 = 0.355m => target_x = 0.355 * (5.80/0.90)
        target_exact_edge = 0.355 * (5.80 / 0.90)
        edge_res = evaluate_staggered_ray_at_prev_row(5.80, 0.90, target_exact_edge, 0.530, 0.180)
        self.assertFalse(edge_res.hits_prev_row_head)

        inside_res = evaluate_staggered_ray_at_prev_row(5.80, 0.90, 0.354 * (5.80 / 0.90), 0.530, 0.180)
        self.assertTrue(inside_res.hits_prev_row_head)


class TestZonesModelsVisualConesAndPresets(unittest.TestCase):
    """Verify M4, m1-m6, visual cones, gaze bounds, railing, and presets."""

    def test_zoned_profile_validation_custom_tread_and_single_row_zone(self) -> None:
        base = SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=0.9)

        # Duplicate zone names rejected
        with self.assertRaises(ValueError):
            solve_zoned_profile(
                base,
                [ZoneSpec("Z1", 2, 0.24), ZoneSpec("Z1", 2, 0.30)],
            )
        # Empty zone name rejected
        with self.assertRaises(ValueError):
            solve_zoned_profile(base, [ZoneSpec("   ", 4, 0.24)])
        # Row count mismatch rejected
        with self.assertRaises(ValueError):
            solve_zoned_profile(base, [ZoneSpec("Z1", 3, 0.24)])
        # Single-row first zone with non-zero rise rejected (never silently ignored)
        with self.assertRaises(ValueError):
            solve_zoned_profile(base, [ZoneSpec("Z1", 1, 0.25), ZoneSpec("Z2", 3, 0.30)])

        # Single-row first zone with rise=0.0 AND custom per-zone tread succeeds cleanly
        study = solve_zoned_profile(
            base,
            [ZoneSpec("DatumRow", 1, 0.0), ZoneSpec("Main", 3, 0.30, row_tread_m=1.05)],
        )
        self.assertAlmostEqual(study.rows[1].distance_from_aps_m, 5.05, places=6)
        self.assertAlmostEqual(study.rows[1].row_elevation_rise_m, 0.30, places=6)
        self.assertTrue(study.aisle_riser_uniform_within_zones)

        # Explicit constant_rise_m=0.0 on solve_constant_rise_profile
        flat_bank = solve_constant_rise_profile(base, constant_rise_m=0.0)
        self.assertTrue(flat_bank.all_aisle_steps_feasible)
        self.assertAlmostEqual(flat_bank.max_abs_rake_angle_deg, 0.0, places=6)

    def test_first_row_elevation_conflict_and_immutability(self) -> None:
        # Conflicting floor elevation vs E1 raises ValueError
        with self.assertRaises(ValueError):
            SightlineParameters(
                num_rows=3,
                first_row_distance_m=4.0,
                row_tread_m=0.9,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.0,
                first_row_floor_elevation_m=0.0,
                first_row_eye_above_aps_m=0.6,  # floor=0 -> implied E1=0.12 != 0.6
                eye_height_m=1.12,
            )

        # Consistent inputs succeed and provenance/containers are immutable
        p = SightlineParameters(
            num_rows=3,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.0,
            first_row_floor_elevation_m=0.48,
            first_row_eye_above_aps_m=0.60,
            eye_height_m=1.12,
        )
        with self.assertRaises(TypeError):
            p.provenance["num_rows"] = ProvenanceTag.OFFICIAL_LECTURE  # type: ignore[index]
        study = solve_isocidomal_profile(p)
        self.assertIsInstance(study.rows, tuple)
        self.assertIsInstance(study.warnings, tuple)

    def test_vertical_gaze_upward_and_downward_violations(self) -> None:
        # Downward violation: E1 = +1.5 m at D1 = 2.0 m => angle = -atan(1.5/2.0) = -36.87 deg (< -30)
        down_bad = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=2,
                first_row_distance_m=2.0,
                row_tread_m=0.9,
                stage_height_m=0.0,
                aps_height_above_stage_m=0.0,
                first_row_eye_above_aps_m=1.50,
            )
        )
        self.assertAlmostEqual(down_bad.rows[0].vertical_sightline_angle_deg, -36.87, places=2)
        self.assertFalse(down_bad.rows[0].vertical_gaze_compliant)
        self.assertFalse(down_bad.all_vertical_gaze_compliant)

        # Upward violation: E1 = -1.2 m at D1 = 2.0 m => angle = +atan(1.2/2.0) = +30.96 deg (> +25)
        up_bad = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=2,
                first_row_distance_m=2.0,
                row_tread_m=0.9,
                stage_height_m=2.0,
                aps_height_above_stage_m=0.0,
                first_row_eye_above_aps_m=-1.20,
            )
        )
        self.assertAlmostEqual(up_bad.rows[0].vertical_sightline_angle_deg, 30.96, places=2)
        self.assertFalse(up_bad.rows[0].vertical_gaze_compliant)
        self.assertFalse(up_bad.all_vertical_gaze_compliant)

    def test_visual_cones_single_two_row_and_all_distance_contours(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_visual_cones([])

        one_row = solve_isocidomal_profile(
            SightlineParameters(num_rows=1, first_row_distance_m=10.0, row_tread_m=0.9, stage_height_m=0.5)
        )
        self.assertIsNone(one_row.visual_cone.zone2_mid_angle_deg)
        self.assertIsNone(one_row.visual_cone.zone3_rear_angle_deg)
        self.assertIn("<= 30 m", one_row.visual_cone.distance_category)

        two_rows = solve_isocidomal_profile(
            SightlineParameters(num_rows=2, first_row_distance_m=32.0, row_tread_m=0.9, stage_height_m=0.5)
        )
        self.assertIsNone(two_rows.visual_cone.zone2_mid_angle_deg)
        self.assertIsNotNone(two_rows.visual_cone.zone3_rear_angle_deg)
        self.assertIn("30-35 m", two_rows.visual_cone.distance_category)

        for d1, expected_substr in [(37.0, "35-40 m"), (44.0, "40-50 m"), (55.0, "Beyond 50 m")]:
            s = solve_isocidomal_profile(
                SightlineParameters(
                    num_rows=1,
                    first_row_distance_m=d1,
                    row_tread_m=0.9,
                    stage_height_m=0.5,
                    first_row_eye_above_aps_m=0.0,
                )
            )
            self.assertIn(expected_substr, s.visual_cone.distance_category)

    def test_balcony_railing_upward_gaze_and_bounds(self) -> None:
        # Upward gaze E1=-1.0m at D1=10m, railing 1.0m ahead -> ray rises by +0.10m to 1.22m above floor
        up_rail = check_balcony_railing_clearance(10.0, -1.0, 1.12, 1.00, 1.05, 1.0)
        self.assertTrue(up_rail.clear_of_solid_railing)
        self.assertAlmostEqual(up_rail.sightline_height_at_railing_above_floor_m, 1.22, places=6)
        self.assertAlmostEqual(up_rail.clearance_margin_m, 0.22, places=6)

        with self.assertRaises(ValueError):
            check_balcony_railing_clearance(10.0, 1.0, 1.12, 0.70, 1.05, 0.0)
        with self.assertRaises(ValueError):
            check_balcony_railing_clearance(10.0, 1.0, 1.12, 0.70, 1.05, 10.0)

    def test_presets_preserve_all_provenance_keys_and_honest_tags(self) -> None:
        sports_p = preset_scenario_a_sports_lower_tier(num_rows=16)
        concert_p = preset_scenario_b_concert_main_tier(num_rows=18)

        self.assertEqual(sports_p.scenario, ArenaScenario.SPORTS_BASKETBALL)
        self.assertEqual(concert_p.scenario, ArenaScenario.CONCERT_END_STAGE)

        # Must preserve ALL 20 default provenance keys (never drop defaults on override)
        self.assertEqual(len(sports_p.provenance), 20)
        self.assertEqual(len(concert_p.provenance), 20)
        for p in (sports_p, concert_p):
            self.assertEqual(p.provenance["min_aisle_riser_m"], ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION)
            self.assertEqual(p.provenance["first_row_floor_elevation_m"], ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION)
            self.assertEqual(p.provenance["num_rows"], ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION)
            self.assertEqual(p.provenance["head_width_m"], ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION)

        # Sports external out-of-course tags
        self.assertEqual(sports_p.provenance["target_c_value_m"], ProvenanceTag.EXTERNAL_REFERENCE_OUTSIDE_COURSE)
        self.assertEqual(sports_p.provenance["target_focal_width_m"], ProvenanceTag.EXTERNAL_REFERENCE_OUTSIDE_COURSE)
        # Concert stage_height_m=1.20 is student example (not official lecture)
        self.assertEqual(concert_p.provenance["stage_height_m"], ProvenanceTag.STUDENT_EXAMPLE)
        self.assertEqual(concert_p.provenance["target_c_value_m"], ProvenanceTag.LECTURE_REPRODUCED_REFERENCE)
        self.assertEqual(concert_p.provenance["target_focal_width_m"], ProvenanceTag.ASSIGNMENT_BRIEF)


if __name__ == "__main__":
    unittest.main()
