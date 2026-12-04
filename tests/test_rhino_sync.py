"""Offline tests for Stage 6.2 sync manifests, diff idempotency, and safety guards."""

import json
import os
import sys
import unittest
from unittest.mock import patch

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    FocalPointSpec,
    Point3D,
    SyncSafetyPolicy,
    build_sync_manifest,
    build_vertical_slice_fixture,
    evaluate_scene_visibility_3d,
    plan_sync_diff,
    sync_scene_to_live_rhino,
)


class _FakeBridgeClient:
    """Minimal mock RhinoClient testing pre-flight safety refusals offline."""

    def __init__(self, status_payload, doc_payload):
        self._status = status_payload
        self._doc = doc_payload

    def get_status(self):
        return self._status

    def get_document_info(self):
        return self._doc


class TestRhinoSyncDiffAndSafety(unittest.TestCase):
    """Verify deterministic hashes, idempotent diffing, and bridge safety refusals."""

    def test_manifest_determinism_and_idempotent_diff_plan(self) -> None:
        scene = build_vertical_slice_fixture(staggered=False, target_c_value_m=0.150, num_rows=3)
        rep = evaluate_scene_visibility_3d(scene)
        m1 = build_sync_manifest(scene, visibility_report=rep)
        m2 = build_sync_manifest(scene, visibility_report=rep)
        self.assertEqual(m1, m2)

        # Initial empty state -> create all items
        d_init = plan_sync_diff(m1, {})
        self.assertEqual(len(d_init.create_ids), len(m1["items"]))
        self.assertEqual(d_init.delete_guids, ())
        self.assertEqual(d_init.unchanged_ids, ())

        # Repeat sync with exact hashes -> 0 creates, 0 deletes (idempotent)
        existing = {
            item["element_id"]: [(f"guid-{i}", item["hash"])]
            for i, item in enumerate(m1["items"])
        }
        d_repeat = plan_sync_diff(m2, existing)
        self.assertEqual(d_repeat.create_ids, ())
        self.assertEqual(d_repeat.delete_guids, ())
        self.assertEqual(len(d_repeat.unchanged_ids), len(m1["items"]))

        # Partial delta + duplicate existing GUID -> deletes stale/extra, preserves unchanged
        target_eid = m1["items"][0]["element_id"]
        existing[target_eid] = [("guid-dup-1", m1["items"][0]["hash"]), ("guid-dup-2", "stale-hash")]
        d_delta = plan_sync_diff(m2, existing)
        self.assertEqual(d_delta.create_ids, ())
        self.assertEqual(d_delta.delete_guids, ("guid-dup-2",))

    def test_refuses_standalone_mock_protected_doc_and_save_path(self) -> None:
        scene = build_vertical_slice_fixture(num_rows=2)

        # Offline / disconnected bridge fails clearly
        offline_client = _FakeBridgeClient({"status": "disconnected", "error": "timeout"}, {})
        with self.assertRaises(ConnectionError):
            sync_scene_to_live_rhino(offline_client, scene)  # type: ignore[arg-type]

        # Simulated standalone_mock bridge refused cleanly
        mock_client = _FakeBridgeClient({"status": "connected", "mode": "standalone_mock"}, {})
        with self.assertRaises(ConnectionError):
            sync_scene_to_live_rhino(mock_client, scene)  # type: ignore[arg-type]

        # Live bridge connected to protected Untitled.3dm refused
        untitled_client = _FakeBridgeClient(
            {"status": "connected", "mode": "live"},
            {"document": {"name": "Untitled.3dm", "path": r"C:\tmp\Untitled.3dm"}},
        )
        with self.assertRaises(PermissionError):
            sync_scene_to_live_rhino(untitled_client, scene, policy=SyncSafetyPolicy())  # type: ignore[arg-type]

        # Protected save_path refused even in manifest builder
        with self.assertRaises(PermissionError):
            build_sync_manifest(scene, save_path=r"C:\tmp\Untitled.3dm")

    def test_extra_focal_and_rhino_client_get_with_query_params(self) -> None:
        scene = build_vertical_slice_fixture(num_rows=2)
        extra_fp = FocalPointSpec("FOCAL_WING", "Wing", Point3D(2.5, -1.0, 1.2))
        rep = evaluate_scene_visibility_3d(scene, extra_focal_points=[extra_fp])
        m = build_sync_manifest(
            scene,
            visibility_report=rep,
            extra_focal_points=[extra_fp],
            inject_failure_after_create_index=3,
        )
        self.assertEqual(m["inject_failure_after_create_index"], 3)
        self.assertIn("FOCAL_WING", {i["element_id"] for i in m["items"]})

        # Verify RhinoClient._get handles params cleanly (top-level urllib.parse import)
        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return json.dumps({"objects": [], "count": 0}).encode("utf-8")

        captured_urls = []

        def _fake_urlopen(req, timeout=30.0):
            captured_urls.append(req.full_url)
            return _FakeResp()

        client = RhinoClient()
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = client._get("/objects", params={"layer": "Default", "selected_only": "false"})
        self.assertEqual(res["count"], 0)
        self.assertIn("layer=Default", captured_urls[0])


if __name__ == "__main__":
    unittest.main()
