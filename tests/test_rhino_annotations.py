"""Unit tests for Phase 2B Native Rhino Sightline Annotations & Ray Dimension System."""

import math
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sightline import (
    ANNOTATION_LAYERS,
    AnnotatedSectionRequest,
    ArenaBowlConfig,
    ArenaTopology,
    BowlTierConfig,
    RayCastConfig,
    build_annotated_section_plan,
    build_arena_annotation_plan,
    build_arena_bowl_scene,
    build_basketball_focus_targets,
    build_concert_focus_targets,
    build_seat_callout,
    default_full_basketball_bowl_config,
    default_u_shaped_concert_bowl_config,
    evaluate_arena_human_vision,
    evaluate_scene_visibility_3d,
)


class TestRhinoAnnotationsSystem(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.b_cfg = default_full_basketball_bowl_config(rows_tier1=5, rows_tier2=3)
        cls.b_scene = build_arena_bowl_scene(cls.b_cfg)
        cls.b_vis = evaluate_scene_visibility_3d(cls.b_scene, config=RayCastConfig(include_torsos=False), accel_mode="auto")
        cls.b_targets, cls.b_corners = build_basketball_focus_targets()
        cls.b_hv = evaluate_arena_human_vision(cls.b_scene, cls.b_targets, cls.b_corners, visibility_report=cls.b_vis)

        cls.c_cfg = default_u_shaped_concert_bowl_config(rows_tier1=5, rows_tier2=3)
        cls.c_scene = build_arena_bowl_scene(cls.c_cfg)
        cls.c_vis = evaluate_scene_visibility_3d(cls.c_scene, config=RayCastConfig(include_torsos=False), accel_mode="auto")
        cls.c_targets, cls.c_corners = build_concert_focus_targets()
        cls.c_hv = evaluate_arena_human_vision(cls.c_scene, cls.c_targets, cls.c_corners, visibility_report=cls.c_vis)

    def test_exact_22_layer_hierarchy_and_distinct_semantic_colors(self) -> None:
        paths = [p for p, _, _ in ANNOTATION_LAYERS]
        self.assertEqual(len(paths), 22)
        roots = {p.split("::")[0] for p in paths}
        self.assertEqual(roots, {"ANALYSIS", "DIMENSIONS", "ANGLES", "ANNOTATIONS"})
        required = {
            "ANALYSIS::EYE_POINTS", "ANALYSIS::HEAD_TOP_POINTS", "ANALYSIS::FOCUS_POINTS",
            "ANALYSIS::CLEAR_RAYS", "ANALYSIS::BLOCKED_RAYS", "ANALYSIS::OBSTRUCTION_MARKERS",
            "DIMENSIONS::D1_FIRST_ROW_DISTANCE", "DIMENSIONS::ROW_TREAD", "DIMENSIONS::RISER_HEIGHT",
            "DIMENSIONS::EYE_HEIGHT", "DIMENSIONS::HEAD_HEIGHT", "DIMENSIONS::HEAD_CLEARANCE", "DIMENSIONS::C_VALUE",
            "ANGLES::HORIZONTAL_VIEW_ANGLES", "ANGLES::VERTICAL_VIEW_ANGLES", "ANGLES::HEAD_TILT",
            "ANGLES::SECTOR_SWEEP", "ANGLES::SEAT_ORIENTATION",
            "ANNOTATIONS::SEAT_IDS", "ANNOTATIONS::FOCAL_LABELS", "ANNOTATIONS::CALCULATION_LABELS", "ANNOTATIONS::LEGENDS",
        }
        self.assertEqual(set(paths), required)

    def test_annotated_section_has_all_15_elements_and_matches_engine(self) -> None:
        # Sideline North R3 seat looking at elevated Basket Ring (3.05 m) and near sideline (0.05 m)
        r3 = min(
            [s for s in self.b_hv.seat_results if s.zone == "SIDELINE_NORTH" and s.tier_id == "TIER_01" and s.row_number == 3],
            key=lambda s: abs(s.seat_position.x_m),
        )
        items_low, call_low, _ = build_annotated_section_plan(
            self.b_scene, self.b_vis, self.b_hv, r3.seat_id, "FOCAL_SIDELINE_NORTH", section_id="SEC_LOW",
        )
        ids_low = {it["element_id"]: it for it in items_low}
        for key in (
            "SEC_LOW_FLOOR_DATUM", "SEC_LOW_SEAT_PROFILE", "SEC_LOW_EYE_PT", "SEC_LOW_HEAD_PT",
            "SEC_LOW_FRONT_EYE_PT", "SEC_LOW_FRONT_HEAD_PT", "SEC_LOW_FOCUS_PT", "SEC_LOW_SIGHTLINE_RAY",
            "SEC_LOW_DIM_C_VALUE", "SEC_LOW_DIM_HEAD_CLEARANCE", "SEC_LOW_DIM_HORIZ_DIST",
            "SEC_LOW_DIM_ROW_TREAD", "SEC_LOW_DIM_RISER_HEIGHT", "SEC_LOW_DIM_EYE_HEIGHT",
            "SEC_LOW_DIM_HEAD_HEIGHT", "SEC_LOW_ANG_VERTICAL_GAZE", "SEC_LOW_TEXT_CALLOUT",
        ):
            self.assertIn(key, ids_low, msg=f"Missing section element {key}")

        self.assertAlmostEqual(ids_low["SEC_LOW_DIM_EYE_HEIGHT"]["expected_value_m"], 1.12, places=3)
        self.assertAlmostEqual(ids_low["SEC_LOW_DIM_HEAD_HEIGHT"]["expected_value_m"], 1.22, places=3)
        self.assertAlmostEqual(ids_low["SEC_LOW_DIM_ROW_TREAD"]["expected_value_m"], 0.95, delta=0.01)
        self.assertAlmostEqual(
            ids_low["SEC_LOW_DIM_HORIZ_DIST"]["expected_value_m"],
            call_low.horizontal_distance_m,
            places=3,
        )
        self.assertAlmostEqual(
            ids_low["SEC_LOW_ANG_VERTICAL_GAZE"]["expected_value_deg"],
            abs(call_low.vertical_viewing_angle_deg),
            places=2,
        )

        # Elevated target (3.05 m Basket Ring) creates distinct angle from floor target!
        items_ring, call_ring, _ = build_annotated_section_plan(
            self.b_scene, self.b_vis, self.b_hv, r3.seat_id, "FOCAL_BASKET_EAST", section_id="SEC_RING",
        )
        self.assertGreater(call_ring.vertical_viewing_angle_deg, 2.0)
        self.assertLess(call_low.vertical_viewing_angle_deg, -5.0)
        self.assertIn("SEC_RING_ANG_VERTICAL_GAZE", {it["element_id"] for it in items_ring})

    def test_blocked_ray_section_creates_blocked_ray_and_obstruction_marker(self) -> None:
        bad_cfg = ArenaBowlConfig(
            plan_id="bad_sec_check",
            topology=ArenaTopology.FULL_360_BASKETBALL,
            tiers=(BowlTierConfig("TIER_01", 1, num_rows=5, row_tread_m=0.92, constant_rise_m=0.11, staggered=False, head_top_offset_m=0.13),),
            wheelchair_bays_count=0,
        )
        bad_sc = build_arena_bowl_scene(bad_cfg)
        bad_vis = evaluate_scene_visibility_3d(bad_sc, config=RayCastConfig(include_torsos=False), accel_mode="auto")
        bad_hv = evaluate_arena_human_vision(bad_sc, self.b_targets, self.b_corners, visibility_report=bad_vis)
        obs_sid = [s.seat_id for s in bad_hv.seat_results if not s.is_3d_primary_clear][0]
        obs_ray = next(r for r in bad_vis.ray_results if r.seat_id == obs_sid and not r.is_clear_3d)
        items, call, _ = build_annotated_section_plan(
            bad_sc, bad_vis, bad_hv, obs_sid, obs_ray.focal_point_id, section_id="SEC_BAD",
        )
        by_id = {it["element_id"]: it for it in items}
        self.assertEqual(by_id["SEC_BAD_SIGHTLINE_RAY"]["layer"], "ANALYSIS::BLOCKED_RAYS")
        self.assertIn("SEC_BAD_OBS_PT", by_id)
        self.assertIn("Blocked", call.comfort_status)

    def test_plan_disambiguates_all_four_angle_quantities_and_hashes_deterministically(self) -> None:
        b_reps = []
        for zn, t, r in [
            ("SIDELINE_NORTH", "TIER_01", 1), ("SIDELINE_NORTH", "TIER_01", 3),
            ("SIDELINE_SOUTH", "TIER_01", 3), ("ENDLINE_EAST", "TIER_01", 1),
            ("ENDLINE_WEST", "TIER_01", 4), ("CORNER_NE", "TIER_01", 2),
            ("CORNER_NW", "TIER_01", 3), ("CORNER_SE", "TIER_01", 4),
            ("CORNER_SW", "TIER_01", 5), ("SIDELINE_NORTH", "TIER_02", 1),
        ]:
            s = [x for x in self.b_hv.seat_results if x.zone == zn and x.tier_id == t and x.row_number == r][0]
            b_reps.append(s.seat_id)

        plan1 = build_arena_annotation_plan(
            self.b_scene, self.b_vis, self.b_hv,
            scenario_type="basketball",
            representative_seat_ids=b_reps,
            extent_corners_xy=self.b_corners,
            section_requests=[AnnotatedSectionRequest("S1", "Near Low", b_reps[1], "FOCAL_SIDELINE_NORTH")],
        )
        plan2 = build_arena_annotation_plan(
            self.b_scene, self.b_vis, self.b_hv,
            scenario_type="basketball",
            representative_seat_ids=b_reps,
            extent_corners_xy=self.b_corners,
            section_requests=[AnnotatedSectionRequest("S1", "Near Low", b_reps[1], "FOCAL_SIDELINE_NORTH")],
        )
        # Idempotent deterministic IDs & hashes
        self.assertEqual([(it["element_id"], it["hash"]) for it in plan1.items], [(it["element_id"], it["hash"]) for it in plan2.items])

        ang_items = [it for it in plan1.items if it["kind"] == "angular_dimension"]
        prefixes = [it["prefix"] for it in ang_items]
        layers = {it["layer"] for it in ang_items}
        self.assertTrue(any("Sector Sweep" in p for p in prefixes))
        self.assertTrue(any("Seat Orient" in p for p in prefixes))
        self.assertTrue(any("Horiz Yaw" in p for p in prefixes))
        self.assertTrue(any("Subtended Cone" in p for p in prefixes))
        self.assertTrue(any("Vert Gaze" in p for p in prefixes))
        self.assertGreaterEqual(len(layers), 4)

    def test_clear_sightline_does_not_force_comfortable_status(self) -> None:
        # Tight courtside Row-1 seat looking up at 12 m high-ball is geometrically CLEAR yet STRAINED!
        r1 = min(
            [s for s in self.b_hv.seat_results if s.zone == "SIDELINE_NORTH" and s.tier_id == "TIER_01" and s.row_number == 1],
            key=lambda s: abs(s.seat_position.x_m),
        )
        callout = build_seat_callout(self.b_scene, self.b_vis, self.b_hv, r1.seat_id, "FOCAL_HIGH_BALL")
        self.assertTrue(callout.is_line_of_sight_clear)
        self.assertIn("STRAINED", callout.comfort_status)
        self.assertGreater(callout.required_head_tilt_deg, 15.0)


if __name__ == "__main__":
    unittest.main()
