"""Tests for curved radial seating, multi-aisle stairs, OBB/prism meshes, and pipeline parity."""

import json
import math
import os
import tempfile
import unittest

from sightline import (
    CurvedLayoutConfig,
    ObstructionCategory,
    SightlineParameters,
    ValidationCategory,
    build_curved_arena_fixture,
    build_curved_seating_scene,
    build_scene_render_manifest,
    evaluate_scene_visibility_3d,
    export_scene_to_3dm,
    extruded_polygon_to_triangle_mesh,
    inspect_exported_3dm,
    load_mvp_config_from_dict,
    oriented_box_to_triangle_mesh,
    run_mvp_pipeline,
    solve_isocidomal_profile,
    validate_curved_scene_plan,
)
from sightline.ray_models import RayCastConfig


class TestCurvedLayout(unittest.TestCase):
    def test_concentric_radii_frames_and_orientation(self) -> None:
        scene = build_curved_arena_fixture(num_rows=6, arc_sweep_deg=90.0, num_aisles=2, staggered=True)
        self.assertTrue(scene.is_geometry_valid, msg=str(scene.geometry_issues))
        self.assertEqual(scene.layout_topology, "curved")
        self.assertEqual(scene.tier_id, "TIER_01")
        self.assertEqual(scene.tier_index, 1)
        self.assertEqual(len(scene.aisles), 2)
        self.assertTrue(scene.capacity_summary.is_accounting_balanced)
        self.assertEqual(scene.capacity_summary.omitted_seats, 0)

        row_dist = {r.row_number: r.distance_from_aps_m for r in scene.study_result.rows}
        for seat in scene.seats:
            self.assertIsNotNone(seat.frame)
            self.assertIsNotNone(seat.seat_oriented_box)
            self.assertIsNotNone(seat.head_obstacle.oriented_box)
            self.assertTrue(seat.frame.is_orthonormal())
            self.assertEqual(seat.tier_id, "TIER_01")
            # With center_y_m=0, every curved eye point lies on concentric circle r == row distance_from_aps_m
            r_actual = math.hypot(seat.eye_point.x_m, seat.eye_point.y_m)
            self.assertAlmostEqual(r_actual, row_dist[seat.row_number], places=6)
            # Local forward (-y_axis) points radially inward toward origin (0, 0)
            dot_inward = (
                (-seat.frame.y_axis.dx_m) * (-seat.eye_point.x_m / r_actual)
                + (-seat.frame.y_axis.dy_m) * (-seat.eye_point.y_m / r_actual)
            )
            self.assertGreater(dot_inward, 0.9999)

    def test_auto_aisle_count_and_multi_aisle_continuity(self) -> None:
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=8,
                first_row_distance_m=10.0,
                row_tread_m=0.85,
                stage_height_m=1.00,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=0.92,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.12,
                staggered=True,
                seat_width_m=0.50,
            )
        )
        cfg = CurvedLayoutConfig(
            arc_sweep_deg=120.0,
            num_aisles=None,
            max_seats_between_aisles=14,
            aisle_width_m=1.20,
        )
        scene = build_curved_seating_scene(study, config=cfg, plan_id="curved_auto_aisle")
        self.assertTrue(scene.is_geometry_valid, msg=str(scene.geometry_issues))
        self.assertGreaterEqual(len(scene.aisles), 2)
        for aisle in scene.aisles:
            self.assertAlmostEqual(aisle.width_m, 1.20, places=6)
            self.assertGreaterEqual(len(aisle.landings), 1)
            self.assertGreater(len(aisle.steps), 0)
            for st in aisle.steps:
                self.assertIsNotNone(st.oriented_box)
                self.assertGreater(st.oriented_box.size_z_m, 0.0)

    def test_egress_violations_detected(self) -> None:
        study = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=4,
                first_row_distance_m=8.0,
                row_tread_m=0.85,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=0.92,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.12,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        narrow_cfg = CurvedLayoutConfig(
            arc_sweep_deg=100.0,
            num_aisles=1,
            max_seats_between_aisles=4,
            aisle_width_m=0.80,
            min_aisle_width_m=1.10,
        )
        scene = build_curved_seating_scene(study, config=narrow_cfg, plan_id="egress_bad")
        self.assertFalse(scene.is_geometry_valid)
        cats = {iss.category for iss in scene.geometry_issues}
        self.assertIn(ValidationCategory.EGRESS_VIOLATION, cats)
        revalidated = validate_curved_scene_plan(scene)
        self.assertTrue(any(i.category == ValidationCategory.EGRESS_VIOLATION for i in revalidated))

    def test_envelope_clipping_and_stagger_trim_accounting(self) -> None:
        clipped_scene = build_curved_arena_fixture(
            num_rows=6,
            arc_sweep_deg=120.0,
            num_aisles=2,
            staggered=True,
            envelope_half_width_m=6.0,
            plan_id="curved_clipped",
        )
        self.assertTrue(clipped_scene.is_geometry_valid, msg=str(clipped_scene.geometry_issues))
        cap = clipped_scene.capacity_summary
        self.assertTrue(cap.is_accounting_balanced)
        self.assertGreater(cap.omitted_seats, 0)
        self.assertIn("envelope_boundary_clip", cap.omission_breakdown)
        self.assertEqual(cap.requested_seats, cap.built_seats + cap.omitted_seats)
        for seat in clipped_scene.seats:
            max_x = max(abs(x) for x, _ in seat.seat_oriented_box.xy_corners())
            self.assertLessEqual(max_x, 6.0011)

        # Also test explicit stagger_trim_outer_seat=True
        study = clipped_scene.study_result
        trim_cfg = CurvedLayoutConfig(
            arc_sweep_deg=90.0,
            num_aisles=2,
            stagger_trim_outer_seat=True,
        )
        trimmed_scene = build_curved_seating_scene(study, config=trim_cfg, plan_id="curved_trim")
        self.assertTrue(trimmed_scene.capacity_summary.is_accounting_balanced)
        self.assertGreater(trimmed_scene.capacity_summary.omitted_seats, 0)
        self.assertIn("stagger_trim_outer_seat", trimmed_scene.capacity_summary.omission_breakdown)

    def test_mesh_triangulation_curved_raycast_and_offline_export_parity(self) -> None:
        scene = build_curved_arena_fixture(
            num_rows=5,
            arc_sweep_deg=90.0,
            num_aisles=2,
            staggered=True,
            include_torso_obstacles=True,
            plan_id="curved_export_test",
        )
        self.assertTrue(scene.is_geometry_valid)

        # Verify stage and platform curved prisms triangulate cleanly with valid AABB bounds
        stage_mesh = extruded_polygon_to_triangle_mesh(scene.stage.prism, scene.stage.element_id, ObstructionCategory.STAGE)
        self.assertGreater(len(stage_mesh.triangles), 12)
        seat0_mesh = oriented_box_to_triangle_mesh(scene.seats[0].seat_oriented_box, scene.seats[0].element_id, ObstructionCategory.CUSTOM_OBSTRUCTION)
        self.assertEqual(len(seat0_mesh.triangles), 12)

        vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_torsos=True))
        self.assertEqual(vis.total_evaluated_seats, len(scene.seats))
        self.assertEqual(vis.clear_primary_count, len(scene.seats))

        with tempfile.TemporaryDirectory() as tmpdir:
            out_3dm = os.path.join(tmpdir, "curved_test.3dm")
            manifest_data = build_scene_render_manifest(
                scene,
                visibility_report=vis,
                include_torso_obstacles=True,
            )
            export_manifest = export_scene_to_3dm(
                scene,
                out_3dm,
                visibility_report=vis,
            )
            inspected = inspect_exported_3dm(out_3dm)
            self.assertEqual(export_manifest.total_objects, len(manifest_data["items"]))
            self.assertEqual(inspected["total_objects"], len(manifest_data["items"]))
            mesh_items = [it for it in manifest_data["items"] if it["geometry_kind"] == "mesh"]
            self.assertGreater(len(mesh_items), 0)

    def test_curved_pipeline_zoned_and_isocidomal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_cfg = {
                "plan_id": "curved_zoned_pipeline",
                "topology": "curved",
                "profile_mode": "zoned",
                "zones": [
                    {"name": "Lower Bowl", "row_count": 3, "row_elevation_rise_m": 0.16, "row_tread_m": 0.85},
                    {"name": "Upper Bowl", "row_count": 3, "row_elevation_rise_m": 0.32, "row_tread_m": 0.90},
                ],
                "parameters": {
                    "num_rows": 6,
                    "first_row_distance_m": 8.0,
                    "row_tread_m": 0.85,
                    "stage_height_m": 1.0,
                    "aps_height_above_stage_m": 0.10,
                    "first_row_eye_above_aps_m": 0.70,
                    "staggered": True,
                    "seat_width_m": 0.50,
                },
                "curved_layout": {
                    "arc_sweep_deg": 80.0,
                    "num_aisles": 2,
                    "aisle_width_m": 1.20,
                    "tier_id": "TIER_01",
                    "tier_index": 1,
                },
                "output_3dm_path": os.path.join(tmpdir, "curved_zoned.3dm"),
                "report_dir": tmpdir,
            }
            cfg = load_mvp_config_from_dict(raw_cfg)
            res = run_mvp_pipeline(cfg)
            self.assertTrue(res.scene.is_geometry_valid, msg=str(res.scene.geometry_issues))
            self.assertEqual(res.scene.layout_topology, "curved")
            self.assertIsNotNone(res.report_json_path)
            with open(res.report_json_path, "r", encoding="utf-8") as jf:
                report = json.load(jf)
            self.assertEqual(report["topology"], "curved")
            self.assertEqual(report["profile_mode"], "zoned")
            self.assertEqual(report["tier_id"], "TIER_01")
            self.assertEqual(report["num_aisles"], 2)

    def test_curved_stagger_head_crown_and_clear_sensitivity(self) -> None:
        # Reproduce C=0.120 with default head_top_offset=0.130 (causes deterministic 99 row-ahead crown hits)
        params_130 = SightlineParameters(
            num_rows=8,
            first_row_distance_m=8.0,
            row_tread_m=0.85,
            stage_height_m=1.00,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=0.75,
            head_top_offset_m=0.13,
            target_c_value_m=0.120,
            staggered=True,
            seat_width_m=0.50,
        )
        cfg = CurvedLayoutConfig(arc_sweep_deg=100.0, num_aisles=2, aisle_width_m=1.20)
        sc_130 = build_curved_seating_scene(solve_isocidomal_profile(params_130), config=cfg, plan_id="c120_h130")
        vis_130 = evaluate_scene_visibility_3d(sc_130, config=RayCastConfig(include_torsos=False))
        self.assertEqual(vis_130.obstructed_primary_count, 99)
        self.assertEqual(dict(vis_130.blocker_breakdown), {"HEAD": 99})

        # Increasing target_c_value_m=0.150 (> 0.130) or setting head_top_offset_m=0.100 (< 0.120) clears 100%
        params_100 = SightlineParameters(
            num_rows=8,
            first_row_distance_m=8.0,
            row_tread_m=0.85,
            stage_height_m=1.00,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=0.75,
            head_top_offset_m=0.10,
            target_c_value_m=0.120,
            staggered=True,
            seat_width_m=0.50,
        )
        sc_100 = build_curved_seating_scene(solve_isocidomal_profile(params_100), config=cfg, plan_id="c120_h100")
        vis_100 = evaluate_scene_visibility_3d(sc_100, config=RayCastConfig(include_torsos=False))
        self.assertEqual(vis_100.clear_primary_count, 236)
        self.assertEqual(vis_100.obstructed_primary_count, 0)


if __name__ == "__main__":
    unittest.main()
