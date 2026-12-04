"""End-to-end offline tests for Stage 8.1 structured MVP pipeline and reporting."""

import json
import os
import sys
import tempfile
from types import MappingProxyType
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    LiveSyncResult,
    MvpExecutionResult,
    RayParityReport,
    generate_mvp_report,
    inspect_exported_3dm,
    load_mvp_config_from_dict,
    run_mvp_pipeline,
)


class TestMvpEndToEndPipelineOffline(unittest.TestCase):
    """Verify config loading, analytical + 3D + .3dm + JSON/MD report pipeline."""

    def test_structured_config_end_to_end_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_3dm = os.path.join(tmpdir, "mvp_section.3dm")
            report_dir = os.path.join(tmpdir, "reports")
            cfg = load_mvp_config_from_dict(
                {
                    "plan_id": "mvp_concert_section",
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
                    "layout": {"seats_per_bay": 4, "num_bays": 2, "aisle_width_m": 1.20},
                    "extra_obstacles": [
                        {"element_id": "TEST_CURB", "min": [-1.50, 2.20, 1.0], "max": [-1.25, 2.40, 1.85]},
                    ],
                    "output_3dm_path": out_3dm,
                    "report_dir": report_dir,
                }
            )
            res = run_mvp_pipeline(cfg)
            self.assertTrue(res.scene.is_geometry_valid)
            self.assertEqual(res.scene.capacity_summary.built_seats, 40)
            self.assertEqual(res.visibility_report.blocker_breakdown.get("CUSTOM_OBSTRUCTION"), 1)
            self.assertIsNotNone(res.offline_export)
            assert res.report_json_path is not None and res.report_md_path is not None
            self.assertTrue(os.path.exists(res.report_json_path))
            self.assertTrue(os.path.exists(res.report_md_path))

            with open(res.report_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["capacity"]["built_seats"], 40)
            self.assertEqual(data["visibility_3d"]["obstructed_primary_count"], 1)
            self.assertTrue(inspect_exported_3dm(out_3dm)["managed_objects"] > 100)

    def test_zoned_profile_and_extra_focal_end_to_end_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_3dm = os.path.join(tmpdir, "mvp_zoned.3dm")
            report_dir = os.path.join(tmpdir, "reports_zoned")
            cfg = load_mvp_config_from_dict(
                {
                    "plan_id": "mvp_zoned_section",
                    "profile_mode": "zoned",
                    "zones": [
                        {"name": "FrontZone", "row_count": 2, "row_elevation_rise_m": 0.16},
                        {"name": "RearZone", "row_count": 2, "row_elevation_rise_m": 0.32},
                    ],
                    "parameters": {
                        "num_rows": 4,
                        "first_row_distance_m": 4.0,
                        "row_tread_m": 0.90,
                        "stage_height_m": 1.0,
                        "aps_height_above_stage_m": 0.05,
                        "first_row_eye_above_aps_m": 0.60,
                    },
                    "layout": {"seats_per_bay": 3, "num_bays": 1, "aisle_width_m": 1.20},
                    "extra_focal_points": [
                        {"element_id": "FOCAL_UPSTAGE", "label": "Upstage", "point": [0.265, -2.0, 1.4]}
                    ],
                    "output_3dm_path": out_3dm,
                    "report_dir": report_dir,
                }
            )
            res = run_mvp_pipeline(cfg)
            self.assertTrue(res.scene.is_geometry_valid)
            self.assertEqual(res.scene.capacity_summary.built_seats, 12)
            info = inspect_exported_3dm(out_3dm)
            self.assertIn("FOCAL_UPSTAGE", info["items_by_id"])
            assert res.report_json_path is not None
            with open(res.report_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["profile_mode"], "zoned")
            self.assertEqual(data["analytical_sightlines"]["num_rows"], 4)

    def test_live_result_json_serialization_and_disclaimer_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = load_mvp_config_from_dict(
                {
                    "plan_id": "live_json_regression",
                    "parameters": {"num_rows": 2, "target_c_value_m": 0.150},
                    "layout": {"seats_per_bay": 2, "num_bays": 2},
                }
            )
            base_res = run_mvp_pipeline(cfg)
            fake_sync = LiveSyncResult(
                success=True,
                doc_name="disposable.3dm",
                doc_path=r"C:\tmp\disposable.3dm",
                unit_system="Meters",
                created_count=20,
                deleted_count=0,
                unchanged_count=0,
                unmanaged_count=0,
                managed_total_after=20,
                raw={
                    "success": True,
                    "nested_proxy": MappingProxyType({"k": (1, 2)}),
                },
            )
            fake_repeat = LiveSyncResult(
                success=True,
                doc_name="disposable.3dm",
                doc_path=r"C:\tmp\disposable.3dm",
                unit_system="Meters",
                created_count=0,
                deleted_count=0,
                unchanged_count=20,
                unmanaged_count=0,
                managed_total_after=20,
                raw={"success": True, "unchanged_count": 20},
            )
            live_bundle = MvpExecutionResult(
                config=base_res.config,
                scene=base_res.scene,
                visibility_report=base_res.visibility_report,
                live_sync_first=fake_sync,
                live_sync_repeat=fake_repeat,
                live_ray_parity=RayParityReport(
                    evaluated_rays=8,
                    mismatched_status_ids=(),
                    max_hit_distance_diff_m=0.0,
                    tolerance_m=1e-3,
                    passed=True,
                ),
                captured_views={"perspective": r"C:\tmp\p.png"},
                saved_live_3dm_path=r"C:\tmp\saved.3dm",
            )
            json_path, md_path = generate_mvp_report(live_bundle, tmpdir)
            with open(json_path, "r", encoding="utf-8") as jf:
                payload = json.load(jf)
            self.assertEqual(payload["live_rhino"]["synced_first"]["nested_proxy"]["k"], [1, 2])
            self.assertEqual(payload["live_rhino"]["saved_to"], r"C:\tmp\saved.3dm")
            joined_disc = " ".join(payload["assumptions_disclaimer"])
            self.assertNotIn("no RhinoCommon 3D ray intersection has been run yet", joined_disc)
            self.assertIn("Live RhinoCommon Intersection.MeshRays parity verified", joined_disc)
            with open(md_path, "r", encoding="utf-8") as mf:
                md_text = mf.read()
            self.assertIn("Saved Live `.3dm`", md_text)


if __name__ == "__main__":
    unittest.main()
