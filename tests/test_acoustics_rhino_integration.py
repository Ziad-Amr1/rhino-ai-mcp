"""Tests for Phase A4 Rhino 9 sync, geometry ingestion, live Pachyderm 3D, and Grasshopper."""

import os
import py_compile
import subprocess
import tempfile
import unittest

import rhino3dm

from rhino_client import RhinoClient
from acoustics import (
    AMBIENT_NOISE_SPECTRA,
    AcousticMaterial,
    AcousticProvenance,
    AcousticReceiverSpec,
    AcousticScene3D,
    AcousticSourceSpec,
    AcousticSyncPolicy,
    ConfidenceLevel,
    Point3D,
    RayTracingConfig,
    build_acoustic_render_manifest,
    clear_managed_acoustics,
    export_acoustics_to_3dm,
    generate_ghpython_pachyderm_script,
    get_material,
    ingest_rhino_acoustic_scene,
    inspect_live_grasshopper_and_pachyderm,
    make_box_room_meshes,
    make_obstacle_box_mesh,
    run_live_pachyderm_3d_simulation,
    sync_acoustics_to_live_rhino,
    trace_scene_3d,
)


def _uniform_mat(alpha: float) -> AcousticMaterial:
    return AcousticMaterial(
        material_id=f"U_{int(round(alpha * 100))}",
        name=f"Uniform {alpha}",
        alpha=(alpha,) * 8,
        scattering=0.25,
        provenance=AcousticProvenance.VERIFIED_STANDARD,
        confidence=ConfidenceLevel.HIGH,
        standard_ref="Test",
        source_archive="Phase A4 test",
    )


def _sample_scene(plan_id: str = "acoustics_a4_test") -> AcousticScene3D:
    meshes = make_box_room_meshes(12.0, 10.0, 6.0, default_material=_uniform_mat(0.20)) + (
        make_obstacle_box_mesh("BARRIER_1", Point3D(5.7, 2.0, 0.0), Point3D(6.0, 8.0, 4.0), _uniform_mat(0.85)),
    )
    sources = (
        AcousticSourceSpec("SRC_1", "Source 1", Point3D(2.5, 5.0, 1.8), sound_power_db_octaves=(84.0,) * 8),
    )
    receivers = (
        AcousticReceiverSpec("REC_CLEAR", "Clear", Point3D(2.5, 8.5, 1.5), radius_m=0.65),
        AcousticReceiverSpec("REC_BLOCKED", "Blocked", Point3D(9.5, 5.0, 1.5), radius_m=0.65),
    )
    return AcousticScene3D(
        scene_id=plan_id,
        name="A4 3D Test Room",
        meshes=meshes,
        sources=sources,
        receivers=receivers,
        ambient_noise_db=AMBIENT_NOISE_SPECTRA["NC30_QUIET"],
    )


class TestOfflineRhinoAcousticsAndRuntimeCompat(unittest.TestCase):
    def test_manifest_offline_3dm_export_and_protected_refusal(self) -> None:
        scene = _sample_scene("offline_a4")
        sim = trace_scene_3d(scene, RayTracingConfig(num_rays=200, max_order=10, cutoff_time_s=1.0))
        manifest = build_acoustic_render_manifest(scene, sim_result=sim)
        self.assertGreater(len(manifest["items"]), 10)
        hm_items = [it for it in manifest["items"] if it["category"] == "HEATMAP_MESH"]
        self.assertEqual(len(hm_items), 1)
        self.assertGreater(len(hm_items[0]["vertex_colors"]), 0)

        with self.assertRaises(PermissionError):
            build_acoustic_render_manifest(scene, save_path="C:\\temp\\Untitled.3dm")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_3dm = os.path.join(tmpdir, "test_acoustics.3dm")
            exp = export_acoustics_to_3dm(scene, out_3dm, sim_result=sim)
            self.assertEqual(exp["total_objects"], len(manifest["items"]))
            doc = rhino3dm.File3dm.Read(out_3dm)
            self.assertIsNotNone(doc)
            self.assertEqual(len(doc.Objects), len(manifest["items"]))

    def test_ghpython_script_and_runners_compile_in_rhino_runtimes(self) -> None:
        scene = _sample_scene("gh_test")
        gh_code = generate_ghpython_pachyderm_script(scene, ray_count=500, cutoff_time_ms=1200.0)
        self.assertIn("Pachyderm_Acoustic_Universal", gh_code)

        runners_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "acoustics", "rhino_runners")
        runner_files = [
            os.path.join(runners_dir, f)
            for f in os.listdir(runners_dir)
            if f.endswith(".py") and f != "__init__.py"
        ]
        self.assertEqual(len(runner_files), 3)

        for rf in runner_files:
            py_compile.compile(rf, doraise=True)

        # Verify against actual Rhino 9 IronPython 2.7 and CPython 3.13 runtimes if present
        ipy_dll = r"C:\Users\Tarek\.rhinocode\py27-rh9\ipy\IronPython.dll"
        py313 = r"C:\Users\Tarek\.rhinocode\py313-rh9\python.exe"
        if os.path.isfile(py313):
            for rf in runner_files:
                proc = subprocess.run([py313, "-m", "py_compile", rf], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, msg=f"CPython 3.13 compile failed for {rf}: {proc.stderr}")
        if os.path.isfile(ipy_dll):
            ipy_check = (
                "import clr\n"
                f"clr.AddReference(r'{ipy_dll}')\n"
                "from IronPython.Hosting import Python\n"
                "eng = Python.CreateEngine()\n"
                + "\n".join([f"eng.CreateScriptSourceFromFile(r'{rf}').Compile()" for rf in runner_files])
                + "\nprint('IRONPYTHON_COMPILE_OK')\n"
            )
            with tempfile.NamedTemporaryFile("w", suffix="_ipy.py", delete=False, encoding="utf-8") as tmp:
                tmp.write(ipy_check)
                tmp_path = tmp.name
            try:
                import sys

                proc = subprocess.run([sys.executable, tmp_path], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, msg=f"IronPython compile error: {proc.stderr or proc.stdout}")
                self.assertIn("IRONPYTHON_COMPILE_OK", proc.stdout)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)


@unittest.skipUnless(
    os.environ.get("RUN_LIVE_RHINO_TESTS") == "1",
    "Set RUN_LIVE_RHINO_TESTS=1 with active Rhino 9 bridge on 9888 to run live tests.",
)
class TestLiveRhinoPachydermAndGrasshopper(unittest.TestCase):
    def test_live_sync_ingest_real_pachyderm_3d_and_grasshopper(self) -> None:
        client = RhinoClient(timeout=180.0)
        plan_id = "live_acoustics_a4_test"
        scene = _sample_scene(plan_id)
        sim = trace_scene_3d(scene, RayTracingConfig(num_rays=300, max_order=12, cutoff_time_s=1.2))

        try:
            # 1. Grasshopper & PachydermGH live check
            gh = inspect_live_grasshopper_and_pachyderm(client)
            self.assertGreaterEqual(gh["pachyderm_gh_component_count"], 80)

            # 2. Idempotent live Rhino 9 sync (meshes + sources + receivers + heatmap + rays)
            s1 = sync_acoustics_to_live_rhino(
                client,
                scene,
                sim_result=sim,
                policy=AcousticSyncPolicy(allow_non_empty_unmanaged=True),
            )
            self.assertTrue(s1.success, msg=s1.error)
            self.assertEqual(s1.unit_system, "Meters")
            self.assertGreater(s1.created_count, 0)

            s2 = sync_acoustics_to_live_rhino(
                client,
                scene,
                sim_result=sim,
                policy=AcousticSyncPolicy(allow_non_empty_unmanaged=True),
            )
            self.assertTrue(s2.success, msg=s2.error)
            self.assertEqual(s2.created_count, 0)
            self.assertEqual(s2.deleted_count, 0)
            self.assertEqual(s2.unchanged_count, s1.managed_total_after)

            # 3. Live geometry ingestion test: create a temporary Rhino Brep room object on a temp layer and ingest it
            ingest_layer = "AcousticIngestTestLayer"
            create_resp = client.execute_python(
                f"""
import Rhino, Rhino.Geometry as rg
idx = doc.Layers.FindByFullPath({ingest_layer!r}, -1)
if idx < 0:
    l = Rhino.DocObjects.Layer()
    l.Name = {ingest_layer!r}
    idx = doc.Layers.Add(l)
attrs = Rhino.DocObjects.ObjectAttributes()
attrs.LayerIndex = idx
attrs.Name = "INGESTED_BAFFLE_BREP"
brep = rg.Brep.CreateFromBox(rg.Box(rg.BoundingBox(rg.Point3d(4.0, 2.0, 0.0), rg.Point3d(4.4, 6.0, 3.0))))
gid = doc.Objects.AddBrep(brep, attrs)
result = str(gid)
"""
            )
            self.assertTrue(create_resp.get("success"), msg=str(create_resp))
            test_guid = str(create_resp["result"])
            try:
                ingested_scene = ingest_rhino_acoustic_scene(
                    client,
                    scene_id="ingested_test",
                    scene_name="Ingested Test",
                    layer_material_map={ingest_layer: get_material("TREAT_PERF_WOOD_PANELS")},
                    sources=scene.sources,
                    receivers=scene.receivers,
                    layer_full_paths=[ingest_layer],
                )
                self.assertEqual(len(ingested_scene.meshes), 1)
                self.assertEqual(ingested_scene.meshes[0].material.material_id, "TREAT_PERF_WOOD_PANELS")
                self.assertEqual(len(ingested_scene.meshes[0].triangles), 12)
            finally:
                client.execute_python(
                    f"import System\ndoc.Objects.Delete(System.Guid({test_guid!r}), True)\ndoc.Views.Redraw()\nresult=True"
                )

            # 4. Real Pachyderm 2.7.1.0 3D simulation inside live Rhino 9
            pachy = run_live_pachyderm_3d_simulation(
                client,
                scene,
                ray_count=80,
                cutoff_time_ms=1000.0,
                sample_rate_hz=1000,
            )
            self.assertTrue(pachy["is_3d_ray_tracing"])
            self.assertEqual(pachy["scene_polygons"], 24)
            by_id = {r["receiver_id"]: r for r in pachy["receivers"]}
            self.assertTrue(by_id["REC_CLEAR"]["direct_clear_by_source"]["SRC_1"])
            self.assertFalse(by_id["REC_BLOCKED"]["direct_clear_by_source"]["SRC_1"])
            self.assertIsNotNone(by_id["REC_CLEAR"]["t30_mid_s"])
            self.assertGreater(by_id["REC_CLEAR"]["c50_mid_db"], by_id["REC_BLOCKED"]["c50_mid_db"])

            # 5. Viewport capture check
            with tempfile.TemporaryDirectory() as tmpdir:
                cap_path = os.path.join(tmpdir, "acoustics_live_test.png")
                cap = client.capture_viewport(cap_path, 800, 600)
                self.assertTrue(cap.get("success"), msg=str(cap))
                self.assertTrue(os.path.isfile(cap_path))
                self.assertGreater(os.path.getsize(cap_path), 1024)
        finally:
            clear_managed_acoustics(client, plan_id)


if __name__ == "__main__":
    unittest.main()
