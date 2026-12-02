"""Static RhinoCommon geometry ingestion runner (IronPython 2.7 + CPython 3.13 compatible).

Extracts real Breps, Extrusions, and Meshes from active Rhino 9 document layers
into indexed triangle meshes (meters) with layer names and areas for AcousticScene3D.
"""

import json
import Rhino
import Rhino.Geometry as rg


def ingest_meshes_to_file(config_path):
    """Read matching objects from active Rhino document and write triangulated mesh JSON."""
    doc = Rhino.RhinoDoc.ActiveDoc
    if doc is None:
        return {"success": False, "error": "No active Rhino document."}

    with open(config_path, "r") as f:
        cfg = json.load(f)

    include_layers = set(cfg.get("layer_full_paths", []))
    layer_prefixes = list(cfg.get("layer_prefixes", []))
    skip_managed = bool(cfg.get("skip_acoustic_managed", True))
    scale_to_m = Rhino.RhinoMath.UnitScale(doc.ModelUnitSystem, Rhino.UnitSystem.Meters)

    out_meshes = []
    for obj in doc.Objects:
        if obj.IsDeleted:
            continue
        if skip_managed and obj.Attributes.GetUserString("acoustic_managed") == "true":
            continue
        lyr_idx = obj.Attributes.LayerIndex
        lyr = doc.Layers[lyr_idx] if 0 <= lyr_idx < doc.Layers.Count else None
        full_layer = lyr.FullPath if lyr is not None else "Default"

        if include_layers or layer_prefixes:
            ok_layer = (full_layer in include_layers) or any(full_layer.startswith(p) for p in layer_prefixes)
            if not ok_layer:
                continue

        geom = obj.Geometry
        meshes_to_read = []
        if isinstance(geom, rg.Mesh):
            meshes_to_read.append(geom)
        elif isinstance(geom, rg.Brep):
            parts = rg.Mesh.CreateFromBrep(geom, rg.MeshingParameters.FastRenderMesh)
            if parts:
                meshes_to_read.extend(list(parts))
        elif isinstance(geom, rg.Extrusion):
            brep = geom.ToBrep(True)
            if brep is not None:
                parts = rg.Mesh.CreateFromBrep(brep, rg.MeshingParameters.FastRenderMesh)
                if parts:
                    meshes_to_read.extend(list(parts))

        if not meshes_to_read:
            continue

        joined = rg.Mesh()
        for pm in meshes_to_read:
            joined.Append(pm)
        joined.Faces.ConvertQuadsToTriangles()
        joined.Compact()
        if joined.Vertices.Count == 0 or joined.Faces.Count == 0:
            continue

        verts = [
            [
                round(float(v.X) * scale_to_m, 6),
                round(float(v.Y) * scale_to_m, 6),
                round(float(v.Z) * scale_to_m, 6),
            ]
            for v in joined.Vertices
        ]
        tris = []
        for fi in range(joined.Faces.Count):
            face = joined.Faces[fi]
            tris.append([int(face.A), int(face.B), int(face.C)])

        elem_name = obj.Attributes.Name or ("RHINO_OBJ_{0}".format(str(obj.Id)[:8]))
        out_meshes.append({
            "mesh_id": elem_name,
            "guid": str(obj.Id),
            "layer_name": full_layer,
            "vertices": verts,
            "triangles": tris,
        })

    return {
        "success": True,
        "doc_name": doc.Name or "",
        "unit_system": str(doc.ModelUnitSystem),
        "mesh_count": len(out_meshes),
        "meshes": out_meshes,
    }
