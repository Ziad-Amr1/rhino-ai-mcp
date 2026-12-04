"""Multipurpose Event Configuration Engine & Scenario Comparison.

Generates, validates, and compares distinct event configurations inside the same
physical ArenaEnvelopeConfig, reusing the verified Phase 1-8 sightline, multi-sector,
accessibility, 3D BVH raycasting, and Seven Determinants modules.
"""

from dataclasses import dataclass, replace
from enum import Enum
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from sightline.accessibility import WheelchairBayConfig, attach_wheelchair_bays
from sightline.determinants import SevenDeterminantsReport, evaluate_seven_determinants
from sightline.formulas import solve_isocidomal_profile
from sightline.geometry_models import (
    BoundingBox3D,
    ExtrudedPolygonSpec,
    FocalPointSpec,
    Point3D,
    RowPlatformSpec,
    SeatingLayoutConfig,
    SeatInstance,
    SightlineRaySpec,
    SightlineScenePlan,
    StageSpec,
    ValidationSeverity,
)
from sightline.models import ProvenanceTag, SightlineParameters
from sightline.project_config import (
    ArenaEnvelopeConfig,
    ArenaProjectConfig,
    EventScenarioConfig,
)
from sightline.ray_models import FocalPriority, RayCastConfig, SceneVisibilityReport
from sightline.sectors import PlayingFieldProfile, SectorPlacementSpec, build_multi_sector_bowl
from sightline.standards import (
    FIFA_STADIUM_BOWL_GUIDELINE,
    GENERIC_INDOOR_ARENA_BRIEF,
    UEFA_STADIUM_GUIDE_PROFILE,
    StandardsAuditReport,
    StandardsProfile,
    audit_scene_against_standard,
)
from sightline.visibility import evaluate_scene_visibility_3d


class EventType(str, Enum):
    """Supported multipurpose arena event configuration presets."""

    BASKETBALL = "basketball"
    VOLLEYBALL = "volleyball"
    HANDBALL = "handball"
    CONCERT = "concert"
    EXHIBITION = "exhibition"
    CUSTOM = "custom"


@dataclass(frozen=True)
class EventFloorSpec:
    """Resolved geometric footprint and focal configuration for one event."""

    event_type: EventType
    label: str
    floor_length_m: float
    floor_width_m: float
    surface_z_m: float
    aps_height_above_surface_m: float
    layout_mode: str  # "four_sided_bowl" | "end_stage_three_sided" | "exhibition_perimeter"
    high_ball_height_m: Optional[float] = None
    target_focal_width_m: float = 18.0
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_type": self.event_type.value,
            "label": self.label,
            "floor_length_m": self.floor_length_m,
            "floor_width_m": self.floor_width_m,
            "surface_z_m": self.surface_z_m,
            "aps_height_above_surface_m": self.aps_height_above_surface_m,
            "layout_mode": self.layout_mode,
            "high_ball_height_m": self.high_ball_height_m,
            "target_focal_width_m": self.target_focal_width_m,
            "notes": self.notes,
        }


_EVENT_PRESETS: Dict[EventType, EventFloorSpec] = {
    EventType.BASKETBALL: EventFloorSpec(
        event_type=EventType.BASKETBALL,
        label="FIBA Basketball Court (28 x 15 m)",
        floor_length_m=28.0,
        floor_width_m=15.0,
        surface_z_m=0.0,
        aps_height_above_surface_m=0.05,
        layout_mode="four_sided_bowl",
        high_ball_height_m=10.5,
        target_focal_width_m=15.0,
        notes="4-sided sports bowl around basketball court with retractable front tiers deployed.",
    ),
    EventType.VOLLEYBALL: EventFloorSpec(
        event_type=EventType.VOLLEYBALL,
        label="FIVB Volleyball Court (18 x 9 m)",
        floor_length_m=18.0,
        floor_width_m=9.0,
        surface_z_m=0.0,
        aps_height_above_surface_m=0.05,
        layout_mode="four_sided_bowl",
        high_ball_height_m=11.0,
        target_focal_width_m=9.0,
        notes="Compact 18 x 9 m court enabling closer front-row setback inside the same hall.",
    ),
    EventType.HANDBALL: EventFloorSpec(
        event_type=EventType.HANDBALL,
        label="IHF Handball Court (40 x 20 m)",
        floor_length_m=40.0,
        floor_width_m=20.0,
        surface_z_m=0.0,
        aps_height_above_surface_m=0.05,
        layout_mode="four_sided_bowl",
        high_ball_height_m=9.5,
        target_focal_width_m=20.0,
        notes="40 x 20 m handball court requiring wider floor footprint and retracted court-side front banks.",
    ),
    EventType.CONCERT: EventFloorSpec(
        event_type=EventType.CONCERT,
        label="End-Stage Concert Rig (24 x 14 m Raised Stage)",
        floor_length_m=14.0,  # Stage depth along X
        floor_width_m=24.0,   # Stage width along Y
        surface_z_m=1.20,
        aps_height_above_surface_m=0.05,
        layout_mode="end_stage_three_sided",
        high_ball_height_m=7.5,  # Speaker cluster / overhead truss focus
        target_focal_width_m=20.0,
        notes="Raised end stage with 3-sided tiered bowl plus flat/stepped arena floor seating.",
    ),
    EventType.EXHIBITION: EventFloorSpec(
        event_type=EventType.EXHIBITION,
        label="Indoor Exhibition / Trade Show Floor (34 x 20 m)",
        floor_length_m=34.0,
        floor_width_m=20.0,
        surface_z_m=0.15,
        aps_height_above_surface_m=0.10,
        layout_mode="exhibition_perimeter",
        high_ball_height_m=None,
        target_focal_width_m=20.0,
        notes="Open central exhibition plinth surrounded by retractable perimeter spectator viewing tiers.",
    ),
    EventType.CUSTOM: EventFloorSpec(
        event_type=EventType.CUSTOM,
        label="Custom Arena Event Configuration (26 x 14 m)",
        floor_length_m=26.0,
        floor_width_m=14.0,
        surface_z_m=0.30,
        aps_height_above_surface_m=0.05,
        layout_mode="four_sided_bowl",
        high_ball_height_m=10.0,
        target_focal_width_m=14.0,
        notes="User-configurable event dimensions inside the arena envelope.",
    ),
}


def get_event_preset(event_type: Union[EventType, str]) -> EventFloorSpec:
    """Return canonical EventFloorSpec preset for a supported EventType."""
    et = event_type if isinstance(event_type, EventType) else EventType(str(event_type).lower())
    return _EVENT_PRESETS[et]


def _resolve_standard_profile(profile_id: str) -> StandardsProfile:
    mapping = {
        "FIFA_STADIUM_BOWL_GUIDELINE": FIFA_STADIUM_BOWL_GUIDELINE,
        "UEFA_STADIUM_GUIDE_PROFILE": UEFA_STADIUM_GUIDE_PROFILE,
        "GENERIC_INDOOR_ARENA_BRIEF": GENERIC_INDOOR_ARENA_BRIEF,
    }
    return mapping.get(profile_id, GENERIC_INDOOR_ARENA_BRIEF)


def _resolve_floor_spec(scenario: EventScenarioConfig) -> EventFloorSpec:
    preset = get_event_preset(scenario.event_type)
    if preset.layout_mode == "end_stage_three_sided":
        # For EventScenarioConfig, stage_depth_m runs along X, stage_width_m spans Y
        fx = scenario.stage_depth_m if scenario.stage_depth_m is not None else preset.floor_length_m
        fy = scenario.stage_width_m if scenario.stage_width_m is not None else preset.floor_width_m
        fz = (
            scenario.stage_height_m
            if scenario.stage_height_m is not None
            else (
                scenario.adaptive.adjustable_stage_height_m
                if scenario.adaptive.adjustable_stage_height_m is not None
                else preset.surface_z_m
            )
        )
        return replace(
            preset,
            floor_length_m=float(fx),
            floor_width_m=float(fy),
            surface_z_m=float(fz),
            target_focal_width_m=min(float(fy), preset.target_focal_width_m),
        )
    fx = scenario.stage_width_m if scenario.stage_width_m is not None else preset.floor_length_m
    fy = scenario.stage_depth_m if scenario.stage_depth_m is not None else preset.floor_width_m
    fz = scenario.stage_height_m if scenario.stage_height_m is not None else preset.surface_z_m
    return replace(
        preset,
        floor_length_m=float(fx),
        floor_width_m=float(fy),
        surface_z_m=float(fz),
        target_focal_width_m=float(fy),
    )


def _check_envelope_containment(
    scene: SightlineScenePlan,
    envelope: ArenaEnvelopeConfig,
) -> Tuple[bool, Tuple[str, ...]]:
    """Verify every platform, seat, and stage falls within the fixed arena box."""
    half_x = 0.5 * envelope.length_m
    half_y = 0.5 * envelope.width_m
    max_z = envelope.floor_elevation_m + envelope.clear_height_m
    issues: List[str] = []

    def _chk_bbox(eid: str, bb: BoundingBox3D) -> None:
        if bb.min_pt.x_m < -half_x - 1e-3 or bb.max_pt.x_m > half_x + 1e-3:
            issues.append(
                f"{eid} X span [{bb.min_pt.x_m:.2f}, {bb.max_pt.x_m:.2f}] exceeds arena ±{half_x:.2f} m."
            )
        if bb.min_pt.y_m < -half_y - 1e-3 or bb.max_pt.y_m > half_y + 1e-3:
            issues.append(
                f"{eid} Y span [{bb.min_pt.y_m:.2f}, {bb.max_pt.y_m:.2f}] exceeds arena ±{half_y:.2f} m."
            )
        if bb.max_pt.z_m > max_z + 1e-3:
            issues.append(
                f"{eid} Z max {bb.max_pt.z_m:.2f} m exceeds clear height {max_z:.2f} m."
            )

    _chk_bbox(scene.stage.element_id, scene.stage.bbox)
    for plat in scene.row_platforms:
        _chk_bbox(plat.element_id, plat.bbox)
    for seat in scene.seats:
        _chk_bbox(seat.seat_id, seat.head_obstacle.bbox)

    # Deduplicate while preserving order
    unique = tuple(dict.fromkeys(issues))
    return (len(unique) == 0, unique)


def _tag_multi_sector_tiers_and_focals(
    scene: SightlineScenePlan,
    *,
    stage_override: Optional[StageSpec] = None,
    focal_overrides: Optional[Tuple[FocalPointSpec, ...]] = None,
    sector_focal_map: Optional[Mapping[str, str]] = None,
) -> SightlineScenePlan:
    """Propagate tier_id ('TIER_02', 'FLOOR_SEATING') from sector_id naming and align focals."""
    tier_lookup: Dict[str, Tuple[str, int]] = {}
    for s in scene.seats:
        sec_id = str(s.metadata.get("sector_id", ""))
        if sec_id.endswith("_T2") or "_T2_" in sec_id:
            tier_lookup[sec_id] = ("TIER_02", 2)
        elif "FLOOR" in sec_id.upper():
            tier_lookup[sec_id] = ("FLOOR_SEATING", 0)
        else:
            tier_lookup[sec_id] = ("TIER_01", 1)

    new_platforms: List[RowPlatformSpec] = []
    for p in scene.row_platforms:
        sec_id = str(p.metadata.get("sector_id", ""))
        tid, tidx = tier_lookup.get(sec_id, (p.tier_id, p.tier_index))
        new_platforms.append(
            replace(
                p,
                tier_id=tid,
                tier_index=tidx,
                metadata={**dict(p.metadata), "tier_id": tid, "tier_index": tidx},
            )
        )

    new_seats: List[SeatInstance] = []
    for s in scene.seats:
        sec_id = str(s.metadata.get("sector_id", ""))
        tid, tidx = tier_lookup.get(sec_id, (s.tier_id, s.tier_index))
        ho = replace(
            s.head_obstacle,
            metadata={**dict(s.head_obstacle.metadata), "tier_id": tid, "tier_index": tidx},
        )
        new_seats.append(
            replace(
                s,
                head_obstacle=ho,
                tier_id=tid,
                tier_index=tidx,
                metadata={**dict(s.metadata), "tier_id": tid, "tier_index": tidx},
            )
        )

    new_aisles = []
    for a in scene.aisles:
        sec_id = str(a.metadata.get("sector_id", ""))
        tid, tidx = tier_lookup.get(sec_id, (a.tier_id, a.tier_index))
        new_landings = tuple(
            replace(ld, tier_id=tid, tier_index=tidx, metadata={**dict(ld.metadata), "tier_id": tid})
            for ld in a.landings
        )
        new_steps = tuple(
            replace(st, tier_id=tid, tier_index=tidx, metadata={**dict(st.metadata), "tier_id": tid})
            for st in a.steps
        )
        new_aisles.append(
            replace(
                a,
                tier_id=tid,
                tier_index=tidx,
                landings=new_landings,
                steps=new_steps,
                metadata={**dict(a.metadata), "tier_id": tid, "tier_index": tidx},
            )
        )

    focals = focal_overrides if focal_overrides is not None else scene.focal_points
    focal_by_id = {fp.element_id: fp for fp in focals}
    default_fp = focals[0]

    new_rays: List[SightlineRaySpec] = []
    for s in new_seats:
        sec_id = str(s.metadata.get("sector_id", ""))
        fp_id = sector_focal_map.get(sec_id, default_fp.element_id) if sector_focal_map else default_fp.element_id
        target_fp = focal_by_id.get(fp_id, default_fp)
        dx = target_fp.point.x_m - s.eye_point.x_m
        dy = target_fp.point.y_m - s.eye_point.y_m
        dz = target_fp.point.z_m - s.eye_point.z_m
        ray_len = math.sqrt(dx * dx + dy * dy + dz * dz)
        horiz_len = math.hypot(dx, dy)
        fwd_x = -s.frame.y_axis.dx_m if s.frame is not None else (dx / max(1e-9, horiz_len))
        fwd_y = -s.frame.y_axis.dy_m if s.frame is not None else (dy / max(1e-9, horiz_len))
        cos_h = max(-1.0, min(1.0, (dx * fwd_x + dy * fwd_y) / max(1e-12, horiz_len)))
        new_rays.append(
            SightlineRaySpec(
                element_id=f"RAY_{s.seat_id}_TO_{target_fp.element_id}",
                seat_id=s.seat_id,
                row_number=s.row_number,
                focal_point_id=target_fp.element_id,
                origin_eye=s.eye_point,
                target_focal=target_fp.point,
                length_m=ray_len,
                horizontal_angle_from_axis_deg=math.degrees(math.acos(cos_h)),
                vertical_angle_deg=math.degrees(math.atan2(dz, horiz_len)),
                metadata={"sector_id": sec_id, "tier_id": s.tier_id},
            )
        )

    return replace(
        scene,
        stage=stage_override if stage_override is not None else scene.stage,
        focal_points=tuple(focals),
        row_platforms=tuple(new_platforms),
        aisles=tuple(new_aisles),
        seats=tuple(new_seats),
        rays=tuple(new_rays),
    )


def _build_bank_study_and_config(
    *,
    num_rows: int,
    first_row_edge_setback_m: float,
    first_row_floor_z_m: float,
    stage_height_m: float,
    aps_above_stage_m: float,
    tread_m: float,
    eye_height_m: float,
    head_top_offset_m: float,
    target_c_value_m: float,
    seat_width_m: float,
    seat_depth_m: float,
    aisle_width_m: float,
    seats_per_bay: int,
    num_bays: int,
    max_rake_deg: float,
    staggered: bool,
    target_focal_width_m: float,
) -> Tuple[Any, SeatingLayoutConfig]:
    eye_offset_from_back = 0.25
    d1 = max(1.50, first_row_edge_setback_m + tread_m - eye_offset_from_back)
    params = SightlineParameters(
        num_rows=num_rows,
        first_row_distance_m=d1,
        row_tread_m=tread_m,
        stage_height_m=stage_height_m,
        aps_height_above_stage_m=aps_above_stage_m,
        first_row_floor_elevation_m=first_row_floor_z_m,
        eye_height_m=eye_height_m,
        head_top_offset_m=head_top_offset_m,
        target_c_value_m=target_c_value_m,
        staggered=staggered,
        seat_width_m=seat_width_m,
        max_rake_angle_deg=max_rake_deg,
        target_focal_width_m=target_focal_width_m,
        provenance={"target_focal_width_m": ProvenanceTag.ASSIGNMENT_BRIEF},
    )
    study = solve_isocidomal_profile(params)
    lcfg = SeatingLayoutConfig(
        seats_per_bay=seats_per_bay,
        num_bays=num_bays,
        aisle_width_m=aisle_width_m,
        seat_depth_m=seat_depth_m,
        eye_offset_from_row_back_m=eye_offset_from_back,
        stagger_trim_outer_seat=staggered,
    )
    return study, lcfg


@dataclass(frozen=True)
class EventScenarioResult:
    """Complete evaluated outcome for one multipurpose arena event configuration."""

    scenario_id: str
    scenario_name: str
    event_type: str
    floor_spec: EventFloorSpec
    scene_plan: SightlineScenePlan
    visibility_report: SceneVisibilityReport
    determinants_report: SevenDeterminantsReport
    standards_report: StandardsAuditReport
    envelope_within_bounds: bool
    envelope_issues: Tuple[str, ...]
    floor_seating_count: int
    tiered_seating_count: int
    summary_metrics: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "scenario_name": self.scenario_name,
            "event_type": self.event_type,
            "floor_spec": self.floor_spec.to_dict(),
            "geometry_valid": self.scene_plan.is_geometry_valid,
            "envelope_within_bounds": self.envelope_within_bounds,
            "envelope_issues": list(self.envelope_issues),
            "floor_seating_count": self.floor_seating_count,
            "tiered_seating_count": self.tiered_seating_count,
            "summary_metrics": dict(self.summary_metrics),
            "determinants_report": self.determinants_report.to_dict(),
            "standards_audit": {
                "profile_id": self.standards_report.profile_id,
                "hard_constraints_passed": self.standards_report.hard_constraints_passed,
                "preference_checks_passed": self.standards_report.preference_checks_passed,
                "summary_counts": dict(self.standards_report.summary_counts),
            },
        }


@dataclass(frozen=True)
class ScenarioComparisonReport:
    """Side-by-side comparison across two or more scenarios in the same arena."""

    project_id: str
    arena_envelope: ArenaEnvelopeConfig
    scenario_ids: Tuple[str, ...]
    metrics_matrix: Tuple[Dict[str, Any], ...]
    determinants_comparison: Dict[str, Dict[str, bool]]
    trade_off_notes: Tuple[str, ...]
    summary_markdown: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project_id": self.project_id,
            "arena_envelope": self.arena_envelope.to_dict(),
            "scenario_ids": list(self.scenario_ids),
            "metrics_matrix": list(self.metrics_matrix),
            "determinants_comparison": self.determinants_comparison,
            "trade_off_notes": list(self.trade_off_notes),
        }

    def to_markdown(self) -> str:
        return self.summary_markdown


def build_event_scenario(
    project_config: ArenaProjectConfig,
    scenario: EventScenarioConfig,
    *,
    accel_mode: str = "auto",
) -> EventScenarioResult:
    """Build, validate, and evaluate one EventScenarioConfig inside ArenaEnvelopeConfig."""
    env = project_config.arena_envelope
    crit = scenario.seating_criteria
    floor_spec = _resolve_floor_spec(scenario)
    aps_z = floor_spec.surface_z_m + floor_spec.aps_height_above_surface_m

    t1_rows = crit.rows_per_tier[0]
    t2_rows = crit.rows_per_tier[1] if crit.num_tiers >= 2 and len(crit.rows_per_tier) >= 2 else 0

    sectors: List[SectorPlacementSpec] = []
    sector_focal_map: Dict[str, str] = {}
    stage_override: Optional[StageSpec] = None
    focal_overrides: Optional[Tuple[FocalPointSpec, ...]] = None

    if floor_spec.layout_mode in ("four_sided_bowl", "exhibition_perimeter"):
        field = PlayingFieldProfile(
            field_type=floor_spec.event_type.value,
            length_m=floor_spec.floor_length_m,
            width_m=floor_spec.floor_width_m,
            touchline_margin_m=crit.first_row_setback_from_edge_m,
            surface_z_m=floor_spec.surface_z_m,
            aps_height_above_surface_m=floor_spec.aps_height_above_surface_m,
        )
        hx = 0.5 * floor_spec.floor_length_m
        hy = 0.5 * floor_spec.floor_width_m

        # Cap seats per bay along shorter ends so orthogonal sectors keep clean corner separation
        max_spb_ns = max(2, int((hx - 0.5 * crit.aisle_width_m - 0.5) / crit.seat_width_m))
        max_spb_ew = max(2, int((hy - 0.5 * crit.aisle_width_m - 0.5) / crit.seat_width_m))
        spb_ns = min(crit.seats_per_bay, max_spb_ns)
        spb_ew = min(crit.seats_per_bay, max_spb_ew)

        # Tier 1 studies
        t1_study_ns, t1_cfg_ns = _build_bank_study_and_config(
            num_rows=t1_rows,
            first_row_edge_setback_m=crit.first_row_setback_from_edge_m,
            first_row_floor_z_m=env.floor_elevation_m,
            stage_height_m=floor_spec.surface_z_m,
            aps_above_stage_m=floor_spec.aps_height_above_surface_m,
            tread_m=crit.tread_m,
            eye_height_m=crit.eye_height_m,
            head_top_offset_m=crit.head_top_offset_m,
            target_c_value_m=crit.target_c_value_m,
            seat_width_m=crit.seat_width_m,
            seat_depth_m=crit.seat_depth_m,
            aisle_width_m=crit.aisle_width_m,
            seats_per_bay=spb_ns,
            num_bays=crit.num_bays_per_sector,
            max_rake_deg=crit.max_rake_deg,
            staggered=crit.staggered,
            target_focal_width_m=floor_spec.target_focal_width_m,
        )
        t1_study_ew, t1_cfg_ew = _build_bank_study_and_config(
            num_rows=t1_rows,
            first_row_edge_setback_m=crit.first_row_setback_from_edge_m,
            first_row_floor_z_m=env.floor_elevation_m,
            stage_height_m=floor_spec.surface_z_m,
            aps_above_stage_m=floor_spec.aps_height_above_surface_m,
            tread_m=crit.tread_m,
            eye_height_m=crit.eye_height_m,
            head_top_offset_m=crit.head_top_offset_m,
            target_c_value_m=crit.target_c_value_m,
            seat_width_m=crit.seat_width_m,
            seat_depth_m=crit.seat_depth_m,
            aisle_width_m=crit.aisle_width_m,
            seats_per_bay=spb_ew,
            num_bays=crit.num_bays_per_sector,
            max_rake_deg=crit.max_rake_deg,
            staggered=crit.staggered,
            target_focal_width_m=floor_spec.target_focal_width_m,
        )

        # Tier 1 on all 4 sides
        sectors.extend(
            [
                SectorPlacementSpec("SECTOR_NORTH", "straight", (0.0, hy), 0.0, t1_study_ns, straight_config=t1_cfg_ns, focal_point_id="FOCAL_NORTH_LINE"),
                SectorPlacementSpec("SECTOR_SOUTH", "straight", (0.0, -hy), 180.0, t1_study_ns, straight_config=t1_cfg_ns, focal_point_id="FOCAL_SOUTH_LINE"),
                SectorPlacementSpec("SECTOR_EAST", "straight", (hx, 0.0), -90.0, t1_study_ew, straight_config=t1_cfg_ew, focal_point_id="FOCAL_EAST_LINE"),
                SectorPlacementSpec("SECTOR_WEST", "straight", (-hx, 0.0), 90.0, t1_study_ew, straight_config=t1_cfg_ew, focal_point_id="FOCAL_WEST_LINE"),
            ]
        )
        sector_focal_map.update(
            {
                "SECTOR_NORTH": "FOCAL_NORTH_LINE",
                "SECTOR_SOUTH": "FOCAL_SOUTH_LINE",
                "SECTOR_EAST": "FOCAL_EAST_LINE",
                "SECTOR_WEST": "FOCAL_WEST_LINE",
            }
        )

        # Tier 2 set back cleanly beyond Tier 1 rear with +1.1 m concourse riser step and generous upper-tier tread
        if t2_rows > 0:
            t1_rear_setback = crit.first_row_setback_from_edge_m + t1_rows * crit.tread_m
            t2_setback = t1_rear_setback + 1.00
            t2_base_z = t1_study_ns.rows[-1].floor_elevation_global_m + 1.10
            t2_tread = max(crit.tread_m, 1.18)
            t2_study_ns, t2_cfg_ns = _build_bank_study_and_config(
                num_rows=t2_rows,
                first_row_edge_setback_m=t2_setback,
                first_row_floor_z_m=t2_base_z,
                stage_height_m=floor_spec.surface_z_m,
                aps_above_stage_m=floor_spec.aps_height_above_surface_m,
                tread_m=t2_tread,
                eye_height_m=crit.eye_height_m,
                head_top_offset_m=crit.head_top_offset_m,
                target_c_value_m=crit.target_c_value_m,
                seat_width_m=crit.seat_width_m,
                seat_depth_m=crit.seat_depth_m,
                aisle_width_m=crit.aisle_width_m,
                seats_per_bay=spb_ns,
                num_bays=crit.num_bays_per_sector,
                max_rake_deg=crit.max_rake_deg,
                staggered=crit.staggered,
                target_focal_width_m=floor_spec.target_focal_width_m,
            )
            sectors.extend(
                [
                    SectorPlacementSpec("SECTOR_NORTH_T2", "straight", (0.0, hy), 0.0, t2_study_ns, straight_config=t2_cfg_ns, focal_point_id="FOCAL_NORTH_LINE"),
                    SectorPlacementSpec("SECTOR_SOUTH_T2", "straight", (0.0, -hy), 180.0, t2_study_ns, straight_config=t2_cfg_ns, focal_point_id="FOCAL_SOUTH_LINE"),
                ]
            )
            sector_focal_map.update(
                {"SECTOR_NORTH_T2": "FOCAL_NORTH_LINE", "SECTOR_SOUTH_T2": "FOCAL_SOUTH_LINE"}
            )

        extra_fp: List[FocalPointSpec] = []
        if floor_spec.high_ball_height_m is not None:
            extra_fp.append(
                FocalPointSpec(
                    "FOCAL_HIGH_BALL",
                    "Arena High-Ball Target",
                    Point3D(0.0, 0.0, floor_spec.surface_z_m + floor_spec.high_ball_height_m),
                )
            )
        raw_scene = build_multi_sector_bowl(
            plan_id=f"{project_config.project_id}_{scenario.scenario_id}",
            field_profile=field,
            sectors=sectors,
            extra_focal_points=extra_fp,
        )
        scene = _tag_multi_sector_tiers_and_focals(raw_scene, sector_focal_map=sector_focal_map)

    else:
        # End-stage concert / asymmetrical layout:
        # Stage at West end x in [-26, -26 + stage_depth], y in [-stage_width/2, +stage_width/2]
        stage_d = floor_spec.floor_length_m
        stage_w = floor_spec.floor_width_m
        sx_min = -26.0
        sx_max = sx_min + stage_d
        sy_half = 0.5 * stage_w
        sz_top = floor_spec.surface_z_m
        sz_bot = env.floor_elevation_m - 0.30
        stage_prism = ExtrudedPolygonSpec(
            footprint_xy=((sx_min, -sy_half), (sx_max, -sy_half), (sx_max, sy_half), (sx_min, sy_half)),
            z_min_m=sz_bot,
            z_max_m=sz_top,
        )
        stage_override = StageSpec(
            element_id="CONCERT_STAGE_01",
            bbox=stage_prism.to_aabb(),
            apron_center=Point3D(sx_max, 0.0, sz_top),
            width_m=stage_w,
            depth_m=stage_d,
            height_m=sz_top,
            prism=stage_prism,
            metadata={"event_type": floor_spec.event_type.value},
        )
        focal_list = [
            FocalPointSpec("FOCAL_STAGE_APRON", "Concert Stage Apron", Point3D(sx_max, 0.0, aps_z)),
            FocalPointSpec("FOCAL_STAGE_CENTER", "Performer Center", Point3D(0.5 * (sx_min + sx_max), 0.0, sz_top + 1.50)),
        ]
        if floor_spec.high_ball_height_m is not None:
            focal_list.append(
                FocalPointSpec("FOCAL_RIG_HIGH", "Upper Rig / Lighting Truss", Point3D(sx_max, 0.0, sz_top + floor_spec.high_ball_height_m))
            )
        focal_overrides = tuple(focal_list)

        # Dummy field profile for build_multi_sector_bowl (replaced immediately by stage_override)
        dummy_field = PlayingFieldProfile.concert_end_stage(stage_w_m=stage_d, stage_d_m=stage_w)

        floor_end_offset = 0.0
        if scenario.include_floor_seating and scenario.floor_seating_rows > 0:
            fl_study, fl_cfg = _build_bank_study_and_config(
                num_rows=scenario.floor_seating_rows,
                first_row_edge_setback_m=crit.first_row_setback_from_edge_m,
                first_row_floor_z_m=env.floor_elevation_m,
                stage_height_m=sz_top,
                aps_above_stage_m=floor_spec.aps_height_above_surface_m,
                tread_m=crit.tread_m,
                eye_height_m=crit.eye_height_m,
                head_top_offset_m=crit.head_top_offset_m,
                target_c_value_m=crit.target_c_value_m,
                seat_width_m=crit.seat_width_m,
                seat_depth_m=crit.seat_depth_m,
                aisle_width_m=crit.aisle_width_m,
                seats_per_bay=crit.seats_per_bay,
                num_bays=crit.num_bays_per_sector,
                max_rake_deg=crit.max_rake_deg,
                staggered=crit.staggered,
                target_focal_width_m=stage_w,
            )
            sectors.append(
                SectorPlacementSpec("SECTOR_FLOOR", "straight", (sx_max, 0.0), -90.0, fl_study, straight_config=fl_cfg, focal_point_id="FOCAL_STAGE_APRON")
            )
            floor_end_offset = crit.first_row_setback_from_edge_m + scenario.floor_seating_rows * crit.tread_m + 1.20
        else:
            floor_end_offset = crit.first_row_setback_from_edge_m

        # Tier 1 East end-facing bowl behind floor seating
        t1_east_study, t1_east_cfg = _build_bank_study_and_config(
            num_rows=t1_rows,
            first_row_edge_setback_m=floor_end_offset,
            first_row_floor_z_m=env.floor_elevation_m + (1.05 if scenario.include_floor_seating else 0.85),
            stage_height_m=sz_top,
            aps_above_stage_m=floor_spec.aps_height_above_surface_m,
            tread_m=crit.tread_m,
            eye_height_m=crit.eye_height_m,
            head_top_offset_m=crit.head_top_offset_m,
            target_c_value_m=crit.target_c_value_m,
            seat_width_m=crit.seat_width_m,
            seat_depth_m=crit.seat_depth_m,
            aisle_width_m=crit.aisle_width_m,
            seats_per_bay=crit.seats_per_bay,
            num_bays=crit.num_bays_per_sector,
            max_rake_deg=crit.max_rake_deg,
            staggered=crit.staggered,
            target_focal_width_m=stage_w,
        )
        sectors.append(
            SectorPlacementSpec("SECTOR_EAST", "straight", (sx_max, 0.0), -90.0, t1_east_study, straight_config=t1_east_cfg, focal_point_id="FOCAL_STAGE_APRON")
        )

        # Tier 1 North & South flanking tiers elevated at +1.0 m so rays clear floor seating cleanly
        side_x = sx_max + 5.5
        side_study, side_cfg = _build_bank_study_and_config(
            num_rows=t1_rows,
            first_row_edge_setback_m=crit.first_row_setback_from_edge_m,
            first_row_floor_z_m=env.floor_elevation_m + 1.00,
            stage_height_m=sz_top,
            aps_above_stage_m=floor_spec.aps_height_above_surface_m,
            tread_m=crit.tread_m,
            eye_height_m=crit.eye_height_m,
            head_top_offset_m=crit.head_top_offset_m,
            target_c_value_m=crit.target_c_value_m,
            seat_width_m=crit.seat_width_m,
            seat_depth_m=crit.seat_depth_m,
            aisle_width_m=crit.aisle_width_m,
            seats_per_bay=crit.seats_per_bay,
            num_bays=crit.num_bays_per_sector,
            max_rake_deg=crit.max_rake_deg,
            staggered=crit.staggered,
            target_focal_width_m=stage_w,
        )
        sectors.extend(
            [
                SectorPlacementSpec("SECTOR_NORTH", "straight", (side_x, sy_half), 0.0, side_study, straight_config=side_cfg, focal_point_id="FOCAL_STAGE_APRON"),
                SectorPlacementSpec("SECTOR_SOUTH", "straight", (side_x, -sy_half), 180.0, side_study, straight_config=side_cfg, focal_point_id="FOCAL_STAGE_APRON"),
            ]
        )

        if t2_rows > 0:
            east_t2_setback = floor_end_offset + t1_rows * crit.tread_m + 1.00
            east_t2_z = t1_east_study.rows[-1].floor_elevation_global_m + 1.10
            east_t2_study, east_t2_cfg = _build_bank_study_and_config(
                num_rows=t2_rows,
                first_row_edge_setback_m=east_t2_setback,
                first_row_floor_z_m=east_t2_z,
                stage_height_m=sz_top,
                aps_above_stage_m=floor_spec.aps_height_above_surface_m,
                tread_m=crit.tread_m,
                eye_height_m=crit.eye_height_m,
                head_top_offset_m=crit.head_top_offset_m,
                target_c_value_m=max(crit.target_c_value_m, crit.head_top_offset_m + 0.045),
                seat_width_m=crit.seat_width_m,
                seat_depth_m=crit.seat_depth_m,
                aisle_width_m=crit.aisle_width_m,
                seats_per_bay=crit.seats_per_bay,
                num_bays=crit.num_bays_per_sector,
                max_rake_deg=crit.max_rake_deg,
                staggered=False,
                target_focal_width_m=stage_w,
            )
            sectors.append(
                SectorPlacementSpec("SECTOR_EAST_T2", "straight", (sx_max, 0.0), -90.0, east_t2_study, straight_config=east_t2_cfg, focal_point_id="FOCAL_STAGE_APRON")
            )

        raw_scene = build_multi_sector_bowl(
            plan_id=f"{project_config.project_id}_{scenario.scenario_id}",
            field_profile=dummy_field,
            sectors=sectors,
        )
        scene = _tag_multi_sector_tiers_and_focals(
            raw_scene,
            stage_override=stage_override,
            focal_overrides=focal_overrides,
        )

    # Attach wheelchair super-riser bay(s) on TIER_01 if requested and valid rows exist
    if scenario.accessibility.wheelchair_bays_required > 0:
        tier1_rows = sorted({s.row_number for s in scene.seats if s.tier_id == "TIER_01"})
        if tier1_rows:
            anchor_row = tier1_rows[-1]
            wc_cfgs: List[WheelchairBayConfig] = []
            # Pick available bays on anchor_row
            anchor_bays = sorted({s.bay_index for s in scene.seats if s.tier_id == "TIER_01" and s.row_number == anchor_row})
            for idx in range(min(scenario.accessibility.wheelchair_bays_required, len(anchor_bays))):
                wc_cfgs.append(
                    WheelchairBayConfig(
                        row_number=anchor_row,
                        bay_index=anchor_bays[idx],
                        tier_id="TIER_01",
                        deck_width_m=scenario.accessibility.wheelchair_deck_width_m,
                        deck_depth_m=scenario.accessibility.wheelchair_deck_depth_m,
                        target_c_value_m=scenario.accessibility.target_wc_c_value_m,
                    )
                )
            if wc_cfgs:
                scene = attach_wheelchair_bays(scene, wc_cfgs)

    # Configure focal priorities so primary sightline is tested on the scenario's primary focal target(s)
    focal_priorities: Dict[str, FocalPriority] = {}
    for idx, fp in enumerate(scene.focal_points):
        if "HIGH" in fp.element_id or "RIG" in fp.element_id:
            focal_priorities[fp.element_id] = FocalPriority.HIGH_BALL
        elif idx == 0:
            focal_priorities[fp.element_id] = FocalPriority.PRIMARY
        else:
            focal_priorities[fp.element_id] = FocalPriority.SECONDARY

    ray_cfg = RayCastConfig(focal_priorities=focal_priorities)
    vis_report = evaluate_scene_visibility_3d(scene, config=ray_cfg, accel_mode=accel_mode)

    det_report = evaluate_seven_determinants(
        scene,
        visibility_report=vis_report,
        scenario_name=scenario.scenario_name,
        event_type=scenario.event_type,
        head_top_offset_m=crit.head_top_offset_m,
        eye_height_m=crit.eye_height_m,
        seat_depth_m=crit.seat_depth_m,
        target_c_value_m=crit.target_c_value_m,
        max_rake_deg=max(35.0, crit.max_rake_deg),
    )

    std_profile = _resolve_standard_profile(scenario.standard_profile_id)
    std_report = audit_scene_against_standard(scene, vis_report, profile=std_profile)
    in_bounds, env_issues = _check_envelope_containment(scene, env)

    floor_count = sum(1 for s in scene.seats if s.tier_id == "FLOOR_SEATING")
    tiered_count = len(scene.seats) - floor_count
    clear_pct = 100.0 * (vis_report.clear_primary_count / max(1, vis_report.total_evaluated_seats))

    summary_metrics = {
        "scenario_id": scenario.scenario_id,
        "scenario_name": scenario.scenario_name,
        "event_type": scenario.event_type,
        "layout_mode": floor_spec.layout_mode,
        "floor_footprint_m": f"{floor_spec.floor_length_m:.1f} x {floor_spec.floor_width_m:.1f}",
        "stage_height_m": round(floor_spec.surface_z_m, 3),
        "built_seats": len(scene.seats),
        "floor_seating_count": floor_count,
        "tiered_seating_count": tiered_count,
        "wheelchair_bays": len(scene.wheelchair_bays),
        "geometry_valid": scene.is_geometry_valid,
        "envelope_within_bounds": in_bounds,
        "clear_primary_seats": vis_report.clear_primary_count,
        "obstructed_primary_seats": vis_report.obstructed_primary_count,
        "primary_visibility_pct": round(clear_pct, 2),
        "min_c_value_m": det_report.c_value_summary["min_c_m"],
        "mean_c_value_m": det_report.c_value_summary["mean_c_m"],
        "max_rake_deg": det_report.get("D7").calculated_value,
        "determinants_passed": f"{det_report.passed_count}/{det_report.total_count}",
        "standards_hard_passed": std_report.hard_constraints_passed,
    }

    return EventScenarioResult(
        scenario_id=scenario.scenario_id,
        scenario_name=scenario.scenario_name,
        event_type=scenario.event_type,
        floor_spec=floor_spec,
        scene_plan=scene,
        visibility_report=vis_report,
        determinants_report=det_report,
        standards_report=std_report,
        envelope_within_bounds=in_bounds,
        envelope_issues=env_issues,
        floor_seating_count=floor_count,
        tiered_seating_count=tiered_count,
        summary_metrics=summary_metrics,
    )


def compare_event_scenarios(
    project_config: ArenaProjectConfig,
    results: Sequence[EventScenarioResult],
) -> ScenarioComparisonReport:
    """Compare two or more EventScenarioResult evaluations inside the shared arena."""
    if len(results) < 2:
        raise ValueError("compare_event_scenarios requires at least 2 evaluated EventScenarioResult scenarios.")

    scenario_ids = tuple(r.scenario_id for r in results)
    metrics_matrix = tuple(dict(r.summary_metrics) for r in results)

    det_comp: Dict[str, Dict[str, bool]] = {}
    for r in results:
        det_comp[r.scenario_id] = {d.determinant_id: d.passed for d in r.determinants_report.determinants}

    caps = [r.summary_metrics["built_seats"] for r in results]
    vis_pcts = [r.summary_metrics["primary_visibility_pct"] for r in results]
    rakes = [float(r.summary_metrics["max_rake_deg"] or 0.0) for r in results]

    trade_offs: List[str] = [
        (
            f"Capacity span across events: min={min(caps)} seats, max={max(caps)} seats "
            f"(delta={max(caps) - min(caps)} seats inside fixed {project_config.arena_envelope.length_m:.1f} x "
            f"{project_config.arena_envelope.width_m:.1f} m hall)."
        ),
        (
            f"Primary 3D sightline clarity across scenarios ranges from {min(vis_pcts):.2f}% to {max(vis_pcts):.2f}%."
        ),
        (
            f"Maximum tier rake spans {min(rakes):.2f} deg to {max(rakes):.2f} deg due to stage/floor datum shifts."
        ),
    ]
    for r in results:
        if r.floor_seating_count > 0:
            trade_offs.append(
                f"{r.scenario_id} ({r.event_type}) utilizes {r.floor_seating_count} temporary/floor seats in front of stage height {r.floor_spec.surface_z_m:.2f} m."
            )

    lines: List[str] = [
        f"# Multipurpose Arena Scenario Comparison — {project_config.project_title}",
        "",
        f"- **Shared Arena Envelope:** `{project_config.arena_envelope.length_m:.1f} x {project_config.arena_envelope.width_m:.1f} x {project_config.arena_envelope.clear_height_m:.1f} m`",
        f"- **Scenarios Compared:** {', '.join(scenario_ids)}",
        "",
        "| Metric | " + " | ".join(r.scenario_id for r in results) + " |",
        "|---|" + "|".join("---" for _ in results) + "|",
    ]
    keys = [
        ("event_type", "Event Type"),
        ("layout_mode", "Layout Mode"),
        ("floor_footprint_m", "Event Floor / Stage (m)"),
        ("stage_height_m", "Stage Height (m)"),
        ("built_seats", "Total Built Seats"),
        ("floor_seating_count", "Floor Seating Count"),
        ("tiered_seating_count", "Tiered Bowl Seats"),
        ("wheelchair_bays", "Wheelchair Bays"),
        ("primary_visibility_pct", "Primary 3D Clear (%)"),
        ("min_c_value_m", "Min C-Value (m)"),
        ("max_rake_deg", "Max Rake (deg)"),
        ("determinants_passed", "7 Determinants Passed"),
        ("geometry_valid", "Geometry Valid"),
        ("envelope_within_bounds", "Fits Shared Envelope"),
    ]
    for k, label in keys:
        vals = " | ".join(str(r.summary_metrics[k]) for r in results)
        lines.append(f"| {label} | {vals} |")

    lines.extend(["", "## Engineering Trade-Off Notes", ""])
    for note in trade_offs:
        lines.append(f"- {note}")

    return ScenarioComparisonReport(
        project_id=project_config.project_id,
        arena_envelope=project_config.arena_envelope,
        scenario_ids=scenario_ids,
        metrics_matrix=metrics_matrix,
        determinants_comparison=det_comp,
        trade_off_notes=tuple(trade_offs),
        summary_markdown="\n".join(lines),
    )
