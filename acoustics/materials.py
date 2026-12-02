"""Consolidated 8-octave-band acoustic materials, air attenuation, occupancy & noise curves.

Data ported read-only from project-archive/ scripts, deduplicated, and annotated
with explicit provenance, confidence levels, and original source filenames.
"""

from types import MappingProxyType
from typing import Dict, Mapping, Optional, Sequence, Tuple

from acoustics.models import (
    OCTAVE_BANDS,
    AcousticMaterial,
    AcousticProvenance,
    ConfidenceLevel,
    encode_pachyderm_code,
    normalize_octave_tuple,
    require_finite_float,
)

# Air attenuation factor 4m (1/m) at 20 deg C, 50% RH across [63..8000] Hz
# Source: project-archive/pachyderm_simulation.py & pachyderm_multisource_simulation.py
DEFAULT_AIR_ATTENUATION_4M: Tuple[float, ...] = (
    0.0001,
    0.0003,
    0.0009,
    0.0022,
    0.0044,
    0.0094,
    0.0264,
    0.0930,
)

# IEC 61672 / archived A-weighting and C-weighting octave offsets (dB) across [63..8000] Hz
# Source: project-archive/pachyderm_multisource_simulation.py lines 343-344
A_WEIGHTING_DB: Tuple[float, ...] = (-26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
C_WEIGHTING_DB: Tuple[float, ...] = (-0.8, -0.2, 0.0, 0.0, 0.0, -0.2, -0.8, -3.0)

# Two human-body equivalent absorption tables existed in project-archive/; both are preserved:
# 1) comprehensive_acoustic_measurements.py lines 50-59 (ISO 354 / Beranek seated/kneeling)
WORSHIPPER_ABSORPTION_SEATED_KNEELING_SABINS: Tuple[float, ...] = (
    0.08,
    0.12,
    0.25,
    0.40,
    0.46,
    0.48,
    0.47,
    0.44,
)
# 2) run_comprehensive_pachyderm_simulation.py line 101 & run_phase3_material_optimization_simulation.py line 133
WORSHIPPER_ABSORPTION_PHASE3_SABINS: Tuple[float, ...] = (
    0.08,
    0.15,
    0.28,
    0.40,
    0.46,
    0.46,
    0.45,
    0.42,
)

# Archived ambient noise octave spectra (dB) [63..8000] Hz
# Source: project-archive/comprehensive_acoustic_measurements.py & run_comprehensive_pachyderm_simulation.py
AMBIENT_NOISE_SPECTRA: Mapping[str, Tuple[float, ...]] = MappingProxyType(
    {
        "CITADEL_TRAFFIC_NC35": (56.0, 50.0, 44.0, 38.0, 34.0, 29.0, 23.0, 18.0),
        "NC30_QUIET": (52.0, 46.0, 39.0, 34.0, 30.0, 28.0, 26.0, 24.0),
        "NC35_ARCHIVE": (57.0, 52.0, 45.0, 40.0, 36.0, 34.0, 32.0, 30.0),
        "NC38_SEMI_OCCUPIED": (59.0, 54.0, 47.0, 42.0, 38.0, 36.0, 34.0, 32.0),
        "NC42_FULLY_OCCUPIED": (63.0, 58.0, 51.0, 46.0, 42.0, 40.0, 38.0, 36.0),
    }
)

# Standard ANSI S12.2 / Beranek Noise Criterion (NC) octave limits [63..8000] Hz (NEWLY IMPLEMENTED lookup)
NC_CURVES: Mapping[int, Tuple[float, ...]] = MappingProxyType(
    {
        15: (47.0, 36.0, 29.0, 22.0, 17.0, 14.0, 12.0, 11.0),
        20: (51.0, 40.0, 33.0, 26.0, 22.0, 19.0, 17.0, 16.0),
        25: (54.0, 44.0, 37.0, 31.0, 27.0, 24.0, 22.0, 21.0),
        30: (57.0, 48.0, 41.0, 35.0, 31.0, 29.0, 28.0, 27.0),
        35: (60.0, 52.0, 45.0, 40.0, 36.0, 34.0, 33.0, 32.0),
        40: (64.0, 56.0, 50.0, 45.0, 41.0, 39.0, 38.0, 37.0),
        45: (67.0, 60.0, 54.0, 49.0, 46.0, 44.0, 43.0, 42.0),
        50: (71.0, 64.0, 58.0, 54.0, 51.0, 49.0, 48.0, 47.0),
        55: (74.0, 67.0, 62.0, 58.0, 56.0, 54.0, 53.0, 52.0),
        60: (77.0, 71.0, 67.0, 63.0, 61.0, 59.0, 58.0, 57.0),
        65: (80.0, 75.0, 71.0, 68.0, 66.0, 64.0, 63.0, 62.0),
        70: (83.0, 79.0, 75.0, 72.0, 71.0, 70.0, 69.0, 68.0),
    }
)

# 6 Base Architectural Materials from project-archive/mosque_acoustic_data.py
BASE_ARCHITECTURAL_MATERIALS: Mapping[str, AcousticMaterial] = MappingProxyType(
    {
        "MAT_MARBLE_POLISHED": AcousticMaterial(
            material_id="MAT_MARBLE_POLISHED",
            name="Polished Marble / Alabaster Revetment",
            description="Dense, honed Egyptian alabaster and Carrara marble wall facing",
            alpha=(0.01, 0.01, 0.01, 0.01, 0.02, 0.02, 0.03, 0.03),
            scattering=0.05,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Cox & D'Antonio (2016), ODEON Code 1001",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
        "MAT_LIMESTONE_MASONRY": AcousticMaterial(
            material_id="MAT_LIMESTONE_MASONRY",
            name="Structural Dressed Limestone",
            description="Heavy dressed Mokattam limestone masonry blocks (arches, piers)",
            alpha=(0.02, 0.02, 0.02, 0.03, 0.04, 0.05, 0.05, 0.05),
            scattering=0.20,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Vorländer (2008), CATT-Acoustic Table G01",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
        "MAT_PLASTER_LIME": AcousticMaterial(
            material_id="MAT_PLASTER_LIME",
            name="Historic Lime / Gypsum Plaster",
            description="Multi-coat traditional slaked lime and gypsum decorative ceiling plaster",
            alpha=(0.02, 0.02, 0.02, 0.03, 0.04, 0.04, 0.05, 0.05),
            scattering=0.15,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Cox & D'Antonio (2016), ODEON Code 2002",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
        "MAT_PRAYER_CARPET": AcousticMaterial(
            material_id="MAT_PRAYER_CARPET",
            name="Wool Prayer Carpet on Underlay",
            description="Heavy tufted wool mosque prayer carpet over felt pad on stone floor",
            alpha=(0.05, 0.10, 0.20, 0.35, 0.50, 0.60, 0.65, 0.65),
            scattering=0.10,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Egan (2007) Architectural Acoustics, ODEON Code 4005",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
        "MAT_GLAZING_8MM": AcousticMaterial(
            material_id="MAT_GLAZING_8MM",
            name="Laminated Safety Glass (8mm)",
            description="Monolithic 8.0 mm laminated architectural glass in arched windows",
            alpha=(0.18, 0.18, 0.06, 0.04, 0.03, 0.02, 0.02, 0.02),
            scattering=0.05,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Cox & D'Antonio (2016), ODEON Code 3001",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
        "MAT_WOOD_HEAVY": AcousticMaterial(
            material_id="MAT_WOOD_HEAVY",
            name="Carved Hardwood (Oak/Cedar)",
            description="Solid monumental doors, Minbar pulpit, and elevated Dikka platform",
            alpha=(0.14, 0.14, 0.10, 0.08, 0.08, 0.07, 0.06, 0.06),
            scattering=0.25,
            provenance=AcousticProvenance.LITERATURE_REFERENCE,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="Vorländer (2008), CATT-Acoustic Table W02",
            source_archive="project-archive/mosque_acoustic_data.py",
        ),
    }
)

# 4 Reversible Acoustic Treatment Assemblies from:
# - project-archive/run_phase3_material_optimization_simulation.py (lines 97-130)
# - project-archive/run_phase3_2_comparative_evaluations.py (lines 80-118; only curtains marked VERIFIED_LAB)
REVERSIBLE_ACOUSTIC_TREATMENTS: Mapping[str, AcousticMaterial] = MappingProxyType(
    {
        "TREAT_ENHANCED_CARPET": AcousticMaterial(
            material_id="TREAT_ENHANCED_CARPET",
            name="Enhanced Acoustic Prayer Carpet Assembly (12mm Wool Pile + 10mm Open-Cell Underlay)",
            alpha=(0.08, 0.15, 0.35, 0.65, 0.75, 0.80, 0.80, 0.75),
            scattering=0.10,
            provenance=AcousticProvenance.PROVISIONAL,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="ISO 354 / ODEON Code 4006 / Fraunhofer IBP Report P-BA 144/2018",
            source_archive="project-archive/run_phase3_material_optimization_simulation.py; run_phase3_2_comparative_evaluations.py",
            thickness_mm=22.0,
            mounting="Loose-laid directly over stone slab (reversible, non-adhesive)",
            fire_rating="Class Bfl-s1 (EN 13501-1)",
        ),
        "TREAT_PERF_WOOD_PANELS": AcousticMaterial(
            material_id="TREAT_PERF_WOOD_PANELS",
            name="Decorative Perforated Wood Panels (16mm MDF, P=14%, 40mm Rockwool 45kg/m3, 50mm Air Cavity)",
            alpha=(0.15, 0.35, 0.70, 0.85, 0.75, 0.65, 0.55, 0.45),
            scattering=0.25,
            provenance=AcousticProvenance.PROVISIONAL,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="ISO 354 / Knauf Danoline & Topakustik Laboratory Test Report 2021",
            source_archive="project-archive/run_phase3_material_optimization_simulation.py; run_phase3_2_comparative_evaluations.py",
            thickness_mm=106.0,
            mounting="Freestanding bronze perimeter compression frames with non-marring floor pads",
            fire_rating="Class B-s1,d0 (EN 13501-1)",
        ),
        "TREAT_ACOUSTIC_CURTAINS": AcousticMaterial(
            material_id="TREAT_ACOUSTIC_CURTAINS",
            name="Retractable Heavy Acoustic Curtains (550 g/m2 Velour, 100% Fullness, 100mm Air Gap)",
            alpha=(0.08, 0.15, 0.40, 0.75, 0.85, 0.85, 0.85, 0.80),
            scattering=0.15,
            provenance=AcousticProvenance.VERIFIED_LAB,
            confidence=ConfidenceLevel.HIGH,
            standard_ref="ISO 354 / Gerriets Acoustic Velour Test Certificate G-550",
            source_archive="project-archive/run_phase3_material_optimization_simulation.py; run_phase3_2_comparative_evaluations.py",
            thickness_mm=6.0,
            mounting="Motorized bronze track clamped to window reveals",
            fire_rating="DIN 4102 B1 / EN 13773 Class 1",
        ),
        "TREAT_SUSPENDED_BAFFLES": AcousticMaterial(
            material_id="TREAT_SUSPENDED_BAFFLES",
            name="Suspended Perforated Acoustic Baffles (60mm Baffle, Dual Perforated Face, Basalt Core)",
            alpha=(0.10, 0.25, 0.55, 0.85, 0.95, 0.95, 0.90, 0.85),
            scattering=0.30,
            provenance=AcousticProvenance.PROVISIONAL,
            confidence=ConfidenceLevel.MEDIUM,
            standard_ref="ISO 354 / Ecophon Solo Baffle & Armstrong Architectural Test Suite",
            source_archive="project-archive/run_phase3_material_optimization_simulation.py; run_phase3_2_comparative_evaluations.py",
            thickness_mm=60.0,
            mounting="Suspended via friction clamps from structural tie-rods",
            fire_rating="Class A1 / A2-s1,d0",
        ),
    }
)

_ALL_MATERIALS: Dict[str, AcousticMaterial] = {}
_ALL_MATERIALS.update(BASE_ARCHITECTURAL_MATERIALS)
_ALL_MATERIALS.update(REVERSIBLE_ACOUSTIC_TREATMENTS)
MATERIAL_CATALOG: Mapping[str, AcousticMaterial] = MappingProxyType(_ALL_MATERIALS)


def get_material(material_id: str) -> AcousticMaterial:
    """Return a registered AcousticMaterial by ID or raise KeyError."""
    if material_id not in MATERIAL_CATALOG:
        raise KeyError(f"Unknown acoustic material_id '{material_id}'.")
    return MATERIAL_CATALOG[material_id]


def encode_pachyderm_absorption_code(alpha: Sequence[float]) -> str:
    """Encode 8 octave absorption coefficients [63..8000Hz] into a 16-digit Pachyderm code."""
    return encode_pachyderm_code(alpha)


def format_pachyderm_material_entry(material: AcousticMaterial) -> str:
    """Format a single 'Name:Code' line compatible with Pachyderm Pach_Materials_Library.txt.

    Refactored from project-archive/pachyderm_materials.py without filesystem side effects.
    """
    return f"{material.name}:{material.pach_code}"


def apply_conservative_bounds(
    material: AcousticMaterial,
    reduction_fraction: float = 0.15,
    round_digits: Optional[int] = 2,
) -> AcousticMaterial:
    """Return conservative lower-bound alpha material for PROVISIONAL / unverified materials.

    Refactored and generalized from project-archive/run_phase3_2_comparative_evaluations.py
    (lines 100-118), which preserved VERIFIED_LAB materials fixed while reducing provisional
    treatment absorption by 15%.
    """
    frac = require_finite_float(reduction_fraction, "reduction_fraction")
    if not (0.0 <= frac < 1.0):
        raise ValueError("reduction_fraction must be in [0.0, 1.0).")

    if material.provenance in (AcousticProvenance.VERIFIED_LAB, AcousticProvenance.VERIFIED_STANDARD):
        return material

    scale = 1.0 - frac
    bounded = []
    for a in material.alpha:
        val = max(0.0, min(1.0, a * scale))
        if round_digits is not None:
            val = round(val, round_digits)
        bounded.append(val)

    return AcousticMaterial(
        material_id=material.material_id,
        name=material.name,
        alpha=normalize_octave_tuple(bounded, "bounded_alpha", min_val=0.0, max_val=1.0),
        scattering=material.scattering,
        provenance=AcousticProvenance.CONSERVATIVE_BOUND,
        confidence=ConfidenceLevel.LOW,
        standard_ref=material.standard_ref,
        source_archive=material.source_archive,
        description=material.description,
        thickness_mm=material.thickness_mm,
        mounting=material.mounting,
        fire_rating=material.fire_rating,
        notes=f"Conservative -{frac * 100.0:.1f}% sensitivity reduction applied to {material.provenance.value} values.",
    )
