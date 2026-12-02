"""Pure-Python ISO 3382-1 & IEC 60268-16 acoustic impulse / ETC metrics (Phase A2)."""

from dataclasses import dataclass
import math
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from acoustics.models import (
    OCTAVE_BANDS,
    require_finite_float,
    require_non_negative_float,
    require_positive_float,
    require_strict_int,
)

# Standard IEC 60268-16 14 modulation frequencies (Hz)
STI_MODULATION_FREQUENCIES_HZ: Tuple[float, ...] = (
    0.63,
    0.80,
    1.00,
    1.25,
    1.60,
    2.00,
    2.50,
    3.15,
    4.00,
    5.00,
    6.30,
    8.00,
    10.00,
    12.50,
)

# IEC 60268-16 octave-band STI weighting factors for [125, 250, 500, 1000, 2000, 4000, 8000] Hz
# Sum of weights == 1.00
STI_GENERAL_WEIGHTS: Tuple[float, ...] = (0.13, 0.14, 0.11, 0.12, 0.19, 0.17, 0.14)
STI_MALE_WEIGHTS: Tuple[float, ...] = (0.129, 0.143, 0.114, 0.114, 0.186, 0.171, 0.143)
STI_FEMALE_WEIGHTS: Tuple[float, ...] = (0.000, 0.143, 0.143, 0.129, 0.186, 0.200, 0.200)


@dataclass(frozen=True)
class BandETCReport:
    """Single octave-band ISO 3382-1 impulse/ETC evaluation."""

    frequency_hz: int
    t20_s: Optional[float]
    t30_s: Optional[float]
    edt_s: Optional[float]
    c50_db: float
    c80_db: float
    d50_pct: float
    total_energy: float
    spl_db: float


@dataclass(frozen=True)
class ReceiverETCReport:
    """Complete 8-band ISO 3382-1 + IEC 60268-16 metrics for one receiver position."""

    bands: Mapping[int, BandETCReport]
    t20_mid_s: Optional[float]
    t30_mid_s: Optional[float]
    edt_mid_s: Optional[float]
    c50_mid_db: float
    c80_mid_db: float
    d50_mid_pct: float
    sti_general: float
    sti_male: float
    sti_female: float


def _validate_etc(etc: Sequence[float], name: str = "etc") -> List[float]:
    if not isinstance(etc, (tuple, list)):
        try:
            seq = list(etc)
        except TypeError as exc:
            raise ValueError(f"{name} must be a sequence of real numbers.") from exc
    else:
        seq = list(etc)
    if not seq:
        raise ValueError(f"{name} must be non-empty.")
    out: List[float] = []
    for i, val in enumerate(seq):
        fval = require_non_negative_float(val, f"{name}[{i}]")
        out.append(fval)
    return out


def schroeder_backward_integration(
    etc: Sequence[float],
    normalize: bool = True,
) -> Tuple[float, ...]:
    """Compute ISO 3382-1 reverse cumulative integral of an Energy Time Curve (ETC)."""
    vals = _validate_etc(etc, "etc")
    n = len(vals)
    rev = [0.0] * n
    running = 0.0
    for i in range(n - 1, -1, -1):
        running += vals[i]
        rev[i] = running
    total = rev[0]
    if total <= 0.0:
        raise ValueError("ETC contains zero total energy; cannot compute Schroeder integral.")
    if not normalize:
        return tuple(rev)
    return tuple(v / total for v in rev)


def _fit_decay_time_s(
    schroeder_curve: Sequence[float],
    sample_rate_hz: float,
    upper_db: float,
    lower_db: float,
) -> Optional[float]:
    """Fit linear least-squares slope to normalized Schroeder curve (dB) over [lower_db, upper_db]."""
    fs = require_positive_float(sample_rate_hz, "sample_rate_hz")
    if len(schroeder_curve) < 4:
        return None
    s0 = schroeder_curve[0]
    if s0 <= 0.0:
        return None

    xs: List[float] = []
    ys: List[float] = []
    for i, s in enumerate(schroeder_curve):
        if s <= 0.0:
            break
        db = 10.0 * math.log10(s / s0)
        if db > upper_db + 1e-9:
            continue
        if db < lower_db - 1e-9:
            break
        xs.append(i / fs)
        ys.append(db)

    m = len(xs)
    if m < 2:
        return None
    mean_x = sum(xs) / m
    mean_y = sum(ys) / m
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den = sum((x - mean_x) ** 2 for x in xs)
    if den <= 1e-18 or num >= -1e-18:
        return None
    slope = num / den
    return -60.0 / slope


def compute_t_x_s(
    schroeder_curve: Sequence[float],
    decay_depth_db: int,
    sample_rate_hz: float,
) -> Optional[float]:
    """Compute ISO 3382-1 reverberation time T_X from -5 dB to -(5 + X) dB."""
    depth = require_strict_int(decay_depth_db, "decay_depth_db", minimum=5)
    return _fit_decay_time_s(schroeder_curve, sample_rate_hz, upper_db=-5.0, lower_db=float(-5 - depth))


def compute_t20_s(schroeder_curve: Sequence[float], sample_rate_hz: float) -> Optional[float]:
    """Compute ISO 3382-1 T20 (-5 dB to -25 dB) extrapolated to -60 dB."""
    return compute_t_x_s(schroeder_curve, 20, sample_rate_hz)


def compute_t30_s(schroeder_curve: Sequence[float], sample_rate_hz: float) -> Optional[float]:
    """Compute ISO 3382-1 T30 (-5 dB to -35 dB) extrapolated to -60 dB."""
    return compute_t_x_s(schroeder_curve, 30, sample_rate_hz)


def compute_edt_s(schroeder_curve: Sequence[float], sample_rate_hz: float) -> Optional[float]:
    """Compute ISO 3382-1 Early Decay Time (0 dB to -10 dB) extrapolated to -60 dB."""
    return _fit_decay_time_s(schroeder_curve, sample_rate_hz, upper_db=0.0, lower_db=-10.0)


def compute_clarity_db(
    etc: Sequence[float],
    sample_rate_hz: float,
    window_s: float = 0.05,
    start_time_s: float = 0.0,
) -> float:
    """Compute clarity index C_x = 10 * log10(E_early / E_late) in dB (C50: 0.05 s, C80: 0.08 s)."""
    vals = _validate_etc(etc, "etc")
    fs = require_positive_float(sample_rate_hz, "sample_rate_hz")
    win = require_positive_float(window_s, "window_s")
    t0 = require_non_negative_float(start_time_s, "start_time_s")

    idx_start = min(len(vals), max(0, int(round(t0 * fs))))
    idx_split = min(len(vals), max(idx_start + 1, int(round((t0 + win) * fs))))

    e_early = sum(vals[idx_start:idx_split])
    e_late = sum(vals[idx_split:])
    if e_early <= 0.0 and e_late <= 0.0:
        raise ValueError("Zero energy after start_time_s in Clarity computation.")
    if e_late <= 1e-30:
        return 60.0
    if e_early <= 1e-30:
        return -60.0
    return 10.0 * math.log10(e_early / e_late)


def compute_definition_pct(
    etc: Sequence[float],
    sample_rate_hz: float,
    window_s: float = 0.05,
    start_time_s: float = 0.0,
) -> float:
    """Compute ISO 3382-1 Definition D50 (%) = 100 * E(0..window) / E(0..inf)."""
    vals = _validate_etc(etc, "etc")
    fs = require_positive_float(sample_rate_hz, "sample_rate_hz")
    win = require_positive_float(window_s, "window_s")
    t0 = require_non_negative_float(start_time_s, "start_time_s")

    idx_start = min(len(vals), max(0, int(round(t0 * fs))))
    idx_split = min(len(vals), max(idx_start + 1, int(round((t0 + win) * fs))))

    e_early = sum(vals[idx_start:idx_split])
    e_total = sum(vals[idx_start:])
    if e_total <= 0.0:
        raise ValueError("Zero energy after start_time_s in Definition computation.")
    return 100.0 * (e_early / e_total)


def compute_sti_iec60268(
    etc_octaves: Sequence[Sequence[float]],
    sample_rate_hz: float,
    noise_db_octaves: Optional[Sequence[float]] = None,
    rho_c: float = 415.0,
    start_time_s: float = 0.0,
) -> Tuple[float, float, float]:
    """Compute IEC 60268-16 MTF-based Speech Transmission Index (General, Male, Female).

    Accepts either 8-band [63..8000 Hz] (skipping 63 Hz for MTI) or 7-band [125..8000 Hz] ETCs.
    """
    fs = require_positive_float(sample_rate_hz, "sample_rate_hz")
    rc = require_positive_float(rho_c, "rho_c")
    t0 = require_non_negative_float(start_time_s, "start_time_s")

    if len(etc_octaves) == 8:
        bands_etc = [list(_validate_etc(b, f"etc[{OCTAVE_BANDS[i]}Hz]")) for i, b in enumerate(etc_octaves)][1:]
        noise_vals = list(noise_db_octaves[1:]) if noise_db_octaves is not None else [25.0] * 7
    elif len(etc_octaves) == 7:
        bands_etc = [list(_validate_etc(b, f"etc[{OCTAVE_BANDS[i + 1]}Hz]")) for i, b in enumerate(etc_octaves)]
        noise_vals = list(noise_db_octaves) if noise_db_octaves is not None else [25.0] * 7
    else:
        raise ValueError(f"Expected 7 or 8 octave-band ETCs for STI, got {len(etc_octaves)}.")

    if len(noise_vals) != 7:
        raise ValueError("noise_db_octaves must match 7 or 8 octave bands.")
    for idx, nv in enumerate(noise_vals):
        require_finite_float(nv, f"noise_db_octaves[{idx}]")

    idx_start = max(0, int(round(t0 * fs)))
    mti_per_band: List[float] = []

    for band_idx in range(7):
        raw_band = bands_etc[band_idx]
        vals = raw_band[idx_start:] if idx_start < len(raw_band) else raw_band
        e_tot = sum(vals)
        if e_tot <= 0.0:
            mti_per_band.append(0.0)
            continue

        # Intensity scaled consistently with Pachyderm energy units: L_sig = 10*log10(I / 1e-12)
        intensity = (e_tot / fs) * (rc / 400.0)
        sig_db = 120.0 + 10.0 * math.log10(max(1e-30, intensity))
        snr_factor = 1.0 / (1.0 + math.pow(10.0, (noise_vals[band_idx] - sig_db) / 10.0))

        ti_sum = 0.0
        n_vals = len(vals)
        # Filter zero samples to make DFT over sparse/ray-traced curves fast
        nz = [(i / fs, v) for i, v in enumerate(vals) if v > 0.0]
        for fm in STI_MODULATION_FREQUENCIES_HZ:
            omega = 2.0 * math.pi * fm
            re_part = 0.0
            im_part = 0.0
            for t_s, v in nz:
                ang = omega * t_s
                re_part += v * math.cos(ang)
                im_part += v * math.sin(ang)
            m_room = math.hypot(re_part, im_part) / e_tot
            m_eff = min(0.999999, max(1e-6, m_room * snr_factor))
            eff_snr = 10.0 * math.log10(m_eff / (1.0 - m_eff))
            eff_snr = max(-15.0, min(15.0, eff_snr))
            ti = (eff_snr + 15.0) / 30.0
            ti_sum += ti

        mti_per_band.append(ti_sum / len(STI_MODULATION_FREQUENCIES_HZ))

    def _weighted(weights: Tuple[float, ...]) -> float:
        return max(0.0, min(1.0, sum(w * m for w, m in zip(weights, mti_per_band))))

    return (
        _weighted(STI_GENERAL_WEIGHTS),
        _weighted(STI_MALE_WEIGHTS),
        _weighted(STI_FEMALE_WEIGHTS),
    )


def evaluate_etc_metrics(
    etc_by_band: Sequence[Sequence[float]],
    sample_rate_hz: float,
    start_time_s: float = 0.0,
    noise_db_octaves: Optional[Sequence[float]] = None,
    rho_c: float = 415.0,
) -> ReceiverETCReport:
    """Compute complete 8-band ISO 3382-1 + IEC 60268-16 metrics in pure Python."""
    if len(etc_by_band) != len(OCTAVE_BANDS):
        raise ValueError(f"Expected {len(OCTAVE_BANDS)} octave-band ETCs, got {len(etc_by_band)}.")
    fs = require_positive_float(sample_rate_hz, "sample_rate_hz")
    t0 = require_non_negative_float(start_time_s, "start_time_s")
    idx_start = max(0, int(round(t0 * fs)))

    band_reports: Dict[int, BandETCReport] = {}
    for b_idx, freq in enumerate(OCTAVE_BANDS):
        vals = _validate_etc(etc_by_band[b_idx], f"etc[{freq}Hz]")
        trimmed = vals[idx_start:] if idx_start < len(vals) else vals
        sch = schroeder_backward_integration(trimmed, normalize=True)
        t20 = compute_t20_s(sch, fs)
        t30 = compute_t30_s(sch, fs)
        edt = compute_edt_s(sch, fs)
        c50 = compute_clarity_db(vals, fs, window_s=0.05, start_time_s=t0)
        c80 = compute_clarity_db(vals, fs, window_s=0.08, start_time_s=t0)
        d50 = compute_definition_pct(vals, fs, window_s=0.05, start_time_s=t0)
        e_tot = sum(trimmed)
        spl = 94.0 + 10.0 * math.log10(max(1e-30, e_tot))
        band_reports[freq] = BandETCReport(
            frequency_hz=freq,
            t20_s=t20,
            t30_s=t30,
            edt_s=edt,
            c50_db=c50,
            c80_db=c80,
            d50_pct=d50,
            total_energy=e_tot,
            spl_db=spl,
        )

    b500 = band_reports[500]
    b1000 = band_reports[1000]

    def _avg_opt(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if a is not None and b is not None:
            return 0.5 * (a + b)
        return a if a is not None else b

    sti_gen, sti_male, sti_fem = compute_sti_iec60268(
        etc_by_band,
        fs,
        noise_db_octaves=noise_db_octaves,
        rho_c=rho_c,
        start_time_s=t0,
    )

    return ReceiverETCReport(
        bands=band_reports,
        t20_mid_s=_avg_opt(b500.t20_s, b1000.t20_s),
        t30_mid_s=_avg_opt(b500.t30_s, b1000.t30_s),
        edt_mid_s=_avg_opt(b500.edt_s, b1000.edt_s),
        c50_mid_db=0.5 * (b500.c50_db + b1000.c50_db),
        c80_mid_db=0.5 * (b500.c80_db + b1000.c80_db),
        d50_mid_pct=0.5 * (b500.d50_pct + b1000.d50_pct),
        sti_general=sti_gen,
        sti_male=sti_male,
        sti_female=sti_fem,
    )
