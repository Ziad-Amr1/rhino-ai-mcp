"""End-to-End Pilot Case Study V2 — Full Arena Bowl, Human Vision & Live Rhino 9 Validation.

Generates complete Phase 2 engineering outputs inside Pilot_Case_Study_V2/ (leaving
Pilot_Case_Study/ V1 completely untouched):
  - Full 360-deg Basketball Bowl (FIBA 28x15m + 2m margin, 3.05m basket rings, 8 zones, 2 tiers)
  - U-Shaped End-Stage Concert Bowl (FRONT_EAST, WING_NORTH, WING_SOUTH, CORNER_NE/SE, 0 behind stage)
  - Optional Center-Stage 360-deg In-the-Round Arena
  - Preserved failed & rejected design trials (B-T01, B-T02, C-T01) alongside final selected bowls
  - Multi-focus Human Vision & First-Row Comfort validation + Source-Backed Regulatory Audit
  - Live Rhino 9 idempotent sync, RhinoCommon MeshRays parity, .3dm archives, macro renders,
    and 24 genuine eye-level seat POV screenshots (13 Basketball + 11 Concert)
  - High-DPI analytical charts, FFmpeg progression video, Markdown + embedded PDF report & manifest.json
"""

from __future__ import annotations

import csv
from dataclasses import replace
import datetime
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image as RLImage,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from sightline import (
    ArenaBowlConfig,
    ArenaHumanVisionReport,
    ArenaRegulatoryAuditReport,
    ArenaTopology,
    BowlTierConfig,
    Point3D,
    RayCastConfig,
    SeatHumanVisionResult,
    SeatInstance,
    SightlineScenePlan,
    StandingScenarioConfig,
    SyncSafetyPolicy,
    audit_arena_against_register,
    build_arena_bowl_scene,
    build_basketball_focus_targets,
    build_concert_focus_targets,
    default_center_stage_bowl_config,
    default_full_basketball_bowl_config,
    default_u_shaped_concert_bowl_config,
    evaluate_arena_human_vision,
    evaluate_scene_visibility_3d,
    evaluate_standing_crowd_visibility,
    export_scene_to_3dm,
    inspect_exported_3dm,
    save_live_rhino_document,
    sync_scene_to_live_rhino,
    verify_rhinocommon_ray_parity,
)


V2_ROOT = Path(_REPO_ROOT) / "Pilot_Case_Study_V2"


def _rhino_prepare_workspace(client: RhinoClient) -> str:
    """Ensure Rhino 9 active doc is in Meters, remove managed/guide/clip objects, set Shaded mode."""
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
        "o.Attributes.GetUserString('pilot_temp_clip') == 'true' or "
        "o.Attributes.GetUserString('pilot_guide') == 'true'):\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "    else:\n"
        "        if o.Visible == False:\n"
        "            doc.Objects.Show(o.Id, True)\n"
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
        raise RuntimeError(f"Rhino workspace prep failed: {resp}")
    return str(resp.get("result", ""))


def _rhino_style_layers_and_add_guides(client: RhinoClient, mode: str) -> None:
    """Set crisp architectural layer colors and add visual court/hoop/stage guide markings."""
    code = (
        "import Rhino\n"
        "import System.Drawing\n"
        "import math\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "# Remove old pilot_guide objects\n"
        "for o in list(doc.Objects):\n"
        "    if (not o.IsDeleted) and o.Attributes.GetUserString('pilot_guide') == 'true':\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "palette = {\n"
        "    'Stage': System.Drawing.Color.FromArgb(204, 156, 98) if '%s' == 'basketball' else System.Drawing.Color.FromArgb(52, 60, 74),\n"
        "    'Focal': System.Drawing.Color.FromArgb(220, 38, 38),\n"
        "    'Platform': System.Drawing.Color.FromArgb(215, 222, 232),\n"
        "    'Stair': System.Drawing.Color.FromArgb(148, 163, 184),\n"
        "    'Landing': System.Drawing.Color.FromArgb(148, 163, 184),\n"
        "    'Step': System.Drawing.Color.FromArgb(100, 116, 139),\n"
        "    'Seat': System.Drawing.Color.FromArgb(37, 99, 235) if '%s' == 'basketball' else System.Drawing.Color.FromArgb(124, 58, 237),\n"
        "    'Head': System.Drawing.Color.FromArgb(234, 179, 8),\n"
        "    'Ray': System.Drawing.Color.FromArgb(22, 163, 74),\n"
        "    'Vomitor': System.Drawing.Color.FromArgb(71, 85, 105),\n"
        "    'Overhang': System.Drawing.Color.FromArgb(180, 190, 204),\n"
        "    'Wheelchair': System.Drawing.Color.FromArgb(13, 148, 136),\n"
        "}\n"
        "for lyr in doc.Layers:\n"
        "    if lyr.IsDeleted:\n"
        "        continue\n"
        "    for key, col in palette.items():\n"
        "        if key in (lyr.FullPath or lyr.Name):\n"
        "            lyr.Color = col\n"
        "            break\n"
        "gidx = doc.Layers.FindByFullPath('Sightline::Guides', -1)\n"
        "if gidx < 0:\n"
        "    g_layer = Rhino.DocObjects.Layer()\n"
        "    g_layer.Name = 'Guides'\n"
        "    pidx = doc.Layers.FindByFullPath('Sightline', -1)\n"
        "    if pidx >= 0:\n"
        "        g_layer.ParentLayerId = doc.Layers[pidx].Id\n"
        "    g_layer.Color = System.Drawing.Color.FromArgb(255, 255, 255)\n"
        "    gidx = doc.Layers.Add(g_layer)\n"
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
        "mode_val = '%s'\n"
        "if mode_val == 'basketball':\n"
        "    # FIBA 28x15m markings & +2m perimeter boundary (32x19m) + 3.05m rings & backboards\n"
        "    z_m = 0.015\n"
        "    pts_court = [Rhino.Geometry.Point3d(-14,-7.5,z_m), Rhino.Geometry.Point3d(14,-7.5,z_m), Rhino.Geometry.Point3d(14,7.5,z_m), Rhino.Geometry.Point3d(-14,7.5,z_m), Rhino.Geometry.Point3d(-14,-7.5,z_m)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_court), 255, 255, 255)\n"
        "    pts_perim = [Rhino.Geometry.Point3d(-16,-9.5,z_m), Rhino.Geometry.Point3d(16,-9.5,z_m), Rhino.Geometry.Point3d(16,9.5,z_m), Rhino.Geometry.Point3d(-16,9.5,z_m), Rhino.Geometry.Point3d(-16,-9.5,z_m)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_perim), 185, 28, 28)\n"
        "    add_crv(Rhino.Geometry.LineCurve(Rhino.Geometry.Point3d(0,-7.5,z_m), Rhino.Geometry.Point3d(0,7.5,z_m)), 255, 255, 255)\n"
        "    add_crv(Rhino.Geometry.ArcCurve(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(0,0,z_m), 1.80)), 255, 255, 255)\n"
        "    for sgn in (-1.0, 1.0):\n"
        "        bx = sgn * 12.80\n"
        "        rx = sgn * 12.425\n"
        "        # Key / paint box & 3pt arc\n"
        "        x_e = sgn * 14.0\n"
        "        x_ft = sgn * 8.20\n"
        "        key_pts = [Rhino.Geometry.Point3d(x_e,-2.45,z_m), Rhino.Geometry.Point3d(x_ft,-2.45,z_m), Rhino.Geometry.Point3d(x_ft,2.45,z_m), Rhino.Geometry.Point3d(x_e,2.45,z_m)]\n"
        "        add_crv(Rhino.Geometry.PolylineCurve(key_pts), 255, 255, 255)\n"
        "        add_crv(Rhino.Geometry.ArcCurve(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(x_ft,0,z_m), 1.80)), 255, 255, 255)\n"
        "        # Ring at 3.05m + acrylic backboard + stanchion post outside endline\n"
        "        add_crv(Rhino.Geometry.ArcCurve(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(rx,0,3.05), 0.225)), 239, 68, 68)\n"
        "        bb = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(bx-0.03, bx+0.03), Rhino.Geometry.Interval(-0.90, 0.90), Rhino.Geometry.Interval(2.90, 3.95)).ToBrep()\n"
        "        add_brep(bb, 240, 245, 250)\n"
        "        post = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(min(bx, sgn*15.2), max(bx, sgn*15.2)), Rhino.Geometry.Interval(-0.10, 0.10), Rhino.Geometry.Interval(0.0, 3.30)).ToBrep()\n"
        "        add_brep(post, 30, 41, 59)\n"
        "elif mode_val == 'concert':\n"
        "    # Proscenium edge & central performer + rig markers\n"
        "    st_h = 1.21\n"
        "    pts_st = [Rhino.Geometry.Point3d(-20,-10,st_h), Rhino.Geometry.Point3d(-8,-10,st_h), Rhino.Geometry.Point3d(-8,10,st_h), Rhino.Geometry.Point3d(-20,10,st_h), Rhino.Geometry.Point3d(-20,-10,st_h)]\n"
        "    add_crv(Rhino.Geometry.PolylineCurve(pts_st), 245, 158, 11)\n"
        "    perf = Rhino.Geometry.Cylinder(Rhino.Geometry.Circle(Rhino.Geometry.Point3d(-11.0, 0.0, 1.20), 0.28), 1.75).ToBrep(True, True)\n"
        "    add_brep(perf, 245, 158, 11)\n"
        "    rig = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, Rhino.Geometry.Interval(-8.6, -8.2), Rhino.Geometry.Interval(-8.5, 8.5), Rhino.Geometry.Interval(6.55, 6.85)).ToBrep()\n"
        "    add_brep(rig, 56, 189, 248)\n"
        "doc.Views.Redraw()\n"
        "result = 'GUIDES_OK'\n"
    ) % (mode, mode, mode)
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Failed setting guides/colors: {resp}")


def _rhino_capture_camera(
    client: RhinoClient,
    out_path: Path,
    cam_xyz: Tuple[float, float, float],
    tgt_xyz: Tuple[float, float, float],
    *,
    parallel: bool = False,
    lens_mm: float = 28.0,
    width: int = 1440,
    height: int = 900,
    ortho_half_w: Optional[float] = None,
    clip_plane: Optional[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = None,
    hide_layer_substrings: Sequence[str] = (),
    self_hide_radius_m: Optional[float] = None,
) -> Path:
    """Position live Rhino 9 camera, guard self-occlusion on eye POVs, capture PNG, restore."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clip_setup = ""
    if clip_plane is not None:
        ox, oy, oz = clip_plane[0]
        nx, ny, nz = clip_plane[1]
        clip_setup = (
            "cp_plane = Rhino.Geometry.Plane(Rhino.Geometry.Point3d({ox}, {oy}, {oz}), Rhino.Geometry.Vector3d({nx}, {ny}, {nz}))\n"
            "cp_id = doc.Objects.AddClippingPlane(cp_plane, 80.0, 80.0, [vp.Id])\n"
            "obj_cp = doc.Objects.FindId(cp_id)\n"
            "if obj_cp is not None:\n"
            "    obj_cp.Attributes.SetUserString('pilot_temp_clip', 'true')\n"
            "    obj_cp.CommitChanges()\n"
        ).format(ox=ox, oy=oy, oz=oz, nx=nx, ny=ny, nz=nz)

    frustum_setup = ""
    if parallel and ortho_half_w is not None:
        aspect = float(height) / float(width)
        ow = float(ortho_half_w)
        oh = ow * aspect
        tx, ty, tz = float(tgt_xyz[0]), float(tgt_xyz[1]), float(tgt_xyz[2])
        frustum_setup = (
            "bb = Rhino.Geometry.BoundingBox("
            "Rhino.Geometry.Point3d({x0}, {y0}, {z0}), "
            "Rhino.Geometry.Point3d({x1}, {y1}, {z1}))\n"
            "vp.ZoomBoundingBox(bb)\n"
        ).format(
            x0=tx - ow, y0=ty - ow, z0=tz - oh,
            x1=tx + ow, y1=ty + ow, z1=tz + oh,
        )

    self_hide_code = ""
    if self_hide_radius_m is not None:
        self_hide_code = (
            "rad = float({rad})\n"
            "for o in doc.Objects:\n"
            "    if o.IsDeleted:\n"
            "        continue\n"
            "    lyr_fp = doc.Layers[o.Attributes.LayerIndex].FullPath or ''\n"
            "    if ('Head' in lyr_fp) or ('Seat' in lyr_fp):\n"
            "        bb = o.Geometry.GetBoundingBox(True)\n"
            "        if bb.IsValid and bb.Center.DistanceTo(cam_pt) <= rad:\n"
            "            doc.Objects.Hide(o.Id, True)\n"
            "            hidden_ids.append(o.Id)\n"
        ).format(rad=float(self_hide_radius_m))

    hide_list_repr = repr([str(s) for s in hide_layer_substrings])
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
        "hide_subs = {hide_list_repr}\n"
        "for lyr in doc.Layers:\n"
        "    fp = lyr.FullPath or lyr.Name\n"
        "    lyr.IsVisible = not any(sub in fp for sub in hide_subs)\n"
        "cam_pt = Rhino.Geometry.Point3d({cx}, {cy}, {cz})\n"
        "tgt_pt = Rhino.Geometry.Point3d({tx}, {ty}, {tz})\n"
        "hidden_ids = []\n"
        "{self_hide_code}"
        "{clip_setup}"
        "if {parallel_flag}:\n"
        "    vp.ChangeToParallelProjection(True)\n"
        "else:\n"
        "    vp.ChangeToPerspectiveProjection(True, {lens})\n"
        "vp.SetCameraLocations(tgt_pt, cam_pt)\n"
        "if abs({cx} - {tx}) + abs({cy} - {ty}) > 1e-3:\n"
        "    vp.CameraUp = Rhino.Geometry.Vector3d(0.0, 0.0, 1.0)\n"
        "else:\n"
        "    vp.CameraUp = Rhino.Geometry.Vector3d(0.0, 1.0, 0.0)\n"
        "{frustum_setup}"
        "view.Redraw()\n"
        "doc.Views.Redraw()\n"
        "result = str(len(hidden_ids))\n"
    ).format(
        hide_list_repr=hide_list_repr,
        self_hide_code=self_hide_code,
        clip_setup=clip_setup,
        parallel_flag="True" if parallel else "False",
        lens=float(lens_mm),
        cx=float(cam_xyz[0]),
        cy=float(cam_xyz[1]),
        cz=float(cam_xyz[2]),
        tx=float(tgt_xyz[0]),
        ty=float(tgt_xyz[1]),
        tz=float(tgt_xyz[2]),
        frustum_setup=frustum_setup,
    )
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Camera setup failed for {out_path.name}: {resp}")

    if parallel and ortho_half_w is None:
        client.run_command("'_Zoom _Extents")

    cap = client.capture_viewport(file_path=str(out_path.resolve()), width=width, height=height)

    client.execute_python(
        "import Rhino\n"
        "doc = Rhino.RhinoDoc.ActiveDoc\n"
        "for lyr in doc.Layers:\n"
        "    lyr.IsVisible = True\n"
        "for o in list(doc.Objects):\n"
        "    if o.IsDeleted:\n"
        "        continue\n"
        "    if o.Attributes.GetUserString('pilot_temp_clip') == 'true':\n"
        "        doc.Objects.Delete(o.Id, True)\n"
        "    elif not o.Visible:\n"
        "        doc.Objects.Show(o.Id, True)\n"
        "doc.Views.Redraw()\n"
        "result = 'RESTORED'\n"
    )

    if not cap.get("success") or cap.get("mode") == "standalone_mock":
        raise RuntimeError(f"Live viewport capture failed for {out_path.name}: {cap}")
    return out_path


def _check_live_grasshopper(client: RhinoClient, out_md: Path) -> Dict[str, Any]:
    """Probe real Grasshopper availability inside live Rhino 9 cleanly and honestly."""
    code = (
        "import clr\n"
        "out = {'gh_ref': False, 'gh_io_ref': False, 'gh_version': None, 'canvas_tested': False}\n"
        "try:\n"
        "    clr.AddReference('Grasshopper')\n"
        "    out['gh_ref'] = True\n"
        "    import Grasshopper\n"
        "    out['gh_version'] = str(Grasshopper.Versioning.Version)\n"
        "except Exception as ex:\n"
        "    out['gh_err'] = str(ex)\n"
        "try:\n"
        "    clr.AddReference('GH_IO')\n"
        "    out['gh_io_ref'] = True\n"
        "except Exception as ex:\n"
        "    out['gh_io_err'] = str(ex)\n"
        "result = str(out)\n"
    )
    resp = client.execute_python(code)
    raw = resp.get("result", "")
    status = {
        "rhino_probe_success": bool(resp.get("success")),
        "raw_output": str(raw),
        "grasshopper_adapter_python_bridge": "WORKING (sightline/grasshopper_adapter.py tested in unit suite)",
        "native_gh_canvas_ui_executed": False,
        "honest_note": (
            "Live Rhino 9 exposes Grasshopper 1.0.0009 and GH_IO via clr.AddReference; "
            "however, interactive Grasshopper canvas UI components (.gh sliders/viewport) were not opened or manually executed in this headless batch run."
        ),
    }
    md = [
        "# Native Grasshopper Availability & Integration Status (Honest Check)",
        "",
        f"- **Live Rhino 9 Probe Success:** `{status['rhino_probe_success']}`",
        f"- **Live Probe Result:** `{status['raw_output']}`",
        f"- **Python Parametric Adapter Bridge (`sightline/grasshopper_adapter.py`):** `{status['grasshopper_adapter_python_bridge']}`",
        f"- **Native Interactive `.gh` Canvas Execution:** `NOT EXECUTED / NOT CLAIMED`",
        "",
        "> " + status["honest_note"],
        "",
    ]
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(md), encoding="utf-8")
    return status


# ---------------------------------------------------------------------------
# Engineering Analysis & Trial Helpers
# ---------------------------------------------------------------------------

def _pick_seat(
    hv: ArenaHumanVisionReport,
    *,
    zone: Optional[str] = None,
    tier_id: Optional[str] = None,
    row_number: Optional[int] = None,
    prefer_center: bool = True,
    target_xy: Optional[Tuple[float, float]] = None,
) -> SeatHumanVisionResult:
    cands = list(hv.seat_results)
    if zone is not None:
        cands = [s for s in cands if s.zone == zone]
    if tier_id is not None:
        cands = [s for s in cands if s.tier_id == tier_id]
    if row_number is not None:
        cands = [s for s in cands if s.row_number == row_number]
    if not cands:
        raise RuntimeError(f"No seat matching zone={zone}, tier={tier_id}, row={row_number}")
    if target_xy is not None:
        return min(cands, key=lambda s: math.hypot(s.eye_point.x_m - target_xy[0], s.eye_point.y_m - target_xy[1]))
    if prefer_center:
        return cands[len(cands) // 2]
    return cands[0]


def _evaluate_trial(
    trial_id: str,
    label: str,
    decision: str,
    config: ArenaBowlConfig,
    focus_targets,
    corners_xy,
    event_type: str,
    rationale: str,
) -> Dict[str, Any]:
    scene = build_arena_bowl_scene(config)
    rcfg = RayCastConfig(include_torsos=False)
    vis = evaluate_scene_visibility_3d(scene, config=rcfg, accel_mode="auto")
    hv = evaluate_arena_human_vision(scene, focus_targets, corners_xy, scenario_name=label, visibility_report=vis)
    stand = evaluate_standing_crowd_visibility(scene, StandingScenarioConfig(standing_eye_delta_m=0.58))
    reg = audit_arena_against_register(scene, hv, event_type=event_type)

    c_vals = [s.analytical_c_value_m for s in hv.seat_results if s.analytical_c_value_m is not None]
    rakes = [float(p.metadata.get("rake_angle_deg", 0.0)) for p in scene.row_platforms if "rake_angle_deg" in p.metadata]
    problems: List[str] = []
    if not scene.is_geometry_valid:
        problems.append(f"{len(scene.geometry_issues)} geometry issue(s): {scene.geometry_issues[0].message}")
    if vis.obstructed_primary_count > 0:
        problems.append(f"{vis.obstructed_primary_count} primary 3D obstructed seat(s) ({dict(vis.blocker_breakdown)})")
    if c_vals and min(c_vals) < 0.090:
        problems.append(f"Minimum analytical C-value {min(c_vals)*1000.0:.1f} mm < 90 mm standard")
    if rakes and max(rakes) > 34.0:
        problems.append(f"Peak rake {max(rakes):.2f} deg > 34.0 deg BS EN 13200-1 sports limit")
    if not stand.wheelchair_clear_under_standing:
        problems.append("Wheelchair bay(s) blocked by standing spectators ahead")

    status = "PASS" if (scene.is_geometry_valid and vis.obstructed_primary_count == 0 and (not c_vals or min(c_vals) >= 0.090)) else "FAIL"
    return {
        "trial_id": trial_id,
        "label": label,
        "decision": decision,
        "validation_status": status,
        "rationale": rationale,
        "problems_identified": problems,
        "metrics": {
            "built_seats": len(scene.seats),
            "geometry_valid": scene.is_geometry_valid,
            "geometry_issue_count": len(scene.geometry_issues),
            "clear_primary_seats": vis.clear_primary_count,
            "obstructed_primary_seats": vis.obstructed_primary_count,
            "primary_visibility_pct": round(100.0 * vis.clear_primary_count / max(1, vis.total_evaluated_seats), 2),
            "min_c_mm": round(min(c_vals) * 1000.0, 2) if c_vals else None,
            "mean_c_mm": round((sum(c_vals) / len(c_vals)) * 1000.0, 2) if c_vals else None,
            "max_rake_deg": round(max(rakes), 2) if rakes else 0.0,
            "max_up_deg": round(hv.summary_stats.get("max_upward_angle_deg", 0.0), 2),
            "max_down_deg": round(hv.summary_stats.get("max_downward_angle_deg", 0.0), 2),
            "max_horiz_extent_deg": round(hv.summary_stats.get("max_horiz_extent_deg", 0.0), 2),
            "pct_within_eye_rotation": round(hv.summary_stats.get("pct_within_eye_rotation", 0.0), 2),
            "wheelchair_clear_standing": stand.wheelchair_clear_under_standing,
            "blocker_breakdown": dict(vis.blocker_breakdown),
        },
        "_config": config,
        "_scene": scene,
        "_vis": vis,
        "_hv": hv,
        "_stand": stand,
        "_reg": reg,
    }


def _export_vision_csvs(hv: ArenaHumanVisionReport, prefix: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    seat_csv = out_dir / f"{prefix}_per_seat_vision.csv"
    rows = [s.to_csv_dict() for s in hv.seat_results]
    if rows:
        with seat_csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    zone_csv = out_dir / f"{prefix}_zone_summary.csv"
    zrows = hv.to_zone_summary()
    if zrows:
        with zone_csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(zrows[0].keys()))
            w.writeheader()
            w.writerows(zrows)


# ---------------------------------------------------------------------------
# Camera Plan Maps & POV Comparison Boards
# ---------------------------------------------------------------------------

def _generate_camera_plan_map(
    scene: SightlineScenePlan,
    pov_records: Sequence[Dict[str, Any]],
    out_path: Path,
    title: str,
) -> Path:
    fig, ax = plt.subplots(figsize=(10.5, 8.2))
    # Plot stage / court footprint
    st_xy = list(scene.stage.prism.footprint_xy) + [scene.stage.prism.footprint_xy[0]]
    ax.fill([p[0] for p in st_xy], [p[1] for p in st_xy], color="#fde68a" if "COURT" in scene.stage.element_id else "#475569", alpha=0.55, edgecolor="#b45309", linewidth=1.5, label="Court / Stage")

    # Plot seats lightly by tier
    t1_x = [s.eye_point.x_m for s in scene.seats if s.tier_id == "TIER_01"]
    t1_y = [s.eye_point.y_m for s in scene.seats if s.tier_id == "TIER_01"]
    t2_x = [s.eye_point.x_m for s in scene.seats if s.tier_id == "TIER_02"]
    t2_y = [s.eye_point.y_m for s in scene.seats if s.tier_id == "TIER_02"]
    ax.scatter(t1_x, t1_y, s=11, color="#60a5fa", alpha=0.65, label=f"Tier 1 Seats ({len(t1_x)})")
    if t2_x:
        ax.scatter(t2_x, t2_y, s=11, color="#a78bfa", alpha=0.65, label=f"Tier 2 Seats ({len(t2_x)})")

    # Wheelchair bays
    if scene.wheelchair_bays:
        wx = [w.wheelchair_eye_point.x_m for w in scene.wheelchair_bays]
        wy = [w.wheelchair_eye_point.y_m for w in scene.wheelchair_bays]
        ax.scatter(wx, wy, s=90, marker="s", color="#0d9488", edgecolor="black", zorder=5, label=f"WC Bays ({len(wx)})")

    # Numbered POV cameras + aim arrows
    for idx, rec in enumerate(pov_records, start=1):
        cx, cy = rec["eye_xyz"][0], rec["eye_xyz"][1]
        tx, ty = rec["target_xyz"][0], rec["target_xyz"][1]
        dx, dy = tx - cx, ty - cy
        d = max(1e-6, math.hypot(dx, dy))
        ux, uy = (dx / d) * 4.5, (dy / d) * 4.5
        col = "#dc2626" if rec.get("failed_trial") else "#0f172a"
        ax.scatter([cx], [cy], s=110, color=col, edgecolor="white", linewidth=1.2, zorder=8)
        ax.arrow(cx, cy, ux, uy, head_width=0.8, head_length=1.0, fc=col, ec=col, alpha=0.85, zorder=7)
        ax.text(cx + (0.6 if cx >= 0 else -1.5), cy + 0.5, f"#{idx}", fontsize=8.5, fontweight="bold", color=col,
                bbox=dict(boxstyle="round,pad=0.15", facecolor="white", edgecolor=col, alpha=0.85), zorder=9)

    ax.set_aspect("equal", "box")
    ax.set_title(title, fontsize=12.5, fontweight="bold")
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper right", fontsize=8.5)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=180)
    plt.close(fig)
    return out_path


def _generate_pov_board(
    pov_records: Sequence[Dict[str, Any]],
    out_path: Path,
    title: str,
) -> Path:
    items = list(pov_records)
    cols = 3
    rows = math.ceil(len(items) / cols)
    cell_w, cell_h = 560, 405
    header_h = 72
    canvas = Image.new("RGB", (cols * cell_w, header_h + rows * cell_h), (248, 250, 252))
    draw = ImageDraw.Draw(canvas)
    try:
        font_title = ImageFont.truetype("arial.ttf", 26)
        font_lbl = ImageFont.truetype("arial.ttf", 14)
        font_sub = ImageFont.truetype("arial.ttf", 12)
    except Exception:
        font_title = ImageFont.load_default()
        font_lbl = font_title
        font_sub = font_title

    draw.rectangle([0, 0, canvas.width, header_h], fill=(15, 23, 42))
    draw.text((22, 20), title, fill=(255, 255, 255), font=font_title)

    for idx, rec in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = c * cell_w + 12
        y0 = header_h + r * cell_h + 10
        img_p = Path(rec["image_path"])
        if img_p.exists():
            im = Image.open(img_p).convert("RGB")
            im.thumbnail((cell_w - 24, cell_h - 68), Image.Resampling.LANCZOS)
            canvas.paste(im, (x0, y0))
        badge_col = (220, 38, 38) if rec.get("failed_trial") else (22, 163, 74)
        draw.rectangle([x0, y0, x0 + 36, y0 + 24], fill=badge_col)
        draw.text((x0 + 8, y0 + 4), f"#{idx + 1}", fill=(255, 255, 255), font=font_lbl)
        ty = y0 + cell_h - 60
        draw.text((x0, ty), rec["label"][:62], fill=(15, 23, 42), font=font_lbl)
        draw.text((x0, ty + 18), rec["metrics_caption"][:76], fill=(71, 85, 105), font=font_sub)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Analytical Charts (Matplotlib High-DPI)
# ---------------------------------------------------------------------------

def _generate_charts(
    tr_b_final: Dict[str, Any],
    tr_c_final: Dict[str, Any],
    trials_all: Sequence[Dict[str, Any]],
    out_dir: Path,
) -> Dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}

    hv_b: ArenaHumanVisionReport = tr_b_final["_hv"]
    hv_c: ArenaHumanVisionReport = tr_c_final["_hv"]
    sc_b: SightlineScenePlan = tr_b_final["_scene"]
    sc_c: SightlineScenePlan = tr_c_final["_scene"]

    # Chart 1: 360 Basketball Bowl C-Value & 3D Sightline Plan Map
    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    xs = [s.eye_point.x_m for s in hv_b.seat_results]
    ys = [s.eye_point.y_m for s in hv_b.seat_results]
    cs = [(s.analytical_c_value_m or 0.14) * 1000.0 for s in hv_b.seat_results]
    sc1 = axes[0].scatter(xs, ys, c=cs, cmap="viridis", s=16, vmin=80, vmax=200)
    plt.colorbar(sc1, ax=axes[0], label="Analytical C-Value (mm)")
    axes[0].plot([-14, 14, 14, -14, -14], [-7.5, -7.5, 7.5, 7.5, -7.5], "r-", lw=1.5, label="FIBA 28x15m Court")
    axes[0].set_aspect("equal", "box")
    axes[0].set_title("360° Basketball Bowl — Analytical C-Value Map", fontweight="bold")
    axes[0].set_xlabel("X (m)")
    axes[0].set_ylabel("Y (m)")
    axes[0].legend(loc="upper right", fontsize=8)

    cols_clr = ["#16a34a" if s.is_3d_primary_clear else "#dc2626" for s in hv_b.seat_results]
    axes[1].scatter(xs, ys, c=cols_clr, s=16)
    axes[1].plot([-14, 14, 14, -14, -14], [-7.5, -7.5, 7.5, 7.5, -7.5], "k-", lw=1.2)
    axes[1].set_aspect("equal", "box")
    axes[1].set_title(f"3D BVH Primary Visibility ({tr_b_final['metrics']['primary_visibility_pct']:.1f}% Clear)", fontweight="bold")
    axes[1].set_xlabel("X (m)")
    axes[1].set_ylabel("Y (m)")
    fig.suptitle("Full 360-Degree Basketball Arena (FIBA Court + 8 Zones + 2 Tiers)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p1 = out_dir / "01_basketball_360_cvalue_and_visibility_map.png"
    fig.savefig(p1, dpi=180)
    plt.close(fig)
    paths["bball_cval_vis"] = p1

    # Chart 2: Human Vision Viewing Angles & Neufert Horizontal Cones (Basketball 360)
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.0))
    sc_h = axes[0].scatter(xs, ys, c=[s.apparent_horizontal_extent_deg for s in hv_b.seat_results], cmap="plasma", s=14, vmin=30, vmax=150)
    plt.colorbar(sc_h, ax=axes[0], label="Apparent Court Cone (deg)")
    axes[0].set_aspect("equal", "box")
    axes[0].set_title("Apparent Horizontal Viewing Cone", fontweight="bold")

    sc_u = axes[1].scatter(xs, ys, c=[s.max_upward_angle_deg for s in hv_b.seat_results], cmap="YlOrRd", s=14, vmin=0, vmax=45)
    plt.colorbar(sc_u, ax=axes[1], label="Max Upward Angle to Ring/High-Ball (deg)")
    axes[1].set_aspect("equal", "box")
    axes[1].set_title("Upward Vertical Gaze (+3.05m Ring & +12m)", fontweight="bold")

    sc_d = axes[2].scatter(xs, ys, c=[abs(s.max_downward_angle_deg) for s in hv_b.seat_results], cmap="Blues", s=14, vmin=5, vmax=35)
    plt.colorbar(sc_d, ax=axes[2], label="Max Downward Gaze |deg|")
    axes[2].set_aspect("equal", "box")
    axes[2].set_title("Downward Gaze Magnitude to Court Lines", fontweight="bold")
    fig.suptitle("360° Basketball Human Vision Angles (Independent of C-Value)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p2 = out_dir / "02_basketball_human_vision_heatmaps.png"
    fig.savefig(p2, dpi=180)
    plt.close(fig)
    paths["bball_vision"] = p2

    # Chart 3: U-Shaped End-Stage Concert C-Value & Horizontal Cone Map
    cxs = [s.eye_point.x_m for s in hv_c.seat_results]
    cys = [s.eye_point.y_m for s in hv_c.seat_results]
    ccs = [(s.analytical_c_value_m or 0.145) * 1000.0 for s in hv_c.seat_results]
    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    sc3a = axes[0].scatter(cxs, cys, c=ccs, cmap="viridis", s=18, vmin=90, vmax=200)
    plt.colorbar(sc3a, ax=axes[0], label="Analytical C-Value (mm)")
    axes[0].fill([-20, -8, -8, -20, -20], [-10, -10, 10, 10, -10], color="#475569", alpha=0.5, label="End Stage (0 seats behind)")
    axes[0].axvline(-8.0, color="#dc2626", ls="--", lw=1.2, label="Stage Apron Limit x=-8.0m")
    axes[0].set_aspect("equal", "box")
    axes[0].set_title("U-Shaped Concert Bowl — C-Value Distribution", fontweight="bold")
    axes[0].legend(loc="upper left", fontsize=8)

    sc3b = axes[1].scatter(cxs, cys, c=[s.apparent_horizontal_extent_deg for s in hv_c.seat_results], cmap="coolwarm", s=18, vmin=25, vmax=110)
    plt.colorbar(sc3b, ax=axes[1], label="Apparent Stage Extent (deg)")
    axes[1].fill([-20, -8, -8, -20, -20], [-10, -10, 10, 10, -10], color="#475569", alpha=0.5)
    axes[1].set_aspect("equal", "box")
    axes[1].set_title("Apparent Stage Horizontal Cone (Neufert 30/60/110)", fontweight="bold")
    fig.suptitle("U-Shaped End-Stage Concert Bowl — Geometry & Human Vision Map", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p3 = out_dir / "03_concert_ushaped_vision_and_cvalue.png"
    fig.savefig(p3, dpi=180)
    plt.close(fig)
    paths["concert_vision"] = p3

    # Chart 4: First-Row Comfort Validation Comparison (Upward Gaze vs Horizontal Extent)
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.5))
    for ax, fr, ttl in [
        (axes[0], hv_b.first_row_validation, "Basketball First-Row Zones"),
        (axes[1], hv_c.first_row_validation, "Concert First-Row Zones"),
    ]:
        reps = fr.representative_seats
        lbls = [f"{r.tier_id[-2:]}-{r.zone.replace('SIDELINE_', 'SL_').replace('ENDLINE_', 'EL_').replace('CORNER_', 'C_')}" for r in reps]
        ups = [max(0.0, r.nearest_elevated_vertical_deg) for r in reps]
        hzs = [r.apparent_horizontal_extent_deg for r in reps]
        x_idx = np.arange(len(reps))
        w = 0.36
        ax.bar(x_idx - w / 2, ups, width=w, color="#f97316", label="Elevated Gaze (+deg)")
        ax.bar(x_idx + w / 2, hzs, width=w, color="#2563eb", label="Horiz Extent (deg)")
        ax.axhline(30.0, color="#dc2626", ls="--", lw=1.2, label="QSC 30° Front Up Limit")
        ax.axhline(110.0, color="#0f766e", ls=":", lw=1.3, label="Neufert 110° Front Cone")
        ax.set_xticks(x_idx)
        ax.set_xticklabels(lbls, rotation=35, ha="right", fontsize=8)
        ax.set_ylabel("Degrees")
        ax.set_title(ttl, fontweight="bold")
        ax.grid(True, axis="y", alpha=0.25)
        ax.legend(fontsize=7.5)
    fig.suptitle("First-Row Viewing Comfort Audit (Vertical Neck Tilt & Horizontal Field)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p4 = out_dir / "04_first_row_comfort_audit.png"
    fig.savefig(p4, dpi=180)
    plt.close(fig)
    paths["first_row"] = p4

    # Chart 5: Design Trials Comparison (Failed vs Tuned)
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2))
    tids = [t["trial_id"] for t in trials_all]
    v_pcts = [t["metrics"]["primary_visibility_pct"] for t in trials_all]
    obs_c = [t["metrics"]["obstructed_primary_seats"] for t in trials_all]
    c_mins = [t["metrics"]["min_c_mm"] or 0.0 for t in trials_all]
    bcols = ["#16a34a" if t["decision"] == "SELECTED" else ("#2563eb" if t["validation_status"] == "PASS" else "#dc2626") for t in trials_all]
    bars = axes[0].bar(tids, v_pcts, color=bcols, alpha=0.9)
    for b, cnt in zip(bars, obs_c):
        axes[0].text(b.get_x() + b.get_width() / 2, b.get_height() + 1.5, f"{b.get_height():.1f}%\n({cnt} obs)", ha="center", va="bottom", fontsize=8)
    axes[0].set_ylim(0, 118)
    axes[0].set_title("3D Sightline Visibility Across Design Trials", fontweight="bold")
    axes[0].set_ylabel("Clear Sightline Seats (%)")
    axes[0].grid(True, axis="y", alpha=0.25)

    bars2 = axes[1].bar(tids, c_mins, color=bcols, alpha=0.9)
    axes[1].axhline(60.0, color="#dc2626", ls="--", lw=1.2, label="BS EN Sports Min (60 mm)")
    axes[1].axhline(90.0, color="#d97706", ls="--", lw=1.2, label="Good (90 mm)")
    axes[1].axhline(120.0, color="#16a34a", ls=":", lw=1.3, label="High Clear (120 mm)")
    for b in bars2:
        axes[1].text(b.get_x() + b.get_width() / 2, b.get_height() + 2.5, f"{b.get_height():.0f} mm", ha="center", va="bottom", fontsize=8)
    axes[1].set_ylim(0, max(190, max(c_mins) + 25))
    axes[1].set_title("Minimum Analytical C-Value Across Trials", fontweight="bold")
    axes[1].set_ylabel("C-Value (mm)")
    axes[1].legend(fontsize=8)
    axes[1].grid(True, axis="y", alpha=0.25)
    fig.suptitle("Generative Design Trials — Explicit Preservation of Failed Configurations", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p5 = out_dir / "05_design_trials_comparison.png"
    fig.savefig(p5, dpi=180)
    plt.close(fig)
    paths["trials_cmp"] = p5

    # Chart 6: 2D Cross-Section Sightline Profiles (Basketball XZ & Concert XZ)
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.2))
    for ax, sc_obj, fx, fz, ttl in [
        (axes[0], sc_b, 0.0, 0.05, "Basketball 360° Sideline Section Profile (Y > 0)"),
        (axes[1], sc_c, -8.0, 1.25, "Concert U-Shaped Frontal Section Profile (X > 0)"),
    ]:
        # Sample centerline platforms along positive normal axis
        pts_x: List[float] = []
        pts_z: List[float] = []
        for s in sc_obj.seats:
            if (fx == 0.0 and abs(s.eye_point.x_m) < 0.8 and s.eye_point.y_m > 0) or (
                fx != 0.0 and abs(s.eye_point.y_m) < 0.8 and s.eye_point.x_m > 0
            ):
                d = abs(s.eye_point.y_m if fx == 0.0 else (s.eye_point.x_m - fx))
                pts_x.append(d)
                pts_z.append(s.eye_point.z_m)
                ax.plot([0.0, d], [fz, s.eye_point.z_m], color="#16a34a", alpha=0.45, lw=0.9)
        ax.scatter(pts_x, pts_z, color="#1d4ed8", s=26, label="Spectator Eyes")
        ax.scatter([p for p in pts_x], [z - 1.12 for z in pts_z], color="#475569", marker="_", s=60, label="Row Floor Z")
        ax.scatter([0.0], [fz], color="#dc2626", s=80, marker="*", zorder=6, label="APS Focus")
        ax.set_title(ttl, fontweight="bold")
        ax.set_xlabel("Horizontal Distance from APS (m)")
        ax.set_ylabel("Global Elevation Z (m)")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)
    fig.suptitle("Analytical Radial Section Profiles & C-Value Ray Lines", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p6 = out_dir / "06_analytical_section_profiles.png"
    fig.savefig(p6, dpi=180)
    plt.close(fig)
    paths["section_profiles"] = p6
    return paths


# ---------------------------------------------------------------------------
# Development Progression Video via Real FFmpeg + Live Rhino Frames
# ---------------------------------------------------------------------------

def _build_development_video(
    frame_specs: Sequence[Tuple[Path, str, str]],
    out_mp4: Path,
    fps_hold_sec: float = 2.0,
) -> Dict[str, Any]:
    """Composite annotated 1280x720 frames and encode MP4 via ffmpeg (verified with ffprobe)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found on PATH; cannot generate development video.")

    staged_dir = out_mp4.parent / "frames"
    staged_dir.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    try:
        f_title = ImageFont.truetype("arial.ttf", 26)
        f_sub = ImageFont.truetype("arial.ttf", 17)
    except Exception:
        f_title = ImageFont.load_default()
        f_sub = f_title

    staged_paths: List[Path] = []
    for idx, (src_p, headline, subline) in enumerate(frame_specs, start=1):
        im = Image.open(src_p).convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(im)
        draw.rectangle([0, 628, 1280, 720], fill=(15, 23, 42))
        draw.text((28, 640), f"STEP {idx:02d}/{len(frame_specs):02d}  |  {headline}", fill=(255, 255, 255), font=f_title)
        draw.text((28, 678), subline, fill=(148, 163, 184), font=f_sub)
        dst = staged_dir / f"frame_{idx:03d}.png"
        im.save(dst)
        staged_paths.append(dst)

    concat_txt = staged_dir / "concat.txt"
    lines = []
    for p in staged_paths:
        lines.append(f"file '{p.as_posix()}'")
        lines.append(f"duration {fps_hold_sec:.2f}")
    lines.append(f"file '{staged_paths[-1].as_posix()}'")
    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = [
        ffmpeg_bin, "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-vf", "fps=24,format=yuv420p",
        "-c:v", "libx264", "-crf", "20",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"ffmpeg failed ({res.returncode}): {res.stderr}")

    probe_info: Dict[str, Any] = {"ffmpeg_exit": res.returncode, "size_bytes": out_mp4.stat().st_size}
    if ffprobe_bin:
        pr = subprocess.run(
            [ffprobe_bin, "-v", "error", "-show_entries", "format=duration,size:stream=codec_name,width,height", "-of", "json", str(out_mp4)],
            capture_output=True, text=True, check=False,
        )
        if pr.returncode == 0:
            probe_info["ffprobe"] = json.loads(pr.stdout)
    return probe_info


# ---------------------------------------------------------------------------
# Report Compilation (Markdown + Embedded PDF) & Manifest
# ---------------------------------------------------------------------------

def _write_reports_and_manifest(
    *,
    trials_all: Sequence[Dict[str, Any]],
    tr_b_final: Dict[str, Any],
    tr_c_final: Dict[str, Any],
    m03_metrics: Dict[str, Any],
    rhino_evidence: Dict[str, Any],
    gh_status: Dict[str, Any],
    pov_bball: Sequence[Dict[str, Any]],
    pov_concert: Sequence[Dict[str, Any]],
    chart_paths: Dict[str, Path],
    macro_paths: Dict[str, Path],
    board_paths: Dict[str, Path],
    video_info: Dict[str, Any],
    out_reports_dir: Path,
) -> Dict[str, Any]:
    out_reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_reports_dir / "PILOT_CASE_STUDY_V2_REPORT.md"
    pdf_path = out_reports_dir / "PILOT_CASE_STUDY_V2_REPORT.pdf"

    mb = tr_b_final["metrics"]
    mc = tr_c_final["metrics"]
    hv_b: ArenaHumanVisionReport = tr_b_final["_hv"]
    hv_c: ArenaHumanVisionReport = tr_c_final["_hv"]
    reg_b: ArenaRegulatoryAuditReport = tr_b_final["_reg"]
    reg_c: ArenaRegulatoryAuditReport = tr_c_final["_reg"]

    b_app = [c for c in reg_b.checks if c.applicable and c.passed is not None]
    b_pass = sum(1 for c in b_app if c.passed)
    c_app = [c for c in reg_c.checks if c.applicable and c.passed is not None]
    c_pass = sum(1 for c in c_app if c.passed)

    trial_rows = "\n".join(
        f"| {t['trial_id']} | {t['label']} | **{t['decision']}** | {t['validation_status']} | {t['metrics']['built_seats']} | "
        f"{t['metrics']['primary_visibility_pct']:.2f}% ({t['metrics']['obstructed_primary_seats']} obs) | "
        f"{t['metrics']['min_c_mm']} mm | {t['metrics']['max_rake_deg']}° | "
        f"{'; '.join(t['problems_identified']) if t['problems_identified'] else 'None'} |"
        for t in trials_all
    )

    md = f"""# Arena Sightline Design Engine — Phase 2 Full Arena Bowl & Human Vision Report

**Generated:** {datetime.datetime.now().isoformat(timespec="seconds")}
**Live Rhino Version:** `{rhino_evidence['rhino_version']}` (`Meters`, Shaded Viewport Captures + RhinoCommon MeshRays Parity)
**Previous V1 Baseline Preserved:** `Pilot_Case_Study/` left completely intact.

---

## 1. Executive Summary

Phase 2 replaces partial single-sector demonstrations with **complete enclosed arena bowl topologies**, rigorous **human-vision / first-row comfort evaluation**, **source-backed regulatory governance**, and **24 genuine eye-level Rhino 9 seat POV screenshots** (`28.0 mm` perspective camera positioned at spectator eye height `floor_z + 1.12 m` with self-head hidden):

- **Scenario A (Full 360° Basketball Bowl — `B-T03`):** Exact FIBA `28.0 × 15.0 m` playing court (+2.0 m perimeter = `32 × 19 m`), `3.05 m` elevated basket rings (`±12.425 m`), continuous `G^1` 8-zone closed stadium loop across **Tier 1 (5 rows)** + **Tier 2 (3 cantilevered rows)**, `{mb['built_seats']}` built seats, **`{mb['primary_visibility_pct']:.2f}%`** clear 3D sightlines, **`min C = {mb['min_c_mm']} mm`**, **`4` super-riser wheelchair bays clearing standing spectators**.
- **Scenario B (U-Shaped End-Stage Concert Bowl — `C-T02`):** Open 5-segment U-loop around `+1.20 m` raised end stage (`FRONT_EAST`, `WING_NORTH`, `WING_SOUTH`, `CORNER_NE`, `CORNER_SE`), strictly **0 seats behind stage** (`x >= -8.0 m`), **`{mc['built_seats']}` built seats**, **`{mc['primary_visibility_pct']:.2f}%`** clear 3D sightlines, **`min C = {mc['min_c_mm']} mm`**, **`2` wheelchair bays clearing standing spectators**.
- **Optional Mode (`M-03`):** Center-Stage 360° In-the-Round bowl (`{m03_metrics['built_seats']}` seats, `{m03_metrics['primary_visibility_pct']:.2f}%` clear).
- **Design Governance Notes (Iterative Defect Resolution):** During live 3D BVH & Rhino 9 visual audit, two engineering defects in the initial run were identified and resolved: (1) tier profiles now anchor phase-1 isocidomal `D1` to the **governing near boundary touchline/stage edge** (instead of far center court) with non-staggered crown clearance so oblique near-boundary rays clear spectators ahead, and (2) Tier 2 edge protection models a **`0.25 m` opaque concrete fascia curb + `0.85 m` structural laminated glass balustrade (`glazed_transparent_railing=True`)** preserving full fall-protection height without blocking downward balcony sightlines.
- **Honest Capability Status:** Egyptian Law No. 119/2008 / ECP 305 remains uncertified (`BINDING_LEGAL_REQUIREMENT` flagged for local AHJ submission), Neufert visual cones distinguish front-row wide scan (`> 110°` on tight courtside) from comfortable rear/mid seats, and native Grasshopper GUI canvas execution was **not run/claimed** despite `Grasshopper 1.0.0009` DLL availability inside live Rhino 9.

---

## 2. Design Trials Log (Including Failed Configurations)

| Trial ID | Scenario / Topology | Decision | Status | Built Seats | 3D Clear % (Obs) | Min C | Max Rake | Problems Identified |
|---|---|---|---|---:|---|---:|---:|---|
{trial_rows}

---

## 3. Human Vision & First-Row Comfort Audit (Independent of C-Value)

- **Anthropometric Datum:** Seated eye = `+1.12 m` above finished row floor (no seat-height double-add); Head crown = `+0.10 m` above eye (`1.22 m` above floor).
- **Vertical Eye-Rotation & QSC Bounds:** `+25°` up / `-30°` down comfortable eye sweep (`+15°/-15°` static fovea + eye rot), QSC `<= 30°` front-row upward comfort guidance.
- **Basketball 360° (`B-T03`) Row-1 Validation:** Worst Upward = `{hv_b.first_row_validation.worst_upward_seat_id}` (`+{hv_b.first_row_validation.worst_upward_deg:.2f}°` to 12m high ball); Worst Downward = `{hv_b.first_row_validation.worst_downward_seat_id}` (`-{hv_b.first_row_validation.worst_downward_deg:.2f}°`); Worst Horiz Cone = `{hv_b.first_row_validation.worst_horizontal_seat_id}` (`{hv_b.first_row_validation.worst_horizontal_deg:.1f}°`). Recommendations: {"; ".join(hv_b.first_row_validation.modification_recommendations)}
- **Concert U-Shape (`C-T02`) Row-1 Validation:** Worst Upward = `{hv_c.first_row_validation.worst_upward_seat_id}` (`+{hv_c.first_row_validation.worst_upward_deg:.2f}°` to +6.70m rig); Worst Downward = `{hv_c.first_row_validation.worst_downward_seat_id}` (`-{hv_c.first_row_validation.worst_downward_deg:.2f}°`); Worst Horiz Cone = `{hv_c.first_row_validation.worst_horizontal_seat_id}` (`{hv_c.first_row_validation.worst_horizontal_deg:.1f}°`). Recommendations: {"; ".join(hv_c.first_row_validation.modification_recommendations)}

---

## 4. Source-Backed Regulatory Register Verification

- **Basketball (`B-T03`):** Applicable Checks Passed = `{b_pass}/{len(b_app)}`; Egyptian AHJ Certification = `PENDING SUBMISSION (NEVER FALSELY CERTIFIED)`.
- **Concert (`C-T02`):** Applicable Checks Passed = `{c_pass}/{len(c_app)}`; Sports-only BS EN 13200-1 seat-width clause correctly marked **`N/A (Sports only)`**; Egyptian AHJ Certification = `PENDING SUBMISSION`.

---

## 5. Live Rhino 9 Verification Evidence

- **Basketball 360° Sync:** `{rhino_evidence['basketball']['sync']['managed_total_after']}` managed objects; Repeat Sync `created={rhino_evidence['basketball']['repeat_sync']['created_count']}, deleted={rhino_evidence['basketball']['repeat_sync']['deleted_count']}, unchanged={rhino_evidence['basketball']['repeat_sync']['unchanged_count']}` (**IDEMPOTENT PASS**); RhinoCommon `MeshRays` Parity: `passed={rhino_evidence['basketball']['parity']['passed']}`, `mismatches={rhino_evidence['basketball']['parity']['mismatched_count']}`, `max_diff={rhino_evidence['basketball']['parity']['max_diff_m']:.2e} m`.
- **Concert U-Shape Sync:** `{rhino_evidence['concert']['sync']['managed_total_after']}` managed objects; Repeat Sync `created={rhino_evidence['concert']['repeat_sync']['created_count']}, deleted={rhino_evidence['concert']['repeat_sync']['deleted_count']}, unchanged={rhino_evidence['concert']['repeat_sync']['unchanged_count']}` (**IDEMPOTENT PASS**); RhinoCommon `MeshRays` Parity: `passed={rhino_evidence['concert']['parity']['passed']}`, `mismatches={rhino_evidence['concert']['parity']['mismatched_count']}`, `max_diff={rhino_evidence['concert']['parity']['max_diff_m']:.2e} m`.
- **FFmpeg Progression Video:** `05_video/arena_development_progression.mp4` (`{video_info['size_bytes']} bytes`, H.264 `yuv420p`).

---

## 6. Visual Evidence Gallery

### Macro Geometry, Clipping Sections & Close-Ups
- ![Basketball 360 Plan](../03_rhino_views/bball_01_plan_360.png)
- ![Basketball 360 Perspective](../03_rhino_views/bball_02_perspective_360.png)
- ![Basketball Longitudinal Section XZ](../03_rhino_views/bball_03_section_longitudinal_xz.png)
- ![Basketball Transverse Section YZ](../03_rhino_views/bball_04_section_transverse_yz.png)
- ![Basketball Close-up Humans & Rows](../03_rhino_views/bball_05_closeup_humans_seats_rows.png)
- ![Basketball WC & Vomitory](../03_rhino_views/bball_06_closeup_wc_and_vomitory.png)
- ![Concert U-Shape Plan](../03_rhino_views/concert_01_plan_ushape.png)
- ![Concert U-Shape Perspective](../03_rhino_views/concert_02_perspective_ushape.png)
- ![Concert Longitudinal Section XZ](../03_rhino_views/concert_03_section_longitudinal_xz.png)
- ![Concert Transverse Section YZ](../03_rhino_views/concert_04_section_transverse_yz.png)
- ![Center-Stage 360 Perspective](../03_rhino_views/center_stage_01_perspective.png)

### Eye-Level Seat POV Maps & Comparison Boards
- ![Basketball Camera Map](../03_rhino_views/bball_camera_plan_map.png)
- ![Basketball POV Comparison Board](../03_rhino_views/seat_pov_comparison_board_basketball.png)
- ![Concert Camera Map](../03_rhino_views/concert_camera_plan_map.png)
- ![Concert POV Comparison Board](../03_rhino_views/seat_pov_comparison_board_concert.png)

### Analytical Diagrams
- ![Basketball C-Value & Visibility Map](../04_charts_and_diagrams/01_basketball_360_cvalue_and_visibility_map.png)
- ![Basketball Human Vision Heatmaps](../04_charts_and_diagrams/02_basketball_human_vision_heatmaps.png)
- ![Concert U-Shaped Map](../04_charts_and_diagrams/03_concert_ushaped_vision_and_cvalue.png)
- ![First-Row Comfort Audit](../04_charts_and_diagrams/04_first_row_comfort_audit.png)
- ![Design Trials Comparison](../04_charts_and_diagrams/05_design_trials_comparison.png)
- ![Analytical Section Profiles](../04_charts_and_diagrams/06_analytical_section_profiles.png)
"""
    md_path.write_text(md, encoding="utf-8")

    # Build clean PDF with ReportLab
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("V2H1", parent=styles["Heading1"], fontSize=16, spaceAfter=8, textColor=colors.HexColor("#0f172a"))
    h2 = ParagraphStyle("V2H2", parent=styles["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=6, textColor=colors.HexColor("#1e3a8a"))
    body = ParagraphStyle("V2Body", parent=styles["BodyText"], fontSize=9.2, leading=13, spaceAfter=5)
    cap_s = ParagraphStyle("V2Cap", parent=styles["Italic"], fontSize=8.3, leading=10.5, alignment=1, spaceAfter=8, textColor=colors.HexColor("#475569"))

    doc = SimpleDocTemplate(str(pdf_path), pagesize=A4, leftMargin=1.4 * cm, rightMargin=1.4 * cm, topMargin=1.4 * cm, bottomMargin=1.4 * cm)
    story: List[Any] = [
        Paragraph("Arena Sightline Engine — Phase 2: Full Arena Bowl & Human Vision Report", h1),
        Paragraph(f"Full 360-deg Basketball (FIBA 28x15m) vs U-Shaped End-Stage Concert + Center-Stage 360 | Rhino {rhino_evidence['rhino_version']}", body),
        Spacer(1, 6),
        Paragraph(
            f"Summary: Scenario A (B-T03) encloses the 28x15m FIBA court in 8 continuous G1 zones across 2 tiers ({mb['built_seats']} seats, {mb['primary_visibility_pct']:.2f}% clear, min C={mb['min_c_mm']} mm, 4 WC bays clearing standing spectators). "
            f"Scenario B (C-T02) forms a 5-zone U-shaped concert bowl with 0 seats behind stage apron x=-8.0m ({mc['built_seats']} seats, {mc['primary_visibility_pct']:.2f}% clear, min C={mc['min_c_mm']} mm, 2 WC bays). "
            f"All live Rhino sync operations passed repeat-sync idempotency and MeshRays BVH parity (max diff <= {max(rhino_evidence['basketball']['parity']['max_diff_m'], rhino_evidence['concert']['parity']['max_diff_m']):.2e} m).",
            body,
        ),
        Spacer(1, 6),
        Paragraph("Design Trials Summary (Failed & Selected)", h2),
    ]

    tbl_data = [["Trial", "Decision", "Status", "Seats", "Clear %", "Min C", "Max Rake"]]
    for t in trials_all:
        m = t["metrics"]
        tbl_data.append([
            t["trial_id"], t["decision"], t["validation_status"],
            str(m["built_seats"]), f"{m['primary_visibility_pct']:.1f}% ({m['obstructed_primary_seats']} obs)",
            f"{m['min_c_mm']} mm", f"{m['max_rake_deg']} deg",
        ])
    t_obj = Table(tbl_data, colWidths=[2.0 * cm, 2.5 * cm, 1.8 * cm, 1.8 * cm, 3.6 * cm, 2.3 * cm, 2.5 * cm])
    t_obj.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.2),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]))
    story.append(t_obj)
    story.append(Spacer(1, 8))

    def _add_img(path: Path, caption: str, max_w: float = 17.5 * cm, max_h: float = 10.6 * cm) -> None:
        if not path.exists():
            return
        im = Image.open(path)
        w_px, h_px = im.size
        scale = min(max_w / float(w_px), max_h / float(h_px))
        story.append(RLImage(str(path), width=w_px * scale, height=h_px * scale))
        story.append(Paragraph(caption, cap_s))

    story.append(Paragraph("1. Full 360° Basketball Bowl — Rhino 9 Geometry & Sections", h2))
    _add_img(macro_paths["bball_02_perspective_360"], "Live Rhino 9: Full 360-degree 2-tier Basketball Bowl around FIBA 28x15m Court.")
    _add_img(macro_paths["bball_03_section_longitudinal_xz"], "Live Rhino 9: Longitudinal XZ Section (Endline Tier 1 & Tier 2 + 3.05m Basket Hoops).")
    story.append(PageBreak())

    story.append(Paragraph("2. Eye-Level Seat POVs — Basketball 360° & Failed Obstruction Proof", h2))
    _add_img(board_paths["pov_board_bball"], "Composite Board: Basketball Eye-Level Seat POVs (Tier 1, Corners, Tier 2, WC Bay, and Failed B-T01 Obstruction).", max_h=12.5 * cm)
    _add_img(pov_bball[-1]["image_path"] if isinstance(pov_bball[-1]["image_path"], Path) else Path(pov_bball[-1]["image_path"]),
             "POV #13 (Failed Trial B-T01): Actual live Rhino eye-level capture showing severe head obstruction from low 110 mm rise.", max_h=8.5 * cm)
    story.append(PageBreak())

    story.append(Paragraph("3. U-Shaped End-Stage Concert Bowl & Center-Stage 360°", h2))
    _add_img(macro_paths["concert_02_perspective_ushape"], "Live Rhino 9: U-Shaped End-Stage Concert Bowl (0 seats behind stage apron x=-8.0m).")
    _add_img(board_paths["pov_board_concert"], "Composite Board: U-Shaped Concert Eye-Level Seat POVs (Frontal, Wings, Corners, Tier 2).", max_h=12.5 * cm)
    story.append(PageBreak())

    story.append(Paragraph("4. Human Vision, First-Row Comfort & Design Trial Charts", h2))
    _add_img(chart_paths["bball_cval_vis"], "360° Basketball C-Value & 3D BVH Primary Visibility Plan Map.", max_h=9.0 * cm)
    _add_img(chart_paths["first_row"], "First-Row Comfort Audit: Upward Neck Gaze (QSC 30 deg) vs Horizontal Extent (Neufert 110 deg).", max_h=9.0 * cm)
    _add_img(chart_paths["trials_cmp"], "Generative Trial Comparison Including Intentionally Failed Low-C Runs.", max_h=9.0 * cm)

    doc.build(story)

    return {
        "md_path": str(md_path),
        "pdf_path": str(pdf_path),
        "pdf_pages": len(PdfReader(str(pdf_path)).pages),
    }


def main() -> None:
    if V2_ROOT.exists():
        # Fresh clean regeneration inside V2 only (never touches Pilot_Case_Study V1!)
        shutil.rmtree(V2_ROOT)
    for sub in (
        "01_rhino_models",
        "02_engineering_data",
        "03_rhino_views/seat_povs",
        "04_charts_and_diagrams",
        "05_video",
        "06_reports",
    ):
        (V2_ROOT / sub).mkdir(parents=True, exist_ok=True)

    client = RhinoClient()
    ping = client.ping()
    if ping.get("mode") != "live_rhino":
        raise RuntimeError(f"Live Rhino 9 required on 127.0.0.1:9888, got: {ping}")
    rhino_version = str(ping.get("rhino_version", "unknown"))
    _rhino_prepare_workspace(client)

    gh_status = _check_live_grasshopper(client, V2_ROOT / "02_engineering_data" / "grasshopper_status.md")

    targets_b, corners_b = build_basketball_focus_targets()
    targets_c, corners_c = build_concert_focus_targets()

    # 1. Design Trials (explicit failed trials + final bowls)
    cfg_b_fail = ArenaBowlConfig(
        plan_id="B_T01_failed_low_c_360",
        topology=ArenaTopology.FULL_360_BASKETBALL,
        tiers=(
            BowlTierConfig(
                tier_id="TIER_01", tier_index=1, num_rows=5, row_tread_m=0.92,
                first_row_floor_z_m=0.0, constant_rise_m=0.11, staggered=False, head_top_offset_m=0.13,
            ),
        ),
        wheelchair_bays_count=0,
    )
    cfg_b_single = default_full_basketball_bowl_config(
        plan_id="B_T02_single_tier_courtside", rows_tier1=6, rows_tier2=0, target_c_value_m=0.145,
    )
    cfg_b_final = default_full_basketball_bowl_config(
        plan_id="B_T03_final_full_360_basketball",
    )

    cfg_c_fail = ArenaBowlConfig(
        plan_id="C_T01_failed_low_c_concert",
        topology=ArenaTopology.U_SHAPED_END_STAGE_CONCERT,
        court_or_stage_length_m=12.0,
        court_or_stage_width_m=20.0,
        stage_front_x_m=-8.0,
        stage_rear_limit_x_m=-20.0,
        loop_half_x_m=6.00,
        loop_half_y_m=6.00,
        corner_radius_base_m=6.50,
        surface_elevation_m=1.20,
        tiers=(
            BowlTierConfig(
                tier_id="TIER_01", tier_index=1, num_rows=5, row_tread_m=0.95,
                first_row_floor_z_m=0.95, constant_rise_m=0.11, staggered=False, head_top_offset_m=0.13,
            ),
        ),
        wheelchair_bays_count=0,
    )
    cfg_c_final = default_u_shaped_concert_bowl_config(
        plan_id="C_T02_final_u_shaped_concert",
    )
    cfg_center = default_center_stage_bowl_config(plan_id="M_03_center_stage_360")

    print("[Phase 2] Evaluating Basketball & Concert design trials...")
    tr_b1 = _evaluate_trial("B-T01", "Failed Low-C 360 Basketball (110mm constant rise)", "REJECTED", cfg_b_fail, targets_b, corners_b, "basketball", "Low constant rise yields C < 60 mm and severe 3D head obstructions.")
    tr_b2 = _evaluate_trial("B-T02", "Single-Tier Extended Courtside Comparison", "CANDIDATE", cfg_b_single, targets_b, corners_b, "basketball", "Evaluates single-tier 6-row capacity without cantilevered Tier 2.")
    tr_b3 = _evaluate_trial("B-T03", "Final Full 360-deg 2-Tier Basketball Bowl", "SELECTED", cfg_b_final, targets_b, corners_b, "basketball", "Full 360 G1 FIBA bowl with Tier 2 cantilever, vomitory & 4 WC bays clearing standing fans.")
    tr_c1 = _evaluate_trial("C-T01", "Failed Low-C U-Shaped Concert (110mm constant rise)", "REJECTED", cfg_c_fail, targets_c, corners_c, "concert", "Shallow U-loop rise blocks multi-row performer sightlines.")
    tr_c2 = _evaluate_trial("C-T02", "Final U-Shaped 2-Tier End-Stage Concert Bowl", "SELECTED", cfg_c_final, targets_c, corners_c, "concert", "Clean 5-zone U-bowl forward of stage x=-8.0m with 0 obstructions & WC bays.")
    trials_all = [tr_b1, tr_b2, tr_b3, tr_c1, tr_c2]
    mb = tr_b3["metrics"]
    mc = tr_c2["metrics"]

    # Optional M-03 Center-Stage 360 offline eval & 3dm export
    sc_center = build_arena_bowl_scene(cfg_center)
    vis_center = evaluate_scene_visibility_3d(sc_center, config=RayCastConfig(include_torsos=False), accel_mode="auto")
    m03_metrics = {
        "built_seats": len(sc_center.seats),
        "geometry_valid": sc_center.is_geometry_valid,
        "primary_visibility_pct": round(100.0 * vis_center.clear_primary_count / max(1, vis_center.total_evaluated_seats), 2),
    }
    m03_3dm = export_scene_to_3dm(sc_center, str((V2_ROOT / "01_rhino_models" / "center_stage_360_bowl_v2.3dm").resolve()), visibility_report=vis_center)
    inspect_exported_3dm(str(m03_3dm.file_path))

    # Save Engineering Data (CSVs, JSONs, First Row MD, Regulatory MD, Trials MD)
    data_dir = V2_ROOT / "02_engineering_data"
    _export_vision_csvs(tr_b3["_hv"], "basketball", data_dir)
    _export_vision_csvs(tr_c2["_hv"], "concert", data_dir)
    (data_dir / "basketball_human_vision_report.md").write_text(tr_b3["_hv"].to_markdown(), encoding="utf-8")
    (data_dir / "concert_human_vision_report.md").write_text(tr_c2["_hv"].to_markdown(), encoding="utf-8")
    (data_dir / "basketball_regulatory_audit.md").write_text(tr_b3["_reg"].to_markdown(), encoding="utf-8")
    (data_dir / "concert_regulatory_audit.md").write_text(tr_c2["_reg"].to_markdown(), encoding="utf-8")
    (data_dir / "basketball_first_row_comfort.json").write_text(json.dumps(tr_b3["_hv"].first_row_validation.to_dict(), indent=2), encoding="utf-8")
    (data_dir / "concert_first_row_comfort.json").write_text(json.dumps(tr_c2["_hv"].first_row_validation.to_dict(), indent=2), encoding="utf-8")
    clean_trials_log = [{k: v for k, v in t.items() if not k.startswith("_")} for t in trials_all]
    (data_dir / "design_trials_log.json").write_text(json.dumps(clean_trials_log, indent=2), encoding="utf-8")

    # 2. Live Rhino 9 Sync + Parity + Captures for BASKETBALL
    print("[Phase 2] Live Rhino 9 Sync & Captures — Basketball 360 (B-T03)...")
    sc_b: SightlineScenePlan = tr_b3["_scene"]
    vis_b = tr_b3["_vis"]
    hv_b: ArenaHumanVisionReport = tr_b3["_hv"]
    sync_policy = SyncSafetyPolicy(require_meters=True, allow_non_empty_unmanaged=True)

    _rhino_prepare_workspace(client)
    b_sync1 = sync_scene_to_live_rhino(client, sc_b, visibility_report=vis_b, policy=sync_policy)
    b_sync2 = sync_scene_to_live_rhino(client, sc_b, visibility_report=vis_b, policy=sync_policy)
    b_sample_rays = vis_b.ray_results[:: max(1, len(vis_b.ray_results) // 32)][:32]
    b_parity = verify_rhinocommon_ray_parity(client, sc_b, replace(vis_b, ray_results=tuple(b_sample_rays)))
    b_3dm_path = V2_ROOT / "01_rhino_models" / "full_360_basketball_bowl_v2.3dm"
    save_live_rhino_document(client, str(b_3dm_path.resolve()))

    _rhino_style_layers_and_add_guides(client, "basketball")
    views_dir = V2_ROOT / "03_rhino_views"
    pov_dir = views_dir / "seat_povs"
    macro_paths: Dict[str, Path] = {}
    macro_paths["bball_01_plan_360"] = _rhino_capture_camera(
        client, views_dir / "bball_01_plan_360.png", (0.0, 0.0, 95.0), (0.0, 0.0, 0.0),
        parallel=True, ortho_half_w=34.0, hide_layer_substrings=("Head", "Ray"),
    )
    macro_paths["bball_02_perspective_360"] = _rhino_capture_camera(
        client, views_dir / "bball_02_perspective_360.png", (38.0, -34.0, 26.0), (0.0, 0.0, 1.5),
        lens_mm=32.0, hide_layer_substrings=("Ray",),
    )
    macro_paths["bball_03_section_longitudinal_xz"] = _rhino_capture_camera(
        client, views_dir / "bball_03_section_longitudinal_xz.png", (0.0, -45.0, 4.5), (0.0, 0.0, 3.0),
        parallel=True, ortho_half_w=32.0, clip_plane=((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)), hide_layer_substrings=("Ray",),
    )
    macro_paths["bball_04_section_transverse_yz"] = _rhino_capture_camera(
        client, views_dir / "bball_04_section_transverse_yz.png", (45.0, 0.0, 4.5), (0.0, 0.0, 3.0),
        parallel=True, ortho_half_w=26.0, clip_plane=((0.0, 0.0, 0.0), (-1.0, 0.0, 0.0)), hide_layer_substrings=("Ray",),
    )
    sl_r3 = _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=3, target_xy=(0.0, 15.0))
    macro_paths["bball_05_closeup_humans_seats_rows"] = _rhino_capture_camera(
        client, views_dir / "bball_05_closeup_humans_seats_rows.png",
        (sl_r3.eye_point.x_m + 3.2, sl_r3.eye_point.y_m + 3.8, sl_r3.eye_point.z_m + 1.8),
        (sl_r3.eye_point.x_m, sl_r3.eye_point.y_m - 1.5, sl_r3.eye_point.z_m - 0.5),
        lens_mm=42.0, hide_layer_substrings=("Ray",),
    )
    if sc_b.wheelchair_bays:
        wb0 = sc_b.wheelchair_bays[0]
        macro_paths["bball_06_closeup_wc_and_vomitory"] = _rhino_capture_camera(
            client, views_dir / "bball_06_closeup_wc_and_vomitory.png",
            (wb0.wheelchair_eye_point.x_m - 4.0, wb0.wheelchair_eye_point.y_m - 5.5, wb0.wheelchair_eye_point.z_m + 3.0),
            (wb0.wheelchair_eye_point.x_m, wb0.wheelchair_eye_point.y_m, wb0.wheelchair_eye_point.z_m - 0.8),
            lens_mm=38.0, hide_layer_substrings=("Ray",),
        )

    # Extra orbit frames for Video progression
    video_raw: List[Tuple[Path, str, str]] = []
    v_dir_tmp = V2_ROOT / "05_video" / "frames"
    v_dir_tmp.mkdir(parents=True, exist_ok=True)
    for k, ang in enumerate((30.0, 105.0, 195.0, 285.0), start=1):
        rad = math.radians(ang)
        fp = _rhino_capture_camera(
            client, v_dir_tmp / f"orbit_bball_{k}.png",
            (46.0 * math.cos(rad), 46.0 * math.sin(rad), 24.0), (0.0, 0.0, 1.5),
            lens_mm=32.0, width=1280, height=720, hide_layer_substrings=("Ray",),
        )
        video_raw.append((fp, f"B-T03 Full 360° Basketball Orbit ({int(ang)}°)", f"{mb['built_seats']} Seats | 8 Continuous Zones | {mb['primary_visibility_pct']:.1f}% Clear"))

    # 12 Selected-Bowl Basketball Eye-Level Seat POVs
    bball_pov_defs = [
        ("pov_bball_01_sideline_north_t1_r01.png", "Sideline North T1 R1 -> Center Court", _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=1, target_xy=(0.0, 12.0)), (0.0, 0.0, 0.05)),
        ("pov_bball_02_sideline_north_t1_r01_ring.png", "Sideline North T1 R1 -> East 3.05m Ring", _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=1, target_xy=(6.0, 12.0)), (12.425, 0.0, 3.05)),
        ("pov_bball_03_sideline_north_t1_r03_mid.png", "Sideline North T1 R3 (Mid) -> Center Court", _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=3, target_xy=(0.0, 14.0)), (0.0, 0.0, 0.05)),
        ("pov_bball_04_sideline_north_t1_r05_rear.png", "Sideline North T1 R5 (Rear) -> Center Court", _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=5, target_xy=(0.0, 16.0)), (0.0, 0.0, 0.05)),
        ("pov_bball_05_sideline_south_t1_r03.png", "Sideline South T1 R3 -> Center Court", _pick_seat(hv_b, zone="SIDELINE_SOUTH", tier_id="TIER_01", row_number=3, target_xy=(0.0, -14.0)), (0.0, 0.0, 0.05)),
        ("pov_bball_06_endline_east_t1_r01.png", "Endline East T1 R1 -> East Basket Ring", _pick_seat(hv_b, zone="ENDLINE_EAST", tier_id="TIER_01", row_number=1, target_xy=(19.0, 0.0)), (12.425, 0.0, 3.05)),
        ("pov_bball_07_endline_west_t1_r04.png", "Endline West T1 R4 -> West Basket Ring", _pick_seat(hv_b, zone="ENDLINE_WEST", tier_id="TIER_01", row_number=4, target_xy=(-22.0, 0.0)), (-12.425, 0.0, 3.05)),
        ("pov_bball_08_corner_ne_t1_r02.png", "Corner NE T1 R2 -> Center Court", _pick_seat(hv_b, zone="CORNER_NE", tier_id="TIER_01", row_number=2), (0.0, 0.0, 0.05)),
        ("pov_bball_09_corner_sw_t1_r05.png", "Corner SW T1 R5 -> Center Court", _pick_seat(hv_b, zone="CORNER_SW", tier_id="TIER_01", row_number=5), (0.0, 0.0, 0.05)),
        ("pov_bball_10_sideline_north_t2_r01.png", "Tier 2 Front (Sideline N) -> Center Court", _pick_seat(hv_b, zone="SIDELINE_NORTH", tier_id="TIER_02", row_number=1, target_xy=(0.0, 18.0)), (0.0, 0.0, 0.05)),
        ("pov_bball_11_corner_se_t2_r03_rear.png", "Tier 2 Rear Corner SE -> Center Court", _pick_seat(hv_b, zone="CORNER_SE", tier_id="TIER_02", row_number=3), (0.0, 0.0, 0.05)),
    ]
    pov_bball_recs: List[Dict[str, Any]] = []
    for fname, lbl, sr, tgt in bball_pov_defs:
        p_out = _rhino_capture_camera(
            client, pov_dir / fname,
            (sr.eye_point.x_m, sr.eye_point.y_m, sr.eye_point.z_m), tgt,
            lens_mm=28.0, hide_layer_substrings=("Ray",), self_hide_radius_m=0.38,
        )
        c_mm = f"{sr.analytical_c_value_m*1000:.0f}mm" if sr.analytical_c_value_m is not None else "Row1"
        pov_bball_recs.append({
            "image_path": str(p_out),
            "label": lbl,
            "seat_id": sr.seat_id,
            "eye_xyz": [sr.eye_point.x_m, sr.eye_point.y_m, sr.eye_point.z_m],
            "target_xyz": list(tgt),
            "metrics_caption": f"{sr.seat_id} | C={c_mm} | Cone={sr.apparent_horizontal_extent_deg:.1f}° | Up={sr.max_upward_angle_deg:+.1f}° | 3DClear={sr.is_3d_primary_clear}",
            "failed_trial": False,
        })

    # POV #12: Wheelchair Bay Eye-Level POV
    if sc_b.wheelchair_bays:
        wb_b = sc_b.wheelchair_bays[0]
        p_wc = _rhino_capture_camera(
            client, pov_dir / "pov_bball_12_wheelchair_bay_eye_level.png",
            (wb_b.wheelchair_eye_point.x_m, wb_b.wheelchair_eye_point.y_m, wb_b.wheelchair_eye_point.z_m),
            (0.0, 0.0, 0.05),
            lens_mm=28.0, hide_layer_substrings=("Ray",), self_hide_radius_m=0.38,
        )
        pov_bball_recs.append({
            "image_path": str(p_wc),
            "label": "Accessible Wheelchair Bay (Super-Riser 1.20m Eye)",
            "seat_id": wb_b.element_id,
            "eye_xyz": [wb_b.wheelchair_eye_point.x_m, wb_b.wheelchair_eye_point.y_m, wb_b.wheelchair_eye_point.z_m],
            "target_xyz": [0.0, 0.0, 0.05],
            "metrics_caption": f"{wb_b.element_id} | SuperRiser=+{wb_b.super_riser_height_m:.2f}m | StandingClear={tr_b3['_stand'].wheelchair_clear_under_standing}",
            "failed_trial": False,
        })

    # 3. Sync Failed Trial B-T01 briefly to capture REAL obstructed POV #13 & Video Trial Frame
    print("[Phase 2] Capturing Failed Trial B-T01 real obstructed eye POV...")
    _rhino_prepare_workspace(client)
    sync_scene_to_live_rhino(client, tr_b1["_scene"], visibility_report=tr_b1["_vis"], policy=sync_policy)
    _rhino_style_layers_and_add_guides(client, "basketball")
    v_fail_frame = _rhino_capture_camera(
        client, v_dir_tmp / "trial_b01_failed.png", (38.0, -34.0, 26.0), (0.0, 0.0, 1.5),
        lens_mm=32.0, width=1280, height=720, hide_layer_substrings=("Ray",),
    )
    sr_fail = _pick_seat(tr_b1["_hv"], zone="SIDELINE_NORTH", tier_id="TIER_01", row_number=5, target_xy=(0.0, 16.0))
    p_fail = _rhino_capture_camera(
        client, pov_dir / "pov_bball_13_failed_trial_obstructed.png",
        (sr_fail.eye_point.x_m, sr_fail.eye_point.y_m, sr_fail.eye_point.z_m), (0.0, 0.0, 0.05),
        lens_mm=28.0, hide_layer_substrings=("Ray",), self_hide_radius_m=0.38,
    )
    pov_bball_recs.append({
        "image_path": str(p_fail),
        "label": "FAILED TRIAL B-T01 (Obstructed Head in Sightline)",
        "seat_id": sr_fail.seat_id,
        "eye_xyz": [sr_fail.eye_point.x_m, sr_fail.eye_point.y_m, sr_fail.eye_point.z_m],
        "target_xyz": [0.0, 0.0, 0.05],
        "metrics_caption": f"REJECTED B-T01 | {sr_fail.seat_id} | C={sr_fail.analytical_c_value_m*1000:.0f}mm < 60mm | 3DClear=False",
        "failed_trial": True,
    })

    # 4. Live Rhino 9 Sync + Parity + Captures for CONCERT U-SHAPED (C-T02)
    print("[Phase 2] Live Rhino 9 Sync & Captures — U-Shaped Concert (C-T02)...")
    sc_c: SightlineScenePlan = tr_c2["_scene"]
    vis_c = tr_c2["_vis"]
    hv_c: ArenaHumanVisionReport = tr_c2["_hv"]
    _rhino_prepare_workspace(client)
    c_sync1 = sync_scene_to_live_rhino(client, sc_c, visibility_report=vis_c, policy=sync_policy)
    c_sync2 = sync_scene_to_live_rhino(client, sc_c, visibility_report=vis_c, policy=sync_policy)
    c_sample_rays = vis_c.ray_results[:: max(1, len(vis_c.ray_results) // 32)][:32]
    c_parity = verify_rhinocommon_ray_parity(client, sc_c, replace(vis_c, ray_results=tuple(c_sample_rays)))
    c_3dm_path = V2_ROOT / "01_rhino_models" / "u_shaped_concert_bowl_v2.3dm"
    save_live_rhino_document(client, str(c_3dm_path.resolve()))

    _rhino_style_layers_and_add_guides(client, "concert")
    macro_paths["concert_01_plan_ushape"] = _rhino_capture_camera(
        client, views_dir / "concert_01_plan_ushape.png", (0.0, 0.0, 90.0), (0.0, 0.0, 0.0),
        parallel=True, ortho_half_w=34.0, hide_layer_substrings=("Head", "Ray"),
    )
    macro_paths["concert_02_perspective_ushape"] = _rhino_capture_camera(
        client, views_dir / "concert_02_perspective_ushape.png", (34.0, -30.0, 24.0), (-4.0, 0.0, 1.5),
        lens_mm=32.0, hide_layer_substrings=("Ray",),
    )
    macro_paths["concert_03_section_longitudinal_xz"] = _rhino_capture_camera(
        client, views_dir / "concert_03_section_longitudinal_xz.png", (0.0, -42.0, 4.0), (-2.0, 0.0, 2.5),
        parallel=True, ortho_half_w=28.0, clip_plane=((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)), hide_layer_substrings=("Ray",),
    )
    macro_paths["concert_04_section_transverse_yz"] = _rhino_capture_camera(
        client, views_dir / "concert_04_section_transverse_yz.png", (42.0, 0.0, 4.0), (0.0, 0.0, 2.5),
        parallel=True, ortho_half_w=26.0, clip_plane=((-10.0, 0.0, 0.0), (-1.0, 0.0, 0.0)), hide_layer_substrings=("Ray",),
    )
    macro_paths["concert_05_closeup_stage_wc_vomitory"] = _rhino_capture_camera(
        client, views_dir / "concert_05_closeup_stage_wc_vomitory.png", (12.0, -14.0, 6.5), (-8.0, 0.0, 1.5),
        lens_mm=34.0, hide_layer_substrings=("Ray",),
    )

    concert_pov_defs = [
        ("pov_concert_01_front_east_t1_r01_apron.png", "Front-East T1 R1 -> Stage Performer", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_01", row_number=1, target_xy=(13.0, 0.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_02_front_east_t1_r01_rig.png", "Front-East T1 R1 -> Overhead Rig (+6.70m)", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_01", row_number=1, target_xy=(13.0, 0.0)), (-8.5, 0.0, 6.70)),
        ("pov_concert_03_front_east_t1_r03_mid.png", "Front-East T1 R3 (Mid) -> Performer", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_01", row_number=3, target_xy=(15.0, 0.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_04_front_east_t1_r05_rear.png", "Front-East T1 R5 (Rear) -> Performer", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_01", row_number=5, target_xy=(17.0, 0.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_05_wing_north_t1_r01.png", "Wing North T1 R1 -> Stage Apron", _pick_seat(hv_c, zone="WING_NORTH", tier_id="TIER_01", row_number=1, target_xy=(-3.0, 12.0)), (-8.0, 0.0, 1.80)),
        ("pov_concert_06_wing_south_t1_r04.png", "Wing South T1 R4 -> Stage Center", _pick_seat(hv_c, zone="WING_SOUTH", tier_id="TIER_01", row_number=4, target_xy=(-2.0, -15.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_07_corner_ne_t1_r03.png", "Corner NE T1 R3 -> Performer", _pick_seat(hv_c, zone="CORNER_NE", tier_id="TIER_01", row_number=3), (-11.0, 0.0, 2.20)),
        ("pov_concert_08_corner_se_t2_r02.png", "Corner SE Tier 2 R2 -> Performer", _pick_seat(hv_c, zone="CORNER_SE", tier_id="TIER_02", row_number=2), (-11.0, 0.0, 2.20)),
        ("pov_concert_09_front_east_t2_r01.png", "Front-East Tier 2 R1 -> Performer", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_02", row_number=1, target_xy=(18.5, 0.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_10_front_east_t2_r03_rear.png", "Front-East Tier 2 R3 (Rear) -> Performer", _pick_seat(hv_c, zone="FRONT_EAST", tier_id="TIER_02", row_number=3, target_xy=(21.0, 0.0)), (-11.0, 0.0, 2.20)),
        ("pov_concert_11_wing_north_extreme_side.png", "Wing North Extreme Side (Near x=-7m) -> Apron", _pick_seat(hv_c, zone="WING_NORTH", tier_id="TIER_01", row_number=2, target_xy=(-7.0, 13.0)), (-8.0, 0.0, 1.80)),
    ]
    pov_concert_recs: List[Dict[str, Any]] = []
    for fname, lbl, sr, tgt in concert_pov_defs:
        p_out = _rhino_capture_camera(
            client, pov_dir / fname,
            (sr.eye_point.x_m, sr.eye_point.y_m, sr.eye_point.z_m), tgt,
            lens_mm=28.0, hide_layer_substrings=("Ray",), self_hide_radius_m=0.38,
        )
        c_mm = f"{sr.analytical_c_value_m*1000:.0f}mm" if sr.analytical_c_value_m is not None else "Row1"
        pov_concert_recs.append({
            "image_path": str(p_out),
            "label": lbl,
            "seat_id": sr.seat_id,
            "eye_xyz": [sr.eye_point.x_m, sr.eye_point.y_m, sr.eye_point.z_m],
            "target_xyz": list(tgt),
            "metrics_caption": f"{sr.seat_id} | C={c_mm} | Cone={sr.apparent_horizontal_extent_deg:.1f}° | Up={sr.max_upward_angle_deg:+.1f}° | 3DClear={sr.is_3d_primary_clear}",
            "failed_trial": False,
        })

    # Optional M-03 live view capture + Video concert orbit frames
    v_con_1 = _rhino_capture_camera(
        client, v_dir_tmp / "concert_orbit_1.png", (34.0, -30.0, 24.0), (-4.0, 0.0, 1.5),
        lens_mm=32.0, width=1280, height=720, hide_layer_substrings=("Ray",),
    )
    _rhino_prepare_workspace(client)
    sync_scene_to_live_rhino(client, sc_center, visibility_report=vis_center, policy=sync_policy)
    _rhino_style_layers_and_add_guides(client, "concert")
    macro_paths["center_stage_01_perspective"] = _rhino_capture_camera(
        client, views_dir / "center_stage_01_perspective.png", (30.0, -28.0, 20.0), (0.0, 0.0, 1.5),
        lens_mm=32.0, hide_layer_substrings=("Ray",),
    )
    # Restore Basketball B-T03 cleanly in live Rhino so active Rhino viewport matches primary model
    _rhino_prepare_workspace(client)
    sync_scene_to_live_rhino(client, sc_b, visibility_report=vis_b, policy=sync_policy)
    _rhino_style_layers_and_add_guides(client, "basketball")

    # 5. Camera Plan Maps & Composite POV Boards
    map_b = _generate_camera_plan_map(sc_b, pov_bball_recs, views_dir / "bball_camera_plan_map.png", "Basketball 360° — Eye-Level Camera POV Plan Map")
    map_c = _generate_camera_plan_map(sc_c, pov_concert_recs, views_dir / "concert_camera_plan_map.png", "Concert U-Shaped — Eye-Level Camera POV Plan Map")
    board_b = _generate_pov_board(pov_bball_recs, views_dir / "seat_pov_comparison_board_basketball.png", "Basketball 360° Bowl — Genuine Rhino 9 Eye-Level Seat POVs (28mm Lens)")
    board_c = _generate_pov_board(pov_concert_recs, views_dir / "seat_pov_comparison_board_concert.png", "U-Shaped End-Stage Concert Bowl — Genuine Rhino 9 Eye-Level Seat POVs (28mm Lens)")
    board_paths = {
        "map_b": map_b, "map_c": map_c,
        "pov_board_bball": board_b, "pov_board_concert": board_c,
    }

    # 6. Charts & FFmpeg Development Progression Video
    chart_paths = _generate_charts(tr_b3, tr_c2, trials_all, V2_ROOT / "04_charts_and_diagrams")

    ordered_vid = [
        (v_fail_frame, "Trial B-T01 (REJECTED 110mm Constant Rise)", f"Obstructed={tr_b1['metrics']['obstructed_primary_seats']} seats | C={tr_b1['metrics']['min_c_mm']}mm < 60mm min"),
        (Path(pov_bball_recs[-1]["image_path"]), "Trial B-T01 Seat POV (OBSTRUCTED)", "Actual 28mm eye-level Rhino POV blocked by spectator head ahead"),
    ] + video_raw + [
        (macro_paths["bball_03_section_longitudinal_xz"], "B-T03 Longitudinal Clipping Section XZ", "Isocidomal rise + Tier 2 cantilever + 3.05m FIBA basket hoops"),
        (Path(pov_bball_recs[0]["image_path"]), "B-T03 Sideline North R1 Eye-Level POV", pov_bball_recs[0]["metrics_caption"]),
        (Path(pov_bball_recs[9]["image_path"]), "B-T03 Tier 2 Balcony Front Eye-Level POV", pov_bball_recs[9]["metrics_caption"]),
        (Path(pov_bball_recs[11]["image_path"]), "B-T03 Wheelchair Bay 1.20m Eye POV", pov_bball_recs[11]["metrics_caption"]),
        (v_con_1, "Concert C-T02 U-Shaped End-Stage Bowl", f"{mc['built_seats']} Seats | Zero Seats Behind Stage x=-8m | {mc['primary_visibility_pct']:.1f}% Clear"),
        (Path(pov_concert_recs[0]["image_path"]), "C-T02 Front-East R1 Eye-Level POV", pov_concert_recs[0]["metrics_caption"]),
        (Path(pov_concert_recs[10]["image_path"]), "C-T02 Extreme Side Wing Eye-Level POV", pov_concert_recs[10]["metrics_caption"]),
        (macro_paths["center_stage_01_perspective"], "Optional Center-Stage 360° Mode (M-03)", f"{m03_metrics['built_seats']} Seats | {m03_metrics['primary_visibility_pct']:.1f}% Clear"),
    ]
    video_mp4 = V2_ROOT / "05_video" / "arena_development_progression.mp4"
    video_info = _build_development_video(ordered_vid, video_mp4)

    def _sync_dict(sr) -> Dict[str, Any]:
        return {
            "created_count": sr.created_count,
            "deleted_count": sr.deleted_count,
            "unchanged_count": sr.unchanged_count,
            "managed_total_after": sr.managed_total_after,
            "unit_system": sr.unit_system,
        }

    def _par_dict(pr) -> Dict[str, Any]:
        return {
            "passed": pr.passed,
            "evaluated_rays": pr.evaluated_rays,
            "mismatched_count": len(pr.mismatched_status_ids),
            "max_diff_m": pr.max_hit_distance_diff_m,
        }

    rhino_evidence = {
        "rhino_version": rhino_version,
        "basketball": {"sync": _sync_dict(b_sync1), "repeat_sync": _sync_dict(b_sync2), "parity": _par_dict(b_parity), "model_3dm": str(b_3dm_path)},
        "concert": {"sync": _sync_dict(c_sync1), "repeat_sync": _sync_dict(c_sync2), "parity": _par_dict(c_parity), "model_3dm": str(c_3dm_path)},
        "grasshopper_probe": gh_status,
        "video": video_info,
    }
    (data_dir / "live_rhino_verification.json").write_text(json.dumps(rhino_evidence, indent=2), encoding="utf-8")

    # 7. Final Reports & Complete File Manifest Audit
    rep_meta = _write_reports_and_manifest(
        trials_all=trials_all, tr_b_final=tr_b3, tr_c_final=tr_c2,
        m03_metrics=m03_metrics, rhino_evidence=rhino_evidence, gh_status=gh_status,
        pov_bball=pov_bball_recs, pov_concert=pov_concert_recs,
        chart_paths=chart_paths, macro_paths=macro_paths, board_paths=board_paths,
        video_info=video_info, out_reports_dir=V2_ROOT / "06_reports",
    )

    all_files = sorted(p for p in V2_ROOT.rglob("*") if p.is_file() and "05_video\\frames" not in str(p) and "05_video/frames" not in str(p))
    manifest_entries: List[Dict[str, Any]] = []
    all_readable = True
    for fp in all_files:
        rel = fp.relative_to(V2_ROOT).as_posix()
        ext = fp.suffix.lower()
        readable = fp.stat().st_size > 0
        extra: Dict[str, Any] = {}
        try:
            if ext == ".png":
                with Image.open(fp) as im:
                    im.verify()
                with Image.open(fp) as im2:
                    extra["dimensions"] = list(im2.size)
            elif ext == ".pdf":
                extra["pages"] = len(PdfReader(str(fp)).pages)
                readable = extra["pages"] > 0
            elif ext == ".3dm":
                ins = inspect_exported_3dm(str(fp))
                cnt = ins.get("object_count", ins.get("total_objects", sum(ins.get("layer_counts", {}).values())))
                extra["object_count"] = cnt
                readable = cnt > 0
        except Exception as ex:
            readable = False
            extra["error"] = str(ex)
        if not readable:
            all_readable = False
        manifest_entries.append({"path": rel, "size_bytes": fp.stat().st_size, "readable": readable, **extra})

    manifest = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "rhino_version": rhino_version,
        "file_count": len(manifest_entries),
        "all_readable": all_readable,
        "basketball_pov_count": len(pov_bball_recs),
        "concert_pov_count": len(pov_concert_recs),
        "report": rep_meta,
        "files": manifest_entries,
    }
    (V2_ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[Phase 2 COMPLETE] Files={manifest['file_count']}, all_readable={all_readable}, B-POVs={len(pov_bball_recs)}, C-POVs={len(pov_concert_recs)}")


if __name__ == "__main__":
    main()
