"""Grasshopper adapter & CSV/table section bridge sharing the authoritative Python engine.

Dual-runtime syntax safe for both IronPython 2.7.12 and CPython 3.13 (no f-strings,
no PEP 3107/526 type annotations, no Python 3-only syntax). Inside Rhino 9 CPython 3.13
ScriptEditor / Grasshopper components, invokes the exact sightline package modules directly
with zero duplicated sightline or layout formulas.
"""

import csv
import json
import os
import subprocess
import sys


def load_section_rows_from_csv_table(csv_text):
    """Parse Antlion-style CSV table section rows into ZoneSpec dictionaries.

    Expected columns: name,row_count,row_elevation_rise_m,row_tread_m (row_tread_m optional).
    """
    lines = [ln.strip() for ln in csv_text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("CSV table text is empty.")
    reader = csv.DictReader(lines)
    zones = []
    for row in reader:
        name = str(row["name"]).strip()
        count = int(row["row_count"])
        rise = float(row["row_elevation_rise_m"])
        tread_raw = row.get("row_tread_m")
        tread = float(tread_raw) if tread_raw is not None and str(tread_raw).strip() != "" else None
        zones.append(
            {
                "name": name,
                "row_count": count,
                "row_elevation_rise_m": rise,
                "row_tread_m": tread,
            }
        )
    if not zones:
        raise ValueError("CSV table parsed zero zone rows.")
    return zones


def validate_gh_config_dict(config_dict):
    """Validate structure and required keys of a Grasshopper parameter dictionary."""
    if not isinstance(config_dict, dict):
        raise ValueError("Grasshopper config_dict must be a Python dict.")
    topo = str(config_dict.get("topology", "straight")).lower()
    if topo not in ("straight", "curved"):
        raise ValueError("Unsupported topology '{0}'. Expected 'straight' or 'curved'.".format(topo))
    params = config_dict.get("parameters")
    if params is not None and not isinstance(params, dict):
        raise ValueError("'parameters' entry in config_dict must be a dict.")
    profile_mode = str(config_dict.get("profile_mode", "isocidomal")).lower()
    if profile_mode == "zoned":
        zones = config_dict.get("zones")
        if not isinstance(zones, (list, tuple)) or not zones:
            raise ValueError("profile_mode='zoned' requires a non-empty 'zones' list.")
    return True


def build_arena_from_gh_dict(config_dict):
    """Execute the authoritative Arena Sightline Engine from a Grasshopper parameter dictionary.

    Returns canonical scene summary, visibility report, and Rhino render manifest without
    duplicating any C-value or layout mathematics inside Grasshopper nodes.
    """
    from sightline.reporting import load_mvp_config_from_dict, run_mvp_pipeline
    from sightline.rhino_manifest import build_scene_render_manifest

    validate_gh_config_dict(config_dict)
    cfg = load_mvp_config_from_dict(config_dict)
    res = run_mvp_pipeline(cfg)
    manifest = build_scene_render_manifest(
        res.scene,
        visibility_report=res.visibility_report,
        extra_focal_points=cfg.extra_focal_points,
        custom_meshes=cfg.extra_obstacles,
    )
    return {
        "success": True,
        "error": None,
        "plan_id": res.scene.plan_id,
        "topology": res.scene.layout_topology,
        "is_geometry_valid": res.scene.is_geometry_valid,
        "built_seats": res.scene.capacity_summary.built_seats,
        "requested_seats": res.scene.capacity_summary.requested_seats,
        "omitted_seats": res.scene.capacity_summary.omitted_seats,
        "clear_primary_count": res.visibility_report.clear_primary_count,
        "obstructed_primary_count": res.visibility_report.obstructed_primary_count,
        "manifest": manifest,
    }


def safe_build_arena_from_gh_dict(config_dict):
    """Non-throwing wrapper for Grasshopper ScriptEditor panels returning {'success': bool, ...}."""
    try:
        return build_arena_from_gh_dict(config_dict)
    except Exception as exc:
        return {
            "success": False,
            "error": "{0}: {1}".format(type(exc).__name__, str(exc)),
            "manifest": None,
        }


def invoke_authoritative_engine_subprocess(config_dict, python_exe=None, repo_root=None):
    """Bridge helper for IronPython 2.7 Grasshopper hosts to invoke CPython 3 sightline engine."""
    exe = python_exe or sys.executable
    root = repo_root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    payload_json = json.dumps(config_dict)
    code = (
        "import json, sys; sys.path.insert(0, %r); "
        "from sightline.grasshopper_adapter import build_arena_from_gh_dict; "
        "cfg = json.loads(sys.stdin.read()); "
        "print(json.dumps(build_arena_from_gh_dict(cfg)))"
    ) % (root,)
    proc = subprocess.Popen(
        [exe, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out_bytes, err_bytes = proc.communicate(payload_json.encode("utf-8"))
    if proc.returncode != 0:
        raise RuntimeError(
            "Subprocess sightline engine failed ({0}): {1}".format(
                proc.returncode, err_bytes.decode("utf-8", errors="replace")
            )
        )
    return json.loads(out_bytes.decode("utf-8"))
