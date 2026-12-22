"""Offline unit tests for T5 (Legendary) & T6 (Mythic) Drop Sniper and compact icon previews."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import bot_formatter
import bot_handlers
import bot_keyboards
from battle_analyzer import WarEraBattleAnalyzer
from battle_sniper_worker import BattleSniperWorker
from equipment_data import resolve_drop_icon_url
from subscribers_db import SubscribersDB
from telegram_base import TelegramSender


def test_tier_cutoffs_extracted_without_extra_api_calls():
    analyzer = WarEraBattleAnalyzer(client=MagicMock())
    ranks = [
        {"rank": 1, "value": 1_200_000, "user": "u1", "lootItem": {"code": "jet"}},
        {"rank": 2, "value": 900_000, "user": "u2", "lootItem": {"code": "helmet6"}},
        {"rank": 3, "value": 400_000, "user": "u3", "lootItem": {"code": "tank"}},
        {"rank": 4, "value": 250_000, "user": "u4", "lootItem": {"code": "chest5"}},
        {"rank": 5, "value": 70_000, "user": "u5", "lootItem": {"code": "sniper"}},
        {"rank": 6, "value": 30_000, "user": "u6", "lootItem": {"code": "rifle"}},
    ]
    res = analyzer._analyze_ranking_cutoff(ranks)
    tc = res["tier_cutoffs"]

    assert tc["t6"]["has_drop"] is True
    assert tc["t6"]["min_damage"] == 900_000
    assert tc["t6"]["item_code"] == "helmet6"
    assert tc["t6"]["icon_url"] == "https://media.warera.io/images/itemsv2/helmet.png"

    assert tc["t5"]["has_drop"] is True
    assert tc["t5"]["min_damage"] == 250_000
    assert tc["t5"]["item_code"] == "chest5"
    assert tc["t5"]["icon_url"] == "https://media.warera.io/images/itemsv2/chest.png"

    assert tc["t4"]["has_drop"] is True
    assert tc["t4"]["min_damage"] == 70_000
    assert tc["t4"]["item_code"] == "sniper"
    assert tc["t4"]["icon_url"] == "https://media.warera.io/images/itemsv2/sniper.png"


def test_resolve_drop_icon_url_and_override(monkeypatch):
    monkeypatch.delenv("DROP_ICON_BASE_URL", raising=False)
    assert resolve_drop_icon_url("t5", "tank") == "https://media.warera.io/images/itemsv2/tank.png"
    assert resolve_drop_icon_url("t6", "helmet6") == "https://media.warera.io/images/itemsv2/helmet.png"
    assert resolve_drop_icon_url("t5", None) == "https://media.warera.io/images/itemsv2/case1.png"
    assert resolve_drop_icon_url("t6", None) == "https://media.warera.io/images/itemsv2/case2.png"
    assert resolve_drop_icon_url("t4", None) == "https://media.warera.io/images/itemsv2/sniper.png"

    monkeypatch.setenv("DROP_ICON_BASE_URL", "https://cdn.example.com/icons/")
    assert resolve_drop_icon_url("t6", "jet") == "https://cdn.example.com/icons/jet.png"

    # Non-HTTPS override fails safely to None
    monkeypatch.setenv("DROP_ICON_BASE_URL", "http://insecure.example.com/icons")
    assert resolve_drop_icon_url("t6", "jet") is None


def test_telegram_sender_link_preview_options_no_conflict():
    sent_payloads = []

    async def fake_post(url, json=None):
        sent_payloads.append(json)
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"result": {"message_id": 101}}
        return resp

    sender = TelegramSender(token="123:test")
    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.post = AsyncMock(side_effect=fake_post)
    sender._http_client = mock_client

    preview = {
        "is_disabled": False,
        "url": "https://media.warera.io/images/itemsv2/jet.png",
        "prefer_small_media": True,
        "show_above_text": False,
    }
    asyncio.run(sender.send_message("111", "<b>Test</b>", link_preview_options=preview))
    asyncio.run(sender.send_message("111", "<b>Plain</b>"))

    assert sent_payloads[0]["link_preview_options"] == preview
    assert "disable_web_page_preview" not in sent_payloads[0]
    assert "link_preview_options" not in sent_payloads[1]
    assert sent_payloads[1]["disable_web_page_preview"] is True


def test_legacy_subscriber_defaults_t5_t6_off(tmp_path):
    subs_file = tmp_path / "subs.json"
    subs_file.write_text(json.dumps({"u_old": {"chat_id": "u_old", "authorized": True, "sniper_alerts": True}}), encoding="utf-8")
    db = SubscribersDB(storage_path=str(subs_file))

    t5 = db.get_user_tier_settings("u_old", "t5")
    t6 = db.get_user_tier_settings("u_old", "t6")
    assert t5 == {"tier": "t5", "enabled": False, "max_damage": 350_000, "minutes": 20}
    assert t6 == {"tier": "t6", "enabled": False, "max_damage": 1_000_000, "minutes": 25}

    gs = db.get_user_group_settings("u_old")
    assert gs["events"]["t5"] is False
    assert gs["events"]["t6"] is False
    assert gs["events"]["sniper"] is True


def test_t5_t6_alert_triggers_dedup_and_card_html(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://mace.example.com")
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("u1", "Alpha")
    db.set_user_tier_alerts("u1", "t5", True)
    db.set_user_tier_threshold("u1", "t5", 350_000)
    db.set_user_tier_minutes("u1", "t5", 20)
    db.set_user_tier_alerts("u1", "t6", True)
    db.set_user_tier_threshold("u1", "t6", 1_000_000)
    db.set_user_tier_minutes("u1", "t6", 25)
    db.set_user_group_chat("u1", "-100999", topic_id=5)
    db.set_user_group_ping_enabled("u1", True)
    db.toggle_user_group_event("u1", "t5")  # -> True

    battle = {
        "battleId": "b1",
        "type": "war",
        "region": {"name": "Lviv<East>"},
        "attacker": {"name": "UA"},
        "defender": {"name": "PL"},
        "round": {"id": "r1", "number": 2},
        "timing": {"status": "active", "minutesLeft": 18},
        "roundCutoff": {"has_purple": False},
        "battleCutoff": {"has_purple": False},
        "dropTargets": {
            "t5": {
                "tier": "t5", "side": "merged", "has_drop": True,
                "min_damage": 280_000, "needed_damage": 280_001, "item_code": "tank",
                "eta_minutes": 18,
            },
            "t6": {
                "tier": "t6", "side": "merged", "has_drop": True,
                "min_damage": 1_500_000, "needed_damage": 1_500_001, "item_code": "jet",
                "eta_minutes": 18,
            },
        },
        "wareraUrl": "https://app.warera.io/battle/b1",
    }

    dedup_file = tmp_path / "dedup.json"
    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=db):
        worker = BattleSniperWorker(check_interval=50, dedup_path=str(dedup_file))
    worker.analyzer = MagicMock()
    worker.analyzer.last_fetch_ok = True
    worker.analyzer.get_all_battles_intel = AsyncMock(return_value=[battle])
    worker.analyzer.get_active_contracts = AsyncMock(return_value=[])
    worker.send_telegram_alert = AsyncMock()
    worker._check_pill_regen_overflow = AsyncMock()

    asyncio.run(worker.check_battles_cycle())
    worker._save_dedup_state()

    # T5 fires for DM (u1) and group (-100999); T6 exceeds 1M limit so skipped!
    assert len(worker.send_telegram_alert.await_args_list) == 2
    dm_call, grp_call = worker.send_telegram_alert.await_args_list
    assert dm_call.args[0] == "u1"
    dm_text = dm_call.args[1]
    assert "🟡 <b>ЛЕГЕНДАРНИЙ ДРОП • Lviv&lt;East&gt;</b>" in dm_text
    assert "<blockquote>\n" not in dm_text and "\n</blockquote>" not in dm_text
    assert "Оцінка" not in dm_text
    assert dm_call.kwargs["link_preview_options"]["prefer_small_media"] is True
    assert dm_call.kwargs["link_preview_options"]["url"] == "https://mace.example.com/preview/drop/t5/tank"
    assert grp_call.args[0] == "-100999"
    assert grp_call.kwargs["message_thread_id"] == 5

    # Restart simulation -> persistent dedup prevents duplicate T5 alert
    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=db):
        worker2 = BattleSniperWorker(check_interval=50, dedup_path=str(dedup_file))
    worker2.analyzer = worker.analyzer
    worker2.send_telegram_alert = AsyncMock()
    worker2._check_pill_regen_overflow = AsyncMock()
    asyncio.run(worker2.check_battles_cycle())
    worker2.send_telegram_alert.assert_not_awaited()


def test_sniper_menu_ui_and_custom_pending_input(tmp_path):
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("u1", "Alpha")
    db.set_user_tier_alerts("u1", "t5", True)

    panel = bot_formatter.build_panel_text(db, "u1")
    assert "✅ Снайпер: 🟣75k • 🟡350k" in panel
    assert "<blockquote>\n" not in panel

    menu_txt = bot_formatter.build_sniper_menu_text(db, "u1")
    assert "🎯 <b>СНАЙПЕР ДРОПУ</b>" in menu_txt
    assert "✅ 🟣 <b>T4 Фіол</b>" in menu_txt
    assert "✅ 🟡 <b>T5 Лега</b>" in menu_txt
    assert "❌ 🔴 <b>T6 Міфік</b>" in menu_txt
    assert "<blockquote>\n" not in menu_txt

    kb_sniper = bot_keyboards.build_sniper_menu_keyboard(db, "u1")
    sniper_labels = [b["text"] for r in kb_sniper["inline_keyboard"] for b in r]
    assert "✅ 🟣 T4" in sniper_labels
    assert "✅ 🟡 T5" in sniper_labels
    assert "❌ 🔴 T6" in sniper_labels

    kb_t5_th = bot_keyboards.build_tier_threshold_keyboard("t5")
    t5_labels = [b["text"] for r in kb_t5_th["inline_keyboard"] for b in r]
    assert "200k" in t5_labels and "350k" in t5_labels and "500k" in t5_labels and "✏️ Свій" in t5_labels

    kb_t6_m = bot_keyboards.build_tier_minutes_keyboard("t6")
    t6_m_labels = [b["text"] for r in kb_t6_m["inline_keyboard"] for b in r]
    assert "10 хв" in t6_m_labels and "15 хв" in t6_m_labels and "25 хв" in t6_m_labels and "30 хв" in t6_m_labels

    # Test preset callback + custom pending input
    bot = MagicMock()
    bot.subscribers_db = db
    bot._is_admin = MagicMock(return_value=False)
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()
    bot._pending_input = {}

    with patch("bot_handlers.bot_is_auth", return_value=True) if hasattr(bot_handlers, "bot_is_auth") else patch("subscribers_db.config.TELEGRAM_CHAT_IDS", []):
        db._subscribers["u1"]["authorized"] = True
        db.save()
        asyncio.run(bot_handlers.handle_callback_query(bot, {
            "id": "c1", "data": "tier_set_th_t6_1500000",
            "from": {"id": 1}, "message": {"chat": {"id": "u1"}, "message_id": 10},
        }))
        assert db.get_user_tier_threshold("u1", "t6") == 1_500_000

        asyncio.run(bot_handlers.handle_callback_query(bot, {
            "id": "c2", "data": "tier_set_mins_custom_t5",
            "from": {"id": 1}, "message": {"chat": {"id": "u1"}, "message_id": 10},
        }))
        assert bot._pending_input["u1"] == "awaiting_tier_minutes:t5"

        asyncio.run(bot_handlers.handle_text_message(bot, {
            "text": "17", "from": {"id": 1}, "chat": {"id": "u1"},
        }))
        assert db.get_user_tier_minutes("u1", "t5") == 17


def test_snipe_urgency_icon_and_tier_threshold_filtering():
    battles = [
        {
            "battleId": "b_too_high",
            "type": "war",
            "region": {"name": "TooHigh"},
            "attacker": {"name": "UA", "roundPoints": 200},
            "defender": {"name": "PL", "roundPoints": 150},
            "round": {"number": 1},
            "timing": {"isSniperWindow": True, "minutesLeft": 15, "formattedEta": "~15 хв"},
            "roundCutoff": {"has_purple": True, "min_damage_for_purple": 297_386, "cutoff_rank": 5, "last_purple_item": {"name": "Sniper"}},
            "battleCutoff": {"has_purple": False},
            "dropTargets": {
                "t4": {"has_drop": True, "min_damage": 297_386},
                "t5": {"has_drop": True, "min_damage": 1_474_123},
            },
            "wareraUrl": "https://app.warera.io/battle/b_too_high",
        },
        {
            "battleId": "b_t5_match",
            "type": "war",
            "region": {"name": "MatchT5"},
            "attacker": {"name": "UA", "roundPoints": 220},
            "defender": {"name": "DE", "roundPoints": 100},
            "round": {"number": 2},
            "timing": {"isSniperWindow": True, "minutesLeft": 14, "formattedEta": "~14 хв"},
            "roundCutoff": {"has_purple": True, "min_damage_for_purple": 180_000, "cutoff_rank": 10, "last_purple_item": {"name": "Sniper"}},
            "battleCutoff": {"has_purple": False},
            "dropTargets": {
                "t4": {"has_drop": True, "min_damage": 180_000},
                "t5": {"has_drop": True, "min_damage": 300_000},
            },
            "wareraUrl": "https://app.warera.io/battle/b_t5_match",
        },
    ]

    # Only T4<=100k enabled -> both battles excluded, clean empty state
    tiers_t4_only = {
        "t4": {"enabled": True, "max_damage": 100_000, "minutes": 20},
        "t5": {"enabled": False, "max_damage": 350_000, "minutes": 20},
        "t6": {"enabled": False, "max_damage": 1_000_000, "minutes": 25},
    }
    txt_empty = bot_formatter.format_battles_text(battles, sniper_only=True, max_dmg=100_000, tier_settings=tiers_t4_only)
    assert "🟣≤100k" in txt_empty
    assert "TooHigh" in txt_empty  # shown in "Відсіяно за порогом"
    assert "Немає битв у вікні в межах твоїх лімітів" in txt_empty
    assert "<blockquote>\n" not in txt_empty

    # T4<=100k + T5<=350k enabled -> MatchT5 included, TooHigh excluded, leading 🔥 used (not 🔴)
    tiers_t4_t5 = {
        "t4": {"enabled": True, "max_damage": 100_000, "minutes": 20},
        "t5": {"enabled": True, "max_damage": 350_000, "minutes": 20},
        "t6": {"enabled": False, "max_damage": 1_000_000, "minutes": 25},
    }
    txt = bot_formatter.format_battles_text(battles, sniper_only=True, max_dmg=100_000, tier_settings=tiers_t4_t5)
    assert "🟣≤100k • 🟡≤350k" in txt
    assert "MatchT5" in txt
    assert "TooHigh" not in txt
    assert "🔥 <b>1. MatchT5</b>" in txt
    assert "🔴 <b>1." not in txt
    assert "<blockquote>\n" not in txt
