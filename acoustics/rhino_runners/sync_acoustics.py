"""Static RhinoCommon acoustic sync runner (IronPython 2.7 + CPython 3.13 compatible).

Deploys acoustic enclosure meshes, sources, receivers, reflection polylines,
and vertex-colored heatmap meshes idempotently with UserString tracking & undo safety.
"""

import json
import os
import Rhino
import Rhino.Geometry as rg
import System
import System.Drawing


PROTECTED_FILENAMES = set(["untitled.3dm", "full script.gh"])


def _ensure_layer(doc, full_path, color_rgba):
    idx = doc.Layers.FindByFullPath(full_path, -1)
    if idx >= 0:
        return idx
    parts = [p for p in full_path.split("::") if p]
    parent_id = System.Guid.Empty
    running = []
    last_idx = -1
    for i, part in enumerate(parts):
        running.append(part)
        sub_path = "::".join(running)
        found = doc.Layers.FindByFullPath(sub_path, -1)
        if found >= 0:
            parent_id = doc.Layers[found].Id
            last_idx = found
            continue
        lyr = Rhino.DocObjects.Layer()
        lyr.Name = part
        if parent_id != System.Guid.Empty:
            lyr.ParentLayerId = parent_id
        if i == len(parts) - 1:
            lyr.Color = System.Drawing.Color.FromArgb(
                int(color_rgba[3]),
                int(color_rgba[0]),
                int(color_rgba[1]),
                int(color_rgba[2]),
            )
        new_idx = doc.Layers.Add(lyr)
        if new_idx < 0:
            raise RuntimeError("Failed creating acoustic layer: {0}".format(sub_path))
        parent_id = doc.Layers[new_idx].Id
        last_idx = new_idx
    return last_idx


def run_sync_from_manifest(manifest_path):
    """Idempotently sync acoustic manifest JSON into active Rhino document."""
    doc = Rhino.RhinoDoc.ActiveDoc
    if doc is None:
        return {"success": False, "error": "No active Rhino document."}

    doc_path = getattr(doc, "Path", None) or ""
    if doc_path and os.path.basename(doc_path).lower() in PROTECTED_FILENAMES:
        return {"success": False, "error": "Refusing protected document: {0}".format(doc_path)}

    with open(manifest_path, "r") as f:
        manifest = json.load(f)

    plan_id = str(manifest["plan_id"])
    policy = manifest.get("safety_policy", {})
    desired_items = list(manifest.get("items", []))
    desired_by_id = {}
    for item in desired_items:
        desired_by_id[item["element_id"]] = item

    # Ensure active doc is in Meters
    if doc.ModelUnitSystem != Rhino.UnitSystem.Meters:
        if policy.get("require_meters_or_empty_convert", False) or policy.get("allow_non_empty_unmanaged", False):
            doc.AdjustModelUnitSystem(Rhino.UnitSystem.Meters, True)

    existing_managed = {}
    unmanaged_count = 0
    for obj in doc.Objects:
        if obj.IsDeleted:
            continue
        attrs = obj.Attributes
        if attrs.GetUserString("acoustic_managed") == "true" and attrs.GetUserString("acoustic_plan_id") == plan_id:
            eid = attrs.GetUserString("acoustic_element_id") or ""
            ehash = attrs.GetUserString("acoustic_hash") or ""
            existing_managed.setdefault(eid, []).append((str(obj.Id), ehash))
        elif attrs.GetUserString("acoustic_managed") != "true":
            unmanaged_count += 1

    if unmanaged_count > 0 and not policy.get("allow_non_empty_unmanaged", False):
        return {
            "success": False,
            "error": "Active document contains {0} unmanaged object(s).".format(unmanaged_count),
            "unmanaged_count": unmanaged_count,
        }

    delete_guids = []
    create_items = []
    unchanged_ids = []

    for eid, entries in existing_managed.items():
        desired = desired_by_id.get(eid)
        if desired is None:
            for gid, _ in entries:
                delete_guids.append(gid)
        else:
            kept = False
            for gid, old_hash in entries:
                if (not kept) and old_hash == desired["hash"]:
                    kept = True
                    unchanged_ids.append(eid)
                else:
                    delete_guids.append(gid)
            if not kept:
                create_items.append(desired)

    for eid, item in desired_by_id.items():
        if eid not in existing_managed:
            create_items.append(item)

    if policy.get("dry_run", False):
        return {
            "success": True,
            "dry_run": True,
            "doc_name": doc.Name or "",
            "unit_system": str(doc.ModelUnitSystem),
            "created_count": len(create_items),
            "deleted_count": len(delete_guids),
            "unchanged_count": len(unchanged_ids),
            "unmanaged_count": unmanaged_count,
            "managed_total_after": len(desired_by_id),
        }

    undo_id = doc.BeginUndoRecord("Arena Acoustics Sync: {0}".format(plan_id))
    created_guids = []
    sync_failed = False
    err_msg = None
    try:
        for gid in delete_guids:
            doc.Objects.Delete(System.Guid(gid), True)

        for item in create_items:
            color = tuple(item["color_rgba"])
            layer_idx = _ensure_layer(doc, item["layer"], color)
            attrs = Rhino.DocObjects.ObjectAttributes()
            attrs.LayerIndex = layer_idx
            attrs.Name = item["element_id"]
            attrs.ColorSource = Rhino.DocObjects.ObjectColorSource.ColorFromObject
            attrs.ObjectColor = System.Drawing.Color.FromArgb(
                int(color[3]), int(color[0]), int(color[1]), int(color[2])
            )
            attrs.SetUserString("acoustic_managed", "true")
            attrs.SetUserString("acoustic_plan_id", plan_id)
            attrs.SetUserString("acoustic_element_id", item["element_id"])
            attrs.SetUserString("acoustic_category", item["category"])
            attrs.SetUserString("acoustic_hash", item["hash"])

            kind = item["geometry_kind"]
            new_guid = System.Guid.Empty
            if kind == "sphere":
                c = item["center"]
                r = float(item["radius"])
                sphere = rg.Sphere(rg.Point3d(c[0], c[1], c[2]), r)
                new_guid = doc.Objects.AddBrep(sphere.ToBrep(), attrs)
            elif kind == "polyline":
                pts = [rg.Point3d(p[0], p[1], p[2]) for p in item["points"]]
                poly = rg.Polyline(pts)
                new_guid = doc.Objects.AddPolyline(poly, attrs)
            elif kind == "mesh":
                mesh = rg.Mesh()
                for v in item["vertices"]:
                    mesh.Vertices.Add(v[0], v[1], v[2])
                for tri in item["triangles"]:
                    mesh.Faces.AddFace(int(tri[0]), int(tri[1]), int(tri[2]))
                for vc in item.get("vertex_colors", []):
                    mesh.VertexColors.Add(int(vc[0]), int(vc[1]), int(vc[2]))
                mesh.Normals.ComputeNormals()
                mesh.Compact()
                new_guid = doc.Objects.AddMesh(mesh, attrs)
            elif kind == "point":
                p = item["point"]
                new_guid = doc.Objects.AddPoint(rg.Point3d(p[0], p[1], p[2]), attrs)

            if new_guid != System.Guid.Empty:
                created_guids.append(str(new_guid))
    except Exception as exc:
        sync_failed = True
        err_msg = str(exc)
    finally:
        if undo_id > 0:
            doc.EndUndoRecord(undo_id)

    if sync_failed:
        rolled_back = bool(doc.Undo()) if undo_id > 0 else False
        if not rolled_back:
            for gid in created_guids:
                doc.Objects.Delete(System.Guid(gid), True)
            rolled_back = True
        doc.Views.Redraw()
        return {
            "success": False,
            "rolled_back": rolled_back,
            "error": err_msg,
            "doc_name": doc.Name or "",
            "unit_system": str(doc.ModelUnitSystem),
        }

    doc.Views.Redraw()
    save_path = manifest.get("save_path")
    saved_to = None
    if save_path:
        if os.path.basename(save_path).lower() in PROTECTED_FILENAMES:
            return {"success": False, "error": "Refusing to save over protected filename."}
        doc.SaveAs(save_path)
        saved_to = save_path

    final_managed = 0
    final_unmanaged = 0
    for obj in doc.Objects:
        if obj.IsDeleted:
            continue
        if obj.Attributes.GetUserString("acoustic_managed") == "true" and obj.Attributes.GetUserString("acoustic_plan_id") == plan_id:
            final_managed += 1
        elif obj.Attributes.GetUserString("acoustic_managed") != "true":
            final_unmanaged += 1

    return {
        "success": True,
        "rolled_back": False,
        "dry_run": False,
        "doc_name": doc.Name or "",
        "doc_path": doc_path,
        "unit_system": str(doc.ModelUnitSystem),
        "created_count": len(create_items),
        "deleted_count": len(delete_guids),
        "unchanged_count": len(unchanged_ids),
        "unmanaged_count": final_unmanaged,
        "managed_total_after": final_managed,
        "saved_to": saved_to,
    }
