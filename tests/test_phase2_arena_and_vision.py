"""Independent validation benchmarks for Phase 2: Full Arena Bowls, Human Vision & Regulatory Register."""

import math
import unittest

from sightline import (
    ArenaBowlConfig,
    ArenaTopology,
    BowlTierConfig,
    FocalPriority,
    FocusTargetSpec,
    HumanVisionConfig,
    Point3D,
    RayCastConfig,
    SourceAuthorityClass,
    StandingScenarioConfig,
    audit_arena_against_register,
    build_arena_bowl_scene,
    build_basketball_focus_targets,
    build_concert_focus_targets,
    compute_apparent_horizontal_extent_deg,
    default_center_stage_bowl_config,
    default_full_basketball_bowl_config,
    default_u_shaped_concert_bowl_config,
    evaluate_arena_human_vision,
    evaluate_scene_visibility_3d,
    evaluate_seat_target_metrics,
    evaluate_standing_crowd_visibility,
    validate_arena_bowl_scene,
)


class TestFullArenaBowls(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bball_cfg = default_full_basketball_bowl_config()
        cls.bball_scene = build_arena_bowl_scene(cls.bball_cfg)
        cls.concert_cfg = default_u_shaped_concert_bowl_config()
        cls.concert_scene = build_arena_bowl_scene(cls.concert_cfg)

    def test_full_360_basketball_row_continuity_and_fiba_court(self) -> None:
        sc = self.bball_scene
        self.assertEqual(sc.layout_topology, "full_360_bowl")
        self.assertTrue(sc.is_geometry_valid, msg=f"Basketball bowl invalid: {sc.geometry_issues}")
        # FIBA 28 x 15 m court + >= 2 m clear perimeter (32 x 19 m total min court floor)
        self.assertAlmostEqual(sc.stage.width_m, 28.0, places=3)
        self.assertAlmostEqual(sc.stage.depth_m, 15.0, places=3)
        min_r1_x = min(abs(s.seat_center.x_m) for s in sc.seats if "ENDLINE" in str(s.metadata.get("zone", "")))
        min_r1_y = min(abs(s.seat_center.y_m) for s in sc.seats if "SIDELINE" in str(s.metadata.get("zone", "")))
        self.assertGreaterEqual(min_r1_x, 16.0, msg="Endline seats infringe FIBA 2 m boundary (16.0 m half-length).")
        self.assertGreaterEqual(min_r1_y, 9.5, msg="Sideline seats infringe FIBA 2 m boundary (9.5 m half-width).")

        zones = {str(s.metadata.get("zone", "")) for s in sc.seats}
        for z in (
            "SIDELINE_NORTH", "SIDELINE_SOUTH", "ENDLINE_EAST", "ENDLINE_WEST",
            "CORNER_NE", "CORNER_NW", "CORNER_SE", "CORNER_SW",
        ):
            self.assertIn(z, zones, msg=f"Missing 360-degree zone {z}")

        # Verify 2 tiers, radial aisles, vomitories, overhang, & wheelchair bays built
        self.assertGreater(len(sc.aisles), 8)
        self.assertGreaterEqual(len(sc.vomitories), 1)
        self.assertGreaterEqual(len(sc.overhang_soffits), 1)
        self.assertGreaterEqual(len(sc.wheelchair_bays), 1)
        self.assertEqual(sc.capacity_summary.requested_seats, sc.capacity_summary.built_seats + sc.capacity_summary.omitted_seats)

    def test_u_shaped_end_stage_concert_zero_seats_behind_stage_and_side_limits(self) -> None:
        sc = self.concert_scene
        self.assertEqual(sc.layout_topology, "u_shaped_end_stage")
        self.assertTrue(sc.is_geometry_valid, msg=f"Concert bowl invalid: {sc.geometry_issues}")
        zones = {str(s.metadata.get("zone", "")) for s in sc.seats}
        self.assertEqual(zones, {"FRONT_EAST", "WING_NORTH", "WING_SOUTH", "CORNER_NE", "CORNER_SE"})
        # Strictly zero seats behind end-stage apron/back
        stage_front_x = self.concert_cfg.stage_front_x_m or -8.0
        for s in sc.seats:
            self.assertGreaterEqual(s.seat_center.x_m, stage_front_x)
        # Side wings remain outside stage side boundary (+/-10.0 m)
        wing_ys = [abs(s.seat_center.y_m) for s in sc.seats if "WING" in str(s.metadata.get("zone", ""))]
        self.assertTrue(all(y >= 10.5 for y in wing_ys))

    def test_center_stage_in_the_round_topology(self) -> None:
        cfg = default_center_stage_bowl_config()
        sc = build_arena_bowl_scene(cfg)
        self.assertEqual(sc.layout_topology, "center_stage_360")
        self.assertTrue(sc.is_geometry_valid, msg=f"Center stage invalid: {sc.geometry_issues}")
        zones = {str(s.metadata.get("zone", "")) for s in sc.seats}
        self.assertGreaterEqual(len(zones), 8)

    def test_seat_overlap_and_spacing_validator_catches_overlap(self) -> None:
        # Force overlap check via tight identical-coordinate validation check
        from dataclasses import replace
        s0 = self.bball_scene.seats[0]
        s1 = replace(self.bball_scene.seats[1], row_number=s0.row_number, tier_id=s0.tier_id, seat_center=s0.seat_center, seat_bbox=s0.seat_bbox, seat_oriented_box=s0.seat_oriented_box)
        corrupted = replace(self.bball_scene, seats=(s0, s1) + self.bball_scene.seats[2:])
        issues = validate_arena_bowl_scene(corrupted, self.bball_cfg)
        self.assertTrue(any("overlap" in i.message.lower() for i in issues))

    def test_wheelchair_viewing_positions_and_regulatory_register(self) -> None:
        stand = evaluate_standing_crowd_visibility(self.bball_scene, StandingScenarioConfig(standing_eye_delta_m=0.58))
        self.assertTrue(stand.wheelchair_clear_under_standing)
        targets_b, corners_b = build_basketball_focus_targets()
        vis_rep = evaluate_scene_visibility_3d(self.bball_scene, accel_mode="auto")
        hv = evaluate_arena_human_vision(self.bball_scene, targets_b, corners_b, visibility_report=vis_rep)
        reg_b = audit_arena_against_register(self.bball_scene, hv, event_type="basketball")
        reg_c = audit_arena_against_register(self.concert_scene, event_type="concert")

        # Verify BS EN 13200-1 sports applicability vs Concert & Egyptian Law non-certification guard
        ch_sw_b = [c for c in reg_b.checks if c.check_id == "CHK_SEAT_WIDTH"][0]
        ch_sw_c = [c for c in reg_c.checks if c.check_id == "CHK_SEAT_WIDTH"][0]
        ch_eg = [c for c in reg_b.checks if c.check_id == "CHK_EGYPT_AHJ_STATUS"][0]
        self.assertTrue(ch_sw_b.applicable)
        self.assertFalse(ch_sw_c.applicable)
        self.assertEqual(ch_eg.authority_class, SourceAuthorityClass.BINDING_LEGAL_REQUIREMENT)
        self.assertIsNone(ch_eg.passed)  # Never falsely certifies Egyptian statutory compliance


class TestHumanVisionAndManualBenchmarks(unittest.TestCase):
    def test_manual_first_row_floor_target_vertical_angle(self) -> None:
        # Exact closed-form benchmark: eye at (0, 10, 1.12) looking at floor point (0, 0, 0.05)
        eye = Point3D(0.0, 10.0, 1.12)
        tgt = FocusTargetSpec("T_LOW", "Floor", Point3D(0.0, 0.0, 0.05), "GAMEPLAY_LOW", "Manual benchmark")
        tm = evaluate_seat_target_metrics(eye, (0.0, -1.0), tgt, HumanVisionConfig())
        expected_deg = math.degrees(math.atan2(0.05 - 1.12, 10.0))  # -6.107257 deg
        self.assertAlmostEqual(tm.vertical_angle_deg, expected_deg, places=6)
        self.assertAlmostEqual(tm.horizontal_yaw_deg, 0.0, places=6)
        self.assertAlmostEqual(tm.distance_3d_m, math.hypot(10.0, -1.07), places=6)

    def test_manual_first_row_elevated_target_basket_ring_and_performer(self) -> None:
        # FIBA Ring (+3.05 m) from courtside eye at (12.425, 9.5, 1.12) -> d=9.5 m, dz=+1.93 m
        eye_b = Point3D(12.425, 9.5, 1.12)
        ring = FocusTargetSpec("FOCAL_BASKET_EAST", "Ring", Point3D(12.425, 0.0, 3.05), "ELEVATED_TARGET", "FIBA 3.05 m")
        tm_b = evaluate_seat_target_metrics(eye_b, (0.0, -1.0), ring, HumanVisionConfig())
        expected_up = math.degrees(math.atan2(3.05 - 1.12, 9.5))  # +11.4841 deg
        self.assertAlmostEqual(tm_b.vertical_angle_deg, expected_up, places=6)
        self.assertFalse(tm_b.exceeds_eye_rotation_up)

        # Very close low front-row concert seat looking up steeply at high rig (+6.70 m at d=4.5 m)
        eye_c = Point3D(-3.5, 0.0, 1.12)
        rig = FocusTargetSpec("RIG", "High Rig", Point3D(-8.0, 0.0, 6.70), "ELEVATED_TARGET", "Test")
        tm_c = evaluate_seat_target_metrics(eye_c, (-1.0, 0.0), rig, HumanVisionConfig())
        exp_c = math.degrees(math.atan2(6.70 - 1.12, 4.5))  # +51.11 deg > +25 eye rot & > +30 QSC
        self.assertAlmostEqual(tm_c.vertical_angle_deg, exp_c, places=5)
        self.assertTrue(tm_c.exceeds_eye_rotation_up)
        self.assertTrue(tm_c.exceeds_qsc_guidance)
        self.assertAlmostEqual(tm_c.required_head_tilt_up_deg, exp_c - 15.0, places=5)

    def test_eye_height_never_double_adds_seat_height(self) -> None:
        cfg = default_full_basketball_bowl_config(rows_tier1=3, rows_tier2=0)
        sc = build_arena_bowl_scene(cfg)
        for s in sc.seats:
            floor_z = float(s.metadata["finished_floor_z_m"])
            expected_eye_z = floor_z + 1.12
            self.assertAlmostEqual(s.eye_point.z_m, expected_eye_z, places=4)
            # Ensure seat_pan_height (0.45) was NOT added onto eye_z
            self.assertNotAlmostEqual(s.eye_point.z_m, floor_z + 1.12 + 0.45, places=2)

    def test_near_side_far_side_and_front_mid_rear_neufert_cones(self) -> None:
        cfg = default_u_shaped_concert_bowl_config(rows_tier1=5, rows_tier2=3)
        sc = build_arena_bowl_scene(cfg)
        targets_c, corners_c = build_concert_focus_targets()
        hv = evaluate_arena_human_vision(sc, targets_c, corners_c, scenario_name="Concert Test")

        # Apparent horizontal extent across 20x12 stage is NOT the 82/180 deg bowl sweep!
        front_east_r1 = [s for s in hv.seat_results if s.zone == "FRONT_EAST" and s.row_number == 1 and s.tier_id == "TIER_01"][0]
        rear_t2 = [s for s in hv.seat_results if s.zone == "FRONT_EAST" and s.tier_id == "TIER_02" and s.row_number == 3][0]
        self.assertLess(rear_t2.apparent_horizontal_extent_deg, front_east_r1.apparent_horizontal_extent_deg)

        # Manual check of apparent horizontal extent formula from (20, 0) to +/-10 at x=-8..-20:
        # Nearest front edge (-8, +-10) is closer (dx=28, dy=+-10 -> +/-19.65 deg -> 39.3 deg spread)
        ext = compute_apparent_horizontal_extent_deg((20.0, 0.0), corners_c)
        expected_spread = 2.0 * math.degrees(math.atan2(10.0, 28.0))
        self.assertAlmostEqual(ext, expected_spread, places=4)

        # Near-side vs far-side distances on basketball court differ cleanly
        b_cfg = default_full_basketball_bowl_config(rows_tier1=4, rows_tier2=0)
        b_sc = build_arena_bowl_scene(b_cfg)
        t_b, c_b = build_basketball_focus_targets()
        hv_b = evaluate_arena_human_vision(b_sc, t_b, c_b)
        north_r1 = min(
            [s for s in hv_b.seat_results if s.zone == "SIDELINE_NORTH" and s.row_number == 1],
            key=lambda s: abs(s.seat_position.x_m),
        )
        d_near = north_r1.get_target("FOCAL_SIDELINE_NORTH").horizontal_distance_m
        d_far = north_r1.get_target("FOCAL_SIDELINE_SOUTH").horizontal_distance_m
        self.assertGreater(d_far, d_near + 12.0)

    def test_corner_seat_horizontal_angles_and_max_up_down_angles(self) -> None:
        cfg = default_full_basketball_bowl_config()
        sc = build_arena_bowl_scene(cfg)
        t_b, c_b = build_basketball_focus_targets()
        hv = evaluate_arena_human_vision(sc, t_b, c_b)
        corner_seats = [s for s in hv.seat_results if "CORNER_" in s.zone]
        self.assertGreater(len(corner_seats), 20)
        self.assertTrue(all(0.0 < s.apparent_horizontal_extent_deg < 130.0 for s in corner_seats))
        self.assertGreater(hv.summary_stats["max_downward_angle_deg"], 15.0)
        self.assertGreater(hv.summary_stats["max_upward_angle_deg"], 5.0)
        self.assertGreater(len(hv.first_row_validation.representative_seats), 0)
        self.assertIsNotNone(hv.first_row_validation.worst_upward_seat_id)
        # Courtside Row 1 looking up at 12 m high-ball / 28 m full court genuinely triggers Row-1 comfort flags
        self.assertFalse(hv.first_row_validation.all_representative_approved)
        self.assertGreaterEqual(len(hv.first_row_validation.modification_recommendations), 1)

    def test_head_obstruction_and_c_value_separation_on_deliberate_failure(self) -> None:
        # Build flat/shallow constant rise (rise = 0.08 m, C << 0.06 m) -> valid geometry, FAILS 3D sightlines!
        bad_cfg = ArenaBowlConfig(
            plan_id="bad_low_c_360",
            topology=ArenaTopology.FULL_360_BASKETBALL,
            tiers=(
                BowlTierConfig(
                    tier_id="TIER_01",
                    tier_index=1,
                    num_rows=5,
                    row_tread_m=0.92,
                    first_row_floor_z_m=0.0,
                    constant_rise_m=0.11,  # Valid aisle step (k=1 of 110 mm) but terribly low C!
                    staggered=False,
                    head_top_offset_m=0.13,
                ),
            ),
            wheelchair_bays_count=0,
        )
        bad_scene = build_arena_bowl_scene(bad_cfg)
        self.assertTrue(bad_scene.is_geometry_valid)  # Geometry generation itself is clean
        vis = evaluate_scene_visibility_3d(bad_scene, config=RayCastConfig(include_torsos=False), accel_mode="auto")
        # Must NOT treat valid geometry as passing sightlines!
        self.assertGreater(vis.obstructed_primary_count, 50)
        self.assertIn("HEAD", vis.blocker_breakdown)
        t_b, c_b = build_basketball_focus_targets()
        hv = evaluate_arena_human_vision(bad_scene, t_b, c_b, visibility_report=vis)
        self.assertLess(min(s.analytical_c_value_m for s in hv.seat_results if s.analytical_c_value_m is not None), 0.05)


if __name__ == "__main__":
    unittest.main()
