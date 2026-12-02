"""Pure-Python analytical diffuse-field room acoustics formulas and solvers (Phase A1).

Preserves mathematically verified Sabine, Eyring, Room Constant, Critical Distance,
diffuse clarity, and occupancy/sensitivity calculations ported from project-archive/,
and adds a full Millington-Sette solver plus ANSI S12.2 NC evaluation.

All outputs are explicitly labeled CalculationMethodology.DIFFUSE_FIELD_ANALYTICAL
(is_3d_ray_tracing=False). Genuine 3D ray tracing and Pachyderm AcousticalMath
impulse post-processing belong to Phases A2-A4.
"""

import math
from typing import Dict, List, Optional, Sequence, Tuple

from acoustics.materials import (
    A_WEIGHTING_DB,
    C_WEIGHTING_DB,
    NC_CURVES,
    WORSHIPPER_ABSORPTION_SEATED_KNEELING_SABINS,
    apply_conservative_bounds,
    get_material,
)
from acoustics.models import (
    OCTAVE_BANDS,
    AcousticEnvironment,
    AcousticMaterial,
    AcousticProvenance,
    AnalyticalRoomStudyResult,
    BandAcousticResult,
    CalculationMethodology,
    OccupancySpec,
    RoomAcousticSpec,
    SensitivityStudyResult,
    SurfaceAssignment,
    normalize_octave_tuple,
    require_finite_float,
    require_non_negative_float,
    require_positive_float,
)

_ANALYTICAL_DISCLAIMERS: Tuple[str, ...] = (
    "Methodology is DIFFUSE_FIELD_ANALYTICAL (Sabine/Eyring/Millington-Sette); NO 3D ray tracing was executed.",
    "C50, C80, and D50 reported here are diffuse-field theoretical approximations from RT60 (Bradley 1999), not measured or ray-traced impulse responses.",
    "Diffuse-field theory assumes uniform energy distribution and uniform absorption mixing; strong geometry focusing (e.g. domes) or flutter echoes require Phase A3/A4 3D ray tracing.",
)


def compute_mean_free_path_m(volume_m3: float, total_surface_area_m2: float) -> float:
    """Compute classical room Mean Free Path: MFP = 4 * V / S.

    [REUSED / GENERALIZED] Preserved from project-archive/pachyderm_simulation.py (line 121)
    and project-archive/comprehensive_acoustic_measurements.py (line 43).
    """
    v = require_positive_float(volume_m3, "volume_m3")
    s = require_positive_float(total_surface_area_m2, "total_surface_area_m2")
    return (4.0 * v) / s


def compute_sabine_t60_s(
    volume_m3: float,
    total_absorption_sabins: float,
    air_attenuation_4m: float = 0.0,
) -> float:
    """Compute Sabine reverberation time: T60 = 0.161 * V / (A + 4mV).

    [REUSED / GENERALIZED] Preserved from project-archive/pachyderm_simulation.py (line 75)
    and project-archive/comprehensive_acoustic_measurements.py (line 167).
    """
    v = require_positive_float(volume_m3, "volume_m3")
    a = require_non_negative_float(total_absorption_sabins, "total_absorption_sabins")
    m4 = require_non_negative_float(air_attenuation_4m, "air_attenuation_4m")
    denom = a + (m4 * v)
    if denom <= 0.0:
        raise ValueError("Total absorption (A + 4mV) must be > 0 for finite Sabine T60.")
    return (0.161 * v) / denom


def compute_eyring_t60_s(
    volume_m3: float,
    total_surface_area_m2: float,
    mean_alpha: float,
    air_attenuation_4m: float = 0.0,
) -> float:
    """Compute Norris-Eyring reverberation time: T60 = 0.161 * V / (-S * ln(1 - alpha_bar) + 4mV).

    [REUSED / GENERALIZED] Preserved from project-archive/pachyderm_simulation.py (lines 79-83)
    and project-archive/comprehensive_acoustic_measurements.py (lines 171-172).
    """
    v = require_positive_float(volume_m3, "volume_m3")
    s = require_positive_float(total_surface_area_m2, "total_surface_area_m2")
    alpha = require_finite_float(mean_alpha, "mean_alpha")
    m4 = require_non_negative_float(air_attenuation_4m, "air_attenuation_4m")
    if not (0.0 <= alpha < 1.0):
        raise ValueError(f"mean_alpha must be in [0.0, 1.0) for Eyring T60, got {alpha}.")
    denom = (-s * math.log(1.0 - alpha)) + (m4 * v)
    if denom <= 0.0:
        raise ValueError("Eyring denominator (-S * ln(1 - alpha_bar) + 4mV) must be > 0.")
    return (0.161 * v) / denom


def compute_millington_sette_t60_s(
    volume_m3: float,
    surface_areas_and_alphas: Sequence[Tuple[float, float]],
    air_attenuation_4m: float = 0.0,
    extra_absorption_sabins: float = 0.0,
) -> float:
    """Compute Millington-Sette reverberation time: T60 = 0.161 * V / (sum(-S_i * ln(1 - alpha_i)) + extra_A + 4mV).

    [NEWLY IMPLEMENTED] Referenced in archived docstrings (pachyderm_simulation.py line 3;
    execute_master_scenario_e_engineering_study.py line 3) but never previously implemented.
    Each surface segment must satisfy area_m2 > 0 and alpha in [0.0, 1.0).
    """
    v = require_positive_float(volume_m3, "volume_m3")
    m4 = require_non_negative_float(air_attenuation_4m, "air_attenuation_4m")
    extra_a = require_non_negative_float(extra_absorption_sabins, "extra_absorption_sabins")
    if not surface_areas_and_alphas:
        raise ValueError("surface_areas_and_alphas must be non-empty.")

    term = 0.0
    for idx, pair in enumerate(surface_areas_and_alphas):
        if len(pair) != 2:
            raise ValueError(f"Surface entry {idx} must be (area_m2, alpha).")
        area = require_positive_float(pair[0], f"surface_areas_and_alphas[{idx}].area_m2")
        alpha = require_finite_float(pair[1], f"surface_areas_and_alphas[{idx}].alpha")
        if not (0.0 <= alpha < 1.0):
            raise ValueError(f"Millington-Sette requires alpha in [0.0, 1.0), got {alpha} at index {idx}.")
        term += -area * math.log(1.0 - alpha)

    denom = term + extra_a + (m4 * v)
    if denom <= 0.0:
        raise ValueError("Millington-Sette denominator must be > 0.")
    return (0.161 * v) / denom


def compute_room_constant_m2(total_surface_area_m2: float, mean_alpha: float) -> float:
    """Compute diffuse Room Constant: R = S * alpha_bar / (1 - alpha_bar).

    [REUSED / GENERALIZED] Preserved from project-archive/comprehensive_acoustic_measurements.py (line 181).
    """
    s = require_positive_float(total_surface_area_m2, "total_surface_area_m2")
    alpha = require_finite_float(mean_alpha, "mean_alpha")
    if not (0.0 <= alpha < 1.0):
        raise ValueError(f"mean_alpha must be in [0.0, 1.0), got {alpha}.")
    return (s * alpha) / (1.0 - alpha)


def compute_critical_distance_m(room_constant_m2: float, directivity_q: float = 1.0) -> float:
    """Compute Critical Distance where direct and diffuse energy match: r_c = sqrt(Q * R / (16 * pi)).

    [REUSED / GENERALIZED] Preserved from project-archive/comprehensive_acoustic_measurements.py (line 185).
    """
    r = require_non_negative_float(room_constant_m2, "room_constant_m2")
    q = require_positive_float(directivity_q, "directivity_q")
    return math.sqrt((q * r) / (16.0 * math.pi))


def compute_diffuse_clarity_c50_c80_d50(rt60_s: float) -> Tuple[float, float, float]:
    """Compute theoretical exponential-decay (C50_dB, C80_dB, D50_pct) from RT60.

    [REUSED + CORRECTED FROM ARCHIVE] Derived from pure exponential decay I(t) = exp(-13.8155*t / T60):
    - C50 = +10 * log10(exp(13.8155 * 0.050 / T60) - 1) = +10 * log10(exp(0.690776 / T60) - 1)
    - C80 = +10 * log10(exp(13.8155 * 0.080 / T60) - 1) = +10 * log10(exp(1.105241 / T60) - 1)
    - D50 = 100 * 10^(C50/10) / (1 + 10^(C50/10)) (project-archive/comprehensive_acoustic_measurements.py line 279)

    Correction note: project-archive/pachyderm_simulation.py lines 100-101 had an inverted minus sign
    (-10 * log10(...)), which produced physically impossible C50 > C80 and increasing clarity with longer RT60.
    The positive sign restores exact physical monotonicity (C80 > C50; shorter RT60 -> higher clarity).

    Note: Analytical diffuse-field approximation only, NOT impulse-response measurement.
    """
    t = require_positive_float(rt60_s, "rt60_s")
    c80 = 10.0 * math.log10(math.expm1(1.1052408 / t))
    c50 = 10.0 * math.log10(math.expm1(0.6907755 / t))
    ratio_50 = math.pow(10.0, c50 / 10.0)
    d50_pct = 100.0 * (ratio_50 / (1.0 + ratio_50))
    return c50, c80, d50_pct


def compute_peutz_alcons_percent(
    distance_m: float,
    rt60_mid_s: float,
    volume_m3: float,
    directivity_q: float = 1.0,
) -> float:
    """Compute theoretical Peutz articulation loss of consonants: ALcons = 200 * r^2 * T60^2 / (V * Q).

    [REUSED / GENERALIZED] Preserved from project-archive/comprehensive_acoustic_measurements.py (line 306),
    returning the unclipped formula result (callers may cap at 100% if displaying).
    """
    r = require_non_negative_float(distance_m, "distance_m")
    t = require_positive_float(rt60_mid_s, "rt60_mid_s")
    v = require_positive_float(volume_m3, "volume_m3")
    q = require_positive_float(directivity_q, "directivity_q")
    return (200.0 * r * r * t * t) / (v * q)


def compute_weighted_spl_db(octave_band_spl_db: Sequence[float], weighting: str = "A") -> float:
    """Energy-sum 8 octave-band SPL values [63..8000 Hz] with A, C, or Z (flat) weighting.

    [REUSED / GENERALIZED] Ported from project-archive/pachyderm_multisource_simulation.py (lines 343-354).
    """
    bands = normalize_octave_tuple(octave_band_spl_db, "octave_band_spl_db")
    w_key = str(weighting).upper()
    if w_key == "A":
        offsets = A_WEIGHTING_DB
    elif w_key == "C":
        offsets = C_WEIGHTING_DB
    elif w_key == "Z":
        offsets = (0.0,) * len(OCTAVE_BANDS)
    else:
        raise ValueError(f"Unsupported weighting '{weighting}'. Expected 'A', 'C', or 'Z'.")

    total_energy = sum(math.pow(10.0, (spl + w) / 10.0) for spl, w in zip(bands, offsets))
    return 10.0 * math.log10(max(1e-30, total_energy))


def evaluate_nc_rating(octave_band_spl_db: Sequence[float]) -> int:
    """Evaluate ANSI S12.2 Noise Criterion (NC) tangent rating across [63..8000] Hz.

    [NEWLY IMPLEMENTED] Returns the lowest integer NC curve (15..70 in steps of 5, or
    exact tangent step > 70 clamped if needed) that encloses all 8 octave band levels.
    """
    bands = normalize_octave_tuple(octave_band_spl_db, "octave_band_spl_db")
    for nc_val in sorted(NC_CURVES.keys()):
        curve = NC_CURVES[nc_val]
        if all(spl <= limit + 1e-9 for spl, limit in zip(bands, curve)):
            return nc_val
    max_excess = max(spl - limit for spl, limit in zip(bands, NC_CURVES[70]))
    return 70 + int(math.ceil(max_excess))


def _band_surface_and_occupancy_absorption(
    room: RoomAcousticSpec,
    band_idx: int,
) -> Tuple[float, float, Dict[str, float], List[Tuple[float, float]]]:
    """Compute surface Sabins, occupancy Sabins, surface map, and MS (area, alpha) pairs for one band."""
    occ = room.occupancy
    occ_abs = 0.0
    covered_alpha_for_footprint: Optional[float] = None

    surface_map: Dict[str, float] = {}
    ms_pairs: List[Tuple[float, float]] = []
    surface_sum = 0.0

    for surf in room.surfaces:
        area = surf.effective_area_m2
        alpha = surf.material.alpha[band_idx]
        if (
            occ is not None
            and occ.deduction_mode == "shadow_fraction"
            and occ.covered_surface_id == surf.surface_id
            and occ.floor_shadow_fraction > 0.0
        ):
            sf = occ.floor_shadow_fraction
            eff_alpha = ((1.0 - sf) * alpha) + (sf * alpha * occ.covered_floor_retention_factor)
            a_surf = area * eff_alpha
            ms_alpha = eff_alpha
        else:
            a_surf = area * alpha
            ms_alpha = alpha

        if occ is not None and occ.covered_surface_id == surf.surface_id:
            covered_alpha_for_footprint = alpha

        surface_map[surf.surface_id] = a_surf
        surface_sum += a_surf
        ms_pairs.append((area, min(0.9999, ms_alpha)))

    if occ is not None and occ.occupant_count > 0:
        per_person = occ.absorption_per_person_sabins[band_idx]
        if occ.deduction_mode == "per_person_footprint":
            floor_alpha = covered_alpha_for_footprint if covered_alpha_for_footprint is not None else 0.0
            net_person = max(0.05, per_person - (occ.footprint_m2_per_person * floor_alpha * 0.5))
            occ_abs = occ.occupant_count * net_person
        else:
            occ_abs = occ.occupant_count * per_person

    return surface_sum, occ_abs, surface_map, ms_pairs


def solve_analytical_room_acoustics(room: RoomAcousticSpec) -> AnalyticalRoomStudyResult:
    """Solve 8-octave-band analytical diffuse-field room acoustics for a RoomAcousticSpec.

    [REUSED / GENERALIZED] Consolidates the analytical octave-band solvers from
    project-archive/comprehensive_acoustic_measurements.py and project-archive/pachyderm_simulation.py,
    adding Millington-Sette RT60 and ANSI NC evaluation while strictly labeling methodology
    as CalculationMethodology.DIFFUSE_FIELD_ANALYTICAL (is_3d_ray_tracing=False).
    """
    if not isinstance(room, RoomAcousticSpec):
        raise ValueError("room must be a RoomAcousticSpec instance.")

    v = room.volume_m3
    s_tot = room.total_surface_area_m2 or sum(s.effective_area_m2 for s in room.surfaces)
    mfp = compute_mean_free_path_m(v, s_tot)

    band_results: List[BandAcousticResult] = []
    warnings: List[str] = []

    for idx, freq in enumerate(OCTAVE_BANDS):
        a_surf, a_occ, surf_map, ms_pairs = _band_surface_and_occupancy_absorption(room, idx)
        a_room = a_surf + a_occ
        m4 = room.environment.air_attenuation_4m[idx]
        a_air = m4 * v
        a_tot = a_room + a_air

        raw_mean_alpha = a_room / s_tot
        if raw_mean_alpha >= 0.99:
            warnings.append(
                f"Band {freq} Hz mean absorption ({raw_mean_alpha:.3f}) >= 0.99; clamped to 0.99 for Eyring log stability."
            )
            mean_alpha = 0.99
        else:
            mean_alpha = raw_mean_alpha

        t_sabine = compute_sabine_t60_s(v, a_room, air_attenuation_4m=m4)
        t_eyring = compute_eyring_t60_s(v, s_tot, mean_alpha, air_attenuation_4m=m4)
        t_ms = compute_millington_sette_t60_s(
            v,
            ms_pairs,
            air_attenuation_4m=m4,
            extra_absorption_sabins=a_occ,
        )
        room_r = compute_room_constant_m2(s_tot, mean_alpha)
        r_c = compute_critical_distance_m(room_r, directivity_q=room.source_directivity_q)

        band_results.append(
            BandAcousticResult(
                frequency_hz=freq,
                surface_absorption_sabins=a_surf,
                occupancy_absorption_sabins=a_occ,
                air_absorption_4mv_sabins=a_air,
                total_absorption_sabins=a_tot,
                mean_alpha=mean_alpha,
                t60_sabine_s=t_sabine,
                t60_eyring_s=t_eyring,
                t60_millington_sette_s=t_ms,
                room_constant_m2=room_r,
                critical_distance_m=r_c,
                surface_breakdown_sabins=surf_map,
            )
        )

    # Mid-frequency (500 Hz index 3 and 1000 Hz index 4)
    rt60_mid_sabine = 0.5 * (band_results[3].t60_sabine_s + band_results[4].t60_sabine_s)
    rt60_mid_eyring = 0.5 * (band_results[3].t60_eyring_s + band_results[4].t60_eyring_s)
    rt60_mid_ms = 0.5 * (band_results[3].t60_millington_sette_s + band_results[4].t60_millington_sette_s)

    c50_mid, c80_mid, d50_mid = compute_diffuse_clarity_c50_c80_d50(rt60_mid_eyring)

    nc_val: Optional[int] = None
    spl_a: Optional[float] = None
    spl_c: Optional[float] = None
    if room.ambient_noise_db is not None:
        nc_val = evaluate_nc_rating(room.ambient_noise_db)
        spl_a = compute_weighted_spl_db(room.ambient_noise_db, weighting="A")
        spl_c = compute_weighted_spl_db(room.ambient_noise_db, weighting="C")

    prov_summary = {
        s.surface_id: f"{s.material.provenance.value} ({s.material.confidence.value})"
        for s in room.surfaces
    }

    return AnalyticalRoomStudyResult(
        room_id=room.room_id,
        room_name=room.name,
        methodology=CalculationMethodology.DIFFUSE_FIELD_ANALYTICAL,
        is_3d_ray_tracing=False,
        volume_m3=v,
        total_surface_area_m2=s_tot,
        mean_free_path_m=mfp,
        occupancy_label=room.occupancy.label if room.occupancy is not None else "Unoccupied",
        bands=tuple(band_results),
        rt60_mid_sabine_s=rt60_mid_sabine,
        rt60_mid_eyring_s=rt60_mid_eyring,
        rt60_mid_millington_sette_s=rt60_mid_ms,
        diffuse_c50_mid_db=c50_mid,
        diffuse_c80_mid_db=c80_mid,
        diffuse_d50_mid_pct=d50_mid,
        nc_rating=nc_val,
        ambient_spl_a_dba=spl_a,
        ambient_spl_c_dbc=spl_c,
        provenance_summary=prov_summary,
        warnings=tuple(warnings),
        assumptions_disclaimer=_ANALYTICAL_DISCLAIMERS,
    )


def run_material_sensitivity_study(
    room: RoomAcousticSpec,
    reduction_fraction: float = 0.15,
    round_digits: Optional[int] = 2,
) -> SensitivityStudyResult:
    """Compare nominal room acoustics vs conservative lower bounds on non-verified materials.

    [REUSED / GENERALIZED] Generalized from project-archive/run_phase3_2_comparative_evaluations.py.
    """
    nominal = solve_analytical_room_acoustics(room)
    adjusted_ids: List[str] = []
    unchanged_ids: List[str] = []
    bounded_surfaces: List[SurfaceAssignment] = []

    for surf in room.surfaces:
        new_mat: AcousticMaterial = apply_conservative_bounds(
            surf.material,
            reduction_fraction=reduction_fraction,
            round_digits=round_digits,
        )
        if new_mat is surf.material:
            unchanged_ids.append(surf.material.material_id)
        else:
            adjusted_ids.append(surf.material.material_id)
        bounded_surfaces.append(
            SurfaceAssignment(
                surface_id=surf.surface_id,
                material=new_mat,
                area_m2=surf.area_m2,
                effective_area_multiplier=surf.effective_area_multiplier,
                label=surf.label,
            )
        )

    conservative_room = RoomAcousticSpec(
        room_id=f"{room.room_id}_CONSERVATIVE",
        name=f"{room.name} (Conservative Bounds)",
        volume_m3=room.volume_m3,
        surfaces=tuple(bounded_surfaces),
        total_surface_area_m2=room.total_surface_area_m2,
        source_directivity_q=room.source_directivity_q,
        environment=room.environment,
        occupancy=room.occupancy,
        ambient_noise_db=room.ambient_noise_db,
    )
    conservative = solve_analytical_room_acoustics(conservative_room)

    return SensitivityStudyResult(
        room_id=room.room_id,
        reduction_fraction=reduction_fraction,
        nominal_result=nominal,
        conservative_result=conservative,
        adjusted_material_ids=tuple(dict.fromkeys(adjusted_ids)),
        unchanged_material_ids=tuple(dict.fromkeys(unchanged_ids)),
        delta_rt60_mid_eyring_s=conservative.rt60_mid_eyring_s - nominal.rt60_mid_eyring_s,
        delta_rt60_mid_sabine_s=conservative.rt60_mid_sabine_s - nominal.rt60_mid_sabine_s,
    )


def build_mosque_reference_room_spec(occupancy_mode: str = "unoccupied") -> RoomAcousticSpec:
    """Construct the archived Mosque of Muhammad Ali reference room benchmark fixture.

    Matches project-archive/mosque_acoustic_data.py and
    project-archive/comprehensive_acoustic_measurements.py exactly for parity verification.
    """
    mode = str(occupancy_mode).lower()
    if mode in ("unoccupied", "empty"):
        occ: Optional[OccupancySpec] = None
    elif mode == "semi_occupied":
        occ = OccupancySpec(
            label="Semi-Occupied (Daily Congregational)",
            occupant_count=350,
            absorption_per_person_sabins=WORSHIPPER_ABSORPTION_SEATED_KNEELING_SABINS,
            covered_surface_id="SURF_PRAYER_CARPET",
            floor_shadow_fraction=0.25,
            covered_floor_retention_factor=0.4,
            deduction_mode="shadow_fraction",
        )
    elif mode == "fully_occupied":
        occ = OccupancySpec(
            label="Fully Occupied (Friday Jumu'ah / Ramadan)",
            occupant_count=1200,
            absorption_per_person_sabins=WORSHIPPER_ABSORPTION_SEATED_KNEELING_SABINS,
            covered_surface_id="SURF_PRAYER_CARPET",
            floor_shadow_fraction=0.75,
            covered_floor_retention_factor=0.4,
            deduction_mode="shadow_fraction",
        )
    else:
        raise ValueError("occupancy_mode must be 'unoccupied', 'empty', 'semi_occupied', or 'fully_occupied'.")

    surfaces = (
        SurfaceAssignment("SURF_PRAYER_CARPET", get_material("MAT_PRAYER_CARPET"), 1681.0, label="Ground congregation carpet"),
        SurfaceAssignment("SURF_MARBLE_LOWER", get_material("MAT_MARBLE_POLISHED"), 3120.0, label="Lower marble revetment"),
        SurfaceAssignment("SURF_LIMESTONE_UPPER", get_material("MAT_LIMESTONE_MASONRY"), 2980.0, label="Upper limestone piers & arches"),
        SurfaceAssignment("SURF_PLASTER_DOMES", get_material("MAT_PLASTER_LIME"), 3250.0, label="Domes & vaults plaster"),
        SurfaceAssignment("SURF_GLAZING", get_material("MAT_GLAZING_8MM"), 320.0, label="Arched windows"),
        SurfaceAssignment("SURF_WOOD_DOORS", get_material("MAT_WOOD_HEAVY"), 99.0, label="Minbar, Dikka & doors"),
    )

    return RoomAcousticSpec(
        room_id=f"MOSQUE_REF_{mode.upper()}",
        name="Mosque of Muhammad Ali (Citadel of Cairo) - Reference Benchmark",
        volume_m3=39840.0,
        surfaces=surfaces,
        total_surface_area_m2=11450.0,
        source_directivity_q=3.5,
        environment=AcousticEnvironment(speed_of_sound_m_s=343.0),
        occupancy=occ,
        ambient_noise_db=(56.0, 50.0, 44.0, 38.0, 34.0, 29.0, 23.0, 18.0),
    )
