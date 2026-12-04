"""Unit & integration tests for Phase 1 (Seven Determinants) and Phase 2 (Project Config & Multipurpose Events)."""

from pathlib import Path
import tempfile
import unittest

from sightline import (
    ArenaEnvelopeConfig,
    ArenaProjectConfig,
    EventScenarioConfig,
    EventType,
    SeatingCriteriaConfig,
    SightlineParameters,
    SeatingLayoutConfig,
    ZoneSpec,
    build_event_scenario,
    build_straight_seating_scene,
    build_vertical_slice_fixture,
    compare_event_scenarios,
    create_default_multipurpose_arena_project,
    evaluate_scene_visibility_3d,
    evaluate_seven_determinants,
    get_event_preset,
    load_project_config,
    save_project_config,
    solve_isocidomal_profile,
    solve_zoned_profile,
    validate_project_config,
)


class TestSevenDeterminants(unittest.TestCase):
    def test_exact_seven_determinants_on_clear_seating_bank(self) -> None:
        params = SightlineParameters(
            num_rows=5,
            first_row_distance_m=4.00,
            row_tread_m=0.95,
            stage_height_m=0.90,
            aps_height_above_stage_m=0.05,
            eye_height_m=1.12,
            head_top_offset_m=0.11,
            target_c_value_m=0.145,
            staggered=True,
        )
        study = solve_isocidomal_profile(params)
        scene = build_straight_seating_scene(
            study,
            config=SeatingLayoutConfig(seats_per_bay=4, num_bays=2, seat_depth_m=0.55),
        )
        vis = evaluate_scene_visibility_3d(scene, accel_mode="auto")
        rep = evaluate_seven_determinants(
            scene,
            visibility_report=vis,
            scenario_name="Standard Theater Bank",
            event_type="theater",
            target_c_value_m=0.12,
        )
        self.assertEqual(len(rep.determinants), 7)
        self.assertEqual(
            [d.determinant_id for d in rep.determinants],
            ["D1", "D2", "D3", "D4", "D5", "D6", "D7"],
        )
        self.assertTrue(all(d.source_references for d in rep.determinants))
        self.assertTrue(rep.all_passed, msg=rep.to_markdown())
        self.assertEqual(len(rep.row_calculations), len(scene.study_result.rows))

        md = rep.to_markdown()
        self.assertIn("Height of the Stage", md)
        self.assertIn("Eye Height", md)
        self.assertIn("Stair Riser Height", md)
        self.assertIn("Dr. Mohamed EL-Mersawy", md)

    def test_detects_first_row_setback_d3_failure(self) -> None:
        # Place row 1 front edge closer than 1.50 m to stage edge
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=1.20,
            row_tread_m=0.90,
            stage_height_m=0.90,
            head_top_offset_m=0.12,
            target_c_value_m=0.12,
        )
        study = solve_isocidomal_profile(params)
        scene = build_straight_seating_scene(study, config=SeatingLayoutConfig(seats_per_bay=4, num_bays=2))
        rep = evaluate_seven_determinants(scene, min_first_row_distance_m=1.50)
        self.assertFalse(rep.get("D3").passed)
        self.assertLess(rep.get("D3").calculated_value, 1.50)

    def test_detects_narrow_row_spacing_d6_failure(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=3.00,
            row_tread_m=0.75,  # < 0.90 m lecture min and < 0.30 m passage at 0.55 m seat depth
            stage_height_m=0.90,
            head_top_offset_m=0.12,
            target_c_value_m=0.12,
        )
        study = solve_isocidomal_profile(params)
        scene = build_straight_seating_scene(
            study,
            config=SeatingLayoutConfig(seats_per_bay=4, num_bays=2, seat_depth_m=0.55),
        )
        rep = evaluate_seven_determinants(scene, seat_depth_m=0.55, min_row_spacing_m=0.90, min_clear_passage_m=0.30)
        self.assertFalse(rep.get("D6").passed)
        self.assertAlmostEqual(rep.get("D6").calculated_value, 0.75, places=3)

    def test_detects_steep_rake_d7_failure(self) -> None:
        params = SightlineParameters(
            num_rows=4,
            first_row_distance_m=3.00,
            row_tread_m=0.90,
            stage_height_m=0.90,
            head_top_offset_m=0.12,
            target_c_value_m=0.12,
            max_rake_angle_deg=45.0,
        )
        study = solve_zoned_profile(params, [ZoneSpec("STEEP", row_count=4, row_elevation_rise_m=0.70, row_tread_m=0.90)])
        scene = build_straight_seating_scene(study, config=SeatingLayoutConfig(seats_per_bay=3, num_bays=2))
        rep = evaluate_seven_determinants(scene, max_rake_deg=35.0)
        self.assertFalse(rep.get("D7").passed)
        self.assertGreater(rep.get("D7").calculated_value, 35.0)


class TestProjectConfigAndMultipurposeEvents(unittest.TestCase):
    def test_json_and_yaml_round_trip(self) -> None:
        proj = create_default_multipurpose_arena_project()
        self.assertEqual(validate_project_config(proj), [])

        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "project.json"
            yaml_path = Path(tmp) / "project.yaml"
            save_project_config(proj, json_path)
            save_project_config(proj, yaml_path)

            loaded_json = load_project_config(json_path)
            loaded_yaml = load_project_config(yaml_path)
            self.assertEqual(loaded_json.project_id, proj.project_id)
            self.assertEqual(len(loaded_json.scenarios), 2)
            self.assertEqual(loaded_yaml.arena_envelope, proj.arena_envelope)
            self.assertEqual(loaded_yaml.scenarios[1].event_type, "concert")

    def test_invalid_project_config_rejected(self) -> None:
        bad = ArenaProjectConfig(
            project_id="",
            project_title="Bad",
            arena_envelope=ArenaEnvelopeConfig(length_m=5.0, width_m=5.0, clear_height_m=2.0),
            scenarios=(),
        )
        errs = validate_project_config(bad)
        self.assertGreaterEqual(len(errs), 3)

    def test_all_five_event_presets_build_valid_geometry_inside_envelope(self) -> None:
        envelope = ArenaEnvelopeConfig(length_m=85.0, width_m=55.0, clear_height_m=24.0)
        for et in (
            EventType.BASKETBALL,
            EventType.VOLLEYBALL,
            EventType.HANDBALL,
            EventType.CONCERT,
            EventType.EXHIBITION,
        ):
            preset = get_event_preset(et)
            sc = EventScenarioConfig(
                scenario_id=f"sc_{et.value}",
                scenario_name=preset.label,
                event_type=et.value,
                target_capacity=120,
                include_floor_seating=(et == EventType.CONCERT),
                floor_seating_rows=3 if et == EventType.CONCERT else 0,
                seating_criteria=SeatingCriteriaConfig(
                    rows_per_tier=(3, 2),
                    seats_per_bay=4,
                    target_c_value_m=0.125,
                ),
            )
            proj = ArenaProjectConfig(
                project_id=f"proj_{et.value}",
                project_title=f"Test {et.value}",
                arena_envelope=envelope,
                scenarios=(sc,),
            )
            res = build_event_scenario(proj, sc)
            self.assertTrue(
                res.scene_plan.is_geometry_valid,
                msg=f"{et.value} invalid: {res.scene_plan.geometry_issues}",
            )
            self.assertTrue(
                res.envelope_within_bounds,
                msg=f"{et.value} exceeded envelope: {res.envelope_issues}",
            )
            self.assertGreater(res.summary_metrics["built_seats"], 0)
            self.assertEqual(len(res.determinants_report.determinants), 7)

    def test_default_two_scenario_basketball_vs_concert_comparison(self) -> None:
        proj = create_default_multipurpose_arena_project()
        res_a = build_event_scenario(proj, proj.scenarios[0])
        res_b = build_event_scenario(proj, proj.scenarios[1])

        self.assertTrue(res_a.scene_plan.is_geometry_valid)
        self.assertTrue(res_b.scene_plan.is_geometry_valid)
        self.assertTrue(res_a.envelope_within_bounds)
        self.assertTrue(res_b.envelope_within_bounds)

        # Distinct geometry & focal targets inside same arena
        self.assertEqual(res_a.floor_seating_count, 0)
        self.assertGreater(res_b.floor_seating_count, 0)
        self.assertNotAlmostEqual(res_a.floor_spec.surface_z_m, res_b.floor_spec.surface_z_m)
        self.assertGreaterEqual(res_a.summary_metrics["primary_visibility_pct"], 95.0)
        self.assertGreaterEqual(res_b.summary_metrics["primary_visibility_pct"], 95.0)
        self.assertTrue(res_a.determinants_report.all_passed, msg=res_a.determinants_report.to_markdown())
        self.assertTrue(res_b.determinants_report.all_passed, msg=res_b.determinants_report.to_markdown())

        comp = compare_event_scenarios(proj, [res_a, res_b])
        self.assertEqual(comp.scenario_ids, ("scenario_A", "scenario_B"))
        md = comp.to_markdown()
        self.assertIn("Basketball", str(comp.metrics_matrix))
        self.assertIn("scenario_A", md)
        self.assertIn("scenario_B", md)
        self.assertIn("7 Determinants Passed", md)


if __name__ == "__main__":
    unittest.main()
