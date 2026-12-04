"""Static IronPython 2.7 RhinoCommon runner for persistent Phase 2B sightline annotations.

Creates native, editable, persisted Rhino document objects:
  - Organized 4-root / 22-child layer hierarchy (ANALYSIS, DIMENSIONS, ANGLES, ANNOTATIONS)
  - Custom Meters DimensionStyles (Arena_Section_Detail, Arena_Plan_Overview)
  - LinearDimension, AngularDimension, TextEntity, TextDot, Curves, Arcs, Circles, Points
  - Coordinated NamedViews (Top, Perspective, Front, Right)

Objects are tagged with arena_annotation='true', arena_ann_id, and arena_ann_hash so
repeated syncs are strictly idempotent without disturbing bowl geometry (arena_managed='true').
"""

import io
import json


def _ensure_layer_visible(doc, full_path, color_rgba):
    import Rhino
    import System.Drawing

    idx = doc.Layers.FindByFullPath(full_path, -1)
    if idx >= 0:
        lyr = doc.Layers[idx]
        if lyr.IsDeleted:
            pass
        else:
            if color_rgba is not None:
                c = color_rgba
                lyr.Color = System.Drawing.Color.FromArgb(int(c[3]), int(c[0]), int(c[1]), int(c[2]))
            lyr.IsVisible = True
            return idx

    parts = full_path.split("::")
    parent_id = None
    running = []
    curr_idx = -1
    for i, part in enumerate(parts):
        running.append(part)
        curr_path = "::".join(running)
        found = doc.Layers.FindByFullPath(curr_path, -1)
        if found >= 0 and not doc.Layers[found].IsDeleted:
            curr_idx = found
            parent_id = doc.Layers[found].Id
            continue
        layer = Rhino.DocObjects.Layer()
        layer.Name = part
        if parent_id is not None:
            layer.ParentLayerId = parent_id
        c = color_rgba if (i == len(parts) - 1 and color_rgba is not None) else (90, 100, 115, 255)
        layer.Color = System.Drawing.Color.FromArgb(int(c[3]), int(c[0]), int(c[1]), int(c[2]))
        layer.IsVisible = True
        curr_idx = doc.Layers.Add(layer)
        parent_id = doc.Layers[curr_idx].Id
    return curr_idx


def _ensure_dimstyle(doc, name, cfg):
    import Rhino

    ds = doc.DimStyles.FindName(name)
    base = ds if ds is not None else doc.DimStyles.Current
    clone = base.Duplicate()
    clone.Name = name
    clone.DimensionScale = 1.0
    clone.TextHeight = float(cfg.get("text_height", 0.14))
    clone.ArrowLength = float(cfg.get("arrow_length", 0.11))
    clone.ExtensionLineOffset = float(cfg.get("ext_offset", 0.04))
    clone.ExtensionLineExtension = float(cfg.get("ext_extension", 0.06))
    clone.LengthResolution = int(cfg.get("length_resolution", 3))
    clone.AngleResolution = int(cfg.get("angle_resolution", 1))
    clone.DimTextLocation = Rhino.DocObjects.DimensionStyle.TextLocation.AboveDimLine
    clone.TextGap = float(cfg.get("text_gap", 0.04))
    clone.SuppressExtension1 = False
    clone.SuppressExtension2 = False
    if ds is None:
        ds_idx = doc.DimStyles.Add(clone, False)
        return doc.DimStyles[ds_idx]
    doc.DimStyles.Modify(clone, ds.Id, True)
    return doc.DimStyles.FindId(ds.Id)


def _pt3(seq):
    import Rhino.Geometry as rg
    return rg.Point3d(float(seq[0]), float(seq[1]), float(seq[2]))


def _vec3(seq):
    import Rhino.Geometry as rg
    return rg.Vector3d(float(seq[0]), float(seq[1]), float(seq[2]))


def _make_plane(origin, x_dir, y_dir):
    import Rhino.Geometry as rg
    return rg.Plane(_pt3(origin), _vec3(x_dir), _vec3(y_dir))


def run_sync_annotations_from_manifest(manifest_path):
    """Idempotently sync native Rhino 9 annotation objects from a JSON manifest."""
    import Rhino
    import Rhino.Geometry as rg
    import System.Drawing

    doc = Rhino.RhinoDoc.ActiveDoc
    if doc is None:
        return {"success": False, "error": "No active Rhino document."}

    with io.open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    if manifest.get("clear_all_annotations_only"):
        deleted = 0
        for o in list(doc.Objects):
            if (not o.IsDeleted) and o.Attributes.GetUserString("arena_annotation") == "true":
                if doc.Objects.Delete(o.Id, True):
                    deleted += 1
        doc.Views.Redraw()
        return {"success": True, "deleted_count": deleted, "created_count": 0, "unchanged_count": 0}

    # Ensure layer hierarchy
    layer_idx_by_path = {}
    for lspec in manifest.get("layers", []):
        lpath = lspec["path"]
        lcol = lspec.get("color_rgba", [120, 120, 120, 255])
        layer_idx_by_path[lpath] = _ensure_layer_visible(doc, lpath, lcol)

    # Ensure DimensionStyles
    dimstyles = {}
    for ds_name, ds_cfg in manifest.get("dimstyles", {}).items():
        dimstyles[ds_name] = _ensure_dimstyle(doc, ds_name, ds_cfg)

    desired_items = manifest.get("items", [])
    desired_by_id = {it["element_id"]: it for it in desired_items}

    # Scan existing arena_annotation objects
    existing_by_id = {}
    orphan_ids = []
    for o in list(doc.Objects):
        if o.IsDeleted:
            continue
        if o.Attributes.GetUserString("arena_annotation") != "true":
            continue
        eid = o.Attributes.GetUserString("arena_ann_id")
        ehash = o.Attributes.GetUserString("arena_ann_hash")
        if not eid:
            orphan_ids.append(o.Id)
            continue
        existing_by_id.setdefault(eid, []).append((o.Id, ehash))

    delete_guids = list(orphan_ids)
    unchanged_ids = []
    create_items = []

    if manifest.get("clear_existing"):
        for entries in existing_by_id.values():
            for gid, _ in entries:
                delete_guids.append(gid)
        create_items = list(desired_items)
    else:
        for eid, entries in existing_by_id.items():
            target = desired_by_id.get(eid)
            if target is None:
                for gid, _ in entries:
                    delete_guids.append(gid)
            else:
                kept = False
                for gid, old_hash in entries:
                    if (not kept) and old_hash == target["hash"]:
                        kept = True
                        unchanged_ids.append(eid)
                    else:
                        delete_guids.append(gid)
                if not kept:
                    create_items.append(target)
        for it in desired_items:
            if it["element_id"] not in existing_by_id:
                create_items.append(it)

    deleted_count = 0
    for gid in delete_guids:
        if doc.Objects.Delete(gid, True):
            deleted_count += 1

    created_count = 0
    fallbacks = []
    counts_by_kind = {}

    for it in create_items:
        eid = it["element_id"]
        ehash = it["hash"]
        kind = it["kind"]
        lpath = it["layer"]
        lyr_idx = layer_idx_by_path.get(lpath)
        if lyr_idx is None:
            lyr_idx = _ensure_layer_visible(doc, lpath, it.get("color_rgba", [80, 80, 80, 255]))
            layer_idx_by_path[lpath] = lyr_idx

        att = Rhino.DocObjects.ObjectAttributes()
        att.LayerIndex = lyr_idx
        att.Name = eid
        att.SetUserString("arena_annotation", "true")
        att.SetUserString("arena_ann_id", eid)
        att.SetUserString("arena_ann_hash", ehash)
        att.SetUserString("arena_ann_kind", kind)
        if it.get("seat_id"):
            att.SetUserString("arena_seat_id", str(it["seat_id"]))
        if it.get("focus_id"):
            att.SetUserString("arena_focus_id", str(it["focus_id"]))
        if it.get("color_rgba"):
            c = it["color_rgba"]
            att.ColorSource = Rhino.DocObjects.ObjectColorSource.ColorFromObject
            att.ObjectColor = System.Drawing.Color.FromArgb(int(c[3]), int(c[0]), int(c[1]), int(c[2]))
        if it.get("plot_weight_mm") is not None:
            att.PlotWeightSource = Rhino.DocObjects.ObjectPlotWeightSource.PlotWeightFromObject
            att.PlotWeight = float(it["plot_weight_mm"])

        added_id = None
        if kind == "linear_dimension":
            ds = dimstyles.get(it.get("dimstyle", "Arena_Section_Detail")) or doc.DimStyles.Current
            pl = _make_plane(it["plane_origin"], it["plane_x"], it["plane_y"])
            p1 = _pt3(it["p1"])
            p2 = _pt3(it["p2"])
            dim_pt = _pt3(it["dimline_pt"])
            ld = rg.LinearDimension.Create(
                rg.AnnotationType.Aligned, ds, pl, pl.XAxis, p1, p2, dim_pt, 0.0
            )
            if ld is not None:
                if it.get("prefix"):
                    ld.Prefix = str(it["prefix"])
                if it.get("suffix"):
                    ld.Suffix = str(it["suffix"])
                added_id = doc.Objects.AddLinearDimension(ld, att)
            else:
                fallbacks.append({"element_id": eid, "kind": kind, "reason": "LinearDimension.Create returned None"})
                added_id = doc.Objects.AddLine(p1, p2, att)

        elif kind == "angular_dimension":
            ds = dimstyles.get(it.get("dimstyle", "Arena_Section_Detail")) or doc.DimStyles.Current
            pl = _make_plane(it["plane_origin"], it["plane_x"], it["plane_y"])
            apex = _pt3(it["apex"])
            p1 = _pt3(it["p1"])
            p2 = _pt3(it["p2"])
            arc_pt = _pt3(it["arc_pt"])
            ad = rg.AngularDimension.Create(ds, pl, pl.XAxis, apex, p1, p2, arc_pt)
            if ad is not None:
                if it.get("prefix"):
                    ad.Prefix = str(it["prefix"])
                if it.get("suffix"):
                    ad.Suffix = str(it["suffix"])
                added_id = doc.Objects.AddAngularDimension(ad, att)
            else:
                fallbacks.append({"element_id": eid, "kind": kind, "reason": "AngularDimension.Create returned None"})
                added_id = doc.Objects.AddPolyline([p1, apex, p2], att)

        elif kind == "text_entity":
            ds = dimstyles.get(it.get("dimstyle", "Arena_Section_Detail")) or doc.DimStyles.Current
            pl = _make_plane(it["plane_origin"], it["plane_x"], it["plane_y"])
            te = rg.TextEntity.Create(
                str(it["text"]), pl, ds, False, float(it.get("wrap_width", 0.0)), 0.0
            )
            if te is not None:
                te.TextHeight = float(it.get("text_height", 0.14))
                added_id = doc.Objects.AddText(te, att)

        elif kind == "text_dot":
            td = rg.TextDot(str(it["text"]), _pt3(it["point"]))
            td.FontHeight = int(it.get("font_height", 11))
            added_id = doc.Objects.AddTextDot(td, att)

        elif kind == "line":
            added_id = doc.Objects.AddLine(_pt3(it["p1"]), _pt3(it["p2"]), att)

        elif kind == "polyline":
            pts = [_pt3(p) for p in it["points"]]
            added_id = doc.Objects.AddPolyline(pts, att)

        elif kind == "arc":
            pl = _make_plane(it["plane_origin"], it["plane_x"], it["plane_y"])
            arc = rg.Arc(pl, float(it["radius"]), float(it["angle_rad"]))
            added_id = doc.Objects.AddArc(arc, att)

        elif kind == "circle":
            pl = _make_plane(it["plane_origin"], it["plane_x"], it["plane_y"])
            circ = rg.Circle(pl, float(it["radius"]))
            added_id = doc.Objects.AddCircle(circ, att)

        elif kind == "point":
            added_id = doc.Objects.AddPoint(_pt3(it["point"]), att)

        if added_id is not None and str(added_id) != "00000000-0000-0000-0000-000000000000":
            created_count += 1
            counts_by_kind[kind] = counts_by_kind.get(kind, 0) + 1

    # Save named views cleanly if supplied
    named_view_names = []
    nv_specs = manifest.get("named_views", [])
    if nv_specs:
        view = doc.Views.ActiveView
        if view is not None:
            vp = view.ActiveViewport
            orig_cam = rg.Point3d(vp.CameraLocation)
            orig_tgt = rg.Point3d(vp.CameraTarget)
            orig_up = rg.Vector3d(vp.CameraUp)
            orig_par = bool(vp.IsParallelProjection)
            orig_lens = float(vp.Camera35mmLensLength)

            for nv in nv_specs:
                name = str(nv["name"])
                exist_idx = doc.NamedViews.FindByName(name)
                if exist_idx >= 0:
                    doc.NamedViews.Delete(exist_idx)
                if nv.get("parallel"):
                    vp.ChangeToParallelProjection(True)
                else:
                    vp.ChangeToPerspectiveProjection(True, float(nv.get("lens_mm", 28.0)))
                cam = _pt3(nv["cam_xyz"])
                tgt = _pt3(nv["tgt_xyz"])
                vp.SetCameraLocations(tgt, cam)
                if abs(cam.X - tgt.X) + abs(cam.Y - tgt.Y) > 1e-3:
                    vp.CameraUp = rg.Vector3d(0.0, 0.0, 1.0)
                else:
                    vp.CameraUp = rg.Vector3d(0.0, 1.0, 0.0)
                if nv.get("parallel") and nv.get("ortho_half_w") is not None:
                    ow = float(nv["ortho_half_w"])
                    oh = ow * 0.65
                    bb = rg.BoundingBox(
                        rg.Point3d(tgt.X - ow, tgt.Y - ow, tgt.Z - oh),
                        rg.Point3d(tgt.X + ow, tgt.Y + ow, tgt.Z + oh),
                    )
                    vp.ZoomBoundingBox(bb)
                doc.NamedViews.Add(name, vp.Id)
                named_view_names.append(name)

            # Restore original viewport camera cleanly
            if orig_par:
                vp.ChangeToParallelProjection(True)
            else:
                vp.ChangeToPerspectiveProjection(True, orig_lens)
            vp.SetCameraLocations(orig_tgt, orig_cam)
            vp.CameraUp = orig_up

    doc.Views.Redraw()
    managed_total = sum(
        1
        for o in doc.Objects
        if (not o.IsDeleted) and o.Attributes.GetUserString("arena_annotation") == "true"
    )
    return {
        "success": True,
        "plan_id": manifest.get("plan_id", ""),
        "created_count": created_count,
        "deleted_count": deleted_count,
        "unchanged_count": len(unchanged_ids),
        "annotation_total_after": managed_total,
        "counts_by_kind": counts_by_kind,
        "named_views_saved": named_view_names,
        "fallbacks": fallbacks,
    }


def verify_persisted_annotations_in_3dm(manifest_path):
    """Read back a saved .3dm via Rhino.FileIO.File3dm and audit persisted dimensions & text."""
    import math
    import Rhino
    import Rhino.Geometry as rg

    with io.open(manifest_path, "r", encoding="utf-8") as f:
        req = json.load(f)

    file_3dm = str(req["file_3dm_path"])
    f3dm = Rhino.FileIO.File3dm.Read(file_3dm)
    if f3dm is None:
        return {"success": False, "error": "File3dm.Read returned None for " + file_3dm}

    found_dims = {}
    kind_counts = {}
    named_views = [nv.Name for nv in f3dm.AllNamedViews]
    for obj in f3dm.Objects:
        if obj.Attributes.GetUserString("arena_annotation") != "true":
            continue
        eid = obj.Attributes.GetUserString("arena_ann_id")
        kind = obj.Attributes.GetUserString("arena_ann_kind") or "unknown"
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        geom = obj.Geometry
        if isinstance(geom, rg.LinearDimension):
            found_dims[eid] = {
                "kind": "linear_dimension",
                "numeric_value": float(geom.NumericValue),
                "prefix": str(geom.Prefix or ""),
                "suffix": str(geom.Suffix or ""),
            }
        elif isinstance(geom, rg.AngularDimension):
            found_dims[eid] = {
                "kind": "angular_dimension",
                "numeric_value_deg": float(geom.NumericValue * 180.0 / math.pi),
                "prefix": str(geom.Prefix or ""),
                "suffix": str(geom.Suffix or ""),
            }

    unit_sys = str(f3dm.Settings.ModelUnitSystem) if hasattr(f3dm, "Settings") else "Meters"
    f3dm.Dispose()
    return {
        "success": True,
        "file_3dm_path": file_3dm,
        "unit_system": unit_sys,
        "kind_counts": kind_counts,
        "named_views": named_views,
        "persisted_dims": found_dims,
        "total_annotations": sum(kind_counts.values()),
    }
