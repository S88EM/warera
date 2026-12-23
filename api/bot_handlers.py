"""
Telegram Update and Command Handlers for WarEra Sniper Bot.
Handles inline callback queries and slash commands:
/focus, /snipe, /battles, /bounties, /rate, /cb, /threshold, /auth, etc.
"""

import logging
import re
from typing import Any, Optional, Dict, List
import config
from battle_analyzer import get_shared_battle_analyzer
from telegram_base import escape_html, format_int

from bot_keyboards import (
    build_main_keyboard,
    build_alerts_hub_keyboard,
    build_donations_menu_keyboard,
    build_clan_search_results_keyboard,
    build_clan_report_keyboard,
    build_sniper_menu_keyboard,
    build_sniper_minutes_keyboard,
    build_tier_threshold_keyboard,
    build_tier_minutes_keyboard,
    build_bounties_menu_keyboard,
    build_auctions_menu_keyboard,
    build_contract_officers_keyboard,
    build_group_menu_keyboard,
    build_pill_regen_keyboard,
    build_contracts_keyboard,
    build_threshold_keyboard,
    build_rate_keyboard,
    build_budget_keyboard,
    build_focus_select_keyboard,
    build_focus_side_keyboard,
    build_focus_confirmed_keyboard,
)
from bot_formatter import (
    build_panel_text,
    build_alerts_hub_text,
    build_donations_menu_text,
    build_group_menu_text,
    build_sniper_menu_text,
    build_bounties_menu_text,
    build_auctions_menu_text,
    format_battles_text,
    format_contracts_text,
    format_auctions_text,
    format_focus_select_screen,
    format_focus_side_screen,
    format_focus_confirmed_screen,
)

logger = logging.getLogger("WarEraBotHandlers")

_DONATION_SYNC_WARN = "⚠️ Не вдалося оновити базу — показано останні збережені дані."


async def _sync_and_build_donation_report(svc: Any, kind: str) -> str:
    """Strictly awaits donation sync before reading DonationDB and formatting the report."""
    sync_ok = True
    try:
        await svc.sync_transactions()
    except Exception as e:
        logger.warning("Pre-render donation sync failed (%s): %s", kind, e)
        sync_ok = False
    body = svc.build_weekly_report() if kind == "week" else svc.build_daily_report()
    return body if sync_ok else f"{_DONATION_SYNC_WARN}\n\n{body}"


async def handle_callback_query(bot: Any, cb: dict):
    cb_id = cb["id"]
    from_user = cb.get("from", {})
    message = cb.get("message", {})
    chat = message.get("chat", {})
    chat_id = str(chat.get("id"))
    msg_id = message.get("message_id")
    data = cb.get("data", "")

    bot.subscribers_db.register_user(
        chat_id=chat_id,
        username=from_user.get("username"),
        first_name=from_user.get("first_name")
    )

    # Security gate: require password authorization
    if not bot.subscribers_db.is_authorized(chat_id):
        await bot.answer_callback(cb_id, "🔒 Доступ обмежено паролем клану!", show_alert=True)
        await bot.send_auth_prompt(chat_id)
        return

    if data in ("menu_main", "sniper_cmd_status"):
        await bot.answer_callback(cb_id, "Головне меню")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_panel_text(bot.subscribers_db, chat_id), build_main_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_sniper":
        await bot.answer_callback(cb_id, "🎯 Снайпер дропу")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data.startswith("drop_ignore_"):
        parts = data.split("_", 3)
        if len(parts) == 4:
            _, _, tier_k, b_id = parts
            bot.subscribers_db.ignore_drop_battle(chat_id, tier_k, b_id)
            await bot.answer_callback(cb_id, f"🔕 Ігноруватиму {tier_k.upper()} у цій битві")
        else:
            await bot.answer_callback(cb_id, "❌ Некоректна команда")
        return

    elif data.startswith("tier_toggle_"):
        tier_k = data.replace("tier_toggle_", "").strip().lower()
        new_val = bot.subscribers_db.toggle_user_tier_alerts(chat_id, tier_k)
        st = "УВІМК." if new_val else "ВИМК."
        await bot.answer_callback(cb_id, f"{tier_k.upper()} дроп: {st}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data.startswith("tier_menu_th_"):
        tier_k = data.replace("tier_menu_th_", "").strip().lower()
        cur_th = bot.subscribers_db.get_user_tier_threshold(chat_id, tier_k)
        lbl = "T6 Міфік" if tier_k == "t6" else "T5 Лега"
        ico = "🔴" if tier_k == "t6" else "🟡"
        txt = (
            f"{ico} <b>Ліміт шкоди • {lbl}</b>\n"
            f"<blockquote>Поточний ліміт: ≤ <code>{format_int(cur_th)}</code> шкоди\n"
            "Оберіть пресет або введіть своє значення.</blockquote>"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, txt, build_tier_threshold_keyboard(tier_k))
        return

    elif data.startswith("tier_set_th_custom_"):
        tier_k = data.replace("tier_set_th_custom_", "").strip().lower()
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = f"awaiting_tier_threshold:{tier_k}"
        await bot.answer_callback(cb_id, "Введіть ліміт шкоди")
        await bot.send_message(chat_id, f"✏️ Введіть ліміт шкоди для <b>{tier_k.upper()}</b> (наприклад: <code>350k</code> або <code>1.2m</code>):")
        return

    elif data.startswith("tier_set_th_"):
        parts = data.split("_")
        if len(parts) == 5:
            tier_k = parts[3].lower()
            try:
                val = max(1, int(parts[4]))
                bot.subscribers_db.set_user_tier_threshold(chat_id, tier_k, val)
                await bot.answer_callback(cb_id, f"{tier_k.upper()} ліміт: ≤ {format_int(val)}")
                if msg_id:
                    await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
            except ValueError:
                await bot.answer_callback(cb_id, "❌ Некоректне значення")
        return

    elif data.startswith("tier_menu_mins_"):
        tier_k = data.replace("tier_menu_mins_", "").strip().lower()
        cur_m = bot.subscribers_db.get_user_tier_minutes(chat_id, tier_k)
        lbl = "T6 Міфік" if tier_k == "t6" else "T5 Лега"
        ico = "🔴" if tier_k == "t6" else "🟡"
        txt = (
            f"{ico} <b>Вікно часу • {lbl}</b>\n"
            f"<blockquote>Поточне вікно: ≤ <code>{cur_m} хв</code> до кінця раунду\n"
            "Оберіть пресет або введіть своє значення.</blockquote>"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, txt, build_tier_minutes_keyboard(tier_k))
        return

    elif data.startswith("tier_set_mins_custom_"):
        tier_k = data.replace("tier_set_mins_custom_", "").strip().lower()
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = f"awaiting_tier_minutes:{tier_k}"
        await bot.answer_callback(cb_id, "Введіть кількість хвилин")
        await bot.send_message(chat_id, f"⏱ Введіть ціле позитивне число хвилин для <b>{tier_k.upper()}</b> (наприклад: <code>20</code>):")
        return

    elif data.startswith("tier_set_mins_"):
        parts = data.split("_")
        if len(parts) == 5:
            tier_k = parts[3].lower()
            try:
                val = max(1, int(parts[4]))
                bot.subscribers_db.set_user_tier_minutes(chat_id, tier_k, val)
                await bot.answer_callback(cb_id, f"{tier_k.upper()} вікно: ≤ {val} хв")
                if msg_id:
                    await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
            except ValueError:
                await bot.answer_callback(cb_id, "❌ Некоректне значення")
        return

    elif data == "menu_bounties":
        await bot.answer_callback(cb_id, "💰 Розділ: Баунті")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_bounties_menu_text(bot.subscribers_db, chat_id), build_bounties_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data.startswith("auction_claim_"):
        if not (bot.subscribers_db.is_contract_officer(chat_id) or bot.subscribers_db.is_admin(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише офіцерам контрактів")
            return
        auction_id = data.replace("auction_claim_", "", 1)
        existing = bot.subscribers_db.get_auction_claim(auction_id)
        if existing:
            officer_disp = existing["officer"]
            time_str = existing["time"]
            await bot.answer_callback(cb_id, f"⚠️ Вже зайняв {officer_disp} о {time_str}")
        else:
            from datetime import datetime
            raw_uname = from_user.get("username")
            officer_disp = f"@{raw_uname}" if raw_uname else (from_user.get("first_name") or chat_id)
            time_str = datetime.now().strftime("%H:%M")
            bot.subscribers_db.claim_auction_bid(auction_id, officer_disp, time_str)
            await bot.answer_callback(cb_id, f"✅ Ставку зафіксовано ({time_str})")

        if msg_id:
            orig_text = message.get("text") or ""
            if "✅ Ставку зробив:" not in orig_text:
                updated_text = f"{orig_text}\n\n✅ <b>Ставку зробив:</b> {officer_disp} о {time_str}"
            else:
                updated_text = orig_text
            old_kb = (message.get("reply_markup") or {}).get("inline_keyboard") or []
            url_rows = [row for row in old_kb if any("url" in btn for btn in row)]
            url_rows.append([{"text": f"🔒 Ставка: {officer_disp} ({time_str})", "callback_data": f"auction_claim_{auction_id}"}])
            await bot.edit_message(chat_id, msg_id, updated_text, {"inline_keyboard": url_rows})
        return

    elif data.startswith("auction_won_"):
        if not (bot.subscribers_db.is_contract_officer(chat_id) or bot.subscribers_db.is_admin(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише офіцерам контрактів")
            return
        battle_id = data.replace("auction_won_", "", 1)
        bot.subscribers_db.set_contract_paused(True, battle_id=battle_id)
        try:
            from battle_sniper_worker import get_sniper_worker
            w = get_sniper_worker()
            w.contract_scheduler_state = "OFF"
            w.priority_orders = []
        except Exception:
            pass
        from datetime import datetime
        raw_uname = from_user.get("username")
        officer_disp = f"@{raw_uname}" if raw_uname else (from_user.get("first_name") or chat_id)
        time_str = datetime.now().strftime("%H:%M")
        await bot.answer_callback(cb_id, "🏆 Аукціони зупинено! Відновляться після бою або вручну.")
        if msg_id:
            orig_text = message.get("text") or ""
            if "🏆 Контракт взято:" not in orig_text:
                updated_text = f"{orig_text}\n\n🏆 <b>Контракт взято:</b> {officer_disp} о {time_str} — пуші аукціонів зупинено"
            else:
                updated_text = orig_text
            old_kb = (message.get("reply_markup") or {}).get("inline_keyboard") or []
            url_rows = [row for row in old_kb if any("url" in btn for btn in row)]
            url_rows.append([{"text": "▶️ Відновити аукціони", "callback_data": "auction_resume"}])
            await bot.edit_message(chat_id, msg_id, updated_text, {"inline_keyboard": url_rows})
        return

    elif data == "auction_resume":
        if not (bot.subscribers_db.is_contract_officer(chat_id) or bot.subscribers_db.is_admin(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише офіцерам контрактів")
            return
        bot.subscribers_db.set_contract_paused(False)
        from datetime import datetime
        raw_uname = from_user.get("username")
        officer_disp = f"@{raw_uname}" if raw_uname else (from_user.get("first_name") or chat_id)
        time_str = datetime.now().strftime("%H:%M")
        await bot.answer_callback(cb_id, "▶️ Моніторинг аукціонів відновлено!")
        if msg_id:
            orig_text = message.get("text") or ""
            updated_text = f"{orig_text}\n▶️ <b>Аукціони відновлено:</b> {officer_disp} о {time_str}"
            old_kb = (message.get("reply_markup") or {}).get("inline_keyboard") or []
            url_rows = [row for row in old_kb if any("url" in btn for btn in row)]
            await bot.edit_message(chat_id, msg_id, updated_text, {"inline_keyboard": url_rows})
        return

    elif data.startswith("auction_ignore_"):
        if not (bot.subscribers_db.is_contract_officer(chat_id) or bot.subscribers_db.is_admin(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише офіцерам контрактів")
            return
        battle_id = data.replace("auction_ignore_", "", 1)
        bot.subscribers_db.ignore_battle(battle_id)
        from datetime import datetime
        raw_uname = from_user.get("username")
        officer_disp = f"@{raw_uname}" if raw_uname else (from_user.get("first_name") or chat_id)
        time_str = datetime.now().strftime("%H:%M")
        await bot.answer_callback(cb_id, "🚫 Битву виключено з моніторингу до кінця бою")
        if msg_id:
            orig_text = message.get("text") or ""
            if "🚫 Ігноровано:" not in orig_text:
                updated_text = f"{orig_text}\n\n🚫 <b>Ігноровано:</b> {officer_disp} о {time_str} (до кінця бою)"
            else:
                updated_text = orig_text
            old_kb = (message.get("reply_markup") or {}).get("inline_keyboard") or []
            url_rows = [row for row in old_kb if any("url" in btn for btn in row)]
            await bot.edit_message(chat_id, msg_id, updated_text, {"inline_keyboard": url_rows})
        return

    elif data == "menu_auctions":
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        await bot.answer_callback(cb_id, "🛡 Контракти й аукціони")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_alerts":
        await bot.answer_callback(cb_id, "⚙️ Мої алерти")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_alerts_hub_text(bot.subscribers_db, chat_id), build_alerts_hub_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_donations":
        await bot.answer_callback(cb_id, "🏛 Донати в країну")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_donations_menu_text(bot.subscribers_db, chat_id), build_donations_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_contract_officers":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        await bot.answer_callback(cb_id, "👮 Офіцери контрактів")
        if msg_id:
            await bot.edit_message(
                chat_id, msg_id,
                "👮 <b>Офіцери контрактів</b>\n<i>Натисніть, щоб надати або забрати доступ до пушів аукціонів:</i>",
                build_contract_officers_keyboard(bot.subscribers_db),
            )
        return

    elif data.startswith("toggle_officer_"):
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        target_cid = data.replace("toggle_officer_", "")
        curr_off = bot.subscribers_db.is_contract_officer(target_cid)
        new_off = bot.subscribers_db.set_contract_officer(target_cid, not curr_off)
        await bot.answer_callback(cb_id, "👮 Офіцера призначено" if new_off else "👤 Доступ знято")
        if msg_id:
            await bot.edit_message(
                chat_id, msg_id,
                "👮 <b>Офіцери контрактів</b>\n<i>Натисніть, щоб надати або забрати доступ до пушів аукціонів:</i>",
                build_contract_officers_keyboard(bot.subscribers_db),
            )
        return

    elif data == "admin_toggle_auto_orders":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        cfg = bot.subscribers_db.get_global_contract_config()
        new_val = not bool(cfg.get("auto_focus_country_orders", True))
        bot.subscribers_db.update_global_contract_config(auto_focus_country_orders=new_val)
        await bot.answer_callback(cb_id, f"🎯 Авто-накази: {'✅ УВІМК.' if new_val else '❌ ВИМК.'}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "admin_toggle_contract_pause":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        new_val = not bot.subscribers_db.is_contract_paused()
        bot.subscribers_db.set_contract_paused(new_val)
        await bot.answer_callback(cb_id, f"🏆 Пауза контракту: {'✅ ТАК (зупинено)' if new_val else '❌ НІ (активно)'}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "admin_toggle_manual_turbo":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        cfg = bot.subscribers_db.get_global_contract_config()
        new_val = not bool(cfg.get("manual_override", False))
        bot.subscribers_db.update_global_contract_config(manual_override=new_val)
        await bot.answer_callback(cb_id, f"⚡ Ручне турбо: {'✅ УВІМК.' if new_val else '❌ ВИМК.'}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_auction_rate":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        cfg = bot.subscribers_db.get_global_contract_config()
        steps = [0.0, 1.0, 1.5, 2.0, 3.0]
        cur = float(cfg.get("min_rate_per_1k", 0.0) or 0.0)
        nxt = next((s for s in steps if s > cur), 0.0)
        bot.subscribers_db.update_global_contract_config(min_rate_per_1k=nxt)
        await bot.answer_callback(cb_id, f"💵 Мін. ставка: ≥ {nxt:g} 🪙/1k" if nxt > 0 else "💵 Мін. ставка: Всі")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_group":
        await bot.answer_callback(cb_id, "🔔 Групові пінги")
        gs = bot.subscribers_db.get_user_group_settings(chat_id)
        g_chat = gs.get("group_chat_id") or "не задано"
        g_topic = f" (топік {gs['topic_id']})" if gs.get("topic_id") is not None else ""
        g_text = (
            f"🔔 <b>Налаштування групових пінгів</b>\n\n"
            f"Статус: <b>{'✅ Увімкнено' if gs['enabled'] else '❌ Вимкнено'}</b>\n"
            f"Чат: <code>{g_chat}{g_topic}</code>\n"
            f"Формат пінгу: <b>{gs['ping_format']}</b>\n\n"
            f"<i>Сповіщення в групу надходять лише для увімкнених подій та з урахуванням ваших персональних лімітів.</i>"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, g_text, build_group_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "group_toggle_enabled":
        gs = bot.subscribers_db.get_user_group_settings(chat_id)
        new_val = bot.subscribers_db.set_user_group_ping_enabled(chat_id, not gs["enabled"])
        await bot.answer_callback(cb_id, "Групові пінги увімкнено" if new_val else "Групові пінги вимкнено")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_group_menu_text(bot.subscribers_db, chat_id), build_group_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "group_toggle_format":
        gs = bot.subscribers_db.get_user_group_settings(chat_id)
        new_fmt = "user_id" if gs["ping_format"] == "username" else "username"
        bot.subscribers_db.set_user_group_ping_format(chat_id, new_fmt)
        await bot.answer_callback(cb_id, f"Формат: {new_fmt}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_group_menu_text(bot.subscribers_db, chat_id), build_group_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data.startswith("group_toggle_ev_"):
        ev = data.replace("group_toggle_ev_", "")
        new_val = bot.subscribers_db.toggle_user_group_event(chat_id, ev)
        await bot.answer_callback(cb_id, f"{ev}: {'УВІМК.' if new_val else 'ВИМК.'}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_group_menu_text(bot.subscribers_db, chat_id), build_group_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "group_set_chat":
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = "awaiting_group_chat"
        await bot.answer_callback(cb_id, "Введіть ID групи")
        await bot.send_message(
            chat_id,
            "💬 Введіть <b>ID групового чату</b> (наприклад <code>-1001234567890</code> або <code>-1001234567890/42</code> для топіка, або <code>clear</code> щоб очистити):"
        )
        return

    elif data == "menu_pill_regen":
        await bot.answer_callback(cb_id, "💊 Реген під пігулкою")
        prefs = bot.subscribers_db.get_user_prefs(chat_id)
        fighter = prefs.get("fighter_username") or "не прив'язано"
        p_text = (
            f"💊 <b>Моніторинг переповнення регену (HP та ситість)</b>\n\n"
            f"Щогодини на <b>55-й хвилині (XX:55)</b> бот перевіряє ваш профіль у клані.\n"
            f"Якщо ви <b>під пігулкою</b> (без дебафу) і за 5 хв реген переповнить HP або ситість — надійде пуш.\n\n"
            f"👤 Прив'язаний боєць: <b>{fighter}</b>"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, p_text, build_pill_regen_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "pill_toggle_alerts":
        curr = bot.subscribers_db.get_user_prefs(chat_id).get("pill_regen_alerts", False)
        new_val = bot.subscribers_db.set_pill_regen_alerts(chat_id, not curr)
        await bot.answer_callback(cb_id, "Моніторинг регену увімкнено" if new_val else "Моніторинг регену вимкнено")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, "💊 <b>Моніторинг переповнення регену (HP та ситість)</b>", build_pill_regen_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "pill_toggle_quiet":
        curr = bot.subscribers_db.get_user_prefs(chat_id).get("pill_quiet_mode", False)
        new_val = bot.subscribers_db.set_pill_quiet_mode(chat_id, not curr)
        await bot.answer_callback(cb_id, "Тихий режим увімкнено" if new_val else "Тихий режим вимкнено")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, "💊 <b>Моніторинг переповнення регену (HP та ситість)</b>", build_pill_regen_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "pill_set_fighter":
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = "awaiting_pill_fighter"
        await bot.answer_callback(cb_id, "Введіть нікнейм бійця")
        await bot.send_message(chat_id, "👤 Введіть ваш <b>точний нікнейм у грі</b> (або <code>clear</code>, щоб відв'язати):")
        return

    elif data == "cmd_list_auctions":
        await bot.answer_callback(cb_id, "📜 Шукаю активні аукціони контрактів...")
        txt = await bot._get_auctions_text(chat_id=chat_id)
        await bot.send_message(chat_id, txt)
        return

    elif data == "sniper_toggle_alerts":
        curr = bot.subscribers_db.get_user_prefs(chat_id).get("sniper_alerts", True)
        new_val = bot.subscribers_db.set_sniper_alerts(chat_id, not curr)
        status_txt = "✅ УВІМК." if new_val else "❌ ВИМК."
        await bot.answer_callback(cb_id, f"🎯 Снайпер: {status_txt}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_alerts_hub_text(bot.subscribers_db, chat_id), build_alerts_hub_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "sniper_toggle_contracts":
        curr = bot.subscribers_db.get_user_prefs(chat_id).get("contract_alerts", False)
        new_val = bot.subscribers_db.set_contract_alerts(chat_id, not curr)
        status_txt = "✅ УВІМК." if new_val else "❌ ВИМК."
        await bot.answer_callback(cb_id, f"💰 Баунті: {status_txt}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_bounties_menu_text(bot.subscribers_db, chat_id), build_bounties_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "sniper_toggle_auctions":
        curr = bot.subscribers_db.get_user_prefs(chat_id).get("auction_alerts", False)
        new_val = bot.subscribers_db.set_auction_alerts(chat_id, not curr)
        status_txt = "✅ УВІМКНЕНО" if new_val else "❌ ВИМКНЕНО"
        await bot.answer_callback(cb_id, f"📜 Контракти: {status_txt}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_panel_text(bot.subscribers_db, chat_id), build_main_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "toggle_quiet_hours":
        new_val = bot.subscribers_db.toggle_quiet_hours(chat_id)
        status_txt = "✅ Тихий режим (22–10): УВІМК." if new_val else "❌ Тихий режим: ВИМК."
        await bot.answer_callback(cb_id, status_txt)
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_alerts_hub_text(bot.subscribers_db, chat_id), build_alerts_hub_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "officer_toggle_alerts":
        if not bot.subscribers_db.is_contract_officer(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише офіцерам контрактів")
            return
        curr = bot.subscribers_db.is_officer_alerts_enabled(chat_id)
        new_val = bot.subscribers_db.set_officer_alerts_enabled(chat_id, not curr)
        status_txt = "✅ УВІМК." if new_val else "🟡 ПРИЗУПИНЕНО"
        await bot.answer_callback(cb_id, f"📜 Пуші аукціонів: {status_txt}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "menu_auction_budget":
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        curr_budget = float(bot.subscribers_db.get_global_contract_config().get("min_budget", 0.0) or 0.0)
        budget_str = f"≥ {curr_budget:g} 🪙" if curr_budget > 0 else "Всі (без обмежень)"
        ab_text = (
            f"💰 <b>Глобальний поріг бюджету Контракту</b>\n\n"
            f"Поточний поріг: <b>{budget_str}</b>\n\n"
            f"Оберіть бажаний поріг:"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, ab_text, build_budget_keyboard())
        return

    elif data.startswith("set_cb_"):
        if not bot.subscribers_db.is_admin(chat_id):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору")
            return
        new_budget = float(data.replace("set_cb_", ""))
        bot.subscribers_db.update_global_contract_config(min_budget=new_budget)
        bot.subscribers_db.set_user_min_contract_budget(chat_id, new_budget)
        budget_disp = f"≥ {new_budget:g} 🪙" if new_budget > 0 else "Всі контракти"
        await bot.answer_callback(cb_id, f"Поріг бюджету: {budget_disp}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "sniper_menu_bounty_rate":
        curr_rate = bot.subscribers_db.get_user_min_bounty_rate(chat_id)
        rate_str = f"≥ {curr_rate} 🪙 / 1k" if curr_rate > 0 else "Всі (без обмежень)"
        br_text = (
            f"💵 <b>Налаштування мінімальної ставки Баунті</b>\n\n"
            f"Ваш поточний мінімальний поріг: <b>{rate_str}</b>\n\n"
            f"Бот надсилатиме сповіщення лише про ті битви, де виплата за 1 000 урону не менша за цей поріг.\n\n"
            f"Оберіть бажаний поріг або введіть команду вручну:\n"
            f"• <code>/bounty_rate 0.07</code>\n"
            f"• <code>/rate 0.05</code>"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, br_text, build_rate_keyboard())
        return

    elif data.startswith("set_br_") or data.startswith("set_rate_"):
        raw_val = data.replace("set_br_", "").replace("set_rate_", "")
        new_rate = float(raw_val)
        bot.subscribers_db.set_user_min_bounty_rate(chat_id, new_rate)
        rate_disp = f"≥ {new_rate} 🪙 / 1k" if new_rate > 0 else "Всі баунті"
        await bot.answer_callback(cb_id, f"Поріг баунті: {rate_disp}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_bounties_menu_text(bot.subscribers_db, chat_id), build_bounties_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "sniper_cmd_snipe":
        await bot.answer_callback(cb_id, "🎯 Шукаю битви у 15-20 хв вікні...")
        txt = await bot._get_battles_text(sniper_only=True, chat_id=chat_id)
        await bot.send_message(chat_id, txt)
        return

    elif data == "sniper_cmd_battles":
        await bot.answer_callback(cb_id, "⚔️ Отримую активні битви...")
        txt = await bot._get_battles_text(sniper_only=False, chat_id=chat_id)
        await bot.send_message(chat_id, txt)
        return

    elif data == "sniper_cmd_contracts":
        await bot.answer_callback(cb_id, "💰 Шукаю активні баунті...")
        txt, kb = await bot._get_contracts_data(chat_id=chat_id)
        await bot.send_message(chat_id, txt, reply_markup=kb)
        return

    elif data in ("donations_today", "donations_week", "donations_sync"):
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.answer_callback(cb_id, "⚠️ DONATION_COUNTRY_ID не налаштовано", show_alert=True)
            return
        is_priv = bot._is_admin(from_user.get("id"), chat_id) or bot.subscribers_db.is_contract_officer(chat_id)
        if data == "donations_sync":
            if not is_priv:
                await bot.answer_callback(cb_id, "⛔ Тільки для офіцерів та адміна", show_alert=True)
                return
            await bot.answer_callback(cb_id, "🔄 Синхронізую донати...")
            was_bootstrap = not svc.db.has_any_baseline(svc.country_id)
            added = await svc.sync_transactions(force_roster=True)
            if was_bootstrap and svc.db.has_any_baseline(svc.country_id):
                note = f"✅ Базу зафіксовано (бійців: {len(svc._roster)})."
            else:
                note = f"✅ Синхронізовано (нових: {added})."
            txt = f"{note}\n\n{svc.build_daily_report()}"
        elif data == "donations_today":
            await bot.answer_callback(cb_id, "🔄 Синхронізація...")
            txt = await _sync_and_build_donation_report(svc, "today")
        else:
            await bot.answer_callback(cb_id, "🔄 Синхронізація...")
            txt = await _sync_and_build_donation_report(svc, "week")

        kb_rows = []
        if is_priv:
            kb_rows.append([{"text": "🔄 Синхронізувати зараз", "callback_data": "donations_sync"}])
        kb_rows.append([
            {"text": "📅 Сьогодні", "callback_data": "donations_today"},
            {"text": "📊 Тиждень", "callback_data": "donations_week"},
        ])
        kb_rows.append([{"text": "🔍 Пошук по клану", "callback_data": "donations_clan_search"}])
        kb_rows.append([{"text": "🏠 Меню", "callback_data": "menu_main"}])
        reply_markup = {"inline_keyboard": kb_rows}
        if msg_id:
            await bot.edit_message(chat_id, msg_id, txt, reply_markup=reply_markup)
        else:
            await bot.send_message(chat_id, txt, reply_markup=reply_markup)
        return

    elif data == "donations_clan_search":
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.answer_callback(cb_id, "⚠️ DONATION_COUNTRY_ID не налаштовано", show_alert=True)
            return
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = "awaiting_clan_donation_search"
        await bot.answer_callback(cb_id, "Введіть назву або тег клану")
        await bot.send_message(
            chat_id,
            "🔍 <b>Пошук донатів по клану</b>\n"
            "<blockquote>Введіть назву або тег клану (MU) для перевірки донатів його учасників у казну країни.</blockquote>",
        )
        return

    elif data.startswith("clan_don_sel_"):
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.answer_callback(cb_id, "⚠️ DONATION_COUNTRY_ID не налаштовано", show_alert=True)
            return
        mu_id = data.replace("clan_don_sel_", "", 1).strip()
        await bot.answer_callback(cb_id, "🔍 Завантажую склад клану...")
        try:
            await svc.sync_transactions()
        except Exception as e:
            logger.warning("Pre-render clan donation sync failed (sel): %s", e)
        clan_info = await svc.resolve_clan_roster(mu_id)
        if not clan_info:
            err_txt = "⚠️ Не вдалося отримати склад обраного клану. Спробуйте ще раз пізніше."
            if msg_id:
                await bot.edit_message(chat_id, msg_id, err_txt, build_donations_menu_keyboard(bot.subscribers_db, chat_id))
            else:
                await bot.send_message(chat_id, err_txt, build_donations_menu_keyboard(bot.subscribers_db, chat_id))
            return
        txt = svc.build_clan_report(clan_info, period="today")
        kb = build_clan_report_keyboard(mu_id, active_period="today")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, txt, reply_markup=kb)
        else:
            await bot.send_message(chat_id, txt, reply_markup=kb)
        return

    elif data.startswith("clan_don_p_"):
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.answer_callback(cb_id, "⚠️ DONATION_COUNTRY_ID не налаштовано", show_alert=True)
            return
        rest = data.replace("clan_don_p_", "", 1)
        parts = rest.rsplit("_", 1)
        if len(parts) != 2 or parts[1] not in ("today", "week", "all"):
            await bot.answer_callback(cb_id, "❌ Некоректний період")
            return
        mu_id, period = parts[0].strip(), parts[1]
        await bot.answer_callback(cb_id, "🔄 Оновлюю звіт...")
        try:
            await svc.sync_transactions()
        except Exception as e:
            logger.warning("Pre-render clan donation sync failed (%s): %s", period, e)
        clan_info = await svc.resolve_clan_roster(mu_id)
        if not clan_info:
            await bot.send_message(chat_id, "⚠️ Не вдалося отримати склад обраного клану.")
            return
        txt = svc.build_clan_report(clan_info, period=period)
        kb = build_clan_report_keyboard(mu_id, active_period=period)
        if msg_id:
            await bot.edit_message(chat_id, msg_id, txt, reply_markup=kb)
        else:
            await bot.send_message(chat_id, txt, reply_markup=kb)
        return

    elif data == "menu_bounty_focus_select":
        await bot.answer_callback(cb_id, "🎯 Завантажую активні битви...")
        text, kb = await format_focus_select_screen(bot.subscribers_db, chat_id=chat_id, page=0)
        if msg_id:
            await bot.edit_message(chat_id, msg_id, text, kb)
        else:
            await bot.send_message(chat_id, text, kb)
        return

    elif data.startswith("menu_bounty_focus_p_") or data.startswith("focus_page_"):
        p_raw = data.replace("menu_bounty_focus_p_", "").replace("focus_page_", "").strip()
        p_idx = int(p_raw)
        await bot.answer_callback(cb_id)
        text, kb = await format_focus_select_screen(bot.subscribers_db, chat_id=chat_id, page=p_idx)
        if msg_id:
            await bot.edit_message(chat_id, msg_id, text, kb)
        else:
            await bot.send_message(chat_id, text, kb)
        return

    elif data == "noop":
        await bot.answer_callback(cb_id)
        return

    elif data.startswith("focus_battle_") or data.startswith("focus_select_side_"):
        b_id = data.replace("focus_select_side_", "").replace("focus_battle_", "").strip()
        await bot.answer_callback(cb_id, "🎯 Оберіть сторону...")
        text, kb = await format_focus_side_screen(bot.subscribers_db, b_id, chat_id=chat_id)
        if msg_id:
            await bot.edit_message(chat_id, msg_id, text, kb)
        else:
            await bot.send_message(chat_id, text, kb)
        return

    elif data.startswith("set_focus_") or data.startswith("focus_set_"):
        clean_data = data.replace("focus_set_", "set_focus_")
        parts = clean_data.split("_")
        if len(parts) >= 4:
            b_id = parts[2]
            side = parts[3]
            analyzer = get_shared_battle_analyzer()
            active_list = await analyzer.get_active_battles_for_focus()
            b_match = next((b for b in active_list if b.get('battleId') == b_id), None)
            reg_name = b_match.get('regionName', 'Битва') if b_match else "Битва"

            bot.subscribers_db.set_user_focused_battle(chat_id, b_id, reg_name, side=side)
            side_labels = {"attacker": "⚔️ Атака", "defender": "🛡 Оборона", "all": "⚖️ Обидві"}
            await bot.answer_callback(cb_id, f"🎯 Фокус: {reg_name} ({side_labels.get(side, 'Обидві')})")

            confirm_text, confirm_kb = await format_focus_confirmed_screen(b_id, side=side)
            if msg_id:
                await bot.edit_message(chat_id, msg_id, confirm_text, confirm_kb)
            else:
                await bot.send_message(chat_id, confirm_text, confirm_kb)
            return

    elif data == "bounty_unfocus":
        bot.subscribers_db.clear_user_focused_battle(chat_id)
        await bot.answer_callback(cb_id, "🎯 Всі фокуси баунті знято")
        if msg_id:
            await bot.edit_message(
                chat_id,
                msg_id,
                build_bounties_menu_text(bot.subscribers_db, chat_id),
                build_bounties_menu_keyboard(bot.subscribers_db, chat_id)
            )
        return

    elif data.startswith("bounty_unfocus_one_"):
        bid = data.replace("bounty_unfocus_one_", "")
        bot.subscribers_db.remove_user_focused_battle(chat_id, bid)
        await bot.answer_callback(cb_id, "❌ Битву прибрано зі списку")
        if msg_id:
            await bot.edit_message(
                chat_id,
                msg_id,
                build_bounties_menu_text(bot.subscribers_db, chat_id),
                build_bounties_menu_keyboard(bot.subscribers_db, chat_id)
            )
        return

    elif data == "contract_unfocus":
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        bot.subscribers_db.clear_user_contract_battles(chat_id)
        await bot.answer_callback(cb_id, "🗑 Всі контракти-фокуси знято")
        if msg_id:
            await bot.edit_message(
                chat_id,
                msg_id,
                build_auctions_menu_text(bot.subscribers_db, chat_id),
                build_auctions_menu_keyboard(bot.subscribers_db, chat_id)
            )
        return

    elif data.startswith("contract_unfocus_one_"):
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        bid = data.replace("contract_unfocus_one_", "")
        bot.subscribers_db.remove_user_contract_battle(chat_id, bid)
        await bot.answer_callback(cb_id, "❌ Битву прибрано з контрактів")
        if msg_id:
            await bot.edit_message(
                chat_id,
                msg_id,
                build_auctions_menu_text(bot.subscribers_db, chat_id),
                build_auctions_menu_keyboard(bot.subscribers_db, chat_id)
            )
        return

    elif data == "menu_contract_focus_select" or data.startswith("cfocus_page_"):
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        page = 0
        if data.startswith("cfocus_page_"):
            try:
                page = int(data.replace("cfocus_page_", ""))
            except ValueError:
                page = 0
        await bot.answer_callback(cb_id, "📜 Завантажую активні битви...")
        analyzer = get_shared_battle_analyzer()
        battles = await analyzer.get_active_battles_for_focus()
        per_page = 6
        total_pages = max(1, (len(battles) + per_page - 1) // per_page)
        page = max(0, min(page, total_pages - 1))
        page_items = battles[page * per_page : (page + 1) * per_page]
        c_bids = {b["battle_id"] for b in bot.subscribers_db.get_user_contract_battles(chat_id)}
        kb = build_focus_select_keyboard(page_items, page, total_pages, c_bids, prefix="cfocus", back_cb="menu_auctions")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, "📜 <b>Оберіть битву для моніторингу контрактів:</b>", kb)
        else:
            await bot.send_message(chat_id, "📜 <b>Оберіть битву для моніторингу контрактів:</b>", kb)
        return

    elif data.startswith("cfocus_select_side_"):
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        bid = data.replace("cfocus_select_side_", "")
        await bot.answer_callback(cb_id, "Оберіть сторону")
        analyzer = get_shared_battle_analyzer()
        battles = await analyzer.get_active_battles_for_focus()
        b_info = next((b for b in battles if b.get("battleId") == bid), {})
        att_c = b_info.get("attackerCountry", "Атака")
        def_c = b_info.get("defenderCountry", "Оборона")
        att_f = b_info.get("attackerFlag", "🔴")
        def_f = b_info.get("defenderFlag", "🛡")
        kb = build_focus_side_keyboard(bid, att_c, def_c, att_f, def_f, prefix="cfocus", select_cb="menu_contract_focus_select", back_cb="menu_auctions")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, f"📜 <b>Оберіть сторону для контрактів</b> ({b_info.get('regionName', 'Битва')}):", kb)
        return

    elif data.startswith("cfocus_set_"):
        if not (bot.subscribers_db.is_admin(chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.answer_callback(cb_id, "⛔ Доступно лише адміністратору або офіцеру контрактів")
            return
        parts = data.replace("cfocus_set_", "").rsplit("_", 1)
        if len(parts) == 2:
            bid, side = parts
            analyzer = get_shared_battle_analyzer()
            battles = await analyzer.get_active_battles_for_focus()
            b_info = next((b for b in battles if b.get("battleId") == bid), {})
            bname = b_info.get("regionName") or b_info.get("region") or "Битва"
            bot.subscribers_db.add_user_contract_battle(chat_id, bid, bname, side)
            await bot.answer_callback(cb_id, f"✅ Додано: {bname} ({side})")
            if msg_id:
                await bot.edit_message(chat_id, msg_id, build_auctions_menu_text(bot.subscribers_db, chat_id), build_auctions_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif data == "sniper_menu_minutes":
        curr_mins = bot.subscribers_db.get_user_sniper_minutes(chat_id)
        m_text = (
            f"⏱ <b>Налаштування часу до кінця битви</b>\n\n"
            f"Поточний поріг: <b>≤ {curr_mins} хв</b>\n\n"
            f"Бот надсилатиме сповіщення про фіолетовий дроп, коли до кінця битви залишиться не більше обраної кількості хвилин."
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, m_text, build_sniper_minutes_keyboard())
        return

    elif data == "sniper_set_mins_custom":
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = "awaiting_sniper_minutes"
        await bot.answer_callback(cb_id, "Введіть кількість хвилин")
        await bot.send_message(chat_id, "⏱ Введіть ціле позитивне число хвилин до кінця битви (наприклад, <code>5</code>):")
        return

    elif data.startswith("sniper_set_mins_"):
        try:
            new_mins = max(1, int(data.replace("sniper_set_mins_", "")))
            bot.subscribers_db.set_user_sniper_minutes(chat_id, new_mins)
            await bot.answer_callback(cb_id, f"⏱ Час до кінця: ≤ {new_mins} хв")
            if msg_id:
                await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        except ValueError:
            await bot.answer_callback(cb_id, "❌ Некоректне значення")
        return

    elif data == "sniper_menu_threshold":
        curr_th = bot.subscribers_db.get_user_threshold(chat_id)
        th_text = (
            f"⚙️ <b>Налаштування вашого особистого порогу шкоди</b>\n\n"
            f"Ваш поточний поріг: <b>{format_int(curr_th)} dmg</b>\n\n"
            f"Бот відсіює битви особисто для вас і надсилає пуші лише тоді, коли для фіолетового дропу потрібно не більше цього значення.\n\n"
            f"Оберіть бажаний поріг або введіть <code>/threshold 75k</code>:"
        )
        if msg_id:
            await bot.edit_message(chat_id, msg_id, th_text, build_threshold_keyboard())
        return

    elif data == "sniper_set_th_custom":
        if not hasattr(bot, "_pending_input"):
            bot._pending_input = {}
        bot._pending_input[chat_id] = "awaiting_sniper_threshold"
        await bot.answer_callback(cb_id, "Введіть поріг шкоди")
        await bot.send_message(chat_id, "⚙️ Введіть ціле позитивне число шкоди (наприклад: <code>40000</code>, <code>40k</code> або <code>1.5m</code>):")
        return

    elif data.startswith("set_th_"):
        new_th = int(data.replace("set_th_", ""))
        bot.subscribers_db.set_user_threshold(chat_id, new_th)
        th_display = "Без обмежень" if new_th > 10000000 else f"{format_int(new_th)} dmg"
        await bot.answer_callback(cb_id, f"Ваш особистий поріг: {th_display}")
        if msg_id:
            await bot.edit_message(chat_id, msg_id, build_sniper_menu_text(bot.subscribers_db, chat_id), build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        return


async def handle_text_message(bot: Any, msg: dict):
    text = (msg.get("text") or "").strip()
    from_user = msg.get("from", {})
    chat = msg.get("chat", {})
    chat_id = str(chat.get("id"))

    bot.subscribers_db.register_user(
        chat_id=chat_id,
        username=from_user.get("username"),
        first_name=from_user.get("first_name")
    )

    words = text.split()
    first_word = words[0].lower() if words else ""
    if "@" in first_word:
        first_word = first_word.split("@")[0]
    clean_cmd = first_word.lstrip("/")

    # Security gate: check if user is authorized or attempting to authenticate
    if not bot.subscribers_db.is_authorized(chat_id):
        auth_success = False
        if first_word in ("/start", "/auth", "/login", "/пароль", "/вхід") and len(words) > 1:
            auth_success = bot.subscribers_db.authorize_user(chat_id, words[1].strip())
        elif text and not text.startswith("/"):
            auth_success = bot.subscribers_db.authorize_user(chat_id, text.strip())

        if auth_success:
            await bot.send_message(
                chat_id,
                "🎉 <b>Доступ надано!</b> Ласкаво просимо до Снайпера Клану WarEra ⚔️\n\n"
                "Пароль успішно підтверджено. Тепер ви маєте повний доступ до снайпінгу битв."
            )
            await bot.send_message(chat_id, build_panel_text(bot.subscribers_db, chat_id), build_main_keyboard(bot.subscribers_db, chat_id))
            return
        else:
            await bot.send_auth_prompt(chat_id)
            return

    if first_word in ("/start", "/menu", "/help") or clean_cmd in ("start", "menu", "help", "меню", "допомога"):
        await bot.send_message(chat_id, build_panel_text(bot.subscribers_db, chat_id), build_main_keyboard(bot.subscribers_db, chat_id))

    elif first_word in ("/status", "/стан") or clean_cmd in ("status", "стан", "статус"):
        await bot.send_message(chat_id, build_panel_text(bot.subscribers_db, chat_id), build_main_keyboard(bot.subscribers_db, chat_id))

    elif hasattr(bot, "_pending_input") and bot._pending_input.get(chat_id) == "awaiting_clan_donation_search" and not text.startswith("/"):
        bot._pending_input.pop(chat_id, None)
        query = text.strip()
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.send_message(chat_id, "⚠️ <code>DONATION_COUNTRY_ID</code> не налаштовано.")
            return
        matches = await svc.search_clans(query)
        if not matches:
            await bot.send_message(
                chat_id,
                f"⚪️ Кланів за запитом <code>{escape_html(query)}</code> не знайдено.",
                reply_markup={"inline_keyboard": [
                    [{"text": "🔍 Спробувати ще раз", "callback_data": "donations_clan_search"}],
                    [{"text": "⬅️ Назад", "callback_data": "menu_donations"}],
                ]},
            )
            return
        if len(matches) == 1:
            mu_id = matches[0]["mu_id"]
            try:
                await svc.sync_transactions()
            except Exception as e:
                logger.warning("Pre-render clan donation sync failed (search): %s", e)
            clan_info = await svc.resolve_clan_roster(mu_id)
            if not clan_info:
                await bot.send_message(
                    chat_id,
                    "⚠️ Не вдалося отримати склад клану. Спробуйте ще раз пізніше.",
                    reply_markup=build_donations_menu_keyboard(bot.subscribers_db, chat_id),
                )
                return
            txt = svc.build_clan_report(clan_info, period="today")
            await bot.send_message(chat_id, txt, reply_markup=build_clan_report_keyboard(mu_id, active_period="today"))
            return
        kb = build_clan_search_results_keyboard(matches)
        await bot.send_message(
            chat_id,
            f"🔍 <b>Знайдено клани за запитом</b> <code>{escape_html(query)}</code>\n"
            "<blockquote>Оберіть потрібний клан зі списку нижче:</blockquote>",
            reply_markup=kb,
        )
        return

    elif hasattr(bot, "_pending_input") and bot._pending_input.get(chat_id) == "awaiting_pill_fighter" and not text.startswith("/"):
        bot._pending_input.pop(chat_id, None)
        raw = text.strip()
        if raw.lower() == "clear":
            bot.subscribers_db.set_fighter_username(chat_id, None)
            await bot.send_message(chat_id, "✅ Прив'язку бійця очищено.", build_pill_regen_keyboard(bot.subscribers_db, chat_id))
        else:
            bot.subscribers_db.set_fighter_username(chat_id, raw)
            await bot.send_message(chat_id, f"✅ Прив'язано бійця: <b>{escape_html(raw)}</b>", build_pill_regen_keyboard(bot.subscribers_db, chat_id))
        return

    elif hasattr(bot, "_pending_input") and str(bot._pending_input.get(chat_id) or "").startswith("awaiting_tier_threshold:") and not text.startswith("/"):
        pending_val = str(bot._pending_input.pop(chat_id))
        tier_k = pending_val.split(":", 1)[1].lower()
        raw = text.strip().lower().replace(" ", "").replace(",", ".")
        try:
            mult = 1
            if raw.endswith(("k", "к")):
                mult = 1000
                raw = raw[:-1]
            elif raw.endswith(("m", "м")):
                mult = 1000000
                raw = raw[:-1]
            val = int(float(raw) * mult)
            if val < 1:
                raise ValueError("Must be >= 1")
            bot.subscribers_db.set_user_tier_threshold(chat_id, tier_k, val)
            await bot.send_message(
                chat_id,
                f"✅ Ліміт шкоди для <b>{tier_k.upper()}</b> встановлено: <b>≤ {format_int(val)} шкоди</b>",
                build_sniper_menu_keyboard(bot.subscribers_db, chat_id),
            )
        except ValueError:
            await bot.send_message(chat_id, "❌ Введіть коректне позитивне число (наприклад: <code>350k</code> або <code>1.2m</code>).")
        return

    elif hasattr(bot, "_pending_input") and str(bot._pending_input.get(chat_id) or "").startswith("awaiting_tier_minutes:") and not text.startswith("/"):
        pending_val = str(bot._pending_input.pop(chat_id))
        tier_k = pending_val.split(":", 1)[1].lower()
        try:
            mins = int(text.strip())
            if mins < 1:
                raise ValueError("Must be >= 1")
            bot.subscribers_db.set_user_tier_minutes(chat_id, tier_k, mins)
            await bot.send_message(
                chat_id,
                f"✅ Вікно часу для <b>{tier_k.upper()}</b> встановлено: <b>≤ {mins} хв</b>",
                build_sniper_menu_keyboard(bot.subscribers_db, chat_id),
            )
        except ValueError:
            await bot.send_message(chat_id, "❌ Введіть коректне позитивне ціле число хвилин (наприклад: <code>20</code>).")
        return

    elif hasattr(bot, "_pending_input") and bot._pending_input.get(chat_id) == "awaiting_sniper_threshold" and not text.startswith("/"):
        bot._pending_input.pop(chat_id, None)
        raw = text.strip().lower().replace(" ", "").replace(",", ".")
        try:
            mult = 1
            if raw.endswith(("k", "к")):
                mult = 1000
                raw = raw[:-1]
            elif raw.endswith(("m", "м")):
                mult = 1000000
                raw = raw[:-1]
            val = int(float(raw) * mult)
            if val < 1:
                raise ValueError("Must be >= 1")
            bot.subscribers_db.set_user_threshold(chat_id, val)
            await bot.send_message(chat_id, f"✅ Особистий поріг шкоди встановлено: <b>≤ {format_int(val)} dmg</b>", build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        except ValueError:
            await bot.send_message(chat_id, "❌ Введіть коректне позитивне число (наприклад: <code>40000</code> або <code>40k</code>).")
        return

    elif hasattr(bot, "_pending_input") and bot._pending_input.get(chat_id) == "awaiting_sniper_minutes" and not text.startswith("/"):
        bot._pending_input.pop(chat_id, None)
        try:
            mins = int(text.strip())
            if mins < 1:
                raise ValueError("Must be >= 1")
            bot.subscribers_db.set_user_sniper_minutes(chat_id, mins)
            await bot.send_message(chat_id, f"✅ Час до кінця битви для фіол-дропу встановлено: <b>≤ {mins} хв</b>", build_sniper_menu_keyboard(bot.subscribers_db, chat_id))
        except ValueError:
            await bot.send_message(chat_id, "❌ Введіть коректне позитивне ціле число хвилин (наприклад: <code>5</code>).")
        return

    elif hasattr(bot, "_pending_input") and bot._pending_input.get(chat_id) == "awaiting_group_chat" and not text.startswith("/"):
        bot._pending_input.pop(chat_id, None)
        raw = text.strip()
        if raw.lower() == "clear":
            bot.subscribers_db.set_user_group_chat(chat_id, None, None)
            await bot.send_message(chat_id, "✅ Груповий чат очищено.", build_group_menu_keyboard(bot.subscribers_db, chat_id))
        else:
            parts = raw.split("/", 1)
            g_id = parts[0].strip()
            t_id = None
            if len(parts) == 2 and parts[1].strip().isdigit():
                t_id = int(parts[1].strip())
            bot.subscribers_db.set_user_group_chat(chat_id, g_id, t_id)
            await bot.send_message(chat_id, f"✅ Груповий чат збережено: <code>{escape_html(raw)}</code>", build_group_menu_keyboard(bot.subscribers_db, chat_id))
        return

    elif first_word in ("/battles", "/битви", "/purple", "/фіол") or clean_cmd in ("battles", "битви", "purple", "фіол"):
        await bot.send_message(chat_id, "🔍 <i>Аналізую битви та шукаю фіолетовий дроп...</i>")
        txt = await bot._get_battles_text(sniper_only=False, chat_id=chat_id)
        await bot.send_message(chat_id, txt)

    elif first_word in ("/bounties", "/баунті") or clean_cmd in ("bounties", "баунті"):
        await bot.send_message(chat_id, "💰 <i>Шукаю відкриті баунті з оплатою за шкоду...</i>")
        txt, kb = await bot._get_contracts_data(chat_id=chat_id)
        await bot.send_message(chat_id, txt, reply_markup=kb)

    elif first_word in ("/contracts", "/контракти", "/auctions", "/аукціони") or clean_cmd in ("contracts", "контракти", "auctions", "аукціони"):
        await bot.send_message(chat_id, "📜 <i>Шукаю активні аукціони найманських контрактів...</i>")
        txt = await bot._get_auctions_text(chat_id=chat_id)
        await bot.send_message(chat_id, txt)

    elif first_word in ("/snipe", "/снайп", "/hot", "/гарячі") or clean_cmd in ("snipe", "снайп", "hot"):
        await bot.send_message(chat_id, "🎯 <i>Шукаю битви на фінішній прямій (15–20 хв до кінця)...</i>")
        txt = await bot._get_battles_text(sniper_only=True, chat_id=chat_id)
        await bot.send_message(chat_id, txt)

    elif first_word in ("/threshold", "/поріг", "/dmg", "/урон") or clean_cmd in ("threshold", "поріг", "dmg", "урон"):
        if len(words) > 1:
            raw_val = words[1].lower().replace("k", "000").replace("к", "000").replace("m", "000000").replace("м", "000000")
            try:
                val = int(raw_val)
                bot.subscribers_db.set_user_threshold(chat_id, val)
                await bot.send_message(chat_id, f"✅ <b>Ваш особистий поріг оновлено:</b> <code>{format_int(val)} dmg</code>\nТепер ви отримуватимете пуші та результати /snipe тільки для битв до цього значення шкоди.")
            except ValueError:
                await bot.send_message(chat_id, "⚠️ Будь ласка, вкажіть число, наприклад: <code>/threshold 75000</code> або <code>/threshold 75k</code>")
        else:
            curr_th = bot.subscribers_db.get_user_threshold(chat_id)
            await bot.send_message(chat_id, f"🎯 <b>Ваш особистий поріг снайпінгу:</b> <code>{format_int(curr_th)} dmg</code>\nЩоб змінити, введіть: <code>/threshold 75000</code> або натисніть кнопку в меню.")

    elif first_word in ("/sniper_on",) or clean_cmd in ("sniper_on", "вкл"):
        bot.subscribers_db.set_sniper_alerts(chat_id, True)
        await bot.send_message(
            chat_id,
            "🎯 <b>Снайпінг битв:</b> Сповіщення за 15–20 хв до кінця раунду <b>УВІМКНЕНО ✅</b>\n\n"
            "Ви отримуватимете особисте повідомлення, щойно з'явиться бій на фінішній прямій з фіолетовим дропом."
        )

    elif first_word in ("/sniper_off",) or clean_cmd in ("sniper_off", "викл"):
        bot.subscribers_db.set_sniper_alerts(chat_id, False)
        await bot.send_message(
            chat_id,
            "🎯 <b>Снайпінг битв:</b> Сповіщення <b>ВИМКНЕНО 🔴</b>\n\n"
            "Автоматичні пуші вимкнено. Ви завжди можете перевірити ситуацію вручну через /snipe."
        )

    elif first_word in ("/bounty_rate", "/rate", "/баунті_рейт", "/рейт") or clean_cmd in ("bounty_rate", "rate", "баунті_рейт", "рейт"):
        if len(words) > 1:
            raw_val = words[1].replace(",", ".")
            try:
                val = float(raw_val)
                if val < 0:
                    val = 0.0
                bot.subscribers_db.set_user_min_bounty_rate(chat_id, val)
                disp = f"≥ {val} 🪙 / 1k" if val > 0 else "Всі (без обмежень)"
                await bot.send_message(
                    chat_id,
                    f"✅ <b>Ваш поріг баунті оновлено:</b> <code>{disp}</code>\n\n"
                    f"Тепер ви отримуватимете пуш-сповіщення тільки про баунті з виплатою від {val} монет за 1k урону."
                )
            except ValueError:
                await bot.send_message(chat_id, "⚠️ Будь ласка, вкажіть число, наприклад: <code>/bounty_rate 0.07</code> або <code>/rate 0.05</code>")
        else:
            curr_rate = bot.subscribers_db.get_user_min_bounty_rate(chat_id)
            disp = f"≥ {curr_rate} 🪙 / 1k" if curr_rate > 0 else "Всі (без обмежень)"
            await bot.send_message(
                chat_id,
                f"💵 <b>Ваш поточний мінімальний поріг баунті:</b> <code>{disp}</code>\n\n"
                f"Щоб змінити, введіть: <code>/bounty_rate 0.07</code> або оберіть значення в меню /start."
            )

    elif first_word in ("/bounties_on", "/баунті_вкл") or clean_cmd in ("bounties_on", "баунті_вкл"):
        bot.subscribers_db.set_contract_alerts(chat_id, True)
        curr_rate = bot.subscribers_db.get_user_min_bounty_rate(chat_id)
        rate_disp = f"≥ {curr_rate} 🪙 / 1k" if curr_rate > 0 else "від 0.01 🪙"
        await bot.send_message(
            chat_id,
            f"💰 <b>Баунті на урон:</b> Сповіщення <b>УВІМКНЕНО ✅</b>\n\n"
            f"🎯 <b>Ваш фільтр ставки:</b> <code>{rate_disp}</code>\n"
            f"Ви отримуватимете особисте сповіщення, щойно з'явиться баунті з виплатою від {rate_disp}."
        )

    elif first_word in ("/bounties_off", "/баунті_викл") or clean_cmd in ("bounties_off", "баунті_викл"):
        bot.subscribers_db.set_contract_alerts(chat_id, False)
        await bot.send_message(
            chat_id,
            "💰 <b>Баунті на урон:</b> Сповіщення <b>ВИМКНЕНО 🔴</b>\n\n"
            "Автоматичні пуші вимкнено. Ви можете перевірити активні виплати в будь-який час через /bounties."
        )

    elif first_word in ("/focus", "/bounty_focus", "/фокус") or clean_cmd in ("focus", "bounty_focus", "фокус"):
        if len(words) > 1:
            raw_arg = " ".join(words[1:]).strip()
            side_override = None
            tokens = raw_arg.split()
            clean_tokens = []
            for t in tokens:
                tl = t.lower()
                if tl in ("def", "defense", "defend", "деф", "оборона", "захист"):
                    side_override = "defender"
                elif tl in ("att", "attack", "atk", "атк", "атака", "напад"):
                    side_override = "attacker"
                elif tl in ("all", "both", "всі", "все", "обидві"):
                    side_override = "all"
                else:
                    clean_tokens.append(t)

            search_query = " ".join(clean_tokens).strip() or raw_arg
            url_match = re.search(r"battle/([a-f0-9]{24})", search_query)
            target_bid = url_match.group(1) if url_match else None
            if not target_bid and re.match(r"^[a-f0-9]{24}$", search_query):
                target_bid = search_query

            analyzer = get_shared_battle_analyzer()
            active_list = await analyzer.get_active_battles_for_focus()

            matched_battle = None
            if target_bid:
                matched_battle = next((b for b in active_list if b.get('battleId') == target_bid), None)
                if not matched_battle:
                    raw_b = await analyzer.fetch_active_battles()
                    b_raw = next((b for b in raw_b if b.get('_id') == target_bid), None)
                    if b_raw:
                        reg_id = b_raw.get('defender', {}).get('region')
                        reg_name = analyzer._regions_cache.get(reg_id, {}).get('name', 'Битва')
                        matched_battle = {
                            'battleId': target_bid,
                            'regionName': reg_name,
                            'hasBounty': False,
                            'wareraUrl': f"https://app.warera.io/battle/{target_bid}"
                        }
            else:
                q = search_query.lower()
                CYR_TO_LAT = {
                    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'ґ': 'g', 'д': 'd', 'е': 'e', 'є': 'ye',
                    'ж': 'zh', 'з': 'z', 'и': 'y', 'і': 'i', 'ї': 'yi', 'й': 'y', 'к': 'k', 'л': 'l',
                    'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
                    'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ь': '', 'ю': 'yu', 'я': 'ya'
                }
                q_lat = ''.join(CYR_TO_LAT.get(c, c) for c in q)

                for b in active_list:
                    reg_l = b.get('regionName', '').lower()
                    att_l = b.get('attackerCountry', '').lower()
                    def_l = b.get('defenderCountry', '').lower()
                    if (q in reg_l or q_lat in reg_l or 
                        q in att_l or q_lat in att_l or 
                        q in def_l or q_lat in def_l):
                        matched_battle = b
                        break

            if matched_battle:
                bid = matched_battle['battleId']
                bname = matched_battle['regionName']
                if side_override:
                    bot.subscribers_db.set_user_focused_battle(chat_id, bid, bname, side=side_override)
                    confirm_text, confirm_kb = await format_focus_confirmed_screen(bid, side=side_override)
                    await bot.send_message(chat_id, confirm_text, confirm_kb)
                else:
                    side_text, side_kb = await format_focus_side_screen(bot.subscribers_db, bid, chat_id=chat_id)
                    await bot.send_message(chat_id, side_text, side_kb)
            else:
                await bot.send_message(
                    chat_id,
                    f"⚠️ Не вдалося знайти активну битву за запитом: <code>{raw_arg}</code>\n"
                    f"Оберіть битву зі списку нижче:",
                )
                text, kb = await format_focus_select_screen(bot.subscribers_db, chat_id=chat_id)
                await bot.send_message(chat_id, text, kb)
        else:
            text, kb = await format_focus_select_screen(bot.subscribers_db, chat_id=chat_id)
            await bot.send_message(chat_id, text, kb)

    elif first_word in ("/unfocus", "/bounty_unfocus", "/розфокус") or clean_cmd in ("unfocus", "bounty_unfocus", "розфокус"):
        focused = bot.subscribers_db.get_user_focused_battle(chat_id)
        prev_name = focused.get("battle_name") if focused else "битви"
        bot.subscribers_db.clear_user_focused_battle(chat_id)
        await bot.send_message(
            chat_id,
            f"🎯 <b>Фокус відстеження битви знято.</b>\n\n"
            f"Більше не відстежуємо <b>{prev_name}</b>.\n"
            f"Відновлено стандартні налаштування сповіщень про баунті.",
            build_bounties_menu_keyboard(bot.subscribers_db, chat_id)
        )

    elif first_word in ("/contract_budget", "/cb", "/бюджет") or clean_cmd in ("contract_budget", "cb", "бюджет"):
        if len(words) > 1:
            raw_val = words[1].replace(",", ".")
            try:
                val = float(raw_val)
                if val < 0:
                    val = 0.0
                bot.subscribers_db.set_user_min_contract_budget(chat_id, val)
                disp = f"≥ {val:g} 🪙" if val > 0 else "Всі (без обмежень)"
                await bot.send_message(
                    chat_id,
                    f"✅ <b>Ваш поріг бюджету контракту оновлено:</b> <code>{disp}</code>\n\n"
                    f"Тепер ви отримуватимете пуш-сповіщення тільки про аукціони з бюджетом від {val:g} монет."
                )
            except ValueError:
                await bot.send_message(chat_id, "⚠️ Будь ласка, вкажіть число, наприклад: <code>/contract_budget 50</code> або <code>/cb 100</code>")
        else:
            curr_budget = bot.subscribers_db.get_user_min_contract_budget(chat_id)
            disp = f"≥ {curr_budget:g} 🪙" if curr_budget > 0 else "Всі (без обмежень)"
            await bot.send_message(
                chat_id,
                f"💰 <b>Ваш поточний мінімальний поріг бюджету контракту:</b> <code>{disp}</code>\n\n"
                f"Щоб змінити, введіть: <code>/contract_budget 50</code> або оберіть значення в меню /start."
            )

    elif first_word in ("/auctions_on", "/contracts_on", "/контракти_вкл") or clean_cmd in ("auctions_on", "contracts_on", "контракти_вкл"):
        bot.subscribers_db.set_auction_alerts(chat_id, True)
        if bot.subscribers_db.is_contract_officer(chat_id):
            bot.subscribers_db.set_officer_alerts_enabled(chat_id, True)
        curr_budget = bot.subscribers_db.get_user_min_contract_budget(chat_id)
        budget_disp = f"≥ {curr_budget:g} 🪙" if curr_budget > 0 else "від 0 🪙"
        await bot.send_message(
            chat_id,
            f"📜 <b>Аукціони найманських контрактів:</b> Сповіщення <b>УВІМКНЕНО ✅</b>\n\n"
            f"💰 <b>Ваш фільтр бюджету:</b> <code>{budget_disp}</code>\n"
            f"Ви отримуватимете особисте сповіщення, щойно країна виставить контракт на аукціон!"
        )

    elif first_word in ("/auctions_off", "/contracts_off", "/контракти_викл") or clean_cmd in ("auctions_off", "contracts_off", "контракти_викл"):
        bot.subscribers_db.set_auction_alerts(chat_id, False)
        if bot.subscribers_db.is_contract_officer(chat_id):
            bot.subscribers_db.set_officer_alerts_enabled(chat_id, False)
        await bot.send_message(
            chat_id,
            "📜 <b>Аукціони найманських контрактів:</b> Сповіщення <b>ВИМКНЕНО 🔴</b>\n\n"
            "Автоматичні пуші вимкнено. Ви можете перевірити активні аукціони в будь-який час через /contracts."
        )

    elif first_word in ("/donations_today",) or clean_cmd == "donations_today":
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.send_message(chat_id, "⚠️ <code>DONATION_COUNTRY_ID</code> не налаштовано.")
            return
        txt = await _sync_and_build_donation_report(svc, "today")
        await bot.send_message(chat_id, txt, parse_mode="HTML")

    elif first_word in ("/donations_week",) or clean_cmd == "donations_week":
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.send_message(chat_id, "⚠️ <code>DONATION_COUNTRY_ID</code> не налаштовано.")
            return
        txt = await _sync_and_build_donation_report(svc, "week")
        await bot.send_message(chat_id, txt, parse_mode="HTML")

    elif first_word in ("/donations_sync",) or clean_cmd == "donations_sync":
        if not (bot._is_admin(from_user.get("id"), chat_id) or bot.subscribers_db.is_contract_officer(chat_id)):
            await bot.send_message(chat_id, "⛔ Команда доступна лише офіцерам та адміністраторам.")
            return
        from donation_service import get_donation_monitor_service
        svc = get_donation_monitor_service()
        if not svc.country_id:
            await bot.send_message(chat_id, "⚠️ <code>DONATION_COUNTRY_ID</code> не налаштовано.")
            return
        was_bootstrap = not svc.db.has_any_baseline(svc.country_id)
        added = await svc.sync_transactions(force_roster=True)
        if was_bootstrap and svc.db.has_any_baseline(svc.country_id):
            await bot.send_message(
                chat_id,
                f"✅ Стартову базу донатів зафіксовано (бійців у ростері: <b>{len(svc._roster)}</b>).\n"
                f"Усі нові донати з цього моменту вже потраплять у звіт.",
            )
        else:
            await bot.send_message(chat_id, f"✅ Синхронізацію донатів завершено. Нових записів: <b>{added}</b>.")

    elif first_word in ("/revoke", "/відкликати") and len(words) > 1:
        if not bot._is_admin(from_user.get("id"), chat_id):
            await bot.send_message(chat_id, "⛔ Команда доступна лише адміністратору.")
            return
        target_cid = words[1].strip()
        bot.subscribers_db.revoke_user(target_cid)
        await bot.send_message(chat_id, f"🔒 Доступ для користувача <code>{target_cid}</code> відкликано.")

    elif first_word in ("/subscribers", "/users") or clean_cmd in ("subscribers", "users", "бійці"):
        if not bot._is_admin(from_user.get("id"), chat_id):
            await bot.send_message(chat_id, "⛔ Список підписників доступний лише адміністратору.")
            return
        all_subs = bot.subscribers_db.get_all_subscribers()
        sub_text = f"👥 <b>Підписники снайпер-бота ({len(all_subs)} бійців):</b>\n\n"
        for cid, u in all_subs.items():
            name = escape_html(u.get("first_name", "Fighter"))
            uname = f"@{escape_html(u['username'])}" if u.get("username") and u['username'] != "Unknown" else "без юзернейму"
            s_ico = "🎯" if u.get("sniper_alerts", True) else "⚪"
            c_ico = "💰" if u.get("contract_alerts", False) else "⚪"
            a_ico = "📜" if u.get("auction_alerts", False) else "⚪"
            sub_text += f"• <code>{escape_html(cid)}</code>: <b>{name}</b> ({uname}) [{s_ico} {c_ico} {a_ico}]\n"
        await bot.send_message(chat_id, sub_text)
