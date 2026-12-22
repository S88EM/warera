"""
Shared combat constants, consumable specifications, and helper utilities
used by both CombatDamageCalculator and GearOptimizer.
"""

from datetime import datetime, timedelta, timezone
import math
from typing import Dict, Any, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    _KYIV_TZ = ZoneInfo("Europe/Kyiv")
except Exception:
    _KYIV_TZ = timezone(timedelta(hours=2))

MAX_BASE_SKILL_LEVEL = 50
MAX_CHARACTER_LEVEL = 70
# Simulation delta per MP when manually overriding mastery in the calculator:
# +2 MP ~ +25 base attack (+1 Attack mastery level), smooth for +1 MP increments.
MASTERY_SIM_ATK_PER_POINT = 12.5

# Canonical combat & session constants (SSOT)
ARMOR_SOFTCAP_K = 32.0
DODGE_SOFTCAP_K = 40.0
BASE_HP_COST_PER_HIT = 10.0
MIN_HP_COST_PER_HIT = 0.50
PILL_DURATION_HOURS = 8.0
PILL_MULT = 1.60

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

DEFAULT_CONSUMABLE_PRICES: Dict[str, float] = {
    "cookedFish": FOOD_SPECS["cookedFish"]["default_price"],
    "steak": FOOD_SPECS["steak"]["default_price"],
    "fish": FOOD_SPECS["fish"]["default_price"],
    "bread": FOOD_SPECS["bread"]["default_price"],
    "lightAmmo": AMMO_SPECS["lightAmmo"]["default_price"],
    "ammo": AMMO_SPECS["ammo"]["default_price"],
    "heavyAmmo": AMMO_SPECS["heavyAmmo"]["default_price"],
    "cocain": 22.0,
    "case1": 3.89,
    "case2": 27.19,
    "scrap": 0.26,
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
    health_regen = min(health_max, max(0.0, float(player_member.get("health_regen") or skills.get("health", {}).get("hourlyBarRegen") or (health_max * 0.10))))

    hunger_max = max(1.0, float(player_member.get("hunger_max") or skills.get("hunger", {}).get("total", 7)))
    if custom_hunger is not None:
        hunger_curr = min(hunger_max, max(0.0, float(custom_hunger)))
    elif player_member.get("hunger_curr") is not None:
        hunger_curr = min(hunger_max, max(0.0, float(player_member["hunger_curr"])))
    else:
        hunger_curr = min(hunger_max, max(0.0, float(skills.get("hunger", {}).get("currentBarValue", hunger_max))))
    hunger_regen = min(hunger_max, max(0.0, float(player_member.get("hunger_regen") or skills.get("hunger", {}).get("hourlyBarRegen") or (hunger_max * 0.10))))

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


def simulate_combat_metrics(
    base_atk: float,
    curr_prec: float,
    curr_crit_ch: float,
    curr_crit_dmg: float,
    curr_armor_stat: float,
    curr_dodge_stat: float,
    rank_mult: float,
    battle_mult: float,
    ammo_mult: float,
    w_atk: float = 0.0,
    w_crit_ch: float = 0.0,
    h_crit_dmg: float = 0.0,
    g_prec: float = 0.0,
    c_arm: float = 0.0,
    p_arm: float = 0.0,
    b_ddg: float = 0.0,
    pill_mult: float = PILL_MULT,
) -> Tuple[float, float, float, float, float, float]:
    """Canonical combat simulator (SSOT).

    Returns (avg_dmg_per_hit, hp_cost_per_hit, hits_per_armor_set, dodge_fraction, armor_reduction, eff_prec_ratio).
    All returned values are unrounded; round only at final serialization/display time.
    """
    raw_prec = curr_prec + g_prec
    if raw_prec > 100.0:
        prec_bonus_atk = (raw_prec - 100.0) * 4.0
        eff_prec_ratio = 1.0
    else:
        prec_bonus_atk = 0.0
        eff_prec_ratio = max(0.10, raw_prec / 100.0)

    raw_crit_ch = curr_crit_ch + w_crit_ch
    raw_crit_dmg = curr_crit_dmg + h_crit_dmg
    if raw_crit_ch > 100.0:
        crit_bonus_dmg = (raw_crit_ch - 100.0) * 4.0
        eff_crit_ch_ratio = 1.0
    else:
        crit_bonus_dmg = 0.0
        eff_crit_ch_ratio = max(0.0, raw_crit_ch / 100.0)

    crit_mult_val = (raw_crit_dmg + crit_bonus_dmg) / 100.0
    sim_atk = (base_atk + w_atk + prec_bonus_atk) * rank_mult * ammo_mult * pill_mult
    hit_dmg = sim_atk * (1.0 + eff_crit_ch_ratio * crit_mult_val)
    miss_dmg = sim_atk * 0.5
    avg_dmg_per_hit = (eff_prec_ratio * hit_dmg + (1.0 - eff_prec_ratio) * miss_dmg) * battle_mult

    total_raw_armor = curr_armor_stat + c_arm + p_arm
    total_raw_dodge = curr_dodge_stat + b_ddg
    armor_reduction = (total_raw_armor / (total_raw_armor + ARMOR_SOFTCAP_K)) if total_raw_armor > 0 else 0.0
    dodge_fraction = (total_raw_dodge / (total_raw_dodge + DODGE_SOFTCAP_K)) if total_raw_dodge > 0 else 0.0
    hp_cost_per_hit = max(MIN_HP_COST_PER_HIT, BASE_HP_COST_PER_HIT * (1.0 - armor_reduction) * (1.0 - dodge_fraction))
    hits_per_armor_set = max(100.0, 100.0 * (1.0 + total_raw_dodge / DODGE_SOFTCAP_K))

    return avg_dmg_per_hit, hp_cost_per_hit, hits_per_armor_set, dodge_fraction, armor_reduction, eff_prec_ratio


def calc_session_capacity(
    health_curr: float,
    health_max: float,
    health_regen: float,
    hunger_curr: float,
    hunger_regen: float,
    hp_cost_per_hit: float,
    food_hp_pct: float,
    session_hours: float = PILL_DURATION_HOURS,
) -> Dict[str, Any]:
    """Computes integer food units and max possible hits using math.floor (SSOT)."""
    natural_hp_pool = max(0.0, health_curr) + max(0.0, session_hours) * max(0.0, health_regen)
    available_hunger = max(0.0, hunger_curr) + max(0.0, session_hours) * max(0.0, hunger_regen)
    max_food_units = math.floor(available_hunger)
    hp_per_food = max(0.0, food_hp_pct) * max(0.0, health_max)
    total_hp_capacity = natural_hp_pool + max_food_units * hp_per_food
    eff_cost = max(MIN_HP_COST_PER_HIT, float(hp_cost_per_hit))
    max_possible_hits = math.floor(total_hp_capacity / eff_cost)
    return {
        "natural_hp_pool": natural_hp_pool,
        "available_hunger": available_hunger,
        "max_food_units": max_food_units,
        "total_hp_capacity": total_hp_capacity,
        "max_possible_hits": max_possible_hits,
    }


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def classify_pill_status(
    buffs: Optional[Dict[str, Any]],
    now_utc: Optional[datetime] = None,
    buff_pct: float = 0.0,
    debuff_pct: float = 0.0,
) -> Tuple[str, Optional[datetime], Optional[datetime]]:
    """Classifies pill status strictly checking expiry timestamps against now_utc.

    Returns (status, buff_end_utc, debuff_end_utc) where status is ACTIVE | COOLDOWN | READY.
    """
    now = now_utc or datetime.now(timezone.utc)
    b = buffs or {}
    buff_codes = b.get("buffCodes") or []
    debuff_codes = b.get("debuffCodes") or []
    buff_end = _parse_iso_utc(b.get("buffEndAt"))
    debuff_end = _parse_iso_utc(b.get("debuffEndAt"))

    has_buff_signal = ("cocain" in buff_codes) or (buff_pct >= 50.0)
    if has_buff_signal and (buff_end is None or buff_end > now):
        return "ACTIVE", buff_end, debuff_end
    if buff_end is not None and buff_end > now and "cocain" not in debuff_codes:
        return "ACTIVE", buff_end, debuff_end

    has_debuff_signal = ("cocain" in debuff_codes) or (debuff_pct >= 50.0)
    if has_debuff_signal and (debuff_end is None or debuff_end > now):
        return "COOLDOWN", buff_end, debuff_end
    if debuff_end is not None and debuff_end > now:
        return "COOLDOWN", buff_end, debuff_end

    return "READY", buff_end, debuff_end


def get_game_day_bounds_utc(
    now_utc: Optional[datetime] = None,
) -> Tuple[datetime, datetime, str]:
    """Returns (day_start_utc, next_reset_utc, game_date_str) for the 02:00 Europe/Kyiv reset."""
    now = now_utc or datetime.now(timezone.utc)
    now_kyiv = now.astimezone(_KYIV_TZ)
    if now_kyiv.hour < 2:
        game_date = (now_kyiv - timedelta(days=1)).date()
    else:
        game_date = now_kyiv.date()
    start_kyiv = datetime(game_date.year, game_date.month, game_date.day, 2, 0, 0, tzinfo=_KYIV_TZ)
    next_kyiv = start_kyiv + timedelta(days=1)
    return start_kyiv.astimezone(timezone.utc), next_kyiv.astimezone(timezone.utc), game_date.isoformat()


def compute_strategy_economics(
    grand_total_cost: float,
    scrap_recovery_value: float = 0.0,
    case_recovery_value: float = 0.0,
    target_damage: float = 0.0,
) -> Dict[str, float]:
    """Computes consistent net_cost, net_profit, and cost_per_1m from strategy totals."""
    total_recovery = float(scrap_recovery_value or 0.0) + float(case_recovery_value or 0.0)
    net_cost = round(float(grand_total_cost) - total_recovery, 2)
    net_profit = round(-net_cost, 2)
    dmg_m = float(target_damage or 0.0) / 1_000_000.0
    cost_per_1m = round(net_cost / dmg_m, 2) if dmg_m > 0 else 0.0
    return {
        "grand_total_cost": round(float(grand_total_cost), 2),
        "net_cost": net_cost,
        "net_profit": net_profit,
        "cost_per_1m": cost_per_1m,
    }
