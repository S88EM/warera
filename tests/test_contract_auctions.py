"""
Deterministic offline tests for Contract Auctions RBAC, 2-State Scheduler (OFF vs TURBO_10S),
and 2-Stage Notification Routing. No external network requests are performed.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from battle_analyzer import WarEraBattleAnalyzer
from battle_sniper_worker import BattleSniperWorker
from bot_keyboards import build_main_keyboard, build_contract_officers_keyboard
from subscribers_db import SubscribersDB


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _make_worker(tmp_path):
    with patch("subscribers_db.config.TELEGRAM_CHAT_IDS", []):
        db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    analyzer = MagicMock()
    analyzer.get_all_battles_intel = AsyncMock(return_value=[])
    analyzer.get_active_contract_auctions = AsyncMock(return_value=[])
    analyzer.get_priority_country_orders = AsyncMock(return_value=[])
    analyzer.has_active_clan_contract = AsyncMock(return_value=None)
    send_alert = AsyncMock()
    worker = BattleSniperWorker(check_interval=50)
    worker.subscribers_db = db
    worker.analyzer = analyzer
    worker.send_telegram_alert = send_alert
    return worker, db, analyzer, send_alert


def test_contracts_keyboard_hidden_for_regular_fighters_and_visible_for_admin(tmp_path):
    """Contracts menu is visible to Admin and completely hidden for regular fighters & non-admin officers."""
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    db.register_user("admin_1", "AdminUser")
    db.register_user("officer_2", "OfficerUser")
    db._subscribers["officer_2"]["authorized"] = True
    db.set_contract_officer("officer_2", True)
    db.register_user("fighter_3", "FighterUser")
    db._subscribers["fighter_3"]["authorized"] = True
    db.save()

    with patch("subscribers_db.config.TELEGRAM_CHAT_IDS", ["admin_1"]):
        kb_admin = build_main_keyboard(db, "admin_1")
        kb_officer = build_main_keyboard(db, "officer_2")
        kb_fighter = build_main_keyboard(db, "fighter_3")

    admin_cbs = [btn["callback_data"] for row in kb_admin["inline_keyboard"] for btn in row]
    officer_cbs = [btn["callback_data"] for row in kb_officer["inline_keyboard"] for btn in row]
    fighter_cbs = [btn["callback_data"] for row in kb_fighter["inline_keyboard"] for btn in row]

    assert "menu_auctions" in admin_cbs
    assert "menu_auctions" not in officer_cbs
    assert "menu_auctions" not in fighter_cbs

    officers_kb = build_contract_officers_keyboard(db)
    off_texts = [btn["text"] for row in officers_kb["inline_keyboard"] for btn in row]
    assert any("OfficerUser" in t and "✅" in t for t in off_texts)
    assert any("FighterUser" in t and "❌" in t for t in off_texts)


@pytest.mark.anyio
async def test_two_state_scheduler_off_vs_turbo_10s_and_throttling(tmp_path):
    """Verifies OFF (0 auction calls, 50s regular) vs TURBO_10S (10s auctions, 90s regular) & exact side matching."""
    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("off1", "Officer1")
    db._subscribers["off1"]["authorized"] = True
    db.set_contract_officer("off1", True)

    # 1. No orders -> OFF state, 0 auction API calls over 5 ticks (regular runs on tick 1)
    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        for _ in range(5):
            await worker.run_scheduler_tick()

    assert worker.contract_scheduler_state == "OFF"
    assert analyzer.get_active_contract_auctions.await_count == 0
    assert analyzer.get_all_battles_intel.await_count == 1

    # 2. Tick 6: Red order appears on b1 (attacker) -> transitions to TURBO_10S!
    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b1", "side": "attacker", "color": "red", "colorLabel": "🔴 Червоний"}
    ]
    analyzer.get_active_contract_auctions.return_value = [
        {
            "auctionId": "a_wrong_side", "battleId": "b1", "side": "defender", "budget": 900.0,
            "minimumDamage": 100000, "ratePer1k": 2.0, "roundNumber": 1, "timeRemainingSec": 120,
            "expiresAt": "2099-01-01T00:00:00Z", "region": "Dnipro", "country": "Enemy", "flag": "🏴",
        },
        {
            "auctionId": "a_match", "battleId": "b1", "side": "attacker", "budget": 900.0,
            "minimumDamage": 100000, "ratePer1k": 2.0, "roundNumber": 1, "timeRemainingSec": 120,
            "expiresAt": "2099-01-01T00:00:00Z", "region": "Dnipro", "country": "UA", "flag": "🇺🇦",
        },
    ]

    with patch.object(worker, "_get_clan_potential_damage", new=AsyncMock(return_value=500000)), \
         patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()  # Tick 6 -> enters TURBO_10S, polls auctions
        await worker.run_scheduler_tick()  # Tick 7 -> polls auctions, skips regular (throttled to 9 ticks)
        await worker.run_scheduler_tick()  # Tick 8 -> polls auctions, skips regular

    assert worker.contract_scheduler_state == "TURBO_10S"
    assert analyzer.get_active_contract_auctions.await_count == 3
    assert analyzer.get_all_battles_intel.await_count == 2  # Only tick 1 and tick 6
    # Only a_match (attacker) alerted, a_wrong_side (defender) ignored, deduplicated across ticks 6-8
    assert send_alert.await_count == 1
    assert "🔴 Червоний" in send_alert.await_args.args[1]


@pytest.mark.anyio
async def test_two_stage_routing_officers_only_for_auctions_and_all_for_contract_won(tmp_path):
    """Auction alerts go strictly to officers; Contract Won pushes go to ALL authorized subscribers."""
    worker, db, analyzer, send_alert = _make_worker(tmp_path)

    db.register_user("officer_1", "Officer1")
    db._subscribers["officer_1"]["authorized"] = True
    db.set_contract_officer("officer_1", True)

    db.register_user("fighter_1", "Fighter1")
    db._subscribers["fighter_1"]["authorized"] = True
    db.set_contract_officer("fighter_1", False)

    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o2", "battleId": "b1", "side": "defender", "color": "yellow", "colorLabel": "🟡 Жовтий"}
    ]
    analyzer.get_active_contract_auctions.return_value = [
        {
            "auctionId": "auc_1", "battleId": "b1", "side": "defender", "budget": 1000.0,
            "minimumDamage": 100000, "ratePer1k": 2.0, "roundNumber": 1, "timeRemainingSec": 120,
            "expiresAt": "2099-01-01T00:00:00Z", "region": "Kyiv", "country": "UA", "flag": "🇺🇦",
        },
    ]

    with patch.object(worker, "_get_clan_potential_damage", new=AsyncMock(return_value=500000)), \
         patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    # Stage 1: ONLY officer_1 received the auction DM
    assert [c.args[0] for c in send_alert.await_args_list] == ["officer_1"]
    send_alert.reset_mock()

    # Stage 2: MU acquires contract -> transitions to OFF & sends ONLY to configured group (no DMs)
    db.set_user_group_chat("officer_1", "-100888")
    db.set_user_group_ping_enabled("officer_1", True)
    analyzer.has_active_clan_contract.return_value = {
        "contractId": "c_won_1", "battleId": "b1", "side": "defender", "battleName": "Kyiv"
    }
    worker.tick_count = 8  # Next tick (9) triggers regular check: (9 - 1) % 8 == 0
    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()
        worker.tick_count = 15  # Next OFF regular check (tick 16) -> must NOT duplicate contract-won push
        await worker.run_scheduler_tick()

    assert worker.contract_scheduler_state == "OFF"
    won_recipients = [c.args[0] for c in send_alert.await_args_list]
    assert won_recipients == ["-100888"]
    assert "Контракт взято!" in send_alert.await_args_list[0].args[1]


@pytest.mark.anyio
async def test_clan_potential_damage_stale_cache_fallback_and_expired_auction_filter(tmp_path):
    """Verifies stale _CLAN_CACHE fallback and expired auction filtering."""
    worker, _, _, _ = _make_worker(tmp_path)
    stale_cache = {"default": {"summary": {"clan_pill_available_salvo": 3_500_000}}}
    stale_times = {"default": 0.0}

    mock_analyzer_instance = MagicMock()
    mock_analyzer_instance.analyze_clan = AsyncMock(side_effect=RuntimeError("Offline error"))
    mock_analyzer_instance.close = AsyncMock()

    with patch("clan_analyzer._CLAN_CACHE", stale_cache), \
         patch("clan_analyzer._CLAN_CACHE_TIME", stale_times), \
         patch("clan_analyzer.WarEraClanAnalyzer", return_value=mock_analyzer_instance):
        dmg = await worker._get_clan_potential_damage()

    assert dmg == 3_500_000

    ba = WarEraBattleAnalyzer()
    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat().replace("+00:00", "Z")
    future_iso = (datetime.now(timezone.utc) + timedelta(seconds=180)).isoformat().replace("+00:00", "Z")
    with patch.object(ba, "get_all_battles_intel", new=AsyncMock(return_value=[])), \
         patch.object(ba, "_call_trpc", new=AsyncMock(return_value={
             "items": [
                 {"_id": "exp1", "battle": "b1", "expiresAt": past_iso, "budget": 500, "minimumDamage": 10000},
                 {"_id": "act1", "battle": "b1", "expiresAt": future_iso, "budget": 600, "minimumDamage": 10000},
             ]
         })):
        auctions = await ba.get_active_contract_auctions()
    assert [a["auctionId"] for a in auctions] == ["act1"]


@pytest.mark.anyio
async def test_purple_sniper_smart_windowing_zero_wasted_calls(tmp_path):
    """Makes 0 fetch_ranking calls outside max_sniper_window_minutes and polls ONLY finishing battles inside it."""
    ba = WarEraBattleAnalyzer()
    ba.load_metadata = AsyncMock()
    ba._countries_cache = {}
    ba._regions_cache = {}

    # Two active battles: b_far has ~60 min left (ticks=0, 0:0 pts); b_near has ~10 min left (250 pts, 25 ticks -> ~5 ticks left = 10m)
    ba.fetch_active_battles = AsyncMock(return_value=[
        {
            "_id": "b_far", "type": "war",
            "attacker": {"country": "c1"}, "defender": {"country": "c2", "region": "r1"},
            "currentRound": {"_id": "r_far", "number": 1, "attacker": {"points": 0}, "defender": {"points": 0}, "live": {"ticksCount": 1}},
        },
        {
            "_id": "b_near", "type": "war",
            "attacker": {"country": "c1"}, "defender": {"country": "c2", "region": "r2"},
            "currentRound": {"_id": "r_near", "number": 1, "attacker": {"points": 275}, "defender": {"points": 0}, "live": {"ticksCount": 275}},
        },
    ])
    ba.fetch_ranking = AsyncMock(return_value=[])

    # 1. With max_sniper_window_minutes=5 -> both b_far and b_near (>5m) are outside window -> 0 fetch_ranking calls
    await ba.get_all_battles_intel(force_refresh=True, max_sniper_window_minutes=5)
    assert ba.fetch_ranking.await_count == 0

    # 2. With max_sniper_window_minutes=15 -> ONLY b_near (inside <=15m window) gets ranking/drop calls, b_far = 0
    await ba.get_all_battles_intel(force_refresh=True, max_sniper_window_minutes=15)
    called_targets = [c.args[0] for c in ba.fetch_ranking.await_args_list]
    assert called_targets == ["r_near"]
    assert "r_far" not in called_targets
    assert "b_far" not in called_targets


@pytest.mark.anyio
async def test_officer_auction_claim_button_and_double_bid_prevention(tmp_path):
    """Verifies officer auction alert has '✅ Я зробив ставку' and prevents double-bidding."""
    from bot_handlers import handle_callback_query

    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("off1", "OfficerOne")
    db._subscribers["off1"]["authorized"] = True
    db.set_contract_officer("off1", True)
    db.register_user("off2", "OfficerTwo")
    db._subscribers["off2"]["authorized"] = True
    db.set_contract_officer("off2", True)

    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b1", "side": "attacker", "color": "red", "colorLabel": "🔴 Червоний"}
    ]
    analyzer.get_active_contract_auctions.return_value = [
        {
            "auctionId": "auc_99", "battleId": "b1", "side": "attacker", "budget": 1200.0,
            "minimumDamage": 100000, "ratePer1k": 2.0, "roundNumber": 1, "timeRemainingSec": 120,
            "expiresAt": "2099-01-01T00:00:00Z", "region": "Dnipro", "country": "UA", "flag": "🇺🇦",
        }
    ]
    with patch.object(worker, "_get_clan_potential_damage", new=AsyncMock(return_value=500000)), \
         patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    sent_markup = send_alert.await_args.kwargs["reply_markup"]
    all_btns = [b for row in sent_markup["inline_keyboard"] for b in row]
    assert any(b.get("callback_data") == "auction_claim_auc_99" and "Я зробив ставку" in b.get("text", "") for b in all_btns)

    bot = MagicMock()
    bot.subscribers_db = db
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()

    # Officer 1 claims the bid
    await handle_callback_query(bot, {
        "id": "cb1",
        "from": {"username": "OfficerOne", "first_name": "Off1"},
        "message": {"chat": {"id": "off1"}, "message_id": 101, "text": "📜 Аукціон", "reply_markup": sent_markup},
        "data": "auction_claim_auc_99",
    })
    assert "Ставку зафіксовано" in bot.answer_callback.await_args.args[1]
    assert "Ставку зробив:" in bot.edit_message.await_args.args[2]
    assert "@OfficerOne" in bot.edit_message.await_args.args[2]

    # Officer 2 clicks -> warned it's already claimed
    await handle_callback_query(bot, {
        "id": "cb2",
        "from": {"username": "OfficerTwo", "first_name": "Off2"},
        "message": {"chat": {"id": "off2"}, "message_id": 102, "text": "📜 Аукціон", "reply_markup": sent_markup},
        "data": "auction_claim_auc_99",
    })
    assert "Вже зайняв @OfficerOne" in bot.answer_callback.await_args.args[1]


@pytest.mark.anyio
async def test_real_warera_country_orders_in_battle_payload():
    """Verifies get_priority_country_orders detects our countryId inside battle[side]['countryOrders']."""
    ba = WarEraBattleAnalyzer()
    ba._my_country_id = "6813b6d546e731854c7ac865"
    ba.fetch_active_battles = AsyncMock(return_value=[
        {
            "_id": "6b20d2f8edcc1fcc05673889",
            "attacker": {"countryOrders": ["other_country"]},
            "defender": {"countryOrders": ["6813b6d546e731854c7ac865", "6873d0ea1758b40e712b5f1f"]},
        }
    ])
    orders = await ba.get_priority_country_orders()
    assert len(orders) == 1
    assert orders[0]["battleId"] == "6b20d2f8edcc1fcc05673889"
    assert orders[0]["side"] == "defender"


def test_officer_ignore_battle_disables_turbo_and_cleans_up_on_finish(tmp_path):
    """Officer clicking '🚫 Ігнорувати битву' excludes battle from TURBO_10S and auctions until battle ends."""
    import asyncio
    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("100", "officer")
    db._subscribers["100"]["authorized"] = True
    db.set_contract_officer("100", True)
    db.register_user("200", "fighter")
    db._subscribers["200"]["authorized"] = True

    from bot_handlers import handle_callback_query

    bot = MagicMock()
    bot.subscribers_db = db
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()

    # Non-officer cannot ignore
    asyncio.run(handle_callback_query(bot, {
        "id": "cb0",
        "from": {"id": 200, "username": "fighter"},
        "data": "auction_ignore_b_green",
        "message": {"chat": {"id": 200}, "message_id": 10, "text": "Аукціон", "reply_markup": {"inline_keyboard": []}},
    }))
    assert not db.is_battle_ignored("b_green")

    # Officer ignores b_green
    asyncio.run(handle_callback_query(bot, {
        "id": "cb1",
        "from": {"id": 100, "username": "officer"},
        "data": "auction_ignore_b_green",
        "message": {
            "chat": {"id": 100},
            "message_id": 11,
            "text": "📜 Аукціон контракту",
            "reply_markup": {"inline_keyboard": [[{"text": "📝 Відкрити", "url": "https://app.warera.io/battle/b_green"}]]},
        },
    }))
    assert db.is_battle_ignored("b_green")
    assert "Ігноровано:" in bot.edit_message.call_args[0][2]

    # Worker should keep scheduler OFF when the only order is b_green
    analyzer.has_active_clan_contract = AsyncMock(return_value=None)
    analyzer.get_priority_country_orders = AsyncMock(return_value=[
        {"orderId": "o1", "battleId": "b_green", "side": "defender", "color": "priority", "colorLabel": "🔴/🟡 Наказ"}
    ])
    analyzer.get_all_battles_intel = AsyncMock(return_value=[
        {"battleId": "b_green", "timing": {"status": "active", "minutesLeft": 30}, "round": {"id": "r1"}, "roundCutoff": {}, "battleCutoff": {}}
    ])
    analyzer.get_active_contract_auctions = AsyncMock(return_value=[
        {"auctionId": "auc_green", "battleId": "b_green", "side": "defender", "budget": 5000, "ratePer1k": 10, "timeRemainingSec": 120, "expiresAt": "2099-01-01T00:00:00Z"}
    ])
    worker._maybe_send_group_ping = AsyncMock()
    worker._get_clan_potential_damage = AsyncMock(return_value=5_000_000)

    asyncio.run(worker.run_scheduler_tick())
    assert worker.contract_scheduler_state == "OFF"
    analyzer.get_active_contract_auctions.assert_not_called()

    # Even if _process_contract_auctions runs directly (e.g. manual_override), ignored battle is skipped
    asyncio.run(worker._process_contract_auctions())
    send_alert.assert_not_called()

    # When b_green finishes (absent from active battles), cleanup removes it from ignored_battles
    analyzer.get_all_battles_intel = AsyncMock(return_value=[])
    asyncio.run(worker.check_battles_cycle())
    assert not db.is_battle_ignored("b_green")


@pytest.mark.anyio
async def test_officer_can_pause_and_resume_own_auction_alerts(tmp_path):
    """Officers can toggle their own auction pushes without losing officer status."""
    from bot_handlers import handle_callback_query, handle_text_message

    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("off_a", "OfficerA")
    db._subscribers["off_a"]["authorized"] = True
    db.set_contract_officer("off_a", True)

    db.register_user("off_b", "OfficerB")
    db._subscribers["off_b"]["authorized"] = True
    db.set_contract_officer("off_b", True)

    db.register_user("fighter_x", "FighterX")
    db._subscribers["fighter_x"]["authorized"] = True

    with patch("subscribers_db.config.TELEGRAM_CHAT_IDS", []):
        kb_off = build_main_keyboard(db, "off_a")
        kb_fig = build_main_keyboard(db, "fighter_x")

    assert "officer_toggle_alerts" in [b["callback_data"] for row in kb_off["inline_keyboard"] for b in row]
    assert "officer_toggle_alerts" not in [b["callback_data"] for row in kb_fig["inline_keyboard"] for b in row]

    bot = MagicMock()
    bot.subscribers_db = db
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()
    bot._is_admin = MagicMock(return_value=False)

    # Officer A pauses via callback button
    await handle_callback_query(bot, {
        "id": "cb1",
        "from": {"id": "off_a"},
        "data": "officer_toggle_alerts",
        "message": {"chat": {"id": "off_a"}, "message_id": 10},
    })
    assert db.is_contract_officer("off_a") is True
    assert db.is_officer_alerts_enabled("off_a") is False
    assert db.get_contract_officer_chat_ids() == ["off_b"]
    assert set(db.get_contract_officer_chat_ids(include_paused=True)) == {"off_a", "off_b"}

    # Admin officers list shows pause icon for OfficerA
    officers_kb = build_contract_officers_keyboard(db)
    off_texts = [btn["text"] for row in officers_kb["inline_keyboard"] for btn in row]
    assert any("OfficerA" in t and "⏸" in t for t in off_texts)
    assert any("OfficerB" in t and "✅" in t for t in off_texts)

    # Worker sends auction alert only to OfficerB
    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b1", "side": "attacker", "color": "red", "colorLabel": "🔴 Червоний"}
    ]
    analyzer.get_active_contract_auctions.return_value = [
        {
            "auctionId": "auc_pause", "battleId": "b1", "side": "attacker", "budget": 1000.0,
            "minimumDamage": 100000, "ratePer1k": 2.0, "roundNumber": 1, "timeRemainingSec": 120,
            "expiresAt": "2099-01-01T00:00:00Z", "region": "Kyiv", "country": "UA", "flag": "🇺🇦",
        }
    ]
    with patch.object(worker, "_get_clan_potential_damage", new=AsyncMock(return_value=500000)), \
         patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    assert [c.args[0] for c in send_alert.await_args_list] == ["off_b"]

    # Officer A resumes via /auctions_on
    await handle_text_message(bot, {
        "chat": {"id": "off_a"},
        "from": {"id": "off_a"},
        "text": "/auctions_on",
    })
    assert db.is_officer_alerts_enabled("off_a") is True
    assert set(db.get_contract_officer_chat_ids()) == {"off_a", "off_b"}

    # Officer A pauses via /auctions_off
    await handle_text_message(bot, {
        "chat": {"id": "off_a"},
        "from": {"id": "off_a"},
        "text": "/auctions_off",
    })
    assert db.is_officer_alerts_enabled("off_a") is False
    assert db.is_contract_officer("off_a") is True


@pytest.mark.anyio
async def test_officer_contract_won_button_pauses_auctions_and_auto_resumes_on_battle_end(tmp_path):
    """Clicking 'auction_won_<battleId>' pauses all auction polling until resumed or the battle ends."""
    from bot_handlers import handle_callback_query

    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("off_1", "OfficerOne")
    db._subscribers["off_1"]["authorized"] = True
    db.set_contract_officer("off_1", True)

    bot = MagicMock()
    bot.subscribers_db = db
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()

    # Officer clicks "🏆 Контракт взято (стоп)"
    await handle_callback_query(bot, {
        "id": "cb_won",
        "from": {"id": "off_1", "username": "off_one"},
        "data": "auction_won_b_jam",
        "message": {
            "chat": {"id": "off_1"},
            "message_id": 55,
            "text": "📜 Аукціон контракту: Jamaica",
            "reply_markup": {"inline_keyboard": [[{"text": "📝 Відкрити", "url": "https://app.warera.io/battle/b_jam"}]]},
        },
    })
    assert db.is_contract_paused() is True
    assert "Контракт взято:" in bot.edit_message.call_args[0][2]

    # Even with priority orders, scheduler stays OFF and does NOT poll auctions while paused
    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b_other", "side": "attacker", "color": "red", "colorLabel": "🔴 Червоний"}
    ]
    analyzer.get_all_battles_intel.return_value = [
        {"battleId": "b_jam", "timing": {"status": "active", "minutesLeft": 30}, "round": {"id": "r1"}, "roundCutoff": {}, "battleCutoff": {}}
    ]
    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    assert worker.contract_scheduler_state == "OFF"
    analyzer.get_active_contract_auctions.assert_not_awaited()
    send_alert.assert_not_awaited()

    # When b_jam finishes, contract_paused auto-clears so next auction cycle can run
    analyzer.get_all_battles_intel.return_value = []
    await worker.check_battles_cycle()
    assert db.is_contract_paused() is False

    # Officer can also manually pause and resume via auction_resume
    await handle_callback_query(bot, {
        "id": "cb_won2",
        "from": {"id": "off_1", "username": "off_one"},
        "data": "auction_won_b_jam2",
        "message": {"chat": {"id": "off_1"}, "message_id": 56, "text": "📜 Аукціон", "reply_markup": {"inline_keyboard": []}},
    })
    assert db.is_contract_paused() is True
    await handle_callback_query(bot, {
        "id": "cb_res",
        "from": {"id": "off_1", "username": "off_one"},
        "data": "auction_resume",
        "message": {"chat": {"id": "off_1"}, "message_id": 56, "text": "🏆 Контракт взято", "reply_markup": {"inline_keyboard": []}},
    })
    assert db.is_contract_paused() is False


def test_compute_salvo_for_horizon_and_auction_message_formatting():
    """Horizon salvo scales regen to roundEtaMinutes and includes both horizon and 02:00 salvo in alert."""
    now = datetime(2026, 12, 15, 16, 0, 0, tzinfo=timezone.utc)
    clan_report = {
        "summary": {"clan_pill_available_salvo": 36_919_962},
        "members": [
            # ACTIVE with 6h left, 1M instant + 3M regen -> in 2h (120m): 1M + 3M * (2/6) = 2M
            {
                "build_type": "WAR",
                "pill_status": "ACTIVE",
                "pill_instant_fish_dmg": 1_000_000,
                "pill_regen_fish_dmg": 3_000_000,
                "pill_remaining_hours": 6.0,
            },
            # READY WAR -> 1.5M start + 7.5M regen over 7.5h -> in 2h: 1.5M + 7.5M * (2/7.5) = 3.5M
            {
                "build_type": "WAR",
                "pill_status": "READY",
                "pill_instant_fish_dmg": 1_500_000,
                "pill_regen_fish_dmg": 7_500_000,
            },
            # HYBRID -> excluded (unreliable)
            {
                "build_type": "HYBRID",
                "pill_status": "READY",
                "pill_instant_fish_dmg": 5_000_000,
                "pill_regen_fish_dmg": 5_000_000,
            },
            # COOLDOWN ending in 3h (after 2h round) -> 0
            {
                "build_type": "WAR",
                "pill_status": "COOLDOWN",
                "debuff_end_at": (now + timedelta(hours=3)).isoformat(),
                "start_salvo_dmg": 2_000_000,
                "regen_salvo_dmg": 3_000_000,
            },
            # ECO -> excluded
            {
                "build_type": "ECO",
                "pill_status": "READY",
                "pill_instant_fish_dmg": 9_000_000,
                "pill_regen_fish_dmg": 0,
            },
        ],
    }

    horizon_bd = BattleSniperWorker.compute_salvo_breakdown_for_horizon(clan_report, 120, now_utc=now)
    assert horizon_bd == {
        "active_instant": 1_000_000,
        "active_regen": 1_000_000,
        "active": 2_000_000,
        "if_drink": 3_500_000,
        "total": 5_500_000,
    }

    horizon_salvo = BattleSniperWorker.compute_salvo_for_horizon(clan_report, 120, now_utc=now)
    assert horizon_salvo == 5_500_000

    worker = BattleSniperWorker()
    msg = worker.build_auction_alert_message(
        {
            "region": "Almaty",
            "type": "resistance",
            "side": "defender",
            "flag": "🇳🇱",
            "country": "Netherlands",
            "budget": 250,
            "minimumDamage": 5_000_000,
            "ratePer1k": 0.05,
            "roundNumber": 1,
            "timeRemainingSec": 289,
            "roundEtaMinutes": 120,
        },
        clan_potential_dmg=36_919_962,
        round_salvo_dmg=horizon_salvo,
        round_salvo_breakdown=horizon_bd,
    )
    assert "Залп за ~2 год:" in msg
    assert "~5 500 000" in msg
    assert "Прямо зараз під бафом (WAR): <code>~1 000 000</code>" in msg
    assert "Реген під бафом (WAR): <code>~1 000 000</code>" in msg
    assert "Без бафу, якщо вип'ють (WAR): <code>~3 500 000</code>" in msg
    assert "✅" in msg
    assert "до 02:00: ~36 919 962" in msg

    # Full-battle contract (no round / roundNumber) -> shows "Вся битва" and full WAR salvo until 02:00
    full_bd = BattleSniperWorker.compute_salvo_breakdown_for_horizon(clan_report, None, now_utc=now, full_battle=True)
    assert full_bd == {
        "active_instant": 1_000_000,
        "active_regen": 3_000_000,
        "active": 4_000_000,
        "if_drink": 9_000_000,
        "total": 13_000_000,
    }
    full_msg = worker.build_auction_alert_message(
        {
            "region": "Djibouti",
            "type": "resistance",
            "side": "defender",
            "flag": "🏳️",
            "country": "Yemen",
            "budget": 3300,
            "minimumDamage": 10_000_000,
            "ratePer1k": 0.11,
            "roundId": None,
            "roundNumber": None,
            "isFullBattle": True,
            "timeRemainingSec": 297,
            "roundEtaMinutes": None,
        },
        clan_potential_dmg=73_264_562,
        round_salvo_dmg=full_bd["total"],
        round_salvo_breakdown=full_bd,
    )
    assert "Вся битва)" in full_msg
    assert "Р#1" not in full_msg
    assert "Залп клану (до 02:00): <code>~13 000 000</code> ✅" in full_msg
    assert "Прямо зараз під бафом (WAR): <code>~1 000 000</code>" in full_msg
    assert "Реген під бафом (WAR): <code>~3 000 000</code>" in full_msg
    assert "Без бафу, якщо вип'ють (WAR): <code>~9 000 000</code>" in full_msg
    assert (
        full_msg.index("Прямо зараз під бафом")
        < full_msg.index("Реген під бафом")
        < full_msg.index("Без бафу, якщо вип'ють")
        < full_msg.index("⚔️ Залп клану (до 02:00)")
    )


@pytest.mark.anyio
async def test_shared_active_contract_file_integration(tmp_path, monkeypatch):
    """Tests warera_contract_watcher parsing/writing and WarEraBattleAnalyzer._read_shared_active_contract."""
    import json
    import sys
    from pathlib import Path

    watcher_dir = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    from watcher import parse_active_contract, write_shared_state

    sample_trpc = {
        "result": {
            "data": {
                "items": [
                    {
                        "_id": "6b218ec94d3bba02b3b100e5",
                        "battle": "6b2122c135b4bd7c284bff4d",
                        "forCountrySide": "defender",
                        "status": "active",
                        "minimumDamage": 3000000,
                        "damages": 2570000,
                    }
                ]
            }
        }
    }
    parsed = parse_active_contract(sample_trpc)
    assert parsed is not None
    assert parsed["contractId"] == "6b218ec94d3bba02b3b100e5"
    assert parsed["battleId"] == "6b2122c135b4bd7c284bff4d"
    assert parsed["side"] == "defender"

    shared_file = tmp_path / "warera_active_contract.json"
    write_shared_state(shared_file, "69af3162a583a3b5f9941e71", parsed)
    monkeypatch.setenv("WARERA_ACTIVE_CONTRACT_FILE", str(shared_file))

    analyzer = WarEraBattleAnalyzer()
    analyzer._call_trpc = AsyncMock(return_value=None)
    res = await analyzer.has_active_clan_contract("69af3162a583a3b5f9941e71")
    assert res is not None
    assert res["contractId"] == "6b218ec94d3bba02b3b100e5"
    assert res["side"] == "defender"
    analyzer._call_trpc.assert_not_called()

    # Fresh null contract state -> returns None without hitting API
    write_shared_state(shared_file, "69af3162a583a3b5f9941e71", None)
    res_none = await analyzer.has_active_clan_contract("69af3162a583a3b5f9941e71")
    assert res_none is None
    analyzer._call_trpc.assert_not_called()

    # Stale file (>300s) -> falls back to API
    stale = json.loads(shared_file.read_text(encoding="utf-8"))
    stale["updated_at"] = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat().replace("+00:00", "Z")
    shared_file.write_text(json.dumps(stale), encoding="utf-8")
    analyzer.client = MagicMock()
    analyzer.client.get_military_unit = AsyncMock(return_value=None)
    res_stale = await analyzer.has_active_clan_contract("69af3162a583a3b5f9941e71")
    assert res_stale is None
    analyzer._call_trpc.assert_awaited()


@pytest.mark.anyio
async def test_contract_won_broadcasts_once_per_configured_group(tmp_path):
    """Contract won push sends DMs to all authorized users AND sends once per unique group chat/topic."""
    worker, db, analyzer, send_alert = _make_worker(tmp_path)
    db.register_user("u1", "UserOne")
    db._subscribers["u1"]["authorized"] = True
    db.set_user_group_chat("u1", "-100999", 42)
    db.set_user_group_ping_enabled("u1", True)

    db.register_user("u2", "UserTwo")
    db._subscribers["u2"]["authorized"] = True
    db.set_user_group_chat("u2", "-100999", 42)
    db.set_user_group_ping_enabled("u2", True)

    await worker._broadcast_contract_won({
        "contractId": "c_won_grp",
        "battleId": "b_ebf",
        "side": "defender",
        "battleName": "Eastern Burkina Faso",
    })

    # Only 1 deduplicated group message (no DMs)
    assert send_alert.await_count == 1
    group_calls = [c for c in send_alert.await_args_list if str(c.args[0]) == "-100999"]
    assert len(group_calls) == 1
    assert group_calls[0].kwargs.get("message_thread_id") == 42
    assert "Контракт взято!" in group_calls[0].args[1]


@pytest.mark.anyio
async def test_quiet_hours_blocks_dm_22_to_10_and_allows_daytime_and_groups(tmp_path):
    """Quiet hours (22:00-10:00) suppresses DMs during 22-10 when enabled, while allowing daytime and group chats."""
    worker, db, _, _ = _make_worker(tmp_path)
    db.register_user("q1", "QuietUser")
    db._subscribers["q1"]["authorized"] = True

    assert db.is_quiet_hours_enabled("q1") is False
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 23, 30)) is False

    assert db.toggle_quiet_hours("q1") is True
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 22, 0)) is True
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 3, 15)) is True
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 9, 59)) is True
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 10, 0)) is False
    assert db.is_in_quiet_hours("q1", datetime(2026, 12, 16, 21, 59)) is False

    # Verify send_telegram_alert skips DM during quiet hours but still sends to group chats
    real_worker = BattleSniperWorker(check_interval=50)
    real_worker.subscribers_db = db
    real_worker._http_client = MagicMock()
    real_worker._http_client.is_closed = False
    real_worker._http_client.post = AsyncMock(return_value=MagicMock(status_code=200))

    with patch("battle_sniper_worker.config.TELEGRAM_SNIPER_BOT_TOKEN", "tok"), \
         patch.object(db, "is_in_quiet_hours", side_effect=lambda cid: cid == "q1"):
        await real_worker.send_telegram_alert("q1", "DM test", "https://app.warera.io")
        real_worker._http_client.post.assert_not_called()

        await real_worker.send_telegram_alert("-10012345", "Group test", "https://app.warera.io")
        assert real_worker._http_client.post.await_count == 1

    # Verify keyboard shows quiet hours button
    kb = build_main_keyboard(db, "q1")
    all_texts = [b["text"] for row in kb["inline_keyboard"] for b in row]
    assert any("Тихий режим (22–10): 🟢 ВКЛ" in t for t in all_texts)


@pytest.mark.anyio
async def test_bounty_alerts_follow_country_orders_and_side_to_group_only(tmp_path):
    """Bounty alerts match countryOrders (battleId + side) and send deduplicated messages ONLY to Telegram groups."""
    worker, db, analyzer, send_alert = _make_worker(tmp_path)

    # Two users share the same group/topic, both have contract_alerts=True (old DM flag)
    for uid in ("u1", "u2"):
        db.register_user(uid, f"User_{uid}")
        db._subscribers[uid]["authorized"] = True
        db.set_contract_alerts(uid, True)
        db.set_user_group_chat(uid, "-100777", topic_id=15)
        db.set_user_group_ping_enabled(uid, True)

    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b_order", "side": "attacker", "color": "priority", "colorLabel": "🔴/🟡 Наказ"}
    ]
    analyzer.get_active_contracts = AsyncMock(return_value=[
        {
            "battleId": "b_order", "roundId": "r1", "roundNumber": 1, "type": "war",
            "region": "Kyiv", "side": "attacker", "country": "Ukraine", "flag": "🇺🇦",
            "ratePer1k": 0.12, "pool": 5000.0, "effectiveAt": "t1", "etaMinutes": 25,
            "wareraUrl": "https://app.warera.io/battle/b_order",
        },
        {
            "battleId": "b_order", "roundId": "r1", "roundNumber": 1, "type": "war",
            "region": "Kyiv", "side": "defender", "country": "Enemy", "flag": "🏴",
            "ratePer1k": 0.50, "pool": 9000.0, "effectiveAt": "t1", "etaMinutes": 25,
            "wareraUrl": "https://app.warera.io/battle/b_order",
        },
        {
            "battleId": "b_other", "roundId": "r2", "roundNumber": 1, "type": "war",
            "region": "Other", "side": "attacker", "country": "Other", "flag": "🏳️",
            "ratePer1k": 0.80, "pool": 12000.0, "effectiveAt": "t2", "etaMinutes": 15,
            "wareraUrl": "https://app.warera.io/battle/b_other",
        },
    ])

    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()
        # Second regular tick with same bounty -> deduplicated, 0 new alerts
        worker.tick_count = 8
        await worker.run_scheduler_tick()

    assert send_alert.await_count == 1
    call = send_alert.await_args
    assert str(call.args[0]) == "-100777"
    assert call.kwargs.get("message_thread_id") == 15
    assert "🔴/🟡 Наказ" in call.args[1]
    assert "Kyiv" in call.args[1]
    assert "Атака" in call.args[1]


@pytest.mark.anyio
async def test_bounty_alerts_work_when_contract_paused_and_respect_ignore_and_toggle(tmp_path):
    """Bounty alerts still fire when contract auctions are paused, skip ignored battles, and respect bounty event toggle."""
    worker, db, analyzer, send_alert = _make_worker(tmp_path)

    db.register_user("u1", "User1")
    db._subscribers["u1"]["authorized"] = True
    db.set_user_group_chat("u1", "-100888", topic_id=None)
    db.set_user_group_ping_enabled("u1", True)
    db.set_contract_paused(True, battle_id="b_some")

    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b1", "side": "defender", "color": "priority", "colorLabel": "🔴/🟡 Наказ"},
        {"orderId": "o2", "battleId": "b_ign", "side": "attacker", "color": "priority", "colorLabel": "🔴/🟡 Наказ"},
    ]
    db.ignore_battle("b_ign")

    analyzer.get_active_contracts = AsyncMock(return_value=[
        {
            "battleId": "b1", "roundId": "r1", "roundNumber": 2, "type": "resistance",
            "region": "Lviv", "side": "defender", "country": "Ukraine", "flag": "🇺🇦",
            "ratePer1k": 0.25, "pool": 3000.0, "effectiveAt": "t1", "etaMinutes": 18,
            "wareraUrl": "https://app.warera.io/battle/b1",
        },
        {
            "battleId": "b_ign", "roundId": "r1", "roundNumber": 1, "type": "war",
            "region": "Ignored", "side": "attacker", "country": "Ukraine", "flag": "🇺🇦",
            "ratePer1k": 0.30, "pool": 4000.0, "effectiveAt": "t1", "etaMinutes": 18,
            "wareraUrl": "https://app.warera.io/battle/b_ign",
        },
    ])

    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    assert send_alert.await_count == 1
    assert "Lviv" in send_alert.await_args.args[1]

    # Disable bounty group event -> new bounty is NOT sent
    send_alert.reset_mock()
    db.toggle_user_group_event("u1", "bounty")
    analyzer.get_active_contracts.return_value[0]["ratePer1k"] = 0.40
    worker.tick_count = 5
    with patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()

    assert send_alert.await_count == 0


@pytest.mark.anyio
async def test_discord_webhook_receives_auctions_bounties_and_contract_won(tmp_path):
    """Discord webhook receives Markdown-formatted auctions, country-order bounties, and contract-won alerts."""
    worker, db, analyzer, _ = _make_worker(tmp_path)
    worker._http_client = MagicMock()
    worker._http_client.is_closed = False
    worker._http_client.post = AsyncMock(return_value=MagicMock(status_code=204))

    analyzer.get_priority_country_orders.return_value = [
        {"orderId": "o1", "battleId": "b1", "side": "defender", "color": "priority", "colorLabel": "🔴/🟡 Наказ"}
    ]
    analyzer.get_active_contract_auctions.return_value = [
        {
            "auctionId": "auc_dc_1", "battleId": "b1", "side": "defender", "budget": 300.0,
            "minimumDamage": 3_000_000, "ratePer1k": 0.1, "roundId": None, "roundNumber": None,
            "isFullBattle": True, "timeRemainingSec": 180, "expiresAt": "2099-01-01T00:00:00Z",
            "region": "Loreto", "country": "Trinidad and Tobago", "flag": "🏳️",
            "wareraUrl": "https://app.warera.io/battle/b1",
        }
    ]
    analyzer.get_active_contracts = AsyncMock(return_value=[
        {
            "battleId": "b1", "roundId": "r1", "roundNumber": 1, "type": "resistance",
            "region": "Loreto", "side": "defender", "country": "Trinidad and Tobago", "flag": "🏳️",
            "ratePer1k": 0.2, "pool": 1500.0, "effectiveAt": "t1", "etaMinutes": 20,
            "wareraUrl": "https://app.warera.io/battle/b1",
        }
    ])

    with patch("battle_sniper_worker.config.DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test/tok"), \
         patch.object(worker, "_get_clan_potential_damage", new=AsyncMock(return_value=10_000_000)), \
         patch.object(worker, "_get_clan_report", new=AsyncMock(return_value=None)), \
         patch.object(worker, "_check_pill_regen_overflow", new=AsyncMock()):
        await worker.run_scheduler_tick()
        # Tick 2: auction should be deduplicated
        await worker.run_scheduler_tick()

    # 1 auction + 1 bounty = 2 Discord webhook POSTs
    assert worker._http_client.post.await_count == 2
    payloads = [c.kwargs["json"]["content"] for c in worker._http_client.post.await_args_list]
    assert any("**" in p and "Аукціон контракту: Loreto" in p and "<b>" not in p for p in payloads)
    assert any("Баунті: Loreto" in p for p in payloads)

    # Contract won also posts to Discord
    worker._http_client.post.reset_mock()
    with patch("battle_sniper_worker.config.DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test/tok"):
        await worker._broadcast_contract_won({
            "contractId": "c_dc_1", "battleId": "b1", "side": "defender", "battleName": "Loreto"
        })
    assert worker._http_client.post.await_count == 1
    assert "Контракт взято!" in worker._http_client.post.await_args.kwargs["json"]["content"]


