"""Static RhinoCommon runner for idempotent diff-based live scene synchronization.

Executed inside Rhino 9 UI thread by reading a validated JSON manifest file.
Never touches non-managed user objects or protected reference files.
"""

import io
import json
import os

PROTECTED_FILENAMES = ("untitled.3dm", "full script.gh")


def _ensure_layer(doc, full_path, color_rgba):
    import Rhino
    import System.Drawing

    idx = doc.Layers.FindByFullPath(full_path, -1)
    if idx >= 0:
        return idx

    parts = full_path.split("::")
    parent_id = None
    running = []
    curr_idx = -1
    for i, part in enumerate(parts):
        running.append(part)
        curr_path = "::".join(running)
        found = doc.Layers.FindByFullPath(curr_path, -1)
        if found >= 0:
            curr_idx = found
            parent_id = doc.Layers[found].Id
            continue
        layer = Rhino.DocObjects.Layer()
        layer.Name = part
        if parent_id is not None:
            layer.ParentLayerId = parent_id
        c = color_rgba if i == len(parts) - 1 else (180, 180, 180, 255)
        layer.Color = System.Drawing.Color.FromArgb(int(c[3]), int(c[0]), int(c[1]), int(c[2]))
        curr_idx = doc.Layers.Add(layer)
        parent_id = doc.Layers[curr_idx].Id
    return curr_idx


def run_sync_from_manifest(manifest_path):
    """Synchronize manifest items idempotently into RhinoDoc.ActiveDoc."""
    import Rhino
    import Rhino.Geometry as rg
    import System
    import System.Drawing

    doc = Rhino.RhinoDoc.ActiveDoc
    if doc is None:
        return {"success": False, "error": "No active Rhino document."}

    with io.open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    policy = manifest.get("safety_policy", {})
    doc_path = doc.Path or ""
    doc_name = os.path.basename(doc_path).lower() if doc_path else (doc.Name or "").lower()
    if os.path.basename(doc_path).lower() in PROTECTED_FILENAMES or doc_name in PROTECTED_FILENAMES:
        return {
            "success": False,
            "error": "Refusing to modify protected reference document: {}".format(doc_path or doc_name),
        }

    if policy.get("require_meters", True) and doc.ModelUnitSystem != Rhino.UnitSystem.Meters:
        return {
            "success": False,
            "error": "Active document unit system is {} (expected Meters).".format(doc.ModelUnitSystem),
        }

    plan_id = manifest["plan_id"]
    items = manifest["items"]
    desired_by_id = {item["element_id"]: item for item in items}

    existing_managed = {}
    unmanaged_count = 0
    for obj in doc.Objects:
        if obj.IsDeleted:
            continue
        managed = obj.Attributes.GetUserString("arena_managed") == "true"
        obj_plan = obj.Attributes.GetUserString("arena_plan_id")
        eid = obj.Attributes.GetUserString("arena_element_id")
        if managed and obj_plan == plan_id and eid:
            existing_managed.setdefault(eid, []).append(
                (str(obj.Id), obj.Attributes.GetUserString("arena_hash") or "")
            )
        elif not managed:
            unmanaged_count += 1

    if not policy.get("allow_non_empty_unmanaged", False) and unmanaged_count > 0:
        return {
            "success": False,
            "error": "Active document contains {} unmanaged object(s) and allow_non_empty_unmanaged is False.".format(
                unmanaged_count
            ),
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
            # Keep single exact hash match; delete duplicates or stale hashes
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
            "doc_path": doc_path,
            "unit_system": str(doc.ModelUnitSystem),
            "created_count": len(create_items),
            "deleted_count": len(delete_guids),
            "unchanged_count": len(unchanged_ids),
            "unmanaged_count": unmanaged_count,
            "managed_total_after": len(desired_by_id),
        }

    undo_id = doc.BeginUndoRecord("Arena Sightline Sync: {}".format(plan_id))
    inject_fail_idx = manifest.get("inject_failure_after_create_index")
    created_guids = []
    deleted_backups = []
    sync_failed = False
    err_msg = None
    try:
        for gid in delete_guids:
            guid_obj = System.Guid(gid)
            existing_obj = doc.Objects.FindId(guid_obj)
            if existing_obj is not None:
                geom_dup = existing_obj.Geometry.Duplicate() if existing_obj.Geometry is not None else None
                attrs_dup = existing_obj.Attributes.Duplicate() if existing_obj.Attributes is not None else None
                deleted_backups.append((existing_obj, geom_dup, attrs_dup))
            doc.Objects.Delete(guid_obj, True)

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
            attrs.SetUserString("arena_managed", "true")
            attrs.SetUserString("arena_plan_id", plan_id)
            attrs.SetUserString("arena_element_id", item["element_id"])
            attrs.SetUserString("arena_category", item["category"])
            attrs.SetUserString("arena_hash", item["hash"])

            kind = item["geometry_kind"]
            new_guid = System.Guid.Empty
            if kind == "box":
                bmin = item["min"]
                bmax = item["max"]
                bbox = rg.BoundingBox(
                    rg.Point3d(bmin[0], bmin[1], bmin[2]),
                    rg.Point3d(bmax[0], bmax[1], bmax[2]),
                )
                brep = rg.Brep.CreateFromBox(rg.Box(bbox))
                new_guid = doc.Objects.AddBrep(brep, attrs)
            elif kind == "line":
                p0 = item["start"]
                p1 = item["end"]
                new_guid = doc.Objects.AddLine(
                    rg.Point3d(p0[0], p0[1], p0[2]),
                    rg.Point3d(p1[0], p1[1], p1[2]),
                    attrs,
                )
            elif kind == "point":
                p = item["point"]
                new_guid = doc.Objects.AddPoint(rg.Point3d(p[0], p[1], p[2]), attrs)
            elif kind == "mesh":
                mesh = rg.Mesh()
                for v in item["vertices"]:
                    mesh.Vertices.Add(v[0], v[1], v[2])
                for tri in item["triangles"]:
                    mesh.Faces.AddFace(int(tri[0]), int(tri[1]), int(tri[2]))
                mesh.Normals.ComputeNormals()
                mesh.Compact()
                new_guid = doc.Objects.AddMesh(mesh, attrs)

            if new_guid != System.Guid.Empty:
                created_guids.append(str(new_guid))
            if inject_fail_idx is not None and len(created_guids) >= int(inject_fail_idx):
                raise RuntimeError(
                    "Controlled rollback test failure after creating {} item(s).".format(len(created_guids))
                )
    except Exception as exc:
        sync_failed = True
        err_msg = str(exc)
    finally:
        if undo_id > 0:
            doc.EndUndoRecord(undo_id)

    if sync_failed:
        rolled_back = bool(doc.Undo()) if undo_id > 0 else False
        if not rolled_back:
            # Deterministic fallback when another Rhino script command holds an outer undo scope
            for cg in created_guids:
                doc.Objects.Delete(System.Guid(cg), True)
            for orig_obj, geom_dup, attrs_dup in deleted_backups:
                restored = False
                try:
                    restored = bool(doc.Objects.Undelete(orig_obj))
                except Exception:
                    restored = False
                if (not restored) and geom_dup is not None:
                    if attrs_dup is not None:
                        doc.Objects.Add(geom_dup, attrs_dup)
                    else:
                        doc.Objects.Add(geom_dup)
            rolled_back = True
        doc.Views.Redraw()
        rb_managed = 0
        rb_unmanaged = 0
        for obj in doc.Objects:
            if obj.IsDeleted:
                continue
            if obj.Attributes.GetUserString("arena_managed") == "true" and obj.Attributes.GetUserString("arena_plan_id") == plan_id:
                rb_managed += 1
            elif obj.Attributes.GetUserString("arena_managed") != "true":
                rb_unmanaged += 1
        return {
            "success": False,
            "rolled_back": rolled_back,
            "error": err_msg,
            "dry_run": False,
            "doc_name": doc.Name or "",
            "doc_path": doc_path,
            "unit_system": str(doc.ModelUnitSystem),
            "created_count": 0,
            "deleted_count": 0,
            "unchanged_count": len(unchanged_ids),
            "unmanaged_count": rb_unmanaged,
            "managed_total_after": rb_managed,
            "saved_to": None,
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
        if obj.Attributes.GetUserString("arena_managed") == "true" and obj.Attributes.GetUserString("arena_plan_id") == plan_id:
            final_managed += 1
        elif obj.Attributes.GetUserString("arena_managed") != "true":
            final_unmanaged += 1

    return {
        "success": True,
        "rolled_back": False,
        "dry_run": False,
        "doc_name": doc.Name or "",
        "doc_path": doc_path,
        "unit_system": str(doc.ModelUnitSystem),
        "created_count": len(created_guids),
        "deleted_count": len(delete_guids),
        "unchanged_count": len(unchanged_ids),
        "unmanaged_count": final_unmanaged,
        "managed_total_after": final_managed,
        "saved_to": saved_to,
    }
