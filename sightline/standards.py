"""Standards & assumptions engine with source traceability (FIFA / UEFA / Arena briefs).

Strictly separates verifiable hard engineering checks from configurable design preferences
and never claims full statutory code compliance across unverified jurisdictions/clauses.
"""

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Dict, List, Mapping, Optional, Tuple

from sightline.geometry_models import SightlineScenePlan
from sightline.multi_tier import MultiTierVisibilitySummary
from sightline.ray_models import SceneVisibilityReport


class ConstraintKind(str, Enum):
    """Distinguishes hard analytical/code bounds from configurable design preferences."""

    HARD_CONSTRAINT = "HARD_CONSTRAINT"
    DESIGN_PREFERENCE = "DESIGN_PREFERENCE"


@dataclass(frozen=True)
class StandardReference:
    """Traceable external standard or engineering guideline citation."""

    source_id: str
    title: str
    url: str
    edition_note: str


@dataclass(frozen=True)
class StandardConstraint:
    """Single checkable criterion in a StandardsProfile."""

    criterion_id: str
    name: str
    kind: ConstraintKind
    threshold_value: float
    unit: str
    comparator: str
    source_id: str
    clause_note: str
    publication_edition: str = ""
    clause_reference: str = ""
    verification_status: str = "PUBLISHED_GUIDELINE"
    jurisdiction_note: str = "Subject to national building code & local AHJ approval"


@dataclass(frozen=True)
class StandardsProfile:
    """Configurable benchmark profile pairing traceable references with engineering checks."""

    profile_id: str
    name: str
    references: Tuple[StandardReference, ...]
    constraints: Tuple[StandardConstraint, ...]
    disclaimer: str


@dataclass(frozen=True)
class ComplianceCheckItem:
    """Measured scene outcome for a single StandardConstraint."""

    criterion_id: str
    name: str
    kind: ConstraintKind
    measured_value: Optional[float]
    threshold_value: float
    unit: str
    comparator: str
    passed: Optional[bool]
    source_id: str
    note: str


@dataclass(frozen=True)
class StandardsAuditReport:
    """Complete standards evaluation report distinguishing hard checks vs design targets."""

    plan_id: str
    profile_id: str
    hard_constraints_passed: bool
    preference_checks_passed: bool
    items: Tuple[ComplianceCheckItem, ...]
    references: Tuple[StandardReference, ...]
    disclaimer: str
    summary_counts: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "references", tuple(self.references))
        object.__setattr__(self, "summary_counts", MappingProxyType(dict(self.summary_counts)))


_FIFA_REF = StandardReference(
    source_id="FIFA_STADIUM_BOWL",
    title="FIFA Stadium Guidelines — General Process Guidelines: Stadium Bowl",
    url="https://legal.fifa.com/innovation/stadium-guidelines/general-process-guidelines/design/stadium-bowl",
    edition_note="Reference benchmark; local building code clauses still govern execution.",
)

_UEFA_REF = StandardReference(
    source_id="UEFA_STADIUM_GUIDE",
    title="UEFA Stadium Infrastructure / Guide to Quality Stadiums",
    url="https://editorial.uefa.com/resources/0263-10d1d33a7bb7-0a19f95316ed-1000/uefa_stadium_guide_september.pdf",
    edition_note="Reference benchmark; verify tournament Category & national statutory requirements.",
)

_INTERNAL_ARENA_REF = StandardReference(
    source_id="INTERNAL_ARENA_BRIEF",
    title="Arena Sightline Engine Configurable Project Brief Defaults",
    url="local://sightline/models.py",
    edition_note="Configurable project baseline (UNVERIFIED_DESIGN_ASSUMPTION where uncalibrated).",
)

_STANDARD_DISCLAIMER = (
    "Standards audit checks measurable geometry, C-values, high-ball sightlines, wheelchair deck footprint, "
    "and aisle limits against published reference thresholds only. It does NOT certify full statutory, "
    "structural, fire-egress, or jurisdiction-specific tournament compliance."
)

FIFA_STADIUM_BOWL_GUIDELINE = StandardsProfile(
    profile_id="FIFA_STADIUM_BOWL_GUIDELINE",
    name="FIFA Stadium Bowl Reference Profile",
    references=(_FIFA_REF,),
    constraints=(
        StandardConstraint("C_MIN_HARD", "Absolute Minimum C-Value", ConstraintKind.HARD_CONSTRAINT, 0.060, "m", ">=", "FIFA_STADIUM_BOWL", "60 mm absolute minimum C-value", "FIFA Stadium Guidelines (online)", "Stadium Bowl — Sightlines / C-Value", "PUBLISHED_GUIDELINE"),
        StandardConstraint("C_TARGET_PREF", "Recommended Standard C-Value", ConstraintKind.DESIGN_PREFERENCE, 0.090, "m", ">=", "FIFA_STADIUM_BOWL", "90 mm standard good viewing C-value", "FIFA Stadium Guidelines (online)", "Stadium Bowl — Sightlines / C-Value", "PUBLISHED_GUIDELINE"),
        StandardConstraint("C_OPTIMAL_PREF", "Optimal / VIP C-Value", ConstraintKind.DESIGN_PREFERENCE, 0.120, "m", ">=", "FIFA_STADIUM_BOWL", "120 mm optimal sightline C-value", "FIFA Stadium Guidelines (online)", "Stadium Bowl — Sightlines / C-Value", "PUBLISHED_GUIDELINE"),
        StandardConstraint("RAKE_MAX_HARD", "Maximum Bowl Rake Angle", ConstraintKind.HARD_CONSTRAINT, 34.0, "deg", "<=", "FIFA_STADIUM_BOWL", "34 deg typical maximum seating rake", "FIFA Stadium Guidelines (online)", "Stadium Bowl — Seating Gradient", "PUBLISHED_GUIDELINE"),
        StandardConstraint("AISLE_WIDTH_MIN", "Minimum Radial Aisle Width", ConstraintKind.HARD_CONSTRAINT, 1.20, "m", ">=", "FIFA_STADIUM_BOWL", "1.20 m clear stair aisle corridor", "FIFA / SGSA Green Guide Ch. 11", "Vomitories & Radial Gangways (varies by local fire code)", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("MAX_SEATS_BETWEEN_AISLES", "Maximum Seats Between Aisles", ConstraintKind.HARD_CONSTRAINT, 14.0, "seats", "<=", "FIFA_STADIUM_BOWL", "Max 14 seats between radial aisles without dual-egress override", "SGSA Green Guide / Common Bowl Egress Rule", "Row Gangway Spacing (local fire code governs)", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("WHEELCHAIR_DIM_MIN", "Minimum Wheelchair Bay Width & Depth", ConstraintKind.HARD_CONSTRAINT, 1.40, "m", ">=", "FIFA_STADIUM_BOWL", "1.40 m x 1.40 m wheelchair + companion footprint", "FIFA Stadium Guidelines / UEFA Accessibility", "Accessible Viewing Spaces (900 mm + 500 mm)", "PUBLISHED_GUIDELINE"),
        StandardConstraint("HIGH_BALL_CLEAR_PCT", "High-Ball 15 m / 5 m Clear Rate", ConstraintKind.DESIGN_PREFERENCE, 95.0, "%", ">=", "FIFA_STADIUM_BOWL", "High-ball lines 15 m above pitch center / 5 m far touchline", "FIFA Stadium Guidelines (online)", "Stadium Bowl — Overhang / High-Ball Lines", "PUBLISHED_GUIDELINE"),
    ),
    disclaimer=_STANDARD_DISCLAIMER,
)

UEFA_STADIUM_GUIDE_PROFILE = StandardsProfile(
    profile_id="UEFA_STADIUM_GUIDE_PROFILE",
    name="UEFA Stadium Guide Reference Profile",
    references=(_UEFA_REF,),
    constraints=(
        StandardConstraint("C_MIN_HARD", "Minimum C-Value Threshold", ConstraintKind.HARD_CONSTRAINT, 0.060, "m", ">=", "UEFA_STADIUM_GUIDE", "60 mm absolute minimum C-value", "UEFA Guide to Quality Stadiums (Sept 2011 / Category regs)", "Sec. 4 Bowl Sightlines", "PUBLISHED_GUIDELINE"),
        StandardConstraint("C_TARGET_PREF", "Recommended Minimum C-Value", ConstraintKind.DESIGN_PREFERENCE, 0.090, "m", ">=", "UEFA_STADIUM_GUIDE", "90 mm recommended C-value", "UEFA Guide to Quality Stadiums", "Sec. 4 Bowl Sightlines", "PUBLISHED_GUIDELINE"),
        StandardConstraint("RAKE_MAX_HARD", "Maximum Seating Tier Rake", ConstraintKind.HARD_CONSTRAINT, 34.0, "deg", "<=", "UEFA_STADIUM_GUIDE", "34 deg steepness ceiling", "UEFA Guide to Quality Stadiums", "Sec. 4 Tier Gradient", "PUBLISHED_GUIDELINE"),
        StandardConstraint("AISLE_WIDTH_MIN", "Minimum Stepped Aisle Width", ConstraintKind.HARD_CONSTRAINT, 1.20, "m", ">=", "UEFA_STADIUM_GUIDE", "1.20 m aisle width", "UEFA Guide to Quality Stadiums", "Circulation & Egress (local code governs)", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("MAX_SEATS_BETWEEN_AISLES", "Maximum Seats Between Aisles", ConstraintKind.HARD_CONSTRAINT, 14.0, "seats", "<=", "UEFA_STADIUM_GUIDE", "14 seats per bay default egress limit", "UEFA / National Egress Practice", "Gangway Access (local code governs)", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("WHEELCHAIR_DIM_MIN", "Accessible Wheelchair Footprint", ConstraintKind.HARD_CONSTRAINT, 1.40, "m", ">=", "UEFA_STADIUM_GUIDE", "1.40 m wheelchair bay minimum dimension", "UEFA Accessibility Guidelines", "Wheelchair Viewing Deck", "PUBLISHED_GUIDELINE"),
        StandardConstraint("HIGH_BALL_CLEAR_PCT", "High-Ball Visibility Clear Rate", ConstraintKind.DESIGN_PREFERENCE, 95.0, "%", ">=", "UEFA_STADIUM_GUIDE", "High-ball clearance check", "UEFA Guide to Quality Stadiums", "Overhang & Scoreboard Obstruction", "PUBLISHED_GUIDELINE"),
    ),
    disclaimer=_STANDARD_DISCLAIMER,
)

GENERIC_INDOOR_ARENA_BRIEF = StandardsProfile(
    profile_id="GENERIC_INDOOR_ARENA_BRIEF",
    name="Configurable Indoor Arena Baseline",
    references=(_INTERNAL_ARENA_REF,),
    constraints=(
        StandardConstraint("C_MIN_HARD", "Minimum Analytical C-Value", ConstraintKind.HARD_CONSTRAINT, 0.090, "m", ">=", "INTERNAL_ARENA_BRIEF", "90 mm indoor arena baseline", "Project Brief Configurable", "Internal Baseline", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("C_OPTIMAL_PREF", "Target Sightline C-Value", ConstraintKind.DESIGN_PREFERENCE, 0.120, "m", ">=", "INTERNAL_ARENA_BRIEF", "120 mm comfortable indoor baseline", "Project Brief Configurable", "Internal Baseline", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("RAKE_MAX_HARD", "Maximum Bowl Rake Angle", ConstraintKind.HARD_CONSTRAINT, 35.0, "deg", "<=", "INTERNAL_ARENA_BRIEF", "35 deg configurable indoor rake cap", "Project Brief Configurable", "Internal Baseline", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("AISLE_WIDTH_MIN", "Minimum Aisle Width", ConstraintKind.HARD_CONSTRAINT, 1.10, "m", ">=", "INTERNAL_ARENA_BRIEF", "1.10 m minimum radial aisle", "Project Brief Configurable", "Internal Baseline", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
        StandardConstraint("MAX_SEATS_BETWEEN_AISLES", "Maximum Seats Between Aisles", ConstraintKind.HARD_CONSTRAINT, 14.0, "seats", "<=", "INTERNAL_ARENA_BRIEF", "14 seats per bay configurable bound", "Project Brief Configurable", "Internal Baseline", "UNVERIFIED_JURISDICTIONAL_ASSUMPTION"),
    ),
    disclaimer=_STANDARD_DISCLAIMER,
)


def _compare(val: float, comparator: str, thresh: float, tol: float = 1e-6) -> bool:
    if comparator == ">=":
        return val + tol >= thresh
    if comparator == "<=":
        return val - tol <= thresh
    raise ValueError(f"Unsupported comparator '{comparator}'.")


def audit_scene_against_standard(
    scene: SightlineScenePlan,
    visibility_report: SceneVisibilityReport,
    profile: StandardsProfile = FIFA_STADIUM_BOWL_GUIDELINE,
    multi_tier_summary: Optional[MultiTierVisibilitySummary] = None,
) -> StandardsAuditReport:
    """Audit scene geometry, C-values, wheelchair bays & 3D sightlines against StandardsProfile."""
    seat_c_vals = [s.analytical_c_prev_row_m for s in scene.seats if s.analytical_c_prev_row_m is not None]
    study_c_vals = [r.c_value_prev_row_m for r in scene.study_result.rows if r.c_value_prev_row_m is not None]
    all_c_vals = seat_c_vals if seat_c_vals else study_c_vals
    min_c = min(all_c_vals) if all_c_vals else None
    max_rake = scene.study_result.max_abs_rake_angle_deg
    min_aisle_w = min((a.width_m for a in scene.aisles), default=None)

    bay_counts: Dict[Tuple[str, int, int], int] = {}
    for s in scene.seats:
        key = (s.tier_id, s.row_number, s.bay_index)
        bay_counts[key] = bay_counts.get(key, 0) + 1
    max_bay_seats: Optional[float] = float(max(bay_counts.values())) if bay_counts else None

    min_wc_dim: Optional[float] = None
    if scene.wheelchair_bays:
        min_wc_dim = min(min(wb.deck_width_m, wb.deck_depth_m) for wb in scene.wheelchair_bays)

    hb_pct: Optional[float] = None
    if multi_tier_summary is not None and multi_tier_summary.per_tier_high_ball_clear:
        tot_c = sum(v[0] for v in multi_tier_summary.per_tier_high_ball_clear.values())
        tot_n = sum(v[1] for v in multi_tier_summary.per_tier_high_ball_clear.values())
        if tot_n > 0:
            hb_pct = 100.0 * (float(tot_c) / float(tot_n))
    else:
        hb_rays = [r for r in visibility_report.ray_results if r.focal_priority.value == "HIGH_BALL"]
        if hb_rays:
            hb_pct = 100.0 * (sum(1 for r in hb_rays if r.is_clear_3d) / float(len(hb_rays)))

    measured_lookup: Dict[str, Tuple[Optional[float], str]] = {
        "C_MIN_HARD": (min_c, "Lowest inter-row analytical C-value across all built seats/tiers"),
        "C_TARGET_PREF": (min_c, "Lowest inter-row analytical C-value across all built seats/tiers"),
        "C_OPTIMAL_PREF": (min_c, "Lowest inter-row analytical C-value across all built seats/tiers"),
        "RAKE_MAX_HARD": (max_rake, "Maximum absolute seating rake angle"),
        "AISLE_WIDTH_MIN": (min_aisle_w, "Narrowest built aisle width"),
        "MAX_SEATS_BETWEEN_AISLES": (max_bay_seats, "Peak seat count in any (tier, row, bay) segment"),
        "WHEELCHAIR_DIM_MIN": (
            min_wc_dim,
            "Smallest wheelchair bay footprint dimension" if min_wc_dim is not None else "No wheelchair bays attached in scene",
        ),
        "HIGH_BALL_CLEAR_PCT": (
            hb_pct,
            "High-ball ray clearance percentage" if hb_pct is not None else "No HIGH_BALL focals evaluated in scene",
        ),
    }

    items: List[ComplianceCheckItem] = []
    hard_ok = True
    pref_ok = True
    pass_cnt = 0
    fail_cnt = 0
    na_cnt = 0

    for c in profile.constraints:
        val, note = measured_lookup.get(c.criterion_id, (None, "Metric not present in scene"))
        if val is None:
            passed = None
            na_cnt += 1
        else:
            passed = _compare(val, c.comparator, c.threshold_value)
            if passed:
                pass_cnt += 1
            else:
                fail_cnt += 1
                if c.kind == ConstraintKind.HARD_CONSTRAINT:
                    hard_ok = False
                else:
                    pref_ok = False
        items.append(
            ComplianceCheckItem(
                criterion_id=c.criterion_id,
                name=c.name,
                kind=c.kind,
                measured_value=round(val, 6) if val is not None else None,
                threshold_value=c.threshold_value,
                unit=c.unit,
                comparator=c.comparator,
                passed=passed,
                source_id=c.source_id,
                note=note,
            )
        )

    return StandardsAuditReport(
        plan_id=scene.plan_id,
        profile_id=profile.profile_id,
        hard_constraints_passed=hard_ok,
        preference_checks_passed=pref_ok,
        items=tuple(items),
        references=profile.references,
        disclaimer=profile.disclaimer,
        summary_counts={"passed": pass_cnt, "failed": fail_cnt, "not_applicable": na_cnt},
    )
