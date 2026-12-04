"""Reproducible performance benchmark comparing PurePythonBVHBackend vs NumPySAHBatchBackend."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    CurvedLayoutConfig,
    SightlineParameters,
    benchmark_ray_backends,
    build_curved_seating_scene,
    evaluate_scene_visibility_3d,
    solve_isocidomal_profile,
)
from sightline.ray_models import RayCastConfig


def main() -> int:
    configs = (
        ("curved_small_4row_80deg", 4, 8.0, 80.0, 1),
        ("curved_medium_8row_100deg", 8, 8.0, 100.0, 2),
        ("curved_large_12row_120deg", 12, 9.0, 120.0, 3),
    )
    print("| Scene | Backend | Meshes | Triangles | Rays | Build (ms) | Cast (ms) | Total (ms) | Speedup | Parity | Max Diff (m) |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|")
    for label, n_rows, d1, sweep, n_aisles in configs:
        params = SightlineParameters(
            num_rows=n_rows,
            first_row_distance_m=d1,
            row_tread_m=0.85,
            stage_height_m=1.0,
            aps_height_above_stage_m=0.10,
            first_row_eye_above_aps_m=0.90,
            eye_height_m=1.12,
            head_top_offset_m=0.10,
            target_c_value_m=0.120,
            staggered=True,
            seat_width_m=0.50,
        )
        study = solve_isocidomal_profile(params)
        scene = build_curved_seating_scene(
            study,
            config=CurvedLayoutConfig(arc_sweep_deg=sweep, num_aisles=n_aisles, aisle_width_m=1.20, include_torso_obstacles=True),
            plan_id=label,
        )
        vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_torsos=True))
        for r in benchmark_ray_backends(scene, vis, scene_label=label):
            print(
                f"| {r.scene_label} | {r.backend_name} | {r.mesh_count} | {r.triangle_count} | {r.ray_count} | "
                f"{r.build_ms:.3f} | {r.cast_ms:.3f} | {r.total_ms:.3f} | {r.speedup_vs_reference:.2f}x | "
                f"{'PASS' if r.parity_passed else 'FAIL'} | {r.max_diff_m:.2e} |"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
