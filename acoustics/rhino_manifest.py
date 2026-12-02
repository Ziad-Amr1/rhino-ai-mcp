"""Unified deterministic render & sync manifest builder for 3D acoustics."""

import hashlib
import json
import math
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from acoustics.geometry import AcousticScene3D, Point3D
from acoustics.raytracer import Simulation3DResult

PROTECTED_REFERENCE_FILENAMES = frozenset({"untitled.3dm", "full script.gh"})


def compute_item_hash(payload: Mapping[str, Any]) -> str:
    """Return deterministic 16-char SHA-256 hex digest for canonical JSON item payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _jet_rgb(val: float, vmin: float, vmax: float) -> List[int]:
    span = max(1e-6, vmax - vmin)
    norm = max(0.0, min(1.0, (val - vmin) / span))
    if norm < 0.25:
        r, g, b = 0, int(round(norm * 4.0 * 255)), 255
    elif norm < 0.50:
        r, g, b = 0, 255, int(round((1.0 - (norm - 0.25) * 4.0) * 255))
    elif norm < 0.75:
        r, g, b = int(round((norm - 0.50) * 4.0 * 255)), 255, 0
    else:
        r, g, b = 255, int(round((1.0 - (norm - 0.75) * 4.0) * 255)), 0
    return [r, g, b]


def _build_heatmap_mesh_item(
    scene: AcousticScene3D,
    sim_result: Simulation3DResult,
    prefix: str,
    metric: str = "spl_a",
    z_offset_m: float = 0.08,
) -> Optional[Dict[str, Any]]:
    """Build IDW-interpolated vertex-colored analysis mesh over scene XY footprint from 3D receivers."""
    if not sim_result.receiver_results:
        return None
    xs = [v.x_m for m in scene.meshes for v in m.vertices]
    ys = [v.y_m for m in scene.meshes for v in m.vertices]
    zs = [v.z_m for m in scene.meshes for v in m.vertices]
    if not xs or not ys or not zs:
        return None

    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    z_floor = min(zs) + z_offset_m
    if (x1 - x0) <= 0.5 or (y1 - y0) <= 0.5:
        return None

    samples: List[Tuple[float, float, float]] = []
    for r in sim_result.receiver_results:
        if metric == "sti" and r.etc_report is not None:
            val = r.etc_report.sti_general
        elif metric == "c50" and r.etc_report is not None:
            val = r.etc_report.c50_mid_db
        else:
            val = r.spl_a_dba
        samples.append((r.position.x_m, r.position.y_m, float(val)))

    if not samples:
        return None
    vals_only = [s[2] for s in samples]
    vmin = min(vals_only)
    vmax = max(vals_only)
    if vmax - vmin < 1e-3:
        vmin -= 1.0
        vmax += 1.0

    nx, ny = 15, 15
    verts: List[List[float]] = []
    vcolors: List[List[int]] = []
    for iy in range(ny):
        wy = y0 + (iy / float(ny - 1)) * (y1 - y0)
        for ix in range(nx):
            wx = x0 + (ix / float(nx - 1)) * (x1 - x0)
            num = 0.0
            den = 0.0
            for sx, sy, sval in samples:
                d2 = (wx - sx) ** 2 + (wy - sy) ** 2
                w = 1.0 / (d2 + 0.25)
                num += w * sval
                den += w
            interp = num / max(1e-12, den)
            verts.append([round(wx, 6), round(wy, 6), round(z_floor, 6)])
            vcolors.append(_jet_rgb(interp, vmin, vmax))

    tris: List[List[int]] = []
    for iy in range(ny - 1):
        for ix in range(nx - 1):
            i0 = iy * nx + ix
            i1 = iy * nx + (ix + 1)
            i2 = (iy + 1) * nx + (ix + 1)
            i3 = (iy + 1) * nx + ix
            tris.append([i0, i1, i2])
            tris.append([i0, i2, i3])

    core: Dict[str, Any] = {
        "element_id": "ACOUSTIC_HEATMAP_FLOOR",
        "layer": f"{prefix}::04_HeatmapMesh",
        "category": "HEATMAP_MESH",
        "color_rgba": [255, 140, 0, 255],
        "geometry_kind": "mesh",
        "vertices": verts,
        "triangles": tris,
        "vertex_colors": vcolors,
    }
    core["hash"] = compute_item_hash(core)
    return core


def build_acoustic_render_manifest(
    scene: AcousticScene3D,
    sim_result: Optional[Simulation3DResult] = None,
    layer_prefix: str = "ArenaAcoustics",
    include_room_meshes: bool = True,
    include_heatmap_mesh: bool = True,
    include_reflection_paths: bool = True,
    heatmap_metric: str = "spl_a",
    save_path: Optional[str] = None,
    safety_policy: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build canonical JSON-serializable manifest shared by offline .3dm export and live Rhino sync."""
    if save_path and os.path.basename(save_path).lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(f"Refusing save_path targeting protected file '{save_path}'.")

    prefix = f"{layer_prefix}::{scene.scene_id}"
    items: List[Dict[str, Any]] = []

    # 1. Enclosure / geometry meshes (optional)
    if include_room_meshes:
        for mesh in scene.meshes:
            # Assign distinct layer colors for ceiling vs walls vs floor vs stage
            up_layer = mesh.layer_name.upper()
            if "CEILING" in up_layer:
                col = [215, 220, 225, 120]
            elif "FLOOR" in up_layer or "PLATFORM" in up_layer:
                col = [150, 155, 165, 255]
            elif "STAGE" in up_layer:
                col = [110, 90, 75, 255]
            else:
                col = [185, 195, 205, 180]
            core: Dict[str, Any] = {
                "element_id": mesh.mesh_id,
                "layer": f"{prefix}::01_Geometry::{mesh.material.material_id}",
                "category": "ACOUSTIC_MESH",
                "color_rgba": col,
                "geometry_kind": "mesh",
                "vertices": [[round(float(v.x_m), 9), round(float(v.y_m), 9), round(float(v.z_m), 9)] for v in mesh.vertices],
                "triangles": [[int(t[0]), int(t[1]), int(t[2])] for t in mesh.triangles],
            }
            core["hash"] = compute_item_hash(core)
            items.append(core)

    # 2. Sound Sources (red markers)
    for src in scene.sources:
        core = {
            "element_id": src.source_id,
            "layer": f"{prefix}::02_Sources",
            "category": "ACOUSTIC_SOURCE",
            "color_rgba": [235, 65, 65, 255],
            "geometry_kind": "sphere",
            "center": [round(float(src.position.x_m), 9), round(float(src.position.y_m), 9), round(float(src.position.z_m), 9)],
            "radius": 0.35,
        }
        core["hash"] = compute_item_hash(core)
        items.append(core)

    # 3. Receivers (colored by STI or SPL when simulated)
    res_map = {r.receiver_id: r for r in sim_result.receiver_results} if sim_result is not None else {}
    vals = [r.spl_a_dba for r in res_map.values()]
    vmin = min(vals) if vals else 50.0
    vmax = max(vals) if vals else 90.0

    for rec in scene.receivers:
        rr = res_map.get(rec.receiver_id)
        if rr is None:
            col = [70, 130, 225, 255]
        elif rr.etc_report is not None and rr.etc_report.sti_general >= 0.60:
            col = [45, 185, 90, 255]
        elif rr.etc_report is not None and rr.etc_report.sti_general >= 0.45:
            col = [235, 170, 40, 255]
        else:
            rgb = _jet_rgb(rr.spl_a_dba, vmin, vmax)
            col = [rgb[0], rgb[1], rgb[2], 255]

        core = {
            "element_id": rec.receiver_id,
            "layer": f"{prefix}::03_Receivers",
            "category": "ACOUSTIC_RECEIVER",
            "color_rgba": col,
            "geometry_kind": "sphere",
            "center": [round(float(rec.position.x_m), 9), round(float(rec.position.y_m), 9), round(float(rec.position.z_m), 9)],
            "radius": 0.22,
        }
        core["hash"] = compute_item_hash(core)
        items.append(core)

    # 4. 3D Heatmap Mesh
    if include_heatmap_mesh and sim_result is not None:
        hm = _build_heatmap_mesh_item(scene, sim_result, prefix=prefix, metric=heatmap_metric)
        if hm is not None:
            items.append(hm)

    # 5. Reflection Paths
    if include_reflection_paths and sim_result is not None:
        for idx, path in enumerate(sim_result.sample_reflection_paths, start=1):
            if path.path_kind == "DIRECT":
                sub = "05_Rays_Direct"
                col = [45, 200, 95, 255]
            elif path.path_kind == "IMAGE_SOURCE_O1":
                sub = "05_Rays_ImageSource_O1"
                col = [0, 195, 240, 255]
            else:
                sub = "05_Rays_MonteCarlo"
                col = [235, 130, 45, 255]
            core = {
                "element_id": f"AC_RAY_{idx:03d}_{path.path_kind}",
                "layer": f"{prefix}::{sub}",
                "category": "ACOUSTIC_RAY_PATH",
                "color_rgba": col,
                "geometry_kind": "polyline",
                "points": [[round(float(p.x_m), 9), round(float(p.y_m), 9), round(float(p.z_m), 9)] for p in path.points],
            }
            core["hash"] = compute_item_hash(core)
            items.append(core)

    return {
        "plan_id": scene.scene_id,
        "unit_system": "Meters",
        "safety_policy": dict(safety_policy) if safety_policy is not None else {},
        "save_path": os.path.abspath(save_path) if save_path else None,
        "items": items,
    }
