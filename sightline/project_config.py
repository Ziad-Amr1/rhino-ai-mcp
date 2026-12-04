"""Unified Arena Project Configuration system with JSON/YAML persistence.

Defines shared arena dimensions, seating criteria, accessibility targets,
adaptive seating parameters, and multipurpose event scenario configurations so
multiple events can be generated, analyzed, and compared inside the same arena.
"""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import yaml


VALID_EVENT_TYPES: Tuple[str, ...] = (
    "basketball",
    "volleyball",
    "handball",
    "concert",
    "exhibition",
    "custom",
)

VALID_STANDARD_PROFILES: Tuple[str, ...] = (
    "GENERIC_INDOOR_ARENA_BRIEF",
    "FIFA_STADIUM_BOWL_GUIDELINE",
    "UEFA_STADIUM_GUIDE_PROFILE",
)

VALID_RETRACTABLE_STATES: Tuple[str, ...] = (
    "deployed",
    "retracted",
    "partial_concert",
    "partial_sports",
)


@dataclass(frozen=True)
class ArenaEnvelopeConfig:
    """Fixed physical interior bounds of the shared multipurpose arena hall."""

    arena_name: str = "Multipurpose Indoor Arena"
    length_m: float = 85.0
    width_m: float = 55.0
    clear_height_m: float = 24.0
    floor_elevation_m: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SeatingCriteriaConfig:
    """Seating geometry, sightline, row spacing, and tier sizing criteria."""

    eye_height_m: float = 1.12
    head_top_offset_m: float = 0.12
    tread_m: float = 0.95
    seat_width_m: float = 0.52
    seat_depth_m: float = 0.55
    target_c_value_m: float = 0.12
    max_rake_deg: float = 34.0
    aisle_width_m: float = 1.20
    staggered: bool = True
    num_tiers: int = 2
    rows_per_tier: Tuple[int, ...] = (4, 3)
    seats_per_bay: int = 5
    num_bays_per_sector: int = 2
    first_row_setback_from_edge_m: float = 2.50

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows_per_tier", tuple(int(r) for r in self.rows_per_tier))

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["rows_per_tier"] = list(self.rows_per_tier)
        return d


@dataclass(frozen=True)
class AccessibilityCriteriaConfig:
    """Wheelchair deck placement and super-riser sightline parameters."""

    wheelchair_bays_required: int = 2
    wheelchair_deck_width_m: float = 1.40
    wheelchair_deck_depth_m: float = 1.50
    super_riser_enabled: bool = True
    target_wc_c_value_m: float = 0.12

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AdaptiveCriteriaConfig:
    """Flexible and conceptual mechanical seating configuration for a scenario."""

    enable_retractable_lower_tier: bool = True
    retractable_rows: int = 2
    retractable_state: str = "deployed"
    adjustable_stage_height_m: Optional[float] = None
    movable_block_count: int = 2
    notes: str = "Conceptual geometric adaptive seating configuration (not structural certification)."

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EventScenarioConfig:
    """Single event configuration inside the shared multipurpose arena."""

    scenario_id: str
    scenario_name: str
    event_type: str = "basketball"
    target_capacity: int = 600
    stage_width_m: Optional[float] = None
    stage_depth_m: Optional[float] = None
    stage_height_m: Optional[float] = None
    include_floor_seating: bool = False
    floor_seating_rows: int = 4
    seating_criteria: SeatingCriteriaConfig = field(default_factory=SeatingCriteriaConfig)
    accessibility: AccessibilityCriteriaConfig = field(default_factory=AccessibilityCriteriaConfig)
    adaptive: AdaptiveCriteriaConfig = field(default_factory=AdaptiveCriteriaConfig)
    standard_profile_id: str = "GENERIC_INDOOR_ARENA_BRIEF"
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "scenario_name": self.scenario_name,
            "event_type": self.event_type,
            "target_capacity": self.target_capacity,
            "stage_width_m": self.stage_width_m,
            "stage_depth_m": self.stage_depth_m,
            "stage_height_m": self.stage_height_m,
            "include_floor_seating": self.include_floor_seating,
            "floor_seating_rows": self.floor_seating_rows,
            "seating_criteria": self.seating_criteria.to_dict(),
            "accessibility": self.accessibility.to_dict(),
            "adaptive": self.adaptive.to_dict(),
            "standard_profile_id": self.standard_profile_id,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class ArenaProjectConfig:
    """Top-level academic/engineering project configuration holding >= 1 scenario."""

    project_id: str
    project_title: str
    author_group: str = "Technical Installation 06 — Sightline Design Team"
    arena_envelope: ArenaEnvelopeConfig = field(default_factory=ArenaEnvelopeConfig)
    scenarios: Tuple[EventScenarioConfig, ...] = ()
    design_objectives: Tuple[str, ...] = (
        "Preserve clear sightlines meeting the Seven Determinants of Vision across all multipurpose configurations.",
        "Adapt lower-tier and floor seating inside a fixed 85 x 55 x 24 m arena hall without structural envelope violations.",
        "Balance capacity, rake comfort, wheelchair visibility, and viewing cones across sports and concert modes.",
    )
    design_assumptions: Tuple[str, ...] = (
        "Seated spectator eye height = 1.12 m, head crown offset = 0.12 m, row tread >= 0.90 m per lecture standards.",
        "Conceptual adaptive seating transforms model geometric travel and clearance, not licensed mechanical actuation.",
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenarios", tuple(self.scenarios))
        object.__setattr__(self, "design_objectives", tuple(self.design_objectives))
        object.__setattr__(self, "design_assumptions", tuple(self.design_assumptions))


def validate_project_config(config: ArenaProjectConfig) -> List[str]:
    """Return a list of validation error messages; empty list means valid."""
    errors: List[str] = []
    if not config.project_id.strip():
        errors.append("project_id must be non-empty.")
    if not config.project_title.strip():
        errors.append("project_title must be non-empty.")

    env = config.arena_envelope
    if env.length_m <= 10.0 or env.width_m <= 10.0 or env.clear_height_m <= 4.0:
        errors.append("arena_envelope dimensions must exceed 10 x 10 x 4 m.")

    if not config.scenarios:
        errors.append("ArenaProjectConfig must define at least one EventScenarioConfig.")

    seen_ids = set()
    for sc in config.scenarios:
        if not sc.scenario_id.strip():
            errors.append("Every scenario must have a non-empty scenario_id.")
        elif sc.scenario_id in seen_ids:
            errors.append(f"Duplicate scenario_id '{sc.scenario_id}'.")
        seen_ids.add(sc.scenario_id)

        if sc.event_type.lower() not in VALID_EVENT_TYPES:
            errors.append(f"[{sc.scenario_id}] Unsupported event_type '{sc.event_type}'.")
        if sc.standard_profile_id not in VALID_STANDARD_PROFILES:
            errors.append(f"[{sc.scenario_id}] Unknown standard_profile_id '{sc.standard_profile_id}'.")
        if sc.target_capacity < 1:
            errors.append(f"[{sc.scenario_id}] target_capacity must be >= 1.")

        crit = sc.seating_criteria
        if crit.eye_height_m <= 0.5 or crit.tread_m <= 0.4 or crit.seat_width_m <= 0.3:
            errors.append(f"[{sc.scenario_id}] Invalid spectator/row dimensions in seating_criteria.")
        if crit.num_tiers < 1 or len(crit.rows_per_tier) < crit.num_tiers:
            errors.append(f"[{sc.scenario_id}] rows_per_tier must provide >= num_tiers entries.")
        if any(r < 1 for r in crit.rows_per_tier[: crit.num_tiers]):
            errors.append(f"[{sc.scenario_id}] Every active tier must have >= 1 row.")
        if crit.first_row_setback_from_edge_m < 0.0:
            errors.append(f"[{sc.scenario_id}] first_row_setback_from_edge_m cannot be negative.")
        if crit.max_rake_deg <= 0.0 or crit.max_rake_deg > 45.0:
            errors.append(f"[{sc.scenario_id}] max_rake_deg must lie in (0, 45].")

        if sc.stage_width_m is not None and sc.stage_width_m >= env.length_m - 2.0:
            errors.append(f"[{sc.scenario_id}] stage_width_m leaves insufficient hall margin inside arena length.")
        if sc.stage_depth_m is not None and sc.stage_depth_m >= env.width_m - 2.0:
            errors.append(f"[{sc.scenario_id}] stage_depth_m leaves insufficient hall margin inside arena width.")
        if sc.adaptive.retractable_state not in VALID_RETRACTABLE_STATES:
            errors.append(f"[{sc.scenario_id}] Invalid retractable_state '{sc.adaptive.retractable_state}'.")

    return errors


def project_config_to_dict(config: ArenaProjectConfig) -> Dict[str, Any]:
    """Serialize ArenaProjectConfig into a plain JSON/YAML-safe dictionary."""
    return {
        "project_id": config.project_id,
        "project_title": config.project_title,
        "author_group": config.author_group,
        "arena_envelope": config.arena_envelope.to_dict(),
        "scenarios": [sc.to_dict() for sc in config.scenarios],
        "design_objectives": list(config.design_objectives),
        "design_assumptions": list(config.design_assumptions),
    }


def project_config_from_dict(data: Dict[str, Any]) -> ArenaProjectConfig:
    """Deserialize an ArenaProjectConfig from a dictionary and validate it."""
    env_d = data.get("arena_envelope", {})
    env = ArenaEnvelopeConfig(
        arena_name=str(env_d.get("arena_name", "Multipurpose Indoor Arena")),
        length_m=float(env_d.get("length_m", 85.0)),
        width_m=float(env_d.get("width_m", 55.0)),
        clear_height_m=float(env_d.get("clear_height_m", 24.0)),
        floor_elevation_m=float(env_d.get("floor_elevation_m", 0.0)),
    )

    scenarios: List[EventScenarioConfig] = []
    for sd in data.get("scenarios", []):
        cd = sd.get("seating_criteria", {})
        crit = SeatingCriteriaConfig(
            eye_height_m=float(cd.get("eye_height_m", 1.12)),
            head_top_offset_m=float(cd.get("head_top_offset_m", 0.12)),
            tread_m=float(cd.get("tread_m", 0.90)),
            seat_width_m=float(cd.get("seat_width_m", 0.52)),
            seat_depth_m=float(cd.get("seat_depth_m", 0.55)),
            target_c_value_m=float(cd.get("target_c_value_m", 0.12)),
            max_rake_deg=float(cd.get("max_rake_deg", 34.0)),
            aisle_width_m=float(cd.get("aisle_width_m", 1.20)),
            staggered=bool(cd.get("staggered", True)),
            num_tiers=int(cd.get("num_tiers", 2)),
            rows_per_tier=tuple(int(x) for x in cd.get("rows_per_tier", (5, 4))),
            seats_per_bay=int(cd.get("seats_per_bay", 5)),
            num_bays_per_sector=int(cd.get("num_bays_per_sector", 2)),
            first_row_setback_from_edge_m=float(cd.get("first_row_setback_from_edge_m", 2.00)),
        )
        ad = sd.get("accessibility", {})
        acc = AccessibilityCriteriaConfig(
            wheelchair_bays_required=int(ad.get("wheelchair_bays_required", 2)),
            wheelchair_deck_width_m=float(ad.get("wheelchair_deck_width_m", 1.40)),
            wheelchair_deck_depth_m=float(ad.get("wheelchair_deck_depth_m", 1.50)),
            super_riser_enabled=bool(ad.get("super_riser_enabled", True)),
            target_wc_c_value_m=float(ad.get("target_wc_c_value_m", 0.12)),
        )
        mpd = sd.get("adaptive", {})
        adp = AdaptiveCriteriaConfig(
            enable_retractable_lower_tier=bool(mpd.get("enable_retractable_lower_tier", True)),
            retractable_rows=int(mpd.get("retractable_rows", 2)),
            retractable_state=str(mpd.get("retractable_state", "deployed")),
            adjustable_stage_height_m=(
                float(mpd["adjustable_stage_height_m"])
                if mpd.get("adjustable_stage_height_m") is not None
                else None
            ),
            movable_block_count=int(mpd.get("movable_block_count", 2)),
            notes=str(mpd.get("notes", "Conceptual geometric adaptive seating configuration.")),
        )
        scenarios.append(
            EventScenarioConfig(
                scenario_id=str(sd["scenario_id"]),
                scenario_name=str(sd["scenario_name"]),
                event_type=str(sd.get("event_type", "basketball")),
                target_capacity=int(sd.get("target_capacity", 600)),
                stage_width_m=float(sd["stage_width_m"]) if sd.get("stage_width_m") is not None else None,
                stage_depth_m=float(sd["stage_depth_m"]) if sd.get("stage_depth_m") is not None else None,
                stage_height_m=float(sd["stage_height_m"]) if sd.get("stage_height_m") is not None else None,
                include_floor_seating=bool(sd.get("include_floor_seating", False)),
                floor_seating_rows=int(sd.get("floor_seating_rows", 4)),
                seating_criteria=crit,
                accessibility=acc,
                adaptive=adp,
                standard_profile_id=str(sd.get("standard_profile_id", "GENERIC_INDOOR_ARENA_BRIEF")),
                notes=str(sd.get("notes", "")),
            )
        )

    cfg = ArenaProjectConfig(
        project_id=str(data.get("project_id", "arena_project")),
        project_title=str(data.get("project_title", "Multipurpose Arena Sightline Project")),
        author_group=str(data.get("author_group", "Technical Installation 06 — Sightline Design Team")),
        arena_envelope=env,
        scenarios=tuple(scenarios),
        design_objectives=tuple(str(x) for x in data.get("design_objectives", ())),
        design_assumptions=tuple(str(x) for x in data.get("design_assumptions", ())),
    )
    errs = validate_project_config(cfg)
    if errs:
        raise ValueError("Invalid ArenaProjectConfig: " + "; ".join(errs))
    return cfg


def save_project_config(config: ArenaProjectConfig, path: Union[str, Path]) -> Path:
    """Save ArenaProjectConfig cleanly as JSON (.json) or YAML (.yaml/.yml)."""
    errs = validate_project_config(config)
    if errs:
        raise ValueError("Cannot save invalid ArenaProjectConfig: " + "; ".join(errs))
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = project_config_to_dict(config)
    suffix = out_path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        out_path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    else:
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def load_project_config(path: Union[str, Path]) -> ArenaProjectConfig:
    """Load and validate an ArenaProjectConfig from a .json or .yaml/.yml file."""
    in_path = Path(path)
    text = in_path.read_text(encoding="utf-8")
    if in_path.suffix.lower() in (".yaml", ".yml"):
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in project config '{in_path}'.")
    return project_config_from_dict(data)


def create_default_multipurpose_arena_project() -> ArenaProjectConfig:
    """Return a ready-to-run two-scenario academic project inside one 85 x 55 x 24 m hall."""
    envelope = ArenaEnvelopeConfig(
        arena_name="Cairo Tech Installation Multipurpose Indoor Arena (Analytical Twin)",
        length_m=85.0,
        width_m=55.0,
        clear_height_m=24.0,
        floor_elevation_m=0.0,
    )

    scenario_a = EventScenarioConfig(
        scenario_id="scenario_A",
        scenario_name="Basketball Championship Mode (4-Sided Bowl + Retractable Lower Tiers Deployed)",
        event_type="basketball",
        target_capacity=240,
        stage_width_m=28.0,
        stage_depth_m=15.0,
        stage_height_m=0.0,
        include_floor_seating=False,
        floor_seating_rows=0,
        seating_criteria=SeatingCriteriaConfig(
            eye_height_m=1.12,
            head_top_offset_m=0.12,
            tread_m=0.95,
            seat_width_m=0.52,
            seat_depth_m=0.55,
            target_c_value_m=0.125,
            max_rake_deg=34.0,
            aisle_width_m=1.20,
            staggered=True,
            num_tiers=2,
            rows_per_tier=(4, 3),
            seats_per_bay=5,
            num_bays_per_sector=2,
            first_row_setback_from_edge_m=2.50,
        ),
        accessibility=AccessibilityCriteriaConfig(
            wheelchair_bays_required=2,
            wheelchair_deck_width_m=1.40,
            wheelchair_deck_depth_m=1.50,
            super_riser_enabled=True,
            target_wc_c_value_m=0.125,
        ),
        adaptive=AdaptiveCriteriaConfig(
            enable_retractable_lower_tier=True,
            retractable_rows=2,
            retractable_state="deployed",
            adjustable_stage_height_m=0.0,
            movable_block_count=4,
            notes="All 4 court-side retractable front banks deployed close to basketball touchlines.",
        ),
        standard_profile_id="GENERIC_INDOOR_ARENA_BRIEF",
        notes="Scenario A: 28 x 15 m basketball court surrounded by 4 seating sectors, evaluating touchline & high-ball sightlines.",
    )

    scenario_b = EventScenarioConfig(
        scenario_id="scenario_B",
        scenario_name="End-Stage Concert Mode (Raised Stage + Floor Seating + Retractable Stage Wing)",
        event_type="concert",
        target_capacity=220,
        stage_width_m=24.0,
        stage_depth_m=14.0,
        stage_height_m=1.20,
        include_floor_seating=True,
        floor_seating_rows=4,
        seating_criteria=SeatingCriteriaConfig(
            eye_height_m=1.12,
            head_top_offset_m=0.12,
            tread_m=0.92,
            seat_width_m=0.54,
            seat_depth_m=0.55,
            target_c_value_m=0.14,
            max_rake_deg=34.0,
            aisle_width_m=1.20,
            staggered=True,
            num_tiers=2,
            rows_per_tier=(4, 3),
            seats_per_bay=5,
            num_bays_per_sector=2,
            first_row_setback_from_edge_m=2.20,
        ),
        accessibility=AccessibilityCriteriaConfig(
            wheelchair_bays_required=2,
            wheelchair_deck_width_m=1.40,
            wheelchair_deck_depth_m=1.50,
            super_riser_enabled=True,
            target_wc_c_value_m=0.125,
        ),
        adaptive=AdaptiveCriteriaConfig(
            enable_retractable_lower_tier=True,
            retractable_rows=2,
            retractable_state="retracted",
            adjustable_stage_height_m=1.20,
            movable_block_count=2,
            notes="West end seating retracted behind 24 x 14 m raised concert stage (+1.20 m); temporary floor seating deployed on arena floor.",
        ),
        standard_profile_id="GENERIC_INDOOR_ARENA_BRIEF",
        notes="Scenario B: 24 x 14 m raised stage (+1.20 m) at west end (-X), 3 surrounding sectors plus flat-floor event seating.",
    )

    return ArenaProjectConfig(
        project_id="multipurpose_arena_sightline_2026",
        project_title="Generative Multipurpose Arena Sightline Design & Adaptive Comparison",
        author_group="Technical Installation 06 — Sightline Design Team",
        arena_envelope=envelope,
        scenarios=(scenario_a, scenario_b),
    )
