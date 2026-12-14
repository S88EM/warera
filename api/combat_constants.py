"""
Shared combat constants, consumable specifications, and helper utilities
used by both CombatDamageCalculator and GearOptimizer.
"""

from typing import Dict, Any, Optional, Tuple

MAX_BASE_SKILL_LEVEL = 50
MAX_CHARACTER_LEVEL = 70
MAX_MASTERY_POINTS = MAX_CHARACTER_LEVEL - MAX_BASE_SKILL_LEVEL  # 20
# Simulation delta per MP when manually overriding mastery in the calculator:
# +2 MP ~ +25 base attack (+1 Attack mastery level), smooth for +1 MP increments.
MASTERY_SIM_ATK_PER_POINT = 12.5

# Consumable food specs: % of character max HP healed per 1 hunger unit
FOOD_SPECS: Dict[str, Dict[str, Any]] = {
    "cookedFish": {"name": "Смажена риба", "hp_pct": 0.20, "default_price": 7.74, "icon": "🐟", "food_multiplier": 3},
    "steak": {"name": "Стейк", "hp_pct": 0.15, "default_price": 3.03, "icon": "🥩", "food_multiplier": 2},
    "fish": {"name": "Сира риба", "hp_pct": 0.12, "default_price": 3.93, "icon": "🎣", "food_multiplier": 1.5},
    "bread": {"name": "Хліб", "hp_pct": 0.10, "default_price": 1.40, "icon": "🍞", "food_multiplier": 1},
}

# Scrap returned when item breaks (1/3 of craft requirement)
# Source: Warera Build Tool (intel.warera.wiki/builder) & Game Crafting Tables
SCRAP_RECOVERY_BY_TIER: Dict[int, int] = {
    0: 0,
    1: 2,    # Grey / Knife (craft: 6 scrap / 3)
    2: 6,    # Green / Gun (craft: 18 scrap / 3)
    3: 18,   # Blue / Rifle / T3 (craft: 54 scrap / 3)
    4: 54,   # Purple / Sniper / T4 (craft: 162 scrap / 3)
    5: 162,  # Gold / Tank / T5 (craft: 486 scrap / 3)
    6: 486,  # Red / Jet / T6 (craft: 1458 scrap / 3)
}

# Ammo specs: bonus attack % and live orderbook benchmark prices
AMMO_SPECS: Dict[str, Dict[str, Any]] = {
    "lightAmmo": {
        "name": "Зелені (Легкі)",
        "code": "lightAmmo",
        "icon": "🟢",
        "badge": "🟢 Зелені (+10%)",
        "bonus_pct": 10.0,
        "default_price": 0.20,
        "tier_affinity": [3, 4],
        "desc": "Найбільш економічні для Снайперки Т4 та щоденних боїв",
    },
    "ammo": {
        "name": "Сині (Стандартні)",
        "code": "ammo",
        "icon": "🔵",
        "badge": "🔵 Сині (+20%)",
        "bonus_pct": 20.0,
        "default_price": 0.83,
        "tier_affinity": [4.5, 5],
        "desc": "Оптимальні для Танка Т5 та збільшеного дамагу",
    },
    "heavyAmmo": {
        "name": "Фіолетові (Важкі)",
        "code": "heavyAmmo",
        "icon": "🟣",
        "badge": "🟣 Фіолетові (+40%)",
        "bonus_pct": 40.0,
        "default_price": 3.07,
        "tier_affinity": [6],
        "desc": "Максимальний урон для Літака Т6 та рекордних планок (7M-10M+)",
    },
}

# Fallback default prices for all gear items if market cache is empty
DEFAULT_MARKET_PRICES: Dict[str, float] = {
    "knife": 2.0, "helmet1": 2.0, "chest1": 2.0, "pants1": 2.0, "boots1": 2.0, "gloves1": 2.0,
    "gun": 7.0, "helmet2": 7.0, "chest2": 7.0, "pants2": 7.0, "boots2": 7.0, "gloves2": 7.0,
    "rifle": 13.6, "helmet3": 13.6, "chest3": 13.6, "pants3": 13.6, "boots3": 13.6, "gloves3": 13.6,
    "sniper": 42.0, "helmet4": 47.2, "chest4": 43.0, "pants4": 43.9, "boots4": 40.9, "gloves4": 42.4,
    "tank": 144.0, "helmet5": 122.0, "chest5": 122.0, "pants5": 122.5, "boots5": 160.0, "gloves5": 155.0,
    "jet": 446.0, "helmet6": 370.0, "chest6": 368.0, "pants6": 370.0, "boots6": 431.0, "gloves6": 415.0,
}

WEAPON_TIERS: Dict[int, Optional[str]] = {
    0: None,
    1: "knife",
    2: "gun",
    3: "rifle",
    4: "sniper",
    5: "tank",
    6: "jet",
}

TIER_NAMES: Dict[int, str] = {
    0: "Без спорядження",
    1: "Т1 Звичайний (Сірий)",
    2: "Т2 Незвичайний (Зелений)",
    3: "Т3 Поліпшений (Синій)",
    4: "Т4 Елітний (Фіолетовий)",
    5: "Т5 Легендарний (Золотий)",
    6: "Т6 Міфічний (Червоний)",
}


def merge_live_consumables(
    consumable_prices: Dict[str, Any],
    live_consumables: Optional[Dict[str, float]],
) -> Dict[str, Any]:
    """Merges positive live consumable market prices into the base price dict."""
    if live_consumables and isinstance(live_consumables, dict):
        for k, v in live_consumables.items():
            try:
                vf = float(v)
                if vf > 0:
                    consumable_prices[k] = round(vf, 3)
            except (ValueError, TypeError):
                pass
    return consumable_prices


# Official in-game tooltip formula:
# "Each 1% Loot Chance gives 1% (Case I) and 0.01% (Case II) to loot cases per hit."
CASE1_DROP_FACTOR = 1.0
CASE2_DROP_FACTOR = 0.01


def extract_loot_chance_ratio(player_member: Dict[str, Any]) -> float:
    """Extracts player's total loot chance ratio (e.g., 0.17 for 17%) from API skills."""
    explicit = player_member.get("loot_chance")
    if explicit is not None and float(explicit) > 0:
        return max(0.05, float(explicit) / 100.0)

    skills = player_member.get("skills") or {}
    loot_skill = skills.get("lootChance") or skills.get("loot") or {}
    if isinstance(loot_skill, dict):
        loot_total = float(loot_skill.get("total") or 0)
        if loot_total > 0:
            return max(0.05, loot_total / 100.0)
        loot_val = (
            float(loot_skill.get("value") or 0)
            + float(loot_skill.get("strategic") or 0)
            + float(loot_skill.get("equipment") or 0)
        )
        if loot_val > 0:
            return max(0.05, loot_val / 100.0)
        loot_lvl = float(loot_skill.get("level") or 0)
        return max(0.05, (5.0 + 2.0 * loot_lvl) / 100.0)
    return 0.05


def estimate_expected_cases(
    hits: int,
    loot_chance_ratio: float,
    eff_prec_ratio: float = 1.0,
) -> tuple[float, float]:
    """Returns (expected_case1, expected_case2) per hit using the in-game Loot Chance tooltip formula."""
    if hits <= 0:
        return 0.0, 0.0
    eff_loot_ratio = max(0.05, float(loot_chance_ratio))
    expected_case1 = round(hits * eff_loot_ratio * CASE1_DROP_FACTOR, 2)
    expected_case2 = round(hits * eff_loot_ratio * CASE2_DROP_FACTOR, 3)
    return expected_case1, expected_case2


def extract_spent_mastery_points(skills: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    """Returns (spent_mastery_points, total_mastery_levels) from skills dict using triangular cost m*(m+1)//2."""
    if not isinstance(skills, dict):
        return 0, 0
    spent_mp = 0
    total_levels = 0
    for sk in skills.values():
        if not isinstance(sk, dict):
            continue
        m = max(0, int(sk.get("mastery") or 0))
        if m > 0:
            spent_mp += m * (m + 1) // 2
            total_levels += m
    return spent_mp, total_levels


def extract_mastery_points(player_member: Dict[str, Any]) -> int:
    """Extracts total Mastery Points (1 per level above 50, up to 20 at level 70), with legacy fallback."""
    leveling = player_member.get("leveling") or {}
    lvl = int(player_member.get("level") or leveling.get("level") or 1)
    if lvl > MAX_BASE_SKILL_LEVEL:
        return max(0, lvl - MAX_BASE_SKILL_LEVEL)
    if player_member.get("mastery_points") is not None:
        return max(0, int(player_member["mastery_points"]))
    spent_mp, _ = extract_spent_mastery_points(player_member.get("skills"))
    if spent_mp > 0:
        return spent_mp
    if leveling.get("masteryMigratedAt"):
        return 0
    return max(
        0,
        int(
            player_member.get("prestige")
            or leveling.get("prestige")
            or leveling.get("prestigeLevel")
            or 0
        ),
    )


def extract_total_skill_points(player_member: Dict[str, Any]) -> int:
    """Extracts total regular Skill Points (4 per level up to level 50 = max 200 SP)."""
    leveling = player_member.get("leveling") or {}
    if player_member.get("total_skill_points"):
        return int(player_member["total_skill_points"])
    if leveling.get("totalSkillPoints"):
        return int(leveling["totalSkillPoints"])
    lvl = int(player_member.get("level") or leveling.get("level") or 1)
    return min(max(1, lvl), MAX_BASE_SKILL_LEVEL) * 4


def extract_player_combat_profile(
    player_member: Dict[str, Any],
    custom_rank_bonus: Optional[float] = None,
    custom_prestige: Optional[int] = None,
    custom_health: Optional[float] = None,
    custom_hunger: Optional[float] = None,
    custom_mastery: Optional[int] = None,
) -> Dict[str, Any]:
    """Extracts normalized player stats, pools, rank multiplier, and mastery SPs."""
    uname = player_member.get("username", "Боєць")
    leveling = player_member.get("leveling") or {}
    lvl = int(player_member.get("level") or leveling.get("level") or 1)
    skills = player_member.get("skills") or {}

    override_mastery = custom_mastery if custom_mastery is not None else custom_prestige
    base_mastery = extract_mastery_points(player_member)
    if override_mastery is not None:
        mastery_val = max(0, int(override_mastery))
    else:
        mastery_val = base_mastery
    total_skill_points = extract_total_skill_points(player_member)

    if custom_rank_bonus is not None:
        rank_bonus_pct = max(0.0, float(custom_rank_bonus))
    else:
        rank_bonus_pct = float(
            player_member.get("rank_bonus_pct")
            or skills.get("attack", {}).get("militaryRankPercent", 0.0)
        )

    health_max = max(1.0, float(player_member.get("health_max") or skills.get("health", {}).get("total", 150)))
    if custom_health is not None:
        health_curr = min(health_max, max(0.0, float(custom_health)))
    elif player_member.get("health_curr") is not None:
        health_curr = min(health_max, max(0.0, float(player_member["health_curr"])))
    else:
        health_curr = min(health_max, max(0.0, float(skills.get("health", {}).get("currentBarValue", health_max))))
    health_regen = min(health_max, max(0.0, float(player_member.get("health_regen") or skills.get("health", {}).get("hourlyBarRegen", 15.0))))

    hunger_max = max(1.0, float(player_member.get("hunger_max") or skills.get("hunger", {}).get("total", 7)))
    if custom_hunger is not None:
        hunger_curr = min(hunger_max, max(0.0, float(custom_hunger)))
    elif player_member.get("hunger_curr") is not None:
        hunger_curr = min(hunger_max, max(0.0, float(player_member["hunger_curr"])))
    else:
        hunger_curr = min(hunger_max, max(0.0, float(skills.get("hunger", {}).get("currentBarValue", hunger_max))))
    hunger_regen = min(hunger_max, max(0.0, float(player_member.get("hunger_regen") or skills.get("hunger", {}).get("hourlyBarRegen", 0.7))))

    return {
        "username": uname,
        "level": lvl,
        "skills": skills,
        "prestige": mastery_val,
        "mastery_points": mastery_val,
        "base_mastery_points": base_mastery,
        "mastery_delta": mastery_val - base_mastery,
        "total_skill_points": total_skill_points,
        "rank_bonus_pct": rank_bonus_pct,
        "rank_mult": 1.0 + (rank_bonus_pct / 100.0),
        "health_max": health_max,
        "health_curr": health_curr,
        "health_regen": health_regen,
        "hunger_max": hunger_max,
        "hunger_curr": hunger_curr,
        "hunger_regen": hunger_regen,
    }
