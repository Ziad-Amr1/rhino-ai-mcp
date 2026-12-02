"""Static live Pachyderm 2.7.1.0 3D simulation runner inside Rhino 9 (IronPython/CPython compatible).

Executes real Polygon_Scene, Direct_Sound, SplitRayTracer, and AcousticalMath
over real 3D triangle mesh geometry inside active Rhino 9.
"""

import json
import math
import time
import clr
import System

clr.AddReference("Pachyderm_Acoustic_Universal")
clr.AddReference("Hare")
import Hare.Geometry as hg
import Pachyderm_Acoustic as pa
import Pachyderm_Acoustic.Environment as pe
from Pachyderm_Acoustic.Utilities import AcousticalMath


def _is_finite(val):
    return not (math.isnan(val) or math.isinf(val))


def run_pachyderm_scene_from_manifest(manifest_path):
    """Execute genuine Pachyderm Direct_Sound + SplitRayTracer on 3D mesh scene JSON."""
    t_start = time.time()
    with open(manifest_path, "r") as f:
        data = json.load(f)

    mesh_specs = list(data.get("meshes", []))
    sources = list(data.get("sources", []))
    receivers = list(data.get("receivers", []))
    if not mesh_specs or not sources or not receivers:
        return {"success": False, "error": "Pachyderm manifest requires non-empty meshes, sources, and receivers."}

    temp_c = float(data.get("temperature_c", 20.0))
    rh_pct = float(data.get("relative_humidity_pct", 50.0))
    ray_count = int(data.get("ray_count", 100))
    cutoff_ms = float(data.get("cutoff_time_ms", 1000.0))
    sample_rate = int(data.get("sample_rate_hz", 1000))
    is_order = int(data.get("image_source_order", 1))
    noise_db = list(data.get("ambient_noise_db", [52.0, 46.0, 39.0, 34.0, 30.0, 28.0, 26.0, 24.0]))

    scene = pe.Polygon_Scene(temp_c, rh_pct, 101325.0, 0, False, True)
    n_objs = len(mesh_specs)

    pt_arr2_type = System.Type.GetType("Hare.Geometry.Point[][], Hare")
    pt_arr1_type = System.Type.GetType("Hare.Geometry.Point[], Hare")
    dbl_arr2_type = System.Type.GetType("System.Double[][], System.Private.CoreLib")
    dbl_arr1_type = System.Type.GetType("System.Double[], System.Private.CoreLib")
    vec_arr2_type = System.Type.GetType("Hare.Geometry.Vector[][], Hare")
    vec_arr1_type = System.Type.GetType("Hare.Geometry.Vector[], Hare")
    # IronPython 2.7 (.NET 4.x fallback if mscorlib differs)
    if dbl_arr2_type is None:
        dbl_arr2_type = System.Type.GetType("System.Double[][], mscorlib")
        dbl_arr1_type = System.Type.GetType("System.Double[], mscorlib")

    model_arr = System.Array.CreateInstance(pt_arr2_type, n_objs)
    mat_list = System.Collections.Generic.List[pe.Material]()
    scat_list = System.Collections.Generic.List[pe.Scattering]()
    trans_list = System.Collections.Generic.List[System.Array[System.Double]]()
    is_curved = System.Array[System.Boolean]([False] * n_objs)
    kurv = System.Array.CreateInstance(dbl_arr2_type, n_objs)
    faxes = System.Array.CreateInstance(vec_arr2_type, n_objs)
    trans_zero = System.Array[System.Double]([0.0] * 8)

    for mi, m in enumerate(mesh_specs):
        verts = m["vertices"]
        tris = m["triangles"]
        nt = len(tris)
        poly_arr = System.Array.CreateInstance(pt_arr1_type, nt)
        k_sub = System.Array.CreateInstance(dbl_arr1_type, nt)
        f_sub = System.Array.CreateInstance(vec_arr1_type, nt)
        for ti, tri in enumerate(tris):
            p0 = verts[int(tri[0])]
            p1 = verts[int(tri[1])]
            p2 = verts[int(tri[2])]
            poly_arr[ti] = System.Array[hg.Point]([
                hg.Point(float(p0[0]), float(p0[1]), float(p0[2])),
                hg.Point(float(p1[0]), float(p1[1]), float(p1[2])),
                hg.Point(float(p2[0]), float(p2[1]), float(p2[2])),
            ])
            k_sub[ti] = System.Array[System.Double]([0.0, 0.0])
            f_sub[ti] = System.Array[hg.Vector]([hg.Vector(1.0, 0.0, 0.0), hg.Vector(0.0, 1.0, 0.0)])

        model_arr[mi] = poly_arr
        mat_list.Add(pe.Basic_Material(System.Array[System.Double]([float(x) for x in m["alpha"]])))
        scat_list.Add(pe.Lambert_Scattering(System.Array[System.Double]([float(x) for x in m["scattering"]])))
        trans_list.Add(trans_zero)
        kurv[mi] = k_sub
        faxes[mi] = f_sub

    scene.Construct(model_arr, mat_list, scat_list, trans_list, is_curved, kurv, faxes)
    scene.partition()

    rec_pts = System.Collections.Generic.List[hg.Point]()
    for r in receivers:
        pos = r["position"]
        rec_pts.Add(hg.Point(float(pos[0]), float(pos[1]), float(pos[2])))

    # Evaluate primary source cleanly (and sum multi-source histograms when >1 source)
    oct_range = System.Array[System.Int32]([0, 7])
    n_rec = len(receivers)
    combined_etc = [[[0.0] * int(math.ceil(cutoff_ms / 1000.0 * sample_rate)) for _ in range(8)] for _ in range(n_rec)]
    direct_clear_first = {}
    min_arr_time_by_rec = [999.0] * n_rec

    for s_spec in sources:
        sp = s_spec["position"]
        swl = System.Array[System.Double]([float(x) for x in s_spec["sound_power_db_octaves"]])
        src = pe.GeodesicSource(swl, hg.Point(float(sp[0]), float(sp[1]), float(sp[2])), 0, False)
        rec_bank = pe.Receiver_Bank(rec_pts, src, scene, sample_rate, cutoff_ms, pe.Receiver_Bank.Type.Stationary, False)

        ds = pa.Direct_Sound(src, rec_bank, scene, oct_range, False, False)
        ds.Begin()
        while ds.ThreadState() == System.Threading.ThreadState.Running:
            time.sleep(0.01)
        ds.Combine_ThreadLocal_Results()

        rt = pa.SplitRayTracer(src, rec_bank, scene, cutoff_ms, oct_range, is_order, ray_count, None)
        rt.Begin()
        while rt.ThreadState() == System.Threading.ThreadState.Running:
            time.sleep(0.02)
        rt.Combine_ThreadLocal_Results()
        rt.Conclude_Simulation()

        for ri, r_spec in enumerate(receivers):
            rid = r_spec["receiver_id"]
            is_clear = bool(ds.IsOccluded(ri))
            direct_clear_first.setdefault(rid, {})[s_spec["source_id"]] = is_clear
            t_min = float(ds.Min_Time(ri))
            if t_min < min_arr_time_by_rec[ri]:
                min_arr_time_by_rec[ri] = t_min

            for oct_i in range(8):
                hist = list(rec_bank.GetEnergyHistogram(oct_i, float(s_spec.get("delay_ms", 0.0)), ri))
                buf = combined_etc[ri][oct_i]
                limit = min(len(buf), len(hist))
                for k in range(limit):
                    buf[k] += float(hist[k])

    noise_net = System.Array[System.Double]([float(x) for x in noise_db])
    rec_outputs = []
    for ri, r_spec in enumerate(receivers):
        rid = r_spec["receiver_id"]
        t0 = min_arr_time_by_rec[ri]
        if t0 >= 998.0:
            t0 = 0.0
        idx0 = max(0, int(round(t0 * sample_rate)))

        etc_oct_net = System.Array.CreateInstance(System.Array[System.Double], 8)
        band_out = {}
        bands_hz = (63, 125, 250, 500, 1000, 2000, 4000, 8000)

        for oct_i in range(8):
            arr_full = combined_etc[ri][oct_i]
            arr_net = System.Array[System.Double](arr_full)
            etc_oct_net[oct_i] = arr_net
            trim_slice = arr_full[idx0:] if idx0 < len(arr_full) else arr_full
            if sum(trim_slice) > 0.0:
                sch = AcousticalMath.Schroeder_Integral(System.Array[System.Double](trim_slice))
                t20 = float(AcousticalMath.T_X(sch, 20, sample_rate))
                t30 = float(AcousticalMath.T_X(sch, 30, sample_rate))
                edt = float(AcousticalMath.EarlyDecayTime(sch, sample_rate))
                c50 = float(AcousticalMath.Clarity(arr_net, float(sample_rate), 0.05, float(t0), False))
                c80 = float(AcousticalMath.Clarity(arr_net, float(sample_rate), 0.08, float(t0), False))
                d50 = float(AcousticalMath.Definition(arr_net, float(sample_rate), 0.05, float(t0), False))
            else:
                t20 = float("nan")
                t30 = float("nan")
                edt = float("nan")
                c50 = 0.0
                c80 = 0.0
                d50 = 0.0

            band_out[str(bands_hz[oct_i])] = {
                "t20_s": t20 if _is_finite(t20) else None,
                "t30_s": t30 if _is_finite(t30) else None,
                "edt_s": edt if _is_finite(edt) else None,
                "c50_db": c50,
                "c80_db": c80,
                "d50_pct": d50,
            }

        try:
            sti_arr = list(AcousticalMath.Speech_Transmission_Index(etc_oct_net, 415.0, noise_net, sample_rate))
            sti_val = float(sti_arr[0])
        except Exception:
            sti_val = 0.0

        b500 = band_out["500"]
        b1k = band_out["1000"]
        t30_mid = (
            0.5 * (b500["t30_s"] + b1k["t30_s"])
            if (b500["t30_s"] is not None and b1k["t30_s"] is not None)
            else (b500["t30_s"] or b1k["t30_s"])
        )
        edt_mid = (
            0.5 * (b500["edt_s"] + b1k["edt_s"])
            if (b500["edt_s"] is not None and b1k["edt_s"] is not None)
            else (b500["edt_s"] or b1k["edt_s"])
        )

        rec_outputs.append({
            "receiver_id": rid,
            "direct_clear_by_source": direct_clear_first.get(rid, {}),
            "direct_min_time_s": t0,
            "t30_mid_s": t30_mid,
            "edt_mid_s": edt_mid,
            "c50_mid_db": 0.5 * (b500["c50_db"] + b1k["c50_db"]),
            "c80_mid_db": 0.5 * (b500["c80_db"] + b1k["c80_db"]),
            "d50_mid_pct": 0.5 * (b500["d50_pct"] + b1k["d50_pct"]),
            "sti_general": sti_val,
            "octave_bands": band_out,
        })

    return {
        "success": True,
        "scene_polygons": int(scene.Count()),
        "ray_count_per_source": ray_count,
        "cutoff_time_ms": cutoff_ms,
        "elapsed_s": round(time.time() - t_start, 3),
        "receivers": rec_outputs,
    }
