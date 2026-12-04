"""Offline Rhino .3dm exporter and disposable blank-document builder (Stage 6.1).

Uses installed rhino3dm (OpenNURBS) to serialize SightlineScenePlan and
SceneVisibilityReport into isolated, Meter-unit .3dm models without requiring
live Rhino. Strictly refuses to overwrite protected reference files.
"""

from dataclasses import dataclass, field
import os
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import rhino3dm

from sightline.geometry_models import FocalPointSpec, SightlineScenePlan
from sightline.ray_models import SceneVisibilityReport, TriangleMeshSpec
from sightline.rhino_manifest import (
    PROTECTED_REFERENCE_FILENAMES,
    build_scene_render_manifest,
    compute_item_hash,
)


def assert_safe_output_path(output_path: str) -> str:
    """Resolve output_path and refuse overwriting protected reference filenames."""
    resolved = os.path.abspath(output_path)
    if os.path.basename(resolved).lower() in PROTECTED_REFERENCE_FILENAMES:
        raise PermissionError(
            f"Refusing to write to protected reference file: '{os.path.basename(resolved)}'."
        )
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return resolved


def _rgba(r: int, g: int, b: int, a: int = 255) -> Tuple[int, int, int, int]:
    return (r, g, b, a)


def _compute_item_hash(payload: Mapping[str, Any]) -> str:
    return compute_item_hash(payload)


@dataclass(frozen=True)
class RhinoExportOptions:
    """Configuration for offline .3dm export."""

    layer_prefix: str = "ArenaSightline"
    include_head_obstacles: bool = True
    include_torso_obstacles: bool = True
    include_rays: bool = True
    include_custom_meshes: bool = True


@dataclass(frozen=True)
class RhinoExportManifest:
    """Verified summary of objects and layers written to an isolated .3dm file."""

    file_path: str
    plan_id: str
    unit_system: str
    total_objects: int
    layer_counts: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
    category_counts: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "layer_counts", MappingProxyType(dict(self.layer_counts)))
        object.__setattr__(self, "category_counts", MappingProxyType(dict(self.category_counts)))


def create_blank_meters_3dm(output_path: str) -> str:
    """Create a fresh disposable blank .3dm file configured in Meters (1 mm tol)."""
    resolved = assert_safe_output_path(output_path)
    model = rhino3dm.File3dm()
    model.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Meters
    model.Settings.ModelAbsoluteTolerance = 0.001
    model.Settings.ModelAngleToleranceDegrees = 1.0
    ok = model.Write(resolved, 8)
    if not ok:
        raise RuntimeError(f"Failed to write blank .3dm file to '{resolved}'.")
    return resolved


def _ensure_layer_tree(
    model: rhino3dm.File3dm,
    full_path: str,
    color: Tuple[int, int, int, int],
    cache: Dict[str, int],
) -> int:
    if full_path in cache:
        return cache[full_path]
    parts = full_path.split("::")
    parent_id = None
    running = []
    idx = -1
    for i, part in enumerate(parts):
        running.append(part)
        curr_path = "::".join(running)
        if curr_path in cache:
            idx = cache[curr_path]
            parent_id = model.Layers[idx].Id
            continue
        layer = rhino3dm.Layer()
        layer.Name = part
        if parent_id is not None:
            layer.ParentLayerId = parent_id
        layer.Color = color if i == len(parts) - 1 else _rgba(180, 180, 180)
        idx = model.Layers.Add(layer)
        cache[curr_path] = idx
        parent_id = model.Layers[idx].Id
    return idx


def _make_box_brep(min_pt: Sequence[float], max_pt: Sequence[float]) -> rhino3dm.Brep:
    r_bbox = rhino3dm.BoundingBox(
        rhino3dm.Point3d(float(min_pt[0]), float(min_pt[1]), float(min_pt[2])),
        rhino3dm.Point3d(float(max_pt[0]), float(max_pt[1]), float(max_pt[2])),
    )
    return rhino3dm.Brep.CreateFromBox(rhino3dm.Box(r_bbox))


def _make_mesh_from_coords(vertices: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]) -> rhino3dm.Mesh:
    mesh = rhino3dm.Mesh()
    for pt in vertices:
        mesh.Vertices.Add(float(pt[0]), float(pt[1]), float(pt[2]))
    for tri in triangles:
        mesh.Faces.AddFace(int(tri[0]), int(tri[1]), int(tri[2]))
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def _build_attrs(
    layer_idx: int,
    name: str,
    plan_id: str,
    element_id: str,
    category: str,
    color: Tuple[int, int, int, int],
    item_hash: str,
) -> rhino3dm.ObjectAttributes:
    attrs = rhino3dm.ObjectAttributes()
    attrs.LayerIndex = layer_idx
    attrs.Name = name
    attrs.ColorSource = rhino3dm.ObjectColorSource.ColorFromObject
    attrs.ObjectColor = color
    attrs.SetUserString("arena_managed", "true")
    attrs.SetUserString("arena_plan_id", plan_id)
    attrs.SetUserString("arena_element_id", element_id)
    attrs.SetUserString("arena_category", category)
    attrs.SetUserString("arena_hash", item_hash)
    return attrs


def export_scene_to_3dm(
    scene: SightlineScenePlan,
    output_path: str,
    visibility_report: Optional[SceneVisibilityReport] = None,
    extra_focal_points: Sequence[FocalPointSpec] = (),
    custom_meshes: Sequence[TriangleMeshSpec] = (),
    options: Optional[RhinoExportOptions] = None,
) -> RhinoExportManifest:
    """Serialize a validated SightlineScenePlan (and optional 3D ray results) to an isolated .3dm."""
    resolved = assert_safe_output_path(output_path)
    opts = options if options is not None else RhinoExportOptions()
    manifest = build_scene_render_manifest(
        scene,
        visibility_report=visibility_report,
        extra_focal_points=extra_focal_points,
        custom_meshes=custom_meshes,
        layer_prefix=opts.layer_prefix,
        include_head_obstacles=opts.include_head_obstacles,
        include_torso_obstacles=opts.include_torso_obstacles,
        include_rays=opts.include_rays,
        include_custom_meshes=opts.include_custom_meshes,
    )

    model = rhino3dm.File3dm()
    model.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Meters
    model.Settings.ModelAbsoluteTolerance = float(scene.layout_config.abs_tol_m)
    model.Settings.ModelAngleToleranceDegrees = 1.0

    layer_cache: Dict[str, int] = {}
    layer_counts: Dict[str, int] = {}
    category_counts: Dict[str, int] = {}

    for item in manifest["items"]:
        full_layer = str(item["layer"])
        c = item["color_rgba"]
        color = _rgba(int(c[0]), int(c[1]), int(c[2]), int(c[3]))
        l_idx = _ensure_layer_tree(model, full_layer, color, layer_cache)
        eid = str(item["element_id"])
        cat = str(item["category"])
        attrs = _build_attrs(l_idx, eid, scene.plan_id, eid, cat, color, str(item["hash"]))

        kind = item["geometry_kind"]
        if kind == "box":
            model.Objects.AddBrep(_make_box_brep(item["min"], item["max"]), attrs)
        elif kind == "mesh":
            model.Objects.AddMesh(_make_mesh_from_coords(item["vertices"], item["triangles"]), attrs)
        elif kind == "line":
            p0 = item["start"]
            p1 = item["end"]
            line = rhino3dm.LineCurve(
                rhino3dm.Point3d(float(p0[0]), float(p0[1]), float(p0[2])),
                rhino3dm.Point3d(float(p1[0]), float(p1[1]), float(p1[2])),
            )
            model.Objects.AddCurve(line, attrs)
        elif kind == "point":
            p = item["point"]
            model.Objects.AddPoint(rhino3dm.Point3d(float(p[0]), float(p[1]), float(p[2])), attrs)
        else:
            raise TypeError(f"Unsupported geometry kind in manifest: {kind}")

        layer_counts[full_layer] = layer_counts.get(full_layer, 0) + 1
        category_counts[cat] = category_counts.get(cat, 0) + 1

    ok = model.Write(resolved, 8)
    if not ok:
        raise RuntimeError(f"Failed to write exported .3dm file to '{resolved}'.")

    return RhinoExportManifest(
        file_path=resolved,
        plan_id=scene.plan_id,
        unit_system=scene.unit_system,
        total_objects=len(model.Objects),
        layer_counts=layer_counts,
        category_counts=category_counts,
    )


def inspect_exported_3dm(file_path: str) -> Dict[str, Any]:
    """Read back an exported .3dm via rhino3dm and summarize verified counts & metadata."""
    model = rhino3dm.File3dm.Read(file_path)
    if model is None:
        raise RuntimeError(f"Could not read .3dm file '{file_path}'.")
    layers_by_idx = {lyr.Index: lyr.FullPath for lyr in model.Layers}
    managed = 0
    element_ids: List[str] = []
    items_by_id: Dict[str, Dict[str, str]] = {}
    for obj in model.Objects:
        if obj.Attributes.GetUserString("arena_managed") == "true":
            managed += 1
        eid = obj.Attributes.GetUserString("arena_element_id")
        if eid:
            element_ids.append(eid)
            items_by_id[eid] = {
                "category": obj.Attributes.GetUserString("arena_category") or "",
                "hash": obj.Attributes.GetUserString("arena_hash") or "",
                "layer": layers_by_idx.get(obj.Attributes.LayerIndex, ""),
            }
    return {
        "file_path": os.path.abspath(file_path),
        "unit_system": str(model.Settings.ModelUnitSystem),
        "total_objects": len(model.Objects),
        "managed_objects": managed,
        "layers_count": len(model.Layers),
        "unique_element_ids": len(set(element_ids)),
        "items_by_id": items_by_id,
    }
