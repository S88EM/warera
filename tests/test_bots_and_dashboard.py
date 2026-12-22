import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from aiohttp.test_utils import make_mocked_request

import config
from telegram_base import BaseTelegramBot
from sniper_bot import SniperBotController
import equipment_dashboard


def test_bots_inherit_base_telegram_bot(tmp_path):
    assert issubclass(SniperBotController, BaseTelegramBot)

    with patch("sniper_bot.get_shared_subscribers_db") as mock_db_fn:
        mock_db_fn.return_value = MagicMock()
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

    # 3. Home Assistant Ingress request from trusted supervisor/loopback IP -> 200 without external token
    req_ingress = make_mocked_request("POST", "/api/scan", headers={"X-Ingress-Path": "/api/hassio_ingress/xyz"})
    req_ingress._cache["remote"] = "127.0.0.1"
    resp_ingress = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_ingress, ok_handler))
    assert resp_ingress.status == 200


def test_dashboard_root_and_ingress_serve_clan_html():
    import clan_dashboard

    req_root = make_mocked_request("GET", "/")
    resp_root = asyncio.run(equipment_dashboard.handle_html_views(req_root))
    assert resp_root.status == 200
    assert resp_root.text == clan_dashboard.CLAN_DASHBOARD_HTML

    req_ingress = make_mocked_request(
        "GET",
        "/api/hassio_ingress/xyz/",
        headers={"X-Ingress-Path": "/api/hassio_ingress/xyz"},
    )
    resp_ingress = asyncio.run(equipment_dashboard.handle_html_views(req_ingress))
    assert resp_ingress.status == 200
    assert resp_ingress.text == clan_dashboard.CLAN_DASHBOARD_HTML


def test_focus_select_screen_renders_active_battles(monkeypatch):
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


def test_scanner_feeds_market_cheapest_cache():
    """EquipmentScannerApp remains a lightweight price-cache feeder for GearOptimizer."""
    from equipment_scanner import EquipmentScannerApp
    from orchestrator import TaskOrchestrator

    assert not hasattr(TaskOrchestrator(), "enable_market_bot")

    app = EquipmentScannerApp()
    app.equipment_list = ["gun3"]
    app.api = MagicMock()
    app.api.get_equipment_offers = AsyncMock(return_value=[{"_id": "o1", "price": 10.0, "item": {"skills": {}}}])
    app.api.get_prices = AsyncMock(return_value={"ammo": 0.1})

    with patch("market_cache.save_market_cheapest_cache") as mock_save:
        found = asyncio.run(app.run_scan_cycle(1))

    assert found == 0
    assert "gun3" in app.latest_market_offers
    mock_save.assert_called_once()

