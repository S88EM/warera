"""
Telegram Inline Keyboard Builders for WarEra Sniper Bot.
Provides modular keyboards for menus, thresholds, bounties, auctions, and focus selection.
"""

from typing import Dict, Any, List, Optional
import config


def build_main_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    user_prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    is_admin = subscribers_db.is_admin(chat_id) if chat_id else False
    is_officer = subscribers_db.is_contract_officer(chat_id) if chat_id else False
    sniper_on = user_prefs.get("sniper_alerts", True)
    contract_on = user_prefs.get("contract_alerts", False)

    toggle_sniper_text = "🎯 Снайпер: 🟢 ВКЛ" if sniper_on else "🎯 Снайпер: 🔴 ВИКЛ"
    toggle_contract_text = "💰 Баунті: 🟢 ВКЛ" if contract_on else "💰 Баунті: 🔴 ВИКЛ"

    rows = [
        [
            {"text": "🎯 Снайпер фіолу ➡️", "callback_data": "menu_sniper"},
            {"text": "💰 Баунті (Виплати) ➡️", "callback_data": "menu_bounties"},
        ],
        [
            {"text": toggle_sniper_text, "callback_data": "sniper_toggle_alerts"},
            {"text": toggle_contract_text, "callback_data": "sniper_toggle_contracts"},
        ],
        [
            {"text": "🔔 Групові пінги ➡️", "callback_data": "menu_group"},
            {"text": "💊 Реген під пігулкою ➡️", "callback_data": "menu_pill_regen"},
        ],
        [
            {"text": "🪙 Донати: Сьогодні", "callback_data": "donations_today"},
            {"text": "📊 Донати: Тиждень", "callback_data": "donations_week"},
        ],
    ]
    if is_officer:
        officer_on = subscribers_db.is_officer_alerts_enabled(chat_id)
        officer_btn = {
            "text": "📜 Пуші аукціонів: 🟢 ВКЛ" if officer_on else "📜 Пуші аукціонів: 🔴 ВИКЛ",
            "callback_data": "officer_toggle_alerts",
        }
    else:
        officer_btn = None

    quiet_on = subscribers_db.is_quiet_hours_enabled(chat_id) if (chat_id and hasattr(subscribers_db, "is_quiet_hours_enabled")) else False
    quiet_text = "🌙 Тихий режим (22–10): 🟢 ВКЛ" if quiet_on else "🌙 Тихий режим (22–10): ⚪ ВИКЛ"

    if is_admin:
        rows.insert(1, [
            {"text": "📜 Контракти (Аукціони) ➡️", "callback_data": "menu_auctions"},
            {"text": "🔄 Оновити статус", "callback_data": "sniper_cmd_status"},
        ])
        rows.append([{"text": quiet_text, "callback_data": "toggle_quiet_hours"}])
        if officer_btn:
            rows.append([officer_btn])
    else:
        last_row = [officer_btn] if officer_btn else []
        last_row.append({"text": "🔄 Оновити статус", "callback_data": "sniper_cmd_status"})
        rows.append(last_row)
        rows.append([{"text": quiet_text, "callback_data": "toggle_quiet_hours"}])

    return {"inline_keyboard": rows}


def build_sniper_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    user_th = subscribers_db.get_user_threshold(chat_id) if chat_id else getattr(config, "SNIPER_MAX_DAMAGE", 75000)
    user_mins = subscribers_db.get_user_sniper_minutes(chat_id) if chat_id else 20
    formatted_th = f"{user_th // 1000}k" if user_th < 1000000 else f"{user_th // 1000000}M"

    return {
        "inline_keyboard": [
            [
                {"text": f"🎯 Снайпер (≤ {user_mins} хв)", "callback_data": "sniper_cmd_snipe"},
                {"text": "⚔️ Всі битви з фіолом", "callback_data": "sniper_cmd_battles"},
            ],
            [
                {"text": f"⚙️ Поріг шкоди: ≤ {formatted_th}", "callback_data": "sniper_menu_threshold"},
                {"text": f"⏱ Час до кінця: ≤ {user_mins} хв", "callback_data": "sniper_menu_minutes"},
            ],
            [
                {"text": "🔙 Головне меню", "callback_data": "menu_main"}
            ]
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
            [
                {"text": "🔙 Назад до Снайпера", "callback_data": "menu_sniper"}
            ]
        ]
    }


def build_bounties_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    min_rate = subscribers_db.get_user_min_bounty_rate(chat_id) if chat_id else 0.0
    rate_btn = f"≥ {min_rate} 🪙" if min_rate > 0 else "Всі"
    focused_list = subscribers_db.get_user_focused_battles(chat_id) if chat_id else []

    rows = [
        [
            {"text": "💰 Список активних баунті", "callback_data": "sniper_cmd_contracts"},
        ]
    ]

    for f in focused_list:
        b_id = f["battle_id"]
        b_name = f.get("battle_name", "Битва")[:14]
        side_icon = "🔴" if f.get("side") == "attacker" else ("🛡" if f.get("side") == "defender" else "⚔️")
        rows.append([
            {"text": f"🔄 {side_icon} {b_name}", "callback_data": f"focus_select_side_{b_id}"},
            {"text": "❌ Прибрати", "callback_data": f"bounty_unfocus_one_{b_id}"},
        ])

    if focused_list:
        rows.append([
            {"text": "➕ Додати ще битву", "callback_data": "menu_bounty_focus_select"},
            {"text": "🗑 Скинути всі", "callback_data": "bounty_unfocus"},
        ])
    else:
        rows.append([
            {"text": "🎯 Додати битву у фокус", "callback_data": "menu_bounty_focus_select"},
        ])

    rows.append([
        {"text": f"💵 Змінити поріг ставки: {rate_btn}", "callback_data": "sniper_menu_bounty_rate"},
    ])
    rows.append([
        {"text": "🔙 Головне меню", "callback_data": "menu_main"}
    ])

    return {"inline_keyboard": rows}


def build_auctions_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    cfg = subscribers_db.get_global_contract_config()
    min_budget = float(cfg.get("min_budget", 0.0) or 0.0)
    min_rate = float(cfg.get("min_rate_per_1k", 0.0) or 0.0)
    auto_orders = bool(cfg.get("auto_focus_country_orders", True))
    manual_ovr = bool(cfg.get("manual_override", False))
    contract_paused = bool(cfg.get("contract_paused", False))

    budget_btn = f"≥ {min_budget:g} 🪙" if min_budget > 0 else "Всі"
    rate_btn = f"≥ {min_rate:g} 🪙/1k" if min_rate > 0 else "Всі"
    officers_count = len(subscribers_db.get_contract_officer_chat_ids(include_paused=True))

    rows = [
        [{"text": "📜 Всі контракти (Аукціони)", "callback_data": "cmd_list_auctions"}],
        [{"text": f"👮 Офіцери контрактів ({officers_count}) ➡️", "callback_data": "menu_contract_officers"}],
        [
            {"text": f"🎯 Авто-накази: {'🟢 ВКЛ' if auto_orders else '🔴 ВИКЛ'}", "callback_data": "admin_toggle_auto_orders"},
            {"text": f"⚡ Турбо (ручн.): {'🟢 ВКЛ' if manual_ovr else '🔴 ВИКЛ'}", "callback_data": "admin_toggle_manual_turbo"},
        ],
        [
            {"text": f"🏆 Контракт взято (пауза): {'🟢 ТАК' if contract_paused else '🔴 НІ'}", "callback_data": "admin_toggle_contract_pause"},
        ],
        [
            {"text": f"💰 Бюджет: {budget_btn}", "callback_data": "menu_auction_budget"},
            {"text": f"💵 Ставка: {rate_btn}", "callback_data": "menu_auction_rate"},
        ],
        [{"text": "🔙 Головне меню", "callback_data": "menu_main"}],
    ]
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
            ico = "👮 ✅" if alerts_on else "👮 ⏸"
        else:
            ico = "👤 ❌"
        uname = u.get("username") or u.get("first_name") or cid
        rows.append([{"text": f"{ico} {uname}", "callback_data": f"toggle_officer_{cid}"}])
    rows.append([{"text": "🔙 Назад до контрактів", "callback_data": "menu_auctions"}])
    return {"inline_keyboard": rows}


def build_group_menu_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    gs = subscribers_db.get_user_group_settings(chat_id) if chat_id else {
        "enabled": False, "group_chat_id": None, "topic_id": None, "ping_format": "username",
        "events": {"sniper": True, "bounty": True, "auction": True}
    }
    en_txt = "🔔 Групові пінги: 🟢 ВКЛ" if gs["enabled"] else "🔔 Групові пінги: 🔴 ВИКЛ"
    fmt_txt = "🏷 Формат: @username" if gs["ping_format"] == "username" else "🏷 Формат: За user_id"
    ev = gs["events"]
    s_ev = "🎯 Фіол: ✅" if ev.get("sniper", True) else "🎯 Фіол: ❌"
    b_ev = "💰 Баунті: ✅" if ev.get("bounty", True) else "💰 Баунті: ❌"
    a_ev = "📜 Контракти: ✅" if ev.get("auction", True) else "📜 Контракти: ❌"
    cw_ev = "⚔️ Взятий контракт: ✅" if ev.get("contract_won", True) else "⚔️ Взятий контракт: ❌"

    return {
        "inline_keyboard": [
            [{"text": en_txt, "callback_data": "group_toggle_enabled"}],
            [{"text": "💬 Вказати ID групи / топіка", "callback_data": "group_set_chat"}],
            [{"text": fmt_txt, "callback_data": "group_toggle_format"}],
            [
                {"text": s_ev, "callback_data": "group_toggle_ev_sniper"},
                {"text": b_ev, "callback_data": "group_toggle_ev_bounty"},
                {"text": a_ev, "callback_data": "group_toggle_ev_auction"},
            ],
            [{"text": cw_ev, "callback_data": "group_toggle_ev_contract_won"}],
            [{"text": "🔙 Головне меню", "callback_data": "menu_main"}],
        ]
    }


def build_pill_regen_keyboard(subscribers_db: Any, chat_id: Optional[str] = None) -> dict:
    prefs = subscribers_db.get_user_prefs(chat_id) if chat_id else {}
    enabled = prefs.get("pill_regen_alerts", False)
    quiet = prefs.get("pill_quiet_mode", False)
    fighter = prefs.get("fighter_username") or "не прив'язано"

    en_txt = "💊 Моніторинг регену: 🟢 ВКЛ" if enabled else "💊 Моніторинг регену: 🔴 ВИКЛ"
    q_txt = "🔕 Тихий режим (пауза): 🟡 ВКЛ" if quiet else "🔔 Тихий режим: ⚪ ВИКЛ"

    return {
        "inline_keyboard": [
            [{"text": en_txt, "callback_data": "pill_toggle_alerts"}],
            [{"text": q_txt, "callback_data": "pill_toggle_quiet"}],
            [{"text": f"👤 Боєць: {fighter[:18]}", "callback_data": "pill_set_fighter"}],
            [{"text": "🔙 Головне меню", "callback_data": "menu_main"}],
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
        icon = "✅" if is_cur else "🎯"
        focus_btns.append({"text": f"{icon} Фокус: {reg[:13]}", "callback_data": f"focus_select_side_{bid}"})
        if len(focus_btns) == 2:
            rows.append(focus_btns)
            focus_btns = []
    if focus_btns:
        rows.append(focus_btns)

    if focused:
        rows.append([
            {"text": f"❌ Скинути фокус ({focused['battle_name'][:16]})", "callback_data": "bounty_unfocus"}
        ])
    else:
        rows.append([
            {"text": "🎯 Слідкувати за іншою битвою", "callback_data": "menu_bounty_focus_select"}
        ])

    rows.append([
        {"text": "🔙 Меню Баунті", "callback_data": "menu_bounties"}
    ])
    return {"inline_keyboard": rows}


def build_threshold_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "≤ 25k dmg", "callback_data": "set_th_25000"},
                {"text": "≤ 50k dmg", "callback_data": "set_th_50000"},
                {"text": "≤ 75k dmg", "callback_data": "set_th_75000"},
            ],
            [
                {"text": "≤ 100k dmg", "callback_data": "set_th_100000"},
                {"text": "≤ 150k dmg", "callback_data": "set_th_150000"},
                {"text": "≤ 250k dmg", "callback_data": "set_th_250000"},
            ],
            [
                {"text": "≤ 500k dmg", "callback_data": "set_th_500000"},
                {"text": "≤ 1M dmg", "callback_data": "set_th_1000000"},
                {"text": "≤ 2M dmg", "callback_data": "set_th_2000000"},
            ],
            [
                {"text": "✍️ Ввести вручну", "callback_data": "sniper_set_th_custom"},
            ],
            [
                {"text": "🔙 Назад до меню снайпера", "callback_data": "menu_sniper"}
            ]
        ]
    }


def build_rate_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Всі (0 🪙)", "callback_data": "set_rate_0"},
                {"text": "≥ 0.05 🪙", "callback_data": "set_rate_0.05"},
                {"text": "≥ 0.1 🪙", "callback_data": "set_rate_0.1"},
            ],
            [
                {"text": "≥ 0.15 🪙", "callback_data": "set_rate_0.15"},
                {"text": "≥ 0.2 🪙", "callback_data": "set_rate_0.2"},
                {"text": "≥ 0.3 🪙", "callback_data": "set_rate_0.3"},
            ],
            [
                {"text": "≥ 0.5 🪙", "callback_data": "set_rate_0.5"},
                {"text": "≥ 1.0 🪙", "callback_data": "set_rate_1.0"},
                {"text": "≥ 2.0 🪙", "callback_data": "set_rate_2.0"},
            ],
            [
                {"text": "🔙 Назад до меню баунті", "callback_data": "menu_bounties"}
            ]
        ]
    }


def build_budget_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Всі (0 🪙)", "callback_data": "set_cb_0"},
                {"text": "≥ 25 🪙", "callback_data": "set_cb_25"},
                {"text": "≥ 50 🪙", "callback_data": "set_cb_50"},
            ],
            [
                {"text": "≥ 100 🪙", "callback_data": "set_cb_100"},
                {"text": "≥ 200 🪙", "callback_data": "set_cb_200"},
                {"text": "≥ 500 🪙", "callback_data": "set_cb_500"},
            ],
            [
                {"text": "🔙 Назад до меню контрактів", "callback_data": "menu_auctions"}
            ]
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
        status_icon = "✅ " if is_cur else ""
        btn_text = f"{status_icon}{btype} {reg[:18]}"
        rows.append([{"text": btn_text, "callback_data": f"{prefix}_select_side_{bid}"}])

    nav_row = []
    if page > 0:
        nav_row.append({"text": "⬅️ Попередня", "callback_data": f"{prefix}_page_{page-1}"})
    if page < total_pages - 1:
        nav_row.append({"text": "Наступна ➡️", "callback_data": f"{prefix}_page_{page+1}"})
    if nav_row:
        rows.append(nav_row)

    if focused_set:
        unfocus_cb = "bounty_unfocus" if prefix == "focus" else "contract_unfocus"
        rows.append([{"text": "❌ Скинути всі обрані", "callback_data": unfocus_cb}])

    back_label = "🔙 Меню Баунті" if back_cb == "menu_bounties" else "🔙 Меню Контрактів"
    rows.append([{"text": back_label, "callback_data": back_cb}])
    return {"inline_keyboard": rows}


def build_focus_side_keyboard(battle_id: str, att_country: str, def_country: str, att_flag: str, def_flag: str, prefix: str = "focus", select_cb: str = "menu_bounty_focus_select", back_cb: str = "menu_bounties") -> dict:
    back_label = "🏠 Меню Баунті" if back_cb == "menu_bounties" else "🏠 Меню Контрактів"
    return {
        "inline_keyboard": [
            [
                {"text": f"🔴 Атака ({att_flag} {att_country[:12]})", "callback_data": f"{prefix}_set_{battle_id}_attacker"},
                {"text": f"🛡 Оборона ({def_flag} {def_country[:12]})", "callback_data": f"{prefix}_set_{battle_id}_defender"},
            ],
            [
                {"text": "⚖️ Обидві сторони", "callback_data": f"{prefix}_set_{battle_id}_all"},
            ],
            [
                {"text": "🔙 Обрати іншу битву", "callback_data": select_cb},
                {"text": back_label, "callback_data": back_cb},
            ]
        ]
    }


def build_focus_confirmed_keyboard(battle_id: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "🔄 Змінити сторону", "callback_data": f"focus_select_side_{battle_id}"},
                {"text": "❌ Скинути фокус", "callback_data": "bounty_unfocus"},
            ],
            [
                {"text": "💰 Переглянути активні баунті", "callback_data": "sniper_cmd_contracts"},
                {"text": "🏠 Головне меню", "callback_data": "menu_main"},
            ]
        ]
    }
