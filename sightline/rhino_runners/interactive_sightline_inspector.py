"""Interactive Rhino 9 Sightline Inspector Script (Phase 2B).

Run inside Rhino 9 (`_-RunPythonScript ".../sightline/rhino_runners/interactive_sightline_inspector.py"`)
to interactively:
  - Pick an arena seat ID from the active document
  - Pick a focus point ID (or toggle ANALYSIS / DIMENSIONS / ANGLES / ANNOTATIONS layers)
  - Switch between Plan (Top), Section, and Perspective views cleanly
  - Clear or highlight selected seat annotations idempotently without duplicate objects
"""

import Rhino
import Rhino.Geometry as rg
import rhinoscriptsyntax as rs


def _list_annotated_seats(doc):
    seats = {}
    focals = {}
    for o in doc.Objects:
        if o.IsDeleted:
            continue
        eid = o.Attributes.GetUserString("arena_element_id") or o.Attributes.Name or ""
        lyr = doc.Layers[o.Attributes.LayerIndex].FullPath or ""
        if "05_Seats" in lyr and eid.startswith("SEAT_"):
            sid = eid[5:]
            bb = o.Geometry.GetBoundingBox(True)
            if bb.IsValid:
                seats[sid] = bb.Center
        elif "FocalPoints" in lyr and eid.startswith("FOCAL_"):
            bb = o.Geometry.GetBoundingBox(True)
            if bb.IsValid:
                focals[eid] = bb.Center
        if o.Attributes.GetUserString("arena_annotation") == "true":
            sid = o.Attributes.GetUserString("arena_seat_id")
            fid = o.Attributes.GetUserString("arena_focus_id")
            if sid and sid not in seats:
                bb = o.Geometry.GetBoundingBox(True)
                if bb.IsValid:
                    seats[sid] = bb.Center
            if fid and fid not in focals:
                bb = o.Geometry.GetBoundingBox(True)
                if bb.IsValid:
                    focals[fid] = bb.Center
    return seats, focals


def run_interactive_inspector():
    doc = Rhino.RhinoDoc.ActiveDoc
    if doc is None:
        return

    action = rs.ListBox(
        [
            "Inspect Seat + Focus (Plan / Section / Perspective)",
            "Switch Named View (Top / Perspective / Front / Right)",
            "Toggle Layer Group Visibility (ANALYSIS / DIMENSIONS / ANGLES / ANNOTATIONS)",
            "Clear Active Sightline Highlight",
        ],
        "Choose Interactive Sightline Inspector Action",
        "Phase 2B Sightline Inspector",
    )
    if not action:
        return

    if action.startswith("Switch Named View"):
        nv_names = [nv.Name for nv in doc.NamedViews]
        if not nv_names:
            rs.MessageBox("No Phase 2B NamedViews saved in this document.", 0, "Inspector")
            return
        picked_nv = rs.ListBox(nv_names, "Select Coordinated View", "Named Views")
        if picked_nv:
            idx = doc.NamedViews.FindByName(picked_nv)
            if idx >= 0 and doc.Views.ActiveView is not None:
                doc.NamedViews.Restore(idx, doc.Views.ActiveView.ActiveViewport)
                doc.Views.Redraw()
        return

    if action.startswith("Toggle Layer Group"):
        cats = ["ANALYSIS", "DIMENSIONS", "ANGLES", "ANNOTATIONS", "ALL ON", "SECTION ONLY"]
        pick = rs.ListBox(cats, "Select Category to Toggle", "Layer Visibility")
        if not pick:
            return
        for lyr in doc.Layers:
            if lyr.IsDeleted:
                continue
            fp = lyr.FullPath or lyr.Name
            if pick == "ALL ON":
                if any(fp.startswith(r) for r in ("ANALYSIS", "DIMENSIONS", "ANGLES", "ANNOTATIONS")):
                    lyr.IsVisible = True
            elif pick == "SECTION ONLY":
                if fp.startswith("ANGLES::SECTOR") or fp.startswith("ANGLES::SEAT_ORIENTATION"):
                    lyr.IsVisible = False
                elif any(fp.startswith(r) for r in ("ANALYSIS", "DIMENSIONS", "ANGLES", "ANNOTATIONS")):
                    lyr.IsVisible = True
            elif fp.startswith(pick):
                lyr.IsVisible = not lyr.IsVisible
        doc.Views.Redraw()
        return

    if action.startswith("Clear"):
        for o in list(doc.Objects):
            if (not o.IsDeleted) and o.Attributes.GetUserString("interactive_pick") == "true":
                doc.Objects.Delete(o.Id, True)
        doc.Views.Redraw()
        return

    seats, focals = _list_annotated_seats(doc)
    if not seats or not focals:
        rs.MessageBox("Open an annotated Basketball or Concert .3dm first.", 0, "Inspector")
        return

    seat_id = rs.ListBox(sorted(seats.keys()), "Select Seat ID", "Seat Selector")
    if not seat_id:
        return
    focus_id = rs.ListBox(sorted(focals.keys()), "Select Focus Target ID", "Focus Selector")
    if not focus_id:
        return
    vmode = rs.ListBox(["Plan (Top)", "Section (Side)", "Perspective"], "Choose Camera View", "View Mode") or "Perspective"

    for o in list(doc.Objects):
        if (not o.IsDeleted) and o.Attributes.GetUserString("interactive_pick") == "true":
            doc.Objects.Delete(o.Id, True)

    s_pt = seats[seat_id]
    f_pt = focals[focus_id]
    eye_pt = rg.Point3d(s_pt.X, s_pt.Y, s_pt.Z + 0.67)
    att = Rhino.DocObjects.ObjectAttributes()
    att.SetUserString("interactive_pick", "true")
    doc.Objects.AddLine(eye_pt, f_pt, att)
    doc.Objects.AddTextDot(seat_id + " -> " + focus_id, rg.Point3d(eye_pt.X, eye_pt.Y, eye_pt.Z + 0.35), att)

    vp = doc.Views.ActiveView.ActiveViewport
    if vmode.startswith("Plan"):
        vp.ChangeToParallelProjection(True)
        mid = rg.Point3d(0.5 * (eye_pt.X + f_pt.X), 0.5 * (eye_pt.Y + f_pt.Y), 0.0)
        vp.SetCameraLocations(mid, rg.Point3d(mid.X, mid.Y, 45.0))
        vp.CameraUp = rg.Vector3d(0.0, 1.0, 0.0)
    elif vmode.startswith("Section"):
        vp.ChangeToParallelProjection(True)
        dx, dy = f_pt.X - eye_pt.X, f_pt.Y - eye_pt.Y
        d = max(1e-3, (dx * dx + dy * dy) ** 0.5)
        nrm = rg.Vector3d(dy / d, -dx / d, 0.0)
        mid = rg.Point3d(0.5 * (eye_pt.X + f_pt.X), 0.5 * (eye_pt.Y + f_pt.Y), 0.5 * (eye_pt.Z + f_pt.Z))
        vp.SetCameraLocations(mid, mid + nrm * max(16.0, d))
        vp.CameraUp = rg.Vector3d(0.0, 0.0, 1.0)
    else:
        vp.ChangeToPerspectiveProjection(True, 28.0)
        vp.SetCameraLocations(f_pt, rg.Point3d(eye_pt.X, eye_pt.Y, eye_pt.Z + 0.4))
        vp.CameraUp = rg.Vector3d(0.0, 0.0, 1.0)
    doc.Views.Redraw()


if __name__ == "__main__":
    run_interactive_inspector()
