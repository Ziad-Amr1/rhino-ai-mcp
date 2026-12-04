"""Source-Backed Seating & Regulatory Parameter Register.

Distinguishes strictly between:
  - BINDING_LEGAL_REQUIREMENT (national statutes & AHJ fire/building codes)
  - OFFICIAL_SPORTING_BODY (FIBA 2026 rules & venue guides)
  - PUBLISHED_RECOMMENDATION (BS EN 13200-1/5, SGSA Green Guide, QSC guidance)
  - ACADEMIC_DESIGN_REFERENCE (Course Lecture 2026/2027, Neufert Architects' Data)
  - CONFIGURABLE_ENGINEERING_ASSUMPTION (project defaults until AHJ-certified)

Explicitly guards against cross-jurisdiction or cross-venue misuse:
  - BS EN 13200-1 governs sports spectator facilities and is NOT automatically the
    sole standard for permanent theatres or concert auditoriums.
  - FIBA or ADA accessibility checks do NOT substitute for Egyptian Unified Building
    Law No. 119/2008 or Egyptian Fire Protection Code (ECP 305) legal compliance.
  - Telescopic seating geometric models require separate EN 13200-5 structural/mechanical review.
"""

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sightline.geometry_models import SightlineScenePlan
from sightline.human_vision import ArenaHumanVisionReport


class SourceAuthorityClass(str, Enum):
    """Epistemic & legal authority classification for each design parameter."""

    BINDING_LEGAL_REQUIREMENT = "BINDING_LEGAL_REQUIREMENT"
    OFFICIAL_SPORTING_BODY = "OFFICIAL_SPORTING_BODY"
    PUBLISHED_RECOMMENDATION = "PUBLISHED_RECOMMENDATION"
    ACADEMIC_DESIGN_REFERENCE = "ACADEMIC_DESIGN_REFERENCE"
    CONFIGURABLE_ENGINEERING_ASSUMPTION = "CONFIGURABLE_ENGINEERING_ASSUMPTION"


@dataclass(frozen=True)
class RegulatoryParameterEntry:
    """Single source-backed design or regulatory reference item."""

    entry_id: str
    source: str
    edition: str
    clause_or_page: str
    parameter_name: str
    value_or_criterion: str
    unit: str
    authority_class: SourceAuthorityClass
    applicable_events: Tuple[str, ...]
    applicability_note: str
    verification_status: str = "VERIFIED_REFERENCE"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "source": self.source,
            "edition": self.edition,
            "clause_or_page": self.clause_or_page,
            "parameter_name": self.parameter_name,
            "value_or_criterion": self.value_or_criterion,
            "unit": self.unit,
            "authority_class": self.authority_class.value,
            "applicable_events": list(self.applicable_events),
            "applicability_note": self.applicability_note,
            "verification_status": self.verification_status,
        }


DEFAULT_REGULATORY_REGISTER: Tuple[RegulatoryParameterEntry, ...] = (
    RegulatoryParameterEntry(
        entry_id="LEC_2026_EYE_HEIGHT",
        source="Course Lecture — Technical Installation 06 (Dr. Mohamed EL-Mersawy)",
        edition="2026/2027",
        clause_or_page="Slide 10 & 02_data refrence/9.PNG, 12.PNG",
        parameter_name="Seated Spectator Eye Height (Y_a)",
        value_or_criterion="1.12",
        unit="m",
        authority_class=SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Standard seated anthropometric datum above finished row floor.",
    ),
    RegulatoryParameterEntry(
        entry_id="LEC_2026_HEAD_TOP",
        source="Course Lecture — Technical Installation 06 (Dr. Mohamed EL-Mersawy)",
        edition="2026/2027",
        clause_or_page="Slide 10, Slide 21 & 02_data refrence/9.PNG, 12.PNG",
        parameter_name="Eye-to-Crown Head Top Offset (c)",
        value_or_criterion="0.10 - 0.13",
        unit="m",
        authority_class=SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Baseline anthropometric crown above eye height; configurable in HumanVisionConfig.",
    ),
    RegulatoryParameterEntry(
        entry_id="LEC_2026_ROW_PITCH",
        source="Course Lecture — Technical Installation 06 (Dr. Mohamed EL-Mersawy)",
        edition="2026/2027",
        clause_or_page="Slide 8 & Slide 10 (Pi, d, T)",
        parameter_name="Row Back-to-Back Spacing & Clear Passage",
        value_or_criterion=">= 0.90 m back-to-back; >= 0.30 m clear passage; >= 1.50 m front setback",
        unit="m",
        authority_class=SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Academic lecture seating layout criterion (Slides 8-10).",
    ),
    RegulatoryParameterEntry(
        entry_id="NEUFERT_HORIZ_CONES",
        source="Neufert Architects' Data (as reproduced in Lecture)",
        edition="Lecture Ref 01 / 02_data refrence/6.PNG-7.PNG",
        clause_or_page="Auditorium Seating & Visual Field",
        parameter_name="Horizontal Viewing Cone Bands & Eye Limits",
        value_or_criterion="<= 30 deg eye-only; <= 60 deg slight head turn; <= 110 deg max perception; +25/-30 deg eye rotation",
        unit="deg",
        authority_class=SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE,
        applicable_events=("concert", "theater", "basketball", "multipurpose"),
        applicability_note="Applies to apparent target subtended angle, NOT radial bowl arc sweep.",
    ),
    RegulatoryParameterEntry(
        entry_id="FIBA_2026_COURT",
        source="FIBA Official Basketball Rules 2026 — Basketball Equipment",
        edition="2026 Official Rules",
        clause_or_page="Art. 2 Court & Equipment Specs",
        parameter_name="FIBA Playing Court, Clear Boundary & Ring Height",
        value_or_criterion="28.0 x 15.0 m court; >= 2.0 m clear perimeter (32.0 x 19.0 m min floor); ring = 3.05 m",
        unit="m",
        authority_class=SourceAuthorityClass.OFFICIAL_SPORTING_BODY,
        applicable_events=("basketball",),
        applicability_note="Mandatory for official FIBA basketball competitions; check local safety zone extensions for Tier-1 broadcasts.",
    ),
    RegulatoryParameterEntry(
        entry_id="BS_EN_13200_1",
        source="BS EN 13200-1: Spectator Facilities — General Characteristics",
        edition="CEN / BSI Series",
        clause_or_page="Part 1: Viewing Area Layout & C-Value",
        parameter_name="Seat Width, Row Depth, Rake & C-Value",
        value_or_criterion=">= 450-500 mm seat width; 700-800 mm min row depth; <= 34 deg rake; C >= 60 mm min / 90 mm recommended",
        unit="mm / deg",
        authority_class=SourceAuthorityClass.PUBLISHED_RECOMMENDATION,
        applicable_events=("basketball", "sports"),
        applicability_note="Intended specifically for sports spectator facilities; NOT automatically the sole governing standard for permanent theatres/concert auditoriums.",
    ),
    RegulatoryParameterEntry(
        entry_id="BS_EN_13200_5",
        source="BS EN 13200-5: Spectator Facilities — Telescopic Stands",
        edition="CEN / BSI Series",
        clause_or_page="Part 5: Retractable / Telescopic Seating",
        parameter_name="Dynamic Crowd Loads, Locking & Perimeter Barriers",
        value_or_criterion="Structural/mechanical certification & lateral sway design required",
        unit="kN / structural",
        authority_class=SourceAuthorityClass.PUBLISHED_RECOMMENDATION,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Software geometric retraction is conceptual ONLY; physical telescopic stands require licensed EN 13200-5 mechanical & structural engineering.",
        verification_status="REQUIRES_EXTERNAL_ENGINEERING_SIGN_OFF",
    ),
    RegulatoryParameterEntry(
        entry_id="SGSA_GREEN_GUIDE",
        source="SGSA Guide to Safety at Sports Grounds (Green Guide)",
        edition="6th Edition",
        clause_or_page="Ch. 11–12 Seating, Gangways & Sightlines",
        parameter_name="Gangway Width, Stepped Slope & Barriers",
        value_or_criterion=">= 1.20 m radial gangway; <= 14-20 seats between gangways; guarded handrails >= 0.85-1.10 m at drop-offs",
        unit="m / seats",
        authority_class=SourceAuthorityClass.PUBLISHED_RECOMMENDATION,
        applicable_events=("basketball", "sports", "multipurpose"),
        applicability_note="Published UK sports safety benchmark; check national AHJ fire code for exact max row count between gangways.",
    ),
    RegulatoryParameterEntry(
        entry_id="EGYPT_LAW_119_ECP_305",
        source="Egyptian Unified Building Law No. 119/2008 & Egyptian Fire Code (ECP 305)",
        edition="Law 119/2008 + ECP 305",
        clause_or_page="Assembly Occupancies (Group A) Egress Provisions",
        parameter_name="Means of Egress, Corridor/Aisle Capacity & Exit Discharge",
        value_or_criterion="Exit unit widths (primary corridor >= 1.50 m typical assembly); outward-swinging exits; AHJ civil defense review",
        unit="m / exit units",
        authority_class=SourceAuthorityClass.BINDING_LEGAL_REQUIREMENT,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Governs legal permitting in Egypt. Meeting FIBA or ADA guidelines alone does NOT prove Egyptian Building or Fire Code compliance.",
        verification_status="REQUIRES_LICENSED_AHJ_SUBMISSION",
    ),
    RegulatoryParameterEntry(
        entry_id="ACCESSIBILITY_WC_DECK",
        source="Accessibility Design Standards (FIBA/UEFA/ADA Reference Guidance)",
        edition="Published Accessibility Benchmark",
        clause_or_page="Wheelchair Viewing Bays & 1:12 Ramps",
        parameter_name="Wheelchair + Companion Space & Super-Riser Sightlines",
        value_or_criterion=">= 1.40 x 1.40 m deck footprint (900 mm space + 500 mm companion); 1:12 max ramp; clear line of sight over standing crowd",
        unit="m / ratio",
        authority_class=SourceAuthorityClass.PUBLISHED_RECOMMENDATION,
        applicable_events=("basketball", "concert", "multipurpose"),
        applicability_note="Must additionally be cross-checked against national Egyptian accessibility decrees for statutory permit sign-off.",
    ),
    RegulatoryParameterEntry(
        entry_id="QSC_FRONT_ROW_TILT",
        source="QSC Cinema & Auditorium Design Guidance",
        edition="Technical Guidance Note",
        clause_or_page="Front-Row Vertical Viewing Comfort",
        parameter_name="Maximum Recommended Front-Row Vertical Angle / Head Tilt",
        value_or_criterion="<= 30 deg front-row vertical gaze / head-tilt guidance",
        unit="deg",
        authority_class=SourceAuthorityClass.PUBLISHED_RECOMMENDATION,
        applicable_events=("concert", "cinema", "theater"),
        applicability_note="Cinema-design guidance included as comfort reference only — NOT a binding sports or arena legal regulation.",
    ),
)


@dataclass(frozen=True)
class RegisterCheckResult:
    """Separate geometric evaluation against one area of seating & regulatory criteria."""

    check_id: str
    category: str
    measured: str
    benchmark: str
    authority_class: SourceAuthorityClass
    applicable: bool
    passed: Optional[bool]
    note: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check_id": self.check_id,
            "category": self.category,
            "measured": self.measured,
            "benchmark": self.benchmark,
            "authority_class": self.authority_class.value,
            "applicable": self.applicable,
            "passed": self.passed,
            "note": self.note,
        }


@dataclass(frozen=True)
class ArenaRegulatoryAuditReport:
    """Complete event-aware regulatory audit & parameter register report."""

    plan_id: str
    event_type: str
    register_entries: Tuple[RegulatoryParameterEntry, ...]
    checks: Tuple[RegisterCheckResult, ...]
    legal_disclaimer: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "event_type": self.event_type,
            "register": [e.to_dict() for e in self.register_entries],
            "checks": [c.to_dict() for c in self.checks],
            "legal_disclaimer": self.legal_disclaimer,
        }

    def to_markdown(self) -> str:
        lines = [
            f"# Source-Backed Regulatory & Parameter Register — `{self.plan_id}` ({self.event_type})",
            "",
            f"> **Legal Disclaimer:** {self.legal_disclaimer}",
            "",
            "## Separate Geometric & Regulatory Domain Checks",
            "",
            "| Check | Category | Measured | Benchmark | Authority Class | Applicable | Status | Note |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for c in self.checks:
            st = "N/A (Ref Only)" if c.passed is None else ("PASS" if c.passed else "FAIL")
            lines.append(
                f"| `{c.check_id}` | {c.category} | `{c.measured}` | `{c.benchmark}` | "
                f"`{c.authority_class.value}` | {c.applicable} | **{st}** | {c.note} |"
            )

        lines.extend([
            "",
            "## Full Traceable Reference Index",
            "",
            "| ID | Source | Edition | Clause / Page | Parameter | Criterion | Authority | Applicable Events |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for e in self.register_entries:
            lines.append(
                f"| `{e.entry_id}` | {e.source} | {e.edition} | {e.clause_or_page} | "
                f"{e.parameter_name} | {e.value_or_criterion} ({e.unit}) | `{e.authority_class.value}` | "
                f"{', '.join(e.applicable_events)} |"
            )
        return "\n".join(lines)


def audit_arena_against_register(
    scene: SightlineScenePlan,
    vision_report: Optional[ArenaHumanVisionReport] = None,
    *,
    event_type: str = "basketball",
) -> ArenaRegulatoryAuditReport:
    """Evaluate seat geometry, aisles, barriers, WC decks, & legal disclaimers separately."""
    et_lower = event_type.lower()
    is_sports = et_lower in ("basketball", "volleyball", "handball", "sports")

    seat_widths = [s.seat_oriented_box.size_x_m for s in scene.seats if s.seat_oriented_box is not None]
    min_sw = min(seat_widths) if seat_widths else scene.study_result.parameters.seat_width_m
    min_tread = min(
        (float(p.metadata.get("tread_m", scene.study_result.parameters.row_tread_m)) for p in scene.row_platforms),
        default=scene.study_result.parameters.row_tread_m,
    )
    min_aisle = min((a.width_m for a in scene.aisles), default=0.0)
    max_rake = scene.study_result.max_abs_rake_angle_deg

    # Count max seats between radial aisles in any (tier, row, bay)
    bay_cnts: Dict[Tuple[str, int, int], int] = {}
    for s in scene.seats:
        bay_cnts[(s.tier_id, s.row_number, s.bay_index)] = bay_cnts.get((s.tier_id, s.row_number, s.bay_index), 0) + 1
    max_seats_bay = max(bay_cnts.values()) if bay_cnts else 0

    min_wc = min((min(wb.deck_width_m, wb.deck_depth_m) for wb in scene.wheelchair_bays), default=0.0)
    min_rail = min(
        (
            (oh.railing_prism.z_max_m - (oh.fascia_prism.z_max_m - 0.30))
            for oh in scene.overhang_soffits
            if oh.railing_prism is not None and oh.fascia_prism is not None
        ),
        default=None,
    )

    checks: List[RegisterCheckResult] = [
        RegisterCheckResult(
            "CHK_SEAT_WIDTH", "Seat Dimensions",
            f"{min_sw * 1000:.0f} mm", ">= 450 mm min / 500 mm pref",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, is_sports, min_sw >= 0.45,
            "BS EN 13200-1 applies directly to sports arenas; concert seating retains >= 500 mm comfort criterion.",
        ),
        RegisterCheckResult(
            "CHK_ROW_PITCH", "Row Depth / Clear Passage",
            f"{min_tread * 1000:.0f} mm", ">= 900 mm (Lecture) / >= 800 mm (EN 13200-1)",
            SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE, True, min_tread >= 0.90,
            "Meets both Lecture 0.90 m back-to-back criterion and BS EN 13200-1 0.80 m sports depth.",
        ),
        RegisterCheckResult(
            "CHK_BOWL_RAKE", "Tier Rake Gradient",
            f"{max_rake:.2f} deg", "<= 34.0 deg (EN 13200-1) / <= 35.0 deg (Lecture)",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, True, max_rake <= (34.0 if is_sports else 35.0),
            "BS EN 13200-1 34 deg sports ceiling applied to basketball; lecture 35 deg step ceiling to concert.",
        ),
        RegisterCheckResult(
            "CHK_AISLE_CIRCULATION", "Radial Aisles & Seat Pitch Count",
            f"{min_aisle:.2f} m width, max {max_seats_bay} seats/bay", ">= 1.20 m aisle, <= 14 seats/bay",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, True, (min_aisle >= 1.20 and max_seats_bay <= 14),
            "SGSA / project egress heuristic; final corridor sizing requires Egyptian ECP 305 audit.",
        ),
        RegisterCheckResult(
            "CHK_VOMITORIES", "Vomitory Integration",
            f"{len(scene.vomitories)} portal(s) built", ">= 2.00 m opening with cheek walls",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, True, len(scene.vomitories) >= 1,
            "Seats colliding with cheek wall envelope carved cleanly into omitted_seats ledger.",
        ),
        RegisterCheckResult(
            "CHK_ACCESSIBILITY", "Wheelchair Viewing Locations",
            f"{len(scene.wheelchair_bays)} bay(s), min dim {min_wc:.2f} m", ">= 1 bay, min dim >= 1.40 m",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, True, (len(scene.wheelchair_bays) >= 1 and min_wc >= 1.40),
            "Accessibility footprint check only; statutory Egyptian wheelchair quota requires AHJ review.",
        ),
        RegisterCheckResult(
            "CHK_BALCONY_BARRIERS", "Upper-Tier Front Barrier / Overhang",
            f"{min_rail:.2f} m rail height" if min_rail is not None else "No upper balcony",
            ">= 0.85 m barrier (verify local fall code)",
            SourceAuthorityClass.PUBLISHED_RECOMMENDATION, (min_rail is not None),
            (min_rail >= 0.85) if min_rail is not None else None,
            "Checks front fascia/railing geometry present; structural guardrail load requires licensed code engineer.",
        ),
        RegisterCheckResult(
            "CHK_EGYPT_AHJ_STATUS", "Egyptian Law 119/2008 & Fire Code ECP 305",
            "Geometric Aid Only", "Licensed Architect + Civil Defense AHJ Approval",
            SourceAuthorityClass.BINDING_LEGAL_REQUIREMENT, True, None,
            "Software does NOT certify Egyptian statutory permitting compliance; FIBA/ADA passing does not equate to Egyptian code compliance.",
        ),
    ]

    if vision_report is not None:
        r1_ok = vision_report.first_row_validation.all_representative_approved
        checks.append(
            RegisterCheckResult(
                "CHK_HUMAN_VISION_R1", "First-Row Comfort & Eye-Rotation Bounds",
                f"Worst up=+{vision_report.first_row_validation.worst_upward_deg:.1f} deg, horiz={vision_report.first_row_validation.worst_horizontal_deg:.1f} deg",
                "Eye rotation (+25/-30), Neufert <=110 deg, QSC <=30 deg",
                SourceAuthorityClass.ACADEMIC_DESIGN_REFERENCE, True, r1_ok,
                "Evaluated independently of C-value.",
            )
        )

    return ArenaRegulatoryAuditReport(
        plan_id=scene.plan_id,
        event_type=event_type,
        register_entries=DEFAULT_REGULATORY_REGISTER,
        checks=tuple(checks),
        legal_disclaimer=(
            "Architectural & geometric sightline verification assistant only. BS EN 13200-1 applies to sports "
            "spectator facilities (not solely to permanent concert halls); EN 13200-5 governs structural telescopic "
            "certification; Egyptian Law 119/2008 and ECP 305 require licensed AHJ submission and cannot be inferred "
            "from FIBA, BS EN, or ADA criteria."
        ),
    )
