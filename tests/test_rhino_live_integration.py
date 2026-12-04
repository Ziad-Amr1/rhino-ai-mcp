"""Opt-in live Rhino 9 integration tests (requires RUN_LIVE_RHINO_TESTS=1 and active bridge on 9888)."""

import os
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    CurvedLayoutConfig,
    RayCastConfig,
    SightlineParameters,
    SyncSafetyPolicy,
    TierSpec,
    VomitoryConfig,
    build_curved_arena_fixture,
    build_multi_tier_scene,
    build_vertical_slice_fixture,
    capture_live_rhino_views,
    evaluate_multi_tier_sightlines,
    evaluate_scene_visibility_3d,
    solve_isocidomal_profile,
    sync_scene_to_live_rhino,
    verify_rhinocommon_ray_parity,
)


@unittest.skipUnless(
    os.environ.get("RUN_LIVE_RHINO_TESTS") == "1",
    "Set RUN_LIVE_RHINO_TESTS=1 with active Rhino 9 disposable document to run live tests.",
)
class TestRhinoLiveIntegration(unittest.TestCase):
    """End-to-end verification inside a real live Rhino 9 instance."""

    def test_live_idempotent_sync_parity_and_capture(self) -> None:
        client = RhinoClient(timeout=120.0)
        scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=4)
        rep = evaluate_scene_visibility_3d(scene)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)

        # 1. Clean or diff sync creates expected managed count without duplicating unmanaged objects
        first = sync_scene_to_live_rhino(client, scene, visibility_report=rep, policy=policy)
        self.assertTrue(first.success, msg=first.error)
        self.assertIn("Meters", first.unit_system)
        self.assertGreater(first.managed_total_after, 0)

        # 2. Immediate repeat sync must be 100% idempotent (0 creates, 0 deletes)
        repeat = sync_scene_to_live_rhino(client, scene, visibility_report=rep, policy=policy)
        self.assertTrue(repeat.success, msg=repeat.error)
        self.assertEqual(repeat.created_count, 0)
        self.assertEqual(repeat.deleted_count, 0)
        self.assertEqual(repeat.unchanged_count, first.managed_total_after)
        self.assertEqual(repeat.managed_total_after, first.managed_total_after)

        # 3. Parameter edit (staggered C=60mm) updates cleanly without leaving stale/duplicate IDs
        scene_alt = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=4)
        alt_same_plan_id = type(scene_alt)(
            plan_id=scene.plan_id,
            unit_system=scene_alt.unit_system,
            coordinate_convention=scene_alt.coordinate_convention,
            layout_config=scene_alt.layout_config,
            study_result=scene_alt.study_result,
            stage=scene_alt.stage,
            focal_points=scene_alt.focal_points,
            row_platforms=scene_alt.row_platforms,
            aisles=scene_alt.aisles,
            seats=scene_alt.seats,
            rays=scene_alt.rays,
            geometry_issues=scene_alt.geometry_issues,
            analytical_sightline_warnings=scene_alt.analytical_sightline_warnings,
            is_geometry_valid=scene_alt.is_geometry_valid,
            assumptions_disclaimer=scene_alt.assumptions_disclaimer,
            omitted_seats=scene_alt.omitted_seats,
            capacity_summary=scene_alt.capacity_summary,
        )
        rep_alt = evaluate_scene_visibility_3d(alt_same_plan_id)
        updated = sync_scene_to_live_rhino(client, alt_same_plan_id, visibility_report=rep_alt, policy=policy)
        self.assertTrue(updated.success, msg=updated.error)
        self.assertGreater(updated.deleted_count, 0)
        self.assertGreater(updated.created_count, 0)

        # 4. RhinoCommon Intersection.MeshRays parity against Stage 2.2 pure-Python raycast (< 1 mm)
        parity = verify_rhinocommon_ray_parity(client, alt_same_plan_id, rep_alt, tolerance_m=1e-3)
        self.assertTrue(parity.passed, msg=f"Mismatches: {parity.mismatched_status_ids}, diff={parity.max_hit_distance_diff_m}")

        # 5. Live viewport capture writes real PNG > 1 KB and restores Perspective view
        with tempfile.TemporaryDirectory() as tmpdir:
            views = capture_live_rhino_views(client, tmpdir, prefix="live_test", width=800, height=600)
            self.assertEqual(set(views.keys()), {"perspective", "section_right", "plan_top"})
            for path in views.values():
                self.assertTrue(os.path.exists(path))
                self.assertGreater(os.path.getsize(path), 1024)
            doc_after = client.get_document_info()
            self.assertEqual(doc_after["document"]["active_view"], "Perspective")

    def test_live_controlled_failure_triggers_undo_rollback(self) -> None:
        client = RhinoClient(timeout=120.0)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)
        base_scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=2)
        base_scene = type(base_scene)(
            plan_id="live_rollback_test",
            unit_system=base_scene.unit_system,
            coordinate_convention=base_scene.coordinate_convention,
            layout_config=base_scene.layout_config,
            study_result=base_scene.study_result,
            stage=base_scene.stage,
            focal_points=base_scene.focal_points,
            row_platforms=base_scene.row_platforms,
            aisles=base_scene.aisles,
            seats=base_scene.seats,
            rays=base_scene.rays,
            geometry_issues=base_scene.geometry_issues,
            analytical_sightline_warnings=base_scene.analytical_sightline_warnings,
            is_geometry_valid=base_scene.is_geometry_valid,
            assumptions_disclaimer=base_scene.assumptions_disclaimer,
            omitted_seats=base_scene.omitted_seats,
            capacity_summary=base_scene.capacity_summary,
        )
        alt_scene = build_vertical_slice_fixture(staggered=True, target_c_value_m=0.060, num_rows=3)
        alt_scene = type(alt_scene)(
            plan_id="live_rollback_test",
            unit_system=alt_scene.unit_system,
            coordinate_convention=alt_scene.coordinate_convention,
            layout_config=alt_scene.layout_config,
            study_result=alt_scene.study_result,
            stage=alt_scene.stage,
            focal_points=alt_scene.focal_points,
            row_platforms=alt_scene.row_platforms,
            aisles=alt_scene.aisles,
            seats=alt_scene.seats,
            rays=alt_scene.rays,
            geometry_issues=alt_scene.geometry_issues,
            analytical_sightline_warnings=alt_scene.analytical_sightline_warnings,
            is_geometry_valid=alt_scene.is_geometry_valid,
            assumptions_disclaimer=alt_scene.assumptions_disclaimer,
            omitted_seats=alt_scene.omitted_seats,
            capacity_summary=alt_scene.capacity_summary,
        )

        try:
            init_res = sync_scene_to_live_rhino(client, base_scene, policy=policy)
            self.assertTrue(init_res.success, msg=init_res.error)
            n_before = init_res.managed_total_after
            self.assertGreater(n_before, 0)

            fail_res = sync_scene_to_live_rhino(
                client,
                alt_scene,
                policy=policy,
                inject_failure_after_create_index=2,
            )
            self.assertFalse(fail_res.success)
            self.assertTrue(fail_res.rolled_back)
            self.assertEqual(fail_res.managed_total_after, n_before)

            # Re-syncing base_scene must be 100% idempotent (0 created, 0 deleted) proving full rollback
            verify_res = sync_scene_to_live_rhino(client, base_scene, policy=policy)
            self.assertTrue(verify_res.success, msg=verify_res.error)
            self.assertEqual(verify_res.created_count, 0)
            self.assertEqual(verify_res.deleted_count, 0)
            self.assertEqual(verify_res.unchanged_count, n_before)
        finally:
            client.execute_python(
                """
to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) and o.Attributes.GetUserString("arena_plan_id") == "live_rollback_test"]
for gid in to_del:
    doc.Objects.Delete(gid, True)
doc.Views.Redraw()
result = len(to_del)
"""
            )

    def test_live_curved_multi_aisle_sync_parity_and_capture(self) -> None:
        client = RhinoClient(timeout=120.0)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)
        curved_scene = build_curved_arena_fixture(
            num_rows=5,
            arc_sweep_deg=90.0,
            num_aisles=2,
            staggered=True,
            target_c_value_m=0.120,
            include_torso_obstacles=True,
            plan_id="live_curved_integration_test",
        )
        self.assertTrue(curved_scene.is_geometry_valid, msg=str(curved_scene.geometry_issues))
        vis = evaluate_scene_visibility_3d(curved_scene, config=RayCastConfig(include_torsos=True))

        try:
            init = sync_scene_to_live_rhino(client, curved_scene, visibility_report=vis, policy=policy)
            self.assertTrue(init.success, msg=init.error)
            self.assertEqual(init.unit_system, "Meters")
            self.assertGreater(init.created_count, 0)

            repeat = sync_scene_to_live_rhino(client, curved_scene, visibility_report=vis, policy=policy)
            self.assertTrue(repeat.success, msg=repeat.error)
            self.assertEqual(repeat.created_count, 0)
            self.assertEqual(repeat.deleted_count, 0)
            self.assertEqual(repeat.unchanged_count, init.managed_total_after)

            parity = verify_rhinocommon_ray_parity(client, curved_scene, vis, tolerance_m=1e-3)
            self.assertTrue(
                parity.passed,
                msg=f"Mismatches: {parity.mismatched_status_ids}, diff={parity.max_hit_distance_diff_m}",
            )

            with tempfile.TemporaryDirectory() as tmpdir:
                views = capture_live_rhino_views(client, tmpdir, prefix="live_curved_test", width=800, height=600)
                self.assertEqual(set(views.keys()), {"perspective", "section_right", "plan_top"})
                for path in views.values():
                    self.assertTrue(os.path.exists(path))
                    self.assertGreater(os.path.getsize(path), 1024)
                doc_after = client.get_document_info()
                self.assertEqual(doc_after["document"]["active_view"], "Perspective")
        finally:
            client.execute_python(
                """
to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) and o.Attributes.GetUserString("arena_plan_id") == "live_curved_integration_test"]
for gid in to_del:
    doc.Objects.Delete(gid, True)
doc.Views.Redraw()
result = len(to_del)
"""
            )

    def test_live_multi_tier_overhang_sync_and_parity(self) -> None:
        client = RhinoClient(timeout=120.0)
        policy = SyncSafetyPolicy(allow_non_empty_unmanaged=True)
        s1 = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=4,
                first_row_distance_m=8.0,
                row_tread_m=0.85,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=0.90,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.120,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        s2 = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=3,
                first_row_distance_m=10.5,
                row_tread_m=0.85,
                stage_height_m=1.0,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=0.90,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.120,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        mt_scene = build_multi_tier_scene(
            "live_multi_tier_test",
            tiers=(
                TierSpec(
                    "TIER_01",
                    1,
                    s1,
                    CurvedLayoutConfig(
                        arc_sweep_deg=70.0,
                        num_aisles=1,
                        vomitories=(VomitoryConfig(aisle_index=1, start_row=2, end_row=3, opening_width_m=2.0),),
                    ),
                ),
                TierSpec("TIER_02", 2, s2, CurvedLayoutConfig(arc_sweep_deg=70.0, num_aisles=1), base_elevation_offset_m=4.50),
            ),
            include_high_ball_focals=True,
            far_touchline_y_m=-18.0,
        )
        self.assertTrue(mt_scene.is_geometry_valid, msg=str(mt_scene.geometry_issues))
        vis, _ = evaluate_multi_tier_sightlines(mt_scene)

        try:
            init = sync_scene_to_live_rhino(client, mt_scene, visibility_report=vis, policy=policy)
            self.assertTrue(init.success, msg=init.error)
            self.assertGreater(init.created_count, 0)

            parity = verify_rhinocommon_ray_parity(client, mt_scene, vis, tolerance_m=1e-3)
            self.assertTrue(
                parity.passed,
                msg=f"Mismatches: {parity.mismatched_status_ids}, diff={parity.max_hit_distance_diff_m}",
            )
        finally:
            client.execute_python(
                """
to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) and o.Attributes.GetUserString("arena_plan_id") == "live_multi_tier_test"]
for gid in to_del:
    doc.Objects.Delete(gid, True)
doc.Views.Redraw()
result = len(to_del)
"""
            )


if __name__ == "__main__":
    unittest.main()
