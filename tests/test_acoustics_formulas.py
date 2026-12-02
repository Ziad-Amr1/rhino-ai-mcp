"""Comprehensive unit, edge-case, and archived-benchmark tests for Phase A1 acoustics."""

import dataclasses
import math
import unittest

from acoustics import (
    AMBIENT_NOISE_SPECTRA,
    BASE_ARCHITECTURAL_MATERIALS,
    MATERIAL_CATALOG,
    OCTAVE_BANDS,
    REVERSIBLE_ACOUSTIC_TREATMENTS,
    WORSHIPPER_ABSORPTION_PHASE3_SABINS,
    AcousticEnvironment,
    AcousticMaterial,
    AcousticProvenance,
    CalculationMethodology,
    ConfidenceLevel,
    OccupancySpec,
    RoomAcousticSpec,
    SurfaceAssignment,
    apply_conservative_bounds,
    build_mosque_reference_room_spec,
    compute_critical_distance_m,
    compute_diffuse_clarity_c50_c80_d50,
    compute_eyring_t60_s,
    compute_mean_free_path_m,
    compute_millington_sette_t60_s,
    compute_peutz_alcons_percent,
    compute_room_constant_m2,
    compute_sabine_t60_s,
    compute_weighted_spl_db,
    encode_pachyderm_absorption_code,
    evaluate_nc_rating,
    format_pachyderm_material_entry,
    get_material,
    run_material_sensitivity_study,
    solve_analytical_room_acoustics,
)


class TestAcousticsModelsAndValidation(unittest.TestCase):
    def test_material_immutability_and_scalar_scattering(self) -> None:
        mat = get_material("MAT_MARBLE_POLISHED")
        self.assertEqual(len(mat.alpha), 8)
        self.assertEqual(len(mat.scattering), 8)
        self.assertTrue(all(abs(s - 0.05) < 1e-12 for s in mat.scattering))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            mat.name = "Modified"  # type: ignore[misc]

    def test_rejects_nan_inf_bool_negative_and_out_of_range(self) -> None:
        valid_alpha = (0.1,) * 8
        with self.assertRaises(ValueError):
            AcousticMaterial(
                material_id="BAD_NAN",
                name="Bad",
                alpha=(float("nan"),) + (0.1,) * 7,
                scattering=0.1,
                provenance=AcousticProvenance.PROVISIONAL,
                confidence=ConfidenceLevel.LOW,
                standard_ref="N/A",
                source_archive="test",
            )
        with self.assertRaises(ValueError):
            AcousticMaterial(
                material_id="BAD_ALPHA_GT1",
                name="Bad",
                alpha=(1.05,) + (0.1,) * 7,
                scattering=0.1,
                provenance=AcousticProvenance.PROVISIONAL,
                confidence=ConfidenceLevel.LOW,
                standard_ref="N/A",
                source_archive="test",
            )
        with self.assertRaises(ValueError):
            AcousticMaterial(
                material_id="BAD_LEN",
                name="Bad",
                alpha=(0.1, 0.2),
                scattering=0.1,
                provenance=AcousticProvenance.PROVISIONAL,
                confidence=ConfidenceLevel.LOW,
                standard_ref="N/A",
                source_archive="test",
            )
        with self.assertRaises(ValueError):
            OccupancySpec(
                label="BoolCount",
                occupant_count=True,  # type: ignore[arg-type]
                absorption_per_person_sabins=(0.4,) * 8,
            )
        with self.assertRaises(ValueError):
            SurfaceAssignment("S1", get_material("MAT_MARBLE_POLISHED"), area_m2=-10.0)
        with self.assertRaises(ValueError):
            RoomAcousticSpec("R1", "EmptySurfaces", volume_m3=1000.0, surfaces=())
        with self.assertRaises(ValueError):
            compute_sabine_t60_s(volume_m3=float("inf"), total_absorption_sabins=10.0)
        with self.assertRaises(ValueError):
            compute_eyring_t60_s(volume_m3=100.0, total_surface_area_m2=100.0, mean_alpha=1.0)
        with self.assertRaises(ValueError):
            compute_millington_sette_t60_s(100.0, [(50.0, 1.0)])
        with self.assertRaises(ValueError):
            compute_weighted_spl_db(valid_alpha, weighting="Q")
        with self.assertRaises(ValueError):
            AcousticEnvironment(relative_humidity_pct=120.0)


class TestMaterialCatalogAndBounds(unittest.TestCase):
    def test_pach_codes_and_provenance_complete(self) -> None:
        expected_codes = {
            "MAT_MARBLE_POLISHED": "0101010102020303",
            "MAT_LIMESTONE_MASONRY": "0202020304050505",
            "MAT_PLASTER_LIME": "0202020304040505",
            "MAT_PRAYER_CARPET": "0510203550606565",
            "MAT_GLAZING_8MM": "1818060403020202",
            "MAT_WOOD_HEAVY": "1414100808070606",
        }
        self.assertEqual(len(BASE_ARCHITECTURAL_MATERIALS), 6)
        self.assertEqual(len(REVERSIBLE_ACOUSTIC_TREATMENTS), 4)
        self.assertEqual(len(MATERIAL_CATALOG), 10)

        for mid, expected in expected_codes.items():
            mat = get_material(mid)
            self.assertEqual(mat.pach_code, expected)
            self.assertTrue(format_pachyderm_material_entry(mat).endswith(f":{expected}"))
            self.assertTrue(bool(mat.source_archive))
            self.assertTrue(bool(mat.standard_ref))

        self.assertEqual(encode_pachyderm_absorption_code((1.0,) * 8), "99" * 8)

    def test_conservative_bounds_preserve_verified_lab_and_reduce_provisional(self) -> None:
        curtains = get_material("TREAT_ACOUSTIC_CURTAINS")
        self.assertEqual(curtains.provenance, AcousticProvenance.VERIFIED_LAB)
        curtains_bounded = apply_conservative_bounds(curtains, reduction_fraction=0.15)
        self.assertIs(curtains_bounded, curtains)

        baffles = get_material("TREAT_SUSPENDED_BAFFLES")
        self.assertEqual(baffles.provenance, AcousticProvenance.PROVISIONAL)
        baffles_bounded = apply_conservative_bounds(baffles, reduction_fraction=0.15, round_digits=2)
        self.assertEqual(baffles_bounded.provenance, AcousticProvenance.CONSERVATIVE_BOUND)
        self.assertEqual(baffles_bounded.confidence, ConfidenceLevel.LOW)
        # Check exact IEEE-754 0.85x scaling against run_phase3_2_comparative_evaluations.py line 115
        # [0.10, 0.25, 0.55, 0.85, 0.95, 0.95, 0.90, 0.85] * 0.85 -> 0.09 at 63Hz (0.085 rounded), 0.47, 0.72, 0.81
        self.assertAlmostEqual(baffles_bounded.alpha[0], 0.09, places=2)
        self.assertAlmostEqual(baffles_bounded.alpha[2], 0.47, places=2)
        self.assertAlmostEqual(baffles_bounded.alpha[3], 0.72, places=2)
        self.assertAlmostEqual(baffles_bounded.alpha[4], 0.81, places=2)


class TestAnalyticalFormulas(unittest.TestCase):
    def test_individual_formulas_and_jensen_inequality(self) -> None:
        v = 10000.0
        s = 3000.0
        self.assertAlmostEqual(compute_mean_free_path_m(v, s), (4.0 * v) / s, places=9)

        # Heterogeneous room: 500 m2 at alpha=0.80, 2500 m2 at alpha=0.04
        # a_tot = 400 + 100 = 500, alpha_bar = 500/3000 = 1/6
        alpha_bar = 500.0 / 3000.0
        t_sab = compute_sabine_t60_s(v, 500.0)
        t_eyr = compute_eyring_t60_s(v, s, alpha_bar)
        t_ms = compute_millington_sette_t60_s(v, [(500.0, 0.80), (2500.0, 0.04)])
        self.assertGreater(t_sab, t_eyr)
        self.assertGreater(t_eyr, t_ms)

        r_const = compute_room_constant_m2(s, alpha_bar)
        self.assertAlmostEqual(r_const, 3000.0 * alpha_bar / (1.0 - alpha_bar), places=6)
        rc = compute_critical_distance_m(r_const, directivity_q=2.0)
        self.assertAlmostEqual(rc, math.sqrt(2.0 * r_const / (16.0 * math.pi)), places=9)

        c50, c80, d50 = compute_diffuse_clarity_c50_c80_d50(2.0)
        self.assertLess(c50, c80)
        self.assertAlmostEqual(d50, 100.0 * (10 ** (c50 / 10.0)) / (1.0 + 10 ** (c50 / 10.0)), places=6)

        alcons = compute_peutz_alcons_percent(distance_m=15.0, rt60_mid_s=2.0, volume_m3=v, directivity_q=2.0)
        self.assertAlmostEqual(alcons, (200.0 * 225.0 * 4.0) / (v * 2.0), places=6)

    def test_weighted_spl_and_nc_rating(self) -> None:
        # Pure 1000 Hz tone at 60 dB (-inf else -> approximate via negligible levels) has A=C=Z=60 dB
        tone_1k = (-200.0, -200.0, -200.0, -200.0, 60.0, -200.0, -200.0, -200.0)
        self.assertAlmostEqual(compute_weighted_spl_db(tone_1k, "A"), 60.0, places=6)
        self.assertAlmostEqual(compute_weighted_spl_db(tone_1k, "C"), 60.0, places=6)
        self.assertAlmostEqual(compute_weighted_spl_db(tone_1k, "Z"), 60.0, places=6)

        # Ambient spectra from archive should match documented NC ratings
        self.assertEqual(evaluate_nc_rating(AMBIENT_NOISE_SPECTRA["CITADEL_TRAFFIC_NC35"]), 35)
        self.assertEqual(evaluate_nc_rating(AMBIENT_NOISE_SPECTRA["NC30_QUIET"]), 30)
        self.assertEqual(evaluate_nc_rating(AMBIENT_NOISE_SPECTRA["NC35_ARCHIVE"]), 35)
        self.assertEqual(evaluate_nc_rating(AMBIENT_NOISE_SPECTRA["NC38_SEMI_OCCUPIED"]), 40)
        self.assertEqual(evaluate_nc_rating(AMBIENT_NOISE_SPECTRA["NC42_FULLY_OCCUPIED"]), 45)


class TestArchivedBenchmarkRegressionAndIntegration(unittest.TestCase):
    def test_mosque_unoccupied_reproduces_archived_json_benchmark(self) -> None:
        room = build_mosque_reference_room_spec("unoccupied")
        res = solve_analytical_room_acoustics(room)

        self.assertEqual(res.methodology, CalculationMethodology.DIFFUSE_FIELD_ANALYTICAL)
        self.assertFalse(res.is_3d_ray_tracing)
        self.assertAlmostEqual(res.mean_free_path_m, (4.0 * 39840.0) / 11450.0, places=4)
        self.assertEqual(len(res.bands), len(OCTAVE_BANDS))

        by_freq = {b.frequency_hz: b for b in res.bands}
        # Compare directly against project-archive/reports/mosque_full_acoustic_calculations.json
        self.assertAlmostEqual(by_freq[63].surface_absorption_sabins, 311.31, places=2)
        self.assertAlmostEqual(by_freq[63].air_absorption_4mv_sabins, 3.98, places=2)
        self.assertAlmostEqual(by_freq[63].t60_sabine_s, 20.34, places=2)
        self.assertAlmostEqual(by_freq[63].t60_eyring_s, 20.07, places=2)
        self.assertAlmostEqual(by_freq[63].room_constant_m2, 320.0, delta=0.15)
        self.assertAlmostEqual(by_freq[63].critical_distance_m, 4.72, places=2)

        self.assertAlmostEqual(by_freq[500].surface_absorption_sabins, 827.17, places=2)
        self.assertAlmostEqual(by_freq[500].air_absorption_4mv_sabins, 87.65, places=2)
        self.assertAlmostEqual(by_freq[500].t60_sabine_s, 7.01, places=2)
        self.assertAlmostEqual(by_freq[500].t60_eyring_s, 6.78, places=2)
        self.assertAlmostEqual(by_freq[500].room_constant_m2, 891.6, delta=0.15)
        self.assertAlmostEqual(by_freq[500].critical_distance_m, 7.88, places=2)

        self.assertAlmostEqual(by_freq[1000].surface_absorption_sabins, 1169.62, places=2)
        self.assertAlmostEqual(by_freq[1000].air_absorption_4mv_sabins, 175.30, places=2)
        self.assertAlmostEqual(by_freq[1000].t60_sabine_s, 4.77, places=2)
        self.assertAlmostEqual(by_freq[1000].t60_eyring_s, 4.55, places=2)
        self.assertAlmostEqual(by_freq[1000].room_constant_m2, 1302.7, delta=0.25)
        self.assertAlmostEqual(by_freq[1000].critical_distance_m, 9.52, places=2)

    def test_occupancy_modes_and_sensitivity_study(self) -> None:
        empty = solve_analytical_room_acoustics(build_mosque_reference_room_spec("unoccupied"))
        semi = solve_analytical_room_acoustics(build_mosque_reference_room_spec("semi_occupied"))
        full = solve_analytical_room_acoustics(build_mosque_reference_room_spec("fully_occupied"))

        # More occupants strictly reduces mid-frequency reverberation time
        self.assertGreater(empty.rt60_mid_eyring_s, semi.rt60_mid_eyring_s)
        self.assertGreater(semi.rt60_mid_eyring_s, full.rt60_mid_eyring_s)
        self.assertLess(empty.diffuse_c50_mid_db, full.diffuse_c50_mid_db)

        # Also test Scenario E with per_person_footprint + dual-face baffles + sensitivity bounds
        surfaces = (
            SurfaceAssignment("CARPET", get_material("TREAT_ENHANCED_CARPET"), 1681.0),
            SurfaceAssignment("PANELS", get_material("TREAT_PERF_WOOD_PANELS"), 550.0),
            SurfaceAssignment("CURTAINS", get_material("TREAT_ACOUSTIC_CURTAINS"), 480.0),
            SurfaceAssignment("BAFFLES", get_material("TREAT_SUSPENDED_BAFFLES"), 380.0, effective_area_multiplier=2.0),
            SurfaceAssignment("MARBLE", get_material("MAT_MARBLE_POLISHED"), 2090.0),
            SurfaceAssignment("LIMESTONE", get_material("MAT_LIMESTONE_MASONRY"), 2980.0),
            SurfaceAssignment("PLASTER", get_material("MAT_PLASTER_LIME"), 2870.0),
            SurfaceAssignment("GLAZING", get_material("MAT_GLAZING_8MM"), 320.0),
            SurfaceAssignment("WOOD", get_material("MAT_WOOD_HEAVY"), 99.0),
        )
        occ_fp = OccupancySpec(
            label="Fully Occupied (Footprint Mode)",
            occupant_count=1200,
            absorption_per_person_sabins=WORSHIPPER_ABSORPTION_PHASE3_SABINS,
            covered_surface_id="CARPET",
            footprint_m2_per_person=0.85,
            deduction_mode="per_person_footprint",
        )
        scen_e = RoomAcousticSpec(
            room_id="SCENARIO_E_TEST",
            name="Scenario E Mixed Provenance",
            volume_m3=39840.0,
            surfaces=surfaces,
            total_surface_area_m2=11450.0,
            occupancy=occ_fp,
        )
        sens = run_material_sensitivity_study(scen_e, reduction_fraction=0.15)
        self.assertIn("TREAT_ACOUSTIC_CURTAINS", sens.unchanged_material_ids)
        self.assertIn("TREAT_SUSPENDED_BAFFLES", sens.adjusted_material_ids)
        self.assertGreater(sens.delta_rt60_mid_eyring_s, 0.0)


if __name__ == "__main__":
    unittest.main()
