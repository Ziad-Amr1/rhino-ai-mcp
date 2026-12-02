"""Tests for Phase A3 genuine 3D BVH ray tracing, ISM, occlusion, and Sightline integration."""

import math
import os
import sys
import unittest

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
    Vector3D,
    align_loudspeaker_delays,
    build_acoustic_bvh,
    cast_acoustic_ray,
    compute_directional_attenuation_db,
    compute_eyring_t60_s,
    compute_haas_delay_ms,
    extract_enclosure_and_seating_meshes,
    extract_receivers_from_sightline_scene,
    make_box_room_meshes,
    make_obstacle_box_mesh,
    trace_scene_3d,
)


def _uniform_material(alpha_val: float, scattering_val: float = 0.25) -> AcousticMaterial:
    return AcousticMaterial(
        material_id=f"UNIF_{int(round(alpha_val * 100)):02d}",
        name=f"Uniform {alpha_val:.2f}",
        alpha=(alpha_val,) * 8,
        scattering=scattering_val,
        provenance=AcousticProvenance.VERIFIED_STANDARD,
        confidence=ConfidenceLevel.HIGH,
        standard_ref="Synthetic uniform boundary test",
        source_archive="Phase A3 unit test",
    )


class TestGeometryAndRayTracing3D(unittest.TestCase):
    def test_shoebox_3d_ray_tracing_tracks_eyring_and_absorption_sensitivity(self) -> None:
        lx, wy, hz = 12.0, 10.0, 6.0
        vol = lx * wy * hz
        area = 2.0 * (lx * wy + lx * hz + wy * hz)

        src = AcousticSourceSpec(
            source_id="SRC_STAGE",
            name="Omni Stage Source",
            position=Point3D(3.0, 5.0, 2.0),
            sound_power_db_octaves=(85.0,) * 8,
        )
        rec = AcousticReceiverSpec(
            receiver_id="REC_AUD",
            name="Audience Receiver",
            position=Point3D(8.5, 5.0, 1.5),
            radius_m=0.80,
        )

        meshes_low = make_box_room_meshes(lx, wy, hz, default_material=_uniform_material(0.20, 0.30))
        scene_low = AcousticScene3D(
            scene_id="SHOEBOX_A20",
            name="Shoebox 0.20",
            meshes=meshes_low,
            sources=(src,),
            receivers=(rec,),
            ambient_noise_db=AMBIENT_NOISE_SPECTRA["NC30_QUIET"],
        )
        res_low = trace_scene_3d(
            scene_low,
            RayTracingConfig(num_rays=900, max_order=30, cutoff_time_s=2.5, sample_rate_hz=1000),
        )
        self.assertTrue(res_low.is_3d_ray_tracing)
        self.assertEqual(res_low.methodology, "PURE_PYTHON_3D_RAY_TRACING")
        self.assertGreater(res_low.total_ray_bounces, 5000)

        r_low = res_low.receiver_results[0]
        self.assertFalse(r_low.direct_occluded_by_source["SRC_STAGE"])
        self.assertGreaterEqual(r_low.image_source_hits_order1, 4)
        self.assertGreater(r_low.monte_carlo_hits, 20)
        assert r_low.etc_report is not None
        t30_low = r_low.etc_report.t30_mid_s
        self.assertIsNotNone(t30_low)
        eyr_low = compute_eyring_t60_s(vol, area, 0.20)
        assert t30_low is not None
        self.assertLess(abs(t30_low - eyr_low) / eyr_low, 0.25)

        # Increase wall absorption to 0.45 -> ray-traced T30 and SPL must strictly drop
        meshes_hi = make_box_room_meshes(lx, wy, hz, default_material=_uniform_material(0.45, 0.30))
        scene_hi = AcousticScene3D(
            scene_id="SHOEBOX_A45",
            name="Shoebox 0.45",
            meshes=meshes_hi,
            sources=(src,),
            receivers=(rec,),
            ambient_noise_db=AMBIENT_NOISE_SPECTRA["NC30_QUIET"],
        )
        res_hi = trace_scene_3d(
            scene_hi,
            RayTracingConfig(num_rays=900, max_order=30, cutoff_time_s=2.0, sample_rate_hz=1000),
        )
        r_hi = res_hi.receiver_results[0]
        assert r_hi.etc_report is not None and r_hi.etc_report.t30_mid_s is not None
        self.assertLess(r_hi.etc_report.t30_mid_s, t30_low)
        self.assertLess(r_hi.spl_a_dba, r_low.spl_a_dba)

    def test_3d_barrier_occlusion_and_image_source_path_geometry(self) -> None:
        lx, wy, hz = 12.0, 10.0, 6.0
        wall_mat = _uniform_material(0.15, 0.05)
        barrier = make_obstacle_box_mesh(
            "BARRIER_CENTER",
            Point3D(5.5, 2.0, 0.0),
            Point3D(6.0, 8.0, 4.5),
            _uniform_material(0.90, 0.05),
        )
        meshes = make_box_room_meshes(lx, wy, hz, default_material=wall_mat) + (barrier,)
        src = AcousticSourceSpec("S1", "Left Source", Point3D(2.0, 5.0, 1.5), sound_power_db_octaves=(82.0,) * 8)
        rec = AcousticReceiverSpec("R1", "Behind Barrier", Point3D(9.5, 5.0, 1.5), radius_m=0.60)
        scene = AcousticScene3D("OCCLUDED_ROOM", "Barrier Room", meshes, (src,), (rec,))

        res = trace_scene_3d(scene, RayTracingConfig(num_rays=400, max_order=12, cutoff_time_s=1.2))
        rr = res.receiver_results[0]
        self.assertTrue(rr.direct_occluded_by_source["S1"])

        # Verify BVH hit directly stops on barrier face x=5.5
        bvh = build_acoustic_bvh(meshes)
        hit = cast_acoustic_ray(src.position, Vector3D(1.0, 0.0, 0.0), bvh, meshes)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit.mesh_id, "BARRIER_CENTER")
        self.assertAlmostEqual(hit.point.x_m, 5.5, places=6)

        # Verify recorded 1st-order ISM paths satisfy exact mirror distance
        ism_paths = [p for p in res.sample_reflection_paths if p.path_kind == "IMAGE_SOURCE_O1"]
        self.assertGreater(len(ism_paths), 0)
        p = ism_paths[0]
        self.assertEqual(len(p.points), 3)
        d_seg = (
            math.sqrt(
                (p.points[1].x_m - p.points[0].x_m) ** 2
                + (p.points[1].y_m - p.points[0].y_m) ** 2
                + (p.points[1].z_m - p.points[0].z_m) ** 2
            )
            + math.sqrt(
                (p.points[2].x_m - p.points[1].x_m) ** 2
                + (p.points[2].y_m - p.points[1].y_m) ** 2
                + (p.points[2].z_m - p.points[1].z_m) ** 2
            )
        )
        self.assertAlmostEqual(d_seg, p.total_length_m, places=6)

    def test_electroacoustics_haas_delays_and_directivity(self) -> None:
        ref = Point3D(0.0, 0.0, 1.5)
        spk = AcousticSourceSpec(
            "PA_1",
            "Delay Ring 1",
            Point3D(0.0, 17.16, 3.0),
            aim_direction=Vector3D(0.0, 0.5, -0.5),
            vertical_dispersion_deg=20.0,
        )
        d_ms = compute_haas_delay_ms(spk.position, ref, speed_of_sound_m_s=343.2, haas_offset_ms=7.0)
        self.assertGreater(d_ms, 56.0)
        aligned = align_loudspeaker_delays((spk,), ref)
        self.assertAlmostEqual(aligned[0].delay_ms, d_ms, places=6)
        on_axis = compute_directional_attenuation_db(spk.position, spk.aim_direction, Point3D(0.0, 19.0, 1.16), 20.0, 90.0)
        off_axis = compute_directional_attenuation_db(spk.position, spk.aim_direction, Point3D(0.0, 17.16, 10.0), 20.0, 90.0)
        self.assertLess(on_axis, off_axis)

    def test_sightline_to_acoustics_bridge_integration(self) -> None:
        # Test with real SightlineScenePlan when sibling primary repo sightline package is importable
        sightline_repo = r"E:\course\03_Programming_Data\AI\Projects\rhino"
        added = False
        if os.path.isdir(os.path.join(sightline_repo, "sightline")) and sightline_repo not in sys.path:
            sys.path.insert(0, sightline_repo)
            added = True
        try:
            from sightline import build_vertical_slice_fixture

            sl_scene = build_vertical_slice_fixture(num_rows=3, target_c_value_m=0.15)
            recs = extract_receivers_from_sightline_scene(sl_scene, radius_m=0.45, sample_stride=4)
            meshes = extract_enclosure_and_seating_meshes(sl_scene, ceiling_height_m=10.0)
            self.assertEqual(len(recs), 6)
            self.assertGreaterEqual(len(meshes), 10)

            src = AcousticSourceSpec(
                "STAGE_VOICE",
                "Stage Center",
                Point3D(0.0, -1.0, 2.2),
                sound_power_db_octaves=(82.0,) * 8,
            )
            ac_scene = AcousticScene3D("SIGHTLINE_ACOUSTIC_COUPLING", "Coupled Arena", meshes, (src,), recs)
            sim = trace_scene_3d(ac_scene, RayTracingConfig(num_rays=300, max_order=10, cutoff_time_s=1.0))
            self.assertEqual(len(sim.receiver_results), 6)
            self.assertTrue(all(r.direct_arrival_time_s is not None for r in sim.receiver_results))
        finally:
            if added and sightline_repo in sys.path:
                sys.path.remove(sightline_repo)


if __name__ == "__main__":
    unittest.main()
