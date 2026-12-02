"""Phase A5 System QA tests: MCP backward compatibility, Sightline->Acoustics, and 3D Pachyderm consistency."""

import asyncio
import json
import os
import sys
import unittest

import mcp_server
from rhino_client import RhinoClient
from acoustics import (
    AMBIENT_NOISE_SPECTRA,
    AcousticMaterial,
    AcousticProvenance,
    AcousticReceiverSpec,
    AcousticScene3D,
    AcousticSourceSpec,
    ConfidenceLevel,
    Point3D,
    RayTracingConfig,
    compute_eyring_t60_s,
    compute_sabine_t60_s,
    extract_enclosure_and_seating_meshes,
    extract_receivers_from_sightline_scene,
    make_box_room_meshes,
    run_live_pachyderm_3d_simulation,
    trace_scene_3d,
)


def _uniform_mat(alpha: float) -> AcousticMaterial:
    return AcousticMaterial(
        material_id=f"QA_{int(round(alpha * 100))}",
        name=f"QA Uniform {alpha}",
        alpha=(alpha,) * 8,
        scattering=0.25,
        provenance=AcousticProvenance.VERIFIED_STANDARD,
        confidence=ConfidenceLevel.HIGH,
        standard_ref="QA uniform room test",
        source_archive="Phase A5 QA",
    )


class TestSystemIntegrationAndMcpCompat(unittest.TestCase):
    def test_mcp_server_backward_compatibility_and_rt60_agreement(self) -> None:
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schemas_dir = os.path.join(repo_root, "mcp_schemas")
        schema_names = sorted(
            os.path.splitext(f)[0]
            for f in os.listdir(schemas_dir)
            if f.endswith(".json")
        )
        self.assertEqual(len(schema_names), 13)
        self.assertIn("rhino_calculate_rt60", schema_names)
        self.assertIn("rhino_pachyderm_open_ui", schema_names)

        # Verify rhino_calculate_rt60 matches acoustics.compute_sabine_t60_s / compute_eyring_t60_s
        vol = 5000.0
        area = 2000.0
        absorp = {"Floor": 300.0, "Walls": 100.0}
        mcp_out = asyncio.run(mcp_server.rhino_calculate_rt60(vol, area, absorp))
        total_sabins = sum(absorp.values())
        py_sab = compute_sabine_t60_s(vol, total_sabins)
        py_eyr = compute_eyring_t60_s(vol, area, total_sabins / area)
        self.assertAlmostEqual(mcp_out["t60_sabine_seconds"], py_sab, places=2)
        self.assertAlmostEqual(mcp_out["t60_eyring_seconds"], py_eyr, places=2)

    def test_curved_sightline_to_3d_acoustics_end_to_end(self) -> None:
        sightline_repo = r"E:\course\03_Programming_Data\AI\Projects\rhino"
        added = False
        if os.path.isdir(os.path.join(sightline_repo, "sightline")) and sightline_repo not in sys.path:
            sys.path.insert(0, sightline_repo)
            added = True
        try:
            from sightline import build_curved_arena_fixture

            curved = build_curved_arena_fixture(num_rows=4, arc_sweep_deg=80.0, num_aisles=2, staggered=True)
            recs = extract_receivers_from_sightline_scene(curved, radius_m=0.50, sample_stride=6)
            meshes = extract_enclosure_and_seating_meshes(curved, ceiling_height_m=12.0)
            self.assertGreaterEqual(len(recs), 4)
            self.assertGreaterEqual(len(meshes), 8)
            src = AcousticSourceSpec("STAGE_TALKER", "Stage Talker", Point3D(0.0, -1.0, 2.0), sound_power_db_octaves=(84.0,) * 8)
            sc = AcousticScene3D("CURVED_QA_ARENA", "Curved Arena QA", meshes, (src,), recs)
            sim = trace_scene_3d(sc, RayTracingConfig(num_rays=250, max_order=10, cutoff_time_s=1.0))
            self.assertEqual(len(sim.receiver_results), len(recs))
            self.assertTrue(all(r.direct_arrival_time_s is not None for r in sim.receiver_results))
        finally:
            if added and sightline_repo in sys.path:
                sys.path.remove(sightline_repo)


@unittest.skipUnless(
    os.environ.get("RUN_LIVE_RHINO_TESTS") == "1",
    "Set RUN_LIVE_RHINO_TESTS=1 with active Rhino 9 bridge on 9888 to run live QA comparison.",
)
class TestLiveCrossEngineComparisonQA(unittest.TestCase):
    def test_pure_python_vs_pachyderm_3d_shoebox_consistency(self) -> None:
        lx, wy, hz = 12.0, 10.0, 6.0
        vol = lx * wy * hz
        area = 2.0 * (lx * wy + lx * hz + wy * hz)
        eyr_t60 = compute_eyring_t60_s(vol, area, 0.20)

        meshes = make_box_room_meshes(lx, wy, hz, default_material=_uniform_mat(0.20))
        src = AcousticSourceSpec("QA_SRC", "QA Source", Point3D(3.0, 5.0, 2.0), sound_power_db_octaves=(85.0,) * 8)
        rec = AcousticReceiverSpec("QA_REC", "QA Receiver", Point3D(8.5, 5.0, 1.5), radius_m=0.75)
        scene = AcousticScene3D("QA_SHOEBOX_3D", "QA Shoebox", meshes, (src,), (rec,), ambient_noise_db=AMBIENT_NOISE_SPECTRA["NC30_QUIET"])

        py_sim = trace_scene_3d(scene, RayTracingConfig(num_rays=800, max_order=25, cutoff_time_s=1.5, sample_rate_hz=1000))
        py_rr = py_sim.receiver_results[0]
        assert py_rr.etc_report is not None and py_rr.etc_report.t30_mid_s is not None

        client = RhinoClient(timeout=180.0)
        pach_sim = run_live_pachyderm_3d_simulation(client, scene, ray_count=100, cutoff_time_ms=1500.0, sample_rate_hz=1000)
        pach_rr = pach_sim["receivers"][0]

        self.assertFalse(py_rr.direct_occluded_by_source["QA_SRC"])
        self.assertTrue(pach_rr["direct_clear_by_source"]["QA_SRC"])
        self.assertIsNotNone(pach_rr["t30_mid_s"])
        # Both independent 3D geometric engines track analytical Eyring T60 cleanly within <= 30%
        self.assertLess(abs(py_rr.etc_report.t30_mid_s - eyr_t60) / eyr_t60, 0.30)
        self.assertLess(abs(pach_rr["t30_mid_s"] - eyr_t60) / eyr_t60, 0.30)


if __name__ == "__main__":
    unittest.main()
