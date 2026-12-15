from unittest.mock import patch
import pytest

from gear_optimizer import GearOptimizer


def test_optimize_set_for_target_basic(sample_player, mock_market_cache):
    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
        )

    assert res["status"] == "ok"
    assert res["best_strategy"] is not None
    assert len(res["strategies"]) > 0

    best = res["best_strategy"]
    assert best["is_best_value"] is True
    assert best["avg_dmg_per_hit"] > 0
    assert best["hits_needed"] > 0
    assert 0.0 <= best["eff_dodge"] <= 100.0
    assert 0.0 <= best["eff_armor"] <= 100.0
    assert 0.0 <= best["eff_precision"] <= 100.0


def test_optimize_unbounded_rank_bonus_and_prestige(sample_player, mock_market_cache):
    """Verifies rank bonus > 37.5% and prestige SPs increase damage per hit."""
    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res_base = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
            selected_weapon="sniper",
            selected_ammo="ammo",
            selected_food="steak",
            custom_rank_bonus=37.5,
            custom_prestige=0,
        )
        res_high = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
            selected_weapon="sniper",
            selected_ammo="ammo",
            selected_food="steak",
            custom_rank_bonus=100.0,
            custom_prestige=5,
        )

    assert res_high["best_strategy"]["avg_dmg_per_hit"] > res_base["best_strategy"]["avg_dmg_per_hit"]


def test_optimize_filters_weapon_ammo_food(sample_player, mock_market_cache):
    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
            selected_weapon="tank",
            selected_ammo="heavyAmmo",
            selected_food="cookedFish",
        )

    assert res["status"] == "ok"
    for s in res["strategies"]:
        assert s["ammo_key"] == "heavyAmmo"
        assert s["food_key"] == "cookedFish"
        assert s["slots"]["weapon"]["code"] == "tank"


def test_optimize_locked_saved_build(sample_player, mock_market_cache):
    saved_build = {
        "weapon": "sniper",
        "helmet": "helmet4",
        "chest": "chest4",
        "pants": "pants4",
        "boots": "boots4",
        "gloves": "gloves4",
        "ammo": "ammo",
        "food": "steak",
    }
    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=1_500_000,
            saved_build=saved_build,
            is_build_locked=True,
        )

    assert res["status"] == "ok"
    assert res["is_build_locked"] is True
    assert res["best_strategy"]["is_saved_build"] is True
    assert res["best_strategy"]["weapon"] == "sniper"
    assert res["best_strategy"]["ammo"] == "ammo"
    assert res["best_strategy"]["food"] == "steak"
    assert res["best_strategy"]["hits_needed"] > 0


def test_optimize_uses_cheapest_price_and_stat_filtered_live_offers(sample_player):
    """Verifies GearOptimizer reads cheapest_price/offers and filters live offers by min roll."""
    cache_with_cheapest_price = {
        "items": {
            "rifle": {"cheapest_price": 19.5},
            "sniper": {"cheapest_price": 55.0},
            "helmet4": {
                "cheapest_price": 46.0,
                "offers": [
                    {"price": 46.0, "skills": {"criticalDamages": 71}},
                    {"price": 50.98, "skills": {"criticalDamages": 80}},
                ],
            },
            "chest4": {"cheapest_price": 48.0},
            "pants4": {"cheapest_price": 49.0},
            "boots4": {"cheapest_price": 44.0},
            "gloves4": {"cheapest_price": 45.0},
        },
        "consumables": {
            "cookedFish": 7.85,
            "steak": 3.05,
            "lightAmmo": 0.20,
            "ammo": 0.84,
            "heavyAmmo": 3.08,
            "cocain": 34.80,
        },
    }

    class DummyMarketApp:
        latest_market_offers = {
            "helmet4": [
                {"price": 46.0, "item": {"skills": {"criticalDamages": 71}}},
                {"price": 50.98, "item": {"skills": {"criticalDamages": 78}}},
            ]
        }

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=cache_with_cheapest_price):
        res = GearOptimizer(market_app=DummyMarketApp()).optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
            selected_weapon="rifle",
        )

    assert res["status"] == "ok"
    best = res["best_strategy"]
    assert best["slots"]["weapon"]["price"] == 19.5
    if best["slots"]["helmet"]["code"] == "helmet4":
        assert best["slots"]["helmet"]["price"] == 50.98


def test_saved_build_refreshes_equipment_prices(sample_player):
    """Verifies locked/saved builds refresh stale equipment unit_price from live market offers."""
    cache = {
        "items": {
            "helmet4": {
                "cheapest_price": 46.0,
                "offers": [
                    {"price": 46.0, "skills": {"criticalDamages": 71}},
                    {"price": 50.98, "skills": {"criticalDamages": 80}},
                ],
            },
        },
        "consumables": {"cookedFish": 7.85, "lightAmmo": 0.20, "cocain": 34.80},
    }
    saved_build = {
        "strategy_key": "opt_rifle_4_4_2_lightAmmo_cookedFish",
        "label": "🔥 Гвинтівка T3 · Гібрид",
        "avg_dmg_per_hit": 5200.0,
        "hp_cost_per_hit": 20.0,
        "eff_dodge": 50.0,
        "eff_armor": 30.0,
        "eff_precision": 1.0,
        "ammo_key": "lightAmmo",
        "food_key": "cookedFish",
        "build_slots": [
            {"slot": "helmet", "item_code": "helmet4", "unit_price": 47.2, "qty_needed": 2, "total_price": 94.4},
        ],
    }

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=cache):
        res = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=2_000_000,
            saved_build=saved_build,
            is_build_locked=True,
        )

    assert res["status"] == "ok"
    helmet_slot = next(s for s in res["best_strategy"]["build_slots"] if s["slot"] == "helmet")
    assert helmet_slot["unit_price"] == 50.98
    assert helmet_slot["total_price"] == round(50.98 * helmet_slot["qty_needed"], 2)


def test_saved_build_recalculates_on_battle_bonus_change_and_tracks_progress(sample_player, mock_market_cache):
    """Verifies saved build recalculates damage/hits when battle bonus changes and computes build progress."""
    player_with_progress = dict(sample_player)
    player_with_progress["today_damage"] = 1_100_000.0

    saved_build = {
        "strategy_key": "opt_sniper_4_4_4_ammo_steak",
        "label": "🔥 Снайперка T4 · Гібрид",
        "avg_dmg_per_hit": 9000.0,
        "hp_cost_per_hit": 20.0,
        "ammo_key": "ammo",
        "food_key": "steak",
        "initial_target_damage": 2_000_000.0,
        "initial_today_damage": 100_000.0,
        "sol_meta": {
            "w_code": "sniper", "h_code": "helmet4", "c_code": "chest4",
            "p_code": "pants4", "b_code": "boots4", "g_code": "gloves4",
            "w_tier": 4, "h_tier": 4, "c_tier": 4, "p_tier": 4, "b_tier": 4, "g_tier": 4,
        },
        "build_slots": [
            {"slot": "weapon", "item_code": "sniper", "unit_price": 42.0, "qty_needed": 2, "total_price": 84.0},
            {"slot": "helmet", "item_code": "helmet4", "unit_price": 45.0, "qty_needed": 1, "total_price": 45.0},
            {"slot": "chest", "item_code": "chest4", "unit_price": 43.0, "qty_needed": 1, "total_price": 43.0},
            {"slot": "pants", "item_code": "pants4", "unit_price": 44.0, "qty_needed": 1, "total_price": 44.0},
            {"slot": "boots", "item_code": "boots4", "unit_price": 41.0, "qty_needed": 1, "total_price": 41.0},
            {"slot": "gloves", "item_code": "gloves4", "unit_price": 42.0, "qty_needed": 1, "total_price": 42.0},
        ],
    }

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res_80 = GearOptimizer().optimize_set_for_target(
            player_with_progress,
            target_damage=2_000_000.0,
            battle_bonus=80.0,
            saved_build=saved_build,
            is_build_locked=True,
        )
        res_65 = GearOptimizer().optimize_set_for_target(
            player_with_progress,
            target_damage=2_000_000.0,
            battle_bonus=65.0,
            saved_build=saved_build,
            is_build_locked=True,
        )

    b80 = res_80["best_strategy"]
    b65 = res_65["best_strategy"]
    assert b80["avg_dmg_per_hit"] > b65["avg_dmg_per_hit"]
    assert b65["hits_needed"] > b80["hits_needed"]
    assert b65["build_planned_damage"] == 1_900_000.0
    assert b65["build_dealt_damage"] == 1_000_000.0
    assert b65["build_progress_pct"] == 52.6


def test_optimize_theoretical_mode_ignores_today_damage_and_active_pill(sample_player, mock_market_cache):
    """Theoretical mode must not fail with UnboundLocalError on pill_status and must ignore today_damage & active pill."""
    player = dict(sample_player)
    player["today_damage"] = 1_500_000
    player["pill_status"] = "ACTIVE"
    player["pill_remaining_hours"] = 1.0
    player["health_curr"] = 0.0
    player["hunger_curr"] = 0.0

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            player,
            target_damage=2_000_000,
            custom_health=150.0,
            custom_hunger=7.0,
            theoretical_mode=True,
        )

    assert res["status"] == "ok"
    assert res["is_build_locked"] is False
    assert res["player"]["pill_status"] == "READY"
    assert res["player"]["has_active_pill"] is False
    assert res["player"]["pill_remaining_hours"] == 8.0
    assert res["player"]["health_curr"] == 150.0
    assert res["player"]["hunger_curr"] == 7.0
    assert res["target"]["today_damage"] == 0
    assert res["target"]["deficit_damage"] == 2_000_000


def test_evaluate_equipped_set_computes_max_damage_for_equipped_gear(sample_player, mock_market_cache):
    """Evaluating equipped set computes max damage from equipped skills, HP, and hunger with 0 gear cost."""
    player = dict(sample_player)
    player["equipped_weapon_atk"] = 180.0  # includes overflow=60 from clan_analyzer
    player["equipped_armor"] = 50.0
    player["equipped_dodge"] = 30.0
    player["skills"] = {
        **sample_player["skills"],
        "attack": {"value": 100, "weapon": 120, "overflow": 60},
        "criticalChance": {"value": 10, "weapon": 18},
        "criticalDamages": {"value": 100, "equipment": 80},
        "precision": {"value": 75, "equipment": 25},
        "armor": {"value": 0, "equipment": 50},
        "dodge": {"value": 0, "equipment": 30},
    }

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().evaluate_equipped_set(
            player,
            target_damage=2_000_000,
            selected_ammo="lightAmmo",
            selected_food="cookedFish",
            battle_bonus=80.0,
        )

    assert res["status"] == "ok"
    assert res["check_equipped"] is True
    best = res["best_strategy"]
    assert best["is_check_equipped"] is True
    assert best["max_possible_damage"] > 0
    assert best["hits_needed"] > 0
    assert best["avg_dmg_per_hit"] > 0
    gear_slots = [s for s in best["build_slots"] if not s.get("is_consumable")]
    assert len(gear_slots) == 6
    assert all(s["total_price"] == 0.0 and s["already_equipped"] is True for s in gear_slots)
    weapon_slot = next(s for s in gear_slots if s["slot"] == "weapon")
    assert "120" in weapon_slot["stat_badge"]


def test_optimize_level53_mastery_no_double_count_and_level70_override(sample_player, mock_market_cache):
    lvl53_player = dict(sample_player)
    lvl53_player["level"] = 53
    lvl53_player["prestige"] = 1
    lvl53_player["leveling"] = {
        "level": 53,
        "totalSkillPoints": 200,
        "prestigeLevel": 1,
        "masteryMigratedAt": "2026-12-06T16:04:44.569Z",
    }

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res_default = GearOptimizer().optimize_set_for_target(
            lvl53_player,
            target_damage=2_000_000,
            selected_weapon="sniper",
            selected_ammo="ammo",
            selected_food="steak",
            custom_prestige=None,
        )
        res_lvl70 = GearOptimizer().optimize_set_for_target(
            lvl53_player,
            target_damage=2_000_000,
            selected_weapon="sniper",
            selected_ammo="ammo",
            selected_food="steak",
            custom_prestige=20,
        )

    assert res_default["player"]["mastery_points"] == 3
    assert res_default["player"]["total_skill_points"] == 200
    assert res_lvl70["player"]["mastery_points"] == 20
    assert res_lvl70["player"]["total_skill_points"] == 200
    assert res_lvl70["best_strategy"]["avg_dmg_per_hit"] > res_default["best_strategy"]["avg_dmg_per_hit"]


def test_simulate_combat_metrics_hand_calculated_damage_armor_and_dodge():
    """Verifies hand-calculated expected damage per hit, armor mitigation, dodge, and armor wear."""
    # Precision = 90 + 20 = 110 -> overflow 10 -> +40 base atk, eff_prec_ratio = 1.0
    # Crit chance = 20 + 30 = 50% (0.50); Crit dmg = 100 + 60 = 160% (1.60)
    # sim_atk = (100 + 120 + 40) * 1.25 (rank) * 1.20 (ammo) * 1.60 (pill) = 260 * 2.4 = 624.0
    # hit_dmg = 624.0 * (1 + 0.50 * 1.60) = 624.0 * 1.80 = 1123.2
    # avg_dmg_per_hit = 1123.2 * 1.84 (84% battle bonus) = 2066.688
    # Armor = 20 + 20 + 20 = 60 -> reduction = 60 / (60 + 32) = 60 / 92 (~0.652174)
    # Dodge = 10 + 30 = 40 -> dodge_fraction = 40 / 80 = 0.50
    # hp_cost_per_hit = max(0.50, 10.0 * (1 - 60/92) * (1 - 0.50)) = 1.7391304
    # hits_per_armor_set = 100 * (1 + 40 / 40) = 200.0
    avg_dmg, hp_cost, armor_hits, dodge_frac, armor_red, eff_prec = GearOptimizer._simulate_combat_metrics(
        base_atk=100.0,
        curr_prec=90.0,
        curr_crit_ch=20.0,
        curr_crit_dmg=100.0,
        curr_armor_stat=20.0,
        curr_dodge_stat=10.0,
        rank_mult=1.25,
        battle_mult=1.84,
        ammo_mult=1.20,
        w_atk=120.0,
        w_crit_ch=30.0,
        h_crit_dmg=60.0,
        g_prec=20.0,
        c_arm=20.0,
        p_arm=20.0,
        b_ddg=30.0,
        pill_mult=1.60,
    )
    assert avg_dmg == pytest.approx(2066.688, rel=1e-5)
    assert hp_cost == pytest.approx(10.0 * (1.0 - 60.0 / 92.0) * 0.50, rel=1e-5)
    assert armor_hits == pytest.approx(200.0, rel=1e-5)
    assert dodge_frac == pytest.approx(0.50, rel=1e-5)
    assert armor_red == pytest.approx(60.0 / 92.0, rel=1e-5)
    assert eff_prec == pytest.approx(1.0, rel=1e-5)


def test_hp_hunger_and_single_tick_regen_clamping(sample_player, mock_market_cache):
    """Verifies custom HP/Hunger and single-tick regen cannot overflow max values."""
    player = dict(sample_player)
    player["health_max"] = 100.0
    player["health_regen"] = 250.0  # Abnormal regen > health_max must clamp to 100.0/tick
    player["hunger_max"] = 8.0
    player["hunger_regen"] = 50.0   # Abnormal regen > hunger_max must clamp to 8.0/tick

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            player,
            target_damage=1_000_000,
            custom_health=999.0,
            custom_hunger=999.0,
            theoretical_mode=True,
        )

    assert res["status"] == "ok"
    assert res["player"]["health_curr"] == 100.0
    assert res["player"]["hunger_curr"] == 8.0
    # 8.0h * clamped 8.0/h + 8.0 = 72.0 max available hunger
    assert res["player"]["available_hunger"] == 72.0


def test_food_hunger_hit_cap_and_total_potential_damage(sample_player, mock_market_cache):
    """Verifies max_possible_damage = max_possible_hits * avg_dmg_per_hit and food cap."""
    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        res = GearOptimizer().optimize_set_for_target(
            sample_player,
            target_damage=500_000,
            selected_weapon="sniper",
            selected_ammo="lightAmmo",
            selected_food="steak",
            theoretical_mode=True,
        )

    best = res["best_strategy"]
    assert best["max_possible_hits"] >= best["hits_needed"]
    assert best["max_possible_damage"] == pytest.approx(
        round(best["max_possible_hits"] * best["avg_dmg_per_hit"], 0), abs=1.0
    )
    assert best["food_units_needed"] <= res["player"]["available_hunger"]


def test_realtime_vs_plan_strategy_session_differences(sample_player, mock_market_cache):
    """Verifies Зараз (realtime) uses live HP/Hunger/pill/deficit while План (theoretical) uses 8h full session."""
    player = dict(sample_player)
    player["pill_status"] = "ACTIVE"
    player["pill_remaining_hours"] = 2.0
    player["today_damage"] = 800_000.0
    player["health_curr"] = 60.0
    player["hunger_curr"] = 3.0

    with patch("gear_optimizer.load_market_cheapest_cache", return_value=mock_market_cache):
        rt = GearOptimizer().optimize_set_for_target(
            player, target_damage=2_000_000, theoretical_mode=False
        )
        plan = GearOptimizer().optimize_set_for_target(
            player, target_damage=2_000_000, custom_health=150.0, custom_hunger=7.0, theoretical_mode=True
        )

    assert rt["player"]["pill_remaining_hours"] == 2.0
    assert rt["player"]["has_active_pill"] is True
    assert rt["target"]["deficit_damage"] == 1_200_000.0
    assert rt["best_strategy"]["pill_cost"] == 0.0

    assert plan["player"]["pill_remaining_hours"] == 8.0
    assert plan["player"]["has_active_pill"] is False
    assert plan["target"]["deficit_damage"] == 2_000_000.0
    assert plan["best_strategy"]["pill_cost"] > 0.0
