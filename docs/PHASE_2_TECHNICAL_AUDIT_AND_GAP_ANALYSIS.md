# Phase 2 Technical Audit & Gap Analysis Report

**Repository:** `E:\course\03_Programming_Data\AI\Projects\rhino`  
**Branch:** `feature/arena-sightline` (all prior MVP & Pilot V1 changes preserved cleanly)  
**Audit Date:** 2026-12-04  

---

## 1. Repository & Baseline Code Audit

An inspection of all modules under `sightline/`, `tests/`, and `Pilot_Case_Study/` establishes the exact mathematical behavior and limitations of the Phase 1 / Pilot V1 baseline:

1. **Eye-Point Calculation (`sightline/models.py`, `layout.py`, `curved_layout.py`):**
   - Analytical solver (`SightlineParameters.resolved_e1_m` and `resolved_first_row_floor_elevation_m` in `sightline/models.py` lines 148–159):
     `eye_elevation_global_m = floor_elevation_global_m + eye_height_m` (default `eye_height_m = 1.12 m`).
   - 3D placement (`layout.py` and `curved_layout.py`): `seat_center.z_m = floor_z + 0.5 * seat_pan_height_m` (seat geometry rests on the row deck), while `eye_point.z_m = row.eye_elevation_global_m = floor_z + eye_height_m`. **Verified:** seat height is NOT double-added to eye height.
   - **Gap:** `SeatInstance` does not store explicit `finished_floor_z_m` or explicit `head_top_point` coordinates directly as first-class fields alongside anthropometric provenance; floor elevation must currently be inferred from `seat_bbox.min_pt.z_m` or `RowPlatformSpec.floor_z_m`.

2. **Head Geometry (`sightline/geometry_models.py`, `curved_layout.py`):**
   - `HeadObstacleSpec` constructs an `OrientedBox3D` centered at `eye_point` with `crown_z_m = eye_point.z_m + head_top_offset_m`, configurable width (`0.18 m`), depth (`0.20 m`), and vertical extent covering the crown above eye height (`head_top_offset_m = 0.13 m` default in Phase 1 `SightlineParameters`, `0.10–0.11 m` in Pilot V1).

3. **Focus Points (`sightline/multi_tier.py`, `sectors.py`):**
   - Pilot V1 (`build_multi_tier_scene`) evaluates a single primary `FOCAL_APS_01` plus two high-ball points (`FOCAL_HIGH_BALL_CENTER` at `z = +15 m` / `+12 m` and `FOCAL_HIGH_BALL_FAR` at `z = +5 m`).
   - **Gap:** Basketball does **not** enforce the FIBA `28 × 15 m` court + `>= 2 m` boundary (`32 × 19 m` minimum clear area), does **not** evaluate both `3.05 m` basket rings (`±12.425 m, 0, 3.05`), near/far sidelines, center court, and corner court points independently, and does **not** cleanly separate the single C-value design focal target from broader gameplay/stage coverage targets. Concert does **not** evaluate stage front apron, center, left/right wings, standing performer eye height, and overhead target separately.

4. **C-Value Calculation (`sightline/formulas.py`):**
   - Uses exact verified harmonic / recursive isocidomal equations (`C_n = E_n * (D_{n-1} / D_n) - E_{n-1}`) and independent two-row staggered check (`C2`), plus 3D Möller–Trumbore BVH & `NumPySAHBatchBackend` ray-mesh intersection (`sightline/visibility.py`, `acceleration.py`) with `~1e-15 m` parity against RhinoCommon `MeshRays`.

5. **Horizontal & Vertical Viewing Angles (`sightline/formulas.py`, `curved_layout.py`, `determinants.py`):**
   - `SightlineRaySpec.vertical_angle_deg` computes `atan2(target.z - eye.z, horiz_len)` only toward each seat's single primary APS target.
   - `evaluate_visual_cones` only measures 2D straight-row horizontal span across `target_focal_width_m`.
   - **Gap:** Pilot V1 lacks per-seat apparent horizontal viewing extent subtended by the real 3D court/stage corners, lacks per-target upward/downward vertical angle matrices across all low and elevated targets, lacks explicit eye-rotation (`+25°` up / `-30°` down) vs head-tilt vs Neufert peripheral limits (`30°/60°/110°`) vs QSC front-row `30°` guidance, and lacks dedicated first-row neck/head-comfort validation.

6. **Arena Bowl Topology (`Pilot_Case_Study/` vs Phase 2 Requirement):**
   - Pilot V1 used an isolated `96°` curved sector for Basketball (`354` seats) and an `82°` curved sector for Concert (`217` seats). As audited, those are **not** complete arena bowls.
   - Although `sectors.py` (`build_multi_sector_bowl`) can place disconnected straight rectangles on 4 sides of a field, it leaves corner voids and cannot build **continuous closed 360° rounded-rectangular row loops** with smooth corner transitions, nor a **continuous U-shaped End-Stage Concert bowl** seamlessly wrapping frontal and lateral wing zones.

7. **Regulatory & Source Traceability (`sightline/standards.py`):**
   - `standards.py` covers `FIFA_STADIUM_BOWL_GUIDELINE`, `UEFA_STADIUM_GUIDE_PROFILE`, and `GENERIC_INDOOR_ARENA_BRIEF`.
   - **Gap:** Missing a structured source-backed register distinguishing `BINDING_LEGAL_REQUIREMENT`, `OFFICIAL_SPORTING_BODY`, `PUBLISHED_RECOMMENDATION`, `ACADEMIC_DESIGN_REFERENCE`, and `CONFIGURABLE_ENGINEERING_ASSUMPTION` across the Course Lecture, Neufert, FIBA 2026 Official Rules, BS EN 13200-1, EN 13200-5, SGSA Green Guide, Egyptian Law 119/2008 / ECP 305, Accessibility, and QSC guidance.

---

## 2. Phase 2 Gap Matrix & Architecture Mapping

| Requirement Area | Baseline Status | Phase 2 Target Module | Key Engineering Deliverables |
|---|---|---|---|
| Full 360° Basketball Bowl & U-Shaped Concert Bowl (+ optional Center-Stage) | `MISSING` (only isolated 96°/82° arcs or disconnected orthogonal rectangles) | `sightline/arena_bowl.py` | Continuous parallel $G^1$ offset `StadiumLoopCurve` (straight + 90° corner arcs), multi-tier overhangs, radial aisles, vomitories, WC super-risers, SAT overlap & continuity validator |
| Universal Audience Eye Point & Head-Top System | `PARTIAL` | `sightline/arena_bowl.py`, `sightline/human_vision.py` | Every seat carries zone, floor Z, seat center, orientation, eye XYZ (`floor_z + 1.12 m` no double-add), head-top XYZ (`+0.13 m`), target metrics |
| Multiple Low & Elevated Focus Points (FIBA 28×15 + 3.05 m Rings; Concert Multi-Stage) | `MISSING` | `sightline/human_vision.py` | Separated C-value design focal vs gameplay/stage low & elevated target sets with per-target provenance |
| Vertical Angles, Horizontal Apparent Extent, Eye Rotation & Head/Neck Comfort | `PARTIAL` | `sightline/human_vision.py` | Independent vertical angle per target, true subtended horizontal angle (never bowl sweep), separated eye-rotation vs head-tilt posture model, QSC guidance note |
| First-Row Comfort Validation Report | `MISSING` | `sightline/human_vision.py` | Dedicated row-1 evaluation over near/far & low/elevated targets, worst-case seat detection, actionable modification advice |
| Source-Backed Regulatory Parameter Register | `PARTIAL` | `sightline/regulatory_register.py` | 5-tier authority classification across Lecture, Neufert, FIBA 2026, EN 13200-1/5, SGSA, Egyptian Law 119/ECP 305, ADA/Accessibility, QSC; event applicability checks |
| 13 Independent Benchmark Tests (with Manual Calcs) | `MISSING` | `tests/test_phase2_arena_and_vision.py` | Exact trig cross-checks, full 360° & U-shape invariants, deliberate failure detection |
| Eye-Level Rhino 9 Seat POVs, Native GH Check, Video & `Pilot_Case_Study_V2/` | `STAGE B` | `examples/run_pilot_case_study_v2.py` | 12+ Basketball & 10+ Concert real eye-level Rhino POVs, camera-plan board, human-vision charts, V2 PDF/MD report, native GH / ffmpeg video execution |
