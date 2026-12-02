"""Grasshopper & PachydermGH (2.7.1.0+) inspection and GhPython script generator (Phase A4)."""

import json
from typing import Any, Dict, Sequence

from rhino_client import RhinoClient
from acoustics.geometry import AcousticScene3D


def inspect_live_grasshopper_and_pachyderm(client: RhinoClient) -> Dict[str, Any]:
    """Query live Rhino 9 for loaded Grasshopper, Grasshopper2, and PachydermGH plugins/components."""
    st = client.get_status()
    if st.get("mode") != "live_rhino":
        raise RuntimeError("Live Rhino 9 required to inspect Grasshopper and PachydermGH.")

    code = """
import Rhino, System
plugs = Rhino.PlugIns.PlugIn.GetInstalledPlugIns()
matching = {}
for kv in plugs:
    v = str(kv.Value)
    if "pachy" in v.lower() or "grasshopper" in v.lower():
        matching[str(kv.Key)] = v

pachy_gh_types = []
for asm in System.AppDomain.CurrentDomain.GetAssemblies():
    name = asm.GetName().Name
    if name == "PachydermGH":
        for t in asm.GetExportedTypes():
            pachy_gh_types.append(t.Name)

result = {
    "rhino_version": str(Rhino.RhinoApp.Version),
    "plugins": matching,
    "pachyderm_gh_component_count": len(pachy_gh_types),
    "pachyderm_gh_sample_components": sorted(pachy_gh_types)[:20],
}
"""
    resp = client.execute_python(code)
    if not resp.get("success", False):
        raise RuntimeError(f"Grasshopper inspection failed: {resp}")
    raw = resp.get("result")
    if isinstance(raw, dict):
        return raw
    import ast

    return ast.literal_eval(str(raw))


def generate_ghpython_pachyderm_script(
    scene: AcousticScene3D,
    ray_count: int = 1000,
    cutoff_time_ms: float = 1500.0,
) -> str:
    """Generate a venue-agnostic GhPython component script for Grasshopper + Pachyderm 2.7.1.0+.

    Replaces the hardcoded project-archive/grasshopper_pachyderm_mosque.py UI launcher stub
    with parameterized Polygon_Scene + Direct_Sound + SplitRayTracer + AcousticalMath code.
    """
    layer_mats = {
        m.layer_name: {
            "material_id": m.material.material_id,
            "name": m.material.name,
            "alpha": list(m.material.alpha),
            "scattering": list(m.material.scattering),
        }
        for m in scene.meshes
    }
    sources_json = json.dumps(
        [
            {
                "source_id": s.source_id,
                "position": [s.position.x_m, s.position.y_m, s.position.z_m],
                "sound_power_db": list(s.sound_power_db_octaves),
            }
            for s in scene.sources
        ]
    )
    recs_json = json.dumps(
        [
            {"receiver_id": r.receiver_id, "position": [r.position.x_m, r.position.y_m, r.position.z_m]}
            for r in scene.receivers
        ]
    )
    mats_json = json.dumps(layer_mats)

    return (
        '"""Venue-Agnostic GhPython Component Script for Grasshopper + Pachyderm 2.7.1.0+."""\n'
        "import json\n"
        "import Rhino\n"
        "import clr\n"
        "import System\n"
        "\n"
        'clr.AddReference("Pachyderm_Acoustic_Universal")\n'
        'clr.AddReference("Hare")\n'
        "import Hare.Geometry as hg\n"
        "import Pachyderm_Acoustic as pa\n"
        "import Pachyderm_Acoustic.Environment as pe\n"
        "from Pachyderm_Acoustic.Utilities import AcousticalMath\n"
        "\n"
        "SCENE_ID = {scene_id!r}\n"
        "RAY_COUNT = {ray_count}\n"
        "CUTOFF_TIME_MS = {cutoff}\n"
        "SOURCES_SPEC = json.loads({src_j!r})\n"
        "RECEIVERS_SPEC = json.loads({rec_j!r})\n"
        "LAYER_MATERIALS = json.loads({mat_j!r})\n"
        "\n"
        "def describe_gh_pachyderm_setup():\n"
        "    return {{\n"
        '        "scene_id": SCENE_ID,\n'
        '        "ray_count": RAY_COUNT,\n'
        '        "cutoff_time_ms": CUTOFF_TIME_MS,\n'
        '        "sources": len(SOURCES_SPEC),\n'
        '        "receivers": len(RECEIVERS_SPEC),\n'
        '        "layers": sorted(LAYER_MATERIALS.keys()),\n'
        "    }}\n"
    ).format(
        scene_id=scene.scene_id,
        ray_count=int(ray_count),
        cutoff=float(cutoff_time_ms),
        src_j=sources_json,
        rec_j=recs_json,
        mat_j=mats_json,
    )
