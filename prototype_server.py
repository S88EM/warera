"""
Offline UI/UX Prototype Server for WarEra HQ Redesign.
Serves rendered templates with 100% fictional mocked data.
Makes ZERO external network requests and never connects to WarEra servers.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from aiohttp import web

ROOT_DIR = Path(__file__).parent
API_DIR = ROOT_DIR / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from template_loader import get_template, _resolve_template_path

MOCK_MEMBERS = [
    {
        "username": "KrukUA",
        "user_id": "demo-001",
        "level": 68,
        "clan_role": "LEADER",
        "role_label": "Лідер",
        "military_rank": 18,
        "military_rank_bonus_pct": 24.0,
        "mastery_points": 14,
        "build_type": "WAR",
        "build_label": "⚔️ Вар",
        "war_ratio": 0.95,
        "pill_status": "ACTIVE",
        "pill_label": "Активна",
        "pill_time_label": "4.5 год",
        "pill_remaining_hours": 4.5,
        "can_drink_before_reset": False,
        "health_curr": 86,
        "health_max": 120,
        "hunger_curr": 8.5,
        "hunger_max": 12.0,
        "today_damage": 2450000,
        "yesterday_damage": 4100000,
        "has_yesterday": True,
        "weekly_damage": 18500000,
        "total_damage": 142000000,
        "unbuffed_hit_dmg": 3200,
        "pill_fish_hits": 680,
        "pill_full_hits": 820,
        "pill_instant_fish_hits": 240,
        "pill_regen_fish_hits": 440,
        "hours_offline": 0.2,
        "last_seen_label": "онлайн",
        "is_afk": False,
        "history_7d": [2100000, 3200000, 2800000, 3900000, 1900000, 4100000, 2450000],
        "target_damage": 4000000,
        "target_progress_pct": 61.3,
        "armor_chest": 18,
        "armor_pants": 14,
        "armor_skill": 10,
    },
    {
        "username": "Sokol_77",
        "user_id": "demo-002",
        "level": 62,
        "clan_role": "COMMANDER",
        "role_label": "Командир",
        "military_rank": 15,
        "military_rank_bonus_pct": 18.0,
        "mastery_points": 11,
        "build_type": "WAR",
        "build_label": "⚔️ Вар",
        "war_ratio": 0.90,
        "pill_status": "READY",
        "pill_label": "Готовий",
        "pill_time_label": "Готовий пити",
        "pill_remaining_hours": 0,
        "can_drink_before_reset": True,
        "health_curr": 115,
        "health_max": 115,
        "hunger_curr": 11.0,
        "hunger_max": 11.0,
        "today_damage": 0,
        "yesterday_damage": 3650000,
        "has_yesterday": True,
        "weekly_damage": 15200000,
        "total_damage": 98000000,
        "unbuffed_hit_dmg": 2850,
        "pill_fish_hits": 620,
        "pill_full_hits": 760,
        "pill_instant_fish_hits": 0,
        "pill_regen_fish_hits": 0,
        "hours_offline": 1.1,
        "last_seen_label": "1г тому",
        "is_afk": False,
        "history_7d": [1800000, 2900000, 2400000, 2500000, 1950000, 3650000, 0],
        "armor_chest": 16,
        "armor_pants": 12,
        "armor_skill": 8,
    },
    {
        "username": "Vovk",
        "user_id": "demo-003",
        "level": 55,
        "clan_role": "MEMBER",
        "role_label": "Боєць",
        "military_rank": 12,
        "military_rank_bonus_pct": 12.0,
        "mastery_points": 7,
        "build_type": "HYBRID",
        "build_label": "⚖️ Гібрид",
        "war_ratio": 0.55,
        "pill_status": "COOLDOWN",
        "pill_label": "Дебаф",
        "pill_time_label": "через 3.2 год",
        "pill_remaining_hours": 0,
        "can_drink_before_reset": True,
        "health_curr": 42,
        "health_max": 100,
        "hunger_curr": 4.5,
        "hunger_max": 10.0,
        "today_damage": 1820000,
        "yesterday_damage": 2100000,
        "has_yesterday": True,
        "weekly_damage": 9800000,
        "total_damage": 54000000,
        "unbuffed_hit_dmg": 2100,
        "pill_fish_hits": 520,
        "pill_full_hits": 640,
        "pill_instant_fish_hits": 0,
        "pill_regen_fish_hits": 0,
        "hours_offline": 4.5,
        "last_seen_label": "4г тому",
        "is_afk": False,
        "history_7d": [1100000, 1400000, 1200000, 1380000, 800000, 2100000, 1820000],
        "armor_chest": 12,
        "armor_pants": 10,
        "armor_skill": 6,
    },
    {
        "username": "BorshchEco",
        "user_id": "demo-004",
        "level": 49,
        "clan_role": "MEMBER",
        "role_label": "Боєць",
        "military_rank": 6,
        "military_rank_bonus_pct": 4.0,
        "mastery_points": 2,
        "build_type": "ECO",
        "build_label": "🌾 Еко",
        "war_ratio": 0.15,
        "pill_status": "READY",
        "pill_label": "Готовий",
        "pill_time_label": "Еко-акаунт",
        "pill_remaining_hours": 0,
        "can_drink_before_reset": False,
        "health_curr": 95,
        "health_max": 95,
        "hunger_curr": 9.0,
        "hunger_max": 9.0,
        "today_damage": 120000,
        "yesterday_damage": 350000,
        "has_yesterday": True,
        "weekly_damage": 1450000,
        "total_damage": 12000000,
        "unbuffed_hit_dmg": 900,
        "pill_fish_hits": 0,
        "pill_full_hits": 0,
        "pill_instant_fish_hits": 0,
        "pill_regen_fish_hits": 0,
        "hours_offline": 0.5,
        "last_seen_label": "онлайн",
        "is_afk": False,
        "history_7d": [150000, 200000, 180000, 220000, 230000, 350000, 120000],
        "armor_chest": 8,
        "armor_pants": 6,
        "armor_skill": 2,
    },
    {
        "username": "GhostShadow",
        "user_id": "demo-005",
        "level": 58,
        "clan_role": "MEMBER",
        "role_label": "Боєць",
        "military_rank": 13,
        "military_rank_bonus_pct": 14.0,
        "mastery_points": 9,
        "build_type": "WAR",
        "build_label": "⚔️ Вар",
        "war_ratio": 0.88,
        "pill_status": "COOLDOWN",
        "pill_label": "Дебаф",
        "pill_time_label": "через 9.4 год",
        "pill_remaining_hours": 0,
        "can_drink_before_reset": False,
        "health_curr": 22,
        "health_max": 110,
        "hunger_curr": 2.0,
        "hunger_max": 11.0,
        "today_damage": 0,
        "yesterday_damage": 0,
        "has_yesterday": True,
        "weekly_damage": 4200000,
        "total_damage": 64000000,
        "unbuffed_hit_dmg": 2400,
        "pill_fish_hits": 560,
        "pill_full_hits": 680,
        "pill_instant_fish_hits": 0,
        "pill_regen_fish_hits": 0,
        "hours_offline": 31.0,
        "last_seen_label": "31г тому",
        "is_afk": True,
        "history_7d": [1400000, 1600000, 1200000, 0, 0, 0, 0],
        "armor_chest": 14,
        "armor_pants": 12,
        "armor_skill": 7,
    },
]

MOCK_BATTLES = [
    {
        "battleId": "demo-b1",
        "type": "war",
        "wareraUrl": "#demo-battle-1",
        "region": {"name": "Дніпро (Demo)"},
        "attacker": {"name": "Ukraine", "roundPoints": 165, "bounty": {"ratePer1k": 1.8, "pool": 450}},
        "defender": {"name": "Empire X", "roundPoints": 142, "bounty": None},
        "round": {"number": 4, "pointsToWin": 300, "totalDamage": 4250000, "currentTick": 43},
        "timing": {"isSniperWindow": True, "minutesLeft": 17, "formattedEta": "17 хв", "status": "sniper"},
        "hasBounty": True,
        "maxBountyRate": 1.8,
        "bestPurpleMinDamage": 91100,
        "roundCutoff": {
            "has_purple": True,
            "min_damage_for_purple": 91100,
            "cutoff_rank": 12,
            "ranks_count": 34,
            "total_purple_plus_items": 12,
            "gap_to_next": 8400,
            "last_purple_item": {"name": "T4 Epic Sniper"},
            "last_purple_player": {"username": "DemoSniper"},
            "full_ranks": [
                {"rank": 11, "user_id": "usr-demo-11", "damage": 112000, "item_info": {"name": "T4 Epic Chest", "tier": 4, "is_purple_plus": True}},
                {"rank": 12, "user_id": "usr-demo-12", "damage": 91100, "item_info": {"name": "T4 Epic Sniper", "tier": 4, "is_purple_plus": True}},
                {"rank": 13, "user_id": "usr-demo-13", "damage": 82700, "item_info": {"name": "T3 Rare Boots", "tier": 3, "is_purple_plus": False}},
            ],
        },
        "battleCutoff": {
            "has_purple": True,
            "min_damage_for_purple": 215000,
            "cutoff_rank": 18,
            "ranks_count": 64,
            "total_purple_plus_items": 18,
            "last_purple_item": {"name": "T4 Epic Helmet"},
            "last_purple_player": {"username": "DemoHero"},
            "full_ranks": [],
        },
    },
    {
        "battleId": "demo-b2",
        "type": "resistance",
        "wareraUrl": "#demo-battle-2",
        "region": {"name": "Карпати (Demo)"},
        "attacker": {"name": "Rebels", "roundPoints": 90, "bounty": None},
        "defender": {"name": "Order", "roundPoints": 110, "bounty": None},
        "round": {"number": 2, "pointsToWin": 300, "totalDamage": 1850000, "currentTick": 21},
        "timing": {"isSniperWindow": False, "minutesLeft": 39, "formattedEta": "39 хв", "status": "normal"},
        "hasBounty": False,
        "maxBountyRate": 0,
        "bestPurpleMinDamage": 58400,
        "roundCutoff": {
            "has_purple": True,
            "min_damage_for_purple": 58400,
            "cutoff_rank": 8,
            "ranks_count": 22,
            "total_purple_plus_items": 8,
            "gap_to_next": 4200,
            "last_purple_item": {"name": "T4 Epic Pants"},
            "last_purple_player": {"username": "DemoRanger"},
            "full_ranks": [],
        },
        "battleCutoff": {"has_purple": False, "ranks_count": 0, "full_ranks": []},
    },
]


async def handle_html(request: web.Request) -> web.Response:
    path = request.path.rstrip("/")
    if path.endswith("/battles") or path.endswith("/sniper"):
        return web.Response(text=get_template("battles.html"), content_type="text/html", charset="utf-8")
    return web.Response(text=get_template("clan.html"), content_type="text/html", charset="utf-8")


async def handle_common_js(request: web.Request) -> web.Response:
    p = _resolve_template_path("common_utils.js")
    return web.Response(text=p.read_text(encoding="utf-8"), content_type="application/javascript", charset="utf-8")


async def handle_api_clan(request: web.Request) -> web.Response:
    return web.json_response({
        "status": "ok",
        "mu": {
            "name": "Black Mace (Demo)",
            "avatar_url": "",
            "weekly_tier": "Platinum",
            "weekly_rank": 4,
            "headquarters_level": 8,
            "dormitories_level": 7,
            "wealth": 148500,
        },
        "summary": {
            "total_members": len(MOCK_MEMBERS),
            "war_count": 3,
            "hybrid_count": 1,
            "eco_count": 1,
            "pill_active_count": 1,
            "pill_ready_count": 2,
            "pill_cooldown_count": 2,
            "online_24h_count": 4,
            "afk_count": 1,
            "clan_today_damage": sum(m["today_damage"] for m in MOCK_MEMBERS),
            "clan_yesterday_damage": sum(m["yesterday_damage"] for m in MOCK_MEMBERS),
        },
        "members": MOCK_MEMBERS,
    })


async def handle_api_calculator(request: web.Request) -> web.Response:
    q = request.query
    nick = q.get("nick", "KrukUA")
    target = int(float(q.get("target", 2000000)))
    bonus = float(q.get("bonus", 84))
    food = q.get("food", "auto")
    ammo = q.get("ammo", "auto")
    is_theo = q.get("theoretical") == "1"
    member = next((m for m in MOCK_MEMBERS if m["username"] == nick), MOCK_MEMBERS[0])

    food_name = "Смажена риба" if food in ("auto", "cookedFish") else "Стейк"
    ammo_badge = "+20%" if ammo in ("auto", "ammo") else ("+40%" if ammo == "heavyAmmo" else "+10%")
    dmg_per_hit = int(member["unbuffed_hit_dmg"] * (1.0 + bonus / 100.0) * 1.45)
    deficit = target if is_theo else max(0, target - member["today_damage"])
    hits = max(1, (deficit + dmg_per_hit - 1) // dmg_per_hit) if deficit > 0 else 0
    cost = round(hits * 0.85, 2)
    net_profit = round(hits * 0.28, 2)

    max_hits = 640 if is_theo else 420
    max_dmg = max_hits * dmg_per_hit

    strat_best = {
        "strategy_key": "epic_t4_demo",
        "label": "Золота середина (T4 Epic)",
        "food_key": "cookedFish" if food != "steak" else "steak",
        "food_name": food_name,
        "ammo_badge": ammo_badge,
        "hits_needed": hits,
        "max_possible_hits": max_hits,
        "max_possible_damage": max_dmg,
        "avg_dmg_per_hit": dmg_per_hit,
        "weapons_burned": max(1, (hits + 99) // 100) if hits else 0,
        "armor_sets_burned": max(1, (hits + 199) // 200) if hits else 0,
        "food_units_needed": max(1, hits // 14) if hits else 0,
        "available_hunger": float(q.get("hunger", member["hunger_max"])) if is_theo else member["hunger_curr"],
        "grand_total_cost": cost,
        "net_profit": net_profit,
        "can_reach_in_session": hits <= max_hits,
        "is_best_value": True,
        "build_slots": [
            {"slot": "weapon", "image_url": "https://media.warera.io/images/itemsv2/sniper.png", "name": "Sniper Rifle", "tier": 4, "target_stats": "Атк +42 · Крит. шкода +12%", "qty_needed": max(1, (hits + 99) // 100), "total_price": round(cost * 0.45, 2)},
            {"slot": "chest", "image_url": "https://media.warera.io/images/itemsv2/chest.png", "name": "Combat Vest", "tier": 4, "target_stats": "Броня +18 · Ухил +6%", "qty_needed": 1, "total_price": round(cost * 0.25, 2)},
            {"slot": "food", "item_code": "cookedFish" if food != "steak" else "steak", "image_url": "https://media.warera.io/images/itemsv2/cookedFish.png" if food != "steak" else "https://media.warera.io/images/itemsv2/steak.png", "name": food_name, "tier": None, "target_stats": "+15 HP / шт", "qty_needed": max(1, hits // 14), "total_price": round(cost * 0.15, 2)},
            {"slot": "ammo", "item_code": ammo if ammo != "auto" else "ammo", "image_url": "https://media.warera.io/images/itemsv2/ammo.png", "name": f"Набої {ammo_badge}", "tier": None, "target_stats": f"Шкода {ammo_badge}", "qty_needed": hits, "total_price": round(cost * 0.15, 2)},
        ],
    }
    strat_alt = dict(
        strat_best,
        strategy_key="mythic_t6_demo",
        label="Максимум T5/T6",
        max_possible_hits=max_hits + 180,
        max_possible_damage=(max_hits + 180) * int(dmg_per_hit * 1.25),
        grand_total_cost=round(cost * 1.45, 2),
        net_profit=round(-cost * 0.15, 2),
        is_best_value=False,
    )

    return web.json_response({
        "status": "ok",
        "result": {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "player": {
                "today_damage": member["today_damage"],
                "has_active_pill": member["pill_status"] == "ACTIVE",
                "pill_remaining_hours": member["pill_remaining_hours"],
                "available_hunger": strat_best["available_hunger"],
            },
            "target": {"target_damage": target, "deficit_damage": deficit},
            "best_strategy": strat_best,
            "strategies": [strat_best, strat_alt],
        },
    })


async def handle_api_targets(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def handle_api_battles(request: web.Request) -> web.Response:
    return web.json_response(MOCK_BATTLES)


def main():
    app = web.Application()
    app.router.add_get("/common_utils.js", handle_common_js)
    app.router.add_get("/api/clan", handle_api_clan)
    app.router.add_get("/api/calculator", handle_api_calculator)
    app.router.add_post("/api/clan/targets", handle_api_targets)
    app.router.add_get("/api/battles", handle_api_battles)
    app.router.add_get("/{tail:.*}", handle_html)
    print("WarEra Offline Prototype running at http://127.0.0.1:8787/clan")
    web.run_app(app, host="127.0.0.1", port=8787, print=None)


if __name__ == "__main__":
    main()
