"""Runnable end-to-end 3D Acoustics demonstration (offline + live Rhino 9 / Pachyderm 2.7.1.0)."""

import argparse
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from rhino_client import RhinoClient
from acoustics import (
    AMBIENT_NOISE_SPECTRA,
    AcousticReceiverSpec,
    AcousticScene3D,
    AcousticSourceSpec,
    Point3D,
    RayTracingConfig,
    clear_managed_acoustics,
    export_acoustics_to_3dm,
    get_material,
    inspect_live_grasshopper_and_pachyderm,
    make_box_room_meshes,
    make_obstacle_box_mesh,
    run_live_pachyderm_3d_simulation,
    sync_acoustics_to_live_rhino,
    trace_scene_3d,
)


def build_demo_room_scene(plan_id: str = "acoustics_demo_hall_v1") -> AcousticScene3D:
    floor_mat = get_material("TREAT_ENHANCED_CARPET")
    wall_mat = get_material("MAT_LIMESTONE_MASONRY")
    ceil_mat = get_material("MAT_PLASTER_LIME")
    panel_mat = get_material("TREAT_PERF_WOOD_PANELS")

    meshes = make_box_room_meshes(
        18.0,
        14.0,
        8.0,
        materials_by_face={
            "ROOM_FLOOR": floor_mat,
            "ROOM_CEILING": ceil_mat,
            "ROOM_WALL_Y0": wall_mat,
            "ROOM_WALL_Y1": wall_mat,
            "ROOM_WALL_X0": panel_mat,
            "ROOM_WALL_X1": panel_mat,
        },
        origin_min=Point3D(-9.0, -7.0, 0.0),
    ) + (
        make_obstacle_box_mesh(
            "ACOUSTIC_SCREEN_BAFFLE",
            Point3D(-0.3, -2.5, 0.0),
            Point3D(0.3, 2.5, 3.2),
            panel_mat,
            layer_name="Acoustic::Screens",
        ),
    )

    sources = (
        AcousticSourceSpec(
            "SRC_MAIN",
            "Stage Center Talker",
            Point3D(-5.0, 0.0, 1.8),
            sound_power_db_octaves=(72.0, 76.0, 80.0, 84.0, 84.0, 81.0, 77.0, 71.0),
        ),
    )
    receivers = (
        AcousticReceiverSpec("REC_CLEAR_NE", "Clear Front Northeast", Point3D(1.5, 4.5, 1.5), radius_m=0.75, zone="Clear"),
        AcousticReceiverSpec("REC_SHADOW_E", "Shadowed Behind Screen", Point3D(4.5, 0.0, 1.5), radius_m=0.75, zone="Occluded"),
        AcousticReceiverSpec("REC_CLEAR_SE", "Clear Rear Southeast", Point3D(5.5, -4.5, 1.5), radius_m=0.75, zone="Clear"),
    )
    return AcousticScene3D(
        scene_id=plan_id,
        name="Acoustic 3D Demo Hall",
        meshes=meshes,
        sources=sources,
        receivers=receivers,
        ambient_noise_db=AMBIENT_NOISE_SPECTRA["NC30_QUIET"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Acoustics 3D demonstration pipeline.")
    parser.add_argument("--live-rhino", action="store_true", help="Sync & run Pachyderm 2.7.1.0 inside live Rhino 9.")
    parser.add_argument("--keep-live", action="store_true", help="Leave synced acoustic objects in Rhino after demo.")
    parser.add_argument(
        "--out-dir",
        default=os.path.join(_REPO_ROOT, "local-work", "acoustics_demo"),
        help="Output folder for .3dm and viewport captures.",
    )
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    scene = build_demo_room_scene()
    sim = trace_scene_3d(scene, RayTracingConfig(num_rays=800, max_order=25, cutoff_time_s=1.8))
    print(
        f"Pure-Python 3D RayTrace: area={sim.total_surface_area_m2:.1f} m2, "
        f"bounces={sim.total_ray_bounces}, elapsed={sim.elapsed_s:.2f}s"
    )
    for rr in sim.receiver_results:
        assert rr.etc_report is not None
        print(
            f"  {rr.receiver_id}: occluded={rr.direct_occluded_by_source['SRC_MAIN']}, "
            f"SPL(A)={rr.spl_a_dba:.1f} dBA, T30={rr.etc_report.t30_mid_s}, "
            f"C50={rr.etc_report.c50_mid_db:.2f} dB, STI={rr.etc_report.sti_general:.3f}"
        )

    out_3dm = os.path.join(args.out_dir, "acoustics_demo_3d.3dm")
    exp = export_acoustics_to_3dm(scene, out_3dm, sim_result=sim)
    print(f"Offline .3dm exported: {exp['file_path']} ({exp['total_objects']} objects)")

    if args.live_rhino:
        client = RhinoClient(timeout=180.0)
        gh = inspect_live_grasshopper_and_pachyderm(client)
        print(f"Live Rhino {gh['rhino_version']} | PachydermGH components={gh['pachyderm_gh_component_count']}")

        sync1 = sync_acoustics_to_live_rhino(client, scene, sim_result=sim)
        sync2 = sync_acoustics_to_live_rhino(client, scene, sim_result=sim)
        print(
            f"Live Sync #1: created={sync1.created_count}, total={sync1.managed_total_after} | "
            f"Sync #2 (idempotent): created={sync2.created_count}, deleted={sync2.deleted_count}"
        )

        pachy = run_live_pachyderm_3d_simulation(client, scene, ray_count=100, cutoff_time_ms=1000.0)
        print(f"Live Pachyderm 3D SplitRayTracer: polys={pachy['scene_polygons']}, elapsed={pachy['elapsed_s']}s")
        for pr in pachy["receivers"]:
            print(
                f"  [Pachyderm] {pr['receiver_id']}: clear={pr['direct_clear_by_source']}, "
                f"t_min={pr['direct_min_time_s']:.5f}s, T30={pr['t30_mid_s']}, C50={pr['c50_mid_db']:.2f} dB"
            )

        cap = client.capture_viewport(os.path.join(args.out_dir, "acoustics_live_perspective.png"), 1280, 720)
        print(f"Viewport Capture: {cap}")
        if not args.keep_live:
            removed = clear_managed_acoustics(client, scene.scene_id)
            print(f"Cleaned up {removed} live managed objects.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
