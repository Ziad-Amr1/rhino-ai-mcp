"""Typed data models for the pure-Python architectural sightline engine.

All linear dimensions use explicit unit suffixes (_m) and angles use (_deg).
Every model carries explicit provenance tags distinguishing official lecture
material, references reproduced inside the lecture, assignment briefs, external
out-of-course references, and unverified design assumptions.
"""

from dataclasses import dataclass, field
from enum import Enum
import math
from types import MappingProxyType
from typing import Dict, Mapping, Optional, Tuple


class ProvenanceTag(str, Enum):
    """Origin classification for sightline parameters and thresholds."""

    OFFICIAL_LECTURE = "OFFICIAL_LECTURE"
    LECTURE_REPRODUCED_REFERENCE = "LECTURE_REPRODUCED_REFERENCE"
    ASSIGNMENT_BRIEF = "ASSIGNMENT_BRIEF"
    STUDENT_EXAMPLE = "STUDENT_EXAMPLE"
    EXTERNAL_REFERENCE_OUTSIDE_COURSE = "EXTERNAL_REFERENCE_OUTSIDE_COURSE"
    UNVERIFIED_DESIGN_ASSUMPTION = "UNVERIFIED_DESIGN_ASSUMPTION"
    ENGINEERING_DERIVATION = "ENGINEERING_DERIVATION"


class ArenaScenario(str, Enum):
    """Operational modes for the 10,000-seat multipurpose arena."""

    SPORTS_BASKETBALL = "SPORTS_BASKETBALL"
    CONCERT_END_STAGE = "CONCERT_END_STAGE"


class FloorProfileMode(str, Enum):
    """Vertical section generation method for a seating bank."""

    ISOCIDOMAL = "ISOCIDOMAL"
    CONSTANT_RISE = "CONSTANT_RISE"
    ZONED_CONSTANT_RISE = "ZONED_CONSTANT_RISE"


@dataclass(frozen=True)
class AisleStepDecomposition:
    """Decomposition of a seating row elevation rise into walkable aisle steps."""

    row_elevation_rise_m: float
    feasible: bool
    aisle_steps_per_row: Optional[int]
    intermediate_steps: Optional[int]
    aisle_step_riser_m: Optional[float]
    aisle_step_going_m: Optional[float]
    min_riser_m: float
    max_riser_m: float
    min_going_m: float
    reason: str


def _default_provenance_map() -> Dict[str, ProvenanceTag]:
    """Return default provenance classifications anchored to Phase 0 audit."""
    return {
        "num_rows": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "stage_height_m": ProvenanceTag.OFFICIAL_LECTURE,
        "aps_height_above_stage_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "first_row_distance_m": ProvenanceTag.OFFICIAL_LECTURE,
        "first_row_floor_elevation_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "row_tread_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "eye_height_m": ProvenanceTag.OFFICIAL_LECTURE,
        "head_top_offset_m": ProvenanceTag.OFFICIAL_LECTURE,
        "target_c_value_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "staggered": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "seat_width_m": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "head_width_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "interpupillary_distance_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "min_aisle_riser_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "max_aisle_riser_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "min_aisle_going_m": ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION,
        "max_rake_angle_deg": ProvenanceTag.LECTURE_REPRODUCED_REFERENCE,
        "max_upward_gaze_deg": ProvenanceTag.OFFICIAL_LECTURE,
        "max_downward_gaze_deg": ProvenanceTag.OFFICIAL_LECTURE,
        "target_focal_width_m": ProvenanceTag.ASSIGNMENT_BRIEF,
    }


def _is_valid_finite_number(value: object) -> bool:
    """Return True if value is a finite real int/float (excluding bool)."""
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


@dataclass(frozen=True)
class SightlineParameters:
    """Complete input specification for an analytical sightline bank."""

    num_rows: int
    first_row_distance_m: float
    row_tread_m: float
    stage_height_m: float
    aps_height_above_stage_m: float = 0.05
    first_row_floor_elevation_m: Optional[float] = None
    first_row_eye_above_aps_m: Optional[float] = None
    eye_height_m: float = 1.12
    head_top_offset_m: float = 0.13
    target_c_value_m: float = 0.120
    staggered: bool = False
    seat_width_m: float = 0.530
    head_width_m: float = 0.180
    interpupillary_distance_m: float = 0.063
    min_aisle_riser_m: float = 0.100
    max_aisle_riser_m: float = 0.180
    min_aisle_going_m: float = 0.280
    max_rake_angle_deg: float = 35.0
    max_upward_gaze_deg: float = 25.0
    max_downward_gaze_deg: float = 30.0
    target_focal_width_m: float = 24.0
    scenario: Optional[ArenaScenario] = None
    provenance: Mapping[str, ProvenanceTag] = field(default_factory=_default_provenance_map)

    def __post_init__(self) -> None:
        merged = _default_provenance_map()
        if self.provenance:
            merged.update(dict(self.provenance))
        object.__setattr__(self, "provenance", MappingProxyType(merged))

        if self.first_row_floor_elevation_m is not None and self.first_row_eye_above_aps_m is not None:
            checked = {
                "first_row_floor_elevation_m": self.first_row_floor_elevation_m,
                "first_row_eye_above_aps_m": self.first_row_eye_above_aps_m,
                "eye_height_m": self.eye_height_m,
                "stage_height_m": self.stage_height_m,
                "aps_height_above_stage_m": self.aps_height_above_stage_m,
            }
            for name, val in checked.items():
                if not _is_valid_finite_number(val):
                    raise ValueError(f"{name} must be a finite real number.")
            implied_e1 = (self.first_row_floor_elevation_m + self.eye_height_m) - self.aps_elevation_m
            if abs(implied_e1 - self.first_row_eye_above_aps_m) > 1e-9:
                raise ValueError(
                    "Conflicting first-row elevation inputs: first_row_floor_elevation_m "
                    f"({self.first_row_floor_elevation_m:.4f} m) implies E1={implied_e1:.4f} m, "
                    f"which conflicts with first_row_eye_above_aps_m={self.first_row_eye_above_aps_m:.4f} m."
                )

    @property
    def aps_elevation_m(self) -> float:
        """Global elevation of the Arrival Point of Sight (APS) above datum."""
        return self.stage_height_m + self.aps_height_above_stage_m

    @property
    def resolved_e1_m(self) -> float:
        """Row-1 eye elevation relative to APS (positive when eye is above APS)."""
        if self.first_row_eye_above_aps_m is not None:
            return self.first_row_eye_above_aps_m
        floor_z = 0.0 if self.first_row_floor_elevation_m is None else self.first_row_floor_elevation_m
        return (floor_z + self.eye_height_m) - self.aps_elevation_m

    @property
    def resolved_first_row_floor_elevation_m(self) -> float:
        """Global floor elevation of Row 1 consistent with resolved_e1_m."""
        return self.aps_elevation_m + self.resolved_e1_m - self.eye_height_m


@dataclass(frozen=True)
class ZoneSpec:
    """Single linear constant-rise zone within a stepped seating bowl."""

    name: str
    row_count: int
    row_elevation_rise_m: float
    row_tread_m: Optional[float] = None


@dataclass(frozen=True)
class RowSightlineResult:
    """Analytical sightline, step, and viewing-angle evaluation for one row."""

    row_number: int
    distance_from_aps_m: float
    eye_elevation_above_aps_m: float
    eye_elevation_global_m: float
    floor_elevation_global_m: float
    row_elevation_rise_m: float
    rake_angle_deg: float
    is_reverse_slope: bool
    rake_compliant: bool
    aisle_steps: AisleStepDecomposition
    c_value_prev_row_m: Optional[float]
    c_value_two_rows_ahead_m: Optional[float]
    c_ratio_2_to_1: Optional[float]
    clears_prev_row_head: Optional[bool]
    clears_two_rows_ahead_head: Optional[bool]
    meets_target_c_prev_row: Optional[bool]
    two_row_clearance_vs_double_target_c_m: Optional[float]
    vertical_sightline_angle_deg: float
    vertical_gaze_compliant: bool
    horizontal_subtended_angle_deg: float
    visibility_distance_m: float


@dataclass(frozen=True)
class StaggerAnalysisResult:
    """Simplified 2D rectilinear lateral window evaluation for staggered seating."""

    seat_width_m: float
    stagger_offset_m: float
    head_width_m: float
    tread_m: float
    interpupillary_distance_m: float
    clear_half_window_monocular_m: float
    clear_half_window_binocular_m: float
    max_oblique_angle_monocular_deg: float
    max_oblique_angle_binocular_deg: float
    evaluation_row_distance_m: Optional[float]
    target_half_width_exceeds_monocular_window_at_second_row: Optional[bool]
    target_half_width_exceeds_binocular_window_at_second_row: Optional[bool]
    oblique_occlusion_warning: Optional[str]
    limitations: Tuple[str, ...]


@dataclass(frozen=True)
class StaggerRayTestResult:
    """Simplified 2D rectilinear plan-projection check past staggered row (n-1) heads."""

    row_distance_m: float
    target_x_m: float
    oblique_angle_deg: float
    ray_x_at_prev_row_m: float
    nearest_prev_row_head_center_m: float
    lateral_clearance_to_prev_row_head_m: float
    hits_prev_row_head: bool
    model_assumption: str


@dataclass(frozen=True)
class RailingCheckResult:
    """Geometric sightline check over a configurable balcony/VIP solid railing."""

    railing_solid_height_m: float
    railing_total_height_m: float
    railing_distance_forward_of_eye_m: float
    sightline_height_at_railing_above_floor_m: float
    clearance_margin_m: float
    clear_of_solid_railing: bool
    provenance: ProvenanceTag = ProvenanceTag.UNVERIFIED_DESIGN_ASSUMPTION
    warning: str = (
        "Railing heights are unverified configurable design assumptions; "
        "verify solid/guard heights against governing local building codes."
    )


@dataclass(frozen=True)
class VisualConeCheckResult:
    """Horizontal plan viewing-cone evaluation across front, mid, and rear rows."""

    zone1_front_angle_deg: float
    zone1_compliant: bool
    zone2_mid_angle_deg: Optional[float]
    zone2_compliant: Optional[bool]
    zone3_rear_angle_deg: Optional[float]
    zone3_compliant: Optional[bool]
    max_visibility_distance_m: float
    distance_category: str


@dataclass(frozen=True)
class SightlineStudyResult:
    """Complete analytical evaluation of a seating bank profile."""

    profile_mode: FloorProfileMode
    parameters: SightlineParameters
    rows: Tuple[RowSightlineResult, ...]
    all_rakes_compliant: bool
    has_reverse_slope: bool
    all_aisle_steps_feasible: bool
    infeasible_aisle_rows: Tuple[int, ...]
    aisle_riser_uniform_within_zones: bool
    all_rows_meet_target_c: bool
    all_rows_clear_governing_head: bool
    all_vertical_gaze_compliant: bool
    min_c_prev_row_m: Optional[float]
    min_c_two_rows_ahead_m: Optional[float]
    max_abs_rake_angle_deg: float
    stagger_analysis: Optional[StaggerAnalysisResult]
    visual_cone: VisualConeCheckResult
    warnings: Tuple[str, ...]
