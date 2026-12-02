"""Tests for Phase A2 ISO 3382-1 / IEC 60268-16 metrics & Pachyderm 2.7.1.0 parity."""

import math
import os
import tempfile
import unittest

from acoustics import (
    AMBIENT_NOISE_SPECTRA,
    BASE_ARCHITECTURAL_MATERIALS,
    OCTAVE_BANDS,
    compare_metrics_with_pachyderm,
    compute_clarity_db,
    compute_definition_pct,
    compute_edt_s,
    compute_t20_s,
    compute_t30_s,
    discover_pachyderm_installation,
    evaluate_etc_metrics,
    schroeder_backward_integration,
    sync_materials_to_pachyderm_library,
)


def _synthetic_exponential_etc(
    sample_rate_hz: int,
    duration_s: float,
    t60_s: float,
    start_time_s: float = 0.0,
) -> list[float]:
    n = int(sample_rate_hz * duration_s)
    idx0 = int(round(start_time_s * sample_rate_hz))
    arr = [0.0] * n
    for i in range(idx0, n):
        t = (i - idx0) / float(sample_rate_hz)
        arr[i] = math.exp(-13.815510557964274 * t / t60_s)
    return arr


class TestMetricsPurePython(unittest.TestCase):
    def test_schroeder_t20_t30_edt_clarity_and_definition(self) -> None:
        fs = 2000
        etc = _synthetic_exponential_etc(fs, duration_s=3.0, t60_s=1.2, start_time_s=0.05)
        trimmed = etc[int(round(0.05 * fs)) :]
        sch = schroeder_backward_integration(trimmed, normalize=True)
        self.assertAlmostEqual(sch[0], 1.0, places=9)
        self.assertAlmostEqual(compute_t20_s(sch, fs) or 0.0, 1.2, delta=0.02)
        self.assertAlmostEqual(compute_t30_s(sch, fs) or 0.0, 1.2, delta=0.02)
        self.assertAlmostEqual(compute_edt_s(sch, fs) or 0.0, 1.2, delta=0.02)

        c50 = compute_clarity_db(etc, fs, window_s=0.05, start_time_s=0.05)
        c80 = compute_clarity_db(etc, fs, window_s=0.08, start_time_s=0.05)
        d50 = compute_definition_pct(etc, fs, window_s=0.05, start_time_s=0.05)
        self.assertGreater(c80, c50)
        self.assertAlmostEqual(d50, 100.0 * (10 ** (c50 / 10.0)) / (1.0 + 10 ** (c50 / 10.0)), places=4)

    def test_invalid_inputs_rejected(self) -> None:
        with self.assertRaises(ValueError):
            schroeder_backward_integration([])
        with self.assertRaises(ValueError):
            schroeder_backward_integration([0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            compute_clarity_db([1.0, float("nan")], 1000)
        with self.assertRaises(ValueError):
            evaluate_etc_metrics([[1.0, 0.5]], 1000)


class TestPachydermBridgeAndNumericalParity(unittest.TestCase):
    def test_discovers_installed_pachyderm_2_7_1_and_syncs_library_safely(self) -> None:
        info = discover_pachyderm_installation()
        self.assertIsNotNone(info)
        assert info is not None
        self.assertTrue(os.path.isfile(info.universal_dll_path))
        self.assertNotIn("2.7.0.0", info.package_dir)

        mats = list(BASE_ARCHITECTURAL_MATERIALS.values())[:2]
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
            tmp.write("Existing Material:0101010101010101\n")
            tmp_path = tmp.name
        try:
            dry = sync_materials_to_pachyderm_library(mats, library_path=tmp_path, dry_run=True)
            self.assertEqual(dry["added_count"], 2)
            wrote = sync_materials_to_pachyderm_library(mats, library_path=tmp_path, dry_run=False)
            self.assertEqual(wrote["added_count"], 2)
            repeat = sync_materials_to_pachyderm_library(mats, library_path=tmp_path, dry_run=False)
            self.assertEqual(repeat["added_count"], 0)
            self.assertEqual(repeat["skipped_existing_count"], 2)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_numerical_parity_against_native_pachyderm_acoustical_math(self) -> None:
        fs = 44100
        noise = AMBIENT_NOISE_SPECTRA["NC35_ARCHIVE"]
        cases = [
            (0.8, 0.00, 2.0),
            (1.5, 0.05, 2.8),
            (3.0, 0.03, 5.0),
        ]
        for t60_val, start_s, dur_s in cases:
            band_curve = _synthetic_exponential_etc(fs, duration_s=dur_s, t60_s=t60_val, start_time_s=start_s)
            etc_8 = [band_curve for _ in OCTAVE_BANDS]
            parity = compare_metrics_with_pachyderm(
                etc_8,
                sample_rate_hz=fs,
                start_time_s=start_s,
                noise_db_octaves=noise,
                t20_tol_s=0.05,
                t30_tol_s=0.05,
                edt_tol_s=0.05,
                clarity_tol_db=0.15,
                definition_tol_pct=0.5,
                # Pure IEC 60268-16 MTF gives 1.000 on an ideal delta impulse whereas Pachyderm 2.7.1.0
                # Modulation_Transfer_Index returns 0.8333 (5/6), yielding a documented ~0.02-0.07 offset.
                sti_tol=0.08,
            )
            self.assertTrue(
                parity.passed,
                msg=(
                    f"T60={t60_val}s parity failed: {parity.failures} | "
                    f"diffs: T20={parity.max_t20_diff_s:.4f}, T30={parity.max_t30_diff_s:.4f}, "
                    f"EDT={parity.max_edt_diff_s:.4f}, C50={parity.max_c50_diff_db:.4f}, "
                    f"D50={parity.max_d50_diff_pct:.4f}, STI={parity.sti_general_diff:.4f}"
                ),
            )


if __name__ == "__main__":
    unittest.main()
