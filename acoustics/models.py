"""Typed, immutable pure-Python data models for Phase A1 room acoustics."""

from dataclasses import dataclass, field
from enum import Enum
import math
from types import MappingProxyType
from typing import Mapping, Optional, Sequence, Tuple, Union

OCTAVE_BANDS: Tuple[int, ...] = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
NUM_OCTAVE_BANDS: int = len(OCTAVE_BANDS)


class AcousticProvenance(str, Enum):
    """Source classification for acoustic material and environmental parameters."""

    VERIFIED_STANDARD = "VERIFIED_STANDARD"
    VERIFIED_LAB = "VERIFIED_LAB"
    LITERATURE_REFERENCE = "LITERATURE_REFERENCE"
    PROVISIONAL = "PROVISIONAL"
    CONSERVATIVE_BOUND = "CONSERVATIVE_BOUND"
    UNVERIFIED_DESIGN_ASSUMPTION = "UNVERIFIED_DESIGN_ASSUMPTION"


class ConfidenceLevel(str, Enum):
    """Engineering confidence rating for input acoustic properties."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class CalculationMethodology(str, Enum):
    """Explicit calculation methodology tag separating analytical models from 3D simulation."""

    DIFFUSE_FIELD_ANALYTICAL = "DIFFUSE_FIELD_ANALYTICAL"


def require_finite_float(value: object, name: str) -> float:
    """Validate that value is a finite real int/float (rejecting bool, NaN, Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number, got {type(value).__name__}.")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}.")
    return fval


def require_positive_float(value: object, name: str) -> float:
    """Validate that value is a finite real number strictly greater than 0."""
    fval = require_finite_float(value, name)
    if fval <= 0.0:
        raise ValueError(f"{name} must be > 0, got {fval}.")
    return fval


def require_non_negative_float(value: object, name: str) -> float:
    """Validate that value is a finite real number >= 0."""
    fval = require_finite_float(value, name)
    if fval < 0.0:
        raise ValueError(f"{name} must be >= 0, got {fval}.")
    return fval


def require_strict_int(value: object, name: str, minimum: Optional[int] = None) -> int:
    """Validate that value is a strict int (not bool) and meets optional minimum."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}.")
    return value


def normalize_octave_tuple(
    values: Union[Sequence[float], float],
    name: str,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
    allow_scalar: bool = False,
) -> Tuple[float, ...]:
    """Validate and normalize an 8-octave-band float tuple (63..8000 Hz)."""
    if allow_scalar and not isinstance(values, (tuple, list)):
        scalar = require_finite_float(values, name)
        seq = [scalar] * NUM_OCTAVE_BANDS
    elif isinstance(values, (tuple, list)):
        seq = list(values)
    else:
        raise ValueError(f"{name} must be a sequence of {NUM_OCTAVE_BANDS} numbers.")

    if len(seq) != NUM_OCTAVE_BANDS:
        raise ValueError(f"{name} must contain {NUM_OCTAVE_BANDS} octave bands, got {len(seq)}.")

    out = []
    for idx, item in enumerate(seq):
        band = OCTAVE_BANDS[idx]
        fval = require_finite_float(item, f"{name}[{band}Hz]")
        if min_val is not None and fval < min_val:
            raise ValueError(f"{name}[{band}Hz] must be >= {min_val}, got {fval}.")
        if max_val is not None and fval > max_val:
            raise ValueError(f"{name}[{band}Hz] must be <= {max_val}, got {fval}.")
        out.append(fval)
    return tuple(out)


def encode_pachyderm_code(alpha: Sequence[float]) -> str:
    """Encode 8 octave absorption coefficients into Pachyderm 16-digit percent string."""
    validated = normalize_octave_tuple(alpha, "alpha", min_val=0.0, max_val=1.0)
    parts = []
    for val in validated:
        pct = max(0, min(99, int(round(val * 100.0))))
        parts.append(f"{pct:02d}")
    return "".join(parts)


@dataclass(frozen=True)
class AcousticMaterial:
    """8-octave-band acoustic surface material definition with explicit provenance."""

    material_id: str
    name: str
    alpha: Tuple[float, ...]
    scattering: Union[Tuple[float, ...], float]
    provenance: AcousticProvenance
    confidence: ConfidenceLevel
    standard_ref: str
    source_archive: str
    description: str = ""
    thickness_mm: Optional[float] = None
    mounting: str = ""
    fire_rating: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.material_id, str) or not self.material_id.strip():
            raise ValueError("material_id must be a non-empty string.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name must be a non-empty string.")
        norm_alpha = normalize_octave_tuple(self.alpha, "alpha", min_val=0.0, max_val=1.0)
        norm_scat = normalize_octave_tuple(
            self.scattering,
            "scattering",
            min_val=0.0,
            max_val=1.0,
            allow_scalar=True,
        )
        if not isinstance(self.provenance, AcousticProvenance):
            raise ValueError("provenance must be an AcousticProvenance member.")
        if not isinstance(self.confidence, ConfidenceLevel):
            raise ValueError("confidence must be a ConfidenceLevel member.")
        if self.thickness_mm is not None:
            object.__setattr__(self, "thickness_mm", require_positive_float(self.thickness_mm, "thickness_mm"))
        object.__setattr__(self, "alpha", norm_alpha)
        object.__setattr__(self, "scattering", norm_scat)

    @property
    def pach_code(self) -> str:
        """Return 16-digit Pachyderm Pach_Materials_Library absorption code."""
        return encode_pachyderm_code(self.alpha)


@dataclass(frozen=True)
class SurfaceAssignment:
    """Architectural surface boundary region assigned an acoustic material and area."""

    surface_id: str
    material: AcousticMaterial
    area_m2: float
    effective_area_multiplier: float = 1.0
    label: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.surface_id, str) or not self.surface_id.strip():
            raise ValueError("surface_id must be a non-empty string.")
        if not isinstance(self.material, AcousticMaterial):
            raise ValueError("material must be an AcousticMaterial instance.")
        object.__setattr__(self, "area_m2", require_positive_float(self.area_m2, "area_m2"))
        object.__setattr__(
            self,
            "effective_area_multiplier",
            require_positive_float(self.effective_area_multiplier, "effective_area_multiplier"),
        )

    @property
    def effective_area_m2(self) -> float:
        """Acoustic absorbing area accounting for multiplier (e.g. dual-face baffles = 2.0)."""
        return self.area_m2 * self.effective_area_multiplier


@dataclass(frozen=True)
class OccupancySpec:
    """Congregation / audience occupancy absorption and floor-shadowing specification."""

    label: str
    occupant_count: int
    absorption_per_person_sabins: Tuple[float, ...]
    covered_surface_id: Optional[str] = None
    floor_shadow_fraction: float = 0.0
    covered_floor_retention_factor: float = 0.4
    footprint_m2_per_person: float = 0.0
    deduction_mode: str = "shadow_fraction"

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("label must be a non-empty string.")
        require_strict_int(self.occupant_count, "occupant_count", minimum=0)
        norm_abs = normalize_octave_tuple(self.absorption_per_person_sabins, "absorption_per_person_sabins", min_val=0.0)
        sf = require_finite_float(self.floor_shadow_fraction, "floor_shadow_fraction")
        if not (0.0 <= sf <= 1.0):
            raise ValueError("floor_shadow_fraction must be in [0.0, 1.0].")
        rf = require_finite_float(self.covered_floor_retention_factor, "covered_floor_retention_factor")
        if not (0.0 <= rf <= 1.0):
            raise ValueError("covered_floor_retention_factor must be in [0.0, 1.0].")
        fp = require_non_negative_float(self.footprint_m2_per_person, "footprint_m2_per_person")
        if self.deduction_mode not in ("shadow_fraction", "per_person_footprint"):
            raise ValueError("deduction_mode must be 'shadow_fraction' or 'per_person_footprint'.")
        object.__setattr__(self, "absorption_per_person_sabins", norm_abs)
        object.__setattr__(self, "floor_shadow_fraction", sf)
        object.__setattr__(self, "covered_floor_retention_factor", rf)
        object.__setattr__(self, "footprint_m2_per_person", fp)


@dataclass(frozen=True)
class AcousticEnvironment:
    """Air medium physical properties for room acoustics propagation and attenuation."""

    temperature_c: float = 20.0
    relative_humidity_pct: float = 50.0
    speed_of_sound_m_s: float = 343.2
    air_density_kg_m3: float = 1.204
    air_attenuation_4m: Tuple[float, ...] = (0.0001, 0.0003, 0.0009, 0.0022, 0.0044, 0.0094, 0.0264, 0.0930)

    def __post_init__(self) -> None:
        require_finite_float(self.temperature_c, "temperature_c")
        rh = require_finite_float(self.relative_humidity_pct, "relative_humidity_pct")
        if not (0.0 <= rh <= 100.0):
            raise ValueError("relative_humidity_pct must be in [0.0, 100.0].")
        object.__setattr__(self, "speed_of_sound_m_s", require_positive_float(self.speed_of_sound_m_s, "speed_of_sound_m_s"))
        object.__setattr__(self, "air_density_kg_m3", require_positive_float(self.air_density_kg_m3, "air_density_kg_m3"))
        object.__setattr__(
            self,
            "air_attenuation_4m",
            normalize_octave_tuple(self.air_attenuation_4m, "air_attenuation_4m", min_val=0.0),
        )


@dataclass(frozen=True)
class RoomAcousticSpec:
    """Venue-agnostic enclosure specification for Phase A1 analytical acoustics."""

    room_id: str
    name: str
    volume_m3: float
    surfaces: Tuple[SurfaceAssignment, ...]
    total_surface_area_m2: Optional[float] = None
    source_directivity_q: float = 1.0
    environment: AcousticEnvironment = field(default_factory=AcousticEnvironment)
    occupancy: Optional[OccupancySpec] = None
    ambient_noise_db: Optional[Tuple[float, ...]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.room_id, str) or not self.room_id.strip():
            raise ValueError("room_id must be a non-empty string.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name must be a non-empty string.")
        object.__setattr__(self, "volume_m3", require_positive_float(self.volume_m3, "volume_m3"))
        surfaces_t = tuple(self.surfaces)
        if not surfaces_t:
            raise ValueError("RoomAcousticSpec requires at least one SurfaceAssignment.")
        seen_ids = set()
        for s in surfaces_t:
            if not isinstance(s, SurfaceAssignment):
                raise ValueError("surfaces must contain SurfaceAssignment objects.")
            if s.surface_id in seen_ids:
                raise ValueError(f"Duplicate surface_id '{s.surface_id}' in RoomAcousticSpec.")
            seen_ids.add(s.surface_id)
        object.__setattr__(self, "surfaces", surfaces_t)

        if self.total_surface_area_m2 is not None:
            s_tot = require_positive_float(self.total_surface_area_m2, "total_surface_area_m2")
        else:
            s_tot = sum(s.effective_area_m2 for s in surfaces_t)
        object.__setattr__(self, "total_surface_area_m2", s_tot)
        object.__setattr__(self, "source_directivity_q", require_positive_float(self.source_directivity_q, "source_directivity_q"))
        if self.ambient_noise_db is not None:
            object.__setattr__(
                self,
                "ambient_noise_db",
                normalize_octave_tuple(self.ambient_noise_db, "ambient_noise_db"),
            )


@dataclass(frozen=True)
class BandAcousticResult:
    """Analytical diffuse-field acoustic result for a single octave band."""

    frequency_hz: int
    surface_absorption_sabins: float
    occupancy_absorption_sabins: float
    air_absorption_4mv_sabins: float
    total_absorption_sabins: float
    mean_alpha: float
    t60_sabine_s: float
    t60_eyring_s: float
    t60_millington_sette_s: float
    room_constant_m2: float
    critical_distance_m: float
    surface_breakdown_sabins: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "surface_breakdown_sabins",
            MappingProxyType(dict(self.surface_breakdown_sabins)),
        )


@dataclass(frozen=True)
class AnalyticalRoomStudyResult:
    """Complete diffuse-field analytical acoustic study (explicitly NOT 3D ray tracing)."""

    room_id: str
    room_name: str
    methodology: CalculationMethodology
    is_3d_ray_tracing: bool
    volume_m3: float
    total_surface_area_m2: float
    mean_free_path_m: float
    occupancy_label: str
    bands: Tuple[BandAcousticResult, ...]
    rt60_mid_sabine_s: float
    rt60_mid_eyring_s: float
    rt60_mid_millington_sette_s: float
    diffuse_c50_mid_db: float
    diffuse_c80_mid_db: float
    diffuse_d50_mid_pct: float
    nc_rating: Optional[int]
    ambient_spl_a_dba: Optional[float]
    ambient_spl_c_dbc: Optional[float]
    provenance_summary: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    warnings: Tuple[str, ...] = ()
    assumptions_disclaimer: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "bands", tuple(self.bands))
        object.__setattr__(self, "provenance_summary", MappingProxyType(dict(self.provenance_summary)))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        object.__setattr__(self, "assumptions_disclaimer", tuple(self.assumptions_disclaimer))


@dataclass(frozen=True)
class SensitivityStudyResult:
    """Comparison of nominal vs conservative-bound material performance on provisional items."""

    room_id: str
    reduction_fraction: float
    nominal_result: AnalyticalRoomStudyResult
    conservative_result: AnalyticalRoomStudyResult
    adjusted_material_ids: Tuple[str, ...]
    unchanged_material_ids: Tuple[str, ...]
    delta_rt60_mid_eyring_s: float
    delta_rt60_mid_sabine_s: float
