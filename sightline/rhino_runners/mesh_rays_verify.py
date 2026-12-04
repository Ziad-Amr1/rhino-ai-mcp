"""Static RhinoCommon runner using Intersection.MeshRays for Stage 2.2 parity verification."""

import io
import json
import math


def _build_rg_mesh(spec):
    import Rhino.Geometry as rg

    mesh = rg.Mesh()
    for pt in spec["vertices"]:
        mesh.Vertices.Add(float(pt[0]), float(pt[1]), float(pt[2]))
    for tri in spec["triangles"]:
        mesh.Faces.AddFace(int(tri[0]), int(tri[1]), int(tri[2]))
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def run_mesh_rays_from_manifest(manifest_path):
    """Evaluate ray intersections inside live Rhino 9 via Intersection.MeshRays."""
    import Rhino.Geometry as rg
    from Rhino.Geometry.Intersect import Intersection

    with io.open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    t_min_m = float(data["t_min_m"])
    t_max_offset_m = float(data["t_max_offset_m"])
    meshes = data["meshes"]
    rays = data["rays"]

    rg_meshes = [(m["element_id"], m.get("owner_seat_id"), _build_rg_mesh(m)) for m in meshes]

    # Build static mesh excluding per-seat HEAD/TORSO, plus individual seat-owned meshes
    static_combined = rg.Mesh()
    seat_owned = []
    for mid, owner, rmesh in rg_meshes:
        if owner:
            seat_owned.append((mid, owner, rmesh))
        else:
            static_combined.Append(rmesh)

    # Map each unique seat_id to a combined mesh excluding only its own HEAD/TORSO
    per_seat_mesh_cache = {}
    unique_seats = sorted({r["seat_id"] for r in rays})
    for sid in unique_seats:
        combined = rg.Mesh()
        if static_combined.Vertices.Count > 0:
            combined.Append(static_combined)
        for mid, owner, rmesh in seat_owned:
            if owner != sid:
                combined.Append(rmesh)
        combined.Normals.ComputeNormals()
        combined.Compact()
        per_seat_mesh_cache[sid] = combined

    # Evaluate using RhinoCommon Intersection.MeshRays(..., multithreaded=True) per seat group
    results = []
    rays_by_seat = {}
    for r in rays:
        rays_by_seat.setdefault(r["seat_id"], []).append(r)

    for sid, seat_rays in rays_by_seat.items():
        combined_mesh = per_seat_mesh_cache[sid]
        rg_ray_list = []
        limits = []
        for r in seat_rays:
            o = r["origin"]
            t = r["target"]
            dx, dy, dz = t[0] - o[0], t[1] - o[1], t[2] - o[2]
            length = math.sqrt(dx * dx + dy * dy + dz * dz)
            ux, uy, uz = dx / length, dy / length, dz / length
            shifted_origin = rg.Point3d(
                o[0] + ux * t_min_m,
                o[1] + uy * t_min_m,
                o[2] + uz * t_min_m,
            )
            rg_ray_list.append(rg.Ray3d(shifted_origin, rg.Vector3d(ux, uy, uz)))
            limits.append(length - t_max_offset_m - t_min_m)

        if combined_mesh.Vertices.Count == 0:
            hits = [-1.0] * len(rg_ray_list)
        else:
            hits = list(Intersection.MeshRays(combined_mesh, rg_ray_list, True))

        for r, hit_rel, max_rel in zip(seat_rays, hits, limits):
            hit_dist = None
            if hit_rel is not None and 0.0 <= float(hit_rel) <= max_rel:
                hit_dist = float(hit_rel) + t_min_m
            results.append(
                {
                    "element_id": r["element_id"],
                    "seat_id": r["seat_id"],
                    "focal_point_id": r["focal_point_id"],
                    "is_clear_rc": hit_dist is None,
                    "hit_distance_m": hit_dist,
                }
            )

    return {
        "success": True,
        "evaluated_rays": len(results),
        "results": results,
    }
