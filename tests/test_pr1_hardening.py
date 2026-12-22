import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import importlib.util

from aiohttp.test_utils import make_mocked_request
import pytest

import bot_handlers
import config
import equipment_dashboard
import warera_client
from battle_analyzer import WarEraBattleAnalyzer
from battle_sniper_worker import BattleSniperWorker
from donation_db import DonationDB
from donation_service import DonationMonitorService
from sniper_bot import SniperBotController
from subscribers_db import SubscribersDB, get_shared_subscribers_db
from warera_client import WarEraClient


REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_watcher_module():
    watcher_path = REPO_ROOT / "warera_contract_watcher" / "watcher.py"
    spec = importlib.util.spec_from_file_location("warera_watcher_mod", watcher_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_trpc_auction_endpoint_has_no_double_trpc_prefix():
    called_urls = []

    async def _run():
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"result": {"data": {"items": []}}}

        async def fake_get(url, params=None, headers=None):
            called_urls.append(url)
            return mock_resp

        mock_http = MagicMock()
        mock_http.is_closed = False
        mock_http.get = AsyncMock(side_effect=fake_get)

        client = WarEraClient(api_key="test_key")
        client.get_client = AsyncMock(return_value=mock_http)

        # Direct normalization check
        await client.call_trpc("trpc/mercenaryContractAuction.getActiveAuctions", {"json": None})
        analyzer = WarEraBattleAnalyzer(client=client)
        analyzer.get_all_battles_intel = AsyncMock(return_value=[])
        await analyzer.get_active_contract_auctions()

    asyncio.run(_run())
    assert len(called_urls) == 2
    for u in called_urls:
        assert "/trpc/trpc/" not in u
        assert u.endswith("/trpc/mercenaryContractAuction.getActiveAuctions")


def test_battle_cleanup_guard_and_two_cycle_grace(tmp_path):
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("u1", "Fighter1")
    db.add_user_focused_battle("u1", "b_focus", "TestRegion", "all")
    db.set_contract_paused(True, battle_id="b_focus")

    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=db):
        worker = BattleSniperWorker(dedup_path=str(tmp_path / "dedup.json"))
    worker.subscribers_db = db
    worker.send_telegram_alert = AsyncMock()
    worker._check_pill_regen_overflow = AsyncMock()

    # 1. Failed fetch returns empty -> nothing cleared
    worker.analyzer = MagicMock()
    worker.analyzer.last_fetch_ok = False
    worker.analyzer.get_all_battles_intel = AsyncMock(return_value=[])
    asyncio.run(worker.check_battles_cycle())
    assert len(db.get_user_focused_battles("u1")) == 1
    assert db.is_contract_paused() is True

    # 2. First missing cycle (another battle active) -> grace delay keeps focus
    other_battle = {
        "battleId": "b_other",
        "round": {"id": "r1"},
        "timing": {"status": "active", "minutesLeft": 60, "isSniperWindow": False},
        "roundCutoff": {},
    }
    worker.analyzer.last_fetch_ok = True
    worker.analyzer.get_all_battles_intel = AsyncMock(return_value=[other_battle])
    asyncio.run(worker.check_battles_cycle())
    assert len(db.get_user_focused_battles("u1")) == 1

    # 3. Second consecutive missing cycle -> clears focus & alerts
    asyncio.run(worker.check_battles_cycle())
    assert db.get_user_focused_battles("u1") == []
    worker.send_telegram_alert.assert_awaited()


def test_telegram_auth_fail_closed_and_contract_won_toggle(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CHAT_IDS", [])
    monkeypatch.setattr(config, "SNIPER_BOT_PASSWORD", "")

    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("user_1", "Regular")

    # Fail-closed is_admin when TELEGRAM_CHAT_IDS is empty
    assert db.is_admin("user_1") is False

    # contract_won toggle preserved in get_user_group_settings
    assert db.get_user_group_settings("user_1")["events"]["contract_won"] is True
    assert db.toggle_user_group_event("user_1", "contract_won") is False
    assert db.get_user_group_settings("user_1")["events"]["contract_won"] is False
    assert db.toggle_user_group_event("user_1", "contract_won") is True
    assert db.get_user_group_settings("user_1")["events"]["contract_won"] is True

    # Unauthorized user blocked on cfocus_* and contract_unfocus*
    bot = MagicMock()
    bot.subscribers_db = db
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()

    for cb_data in (
        "contract_unfocus",
        "contract_unfocus_one_b1",
        "menu_contract_focus_select",
        "cfocus_page_1",
        "cfocus_select_side_b1",
        "cfocus_set_b1_attacker",
    ):
        cb = {
            "id": "cb1",
            "data": cb_data,
            "from": {"id": 999, "username": "reg"},
            "message": {"chat": {"id": "user_1"}, "message_id": 10},
        }
        asyncio.run(bot_handlers.handle_callback_query(bot, cb))
        bot.edit_message.assert_not_awaited()
        bot.send_message.assert_not_awaited()


def test_ingress_spoof_rejected_and_supervisor_allowed(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_API_TOKEN", "top-secret")

    async def ok_handler(request):
        from aiohttp import web
        return web.json_response({"status": "ok"})

    # Untrusted remote IP trying to spoof X-Ingress-Path -> 401
    req_spoof = make_mocked_request("POST", "/api/control", headers={"X-Ingress-Path": "/api/hassio_ingress/fake"})
    req_spoof._cache["remote"] = "192.168.1.50"
    resp_spoof = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_spoof, ok_handler))
    assert resp_spoof.status == 401

    # Untrusted remote IP trying hassio_ingress path / cookie -> 401
    req_path = make_mocked_request("POST", "/hassio_ingress/api/control", headers={"Cookie": "ingress_session=1"})
    req_path._cache["remote"] = "10.0.0.5"
    resp_path = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_path, ok_handler))
    assert resp_path.status == 401

    # HA Supervisor IP with X-Ingress-Path -> 200
    for trusted_ip in ("127.0.0.1", "172.30.32.2"):
        req_ok = make_mocked_request("POST", "/api/control", headers={"X-Ingress-Path": "/api/hassio_ingress/real"})
        req_ok._cache["remote"] = trusted_ip
        resp_ok = asyncio.run(equipment_dashboard.cors_and_headers_middleware(req_ok, ok_handler))
        assert resp_ok.status == 200


def test_warera_client_429_backoff_for_trpc_and_market(monkeypatch):
    monkeypatch.setenv("WARERA_PROXY", "socks5://127.0.0.1:1080")
    sleeps = []
    fake_now = [1000.0]

    async def fake_sleep(secs):
        sleeps.append(secs)
        # Advance clock past 15s cooldown on full backoff sleeps
        if secs >= 0.4:
            fake_now[0] += 16.0

    async def _run():
        # 1. call_trpc retries after all hosts hit 429
        r429 = MagicMock(status_code=429, headers={})
        r200 = MagicMock(status_code=200, headers={})
        r200.json.return_value = {"result": {"data": {"ok": True}}}
        mock_http = MagicMock(is_closed=False)
        mock_http.get = AsyncMock(side_effect=[r429, r429, r200])

        client = WarEraClient(api_key="k", custom_hosts=["https://api2.warera.io/trpc", "https://api3.warera.io/trpc"])
        client.get_client = AsyncMock(return_value=mock_http)
        with (
            patch.object(warera_client.asyncio, "sleep", side_effect=fake_sleep),
            patch.object(warera_client.time, "time", side_effect=lambda: fake_now[0]),
        ):
            res = await client.call_trpc("battle.getBattles")
        assert res == {"ok": True}

        # 2. get_equipment_offers retries on 429 via equip client
        mr429 = MagicMock(status_code=429, headers={})
        mr200 = MagicMock(status_code=200, headers={})
        mr200.raise_for_status = MagicMock()
        mr200.json.return_value = {"result": {"data": {"items": [{"_id": "o1"}], "nextCursor": None}}}
        mock_equip = MagicMock(is_closed=False)
        mock_equip.post = AsyncMock(side_effect=[mr429, mr200])
        client.get_equip_client = AsyncMock(return_value=mock_equip)
        with patch.object(warera_client.asyncio, "sleep", side_effect=fake_sleep):
            offers = await client.get_equipment_offers("sniper", allow_on_demand=True)
        assert offers == [{"_id": "o1"}]

    asyncio.run(_run())
    assert any(s >= 0.4 for s in sleeps)


def test_atomic_subscribers_db_and_singleton(tmp_path):
    s1 = get_shared_subscribers_db()
    s2 = get_shared_subscribers_db()
    assert s1 is s2

    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("u_atomic", "Atomic")
    db.claim_auction_bid("a1", "@officer", "12:00")
    assert (tmp_path / "subs.json").exists()
    assert (tmp_path / "subs_contract_config.json").exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_sniper_bot_polling_isolates_bad_update():
    with patch("sniper_bot.get_shared_subscribers_db") as mock_db_fn:
        mock_db_fn.return_value = MagicMock()
        bot = SniperBotController(token="123:test")

    handled = []

    async def fake_handle(upd):
        if upd["update_id"] == 1:
            raise RuntimeError("boom")
        handled.append(upd["update_id"])
        bot.running = False

    bot.handle_update = fake_handle
    bot.register_commands = AsyncMock()
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {"result": [{"update_id": 1}, {"update_id": 2}]}
    mock_http = MagicMock()
    mock_http.get = AsyncMock(return_value=mock_resp)
    bot.get_client = AsyncMock(return_value=mock_http)

    asyncio.run(bot.start_polling())
    assert handled == [2]


def test_worker_dedup_persistence_and_donation_catchup(tmp_path):
    dedup_file = tmp_path / "dedup.json"
    fake_db = SubscribersDB(storage_path=str(tmp_path / "dedup_subs.json"))
    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=fake_db):
        w1 = BattleSniperWorker(dedup_path=str(dedup_file))
    w1.alerted_user_rounds.add("b1_r1_u1")
    w1._last_pill_check_hour = "2026-12-22_08"
    w1._save_dedup_state()

    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=fake_db):
        w2 = BattleSniperWorker(dedup_path=str(dedup_file))
    assert "b1_r1_u1" in w2.alerted_user_rounds
    assert w2._last_pill_check_hour == "2026-12-22_08"

    # Donation morning catch-up sends missed yesterday daily & Sunday weekly reports
    db = DonationDB(db_path=tmp_path / "donations.db")
    svc = DonationMonitorService(db=db, client=MagicMock(), subscribers_db=SubscribersDB(storage_path=str(tmp_path / "s.json")))
    svc.resolve_report_target = lambda: ("-100123", None)
    svc.sync_transactions = AsyncMock()
    svc.send_telegram_report = AsyncMock(return_value=True)
    svc._last_poll_at = 10**12  # skip periodic poll

    # Monday 08:15 UTC -> yesterday was Sunday 2026-12-20
    monday_morning = datetime(2026, 12, 21, 8, 15, tzinfo=timezone.utc)
    asyncio.run(svc.run_scheduled_tick(now_utc=monday_morning))
    assert db.is_report_sent("daily:2026-12-20") is True
    assert db.is_report_sent("weekly:2026-W51") is True
    assert svc.send_telegram_report.await_count == 2


def test_watcher_preserves_donations_file_on_upstream_error(tmp_path):
    watcher = _load_watcher_module()
    out_file = tmp_path / "warera_country_donations.json"
    existing = {"updated_at": "2026-12-22T00:00:00Z", "countryId": "c1", "items": [{"_id": "tx_keep"}]}
    out_file.write_text(json.dumps(existing), encoding="utf-8")

    mock_resp = MagicMock(status_code=503, text="Service Unavailable")
    mock_client = MagicMock()
    mock_client.get.return_value = mock_resp

    count = watcher.poll_donations_once(mock_client, "https://api3.warera.io/trpc/tx", "c1", out_file)
    assert count == 0
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["items"] == [{"_id": "tx_keep"}]
