# Arena Sightline Design & Documentation Engine — Capability Assessment, Academic Alignment & Evolution Roadmap

**Repository:** `E:\course\03_Programming_Data\AI\Projects\rhino`  
**Branch:** `feature/arena-sightline`  
**Verified Baseline:** 76 unit & live-Rhino integration tests passing, IronPython 2.7.12 & CPython 3.13 clean compilation, MCP toolkit 13/13 valid.

---

## 1. Exact Seven Determinants of Vision (Extracted From Course Materials)

All Seven Determinants of Vision below are extracted directly from the supplied course materials (not invented or substituted):

- **Primary Course Lecture:** `SIGHT LINE lecture.pdf` — *Technical Installation 06: Sight Line Design (2026/2027)* by **Dr. Mohamed EL-Mersawy**, specifically:
  - **Slide 10** (`SIGHTLINES / SEATING ARRANGEMENT 09` — *Seat Clearances & Arrangements: Sightline geometry & dimensional parameters*, numbered `1` through `7` on the auditorium cross-section)
  - **Slide 21** (`ENVIRONMENTAL TREATMENTS DETERMINANTS OF VISION IN HALLS — VISION STUDY`, listing items `01.` through `07.` explicitly)
  - **Supporting Slides:** Slide 7 (`01 / Plan geometry & visual field` — horizontal viewing cones `110° / 60° / 30°`), Slide 8 (`02 / Auditorium section & row spacing` — `90 cm` back-to-back, `30 cm` minimum clear passage), Slide 9 (`02 / Sightline obstructions & circulation` — `1120 mm` eye level, `35°` max slope), Slide 11 (`04 / Rake & section geometry` — Gellinek's inclination curve), Slide 15 (`04 / Theater Sightlines` — Isocidomal & constant-rise C-value equations)
- **Supporting Video Reference Frames:** `02_data refrence/6.PNG` – `13.PNG` (horizontal binocular limit `62°` / symbol recognition `5°–30°`; vertical eye rotation `25°` up / `30°` down, normal `15°` down, visual field limits `50°` up / `70°` down, vertical sightline limit `±35°`; `112 cm` seated eye height; `13 cm` head-top offset; stage/first-row sightline progression; wheelchair ramp `1:12` max slope).
- **Student Reference Precedents:** `G-19 Sightline Project.pdf`, `GROUP 50 (FINAL SIGHTLINE).pdf`, `SIGHTLINE PROJECT - Group 20-compressed.pdf`, `g10.. sightline...pdf`.

| # | Determinant Name (Course) | Symbols / Reference Values | Engineering Formulation & Parameters | Mapped Module |
|---|---|---|---|---|
| **D1** | **Height of the Stage / Event Floor** | `Y_sk`, `H_stage` (typical stage `0.90–1.50 m`; sports floor `0.00 m`) | Vertical datum of performance apron or sports playing surface relative to auditorium floor slab (`z_stage`). Bounds comfort against neck strain and excessive first-row upward gaze. | `sightline/determinants.py`, `sightline/formulas.py`, `sightline/events.py` |
| **D2** | **Point of Focus on the Stage / Event Floor** | `P`, `APS` (`z_APS = H_stage + h_aps`) | Arrival Point of Sight (`P` / `APS`): governing 3D target point(s) on the playing floor or stage front/performer datum toward which spectator sightline rays converge (plus multi-target/high-ball points for arena events). | `sightline/determinants.py`, `sightline/geometry_models.py`, `sightline/events.py` |
| **D3** | **Distance Between First Row and Stage / Event Edge** | `Π >= 1.50 m` (Slide 10); horizontal viewing angles `110°` front / `60°` mid / `30°` rear; vertical limit `<= 35°` | Clear setback `D1_setback >= 1.50 m` from stage edge / boundary line to first-row front (`Π`), paired with horizontal subtended cone (`<= 110°` zone 1, `<= 60°` zone 2, `<= 30°` zone 3) and vertical gaze angle (`<= 25°–35°`). | `sightline/determinants.py`, `sightline/formulas.py` |
| **D4** | **Head Top Level & C-Value Clearance** | `c` (`0.10–0.13 m` lecture/ref; `0.09–0.12 m` arena benchmark), Head crown above floor `~1.22–1.25 m` (`H_eye + head_top_offset`) | Vertical sightline clearance `C_n = E_n * (D_{n-1} / D_n) - E_{n-1}` (or 2-row staggered `C2`) over spectator head crown (`H_eye + h_crown`) in front row, checked both analytically and via 3D ray-OBB intersection. | `sightline/determinants.py`, `sightline/formulas.py`, `sightline/visibility.py` |
| **D5** | **Eye Height (Seated Spectator)** | `Y_a`, `H_eye` = `1.12 m` (`112 cm` / `44 in` seated; `1.20 m` wheelchair; `+0.58 m` standing delta) | Vertical height of viewer's eye point above row deck (`z_eye = z_floor + H_eye`), establishing ray origin points and first-row elevation `E_1` above `APS`. | `sightline/determinants.py`, `sightline/models.py`, `sightline/accessibility.py` |
| **D6** | **Distance Between Rows (Row Spacing / Tread)** | `d`, `T >= 0.90 m` (`90 cm` back-to-back min), clear passage `>= 0.30 m` (`30 cm` min) | Row-to-row horizontal spacing `T_n = D_n - D_{n-1} >= 0.90 m` and clear leg/egress passage `T_n - seat_depth_m >= 0.30 m`, controlling circulation, comfort, and ray geometry. | `sightline/determinants.py`, `sightline/layout.py`, `sightline/curved_layout.py` |
| **D7** | **Stair Riser Height (and Seating Rake)** | `y`, `R`, `K_n`, max stepped rake `<= 35°` | Inter-row riser height `R_n = E_n - E_{n-1}` (derived via isocidomal `E_n = D_n * (E_1/D_1 + C * sum(1/D_j))`, zoned constant-rise, or Gellinek inclination), decomposed into walkable aisle steps (`0.10–0.18 m` riser, `>= 0.28 m` going), bounded by `atan(R_n / T_n) <= 35°`. | `sightline/determinants.py`, `sightline/formulas.py`, `sightline/layout.py` |

---

## 2. Full Capability & Gap Assessment (Baseline Before Product Evolution)

| Spec Section | Requested Capability | Current Status | Existing Assets | Verified Gaps |
|---|---|---|---|---|
| **§1** | Capability & Gap Assessment | `COMPLETED IN THIS DOC` | Verified 76-test baseline | — |
| **§2** | Project Configuration System (save/load arena, floor, tiers, capacity, criteria, adaptive, standards) | `MISSING` | Lower-level `ArenaMvpConfig`, `CurvedLayoutConfig`, `PlayingFieldProfile`, `StandardsProfile` | No unified `ArenaProjectConfig` JSON/YAML schema, validation, or multi-scenario project model |
| **§3** | Multipurpose Event Engine (>= 2 events in same arena: basketball, volleyball, handball, concert, exhibition) | `PARTIAL` | `PlayingFieldProfile` (football, basketball, end-stage), `build_multi_sector_bowl` | No event presets for volleyball/handball/exhibition, no shared-arena envelope containment check, no floor-seating event mode, no multi-scenario comparator |
| **§4** | Generative Seating Design (straight, curved, radial, multi-sector, multi-tier, stagger, aisles, vomitories, WC, overhang, adaptive levels) | `EXISTING (CORE)` / `PARTIAL (ADAPTIVE)` | `layout.py`, `curved_layout.py`, `sectors.py`, `multi_tier.py`, `accessibility.py` | Missing retractable/telescopic & adjustable seating bank transformations inside the shared arena envelope |
| **§5** | Seven Determinants of Vision (exact course framework + formulas + assumptions + tables + refs) | `PARTIAL` | `formulas.py` computes individual pieces (`solve_isocidomal_profile`, `evaluate_visual_cones`, `decompose_aisle_steps`) | No unified Seven Determinants evaluator (`D1`–`D7`), missing lecture citations, horizontal `110°/60°/30°` per-seat table, & report tables |
| **§6** | Sightline Analysis Engine (C-values, eye/target, angles, head/overhang/vomitory obstructions, high-ball, multi-config compare) | `EXISTING (CORE)` / `PARTIAL (COMPARE)` | `visibility.py`, `acceleration.py`, `multi_tier.py`, `accessibility.py` | Missing side-by-side multi-scenario sightline delta comparison |
| **§7** | Adaptive & Mechanical Seating (retractable, telescopic, movable blocks, adjustable levels, states, ranges, collision/clearance) | `MISSING` | Only static geometry IR | Need `adaptive_seating.py` with operating states, kinematics/transform range, collision & clearance checks, explicit conceptual disclaimer |
| **§8** | Design Trials & Optimization + Design Development Log (record BOTH failed & successful trials with reasons) | `PARTIAL` | `optimizer.py` (seeded NSGA-II Pareto search) | Failed/rejected trials are penalized/discarded without structured Design Development Log (Trial ID, problems, changes, accept/reject reason) |
| **§9** | Rhino & Grasshopper Integration (Rhino execution, GH interface, distinguish Python adapter vs tested native GH) | `PARTIAL` | `rhino_export.py`, `rhino_sync.py`, `rhino_runners/`, `grasshopper_adapter.py` | Python GH adapter + Rhino Bridge exist; need Grasshopper `.gh` / native component verification test inside Rhino 9 Grasshopper + comparison layer sync |
| **§10** | Automated Documentation & Calculation Reports (A–E sections per scenario + formulas + comparison) | `PARTIAL` | `reporting.py` (MVP single-bank Markdown + JSON) | Missing full multipurpose project documentation (`Markdown` + `JSON` + `PDF`) covering Seven Determinants, adaptive systems, & dev log |
| **§11** | Automatic Visual Output (plans, sections, C-value plots, heatmaps, adaptive diagrams, comparison boards, Rhino perspectives) | `PARTIAL` | `rhino_sync.py` viewport capture + `rhino_capture_viewport` MCP | Missing 2D programmatic architectural drawings (`matplotlib`/`pillow`) for plans, sections, C-value diagrams, obstruction heatmaps, adaptive states, boards |
| **§12** | Recorded Design Development Video (investigate Rhino 9 capabilities; real video or ordered annotated frames + guide) | `MISSING` | Viewport PNG capture only | Need Rhino 9 animation/video probe + ordered stage frame sequence & reproducible recording guide |
| **§13** | Final Submission Package Generator (`Arena_Project/` + `submission_manifest.json`) | `MISSING` | Individual test/demo artifact dumps | Need end-to-end `submission_package.py` producing complete validated `Arena_Project/` tree + checklist |
| **§14–15** | Integrated User Workflow + Full 2-Scenario Verification | `PARTIAL` | `examples/run_end_to_end_validation.py` | Need full 2-scenario workflow test verifying report/engine parity, image consistency, and manifest completeness |

---

## 3. Academic Deliverable-to-Module Mapping

| Deliverable in `Arena_Project/` | Source Module(s) | Output Formats | Verification Method |
|---|---|---|---|
| `project_config/` | `sightline/project_config.py` | `.json`, `.yaml` | Round-trip save/load & schema validation tests |
| `scenario_A/geometry/`, `scenario_B/geometry/` | `sightline/events.py`, `sightline/rhino_export.py` | `.3dm`, scene summary `.json` | Geometric validator (`is_geometry_valid`) + `rhino3dm` inspect |
| `scenario_*/calculations/` | `sightline/determinants.py`, `sightline/formulas.py` | Seven Determinants `.json` + `.md` + CSV row tables | Determinant D1–D7 assertions + failure injection tests |
| `scenario_*/sightline_analysis/` | `sightline/visibility.py`, `sightline/standards.py` | 3D visibility `.json`, standards audit `.json` | 3D ray/BVH parity & obstruction category checks |
| `scenario_*/design_trials/` | `sightline/design_trials.py`, `sightline/optimizer.py` | `design_development_log.json`, `.md` | Assert both failed & successful trials preserved |
| `scenario_*/adaptive_systems/` | `sightline/adaptive_seating.py` | State transforms, clearance/collision report `.json`, `.md` | Collision check tests + conceptual engineering label check |
| `scenario_*/plans_sections/`, `scenario_*/visuals/` | `sightline/visuals.py` | Plans, sections, C-value charts, heatmaps, adaptive diagrams, Rhino captures `.png` | Image existence, readability (`PIL`), & non-empty pixel checks |
| `comparison/` | `sightline/events.py`, `sightline/visuals.py`, `sightline/documentation.py` | Comparison matrix `.json`, `.md`, board `.png` | Assert Scenario A vs B deltas match engine metrics |
| `grasshopper/` | `sightline/grasshopper_adapter.py` + GH verification runner | Parametric spec `.json`, CSV section table, tested GH script | IronPython 2.7 / CPython 3.13 compile + live Rhino 9 GH test |
| `rhino/` | `sightline/rhino_export.py`, `sightline/rhino_sync.py` | `.3dm` scenario models, live viewport renders `.png` | Live Rhino 9 bridge sync + MeshRays parity |
| `video/` | `sightline/visuals.py` (recording workflow) | Ordered annotated frame sequence `.png` + `RECORDING_GUIDE.md` + `video_manifest.json` (or `.mp4` if encoder verified) | File sequence ordering & honest capability metadata check |
| `final_documentation/` & `submission_manifest.json` | `sightline/documentation.py`, `sightline/submission_package.py` | Master PDF, Markdown, JSON reports + `submission_manifest.json` | Full 2-scenario E2E audit verifying every file exists & is readable |

---

## 4. Phased Implementation Roadmap

1. **Phase 1 — Seven Determinants of Vision (`sightline/determinants.py`):** Exact course framework (`D1`–`D7`), row calculation table, horizontal & vertical cone evaluation, source citations, assumptions. *(Current Sprint)*
2. **Phase 2 — Project Config & Multipurpose Event Engine (`sightline/project_config.py`, `sightline/events.py`):** Shared arena envelope, JSON/YAML config persistence, 5 event presets (`basketball`, `volleyball`, `handball`, `concert`, `exhibition`), 2-scenario comparison engine. *(Current Sprint)*
3. **Phase 3 — Adaptive & Mechanical Seating (`sightline/adaptive_seating.py`):** Retractable/telescopic banks, movable seating blocks, adjustable stage/floor platforms, operating state machine, collision & clearance checks.
4. **Phase 4 — Design Trials & Design Development Log (`sightline/design_trials.py`):** Exploration runner wrapping `optimizer.py` + parameter sweeps that records every failed and successful trial cleanly.
5. **Phase 5 — Rhino 9 & Native Grasshopper Verification:** Live Rhino 9 Grasshopper script/definition execution test + clear separation of Python adapter vs tested GH definition.
6. **Phase 6 — Automated Documentation & PDF Reports (`sightline/documentation.py`):** Full Sections A–E academic calculation & technical reports in Markdown, JSON, and PDF (`reportlab`).
7. **Phase 7 — Visual Output Pipeline & Recording Workflow (`sightline/visuals.py`):** Programmatic 2D plans/sections/C-value/heatmap/adaptive/comparison figures + Rhino perspectives + ordered development frame sequence / recording guide.
8. **Phase 8 — Final Submission Package Generator (`sightline/submission_package.py`):** Complete `Arena_Project/` directory builder, `submission_manifest.json`, and full 2-scenario end-to-end validation suite.
