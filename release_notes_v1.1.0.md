# Rhino AI MCP Toolkit v1.1.0 — Arena Sightline Design Engine & Rhino 9 Bridge Hardening

Feature release of **Rhino AI MCP Toolkit (`v1.1.0`)**, preserving 100% backward compatibility with all 13 `v1.0.0` MCP tools and CLI entrypoints while introducing the complete **Arena Sightline Design Engine (`sightline`)**, full 360° & U-shaped bowl generation, human-vision validation, live Rhino 9 synchronization, and bridge stability fixes.

---

### What's New in v1.1.0

#### 1. Full Arena Sightline Design Engine (`sightline`)
- **Analytical & Multi-Tier Sightlines (`models.py`, `formulas.py`, `layout.py`, `curved_layout.py`, `multi_tier.py`, `sectors.py`):**
  - Isocidomal, zoned, and constant-rise C-value seating section solvers with strict stair-step decomposition (`[100, 180] mm` risers) and egress checks.
  - Straight, curved radial, multi-sector, and cantilevered multi-tier seating bowl builders with aisles, vomitories, and soffit/balustrade modeling.
- **Full Arena Bowl Topologies (`arena_bowl.py`):**
  - **Full 360° Basketball Bowl** (`FULL_360_BASKETBALL`): continuous $G^1$ parallel-offset loops across all 8 zones around an exact FIBA `28 × 15 m` court (+`2 m` clear perimeter) and `3.05 m` basket rings.
  - **U-Shaped End-Stage Concert Bowl** (`U_SHAPED_END_STAGE_CONCERT`): open 5-zone frontal/wing/corner loop with strictly zero seats behind the stage apron limit.
  - **Center-Stage 360° In-the-Round** (`CENTER_STAGE_IN_THE_ROUND`) configuration.
- **3D Raycasting, Accessibility & Optimization (`raycast_py.py`, `visibility.py`, `acceleration.py`, `accessibility.py`, `optimizer.py`):**
  - Watertight triangle-mesh BVH raycasting (plus optional NumPy SAH backend) with worst-point clearance grading (`EXCELLENT`, `GOOD`, `MARGINAL`, `OBSTRUCTED`), high-ball checks, and RhinoCommon `Intersection.MeshRays` parity verification.
  - Accessible wheelchair super-riser bay placement clearing standing spectators ahead across all governing primary boundary focals.
  - Deterministic seeded NSGA-II multi-objective bowl profile optimization.
- **Human Vision, Seven Determinants & Standards Governance (`human_vision.py`, `determinants.py`, `standards.py`, `regulatory_register.py`, `events.py`, `project_config.py`):**
  - Per-seat multi-focus viewing angles (upward/downward gaze, required neck tilt, Neufert `30°/60°/110°` apparent horizontal cones, and dedicated First-Row Comfort Validation).
  - Source-backed regulatory parameter register distinguishing binding legal requirements, published sports standards (BS EN 13200-1, FIBA, SGSA Green Guide), and academic guidance.
  - Multipurpose event presets (`basketball`, `volleyball`, `handball`, `concert`, `exhibition`) with JSON/YAML project configuration round-tripping.
- **Rhino `.3dm` Export, Live Sync, Annotations & Grasshopper Bridge (`rhino_export.py`, `rhino_manifest.py`, `rhino_sync.py`, `rhino_annotations.py`, `grasshopper_adapter.py`, `reporting.py`):**
  - Unified deterministic render manifest for offline `rhino3dm` `.3dm` export and idempotent live Rhino 9 synchronization with rollback protection and protected-file guards.
  - Live Rhino 3D architectural annotation layers (dimensions, labels, sightline cones, and section markers) and dual-runtime Grasshopper Python CSV/JSON bridge.

#### 2. Live Rhino 9 Bridge & Client Hardening (`rhino_bridge.py`, `rhino_client.py`)
- IronPython 2.7 / CPython 3 compatibility fixes (`StringIO` import guard and `.format()` string formatting in `rhino_bridge.py`).
- Accurate non-deleted document object counting (`get_doc_summary`) and leak-safe `Bitmap.Dispose()` cleanup with `System.Drawing.Imaging` import in `capture_viewport`.
- Added missing top-level `urllib.parse` import in `rhino_client.py`.

#### 3. Verification & Examples
- **100 unit & integration tests** across 14 test modules (`96` offline tests passing, `4` live-Rhino integration tests gated for interactive Rhino sessions).
- **`verify_toolkit.py`** passing (`13/13` MCP tools, schemas, README documentation, and archive checks).
- End-to-end runnable scripts in `examples/` (`run_mvp_demo.py`, `run_curved_arena_demo.py`, `run_multi_tier_arena_demo.py`, `run_pilot_case_study.py`, `run_pilot_case_study_v2.py`, `run_phase2b_rhino_annotations.py`, `benchmark_raycasters.py`).

---

### Installation

```bash
git clone https://github.com/Ziad-Amr1/rhino-ai-mcp.git
cd rhino-ai-mcp
pip install -e .
# Optional Arena Sightline dependencies:
pip install -e ".[sightline]"
```

Or install the attached pre-built wheel directly:
```bash
pip install rhino_ai_mcp-1.1.0-py3-none-any.whl
```
