"""Unit tests for vomitory carving and multi-sector custom-axis stadium bowl composition."""

import unittest

from sightline import (
    CurvedLayoutConfig,
    PlayingFieldProfile,
    SeatingLayoutConfig,
    SectorPlacementSpec,
    SightlineParameters,
    VomitoryConfig,
    build_curved_seating_scene,
    build_multi_sector_bowl,
    evaluate_scene_visibility_3d,
    solve_isocidomal_profile,
)
from sightline.ray_models import RayCastConfig


class TestSectorsAndVomitories(unittest.TestCase):
    def _sample_study(self, num_rows: int = 6) -> object:
        params = SightlineParameters(
            num_rows=num_rows,
            first_row_distance_m=8.0,
            row_tread_m=0.85,
            stage_height_m=0.5,
            aps_height_above_stage_m=0.05,
            first_row_eye_above_aps_m=0.95,
            eye_height_m=1.12,
            head_top_offset_m=0.10,
            target_c_value_m=0.120,
            staggered=True,
            seat_width_m=0.50,
        )
        return solve_isocidomal_profile(params)

    def test_vomitory_carving_capacity_ledger_and_visibility(self) -> None:
        study = self._sample_study(num_rows=6)
        cfg = CurvedLayoutConfig(
            arc_sweep_deg=90.0,
            num_aisles=2,
            aisle_width_m=1.20,
            vomitories=(
                VomitoryConfig(aisle_index=1, start_row=3, end_row=5, opening_width_m=2.20),
                VomitoryConfig(aisle_index=2, start_row=3, end_row=5, opening_width_m=2.20),
            ),
        )
        scene = build_curved_seating_scene(study, config=cfg, plan_id="curved_with_voms")
        self.assertTrue(scene.is_geometry_valid, msg=str(scene.geometry_issues))
        self.assertEqual(len(scene.vomitories), 2)
        self.assertTrue(scene.capacity_summary.is_accounting_balanced)
        self.assertGreater(scene.capacity_summary.omitted_seats, 0)
        self.assertIn("vomitory_opening", scene.capacity_summary.omission_breakdown)
        vis = evaluate_scene_visibility_3d(scene, config=RayCastConfig(include_vomitories=True))
        self.assertEqual(vis.total_evaluated_seats, len(scene.seats))
        self.assertGreater(vis.clear_primary_count, 0)

    def test_multi_sector_bowl_rigid_transforms_and_overlap_guard(self) -> None:
        study = self._sample_study(num_rows=4)
        field = PlayingFieldProfile.indoor_basketball_court()
        sectors = (
            SectorPlacementSpec(
                sector_id="NORTH_STAND",
                topology="straight",
                origin_xy=(0.0, 12.0),
                rotation_deg=0.0,
                straight_config=SeatingLayoutConfig(seats_per_bay=5, num_bays=2, aisle_width_m=1.20),
                study=study,
                focal_point_id="FOCAL_CENTER",
            ),
            SectorPlacementSpec(
                sector_id="SOUTH_STAND",
                topology="straight",
                origin_xy=(0.0, -12.0),
                rotation_deg=180.0,
                straight_config=SeatingLayoutConfig(seats_per_bay=5, num_bays=2, aisle_width_m=1.20),
                study=study,
                focal_point_id="FOCAL_CENTER",
            ),
            SectorPlacementSpec(
                sector_id="EAST_CURVE",
                topology="curved",
                origin_xy=(22.0, 0.0),
                rotation_deg=-90.0,
                curved_config=CurvedLayoutConfig(arc_sweep_deg=70.0, num_aisles=1, aisle_width_m=1.20),
                study=study,
                focal_point_id="FOCAL_CENTER",
            ),
        )
        bowl = build_multi_sector_bowl("test_multi_sector_arena", field, sectors)
        self.assertTrue(bowl.is_geometry_valid, msg=str(bowl.geometry_issues))
        self.assertTrue(bowl.capacity_summary.is_accounting_balanced)
        self.assertEqual(bowl.layout_topology, "multi_sector")
        self.assertEqual(len({s.seat_id for s in bowl.seats}), len(bowl.seats))
        vis = evaluate_scene_visibility_3d(bowl, config=RayCastConfig(include_torsos=False))
        self.assertEqual(vis.total_evaluated_seats, len(bowl.seats))
        self.assertGreater(vis.clear_primary_count, 0)

        # Overlapping sector placement must be caught cleanly
        overlapping = (
            sectors[0],
            SectorPlacementSpec(
                sector_id="COLLIDING_STAND",
                topology="straight",
                origin_xy=(0.0, 12.0),
                rotation_deg=0.0,
                straight_config=SeatingLayoutConfig(seats_per_bay=5, num_bays=2, aisle_width_m=1.20),
                study=study,
                focal_point_id="FOCAL_CENTER",
            ),
        )
        bad_bowl = build_multi_sector_bowl("test_overlapping_sectors", field, overlapping)
        self.assertFalse(bad_bowl.is_geometry_valid)


if __name__ == "__main__":
    unittest.main()
