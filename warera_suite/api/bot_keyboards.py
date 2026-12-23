"""
Telegram Inline Keyboard Builders for WarEra Sniper Bot.
Tactical Minimalism 2-level scenario & role menu architecture with uniform bottom navigation bar.
"""

from typing import Dict, Any, List, Optional
import config


def _nav_row(back_cb: Optional[str], refresh_cb: str) -> List[Dict[str, str]]:
    row: List[Dict[str, str]] = []
    if back_cb:
        row.append({"text": "⬅️ Назад", "callback_data": back_cb})
    row.append({"text": "🔄 Оновити", "callback_data": refresh_cb})
    row.append({"text": "🏠 Меню", "callback_data": "menu_main"})
    return row


def build_main_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    is_admin = subscribers_db.is_admin(chat_id) if chat_id else False
    is_officer = subscribers_db.is_contract_officer(chat_id) if chat_id else False

    rows = [
        [
            {"text": "🎯 Снайп", "callback_data": "sniper_cmd_snipe"},
            {"text": "⚔️ Битви", "callback_data": "sniper_cmd_battles"},
        ],
        [
            {"text": "💰 Баунті", "callback_data": "menu_bounties"},
            {"text": "🏛 Донати", "callback_data": "menu_donations"},
        ],
        [
            {"text": "⚙️ Мої алерти", "callback_data": "menu_alerts"},
            {"text": "📢 Група", "callback_data": "menu_group"},
        ],
    ]
    if is_admin or is_officer:
        rows.append([
            {"text": "🛡 Контракти й аукціони", "callback_data": "menu_auctions"},
        ])

    return {"inline_keyboard": rows}


def build_alerts_hub_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    sniper_on = bool(prefs.get("sniper_alerts", True))
    user_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    user_mins = subscribers_db.get_user_sniper_minutes(chat_id) if chat_id else 20
    formatted_th = f"{user_th // 1000}k" if user_th < 1_000_000 else f"{user_th // 1_000_000}M"

    pill_on = bool(prefs.get("pill_regen_alerts", False))
    pill_quiet = bool(prefs.get("pill_quiet_mode", False))
    fighter = prefs.get("fighter_username") or "прив'язати"
    quiet_on = subscribers_db.is_quiet_hours_enabled(chat_id) if (chat_id and hasattr(subscribers_db, "is_quiet_hours_enabled")) else False

    return {
        "inline_keyboard": [
            [
                {"text": f"{'✅' if sniper_on else '❌'} Снайпер: {'УВІМК.' if sniper_on else 'ВИМК.'}", "callback_data": "sniper_toggle_alerts"},
                {"text": f"{'✅' if quiet_on else '❌'} Тихий 22–10", "callback_data": "toggle_quiet_hours"},
            ],
            [
                {"text": "🎯 Снайпер дропу (T4/T5/T6)", "callback_data": "menu_sniper"},
            ],
            [
                {"text": f"{'✅' if pill_on else '❌'} Пігулка XX:55", "callback_data": "pill_toggle_alerts"},
                {"text": f"{'🟡' if pill_quiet else '❌'} Пауза пігулки", "callback_data": "pill_toggle_quiet"},
            ],
            [
                {"text": f"👤 Боєць: {fighter[:18]}", "callback_data": "pill_set_fighter"},
            ],
            _nav_row("menu_main", "menu_alerts"),
        ]
    }


def build_donations_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    is_off = bool(
        chat_id and (subscribers_db.is_admin(chat_id) or subscribers_db.is_contract_officer(chat_id))
    )
    rows = [
        [
            {"text": "📅 За сьогодні", "callback_data": "donations_today"},
            {"text": "📊 За тиждень", "callback_data": "donations_week"},
        ],
        [
            {"text": "🔍 Пошук по клану", "callback_data": "donations_clan_search"},
        ],
    ]
    if is_off:
        rows.append([{"text": "🔄 Синхронізувати", "callback_data": "donations_sync"}])
    rows.append(_nav_row("menu_main", "menu_donations"))
    return {"inline_keyboard": rows}


def build_clan_search_results_keyboard(clans: List[Dict[str, Any]]) -> dict:
    rows = []
    for c in clans[:8]:
        mu_id = str(c.get("mu_id") or "").strip()
        if not mu_id:
            continue
        name = str(c.get("name") or mu_id).strip()
        tag = str(c.get("tag") or "").strip()
        cnt = c.get("members_count")
        prefix = f"[{tag}] " if tag else ""
        suffix = f" ({cnt})" if cnt else ""
        label = f"{prefix}{name}{suffix}"[:40]
        rows.append([{"text": label, "callback_data": f"clan_don_sel_{mu_id}"}])
    rows.append([{"text": "🔍 Новий пошук", "callback_data": "donations_clan_search"}])
    rows.append(_nav_row("menu_donations", "donations_clan_search"))
    return {"inline_keyboard": rows}


def build_clan_report_keyboard(mu_id: str, active_period: str = "today") -> dict:
    def _lbl(period: str, title: str) -> str:
        return f"• {title}" if active_period == period else title

    return {
        "inline_keyboard": [
            [
                {"text": _lbl("today", "📅 День"), "callback_data": f"clan_don_p_{mu_id}_today"},
                {"text": _lbl("week", "📊 Тиждень"), "callback_data": f"clan_don_p_{mu_id}_week"},
                {"text": _lbl("all", "📈 Весь час"), "callback_data": f"clan_don_p_{mu_id}_all"},
            ],
            [
                {"text": "🔍 Інший клан", "callback_data": "donations_clan_search"},
            ],
            _nav_row("menu_donations", f"clan_don_p_{mu_id}_{active_period}"),
        ]
    }


def _short_dmg_btn(val: int) -> str:
    if val >= 1_000_000:
        return f"{val / 1_000_000:g}M"
    if val >= 1_000:
        return f"{val // 1_000}k"
    return str(val)


def build_sniper_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    t4_on = bool(prefs.get("sniper_alerts", True))
    t4_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    t4_mins = subscribers_db.get_user_sniper_minutes(chat_id) if chat_id else 20

    t5_cfg = subscribers_db.get_user_tier_settings(chat_id, "t5") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 350000, "minutes": 20}
    t6_cfg = subscribers_db.get_user_tier_settings(chat_id, "t6") if (chat_id and hasattr(subscribers_db, "get_user_tier_settings")) else {"enabled": False, "max_damage": 1000000, "minutes": 25}

    return {
        "inline_keyboard": [
            [
                {"text": f"{'✅' if t4_on else '❌'} 🟣 T4", "callback_data": "tier_toggle_t4"},
                {"text": f"{'✅' if t5_cfg['enabled'] else '❌'} 🟡 T5", "callback_data": "tier_toggle_t5"},
                {"text": f"{'✅' if t6_cfg['enabled'] else '❌'} 🔴 T6", "callback_data": "tier_toggle_t6"},
            ],
            [
                {"text": f"🟣 Ліміт: ≤ {_short_dmg_btn(t4_th)}", "callback_data": "sniper_menu_threshold"},
                {"text": f"🟣 Вікно: ≤ {t4_mins} хв", "callback_data": "sniper_menu_minutes"},
            ],
            [
                {"text": f"🟡 Ліміт: ≤ {_short_dmg_btn(int(t5_cfg['max_damage']))}", "callback_data": "tier_menu_th_t5"},
                {"text": f"🟡 Вікно: ≤ {int(t5_cfg['minutes'])} хв", "callback_data": "tier_menu_mins_t5"},
            ],
            [
                {"text": f"🔴 Ліміт: ≤ {_short_dmg_btn(int(t6_cfg['max_damage']))}", "callback_data": "tier_menu_th_t6"},
                {"text": f"🔴 Вікно: ≤ {int(t6_cfg['minutes'])} хв", "callback_data": "tier_menu_mins_t6"},
            ],
            _nav_row("menu_main", "menu_sniper"),
        ]
    }


def build_tier_threshold_keyboard(tier: str) -> dict:
    t = str(tier).lower()
    if t == "t6":
        presets = [("500k", 500_000), ("1M", 1_000_000), ("1.5M", 1_500_000)]
    else:
        presets = [("200k", 200_000), ("350k", 350_000), ("500k", 500_000)]
    return {
        "inline_keyboard": [
            [{"text": lbl, "callback_data": f"tier_set_th_{t}_{val}"} for lbl, val in presets],
            [{"text": "✏️ Свій", "callback_data": f"tier_set_th_custom_{t}"}],
            _nav_row("menu_sniper", f"tier_menu_th_{t}"),
        ]
    }


def build_tier_minutes_keyboard(tier: str) -> dict:
    t = str(tier).lower()
    mins_list = [10, 15, 25, 30] if t == "t6" else [10, 15, 20, 30]
    return {
        "inline_keyboard": [
            [{"text": f"{m} хв", "callback_data": f"tier_set_mins_{t}_{m}"} for m in mins_list],
            [{"text": "✏️ Свій", "callback_data": f"tier_set_mins_custom_{t}"}],
            _nav_row("menu_sniper", f"tier_menu_mins_{t}"),
        ]
    }


def build_sniper_minutes_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "1 хв", "callback_data": "sniper_set_mins_1"},
                {"text": "3 хв", "callback_data": "sniper_set_mins_3"},
                {"text": "5 хв", "callback_data": "sniper_set_mins_5"},
            ],
            [
                {"text": "10 хв", "callback_data": "sniper_set_mins_10"},
                {"text": "15 хв", "callback_data": "sniper_set_mins_15"},
                {"text": "20 хв", "callback_data": "sniper_set_mins_20"},
            ],
            [
                {"text": "✍️ Ввести вручну", "callback_data": "sniper_set_mins_custom"},
            ],
            _nav_row("menu_alerts", "sniper_menu_minutes"),
        ]
    }


def build_bounties_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    contract_on = bool(prefs.get("contract_alerts", False))
    min_rate = subscribers_db.get_user_min_bounty_rate(chat_id) if chat_id else 0.0
    rate_btn = f"{min_rate:g}g" if min_rate > 0 else "всі"
    focused_list = subscribers_db.get_user_focused_battles(chat_id) if chat_id else []

    rows = [
        [
            {"text": f"{'✅' if contract_on else '❌'} Алерти: {'УВІМК.' if contract_on else 'ВИМК.'}", "callback_data": "sniper_toggle_contracts"},
            {"text": f"💵 Ставка: {rate_btn}", "callback_data": "sniper_menu_bounty_rate"},
        ],
    ]

    for f in focused_list[:4]:
        b_id = f["battle_id"]
        b_name = f.get("battle_name", "Битва")[:14]
        side_icon = "🔴" if f.get("side") == "attacker" else ("🛡" if f.get("side") == "defender" else "⚔️")
        rows.append([
            {"text": f"🔄 {side_icon} {b_name}", "callback_data": f"focus_select_side_{b_id}"},
            {"text": "✖️ Прибрати", "callback_data": f"bounty_unfocus_one_{b_id}"},
        ])

    if focused_list:
        rows.append([
            {"text": "🎯 Обрати іншу битву", "callback_data": "menu_bounty_focus_select"},
            {"text": "↩️ Повернути ордери країни", "callback_data": "bounty_unfocus"},
        ])
    else:
        rows.append([
            {"text": "🎯 Обрати іншу битву", "callback_data": "menu_bounty_focus_select"},
        ])

    rows.append([{"text": "📋 Усі активні баунті", "callback_data": "sniper_cmd_contracts"}])
    rows.append(_nav_row("menu_main", "menu_bounties"))
    return {"inline_keyboard": rows}


def build_auctions_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    is_admin = subscribers_db.is_admin(chat_id) if chat_id else False
    is_officer = subscribers_db.is_contract_officer(chat_id) if chat_id else False
    cfg = subscribers_db.get_global_contract_config()
    min_budget = float(cfg.get("min_budget", 0.0) or 0.0)
    min_rate = float(cfg.get("min_rate_per_1k", 0.0) or 0.0)
    auto_orders = bool(cfg.get("auto_focus_country_orders", True))
    manual_ovr = bool(cfg.get("manual_override", False))
    contract_paused = bool(cfg.get("contract_paused", False))

    budget_btn = f"≥ {min_budget:g}g" if min_budget > 0 else "всі"
    rate_btn = f"≥ {min_rate:g}g/1k" if min_rate > 0 else "всі"
    officers_count = len(subscribers_db.get_contract_officer_chat_ids(include_paused=True))

    rows = [
        [{"text": "📜 Усі аукціони", "callback_data": "cmd_list_auctions"}],
    ]
    if is_officer:
        officer_on = subscribers_db.is_officer_alerts_enabled(chat_id)
        rows.append([
            {"text": f"{'✅' if officer_on else '❌'} Мої пуші аукціонів: {'УВІМК.' if officer_on else 'ВИМК.'}", "callback_data": "officer_toggle_alerts"},
        ])
    if is_admin:
        rows.append([{"text": f"👮 Офіцери ({officers_count})", "callback_data": "menu_contract_officers"}])
        rows.append([
            {"text": f"{'✅' if auto_orders else '❌'} Ордери: {'УВІМК.' if auto_orders else 'ВИМК.'}", "callback_data": "admin_toggle_auto_orders"},
            {"text": f"{'🟡' if manual_ovr else '❌'} Турбо: {'УВІМК.' if manual_ovr else 'ВИМК.'}", "callback_data": "admin_toggle_manual_turbo"},
        ])
        rows.append([
            {"text": f"{'🟡' if contract_paused else '✅'} Пауза (контракт взято): {'ТАК' if contract_paused else 'НІ'}", "callback_data": "admin_toggle_contract_pause"},
        ])
        rows.append([
            {"text": f"💰 Бюджет: {budget_btn}", "callback_data": "menu_auction_budget"},
            {"text": f"💵 Ставка: {rate_btn}", "callback_data": "menu_auction_rate"},
        ])

    rows.append(_nav_row("menu_main", "menu_auctions"))
    return {"inline_keyboard": rows}


def build_contract_officers_keyboard(subscribers_db: Any) -> dict:
    subs = subscribers_db.get_all_subscribers()
    rows = []
    for cid, u in sorted(subs.items(), key=lambda kv: str(kv[1].get("username") or kv[0]).lower())[:20]:
        if not subscribers_db.is_authorized(cid):
            continue
        is_off = bool(u.get("is_contract_officer", False))
        alerts_on = bool(u.get("officer_alerts_enabled", True))
        if is_off:
            ico = "✅" if alerts_on else "🟡"
        else:
            ico = "❌"
        uname = u.get("username") or u.get("first_name") or cid
        rows.append([{"text": f"{ico} {uname}", "callback_data": f"toggle_officer_{cid}"}])
    rows.append(_nav_row("menu_auctions", "menu_contract_officers"))
    return {"inline_keyboard": rows}


def build_group_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    gs = subscribers_db.get_user_group_settings(chat_id) if chat_id else {
        "enabled": False, "group_chat_id": None, "topic_id": None, "ping_format": "username",
        "events": {"sniper": True, "bounty": True, "auction": True, "contract_won": True},
    }
    en_txt = f"{'✅' if gs['enabled'] else '❌'} Пінги: {'УВІМК.' if gs['enabled'] else 'ВИМК.'}"
    fmt_txt = "Формат: @username" if gs["ping_format"] == "username" else "Формат: user_id"
    ev = gs["events"]

    return {
        "inline_keyboard": [
            [{"text": en_txt, "callback_data": "group_toggle_enabled"}, {"text": fmt_txt, "callback_data": "group_toggle_format"}],
            [{"text": "💬 Вказати ID групи / топіка", "callback_data": "group_set_chat"}],
            [
                {"text": f"{'✅' if ev.get('sniper', True) else '❌'} Фіол", "callback_data": "group_toggle_ev_sniper"},
                {"text": f"{'✅' if ev.get('bounty', True) else '❌'} Баунті", "callback_data": "group_toggle_ev_bounty"},
            ],
            [
                {"text": f"{'✅' if ev.get('t5', False) else '❌'} 🟡 Жовті (T5)", "callback_data": "group_toggle_ev_t5"},
                {"text": f"{'✅' if ev.get('t6', False) else '❌'} 🔴 Червоні (T6)", "callback_data": "group_toggle_ev_t6"},
            ],
            [
                {"text": f"{'✅' if ev.get('auction', True) else '❌'} Аукціони", "callback_data": "group_toggle_ev_auction"},
                {"text": f"{'✅' if ev.get('contract_won', True) else '❌'} Взятий", "callback_data": "group_toggle_ev_contract_won"},
            ],
            _nav_row("menu_main", "menu_group"),
        ]
    }


def build_pill_regen_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    enabled = prefs.get("pill_regen_alerts", False)
    quiet = prefs.get("pill_quiet_mode", False)
    fighter = prefs.get("fighter_username") or "не прив'язано"

    en_txt = f"{'✅' if enabled else '❌'} Реген: {'УВІМК.' if enabled else 'ВИМК.'}"
    q_txt = f"{'🟡' if quiet else '❌'} Пауза: {'УВІМК.' if quiet else 'ВИМК.'}"

    return {
        "inline_keyboard": [
            [{"text": en_txt, "callback_data": "pill_toggle_alerts"}, {"text": q_txt, "callback_data": "pill_toggle_quiet"}],
            [{"text": f"👤 Боєць: {fighter[:18]}", "callback_data": "pill_set_fighter"}],
            _nav_row("menu_alerts", "menu_pill_regen"),
        ]
    }


def build_contracts_keyboard(subscribers_db: Any, contracts: List[Dict[str, Any]], chat_id: Optional[str] = None) -> dict:
    focused = subscribers_db.get_user_focused_battle(chat_id) if chat_id else None
    rows = []
    seen_bids = set()
    focus_btns = []
    for c in contracts[:6]:
        bid = c.get('battleId')
        if not bid or bid in seen_bids:
            continue
        seen_bids.add(bid)
        reg = c.get('region', 'Битва')
        is_cur = focused and focused.get('battle_id') == bid
        icon = "🟡" if is_cur else "🎯"
        focus_btns.append({"text": f"{icon} {reg[:14]}", "callback_data": f"focus_select_side_{bid}"})
        if len(focus_btns) == 2:
            rows.append(focus_btns)
            focus_btns = []
    if focus_btns:
        rows.append(focus_btns)

    if focused:
        rows.append([{"text": "↩️ Повернути ордери країни", "callback_data": "bounty_unfocus"}])
    else:
        rows.append([{"text": "🎯 Обрати іншу битву", "callback_data": "menu_bounty_focus_select"}])

    rows.append(_nav_row("menu_bounties", "sniper_cmd_contracts"))
    return {"inline_keyboard": rows}


def build_threshold_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "≤ 25k", "callback_data": "set_th_25000"},
                {"text": "≤ 50k", "callback_data": "set_th_50000"},
                {"text": "≤ 75k", "callback_data": "set_th_75000"},
            ],
            [
                {"text": "≤ 100k", "callback_data": "set_th_100000"},
                {"text": "≤ 150k", "callback_data": "set_th_150000"},
                {"text": "≤ 250k", "callback_data": "set_th_250000"},
            ],
            [
                {"text": "≤ 500k", "callback_data": "set_th_500000"},
                {"text": "≤ 1M", "callback_data": "set_th_1000000"},
                {"text": "≤ 2M", "callback_data": "set_th_2000000"},
            ],
            [{"text": "✍️ Ввести вручну", "callback_data": "sniper_set_th_custom"}],
            _nav_row("menu_alerts", "sniper_menu_threshold"),
        ]
    }


def build_rate_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "всі", "callback_data": "set_rate_0"},
                {"text": "≥ 0.05g", "callback_data": "set_rate_0.05"},
                {"text": "≥ 0.1g", "callback_data": "set_rate_0.1"},
            ],
            [
                {"text": "≥ 0.15g", "callback_data": "set_rate_0.15"},
                {"text": "≥ 0.2g", "callback_data": "set_rate_0.2"},
                {"text": "≥ 0.3g", "callback_data": "set_rate_0.3"},
            ],
            [
                {"text": "≥ 0.5g", "callback_data": "set_rate_0.5"},
                {"text": "≥ 1g", "callback_data": "set_rate_1.0"},
                {"text": "≥ 2g", "callback_data": "set_rate_2.0"},
            ],
            _nav_row("menu_bounties", "sniper_menu_bounty_rate"),
        ]
    }


def build_budget_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "всі", "callback_data": "set_cb_0"},
                {"text": "≥ 25g", "callback_data": "set_cb_25"},
                {"text": "≥ 50g", "callback_data": "set_cb_50"},
            ],
            [
                {"text": "≥ 100g", "callback_data": "set_cb_100"},
                {"text": "≥ 200g", "callback_data": "set_cb_200"},
                {"text": "≥ 500g", "callback_data": "set_cb_500"},
            ],
            _nav_row("menu_auctions", "menu_auction_budget"),
        ]
    }


def build_focus_select_keyboard(page_items: List[Dict[str, Any]], page: int, total_pages: int, focused_bid: Any = None, prefix: str = "focus", back_cb: str = "menu_bounties") -> dict:
    focused_set = focused_bid if isinstance(focused_bid, (set, list, tuple)) else ({focused_bid} if focused_bid else set())
    rows = []
    for b in page_items:
        bid = b['battleId']
        reg = b.get('regionName') or b.get('region') or 'Битва'
        btype = "⚔️" if b.get('type') == 'war' else "✊"
        is_cur = (bid in focused_set)
        status_icon = "🟡 " if is_cur else ""
        rows.append([{"text": f"{status_icon}{btype} {reg[:18]}", "callback_data": f"{prefix}_select_side_{bid}"}])

    nav_row = []
    if page > 0:
        nav_row.append({"text": "⬅️ Попередня", "callback_data": f"{prefix}_page_{page-1}"})
    if page < total_pages - 1:
        nav_row.append({"text": "Наступна ➡️", "callback_data": f"{prefix}_page_{page+1}"})
    if nav_row:
        rows.append(nav_row)

    if focused_set:
        unfocus_cb = "bounty_unfocus" if prefix == "focus" else "contract_unfocus"
        unfocus_lbl = "↩️ Повернути ордери країни" if prefix == "focus" else "✖️ Скинути всі обрані"
        rows.append([{"text": unfocus_lbl, "callback_data": unfocus_cb}])

    refresh_cb = "menu_bounty_focus_select" if prefix == "focus" else "menu_contract_focus_select"
    rows.append(_nav_row(back_cb, refresh_cb))
    return {"inline_keyboard": rows}


def build_focus_side_keyboard(battle_id: str, att_country: str, def_country: str, att_flag: str, def_flag: str, prefix: str = "focus", select_cb: str = "menu_bounty_focus_select", back_cb: str = "menu_bounties") -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": f"🔴 Атака ({att_flag} {att_country[:12]})", "callback_data": f"{prefix}_set_{battle_id}_attacker"},
                {"text": f"🛡 Оборона ({def_flag} {def_country[:12]})", "callback_data": f"{prefix}_set_{battle_id}_defender"},
            ],
            [{"text": "⚖️ Обидві сторони", "callback_data": f"{prefix}_set_{battle_id}_all"}],
            _nav_row(select_cb, f"{prefix}_select_side_{battle_id}"),
        ]
    }


def build_focus_confirmed_keyboard(battle_id: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "🔄 Сторона", "callback_data": f"focus_select_side_{battle_id}"},
                {"text": "↩️ Повернути ордери країни", "callback_data": "bounty_unfocus"},
            ],
            [{"text": "📋 Усі активні баунті", "callback_data": "sniper_cmd_contracts"}],
            _nav_row("menu_bounties", f"focus_select_side_{battle_id}"),
        ]
    }
