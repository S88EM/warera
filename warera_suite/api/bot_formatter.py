"""
Telegram HTML Message Templates & Formatters for WarEra Sniper Bot.
Tactical Minimalism design:
- <blockquote> status summaries and alert cards (no ASCII dividers)
- <blockquote expandable> for long lists
- <code> metrics/timers/rates/gold
- Strict 4-marker palette: 🟢 active, ⚪️ off/idle, 🟡 manual focus/paused/warning, 🔴 urgent/hot
- Strict escape_html() and format_int()
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
import config
from battle_analyzer import get_shared_battle_analyzer
from telegram_base import escape_html, format_int

logger = logging.getLogger("WarEraBotFormatter")


def _short_dmg(val: int) -> str:
    if val >= 1_000_000:
        return f"{val / 1_000_000:g}M"
    if val >= 1_000:
        return f"{val // 1_000}k"
    return str(val)


def build_panel_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    user_prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    sniper_on = bool(user_prefs.get("sniper_alerts", True))
    contract_on = user_prefs.get("contract_alerts", False)
    user_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    t5_cfg = subscribers_db.get_user_tier_settings(chat_id, "t5") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 350000}
    t6_cfg = subscribers_db.get_user_tier_settings(chat_id, "t6") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 1000000}
    min_rate = subscribers_db.get_user_min_bounty_rate(chat_id) if chat_id else 0.0
    rate_display = f"≥ {min_rate:g}g" if min_rate > 0 else "всі"

    focused_list = subscribers_db.get_user_focused_battles(chat_id) if chat_id else []
    source_str = f"🟡 Свій фокус: {len(focused_list)}" if focused_list else "Авто: ордери країни"

    pill_on = bool(user_prefs.get("pill_regen_alerts", False))
    pill_quiet = bool(user_prefs.get("pill_quiet_mode", False))
    quiet_on = subscribers_db.is_quiet_hours_enabled(chat_id) if (chat_id and hasattr(subscribers_db, "is_quiet_hours_enabled")) else False

    tier_parts = []
    if sniper_on:
        tier_parts.append(f"🟣{_short_dmg(user_th)}")
    if t5_cfg.get("enabled"):
        tier_parts.append(f"🟡{_short_dmg(int(t5_cfg.get('max_damage') or 350000))}")
    if t6_cfg.get("enabled"):
        tier_parts.append(f"🔴{_short_dmg(int(t6_cfg.get('max_damage') or 1000000))}")
    if tier_parts:
        sniper_line = f"🟢 Снайпер: {' • '.join(tier_parts)}"
    else:
        sniper_line = "⚪️ Снайпер: <b>ВИМК.</b>"

    bounty_dot = "🟢" if (contract_on or focused_list) else "⚪️"
    pill_dot = "🟡" if (pill_on and pill_quiet) else ("🟢" if pill_on else "⚪️")
    quiet_dot = "🟢" if quiet_on else "⚪️"

    return (
        "<b>WARERA • ПАНЕЛЬ БІЙЦЯ</b>\n"
        f"<blockquote>{sniper_line}\n"
        f"{bounty_dot} Баунті: <code>{rate_display}</code> • {source_str}\n"
        f"{pill_dot} Пігулка XX:55 • {quiet_dot} Тихий <code>22–10</code></blockquote>"
    )


def build_sniper_menu_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    user_prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    t4_on = bool(user_prefs.get("sniper_alerts", True))
    t4_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    t4_mins = subscribers_db.get_user_sniper_minutes(chat_id) if chat_id else 20

    t5_cfg = subscribers_db.get_user_tier_settings(chat_id, "t5") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 350000, "minutes": 20}
    t6_cfg = subscribers_db.get_user_tier_settings(chat_id, "t6") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 1000000, "minutes": 25}
    quiet_on = subscribers_db.is_quiet_hours_enabled(chat_id) if (chat_id and hasattr(subscribers_db, "is_quiet_hours_enabled")) else False

    def _row(dot: str, label: str, on: bool, dmg: int, mins: int) -> str:
        st = "🟢" if on else "⚪️"
        return f"{st} {dot} <b>{label}</b>: ≤ <code>{_short_dmg(int(dmg))}</code> • ≤ <code>{int(mins)} хв</code>"

    quiet_str = "🟢 УВІМК." if quiet_on else "⚪️ ВИМК."
    return (
        "🎯 <b>СНАЙПЕР ДРОПУ</b>\n"
        f"<blockquote>{_row('🟣', 'T4 Фіол', t4_on, t4_th, t4_mins)}\n"
        f"{_row('🟡', 'T5 Лега', bool(t5_cfg['enabled']), int(t5_cfg['max_damage']), int(t5_cfg['minutes']))}\n"
        f"{_row('🔴', 'T6 Міфік', bool(t6_cfg['enabled']), int(t6_cfg['max_damage']), int(t6_cfg['minutes']))}\n"
        f"Тихий режим: <b>{quiet_str}</b> (<code>22:00–10:00</code>)</blockquote>"
    )


def build_alerts_hub_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    user_prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    sniper_on = user_prefs.get("sniper_alerts", True)
    user_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    user_mins = subscribers_db.get_user_sniper_minutes(chat_id) if chat_id else 20
    pill_on = bool(user_prefs.get("pill_regen_alerts", False))
    pill_quiet = bool(user_prefs.get("pill_quiet_mode", False))
    fighter = user_prefs.get("fighter_username") or "не прив'язано"
    quiet_on = subscribers_db.is_quiet_hours_enabled(chat_id) if (chat_id and hasattr(subscribers_db, "is_quiet_hours_enabled")) else False

    sniper_dot = "🟢" if sniper_on else "⚪️"
    pill_dot = "🟡" if (pill_on and pill_quiet) else ("🟢" if pill_on else "⚪️")
    pill_lbl = "Пауза" if (pill_on and pill_quiet) else ("УВІМК." if pill_on else "ВИМК.")
    quiet_dot = "🟢" if quiet_on else "⚪️"

    return (
        "⚙️ <b>МОЇ АЛЕРТИ</b>\n"
        "<blockquote>\n"
        f"{sniper_dot} Снайпер: ≤ <code>{format_int(user_th)}</code> • <code>≤ {user_mins} хв</code>\n"
        f"{pill_dot} Пігулка XX:55: <b>{pill_lbl}</b> (<code>{escape_html(fighter)}</code>)\n"
        f"{quiet_dot} Тихий режим: <code>22:00–10:00</code>\n"
        "</blockquote>"
    )


def build_donations_menu_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    is_off = bool(
        chat_id and (subscribers_db.is_admin(chat_id) or subscribers_db.is_contract_officer(chat_id))
    )
    extra = "\nОфіцерам доступне ручне оновлення бази." if is_off else ""
    return (
        "🏛 <b>ДОНАТИ В КРАЇНУ</b>\n"
        "<blockquote>\n"
        "Оберіть звіт за сьогодні або за поточний тиждень."
        f"{extra}\n"
        "</blockquote>"
    )


def build_group_menu_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    gs = subscribers_db.get_user_group_settings(chat_id) if chat_id else {
        "enabled": False, "group_chat_id": None, "topic_id": None, "ping_format": "username",
        "events": {"sniper": True, "bounty": True, "auction": True, "contract_won": True},
    }
    en_dot = "🟢 УВІМК." if gs["enabled"] else "⚪️ ВИМК."
    g_id = gs.get("group_chat_id") or "не задано"
    t_id = gs.get("topic_id")
    target_str = f"{escape_html(g_id)}/{t_id}" if t_id else escape_html(g_id)
    fmt_lbl = "@username" if gs["ping_format"] == "username" else "user_id"
    ev = gs["events"]
    return (
        "📢 <b>ГРУПОВІ ПІНГИ</b>\n"
        "<blockquote>\n"
        f"Статус: <b>{en_dot}</b> • Формат: <code>{fmt_lbl}</code>\n"
        f"Ціль: <code>{target_str}</code>\n"
        f"Події: {'🟢' if ev.get('sniper', True) else '⚪️'} фіол • "
        f"{'🟢' if ev.get('t5', False) else '⚪️'} T5 • "
        f"{'🟢' if ev.get('t6', False) else '⚪️'} T6 • "
        f"{'🟢' if ev.get('bounty', True) else '⚪️'} баунті • "
        f"{'🟢' if ev.get('auction', True) else '⚪️'} аукціони • "
        f"{'🟢' if ev.get('contract_won', True) else '⚪️'} взятий\n"
        "</blockquote>"
    )


def build_bounties_menu_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    user_prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    contract_on = user_prefs.get("contract_alerts", False)
    min_rate = subscribers_db.get_user_min_bounty_rate(chat_id) if chat_id else 0.0
    rate_display = f"≥ {min_rate:g}g / 1k" if min_rate > 0 else "всі ставки"
    focused_list = subscribers_db.get_user_focused_battles(chat_id) if chat_id else []

    status_text = "🟢 УВІМК." if contract_on else "⚪️ ВИМК."
    if focused_list:
        source_line = f"Джерело: <b>🟡 Свій фокус ({len(focused_list)})</b>"
        watched_lines = []
        for f in focused_list[:5]:
            side_lbl = "Атака" if f.get("side") == "attacker" else ("Оборона" if f.get("side") == "defender" else "Обидві")
            watched_lines.append(f"• {escape_html(f.get('battle_name', 'Битва'))} (<i>{side_lbl}</i>)")
        details = "\n" + "\n".join(watched_lines)
        hint = "\n<i>Ручний фокус замінює ордери країни.</i>"
    else:
        source_line = "Джерело: <b>🗺 Авто (ордери країни)</b>"
        details = ""
        hint = "\n<i>Автоматично відстежуються пріоритетні ордери країни.</i>"

    return (
        "💰 <b>БАУНТІ ЗА ШКОДУ</b>\n"
        "<blockquote>\n"
        f"Алерти: <b>{status_text}</b> • Поріг: <code>{rate_display}</code>\n"
        f"{source_line}{details}"
        f"{hint}\n"
        "</blockquote>"
    )


def build_auctions_menu_text(subscribers_db: Any, chat_id: Optional[str] = None) -> str:
    cfg = subscribers_db.get_global_contract_config()
    min_budget = float(cfg.get("min_budget", 0.0) or 0.0)
    min_rate = float(cfg.get("min_rate_per_1k", 0.0) or 0.0)
    auto_orders = bool(cfg.get("auto_focus_country_orders", True))
    manual_ovr = bool(cfg.get("manual_override", False))
    contract_paused = bool(cfg.get("contract_paused", False))
    officers_cnt = len(subscribers_db.get_contract_officer_chat_ids())

    budget_str = f"≥ {min_budget:g}g" if min_budget > 0 else "всі"
    rate_str = f"≥ {min_rate:g}g/1k" if min_rate > 0 else "всі"
    pause_str = "🟡 ПАУЗА" if contract_paused else "🟢 АКТИВНО"

    return (
        "🛡 <b>КОНТРАКТИ Й АУКЦІОНИ</b>\n"
        "<blockquote>\n"
        f"Моніторинг: <b>{pause_str}</b> • Офіцерів: <code>{officers_cnt}</code>\n"
        f"Ордери: <b>{'🟢 УВІМК.' if auto_orders else '⚪️ ВИМК.'}</b> • Турбо: <b>{'🟡 УВІМК.' if manual_ovr else '⚪️ ВИМК.'}</b>\n"
        f"Фільтр: <code>{budget_str}</code> • <code>{rate_str}</code>\n"
        "</blockquote>"
    )


def _build_sniper_limits_label(tier_settings: Dict[str, Dict[str, Any]]) -> str:
    parts = []
    for tk, ico in (("t4", "🟣"), ("t5", "🟡"), ("t6", "🔴")):
        cfg = tier_settings.get(tk) or {}
        if cfg.get("enabled"):
            parts.append(f"{ico}≤{_short_dmg(int(cfg.get('max_damage') or 0))}")
    return " • ".join(parts) if parts else "ВИМК."


def _get_tier_drop_min_dmg(battle: Dict[str, Any], tier_key: str) -> Optional[int]:
    dt = (battle.get("dropTargets") or {}).get(tier_key)
    if isinstance(dt, dict) and dt.get("has_drop"):
        return int(dt.get("min_damage") or 0)
    if tier_key == "t4":
        rc = battle.get("roundCutoff") or {}
        if rc.get("has_purple"):
            return int(rc.get("min_damage_for_purple") or 0)
    return None


def _battle_matches_sniper_tiers(
    battle: Dict[str, Any],
    tier_settings: Dict[str, Dict[str, Any]],
    enforce_minutes: bool,
) -> bool:
    tm = battle.get("timing") or {}
    eta_mins = tm.get("minutesLeft", 999)
    for tk in ("t4", "t5", "t6"):
        cfg = tier_settings.get(tk) or {}
        if not cfg.get("enabled"):
            continue
        min_dmg = _get_tier_drop_min_dmg(battle, tk)
        if min_dmg is None:
            continue
        if min_dmg > int(cfg.get("max_damage") or 0):
            continue
        if enforce_minutes and cfg.get("minutes") is not None:
            if eta_mins <= int(cfg["minutes"]):
                return True
        elif tm.get("isSniperWindow"):
            return True
    return False


def format_battles_text(
    battles: List[Dict[str, Any]],
    sniper_only: bool,
    max_dmg: int,
    tier_settings: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    formatted_max = format_int(max_dmg)
    enforce_minutes = tier_settings is not None
    effective_tiers = tier_settings if tier_settings is not None else {
        "t4": {"enabled": True, "max_damage": max_dmg, "minutes": None},
        "t5": {"enabled": False, "max_damage": 350_000, "minutes": None},
        "t6": {"enabled": False, "max_damage": 1_000_000, "minutes": None},
    }
    limits_label = _build_sniper_limits_label(effective_tiers)

    if sniper_only:
        target_battles = [
            b for b in battles
            if b.get("type") != "tournament"
            and _battle_matches_sniper_tiers(b, effective_tiers, enforce_minutes=enforce_minutes)
        ]
        if not target_battles:
            exceeded = [
                b for b in battles
                if b.get("type") != "tournament"
                and b.get("timing", {}).get("isSniperWindow")
                and b.get("roundCutoff", {}).get("has_purple")
                and (b.get("roundCutoff", {}).get("min_damage_for_purple") or 0) > max_dmg
            ]
            active_only = [
                b for b in battles
                if b.get("type") != "tournament"
                and b.get("timing", {}).get("minutesLeft", 0) > 0
                and b.get("roundCutoff", {}).get("has_purple")
            ]
            sorted_by_time = sorted(
                active_only or [b for b in battles if b.get("type") != "tournament"],
                key=lambda x: x.get("timing", {}).get("minutesLeft", 999),
            )
            next_battle = sorted_by_time[0] if sorted_by_time else None
            next_eta = next_battle['timing']['formattedEta'].lstrip("~") if next_battle else "—"
            next_name = escape_html(next_battle['region']['name'] if next_battle else "—")

            exceeded_text = ""
            if exceeded:
                ex_lines = [
                    f"• {escape_html(b['region']['name'])}: <code>{format_int(b['roundCutoff']['min_damage_for_purple'])}</code> ({escape_html(b['roundCutoff']['last_purple_item']['name'])})"
                    for b in exceeded[:3]
                ]
                exceeded_text = "\nВідсіяно за порогом:\n" + "\n".join(ex_lines)

            return (
                f"🎯 <b>СНАЙПЕРСЬКЕ ВІКНО • {limits_label}</b>\n"
                f"<blockquote>⚪️ Немає битв у вікні в межах твоїх лімітів.\n"
                f"Найближчий раунд: <b>{next_name}</b> (<code>~{escape_html(next_eta)}</code>)"
                f"{exceeded_text}</blockquote>"
            )
    else:
        target_battles = [
            b for b in battles
            if b.get("type") != "tournament"
            and (
                (b.get("roundCutoff", {}).get("has_purple") and (b.get("roundCutoff", {}).get("min_damage_for_purple") or 0) <= max_dmg)
                or (b.get("battleCutoff", {}).get("has_purple") and (b.get("battleCutoff", {}).get("min_damage_for_purple") or 0) <= max_dmg)
            )
        ]

    header = (
        f"🎯 <b>СНАЙПЕРСЬКЕ ВІКНО • {limits_label}</b>"
        if sniper_only
        else f"⚔️ <b>АКТИВНІ БИТВИ • ≤ {formatted_max}</b>"
    )
    if not target_battles:
        all_purple = [
            b for b in battles
            if b.get("type") != "tournament"
            and (b.get("roundCutoff", {}).get("has_purple") or b.get("battleCutoff", {}).get("has_purple"))
        ]
        if not all_purple:
            return f"{header}\n<blockquote>⚪️ Немає битв зі сформованим фіолетовим дропом.</blockquote>"

        lines = [
            f"⚪️ Немає битв до <code>{formatted_max}</code> шкоди. Найнижчі пороги:",
        ]
        for idx, b in enumerate(all_purple[:6], 1):
            reg = escape_html(b["region"]["name"])
            rc = b["roundCutoff"]
            dmg_str = format_int(rc["min_damage_for_purple"]) if rc.get("has_purple") else "—"
            item_str = escape_html(rc["last_purple_item"]["name"]) if rc.get("has_purple") else "—"
            eta_str = escape_html(b.get("timing", {}).get("formattedEta", "—").lstrip("~"))
            lines.append(f"{idx}. <b>{reg}</b>: <code>{dmg_str}</code> ({item_str}) • <code>~{eta_str}</code>")
        return f"{header}\n<blockquote expandable>" + "\n".join(lines) + "</blockquote>"

    blocks = []
    for idx, b in enumerate(target_battles[:8], 1):
        reg = escape_html(b["region"]["name"])
        btype = "Війна" if b["type"] == "war" else "Повстання"
        r_num = b["round"]["number"]
        att = escape_html(b["attacker"]["name"])
        dff = escape_html(b["defender"]["name"])
        att_pts = b["attacker"]["roundPoints"]
        def_pts = b["defender"]["roundPoints"]
        rc = b["roundCutoff"]
        bc = b["battleCutoff"]
        tm = b.get("timing", {})
        eta_clean = escape_html(tm.get("formattedEta", "—").lstrip("~").strip())
        dot = "🔥" if tm.get("isSniperWindow") else "🟢"

        entry = [f"{dot} <b>{idx}. {reg}</b> (<i>{btype}</i> • Р#<code>{r_num}</code> • <code>~{eta_clean}</code>)"]
        entry.append(f"   {att} (<code>{att_pts}</code>) vs {dff} (<code>{def_pts}</code>)")
        dt = b.get("dropTargets") or {}
        tier_badges = []
        for tk, t_ico, t_lbl in (("t4", "🟣", "T4"), ("t5", "🟡", "T5"), ("t6", "🔴", "T6")):
            tinfo = dt.get(tk)
            if isinstance(tinfo, dict) and tinfo.get("has_drop"):
                tier_badges.append(f"{t_ico} {t_lbl}: <code>{format_int(tinfo.get('min_damage'))}</code>")
        if tier_badges:
            entry.append("   " + " • ".join(tier_badges))
        elif rc.get("has_purple"):
            dmg = format_int(rc["min_damage_for_purple"])
            item = escape_html(rc["last_purple_item"]["name"])
            entry.append(f"   🟣 Раунд: <code>{dmg}</code> (#<code>{rc['cutoff_rank']}</code> • {item})")
        if bc.get("has_purple"):
            b_dmg = format_int(bc["min_damage_for_purple"])
            b_item = escape_html(bc["last_purple_item"]["name"])
            entry.append(f"   Битва: <code>{b_dmg}</code> (#<code>{bc['cutoff_rank']}</code> • {b_item})")
        entry.append(f"   <a href=\"{b['wareraUrl']}\">Відкрити на WarEra ↗</a>")
        blocks.append("\n".join(entry))

    tag_open = "<blockquote expandable>" if len(blocks) > 10 else "<blockquote>"
    return f"{header}\n{tag_open}" + "\n\n".join(blocks) + "</blockquote>"


def format_contracts_text(contracts: List[Dict[str, Any]], user_min: float, focused: Optional[Dict[str, Any]]) -> str:
    header = "💰 <b>АКТИВНІ БАУНТІ</b>"
    sub_parts = []
    if focused:
        sub_parts.append(f"🟡 Свій фокус: <b>{escape_html(focused['battle_name'])}</b>")
    elif user_min > 0:
        sub_parts.append(f"Фільтр: ≥ <code>{user_min:g}g / 1k</code>")

    if not contracts:
        return f"{header}\n<blockquote>⚪️ Активних баунті наразі немає.</blockquote>"

    blocks = []
    for idx, c in enumerate(contracts[:10], 1):
        reg = escape_html(c['region'])
        btype = "Війна" if c['type'] == 'war' else ("Повстання" if c['type'] == 'resistance' else escape_html(str(c['type']).capitalize()))
        side_tag = "Атака" if c['side'] == 'attacker' else "Оборона"
        country = f"{c['flag']} {escape_html(c['country'])}"
        rate = c['ratePer1k']
        pool = format_int(int(round(float(c['pool'] or 0))))
        dot = "🔴" if c['isSniperWindow'] else ("🟡" if (focused and focused.get('battle_id') == c['battleId']) else "🟢")
        blocks.append(
            f"{dot} <b>{idx}. {reg}</b> (<i>{btype}</i> • {side_tag} {country})\n"
            f"   Ставка: <code>{rate}g/1k</code> • Пул: <code>{pool}g</code> • <a href=\"{c['wareraUrl']}\">У гру ↗</a>"
        )

    sub_line = ("\n" + " • ".join(sub_parts)) if sub_parts else ""
    return f"{header}{sub_line}\n<blockquote expandable>\n" + "\n\n".join(blocks) + "\n</blockquote>"


def format_auctions_text(auctions: List[Dict[str, Any]], user_min_budget: float = 0.0) -> str:
    header_filter = f" • ≥ <code>{user_min_budget:g}g</code>" if user_min_budget > 0 else ""
    header = f"🛡 <b>АКТИВНІ АУКЦІОНИ</b>{header_filter}"
    if not auctions:
        return f"{header}\n<blockquote>⚪️ Відкритих аукціонів контрактів наразі немає.</blockquote>"

    blocks = []
    for idx, a in enumerate(auctions[:10], 1):
        reg = escape_html(a['region'])
        side_label = "Атака" if a['side'] == 'attacker' else "Оборона"
        country = f"{a['flag']} {escape_html(a['country'])}"
        budget = format_int(int(round(float(a['budget'] or 0))))
        min_dmg = int(a.get('minimumDamage', 0) or 0)
        rate = a['ratePer1k']
        r_num = a.get('roundNumber')
        scope_label = "Вся битва" if a.get('isFullBattle') or r_num is None else f"Р#{r_num}"
        bids = a['bidsCount']

        time_sec = int(a.get('timeRemainingSec', 0))
        if time_sec > 0:
            mins, secs = divmod(time_sec, 60)
            time_str = f"{mins}хв {secs:02d}с"
        else:
            time_str = "фініш"

        min_dmg_short = _short_dmg(min_dmg) if min_dmg > 0 else "0"
        dot = "🔴" if 0 < time_sec <= 120 else "🟢"
        blocks.append(
            f"{dot} <b>{idx}. {reg}</b> (<code>{scope_label}</code> • {side_label} {country})\n"
            f"   <code>{budget}g</code> (<code>{rate}g/1k</code>) • <code>{min_dmg_short}</code> шкоди • <code>{time_str}</code> • <code>{bids}</code> ст. • <a href=\"{a['wareraUrl']}\">У гру ↗</a>"
        )

    return f"{header}\n<blockquote expandable>\n" + "\n\n".join(blocks) + "\n</blockquote>"


async def format_focus_select_screen(subscribers_db: Any, chat_id: Optional[str] = None, page: int = 0) -> Tuple[str, dict]:
    from bot_keyboards import build_focus_select_keyboard
    try:
        analyzer = get_shared_battle_analyzer()
        active_list = await analyzer.get_active_battles_for_focus()
    except Exception as e:
        logger.error(f"Error getting active battles for focus: {e}")
        active_list = []

    focused = subscribers_db.get_user_focused_battle(chat_id) if chat_id else None
    cur_focus_text = ""
    if focused:
        f_side = focused.get("side", "all")
        side_badge = "Атака" if f_side == "attacker" else ("Оборона" if f_side == "defender" else "Обидві сторони")
        cur_focus_text = f"🟡 Поточний фокус: <b>{escape_html(focused['battle_name'])}</b> (<i>{side_badge}</i>)\n"

    page_size = 10
    total_items = len(active_list)
    total_pages = max(1, (total_items + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    page_battles = active_list[page * page_size : (page + 1) * page_size]

    text = (
        f"🎯 <b>ВИБІР БИТВИ ДЛЯ БАУНТІ (Всього: {total_items})</b>\n"
        "<blockquote>\n"
        f"{cur_focus_text}"
        f"Стор. <code>{page + 1}/{total_pages}</code> • або <code>/focus &lt;назва&gt;</code>\n"
        "Ручний фокус замінює авто-ордери країни до скидання або кінця бою.\n"
        "</blockquote>"
    )
    kb = build_focus_select_keyboard(page_battles, page, total_pages, focused.get("battle_id") if focused else None)
    return text, kb


async def format_focus_side_screen(subscribers_db: Any, battle_id: str, chat_id: Optional[str] = None) -> Tuple[str, dict]:
    from bot_keyboards import build_focus_side_keyboard
    try:
        analyzer = get_shared_battle_analyzer()
        active_list = await analyzer.get_active_battles_for_focus()
        b_match = next((b for b in active_list if b.get('battleId') == battle_id), None)
        if not b_match:
            raw_b = await analyzer.fetch_active_battles()
            raw = next((b for b in raw_b if b.get('_id') == battle_id), None)
            if raw:
                def_c = raw.get('defender', {}).get('country')
                att_c = raw.get('attacker', {}).get('country')
                reg_id = raw.get('defender', {}).get('region')
                b_match = {
                    'battleId': battle_id,
                    'regionName': analyzer._regions_cache.get(reg_id, {}).get('name', 'Битва'),
                    'roundNumber': raw.get('currentRound', {}).get('number', 1),
                    'attackerCountry': analyzer._countries_cache.get(att_c, {}).get('name', 'Атака'),
                    'attackerFlag': analyzer._countries_cache.get(att_c, {}).get('flag', '🏳️'),
                    'defenderCountry': analyzer._countries_cache.get(def_c, {}).get('name', 'Оборона'),
                    'defenderFlag': analyzer._countries_cache.get(def_c, {}).get('flag', '🏳️'),
                    'attackerRate': 0.0,
                    'defenderRate': 0.0,
                    'hasBounty': False,
                }
    except Exception as e:
        logger.error(f"Error in format_focus_side_screen: {e}")
        b_match = None

    if not b_match:
        text = "⚪️ <b>Битву не знайдено або вона вже завершилася.</b>"
        kb = {
            "inline_keyboard": [
                [
                    {"text": "⬅️ Назад", "callback_data": "menu_bounty_focus_select"},
                    {"text": "🔄 Оновити", "callback_data": "menu_bounty_focus_select"},
                    {"text": "🏠 Меню", "callback_data": "menu_main"},
                ]
            ]
        }
        return text, kb

    reg_name = escape_html(b_match.get('regionName', 'Битва'))
    r_num = b_match.get('roundNumber', 1)
    att_c = escape_html(b_match.get('attackerCountry', 'Атака'))
    att_f = b_match.get('attackerFlag', '🏳️')
    def_c = escape_html(b_match.get('defenderCountry', 'Оборона'))
    def_f = b_match.get('defenderFlag', '🏳️')

    att_rate = b_match.get('attackerRate', 0.0)
    def_rate = b_match.get('defenderRate', 0.0)
    att_rate_str = f" • <code>{att_rate}g/1k</code>" if att_rate > 0 else ""
    def_rate_str = f" • <code>{def_rate}g/1k</code>" if def_rate > 0 else ""

    text = (
        f"🎯 <b>ВИБІР СТОРОНИ • {reg_name}</b>\n"
        "<blockquote>\n"
        f"Раунд #<code>{r_num}</code>\n"
        f"Атака: {att_f} <b>{att_c}</b>{att_rate_str}\n"
        f"Оборона: {def_f} <b>{def_c}</b>{def_rate_str}\n"
        "</blockquote>"
    )
    kb = build_focus_side_keyboard(battle_id, b_match.get('attackerCountry', 'Атака'), b_match.get('defenderCountry', 'Оборона'), att_f, def_f)
    return text, kb


async def format_focus_confirmed_screen(battle_id: str, side: str = "all") -> Tuple[str, dict]:
    from bot_keyboards import build_focus_confirmed_keyboard
    analyzer = get_shared_battle_analyzer()
    active_list = await analyzer.get_active_battles_for_focus()
    b_match = next((b for b in active_list if b.get('battleId') == battle_id), None)
    reg_name = escape_html(b_match.get('regionName', 'Битва') if b_match else "Битва")
    att_c = escape_html(b_match.get('attackerCountry', 'Атака') if b_match else 'Атака')
    att_f = b_match.get('attackerFlag', '🏳️') if b_match else '🏳️'
    def_c = escape_html(b_match.get('defenderCountry', 'Оборона') if b_match else 'Оборона')
    def_f = b_match.get('defenderFlag', '🏳️') if b_match else '🏳️'

    side_labels = {
        "attacker": f"Тільки Атака ({att_f} {att_c})",
        "defender": f"Тільки Оборона ({def_f} {def_c})",
        "all": "Обидві сторони",
    }
    side_label = side_labels.get(side, "Обидві сторони")

    bounty_line = ""
    if b_match:
        att_r = b_match.get('attackerRate', 0.0)
        def_r = b_match.get('defenderRate', 0.0)
        if side == "attacker" and att_r > 0:
            bounty_line = f"\nСтавка: <code>{att_r}g / 1k</code>"
        elif side == "defender" and def_r > 0:
            bounty_line = f"\nСтавка: <code>{def_r}g / 1k</code>"
        elif side == "all" and b_match.get('hasBounty'):
            bounty_line = f"\nМакс. ставка: <code>{b_match.get('maxBountyRate')}g / 1k</code>"

    confirm_text = (
        f"🟡 <b>СВІЙ ФОКУС • {reg_name}</b>\n"
        "<blockquote>\n"
        f"Сторона: <b>{side_label}</b>{bounty_line}\n"
        "Замінює авто-ордери країни. Скинеться автоматично після кінця бою.\n"
        "</blockquote>"
    )
    confirm_kb = build_focus_confirmed_keyboard(battle_id)
    return confirm_text, confirm_kb
