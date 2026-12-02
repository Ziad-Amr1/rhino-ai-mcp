"""High-level Rhino 9 synchronization, geometry ingestion, 3dm export, and live Pachyderm 3D runner."""

from dataclasses import dataclass, field
import json
import os
import tempfile
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import rhino3dm

from rhino_client import RhinoClient
from acoustics.geometry import (
    AcousticReceiverSpec,
    AcousticScene3D,
    AcousticSourceSpec,
    AcousticTriangleMesh,
    Point3D,
)
from acoustics.materials import get_material
from acoustics.models import AcousticMaterial
from acoustics.raytracer import Simulation3DResult
from acoustics.rhino_manifest import (
    PROTECTED_REFERENCE_FILENAMES,
    build_acoustic_render_manifest,
)

_RUNNERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rhino_runners")


@dataclass(frozen=True)
class AcousticSyncPolicy:
    """Safety policy governing live Rhino acoustic synchronization."""

    allow_non_empty_unmanaged: bool = True
    require_meters_or_empty_convert: bool = True
    dry_run: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allow_non_empty_unmanaged": bool(self.allow_non_empty_unmanaged),
            "require_meters_or_empty_convert": bool(self.require_meters_or_empty_convert),
            "dry_run": bool(self.dry_run),
        }


@dataclass(frozen=True)
class AcousticLiveSyncResult:
    """Result returned by live Rhino acoustic synchronization."""

    success: bool
    doc_name: str
    unit_system: str
    created_count: int
    deleted_count: int
    unchanged_count: int
    unmanaged_count: int
    managed_total_after: int
    rolled_back: bool = False
    error: Optional[str] = None
    saved_to: Optional[str] = None
    raw: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw", MappingProxyType(dict(self.raw)) if self.raw else MappingProxyType({}))


def _assert_safe_output_path(path: str) -> str:
    resolved = os.path.abspath(path)
    if os.path.basename(resolved).lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(f"Refusing write targeting protected reference filename '{resolved}'.")
    return resolved


def _require_live_rhino(client: RhinoClient) -> None:
    st = client.get_status()
    if not st.get("success", True) or st.get("mode") != "live_rhino":
        raise RuntimeError(f"Live Rhino 9 required (got mode={st.get('mode')!r}, status={st}).")


def _exec_static_runner(
    client: RhinoClient,
    runner_filename: str,
    func_name: str,
    arg_path: str,
) -> Dict[str, Any]:
    runner_path = os.path.join(_RUNNERS_DIR, runner_filename)
    with open(runner_path, "r", encoding="utf-8") as rf:
        runner_code = rf.read()

    code = (
        "import json\n"
        + runner_code
        + f"\nresult = {func_name}({arg_path!r})\n"
    )
    resp = client.execute_python(code)
    if not resp.get("success", False):
        raise RuntimeError(f"Rhino runner '{runner_filename}' failed: {resp.get('error') or resp}")
    raw_res = resp.get("result")
    if isinstance(raw_res, dict):
        return raw_res
    if isinstance(raw_res, str):
        import ast

        return ast.literal_eval(raw_res)
    raise RuntimeError(f"Unexpected runner return type: {type(raw_res).__name__}")


def sync_acoustics_to_live_rhino(
    client: RhinoClient,
    scene: AcousticScene3D,
    sim_result: Optional[Simulation3DResult] = None,
    include_room_meshes: bool = True,
    include_heatmap_mesh: bool = True,
    include_reflection_paths: bool = True,
    heatmap_metric: str = "spl_a",
    policy: Optional[AcousticSyncPolicy] = None,
    save_path: Optional[str] = None,
) -> AcousticLiveSyncResult:
    """Idempotently deploy acoustic scene & 3D simulation results into active Rhino 9."""
    _require_live_rhino(client)
    pol = policy or AcousticSyncPolicy()
    manifest = build_acoustic_render_manifest(
        scene=scene,
        sim_result=sim_result,
        include_room_meshes=include_room_meshes,
        include_heatmap_mesh=include_heatmap_mesh,
        include_reflection_paths=include_reflection_paths,
        heatmap_metric=heatmap_metric,
        save_path=save_path,
        safety_policy=pol.to_dict(),
    )
    with tempfile.NamedTemporaryFile("w", suffix="_acoustic_sync.json", delete=False, encoding="utf-8") as tmp:
        json.dump(manifest, tmp)
        manifest_path = tmp.name

    try:
        out = _exec_static_runner(client, "sync_acoustics.py", "run_sync_from_manifest", manifest_path)
    finally:
        if os.path.exists(manifest_path):
            os.remove(manifest_path)

    return AcousticLiveSyncResult(
        success=bool(out.get("success", False)),
        doc_name=str(out.get("doc_name", "")),
        unit_system=str(out.get("unit_system", "")),
        created_count=int(out.get("created_count", 0)),
        deleted_count=int(out.get("deleted_count", 0)),
        unchanged_count=int(out.get("unchanged_count", 0)),
        unmanaged_count=int(out.get("unmanaged_count", 0)),
        managed_total_after=int(out.get("managed_total_after", 0)),
        rolled_back=bool(out.get("rolled_back", False)),
        error=out.get("error"),
        saved_to=out.get("saved_to"),
        raw=out,
    )


def clear_managed_acoustics(client: RhinoClient, plan_id: Optional[str] = None) -> int:
    """Remove all acoustic_managed objects (or matching plan_id) from active Rhino document."""
    _require_live_rhino(client)
    if plan_id:
        code = (
            f"pid = {plan_id!r}\n"
            "to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) "
            "and o.Attributes.GetUserString('acoustic_managed') == 'true' "
            "and o.Attributes.GetUserString('acoustic_plan_id') == pid]\n"
            "for gid in to_del:\n"
            "    doc.Objects.Delete(gid, True)\n"
            "doc.Views.Redraw()\n"
            "result = len(to_del)\n"
        )
    else:
        code = (
            "to_del = [o.Id for o in doc.Objects if (not o.IsDeleted) "
            "and o.Attributes.GetUserString('acoustic_managed') == 'true']\n"
            "for gid in to_del:\n"
            "    doc.Objects.Delete(gid, True)\n"
            "doc.Views.Redraw()\n"
            "result = len(to_del)\n"
        )
    resp = client.execute_python(code)
    if not resp.get("success"):
        raise RuntimeError(f"Failed clearing managed acoustics: {resp}")
    return int(resp.get("result", 0))


def ingest_rhino_acoustic_scene(
    client: RhinoClient,
    scene_id: str,
    scene_name: str,
    layer_material_map: Mapping[str, AcousticMaterial],
    sources: Sequence[AcousticSourceSpec],
    receivers: Sequence[AcousticReceiverSpec],
    default_material: Optional[AcousticMaterial] = None,
    layer_full_paths: Optional[Sequence[str]] = None,
    layer_prefixes: Optional[Sequence[str]] = None,
) -> AcousticScene3D:
    """Ingest real live Rhino 9 Breps/Meshes/Extrusions into an AcousticScene3D."""
    _require_live_rhino(client)
    cfg = {
        "layer_full_paths": list(layer_full_paths or []),
        "layer_prefixes": list(layer_prefixes or []),
        "skip_acoustic_managed": True,
    }
    with tempfile.NamedTemporaryFile("w", suffix="_acoustic_ingest.json", delete=False, encoding="utf-8") as tmp:
        json.dump(cfg, tmp)
        cfg_path = tmp.name

    try:
        out = _exec_static_runner(client, "ingest_geometry.py", "ingest_meshes_to_file", cfg_path)
    finally:
        if os.path.exists(cfg_path):
            os.remove(cfg_path)

    if not out.get("success", False):
        raise RuntimeError(f"Geometry ingestion failed: {out}")

    fallback = default_material or get_material("MAT_PLASTER_LIME")
    meshes: List[AcousticTriangleMesh] = []
    for raw_m in out.get("meshes", []):
        layer = str(raw_m["layer_name"])
        mat = layer_material_map.get(layer)
        if mat is None:
            for key, m_val in layer_material_map.items():
                if key in layer:
                    mat = m_val
                    break
        if mat is None:
            mat = fallback
        verts = tuple(Point3D(float(v[0]), float(v[1]), float(v[2])) for v in raw_m["vertices"])
        tris = tuple((int(t[0]), int(t[1]), int(t[2])) for t in raw_m["triangles"])
        meshes.append(
            AcousticTriangleMesh(
                mesh_id=str(raw_m["mesh_id"]),
                vertices=verts,
                triangles=tris,
                material=mat,
                layer_name=layer,
            )
        )

    return AcousticScene3D(
        scene_id=scene_id,
        name=scene_name,
        meshes=tuple(meshes),
        sources=tuple(sources),
        receivers=tuple(receivers),
    )


def run_live_pachyderm_3d_simulation(
    client: RhinoClient,
    scene: AcousticScene3D,
    ray_count: int = 120,
    cutoff_time_ms: float = 1200.0,
    sample_rate_hz: int = 1000,
    image_source_order: int = 1,
) -> Dict[str, Any]:
    """Run real Pachyderm 2.7.1.0 Polygon_Scene + Direct_Sound + SplitRayTracer inside live Rhino 9."""
    _require_live_rhino(client)
    payload = {
        "temperature_c": scene.environment.temperature_c,
        "relative_humidity_pct": scene.environment.relative_humidity_pct,
        "ray_count": int(ray_count),
        "cutoff_time_ms": float(cutoff_time_ms),
        "sample_rate_hz": int(sample_rate_hz),
        "image_source_order": int(image_source_order),
        "ambient_noise_db": list(scene.ambient_noise_db) if scene.ambient_noise_db is not None else [52.0, 46.0, 39.0, 34.0, 30.0, 28.0, 26.0, 24.0],
        "meshes": [
            {
                "mesh_id": m.mesh_id,
                "vertices": [[v.x_m, v.y_m, v.z_m] for v in m.vertices],
                "triangles": [list(t) for t in m.triangles],
                "alpha": list(m.material.alpha),
                "scattering": list(m.material.scattering),
            }
            for m in scene.meshes
        ],
        "sources": [
            {
                "source_id": s.source_id,
                "position": [s.position.x_m, s.position.y_m, s.position.z_m],
                "sound_power_db_octaves": list(s.sound_power_db_octaves),
                "delay_ms": s.delay_ms,
            }
            for s in scene.sources
        ],
        "receivers": [
            {
                "receiver_id": r.receiver_id,
                "position": [r.position.x_m, r.position.y_m, r.position.z_m],
            }
            for r in scene.receivers
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix="_pachy_scene.json", delete=False, encoding="utf-8") as tmp:
        json.dump(payload, tmp)
        manifest_path = tmp.name

    try:
        out = _exec_static_runner(client, "pachyderm_scene_runner.py", "run_pachyderm_scene_from_manifest", manifest_path)
    finally:
        if os.path.exists(manifest_path):
            os.remove(manifest_path)

    if not out.get("success", False):
        raise RuntimeError(f"Live Pachyderm 3D simulation failed: {out}")
    out["methodology"] = "PACHYDERM_3D_SIMULATION"
    out["is_3d_ray_tracing"] = True
    return out


def export_acoustics_to_3dm(
    scene: AcousticScene3D,
    output_path: str,
    sim_result: Optional[Simulation3DResult] = None,
    include_room_meshes: bool = True,
    include_heatmap_mesh: bool = True,
    include_reflection_paths: bool = True,
) -> Dict[str, Any]:
    """Export canonical acoustic manifest to an isolated rhino3dm .3dm file in Meters."""
    resolved = _assert_safe_output_path(output_path)
    parent_dir = os.path.dirname(resolved)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    manifest = build_acoustic_render_manifest(
        scene=scene,
        sim_result=sim_result,
        include_room_meshes=include_room_meshes,
        include_heatmap_mesh=include_heatmap_mesh,
        include_reflection_paths=include_reflection_paths,
        save_path=resolved,
    )

    model = rhino3dm.File3dm()
    model.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Meters
    layer_cache: Dict[str, int] = {}

    def _ensure_3dm_layer(full_path: str, rgba: List[int]) -> int:
        if full_path in layer_cache:
            return layer_cache[full_path]
        parts = [p for p in full_path.split("::") if p]
        parent_id = None
        running = []
        last_idx = 0
        for idx, part in enumerate(parts):
            running.append(part)
            sub = "::".join(running)
            if sub in layer_cache:
                last_idx = layer_cache[sub]
                parent_id = model.Layers[last_idx].Id
                continue
            lyr = rhino3dm.Layer()
            lyr.Name = part
            if parent_id is not None:
                lyr.ParentLayerId = parent_id
            if idx == len(parts) - 1:
                lyr.Color = (int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3]))
            last_idx = model.Layers.Add(lyr)
            parent_id = model.Layers[last_idx].Id
            layer_cache[sub] = last_idx
        return last_idx

    for item in manifest["items"]:
        l_idx = _ensure_3dm_layer(item["layer"], item["color_rgba"])
        attrs = rhino3dm.ObjectAttributes()
        attrs.LayerIndex = l_idx
        attrs.Name = item["element_id"]
        rgba = item["color_rgba"]
        attrs.ColorSource = rhino3dm.ObjectColorSource.ColorFromObject
        attrs.ObjectColor = (int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3]))
        attrs.SetUserString("acoustic_managed", "true")
        attrs.SetUserString("acoustic_plan_id", scene.scene_id)
        attrs.SetUserString("acoustic_element_id", item["element_id"])
        attrs.SetUserString("acoustic_category", item["category"])
        attrs.SetUserString("acoustic_hash", item["hash"])

        kind = item["geometry_kind"]
        if kind == "sphere":
            c = item["center"]
            sph = rhino3dm.Sphere(rhino3dm.Point3d(c[0], c[1], c[2]), float(item["radius"]))
            model.Objects.AddBrep(sph.ToBrep(), attrs)
        elif kind == "polyline":
            pts = [rhino3dm.Point3d(p[0], p[1], p[2]) for p in item["points"]]
            model.Objects.AddCurve(rhino3dm.PolylineCurve(pts), attrs)
        elif kind == "mesh":
            m = rhino3dm.Mesh()
            for v in item["vertices"]:
                m.Vertices.Add(float(v[0]), float(v[1]), float(v[2]))
            for tri in item["triangles"]:
                m.Faces.AddFace(int(tri[0]), int(tri[1]), int(tri[2]))
            for vc in item.get("vertex_colors", []):
                m.VertexColors.Add(int(vc[0]), int(vc[1]), int(vc[2]))
            m.Normals.ComputeNormals()
            m.Compact()
            model.Objects.AddMesh(m, attrs)

    ok = model.Write(resolved, 8)
    if not ok:
        raise RuntimeError(f"Failed writing .3dm file '{resolved}'.")
    return {
        "file_path": resolved,
        "total_objects": len(model.Objects),
        "manifest_items": len(manifest["items"]),
    }
