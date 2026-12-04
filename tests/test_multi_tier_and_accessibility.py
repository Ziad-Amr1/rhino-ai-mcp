"""Unit tests for multi-tier overhangs, FIFA/UEFA high-ball lines, wheelchair super-risers & standing crowd."""

import unittest

from sightline import (
    CurvedLayoutConfig,
    SightlineParameters,
    StandingScenarioConfig,
    TierSpec,
    ValidationCategory,
    WheelchairBayConfig,
    attach_wheelchair_bays,
    build_curved_arena_fixture,
    build_multi_tier_scene,
    compute_wheelchair_super_riser_m,
    evaluate_multi_tier_sightlines,
    evaluate_standing_crowd_visibility,
    solve_isocidomal_profile,
)


class TestMultiTierAndAccessibility(unittest.TestCase):
    def _tier_study(self, num_rows: int = 5, d1: float = 8.0, e1: float = 0.90, c_val: float = 0.120):
        return solve_isocidomal_profile(
            SightlineParameters(
                num_rows=num_rows,
                first_row_distance_m=d1,
                row_tread_m=0.85,
                stage_height_m=1.00,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=e1,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=c_val,
                staggered=False,
                seat_width_m=0.50,
            )
        )

    def test_multi_tier_valid_high_ball_and_low_overhang_clash(self) -> None:
        s1 = self._tier_study(num_rows=6, d1=8.0, e1=0.90, c_val=0.120)
        s2_high = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=4,
                first_row_distance_m=12.5,
                row_tread_m=1.15,
                stage_height_m=1.00,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=5.30,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.160,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        s2_low = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=4,
                first_row_distance_m=10.5,
                row_tread_m=0.90,
                stage_height_m=1.00,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=3.20,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.080,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        cfg1 = CurvedLayoutConfig(arc_sweep_deg=80.0, num_aisles=2, aisle_width_m=1.20)
        cfg2 = CurvedLayoutConfig(arc_sweep_deg=80.0, num_aisles=2, aisle_width_m=1.20, tier_id="TIER_02", tier_index=2)

        # High clearance Tier 2 (elevated naturally via Phase 1): primary & high-ball clear with zero OVERHANG_CLASH
        good_scene = build_multi_tier_scene(
            "two_tier_good",
            tiers=(
                TierSpec("TIER_01", 1, s1, cfg1),
                TierSpec("TIER_02", 2, s2_high, cfg2, fascia_height_m=0.25, balcony_railing_height_m=0.35),
            ),
            include_high_ball_focals=True,
        )
        self.assertTrue(good_scene.is_geometry_valid, msg=str(good_scene.geometry_issues))
        self.assertEqual(len(good_scene.overhang_soffits), 1)
        rep, mt_sum = evaluate_multi_tier_sightlines(good_scene)
        self.assertEqual(mt_sum.per_tier_primary_clear["TIER_01"][0], mt_sum.per_tier_primary_clear["TIER_01"][1])
        self.assertEqual(mt_sum.per_tier_primary_clear["TIER_02"][0], mt_sum.per_tier_primary_clear["TIER_02"][1])
        self.assertEqual(len(mt_sum.overhang_blocked_primary_seat_ids), 0)
        self.assertEqual(rep.clear_primary_count, rep.total_evaluated_seats)

        # Low Tier 2 (e1=2.20 m): triggers OVERHANG_CLASH + high-ball blockage on rear TIER_01 seats!
        low_scene = build_multi_tier_scene(
            "two_tier_low_clash",
            tiers=(
                TierSpec("TIER_01", 1, s1, cfg1),
                TierSpec("TIER_02", 2, s2_low, cfg2, fascia_height_m=0.25, balcony_railing_height_m=0.35),
            ),
            include_high_ball_focals=True,
        )
        self.assertFalse(low_scene.is_geometry_valid)
        self.assertIn(ValidationCategory.OVERHANG_CLASH, {i.category for i in low_scene.geometry_issues})
        _, low_mt_sum = evaluate_multi_tier_sightlines(low_scene)
        self.assertGreater(len(low_mt_sum.all_overhang_blocked_seat_ids), 0)

    def test_wheelchair_super_riser_and_standing_crowd_comparison(self) -> None:
        z_deck, super_riser = compute_wheelchair_super_riser_m(
            d_wheelchair_m=12.0,
            d_ahead_m=11.0,
            floor_ahead_z_m=1.80,
            base_row_floor_z_m=2.10,
            aps_z_m=1.10,
            standing_head_crown_above_floor_m=1.82,
            wheelchair_eye_above_deck_m=1.20,
            target_c_value_m=0.120,
        )
        self.assertGreater(super_riser, 0.30)
        self.assertAlmostEqual(z_deck, 2.10 + super_riser, places=6)

        base_scene = build_curved_arena_fixture(
            num_rows=5,
            arc_sweep_deg=70.0,
            num_aisles=2,
            staggered=False,
            target_c_value_m=0.120,
            plan_id="wc_standing_test",
        )
        wc_scene = attach_wheelchair_bays(
            base_scene,
            configs=(
                WheelchairBayConfig(
                    row_number=4,
                    bay_index=2,
                    deck_width_m=1.40,
                    deck_depth_m=1.40,
                    target_c_value_m=0.120,
                ),
            ),
        )
        self.assertEqual(len(wc_scene.wheelchair_bays), 1)
        cmp_res = evaluate_standing_crowd_visibility(
            wc_scene,
            standing_cfg=StandingScenarioConfig(standing_eye_delta_m=0.58),
        )
        # Normal seated rows lose visibility behind standing crowd, while super-riser WC bay stays clear!
        self.assertGreater(cmp_res.seated_clear_count, cmp_res.standing_clear_count)
        self.assertTrue(cmp_res.wheelchair_clear_under_standing)
        self.assertEqual(len(cmp_res.wheelchair_bay_blocked_ids), 0)

    def test_multi_tier_outer_egress_rejection_and_auto_aisle_fix(self) -> None:
        s1 = self._tier_study(num_rows=6, d1=8.0, e1=0.90, c_val=0.120)
        s2 = solve_isocidomal_profile(
            SightlineParameters(
                num_rows=4,
                first_row_distance_m=12.5,
                row_tread_m=1.15,
                stage_height_m=1.00,
                aps_height_above_stage_m=0.10,
                first_row_eye_above_aps_m=5.30,
                eye_height_m=1.12,
                head_top_offset_m=0.10,
                target_c_value_m=0.160,
                staggered=False,
                seat_width_m=0.50,
            )
        )
        cfg1 = CurvedLayoutConfig(arc_sweep_deg=90.0, num_aisles=2, aisle_width_m=1.20)
        bad_tier2 = build_multi_tier_scene(
            "bad_2aisle_tier2",
            tiers=(
                TierSpec("TIER_01", 1, s1, cfg1),
                TierSpec("TIER_02", 2, s2, CurvedLayoutConfig(arc_sweep_deg=90.0, num_aisles=2, aisle_width_m=1.20)),
            ),
        )
        self.assertFalse(bad_tier2.is_geometry_valid)
        self.assertIn(ValidationCategory.EGRESS_VIOLATION, {i.category for i in bad_tier2.geometry_issues})

        fixed_tier2 = build_multi_tier_scene(
            "fixed_auto_aisle_tier2",
            tiers=(
                TierSpec("TIER_01", 1, s1, cfg1),
                TierSpec("TIER_02", 2, s2, CurvedLayoutConfig(arc_sweep_deg=90.0, num_aisles=None, aisle_width_m=1.20)),
            ),
        )
        self.assertTrue(fixed_tier2.is_geometry_valid, msg=str(fixed_tier2.geometry_issues))
        self.assertEqual(sum(1 for a in fixed_tier2.aisles if a.tier_id == "TIER_02"), 3)


if __name__ == "__main__":
    unittest.main()
