"""Offline tests for Stage 6.1 rhino3dm .3dm exporter and safety guards."""

import os
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    BoundingBox3D,
    FocalPointSpec,
    ObstructionCategory,
    Point3D,
    box_to_triangle_mesh,
    build_sync_manifest,
    build_vertical_slice_fixture,
    create_blank_meters_3dm,
    evaluate_scene_visibility_3d,
    export_scene_to_3dm,
    inspect_exported_3dm,
)


class TestRhino3dmOfflineExport(unittest.TestCase):
    """Verify .3dm serialization, round-trip readback, UserStrings, and reference safety."""

    def test_export_scene_and_visibility_round_trip(self) -> None:
        scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=3)
        report = evaluate_scene_visibility_3d(scene)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "mvp_test_export.3dm")
            manifest = export_scene_to_3dm(scene, out_path, visibility_report=report)
            self.assertTrue(os.path.exists(out_path))

            info = inspect_exported_3dm(out_path)
            self.assertIn("Meters", info["unit_system"])
            self.assertEqual(info["total_objects"], manifest.total_objects)
            self.assertEqual(info["managed_objects"], manifest.total_objects)
            self.assertEqual(info["unique_element_ids"], manifest.total_objects)
            # Expected count: 1 stage + 1 focal + 6 platforms + 1 landing + 4 steps + 24 seats + 24 heads + 24 rays = 85
            self.assertEqual(manifest.total_objects, 85)

            # Exported .3dm UserStrings, layers, and hashes must match build_sync_manifest 100%
            sync_manifest = build_sync_manifest(scene, visibility_report=report)
            self.assertEqual(len(info["items_by_id"]), len(sync_manifest["items"]))
            for item in sync_manifest["items"]:
                exported = info["items_by_id"][item["element_id"]]
                self.assertEqual(exported["category"], item["category"])
                self.assertEqual(exported["hash"], item["hash"])
                self.assertEqual(exported["layer"], item["layer"])

    def test_extra_focal_points_and_coordinate_custom_mesh_hashing(self) -> None:
        scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=2)
        extra_fp = FocalPointSpec("FOCAL_EXTRA_STAGE_LEFT", "Stage Left", Point3D(-2.0, -1.0, 1.2))
        curb_a = box_to_triangle_mesh(
            BoundingBox3D(Point3D(-1.0, 2.0, 1.0), Point3D(-0.8, 2.2, 1.5)),
            element_id="CURB_CUSTOM",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        # Same vertex/triangle count (8 verts, 12 tris) moved in X -> hash MUST differ
        curb_b = box_to_triangle_mesh(
            BoundingBox3D(Point3D(0.8, 2.0, 1.0), Point3D(1.0, 2.2, 1.5)),
            element_id="CURB_CUSTOM",
            category=ObstructionCategory.CUSTOM_OBSTRUCTION,
        )
        rep_a = evaluate_scene_visibility_3d(scene, extra_focal_points=[extra_fp], extra_meshes=[curb_a])
        rep_b = evaluate_scene_visibility_3d(scene, extra_focal_points=[extra_fp], extra_meshes=[curb_b])

        with tempfile.TemporaryDirectory() as tmpdir:
            p_a = os.path.join(tmpdir, "export_a.3dm")
            p_b = os.path.join(tmpdir, "export_b.3dm")
            export_scene_to_3dm(scene, p_a, visibility_report=rep_a, extra_focal_points=[extra_fp], custom_meshes=[curb_a])
            export_scene_to_3dm(scene, p_b, visibility_report=rep_b, extra_focal_points=[extra_fp], custom_meshes=[curb_b])

            info_a = inspect_exported_3dm(p_a)
            info_b = inspect_exported_3dm(p_b)
            self.assertIn("FOCAL_EXTRA_STAGE_LEFT", info_a["items_by_id"])
            self.assertIn("CURB_CUSTOM", info_a["items_by_id"])
            self.assertNotEqual(
                info_a["items_by_id"]["CURB_CUSTOM"]["hash"],
                info_b["items_by_id"]["CURB_CUSTOM"]["hash"],
            )

            sync_a = build_sync_manifest(scene, visibility_report=rep_a, extra_focal_points=[extra_fp], custom_meshes=[curb_a])
            sync_b = build_sync_manifest(scene, visibility_report=rep_b, extra_focal_points=[extra_fp], custom_meshes=[curb_b])
            sync_hashes_a = {i["element_id"]: i["hash"] for i in sync_a["items"]}
            sync_hashes_b = {i["element_id"]: i["hash"] for i in sync_b["items"]}
            self.assertEqual(sync_hashes_a["FOCAL_EXTRA_STAGE_LEFT"], info_a["items_by_id"]["FOCAL_EXTRA_STAGE_LEFT"]["hash"])
            self.assertEqual(sync_hashes_a["CURB_CUSTOM"], info_a["items_by_id"]["CURB_CUSTOM"]["hash"])
            self.assertNotEqual(sync_hashes_a["CURB_CUSTOM"], sync_hashes_b["CURB_CUSTOM"])

    def test_protected_reference_filenames_rejected_and_blank_3dm_works(self) -> None:
        scene = build_vertical_slice_fixture(num_rows=2)
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(PermissionError):
                export_scene_to_3dm(scene, os.path.join(tmpdir, "Untitled.3dm"))
            with self.assertRaises(PermissionError):
                create_blank_meters_3dm(os.path.join(tmpdir, "untitled.3dm"))

            blank_path = os.path.join(tmpdir, "blank_disposable.3dm")
            create_blank_meters_3dm(blank_path)
            info = inspect_exported_3dm(blank_path)
            self.assertIn("Meters", info["unit_system"])
            self.assertEqual(info["total_objects"], 0)


if __name__ == "__main__":
    unittest.main()
