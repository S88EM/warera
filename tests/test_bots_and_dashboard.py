import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from aiohttp.test_utils import make_mocked_request

import config
from telegram_base import BaseTelegramBot
from telegram_bot import TelegramBotController
from sniper_bot import SniperBotController
import equipment_dashboard


def test_bots_inherit_base_telegram_bot():
    assert issubclass(TelegramBotController, BaseTelegramBot)
    assert issubclass(SniperBotController, BaseTelegramBot)

    sniper = SniperBotController(token="123:test")
    assert sniper.base_url == "https://api.telegram.org/bot123:test"
    assert hasattr(sniper, "send_message")
    assert hasattr(sniper, "edit_message")
    assert hasattr(sniper, "answer_callback")


def test_dashboard_post_auth_guard(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_API_TOKEN", "secret-token")

    async def ok_handler(request):
        from aiohttp import web
        return web.json_response({"status": "ok"})

    # 1. Missing token outside Ingress -> 401
    req_unauth = make_mocked_request("POST", "/api/scan")
    resp_unauth = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_unauth, ok_handler))
    assert resp_unauth.status == 401

    # 2. Valid X-Dashboard-Token -> 200
    req_auth = make_mocked_request("POST", "/api/scan", headers={"X-Dashboard-Token": "secret-token"})
    resp_auth = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_auth, ok_handler))
    assert resp_auth.status == 200

    # 3. Home Assistant Ingress request -> 200 without external token
    req_ingress = make_mocked_request("POST", "/api/scan", headers={"X-Ingress-Path": "/api/hassio_ingress/xyz"})
    resp_ingress = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_ingress, ok_handler))
    assert resp_ingress.status == 200


def test_focus_select_screen_renders_active_battles(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    import bot_formatter

    fake_battles = [
        {
            "battleId": "67c01234567890abcdef1234",
            "regionName": "Agadez",
            "type": "war",
            "roundNumber": 2,
            "attackerCountry": "Ukraine",
            "attackerFlag": "🇺🇦",
            "defenderCountry": "Poland",
            "defenderFlag": "🇵🇱",
            "attackerRate": 0.5,
            "defenderRate": 0.0,
            "hasBounty": True,
            "maxBountyRate": 0.5,
        }
    ]
    fake_analyzer = MagicMock()
    fake_analyzer.get_active_battles_for_focus = AsyncMock(return_value=fake_battles)
    monkeypatch.setattr(bot_formatter, "get_shared_battle_analyzer", lambda: fake_analyzer)

    fake_db = MagicMock()
    fake_db.get_user_focused_battle.return_value = None

    text, kb = asyncio.run(bot_formatter.format_focus_select_screen(fake_db, chat_id="123", page=0))
    assert "Всього: 1" in text
    rows = kb.get("inline_keyboard", [])
    assert any("Agadez" in btn["text"] for row in rows for btn in row)


def test_cheap_market_item_notifications_disabled(tmp_path):
    """Cheap market item alerts and private market bot are disabled; cache refresh for build optimizer remains."""
    from equipment_scanner import EquipmentScannerApp
    from notifier import Notifier
    from orchestrator import TaskOrchestrator
    from subscribers_db import SubscribersDB

    assert TaskOrchestrator().enable_market_bot is False

    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("admin_1", "Admin")
    assert db.set_market_alerts("admin_1", True) is False
    assert db.get_market_chat_ids() == []

    notifier = Notifier(telegram_token="tok", telegram_chat_ids=["admin_1"])
    notifier._notify_equipment_telegram = AsyncMock()
    notifier._notify_equipment_console = MagicMock()
    asyncio.run(notifier.notify_equipment(MagicMock()))
    notifier._notify_equipment_telegram.assert_not_awaited()
    notifier._notify_equipment_console.assert_not_called()

    app = EquipmentScannerApp()
    assert app.tg_bot is None
    app.equipment_list = ["gun3"]
    app.api = MagicMock()
    app.api.get_equipment_offers = AsyncMock(return_value=[{"_id": "o1", "price": 10.0, "item": {"skills": {}}}])
    app.api.get_prices = AsyncMock(return_value={"ammo": 0.1})
    app.notifier = MagicMock()
    app.notifier.notify_equipment = AsyncMock()

    with patch("market_cache.save_market_cheapest_cache") as mock_save:
        found = asyncio.run(app.run_scan_cycle(1))

    assert found == 0
    assert app.active_deals == {}
    assert "gun3" in app.latest_market_offers
    app.notifier.notify_equipment.assert_not_awaited()
    mock_save.assert_called_once()

