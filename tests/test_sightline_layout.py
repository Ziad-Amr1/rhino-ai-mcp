"""Pure-Python unit tests for Stage 2.1 Geometry IR and Seating Layout Planner."""

from dataclasses import replace
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    BoundingBox3D,
    CapacitySummary,
    OmittedSeatRecord,
    Point3D,
    ProvenanceTag,
    SeatingLayoutConfig,
    SightlineParameters,
    ValidationCategory,
    ValidationSeverity,
    ZoneSpec,
    build_straight_seating_scene,
    build_vertical_slice_fixture,
    preset_scenario_a_sports_lower_tier,
    solve_constant_rise_profile,
    solve_isocidomal_profile,
    solve_zoned_profile,
    validate_scene_plan,
)


class TestVerticalSliceCoordinatesAndIDs(unittest.TestCase):
    """Verify vertical slice coordinates, packing, IDs, and immutability."""

    def test_vertical_slice_coordinates_platforms_stairs_and_rays(self) -> None:
        plan = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.120, num_rows=5)
        self.assertEqual(plan.unit_system, "Meters")
        self.assertTrue(plan.is_geometry_valid)
        self.assertEqual(plan.geometry_issues, ())

        # Stage: [-4, +4] x [-4, 0] x [0, 1.0] and APS at (0, 0, 1.05)
        self.assertAlmostEqual(plan.stage.width_m, 8.0, places=6)
        self.assertAlmostEqual(plan.stage.depth_m, 4.0, places=6)
        self.assertAlmostEqual(plan.stage.height_m, 1.0, places=6)
        self.assertEqual(plan.stage.bbox.min_pt, Point3D(-4.0, -4.0, 0.0))
        self.assertEqual(plan.stage.bbox.max_pt, Point3D(4.0, 0.0, 1.0))
        self.assertEqual(plan.focal_points[0].point, Point3D(0.0, 0.0, 1.05))

        # 5 rows x 2 bays -> 10 split bay platforms at D_n = 4.0, 4.9, 5.8, 6.7, 7.6
        self.assertEqual(len(plan.row_platforms), 10)
        expected_y_eye = [4.0, 4.9, 5.8, 6.7, 7.6]
        expected_floor_z = [0.5300, 0.8120, 1.1160, 1.438702, 1.777483]
        for r_idx in range(5):
            left_p = plan.row_platforms[2 * r_idx]
            right_p = plan.row_platforms[2 * r_idx + 1]
            self.assertEqual(left_p.bay_side, "PLAN_LEFT")
            self.assertEqual(right_p.bay_side, "PLAN_RIGHT")
            self.assertAlmostEqual(left_p.bbox.min_pt.x_m, -2.720, places=6)
            self.assertAlmostEqual(left_p.bbox.max_pt.x_m, -0.600, places=6)
            self.assertAlmostEqual(right_p.bbox.min_pt.x_m, 0.600, places=6)
            self.assertAlmostEqual(right_p.bbox.max_pt.x_m, 2.720, places=6)
            for plat in (left_p, right_p):
                self.assertAlmostEqual(plat.y_back_m, expected_y_eye[r_idx] + 0.25, places=6)
                self.assertAlmostEqual(plat.floor_z_m, expected_floor_z[r_idx], places=4)
                if r_idx >= 1:
                    prev_same_bay = plan.row_platforms[2 * (r_idx - 1) + (plat.bay_index - 1)]
                    self.assertAlmostEqual(plat.y_front_m, prev_same_bay.y_back_m, places=9)

        # 5 rows x 2 bays x 4 seats = 40 seats & 40 rays
        self.assertEqual(len(plan.seats), 40)
        self.assertEqual(len(plan.rays), 40)

        # Row 2..5 each have 2 aisle steps (1 intermediate) = 8 steps total
        self.assertEqual(len(plan.aisles), 1)
        aisle = plan.aisles[0]
        self.assertAlmostEqual(aisle.x_min_m, -0.60, places=6)
        self.assertAlmostEqual(aisle.x_max_m, 0.60, places=6)
        self.assertEqual(len(aisle.steps), 8)
        self.assertTrue(aisle.steps[0].is_intermediate)
        self.assertFalse(aisle.steps[1].is_intermediate)

        # Representative seats: R01_B1_S01 (PLAN_LEFT) and R01_B2_S01 (PLAN_RIGHT)
        by_id = {s.seat_id: s for s in plan.seats}
        r1_left = by_id["R01_B1_S01"]
        r1_right = by_id["R01_B2_S01"]
        self.assertEqual(r1_left.bay_side, "PLAN_LEFT")
        self.assertEqual(r1_right.bay_side, "PLAN_RIGHT")
        self.assertAlmostEqual(r1_left.eye_point.x_m, -0.865, places=6)
        self.assertAlmostEqual(r1_right.eye_point.x_m, 0.865, places=6)
        self.assertAlmostEqual(r1_right.eye_point.y_m, 4.0, places=6)
        self.assertAlmostEqual(r1_right.eye_point.z_m, 1.65, places=6)  # 1.05 + 0.60
        self.assertAlmostEqual(r1_right.head_obstacle.crown_z_m, 1.78, places=6)  # 1.65 + 0.13
        # Phase 1 analytical C-values retained without claiming 3D ray clearance
        self.assertEqual(plan.rays[0].metadata["ray_3d_status"], "PENDING_STAGE_2_2")
        with self.assertRaises(TypeError):
            r1_left.metadata["row"] = 99  # type: ignore[index]

    def test_deterministic_repeated_generation(self) -> None:
        plan_a = build_vertical_slice_fixture(staggered=True, num_rows=5)
        plan_b = build_vertical_slice_fixture(staggered=True, num_rows=5)
        self.assertEqual(plan_a, plan_b)
        self.assertEqual([s.seat_id for s in plan_a.seats], [s.seat_id for s in plan_b.seats])
        self.assertEqual([r.element_id for r in plan_a.rays], [r.element_id for r in plan_b.rays])


class TestStaggeredBayClearanceAndValidation(unittest.TestCase):
    """Verify staggered seating never encroaches on aisle and validators catch defects."""

    def test_staggered_layout_preserves_aisle_clearance_with_and_without_trim(self) -> None:
        # Default policy preserves 100% requested capacity (stagger_trim_outer_seat=False)
        self.assertFalse(SeatingLayoutConfig().stagger_trim_outer_seat)
        untrimmed_default = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5)
        self.assertTrue(untrimmed_default.is_geometry_valid)
        self.assertEqual(len(untrimmed_default.seats), 40)
        self.assertEqual(untrimmed_default.omitted_seats, ())
        self.assertEqual(untrimmed_default.capacity_summary.requested_seats, 40)
        self.assertEqual(untrimmed_default.capacity_summary.built_seats, 40)
        self.assertEqual(untrimmed_default.capacity_summary.omitted_seats, 0)
        self.assertEqual(dict(untrimmed_default.capacity_summary.omission_breakdown), {})
        self.assertTrue(untrimmed_default.capacity_summary.is_accounting_balanced)
        self.assertAlmostEqual(untrimmed_default.row_platforms[0].bbox.min_pt.x_m, -(0.60 + 4 * 0.53 + 0.265), places=6)
        self.assertAlmostEqual(untrimmed_default.row_platforms[0].bbox.max_pt.x_m, -0.60, places=6)
        self.assertAlmostEqual(untrimmed_default.row_platforms[1].bbox.min_pt.x_m, 0.60, places=6)
        self.assertAlmostEqual(untrimmed_default.row_platforms[1].bbox.max_pt.x_m, 0.60 + 4 * 0.53 + 0.265, places=6)

        by_id_default = {s.seat_id: s for s in untrimmed_default.seats}
        self.assertAlmostEqual(by_id_default["R02_B2_S01"].eye_point.x_m, 0.60 + 0.265 + 0.265, places=6)
        self.assertAlmostEqual(by_id_default["R02_B2_S01"].stagger_offset_m, 0.265, places=6)
        self.assertEqual(by_id_default["R02_B2_S01"].bay_side, "PLAN_RIGHT")
        self.assertAlmostEqual(by_id_default["R02_B1_S01"].eye_point.x_m, -0.60 - 0.265 - 0.265, places=6)
        self.assertAlmostEqual(by_id_default["R02_B1_S01"].stagger_offset_m, -0.265, places=6)
        self.assertEqual(by_id_default["R02_B1_S01"].bay_side, "PLAN_LEFT")
        for s in untrimmed_default.seats:
            self.assertTrue(
                s.seat_bbox.max_pt.x_m <= -0.60 + 1e-9 or s.seat_bbox.min_pt.x_m >= 0.60 - 1e-9
            )

        # Opt-in stagger_trim_outer_seat=True builds 36 seats + 4 explicit OmittedSeatRecord entries
        trimmed = build_vertical_slice_fixture(
            staggered=True,
            target_c_value_m=0.060,
            num_rows=5,
            stagger_trim_outer_seat=True,
        )
        self.assertTrue(trimmed.is_geometry_valid)
        self.assertEqual(len(trimmed.seats), 36)
        self.assertAlmostEqual(trimmed.row_platforms[0].bbox.min_pt.x_m, -(0.60 + 4 * 0.53), places=6)
        self.assertAlmostEqual(trimmed.row_platforms[1].bbox.max_pt.x_m, 0.60 + 4 * 0.53, places=6)
        self.assertEqual(trimmed.capacity_summary.requested_seats, 40)
        self.assertEqual(trimmed.capacity_summary.built_seats, 36)
        self.assertEqual(trimmed.capacity_summary.omitted_seats, 4)
        self.assertEqual(dict(trimmed.capacity_summary.omission_breakdown), {"stagger_trim_outer_seat": 4})
        self.assertTrue(trimmed.capacity_summary.is_accounting_balanced)

        expected_omitted = {
            "R02_B1_S04": -2.720,
            "R02_B2_S04": 2.720,
            "R04_B1_S04": -2.720,
            "R04_B2_S04": 2.720,
        }
        self.assertEqual([o.seat_id for o in trimmed.omitted_seats], list(expected_omitted.keys()))
        for rec in trimmed.omitted_seats:
            self.assertEqual(rec.policy_flag, "stagger_trim_outer_seat")
            self.assertAlmostEqual(rec.nominal_x_center_m, expected_omitted[rec.seat_id], places=6)
        for s in trimmed.seats:
            self.assertTrue(
                s.seat_bbox.max_pt.x_m <= -0.60 + 1e-9 or s.seat_bbox.min_pt.x_m >= 0.60 - 1e-9
            )

    def test_validator_catches_seat_overlap_aisle_encroachment_duplicate_id_and_row_order(self) -> None:
        clean = build_vertical_slice_fixture(staggered=False, num_rows=3)

        # 1. Seat overlap
        s0, s1 = clean.seats[0], clean.seats[1]
        shifted_s1 = replace(s1, seat_bbox=s0.seat_bbox)
        overlap_scene = replace(clean, seats=(s0, shifted_s1) + clean.seats[2:])
        cats = {iss.category for iss in validate_scene_plan(overlap_scene)}
        self.assertIn(ValidationCategory.SEAT_OVERLAP, cats)

        # 2. Aisle encroachment (shift seat into X=0 central aisle)
        encroaching = replace(
            s0,
            seat_bbox=BoundingBox3D(Point3D(-0.20, 3.70, 0.53), Point3D(0.20, 4.20, 1.38)),
        )
        aisle_scene = replace(clean, seats=(encroaching,) + clean.seats[1:])
        self.assertIn(ValidationCategory.AISLE_ENCROACHMENT, {i.category for i in validate_scene_plan(aisle_scene)})

        # 3. Duplicate element ID
        dup_s1 = replace(s1, element_id=s0.element_id)
        dup_scene = replace(clean, seats=(s0, dup_s1) + clean.seats[2:])
        self.assertIn(ValidationCategory.DUPLICATE_ID, {i.category for i in validate_scene_plan(dup_scene)})

        # 4. Overlapping row platforms (same bay) -> ROW_ORDER_ERROR
        p0_b1 = clean.row_platforms[0]
        p1_b1 = clean.row_platforms[2]
        bad_p1 = replace(
            p1_b1,
            y_front_m=p0_b1.y_back_m - 0.10,
            bbox=BoundingBox3D(
                Point3D(-2.72, p0_b1.y_back_m - 0.10, p1_b1.floor_z_m - p1_b1.slab_thickness_m),
                Point3D(-0.60, p1_b1.y_back_m, p1_b1.floor_z_m),
            ),
        )
        row_err_scene = replace(
            clean,
            row_platforms=clean.row_platforms[:2] + (bad_p1,) + clean.row_platforms[3:],
        )
        self.assertIn(ValidationCategory.ROW_ORDER_ERROR, {i.category for i in validate_scene_plan(row_err_scene)})

        # 5. Zero-volume step -> INVALID_DIMENSION
        bad_step = replace(clean.aisles[0].steps[0], bbox=BoundingBox3D(Point3D(-0.6, 4.0, 0.5), Point3D(-0.6, 4.4, 0.6)))
        bad_aisle = replace(clean.aisles[0], steps=(bad_step,) + clean.aisles[0].steps[1:])
        self.assertIn(ValidationCategory.INVALID_DIMENSION, {i.category for i in validate_scene_plan(replace(clean, aisles=(bad_aisle,)))})

        # 6. Longitudinal gap between platforms (same bay) -> ROW_ORDER_ERROR
        gap_p1 = replace(
            p1_b1,
            y_front_m=p0_b1.y_back_m + 0.50,
            y_back_m=p1_b1.y_back_m + 0.50,
            bbox=BoundingBox3D(
                Point3D(-2.72, p0_b1.y_back_m + 0.50, p1_b1.floor_z_m - p1_b1.slab_thickness_m),
                Point3D(-0.60, p1_b1.y_back_m + 0.50, p1_b1.floor_z_m),
            ),
        )
        gap_scene = replace(clean, row_platforms=clean.row_platforms[:2] + (gap_p1,) + clean.row_platforms[3:])
        self.assertIn(ValidationCategory.ROW_ORDER_ERROR, {i.category for i in validate_scene_plan(gap_scene)})

        # 7. Overlapping stair steps -> STAIR_OVERLAP
        st0, st1 = clean.aisles[0].steps[0], clean.aisles[0].steps[1]
        dup_box_step = replace(st1, bbox=st0.bbox)
        overlap_aisle = replace(clean.aisles[0], steps=(st0, dup_box_step) + clean.aisles[0].steps[2:])
        self.assertIn(
            ValidationCategory.STAIR_OVERLAP,
            {i.category for i in validate_scene_plan(replace(clean, aisles=(overlap_aisle,)))},
        )

        # 8. Invalid head obstacle and torso obstacle boxes -> INVALID_DIMENSION
        bad_head_obs = replace(
            s0.head_obstacle,
            bbox=BoundingBox3D(Point3D(0.0, 0.0, 2.0), Point3D(0.1, 0.1, 1.0)),
        )
        bad_head_scene = replace(clean, seats=(replace(s0, head_obstacle=bad_head_obs),) + clean.seats[1:])
        head_issues = [
            i for i in validate_scene_plan(bad_head_scene)
            if i.category == ValidationCategory.INVALID_DIMENSION and i.element_id == bad_head_obs.element_id
        ]
        self.assertEqual(len(head_issues), 1)

        bad_torso_obs = replace(
            s0.head_obstacle,
            torso_bbox=BoundingBox3D(Point3D(0.0, 0.0, 1.0), Point3D(0.0, 0.2, 1.4)),
        )
        bad_torso_scene = replace(clean, seats=(replace(s0, head_obstacle=bad_torso_obs),) + clean.seats[1:])
        torso_issues = [
            i for i in validate_scene_plan(bad_torso_scene)
            if i.category == ValidationCategory.INVALID_DIMENSION and i.element_id == f"{bad_torso_obs.element_id}_TORSO"
        ]
        self.assertEqual(len(torso_issues), 1)

    def test_boundary_touching_boxes_do_not_trigger_false_overlap(self) -> None:
        clean = build_vertical_slice_fixture(staggered=False, num_rows=2)
        by_id = {s.seat_id: s for s in clean.seats}
        s1 = by_id["R01_B1_S01"]
        s2 = by_id["R01_B1_S02"]
        # Exact shared face at X = -1.130 m must not report overlap; slight penetration must report overlap
        self.assertAlmostEqual(s1.seat_bbox.min_pt.x_m, s2.seat_bbox.max_pt.x_m, places=9)
        self.assertFalse(s1.seat_bbox.overlaps(s2.seat_bbox, tol_m=clean.layout_config.abs_tol_m))
        penetrated = BoundingBox3D(
            min_pt=Point3D(s1.seat_bbox.min_pt.x_m - 0.005, s1.seat_bbox.min_pt.y_m, s1.seat_bbox.min_pt.z_m),
            max_pt=s1.seat_bbox.max_pt,
        )
        self.assertTrue(penetrated.overlaps(s2.seat_bbox, tol_m=clean.layout_config.abs_tol_m))
        # Seat adjacent to aisle shares boundary at X = -0.600 m with zero encroachment
        self.assertAlmostEqual(s1.seat_bbox.max_pt.x_m, clean.aisles[0].x_min_m, places=9)
        self.assertTrue(clean.is_geometry_valid)


class TestStairFeasibilitySeparationAndBoundaries(unittest.TestCase):
    """Verify infeasible stairs are never fabricated and geometry vs sightline errors stay distinct."""

    def test_infeasible_stairs_not_fabricated_and_flagged_as_geometry_error(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            first_row_eye_above_aps_m=0.60,
            min_aisle_riser_m=0.140,
            max_aisle_riser_m=0.180,
            min_aisle_going_m=0.280,
        )
        # Rise 0.220 falls in infeasible gap between k=1 (220mm) and k=2 (110mm)
        study = solve_zoned_profile(params, [ZoneSpec("GapZone", 4, 0.220)])
        plan = build_straight_seating_scene(study, SeatingLayoutConfig())
        self.assertFalse(plan.is_geometry_valid)
        self.assertEqual(len(plan.aisles[0].steps), 0)
        stair_errs = [i for i in plan.geometry_issues if i.category == ValidationCategory.INFEASIBLE_STAIR]
        self.assertEqual(len(stair_errs), 3)
        self.assertTrue(all(i.severity == ValidationSeverity.ERROR for i in stair_errs))

    def test_flat_floor_is_geometry_valid_while_carrying_sightline_warnings(self) -> None:
        params = SightlineParameters(
            num_rows=5,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            first_row_eye_above_aps_m=0.60,
        )
        flat_study = solve_constant_rise_profile(params, constant_rise_m=0.0)
        plan = build_straight_seating_scene(flat_study, SeatingLayoutConfig())
        # Geometry itself is valid (flat steps = 0 risers), whereas analytical sightlines fail!
        self.assertTrue(plan.is_geometry_valid)
        self.assertEqual(plan.geometry_issues, ())
        self.assertGreater(len(plan.analytical_sightline_warnings), 0)
        self.assertLess(plan.seats[8].analytical_c_prev_row_m, 0.0)

    def test_single_row_single_bay_selected_subset_and_torso_obstacles(self) -> None:
        single_study = solve_isocidomal_profile(
            SightlineParameters(num_rows=1, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0)
        )
        single_plan = build_straight_seating_scene(
            single_study,
            SeatingLayoutConfig(
                num_bays=1,
                seats_per_bay=3,
                include_torso_obstacles=True,
                selected_seat_ids=("R01_B1_S01", "R01_B1_S03"),
            ),
        )
        self.assertTrue(single_plan.is_geometry_valid)
        self.assertEqual(len(single_plan.seats), 3)
        self.assertEqual(len(single_plan.rays), 2)
        self.assertEqual([r.seat_id for r in single_plan.rays], ["R01_B1_S01", "R01_B1_S03"])
        self.assertEqual(len(single_plan.aisles[0].steps), 0)
        self.assertIsNotNone(single_plan.seats[0].head_obstacle.torso_bbox)
        self.assertEqual(single_plan.seats[0].head_obstacle.provenance, ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION)
        self.assertEqual(
            single_plan.layout_config.provenance["aisle_width_m"],
            ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        )
        self.assertGreaterEqual(len(single_plan.assumptions_disclaimer), 3)

    def test_zoned_step_transition_avoid_stair_overlap(self) -> None:
        # Transition from k=1 (rise 0.15m) to k=2 (rise 0.30m) must not overlap stair boxes
        params = SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0)
        study = solve_zoned_profile(
            params,
            [ZoneSpec("Shallow", 2, 0.15), ZoneSpec("Steeper", 2, 0.30)],
        )
        plan = build_straight_seating_scene(study, SeatingLayoutConfig())
        self.assertTrue(plan.is_geometry_valid)
        self.assertEqual(plan.geometry_issues, ())

    def test_flush_sports_mode_stage_and_single_bay_zone_tread(self) -> None:
        # Flush court / stage (stage_height_m=0.0) produces downward slab [-0.20, 0.0] and valid geometry
        sports_study = solve_isocidomal_profile(preset_scenario_a_sports_lower_tier(num_rows=5))
        sports_plan = build_straight_seating_scene(sports_study, SeatingLayoutConfig())
        self.assertTrue(sports_plan.is_geometry_valid)
        self.assertEqual(sports_plan.geometry_issues, ())
        self.assertAlmostEqual(sports_plan.stage.height_m, 0.0, places=9)
        self.assertAlmostEqual(sports_plan.stage.bbox.min_pt.z_m, -0.20, places=9)
        self.assertAlmostEqual(sports_plan.stage.bbox.max_pt.z_m, 0.0, places=9)
        self.assertAlmostEqual(sports_plan.stage.apron_center.z_m, 0.0, places=9)

        # 1-bay stage apron_center aligns with stage bbox X midpoint, and Zone 1 custom tread is honored
        zoned_params = SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0)
        zoned_study = solve_zoned_profile(
            zoned_params,
            [
                ZoneSpec("CustomFront", 2, 0.16, row_tread_m=1.00),
                ZoneSpec("Rear", 2, 0.30, row_tread_m=0.90),
            ],
        )
        one_bay_plan = build_straight_seating_scene(
            zoned_study,
            SeatingLayoutConfig(num_bays=1, seats_per_bay=3, aisle_width_m=1.20),
        )
        self.assertTrue(one_bay_plan.is_geometry_valid)
        stage_mid_x = (one_bay_plan.stage.bbox.min_pt.x_m + one_bay_plan.stage.bbox.max_pt.x_m) / 2.0
        self.assertAlmostEqual(one_bay_plan.stage.apron_center.x_m, stage_mid_x, places=9)
        r1_plat = one_bay_plan.row_platforms[0]
        self.assertAlmostEqual(r1_plat.y_back_m - r1_plat.y_front_m, 1.00, places=9)

    def test_invalid_layout_config_raises_value_error(self) -> None:
        study = solve_isocidomal_profile(
            SightlineParameters(num_rows=3, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0)
        )
        for bad_cfg in [
            SeatingLayoutConfig(seats_per_bay=0),
            SeatingLayoutConfig(seats_per_bay=True),  # type: ignore[arg-type]
            SeatingLayoutConfig(num_bays=3),
            SeatingLayoutConfig(num_bays=True),  # type: ignore[arg-type]
            SeatingLayoutConfig(aisle_width_m=float("nan")),
            SeatingLayoutConfig(aisle_width_m=float("inf")),
            SeatingLayoutConfig(stage_depth_m=float("-inf")),
            SeatingLayoutConfig(abs_tol_m=0.0),
            SeatingLayoutConfig(seat_depth_m=0.90, seat_rear_clearance_m=0.05),  # > 0.90 tread
            SeatingLayoutConfig(eye_offset_from_row_back_m=0.90),  # >= 0.90 tread
            SeatingLayoutConfig(seat_height_m=0.40, seat_pan_height_m=0.45),
            SeatingLayoutConfig(selected_seat_ids=("NON_EXISTENT_SEAT",)),
        ]:
            with self.assertRaises(ValueError):
                build_straight_seating_scene(study, bad_cfg)

    def test_capacity_accounting_aligned_mismatch_and_immutability(self) -> None:
        # Aligned rows with stagger_trim_outer_seat=True must still retain all 40 seats (0 omitted)
        aligned_with_trim_flag = build_vertical_slice_fixture(
            staggered=False,
            num_rows=5,
            stagger_trim_outer_seat=True,
        )
        self.assertEqual(aligned_with_trim_flag.capacity_summary.requested_seats, 40)
        self.assertEqual(aligned_with_trim_flag.capacity_summary.built_seats, 40)
        self.assertEqual(aligned_with_trim_flag.capacity_summary.omitted_seats, 0)
        self.assertEqual(aligned_with_trim_flag.omitted_seats, ())

        # Unbalanced or mismatched CapacitySummary triggers CAPACITY_MISMATCH
        trimmed = build_vertical_slice_fixture(staggered=True, num_rows=5, stagger_trim_outer_seat=True)
        bad_summary = CapacitySummary(requested_seats=40, built_seats=36, omitted_seats=3, omission_breakdown={"stagger_trim_outer_seat": 4})
        self.assertFalse(bad_summary.is_accounting_balanced)
        self.assertIn(
            ValidationCategory.CAPACITY_MISMATCH,
            {i.category for i in validate_scene_plan(replace(trimmed, capacity_summary=bad_summary))},
        )

        # Colliding seat_id between built seats and omitted_seats triggers CAPACITY_MISMATCH
        colliding_rec = OmittedSeatRecord(
            seat_id=trimmed.seats[0].seat_id,
            row_number=1,
            bay_index=1,
            bay_side="PLAN_LEFT",
            seat_index_in_bay=1,
            reason="Synthetic collision",
            policy_flag="stagger_trim_outer_seat",
            nominal_x_center_m=-0.865,
        )
        colliding_scene = replace(
            trimmed,
            omitted_seats=(colliding_rec,) + trimmed.omitted_seats[1:],
        )
        self.assertIn(
            ValidationCategory.CAPACITY_MISMATCH,
            {i.category for i in validate_scene_plan(colliding_scene)},
        )

        # Immutable mappings on CapacitySummary and OmittedSeatRecord
        with self.assertRaises(TypeError):
            trimmed.capacity_summary.omission_breakdown["stagger_trim_outer_seat"] = 99  # type: ignore[index]
        with self.assertRaises(TypeError):
            trimmed.omitted_seats[0].metadata["row"] = 99  # type: ignore[index]


class TestStage21cAuditHardeningRegressions(unittest.TestCase):
    """Comprehensive Stage 2.1c invariant and failure-detection tests."""

    def test_1_stair_platform_non_overlap_and_overlap_detection(self) -> None:
        scenes = [
            build_vertical_slice_fixture(staggered=False, num_rows=5),
            build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5, stagger_trim_outer_seat=False),
            build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5, stagger_trim_outer_seat=True),
            build_straight_seating_scene(
                solve_zoned_profile(
                    SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.9, stage_height_m=1.0),
                    [ZoneSpec("Shallow", 2, 0.15), ZoneSpec("Steeper", 2, 0.30)],
                ),
                SeatingLayoutConfig(num_bays=1, seats_per_bay=3, aisle_width_m=1.20),
            ),
        ]
        for sc in scenes:
            self.assertTrue(sc.is_geometry_valid)
            tol = sc.layout_config.abs_tol_m
            for st in sc.aisles[0].steps:
                for plat in sc.row_platforms:
                    self.assertFalse(st.bbox.overlaps(plat.bbox, tol_m=tol))

        # Exact face contact on X = -0.600 and +0.600 for 2-bay slice
        aligned = scenes[0]
        step0 = aligned.aisles[0].steps[0]
        self.assertAlmostEqual(step0.bbox.min_pt.x_m, aligned.row_platforms[0].bbox.max_pt.x_m, places=9)
        self.assertAlmostEqual(step0.bbox.max_pt.x_m, aligned.row_platforms[1].bbox.min_pt.x_m, places=9)

        # Synthetic terminal step (step index 1 -> R02_STEP_02) encroaching into ROW_02_B1_PLATFORM emits STAIR_PLATFORM_OVERLAP
        step_r2_top = aligned.aisles[0].steps[1]
        bad_step = replace(
            step_r2_top,
            bbox=BoundingBox3D(
                Point3D(-0.80, step_r2_top.bbox.min_pt.y_m, step_r2_top.bbox.min_pt.z_m),
                step_r2_top.bbox.max_pt,
            ),
        )
        bad_aisle = replace(aligned.aisles[0], steps=(aligned.aisles[0].steps[0], bad_step) + aligned.aisles[0].steps[2:])
        self.assertIn(
            ValidationCategory.STAIR_PLATFORM_OVERLAP,
            {i.category for i in validate_scene_plan(replace(aligned, aisles=(bad_aisle,)))},
        )

    def test_2_capacity_tampering_duplicate_seat_id_and_invalid_omissions(self) -> None:
        trimmed = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=5, stagger_trim_outer_seat=True)
        aligned = build_vertical_slice_fixture(staggered=False, num_rows=3)

        # Fake omission breakdown policy key (same sum=4, wrong key)
        fake_breakdown = CapacitySummary(40, 36, 4, {"fabricated_policy": 4})
        self.assertIn(
            ValidationCategory.CAPACITY_MISMATCH,
            {i.category for i in validate_scene_plan(replace(trimmed, capacity_summary=fake_breakdown))},
        )

        # Bool or negative integers rejected in CapacitySummary.is_accounting_balanced
        self.assertFalse(CapacitySummary(True, True, False).is_accounting_balanced)  # type: ignore[arg-type]
        self.assertFalse(CapacitySummary(40, 41, -1).is_accounting_balanced)

        # Duplicate built seat_id with distinct element_id caught as DUPLICATE_ID and CAPACITY_MISMATCH
        s0, s1 = aligned.seats[0], aligned.seats[1]
        dup_seat_scene = replace(aligned, seats=(s0, replace(s1, seat_id=s0.seat_id)) + aligned.seats[2:])
        cats = {i.category for i in validate_scene_plan(dup_seat_scene)}
        self.assertIn(ValidationCategory.DUPLICATE_ID, cats)
        self.assertIn(ValidationCategory.CAPACITY_MISMATCH, cats)

        # Corrupt OmittedSeatRecord fields (empty reason/policy, NaN nominal X, invalid bay/row)
        for bad_rec in [
            replace(trimmed.omitted_seats[0], reason=""),
            replace(trimmed.omitted_seats[0], policy_flag=" "),
            replace(trimmed.omitted_seats[0], nominal_x_center_m=float("nan")),
            replace(trimmed.omitted_seats[0], bay_side="LEFT"),
            replace(trimmed.omitted_seats[0], row_number=99),
            replace(trimmed.omitted_seats[0], bay_index=3),
        ]:
            tampered = replace(trimmed, omitted_seats=(bad_rec,) + trimmed.omitted_seats[1:])
            self.assertIn(ValidationCategory.CAPACITY_MISMATCH, {i.category for i in validate_scene_plan(tampered)})

    def test_3_seat_platform_containment_and_floor_contact(self) -> None:
        clean = build_vertical_slice_fixture(staggered=True, num_rows=4, stagger_trim_outer_seat=False)
        self.assertTrue(clean.is_geometry_valid)
        plat_map = {(p.row_number, p.bay_index): p for p in clean.row_platforms}
        tol = clean.layout_config.abs_tol_m
        for s in clean.seats:
            p = plat_map[(s.row_number, s.bay_index)]
            self.assertGreaterEqual(s.seat_bbox.min_pt.x_m, p.bbox.min_pt.x_m - tol)
            self.assertLessEqual(s.seat_bbox.max_pt.x_m, p.bbox.max_pt.x_m + tol)
            self.assertGreaterEqual(s.seat_bbox.min_pt.y_m, p.y_front_m - tol)
            self.assertLessEqual(s.seat_bbox.max_pt.y_m, p.y_back_m + tol)
            self.assertAlmostEqual(s.seat_bbox.min_pt.z_m, p.floor_z_m, places=9)

        s0 = clean.seats[0]
        # Overhanging in X, overhanging in Y, and floating in Z must all fail containment
        variants = [
            replace(s0, seat_bbox=BoundingBox3D(Point3D(-3.50, s0.seat_bbox.min_pt.y_m, s0.seat_bbox.min_pt.z_m), s0.seat_bbox.max_pt)),
            replace(s0, seat_bbox=BoundingBox3D(s0.seat_bbox.min_pt, Point3D(s0.seat_bbox.max_pt.x_m, s0.seat_bbox.max_pt.y_m + 0.25, s0.seat_bbox.max_pt.z_m))),
            replace(s0, seat_bbox=BoundingBox3D(Point3D(s0.seat_bbox.min_pt.x_m, s0.seat_bbox.min_pt.y_m, s0.seat_bbox.min_pt.z_m + 0.05), Point3D(s0.seat_bbox.max_pt.x_m, s0.seat_bbox.max_pt.y_m, s0.seat_bbox.max_pt.z_m + 0.05))),
        ]
        for bad_s0 in variants:
            issues = validate_scene_plan(replace(clean, seats=(bad_s0,) + clean.seats[1:]))
            self.assertIn(ValidationCategory.PLATFORM_CONTAINMENT_ERROR, {i.category for i in issues})

    def test_4_referential_integrity_completeness_2d_aisle_and_finite_points(self) -> None:
        clean = build_vertical_slice_fixture(staggered=False, num_rows=3)

        # Dangling ray references
        bad_ray = replace(clean.rays[0], seat_id="MISSING_SEAT", focal_point_id="MISSING_FOCAL")
        self.assertIn(
            ValidationCategory.REFERENCE_INTEGRITY_ERROR,
            {i.category for i in validate_scene_plan(replace(clean, rays=(bad_ray,) + clean.rays[1:]))},
        )

        # Missing last row platform
        self.assertIn(
            ValidationCategory.REFERENCE_INTEGRITY_ERROR,
            {i.category for i in validate_scene_plan(replace(clean, row_platforms=clean.row_platforms[:-1]))},
        )

        # Mismatched HeadObstacle seat_id & Step aisle_id
        s0 = clean.seats[0]
        bad_head_ref = replace(s0, head_obstacle=replace(s0.head_obstacle, seat_id="OTHER_SEAT"))
        self.assertIn(
            ValidationCategory.REFERENCE_INTEGRITY_ERROR,
            {i.category for i in validate_scene_plan(replace(clean, seats=(bad_head_ref,) + clean.seats[1:]))},
        )
        bad_step_ref = replace(clean.aisles[0].steps[0], aisle_id="WRONG_AISLE")
        self.assertIn(
            ValidationCategory.REFERENCE_INTEGRITY_ERROR,
            {i.category for i in validate_scene_plan(replace(clean, aisles=(replace(clean.aisles[0], steps=(bad_step_ref,) + clean.aisles[0].steps[1:]),)))},
        )

        # Platform scalar/bbox mismatch & invalid aisle width
        bad_plat = replace(clean.row_platforms[0], floor_z_m=clean.row_platforms[0].floor_z_m + 0.25)
        self.assertIn(
            ValidationCategory.INVALID_DIMENSION,
            {i.category for i in validate_scene_plan(replace(clean, row_platforms=(bad_plat,) + clean.row_platforms[1:]))},
        )
        bad_aisle_w = replace(clean.aisles[0], width_m=9.99)
        self.assertIn(
            ValidationCategory.INVALID_DIMENSION,
            {i.category for i in validate_scene_plan(replace(clean, aisles=(bad_aisle_w,)))},
        )

        # Non-finite focal point coordinate caught
        bad_fp = replace(clean.focal_points[0], point=Point3D(float("nan"), 0.0, 1.05))
        self.assertIn(
            ValidationCategory.INVALID_DIMENSION,
            {i.category for i in validate_scene_plan(replace(clean, focal_points=(bad_fp,)))},
        )

        # Seat shifted in X inside [-0.6, +0.6] but strictly outside aisle [y_start, y_end] does NOT trigger AISLE_ENCROACHMENT
        outside_y_seat = replace(
            s0,
            seat_bbox=BoundingBox3D(Point3D(-0.20, 0.50, 0.53), Point3D(0.20, 1.00, 1.38)),
        )
        cats_outside_y = {i.category for i in validate_scene_plan(replace(clean, seats=(outside_y_seat,) + clean.seats[1:]))}
        self.assertNotIn(ValidationCategory.AISLE_ENCROACHMENT, cats_outside_y)
        self.assertIn(ValidationCategory.PLATFORM_CONTAINMENT_ERROR, cats_outside_y)

    def test_5_zoned_stair_going_clamp_violation_flagged(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=4.0,
            row_tread_m=0.90,
            stage_height_m=1.0,
            min_aisle_riser_m=0.10,
            max_aisle_riser_m=0.18,
            min_aisle_going_m=0.28,
        )
        # Zone 1 tread=0.85m (k=1) followed by Zone 2 rise=0.45m (k=3, going=0.30m) clamps Row 2 step going to 0.25m (< 0.28m)
        study = solve_zoned_profile(
            params,
            [ZoneSpec("Z1", 2, 0.16, row_tread_m=0.85), ZoneSpec("Z2", 2, 0.45, row_tread_m=0.90)],
        )
        plan = build_straight_seating_scene(study, SeatingLayoutConfig())
        self.assertFalse(plan.is_geometry_valid)
        going_errs = [
            i for i in plan.geometry_issues
            if i.category == ValidationCategory.INFEASIBLE_STAIR and i.element_id == "AISLE_01_R02_STEP_01"
        ]
        self.assertEqual(len(going_errs), 1)

    def test_6_one_bay_staggered_and_one_seat_per_bay_staggered(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=4.0,
            row_tread_m=0.9,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.05,
            first_row_eye_above_aps_m=0.60,
            target_c_value_m=0.060,
            staggered=True,
        )
        study = solve_isocidomal_profile(params)

        # 1-bay x 3 seats/bay, default staggered untrimmed -> 12/12 seats on PLAN_RIGHT platforms
        one_bay_untrimmed = build_straight_seating_scene(
            study,
            SeatingLayoutConfig(num_bays=1, seats_per_bay=3, aisle_width_m=1.20),
        )
        self.assertTrue(one_bay_untrimmed.is_geometry_valid)
        self.assertEqual(len(one_bay_untrimmed.row_platforms), 4)
        self.assertTrue(all(p.bay_side == "PLAN_RIGHT" for p in one_bay_untrimmed.row_platforms))
        self.assertEqual(one_bay_untrimmed.capacity_summary.requested_seats, 12)
        self.assertEqual(one_bay_untrimmed.capacity_summary.built_seats, 12)
        self.assertEqual(one_bay_untrimmed.capacity_summary.omitted_seats, 0)
        self.assertAlmostEqual(one_bay_untrimmed.row_platforms[0].bbox.min_pt.x_m, 0.0, places=9)
        self.assertAlmostEqual(one_bay_untrimmed.row_platforms[0].bbox.max_pt.x_m, 3 * 0.53 + 0.265, places=6)

        # 1-bay x 3 seats/bay, opt-in trimmed -> 10 built + 2 omitted (R02_B1_S03, R04_B1_S03)
        one_bay_trimmed = build_straight_seating_scene(
            study,
            SeatingLayoutConfig(num_bays=1, seats_per_bay=3, aisle_width_m=1.20, stagger_trim_outer_seat=True),
        )
        self.assertTrue(one_bay_trimmed.is_geometry_valid)
        self.assertEqual(one_bay_trimmed.capacity_summary.built_seats, 10)
        self.assertEqual(one_bay_trimmed.capacity_summary.omitted_seats, 2)
        self.assertEqual([o.seat_id for o in one_bay_trimmed.omitted_seats], ["R02_B1_S03", "R04_B1_S03"])

        # 1-seat-per-bay staggered even with stagger_trim_outer_seat=True must never trim to 0 seats
        one_seat_bay = build_straight_seating_scene(
            study,
            SeatingLayoutConfig(num_bays=2, seats_per_bay=1, aisle_width_m=1.20, stagger_trim_outer_seat=True),
        )
        self.assertTrue(one_seat_bay.is_geometry_valid)
        self.assertEqual(one_seat_bay.capacity_summary.requested_seats, 8)
        self.assertEqual(one_seat_bay.capacity_summary.built_seats, 8)
        self.assertEqual(one_seat_bay.capacity_summary.omitted_seats, 0)
        self.assertAlmostEqual(one_seat_bay.row_platforms[1].bbox.max_pt.x_m, 0.60 + 0.53 + 0.265, places=6)

    def test_7_aisle_row1_landing_grounded_steps_continuity_and_one_bay_focal(self) -> None:
        # 1. Isocidomal 5-row slice: Row 1 landing present, steps grounded to prev_z - slab_thickness, 0 gaps across [y_start, y_end]
        aligned = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=5)
        self.assertTrue(aligned.is_geometry_valid)
        aisle = aligned.aisles[0]
        self.assertEqual(len(aisle.landings), 1)
        r1_land = aisle.landings[0]
        self.assertEqual(r1_land.element_id, "AISLE_01_R01_LANDING")
        self.assertAlmostEqual(r1_land.bbox.min_pt.y_m, aisle.y_start_m, places=9)
        self.assertAlmostEqual(r1_land.bbox.max_pt.z_m, aligned.row_platforms[0].floor_z_m, places=9)
        for plat in aligned.row_platforms:
            self.assertFalse(r1_land.bbox.overlaps(plat.bbox, tol_m=aligned.layout_config.abs_tol_m))

        # Grounded solid step depth: min_z == prev_row_floor_z - slab_thickness_m
        plat_z_by_row = {p.row_number: p.floor_z_m for p in aligned.row_platforms}
        slab_t = aligned.layout_config.platform_slab_thickness_m
        for st in aisle.steps:
            self.assertAlmostEqual(st.bbox.min_pt.z_m, plat_z_by_row[st.row_number - 1] - slab_t, places=9)

        # Zero longitudinal gaps from aisle.y_start_m to aisle.y_end_m
        spans = sorted((e.bbox.min_pt.y_m, e.bbox.max_pt.y_m) for e in (*aisle.landings, *aisle.steps))
        cursor = aisle.y_start_m
        for y0, y1 in spans:
            self.assertAlmostEqual(y0, cursor, places=9)
            cursor = y1
        self.assertAlmostEqual(cursor, aisle.y_end_m, places=9)

        # 2. Zoned stepped layout (k=1 -> k=2) & flat layout maintain 100% continuous aisle coverage
        zoned_study = solve_zoned_profile(
            SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.90, stage_height_m=1.0),
            [ZoneSpec("Z1", 2, 0.15), ZoneSpec("Z2", 2, 0.30)],
        )
        zoned_plan = build_straight_seating_scene(zoned_study, SeatingLayoutConfig(num_bays=1, seats_per_bay=3))
        self.assertTrue(zoned_plan.is_geometry_valid)
        z_aisle = zoned_plan.aisles[0]
        z_spans = sorted((e.bbox.min_pt.y_m, e.bbox.max_pt.y_m) for e in (*z_aisle.landings, *z_aisle.steps))
        z_cur = z_aisle.y_start_m
        for y0, y1 in z_spans:
            self.assertAlmostEqual(y0, z_cur, places=9)
            z_cur = y1
        self.assertAlmostEqual(z_cur, z_aisle.y_end_m, places=9)

        # 3. 1-bay focal point X aligns with stage apron_center.x_m
        self.assertAlmostEqual(zoned_plan.focal_points[0].point.x_m, zoned_plan.stage.apron_center.x_m, places=9)
        self.assertAlmostEqual(
            zoned_plan.focal_points[0].point.x_m,
            0.5 * (zoned_plan.stage.bbox.min_pt.x_m + zoned_plan.stage.bbox.max_pt.x_m),
            places=9,
        )

        # Flat floor (0 steps) has 4 continuous aisle landings spanning full depth
        flat_plan = build_straight_seating_scene(
            solve_constant_rise_profile(SightlineParameters(num_rows=4, first_row_distance_m=4.0, row_tread_m=0.90, stage_height_m=1.0), 0.0),
            SeatingLayoutConfig(),
        )
        self.assertTrue(flat_plan.is_geometry_valid)
        self.assertEqual(len(flat_plan.aisles[0].landings), 4)
        self.assertEqual(len(flat_plan.aisles[0].steps), 0)

        # Missing landing creates INFEASIBLE_STAIR continuity gap when removed manually
        no_land_aisle = replace(aisle, landings=())
        gap_issues = validate_scene_plan(replace(aligned, aisles=(no_land_aisle,)))
        self.assertIn(ValidationCategory.INFEASIBLE_STAIR, {i.category for i in gap_issues})


if __name__ == "__main__":
    unittest.main()
