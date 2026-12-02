"""Dynamic Pachyderm 2.7.1.0+ CoreCLR adapter and numerical parity validator (Phase A2)."""

from dataclasses import dataclass
import os
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from acoustics.materials import format_pachyderm_material_entry
from acoustics.metrics import BandETCReport, ReceiverETCReport, evaluate_etc_metrics
from acoustics.models import OCTAVE_BANDS, AcousticMaterial

_LOADED_CORECLR = False
_LOADED_DLL_PATH: Optional[str] = None


@dataclass(frozen=True)
class PachydermInstallInfo:
    """Discovered local Pachyderm_Acoustic_Simulation package metadata."""

    version: str
    package_dir: str
    universal_dll_path: str
    materials_library_path: str


@dataclass(frozen=True)
class PachydermParityReport:
    """Numerical parity comparison between pure-Python acoustics.metrics and Pachyderm AcousticalMath."""

    pachyderm_version: str
    passed: bool
    max_t20_diff_s: float
    max_t30_diff_s: float
    max_edt_diff_s: float
    max_c50_diff_db: float
    max_c80_diff_db: float
    max_d50_diff_pct: float
    sti_general_diff: float
    py_report: ReceiverETCReport
    pachy_report: ReceiverETCReport
    failures: Tuple[str, ...] = ()


def _version_sort_key(ver_str: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for p in ver_str.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def discover_pachyderm_installation(rhino_major: str = "9.0") -> Optional[PachydermInstallInfo]:
    """Locate the highest installed Pachyderm version under %APPDATA%\\McNeel\\Rhinoceros\\packages."""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
    base_dir = os.path.join(
        appdata,
        "McNeel",
        "Rhinoceros",
        "packages",
        rhino_major,
        "pachyderm_acoustic_simulation",
    )
    if not os.path.isdir(base_dir):
        return None

    candidates: List[Tuple[Tuple[int, ...], str, str]] = []
    for entry in os.listdir(base_dir):
        pkg_dir = os.path.join(base_dir, entry)
        dll_path = os.path.join(pkg_dir, "Pachyderm_Acoustic_Universal.dll")
        if os.path.isdir(pkg_dir) and os.path.isfile(dll_path):
            candidates.append((_version_sort_key(entry), entry, pkg_dir))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    _, ver, pkg_dir = candidates[-1]
    return PachydermInstallInfo(
        version=ver,
        package_dir=pkg_dir,
        universal_dll_path=os.path.join(pkg_dir, "Pachyderm_Acoustic_Universal.dll"),
        materials_library_path=os.path.join(pkg_dir, "misc", "Pach_Materials_Library.txt"),
    )


def load_pachyderm_acoustical_math(install_info: Optional[PachydermInstallInfo] = None) -> Tuple[Any, Any, PachydermInstallInfo]:
    """Load Pachyderm_Acoustic_Universal.dll via pythonnet CoreCLR and return (AcousticalMath, System, info)."""
    global _LOADED_CORECLR, _LOADED_DLL_PATH
    info = install_info or discover_pachyderm_installation()
    if info is None:
        raise FileNotFoundError("Could not locate installed Pachyderm_Acoustic_Universal.dll in Rhino packages.")

    if not _LOADED_CORECLR:
        from pythonnet import load

        try:
            load("coreclr")
        except RuntimeError:
            # Already loaded in current process
            pass
        _LOADED_CORECLR = True

    import clr

    rhino_sys = r"C:\Program Files\Rhino 9\System"
    if os.path.isdir(rhino_sys) and rhino_sys not in sys.path:
        sys.path.append(rhino_sys)
    if info.package_dir not in sys.path:
        sys.path.append(info.package_dir)

    if _LOADED_DLL_PATH != info.universal_dll_path:
        clr.AddReference(info.universal_dll_path)
        _LOADED_DLL_PATH = info.universal_dll_path

    import System
    from Pachyderm_Acoustic.Utilities import AcousticalMath

    return AcousticalMath, System, info


def evaluate_etc_with_pachyderm(
    etc_by_band: Sequence[Sequence[float]],
    sample_rate_hz: int,
    start_time_s: float = 0.0,
    noise_db_octaves: Optional[Sequence[float]] = None,
    rho_c: float = 415.0,
    install_info: Optional[PachydermInstallInfo] = None,
) -> Tuple[ReceiverETCReport, PachydermInstallInfo]:
    """Evaluate 8-band ETC using native Pachyderm_Acoustic_Universal.AcousticalMath."""
    if len(etc_by_band) != len(OCTAVE_BANDS):
        raise ValueError(f"Expected {len(OCTAVE_BANDS)} octave-band ETCs.")
    AcousticalMath, System, info = load_pachyderm_acoustical_math(install_info)
    fs = int(sample_rate_hz)
    idx_start = max(0, int(round(start_time_s * fs)))

    etc_oct_net = System.Array.CreateInstance(System.Array[System.Double], 8)
    noise_vals = list(noise_db_octaves) if noise_db_octaves is not None else [25.0] * 8
    noise_net = System.Array[System.Double]([float(x) for x in noise_vals])

    band_reports: Dict[int, BandETCReport] = {}
    import math

    for b_idx, freq in enumerate(OCTAVE_BANDS):
        vals = [float(v) for v in etc_by_band[b_idx]]
        trimmed = vals[idx_start:] if idx_start < len(vals) else vals
        etc_arr = System.Array[System.Double](vals)
        etc_trim = System.Array[System.Double](trimmed)
        etc_oct_net[b_idx] = etc_arr

        sch = AcousticalMath.Schroeder_Integral(etc_trim)
        t20 = float(AcousticalMath.T_X(sch, 20, fs))
        t30 = float(AcousticalMath.T_X(sch, 30, fs))
        edt = float(AcousticalMath.EarlyDecayTime(sch, fs))
        c50 = float(AcousticalMath.Clarity(etc_arr, float(fs), 0.05, float(start_time_s), False))
        c80 = float(AcousticalMath.Clarity(etc_arr, float(fs), 0.08, float(start_time_s), False))
        d50 = float(AcousticalMath.Definition(etc_arr, float(fs), 0.05, float(start_time_s), False))

        e_tot = sum(trimmed)
        spl = 94.0 + 10.0 * math.log10(max(1e-30, e_tot))
        band_reports[freq] = BandETCReport(
            frequency_hz=freq,
            t20_s=t20 if math.isfinite(t20) else None,
            t30_s=t30 if math.isfinite(t30) else None,
            edt_s=edt if math.isfinite(edt) else None,
            c50_db=c50,
            c80_db=c80,
            d50_pct=d50,
            total_energy=e_tot,
            spl_db=spl,
        )

    sti_arr = list(AcousticalMath.Speech_Transmission_Index(etc_oct_net, float(rho_c), noise_net, fs))
    b500 = band_reports[500]
    b1000 = band_reports[1000]

    def _avg_opt(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if a is not None and b is not None:
            return 0.5 * (a + b)
        return a if a is not None else b

    report = ReceiverETCReport(
        bands=band_reports,
        t20_mid_s=_avg_opt(b500.t20_s, b1000.t20_s),
        t30_mid_s=_avg_opt(b500.t30_s, b1000.t30_s),
        edt_mid_s=_avg_opt(b500.edt_s, b1000.edt_s),
        c50_mid_db=0.5 * (b500.c50_db + b1000.c50_db),
        c80_mid_db=0.5 * (b500.c80_db + b1000.c80_db),
        d50_mid_pct=0.5 * (b500.d50_pct + b1000.d50_pct),
        sti_general=float(sti_arr[0]),
        sti_male=float(sti_arr[1]),
        sti_female=float(sti_arr[2]),
    )
    return report, info


def compare_metrics_with_pachyderm(
    etc_by_band: Sequence[Sequence[float]],
    sample_rate_hz: int,
    start_time_s: float = 0.0,
    noise_db_octaves: Optional[Sequence[float]] = None,
    rho_c: float = 415.0,
    t20_tol_s: float = 0.05,
    t30_tol_s: float = 0.05,
    edt_tol_s: float = 0.05,
    clarity_tol_db: float = 0.15,
    definition_tol_pct: float = 0.5,
    sti_tol: float = 0.06,
    install_info: Optional[PachydermInstallInfo] = None,
) -> PachydermParityReport:
    """Compare pure-Python ISO 3382-1 & STI metrics against Pachyderm 2.7.1.0 within tolerances."""
    py_rep = evaluate_etc_metrics(
        etc_by_band,
        sample_rate_hz=float(sample_rate_hz),
        start_time_s=start_time_s,
        noise_db_octaves=noise_db_octaves,
        rho_c=rho_c,
    )
    pach_rep, info = evaluate_etc_with_pachyderm(
        etc_by_band,
        sample_rate_hz=sample_rate_hz,
        start_time_s=start_time_s,
        noise_db_octaves=noise_db_octaves,
        rho_c=rho_c,
        install_info=install_info,
    )

    max_t20 = 0.0
    max_t30 = 0.0
    max_edt = 0.0
    max_c50 = 0.0
    max_c80 = 0.0
    max_d50 = 0.0
    failures: List[str] = []

    for freq in OCTAVE_BANDS:
        pb = py_rep.bands[freq]
        nb = pach_rep.bands[freq]
        if pb.t20_s is not None and nb.t20_s is not None:
            d = abs(pb.t20_s - nb.t20_s)
            max_t20 = max(max_t20, d)
            if d > t20_tol_s:
                failures.append(f"{freq}Hz T20 diff {d:.4f}s > {t20_tol_s}s")
        if pb.t30_s is not None and nb.t30_s is not None:
            d = abs(pb.t30_s - nb.t30_s)
            max_t30 = max(max_t30, d)
            if d > t30_tol_s:
                failures.append(f"{freq}Hz T30 diff {d:.4f}s > {t30_tol_s}s")
        if pb.edt_s is not None and nb.edt_s is not None:
            d = abs(pb.edt_s - nb.edt_s)
            max_edt = max(max_edt, d)
            if d > edt_tol_s:
                failures.append(f"{freq}Hz EDT diff {d:.4f}s > {edt_tol_s}s")

        dc50 = abs(pb.c50_db - nb.c50_db)
        dc80 = abs(pb.c80_db - nb.c80_db)
        dd50 = abs(pb.d50_pct - nb.d50_pct)
        max_c50 = max(max_c50, dc50)
        max_c80 = max(max_c80, dc80)
        max_d50 = max(max_d50, dd50)
        if dc50 > clarity_tol_db:
            failures.append(f"{freq}Hz C50 diff {dc50:.4f}dB > {clarity_tol_db}dB")
        if dc80 > clarity_tol_db:
            failures.append(f"{freq}Hz C80 diff {dc80:.4f}dB > {clarity_tol_db}dB")
        if dd50 > definition_tol_pct:
            failures.append(f"{freq}Hz D50 diff {dd50:.4f}% > {definition_tol_pct}%")

    sti_diff = abs(py_rep.sti_general - pach_rep.sti_general)
    if sti_diff > sti_tol:
        failures.append(f"STI diff {sti_diff:.4f} > {sti_tol}")

    return PachydermParityReport(
        pachyderm_version=info.version,
        passed=len(failures) == 0,
        max_t20_diff_s=max_t20,
        max_t30_diff_s=max_t30,
        max_edt_diff_s=max_edt,
        max_c50_diff_db=max_c50,
        max_c80_diff_db=max_c80,
        max_d50_diff_pct=max_d50,
        sti_general_diff=sti_diff,
        py_report=py_rep,
        pachy_report=pach_rep,
        failures=tuple(failures),
    )


def sync_materials_to_pachyderm_library(
    materials: Sequence[AcousticMaterial],
    library_path: Optional[str] = None,
    dry_run: bool = True,
) -> Mapping[str, Any]:
    """Safely inspect or append missing material entries to Pach_Materials_Library.txt.

    Defaults to dry_run=True to prevent unrequested modification of Rhino user packages.
    Refactored from project-archive/pachyderm_materials.py without hardcoded 2.7.0.0 paths.
    """
    target_path = library_path
    if target_path is None:
        info = discover_pachyderm_installation()
        if info is None:
            raise FileNotFoundError("Could not locate Pachyderm installation.")
        target_path = info.materials_library_path

    if not os.path.isfile(target_path):
        raise FileNotFoundError(f"Pachyderm library file not found: {target_path}")

    with open(target_path, "r", encoding="utf-8") as f:
        existing_text = f.read()

    existing_keys = {
        line.split(":", 1)[0].strip()
        for line in existing_text.splitlines()
        if ":" in line
    }

    to_add: List[str] = []
    skipped: List[str] = []
    for mat in materials:
        if mat.name in existing_keys:
            skipped.append(mat.name)
        else:
            to_add.append(format_pachyderm_material_entry(mat))

    if not dry_run and to_add:
        prefix = "" if (not existing_text or existing_text.endswith("\n")) else "\n"
        with open(target_path, "a", encoding="utf-8") as f:
            f.write(prefix + "\n".join(to_add) + "\n")

    return {
        "library_path": target_path,
        "dry_run": dry_run,
        "added_count": len(to_add),
        "skipped_existing_count": len(skipped),
        "added_entries": tuple(to_add),
        "skipped_names": tuple(skipped),
    }
