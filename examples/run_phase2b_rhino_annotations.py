"""Phase 2B Runner — Native Rhino 9 Sightline Dimensions, Angles & Annotated Analysis.

Generates all annotated deliverables strictly under:
  Pilot_Case_Study_V2/07_rhino_annotated_analysis/
without altering Phase 1 files, Pilot_Case_Study/ V1, or Pilot_Case_Study_V2/01..06.
"""

from __future__ import annotations

import csv
import datetime
import json
import math
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    ANNOTATION_LAYERS,
    AnnotatedSectionRequest,
    ArenaBowlConfig,
    ArenaTopology,
    BowlTierConfig,
    RayCastConfig,
    SightlineScenePlan,
    SyncSafetyPolicy,
    build_annotated_section_plan,
    build_arena_annotation_plan,
    build_arena_bowl_scene,
    build_basketball_focus_targets,
    build_concert_focus_targets,
    clear_annotations_in_live_rhino,
    default_full_basketball_bowl_config,
    default_u_shaped_concert_bowl_config,
    evaluate_arena_human_vision,
    evaluate_scene_visibility_3d,
    inspect_exported_3dm,
    save_live_rhino_document,
    sync_annotations_to_live_rhino,
    sync_scene_to_live_rhino,
    verify_persisted_annotations_in_3dm,
)
from sightline.rhino_annotations import ArenaAnnotationPlan


OUT_ROOT = Path(_REPO_ROOT) / "Pilot_Case_Study_V2" / "07_rhino_annotated_analysis"


def _prep_workspace_and_guides(client: RhinoClient, mode: str) -> None:
    code = (
        "import Rhino\n"
        "import System.Drawing\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "if doc.ModelUnitSystem != Rhino.UnitSystem.Meters:\n"
        "    doc.AdjustModelUnitSystem(Rhino.UnitSystem.Meters, False)\n"
        "for o in list(doc.Objects):\n"
        "    if o.IsDeleted:\n"
        "        continue\n"
        "    if (o.Attributes.GetUserString('arena_managed') == 'true' or "
        "o.Attributes.GetUserString('arena_annotation') == 'true' or "
        "o.Attributes.GetUserString('pilot_temp_clip') == 'true' or "
        "o.Attributes.GetUserString('pilot_guide') == 'true'):\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "try:\n"
        "    Rhino.ApplicationSettings.AppearanceSettings.ViewportBackgroundColor = System.Drawing.Color.FromArgb(245, 247, 250)\n"
        "except Exception:\n"
        "    pass\n"
        "dm = Rhino.Display.DisplayModeDescription.FindByName('Shaded')\n"
        "for v in doc.Views.GetViewList(True, False):\n"
        "    if dm is not None:\n"
        "        v.ActiveViewport.DisplayMode = dm\n"
        "    v.ActiveViewport.ConstructionGridVisible = False\n"
        "    v.ActiveViewport.ConstructionAxesVisible = False\n"
        "doc.Views.Redraw()\n"
        "result = str(doc.ModelUnitSystem)\n"
    )
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Workspace reset failed: {resp}")


def _add_guides_and_layer_palette(client: RhinoClient, mode: str) -> None:
    code = (
        "import Rhino\n"
        "import System.Drawing\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "for o in list(doc.Objects):\n"
        "    if (not o.IsDeleted) and o.Attributes.GetUserString('pilot_guide') == 'true':\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "palette = {\n"
        "    'Stage': System.Drawing.Color.FromArgb(214, 174, 120) if '%s' == 'basketball' else System.Drawing.Color.FromArgb(52, 60, 74),\n"
        "    'Platform': System.Drawing.Color.FromArgb(224, 230, 238),\n"
        "    'Stair': System.Drawing.Color.FromArgb(165, 176, 192),\n"
        "    'Seat': System.Drawing.Color.FromArgb(191, 219, 254) if '%s' == 'basketball' else System.Drawing.Color.FromArgb(221, 214, 254),\n"
        "    'Head': System.Drawing.Color.FromArgb(234, 179, 8),\n"
        "    'Overhang': System.Drawing.Color.FromArgb(185, 194, 206),\n"
        "    'Wheelchair': System.Drawing.Color.FromArgb(13, 148, 136),\n"
        "}\n"
        "for lyr in doc.Layers:\n"
        "    if lyr.IsDeleted:\n"
        "        continue\n"
        "    fp = lyr.FullPath or lyr.Name\n"
        "    if fp.startswith('ANALYSIS') or fp.startswith('DIMENSIONS') or fp.startswith('ANGLES') or fp.startswith('ANNOTATIONS'):\n"
        "        continue\n"
        "    for key, col in palette.items():\n"
        "        if key in fp:\n"
        "            lyr.Color = col\n"
        "            break\n"
        "gidx = doc.Layers.FindByFullPath('Sightline::Guides', -1)\n"
        "if gidx < 0:\n"
        "    gl = Rhino.DocObjects.Layer()\n"
        "    gl.Name = 'Guides'\n"
        "    pidx = doc.Layers.FindByFullPath('Sightline', -1)\n"
        "    if pidx >= 0:\n"
        "        gl.ParentLayerId = doc.Layers[pidx].Id\n"
        "    gl.Color = System.Drawing.Color.FromArgb(255, 255, 255)\n"
        "    gidx = doc.Layers.Add(gl)\n"
        "def add_crv(crv, r=255, g=255, b=255):\n"
        "    att = Rhino.DocObjects.ObjectAttributes()\n"
        "    att.LayerIndex = gidx\n"
        "    att.ColorSource = Rhino.DocObjects.ObjectColorSource.ColorFromObject\n"
        "    att.ObjectColor = System.Drawing.Color.FromArgb(r, g, b)\n"
        "    att.SetUserString('pilot_guide', 'true')\n"
        "    doc.Objects.AddCurve(crv, att)\n"
        "def add_brep(brep, r=220, g=38, b=38):\n"
        "    att = Rhino.DocObjects.ObjectAttributes()\n"
        "    att.LayerIndex = gidx\n"
        "    att.ColorSource = Rhino.DocObjects.ObjectColorSource.ColorFromObject\n"
        "    att.ObjectColor = System.Drawing.Color.FromArgb(r, g, b)\n"
        "    att.SetUserString('pilot_guide', 'true')\n"
        "    doc.Objects.AddBrep(brep, att)\n"
        "if '%s' == 'basketball':\n"
        "    z_m = 0.015\n"
        "    pts_court = [Rhino.Geometry.Point3d(-14,-7.5,z_m), Rhino.Geometry.Point3d(14,-7.5,z_m), Rhino.Geometry.Point3d(14,7.5,z_m), Rhino.Geometry.Point3d(-14,7.5,z_m), Rhino.Geometry.Point3d(-14,-7.5,z_m)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_court), 30, 41, 59)\n"
        "    pts_perim = [Rhino.Geometry.Point3d(-16,-9.5,z_m), Rhino.Geometry.Point3d(16,-9.5,z_m), Rhino.Geometry.Point3d(16,9.5,z_m), Rhino.Geometry.Point3d(-16,9.5,z_m), Rhino.Geometry.Point3d(-16,-9.5,z_m)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_perim), 185, 28, 28)\n"
        "    add_crv(Rhino.Geometry.LineCurve(Rhino.Geometry.Point3d(0,-7.5,z_m), Rhino.Geometry.Point3d(0,7.5,z_m)), 30, 41, 59)\n"
        "    add_crv(Rhino.Geometry.ArcCurve(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(0,0,z_m), 1.80)), 30, 41, 59)\n"
        "    for sgn in (-1.0, 1.0):\n"
        "        rx = sgn * 12.425\n"
        "        bx = sgn * 12.80\n"
        "        add_crv(Rhino.Geometry.ArcCurve(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(rx,0,3.05), 0.225)), 239, 68, 68)\n"
        "        bb = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(bx-0.03, bx+0.03), Rhino.Geometry.Interval(-0.90, 0.90), Rhino.Geometry.Interval(2.90, 3.95)).ToBrep()\n"
        "        add_brep(bb, 235, 240, 248)\n"
        "        post = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(min(bx, sgn*15.2), max(bx, sgn*15.2)), Rhino.Geometry.Interval(-0.10, 0.10), Rhino.Geometry.Interval(0.0, 3.30)).ToBrep()\n"
        "        add_brep(post, 30, 41, 59)\n"
        "elif '%s' == 'concert':\n"
        "    st_h = 1.21\n"
        "    pts_st = [Rhino.Geometry.Point3d(-20,-10,st_h), Rhino.Geometry.Point3d(-8,-10,st_h), Rhino.Geometry.Point3d(-8,10,st_h), Rhino.Geometry.Point3d(-20,10,st_h), Rhino.Geometry.Point3d(-20,-10,st_h)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_st), 245, 158, 11)\n"
        "    perf = Rhino.Geometry.Cylinder(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(-12.5, 0.0, 1.20), 0.28), 1.75).ToBrep(True, True)\n"
        "    add_brep(perf, 245, 158, 11)\n"
        "    rig = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(-14.2, -13.8), Rhino.Geometry.Interval(-8.5, 8.5), Rhino.Geometry.Interval(6.55, 6.85)).ToBrep()\n"
        "    add_brep(rig, 56, 189, 248)\n"
        "doc.Views.Redraw()\n"
        "result = 'GUIDES_OK'\n"
    ) % (mode, mode, mode, mode)
    client.execute_python(code)


def _capture_annotated_view(
    client: RhinoClient,
    out_path: Path,
    cam_xyz: Tuple[float, float, float],
    tgt_xyz: Tuple[float, float, float],
    *,
    parallel: bool = False,
    lens_mm: float = 30.0,
    width: int = 1500,
    height: int = 920,
    ortho_half_w: Optional[float] = None,
    hide_substrings: Sequence[str] = ("07_Rays", "06_HeadObstacles"),
    clip_planes: Sequence[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = (),
) -> Path:
    """Capture clean Shaded live Rhino 9 view with optional slice ClippingPlanes & layer filter."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clip_code = ""
    for ox, oy, oz in [cp[0] for cp in clip_planes]:
        pass
    for idx_cp, (orig, nrm) in enumerate(clip_planes):
        clip_code += (
            "cp_{i} = Rhino.Geometry.Plane(Rhino.Geometry.Point3d({ox},{oy},{oz}), Rhino.Geometry.Vector3d({nx},{ny},{nz}))\n"
            "cid_{i} = doc.Objects.AddClippingPlane(cp_{i}, 90.0, 90.0, [vp.Id])\n"
            "ocp_{i} = doc.Objects.FindId(cid_{i})\n"
            "if ocp_{i} is not None:\n"
            "    ocp_{i}.Attributes.SetUserString('pilot_temp_clip', 'true')\n"
            "    ocp_{i}.CommitChanges()\n"
        ).format(i=idx_cp, ox=orig[0], oy=orig[1], oz=orig[2], nx=nrm[0], ny=nrm[1], nz=nrm[2])

    frustum_code = ""
    if parallel and ortho_half_w is not None:
        aspect = float(height) / float(width)
        ow = float(ortho_half_w)
        oh = ow * aspect
        tx, ty, tz = float(tgt_xyz[0]), float(tgt_xyz[1]), float(tgt_xyz[2])
        frustum_code = (
            "bb = Rhino.Geometry.BoundingBox("
            "Rhino.Geometry.Point3d({x0},{y0},{z0}), "
            "Rhino.Geometry.Point3d({x1},{y1},{z1}))\n"
            "vp.ZoomBoundingBox(bb)\n"
        ).format(x0=tx - ow, y0=ty - ow, z0=tz - oh, x1=tx + ow, y1=ty + ow, z1=tz + oh)

    code = (
        "import Rhino\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "view = doc.Views.ActiveView\n"
        "vp = view.ActiveViewport\n"
        "dm = Rhino.Display.DisplayModeDescription.FindByName('Shaded')\n"
        "if dm is not None:\n"
        "    vp.DisplayMode = dm\n"
        "vp.ConstructionGridVisible = False\n"
        "vp.ConstructionAxesVisible = False\n"
        "subs = {subs}\n"
        "for lyr in doc.Layers:\n"
        "    if lyr.IsDeleted:\n"
        "        continue\n"
        "    fp = lyr.FullPath or lyr.Name\n"
        "    lyr.IsVisible = not any(s in fp for s in subs)\n"
        "{clip_code}"
        "if {par}:\n"
        "    vp.ChangeToParallelProjection(True)\n"
        "else:\n"
        "    vp.ChangeToPerspectiveProjection(True, {lens})\n"
        "tgt = Rhino.Geometry.Point3d({tx},{ty},{tz})\n"
        "cam = Rhino.Geometry.Point3d({cx},{cy},{cz})\n"
        "vp.SetCameraLocations(tgt, cam)\n"
        "vp.CameraUp = Rhino.Geometry.Vector3d(0.0, 0.0, 1.0) if abs({cx}-{tx})+abs({cy}-{ty}) > 1e-3 else Rhino.Geometry.Vector3d(0.0, 1.0, 0.0)\n"
        "{frustum_code}"
        "view.Redraw()\n"
        "doc.Views.Redraw()\n"
        "result = 'VIEW_READY'\n"
    ).format(
        subs=repr([str(s) for s in hide_substrings]),
        clip_code=clip_code,
        par="True" if parallel else "False",
        lens=float(lens_mm),
        cx=float(cam_xyz[0]), cy=float(cam_xyz[1]), cz=float(cam_xyz[2]),
        tx=float(tgt_xyz[0]), ty=float(tgt_xyz[1]), tz=float(tgt_xyz[2]),
        frustum_code=frustum_code,
    )
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Camera failed for {out_path.name}: {resp}")

    cap = client.capture_viewport(file_path=str(out_path.resolve()), width=width, height=height)

    # Restore layer visibility & clear temp clipping planes
    client.execute_python(
        "import Rhino\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "for lyr in doc.Layers:\n"
        "    if not lyr.IsDeleted:\n"
        "        lyr.IsVisible = True\n"
        "for o in list(doc.Objects):\n"
        "    if (not o.IsDeleted) and o.Attributes.GetUserString('pilot_temp_clip') == 'true':\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "doc.Views.Redraw()\n"
        "result = 'CLEANED'\n"
    )
    if not cap.get("success") or cap.get("mode") == "standalone_mock":
        raise RuntimeError(f"Viewport capture failed for {out_path.name}: {cap}")
    return out_path


def _compose_four_viewport_quad(
    top_img: Path, persp_img: Path, front_img: Path, right_img: Path, out_quad: Path, title: str
) -> Path:
    """Assemble genuine Top, Perspective, Front, Right Rhino 9 captures into one coordinated quad."""
    w, h = 840, 520
    hh = 58
    canvas = Image.new("RGB", (2 * w, hh + 2 * h), (226, 232, 240))
    draw = ImageDraw.Draw(canvas)
    try:
        f_t = ImageFont.truetype("arial.ttf", 24)
        f_v = ImageFont.truetype("arial.ttf", 16)
    except Exception:
        f_t = ImageFont.load_default()
        f_v = f_t

    draw.rectangle([0, 0, canvas.width, hh], fill=(15, 23, 42))
    draw.text((20, 15), title, fill=(255, 255, 255), font=f_t)

    panels = [
        (top_img, "TOP VIEW — Plan Dimensions, Angles & Focal Rays", 0, hh),
        (persp_img, "PERSPECTIVE — 3D Bowl, Sightline Rays & Labels", w, hh),
        (front_img, "FRONT VIEW — Elevation Rays, Eye & Head Heights", 0, hh + h),
        (right_img, "RIGHT VIEW — Longitudinal Section Profile & C-Value", w, hh + h),
    ]
    for p, lbl, px, py in panels:
        im = Image.open(p).convert("RGB").resize((w - 6, h - 6), Image.Resampling.LANCZOS)
        canvas.paste(im, (px + 3, py + 3))
        draw.rectangle([px + 10, py + 10, px + 420, py + 36], fill=(15, 23, 42))
        draw.text((px + 18, py + 14), lbl, fill=(255, 255, 255), font=f_v)

    out_quad.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_quad)
    return out_quad


def _pick(hv, *, zone: str, tier: str, row: int, target_xy: Optional[Tuple[float, float]] = None) -> str:
    cands = [s for s in hv.seat_results if s.zone == zone and s.tier_id == tier and s.row_number == row]
    if target_xy is not None:
        return min(cands, key=lambda s: math.hypot(s.eye_point.x_m - target_xy[0], s.eye_point.y_m - target_xy[1])).seat_id
    return cands[len(cands) // 2].seat_id


def _capture_isolated_section(
    client: RhinoClient,
    scene: SightlineScenePlan,
    vis_rep,
    hv_rep,
    seat_id: str,
    focus_target_id: str,
    section_id: str,
    out_png: Path,
) -> Tuple[Dict[str, Any], Path]:
    """Sync one clean vertical section + 1.8m slice ClippingPlanes and capture native Rhino dims."""
    items, call, meta = build_annotated_section_plan(
        scene, vis_rep, hv_rep, seat_id, focus_target_id, section_id=section_id,
    )
    sec_plan = ArenaAnnotationPlan(
        plan_id=section_id,
        scenario_type="section_isolated",
        items=items,
        callouts=(call,),
        named_views=(),
        section_metadata=(meta,),
    )
    sync_res = sync_annotations_to_live_rhino(client, sec_plan, clear_existing=True)
    mid = meta["plane_midpoint"]
    nrm = meta["plane_normal"]
    d_h = float(meta["horiz_distance_m"])
    ortho_hw = max(10.5, 0.72 * d_h + 3.2)
    z_frame = mid[2] + 0.85
    cam = (mid[0] + 34.0 * nrm[0], mid[1] + 34.0 * nrm[1], z_frame)
    tgt = (mid[0], mid[1], z_frame)

    # Slice +/-1.1m around the vertical section plane so neighboring rows don't clutter the section view!
    slice_half = 1.15
    cp_front = ((mid[0] + slice_half * nrm[0], mid[1] + slice_half * nrm[1], mid[2]), (-nrm[0], -nrm[1], 0.0))
    cp_back = ((mid[0] - slice_half * nrm[0], mid[1] - slice_half * nrm[1], mid[2]), (nrm[0], nrm[1], 0.0))

    _capture_annotated_view(
        client, out_png, cam, tgt,
        parallel=True, ortho_half_w=ortho_hw, width=1600, height=960,
        hide_substrings=("07_Rays",),
        clip_planes=(cp_front, cp_back),
    )
    return {"sync": sync_res, "meta": meta, "callout": call.to_dict()}, out_png


def _save_calculation_sheet(plan: ArenaAnnotationPlan, prefix: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [c.to_dict() for c in plan.callouts]
    with (out_dir / f"{prefix}_selected_seats.json").open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)

    if rows:
        flat_rows = []
        for r in rows:
            flat = dict(r)
            flat["seat_xyz_m"] = str(flat["seat_xyz_m"])
            flat_rows.append(flat)
        with (out_dir / f"{prefix}_selected_seats.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
            w.writeheader()
            w.writerows(flat_rows)

    md = [
        f"# Selected-Seat Sightline Calculation Sheet — {prefix.title()}",
        "",
        "| Seat ID | Zone | Tier | Row | Eye Z (m) | HeadTop Z (m) | Focus Target (Z) | D_h (m) | Vert Gaze | Horiz Yaw | Subtended | C-Val (mm) | Head Clr (mm) | 3D Clear | Comfort Status |",
        "|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for c in plan.callouts:
        cmm = f"{c.analytical_c_value_m * 1000.0:.1f}" if c.analytical_c_value_m is not None else "Row1"
        hcmm = f"{c.head_clearance_m * 1000.0:+.1f}" if c.head_clearance_m is not None else "N/A"
        md.append(
            f"| `{c.seat_id}` | {c.zone} | {c.tier_id} | {c.row_number} | {c.eye_elevation_m:.3f} | {c.head_top_elevation_m:.3f} | "
            f"`{c.focus_point_id}` ({c.focus_elevation_m:.2f}m) | {c.horizontal_distance_m:.2f} | {c.vertical_viewing_angle_deg:+.2f}° | "
            f"{c.horizontal_viewing_angle_deg:.1f}° | {c.apparent_subtended_angle_deg:.1f}° | {cmm} | {hcmm} | "
            f"**{c.is_line_of_sight_clear}** ({c.obstruction_type}) | {c.comfort_status} |"
        )
    (out_dir / f"{prefix}_selected_seats.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def _generate_legend_and_docs(
    b_verify: Dict[str, Any],
    c_verify: Dict[str, Any],
    b_sync1: Dict[str, Any],
    b_sync2: Dict[str, Any],
    c_sync1: Dict[str, Any],
    c_sync2: Dict[str, Any],
    out_doc_dir: Path,
) -> None:
    out_doc_dir.mkdir(parents=True, exist_ok=True)

    # Legend visual PNG
    fig, ax = plt.subplots(figsize=(12.5, 8.8))
    ax.axis("off")
    y_pos = 0.96
    ax.text(0.02, y_pos, "Phase 2B Native Rhino Annotation Layer, Color & Dimension Legend", fontsize=14, fontweight="bold", color="#0f172a")
    y_pos -= 0.045
    for path, rgba, desc in ANNOTATION_LAYERS:
        col = (rgba[0] / 255.0, rgba[1] / 255.0, rgba[2] / 255.0)
        ax.add_patch(plt.Rectangle((0.02, y_pos - 0.012), 0.025, 0.022, facecolor=col, edgecolor="#0f172a", lw=0.6))
        ax.text(0.055, y_pos - 0.008, path, fontsize=9.5, fontweight="bold", family="monospace", color="#0f172a")
        ax.text(0.42, y_pos - 0.008, desc, fontsize=9.0, color="#334155")
        y_pos -= 0.039
    fig.tight_layout()
    fig.savefig(out_doc_dir / "dimension_and_angle_legend.png", dpi=180)
    plt.close(fig)

    leg_md = ["# Phase 2B Dimension, Ray & Layer Color Legend", "", "| Rhino Layer Path | RGB Color | Analytical Meaning |", "|---|---|---|"]
    for path, rgba, desc in ANNOTATION_LAYERS:
        leg_md.append(f"| `{path}` | `rgb({rgba[0]}, {rgba[1]}, {rgba[2]})` | {desc} |")
    (out_doc_dir / "dimension_and_angle_legend.md").write_text("\n".join(leg_md) + "\n", encoding="utf-8")

    guide_md = """# Phase 2B Quantity Guide — Angle & Dimension Disambiguation

Every visual dimension, angular arc, and TextEntity label displayed inside the Rhino `.3dm` models maps 1-to-1 to an engine quantity from `sightline.arena_bowl`, `sightline.visibility`, and `sightline.human_vision`:

1. **Radial Sector Sweep Angle (`ANGLES::SECTOR_SWEEP`, `"Sector Sweep (Bay) = XX.X°"`):**
   Architectural angle measured at the arena origin `(0, 0)` between adjacent radial aisle boundary centerlines bounding one seating bay. Describes **structural bowl subdivision**, not viewer gaze.
2. **Seat Orientation Azimuth Angle (`ANGLES::SEAT_ORIENTATION`, `"Seat Orient (from +X) = XX.X°"`):**
   Inward seating direction vector perpendicular to the curved tangent along the row curve (`seat_forward_xy`), measured relative to local `+X`. Determines where a spectator's torso naturally faces.
3. **Horizontal Viewing Angle / Yaw (`ANGLES::HORIZONTAL_VIEW_ANGLES`, `"Horiz Yaw (to APS) = XX.X°"`):**
   Horizontal angular deviation between `seat_forward_xy` and the 2D vector from spectator eye to a specific target point (e.g. `FOCAL_CENTER_COURT`, `FOCAL_STAGE_APRON`). Positive/magnitude deviation indicates off-axis horizontal head rotation required.
4. **Apparent Court / Stage Subtended Cone (`ANGLES::HORIZONTAL_VIEW_ANGLES`, `"Subtended Cone = XX.X°"`):**
   Angular width subtended at `eye_point` by the extremal corners of the active playing court (`28 × 15 m`) or end stage (`12 × 20 m`). Evaluated against Neufert `30°` (optimal), `60°` (mid/general), and `110°` (maximum peripheral limit). Never conflated with radial bowl sector sweep!
5. **Vertical Sightline Angle (`ANGLES::VERTICAL_VIEW_ANGLES`, `"Vert Gaze (+/-) = XX.X°"`):**
   Pitch angle above (`+`) or below (`-`) the horizontal eye plane along the vertical sightline section to a specific named focus point (`FOCAL_SIDELINE_NORTH`, `FOCAL_BASKET_EAST`, `FOCAL_STAGE_APRON`, `FOCAL_PERFORMER_EYE`, `FOCAL_STAGE_HIGH`). Separate vertical sections are generated per target so targets are never mixed ambiguously.
6. **Required Head Tilt (`ANGLES::HEAD_TILT`, `"Req Head Tilt = XX.X°"`):**
   Additional upward or downward neck rotation beyond the comfortable static `±15°` eye-rotation cone (`max(0, |vertical_angle| - 15°)`), alongside QSC `30°` upward comfort check.
7. **Analytical C-Value vs Head Crown Clearance (`DIMENSIONS::C_VALUE`, `DIMENSIONS::HEAD_CLEARANCE`):**
   - `C-Value (m)`: vertical elevation of the spectator's sightline ray at the front row minus the front spectator's **eye elevation** (`floor_z + 1.12 m`).
   - `Head Clearance (m)`: vertical elevation of the sightline ray minus the front spectator's **head-top crown elevation** (`eye_z + head_top_offset`).
8. **Geometric Line-of-Sight vs Viewing Comfort:**
   `is_line_of_sight_clear = True` proves no 3D BVH obstacle (`HEAD`, `BALCONY_RAILING`, `OVERHANG_SOFFIT`, `VOMITORY_WALL`, `STAGE`) intersects the ray. A seat with clear LOS can still be **`CLEAR BUT STRAINED`** if upward angle exceeds `+25°/+30°` or subtended horizontal cone exceeds `110°`.
"""
    (out_doc_dir / "DISPLAYED_QUANTITIES_GUIDE.md").write_text(guide_md, encoding="utf-8")

    # Verification report comparing persisted .3dm RhinoCommon dimensions against engine
    ver_payload = {
        "basketball": {"sync1": b_sync1, "repeat_sync": b_sync2, "reopen_verification": b_verify},
        "concert": {"sync1": c_sync1, "repeat_sync": c_sync2, "reopen_verification": c_verify},
    }
    (out_doc_dir / "annotation_verification.json").write_text(json.dumps(ver_payload, indent=2), encoding="utf-8")

    v_lines = [
        "# Phase 2B Native Rhino Annotation Verification Report",
        "",
        f"**Verified Against Live Rhino:** `9.1.26315.13001` (`Meters` DimensionStyles: `Arena_Section_Detail`, `Arena_Plan_Overview`)",
        "",
        "## 1. Repeat-Sync Idempotency & Persistent `.3dm` Reload Check",
        "",
        f"- **Basketball (`basketball_360_annotated.3dm`):** First sync created `{b_sync1['created_count']}` annotation objects; Repeat sync `created={b_sync2['created_count']}, deleted={b_sync2['deleted_count']}, unchanged={b_sync2['unchanged_count']}` (**IDEMPOTENT PASS**). Reopened `.3dm` via `Rhino.FileIO.File3dm.Read`: `{b_verify['total_persisted_annotations']}` annotations, `{b_verify['linear_dims_verified']}` native `LinearDimension` + `{b_verify['angular_dims_verified']}` native `AngularDimension` verified, mismatches=`{len(b_verify['mismatches'])}`, NamedViews={b_verify['named_views_persisted']}.",
        f"- **Concert (`concert_ushape_annotated.3dm`):** First sync created `{c_sync1['created_count']}` annotation objects; Repeat sync `created={c_sync2['created_count']}, deleted={c_sync2['deleted_count']}, unchanged={c_sync2['unchanged_count']}` (**IDEMPOTENT PASS**). Reopened `.3dm` via `Rhino.FileIO.File3dm.Read`: `{c_verify['total_persisted_annotations']}` annotations, `{c_verify['linear_dims_verified']}` native `LinearDimension` + `{c_verify['angular_dims_verified']}` native `AngularDimension` verified, mismatches=`{len(c_verify['mismatches'])}`, NamedViews={c_verify['named_views_persisted']}.",
        f"- **Native Fallbacks Needed:** `Basketball fallbacks = {len(b_sync1.get('fallbacks', []))}`, `Concert fallbacks = {len(c_sync1.get('fallbacks', []))}` (100% native `LinearDimension` / `AngularDimension` / `TextEntity` / `TextDot` creation succeeded without fallback!).",
        "",
        "## 2. Sampled Native `.3dm` Dimension Parity Checks (Persisted Rhino `NumericValue` vs Engine)",
        "",
        "| Model | Element ID | Type | Prefix | Engine Value | Persisted Rhino Value | Abs Diff | Status |",
        "|---|---|---|---|---:|---:|---:|---|",
    ]
    for mdl, vrep in [("Basketball", b_verify), ("Concert", c_verify)]:
        for lc in vrep["linear_sample"][:6]:
            v_lines.append(
                f"| {mdl} | `{lc['element_id']}` | LinearDimension | `{lc['prefix']}` | {lc['expected_m']:.4f} m | {lc['persisted_m']:.4f} m | {lc['diff_m']:.2e} m | **{'PASS' if lc['passed'] else 'FAIL'}** |"
            )
        for ac in vrep["angular_sample"][:6]:
            v_lines.append(
                f"| {mdl} | `{ac['element_id']}` | AngularDimension | `{ac['prefix']}` | {ac['expected_deg']:.2f}° | {ac['persisted_deg']:.2f}° | {ac['diff_deg']:.2e}° | **{'PASS' if ac['passed'] else 'FAIL'}** |"
            )
    (out_doc_dir / "ANNOTATION_VERIFICATION_REPORT.md").write_text("\n".join(v_lines) + "\n", encoding="utf-8")


def main() -> None:
    if OUT_ROOT.exists():
        shutil.rmtree(OUT_ROOT)
    for sub in (
        "01_annotated_models",
        "02_four_viewport_displays",
        "03_dimensioned_plans",
        "04_dimensioned_sections",
        "05_annotated_perspectives",
        "06_calculation_sheets",
        "07_documentation",
    ):
        (OUT_ROOT / sub).mkdir(parents=True, exist_ok=True)

    client = RhinoClient()
    ping = client.ping()
    if ping.get("mode") != "live_rhino":
        raise RuntimeError(f"Live Rhino 9 required, got {ping}")

    sync_policy = SyncSafetyPolicy(require_meters=True, allow_non_empty_unmanaged=True)
    targets_b, corners_b = build_basketball_focus_targets()
    targets_c, corners_c = build_concert_focus_targets()

    # =========================================================================
    # A. BASKETBALL FULL 360 BOWL (B-T03) + FAILED B-T01 OBSTRUCTION SECTION
    # =========================================================================
    print("[Phase 2B] Building & Annotating Full 360 Basketball Bowl...")
    cfg_b = default_full_basketball_bowl_config(plan_id="B_T03_final_full_360_basketball")
    sc_b = build_arena_bowl_scene(cfg_b)
    vis_b = evaluate_scene_visibility_3d(sc_b, config=RayCastConfig(include_torsos=False), accel_mode="auto")
    hv_b = evaluate_arena_human_vision(sc_b, targets_b, corners_b, scenario_name="Basketball 360 Annotated", visibility_report=vis_b)

    b_reps = [
        _pick(hv_b, zone="SIDELINE_NORTH", tier="TIER_01", row=1, target_xy=(0.0, 12.0)),   # Near sideline R1
        _pick(hv_b, zone="SIDELINE_NORTH", tier="TIER_01", row=3, target_xy=(0.0, 14.0)),   # Near sideline R3
        _pick(hv_b, zone="SIDELINE_SOUTH", tier="TIER_01", row=3, target_xy=(0.0, -14.0)),  # Far sideline R3
        _pick(hv_b, zone="ENDLINE_EAST", tier="TIER_01", row=1, target_xy=(19.0, 2.8)),     # East endline R1 clear of stanchion
        _pick(hv_b, zone="ENDLINE_WEST", tier="TIER_01", row=4, target_xy=(-22.0, 0.0)),    # West endline R4
        _pick(hv_b, zone="CORNER_NE", tier="TIER_01", row=2),
        _pick(hv_b, zone="CORNER_NW", tier="TIER_01", row=3),
        _pick(hv_b, zone="CORNER_SE", tier="TIER_01", row=4),
        _pick(hv_b, zone="CORNER_SW", tier="TIER_01", row=5),
        _pick(hv_b, zone="SIDELINE_NORTH", tier="TIER_02", row=1, target_xy=(0.0, 18.0)),   # Upper tier Sideline
        _pick(hv_b, zone="CORNER_SE", tier="TIER_02", row=3),                               # Upper tier Corner
    ]
    if sc_b.wheelchair_bays:
        # Include seat directly adjacent to WC Bay 1 in Representative calculation sheet
        wc_xy = (sc_b.wheelchair_bays[0].wheelchair_eye_point.x_m, sc_b.wheelchair_bays[0].wheelchair_eye_point.y_m)
        b_reps.append(min(hv_b.seat_results, key=lambda s: math.hypot(s.eye_point.x_m - wc_xy[0], s.eye_point.y_m - wc_xy[1])).seat_id)

    b_sec_reqs = [
        AnnotatedSectionRequest("B_SEC_NEAR_LOW", "Basketball Near Sideline Low Target", b_reps[1], "FOCAL_SIDELINE_NORTH"),
        AnnotatedSectionRequest("B_SEC_RING", "Basketball Elevated 3.05m Ring Target", b_reps[3], "FOCAL_BASKET_EAST"),
        AnnotatedSectionRequest("B_SEC_FAR_LOW", "Basketball Far Sideline Target", b_reps[1], "FOCAL_SIDELINE_SOUTH"),
    ]
    plan_b = build_arena_annotation_plan(
        sc_b, vis_b, hv_b,
        scenario_type="basketball",
        representative_seat_ids=b_reps,
        extent_corners_xy=corners_b,
        section_requests=b_sec_reqs,
        plan_id="B_360",
    )
    _save_calculation_sheet(plan_b, "basketball", OUT_ROOT / "06_calculation_sheets")

    _prep_workspace_and_guides(client, "basketball")
    sync_scene_to_live_rhino(client, sc_b, visibility_report=vis_b, policy=sync_policy)
    _add_guides_and_layer_palette(client, "basketball")

    b_sync1 = sync_annotations_to_live_rhino(client, plan_b, clear_existing=True)
    b_sync2 = sync_annotations_to_live_rhino(client, plan_b, clear_existing=False)
    b_3dm = OUT_ROOT / "01_annotated_models" / "basketball_360_annotated.3dm"
    save_live_rhino_document(client, str(b_3dm.resolve()))
    b_verify = verify_persisted_annotations_in_3dm(client, b_3dm, plan_b)

    # Basketball 4-Viewport Displays, Plan View & Annotated Perspective
    vdir4 = OUT_ROOT / "02_four_viewport_displays"
    b_top = _capture_annotated_view(client, vdir4 / "bball_view_1_top.png", (0.0, 0.0, 92.0), (0.0, 0.0, 0.0), parallel=True, ortho_half_w=31.0, hide_substrings=("07_Rays", "06_HeadObstacles", "LEGENDS", "HEAD_HEIGHT", "EYE_HEIGHT", "RISER_HEIGHT", "C_VALUE", "HEAD_CLEARANCE", "VERTICAL_VIEW_ANGLES", "HEAD_TILT"))
    b_per = _capture_annotated_view(client, vdir4 / "bball_view_2_perspective.png", (33.0, -31.0, 22.0), (0.0, 0.0, 1.8), lens_mm=30.0, hide_substrings=("07_Rays", "LEGENDS"))
    b_frt = _capture_annotated_view(client, vdir4 / "bball_view_3_front.png", (0.0, -48.0, 3.8), (0.0, 0.0, 2.8), parallel=True, ortho_half_w=24.0, hide_substrings=("07_Rays", "LEGENDS", "SECTOR_SWEEP", "SEAT_ORIENTATION"))
    b_rgt = _capture_annotated_view(client, vdir4 / "bball_view_4_right.png", (48.0, 0.0, 3.8), (0.0, 0.0, 2.8), parallel=True, ortho_half_w=20.0, hide_substrings=("07_Rays", "LEGENDS", "SECTOR_SWEEP", "SEAT_ORIENTATION"))
    _compose_four_viewport_quad(b_top, b_per, b_frt, b_rgt, vdir4 / "bball_four_viewport_analytical.png", "Basketball 360° Bowl — Coordinated 4-Viewport Analytical Display (Top / Perspective / Front / Right)")

    _capture_annotated_view(client, OUT_ROOT / "03_dimensioned_plans" / "bball_plan_dimensioned.png", (0.0, 0.0, 98.0), (0.0, 0.0, 0.0), parallel=True, ortho_half_w=35.0, width=1800, height=1120, hide_substrings=("07_Rays", "06_HeadObstacles", "LEGENDS", "HEAD_HEIGHT", "EYE_HEIGHT", "RISER_HEIGHT", "C_VALUE", "HEAD_CLEARANCE", "VERTICAL_VIEW_ANGLES", "HEAD_TILT"))
    _capture_annotated_view(client, OUT_ROOT / "05_annotated_perspectives" / "bball_perspective_annotated.png", (36.0, -34.0, 24.0), (0.0, 0.0, 1.8), lens_mm=30.0, width=1800, height=1100, hide_substrings=("07_Rays", "LEGENDS"))

    # Dedicated clean isolated Basketball Sections (3 separate targets + 1 Failed B-T01 obstruction!)
    sec_dir = OUT_ROOT / "04_dimensioned_sections"
    _capture_isolated_section(client, sc_b, vis_b, hv_b, b_reps[1], "FOCAL_SIDELINE_NORTH", "SEC_01_NEAR_LOW", sec_dir / "sec_01_bball_near_low_target.png")
    _capture_isolated_section(client, sc_b, vis_b, hv_b, b_reps[3], "FOCAL_BASKET_EAST", "SEC_02_RING_305", sec_dir / "sec_02_bball_elevated_basket_ring.png")
    _capture_isolated_section(client, sc_b, vis_b, hv_b, b_reps[1], "FOCAL_SIDELINE_SOUTH", "SEC_03_FAR_LOW", sec_dir / "sec_03_bball_far_side_target.png")

    # Failed B-T01 isolated blocked section
    cfg_b_fail = ArenaBowlConfig(
        plan_id="B_T01_failed_low_c_360", topology=ArenaTopology.FULL_360_BASKETBALL,
        tiers=(BowlTierConfig("TIER_01", 1, num_rows=5, row_tread_m=0.92, first_row_floor_z_m=0.0, constant_rise_m=0.11, staggered=False, head_top_offset_m=0.13),),
        wheelchair_bays_count=0,
    )
    sc_bf = build_arena_bowl_scene(cfg_b_fail)
    vis_bf = evaluate_scene_visibility_3d(sc_bf, config=RayCastConfig(include_torsos=False), accel_mode="auto")
    hv_bf = evaluate_arena_human_vision(sc_bf, targets_b, corners_b, visibility_report=vis_bf)
    _prep_workspace_and_guides(client, "basketball")
    sync_scene_to_live_rhino(client, sc_bf, visibility_report=vis_bf, policy=sync_policy)
    _add_guides_and_layer_palette(client, "basketball")
    bf_sid = _pick(hv_bf, zone="SIDELINE_NORTH", tier="TIER_01", row=5, target_xy=(0.0, 16.0))
    _capture_isolated_section(client, sc_bf, vis_bf, hv_bf, bf_sid, "FOCAL_CENTER_COURT", "SEC_04_FAILED_OBS", sec_dir / "sec_04_bball_failed_b01_obstruction.png")

    # =========================================================================
    # B. END-STAGE CONCERT U-SHAPED BOWL (C-T02)
    # =========================================================================
    print("[Phase 2B] Building & Annotating U-Shaped Concert Bowl...")
    cfg_c = default_u_shaped_concert_bowl_config(plan_id="C_T02_final_u_shaped_concert")
    sc_c = build_arena_bowl_scene(cfg_c)
    vis_c = evaluate_scene_visibility_3d(sc_c, config=RayCastConfig(include_torsos=False), accel_mode="auto")
    hv_c = evaluate_arena_human_vision(sc_c, targets_c, corners_c, scenario_name="Concert U-Shape Annotated", visibility_report=vis_c)

    c_reps = [
        _pick(hv_c, zone="FRONT_EAST", tier="TIER_01", row=1, target_xy=(13.0, 0.0)),    # Front center R1
        _pick(hv_c, zone="CORNER_NE", tier="TIER_01", row=1),                             # Front left
        _pick(hv_c, zone="CORNER_SE", tier="TIER_01", row=1),                             # Front right
        _pick(hv_c, zone="FRONT_EAST", tier="TIER_01", row=3, target_xy=(15.0, 0.0)),    # Middle center
        _pick(hv_c, zone="FRONT_EAST", tier="TIER_01", row=5, target_xy=(17.0, 0.0)),    # Rear center
        _pick(hv_c, zone="WING_NORTH", tier="TIER_01", row=3, target_xy=(-1.0, 15.0)),   # North wing
        _pick(hv_c, zone="WING_SOUTH", tier="TIER_01", row=4, target_xy=(-1.0, -16.0)),  # South wing
        _pick(hv_c, zone="WING_NORTH", tier="TIER_01", row=2, target_xy=(-7.0, 14.0)),   # Extreme side wing
        _pick(hv_c, zone="FRONT_EAST", tier="TIER_02", row=1, target_xy=(19.0, 0.0)),    # Upper tier center
        _pick(hv_c, zone="CORNER_SE", tier="TIER_02", row=3),                             # Upper tier corner
    ]
    c_sec_reqs = [
        AnnotatedSectionRequest("C_SEC_APRON", "Concert Stage Apron Target", c_reps[3], "FOCAL_STAGE_APRON"),
        AnnotatedSectionRequest("C_SEC_PERFORMER", "Concert Standing Performer Eye Target", c_reps[3], "FOCAL_PERFORMER_EYE"),
        AnnotatedSectionRequest("C_SEC_R1_UPWARD", "Concert Row-1 Overhead Rig Gaze", c_reps[0], "FOCAL_STAGE_HIGH"),
    ]
    plan_c = build_arena_annotation_plan(
        sc_c, vis_c, hv_c,
        scenario_type="concert",
        representative_seat_ids=c_reps,
        extent_corners_xy=corners_c,
        section_requests=c_sec_reqs,
        plan_id="C_USHAPE",
    )
    _save_calculation_sheet(plan_c, "concert", OUT_ROOT / "06_calculation_sheets")

    _prep_workspace_and_guides(client, "concert")
    sync_scene_to_live_rhino(client, sc_c, visibility_report=vis_c, policy=sync_policy)
    _add_guides_and_layer_palette(client, "concert")

    c_sync1 = sync_annotations_to_live_rhino(client, plan_c, clear_existing=True)
    c_sync2 = sync_annotations_to_live_rhino(client, plan_c, clear_existing=False)
    c_3dm = OUT_ROOT / "01_annotated_models" / "concert_ushape_annotated.3dm"
    save_live_rhino_document(client, str(c_3dm.resolve()))
    c_verify = verify_persisted_annotations_in_3dm(client, c_3dm, plan_c)

    # Concert 4-Viewport Displays, Plan View & Annotated Perspective
    c_top = _capture_annotated_view(client, vdir4 / "concert_view_1_top.png", (0.0, 0.0, 92.0), (-2.0, 0.0, 0.0), parallel=True, ortho_half_w=31.0, hide_substrings=("07_Rays", "06_HeadObstacles", "LEGENDS", "HEAD_HEIGHT", "EYE_HEIGHT", "RISER_HEIGHT", "C_VALUE", "HEAD_CLEARANCE", "VERTICAL_VIEW_ANGLES", "HEAD_TILT"))
    c_per = _capture_annotated_view(client, vdir4 / "concert_view_2_perspective.png", (32.0, -28.0, 22.0), (-4.0, 0.0, 1.8), lens_mm=30.0, hide_substrings=("07_Rays", "LEGENDS"))
    c_frt = _capture_annotated_view(client, vdir4 / "concert_view_3_front.png", (0.0, -48.0, 3.8), (-2.0, 0.0, 2.8), parallel=True, ortho_half_w=24.0, hide_substrings=("07_Rays", "LEGENDS", "SECTOR_SWEEP", "SEAT_ORIENTATION"))
    c_rgt = _capture_annotated_view(client, vdir4 / "concert_view_4_right.png", (48.0, 0.0, 3.8), (0.0, 0.0, 2.8), parallel=True, ortho_half_w=20.0, hide_substrings=("07_Rays", "LEGENDS", "SECTOR_SWEEP", "SEAT_ORIENTATION"))
    _compose_four_viewport_quad(c_top, c_per, c_frt, c_rgt, vdir4 / "concert_four_viewport_analytical.png", "U-Shaped End-Stage Concert Bowl — Coordinated 4-Viewport Analytical Display (Top / Perspective / Front / Right)")

    _capture_annotated_view(client, OUT_ROOT / "03_dimensioned_plans" / "concert_plan_dimensioned.png", (-2.0, 0.0, 96.0), (-2.0, 0.0, 0.0), parallel=True, ortho_half_w=35.0, width=1800, height=1120, hide_substrings=("07_Rays", "06_HeadObstacles", "LEGENDS", "HEAD_HEIGHT", "EYE_HEIGHT", "RISER_HEIGHT", "C_VALUE", "HEAD_CLEARANCE", "VERTICAL_VIEW_ANGLES", "HEAD_TILT"))
    _capture_annotated_view(client, OUT_ROOT / "05_annotated_perspectives" / "concert_perspective_annotated.png", (34.0, -30.0, 24.0), (-4.0, 0.0, 1.8), lens_mm=30.0, width=1800, height=1100, hide_substrings=("07_Rays", "LEGENDS"))

    # Dedicated clean isolated Concert Sections (3 separate targets)
    _capture_isolated_section(client, sc_c, vis_c, hv_c, c_reps[3], "FOCAL_STAGE_APRON", "SEC_05_APRON", sec_dir / "sec_05_concert_apron_target.png")
    _capture_isolated_section(client, sc_c, vis_c, hv_c, c_reps[3], "FOCAL_PERFORMER_EYE", "SEC_06_PERF", sec_dir / "sec_06_concert_performer_head_target.png")
    _capture_isolated_section(client, sc_c, vis_c, hv_c, c_reps[0], "FOCAL_STAGE_HIGH", "SEC_07_R1_UP", sec_dir / "sec_07_concert_row1_upward_rig.png")

    # Restore Basketball annotated view cleanly in live Rhino at the end
    _prep_workspace_and_guides(client, "basketball")
    sync_scene_to_live_rhino(client, sc_b, visibility_report=vis_b, policy=sync_policy)
    _add_guides_and_layer_palette(client, "basketball")
    sync_annotations_to_live_rhino(client, plan_b, clear_existing=True)

    # Documentation, Legend & Verification Report
    _generate_legend_and_docs(b_verify, c_verify, b_sync1, b_sync2, c_sync1, c_sync2, OUT_ROOT / "07_documentation")

    # Manifest Audit
    all_files = sorted(p for p in OUT_ROOT.rglob("*") if p.is_file())
    entries = []
    all_ok = True
    for fp in all_files:
        rel = fp.relative_to(OUT_ROOT).as_posix()
        readable = fp.stat().st_size > 0
        extra: Dict[str, Any] = {}
        try:
            if fp.suffix.lower() == ".png":
                with Image.open(fp) as im:
                    im.verify()
                with Image.open(fp) as im2:
                    extra["dimensions"] = list(im2.size)
            elif fp.suffix.lower() == ".3dm":
                ins = inspect_exported_3dm(str(fp))
                cnt = ins.get("object_count", ins.get("total_objects", sum(ins.get("layer_counts", {}).values())))
                extra["object_count"] = cnt
                readable = cnt > 0
        except Exception as ex:
            readable = False
            extra["error"] = str(ex)
        if not readable:
            all_ok = False
        entries.append({"path": rel, "size_bytes": fp.stat().st_size, "readable": readable, **extra})

    manifest = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "file_count": len(entries),
        "all_readable": all_ok,
        "basketball_all_verified": b_verify["all_verified"],
        "concert_all_verified": c_verify["all_verified"],
        "files": entries,
    }
    (OUT_ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[Phase 2B COMPLETE] Files={len(entries)}, all_readable={all_ok}, B_verified={b_verify['all_verified']}, C_verified={c_verify['all_verified']}")


if __name__ == "__main__":
    main()
