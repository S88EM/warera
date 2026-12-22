"""
Interactive Web Dashboard for WarEra Equipment Market Scanner & Intelligence Suite.
Provides real-time visualization of market bargains, clan member intelligence,
purple battle drops, active contracts, and live scanner controls.
Powered by high-performance asynchronous aiohttp routing.
Compatible with Home Assistant Ingress and standalone desktop/Raspberry Pi mode.
"""

import asyncio
import json
import logging
import os
import sys
import time
from threading import Thread
from typing import Dict, Any, Optional, List
from urllib.parse import parse_qs, urlparse

from aiohttp import web

# Ensure UTF-8 output
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
from equipment_data import EQUIPMENT_METADATA, ALL_QUALITIES, QUALITY_TIERS
from template_loader import get_template

logger = logging.getLogger("WarEraWebDashboard")

# Reference to the running EquipmentScannerApp instance
_app_instance: Optional[Any] = None
_web_runner: Optional[web.AppRunner] = None


def set_app_instance(app: Any, loop: Optional[asyncio.AbstractEventLoop] = None):
    global _app_instance
    _app_instance = app


_TRUSTED_INGRESS_IPS = {"127.0.0.1", "::1", "172.30.32.2"}
_live_price_refresh_lock: Optional[asyncio.Lock] = None


def _get_live_price_refresh_lock() -> asyncio.Lock:
    global _live_price_refresh_lock
    if _live_price_refresh_lock is None:
        _live_price_refresh_lock = asyncio.Lock()
    return _live_price_refresh_lock


def is_client_ingress(request: web.Request) -> bool:
    """Trust Home Assistant Ingress headers only from loopback / HA Supervisor peer IPs."""
    remote = (getattr(request, "remote", None) or "").strip()
    extra_trusted = getattr(config, "TRUSTED_INGRESS_IPS", ()) or ()
    trusted = _TRUSTED_INGRESS_IPS | {str(ip).strip() for ip in extra_trusted if ip}
    if remote not in trusted:
        return False
    return bool(request.headers.get("X-Ingress-Path"))


def is_client_clan_domain(request: web.Request) -> bool:
    host_header = (request.headers.get("Host") or "").lower()
    xf_host = (request.headers.get("X-Forwarded-Host") or "").lower()
    orig_host = (request.headers.get("X-Original-Host") or "").lower()
    xf_server = (request.headers.get("X-Forwarded-Server") or "").lower()
    referer = (request.headers.get("Referer") or "").lower()
    return any(
        "mace" in h or "clan" in h or "keenetic.link" in h
        for h in (host_header, xf_host, orig_host, xf_server, referer)
    )


def _is_public_drop_preview_request(request: web.Request) -> bool:
    """Narrow auth exemption strictly for Telegram's crawler fetching drop badge previews."""
    if request.method != "GET":
        return False
    p = request.path or ""
    return p.startswith("/preview/drop/") or p.startswith("/api/drop-icon/")


async def handle_drop_icon(request: web.Request) -> web.Response:
    from drop_icon_renderer import normalize_item_slug, render_drop_badge_png, validate_tier

    tier = validate_tier(request.match_info.get("tier", ""))
    item_slug = normalize_item_slug(request.match_info.get("item", ""))
    if not tier or not item_slug:
        return web.Response(status=400, text="Invalid tier or item")
    try:
        png_bytes = render_drop_badge_png(tier, item_slug)
    except Exception as e:
        logger.error(f"Failed to render drop icon {tier}/{item_slug}: {e}")
        return web.Response(status=404, text="Icon not found")
    return web.Response(
        body=png_bytes,
        content_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def handle_drop_preview(request: web.Request) -> web.Response:
    import html as _html
    from drop_icon_renderer import get_drop_preview_metadata, normalize_item_slug, validate_tier

    tier = validate_tier(request.match_info.get("tier", ""))
    item_slug = normalize_item_slug(request.match_info.get("item", ""))
    if not tier or not item_slug:
        return web.Response(status=400, text="Invalid tier or item")

    item_name, tier_label, rarity_uk = get_drop_preview_metadata(tier, item_slug)
    public_base = (getattr(config, "PUBLIC_BASE_URL", "") or "").rstrip("/")
    if not public_base.startswith("https://"):
        public_base = f"{request.scheme}://{request.host}"
    image_url = f"{public_base}/api/drop-icon/{tier}/{item_slug}.png"

    title = _html.escape(f"{item_name} • {tier_label}", quote=True)
    desc = _html.escape(f"WarEra Drop • {rarity_uk}", quote=True)
    safe_img = _html.escape(image_url, quote=True)
    doc = (
        "<!doctype html>"
        "<html lang=\"uk\"><head><meta charset=\"utf-8\">"
        f"<title>{title}</title>"
        '<meta property="og:type" content="website">'
        f'<meta property="og:title" content="{title}">'
        f'<meta property="og:description" content="{desc}">'
        f'<meta property="og:image" content="{safe_img}">'
        '<meta property="og:image:width" content="256">'
        '<meta property="og:image:height" content="256">'
        '<meta name="twitter:card" content="summary">'
        f"</head><body><img src=\"{safe_img}\" width=\"256\" height=\"256\" alt=\"{title}\"></body></html>"
    )
    return web.Response(
        text=doc,
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@web.middleware
async def cors_and_headers_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        required_token = getattr(config, "DASHBOARD_API_TOKEN", "")
        if (
            request.method == "POST"
            and required_token
            and not is_client_ingress(request)
            and not _is_public_drop_preview_request(request)
        ):
            auth_header = request.headers.get("Authorization", "")
            bearer = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
            provided = request.headers.get("X-Dashboard-Token", "").strip() or bearer
            if provided != required_token:
                resp = web.json_response({"status": "error", "message": "Unauthorized"}, status=401)
                resp.headers["Access-Control-Allow-Origin"] = "*"
                return resp
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
        except Exception as e:
            logger.error(f"Unhandled error in {request.path}: {e}")
            resp = web.json_response({"status": "error", "message": str(e)}, status=500)

    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-User-API-Key, X-Dashboard-Token, Authorization"
    return resp


async def handle_clan(request: web.Request) -> web.Response:
    from clan_analyzer import WarEraClanAnalyzer
    from warera_client import get_warera_client
    mu_id = request.query.get("mu") or request.query.get("nick")
    user_key = request.headers.get("X-User-API-Key") or request.query.get("apiKey")
    analyzer = WarEraClanAnalyzer(api_key=user_key) if user_key else WarEraClanAnalyzer(client=get_warera_client())
    try:
        data = await analyzer.analyze_clan(mu_id)
        return web.json_response(data)
    except Exception as e:
        logger.error(f"Error in handle_clan: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=500)
    finally:
        if user_key:
            await analyzer.close()


async def handle_clan_targets_get(request: web.Request) -> web.Response:
    from clan_targets import get_daily_targets
    try:
        targets = get_daily_targets()
        return web.json_response({"status": "ok", "targets": targets})
    except Exception as e:
        logger.error(f"Error in handle_clan_targets_get: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=500)


async def handle_clan_targets_set(request: web.Request) -> web.Response:
    from clan_targets import set_member_target, clear_member_build
    try:
        data = await request.json()
        uname = data.get("username")
        if not uname:
            return web.json_response({"status": "error", "message": "Username is required"}, status=400)

        clear_build = bool(data.get("clear_build", False))
        if clear_build:
            rec = clear_member_build(username=uname)
            return web.json_response({"status": "ok", "target": rec, "cleared": True})

        target_dmg = float(data.get("target_damage", 0))
        gear_tier = data.get("gear_tier", "epic")
        use_pill = bool(data.get("use_pill", True))
        use_fish = bool(data.get("use_fish", True))
        user_id = data.get("user_id")
        battle_bonus = data.get("battle_bonus")
        weapon = data.get("weapon")
        ammo = data.get("ammo")
        food = data.get("food")
        prestige = data.get("mastery") if data.get("mastery") is not None else data.get("prestige")
        rank_bonus = data.get("rank_bonus")
        saved_strategy_key = data.get("saved_strategy_key")
        saved_strategy_label = data.get("saved_strategy_label")
        saved_build = data.get("saved_build")
        is_build_locked = bool(data.get("is_build_locked", True))

        rec = set_member_target(
            username=uname,
            target_damage=target_dmg,
            user_id=user_id,
            gear_tier=gear_tier,
            use_pill=use_pill,
            use_fish=use_fish,
            battle_bonus=battle_bonus,
            weapon=weapon,
            ammo=ammo,
            food=food,
            prestige=prestige,
            rank_bonus=rank_bonus,
            saved_strategy_key=saved_strategy_key,
            saved_strategy_label=saved_strategy_label,
            saved_build=saved_build,
            is_build_locked=is_build_locked,
        )
        return web.json_response({"status": "ok", "target": rec})
    except Exception as e:
        logger.error(f"Error in handle_clan_targets_set: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=400)


async def _refresh_live_gear_prices(client: Any, opt_result: Dict[str, Any], optimizer_cls: Any) -> None:
    """
    Concurrently fetches live cheapest equipment offers filtered by each slot's
    recommended minSkills and updates unit_price / total_price / grand_total.
    """
    gear_slots_set = {"weapon", "helmet", "chest", "pants", "boots", "gloves"}
    strategies: List[Dict[str, Any]] = []
    if isinstance(opt_result.get("best_strategy"), dict):
        strategies.append(opt_result["best_strategy"])
    for s in opt_result.get("strategies") or []:
        if isinstance(s, dict) and s not in strategies:
            strategies.append(s)

    unique_queries: Dict[tuple, Dict[str, float]] = {}
    for strat in strategies:
        roll_q = float(strat.get("roll_quality") or getattr(optimizer_cls, "DEFAULT_ROLL_QUALITY", 0.50))
        for slot_item in strat.get("build_slots") or []:
            s_type = slot_item.get("slot")
            code = slot_item.get("item_code")
            if s_type in gear_slots_set and code and (s_type, code, roll_q) not in unique_queries:
                unique_queries[(s_type, code, roll_q)] = optimizer_cls._default_min_stats_for_slot(s_type, code, roll_q=roll_q)

    if not unique_queries:
        return

    keys = list(unique_queries.keys())
    async with _get_live_price_refresh_lock():
        tasks = [
            client.get_equipment_offers(code, limit=1, min_skills=unique_queries[(s_type, code, roll_q)], allow_on_demand=True)
            for (s_type, code, roll_q) in keys
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    live_prices: Dict[tuple, float] = {}
    fetched_offers_by_item: Dict[str, List[Dict[str, Any]]] = {}
    for key, res in zip(keys, results):
        if isinstance(res, list) and res:
            code = key[1]
            fetched_offers_by_item.setdefault(code, []).extend(res)
            raw_p = res[0].get("price") or res[0].get("money")
            try:
                p_val = float(raw_p)
                if p_val > 0:
                    live_prices[key] = round(p_val, 2)
            except (ValueError, TypeError):
                pass

    if fetched_offers_by_item:
        try:
            from market_cache import save_market_cheapest_cache
            save_market_cheapest_cache(fetched_offers_by_item)
        except Exception as e:
            logger.debug(f"Failed to persist on-demand market offers to cache: {e}")

    if not live_prices:
        return

    for strat in strategies:
        roll_q = float(strat.get("roll_quality") or getattr(optimizer_cls, "DEFAULT_ROLL_QUALITY", 0.50))
        gear_sum = 0.0
        for slot_item in strat.get("build_slots") or []:
            s_type = slot_item.get("slot")
            code = slot_item.get("item_code")
            if s_type in gear_slots_set and (s_type, code, roll_q) in live_prices:
                u_price = live_prices[(s_type, code, roll_q)]
                qty = int(slot_item.get("qty_needed") or 1)
                slot_item["unit_price"] = u_price
                slot_item["total_price"] = round(u_price * qty, 2)
                if isinstance(strat.get("slots"), dict) and isinstance(strat["slots"].get(s_type), dict):
                    strat["slots"][s_type]["price"] = u_price
                    strat["slots"][s_type]["total_cost"] = slot_item["total_price"]
            if s_type in gear_slots_set:
                gear_sum += float(slot_item.get("total_price") or 0.0)

        if strat.get("build_slots"):
            from combat_constants import compute_strategy_economics
            ammo_c = float(strat.get("ammo_cost") or 0.0)
            food_c = float(strat.get("food_cost") or 0.0)
            pill_c = float(strat.get("pill_cost") or 0.0)
            new_total = round(gear_sum + ammo_c + food_c + pill_c, 2)
            strat["grand_total"] = new_total
            econ = compute_strategy_economics(
                grand_total_cost=new_total,
                scrap_recovery_value=float(strat.get("scrap_recovery_value") or 0.0),
                case_recovery_value=float(strat.get("case_recovery_value") or 0.0),
                target_damage=float(opt_result.get("target_damage") or strat.get("target_damage") or 0.0),
            )
            strat["grand_total_cost"] = econ["grand_total_cost"]
            strat["net_cost"] = econ["net_cost"]
            strat["net_profit"] = econ["net_profit"]
            strat["cost_per_1m"] = econ["cost_per_1m"]

    # If a saved build is locked and reachable, compute savings vs cheapest reachable alternative
    # unless the player has already popped a pill and started dealing damage in this session
    best_strat = opt_result.get("best_strategy")
    has_active_pill = bool((opt_result.get("player") or {}).get("has_active_pill"))
    has_started_pill_session = has_active_pill and float((best_strat or {}).get("build_dealt_damage") or 0.0) > 0.0
    if (
        isinstance(best_strat, dict)
        and best_strat.get("is_saved_build")
        and best_strat.get("can_reach_in_session")
        and not has_started_pill_session
    ):
        saved_total = float(best_strat.get("grand_total_cost") or 0.0)
        alt_totals = [
            float(s.get("grand_total_cost") or 0.0)
            for s in (opt_result.get("strategies") or [])
            if isinstance(s, dict) and not s.get("is_saved_build") and s.get("can_reach_in_session") and float(s.get("grand_total_cost") or 0.0) > 0
        ]
        if alt_totals and saved_total > 0:
            cheapest_alt = min(alt_totals)
            savings = round(saved_total - cheapest_alt, 2)
            best_strat["cheaper_alt_savings"] = savings if (savings >= 15.0 and savings / saved_total >= 0.05) else 0.0
        else:
            best_strat["cheaper_alt_savings"] = 0.0


async def handle_calculator(request: web.Request) -> web.Response:
    from combat_calculator import CombatDamageCalculator
    from clan_analyzer import WarEraClanAnalyzer

    try:
        target_dmg = float(request.query.get("target", "5000000"))
    except (ValueError, TypeError):
        target_dmg = 5_000_000.0

    try:
        raw_bonus = request.query.get("bonus") or request.query.get("battle_bonus") or "50"
        battle_bonus = float(str(raw_bonus).replace(",", "."))
    except (ValueError, TypeError):
        battle_bonus = 50.0

    user_nick = request.query.get("nick")
    use_pill = request.query.get("pill", "1").lower() in ("1", "true", "yes")
    use_fish = request.query.get("fish", "1").lower() in ("1", "true", "yes")
    gear_tier = request.query.get("gear", "epic").lower()

    try:
        from warera_client import get_warera_client
        from market_cache import update_cached_consumables

        client = get_warera_client()
        clan_analyzer = WarEraClanAnalyzer(client=client)

        # Concurrently fetch clan telemetry and live market commodity prices (cases, ammo, food, pill)
        clan_task = clan_analyzer.analyze_clan()
        prices_task = client.get_prices()
        clan_data, raw_market_prices = await asyncio.gather(clan_task, prices_task, return_exceptions=True)

        if isinstance(clan_data, Exception):
            raise clan_data

        live_consumables = {}
        if isinstance(raw_market_prices, dict) and raw_market_prices:
            try:
                live_consumables = update_cached_consumables(raw_market_prices)
            except Exception as cache_err:
                logger.warning(f"Failed to update cached consumables: {cache_err}")
                live_consumables = raw_market_prices

        members = clan_data.get("members", [])
        target_member = None
        if user_nick:
            for m in members:
                if m.get("username", "").lower() == user_nick.lower():
                    target_member = m
                    break
        if not target_member and members:
            target_member = members[0]

        if not target_member:
            return web.json_response({"status": "error", "message": "Боєць не знайдений"}, status=404)

        selected_ammo = request.query.get("ammo", "auto")
        selected_weapon = request.query.get("weapon", "auto").strip().lower()
        selected_food = request.query.get("food", "auto").strip().lower()
        if selected_food in ("fish", "cookedfish", "cooked_fish"):
            custom_food_key = "cookedFish"
        elif selected_food in ("steak", "steaks"):
            custom_food_key = "steak"
        else:
            custom_food_key = None

        # Optional custom mastery (with legacy prestige alias) and unbounded rank bonus
        prestige_param = request.query.get("mastery") if request.query.get("mastery") is not None else request.query.get("prestige")
        custom_prestige = int(prestige_param) if prestige_param is not None and prestige_param.isdigit() else None

        rank_param = request.query.get("rank_bonus")
        try:
            custom_rank_bonus = float(rank_param) if rank_param is not None and rank_param != "" else None
        except ValueError:
            custom_rank_bonus = None

        # Optional theoretical simulation mode, check-equipped mode & custom HP/Hunger
        theoretical_mode = request.query.get("theoretical", "0").lower() in ("1", "true", "yes")
        check_equipped = request.query.get("check_equipped", "0").lower() in ("1", "true", "yes")

        health_param = request.query.get("health")
        try:
            custom_health = max(0.0, float(health_param)) if health_param is not None and health_param != "" else None
        except ValueError:
            custom_health = None

        hunger_param = request.query.get("hunger")
        try:
            custom_hunger = max(0.0, float(hunger_param)) if hunger_param is not None and hunger_param != "" else None
        except ValueError:
            custom_hunger = None

        # Check if caller wants to respect locked build or force unlock
        unlock_req = request.query.get("unlock", "0").lower() in ("1", "true", "yes")
        locked_param = request.query.get("locked")

        saved_build = target_member.get("saved_build") if target_member else None
        is_build_locked = bool(target_member.get("is_build_locked", False)) if target_member else False
        if locked_param is not None:
            is_build_locked = locked_param.lower() in ("1", "true", "yes")
        if unlock_req or theoretical_mode:
            is_build_locked = False
            saved_build = None

        from gear_optimizer import GearOptimizer
        optimizer = GearOptimizer(market_app=_app_instance)
        if check_equipped:
            opt_result = optimizer.evaluate_equipped_set(
                target_member,
                target_damage=target_dmg,
                selected_ammo=selected_ammo,
                selected_food=custom_food_key or "auto",
                battle_bonus=battle_bonus,
                custom_rank_bonus=custom_rank_bonus,
                custom_prestige=custom_prestige,
                custom_health=custom_health,
                custom_hunger=custom_hunger,
                theoretical_mode=theoretical_mode,
                live_consumables=live_consumables if isinstance(live_consumables, dict) else None,
            )
            calc_result = opt_result
        else:
            opt_result = optimizer.optimize_set_for_target(
                target_member,
                target_damage=target_dmg,
                selected_ammo=selected_ammo,
                selected_food=custom_food_key or "auto",
                selected_weapon=selected_weapon,
                battle_bonus=battle_bonus,
                custom_rank_bonus=custom_rank_bonus,
                custom_prestige=custom_prestige,
                custom_health=custom_health,
                custom_hunger=custom_hunger,
                theoretical_mode=theoretical_mode,
                live_consumables=live_consumables if isinstance(live_consumables, dict) else None,
                saved_build=saved_build if is_build_locked else None,
                is_build_locked=is_build_locked,
            )

            if opt_result.get("status") == "ok":
                await _refresh_live_gear_prices(client, opt_result, GearOptimizer)
                calc_result = opt_result
            else:
                calc = CombatDamageCalculator(market_app=_app_instance)
                calc_result = calc.calculate_all_strategies(
                    target_member,
                    target_damage=target_dmg,
                    selected_ammo=selected_ammo,
                    custom_food_key=custom_food_key,
                    battle_bonus=battle_bonus,
                    custom_rank_bonus=custom_rank_bonus,
                    custom_prestige=custom_prestige,
                    custom_health=custom_health,
                    custom_hunger=custom_hunger,
                    theoretical_mode=theoretical_mode,
                    live_consumables=live_consumables if isinstance(live_consumables, dict) else None,
                )
        return web.json_response({
            "status": "ok",
            "result": calc_result,
            "best_strategy": calc_result.get("best_strategy"),
            "plan": calc_result.get("best_strategy"),
        })
    except Exception as e:
        logger.error(f"Error in handle_calculator: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=500)


async def handle_battles(request: web.Request) -> web.Response:
    from battle_analyzer import get_shared_battle_analyzer
    sniper_only = request.query.get("sniper", "false").lower() in ("1", "true", "yes")
    analyzer = get_shared_battle_analyzer()
    try:
        data = await analyzer.get_all_battles_intel()
        if sniper_only:
            data = [b for b in data if b.get("timing", {}).get("isSniperWindow")]
        return web.json_response(data)
    except Exception as e:
        logger.warning(f"Error in handle_battles (using cache fallback): {e}")
        cached = getattr(analyzer, "_cached_intel", None) or []
        if sniper_only:
            cached = [b for b in cached if b.get("timing", {}).get("isSniperWindow")]
        return web.json_response(cached)


async def handle_league(request: web.Request) -> web.Response:
    from league_analyzer import get_shared_league_analyzer

    user_id = request.query.get("user_id") or None
    nick = request.query.get("nick") or None
    force = request.query.get("force", "0").lower() in ("1", "true", "yes")
    analyzer = get_shared_league_analyzer()
    try:
        data = await analyzer.get_user_league_intel(user_id=user_id, username=nick, force=force)
        status_code = 200 if data.get("status") == "ok" else 400
        return web.json_response(data, status=status_code)
    except Exception as e:
        logger.error(f"Error in handle_league: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=500)


async def handle_contracts(request: web.Request) -> web.Response:
    from battle_analyzer import get_shared_battle_analyzer
    analyzer = get_shared_battle_analyzer()
    try:
        data = await analyzer.get_active_contracts()
        return web.json_response(data)
    except Exception as e:
        logger.error(f"Error in handle_contracts: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def handle_auctions(request: web.Request) -> web.Response:
    from battle_analyzer import get_shared_battle_analyzer
    analyzer = get_shared_battle_analyzer()
    try:
        data = await analyzer.get_active_contract_auctions()
        return web.json_response(data)
    except Exception as e:
        logger.error(f"Error in handle_auctions: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def handle_status(request: web.Request) -> web.Response:
    if is_client_clan_domain(request):
        raise web.HTTPFound(location="./")

    if _app_instance:
        status = _app_instance.get_status()
    else:
        status = {
            "version": config.APP_VERSION,
            "running": False,
            "paused": True,
            "scan_interval": config.EQUIPMENT_SCAN_INTERVAL,
            "cycle_count": 0,
            "last_scan_time": "--:--:--",
            "active_qualities": config.EQUIPMENT_QUALITIES,
            "monitored_items_count": len(config.EQUIPMENT_TO_MONITOR),
        }
    return web.json_response(status)


async def handle_scan(request: web.Request) -> web.Response:
    if is_client_clan_domain(request) or not is_client_ingress(request):
        return web.json_response({"status": "error", "message": "Access denied"}, status=403)

    if not _app_instance:
        return web.json_response({"status": "error", "message": "Сканер не підключено"}, status=503)

    if hasattr(_app_instance, "trigger_manual_scan"):
        asyncio.create_task(_app_instance.trigger_manual_scan())
    elif hasattr(_app_instance, "wake_event"):
        _app_instance.wake_event.set()

    return web.json_response({"status": "ok", "message": "Сканування запущено"})


async def handle_control(request: web.Request) -> web.Response:
    if is_client_clan_domain(request) or not is_client_ingress(request):
        return web.json_response({"status": "error", "message": "Access denied"}, status=403)

    if not _app_instance:
        return web.json_response({"status": "error", "message": "Сканер не підключено"}, status=503)

    try:
        body = await request.json()
    except Exception:
        body = {}

    action = body.get("action", "")

    if action == "pause":
        _app_instance.pause()
    elif action == "resume":
        _app_instance.resume()
    elif action == "set_interval":
        sec = int(body.get("interval", 1))
        _app_instance.set_scan_interval(sec)
    elif action == "toggle_quality":
        q = str(body.get("quality", "mythic"))
        _app_instance.toggle_quality(q)

    return web.json_response({
        "status": "ok",
        "action": action,
        "current_status": _app_instance.get_status()
    })


async def handle_html_views(request: web.Request) -> web.Response:
    path = request.path.rstrip("/")

    # 1. Battle & Purple Sniper Standalone View
    if path.endswith("/battles") or path.endswith("/battles.html") or path.endswith("/sniper"):
        import battle_dashboard
        return web.Response(text=battle_dashboard.DASHBOARD_HTML, content_type="text/html", charset="utf-8")

    # 2. Weekly League Calculator Standalone View
    if path.endswith("/league") or path.endswith("/league.html"):
        return web.Response(text=get_template("league.html"), content_type="text/html", charset="utf-8")

    # 3. Default (including "/" and HA Ingress root): Clan HQ Dashboard
    import clan_dashboard
    return web.Response(text=clan_dashboard.CLAN_DASHBOARD_HTML, content_type="text/html", charset="utf-8")


async def handle_common_js(request: web.Request) -> web.Response:
    from template_loader import _resolve_template_path
    path = _resolve_template_path("common_utils.js")
    if path.exists():
        return web.Response(text=path.read_text(encoding="utf-8"), content_type="application/javascript", charset="utf-8")
    return web.Response(text="// common_utils not found", content_type="application/javascript", status=404)


def create_app(app_instance: Optional[Any] = None) -> web.Application:
    """Creates and configures the aiohttp Application with all routes and middlewares."""
    if app_instance is not None:
        set_app_instance(app_instance)

    app = web.Application(middlewares=[cors_and_headers_middleware])

    # Static JS utilities
    app.router.add_get(r"/{prefix:.*}common_utils.js", handle_common_js)

    # API endpoints (supporting both direct and Ingress prefixed paths)
    app.router.add_get(r"/{prefix:.*}api/clan/targets", handle_clan_targets_get)
    app.router.add_post(r"/{prefix:.*}api/clan/targets", handle_clan_targets_set)
    app.router.add_get(r"/{prefix:.*}api/clan", handle_clan)
    app.router.add_get(r"/{prefix:.*}api/calculator", handle_calculator)
    app.router.add_get(r"/{prefix:.*}api/league", handle_league)
    app.router.add_get(r"/{prefix:.*}api/battles", handle_battles)
    app.router.add_get(r"/{prefix:.*}api/contracts", handle_contracts)
    app.router.add_get(r"/{prefix:.*}api/bounties", handle_contracts)
    app.router.add_get(r"/{prefix:.*}api/auctions", handle_auctions)
    app.router.add_get(r"/{prefix:.*}api/status", handle_status)

    app.router.add_post(r"/{prefix:.*}api/scan", handle_scan)
    app.router.add_post(r"/{prefix:.*}api/control", handle_control)

    # Public compact drop badge previews for Telegram crawler (strictly allowlisted GET)
    app.router.add_get(r"/api/drop-icon/{tier}/{item}.png", handle_drop_icon)
    app.router.add_get(r"/preview/drop/{tier}/{item}", handle_drop_preview)

    # HTML Views and Fallbacks
    app.router.add_get(r"/{tail:.*}", handle_html_views)

    return app


async def start_web_server(
    host: str = "0.0.0.0",
    port: int = 8080,
    app_instance: Optional[Any] = None,
) -> web.AppRunner:
    """
    Starts the aiohttp web server on the active asyncio event loop.
    Returns the AppRunner instance for lifecycle management.
    """
    app = create_app(app_instance)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    print(f"\n[🚀 Web Dashboard] Активний (aiohttp async) за адресою: http://{host}:{port} (Ingress port {port})")
    return runner


def start_dashboard(
    host: str = "0.0.0.0",
    port: int = 8080,
    app_instance: Optional[Any] = None,
    loop: Optional[asyncio.AbstractEventLoop] = None,
):
    """
    Backwards-compatible launcher for Web Dashboard.
    If an event loop is running, schedules the async server on it.
    Otherwise, runs in a dedicated daemon thread with its own asyncio loop.
    """
    if app_instance is not None:
        set_app_instance(app_instance)

    active_loop = loop
    if not active_loop:
        try:
            active_loop = asyncio.get_running_loop()
        except RuntimeError:
            active_loop = None

    if active_loop and active_loop.is_running():
        return active_loop.create_task(start_web_server(host, port, app_instance))

    def _serve_thread():
        new_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(new_loop)
        try:
            runner = new_loop.run_until_complete(start_web_server(host, port, app_instance))
            new_loop.run_forever()
        except Exception as e:
            logger.error(f"Web Dashboard thread terminated: {e}")

    thread = Thread(target=_serve_thread, daemon=True)
    thread.start()
    return thread


def run_standalone(host: str = "0.0.0.0", port: int = 8080, app_instance: Optional[Any] = None):
    """Blocking standalone launcher for CLI / direct execution."""
    app = create_app(app_instance)
    print(f"🚀 WarEra Equipment Dashboard (aiohttp) запущено на http://{host}:{port}")
    print(f"👉 Відкрийте у браузері: http://localhost:{port}")
    web.run_app(app, host=host, port=port, print=None, access_log=None)


if __name__ == "__main__":
    run_standalone(config.WEB_DASHBOARD_HOST, config.WEB_DASHBOARD_PORT)
