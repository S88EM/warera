import asyncio
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import bot_formatter
import bot_keyboards
from battle_sniper_worker import BattleSniperWorker
from donation_formatter import format_daily_report, format_weekly_report, split_telegram_message
from sniper_bot import SniperBotController
from subscribers_db import SubscribersDB


def _make_worker(tmp_path):
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=db):
        worker = BattleSniperWorker(check_interval=50, dedup_path=str(tmp_path / "dedup.json"))
    worker.subscribers_db = db
    worker.analyzer = MagicMock()
    worker.analyzer.last_fetch_ok = True
    worker.analyzer.get_all_battles_intel = AsyncMock(return_value=[])
    worker.analyzer.get_priority_country_orders = AsyncMock(return_value=[])
    worker.analyzer.get_active_contracts = AsyncMock(return_value=[])
    worker.send_telegram_alert = AsyncMock()
    worker._check_pill_regen_overflow = AsyncMock()
    return worker, db


def test_priority_order_auto_bounties_and_filters(tmp_path):
    worker, db = _make_worker(tmp_path)
    # u_on: alerts ON, min_rate 0.2, no manual focus -> gets matching priority order bounty
    db.register_user("u_on", "Alpha")
    db.set_contract_alerts("u_on", True)
    db.set_user_min_bounty_rate("u_on", 0.2)
    # u_high: alerts ON, min_rate 1.0 -> skipped (0.5 < 1.0)
    db.register_user("u_high", "Bravo")
    db.set_contract_alerts("u_high", True)
    db.set_user_min_bounty_rate("u_high", 1.0)
    # u_off: alerts OFF -> skipped
    db.register_user("u_off", "Charlie")
    db.set_contract_alerts("u_off", False)

    worker._country_orders = [
        {"battleId": "b_prio", "side": "defender", "colorLabel": "🔴 Червоний"}
    ]
    worker.analyzer.get_active_contracts.return_value = [
        {
            "battleId": "b_prio", "roundId": "r1", "side": "defender", "ratePer1k": 0.5,
            "pool": 1000, "region": "Lviv", "type": "war", "country": "UA", "flag": "🇺🇦",
        },
        {
            "battleId": "b_nonprio", "roundId": "r2", "side": "attacker", "ratePer1k": 5.0,
            "pool": 5000, "region": "Other", "type": "war", "country": "PL", "flag": "🇵🇱",
        },
    ]

    asyncio.run(worker.check_battles_cycle())
    recipients = [c.args[0] for c in worker.send_telegram_alert.await_args_list]
    assert recipients == ["u_on"]
    sent_text = worker.send_telegram_alert.await_args_list[0].args[1]
    assert "<blockquote>" in sent_text
    assert "Ордер країни" in sent_text
    assert "Lviv" in sent_text
    assert "Other" not in sent_text


def test_manual_focus_overrides_priority_orders_and_restores_on_finish(tmp_path):
    worker, db = _make_worker(tmp_path)
    db.register_user("u1", "Fighter")
    db.set_contract_alerts("u1", True)
    db.add_user_focused_battle("u1", "b_manual", "Kharkiv", "attacker")

    worker._country_orders = [
        {"battleId": "b_prio", "side": "defender", "colorLabel": "🟡 Жовтий"}
    ]
    worker.analyzer.get_active_contracts.return_value = [
        {"battleId": "b_prio", "roundId": "r1", "side": "defender", "ratePer1k": 2.0, "pool": 900, "region": "Lviv", "type": "war", "country": "UA", "flag": "🇺🇦"},
        {"battleId": "b_manual", "roundId": "r1", "side": "attacker", "ratePer1k": 0.3, "pool": 500, "region": "Kharkiv", "type": "war", "country": "UA", "flag": "🇺🇦"},
    ]
    worker.analyzer.get_all_battles_intel.return_value = [
        {"battleId": "b_manual", "round": {"id": "r1"}, "timing": {"status": "active", "minutesLeft": 50}, "roundCutoff": {}},
        {"battleId": "b_prio", "round": {"id": "r1"}, "timing": {"status": "active", "minutesLeft": 50}, "roundCutoff": {}},
    ]

    # Cycle 1: manual focus overrides priority orders -> only Kharkiv sent
    asyncio.run(worker.check_battles_cycle())
    assert len(worker.send_telegram_alert.await_args_list) == 1
    msg1 = worker.send_telegram_alert.await_args_list[0].args[1]
    assert "Kharkiv" in msg1 and "Свій фокус" in msg1
    assert "Lviv" not in msg1

    # Remove b_manual from active battles: 1st missing cycle keeps focus (PR 1 grace)
    worker.send_telegram_alert.reset_mock()
    worker.analyzer.get_all_battles_intel.return_value = [
        {"battleId": "b_prio", "round": {"id": "r1"}, "timing": {"status": "active", "minutesLeft": 50}, "roundCutoff": {}},
    ]
    asyncio.run(worker.check_battles_cycle())
    assert len(db.get_user_focused_battles("u1")) == 1

    # 2nd missing cycle clears manual focus and restores priority country-order auto-bounties!
    worker.send_telegram_alert.reset_mock()
    asyncio.run(worker.check_battles_cycle())
    assert db.get_user_focused_battles("u1") == []
    texts = [c.args[1] for c in worker.send_telegram_alert.await_args_list]
    assert any("Ордер країни" in t and "Lviv" in t for t in texts)


def test_tactical_minimalism_ui_rbac_and_donation_formatting(tmp_path):
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("reg_1", "Regular")
    db.register_user("off_1", "Officer")
    db.set_contract_officer("off_1", True)

    with patch("subscribers_db.config.TELEGRAM_CHAT_IDS", ["admin_1"]):
        db.register_user("admin_1", "Admin")
        panel = bot_formatter.build_panel_text(db, "reg_1")
        assert "WARERA • ПАНЕЛЬ БІЙЦЯ" in panel
        assert "<blockquote>" in panel

        kb_reg = bot_keyboards.build_main_keyboard(db, "reg_1")
        reg_cbs = [b["callback_data"] for r in kb_reg["inline_keyboard"] for b in r]
        assert "menu_auctions" not in reg_cbs
        assert "menu_alerts" in reg_cbs and "menu_donations" in reg_cbs

        kb_off = bot_keyboards.build_main_keyboard(db, "off_1")
        off_cbs = [b["callback_data"] for r in kb_off["inline_keyboard"] for b in r]
        assert "menu_auctions" in off_cbs

    # Donation HTML formatting: <=10 uses plain <blockquote> (no leading newline), >10 uses <blockquote expandable> + escapes <>&
    rows_small = [{"user_id": "1", "username": "A<B>&C", "total": Decimal("50")}]
    rep_small = format_daily_report(date(2026, 12, 22), rows_small)
    assert "🏛 <b>ДОНАТИ В КРАЇНУ • 22.12.26</b>" in rep_small
    assert "<blockquote>1. A&lt;B&gt;&amp;C — <code>50g</code></blockquote>" in rep_small
    assert "<blockquote expandable>" not in rep_small

    rows_ten = [{"user_id": str(i), "username": f"U{i}", "total": Decimal("10")} for i in range(10)]
    rep_ten = format_daily_report(date(2026, 12, 22), rows_ten)
    assert "<blockquote>1." in rep_ten and "<blockquote expandable>" not in rep_ten

    rows_big = [{"user_id": str(i), "username": f"U{i}", "total": Decimal("10")} for i in range(12)]
    rep_big = format_weekly_report(date(2026, 12, 14), date(2026, 12, 20), rows_big)
    assert "<blockquote expandable>1." in rep_big
    assert "Всього: <code>120g</code>" in rep_big

    # HTML-safe >4096 split balances blockquote
    huge = "<b>HEADER</b>\n<blockquote>\n" + ("1. Fighter — <code>10g</code>\n" * 220) + "</blockquote>"
    chunks = split_telegram_message(huge, max_len=4096)
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)
    assert chunks[0].count("<blockquote>") == chunks[0].count("</blockquote>")


def test_set_my_commands_trimmed_to_six():
    captured = {}

    async def fake_post(url, json=None):
        captured["commands"] = json["commands"]
        return MagicMock(status_code=200)

    with patch("sniper_bot.get_shared_subscribers_db", return_value=MagicMock()):
        bot = SniperBotController(token="123:test")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(side_effect=fake_post)
    bot.get_client = AsyncMock(return_value=mock_http)

    asyncio.run(bot.register_commands())
    cmds = [c["command"] for c in captured["commands"]]
    assert cmds == ["menu", "snipe", "battles", "bounties", "donations_today", "donations_week"]


def test_donations_sync_edits_in_place_and_uses_unified_keyboard(tmp_path):
    import bot_handlers

    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("admin_1", "Admin")
    bot = MagicMock()
    bot.subscribers_db = db
    bot._is_admin = MagicMock(return_value=True)
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()

    svc = MagicMock()
    svc.country_id = "c_ua"
    svc.db.has_any_baseline = MagicMock(return_value=True)
    svc.sync_transactions = AsyncMock(return_value=2)
    svc.build_daily_report = MagicMock(return_value="🏛 <b>ДОНАТИ В КРАЇНУ • 22.12.26</b>\n<blockquote>1. Alpha — <code>10g</code></blockquote>")

    cb = {
        "id": "cb1",
        "data": "donations_sync",
        "from": {"id": 123, "first_name": "Admin"},
        "message": {"chat": {"id": 123}, "message_id": 42},
    }
    with patch("donation_service.get_donation_monitor_service", return_value=svc):
        asyncio.run(bot_handlers.handle_callback_query(bot, cb))

    bot.send_message.assert_not_awaited()
    bot.edit_message.assert_awaited_once()
    call_args = bot.edit_message.await_args.args
    call_kwargs = bot.edit_message.await_args.kwargs
    assert call_args[0] == "123"
    assert call_args[1] == 42
    assert call_args[2].startswith("✅ Синхронізовано (нових: 2).\n\n")
    kb = call_kwargs.get("reply_markup") or (call_args[3] if len(call_args) > 3 else {})
    labels = [b["text"] for r in kb["inline_keyboard"] for b in r]
    assert "📅 Сьогодні" in labels
    assert "🏠 Меню" in labels
    assert "🪙 Сьогодні" not in labels
    assert "🔙 Головне меню" not in labels
